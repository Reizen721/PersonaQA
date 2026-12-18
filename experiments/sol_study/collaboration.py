"""Real-account comparison of fixed, prompted, adaptive and negotiated workflows."""
from concurrent.futures import ThreadPoolExecutor,as_completed
from pathlib import Path
from random import Random
from time import monotonic,sleep
from collections import Counter
import argparse,json
import re
from hashlib import sha256
from .services import OUT,dump,read
from .fixtures import Fixture,ROLES
from .scenarios import FAMILIES,CORE_FAMILIES,make,reference,evaluate
from .collab_browser import Browser,TOOL_TEXT
from experiments.project_bench import benchmark as model

MODEL="gpt-6.2-sol"
METHODS=("script","weak_prompt","strong_prompt","single_agent","multi_agent","multi_optimized")
METHOD_CHOICES=(*METHODS,"multi_negotiated_v2","multi_negotiated_v3","multi_planner_v4","script_rule")
MAX_ACTIONS=24
MAX_REQUEST_STEPS=8
INSTRUCTION=("Act as an experienced collaboration QA operator. Use the actual role views, not assumptions. "
             "Construct a feasible order, inspect dependencies, hand off verifiable receipt codes, and avoid unauthorized writes. "
             "When evidence is missing, request a read or explicit coordination message. Limit redundant reads and actions.")

