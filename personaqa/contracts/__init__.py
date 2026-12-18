"""Read and compare W17 clauses. Only the pinned review can drive a run."""

from graphlib import TopologicalSorter, CycleError
from hashlib import sha256
import json
from pathlib import Path

from ..events import STEPS, _unique_keys
from ..snapshot import CONTRACT_PATH

PIN = "bcb712e6cdc405a7472bd21c071320e11c2a22d8e4e95ea83310c73c06f25f2b"
FIELDS = {"报名状态", "候补状态", "关联活动", "临时预留", "已占名额", "已报名"}


def _require(condition, message):
    if not condition:
        raise ValueError(message)


def _keys(obj, *keys):
    _require(isinstance(obj, dict) and set(obj) == set(keys), f"expected contract keys {keys}")


def _text(value):
    return isinstance(value, str) and bool(value.strip())


def _list(items):
    return isinstance(items, list) and all(map(_text, items)) and len(items) == len(set(items))


def validate(contract):
    _keys(contract, "version", "approval", "object_key", "participants", "trigger", "window", "claim", "rules")
    _require(_text(contract["version"]) and _text(contract["object_key"]), "missing version or object_key")
    _require(contract["approval"] in ("reviewed", "draft"), "invalid approval")
    roles = contract["participants"]
    _keys(roles, "A", "B", "O")
    _require(all(map(_text, roles.values())), "missing participant")
    for key, step in [("trigger", "cancel"), ("claim", "claim")]:
        action = contract[key]
        _keys(action, "step", "actor", "control")
        _require(action["step"] == step and action["actor"] == STEPS[step][0]
                 and _text(action["control"]), "invalid trigger or claim")
    window = contract["window"]
    _keys(window, "start", "deadline_inclusive")
    _require(all(type(v) is int for v in window.values())
             and 0 <= window["start"] <= window["deadline_inclusive"], "invalid window")

    graph = {}
    _require(isinstance(contract["rules"], list) and contract["rules"], "missing rules")
    for rule in contract["rules"]:
        _require(isinstance(rule, dict), "invalid rule")
        op = rule.get("op")
        _require(op in ("matches", "one_of", "enabled", "unavailable"), "unknown operator")
        keys = ["id", "actor", "steps", "op", "value", "depends_on"]
        _keys(rule, *(keys + (["field"] if op == "one_of" else [])))
        name, steps, value = rule["id"], rule["steps"], rule["value"]
        _require(_text(name) and name not in graph and _list(rule["depends_on"]), "invalid rule id or dependency")
        _require(_list(steps) and steps and all(s in STEPS and STEPS[s][0] == rule["actor"] for s in steps),
                 "wrong step or role")
        if op == "matches":
            _require(isinstance(value, dict) and value and value.keys() <= FIELDS
                     and all(map(_text, value.values())), "invalid field comparison")
        elif op == "one_of":
            _require(_text(rule["field"]) and rule["field"] in FIELDS and _list(value) and value,
                     "invalid allowed state")
        else:
            _require(_text(value), "missing control")
        graph[name] = rule["depends_on"]
    _require(all(parent in graph for deps in graph.values() for parent in deps), "unknown dependency")
    try:
        return tuple(TopologicalSorter(graph).static_order())
    except CycleError as error:
        raise ValueError("cyclic contract") from error


def load(path=None):
    contract = json.loads(Path(path or CONTRACT_PATH).read_text("utf-8-sig"), object_pairs_hook=_unique_keys)
    validate(contract)
    return contract


def digest(contract):
    validate(contract)
    data = json.dumps(contract, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return sha256(data.encode()).hexdigest()


def approved(contract):
    if digest(contract) != PIN or contract["approval"] != "reviewed":
        raise ValueError("draft or unreviewed contract, execution refused")
    return contract


def changes(left, right):
    """Compare validated drafts by rule id to avoid line-number noise."""
    def flat(contract):
        validate(contract)
        fields = {}

        def walk(path, obj):
            if isinstance(obj, dict):
                for key, value in obj.items():
                    walk(f"{path}.{key}" if path else key, value)
            else:
                fields[path] = obj

        walk("", {**contract, "rules": {r["id"]: r for r in contract["rules"]}})
        fields["rule_order"] = [r["id"] for r in contract["rules"]]
        return fields

    a, b = flat(left), flat(right)
    return [dict(path=k, before=a.get(k), after=b.get(k))
            for k in sorted(a.keys() | b.keys()) if a.get(k) != b.get(k)]


CONTRACT = approved(load())
RULES = {rule["id"]: rule for rule in CONTRACT["rules"]}
ORDER = validate(CONTRACT)
BY_STEP = {step: [RULES[name] for name in ORDER if step in RULES[name]["steps"]]
           for step in STEPS}
