"""Create separate, deliberately fault-injected copies of pinned project snapshots."""
from pathlib import Path
from hashlib import sha256
import json
import shutil
import subprocess

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "artifacts/project-benchmark"
SOURCES = OUT / "sources"

def write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf8") as f:
        json.dump(value, f, ensure_ascii=False, indent=2)

def replace(path, old, new, count=1):
    original = path.read_text("utf8")
    assert original.count(old) == count, (path.name, old, original.count(old))
    changed = original.replace(old, new)
    path.write_text(changed, encoding="utf8", newline="\n")
    return {"file": str(path.relative_to(OUT)), "original_sha256": sha256(original.encode()).hexdigest(),
            "mutated_sha256": sha256(changed.encode()).hexdigest(), "before": old, "after": new}

def main():
    target = OUT / "mutants"
    target.mkdir()
    zen = SOURCES / "ZenAnalysis/frontend"
    # Copy source and the existing verified dependency tree into an independent build.
    mutant = target / "ZenAnalysis"
    shutil.copytree(zen, mutant, ignore=lambda directory, names:
                    [name for name in ("dist", ".git") if name in names]
                    if Path(directory)==zen else [])
    stats = mutant / "src/utils/statsEngine.js"
    mutations = {
        "z-quoted": replace(stats,"char === delimiter && !quoted","char === delimiter"),
        "z-median": replace(stats,"roundNum(medianVal, 2)","roundNum(meanVal, 2)"),
        "z-minmax": replace(stats,"roundNum((v - min) / span, 4)","roundNum((max - v) / span, 4)"),
        "z-report": replace(mutant/"src/views/ReportBuilder.vue",
                           "<title>${reportForm.reportTitle} - ZenAnalysis</title>",
                           "<title>分析报告 - ZenAnalysis</title>")
    }
    result = subprocess.run(["node","node_modules/vite/bin/vite.js","build"], cwd=mutant,
                            capture_output=True, encoding="utf8", errors="replace", timeout=150)
    (OUT / "mutant-build.txt").write_text(result.stdout+result.stderr, encoding="utf8")
    assert result.returncode == 0, "variant build failed"
    site = target / "PersonalSite"
    shutil.copytree(SOURCES/"PersonalSite",site,ignore=shutil.ignore_patterns(".git"))
    mutations.update({
        "s-home": replace(site/"index.html", 'href="/posts/project-zenanalysis/"',
                          'href="/posts/project-zenanalysi/"', 2),
        "s-search": replace(site/"search.xml", '<url>/posts/project-zenanalysis/</url>',
                            '<url>/posts/project-contractguard/</url>'),
        "s-theme": replace(site/"js/main.js", "btf.saveToLocal.set('theme', willChangeMode, 2)",
                           "btf.saveToLocal.set('theme', willChangeMode === 'dark' ? 'light' : 'dark', 2)"),
        "s-archive": replace(site/"archives/index.html",'href="/posts/project-contractguard/"',
                             'href="/posts/project-contractguar/"', 4)
    })
    write(OUT/"mutations.json",mutations)

if __name__ == "__main__":
    main()
