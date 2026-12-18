"""PersonaQA 盲测计分，Python 3.10+ 标准库。字段与口径详见 README.md。"""
from __future__ import annotations

import argparse
import csv
import json
import math
import random
import sys
from collections import defaultdict
from pathlib import Path
from statistics import fmean

METHODS = ("multi", "single", "script")
SCHEMA = {
    "cases.csv": "app,issue_id,case_id,version,truth,task_id,max_actions,max_seconds,max_usd,truth_ref",
    "trials.csv": "case_id,method,attempt,status,target_match,actions,seconds,usd,human_minutes,trace_ref",
    "ux.csv": "app,task_id,problem_id,multi,single,script,exposed,observed,review_ref",
}


def check(condition, message):
    if not condition:
        raise ValueError(message)


def rows(folder, name):
    with (folder / name).open(encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        check(reader.fieldnames == SCHEMA[name].split(","), f"{name} 表头不匹配")
        for line, source in enumerate(reader, 2):
            tag = f"{name}:{line}"
            check(None not in source and all(s and s.strip() for s in source.values()),
                  f"{tag} 列数有误或含空值")
            yield tag, {k: v.strip() for k, v in source.items()}


def number(row, field, where, integer=False):
    try:
        value = (int if integer else float)(row[field])
        check(value >= 0 and math.isfinite(value), "")
        return value
    except (ValueError, OverflowError):
        raise ValueError(f"{where} 非法非负数 {field}") from None


def qa_table(folder):
    """返回按独立缺陷配对的记录。固定每个缺陷的一对旧版/修复版，杜绝重复计数。"""
    cases, twins, trials = {}, defaultdict(dict), defaultdict(dict)
    for loc, row in rows(folder, "cases.csv"):
        cid, truth = row["case_id"], row["truth"]
        pair = twins[(row["app"], row["issue_id"])]
        check(cid not in cases and truth in ("bug", "clean") and truth not in pair,
              f"{loc} case_id/版本重复或 truth 不合法")
        cap = tuple(number(row, k, loc, k == "max_actions")
                    for k in ("max_actions", "max_seconds", "max_usd"))
        check(cap[0] > 0 and cap[1] > 0, f"{loc} 步数和秒数预算必须为正")
        cases[cid] = (truth, cap, row["task_id"], row["version"])
        pair[truth] = cid

    for loc, row in rows(folder, "trials.csv"):
        cid, method, status = row["case_id"], row["method"], row["status"]
        check(cid in cases and method in METHODS, f"{loc} 未知 case_id 或 method")
        truth, cap, _, _ = cases[cid]
        attempt = number(row, "attempt", loc, True)
        group = trials[cid, method]
        check(attempt in (1, 2, 3) and attempt not in group, f"{loc} 重复或非法的 attempt")
        check(status in ("pass", "alert", "unknown", "error"), f"{loc} 非法 status")
        check(row["target_match"] in ("0", "1"), f"{loc} 非法 target_match")
        hit = row["target_match"] == "1"
        check(not hit or (truth == "bug" and status == "alert"),
              f"{loc} 仅缺陷版的 alert 可匹配目标")
        actual = tuple(number(row, k, loc, k == "actions")
                       for k in ("actions", "seconds", "usd"))
        check(all(x <= limit + 1e-8 for x, limit in zip(actual, cap)),
              f"{loc} 数据超过预注册预算，保留日志并重新执行整组")
        group[attempt] = dict(status=status, hit=hit, seconds=actual[1], usd=actual[2],
                              human=number(row, "human_minutes", loc))

    units = []
    for (app, issue), pair in twins.items():
        check(set(pair) == {"bug", "clean"}, f"{app}/{issue} 缺一侧版本")
        bug_id, clean_id = pair["bug"], pair["clean"]
        old, fixed = cases[bug_id], cases[clean_id]
        check(old[1:3] == fixed[1:3] and old[3] != fixed[3],
              f"{app}/{issue} 版本相同或预算/任务不同")
        unit = {"app": app, "key": (app, issue)}
        for method in METHODS:
            bad, good = trials[bug_id, method], trials[clean_id, method]
            check(len(bad) == len(good) == 3, f"{app}/{issue}/{method} 需两侧各3条记录")
            both = [*bad.values(), *good.values()]
            stable = bad[1]["hit"] and sum(t["hit"] for t in bad.values()) >= 2
            clean = all(t["status"] == "pass" for t in good.values())
            unit[method] = {
                "first_hit": bad[1]["hit"],
                "stable_hit": stable,
                "clean_all": clean,
                "pair_success": stable and clean,
                "healthy_any_alert": any(t["status"] == "alert" for t in good.values()),
                "off_target_any": any(t["status"] == "alert" and not t["hit"] for t in bad.values()),
                "unknown_any": any(t["status"] == "unknown" for t in both),
                "error_any": any(t["status"] == "error" for t in both),
                "human_minutes": sum(t["human"] for t in both),
                "usd": sum(t["usd"] for t in both),
                "run_seconds": sum(t["seconds"] for t in both),
            }
        units.append(unit)
    return units


def ux_table(folder, min_exposed, min_observed):
    units, seen = [], set()
    for loc, row in rows(folder, "ux.csv"):
        key = (row["app"], row["task_id"], row["problem_id"])
        check(key not in seen, f"{loc} 同一业务问题重复")
        seen.add(key)
        exposed, observed = (number(row, k, loc, True) for k in ("exposed", "observed"))
        check(observed <= exposed, f"{loc} observed 大于 exposed")
        check(all(row[m] in ("0", "1") for m in METHODS), f"{loc} 方法列必须为0或1")
        units.append(dict(app=key[0], key=key, qualified=exposed >= min_exposed,
                          confirmed=exposed >= min_exposed and observed >= min_observed,
                          **{m: int(row[m]) for m in METHODS}))
    return units


def qa_metric(units, method):
    return {k: fmean(u[method][k] for u in units) for k in units[0][method]}


def ux_metric(units, method):
    guesses = sum(u[method] for u in units)
    eligible = sum(u[method] * u["qualified"] for u in units)
    confirmed = sum(u["confirmed"] for u in units)
    hits = sum(u["confirmed"] * u[method] for u in units)
    return dict(precision_qualified=hits / eligible if eligible else None,
                confirmed_share_all=hits / guesses if guesses else None,
                recall_observed=hits / confirmed if confirmed else None,
                eligible_share=eligible / guesses if guesses else None)


def percentile(sorted_x, p):
    idx = (len(sorted_x) - 1) * p
    lo = int(idx)
    return sorted_x[lo] + (idx - lo) * (sorted_x[math.ceil(idx)] - sorted_x[lo])


def compare(units, metric, draws, seed):
    # 同一抽样下评估全部方法。保留一个应用内的所有缺陷及相同问题的所有方法。
    if not units:
        return {"status": "NO_DATA"}
    units = sorted(units, key=lambda u: u["key"])
    n_apps = len({u["app"] for u in units})
    cluster = "app" if n_apps > 1 else ("issue" if metric is qa_metric else "task")
    grouped = defaultdict(list)
    for u in units:
        grouped[u["app"] if n_apps > 1 else u["key"][:2]].append(u)
    groups = list(grouped.values())
    scores = {m: metric(units, m) for m in METHODS}
    result = dict(n_units=len(units), n_apps=n_apps, cluster=cluster, n_clusters=len(groups),
                  scores=scores, differences={})
    if metric is ux_metric:
        result["human_confirmed"] = sum(u["confirmed"] for u in units)
        result["eligible_issues"] = sum(u["qualified"] for u in units)
        result["support"] = {m: dict(n_predictions=sum(u[m] for u in units),
                                    n_eligible=sum(u[m] * u["qualified"] for u in units),
                                    n_hits=sum(u[m] * u["confirmed"] for u in units)) for m in METHODS}

    def diff(vals, base, key):
        a, b = vals["multi"][key], vals[base][key]
        return None if a is None or b is None else a - b

    rng = random.Random(seed)
    samples = defaultdict(list)
    if len(groups) >= 2:
        for _ in range(draws):
            resample = [u for group in rng.choices(groups, k=len(groups)) for u in group]
            vals = {m: metric(resample, m) for m in METHODS}
            for base in METHODS[1:]:
                for key in scores["multi"]:
                    value = diff(vals, base, key)
                    if value is not None:
                        samples[base, key].append(value)
    for base in METHODS[1:]:
        entry = result["differences"]["multi_minus_" + base] = {}
        for key in scores["multi"]:
            x = sorted(samples[base, key])
            ci = None
            if len(x) >= draws * .95 and x[0] != x[-1]:
                ci = [percentile(x, .025), percentile(x, .975)]
            entry[key] = dict(delta=diff(scores, base, key), ci95=ci, valid_draws=len(x))
    result["note"] = ("仅按单应用内单元重采样，不能外推至其他应用。" if n_apps == 1 else "")
    if len(groups) < 10:
        result["note"] += "聚类少于10，区间仅供探索，不能支持稳定优势。"
    result["note"] += "区间不计真人分组误差。null 表示无分母、簇不足、有效重采样不足或区间退化。"
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path, nargs="?", default=Path(__file__).parent)
    parser.add_argument("--draws", type=int, default=2000)
    parser.add_argument("--seed", type=int, default=20261218)
    parser.add_argument("--min-exposed", type=int, default=6)
    parser.add_argument("--min-observed", type=int, default=2)
    args = parser.parse_args()
    if not (args.draws >= 100 and 1 <= args.min_observed <= args.min_exposed):
        parser.error("draws 至少100，1 ≤ min-observed ≤ min-exposed")
    try:
        qa = qa_table(args.folder)
        ux = ux_table(args.folder, args.min_exposed, args.min_observed)
        output = dict(settings={k: v for k, v in vars(args).items() if k != "folder"},
                      qa=compare(qa, qa_metric, args.draws, args.seed),
                      ux=compare(ux, ux_metric, args.draws, args.seed))
        print(json.dumps(output, ensure_ascii=False, indent=2, allow_nan=False))
    except (OSError, ValueError, csv.Error) as exc:
        print(f"输入校验失败，{exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
