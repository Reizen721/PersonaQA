"""Interpret reviewed W17 clauses and retain the frozen v3 cross-check."""

from .events import STEPS
from .legacy import legacy
from .scenarios.w17 import SPEC, WAITING, available, matches

from .contracts import BY_STEP, FIELDS

_ORACLE = legacy("regression")


def _project(event):
    # Exclude labels, URLs, browser metadata, screenshots and unrelated fields.
    view = {k: event[k] for k in ("step", "role", "tick", "status", "buttons", "enabled") if k in event}
    view["fields"] = {k: v for k, v in event["fields"].items() if k in FIELDS}
    return view


def _display(fields):
    return "，".join(f"{k}={v}" for k, v in fields.items())


def _explain(event):
    """Locate the earliest evidence per step, independent of v3's short-circuit order."""
    step, fields = event["step"], event["fields"]
    rules = BY_STEP[step]
    if event["status"] != 200:
        expected = next((_display(r["value"]) for r in rules if r["op"] == "matches"), "可读取页面状态")
        return "UNKNOWN", "read", expected, f"HTTP {event['status']}"
    for rule in rules:
        op, target = rule["op"], rule["value"]
        if op == "matches":
            if not target.items() <= fields.items():
                missing = target.keys() - fields.keys()
                status = "UNKNOWN" if missing or event["tick"] < 0 else "FAIL"
                return status, "state", _display(target), _display(fields) or "无字段"
        elif op == "one_of":
            field = rule["field"]
            if field not in fields or (rule["id"] == "before_claim" and not WAITING.keys() <= fields.keys()):
                return "UNKNOWN", rule["id"], "可读取" + field, _display(fields) or "无字段"
            if fields[field] not in target:
                kind = "premature" if rule["id"] == "before_claim" else rule["id"]
                return "FAIL", kind, field + "=" + "或".join(target), _display(fields)
        else:
            required = op == "enabled"
            expectation = f"“{target}”可用" if required else f"完成后“{target}”不可再次操作"
            status = "UNKNOWN" if event["tick"] < 0 else "FAIL"
            if required and target not in event["buttons"]:
                return status, "missing", expectation, f"缺少“{target}”按钮"
            if "enabled" not in event:
                return "UNKNOWN", "availability", expectation, "缺少按钮可用性证据"
            if required and target not in event["enabled"]:
                return status, "disabled", expectation, f"“{target}”已禁用"
            if not required and target in event["enabled"]:
                return "FAIL", "repeat", expectation, f"“{target}”仍可用"


def _findings(by):
    """Report observed violations, avoiding fictitious consequences of skipped actions."""
    offer = by.get("poll2")
    can_claim = offer and matches(offer, SPEC["role_B_offer"]) and available(offer, SPEC["reference_control"])
    for step, (role, tick, _) in STEPS.items():
        if step == "claim" and not can_claim and step not in by:
            continue
        if step in ("after", "b_read") and "claim" not in by:
            continue
        event = by.get(step)
        if event is None:
            issue = ("UNKNOWN", "missing_event", "应有该步观察", "未记录事件")
        else:
            issue = _explain(event)
        if issue:
            status, rule, expected, observed = issue
            yield dict(rule_id=f"W17.{step}.{rule}", step=step, role=role, tick=tick,
                       event_id=event.get("event_id") if event else None,
                       expected=expected, observed=observed, status=status)
            if event is None or step in ("start_A", "before", "waiting"):
                break
            if step == "cancel" and rule == "state":
                break


def evaluate(events: list[dict]) -> dict:
    by = {}
    for event in events:
        step = event["step"]
        if step in by:
            raise ValueError(f"duplicate step: {step}")
        if step not in STEPS or (event["role"], event["tick"], event["method"]) != STEPS[step]:
            raise ValueError(f"invalid W17 observation: {step}")
        by[step] = _project(event)
    if list(by) != [step for step in STEPS if step in by]:
        raise ValueError("out-of-order W17 observations")
    verdict, reason = _ORACLE.check(list(by.values()))
    # Restore only the evidence reference after the oracle has returned.
    by = {e["step"]: dict(by[e["step"]], event_id=e.get("event_id")) for e in events}
    findings = list(_findings(by))
    # v3 checks the handoff after login. The product additionally requires
    # evidence of all three starting contexts before it may declare PASS.
    if verdict == "PASS" and findings:
        verdict = findings[0]["status"]
        reason = findings[0]["step"] + " " + findings[0]["observed"]
    return dict(verdict=verdict, reason=reason, findings=findings)
