"""Bounded exploration with prospectively scheduled evidence windows."""
from hashlib import sha256
import json
from pathlib import Path

from . import Planner, validate, verify_choices
from ..actions import Gateway, Denied
from ..batch import Chromium
from ..budget import Ledger, BudgetError
from ..bundle import staging
from ..capture import write_json
from ..contracts import CONTRACT, digest
from ..controllers.single import mock_provider, prompt, observation
from ..controllers.multi import Multi, business_event
from ..controllers.single import SIGNALS
from ..coordinator import Coordinator
from ..events import new_id, STEPS
from ..explore import Trial, timestamp, make_controller, LIMITS
from ..explore_browser import ExploreBrowser
from ..explore_judge import evaluate
from ..explore_replay import SCHEMA, FILES, Frozen, Drift, trajectory, read
from ..fixtures.w17 import Fixture
from ..providers import ProviderError
from ..records import fingerprint
from ..snapshot import verify

TREATMENTS = ("control", "no_readback", "no_coordination", "no_persona", "reverse")
PERSONA = {"A": "你习惯先核对活动号，确认一次后不重复操作。",
           "B": "你初次使用这个站点，倾向于先看直白的入口，再查看不熟悉的栏目。"}


def instructions(role, treatment):
    return prompt(role) + ("" if treatment == "no_persona" else "\n" + PERSONA[role])


def prompt_digest(method, treatment):
    return fingerprint({r: instructions(r, treatment) if method == "multi" else prompt(r) for r in "AB"})


class WindowCoordinator(Coordinator):
    def skip(self, role, tick):
        """Close a clock barrier explicitly. This emits no sampled event."""
        with self._lock:
            self._check(self._phase == "window" and role in ("O", "B") and tick in range(3))
            if tick != self._tick:
                self._check(self._observed == {"O", "B"} and tick == self._tick + 1, "OUT_OF_ORDER")
                self._observed.clear()
                self._tick = tick
            self._check(role not in self._observed, "DUPLICATE_EVENT")
            self._observed.add(role)
            self._epoch += 1
            self.log.append(dict(role=role, event="skipped", tick=tick, epoch=self._epoch, phase=self._phase))


class SamplingMulti(Multi):
    def __init__(self, ledger, provider, treatment):
        super().__init__(ledger, provider)
        self.treatment = treatment
        self.dispatch = []
        self.coordinator = None if treatment == "no_coordination" else WindowCoordinator(ledger)

    def observe(self, role, event):
        if self.coordinator:
            super().observe(role, event)
        elif role in self.agents:
            self.agents[role].observe(observation(role, event))

    def decide(self, view, signal):
        role = view["actor"]
        if self.coordinator:
            epoch = self.coordinator.admit(role, signal, view["tick"])
        actor = self.agents[role]
        request = actor.request(view, signal)
        request["instructions"] = instructions(role, self.treatment)
        if not self.coordinator:
            request["signal"] = "无角色间消息"
        self.dispatch.append(dict(actor=role, signal=request["signal"], request_hash=fingerprint(request),
                                  instructions_hash=fingerprint(request["instructions"])))
        decision = self.provider.decide(request, self.ledger)
        if self.coordinator:
            self.coordinator.confirm(epoch)
        actor.record(view, decision)
        previous = self.switches[-1]["to"] if self.switches else None
        if role != previous:
            self.switches.append(dict(previous=previous, to=role))
        return decision


class WindowGateway(Gateway):
    """A wait cannot buy a free refresh. All extra reads must pass the planner."""
    def issue(self, role, event, choices, **kw):
        if kw["wait"] or role == "B" and kw["submit"]:
            kw.update(back=False, refresh=False)
            choices = [c for c in choices if c["kind"] == "button" and kw["submit"]]
        return super().issue(role, event, choices, **kw)


class ProbeTrial(Trial):
    def __init__(self, out, run_id, controller, ledger, planner, treatment):
        super().__init__(out, run_id, controller, ledger)
        self.gateway = WindowGateway(ledger)
        self.planner, self.treatment = planner, treatment

    def _optional(self, slot, available=True):
        role = STEPS[slot][0]
        if self.planner.select(slot, available=available):
            self._refresh(role, slot)
            self.planner.observe(slot, self.last[role])
        elif slot not in ("a_read", "b_read") and getattr(self.controller, "coordinator", None):
            self.controller.coordinator.skip(role, self.tick)

    def _order(self, *slots):
        return slots[::-1] if self.planner.reverse else slots

    def run(self, browser, site):
        self.site = site
        self.driver = ExploreBrowser(browser, site.url, self.dir)
        with self.driver:
            self._start()
            ready = (self._until("B", "ready") == "waiting" and
                     self.last["B"]["fields"].get("关联活动") == CONTRACT["object_key"])
            if not ready and self.treatment != "no_coordination":
                return
            if self._until("A", "ready", submit=True) != "cancel":
                return
            if self.last["A"]["fields"].get("报名状态") != "已取消" or not ready:
                return
            for tick in (0, 1):
                for slot in self._order("pre"+str(tick), "poll"+str(tick)):
                    self._optional(slot)
                if self._until("B", "released", wait=True) != "wait":
                    return
            for slot in self._order("reserved", "poll2"):
                if slot == "poll2":
                    self._refresh("B", slot)
                else:
                    self._optional(slot)
            claimed = self._until("B", "deadline", submit=True) == "claim"
            if claimed:
                self._refresh("O", "after")
            for slot in self._order("a_read", "b_read"):
                self._optional(slot, self.treatment != "no_readback" and (claimed or slot != "b_read"))


