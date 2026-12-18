"""Independently verify audit replay evidence, model receipts and matched scores."""
from pathlib import Path
from hashlib import sha256
import json

from .services import OUT, read
from .scenarios import make
from .final_score import score_audits
from .review_replay import summarize, verdict
from .review_enriched import evidence
from .previous_score import estimate


def main():
    rows = []
    receipts = []
    by_app = {}
    for app in ("gitea","vikunja"):
        target = OUT/f"review-replay-{app}"
        design = read(target/"design.json")
        actual = read(target/"results.json")
        assert len(actual) == len(design["jobs"]) == 24
        keys = {(r["app"],r["family"],r["rep"],r["workflow"]) for r in actual}
        assert keys == {(j["app"],j["family"],j["rep"],j["method"]) for j in design["jobs"]}
        for row in actual:
            folder = target/row["app"]/row["family"]/str(row["rep"])/row["workflow"]
            assert row == read(folder/"summary.json")
            source = OUT/row["source"]
            original = read(source/"model/independent-audit/request.json")
            seed = sha256(f"{row['app']}/{row['family']}/{row['rep']}/20261218".encode()).hexdigest()[:8]
            case = make(row["app"],row["family"],row["rep"],seed)
            summary = read(source/"summary.json")
            events = [read(p) for p in sorted((source/"evidence").glob("*.json"))]
            audit = next(a for a in score_audits(source,case,summary["initial"],events) if a["stage"]=="independent-audit")
            assert row["truth"] == audit["truth"] and row["checks"] == audit["checks"]
            assert row["snapshot_events"] == audit["event_count"] and row["verdicts"]["original"] == audit["claimed"]
            responses = {}
            for method in ("checklist","challenge","panel"):
                path = folder/"model"/method
                if not path.exists():
                    assert row["error"], path
                    continue
                req = read(path/"request.json")
                assert req["public_task"] == original["public_task"]
                assert req["actual_public_action_receipts"] == original["explicit_peer_material"]
                assert req["live_owner_observations"] == original["visible_browser_observations"]
                assert req["shared_signals"] == original["shared_signals"]
                if method == "panel":
                    assert req["public_peer_reviews"] == [responses["checklist"],responses["challenge"]]
                attempts = [read(p) for p in sorted(path.glob("attempt-*.json"))]
                receipts.extend(attempts)
                for a in attempts:
                    assert a["model_requested"] == "gpt-6.2-sol"
                    if a["status"] == "OK":
                        assert a["response_model"] == "gpt-6.2-sol" and a["http_status"] == 200
                ok = [a for a in attempts if a["status"] == "OK"]
                if ok:
                    responses[method] = ok[-1]["response"]
                    assert row["verdicts"].get(method) == verdict(responses[method]) or row["error"]
                else:
                    assert row["error"]
        rows.extend(actual)
    enriched = read(OUT/"review-enriched/results.json")
    assert len(enriched) == len(rows) == 48
    index = {(r["app"],r["family"],r["rep"],r["workflow"]):r for r in rows}
    assert set(index) == {(r["app"],r["family"],r["rep"],r["method"]) for r in enriched}
    for item in enriched:
        k = (item["app"],item["family"],item["rep"],item["method"])
        row = index[k]
        path = OUT/"review-enriched"/k[0]/k[1]/str(k[2])/k[3]
        assert item == read(path/"summary.json")
        request = read(path/"model/enriched/request.json")
        assert request == evidence(OUT/row["source"])
        attempts = [read(p) for p in sorted((path/"model/enriched").glob("attempt-*.json"))]
        receipts.extend(attempts)
        for a in attempts:
            assert a["model_requested"] == "gpt-6.2-sol"
            if a["status"] == "OK":
                assert a["response_model"] == "gpt-6.2-sol" and a["http_status"] == 200
        ok = [a for a in attempts if a["status"] == "OK"]
        if ok:assert item["claimed"] == verdict(ok[-1]["response"])
        else:assert item["error"]
        row["verdicts"]["enriched"] = item["claimed"]
    by_app = {app:summarize([r for r in rows if r["app"]==app]) for app in ("gitea","vikunja")}
    result = {"status":"AUDIT_REPLAY_VERIFIED","shots":len(rows),"true_complete":sum(r["truth"] for r in rows),
              "table":summarize(rows),"by_app":by_app,"usage":estimate(receipts),"rows":rows}
    (OUT/"review-replay-score.json").write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding="utf8")
    print(result["status"],result["shots"],result["true_complete"],result["table"],result["usage"])


if __name__=="__main__":
    main()
