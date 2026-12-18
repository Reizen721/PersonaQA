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
let polling = false, submitting = false, toastTimer;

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
    modeled?"使用产品固定 API 模型；密钥从本机环境变量读取。":"按本地规则探索当前页面。");
  let disabled=!config,estimate="";
  if(k==="suite") estimate="预计 "+Number($("suite-repeat").value)*28+" 轮";
  else if(k==="case"){
    estimate="预计 1 轮 · 可重放";
    if(modeled&&$("provider").value==="openai"&&!config?.key_available)disabled=true;
  }else{
    const methods=selectedMethods(),online=methods.some(m=>m!=="script");
    visible("consent-row",online);
    text("research-note",!config?.research_available?"当前工作区未准备项目快照及静态镜像。可在策略对照页查看已保存实验。":
        online&&!config.key_available?"需要在启动工作台前设置 OPENAI_API_KEY。":
          $("research-mode").value==="probes"?"每轮最多八个独立浏览器探针、八次模型决策。":"每轮使用独立浏览器工作区，最多 24 个动作和 8 次模型决策。");
    const n=($("project").value==="all"?2:1)*($("variant").value==="both"?2:1)*Number($("research-repeat").value)*methods.length;
    estimate="预计 "+n+" 轮"+(online?" · 在线调用":" · 无模型");
    disabled ||= !config?.research_available||!methods.length||(online&&(!config.key_available||!$("online-consent").checked));
  }
  text("run-estimate",estimate);$("submit").disabled=disabled||submitting;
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
    chosen=job.id;notice("测试已加入队列。");await refresh();page("history");
  }catch(e){text("run-error",e.message);visible("run-error",true);notice(e.message);}
  finally{submitting=false;updateForm();}
}
function drawLatest(){
  const el=$("latest");
  if(!jobs.length)return;
  el.className="";el.replaceChildren();
  for(const job of jobs.slice(0,4)){
    const row=node("div",undefined,"latest-job");
    append(row,append(node("div",undefined,"job-line"),node("b",title(job),"job-title"),stateBadge(job)),
      node("div",date(job.created),"job-time"),
      button("查看详情",()=>{chosen=job.id;page("history")},"button secondary compact"));
    el.append(row);
  }
}
function drawHistory(){
  const host=$("history-list");
  host.replaceChildren();
  const filter=$("state-filter").value;
  const rows=jobs.filter(j=>filter==="all"||j.state===filter||(filter==="running"&&j.state==="queued"));
  if(!rows.length){host.append(append(node("div",undefined,"empty"),node("b","暂无匹配记录")));return;}
  if(!chosen||!jobs.some(j=>j.id===chosen))chosen=rows[0].id;
  for(const job of rows){
    const row=button("",()=>{chosen=job.id;drawHistory();refreshDetail() },"job-row"+(job.id===chosen?" selected":""));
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
  const host=$("detail");host.className="";host.replaceChildren();
  append(host,append(node("div",undefined,"detail-title"),node("h2",title(job)),stateBadge(job)),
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
  if(actions.childNodes.length)host.append(actions);
  if(job.message)host.append(node("p",job.message,"note"));
  const s=job.summary||{}, stats=node("div",undefined,"stats-inline");
  for(const [key,val] of Object.entries(s.counts||{}))stats.append(append(node("span",key),node("strong",val)));
  for(const [key,label] of [["verdict","判定"],["observations","观察"],["n_differences","基线差异"],["execution_errors","执行错误"],["model_calls","模型调用"]])
    if(s[key]!==undefined)stats.append(append(node("span",label),node("strong",s[key])));
  if(stats.childNodes.length){const block=section("验收结果");block.append(stats);if(s.reason)block.append(node("p",s.reason,"note"));host.append(block)}
  if(job.progress||job.comparison){
    const progress=job.progress||{done:job.comparison.rows,total:job.comparison.planned};
    const block=section("运行进度");
    append(block,node("div",progress.done+" / "+progress.total+" 轮","muted"));
    const bar=node("div",undefined,"progress"),fill=node("span");
    fill.style.width=(progress.total?Math.min(100,progress.done/progress.total*100):0)+"%";bar.append(fill);block.append(bar);host.append(block);
    if(job.comparison?.groups.length)block.append(button("查看策略对照",()=>page("comparison")));
  }
  if(job.files?.length){const block=section("证据文件"),links=node("div",undefined,"evidence-links");for(const name of job.files)links.append(link(job,name));block.append(links);host.append(block)}
  if(job.events?.length){const block=section("观察时间线");for(const e of job.events){
    const row=node("div",undefined,"event"),body=node("div");append(body,node("b",(e.role||"")+" · "+(e.step||"观察")),
      node("small"," "+Object.entries(e.fields||{}).map(([k,v])=>k+"="+v).join(" · ")));
    row.append(body);if(e.screenshot)row.append(link(job,e.screenshot,"截图 ↗"));block.append(row)}host.append(block)}
  if(job.log){const block=section("执行日志");block.append(node("pre",job.log,"run-log"));host.append(block)}
}
async function refreshDetail(){
  if(!chosen||current!=="history")return;
  const id=chosen;
  try{const job=await api("/api/jobs/"+id);if(chosen===id&&current==="history"){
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
    for(const key of Object.keys(comparisonRecords)){const o=node("option",comparisonRecords[key].name);o.value=key;select.append(o)}
    if(comparisonRecords[previous])select.value=previous;
    drawComparison();
  }catch(e){notice(e.message)}
}
async function refresh(){
  if(polling)return;polling=true;
  try{
    jobs=await api("/api/jobs");
    const running=jobs.filter(j=>["queued","running"].includes(j.state)).length;
    text("connection","工作台已连接");text("nav-count",jobs.length);text("stat-running",running);text("stat-total",jobs.length);
    drawLatest();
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
    text("stat-research",config.research_available?"已就绪":"待准备");updateForm();await refresh();
    setInterval(refresh,2200);
  }catch(e){notice(e.message);text("connection","连接失败");}
}
document.querySelectorAll("[data-page]").forEach(el=>el.addEventListener("click",()=>page(el.dataset.page)));
document.querySelectorAll("[data-goto]").forEach(el=>el.addEventListener("click",()=>page(el.dataset.goto)));
$("new-research").addEventListener("click",()=>{page("run");selectKind("research")});
$("doctor").addEventListener("click",()=>submit({kind:"doctor"}));
$("run-form").addEventListener("change",updateForm);
$("run-form").addEventListener("submit",e=>{e.preventDefault();submit(spec())});
$("state-filter").addEventListener("change",drawHistory);
for(const id of ["comparison-batch","comparison-project","comparison-variant"])$(id).addEventListener("change",drawComparison);
init();
