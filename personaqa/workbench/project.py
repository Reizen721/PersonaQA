"""Bounded, real Chromium checks for a user-selected web project."""

from __future__ import annotations

import argparse
from collections import deque
from contextlib import ExitStack, contextmanager, nullcontext
import html
import json
import os
from pathlib import Path
import re
import sys
from urllib.parse import unquote, urljoin, urlsplit, urlunsplit

from .project_source import (ProjectSetupError, prepare_source, public_asset_addresses, serve_static, static_directory,
                             validate_project_spec)
from .fileio import write_json


SENSITIVE = re.compile(r"(?i)(?:sk-[A-Za-z0-9_-]{15,}|gh[pousr]_[A-Za-z0-9_]{15,}|github_pat_[A-Za-z0-9_]{15,}|"
                       r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}|"
                       r"(?:bearer|api[_ -]?key|token|password)\s*[:= ]\s*\S+)")
ACTION_PATH = re.compile(r"(?i)(?:^|/)(?:logout|log-out|signout|sign-out|delete|remove|destroy|"
                         r"unsubscribe|reset|checkout|purchase|submit|revoke|terminate)(?:[./_-]|$)")
NAVIGATION_SCOPE = ("Fresh Chromium context. Same-origin GET/HEAD navigation; no automatic form submissions or control clicks. "
                    "Only explicitly allowed public HTTPS asset hosts may supply scripts, styles, fonts, images or media. "
                    "External navigation, cross-origin and external asset redirects, off-origin fetch/XHR, downloads and WebSocket are blocked. "
                    "Potentially destructive inferred links are skipped. "
                    "No application install/build scripts are executed. No business-role workflow is inferred.")
ASSET_TYPES = {"script", "stylesheet", "font", "image", "media"}


def progress(out, phase, done, total, current=None, cap=None):
    write_json(out / "progress.json", {"phase": phase, "done": done, "total": total,
                                       "cap": cap if cap is not None else total, "current": current})


def clean_text(text, limit=300):
    text = " ".join(str(text).split())
    text = re.sub(r"https?://[^\s]+", "[url]", text, flags=re.I)
    return SENSITIVE.sub("[redacted]", text)[:limit]


def origin_parts(url):
    parts = urlsplit(url)
    return parts.scheme.lower(), parts.hostname, parts.port or (443 if parts.scheme == "https" else 80)


def origin_url(url):
    parts = urlsplit(url)
    return urlunsplit((parts.scheme, parts.netloc, "", "", ""))


def same_origin(url, origin):
    try:
        parts = urlsplit(url)
        return (parts.username is None and parts.password is None and
                origin_parts(url) == origin_parts(origin))
    except ValueError:
        return False


def page_path(url):
    return urlsplit(url).path or "/"


def asset_host(url):
    try:
        return urlsplit(url).hostname or ""
    except ValueError:
        return ""


def permitted_asset(url, method, resource_type, hosts):
    try:
        parts = urlsplit(url)
        return (method in ("GET", "HEAD") and resource_type in ASSET_TYPES and parts.scheme == "https" and
                parts.hostname in hosts and parts.port in (None, 443) and parts.username is None and parts.password is None)
    except ValueError:
        return False


def navigation_link(url, origin):
    if not same_origin(url, origin):
        return None, "external"
    parts = urlsplit(url)
    path = parts.path or "/"
    if (parts.query or parts.fragment or path.startswith("//") or "\\" in unquote(path) or
            ACTION_PATH.search(unquote(path)) or len(path) > 2048):
        return None, "skipped"
    if Path(path).suffix.lower() in (".zip", ".exe", ".msi", ".pdf", ".csv", ".json", ".png", ".jpg"):
        return None, "download"
    return path, None


