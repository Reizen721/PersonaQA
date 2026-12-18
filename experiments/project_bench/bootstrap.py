"""Prepare the public pinned projects and isolated fault variants."""

from hashlib import sha256
from pathlib import Path
from urllib.request import Request, urlopen
import json
import os
import shutil
import subprocess

from . import prepare

PINS = {
    "ZenAnalysis": ("https://github.com/Reizen721/ZenAnalysis.git", "0dd9b82a882b181c952cb9426283c1926e45f2c6"),
    "PersonalSite": ("https://github.com/Reizen721/Reizen721.github.io.git", "d89e0aa6327a0169211886d90abcc91829e9ed22"),
}


def run(command, folder=None):
    subprocess.run(command,cwd=folder,check=True,timeout=600)


def main():
    prepare.SOURCES.mkdir(parents=True,exist_ok=True)
    if (prepare.OUT/"mutants").exists():
        raise SystemExit("Existing experiment variants retained. Use a fresh source checkout for a new preparation.")
    for name,(url,commit) in PINS.items():
        target=prepare.SOURCES/name
        if not target.exists():
            run(["git","clone","--no-checkout",url,str(target)])
            run(["git","checkout","--detach",commit],target)
        actual=subprocess.check_output(["git","rev-parse","HEAD"],cwd=target,text=True).strip()
        status=subprocess.check_output(["git","status","--porcelain","--untracked-files=no"],cwd=target,text=True)
        if actual!=commit or status:
            raise SystemExit(f"{name}: expected clean pinned commit {commit}")
    front=prepare.SOURCES/"ZenAnalysis/frontend"
    npm=shutil.which("npm.cmd" if os.name=="nt" else "npm")
    if npm is None:
        raise SystemExit("Node.js and npm are needed to build ZenAnalysis.")
    run([npm,"ci"],front)
    run(["node","node_modules/vite/bin/vite.js","build"],front)
    mirror=prepare.OUT/"cdn"
    mirror.mkdir(exist_ok=True)
    pinned=json.loads(Path(__file__).with_name("cdn_manifest.json").read_text("utf-8"))
    for url,record in pinned.items():
        if not url.startswith("https://cdn.jsdelivr.net/"):
            raise RuntimeError("unexpected resource origin")
        file=mirror/record["file"]
        data=file.read_bytes() if file.exists() else None
        if data is None:
            with urlopen(Request(url,headers={"User-Agent":"PersonaQA benchmark"}),timeout=45) as response:
                data=response.read(2_000_000)
        if len(data)!=record["bytes"] or sha256(data).hexdigest()!=record["sha256"]:
            raise RuntimeError(f"pinned static resource differs: {url}")
        if not file.exists():file.write_bytes(data)
    manifest=mirror/"manifest.json"
    if not manifest.exists():prepare.write(manifest,pinned)
    elif json.loads(manifest.read_bytes())!=pinned:raise RuntimeError("existing mirror metadata differs")
    prepare.main()
    print("Pinned projects, fault variants and static mirror are ready.")


if __name__=="__main__":
    main()
