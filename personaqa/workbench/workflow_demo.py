"""A self-contained fictional three-role expense approval site and test contract."""

from contextlib import contextmanager
from html import escape
from http import HTTPStatus
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import secrets
from threading import Lock, Thread
from urllib.parse import parse_qs, urlsplit


TITLE = "Conference travel reimbursement"
AMOUNT = "120.00"
ROLES = {"A": "Requester", "B": "Reviewer", "O": "Observer"}


DEMO_WORKFLOW = {
    "roles": [{"id": role, "name": name} for role, name in ROLES.items()],
    "steps": [
        {"role": "A", "action": "navigate", "target": "/start/A"},
        {"role": "A", "action": "expect_text", "target": "body", "value": "Requester workspace"},
        {"role": "A", "action": "fill", "target": "#request-title", "value": TITLE},
        {"role": "A", "action": "fill", "target": "#request-amount", "value": AMOUNT},
        {"role": "A", "action": "choose", "intent": "Submit the reimbursement request for reviewer approval.",
         "allowed": [{"action": "click", "target": "#submit-request", "label": "Submit request for approval"},
                     {"action": "click", "target": "#save-draft", "label": "Save as draft"}]},
        {"role": "A", "action": "expect_text", "target": "body", "value": "Status: Pending review"},
        {"role": "B", "action": "navigate", "target": "/start/B"},
        {"role": "B", "action": "expect_text", "target": "body", "value": "Reviewer workspace"},
        {"role": "B", "action": "expect_text", "target": "body", "value": TITLE},
        {"role": "B", "action": "expect_text", "target": "body", "value": f"Amount: ${AMOUNT}"},
        {"role": "B", "action": "choose", "intent": "Approve the pending conference travel reimbursement for $120.00.",
         "allowed": [{"action": "click", "target": "#approve-request", "label": "Approve request"},
                     {"action": "click", "target": "#reject-request", "label": "Reject request"}]},
        {"role": "B", "action": "expect_text", "target": "body", "value": "Approval recorded"},
        {"role": "O", "action": "navigate", "target": "/start/O"},
        {"role": "O", "action": "expect_text", "target": "body", "value": "Observer workspace"},
        {"role": "O", "action": "expect_text", "target": "body", "value": "Status: Approved"},
        {"role": "O", "action": "expect_text", "target": "body", "value": "Approved requests: 1"},
        {"role": "A", "action": "reload"},
        {"role": "A", "action": "expect_text", "target": "body", "value": "Status: Approved"},
    ],
}


class ApprovalState:
    def __init__(self, fault):
        self.fault = fault
        self.lock = Lock()
        self.sessions = {}
        self.request = None


def request_summary(item):
    if not item:
        return '<section aria-label="Request status"><p>No reimbursement request has been submitted.</p></section>'
    return (f'<section aria-label="Request status"><h2>Expense request</h2><p>{escape(item["title"])}</p>'
            f'<p>Amount: ${escape(item["amount"])}</p><p id="status">Status: {escape(item["status"])}</p></section>')


def page_content(role, item, notice):
    content = request_summary(item)
    if role == "A" and (item is None or item["status"] == "Draft"):
        title = escape(item["title"], quote=True) if item else ""
        amount = escape(item["amount"], quote=True) if item else ""
        content += f'''<form action="/submit" method="post"><h2>New reimbursement</h2>
            <label for="request-title">Request title</label><input id="request-title" name="title" required maxlength="160" value="{title}">
            <label for="request-amount">Expense amount (USD)</label><input id="request-amount" name="amount" type="number" min="0.01" step="0.01" required value="{amount}">
            <div class="actions"><button id="submit-request" type="submit">Submit request for approval</button>
            <button id="save-draft" type="submit" formaction="/draft">Save as draft</button></div></form>'''
    elif role == "B" and item and item["status"] == "Pending review":
        content += '''<form method="post" action="/approve"><h2>Review decision</h2><div class="actions">
            <button id="approve-request" type="submit">Approve request</button>
            <button id="reject-request" type="submit" formaction="/reject">Reject request</button></div></form>'''
    elif role == "O":
        approved = int(item is not None and item["status"] == "Approved")
        content += f'<section aria-label="Approval overview"><h2>Approval overview</h2><p id="approved-count">Approved requests: {approved}</p></section>'
    message = f'<p role="status" class="notice">{escape(notice)}</p>' if notice else ""
    return f'''<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<title>Expense approval · {ROLES[role]}</title><style>
*{{box-sizing:border-box}}body{{margin:0;background:#f1f5f9;color:#183047;font:16px/1.55 system-ui,sans-serif}}
main{{max-width:780px;margin:50px auto;padding:22px}}header{{margin-bottom:22px}}h1{{margin:0;font-size:28px}}
section,form{{background:white;border:1px solid #dce5ec;border-radius:13px;padding:20px;margin:15px 0}}h2{{font-size:20px;margin-top:0}}
label{{display:block;font-weight:bold;margin-top:12px}}input{{display:block;width:100%;padding:12px;border:1px solid #b7c8d6;border-radius:7px;font:inherit}}
.actions{{display:flex;gap:10px;margin-top:18px;flex-wrap:wrap}}button{{padding:11px 18px;background:#0f6477;color:white;border:0;border-radius:7px;font:inherit;cursor:pointer}}
button+button{{border:1px solid #98adba;background:white;color:#24465a}}.notice{{padding:12px;background:#e3f5ea;border-radius:8px}}
</style></head><body><main><header><p>PersonaQA fictional expense approval</p><h1>{ROLES[role]} workspace</h1></header>
{message}{content}</main></body></html>'''


