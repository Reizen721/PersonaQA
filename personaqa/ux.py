"""Local W17 discovery probes. Browser observations and scripted choices are separate."""

from hashlib import sha256
from importlib.metadata import version
import json
from pathlib import Path
from statistics import median

from .actions import Gateway
from .batch import Chromium
from .budget import Ledger
from .bundle import staging
from .capture import write_json
from .contracts import CONTRACT, RULES, digest
from .events import new_id
from .explore_browser import ExploreBrowser
from .fixtures.w17 import Fixture
from .records import fingerprint
from .snapshot import verify


_CLEAR = "候补名额 · 查看并确认"
_GENERIC = "服务记录"
_CELLS = {"base": (_CLEAR, 3), "vague": (_GENERIC, 3),
          "shuffle": (_CLEAR, 1), "vague_shuffle": (_GENERIC, 1)}
_EDGES = (("copy", "vague", "base"), ("copy", "vague_shuffle", "shuffle"),
          ("position", "base", "shuffle"), ("position", "vague", "vague_shuffle"))


def _bounded(labels, tried):
    """Receives only visible menu text and the receiver's own previous choices."""
    if len(tried) >= 3:
        return None
    remaining = [label for label in labels if label not in tried]
    for label in remaining:
        if any(term in label for term in ("候补", "名额", "确认")):
            return label
    return remaining[0] if remaining else None


def _menu(copy, position):
    items = ["我的活动", "消息中心", copy, "电子凭证", "个人设置"]
    return items if position == 3 else items[2:] + items[:2]


def _line(stream, data):
    stream.write(json.dumps(data, ensure_ascii=False, allow_nan=False) + "\n")
    stream.flush()


def _matches(event, rule):
    clause = RULES[rule]
    return (event["status"] == 200 and event["role"] == clause["actor"]
            and event["fields"] == clause["value"])


def _walk(driver, ledger, record, select, copy, position):
    gateway = Gateway(ledger)
    current = {}
    menu = _menu(copy, position)

    def view(role):
        return gateway.issue(role, current[role], driver.choices(role), submit=True,
                             back=driver.can_back(role), refresh=driver.can_refresh(role))

    def act(role, op, observation=None, item=None):
        observation = observation or view(role)
        action = dict(op=op, observation_id=observation["observation_id"])
        if item is not None:
            action["target_id"] = item["target_id"]
        target = gateway.consume(role, action)
        event = driver.perform(role, op, target, 0)
        record(event, op, target["label"] if target else None)
        current[role] = event
        return event

    for role in "ABO":
        charge = ledger.reserve(actor=role, actions=2, reason="start")
        ledger.settle(charge, 0)
        current[role] = driver.start(role)
        record(driver.login_events[-1], "login")
        record(current[role], "home")

    booked, personal, before = (current[r] for r in "ABO")
    if not (_matches(booked, "booked") and _matches(before, "initial")
            and personal["path"] == "/home" and not personal["fields"]
            and personal["links"] == _menu(_GENERIC, position)):
        raise ValueError("unexpected initial W17 state")
    ready = view("A")
    if len(ready["choices"]) != 1:
        raise ValueError("expected one cancellation control")
    cancelled = act("A", "choose", ready, ready["choices"][0])
    reserved = act("O", "refresh")
    home = act("B", "refresh")
    if not (_matches(cancelled, "cancelled") and not cancelled["enabled"]
            and _matches(reserved, "reserved") and home["path"] == "/home"
            and home["links"] == menu and not home["fields"]):
        raise ValueError("non-equivalent handoff or menu")
    initial_hash = fingerprint([(e["role"], e["heading"], e["fields"], e["enabled"], e["tick"])
                                for e in (booked, personal, before, cancelled, reserved, home)])

    # No login, refresh, back or failed click can become the first menu selection.
    tried, backs = [], 0
    direct = completed = missing_claim = False
    receipt = first = None
    while True:
        options = view("B")
        links = [c for c in options["choices"] if c["kind"] == "link"]
        labels = [c["label"] for c in links]
        if labels != menu:
            raise ValueError("menu drift or inaccessible link")
        choice = select(labels, tuple(tried))
        if choice is None:
            gateway.consume("B", dict(op="abstain", observation_id=options["observation_id"]))
            break
        landing = act("B", "choose", options, links[labels.index(choice)])
        tried.append(choice)
        if first is None:
            first = landing
            direct = landing["path"] == "/service"
        detail = view("B")
        button = next((c for c in detail["choices"] if c["kind"] == "button"), None)
        if button:
            receipt = act("B", "choose", detail, button)
            read_b, roster, read_a = (act(role, "refresh") for role in "BOA")
            completed = (_matches(landing, "offered") and _matches(receipt, "claimed")
                         and not receipt["enabled"] and _matches(read_b, "b_read")
                         and not read_b["enabled"] and _matches(roster, "roster")
                         and _matches(read_a, "a_read") and not read_a["enabled"])
            break
        missing_claim |= landing["path"] == "/service"
        act("B", "back", detail)
        backs += 1
    stop = receipt or current["B"]
    return dict(initial_hash=initial_hash, home_ref=home["screenshot"],
                first_choice=tried[0] if tried else None, first_ref=first and first["screenshot"],
                first_ms=first and first["monotonic_ms"] - home["monotonic_ms"],
                selections=tried, direct=direct, backs=backs, submitted=receipt is not None,
                completed=completed, missing_claim=missing_claim, stop_ref=stop["screenshot"],
                elapsed_ms=stop["monotonic_ms"] - home["monotonic_ms"])


