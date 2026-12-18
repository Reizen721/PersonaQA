"""Total all recorded Sol API attempts, including exploratory and recovery runs."""
import json
from .services import OUT, ROOT, read
from .previous_score import estimate


def main():
    old = ROOT / "artifacts/project-benchmark"
    groups = {}
    orphaned = []
    for path in [p for p in OUT.iterdir() if p.is_dir() and p.name.startswith(("collab-","review-replay-","review-enriched"))] + [OUT/"contractguard-sol"]:
        groups[path.relative_to(ROOT).as_posix()] = [read(p) for p in path.rglob("attempt-*.json")]
        orphaned.extend(p.relative_to(ROOT).as_posix() for p in path.rglob("request.json")
                        if not list(p.parent.glob("attempt-*.json")))
    for name in ("sol-experiment","sol-prompt-review","sol-open-flow-final","sol-open-flow-extended"):
        path = old / name
        groups[path.relative_to(ROOT).as_posix()] = [read(p) for p in path.rglob("attempt-*.json")]
        orphaned.extend(p.relative_to(ROOT).as_posix() for p in path.rglob("request.json")
                        if not list(p.parent.glob("attempt-*.json")))
    native = []
    for path in (OUT/"contractguard-native-sol").glob("CB-*.json"):
        for call in read(path)["logs"]:
            u = call.get("usage")
            usage = {"input_tokens":u["prompt_tokens"],"output_tokens":u["completion_tokens"],
                     "input_tokens_details":u.get("prompt_tokens_details",{})} if u else None
            native.append({"status":"OK" if call["http_status"] == 200 else str(call.get("error_code")),
                           "model_requested":call["model"],"response_model":call.get("response_model"),"usage":usage})
    groups["artifacts/sol-study/contractguard-native-sol"] = native
    for receipts in groups.values():
        for attempt in receipts:
            assert attempt["model_requested"] == "gpt-6.2-sol"
            if attempt["status"] == "OK":
                assert attempt["response_model"] == "gpt-6.2-sol"
    total = estimate([a for receipts in groups.values() for a in receipts])
    report = dict(status="RECORDED_USAGE_ESTIMATED",total=total,
                  rate_usd_per_million={"input":2,"cache_hit":0.1,"cache_write_30m":2.5,
                                        "cache_write_12h":5,"output":10},
                  by_batch={k:estimate(v) for k,v in groups.items()},
                  request_plans_without_attempt_receipt=sorted(orphaned),
                  limitations="Provider invoice may differ. Transport errors without token receipts have unknown cost. Interrupted request plans may have been sent before a receipt was recorded.")
    (OUT/"usage.json").write_text(json.dumps(report,indent=2,ensure_ascii=False),encoding="utf8")
    print(total)


if __name__ == "__main__":
    main()
