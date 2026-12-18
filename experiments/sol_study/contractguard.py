"""Compare Sol patch strategies on a stratified subset of the real ContractBench verifier."""
import argparse,json,subprocess
from concurrent.futures import ThreadPoolExecutor,as_completed
from pathlib import Path
from .services import OUT,ROOT,dump
from experiments.project_bench import benchmark as model

CASES={"CB-01","CB-02","CB-03","CB-04","CB-05","CB-08","CB-09","CB-12","CB-13","CB-16","CB-17","CB-20","CB-21","CB-24"}
METHODS=("weak_prompt","strong_prompt","single_agent","multi_agent","multi_optimized")
BRIDGE=Path(__file__).with_name("contract_bridge.mjs")
MODEL="gpt-6.2-sol"

def call_bridge(mode,value=None):
    r=subprocess.run(["node",str(BRIDGE),mode],input=json.dumps(value).encode() if value else b"",
                     cwd=ROOT,capture_output=True,timeout=100)
    if r.returncode:raise RuntimeError("native verifier process error: "+r.stderr.decode("utf8","replace")[-400:])
    # Any machine diagnostics precede the last JSON line.
    return json.loads(r.stdout.decode("utf8").strip().splitlines()[-1])

def proposals(answer,allowed):
    result=[]
    for line in answer["probes"]:
        try:
            item=json.loads(line)
            if set(item)=={"path","content"} and item["path"] in allowed and isinstance(item["content"],str):
                result.append(item)
        except (ValueError,TypeError):pass
    # Duplicate patches are rejected by the native bridge.
    return result

def run(case,method,key,folder):
    folder.mkdir(parents=True)
    allowed={f["path"] for f in case["callerFiles"]}
    base={"task":"Migrate only the supplied TypeScript caller files to preserve user-visible behavior under the candidate API contract. "
          "Do not change contract schemas or tests. Some cases require no change. Return a complete replacement content for each changed file.",
          "baseline":case["baseline"],"candidate":case["candidate"],"caller_files":case["callerFiles"],
          "existing_tests":case["testFiles"],
          "response_contract":"Return probes as array of JSON-encoded strings, each exactly {\"path\":\"original caller file\",\"content\":\"complete replacement source\"}. "
          "If no change required, probes empty. Findings and notes may explain. Do not import new modules, use processes, or touch external state."}
    def ask(name,instruction,feedback=None,peer=None):
        return model.api(key,folder/"model"/name,dict(base,instruction=instruction,
                    verification_feedback=feedback,explicit_peer_message=peer))
    def verify(n,changes):
        result=call_bridge("verify",{"id":case["id"],"edits":changes})
        dump(folder/f"round-{n}.json",{"edits":changes,"oracle":result})
        return result
    def feedback(result):
        return {"counterexamples":result.get("counterexamples",[])[:12],"admission":result.get("admission"),
                "typecheck":result.get("typecheck",{}).get("diagnostics",[])[:6]}
    record={"case":case["id"],"method":method,"rounds":0,"verified":False}
    try:
        if method in ("weak_prompt","strong_prompt"):
            instruction="Fix compatibility." if method=="weak_prompt" else (
                "Act as an experienced TypeScript compatibility engineer. Compare response and request shapes, types, nullability, "
                "optional fields, enum extensions and unreachable changes. Preserve exported API, tests and nominal behavior. "
                "Use total functions and avoid swallowing failures only to make tests pass.")
            change=proposals(ask("plan",instruction),allowed);v=verify(1,change);record.update(rounds=1,verified=v["verified"])
        elif method=="single_agent":
            previous=None;v=None
            for i in range(1,4):
                answer=ask(f"round-{i}","Inspect contracts and repair the caller. Use feedback to revise the full patch.",
                           feedback(v) if v else None,previous)
                previous=proposals(answer,allowed);v=verify(i,previous)
                record.update(rounds=i,verified=v["verified"])
                if v["verified"]:break
        else:
            first=ask("provider-role","You own the provider contract. Explain directional contract changes and edge cases. "
                      "Offer a tentative caller patch if useful.")
            second=ask("caller-role","You own the caller. Propose complete file changes preserving user-visible behavior.",
                       peer={"provider_public_summary":first["notes"],"provider_findings":first["findings"]})
            changes=proposals(second,allowed)
            if method=="multi_optimized":
                third=ask("independent-review","Independently challenge the proposed patch against the full contract. "
                          "Address nullable values, enums, missing properties, unreachable changes and request mutations. "
                          "Return the approved full replacement edits.",peer={"provider":first,"caller":second})
                changes=proposals(third,allowed)
            v=verify(1,changes);record.update(rounds=1,verified=v["verified"])
            if not v["verified"]:
                third=ask("counterexample-repair","Review the actual verifier counterexamples and repair the full file set.",
                          feedback(v),changes)
                v=verify(2,proposals(third,allowed));record.update(rounds=2,verified=v["verified"])
        record["error"]=None
    except Exception as exc:record["error"]=type(exc).__name__;record["detail"]=str(exc)[:300]
    dump(folder/"summary.json",record)
    print(case["id"],method,record["verified"],record["rounds"],record["error"],flush=True)
    return record

def main():
    p=argparse.ArgumentParser();p.add_argument("--key-file",type=Path,required=True);p.add_argument("--workers",type=int,default=3)
    args=p.parse_args();key=args.key_file.read_text("utf-8-sig").strip()
    model.MODEL=MODEL
    cases=[c for c in call_bridge("list") if c["id"] in CASES]
    assert len(cases)==len(CASES)
    out=OUT/"contractguard-sol";out.mkdir()
    dump(out/"design.json",{"cases":[c["id"] for c in cases],"methods":list(METHODS),"model":MODEL,
         "native_oracle":"four-gate verifyCegarWorkspace with untouched existing tests and hidden differential witness probes",
         "no_model_full_reference":"contractguard-native/results.json"})
    jobs=[(c,m) for c in cases for m in METHODS]
    from random import Random
    Random(20261218).shuffle(jobs)
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        jobs=[pool.submit(run,c,m,key,out/c["id"]/m) for c,m in jobs]
        results=[f.result() for f in as_completed(jobs)]
    dump(out/"results.json",results)

if __name__=="__main__":main()
