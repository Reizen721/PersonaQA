"""Local, script-free comparison of W17 exploration runs and their replays."""

import argparse
import json
import re
import sys
from collections import Counter
from hashlib import sha256
from html import escape
from itertools import groupby
from pathlib import Path
from tempfile import NamedTemporaryFile
from uuid import UUID

from .events import _unique_keys
from .explore_judge import evaluate
from .explore_replay import FILES, read as read_trace
from .records import fingerprint
from .report.safe import VISIBLE, clean


_CONTROLLERS = {"script": "手写脚本", "single": "单控制器", "multi": "多角色协作"}
_STATUS = {"complete": "已完成", "error": "执行异常", "stopped": "已停止"}
_ROLES = {"A": "阿禾", "B": "小川", "O": "组织者"}
_OPS = {"choose": "选择", "back": "返回", "refresh": "刷新", "wait": "等待", "start": "登录",
        "home": "进入首页", "finish": "结束", "abstain": "放弃", "observe": "查看"}
_CHECKS = {"after": "组织者复查", "a_read": "阿禾回读", "b_read": "小川回读"}
_FILES = {"manifest.json": "运行清单", "actions.jsonl": "行动", "events.jsonl": "观察",
          "decisions.json": "决策", "budget.json": "账本", "findings.json": "判定"}


def _text(value):
    return escape(clean(value))


def _usd(micros):
    dollars, fraction = divmod(abs(micros), 1_000_000)
    return ("-$" if micros < 0 else "$") + str(dollars) + "." + str(fraction).zfill(6).rstrip("0").ljust(2, "0")


def _directory(root, value):
    if not isinstance(value, str) or not re.fullmatch(r"[\w-]+(?:/[\w-]+)*", value):
        raise ValueError("invalid evidence directory")
    path = root / value
    if path.resolve() != path or not path.is_relative_to(root):
        raise ValueError("linked evidence directory")
    return path


def _file(directory, name):
    if not isinstance(name, str) or not re.fullmatch(r"(?:[\w-]+/)*[\w.-]+\.(?:jsonl?|png)", name):
        return None
    path = directory / name
    if path.resolve() == path and path.is_file() and path.stat().st_nlink == 1:
        return path
    return None


def _read(directory, name, fallback):
    path = _file(directory, name)
    if not path:
        return fallback
    raw = path.read_text("utf-8-sig")
    if name.endswith(".jsonl"):
        value = [json.loads(line, object_pairs_hook=_unique_keys) for line in raw.splitlines()]
    else:
        value = json.loads(raw, object_pairs_hook=_unique_keys)
    if not isinstance(value, type(fallback)) or isinstance(value, list) and not all(isinstance(v, dict) for v in value):
        raise ValueError("invalid exploration evidence")
    return value


def _link(out, path, label):
    return f'<a href="{escape(path.relative_to(out).as_posix())}">{label} ↗</a>'


def _image(out, directory, event):
    name = event.get("screenshot")
    if isinstance(name, str) and name.endswith(".png"):
        path = _file(directory, name)
        if path:
            image = path.read_bytes()
            digest = event.get("screenshot_sha256")
            if image.startswith(b"\x89PNG\r\n\x1a\n") and (not digest or sha256(image).hexdigest() == digest):
                return _link(out, path, "截图")
    return '<span class="warn">截图缺失或无效</span>'


def _validate(out, summary):
    if summary.get("provider") not in ("mock", "openai") or not isinstance(summary.get("runs"), list):
        raise ValueError("invalid exploration summary")
    runs = summary["runs"]
    if not runs or any(not isinstance(row, dict) for row in runs):
        raise ValueError("empty or invalid runs")
    for item in (summary, *runs):
        keys = ("cap_micros",) if item is summary else ("actions", "calls", "model_calls")
        if any(type(item.get(k)) is not int or item[k] < 0 for k in (*keys, "charged_micros", "held_micros")):
            raise ValueError("invalid counters")
    paths = set()
    for row in runs:
        if (row.get("controller") not in _CONTROLLERS or row.get("status") not in _STATUS
                or row.get("verdict") not in ("PASS", "FAIL", "UNKNOWN", "ERROR")
                or row.get("replay") not in ("REPRODUCED", "DRIFT", "ERROR", "NOT_RUN")
                or not isinstance(row.get("case"), str) or not row["case"].strip()):
            raise ValueError("invalid run metadata")
        for name in (row["path"], row.get("replay_path")):
            if name is not None:
                path = _directory(out, name)
                if path in paths:
                    raise ValueError("shared evidence directory")
                paths.add(path)
    if (len({(r["case"], r["controller"]) for r in runs}) != len(runs)
            or len({r["run_id"] for r in runs}) != len(runs)):
        raise ValueError("duplicate comparison cell or run ID")
    if summary["provider"] == "mock" and any(r["model_calls"] for r in runs):
        raise ValueError("mock batch claims live inference")


