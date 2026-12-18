"""Read and verify local W17 evidence without rewriting or recovering source files."""

from collections import Counter
from hashlib import sha256
import json
import os
from pathlib import Path
import re
from stat import S_ISREG
from uuid import UUID

from .contracts import CONTRACT, FIELDS, PIN
from .events import _unique_keys, loads, validate_batch, validate_event
from .fixtures.w17 import CASES, Fixture
from .judge import evaluate
from .records import fingerprint, initial, schedule, trajectory
from .report.safe import _PRIVATE, validate_view
from .snapshot import BASE, canonical, verify


_ROLES = CONTRACT["participants"]
_SIDECARS = {"actions.jsonl", "events.jsonl", "findings.json", "trace_index.json"}
_VERSION = re.compile(r"\d+\.\d+\.\d+\.\d+")
_SHA = re.compile(r"[0-9a-f]{64}")
_RUN_KEYS = set("""case attempt engine browser_name browser_version run_id reset_hash events
    execution_status trace_ref instance_id verdict reason findings incomplete error
    delivery initial_hash trajectory_hash actions""".split())
_EVENT_KEYS = set("""event_id sequence context_id step role tick method status path final_method
    fields heading header controls buttons enabled links dom_sha256 screenshot screenshot_sha256
    monotonic_ms run_id""".split())
_EXTRA = {"actor", "object_key", "kind", "view_id", "evidence_ref", "safe_fields"}


def _require(ok, message):
    if not ok:
        raise ValueError(message)


def _bytes(root, relative, *, optional=False):
    # The caller constructs every relative path from constants, UUIDs and validated steps.
    path = root / relative
    _require(path.resolve() == path and path.is_relative_to(root) and not path.is_symlink(),
             "linked or external evidence path")
    try:
        info = path.stat()
    except FileNotFoundError:
        if optional:
            return None
        raise
    _require(S_ISREG(info.st_mode) and info.st_nlink == 1, "expected unlinked regular file")
    return path.read_bytes()


def _read(root, name, digest=None):
    raw = _bytes(root, name)
    if digest is not None:
        _require(sha256(raw).hexdigest() == digest, "evidence digest mismatch")
    text = raw.decode("utf-8-sig")
    try:
        if name == "runs.jsonl":
            data = [loads(line) for line in text.splitlines()]
        elif name.endswith(".jsonl"):
            data = [json.loads(line, object_pairs_hook=_unique_keys) for line in text.splitlines()]
        else:
            data = json.loads(text, object_pairs_hook=_unique_keys)
        # Scan decoded JSON as well, so escaping a key cannot hide a credential.
        _require(not _PRIVATE.search(json.dumps(data, ensure_ascii=False, allow_nan=False)), "unsafe text")
    except ValueError:
        raise ValueError("invalid or sensitive evidence record") from None
    return data


def _source_hash(*names):
    return sha256(b"".join(sha256((BASE / name).read_bytes()).digest() for name in names)).hexdigest()


