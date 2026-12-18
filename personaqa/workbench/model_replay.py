"""Validate and replay the workbench's configured-provider exploration evidence."""

from hashlib import sha256
import json
from pathlib import Path

from ..contracts import CONTRACT, digest
from ..events import _unique_keys
from ..explore_judge import evaluate
from ..explore_replay import FILES, SCHEMA, Frozen, _counts, _identity, path_in, trajectory
from ..fixtures.w17 import Fixture
from ..providers.openai import MODEL as PRICED_MODEL, cost
from .model_provider import DEFAULT_BASES, MODEL_PATTERN, PROVIDERS, normalize_base, output_limit


def verify_accounting(info, budget, decisions, actions):
    provider, model = info["provider"], info["model"]
    connection, summary = info["model_connection"], info["model_budget"]
    if (provider not in PROVIDERS or not MODEL_PATTERN.fullmatch(model)
            or connection["provider"] != provider or connection["model"] != model
            or connection["configured"] is not True or normalize_base(connection["base_url"]) != connection["base_url"]
            or not decisions or not info["model_responses"]):
        raise ValueError("invalid model provenance")
    price_known = provider == "openai" and connection["base_url"] == DEFAULT_BASES["openai"] and model == PRICED_MODEL
    if connection["price_known"] is not price_known or summary["price_known"] is not price_known:
        raise ValueError("invalid price classification")
    if (summary["max_calls"] != budget["limits"]["calls"] or not 1 <= summary["max_calls"] <= 64
            or output_limit(summary["max_output_tokens"]) != summary["max_output_tokens"]):
        raise ValueError("inconsistent inference limits")
    if price_known:
        if summary["basis"] != "PRICED_ADMISSION" or summary["max_micros"] != budget["limits"]["micros"]:
            raise ValueError("invalid monetary limits")
    elif (summary["basis"] != "REQUEST_AND_TOKEN_LIMITS_ONLY" or summary["max_micros"] is not None
          or summary["actual_micros"] is not None or budget["limits"]["micros"] != 0):
        raise ValueError("invented unpriced monetary limits")
    for decision in decisions:
        if (decision["provider"] != provider or decision["model"] != model
                or decision.get("max_output_tokens") != summary["max_output_tokens"]):
            raise ValueError("inconsistent model receipt")
        if price_known and decision.get("actual_micros") is not None:
            actual = cost(model, decision["input_tokens"], decision["cached_tokens"], decision["output_tokens"])
            if (actual != decision["actual_micros"] or decision["response_model"] != model
                    or decision["cost_status"] != "PRICED_USAGE"):
                raise ValueError("inconsistent priced usage receipt")
        if not price_known and (decision["actual_micros"] is not None or decision["reserved_micros"] != 0
                                or decision["cost_status"] != "UNPRICED"):
            raise ValueError("invented unpriced usage receipt")
    # The frozen accounting verifier understands live inference under its
    # original OpenAI identifier. Verify the real provider identity above,
    # and normalize only the in-memory copies passed to that verifier. Every
    # ledger, reservation, settlement, counter and executed action is checked.
    _counts(dict(info, provider="openai"), budget,
            [dict(decision, provider="openai") for decision in decisions], actions)
    from .model_run import cost_summary

    reconstructed = cost_summary(price_known, {"max_calls": budget["limits"]["calls"],
                                              "max_micros": budget["limits"]["micros"]}, decisions)
    reconstructed["max_output_tokens"] = summary["max_output_tokens"]
    if summary != reconstructed:
        raise ValueError("inconsistent cost summary")


def read(root):
    """Apply the original trace, isolation and integrity rules to the new provider envelope."""
    try:
        return _read(root)
    except (KeyError, AttributeError, TypeError, OSError, IndexError, RecursionError) as exc:
        raise ValueError("invalid configured-provider evidence") from exc


def _read(root):
    root = Path(root).resolve()

    def load(name):
        return json.loads(path_in(root, name).read_bytes(), object_pairs_hook=_unique_keys)

    info = load("manifest.json")
    if (info["schema_version"] != SCHEMA or info["engine"] != "browser"
            or info["scenario"] != "w17" or info["mode"] != "explore" or info["blind_eligible"] is not False
            or info["controller"] not in ("single", "multi")
            or info["browser_closed"] is not True or info["error"] is not None
            or info["reset_hash"] != Fixture(info["case"]).reset_hash
            or info["status"] != "complete" or not info["browser_version"]
            or info["contract_hash"] != digest(CONTRACT) or set(info["files"]) != set(FILES)
            or any(k in info for k in ("replay", "source_hash", "source_run_id"))):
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
    verify_accounting(info, load("budget.json"), load("decisions.json"), actions)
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
    assessment = evaluate(events, run_id=info["run_id"])
    if (assessment["verdict"] != info["verdict"] or assessment["reason"] != info["reason"]
            or assessment["findings"] != load("findings.json")):
        raise ValueError("inconsistent business result")
    return info, events, actions


class ConnectedFrozen(Frozen):
    def __init__(self, root):
        self.info, self.events, self.actions = read(root)
        self.switches = []
        self.index = 0
