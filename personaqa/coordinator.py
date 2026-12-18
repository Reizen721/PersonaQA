"""Synchronize bounded business events, never page text or agent conversations."""

from threading import RLock
from .actions import Denied

ROLES = frozenset("ABO")


class Coordinator:
    def __init__(self, ledger):
        self.ledger = ledger
        self._lock = RLock()
        self._phase = "setup"
        self._ready = set()
        self._observed = set()
        self._waiting = {}
        self._epoch = 0
        self._tick = -1
        self._stopped = None
        self.log = []

    def cancel(self, code="CANCELLED"):
        with self._lock:
            if not self._stopped:
                self._stopped = code
                self._epoch += 1
                self._waiting.clear()
                self.ledger.stop(code)
                self.log.append(dict(event="stop", code=code, epoch=self._epoch))

    def _check(self, ok, code="UNAUTHORIZED"):
        if self._stopped:
            raise Denied(self._stopped)
        if not ok:
            self.cancel(code)
            raise Denied(code)

    def wait_for(self, actor, dependency):
        with self._lock:
            self._check(actor in ROLES and dependency in ROLES)
            self._waiting[actor] = dependency
            current = dependency
            seen = {actor}
            while True:
                self._check(current not in seen, "DEADLOCK")
                if current not in self._waiting:
                    break
                seen.add(current)
                current = self._waiting[current]

    def signal(self, role, event, tick=-1):
        with self._lock:
            self._check(role in ROLES and type(tick) is int)
            if event == "login":
                self._check(self._phase == "setup" and role not in self._ready and tick == -1)
                self._ready.add(role)
                if self._ready == ROLES:
                    self._phase = "prepare"
            elif event == "prepared":
                self._check(role in ("B", "O") and self._phase == "prepare" and tick == -1)
                self._check(role not in self._observed, "DUPLICATE_EVENT")
                self._observed.add(role)
                if self._observed == {"B", "O"}:
                    self._phase = "ready"
                else:
                    self.wait_for("A", "B" if role == "O" else "O")
            elif event == "released":
                self._check(self._phase == "ready" and role == "A" and tick == 0)
                self._phase, self._tick = "window", 0
                self._observed.clear()
            elif event == "sampled":
                self._check(self._phase == "window" and role in ("B", "O") and tick in range(3))
                if tick != self._tick:
                    self._check(self._observed == {"B", "O"} and tick == self._tick + 1, "OUT_OF_ORDER")
                    self._tick = tick
                    self._observed.clear()
                self._check(role not in self._observed, "DUPLICATE_EVENT")
                self._observed.add(role)
            elif event == "claimed":
                self._check(role == "B" and self._phase == "window" and self._tick == tick == 2
                            and self._observed == {"B", "O"})
                self._phase = "review"
                self._observed.clear()
            elif event == "read":
                if self._phase == "window" and role == "A" and self._tick == tick == 2:
                    self._check(self._observed == {"B", "O"})
                    self._phase = "blocked"
                else:
                    self._check(self._phase == "review" and tick == 2 and role not in self._observed)
                    self._observed.add(role)
                    if self._observed == ROLES:
                        self._phase = "complete"
            else:
                self._check(False)
            self._waiting = {a: d for a, d in self._waiting.items() if d != role}
            self._epoch += 1
            self.log.append(dict(role=role, event=event, tick=tick, epoch=self._epoch, phase=self._phase))

    def admit(self, actor, signal, tick):
        """Validate barriers before inference. Verify the epoch again before dispatch."""
        with self._lock:
            self._check(actor in ("A", "B") and actor not in self._waiting)
            self._check(tick == self._tick)
            if self._phase == "prepare":
                self._check(actor == "B" and signal == "ready")
            elif self._phase == "ready":
                self._check(actor == "A" and signal == "ready")
            else:
                self._check(self._phase == "window" and actor == "B" and self._observed == {"B", "O"})
                self._check(signal == ("deadline" if tick == 2 else "released"))
            return self._epoch

    def confirm(self, epoch):
        with self._lock:
            self._check(epoch == self._epoch, "STALE_OBSERVATION")
            self._epoch += 1
