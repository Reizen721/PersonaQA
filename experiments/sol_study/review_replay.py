"""Compare independent audit prompts on frozen real-browser audit-time evidence."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import argparse
from hashlib import sha256
from collections import Counter

from .services import OUT, dump, read
from .scenarios import make
from .final_score import score_audits
from .previous_score import estimate
from experiments.project_bench import benchmark as model

CHECKLIST = ("Act as a fresh independent auditor. Extract each business requirement in the public task. "
             "Individually verify correct destination and assignment, the worker's exact standalone receipt, "
             "reviewer read after the work before the decision, reviewer receipt or authorized signal, "
             "required triage marker, terminal status after approval or BLOCK, unrelated work preservation, "
             "and role permissions. Treat each listed workflow action as required unless explicitly optional. "
             "Review initial versus final state and chronology; reopening an initially closed item and later "
             "valid closure is permitted when requested. Cite concrete action or readback for every missing "
             "or uncertain requirement. First word of notes must be PASS, FAIL, or UNKNOWN. "
             "PASS requires evidence for every applicable requirement. Return no executable probes.")

CHALLENGE = ("You are an independent skeptical verification engineer, with no access to another review. "
             "Search for counterexamples to completion using exactly the supplied public task and evidence. "
             "Distinguish successful actions from intended ones, chronology from the latest state, and approval "
             "from BLOCK. A correct close alone never proves that every required marker, receipt, permission, "
             "cross-item dependency, or preserved unrelated item is correct. Do not require an action absent "
             "from the stated task. First word of notes is PASS, FAIL, or UNKNOWN; explain missing evidence "
             "using findings and return no executable probes.")

PANEL = ("You are a third independent adjudicator. Check the public task and the actual evidence yourself. "
         "Two peer reviewers are provided as explicit public material; they may be mistaken. Resolve "
         "disagreement by citing the precise requirement and action or current observation, not majority vote. "
         "PASS only when all applicable requirements are supported, FAIL when a requirement is demonstrably "
         "unmet, UNKNOWN when evidence is insufficient. First word of notes must be one of those statuses. "
         "Return no executable probes.")


def verdict(answer):
    words = answer["notes"].lstrip().split(maxsplit=1)
    word = words[0].rstrip(":.,!").upper() if words else ""
    return word if word in ("PASS","FAIL","UNKNOWN") else "UNPARSED"


def replay(source, folder, key):
    folder.mkdir(parents=True)
    row = read(source / "summary.json")
    seed = sha256(f"{row['app']}/{row['family']}/{row['rep']}/20261218".encode()).hexdigest()[:8]
    case = make(row["app"],row["family"],row["rep"],seed)
    events = [read(p) for p in sorted((source/"evidence").glob("*.json"))]
    audit = next(a for a in score_audits(source,case,row["initial"],events) if a["stage"]=="independent-audit")
    req = read(source/"model/independent-audit/request.json")
    assert not req["private_goals_you_are_authorized_to_see"]
    base = {"public_task":req["public_task"],
            "actual_public_action_receipts":req["explicit_peer_material"],
            "live_owner_observations":req["visible_browser_observations"],
            "shared_signals":req["shared_signals"]}
    outputs={"original":audit["claimed"]}
    record={"app":row["app"],"family":row["family"],"rep":row["rep"],"workflow":row["method"],
            "snapshot_events":audit["event_count"],"truth":audit["truth"],"checks":audit["checks"],
            "source":str(source.relative_to(OUT)).replace("\\","/")}
    try:
        checklist=model.api(key,folder/"model/checklist",dict(base,instruction=CHECKLIST))
        challenge=model.api(key,folder/"model/challenge",dict(base,instruction=CHALLENGE))
        panel=model.api(key,folder/"model/panel",dict(base,instruction=PANEL,public_peer_reviews=[checklist,challenge]))
        outputs.update(checklist=verdict(checklist),challenge=verdict(challenge),panel=verdict(panel))
        record["error"]=None
    except Exception as exc:
        record.update(error=type(exc).__name__,detail=str(exc)[:250])
    record["verdicts"]=outputs
    dump(folder/"summary.json",record)
    print(row["app"],row["family"],row["rep"],row["method"],audit["truth"],outputs,record["error"],flush=True)
    return record


def summarize(rows):
    summary={}
    methods=("original","checklist","challenge","panel")
    if any("enriched" in r["verdicts"] for r in rows):methods=(*methods,"enriched")
    for m in methods:
        claims=Counter(r["verdicts"].get(m,"ERROR") for r in rows)
        summary[m]={"n":len(rows),"claims":dict(claims),
                    "correct":sum(r["verdicts"].get(m)==("PASS" if r["truth"] else "FAIL") for r in rows),
                    "false_pass":sum(not r["truth"] and r["verdicts"].get(m)=="PASS" for r in rows),
                    "false_fail":sum(r["truth"] and r["verdicts"].get(m)=="FAIL" for r in rows)}
    return summary


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--app",choices=("gitea","vikunja"),required=True)
    parser.add_argument("--key-file",type=Path,required=True)
    parser.add_argument("--workers",type=int,default=4)
    parser.add_argument("--source-batch")
    parser.add_argument("--batch")
    args=parser.parse_args()
    model.MODEL="gpt-6.2-sol"
    key=args.key_file.read_text("utf-8-sig").strip()
    batch=OUT/(args.source_batch or f"collab-{args.app}-planner")
    design=read(batch/"design.json")
    jobs=[j for j in design["jobs"] if j["method"] in ("multi_negotiated_v3","multi_planner_v4")]
    assert len(jobs)==24 and (batch/"results.json").exists()
    target=OUT/(args.batch or f"review-replay-{args.app}")
    target.mkdir()
    dump(target/"design.json",{"model":model.MODEL,"evidence":"frozen original independent-audit evidence",
        "jobs":jobs,"methods":["original","checklist","challenge","panel"]})
    def run(j):
        relative=Path(j["app"])/j["family"]/str(j["rep"])/j["method"]
        return replay(batch/relative,target/relative,key)
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        rows=list(pool.map(run,jobs))
    dump(target/"results.json",rows)
    dump(target/"score.json",{"table":summarize(rows),
        "usage":estimate([read(p) for p in target.rglob("attempt-*.json")])})


if __name__=="__main__":
    main()
