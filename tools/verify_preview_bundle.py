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


def verify_launcher(root, output, version):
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
        assert config["app"]=="PersonaQA" and config["version"]==version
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
        mock_runs={}
        mock_progress={}
        for controller in ("single","multi"):
            explore,observed=await_job(origin,api(origin,"/api/jobs",{
                "kind":"case","mode":"explore","case":"base","controller":controller,"provider":"mock"},token))
            manifest=json.loads((jobs/explore["id"]/"evidence"/"manifest.json").read_text("utf-8"))
            assert explore["state"]=="completed" and manifest["verdict"]=="PASS",manifest
            assert manifest["engine"]=="browser" and manifest["provider"]=="mock" and manifest["browser_closed"]
            assert manifest["model_calls"]==manifest["model_responses"]==manifest["charged_micros"]==0
            mock_runs[controller]={key:manifest[key] for key in (
                "engine","provider","controller","verdict","observations","model_calls","charged_micros")}
            mock_progress[controller]=observed
        for entry in jobs.rglob("*"):
            if entry.is_file() and entry.suffix in (".json",".jsonl",".log"):
                assert dummy.encode() not in entry.read_bytes(),entry
        shutil.copytree(jobs,output/"workbench",ignore=shutil.ignore_patterns(".workbench.lock",".workbench-address.json"))
        (output/"progress.json").write_text(json.dumps({"doctor":doctor_progress,"case":run_progress,
                                                      "replay":replay_progress,"mock":mock_progress},ensure_ascii=False,indent=2),encoding="utf-8")
        visual_env=launcher_env()
        visual_env["PLAYWRIGHT_BROWSERS_PATH"]=str(root/"browsers")
        subprocess.run([root/"runtime"/"python.exe","-B",str(Path(__file__).resolve()),
                        "--visual-origin",origin,"--output",str(output/"ui")],
                       cwd=root,env=visual_env,check=True,timeout=90)
        return {"doctor":doctor["state"],"case":run["summary"],"replay":replay["state"],
                "single_instance":True,"credential_session_only":True,
                "archived_comparisons":{item["name"]:item["rows"] for item in archived},
                "mock_exploration":mock_runs,
                "visual":json.loads((output/"ui"/"checks.json").read_text("utf-8"))}
    finally:
        if process.poll() is None:
            subprocess.run(["taskkill","/PID",str(process.pid),"/T","/F"],capture_output=True,timeout=20)


def verify_ui(origin, output):
    """Use the bundled browser to exercise the actual desktop and mobile UI."""
    from playwright.sync_api import expect, sync_playwright

    output.mkdir(parents=True,exist_ok=True)
    errors=[]
    with sync_playwright() as playwright:
        browser=playwright.chromium.launch(headless=True)
        try:
            page=browser.new_page(viewport={"width":1440,"height":1000},device_scale_factor=1)
            page.on("pageerror",lambda error: errors.append(str(error)))
            page.goto(origin)
            expect(page.locator("#setup-browser-status")).to_have_text("已验证",timeout=15000)
            expect(page.locator("#setup-example")).to_be_enabled()
            page.screenshot(path=output/"01-setup.png",full_page=True)
            page.locator('[data-page="comparison"]').click()
            expect(page.locator("#comparison-page")).to_be_visible()
            archived_option=page.locator('#comparison-batch option[value^="generations-sol-final"]')
            expect(archived_option).to_have_count(1,timeout=10000)
            page.locator("#comparison-batch").select_option(value=archived_option.get_attribute("value"))
            expect(page.locator("#comparison-rows tr")).to_have_count(9,timeout=10000)
            page.screenshot(path=output/"02-comparison.png",full_page=True)
            page.locator('[data-page="history"]').click()
            expect(page.locator("#history-page")).to_be_visible()
            page.screenshot(path=output/"03-history.png",full_page=True)
            mobile=browser.new_page(viewport={"width":375,"height":820},device_scale_factor=1,
                                    reduced_motion="reduce",is_mobile=True,has_touch=True)
            mobile.on("pageerror",lambda error: errors.append(str(error)))
            mobile.goto(origin)
            expect(mobile.locator("#setup-browser-status")).to_have_text("已验证",timeout=15000)
            assert mobile.evaluate("document.documentElement.scrollWidth <= window.innerWidth"),"Mobile page overflows horizontally"
            mobile.screenshot(path=output/"04-mobile.png",full_page=True)
            assert not errors,errors
        finally:
            browser.close()
    (output/"checks.json").write_text(json.dumps({"status":"PASS","desktop":True,"mobile":True,
                                                 "comparison_methods":9,"page_errors":errors},indent=2),
                                      encoding="utf-8")


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--archive",type=Path)
    parser.add_argument("--output",type=Path,required=True)
    parser.add_argument("--version",default="0.3.0rc4")
    parser.add_argument("--visual-origin")
    parser.add_argument("--full",action="store_true")
    args=parser.parse_args()
    if args.visual_origin:
        verify_ui(args.visual_origin,args.output.resolve())
        return
    if not args.archive:
        parser.error("--archive is required")
    archive=args.archive.resolve()
    output=args.output.resolve()
    output.mkdir(parents=True)
    with tempfile.TemporaryDirectory(prefix="PersonaQA portable ") as temp:
        root=Path(temp)/"Fresh preview"
        root.mkdir()
        unpack(archive,root)
        python=root/"runtime"/"python.exe"
        assert python.is_file() and (root/"browsers").is_dir()
        result=verify_launcher(root,output,args.version)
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
