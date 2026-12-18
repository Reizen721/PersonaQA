"""Post-inspection v3. ALL cases in this file are now known development data.
Run with python -B regression.py; see README for the meaning of the exit status.
"""
import argparse,json,csv
from unittest.mock import patch
from pathlib import Path
from fixture import running,Workshop
from challenge import Challenge,ITEMS as EXTRA
from holdout import Holdout,ITEMS as LATE
import lab
from runner import collect,assess,cases
RULES=lab.getjson('rules_v3.json')['reviewed']
class Parsed(lab.View):
    def __init__(self,raw):
        self.enabled=[];self.disabled=False
        super().__init__(raw)
    def handle_starttag(self,tag,attrs):
        if tag=='button':self.disabled='disabled' in dict(attrs)
        super().handle_starttag(tag,attrs)
    def handle_data(self,data):
        if self.node and self.node[0]=='button' and not self.disabled:self.enabled.append(data)
        super().handle_data(data)
class Reading(lab.Session):
    def visit(self,*a,**kw):
        v=super().visit(*a,**kw)
        self.trace[-1]['enabled']=list(v.enabled)
        return v
def check(ev):
    older=assess(ev)
    if older['v2']!='PASS':return older['v2'],older['detail']
    by={e['step']:e for e in ev}
    for s in RULES['before_claim']:
        o=by.get(s,{}).get('fields',{})
        if not {'临时预留','已占名额','已报名'}<=o.keys():return 'UNKNOWN',s+' 证据不全'
        if o['临时预留'] not in RULES['allowed_holders']:return 'FAIL',s+' 预留给其他人'
        if o['已占名额']!='0' or o['已报名']!='无':return 'FAIL',s+' 提前占用'
    if 'enabled' not in by['poll2']:return 'UNKNOWN','缺少可用按钮证据'
    if '确认领取' not in by['poll2']['enabled']:return 'FAIL','截止时领取操作不可用'
    for s,label in RULES['unavailable_after'].items():
        if 'enabled' not in by.get(s,{}):return 'UNKNOWN',s+' 缺少控件证据'
        if label in by[s]['enabled']:return 'FAIL',s+' 已完成动作仍可用'
    return 'PASS','已知约定均满足'
def replay(k):
    cls=Holdout if k in LATE else Challenge if k in EXTRA else Workshop
    with patch('fixture.Workshop',cls),patch('lab.View',Parsed),running(k) as (base,advance):
        ev=collect(base,advance,Reading)
    verdict,reason=check(ev)
    return dict(verdict=verdict,reason=reason,events=ev)
def main():
    pool=cases()+[('extended',k,*v) for k,v in LATE.items()]
    p=argparse.ArgumentParser()
    p.add_argument('--out',type=Path,default=lab.ROOT/'local_run')
    p.add_argument('--case',choices=[a[1] for a in pool])
    p.add_argument('--repeat',type=int,default=3)
    opt=p.parse_args()
    if opt.repeat<1:p.error('repeat must be positive')
    opt.out.mkdir(exist_ok=True,parents=True)
    rows=[]
    with (opt.out/'v3.jsonl').open('w',encoding='utf8') as out:
        for group,k,exp,desc in pool:
            if opt.case and k!=opt.case:continue
            for attempt in range(1,opt.repeat+1):
                d=replay(k)
                row=dict(group=group,case=k,expect=exp,description=desc,attempt=attempt,verdict=d['verdict'],reason=d['reason'],requests=len(d['events']))
                rows.append(row)
                out.write(json.dumps(dict(**row,events=d['events']),ensure_ascii=False)+'\n')
                if attempt==1: print(k,d['verdict'],d['reason'])
    with (opt.out/'v3.csv').open('w',encoding='utf-8-sig',newline='') as f:
        w=csv.DictWriter(f,fieldnames=rows[0].keys());w.writeheader();w.writerows(rows)
    wrong=sum(r['verdict']!=r['expect'] for r in rows)
    print(len(rows),'runs;',sum(r['requests'] for r in rows),'observations;',wrong,'disagreements')
    if wrong:raise SystemExit(1)
if __name__=='__main__':main()
