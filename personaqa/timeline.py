"""Correlate observations by immutable stream identity and inspect W17 delivery."""

import json
import math
from collections import Counter

from .events import STEPS


def _text(value):
    return isinstance(value, str) and bool(value.strip())


def _check_position(event):
    sequence, role = event.get("sequence"), event.get("role")
    tick, ms, step = event.get("tick"), event.get("monotonic_ms"), event.get("step")
    if type(sequence) is not int or sequence < 1 or not _text(event.get("event_id")):
        raise ValueError("invalid event ID or sequence")
    if role not in ("A", "B", "O") or event.get("actor") != role:
        raise ValueError("unrecognized or mismatched actor")
    if type(tick) is not int or tick < -1 or not _text(step):
        raise ValueError("invalid logical time or step")
    if type(ms) not in (int, float) or ms < 0 or not math.isfinite(ms):
        raise ValueError("invalid monotonic time")
    if step in STEPS and (role, tick) != STEPS[step][:2]:
        raise ValueError("unexpected role or tick for W17 step")
    # Observations beyond the frozen schedule may still document lateness.
    if step.startswith("poll") and (role != "B" or tick < 0 or step != f"poll{tick}"):
        raise ValueError("invalid delivery observation")


def correlate(events, *, run_id: str, object_key: str) -> list[dict]:
    """Return one ordered stream without merging same-title objects or filling gaps.

    Every role shares the run's sequence space. An exact retransmission retains
    the same event ID, sequence and payload. Conflicting evidence is invalid.
    """
    if not _text(run_id) or not _text(object_key):
        raise ValueError("missing stream identity")
    slots, ids = {}, set()
    for event in events:
        if not _text(event.get("run_id")) or not _text(event.get("object_key")):
            raise ValueError("missing event stream identity")
        if (event["run_id"], event["object_key"]) != (run_id, object_key):
            continue
        _check_position(event)
        sequence = event["sequence"]
        if sequence in slots:
            # JSON equality distinguishes bool, int and float even when Python == does not.
            old = json.dumps(slots[sequence], sort_keys=True, allow_nan=False)
            if old != json.dumps(event, sort_keys=True, allow_nan=False):
                raise ValueError("conflicting events at the same sequence")
            continue
        if event["event_id"] in ids:
            raise ValueError("event ID reused at another sequence")
        ids.add(event["event_id"])
        slots[sequence] = event
    ordered = [slots[n] for n in sorted(slots)]
    if any(a["monotonic_ms"] > b["monotonic_ms"] for a, b in zip(ordered, ordered[1:])):
        raise ValueError("monotonic time moved backwards")
    return ordered


def _inspect(event, offer, control):
    fields = event.get("fields")
    if (event.get("status") != 200 or not isinstance(fields, dict)
            or not all(isinstance(fields.get(k), str) for k in offer)):
        return "UNKNOWN", "missing_fields"
    if not offer.items() <= fields.items():
        return "FAIL", "wrong_offer"
    buttons, enabled = event.get("buttons"), event.get("enabled")
    if not all(isinstance(items, list) and all(map(_text, items)) for items in (buttons, enabled)):
        return "UNKNOWN", "missing_controls"
    if Counter(enabled) - Counter(buttons):
        raise ValueError("enabled controls not visible")
    if control not in buttons:
        return "FAIL", "absent"
    if control not in enabled:
        return "FAIL", "disabled"
    return "PASS", "available"


def delivery(events, *, run_id: str, object_key: str, deadline: int, offer: dict,
             control: str, closed: bool = False) -> dict:
    """Check B's offer at the inclusive deadline, independently of other rules.

    A short live prefix may still progress. Set closed=True once collection ends.
    Later observations cannot repair a failed or unobserved deadline.
    """
    if (type(deadline) is not int or deadline < 0 or not isinstance(offer, dict)
            or not offer or not all(map(_text, offer.values())) or not _text(control)):
        raise ValueError("invalid delivery contract")
    stream = correlate(events, run_id=run_id, object_key=object_key)
    polls = {}
    for event in stream:
        if event["step"].startswith("poll"):
            tick = event["tick"]
            if tick in polls:
                raise ValueError("multiple delivery observations for one tick")
            polls[tick] = event

    observed = polls.get(deadline)
    if observed:
        verdict, reason = _inspect(observed, offer, control)
    elif closed or any(e["tick"] >= deadline for e in stream):
        verdict, reason = "UNKNOWN", "missing_deadline"
    else:
        verdict, reason = "PENDING", "before_deadline"
    late = None
    if verdict != "PASS":
        late = next((polls[t]["event_id"] for t in sorted(polls)
                     if t > deadline and _inspect(polls[t], offer, control)[0] == "PASS"), None)
    return dict(verdict=verdict, reason=reason, event_id=observed["event_id"] if observed else None,
                late_event_id=late)
