"""Compare generations on two single-workspace browser workflows.

The role labels denote QA responsibilities sharing one workspace. They are
not distinct product accounts. The same planner can select different roles.
"""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from random import Random
from time import monotonic
import argparse
import json
import os

from playwright.sync_api import sync_playwright

from . import benchmark as bm
from . import open_flow as flow
from .browser import roots, serve, settle
from .prepare import OUT, write

METHODS = ("script", "weak_prompt", "strong_prompt", "single_agent",
           "multi_agent", "multi_optimized", "multi_negotiated_v2",
           "multi_negotiated_v3", "multi_planner_v4")
ROLE_NAMES = {"O": "owner", "A": "operator", "B": "reviewer"}
ROLES = {
    "ZenAnalysis": {"O": "Check dependency order, task completion and data delivery.",
                    "A": "Import the fixture, clean missing values and verify the JSON export.",
                    "B": "Generate and verify the HTML report and the actual dataset."},
    "PersonalSite": {"O": "Check fulfillment of the reader's task and finish remaining steps.",
                     "A": "Find ZenAnalysis with search, open it and verify its category.",
                     "B": "Verify theme persistence and use the mobile navigation to open About."},
}
REQUIRED = {"ZenAnalysis": ("imported", "cleaned_export", "report_title", "report_data"),
            "PersonalSite": ("search_landing", "category", "theme_persisted", "mobile_about")}
MAX_CALLS = 8


