import json
import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from unittest.mock import patch

from personaqa.events import STEPS
from personaqa.fixtures.w17 import CASES
from personaqa.workbench.jobs import Jobs, aggregate, probe_aggregate, write
from personaqa.workbench.progress import job_progress
from personaqa.workbench.server import Server, contained


class StubJobs(Jobs):
    """Exercise the real subprocess manager without a browser or API key."""
    def command(self, job):
        program = ("import pathlib,json,sys; p=pathlib.Path(sys.argv[1]); p.mkdir();"
                   "(p/'manifest.json').write_text(json.dumps({'counts':{'PASS':1},'status':'complete'}));"
                   "(p/'report.html').write_text('<h1>Evidence</h1>')")
        return [sys.executable, "-B", "-c", program, str(self.evidence(job["id"]))]


class SlowJobs(Jobs):
    def command(self, job):
        return [sys.executable, "-B","-c","import time; time.sleep(30)"]


class CredentialJobs(Jobs):
    def command(self, job):
        program = ("import os,sys,time; "
                   "print('configured=' + str(bool(os.environ.get('OPENAI_API_KEY'))),flush=True); "
                   "time.sleep(float(sys.argv[1]))")
        delay = "30" if job["spec"].get("provider") == "openai" else "0"
        return [sys.executable, "-B", "-c", program, delay]


class DoctorJobs(Jobs):
    def command(self, job):
        return [sys.executable, "-B", "-c", "import json; print(json.dumps({"
                "'available':True,'browser_version':'1.2.3'},indent=2))"]


