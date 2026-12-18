"""Static, script-free W17 evidence index and standalone defect tickets."""

import re
from collections import Counter, defaultdict
from html import escape
from pathlib import Path

from .safe import STATES, VISIBLE, clean, first, replay_summary, screenshot, validate_view


_ENGINES = {"mock": "离线模拟", "http": "HTTP 客户端", "browser": "Playwright Chromium"}
_ROLES = {"A": "阿禾", "B": "小川", "O": "组织者"}
_RETEST = ("每次从新站点开始。取消后不得再次取消，领取前名额空置，预留只能为空或小川。"
           "第 2 拍须为小川预留且 W17 可领取。领取后组织者只看到小川一人、无预留，"
           "阿禾回读仍已取消，小川回读 W17 仍已报名，不能重复领取。保留已禁用的按钮符合约定。")


def _text(value):
    return escape(clean(value))


def _md(value):
    return re.sub(r"([\\|\[\]*\x60])", r"\\\1", _text(value))


def _no_image(run, event):
    return "截图缺失或校验失败" if run["engine"] == "browser" or event.get("screenshot") else "无截图"


def _view(event):
    parts = [f"{k}={v}" for k, v in event["fields"].items() if k in VISIBLE]
    if "controls" in event:
        for button in event["controls"]:
            state = "可用" if button["is_enabled"] else "禁用"
            parts.append(f"{button['label']}（{state}）")
    else:
        disabled = Counter(event["buttons"]) - Counter(event["enabled"])
        parts.extend(f"{label}（可用）" for label in event["enabled"])
        parts.extend(f"{label}（禁用）" for label in disabled.elements())
    return " · ".join(parts) or event.get("heading") or "无可见业务字段"


def _location(item):
    clock = "取消前" if item["tick"] == -1 else f"第 {item['tick']} 拍"
    return f"{item['role']} {_ROLES[item['role']]} · {clock} · {item['step']}"


def _browser(run):
    if run["engine"] != "browser":
        return "未使用浏览器"
    return f"Chromium {run['browser_version']}" if run["browser_version"] else "未取得浏览器版本"


def _anchor(run, item):
    return f"event-{run['case']}-{run['attempt']}-{item['step']}"


def _tickets(out, group, build, version):
    failures = defaultdict(list)
    for run in group:
        if run["verdict"] == "FAIL":
            f = first(run)
            key = tuple(f[k] for k in ("rule_id", "step", "role", "tick", "expected", "observed"))
            failures[key].append(run)
    links = {}
    for index, matches in enumerate(failures.values(), 1):
        run = matches[0]
        case, finding = run["case"], first(run)
        suffix = "" if index == 1 else f"-{index}"
        target = f"tickets/{case}{suffix}.md"
        for row in matches:
            links[row["run_id"]] = target
        cases = "、".join(_md(r["attempt"]) for r in matches)
        command = f"python -B -m personaqa run --scenario w17 --case {case} --engine browser --out artifacts/repro-{case}"
        replay = "从干净目录复现" if run["engine"] == "browser" else "另行验证浏览器行为（本次未运行）"
        lines = [
            f"# W17 / {case} / {_md(finding['step'])} · {_md(finding['observed'])}", "",
            f"本地虚构站点 · {_md(build)} · {_md(_browser(run))}", "",
            f"**{len(matches)}/{len(group)} 次**运行在同一步首次出现相同偏差（第 {cases} 轮）。"
            f"以下证据取第 {_md(run['attempt'])} 轮。", "",
            f"- 首次分歧在 {_md(_location(finding))}，规则 {_md(finding['rule_id'])}。",
            f"- 预期为「{_md(finding['expected'])}」。",
            f"- 实际为「{_md(finding['observed'])}」。",
            f"- 运行 ID 为 {_md(run['run_id'])}，证据事件为 {_md(finding['event_id'])}。", "",
            f"## {replay}", "",
            f"安装 PersonaQA {_md(version)} 和对应的 Playwright 浏览器内核，或在同版源码根目录运行。"
            "使用空目录或新路径保存输出。场景只访问本机回环站点。", "",
            "~~~sh", "python -B -m personaqa doctor --json", command, "~~~", "",
            "1. 三个独立会话访问仅有一席的 W17。阿禾已报名，小川候补，组织者核实名单。",
            "2. 阿禾取消。依次在第 0、1、2 拍检查组织者名单和小川的服务记录。",
            "3. 第 2 拍仅在 W17 待确认且按钮可用时由小川领取一次。检查回执和名单，回读阿禾、小川页面。",
            "4. 对照新目录的 report.html 核实首次分歧。退出码 1 表示发现业务违规，仍需核对事件和实际字段。", "",
            "## 复测标准", "",
            f"修复后，{_md(finding['step'])} 应满足「{_md(finding['expected'])}」。{_RETEST}"
            "三次独立运行均须证据完整并通过。此处只判断可见行为，未定位内部根因。", "",
            "## 观察时间线", "", "|步骤|HTTP|页面状态与控件|证据|", "|---|---|---|---|",
        ]
        for event in run["events"]:
            shot = screenshot(out, event)
            evidence = f"[截图](../{shot})" if shot else _no_image(run, event)
            lines.append(f"|{_md(_location(event))}|{_md(event['status'])}|{_md(_view(event))}|{evidence}|")
        (out / "tickets").mkdir(exist_ok=True)
        if (out / target).resolve() != out.resolve() / target:
            raise ValueError("linked ticket target")
        (out / target).write_text("\n".join(lines) + "\n", encoding="utf-8")
    return links


