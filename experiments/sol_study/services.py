"""Launch hash-verified native collaboration applications on loopback only."""
from pathlib import Path
from urllib.request import Request,urlopen
from urllib.error import HTTPError
from uuid import uuid4
import argparse, base64, hashlib, json, os, socket, subprocess, time

ROOT=Path(__file__).resolve().parents[2]
OUT=ROOT/"artifacts/sol-study"
BIN=OUT/"binaries"
RUNTIME=OUT/"runtime"
CREATE_NO_WINDOW=getattr(subprocess,"CREATE_NO_WINDOW",0)

def dump(path,data):
    path.parent.mkdir(parents=True,exist_ok=True)
    with path.open("x",encoding="utf8") as f:json.dump(data,f,ensure_ascii=False,indent=2)

def read(path):return json.loads(path.read_bytes())

def port():
    with socket.socket() as s:
        s.bind(("127.0.0.1",0))
        return s.getsockname()[1]

def req(url,method="GET",data=None,auth=None,expected=None):
    headers={"Content-Type":"application/json","Accept":"application/json"}
    if auth:
        headers["Authorization"]=auth
    r=Request(url,data=json.dumps(data).encode() if data is not None else None,headers=headers,method=method)
    try:
        with urlopen(r,timeout=20) as response:
            status,body=response.status,response.read()
    except HTTPError as exc:
        status,body=exc.code,exc.read()
    try:obj=json.loads(body) if body else None
    except ValueError:obj={"non_json":True}
    if expected is not None and status not in expected:raise RuntimeError(f"{method} {url.split('127.0.0.1')[-1]} -> {status}: {str(obj)[:350]}")
    return status,obj

def basic(user,password):return "Basic "+base64.b64encode(f"{user}:{password}".encode()).decode()
def bare_env():return {k:v for k,v in os.environ.items() if not any(w in k.upper() for w in ("TOKEN","SECRET","API_KEY","PASSWORD"))}
def wait(url,proc):
    for _ in range(120):
        if proc.poll() is not None:raise RuntimeError(f"service process stopped with {proc.returncode}")
        try:
            if req(url)[0]==200:return
        except (OSError,RuntimeError):pass
        time.sleep(.4)
    raise RuntimeError("service health check timed out")

