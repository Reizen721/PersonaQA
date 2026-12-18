"""A loopback-only HTTP interface and static workbench assets."""

import argparse
import html
import json
import mimetypes
import secrets
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib.resources import files
from pathlib import Path
from urllib.parse import unquote, urlsplit

from .jobs import Jobs, METHODS, PROJECTS
from ..fixtures.w17 import CASES

STATIC=files(__package__).joinpath("static")


def contained(root, relative):
    path=(root/relative).resolve()
    if not path.is_relative_to(root.resolve()) or not path.is_file():
        raise FileNotFoundError(relative)
    return path


class Server(ThreadingHTTPServer):
    daemon_threads=True

    def __init__(self, address, jobs):
        super().__init__(address,Handler)
        self.jobs=jobs
        self.token=secrets.token_hex(24)
        self.origin=f"http://127.0.0.1:{self.server_port}"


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
            elif path in ("/app.css","/app.js"):
                asset=STATIC.joinpath(path[1:]).read_bytes()
                self._headers(200,len(asset),"text/css; charset=utf-8" if path.endswith(".css") else "application/javascript; charset=utf-8")
                self.wfile.write(asset)
            elif path=="/api/config":
                self._json(200,{"cases":CASES,"methods":METHODS,"projects":PROJECTS,
                                "research_available":jobs.research_available,"key_available":jobs.key_available})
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
            length=int(self.headers.get("Content-Length","0"))
            if not 0 < length <= 16384 or self.headers.get_content_type()!="application/json":
                raise ValueError("无效的请求格式。")
            data=json.loads(self.rfile.read(length))
            path=urlsplit(self.path).path
            parts=path.strip("/").split("/")
            if path=="/api/jobs":
                self._json(201,self.server.jobs.submit(data))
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
    jobs=Jobs(args.output,args.workspace)
    try:
        with Server(("127.0.0.1",args.port),jobs) as server:
            print(f"PersonaQA Workbench {server.origin}",flush=True)
            if not args.no_open:webbrowser.open(server.origin)
            try:server.serve_forever(poll_interval=.25)
            except KeyboardInterrupt:pass
    finally:jobs.close()
