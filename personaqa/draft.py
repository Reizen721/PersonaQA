"""Two independent W17 extractions. Only the offline review opens the signed rules."""

from copy import deepcopy
from datetime import datetime, timezone
from hashlib import sha256
import json
import math
from pathlib import Path
import re

from .events import _unique_keys


# The fixed, fictional brief is the only data sent to an extractor. It contains
# no contract IDs, case names, application routes, answers or execution records.
_LINES = (
    "活动 W17 只有一个名额。初始时 A 阿禾的报名状态为已报名，取消报名按钮可用。",
    "B 小川初始的候补状态为候补中，关联活动为 W17。",
    "O 组织者初始见已报名为阿禾，已占名额为 1，临时预留为无。",
    "A 提交取消报名，以此为第0拍。取消回执的报名状态应为已取消，取消报名按钮不可用。",
    "第0拍和第1拍，O 每拍都应看到已报名为无、已占名额为 0，临时预留只可能是无或小川。",
    "第0拍和第1拍，B 每拍的候补状态允许候补中或待确认。",
    "第2拍领取前，O 应看到已报名为无、已占名额为 0、临时预留为小川。",
    "最迟第2拍，B 的候补状态必须为待确认，关联活动为 W17，确认领取按钮可用。",
    "B 第2拍提交确认领取，领取回执的候补状态为已报名，关联活动为 W17，确认领取按钮不可用。",
    "领取后，O 应看到已报名为小川、已占名额为 1、临时预留为无。",
    "A 再次打开页面回读，报名状态仍为已取消，取消报名按钮不可用。",
    "B 再次打开页面回读，候补状态仍为已报名，关联活动为 W17，确认领取按钮不可用。",
)
_PHASES = ("初始", "取消回执", "第0拍", "第1拍", "第2拍", "领取回执", "领取后", "回读")
_FIELDS = ("报名状态", "候补状态", "关联活动", "已报名", "已占名额", "临时预留", "取消报名", "确认领取")
_VALUES = ("已报名", "已取消", "候补中", "待确认", "W17", "阿禾", "小川", "0", "1", "无", "可用", "不可用")
_VIEWS = ("从业务需求编写者的角度，顺序提取全部验收条件。",
          "独立扮演验收测试员。从每个角色的最终回读倒推到初始状态，逐拍找容易漏掉的条件，列出全部条件。")
_FORMAT = (
    "只依据编号需求，提取页面可观察的断言。line 填直接支持该断言的原文行号。"
    "actor 为观察者，phase 为观察时点，field 为页面字段名或按钮名。"
    "每个角色、时点、字段只写一项，跨拍要求按拍拆开。values 是该项全部允许值的字符串数组，"
    "按钮只用可用或不可用。第2拍指领取前，回执和回读另列。不要推测其他条件。"
)


def _source():
    return {"requirements": [dict(line=i, text=t) for i, t in enumerate(_LINES, 1)]}


def _schema():
    def obj(**properties):
        return dict(type="object", properties=properties, required=list(properties),
                    additionalProperties=False)

    def choice(options):
        return dict(type="string", enum=list(options))

    item = obj(line=dict(type="integer", enum=list(range(1, len(_LINES)+1))),
               actor=choice("ABO"), phase=choice(_PHASES), field=choice(_FIELDS),
               values=dict(type="array", items=choice(_VALUES)))
    return obj(clauses=dict(type="array", items=item))


def requests():
    """Return fresh independent (instructions, payload, strict schema) triples."""
    return [(intro + _FORMAT, _source(), _schema()) for intro in _VIEWS]


def _slot(item):
    return item["actor"], item["phase"], item["field"]


