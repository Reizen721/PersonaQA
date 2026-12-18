"""Pluggable decision sources. Simulated decisions never count as live inference."""

from copy import deepcopy
import json
from time import monotonic

from ..policy import valid_action
from ..records import fingerprint


class ProviderError(RuntimeError):
    def __init__(self, code):
        self.code = code
        super().__init__(code)


def unique_fields(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate key")
        result[key] = value
    return result


def parse(value):
    try:
        if isinstance(value, str):
            value = json.loads(value, object_pairs_hook=unique_fields)
        if not valid_action(value):
            raise ValueError("invalid decision")
        return dict(value)
    except (ValueError, TypeError, RecursionError):
        raise ProviderError("INVALID_OUTPUT") from None


class Provider:
    name = "mock"
    model = None
    live = False

    def __init__(self, *, retries=0):
        if type(retries) is not int or not 0 <= retries <= 2:
            raise ValueError("invalid retry limit")
        self.retries = retries
        self.log = []

    def prepare(self, request):
        return deepcopy(request), 0

    def invoke(self, body, timeout, entry):
        raise NotImplementedError

    def decide(self, request, ledger):
        actor = request["view"]["actor"]
        body, upper = self.prepare(request)
        for number in range(self.retries + 1):
            token = ledger.reserve(actor=actor, calls=1, actions=int(number > 0),
                                   micros=upper, reason="retry" if number else "model")
            entry = dict(actor=actor, provider=self.name, model=self.model, attempt=number+1,
                         reservation=token, request_hash=fingerprint(request),
                         reserved_micros=upper, actual_micros=None if self.live else 0,
                         inference="NOT_RUN", status="PENDING")
            self.log.append(entry)
            start = monotonic()
            try:
                remaining = ledger.remaining_seconds()
                if remaining <= 0:
                    entry.update(actual_micros=0)
                    raise ProviderError("TIME_LIMIT")
                result = self.invoke(body, min(25, remaining), entry)
                decision = parse(result)
                view = request["view"]
                if decision["observation_id"] != view["observation_id"]:
                    raise ProviderError("STALE_OBSERVATION")
                if decision["op"] not in view["ops"]:
                    raise ProviderError("UNAVAILABLE")
                if decision["op"] == "choose" and not any(
                        c["target_id"] == decision["target_id"] for c in view["choices"]):
                    raise ProviderError("UNAUTHORIZED")
                entry.update(status="OK", decision=decision)
                return decision
            except (OSError, ProviderError) as exc:
                code = exc.code if isinstance(exc, ProviderError) else "DISCONNECTED"
                entry["status"] = code
                retryable = code in ("DISCONNECTED", "BUSY")
                if number < self.retries and retryable:
                    continue
                if retryable and number:
                    code = "RETRIES_EXHAUSTED"
                ledger.stop(code)
                raise ProviderError(code) from None
            finally:
                entry["duration_ms"] = int((monotonic()-start)*1000)
                ledger.settle(token, entry["actual_micros"])


class Recording(Provider):
    """Recorded strict replies or decisions rebound to visible control labels."""
    name = "recording"

    def __init__(self, replies, **kwargs):
        super().__init__(**kwargs)
        self.replies = iter(replies)

    def invoke(self, body, timeout, entry):
        try:
            value = next(self.replies)
        except StopIteration:
            raise ProviderError("RECORDING_EXHAUSTED") from None
        if isinstance(value, BaseException):
            raise value
        if callable(value):
            return value(body)
        return value


class Fake(Provider):
    def __init__(self, handler, **kwargs):
        super().__init__(**kwargs)
        self.handler = handler

    def invoke(self, body, timeout, entry):
        return self.handler(body)
