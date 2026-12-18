import json
import os
import threading
import unittest
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch

from personaqa.budget import Ledger
from personaqa.controllers.single import offline_choice
from personaqa.providers import ProviderError
from personaqa.providers.openai import MODEL, cost
from personaqa.workbench.model_provider import (
    ConnectedProvider, MODEL_ENV, ModelConfig, PROVIDERS, discover_models, plan_json,
)


class ProtocolStub(BaseHTTPRequestHandler):
    """Synthetic protocol replies for HTTP transport tests; no inference takes place."""

    def log_message(self, *args):
        pass

    def do_GET(self):
        self.server.catalog_requests.append((self.path, dict(self.headers.items())))
        if self.server.redirect:
            self.send_response(302)
            self.send_header("Location", "/redirected")
            self.end_headers()
            return
        if self.headers.get("x-goog-api-key"):
            response = {"models": [{"name": "models/gemini-fixture", "supportedGenerationMethods": ["generateContent"]},
                                   {"name": "models/embedding-test", "supportedGenerationMethods": ["embedContent"]},
                                   {"name": "<malicious>", "supportedGenerationMethods": ["generateContent"]}]}
            if "pageToken=" not in self.path:
                response["nextPageToken"] = "second?page"
            else:
                response["models"].append({"name": "models/gemini-second", "supportedGenerationMethods": ["generateContent"]})
        else:
            response = {"data": [{"id": "model-fixture"}, {"id": "model-fixture"}, {"id": "<invalid>"},
                                 {"id": "fixture-key"}, {"id": None}]}
            if self.headers.get("x-api-key"):
                response["has_more"] = "after_id=" not in self.path
                response["last_id"] = "model-fixture"
                if not response["has_more"]:
                    response["data"].append({"id": "model-second"})
        raw = json.dumps(response).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.server.requests.append((self.path, body, dict(self.headers.items())))
        if self.server.redirect:
            self.send_response(302)
            self.send_header("Location", "/redirected")
            self.end_headers()
            return
        if self.path.endswith("/responses"):
            context = json.loads(body["input"])
        elif self.path.endswith(":generateContent"):
            context = json.loads(body["contents"][0]["parts"][0]["text"])
        else:
            message = body["messages"][-1]
            context = json.loads(message["content"])
        if "view" in context:
            action = offline_choice(context, scripted=True)
            text = json.dumps({"observation_id": action["observation_id"],
                               "action": action["op"] + (":" + action["target_id"] if "target_id" in action else "")})
        else:
            text = json.dumps({"candidate": "one"})
        if self.server.invalid:
            text = "not json"
        if self.path.endswith("/responses"):
            response = {"model": body["model"], "status": "completed", "output": [{"type": "message",
                 "content": [{"type": "output_text", "text": text}]}],
                 "usage": {"input_tokens": 10, "output_tokens": 5, "input_tokens_details": {"cached_tokens": 1}}}
        elif self.path.endswith("/chat/completions"):
            response = {"model": body["model"], "choices": [{"message": {"content": text}, "finish_reason": "stop"}],
                        "usage": {"prompt_tokens": 10, "completion_tokens": 5}}
        elif self.path.endswith("/messages"):
            response = {"model": body["model"], "stop_reason": "end_turn", "content": [{"type": "text", "text": text}],
                        "usage": {"input_tokens": 10, "output_tokens": 5}}
        else:
            response = {"modelVersion": "gemini-model", "candidates": [{"finishReason": "STOP", "content": {"parts": [{"text": text}]}}],
                        "usageMetadata": {"promptTokenCount": 10, "candidatesTokenCount": 5, "thoughtsTokenCount": 2}}
        raw = json.dumps(response).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)


