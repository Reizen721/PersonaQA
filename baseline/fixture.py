"""Local, fictitious, single-seat workshop. No internet, real messages or tickets."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from http.cookies import SimpleCookie
from contextlib import contextmanager
from urllib.parse import urlparse
from threading import Thread, RLock
import secrets, html, argparse
# The observer cannot import these labels from rendered pages.
CHOICES = ('base','grace','deadline','shuffle','vague','vague_shuffle','rejected','not_reserved',
           'lost_offer','misbound','claim_noop','stale_roster','extra_seat',
           'premature','missing_evidence','missing_cta')
SECTIONS = {'history':'我的活动','mail':'消息中心','service':'服务记录','passes':'电子凭证','profile':'个人设置'}
FILLER = {'history':'你已提交春季设计工作坊候补申请。此页展示报名历史。',
          'mail':'暂无新消息。','passes':'暂无可展示的电子凭证。','profile':'当前语言为简体中文。'}
STYLE = """body{font:17px/1.6 system-ui,sans-serif;background:#f2f5f9;color:#112b42;margin:0}
main{max-width:620px;padding:30px 26px;margin:6vh auto;background:white;border:1px solid #d7e2ec;border-radius:16px}
h1{font-size:26px;margin:14px 0} small{color:#185579;letter-spacing:1px}form{margin:0}
a,button{display:block;background:white;color:#16446b;padding:13px 16px;border:1px solid #cadae6;
border-radius:10px;text-decoration:none;margin:9px 0;font:inherit;text-align:left}
button{background:#125680;color:white;cursor:pointer}a:hover{background:#eef6fe}
output{display:block;color:#05675b;font-weight:bold;margin:10px 0}footer{margin-top:26px;color:#68788a;font-size:13px}"""
def page(title,body):
    return f'<!doctype html><html lang="zh"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>{title}</title><style>{STYLE}</style><main><small>春季设计工作坊　 /　 W17</small><h1>{title}</h1>{body}<footer>预约中心 · 本地演示 · 使用虚构数据</footer></main></html>'
def row(label,value):
    return f'<output aria-label="{label}">{html.escape(value)}</output>'
def link(k,t):
    return f'<a href="/{k}">{t}</a>'
def submit(k,t):
    return f'<form method="post" action="/{k}"><button>{t}</button></form>'
class Workshop:
    def __init__(self,case):
        if case not in CHOICES: raise ValueError(case)
        self.case=case
        self.cancelled=False
        self.claimed=False
        self.tick=0
        self.sessions={}
        self.lock=RLock()
    def view(self,actor,path,method):
        c=self.case
        if method=='POST':
            if (actor,path)==('A','/cancel'):
                self.cancelled=c!='rejected'
            elif (actor,path)==('B','/take') and self.cancelled and self.ready():
                if c not in {'misbound','not_reserved','claim_noop','lost_offer','missing_cta'}:
                    self.claimed=True
                path='/service'
            else:
                return 409,page('无法操作','请查看当前状态。')
        if actor=='A':
            return 200,page('阿禾 · 报名详情',row('报名状态','已取消' if self.cancelled else '已报名')+
                ('' if self.cancelled else submit('cancel','取消报名')))
        if actor=='O':
            if c=='missing_evidence' and self.cancelled:
                return 503,page('暂时无法读取','请稍后重试。')
            names,n,hold='阿禾',1,'无'
            if self.cancelled:
                names,n,hold='无',0,('无' if c=='not_reserved' else '小川')
                if c=='premature':
                    names,n='小川',1
                if self.claimed:
                    names,n,hold='小川',1,'无'
                    if c=='stale_roster': names,n,hold='无',0,'小川'
                    if c=='extra_seat': names,n='阿禾、小川',2
            return 200,page('组织者 · 名单',row('已报名',names)+row('已占名额',str(n))+row('临时预留',hold))
        if path=='/service':
            if self.claimed:
                body=row('候补状态','已报名')+row('关联活动','W17')
            elif self.ready() and c not in {'lost_offer','not_reserved'}:
                body=row('候补状态','待确认')+row('关联活动','W71' if c=='misbound' else 'W17')
                if c!='missing_cta': body+=submit('take','确认领取')
            else: body=row('候补状态','候补中')+row('关联活动','W17')
            return 200,page('小川 · 申请进度',body+link('home','返回'))
        if path[1:] in FILLER:
            return 200,page(SECTIONS[path[1:]],FILLER[path[1:]]+link('home','返回'))
        menu=SECTIONS.copy()
        if self.ready() and c not in {'vague','vague_shuffle'} and not self.claimed:
            menu['service']='候补名额 · 查看并确认'
        keys=list(menu)
        if c in {'shuffle','vague_shuffle'}: keys=keys[2:]+keys[:2]
        return 200,page('小川 · 个人中心',''.join(link(k,menu[k]) for k in keys))
    def ready(self):
        return self.cancelled and self.tick>={'grace':1,'deadline':2}.get(self.case,0)
def server_for(w,port=0):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self,*a): pass
        def do_GET(self):
            path=urlparse(self.path).path
            sc=SimpleCookie(self.headers.get('Cookie',''))
            sid=sc['demo'].value if 'demo' in sc else ''
            new=False
            with w.lock:
                if path in ('/start/A','/start/B','/start/O') and self.command=='GET':
                    sid=secrets.token_hex(16)
                    w.sessions[sid]=path[-1]
                    new=True
                    path='/home'
                if path=='/':
                    code,body=200,page('角色入口','每个角色请使用独立浏览器上下文。'+''.join(link('start/'+k,v) for k,v in [('A','阿禾'),('B','小川'),('O','组织者')]))
                elif sid not in w.sessions:
                    code,body=403,page('无会话',link('','回到入口'))
                else:
                    code,body=w.view(w.sessions[sid],path,self.command)
            raw=body.encode()
            self.send_response(code)
            self.send_header('Content-Type','text/html; charset=utf-8')
            self.send_header('Content-Length',str(len(raw)))
            self.send_header('Cache-Control','no-store')
            if new:self.send_header('Set-Cookie',f'demo={sid}; Path=/; HttpOnly; SameSite=Strict')
            self.end_headers()
            self.wfile.write(raw)
        do_POST=do_GET
    return ThreadingHTTPServer(('127.0.0.1',port),Handler)
@contextmanager
def running(case):
    w=Workshop(case)
    server=server_for(w)
    t=Thread(target=server.serve_forever,kwargs={'poll_interval':.01},daemon=True)
    t.start()
    def advance():
        with w.lock: w.tick+=1
    try: yield 'http://127.0.0.1:'+str(server.server_port),advance
    finally: server.shutdown();server.server_close();t.join()
if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('--case',choices=CHOICES,default='base')
    p.add_argument('--port',type=int,default=8770)
    p.add_argument('--after-release',action='store_true')
    args=p.parse_args()
    w=Workshop(args.case)
    if args.after_release: w.cancelled=True
    w.tick=2 # manual demo only shows the settled state
    s=server_for(w,args.port)
    print('http://127.0.0.1:'+str(s.server_port)+'/',flush=True)
    s.serve_forever()
