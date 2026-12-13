"""Account and browser sessions for the standalone developer role."""
import sqlite3
from pydantic import BaseModel, ConfigDict, Field

from fastapi import Depends, Header, HTTPException
from fastapi.responses import HTMLResponse, JSONResponse, Response

ROOT = '/api/v1/platform-permissions'

class Create(BaseModel):
    model_config=ConfigDict(extra='forbid')
    username:str=Field(min_length=3,max_length=64,pattern=r'^[a-zA-Z0-9_.-]+$')
    name:str=Field(min_length=1,max_length=100)
    password:str=Field(min_length=12,max_length=128)

class Expected(BaseModel):
    model_config=ConfigDict(extra='forbid')
    expected_revision:str=Field(pattern=r'^[0-9a-f]{64}$')

class Reset(Expected):
    password:str=Field(min_length=12,max_length=128)


def mount_team_accounts(app, identity, store, access, read_tasks, *, headers):
    from app.auth import effective_account_permissions
    import hashlib
    import json

    path=ROOT+'/team-accounts'
    manage={'platform:admin','account:manage','account:manage_tenant'}
    def manager(account=Depends(identity.get_current_account)):
        rights=set(account.get('permissions',()))
        if not rights.intersection(manage):
            raise HTTPException(403,'需要本平台已有的账号维护权限')
        return account

    def public(row):
        editable=set(effective_account_permissions(store,row))=={'task:manage'}
        federation = getattr(identity,'rp',None)
        if editable and federation and federation.requires_federation(row['id']):
            editable = False
        return {**{k:row[k] for k in ('id','username','name','status')},'editable':editable}

    def revision(row):
        # The store's salted password hash and full row stay server-side.
        return hashlib.sha256(json.dumps(row,sort_keys=True,ensure_ascii=False,default=str).encode()).hexdigest()

    def target(identifier,actor):
        row=store.get_account(identifier)
        if (not row or row['tenant_id']!=actor['tenant_id'] or row['id']==actor['account_id']
                or not public(row)['editable']):
            raise HTTPException(404,'账号不存在或不在本页维护范围')
        return row

    def impact(row,actor):
        grants=access.own_grants({'tenant_id':row['tenant_id'],'account_id':row['id']},'fde-platform') if row['status']=='active' else []
        devices={g['id'] for g in grants if g['kind']=='client' and g['state']=='approved'}
        children=sum(g['kind']=='conversation' and g['state']=='approved' and g['parent_id'] in devices for g in grants)
        tasks=None
        try:
            seen=set()
            for page in range(1,51):
                data=read_tasks(actor,{'action':'list','state':'进行中','page':page,'page_size':100,'rules_view':'reference'})
                for t in data['tasks']:
                    if t.get('owner')==row['id']:seen.add(t['id'])
                if page*data['page_size']>=data['total']:
                    tasks=len(seen);break
        except (KeyError,TypeError,ValueError,PermissionError,RuntimeError):
            pass
        return {'devices':len(devices),'conversations':children,'active_tasks':tasks}

    def detail(row,actor):
        return {**public(row),'revision':revision(row),'impact':impact(row,actor)}

    @app.get(path)
    def index(actor=Depends(manager)):
        return JSONResponse({'items':[public(a) for a in store.list_accounts(actor['tenant_id'])]},headers=headers)

    @app.get(path+'/{identifier}')
    def get(identifier:str,actor=Depends(manager)):
        return JSONResponse(detail(target(identifier,actor),actor),headers=headers)

    @app.post(path,status_code=201)
    def create(body:Create,actor=Depends(manager)):
        if not body.name.strip():raise HTTPException(422,'请输入姓名')
        try:
            row=store.create_account_audited(actor['tenant_id'],body.username.lower(),body.name.strip(),
                password=body.password,permissions=['task:manage'],actor=actor)
        except sqlite3.IntegrityError:raise HTTPException(409,'账号不可用，请换一个用户名') from None
        except (OSError,sqlite3.Error):raise HTTPException(503,'暂未确认保存；请先刷新团队账号') from None
        return JSONResponse({**public(row),'revision':revision(row)},status_code=201,headers=headers)

    def change(identifier,expected,actor,changes):
        row=target(identifier,actor)
        if revision(row)!=expected:
            raise HTTPException(409,'账号已变化，请重新查看后重试')
        if row['status']!='active':
            raise HTTPException(409,'账号已停用')
        try:updated=store.update_account_audited(identifier,changes,actor=actor,expected=row)
        except ValueError as error:
            if str(error)!='security_change_conflict':raise
            raise HTTPException(409,'账号已变化，请重新查看后重试') from None
        except (OSError,sqlite3.Error):raise HTTPException(503,'暂未确认保存；请先刷新团队账号') from None
        return JSONResponse({**public(updated),'revision':revision(updated)},headers=headers)

    @app.post(path+'/{identifier}/reset-password')
    def reset(identifier:str,body:Reset,actor=Depends(manager)):
        return change(identifier,body.expected_revision,actor,{'password':body.password})

    @app.post(path+'/{identifier}/disable')
    def disable(identifier:str,body:Expected,actor=Depends(manager)):
        return change(identifier,body.expected_revision,actor,{'status':'disabled'})


