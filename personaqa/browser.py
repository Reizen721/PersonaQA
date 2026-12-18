"""Playwright adapter for the local W17 application. Never opens a user profile."""

from contextlib import ExitStack
from hashlib import sha256
from pathlib import Path
from time import monotonic_ns
from urllib.parse import urlsplit

from .events import new_id
from .contracts import CONTRACT, RULES

_IDENTITIES = CONTRACT["participants"]
_ACTIONS = {("A", "取消报名"): "/cancel", ("B", "确认领取"): "/take"}


class BrowserDriver:
    def __init__(self, browser, url: str, directory: Path):
        origin = urlsplit(url)
        if not origin.port or url != f"http://127.0.0.1:{origin.port}":
            raise ValueError("W17 requires a loopback origin")
        self.browser, self.url, self.directory = browser, url, directory
        self.pages, self.contexts = {}, {}
        self.metadata = dict(contexts=[], isolated=False, console=[])
        self._stack = ExitStack()
        self._start = monotonic_ns()
        self._attempted = set()
        self._sequence = 0

    def _ms(self):
        return (monotonic_ns() - self._start) // 1_000_000

    def _route(self, route):
        if route.request.url.startswith(self.url + "/"):
            route.continue_()
        else:
            route.abort("blockedbyclient")

    def _console(self, role, msg):
        # Console payloads can contain URLs or secrets. Keep only diagnostic categories.
        self.metadata["console"].append(dict(role=role, monotonic_ms=self._ms(), type=msg.type,
                                              category="resource_error" if "Failed to load resource"
                                              in msg.text else "redacted"))

    def __enter__(self):
        self.directory.mkdir(exist_ok=True, parents=True)
        with ExitStack() as cleanup:
            for role in _IDENTITIES:
                context = self.browser.new_context(locale="zh-CN", viewport={"width": 960, "height": 760},
                                                   service_workers="block", accept_downloads=False)
                cleanup.callback(context.close)
                record = dict(role=role, context_id=new_id(), created_ms=self._ms(),
                              identity_verified=False, closed=False)
                self.metadata["contexts"].append(record)
                self.contexts[role] = record
                context.on("close", lambda _, r=record: r.update(closed=True, closed_ms=self._ms()))
                context.route("**/*", self._route)
                page = context.new_page()
                page.set_default_timeout(5000)
                page.on("console", lambda msg, actor=role: self._console(actor, msg))
                self.pages[role] = page
            self._stack = cleanup.pop_all()
        return self

    def __exit__(self, *_):
        self._stack.close()
        if not all(c["closed"] for c in self.metadata["contexts"]):
            raise RuntimeError("unclosed browser context")

    def _check_isolation(self):
        # Compare fresh session values in memory, never serialize them or their digests.
        sessions = []
        for page in self.pages.values():
            values = [c["value"] for c in page.context.cookies(self.url) if c["name"] == "demo"]
            if len(values) != 1 or not values[0]:
                raise RuntimeError("missing or ambiguous local session")
            sessions.extend(values)
        if len(set(sessions)) != len(_IDENTITIES):
            raise RuntimeError("session identity collision")
        self.metadata["isolated"] = True

    def visit(self, role, path, step, tick):
        if path not in ("/start/" + role, "/home") and (role, path) != ("B", "/service"):
            raise ValueError("unapproved W17 navigation")
        response = self.pages[role].goto(self.url + path, wait_until="load")
        return self._observe(role, step, tick, response, "GET")

    def press(self, role, label, step, tick):
        action = _ACTIONS.get((role, label))
        if not action or action in self._attempted or not self.metadata["isolated"]:
            raise RuntimeError("unauthorized or repeated action")
        page = self.pages[role]
        button = page.get_by_role("button", name=label, exact=True)
        if button.count() != 1 or not button.is_visible() or not button.is_enabled():
            raise RuntimeError("action is unavailable")
        if role == "B":
            active = self._fields(page)
            if not RULES["offered"]["value"].items() <= active.items():
                raise RuntimeError("offer changed before claim")
        self._attempted.add(action)
        # Capture the final document response, including redirects, not a subresource.
        with page.expect_navigation(wait_until="load") as navigation:
            button.click()
        return self._observe(role, step, tick, navigation.value, "POST")

    @staticmethod
    def _fields(page):
        fields = {}
        for output in page.locator("output:visible").all():
            label = output.get_attribute("aria-label")
            if not label or label in fields:
                raise RuntimeError("ambiguous field")
            fields[label] = output.inner_text()
        return fields

    def _observe(self, role, step, tick, response, method):
        page = self.pages[role]
        if not response or response.url != page.url or not page.url.startswith(self.url + "/"):
            raise RuntimeError("missing or off-site navigation")
        request = response.request
        while request.redirected_from:
            request = request.redirected_from
        if request.method != method or not request.is_navigation_request():
            raise RuntimeError("unexpected navigation method")
        heading = page.locator("main h1:visible").inner_text()
        header = page.locator("main small:visible").inner_text()
        if header.split("/")[-1].strip() != CONTRACT["object_key"]:
            raise RuntimeError("unexpected workshop")
        context = self.contexts[role]
        if response.status == 200:
            if heading.split(" · ")[0] != _IDENTITIES[role]:
                raise RuntimeError("visible identity mismatch for " + role)
            context["identity_verified"] = True
        elif not (role == "O" and response.status == 503 and context["identity_verified"]):
            raise RuntimeError(f"unexpected HTTP {response.status} for {role}")
        if step == "start_O":
            self._check_isolation()

        controls = [dict(label=b.inner_text(), is_enabled=b.is_enabled())
                    for b in page.get_by_role("button").all() if b.is_visible()]
        links = [a.inner_text() for a in page.get_by_role("link").all() if a.is_visible()]
        fields = self._fields(page)
        self._sequence += 1
        path = self.directory / f"{self._sequence:02}-{step}.png"
        image = page.screenshot(path=path, animations="disabled")
        return dict(event_id=new_id(), sequence=self._sequence, context_id=context["context_id"],
                    step=step, role=role, tick=tick, method=request.method, status=response.status,
                    path=urlsplit(page.url).path, final_method=response.request.method,
                    fields=fields, heading=heading, header=header, controls=controls,
                    buttons=[c["label"] for c in controls],
                    enabled=[c["label"] for c in controls if c["is_enabled"]], links=links,
                    dom_sha256=sha256(page.content().encode()).hexdigest(),
                    screenshot=path.relative_to(self.directory.parent.parent).as_posix(),
                    screenshot_sha256=sha256(image).hexdigest(), monotonic_ms=self._ms())