def start():
    release=read(BIN/"releases.json")
    for asset in release:
        file=BIN/(asset["name"]+".exe")
        with file.open("rb") as f:assert hashlib.file_digest(f,"sha256").hexdigest()==asset["executable_sha256"]
    RUNTIME.mkdir()
    gp,vp=port(),port()
    gbase,vbase=f"http://127.0.0.1:{gp}",f"http://127.0.0.1:{vp}"
    gpath=RUNTIME/"gitea";vpath=RUNTIME/"vikunja";gpath.mkdir();vpath.mkdir()
    appini=gpath/"app.ini"
    appini.write_text(f"""APP_NAME = PersonaQA Local
RUN_MODE = prod
WORK_PATH = {gpath.as_posix()}
[database]
DB_TYPE = sqlite3
PATH = {(gpath/'gitea.db').as_posix()}
[repository]
ROOT = {(gpath/'repos').as_posix()}
[server]
HTTP_ADDR = 127.0.0.1
HTTP_PORT = {gp}
ROOT_URL = {gbase}/
DISABLE_SSH = true
SSH_CREATE_AUTHORIZED_KEYS_FILE = false
SSH_ROOT_PATH = {(gpath/'isolated-home'/'.ssh').as_posix()}
OFFLINE_MODE = true
APP_DATA_PATH = {(gpath/'data').as_posix()}
[security]
INSTALL_LOCK = true
SECRET_KEY = {uuid4().hex}
[service]
DISABLE_REGISTRATION = true
REQUIRE_SIGNIN_VIEW = true
ENABLE_BASIC_AUTHENTICATION = true
[log]
MODE = console
LEVEL = Warn
[mailer]
ENABLED = false
""",encoding="utf8")
    home=gpath/"isolated-home";home.mkdir();(home/".ssh").mkdir()
    env=bare_env()|{"HOME":str(home),"USERPROFILE":str(home),"HOMEDRIVE":home.drive,"HOMEPATH":str(home)[len(home.drive):]}
    glog=(gpath/"service.txt").open("wb")
    gcmd=[str(BIN/"gitea.exe"),"--work-path",str(gpath),"--config",str(appini),"web"]
    gproc=subprocess.Popen(gcmd,env=env,cwd=gpath,stdout=glog,stderr=subprocess.STDOUT,creationflags=CREATE_NO_WINDOW)
    glog.close()
    try:
        wait(gbase+"/user/login",gproc)
        password="QaLocal-"+uuid4().hex+"!"
        cmd=gcmd[:-1]+["admin","user","create","--username","localadmin","--password",password,
                        "--email","localadmin@example.invalid","--admin","--must-change-password=false"]
        r=subprocess.run(cmd,env=env,cwd=gpath,capture_output=True,creationflags=CREATE_NO_WINDOW,timeout=30)
        if r.returncode:raise RuntimeError("gitea admin creation failed")
        req(gbase+"/api/v1/user",auth=basic("localadmin",password),expected={200})
        vhome=vpath/"isolated-home";vhome.mkdir()
        venv=bare_env()|{"HOME":str(vhome),"USERPROFILE":str(vhome),"HOMEDRIVE":vhome.drive,"HOMEPATH":str(vhome)[len(vhome.drive):],
                  "VIKUNJA_SERVICE_INTERFACE":f"127.0.0.1:{vp}",
                  "VIKUNJA_SERVICE_PUBLICURL":vbase+"/","VIKUNJA_SERVICE_SECRET":uuid4().hex,
                  "VIKUNJA_DATABASE_TYPE":"sqlite","VIKUNJA_DATABASE_PATH":str(vpath/"vikunja.db"),
                  "VIKUNJA_SERVICE_ENABLEREGISTRATION":"true","VIKUNJA_MAILER_ENABLED":"false",
                  "VIKUNJA_RATELIMIT_NOAUTHLIMIT":"2000","VIKUNJA_RATELIMIT_TOKENREFRESHLIMIT":"2000",
                  "VIKUNJA_FILES_BASEPATH":str(vpath/"files")}
        vlog=(vpath/"service.txt").open("wb")
        vproc=subprocess.Popen([str(BIN/"vikunja.exe"),"web"],env=venv,cwd=vpath,stdout=vlog,
                               stderr=subprocess.STDOUT,creationflags=CREATE_NO_WINDOW)
        vlog.close()
        try:
            wait(vbase+"/api/v1/info",vproc)
        except Exception:
            vproc.terminate();raise
        dump(RUNTIME/"local-private.json",{"gitea":{"url":gbase,"pid":gproc.pid,"admin_password":password},
                                           "vikunja":{"url":vbase,"pid":vproc.pid}})
        dump(OUT/"services.json",{"gitea":{"url":gbase,"version":req(gbase+"/api/v1/version",auth=basic("localadmin",password))[1]},
                                 "vikunja":{"url":vbase,"version":req(vbase+"/api/v1/info")[1].get("version")},
                                 "local_only":True,"release_digests":release})
        print("Both native services ready",gbase,vbase)
    except Exception:
        gproc.terminate();raise

def restart_vikunja():
    private=read(RUNTIME/"local-private.json")
    # The old service is stopped by the invoking parent after checking its executable path.
    vpath=RUNTIME/"vikunja-batch";vpath.mkdir()
    vp=port();vbase=f"http://127.0.0.1:{vp}"
    vhome=vpath/"isolated-home";vhome.mkdir()
    env=bare_env()|{"HOME":str(vhome),"USERPROFILE":str(vhome),"HOMEDRIVE":vhome.drive,"HOMEPATH":str(vhome)[len(vhome.drive):],
         "VIKUNJA_SERVICE_INTERFACE":f"127.0.0.1:{vp}","VIKUNJA_SERVICE_PUBLICURL":vbase+"/",
         "VIKUNJA_SERVICE_SECRET":uuid4().hex,"VIKUNJA_DATABASE_TYPE":"sqlite",
         "VIKUNJA_DATABASE_PATH":str(vpath/"vikunja.db"),"VIKUNJA_SERVICE_ENABLEREGISTRATION":"true",
         "VIKUNJA_MAILER_ENABLED":"false","VIKUNJA_RATELIMIT_NOAUTHLIMIT":"2000",
         "VIKUNJA_RATELIMIT_TOKENREFRESHLIMIT":"2000","VIKUNJA_FILES_BASEPATH":str(vpath/"files")}
    with (vpath/"service.txt").open("wb") as log:
        proc=subprocess.Popen([str(BIN/"vikunja.exe"),"web"],env=env,cwd=vpath,stdout=log,stderr=subprocess.STDOUT,
                              creationflags=CREATE_NO_WINDOW)
    try:wait(vbase+"/api/v1/info",proc)
    except Exception:proc.terminate();raise
    (RUNTIME/"local-private.json").rename(RUNTIME/"local-private-initial.json")
    private["vikunja"]={"url":vbase,"pid":proc.pid}
    dump(RUNTIME/"local-private.json",private)
    dump(OUT/"services-v2.json",{"vikunja":{"url":vbase,"version":req(vbase+"/api/v1/info")[1].get("version")},
         "noauth_requests_per_minute":2000,"tokenrefresh_requests_per_minute":2000,
         "localhost_only":True,"reason":"local synthetic accounts share one IP; unrelated auth rate quota"})
    print("fresh Vikunja ready",vbase)

