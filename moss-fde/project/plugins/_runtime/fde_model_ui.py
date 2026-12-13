"""Developer workspace view for independent model connections."""
from fastapi.responses import HTMLResponse, Response


def mount_models_ui(app,headers):
    @app.get('/workspace-content/models')
    def page():
        return HTMLResponse(PAGE,headers=headers)

    @app.get('/platform-models.js')
    def script():
        return Response(SCRIPT,media_type='application/javascript',headers=headers)


PAGE = '''<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>模型接入 · Moss FDE</title>
<link rel="stylesheet" href="/management-ui/model-management.css"><link rel="stylesheet" href="/workspace.css"><body class="access">
<header class="access-intro"><span class="mg-eyebrow">平台管理</span><h1>模型接入</h1><p>配置 → 测试 → 设为默认 → 返回使用。任务台、Bug 台等普通工具无需配置模型。</p></header>
<p id="status" role="status">正在读取连接…</p>
<div class="model-list-heading"><h2 id="list-title">模型连接</h2><div class="mg-actions"><button type="button" id="refresh">刷新连接</button><button type="button" id="new" class="primary" disabled>添加模型</button></div></div><div id="list" class="model-card-list"></div>
<section id="editor" hidden aria-labelledby="editor-title"><h2 id="editor-title">添加连接</h2>
<div id="model-conflict" hidden></div><form id="form" autocomplete="off"><div class="model-entry-grid">
<label>名称 <input name="name" maxlength="80" required></label>
<label>服务地址 <select name="api_base" required></select></label>
<label>模型 ID <input name="model" maxlength="160" required></label>
<label>API Key <input type="password" name="api_key" maxlength="512" autocomplete="new-password"></label>
</div><p id="key-help" class="muted"></p>
<button type="button" id="test-draft">测试填写的连接</button>
<button type="submit">保存连接</button><button type="button" id="cancel">取消</button>
<p id="draft-result" role="status"></p></form></section>
<section id="connection-detail" hidden></section><script type="module" src="/platform-models.js"></script></body></html>'''

