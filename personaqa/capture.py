"""Record a single attempt, including partial evidence on execution failure."""

import json
import os
from pathlib import Path

from .browser import BrowserDriver
from .contracts import CONTRACT, FIELDS
from .events import new_id, validate_event
from .fixtures.w17 import Fixture
from .judge import evaluate
from .scenarios.w17 import collect, SPEC
from .timeline import correlate, delivery
from .records import initial, trajectory, Recorder


def write_json(path: Path, data):
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(data, ensure_ascii=False, allow_nan=False, indent=2) + "\n",
                         encoding="utf-8")
    temporary.replace(path)


def run_browser(out: Path, case: str, attempt: int, acquire_browser, *, playback=None):
    run_id = new_id()
    directory = out / "traces" / run_id
    directory.mkdir(parents=True)
    fixture = Fixture(case)
    row = dict(case=case, attempt=attempt, engine="browser", browser_name=None, browser_version=None,
               run_id=run_id, reset_hash=fixture.reset_hash, events=[], actions=[], execution_status="OK",
               trace_ref=f"traces/{run_id}/events.jsonl")
    driver = None
    stage = "launch"
    with (directory / "events.jsonl").open("x", encoding="utf-8") as trace:
        def record(event):
            validate_event(event)
            event.update(run_id=run_id, actor=event["role"], object_key=CONTRACT["object_key"],
                         kind="receipt" if event["method"] == "POST" else "observation",
                         view_id=event["step"], evidence_ref=event["screenshot"],
                         safe_fields={k: v for k, v in event["fields"].items() if k in FIELDS})
            trace.write(json.dumps(event, ensure_ascii=False, allow_nan=False) + "\n")
            trace.flush()
            os.fsync(trace.fileno())
            row["events"].append(event)

        try:
            browser = acquire_browser()
            row.update(browser_name=browser.browser_type.name, browser_version=browser.version)
            stage = "fixture"
            with fixture as site:
                stage = "contexts"
                driver = BrowserDriver(browser, site.url, directory)
                with driver:
                    stage = "collect"
                    recorder = Recorder(driver, site.advance, row)
                    if playback is None:
                        collect(recorder, recorder.advance, record)
                    else:
                        playback(recorder, recorder.advance, record)
                    stage = "cleanup"
        except Exception as exc:
            # Never export raw Playwright exceptions, which may include headers or URLs.
            row.update(execution_status="ERROR", error=dict(stage=stage, type=type(exc).__name__,
                       last_step=row["events"][-1]["step"] if row["events"] else None))

    row["instance_id"] = fixture.instance_id
    session = {k: row[k] for k in ("run_id", "browser_name", "browser_version", "instance_id")}
    if driver:
        session.update(driver.metadata)
    write_json(directory / "session.json", session)

    scope = dict(run_id=run_id, object_key=CONTRACT["object_key"])
    row["events"] = correlate(row["events"], **scope)
    row.update(initial_hash=initial(row["events"]), trajectory_hash=trajectory(row["events"]))
    row["delivery"] = delivery(row["events"], **scope, deadline=SPEC["deadline_inclusive"],
                               offer=SPEC["role_B_offer"], control=SPEC["reference_control"], closed=True)
    row.update(evaluate(row["events"]))
    if row["verdict"] == "PASS" and row["delivery"]["verdict"] != "PASS":
        raise ValueError("inconsistent delivery verdict")
    row["incomplete"] = not row["events"] or row["events"][-1]["step"] != "b_read"
    if row["execution_status"] == "ERROR":
        row["incomplete"] = True
        # Retain a confirmed business violation even if later observation failed.
        failure = next((f for f in row["findings"] if f["status"] == "FAIL"), None)
        row["verdict"] = "FAIL" if failure else "ERROR"
        row["reason"] = failure["observed"] if failure else f"{stage} / {row['error']['type']}"
    return row
