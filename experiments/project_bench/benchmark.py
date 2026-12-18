"""Run fixed, one-shot prompted, single-agent and coordinated agent QA comparisons."""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from hashlib import sha256
from http.client import HTTPSConnection
from pathlib import Path
from random import Random
from threading import BoundedSemaphore
from time import monotonic, sleep
from urllib.parse import urlsplit
import argparse
import base64
import json
import re
import traceback

from .browser import CATALOG, SMOKE, browser_probe, roots, serve
from .prepare import OUT, ROOT, write

MODEL="gpt-6.3-astra"
EFFORT="high"
METHODS=("script","weak_prompt","strong_prompt","single_agent","multi_agent")
PROBE_LIMIT=8
TOOL_SLOTS=BoundedSemaphore(4)
API_SLOTS=BoundedSemaphore(8)
SCHEMA={"type":"object","additionalProperties":False,"required":["probes","findings","notes"],
        "properties":{"probes":{"type":"array","items":{"type":"string"}},
          "findings":{"type":"array","items":{"type":"object","additionalProperties":False,
                      "required":["probe","symptom"],"properties":{"probe":{"type":"string"},"symptom":{"type":"string"}}}},
          "notes":{"type":"string"}}}
PRODUCTS={
    "ZenAnalysis":"Standalone data-analysis workbench. Supports importing CSV/TSV/JSON/Excel, cleaning, charts, statistical models and downloadable reports. Users expect correct numerical results and a usable export.",
    "PersonalSite":"Personal publishing website. Visitors discover articles through the home page, archives, categories, tags, local search, and mobile navigation. Browser preferences should survive reload."
}
WEAK="Test this project. Choose useful checks from the available browser tools."
STRONG=("Act as an experienced software QA investigator. Seek evidence of functional defects, not just smoke coverage. "
        "Prioritize meaningful user workflows, data integrity, edge conditions, state persistence, navigation and outputs. "
        "Compare concrete observations with the ordinary user-visible contract. Distinguish a product failure from an automation error, "
        "and never claim a verified problem without evidence. Use diverse checks and avoid redundant executions. "
        "Return concise, reproducible findings that identify the exact action and observed mismatch.")

def read(path):
    return json.loads(path.read_bytes())

def clean(value):
    """Remove varying local host/port from evidence sent to controllers."""
    if isinstance(value,str):
        return re.sub(r"http://127\.0\.0\.1:\d+","http://local.test",value)[:4500]
    if isinstance(value,list):return [clean(x) for x in value]
    if isinstance(value,dict):return {k:clean(v) for k,v in value.items()}
    return value

def json_bytes(value):
    return json.dumps(value,ensure_ascii=False,separators=(",",":"),allow_nan=False).encode()

def api(key,folder,request,screen=None):
    folder.mkdir(parents=True)
    content=[{"type":"input_text","text":json.dumps(request,ensure_ascii=False)}]
    if screen:
        content.append({"type":"input_image","image_url":"data:image/png;base64,"+
                        base64.b64encode(screen.read_bytes()).decode(),"detail":"high"})
    body={"model":MODEL,"reasoning":{"effort":EFFORT},"store":False,
          "input":[{"role":"user","content":content}],"max_output_tokens":10000,
          "text":{"format":{"type":"json_schema","name":"qa_decision","strict":True,"schema":SCHEMA}}}
    write(folder/"request.json",request)
    if screen:write(folder/"image.json",{"sha256":sha256(screen.read_bytes()).hexdigest(),"kind":"initial public page"})
    for attempt in range(1,4):
        tick=monotonic()
        rec={"attempt":attempt,"model_requested":MODEL,"effort":EFFORT}
        try:
            with API_SLOTS:
                conn=HTTPSConnection("api.openai.com",timeout=160)
                try:
                    conn.request("POST","/v1/responses",body=json_bytes(body),
                                 headers={"Authorization":"Bearer "+key,"Content-Type":"application/json"})
                    r=conn.getresponse()
                    obj=json.loads(r.read())
                    rec.update(http_status=r.status,response_model=obj.get("model"),usage=obj.get("usage"),
                               response_status=obj.get("status"))
                finally:conn.close()
            if rec["http_status"]!=200:
                rec.update(status="HTTP_ERROR",error_code=obj.get("error",{}).get("code"))
                raise RuntimeError("response error")
            text="".join(c["text"] for item in obj.get("output",[]) if item["type"]=="message"
                         for c in item.get("content",[]) if c["type"]=="output_text")
            result=json.loads(text)
            if obj.get("status")!="completed" or set(result)!=set(SCHEMA["required"]):
                rec.update(status="INCOMPLETE")
                raise RuntimeError("invalid response")
            rec.update(status="OK",response=result)
        except Exception as exc:
            rec.setdefault("status",type(exc).__name__)
        rec["elapsed_ms"]=round((monotonic()-tick)*1000)
        write(folder/f"attempt-{attempt}.json",rec)
        if rec["status"]=="OK":return rec["response"]
        if rec.get("http_status") in (400,401,403,404):break
        sleep(attempt*2)
    raise RuntimeError("no usable response; see attempt logs")