def run(out, case, method, *, provider=None, parent=None, frozen=None, limits=None,
        probe="fixed", reads=7, seed=17, treatment="control"):
    verify()
    ledger = Ledger(parent=parent, **(LIMITS if limits is None else limits))
    if frozen and (provider or method != "replay"):
        raise ValueError("replay forbids planning")
    if treatment not in TREATMENTS or treatment in ("no_coordination", "no_persona") and not (method == "multi" or frozen):
        raise ValueError("unsupported probe treatment")
    validate(probe, reads, seed)
    if frozen:
        controller = frozen
    elif method == "multi":
        controller = SamplingMulti(ledger, provider or mock_provider(), treatment)
    else:
        controller = make_controller(method, ledger, provider)
    provider = controller.provider
    log_start = len(provider.log) if provider else 0
    fixture = Fixture(case)
    if frozen and fixture.reset_hash != frozen.info["reset_hash"]:
        raise Drift("initial fixture changed")
    meta = dict(schema_version=SCHEMA, engine="browser", mode="explore", scenario="w17",
                run_id=new_id(), case=case, controller=method, started_utc=timestamp(),
                contract_hash=digest(CONTRACT), reset_hash=fixture.reset_hash,
                provider=provider.name if provider else None, model=provider.model if provider else None,
                prompt_hash=prompt_digest(method, treatment) if provider else None,
                probe=probe, treatment=treatment,
                browser_version=None, status="incomplete", error=None, blind_eligible=False)
    with staging(Path(out), meta) as work:
        planner = Planner(probe, reads, seed, path=work/"probes.jsonl", reverse=treatment == "reverse")
        trial = ProbeTrial(work, meta["run_id"], controller, ledger, planner, treatment)
        runtime = Chromium()
        try:
            with runtime.stack, fixture as site:
                try:
                    browser = runtime.acquire()
                    meta.update(browser_version=browser.version, instance_id=fixture.instance_id)
                    trial.run(browser, site)
                finally:
                    runtime.close_browser()
            if ledger.remaining_seconds() <= 0:
                raise BudgetError("TIME_LIMIT")
            meta["status"] = "complete"
        except (ProviderError, Denied, BudgetError, Drift) as exc:
            meta.update(error=exc.code, status="stopped" if isinstance(exc, BudgetError) else "error")
        except Exception as exc:
            meta.update(error="EXECUTION_"+type(exc).__name__, status="error")
        meta["probe_plan"] = planner.summary()
        meta["probe_sha256"] = sha256((work/"probes.jsonl").read_bytes()).hexdigest()
        if isinstance(controller, SamplingMulti):
            meta["dispatch"] = controller.dispatch
        if getattr(controller, "coordinator", None):
            if meta["error"]:
                controller.coordinator.cancel(meta["error"])
            meta["coordination"] = controller.coordinator.log
        events, actions = trial.events, trial.actions
        assessment = evaluate(events, run_id=trial.run_id)
        if meta["status"] != "complete" and assessment["verdict"] != "FAIL":
            assessment.update(verdict="ERROR" if meta["status"]=="error" else "UNKNOWN",
                              reason=meta["error"])
        decisions = provider.log[log_start:] if provider else []
        budget = ledger.snapshot()
        meta.update(verdict=assessment["verdict"], reason=assessment["reason"],
                    browser_closed=bool(runtime.browser and not runtime.browser.is_connected()),
                    observations=len(events), steps=len(actions), actions=budget["actions"],
                    calls=budget["calls"], model_calls=sum(d["inference"] != "NOT_RUN" for d in decisions),
                    model_responses=sum(d["inference"] == "LIVE" for d in decisions),
                    charged_micros=budget["charged_micros"], held_micros=budget["held_micros"],
                    trajectory_hash=trajectory(events, actions), switches=controller.switches,
                    finished_utc=timestamp())
        if frozen:
            matched = (meta["status"] == "complete" and meta["trajectory_hash"] == frozen.info["trajectory_hash"]
                       and meta["verdict"] == frozen.info["verdict"] and frozen.index == len(frozen.actions)
                       and fixture.instance_id != frozen.info["instance_id"] and not decisions
                       and meta["probe_plan"] == frozen.info["probe_plan"])
            meta.update(source_run_id=frozen.info["run_id"], source_hash=frozen.info["trajectory_hash"],
                        replay="REPRODUCED" if matched else "DRIFT" if meta["error"] in (None, "DRIFT") else "ERROR")
        write_json(work/"budget.json", budget)
        write_json(work/"session.json", trial.driver.metadata if trial.driver else {})
        write_json(work/"decisions.json", decisions)
        write_json(work/"findings.json", assessment["findings"])
        meta["files"] = {name: sha256((work/name).read_bytes()).hexdigest() for name in FILES}
    return meta


