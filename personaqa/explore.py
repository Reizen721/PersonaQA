"""Bounded, visible-only exploration of the local W17 handoff."""

from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
from time import monotonic_ns

from .actions import Gateway, Denied
from .batch import Chromium
from .budget import Ledger, BudgetError
from .bundle import staging
from .capture import write_json
from .contracts import CONTRACT, digest
from .controllers.single import Script, Single, mock_provider, prompt
from .events import new_id
from .explore_browser import ExploreBrowser
from .explore_judge import evaluate
from .explore_replay import SCHEMA, FILES, Frozen, Drift, trajectory, view_hash
from .fixtures.w17 import Fixture
from .providers import ProviderError
from .records import fingerprint
from .snapshot import verify

LIMITS = dict(max_actions=40, max_calls=24, max_seconds=180, max_micros=150_000)
PROMPT_HASH = fingerprint({r: prompt(r) for r in ("A", "B")})


def timestamp():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def append(path, obj):
    with path.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(obj, ensure_ascii=False, allow_nan=False) + "\n")


class Trial:
    """Fixed observation windows, without choosing an operator's navigation."""
    def __init__(self, out, run_id, controller, ledger):
        self.out, self.run_id, self.controller, self.ledger = out, run_id, controller, ledger
        self.dir = out / "traces" / run_id
        self.gateway = Gateway(ledger)
        self.events, self.actions, self.last = [], [], {}
        self.tick = -1
        self.driver = None
        for name in ("actions.jsonl", "events.jsonl"):
            (out / name).touch(exist_ok=False)

    def _charge(self, role, op, count=1):
        token = self.ledger.reserve(actor=role, actions=count, reason=op)
        self.ledger.settle(token, 0)

    def _step(self, role, op, target=None, view=None, signal=None):
        prev = self.last.get(role)
        action = dict(action_id=new_id(), run_id=self.run_id, role=role, op=op, target=target,
                      source="operator" if view else "fixed", signal=signal,
                      view_hash=view_hash(view) if view else None, tick=self.tick,
                      parent_observation=prev["event_id"] if prev else None)
        if isinstance(self.controller, Frozen):
            self.controller.check(action)
        return action

    def _save(self, action, start, event=None, checkpoint=None, result="ok"):
        if event:
            event.update(checkpoint=checkpoint, run_id=self.run_id, actor=event["role"],
                         object_key=CONTRACT["object_key"], evidence_ref=event["screenshot"])
            self.events.append(event)
            self.last[event["role"]] = event
            append(self.out / "events.jsonl", event)
        end = self.driver.home_start_ns if action["op"] == "start" else monotonic_ns()
        action.update(observation_id=event["event_id"] if event else None, result=result,
                      duration_ms=(end-start)//1_000_000)
        self.actions.append(action)
        append(self.out / "actions.jsonl", action)
        if event:
            self.controller.observe(event["role"], event)

    def _start(self):
        for role in ("A", "B", "O"):
            self._charge(role, "start", 2)
            step, start = self._step(role, "start"), monotonic_ns()
            home = self.driver.start(role)
            self._save(step, start, self.driver.login_events[-1], "start_" + role)
            self._save(self._step(role, "home"), self.driver.home_start_ns, home, "before" if role == "O" else None)

    def _refresh(self, role, checkpoint):
        self._charge(role, "observe")
        step, start = self._step(role, "refresh"), monotonic_ns()
        try:
            event = self.driver.perform(role, "refresh", None, self.tick)
        except Exception:
            self._save(step, start, result="error")
            raise
        self._save(step, start, event, checkpoint)

    def _decision(self, role, signal, *, submit=False, wait=False):
        event = self.last[role]
        view = self.gateway.issue(role, event, self.driver.choices(role),
                                  back=self.driver.can_back(role), refresh=self.driver.can_refresh(role),
                                  wait=wait, submit=submit)
        view["tick"] = self.tick
        self.gateway.prepay(role, view["observation_id"])
        decision = self.controller.decide(view, signal)
        target = self.gateway.consume(role, decision)
        op = decision["op"]
        step = self._step(role, op, target, view, signal)
        start = monotonic_ns()
        if op in ("abstain", "finish"):
            self._save(step, start)
            return "stop"
        if op == "wait":
            self.site.advance()
            self.tick += 1
            self._save(step, start)
            return "wait"
        submitted = target and target["kind"] == "button"
        if submitted and role == "A":
            self.tick = 0
        try:
            event = self.driver.perform(role, op, target, self.tick)
        except Exception:
            self._save(step, start, result="error")
            raise
        mark = None
        if submitted:
            mark = "cancel" if role == "A" else "claim"
        elif role == "B" and self.tick < 0 and "候补状态" in event["fields"]:
            mark = "waiting"
        self._save(step, start, event, mark)
        return mark or "navigate"

    def _until(self, role, signal, **window):
        while True:
            result = self._decision(role, signal, **window)
            if result != "navigate":
                return result

    def run(self, browser, site):
        self.site = site
        self.driver = ExploreBrowser(browser, site.url, self.dir)
        with self.driver:
            self._start()
            if self._until("B", "ready") != "waiting":
                return
            if self.last["B"]["fields"].get("关联活动") != CONTRACT["object_key"]:
                return
            if self._until("A", "ready", submit=True) != "cancel":
                return
            if self.last["A"]["fields"].get("报名状态") != "已取消":
                return
            # B found the relevant page independently. Never navigate to it by URL.
            for tick in range(CONTRACT["window"]["deadline_inclusive"]+1):
                self._refresh("O", "reserved" if tick == 2 else "pre"+str(tick))
                self._refresh("B", "poll"+str(tick))
                if tick < 2:
                    if self._until("B", "released", wait=True) != "wait":
                        return
                else:
                    claimed = self._until("B", "deadline", submit=True) == "claim"
            if claimed:
                self._refresh("O", "after")
            self._refresh("A", "a_read")
            if claimed:
                self._refresh("B", "b_read")


def make_controller(method, ledger, provider):
    if method == "script":
        if provider:
            raise ValueError("script does not use a provider")
        return Script(ledger)
    if method == "single":
        return Single(ledger, provider or mock_provider())
    if method == "multi":
        from .controllers.multi import Multi
        return Multi(ledger, provider or mock_provider())
    raise ValueError("unknown controller")


def run(out, case, method, *, provider=None, parent=None, frozen=None, limits=None):
    verify()
    ledger = Ledger(parent=parent, **(LIMITS if limits is None else limits))
    if frozen and (provider or method != "replay"):
        raise ValueError("replay forbids planning")
    controller = frozen or make_controller(method, ledger, provider)
    provider = controller.provider
    log_start = len(provider.log) if provider else 0
    fixture = Fixture(case)
    if frozen and fixture.reset_hash != frozen.info["reset_hash"]:
        raise Drift("initial fixture changed")
    meta = dict(schema_version=SCHEMA, engine="browser", mode="explore", scenario="w17",
                run_id=new_id(), case=case, controller=method, started_utc=timestamp(),
                contract_hash=digest(CONTRACT), reset_hash=fixture.reset_hash,
                provider=provider.name if provider else None, model=provider.model if provider else None,
                prompt_hash=PROMPT_HASH if provider else None, probe="fixed",
                browser_version=None, status="incomplete", error=None, blind_eligible=False)
    with staging(Path(out), meta) as work:
        trial = Trial(work, meta["run_id"], controller, ledger)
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
        if hasattr(controller, "coordinator"):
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
                       and fixture.instance_id != frozen.info["instance_id"] and not decisions)
            meta.update(source_run_id=frozen.info["run_id"], source_hash=frozen.info["trajectory_hash"],
                        replay="REPRODUCED" if matched else "DRIFT" if meta["error"] in (None, "DRIFT") else "ERROR")
        write_json(work/"budget.json", budget)
        write_json(work/"session.json", trial.driver.metadata if trial.driver else {})
        write_json(work/"decisions.json", decisions)
        write_json(work/"findings.json", assessment["findings"])
        meta["files"] = {name: sha256((work/name).read_bytes()).hexdigest() for name in FILES}
    return meta


def replay(source, out):
    if Path(out).resolve().is_relative_to(Path(source).resolve()):
        raise ValueError("choose a separate replay directory")
    frozen = Frozen(source)
    return run(out, frozen.info["case"], "replay", frozen=frozen)
