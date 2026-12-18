"""Uniform random test selection, fixed seed. A separate budget-matched control."""
from concurrent.futures import ThreadPoolExecutor
from random import Random
from .browser import CATALOG, browser_probe, roots, serve
from .prepare import OUT, write

def main():
    out=OUT/"random-control"
    out.mkdir()
    rng=Random(2026121801)
    schedule=[dict(project=p,version=v,rep=n,method="random",selected=rng.sample(list(CATALOG[p]),8))
              for p,v in roots() for n in (1,2)]
    write(out/"plan.json",schedule)
    servers={k:serve(path) for k,path in roots().items()}
    def run(item):
        project,version,rep=item["project"],item["version"],item["rep"]
        rows={}
        path=out/project/version/str(rep)
        for probe in item["selected"]:
            row=browser_probe(project,servers[project,version][1],probe,path/"evidence"/probe)
            rows[probe]=row["verdict"]
        result=dict(**item,observed=rows,findings=None,error=None)
        write(path/"summary.json",result)
        print(project,version,rep,rows,flush=True)
        return result
    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            results=list(pool.map(run,schedule))
        write(out/"results.json",results)
    finally:
        for server,_ in servers.values():server.shutdown()

if __name__=="__main__":main()
