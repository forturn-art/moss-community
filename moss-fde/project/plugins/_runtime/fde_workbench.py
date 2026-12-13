"""Workbench shell for the standalone FDE host only."""
import hashlib
import json
from html import escape
from pathlib import Path
from fastapi import Depends, HTTPException
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response

BRAND_HEAD = ('<link rel="icon" type="image/png" href="/brand/moss-icon.png">'
              '<link rel="stylesheet" href="/brand/brand.css">')
BRAND = ('<span class="sz-brand" role="img" aria-label="Moss FDE">'
         '<span class="sz-brand__icon" aria-hidden="true"></span>'
         '<span class="sz-brand__word">Moss FDE</span></span>')
BRAND_FILES = {'brand.css': 'text/css', 'moss-icon.png': 'image/png'}
BRAND_ROOT = Path(__file__).resolve().with_name('brand')
CLIENT_KIT = Path(__file__).resolve().with_name('fde-client-kit.zip')
CLIENT_KIT_URL = '/downloads/fde-client-kit.zip'

TOOLS = (
    ('fde-task-management', '任务台'), ('diagnostics', 'Bug 台'),
    ('fde-testing', '测试'), ('development-assets', '开发资源'), ('resource-library', '附件与测试资料'),
    ('version-records', '版本'), ('backup', '备份与恢复'), ('security-audit','安全与审计'),
    ('fde-interaction-archive', '交互档案台'),
)
WORK_TOOLS = ('fde-task-management', 'diagnostics', 'fde-testing', 'development-assets', 'bot')
INSTALLED_WORK_TOOLS = ('fde-interaction-archive',)
PLATFORM_TOOLS = ('access', 'permissions', 'governance', 'models', 'menus')
OPS_TOOLS = ('security-audit','backup')
TITLES = {**dict(TOOLS), 'access':'平台接入', 'bot':'自开发 Bot', 'governance':'插件治理',
          'permissions':'账号与会话', 'models':'模型接入', 'menus':'菜单设置'}
MANAGEMENT_ROOT = Path(__file__).resolve().with_name('fde-management-ui')
MANAGEMENT_FILES = {'common.js','management.css','model-management.css','menus.js','access.js'}

ICONS = {
    'menus':'M4 6h16M4 12h16M4 18h16',
    'fde-task-management':'M9 6h11M9 12h11M9 18h11M4 6h.01M4 12h.01M4 18h.01',
    'diagnostics':'M8 6l2 2m6-2-2 2M4 12h4m8 0h4M5 18l3-2m8 0 3 2M12 9v10m-4-7a4 4 0 0 1 8 0v4a4 4 0 0 1-8 0z',
    'fde-testing':'M9 3h6m-5 0v6l-5 9a2 2 0 0 0 2 3h10a2 2 0 0 0 2-3l-5-9V3M8 15h8',
    'fde-interaction-archive':'M3 4h18v4H3zM5 8v12h14V8M9 12h6',
    'resource-library':'M3 7h6l2 2h10v10H3z',
    'development-assets':'M3 4h7v7H3zm11 0h7v7h-7zM3 15h7v6H3zm11 0h7v6h-7z',
    'bot':'M5 9h14v11H5zM12 4v5M9 14h.01M15 14h.01M2 13v3m20-3v3',
    'access':'M8 12a4 4 0 0 1 4-4h3m1 4a4 4 0 0 1-4 4H9M7 12H6a4 4 0 1 0 0 8h3m6-16h3a4 4 0 1 1 0 8h-1',
    'governance':'M4 4h6v6H4zm10 0h6v6h-6zM4 14h6v6H4zm10 0h6v6h-6z',
    'permissions':'M12 22c4-2 7-5 7-10V5l-7-3-7 3v7c0 5 3 8 7 10zM9 12l2 2 4-4',
    'models':'M3 12h4l3-6 4 12 3-6h4',
    'backup':'M4 8h16v12H4zM3 4h18v4H3zM9 12h6',
    'security-audit':'M12 22c4-2 7-5 7-10V5l-7-3-7 3v7c0 5 3 8 7 10zM9 12l2 2 4-4',
}

