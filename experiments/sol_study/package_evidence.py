"""Bundle all comparison evidence without account storage or the API credential."""
import argparse
import hashlib
import json
from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED

from .services import OUT, ROOT


def selected():
    old = ROOT / "artifacts/project-benchmark"
    roots = [p for p in OUT.iterdir() if p.name.startswith(("collab-", "calibration-", "contractguard-", "w17-post-study", "review-replay-", "review-enriched"))]
    roots += [p for p in old.iterdir() if p.name.startswith("sol-")]
    roots += [OUT / "binaries/releases.json", ROOT / "experiments/sol_study",
              ROOT / "experiments/project_bench", ROOT / "PROGRESS.md", ROOT / "tasks/backlog.json",
              old / "REPORT.md", old / "summary.json",
              old / "random-control", old / "native-recheck", old / "calibrated",
              old / "forecast-calibration", old / "experiment", old / "prompt-review",
              old / "open-flow", old / "open-flow-final", old / "open-flow-replay",
              old / "open-flow-extended", old / "open-flow-replay-debug", old / "preflight"]
    roots += [p for p in OUT.iterdir() if p.is_file() and p.suffix in (".json", ".csv", ".md", ".png", ".txt")
              and not p.name.startswith("PersonaQA_Sol_Study_Evidence")]
    files = set()
    for root in roots:
        paths = root.rglob("*") if root.is_dir() else [root]
        for p in paths:
            if (p.is_file() and p.suffix.lower() != ".pyc" and "__pycache__" not in p.parts
                    and not p.name.endswith((".db", ".sqlite", ".zip"))):
                files.add(p)
    return sorted(files)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--key-file", type=Path, required=True)
    args = parser.parse_args()
    secret = args.key_file.read_bytes().decode("utf-8-sig").strip().encode()
    assert len(secret) > 20, "credential verification unavailable"
    paths = selected()
    target = OUT / "PersonaQA_Sol_Study_Evidence.zip"
    assert not target.exists(), "existing complete archive retained"
    manifest = []
    with ZipFile(target, "x", ZIP_DEFLATED, compresslevel=3) as archive:
        for path in paths:
            data = path.read_bytes()
            if secret in data:
                raise RuntimeError(f"credential detected in {path.relative_to(ROOT)}")
            relative = path.relative_to(ROOT).as_posix()
            archive.writestr(relative, data)
            manifest.append(dict(path=relative, bytes=len(data), sha256=hashlib.sha256(data).hexdigest()))
        archive.writestr("EVIDENCE_MANIFEST.json", json.dumps(manifest, indent=2).encode())
    with ZipFile(target) as archive:
        for item in manifest:
            data = archive.read(item["path"])
            assert hashlib.sha256(data).hexdigest() == item["sha256"], item["path"]
        assert len(archive.namelist()) == len(manifest)+1
    with target.open("rb") as f:
        digest = hashlib.file_digest(f, "sha256").hexdigest()
    report = dict(status="ARCHIVE_VERIFIED", files=len(manifest), bytes=target.stat().st_size, sha256=digest)
    (OUT / "PersonaQA_Sol_Study_Evidence.zip.sha256.json").write_text(json.dumps(report,indent=2),encoding="utf8")
    print(report)


if __name__ == "__main__":
    main()
