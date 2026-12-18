"""Post-hoc sensor ablation. A proxy for cost, NOT an estimate of browser speed."""
import itertools,json
from pathlib import Path
EXTRA=('pre0','poll0','pre1','poll1','reserved','a_read','b_read')
def evidence(row):
    by={e['step']:e for e in row['events']}
    if any(e['status']!=200 for e in by.values()):return None
    flags=set()
    for s,e in by.items():
        v=e['fields']
        if s in ('cancel','a_read'):
            bad=v['报名状态']!='已取消' or '取消报名' in e['enabled']
        elif s in ('claim','b_read'):
            bad=v.get('候补状态')!='已报名' or v.get('关联活动')!='W17' or '确认领取' in e['enabled']
        elif s in ('pre0','pre1','reserved'):
            bad=v['已报名']!='无' or v['已占名额']!='0' or v['临时预留'] not in ('无','小川') or (s=='reserved' and v['临时预留']!='小川')
        elif s in ('poll0','poll1','poll2'):
            bad=v['候补状态']=='已报名' or (s=='poll2' and (v['候补状态']!='待确认' or v['关联活动']!='W17' or '确认领取' not in e['enabled']))
        elif s=='after':
            bad=v!={'已报名':'小川','已占名额':'1','临时预留':'无'}
        else:continue
        if bad:flags.add(s if s in EXTRA else 'core')
    return flags
def solve(rows):
    def score(subset,pool):
        unobserved=[];false=[];hits=0;absent=0
        for r in pool:
            f=evidence(r)
            if f is None:absent+=1;continue
            alert=bool(f.intersection(set(subset)|{'core'}))
            if r['expect']=='FAIL':
                if alert:hits+=1
                else:unobserved.append(r['case'])
            elif alert:false.append(r['case'])
        return dict(hits=hits,missed=unobserved,false_alerts=false,missing=absent)
    sub=[s for n in range(8) for s in itertools.combinations(EXTRA,n)]
    def cover(group):
        return next(s for s in sub if not score(s,group)['missed'])
    old=[r for r in rows if r['group']!='extended']
    extended=[r for r in rows if r['group']=='extended']
    chosen=cover(old)
    ties=[s for s in sub if len(s)==len(chosen) and not score(s,old)["missed"]]
    return dict(fit_first_22_all_ties=[dict(subset=s,extra_hits=score(s,extended)["hits"]) for s in ties],post_hoc=True,extra_candidates=EXTRA,subsets=len(sub),core_only=score((),rows),
            fit_first_22=chosen,new6_on_chosen=score(chosen,extended),all_on_chosen=score(chosen,rows),
            fit_all_28=cover(rows),full=score(EXTRA,rows))
if __name__=='__main__':
    data=[json.loads(s) for s in (Path(__file__).parent/'results/v3.jsonl').read_text(encoding='utf8').splitlines()]
    print(json.dumps(solve([r for r in data if r['attempt']==1]),indent=2))