MENU_SECTIONS = (('workspace', WORK_TOOLS + INSTALLED_WORK_TOOLS), ('platform', PLATFORM_TOOLS))
PROTECTED_NAVIGATION = frozenset({'fde-task-management', 'access', 'governance'})


def navigation_catalog(ready):
    ready = set(ready)
    if 'governance' in ready:
        ready.add('menus')
    rows = [{'id':key,'side':'front','section':section,'label':TITLES[key],
             'protected':key in PROTECTED_NAVIGATION,
             'binding':{'kind':'builtin','target':key}}
            for section, keys in MENU_SECTIONS for key in keys if key in ready]
    revision = hashlib.sha256(json.dumps(rows, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
    return {'catalog':rows,'catalog_revision':revision}


def _nav_entry(key, current, ready, internal, managed):
    title = escape(TITLES[key])
    icon = (f'<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" '
            f'stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="{ICONS[key]}"/></svg>')
    label = f'{icon}<span class="nav-label">{title}</span>'
    if key not in ready and key not in internal:
        return f'<li data-nav-id="{key}"><span class="nav-entry unavailable">{label}<small>待接入</small></span></li>'
    selected = ' aria-current="page"' if key == current else ''
    plugin = f' data-plugin="{key}"' if key in managed else ''
    return f'<li data-nav-id="{key}"><a class="nav-entry" href="/workspace/{key}"{plugin}{selected}>{label}</a></li>'


HEADERS = {
    'Cache-Control': 'no-store', 'X-Content-Type-Options': 'nosniff',
    'Content-Security-Policy': "default-src 'self'; frame-src 'self'; frame-ancestors 'self'",
}
STYLE = """
:root{color-scheme:light;font:14px/1.55 system-ui,sans-serif;--bg:#f6f8fc;--panel:#fff;--text:#1b263b;--quiet:#59667c;--line:#e1e7f0;--selected:#eaf0ff;--accent:#2853a7}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--text);min-height:100dvh}
button{font:inherit;color:inherit;padding:7px 12px;border:1px solid var(--line);background:var(--panel);border-radius:8px;cursor:pointer}button:disabled{opacity:.55;cursor:default}
.layout{display:grid;grid-template-columns:218px minmax(0,1fr);height:100dvh}
.layout main{display:flex;flex-direction:column;min-width:0;min-height:0}
.layout iframe{display:block;width:100%;height:100%;border:0;background:var(--panel)}
.sidebar{background:#fbfcff;border-right:1px solid var(--line);padding:0 12px 12px;overflow:auto}
.sidebar-head{min-height:66px;display:flex;align-items:center;justify-content:space-between;gap:10px;padding:0 8px}
.sidebar .sz-brand{--sz-h:23px;--ink:var(--text)}
nav h2{margin:12px 10px 5px;font-size:12px;font-weight:650;color:var(--quiet)}
nav ul{list-style:none;margin:0 0 17px;padding:0;display:grid;gap:3px}
.nav-entry{display:flex;align-items:center;gap:10px;min-height:40px;padding:7px 10px;border-radius:8px;color:inherit;text-decoration:none}
.nav-entry svg{width:18px;height:18px;flex:0 0 18px;color:#596e94}.nav-label{flex:1;min-width:0}
a.nav-entry:hover{background:#edf1f8}a.nav-entry[aria-current="page"]{background:var(--selected);color:var(--accent);font-weight:650}
a.nav-entry[aria-current="page"] svg{color:inherit}.unavailable{color:var(--quiet)}nav small{white-space:nowrap;font-size:11px}
:focus-visible{outline:2px solid var(--accent);outline-offset:2px}#menu,[hidden]{display:none!important}#notice{margin:0;padding:24px}
#model-hint{padding:10px 16px;background:var(--selected);line-height:1.6}#model-hint a,#model-hint button{margin-inline-start:8px}
.access{max-width:1120px;margin:auto;padding:30px 32px;background:var(--bg)}
.access section,.access article{margin:0 0 16px;padding:19px 20px;background:var(--panel);border:1px solid var(--line);border-radius:12px}
.access-intro{margin-bottom:20px}.access-intro p{margin:4px 0;color:var(--quiet)}
.access-heading-row{display:flex;align-items:start;justify-content:space-between;gap:12px}
.access-shortcut{display:inline-block;color:var(--accent);font-weight:600;text-underline-offset:3px;white-space:nowrap}
.access-grid{display:grid;grid-template-columns:minmax(0,5fr) minmax(0,7fr);align-items:start;gap:16px}
.access-grid>section{min-width:0}
.access h1,.access h2,.access h3{margin:0 0 8px}.access label{display:block;margin:8px 0}
.access h1{font-size:25px;letter-spacing:-.02em}.access h2{font-size:16px}
.access input,.access select,.access textarea{font:inherit;color:inherit;background:var(--panel);border:1px solid var(--line);border-radius:6px;padding:7px;max-width:100%}
.access textarea{width:100%;min-height:140px;resize:vertical}.access input{margin-inline:8px}
.access #clients,.access .conversations{list-style:none;padding:0}.access li{margin:7px 0;overflow-wrap:anywhere}
.access button{margin:4px 8px 4px 0}.access .muted{color:var(--quiet)}.access [role=alert]{font-weight:600}
#bind>input,#bind>select{display:block;width:100%;margin:0 0 12px}#invite{margin-top:6px;background:var(--accent);border-color:var(--accent);color:white}
@media(max-width:760px){.access-grid{grid-template-columns:minmax(0,1fr)}.access{padding:22px 20px}}
@media(max-width:680px){.layout{grid-template-columns:minmax(0,1fr);grid-template-rows:auto minmax(0,1fr)}
.sidebar{border-right:0;border-bottom:1px solid var(--line);padding:0 10px;max-height:52dvh}
.sidebar-head{min-height:54px;padding:0 4px}#menu{display:inline-block!important}
nav[data-open="false"]{display:none}nav ul{grid-template-columns:repeat(2,minmax(0,1fr));margin-bottom:10px}.access{padding:16px 12px}}
"""
SCRIPT = """
const menu = document.querySelector('#menu'), nav = document.querySelector('nav');
function show(open){ nav.dataset.open=String(open); menu.setAttribute('aria-expanded',String(open)); }
menu.addEventListener('click',()=>show(nav.dataset.open!=='true'));
document.addEventListener('keydown',event=>{
  if(event.key==='Escape' && nav.dataset.open==='true'){ show(false); menu.focus(); }
});
const frame = document.querySelector('iframe'), notice = document.querySelector('#notice');
const originalNav=new Map([...nav.querySelectorAll('[data-nav-id]')].map(n=>[n.dataset.navId,n.cloneNode(true)]));
window.addEventListener('message',async event=>{if(event.origin!==location.origin||event.source!==frame.contentWindow||event.data?.type!=='fde-navigation-changed')return;const revision=await loadNavigation(localStorage.getItem('dsh_token'));event.source.postMessage({type:'fde-navigation-applied',requestId:event.data.requestId,revision},location.origin);});
function login(){
  const reply=location.pathname==='/workspace/diagnostics'&&location.search===''&&/^#reply=[0-9a-f-]{32,36}[.][0-9a-f-]{32,36}$/.test(location.hash)?location.hash:'';
  location.replace('/login?return_to='+encodeURIComponent(location.pathname+location.search+reply));
}
async function loadNavigation(token){
  try{
    const response=await fetch('/api/v1/platform-navigation',{
      headers:{Authorization:'Bearer '+token},signal:AbortSignal.timeout(1500)});
    if(!response.ok)return null;
    const value=await response.json();
    if(value.source==='menu-management'){
    const items=new Map([...originalNav].map(([id,n])=>[id,n.cloneNode(true)]));
    const sections=value.groups.map(group=>{
      const title=document.createElement('h2'), list=document.createElement('ul');
      title.textContent=group.label;
      for(const row of group.entries){
        const item=items.get(row.id);
        if(!item)continue;
        const link=item.querySelector('a');if(link){link.removeAttribute('aria-current');if(row.id===frame.dataset.tool)link.setAttribute('aria-current','page');}
        item.querySelector('.nav-label').textContent=row.id==='permissions'&&row.label==='权限管理'?'账号与会话':row.label;
        list.append(item);
      }
      return [title,list];
    });
    nav.replaceChildren(...sections.flat());
    nav.dataset.source=value.source;
    }
    if(Array.isArray(value.operations)&&value.operations.length){
      const title=document.createElement('h2'),list=document.createElement('ul');
      title.textContent='运维';
      for(const item of value.operations){
        if(!['backup','security-audit'].includes(item.id))continue;
        const li=document.createElement('li'),a=document.createElement('a'), label=document.createElement('span');
        li.dataset.navId=item.id; a.className='nav-entry'; a.href='/workspace/'+item.id;
        if(frame.dataset.tool===item.id)a.setAttribute('aria-current','page');
        const ns='http://www.w3.org/2000/svg', svg=document.createElementNS(ns,'svg'), path=document.createElementNS(ns,'path');
        for(const [name,value] of Object.entries({viewBox:'0 0 24 24',fill:'none',stroke:'currentColor','stroke-width':'1.7','aria-hidden':'true'}))svg.setAttribute(name,value);
        path.setAttribute('d',item.icon);svg.append(path);
        label.className='nav-label';label.textContent=item.label;a.append(svg,label);li.append(a);list.append(li);
      }
      nav.querySelectorAll('[data-ops]').forEach(n=>n.remove());title.dataset.ops='true';list.dataset.ops='true';
      if(list.childElementCount)nav.append(title,list);
    }
    return value.source==='menu-management'?value.revision:null;
  }catch{return null;}
}
const modelHint=document.querySelector('#model-hint');
async function firstModelHint(account, token, current){
  if(!account.account_id || !account.tenant_id)return;
  const key='fde-model-hint:'+JSON.stringify([account.tenant_id,account.account_id]);
  if(localStorage.getItem(key))return;
  const canConfigure=account.permissions?.includes('task:manage');
  let message='配置模型需要开发者权限，请联系本台管理员。日常任务可继续办理。';
  if(canConfigure){
    const response=await fetch('/api/v1/platform-models',{headers:{Authorization:'Bearer '+token},signal:AbortSignal.timeout(2500)});
    if(!response.ok)return;
    const data=await response.json();
    if(data.connections.some(row=>row.owned && row.probe?.state==='connected'))return;
    message=data.providers.length?'运行模型用例前，请在模型接入中配置并测试本人的连接。':
      '本台尚未开放模型供应方，请联系部署维护人配置批准地址。日常任务可继续办理。';
  }
  if(!current())return;
  modelHint.querySelector('span').textContent=message;
  modelHint.querySelector('a').hidden=!canConfigure;
  modelHint.querySelector('button').onclick=()=>{modelHint.hidden=true;localStorage.setItem(key,'1');};
  modelHint.hidden=false;
}
let navigationGeneration=0;
async function openTool(){
  const generation=++navigationGeneration,tool=frame.dataset.tool;
  const current=()=>generation===navigationGeneration;
  modelHint.hidden=true;
  const token=localStorage.getItem('dsh_token');
  if(!token){login();return;}
  try{
    const response=await fetch('/auth/me',{headers:{Authorization:'Bearer '+token}});
    if(!current())return;
    if(response.status===401 || response.status===403){ login();return; }
    if(!response.ok)throw Error();
    const account=await response.json();
    if(!current())return;
    if(['backup','security-audit'].includes(frame.dataset.tool)){
      if(!account.permissions?.includes('platform:admin')){
        notice.textContent='此页面由本台运维账号管理。';
        void loadNavigation(token);
        return;
      }
    }
    if(frame.dataset.governance==='on'){
      try{
        const menu=await fetch('/api/v1/platform-governance/menu',{headers:{Authorization:'Bearer '+token},signal:AbortSignal.timeout(2200)});
        if(!current())return;
        if(menu.ok){
          const {disabled}=await menu.json();
          for(const entry of nav.querySelectorAll('[data-plugin]')){
            if(!disabled.includes(entry.dataset.plugin))continue;
            const item=document.createElement('span'), state=document.createElement('small');
            item.className='nav-entry unavailable';item.setAttribute('aria-disabled','true');
            item.append(...entry.childNodes);state.textContent='已停用';item.append(state);entry.replaceWith(item);
          }
          for(const item of nav.querySelectorAll('[data-nav-id]'))originalNav.set(item.dataset.navId,item.cloneNode(true));
          if(disabled.includes(frame.dataset.tool)){
            notice.textContent='此工具已停用。可在插件治理中查看状态或重新启用。';return;
          }
        }
      }catch{}
    }
    const destination=new URL(frame.dataset.src,location.origin);
    if(frame.dataset.tool==='development-assets'){
      const targets=new URLSearchParams(location.search).getAll('interface_id');
      if(targets.length)destination.searchParams.set('interface_id',targets.length===1&&targets[0].length<=200?targets[0]:'');
    }
    if(!current())return;
    frame.contentWindow.location.replace(destination.href); frame.hidden=false; notice.hidden=true;
    if(['fde-task-management','fde-testing'].includes(tool) && frame.dataset.governance==='on')void firstModelHint(account,token,current).catch(()=>{});
    if(!nav.dataset.source)void loadNavigation(token);
  }catch{ notice.textContent='暂时无法连接 Moss FDE，请刷新后重试。'; }
}
function selectTool(url,push=true){
 const id=url.pathname.slice('/workspace/'.length),entry=nav.querySelector('[data-nav-id="'+CSS.escape(id)+'"] a');
 if(!entry)return false;
 frame.dataset.tool=id;
 frame.dataset.src=['access','permissions','governance','models','menus','bot'].includes(id)?'/workspace-content/'+id:'/api/v1/hosted-plugins/'+id+'/page';
 const generation=navigationGeneration+1;
 const loaded=()=>{
  frame.removeEventListener('load',loaded);
  if(navigationGeneration!==generation)return;
  for(const a of nav.querySelectorAll('a[aria-current]'))a.removeAttribute('aria-current');
  entry.setAttribute('aria-current','page');
  const title=entry.querySelector('.nav-label')?.textContent||entry.textContent;
  document.title=title+' · Moss FDE';frame.title=title;document.querySelector('main').setAttribute('aria-label',title);
  if(push)history.pushState(null,'',url.pathname+url.search+url.hash);
 };
 frame.addEventListener('load',loaded);
 show(false);void openTool();return true;
}
nav.addEventListener('click',event=>{
 const a=event.target.closest('a');if(!a||event.button!==0||event.ctrlKey||event.metaKey||event.shiftKey||event.altKey)return;
 const url=new URL(a.href);if(url.origin!==location.origin||!url.pathname.startsWith('/workspace/'))return;
 if(url.href===location.href){event.preventDefault();return;}
 event.preventDefault();selectTool(url);
});
window.addEventListener('popstate',()=>{if(!selectTool(new URL(location.href),false))location.reload();});
openTool();
"""


def mount_workbench(app, approved, *, bot_enabled=False, asset_registered=None,
                    account_for_request=None, effective_menu=None, audit_registered=None, registered_tools=None):
    initial_tools = {key for key, _ in TOOLS if key in approved}
    routes = [f'/workspace/{key}' for key, _ in TOOLS if key in initial_tools]
    if not routes:
        raise ValueError('standalone_workbench_requires_tool')

    @app.get('/brand/{name}')
    def brand_asset(name: str):
        if name not in BRAND_FILES:
            raise HTTPException(404)
        return FileResponse(BRAND_ROOT/name,media_type=BRAND_FILES[name],
                            headers={'X-Content-Type-Options':'nosniff'})

    @app.get('/management-ui/{name}')
    def management_asset(name: str):
        if name not in MANAGEMENT_FILES:
            raise HTTPException(404)
        return FileResponse(MANAGEMENT_ROOT/name,media_type='text/css' if name.endswith('.css') else 'application/javascript',headers=HEADERS)

    @app.get('/workspace-content/menus')
    def menus_page():
        if not bot_enabled:
            raise HTTPException(404)
        return HTMLResponse((MANAGEMENT_ROOT/'menus.html').read_text(),headers=HEADERS)

    routes.append('/workspace/access')
    if registered_tools is not None:
        routes.extend('/workspace/'+key for key in INSTALLED_WORK_TOOLS if key not in initial_tools)
    if asset_registered is not None and 'development-assets' not in initial_tools:
        routes.append('/workspace/development-assets')
    if bot_enabled:
        routes.append('/workspace/bot')
        routes.append('/workspace/governance')
        routes.append('/workspace/permissions')
        routes.append('/workspace/models')
        routes.append('/workspace/menus')

    if account_for_request is not None:
        @app.get('/api/v1/platform-navigation')
        def effective_navigation(account=Depends(account_for_request)):
            if 'task:manage' not in account.get('permissions',[]):
                raise HTTPException(403,'需要独立平台开发者权限')
            value=effective_menu(account) if effective_menu is not None else None
            projection=value or {'source':'built-in'}
            if bot_enabled and 'platform:admin' in account.get('permissions',[]):
                ready=set(initial_tools)
                if audit_registered is not None and audit_registered():
                    ready.add('security-audit')
                projection={**projection,'operations':[
                    {'id':key,'label':TITLES[key],'icon':ICONS[key]}
                    for key in OPS_TOOLS if key in ready]}
            return JSONResponse(projection,headers=HEADERS)

    @app.get('/workspace-content/access')
    def access_page():
        html = (MANAGEMENT_ROOT/'access.html').read_text()
        return HTMLResponse(html.replace('<!-- client-kit -->',
            f'<p><a href="{CLIENT_KIT_URL}" download>下载 FDE 接入包</a> · 含命令行工具和说明，不含凭据。</p>'
            if kit_available() else ''),headers=HEADERS)

    def kit_available():
        return not CLIENT_KIT.is_symlink() and CLIENT_KIT.is_file()

    @app.get(CLIENT_KIT_URL, include_in_schema=False)
    def client_kit():
        if not kit_available():
            raise HTTPException(404)
        return FileResponse(CLIENT_KIT,media_type='application/zip',filename='fde-client-kit.zip',headers=HEADERS)

    @app.get('/platform-access.js')
    def access_script():
        return Response((MANAGEMENT_ROOT/'access.js').read_text(),media_type='application/javascript',headers=HEADERS)

    @app.get('/workspace/{tool}')
    def workspace(tool: str):
        ready = set(initial_tools)
        if registered_tools is not None:
            ready.difference_update(INSTALLED_WORK_TOOLS)
            ready.update(set(registered_tools()).intersection(INSTALLED_WORK_TOOLS))
        if audit_registered is not None and audit_registered():
            ready.add('security-audit')
        if asset_registered is not None and asset_registered():
            ready.add('development-assets')
        is_bot = bot_enabled and tool == 'bot'
        is_access = tool == 'access'
        is_governance = bot_enabled and tool == 'governance'
        is_permissions = bot_enabled and tool == 'permissions'
        is_models = bot_enabled and tool == 'models'
        internal = is_bot or is_access or is_governance or is_permissions or is_models or (bot_enabled and tool == 'menus')
        if tool not in ready and not internal:
            raise HTTPException(status_code=404)
        target = f'/workspace-content/{tool}' if internal else f'/api/v1/hosted-plugins/{tool}/page'
        internal_tools = {'access', 'bot', 'governance', 'permissions', 'models', 'menus'} if bot_enabled else {'access'}
        managed = dict(TOOLS)
        workspace_tools = WORK_TOOLS + tuple(key for key in INSTALLED_WORK_TOOLS if key in ready)
        def group(keys):
            return ''.join(_nav_entry(key, tool, ready, internal_tools, managed)
                           for key in keys if key in managed or key in internal_tools)
        title = TITLES[tool]
        return HTMLResponse(f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{escape(title)} · Moss FDE</title>{BRAND_HEAD}<link rel="stylesheet" href="/workspace.css">
<body><div class="layout"><aside class="sidebar"><div class="sidebar-head">{BRAND}<button id="menu" type="button"
aria-expanded="false" aria-controls="tools">工具菜单</button></div>
<nav id="tools" aria-label="工具导航" data-open="false"><h2>开发工作区</h2><ul>{group(workspace_tools)}</ul>
<h2>平台管理</h2><ul>{group(PLATFORM_TOOLS)}</ul></nav><div class="mg-sidebar-bottom"><a href="/workspace/permissions">账号与会话</a><small>独立开发与运维工作区</small></div></aside>
<main aria-label="{escape(title)}"><p id="notice" role="status">正在打开{escape(title)}…</p>
<aside id="model-hint" role="status" hidden><span></span> <a href="/workspace/models">模型接入</a> <button type="button">知道了</button></aside>
<iframe hidden title="{escape(title)}" data-src="{target}" data-tool="{tool}" data-governance="{'on' if bot_enabled else 'off'}"></iframe></main></div>
<script type="module" src="/workspace.js"></script></body></html>""", headers=HEADERS)

    @app.get('/workspace.css')
    def style():
        return Response(STYLE+'\n'+(MANAGEMENT_ROOT/'management.css').read_text(), media_type='text/css', headers=HEADERS)

    @app.get('/workspace.js')
    def script():
        return Response(SCRIPT, media_type='application/javascript', headers=HEADERS)

    return routes

ACCESS_SCRIPT = r"""
const token=localStorage.getItem('dsh_token');
const $=id=>document.getElementById(id);
const status=$('status'), list=$('clients'), invitation=$('invitation'), instruction=$('instruction');
const root='/api/v1/platform-access';
let draft=null, latest=[];
function login(){window.top.location.replace('/login?return_to=/workspace/access');}
function note(message,error=false){status.setAttribute('role',error?'alert':'status');status.textContent=message;}
function el(tag,text){const n=document.createElement(tag);if(text)n.textContent=text;return n;}
function action(label,run){
 const b=el('button',label);b.type='button';
 b.onclick=async()=>{b.disabled=true;try{await run();}catch(e){note(e.message,true);}finally{b.disabled=false;}};
 return b;
}
async function call(url,body){
 if(!token){login();throw Error('请登录');}
 let r;
 try{r=await fetch(url,{method:body?'POST':'GET',headers:{Authorization:'Bearer '+token,'Content-Type':'application/json'},body:body?JSON.stringify(body):undefined,signal:AbortSignal.timeout(10000)});}
 catch{throw Error('暂未收到平台结果，请先刷新接入状态。');}
 if(r.status===401){login();throw Error('请登录');}
 const data=await r.json();if(!r.ok)throw Error(typeof data.detail==='string'?data.detail:'请求未完成');return data;
}
function inviteState(){
 if(!draft)return;
 const client=latest.find(x=>x.kind==='client'&&x.state==='approved'&&x.created>=draft.created-2&&
   x.client===draft.device&&x.tool.toLowerCase()===draft.tool.toLowerCase());
 const state=$('invitation-state'), finished=client||Date.now()/1000>=draft.expires;
 state.textContent=client?(latest.some(x=>x.kind==='conversation'&&x.parent_id===client.id&&x.state==='approved')?
   '工具已接入，对话已登记。':'工具已接入；等待工具登记对话。'):
   finished?'邀请已过期。若工具尚未接入，请重新生成。':'等待工具接入。邀请有效期十分钟，可刷新确认。';
 if(finished){instruction.value='';instruction.hidden=true;$('copy').hidden=true;$('instruction-label')?.setAttribute('hidden','');}
}
function revoke(item,parent){
 return action(parent?'撤销客户端':'撤销此对话',async()=>{
  const affected=latest.filter(x=>x.kind==='conversation'&&x.parent_id===item.id&&x.state==='approved').length;
  if(!window.confirm(parent?'撤销此客户端会影响 '+affected+' 个已登记对话；历史与任务保留。继续？':'仅撤销此对话，设备及其他对话仍可用。继续？'))return;
  await call(root+'/revoke',{id:item.id});await refresh();note('撤销已确认，历史记录保留。');
 });
}
async function refresh(){
 const data=await call(root);
 latest=data.items;
 $('access-owner').textContent=data.username?'当前账号：'+data.username+' · 下方只显示本人设备。':'下方只显示本人设备。';
 const space=$('space-devices');space.hidden=data.can_view_space_devices!==true;
 if(!space.hidden&&space.open)void loadSpaceDevices();
 list.replaceChildren();
 const clients=latest.filter(x=>x.kind==='client');
 const history=el('details'), archived=el('ul');
 history.append(el('summary','已撤销或失效的设备'),archived);
 clients.sort((a,b)=>Number(b.state==='approved')-Number(a.state==='approved'));
 if(!clients.length)list.append(el('li','还没有接入的客户端。'));
 for(const item of clients){
  const li=el('li'), card=el('article');
  card.append(el('h3',item.display_name),el('p',item.tool+' · '+(item.state==='approved'?'已接入':'已撤销')));
  if(item.state==='approved'){
   const label=el('label','显示名称 '), name=el('input');name.value=item.display_name;name.maxLength=120;label.append(name);
   card.append(label,action('保存名称',async()=>{await call(root+'/rename',{id:item.id,name:name.value});await refresh();note('名称已保存。');}),revoke(item,true));
  }
  const dialogs=latest.filter(x=>x.kind==='conversation'&&x.parent_id===item.id);
  if(item.state==='approved')card.append(el('p','设备已接入。若只有当前对话报 401，请先检查该对话凭据，保留设备。'));
  const children=el('ul');children.className='conversations';
  if(!dialogs.length)children.append(el('li','工具登记当前对话后会显示在这里。'));
  for(const child of dialogs){
   const row=el('li',(child.conversation||child.client)+' · '+(child.state==='approved'?'已登记':'已撤销')+' ');
   if(child.state==='approved')row.append(revoke(child,false));children.append(row);
  }
  const detail=el('details');detail.append(el('summary','查看登记对话（'+dialogs.length+'）'),children);
  card.append(detail);li.append(card);
  (item.state==='approved'?list:archived).append(li);
 }
 if(archived.children.length){const row=el('li');row.append(history);list.append(row);}
 inviteState();
}
const select=$('tool'), custom=$('custom');
async function loadSpaceDevices(){
 const target=$('space-device-list');target.replaceChildren(el('li','正在读取本空间设备…'));
 try{
  const data=await call(root+'/space-devices');
  const rows=data.items.filter(row=>row.state==='approved');
  target.replaceChildren(...(rows.length?rows.map(row=>el('li',row.display_name+' · '+row.tool+' · '+(row.owner||'账号不可用'))):[el('li','本空间没有已接入设备。')]));
 }catch(e){target.replaceChildren(el('li',e.message));}
}
$('space-devices').ontoggle=()=>{if($('space-devices').open)void loadSpaceDevices();};
select.onchange=()=>{$('custom-label').hidden=select.value!=='其他工具';custom.required=!$('custom-label').hidden;};
$('bind').onsubmit=async event=>{
 event.preventDefault();
 const device=$('device').value.trim(), tool=custom.required?custom.value.trim():select.value;
 if(!device||!tool){note('请填写实际工具和设备名称。',true);return;}
 $('invite').disabled=true;
 try{
  const guide=await call(root+'/guide'), data=await call(root+'/invitation',{});
  draft={expires:data.expires,created:data.expires-guide.expires_in_seconds,tool,device};
  instruction.value=['请将本设备的开发工具接入 Moss FDE，使用我的独立账号。',
    '服务地址：'+guide.origin,'先从运行本工具的设备访问接入说明（无需邀请或凭据）：'+guide.origin+root+'/guide',
    '若接入说明不可达，先核对该设备到本站的网络、DNS 和 HTTPS 证书。','接入标识：'+guide.scope,
    '工具：'+tool,'设备：'+device,'一次性邀请：'+data.invitation,
    '先生成本机 0600 客户端凭据文件，再用说明中的 begin 登记工具，并以 register 登记真实对话。每条对话单独保存 0600 凭据。超时先用同一客户端凭据查询；不要打印或复用旧平台凭据。'].join('\n');
  invitation.hidden=false;instruction.hidden=false;$('instruction-label').hidden=false;$('copy').hidden=false;inviteState();
 }catch(e){note(e.message,true);}finally{$('invite').disabled=false;}
};
$('copy').onclick=async()=>{
 if(!instruction.value)return;
 try{await navigator.clipboard.writeText(instruction.value);note('接入指引已复制。');}
 catch{instruction.focus();instruction.select();note('已选中接入指引，可手动复制。');}
};
$('refresh').onclick=async()=>{try{await refresh();note('接入状态已刷新。');}catch(e){note(e.message,true);}};
window.setInterval(inviteState,1000);
refresh().catch(e=>note(e.message,true));
"""