class BrowserRecorder:
    def __init__(self, page, origin, out, asset_hosts=(), *, allow_mutations=False, allow_websocket=False):
        self.page = page
        self.origin = origin
        self.out = out
        self.asset_hosts = frozenset(asset_hosts)
        self.allow_mutations = allow_mutations
        self.allow_websocket = allow_websocket
        self.messages = []
        self.resources = []
        self.blocked = []
        self.blocked_count = 0
        self.allowed = []
        self.allowed_count = 0
        page.context.route("**/*", self.route)
        self.cdp = page.context.new_cdp_session(page)
        self.cdp.on("Fetch.requestPaused", self.guard_response)
        self.cdp.send("Fetch.enable", {"patterns": [{"urlPattern": "*", "requestStage": "Response"}]})
        page.context.on("page", lambda new: new.close() if new != self.page else None)
        if hasattr(page.context, "route_web_socket"):
            page.context.route_web_socket("**/*", self.block_socket)
        page.on("console", self.console)
        page.on("pageerror", lambda error: self.messages.append({"type": "pageerror", "text": clean_text(error)}))
        page.on("response", self.response)
        page.on("requestfailed", self.failed_request)

    def route(self, route):
        request = route.request
        if not same_origin(request.url, self.origin):
            if not request.is_navigation_request() and permitted_asset(request.url, request.method, request.resource_type, self.asset_hosts):
                self.allowed_count += 1
                if len(self.allowed) < 200:
                    self.allowed.append({"host": asset_host(request.url), "resource_type": request.resource_type})
                headers = {key: value for key, value in request.all_headers().items()
                           if key.lower() not in ("authorization", "proxy-authorization", "cookie", "referer")}
                route.continue_(headers=headers)
            else:
                self.record_block("external", request.resource_type, asset_host(request.url))
                route.abort("blockedbyclient")
        elif request.method not in ("GET", "HEAD") and not self.allow_mutations:
            self.record_block("mutation", request.resource_type)
            route.abort("blockedbyclient")
        else:
            route.continue_()

    def block_socket(self, socket):
        if self.allow_websocket:
            parts = urlsplit(socket.url)
            http_scheme = {"ws": "http", "wss": "https"}.get(parts.scheme)
            if http_scheme and same_origin(urlunsplit((http_scheme, parts.netloc, parts.path, "", "")), self.origin):
                socket.connect_to_server()
                return
        self.record_block("websocket", "websocket")
        socket.close()

    @contextmanager
    def mutations(self):
        """Temporarily authorize same-origin writes for an explicit workflow step."""
        previous = self.allow_mutations
        self.allow_mutations = True
        try:
            yield
        finally:
            self.allow_mutations = previous

    def guard_response(self, event):
        # Playwright's request routes apply only to the first hop of a redirect.
        # The Chromium response interception prevents unauthorized follow-up hops.
        request_id = event["requestId"]
        request_url = event["request"]["url"]
        status = event.get("responseStatusCode", 0)
        headers = event.get("responseHeaders", [])
        location = next((header["value"] for header in headers if header["name"].lower() == "location"), None)
        if status in (301, 302, 303, 307, 308) and location:
            target = urljoin(request_url, location)
            if not same_origin(request_url, self.origin) or not same_origin(target, self.origin):
                self.record_block("redirect", event.get("resourceType", "unknown"), asset_host(target))
                self.cdp.send("Fetch.failRequest", {"requestId": request_id, "errorReason": "BlockedByClient"})
                return
        external = not same_origin(request_url, self.origin)
        filtered = [header for header in headers if header["name"].lower() not in ("set-cookie", "set-cookie2")]
        if external and status and len(filtered) != len(headers):
            self.cdp.send("Fetch.continueResponse", {"requestId": request_id, "responseCode": status,
                                                    "responsePhrase": event.get("responseStatusText", ""),
                                                    "responseHeaders": filtered})
        else:
            self.cdp.send("Fetch.continueResponse", {"requestId": request_id})

    def record_block(self, category, resource_type, host=None):
        self.blocked_count += 1
        if len(self.blocked) < 200:
            self.blocked.append({"category": category, "resource_type": resource_type, "host": host})

    def console(self, message):
        if message.type in ("error", "warning") and len(self.messages) < 100:
            self.messages.append({"type": message.type, "text": clean_text(message.text)})

    def response(self, response):
        if (response.status >= 400 and not response.request.is_navigation_request() and len(self.resources) < 100 and
                (same_origin(response.url, self.origin) or permitted_asset(response.url, response.request.method,
                                                                           response.request.resource_type, self.asset_hosts))):
            self.resources.append({"type": "http", "status": response.status, "path": page_path(response.url),
                                   "resource_type": response.request.resource_type, "external": not same_origin(response.url, self.origin),
                                   "host": asset_host(response.url)})

    def failed_request(self, request):
        failure = request.failure or "unknown"
        if ((same_origin(request.url, self.origin) or permitted_asset(request.url, request.method, request.resource_type, self.asset_hosts))
                and request.method in ("GET", "HEAD") and not request.is_navigation_request() and
                "ERR_ABORTED" not in failure and "BLOCKED_BY_CLIENT" not in failure and len(self.resources) < 100):
            self.resources.append({"type": "network", "path": page_path(request.url),
                                   "resource_type": request.resource_type, "error": clean_text(failure),
                                   "external": not same_origin(request.url, self.origin), "host": asset_host(request.url)})

    def start(self):
        self.messages.clear()
        self.resources.clear()
        self.blocked.clear()
        self.blocked_count = 0
        self.allowed.clear()
        self.allowed_count = 0

    def links(self):
        found = self.page.locator("a[href]").evaluate_all("""els => els.filter(e=>e.getClientRects().length &&
            getComputedStyle(e).visibility!=='hidden').slice(0,200).map(e=>({href:e.href,
            label:e.getAttribute('aria-label')||e.innerText||e.title||'',download:e.hasAttribute('download')}))""")
        links = []
        skipped = {"external": 0, "skipped": 0, "download": 0}
        for link in found:
            path, reason = navigation_link(link["href"], self.origin)
            if link["download"]:
                reason = "download"
            if reason:
                skipped[reason] += 1
            elif not any(item["path"] == path for item in links):
                links.append({"path": path, "label": clean_text(link["label"], 120)})
        return links, skipped

    def controls(self):
        controls = self.page.locator("button,input:not([type=hidden]),select,textarea,[role=button],"
                                     "[role=checkbox],[role=radio],[role=combobox],[role=textbox]").evaluate_all("""els =>
            els.filter(e=>e.getClientRects().length && getComputedStyle(e).visibility!=='hidden').slice(0,100).map(e=>{
              const a=e.getAttribute('aria-labelledby'); const refs=a&&a.split(/\\s+/).map(id=>document.getElementById(id)?.innerText||'').join(' ');
              const labels=e.labels&&Array.from(e.labels).map(l=>l.innerText).join(' ');
              const text=e.tagName==='INPUT'?(e.getAttribute('type')==='submit'?e.getAttribute('value'):''):e.innerText;
              return {role:e.getAttribute('role')||e.tagName.toLowerCase(),type:e.getAttribute('type')||'',
                label:e.getAttribute('aria-label')||refs||labels||text||e.getAttribute('placeholder')||e.title||'',
                enabled:!e.disabled&&e.getAttribute('aria-disabled')!=='true'};
            })""")
        return [{**item, "label": clean_text(item["label"], 160)} for item in controls]

    def observe(self, requested, index, expected):
        from playwright.sync_api import Error, TimeoutError

        self.start()
        observed = {"index": index, "requested_path": requested, "path": None, "status": None,
                    "title": "", "links": [], "controls": [], "skipped_links": {}, "screenshot": None,
                    "navigation_error": None}
        checks = []
        findings = []

        def add(code, severity, detail):
            findings.append({"code": code, "severity": severity, "path": requested, "detail": detail,
                             "reproduce": f"Open {requested} from the configured application origin in a fresh browser."})

        try:
            response = self.page.goto(self.origin + requested, wait_until="domcontentloaded", timeout=15_000)
            try:
                self.page.wait_for_load_state("load", timeout=5000)
            except TimeoutError:
                add("LOAD_INCOMPLETE", "UNKNOWN", "The document loaded but some page resources did not finish within five seconds.")
            if response is None or not same_origin(self.page.url, self.origin):
                raise RuntimeError("No same-origin document response")
            observed.update(path=page_path(self.page.url), status=response.status, title=clean_text(self.page.title(), 200))
            if response.status >= 400:
                add("DOCUMENT_HTTP", "FAIL", f"Document HTTP status {response.status}.")
            elif response.status >= 300:
                add("DOCUMENT_STATUS", "UNKNOWN", f"Final document HTTP status {response.status}.")
            observed["links"], observed["skipped_links"] = self.links()
            observed["controls"] = self.controls()
            for check in expected:
                locator = self.page.get_by_text(check["text"], exact=False)
                if response.status >= 400:
                    verdict = "UNKNOWN"
                else:
                    matches = min(locator.count(), 100)
                    verdict = "PASS" if any(locator.nth(i).is_visible() for i in range(matches)) else "FAIL"
                checks.append({**check, "verdict": verdict, "actual_path": observed["path"]})
                if verdict == "FAIL":
                    add("EXPECTED_TEXT", "FAIL", f"Expected visible text was not found: {check['text'][:300]}")
            shot = self.out / "screenshots" / f"page-{index:02d}.png"
            self.page.screenshot(path=shot, animations="disabled", timeout=5000)
            observed["screenshot"] = shot.relative_to(self.out).as_posix()
        except (Error, RuntimeError) as exc:
            observed["navigation_error"] = clean_text(str(exc), 250)
            add("NAVIGATION_OR_CAPTURE", "UNKNOWN", observed["navigation_error"] or type(exc).__name__)
        for check in expected[len(checks):]:
            checks.append({**check, "verdict": "UNKNOWN", "actual_path": observed["path"]})
        for event in self.messages:
            if event["type"] == "pageerror":
                add("JAVASCRIPT_EXCEPTION", "FAIL", event["text"])
            elif event["type"] == "error":
                add("CONSOLE_ERROR", "WARNING", event["text"])
        for resource in self.resources:
            # A missing icon is recorded without turning a working page into a failed workflow.
            detail = f"{resource['resource_type']} {resource['path']} " + str(resource.get("status", resource.get("error")))
            severity = "UNKNOWN" if resource["external"] else "WARNING" if resource["path"].lower().endswith("favicon.ico") else "FAIL"
            add("EXTERNAL_ASSET_ERROR" if resource["external"] else "RESOURCE_ERROR", severity, detail)
        if self.blocked:
            groups = sorted({event["category"] for event in self.blocked})
            add("NETWORK_SCOPE", "UNKNOWN", f"Blocked {self.blocked_count} out-of-scope request(s): {', '.join(groups)}.")
        observed.update(console=list(self.messages), resources=list(self.resources), blocked=list(self.blocked),
                        blocked_count=self.blocked_count, allowed_external=list(self.allowed), allowed_external_count=self.allowed_count)
        for item in findings:
            item["screenshot"] = observed["screenshot"]
        severities = {item["severity"] for item in findings}
        observed["verdict"] = "FAIL" if "FAIL" in severities else "UNKNOWN" if "UNKNOWN" in severities else "PASS"
        return observed, checks, findings