def _attempt(root, browser, case, mode):
    copy, position = _CELLS[case]
    run_id = new_id()
    folder = root / "traces" / run_id
    folder.mkdir(parents=True)
    fixture = Fixture(case)
    ledger = Ledger(max_calls=0, max_micros=0)

    def known(labels, tried):
        return copy if not tried and copy in labels else None

    with (folder / "events.jsonl").open("x", encoding="utf-8") as stream:
        def record(event, operation, label=None):
            _line(stream, dict(event, run_id=run_id, operation=operation, label=label))

        with fixture as site, ExploreBrowser(browser, site.url, folder) as driver:
            result = _walk(driver, ledger, record, known if mode == "reference" else _bounded,
                           copy, position)
        session = dict(driver.metadata, run_id=run_id, instance_id=fixture.instance_id,
                       browser_name="chromium", browser_version=browser.version, ledger=ledger.snapshot())
        write_json(folder / "session.json", session)
    stop_reason = "receipt" if result["submitted"] else (
        "local_help_request" if mode == "bounded" else "reference_unavailable")
    return dict(case=case, mode=mode, copy=copy, position=position, engine="browser",
                model="NOT_RUN", decision="scripted", run_id=run_id, reset_hash=fixture.reset_hash,
                instance_id=fixture.instance_id, trace_ref=f"traces/{run_id}/events.jsonl",
                stop_reason=stop_reason, help_requests=int(stop_reason == "local_help_request"), **result)


def _review(reference, probe):
    if not reference["completed"] or not reference["direct"]:
        return "CHECK_REFERENCE"
    if probe["missing_claim"] or (probe["submitted"] and not probe["completed"]):
        return "CHECK_EVIDENCE"
    if not probe["direct"] or probe["backs"] or probe["help_requests"]:
        return "UX_REVIEW"
    return "NO_SIGNAL"


def _metrics(rows):
    durations = [r["elapsed_ms"] for r in rows if r["completed"]]
    choices = sum(r["first_choice"] is not None for r in rows)
    direct = sum(r["direct"] for r in rows)
    return dict(saved=len(rows), choices=choices, direct=direct,
                direct_per_saved=direct / len(rows) if rows else None,
                direct_per_choice=direct / choices if choices else None,
                backs=sum(r["backs"] for r in rows),
                help_requests=sum(r["help_requests"] for r in rows),
                within_60s=sum(ms <= 60_000 for ms in durations), completed=len(durations),
                median_completion_ms=median(durations) if durations else None)


