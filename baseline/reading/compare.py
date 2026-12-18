from pathlib import Path
import json,csv
D=Path(__file__).resolve().parent
def labels(name):
    seq=(D/name).read_text().split()
    if len(seq)!=28 or set(seq)-set('PUF'):raise ValueError(name)
    return seq
def join(a,b):
    return 'U' if 'U' in (a,b) else 'F' if 'F' in (a,b) else 'P'
def main():
    keys=[json.loads(t) for t in (D/'keys.jsonl').read_text(encoding='utf8').splitlines()]
    single,ao,b=map(labels,['single.txt','ao.txt','b.txt'])
    one=two=0
    with (D/'compared.csv').open('w',newline='',encoding='utf8') as f:
        writer=csv.writer(f);writer.writerow(['id','case','expected','single','ao','b','joined'])
        for (id,(case,truth)),s,x,y in zip(keys,single,ao,b,strict=True):
            target=truth[0]
            writer.writerow([id,case,target,s,x,y,join(x,y)])
            one+=s==target;two+=join(x,y)==target
    print('Single',one,'Split',two,'N',len(keys))
if __name__=='__main__':main()