_COUNTERS = ("actions", "calls", "charged_micros", "held_micros")
_REPORTED = (*_COUNTERS, "model_calls", "model_responses", "observations", "controller", "case",
             "run_id", "status", "verdict", "reason", "error")
_GAPS = (ValueError, TypeError, KeyError, AttributeError, OSError, RuntimeError)


def _expect(record, **values):
    if any(type(record[key]) is not type(value) or record[key] != value for key, value in values.items()):
        raise ValueError("inconsistent exploration records")


def _batch_consistent(out, summary, plan):
    ledger = _read(out, "budget.json", {})
    tasks = plan["tasks"]
    runs = summary["runs"]
    _expect(summary, plan_hash=fingerprint(plan), blind_eligible=False)
    _expect(plan, provider=summary["provider"], model=summary["model"], cap_micros=summary["cap_micros"])
    _expect(plan, engine="browser", blind_eligible=False)
    _expect(ledger["limits"], micros=summary["cap_micros"])
    if len(runs) > len(tasks) or (summary["status"] == "complete" and len(runs) != len(tasks)):
        return False
    for task, row in zip(tasks, runs):
        _expect(row, **{k: task[k] for k in ("case", "controller", "path")})
    totals = {k: sum(r[k] for r in runs) for k in (*_COUNTERS, "model_calls", "model_responses")}
    _expect(ledger, **{k: totals[k] for k in _COUNTERS}, micros=totals["charged_micros"] + totals["held_micros"])
    _expect(summary, **{k: v for k, v in totals.items() if k != "actions"})
    return True


def _verified_trial(directory, provider, model):
    """Recompute trace, business result, model accounting and sidecar digests from disk."""
    info = _read(directory, "manifest.json", {})
    _expect(info, scenario="w17", mode="explore", browser_closed=True, error=None, provider=provider,
            model=model, blind_eligible=False, status="complete")
    for key in ("run_id", "instance_id"):
        if str(UUID(info[key])) != info[key]:
            raise ValueError("invalid trial identity")
    if any(not _file(directory, name) for name in FILES):
        raise ValueError("missing trial file")
    # Resolve only local PNG references before handing the record to the replay reader.
    for event in _read(directory, "events.jsonl", []):
        name = event["screenshot"]
        expected = f'traces/{info["run_id"]}/{event["sequence"]:02}-{event["step"]}.png'
        if name != expected or not _file(directory, name):
            raise ValueError("missing or foreign screenshot")
    checked, events, actions = read_trace(directory)
    session = _read(directory, "session.json", {})
    _expect(session, isolated=True)
    contexts = {c["role"]: c["context_id"] for c in session["contexts"]}
    if (len(session["contexts"]) != 3 or set(contexts) != set(_ROLES) or len(set(contexts.values())) != 3
            or any(e["context_id"] != contexts[e["role"]] for e in events)):
        raise ValueError("invalid role sessions")
    for context in session["contexts"]:
        _expect(context, closed=True, identity_verified=True)
    assessment = evaluate(events)
    _expect(info, verdict=assessment["verdict"], reason=assessment["reason"])
    if (checked != info or _read(directory, "findings.json", []) != assessment["findings"]
            or any(action["result"] != "ok" for action in actions)):
        raise ValueError("inconsistent trial result")
    budget = _read(directory, "budget.json", {})
    decisions = _read(directory, "decisions.json", [])
    for entry in decisions:
        _expect(entry, provider=provider, model=model)
        if entry["inference"] not in ("NOT_RUN", "ATTEMPTED", "LIVE"):
            raise ValueError("invalid inference record")
    paid = sum(d["actual_micros"] or 0 for d in decisions)
    held = sum(d["reserved_micros"] for d in decisions if d["actual_micros"] is None)
    _expect(info, calls=len(decisions), charged_micros=paid, held_micros=held,
            model_calls=sum(d["inference"] != "NOT_RUN" for d in decisions),
            model_responses=sum(d["inference"] == "LIVE" for d in decisions))
    _expect(budget, **{k: info[k] for k in _COUNTERS}, micros=paid + held)
    if (provider != "openai" and info["model_calls"]) or (provider is None and decisions):
        raise ValueError("unexpected inference activity")
    if provider == "openai" and not info["model_responses"]:
        raise ValueError("no live response")
    return info