@contextmanager
def workflow_demo(fault=False):
    """Start a fresh loopback fixture; all three independent sessions share one request."""
    if type(fault) is not bool:
        raise ValueError("fault must be a boolean")
    state = ApprovalState(fault)

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def permitted_host(self):
            return self.headers.get("Host") == f"127.0.0.1:{self.server.server_port}"

        def session(self):
            cookie = SimpleCookie()
            try:
                cookie.load(self.headers.get("Cookie", ""))
                token = cookie["pq-demo-session"].value
            except (KeyError, ValueError):
                return None
            return state.sessions.get(token)

        def redirect(self, path="/home", token=None):
            self.send_response(HTTPStatus.SEE_OTHER)
            self.send_header("Location", path)
            self.send_header("Cache-Control", "no-store")
            if token:
                self.send_header("Set-Cookie", f"pq-demo-session={token}; Path=/; HttpOnly; SameSite=Strict")
            self.send_header("Content-Length", "0")
            self.end_headers()

        def html(self, content):
            body = content.encode("utf-8")
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Security-Policy", "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'")
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            if not self.permitted_host():
                self.send_error(HTTPStatus.FORBIDDEN)
                return
            path = urlsplit(self.path).path
            with state.lock:
                session = self.session()
                if path.startswith("/start/"):
                    role = path.removeprefix("/start/")
                    if role not in ROLES or session and session["role"] != role:
                        self.send_error(HTTPStatus.FORBIDDEN)
                        return
                    if session:
                        self.redirect()
                        return
                    token = secrets.token_urlsafe(24)
                    state.sessions[token] = {"role": role, "notice": ""}
                    self.redirect(token=token)
                    return
                if path == "/favicon.ico":
                    self.send_response(HTTPStatus.NO_CONTENT)
                    self.end_headers()
                    return
                if path != "/home" or session is None:
                    self.send_error(HTTPStatus.FORBIDDEN if path == "/home" else HTTPStatus.NOT_FOUND)
                    return
                self.html(page_content(session["role"], state.request, session["notice"]))

        def form_values(self):
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if not 0 <= length <= 4096:
                    raise ValueError
                return parse_qs(self.rfile.read(length).decode("utf-8"), max_num_fields=8)
            except (ValueError, UnicodeDecodeError):
                return None

        def do_POST(self):
            if not self.permitted_host():
                self.send_error(HTTPStatus.FORBIDDEN)
                return
            values = self.form_values()
            if values is None:
                self.send_error(HTTPStatus.BAD_REQUEST)
                return
            path = urlsplit(self.path).path
            with state.lock:
                session = self.session()
                if session is None:
                    self.send_error(HTTPStatus.FORBIDDEN)
                    return
                role = session["role"]
                if path in ("/submit", "/draft") and role == "A":
                    if state.request and state.request["status"] != "Draft":
                        self.send_error(HTTPStatus.CONFLICT)
                        return
                    title = values.get("title", [""])[0].strip()
                    try:
                        amount = float(values.get("amount", [""])[0])
                    except ValueError:
                        amount = 0
                    if not title or len(title) > 160 or not 0 < amount <= 10_000:
                        self.send_error(HTTPStatus.BAD_REQUEST)
                        return
                    status = "Pending review" if path == "/submit" else "Draft"
                    state.request = {"title": title, "amount": f"{amount:.2f}", "status": status}
                    session["notice"] = "Request submitted" if path == "/submit" else "Draft saved"
                elif path in ("/approve", "/reject") and role == "B":
                    if not state.request or state.request["status"] != "Pending review":
                        self.send_error(HTTPStatus.CONFLICT)
                        return
                    if path == "/approve":
                        if not state.fault:
                            state.request["status"] = "Approved"
                        session["notice"] = "Approval recorded"
                    else:
                        state.request["status"] = "Rejected"
                        session["notice"] = "Rejection recorded"
                else:
                    self.send_error(HTTPStatus.FORBIDDEN)
                    return
                self.redirect()

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        server.daemon_threads = True
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}"
        finally:
            server.shutdown()
            thread.join(timeout=5)