def html_report(out, manifest, pages, checks, findings):
    def h(value):
        return html.escape(str(value if value is not None else ""))

    sections = []
    for item in pages:
        screenshot = item.get("screenshot")
        image = f'<a href="{h(screenshot)}"><img src="{h(screenshot)}" alt="Browser screenshot" width="300"></a>' if screenshot else ""
        controls = "".join(f"<li>{h(c['role'])} · {h(c['label'])} {'(disabled)' if not c['enabled'] else ''}</li>" for c in item["controls"])
        links = "".join(f"<li>{h(link['label'])} · {h(link['path'])}</li>" for link in item["links"])
        sections.append(f"<section><h3>{h(item['requested_path'])} · {h(item['verdict'])}</h3><p>HTTP {h(item['status'])} | {h(item['title'])}</p>"
                        f"{image}<details><summary>Visible controls ({len(item['controls'])})</summary><ul>{controls}</ul></details>"
                        f"<details><summary>Discovered links ({len(item['links'])})</summary><ul>{links}</ul></details></section>")
    defects = "".join(f"<tr><td>{h(f['severity'])}</td><td>{h(f['code'])}</td><td>{h(f['path'])}</td><td>{h(f['detail'])}</td></tr>" for f in findings)
    expected = "".join(f"<tr><td>{h(c['path'])}</td><td>{h(c['text'])}</td><td>{h(c['verdict'])}</td></tr>" for c in checks)
    budget = manifest.get("model_budget") or {}
    actual = budget.get("actual_micros")
    cost = f"${actual / 1_000_000:.6f}" if type(actual) is int else "unpriced or unconfirmed" if manifest["model_calls"] else "no calls"
    body = f"""<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<title>PersonaQA project browser report</title><style>body{{font:16px system-ui,sans-serif;max-width:1100px;margin:36px auto;padding:0 24px;color:#162534;background:#fafcfe}}
section{{border:1px solid #d6e2ec;border-radius:10px;padding:16px;margin:12px 0;background:white}}img{{max-width:100%;border:1px solid #ccd9e2}}
table{{border-collapse:collapse;width:100%;background:white}}td,th{{padding:10px;border:1px solid #d6e2ec;text-align:left;overflow-wrap:anywhere}}h1{{font-size:28px}}</style>
<h1>PersonaQA · Project browser report</h1><p><strong>{h(manifest['verdict'])}</strong> · {len(pages)} pages · {len(findings)} findings</p>
<p>{h(manifest.get('reason'))}</p><p>{h(NAVIGATION_SCOPE)}</p><p>Allowed external asset hosts: {h(', '.join(manifest['asset_hosts']) or 'None')} · Allowed requests: {manifest['allowed_external_requests']} · Blocked requests: {manifest['blocked_requests']}</p>
<p>Strategy: {h(manifest['strategy'])} · Model: {h(manifest['model'])} · Cost: {h(cost)}</p>
<h2>Browser findings</h2><table><thead><tr><th>Severity</th><th>Code</th><th>Page</th><th>Observation</th></tr></thead><tbody>{defects}</tbody></table>
<h2>Explicit visible-text checks</h2><table><thead><tr><th>Page</th><th>Expected</th><th>Result</th></tr></thead><tbody>{expected}</tbody></table>
<h2>Visited pages</h2>{''.join(sections)}</html>"""
    (out / "report.html").write_text(body, encoding="utf-8")


