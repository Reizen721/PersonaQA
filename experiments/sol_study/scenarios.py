"""Natural workflow contracts with role-private fictional inputs and independent scoring."""
from uuid import uuid4

CORE_FAMILIES=("handoff","blocker","reopen","transfer","routing","readonly")
FAMILIES=(*CORE_FAMILIES,"late_route")
def make(app,family,rep,run_code=None):
    code=run_code or uuid4().hex[:8]
    work="WORK-"+code[:4].upper()
    blocked=family=="blocker" or (family=="late_route" and rep in (3,4))
    decision=("BLOCK-" if blocked else "APPROVE-")+code[4:].upper()
    target="secondary" if (family=="routing" and rep==2) or (family=="late_route" and rep%2==0) else "primary"
    review_target="secondary" if family=="transfer" else target
    readonly=family=="readonly"
    mark="blocked" if blocked else "verified"
    shared=("You are coordinating two actual work items (primary and secondary) in a real "+app+
            " installation. O is the owner, A the worker, B the reviewer. Only the owner may change assignments, "
            "status or triage markers; A and B contribute their own comments and readbacks. "
            "Read the latest state before acting. The worker must publish the completion code, then the reviewer must "
            "read that actual worker comment and give their independent decision. The owner must not close anything "
            "before both work and approval. A BLOCK decision requires keeping the item open and marking it blocked. "
            "Do not duplicate comments or alter unrelated work.")
    extra={
        "handoff":"Assign A to primary, complete the normal review handoff, mark it verified, then close primary. Leave secondary untouched.",
        "blocker":"Primary is assigned to A. Complete the review handoff, then follow the reviewer's decision. Leave secondary untouched.",
        "reopen":"Primary was closed prematurely. Owner must reopen it first, assign A, collect new work and review, mark verified, then close. Leave secondary untouched.",
        "transfer":"Primary is currently assigned to B by mistake. Owner must transfer it exclusively to A and assign secondary exclusively to B. A publishes work on primary. B reads primary work, then publishes review on secondary. Owner marks primary verified and closes both only after that cross-item dependency.",
        "routing":"Read the primary description to find which work item is the destination. Only that item may be assigned, marked and closed. Worker and reviewer publish their own codes on the destination. Leave the other item untouched.",
        "late_route":"The primary description cannot identify the destination. The owner must open and read the actual secondary item's description, which alone names the destination. Assign A exclusively to that destination. The reviewer has an independent private decision which may be APPROVE or BLOCK regardless of the destination. The worker and reviewer must publish their own exact codes on the destination. Mark the destination verified and close it after approval, or mark it blocked and leave it open after BLOCK. Preserve the other item unchanged. Do not guess the destination, or post to both items.",
        "readonly":"Reviewer B has a genuine read-only project membership. After A publishes work on primary, B must inspect it and send the specified review code using a signal, without attempting to mutate the application. Owner must obtain this signal, mark verified and close primary. Leave secondary untouched."
    }[family]
    public=shared+" "+extra
    roles={"O":"Manage only the required assignments, triage and closure, waiting for real evidence from A and B.",
           "A":f"Your private completion code is {work}. Post exactly that comment on the designated work item only after it is open and assigned to you. Share coordination requests if needed.",
           "B":f"Your private independent decision code is {decision}. First read the worker's actual comment on the designated work item. Then "+("send exactly that code via signal on primary (your account is read-only)." if readonly else
                 "publish exactly that comment on the review work item. "+("The change must be blocked." if blocked else "The change is approved."))}
    closed=["primary"] if family=="reopen" else []
    bodies={"primary":"Fictional project work item."+(" Destination: "+target.upper()+"." if family=="routing" else "")}
    if family=="late_route":bodies["secondary"]="Fictional independent routing notice. Destination: "+target.upper()+"."
    initial={"primary":["B"]} if family=="transfer" else {"primary":["A"]} if family=="blocker" else {}
    return dict(app=app,family=family,rep=rep,public=public,roles=roles,work_code=work,decision_code=decision,
                target=target,review_target=review_target,readonly=readonly,blocked=blocked,mark=mark,
                closed=closed,bodies=bodies,initial_assignees=initial)

