"""Atomic per-run and batch admission. Monetary amounts are integer micro-USD."""

import math
import re
from threading import Lock
from time import monotonic
from uuid import uuid4


_ACTORS = frozenset(("A", "B", "O", "clock", "coordinator", "single", "multi"))
_REASONS = frozenset(("", "start", "observe", "choose", "wait", "back", "refresh", "finish",
                      "abstain", "model", "retry", "decision"))
_LIMITS = {"actions": "ACTION_LIMIT", "calls": "CALL_LIMIT", "micros": "COST_LIMIT"}


class BudgetError(RuntimeError):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def _amount(value):
    return type(value) is int and value >= 0


def _seconds(value):
    return type(value) in (int, float) and math.isfinite(value) and value >= 0


class Ledger:
    """All roles in a run use one ledger. Descendants share their root's lock.

    Reserve a hard upper bound before dispatch. Settle only the monetary part:
    failed attempts still consume actions and calls. An unconfirmed cost remains
    frozen, including in every ancestor. A child refusal never stops a sibling.
    """

    def __init__(self, *, max_actions=40, max_calls=32, max_seconds=180, max_micros=80_000,
                 parent=None, clock=monotonic, actors=_ACTORS):
        self._limits = dict(actions=max_actions, calls=max_calls, micros=max_micros)
        if not all(map(_amount, self._limits.values())) or not _seconds(max_seconds):
            raise ValueError("invalid budget limits")
        if parent is not None and not isinstance(parent, Ledger):
            raise ValueError("invalid parent ledger")
        self._actors = frozenset(actors)
        if not self._actors <= _ACTORS:
            raise ValueError("invalid actor scope")
        self._id = str(uuid4())
        self._lock = parent._lock if parent else Lock()
        self._chain = (self, *parent._chain) if parent else (self,)
        self._clock = parent._clock if parent and clock is monotonic else clock
        self._start = self._clock()
        if not _seconds(self._start):
            raise ValueError("invalid monotonic clock")
        self._elapsed = 0
        self._seconds = max_seconds
        self._used = dict(actions=0, calls=0, micros=0)
        self._charged = self._unknown = self._unknown_count = 0
        self._pending = {}
        self._stopped = None
        self._entries = []

    def _log(self, kind, **data):
        for ledger in self._chain:
            ledger._entries.append(dict(kind=kind, ledger_id=self._id,
                                        elapsed_ms=int(ledger._elapsed * 1000), **data))

    def _stop(self, code):
        if not self._stopped:
            self._stopped = code
            self._log("stop", code=code)

    def _sample(self):
        """Refresh wall-time limits under the same lock as counter admission."""
        for ledger in self._chain:
            now = ledger._clock()
            if not _seconds(now) or now - ledger._start < ledger._elapsed:
                ledger._stop("INVALID_CLOCK")
                continue
            ledger._elapsed = now - ledger._start
            if ledger._elapsed >= ledger._seconds:
                ledger._stop("TIME_LIMIT")
        return next((account._stopped for account in self._chain if account._stopped), None)

    def _deny(self, code, **data):
        self._stop(code)
        self._log("denied", code=code, **data)
        raise BudgetError(code)

    def stop(self, code: str):
        """Latch the first stop cause. No page text or raw provider errors in logs."""
        if not isinstance(code, str) or not re.fullmatch(r"[A-Z][A-Z_0-9]{0,63}", code):
            code = "STOPPED"
        with self._lock:
            self._sample()
            self._stop(code)

    def remaining_seconds(self) -> float:
        with self._lock:
            if self._sample():
                return 0.0
            return min(account._seconds - account._elapsed for account in self._chain)

    def reserve(self, *, actor, actions=0, calls=0, micros=0, reason="") -> str:
        """Return a single-use settlement ID. Use micros=None when no quote exists."""
        with self._lock:
            stopped = self._sample()
            if stopped:
                self._deny(stopped)
            if not isinstance(actor, str) or any(actor not in e._actors for e in self._chain):
                self._deny("UNAUTHORIZED")
            reason = reason if isinstance(reason, str) and reason in _REASONS else "other"
            if micros is None:
                self._deny("NO_QUOTE", actor=actor, reason=reason)
            amounts = dict(actions=actions, calls=calls, micros=micros)
            if not all(map(_amount, amounts.values())):
                self._deny("INVALID_AMOUNT", actor=actor, reason=reason)

            # Do not mutate any scope until every counter in every scope passes.
            for account in self._chain:
                for key, amount in amounts.items():
                    if account._used[key] + amount > account._limits[key]:
                        self._deny(_LIMITS[key], actor=actor, reason=reason,
                                   limit_ledger_id=account._id, **amounts)
            reservation = str(uuid4())
            self._pending[reservation] = (actor, micros)
            for account in self._chain:
                for key, amount in amounts.items():
                    account._used[key] += amount
            self._log("reserve", actor=actor, reason=reason, reservation=reservation, **amounts)
            return reservation

    def settle(self, reservation: str, actual_micros: int | None):
        """Close an in-flight reservation even if the run has since stopped."""
        with self._lock:
            self._sample()
            if not isinstance(reservation, str) or reservation not in self._pending:
                self._deny("INVALID_RESERVATION")
            if actual_micros is not None and not _amount(actual_micros):
                self._deny("INVALID_SETTLEMENT")
            actor, quoted = self._pending.pop(reservation)
            unknown = actual_micros is None
            for account in self._chain:
                if unknown:
                    account._unknown_count += 1
                    account._unknown += quoted
                else:
                    account._used["micros"] += actual_micros - quoted
                    account._charged += actual_micros
            self._log("unknown" if unknown else "settle", actor=actor, reservation=reservation,
                      quoted_micros=quoted, actual_micros=actual_micros)
            if not unknown and actual_micros > quoted:
                # A supplier violated the reserved ceiling. Never hide the incurred cost.
                self._stop("QUOTE_EXCEEDED")
                for account in self._chain[1:]:
                    if account._used["micros"] > account._limits["micros"]:
                        account._stop("COST_LIMIT")
                raise BudgetError("QUOTE_EXCEEDED")

    def snapshot(self) -> dict:
        with self._lock:
            stopped = self._sample()
            return dict(ledger_id=self._id, **self._used,
                        limits=dict(**self._limits, seconds=self._seconds),
                        charged_micros=self._charged, held_micros=self._used["micros"] - self._charged,
                        unknown_count=self._unknown_count, unknown_micros=self._unknown,
                        elapsed_ms=int(self._elapsed * 1000), stopped=stopped,
                        entries=[dict(entry) for entry in self._entries])