def mount_permissions(app, identity, store, *, headers):
    def developer(account=Depends(identity.get_current_account),
                  authorization: str | None = Header(default=None)):
        if 'task:manage' not in account.get('permissions', []):
            raise HTTPException(403, '需要独立平台开发者权限')
        return account, authorization[7:].strip()

    def overview(account, token):
        from app.auth import ALL_PERMISSIONS
        federation = getattr(identity, 'rp', None)
        central = bool(federation and federation.requires_federation(account['account_id']))
        try:
            sessions = store.account_session_overview(account['account_id'], token)
        except sqlite3.Error:
            raise HTTPException(503, '暂时无法查看登录会话，请稍后重试') from None
        if sessions is None:
            raise HTTPException(401, '登录已失效，请重新登录')
        return {
            'account': {'username': account['username'], 'name': account['name'],
                        'role': ('超级管理员' if set(ALL_PERMISSIONS).issubset(account.get('permissions',())) else '运维管理员' if 'platform:admin' in account.get('permissions',()) else '开发者'), 'status': 'active',
                        'can_manage_team': not central and bool(set(account.get('permissions', ())).intersection({'platform:admin','account:manage','account:manage_tenant'})),
                        'can_create_team': not (federation and federation.available),
                        **({'member_center':federation.config()['issuer']+'/?dsh_mode=admin&dsh_view=user&dsh_entry=user'}
                           if central and 'platform:admin' in account.get('permissions', ()) else {})},
            'sessions': sessions,
        }

    @app.get(ROOT)
    def get_permissions(auth=Depends(developer)):
        return JSONResponse(overview(*auth), headers=headers)

    @app.post(ROOT+'/sessions/revoke-others')
    def revoke_others(auth=Depends(developer)):
        account, token = auth
        try:
            count = store.revoke_other_account_sessions(account['account_id'], token)
        except sqlite3.Error:
            raise HTTPException(503, '退出未能持久化，请稍后重试') from None
        if count is None:
            raise HTTPException(401, '登录已失效，请重新登录')
        return JSONResponse({**overview(account, token), 'revoked': count}, headers=headers)

    @app.get('/workspace-content/permissions')
    def permissions_page():
        return HTMLResponse(PAGE, headers=headers)

    @app.get('/platform-permissions.js')
    def permissions_script():
        return Response(SCRIPT, media_type='application/javascript', headers=headers)