class GenerationFlow(flow.Flow):
    def __init__(self, *args, rep, variant, **kwargs):
        super().__init__(*args, **kwargs)
        self.rep, self.variant = rep, variant
        self.calls = []
        self.memory = {r: [] for r in (*ROLE_NAMES, "single")}
        self.peer = []

    @property
    def left(self):
        return flow.MAX_ACTIONS - len(self.actions)

    def receipt(self):
        return [{k: v for k, v in event.items() if k in
                 ("action", "status", "after", "target", "reason", "download")}
                for event in self.actions]

    def request(self, name, instruction, role=None, quota=4, extra=None, review=False,
                planning=False, shared=False):
        if len(self.calls) >= MAX_CALLS:
            raise RuntimeError("model decision budget exhausted")
        self.calls.append(name)
        page, photo = self.capture()
        if self.method in ("single_agent", "multi_negotiated_v3", "multi_planner_v4"):
            page["accessible_controls"] = self.page.evaluate("""()=>[...document.querySelectorAll('[aria-label],[title],[alt]')]
              .filter(e=>e.offsetWidth>0 && e.offsetHeight>0).slice(0,55)
              .map(e=>({tag:e.tagName,id:e.id,aria:e.getAttribute('aria-label'),
               title:e.getAttribute('title'),alt:e.getAttribute('alt')}))""")
        if planning:
            page = None
            photo = None
        request = {"task": flow.TASKS[self.project], "instruction": instruction,
                   "browser_actions": flow.ACTIONS, "current_page": page,
                   "remaining_total_actions": self.left, "maximum_actions_this_turn": min(quota,self.left),
                   "role": role or ("auditor" if review else "planner"),
                   "private_role_task": ROLES[self.project].get(role),
                   "own_memory": self.memory.get(role, []),
                   "public_receipts": self.receipt() if shared or review else [],
                   "handoffs": self.peer if shared else [],
                   "explicit_peer_material": extra,
                   "allowed_fixture_csv": flow.CSV if self.project=="ZenAnalysis" else None}
        return bm.api(self.key, self.path/"model"/name, request, photo)

    def actor(self, role, name, quota=4, shared=True, extra=None):
        if self.left <= 0 or len(self.calls) >= MAX_CALLS:
            return
        response = self.request(name, bm.STRONG+" Complete the user's task from the actual current shared browser. "
                                "Use current page controls, avoid duplicate actions. Your assigned role owns its work. "
                                "Place public progress or blockers in notes.", role, quota, extra, shared=shared)
        start = len(self.actions)
        self.execute(response["probes"], quota)
        self.memory[role].append({"answer":response, "results":self.actions[start:]})
        self.peer.append({"role":role, "notes":response["notes"]})
        return response

    def audit(self, name="audit", recover=False):
        if len(self.calls) >= MAX_CALLS:
            return
        ans = self.request(name, "Independently audit the requested task against the actual action history and current page. "
                           "Assess all milestones. First word of notes is PASS, FAIL or UNKNOWN. "
                           "Return no browser action. "+("If a specific role can repair a missing prerequisite, return one role letter O, A or B in probes." if recover else "Leave probes empty."),
                           quota=1 if recover else 0, review=True, shared=True)
        return ans

    def recover(self, dynamic):
        answer = self.audit("independent-audit", True)
        if answer and answer["probes"] and self.left and len(self.calls)<MAX_CALLS:
            role = answer["probes"][0].split("|")[0].upper()
            if role in ROLE_NAMES and not answer["notes"].upper().lstrip().startswith("PASS"):
                self.actor(role, "audit-recovery", 4, extra=answer)
        if dynamic and len(self.calls)<MAX_CALLS:
            self.audit("independent-reassessment", False)

    def strategy(self):
        method = self.method
        if method == "script":
            self.execute(flow.SCRIPT[self.project], self.left)
        elif method in ("weak_prompt","strong_prompt"):
            instruction = ("Complete the task." if method=="weak_prompt" else bm.STRONG)
            answer = self.request("one-shot", instruction+" You have one response only. Plan all executable actions now.",
                                  quota=self.left)
            self.execute(answer["probes"], self.left)
        elif method == "single_agent":
            for i in range(MAX_CALLS-1):
                if not self.left: break
                answer = self.actor("single",f"turn-{i+1}",4,True)
                if answer and not answer["probes"]: break
            self.audit("final")
        elif method == "multi_agent":
            for i,role in enumerate(("O","A","B","O","A","B","O")):
                self.actor(role,f"turn-{i+1}-{role}",4,False)
            self.audit("final")
        elif method == "multi_optimized":
            plans = []
            for role in ROLE_NAMES:
                answer = self.request("plan-"+role, bm.STRONG+" Propose your own conditional actions, including handoff dependencies.",
                                      role,8)
                plans.append({"role":role,"probes":answer["probes"],"notes":answer["notes"]})
            answer = self.request("negotiate", "Order the proposed actions that are appropriate to the shared task. "
                                  "Return only exact proposed actions; postpone later decisions when evidence is missing.",
                                  quota=12,extra=plans)
            allowed = {line for plan in plans for line in plan["probes"]}
            self.execute([line for line in answer["probes"] if line in allowed],12)
            self.actor("B","reviewer-decision",4,True)
            self.actor("O","owner-resolution",4,True)
            self.recover(False)
        elif method in ("multi_negotiated_v2","multi_negotiated_v3"):
            for i,role in enumerate(("O","A","B","O")):
                self.actor(role,f"handoff-{i+1}-{role}",5,True)
            self.recover(method=="multi_negotiated_v3")
        elif method == "multi_planner_v4":
            answer = self.request("autonomous-plan", "Plan a sequence of four or five role turns for the shared task. "
                                  "Return only O, A or B in probes; roles are owner, operator and reviewer. "
                                  "These strings schedule people, not browser actions. "
                                  "Each turn observes the current actual page and makes its own decisions.",
                                  quota=5,planning=True, extra=ROLES[self.project])
            schedule = [role.upper() for role in answer["probes"][:5] if role.upper() in ROLE_NAMES]
            self.peer.append({"role":"planner","schedule":schedule,"notes":answer["notes"]})
            for i,role in enumerate(schedule):
                if len(self.calls)>=MAX_CALLS-2 or not self.left: break
                self.actor(role,f"scheduled-{i+1}-{role}",5,True)
            self.recover(True)

    def run(self, replay=None):
        tick = monotonic()
        error = None
        try:
            self.page.goto(self.url+"/",wait_until="load",timeout=15000)
            settle(self.page,450)
            if replay is None:self.strategy()
            else:self.execute(replay,self.left)
        except Exception as exc:
            error = type(exc).__name__
            write(self.path/"error.json",{"type":error,"detail":str(exc)[:350]})
        milestones = {k:bool(self.milestones.get(k)) for k in REQUIRED[self.project]}
        result = {"project":self.project,"version":self.variant,"method":self.method,"rep":self.rep,
                  "milestones":milestones,"strict":not error and all(milestones.values()),
                  "actions":len(self.actions),"action_errors":sum(a["status"]!="OK" for a in self.actions),
                  "model_steps":len(self.calls),"downloads":self.files,"wall_seconds":round(monotonic()-tick,3),
                  "error":error}
        write(self.path/"summary.json",result)
        print(self.project,self.variant,self.method,self.rep,result["strict"],milestones,error,flush=True)
        return result


def estimate(records):
    usage = [r["usage"] for r in records if isinstance(r.get("usage"),dict)]
    tokens = sum(r["input_tokens"] for r in usage)
    out = sum(r["output_tokens"] for r in usage)
    cached = sum(r.get("input_tokens_details",{}).get("cached_tokens",0) for r in usage)
    written = sum(r.get("input_tokens_details",{}).get("cache_write_tokens",0) for r in usage)
    return {"requests":len(records),"successful":sum(r["status"]=="OK" for r in records),
            "unknown_usage":len(records)-len(usage),"tokens_input":tokens,"tokens_output":out,
            "estimated_usd":round(((tokens-cached-written)*2+cached*.1+written*2.5+out*10)/1e6,6)}