def _assess(out, summary, plan):
    """Trust positive claims only after corroboration. Preserve stopped attempts and gaps."""
    try:
        batch_ok = _batch_consistent(out, summary, plan)
    except _GAPS:
        batch_ok = False
    seen = {row["run_id"] for row in summary["runs"]}
    results = []
    for row in summary["runs"]:
        result = dict(row, source_checked=False, replay_checked=False)
        results.append(result)
        if row["status"] != "complete":
            continue
        try:
            script = row["controller"] == "script"
            source = _verified_trial(_directory(out, row["path"]), None if script else summary["provider"],
                                     None if script else summary["model"])
            _expect(source, **{k: row[k] for k in _REPORTED})
            if source["instance_id"] in seen:
                continue
            seen.add(source["instance_id"])
            result["source_checked"] = True
            if row["replay"] != "REPRODUCED" or not row.get("replay_path") or not batch_ok:
                continue
            proof = _verified_trial(_directory(out, row["replay_path"]), None, None)
            _expect(proof, controller="replay", replay=row["replay"], source_run_id=source["run_id"],
                    source_hash=source["trajectory_hash"], trajectory_hash=source["trajectory_hash"],
                    case=source["case"], reset_hash=source["reset_hash"], verdict=source["verdict"],
                    calls=0, model_calls=0, model_responses=0, charged_micros=0, held_micros=0)
            identities = {proof["run_id"], proof["instance_id"]}
            if len(identities) == 2 and seen.isdisjoint(identities):
                seen.update(identities)
                result["replay_checked"] = True
        except _GAPS:
            continue
    return dict(summary, runs=results, batch_checked=batch_ok)


def _header(summary):
    runs = summary["runs"]
    total = sum(r["model_calls"] for r in runs)
    label = ("离线模拟决策 · 模型 NOT_RUN" if summary["provider"] == "mock"
             else f'OpenAI · {_text(summary["model"])} · 真实模型请求 {total} 次')
    if summary["provider"] == "openai" and "model_responses" in summary:
        label += f' · 真实响应 {_text(summary["model_responses"])} 次'
    cap, paid, held = (summary[k] for k in ("cap_micros", "charged_micros", "held_micros"))
    available = cap - paid - held
    remaining = "可用" if available >= 0 else "超出上限"
    value = min(100, (paid + held) * 100 / max(cap, 1))
    warning = ""
    if not summary["batch_checked"]:
        warning = '<p class="warn">批次计划或账本未核验，金额与调用数仅为汇总记录。</p>'
    return f"""<header id="overview">
      <div><div class="brand"><i></i>PersonaQA　/　W17　/　M3</div><h1>候补交接路径对照</h1>
        <b>{label}</b><p>本地虚构活动 · 已知样例调试 · <strong>非盲测</strong><br>
        用于复查行动和页面证据，不能据此判断控制器优劣。</p></div>
      <aside><div class="split"><b>批次预算 · USD</b><span>上限 {_usd(cap)}</span></div>
        <div class="amount">{_usd(paid)} <small>已结算</small></div>
        <div class="meter"><div style="width:{value:.3f}%"></div></div>
        <div class="split"><span>待结算预留 {_usd(held)}</span><span>{remaining} {_usd(abs(available))}</span></div>
        {warning}</aside></header>"""


def _badge(row):
    if not row["source_checked"] and (row["status"] == "complete" or row["verdict"] == "PASS"):
        return '<b class="badge warn">未核验</b>'
    verdict = row["verdict"]
    tone = {"PASS": "good", "FAIL": "bad", "UNKNOWN": "warn", "ERROR": "error"}.get(verdict, "")
    return f'<b class="badge {tone}">{_text(verdict)}</b>'


