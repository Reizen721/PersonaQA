"""Stage public source and build a Windows x64 workbench preview."""
from hashlib import sha256, file_digest
from pathlib import Path
from runpy import run_path
from tempfile import TemporaryDirectory
from urllib.request import Request, urlopen
from zipfile import ZipFile, ZIP_DEFLATED
import argparse
import json
import os
import platform
import re
import shutil
import subprocess
import sys

ROOT=Path(__file__).resolve().parents[1]
VERSION="0.3.0rc6"
PYTHON_VERSION="3.12.10"
PYTHON_EMBED_SHA256="4acbed6dd1c744b0376e3b1cf57ce906f9dc9e95e68824584c8099a63025a3c3"
PYTHON_EMBED_URL=f"https://www.python.org/ftp/python/{PYTHON_VERSION}/python-{PYTHON_VERSION}-embed-amd64.zip"
PLAYWRIGHT_VERSION="1.66.0"
GREENLET_VERSION="3.5.6"
PREVIEW_BATCHES=("generations-sol-final","generation-probes-sol-final","generation-probes-sol-retry")


def sha(path):
    with path.open("rb") as stream:
        return file_digest(stream,"sha256").hexdigest()


def documentation_paths(root):
    """Keep published guides and their language-matched assets together."""
    names = [
        "README.md", "README.zh-CN.md", "README.zh-TW.md",
        "docs/WORKBENCH.md", "docs/GENERATION_RESULTS.md",
        "docs/PREVIEW_RC6_REVIEW.md",
        "docs/workbench.png", "docs/workbench-preview.png",
        "docs/workbench-comparison.png", "docs/workflow.csv",
        "docs/probe.csv", "docs/generation-summary.json",
    ]
    for stem in ("QUICKSTART_RC5", "USER_GUIDE"):
        names.extend(f"docs/{stem}{suffix}.md" for suffix in ("", ".zh-CN", ".zh-TW"))
    paths = [Path(name) for name in names if (root / name).is_file()]
    for language in ("en", "zh-CN", "zh-TW"):
        folder = root / "docs" / "assets" / language
        paths.extend(path.relative_to(root) for path in sorted(folder.glob("*"))
                     if path.is_file() and path.suffix in (".png", ".svg"))
    examples = root / "docs" / "examples"
    paths.extend(path.relative_to(root) for path in sorted(examples.glob("*"))
                 if path.is_file() and path.suffix in (".json", ".md"))
    return paths


