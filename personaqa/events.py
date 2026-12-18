"""W17 v1 JSONL validation. A valid trace does not establish browser provenance."""

import json
import math
from collections import Counter
from uuid import uuid4


# Ordered reference protocol. Tick -1 denotes observations before cancellation.
STEPS = {
    "start_A": ("A", -1, "GET"),
    "start_B": ("B", -1, "GET"),
    "start_O": ("O", -1, "GET"),
    "before": ("O", -1, "GET"),
    "waiting": ("B", -1, "GET"),
    "cancel": ("A", 0, "POST"),
    "pre0": ("O", 0, "GET"),
    "poll0": ("B", 0, "GET"),
    "pre1": ("O", 1, "GET"),
    "poll1": ("B", 1, "GET"),
    "reserved": ("O", 2, "GET"),
    "poll2": ("B", 2, "GET"),
    "claim": ("B", 2, "POST"),
    "after": ("O", 2, "GET"),
    "a_read": ("A", 2, "GET"),
    "b_read": ("B", 2, "GET"),
}


def new_id() -> str:
    return str(uuid4())


def _require_text(value, key):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{key} must be a nonempty string")


def validate_event(event: dict) -> None:
    if not isinstance(event, dict) or "case" in event or "expect" in event:
        raise ValueError("expected an event object without case labels")
    step = event.get("step")
    if not isinstance(step, str) or step not in STEPS:
        raise ValueError(f"invalid step: {step!r}")
    for key, value in zip(("role", "tick", "method"), STEPS[step]):
        if type(event.get(key)) is not type(value) or event[key] != value:
            raise ValueError(f"{step}: expected {key}={value!r}")
    status = event.get("status")
    if type(status) is not int or not 100 <= status <= 599:
        raise ValueError(f"{step}: invalid HTTP status")
    fields = event.get("fields")
    if not isinstance(fields, dict) or not all(
        isinstance(k, str) and isinstance(v, str) for k, v in fields.items()
    ):
        raise ValueError(f"{step}: fields must map strings to strings")
    for key in ("buttons", "enabled", "links"):
        items = event.get(key)
        if not isinstance(items, list) or not all(isinstance(item, str) for item in items):
            raise ValueError(f"{step}: {key} must be a list of strings")
    if Counter(event["enabled"]) - Counter(event["buttons"]):
        raise ValueError(f"{step}: enabled controls must be present in buttons")
    if "event_id" in event:
        _require_text(event["event_id"], "event_id")
    elapsed = event.get("monotonic_ms", 0)
    if type(elapsed) not in (int, float) or elapsed < 0 or not math.isfinite(elapsed):
        raise ValueError(f"{step}: invalid monotonic_ms")


def validate_run(run: dict) -> None:
    if not isinstance(run, dict):
        raise ValueError("expected a run object")
    for key in ("run_id", "case"):
        _require_text(run.get(key), key)
    if type(run.get("attempt")) is not int or run["attempt"] not in (1, 2, 3):
        raise ValueError("attempt must be 1, 2 or 3")
    verdict, engine = run.get("verdict"), run.get("engine")
    if verdict not in ("PASS", "FAIL", "UNKNOWN", "ERROR"):
        raise ValueError("invalid verdict")
    if engine not in ("browser", "http", "mock"):
        raise ValueError("invalid engine")
    events = run.get("events")
    if not isinstance(events, list):
        raise ValueError("events must be a list")
    if "browser_version" not in run:
        raise ValueError("missing browser_version")
    version = run["browser_version"]
    if engine == "browser":
        # A failed launch has no version and cannot yield any browser observations.
        if not (verdict == "ERROR" and not events and version is None):
            _require_text(version, "browser_version")
    elif version is not None:
        raise ValueError("only browser runs may record a browser_version")

    incomplete = run.get("incomplete", False)
    if type(incomplete) is not bool or (incomplete and verdict == "PASS"):
        raise ValueError("invalid incomplete flag or incomplete PASS")
    ids, steps = set(), []
    elapsed = 0
    for event in events:
        validate_event(event)
        if event.get("run_id", run["run_id"]) != run["run_id"]:
            raise ValueError("event belongs to a different run_id")
        if "event_id" in event:
            if event["event_id"] in ids:
                raise ValueError("duplicate event_id")
            ids.add(event["event_id"])
        if event["step"] in steps:
            raise ValueError(f"duplicate step: {event['step']}")
        steps.append(event["step"])
        if event.get("monotonic_ms", elapsed) < elapsed:
            raise ValueError("monotonic_ms moved backwards")
        elapsed = event.get("monotonic_ms", elapsed)

    expected = list(STEPS)
    if "claim" not in steps:
        expected.remove("claim")
    if incomplete or verdict == "ERROR":
        expected = expected[:len(steps)]
    if steps != expected:
        raise ValueError(f"missing or out-of-order steps: {steps!r}")


def validate_batch(runs: list[dict]) -> None:
    if not runs:
        raise ValueError("empty batch")
    ids, attempts = set(), set()
    for run in runs:
        validate_run(run)
        key = run["case"], run["attempt"]
        if run["run_id"] in ids:
            raise ValueError(f"duplicate run_id: {run['run_id']}")
        if key in attempts:
            raise ValueError(f"duplicate case and attempt: {key!r}")
        ids.add(run["run_id"])
        attempts.add(key)


def dumps(run: dict) -> str:
    validate_run(run)
    return json.dumps(run, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


def _unique_keys(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key: {key}")
        result[key] = value
    return result


def loads(line: str) -> dict:
    run = json.loads(line, object_pairs_hook=_unique_keys)
    validate_run(run)
    return run
