"""Pinned Responses API. No redirects, proxy discovery, external tools or server-side storage."""

from http.client import HTTPSConnection, HTTPException
import json
import os
import re

from . import Provider, ProviderError, unique_fields

MODEL = "gpt-5.4-mini-2026-03-17"
# USD per 1M input, cached input, and output tokens, in thousandths of a dollar.
# https://developers.openai.com/api/docs/models/gpt-5.4-mini
PRICES = {MODEL: (750, 75, 4500)}
MAX_OUTPUT = 160


def cost(model, inputs, cached, outputs):
    if model not in PRICES:
        return None
    if (not all(type(n) is int and n >= 0 for n in (inputs, cached, outputs))
            or cached > inputs):
        raise ProviderError("USAGE_UNKNOWN")
    a, b, c = PRICES[model]
    return ((inputs - cached)*a + cached*b + outputs*c + 999) // 1000


def response_body(model, request):
    v = request["view"]
    options = [op for op in v["ops"] if op != "choose"]
    options.extend("choose:" + c["target_id"] for c in v["choices"])
    props = dict(action={"type": "string", "enum": options},
                 observation_id={"type": "string", "enum": [v["observation_id"]]})
    schema = dict(type="object", properties=props, additionalProperties=False, required=list(props))
    instructions = request["instructions"]
    context = {k: request[k] for k in ("view", "memory", "signal") if k in request}
    content = json.dumps(context, ensure_ascii=False, separators=(",", ":"))
    body = dict(model=model, instructions=instructions, input=content, store=False,
                service_tier="default", reasoning={"effort": "none"}, max_output_tokens=MAX_OUTPUT,
                text={"format": dict(type="json_schema", strict=True, name="action", schema=schema)})
    return json.dumps(body, ensure_ascii=False, allow_nan=False).encode("utf-8")


class OpenAI(Provider):
    name = "openai"
    live = True

    def __init__(self, *, model=MODEL, retries=1):
        super().__init__(retries=retries)
        self.model = model
        # Read once in the launcher, before Playwright can inherit an API secret.
        key = os.environ.pop("OPENAI_API_KEY", "").strip()
        if not re.fullmatch(r"sk-[A-Za-z0-9_-]{24,}", key):
            raise ProviderError("CREDENTIAL_MISSING")
        self._key = key

    def prepare(self, request):
        body = response_body(self.model, request)
        if len(body) > 16_384:
            raise ProviderError("INPUT_LIMIT")
        # One token per UTF-8 byte covers text and serialized schema. Extra slack
        # covers message framing. No images, continuations, tools or reasoning calls.
        return body, cost(self.model, len(body)+2048, 0, MAX_OUTPUT)

    def invoke(self, body, timeout, entry):
        connection = HTTPSConnection("api.openai.com", timeout=timeout)
        entry.update(inference="ATTEMPTED")
        try:
            connection.request("POST", "/v1/responses", body=body,
                               headers={"Authorization": "Bearer "+self._key,
                                        "Content-Type": "application/json"})
            response = connection.getresponse()
            entry["http_status"] = response.status
            raw = response.read(1_000_000)
        except HTTPException:
            raise ProviderError("DISCONNECTED") from None
        finally:
            connection.close()
        if response.status != 200:
            # Never persist a raw API exception, error body or request headers.
            code = {400: "BAD_REQUEST", 401: "AUTH_ERROR", 403: "ACCESS_DENIED",
                    404: "MODEL_UNAVAILABLE", 429: "BUSY"}.get(response.status)
            if response.status == 429:
                try:
                    if json.loads(raw)["error"]["code"] == "insufficient_quota":
                        code = "QUOTA"
                except (ValueError, KeyError, TypeError):
                    pass
            raise ProviderError(code or ("BUSY" if response.status >= 500 else "HTTP_ERROR"))
        try:
            obj = json.loads(raw, object_pairs_hook=unique_fields)
            if obj.get("model") != self.model:
                raise ProviderError("MODEL_DRIFT")
            usage = obj.get("usage")
            if not isinstance(usage, dict):
                raise ProviderError("USAGE_UNKNOWN")
            inputs, outputs = usage.get("input_tokens"), usage.get("output_tokens")
            cached = usage.get("input_tokens_details", {}).get("cached_tokens", 0)
            amount = cost(self.model, inputs, cached, outputs)
            entry.update(inference="LIVE", input_tokens=inputs, cached_tokens=cached, output_tokens=outputs,
                         actual_micros=amount)
            if obj["status"] != "completed":
                raise ProviderError("INCOMPLETE_RESPONSE")
            parts = [p for item in obj["output"] if item["type"] == "message" for p in item["content"]]
            if any(p["type"] == "refusal" for p in parts):
                raise ProviderError("REFUSAL")
            if len(parts) != 1 or parts[0]["type"] != "output_text":
                raise ProviderError("INVALID_OUTPUT")
            data = json.loads(parts[0]["text"], object_pairs_hook=unique_fields)
            if type(data) is not dict or set(data) != {"observation_id", "action"}:
                raise ProviderError("INVALID_OUTPUT")
            option = data.pop("action")
            if option not in json.loads(body)["text"]["format"]["schema"]["properties"]["action"]["enum"]:
                raise ProviderError("INVALID_OUTPUT")
            data["op"], _, target = option.partition(":")
            if target:
                data["target_id"] = target
            return data
        except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
            raise ProviderError("INVALID_OUTPUT") from None