def _verify_dispatch(root, info, events, actions):
    treatment = info["treatment"]
    coordinated = treatment != "no_coordination"
    if coordinated != ("coordination" in info):
        raise ValueError("coordination mismatch")
    decisions = json.loads((root/"decisions.json").read_bytes())
    calls = [x for x in decisions if x["status"] == "OK"]
    operators = [a for a in actions if a["source"] == "operator"]
    if len(calls) != len(operators):
        raise ValueError("dispatch count mismatch")
    expected = [dict(actor=a["role"], signal=SIGNALS[a["signal"]] if coordinated else "无角色间消息",
                     request_hash=d["request_hash"], instructions_hash=fingerprint(instructions(a["role"], treatment)))
                for a, d in zip(operators, calls)]
    if info["dispatch"] != expected:
        raise ValueError("operator prompt or signal mismatch")
    if not coordinated:
        return
    # Reconstruct barriers from the evidence stream, including genuine skips.
    coordinator = WindowCoordinator(Ledger())
    observations = {e["event_id"]: e for e in events}
    schedule = Planner("fixed", 7, 0, reverse=treatment == "reverse").sequence
    order = list(schedule[:4]) + (["poll2", "reserved"] if treatment == "reverse" else ["reserved", "poll2"])
    actual = {e["checkpoint"] for e in events}
    def skip_to(tick):
        while order and STEPS[order[0]][1] <= tick and order[0] not in actual:
            slot = order.pop(0)
            coordinator.skip(STEPS[slot][0], STEPS[slot][1])
    for a in actions:
        if a["source"] == "operator":
            skip_to(a["tick"])
            coordinator.confirm(coordinator.admit(a["role"], a["signal"], a["tick"]))
        if a["observation_id"]:
            e = observations[a["observation_id"]]
            mark = e["checkpoint"]
            transition = business_event(mark)
            if transition == "sampled":
                skip_to(e["tick"])
                if not order or order.pop(0) != mark:
                    raise ValueError("unexpected window order")
            if transition:
                coordinator.signal(e["role"], transition, e["tick"])
    if coordinator.log != info["coordination"]:
        raise ValueError("coordination evidence changed")


def inspect(root, frozen=None):
    root = Path(root)
    info, events, actions = read(root) if frozen is None else (frozen.info, frozen.events, frozen.actions)
    try:
        method, treatment = info["controller"], info["treatment"]
        verify_choices(root, info, events)
        if (treatment not in TREATMENTS or
                treatment in ("no_coordination", "no_persona") and method not in ("multi", "replay")
                or info["prompt_hash"] != (prompt_digest(method, treatment) if info["provider"] else None)
                or sha256((root/"probes.jsonl").read_bytes()).hexdigest() != info["probe_sha256"]):
            raise ValueError("probe configuration changed")
        assessment = evaluate(events, run_id=info["run_id"])
        if (any(info[k] != assessment[k] for k in ("verdict", "reason"))
                or assessment["findings"] != json.loads((root/"findings.json").read_bytes())):
            raise ValueError("probe verdict drift")
        if method == "multi":
            _verify_dispatch(root, info, events, actions)
        elif "dispatch" in info or "coordination" in info:
            raise ValueError("unexpected multi-agent signals")
        return info, events, actions
    except (KeyError, TypeError, AttributeError, IndexError, OSError) as exc:
        raise ValueError("invalid probe manifest") from exc


def replay(source, out):
    if Path(out).resolve().is_relative_to(Path(source).resolve()):
        raise ValueError("choose a separate replay directory")
    frozen = Frozen(source)
    plan = inspect(source, frozen)[0]["probe_plan"]
    return run(out, frozen.info["case"], "replay", frozen=frozen, probe=plan["mode"],
               reads=plan["reads"], seed=plan["seed"], treatment=frozen.info["treatment"])
