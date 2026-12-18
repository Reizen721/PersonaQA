import json
from pathlib import Path
from tempfile import TemporaryDirectory
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from ipaddress import ip_address
from threading import Thread
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import urlopen
from zipfile import ZipFile

from personaqa.workbench.model_provider import ModelConfig
from personaqa.workbench.project import permitted_asset, run_project
from personaqa.workbench.project_planner import ProjectPlanner
from personaqa.workbench.project_source import (ProjectSetupError, extract_github_archive, github_parts,
                                                 public_asset_addresses, serve_static, validate_asset_hosts,
                                                 validate_project_spec)


class ProjectWorkbenchTest(unittest.TestCase):
    def test_source_validation(self):
        self.assertEqual(github_parts("https://github.com/example/project.git"), ("example", "project"))
        for target in ("http://github.com/a/b", "https://github.com.evil/a/b", "https://user@github.com/a/b",
                       "https://github.com/a/b/tree/main", "https://github.com/a/..", "https://github.com/a/b?token=x"):
            with self.assertRaises(ValueError):
                github_parts(target)
        with TemporaryDirectory() as temp:
            local = {"kind": "project", "source": "local", "target": temp}
            self.assertEqual(validate_project_spec(local)["max_pages"], 8)
            for url in ("https://example.org", "http://user@127.0.0.1:80", "http://localhost:9/?token=x"):
                with self.assertRaises(ValueError):
                    validate_project_spec({**local, "serve_mode": "url", "app_url": url})
            with self.assertRaises(ValueError):
                validate_project_spec({**local, "serve_mode": "static", "static_path": "../outside"})
            with self.assertRaises(ValueError):
                validate_project_spec({**local, "max_pages": 1, "checks": [{"path": "/about", "text": "About"}]})

    def test_archive_extraction_prevents_traversal(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            archive = root / "project.zip"
            with ZipFile(archive, "w") as bundle:
                bundle.writestr("project-abc/index.html", "<h1>Example</h1>")
                bundle.writestr("project-abc/dist/index.html", "<h1>Build</h1>")
            extract_github_archive(archive, root / "safe")
            self.assertTrue((root / "safe/dist/index.html").is_file())
            invalid = root / "invalid.zip"
            with ZipFile(invalid, "w") as bundle:
                bundle.writestr("project-abc/../../escape.txt", "unsafe")
            with self.assertRaises(ProjectSetupError):
                extract_github_archive(invalid, root / "unsafe")
            self.assertFalse((root / "escape.txt").exists())

    def test_static_server_has_no_directory_listing_or_hidden_files(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "index.html").write_text("<h1>Home</h1>", encoding="utf-8")
            (root / ".secret.json").write_text("private", encoding="utf-8")
            (root / "folder").mkdir()
            with serve_static(root) as url:
                with urlopen(url) as response:
                    self.assertIn(b"Home", response.read())
                for path in (".secret.json", "folder/", "../outside.txt"):
                    with self.assertRaises(HTTPError) as caught:
                        urlopen(url + path)
                    self.assertEqual(caught.exception.code, 404)

    def test_asset_allowlist_limits_host_protocol_method_and_type(self):
        hosts = validate_asset_hosts(["CDN.JSDELIVR.NET", "fonts.googleapis.com", "cdn.jsdelivr.net"])
        self.assertEqual(hosts, ["cdn.jsdelivr.net", "fonts.googleapis.com"])
        for host in ("https://cdn.jsdelivr.net", "*.example.com", "localhost", "127.0.0.1", "app.local", "cdn.com:443", "app.internal"):
            with self.assertRaises(ValueError):
                validate_asset_hosts([host])
        self.assertTrue(permitted_asset("https://cdn.jsdelivr.net/example.js", "GET", "script", hosts))
        self.assertFalse(permitted_asset("https://cdn.jsdelivr.net/data", "GET", "fetch", hosts))
        self.assertFalse(permitted_asset("https://cdn.jsdelivr.net/data", "POST", "script", hosts))
        self.assertFalse(permitted_asset("https://cdn.jsdelivr.net:444/data", "GET", "script", hosts))
        self.assertFalse(permitted_asset("http://cdn.jsdelivr.net/data", "GET", "script", hosts))
        self.assertFalse(permitted_asset("https://cdn.jsdelivr.net.evil.com/data", "GET", "script", hosts))
        with patch("personaqa.workbench.project_source.socket.getaddrinfo", return_value=[(0, 0, 0, "", ("127.0.0.1", 443))]):
            with self.assertRaises(ProjectSetupError):
                public_asset_addresses(hosts)
        with patch("personaqa.workbench.project_source.socket.getaddrinfo", return_value=[(0, 0, 0, "", ("198.18.0.1", 443))]), \
                patch("personaqa.workbench.project_source.public_dns_addresses", return_value={ip_address("1.1.1.1")}):
            self.assertEqual(public_asset_addresses([hosts[0]]), {hosts[0]: ip_address("1.1.1.1")})

    def test_real_browser_blocks_mutation_cross_origin_and_redirect(self):
        external_hits = []
        mutation_hits = []

        class External(BaseHTTPRequestHandler):
            def do_GET(self):
                external_hits.append(self.path)
                self.send_response(200)
                self.end_headers()

            def log_message(self, *_):
                pass

        external = ThreadingHTTPServer(("127.0.0.1", 0), External)

        class Application(BaseHTTPRequestHandler):
            def do_GET(self):
                external_url = f"http://127.0.0.1:{external.server_port}/outside"
                if self.path == "/redirect":
                    self.send_response(302)
                    self.send_header("Location", external_url)
                    self.end_headers()
                    return
                self.send_response(200)
                self.send_header("Content-Type", "text/html")
                self.end_headers()
                self.wfile.write(f"""<h1>App</h1><img src='{external_url}'><a href='/redirect'>Redirect</a>
                    <script>fetch('/mutate',{{method:'POST'}}).catch(()=>{{}});</script>""".encode())

            def do_POST(self):
                mutation_hits.append(self.path)
                self.send_response(200)
                self.end_headers()

            def log_message(self, *_):
                pass

        application = ThreadingHTTPServer(("127.0.0.1", 0), Application)
        threads = [Thread(target=server.serve_forever, daemon=True) for server in (external, application)]
        for thread in threads:
            thread.start()
        try:
            with TemporaryDirectory() as temp:
                root = Path(temp)
                source = root / "source"
                source.mkdir()
                out = root / "evidence"
                spec = {"kind": "project", "source": "local", "target": str(source), "serve_mode": "url",
                        "app_url": f"http://127.0.0.1:{application.server_port}", "max_pages": 2}
                self.assertEqual(run_project(spec, out, root / "checkout"), 2)
                pages = json.loads((out / "pages.json").read_text(encoding="utf-8"))
                categories = {blocked["category"] for page in pages for blocked in page["blocked"]}
                self.assertEqual(categories, {"external", "mutation", "redirect"})
                self.assertEqual(external_hits, [])
                self.assertEqual(mutation_hits, [])
        finally:
            for server in (external, application):
                server.shutdown()
                server.server_close()

    def test_real_browser_checks_and_evidence(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            project = root / "site"
            project.mkdir()
            (project / "index.html").write_text("""<h1>Home</h1><a href=/about.html>About</a>
                <a href=/broken.html>Broken page</a><a href=/delete>Delete</a><button aria-label='Start'>Go</button>""", encoding="utf-8")
            (project / "about.html").write_text("<h1>About us</h1>", encoding="utf-8")
            before = {p.name: p.read_bytes() for p in project.iterdir()}
            out = root / "evidence"
            spec = {"kind": "project", "source": "local", "target": str(project), "max_pages": 4,
                    "checks": [{"path": "/about.html", "text": "About us"}]}
            self.assertEqual(run_project(spec, out, root / "checkout"), 1)
            manifest = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
            pages = json.loads((out / "pages.json").read_text(encoding="utf-8"))
            check_rows = json.loads((out / "checks.json").read_text(encoding="utf-8"))
            findings = json.loads((out / "findings.json").read_text(encoding="utf-8"))
            self.assertEqual(manifest["engine"], "browser")
            self.assertEqual(manifest["model_calls"], 0)
            self.assertEqual(manifest["n_pages"], 3)
            self.assertEqual([p["requested_path"] for p in pages], ["/", "/about.html", "/broken.html"])
            self.assertEqual(check_rows[0]["verdict"], "PASS")
            self.assertEqual(pages[0]["controls"][0]["label"], "Start")
            self.assertTrue(any(f["code"] == "DOCUMENT_HTTP" and f["severity"] == "FAIL" for f in findings))
            self.assertTrue(all((out / p["screenshot"]).is_file() for p in pages))
            self.assertEqual(before, {p.name: p.read_bytes() for p in project.iterdir()})
            final = json.loads((out / "progress.json").read_text(encoding="utf-8"))
            self.assertEqual((final["done"], final["total"], final["cap"]), (3, 3, 4))

    def test_missing_static_build_is_unknown(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            project = root / "source"
            project.mkdir()
            (project / "package.json").write_text('{"scripts":{"build":"unsafe"}}', encoding="utf-8")
            out = root / "evidence"
            spec = {"kind": "project", "source": "local", "target": str(project)}
            self.assertEqual(run_project(spec, out, root / "checkout"), 2)
            manifest = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(manifest["engine"], "NOT_RUN")
            self.assertEqual(manifest["observations"], 0)

    def test_model_choice_is_bounded_and_receipt_retained(self):
        sent = []

        def fake(config, instructions, context, **limits):
            sent.append((context, limits))
            return {"data": {"choice": "link-1"}, "receipt": {"status": "OK", "inference": "LIVE",
                     "reserved_micros": 10, "actual_micros": 7}}

        config = ModelConfig("openai-compatible", "fixture", "http://localhost:1234/v1")
        spec = {"max_calls": 1, "max_output_tokens": 512, "allow_unknown_cost": True, "max_micros": 100}
        planner = ProjectPlanner(spec, config=config, invoke=fake)
        candidates = [{"path": "/a", "label": "First"}, {"path": "/b", "label": "Second"}]
        self.assertEqual(planner.choose(candidates), candidates[1])
        self.assertFalse(planner.available)
        self.assertEqual(planner.choose(candidates), candidates[0])
        self.assertEqual(len(sent), 1)
        self.assertNotIn("/b", json.dumps(sent[0][0]))
        self.assertIsNone(planner.summary()["budget"]["actual_micros"])
        self.assertIsNone(planner.summary()["budget"]["charged_micros"])
        self.assertEqual(planner.summary()["responses"], 1)


if __name__ == "__main__":
    unittest.main()
