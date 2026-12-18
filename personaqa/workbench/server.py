"""A loopback-only HTTP interface and static workbench assets."""

import argparse
import html
import json
import mimetypes
import os
import re
import secrets
import subprocess
import sys
import time
import webbrowser
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib.resources import files
from pathlib import Path
from urllib.parse import unquote, urlsplit
from urllib.request import urlopen

from .jobs import Jobs, METHODS, PROJECTS
from .model_provider import PROVIDERS
from .workflow_demo import DEMO_WORKFLOW
from .. import __version__
from ..fixtures.w17 import CASES

STATIC=files(__package__).joinpath("static")


class InstanceRunning(RuntimeError):
    pass


@contextmanager
def single_instance(directory):
    """Keep the job directory owned by one workbench for its lifetime."""
    directory.mkdir(parents=True, exist_ok=True)
    with (directory / ".workbench.lock").open("a+b") as handle:
        handle.seek(0, os.SEEK_END)
        if handle.tell() == 0:
            handle.write(b"\0")
            handle.flush()
        handle.seek(0)
        if os.name == "nt":
            import msvcrt
            try:
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError as exc:
                raise InstanceRunning from exc
            try:
                yield
            finally:
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError as exc:
                raise InstanceRunning from exc
            try:
                yield
            finally:
                fcntl.flock(handle, fcntl.LOCK_UN)


def active_workbench(directory):
    for attempt in range(5):
        try:
            info=json.loads((directory/".workbench-address.json").read_text("utf-8"))
            origin=info["origin"]
            if re.fullmatch(r"http://127\.0\.0\.1:[0-9]{1,5}", origin):
                with urlopen(origin+"/api/config",timeout=.5) as response:
                    if json.load(response).get("app")=="PersonaQA":
                        return origin
        except (OSError, ValueError, KeyError, TypeError):
            pass
        time.sleep(.2)
    return None


def contained(root, relative):
    path=(root/relative).resolve()
    if not path.is_relative_to(root.resolve()) or not path.is_file():
        raise FileNotFoundError(relative)
    return path


def choose_project_directory():
    """Open a native folder selector in response to the local user's click."""
    if os.name!="nt":
        raise ValueError("此系统请直接输入项目目录。")
    script=(
        "Add-Type -AssemblyName System.Windows.Forms; "
        "$dialog=New-Object System.Windows.Forms.FolderBrowserDialog; "
        "$dialog.Description='Select a PersonaQA project folder'; "
        "$dialog.ShowNewFolderButton=$false; "
        "try { if ($dialog.ShowDialog() -eq [System.Windows.Forms.DialogResult]::OK) { "
        "[Console]::OutputEncoding=[System.Text.Encoding]::UTF8; "
        "[Console]::WriteLine($dialog.SelectedPath) } } finally { $dialog.Dispose() }"
    )
    try:
        result=subprocess.run(
            ["powershell.exe","-NoLogo","-NoProfile","-STA","-Command",script],
            capture_output=True,encoding="utf-8",errors="replace",timeout=180,
            creationflags=subprocess.CREATE_NO_WINDOW,check=True)
    except (OSError,subprocess.SubprocessError) as exc:
        raise ValueError("无法打开目录选择器，请直接填写完整目录路径。") from exc
    selected=result.stdout.strip()
    return str(Path(selected).resolve()) if selected and Path(selected).is_dir() else None


class Server(ThreadingHTTPServer):
    daemon_threads=True

    def __init__(self, address, jobs):
        super().__init__(address,Handler)
        self.jobs=jobs
        self.token=secrets.token_hex(24)
        self.origin=f"http://127.0.0.1:{self.server_port}"

    def handle_error(self, request, client_address):
        if isinstance(sys.exc_info()[1], (BrokenPipeError, ConnectionResetError, ConnectionAbortedError)):
            return
        super().handle_error(request, client_address)


