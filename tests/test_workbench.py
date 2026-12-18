import json
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from personaqa.workbench.jobs import Jobs, aggregate, write
from personaqa.workbench.server import Server, contained


class StubJobs(Jobs):
    """Exercise the real subprocess manager without a browser or API key."""
    def command(self, job):
        program = ("import pathlib,json,sys; p=pathlib.Path(sys.argv[1]); p.mkdir();"
                   "(p/'manifest.json').write_text(json.dumps({'counts':{'PASS':1},'status':'complete'}));"
                   "(p/'report.html').write_text('<h1>Evidence</h1>')")
        return [sys.executable, "-B", "-c", program, str(self.evidence(job["id"]))]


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

    def test_comparison_preserves_project_version_and_error(self):
        key={"project":"ZenAnalysis","version":"original","method":"script"}
        rows=[{**key,"strict":True,"milestones":{"a":True},"wall_seconds":3},
              {**key,"strict":False,"error":"Timeout","milestones":{"a":False},"wall_seconds":7},
              {**key,"version":"variant","strict":False,"milestones":{"a":False},"wall_seconds":4}]
        groups=aggregate(rows)
        self.assertEqual(len(groups),2)
        original=groups[0]
        self.assertEqual((original["n"],original["strict"],original["errors"],original["median_seconds"]),(2,1,1,5))


if __name__=="__main__":
    unittest.main()
