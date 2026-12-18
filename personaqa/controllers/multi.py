"""Per-role memory and a stateless observer, with one budget for the entire trial."""

from copy import deepcopy
from .single import SIGNALS, prompt, remember, available_view, observation
from ..actions import Denied
from ..coordinator import Coordinator


class Operator:
    def __init__(self, role):
        self.role = role
        self.memory = []
        self.current = None

    def observe(self, observation):
        if observation["actor"] != self.role:
            raise Denied("UNAUTHORIZED")
        self.current = deepcopy(observation)

    def request(self, view, signal):
        if not self.current or any(view[k] != v for k, v in self.current.items() if k != "note"):
            raise Denied("STALE_OBSERVATION")
        safe = {k: deepcopy(view[k]) for k in
                ("actor", "heading", "fields", "readable", "observation_id", "ops", "tick")}
        safe["choices"] = [{k: c[k] for k in ("kind", "label", "target_id")} for c in view["choices"]]
        return dict(view=available_view(safe, self.current, self.memory),
                    signal=SIGNALS[signal], instructions=prompt(self.role),
                    memory=deepcopy(self.memory))

    def record(self, view, response):
        self.memory = (self.memory + [remember(view, response)])[-12:]


def business_event(checkpoint):
    if not checkpoint:
        return None
    if checkpoint.startswith("start_"):
        return "login"
    if checkpoint in ("before", "waiting"):
        return "prepared"
    if checkpoint in ("after", "a_read", "b_read"):
        return "read"
    if checkpoint in ("pre0", "poll0", "pre1", "poll1", "reserved", "poll2"):
        return "sampled"
    return {"cancel": "released", "claim": "claimed"}[checkpoint]


class Multi:
    name = "multi"

    def __init__(self, ledger, provider):
        self.ledger, self.provider = ledger, provider
        self.agents = {role: Operator(role) for role in ("A", "B")}
        self.coordinator = Coordinator(ledger)
        self.switches = []

    def observe(self, role, event):
        # O contributes typed observations only. No operator receives O's page.
        if role in self.agents:
            self.agents[role].observe(observation(role, event))
        transition = business_event(event.get("checkpoint"))
        if transition:
            self.coordinator.signal(role, transition, event["tick"])

    def decide(self, view, signal):
        role = view["actor"]
        epoch = self.coordinator.admit(role, signal, view["tick"])
        actor = self.agents[role]
        try:
            request = actor.request(view, signal)
            answer = self.provider.decide(request, self.ledger)
            self.coordinator.confirm(epoch)
        except Denied as exc:
            self.coordinator.cancel(exc.code)
            raise
        actor.record(view, answer)
        previous = self.switches[-1]["to"] if self.switches else None
        if role != previous:
            self.switches.append(dict(previous=previous, to=role))
        return answer
