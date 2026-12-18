"""Generate an offline HTML evidence index. No network, JS, cookies or private data."""
from pathlib import Path
from html import escape
import json
D=Path(__file__).resolve().parent/'results'
def lines(f):return [json.loads(r) for r in (D/f).read_text(encoding='utf8').splitlines()]
def pack(xs):
    d={}
    for x in xs:d.setdefault(x['case'],[]).append(x)
    return d
def chip(v):
    return f'<b class="chip {v}">{dict(PASS="通过",FAIL="告警",UNKNOWN="缺证")[v]}</b>'
labels=dict(cancel='取消',reserved='检查预留',before='初始名单',waiting='初始候补',after='最终名单',a_read='刷新取消端',b_read='刷新接收端',claim='领取',first_choice='首次选择',menu='首页')
def timeline(ev):
    rows=[]
    for i,e in enumerate(ev):
        s=e['step']
        if s.startswith('start'):continue
        t=labels.get(s,'领取前名单' if s.startswith('pre') else '接收端检查')
        text=' · '.join(k+' '+str(v) for k,v in e['fields'].items())
        if e['status']!=200:text='HTTP '+str(e['status'])
        if 'enabled' in e:
            for k in e['buttons']:text+='　'+k+('（可点）' if k in e['enabled'] else '（禁用）')
        rows.append(f'<tr><td>{e["tick"]}</td><td>{e["role"]}</td><td>{t}</td><td>{escape(text)}</td></tr>')
    return '<div class="scroll"><table><thead><tr><th>拍</th><th>角色</th><th>操作</th><th>收到的页面内容</th></tr></thead>'+''.join(rows)+'</table></div>'
