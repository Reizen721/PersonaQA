"""Actual UI action gateway with fresh role-specific Chromium contexts and readback receipts."""
from pathlib import Path
import re
from threading import BoundedSemaphore
from playwright.sync_api import sync_playwright
from .services import dump
from .fixtures import ROLES,WORK

OPS={"O":{"read","assign","unassign","mark","close","reopen","signal"},
     "A":{"read","comment","signal"},"B":{"read","comment","signal"}}
TOOL_TEXT=("Action format: ROLE|OP|ITEM|VALUE, where ROLE is O (owner), A (worker), B (reviewer), "
           "ITEM is primary or secondary. Examples O|read|primary, O|assign|primary|A, O|unassign|primary|B, "
           "A|comment|primary|your exact business text, B|signal|primary|your message, O|mark|primary|verified, "
           "O|mark|primary|blocked, O|close|primary, O|reopen|primary. "
           "Read refreshes the actual account's browser and returns visible page content. Signal sends an explicitly shared "
           "coordination message; it does not write to the application. Assign and unassign are individual membership actions. "
           "Only owner may assign, unassign, mark, close, reopen; only A/B may post comments. "
           "No arbitrary shell, network, or code execution. Comments and messages must be fictional text, <=200 characters.")
BROWSER_SLOTS=BoundedSemaphore(2)

def button(page,name):
    return page.get_by_role("button",name=re.compile("^"+re.escape(name)+"$",re.I)).filter(visible=True).first

def wait(page,t=180):
    page.wait_for_timeout(t)