def _manifest(info, rows, replay):
    _require(info["schema_version"] in ("w17.v1", "w17.v2") and info["scenario"] == "w17"
             and info["engine"] == "browser" and info["controller"] in ("script", "replay")
             and info["model"] == "NOT_RUN" and info["model_calls"] == 0,
             "expected a W17 browser batch")
    original = info["schema_version"] == "w17.v1"
    contract = _source_hash("cases/contract.json", "cases/rules_v3.json") if original else PIN
    _require(info["app_build"] == _source_hash("fixture.py", "challenge.py", "holdout.py")
             and info["contract_hash"] == contract, "application or contract mismatch")
    incomplete = any(r["incomplete"] for r in rows)
    errors = sum(r["execution_status"] == "ERROR" for r in rows)
    _require(info["status"] == ("incomplete" if incomplete else "complete")
             and info["execution_errors"] == errors and (incomplete or info["browser_closed"] is True),
             "inconsistent execution status")
    _require(not replay or not (incomplete or errors), "cannot replay an incomplete batch")
    cases = {r["case"] for r in rows}
    repeat = info["repeat"]
    _require(cases <= set(CASES) and len(cases) == info["cases"] and info["rows"] == len(rows)
             and type(repeat) is int and repeat in (1, 2, 3) and len(rows) == len(cases) * repeat
             and all(r["attempt"] <= repeat for r in rows), "incomplete case matrix")
    _require(info["counts"] == dict(Counter(r["verdict"] for r in rows))
             and info["observations"] == sum(len(r["events"]) for r in rows)
             and info["browser_versions"] == sorted({r["browser_version"] for r in rows if r["browser_version"]}),
             "inconsistent manifest summary")
    # Early timeline-only v2 runs lack the durable action ledger. They can be inspected.
    if not original and (replay or any("actions" in row for row in rows)):
        _require("evidence_hashes" in info, "missing v2 record digests")
    if "evidence_hashes" in info:
        _require(info["environment_hash"] == fingerprint(info["environment"])
                 and info["reset_hash"] == fingerprint([r["reset_hash"] for r in rows])
                 and info["actions"] == sum(len(r["actions"]) for r in rows)
                 and info["findings"] == sum(len(r["findings"]) for r in rows),
                 "inconsistent record summary")


def _contexts(row, session, register, *, minimal=False):
    keys = set() if minimal else {"run_id", "browser_name", "browser_version", "instance_id"}
    _require(set(session) <= keys | {"contexts", "isolated", "console"}
             and all(row[k] == session[k] for k in keys), "session identity mismatch")
    contexts = {}
    for context in session.get("contexts", []):
        role = context["role"]
        register(context["context_id"])
        _require(role in _ROLES and role not in contexts, "wrong or repeated context role")
        _require(set(context) <= {"context_id", "role", "created_ms", "closed_ms", "closed", "identity_verified"}
                 and 0 <= context["created_ms"] <= context.get("closed_ms", float("inf")),
                 "invalid browser context")
        contexts[role] = context
    if not row["incomplete"] or len(row["events"]) >= 3:
        _require(session["isolated"] is True and contexts.keys() == _ROLES.keys(),
                 "missing role isolation")
    if not row["incomplete"]:
        _require(all(c["closed"] is True and "closed_ms" in c and c["identity_verified"] is True
                     for c in contexts.values()),
                 "open or unverified context")
    for log in session.get("console", []):
        _require(set(log) == {"role", "type", "category", "monotonic_ms"} and log["role"] in contexts
                 and log["category"] in ("redacted", "resource_error"), "invalid console metadata")
    return contexts


def _event(root, row, event, sequence, contexts, register, missing, v2, *, folder="traces"):
    register(event["event_id"])
    role, step = event["role"], event["step"]
    context = contexts[role]
    _require(set(event) == (_EVENT_KEYS | _EXTRA if v2 else _EVENT_KEYS)
             and event["fields"].keys() <= FIELDS, "unexpected observation fields")
    _require(event["run_id"] == row["run_id"] and event["sequence"] == sequence
             and event["context_id"] == context["context_id"] and context["identity_verified"] is True
             and 0 <= context["created_ms"] <= event["monotonic_ms"] <= context.get("closed_ms", float("inf")),
             "event outside its context")
    _require(event["header"].split("/")[-1].strip() == CONTRACT["object_key"], "wrong workshop")
    path = {"cancel": "/cancel", "claim": "/take"}.get(step)
    if not path:
        path = f"/start/{role}" if step.startswith("start_") else "/service" if role == "B" else "/home"
    _require(event["path"] == path and event["final_method"] == event["method"],
             "unexpected navigation")
    if event["status"] == 200:
        _require(event["heading"].split(" · ")[0] == _ROLES[role], "wrong visible identity")
    else:
        _require(role == "O" and event["status"] == 503 and event["tick"] >= 0, "unexpected HTTP status")
    target = f"{folder}/{row['run_id']}/{sequence:02}-{step}.png"
    _require(event["screenshot"] == target and _SHA.fullmatch(event["screenshot_sha256"])
             and _SHA.fullmatch(event["dom_sha256"]), "invalid screenshot reference")
    if v2:
        kind = "receipt" if event["method"] == "POST" else "observation"
        _require(event["actor"] == role and event["object_key"] == CONTRACT["object_key"]
                 and event["kind"] == kind and event["view_id"] == step and event["evidence_ref"] == target
                 and event["safe_fields"] == event["fields"], "inconsistent observation metadata")
    image = _bytes(root, target, optional=True)
    if image is None:
        missing.append(target)
    else:
        _require(image.startswith(b"\x89PNG\r\n\x1a\n")
                 and sha256(image).hexdigest() == event["screenshot_sha256"], "screenshot digest mismatch")


