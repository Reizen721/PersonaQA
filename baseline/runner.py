"""v2 reference run, HTTP by default; optional Playwright implementation for local use."""
from __future__ import annotations
from pathlib import Path
from contextlib import contextmanager
from unittest.mock import patch
import argparse,json,hashlib,csv
from challenge import ITEMS,Challenge
from fixture import running,Workshop
from lab import SPEC,Session,ROOT
from judge import judge

def assess(events):
    verdict=judge(events,SPEC)
    by={e['step']:e for e in events}
    def result(d,r):return dict(v2=d,detail=r)
    for t in range(SPEC['deadline_inclusive']+1):
        b=by.get('poll'+str(t))
        o=by.get('pre'+str(t)) if t<SPEC['deadline_inclusive'] else by.get('reserved')
        if not b or b['status']!=200 or b['tick']!=t or not {'候补状态','关联活动'}<=b['fields'].keys():
            return result('UNKNOWN','缺少截止前的接收端证据')
        if b['fields']['候补状态']=='已报名':
            return result('FAIL',f'第{t}拍接收人尚未领取却已显示报名')
        if o and o['status']==200 and ('小川' in o['fields'].get('已报名','')):
            return result('FAIL',f'第{t}拍尚未领取却已进入名单')
        if not o or o['status']!=200 or '已报名' not in o['fields']:
            return result('UNKNOWN','缺少组织者时序证据')
    if verdict['temporal']!='PASS':return result(verdict['temporal'],verdict['reason'])
    for step,key in [('a_read','role_A_after'),('b_read','role_B_final')]:
        e=by.get(step)
        if not e or e['status']!=200 or not SPEC[key].keys()<=e['fields'].keys():
            return result('UNKNOWN','领取后复查缺证')
        if not SPEC[key].items()<=e['fields'].items():
            return result('FAIL','领取后复查与回执不符 · '+step)
    return result('PASS','交接、各拍状态与回读符合约定')

def collect(base,advance,actor=Session):
    events=[]
    a,b,o=[actor(role,base,events) for role in 'ABO']
    o.visit('/home','before',-1)
    b.visit('/service','waiting',-1)
    a.press('取消报名','cancel',0)
    end=SPEC['deadline_inclusive']
    for t in range(end+1):
        if t:advance()
        o.visit('/home','pre'+str(t) if t<end else 'reserved',t)
        v=b.visit('/service','poll'+str(t),t)
    if SPEC['role_B_offer'].items()<=v.fields.items() and SPEC['reference_control'] in v.buttons:
        b.press(SPEC['reference_control'],'claim',end)
    o.visit('/home','after',end)
    a.visit('/home','a_read',end)
    b.visit('/service','b_read',end)
    return events

@contextmanager
def browser_factory():
    # Optional. Only navigates the automatically created local toy app.
    from playwright.sync_api import sync_playwright
    with sync_playwright() as pw:
        browser=pw.chromium.launch()
        contexts=[]
        class BrowserSession:
            def __init__(self,role,base,trace):
                self.role,self.base,self.trace=role,base,trace
                context=browser.new_context()
                contexts.append(context)
                self.page=context.new_page()
                self.page.set_default_timeout(4500)
                self.visit('/start/'+role,'start_'+role,-1)
            def record(self,step,tick,resp,method):
                from types import SimpleNamespace
                fields={}
                for e in self.page.locator('output').all():
                    if e.is_visible():fields[e.get_attribute('aria-label')]=e.inner_text()
                buttons=[e.inner_text() for e in self.page.get_by_role('button').all() if e.is_visible()]
                links=[e.inner_text() for e in self.page.get_by_role('link').all() if e.is_visible()]
                self.trace.append(dict(step=step,tick=tick,role=self.role,path=self.page.url[len(self.base):],
                    status=resp.status if resp else 0,fields=fields,buttons=buttons,links=links,method=method,
                    sha256=hashlib.sha256(self.page.content().encode()).hexdigest()))
                return SimpleNamespace(fields=fields,buttons=buttons)
            def visit(self,path,step,tick):
                response=self.page.goto(self.base+path)
                return self.record(step,tick,response,'GET')
            def press(self,label,step,tick):
                with self.page.expect_response(lambda r:r.request.method=='POST' and r.url.startswith(self.base+'/')) as pending:
                    self.page.get_by_role('button',name=label,exact=True).click()
                self.page.wait_for_load_state('load')
                return self.record(step,tick,pending.value,'POST')
        try:yield BrowserSession
        finally:
            for c in contexts:c.close()
            browser.close()

def run(case,engine='http'):
    typ=Challenge if case in ITEMS else Workshop
    with patch('fixture.Workshop',typ),running(case) as (base,advance):
        if engine=='browser':
            with browser_factory() as actor:events=collect(base,advance,actor)
        elif engine=='http':events=collect(base,advance)
        else:raise ValueError(engine)
    return dict(**assess(events),events=events)
def cases():
    with (ROOT/'cases/development.csv').open(encoding='utf8') as f:
        records=[('dev',c['case'],c['expect'],c['description']) for c in csv.DictReader(f)]
    return records+[('challenge',key,*rec) for key,rec in ITEMS.items()]
def main():
    p=argparse.ArgumentParser()
    p.add_argument('--engine',choices=['http','browser'],default='http')
    p.add_argument('--case',choices=[c[1] for c in cases()])
    p.add_argument('--repeat',type=int,default=3)
    p.add_argument('--out',type=Path,default=ROOT/'local_run')
    a=p.parse_args()
    if a.repeat<1:p.error('repeat must be positive')
    a.out.mkdir(exist_ok=True,parents=True)
    rows=[];mismatch=0
    with (a.out/f'v2_{a.engine}.jsonl').open('w',encoding='utf8') as fp:
        for group,key,expect,desc in cases():
            if a.case and key!=a.case:continue
            for attempt in range(1,a.repeat+1):
                r=run(key,a.engine)
                row=dict(group=group,case=key,attempt=attempt,expect=expect,description=desc,v2=r['v2'],detail=r['detail'],requests=len(r['events']))
                fp.write(json.dumps(dict(**row,events=r['events']),ensure_ascii=False)+'\n')
                rows.append(row)
                mismatch+=int(expect!=r['v2'])
                if attempt==1:print(key,r['v2'],r['detail'])
    with (a.out/f'v2_{a.engine}.csv').open('w',newline='',encoding='utf-8-sig') as fp:
        w=csv.DictWriter(fp,fieldnames=rows[0].keys());w.writeheader();w.writerows(rows)
    print(len(rows),'runs;',sum(r['requests'] for r in rows),'observations;',mismatch,'disagreements')
    if mismatch:raise SystemExit(1)
if __name__=='__main__':main()
