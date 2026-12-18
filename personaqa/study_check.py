"""Offline scoring boundary for independent, blinded studies. See docs/STUDY_CHECK.md."""

import argparse
import csv
from decimal import Decimal
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from types import ModuleType
import unicodedata
from uuid import UUID

from .snapshot import BASE


SCHEMA = "study.v1"
SCORE_SHA256 = "a6802b2dd3b7a7773cdfa85cd7af824aea856d31910033e4195938dc14dcce51"
METHODS = ("multi", "single", "script")
TABLES = {"cases.csv": ("truth_ref", "truth"), "trials.csv": ("trace_ref", "traces"),
          "ux.csv": ("review_ref", "reviews")}
NO_DATA = {"status": "NO_DATA"}


class Invalid(ValueError):
    """Only fixed diagnostics are safe to display in the scoring environment."""


def require(ok, message):
    if not ok:
        raise Invalid(message)


def digest(data):
    return sha256(data).hexdigest()


def fingerprint(value):
    return digest(json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
                             allow_nan=False).encode())


def _read(path):
    require(path.resolve() == path and path.is_file() and path.stat().st_nlink == 1,
            "missing or linked evidence")
    return path.read_bytes()


def _unique(pairs):
    obj = dict(pairs)
    require(len(obj) == len(pairs), "duplicate JSON field")
    return obj


def _keys(obj, fields):
    require(type(obj) is dict and set(obj) == set(fields.split()), "unexpected or missing evidence field")


def _hash(value):
    require(type(value) is str and re.fullmatch("[0-9a-f]{64}", value) and len(set(value)) > 1,
            "invalid fingerprint")
    return value


def _id(value):
    require(type(value) is str and str(UUID(value)) == value and UUID(value).version == 4,
            "expected opaque UUID4")
    return value


def _number(value, digits=6):
    suffix = rf"(?:\.[0-9]{{1,{digits}}})?" if digits else ""
    require(type(value) is str and re.fullmatch(r"(?:0|[1-9][0-9]{0,11})" + suffix, value),
            "invalid exact nonnegative quantity")
    return Decimal(value)


def _integer(value):
    require(type(value) is int and value >= 0, "expected nonnegative integer")
    return value


def _legacy():
    # Never import code from the study directory.
    path = BASE / "validation/score.py"
    source = _read(path)
    require(digest(source) == SCORE_SHA256, "historical scorer changed")
    module = ModuleType("_frozen_study_score")
    exec(compile(source, str(path), "exec"), vars(module))
    return module


def _rows(raw, header):
    reader = csv.DictReader(StringIO(raw.decode("utf-8-sig"), newline=""), strict=True)
    require(reader.fieldnames == header.split(","), "CSV header mismatch")
    result = list(reader)
    for row in result:
        require(None not in row and all(v and v.strip() == v and v.isprintable() for v in row.values()),
                "invalid CSV row")
    return result


def _inventory(root, tables, raw, origin, pin):
    require(origin in ("synthetic", "field"), "declare the study origin")
    sealed = _read(root / "study.json")
    if origin == "field" or pin is not None:
        require(pin == digest(sealed), "missing or incorrect external manifest digest")
    info = json.loads(sealed, object_pairs_hook=_unique)
    _keys(info, "schema study_id origin files")
    require(info["schema"] == SCHEMA and info["origin"] == origin, "study origin or schema mismatch")
    _id(info["study_id"])
    names = set(TABLES)
    for table, (field, directory) in TABLES.items():
        for row in tables[table]:
            ref = row[field]
            require(re.fullmatch(directory + r"/[0-9a-f-]{36}\.json", ref), "unsafe evidence reference")
            _id(Path(ref).stem)
            require(ref not in names, "reused evidence reference")
            names.add(ref)
    require(type(info["files"]) is dict and names == info["files"].keys(), "evidence inventory mismatch")
    present = set()
    for path in root.rglob("*"):
        require(path.resolve() == path, "linked study entry")
        if not path.is_dir():
            present.add(path.relative_to(root).as_posix())
    require(present == names | {"study.json"}, "missing or unregistered study files")
    records = {}
    for name in sorted(names):
        data = raw[name] if name in raw else _read(root / name)
        require(digest(data) == info["files"][name], "evidence digest mismatch")
        if name not in raw:
            obj = json.loads(data, object_pairs_hook=_unique)
            require(type(obj) is dict and obj.get("study_id") == info["study_id"]
                    and obj.get("origin") == origin, "mixed study or source")
            records[name] = obj
    return info, records, digest(sealed)


