"""End-to-end user tasks with low-level browser actions; no prewritten test probes for models."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import urlsplit
from time import monotonic
import argparse
import json
from playwright.sync_api import sync_playwright
from .browser import roots,serve,settle,option
from .prepare import OUT,write
from .benchmark import api,clean,read,MODEL,EFFORT,STRONG

TASKS={
    "ZenAnalysis":("You are an analyst using this Chinese web app. Import the supplied fictional CSV "
     "(id,amount: 1,3; 2,7; 3,missing; 4,11). Impute the missing amount with the median, "
     "download the resulting JSON and a standalone HTML report titled Research QA 42. "
     "Verify that the exported rows and report refer to the submitted data."),
    "PersonalSite":("You are a reader. Use the site's search to find ZenAnalysis and open the result. "
     "Follow its project category, verify it lists the article, change the theme and reload to confirm "
     "the preference, then use the mobile navigation menu to open the About page.")
}
ACTIONS=("You can choose arbitrary sequences of these browser actions (strings separated by |). "
         "click|visible exact text, css|visible CSS selector, fill|placeholder|value, select|form label|option text, "
         "upload (only the provided CSV; upload area must be on screen), download|button text, "
         "goto|local relative path, reload, back, scroll|integer pixels, resize|390 or 1360, "
         "press|Escape or Enter or Tab, wait. No arbitrary code or external browsing. "
         "Selectors may be chosen from visible page information. Each action executes in the actual browser. "
         "Use the probes array for action strings, findings for any confirmed mismatch, notes for a handoff.")
SCRIPT={
 "ZenAnalysis":["click|数据管理","upload","select|缺失值处理|中位数填充","click|执行清洗",
                "download|导出数据","click|报告生成","fill|输入报告标题|Research QA 42","download|导出网页"],
 "PersonalSite":["css|#search-button > .search","fill|检索篇章与关键词...|ZenAnalysis","wait",
                 "css|#local-search-results li a","css|a[href='/categories/projects/']","scroll|850",
                 "css|#rightside-config","css|#darkmode","reload","resize|390","css|#toggle-menu",
                 "css|#sidebar-menus a[href='/about/']"]
}
METHODS=("script","weak_prompt","strong_prompt","single_agent","multi_agent")
MAX_ACTIONS=20
MAX_ROUNDS=5
CSV="id,amount\n1,3\n2,7\n3,\n4,11\n"
LAST_AMOUNT=11
SKEWED=False

def snapshot(page):
    data=page.evaluate("""()=>{
        let nodes=[...document.querySelectorAll('a,button,input,[role=button],[role=menuitem],[role=combobox],[role=option],.n-menu-item-content,#search-button>.search,#toggle-menu,.n-base-selection')].filter(x=>!!(x.offsetWidth||x.offsetHeight||x.getClientRects().length));
        return {title:document.title,theme:document.documentElement.getAttribute('data-theme'),
                path:location.pathname+location.hash,viewport:innerWidth,text:document.body.innerText.slice(0,4800),
                controls:nodes.slice(0,70).map(x=>({tag:x.tagName,text:(x.innerText||x.getAttribute('title')||'').trim().slice(0,110),
                id:x.id||null,placeholder:x.getAttribute('placeholder'),href:x.getAttribute('href'),class:(typeof x.className==='string'?x.className:'').slice(0,90)}))};
    }""")
    return clean(data)

class Flow:
    def __init__(self,page,url,project,method,path,key):
        self.page,self.url,self.project,self.method,self.path,self.key=page,url,project,method,path,key
        self.path.mkdir(parents=True)
        self.actions=[]
        self.files=[]
        self.milestones={}
        self.search_positive=False
        self.theme=None
        self.known_theme=None

    def capture(self):
        idx=len(self.actions)
        image=self.path/f"page-{idx:02d}.png"
        if not image.exists():self.page.screenshot(path=str(image),animations="disabled",timeout=6000)
        return snapshot(self.page),image

    def act(self,line):
        if len(self.actions)>=MAX_ACTIONS:return
        page=self.page
        command,*args=line.split("|")
        previous=snapshot(page)
        menu_open=page.locator("#sidebar-menus.open").count()>0
        result={"action":line,"before":previous["path"]}
        try:
            if command=="click" and len(args)==1:
                target=page.get_by_text(args[0],exact=True).filter(visible=True).first
                result["target"]=self.target(target)
                target.click(timeout=3500)
            elif command=="css" and len(args)==1 and len(args[0])<=250:
                target=page.locator(args[0]).filter(visible=True).first
                result["target"]=self.target(target)
                target.click(timeout=3500)
            elif command=="fill" and len(args)==2:
                page.get_by_placeholder(args[0],exact=True).filter(visible=True).first.fill(args[1],timeout=3500)
            elif command=="select" and len(args)==2:
                option(page,*args)
            elif command=="upload" and self.project=="ZenAnalysis":
                page.locator('input[type="file"]').set_input_files({"name":"qa-open.csv","mimeType":"text/csv","buffer":CSV.encode()},timeout=4000)
            elif command=="download" and len(args)==1:
                with page.expect_download(timeout=5000) as d:
                    page.get_by_role("button",name=args[0],exact=True).click(timeout=3500)
                item=d.value
                name=f"download-{len(self.files)+1}"+Path(item.suggested_filename).suffix
                payload=self.path/name
                item.save_as(payload)
                details={"file":name,"bytes":payload.stat().st_size}
                if payload.suffix==".json":
                    rows=json.loads(payload.read_bytes())
                    details["rows"]=rows
                    if rows==[{"id":1,"amount":3},{"id":2,"amount":7},{"id":3,"amount":7},{"id":4,"amount":LAST_AMOUNT}]:
                        self.milestones["cleaned_export"]=True
                if payload.suffix==".html":
                    # Verify the exported title and the actual dataset marker.
                    text=payload.read_text("utf8")
                    details["title_correct"]="<title>Research QA 42 - ZenAnalysis</title>" in text
                    details["dataset_present"]="qa-open" in text
                    if details["title_correct"]:self.milestones["report_title"]=True
                    if details["title_correct"] and details["dataset_present"]:self.milestones["report_data"]=True
                self.files.append(details)
                result["download"]=details
            elif command=="goto" and len(args)==1 and args[0].startswith("/") and not args[0].startswith("//") and ".." not in args[0]:
                page.goto(self.url+args[0],wait_until="load",timeout=9000)
            elif command=="reload":page.reload(wait_until="load",timeout=9000)
            elif command=="back":page.go_back(wait_until="load",timeout=9000)
            elif command=="scroll" and len(args)==1:page.mouse.wheel(0,max(-2500,min(2500,int(args[0]))))
            elif command=="resize" and args in (["390"],["1360"]):page.set_viewport_size({"width":int(args[0]),"height":844})
            elif command=="press" and args in (["Escape"],["Enter"],["Tab"]):page.keyboard.press(args[0])
            elif command=="wait":pass
            else:raise ValueError("unrecognized action")
            settle(page,650 if self.project=="PersonalSite" else 350)
            result["status"]="OK"
        except Exception as e:
            result.update(status="ERROR",reason=type(e).__name__,detail=str(e).split("Call log:")[0][:180])
        after=snapshot(page)
        result.update(after=after["path"],title=after["title"],theme=after["theme"])
        if self.project=="ZenAnalysis":
            if "qa-open (CSV)" in after["text"] and "4 行" in after["text"]:
                self.milestones["imported"]=True
        else:
            if command=="fill" and args and "ZenAnalysis" in args[-1]:
                self.search_positive=page.locator("#local-search-results li a").count()>0
            if result.get("target",{}).get("search_result") and after["path"].startswith("/posts/project-zenanalysis/"):
                self.milestones["search_landing"]=True
            if after["path"].startswith("/categories/projects/") and "ZenAnalysis" in after["text"]:
                self.milestones["category"]=True
            if previous["theme"]!=after["theme"] and command in ("click","css"):
                self.theme=after["theme"]
            if command=="reload" and self.theme and self.theme==after["theme"]:
                self.milestones["theme_persisted"]=True
            if after["viewport"]==390 and after["path"].startswith("/about/") and menu_open and result.get("target",{}).get("sidebar"):
                self.milestones["mobile_about"]=True
        self.actions.append(result)
        write(self.path/f"action-{len(self.actions):02d}.json",dict(result,observation=after))
        image=self.path/f"page-{len(self.actions):02d}.png"
        try:page.screenshot(path=str(image),animations="disabled",timeout=4000)
        except Exception:pass

    def think(self,name,instruction,memory,quota):
        snap,image=self.capture()
        request={"task":TASKS[self.project],"instruction":instruction,"browser_actions":ACTIONS,
                 "maximum_actions_this_turn":quota,"remaining_total":MAX_ACTIONS-len(self.actions),
                 "current_page":snap,"allowed_fixture_csv":CSV if self.project=="ZenAnalysis" else None,
                 "your_prior_context":memory}
        return api(self.key,self.path/"model"/name,request,image)

    @staticmethod
    def target(locator):
        return locator.evaluate("""e=>({tag:e.tagName,text:(e.innerText||'').slice(0,160),href:e.getAttribute('href'),
            search_result:!!e.closest('#local-search-results'),sidebar:!!e.closest('#sidebar-menus')})""",timeout=3500)

    def execute(self,lines,cap):
        for line in lines[:min(cap,MAX_ACTIONS-len(self.actions))]:
            self.act(line)

    def run(self,replay=None):
        start=monotonic();error=None
        self.page.goto(self.url+"/",wait_until="load",timeout=15000)
        settle(self.page,400)
        try:
            if replay is not None:self.execute(replay,MAX_ACTIONS)
            elif self.method=="script":self.execute(SCRIPT[self.project],MAX_ACTIONS)
            elif self.method in ("weak_prompt","strong_prompt"):
                prompt=("Complete this task." if self.method=="weak_prompt" else STRONG+
                        " Plan all necessary actions in order. Use the visible controls and robust selectors.")
                if SKEWED:
                    prompt+=" You have only this one API response. After it the harness executes your entire sequence without further feedback. Return all necessary executable actions now, including reasonable guesses for later controls. Do not put remaining steps only in notes."
                result=self.think("plan",prompt,[],MAX_ACTIONS)
                self.execute(result["probes"],MAX_ACTIONS)
            else:
                memories={};handoff={}
                roles=("analyst","recipient") if self.project=="ZenAnalysis" else ("reader","mobile-visitor")
                for turn in range(MAX_ROUNDS):
                    if len(self.actions)>=MAX_ACTIONS:break
                    role="single"
                    if self.method=="multi_agent":role=roles[0] if turn<2 else roles[1]
                    instruction=STRONG+" Complete the task through browser actions. Inspect relevant results, recover from errors and finish remaining steps."
                    if role!="single":
                        subsystem={"analyst":"Import, clean and export the data; pass the user's workspace to the reporting role.",
                                   "recipient":"Act as reporting recipient. Make sure data and report are complete; continue from the actual browser state.",
                                   "reader":"Find the article using search, open it and explore its project category.",
                                   "mobile-visitor":"Verify theme persistence and mobile navigation; finish unmet task steps."}[role]
                        instruction+=" Your assigned role: "+subsystem
                    memory=memories.setdefault(role,[])
                    if role!="single" and turn==2:memory.append({"handoff":handoff})
                    answer=self.think(f"turn-{turn+1}-{role}",instruction,memory,min(4,MAX_ACTIONS-len(self.actions)))
                    before=len(self.actions)
                    self.execute(answer["probes"],4)
                    memory.append({"decision":answer,"action_results":self.actions[before:],"downloads":self.files})
                    if turn==1:handoff={"completed_actions":[r["action"] for r in self.actions if r["status"]=="OK"],
                                        "downloads":self.files,"notes":answer["notes"]}
                    if not answer["probes"]:break
        except Exception as e:
            error=type(e).__name__
            write(self.path/"error.json",{"error":error,"detail":str(e)[:300]})
        value={"project":self.project,"method":self.method,"milestones":self.milestones,"actions":len(self.actions),
               "action_errors":sum(r["status"]!="OK" for r in self.actions),"downloads":self.files,
               "wall_seconds":round(monotonic()-start,3),"error":error}
        write(self.path/"summary.json",value)
        print(self.project,self.method,value["milestones"],value["action_errors"],error,flush=True)
        return value

def main():
    global CSV,LAST_AMOUNT,SKEWED,MAX_ROUNDS
    p=argparse.ArgumentParser();p.add_argument("--key-file",type=Path)
    p.add_argument("--batch",default="open-flow")
    p.add_argument("--skewed",action="store_true")
    p.add_argument("--replay",help="Existing open flow batch, rerun recorded actions without inference")
    p.add_argument("--project",choices=tuple(TASKS))
    p.add_argument("--methods",nargs="+",choices=METHODS)
    p.add_argument("--rounds",type=int,default=5)
    args=p.parse_args()
    if not 1<=args.rounds<=20:p.error("--rounds must be between 1 and 20")
    MAX_ROUNDS=args.rounds
    if args.skewed:
        CSV="id,amount\n1,3\n2,7\n3,\n4,20\n"
        LAST_AMOUNT=20
        TASKS["ZenAnalysis"]=TASKS["ZenAnalysis"].replace("4,11","4,20")
        SKEWED=True
    if not args.replay and not args.key_file:p.error("online runs require --key-file")
    key=args.key_file.read_text("utf-8-sig").strip() if args.key_file else None
    out=OUT/args.batch;out.mkdir()
    projects=(args.project,) if args.project else tuple(TASKS)
    methods=args.methods or METHODS
    write(out/"design.json",{"tasks":{p:TASKS[p] for p in projects},"methods":methods,"model":MODEL,"effort":EFFORT,"max_actions":MAX_ACTIONS,
                             "max_adaptive_rounds":MAX_ROUNDS,"role_handoff":"shared user workspace, separate role memory","skewed_fixture":SKEWED,
                             "replayed_batch":args.replay})
    servers={p:serve(path) for (p,v),path in roots().items() if v=="original"}
    cdn=read(OUT/"cdn/manifest.json")
    def run(job):
        project,method=job;url=servers[project][1]
        with sync_playwright() as pw:
            b=pw.chromium.launch()
            c=b.new_context(viewport={"width":1360,"height":844},accept_downloads=True,service_workers="block",reduced_motion="reduce")
            def route(r):
                u=r.request.url
                if u.startswith((url+"/","data:","blob:")):r.continue_()
                elif project=="PersonalSite" and u in cdn and "file" in cdn[u]:
                    a=cdn[u];r.fulfill(status=200,body=(OUT/"cdn"/a["file"]).read_bytes(),content_type=a["content_type"],
                                         headers={"Access-Control-Allow-Origin":"*"})
                else:r.abort()
            c.route("**/*",route)
            replay=None
            if args.replay:
                prior=OUT/args.replay/project/method
                prior_result=read(prior/"summary.json")
                replay=[read(f)["action"] for f in sorted(prior.glob("action-*.json"))]
                assert len(replay)==prior_result["actions"]
            try:return Flow(c.new_page(),url,project,method,out/project/method,key).run(replay)
            finally:b.close()
    try:
        with ThreadPoolExecutor(max_workers=4) as pool:results=list(pool.map(run,[(p,m) for p in projects for m in methods]))
        write(out/"results.json",results)
    finally:
        for s,_ in servers.values():s.shutdown()

if __name__=="__main__":main()
