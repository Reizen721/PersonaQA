"""Session-scoped text/JSON model protocols for the local workbench."""

from __future__ import annotations

from dataclasses import dataclass, field
from http.client import HTTPConnection, HTTPSConnection, HTTPException
from ipaddress import ip_address
import json
import os
import re
from time import monotonic
from urllib.parse import quote, urlencode, urlsplit

from ..providers import Provider, ProviderError, unique_fields
from ..providers.openai import MODEL as PRICED_MODEL, cost


DEFAULT_BASES = {
    "openai": "https://api.openai.com/v1",
    "openai-compatible": "",
    "anthropic": "https://api.anthropic.com/v1",
    "gemini": "https://generativelanguage.googleapis.com/v1beta",
}
PROVIDERS = tuple(DEFAULT_BASES)
MODEL_ENV = "PERSONAQA_MODEL_CONFIG"
MAX_INPUT_BYTES = 16_384
MAX_RESPONSE_BYTES = 1_000_000
DEFAULT_OUTPUT_TOKENS = 2048
MODEL_PATTERN = re.compile(r"[A-Za-z0-9._:/-]{1,160}")
MAX_DISCOVER_MODELS = 512
MAX_DISCOVER_PAGES = 4


def is_loopback(host):
    if host == "localhost":
        return True
    try:
        return ip_address(host).is_loopback
    except ValueError:
        return False


def normalize_base(value):
    if not isinstance(value, str) or not value or len(value) > 800 or any(c.isspace() or ord(c) < 32 for c in value):
        raise ValueError("请输入有效的 API Base URL。")
    try:
        parsed = urlsplit(value)
        port = parsed.port
    except ValueError:
        raise ValueError("请输入有效的 API Base URL。") from None
    if (parsed.scheme not in ("https", "http") or not parsed.hostname or parsed.username is not None
            or parsed.password is not None or "?" in value or "#" in value or "\\" in value
            or (port is not None and port < 1)
            or (parsed.scheme == "http" and not is_loopback(parsed.hostname))):
        raise ValueError("API 地址必须为 HTTPS 或本机回环 HTTP，且不得含账户、查询参数和片段。")
    return value.rstrip("/")


@dataclass(frozen=True)
class ModelConfig:
    """Credentials stay in the server process and its explicitly authorized child."""

    provider: str
    model: str
    base_url: str = ""
    key: str = field(default="", repr=False)

    def __post_init__(self):
        if self.provider not in PROVIDERS:
            raise ValueError("无效的模型提供方。")
        if not isinstance(self.model, str) or not MODEL_PATTERN.fullmatch(self.model):
            raise ValueError("请输入模型 ID。")
        if not isinstance(self.key, str) or len(self.key) > 4096:
            raise ValueError("API 密钥格式无效。")
        key = self.key.strip()
        if any(not 33 <= ord(c) <= 126 for c in key):
            raise ValueError("API 密钥格式无效。")
        base = normalize_base(self.base_url or DEFAULT_BASES[self.provider])
        if key and (key in base or key in self.model):
            raise ValueError("请在单独的密钥字段填写密钥。")
        if not key and self.provider != "openai-compatible":
            raise ValueError("请输入模型 API 密钥。")
        object.__setattr__(self, "base_url", base)
        object.__setattr__(self, "key", key)

    @property
    def price_known(self):
        return (self.provider == "openai" and self.base_url == DEFAULT_BASES["openai"]
                and self.model == PRICED_MODEL)

    @property
    def configured(self):
        return True

    def public(self):
        return {"provider": self.provider, "model": self.model, "base_url": self.base_url,
                "configured": True, "price_known": self.price_known}

    def env_payload(self):
        return json.dumps({"provider": self.provider, "model": self.model, "base_url": self.base_url,
                           "key": self.key}, ensure_ascii=False)

    @classmethod
    def take_environment(cls):
        raw = os.environ.pop(MODEL_ENV, "")
        # Remove every inherited credential before Playwright is launched.
        for name in ("OPENAI_API_KEY", "ANTHROPIC_API_KEY", "GEMINI_API_KEY", "GOOGLE_API_KEY"):
            os.environ.pop(name, None)
        try:
            value = json.loads(raw, object_pairs_hook=unique_fields)
            if not isinstance(value, dict) or set(value) != {"provider", "model", "base_url", "key"}:
                raise ValueError
            return cls(**value)
        except (TypeError, ValueError):
            raise ProviderError("CONFIG_INVALID") from None


