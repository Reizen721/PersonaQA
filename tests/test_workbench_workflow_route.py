"""Integration checks for the workbench admission and session-only workflow inputs."""

from copy import deepcopy
import json
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from personaqa.workbench.jobs import Jobs
from personaqa.workbench.workflow_demo import DEMO_WORKFLOW


def demo_spec(strategy="script"):
    return {"kind": "project", "test_mode": "workflow", "source": "demo",
            "target": "", "strategy": strategy, "workflow": deepcopy(DEMO_WORKFLOW)}


class SecretProbeJobs(Jobs):
    def command(self, job):
        program = (
            "import json,os;"
            "secrets=json.loads(os.environ.pop('PERSONAQA_WORKFLOW_SECRETS'));"
            "print('sensitive_value_present='+str(len(secrets)==1),flush=True)"
        )
        return [sys.executable, "-B", "-c", program]


class WorkflowRouteTest(unittest.TestCase):
    def wait_for(self, jobs, job):
        deadline = time.monotonic() + 90
        while job["state"] in ("running", "queued") and time.monotonic() < deadline:
            time.sleep(.1)
            job = jobs.detail(job["id"])
        return job

    def test_builtin_workflow_is_a_real_project_job(self):
        with tempfile.TemporaryDirectory() as temp, patch.dict(os.environ, {"OPENAI_API_KEY": ""}):
            jobs = Jobs(Path(temp), Path.cwd())
            try:
                with self.assertRaises(ValueError):
                    jobs.submit({**demo_spec("multi"), "provider": "configured", "online_consent": True})
                result = self.wait_for(jobs, jobs.submit(demo_spec()))
                self.assertEqual(result["state"], "completed", result.get("log"))
                self.assertEqual(result["summary"]["verdict"], "PASS")
                self.assertEqual(result["summary"]["engine"], "browser")
                self.assertEqual(result["summary"]["model_calls"], 0)
                self.assertEqual(result["progress"]["done"], result["progress"]["total"])
                self.assertIn("roles.json", result["files"])
                self.assertIn("steps.json", result["files"])
                self.assertIn("report.html", result["files"])
            finally:
                jobs.close()

    def test_sensitive_workflow_input_never_enters_job_metadata(self):
        with tempfile.TemporaryDirectory() as temp, patch.dict(os.environ, {"OPENAI_API_KEY": ""}):
            jobs = SecretProbeJobs(Path(temp), Path.cwd())
            secret = "local-example-private-input"
            try:
                spec = demo_spec()
                spec["workflow"]["steps"].insert(0, {"role": "A", "action": "fill", "target": "#password",
                                                      "value": secret, "sensitive": True})
                duplicate=deepcopy(spec)
                duplicate["workflow"]["steps"][1]["note"]="Do not persist "+secret
                with self.assertRaises(ValueError):
                    jobs.submit(duplicate)
                result = jobs.submit(spec)
                self.assertNotIn(secret, json.dumps(result))
                result = self.wait_for(jobs, result)
                self.assertIn("sensitive_value_present=True", result["log"])
                self.assertNotIn(secret, json.dumps(result))
                for path in Path(temp).rglob("*.json"):
                    self.assertNotIn(secret, path.read_text("utf-8"))
            finally:
                jobs.close()


if __name__ == "__main__":
    unittest.main()
