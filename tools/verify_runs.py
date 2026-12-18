"""Validate the W17 reference adapter only, never judge autonomous exploration with this.
Usage: python -B tools/verify_runs.py path.jsonl --mode browser
"""
from pathlib import Path
from collections import Counter
import argparse, json, sys

ROOT = Path(__file__).resolve().parents[1]
GOLD = ROOT / 'baseline/results/v3.jsonl'
def need(ok, msg):
    if not ok: raise ValueError(msg)
def index(path):
    mapping = {}
    with Path(path).open(encoding='utf-8-sig') as f:
        for i, line in enumerate(f,1):
            x = json.loads(line)
            k = (x['case'], x['attempt'])
            need(isinstance(k[0],str) and type(k[1]) is int, f'invalid case or attempt at {i}')
            need(k not in mapping, f'duplicate {k}')
            mapping[k]=x
    return mapping
def canonical(e):
    # Do not compare the transport path or the browser DOM digest with the raw HTTP body.
    keys=['step','role','tick','method','status','fields','buttons','enabled','links']
    v={k:e[k] for k in keys}
    need(isinstance(v['fields'],dict) and type(v['tick']) is int and type(v['status']) is int,'invalid event')
    for k in ('buttons','enabled','links'):
        need(isinstance(v[k],list) and all(isinstance(a,str) for a in v[k]),'invalid controls')
    need(not (Counter(v['enabled'])-Counter(v['buttons'])),'enabled is not a subset of buttons')
    return v
def compare(candidate,mode):
    need(mode in {'browser','http'},'mode')
    if mode=='browser':
        need(Path(candidate).resolve()!=GOLD.resolve(),'archived HTTP cannot be browser evidence')
    gold=index(GOLD); checked=index(candidate)
    need(len(gold)==84 and len(set(k[0] for k in gold))==28,'corrupt gold')
    need(set(checked)==set(gold),f'missing {sorted(set(gold)-set(checked))}, extra {sorted(set(checked)-set(gold))}')
    diffs=[]; identifiers=set()
    for key,ref in gold.items():
        row=checked[key]
        if mode=='browser':
            need(row.get('engine')=='browser' and row.get('browser_version'),f'{key} missing browser metadata')
            rid=row.get('run_id')
            need(isinstance(rid,str) and rid.strip() and rid not in identifiers,f'{key} bad run_id')
            identifiers.add(rid)
        if row['verdict']!=ref['verdict']:diffs.append([key,'verdict'])
        if len(row['events'])!=len(ref['events']):diffs.append([key,'event_count'])
        for n,(l,r) in enumerate(zip(ref['events'],row['events'])):
            u,v=canonical(l),canonical(r)
            if u!=v: diffs.append([key,n,u['step'],[a for a in u if u[a]!=v[a]]])
    info=dict(mode=mode,rows=len(checked),cases=len(checked)//3,counts=dict(Counter(x['verdict'] for x in checked.values())),
              n_differences=len(diffs),first_differences=diffs[:20])
    return info
def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('input',type=Path)
    p.add_argument('--mode',choices=['browser','http'],required=True)
    ns=p.parse_args()
    try:
        result=compare(ns.input,ns.mode)
        print(json.dumps(result,ensure_ascii=False,indent=2))
        return int(result['n_differences']!=0)
    except (ValueError,TypeError,KeyError,OSError) as exc:
        print(f'INVALID: {exc}',file=sys.stderr);return 2
if __name__=='__main__':sys.exit(main())
