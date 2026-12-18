"""Score the frozen real-browser comparison and independent prompt controls."""
from collections import Counter
from hashlib import sha256
from pathlib import Path
from statistics import median
import csv
import json
import subprocess

from .browser import MUTATION_TO_PROBE, CATALOG, oracle
from .prepare import OUT, SOURCES, write
from .benchmark import METHODS,MODEL, EFFORT, read

def calibration(project,variant,probe):
    base="forecast-calibration" if probe=="forecast" else "calibrated"
    return read(OUT/base/project/variant/probe/"result.json")

def score():
    # Confirm seeded fault semantics against both sides, independent of model selections.
    mutation_checks={}
    for root,probe in MUTATION_TO_PROBE.items():
        project="ZenAnalysis" if root.startswith("z-") else "PersonalSite"
        a,b=(calibration(project,v,probe) for v in ("original","variant"))
        assert oracle(project,probe,a["observation"]) and not oracle(project,probe,b["observation"])
        mutation_checks[root]={"project":project,"probe":probe,"original":a["verdict"],"variant":b["verdict"]}
    seeds=set(MUTATION_TO_PROBE.values())
    batches=[]
    for name in ("experiment","random-control"):
        results=read(OUT/name/"results.json")
        expected=40 if name=="experiment" else 8
        assert len(results)==expected
        assert len({(r["project"],r["version"],r["method"],r["rep"]) for r in results})==expected
        for r in results:
            p,v,m,n=(r[k] for k in ("project","version","method","rep"))
            folder=OUT/name/p/v/(m+"/"+str(n) if name=="experiment" else str(n))
            assert len(r["selected"])==len(set(r["selected"]))<=8 and set(r["selected"])==set(r["observed"])
            for probe,verdict in r["observed"].items():
                record=read(folder/"evidence"/probe/"result.json")
                assert record["engine"]=="chromium" and record["verdict"]==verdict
                if verdict!="ERROR":
                    assert verdict==("PASS" if oracle(p,probe,record["observation"]) else "FAIL")
                    assert verdict==calibration(p,v,probe)["verdict"],(p,v,m,n,probe,verdict)
                assert (folder/"evidence"/probe/"page.png").stat().st_size>0
            batches.append(r)
    units=[]
    for m in ("script","random",*METHODS[1:]):
        r=[x for x in batches if x["method"]==m]
        assert len(r)==8
        misses=Counter();hits=Counter()
        detected=0;reported=0;native=0;native_reported=0;claims=0;unsupported=0
        errors=0;per_project={}
        for project,tools in CATALOG.items():
            eligible=seeds & tools.keys()
            all_per=[x for x in r if x["project"]==project and x["version"]=="variant"]
            per_project[project]=sum(x["observed"].get(p)=="FAIL" for p in eligible for x in all_per)
        for x in r:
            eligible=seeds & CATALOG[x["project"]].keys()
            errors+=sum(v=="ERROR" for v in x["observed"].values())
            if x["version"]=="variant":
                for p in eligible:
                    if x["observed"].get(p)=="FAIL":hits[p]+=1;detected+=1
                    else:misses[p]+=1
            if x["project"]=="ZenAnalysis" and x["version"]=="original" and x["observed"].get("report_markup")=="FAIL":
                native+=1
            for claim in x.get("findings") or []:
                p=claim["probe"];claims+=1
                if x["observed"].get(p)=="FAIL":
                    if x["version"]=="variant" and p in eligible:reported+=1
                    elif x["version"]=="original" and p=="report_markup":native_reported+=1
                else:unsupported+=1
        units.append({"method":m,"runs":len(r),"probe_runs":sum(len(x["observed"]) for x in r),
                      "seeded_hits":detected,"seeded_opportunities":16,"distinct_seeded":len(hits),
                      "per_project_hits":per_project,"seed_reported":reported if m.endswith("_agent") else None,
                      "native_markup":native,"native_reported":native_reported if m.endswith("_agent") else None,
                      "agent_claims":claims if m.endswith("_agent") else None,
                      "other_claims":unsupported if m.endswith("_agent") else None,"errors":errors,
                      "misses":dict(misses),"median_wall_seconds":median(x["wall_seconds"] for x in r)
                      if all("wall_seconds" in x for x in r) else None})
    # Same evidence prompt-only diagnosis. Two verbose but semantically unambiguous
    # strong-prompt probe IDs are mapped manually, while preserving the schema issue.
    diagnoses=[]
    for f in sorted((OUT/"prompt-review").rglob("summary.json")):
        r=read(f);expected={p for p in r["selected"] if calibration(r["project"],r["version"],p)["verdict"]=="FAIL"}
        classifications=[]
        for finding in r["findings"]:
            probe=finding["probe"];mapped=False
            if probe not in r["selected"]:
                if "min-max normalization" in probe and "clean_minmax" in expected:probe="clean_minmax";mapped=True
                elif "median imputation" in probe and "clean_median" in expected:probe="clean_median";mapped=True
            status="confirmed" if probe in expected else "unsupported"
            classifications.append({"probe":probe,"status":status,"id_repaired":mapped,"claim":finding})
        diagnoses.append(dict(project=r["project"],version=r["version"],rep=r["rep"],method=r["method"],
                              expected=sorted(expected),claims=classifications))
    diag={}
    for m in ("weak","strong"):
        rs=[x for x in diagnoses if x["method"]==m]
        assert len(rs)==8
        cl=[v for r in rs for v in r["claims"]]
        diag[m]={"exposures":sum(len(r["expected"]) for r in rs),"confirmed":sum(v["status"]=="confirmed" for v in cl),
                 "unsupported":sum(v["status"]=="unsupported" for v in cl),
                 "id_repaired":sum(v["id_repaired"] for v in cl),"claims":len(cl)}
    # Actual response tokens and cost estimate based on published standard short-context rates.
    usage={}
    for folder in ("experiment","prompt-review","open-flow","open-flow-final","open-flow-extended"):
        entries=[read(p) for p in (OUT/folder).rglob("attempt-*.json")]
        counts=Counter(x["status"] for x in entries)
        known=[x["usage"] for x in entries if isinstance(x.get("usage"),dict)]
        it=sum(u["input_tokens"] for u in known);ot=sum(u["output_tokens"] for u in known)
        cached=sum(u.get("input_tokens_details",{}).get("cached_tokens",0) for u in known)
        writes=sum(u.get("input_tokens_details",{}).get("cache_write_tokens",0) for u in known)
        longwrites=sum(u.get("input_tokens_details",{}).get("cache_write_tokens_details",{}).get("ttl_12h_tokens",0) for u in known)
        dollars=((it-cached-writes)*8+cached*.4+(writes-longwrites)*10+longwrites*20+ot*40)/1e6
        usage[folder]={"requests":len(entries),"status":dict(counts),"models":sorted({x["response_model"] for x in entries if x.get("response_model")}),
                       "input_tokens":it,"output_tokens":ot,"cache_read_tokens":cached,"cache_write_tokens":writes,
                       "estimated_usd":round(dollars,6),"usage_unknown":len(entries)-len(known)}
    open_flow=read(OUT/"open-flow-final/results.json")
    assert len(open_flow)==10 and len({(r["project"],r["method"]) for r in open_flow})==10
    for r in open_flow:
        assert r["actions"]<=20
    replay=read(OUT/"open-flow-replay/results.json")
    assert len(replay)==10
    for r in replay:
        path=Path(r["project"])/r["method"]
        raw,copy=((OUT/folder/path) for folder in ("open-flow-final","open-flow-replay"))
        a,b=([read(f)["action"] for f in sorted(d.glob("action-*.json"))] for d in (raw,copy))
        assert a==b and len(a)==r["actions"]
    assert not list((OUT/"open-flow-replay").rglob("attempt-*.json"))
    extended=read(OUT/"open-flow-extended/results.json")
    assert len(extended)==2 and {r["method"] for r in extended}=={"single_agent","multi_agent"}
    assert all(r["actions"]<=20 for r in extended)
    commits={}
    for project in ("ZenAnalysis","PersonalSite"):
        source=SOURCES/project
        commit=subprocess.check_output(["git","-C",str(source),"rev-parse","HEAD"],text=True).strip()
        tracked=subprocess.check_output(["git","-C",str(source),"status","--porcelain","--untracked-files=no"],text=True).strip()
        assert not tracked, (project,tracked)
        commits[project]=commit
    return {"status":"BENCHMARK_VERIFIED","project_commits":commits,"model":MODEL,"effort":EFFORT,
            "seeded_faults":mutation_checks,"complete_suite":{"probes":sum(map(len,CATALOG.values()))*2,
               "seeded_hits":8,"original_native_failure":"report_markup"},
            "comparison":units,"prompt_diagnosis":diag,"diagnoses":diagnoses,"raw_open_flow":open_flow,
            "open_flow_replay":replay,"open_flow_extended":extended,"api":usage}

if __name__=="__main__":
    result=score()
    write(OUT/"summary.json",result)
    with (OUT/"comparison.csv").open("x",encoding="utf-8-sig",newline="") as f:
        cols=["method","runs","probe_runs","seeded_hits","seeded_opportunities","distinct_seeded","seed_reported",
              "native_markup","native_reported","agent_claims","other_claims","errors","median_wall_seconds"]
        writer=csv.DictWriter(f,fieldnames=cols,extrasaction="ignore")
        writer.writeheader();writer.writerows(result["comparison"])
    print(result["status"],result["comparison"],result["prompt_diagnosis"],result["api"])
