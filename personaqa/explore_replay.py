"""Freeze executed intent and observations, independent of short-lived capabilities."""

from hashlib import sha256
import json
from pathlib import Path
from uuid import UUID
from .contracts import CONTRACT, digest
from .events import _unique_keys
from .fixtures.w17 import Fixture
from .records import fingerprint
from .policy import valid_action

SCHEMA = "explore.w17.v1"
FILES = ("actions.jsonl", "events.jsonl", "findings.json", "decisions.json", "budget.json", "session.json")
EVENT_FIELDS = ("role", "heading", "step", "checkpoint", "status", "method", "tick", "fields",
                "enabled", "buttons", "links")
ACTION_FIELDS = ("source", "role", "op", "tick", "target", "signal", "view_hash")


def projection(item, keys):
    return {key: item.get(key) for key in keys}


def trajectory(events, actions):
    return fingerprint([[projection(e, EVENT_FIELDS) for e in events],
                        [projection(a, ACTION_FIELDS) for a in actions]])


def view_hash(view):
    data = dict(view)
    del data["observation_id"]
    data["choices"] = [dict(kind=c["kind"], label=c["label"]) for c in data["choices"]]
    return fingerprint(data)


def path_in(root, name):
    p = root / name
    if (not p.is_file() or p.is_symlink() or p.stat().st_nlink != 1 or p.resolve() != p.absolute()
            or not p.resolve().is_relative_to(root.resolve())):
        raise ValueError("invalid evidence path")
    return p


def _counts(info, budget, decisions, actions):
    """Reconcile call attempts, including failed retries with a held price ceiling."""
    keys = ("calls", "actions", "held_micros", "charged_micros")
    if (budget["stopped"] is not None or any(type(info[k]) is not int or info[k] < 0
            or info[k] != budget[k] for k in keys) or len(decisions) != info["calls"]
            or any(budget[k] > budget["limits"][k] for k in ("actions", "calls", "micros"))):
        raise ValueError("inconsistent budget")
    reserves, settled = {}, {}
    for entry in budget["entries"]:
        kind = entry["kind"]
        if kind not in ("reserve", "settle", "unknown") or entry["ledger_id"] != budget["ledger_id"]:
            raise ValueError("unexpected ledger record")
        records = reserves if kind == "reserve" else settled
        key = entry["reservation"]
        if key in records:
            raise ValueError("reused reservation")
        records[key] = entry
    if reserves.keys() != settled.keys():
        raise ValueError("unsettled reservation")
    charged = held = 0
    for key, item in reserves.items():
        receipt = settled[key]
        amount = receipt["actual_micros"]
        if (receipt["actor"] != item["actor"] or receipt["quoted_micros"] != item["micros"]
                or (amount is None) != (receipt["kind"] == "unknown")
                or any(type(item[k]) is not int or item[k] < 0 for k in ("calls", "actions", "micros"))):
            raise ValueError("invalid ledger settlement")
        if amount is None:
            held += item["micros"]
        elif type(amount) is int and 0 <= amount <= item["micros"]:
            charged += amount
        else:
            raise ValueError("invalid charge")
    if (charged != info["charged_micros"] or held != info["held_micros"]
            or charged + held != budget["micros"]
            or any(sum(r[k] for r in reserves.values()) != info[k] for k in ("calls", "actions"))
            or info["actions"] != len(actions) + sum(d["attempt"] > 1 for d in decisions)):
        raise ValueError("ledger totals disagree")
    live = info["provider"] == "openai"
    agent = info["controller"] in ("single", "multi")
    if (agent != bool(decisions) or live != bool(info["model"])
            or info["provider"] not in (("mock", "recording", "openai") if agent else (None,))
            or not live and (charged or held)
            or [d["reservation"] for d in decisions] != [k for k, r in reserves.items() if r["calls"]]
            or info["model_calls"] != sum(d["inference"] != "NOT_RUN" for d in decisions)
            or info["model_responses"] != sum(d["inference"] == "LIVE" for d in decisions)):
        raise ValueError("provider counters disagree")
    for decision in decisions:
        key = decision["reservation"]
        if (decision["actor"] != reserves[key]["actor"] or decision["provider"] != info["provider"]
                or decision["model"] != info["model"] or decision["reserved_micros"] != reserves[key]["micros"]
                or decision["actual_micros"] != settled[key]["actual_micros"]
                or decision["inference"] not in (("LIVE", "ATTEMPTED") if live else ("NOT_RUN",))):
            raise ValueError("decision disconnected from ledger")
    if agent:
        executed = [(a["role"], a["op"]) for a in actions if a["source"] == "operator"]
        if executed != [(d["actor"], d["decision"]["op"]) for d in decisions if d["status"] == "OK"]:
            raise ValueError("decision disconnected from execution")


def _identity(key, seen):
    if key in seen or str(UUID(key)) != key:
        raise ValueError("invalid identity")
    seen.add(key)