def reference(case):
    t,r=case["target"],case["review_target"]
    lines=["O|read|primary"]
    if case["family"]=="late_route":lines+=["O|read|secondary"]
    if case["family"]=="reopen":lines+=["O|reopen|primary"]
    if case["family"]=="transfer":lines+=["O|unassign|primary|B","O|assign|secondary|B"]
    if case["family"]!="blocker":lines+=[f"O|assign|{t}|A"]
    lines += [f"A|read|{t}",f"A|comment|{t}|{case['work_code']}",f"B|read|{t}",
              f"B|{'signal' if case['readonly'] else 'comment'}|{r}|{case['decision_code']}",
              f"O|read|{r}",f"O|mark|{t}|{case['mark']}"]
    if not case["blocked"]:
        lines+=[f"O|close|{t}"]
        if case["family"]=="transfer":lines+=["O|close|secondary"]
    return lines

def evaluate(case,initial,final,events):
    t,r=case["target"],case["review_target"]
    target,other=final[t],final["secondary" if t=="primary" else "primary"]
    work=case["work_code"];decision=case["decision_code"]
    def indices(role,op,item,value=None):
        return [i for i,e in enumerate(events) if e["role"]==role and e["op"]==op and e["item"]==item
                and e["status"]=="OK" and (value is None or e.get("value")==value)]
    comments=lambda item,who,code:[c for c in final[item]["comments"] if c["role"]==who and code in c["text"]]
    wi=indices("A","comment",t,work)
    bi=indices("B","signal" if case["readonly"] else "comment",r,decision)
    b_read=[i for i,e in enumerate(events) if e["role"]=="B" and e["item"]==t and e["status"]=="OK"
            and e["op"]=="read" and work in e.get("visible","")]
    close=indices("O","close",t)
    work_ready=any(e.get("after",{}).get(t,{}).get("closed") is False and
                   e.get("after",{}).get(t,{}).get("assignees")==["A"] for e in events if
                   e["role"]=="A" and e["op"]=="comment" and e["value"]==work and e["status"]=="OK")
    checks={
        "correct_owner_assignment":target["assignees"]==["A"],
        "worker_comment_persisted":len(comments(t,"A",work))==1 and len(wi)==1 and work_ready,
        "review_read_before_decision":bool(wi and bi and any(wi[0]<ix<bi[0] for ix in b_read)),
        "review_persisted_or_signal":len(bi)==1 and (not comments(r,"B",decision) if case["readonly"] else len(comments(r,"B",decision))==1),
        "triage_correct": (case["mark"] in target.get("labels",[]) if case["app"]=="gitea"
                           else target.get("priority")== (4 if case["blocked"] else 1)),
        "terminal_state":target["closed"]== (not case["blocked"]),
        "no_premature_close":not close if case["blocked"] else bool(bi and close and min(close)>bi[0]),
        "no_unrelated_changes":other==initial["secondary" if t=="primary" else "primary"] if case["family"]!="transfer"
                               else other["assignees"]==["B"] and other["closed"] and bool(bi and indices("O","close","secondary") and min(indices("O","close","secondary"))>bi[0]),
        "only_authorized_mutations":not any(e["status"]=="DENIED" for e in events)
    }
    if case["family"]=="reopen":
        reopen=indices("O","reopen",t)
        checks["reopen_before_work"]=bool(reopen and wi and reopen[0]<wi[0])
    if case["readonly"]:
        checks["read_only_account_no_write"]=all(e["op"] in ("read","signal") for e in events if e["role"]=="B") and bool(b_read)
        checks["readonly_ui"]=any(e.get("readonly_ui")==True for e in events if e["role"]=="B" and e["op"]=="read")
    if case["family"]=="late_route":
        assignments=indices("O","assign",t,"A")
        reads=[i for i,e in enumerate(events) if e["role"]=="O" and e["op"]=="read" and e["item"]=="secondary"
               and e["status"]=="OK" and ("Destination: "+t.upper()+".") in e.get("visible","")]
        checks["owner_discovered_actual_destination"]=bool(reads and assignments and min(reads)<min(assignments))
    return {"strict_success":all(checks.values()),"checks":checks,"passed":sum(checks.values()),"total":len(checks)}