class Session:
    def __init__(self,project,variant,method,rep,url,key,path,initial):
        self.project,self.variant,self.method,self.rep=project,variant,method,rep
        self.url,self.key,self.path,self.initial=url,key,path,initial
        self.calls=[]
        self.records={}
        self.attempted=set()
        self.rejected=[]
        self.path.mkdir(parents=True)

    @property
    def remaining(self):return PROBE_LIMIT-len(self.attempted)

    def ask(self,name,prompt,allow,quota,*,observations=None,other=None,final=False,image=False):
        question={"instruction":prompt,"product":PRODUCTS[self.project],
                  "initial_observation":clean(self.initial["observation"]),
                  "tools":{p:CATALOG[self.project][p] for p in allow},
                  "maximum_new_tools":quota,"prior_observations":observations or {},
                  "other_role_summary":other,
                  "response_contract":("Return JSON probes (tool names only, at most maximum_new_tools), findings "
                                       "(array of probe and symptom), notes. "
                                       "Only use existing tool names. Report findings only if supported by observations. "
                                       "Tools are browser workflows. Fresh user context for each probe. "
                                       "A final response must have probes empty." if final else
                                       "Return JSON probes (tool names only, at most maximum_new_tools), findings "
                                       "(array of probe and symptom), notes. Only use existing tool names. "
                                       "Do not report unobserved problems as verified. Tools are browser workflows with "
                                       "fresh user context for each probe.")}
        self.calls.append(name)
        screenshot=OUT/"calibrated"/self.project/self.variant/("overview" if self.project=="ZenAnalysis" else "home")/"page.png"
        return api(self.key,self.path/"model"/name,question,screenshot if image else None)

    def execute(self,probes,cap=None):
        cap=self.remaining if cap is None else min(self.remaining,cap)
        submitted=[]
        for probe in probes:
            if probe not in CATALOG[self.project] or probe in self.attempted or len(submitted)>=cap:
                self.rejected.append(probe)
                continue
            self.attempted.add(probe)
            submitted.append(probe)
        for probe in submitted:
            with TOOL_SLOTS:
                r=browser_probe(self.project,self.url,probe,self.path/"evidence"/probe)
            self.records[probe]=r
        return {p:clean(self.records[p]["observation"]) for p in submitted}

    def observations(self):
        return {p:clean(r["observation"]) for p,r in self.records.items()}

    def available(self):
        return [p for p in CATALOG[self.project] if p not in self.attempted]

    def run(self):
        tick=monotonic()
        final=None;error=None
        try:
            if self.method=="script":
                self.execute(SMOKE[self.project])
            elif self.method in ("weak_prompt","strong_prompt"):
                prompt=WEAK if self.method=="weak_prompt" else STRONG
                plan=self.ask("plan",prompt,self.available(),self.remaining,image=True)
                self.execute(plan["probes"])
            elif self.method=="single_agent":
                for i,quota in enumerate((3,3,PROBE_LIMIT)):
                    answer=self.ask(f"round-{i+1}",STRONG,self.available(),min(quota,self.remaining),
                                    observations=self.observations(),image=(i==0))
                    self.execute(answer["probes"],quota)
                final=self.ask("final",STRONG+" Consolidate the independently observed defects into a final evidence-based report.",
                               [],0,observations=self.observations(),final=True)
            else:
                if self.project=="ZenAnalysis":
                    roles=("Data analyst persona: emphasize data inputs, cleaning and quantitative validity.",
                           "Report consumer persona: emphasize output fidelity, usability and end-to-end delivery.")
                else:
                    roles=("Returning reader persona: emphasize article discovery, search and internal navigation.",
                           "First-time mobile visitor persona: emphasize accessibility, display, responsiveness and preferences.")
                # Agents receive the same initial page and tools, but no private messages or results from one another.
                with ThreadPoolExecutor(max_workers=2) as pool:
                    futures=[pool.submit(self.ask,f"specialist-{i+1}",STRONG+" "+role,self.available(),3,image=True)
                             for i,role in enumerate(roles)]
                    plans=[f.result() for f in futures]
                for i,plan in enumerate(plans):
                    self.execute(plan["probes"],3)
                coordinator=self.ask("coordinator",STRONG+" You coordinate two independent specialists. "
                                     "Review their plans and observations. Select additional tests to fill evidence gaps.",
                                     self.available(),self.remaining,observations=self.observations(),
                                     other=[{"role":role,"plan":plan} for role,plan in zip(roles,plans)])
                self.execute(coordinator["probes"])
                final=self.ask("reviewer",STRONG+" Independently audit the captured observations. "
                               "Identify only reproducible user-facing defects. Peer hypotheses are not evidence.",
                               [],0,observations=self.observations(),final=True)
        except Exception as exc:
            error=type(exc).__name__
            write(self.path/"error.json",{"type":error,"message":str(exc)[:300]})
        result={"project":self.project,"version":self.variant,"method":self.method,"rep":self.rep,
                "wall_seconds":round(monotonic()-tick,3),"selected":list(self.records),"rejected":self.rejected,
                "observed":{p:r["verdict"] for p,r in self.records.items()},
                "findings":final["findings"] if final is not None else None,
                "api_steps":self.calls,"error":error}
        write(self.path/"summary.json",result)
        print(self.project,self.variant,self.method,self.rep,len(self.records),result["observed"],error,flush=True)
        return result

