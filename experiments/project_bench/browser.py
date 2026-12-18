"""Read-only browser probes. All mutations and form changes are in private copies/contexts."""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from urllib.parse import urlsplit
from playwright.sync_api import sync_playwright
import csv
import io
import json
import re

from .prepare import OUT, SOURCES

CATALOG = {
    "ZenAnalysis": {
        "overview": "Inspect the overview of the included example dataset and its statistics.",
        "csv_plain": "Import a small CSV with numerical zeros and text, export the current dataset.",
        "csv_quoted": "Import quoted CSV fields containing commas and escaped quotes; export JSON.",
        "tsv": "Import a tab-separated file and export the rows.",
        "json": "Import JSON with a field introduced in a later row, export JSON.",
        "invalid_csv": "Try a malformed file with duplicate column headers.",
        "clean_mean": "Apply mean imputation and deduplication to a dirty fixture, export the rows.",
        "clean_median": "Apply median imputation to a skewed dataset, export the rows.",
        "clean_zero": "Apply zero imputation to a numeric column, export the rows.",
        "clean_minmax": "Apply min–max normalization to known values, export the rows.",
        "restore": "Clean a dataset, restore its original snapshot and export the restored rows.",
        "report_title": "Change the report title, download standalone HTML and inspect its title and body.",
        "report_markup": "Use literal angle-bracket text in a report title and inspect the exported HTML for unintended markup.",
        "chart": "Open the visualization workbench on the sample dataset and inspect the chart canvas.",
        "forecast": "Import a known linear dataset, open analysis, inspect the displayed equation and fit."
    },
    "PersonalSite": {
        "home": "Open the home page and inspect the displayed article list and title.",
        "about": "Use the About link and read the destination heading.",
        "archives": "Use Archives and inspect the visible article titles.",
        "category": "Open the project category from an article and read its article list.",
        "tags": "Follow the open-source-project tag from a project post, inspect article list.",
        "home_post": "Follow the ZenAnalysis article link on the homepage and inspect the destination.",
        "archive_post": "Find ContractGuard on the archive page, click it and inspect the destination.",
        "search_zen": "Use local search for the ZenAnalysis project, open the matching result.",
        "search_contract": "Use local search for ContractGuard, open the matching result.",
        "search_empty": "Search a random nonexistent keyword and inspect the result list.",
        "theme": "Switch light/dark mode and reload to check persistence.",
        "mobile_menu": "Use the mobile menu to navigate to archives.",
        "mobile_layout": "Inspect a narrow article viewport for horizontal overflow.",
        "page404": "Open the site's published 404 page and inspect navigation back to home.",
    }
}
SMOKE = {
    "ZenAnalysis": ["overview","csv_plain","json","clean_mean","clean_zero","restore","chart","forecast"],
    "PersonalSite": ["home","about","archives","category","tags","search_contract","mobile_layout","page404"]
}
MUTATION_TO_PROBE = {"z-quoted":"csv_quoted","z-median":"clean_median","z-minmax":"clean_minmax",
                     "z-report":"report_title","s-home":"home_post","s-archive":"archive_post",
                     "s-search":"search_zen","s-theme":"theme"}