def stage_source(target):
    target.mkdir(parents=True)
    verify=run_path(str(ROOT/"tools/preflight.py"))["verify"]
    relative=[Path("baseline")/n for n in verify()]
    for folder,exts in (("personaqa",{".py",".html",".css",".js"}),
                        ("experiments/project_bench",{".py",".json"}),
                        ("experiments/sol_study",{".py",".mjs"}),
                        ("contracts",{".json"})):
        relative.extend(p.relative_to(ROOT) for p in (ROOT/folder).rglob("*")
                        if p.is_file() and p.suffix in exts and "__pycache__" not in p.parts and "_snapshot" not in p.parts)
    relative.extend(Path(n) for n in (
        "README.md","pyproject.toml","setup.py","MANIFEST.in",".gitignore",".gitattributes",
        "requirements-browser.lock","tools/preflight.py","tools/verify_runs.py","tools/build_workbench_release.py",
        "checks/test_comparator.py","tests/__init__.py","tests/test_workbench.py"))
    relative.extend(documentation_paths(ROOT))
    relative.extend(Path(n) for n in ("tools/verify_preview_bundle.py","tests/test_preview_config.py",
                                    "tests/test_preview_model_config.py","tests/test_workbench_model_provider.py",
                                    "tests/test_project_workbench.py","tests/test_workbench_workflow_route.py",
                                    "tests/test_project_workflow.py","tests/test_workflow_demo.py",
                                    ".github/workflows/preview-release.yml") if (ROOT/n).is_file())
    relative.extend(p.relative_to(ROOT) for p in (ROOT/"tests").glob("*progress*.py"))
    relative.extend(p.relative_to(ROOT) for p in (ROOT/"docs/preview-comparisons").rglob("*.json") if p.is_file())
    for path in sorted(set(relative)):
        source=ROOT/path
        if not source.is_file():
            if path.name=="GENERATION_RESULTS.md":continue
            raise FileNotFoundError(source)
        if source.is_symlink():raise ValueError(f"unexpected symbolic link: {path}")
        out=target/path
        out.parent.mkdir(parents=True,exist_ok=True)
        shutil.copyfile(source,out)
    # Only the new package checkout gets the next release version.
    project=target/"pyproject.toml"
    content,count=re.subn(r'(?m)^version\s*=\s*"[^"]+"$',f'version = "{VERSION}"',project.read_text("utf-8"))
    if count!=1:raise RuntimeError("unexpected package version declaration")
    project.write_text(content,encoding="utf-8")
    init=target/"personaqa/__init__.py"
    content,count=re.subn(r'(?m)^__version__\s*=\s*"[^"]+"$',f'__version__ = "{VERSION}"',init.read_text("utf-8"))
    if count!=1:raise RuntimeError("unexpected runtime version declaration")
    init.write_text(content,encoding="utf-8")
    snapshot_comparisons(target)
    # A positive allowlist plus credential scan. The research fixtures are fictional.
    pattern=re.compile(rb'(?:sk-[A-Za-z0-9_-]{30,}|gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{30,}|-----BEGIN [A-Z ]+PRIVATE KEY-----)')
    for path in target.rglob("*"):
        if path.is_file() and pattern.search(path.read_bytes()):
            raise RuntimeError(f"credential-like value in staged release: {path.relative_to(target)}")
    return target


def snapshot_comparisons(target):
    """Package only actual public, per-run summary fields from validated batches."""
    base=ROOT/"artifacts/project-benchmark"
    out=target/"docs/preview-comparisons"
    fields=("project","version","method","rep","strict","milestones","observed","wall_seconds")
    for name in PREVIEW_BATCHES:
        source=base/name
        destination=out/name
        if destination.is_dir() or not (source/"results.json").is_file():
            continue
        rows=json.loads((source/"results.json").read_text("utf-8"))
        design=json.loads((source/"design.json").read_text("utf-8"))
        selected=[{**{key:row[key] for key in fields if key in row},
                   "error":bool(row.get("error"))} for row in rows]
        planned={"jobs":design.get("jobs",[]),"model":design.get("model")}
        if "probe_budget" in design:planned["probe_budget"]=design["probe_budget"]
        destination.mkdir(parents=True)
        (destination/"design.json").write_text(json.dumps(planned,ensure_ascii=False),encoding="utf-8")
        (destination/"results.json").write_text(json.dumps(selected,ensure_ascii=False),encoding="utf-8")


PORTABLE_LAUNCHER=r"""@echo off
setlocal
cd /d "%~dp0"
if errorlevel 1 goto failed
set "PLAYWRIGHT_BROWSERS_PATH=%~dp0browsers"
set "PYTHONUTF8=1"
set "PYTHONDONTWRITEBYTECODE=1"
if not exist "runtime\python.exe" goto incomplete
if not exist "browsers\chromium_headless_shell-1259\chrome-headless-shell-win64\chrome-headless-shell.exe" goto incomplete
"runtime\python.exe" -X utf8 -B -m personaqa.workbench %*
if errorlevel 1 goto failed
exit /b 0
:incomplete
echo The preview is incomplete. Extract the entire portable ZIP into a local folder.
:failed
echo PersonaQA could not start. See docs\WORKBENCH.md and the error above.
pause
exit /b 1
"""