def output_limit(value):
    if type(value) is not int or not 128 <= value <= 8192:
        raise ValueError("输出 Token 上限必须为 128–8192。")
    return value


def encode(value):
    try:
        raw = json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8")
    except (TypeError, ValueError, UnicodeError):
        raise ProviderError("INPUT_INVALID") from None
    if len(raw) > MAX_INPUT_BYTES:
        raise ProviderError("INPUT_LIMIT")
    return raw


def request_body(config, instructions, context, max_output_tokens, schema=None):
    if not isinstance(instructions, str):
        raise ProviderError("INPUT_INVALID")
    context_text = context if isinstance(context, str) else encode(context).decode("utf-8")
    system = instructions + "\nReturn only valid JSON. Do not include markdown or explanatory text."
    if schema is not None:
        system += "\nJSON Schema: " + encode(schema).decode("utf-8")
    if config.provider == "openai":
        body = {"model": config.model, "instructions": system, "input": context_text,
                "max_output_tokens": max_output_tokens, "store": False}
        if schema is not None:
            body["text"] = {"format": {"type": "json_schema", "strict": True, "name": "action", "schema": schema}}
        if config.price_known:
            body.update(service_tier="default", reasoning={"effort": "none"})
    elif config.provider == "openai-compatible":
        body = {"model": config.model, "max_tokens": max_output_tokens,
                "messages": [{"role": "system", "content": system}, {"role": "user", "content": context_text}]}
    elif config.provider == "anthropic":
        body = {"model": config.model, "max_tokens": max_output_tokens, "system": system,
                "messages": [{"role": "user", "content": context_text}]}
    else:
        body = {"systemInstruction": {"parts": [{"text": system}]},
                "contents": [{"role": "user", "parts": [{"text": context_text}]}],
                "generationConfig": {"maxOutputTokens": max_output_tokens, "responseMimeType": "application/json"}}
    return encode(body)


def token_count(value):
    return value if type(value) is int and value >= 0 else None


def reject_constant(value):
    raise ValueError("non-finite JSON constant")


