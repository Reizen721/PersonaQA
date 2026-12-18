"use strict";
const $ = id => document.getElementById(id);
const token = document.querySelector('meta[name="workbench-token"]').content;
const labels = {script:"固定参考脚本",weak_prompt:"弱 Prompt",strong_prompt:"强 Prompt",single_agent:"单智能体",
  multi_agent:"原多智能体",multi_optimized:"V1 独立规划",multi_negotiated_v2:"V2 实时交接",
  multi_negotiated_v3:"V3 增强观察",multi_planner_v4:"V4 自主规划"};
const statusLabels = {queued:"等待中",running:"运行中",completed:"已完成",defect:"发现异常",
  unknown:"证据不足",error:"执行异常",cancelled:"已取消",interrupted:"上次中断",drift:"重放有差异"};
const projects = {ZenAnalysis:"ZenAnalysis",PersonalSite:"个人博客"};
const kinds = {suite:"W17 固定回归",case:"W17 单场景",research:"跨代策略实验",replay:"证据重放",doctor:"环境自检",project:"项目测试"};
const providers={
  openai:{label:"OpenAI",base:"https://api.openai.com/v1",models:["gpt-5.4-mini-2026-03-17","gpt-6.2-sol"]},
  "openai-compatible":{label:"OpenAI 兼容接口",base:"http://127.0.0.1:11434/v1",models:[]},
  anthropic:{label:"Anthropic",base:"https://api.anthropic.com/v1",models:[]},
  gemini:{label:"Google Gemini",base:"https://generativelanguage.googleapis.com/v1beta",models:[]}
};
const workflowActions={
  navigate:"打开页面",click:"点击控件",fill:"输入文本",select:"选择下拉项",reload:"刷新页面",
  expect_text:"预期可见文本",expect_visible:"预期控件可见",expect_absent:"预期控件不存在",choose:"选择候选操作"
};
const targetActions=["navigate","click","fill","select","expect_visible","expect_absent"];
const valueActions=["fill","select","expect_text"];
function defaultRole(id,name){return {id,name:t(name),defaultName:name}}
function newStep(role,action="navigate"){
  return {role,action,target:action==="navigate"?"/":"",value:"",note:"",intent:"",
    sensitive:false,sensitiveTouched:false,expanded:true,allowed:[{action:"click",target:"",label:""},{action:"navigate",target:"/",label:""}]};
}
let workflowRoles=[defaultRole("A","发起人"),defaultRole("B","审核人")];
let workflowSteps=[newStep("A"),newStep("B")];
let config = null, jobs = [], chosen = null, current = "run", comparisons = [], comparisonRecords = {};
let polling = false, submitting = false, keyUpdating = false, modelDiscovering=false, pickingDirectory=false, toastTimer;
let agentKind=null, lastConnection="", checkNumber=0;
let preferenceSave=Promise.resolve(),preferencesTouched=false;

