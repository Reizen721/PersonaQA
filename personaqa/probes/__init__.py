"""Causal, finite-horizon reading decisions over the W17 contract."""

from fractions import Fraction
import json
from random import Random
from pathlib import Path

from ..contracts import BY_STEP
from ..events import STEPS
from ..explore_replay import path_in
from ..providers import unique_fields
from ..records import fingerprint

MODES = ("fixed", "uniform", "random", "active")
# Phase 3 is a post-submission barrier inside tick 2. Nothing here reads a case.
WINDOWS = (("pre0", "poll0"), ("pre1", "poll1"), ("reserved",), ("a_read", "b_read"))
SLOTS = sum(WINDOWS, ())
WEIGHTS = {"holder": 3, "vacant": 2, "before_claim": 3, "reserved": 3,
           "a_read": 3, "b_read": 3, "no_cancel": 1, "no_claim": 1}


def validate(mode, reads, seed):
    if mode not in MODES or type(reads) is not int or not 0 <= reads <= len(SLOTS):
        raise ValueError("expected a known probe and 0..7 optional reads")
    if type(seed) is not int or not 0 <= seed < 2**32:
        raise ValueError("invalid probe seed")


def _cell(name):
    return next(i for i, items in enumerate(WINDOWS) if name in items)


def _valid_observation(event):
    """Only what the chosen view already showed. No case id, future or outcome."""
    if event["status"] != 200:
        return False
    role = event["role"]
    fields = event["fields"]
    keys = {"A": ("报名状态",), "B": ("候补状态", "关联活动"),
            "O": ("临时预留", "已报名", "已占名额")}
    return all(k in fields for k in keys[role]) and (role != "B" or fields["关联活动"] == "W17")


class Planner:
    """Pick an observation before reading it. A skipped observation is never imputed."""
    def __init__(self, mode, reads, seed, *, costs=None, path=None, reverse=False):
        validate(mode, reads, seed)
        self.mode, self.reads, self.seed, self.reverse = mode, reads, seed, reverse
        self.remaining = reads
        self.costs = {s: 1 for s in SLOTS}
        if costs:
            if not set(costs) <= set(SLOTS) or any(type(v) is not int or v < 1 for v in costs.values()):
                raise ValueError("costs must be positive integers for named slots")
            self.costs.update(costs)
        self.sequence = tuple(s for group in WINDOWS for s in (group[::-1] if reverse else group))
        self.index = 0
        self.pending = None
        self.seen, self.gaps, self.selected = set(), set(), []
        self.log = []
        self.path = Path(path) if path else None
        if self.path:
            self.path.touch(exist_ok=False)
        # Stratified midpoints are spaced uniformly along the nominal schedule.
        self.uniform = [SLOTS[(2*i+1)*len(SLOTS)//(2*reads)] for i in range(reads)]
        self.random = Random(seed).sample(list(SLOTS), len(SLOTS))

    def score(self, name, phase):
        remaining_windows = _cell(name) - phase
        clauses = [r["id"] for r in BY_STEP[name]]
        # A repeated clause still needs its own observation for full acceptance.
        # Diminish only its priority after one usable sample. A missing view
        # preserves priority for the next opportunity from the same role.
        weights = {c: WEIGHTS[c] if c not in self.seen else 1 for c in clauses}
        gap_bonus = 2 if STEPS[name][0] in self.gaps else 0
        exact = Fraction(sum(weights.values())+gap_bonus, (remaining_windows+1)*self.costs[name])
        return dict(slot=name, actor=STEPS[name][0], phase=_cell(name), clauses=weights,
                    uncovered=[c for c in clauses if c not in self.seen],
                    remaining_windows=remaining_windows, gap_bonus=gap_bonus, cost=self.costs[name],
                    score=str(exact))

    def select(self, slot, *, available=True):
        if self.pending or type(available) is not bool:
            raise ValueError("outstanding observation or invalid availability")
        if self.index >= len(self.sequence) or slot != self.sequence[self.index]:
            raise ValueError("out-of-order probe")
        phase = _cell(slot)
        pending = list(self.sequence[self.index:])
        candidates = [self.score(s, phase) for s in pending]
        if self.mode == "random":
            order = self.random
        elif self.mode == "uniform":
            order = self.uniform + [s for s in SLOTS if s not in self.uniform]
        elif self.mode == "fixed":
            order = list(SLOTS)
        else:
            order = [x["slot"] for x in sorted(candidates, key=lambda c:
                     (-Fraction(c["score"]), SLOTS.index(c["slot"])))]
        priority = [s for s in order if s in pending]
        chosen = bool(available and slot in priority[:self.remaining])
        row = dict(index=self.index, mode=self.mode, phase=phase, slot=slot, candidate_scores=candidates,
                   priority=priority, available=available, remaining=self.remaining, selected=chosen,
                   seed=self.seed, covered=sorted(self.seen), gaps=sorted(self.gaps))
        # This record is durable before the caller is allowed to read the page.
        if self.path:
            with self.path.open("a", encoding="utf8") as f:
                f.write(json.dumps(row, ensure_ascii=False, allow_nan=False)+"\n")
        self.log.append(row)
        self.index += 1
        if chosen:
            self.pending = slot
            self.remaining -= 1
            self.selected.append(slot)
        return chosen

    def observe(self, slot, event):
        if not self.pending or self.pending != slot:
            raise ValueError("observation without admission")
        if (event["role"], event["tick"], event["method"]) != STEPS[slot] or event["checkpoint"] != slot:
            raise ValueError("unexpected observation")
        self.pending = None
        if _valid_observation(event):
            self.seen.update(r["id"] for r in BY_STEP[slot])
            self.gaps.discard(event["role"])
        else:
            self.gaps.add(event["role"])

    def summary(self):
        return dict(mode=self.mode, reads=self.reads, seed=self.seed, reverse=self.reverse,
                    selected=self.selected, remaining=self.remaining, decisions=self.index,
                    costs=dict(self.costs), fingerprint=fingerprint(self.log))


def verify_choices(root, meta, events):
    """Rebuild the prefix after each recorded decision, never exposing the suffix."""
    config = meta["probe_plan"]
    planner = Planner(config["mode"], config["reads"], config["seed"], reverse=config["reverse"],
                      costs=config["costs"])
    recorded = [json.loads(line, object_pairs_hook=unique_fields)
                for line in path_in(Path(root), "probes.jsonl").read_text("utf8").splitlines()]
    marks = [e.get("checkpoint") for e in events]
    if (config["reverse"] != (meta["treatment"] == "reverse")
            or [s for s in marks if s in SLOTS] != config["selected"]
            or (len(recorded) != len(SLOTS) if "poll2" in marks else len(recorded) not in (0, 2, 4))):
        raise ValueError("unexpected probe schedule")
    samples = {e.get("checkpoint"): e for e in events if e.get("checkpoint") in SLOTS}
    for item in recorded:
        slot = item["slot"]
        available = (slot not in ("a_read", "b_read") or
                     meta["treatment"] != "no_readback" and (slot != "b_read" or "claim" in marks))
        take = planner.select(slot, available=available)
        if take != (slot in samples) or item != planner.log[-1]:
            raise ValueError("probe decision drift")
        if take:
            planner.observe(slot, samples[slot])
    if (planner.summary() != config or set(samples) != set(config["selected"])
            or meta["probe"] != config["mode"]):
        raise ValueError("probe evidence mismatch")
    return planner.summary()