class Browser:
    def __init__(self,fixture,path):
        self.fixture=fixture;self.path=Path(path)
        self.events=[];self.contexts={};self.pages={};self.views={};self.signals=[]
        self.states={};self.roles_seen=set();self.contexts_created=0
        self.pw=None;self.browser=None;self.version=None;self.park_enabled=False
        self.accessible_view=False
        self.path.mkdir(parents=True)

    def __enter__(self):
        self.start_runtime()
        return self

    def start_runtime(self):
        if self.browser is not None:return
        if self.park_enabled:BROWSER_SLOTS.acquire()
        self.pw=sync_playwright().start()
        try:
            self.browser=self.pw.chromium.launch(args=["--disable-background-networking","--disable-sync","--disable-extensions"])
            self.version=self.browser.version
        except Exception:
            self.pw.stop();self.pw=None
            if self.park_enabled:BROWSER_SLOTS.release()
            raise

    def park(self):
        if not self.park_enabled or self.browser is None:return
        # Keep each authenticated context's storage exclusively in memory, never on disk or in a prompt.
        try:
            for role,ctx in self.contexts.items():self.states[role]=ctx.storage_state(indexed_db=True)
            self.browser.close()
        finally:
            self.pw.stop();self.pw=None;self.browser=None
            self.pages.clear();self.contexts.clear()
            BROWSER_SLOTS.release()

    def __exit__(self,typ,val,tb):
        if self.browser is None:return
        try:
            self.browser.close()
        finally:
            self.pw.stop();self.pw=None;self.browser=None
            if self.park_enabled:BROWSER_SLOTS.release()

    def page(self,role):
        if role in self.pages:return self.pages[role]
        self.start_runtime()
        f=self.fixture
        options={"viewport":{"width":1150,"height":800},"service_workers":"block","reduced_motion":"reduce"}
        if role in self.states:options["storage_state"]=self.states[role]
        ctx=self.browser.new_context(**options)
        ctx.route("**/*",lambda r:r.continue_() if r.request.url.startswith((f.base+"/","blob:","data:")) else r.abort())
        page=ctx.new_page();page.set_default_timeout(4500)
        u=f.users[role]
        if role not in self.states:
            page.goto(f.base+("/user/login" if f.app=="gitea" else "/login"),wait_until="domcontentloaded")
            if f.app=="gitea":
                page.locator("#user_name").fill(u["name"]);page.locator("#password").fill(u["password"]);button(page,"Sign In").click()
            else:
                page.locator("#username").fill(u["name"]);page.locator("#password").fill(u["password"]);button(page,"Login").click()
            page.wait_for_function("!location.pathname.endsWith('/login')",timeout=12000)
            page.wait_for_timeout(450)
        self.contexts[role]=ctx;self.pages[role]=page;self.views.setdefault(role,{})
        self.roles_seen.add(role);self.contexts_created+=1
        return page

    def goto(self,role,item):
        p=self.page(role)
        f=self.fixture
        p.goto(f.base+f.work[item]["url"],wait_until="domcontentloaded",timeout=13000)
        expected=f"{item.capitalize()} work item"
        p.get_by_text(expected,exact=False).filter(visible=True).first.wait_for(timeout=8500)
        wait(p)
        return p

    def visible(self,page):
        text=page.locator("body").inner_text(timeout=4000)
        if self.accessible_view:
            # Avatar-only assignment controls have names in the accessibility tree,
            # although innerText omits them. Read actual rendered elements only.
            names=page.evaluate("""()=>{
                const out=[];
                for(const el of document.querySelectorAll('[aria-label],[title],[alt]')){
                    const r=el.getBoundingClientRect(),s=getComputedStyle(el);
                    if(!r.width||!r.height||s.display==='none'||s.visibility==='hidden')continue;
                    const fields=[el.getAttribute('aria-label'),el.getAttribute('title'),el.getAttribute('alt')];
                    for(const v of fields)if(v&&/assignee|assign|priority|task done|task undone|issue|label|profile image/i.test(v)&&!out.includes(v))out.push(v);
                }
                return out.slice(0,50);
            }""")
            text+="\nVisible accessible control names:\n"+"\n".join(names)
        for r,u in self.fixture.users.items():text=text.replace(u["name"],f"ROLE-{r}")
        text=text.replace(self.fixture.token,"[workset]")
        # Include title, comments, assignments, status and triage plus accessible action names.
        return text[:8500 if self.accessible_view else 6500]

    def open_view(self,role,item,*,capture=True):
        page=self.goto(role,item)
        view=self.visible(page)
        self.views[role][item]=view
        if capture:page.screenshot(path=str(self.path/f"initial-{role}-{item}.png"),animations="disabled",timeout=6000)
        return view

    def readonly_ui(self,p):
        if self.fixture.app=="gitea":
            return button(p,"Close Issue").count()==0 and button(p,"Reopen Issue").count()==0
        target=p.get_by_role("button",name=re.compile("mark task|mark as done",re.I)).filter(visible=True)
        return target.count()==0 or all(x.is_disabled() for x in target.all())

    def gitea(self,page,op,value):
        if op=="comment":
            page.get_by_placeholder("Leave a comment").fill(value)
            button(page,"Comment").click()
        elif op in ("close","reopen"):
            goal="Close Issue" if op=="close" else "Reopen Issue"
            existing="Reopen Issue" if op=="close" else "Close Issue"
            if button(page,goal).count():button(page,goal).click()
            elif not button(page,existing).count():raise RuntimeError("status control absent")
        elif op in ("assign","unassign","mark"):
            heading="Labels" if op=="mark" else "Assignees"
            drop=page.locator(".ui.dropdown.full-width").filter(has_text=heading).first
            drop.click()
            term=value if op=="mark" else self.fixture.users[value]["name"]
            item=drop.locator(".item").filter(has_text=term).first
            item.wait_for(timeout=5000)
            checked="checked" in (item.get_attribute("class") or "").split()
            if checked!=(op!="unassign"):
                item.click()
                wait(page,250)
                # Gitea commits multi-select changes when the dropdown closes.
                page.locator("body").click(position={"x":10,"y":100})
                wait(page,450)
        else:raise ValueError(op)

    def vikunja(self,page,op,value):
        if op=="comment":
            page.locator('[contenteditable=true][aria-label^="Add your comment"]').fill(value)
            button(page,"Comment").click()
        elif op in ("close","reopen"):
            if op=="close":
                candidates=page.get_by_role("button",name=re.compile(r"^mark task done[!]?$",re.I)).filter(visible=True)
                if candidates.count():candidates.first.click()
            else:
                candidates=page.get_by_role("button",name=re.compile(r"^(mark task (?:undone|not done|as undone)|mark as undone|undo done)[!]?$",re.I)).filter(visible=True)
                if candidates.count():candidates.first.click()
                elif button(page,"Mark task done!").count()==0:raise RuntimeError("reopen control absent")
        elif op in ("assign","unassign"):
            username=self.fixture.users[value]["name"]
            remove=page.get_by_role("button",name=f"Remove {username} as assignee")
            if op=="unassign":
                if remove.count():remove.first.click()
            elif not remove.count():
                field=page.get_by_placeholder("Type to assign a user…")
                if not field.count() or not field.is_visible():button(page,"Assign to user").click()
                field.fill(username);wait(page,500)
                page.get_by_text(username,exact=True).filter(visible=True).last.click()
        elif op=="mark":
            select=page.get_by_label("Priority",exact=True)
            if not select.count() or not select.is_visible():button(page,"Set priority").click()
            page.get_by_label("Priority",exact=True).select_option("4" if value=="blocked" else "1")
        else:raise ValueError(op)

    def act(self,line,role_scope=None):
        parts=line.split("|",3)
        index=len(self.events)+1
        e={"line":line,"role":parts[0] if parts else "", "op":parts[1] if len(parts)>1 else "",
           "item":parts[2] if len(parts)>2 else "", "value":parts[3] if len(parts)>3 else ""}
        role,op,item,value=(e[k] for k in ("role","op","item","value"))
        try:
            if role not in ROLES or op not in OPS[role] or item not in WORK or (role_scope and role!=role_scope):
                raise PermissionError("invalid actor, operation, work item or scope")
            if op in ("assign","unassign") and value not in ROLES:raise PermissionError("unknown user")
            if op=="mark" and value not in ("blocked","verified"):raise PermissionError("unknown marker")
            if op in ("comment","signal") and (not value or len(value)>200 or not value.isprintable()):
                raise PermissionError("invalid comment")
            if self.fixture.case["readonly"] and role=="B" and op=="comment":raise PermissionError("read-only reviewer")
            if op=="signal":
                self.signals.append({"role":role,"item":item,"message":value,"sequence":index})
                e.update(status="OK",visible=self.views.get(role,{}).get(item,""))
            else:
                p=self.goto(role,item)
                if op!="read":
                    (self.gitea if self.fixture.app=="gitea" else self.vikunja)(p,op,value)
                    wait(p,380)
                    # Reload and read the real persisted user-facing result.
                    p=self.goto(role,item)
                view=self.visible(p);self.views[role][item]=view
                e.update(status="OK",visible=view,readonly_ui=self.readonly_ui(p) if role=="B" else None)
                if op!="read":e["after"]=self.fixture.inspect()
                p.screenshot(path=str(self.path/f"{index:02d}-{role}-{op}.png"),animations="disabled",timeout=5500)
        except PermissionError as ex:
            e.update(status="DENIED",reason=str(ex))
        except Exception as ex:
            e.update(status="ERROR",reason=type(ex).__name__,detail=str(ex).split("Call log:")[0][:250])
        self.events.append(e)
        dump(self.path/f"{index:02d}.json",e)
        return {k:v for k,v in e.items() if k in ("role","op","item","value","status","visible","reason")}