def _matrix(summary, plan):
    runs = summary["runs"]
    # A stopped batch can have fewer rows than the preregistered local task matrix.
    cases = list(dict.fromkeys(row["case"] for row in [*plan.get("tasks", []), *runs]))
    cells = {(r["case"], r["controller"]): (n, r) for n, r in enumerate(runs, 1)}
    total = sum(r["source_checked"] for r in runs)
    verified = sum(r["replay_checked"] for r in runs)
    status = {"incomplete": "批次未完成", "complete": "批次已完成"}.get(summary.get("status"), "演示结果")
    if summary.get("status") == "complete" and verified != len(runs):
        status = "批次未核验"
    html = [f'<div class="split"><h2>{status}</h2><small>{len(cases)} 项场景 · {total}/{len(cases)*3} 次首测核实'
            f' · {verified} 次重放核实一致</small></div><div class="scroll"><table class="matrix">'
            '<thead><tr><th>场景</th>']
    html.extend(f'<th>{label} <code>{key}</code></th>' for key, label in _CONTROLLERS.items())
    html.append("</tr></thead><tbody>")
    for i, case in enumerate(cases, 1):
        html.append(f'<tr><th scope="row"><code>{i:02}</code> {_text(case)}</th>')
        for controller in _CONTROLLERS:
            cell = cells.get((case, controller))
            if not cell:
                html.append("<td>未执行</td>")
                continue
            n, row = cell
            state = _STATUS[row["status"]] if row["status"] != "complete" else f'{row["actions"]} 步'
            html.append(f'<td><a href="#run-{n}">{_badge(row)} <span>{state} · {row["calls"]} 次调用</span> ↓</a></td>')
        html.append("</tr>")
    html.append('</tbody></table></div><p class="note">点击结果查看账号切换与证据。调用数含模拟与重试。'
                'FAIL 表示观察到业务违规，UNKNOWN 表示证据不足。执行异常与重放结果单独记录。</p>')
    return "".join(html)


def _observations(actions, events):
    """Preserve initial observations and actions without page responses."""
    positions = {e["event_id"]: n for n, e in enumerate(events)}
    if len(positions) != len(events):
        raise ValueError("duplicate event ID")
    cursor = 0
    for action in actions:
        n = positions.get(action.get("observation_id"))
        if n is None:
            yield action, None
            continue
        if n < cursor or action["role"] != events[n]["role"]:
            raise ValueError("out-of-order or cross-role observation")
        while cursor < n:
            yield None, events[cursor]
            cursor += 1
        yield action, events[n]
        cursor = n + 1
    for event in events[cursor:]:
        yield None, event


def _fields(event):
    return " · ".join(f"{k}={_text(v)}" for k, v in event["fields"].items() if k in VISIBLE)


def _controls(event):
    enabled = Counter(event["enabled"])
    items = []
    for button in event["buttons"]:
        state = "可用" if enabled[button] > 0 else "禁用"
        enabled[button] -= 1
        items.append(f"{_text(button)}（{state}）")
    if event["links"]:
        items.append("可见链接　" + "、".join(map(_text, event["links"])))
    return " · ".join(items)


def _timeline(out, directory, actions, events):
    html = ['<div class="scroll"><table class="trace"><thead><tr><th>拍次</th><th>账号</th><th>可见行动</th>'
            '<th>页面与控件</th><th>响应</th><th>证据</th></tr></thead><tbody>']
    for action, event in _observations(actions, events):
        role, tick = (event or action)["role"], (event or action)["tick"]
        when = "取消前" if tick == -1 else f"第 {_text(tick)} 拍"
        action_text = "未关联行动"
        if action:
            op = action["op"]
            target = action.get("target") or {}
            action_text = _text(_OPS.get(op, op))
            if target:
                action_text += f'「{_text(target.get("label"))}」'
            source = action.get("source")
            source = {"operator": "操作者", "fixed": "固定观察"}.get(source, source)
            action_text += f'<small>{_text(source)}</small>'
        html.append(f'<tr><td>{when}</td><td>{_text(role)} {_ROLES.get(role, "")}</td><td>{action_text}</td>')
        if event is None:
            message = "关联观察缺失" if action.get("observation_id") else "未关联页面观察"
            html.append(f'<td colspan="3">{message}　{_text(action.get("result"))}</td></tr>')
            continue
        mark = event.get("checkpoint") or event["step"]
        label = _CHECKS.get(mark, "观察")
        html.append(f'<td><small>#{_text(event["sequence"])} · {label} · {_text(mark)}</small>'
                    f'{_text(event["heading"])}　{_fields(event)}<small>{_controls(event)}</small></td>'
                    f'<td>{_text(event["method"])} {_text(event["status"])}</td>'
                    f'<td>{_image(out, directory, event)}</td></tr>')
    html.append("</tbody></table></div>")
    return "".join(html)


