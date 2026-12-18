"""Portable W17 summaries. Never copy raw traces, page text or exception payloads."""

import json
from collections import Counter
from pathlib import Path
from xml.etree import ElementTree as ET

from .events import validate_batch
from .report.safe import STATES, VISIBLE, clean, first, replay_summary, screenshot, validate_view


def _event(out, event):
    entry = {k: event.get(k) for k in ("event_id", "step", "role", "tick", "method", "status", "monotonic_ms")}
    entry["fields"] = {k: clean(v) for k, v in event["fields"].items() if k in VISIBLE}
    for key in ("buttons", "enabled"):
        entry[key] = [clean(label) for label in event[key]]
    entry["screenshot"] = screenshot(out, event)
    return entry


def _run(out, run):
    row = {k: run[k] for k in ("run_id", "case", "attempt", "verdict", "execution_status", "incomplete")}
    row["events"] = [_event(out, e) for e in run["events"]]
    row["missing_screenshots"] = sum(
        event["screenshot"] is None and (run["engine"] == "browser" or bool(original.get("screenshot")))
        for event, original in zip(row["events"], run["events"])
    )
    row["findings"] = []
    for finding in run["findings"]:
        issue = {k: finding.get(k) for k in ("rule_id", "status", "step", "role", "tick", "event_id")}
        issue.update(expected=clean(finding["expected"]), observed=clean(finding["observed"]))
        row["findings"].append(issue)
    row["first_divergence"] = first(row)
    if row["execution_status"] == "ERROR":
        error = run.get("error", {})
        row["error"] = {key: clean(error[key]) for key in ("type", "stage", "last_step") if error.get(key)}
    return row


def _junit(report):
    counts = report["counts"]
    suite = ET.Element("testsuite", name="personaqa.w17." + report["engine"], tests=str(report["rows"]),
                       errors=str(report["execution_errors"]), failures=str(counts["FAIL"]),
                       skipped=str(counts["UNKNOWN"]))
    for row in report["runs"]:
        item = ET.SubElement(suite, "testcase", classname=suite.get("name"),
                             name=f"{row['case']}[{row['attempt']}]")
        if "error" in row:
            reason = " / ".join(row["error"].values()) or "W17 execution error"
            ET.SubElement(item, "error", type="ERROR", message=reason)
        # Failure evidence can predate a later automation error in the same attempt.
        if row["verdict"] in ("FAIL", "UNKNOWN"):
            issue = row["first_divergence"]
            message = "证据不足"
            if issue:
                message = (f"{issue['rule_id']} · {issue['role']} · {issue['step']} · "
                           f"预期「{issue['expected']}」 · 实际「{issue['observed']}」")
            tag = "failure" if row["verdict"] == "FAIL" else "skipped"
            ET.SubElement(item, tag, type=row["verdict"], message=message)
    ET.indent(suite)
    return ET.tostring(suite, encoding="utf-8", xml_declaration=True)


def export(out: Path, runs: list[dict], manifest: dict, *, evidence_root: Path | None = None) -> None:
    """Write JSON and JUnit from one batch without changing its judgments."""
    validate_view(runs, manifest)
    validate_batch(runs)
    rows = [_run(evidence_root or out, run) for run in runs]
    counts = Counter(row["verdict"] for row in rows)
    report = dict(schema_version="personaqa.report.v1", scenario="w17", engine=runs[0]["engine"],
                  rows=len(rows), counts={state: counts[state] for state in STATES},
                  execution_errors=sum(r["execution_status"] == "ERROR" for r in rows),
                  missing_screenshots=sum(r["missing_screenshots"] for r in rows), runs=rows)
    for key in ("personaqa", "app_build", "contract_hash", "started_utc"):
        if key in manifest:
            report[key] = clean(manifest[key])
    if replay := replay_summary(manifest):
        report["replay"] = replay
    document = json.dumps(report, ensure_ascii=False, allow_nan=False, indent=2) + "\n"
    xml = _junit(report)
    out.mkdir(exist_ok=True, parents=True)
    if any((out / name).is_symlink() for name in ("report.json", "junit.xml")):
        raise ValueError("linked report target")
    (out / "report.json").write_text(document, encoding="utf-8")
    (out / "junit.xml").write_bytes(xml)