def vikunja_pool(count,pool_name="vikunja-pool"):
    """One native SQLite server per worker, avoiding concurrent provisioning write contention."""
    pooldir=RUNTIME/pool_name;pooldir.mkdir(exist_ok=True)
    manifest=pooldir/"instances.json"
    entries=read(manifest) if manifest.exists() else []
    for index in range(len(entries),count):
        vpath=pooldir/str(index+1);vpath.mkdir()
        vhome=vpath/"isolated-home";vhome.mkdir()
        vp=port();vbase=f"http://127.0.0.1:{vp}"
        env=bare_env()|{"HOME":str(vhome),"USERPROFILE":str(vhome),"HOMEDRIVE":vhome.drive,
             "HOMEPATH":str(vhome)[len(vhome.drive):],"VIKUNJA_SERVICE_INTERFACE":f"127.0.0.1:{vp}",
             "VIKUNJA_SERVICE_PUBLICURL":vbase+"/","VIKUNJA_SERVICE_SECRET":uuid4().hex,
             "VIKUNJA_DATABASE_TYPE":"sqlite","VIKUNJA_DATABASE_PATH":str(vpath/"vikunja.db"),
             "VIKUNJA_SERVICE_ENABLEREGISTRATION":"true","VIKUNJA_MAILER_ENABLED":"false",
             "VIKUNJA_RATELIMIT_NOAUTHLIMIT":"2000","VIKUNJA_RATELIMIT_TOKENREFRESHLIMIT":"2000",
             "VIKUNJA_FILES_BASEPATH":str(vpath/"files"),"VIKUNJA_LOG_HTTP":"off"}
        with (vpath/"service.txt").open("wb") as log:
            proc=subprocess.Popen([str(BIN/"vikunja.exe"),"web"],env=env,cwd=vpath,stdout=log,stderr=subprocess.STDOUT,
                                  creationflags=CREATE_NO_WINDOW)
        try:wait(vbase+"/api/v1/info",proc)
        except Exception:proc.terminate();raise
        entries.append({"url":vbase,"pid":proc.pid,"version":req(vbase+"/api/v1/info")[1].get("version")})
        print("instance ready",index+1,vbase,flush=True)
    if manifest.exists():
        manifest.rename(pooldir/"instances-initial.json")
    dump(manifest,entries)
    report=OUT/("vikunja-pool-expanded.json" if pool_name=="vikunja-pool" and (OUT/"vikunja-pool.json").exists() else f"{pool_name}.json")
    dump(report,{"instances":len(entries),"versions":sorted({x["version"] for x in entries}),
         "sqlite_per_worker":True,"local_only":True,"noauth_requests_per_minute":2000})

if __name__=="__main__":
    parser=argparse.ArgumentParser();parser.add_argument("mode",choices=("start","restart-vikunja","vikunja-pool"))
    parser.add_argument("--count",type=int,default=3)
    parser.add_argument("--pool-name",choices=("vikunja-pool","vikunja-late-pool"),default="vikunja-pool")
    opts=parser.parse_args()
    if opts.mode=="start":start()
    elif opts.mode=="restart-vikunja":restart_vikunja()
    else:vikunja_pool(opts.count,opts.pool_name)