def _detail(out, n, row):
    directory = _directory(out, row["path"])
    events = _read(directory, "events.jsonl", [])
    actions = _read(directory, "actions.jsonl", [])
    findings = _read(directory, "findings.json", [])
    budget = _read(directory, "budget.json", {})
    manifest = _read(directory, "manifest.json", {})
    limits = budget.get("limits", {})
    accounts = ([step["to"] for step in manifest.get("switches", [])]
                or [a["role"] for a in actions if a.get("source") != "fixed"])
    switches = " → ".join(f"{role} {_ROLES[role]}" for role, _ in groupby(accounts) if role in _ROLES)
    links = [_link(out, path, label) for name, label in _FILES.items() if (path := _file(directory, name))]
    replay = _text(row["replay"])
    if row["replay"] == "REPRODUCED" and not row["replay_checked"]:
        replay = '<b class="warn">未核验 · 证据缺失或不一致</b>'
    if row.get("replay_path"):
        target = _directory(out, row["replay_path"])
        path = _file(target, "manifest.json")
        proof = _read(target, "manifest.json", {})
        if row["replay"] != "REPRODUCED" and (proof.get("source_run_id") != row["run_id"]
                                             or proof.get("replay") != row["replay"]):
            replay += "（未核验）"
        replay += "　" + (_link(out, path, "重放清单") if path else "重放清单缺失")
        if "model_calls" in proof:
            replay += f' · 重放模型请求 {_text(proof["model_calls"])} 次'
    if row.get("replay_error"):
        replay += " · " + _text(row["replay_error"])
    browser = ""
    if manifest.get("engine") == "browser" and manifest.get("browser_version"):
        browser = f'Chromium {_text(manifest["browser_version"])} · '
    status = _STATUS[row["status"]]
    if row["status"] == "complete" and not row["source_checked"]:
        status = "首测未核验"
    html = [f"""<article id="run-{n}"><div class="split sticky">
        <h2>{_text(row["case"])}　{_CONTROLLERS[row["controller"]]}　{_badge(row)}</h2>
        <a href="#overview">↑ 返回对照表</a></div>
        <small>{browser}运行 {_text(row["run_id"])} · {status}　/　重放 {replay}</small>
        <p><strong>判定</strong>　{_text(row["reason"])}</p>"""]
    if row.get("error"):
        html.append(f'<p class="error">执行记录　{_text(row["error"])}</p>')
    for item in findings:
        html.append(f'<p class="finding">{_text(item.get("status"))} · {_text(item.get("role"))} · {_text(item.get("step"))}　'
                    f'预期「{_text(item.get("expected"))}」　实际「{_text(item.get("observed"))}」</p>')
    cost = f'已结算 {_usd(row["charged_micros"])} · 待结算预留 {_usd(row["held_micros"])}'
    if type(limits.get("micros")) is int:
        cost += f' · 本次上限 {_usd(limits["micros"])}'
    elapsed = ""
    if type(budget.get("elapsed_ms")) is int:
        elapsed = f'用时 {budget["elapsed_ms"] / 1000:.2f} / {_text(limits.get("seconds"))} 秒　'
    html.append(f'<p class="budget">行动 {row["actions"]} / {_text(limits.get("actions"))}　'
                f'调用 {row["calls"]} / {_text(limits.get("calls"))}　{elapsed}真实模型请求 {row["model_calls"]} 次　'
                f'{cost}</p><p><strong>操作账号切换</strong>　{switches or "无账号行动记录"}</p>')
    if not events or not actions:
        html.append('<p class="warn">行动或观察记录缺失，无法完整还原路径。</p>')
    html.append('<div class="readback">')
    for role, name in _ROLES.items():
        last = next((e for e in reversed(events) if e["role"] == role), None)
        title = _CHECKS.get(last.get("checkpoint"), "末次观察") if last else "无记录"
        state = (_fields(last) or _text(last["heading"])) if last else "—"
        response = f'HTTP {_text(last["status"])}' if last else ""
        html.append(f'<div><small>{role} {name} · {title}　{response}</small>{state}</div>')
    html.append("</div>" + _timeline(out, directory, actions, events))
    html.append('<footer>本地证据　' + "　".join(links) + "</footer></article>")
    return "".join(html)