LAUNCHER=r"""@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  call :createenv
  if errorlevel 1 goto failed
)
".venv\Scripts\python.exe" -m pip install --no-index --find-links wheels --require-hashes -r requirements.txt
if errorlevel 1 goto failed
".venv\Scripts\personaqa.exe" doctor --json
if errorlevel 1 (
  ".venv\Scripts\python.exe" -m playwright install chromium --only-shell
  if errorlevel 1 goto failed
)
".venv\Scripts\python.exe" -m personaqa.workbench %*
exit /b %errorlevel%
:createenv
where py >nul 2>nul
if not errorlevel 1 (
  py -3.12 -m venv .venv
  if not errorlevel 1 exit /b 0
  py -3.11 -m venv .venv
  if not errorlevel 1 exit /b 0
)
for %%P in ("%LOCALAPPDATA%\Programs\Python\Python312\python.exe" "%LOCALAPPDATA%\Programs\Python\Python311\python.exe" "%ProgramFiles%\Python312\python.exe" "%ProgramFiles%\Python311\python.exe") do (
  if exist "%%~P" (
    "%%~P" -m venv .venv
    if not errorlevel 1 exit /b 0
  )
)
python -c "import sys; raise SystemExit(0 if sys.version_info[:2] in ((3,11),(3,12)) else 1)" >nul 2>nul
if not errorlevel 1 (
  python -m venv .venv
  if not errorlevel 1 exit /b 0
)
echo Install Python 3.11 or 3.12 x64 from python.org first.
exit /b 1
:failed
echo PersonaQA setup failed. See the printed error.
pause
exit /b 1
"""


def bundle(source,dist,dependencies=None,*,portable=False,python_embed=None,browsers=None):
    dist.mkdir(parents=True,exist_ok=True)
    subprocess.run([sys.executable,"-m","pip","wheel","--no-deps","--no-build-isolation",
                    "--wheel-dir",str(dist),str(source)],check=True,timeout=180)
    product=dist/f"personaqa-{VERSION}-py3-none-any.whl"
    if not product.is_file():raise RuntimeError("workbench wheel not built")
    pack_bundle(source,dist,dependencies,product,portable=portable,python_embed=python_embed,browsers=browsers)


def dependency_wheels(folder,dependencies,portable):
    """Resolve only the pinned Windows x64 dependency wheels."""
    names=[f"playwright-{PLAYWRIGHT_VERSION}-py3-none-win_amd64.whl",
           f"greenlet-{GREENLET_VERSION}-cp312-cp312-win_amd64.whl"]
    if not portable:names.append(f"greenlet-{GREENLET_VERSION}-cp311-cp311-win_amd64.whl")
    if dependencies is not None:
        with ZipFile(dependencies) as previous:
            for name in names:
                (folder/name).write_bytes(previous.read("wheels/"+name))
    else:
        for abi in (("312",) if portable else ("312","311")):
            subprocess.run([sys.executable,"-m","pip","download","--only-binary=:all:",
                            "--no-deps","--platform","win_amd64","--python-version",abi,
                            "--implementation","cp","--abi","cp"+abi,
                            "--dest",str(folder),f"playwright=={PLAYWRIGHT_VERSION}",
                            f"greenlet=={GREENLET_VERSION}"],check=True,timeout=180)
    paths=[folder/name for name in names]
    if not all(path.is_file() for path in paths):raise RuntimeError("missing pinned dependency wheels")
    return paths


def wheel_requirements(product,deps):
    groups={f"playwright=={PLAYWRIGHT_VERSION}":[],f"greenlet=={GREENLET_VERSION}":[]}
    for path in deps:
        name=path.name.split("-",1)[0]
        version=PLAYWRIGHT_VERSION if name=="playwright" else GREENLET_VERSION
        groups[f"{name}=={version}"].append(sha(path))
    version=product.name.split("-")[1]
    requirements=f"personaqa=={version} --hash=sha256:{sha(product)}\n"
    for name,digests in groups.items():
        requirements+=name+"".join(" --hash=sha256:"+d for d in digests)+"\n"
    return requirements


