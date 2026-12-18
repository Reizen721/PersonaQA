"""Exercise the local first-run configuration without sending model requests."""

import json
import os
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from personaqa.workbench.jobs import Jobs
from personaqa.workbench.server import Server


class PreviewConfigTest(unittest.TestCase):
    def test_session_key_is_never_returned_or_persisted(self):
        with tempfile.TemporaryDirectory() as temp, patch.dict(os.environ, {"OPENAI_API_KEY": ""}):
            jobs = Jobs(Path(temp))
            with Server(("127.0.0.1", 0), jobs) as server:
                thread = threading.Thread(target=server.serve_forever, daemon=True)
                thread.start()
                try:
                    def get():
                        with urlopen(server.origin + "/api/config") as response:
                            return json.load(response)

                    def post(value, token=server.token):
                        body = json.dumps({"key": value}).encode()
                        headers = {
                            "Content-Type": "application/json",
                            "Origin": server.origin,
                            "X-Workbench-Token": token,
                        }
                        request = Request(server.origin + "/api/config/key", data=body, headers=headers)
                        with urlopen(request) as response:
                            return json.load(response)

                    self.assertFalse(get()["key_available"])
                    self.assertIn("state", get()["browser_status"])
                    dummy = "sk-" + "preview_dummy_" * 3
                    with self.assertRaises(HTTPError) as denied:
                        post(dummy, "incorrect-token")
                    self.assertEqual(denied.exception.code, 403)
                    with self.assertRaises(HTTPError) as invalid:
                        post("invalid")
                    self.assertEqual(invalid.exception.code, 400)
                    self.assertEqual(post(dummy), {"key_available": True})
                    self.assertTrue(get()["key_available"])
                    self.assertNotIn(dummy, json.dumps(get()))
                    self.assertEqual(post(""), {"key_available": False})
                    self.assertFalse(get()["key_available"])
                    self.assertEqual(list(Path(temp).rglob("*.json")), [])
                finally:
                    server.shutdown()
                    thread.join()
                    jobs.close()


if __name__ == "__main__":
    unittest.main()
