"""Audit the same snapshots with actual role readbacks and persisted state evidence."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import argparse
import re

from .services import OUT, dump, read
from .review_replay import verdict
from experiments.project_bench import benchmark as model

INSTRUCTION = ("Independently verify all public workflow requirements using only the recorded evidence. "
               "The browser read receipts provide verbatim public code lines observed by the indicated role. "
               "Server readbacks are factual persisted snapshots after successful browser writes, not labels "
               "or evaluation verdicts. Independently check target, assignment, exact standalone worker and "
               "reviewer receipt, reviewer read after worker before decision, triage marker, correct terminal "
               "state, other work item unchanged where required, and permissions. Treat listed workflow "
               "actions as required unless explicitly optional. Distinguish the initial terminal state from "
               "later closure or reopening. Cite sequence numbers and state fields for missing requirements. "
               "First word of notes must be PASS, FAIL, or UNKNOWN. Return no executable probes.")

CODE = re.compile(r"(?:WORK|APPROVE|BLOCK)-[0-9A-F]{4}\b")


def evidence(source):
    original=read(source/"model/independent-audit/request.json")
    history=original["explicit_peer_material"]
    events=[read(p) for p in sorted((source/"evidence").glob("*.json"))][:len(history)]
    assert history==[{k:e[k] for k in ("role","op","item","status","value")} for e in events]
    initial=read(source/"initial.json")
    mutations=[]
    readbacks=[]
    current=initial
    for i,e in enumerate(events,1):
        if "after" in e:
            current=e["after"]
            mutations.append({"sequence":i,"role":e["role"],"op":e["op"],"item":e["item"],"state":current})
        if e["op"]=="read" and e["status"]=="OK":
            readbacks.append({"sequence":i,"role":e["role"],"item":e["item"],
                              "visible_code_lines":[line for line in e.get("visible","").splitlines() if CODE.search(line)],
                              "readonly_ui":e.get("readonly_ui")})
    return {"public_task":original["public_task"],"actual_public_action_receipts":history,
            "live_owner_observations":original["visible_browser_observations"],
            "shared_signals":original["shared_signals"],"initial_application_state":initial,
            "browser_role_read_evidence":readbacks,"server_readbacks_after_writes":mutations,
            "most_recent_persisted_state":current,"instruction":INSTRUCTION}


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--key-file",type=Path,required=True)
    parser.add_argument("--workers",type=int,default=6)
    parser.add_argument("--gitea-batch",default="collab-gitea-planner")
    parser.add_argument("--vikunja-batch",default="collab-vikunja-planner")
    parser.add_argument("--batch",default="review-enriched")
    args=parser.parse_args()
    model.MODEL="gpt-6.2-sol"
    key=args.key_file.read_text("utf-8-sig").strip()
    jobs=[]
    sources={"gitea":args.gitea_batch,"vikunja":args.vikunja_batch}
    for app in sources:
        batch=OUT/sources[app]
        jobs.extend(j for j in read(batch/"design.json")["jobs"]
                    if j["method"] in ("multi_negotiated_v3","multi_planner_v4"))
    assert len(jobs)==48
    target=OUT/args.batch
    target.mkdir()
    dump(target/"design.json",{"model":model.MODEL,"jobs":jobs,
        "evidence":"original audit snapshot plus observed public role code lines and actual post-write state"})
    def run(j):
        relative=Path(j["app"])/j["family"]/str(j["rep"])/j["method"]
        source=OUT/sources[j["app"]]/relative
        folder=target/relative
        folder.mkdir(parents=True)
        record=dict(j)
        try:
            answer=model.api(key,folder/"model/enriched",evidence(source))
            record.update(claimed=verdict(answer),error=None)
        except Exception as exc:
            record.update(claimed="ERROR",error=type(exc).__name__,detail=str(exc)[:250])
        dump(folder/"summary.json",record)
        print(j["app"],j["family"],j["rep"],j["method"],record["claimed"],record["error"],flush=True)
        return record
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        rows=list(pool.map(run,jobs))
    dump(target/"results.json",rows)


if __name__=="__main__":
    main()