def run_batch(target, key, repeats, workers, variants, methods, projects=None):
    flow.CSV="id,amount\n1,3\n2,7\n3,\n4,20\n"
    flow.LAST_AMOUNT=20
    flow.TASKS["ZenAnalysis"]=flow.TASKS["ZenAnalysis"].replace("4,11","4,20")
    flow.MAX_ACTIONS=24
    bm.MODEL="gpt-6.2-sol"
    target.mkdir(parents=True)
    jobs=[(project,variant,method,rep) for project,variant in roots()
          if variant in variants and (projects is None or project in projects)
          for method in methods for rep in range(1,repeats+1)]
    Random(20261219).shuffle(jobs)
    write(target/"design.json",{"model":bm.MODEL,"effort":bm.EFFORT,"tasks":flow.TASKS,
         "methods":list(methods),"jobs":jobs,"max_actions":flow.MAX_ACTIONS,"max_model_steps":MAX_CALLS,
         "workspace":"single browser workspace with differentiated QA roles, not distinct product accounts",
         "observations":"fresh DOM snapshot every turn; visible aria/title/alt for single/V3/V4",
         "variants":"unchanged pinned originals and previously created separate seeded-fault copies"})
    needed={(p,v) for p,v,_,_ in jobs}
    servers={k:serve(path) for k,path in roots().items() if k in needed}
    cdn=bm.read(OUT/"cdn/manifest.json")
    def run(job):
        project,variant,method,rep=job
        url=servers[project,variant][1]
        folder=target/project/variant/method/str(rep)
        try:
            with sync_playwright() as pw:
                b=pw.chromium.launch()
                try:
                    c=b.new_context(viewport={"width":1360,"height":844},accept_downloads=True,
                                    service_workers="block",reduced_motion="reduce")
                    def route(r):
                        u=r.request.url
                        if u.startswith((url+"/","data:","blob:")):r.continue_()
                        elif project=="PersonalSite" and u in cdn and "file" in cdn[u]:
                            a=cdn[u];r.fulfill(status=200,body=(OUT/"cdn"/a["file"]).read_bytes(),
                                              content_type=a["content_type"],headers={"Access-Control-Allow-Origin":"*"})
                        else:r.abort()
                    c.route("**/*",route)
                    return GenerationFlow(c.new_page(),url,project,method,folder,key,rep=rep,variant=variant).run()
                finally:b.close()
        except Exception as exc:
            folder.mkdir(parents=True,exist_ok=True)
            result={"project":project,"version":variant,"method":method,"rep":rep,
                    "strict":False,"milestones":{},"error":type(exc).__name__,"actions":0,"action_errors":0,
                    "model_steps":0,"wall_seconds":0}
            if not (folder/"summary.json").exists():write(folder/"summary.json",result)
            return result
    try:
        with ThreadPoolExecutor(max_workers=workers) as pool:
            results=list(pool.map(run,jobs))
    finally:
        for server,_ in servers.values():
            server.shutdown()
            server.server_close()
    write(target/"results.json",results)
    write(target/"usage.json",estimate([bm.read(p) for p in target.rglob("attempt-*.json")]))


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--key-file",type=Path)
    parser.add_argument("--batch",default="generations-sol")
    parser.add_argument("--out",type=Path)
    parser.add_argument("--repeats",type=int,default=2)
    parser.add_argument("--workers",type=int,default=3)
    parser.add_argument("--variants",nargs="+",choices=("original","variant"),default=["original","variant"])
    parser.add_argument("--methods",nargs="+",choices=METHODS,default=list(METHODS))
    parser.add_argument("--projects",nargs="+",choices=tuple(flow.TASKS),default=list(flow.TASKS))
    args=parser.parse_args()
    if not 1 <= args.repeats <= 10 or not 1 <= args.workers <= 4:
        parser.error("repeats must be 1–10 and workers 1–4")
    secret=os.environ.pop("OPENAI_API_KEY","")
    key=args.key_file.read_text("utf-8-sig").strip() if args.key_file else secret.strip()
    if any(m!="script" for m in args.methods) and not key.startswith("sk-"):
        parser.error("Set OPENAI_API_KEY for modeled methods, or choose script only.")
    run_batch(args.out if args.out else OUT/args.batch,key,args.repeats,args.workers,args.variants,args.methods,args.projects)


if __name__=="__main__":
    main()