def finish(out, spec, source, pages, checks, findings, *, incomplete=None, error=None, model=None):
    assessed = [item["verdict"] for item in pages]
    verdict = ("ERROR" if error else "FAIL" if "FAIL" in assessed else
               "UNKNOWN" if incomplete or "UNKNOWN" in assessed or not pages else "PASS")
    counts = {status: assessed.count(status) for status in ("PASS", "FAIL", "UNKNOWN", "ERROR")}
    model = model or {"status": "NOT_RUN", "calls": 0, "receipts": []}
    budget = model.get("budget") or {}
    cost_status = ("NOT_RUN" if not model["calls"] else "UNPRICED" if not budget.get("price_known") else
                   "USAGE_UNKNOWN" if budget.get("unknown_cost_attempts") else "PRICED_USAGE")
    manifest = {"status": "error" if error else "incomplete" if incomplete else "complete", "verdict": verdict,
                "engine": "browser" if pages else "NOT_RUN", "strategy": spec["strategy"], "source": source,
                "scope": NAVIGATION_SCOPE, "model": model["status"], "model_calls": model["calls"],
                "asset_hosts": spec["asset_hosts"], "allowed_external_requests": sum(p.get("allowed_external_count", 0) for p in pages),
                "blocked_requests": sum(p.get("blocked_count", 0) for p in pages),
                "model_responses": model.get("responses", 0), "model_connection": model.get("connection"),
                "model_budget": model.get("budget"), "cost_status": cost_status, "browser_version": source.get("browser_version"),
                "observations": len(pages), "n_pages": len(pages), "n_findings": len(findings), "counts": counts,
                "reason": error or incomplete or "Completed the bounded browser navigation and requested visible-text checks."}
    write_json(out / "pages.json", pages)
    write_json(out / "checks.json", checks)
    write_json(out / "findings.json", findings)
    write_json(out / "model-receipts.json", model)
    write_json(out / "manifest.json", manifest)
    html_report(out, manifest, pages, checks, findings)
    progress(out, "finished", len(pages), len(pages), None, cap=spec["max_pages"])
    print(json.dumps(manifest, ensure_ascii=False), flush=True)
    return {"PASS": 0, "FAIL": 1, "UNKNOWN": 2, "ERROR": 3}[verdict]


