"""Reproducible local contract lab. Standard library only. Does NOT call a browser/model."""
from pathlib import Path
import argparse,csv,json,time,hashlib,sys
from http.cookiejar import CookieJar
from html.parser import HTMLParser
from urllib.request import build_opener,ProxyHandler,HTTPCookieProcessor,Request
from urllib.error import HTTPError
from fixture import running
from judge import judge
ROOT=Path(__file__).resolve().parent
def getjson(name):return json.loads((ROOT/'cases'/name).read_text(encoding='utf8'))
SPEC=getjson('contract.json')
class View(HTMLParser):
    def __init__(self,raw):
        super().__init__()
        self.fields={};self.links={};self.buttons={};self.node=None;self.form=None
        self.feed(raw)
    def handle_starttag(self,tag,attrs):
        attrs=dict(attrs)
        if tag=='form':self.form=attrs['action']
        if tag in ('output','button','a'):self.node=(tag,attrs)
    def handle_endtag(self,tag):
        if tag=='form':self.form=None
        if self.node and tag==self.node[0]:self.node=None
    def handle_data(self,data):
        if self.node is None:return
        tag,attrs=self.node
        if tag=='output':self.fields[attrs['aria-label']]=data
        if tag=='a':self.links[data]=attrs['href']
        if tag=='button':self.buttons[data]=self.form

class Session:
    def __init__(self,role,base,trace):
        self.role,self.base,self.trace=role,base,trace
        self.jar=CookieJar()
        self.client=build_opener(ProxyHandler({}),HTTPCookieProcessor(self.jar))
        self.visit('/start/'+role,'start_'+role,-1)
    def visit(self,path,step,tick,method='GET'):
        if not path.startswith('/') or path.startswith('//'):raise ValueError('local fixture only')
        req=Request(self.base+path,data=b'' if method=='POST' else None,method=method)
        try:
            response=self.client.open(req,timeout=4)
        except HTTPError as err:response=err
        with response:
            raw=response.read()
            self.view=View(raw.decode())
            self.trace.append(dict(step=step,tick=tick,role=self.role,path=path,method=method,
                status=response.status,fields=self.view.fields,buttons=list(self.view.buttons),
                links=list(self.view.links),sha256=hashlib.sha256(raw).hexdigest()))
        return self.view
    def press(self,label,step,tick):
        return self.visit(self.view.buttons[label],step,tick,'POST')
def run_one(case,probe=None):
    with running(case) as (base,advance):
        ev=[]
        a,b,o=[Session(r,base,ev) for r in 'ABO']
        if len({next(iter(s.jar)).value for s in (a,b,o)})!=3:raise RuntimeError('sessions not isolated')
        o.visit('/home','before',-1)
        b.visit('/service','waiting',-1)
        a.press('取消报名','cancel',0)
        end=SPEC['deadline_inclusive']
        for t in range(end+1):
            if t:advance()
            if t==end:o.visit('/home','reserved',t)
            if probe is None:
                v=b.visit('/service','poll'+str(t),t)
        if probe is not None:
            menu=b.visit('/home','menu',end)
            if list(menu.links)!=probe['menu']:raise RuntimeError('recorded menu differs')
            v=b.visit(menu.links[probe['choice']],'first_choice',end)
            return {'reached':v.fields==SPEC['role_B_offer'] and SPEC['reference_control'] in v.buttons,'events':ev}
        if v.fields==SPEC['role_B_offer'] and SPEC['reference_control'] in v.buttons:
            b.press(SPEC['reference_control'],'claim',end)
        o.visit('/home','after',end)
        return {'judgment':judge(ev,SPEC),'events':ev}

def main():
    p=argparse.ArgumentParser()
    p.add_argument('--repeat',type=int,default=3)
    p.add_argument('--case')
    p.add_argument('--out',type=Path,default=ROOT/'local_run')
    args=p.parse_args()
    if args.repeat<1:p.error('repeat must be positive')
    args.out.mkdir(exist_ok=True,parents=True)
    with (ROOT/'cases/development.csv').open(encoding='utf8') as f:cases=list(csv.DictReader(f))
    if args.case:cases=[c for c in cases if c['case']==args.case]
    if not cases:p.error('unknown case')
    start=time.monotonic()
    rows=[];seen={};errors=0
    with (args.out/'events.jsonl').open('w',encoding='utf8') as out:
        for c in cases:
            for n in range(1,args.repeat+1):
                run=run_one(c['case'])
                j=run['judgment']
                row=dict(**c,**j,attempt=n,requests=len(run['events']))
                out.write(json.dumps(dict(case=c['case'],attempt=n,**run),ensure_ascii=False)+'\n')
                rows.append(row)
                if seen.setdefault(c['case'],j)!=j or c['expect']!=j['temporal']:errors+=1
    with (args.out/'summary.csv').open('w',encoding='utf-8-sig',newline='') as f:
        w=csv.DictWriter(f,fieldnames=rows[0].keys());w.writeheader();w.writerows(rows)
    counts={}
    for method in ('sender','final','temporal'):
        counts[method]={}
        for group in ('FAIL','PASS','UNKNOWN'):
            labels=[r[method] for r in rows if r['attempt']==1 and r['expect']==group]
            counts[method][group]={x:labels.count(x) for x in ('FAIL','PASS','UNKNOWN')}
    choices=[]
    for obs in getjson('first_choice.json')['observations']:
        if obs['case'] in seen:
            choices.append(dict(**obs,**run_one(obs['case'],obs)))
    meta=dict(python=sys.version.split()[0],seconds=round(time.monotonic()-start,3),n_cases=len(seen),
            executions=len(rows),mismatches_or_drifts=errors,confusion_by_case=counts,
            reference_requests=sum(r['requests'] for r in rows),synthetic_first_choices=len(choices),
            choice_requests=sum(len(c['events']) for c in choices),reached={x['case']:x['reached'] for x in choices})
    for name,value in [('metrics',meta),('choices',choices)]:
        (args.out/(name+'.json')).write_text(json.dumps(value,ensure_ascii=False,indent=2),encoding='utf8')
    print(json.dumps(meta,ensure_ascii=False,indent=2))
    if errors:raise SystemExit(1)
if __name__=='__main__':main()
