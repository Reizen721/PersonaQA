"""Commit a W17 batch only after all of its evidence is available."""

from contextlib import contextmanager
from hashlib import sha256
import json
from pathlib import Path
import platform

from .capture import write_json
from .contracts import CONTRACT
from .records import fingerprint
from .snapshot import BASE


@contextmanager
def staging(out: Path, manifest: dict):
    out = out.resolve()
    if any(out.is_relative_to(p) for p in (BASE, BASE.parent / "reference")):
        raise ValueError("cannot write inside a read-only snapshot")
    if out.exists() and (not out.is_dir() or any(out.iterdir())):
        raise ValueError("evidence already exists, choose a new --out directory")
    out.mkdir(parents=True, exist_ok=True)
    work = out / ".working"
    work.mkdir()
    # If the process dies, preserve both the incomplete marker and every trace.
    write_json(out / "manifest.json", {**manifest, "status": "incomplete"})
    write_json(work / "manifest.json", {**manifest, "status": "incomplete"})
    yield work
    for entry in work.iterdir():
        if entry.name != "manifest.json":
            entry.rename(out / entry.name)
    write_json(work / "manifest.json", manifest)
    (work / "manifest.json").replace(out / "manifest.json")
    work.rmdir()


def write_records(out, rows, manifest):
    files = {}
    for key in ("events", "actions"):
        path = out / (key + ".jsonl")
        with path.open("x", encoding="utf-8") as stream:
            for row in rows:
                for item in row[key]:
                    stream.write(json.dumps(item, ensure_ascii=False, allow_nan=False) + "\n")
        files[path.name] = sha256(path.read_bytes()).hexdigest()

    findings = []
    for row in rows:
        first = next((f for f in row["findings"] if f["status"] == row["verdict"]), None)
        for issue in row["findings"]:
            findings.append(dict(**issue, run_id=row["run_id"], object_key=CONTRACT["object_key"],
                                 first_divergence=issue is first,
                                 severity="functional" if issue["status"] == "FAIL" else "evidence_gap",
                                 evidence_ids=[issue["event_id"]] if issue["event_id"] else [],
                                 replay={"case": row["case"], "attempt": row["attempt"]},
                                 user_impact_hypothesis=None))
    write_json(out / "findings.json", findings)
    for name in ("findings.json", "trace_index.json"):
        files[name] = sha256((out / name).read_bytes()).hexdigest()
    environment = dict(python=manifest["python"], playwright=manifest["playwright"],
                       chromium=manifest["browser_versions"], system=platform.system(),
                       machine=platform.machine())
    manifest.update(evidence_hashes=files, environment=environment, environment_hash=fingerprint(environment),
                    reset_hash=fingerprint([r["reset_hash"] for r in rows]),
                    actions=sum(len(r["actions"]) for r in rows), findings=len(findings))