PAGE = r'''<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>账号与会话 · Moss FDE</title><link rel="stylesheet" href="/workspace.css">
<body class="access"><header class="access-intro"><span class="mg-eyebrow">平台管理</span><h1>账号与会话</h1><p>网页登录、开发工具接入分开管理，退出网页不会撤销设备。</p></header><div id="account-tabs"></div>
<p id="status" role="status">正在读取账号和会话…</p>
<div id="details" hidden>
<section aria-labelledby="account-heading"><h2 id="account-heading">本人账号</h2>
<p id="account"></p><p id="account-state"></p><a id="member-center" target="_top" hidden>在 APP 管理成员</a>
<p>工作区按团队协作；超级管理员统一管理平台配置，个人登录会话与开发工具接入分别管理。</p></section>
<section aria-labelledby="sessions-heading"><h2 id="sessions-heading">网页登录会话</h2>
<p id="current"></p><p id="other-count"></p><div id="others"></div>
<button id="refresh" type="button">刷新</button>
<button id="revoke" type="button">退出其他会话</button>
<button id="logout" type="button">退出当前会话</button></section>
<p>管理工具凭据，请打开<a href="/workspace/access" target="_top">平台接入</a>。</p></div>
<section id="team" hidden aria-labelledby="team-heading">
<h2 id="team-heading">团队账号</h2><p>只维护本空间普通开发者。退出网页会话不影响设备；停用账号会同时停止网页和工具访问，原任务保留。</p>
<button id="team-refresh" type="button">刷新团队账号</button><div id="team-list"></div>
<details id="team-create"><summary>开通独立账号</summary><form id="team-form" autocomplete="off">
<label for="team-user">用户名</label><input id="team-user" pattern="[a-zA-Z0-9_.\-]+" minlength="3" maxlength="64" required>
<label for="team-name">姓名</label><input id="team-name" maxlength="100" required>
<label for="team-password">初始密码</label><input id="team-password" type="password" minlength="12" maxlength="128" required autocomplete="new-password">
<button type="submit">开通账号</button></form></details><section id="team-inspect" hidden></section>
<p id="team-status" role="status"></p></section>
<script type="module" src="/platform-permissions.js"></script></body></html>'''