class ModelProviderTest(unittest.TestCase):
    def setUp(self):
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), ProtocolStub)
        self.server.requests = []
        self.server.catalog_requests = []
        self.server.redirect = False
        self.server.invalid = False
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = f"http://127.0.0.1:{self.server.server_port}/v1"

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()

    def config(self, provider):
        return ModelConfig(provider, "local-model", self.base, "fixture-key")

    def test_configuration_is_validated_without_network_and_key_not_public(self):
        for base in ("http://example.com/v1", "https://user:pass@example.com/v1", "https://example.com/v1?key=secret",
                     "https://example.com/v1#fragment", "https://example.com\r\n/v1"):
            with self.subTest(base=base), self.assertRaises(ValueError):
                ModelConfig("openai-compatible", "test-model", base)
        local = ModelConfig("openai-compatible", "local-model", self.base)
        self.assertTrue(local.configured)
        self.assertFalse(local.price_known)
        official = ModelConfig("openai", MODEL, key="sk-" + "x" * 32)
        self.assertTrue(official.price_known)
        self.assertNotIn(official.key, json.dumps(official.public()))
        self.assertNotIn(official.key, repr(official))
        with patch.dict(os.environ, {MODEL_ENV: official.env_payload(), "OPENAI_API_KEY": official.key}):
            self.assertEqual(ModelConfig.take_environment(), official)
            self.assertNotIn(MODEL_ENV, os.environ)
            self.assertNotIn("OPENAI_API_KEY", os.environ)
        self.assertEqual(self.server.requests, [])

    def test_every_protocol_receives_valid_request_and_reports_unknown_price(self):
        suffixes = {"openai": "/responses", "openai-compatible": "/chat/completions", "anthropic": "/messages",
                    "gemini": "/models/local-model:generateContent"}
        for provider in PROVIDERS:
            with self.subTest(provider=provider):
                config = self.config(provider)
                result = plan_json(config, "Pick one candidate", {"candidates": ["one"]},
                                   max_output_tokens=456, allow_unknown_cost=True)
                receipt = result["receipt"]
                self.assertEqual(result["data"], {"candidate": "one"})
                self.assertEqual(receipt["status"], "OK")
                self.assertEqual(receipt["inference"], "LIVE")
                self.assertEqual((receipt["input_tokens"], receipt["output_tokens"]), (10, 5))
                self.assertIsNone(receipt["actual_micros"])
                self.assertEqual(receipt["cost_status"], "UNPRICED")
                path, body, headers = self.server.requests[-1]
                self.assertEqual(path, "/v1" + suffixes[provider])
                if provider == "gemini":
                    self.assertEqual(body["generationConfig"]["maxOutputTokens"], 456)
                    self.assertEqual(headers["x-goog-api-key"], config.key)
                    self.assertEqual(receipt["thought_tokens"], 2)
                elif provider == "anthropic":
                    self.assertEqual(body["max_tokens"], 456)
                    self.assertEqual(headers["x-api-key"], config.key)
                else:
                    self.assertEqual(body["max_output_tokens" if provider == "openai" else "max_tokens"], 456)
                    self.assertEqual(headers["Authorization"], "Bearer " + config.key)
                self.assertNotIn(config.key, json.dumps(receipt))

    def test_unknown_price_requires_consent_and_known_quote_requires_cap(self):
        config = self.config("openai-compatible")
        result = plan_json(config, "Pick one", {"options": [1]})
        self.assertEqual(result["receipt"]["status"], "UNKNOWN_PRICE_CONSENT_REQUIRED")
        self.assertEqual(result["receipt"]["inference"], "NOT_RUN")
        official = ModelConfig("openai", MODEL, key="sk-" + "x" * 32)
        result = plan_json(official, "Pick one", {"options": [1]}, max_micros=1)
        self.assertEqual(result["receipt"]["status"], "COST_LIMIT")
        self.assertNotEqual(result["receipt"]["reserved_micros"], 0)
        self.assertEqual(result["receipt"]["inference"], "NOT_RUN")
        self.assertEqual(self.server.requests, [])

    def test_pinned_official_rate_uses_usage_and_reservation_in_local_transport_stub(self):
        official = ModelConfig("openai", MODEL, key="sk-" + "x" * 32)
        def local_connection(*args, **kwargs):
            return HTTPConnection("127.0.0.1", self.server.server_port, timeout=kwargs["timeout"])
        with patch("personaqa.workbench.model_provider.HTTPSConnection", side_effect=local_connection):
            result = plan_json(official, "Pick one", {"options": [1]}, max_micros=100_000)
        receipt = result["receipt"]
        self.assertEqual(receipt["status"], "OK")
        self.assertEqual(receipt["actual_micros"], cost(MODEL, 10, 1, 5))
        self.assertEqual(receipt["cost_status"], "PRICED_USAGE")
        self.assertGreaterEqual(receipt["reserved_micros"], receipt["actual_micros"])

    def test_redirect_is_not_followed_and_malformed_output_is_recorded(self):
        config = self.config("openai-compatible")
        self.server.redirect = True
        result = plan_json(config, "Pick one", {"options": [1]}, allow_unknown_cost=True)
        self.assertEqual(result["receipt"]["status"], "HTTP_ERROR")
        self.assertEqual(result["receipt"]["inference"], "ATTEMPTED")
        self.assertEqual(len(self.server.requests), 1)
        self.server.redirect = False
        self.server.invalid = True
        result = plan_json(config, "Pick one", {"options": [1]}, allow_unknown_cost=True)
        self.assertEqual(result["receipt"]["status"], "INVALID_OUTPUT")
        self.assertEqual(result["receipt"]["inference"], "LIVE")
        self.assertIsNone(result["data"])

    def test_connected_provider_uses_existing_action_guard_and_call_ledger(self):
        config = self.config("openai-compatible")
        provider = ConnectedProvider(config, allow_unknown_cost=True)
        ledger = Ledger(max_calls=1, max_micros=0)
        request = {"instructions": "Pick an action", "view": {"actor": "B", "observation_id": "fixture-observation",
                   "ops": ["wait"], "choices": []}, "memory": []}
        result = provider.decide(request, ledger)
        self.assertEqual(result, {"observation_id": "fixture-observation", "op": "wait"})
        self.assertEqual(provider.log[0]["inference"], "LIVE")
        self.assertIsNone(provider.log[0]["actual_micros"])
        self.assertEqual(ledger.snapshot()["unknown_count"], 1)
        with self.assertRaisesRegex(RuntimeError, "CALL_LIMIT"):
            provider.decide(request, ledger)
        self.assertEqual(len(self.server.requests), 1)

    def test_model_catalog_gets_only_model_ids_for_every_protocol(self):
        for provider in PROVIDERS:
            with self.subTest(provider=provider):
                config = self.config(provider)
                self.server.catalog_requests.clear()
                models = discover_models(config)
                self.assertEqual(self.server.catalog_requests[0][0], "/v1/models")
                headers = self.server.catalog_requests[0][1]
                if provider == "gemini":
                    self.assertEqual(models, ["gemini-fixture", "gemini-second"])
                    self.assertEqual(headers["x-goog-api-key"], config.key)
                    self.assertEqual(self.server.catalog_requests[1][0], "/v1/models?pageToken=second%3Fpage")
                elif provider == "anthropic":
                    self.assertEqual(models, ["model-fixture", "model-second"])
                    self.assertEqual(headers["x-api-key"], config.key)
                    self.assertEqual(self.server.catalog_requests[1][0], "/v1/models?after_id=model-fixture")
                else:
                    self.assertEqual(models, ["model-fixture"])
                    self.assertEqual(headers["Authorization"], "Bearer " + config.key)
                self.assertNotIn(config.key, json.dumps(models))
                self.assertEqual(self.server.requests, [])

    def test_model_catalog_redirect_is_not_followed(self):
        self.server.redirect = True
        with self.assertRaisesRegex(ProviderError, "HTTP_ERROR"):
            discover_models(self.config("openai-compatible"))
        self.assertEqual(len(self.server.catalog_requests), 1)
        self.assertEqual(self.server.requests, [])


if __name__ == "__main__":
    unittest.main()