def _neutral(task, private):
    require(isinstance(task, str) and task == task.strip() and 2 <= len(task) <= 512
            and all(c.isalnum() or c in " ，。？！、.,?!" for c in task), "non-neutral task")
    text = "".join(c for c in unicodedata.normalize("NFKC", task).casefold() if c.isalnum())
    forbidden = ("bug", "clean", "fixed", "patch", "truth", "targetmatch", "pass", "fail", "baseline",
                 "solution", "caseid", "trace", "http", "缺陷", "真值", "修复", "答案", "旧版", "补丁",
                 "参考路径", "根因", "标签", "预期失败", "预期通过")
    require(not any(word in text for word in (*forbidden, *private)), "label or reference leaked into task")


def _cases(rows, records):
    cases, pairs, roots, sides = {}, {}, {}, {}
    private = [row[k].replace("-", "").casefold() for row in rows for k in ("case_id", "version", "issue_id")]
    for row in rows:
        cid, version, label = _id(row["case_id"]), _hash(row["version"]), row["truth"]
        require(cid not in cases and label in ("bug", "clean"), "duplicate case or invalid truth")
        truth = records[row["truth_ref"]]
        _keys(truth, "study_id origin case_id case_hash version reset_hash root_hash task expected observed reviewers")
        require(truth["case_hash"] == fingerprint(row) and truth["case_id"] == cid and truth["version"] == version,
                "case or version mismatch")
        require((_hash(truth["expected"]) == _hash(truth["observed"])) == (label == "clean"),
                "truth evidence conflicts with label")
        reviewers = truth["reviewers"]
        require(type(reviewers) is list and len(reviewers) == len({_id(x) for x in reviewers}) == 2,
                "two independent truth reviewers required")
        _neutral(truth["task"], private)
        cap = (_number(row["max_actions"], 0), _number(row["max_seconds"], 3), _number(row["max_usd"]))
        require(cap[0] > 0 and cap[1] > 0, "invalid cap")
        key, root = (row["app"], row["issue_id"]), _hash(truth["root_hash"])
        require(roots.setdefault(root, key) == key, "root cause reused across groups")
        group = sides.setdefault(key, {})
        require(label not in group and version not in group.values(), "duplicate side or version")
        group[label] = version
        frozen = (root, row["task_id"], truth["task"], _hash(truth["reset_hash"]), truth["expected"], cap)
        require(pairs.setdefault(key, frozen) == frozen, "pair reset, task, root or budget mismatch")
        cases[cid] = (truth, cap, label)
    require(all(len(side) == 2 for side in sides.values()), "incomplete version pair")
    return cases


def _reviews(trace, alerts, row, label):
    votes, reviewers = [], set()
    require(type(trace["reviews"]) is list, "invalid reviews")
    for vote in trace["reviews"]:
        _keys(vote, "reviewer event_id match")
        require(alerts and vote["event_id"] == alerts[0] and type(vote["match"]) is bool,
                "only the first alert can be reviewed")
        reviewers.add(_id(vote["reviewer"]))
        votes.append(vote["match"])
    expected = (3 if len(votes) >= 2 and votes[0] != votes[1] else 2) if alerts else 0
    require(len(votes) == len(reviewers) == expected, "missing or duplicate independent review")
    matched = label == "bug" and trace["status"] == "alert" and sum(votes) >= 2
    require(row["target_match"] == str(int(matched)), "adjudication mismatch")