SCRIPT = r"""
import {table,pill,tabs,returnLink,protectDraft} from "/management-ui/common.js";
let accountTabs=null;const teamDraft=protectDraft(document.getElementById("team-form"));
const back=returnLink();if(back)document.querySelector("header").append(back);
const $=id=>document.getElementById(id), token=localStorage.getItem('dsh_token');
const root='/api/v1/platform-permissions';
function login(){
  if(localStorage.getItem('dsh_token')===token){
    localStorage.removeItem('dsh_token');localStorage.removeItem('dsh_account');
  }
  window.top.location.replace('/login?return_to=/workspace/permissions');
}
async function call(path, method='GET', body){
  if(!token){login();throw Error('请重新登录');}
  const r=await fetch(path,{method,headers:{Authorization:'Bearer '+token,...(body?{'Content-Type':'application/json'}:{})},body:body?JSON.stringify(body):undefined,signal:AbortSignal.timeout(10000)});
  if(r.status===401){login();throw Error('请重新登录');}
  const data=await r.json();
  if(!r.ok)throw Error(typeof data.detail==='string'?data.detail:'暂时无法读取会话');
  return data;
}
function render({account,sessions}){
  $('team-create').hidden=!account.can_create_team;
  const members=$('member-center');
  members.hidden=!account.member_center;
  if(account.member_center)members.href=account.member_center;
  $('account').textContent=account.name&&account.name!==account.username?account.name+'（'+account.username+'）':account.username;
  $('account-state').textContent='角色：'+(account.role||'开发者')+' · 状态：'+(account.status==='active'?'正常':account.status||'未取得');
  const time=value=>new Date(value).toLocaleString();
  const describe=item=>'登录 '+time(item.created_at)+' · 到期 '+time(item.expires_at);
  $('current').textContent='当前会话：'+describe(sessions.current);
  $('other-count').textContent=sessions.other_count?'其他会话：'+sessions.other_count+' 个'+
    (sessions.other_count>sessions.others.length?'（显示最近 '+sessions.others.length+' 个）':''):'没有其他会话。';
  $('others').replaceChildren(table(['会话','登录时间','有效期至'],sessions.others.map((item,index)=>['其他会话 '+(index+1),time(item.created_at),time(item.expires_at)])));
  $('revoke').disabled=!sessions.other_count;
  if(!accountTabs){const items=[{id:'mine',label:'本人账号与会话',panel:$('details')}];if(account.can_manage_team)items.push({id:'team',label:'团队账号',panel:$('team')});accountTabs=tabs($('account-tabs'),items);}else accountTabs.select(accountTabs.current);
  if(!account.can_manage_team)$('team').hidden=true;
  if(account.can_manage_team&&!teamLoaded)void teamRun(loadTeam);
}
let busy=false;
async function run(work){
  if(busy)return;busy=true;
  $('status').setAttribute('role','status');
  try{await work();}
  catch(e){$('status').setAttribute('role','alert');$('status').textContent=e.message||'请求未完成，请重试';}
  finally{busy=false;}
}
async function refresh(){render(await call(root));$('status').textContent='';}
$('refresh').onclick=()=>run(refresh);
$('revoke').onclick=()=>run(async()=>{
  if(!window.confirm('退出本人在其他浏览器中的会话？当前会话会保留。'))return;
  const result=await call(root+'/sessions/revoke-others','POST');
  render(result);$('status').textContent='其他会话已退出。';
});
$('logout').onclick=()=>run(async()=>{
  if(!window.confirm('退出当前登录会话？'))return;
  const result=await call('/auth/logout','POST');
  if(result.logout_url){localStorage.removeItem('dsh_token');localStorage.removeItem('dsh_account');window.top.location.assign(result.logout_url);return;}
  login();
});
let teamBusy=false, teamLoaded=false;
const team=root+'/team-accounts';
const createNode=(tag,text)=>{const x=document.createElement(tag);x.textContent=text;return x};
const teamButton=(label,action)=>{const b=createNode('button',label);b.type='button';b.onclick=()=>teamRun(action);return b;};
function teamNote(text,error=false){$('team-status').setAttribute('role',error?'alert':'status');$('team-status').textContent=text;}
async function teamRun(work){
 if(teamBusy)return;teamBusy=true;
 try{await work()}catch(e){teamNote(e.name==='TimeoutError'?'结果未知，请先刷新后再操作。':e.message,true)}
 finally{teamBusy=false}
}
async function loadTeam(){
 const result=await call(team);teamLoaded=true;
 $('team-list').replaceChildren(table(['账号','姓名','状态','操作'],result.items.map(row=>[
 row.username,row.name,pill(row.status==='active'?'可登录':'已停用',row.status==='active'?'good':''),
 row.editable?teamButton('查看详情',()=>inspect(row.id)):createNode('span','既有运维账号')])));

}
async function inspect(id){
 const path=team+'/'+encodeURIComponent(id);
 const row=await call(path);
 const pane=$('team-inspect');pane.hidden=false;
 const counts=row.impact;
 pane.replaceChildren(createNode('h3',row.name+' · '+row.username),createNode('p','状态：'+(row.status==='active'?'可登录':'已停用')),
  createNode('p','设备 '+counts.devices+' 台、有效对话 '+counts.conversations+' 个；在办任务 '+(counts.active_tasks??'暂未确认')+'。停用不转交或删除任务。'));
 if(row.status!=='active')return;
 const label=createNode('label','新密码 '), secret=document.createElement('input');
 secret.type='password';secret.autocomplete='new-password';secret.minLength=12;secret.maxLength=128;secret.required=true;label.append(secret);
 pane.append(label,teamButton('重置密码',async()=>{
  if(!secret.reportValidity()||!window.confirm('重置后会退出该账号原有网页登录。已有设备接入保留。继续？'))return;
  try{await call(path+'/reset-password','POST',{expected_revision:row.revision,password:secret.value});}
  finally{secret.value='';}
  await inspect(id);teamNote('密码已重置，旧网页会话已失效。');
 }),teamButton('停用账号',async()=>{
  if(!window.confirm('停用将阻止此人网页登录和开发工具使用，原在办任务保留。继续？'))return;
  await call(path+'/disable','POST',{expected_revision:row.revision});
  await loadTeam();await inspect(id);teamNote('已读回停用状态。原任务保留，请按任务台正常交接。');
 }));
}
$('team-refresh').onclick=()=>teamRun(async()=>{$('team-inspect').hidden=true;$('team-inspect').replaceChildren();await loadTeam();teamNote('已刷新团队账号。');});
$('team-form').onsubmit=e=>{e.preventDefault();void teamRun(async()=>{
 const data={username:$('team-user').value,name:$('team-name').value,password:$('team-password').value};
 try{await call(team,'POST',data);}finally{$('team-password').value='';}
 await loadTeam();$('team-form').reset();$('team-create').open=false;teamNote('账号已开通。本人登录后，从平台接入登记设备和对话。');
});};
run(refresh);
"""