def extract_response(config, payload):
    """Return JSON text, usage metadata, and completion state from native protocol envelopes."""
    model = payload.get("model")
    usage = payload.get("usage", {})
    if not isinstance(usage, dict):
        usage = {}
    cached = None
    if config.provider == "openai":
        parts = [part for item in payload["output"] if item["type"] == "message" for part in item["content"]]
        texts = [part["text"] for part in parts if part["type"] == "output_text"]
        refusal = any(part["type"] == "refusal" for part in parts)
        completed = payload.get("status") == "completed"
        inputs, outputs = usage.get("input_tokens"), usage.get("output_tokens")
        details = usage.get("input_tokens_details") or {}
        cached = details.get("cached_tokens", 0)
    elif config.provider == "openai-compatible":
        choices = payload["choices"]
        if len(choices) != 1:
            raise ValueError("unexpected choice count")
        message = choices[0]["message"]
        texts = [message["content"]] if isinstance(message.get("content"), str) else []
        refusal = bool(message.get("refusal"))
        completed = choices[0].get("finish_reason") == "stop" and not message.get("tool_calls")
        inputs, outputs = usage.get("prompt_tokens"), usage.get("completion_tokens")
        cached = (usage.get("prompt_tokens_details") or {}).get("cached_tokens")
    elif config.provider == "anthropic":
        content = payload["content"]
        texts = [item["text"] for item in content if item["type"] == "text"]
        refusal = payload.get("stop_reason") == "refusal"
        completed = payload.get("stop_reason") == "end_turn" and not any(item["type"] == "tool_use" for item in content)
        inputs, outputs = usage.get("input_tokens"), usage.get("output_tokens")
        cached = usage.get("cache_read_input_tokens")
    else:
        candidates = payload.get("candidates", [])
        if len(candidates) != 1:
            if payload.get("promptFeedback", {}).get("blockReason"):
                raise ProviderError("REFUSAL")
            raise ValueError("unexpected candidate count")
        candidate = candidates[0]
        parts = candidate.get("content", {}).get("parts", [])
        texts = [part["text"] for part in parts if "text" in part and not part.get("thought")]
        refusal = candidate.get("finishReason") in ("SAFETY", "BLOCKLIST", "PROHIBITED_CONTENT", "RECITATION")
        completed = candidate.get("finishReason") == "STOP"
        model = payload.get("modelVersion")
        usage = payload.get("usageMetadata", {})
        inputs, outputs = usage.get("promptTokenCount"), usage.get("candidatesTokenCount")
        cached = usage.get("cachedContentTokenCount")
    if not all(isinstance(item, str) for item in texts):
        raise ValueError("non-text response")
    response_model = model if isinstance(model, str) and MODEL_PATTERN.fullmatch(model) else None
    if response_model and config.key and config.key in response_model:
        response_model = None
    usage_fields = {"input_tokens": token_count(inputs), "output_tokens": token_count(outputs),
                    "cached_tokens": token_count(cached), "response_model": response_model}
    if config.provider == "anthropic":
        usage_fields["cache_creation_input_tokens"] = token_count(usage.get("cache_creation_input_tokens"))
    if config.provider == "gemini":
        usage_fields["thought_tokens"] = token_count(usage.get("thoughtsTokenCount"))
        usage_fields["total_tokens"] = token_count(usage.get("totalTokenCount"))
    return "".join(texts), usage_fields, completed, refusal


def auth_headers(config):
    headers = {"Accept": "application/json"}
    if config.provider == "anthropic":
        headers.update({"x-api-key": config.key, "anthropic-version": "2023-06-01"})
    elif config.provider == "gemini":
        headers["x-goog-api-key"] = config.key
    elif config.key:
        headers["Authorization"] = "Bearer " + config.key
    return headers


def http_json(config, body, timeout, entry):
    base = urlsplit(config.base_url)
    client = HTTPSConnection if base.scheme == "https" else HTTPConnection
    connection = client(base.hostname, port=base.port, timeout=timeout)
    headers = {"Content-Type": "application/json", **auth_headers(config)}
    suffix = {"openai": "/responses", "openai-compatible": "/chat/completions",
              "anthropic": "/messages", "gemini": "/models/" + quote(config.model.removeprefix("models/"), safe="") + ":generateContent"}[config.provider]
    entry["inference"] = "ATTEMPTED"
    try:
        connection.request("POST", base.path + suffix, body=body, headers=headers)
        response = connection.getresponse()
        entry["http_status"] = response.status
        raw = response.read(MAX_RESPONSE_BYTES + 1)
    except (HTTPException, OSError, ValueError):
        raise ProviderError("DISCONNECTED") from None
    finally:
        connection.close()
    if not 200 <= response.status < 300:
        codes = {400: "BAD_REQUEST", 401: "AUTH_ERROR", 403: "ACCESS_DENIED", 404: "MODEL_UNAVAILABLE", 429: "BUSY"}
        raise ProviderError(codes.get(response.status, "BUSY" if response.status >= 500 else "HTTP_ERROR"))
    if len(raw) > MAX_RESPONSE_BYTES:
        raise ProviderError("RESPONSE_LIMIT")
    try:
        payload = json.loads(raw, object_pairs_hook=unique_fields, parse_constant=reject_constant)
        text, usage, completed, refusal = extract_response(config, payload)
    except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
        raise ProviderError("INVALID_RESPONSE") from None
    entry.update(inference="LIVE", **usage)
    if config.price_known:
        if usage["response_model"] != config.model:
            raise ProviderError("MODEL_DRIFT")
        if any(usage[k] is None for k in ("input_tokens", "output_tokens", "cached_tokens")):
            raise ProviderError("USAGE_UNKNOWN")
        entry["actual_micros"] = cost(config.model, usage["input_tokens"], usage["cached_tokens"], usage["output_tokens"])
        entry["cost_status"] = "PRICED_USAGE"
    if refusal:
        raise ProviderError("REFUSAL")
    if not completed:
        raise ProviderError("INCOMPLETE_RESPONSE")
    try:
        if config.key and config.key in text:
            raise ProviderError("SENSITIVE_RESPONSE")
        data = json.loads(text, object_pairs_hook=unique_fields, parse_constant=reject_constant)
        if not isinstance(data, (dict, list)):
            raise ValueError("not a JSON object or array")
        if config.key and config.key in json.dumps(data, ensure_ascii=False):
            raise ProviderError("SENSITIVE_RESPONSE")
        return data
    except (ValueError, TypeError, RecursionError):
        raise ProviderError("INVALID_OUTPUT") from None