def jsonl(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")


class WorkbenchTest(unittest.TestCase):
    def wait_for(self, jobs, job_id):
        deadline=time.monotonic()+10
        while time.monotonic()<deadline:
            result=jobs.detail(job_id)
            if result["state"] not in ("running","queued"):
                return result
            time.sleep(.05)
        self.fail("worker did not finish")

    def test_job_executes_and_is_persistent(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp)
            jobs=StubJobs(root)
            try:
                with self.assertRaises(ValueError):jobs.submit({"kind":"suite","repeat":4})
                source=jobs.submit({"kind":"case","case":"base","mode":"reference"})
                result=self.wait_for(jobs,source["id"])
                self.assertEqual(result["state"],"completed")
                self.assertIn("report.html",result["files"])
                self.assertEqual(result["summary"]["counts"],{"PASS":1})
                replay=jobs.submit({"kind":"replay","source":source["id"],"attempt":1})
                self.assertEqual(self.wait_for(jobs,replay["id"])["state"],"completed")
            finally:jobs.close()
            reopened=StubJobs(root)
            try:self.assertEqual(len(reopened.listing()),2)
            finally:reopened.close()

    def test_interrupted_records_and_traversal(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp)
            job_id="1"*32
            write(root/job_id/"job.json",{"id":job_id,"state":"running","created":"now","spec":{"kind":"doctor"}})
            jobs=Jobs(root)
            try:self.assertEqual(jobs.detail(job_id)["state"],"interrupted")
            finally:jobs.close()
            with self.assertRaises(FileNotFoundError):contained(root/job_id,"../missing")
            (root/"other.txt").write_text("other")
            with self.assertRaises(FileNotFoundError):contained(root/job_id,"../other.txt")

    def test_http_queue_requires_session(self):
        with tempfile.TemporaryDirectory() as temp:
            jobs=StubJobs(Path(temp))
            with Server(("127.0.0.1",0),jobs) as server:
                thread=threading.Thread(target=server.serve_forever,daemon=True)
                thread.start()
                try:
                    with urlopen(server.origin+"/api/config") as response:
                        self.assertEqual(len(json.load(response)["cases"]),28)
                    body=json.dumps({"kind":"suite","repeat":1}).encode()
                    url=server.origin+"/api/jobs"
                    with self.assertRaises(HTTPError) as denied:
                        urlopen(Request(url,data=body,headers={"Content-Type":"application/json"}))
                    self.assertEqual(denied.exception.code,403)
                    headers={"Content-Type":"application/json","Origin":server.origin,
                             "X-Workbench-Token":server.token}
                    with urlopen(Request(url,data=body,headers=headers)) as response:
                        self.assertEqual(response.status,201)
                        job=json.load(response)
                    self.assertEqual(self.wait_for(jobs,job["id"])["state"],"completed")
                finally:
                    server.shutdown()
                    thread.join()
                    jobs.close()

    def test_long_workflow_can_be_submitted_but_body_limits_remain_bounded(self):
        with tempfile.TemporaryDirectory() as temp:
            jobs = StubJobs(Path(temp))
            with Server(("127.0.0.1", 0), jobs) as server:
                thread = threading.Thread(target=server.serve_forever, daemon=True)
                thread.start()
                headers = {"Content-Type": "application/json", "Origin": server.origin,
                           "X-Workbench-Token": server.token}
                steps = [{"role": "A", "action": "fill", "target": "#input", "value": "x" * 500}
                         for _ in range(40)]
                steps.append({"role": "A", "action": "expect_text", "value": "Ready"})
                body = json.dumps({"kind": "project", "test_mode": "workflow", "source": "demo",
                                   "strategy": "script", "workflow": {"roles": [{"id": "A", "name": "A"}],
                                                                         "steps": steps}}).encode()
                self.assertGreater(len(body), 16384)
                try:
                    with urlopen(Request(server.origin + "/api/jobs", data=body, headers=headers)) as response:
                        self.assertEqual(response.status, 201)
                        job = json.load(response)
                    self.assertEqual(len(jobs.detail(job["id"])["spec"]["workflow"]["steps"]), len(steps))
                    with self.assertRaises(HTTPError) as oversized:
                        urlopen(Request(server.origin + "/api/config/model", data=body, headers=headers))
                    self.assertEqual(oversized.exception.code, 400)
                    with self.assertRaises(HTTPError) as oversized:
                        urlopen(Request(server.origin + "/api/jobs", data=b" " * (2 * 1024 * 1024 + 1), headers=headers))
                    self.assertEqual(oversized.exception.code, 400)
                finally:
                    server.shutdown()
                    thread.join()
                    jobs.close()

    def test_comparison_preserves_project_version_and_error(self):
        key={"project":"ZenAnalysis","version":"original","method":"script"}
        rows=[{**key,"strict":True,"milestones":{"a":True},"wall_seconds":3},
              {**key,"strict":False,"error":"Timeout","milestones":{"a":False},"wall_seconds":7},
              {**key,"version":"variant","strict":False,"milestones":{"a":False},"wall_seconds":4}]
        groups=aggregate(rows)
        self.assertEqual(len(groups),2)
        original=groups[0]
        self.assertEqual((original["n"],original["strict"],original["errors"],original["median_seconds"]),(2,1,1,5))

    def test_seeded_probe_counts_only_variant_hits(self):
        key={"project":"ZenAnalysis","method":"script","observed":{"clean_median":"FAIL","report_markup":"FAIL","forecast":"ERROR"}}
        rows=probe_aggregate([{**key,"version":"original"},{**key,"version":"variant"}])
        self.assertEqual(rows[0]["original_findings"],2)
        self.assertEqual(rows[1]["seed_hits"],1)
        self.assertEqual(rows[1]["browser_errors"],1)

    def test_cancel_owned_subprocess(self):
        with tempfile.TemporaryDirectory() as temp:
            jobs=SlowJobs(Path(temp))
            try:
                job=jobs.submit({"kind":"suite","repeat":1})
                deadline=time.monotonic()+5
                while time.monotonic()<deadline and jobs.process is None:
                    time.sleep(.05)
                self.assertIsNotNone(jobs.process)
                self.assertEqual(jobs.cancel(job["id"])["state"],"cancelled")
                result=self.wait_for(jobs,job["id"])
                self.assertEqual(result["state"],"cancelled")
            finally:jobs.close()

    def test_running_suite_reads_staged_completed_rows_and_pending_trace(self):
        with tempfile.TemporaryDirectory() as temp:
            evidence = Path(temp)
            work = evidence / ".working"
            result = {"case": CASES[0], "attempt": 1, "verdict": "PASS", "run_id": "run1",
                      "events": [{"step": "b_read", "role": "B", "tick": 2}],
                      "browser_name": "chromium"}
            jsonl(work / "runs.jsonl", [result])
            with (work / "runs.jsonl").open("a", encoding="utf-8") as stream:
                stream.write('{"unfinished":')
            jsonl(work / "traces/run1/events.jsonl", result["events"])
            event = {"step": "pre0", "role": "O", "tick": 0}
            jsonl(work / "traces/run2/events.jsonl", [event])
            with (work / "traces/run2/events.jsonl").open("a", encoding="utf-8") as stream:
                stream.write('{"step":"poll0"}')
            job = {"state": "running", "spec": {"kind": "suite", "repeat": 3}}
            progress, runtime, events = job_progress(job, evidence)
            self.assertEqual((progress["done"], progress["total"]), (1, 84))
            self.assertEqual(progress["phase"], "observing")
            self.assertEqual(progress["current"], {"case": CASES[1], "attempt": 1, "kind": "reference",
                                                   "step": "pre0", "role": "O", "tick": 0})
            self.assertEqual(events, [event])
            self.assertEqual(runtime["active_role"], "O")
            self.assertEqual(runtime["planned_observations"], len(STEPS))
            self.assertEqual(runtime["engine"], "browser")
            self.assertFalse(progress["indeterminate"])
            # During publication the same logical row can be seen at either path.
            jsonl(evidence / "runs.jsonl", [result])
            self.assertEqual(job_progress(job, evidence)[0]["done"], 1)
            job["state"] = "cancelled"
            progress, runtime, _ = job_progress(job, evidence)
            self.assertEqual((progress["phase"], progress["done"]), ("cancelled", 1))
            self.assertIsNone(runtime["active_role"])

    def test_explore_staged_trace_then_committed_verdict(self):
        with tempfile.TemporaryDirectory() as temp:
            evidence = Path(temp)
            work = evidence / ".working"
            event = {"checkpoint": "initial", "role": "A", "tick": -1}
            jsonl(work / "events.jsonl", [event])
            job = {"state": "running", "spec": {"kind": "case", "case": CASES[0], "mode": "explore"}}
            progress, runtime, events = job_progress(job, evidence)
            self.assertEqual((progress["done"], progress["total"], progress["phase"]), (0, 1, "observing"))
            self.assertTrue(progress["indeterminate"])
            self.assertEqual(progress["current"]["step"], "initial")
            self.assertIsNone(runtime["planned_observations"])
            self.assertEqual(events, [event])
            (work / "events.jsonl").rename(evidence / "events.jsonl")
            work.rmdir()
            write(evidence / "manifest.json", {"verdict": "FAIL", "status": "complete"})
            (evidence / "report.html").write_text("<h1>Evidence</h1>")
            job["state"] = "defect"
            progress, runtime, events = job_progress(job, evidence)
            self.assertEqual((progress["done"], progress["phase"]), (1, "completed"))
            self.assertFalse(progress["indeterminate"])
            self.assertIsNone(runtime["active_role"])
            self.assertEqual(dict((m["id"], m["state"]) for m in runtime["modules"])["report"], "done")

    def test_replay_witness_does_not_count_an_extra_run(self):
        with tempfile.TemporaryDirectory() as temp:
            evidence = Path(temp)
            work = evidence / ".working"
            result = {"case": CASES[0], "attempt": 1, "verdict": "FAIL", "run_id": "run1",
                      "events": [], "browser_name": "chromium"}
            jsonl(work / "runs.jsonl", [result])
            jsonl(work / "minimal/run2/events.jsonl", [{"role": "B", "step": "poll1", "tick": 1}])
            job = {"state": "running", "spec": {"kind": "replay", "case": CASES[0], "mode": "reference"}}
            progress, runtime, _ = job_progress(job, evidence)
            self.assertEqual((progress["done"], progress["total"], progress["phase"]), (1, 1, "observing"))
            self.assertEqual(progress["current"]["kind"], "minimal")
            self.assertEqual(runtime["active_role"], "B")
            write(work / "minimal.json", {"verified": True})
            self.assertEqual(job_progress(job, evidence)[0]["phase"], "finalizing")

    def test_research_progress_never_infers_browser_or_model_from_summary_count(self):
        job = {"state": "running", "spec": {"kind": "research", "project": "all", "variant": "both",
                  "methods": ["script", "strong_prompt"], "repeat": 2}}
        with tempfile.TemporaryDirectory() as temp:
            evidence = Path(temp)
            progress, runtime, events = job_progress(job, evidence, comparison={"rows": 2, "ready": False})
            self.assertEqual((progress["done"], progress["total"], progress["phase"]), (2, 16, "executing"))
            self.assertEqual(runtime["engine"], "unknown")
            self.assertEqual(events, [])
            self.assertEqual(dict((m["id"], m["state"]) for m in runtime["modules"])["evidence"], "recorded")

    def test_doctor_browser_status(self):
        with tempfile.TemporaryDirectory() as temp:
            jobs = DoctorJobs(Path(temp))
            try:
                self.assertEqual(jobs.browser_status["state"], "unknown")
                job = jobs.submit({"kind": "doctor"})
                result = self.wait_for(jobs, job["id"])
                self.assertEqual((result["state"], result["progress"]["done"]), ("completed", 1))
                self.assertEqual(jobs.browser_status["state"], "available")
                self.assertEqual(jobs.browser_status["browser_version"], "1.2.3")
            finally:
                jobs.close()

    def test_session_key_only_reaches_explicit_live_job_and_cannot_change_during_run(self):
        with tempfile.TemporaryDirectory() as temp, patch.dict(os.environ, {"OPENAI_API_KEY": "sk-" + "a" * 32}):
            root = Path(temp)
            jobs = CredentialJobs(root)
            key = "sk-" + "b" * 32
            try:
                self.assertTrue(jobs.key_available)
                self.assertTrue(jobs.set_key(key))
                with self.assertRaises(ValueError):
                    jobs.set_key("invalid")
                offline = jobs.submit({"kind": "case", "case": CASES[0]})
                result = self.wait_for(jobs, offline["id"])
                self.assertIn("configured=False", result["log"])
                live = jobs.submit({"kind": "case", "case": CASES[0], "mode": "explore", "controller": "single",
                                    "provider": "openai", "max_micros": 1})
                with self.assertRaises(ValueError):
                    jobs.set_key("")
                deadline = time.monotonic() + 10
                while time.monotonic() < deadline and "configured=True" not in jobs.detail(live["id"])["log"]:
                    time.sleep(.05)
                self.assertIn("configured=True", jobs.detail(live["id"])["log"])
                jobs.cancel(live["id"])
                self.assertFalse(jobs.set_key(""))
                self.assertFalse(jobs.key_available)
                self.assertTrue(all(key not in p.read_text(encoding="utf-8") for p in root.rglob("job.json")))
                self.assertTrue(all(key not in p.read_text(encoding="utf-8") for p in root.rglob("run.log")))
            finally:
                jobs.close()


if __name__=="__main__":
    unittest.main()