def main():
    ap=argparse.ArgumentParser()
    ap.add_argument("--key-file",type=Path,required=True)
    ap.add_argument("--repeats",type=int,default=2)
    ap.add_argument("--batch",default="experiment")
    args=ap.parse_args()
    key=args.key_file.read_text("utf-8-sig").strip()
    assert key.startswith("sk-")
    target=OUT/args.batch;target.mkdir()
    jobs=[(p,v,m,rep) for p,v in roots() for m in METHODS for rep in range(1,args.repeats+1)]
    Random(20261218).shuffle(jobs)
    write(target/"design.json",{"model":MODEL,"effort":EFFORT,"methods":list(METHODS),"max_probes":PROBE_LIMIT,
                               "modeled_arms":"All same model, same menus, same initial snapshot. Weak/strong one call, agents four.",
                               "jobs":[list(j) for j in jobs],"catalog":CATALOG,
                               "browser_code_sha256":sha256((Path(__file__).parent/"browser.py").read_bytes()).hexdigest(),
                               "runner_sha256":sha256(Path(__file__).read_bytes()).hexdigest()})
    servers={k:serve(path) for k,path in roots().items()}
    try:
        def run(job):
            p,v,m,rep=job
            initial=read(OUT/"calibrated"/p/v/("overview" if p=="ZenAnalysis" else "home")/"result.json")
            return Session(p,v,m,rep,servers[p,v][1],key,target/p/v/m/str(rep),initial).run()
        with ThreadPoolExecutor(max_workers=8) as pool:
            results=[f.result() for f in as_completed([pool.submit(run,j) for j in jobs])]
        write(target/"results.json",results)
    finally:
        for s,url in servers.values():s.shutdown()

if __name__=="__main__":main()