SCRIPT = r"""
import {table,pill,protectDraft,returnLink,rememberDraft,takeDraft,loginReturn,sameOwner} from "/management-ui/common.js";
const $=id=>document.getElementById(id);
const root='/api/v1/platform-models', token=localStorage.getItem('dsh_token');
const form=$('form'), status=$('status'), keys=form.elements, editor=$('editor');
let providers=[], connections=[], viewed=null, selected=null, busy=false, needsReview=false;
const draft=protectDraft(form),back=returnLink();if(back)document.querySelector('header').append(back);
const labels={untested:'尚未测试',connected:'连通',timeout:'请求超时',invalid_credential:'密钥验证失败',
  rate_limited:'供应方限流',model_unavailable:'模型不可用',invalid_response:'响应格式不正确',
  invalid_endpoint:'服务地址不可用',provider_failed:'连接失败',unavailable:'模型桥不可用'};
function note(message,error=false){status.textContent=message;status.setAttribute('role',error?'alert':'status');}
function el(tag,text){const n=document.createElement(tag);if(text)n.textContent=text;return n;}
function describe(probe){return (labels[probe.state]||'未取得结果')+
  (probe.reported_model?' · 实际返回 '+probe.reported_model:'')+
  (probe.tested_at?' · '+new Date(probe.tested_at).toLocaleString():'');}
function login(){if(!editor.hidden)rememberDraft('models',{id:selected?.id,revision:selected?.revision,name:keys.name.value.trim(),model:keys.model.value.trim(),api_base:keys.api_base.value.trim()});window.top.location.replace(loginReturn());}
async function call(url,body,method){
  if(!sameOwner()){window.top.location.replace(loginReturn());throw Error('账号已变化，请重新登录');}
  if(!token){login();throw Error('请先登录');}
  const r=await fetch(root+url,{method:method||(body?'POST':'GET'),
    headers:{Authorization:'Bearer '+token,'Content-Type':'application/json'},
    body:body?JSON.stringify(body):undefined,signal:AbortSignal.timeout(18000)});
  if(r.status===401){login();throw Error('请先登录');}
  const data=await r.json();
  if(!r.ok){const e=Error(typeof data.detail==='string'?data.detail:'操作未完成，请重试');e.status=r.status;throw e;}
  return data;
}
async function run(action,trigger){
  if(busy)return;
  busy=true;if(trigger)trigger.disabled=true;
  try{await action();}catch(error){if(error.status===409&&!editor.hidden)showConflict();note(['TimeoutError','AbortError','TypeError'].includes(error.name)?'结果未确认。请先刷新已保存连接，再决定是否重试；草稿保留。':error.message||'操作未完成',true);}
  finally{busy=false;if(trigger?.isConnected)trigger.disabled=false;}
}
function button(label,action){
  const b=el('button',label);b.type='button';b.onclick=()=>run(action,b);return b;
}
function edit(item){
  if(draft.dirty&&!confirm('放弃当前未保存修改，打开其他连接？'))return;
  draft.saved();needsReview=false;$('model-conflict').hidden=true;selected=item||null;editor.hidden=false;$('connection-detail').hidden=true;
  $('editor-title').textContent=item?'编辑连接':'添加连接';
  keys.name.value=item?.name||'';keys.model.value=item?.model||'';keys.api_key.value='';
  keys.api_key.required=!item;keys.api_key.placeholder=item?'留空则保留现有密钥':'';
  $('key-help').textContent=item?'留空保留密钥。换服务地址时必须填写该服务的密钥。':'密钥保存后只显示掩码。';
  keys.api_base.replaceChildren(...providers.map(p=>{
    const option=el('option',p.name+' · '+p.api_base);option.value=p.api_base;return option;
  }));
  if(item)keys.api_base.value=item.api_base;
  $('draft-result').textContent='';keys.name.focus();
}
function close(){draft.saved();needsReview=false;editor.hidden=true;selected=null;keys.api_key.value='';$('draft-result').textContent='';renderDetail();}
function showConflict(){needsReview=true;const pane=$('model-conflict');pane.hidden=false;pane.replaceChildren(el('h3','草稿保留，请核对最新配置'),button('读取最新并比较',async()=>{const latest=await call('');const row=latest.connections.find(x=>x.id===selected?.id);if(!row){pane.replaceChildren(el('p','原连接已不存在。草稿保留，请取消后明确添加新连接。'));return;}pane.replaceChildren(table(['字段','当前保存','本人草稿'],[['名称',row.name,keys.name.value],['模型',row.model,keys.model.value],['服务地址',row.api_base,keys.api_base.value]]),el('p','确认只更新编辑依据，不自动提交；密钥不会在比较区显示。'),button('保留草稿继续编辑',()=>{selected=row;needsReview=false;pane.hidden=true;note('已核对当前修订，请检查草稿后主动保存。');}));}));}
function payload(){
  const data={name:keys.name.value.trim(),model:keys.model.value.trim(),api_base:keys.api_base.value.trim()};
  if(keys.api_key.value)data.api_key=keys.api_key.value;
  return data;
}
async function refresh(){
  const data=await call('');providers=data.providers;
  $('new').disabled=!providers.length;const list=$('list');list.replaceChildren();
  if(!providers.length)list.append(el('p','尚未开放供应方。部署维护人可在服务器运行 fde.py --data <数据目录> allow-provider --name <名称> --url <HTTPS地址>，再刷新此页。'));
  if(!data.connections.length){
   const empty=el('div');empty.className='model-empty';empty.append(el('h2','添加第一个模型'),el('p','选择服务商，填写模型 ID 和 API Key，保存后测试并设为默认。连接保存在当前 FDE 账号下。'));
   const choices=el('div');choices.className='model-provider-list';
   for(const provider of providers){const add=button('添加 '+provider.name,()=>{edit(null);keys.api_base.value=provider.api_base;keys.name.value=provider.name;});add.append(el('small',provider.api_base));choices.append(add);}empty.append(choices);list.append(empty);
  }
  connections=data.connections;
  if(!connections.some(row=>row.id===viewed))viewed=connections.find(row=>row.default)?.id||connections[0]?.id;
  for(const row of connections){
   const card=el('article');card.className='card managed-model-card';card.setAttribute('aria-label',row.name);
   const head=el('div');head.className='managed-model-head';const info=el('div'),title=el('div');title.className='managed-model-title';title.append(el('h3',row.name));if(row.default)title.append(pill('默认','good'));
   info.append(title,el('p',row.model+' · '+(providers.find(p=>p.api_base===row.api_base)?.name||'地址未批准')));if(data.management)info.append(el('p','所属账号：'+row.owner_name));head.append(info,pill(labels[row.probe.state]||'尚未测试',row.probe.state==='connected'?'good':'warn'));
   const footer=el('div');footer.className='managed-model-footer';footer.append(el('span','密钥 '+row.masked_key));const actions=el('div');actions.className='mg-actions';
   actions.append(button('查看与管理',()=>{viewed=row.id;renderDetail();$('connection-detail').scrollIntoView({block:'nearest'});}),button('编辑连接',()=>edit(row)));footer.append(actions);card.append(head,el('p',row.api_base),footer);list.append(card);
  }
  renderDetail();return data;
}
function renderDetail(){
 const pane=$('connection-detail');pane.hidden=!editor.hidden||!connections.length;pane.replaceChildren();if(pane.hidden)return;
 const row=connections.find(x=>x.id===viewed);
 if(!row)return;
 const provider=providers.find(p=>p.api_base===row.api_base);
 pane.append(el('h2',row.name),el('p','供应方：'+(provider?.name||'地址未批准')),el('p',row.api_base),el('p','模型：'+row.model),el('p','密钥：'+row.masked_key),el('p',describe(row.probe)));
 if(row.owner_name)pane.append(el('p','所属账号：'+row.owner_name));
 if(row.default)pane.append(pill(row.owned===false?'该账号默认连接':'本人默认连接','good'));
 const actions=el('div');actions.className='mg-actions';
 const change=async(action,text)=>{
   await call('/connections/'+row.id+'/'+action,{expected_revision:row.revision});
   await refresh();const actual=connections.find(x=>x.id===row.id);
   if(action==='revoke'?!!actual:!actual||action==='default'&&!actual.default)throw Error('操作结果尚未核对，请刷新。');
   note(text);
 };
 const test=button('测试连接',async()=>{note('正在测试 '+row.name+'…');await change('probe','已读回测试结果。');});
 const makeDefault=button(row.owned===false?'设为该账号默认':'设为默认',()=>change('default',row.owned===false?'已设为该账号默认连接。':'已设为本人默认连接。'));
 test.disabled=!provider;makeDefault.disabled=!provider||row.default||row.probe.state!=='connected';
 actions.append(test,makeDefault,button('编辑 / 轮换密钥',()=>edit(row)),button('撤销连接',async()=>{if(!confirm('撤销此连接并清除保存的密钥？'))return;await change('revoke','连接已撤销。');if(selected?.id===row.id)close();}));pane.append(actions);
}

$('refresh').onclick=()=>run(async()=>{await refresh();note('已刷新连接。');},$('refresh'));
$('new').onclick=()=>edit(null);$('cancel').onclick=()=>{if(!draft.dirty||confirm('放弃尚未保存的修改？'))close();};
form.oninput=()=>{$('draft-result').textContent='';};
$('test-draft').onclick=()=>run(async()=>{
  if(!form.reportValidity())return;
  const data=payload();
  if(!data.api_key){$('draft-result').textContent='请填入密钥后测试草稿，或在列表测试已保存的连接。';return;}
  $('draft-result').textContent='正在测试…';
  try{
    const result=await call('/probe',data);
    if(!editor.hidden&&JSON.stringify(payload())===JSON.stringify(data))
      $('draft-result').textContent=describe(result)+' · 草稿未保存';
  }
  catch(error){$('draft-result').textContent=error.message;throw error;}
},$('test-draft'));
form.onsubmit=event=>{
  event.preventDefault();
  run(async()=>{
    if(needsReview)throw Error('请先读取最新配置并比较，再确认保留草稿继续编辑。');
    const data=payload();
    if(selected)data.expected_revision=selected.revision;
    const saved=await call(selected?'/connections/'+selected.id:'/connections',data,selected?'PUT':'POST');
    selected=saved;viewed=saved.id;await refresh();const actual=connections.find(x=>x.id===saved.id);
    if(!actual||actual.revision!==saved.revision||actual.name!==saved.name||actual.model!==saved.model||actual.api_base!==saved.api_base)throw Error('保存后配置已有变化，草稿保留，请刷新核对。');
    close();note('配置已保存并重新读回。请测试连接后设为默认。');
  },event.submitter);
};
run(async()=>{await refresh();note('');const recovered=takeDraft('models');if(recovered){const row=connections.find(x=>x.id===recovered.id);edit(row);keys.name.value=recovered.name||'';keys.model.value=recovered.model||'';keys.api_base.value=recovered.api_base||'';draft.changed();note('已恢复重登前的非敏感草稿，请重新填写密钥并核对后保存。');if(recovered.id&&(!row||row.revision!==recovered.revision)){if(!row)selected={id:recovered.id,revision:recovered.revision};showConflict();}}});
"""
