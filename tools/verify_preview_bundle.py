"""Exercise an extracted Windows preview with its bundled runtime only."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import queue
import re
import shutil
import subprocess
import tempfile
import threading
import time
from urllib.request import Request, urlopen
from zipfile import ZipFile


def unpack(archive, target):
    with ZipFile(archive) as bundle:
        for entry in bundle.infolist():
            path=PurePosixPath(entry.filename)
            if path.is_absolute() or ".." in path.parts or any(":" in part or "\\" in part for part in path.parts):
                raise ValueError(f"Unsafe path in preview: {entry.filename}")
        bundle.extractall(target)


def launcher_env():
    env={**os.environ,"PYTHONUTF8":"1","PYTHONIOENCODING":"utf-8"}
    for name in ("OPENAI_API_KEY","PYTHONPATH","PYTHONHOME","PLAYWRIGHT_BROWSERS_PATH"):
        env.pop(name,None)
    return env


def api(origin, path, data=None, token=None):
    headers={}
    body=None
    if data is not None:
        body=json.dumps(data).encode("utf-8")
        headers={"Content-Type":"application/json","Origin":origin,"X-Workbench-Token":token}
    with urlopen(Request(origin+path,data=body,headers=headers),timeout=20) as response:
        return json.load(response)


def await_job(origin, job, timeout=180):
    deadline=time.monotonic()+timeout
    seen=[]
    while time.monotonic()<deadline:
        result=api(origin,"/api/jobs/"+job["id"])
        seen.append({"state":result["state"],"progress":result.get("progress"),"runtime":result.get("runtime")})
        if result["state"] not in ("queued","running"):
            return result,seen
        time.sleep(.2)
    raise TimeoutError("Preview job did not finish.")


def verify_launcher(root, output):
    """Launch the actual .cmd, use the local API, and verify evidence and replay."""
    process=subprocess.Popen(["cmd.exe","/d","/c","Start-PersonaQA.cmd","--no-open"],
                             cwd=root,env=launcher_env(),stdout=subprocess.PIPE,stderr=subprocess.STDOUT,
                             encoding="utf-8",errors="replace",creationflags=subprocess.CREATE_NO_WINDOW)
    messages=queue.Queue()
    def pump():
        for line in process.stdout:
            messages.put(line)
    threading.Thread(target=pump,daemon=True).start()
    lines=[]
    try:
        origin=None
        deadline=time.monotonic()+90
        while time.monotonic()<deadline:
            try:
                line=messages.get(timeout=1)
                lines.append(line)
                match=re.search(r"PersonaQA Workbench (http://127\.0\.0\.1:\d+)",line)
                if match:
                    origin=match.group(1)
                    break
            except queue.Empty:
                if process.poll() is not None:
                    break
        if origin is None:
            raise RuntimeError("Portable launcher did not start:\n"+"".join(lines)[-4000:])
        with urlopen(origin,timeout=10) as response:
            page=response.read().decode("utf-8")
        token=re.search(r'<meta name="workbench-token" content="([^"]+)">',page).group(1)
        config=api(origin,"/api/config")
        assert config["app"]=="PersonaQA" and config["version"]=="0.3.0rc3"
        assert len(config["cases"])==28 and not config["research_available"] and not config["key_available"]
        archived=api(origin,"/api/comparisons")
        assert {item["name"]:item["rows"] for item in archived}=={
            "generations-sol-final":72, "generation-probes-sol-final":36,
            "generation-probes-sol-retry":2},archived
        assert all(item["ready"] and item["rows"]==item["planned"] for item in archived)

        second=subprocess.run(["cmd.exe","/d","/c","Start-PersonaQA.cmd","--no-open"],cwd=root,
                              env=launcher_env(),capture_output=True,text=True,encoding="utf-8",
                              errors="replace",timeout=35,creationflags=subprocess.CREATE_NO_WINDOW)
        assert second.returncode==0 and f"already running {origin}" in second.stdout,second.stdout

        dummy="sk-"+"preview_dummy_"*3
        assert api(origin,"/api/config/key",{"key":dummy},token)=={"key_available":True}
        assert api(origin,"/api/config/key",{"key":""},token)=={"key_available":False}

        doctor,doctor_progress=await_job(origin,api(origin,"/api/jobs",{"kind":"doctor"},token))
        assert doctor["state"]=="completed",doctor
        assert api(origin,"/api/config")["browser_status"]["available"] is True
        assert doctor["progress"]["done"]==doctor["progress"]["total"]==1
        run,run_progress=await_job(origin,api(origin,"/api/jobs",{"kind":"case","mode":"reference","case":"base"},token))
        assert run["state"]=="completed" and run["summary"]["verdict"]=="PASS",run
        assert run["summary"]["observations"]>0 and run["summary"]["n_differences"]==0
        assert run["progress"]["done"]==run["progress"]["total"]==1
        with urlopen(origin+f"/evidence/{run['id']}/report.html",timeout=10) as response:
            assert b"PersonaQA" in response.read()
        replay,replay_progress=await_job(origin,api(origin,"/api/jobs",{"kind":"replay","source":run["id"],"case":"base"},token))
        assert replay["state"]=="completed",replay
        jobs=root/"runs"/"workbench"
        assert json.loads((jobs/replay["id"]/"evidence"/"replay.json").read_text("utf-8"))["status"]=="REPRODUCED"
        for entry in jobs.rglob("*"):
            if entry.is_file() and entry.suffix in (".json",".jsonl",".log"):
                assert dummy.encode() not in entry.read_bytes(),entry
        shutil.copytree(jobs,output/"workbench",ignore=shutil.ignore_patterns(".workbench.lock",".workbench-address.json"))
        (output/"progress.json").write_text(json.dumps({"doctor":doctor_progress,"case":run_progress,
                                                      "replay":replay_progress},ensure_ascii=False,indent=2),encoding="utf-8")
        return {"doctor":doctor["state"],"case":run["summary"],"replay":replay["state"],
                "single_instance":True,"credential_session_only":True,
                "archived_comparisons":{item["name"]:item["rows"] for item in archived}}
    finally:
        if process.poll() is None:
            subprocess.run(["taskkill","/PID",str(process.pid),"/T","/F"],capture_output=True,timeout=20)


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--archive",type=Path,required=True)
    parser.add_argument("--output",type=Path,required=True)
    parser.add_argument("--full",action="store_true")
    args=parser.parse_args()
    archive=args.archive.resolve()
    output=args.output.resolve()
    output.mkdir(parents=True)
    with tempfile.TemporaryDirectory(prefix="PersonaQA portable ") as temp:
        root=Path(temp)/"Fresh preview"
        root.mkdir()
        unpack(archive,root)
        python=root/"runtime"/"python.exe"
        assert python.is_file() and (root/"browsers").is_dir()
        result=verify_launcher(root,output)
        if args.full:
            env=launcher_env()
            env["PLAYWRIGHT_BROWSERS_PATH"]=str(root/"browsers")
            full=output/"full"
            command=[python,"-B","-m","personaqa","suite","--scenario","w17","--engine","browser",
                     "--repeat","3","--out",str(full)]
            with (output/"suite.log").open("wb") as log:
                subprocess.run(command,cwd=root,env=env,stdout=log,stderr=subprocess.STDOUT,check=True,timeout=900)
            manifest=json.loads((full/"manifest.json").read_text("utf-8"))
            assert manifest["counts"]=={"PASS":30,"FAIL":51,"UNKNOWN":3},manifest
            assert manifest["observations"]==1329 and manifest["n_differences"]==0
            result["full"]=manifest
    with archive.open("rb") as stream:
        result.update(status="VERIFIED",archive=archive.name,sha256=hashlib.file_digest(stream,"sha256").hexdigest())
    (output/"verification.json").write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding="utf-8")
    print("Portable preview verified:",result["archive"],flush=True)


if __name__=="__main__":
    main()
