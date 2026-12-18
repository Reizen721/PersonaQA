"""Independent browser attempts. Compare to HTTP only after recording the batch."""

import json
import platform
from collections import Counter
from contextlib import ExitStack
from datetime import datetime, timezone
from hashlib import sha256
from importlib.metadata import PackageNotFoundError, version
from itertools import zip_longest
from pathlib import Path

from .snapshot import verify, GOLD, canonical, index
from .contracts import CONTRACT, digest

from . import __version__
from .capture import run_browser, write_json
from .events import dumps, validate_batch
from .fixtures.w17 import CASES
from .legacy import BASE
from .report import render
from .bundle import staging, write_records
from .export import export


def compare_http(rows):
    """Keep every position, including matches, extras and omissions, without a sample cap."""
    reference = index(GOLD)
    differences = 0
    compared = []
    for row in rows:
        gold = reference[row["case"], row["attempt"]]
        events = []
        for sequence, (left, right) in enumerate(zip_longest(gold["events"], row["events"]), 1):
            expected = canonical(left) if left else None
            actual = canonical(right) if right else None
            changes = {}
            if left and right:
                for key in expected:
                    if expected[key] != actual[key]:
                        changes[key] = dict(expected=expected[key], actual=actual[key])
            else:
                changes["event"] = dict(expected=expected, actual=actual)
            differences += bool(changes)
            events.append(dict(sequence=sequence, step=(right or left)["step"],
                               event_id=right.get("event_id") if right else None, changes=changes))
        differences += row["verdict"] != gold["verdict"]
        compared.append(dict(case=row["case"], attempt=row["attempt"], run_id=row["run_id"],
                             expected_verdict=gold["verdict"], actual_verdict=row["verdict"], events=events))
    return dict(reference="baseline/results/v3.jsonl", reference_engine="http", engine=rows[0]["engine"],
                fields=list(canonical(next(iter(reference.values()))["events"][0])),
                n_differences=differences, runs=compared)


class Chromium:
    """Reuse a process only while healthy. Contexts are never reused."""

    def __init__(self):
        self.stack = ExitStack()
        self.pw = self.browser = None

    def acquire(self):
        if self.pw is None:
            from playwright.sync_api import sync_playwright
            self.pw = self.stack.enter_context(sync_playwright())
        if self.browser and self.browser.is_connected() and self.browser.contexts:
            raise RuntimeError("browser retained a previous session")
        if not self.browser or not self.browser.is_connected():
            self.browser = self.pw.chromium.launch()
        return self.browser

    def close_browser(self):
        if self.browser and self.browser.is_connected():
            self.browser.close()
            if self.browser.is_connected():
                raise RuntimeError("Chromium did not close")


def _hash(*names):
    return sha256(b"".join(sha256((BASE / f).read_bytes()).digest() for f in names)).hexdigest()


def _utc():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def execute(out: Path, case=None, repeat=1, *, playback=None):
    if case is not None and case not in CASES or type(repeat) is not int or repeat not in (1, 2, 3):
        raise ValueError("invalid W17 batch")
    verify()
    try:
        package = version("playwright")
    except PackageNotFoundError:
        package = None
    cases = (case,) if case else CASES
    manifest = dict(schema_version="w17.v2", started_utc=_utc(), status="incomplete",
                    personaqa=__version__, python=platform.python_version(), playwright=package,
                    app_build=_hash("fixture.py", "challenge.py", "holdout.py"),
                    contract_hash=digest(CONTRACT),
                    engine="browser", controller="replay" if playback else "script",
                    model="NOT_RUN", model_calls=0, provider=None, model_version=None, prompt_hash=None,
                    budget={"model_calls": 0, "model_cost": 0}, seed="w17-fixed-v1",
                    scenario="w17", cases=len(cases), repeat=repeat, browser_closed=False)
    with staging(out, manifest) as work:
        return _run(work, manifest, cases, repeat, case, playback)


def _run(out, manifest, cases, repeat, case, playback):
    runtime = Chromium()
    rows = []
    with (out / "runs.jsonl").open("x", encoding="utf-8") as stream, runtime.stack:
        try:
            for attempt in range(1, repeat + 1):
                for name in cases:
                    row = run_browser(out, name, attempt, runtime.acquire, playback=playback)
                    stream.write(dumps(row) + "\n")
                    stream.flush()
                    rows.append(row)
                    print(f"{attempt} {name} {row['verdict']} {row['reason']}", flush=True)
                    if row["execution_status"] == "ERROR":
                        runtime.close_browser()
            if playback:
                manifest["replay"] = playback.finish(rows[0], runtime, out)
                write_json(out / "replay.json", manifest["replay"])
        finally:
            runtime.close_browser()

    validate_batch(rows)
    diff = compare_http(rows)
    write_json(out / "diff.json", diff)
    traces = [dict(run_id=r["run_id"], case=r["case"], attempt=r["attempt"], trace_ref=r["trace_ref"],
                   session_ref=f"traces/{r['run_id']}/session.json", reset_hash=r["reset_hash"],
                   instance_id=r["instance_id"], events=len(r["events"])) for r in rows]
    write_json(out / "trace_index.json", traces)
    counts = Counter(r["verdict"] for r in rows)
    errors = sum(r["execution_status"] == "ERROR" for r in rows)
    incomplete = any(r["incomplete"] for r in rows)
    manifest.update(rows=len(rows), counts=dict(counts), execution_errors=errors,
                    browser_closed=bool(runtime.browser and not runtime.browser.is_connected()),
                    browser_versions=sorted({r["browser_version"] for r in rows if r["browser_version"]}),
                    observations=sum(len(r["events"]) for r in rows), trace_index="trace_index.json",
                    n_differences=diff["n_differences"], runs_sha256=sha256((out / "runs.jsonl").read_bytes()).hexdigest())
    write_records(out, rows, manifest)
    export(out, rows, manifest)
    render(out, rows, manifest)
    manifest.update(status="incomplete" if incomplete else "complete", finished_utc=_utc())
    print(json.dumps(manifest, ensure_ascii=False))
    if errors:
        return 3
    if playback:
        if manifest["replay"].get("minimal", {}).get("error"):
            return 3
        return 0 if manifest["replay"]["status"] == "REPRODUCED" else 1
    if case:
        return {"PASS": 0, "FAIL": 1, "UNKNOWN": 2}[rows[0]["verdict"]]
    return int(incomplete or diff["n_differences"] != 0)
