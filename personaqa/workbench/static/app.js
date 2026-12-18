"use strict";
const $ = id => document.getElementById(id);
const token = document.querySelector('meta[name="workbench-token"]').content;
const labels = {script:"固定参考脚本",weak_prompt:"弱 Prompt",strong_prompt:"强 Prompt",single_agent:"单智能体",
  multi_agent:"原多智能体",multi_optimized:"V1 独立规划",multi_negotiated_v2:"V2 实时交接",
  multi_negotiated_v3:"V3 增强观察",multi_planner_v4:"V4 自主规划"};
const statusLabels = {queued:"等待中",running:"运行中",completed:"已完成",defect:"发现异常",
  unknown:"证据不足",error:"执行异常",cancelled:"已取消",interrupted:"上次中断",drift:"重放有差异"};
const projects = {ZenAnalysis:"ZenAnalysis",PersonalSite:"个人博客"};
const kinds = {suite:"W17 固定回归",case:"W17 单场景",research:"跨代策略实验",replay:"证据重放",doctor:"环境自检"};
let config = null, jobs = [], chosen = null, current = "run", comparisons = [], comparisonRecords = {};
let polling = false, submitting = false, keyUpdating = false, toastTimer;

function node(tag,text,cls) {
  const el = document.createElement(tag);
  if(text!==undefined) el.textContent=String(text);
  if(cls) el.className=cls;
  return el;
}
function append(parent,...children){parent.append(...children);return parent}
function text(id,value){$(id).textContent=String(value)}
function visible(id,value){$(id).hidden=!value}
function notice(message){
  text("toast",message);visible("toast",true);clearTimeout(toastTimer);
  toastTimer=setTimeout(()=>visible("toast",false),5000);
}
async function api(path,data) {
  const options=data===undefined?{cache:"no-store"}:{method:"POST",headers:{
    "Content-Type":"application/json","X-Workbench-Token":token},body:JSON.stringify(data)};
  const response=await fetch(path,options);
  const value=await response.json();
  if(!response.ok)throw Error(value.error||"请求失败");
  return value;
}
function button(label,fn,cls="button secondary compact"){
  const b=node("button",label,cls);b.type="button";b.addEventListener("click",fn);return b;
}
function stateBadge(job){return node("span",statusLabels[job.state]||job.state,"badge "+job.state)}
function title(job){
  const s=job.spec;
  const extra=s.kind==="case"?" · "+s.case:s.kind==="research"?" · "+(projects[s.project]||"两个项目"):s.kind==="replay"?" · "+s.case:"";
  return kinds[s.kind]+extra;
}
function date(value){
  if(!value)return "—";
  const d=new Date(value);
  return d.toLocaleString("zh-CN",{month:"2-digit",day:"2-digit",hour:"2-digit",minute:"2-digit",second:"2-digit",hour12:false});
}
function active(job){return job&&["running","queued"].includes(job.state)}
function liveModel(s){
  return s.kind==="case"&&s.mode==="explore"&&s.provider==="openai"||
    s.kind==="research"&&s.methods?.some(m=>m!=="script");
}
function setupStatus(id,label,tone=""){
  text(id,label);$(id).dataset.tone=tone;
}
function updateSetup(){
  if(!config)return;
  const browser=config.browser_status||{}, checking=browser.state==="checking"||jobs.some(j=>j.spec.kind==="doctor"&&active(j));
  const ready=browser.available===true&&!checking,failed=browser.available===false||browser.state==="error";
  setupStatus("setup-browser-status",checking?"检查中":ready?"已验证":failed?"需处理":"待检查",
    checking?"active":ready?"ready":failed?"warn":"");
  text("setup-browser-detail",checking?"等待浏览器自检结果。":ready?
    "Chromium "+(browser.browser_version||"")+" · "+date(browser.checked):
    browser.detail||"运行环境自检，确认浏览器可以正常启动。");
  $("setup-doctor").disabled=submitting||checking;
  const example=jobs.find(j=>j.spec.kind==="case"&&j.spec.case==="base"&&j.spec.mode==="reference");
  setupStatus("setup-example-status",example?statusLabels[example.state]||example.state:"待运行",
    active(example)?"active":example?.state==="completed"?"ready":example?"warn":"");
  $("setup-example").disabled=submitting||active(example)||!config.cases.includes("base");
  setupStatus("setup-key-status",config.key_available?"已配置":"待配置",config.key_available?"ready":"");
  const keyLocked=keyUpdating||jobs.some(j=>active(j)&&liveModel(j.spec));
  $("setup-key").disabled=keyLocked;$("key-save").disabled=keyLocked;$("key-clear").disabled=keyLocked;
  visible("key-clear",config.key_available);
  setupStatus("setup-research-status",config.research_available?"已就绪":"待准备",config.research_available?"ready":"");
  text("setup-research-detail",config.research_available?
    "项目快照与静态镜像已准备。":
    "按 README 准备项目快照及静态镜像。");
  text("setup-research",config.research_available?"开始策略实验":"查看实验设置");
  text("setup-summary",ready?"本地环境已就绪":checking?"正在检查环境":"建议先进行环境自检");
  text("stat-research",config.research_available?"已就绪":"待准备");
  text("app-version",config.version?"v"+config.version:"本地预览");
}
async function configureKey(key){
  if(keyUpdating||!config)return;
  keyUpdating=true;$("setup-key").value="";text("setup-key-message","");updateSetup();
  try{
    const result=await api("/api/config/key",{key});
    config.key_available=result.key_available;
    $("setup-key-message").classList.remove("is-error");
    text("setup-key-message",key?"已配置，仅本次会话有效。":"已清除会话密钥。");
  }catch(e){
    $("setup-key-message").classList.add("is-error");
    text("setup-key-message","保存失败，请检查密钥格式，或等待在线任务结束后重试。");
  }finally{
    keyUpdating=false;updateForm();
  }
}
const moduleDefinitions=[
  ["dispatch","任务与策略","选择执行方式"],
  ["browser","浏览器执行","隔离角色会话"],
  ["evidence","证据采集","事件与截图"],
  ["judge","独立验收","规则或冻结基线"],
  ["report","报告与重放","可复现记录"]
];
const moduleStates={waiting:"等待",active:"进行中",recorded:"已记录",done:"已完成",stopped:"已停止",preview:"待运行"};
const sourceNames={job:"任务队列",trace:"浏览器观察",batch:"轮次回执",research:"实验记录",doctor:"环境自检"};
const units={runs:"轮",checks:"检查项",operation:"项"};
function strategyName(s){
  if(s.kind==="doctor")return "Chromium 环境自检";
  if(s.kind==="research"){
    return "策略对照 · "+(liveModel(s)?"在线模型":"固定脚本")+" · "+s.methods.length+" 种策略";
  }
  if(s.kind==="replay")return "独立证据重放";
  if(s.kind==="suite"||s.mode==="reference")return "W17 固定参考脚本 · 无模型";
  if(s.provider==="openai")return (s.controller==="multi"?"多智能体":"单智能体")+" · 在线模型";
  return s.controller==="script"?"本地探索规则":(s.controller==="multi"?"多智能体":"单智能体")+" · 模拟决策";
}
function makeMeter(host,cls="runtime-meter"){
  const wrapper=node("div",undefined,cls),label=node("span","执行进度"),value=node("b",undefined,"meter-value");
  const bar=node("div",undefined,"progress-meter"),fill=node("span",undefined,"meter-fill");
  bar.setAttribute("role","progressbar");bar.setAttribute("aria-label","实际任务完成进度");
  append(wrapper,append(node("div",undefined,"meter-label"),label,value),append(bar,fill));
  host.append(wrapper);return {wrapper,label,value,bar,fill};
}
function showMeter(meter,job){
  const p=job?.progress||null, running=job?.state==="running";
  const known=Number.isFinite(p?.total)&&p.total>0&&Number.isFinite(p.done);
  const done=known?Math.max(0,Math.min(p.total,p.done)):0;
  const pct=known?Math.floor(done/p.total*100):0;
  const indeterminate=running&&(!known||p.indeterminate===true);
  meter.wrapper.hidden=!job;
  meter.bar.classList.toggle("indeterminate",indeterminate);
  meter.bar.classList.toggle("is-stopped",!!job&&["error","cancelled","interrupted"].includes(job.state));
  meter.fill.style.width=indeterminate?"":pct+"%";
  meter.value.textContent=known?done+" / "+p.total+" "+(units[p.unit]||"轮")+
    (indeterminate?" · "+(done===p.total?"等待收尾":"执行中"):" · "+pct+"%"):
    job?(job.state==="queued"?"等待执行":"暂无轮次回执"):"";
  if(known&&!indeterminate){
    meter.bar.setAttribute("aria-valuemin","0");meter.bar.setAttribute("aria-valuemax",p.total);
    meter.bar.setAttribute("aria-valuenow",done);
  }else{
    for(const key of ["aria-valuemin","aria-valuemax","aria-valuenow"])meter.bar.removeAttribute(key);
  }
  meter.bar.setAttribute("aria-valuetext",meter.value.textContent);
}
function ensureRuntime(host){
  if(host.runtimeView)return host.runtimeView;
  const heading=node("h3","执行架构与进度"),subtitle=node("div",undefined,"runtime-subtitle");
  const source=node("span",undefined,"runtime-source"),badge=node("span",undefined,"runtime-state");
  const mode=node("div",undefined,"runtime-mode"),phase=node("div",undefined,"runtime-phase");
  const frame=node("div",undefined,"runtime-frame"),grid=node("div",undefined,"runtime-node-grid");
  const observation=node("div",undefined,"runtime-observation"),cards={};
  append(host,append(node("div",undefined,"runtime-header"),
    append(node("div"),heading,subtitle),append(node("div",undefined,"runtime-head-right"),source,badge)));
  append(frame,append(node("div",undefined,"runtime-path-top"),mode,phase),grid,observation);
  for(const [id,name,description] of moduleDefinitions){
    const card=node("div",undefined,"module-card"),glyph=node("div",undefined,"module-glyph glyph-"+id);
    glyph.setAttribute("aria-hidden","true");
    append(glyph,...["box","line","mark"].map(n=>node("span",undefined,"glyph-"+n)));
    const status=node("span"),desc=node("span",description,"module-description");
    append(card,glyph,node("b",name,"module-name"),desc,
      append(node("div",undefined,"module-state"),node("span",undefined,"activity-dot"),status));
    card.dataset.module=id;grid.append(card);cards[id]={card,status,desc,description};
  }
  const roles=node("div",undefined,"role-strip"),roleChips={};
  for(const [id,label] of [["A","A · 阿禾"],["B","B · 小川"],["O","O · 组织者"]]){
    roleChips[id]=node("span",label,"role-chip");
    roles.append(roleChips[id]);
  }
  cards.browser.card.append(roles);
  host.append(frame);
  const meter=makeMeter(frame);const note=node("p",undefined,"runtime-footnote");host.append(note);
  host.runtimeView={heading,subtitle,source,badge,mode,phase,cards,roles,roleChips,observation,meter,note};
  return host.runtimeView;
}
function drawRuntime(host,job,selection){
  const view=ensureRuntime(host),runtime=job?.runtime,progress=job?.progress,s=job?.spec||selection;
  const running=job?.state==="running";
  const states=Object.fromEntries((runtime?.modules||[]).map(m=>[m.id,m.state]));
  host.dataset.running=String(!!running);
  view.heading.textContent=job?"执行架构与进度":"执行架构";
  view.subtitle.textContent=job&&host.id==="run-runtime"?title(job):"";
  view.subtitle.hidden=!view.subtitle.textContent;
  view.source.textContent=runtime?"状态来源："+(sourceNames[runtime.source]||"任务记录"):"";
  view.badge.textContent=job?(statusLabels[job.state]||job.state):"流程预览";
  view.badge.dataset.state=job?.state||"preview";
  view.mode.textContent=strategyName(s);
  view.phase.textContent=runtime?.label||(job?running?"等待任务进度回执。":statusLabels[job.state]||job.state:"提交后显示真实执行进度");
  for(const [id,entry] of Object.entries(view.cards)){
    const state=job?(states[id]||"waiting"):"preview";
    entry.card.dataset.state=state;
    entry.status.textContent=moduleStates[state]||state;
  }
  const doctor=s.kind==="doctor",research=s.kind==="research",w17=!doctor&&!research;
  view.cards.dispatch.desc.textContent=doctor?"自检命令":research?"策略与版本矩阵":"选择执行方式";
  view.cards.browser.desc.textContent=doctor?"启动验证":research?"项目浏览器工作区":"隔离角色会话";
  view.cards.evidence.desc.textContent=doctor?"环境状态":research?"任务观察":"事件与截图";
  view.cards.judge.desc.textContent=doctor?"结果回执":research?"独立判定":"规则或冻结基线";
  view.cards.report.desc.textContent=doctor?"自检结果":research?"对照汇总":"可复现记录";
  view.roles.hidden=!w17;
  for(const [id,chip] of Object.entries(view.roleChips)){
    chip.classList.toggle("observed",running&&runtime?.active_role===id);
  }
  const messages=[],p=progress?.current;
  if(w17&&p?.case)messages.push(["当前场景",p.case+(p.attempt?" · 第 "+p.attempt+" 轮":"")]);
  if(w17&&runtime?.active_role)messages.push(["最近观察角色",runtime.active_role]);
  if(w17&&p?.step)messages.push(["最近检查点",p.step+(p.tick!==null&&p.tick!==undefined?" · 事件 "+p.tick:"")]);
  if(w17&&runtime?.observations>0)messages.push(["已读取观察",runtime.observations+" 条"+
    (runtime.planned_observations?" · 参考 "+runtime.planned_observations+" 个检查点":"")]);
  view.observation.replaceChildren(...messages.map(([label,value])=>
    append(node("div",undefined,"observation-field"),node("span",label),node("b",value))));
  view.observation.hidden=!messages.length;
  showMeter(view.meter,job);
  view.note.textContent=job?runtime?"高亮依据已进入的执行阶段，进度按实际回执统计。":
    "此记录暂无模块进度回执。":"从角色操作到独立验收，状态随实际执行证据更新。";
}
function drawRunRuntime(){
  const host=$("run-runtime");
  const job=jobs.find(j=>j.state==="running")||jobs.find(j=>j.state==="queued");
  drawRuntime(host,job,spec());
}
function page(name) {
  current=name;
  for(const key of ["run","history","comparison"])visible(key+"-page",key===name);
  document.querySelectorAll("[data-page]").forEach(el=>{
    el.classList.toggle("active",el.dataset.page===name);
    if(el.dataset.page===name)el.setAttribute("aria-current","page");else el.removeAttribute("aria-current");
  });
  text("breadcrumb",({run:"执行测试",history:"运行记录",comparison:"策略对照"})[name]);
  if(name==="comparison")refreshComparison();
  if(name==="history"){drawHistory();refreshDetail();}
}
function kind(){return document.querySelector('input[name="kind"]:checked').value}
function selectKind(name){
  document.querySelector('input[name="kind"][value="'+name+'"]').checked=true;
  updateForm();
}
function selectedMethods(){return [...document.querySelectorAll("#methods input:checked")].map(x=>x.value)}
function updateForm(){
  const k=kind(), strategy=$("case-method").value, modeled=strategy==="single"||strategy==="multi";
  document.querySelectorAll(".tile").forEach(e=>e.classList.toggle("selected",e.querySelector("input").checked));
  ["suite","case","research"].forEach(n=>visible(n+"-fields",n===k));
  visible("provider-fields",modeled);visible("budget-field",modeled&&$("provider").value==="openai");
  $("budget").disabled=k!=="case"||!modeled||$("provider").value!=="openai";
  text("case-note",strategy==="reference"?"执行冻结业务契约与真实浏览器回归。":
    modeled&&$("provider").value==="mock"?"模拟模型选择，操作由真实 Chromium 完成。":
    modeled?"使用产品固定 API 模型。可在快速开始中配置本次会话密钥。":"按本地规则探索当前页面。");
  let disabled=!config,estimate="";
  if(k==="suite") estimate="预计 "+Number($("suite-repeat").value)*28+" 轮";
  else if(k==="case"){
    estimate="预计 1 轮 · 可重放";
    if(modeled&&$("provider").value==="openai"&&!config?.key_available)disabled=true;
  }else{
    const methods=selectedMethods(),online=methods.some(m=>m!=="script");
    visible("consent-row",online);
    text("research-note",!config?.research_available?"当前工作区未准备项目快照及静态镜像。可在策略对照页查看已保存实验。":
        online&&!config.key_available?"需要先在快速开始中配置 OpenAI 密钥。":
          $("research-mode").value==="probes"?"每轮最多八个独立浏览器探针、八次模型决策。":"每轮使用独立浏览器工作区，最多 24 个动作和 8 次模型决策。");
    const n=($("project").value==="all"?2:1)*($("variant").value==="both"?2:1)*Number($("research-repeat").value)*methods.length;
    estimate="预计 "+n+" 轮"+(online?" · 在线调用":" · 无模型");
    disabled ||= !config?.research_available||!methods.length||(online&&(!config.key_available||!$("online-consent").checked));
  }
  text("run-estimate",estimate);$("submit").disabled=disabled||submitting;
  updateSetup();drawRunRuntime();
}
function spec(){
  const k=kind();
  if(k==="suite")return {kind:k,repeat:Number($("suite-repeat").value)};
  if(k==="case"){
    const strategy=$("case-method").value;
    return {kind:k,case:$("case-name").value,mode:strategy==="reference"?"reference":"explore",
      controller:strategy==="reference"?"script":strategy,provider:["single","multi"].includes(strategy)?$("provider").value:"mock",
      max_micros:Math.round(Number($("budget").value)*1e6)};
  }
  return {kind:k,project:$("project").value,variant:$("variant").value,research_mode:$("research-mode").value,repeat:Number($("research-repeat").value),
    methods:selectedMethods(),online_consent:$("online-consent").checked};
}
async function submit(data){
  if(submitting)return;
  submitting=true;updateForm();visible("run-error",false);
  try{
    const job=await api("/api/jobs",data);
    chosen=job.id;$("state-filter").value="all";notice("测试已加入队列。");await refresh();page("history");
  }catch(e){text("run-error",e.message);visible("run-error",true);notice(e.message);}
  finally{submitting=false;updateForm();}
}
function drawLatest(){
  const el=$("latest");
  if(!jobs.length)return;
  el.className="";el.replaceChildren();
  for(const job of jobs.slice(0,4)){
    const row=node("div",undefined,"latest-job");
    append(row,append(node("div",undefined,"latest-meta"),node("b",title(job),"job-title"),
        node("div",date(job.created),"job-time")),stateBadge(job),
      button("查看详情 →",()=>{chosen=job.id;$("state-filter").value="all";page("history")},"text-button"));
    if(active(job)&&job.progress){
      const meter=makeMeter(row,"latest-progress");showMeter(meter,job);
    }
    el.append(row);
  }
}
function drawHistory(){
  const host=$("history-list");
  const filter=$("state-filter").value;
  const rows=jobs.filter(j=>filter==="all"||j.state===filter||(filter==="running"&&j.state==="queued"));
  if(!chosen||!rows.some(j=>j.id===chosen))chosen=rows[0]?.id||null;
  const signature=JSON.stringify([filter,chosen,rows.map(j=>[j.id,j.state])]);
  if(host.dataset.signature===signature)return;
  host.dataset.signature=signature;host.replaceChildren();
  if(!rows.length){host.append(append(node("div",undefined,"empty"),node("b","暂无匹配记录")));return;}
  for(const job of rows){
    const row=button("",()=>{chosen=job.id;drawHistory();refreshDetail() },"job-row"+(job.id===chosen?" selected":""));
    row.setAttribute("aria-pressed",String(job.id===chosen));
    append(row,append(node("div",undefined,"job-line"),node("span",title(job),"job-title"),stateBadge(job)),
      node("span",date(job.created),"job-time"));
    host.append(row);
  }
}
function link(job,name,label){
  const a=node("a",label||name);
  a.href="/evidence/"+job.id+"/"+name.split("/").map(encodeURIComponent).join("/");
  a.target="_blank";a.rel="noopener";return a;
}
function section(title){return append(node("section",undefined,"details-section"),node("h3",title))}
function drawDetail(job){
  const header=$("detail-header"),host=$("detail-body");
  visible("detail-empty",false);visible("detail-header",true);visible("detail-body",true);
  header.replaceChildren();host.replaceChildren();
  append(header,append(node("div",undefined,"detail-title"),node("h2",title(job)),stateBadge(job)),
    node("div",date(job.created)+" · "+job.id.slice(0,8)+" · "+(job.exit_code===null?"等待退出回执":"退出码 "+job.exit_code),"details-meta"));
  const actions=node("div",undefined,"detail-actions");
  if(job.state==="running"||job.state==="queued")actions.append(button("取消测试",async()=>{try{await api("/api/jobs/"+job.id+"/cancel",{});await refresh()}catch(e){notice(e.message)}},"button danger compact"));
  if(job.files?.includes("report.html")){const a=link(job,"report.html","打开测试报告 ↗");a.className="button primary compact";actions.append(a)}
  if(["completed","defect","unknown"].includes(job.state)&&job.spec.kind==="case")actions.append(button("独立重放",()=>submit({kind:"replay",source:job.id,case:job.spec.case,attempt:1})));
  if(["completed","defect","unknown"].includes(job.state)&&job.spec.kind==="suite"){
    const select=node("select");
    for(const c of config.cases){const o=node("option",c);o.value=c;select.append(o)}
    const attempt=node("select");
    for(let i=1;i<=job.spec.repeat;i++){const o=node("option","第 "+i+" 轮");o.value=String(i);attempt.append(o)}
    append(actions,select,attempt,button("重放选中案例",()=>submit({kind:"replay",source:job.id,case:select.value,attempt:Number(attempt.value)})));
  }
  if(actions.childNodes.length)header.append(actions);
  if(job.message)host.append(node("p",job.message,"note"));
  const s=job.summary||{}, stats=node("div",undefined,"stats-inline");
  for(const [key,val] of Object.entries(s.counts||{}))stats.append(append(node("span",key),node("strong",val)));
  for(const [key,label] of [["verdict","判定"],["observations","观察"],["n_differences","基线差异"],["execution_errors","执行错误"],["model_calls","模型调用"]])
    if(s[key]!==undefined)stats.append(append(node("span",label),node("strong",s[key])));
  if(stats.childNodes.length){const block=section("验收结果");block.append(stats);if(s.reason)block.append(node("p",s.reason,"note"));host.append(block)}
  if(job.comparison?.groups.length){
    const block=section("策略对照");
    block.append(button("查看策略对照",()=>page("comparison")));host.append(block);
  }
  if(job.files?.length){const block=section("证据文件"),links=node("div",undefined,"evidence-links");for(const name of job.files)links.append(link(job,name));block.append(links);host.append(block)}
  if(job.events?.length){const block=section("观察时间线");for(const e of job.events){
    const row=node("div",undefined,"event"),body=node("div");append(body,node("b",(e.role||"")+" · "+(e.step||"观察")),
      node("small"," "+Object.entries(e.fields||{}).map(([k,v])=>k+"="+v).join(" · ")));
    row.append(body);if(e.screenshot)row.append(link(job,e.screenshot,"截图 ↗"));block.append(row)}host.append(block)}
  if(job.log){const block=section("执行日志");block.append(node("pre",job.log,"run-log"));host.append(block)}
}
async function refreshDetail(){
  if(!chosen||current!=="history"){
    visible("detail-runtime",false);visible("detail-header",false);visible("detail-body",false);visible("detail-empty",true);
    $("detail").dataset.record="";return;
  }
  const id=chosen;
  try{const job=await api("/api/jobs/"+id);if(chosen===id&&current==="history"){
    visible("detail-runtime",true);drawRuntime($("detail-runtime"),job);
    // Keep interactive replay selectors stable when a terminal record is being inspected.
    if($("detail").dataset.record!==id||$("detail").dataset.state!==job.state||["running","queued"].includes(job.state)){
      $("detail").dataset.record=id;$("detail").dataset.state=job.state;drawDetail(job)
    }
  }}catch(e){notice(e.message)}
}
function ratio(p,n){return n?Math.round(p/n*100):0}
function drawComparison(){
  const batch=comparisonRecords[$("comparison-batch").value],body=$("comparison-rows");
  body.replaceChildren();
  if(!batch){visible("comparison-empty",true);visible("comparison-table",false);text("comparison-progress","无记录");return;}
  text("comparison-progress",batch.rows+" / "+(batch.planned||batch.rows)+" 轮"+(batch.ready?" · 已结束":" · 进行中"));
  const rows=batch.groups.filter(g=>g.project===$("comparison-project").value&&g.version===$("comparison-variant").value);
  const probes=batch.kind==="probes",original=$("comparison-variant").value==="original";
  text("measure-one",probes?(original?"原版观测缺陷":"预置故障命中"):"严格通过");
  text("measure-two",probes?"已选探针":"任务检查点");
  text("comparison-note",probes?"探针命中以实际浏览器证据和冻结判定规则计算。原版中的失败可能是已存在的缺陷。故障版命中表示已运行对应探针并观察到预置异常。":
    "严格通过要求完整业务任务。故障版任务失败可能反映预置缺陷，也可能由操作策略未完成引起。请结合原始证据判断。");
  visible("comparison-empty",!rows.length);visible("comparison-table",!!rows.length);
  for(const r of rows){
    const tr=node("tr");tr.append(node("td",labels[r.method]||r.method));
    if(probes){
      append(tr,node("td",original?r.original_findings:r.seed_hits+"/"+r.seed_n),node("td",r.selected),
        node("td",r.median_seconds===null?"—":r.median_seconds+" s"),node("td",r.errors+r.browser_errors));
      body.append(tr);continue;
    }
    const rate=node("div",undefined,"rate-cell"),track=node("span",undefined,"rate-bar"),fill=node("i");
    fill.style.width=ratio(r.strict,r.n)+"%";track.append(fill);
    append(rate,node("strong",r.strict+"/"+r.n),track);tr.append(append(node("td"),rate),node("td",r.milestones_passed+"/"+r.milestones_total),
      node("td",r.median_seconds===null?"—":r.median_seconds+" s"),node("td",r.errors));body.append(tr);
  }
}
async function refreshComparison(){
  try{
    comparisons=await api("/api/comparisons");
    const researchJobs=jobs.filter(j=>j.spec.kind==="research");
    for(const job of researchJobs){
      const detail=await api("/api/jobs/"+job.id);
      if(detail.comparison)comparisons.push({name:title(job)+" · "+date(job.created),...detail.comparison});
    }
    const select=$("comparison-batch"),previous=select.value;
    comparisonRecords=Object.fromEntries(comparisons.map((v,i)=>[(v.name+"-"+i),v]));
    select.replaceChildren();
    const batchNames={"generations-sol-final":"完整业务流程 · GPT-6.2 Sol",
      "generation-probes-sol-final":"独立缺陷探针 · GPT-6.2 Sol",
      "generation-probes-sol-retry":"缺陷探针失败补跑 · GPT-6.2 Sol"};
    for(const key of Object.keys(comparisonRecords)){
      const name=comparisonRecords[key].name,o=node("option",batchNames[name]||name);
      o.value=key;select.append(o);
    }
    if(comparisonRecords[previous])select.value=previous;
    drawComparison();
  }catch(e){notice(e.message)}
}
async function refresh(){
  if(polling)return;polling=true;
  try{
    [jobs,config]=await Promise.all([api("/api/jobs"),api("/api/config")]);
    const running=jobs.filter(j=>["queued","running"].includes(j.state)).length;
    text("connection","工作台已连接");text("nav-count",jobs.length);text("stat-running",running);text("stat-total",jobs.length);
    updateForm();drawLatest();
    if(current==="history"){drawHistory();await refreshDetail();}
    if(current==="comparison")await refreshComparison();
  }catch(e){text("connection","连接中断");}
  finally{polling=false}
}
async function init(){
  try{
    config=await api("/api/config");
    for(const value of config.cases){const o=node("option",value);o.value=value;$("case-name").append(o)}
    for(const method of config.methods){
      const wrap=node("label",undefined,"method-option"),input=node("input");input.type="checkbox";input.value=method;input.checked=true;
      append(wrap,input,node("span",labels[method]||method));$("methods").append(wrap);
    }
    updateForm();await refresh();
    setInterval(refresh,2200);
  }catch(e){notice(e.message);text("connection","连接失败");}
}
document.querySelectorAll("[data-page]").forEach(el=>el.addEventListener("click",()=>page(el.dataset.page)));
document.querySelectorAll("[data-goto]").forEach(el=>el.addEventListener("click",()=>page(el.dataset.goto)));
$("new-research").addEventListener("click",()=>{page("run");selectKind("research")});
$("doctor").addEventListener("click",()=>submit({kind:"doctor"}));
$("setup-doctor").addEventListener("click",()=>submit({kind:"doctor"}));
$("setup-example").addEventListener("click",()=>submit({kind:"case",case:"base",mode:"reference",controller:"script",provider:"mock"}));
$("setup-research").addEventListener("click",()=>{page("run");selectKind("research");$("run-form").scrollIntoView({block:"start"})});
$("key-form").addEventListener("submit",e=>{
  e.preventDefault();
  const key=$("setup-key").value.trim();
  if(key)configureKey(key);
});
$("key-clear").addEventListener("click",()=>configureKey(""));
$("run-form").addEventListener("change",updateForm);
$("run-form").addEventListener("submit",e=>{e.preventDefault();submit(spec())});
$("state-filter").addEventListener("change",()=>{drawHistory();refreshDetail()});
for(const id of ["comparison-batch","comparison-project","comparison-variant"])$(id).addEventListener("change",drawComparison);
init();
