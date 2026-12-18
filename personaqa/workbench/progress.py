"""Read confirmed job milestones from the CLI's staged or committed evidence."""

from __future__ import annotations

import json
from pathlib import Path

from ..events import STEPS
from ..fixtures.w17 import CASES

MODULES = ("dispatch", "browser", "evidence", "judge", "report")
TERMINAL = {
    "completed": ("completed", "执行结束，结果已保存。"),
    "defect": ("completed", "执行结束，已保存缺陷或回归差异。"),
    "unknown": ("completed", "执行结束，已保存有限证据。"),
    "drift": ("completed", "重放结束，已保存漂移结果。"),
    "cancelled": ("cancelled", "任务已取消，保留已记录证据。"),
    "interrupted": ("interrupted", "任务中断，保留已记录证据。"),
    "error": ("error", "执行异常，保留已记录证据。"),
}


def read_object(path: Path):
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def read_rows(path: Path):
    """Ignore a writer's unfinished final line during a polling request."""
    rows = []
    try:
        with path.open("rb") as source:
            for line in source:
                if not line.endswith(b"\n"):
                    break
                try:
                    obj = json.loads(line)
                except (ValueError, UnicodeError):
                    continue
                if isinstance(obj, dict):
                    rows.append(obj)
    except OSError:
        pass
    return rows


def completed_rows(evidence: Path):
    """A run file moves from .working into evidence on successful publication."""
    rows = {}
    for directory in (evidence / ".working", evidence):
        for item in read_rows(directory / "runs.jsonl"):
            case, attempt = item.get("case"), item.get("attempt")
            if (case in CASES and type(attempt) is int and attempt > 0
                    and item.get("verdict") in ("PASS", "FAIL", "UNKNOWN", "ERROR")):
                rows[case, attempt] = item
    return list(rows.values())


def latest_trace(evidence: Path, directory: str, excluded=()):
    """Select the latest trace, including a newly opened empty trace file."""
    candidates = []
    for root in (evidence / ".working", evidence):
        for trace in (root / directory).glob("*/events.jsonl"):
            if trace.parent.name in excluded:
                continue
            try:
                candidates.append((trace.stat().st_mtime_ns, trace))
            except OSError:
                continue
    for _, trace in sorted(candidates, key=lambda pair: pair[0], reverse=True):
        if trace.is_file():
            return True, read_rows(trace)
    return False, []


def current_event(events, *, case=None, attempt=None, kind=None):
    current = {"case": case, "attempt": attempt, "kind": kind,
               "role": None, "step": None, "tick": None}
    if events:
        event = events[-1]
        role = event.get("role")
        current.update(
            role=role if role in ("A", "B", "O") else None,
            step=event.get("checkpoint") or event.get("step"),
            tick=event.get("tick") if type(event.get("tick")) is int else None,
        )
    return current


def observation_state(evidence: Path, spec: dict, rows: list):
    kind = spec["kind"]
    published = not (evidence / ".working").exists()
    completed = {(row["case"], row["attempt"]) for row in rows}
    excluded = {row.get("run_id") for row in rows}
    case = spec.get("case")
    attempt = 1 if kind == "replay" else spec.get("attempt", 1)
    pending = None
    if kind == "suite":
        plan = [(name, n) for n in range(1, spec.get("repeat", 1) + 1)
                for name in CASES]
        pending = next((item for item in plan if item not in completed), None)
        if pending:
            case, attempt = pending
        elif rows:
            case, attempt = rows[-1]["case"], rows[-1]["attempt"]

    # The exploratory CLI stores the stream directly under .working.
    if spec.get("mode") == "explore":
        path = evidence / ".working" / "events.jsonl"
        if not path.is_file():
            path = evidence / "events.jsonl"
        exists, events = path.is_file(), read_rows(path)
        return exists, events, current_event(events, case=case, attempt=attempt, kind="explore")

    # Replay may launch an additional browser pass for the reduced witness.
    # Count it separately as observations, not as another completed run.
    if kind == "replay" and rows and not published:
        exists, events = latest_trace(evidence, "minimal")
        if exists and not any((p / "minimal.json").is_file()
                              for p in (evidence, evidence / ".working")):
            return exists, events, current_event(events, case=case, attempt=attempt, kind="minimal")

    exists, events = latest_trace(evidence, "traces", excluded)
    if not exists and rows and pending is None:
        events = rows[-1].get("events", [])
        if not isinstance(events, list):
            events = []
    return exists, events, current_event(events, case=case, attempt=attempt, kind="reference")


def module_states(stage, *, evidence=False, browser=False, report=False, result=False,
                  doctor=False):
    """Only mark work active after the job reaches an observable phase."""
    states = dict.fromkeys(MODULES, "waiting")
    if stage in ("starting", "executing"):
        states["dispatch"] = "active"
    elif stage != "queued":
        states["dispatch"] = "recorded"
    if stage in ("browser", "observing", "checking"):
        states["browser"] = "active"
    elif browser:
        states["browser"] = "recorded"
    if evidence:
        states["evidence"] = "recorded"
    if stage == "finalizing" and not doctor:
        states["judge"] = "active"
    elif result and not doctor:
        states["judge"] = "done" if stage == "completed" else "recorded"
    if stage == "completed":
        states["dispatch"] = "done"
        if evidence:
            states["evidence"] = "done"
        if browser:
            states["browser"] = "done"
    if report:
        states["report"] = "done"
    elif stage == "finalizing":
        states["report"] = "active"
    if stage in ("cancelled", "interrupted", "error"):
        for module, value in states.items():
            if value in ("active", "waiting"):
                states[module] = "stopped"
    return [{"id": module, "state": value} for module, value in states.items()]