def discover_models(config: ModelConfig) -> list[str]:
    """Read the provider's bounded model catalog using GET only, with no inference."""
    base = urlsplit(config.base_url)
    client = HTTPSConnection if base.scheme == "https" else HTTPConnection
    deadline = monotonic() + 15
    models, cursors = set(), set()
    query = {}
    for _ in range(MAX_DISCOVER_PAGES):
        remaining = deadline - monotonic()
        if remaining <= 0:
            raise ProviderError("TIME_LIMIT")
        connection = client(base.hostname, port=base.port, timeout=remaining)
        path = base.path + "/models"
        if query:
            path += "?" + urlencode(query)
        try:
            connection.request("GET", path, headers=auth_headers(config))
            response = connection.getresponse()
            raw = response.read(MAX_RESPONSE_BYTES + 1)
        except (HTTPException, OSError, ValueError):
            raise ProviderError("DISCONNECTED") from None
        finally:
            connection.close()
        if not 200 <= response.status < 300:
            codes = {401: "AUTH_ERROR", 403: "ACCESS_DENIED", 404: "MODEL_LIST_UNAVAILABLE", 429: "BUSY"}
            raise ProviderError(codes.get(response.status, "BUSY" if response.status >= 500 else "HTTP_ERROR"))
        if len(raw) > MAX_RESPONSE_BYTES:
            raise ProviderError("RESPONSE_LIMIT")
        try:
            payload = json.loads(raw, object_pairs_hook=unique_fields, parse_constant=reject_constant)
            entries = payload["models" if config.provider == "gemini" else "data"]
            if not isinstance(entries, list):
                raise ValueError
        except (ValueError, KeyError, TypeError, RecursionError):
            raise ProviderError("INVALID_RESPONSE") from None
        for item in entries:
            if not isinstance(item, dict):
                continue
            if config.provider == "gemini":
                name, methods = item.get("name"), item.get("supportedGenerationMethods")
                if not isinstance(name, str) or not name.startswith("models/") or not isinstance(methods, list) or "generateContent" not in methods:
                    continue
                model = name.removeprefix("models/")
            else:
                model = item.get("id")
            if (isinstance(model, str) and MODEL_PATTERN.fullmatch(model)
                    and (not config.key or config.key not in model)):
                models.add(model)
            if len(models) >= MAX_DISCOVER_MODELS:
                return sorted(models)
        if config.provider == "anthropic" and payload.get("has_more") is True:
            cursor, parameter = payload.get("last_id"), "after_id"
        elif config.provider == "gemini" and payload.get("nextPageToken"):
            cursor, parameter = payload.get("nextPageToken"), "pageToken"
        else:
            break
        if (not isinstance(cursor, str) or not 1 <= len(cursor) <= 1024 or cursor in cursors
                or config.key and config.key in cursor):
            raise ProviderError("INVALID_RESPONSE")
        cursors.add(cursor)
        query = {parameter: cursor}
    return sorted(models)


