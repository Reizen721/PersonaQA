"""Evaluate frozen v2 on second independent extension. Unmet expectations are reported as is."""
from pathlib import Path
from unittest.mock import patch
import argparse, hashlib, json
import runner
from first_check import verify
from holdout import Holdout,ITEMS
def main():
    p=argparse.ArgumentParser()
    p.add_argument('--out',type=Path,default=runner.ROOT/'local_run')
    args=p.parse_args()
    verify()
    digest=(runner.ROOT/'results/freeze_v2.sha256').read_text().split()[0]
    if hashlib.sha256((runner.ROOT/'runner.py').read_bytes().replace(b'\r\n',b'\n')).hexdigest()!=digest:
        raise ValueError('v2 has changed')
    args.out.mkdir(exist_ok=True,parents=True)
    with (args.out/'holdout_v2.jsonl').open('w',encoding='utf8') as out, patch.object(runner,'Workshop',Holdout):
        for k,(exp,desc) in ITEMS.items():
            for n in range(1,4):
                d=runner.run(k)
                if n==1: print(k,exp,d['v2'],desc)
                out.write(json.dumps(dict(case=k,description=desc,expect=exp,attempt=n,**d),ensure_ascii=False)+'\n')
if __name__=='__main__':main()