class Handler(BaseHTTPRequestHandler):
    def log_message(self,*args):
        pass

    def _headers(self,status,size,content_type,csp=None):
        self.send_response(status)
        self.send_header("Content-Length",str(size))
        self.send_header("Content-Type",content_type)
        self.send_header("Cache-Control","no-store")
        self.send_header("X-Content-Type-Options","nosniff")
        self.send_header("Referrer-Policy","no-referrer")
        self.send_header("X-Frame-Options","SAMEORIGIN")
        if csp:self.send_header("Content-Security-Policy",csp)
        self.end_headers()

    def _json(self,status,value):
        body=json.dumps(value,ensure_ascii=False).encode("utf-8")
        self._headers(status,len(body),"application/json; charset=utf-8")
        self.wfile.write(body)

    def _asset(self,path):
        mime=mimetypes.guess_type(str(path))[0] or "application/octet-stream"
        csp="default-src 'none'; img-src 'self' data:; style-src 'unsafe-inline' 'self'; script-src 'unsafe-inline' 'self'; sandbox allow-scripts" if mime=="text/html" else None
        self._headers(200,path.stat().st_size,mime,csp)
        with path.open("rb") as src:
            while block:=src.read(65536):self.wfile.write(block)

    def _allowed_host(self):
        return self.headers.get("Host")==f"127.0.0.1:{self.server.server_port}"

    def do_GET(self):
        if not self._allowed_host():
            self._json(403,{"error":"仅支持本机工作台地址。"})
            return
        path=unquote(urlsplit(self.path).path)
        parts=path.strip("/").split("/")
        jobs=self.server.jobs
        try:
            if path=="/":
                body=STATIC.joinpath("index.html").read_text("utf-8").replace("__WORKBENCH_TOKEN__",html.escape(self.server.token)).encode("utf-8")
                self._headers(200,len(body),"text/html; charset=utf-8",
                    "default-src 'self'; img-src 'self' data:; style-src 'self'; script-src 'self'; object-src 'none'; frame-ancestors 'self'")
                self.wfile.write(body)
            elif path in ("/app.css","/app.js","/i18n.js"):
                asset=STATIC.joinpath(path[1:]).read_bytes()
                self._headers(200,len(asset),"text/css; charset=utf-8" if path.endswith(".css") else "application/javascript; charset=utf-8")
                self.wfile.write(asset)
            elif path=="/api/config":
                self._json(200,{"app":"PersonaQA","version":__version__,"cases":CASES,"methods":METHODS,"projects":PROJECTS,
                                "research_available":jobs.research_available,"key_available":jobs.key_available,
                                "browser_status":jobs.browser_status,"model_connection":jobs.model_connection,
                                "model_providers":PROVIDERS,"research_model_available":jobs.research_model_available,
                                "directory_picker_available":os.name=="nt","workflow_demo":DEMO_WORKFLOW,
                                "visual_preferences":jobs.visual_preferences})
            elif path=="/api/jobs":
                self._json(200,jobs.listing())
            elif path=="/api/comparisons":
                self._json(200,jobs.comparisons())
            elif len(parts)==3 and parts[:2]==["api","jobs"]:
                self._json(200,jobs.detail(parts[2]))
            elif len(parts)>=3 and parts[0]=="evidence":
                self._asset(contained(jobs.evidence(parts[1]),"/".join(parts[2:])))
            else:
                self._json(404,{"error":"未找到资源。"})
        except (FileNotFoundError,KeyError,ValueError):
            self._json(404,{"error":"记录或证据文件不存在。"})

    def do_POST(self):
        if not self._allowed_host() or self.headers.get("Origin")!=self.server.origin or self.headers.get("X-Workbench-Token")!=self.server.token:
            self._json(403,{"error":"请通过当前工作台页面提交任务。"})
            return
        try:
            path=urlsplit(self.path).path
            length=int(self.headers.get("Content-Length","0"))
            # Workflows can contain sixty steps with multiple candidate locators.
            # Keep smaller configuration and control requests on their original limit.
            limit=2*1024*1024 if path=="/api/jobs" else 16384
            if not 0 < length <= limit or self.headers.get_content_type()!="application/json":
                raise ValueError("无效的请求格式。")
            data=json.loads(self.rfile.read(length))
            parts=path.strip("/").split("/")
            if path=="/api/jobs":
                self._json(201,self.server.jobs.submit(data))
            elif path=="/api/config/key":
                if not isinstance(data,dict) or set(data)!={"key"} or not isinstance(data["key"],str):
                    raise ValueError("请填写有效的密钥。")
                available=self.server.jobs.set_key(data["key"])
                self._json(200,{"key_available":available})
            elif path=="/api/config/model":
                connection=self.server.jobs.set_model(data)
                self._json(200,{"model_connection":connection,"key_available":self.server.jobs.key_available,
                                "research_model_available":self.server.jobs.research_model_available})
            elif path=="/api/config/models":
                self._json(200,{"models":self.server.jobs.available_models(data)})
            elif path=="/api/config/preferences":
                self._json(200,{"visual_preferences":self.server.jobs.set_visual_preferences(data)})
            elif path=="/api/project/pick-directory":
                if data!={}:
                    raise ValueError("目录选择请求格式无效。")
                self._json(200,{"path":choose_project_directory()})
            elif len(parts)==4 and parts[:2]==["api","jobs"] and parts[3]=="cancel":
                self._json(200,self.server.jobs.cancel(parts[2]))
            else:self._json(404,{"error":"未知操作。"})
        except (ValueError,TypeError,KeyError) as exc:
            self._json(400,{"error":str(exc) if isinstance(exc,ValueError) else "参数或记录无效。"})
        except (OSError,RuntimeError):
            self._json(500,{"error":"本地工作台执行失败，请查看任务日志。"})


def main(argv=None):
    parser=argparse.ArgumentParser(prog="personaqa-workbench")
    parser.add_argument("--output",type=Path,default=Path("runs/workbench"))
    parser.add_argument("--workspace",type=Path,default=Path.cwd(),help="optional source workspace for research")
    parser.add_argument("--port",type=int,default=0)
    parser.add_argument("--no-open",action="store_true")
    args=parser.parse_args(argv)
    output=args.output.resolve()
    try:
        with single_instance(output):
            jobs=Jobs(output,args.workspace)
            address=output/".workbench-address.json"
            try:
                with Server(("127.0.0.1",args.port),jobs) as server:
                    address.write_text(json.dumps({"origin":server.origin}),encoding="utf-8")
                    print(f"PersonaQA Workbench {server.origin}",flush=True)
                    if not args.no_open:webbrowser.open(server.origin)
                    try:server.serve_forever(poll_interval=.25)
                    except KeyboardInterrupt:pass
            finally:
                jobs.close()
                address.unlink(missing_ok=True)
    except InstanceRunning:
        origin=active_workbench(output)
        if not origin:
            print("PersonaQA Workbench: this output folder is in use.",flush=True)
            return 2
        print(f"PersonaQA Workbench already running {origin}",flush=True)
        if not args.no_open:webbrowser.open(origin)
    return 0
