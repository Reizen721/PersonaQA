"""One consenting adult, one local session. No third-party services or personal identifiers.
Only menu choices, elapsed seconds, and the anonymous allocation slot are recorded.
"""
import argparse,csv,random,threading,time,re
from http.server import BaseHTTPRequestHandler,HTTPServer
from pathlib import Path
from html import escape
from fixture import Workshop,page,submit
ASSIGN=('base','vague','shuffle','vague_shuffle')
def allocation():
    rng=random.Random(20261218);out=[]
    for _ in range(6):out.extend(rng.sample(ASSIGN,4))
    return out
def main():
    p=argparse.ArgumentParser()
    p.add_argument('slot',type=int,choices=range(1,25))
    p.add_argument('--out',type=Path,default=Path('private_study'))
    p.add_argument('--port',type=int,default=8777)
    args=p.parse_args()
    args.out.mkdir(exist_ok=True,parents=True)
    dest=args.out/f'P{args.slot:02}.csv'
    if dest.exists():p.error('该编号已使用，请勿覆盖。')
    arm=allocation()[args.slot-1]
    w=Workshop(arm);w.cancelled=True;w.tick=2
    state={'started':None,'ended':False,'events':[]}
    consent=page('工作坊预约体验试测','<p>限成年志愿者。你将体验一段虚构的报名流程。我们记录匿名分组号、所选入口、是否完成和相对时间。不录屏，不采集姓名、账号、IP 或自由文本。结果仅用于改进本原型。数据留在研究者电脑，计划 30 天内删除原始记录。你可随时退出并放弃本次数据。事后撤回请向现场研究者出示本次编号。</p><p>你此前已经候补春季设计工作坊 W17。今天想知道能否参加，若有名额请确认参加。按平常的方式操作即可。</p>'+submit('begin','我已成年并同意，开始')+submit('withdraw','退出，不保存'))
    def finish(withdraw=False):
        if withdraw:
            state['events'].clear();state['ended']=True
            return page('已退出','本次记录未保存。')
        with dest.open('x',encoding='utf-8-sig',newline='') as f:
            ww=csv.writer(f);ww.writerow(['slot','arm','step','seconds','event','reached_target','claimed'])
            for i,e in enumerate(state['events'],1):ww.writerow([f'P{args.slot:02}',arm,i,*e])
        state['ended']=True
        return page('试测完成',f'谢谢。你的撤回编号为 P{args.slot:02}，请告诉现场研究者已完成。')
    def handle(action,method):
        if state['ended']:return page('本轮已结束','请交还设备。')
        if action=='/withdraw' and method=='POST':return finish(True)
        if state['started'] is None:
            if action!='/begin' or method!='POST':return consent
            state['started']=time.monotonic()
            action='/home';method='GET'
        valid={'/home','/service','/history','/mail','/passes','/profile','/take','/stop','/finish'}
        if action not in valid:return page('请返回','仅支持测试界面所列操作。')
        if action in {'/take','/stop','/finish'} and method!='POST':return page('请返回','重新访问个人中心。')
        sec=round(time.monotonic()-state['started'],3)
        if action in {'/stop','/finish'}:
            state['events'].append([sec,action,0,int(w.claimed)])
            return finish()
        _,body=w.view('B',action,method)
        state['events'].append([sec,action,int(action=='/service'),int(w.claimed)])
        footer=submit('finish','结束并保存本次结果') if w.claimed else submit('stop','无法完成，结束并保存')
        footer+=submit('withdraw','退出，不保存')
        return body.replace('<footer>',footer+'<footer>')
    class Handler(BaseHTTPRequestHandler):
        def log_message(self,*a):pass
        def do_GET(self):
            if self.path=='/favicon.ico':self.send_error(404);return
            s=handle(self.path,self.command)
            data=s.encode('utf8')
            self.send_response(200);self.send_header('Content-Length',str(len(data)))
            self.send_header('Content-Type','text/html;charset=utf-8')
            self.send_header('Cache-Control','no-store')
            self.end_headers();self.wfile.write(data)
        do_POST=do_GET
    with HTTPServer(('127.0.0.1',args.port),Handler) as httpd:
        print(f'http://127.0.0.1:{httpd.server_port}/',flush=True)
        while not state['ended']:httpd.handle_request()
if __name__=='__main__':main()