def _index(doc):
    if type(doc) is not dict or set(doc) != {"clauses"} or type(doc["clauses"]) is not list:
        raise ValueError("expected clauses only")
    slots = {}
    for item in doc["clauses"]:
        if type(item) is not dict or set(item) != {"actor", "phase", "line", "field", "values"}:
            raise ValueError("invalid clause structure")
        actor, phase, field = key = _slot(item)
        line, values = item["line"], item["values"]
        if (type(line) is not int or not 1 <= line <= len(_LINES)
                or actor not in ("A", "B", "O") or phase not in _PHASES or field not in _FIELDS
                or type(values) is not list or not 0 < len(values) <= len(_VALUES)
                or any(x not in _VALUES for x in values) or len(set(values)) != len(values)):
            raise ValueError("invalid evidence line or clause vocabulary")
        if key in slots:
            raise ValueError("duplicate or conflicting assertion")
        slots[key] = line, tuple(sorted(values))
    return slots


def _mock(second):
    """Hand-authored offline extractions with a missed button and a wrong value."""
    clauses = []

    def row(line, actor, phase, **fields):
        for field, value in fields.items():
            clauses.append(dict(line=line, actor=actor, phase=phase, field=field,
                                values=value.split("|")))

    row(1, "A", "初始", 报名状态="已报名", 取消报名="可用")
    row(2, "B", "初始", 候补状态="候补中", 关联活动="W17")
    row(3, "O", "初始", 已报名="阿禾", 已占名额="1", 临时预留="无")
    row(4, "A", "取消回执", 报名状态="已取消", 取消报名="不可用")
    for phase in ("第0拍", "第1拍"):
        row(5, "O", phase, 已报名="无", 已占名额="0", 临时预留="无|小川")
        row(6, "B", phase, 候补状态="候补中|待确认")
    row(7, "O", "第2拍", 已报名="无", 已占名额="0", 临时预留="小川")
    row(8, "B", "第2拍", 候补状态="待确认" if second else "候补中|待确认",
        关联活动="W17", 确认领取="可用")
    row(9, "B", "领取回执", 候补状态="已报名", 关联活动="W17", 确认领取="不可用")
    row(10, "O", "领取后", 已报名="小川", 已占名额="1", 临时预留="无")
    row(11, "A", "回读", 报名状态="已取消", 取消报名="不可用")
    row(12, "B", "回读", 候补状态="已报名", 关联活动="W17")
    if second:
        row(12, "B", "回读", 确认领取="不可用")
    return {"clauses": clauses}


def _gaps(first, second):
    index = _index(first)
    other = _index(second)
    return {name: [x for x in second["clauses"] if test(_slot(x))]
            for name, test in (("omissions", lambda key: key not in index),
                               ("disagreements", lambda key: key in index and index[key] != other[key]))}


def _digest(value):
    raw = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return sha256(raw.encode("utf8")).hexdigest()


def _begin(out, kind):
    # No import of bundle/staging here. Its dependencies load the signed contract.
    out = Path(out).resolve()
    root = Path(__file__).resolve().parents[1]
    if any(out.is_relative_to(root / p) for p in ("baseline", "reference", "contracts", "personaqa")):
        raise ValueError("protected source or evidence directory")
    out.mkdir(exist_ok=True, parents=True)
    if any(out.iterdir()):
        raise ValueError("choose a new or empty output directory")
    with (out / "manifest.json").open("x", encoding="utf8") as f:
        json.dump(dict(kind=kind, status="incomplete"), f)
    return out


def _finish(out, meta, files):
    hashes = {}
    for name, obj in files.items():
        with (out / name).open("x", encoding="utf8") as f:
            json.dump(obj, f, ensure_ascii=False, indent=2, allow_nan=False)
        hashes[name] = sha256((out / name).read_bytes()).hexdigest()
    manifest = dict(meta, status="complete", files=hashes)
    tmp = out / ".manifest.tmp"
    with tmp.open("x", encoding="utf8") as f:
        json.dump(manifest, f, ensure_ascii=False, indent=2, allow_nan=False)
    tmp.replace(out / "manifest.json")
    return manifest