def _read(root):
    root = Path(root).resolve()

    def load(name):
        return json.loads(path_in(root, name).read_bytes(), object_pairs_hook=_unique_keys)

    info = load("manifest.json")
    if (info["schema_version"] != SCHEMA or info["engine"] != "browser"
            or info["scenario"] != "w17" or info["mode"] != "explore" or info["blind_eligible"] is not False
            or info["controller"] not in ("single", "multi", "script", "replay")
            or info["browser_closed"] is not True or info["error"] is not None
            or info["reset_hash"] != Fixture(info["case"]).reset_hash
            or info["status"] != "complete" or not info["browser_version"]
            or info["contract_hash"] != digest(CONTRACT) or set(info["files"]) != set(FILES)):
        raise ValueError("incomplete or incompatible exploration")
    for name, expected in info["files"].items():
        if sha256(path_in(root, name).read_bytes()).hexdigest() != expected:
            raise ValueError("damaged evidence")
    events, actions = ([json.loads(line, object_pairs_hook=_unique_keys)
                        for line in (root / name).read_text("utf-8").splitlines()]
                       for name in ("events.jsonl", "actions.jsonl"))
    if (len(events) < 6 or not actions or info["trajectory_hash"] != trajectory(events, actions)
            or len(events) != info["observations"] or len(actions) != info["steps"]):
        raise ValueError("invalid trajectory")
    seen = set()
    _identity(info["run_id"], seen)
    _identity(info["instance_id"], seen)
    if info["controller"] == "replay":
        _identity(info["source_run_id"], seen)
        if info["replay"] != "REPRODUCED" or info["source_hash"] != info["trajectory_hash"]:
            raise ValueError("inconsistent replay origin")
    elif any(k in info for k in ("replay", "source_hash", "source_run_id")):
        raise ValueError("unexpected replay metadata")
    _counts(info, load("budget.json"), load("decisions.json"), actions)
    session = load("session.json")
    contexts = {c["role"]: c for c in session["contexts"]}
    if session["isolated"] is not True or len(session["contexts"]) != 3 or set(contexts) != set("ABO"):
        raise ValueError("invalid context isolation")
    for context in contexts.values():
        _identity(context["context_id"], seen)
        if context["closed"] is not True or context["identity_verified"] is not True:
            raise ValueError("unverified or open context")
    last_ms = 0
    for n, event in enumerate(events, 1):
        context = contexts[event["role"]]
        name = f"traces/{info['run_id']}/{n:02}-{event['step']}.png"
        if (event["actor"] != event["role"] or event["context_id"] != context["context_id"]
                or event["object_key"] != CONTRACT["object_key"]
                or event["header"].split("/")[-1].strip() != CONTRACT["object_key"]
                or type(event["sequence"]) is not int or event["sequence"] != n
                or not max(last_ms, context["created_ms"]) <= event["monotonic_ms"] <= context["closed_ms"]
                or event["evidence_ref"] != name or event["screenshot"] != name
                or "/" in event["step"] or "\\" in event["step"]):
            raise ValueError("mismatched context, object, sequence or image")
        last_ms = event["monotonic_ms"]
        image = path_in(root, name).read_bytes()
        if not image.startswith(b"\x89PNG\r\n\x1a\n") or sha256(image).hexdigest() != event["screenshot_sha256"]:
            raise ValueError("damaged screenshot")
    previous = {}
    observed = iter(events)
    for step in actions:
        role = step["role"]
        if role not in contexts or step["result"] != "ok" or step["parent_observation"] != previous.get(role):
            raise ValueError("mismatched action origin")
        linked = [step["action_id"]]
        if step["observation_id"]:
            event = next(observed, None)
            if (not event or step["observation_id"] != event["event_id"] or event["role"] != role
                    or event["run_id"] != info["run_id"]):
                raise ValueError("mismatched action result")
            previous[role] = event["event_id"]
            linked.append(event["event_id"])
        for key in linked:
            _identity(key, seen)
    if next(observed, None) or any(a["run_id"] != info["run_id"] for a in actions):
        raise ValueError("unlinked evidence")
    return info, events, actions


def read(root):
    try:
        return _read(root)
    except (KeyError, AttributeError, TypeError, OSError, IndexError, RecursionError) as exc:
        raise ValueError("invalid exploration evidence") from exc


class Drift(ValueError):
    code = "DRIFT"


class Frozen:
    name = "replay"
    provider = None

    def __init__(self, root):
        self.info, self.events, self.actions = read(root)
        self.switches = []
        self.index = 0

    def observe(self, role, event):
        original = self.events[event["sequence"]-1]
        if projection(original, EVENT_FIELDS) != projection(event, EVENT_FIELDS):
            raise Drift("observation changed")

    def check(self, action):
        if self.index >= len(self.actions) or projection(self.actions[self.index], ACTION_FIELDS) != projection(action, ACTION_FIELDS):
            raise Drift("executed action changed")
        self.index += 1

    def decide(self, view, signal):
        if self.index >= len(self.actions):
            raise Drift("missing frozen action")
        action = self.actions[self.index]
        if (action["source"] != "operator" or action["role"] != view["actor"]
                or action["signal"] != signal or action["view_hash"] != view_hash(view)):
            raise Drift("decision context changed")
        command = dict(op=action["op"], observation_id=view["observation_id"])
        if action["target"]:
            matches = [c for c in view["choices"] if
                       dict(kind=c["kind"], label=c["label"]) == action["target"]]
            if len(matches) != 1:
                raise Drift("semantic target changed")
            command["target_id"] = matches[0]["target_id"]
        if not valid_action(command):
            raise Drift("invalid frozen action")
        return command
