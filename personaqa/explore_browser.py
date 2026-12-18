"""Drive W17 through visible controls. No caller-supplied paths or scripted route."""

from contextlib import contextmanager
from hashlib import sha256
from time import monotonic_ns
from urllib.parse import urlsplit

from .browser import BrowserDriver
from .contracts import CONTRACT, RULES
from .events import new_id


# Internal navigation allow-list. Never exposed to an actor as a set of options.
_FILLER = {"/history": "我的活动", "/mail": "消息中心", "/passes": "电子凭证", "/profile": "个人设置"}
_LINKS = frozenset({"/home", "/service", *_FILLER})
_BUTTONS = {("A", "取消报名"): "/cancel", ("B", "确认领取"): "/take"}


class ExploreBrowser(BrowserDriver):
    def __init__(self, browser, url, directory):
        super().__init__(browser, url, directory)
        self.login_events = []
        self._history = {}
        self._permit = None

    def _route(self, route):
        request = route.request
        if (self._permit and request.is_navigation_request() and
                self._permit == (request.frame, request.method, request.url)):
            self._permit = None
            route.continue_()
        else:
            route.abort("blockedbyclient")

    @contextmanager
    def _navigation(self, role, method, path):
        self._permit = self.pages[role].main_frame, method, self.url + path
        try:
            yield
        finally:
            self._permit = None

    def start(self, role):
        index = len(self.login_events)
        if index >= 3 or role != "ABO"[index]:
            raise ValueError("expected one login per role in A, B, O order")
        start = "/start/" + role
        with self._navigation(role, "GET", start):
            self.login_events.append(super().visit(role, start, "start_" + role, -1))
        # Reloading a login URL would silently create another session. Only the
        # normal home page and subsequent user navigations enter safe history.
        self.home_start_ns = monotonic_ns()
        with self._navigation(role, "GET", "/home"):
            home = super().visit(role, "/home", "home_" + role, -1)
        self._history[role] = [("GET", "/home")]
        return home

    def _current(self, role):
        if role not in self._history or self.contexts[role]["closed"]:
            raise ValueError("inactive role")
        page = self.pages[role]
        if page.url != self.url + self._history[role][-1][1]:
            raise ValueError("unexpected page change")
        return page

    def can_back(self, role):
        history = self._history.get(role, ())
        return len(history) > 1 and history[-2][0] == "GET" and not self.contexts[role]["closed"]

    def can_refresh(self, role):
        history = self._history.get(role, ())
        return bool(history) and not self.contexts[role]["closed"] and (
            history[-1][0] == "GET" or self.can_back(role))

    def choices(self, role):
        page = self._current(role)
        header = page.locator("main small:visible").inner_text()
        if header.split("/")[-1].strip() != CONTRACT["object_key"]:
            raise ValueError("wrong workshop")
        items = []
        for kind in ("button", "link"):
            for control in page.get_by_role(kind).all():
                if (not control.is_visible() or not control.is_enabled()
                        or control.get_attribute("hidden") is not None):
                    continue
                label = control.inner_text()
                if kind == "button":
                    action = _BUTTONS.get((role, label))
                    if not action or action in self._attempted:
                        continue
                    expected = RULES["offered" if role == "B" else "booked"]["value"]
                    if not expected.items() <= self._fields(page).items():
                        continue
                elif (role != "B" or control.get_attribute("href") not in _LINKS
                      or control.get_attribute("target") not in (None, "_self")):
                    continue
                items.append({"kind": kind, "label": label})
        return [item for item in items if items.count(item) == 1]

    def perform(self, role, op, target, tick):
        page = self._current(role)
        if not self.metadata["isolated"] or type(tick) is not int or tick < -1:
            raise ValueError("invalid session or tick")
        if op not in ("choose", "back", "refresh") or (op != "choose" and target is not None):
            raise ValueError("unexpected operation or target")
        history = self._history[role]
        step = op + "_" + role
        if op == "choose":
            if target not in self.choices(role):
                raise ValueError("unavailable or unauthorized control")
            label = target["label"]
            if target["kind"] == "button":
                path = _BUTTONS[role, label]
                with self._navigation(role, "POST", path):
                    event = super().press(role, label, step, tick)
            else:
                link = page.get_by_role("link", name=label, exact=True)
                if link.count() != 1 or not link.is_visible() or not link.is_enabled():
                    raise ValueError("link no longer available")
                path = link.get_attribute("href")
                if path not in _LINKS or link.get_attribute("target") not in (None, "_self"):
                    raise ValueError("unsafe link")
                with self._navigation(role, "GET", path), page.expect_navigation(wait_until="load") as pending:
                    link.click()
                event = self._observe(role, step, tick, pending.value, "GET")
            history.append((event["method"], event["path"]))
            return event

        if op == "back":
            if not self.can_back(role):
                raise ValueError("no safe history entry")
            with self._navigation(role, "GET", history[-2][1]):
                response = page.go_back(wait_until="load")
            history.pop()
        elif not self.can_refresh(role):
            raise ValueError("no safe page to refresh")
        elif history[-1][0] == "POST":
            # Reopen the last actually observed GET. Never reload a receipt,
            # and never offer back through the POST entry this leaves behind.
            path = history[-2][1]
            with self._navigation(role, "GET", path):
                response = page.goto(self.url + path, wait_until="load")
            history.append(("GET", path))
        else:
            with self._navigation(role, "GET", history[-1][1]):
                response = page.reload(wait_until="load")
        return self._observe(role, step, tick, response, "GET")

    def _observe(self, role, step, tick, response, method):
        page = self.pages[role]
        path = urlsplit(page.url).path
        if path not in _FILLER:
            return super()._observe(role, step, tick, response, method)

        # The four secondary B views display a section heading without a
        # person's name. Require the already verified context and exact view.
        context = self.contexts[role]
        heading = page.locator("main h1:visible").inner_text()
        header = page.locator("main small:visible").inner_text()
        if (role != "B" or not context["identity_verified"] or heading != _FILLER[path]
                or header.split("/")[-1].strip() != CONTRACT["object_key"]
                or not response or response.status != 200 or response.url != page.url
                or response.url != self.url + path or method != "GET" or response.request.method != "GET"
                or not response.request.is_navigation_request() or page.locator("button:visible").count()):
            raise RuntimeError("invalid personal section")
        links = [a.inner_text() for a in page.get_by_role("link").all() if a.is_visible()]
        text = page.locator("main").inner_text()
        notes = [s.strip() for s in text.splitlines() if s.strip() not in
                 {heading, header, *links, page.locator("footer").inner_text()}]
        note = " ".join(notes)
        self._sequence += 1
        shot = self.directory / f"{self._sequence:02}-{step}.png"
        image = page.screenshot(path=shot, animations="disabled")
        return dict(event_id=new_id(), sequence=self._sequence, context_id=context["context_id"],
                    step=step, role=role, tick=tick, method=method, status=response.status,
                    path=path, final_method=response.request.method, fields=self._fields(page),
                    heading=heading, header=header, note=note, controls=[], buttons=[], enabled=[], links=links,
                    dom_sha256=sha256(page.content().encode()).hexdigest(),
                    screenshot=shot.relative_to(self.directory.parent.parent).as_posix(),
                    screenshot_sha256=sha256(image).hexdigest(), monotonic_ms=self._ms())