def generate(out: Path, ask=None) -> dict:
    """Produce two independent suggestions. The caller owns transport and billing."""
    out = _begin(out, "draft")
    calls = requests()
    prompt_hash = _digest(calls)
    results = []
    for index, args in enumerate(calls):
        doc = _mock(index == 1) if ask is None else ask(*args)
        _index(doc)
        results.append(deepcopy(doc))
    first, second = results
    gaps = _gaps(first, second)
    meta = dict(kind="draft", decision="PREVIEW", schema_version="w17.draft.1",
                mode="mock" if ask is None else "adapter", model="NOT_RUN" if ask is None else None,
                prompt_hash=prompt_hash, review_minutes=None, suggestions=len(first["clauses"]),
                omissions=len(gaps["omissions"]), disagreements=len(gaps["disagreements"]))
    return _finish(out, meta, {"source.json": _source(), "draft.json": first,
                               "second.json": second, "gaps.json": gaps})


def _read(path, expected=None):
    p = Path(path)
    if (p.suffix != ".json" or not p.is_file() or p.is_symlink()
            or p.resolve() != p.absolute() or p.stat().st_size > 256_000):
        raise ValueError("invalid review input")
    raw = p.read_bytes()
    if expected is not None and sha256(raw).hexdigest() != expected:
        raise ValueError("draft evidence changed")
    return json.loads(raw.decode("utf-8-sig"), object_pairs_hook=_unique_keys)


def _read_draft(root):
    root = Path(root)
    meta = _read(root / "manifest.json")
    names = ("source.json", "draft.json", "second.json", "gaps.json")
    if (not isinstance(meta, dict) or meta.get("kind") != "draft"
            or meta.get("status") != "complete" or meta.get("decision") != "PREVIEW"
            or meta.get("schema_version") != "w17.draft.1"
            or meta.get("prompt_hash") != _digest(requests())
            or not isinstance(meta.get("files"), dict) or set(meta["files"]) != set(names)
            or not all(isinstance(v, str) for v in meta["files"].values())):
        raise ValueError("incomplete or incompatible draft")
    source, first, second, gaps = (_read(root / n, meta["files"][n]) for n in names)
    if source != _source() or gaps != _gaps(first, second):
        raise ValueError("inconsistent source or second perspective")
    return meta, first, second


def _targets(contract):
    # Local adjudication map. A step may require several predicates on one line.
    evidence = {"start_A": (1, "初始"), "waiting": (2, "初始"), "before": (3, "初始"),
                "cancel": (4, "取消回执"), "pre0": (5, "第0拍"), "pre1": (5, "第1拍"),
                "poll0": (6, "第0拍"), "poll1": (6, "第1拍"), "reserved": (7, "第2拍"),
                "poll2": (8, "第2拍"), "claim": (9, "领取回执"), "after": (10, "领取后"),
                "a_read": (11, "回读"), "b_read": (12, "回读")}
    targets = {}
    for rule in contract["rules"]:
        op, value = rule["op"], rule["value"]
        if op == "matches":
            fields = {k: [v] for k, v in value.items()}
        elif op == "one_of":
            fields = {rule["field"]: value}
        else:
            fields = {value: [{"enabled": "可用", "unavailable": "不可用"}[op]]}
        atoms = []
        for step in rule["steps"]:
            line, phase = evidence[step]
            for field, values in fields.items():
                atoms.append(dict(line=line, actor=rule["actor"], phase=phase,
                                  field=field, values=values))
        targets[rule["id"]] = atoms
    return targets


