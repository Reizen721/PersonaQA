"""W17 stable targets and observation/action links, independent of page URLs."""

import json
from hashlib import sha256
from time import monotonic_ns

from .contracts import CONTRACT
from .events import STEPS, new_id
from .snapshot import canonical


def fingerprint(data):
    raw = json.dumps(data, sort_keys=True, allow_nan=False, ensure_ascii=False, separators=(",", ":"))
    return sha256(raw.encode()).hexdigest()


def trajectory(events):
    return fingerprint([canonical(event) for event in events])


def initial(events):
    first = events[:5]
    if [e["step"] for e in first] != list(STEPS)[:5]:
        return None
    return trajectory(first)


def target(step, tick):
    if step == "advance":
        actor, op, label = "clock", "wait", f"tick {tick}"
    else:
        actor, _, method = STEPS[step]
        if method == "POST":
            op = "click"
            label = CONTRACT["trigger" if step == "cancel" else "claim"]["control"]
        else:
            op = "observe"
            label = ("登录" if step.startswith("start_") else
                     {"A": "报名详情", "B": "服务记录", "O": "名单"}[actor])
    return dict(step=step, role=actor, tick=tick, op=op, semantic_target=label,
                target_id=f"{CONTRACT['object_key']}.{actor}.{op}.{label}")


def schedule(events):
    """M1 compatibility: project the observed sequence, including skipped claims."""
    for event in events:
        step, tick = event["step"], event["tick"]
        if step in ("pre1", "reserved"):
            yield target("advance", tick)
        yield target(step, tick)


class Recorder:
    def __init__(self, driver, advance, row):
        self.driver = driver
        self._advance = advance
        self.row = row
        self.tick = 0
        self.previous = {}

    def _invoke(self, step, tick, function, *args):
        command = target(step, tick)
        role = command["role"]
        parent = self.previous.get(role if role != "clock" else "B")
        entry = dict(**command, run_id=self.row["run_id"], action_id=new_id(),
                     reset_hash=self.row["reset_hash"], parent_observation=parent,
                     result="ERROR", observation_id=None, cost=0)
        self.row["actions"].append(entry)
        start = monotonic_ns()
        try:
            event = function(*args)
            if event is not None:
                self.previous[role] = event["event_id"]
                entry.update(observation_id=event["event_id"], result=event["status"])
            else:
                entry["result"] = "advanced"
            return event
        finally:
            entry["duration_ms"] = (monotonic_ns() - start) // 1_000_000

    def visit(self, role, path, step, tick):
        return self._invoke(step, tick, self.driver.visit, role, path, step, tick)

    def press(self, role, label, step, tick):
        expected = target(step, tick)
        if (role, label) != (expected["role"], expected["semantic_target"]):
            raise ValueError("unexpected W17 target")
        return self._invoke(step, tick, self.driver.press, role, label, step, tick)

    def advance(self):
        self.tick += 1
        self._invoke("advance", self.tick, self._advance)
