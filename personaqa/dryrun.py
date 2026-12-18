"""One first attempt per method and synthetic W17 task. Never eligible for blind scoring."""

from hashlib import sha256
import json
from pathlib import Path
from random import Random

from .budget import Ledger
from .capture import write_json
from .contracts import CONTRACT, digest
from .controllers.single import SIGNALS, prompt
from .explore import LIMITS, PROMPT_HASH, run, replay, timestamp
from .providers.openai import MODEL, MAX_OUTPUT, PRICES, OpenAI
from .records import fingerprint
from .snapshot import verify, BASE

CASES = ("base", "vague_shuffle", "deadline", "missing_cta", "claim_evaporates", "missing_evidence")
METHODS = ("script", "single", "multi")
SEED = 317
SOURCES = ("actions.py", "policy.py", "budget.py", "providers/__init__.py", "providers/openai.py",
           "controllers/single.py", "controllers/multi.py", "coordinator.py", "explore_browser.py",
           "explore.py", "explore_judge.py", "explore_replay.py", "dryrun.py", "browser.py",
           "fixtures/w17.py", "contracts/__init__.py")
STOP_ERRORS = {"AUTH_ERROR", "MODEL_UNAVAILABLE", "BAD_REQUEST", "ACCESS_DENIED",
               "MODEL_DRIFT", "QUOTA", "QUOTE_EXCEEDED", "NO_QUOTE"}


def components():
    root = Path(__file__).parent
    return {p: sha256((root / p).read_bytes()).hexdigest() for p in SOURCES}


def plan(provider, cap):
    if provider not in ("mock", "openai"):
        raise ValueError("unsupported provider")
    if provider == "openai" and (type(cap) is not int or cap < 1 or cap > 3_000_000):
        raise ValueError("live comparison needs an explicit batch limit of 1 to 3000000 micro-USD")
    if provider == "mock" and cap:
        raise ValueError("offline comparison cannot have a paid budget")
    rng = Random(SEED)
    tasks = []
    for n, case in enumerate(CASES, start=1):
        order = list(METHODS)
        rng.shuffle(order)
        for method in order:
            tasks.append(dict(case=case, controller=method, path=f"T{n:02d}-{method}"))
    return dict(schema="w17.dryrun.v1", created_utc=timestamp(), seed=SEED, tasks=tasks,
                component_sha256=components(),
                provider=provider, model=MODEL if provider == "openai" else None,
                engine="browser", probe="fixed", limits=LIMITS, cap_micros=cap or 0,
                max_output_tokens=MAX_OUTPUT, retries=1, prompt_hash=PROMPT_HASH,
                prompts={r: prompt(r) for r in ("A", "B")}, signals=SIGNALS,
                pricing_milli_usd_per_million=PRICES[MODEL] if provider=="openai" else None,
                pricing_source="https://developers.openai.com/api/docs/models/gpt-5.4-mini",
                contract_hash=digest(CONTRACT), blind_eligible=False,
                excluded=[dict(scenario="w17", case=c, reason="development_dryrun") for c in CASES])


def compare(out, provider="mock", cap=None):
    verify()
    frozen = plan(provider, cap)
    out = Path(out).resolve()
    if any(out.is_relative_to(p) for p in (BASE, BASE.parent/"reference")):
        raise ValueError("choose a fresh evidence directory")
    out.mkdir(parents=True, exist_ok=False)
    write_json(out/"plan.json", frozen)
    plan_hash = fingerprint(frozen)
    summary = dict(plan_hash=plan_hash, provider=provider, model=frozen["model"],
                   cap_micros=frozen["cap_micros"], runs=[], blind_eligible=False,
                   status="incomplete", started_utc=timestamp())
    write_json(out/"summary.json", summary)
    count = len(frozen["tasks"])
    batch = Ledger(max_actions=LIMITS["max_actions"]*count, max_calls=LIMITS["max_calls"]*count,
                   max_seconds=LIMITS["max_seconds"]*count, max_micros=frozen["cap_micros"])
    live = OpenAI() if provider == "openai" else None
    for task in frozen["tasks"]:
        if (fingerprint(json.loads((out/"plan.json").read_bytes())) != plan_hash or
                components() != frozen["component_sha256"]):
            raise ValueError("experiment plan changed")
        path = out/task["path"]
        method = task["controller"]
        first = run(path, task["case"], method, parent=batch,
                    provider=live if method != "script" else None)
        details = {k: first[k] for k in ("run_id","verdict","reason","status","error","actions","calls",
                    "model_calls","model_responses","charged_micros","held_micros","observations")}
        row = dict(**task, **details, replay="NOT_RUN", replay_path=None)
        summary["runs"].append(row)
        audit = batch.snapshot()
        summary.update(charged_micros=audit["charged_micros"], held_micros=audit["held_micros"],
                       calls=audit["calls"], model_calls=sum(r["model_calls"] for r in summary["runs"]),
                       model_responses=sum(r["model_responses"] for r in summary["runs"]))
        write_json(out/"budget.json", audit)
        write_json(out/"summary.json", summary)
        if first["status"] == "complete":
            repeat = task["path"]+"-replay"
            try:
                second = replay(path, out/repeat)
                row.update(replay=second["replay"], replay_path=repeat)
            except (ValueError, KeyError, OSError, RuntimeError) as exc:
                row.update(replay="ERROR", replay_error=type(exc).__name__)
        write_json(out/"summary.json", summary)
        print(task["path"], row["verdict"], row["error"] or "-", row["replay"],
              row["model_responses"], summary["charged_micros"], summary["held_micros"], flush=True)
        if row["error"] in STOP_ERRORS or audit["stopped"]:
            break
    complete = len(summary["runs"]) == count and all(
        r["status"] == "complete" and r["replay"] == "REPRODUCED" and
        (not live or r["controller"] == "script" or r["model_responses"] > 0)
        for r in summary["runs"])
    summary.update(status="complete" if complete else "incomplete", finished_utc=timestamp())
    write_json(out/"summary.json", summary)
    from .explore_report import render
    render(out, summary)
    return summary