CSV = {
    "csv_plain": ("id,amount,label\n1,0,Alpha\n2,8,Beta\n", [{"id":1,"amount":0,"label":"Alpha"},{"id":2,"amount":8,"label":"Beta"}]),
    "csv_quoted": ('id,amount,label\n1,5,"North, West"\n2,8,"He said ""yes"""\n',
                   [{"id":1,"amount":5,"label":"North, West"},{"id":2,"amount":8,"label":'He said "yes"'}]),
    "tsv": ("id\tamount\tlabel\n1\t2\tOne\n2\t3\tTwo\n",[{"id":1,"amount":2,"label":"One"},{"id":2,"amount":3,"label":"Two"}]),
    "clean_mean": ("amount,label\n2,A\n8,B\n,B\n8,B\n", [{"amount":2,"label":"A"},{"amount":8,"label":"B"},{"amount":5,"label":"B"}]),
    "clean_median": ("amount,label\n1,A\n3,B\n20,C\n100,D\n,E\n",
                     [{"amount":1,"label":"A"},{"amount":3,"label":"B"},{"amount":20,"label":"C"},{"amount":100,"label":"D"},{"amount":11.5,"label":"E"}]),
    "clean_zero": ("amount,label\n2,A\n8,B\n,C\n",[{"amount":2,"label":"A"},{"amount":8,"label":"B"},{"amount":0,"label":"C"}]),
    "clean_minmax": ("amount,label\n10,A\n20,B\n30,C\n",[{"amount":0,"label":"A"},{"amount":0.5,"label":"B"},{"amount":1,"label":"C"}]),
    "restore": ("amount,label\n2,A\n8,B\n,C\n",[{"amount":2,"label":"A"},{"amount":8,"label":"B"},{"amount":None,"label":"C"}]),
}

class QuietHandler(SimpleHTTPRequestHandler):
    def log_message(self,*args):
        pass

def serve(path):
    s=ThreadingHTTPServer(("127.0.0.1",0),partial(QuietHandler,directory=str(path)))
    Thread(target=s.serve_forever,daemon=True).start()
    return s,f"http://127.0.0.1:{s.server_port}"

def settle(page,ms=250):
    page.wait_for_timeout(ms)

def click(page,text):
    page.get_by_text(text,exact=True).filter(visible=True).first.click(timeout=4000)
    settle(page)

def nav(page,base,relative):
    r=page.goto(base+relative,wait_until="load",timeout=16000)
    if "#/" in relative or page.locator("#app").count():
        page.locator(".app-shell").wait_for(timeout=16000)
    settle(page,450)
    return r.status if r else None

def download(page,title,folder,filename):
    with page.expect_download(timeout=6500) as d:
        page.get_by_role("button",name=title,exact=True).click()
    downloaded=d.value
    path=folder/filename
    downloaded.save_as(path)
    return path

def upload(page,name,body):
    page.locator('input[type="file"]').set_input_files({"name":name,"mimeType":"application/octet-stream","buffer":body.encode("utf8")},timeout=12000)
    settle(page,450)
    return page.locator("body").inner_text()

def option(page,field,value):
    item=page.locator(".n-form-item").filter(has_text=field).first
    if item.locator(".n-base-selection").inner_text().strip()==value:
        return
    item.locator(".n-base-selection").click(timeout=3500)
    page.locator(".n-base-select-option:visible").filter(has_text=value).last.click(timeout=6000)
    settle(page)

