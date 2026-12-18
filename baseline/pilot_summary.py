"""Local descriptive report, not a confirmatory statistical test."""
import csv,json,statistics,sys
from pathlib import Path
from user_pilot import allocation
def report(folder):
    groups={'explicit':[],'vague':[]}
    for i,arm in enumerate(allocation(),1):
        k=f'P{i:02}'
        f=folder/(k+'.csv')
        if not f.exists():continue
        with f.open(encoding='utf-8-sig') as inp:rows=list(csv.DictReader(inp))
        if (len(rows)<2 or rows[0]['event']!='/home' or rows[-1]['event'] not in {'/stop','/finish'}
            or any(r['slot']!=k or r['arm']!=arm or int(r['step'])!=j for j,r in enumerate(rows,1))):
            raise ValueError('incomplete or inconsistent slot '+k)
        times=[float(r['seconds']) for r in rows]
        if times!=sorted(times):raise ValueError('non-monotone data '+k)
        finished=next((float(r['seconds']) for r in rows if r['claimed']=='1'),None)
        groups['vague' if 'vague' in arm else 'explicit'].append((rows[1]['event']=='/service',finished,arm))
    value={}
    for g,samples in groups.items():
        ts=[t for _,t,_ in samples if t is not None]
        value[g]=dict(n=len(samples),reached_first=sum(first for first,_,_ in samples),completed=len(ts),
                      within_60s=sum(t<=60 for t in ts),median_completed_seconds=statistics.median(ts) if ts else None,
                      reordered=sum('shuffle' in arm for _,_,arm in samples))
    return dict(status='DESCRIPTIVE_ONLY' if any(groups.values()) else 'NO_DATA',groups=value)
if __name__=='__main__':print(json.dumps(report(Path(sys.argv[1] if len(sys.argv)>1 else 'private_study')),indent=2))