def render(out: Path, summary: dict) -> None:
    """Rebuild only report.html. Prefer an explicit evidence gap to an unsafe link."""
    out = out.resolve(strict=True)
    _validate(out, summary)
    plan = _read(out, "plan.json", {})
    summary = _assess(out, summary, plan)
    sections = [_HEAD, _header(summary), _matrix(summary, plan)]
    sections.extend(_detail(out, n, row) for n, row in enumerate(summary["runs"], 1))
    sections.append("</main></body></html>")
    tmp = NamedTemporaryFile("w", encoding="utf-8", dir=out, delete=False)
    try:
        with tmp:
            tmp.write("\n".join(sections))
        Path(tmp.name).replace(out / "report.html")
    finally:
        Path(tmp.name).unlink(missing_ok=True)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("batch", type=Path)
    args = parser.parse_args(argv)
    try:
        out = args.batch.resolve(strict=True)
        render(out, _read(out, "summary.json", {}))
    except (OSError, ValueError, KeyError, TypeError, AttributeError, RuntimeError) as exc:
        print(f"无法生成报告，请核对本地批次和证据格式（{type(exc).__name__}）。", file=sys.stderr)
        return 2
    return 0


_HEAD = """<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none';style-src 'unsafe-inline';base-uri 'none';form-action 'none'">
<title>PersonaQA · W17 候补交接路径对照</title><style>
:root{--ink:#183630;--muted:#516b66;--rule:#d7e3dd;--accent:#006753;--paper:#f4f7f4}
*{box-sizing:border-box}body{margin:0;color:var(--ink);background:var(--paper);font:14px/1.55 system-ui,"Microsoft YaHei",sans-serif}
main{width:min(1180px,94vw);margin:auto;padding:26px 0 80px;overflow-wrap:anywhere}
header,.split{display:flex;justify-content:space-between;align-items:center;gap:12px;flex-wrap:wrap}
header{margin-bottom:16px}h1,h2,p{margin:8px 0}h1{font-size:clamp(26px,3.4vw,37px);letter-spacing:-.04em}h2{font-size:19px}
.brand{font:700 13px ui-monospace,monospace;color:var(--accent);letter-spacing:.08em}
i{display:inline-block;width:10px;height:10px;border-radius:50%;background:#006753;box-shadow:7px 0 #75b6a5,14px 0 #ccd9ae;margin-right:22px}
small,.note,code{color:var(--muted);font-size:13px}code{font-weight:400;font-family:ui-monospace,monospace}
aside{padding:18px 23px;background:#113f36;color:#f9fdf9;border-radius:14px;min-width:39%;font-size:13px}
aside small{color:#c5dad2}.amount{font-size:29px;font-weight:650;font-variant-numeric:tabular-nums;margin:5px 0}
.meter{background:#45695d;height:6px;border-radius:8px;overflow:hidden;margin:8px 0}.meter div{height:100%;background:#c5e498}
.scroll{overflow:auto;border:1px solid var(--rule);border-radius:11px;background:white}
table{width:100%;border-collapse:collapse;text-align:left}td,th{padding:11px 13px;border-bottom:1px solid var(--rule)}
thead{background:#e7efea}tr:last-child td,tbody tr:last-child th{border-bottom:0}
a{color:var(--accent);text-underline-offset:3px}a:focus-visible{outline:3px solid #ad6200;outline-offset:-3px}
.matrix{min-width:930px}.matrix th{width:25%}.matrix td{padding:0}.matrix a{display:flex;gap:12px;align-items:center;
padding:10px 12px;text-decoration:none;color:var(--muted);font-size:13px}.matrix a:hover{background:#edf6f1}
.badge{display:inline-block;padding:3px 9px;background:#edf0f1;border-radius:6px;font:700 13px ui-monospace,monospace}
.good{color:#005c46;background:#def2e9}.bad{color:#9b2f28;background:#ffe9e3}
.warn{color:#855208;background:#fff2d6}.error{color:#742d88;background:#f7e9fb}
article{margin-top:32px;padding:0 24px 18px;background:white;border:1px solid var(--rule);border-radius:14px}
article:target{border-color:var(--accent)}.sticky{position:sticky;top:0;background:white;border-bottom:1px solid var(--rule);padding:8px 0;margin-bottom:12px}
.budget,.finding,.error{padding:8px 11px;border-radius:5px}.budget{background:#edf4ef}.finding{background:#fff6e7}
.readback{display:grid;grid-template-columns:repeat(auto-fit,minmax(210px,1fr));gap:12px;margin:16px 0}
.readback div{border-left:3px solid #95bfae;padding-left:10px}.readback small,.trace small{display:block}
.trace{min-width:850px}.trace td:nth-child(4){width:44%}.trace tbody tr:hover{background:var(--paper)}footer{margin-top:14px}
@media(max-width:740px){main{padding-top:16px}aside{width:100%}article{padding:0 10px 14px}.sticky{position:static}h2{font-size:16px}}
</style></head><body><main>"""


if __name__ == "__main__":
    sys.exit(main())