def zen(page,url,probe,folder):
    if probe=="overview":
        nav(page,url,"/")
        return {"title":page.title(),"body":page.locator("body").inner_text()[:1900]}
    if probe in CSV or probe in ("json","invalid_csv","forecast"):
        nav(page,url,"/#/datasets")
        if probe in CSV:
            body,_=CSV[probe]
            ext="tsv" if probe=="tsv" else "csv"
            filename="qa-"+probe+"."+ext
        elif probe=="json":
            filename,body="qa-late.json",json.dumps([{"id":1,"amount":0},{"id":2,"amount":2,"extra":"late"}])
        elif probe=="forecast":
            filename,body="qa-linear.csv","x,y\n1,3\n2,5\n3,7\n4,9\n5,11\n"
        else:
            filename,body="qa-invalid.csv","x,x\n1,2\n"
        observed=upload(page,filename,body)
        name=filename.rsplit(".",1)[0]
        current=page.locator(".header-left").inner_text().replace("\n"," ")
        success=name in current
        msg=page.locator(".n-message-content").all_inner_texts()
        if probe=="invalid_csv" or not success:
            return {"input":body,"imported":success,"active":current,"messages":msg}
        if probe=="forecast":
            click(page,"统计分析")
            option(page,"目标变量","y (y)")
            option(page,"解释变量","x (x)")
            settle(page)
            return {"input":body,"imported":success,"equation":page.locator(".equation-code").inner_text(),
                    "metrics":page.locator(".metric-strip").inner_text(),"preview":page.locator("body").inner_text()[-1000:]}
        if probe in ("clean_median","clean_zero"):
            option(page,"缺失值处理",{"clean_median":"中位数填充","clean_zero":"零值填充"}[probe])
        if probe=="clean_minmax":
            option(page,"数据标准化","区间归一化")
        if probe.startswith("clean_") or probe=="restore":
            click(page,"执行清洗")
            if probe=="restore":click(page,"还原")
        data=json.loads(download(page,"导出数据",folder,"rows.json").read_text("utf8"))
        return {"input":body,"imported":True,"active":page.locator(".header-left").inner_text().replace("\n"," "),
                "messages":page.locator(".n-message-content").all_inner_texts(),"exported_rows":data}
    if probe.startswith("report_"):
        nav(page,url,"/#/reports")
        title="QA report title 42" if probe=="report_title" else '</title><meta name="qa-literal" content="probe"><title>Literal'
        page.get_by_placeholder("输入报告标题").fill(title)
        settle(page)
        path=download(page,"导出网页",folder,"report.html")
        content=path.read_text("utf8")
        parser=re.search(r"<title>(.*?)</title>",content,re.S)
        # Inspect the downloaded document in an actual Chromium page with scripts disabled.
        ctx=page.context.browser.new_context(java_script_enabled=False)
        try:
            preview=ctx.new_page()
            preview.route("**/*",lambda r:r.continue_() if r.request.url.startswith(("file:","data:")) else r.abort())
            preview.goto(path.as_uri(),wait_until="domcontentloaded")
            return {"input_title":title,"document_title":preview.title(),"preview_title":preview.locator("h1").first.inner_text(),
                    "literal_marker_elements":preview.locator('meta[name="qa-literal"]').count(),
                    "bytes":path.stat().st_size}
        finally: ctx.close()
    if probe=="chart":
        nav(page,url,"/#/visualize")
        settle(page,400)
        return {"title":page.title(),"canvases":page.locator("canvas").count(),"text":page.locator("body").inner_text()[:750]}
    raise ValueError(probe)

def post_link(page,selector,title):
    links=page.locator(selector).filter(has_text=title)
    if links.count()==0:
        return {"found":False,"heading":page.title()}
    link=links.first
    href=link.get_attribute("href")
    # Real pointer operation, normal navigation (including PJAX where available).
    link.click(timeout=4000)
    settle(page,700)
    return {"found":True,"href":href,"landing":urlsplit(page.url).path,"title":page.title(),
            "heading":page.locator("h1").first.inner_text(timeout=2000) if page.locator("h1").count() else ""}

