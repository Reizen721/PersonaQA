"""Persistent, serialized local test jobs using the existing CLI."""

from __future__ import annotations

import json
import os
import re
import signal
import subprocess
import sys
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from statistics import median

from ..fixtures.w17 import CASES
from .progress import completed_rows, job_progress

METHODS = ("script", "weak_prompt", "strong_prompt", "single_agent",
           "multi_agent", "multi_optimized", "multi_negotiated_v2",
           "multi_negotiated_v3", "multi_planner_v4")
PROJECTS = ("ZenAnalysis", "PersonalSite")
SEEDED_PROBES = {"csv_quoted","clean_median","clean_minmax","report_title",
                 "home_post","archive_post","search_zen","theme"}
ACTIVE = {"queued", "running"}
API_KEY = re.compile(r"sk-[A-Za-z0-9_-]{24,}")


def now():
    return datetime.now(timezone.utc).isoformat()


def load(path, default=None):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def write(path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(temp, path)


def integer(value, low, high, label):
    if type(value) is not int or not low <= value <= high:
        raise ValueError(f"{label} 必须在 {low}–{high} 范围内。")
    return value


def choose(value, options, label):
    if value not in options:
        raise ValueError(f"无效的{label}。")
    return value


def live_job(spec):
    return spec.get("provider") == "openai" or (
        spec.get("kind") == "research" and any(m != "script" for m in spec.get("methods", ())))


def doctor_result(path):
    """The doctor prints a single JSON object, optionally after launcher output."""
    try:
        with path.open("rb") as source:
            source.seek(max(0, path.stat().st_size - 16384))
            log = source.read().decode("utf-8", "replace").strip()
    except OSError:
        return None
    # Indented JSON starts at a line boundary. Retain only verified doctor
    # output rather than deriving availability from an exit code or a log phrase.
    for start in re.finditer(r"(?m)^\{", log):
        try:
            result = json.loads(log[start.start():])
        except ValueError:
            continue
        if isinstance(result, dict) and type(result.get("available")) is bool:
            return result
    return None


def aggregate(rows):
    groups = {}
    for row in rows:
        method = str(row.get("method", "unknown"))
        project, variant = row.get("project"), row.get("version")
        if project not in PROJECTS or variant not in ("original", "variant"):
            continue
        group = groups.setdefault((project,variant,method),
                                  {"project": project,"version":variant,"method":method,
                                   "n":0,"strict":0,"errors":0,"milestones_passed":0,
                                   "milestones_total":0,"times":[]})
        group["n"] += 1
        group["strict"] += row.get("strict") is True
        group["errors"] += bool(row.get("error"))
        marks = row.get("milestones", {})
        if isinstance(marks, dict):
            group["milestones_passed"] += sum(v is True for v in marks.values())
            group["milestones_total"] += len(marks)
        seconds = row.get("wall_seconds")
        if isinstance(seconds, (int,float)) and seconds >= 0:
            group["times"].append(seconds)
    result = []
    for item in groups.values():
        times = item.pop("times")
        item["median_seconds"] = round(median(times), 1) if times else None
        result.append(item)
    return sorted(result, key=lambda g:(g["project"],g["version"],
                   METHODS.index(g["method"]) if g["method"] in METHODS else len(METHODS)))


def generation_results(folder):
    results = load(folder/"results.json")
    design = load(folder/"design.json", {})
    if not isinstance(results,list):
        results = [item for p in folder.glob("*/*/*/*/summary.json")
                   if isinstance(item:=load(p),dict)]
    planned = design.get("jobs", [])
    probes="probe_budget" in design
    groups=probe_aggregate(results) if probes else aggregate(results)
    return {"rows": len(results),"planned":len(planned),"groups":groups,"kind":"probes" if probes else "workflow",
            "ready":(folder/"results.json").is_file(),"usage":load(folder/"usage.json",{})}


def probe_aggregate(rows):
    groups={}
    for row in rows:
        p,v,m=row.get("project"),row.get("version"),row.get("method")
        if p not in PROJECTS or v not in ("original","variant") or m not in METHODS:continue
        group=groups.setdefault((p,v,m),{"project":p,"version":v,"method":m,"n":0,
            "selected":0,"seed_hits":0,"seed_n":0,"original_findings":0,"errors":0,"browser_errors":0,"times":[]})
        observed=row.get("observed",{})
        group["n"]+=1
        group["selected"]+=len(observed)
        group["errors"]+=bool(row.get("error"))
        group["browser_errors"]+=sum(x=="ERROR" for x in observed.values())
        if v=="variant":
            group["seed_n"]+=4
            group["seed_hits"]+=sum(k in SEEDED_PROBES and value=="FAIL" for k,value in observed.items())
        else:group["original_findings"]+=sum(value=="FAIL" for value in observed.values())
        if isinstance(row.get("wall_seconds"),(int,float)):group["times"].append(row["wall_seconds"])
    result=[]
    for group in groups.values():
        times=group.pop("times")
        group["median_seconds"]=round(median(times),1) if times else None
        result.append(group)
    return sorted(result,key=lambda r:(r["project"],r["version"],METHODS.index(r["method"])))


class Jobs:
    def __init__(self, directory, workspace=None):
        self.directory = directory.resolve()
        self.directory.mkdir(parents=True, exist_ok=True)
        self.workspace = workspace.resolve() if workspace else None
        self.jobs = {}
        self.process = None
        self.active = None
        self.condition = threading.Condition(threading.RLock())
        self.closing = False
        key = os.environ.get("OPENAI_API_KEY", "").strip()
        self._key = key if API_KEY.fullmatch(key) else ""
        for path in self.directory.glob("*/job.json"):
            job = load(path)
            if isinstance(job,dict) and re.fullmatch(r"[a-f0-9]{32}",path.parent.name) and job.get("id")==path.parent.name:
                if job.get("state") in ACTIVE:
                    job.update(state="interrupted",finished=now(),message="上次工作台退出，任务未确认完成。")
                    write(path,job)
                self.jobs[job["id"]]=job
        self.worker = threading.Thread(target=self._worker, daemon=True)
        self.worker.start()

    @property
    def key_available(self):
        with self.condition:
            return bool(self._key)

    def set_key(self, value: str):
        """Configure a session-only credential. Format validation costs no API call."""
        if not isinstance(value, str):
            raise ValueError("请输入 API 密钥。")
        value = value.strip()
        if value and not API_KEY.fullmatch(value):
            raise ValueError("API 密钥格式无效，应为 sk- 开头的密钥。")
        with self.condition:
            if value != self._key and any(j["state"] in ACTIVE and live_job(j["spec"])
                                          for j in self.jobs.values()):
                raise ValueError("在线任务仍在队列中或运行中，请完成或取消该任务后更换密钥。")
            self._key = value
            return bool(self._key)

    @property
    def browser_status(self):
        with self.condition:
            job = next((dict(j) for j in sorted(self.jobs.values(), key=lambda r:r["created"], reverse=True)
                        if j["spec"]["kind"] == "doctor"), None)
        result = {"state": "unknown", "available": None, "checked": None,
                  "browser_version": None, "detail": None}
        if job is None:
            return result
        if job["state"] in ACTIVE:
            result.update(state="checking", detail="环境自检已排队或运行。")
            return result
        info = doctor_result(self.directory / job["id"] / "run.log")
        if info and job["state"] not in ("cancelled", "interrupted"):
            result.update(state="available" if info["available"] else "unavailable",
                          available=info["available"], checked=job.get("finished"),
                          browser_version=info.get("browser_version"),
                          detail=info.get("detail"))
        else:
            result.update(state="error", checked=job.get("finished"), detail="自检未返回可确认的浏览器状态。")
        return result

    @property
    def research_root(self):
        return self.workspace/"artifacts/project-benchmark" if self.workspace else None

    @property
    def research_available(self):
        root=self.research_root
        if not root or not (self.workspace/"experiments/project_bench/generations.py").is_file():
            return False
        required=(root/"sources/ZenAnalysis/frontend/dist/index.html",
                  root/"mutants/ZenAnalysis/dist/index.html",root/"sources/PersonalSite/index.html",
                  root/"mutants/PersonalSite/index.html",root/"cdn/manifest.json")
        return all(p.is_file() for p in required)

    def path(self, job_id):
        if job_id not in self.jobs:
            raise KeyError(job_id)
        return self.directory/job_id

    def evidence(self, job_id):
        return self.path(job_id)/"evidence"

    def persist(self, job):
        write(self.directory/job["id"]/"job.json",job)

    def submit(self, spec):
        if not isinstance(spec,dict):
            raise ValueError("任务格式错误。")
        kind=choose(spec.get("kind"),("suite","case","research","replay","doctor"),"任务类型")
        clean={"kind":kind}
        if kind=="suite":
            clean["repeat"]=integer(spec.get("repeat",1),1,3,"重复次数")
        if kind=="case":
            clean["case"]=choose(spec.get("case"),CASES,"测试场景")
            clean["mode"]=choose(spec.get("mode","reference"),("reference","explore"),"执行模式")
            clean["controller"]=choose(spec.get("controller","script"),("script","single","multi"),"控制器")
            clean["provider"]=choose(spec.get("provider","mock"),("mock","openai"),"模型接口")
            if clean["mode"]=="reference" and (clean["controller"]!="script" or clean["provider"]!="mock"):
                raise ValueError("固定回归使用无需模型的脚本。")
            if clean["provider"]=="openai":
                if clean["controller"]=="script" or not self.key_available:
                    raise ValueError("在线智能体需要预先配置 OPENAI_API_KEY。")
                clean["max_micros"]=integer(spec.get("max_micros"),1,100_000_000,"费用微美元上限")
        if kind=="research":
            if not self.research_available:
                raise ValueError("工作区尚未准备两个项目的原版、变体及静态资源镜像。")
            clean["project"]=choose(spec.get("project","all"),("all",*PROJECTS),"项目")
            clean["research_mode"]=choose(spec.get("research_mode","workflow"),("workflow","probes"),"对照目标")
            clean["variant"]=choose(spec.get("variant","both"),("both","original","variant"),"版本")
            methods=spec.get("methods")
            if not isinstance(methods,list) or not methods or len(set(methods))!=len(methods) or any(m not in METHODS for m in methods):
                raise ValueError("请选择至少一种有效执行策略。")
            clean["methods"]=methods
            clean["repeat"]=integer(spec.get("repeat",1),1,3,"重复次数")
            if any(m!="script" for m in methods) and (not self.key_available or spec.get("online_consent") is not True):
                raise ValueError("模型对照需配置 API 密钥并确认本次在线调用。")
        if kind=="replay":
            source=self.jobs.get(spec.get("source"))
            if not source or source["state"] not in ("completed","defect","unknown") or source["spec"]["kind"] not in ("case","suite"):
                raise ValueError("请选择已保存的 W17 测试记录。")
            clean["source"]=source["id"]
            source_spec=source["spec"]
            clean["case"]=choose(spec.get("case",source_spec.get("case")),CASES,"案例")
            clean["attempt"]=integer(spec.get("attempt",1),1,source_spec.get("repeat",1),"重复轮次")
            clean["mode"]=source_spec.get("mode","reference")
            if source_spec["kind"]=="case" and clean["case"]!=source_spec["case"]:
                raise ValueError("所选案例与原始记录不符。")
        job={"id":uuid.uuid4().hex,"created":now(),"state":"queued","spec":clean,
             "started":None,"finished":None,"exit_code":None}
        with self.condition:
            if live_job(clean) and not self._key:
                raise ValueError("在线任务需要先配置 API 密钥。")
            self.jobs[job["id"]]=job
            self.persist(job)
            self.condition.notify()
        return self.detail(job["id"])

    def command(self, job):
        spec=job["spec"]
        out=self.evidence(job["id"])
        command=[sys.executable,"-X","utf8","-B","-m","personaqa"]
        kind=spec["kind"]
        if kind=="doctor":
            return command+["doctor","--json"]
        if kind=="suite":
            return command+["suite","--scenario","w17","--engine","browser","--repeat",str(spec["repeat"]),"--out",str(out)]
        if kind=="case":
            command+=["run","--scenario","w17","--engine","browser","--case",spec["case"],"--mode",spec["mode"],
                      "--controller",spec["controller"],"--provider",spec["provider"],"--out",str(out)]
            if spec["provider"]=="openai":command+=["--max-micros",str(spec["max_micros"])]
            return command
        if kind=="replay":
            return command+["replay","--batch",str(self.evidence(spec["source"])),"--case",spec["case"],
                            "--attempt",str(spec["attempt"]),"--mode",spec["mode"],"--out",str(out)]
        module="experiments.project_bench.generation_probes" if spec.get("research_mode")=="probes" else "experiments.project_bench.generations"
        return [sys.executable,"-X","utf8","-B","-m",module,"--out",str(out),
                "--repeats",str(spec["repeat"]),"--workers","2","--methods",*spec["methods"],
                "--variants",*(("original","variant") if spec["variant"]=="both" else (spec["variant"],)),
                "--projects",*(PROJECTS if spec["project"]=="all" else (spec["project"],))]

    def _worker(self):
        while True:
            with self.condition:
                self.condition.wait_for(lambda:self.closing or any(j["state"]=="queued" for j in self.jobs.values()))
                if self.closing:return
                job=next(j for j in self.jobs.values() if j["state"]=="queued")
                job.update(state="running",started=now())
                self.active=job["id"]
                self.persist(job)
            exit_code=None
            try:
                env={**os.environ,"PYTHONUTF8":"1","PYTHONIOENCODING":"utf-8","PYTHONDONTWRITEBYTECODE":"1"}
                env.pop("OPENAI_API_KEY",None)
                flags={"creationflags":getattr(subprocess,"CREATE_NEW_PROCESS_GROUP",0)|getattr(subprocess,"CREATE_NO_WINDOW",0)} if os.name=="nt" else {"start_new_session":True}
                with (self.path(job["id"])/"run.log").open("wb") as log:
                    with self.condition:
                        if job["state"]=="cancelled":
                            self.active=None
                            continue
                        if live_job(job["spec"]):
                            env["OPENAI_API_KEY"] = self._key
                        self.process=subprocess.Popen(self.command(job),cwd=self.workspace,env=env,
                                                      stdout=log,stderr=subprocess.STDOUT,**flags)
                        process=self.process
                    exit_code=process.wait()
            except (OSError,ValueError,RuntimeError) as exc:
                job["message"]=f"无法启动任务（{type(exc).__name__}）。"
            finally:
                with self.condition:
                    self.process=None
                    self.active=None
                    if job["state"]!="cancelled":
                        job["state"]=self._classify(job,exit_code)
                    job.update(exit_code=exit_code,finished=now())
                    self.persist(job)

    def _classify(self,job,code):
        kind=job["spec"]["kind"]
        evidence=self.evidence(job["id"])
        if kind=="research":
            return "completed" if code==0 and (evidence/"results.json").is_file() else "error"
        if kind=="doctor":
            return "completed" if code==0 else "error"
        if job["spec"].get("mode")=="explore" and kind=="case":
            manifest=load(evidence/"manifest.json",{})
            return {"PASS":"completed","FAIL":"defect","UNKNOWN":"unknown","ERROR":"error"}.get(manifest.get("verdict"),"error")
        if kind=="suite":
            return "completed" if code==0 else "defect" if code==1 else "error"
        if kind=="replay":
            return {0:"completed",1:"drift"}.get(code,"error")
        return {0:"completed",1:"defect",2:"unknown"}.get(code,"error")

    def _terminate(self,process):
        if process.poll() is not None:return
        if os.name=="nt":
            subprocess.run(["taskkill","/PID",str(process.pid),"/T","/F"],capture_output=True,timeout=10)
        else:
            try:os.killpg(process.pid,signal.SIGTERM)
            except ProcessLookupError:pass
        try:process.wait(timeout=5)
        except subprocess.TimeoutExpired:process.kill()

    def cancel(self,job_id):
        with self.condition:
            job=self.jobs[job_id]
            if job["state"] not in ACTIVE:return self.detail(job_id)
            if self.active==job_id and self.process:
                self._terminate(self.process)
            job.update(state="cancelled",finished=now())
            self.persist(job)
            self.condition.notify()
            return self.detail(job_id)

    def detail(self,job_id):
        with self.condition:
            job=dict(self.jobs[job_id])
        evidence=self.evidence(job_id)
        log=self.path(job_id)/"run.log"
        if log.is_file():
            with log.open("rb") as f:
                f.seek(max(0,log.stat().st_size-6000))
                job["log"]=f.read().decode("utf-8","replace")
        else:job["log"]=""
        manifest=load(evidence/"manifest.json",{})
        job["summary"]={k:manifest[k] for k in ("status","verdict","counts","observations","n_differences",
                            "execution_errors","reason","model","model_calls","browser_versions","case","controller")
                            if k in manifest}
        for name in ("report.html","manifest.json","results.json","diff.json","replay.json","junit.xml",
                     "findings.json","events.jsonl","runs.jsonl","decisions.json"):
            if (evidence/name).is_file():job.setdefault("files",[]).append(name)
        if job["spec"]["kind"]=="research":
            job["comparison"]=generation_results(evidence)
        progress,runtime,events=self.activity(job)
        job.update(progress=progress,runtime=runtime)
        if job["spec"]["kind"] in ("case","replay","suite"):
            if job["spec"]["kind"] != "suite":
                # Final reference runs carry verdict on the complete row.
                rows=completed_rows(evidence)
                if rows:
                    job["summary"].update(verdict=rows[-1].get("verdict"),reason=rows[-1].get("reason"))
            committed=not (evidence/".working").exists()
            keys=("step","checkpoint","role","tick","fields","status")
            if committed:
                keys+=("screenshot",)
            job["events"]=[{k:e[k] for k in keys if k in e}
                           for e in events[-24:] if isinstance(e,dict)]
        return job

    def activity(self, job):
        evidence=self.evidence(job["id"])
        comparison=job.get("comparison")
        if comparison is None and job["spec"]["kind"]=="research":
            comparison=generation_results(evidence)
        doctor=doctor_result(self.path(job["id"])/"run.log") if job["spec"]["kind"]=="doctor" else None
        return job_progress(job,evidence,comparison=comparison,doctor=doctor)

    def listing(self):
        with self.condition:
            jobs=[dict(j) for j in sorted(self.jobs.values(),key=lambda r:r["created"],reverse=True)]
        for job in jobs:
            if job["state"] in ACTIVE:
                progress,runtime,_=self.activity(job)
                job.update(progress=progress,runtime=runtime)
        return jobs

    def comparisons(self):
        root=self.research_root
        if root is None or not root.is_dir():return []
        batches=sorted([*root.glob("generations-*"),*root.glob("generation-probes-*")],reverse=True)
        return [{"name":p.name,**generation_results(p)} for p in batches
                if p.is_dir() and (p/"design.json").is_file()]

    def close(self):
        with self.condition:
            self.closing=True
            if self.active and self.jobs[self.active]["state"] in ACTIVE:self.cancel(self.active)
            self.condition.notify()
        self.worker.join(timeout=15)
