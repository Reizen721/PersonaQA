"""Explicit opt-in transport for exactly the two fixed, independent W17 requests."""

from datetime import datetime, timezone
from hashlib import sha256
from http.client import HTTPSConnection, HTTPException
import json
from pathlib import Path
from time import monotonic

from . import draft
from .budget import Ledger, BudgetError
from .providers import ProviderError, unique_fields
from .providers.openai import OpenAI, MODEL, PRICES, cost


MAX_OUTPUT = 6500


def _timestamp():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def _body(request):
    instructions, payload, schema = request
    content = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    body = dict(model=MODEL, instructions=instructions, input=content, store=False,
                service_tier="default", reasoning={"effort": "none"}, max_output_tokens=MAX_OUTPUT,
                text=dict(format=dict(type="json_schema", strict=True, name="w17_draft", schema=schema)))
    return json.dumps(body, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf8")


def _decode(status, raw, entry):
    if status != 200:
        code = {400: "BAD_REQUEST", 401: "AUTH_ERROR", 403: "ACCESS_DENIED",
                404: "MODEL_UNAVAILABLE", 429: "BUSY"}.get(status)
        if status == 429:
            try:
                if json.loads(raw, object_pairs_hook=unique_fields)["error"]["code"] == "insufficient_quota":
                    code = "QUOTA"
            except (ValueError, KeyError, TypeError, RecursionError):
                pass
        raise ProviderError(code or ("BUSY" if status >= 500 else "HTTP_ERROR"))
    try:
        obj = json.loads(raw, object_pairs_hook=unique_fields)
        if obj.get("model") != MODEL:
            raise ProviderError("MODEL_DRIFT")
        usage = obj.get("usage")
        if not isinstance(usage, dict) or not isinstance(usage.get("input_tokens_details", {}), dict):
            raise ProviderError("USAGE_UNKNOWN")
        inputs, outputs = usage.get("input_tokens"), usage.get("output_tokens")
        cached = usage.get("input_tokens_details", {}).get("cached_tokens", 0)
        amount = cost(MODEL, inputs, cached, outputs)
        if amount is None:
            raise ProviderError("NO_QUOTE")
        entry.update(inference="LIVE", input_tokens=inputs, cached_tokens=cached, output_tokens=outputs,
                     actual_micros=amount)
        if obj.get("status") != "completed":
            raise ProviderError("INCOMPLETE_RESPONSE")
        parts = [p for item in obj["output"] if item["type"] == "message" for p in item["content"]]
        if any(p["type"] == "refusal" for p in parts):
            raise ProviderError("REFUSAL")
        if len(parts) != 1 or parts[0]["type"] != "output_text":
            raise ProviderError("INVALID_OUTPUT")
        doc = json.loads(parts[0]["text"], object_pairs_hook=unique_fields)
        draft._index(doc)
        return doc
    except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
        raise ProviderError("INVALID_OUTPUT") from None


class _Extractor(OpenAI):
    """Reuse the official client's credential handling, with a distinct response grammar."""

    def invoke(self, body, timeout, entry):
        connection = HTTPSConnection("api.openai.com", timeout=timeout)
        try:
            connection.request("POST", "/v1/responses", body=body,
                               headers={"Authorization": "Bearer " + self._key,
                                        "Content-Type": "application/json"})
            response = connection.getresponse()
            entry["http_status"] = response.status
            raw = response.read(1_000_000)
        finally:
            connection.close()
        return _decode(response.status, raw, entry)


def generate(out: Path, max_micros: int) -> dict:
    """Each retry is separately admitted. Unknown charges remain frozen on exit."""
    if type(max_micros) is not int or max_micros <= 0:
        raise ValueError("live draft requires a positive integer micro-USD limit")
    out = Path(out).resolve()
    expected = draft.requests()
    ledger = Ledger(max_calls=4, max_actions=4, max_seconds=240, max_micros=max_micros,
                    actors=("coordinator",))
    audit = dict(schema_version="w17.draft.live.1", status="incomplete", provider="openai",
                 started_utc=_timestamp(), ended_utc=None, model=MODEL, prices=PRICES.get(MODEL),
                 max_output_tokens=MAX_OUTPUT, prompt_hash=draft._digest(expected),
                 calls=[], result_hash=None, error=None)
    client = None
    started = False
    position = 0

    def save():
        audit["budget"] = ledger.snapshot()
        temp = out / ".live.tmp"
        with temp.open("x", encoding="utf8") as stream:
            json.dump(audit, stream, ensure_ascii=False, indent=2, allow_nan=False)
        temp.replace(out / "live.json")

    def ask(instructions, payload, schema):
        nonlocal started, client, position
        # draft.generate has already claimed a fresh output directory here.
        started = True
        key = draft._digest((instructions, payload, schema))
        if position >= len(expected) or key != draft._digest(expected[position]):
            raise ProviderError("UNAUTHORIZED")
        # Serialize only our private fixed copy, never caller-supplied data.
        body = _body(expected[position])
        upper = cost(MODEL, len(body)+2048, 0, MAX_OUTPUT)
        if client is None:
            client = _Extractor(model=MODEL, retries=1)
        for number in (1, 2):
            token = ledger.reserve(actor="coordinator", calls=1, actions=1, micros=upper,
                                   reason="model" if number == 1 else "retry")
            entry = dict(perspective=position+1, attempt=number, reservation=token,
                         request_hash=key, body_sha256=sha256(body).hexdigest(), input_bytes=len(body),
                         reserved_micros=upper, actual_micros=None, inference="NOT_RUN",
                         status="PENDING", started_utc=_timestamp())
            audit["calls"].append(entry)
            start = monotonic()
            try:
                remaining = ledger.remaining_seconds()
                if remaining <= 0:
                    entry["actual_micros"] = 0
                    raise ProviderError("TIME_LIMIT")
                entry.update(inference="ATTEMPTED")
                save()
                try:
                    result = client.invoke(body, min(60, remaining), entry)
                except (OSError, HTTPException):
                    raise ProviderError("DISCONNECTED") from None
                entry.update(status="OK", result_hash=draft._digest(result))
                position += 1
                return result
            except ProviderError as error:
                entry["status"] = error.code
                if error.code in ("DISCONNECTED", "BUSY"):
                    if number == 1:
                        continue
                    raise ProviderError("RETRIES_EXHAUSTED") from None
                raise
            finally:
                entry["duration_ms"] = int((monotonic() - start)*1000)
                ledger.settle(token, entry["actual_micros"])
                save()
                if ledger.remaining_seconds() <= 0:
                    raise BudgetError("TIME_LIMIT")

    try:
        manifest = draft.generate(out, ask=ask)
        if position != 2 or manifest["prompt_hash"] != audit["prompt_hash"]:
            raise ProviderError("UNAUTHORIZED")
        audit.update(status="complete", result_hash=draft._digest(manifest), files=manifest["files"])
    except (ProviderError, BudgetError) as error:
        audit["error"] = error.code
        ledger.stop(error.code)
        raise
    except Exception:
        if not started:
            raise
        audit["error"] = "DRAFT_ERROR"
        ledger.stop("DRAFT_ERROR")
        raise ProviderError("DRAFT_ERROR") from None
    finally:
        if started:
            audit["ended_utc"] = _timestamp()
            save()
    return dict(manifest, provider="openai", model=MODEL, calls=len(audit["calls"]),
                budget=audit["budget"], result_hash=audit["result_hash"])