def site(page,url,probe,folder):
    home=nav(page,url,"/")
    if probe=="home":
        return {"http_status":home,"title":page.title(),"articles":page.locator("a.article-title").all_inner_texts()}
    if probe=="about":
        return post_link(page,'#menus a',"关于")
    if probe=="archives":
        post_link(page,'#menus a',"归档")
        return {"title":page.title(),"landing":urlsplit(page.url).path,"text":page.locator("body").inner_text()[:1300]}
    if probe in ("category","tags"):
        nav(page,url,"/posts/project-zenanalysis/")
        key,label=("categories/projects","项目志") if probe=="category" else ("tags/%E5%BC%80","开源项目")
        links=page.locator("a").filter(has_text=label)
        candidates=[a for a in links.all() if key in (a.get_attribute("href") or "") and a.is_visible()]
        if not candidates:return {"found":False,"title":page.title()}
        href=candidates[0].get_attribute("href")
        candidates[0].click(timeout=4000);settle(page,700)
        return {"found":True,"href":href,"title":page.title(),"landing":urlsplit(page.url).path,
                "text":page.locator("body").inner_text()[:1500]}
    if probe=="home_post":
        return post_link(page,"a.article-title","ZenAnalysis")
    if probe=="archive_post":
        nav(page,url,"/archives/")
        return post_link(page,"a[href*='/posts/']","ContractGuard")
    if probe.startswith("search_"):
        term={"search_zen":"ZenAnalysis","search_contract":"ContractGuard","search_empty":"QA-NONEXISTENT-9f7288"}[probe]
        page.locator("#search-button > .search").click(timeout=4000)
        box=page.get_by_placeholder("检索篇章与关键词...")
        box.fill(term,timeout=7000)
        settle(page,950)
        results=page.locator("#local-search-results li a")
        listing=[{"label":x.inner_text(),"href":x.get_attribute("href")} for x in results.all()]
        if probe=="search_empty":return {"term":term,"results":listing,"result_text":page.locator("#local-search-results").inner_text()[:500]}
        relevant=[x for x in results.all() if term.lower() in x.inner_text().lower()]
        if not relevant:return {"term":term,"results":listing,"found":False}
        href=relevant[0].get_attribute("href")
        relevant[0].click(timeout=4000);settle(page,650)
        return {"term":term,"results":listing,"found":True,"href":urlsplit(href).path,
                "landing":urlsplit(page.url).path,"title":page.title()}
    if probe=="theme":
        before=page.locator("html").get_attribute("data-theme")
        # Side controls appear after scrolling.
        page.mouse.wheel(0,800);settle(page,350)
        if not page.locator("#darkmode").is_visible():
            page.locator("#rightside-config").click(timeout=3500);settle(page,350)
        page.locator("#darkmode").click(timeout=3500);settle(page,400)
        after=page.locator("html").get_attribute("data-theme")
        page.reload(wait_until="domcontentloaded");settle(page,700)
        return {"before":before,"after":after,"reloaded":page.locator("html").get_attribute("data-theme")}
    if probe=="mobile_menu":
        page.locator("#toggle-menu").click(timeout=4000);settle(page,350)
        return post_link(page,"#sidebar-menus a","归档")
    if probe=="mobile_layout":
        nav(page,url,"/posts/project-zenanalysis/")
        sizes=page.evaluate("()=>({viewport:innerWidth,document:document.documentElement.scrollWidth,body:document.body.scrollWidth})")
        return {"title":page.title(),**sizes}
    if probe=="page404":
        status=nav(page,url,"/404.html")
        return {"http_status":status,"title":page.title(),"body":page.locator("body").inner_text()[:450],
                "home_link":page.locator('a[href="/"]').count()}
    raise ValueError(probe)

def oracle(project,probe,data):
    if project=="ZenAnalysis":
        if probe in CSV:return data.get("exported_rows")==CSV[probe][1]
        if probe=="json":return data.get("exported_rows")==[{"id":1,"amount":0},{"id":2,"amount":2,"extra":"late"}]
        if probe=="invalid_csv":return not data["imported"]
        if probe=="report_title":
            return data["document_title"]==data["input_title"]+" - ZenAnalysis" and data["preview_title"]==data["input_title"]
        if probe=="report_markup":return data["literal_marker_elements"]==0
        if probe=="overview":return "ZenAnalysis" in data["title"] and "12 行" in data["body"]
        if probe=="chart":return "ZenAnalysis" in data["title"] and data["canvases"]>0
        if probe=="forecast":
            return data.get("imported") and re.search(r"1(?:\.0+)?\s*\+\s*2(?:\.0+)?\s*×\s*\(x\)",data.get("equation","")) is not None and "100.00%" in data.get("metrics","")
    else:
        if probe=="home":return data["http_status"]==200 and len(data["articles"])==7
        if probe in ("about","mobile_menu"):
            return data.get("landing")==("/about/" if probe=="about" else "/archives/")
        if probe=="archives":return data["landing"]=="/archives/" and "ContractGuard" in data["text"]
        if probe in ("category","tags"):return data.get("found") and "ZenAnalysis" in data.get("text","")
        if probe in ("home_post","archive_post","search_zen","search_contract"):
            term="ZenAnalysis" if probe in ("home_post","search_zen") else "ContractGuard"
            slug="/posts/project-"+term.lower()+"/"
            return data.get("found",False) and data.get("landing")==slug and term in data.get("title","")
        if probe=="search_empty":return not data["results"]
        if probe=="theme":return data["before"]!=data["after"] and data["after"]==data["reloaded"]
        if probe=="mobile_layout":return data["document"]<=data["viewport"]+1
        if probe=="page404":return data["http_status"]==200 and data["home_link"]>0
    raise ValueError("unregistered oracle")

