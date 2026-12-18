"""Verify that workbench model admission and project selection are session scoped."""

import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from personaqa.workbench.jobs import Jobs
from personaqa.workbench.server import Server
from personaqa.workbench.fileio import write_json


class ConnectionJobs(Jobs):
    def command(self, job):
        program = (
            "import json,os,sys,time; "
            "value=os.environ.get('PERSONAQA_MODEL_CONFIG'); "
            "print('model='+(json.loads(value)['model'] if value else 'NONE'),flush=True); "
            "time.sleep(float(sys.argv[1]))"
        )
        return [sys.executable, "-B", "-c", program,
                "20" if job["spec"].get("provider") == "configured" else "0"]


class ModelConnectionTest(unittest.TestCase):
    def test_atomic_polling_record_retries_a_windows_sharing_violation(self):
        with tempfile.TemporaryDirectory() as temp:
            destination=Path(temp)/"job.json"
            replace=os.replace
            attempts=[]

            def busy_once(source,target):
                attempts.append(target)
                if len(attempts)==1:
                    raise PermissionError("simulated concurrent Windows reader")
                return replace(source,target)

            with patch("personaqa.workbench.fileio.os.replace",side_effect=busy_once):
                write_json(destination,{"done":1})
            self.assertEqual(json.loads(destination.read_text("utf-8")),{"done":1})
            self.assertEqual(len(attempts),2)

    def test_only_visual_preferences_survive_restart(self):
        with tempfile.TemporaryDirectory() as temp, patch.dict(os.environ, {"OPENAI_API_KEY": ""}):
            root=Path(temp)
            jobs=Jobs(root)
            try:
                jobs.set_visual_preferences({"language":"zh-Hant","theme":"dark"})
                jobs.set_model({"provider":"openai-compatible","model":"local-model",
                                "base_url":"http://127.0.0.1:9000/v1","key":""})
            finally:
                jobs.close()
            reopened=Jobs(root)
            try:
                self.assertEqual(reopened.visual_preferences,{"language":"zh-Hant","theme":"dark"})
                self.assertFalse(reopened.model_connection["configured"])
            finally:
                reopened.close()

    def test_admission_and_session_isolation(self):
        with tempfile.TemporaryDirectory() as temp, patch.dict(os.environ, {"OPENAI_API_KEY": ""}):
            jobs = ConnectionJobs(Path(temp))
            agent = {"kind": "case", "case": "base", "mode": "explore", "controller": "single",
                     "provider": "configured", "online_consent": True, "allow_unknown_cost": True}
            key = "connection-test-token"
            try:
                self.assertFalse(jobs.model_connection["configured"])
                with self.assertRaises(ValueError):
                    jobs.submit(agent)
                with self.assertRaises(ValueError):
                    jobs.submit({**agent, "provider": "mock"})
                public = jobs.set_model({"provider": "openai-compatible", "model": "sample-model",
                                         "base_url": "http://127.0.0.1:9000/v1", "key": key})
                self.assertTrue(public["configured"])
                self.assertNotIn(key, json.dumps(public))
                with self.assertRaises(ValueError):
                    jobs.submit({**agent, "allow_unknown_cost": False})
                offline = jobs.submit({"kind": "case", "case": "base"})
                deadline = time.monotonic() + 5
                while time.monotonic() < deadline and jobs.detail(offline["id"])["state"] in ("queued", "running"):
                    time.sleep(.05)
                self.assertIn("model=NONE", jobs.detail(offline["id"])["log"])
                live = jobs.submit(agent)
                with self.assertRaises(ValueError):
                    jobs.set_model({"clear": True})
                deadline = time.monotonic() + 5
                while time.monotonic() < deadline and "model=sample-model" not in jobs.detail(live["id"])["log"]:
                    time.sleep(.05)
                self.assertIn("model=sample-model", jobs.detail(live["id"])["log"])
                jobs.cancel(live["id"])
                self.assertFalse(jobs.set_model({"clear": True})["configured"])
                self.assertTrue(all(key not in path.read_text("utf-8") for path in Path(temp).rglob("job.json")))
                self.assertTrue(all(key not in path.read_text("utf-8") for path in Path(temp).rglob("run.log")))
                with self.assertRaises(ValueError):
                    jobs.submit(agent)
            finally:
                jobs.close()

    def test_model_route_and_directory_picker_are_authenticated(self):
        with tempfile.TemporaryDirectory() as temp, patch.dict(os.environ, {"OPENAI_API_KEY": ""}):
            jobs = Jobs(Path(temp))
            with Server(("127.0.0.1", 0), jobs) as server:
                thread = threading.Thread(target=server.serve_forever, daemon=True)
                thread.start()
                try:
                    def post(path, value, *, token=server.token):
                        headers = {"Content-Type": "application/json", "Origin": server.origin,
                                   "X-Workbench-Token": token}
                        with urlopen(Request(server.origin + path, data=json.dumps(value).encode(),
                                             headers=headers)) as response:
                            return json.load(response)

                    config = {"provider": "gemini", "model": "gemini-test-model", "base_url": "",
                              "key": "example-gemini-token"}
                    with self.assertRaises(HTTPError) as denied:
                        post("/api/config/model", config, token="invalid")
                    self.assertEqual(denied.exception.code, 403)
                    saved = post("/api/config/model", config)
                    self.assertTrue(saved["model_connection"]["configured"])
                    self.assertNotIn(config["key"], json.dumps(saved))
                    with urlopen(server.origin + "/api/config") as response:
                        public = json.load(response)
                    self.assertEqual(public["model_connection"]["provider"], "gemini")
                    self.assertIn("anthropic", public["model_providers"])
                    self.assertNotIn(config["key"], json.dumps(public))
                    with patch("personaqa.workbench.model_provider.discover_models", return_value=["catalog-model"]) as discover:
                        listed = post("/api/config/models", {**config, "model": "", "key": ""})
                        self.assertEqual(listed, {"models": ["catalog-model"]})
                        self.assertEqual(discover.call_args.args[0].key, config["key"])
                    self.assertEqual(jobs.model_connection["model"], "gemini-test-model")
                    with patch("personaqa.workbench.server.choose_project_directory", return_value=temp):
                        self.assertEqual(post("/api/project/pick-directory", {}), {"path": temp})
                    self.assertFalse(post("/api/config/model", {"clear": True})["model_connection"]["configured"])
                finally:
                    server.shutdown()
                    thread.join()
                    jobs.close()


if __name__ == "__main__":
    unittest.main()