def _summary(rows):
    if (len({r["initial_hash"] for r in rows}) != 1
            or len({r["instance_id"] for r in rows}) != 2 * len(_CELLS)):
        raise ValueError("unequal business state or reused fixture")
    cells = {}
    probes = []
    for case, (copy, position) in _CELLS.items():
        reference, probe = (r for r in rows if r["case"] == case)
        if (reference["mode"], probe["mode"]) != ("reference", "bounded"):
            raise ValueError("incorrect mode pairing")
        if reference["reset_hash"] != probe["reset_hash"]:
            raise ValueError("reset mismatch")
        probes.append(probe)
        cells[case] = dict(copy=copy, position=position, reference=reference["run_id"],
                           bounded=probe["run_id"], review=_review(reference, probe),
                           metrics=_metrics([probe]))
    pairs = [{"factor": factor, "from": a, "to": b,
              "delta": {k: cells[b]["metrics"][k] - cells[a]["metrics"][k]
                        for k in ("direct", "backs", "help_requests", "completed")}}
             for factor, a, b in _EDGES]
    return dict(status="complete", engine="browser", decision="scripted", model="NOT_RUN",
                humans="NOT_RUN", release_blocking=False, runs=len(rows), cells=cells, pairs=pairs,
                references_passed=sum(c["review"] != "CHECK_REFERENCE" for c in cells.values()),
                ux_reviews=sum(c["review"] == "UX_REVIEW" for c in cells.values()),
                bounded=_metrics(probes),
                by_copy={label: _metrics([r for r in probes if r["copy"] == label])
                         for label in (_CLEAR, _GENERIC)})


def _index(rows, summary):
    lines = [
        "# W17 个人首页走查",
        "",
        "点击来自真实 Chromium，选择来自本地脚本。未调用模型，未开展真人测试。"
        "仅将受限探索和同一菜单下的独立参考相对照。体验待核线索不阻断发布。",
        "",
        "|菜单|脚本|首选与落地|直达|回退|求助|毫秒|完成|证据|复核|",
        "|---|---|---|---|---:|---:|---:|---|---|---|",
    ]
    for r in rows:
        reference = r["mode"] == "reference"
        result = summary["cells"][r["case"]]["review"] if not reference else "可达性参考"
        first = f"[{r['first_choice']}]({r['first_ref']})" if r["first_ref"] else "未选择"
        evidence = (f"[首页]({r['home_ref']}) · [结束]({r['stop_ref']}) · "
                    f"[事件]({r['trace_ref']})")
        values = (r["case"], "已知路径" if reference else "受限探索", first,
                  "是" if r["direct"] else "否", r["backs"], r["help_requests"], r["elapsed_ms"],
                  "是" if r["completed"] else "否", evidence, result)
        lines.append("|" + "|".join(map(str, values)) + "|")
    lines.extend(["", "时间含浏览器操作和截图开销。求助只计本地意图。"
                  "菜单位置变体循环移动整组菜单，不能单独归因于某一项。",
                  "", "[四格与配对汇总](summary.json) · [逐次记录](runs.jsonl) · [文件哈希](manifest.json)"])
    return "\n".join(lines) + "\n"


def run(out: Path) -> dict:
    """Run four fresh reference/probe pairs. Failure leaves the batch incomplete."""
    verify()
    manifest = dict(kind="ux", engine="browser", decision="scripted", model="NOT_RUN",
                    humans="NOT_RUN", browser_name="chromium", playwright=version("playwright"),
                    contract_sha256=digest(CONTRACT), object_key=CONTRACT["object_key"])
    with staging(Path(out), manifest) as root:
        chromium = Chromium()
        rows = []
        with chromium.stack, (root / "runs.jsonl").open("x", encoding="utf-8") as stream:
            try:
                for case in _CELLS:
                    for mode in ("reference", "bounded"):
                        row = _attempt(root, chromium.acquire(), case, mode)
                        rows.append(row)
                        _line(stream, row)
            finally:
                chromium.close_browser()
        summary = _summary(rows)
        write_json(root / "summary.json", summary)
        (root / "review.md").write_text(_index(rows, summary), encoding="utf-8")
        hashes = {p.relative_to(root).as_posix(): sha256(p.read_bytes()).hexdigest()
                  for p in root.rglob("*") if p.is_file() and p.name != "manifest.json"}
        manifest.update(status="complete", rows=len(rows), browser_closed=True, evidence_hashes=hashes)
    return summary