def _trials(rows, cases, info, records):
    ids, heads, seen, models = set(cases) | {info["study_id"]}, {}, set(), set()
    simulated = info["origin"] == "synthetic"

    def fresh(value):
        require(_id(value) not in ids, "reused run, instance, nonce, event or call")
        ids.add(value)
        return value

    for row in sorted(rows, key=lambda x: x["attempt"]):
        cid, method = row["case_id"], row["method"]
        n = int(_number(row["attempt"], 0))
        require(cid in cases and method in METHODS and n in (1, 2, 3)
                and (cid, method, n) not in seen, "unknown or duplicate trial")
        seen.add((cid, method, n))
        truth, cap, label = cases[cid]
        ref = row["trace_ref"]
        trace = records[ref]
        _keys(trace, "study_id origin run_id instance_id case_id method attempt status reason engine version "
                     "reset_hash visible mode model calls events trajectory_hash source_run_id source_hash "
                     "elapsed_ms human_minutes reviews")
        require(fresh(trace["run_id"]) == Path(ref).stem, "trace identifier mismatch")
        fresh(trace["instance_id"])
        require(trace["engine"] == ("synthetic" if simulated else "browser")
                and all(trace[k] == row[k] for k in ("case_id", "method", "status", "human_minutes"))
                and _integer(trace["attempt"]) == n
                and all(trace[k] == truth[k] for k in ("version", "reset_hash")), "trial binding mismatch")
        _number(row["human_minutes"])
        _keys(trace["visible"], "token task")
        fresh(trace["visible"]["token"])
        require(trace["visible"]["task"] == truth["task"], "unexpected controller input")
        status = trace["status"]
        require(status in ("pass", "alert", "unknown", "error"), "invalid status")
        require(trace["reason"] in {"error": ("execution", "no_trace", "drift"),
                                   "unknown": ("budget", "missing", "stopped")}.get(status, (None,)),
                "invalid or missing stop reason")

        calls, model = trace["calls"], trace["model"]
        require(type(calls) is list, "invalid call ledger")
        if n > 1 or method == "script":
            require(not calls and model is None, "resampling during replay or script")
        else:
            require((model == "mock" if simulated else type(model) is str
                     and re.fullmatch(r"[A-Za-z0-9._-]{1,96}", model)
                     and not re.search("mock|simulat|synthetic|not.run", model, re.I))
                    and (calls or status == "error"), "missing or ineligible model")
            models.add(model)
        ledger = {}
        for call in calls:
            _keys(call, "call_id micros")
            ledger[fresh(call["call_id"])] = _integer(call["micros"])
        events = trace["events"]
        require(type(events) is list and (events or status == "error"), "empty completed trace")
        amounts = (_number(row["actions"], 0), _number(row["seconds"], 3), _number(row["usd"]))
        require(amounts[0] == len(events) and amounts[1] * 1000 == _integer(trace["elapsed_ms"])
                and amounts[2] * 1_000_000 == sum(ledger.values())
                and all(used <= limit for used, limit in zip(amounts, cap)), "usage or budget mismatch")
        actions, alerts, spent, prev = [], [], set(), 0
        for event in events:
            _keys(event, "event_id role op target_hash view_hash at_ms call_id alert")
            eid = fresh(event["event_id"])
            require(re.fullmatch("[A-Z]{1,3}", event["role"]) and event["op"] in
                    ("open", "click", "select", "fill", "wait", "refresh", "back", "read", "submit"),
                    "unsupported action")
            require(prev <= _integer(event["at_ms"]) <= trace["elapsed_ms"] and type(event["alert"]) is bool,
                    "event timing or alert mismatch")
            prev = event["at_ms"]
            if event["alert"]:
                alerts.append(eid)
            if event["call_id"] is not None:
                require(event["call_id"] in ledger and event["call_id"] not in spent, "unmatched model call")
                spent.add(event["call_id"])
            _hash(event["view_hash"])
            actions.append([event["role"], event["op"], _hash(event["target_hash"])])
        require(not ledger or spent or status == "error", "model decisions detached from actions")
        require(trace["trajectory_hash"] == fingerprint(actions), "action fingerprint mismatch")
        require(status == "error" or bool(alerts) == (status == "alert"), "unreported or fabricated alert")
        _reviews(trace, alerts, row, label)
        if n == 1:
            require(trace["mode"] == "first" and trace["source_run_id"] is None and trace["source_hash"] is None,
                    "invalid first execution")
            heads[cid, method] = (trace["run_id"], info["files"][ref], actions)
        else:
            require((cid, method) in heads, "missing first execution")
            run, source, original = heads[cid, method]
            require(trace["mode"] == "replay" and trace["source_run_id"] == run and trace["source_hash"] == source,
                    "replay from another version, method or attempt")
            require(actions == (original[:len(actions)] if status == "error" else original),
                    "replay action drift")
    require(len(seen) == len(cases) * 9 and len(models) <= 1, "incomplete trial matrix or mixed models")


