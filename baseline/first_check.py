"""Run frozen reference implementation against separately authored synthetic cases."""
import argparse, json, hashlib
from pathlib import Path
from unittest.mock import patch
from challenge import ITEMS,Challenge
from lab import ROOT,run_one
def verify():
    for row in (ROOT/'results/freeze_v1.sha256').read_text().splitlines():
        sha,filename=row.split(maxsplit=1)
        data=(ROOT/filename).read_bytes().replace(b'\r\n',b'\n')
        if hashlib.sha256(data).hexdigest()!=sha: raise ValueError('v1 changed: '+filename)
def main():
    p=argparse.ArgumentParser()
    p.add_argument('--out',type=Path,default=ROOT/'local_run')
    args=p.parse_args()
    verify()
    args.out.mkdir(exist_ok=True,parents=True)
    with (args.out/'challenge_v1.jsonl').open('w',encoding='utf8') as f,patch('fixture.Workshop',Challenge):
        for key,(expect,desc) in ITEMS.items():
            for attempt in range(1,4):
                run=run_one(key)
                if attempt==1: print(key,desc,expect,run['judgment']['temporal'])
                f.write(json.dumps(dict(case=key,description=desc,attempt=attempt,expect=expect,**run),ensure_ascii=False)+'\n')
if __name__=='__main__':main()
