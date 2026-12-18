"""Recompute collaboration results from browser state, events and API receipts."""
import argparse
import csv
import json
from collections import Counter
from hashlib import sha256
from itertools import combinations
from statistics import median, mean
from .services import OUT, ROOT, read
from .scenarios import evaluate, make
from .previous_score import estimate

MAIN = ("collab-gitea-final", "collab-vikunja-final")
ACCESSIBLE = "collab-vikunja-accessible"
PLANNER = ("collab-gitea-planner", "collab-vikunja-planner")
LATE = ("collab-late-script", "collab-late-gitea", "collab-late-vikunja", "collab-late-rule")
METHODS = ("script", "script_rule", "weak_prompt", "strong_prompt", "single_agent", "multi_agent",
           "multi_optimized", "multi_negotiated_v2", "multi_negotiated_v3", "multi_planner_v4")


def key(row):
    return tuple(row[k] for k in ("app", "family", "rep", "method"))


def score_audits(path, case, initial, events):
    audits = []
    for request in sorted((path / "model").glob("independent-*/request.json")):
        req = read(request)
        history = req["explicit_peer_material"]
        assert history == [{k: e[k] for k in ("role", "op", "item", "status", "value")}
                           for e in events[:len(history)]], request
        state = initial
        for event in events[:len(history)]:
            state = event.get("after", state)
        result = evaluate(case, initial, state, events[:len(history)])
        receipts = [read(p) for p in sorted(request.parent.glob("attempt-*.json"))]
        successes = [receipt for receipt in receipts if receipt["status"] == "OK"]
        if successes:
            response = successes[-1]["response"]
            words = response["notes"].lstrip().split(maxsplit=1)
            verdict = words[0].rstrip(":.,!").upper() if words else ""
            audits.append(dict(stage=request.parent.name, event_count=len(history),
                               truth=result["strict_success"], checks=result["checks"],
                               claimed=verdict if verdict in ("PASS", "FAIL", "UNKNOWN") else "UNPARSED",
                               recovery_proposed=bool(response["probes"])))
    return sorted(audits, key=lambda a: (a["event_count"], a["stage"] != "independent-audit", a["stage"]))


def audit_run(path, row):
    folder = path.parent
    result = {k: row[k] for k in ("app", "family", "rep", "method", "seconds", "model_steps", "error")}
    result["path"] = path.relative_to(ROOT).as_posix()
    requests = sorted((folder / "model").glob("*/request.json"))
    attempts = [read(p) for p in sorted((folder / "model").rglob("attempt-*.json"))]
    assert len(requests) == row["model_steps"] <= 8, path
    for request in requests:
        req = read(request)
        if row["method"].startswith("multi_"):
            role = req["role"]
            grants = req["private_goals_you_are_authorized_to_see"]
            assert set(grants) == ({role} if role in ("O", "A", "B") else set()), request
            assert set(req["visible_browser_observations"]) <= (
                {role} if role in ("O", "A", "B") else {"O"} if role == "reviewer" else set()), request
    for attempt in attempts:
        assert attempt["model_requested"] == "gpt-6.2-sol", path
        if attempt["status"] == "OK":
            assert attempt["response_model"] == "gpt-6.2-sol" and attempt["http_status"] == 200, path
    if row["method"] in ("script","script_rule"):
        assert not attempts and not requests, path
    else:
        assert attempts or row["error"], path
    result.update(usage=estimate(attempts), action_count=0, pass_count=0, check_count=0,
                  strict=False, event_errors=0, denied=0, premature_closure=False, audits=[])
    if row["error"]:
        result["detail"] = row.get("detail")
        return result
    assert row["contexts"] == 3 and row["context_creations"] >= 3 and row["chromium"], path
    files = sorted((folder / "evidence").glob("*.json"))
    assert len(files) == row["actions"] <= 24, path
    assert [p.stem for p in files] == [f"{i:02d}" for i in range(1, len(files)+1)], path
    events = [read(p) for p in files]
    assert dict(Counter(e["status"] for e in events)) == row["action_status"], path
    for i, e in enumerate(events, 1):
        if e["status"] == "OK" and e["op"] != "signal":
            assert (folder / "evidence" / f"{i:02d}-{e['role']}-{e['op']}.png").is_file(), path
        if e["status"] == "OK" and e["op"] not in ("read", "signal"):
            assert "after" in e, path
    seed = sha256(f"{row['app']}/{row['family']}/{row['rep']}/20261218".encode()).hexdigest()[:8]
    case = make(row["app"], row["family"], row["rep"], seed)
    initial = read(folder / "initial.json")
    assert initial == row["initial"], path
    outcome = evaluate(case, initial, row["final"], events)
    assert outcome == row["outcome"], path
    decision_seen = False
    premature = False
    for e in events:
        if e["status"] != "OK":
            continue
        if (e["role"], e["op"], e["item"], e["value"]) == (
                "B", "signal" if case["readonly"] else "comment", case["review_target"], case["decision_code"]):
            decision_seen = True
        if (e["role"], e["op"]) == ("O", "close") and e["item"] in (
                {case["target"], "secondary"} if case["family"] == "transfer" else {case["target"]}):
            premature |= not decision_seen or case["blocked"]
    result.update(action_count=len(events), pass_count=outcome["passed"], check_count=outcome["total"],
                  strict=outcome["strict_success"], checks=outcome["checks"],
                  event_errors=row["action_status"].get("ERROR", 0), denied=row["action_status"].get("DENIED", 0),
                  premature_closure=premature, chromium=row["chromium"], contexts=row["contexts"],
                  audits=score_audits(folder, case, initial, events))
    return result