def browser_probe(project,url,probe,folder):
    folder.mkdir(parents=True)
    mobile=probe in ("mobile_menu","mobile_layout")
    result={"probe":probe,"engine":"chromium"}
    with sync_playwright() as w:
        browser=w.chromium.launch()
        try:
            context=browser.new_context(viewport={"width":390 if mobile else 1360,"height":844},accept_downloads=True,
                                        service_workers="block",reduced_motion="reduce")
            # Serve the site's declared scripts and styles from the hash-pinned mirror.
            mirror=OUT/"cdn"
            manifest=json.loads((mirror/"manifest.json").read_bytes()) if project=="PersonalSite" else {}
            def route(r):
                resource=manifest.get(r.request.url)
                if r.request.url.startswith((url+"/","data:","blob:")):
                    r.continue_()
                elif resource and "file" in resource:
                    r.fulfill(status=200,body=(mirror/resource["file"]).read_bytes(),
                              content_type=resource["content_type"],headers={"Access-Control-Allow-Origin":"*"})
                else:r.abort()
            context.route("**/*",route)
            page=context.new_page()
            page.set_default_timeout(4500)
            errors=[]
            page.on("pageerror",lambda err:errors.append(str(err)[:160]))
            result["chromium"]=browser.version
            try:
                data=(zen if project=="ZenAnalysis" else site)(page,url,probe,folder)
                result.update(observation=data,verdict="PASS" if oracle(project,probe,data) else "FAIL")
            except Exception as exc:
                result.update(verdict="ERROR",observation={"automation_error":type(exc).__name__,
                     "detail":str(exc).split("Call log:")[0][:350],"url":urlsplit(page.url).path,
                     "page_text":page.locator("body").inner_text(timeout=1500)[:450] if page.locator("body").count() else ""})
            result["page_errors"]=errors
            page.screenshot(path=str(folder/"page.png"),timeout=6000,animations="disabled")
            context.close()
        finally:browser.close()
    (folder/"result.json").write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding="utf8")
    return result

def roots():
    return {
        ("ZenAnalysis","original"):SOURCES/"ZenAnalysis/frontend/dist",
        ("ZenAnalysis","variant"):OUT/"mutants/ZenAnalysis/dist",
        ("PersonalSite","original"):SOURCES/"PersonalSite",
        ("PersonalSite","variant"):OUT/"mutants/PersonalSite"
    }

if __name__=="__main__":
    import argparse
    parser=argparse.ArgumentParser()
    parser.add_argument("--out",default="preflight")
    args=parser.parse_args()
    jobs=[(p,v,probe) for p,v in roots() for probe in CATALOG[p]]
    servers={key:serve(path) for key,path in roots().items()}
    def run(job):
        p,v,probe=job
        try:
            r=browser_probe(p,servers[p,v][1],probe,OUT/args.out/p/v/probe)
            print(p,v,probe,r["verdict"],flush=True)
        except Exception as e:
            print(p,v,probe,"HARNESS_ERROR",type(e).__name__,flush=True)
    try:
        with ThreadPoolExecutor(max_workers=4) as pool:list(pool.map(run,jobs))
    finally:
        for server,url in servers.values():server.shutdown()