def _ux(rows, records):
    seen = set()
    for row in rows:
        key = tuple(row[k] for k in ("app", "task_id", "problem_id"))
        require(key not in seen and all(row[m] in ("0", "1") for m in METHODS), "duplicate or invalid UX row")
        seen.add(key)
        review = records[row["review_ref"]]
        _keys(review, "study_id origin row_hash reviewers exposed observed")
        require(review["row_hash"] == fingerprint(row), "UX row mismatch")
        sets = {}
        for name in ("reviewers", "exposed", "observed"):
            people = review[name]
            count = 2 if name == "reviewers" else _number(row[name], 0)
            require(type(people) is list and len(people) == count, "UX evidence count mismatch")
            sets[name] = {_id(person) for person in people}
            require(len(sets[name]) == count, "duplicate UX participant or reviewer")
        require(sets["observed"] <= sets["exposed"] and not sets["reviewers"] & sets["exposed"],
                "invalid UX exposure or review")


def verify(folder=BASE / "validation", *, origin=None, manifest_sha256=None, score=False):
    """Check one isolated snapshot, then optionally score exactly the same CSV bytes."""
    root = Path(folder).absolute()
    legacy = _legacy()
    raw = {name: _read(root / name) for name in TABLES}
    tables = {name: _rows(data, legacy.SCHEMA[name]) for name, data in raw.items()}
    if not any(tables.values()):
        require(root == BASE / "validation" or {p.name for p in root.iterdir()} == TABLES.keys(),
                "empty tables with residual evidence")
        return dict(status="NO_DATA", qa=NO_DATA.copy(), ux=NO_DATA.copy())
    info, records, pin = _inventory(root, tables, raw, origin, manifest_sha256)
    cases = _cases(tables["cases.csv"], records)
    _trials(tables["trials.csv"], cases, info, records)
    _ux(tables["ux.csv"], records)
    with TemporaryDirectory() as tmp:
        for name, data in raw.items():
            (Path(tmp) / name).write_bytes(data)
        qa, ux = legacy.qa_table(Path(tmp)), legacy.ux_table(Path(tmp), 6, 2)
    result = dict(status="VERIFIED" if origin == "field" else "SYNTHETIC_VERIFIED", origin=origin,
                  manifest_sha256=pin, pairs=len(qa), trials=len(tables["trials.csv"]), ux_rows=len(ux),
                  qa=NO_DATA.copy(), ux=NO_DATA.copy())
    branch = result if origin == "field" else result.setdefault("synthetic", {})
    for key, units, metric in (("qa", qa, legacy.qa_metric), ("ux", ux, legacy.ux_metric)):
        branch[key] = (legacy.compare(units, metric, 2000, 20261218) if score
                       else {"status": "NOT_SCORED"} if units else NO_DATA.copy())
    return result


def main(argv=None):
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("folder", nargs="?", type=Path, default=BASE / "validation")
    cli.add_argument("--origin", choices=("synthetic", "field"))
    cli.add_argument("--sha256", dest="manifest_sha256")
    cli.add_argument("--score", action="store_true")
    try:
        result = verify(**vars(cli.parse_args(argv)))
        print(json.dumps(result, ensure_ascii=False, allow_nan=False, indent=2))
    except (ValueError, OSError, csv.Error, TypeError, KeyError, RuntimeError, OverflowError) as exc:
        print(json.dumps(dict(status="INVALID", reason=str(exc) if isinstance(exc, Invalid) else "invalid input")))
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