def _run(root, row, entry, register, missing, v2, replay):
    register(row["run_id"])
    failed = row["execution_status"] == "ERROR"
    if row["instance_id"] is not None:
        register(row["instance_id"])
    else:
        _require(failed and not row["events"], "missing fixture instance")
    _require(set(row) <= _RUN_KEYS and (not failed or row["incomplete"]), "invalid browser record")
    if failed:
        _require(set(row["error"]) == {"stage", "type", "last_step"}, "unsafe error metadata")
    for action in row.get("actions", []):
        register(action["action_id"])
        _require(action["run_id"] == row["run_id"], "action belongs to another run")
    if row["browser_version"] is not None:
        _require(row["browser_name"] == "chromium" and _VERSION.fullmatch(row["browser_version"]),
                 "invalid Chromium metadata")
    _require(not replay or row["reset_hash"] == Fixture(row["case"]).reset_hash, "reset mismatch")
    prefix = f"traces/{row['run_id']}/"
    keys = ("run_id", "case", "attempt", "trace_ref", "instance_id", "reset_hash")
    _require(row["trace_ref"] == prefix + "events.jsonl" and entry["session_ref"] == prefix + "session.json"
             and entry["events"] == len(row["events"]) and all(row[k] == entry[k] for k in keys),
             "trace index mismatch")
    trace = _read(root, row["trace_ref"])
    _require(fingerprint(trace) == fingerprint(row["events"]), "run and trace disagree")
    contexts = _contexts(row, _read(root, entry["session_ref"]), register)
    for n, event in enumerate(trace, 1):
        _event(root, row, event, n, contexts, register, missing, v2)
    if not failed:
        _require(evaluate(trace)["verdict"] == row["verdict"], "verdict inconsistent with observations")


def _minimal(root, row, summary, register, missing):
    witness = summary["minimal"]
    _require(fingerprint(witness) == fingerprint(_read(root, "minimal.json")),
             "minimal index mismatch")
    if witness["verified"] is False:
        _require(witness["steps"] == witness["actions"] == [], "unverified reduction has instructions")
        return

    register(witness["run_id"])
    register(witness["instance_id"])
    prefix = f"minimal/{witness['run_id']}/"
    _require(witness["verified"] is True and witness["trace_ref"] == prefix + "events.jsonl",
             "invalid minimal trace")
    trace = _read(root, witness["trace_ref"])
    _require(trace and witness["steps"] == [e["step"] for e in trace], "minimal steps mismatch")
    session = _read(root, prefix + "session.json")
    contexts = _contexts(row, session, register, minimal=True)
    elapsed = 0
    for n, event in enumerate(trace, 1):
        validate_event(event)
        _event(root, witness, event, n, contexts, register, missing, False, folder="minimal")
        _require(event["monotonic_ms"] >= elapsed, "minimal observation time reversed")
        elapsed = event["monotonic_ms"]

    # A witness is an ordered subset of the full trace, not a full W17 verdict.
    subset = [event for event in row["events"] if event["step"] in witness["steps"]]
    issue = next(f for f in row["findings"] if f["status"] == "FAIL")
    _require(initial(trace) == row["initial_hash"] and trajectory(trace) == trajectory(subset)
             and fingerprint(witness["actions"]) == fingerprint(list(schedule(trace)))
             and trace[-1]["step"] == issue["step"]
             and fingerprint([issue["rule_id"], canonical(trace[-1])])
             == witness["failure_hash"] == summary["execution_failure"],
             "minimal trajectory or failure mismatch")


