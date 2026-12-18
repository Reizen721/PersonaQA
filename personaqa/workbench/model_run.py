"""Run configured live decisions on W17 without changing the frozen CLI."""

from __future__ import annotations

import argparse
from html import escape
import json
from pathlib import Path
import sys

from ..capture import write_json
from ..explore import LIMITS, run
from ..fixtures.w17 import CASES
from ..providers import ProviderError
from .model_provider import ConnectedProvider, DEFAULT_OUTPUT_TOKENS, ModelConfig, output_limit

MAX_CALLS = 64


def bounded_calls(value):
    if type(value) is not int or not 1 <= value <= MAX_CALLS:
        raise ValueError("模型调用次数上限必须为 1–64。")
    return value


def cost_summary(price_known, limits, decisions):
    reported = {}
    for field in ("input_tokens", "output_tokens", "cached_tokens", "thought_tokens"):
        values = [d[field] for d in decisions if type(d.get(field)) is int]
        reported[field] = sum(values) if values else None
    live = sum(d.get("inference") == "LIVE" for d in decisions)
    unknown = sum(d.get("inference") != "NOT_RUN" and d.get("actual_micros") is None for d in decisions)
    return {"price_known": price_known,
            "basis": "PRICED_ADMISSION" if price_known else "REQUEST_AND_TOKEN_LIMITS_ONLY",
            "max_calls": limits["max_calls"],
            "max_micros": limits["max_micros"] if price_known else None,
            "actual_micros": sum(d.get("actual_micros") or 0 for d in decisions) if price_known else None,
            "unknown_cost_attempts": unknown, "live_responses": live,
            "reported_tokens": reported,
            "token_receipts": sum(d.get("input_tokens") is not None and d.get("output_tokens") is not None for d in decisions)}


def render_report(out, manifest):
    """Compact locally viewable report based on persisted evidence, with no raw response bodies."""
    def value(item):
        return escape(str(item if item is not None else "未知 / 无"))

    budget = manifest.get("model_budget", {})
    connection = manifest.get("model_connection", {})
    if budget:
        cost = (f'{budget["actual_micros"]} 微美元（已知用量）' if budget["price_known"]
                else "未知价格，按请求次数和输出 Token 上限控制")
        model_rows = [("模型提供方", connection.get("provider")), ("模型", connection.get("model")),
                      ("模型请求", manifest.get("model_calls")), ("真实响应", manifest.get("model_responses")),
                      ("费用", cost), ("费用未知的请求", budget["unknown_cost_attempts"]),
                      ("请求次数上限", budget["max_calls"]), ("每次输出 Token 上限", budget["max_output_tokens"])]
    else:
        model_rows = [("模型请求", manifest.get("model_calls")), ("真实响应", manifest.get("model_responses"))]
    rows = [("案例", manifest.get("case")), ("浏览器版本", manifest.get("browser_version")),
            ("控制器", manifest.get("controller")), ("结果", manifest.get("verdict")),
            ("执行状态", manifest.get("status")), ("原因", manifest.get("reason")),
            ("观察数", manifest.get("observations")), ("重放结果", manifest.get("replay")), *model_rows]
    table = "".join(f"<tr><th>{value(name)}</th><td>{value(item)}</td></tr>" for name, item in rows)
    files = [name for name in ("manifest.json", "events.jsonl", "actions.jsonl", "decisions.json", "budget.json", "findings.json", "session.json")
             if (out / name).is_file()]
    links = "".join(f'<li><a href="{name}">{name}</a></li>' for name in files)
    report = ("<!doctype html><html lang='zh-CN'><meta charset='utf-8'><title>PersonaQA 执行报告</title>"
              "<style>body{font:16px system-ui;max-width:900px;margin:4em auto;padding:0 1em;color:#182230;background:#f8fafc}"
              "table{border-collapse:collapse;width:100%;background:white}th,td{padding:.8em;text-align:left;border:1px solid #dbe3ea}"
              "th{width:35%;color:#475569}a{color:#1759a7}</style><h1>PersonaQA 执行报告</h1>"
              f"<table>{table}</table><h2>本地证据</h2><ul>{links}</ul></html>")
    (out / "report.html").write_text(report, encoding="utf-8")


def run_model(out, case, controller, config, *, max_calls=24, max_output_tokens=DEFAULT_OUTPUT_TOKENS,
              max_micros=None, allow_unknown_cost=False):
    out = Path(out)
    if case not in CASES or controller not in ("single", "multi"):
        raise ValueError("需要有效的案例和真实模型控制器。")
    max_calls = bounded_calls(max_calls)
    max_output_tokens = output_limit(max_output_tokens)
    if config.price_known:
        if type(max_micros) is not int or not 1 <= max_micros <= 100_000_000:
            raise ProviderError("COST_LIMIT_REQUIRED")
    elif max_micros not in (None, 0):
        raise ProviderError("UNPRICED_LIMIT_UNSUPPORTED")
    provider = ConnectedProvider(config, max_output_tokens=max_output_tokens, allow_unknown_cost=allow_unknown_cost)
    limits = dict(LIMITS, max_calls=max_calls, max_micros=max_micros if config.price_known else 0)
    manifest = run(out, case, controller, provider=provider, limits=limits)
    summary = cost_summary(config.price_known, limits, provider.log)
    summary["max_output_tokens"] = max_output_tokens
    manifest.update(model_connection=config.public(), model_budget=summary)
    write_json(out / "manifest.json", manifest)
    render_report(out, manifest)
    return manifest


def run_replay(out, case, source):
    from .model_replay import ConnectedFrozen
    frozen = ConnectedFrozen(source)
    if frozen.info["case"] != case or Path(out).resolve().is_relative_to(Path(source).resolve()):
        raise ValueError("重放源案例不符或目录无效。")
    manifest = run(Path(out), case, "replay", frozen=frozen)
    render_report(Path(out), manifest)
    return manifest


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case", required=True, choices=CASES)
    parser.add_argument("--controller", choices=("single", "multi"))
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--max-calls", type=int, default=24)
    parser.add_argument("--max-output-tokens", type=int, default=DEFAULT_OUTPUT_TOKENS)
    parser.add_argument("--max-micros", type=int)
    parser.add_argument("--allow-unknown-cost", action="store_true")
    parser.add_argument("--replay-from", type=Path)
    args = parser.parse_args(argv)
    try:
        if args.replay_from:
            result = run_replay(args.out, args.case, args.replay_from)
            print(json.dumps(result, ensure_ascii=False))
            return {"REPRODUCED": 0, "DRIFT": 1, "ERROR": 3}[result["replay"]]
        if args.controller is None:
            parser.error("--controller is required for a live run")
        config = ModelConfig.take_environment()
        result = run_model(args.out, args.case, args.controller, config,
                           max_calls=args.max_calls, max_output_tokens=args.max_output_tokens,
                           max_micros=args.max_micros, allow_unknown_cost=args.allow_unknown_cost)
        print(json.dumps(result, ensure_ascii=False))
        return 3 if result["status"] == "error" else {"PASS": 0, "FAIL": 1, "UNKNOWN": 2}[result["verdict"]]
    except ProviderError as exc:
        print(f"ERROR {exc.code}", file=sys.stderr)
        return 3
    except (OSError, ValueError, TypeError, RuntimeError, KeyError) as exc:
        print(f"ERROR {type(exc).__name__}", file=sys.stderr)
        return 3


if __name__ == "__main__":
    sys.exit(main())
