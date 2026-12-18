"""The boundary between synthetic W17 pages and untrusted operators."""

import re
from .contracts import CONTRACT, FIELDS

ROLES = tuple(CONTRACT["participants"])
OPS = ("choose", "back", "refresh", "wait", "finish", "abstain")
BUTTON = {item["actor"]: item["control"] for item in (CONTRACT["trigger"], CONTRACT["claim"])}
# Only display text in the local Chinese workshop vocabulary. Omit URLs, ids,
# headers, CSS attributes, page source, arbitrary prose and diagnostic details.
_TERM = re.compile(r"[\u4e00-\u9fff ·、0-9]{1,36}|W[0-9]{2}")
_ALLOWED = {"A": {"报名状态"}, "B": {"候补状态", "关联活动"},
            "O": {"已报名", "已占名额", "临时预留"}}


def term(value):
    return isinstance(value, str) and _TERM.fullmatch(value) is not None


def visible(role, event):
    if role not in ROLES or event.get("role") != role:
        raise ValueError("unauthorized observation")
    fields = {k: v for k, v in event["fields"].items()
              if k in FIELDS and k in _ALLOWED[role] and term(v)}
    title = event.get("heading")
    return dict(actor=role, heading=title if term(title) else "", fields=fields,
                readable=event["status"] == 200)


def permitted(role, target, event, enabled):
    label = target.get("label")
    if set(target) != {"label", "kind"} or not term(label) or not event["status"] == 200:
        return False
    if target["kind"] == "link":
        return role == "B" and event["links"].count(label) == 1
    if (target["kind"] != "button" or not enabled or BUTTON.get(role) != label
            or event["enabled"].count(label) != 1):
        return False
    fields = event["fields"]
    if role == "B":
        return fields.get("候补状态") == "待确认" and fields.get("关联活动") == CONTRACT["object_key"]
    return role == "A" and fields.get("报名状态") == "已报名"


def valid_action(action):
    if type(action) is not dict or action.get("op") not in OPS:
        return False
    keys = {"op", "observation_id"}
    if action["op"] == "choose":
        keys.add("target_id")
    return set(action) == keys and all(isinstance(x, str) and 0 < len(x) <= 48 for x in action.values())
