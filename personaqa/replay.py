"""Re-execute a frozen local W17 action list. No planner, model or supplied URL."""

import json
from pathlib import Path

from .batch import execute
from .browser import BrowserDriver
from .capture import write_json
from .events import new_id
from .evidence import read_batch
from .fixtures.w17 import Fixture
from .judge import evaluate, _explain, _project
from .records import fingerprint, initial, schedule, trajectory
from .scenarios.w17 import SPEC, WAITING, available, matches
from .snapshot import canonical


class ReplayRejected(ValueError):
    """The source and live prerequisites differ. Do not submit the action."""


def _commands(row):
    expected = list(schedule(row["events"]))
    if "actions" not in row:
        # The original M1 event stream contains the same role, step, method and tick decisions.
        return expected
    actions = row["actions"]
    if len(actions) != len(expected):
        raise ValueError("incomplete frozen action list")
    events = iter(row["events"])
    previous, ids, plan = {}, set(), []
    for action, template in zip(actions, expected):
        command = {k: action.get(k) for k in template}
        role = template["role"]
        parent = previous.get(role if role != "clock" else "B")
        observation, result = None, "advanced"
        if role != "clock":
            event = next(events)
            observation, result = event["event_id"], event["status"]
            previous[role] = observation
        action_id = action.get("action_id")
        if (fingerprint(command) != fingerprint(template) or not action_id or action_id in ids
                or action.get("reset_hash") != row["reset_hash"] or action.get("run_id") != row["run_id"]
                or action.get("parent_observation") != parent or action.get("observation_id") != observation
                or action.get("result") != result):
            raise ValueError("action does not match the frozen observation")
        ids.add(action_id)
        plan.append(command)
    return plan


def _failure(row):
    issue = next((f for f in row["findings"] if f["status"] == "FAIL"), None)
    if not issue:
        return None
    event = next(e for e in row["events"] if e["step"] == issue["step"])
    return fingerprint([issue["rule_id"], canonical(event)])


def _navigate(command, driver, advance, record):
    step, role, tick = (command[k] for k in ("step", "role", "tick"))
    if command["op"] == "wait":
        advance()
        return
    if command["op"] == "click":
        event = driver.press(role, command["semantic_target"], step, tick)
    else:
        path = "/start/" + role if step.startswith("start_") else "/service" if role == "B" else "/home"
        event = driver.visit(role, path, step, tick)
    record(event)