def python_archive(folder,provided):
    archive=provided or folder/f"python-{PYTHON_VERSION}-embed-amd64.zip"
    if provided is None:
        with urlopen(Request(PYTHON_EMBED_URL,headers={"User-Agent":"PersonaQA-preview-builder"}),timeout=60) as response:
            with archive.open("xb") as stream:shutil.copyfileobj(response,stream)
    if sha(archive)!=PYTHON_EMBED_SHA256:
        raise RuntimeError("Embedded Python archive does not match the official pinned download")
    return archive


def install_runtime(root,python_embed,product,deps,requirements):
    runtime=root/"runtime"
    runtime.mkdir(parents=True)
    with ZipFile(python_embed) as source:
        source.extractall(runtime)
    (runtime/"python312._pth").write_text("python312.zip\n.\nLib/site-packages\nimport site\n",encoding="utf-8")
    wheels=root/"wheels"
    wheels.mkdir()
    for path in [product,*deps]:shutil.copyfile(path,wheels/path.name)
    req=root/"requirements.txt"
    req.write_text(requirements,encoding="utf-8")
    target=runtime/"Lib/site-packages"
    subprocess.run([sys.executable,"-m","pip","install","--no-index","--find-links",str(wheels),
                    "--require-hashes","--no-deps","--no-compile","--target",str(target),
                    "-r",str(req)],env=browser_environment(root/"browsers"),check=True,timeout=180)
    return runtime


def browser_environment(browsers):
    env={**os.environ,"PLAYWRIGHT_BROWSERS_PATH":str(browsers),"PYTHONUTF8":"1",
         "PYTHONDONTWRITEBYTECODE":"1"}
    env.pop("OPENAI_API_KEY",None)
    return env


def install_browsers(root,runtime,provided):
    browsers=root/"browsers"
    browsers.mkdir()
    manifest=json.loads((runtime/"Lib/site-packages/playwright/driver/package/browsers.json").read_text("utf-8"))
    required={"chromium-headless-shell","ffmpeg","winldd"}
    directories=[(r["name"].replace("-","_")+"-"+r["revision"]) for r in manifest["browsers"] if r["name"] in required]
    if len(directories)!=len(required):raise RuntimeError("Unexpected browser revision manifest")
    if provided is None:
        subprocess.run([str(runtime/"python.exe"),"-X","utf8","-B","-m","playwright",
                        "install","chromium","--only-shell"],env=browser_environment(browsers),
                       check=True,timeout=600)
    else:
        for name in directories:
            src=provided/name
            if not src.is_dir():raise FileNotFoundError(src)
            if any(p.is_symlink() for p in src.rglob("*")):
                raise ValueError(f"unexpected symbolic link in browser distribution: {src}")
            shutil.copytree(src,browsers/name,ignore=shutil.ignore_patterns("*.log","*.tmp"))
    for name in directories:
        if not (browsers/name/"INSTALLATION_COMPLETE").is_file():
            raise RuntimeError(f"Incomplete Playwright browser distribution: {name}")
    return browsers,directories


def add_docs(output,source):
    for document in documentation_paths(source):
        output.write(source/document,document.as_posix())
    for folder in (source/"docs/preview-comparisons").glob("*"):
        for name in ("design.json","results.json"):
            document=folder/name
            if folder.name in PREVIEW_BATCHES and document.is_file():
                output.write(document,f"artifacts/project-benchmark/{folder.name}/{name}")


def add_tree(output,root,folder):
    for path in sorted(folder.rglob("*")):
        relative=path.relative_to(root)
        # Target installation generates host-specific command wrappers we
        # don't use. Omit them and transient Playwright logs and cache links.
        if relative.parts[:4] in (("runtime","Lib","site-packages","bin"),
                                  ("runtime","Lib","site-packages","Scripts")):
            continue
        if (any(part in ("__pycache__",".links") for part in relative.parts)
                or path.suffix in (".pyc",".log",".tmp") or path.name=="direct_url.json"):
            continue
        if path.is_symlink():raise ValueError(f"unexpected symbolic link: {relative}")
        if path.is_file():output.write(path,relative.as_posix())


