"""Local fictional workflow regression checks; no external model inference."""

import copy
import json
import os
from pathlib import Path
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch

from personaqa.workbench.model_provider import ModelConfig
from personaqa.workbench.project_workflow import SESSION_SECRET, SECRETS_ENV, run_workflow, validate_workflow_spec
from personaqa.workbench.workflow_demo import DEMO_WORKFLOW, TITLE, AMOUNT


class ChoiceStub(BaseHTTPRequestHandler):
    """Synthetic HTTP transport fixture for bounded choice decisions."""

    def log_message(self, *_):
        pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        context = json.loads(body["messages"][-1]["content"])
        self.server.contexts.append(context)
        selected = "unoffered-choice" if self.server.invalid else context["candidates"][0]["id"]
        response = {"model": "synthetic-choice-fixture", "choices": [{"finish_reason": "stop",
                    "message": {"content": json.dumps({"choice": selected})}}],
                    "usage": {"prompt_tokens": 10, "completion_tokens": 3}}
        raw = json.dumps(response).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)


def spec(strategy="script", fault=False):
    result = {"kind": "project", "source": "demo", "test_mode": "workflow", "strategy": strategy,
              "demo_fault": fault, "workflow": copy.deepcopy(DEMO_WORKFLOW)}
    if strategy != "script":
        result.update(provider="configured", online_consent=True, max_calls=4, max_output_tokens=256,
                      allow_unknown_cost=True)
    return result


def read(out, name):
    return json.loads((out / name).read_text(encoding="utf-8"))


class WorkflowValidationTest(unittest.TestCase):
    def test_strategy_requires_actual_choice_steps_and_independent_roles(self):
        workflow = spec("multi")
        checked = validate_workflow_spec(workflow)
        self.assertEqual(checked["strategy"], "multi")
        for step in workflow["workflow"]["steps"]:
            if step["role"] == "B" and step["action"] == "choose":
                step.update(action="click", target=step["allowed"][0]["target"])
        with self.assertRaises(ValueError):
            validate_workflow_spec(workflow)
        workflow["strategy"] = "single"
        self.assertEqual(validate_workflow_spec(workflow)["strategy"], "single")
        for step in workflow["workflow"]["steps"]:
            if step["action"] == "choose":
                step.update(action="click", target=step["allowed"][0]["target"])
        with self.assertRaises(ValueError):
            validate_workflow_spec(workflow)

    def test_navigation_rejects_absolute_urls_and_contract_needs_assertions(self):
        workflow = spec()
        workflow["workflow"]["steps"][0]["target"] = "//example.org/path"
        with self.assertRaises(ValueError):
            validate_workflow_spec(workflow)
        workflow = spec()
        workflow["workflow"]["steps"] = [step for step in workflow["workflow"]["steps"] if not step["action"].startswith("expect_")]
        with self.assertRaises(ValueError):
            validate_workflow_spec(workflow)


class WorkflowBrowserTest(unittest.TestCase):
    def test_real_browser_healthy_and_fault_with_replay_plan(self):
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            healthy, fault = root / "healthy", root / "fault"
            self.assertEqual(run_workflow(spec(), healthy, root / "checkout"), 0)
            self.assertEqual(run_workflow(spec(fault=True), fault, root / "checkout"), 1)
            good = read(healthy, "manifest.json")
            bad = read(fault, "manifest.json")
            self.assertEqual((good["verdict"], good["observations"], good["role_count"], good["model_calls"]), ("PASS", 18, 3, 0))
            self.assertEqual((bad["verdict"], bad["observations"], bad["counts"]["FAIL"]), ("FAIL", 15, 1))
            roles = read(fault, "roles.json")
            self.assertEqual(len({role["context_id"] for role in roles}), 3)
            self.assertTrue(all(role["isolated"] and role["closed"] and role["initial_cookie_count"] == 0 for role in roles))
            rows = read(fault, "steps.json")
            self.assertEqual((rows[-1]["role"], rows[-1]["action"], rows[-1]["verdict"]), ("O", "expect_text", "FAIL"))
            self.assertTrue((fault / rows[-1]["screenshot"]).is_file())
            replay = read(fault, "replay-plan.json")
            self.assertEqual(replay["contract"]["strategy"], "script")
            self.assertFalse(replay["complete_contract"])
            self.assertTrue(replay["assertion_in_prefix"])
            self.assertFalse(any(step["action"] == "choose" for step in replay["contract"]["workflow"]["steps"]))
            self.assertEqual(run_workflow(replay["contract"], root / "replay", root / "checkout"), 1)
            replay_manifest = read(root / "replay", "manifest.json")
            self.assertEqual((replay_manifest["verdict"], replay_manifest["observations"], replay_manifest["model_calls"]), ("FAIL", 15, 0))

    def test_http_stub_multi_role_choices_and_sensitive_input_redaction(self):
        server = ThreadingHTTPServer(("127.0.0.1", 0), ChoiceStub)
        server.contexts = []
        server.invalid = False
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with tempfile.TemporaryDirectory() as name:
                root = Path(name)
                config = ModelConfig("openai-compatible", "synthetic-choice-fixture", f"http://127.0.0.1:{server.server_port}/v1")
                workflow = spec("multi")
                secret = "Private-workflow-input-fixture-729"
                first_fill = workflow["workflow"]["steps"][2]
                first_fill.update(value=SESSION_SECRET, sensitive=True)
                for step in workflow["workflow"]["steps"]:
                    if step.get("action") == "expect_text" and step.get("value") == TITLE:
                        step["value"] = secret
                    if step["action"] == "choose":
                        step["intent"] += " " + secret + " " + AMOUNT
                with patch.dict(os.environ, {SECRETS_ENV: json.dumps({"2": secret})}):
                    self.assertEqual(run_workflow(workflow, root / "multi", root / "checkout", config=config), 0)
                    self.assertNotIn(SECRETS_ENV, os.environ)
                out = root / "multi"
                manifest = read(out, "manifest.json")
                self.assertEqual((manifest["verdict"], manifest["model_calls"], manifest["model_decisions"]), ("PASS", 2, 2))
                self.assertIsNone(manifest["model_budget"]["actual_micros"])
                self.assertEqual([context["role"] for context in server.contexts], ["A", "B"])
                for context in server.contexts:
                    self.assertTrue(all(receipt["role"] == context["role"] for receipt in context["prior_public_receipts"]))
                    self.assertNotIn(secret, json.dumps(context))
                    self.assertNotIn(AMOUNT, json.dumps(context))
                for path in out.glob("*.json"):
                    self.assertNotIn(secret, path.read_text(encoding="utf-8"))
                self.assertNotIn(secret, (out / "report.html").read_text(encoding="utf-8"))
                self.assertIsNone(read(out, "steps.json")[2]["screenshot"])
                self.assertEqual(read(out, "workflow.json")["workflow"]["steps"][2]["value"], SESSION_SECRET)
                server.invalid = True
                server.contexts.clear()
                self.assertEqual(run_workflow(spec("single"), root / "invalid", root / "checkout", config=config), 2)
                result = read(root / "invalid", "manifest.json")
                self.assertEqual((result["verdict"], result["model_calls"], result["model_decisions"]), ("UNKNOWN", 1, 0))
                self.assertEqual(read(root / "invalid", "steps.json")[-1]["action"], "choose")
                self.assertNotIn("resolved_target", read(root / "invalid", "steps.json")[-1])
        finally:
            server.shutdown()
            server.server_close()
            thread.join()


if __name__ == "__main__":
    unittest.main()
