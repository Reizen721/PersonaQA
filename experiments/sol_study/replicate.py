"""Reuse the previous frozen applications, faults and testing contracts with Sol."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import sys
from experiments.project_bench import benchmark as original
from experiments.project_bench import open_flow as flow
from experiments.project_bench.prepare import OUT, write

MODEL="gpt-6.2-sol"

def review(key_file):
    target=OUT/"sol-prompt-review"
    target.mkdir()
    schedule=original.read(OUT/"random-control/plan.json")
    key=key_file.read_text("utf-8-sig").strip()
    def run(item):
        project,variant,rep=item["project"],item["version"],item["rep"]
        observations={}
        for probe in item["selected"]:
            folder="forecast-calibration" if probe=="forecast" else "calibrated"
            r=original.read(OUT/folder/project/variant/probe/"result.json")
            observations[probe]=original.clean(r["observation"])
        request={"product":original.PRODUCTS[project],"prior_observations":observations,
                 "response_contract":"Return probes empty. List findings as probe and symptom, notes as brief text. Use only this supplied evidence."}
        for name,inst in (("weak","Review the observations and find bugs."),("strong",original.STRONG)):
            path=target/project/variant/str(rep)/name
            result=original.api(key,path,dict(instruction=inst,**request))
            write(path/"summary.json",{"project":project,"version":variant,"rep":rep,"method":name,
                                       "selected":item["selected"],"findings":result["findings"]})
            print(project,variant,rep,name,len(result["findings"]),flush=True)
    with ThreadPoolExecutor(max_workers=4) as pool:list(pool.map(run,schedule))

def main():
    p=argparse.ArgumentParser()
    p.add_argument("mode",choices=("matrix","review","flow","extended","replay"))
    p.add_argument("--key-file",type=Path)
    args=p.parse_args()
    original.MODEL=flow.MODEL=MODEL
    if args.mode!="replay" and not args.key_file:p.error("key file required")
    key_args=["--key-file",str(args.key_file)] if args.key_file else []
    if args.mode=="matrix":
        sys.argv=[sys.argv[0],*key_args,"--repeats","2","--batch","sol-experiment"]
        original.main()
    elif args.mode=="review":
        review(args.key_file)
    else:
        suffix={"flow":"sol-open-flow-final","extended":"sol-open-flow-extended","replay":"sol-open-flow-replay"}[args.mode]
        extra={"flow":[],"extended":["--project","PersonalSite","--methods","single_agent","multi_agent","--rounds","12"],
               "replay":["--replay","sol-open-flow-final"]}[args.mode]
        sys.argv=[sys.argv[0],*key_args,"--batch",suffix,"--skewed",*extra]
        flow.main()

if __name__=="__main__":main()