class Playback:
    def __init__(self, row, missing):
        self.row = row
        self.missing = [name for name in missing if name.startswith(f"traces/{row['run_id']}/")]
        self.start = initial(row["events"])
        self.digest = trajectory(row["events"])
        if (not self.start or row["reset_hash"] != Fixture(row["case"]).reset_hash
                or row.get("initial_hash", self.start) != self.start
                or row.get("trajectory_hash", self.digest) != self.digest):
            raise ValueError("reset, initial or trajectory fingerprint mismatch")
        self.commands = _commands(row)
        if row["verdict"] != evaluate(row["events"])["verdict"]:
            raise ValueError("inconsistent source verdict")

    def _play(self, commands, driver, advance, record):
        observed = []

        def save(event):
            record(event)
            observed.append(event)
            if event["step"] == "waiting" and initial(observed) != self.start:
                raise ReplayRejected("initial state mismatch")

        for command in commands:
            label = command["semantic_target"]
            if command["step"] == "cancel":
                if not (len(observed) == 5 and matches(observed[3], SPEC["initial"])
                        and matches(observed[4], WAITING) and available(observed[0], label)):
                    raise ReplayRejected("cancellation precondition changed")
            if command["step"] == "claim":
                if not (observed[-1]["step"] == "poll2" and matches(observed[-1], SPEC["role_B_offer"])
                        and available(observed[-1], label)):
                    raise ReplayRejected("claim precondition changed")
            _navigate(command, driver, advance, save)

    def __call__(self, driver, advance, record):
        self._play(self.commands, driver, advance, record)

    def finish(self, row, runtime, out):
        same = (self.digest == row["trajectory_hash"] and row["verdict"] == self.row["verdict"]
                and _failure(row) == _failure(self.row))
        status = "REPRODUCED" if same else "DRIFT"
        if row["execution_status"] != "OK":
            status = "REJECTED"
        summary = dict(status=status, model_calls=0, source_run_id=self.row["run_id"],
                       source_trace_ref=self.row["trace_ref"], trace_ref=row["trace_ref"],
                       source_hash=self.digest, execution_hash=row["trajectory_hash"],
                       source_initial=self.start, execution_initial=row["initial_hash"],
                       source_failure=_failure(self.row), execution_failure=_failure(row),
                       missing_evidence=self.missing)
        if status == "REPRODUCED" and row["verdict"] == "FAIL":
            try:
                summary["minimal"] = self._minimize(runtime, out)
            except Exception as exc:
                # The independent reduction cannot invalidate the completed full replay.
                summary["minimal"] = dict(verified=False, steps=[], actions=[], error=type(exc).__name__)
                write_json(out / "minimal.json", summary["minimal"])
        return summary

    def _minimize(self, runtime, out):
        """Keep the mandatory login, timer barriers and mutations. Check a reduced witness live."""
        issue = next(f for f in self.row["findings"] if f["status"] == "FAIL")
        prefix = []
        for event in self.row["events"]:
            if event["step"] == issue["step"]:
                prefix.append(event)
                break
            # Neither an intervening read of A nor O changes the state in this pinned fixture.
            if event["step"] not in ("after", "a_read"):
                prefix.append(event)
        commands = list(schedule(prefix))
        run_id = new_id()
        folder = out / "minimal" / run_id
        observed = []
        fixture = Fixture(self.row["case"])
        with fixture as site:
            driver = BrowserDriver(runtime.acquire(), site.url, folder)
            with driver, (folder / "events.jsonl").open("x", encoding="utf-8") as trace:
                def record(event):
                    event["run_id"] = run_id
                    trace.write(json.dumps(event, ensure_ascii=False) + "\n")
                    trace.flush()
                    observed.append(event)
                self._play(commands, driver, site.advance, record)
        write_json(folder / "session.json", driver.metadata)
        # This is a diagnostic witness, not a full regression or a new verdict.
        result = _explain(_project(observed[-1]))
        verified = (fixture.reset_hash == self.row["reset_hash"] and initial(observed) == self.start
                    and trajectory(prefix) == trajectory(observed) and result and result[0] == "FAIL"
                    and "W17." + observed[-1]["step"] + "." + result[1] == issue["rule_id"]
                    and _failure(dict(findings=[issue], events=observed)) == _failure(self.row))
        evidence = dict(verified=bool(verified), scope="W17 mandatory initial observations and clock barriers",
                        run_id=run_id, instance_id=fixture.instance_id, trace_ref=f"minimal/{run_id}/events.jsonl",
                        failure_hash=_failure(self.row) if verified else None,
                        steps=[e["step"] for e in observed] if verified else [],
                        actions=commands if verified else [])
        write_json(out / "minimal.json", evidence)
        return evidence


def replay(batch: Path, case: str, attempt: int, out: Path):
    if out.resolve().is_relative_to(batch.resolve()):
        raise ValueError("replay output must be outside the source batch")
    manifest, rows, missing = read_batch(batch, replay=True)
    row = next((r for r in rows if (r["case"], r["attempt"]) == (case, attempt)), None)
    if not row:
        raise ValueError("case or attempt not found")
    if manifest["schema_version"] == "w17.v2" and not {"actions", "initial_hash", "trajectory_hash"} <= row.keys():
        raise ValueError("missing action or fingerprint evidence")
    return execute(out, case=case, playback=Playback(row, missing))
