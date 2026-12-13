"""Same-origin normal-login confirmation page; no verifier or delegated secret."""
from fastapi.responses import HTMLResponse, Response

HEADERS={"Cache-Control":"no-store","X-Content-Type-Options":"nosniff",
         "Referrer-Policy":"no-referrer",
         "Content-Security-Policy":"default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"}

PAGE="""<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>维护授权 · Moss Agent</title>
<link rel="icon" type="image/png" href="/logo.png">
<link rel="stylesheet" href="/api/v1/hosted-plugins/_theme.css">
<style>body{margin:0;background:var(--bg,#f5f6f8);color:var(--text,#172234);font:16px/1.6 system-ui,sans-serif}main{max-width:760px;margin:6vh auto;padding:28px;background:var(--panel,#fff);border:1px solid var(--border,#dfe4eb);border-radius:16px}h1{font-size:26px;margin:0 0 8px}.muted{color:var(--muted,#5d6c80)}dl{display:grid;grid-template-columns:8em 1fr;gap:10px}dt{color:var(--muted,#5d6c80)}dd{margin:0;overflow-wrap:anywhere}button,a{font:inherit}button{padding:10px 18px;border-radius:8px;border:1px solid #bac5d3;cursor:pointer}button[type=submit]{background:#215acc;color:white;border-color:#215acc}button:disabled{opacity:.5;cursor:default}.actions{display:flex;gap:10px;flex-wrap:wrap;margin:24px 0 8px}pre{white-space:pre-wrap;overflow-wrap:anywhere;font-size:12px}#status{min-height:2em}@media(max-width:600px){main{margin:12px;padding:20px}dl{grid-template-columns:1fr;gap:4px}dd{margin-bottom:10px}}</style>
<main><h1>维护授权</h1><p id="scope-note" class="muted">只允许本次列明的维护计划，最长30分钟，随时可以撤销。账号和业务数据的访问权限不会因此改变。</p>
<p id="status" role="status" aria-live="polite">正在核对登录与维护计划…</p><a id="login" hidden>前往正常登录</a>
<section id="plan" hidden><dl id="summary"></dl><h2>本次操作</h2><ol id="operations"></ol>
<details><summary>查看固定程序包与计划摘要</summary><pre id="technical"></pre></details></section>
<form id="approval"><div class="actions"><button type="submit" id="confirm" disabled>授权本次维护</button><button type="button" id="revoke" disabled>撤销本次授权</button><button type="button" id="refresh">刷新核对结果</button></div></form>
<p class="muted">到期、撤销或账号权限失效后，将停止后续操作；已经执行的操作保留真实记录。</p></main>
<script type="module" src="/maintenance.js"></script></html>"""