function node(tag,text,cls) {
  const el = document.createElement(tag);
  if(text!==undefined) el.textContent=t(text);
  if(cls) el.className=cls;
  return el;
}
function append(parent,...children){parent.append(...children);return parent}
function text(id,value,...args){
  const el=$(id);el.textContent=t(value,...args);
  if(typeof value==="string"&&translations[value]){
    el.dataset.i18nSource=value;el.dataset.i18nArgs=JSON.stringify(args);
  }else{
    delete el.dataset.i18nSource;delete el.dataset.i18nArgs;
  }
}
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
function persistPreferences(){
  preferencesTouched=true;
  saveVisualPreference("language",locale);saveVisualPreference("theme",theme);
  const preference={language:locale,theme};
  if(config)preferenceSave=preferenceSave.catch(()=>{}).then(()=>api("/api/config/preferences",preference)).catch(()=>{});
}
function button(label,fn,cls="button secondary compact"){
  const b=node("button",label,cls);b.type="button";b.addEventListener("click",fn);return b;
}
function stateBadge(job){return node("span",statusLabels[job.state]||job.state,"badge "+job.state)}
function title(job){
  const s=job.spec;
  const extra=s.kind==="case"?" · "+s.case:s.kind==="research"?" · "+t(projects[s.project]||"两个项目"):s.kind==="replay"?" · "+s.case:
    s.kind==="project"&&s.source==="demo"?" · "+t("内置审批演示"):
    s.kind==="project"&&s.target?" · "+s.target.replace(/[\\/]+$/,"").split(/[\\/]/).pop():"";
  return t(s.kind==="project"?(s.test_mode==="workflow"?"多人业务流程":"页面扫描"):kinds[s.kind]||s.kind)+extra;
}
function date(value){
  if(!value)return "—";
  const d=new Date(value);
  return d.toLocaleString(locale,{month:"2-digit",day:"2-digit",hour:"2-digit",minute:"2-digit",second:"2-digit",hour12:false});
}
function active(job){return job&&["running","queued"].includes(job.state)}
function liveModel(s){
  return s.kind==="case"&&s.mode==="explore"&&["openai","configured"].includes(s.provider)||
    s.kind==="research"&&s.methods?.some(m=>m!=="script")||
    s.kind==="project"&&["ai","single","multi"].includes(s.strategy);
}
function modelConnection(){return config?.model_connection||{}}
function modelLabel(connection=modelConnection()){
  if(!connection.configured)return t("尚未配置模型，请先连接真实 API。");
  return t(providers[connection.provider]?.label||connection.provider)+" · "+connection.model;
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
  const w17Example=jobs.find(j=>j.spec.kind==="case"&&j.spec.case==="base"&&j.spec.mode==="reference");
  const workflowExample=jobs.find(j=>j.spec.kind==="project"&&j.spec.source==="demo"&&j.spec.test_mode==="workflow"&&!j.spec.demo_fault);
  const example=[w17Example,workflowExample].filter(Boolean).sort((a,b)=>String(b.created).localeCompare(String(a.created)))[0];
  setupStatus("setup-example-status",example?statusLabels[example.state]||example.state:"待运行",
    active(example)?"active":example?.state==="completed"?"ready":example?"warn":"");
  $("setup-example").disabled=submitting||active(w17Example)||!config.cases.includes("base");
  $("setup-workflow-demo").disabled=submitting||active(workflowExample)||!config.workflow_demo;
  const connection=modelConnection();
  setupStatus("setup-key-status",connection.configured?"已配置":"待配置",connection.configured?"ready":"");
  text("setup-model-detail",connection.configured?modelLabel(connection):"选择服务商并配置真实模型。");
  const liveLocked=jobs.some(j=>active(j)&&liveModel(j.spec)),keyLocked=keyUpdating||modelDiscovering||liveLocked;
  for(const id of ["setup-key","model-provider","model-name","model-base-url","key-save","key-clear","discover-models","model-catalog"])$(id).disabled=keyLocked;
  updateModelKeyRequirement();
  text("discover-models",modelDiscovering?"获取中…":"获取模型列表");
  visible("key-clear",connection.configured);
  if(liveLocked)text("setup-key-message","在线任务进行中，模型配置暂时锁定。");
  if(!keyLocked&&$("setup-key-message").dataset.i18nSource==="在线任务进行中，模型配置暂时锁定。")text("setup-key-message","");
  setupStatus("setup-research-status",config.research_available?"已就绪":"待准备",config.research_available?"ready":"");
  text("setup-research-detail",config.research_available?
    "项目快照与静态镜像已准备。":
    "按 README 准备项目快照及静态镜像。");
  text("setup-research",config.research_available?"开始策略实验":"查看实验设置");
  text("setup-summary",ready?"本地环境已就绪":checking?"正在检查环境":"建议先进行环境自检");
  text("stat-research",config.research_available?"已就绪":"待准备");
  text("app-version",config.version?"v"+config.version:"本地预览");
  text("about-version",config.version?"v"+config.version:"本地预览");
}
function updateModelKeyRequirement(){
  const provider=$("model-provider").value, connection=modelConnection();
  const base=($("model-base-url").value.trim()||providers[provider].base).replace(/\/+$/,"");
  const reuse=connection.configured&&config?.key_available===true&&connection.provider===provider&&connection.base_url?.replace(/\/+$/,"")===base;
  $("setup-key").required=provider!=="openai-compatible"&&!reuse;
  visible("model-key-detail",!!reuse);
}
function updateModelProvider(reset=false){
  const provider=$("model-provider").value, info=providers[provider];
  if(reset){$("model-name").value="";$("model-base-url").value=info.base;$("setup-key").value="";}
  $("model-base-url").placeholder=info.base;$("model-base-url").required=provider==="openai-compatible";
  updateModelKeyRequirement();visible("model-catalog-field",false);
  $("model-suggestions").replaceChildren(...info.models.map(name=>{const o=node("option");o.value=name;return o;}));
}
function fillModelForm(){
  const m=modelConnection();
  if(m.configured&&providers[m.provider]){
    $("model-provider").value=m.provider;$("model-name").value=m.model;$("model-base-url").value=m.base_url||"";
  }else $("model-base-url").value=providers[$("model-provider").value].base;
  $("setup-key").value="";updateModelProvider();
}
function showModelConfig(show=true){
  visible("model-config",show);$("setup-config-model").setAttribute("aria-expanded",String(show));
  text("setup-config-model",show?"收起配置":"配置模型");
  if(show){$("setup-panel").open=true;$("model-provider").focus();}
}
async function discoverModels(){
  if(modelDiscovering||keyUpdating||!config)return;
  const data={provider:$("model-provider").value,model:$("model-name").value.trim(),
    base_url:$("model-base-url").value.trim(),key:$("setup-key").value.trim()};
  modelDiscovering=true;$("setup-key-message").classList.remove("is-error");text("setup-key-message","");updateSetup();
  try{
    const result=await api("/api/config/models",data),models=Array.isArray(result.models)?result.models.filter(m=>typeof m==="string"&&m.length>0):[];
    $("model-suggestions").replaceChildren(...models.map(name=>{const o=node("option");o.value=name;return o;}));
    const empty=node("option","选择一个模型…");empty.value="";
    $("model-catalog").replaceChildren(empty,...models.map(name=>{const o=node("option",name);o.value=name;return o;}));
    $("model-catalog").value=models.includes(data.model)?data.model:"";
    visible("model-catalog-field",models.length>0);
    text("setup-key-message","已获取 {0} 个模型，可选择或手动输入。",models.length);
  }catch(e){
    visible("model-catalog-field",false);
    $("setup-key-message").classList.add("is-error");text("setup-key-message","获取模型列表失败，请检查接口地址和密钥；也可以手动输入模型 ID。");
  }finally{
    modelDiscovering=false;updateSetup();($("model-catalog-field").hidden?$("model-name"):$("model-catalog")).focus();
  }
}
async function configureModel(clear=false){
  if(keyUpdating||modelDiscovering||!config)return;
  const data=clear?{clear:true}:{provider:$("model-provider").value,model:$("model-name").value.trim(),
    base_url:$("model-base-url").value.trim(),key:$("setup-key").value.trim()};
  keyUpdating=true;text("setup-key-message","");updateSetup();
  try{
    const result=await api("/api/config/model",data);
    config.key_available=result.key_available;config.model_connection=result.model_connection;
    config.research_model_available=result.research_model_available;
    $("setup-key-message").classList.remove("is-error");
    if(clear){$("model-name").value="";$("model-base-url").value="";}
    fillModelForm();
    text("setup-key-message",clear?"已清除会话模型配置。":"配置已保存，尚未发起模型请求。");
  }catch(e){
    $("setup-key-message").classList.add("is-error");
    text("setup-key-message",translations[e.message]?e.message:"保存失败，请检查服务商、模型 ID、地址和密钥。");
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
const sourceNames={job:"任务队列",trace:"浏览器观察",batch:"轮次回执",research:"实验记录",doctor:"环境自检",project:"项目扫描",workflow:"业务流程"};
const units={runs:"轮",checks:"检查项",operation:"项",pages:"页",steps:"步"};
const roleLabels={A:"A · 阿禾",B:"B · 小川",O:"O · 组织者"};
function strategyName(s){
  if(s.kind==="doctor")return t("Chromium 环境自检");
  if(s.kind==="research"){
    return t("策略对照 · {0} · {1} 种策略",t(liveModel(s)?"在线模型":"固定脚本"),s.methods.length);
  }
  if(s.kind==="project"){
    if(s.test_mode==="workflow"){
      return t("多人业务流程")+" · "+t(s.strategy==="multi"?"多智能体":s.strategy==="single"?"单智能体":"固定业务流程");
    }
    return t(s.strategy==="ai"?"模型辅助规划":"固定浏览器扫描");
  }
  if(s.kind==="replay")return t("独立证据重放");
  if(s.kind==="suite"||s.mode==="reference")return t("W17 固定参考脚本 · 无模型");
  if(liveModel(s))return t(s.controller==="multi"?"多智能体":"单智能体")+" · "+t("在线模型");
  return s.controller==="script"?t("本地探索规则"):t(s.controller==="multi"?"多智能体":"单智能体")+" · "+t("模拟决策");
}
function makeMeter(host,cls="runtime-meter"){
  const wrapper=node("div",undefined,cls),label=node("span","执行进度"),value=node("b",undefined,"meter-value");
  const bar=node("div",undefined,"progress-meter"),fill=node("span",undefined,"meter-fill");
  bar.setAttribute("role","progressbar");bar.setAttribute("aria-label",t("实际任务完成进度"));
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
  meter.label.textContent=t("执行进度");meter.bar.setAttribute("aria-label",t("实际任务完成进度"));
  meter.bar.classList.toggle("indeterminate",indeterminate);
  meter.bar.classList.toggle("is-stopped",!!job&&["error","cancelled","interrupted"].includes(job.state));
  meter.fill.style.width=indeterminate?"":pct+"%";
  meter.value.textContent=known?done+" / "+p.total+" "+t(units[p.unit]||"轮")+
    (indeterminate?" · "+t(done===p.total?"等待收尾":"执行中"):" · "+pct+"%"):
    job?t(job.state==="queued"?"等待执行":"暂无轮次回执"):"";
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
    const status=node("span"),desc=node("span",description,"module-description"),nameLabel=node("b",name,"module-name");
    append(card,glyph,nameLabel,desc,
      append(node("div",undefined,"module-state"),node("span",undefined,"activity-dot"),status));
    card.dataset.module=id;grid.append(card);cards[id]={card,status,desc,description,name,nameLabel};
  }
  const roles=node("div",undefined,"role-strip"),roleChips={};
  for(const [id,label] of Object.entries(roleLabels)){
    roleChips[id]=node("span",label,"role-chip");
    roles.append(roleChips[id]);
  }
  cards.browser.card.append(roles);
  host.append(frame);
  const meter=makeMeter(frame);const note=node("p",undefined,"runtime-footnote");host.append(note);
  host.runtimeView={heading,subtitle,source,badge,mode,phase,cards,roles,roleChips,roleSignature:null,observation,meter,note};
  return host.runtimeView;
}
function drawRuntime(host,job,selection){
  const view=ensureRuntime(host),runtime=job?.runtime,progress=job?.progress,s=job?.spec||selection;
  const running=job?.state==="running";
  const states=Object.fromEntries((runtime?.modules||[]).map(m=>[m.id,m.state]));
  host.dataset.running=String(!!running);
  view.heading.textContent=t(job?"执行架构与进度":"执行架构");
  view.subtitle.textContent=job&&host.id==="run-runtime"?title(job):"";
  view.subtitle.hidden=!view.subtitle.textContent;
  view.source.textContent=runtime?t("状态来源：{0}",t(sourceNames[runtime.source]||"任务记录")):"";
  view.badge.textContent=t(job?(statusLabels[job.state]||job.state):"流程预览");
  view.badge.dataset.state=job?.state||"preview";
  view.mode.textContent=strategyName(s);
  view.phase.textContent=t(runtime?.label||(job?running?"等待任务进度回执。":statusLabels[job.state]||job.state:"提交后显示真实执行进度"));
  for(const [id,entry] of Object.entries(view.cards)){
    const state=job?(states[id]||"waiting"):"preview";
    entry.card.dataset.state=state;
    entry.status.textContent=t(moduleStates[state]||state);entry.nameLabel.textContent=t(entry.name);
  }
  const doctor=s.kind==="doctor",research=s.kind==="research",project=s.kind==="project",
    workflow=project&&s.test_mode==="workflow",w17=!doctor&&!research&&!project;
  view.cards.dispatch.desc.textContent=t(doctor?"自检命令":research?"策略与版本矩阵":project?"项目准备":"选择执行方式");
  view.cards.browser.desc.textContent=t(doctor?"启动验证":research?"项目浏览器工作区":project&&!workflow?"页面导航":"隔离角色会话");
  view.cards.evidence.desc.textContent=t(doctor?"环境状态":research?"任务观察":workflow?"步骤与截图":project?"页面诊断":"事件与截图");
  view.cards.judge.desc.textContent=t(doctor?"结果回执":research?"独立判定":workflow?"显式业务预期":project?"固定文本与页面检查":"规则或冻结基线");
  view.cards.report.desc.textContent=t(doctor?"自检结果":research?"对照汇总":"可复现记录");
  const roleEntries=workflow?(s.workflow?.roles||[]).map(r=>[r.id,r.id+" · "+r.name]):w17?Object.entries(roleLabels).map(([id,label])=>[id,t(label)]):[];
  const roleSignature=JSON.stringify(roleEntries);
  if(view.roleSignature!==roleSignature){
    view.roleSignature=roleSignature;view.roleChips={};view.roles.replaceChildren();
    for(const [id,label] of roleEntries){
      const chip=node("span",label,"role-chip");chip.title=label;view.roleChips[id]=chip;view.roles.append(chip);
    }
  }
  view.roles.hidden=!roleEntries.length;
  for(const [id,chip] of Object.entries(view.roleChips)){
    chip.classList.toggle("observed",running&&runtime?.active_role===id);
  }
  const messages=[],p=progress?.current;
  if(w17&&p?.case)messages.push(["当前场景",p.case+(p.attempt?" · "+t("第 {0} 轮",p.attempt):"")]);
  if(w17&&runtime?.active_role)messages.push(["最近观察角色",runtime.active_role]);
  if(w17&&p?.step)messages.push(["最近检查点",p.step+(p.tick!==null&&p.tick!==undefined?" · "+t("事件 {0}",p.tick):"")]);
  if(w17&&runtime?.observations>0)messages.push(["已读取观察",t("{0} 条",runtime.observations)+
    (runtime.planned_observations?" · "+t("参考 {0} 个检查点",runtime.planned_observations):"")]);
  if(project&&!workflow&&(p?.path||p?.step))messages.push(["当前页面",p.path||p.step]);
  if(workflow&&p?.role)messages.push(["当前角色",p.role]);
  if(workflow&&p?.step!==undefined&&p?.step!==null)messages.push(["当前步骤",String(p.step)]);
  if(workflow&&p?.action)messages.push(["当前操作",t(workflowActions[p.action]||p.action)]);
  view.observation.replaceChildren(...messages.map(([label,value])=>
    append(node("div",undefined,"observation-field"),node("span",label),node("b",value))));
  view.observation.hidden=!messages.length;
  showMeter(view.meter,job);
  view.note.textContent=t(job?runtime?"高亮依据已进入的执行阶段，进度按实际回执统计。":
    "此记录暂无模块进度回执。":"从角色操作到独立验收，状态随实际执行证据更新。");
}
function drawRunRuntime(){
  const host=$("run-runtime");
  const job=jobs.find(j=>j.state==="running")||jobs.find(j=>j.state==="queued");
  drawRuntime(host,job,spec());
}
function page(name) {
  current=name;
  for(const key of ["run","history","comparison","about"])visible(key+"-page",key===name);
  document.querySelectorAll("[data-page]").forEach(el=>{
    el.classList.toggle("active",el.dataset.page===name);
    if(el.dataset.page===name)el.setAttribute("aria-current","page");else el.removeAttribute("aria-current");
  });
  text("breadcrumb",({run:"执行测试",history:"运行记录",comparison:"策略对照",about:"关于"})[name]);
  if(name==="comparison")refreshComparison();
  if(name==="history"){drawHistory();refreshDetail();}
}
function kind(){return document.querySelector('input[name="kind"]:checked').value}
function selectKind(name){
  document.querySelector('input[name="kind"][value="'+name+'"]').checked=true;
  updateForm();
}
function selectedMethods(){return [...document.querySelectorAll("#methods input:checked")].map(x=>x.value)}
function addField(parent,label,control){
  const wrap=node("label",undefined,"field");
  append(wrap,node("span",label),control);parent.append(wrap);return control;
}
function editorSelect(options,value,onChange){
  const input=node("select");
  for(const [id,label] of options){const o=node("option",label);o.value=id;input.append(o);}
  input.value=value;input.addEventListener("change",()=>onChange(input.value));return input;
}
function editorInput(value,maxLength,placeholder,onInput,type="text"){
  const input=node("input");input.type=type;input.value=value||"";input.maxLength=maxLength;
  input.placeholder=placeholder?t(placeholder):"";input.spellcheck=false;
  input.addEventListener("input",()=>onInput(input.value));return input;
}
function roleOptions(){return workflowRoles.map(r=>[r.id,r.id+" · "+r.name])}
function refreshRoleOptions(){
  for(const select of $("workflow-steps").querySelectorAll(".workflow-role-select")){
    const selected=select.value;
    select.replaceChildren(...roleOptions().map(([id,label])=>{const o=node("option",label);o.value=id;return o;}));
    select.value=selected;
  }
  refreshStepSummaries();
}
function stepSummary(step){
  const role=workflowRoles.find(r=>r.id===step.role)?.name||"";
  const detail=step.action==="expect_text"?step.value:
    step.action==="choose"?step.intent||t("候选操作：{0} 个",step.allowed.length):step.target;
  return step.role+" · "+role+" · "+t(workflowActions[step.action])+(detail?" · "+detail:"");
}
function refreshStepSummaries(){
  for(const [i,step] of workflowSteps.entries()){
    const summary=$("workflow-steps").children[i]?.querySelector(".workflow-step-label");
    if(summary)summary.textContent=stepSummary(step);
  }
}
function workflowEditorButtons(){
  $("workflow-add-role").disabled=workflowRoles.length>=6;$("workflow-add-step").disabled=workflowSteps.length>=60;
  $("workflow-export").disabled=!workflowSteps.length||workflowRoles.some(r=>!r.name.trim());
  for(const b of $("workflow-roles").querySelectorAll("[data-remove-role]")){
    b.disabled=workflowRoles.length<=1||workflowSteps.some(s=>s.role===b.dataset.removeRole);
  }
}
function renderWorkflowRoles(){
  const host=$("workflow-roles");host.replaceChildren();
  for(const role of workflowRoles){
    const row=node("div",undefined,"workflow-role");
    const id=node("span",role.id,"workflow-role-id");
    const input=editorInput(role.name,80,"角色名称",value=>{role.name=value;role.defaultName=null;refreshRoleOptions();});
    input.setAttribute("aria-label",t("角色名称")+" "+role.id);
    const remove=button("移除",()=>{workflowRoles=workflowRoles.filter(r=>r!==role);renderWorkflowRoles();refreshRoleOptions();updateForm()},"text-button");
    remove.dataset.removeRole=role.id;append(row,id,input,remove);host.append(row);
  }
  workflowEditorButtons();
}
function renderAllowed(step,host){
  const group=node("div",undefined,"workflow-choices");
  group.append(node("b","候选操作（2–8 个）","workflow-choices-title"));
  for(const [i,choice] of step.allowed.entries()){
    const item=node("div",undefined,"workflow-choice");
    const mode=editorSelect([["click",workflowActions.click],["navigate",workflowActions.navigate]],choice.action,value=>{
      choice.action=value;choice.target="";renderWorkflowSteps();updateForm();
    });
    addField(item,"操作",mode);
    addField(item,choice.action==="navigate"?"页面路径":"定位表达式",
      editorInput(choice.target,2048,choice.action==="navigate"?"/review":"button[data-testid=approve]",v=>choice.target=v));
    addField(item,"候选说明（可选）",editorInput(choice.label,160,"",v=>choice.label=v));
    const remove=button("移除",()=>{step.allowed.splice(i,1);renderWorkflowSteps();updateForm()},"text-button");
    remove.disabled=step.allowed.length<=2;item.append(remove);group.append(item);
  }
  const add=button("＋ 添加候选",()=>{step.allowed.push({action:"click",target:"",label:""});renderWorkflowSteps();updateForm()},"text-button");
  add.disabled=step.allowed.length>=8;group.append(add);
  addField(group,"选择目标（供模型参考）",editorInput(step.intent,200,"例如：批准符合要求的申请",v=>step.intent=v));
  host.append(group);
}
function renderWorkflowSteps(){
  const host=$("workflow-steps");host.replaceChildren();
  for(const [i,step] of workflowSteps.entries()){
    const panel=node("details",undefined,"workflow-step"),row=node("div",undefined,"workflow-step-body");
    panel.open=step.expanded!==false;panel.addEventListener("toggle",()=>step.expanded=panel.open);
    const summary=node("summary",undefined,"workflow-step-summary");
    append(summary,node("b",t("第 {0} 步",i+1)),node("span",stepSummary(step),"workflow-step-label"));
    const controls=node("div",undefined,"workflow-step-actions");
    const move=(offset)=>{
      const other=i+offset;[workflowSteps[i],workflowSteps[other]]=[workflowSteps[other],workflowSteps[i]];
      renderWorkflowSteps();updateForm();
    };
    const up=button("上移",()=>move(-1),"text-button"),down=button("下移",()=>move(1),"text-button");
    up.disabled=i===0;down.disabled=i===workflowSteps.length-1;
    const duplicate=button("复制步骤",()=>{
      if(workflowSteps.length>=60)return;
      const copy={...step,expanded:true,allowed:step.allowed.map(c=>({...c}))};
      if(copy.sensitive){copy.value="";copy.needsSensitive=true;}
      step.expanded=false;workflowSteps.splice(i+1,0,copy);
      renderWorkflowSteps();updateForm();host.children[i+1]?.querySelector(".workflow-role-select").focus();
    },"text-button");
    duplicate.disabled=workflowSteps.length>=60;
    const remove=button("移除",()=>{workflowSteps.splice(i,1);renderWorkflowSteps();updateForm()},"text-button");
    append(controls,up,down,duplicate,remove);row.append(controls);
    const selectors=node("div",undefined,"two-fields"),role=editorSelect(roleOptions(),step.role,v=>{step.role=v;refreshRoleOptions()});
    role.className="workflow-role-select";addField(selectors,"角色",role);
    const action=editorSelect(Object.entries(workflowActions),step.action,v=>{
      step.action=v;step.target=v==="navigate"?"/":"";step.value="";step.sensitive=false;step.sensitiveTouched=false;
      if(v==="choose"&&step.allowed.length<2)step.allowed=newStep(step.role).allowed;
      renderWorkflowSteps();updateForm();
      host.children[i]?.querySelector(".workflow-action-select").focus();
    });
    action.className="workflow-action-select";addField(selectors,"操作或验收",action);row.append(selectors);
    const needsTarget=targetActions.includes(step.action)||step.action==="expect_text";
    const needsValue=valueActions.includes(step.action);
    let valueControl=null,sensitiveControl=null;
    if(needsTarget){
      const label=step.action==="navigate"?"页面路径":step.action==="expect_text"?"检查范围（可选定位）":"定位表达式";
      const target=editorInput(step.target,2048,step.action==="navigate"?"/": "button[data-testid=submit]",v=>{
        step.target=v;
        if(step.action==="fill"&&!step.sensitiveTouched){
          step.sensitive=/pass(word)?|secret|密码|密碼|pin/i.test(v);
          if(sensitiveControl)sensitiveControl.checked=step.sensitive;
          if(valueControl)valueControl.type=step.sensitive?"password":"text";
        }
      });
      target.className="workflow-target";addField(row,label,target);
    }
    if(needsValue){
      const label=step.action==="fill"?"输入内容":step.action==="select"?"选项值":"预期文本";
      valueControl=editorInput(step.value,512,"",v=>{step.value=v;if(v)step.needsSensitive=false;},step.sensitive?"password":"text");
      valueControl.className="workflow-value";if(step.sensitive)valueControl.autocomplete="new-password";
      addField(row,label,valueControl);
    }
    if(step.action==="fill"){
      const wrap=node("label",undefined,"consent workflow-sensitive"),checkbox=node("input");
      checkbox.type="checkbox";checkbox.checked=step.sensitive;sensitiveControl=checkbox;
      checkbox.addEventListener("change",()=>{
        step.sensitive=checkbox.checked;step.sensitiveTouched=true;valueControl.type=step.sensitive?"password":"text";
        if(!step.sensitive)step.needsSensitive=false;
        if(step.sensitive)valueControl.autocomplete="new-password";else valueControl.removeAttribute("autocomplete");
      });
      append(wrap,checkbox,node("span","敏感输入 · 仅本次任务"));row.append(wrap);
      if(step.needsSensitive)row.append(node("p","请重新填写已省略的敏感输入。","note"));
    }
    if(step.action==="choose")renderAllowed(step,row);
    addField(row,"步骤说明（可选）",editorInput(step.note,200,"",v=>step.note=v));
    append(panel,summary,row);host.append(panel);
  }
  workflowEditorButtons();
}
function renderWorkflowEditor(){renderWorkflowRoles();renderWorkflowSteps()}
function addWorkflowRole(){
  if(workflowRoles.length>=6)return;
  const id="ABCDEF".split("").find(value=>!workflowRoles.some(r=>r.id===value));
  workflowRoles.push({id,name:id});renderWorkflowRoles();refreshRoleOptions();updateForm();
  $("workflow-roles").lastElementChild.querySelector("input").focus();
}
function addWorkflowStep(){
  if(workflowSteps.length>=60||!workflowRoles.length)return;
  const previous=workflowSteps.at(-1);
  if(previous)previous.expanded=false;
  workflowSteps.push(newStep(previous?.role||workflowRoles[0].id));renderWorkflowSteps();updateForm();
  $("workflow-steps").lastElementChild.querySelector(".workflow-role-select").focus();
}
function resetWorkflow(){
  workflowRoles=[defaultRole("A","发起人"),defaultRole("B","审核人")];
  workflowSteps=[newStep("A"),newStep("B")];
  if($("project-source").value==="demo")$("project-source").value="local";
  $("workflow-strategy").value="script";
  $("workflow-import-status").classList.remove("is-error");text("workflow-import-status","");
  renderWorkflowEditor();updateForm();$("workflow-roles").querySelector("input").focus();
}
function sampleWorkflow(){
  if(config?.workflow_demo?.roles&&config.workflow_demo.steps){
    workflowRoles=config.workflow_demo.roles.map(r=>({...r}));
    workflowSteps=config.workflow_demo.steps.map((s,i)=>({...newStep(s.role,s.action),...s,expanded:i===0,
      allowed:s.allowed?.map(c=>({label:"",...c}))||newStep(s.role).allowed}));
    $("project-test-mode").value="workflow";$("project-source").value="demo";$("workflow-strategy").value="script";$("demo-fault").value="healthy";
    renderWorkflowEditor();updateForm();return;
  }
  workflowRoles=[defaultRole("A","发起人"),defaultRole("B","审核人")];
  // Generic demonstration selectors are editable and not tied to a real target.
  workflowSteps=[
    {...newStep("A"),target:"/"},
    {...newStep("A","fill"),target:'input[name="title"]',value:"PersonaQA demo"},
    {...newStep("A","click"),target:'button[type="submit"]'},
    {...newStep("B"),target:"/review"},
    {...newStep("B","expect_text"),value:"PersonaQA demo"},
    {...newStep("B","click"),target:"text=Approve"},
    {...newStep("B","expect_text"),value:"Approved"},
    {...newStep("A","reload")},
    {...newStep("A","expect_text"),value:"Approved"}
  ];
  workflowSteps.forEach((step,i)=>step.expanded=i===0);
  renderWorkflowEditor();updateForm();
}
function workflowDefinition(){
  return {roles:workflowRoles.map(({id,name})=>({id,name:name.trim()})),steps:workflowSteps.map(s=>{
    const step={role:s.role,action:s.action};
    if(targetActions.includes(s.action)||s.action==="expect_text"&&s.target.trim())step.target=s.target.trim();
    if(valueActions.includes(s.action))step.value=s.value;
    if(s.note.trim())step.note=s.note.trim();
    if(s.action==="fill"&&s.sensitive)step.sensitive=true;
    if(s.action==="choose"){
      step.allowed=s.allowed.map(c=>({action:c.action,target:c.target.trim(),...(c.label.trim()?{label:c.label.trim()}:{})}));
      if(s.intent.trim())step.intent=s.intent.trim();
    }
    return step;
  })};
}
function exportWorkflow(){
  const data=spec(),workflow=data.workflow;
  if(!workflow)return;
  for(const step of workflow.steps)if(step.sensitive)step.value="";
  const contract={source:data.source,target:data.target,serve_mode:data.serve_mode,
    static_path:data.static_path,app_url:data.app_url,asset_hosts:data.asset_hosts,
    strategy:data.strategy,workflow,...(data.source==="demo"?{demo_fault:data.demo_fault}:{})};
  const url=URL.createObjectURL(new Blob([JSON.stringify({contract},null,2)+"\n"],{type:"application/json"}));
  const link=node("a");link.href=url;link.download="personaqa-workflow.json";
  document.body.append(link);link.click();link.remove();setTimeout(()=>URL.revokeObjectURL(url),1000);
  text("workflow-import-status","已保存流程 JSON。敏感输入已省略，请在下次运行前重新填写。");
  $("workflow-import-status").classList.remove("is-error");
}
async function importWorkflow(file){
  if(!file)return;
  const message=$("workflow-import-status");
  try{
    if(file.size>2_000_000)throw Error("invalid workflow");
    const data=JSON.parse(await file.text()),contract=data.contract||data,definition=contract.workflow||contract;
    const roles=definition.roles,steps=definition.steps;
    if(!Array.isArray(roles)||roles.length<1||roles.length>6||!Array.isArray(steps)||steps.length<1||steps.length>60)throw Error("invalid workflow");
    if(roles.some(r=>!r||typeof r.id!=="string"||! /^[A-Z][A-Z0-9_-]{0,15}$/.test(r.id)||typeof r.name!=="string"||!r.name.trim()||r.name.length>80)||
      new Set(roles.map(r=>r.id)).size!==roles.length)throw Error("invalid roles");
    // Replay plans use zero-based numeric indexes. Object-form step numbers are one-based.
    const omitted=new Set(Array.isArray(data.sensitive_input_steps)?data.sensitive_input_steps.map(s=>typeof s==="number"?s:s?.step-1):[]);
    const parsedSteps=steps.map((s,i)=>{
      if(!s||!roles.some(r=>r.id===s.role)||!Object.hasOwn(workflowActions,s.action))throw Error("invalid step");
      const step=newStep(s.role,s.action),sensitive=s.action==="fill"&&(s.sensitive===true||omitted.has(i));
      for(const key of ["target","value","note","intent"]){
        if(sensitive&&key==="value"){step.value="";continue;}
        if(s[key]!==undefined&&typeof s[key]!=="string")throw Error("invalid step");
        if(typeof s[key]==="string")step[key]=s[key];
      }
      if(s.action==="choose"){
        if(!Array.isArray(s.allowed)||s.allowed.length<2||s.allowed.length>8)throw Error("invalid choices");
        step.allowed=s.allowed.map(c=>{
          if(!c||!["click","navigate"].includes(c.action)||typeof c.target!=="string"||c.label!==undefined&&typeof c.label!=="string")throw Error("invalid choice");
          return {action:c.action,target:c.target,label:c.label||""};
        });
      }
      step.sensitive=sensitive;step.sensitiveTouched=sensitive;step.needsSensitive=sensitive;step.expanded=sensitive||i===0;
      return step;
    });
    workflowRoles=roles.map(r=>({id:r.id,name:r.name}));workflowSteps=parsedSteps;
    $("project-test-mode").value="workflow";
    if(["demo","local","github"].includes(contract.source)){
      $("project-source").value=contract.source;$("demo-fault").value=contract.demo_fault===true?"fault":"healthy";
      if(typeof contract.target==="string")$("project-target").value=contract.target;
    }
    if(["auto","static","url"].includes(contract.serve_mode))$("project-serve").value=contract.serve_mode;
    if(typeof contract.static_path==="string")$("project-static").value=contract.static_path;
    if(typeof contract.app_url==="string")$("project-url").value=contract.app_url;
    if(Array.isArray(contract.asset_hosts)&&contract.asset_hosts.every(h=>typeof h==="string"))$("project-asset-hosts").value=contract.asset_hosts.join(", ");
    if(["script","single","multi"].includes(contract.strategy))$("workflow-strategy").value=contract.strategy;
    renderWorkflowEditor();updateForm();message.classList.remove("is-error");
    text("workflow-import-status","已载入流程，检查配置后手动开始测试。");
  }catch(e){
    message.classList.add("is-error");text("workflow-import-status","无法读取流程 JSON，请检查角色、步骤和文件格式。");
  }finally{$("workflow-import").value="";}
}
function workflowError(strategy){
  const roles=workflowRoles,steps=workflowSteps;
  if(!roles.length||roles.some(r=>!r.name.trim()))return "请为每个角色填写名称。";
  if(!steps.length||!steps.some(s=>s.action.startsWith("expect_")))return "请至少添加一个明确的业务验收步骤。";
  if(roles.some(r=>!steps.some(s=>s.role===r.id)))return "每个角色至少需要一个步骤。";
  for(const [i,s] of steps.entries()){
    const stepError=message=>t("第 {0} 步",i+1)+" · "+t(message);
    if(s.needsSensitive&&!s.value)return stepError("请重新填写已省略的敏感输入。");
    if(!roles.some(r=>r.id===s.role)||targetActions.includes(s.action)&&!s.target.trim()||
      s.action==="navigate"&&(!s.target.startsWith("/")||s.target.startsWith("//"))||
      s.action==="expect_text"&&!s.value.trim())return stepError("请补全每个步骤的角色、定位及预期内容。");
    if(s.action==="choose"){
      const keys=s.allowed.map(c=>c.action+" "+c.target.trim());
      if(s.allowed.length<2||s.allowed.length>8||s.allowed.some(c=>!c.target.trim()||
        c.action==="navigate"&&(!c.target.startsWith("/")||c.target.startsWith("//")))||new Set(keys).size!==keys.length)return stepError("每个选择步骤需声明 2–8 个不同的有效候选操作。");
    }
  }
  const choiceRoles=new Set(steps.filter(s=>s.action==="choose").map(s=>s.role));
  if(strategy==="single"&&!choiceRoles.size)return "单智能体至少需要一个选择候选操作步骤。";
  if(strategy==="multi"&&choiceRoles.size<2)return "多智能体至少需要两个角色各有选择候选操作步骤。";
  return "";
}
function projectChecks(){
  return [...$("project-checks").querySelectorAll(".project-check")].map(row=>({
    path:row.querySelector(".check-path").value.trim(),text:row.querySelector(".check-text").value.trim()
  }));
}
function projectAssetHosts(){
  return [...new Set($("project-asset-hosts").value.toLowerCase().trim().split(/[\s,]+/).filter(Boolean))];
}
function addProjectCheck(){
  if(projectChecks().length>=20)return;
  const n=++checkNumber, row=node("div",undefined,"project-check");
  const path=node("input",undefined,"check-path"),value=node("input",undefined,"check-text");
  path.id="check-path-"+n;path.placeholder="/";path.value="/";path.maxLength=2048;
  value.id="check-text-"+n;value.maxLength=300;value.placeholder=t("预期可见文本");
  const pathLabel=node("label",undefined,"field"),valueLabel=node("label",undefined,"field");
  pathLabel.htmlFor=path.id;valueLabel.htmlFor=value.id;
  append(pathLabel,node("span","页面路径","check-path-label"),path);
  append(valueLabel,node("span","预期可见文本","check-text-label"),value);
  const remove=button("移除检查",()=>{row.remove();updateForm()},"text-button remove-check");
  append(row,pathLabel,valueLabel,remove);$("project-checks").append(row);path.focus();updateForm();
}
function updateCheckLabels(){
  for(const row of $("project-checks").querySelectorAll(".project-check")){
    row.querySelector(".check-path-label").textContent=t("页面路径");
    row.querySelector(".check-text-label").textContent=t("预期可见文本");
    row.querySelector(".check-text").placeholder=t("预期可见文本");
    row.querySelector(".remove-check").textContent=t("移除检查");
  }
}
async function pickDirectory(){
  if(pickingDirectory)return;
  pickingDirectory=true;updateForm();
  try{
    const result=await api("/api/project/pick-directory",{});
    if(result.path&&$("project-source").value==="local")$("project-target").value=result.path;
  }catch(e){notice(e.message)}
  finally{pickingDirectory=false;updateForm();}
}
function numberValid(id){
  const input=$(id);
  return !input.validity.badInput&&input.value!==""&&input.checkValidity();
}
function updateAgentFields(k,modeled){
  const connection=modelConnection(),configured=connection.configured===true;
  visible("provider-fields",modeled);
  const scope=k==="project"?k+"-"+$("project-test-mode").value+"-"+( $("project-test-mode").value==="workflow"?$("workflow-strategy").value:$("project-strategy").value):
    k==="case"?k+"-"+$("case-method").value:k;
  if(agentKind!==scope){
    $("max-calls").max=k==="project"?"20":"50";
    $("max-calls").value=k==="project"?"4":"12";
    $("max-output-tokens").value=k==="project"?"512":"2048";
    $("agent-consent").checked=false;$("unknown-cost").checked=false;agentKind=scope;
  }
  const signature=JSON.stringify([connection.provider,connection.model,connection.base_url,configured]);
  if(lastConnection!==signature){$("agent-consent").checked=false;$("unknown-cost").checked=false;lastConnection=signature;}
  text("agent-model-summary",modelLabel(connection));
  const known=connection.price_known===true;
  visible("budget-field",modeled&&known);visible("unknown-cost-row",modeled&&configured&&!known);
  for(const id of ["max-calls","max-output-tokens","agent-consent"])$(id).disabled=!modeled||!configured;
  $("budget").disabled=!modeled||!configured||!known;$("unknown-cost").disabled=!modeled||!configured||known;
  if(!modeled)return "";
  if(!configured)return "尚未配置模型，请先连接真实 API。";
  if(!numberValid("max-calls")||!numberValid("max-output-tokens")||known&&!numberValid("budget"))return "请检查模型调用次数、输出 Token 和适用的费用上限。";
  if(!$("agent-consent").checked)return "开始智能体测试前，请先确认本次在线调用。";
  if(!known&&!$("unknown-cost").checked)return "请确认所选模型价格未知。";
  return "";
}
function updateProjectForm(){
  const workflow=$("project-test-mode").value==="workflow";
  const demoOption=$("project-source").querySelector('option[value="demo"]');
  demoOption.disabled=!workflow||!config?.workflow_demo;
  if(!workflow&&$("project-source").value==="demo")$("project-source").value="local";
  const demo=$("project-source").value==="demo",github=$("project-source").value==="github",
    mode=$("project-serve").value,ai=$("project-strategy").value==="ai";
  const target=$("project-target").value.trim(),maxPages=Number($("project-max-pages").value),checks=projectChecks();
  text("project-target-label",github?"GitHub 仓库链接":"项目绝对路径");
  $("project-target").placeholder=github?"https://github.com/owner/repository":"D:\\Projects\\MyApp";
  visible("project-target-field",!demo);visible("project-serve-field",!demo);visible("project-advanced",!demo);
  visible("project-serve-help",!demo);
  text("project-serve-help",mode==="url"?"请先按项目自身的说明启动应用。目录或仓库用于记录源码，测试实际访问下方本机网址。":
    mode==="static"?"指定已构建且含 index.html 的相对目录。":"适合已构建的静态网页；需要后端或数据库的应用请选择已启动的本地站点。");
  visible("demo-fault-field",demo);
  visible("project-browse",!demo&&!github&&!!config?.directory_picker_available);
  $("project-browse").disabled=pickingDirectory;
  text("project-browse",pickingDirectory?"选择目录中…":"浏览…");
  visible("project-url-field",!demo&&mode==="url");visible("project-static-field",!demo&&mode==="static");
  $("project-url").disabled=mode!=="url";$("project-static").disabled=mode!=="static";
  const hosts=projectAssetHosts(),validHosts=hosts.length<=12&&hosts.every(host=>/^(?:[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\.)+[a-z]{2,63}$/.test(host)&&host.length<=253);
  $("project-add-check").disabled=checks.length>=20;
  const validTarget=demo?!!config?.workflow_demo:github?/^https:\/\/github\.com\/[\w.-]+\/[\w.-]+\/?$/i.test(target):!!target;
  let validUrl=true,entryPath="/";
  if(!demo&&mode==="url"){
    try{const url=new URL($("project-url").value);validUrl=["http:","https:"].includes(url.protocol)&&["localhost","127.0.0.1","[::1]"].includes(url.hostname)&&
      !url.username&&!url.password&&!url.search&&!url.hash;entryPath=url.pathname||"/";}
    catch{validUrl=false}
  }
  const validChecks=new Set([entryPath,...checks.map(c=>c.path)]).size<=maxPages&&checks.length<=20&&
    checks.every(c=>c.path.startsWith("/")&&!c.path.startsWith("//")&&!/[\\?#\s]/.test(c.path)&&c.text);
  visible("workflow-fields",workflow);visible("scan-fields",!workflow);
  let ready,note,error="";
  if(workflow){
    const strategy=$("workflow-strategy").value;error=workflowError(strategy);
    text("workflow-note",error||"角色、步骤和业务预期已定义，可开始测试。");
    $("workflow-note").classList.toggle("invalid-note",!!error);
    workflowEditorButtons();
    refreshStepSummaries();
    ready=!error;
    note=demo?"内置演示使用独立的本机审批站点，可直接运行。":"业务流程将在所选项目中执行，依照已声明的业务预期独立验收。";
  }else{
    ready=validChecks&&numberValid("project-max-pages");
    note=validChecks?t(ai?"模型仅规划访问顺序，程序执行并判定浏览器检查。":"使用独立浏览器访问同源页面，检查文本、HTTP 和控制台异常，保存截图及报告。")+
      " "+t("项目测试用于页面检查，不代表多人业务验收。"):"每条检查需要页面路径与预期文本，入口和检查页面不得超过最大页面数。";
  }
  if(!ready&&!error)error=validChecks?"请检查最大页面数。":note;
  if(!validTarget)error=note=github?"请输入 GitHub 公共仓库链接。":"请输入项目的绝对目录路径。";
  else if(!validUrl)error=note="动态站点须先在本机启动，输入其回环网址。";
  else if(!demo&&!validHosts)error=note="请输入精确主机名，不要包含网址、端口或通配符。";
  text("project-note",note);
  return error;
}
function updateForm(){
  const k=kind(), strategy=$("case-method").value, caseModeled=strategy==="single"||strategy==="multi",
    workflow=$("project-test-mode").value==="workflow",projectModeled=workflow?["single","multi"].includes($("workflow-strategy").value):$("project-strategy").value==="ai",
    modeled=k==="case"&&caseModeled||k==="project"&&projectModeled;
  const configured=modelConnection().configured===true;
  const grid=document.querySelector(".run-grid");grid.dataset.kind=k;grid.dataset.projectMode=workflow?"workflow":"scan";
  document.querySelectorAll(".tile").forEach(e=>e.classList.toggle("selected",e.querySelector("input").checked));
  ["suite","case","project","research"].forEach(n=>visible(n+"-fields",n===k));
  for(const option of $("case-method").options)if(["single","multi"].includes(option.value))option.disabled=!configured;
  for(const option of $("workflow-strategy").options)if(["single","multi"].includes(option.value))option.disabled=!configured;
  $("project-strategy").querySelector('option[value="ai"]').disabled=!configured;
  visible("workflow-model-help",!configured);
  text("case-note",t(strategy==="reference"?"执行冻结业务契约与真实浏览器回归。":
    caseModeled?"使用已配置的真实模型决策，操作由 Chromium 完成。":"按本地规则探索当前页面。")+
    (!configured?" "+t("尚未配置模型，请先连接真实 API。"):""));
  let readiness=!config?"连接工作台":"",estimate="";
  if(k==="suite")estimate=t("预计 {0} 轮",Number($("suite-repeat").value)*28);
  else if(k==="case"){
    estimate=t("预计 1 轮 · 可重放");
    if(caseModeled&&!configured)readiness="尚未配置模型，请先连接真实 API。";
  }else if(k==="project"){
    const projectError=updateProjectForm();readiness=readiness||projectError;
    estimate=(workflow?t("{0} 个角色 · {1} 个步骤",workflowRoles.length,workflowSteps.length):t("最多 {0} 页",Number($("project-max-pages").value)||0))+
      " · "+t(projectModeled?"在线调用":"无模型");
  }else{
    const researchModel=config?.research_model_available===true;
    for(const input of $("methods").querySelectorAll("input")){
      if(input.value!=="script"){input.disabled=!researchModel;if(!researchModel)input.checked=false;}
    }
    const methods=selectedMethods(),online=methods.some(m=>m!=="script");
    visible("consent-row",online);
    const researchNote=!config?.research_available?"当前工作区未准备项目快照及静态镜像。可在策略对照页查看已保存实验。":
        !researchModel?"在线策略实验需配置 OpenAI GPT-6.2 Sol。":
          $("research-mode").value==="probes"?"每轮最多八个独立浏览器探针、八次模型决策。":"每轮使用独立浏览器工作区，最多 24 个动作和 8 次模型决策。";
    text("research-note",researchNote);
    const n=($("project").value==="all"?2:1)*($("variant").value==="both"?2:1)*Number($("research-repeat").value)*methods.length;
    estimate=t("预计 {0} 轮",n)+" · "+t(online?"在线调用":"无模型");
    if(!config?.research_available)readiness=researchNote;
    else if(!methods.length)readiness="请至少选择一种测试策略。";
    else if(online&&!researchModel)readiness=researchNote;
    else if(online&&!$("online-consent").checked)readiness="开始智能体测试前，请先确认本次在线调用。";
  }
  const agentError=updateAgentFields(k,modeled);readiness=readiness||agentError;
  text("run-readiness",readiness);visible("run-readiness",!!readiness);
  text("run-estimate",estimate);$("submit").disabled=!!readiness||submitting;
  updateSetup();drawRunRuntime();
}
function modelJobFields(){
  const model=modelConnection();
  return {provider:"configured",online_consent:$("agent-consent").checked,
    max_calls:Number($("max-calls").value),max_output_tokens:Number($("max-output-tokens").value),
    allow_unknown_cost:!model.price_known&&$("unknown-cost").checked,
    ...(model.price_known?{max_micros:Math.round(Number($("budget").value)*1e6)}:{})};
}
function spec(){
  const k=kind();
  if(k==="suite")return {kind:k,repeat:Number($("suite-repeat").value)};
  if(k==="case"){
    const strategy=$("case-method").value;
    const modeled=["single","multi"].includes(strategy);
    return {kind:k,case:$("case-name").value,mode:strategy==="reference"?"reference":"explore",
      controller:strategy==="reference"?"script":strategy,...(modeled?modelJobFields():{provider:"mock"})};
  }
  if(k==="project"){
    const workflow=$("project-test-mode").value==="workflow",strategy=workflow?$("workflow-strategy").value:$("project-strategy").value,
      source=$("project-source").value,demo=source==="demo",mode=demo?"auto":$("project-serve").value;
    return {kind:k,source,target:demo?"":$("project-target").value.trim(),serve_mode:mode,
      static_path:mode==="static"?$("project-static").value.trim():"",app_url:mode==="url"?$("project-url").value.trim():"",
      asset_hosts:demo?[]:projectAssetHosts(),test_mode:workflow?"workflow":"scan",strategy,
      ...(demo?{demo_fault:$("demo-fault").value==="fault"}:{}),
      ...(workflow?{workflow:workflowDefinition()}:{max_pages:Number($("project-max-pages").value),checks:projectChecks()}),
      ...(["ai","single","multi"].includes(strategy)?modelJobFields():{})};
  }
  return {kind:k,project:$("project").value,variant:$("variant").value,research_mode:$("research-mode").value,repeat:Number($("research-repeat").value),
    methods:selectedMethods(),online_consent:$("online-consent").checked};
}
async function submit(data){
  if(submitting)return;
  submitting=true;updateForm();visible("run-error",false);
  try{
    const job=await api("/api/jobs",data);
    if(data.kind==="project"&&data.test_mode==="workflow"&&workflowSteps.some(step=>step.sensitive)){
      for(const step of workflowSteps)if(step.sensitive){step.value="";step.needsSensitive=true;step.expanded=true;}
      renderWorkflowSteps();
    }
    $("agent-consent").checked=false;$("unknown-cost").checked=false;$("online-consent").checked=false;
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
  const signature=JSON.stringify([locale,filter,chosen,rows.map(j=>[j.id,j.state])]);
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
    node("div",date(job.created)+" · "+job.id.slice(0,8)+" · "+(job.exit_code===null?t("等待退出回执"):t("退出码 {0}",job.exit_code)),"details-meta"));
  const actions=node("div",undefined,"detail-actions");
  if(job.state==="running"||job.state==="queued")actions.append(button("取消测试",async()=>{try{await api("/api/jobs/"+job.id+"/cancel",{});await refresh()}catch(e){notice(e.message)}},"button danger compact"));
  if(job.files?.includes("report.html")){const a=link(job,"report.html","打开测试报告 ↗");a.className="button primary compact";actions.append(a)}
  if(["completed","defect","unknown"].includes(job.state)&&job.spec.kind==="case")actions.append(button("独立重放",()=>submit({kind:"replay",source:job.id,case:job.spec.case,attempt:1})));
  if(["completed","defect","unknown"].includes(job.state)&&job.spec.kind==="suite"){
    const select=node("select");
    for(const c of config.cases){const o=node("option",c);o.value=c;select.append(o)}
    const attempt=node("select");
    for(let i=1;i<=job.spec.repeat;i++){const o=node("option",t("第 {0} 轮",i));o.value=String(i);attempt.append(o)}
    append(actions,select,attempt,button("重放选中案例",()=>submit({kind:"replay",source:job.id,case:select.value,attempt:Number(attempt.value)})));
  }
  if(actions.childNodes.length)header.append(actions);
  if(job.message)host.append(node("p",job.message,"note"));
  const s=job.summary||{}, stats=node("div",undefined,"stats-inline");
  if(job.spec.test_mode==="workflow"){
    const assertions=job.spec.workflow?.steps?.filter(step=>step.action.startsWith("expect_")).length;
    const metrics=[["判定",s.verdict],["角色数",s.role_count||s.n_roles],
      ["断言通过 / 计划",s.assertion_counts&&assertions!==undefined?s.assertion_counts.PASS+"/"+assertions:undefined]];
    for(const [key,label] of [["FAIL","失败步骤"],["UNKNOWN","未确认步骤"],["ERROR","执行错误"]]){
      if(s.counts?.[key]>0)metrics.push([label,s.counts[key]]);
    }
    if(liveModel(job.spec)){
      metrics.push(["模型调用",s.model_calls],["真实模型响应",s.model_responses],["模型决策",s.model_decisions]);
    }
    for(const [label,value] of metrics)if(value!==undefined)stats.append(append(node("span",label),node("strong",value)));
  }else{
    for(const [key,val] of Object.entries(s.counts||{}))stats.append(append(node("span",key),node("strong",val)));
    for(const [key,label] of [["verdict","判定"],["observations","观察"],["n_differences","基线差异"],["execution_errors","执行错误"],["model_calls","模型调用"],["model_responses","真实模型响应"],["n_pages","页面"],["n_findings","发现问题"]])
      if(s[key]!==undefined)stats.append(append(node("span",label),node("strong",s[key])));
  }
  if(stats.childNodes.length){const block=section(active(job)?"当前记录":"验收结果");block.append(stats);if(s.reason)block.append(node("p",s.reason,"note"));host.append(block)}
  if(job.workflow_roles?.length){
    const block=section("角色会话证据"),list=node("div",undefined,"role-receipts");
    for(const role of job.workflow_roles){
      const row=node("div",undefined,"role-receipt");
      append(row,node("b",role.id+" · "+role.name),node("span",role.isolated?t("已隔离会话"):t("隔离未确认")),
        node("span",t("初始 Cookie {0}",role.initial_cookie_count??"—")),node("span",t("观察 {0} 次",role.observations??0)));
      list.append(row);
    }
    block.append(list);host.append(block);
  }
  if(job.workflow_steps?.length){
    const block=section("实际步骤结果"),list=node("div",undefined,"workflow-receipts");
    for(const step of job.workflow_steps){
      const row=node("div",undefined,"workflow-receipt"),main=node("div",undefined,"workflow-receipt-main");
      const role=job.workflow_roles?.find(r=>r.id===step.role)?.name||step.role;
      const action=t(workflowActions[step.action]||step.action);
      append(main,node("b",step.role+" · "+role+" · "+action));
      if(step.target)main.append(node("code",step.target));
      if(step.expected_text!==undefined)main.append(node("span",t("预期文本")+" · "+step.expected_text));
      if(step.resolved_action)main.append(node("span",t("已选择")+" · "+t(workflowActions[step.resolved_action]||step.resolved_action)+" "+(step.resolved_target||"")));
      if(step.reason)main.append(node("small",step.reason));
      const tail=node("div",undefined,"workflow-receipt-side");
      tail.append(node("span",step.verdict,"receipt-verdict "+String(step.verdict).toLowerCase()));
      if(step.screenshot)tail.append(link(job,step.screenshot,"截图 ↗"));
      append(row,node("span",String(step.step),"receipt-step-number"),main,tail);list.append(row);
    }
    block.append(list);host.append(block);
  }
  const connection=s.model_connection||job.spec.model_connection,budget=s.model_budget;
  if(connection?.model){
    const block=section("模型接口记录"),metrics=node("div",undefined,"stats-inline");
    block.append(node("p",t(providers[connection.provider]?.label||connection.provider)+" · "+connection.model,"model-record"));
    if(budget){
      const tokens=budget.reported_tokens||{};
      const cost=budget.price_known===true&&Number.isFinite(budget.actual_micros)?
        "$"+(budget.actual_micros/1e6).toFixed(6):t("未知");
      for(const [label,value] of [["已知用量费用",cost],["费用未知的请求",budget.unknown_cost_attempts],
        ["调用次数上限",budget.max_calls],["单次输出 Token 上限",budget.max_output_tokens],
        ["输入 Token",tokens.input_tokens],["输出 Token",tokens.output_tokens]]){
        if(value!==undefined&&value!==null)metrics.append(append(node("span",label),node("strong",value)));
      }
      if(budget.price_known!==true)block.append(node("p","模型价格未知，调用次数与输出 Token 上限不能保证美元费用上限。","note"));
      block.append(metrics);
    }
    host.append(block);
  }
  if(job.comparison?.groups.length){
    const block=section("策略对照");
    block.append(button("查看策略对照",()=>page("comparison")));host.append(block);
  }
  if(job.files?.length){const block=section("证据文件"),links=node("div",undefined,"evidence-links");for(const name of job.files)links.append(link(job,name));block.append(links);host.append(block)}
  if(job.events?.length){const block=section("观察时间线");for(const e of job.events){
    const row=node("div",undefined,"event"),body=node("div");append(body,node("b",(e.role||"")+" · "+(e.step||t("观察"))),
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
  text("comparison-progress",batch.rows+" / "+(batch.planned||batch.rows)+" "+t("轮")+" · "+t(batch.ready?"已结束":"进行中"));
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
    const prefs=config.visual_preferences;
    if(!preferencesTouched&&prefs&&supportedLocales.includes(prefs.language)&&["light","dark"].includes(prefs.theme)){
      locale=prefs.language;theme=prefs.theme;
      saveVisualPreference("language",locale);saveVisualPreference("theme",theme);applyLanguage();
      for(const role of workflowRoles)if(role.defaultName)role.name=t(role.defaultName);
      renderWorkflowEditor();
    }else if(preferencesTouched)persistPreferences();
    fillModelForm();
    for(const value of config.cases){const o=node("option",value);o.value=value;$("case-name").append(o)}
    for(const method of config.methods){
      const wrap=node("label",undefined,"method-option"),input=node("input");input.type="checkbox";input.value=method;
      input.checked=method==="script"||config.research_model_available===true;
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
$("setup-workflow-demo").addEventListener("click",()=>{
  if(config?.workflow_demo)submit({kind:"project",source:"demo",test_mode:"workflow",strategy:"script",workflow:config.workflow_demo,demo_fault:false});
});
$("setup-research").addEventListener("click",()=>{page("run");selectKind("research");$("run-form").scrollIntoView({block:"start"})});
$("setup-config-model").addEventListener("click",()=>showModelConfig($("model-config").hidden));
$("agent-config-button").addEventListener("click",()=>showModelConfig());
$("workflow-config-model").addEventListener("click",()=>showModelConfig());
$("model-provider").addEventListener("change",()=>updateModelProvider(true));
$("model-base-url").addEventListener("input",()=>{updateModelKeyRequirement();visible("model-catalog-field",false)});
$("model-catalog").addEventListener("change",()=>{if($("model-catalog").value)$("model-name").value=$("model-catalog").value});
$("model-name").addEventListener("input",()=>{$("model-catalog").value=$("model-name").value});
$("discover-models").addEventListener("click",discoverModels);
$("key-form").addEventListener("submit",e=>{
  e.preventDefault();configureModel();
});
$("key-clear").addEventListener("click",()=>configureModel(true));
$("project-browse").addEventListener("click",pickDirectory);
$("project-add-check").addEventListener("click",addProjectCheck);
$("workflow-template").addEventListener("click",sampleWorkflow);
$("workflow-reset").addEventListener("click",resetWorkflow);
$("workflow-export").addEventListener("click",exportWorkflow);
$("workflow-import").addEventListener("change",e=>importWorkflow(e.target.files[0]));
$("workflow-add-role").addEventListener("click",addWorkflowRole);
$("workflow-add-step").addEventListener("click",addWorkflowStep);
$("run-form").noValidate=true;
$("run-form").addEventListener("input",updateForm);
$("run-form").addEventListener("change",updateForm);
$("run-form").addEventListener("submit",e=>{e.preventDefault();updateForm();if(!$("submit").disabled)submit(spec())});
$("state-filter").addEventListener("change",()=>{drawHistory();refreshDetail()});
for(const id of ["comparison-batch","comparison-project","comparison-variant"])$(id).addEventListener("change",drawComparison);
$("theme-toggle").addEventListener("click",()=>{
  theme=theme==="dark"?"light":"dark";applyTheme();persistPreferences();
});
$("ui-language").addEventListener("change",()=>{
  locale=$("ui-language").value;applyLanguage();persistPreferences();
  for(const el of document.querySelectorAll("[data-i18n-source]")){
    el.textContent=t(el.dataset.i18nSource,...JSON.parse(el.dataset.i18nArgs||"[]"));
  }
  text("breadcrumb",({run:"执行测试",history:"运行记录",comparison:"策略对照",about:"关于"})[current]);
  text("setup-config-model",$("model-config").hidden?"配置模型":"收起配置");
  if($("model-catalog").options.length)$("model-catalog").options[0].textContent=t("选择一个模型…");
  for(const wrap of $("methods").querySelectorAll(".method-option")){
    wrap.querySelector("span").textContent=t(labels[wrap.querySelector("input").value]||wrap.querySelector("input").value);
  }
  for(const role of workflowRoles)if(role.defaultName)role.name=t(role.defaultName);
  renderWorkflowEditor();updateCheckLabels();updateForm();drawLatest();$("detail").dataset.record="";
  if(current==="history"){drawHistory();refreshDetail();}
  if(current==="comparison")refreshComparison();
});
renderWorkflowEditor();
init();
