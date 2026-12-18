"""Evaluate W17 evidence from free navigation, without consulting reference routes."""

from collections import Counter

from .contracts import BY_STEP, CONTRACT
from .events import STEPS
from .policy import visible


def _phase(step):
    # Roles may be observed in either order within a tick, but crossing a
    # mutation boundary would change the meaning of those observations.
    tick = STEPS[step][1]
    if step.startswith("start_") or step == CONTRACT["trigger"]["step"]:
        return tick, 0
    if step == CONTRACT["claim"]["step"]:
        return tick, 2
    if step in ("after", "a_read", "b_read"):
        return tick, 3
    return tick, 1


def _checkpoints(events, run_id):
    if run_id is not None and (not isinstance(run_id, str) or not run_id.strip()):
        raise ValueError("invalid run ID")
    marked, unbound = {}, {}
    ids = set()
    phase = (-1, 0)
    for event in events:
        step = event.get("checkpoint")
        if step is None:
            continue
        if not isinstance(step, str) or step not in STEPS or step in marked or step in unbound:
            raise ValueError("unknown or repeated checkpoint")
        if (type(event.get("tick")) is not int
                or (event.get("role"), event["tick"], event.get("method")) != STEPS[step]
                or _phase(step) < phase):
            raise ValueError("invalid checkpoint role, tick, method or order")
        phase = _phase(step)
        uid = event.get("event_id")
        if not isinstance(uid, str) or not uid.strip() or uid in ids:
            raise ValueError("missing or duplicate checkpoint ID")
        ids.add(uid)
        # Stream identity belongs to the collector. 关联活动 is a business
        # observation and may itself be wrong, including at the deadline.
        current = event.get("run_id")
        if (not isinstance(current, str) or not current.strip()
                or (run_id is not None and current != run_id)
                or event.get("object_key") != CONTRACT["object_key"]
                or event.get("actor") != event["role"]):
            unbound[step] = uid
            continue
        run_id = current
        marked[step] = event
    return marked, unbound


def _describe(fields):
    return "，".join(f"{k}={v}" for k, v in fields.items()) or "缺少可见字段"


def _check(rule, fields, event):
    op, target = rule["op"], rule["value"]
    if op == "matches":
        if target.items() <= fields.items():
            return None
        confirmed = any(k in fields and fields[k] != v for k, v in target.items())
        return ("FAIL" if confirmed else "UNKNOWN"), _describe(target), _describe(fields)
    if op == "one_of":
        field = rule["field"]
        if field in fields and fields[field] not in target:
            return "FAIL", field + "=" + "或".join(target), _describe(fields)
        if rule["id"] == "before_claim" and fields.get("关联活动") != CONTRACT["object_key"]:
            return "UNKNOWN", "关联活动=" + CONTRACT["object_key"], _describe(fields)
        if field not in fields:
            return "UNKNOWN", "可读取" + field, _describe(fields)
        return None

    buttons, enabled = event.get("buttons"), event.get("enabled")
    required = op == "enabled"
    expected = f"“{target}”可用" if required else f"完成后“{target}”不可再次操作"
    if not all(isinstance(group, list) and all(isinstance(v, str) for v in group)
               for group in (buttons, enabled)):
        return "UNKNOWN", expected, "缺少控件可用性证据"
    if Counter(enabled) - Counter(buttons):
        raise ValueError("enabled controls inconsistent with visible controls")
    if required and target not in buttons:
        return "FAIL", expected, f"缺少“{target}”按钮"
    if required and target not in enabled:
        return "FAIL", expected, f"“{target}”已禁用"
    if not required and target in enabled:
        return "FAIL", expected, f"“{target}”仍可用"
    return None


def _issue(step, event):
    if event.get("status") != 200:
        return "read", "UNKNOWN", "页面状态可读取", f"HTTP {event.get('status')}"
    # Project only this role's visible business vocabulary. Never inspect links,
    # routes, model replies, variant names or another role's private fields.
    fields = (visible(event["role"], event)["fields"]
              if isinstance(event.get("fields"), dict) else {})
    gap = None
    for rule in BY_STEP[step]:
        # Missing prerequisites cannot establish a dependent violation. Other
        # independent rules on this same view may still be directly falsified.
        if gap and gap[0] in rule["depends_on"]:
            continue
        issue = _check(rule, fields, event)
        if issue:
            status, expected, observed = issue
            # Invalid starting data prevents a valid trial, not a failed transfer.
            if status == "FAIL" and event["tick"] >= 0:
                return rule["id"], status, expected, observed
            gap = gap or (rule["id"], "UNKNOWN", expected, observed)
    return gap


def evaluate(events: list[dict], *, run_id: str | None = None) -> dict:
    """Bind to the supplied run or the first valid W17 checkpoint."""
    marked, unbound = _checkpoints(events, run_id)
    findings = []

    def add(step, rule, status, expected, observed):
        role, tick, _ = STEPS[step]
        findings.append(dict(rule_id=f"{CONTRACT['object_key']}.{step}.{rule}", step=step,
                             role=role, tick=tick,
                             event_id=marked.get(step, {}).get("event_id", unbound.get(step)),
                             expected=expected, observed=observed, status=status))

    for step, event in marked.items():
        # If the operator never took the action, its postcondition is untested.
        if step in ("after", "b_read") and CONTRACT["claim"]["step"] not in marked:
            continue
        if step == "a_read" and CONTRACT["trigger"]["step"] not in marked:
            continue
        issue = _issue(step, event)
        if issue:
            add(step, *issue)
            if issue[0] == "cancelled" and issue[1] == "FAIL":
                break

    for step in unbound:
        add(step, "identity", "UNKNOWN", f"本次运行的 {CONTRACT['object_key']} 角色观察",
            "运行、对象或角色标识缺失或不一致")
    missing = next((step for step in STEPS if step not in marked and step not in unbound), None)
    if missing:
        add(missing, "missing", "UNKNOWN", "应有该步观察", "未记录检查点")
    if not findings:
        return dict(verdict="PASS", reason="已取证的交接、时序与回读均符合约定", findings=[])
    findings.sort(key=lambda f: f["status"] != "FAIL")
    first = findings[0]
    return dict(verdict=first["status"], reason=first["step"] + " " + first["observed"],
                findings=findings)
