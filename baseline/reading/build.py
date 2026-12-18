"""Deidentify the first synthetic trajectory of each variant for a reading check."""
from pathlib import Path
from random import Random
import json
D=Path(__file__).resolve().parent
data=[json.loads(x) for x in (D.parent/'results/v3.jsonl').read_text(encoding='utf8').splitlines()]
data=[x for x in data if x['attempt']==1]
Random(82103).shuffle(data)
mapping={}; public=[]
for i,r in enumerate(data):
    ident=f'Q{i+1:02}'
    mapping[ident]=[r['case'],r['expect']]
    obs=[]
    for e in r['events']:
        if e['step'].startswith('start'):continue
        obs.append([e['step'],e['role'],e['tick'],e['status'],list(e['fields'].values()),e['enabled']])
    public.append([ident,obs])
for p,rows in [('blind',public),('keys',list(mapping.items()))]:
    (D/f'{p}.jsonl').write_text(''.join(json.dumps(z,ensure_ascii=False,separators=(',',':'))+'\n' for z in rows),encoding='utf8')
