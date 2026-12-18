"""One-use capabilities tied to the actor and current observation, never a URL."""

from copy import deepcopy
from secrets import token_hex
from threading import RLock

from .policy import ROLES, visible, permitted, valid_action


class Denied(ValueError):
    def __init__(self, code):
        self.code = code
        super().__init__(code)


class Gateway:
    def __init__(self, ledger):
        self.ledger = ledger
        self._active = {}
        self._prepaid = {}
        self._used = set()
        self._lock = RLock()

    def _deny(self, code):
        self.ledger.stop(code)
        raise Denied(code)

    def invalidate(self):
        with self._lock:
            self._active.clear()
            self._prepaid.clear()

    def issue(self, role, event, choices, *, back=False, refresh=False, wait=False, submit=False):
        with self._lock:
            if role not in ROLES or event.get("role") != role:
                self._deny("UNAUTHORIZED")
            obs = "v" + token_hex(6)
            targets = {}
            for choice in choices:
                if permitted(role, choice, event, submit and role not in self._used):
                    targets["a" + token_hex(3)] = dict(choice)
            ops = ["finish", "abstain"]
            if targets:
                ops.append("choose")
            if back:
                ops.append("back")
            if refresh:
                ops.append("refresh")
            if wait and role == "B":
                ops.append("wait")
            self._active[role] = (obs, targets, tuple(ops))
            return {**visible(role, event), "observation_id": obs, "ops": ops,
                    "choices": [dict(target_id=k, **t) for k, t in targets.items()]}

    def prepay(self, role, observation_id):
        """No model may be asked to decide an action the budget cannot admit."""
        with self._lock:
            if role not in self._active or self._active[role][0] != observation_id:
                self._deny("STALE_OBSERVATION")
            if self._prepaid.get(role) == observation_id:
                self._deny("INVALID_ACTION")
            charge = self.ledger.reserve(actor=role, actions=1, reason="decision")
            self.ledger.settle(charge, 0)
            self._prepaid[role] = observation_id

    def consume(self, role, decision):
        """Charge before dispatch. Failed or uncertain submissions cannot be retried."""
        with self._lock:
            if role not in ROLES:
                self._deny("UNAUTHORIZED")
            if not valid_action(decision):
                self._deny("INVALID_ACTION")
            current = self._active.pop(role, None)
            if not current or decision["observation_id"] != current[0]:
                self._deny("STALE_OBSERVATION")
            _, targets, ops = current
            op = decision["op"]
            if op not in ops:
                self._deny("UNAVAILABLE")
            target = targets.get(decision.get("target_id"))
            if op == "choose" and not target:
                self._deny("UNAUTHORIZED")
            paid = self._prepaid.pop(role, None) == current[0]
            # Even a prepaid action must pass the wall clock and cancellation checks.
            charge = self.ledger.reserve(actor=role, actions=int(not paid), reason=op)
            self.ledger.settle(charge, 0)
            if target and target["kind"] == "button":
                self._used.add(role)
                self.invalidate()
            elif op == "wait":
                self.invalidate()
            return deepcopy(target)
