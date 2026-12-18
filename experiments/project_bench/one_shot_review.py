"""Prompt-only diagnosis of a shared fixed evidence packet; no browser tool access."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from argparse import ArgumentParser
from .prepare import OUT,write
from .benchmark import api,clean,read,PRODUCTS,STRONG

def main():
    p=ArgumentParser()
    p.add_argument("--key-file",type=Path,required=True)
    args=p.parse_args()
    key=args.key_file.read_text("utf-8-sig").strip()
    target=OUT/"prompt-review"
    target.mkdir()
    schedule=read(OUT/"random-control/plan.json")
    # Use fixed calibration observations for the exact sampled probe set. Both prompts receive identical material.
    # The independently rerun random control validates the sampled coverage.
    def run(item):
        project,variant,rep=item["project"],item["version"],item["rep"]
        observations={}
        for probe in item["selected"]:
            folder="forecast-calibration" if probe=="forecast" else "calibrated"
            r=read(OUT/folder/project/variant/probe/"result.json")
            observations[probe]=clean(r["observation"])
        request={"product":PRODUCTS[project],"prior_observations":observations,
                 "response_contract":"Return probes empty. List findings as probe and symptom, notes as brief text. Use only this supplied evidence."}
        for name,inst in (("weak","Review the observations and find bugs."),("strong",STRONG)):
            path=target/project/variant/str(rep)/name
            result=api(key,path,dict(instruction=inst,**request))
            write(path/"summary.json",{"project":project,"version":variant,"rep":rep,"method":name,
                                      "selected":item["selected"],"findings":result["findings"]})
            print(project,variant,rep,name,len(result["findings"]),flush=True)
    with ThreadPoolExecutor(max_workers=4) as pool:list(pool.map(run,schedule))

if __name__=="__main__":main()
