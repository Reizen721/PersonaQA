"""Recompute Sol's replication on the unchanged two original project snapshots."""
from collections import Counter
from statistics import median
from experiments.project_bench import browser as b
from experiments.project_bench.summarize import calibration
from experiments.project_bench.prepare import OUT as PAST
from .services import OUT,dump,read

def estimate(entries):
    usage=[e["usage"] for e in entries if isinstance(e.get("usage"),dict)]
    it=sum(x["input_tokens"] for x in usage);ot=sum(x["output_tokens"] for x in usage)
    cached=sum(x.get("input_tokens_details",{}).get("cached_tokens",0) for x in usage)
    writes=sum(x.get("input_tokens_details",{}).get("cache_write_tokens",0) for x in usage)
    long=sum(x.get("input_tokens_details",{}).get("cache_write_tokens_details",{}).get("ttl_12h_tokens",0) for x in usage)
    return {"requests":len(entries),"status":dict(Counter(e["status"] for e in entries)),
            "models":sorted({e["response_model"] for e in entries if e.get("response_model")}),
            "usage_unknown":len(entries)-len(usage),"input_tokens":it,"output_tokens":ot,
            "cache_read":cached,"cache_write":writes,
            "estimated_usd":round(((it-cached-writes)*2+cached*.1+(writes-long)*2.5+long*5+ot*10)/1e6,6)}

def score():
    prior=read(PAST/"summary.json")
    runs=read(PAST/"sol-experiment/results.json")
    assert len(runs)==40
    assert len({(r["project"],r["version"],r["method"],r["rep"]) for r in runs})==40
    seeds=set(b.MUTATION_TO_PROBE.values())
    for r in runs:
        assert len(r["selected"])==len(r["observed"])<=8
        for probe,status in r["observed"].items():
            p=PAST/"sol-experiment"/r["project"]/r["version"]/r["method"]/str(r["rep"])/"evidence"/probe/"result.json"
            record=read(p)
            assert record["verdict"]==status and record["engine"]=="chromium"
            if status!="ERROR":
                assert status==("PASS" if b.oracle(r["project"],probe,record["observation"]) else "FAIL")
                assert status==calibration(r["project"],r["version"],probe)["verdict"]
    table=[]
    for m in ("script","weak_prompt","strong_prompt","single_agent","multi_agent"):
        rows=[r for r in runs if r["method"]==m]
        hits=Counter();claims=0;native=0;reported=0
        for r in rows:
            if r["version"]=="variant":
                hits.update(p for p,v in r["observed"].items() if p in seeds and v=="FAIL")
                reported+=sum(f["probe"] in seeds and r["observed"].get(f["probe"])=="FAIL" for f in r["findings"] or [])
            elif r["project"]=="ZenAnalysis" and r["observed"].get("report_markup")=="FAIL":native+=1
            claims+=len(r["findings"] or [])
        before=next(x for x in prior["comparison"] if x["method"]==m)
        table.append(dict(method=m,astra_hits=before["seeded_hits"],sol_hits=sum(hits.values()),opportunities=16,
                          sol_reported=reported if m.endswith("_agent") else None,astra_reported=before["seed_reported"],
                          native_markup=native,probe_runs=sum(len(r["observed"]) for r in rows),
                          errors=sum(s=="ERROR" for r in rows for s in r["observed"].values()),
                          per_probe_hits=dict(hits),sol_median_seconds=median(r["wall_seconds"] for r in rows)))
    reviews=[]
    for p in sorted((PAST/"sol-prompt-review").rglob("summary.json")):
        r=read(p)
        expected={x for x in r["selected"] if calibration(r["project"],r["version"],x)["verdict"]=="FAIL"}
        for f in r["findings"]:
            label=f["probe"];matched=label
            if label not in r["selected"]:
                s=label.lower()
                if "min–max" in s or "min-max" in s:matched="clean_minmax"
                elif "median" in s:matched="clean_median"
                elif "duplicate column" in s or "same header" in s or "x,x" in s:matched="invalid_csv"
                elif "quoted comma" in s or "north, west" in s:matched="csv_quoted"
                elif "search locally" in s:matched="search_zen"
                elif "project-zenanalysi/" in s:matched="home_post"
                elif "nonexistent page" in s:matched="page404"
            unresolved=label in ("Archive and project category navigation","ContractGuard search result","clean_mean")
            reviews.append(dict(project=r["project"],version=r["version"],method=r["method"],rep=r["rep"],original=f,
                                mapped=matched,classification="CONFIRMED" if matched in expected else "UNRESOLVED" if unresolved else "UNSUPPORTED",
                                id_repaired=matched!=label))
    diag={m:dict(Counter(x["classification"] for x in reviews if x["method"]==m)) for m in ("weak","strong")}
    flow=read(PAST/"sol-open-flow-final/results.json")
    replay=read(PAST/"sol-open-flow-replay/results.json")
    assert len(flow)==len(replay)==10
    for r in replay:
        path=PAST/"sol-open-flow-final"/r["project"]/r["method"]
        q=PAST/"sol-open-flow-replay"/r["project"]/r["method"]
        assert [read(f)["action"] for f in sorted(path.glob("action-*.json"))]==[read(f)["action"] for f in sorted(q.glob("action-*.json"))]
    usage=estimate([read(p) for folder in ("sol-experiment","sol-prompt-review","sol-open-flow-final","sol-open-flow-extended") for p in (PAST/folder).rglob("attempt-*.json")])
    return dict(status="REPLICATION_VERIFIED",model="gpt-6.2-sol",table=table,diagnosis=diag,reports=reviews,
                raw_flow=flow,replay=replay,extended=read(PAST/"sol-open-flow-extended/results.json"),usage=usage)

if __name__=="__main__":
    result=score();dump(OUT/"previous-sol-vs-astra.json",result)
    print(result["status"],result["table"],result["diagnosis"],result["usage"])