def job_progress(job: dict, evidence: Path, *, comparison=None, doctor=None):
    spec = job["spec"]
    kind = spec["kind"]
    state = job["state"]
    active = state == "running"
    manifest = read_object(evidence / "manifest.json")
    phase, label, source = "starting", "任务已启动，等待执行证据。", "job"
    current, events, rows = None, [], []
    total, done, unit = 1, 0, "runs"
    report_ready = (evidence / "report.html").is_file()
    browser = "unknown"
    result = False

    if kind == "project":
        receipt=read_object(evidence/"progress.json")
        workflow=spec.get("test_mode")=="workflow"
        unit,source=("steps","workflow") if workflow else ("pages","project")
        maximum=len(spec.get("workflow",{}).get("steps",[])) if workflow else spec.get("max_pages",8)
        total=receipt.get("total",maximum)
        total=total if type(total) is int and 0<=total<=maximum else maximum
        recorded=receipt.get("done",0)
        done=min(total,max(0,recorded)) if type(recorded) is int else 0
        if done:
            browser="browser"
            result=bool(manifest.get("verdict"))
        phase,label={
            "preparing":("starting","正在准备项目与测试入口。"),
            "planning":("executing","正在按候选页面规划测试。"),
            "browsing":("observing" if done else "browser",
                        "正在执行角色业务步骤。" if workflow else "正在执行项目浏览器检查。"),
            "executing":("observing" if done else "browser","正在执行角色业务步骤。"),
            "verifying":("observing","正在校验角色业务断言。"),
            "reporting":("finalizing","正在生成项目测试报告。"),
            "finished":("finalizing","项目测试结果已记录。"),
        }.get(receipt.get("phase"),("starting","正在准备项目与测试入口。"))
        step=receipt.get("current")
        if workflow and isinstance(step,dict):
            current={"case":None,"attempt":None,"kind":"workflow","role":step.get("role"),
                     "step":step.get("step"),"tick":None,"action":step.get("action")}
        else:
            step=step.get("path") if isinstance(step,dict) else step
            if isinstance(step,str):
                current={"case":None,"attempt":None,"kind":"project","role":None,
                         "step":step,"tick":None}
        if manifest.get("verdict"):
            result=True
            phase,label="finalizing","项目测试结果已记录，等待报告保存。"
    elif kind == "research":
        comparison = comparison or {}
        total = (spec.get("repeat", 1) * len(spec.get("methods", ()))
                 * (2 if spec["project"] == "all" else 1)
                 * (2 if spec["variant"] == "both" else 1))
        done = min(total, comparison.get("rows", 0))
        result = bool(comparison.get("ready"))
        report_ready = result
        source = "research"
        phase, label = "executing", "研究矩阵执行中，按已保存的轮次统计。"
        # Results may include an error before a browser starts. Do not claim
        # a live browser or a model call from the mere existence of a job.
        if done >= total > 0:
            phase, label = "finalizing", "研究轮次已记录，等待汇总结果。"
    elif kind == "doctor":
        unit = "operation"
        done = int(isinstance(doctor, dict) and type(doctor.get("available")) is bool)
        source = "doctor"
        result = done == 1
        phase, label = "checking", "正在自检浏览器环境。"
        browser = "browser" if result and doctor.get("available") else "unknown"
    else:
        rows = completed_rows(evidence)
        exists, events, current = observation_state(evidence, spec, rows)
        if kind == "suite":
            total = len(CASES) * spec["repeat"]
        done = min(total, len(rows))
        # Explore runs use a single manifest, not a runs.jsonl file.
        if spec.get("mode") == "explore" and manifest.get("verdict") in ("PASS", "FAIL", "UNKNOWN", "ERROR"):
            done = 1
        result = bool(done or manifest.get("verdict"))
        if exists or events:
            browser = "browser" if events else "unknown"
            source = "trace"
            phase = "observing" if events else "browser"
            label = ("已记录浏览器观察，等待下一条证据。"
                     if events else "已创建采集目录，等待浏览器观察。")
        if done:
            source = "batch"
            browser = "browser" if any(row.get("browser_name") for row in rows) or events else "unknown"
            if done < total and not exists:
                phase, label = "browser", "已保存已完成轮次，等待下一次浏览器采集。"
        if done == total and not (kind == "replay" and current and current["kind"] == "minimal"):
            phase, label = "finalizing", "轮次已记录，等待校验和报告写入。"
        elif kind == "replay" and current and current["kind"] == "minimal":
            phase, label, source, browser = "observing", "精简重放证据采集中。", "trace", "browser"
        elif exists or events:
            source = "trace"

    if state == "queued":
        phase, label = "queued", "等待执行队列。"
    elif state in TERMINAL:
        phase, label = TERMINAL[state]

    progress = dict(done=done, total=total, unit=unit, phase=phase, current=current,
                    indeterminate=bool(active and (kind == "doctor" or total <= 1 or phase == "finalizing")))
    runtime = dict(stage=phase, label=label, source=source, engine=browser,
                   mode=kind if kind in ("research","project","doctor") else spec.get("mode", "reference"),
                   active_role=current["role"] if current and (phase == "observing" or
                               (current.get("kind")=="workflow" and phase in ("browser","executing"))) else None,
                   observations=done if kind=="project" else len(events),
                   planned_observations=len(STEPS) if current and current["kind"] == "reference" else None,
                   modules=module_states(phase, evidence=bool(events or (done and kind!="doctor")),
                                         browser=browser=="browser",
                                         report=report_ready, result=result, doctor=kind=="doctor"))
    return progress, runtime, events
