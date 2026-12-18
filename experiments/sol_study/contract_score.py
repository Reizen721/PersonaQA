"""Recompute ContractGuard's matched subset from the product's four gate receipts."""
import json
from .services import OUT, read
from .previous_score import estimate


def verified(oracle):
    baseline, candidate = oracle["baselineRun"], oracle["candidateRun"]
    return bool(oracle["typecheck"]["clean"] and baseline["passed"] and candidate["passed"]
                and baseline.get("testIdentityHash") and baseline["testIdentityHash"] == candidate.get("testIdentityHash")
                and not oracle["requestViolations"] and all(w["passed"] for w in oracle["adversarialResults"])
                and not oracle["counterexamples"])


def main():
    root = OUT / "contractguard-sol"
    design = read(root / "design.json")
    rows = read(root / "results.json")
    native = read(OUT / "contractguard-native/results.json")
    by_id = {c["id"]:c for c in native["cases"]}
    assert len(by_id) == 24 and len(rows) == 70
    assert {(r["case"],r["method"]) for r in rows} == {
        (c,m) for c in design["cases"] for m in design["methods"]}
    for r in rows:
        path = root / r["case"] / r["method"]
        assert r == read(path / "summary.json") and not r["error"]
        rounds = [read(p)["oracle"] for p in sorted(path.glob("round-*.json"))]
        assert len(rounds) == r["rounds"]
        assert all(verified(o) == o["verified"] for o in rounds), path
        assert verified(rounds[-1]) == r["verified"], path
        r["first_verified"] = verified(rounds[0])
        r["control"] = by_id[r["case"]]["isUnreachableControl"]
        r["round_receipts"] = [o["verified"] for o in rounds]
    table = {}
    for method in design["methods"]:
        group = [r for r in rows if r["method"] == method]
        real = [r for r in group if not r["control"]]
        controls = [r for r in group if r["control"]]
        table[method] = dict(first=sum(r["first_verified"] for r in real),
                             final=sum(r["verified"] for r in real), regression_n=len(real),
                             control_pass=sum(r["verified"] for r in controls), control_n=len(controls))
    real = [by_id[c] for c in design["cases"] if not by_id[c]["isUnreachableControl"]]
    control = [by_id[c] for c in design["cases"] if by_id[c]["isUnreachableControl"]]
    table["native_cegar"] = dict(first=sum(c["cegarFull"]["verifiedAt1"] for c in real),
        final=sum(c["cegarFull"]["verifiedAtK"] for c in real), regression_n=len(real),
        control_pass=sum(c["cegarFull"]["trulyVerified"] for c in control), control_n=len(control),
        unsafe=sum(c["cegarFull"]["unsafePass"] for c in real))
    table["native_without_witnesses"] = dict(first=sum(c["ablationNoAdv"]["trulyVerified"] for c in real),
        final=sum(c["ablationNoAdv"]["trulyVerified"] for c in real), regression_n=len(real),
        control_pass=sum(c["ablationNoAdv"]["trulyVerified"] for c in control), control_n=len(control),
        unsafe=sum(c["ablationNoAdv"]["unsafePass"] for c in real))
    receipts = [read(p) for p in root.rglob("attempt-*.json")]
    assert all(a["model_requested"] == "gpt-6.2-sol" for a in receipts)
    assert all(a["response_model"] == "gpt-6.2-sol" for a in receipts if a["status"] == "OK")
    result = dict(status="CONTRACTGUARD_VERIFIED", rows=rows, table=table, rounds=sum(r["rounds"] for r in rows),
                  usage=estimate(receipts), native_full=native["summary"],
                  product_online=read(OUT / "contractguard-native-sol/summary.json"))
    (OUT / "contractguard-score.json").write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding="utf8")
    print(result["status"], result["table"], result["usage"])


if __name__ == "__main__":
    main()