def _replay(root, info, rows, register, missing):
    if info["controller"] != "replay":
        _require("replay" not in info, "unexpected replay metadata")
        return
    summary = _read(root, "replay.json")
    _require(len(rows) == 1 and fingerprint(summary) == fingerprint(info["replay"]),
             "replay summary mismatch")
    row = rows[0]
    register(summary["source_run_id"])
    _require(summary["model_calls"] == 0 and summary["trace_ref"] == row["trace_ref"]
             and summary["source_trace_ref"] == f"traces/{summary['source_run_id']}/events.jsonl"
             and summary["execution_hash"] == row["trajectory_hash"] == trajectory(row["events"])
             and summary["execution_initial"] == row["initial_hash"] == initial(row["events"]),
             "replay execution mismatch")
    status = summary["status"]
    _require(status in ("REJECTED", "DRIFT", "REPRODUCED")
             and (status == "REJECTED") == (row["execution_status"] == "ERROR"),
             "invalid replay status")
    if status == "REPRODUCED":
        _require(all(summary["source_" + key] == summary["execution_" + key]
                     for key in ("initial", "hash", "failure")), "replay fingerprints differ")
    if status == "REPRODUCED" and row["verdict"] == "FAIL":
        _minimal(root, row, summary, register, missing)
    else:
        _require("minimal" not in summary, "unexpected minimal witness")


def read_batch(root: Path, *, replay: bool = False) -> tuple[dict, list[dict], list[str]]:
    """Reject damaged inputs. Missing screenshots remain explicit gaps even in replay mode."""
    try:
        verify()
        supplied = Path(root).absolute()
        root = Path(os.path.abspath(supplied))
        _require(supplied.resolve() == root and root.resolve() == root and root.is_dir(),
                 "expected an unlinked batch directory")
        info = _read(root, "manifest.json")
        _require(_SHA.fullmatch(info["runs_sha256"]), "missing runs digest")
        rows = _read(root, "runs.jsonl", info["runs_sha256"])
        validate_batch(rows)
        validate_view(rows, info)
        _manifest(info, rows, replay)
        hashes = info.get("evidence_hashes", {})
        if "evidence_hashes" in info:
            _require(set(hashes) == _SIDECARS and all(_SHA.fullmatch(v) for v in hashes.values()),
                     "invalid evidence hash index")
            for key in ("events", "actions"):
                name = key + ".jsonl"
                records = _read(root, name, hashes[name])
                _require(fingerprint(records) == fingerprint([e for row in rows for e in row[key]]),
                         "aggregate evidence mismatch")
            findings = _read(root, "findings.json", hashes["findings.json"])
            _require(len(findings) == info["findings"], "incomplete findings")
        _require(info["trace_index"] == "trace_index.json", "invalid trace index path")
        index = _read(root, "trace_index.json", hashes.get("trace_index.json"))
        _require(len(index) == len(rows), "incomplete trace index")
        seen, missing = set(), []

        def register(value):
            _require(str(UUID(value)) == value and value not in seen, "invalid or reused ID")
            seen.add(value)

        for row, entry in zip(rows, index):
            _run(root, row, entry, register, missing, info["schema_version"] == "w17.v2", replay)
        _replay(root, info, rows, register, missing)
        return info, rows, missing
    except (OSError, KeyError, TypeError, AttributeError, UnicodeError, SystemExit, RuntimeError) as exc:
        raise ValueError("invalid or missing W17 evidence") from exc
