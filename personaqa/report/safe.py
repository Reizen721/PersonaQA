"""Shared validation and redaction for local W17 reports."""

import re
from hashlib import sha256

from ..events import STEPS, validate_event


VISIBLE = {"报名状态", "候补状态", "关联活动", "已报名", "已占名额", "临时预留"}
STATES = {"FAIL": "业务违规", "PASS": "通过", "UNKNOWN": "证据不足", "ERROR": "执行异常"}
_PRIVATE = re.compile(
    r"""(?i)\b(?:cookies?|set-cookie|authorization|storage_?state|password|sid|session(?:_?id)?|"""
    r"""demo|(?:access[_-]?|refresh[_-]?)?token|api[_-]?key|secret)["']?\s*[:=]"""
    r"|\bbearer\s+\S+|\b[a-f0-9]{32}\b|@|https?://"
)


def clean(value):
    """Collapse control characters and remove credential-like strings before encoding."""
    if not isinstance(value, (str, int, float)):
        return "—"
    text = "".join(c for c in " ".join(str(value).split()) if c.isprintable())
    if _PRIVATE.search(text):
        return "已隐藏敏感字段"
    return text


def screenshot(out, event):
    name = (event.get("screenshot") or "").replace("\\", "/")
    if not re.fullmatch(r"traces/[a-zA-Z0-9_-]+/[a-zA-Z0-9_.-]+\.png", name) or clean(name) != name:
        return None
    if event.get("run_id") and name.split("/")[1] != event["run_id"]:
        return None
    path = out.resolve() / name
    if path.resolve() != path or not path.is_file():
        return None
    digest = event.get("screenshot_sha256")
    if digest and sha256(path.read_bytes()).hexdigest() != digest:
        return None
    return name


def first(run):
    """Missing observations remain separate from confirmed business violations."""
    return next((f for f in run["findings"] if f["status"] == run["verdict"]), None)


def replay_summary(manifest):
    replay = manifest.get("replay")
    if replay is None:
        return None
    if not isinstance(replay, dict) or replay.get("status") not in ("REPRODUCED", "DRIFT", "REJECTED"):
        raise ValueError("invalid replay status")
    gaps = replay.get("missing_evidence", [])
    if not isinstance(gaps, list):
        raise ValueError("invalid replay evidence")
    return dict(status=replay["status"], source_run_id=clean(replay.get("source_run_id", "")),
                missing_evidence_count=len(gaps))


def _identifier(value):
    return isinstance(value, str) and re.fullmatch(r"[a-zA-Z0-9_.-]{1,128}", value) and clean(value) == value


def _validate_view(row):
    if not isinstance(row.get("case"), str) or not re.fullmatch(r"[a-z][a-z0-9_]{0,79}", row["case"]):
        raise ValueError("invalid W17 case")
    if not _identifier(row.get("run_id")) or type(row.get("attempt")) is not int or not 1 <= row["attempt"] <= 3:
        raise ValueError("invalid run ID or attempt")
    state, execution = row.get("verdict"), row.get("execution_status")
    if state not in tuple(STATES) or execution not in ("OK", "ERROR") or type(row.get("incomplete")) is not bool:
        raise ValueError("invalid result")
    if (state == "PASS" and (execution != "OK" or row["incomplete"])) or (state == "ERROR" and execution != "ERROR"):
        raise ValueError("conflicting business and execution status")
    if not isinstance(row.get("events"), list) or not isinstance(row.get("findings"), list):
        raise ValueError("events and findings must be lists")
    if not isinstance(row.get("error", {}), dict):
        raise ValueError("invalid error information")
    events = {}
    for event in row["events"]:
        validate_event(event)
        if (event["step"] in events or ("event_id" in event and not _identifier(event["event_id"]))
                or event.get("run_id", row["run_id"]) != row["run_id"]):
            raise ValueError("invalid event reference")
        if event.get("screenshot") is not None and not isinstance(event["screenshot"], str):
            raise ValueError("invalid screenshot reference")
        if "controls" in event:
            controls = event["controls"]
            if (not isinstance(controls, list)
                    or any(not isinstance(c, dict) or type(c.get("is_enabled")) is not bool for c in controls)
                    or [c.get("label") for c in controls] != event["buttons"]
                    or [c["label"] for c in controls if c["is_enabled"]] != event["enabled"]):
                raise ValueError("inconsistent control states")
        events[event["step"]] = event
    for issue in row["findings"]:
        if (not isinstance(issue, dict) or issue.get("status") not in ("UNKNOWN", "FAIL")
                or not _identifier(issue.get("rule_id")) or type(issue.get("tick")) is not int
                or not all(isinstance(issue.get(k), str) for k in ("expected", "observed", "step"))):
            raise ValueError("invalid finding")
        step = issue["step"]
        if (step not in STEPS or (issue.get("role"), issue["tick"]) != STEPS[step][:2]
                or issue.get("event_id") != events.get(step, {}).get("event_id")
                or (issue["status"] == "FAIL" and step not in events)):
            raise ValueError("finding does not match its event")
    if (state == "FAIL" and not first(row)) or (state == "PASS" and row["findings"]):
        raise ValueError("findings inconsistent with verdict")


def validate_view(runs, manifest):
    """Require safe identifiers for local links, shell examples and XML attributes."""
    if (not isinstance(runs, list) or not runs or not isinstance(manifest, dict)
            or any(not isinstance(row, dict) for row in runs)):
        raise ValueError("report requires a non-empty batch and manifest")
    engine = runs[0].get("engine")
    if (engine not in ("browser", "http", "mock") or manifest.get("engine", engine) != engine
            or manifest.get("scenario", "w17") != "w17" or manifest.get("rows", len(runs)) != len(runs)
            or any(row.get("engine") != engine for row in runs)):
        raise ValueError("report source or size mismatch")
    for row in runs:
        _validate_view(row)
    if (len({r["run_id"] for r in runs}) != len(runs)
            or len({(r["case"], r["attempt"]) for r in runs}) != len(runs)):
        raise ValueError("duplicate run ID or attempt")