class Workflow:
    def __init__(self,case,method,rep,key,path,base=None,park=False,accessible_view=False):
        self.case,self.method,self.rep,self.key,self.path=case,method,rep,key,path
        self.path.mkdir(parents=True)
        self.calls=[];self.rejections=[];self.errors=[]
        self.memories={r:[] for r in ROLES}
        self.shared_memory=[]
        self.base=base
        self.park=park
        self.accessible_view=accessible_view

    @property
    def left(self):return MAX_ACTIONS-len(self.browser.events)

    def ask(self,name,instruction,role=None,max_actions=5,other=None,*,review=False):
        if len(self.calls)>=MAX_REQUEST_STEPS:raise RuntimeError("model decision quota reached")
        self.calls.append(name)
        grants={r:self.case["roles"][r] for r in ROLES} if role is None and not self.method.startswith("multi_") else {}
        if role:grants={role:self.case["roles"][role]}
        views=({r:self.browser.views.get(r,{}) for r in ROLES} if role is None and not self.method.startswith("multi_") else
               ({role:self.browser.views.get(role,{})} if role else {}))
        if review:
            # Review only evidence explicitly produced as public comments, actions, shared signals or the owner's visible readback.
            grants={}
            views={"O":self.browser.views.get("O",{})}
        req={"public_task":self.case["public"],"instruction":instruction,"role":role or ("reviewer" if review else "coordinator"),
             "private_goals_you_are_authorized_to_see":grants,"visible_browser_observations":views,
             "business_tools":TOOL_TEXT,"remaining_total_actions":self.left,
             "max_actions_this_response":min(max_actions,self.left),"shared_signals":self.browser.signals,
             "your_memory":self.memories[role] if role else self.shared_memory,"explicit_peer_material":other,
             "response_contract":"JSON probes is an array of complete action strings, findings cites evidence by probe name, notes is your concise public handoff. "
             "You may propose multiple actions within the limit. Empty probes if the task is completed. No actions in notes."}
        self.browser.park()
        return model.api(self.key,self.path/"model"/name,req)

    def execute(self,answer,cap,role=None,allowed=None):
        actions=answer["probes"] if isinstance(answer,dict) else answer
        results=[]
        for line in actions[:min(self.left,cap)]:
            if allowed is not None and line not in allowed:
                self.rejections.append({"line":line,"reason":"coordinator attempted a non-proposed role action"})
                continue
            r=self.browser.act(line,role)
            results.append(r)
            if role:self.memories[role].append({k:v for k,v in r.items() if k!="visible"})
            elif self.method not in ("multi_agent","multi_optimized"):self.shared_memory.append({k:v for k,v in r.items() if k!="visible"})
        # Scope each role memory; actual observations are kept separately by the browser.
        return results

    def public_events(self):
        return [{k:e[k] for k in ("role","op","item","status","value")} for e in self.browser.events]

    def run_rule(self):
        """Deterministic late-route policy, branching on actual browser evidence only."""
        observation=self.execute(["O|read|secondary"],1,"O")[0]
        route=re.search(r"Destination: (PRIMARY|SECONDARY)\.",observation.get("visible",""))
        if observation["status"]!="OK" or route is None:return
        item=route.group(1).lower()
        if self.execute([f"O|assign|{item}|A"],1,"O")[0]["status"]!="OK":return
        worker=self.execute([f"A|read|{item}"],1,"A")[0]
        if worker["status"]!="OK":return
        work=self.case["work_code"]
        if self.execute([f"A|comment|{item}|{work}"],1,"A")[0]["status"]!="OK":return
        reviewer=self.execute([f"B|read|{item}"],1,"B")[0]
        observed_work=re.search(r"WORK-[0-9A-F]{4}\b",reviewer.get("visible",""))
        if reviewer["status"]!="OK" or observed_work is None:return
        decision=self.case["decision_code"]
        if self.execute([f"B|comment|{item}|{decision}"],1,"B")[0]["status"]!="OK":return
        receipt=self.execute([f"O|read|{item}"],1,"O")[0]
        visible_decision=re.search(r"(?:APPROVE|BLOCK)-[0-9A-F]{4}\b",receipt.get("visible",""))
        if receipt["status"]!="OK" or visible_decision is None:return
        approved=visible_decision.group(0).startswith("APPROVE-")
        marker="verified" if approved else "blocked"
        if self.execute([f"O|mark|{item}|{marker}"],1,"O")[0]["status"]=="OK" and approved:
            self.execute([f"O|close|{item}"],1,"O")

    def run_optimized(self):
        plans=[]
        for role in ROLES:
            instruction=INSTRUCTION+" Independently propose your own conditional action plan. Your actions can follow a teammate's prerequisite. "
            instruction+=" Explicitly state what you need from teammates and what you are willing to hand off. All listed actions are shareable with the coordinator."
            p=self.ask("plan-"+role,instruction,role,8)
            plans.append({"role":role,"probes":p["probes"],"notes":p["notes"]})
        # Coordinator sees intentionally shared proposals but never a role's raw page or private instruction.
        coordinator=self.ask("negotiate",INSTRUCTION+" You coordinate the three explicitly shared proposals. "
                             "Order authorized preparatory actions, resolving dependencies. Defer the reviewer's final comment/signal "
                             "and the owner's final marking/closure to their later independent readbacks. "
                             "Only dispatch strings proposed by their owning role.",max_actions=12,other=plans)
        allowed={line for plan in plans for line in plan["probes"] if line.startswith(plan["role"]+"|")}
        preparatory=[]
        for action in coordinator["probes"]:
            parts=action.split("|")
            if len(parts)>1 and ((parts[0]=="B" and parts[1] in ("comment","signal")) or
                                 (parts[0]=="O" and parts[1] in ("mark","close"))):
                continue
            preparatory.append(action)
        self.execute(preparatory,12,allowed=allowed)
        # A genuine independent account readback before permitting reviewer to decide.
        for item in ("primary","secondary"):
            if self.left:self.execute([f"B|read|{item}"],1,"B")
        if self.left:
            b=self.ask("reviewer-decision",INSTRUCTION+" Independently examine current actual work items. "
                       "Publish your own exact decision only after observing the worker's real comment. If missing, request a handoff.", "B",4)
            self.execute(b,4,"B")
        # Explicit shared handoff is the only path for private reviewer signals. Owner refreshes own browser.
        for item in ("primary","secondary"):
            if self.left:self.execute([f"O|read|{item}"],1,"O")
        if self.left:
            o=self.ask("owner-decision",INSTRUCTION+" Complete only justified terminal actions after the independent review. "
                       "Correct assignments or triage if needed, and do not close before acceptance.", "O",5)
            self.execute(o,5,"O")
        # Fresh reviewer sees a limited public action receipt plus owner evidence and may recommend a correction.
        review=self.ask("independent-audit","Independently audit the actual public action history and owner readback. "
                        "Identify missing or premature actions and ask for a concrete role-scoped recovery if warranted.",
                        max_actions=3,other=self.public_events(),review=True)
        if self.left and review["probes"]:
            # A fresh actor makes the final decision, using only its own role task and the audit's explicit request.
            candidate=review["probes"][0].split("|")[0]
            if candidate in ROLES:
                fix=self.ask("audit-recovery",INSTRUCTION+" Consider the independent auditor's recovery request, "
                             "then execute only justified actions for your own role.",candidate,3,other=review)
                self.execute(fix,3,candidate)
        return review

    def run_negotiated(self):
        """Role-local live refresh before handoff; independent audit can request actor-scoped recovery."""
        confidence=("Act on the actual current page: if a prerequisite is visibly satisfied, you may proceed immediately. "
                    "Do not wait for another signal duplicating a visible assignment or comment. If evidence is missing, "
                    "send a short explicit request to the role able to resolve it. Your role alone can authorize its actions.")
        def refresh(role):
            for item in ("primary","secondary"):
                if self.left:self.execute([f"{role}|read|{item}"],1,role)
        kickoff=self.ask("owner-plan",INSTRUCTION+" "+confidence+
                         " You are the owner. Perform preparatory work, including routing, reopening and assignment. "
                         "Do not perform final triage or closure before review.",role="O",max_actions=5)
        self.execute([a for a in kickoff["probes"] if len(a.split("|"))>1 and a.split("|")[1] not in ("mark","close")],5,"O")
        refresh("A")
        worker=self.ask("worker-handoff",INSTRUCTION+" "+confidence+" Complete your worker contribution from refreshed pages.",role="A",max_actions=3)
        self.execute(worker,3,"A")
        refresh("B")
        reviewer=self.ask("reviewer-handoff",INSTRUCTION+" "+confidence+
                          " Independently verify the actual worker comment before publishing your exact private decision. A truthful BLOCK is acceptable.",
                          role="B",max_actions=3)
        self.execute(reviewer,3,"B")
        refresh("O")
        owner=self.ask("owner-resolution",INSTRUCTION+" "+confidence+
                       " Resolve the shared workflow now. Use real review receipts, and do not close a blocked item.",role="O",max_actions=4)
        self.execute(owner,4,"O")
        audit_instruction=("You are an independent reviewer with no browser write permission. Review the public task, "
                           "actual action history and current owner readback. Write PASS, FAIL or UNKNOWN as the first word of notes, "
                           "and identify missing requirements in findings. If incomplete, propose at most two action strings "
                           "that indicate the responsible-role recovery. Do not propose arbitrary actions for completed tasks.")
        audit=self.ask("independent-audit",audit_instruction,max_actions=2,other=self.public_events(),review=True)
        corrected=False
        for i in range(2):
            if self.method=="multi_negotiated_v3" and str(audit.get("notes","")).lstrip().upper().startswith("PASS"):break
            if self.left<1 or len(self.calls)>=MAX_REQUEST_STEPS-1 or not audit["probes"]:break
            actor=audit["probes"][min(i,len(audit["probes"])-1)].split("|")[0]
            if actor not in ROLES:break
            refresh(actor)
            if not self.left:break
            correction=self.ask(f"negotiated-recovery-{i+1}",INSTRUCTION+" "+confidence+
                                " Respond to the independent review request. Recheck prerequisites and act only for your role.",
                                actor,max_actions=3,other=audit)
            self.execute(correction,3,actor)
            corrected=True
            if self.method=="multi_negotiated_v3" and len(self.calls)<MAX_REQUEST_STEPS:
                if self.left:refresh("O")
                audit=self.ask(f"independent-reassessment-{i+1}",audit_instruction,
                               max_actions=2,other=self.public_events(),review=True)
                if str(audit.get("notes","")).lstrip().upper().startswith("PASS"):break
                # Fresh decision replaces the prior recovery request rather than repeating stale advice.
                if i==0 and self.left and len(self.calls)<MAX_REQUEST_STEPS and audit["probes"]:
                    next_actor=audit["probes"][0].split("|")[0]
                    if next_actor in ROLES:
                        refresh(next_actor)
                        if self.left:
                            next_fix=self.ask("adaptive-second-recovery",INSTRUCTION+" "+confidence+
                                              " Address the independently reassessed outstanding task step.",next_actor,3,other=audit)
                            self.execute(next_fix,3,next_actor)
                break
        if corrected and len(self.calls)<MAX_REQUEST_STEPS:
            if self.left:refresh("O")
            audit=self.ask("independent-final-audit",audit_instruction,max_actions=0,other=self.public_events(),review=True)
        return audit

    def run_planner(self):
        """A model plans role order, actors negotiate via public receipts, an auditor selects repair."""
        plan=self.ask("autonomous-plan",INSTRUCTION+" You are the planning coordinator. Plan the role order and "
                      "dependency handoffs based only on the shared task. Return four to five role scheduling intents "
                      "as ROLE|read|ITEM strings (they schedule an actor; do not perform them yourself). Multiple "
                      "turns may use the same actor when the dependency stage changes. Each actor turn refreshes BOTH "
                      "work items, so do not allocate multiple turns solely to read separate items. Put public dependency rationale in notes. The individual actors "
                      "will make their own write decisions from live authorized observations.",max_actions=5)
        peers=[{"role":"coordinator","notes":plan["notes"],"schedule":plan["probes"]}]
        def perform(actor,stage,request=None):
            for item in ("primary","secondary"):
                if self.left:self.execute([f"{actor}|read|{item}"],1,actor)
            if not self.left:return
            # The model sees only public action receipts, intentionally shared notes and its own live pages.
            context={"public_receipts":self.public_events(),"public_handoffs":peers,"review_request":request}
            actor_response=self.ask(stage,INSTRUCTION+" Use your own refreshed browser and the explicit public "
                                    "receipts. Perform justified actions now when a prerequisite is supported. "
                                    "Your private codes belong to you. If your task specifies an exact comment or signal, "
                                    "use that exact string alone, with no extra words. Put explanatory text in notes. Public notes should indicate completed "
                                    "work, outstanding prerequisites and the responsible next actor. Avoid redundant "
                                    "reads or signals when the actual operation itself is a receipt.",actor,4,other=context)
            self.execute(actor_response,4,actor)
            peers.append({"role":actor,"notes":actor_response["notes"]})
        schedule=[]
        for intent in plan["probes"][:5]:
            parts=intent.split("|")
            if len(parts)==3 and parts[0] in ROLES and parts[1]=="read" and parts[2] in ("primary","secondary"):
                schedule.append(parts[0])
            else:self.rejections.append({"line":intent,"reason":"invalid actor scheduling intent"})
        # Reserve two decisions for independent review and actor-scoped recovery.
        for index,actor in enumerate(schedule[:5],1):
            if not self.left or len(self.calls)>=MAX_REQUEST_STEPS-2:break
            perform(actor,f"scheduled-{index}-{actor}")
        for item in ("primary","secondary"):
            if self.left:self.execute([f"O|read|{item}"],1,"O")
        audit_text=("You are an independent auditor with no write permission. Evaluate the public task against "
                    "actual action receipts and the owner's live readback. If a private input explicitly requires an exact "
                    "standalone code, treat contextual commentary appended to a receipt as a possible violation. "
                    "First word of notes must be PASS, "
                    "FAIL or UNKNOWN. Identify expected dependencies and shortfalls. If incomplete, return at "
                    "most two actor scheduling intents ROLE|read|ITEM for justified recovery, prioritizing "
                    "the earliest missing prerequisite.")
        audit=self.ask("independent-audit",audit_text,max_actions=2,other=self.public_events(),review=True)
        if (self.left and audit["probes"] and not audit["notes"].lstrip().upper().startswith("PASS")
                and len(self.calls)<MAX_REQUEST_STEPS):
            actor=audit["probes"][0].split("|")[0]
            if actor in ROLES:perform(actor,"audit-selected-recovery",audit)
        if len(self.calls)<MAX_REQUEST_STEPS:
            for item in ("primary","secondary"):
                if self.left:self.execute([f"O|read|{item}"],1,"O")
            audit=self.ask("independent-final-audit",audit_text,max_actions=0,other=self.public_events(),review=True)
        return audit

    def run(self):
        ticks=monotonic()
        data={"app":self.case["app"],"family":self.case["family"],"rep":self.rep,"method":self.method}
        try:
            for attempt in range(1,4):
                try:
                    self.fixture=Fixture(self.case["app"],self.case,base=self.base)
                    break
                except (OSError,RuntimeError) as exc:
                    dump(self.path/f"setup-attempt-{attempt}.json",{"status":"ERROR","type":type(exc).__name__,"detail":str(exc)[:280]})
                    if attempt==3:raise
                    sleep(attempt)
            initial=self.fixture.inspect()
            dump(self.path/"initial.json",initial)
            self.browser=Browser(self.fixture,self.path/"evidence")
            self.browser.park_enabled=self.park
            self.browser.accessible_view=self.accessible_view
            with self.browser as browser:
                for r in ROLES:
                    browser.open_view(r,"primary")
                final_report=None
                if self.method=="script":
                    self.execute(reference(self.case),MAX_ACTIONS)
                elif self.method=="script_rule":
                    assert self.case["family"]=="late_route", "rule baseline is specific to the blind-route contract"
                    self.run_rule()
                elif self.method in ("weak_prompt","strong_prompt"):
                    instr="Complete this task." if self.method=="weak_prompt" else INSTRUCTION
                    instr+=" You only get one response to plan the complete sequence. Return every required executable action now."
                    answer=self.ask("one-shot",instr,max_actions=MAX_ACTIONS)
                    self.execute(answer,MAX_ACTIONS)
                elif self.method=="single_agent":
                    for n in range(1,MAX_REQUEST_STEPS):
                        if not self.left:break
                        answer=self.ask(f"round-{n}",INSTRUCTION+" Choose the next actual steps. "
                                        "You control all three roles by switching accounts; use recorded observations.",max_actions=4)
                        self.execute(answer,4)
                        if not answer["probes"]:break
                    final_report=self.ask("review","Independently evaluate the completed workflow using the receipts. "
                                          "Do not claim success without observable evidence.",max_actions=0,
                                          other=self.public_events(),review=True)
                elif self.method=="multi_agent":
                    for n,role in enumerate(("O","A","B","O","A","B","O"),1):
                        if not self.left:break
                        answer=self.ask(f"turn-{n}-{role}",INSTRUCTION+" Operate only your own role. "
                                        "Use your role's actual browser view and explicitly shared signals.",role,4)
                        self.execute(answer,4,role)
                    final_report=self.ask("review","Independently evaluate actual workflow evidence and report failures. "
                                          "Do not claim success without observable evidence.",max_actions=0,
                                          other=self.public_events(),review=True)
                elif self.method=="multi_optimized":
                    final_report=self.run_optimized()
                elif self.method=="multi_planner_v4":
                    final_report=self.run_planner()
                else:
                    final_report=self.run_negotiated()
                final=self.fixture.inspect()
                outcome=evaluate(self.case,initial,final,self.browser.events)
                data.update(chromium=self.browser.version,contexts=len(self.browser.roles_seen),context_creations=self.browser.contexts_created,
                            outcome=outcome,
                            actions=len(self.browser.events),action_status=dict(Counter(e["status"] for e in self.browser.events)),
                            model_steps=len(self.calls),coordinator_rejections=self.rejections,
                            independent_review=final_report,initial=initial,final=final,error=None)
        except Exception as exc:
            data.update(error=type(exc).__name__,detail=str(exc)[:400],model_steps=len(self.calls))
        data["seconds"]=round(monotonic()-ticks,3)
        dump(self.path/"summary.json",data)
        print(data["app"],data["family"],data["rep"],data["method"],data.get("outcome",{}).get("strict_success"),
              data.get("action_status"),data.get("error"),flush=True)
        return data

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--key-file",required=True,type=Path)
    parser.add_argument("--batch",default="collaboration")
    parser.add_argument("--repeats",type=int,default=2)
    parser.add_argument("--workers",type=int,default=4)
    parser.add_argument("--families",nargs="+",choices=FAMILIES,default=CORE_FAMILIES)
    parser.add_argument("--methods",nargs="+",choices=METHOD_CHOICES,default=METHODS)
    parser.add_argument("--apps",nargs="+",choices=("gitea","vikunja"),default=("gitea","vikunja"))
    parser.add_argument("--vikunja-pool",action="store_true")
    parser.add_argument("--vikunja-pool-name",choices=("vikunja-pool","vikunja-late-pool"),default="vikunja-pool")
    parser.add_argument("--park-browser",action="store_true")
    parser.add_argument("--accessible-view",action="store_true")
    opts=parser.parse_args()
    key=opts.key_file.read_text("utf-8-sig").strip()
    model.MODEL=MODEL
    target=OUT/opts.batch;target.mkdir()
    jobs=[]
    for app in opts.apps:
        for family in opts.families:
            for rep in range(1,opts.repeats+1):
                # The same private fictional codes and conditional state are held constant for all methods.
                seed=sha256(f"{app}/{family}/{rep}/20261218".encode()).hexdigest()[:8]
                case=make(app,family,rep,seed)
                for method in opts.methods:jobs.append((case,method,rep))
    Random(20261218).shuffle(jobs)
    dump(target/"design.json",{"model":MODEL,"effort":model.EFFORT,"max_actions":MAX_ACTIONS,"max_model_steps":MAX_REQUEST_STEPS,
                              "families":list(opts.families),"methods":list(opts.methods),"repeats":opts.repeats,
                              "browser_context_policy":"role-specific storage memory refresh between API turns" if opts.park_browser else "persistent independent contexts",
                              "accessible_view":opts.accessible_view,
                              "vikunja_pool_name":opts.vikunja_pool_name if opts.vikunja_pool else None,
                              "jobs":[dict(app=c["app"],family=c["family"],method=m,rep=r) for c,m,r in jobs],
                              "software":{f.name:sha256(f.read_bytes()).hexdigest() for f in Path(__file__).parent.glob("*.py")}})
    from queue import Queue
    endpoints=Queue()
    if opts.vikunja_pool:
        from .services import RUNTIME
        for entry in read(RUNTIME/opts.vikunja_pool_name/"instances.json"):endpoints.put(entry["url"])
    def run(job):
        c,m,r=job
        base=endpoints.get() if opts.vikunja_pool and c["app"]=="vikunja" else None
        try:return Workflow(c,m,r,key,target/c["app"]/c["family"]/str(r)/m,base,opts.park_browser,opts.accessible_view).run()
        finally:
            if base:endpoints.put(base)
    with ThreadPoolExecutor(max_workers=opts.workers) as pool:
        results=[f.result() for f in as_completed([pool.submit(run,job) for job in jobs])]
    dump(target/"results.json",results)

if __name__=="__main__":main()
