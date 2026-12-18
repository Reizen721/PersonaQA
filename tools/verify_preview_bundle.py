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
from urllib.error import HTTPError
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
    for name in ("OPENAI_API_KEY","ANTHROPIC_API_KEY","GEMINI_API_KEY","GOOGLE_API_KEY",
                 "PERSONAQA_MODEL_CONFIG","PYTHONPATH","PYTHONHOME","PLAYWRIGHT_BROWSERS_PATH"):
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
        assert not config["model_connection"]["configured"]
        assert set(config["model_providers"])=={"openai","openai-compatible","anthropic","gemini"}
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
        for provider in config["model_providers"]:
            endpoint="http://127.0.0.1:9999/v1" if provider=="openai-compatible" else ""
            receipt=api(origin,"/api/config/model",{"provider":provider,"model":"preview-model",
                        "key":dummy,"base_url":endpoint},token)
            assert receipt["model_connection"]["configured"] and receipt["model_connection"]["provider"]==provider
            assert dummy not in json.dumps(receipt)
        assert not api(origin,"/api/config/model",{"clear":True},token)["model_connection"]["configured"]
        for provider in ("configured","mock"):
            try:
                api(origin,"/api/jobs",{"kind":"case","mode":"explore","case":"base",
                    "controller":"single","provider":provider,"online_consent":True,
                    "allow_unknown_cost":True},token)
                raise AssertionError("An agent was admitted without a real model connection.")
            except HTTPError as denied:
                assert denied.code==400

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
        explore,script_progress=await_job(origin,api(origin,"/api/jobs",{
            "kind":"case","mode":"explore","case":"base","controller":"script"},token))
        script_manifest=json.loads((jobs/explore["id"]/"evidence"/"manifest.json").read_text("utf-8"))
        assert explore["state"]=="completed" and script_manifest["verdict"]=="PASS",script_manifest
        assert script_manifest["engine"]=="browser" and not script_manifest["provider"] and script_manifest["browser_closed"]
        assert script_manifest["model_calls"]==script_manifest["model_responses"]==script_manifest["charged_micros"]==0

        demo=root/"Portable project fixture"
        demo.mkdir()
        (demo/"index.html").write_text('<h1>PersonaQA sample</h1><a href="/about.html">About</a>',encoding="utf-8")
        (demo/"about.html").write_text('<h1>About the project</h1><a href="/">Home</a>',encoding="utf-8")
        project,project_progress=await_job(origin,api(origin,"/api/jobs",{
            "kind":"project","source":"local","target":str(demo),"serve_mode":"auto",
            "max_pages":2,"strategy":"script","checks":[{"path":"/","text":"PersonaQA sample"},
            {"path":"/about.html","text":"About the project"}]},token))
        assert project["state"]=="completed" and project["summary"]["verdict"]=="PASS",project
        project_manifest=json.loads((jobs/project["id"]/"evidence"/"manifest.json").read_text("utf-8"))
        assert project_manifest["engine"]=="browser" and project_manifest["n_pages"]==2
        assert project_manifest["model_calls"]==0
        assert (jobs/project["id"]/"evidence"/"report.html").is_file()
        contract=config["workflow_demo"]
        workflow_spec={"kind":"project","test_mode":"workflow","source":"demo","strategy":"script",
                       "workflow":contract}
        assert len(contract["roles"])==3 and len(contract["steps"])>10
        try:
            api(origin,"/api/jobs",{**workflow_spec,"strategy":"multi","provider":"configured",
                "online_consent":True,"allow_unknown_cost":True},token)
            raise AssertionError("A workflow agent was admitted without a real model.")
        except HTTPError as denied:
            assert denied.code==400
        workflow,workflow_progress=await_job(origin,api(origin,"/api/jobs",workflow_spec,token))
        assert workflow["state"]=="completed" and workflow["summary"]["verdict"]=="PASS",workflow
        assert workflow["summary"]["engine"]=="browser" and workflow["summary"]["model_calls"]==0
        assert workflow["progress"]["done"]==workflow["progress"]["total"]==len(contract["steps"])
        assert {"steps.json","roles.json","workflow.json","report.html"}<=set(workflow["files"])
        faulty,faulty_progress=await_job(origin,api(origin,"/api/jobs",{**workflow_spec,"demo_fault":True},token))
        assert faulty["state"]=="defect" and faulty["summary"]["verdict"]=="FAIL",faulty
        for entry in jobs.rglob("*"):
            if entry.is_file() and entry.suffix in (".json",".jsonl",".log"):
                assert dummy.encode() not in entry.read_bytes(),entry
        shutil.copytree(jobs,output/"workbench",ignore=shutil.ignore_patterns(".workbench.lock",".workbench-address.json"))
        (output/"progress.json").write_text(json.dumps({"doctor":doctor_progress,"case":run_progress,
                                                      "replay":replay_progress,"script":script_progress,
                                                      "project":project_progress,"workflow":workflow_progress,
                                                      "faulty_workflow":faulty_progress},ensure_ascii=False,indent=2),encoding="utf-8")
        visual_env=launcher_env()
        visual_env["PLAYWRIGHT_BROWSERS_PATH"]=str(root/"browsers")
        subprocess.run([root/"runtime"/"python.exe","-B",str(Path(__file__).resolve()),
                        "--visual-origin",origin,"--output",str(output/"ui")],
                       cwd=root,env=visual_env,check=True,timeout=90)
        return {"doctor":doctor["state"],"case":run["summary"],"replay":replay["state"],
                "single_instance":True,"credential_session_only":True,
                "archived_comparisons":{item["name"]:item["rows"] for item in archived},
                "no_model_agent_denied":True,"model_configuration_providers":config["model_providers"],
                "script_exploration":{key:script_manifest[key] for key in ("engine","controller","verdict","observations","model_calls")},
                "project":{key:project_manifest[key] for key in ("engine","verdict","n_pages","model_calls")},
                "workflow":{"healthy":workflow["summary"],"faulty":faulty["summary"],"declared_roles":len(contract["roles"]),
                            "declared_steps":len(contract["steps"])},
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
            page.locator('input[name="kind"][value="case"]').check()
            assert page.locator('#case-method option[value="single"]').is_disabled()
            assert page.locator('#case-method option[value="multi"]').is_disabled()
            page.locator('input[name="kind"][value="project"]').check()
            expect(page.locator("#project-fields")).to_be_visible()
            page.locator("#ui-language").select_option("en")
            expect(page.locator("html")).to_have_attribute("lang","en")
            # Exercise first-time setup through the visible form. The model list
            # is a synthetic browser response, and no inference request is made.
            page.locator("#setup-config-model").click()
            expect(page.locator("#model-base-url")).to_have_value("https://api.openai.com/v1")
            page.route("**/api/config/models",lambda route: route.fulfill(json={"models":["preview-model-a","preview-model-b"]}))
            dummy="sk-"+"preview_ui_dummy_"*3
            page.locator("#setup-key").fill(dummy)
            page.locator("#discover-models").click()
            expect(page.locator("#model-catalog-field")).to_be_visible()
            page.locator("#model-catalog").select_option("preview-model-a")
            expect(page.locator("#model-name")).to_have_value("preview-model-a")
            page.locator("#key-save").click()
            expect(page.locator("#setup-key-status")).to_have_text("Configured")
            expect(page.locator("#setup-key")).to_have_value("")
            expect(page.locator("#model-key-detail")).to_be_visible()
            assert not page.locator("#setup-key").evaluate("input => input.required")
            page.locator("#model-name").fill("preview-model-b")
            with page.expect_response(lambda response: response.url.endswith("/api/config/model") and response.status==200):
                page.locator("#key-save").click()
            expect(page.locator("#setup-model-detail")).to_have_text("OpenAI · preview-model-b")
            page.unroute("**/api/config/models")
            page.locator("#workflow-template").click()
            page.locator("#workflow-strategy").select_option("multi")
            expect(page.locator("#submit")).to_be_disabled()
            expect(page.locator("#run-readiness")).to_contain_text("Confirm live model calls")
            page.locator("#agent-consent").check()
            expect(page.locator("#run-readiness")).to_contain_text("pricing for the selected model is unknown")
            page.locator("#unknown-cost").check()
            expect(page.locator("#submit")).to_be_enabled()
            page.locator("#workflow-strategy").select_option("script")
            page.locator("#key-clear").click()
            expect(page.locator("#setup-key-status")).to_have_text("Not configured")
            page.locator("#setup-config-model").click()
            step=page.locator(".workflow-step").nth(2)
            step.locator("summary").click()
            secret="preview-private-input-omitted"
            step.locator(".workflow-sensitive input").check()
            step.locator(".workflow-value").fill(secret)
            assert secret not in step.locator("summary").inner_text()
            step.get_by_role("button",name="Duplicate",exact=True).click()
            expect(page.locator(".workflow-step")).to_have_count(19)
            duplicate=page.locator(".workflow-step").nth(3)
            expect(duplicate.locator(".workflow-value")).to_have_value("")
            with page.expect_download() as pending:
                page.locator("#workflow-export").click()
            draft=output/"draft-workflow.json"
            pending.value.save_as(draft)
            raw=draft.read_text("utf-8")
            assert secret not in raw and dummy not in raw
            exported=json.loads(raw)["contract"]["workflow"]["steps"]
            assert all(item["sensitive"] and item["value"]=="" for item in exported[2:4])
            page.locator("#workflow-reset").click()
            expect(page.locator("#project-source")).to_have_value("local")
            expect(page.locator(".workflow-step")).to_have_count(2)
            page.locator("#workflow-import").set_input_files(draft)
            expect(page.locator(".workflow-step")).to_have_count(19)
            expect(page.locator("#run-readiness")).to_contain_text("Re-enter the omitted sensitive input")
            expect(page.locator("#submit")).to_be_disabled()
            # Real replay plans list zero-based sensitive-input indexes. The
            # adjacent username fill must remain populated after import.
            replay=output/"sensitive-replay-plan.json"
            replay.write_text(json.dumps({"contract":{"source":"demo","strategy":"script","workflow":{
                "roles":[{"id":"A","name":"Requester"}],"steps":[
                    {"role":"A","action":"navigate","target":"/"},
                    {"role":"A","action":"fill","target":"#username","value":"fictional-user"},
                    {"role":"A","action":"fill","target":"#password","value":"","sensitive":True},
                    {"role":"A","action":"expect_text","value":"Ready"}]}},
                "sensitive_input_steps":[2]}),encoding="utf-8")
            page.locator("#workflow-import").set_input_files(replay)
            expect(page.locator(".workflow-step")).to_have_count(4)
            username=page.locator(".workflow-step").nth(1)
            password=page.locator(".workflow-step").nth(2)
            expect(username.locator(".workflow-value")).to_have_value("fictional-user")
            expect(username.locator(".workflow-value")).to_have_attribute("type","text")
            expect(password.locator(".workflow-value")).to_have_attribute("type","password")
            expect(password.locator(".workflow-value")).to_have_value("")
            password.locator(".workflow-value").fill("fictional-password")
            expect(page.locator("#submit")).to_be_enabled()
            page.locator("#workflow-reset").click()
            expect(page.locator("#run-readiness")).to_contain_text("absolute local project directory")
            page.locator("#theme-toggle").click()
            expect(page.locator("html")).to_have_attribute("data-theme","dark")
            page.screenshot(path=output/"05-english-dark-project.png",full_page=True)
            page.locator("#ui-language").select_option("zh-Hant")
            expect(page.locator("html")).to_have_attribute("lang","zh-Hant")
            page.wait_for_function("""async () => {
                const p=(await (await fetch('/api/config')).json()).visual_preferences;
                return p && p.language==='zh-Hant' && p.theme==='dark';
            }""",timeout=15000)
            page.reload()
            expect(page.locator("html")).to_have_attribute("lang","zh-Hant")
            expect(page.locator("html")).to_have_attribute("data-theme","dark")
            page.screenshot(path=output/"06-traditional-dark.png",full_page=True)
            page.locator("#ui-language").select_option("zh-CN")
            page.locator("#theme-toggle").click()
            expect(page.locator("html")).to_have_attribute("data-theme","light")
            page.wait_for_function("""async () => {
                const p=(await (await fetch('/api/config')).json()).visual_preferences;
                return p && p.language==='zh-CN' && p.theme==='light';
            }""",timeout=15000)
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
            page.locator('[data-page="about"]').click()
            expect(page.locator("#about-page")).to_be_visible()
            expect(page.locator("#about-page")).to_contain_text("Reizen721")
            expect(page.locator('#about-page a[href="https://github.com/Reizen721/PersonaQA/releases"]')).to_have_count(1)
            page.screenshot(path=output/"07-about.png",full_page=True)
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
                                                 "comparison_methods":9,"page_errors":errors,
                                                 "languages":["zh-CN","zh-Hant","en"],
                                                 "themes":["light","dark"],"visual_preferences_persisted":True,
                                                 "project_form":True,"agent_requires_model":True,"about":True,
                                                 "model_catalog_ui_mock":True,"saved_session_key_reuse":True,
                                                 "live_call_readiness":True,"draft_export_and_import":True,
                                                 "sensitive_draft_inputs_omitted":True,"duplicate_and_reset_workflow":True},indent=2),
                                      encoding="utf-8")


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--archive",type=Path)
    parser.add_argument("--output",type=Path,required=True)
    parser.add_argument("--version",default="0.3.0rc6")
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