def _score(doc, targets):
    supplied = _index(doc)
    expected = set()
    issues = []
    counts = dict(hits=0, wrong=0, missing=0)
    for rule, atoms in targets.items():
        wanted = _index({"clauses": atoms})
        expected.update(wanted)
        missing = [a for a in atoms if _slot(a) not in supplied]
        wrong = [a for a in atoms if _slot(a) in supplied and supplied[_slot(a)] != wanted[_slot(a)]]
        counts["wrong" if wrong else "missing" if missing else "hits"] += 1
        if wrong or missing:
            issues.append(dict(rule=rule, missing=missing, wrong=wrong))
    extras = [x for x in doc["clauses"] if _slot(x) not in expected]
    total = len(targets)
    return dict(counts, total=total, wrong_rate=counts["wrong"]/total,
                missing_rate=counts["missing"]/total, unresolved=len(issues)+len(extras),
                issues=issues, extras=extras)


def review(draft: Path, out: Path, *, revision=None, owner=None, minutes=None, accept=None) -> dict:
    """Inspect a frozen submission locally. Acceptance binds the reviewed content."""
    from .contracts import approved, digest, load

    if owner is not None or minutes is not None:
        if (not isinstance(owner, str) or not re.fullmatch(r"[A-Za-z0-9_\-\u4e00-\u9fff]{1,48}", owner)
                or type(minutes) not in (float, int) or not math.isfinite(minutes) or minutes <= 0):
            raise ValueError("provide reviewer ID and actual positive review minutes together")
    if accept is not None and owner is None:
        raise ValueError("acceptance requires the responsible owner and measured minutes")
    meta, first, second = _read_draft(draft)
    if Path(out).resolve().is_relative_to(Path(draft).resolve()):
        raise ValueError("review must be outside the draft")
    candidate = _read(revision) if revision is not None else first
    signed = approved(load())
    targets = _targets(signed)
    metrics = {k: _score(d, targets) for k, d in
               (("draft", first), ("second", second), ("candidate", candidate))}
    signed_hash = digest(signed)
    draft_hash = _digest(meta)
    token = _digest(["w17.review.1", draft_hash, signed_hash, candidate, metrics])
    eligible = metrics["candidate"]["unresolved"] == 0
    if accept is not None and (accept != token or not eligible):
        raise ValueError("review digest mismatch or unresolved clauses, acceptance refused")

    files = {"candidate.json": candidate, "metrics.json": metrics}
    result = dict(kind="review", schema_version="w17.review.1", draft_sha256=draft_hash,
                  signed_sha256=signed_hash, review_sha256=token, eligible=eligible,
                  decision="PREVIEW", owner=owner, review_minutes=minutes, version=None,
                  recorded_utc=datetime.now(timezone.utc).isoformat(timespec="seconds"),
                  counts={k: metrics["candidate"][k] for k in
                          ("total", "hits", "wrong", "missing", "unresolved")})
    if accept is not None:
        # Equivalent observations only. Preserve dependency edges, timing,
        # triggers, controls and every predicate verbatim. Never replace the pin.
        version = signed["version"] + ".review-" + token[:16]
        accepted = dict(signed, version=version)
        result.update(decision="ACCEPTED", version=version, accepted_sha256=digest(accepted))
        files["accepted.json"] = accepted
    return _finish(_begin(out, "review"), result, files)


def register(subparsers):
    draft = subparsers.add_parser("draft", allow_abbrev=False, help="extract W17 rules for review")
    draft.add_argument("--out", type=Path, required=True)
    command = subparsers.add_parser("review", allow_abbrev=False, help="review a W17 draft offline")
    command.add_argument("--draft", type=Path, required=True)
    command.add_argument("--out", type=Path, required=True)
    command.add_argument("--revision", type=Path, help="separate corrected extraction JSON")
    command.add_argument("--owner", help="responsible reviewer ID")
    command.add_argument("--minutes", type=float, help="actual human review time")
    command.add_argument("--accept", metavar="SHA256", help="explicit acceptance of a preview digest")
    return draft


def handle(args):
    if args.command == "draft" and getattr(args, "provider", "mock") == "mock":
        return generate(args.out)
    if args.command == "review":
        return review(args.draft, args.out, revision=args.revision, owner=args.owner,
                      minutes=args.minutes, accept=args.accept)
    raise ValueError("unsupported local drafting mode")
