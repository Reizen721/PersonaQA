"""Disposable local self-check. Does not install packages, run a browser or call a model."""
from pathlib import Path
import hashlib,sys,os,subprocess,tempfile,shutil,json,re,platform
ROOT=Path(__file__).resolve().parents[1]
BASE=ROOT/'baseline'
def sha(path):return hashlib.sha256(path.read_bytes()).hexdigest()
def verify():
    manifest=BASE/'SHA256SUMS'
    if sha(manifest)!='e21637b439be8115389df8321dc59844d6a0932aaae71b651e380095af55da66':raise SystemExit('baseline manifest mismatch')
    paths={'SHA256SUMS'}
    for r in manifest.read_text(encoding='utf8').splitlines():
        expected,name=r.split(maxsplit=1);p=BASE/name
        if p.is_symlink() or not p.is_file() or sha(p)!=expected:raise SystemExit('baseline mismatch: '+name)
        paths.add(name)
    if len(paths)!=64:raise SystemExit('baseline length mismatch')
    return paths
def call(path,args,suite=None):
    line=[sys.executable,'-B',*args]
    env={**os.environ,'PYTHONUTF8':'1','PYTHONIOENCODING':'utf-8','PYTHONDONTWRITEBYTECODE':'1'}
    r=subprocess.run(line,cwd=path,env=env,capture_output=True,timeout=150,encoding='utf8')
    log=r.stdout+r.stderr
    if r.returncode or (suite is not None and (f'Ran {suite} tests' not in log or not re.search(r'^OK$',log,re.M))):
        raise SystemExit('FAILED '+' '.join(args)+'\n'+log[-3500:])
    print('OK  '+' '.join(map(str,args[:5]))+('  ['+str(suite)+' tests]' if suite else ''))
    return r.stdout
def main():
    if sys.version_info<(3,10):raise SystemExit('Requires Python >=3.10')
    files=verify()
    with tempfile.TemporaryDirectory(prefix='pqa_') as td:
        work=Path(td)/'copy'
        for name in files:
            p=work/name
            p.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(BASE/name,p)
        call(work,['-m','unittest','discover','-v'],13)
        call(work,['-m','unittest','discover','-s','validation','-v'],7)
        call(ROOT,['-m','unittest','discover','-s','checks','-v'],7)
        call(work,['regression.py','--out','local_run'])
        data=json.loads(call(ROOT,['tools/verify_runs.py',str(work/'local_run'/'v3.jsonl'),'--mode','http']))
        if data['counts']!={'FAIL':51,'PASS':30,'UNKNOWN':3} or data['n_differences']!=0:raise SystemExit('gold disagreement')
        formal=json.loads(call(work,['validation/score.py']))
        if any(formal[k]['status']!='NO_DATA' for k in ['qa','ux']):raise SystemExit('empty study is not empty')
    verify()
    print(json.dumps(dict(status='BASELINE_OK',python=platform.python_version(),snapshot=len(files),
        legacy_tests=20,handoff_tests=7,**data,browser='NOT_RUN',model='NOT_RUN',formal='NO_DATA'),indent=2))
if __name__=='__main__':main()