header="""<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>PersonaQA · 候补交接证据册</title><style>
*{box-sizing:border-box}body{margin:0;background:#f2f6f6;color:#142e41;font:16px/1.7 system-ui,sans-serif}
header{background:#102d40;color:white;padding:34px 0 30px}main,header div{width:min(940px,92%);margin:auto}
small,.id{font:600 13px/1.6 ui-monospace,monospace;letter-spacing:.04em;color:#19756e}
header small{color:#84ddc8}h1,h2,h3,p{margin:.45em 0}h1{font-size:clamp(26px,5vw,38px);letter-spacing:-.02em}
h2{font-size:24px;padding-top:22px;line-height:1.4}p{max-width:49em}
a{display:inline-block;text-decoration:none;color:#075e56;font-weight:bold;padding:9px 12px;border:1px solid #cee0df;border-radius:8px;margin:14px 3px 0 0}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(182px,1fr));gap:10px;margin-top:18px}
.grid div,details,aside{padding:16px 18px;background:white;border:1px solid #d7e1e5;border-radius:12px}
strong{font-size:29px;display:block;letter-spacing:-.03em}.note{color:#526174;font-size:14px}
details{margin:8px 0;padding:0}aside{margin:14px 0;border-left:4px solid #128071}
summary{cursor:pointer;line-height:1.65;padding:14px}summary:hover{background:#e9f2f3;border-radius:10px}
summary .id{display:inline-block;min-width:145px}section{padding:0 15px 14px}
.chip{white-space:nowrap;font-size:13px;display:inline-block;padding:2px 8px;border-radius:6px;background:#ecf2f6}
.PASS{color:#066356;background:#dcf5ed}.FAIL{color:#9c391b;background:#ffebde}.UNKNOWN{color:#7c5722;background:#fff1c7}
.scroll{overflow:auto}table{width:100%;border-collapse:collapse;font-size:14px;min-width:515px}
td,th{border-bottom:1px solid #dae4e8;text-align:left;vertical-align:top;padding:7px 8px}th{background:#e8f1f4}
footer{margin:40px 0;color:#53677a;font-size:13px}.miss{color:#a43d1a;font-weight:bold}
@media(max-width:450px){.grid{grid-template-columns:1fr 1fr}.grid div{padding:10px}summary .id{min-width:0;margin-right:8px}summary{font-size:14px}h2{font-size:21px}}
</style><header id="top"><div><small>PERSONAQA　 /　 LAB NOTES　 01　 /　 2026.12.18</small><h1>一个名额，三个人的页面</h1>
<p>阿禾取消后，小川应该先拿到临时预留，主动确认后才进入正式名单。点开记录，查看判定器在不同阶段读到了什么，又忽略了什么。</p></div></header>
<main><nav><a href="#extra">首批挑战</a> <a href="#late">扩展挑战</a> <a href="#ux">入口文案</a> <a href="#dev">开发集</a></nav>"""
v1=pack(lines('events.jsonl')+lines('challenge_v1.jsonl'))
v2=pack(lines('v2_http.jsonl')+lines('holdout_v2.jsonl'))
v3=pack(lines('v3.jsonl'))
assert len(v3)==28 and all(len(g)==3 for g in v3.values())
body=header+"""<div class="grid"><div>开发集 · 首版<strong>9 / 9</strong>已知故障命中</div><div>首批挑战 · 首版<strong>1 / 4</strong>额外故障命中</div><div>扩展挑战 · 二版<strong>1 / 4</strong>额外故障命中</div><div>修订后 · 三版<strong>28 / 28</strong>与已知预期一致</div></div>
<aside>这四个数字来自不同阶段，不能按提升曲线解读。均为自建 HTTP 站点的合成变体，每项三次重置。扩展挑战增加了规则。第三版已经见过全部案例，28 项包含 17 个故障、10 个正常变体、1 个缺证变体。</aside>
<p class="note">角色 A 为阿禾，B 为小川，O 为组织者。拍数是人工推进的顺序，−1 是操作前。表格来自 HTML 回复，未执行浏览器布局或真人测试。展开后展示第三版第 1 次记录，压缩包另含所有原始轨迹。</p>"""
for group,anchor,title,sub in [
    ('challenge','extra','第一批挑战 · 第一次漏掉了什么','独立编写的变体让“回执成功就是完成”这一假设失效。'),
    ('extended','late','扩展挑战 · 规则变了，观察也要变','按钮存在与按钮可用要分开判断。注意 disabled 健康对照与临时预留的归属。'),
    ('dev','dev','开发集 · 从同一条轨迹比较判定范围','首版的三组判定共用同一轨迹。发送端只看取消，终态检查领取结果和名单，时序检查还看预留阶段。')]:
    if group=='dev':
        body+='<h2 id="ux">入口文案 · 四次合成首选</h2><p>候补者只看文字菜单。两种排列中仅改动一项文字。列出各条件唯一一次模型首选，再通过本地站点确认是否一步到达领取页。未评估真人，也未观察后续自救。</p>'
        for obs in json.loads((D/'choices.json').read_text(encoding='utf8')):
            body+='<aside><small>'+obs['case']+'</small><br>'+'　 /　'.join('<b>'+k+'</b>' if k==obs['choice'] else k for k in obs['menu'])+'<p>首选「'+obs['choice']+'」 · '+('到达领取页' if obs['reached'] else '进入其他页面')+'</p></aside>'
    body+=f'<h2 id="{anchor}">{title}</h2><p>{sub}</p>'
    for key,seq in v3.items():
        item=seq[0]
        if item['group']!=group:continue
        hist=[]
        if key in v1:
            j=v1[key][0]['judgment']
            if group=='dev': hist+=['发起端 '+chip(j['sender']),'终态 '+chip(j['final'])]
            hist+=['v1 '+chip(j['temporal'])]
        hist+=['v2 '+chip(v2[key][0]['v2']),'v3 '+chip(item['verdict'])]
        first=v1[key][0]['judgment']['temporal'] if key in v1 else v2[key][0]['v2']
        miss=first!=item['expect']
        body+=('<details '+('open' if key=='claim_evaporates' else '')+'><summary><span class="id">'+key+'</span> '+('<span class="miss">初测漏报　</span>' if miss else '')+item['description']+'</summary><section><p>预期 '+chip(item['expect'])+'　'+'　'.join(hist)+'</p><p>v3 判定依据　'+item['reason']+'</p>'+timeline(item['events'])+'</section></details>')
    body+='<a href="#top">返回目录 ↑</a>'
body+='<footer>28 项均为开发记录，不计入正式盲测。网页可离线浏览。数据来自 results 目录，真实评测模板另外存放在 validation 目录中。</footer></main></html>'
(D/'PersonaQA_Evidence.html').write_text(body,encoding='utf8')