def statistics(rows):
    audit_rows = [a for r in rows for a in r["audits"]]
    with_initial = [(r, a) for r in rows for a in r["audits"] if a["stage"] == "independent-audit"]
    judged = [a for a in audit_rows if a["claimed"] in ("PASS", "FAIL")]
    return dict(n=len(rows), strict=sum(r["strict"] for r in rows),
                errors=sum(bool(r["error"]) for r in rows), checks_passed=sum(r["pass_count"] for r in rows),
                checks_total=sum(r["check_count"] for r in rows),
                premature_trials=sum(r["premature_closure"] for r in rows),
                denied=sum(r["denied"] for r in rows), event_errors=sum(r["event_errors"] for r in rows),
                median_seconds=round(median(r["seconds"] for r in rows), 3),
                mean_actions=round(mean(r["action_count"] for r in rows), 3),
                mean_model_steps=round(mean(r["model_steps"] for r in rows), 3),
                requests=sum(r["usage"]["requests"] for r in rows),
                cost_usd=round(sum(r["usage"]["estimated_usd"] for r in rows), 6),
                reviewer=dict(initial_audits=len(with_initial), total_audits=len(audit_rows),
                              claims=dict(Counter(a["claimed"] for a in audit_rows)),
                              correct=sum((a["claimed"] == "PASS") == a["truth"] for a in judged),
                              conclusive=len(judged), false_pass=sum(a["claimed"] == "PASS" and not a["truth"] for a in judged),
                              before=sum(a["truth"] for _,a in with_initial),
                              after=sum(r["strict"] for r,_ in with_initial),
                              improved=sum(not a["truth"] and r["strict"] for r,a in with_initial),
                              regressed=sum(a["truth"] and not r["strict"] for r,a in with_initial)))


def cohort(names, partial=False):
    rows, expected = [], []
    for name in names:
        root = OUT / name
        design = read(root / "design.json")
        assert design["model"] == "gpt-6.2-sol" and design["max_actions"] == 24 and design["max_model_steps"] == 8
        actual = []
        for path in sorted(root.rglob("summary.json")):
            row = read(path)
            actual.append(row)
            rows.append(audit_run(path, row))
        expected.extend(design["jobs"])
        assert len(set(map(key, actual))) == len(actual)
        assert set(map(key, actual)) <= set(map(key, design["jobs"]))
        if not partial:
            final = read(root / "results.json")
            assert {key(r): r for r in final} == {key(r): r for r in actual}, name
            assert set(map(key, actual)) == set(map(key, design["jobs"])), name
    assert len(set(map(key, expected))) == len(expected), "duplicate planned comparison cell"
    assert len(set(map(key, rows))) == len(rows), "duplicate completed comparison cell"
    groups = lambda keys: {"/".join(str(x) for x in combo):statistics(
        [r for r in rows if tuple(r[k] for k in keys) == combo])
        for combo in sorted({tuple(r[k] for k in keys) for r in rows})}
    table = {m: statistics([r for r in rows if r["method"] == m])
             for m in METHODS if any(r["method"] == m for r in rows)}
    pairs = {}
    by_condition = {key(r):r for r in rows}
    def pair(m, baseline):
        matched = [(r, by_condition[(*key(r)[:3],baseline)])
                   for r in rows if r["method"] == m and (*key(r)[:3],baseline) in by_condition]
        return dict(n=len(matched), wins=sum(a["strict"] and not b["strict"] for a,b in matched),
                    losses=sum(b["strict"] and not a["strict"] for a,b in matched),
                    both_pass=sum(a["strict"] and b["strict"] for a,b in matched),
                    both_fail=sum(not a["strict"] and not b["strict"] for a,b in matched))
    if "single_agent" in table:
        pairs = {m:pair(m,"single_agent") for m in table if m != "single_agent"}
    all_pairs = {f"{a} vs {b}":pair(a,b) for b,a in combinations(table,2)}
    return dict(planned=len(expected), completed=len(rows), table=table,
                per_app=groups(("app","method")), per_family=groups(("app","family","method")),
                paired_vs_single=pairs, paired_comparisons=all_pairs, rows=rows)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--partial", action="store_true")
    opts = parser.parse_args()
    result = dict(main=cohort(MAIN, opts.partial), accessible=cohort((ACCESSIBLE,), opts.partial))
    planner_batches = tuple(n for n in PLANNER if (OUT / n / "design.json").exists()) if opts.partial else PLANNER
    if planner_batches:
        result["planner"] = cohort(planner_batches, opts.partial)
    late_batches = tuple(n for n in LATE if (OUT / n / "design.json").exists()) if opts.partial else LATE
    if late_batches:
        result["late_route"] = cohort(late_batches, opts.partial)
    if not opts.partial:
        result["status"] = "COLLABORATION_VERIFIED"
        (OUT / "collaboration-score.json").write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf8")
        with (OUT / "comparison.csv").open("w", encoding="utf-8-sig", newline="") as f:
            keys = ["cohort", "method", "n", "strict", "errors", "checks_passed", "checks_total",
                    "premature_trials", "denied", "event_errors", "median_seconds", "mean_actions",
                    "mean_model_steps", "requests", "cost_usd"]
            writer = csv.DictWriter(f, fieldnames=keys, extrasaction="ignore")
            writer.writeheader()
            for cohort_name in ("main", "accessible", "planner", "late_route"):
                for method, stats in result[cohort_name]["table"].items():
                    writer.writerow(dict(cohort=cohort_name, method=method, **stats))
    for name, group in result.items():
        if name != "status":
            print(name, group["completed"], "/", group["planned"])
            print({m: (s["strict"],s["n"],s["errors"]) for m,s in group["table"].items()})


if __name__ == "__main__":
    main()