SCRIPT="""const query=new URLSearchParams(location.search),completionMode=query.has('completion'),tailMode=query.has('recovery'),queryKey=completionMode?'completion':tailMode?'recovery':'request',id=query.get(queryKey);
const status=document.querySelector('#status'),confirm=document.querySelector('#confirm'),revoke=document.querySelector('#revoke');
const prefix='/api/v1/maintenance-authority',reviewPath=completionMode?'/start-completion/review/':tailMode?'/recovery-tail/review/':'/review/',actionPrefix=completionMode?'/start-completion/':tailMode?'/recovery-tail/':'/';let current=null,busy=false,expiryTimer=null;
const names={observe:'核对运行状态',snapshot:'读取装配快照',preview:'预览固定变更',apply:'应用已核对的变更',public_surface:'核对公开保全信息',backup:'保存本次恢复材料',stop:'自然停止当前程序',start:'启动固定程序包',restore:'恢复列明的程序包',finish:'结束本次维护'};
function deadline(value){return value?.state==='pending'?value.request_deadline:value?.state==='approved'?value.exchange_deadline:value?.expires_at;}
function expired(value){return ['pending','approved','active'].includes(value?.state)&&Number.isFinite(deadline(value))&&Date.now()>=deadline(value)*1000;}
function buttons(){confirm.disabled=busy||current?.state!=='pending'||expired(current);revoke.disabled=busy||!['pending','approved','active'].includes(current?.state);}
async function call(path,body){const token=localStorage.getItem('dsh_token');if(!token){const a=document.querySelector('#login');a.href='/login?return_to='+encodeURIComponent('/maintenance?'+queryKey+'='+id);a.hidden=false;throw Error('请先使用现有账号正常登录。');}
const response=await fetch(prefix+path,{method:body===undefined?'GET':'POST',headers:{'Authorization':'Bearer '+token,'Content-Type':'application/json'},body:body===undefined?undefined:JSON.stringify(body),credentials:'same-origin',cache:'no-store',redirect:'error'});if(!response.ok)throw Error(response.status===401?'登录已失效，请重新正常登录。':'本次核对未通过，未新增维护权限。');return await response.json();}
const completionNames={'identity':'核对本次身份及授权','target_state':'核对当前目标状态','start.rejoin':'接回已运行的原start，不重新启动','verification.projections':'完成只读核验及消费者复验','start.complete':'提交原start的核验结果','finish':'结束原维护','seal':'保存最终封口回执'};
function completionView(value){const c=value?.contract,b=c?.body,t=b?.target;
if(value?.id!==id||value.request_id!==c?.request_id||c?.schema!=='dsh-maintenance-start-completion-contract/v1'||b?.schema!=='dsh-maintenance-start-completion-request/v1'||c.duration_seconds!==900||JSON.stringify(c.allowed)!==JSON.stringify(Object.keys(completionNames))||!c.subject||!c.task||!t||!b.operation_id||!b.original_executor||!b.current_executor||!c.authority_sources?.core||!c.authority_sources?.api)throw Error('接续合同不完整或范围不符，请刷新核对；未新增维护权限。');
if(c.supersedes!==undefined&&(!c.supersedes||Object.keys(c.supersedes).sort().join(',')!=='contract_digest,id'||!/^[a-f0-9]{32}$/.test(c.supersedes.id)||!/^[a-f0-9]{64}$/.test(c.supersedes.contract_digest)||c.supersedes.id===id))throw Error('续签来源不完整，请刷新核对；未新增维护权限。');
return {summary:[['账号',c.subject.account_id],['租户',c.subject.tenant_id],['开发对话',c.subject.conversation],['任务',c.task.id+' · 第'+c.task.generation+'次领取'],['原请求',c.request_id],...(c.supersedes?[['替代已失效接续申请',c.supersedes.id],['续签范围','原请求仅此一次，原动作与累计额度保持']]:[]),['接续操作',b.operation_id],['目标任务',t.job],['目标运行实例',t.runtime_id],['目标进程',t.pid+' · '+t.birth+' · UID '+t.uid],['目标程序包',t.image.source],['目标SDK',t.image.sdk],['维护时限','15分钟']],operations:c.allowed.map(k=>completionNames[k]+' · '+k),technical:{contract_digest:value.contract_digest,contract:c,request_deadline:value.request_deadline,exchange_deadline:value.exchange_deadline??null,expires_at:value.expires_at??null}};}
function render(value){current=null;document.querySelector('#plan').hidden=true;buttons();const completion=completionMode?completionView(value):null;current=value;if(expiryTimer!==null){clearTimeout(expiryTimer);expiryTimer=null;}const isExpired=expired(value),list=document.querySelector('#summary');list.replaceChildren();
const rows=completion?.summary??[['项目',value.plan.project_id],['目标主机',value.plan.host_id],['数据实例',value.plan.data_id],['身份实例',value.plan.identity_instance],['账号',value.subject.account_id],['租户',value.subject.tenant_id],['开发对话',value.subject.conversation],['任务',value.plan.task.id+' · 第'+value.plan.task.generation+'次领取'],['维护时限',(tailMode?value.duration_seconds:value.plan.duration_seconds)/60+'分钟']];
for(const [key,text]of [...rows,['当前状态',isExpired?'已到期':({pending:'待确认',approved:'已确认，待工具兑换',active:'本次维护有效',revoked:'已撤销',completed:'已结束',failed:'已停止'})[value.state]||'不可继续']]){const dt=document.createElement('dt'),dd=document.createElement('dd');dt.textContent=key;dd.textContent=text;list.append(dt,dd);}
if(!completionMode&&value.plan.installed_basis_promotion){const dt=document.createElement('dt'),dd=document.createElement('dd');dt.textContent='后续安装起点';dd.textContent='仅本次固定目标完成全部核验及最终审计后生效；恢复旧版不晋升。';list.append(dt,dd);}
if(!completionMode&&value.plan.receiver_transition){const dt=document.createElement('dt'),dd=document.createElement('dd');dt.textContent='审计接收校验变更';const t=value.plan.receiver_transition;dd.textContent=t.receiver_id+' · '+t.before.artifact_sha256+' → '+t.after.artifact_sha256+'（仅本次固定SDK换版；完成最终审计后生效）';list.append(dt,dd);}
const operations=document.querySelector('#operations');operations.replaceChildren();const labels=completion?.operations??value.plan.actions.filter(a=>!tailMode||a.id===value.operation_id||a.kind==='finish').map(action=>(tailMode&&action.kind==='restore'?'仅接续已派发的旧版本恢复（不重启）':names[action.kind]||'未知操作（不授权）')+' · '+action.id+' · '+JSON.stringify(action.parameters));for(const label of labels){const li=document.createElement('li');li.textContent=label;operations.append(li);}
document.querySelector('#technical').textContent=JSON.stringify(completion?.technical??{installed_basis_promotion:value.plan.installed_basis_promotion??null,receiver_transition:value.plan.receiver_transition??null,recovery:tailMode?{request_id:value.request_id,operation_id:value.operation_id,old_image:value.old_image,runtime_id:value.runtime_id,current_executor:value.current_executor}:undefined,plan_digest:value.plan_digest,base:value.plan.base,target:value.plan.target,restore:value.plan.restore,request_deadline:value.request_deadline,exchange_deadline:value.exchange_deadline??null,expires_at:value.expires_at??null},null,2);document.querySelector('#plan').hidden=false;const cutoff=deadline(value);status.textContent=cutoff?(isExpired?'已到期，原截止：':({pending:'请在此前确认：',approved:'工具须在此前兑换：',active:'本次维护截止：'}[value.state]||'已结束，原截止：'))+new Date(cutoff*1000).toLocaleString():'请核对账号、任务、程序包和操作后确认。';buttons();if(['pending','approved','active'].includes(value.state)&&Number.isFinite(cutoff)&&!isExpired){expiryTimer=setTimeout(()=>{if(current===value)render(value);},Math.max(1,cutoff*1000-Date.now()));}}
async function refresh(){busy=true;buttons();try{render(await call(reviewPath+id));}catch(error){current=null;status.textContent=error.message;}finally{busy=false;buttons();}}
async function act(kind){if(busy||!current)return;const csrf=current.csrf_token;busy=true;buttons();try{await call(actionPrefix+kind+'/'+id,{csrf_token:csrf});await refresh();}catch(error){current=null;status.textContent='结果尚未确认。请刷新核对结果，不要重复提交。';}finally{busy=false;buttons();}}
document.querySelector('#approval').addEventListener('submit',event=>{event.preventDefault();act('confirm');});revoke.addEventListener('click',()=>act('revoke'));document.querySelector('#refresh').addEventListener('click',refresh);
if(!id||!/[a-f0-9]{32}/.test(id)||id.length!==32||query.getAll(queryKey).length!==1||[...query.keys()].some(k=>k!==queryKey)){status.textContent='维护计划编号无效。';}else{if(completionMode){confirm.textContent='授权本次接续核验';document.querySelector('#scope-note').textContent='最长15分钟，只接续已运行的原start、完成只读核验和原维护封口。不会重新升级、停止或启动程序；原计划、失败记录和累计观察额度保留。';}else if(tailMode){confirm.textContent='授权旧版本恢复收尾';document.querySelector('#scope-note').textContent='最长15分钟，仅核验并结束原先已经派发的旧版本恢复。禁止重新升级、停止或启动程序、重派恢复以及业务操作；原失败与原计划保留。';}refresh();}
"""


def mount_page(app):
    @app.get("/maintenance")
    def maintenance_page():return HTMLResponse(PAGE,headers=HEADERS)

    @app.get("/maintenance.js")
    def maintenance_script():return Response(SCRIPT,media_type="text/javascript",headers=HEADERS)