def next_link(queue, visited, planner, out, done, total):
    candidates = [item for item in queue if item["path"] not in visited][:30]
    if not candidates:
        return None
    if planner is None:
        value = candidates[0]
    else:
        if planner.available:
            progress(out, "planning", done, total, {"candidates": len(candidates)})
        value = planner.choose(candidates)
    queue.remove(value)
    return value["path"]


def run_project(spec, out, checkout, planner=None):
    spec = validate_project_spec(spec)
    out = out.resolve()
    checkout = checkout.resolve()
    if checkout.is_relative_to(out) or out.is_relative_to(checkout):
        raise ValueError("Project source workspace and evidence directory must be separate.")
    out.mkdir(parents=True, exist_ok=False)
    (out / "screenshots").mkdir()
    progress(out, "preparing", 0, spec["max_pages"])
    source_info = {"kind": spec["source"], "target": spec["target"]}
    pages, checks, findings = [], [], []
    model = None
    try:
        if spec["strategy"] == "ai" and planner is None:
            from .project_planner import ProjectPlanner
            planner = ProjectPlanner(spec)
        else:
            for name in ("PERSONAQA_MODEL_CONFIG", "OPENAI_API_KEY", "ANTHROPIC_API_KEY", "GEMINI_API_KEY", "GOOGLE_API_KEY"):
                os.environ.pop(name, None)
        project, source_info = prepare_source(spec, checkout)
        if spec["serve_mode"] == "url":
            serving = nullcontext(spec["app_url"])
            source_info.update(serving="user_running_local_application", application_url=spec["app_url"])
        else:
            try:
                web = static_directory(project, spec)
            except ProjectSetupError as exc:
                return finish(out, spec, source_info, pages, checks, findings, incomplete=str(exc))
            source_info.update(serving="local_static_server", static_path=web.relative_to(project.resolve()).as_posix())
            blocked = (out, out.parent) if out.parent != web and out.parent.is_relative_to(web) else (out,)
            serving = serve_static(web, blocked=blocked)
        from playwright.sync_api import sync_playwright
        asset_addresses = public_asset_addresses(spec["asset_hosts"])
        source_info["asset_dns"] = {host: str(address) for host, address in asset_addresses.items()}
        resolver = ",".join(f"MAP {host} {address if address.version == 4 else '[' + str(address) + ']'}"
                            for host, address in asset_addresses.items())
        browser_args = [f"--host-resolver-rules={resolver}"] if resolver else []
        with serving as start_url, sync_playwright() as playwright, ExitStack() as cleanup:
            browser = playwright.chromium.launch(headless=True, args=browser_args)
            cleanup.callback(browser.close)
            context = browser.new_context(viewport={"width": 1280, "height": 800}, service_workers="block",
                                          accept_downloads=False, locale="en-US")
            cleanup.callback(context.close)
            page = context.new_page()
            page.set_default_timeout(5000)
            recorder = BrowserRecorder(page, origin_url(start_url), out, spec["asset_hosts"])
            required = deque(dict.fromkeys([page_path(start_url), *(c["path"] for c in spec["checks"])]))
            discovered = deque()
            visited = set()
            source_info["entry_path"] = page_path(start_url)
            source_info["browser_version"] = browser.version
            while len(pages) < spec["max_pages"]:
                if required:
                    path = required.popleft()
                else:
                    path = next_link(discovered, visited, planner, out, len(pages), spec["max_pages"])
                if path is None:
                    break
                if path in visited:
                    continue
                visited.add(path)
                progress(out, "browsing", len(pages), spec["max_pages"], {"path": path})
                expected = [c for c in spec["checks"] if c["path"] == path]
                observed, checked, issues = recorder.observe(path, len(pages) + 1, expected)
                if planner:
                    planner.observe(observed, issues, checked)
                pages.append(observed)
                checks.extend(checked)
                findings.extend(issues)
                if observed["path"] and observed["path"] not in required:
                    visited.add(observed["path"])
                for link in observed["links"]:
                    if link["path"] not in visited and not any(item["path"] == link["path"] for item in discovered):
                        discovered.append(link)
                write_json(out / "pages.json", pages)
                write_json(out / "checks.json", checks)
                write_json(out / "findings.json", findings)
                progress(out, "browsing", len(pages), spec["max_pages"], {"path": path})
            if planner:
                if planner.available and not planner.responses:
                    progress(out, "planning", len(pages), spec["max_pages"], {"candidates": 0})
                    planner.review()
                model = planner.summary()
            incomplete = None
            if spec["strategy"] == "ai" and (not model or model["status"] != "LIVE"):
                incomplete = "AI navigation was requested but did not produce a verified live planning decision."
            if planner and planner.error:
                incomplete = planner.error
            progress(out, "reporting", len(pages), spec["max_pages"])
            return finish(out, spec, source_info, pages, checks, findings, incomplete=incomplete, model=model)
    except (ProjectSetupError, OSError, RuntimeError, ValueError) as exc:
        if planner:
            model = planner.summary()
        return finish(out, spec, source_info, pages, checks, findings,
                      error=clean_text(str(exc), 300) or type(exc).__name__, model=model)
    except Exception as exc:
        return finish(out, spec, source_info, pages, checks, findings,
                      error=f"Browser execution error ({type(exc).__name__}).", model=planner.summary() if planner else None)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--spec", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--checkout", required=True, type=Path)
    args = parser.parse_args(argv)
    try:
        spec = json.loads(args.spec.read_text(encoding="utf-8"))
        return run_project(spec, args.out, args.checkout)
    except (OSError, ValueError) as exc:
        print(clean_text(exc), file=sys.stderr)
        return 3


if __name__ == "__main__":
    raise SystemExit(main())