def _attempt(out, run, ticket):
    divergence = first(run)
    state = run["verdict"]
    execution = "证据不完整" if run["incomplete"] else "执行完成"
    if run["execution_status"] == "ERROR":
        err = run.get("error", {})
        execution = f'执行异常 ERROR · {_text(err.get("stage", "—"))} / {_text(err.get("type", "—"))}'
    html = [f'<article class="{state}"><b class="{state}">第 {run["attempt"]} 轮 · {state}</b>　{_text(run["reason"])}',
            f'<small>{execution} · {_text(run["run_id"])} · {_text(_browser(run))}</small>']
    if ticket:
        html.append(f'<a href="{ticket}">查看复现工单 ↗</a>')
    for f in run["findings"]:
        label = "证据缺口" if f["status"] == "UNKNOWN" else "业务违规"
        if f is divergence:
            label = "首处缺证" if state == "UNKNOWN" else "首次分歧"
        jump = ""
        if any(event["step"] == f["step"] for event in run["events"]):
            jump = f'　<a href="#{_anchor(run, f)}">定位时间线 ↓</a>'
        html.append(f'<p class="issue"><strong>{label}　{_text(_location(f))}</strong> · {_text(f["rule_id"])}'
                    f'{jump}<br>预期　{_text(f["expected"])}<br>实际　{_text(f["observed"])}</p>')
    if run["events"]:
        html.append('<div class="fold"><b>折叠角色</b>　')
        for role, name in _ROLES.items():
            html.append(f'<label><input type="checkbox" class="fold-{role}">{role} {name}</label>')
        html.append("</div>")
        html.append('<div class="scroll"><table><thead><tr><th>拍次与步骤</th><th>请求</th>'
                    '<th>页面状态与控件</th><th>耗时累计</th><th>证据</th></tr></thead><tbody>')
        for event in run["events"]:
            shot = screenshot(out, event)
            evidence = f'<a href="{shot}">截图 ↗</a>' if shot else _no_image(run, event)
            mark = ' class="focus"' if divergence and divergence["step"] == event["step"] else ""
            html.append(f'<tr id="{_anchor(run, event)}" data-role="{event["role"]}"{mark}><td>{_text(_location(event))}</td>'
                        f'<td>{_text(event["method"])} {_text(event["status"])}</td><td>{_text(_view(event))}</td>'
                        f'<td>{_text(event.get("monotonic_ms", "—"))} ms</td><td>{evidence}</td></tr>')
        html.append("</tbody></table></div>")
    return "".join(html) + "</article>"


def _filter(name, label, choices):
    inputs = [f'<label><input type="radio" name="{name}" checked>全部</label>']
    for key, text in choices.items():
        inputs.append(f'<label><input type="radio" name="{name}" id="{key}">{key} {text}</label>')
    return f"<div><b>{label}</b>　{''.join(inputs)}</div>"


