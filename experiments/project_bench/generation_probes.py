"""Matched seeded-fault coverage using each generation on the same probe menu."""
import argparse
import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from random import Random
from threading import BoundedSemaphore
from time import monotonic
from datetime import datetime, timezone
import shutil

from . import benchmark as b
from .browser import CATALOG, SMOKE, roots, serve, MUTATION_TO_PROBE, browser_probe
from .generations import METHODS, ROLE_NAMES, ROLES, estimate
from .prepare import OUT, write


class ProbeSession(b.Session):
    def __init__(self,*args,**kwargs):
        super().__init__(*args,**kwargs)
        self.private={r:{} for r in ROLE_NAMES}
        self.peer=[]

    def role(self,role,name,quota,shared=True):
        if not self.remaining or len(self.calls)>=7:return
        obs=self.observations() if shared else self.private[role]
        prompt=b.STRONG+" Select complementary browser test probes for your role. Independent QA responsibility: "+ROLES[self.project][role]
        ans=self.ask(name,prompt,self.available(),min(quota,self.remaining),observations=obs,
                     other=self.peer if shared else None)
        self.private[role].update(self.execute(ans["probes"],quota))
        self.peer.append({"role":role,"notes":ans["notes"]})
        return ans

    def audit(self,name,quota=0):
        if len(self.calls)>=8:return None
        return self.ask(name,b.STRONG+" Independent evidence review. Report supported defects. "
                        "If controls permit additional probes, request only justified missing evidence.",
                        self.available() if quota else [],min(quota,self.remaining),
                        observations=self.observations(),other=self.peer,final=not quota)

    def run(self):
        start=monotonic();error=None;final=None
        try:
            m=self.method
            if m=="script":self.execute(SMOKE[self.project])
            elif m in ("weak_prompt","strong_prompt"):
                ans=self.ask("one-shot",b.WEAK if m=="weak_prompt" else b.STRONG,
                             self.available(),self.remaining,image=True)
                self.execute(ans["probes"])
            elif m=="single_agent":
                for i in range(7):
                    if not self.remaining:break
                    ans=self.ask(f"round-{i+1}",b.STRONG,self.available(),min(2,self.remaining),observations=self.observations())
                    self.execute(ans["probes"],2)
                    if not ans["probes"]:break
                final=self.audit("final")
            elif m=="multi_agent":
                for i,role in enumerate(("O","A","B","O","A","B","O")):
                    self.role(role,f"turn-{i+1}-{role}",2,False)
                final=self.audit("final")
            elif m=="multi_optimized":
                plans=[]
                for role in ROLE_NAMES:
                    ans=self.ask("plan-"+role,b.STRONG+" Propose coverage independently. "+ROLES[self.project][role],
                                 self.available(),3)
                    plans.append({"role":role,"probes":ans["probes"],"notes":ans["notes"]})
                proposed={x for p in plans for x in p["probes"] if x in CATALOG[self.project]}
                ans=self.ask("negotiate",b.STRONG+" Consolidate only proposed probes, in order.",list(proposed),self.remaining,other=plans)
                self.execute([p for p in ans["probes"] if p in proposed])
                self.role("B","reviewer-decision",2)
                final=self.audit("final")
            else:
                if m=="multi_planner_v4":
                    self.calls.append("autonomous-plan")
                    ans=b.api(self.key,self.path/"model/autonomous-plan",
                              {"instruction":"Select four or five QA role turns. Return only O, A or B in probes, not browser probe names.",
                               "product":b.PRODUCTS[self.project],"roles":ROLES[self.project],
                               "task":"Find reproducible issues within eight total browser probes."})
                    schedule=[x.upper() for x in ans["probes"][:5] if x.upper() in ROLE_NAMES]
                    self.peer.append({"schedule":schedule,"notes":ans["notes"]})
                else:schedule=("O","A","B","O")
                for i,role in enumerate(schedule):
                    self.role(role,f"handoff-{i+1}-{role}",2)
                first=self.audit("independent-audit",quota=min(2,self.remaining))
                if first and self.remaining:self.execute(first["probes"],2)
                final=self.audit("independent-reassessment" if m!="multi_negotiated_v2" else "resolution")
        except Exception as exc:
            error=type(exc).__name__
            write(self.path/"error.json",{"type":error,"message":str(exc)[:300]})
        row={"project":self.project,"version":self.variant,"method":self.method,"rep":self.rep,
             "selected":list(self.records),"observed":{p:r["verdict"] for p,r in self.records.items()},
             "findings":final["findings"] if final else None,"error":error,
             "api_steps":self.calls,"wall_seconds":round(monotonic()-start,3)}
        write(self.path/"summary.json",row)
        print(self.project,self.variant,m,len(row["selected"]),row["observed"],error,flush=True)
        return row


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--key-file",type=Path)
    parser.add_argument("--batch",default="generation-probes-sol")
    parser.add_argument("--workers",type=int,default=2)
    parser.add_argument("--out",type=Path)
    parser.add_argument("--repeats",type=int,default=1)
    parser.add_argument("--resume",action="store_true")
    parser.add_argument("--tool-workers",type=int,default=1)
    parser.add_argument("--projects",nargs="+",choices=tuple(ROLES),default=list(ROLES))
    parser.add_argument("--variants",nargs="+",choices=("original","variant"),default=["original","variant"])
    parser.add_argument("--methods",nargs="+",choices=METHODS,default=list(METHODS))
    args=parser.parse_args()
    env_key=os.environ.pop("OPENAI_API_KEY","")
    key=args.key_file.read_text("utf-8-sig").strip() if args.key_file else env_key.strip()
    if any(m!="script" for m in args.methods) and not key.startswith("sk-"):parser.error("Set OPENAI_API_KEY.")
    if not 1<=args.repeats<=10 or not 1<=args.workers<=6 or not 1<=args.tool_workers<=3:parser.error("invalid worker count or repeats")
    b.MODEL="gpt-6.2-sol"
    b.TOOL_SLOTS=BoundedSemaphore(args.tool_workers)
    target=args.out if args.out else OUT/args.batch
    target.mkdir(parents=True,exist_ok=args.resume)
    active={k:path for k,path in roots().items() if k[0] in args.projects and k[1] in args.variants}
    jobs=[(p,v,m,rep) for p,v in active for m in args.methods for rep in range(1,args.repeats+1)]
    Random(20261219).shuffle(jobs)
    design={"model":b.MODEL,"methods":args.methods,"jobs":jobs,"probe_budget":8,
            "max_model_steps":8,"scope":"single user workspace QA roles with fresh context per probe, V3/V4 use the same structured observations",
            "seeded_probes":MUTATION_TO_PROBE}
    completed=[]
    if args.resume:
        existing=b.read(target/"design.json")
        assert existing["model"]==b.MODEL and {tuple(j) for j in existing["jobs"]}==set(jobs)
        debug=target.parent/(target.name+"-interrupted-"+datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ"))
        missing=[]
        for p,v,m,rep in jobs:
            path=target/p/v/m/str(rep)
            if (path/"summary.json").is_file():
                row=b.read(path/"summary.json")
                assert (row["project"],row["version"],row["method"],row["rep"])==(p,v,m,rep)
                completed.append(row)
            else:
                missing.append((p,v,m,rep))
                if path.is_dir():
                    dest=debug/p/v/m/str(rep)
                    assert path.resolve().is_relative_to(target.resolve()) and dest.resolve().is_relative_to(debug.resolve())
                    dest.parent.mkdir(parents=True,exist_ok=True)
                    shutil.move(str(path),str(dest))
        write(target/"resume.json",{"completed":len(completed),"remaining":len(missing),"debug":debug.name,
                                   "workers":args.workers,"tool_workers":args.tool_workers})
        jobs=missing
    else:write(target/"design.json",design)
    servers={k:serve(p) for k,p in active.items()}
    try:
        initial_pages={}
        for p,v in active:
            probe="overview" if p=="ZenAnalysis" else "home"
            previous=OUT/"calibrated"/p/v/probe/"result.json"
            if previous.is_file():initial_pages[p,v]=b.read(previous)
            else:initial_pages[p,v]=browser_probe(p,servers[p,v][1],probe,previous.parent)
        def run(job):
            p,v,m,rep=job
            initial=initial_pages[p,v]
            return ProbeSession(p,v,m,rep,servers[p,v][1],key,target/p/v/m/str(rep),initial).run()
        with ThreadPoolExecutor(max_workers=args.workers) as pool:results=completed+list(pool.map(run,jobs))
        write(target/"results.json",results)
        write(target/"usage.json",estimate([b.read(p) for p in target.rglob("attempt-*.json")]))
    finally:
        for server,_ in servers.values():
            server.shutdown();server.server_close()


if __name__=="__main__":main()