def pack_bundle(source,dist,dependencies,product,*,portable=False,python_embed=None,browsers=None):
    with ZipFile(product) as wheel:
        required={"personaqa/workbench/static/index.html","personaqa/workbench/static/app.js",
                  "personaqa/workbench/static/app.css","personaqa/workbench/static/i18n.js",
                  "personaqa/_snapshot/baseline/SHA256SUMS"}
        if not required<=set(wheel.namelist()):raise RuntimeError("missing packaged resources")
    kind="portable" if portable else "workbench"
    archive=dist/f"PersonaQA-{VERSION}-{kind}-windows-x64.zip"
    if portable and (sys.platform!="win32" or platform.machine().lower() not in ("amd64","x86_64")
                     or sys.version_info[:2]!=(3,12)):
        raise RuntimeError("Build the portable preview on Windows x64 using Python 3.12")
    record={"version":VERSION,"archive":archive.name,"portable":portable,"wheel":product.name,"wheel_sha256":sha(product)}
    with TemporaryDirectory(prefix="preview-build-",dir=dist) as temp:
        work=Path(temp)
        deps=dependency_wheels(work,dependencies,portable)
        requirements=wheel_requirements(product,deps)
        if portable:
            root=work/"payload"
            embed=python_archive(work,python_embed)
            runtime=install_runtime(root,embed,product,deps,requirements)
            cache,directories=install_browsers(root,runtime,browsers)
            # Exercise the embedded runtime and packaged browser distribution.
            checked=subprocess.run([str(runtime/"python.exe"),"-X","utf8","-B","-m","personaqa","doctor","--json"],
                                   cwd=root,env=browser_environment(cache),capture_output=True,encoding="utf-8",timeout=90)
            if checked.returncode!=0:
                raise RuntimeError(f"Embedded browser smoke failed: {checked.stdout}\n{checked.stderr}")
            record.update(python=PYTHON_VERSION,python_sha256=PYTHON_EMBED_SHA256,
                          browser_directories=directories,bundled_diagnostics=json.loads(checked.stdout))
            with ZipFile(archive,"x",ZIP_DEFLATED,compresslevel=5) as output:
                add_tree(output,root,runtime)
                add_tree(output,root,cache)
                output.writestr("Start-PersonaQA.cmd",PORTABLE_LAUNCHER.replace("\n","\r\n"))
                output.writestr("requirements.txt",requirements)
                add_docs(output,source)
        else:
            with ZipFile(archive,"x",ZIP_DEFLATED,compresslevel=5) as output:
                output.write(product,"wheels/"+product.name)
                for path in deps:output.write(path,"wheels/"+path.name)
                output.writestr("requirements.txt",requirements)
                output.writestr("Start-PersonaQA.cmd",LAUNCHER.replace("\n","\r\n"))
                add_docs(output,source)
    with ZipFile(archive) as check:
        if check.testzip():raise RuntimeError("workbench package integrity failure")
    record.update(bytes=archive.stat().st_size,sha256=sha(archive))
    (dist/"release.json").write_text(json.dumps(record,indent=2),encoding="utf-8")
    (dist/(archive.name+".sha256")).write_text(record["sha256"]+"  "+archive.name+"\n",encoding="utf-8")
    print(record,flush=True)


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--source",type=Path,required=True)
    parser.add_argument("--dist",type=Path,required=True)
    parser.add_argument("--dependencies",type=Path,help="reuse pinned dependency wheels from a prior ZIP; otherwise download them")
    parser.add_argument("--portable",action="store_true",help="include pinned Python and Playwright browser without host installation")
    parser.add_argument("--python-embed",type=Path,help="optional verified CPython embeddable archive")
    parser.add_argument("--browsers",type=Path,help="optional matching installed headless browser cache")
    args=parser.parse_args()
    bundle(stage_source(args.source.resolve()),args.dist.resolve(),
           args.dependencies.resolve() if args.dependencies else None,portable=args.portable,
           python_embed=args.python_embed.resolve() if args.python_embed else None,
           browsers=args.browsers.resolve() if args.browsers else None)


if __name__=="__main__":
    main()