def quote_micros(config, body, max_output_tokens):
    if config.price_known:
        return cost(config.model, len(body) + 2048, 0, max_output_tokens)
    return 0


class ConnectedProvider(Provider):
    """Execute exactly one bounded HTTP inference per ledger admission."""

    live = True

    def __init__(self, config: ModelConfig, *, max_output_tokens=DEFAULT_OUTPUT_TOKENS, allow_unknown_cost=False):
        super().__init__(retries=0)
        self.config = config
        self.name = config.provider
        self.model = config.model
        self.max_output_tokens = output_limit(max_output_tokens)
        if not config.price_known and allow_unknown_cost is not True:
            raise ProviderError("UNKNOWN_PRICE_CONSENT_REQUIRED")

    def prepare(self, request):
        view = request["view"]
        options = [op for op in view["ops"] if op != "choose"]
        options.extend("choose:" + choice["target_id"] for choice in view["choices"])
        properties = {"action": {"type": "string", "enum": options},
                      "observation_id": {"type": "string", "enum": [view["observation_id"]]}}
        schema = {"type": "object", "properties": properties, "additionalProperties": False,
                  "required": list(properties)}
        context = {k: request[k] for k in ("view", "memory", "signal") if k in request}
        body = request_body(self.config, request["instructions"], context, self.max_output_tokens, schema)
        return body, quote_micros(self.config, body, self.max_output_tokens)

    def invoke(self, body, timeout, entry):
        entry.update(cost_status="PENDING_USAGE" if self.config.price_known else "UNPRICED",
                     request_bytes=len(body), max_output_tokens=self.max_output_tokens)
        data = http_json(self.config, body, timeout, entry)
        if not isinstance(data, dict) or set(data) != {"observation_id", "action"} or not isinstance(data["action"], str):
            raise ProviderError("INVALID_OUTPUT")
        op, separator, target = data["action"].partition(":")
        if separator and (op != "choose" or not target):
            raise ProviderError("INVALID_OUTPUT")
        decision = {"op": op, "observation_id": data["observation_id"]}
        if separator:
            decision["target_id"] = target
        return decision


def plan_json(config, instructions, context, *, max_output_tokens=DEFAULT_OUTPUT_TOKENS,
              timeout=25, max_micros=None, allow_unknown_cost=False):
    """One bounded structured planning request; the caller validates each action and total budget."""
    receipt = {"provider": config.provider, "model": config.model, "inference": "NOT_RUN",
               "status": "PENDING", "actual_micros": None, "reserved_micros": None,
               "cost_status": "PENDING_USAGE" if config.price_known else "UNPRICED"}
    try:
        max_output_tokens = output_limit(max_output_tokens)
        if not config.price_known and allow_unknown_cost is not True:
            raise ProviderError("UNKNOWN_PRICE_CONSENT_REQUIRED")
        if type(timeout) not in (int, float) or not 0 < timeout <= 120:
            raise ValueError("invalid timeout")
        body = request_body(config, instructions, context, max_output_tokens)
        quote = quote_micros(config, body, max_output_tokens)
        receipt.update(request_bytes=len(body), max_output_tokens=max_output_tokens, reserved_micros=quote)
        if config.price_known and (type(max_micros) is not int or max_micros < quote):
            raise ProviderError("COST_LIMIT")
        data = http_json(config, body, timeout, receipt)
        if config.price_known and receipt["actual_micros"] > quote:
            raise ProviderError("QUOTE_EXCEEDED")
        receipt["status"] = "OK"
        return {"data": data, "receipt": receipt}
    except (ProviderError, ValueError) as exc:
        receipt["status"] = exc.code if isinstance(exc, ProviderError) else "INPUT_INVALID"
        return {"data": None, "receipt": receipt}