def render(out: Path, runs: list[dict], manifest: dict) -> None:
    """Render one validated batch, reading only its own screenshot references."""
    validate_view(runs, manifest)
    if (out / "report.html").is_symlink():
        raise ValueError("linked HTML target")
    groups = defaultdict(list)
    for row in runs:
        groups[row["case"]].append(row)
    engine = _ENGINES[runs[0]["engine"]]
    build = f"PersonaQA {manifest['personaqa']} · 站点 {manifest['app_build']}"
    if runs[0]["engine"] == "browser":
        build += f" · Playwright {manifest['playwright'] or '未记录'}"
    else:
        build += f" · {engine}"
    counts = Counter(r["verdict"] for r in runs)
    errors = sum(r["execution_status"] == "ERROR" for r in runs)
    metrics = "".join(f'<div><b class="{key}">{counts[key]}</b>{key} · {label}</div>' for key, label in STATES.items())
    diff = manifest.get("n_differences")
    comparison = "未对照" if diff is None else f"{diff} 项差异"
    replay = ""
    if summary := replay_summary(manifest):
        replay = (f'<p class="issue"><strong>重放结论　{summary["status"]}</strong>'
                  f'　源运行 {_text(summary["source_run_id"])} · 缺证 {summary["missing_evidence_count"]} 项</p>')
        reduced = manifest["replay"].get("minimal")
        if reduced:
            note = (f'另行实跑验证了 {len(reduced["steps"])} 个观察步骤'
                    if reduced["verified"] else '缩减验证未通过，保留完整重放')
            replay += f"<p>{note}</p>"
    downloads = {"diff.json": f"与冻结 HTTP 轨迹对照 · {_text(comparison)}", "runs.jsonl": "运行记录",
                 "manifest.json": "批次清单", "report.json": "JSON 报告", "junit.xml": "JUnit",
                 "replay.json": "重放记录", "minimal.json": "缩减验证"}
    links = "　".join(f'<a href="{name}">{title}</a>' for name, title in downloads.items() if (out / name).is_file())
    html = [_HEAD, f"""<header><small>PersonaQA　/　W17　/　{engine}</small><h1>报名取消与候补领取</h1>
        <p>本地虚构站点 · {len(groups)} 个变体 · {len(runs)} 次运行 · {_text(manifest['started_utc'])}</p>
        <small>{_text(build)}</small></header><section>{metrics}</section>
        <p>FAIL 表示观测到业务违规，已知故障也计入。执行器报错 {errors} 次，已确认的违规在中断后保留。
        503 造成观测缺失时单列 UNKNOWN。已禁用的回执按钮允许保留。</p>
        {replay}<p>{links}</p>
        <h2>逐案核查</h2><nav>{_filter("state", "结论", STATES)}{_filter("role", "时间线", _ROLES)}</nav>"""]
    for case, group in groups.items():
        links = _tickets(out, group, build, manifest["personaqa"])
        states = Counter(row["verdict"] for row in group)
        badges = " ".join(f'<b class="{k}">{k} × {n}</b>' for k, n in states.items())
        lead = next((r for r in group if r["verdict"] == "FAIL"), group[0])
        divergence = first(lead)
        detail = f'{_location(divergence)} · {divergence["observed"]}' if divergence else lead["reason"]
        html.append(f'<details id="{case}" class="{" ".join(states)}"{" open" if len(groups)==1 else ""}>'
                    f'<summary><strong>{case}</strong><span>{_text(detail)}</span><span>{badges}</span></summary>')
        for row in group:
            html.append(_attempt(out, row, links.get(row["run_id"])))
        html.append("</details>")
    html.append(f"<footer>复测标准　{_RETEST}</footer></main></body></html>")
    (out / "report.html").write_text("\n".join(html), encoding="utf-8")


_HEAD = """<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'">
<title>W17 候补领取 · PersonaQA</title><style>
*{box-sizing:border-box}body{margin:0;background:#f4f7f9;color:#1b3045;font:15px/1.65 system-ui,"Microsoft YaHei",sans-serif}
main{max-width:1180px;margin:auto;padding:4vw 3vw;overflow-wrap:anywhere}header{padding:28px;background:#142f49;color:#fff;border-radius:12px}
h1{margin:8px 0;font-size:clamp(25px,4vw,38px)}small{display:block;color:#556777;letter-spacing:.03em}header small{color:#b4d8e6}
section{display:grid;grid-template-columns:repeat(auto-fit,minmax(155px,1fr));gap:10px;margin:14px 0}
section div,details,nav{background:white;border:1px solid #dce4e9;border-radius:9px}section div,nav,article,footer{padding:14px 20px}
section b{display:block;font:700 32px/1.3 system-ui}b.FAIL{color:#a63125}b.PASS{color:#006a56}b.UNKNOWN{color:#895204}b.ERROR{color:#75318f}
a{color:#005d95;text-underline-offset:3px}nav,details{margin:8px 0}label{display:inline-block;margin-right:16px;cursor:pointer}
summary{display:grid;grid-template-columns:20px 1fr 2fr auto;gap:10px;padding:15px;cursor:pointer;align-items:center}
summary:hover{background:#e8f4f8}summary:before{content:'+'}details[open]>summary:before{content:'−'}article{border-top:1px solid #dae2e9}
.issue,.focus{background:#fff4df}.issue{padding:12px;border-left:3px solid #cb7516}.scroll{overflow:auto}table{border-collapse:collapse;width:100%;min-width:760px;font-size:14px}
.fold{padding:10px 0}tr:target{outline:2px solid #895204;outline-offset:-2px;scroll-margin-top:25vh}
th,td{padding:8px;text-align:left;border-bottom:1px solid #e4ebf0}th{background:#ebf0f4}footer{color:#536372}
body:has(#FAIL:checked) :is(details,article):not(.FAIL),body:has(#PASS:checked) :is(details,article):not(.PASS),
body:has(#UNKNOWN:checked) :is(details,article):not(.UNKNOWN),body:has(#ERROR:checked) :is(details,article):not(.ERROR),
article:has(.fold-A:checked) tr[data-role=A],article:has(.fold-B:checked) tr[data-role=B],
article:has(.fold-O:checked) tr[data-role=O],
body:has(#A:checked) tbody tr:not([data-role=A]),body:has(#B:checked) tbody tr:not([data-role=B]),
body:has(#O:checked) tbody tr:not([data-role=O]){display:none}
@media(max-width:700px){summary{grid-template-columns:16px 1fr}summary span{grid-column:2}}
</style></head><body><main>"""
