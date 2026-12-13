"""Standalone developer governance for approved business plugins."""
import re
from pathlib import Path
from typing import Annotated

from fastapi import Depends, HTTPException
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response
from pydantic import BaseModel, ConfigDict, Field, StrictBool
from starlette.concurrency import run_in_threadpool

from dsh_plugin_runtime.adapters import principal_from_account
from dsh_plugin_runtime.cordis_control_asgi import ApplyPreview, EntryPreview
from dsh_plugin_runtime.cordis_governance_client import CordisControlError, CORDIS_CONTROL_ERROR_STATUS
from dsh_plugin_runtime.manifest_catalog import ApprovedCatalogPackages, read_manifest_catalog

MUTABLE = frozenset({'diagnostics','fde-testing','resource-library','version-records','backup','development-assets'})
OPERATIONS = frozenset({'enable','disable','retire','restore'})
PREFIX = '/api/v1/platform-governance'


class FeedbackIntake(BaseModel):
    model_config = ConfigDict(extra='forbid')
    enabled: StrictBool


class FeedbackIntakeEdit(BaseModel):
    model_config = ConfigDict(extra='forbid')
    expected_revision: Annotated[int, Field(strict=True,ge=0)]
    config: FeedbackIntake


CatalogDigest=Annotated[str,Field(strict=True,pattern=r'^[a-f0-9]{64}$')]


class ApprovedVersionPreview(BaseModel):
    model_config = ConfigDict(extra='forbid')
    expected_catalog_sha256: CatalogDigest
    target_catalog_sha256: CatalogDigest


class FdeCatalogDirectory:
    """Private deployment input; web callers only see approved version choices."""
    def __init__(self, root, plugin_root, initial_digest, *, protected):
        self.packages=ApprovedCatalogPackages(root)
        self.protected=protected
        self.plugin_root=plugin_root
        self.manifests=root/'manifests'
        if not isinstance(initial_digest,str) or not re.fullmatch('[a-f0-9]{64}',initial_digest):
            raise ValueError('trusted_catalog_binding_required')
        self.binding=(self.manifests/(initial_digest+'.json'),initial_digest)

    def changes(self,digest,current):
        after=read_manifest_catalog(self.manifests/(digest+'.json'),digest,plugin_root=self.plugin_root)
        if not set(current)<=set(after):
            raise ValueError('catalog_withdrawal_requires_explicit_retirement')
        changed=[]
        for key,manifest in after.items():
            old=current.get(key)
            if old is not None and old.plugin_dir!=manifest.plugin_dir:
                raise ValueError('approved_manifest_identity_required')
            if old is not None and old.metadata==manifest.metadata:
                continue
            if key in self.protected:raise PermissionError('catalog_core_protected')
            if self.packages(digest,key) is None:raise ValueError('approved_catalog_package_required')
            changed.append({'id':key,'label':manifest.metadata.get('label') or key,
                            'from_version':old.version if old else None,'to_version':manifest.version})
        return changed

    def choices(self,active,current):
        choices=[]
        for digest in self.packages.catalog_digests():
            if digest==active:continue
            try:changes=self.changes(digest,current)
            except (PermissionError,OSError,ValueError):continue
            if changes:choices.append({'catalog_sha256':digest,'changes':changes})
        return choices


def mount_governance(app, managed, account_for_request, *, headers, settings=None,catalog=None):
    def developer(account=Depends(account_for_request)):
        if 'task:manage' not in account.get('permissions',[]) or '_client_access' in account:
            raise HTTPException(403,'仅本人网页登录可操作治理')
        return principal_from_account(account)

    async def call(method, *args):
        try:
            return await run_in_threadpool(getattr(managed.governance,method),*args)
        except PermissionError:
            raise HTTPException(403,'缺少独立平台治理权限') from None
        except CordisControlError as exc:
            code=exc.code if exc.code in CORDIS_CONTROL_ERROR_STATUS else 'cordis_runtime_unavailable'
            raise HTTPException(CORDIS_CONTROL_ERROR_STATUS[code],code) from None

    def project(snapshot):
        rows=[]
        for node in snapshot['nodes']:
            key=node.get('registration_id')
            manifest=managed.host.manifests.get(key)
            if manifest is None:
                continue
            instance=node.get('instance')
            label_source=node.get('label_source') or {}
            current=node.get('description_source') or {}
            rows.append({'id':key,'entry_id':node['entry_id'],'label':node.get('label') or key,
                'description':node.get('description') or '', 'declared_version':manifest.version,
                'observed_manifest_version':current.get('version') if instance and label_source else None,
                'instance':instance,'desired_enabled':node['desired_enabled'],
                'effective_enabled':node['effective_enabled'],'retired':node.get('retired',False),
                'observation':node['observation'],'availability':node['availability'],
                'dependencies':node['dependencies'],
                'mutable':(key not in catalog.protected if catalog else key in MUTABLE)
                          and node['node_type']=='plugin' and not node.get('read_only_reason')})
        return {**{key:snapshot[key] for key in ('config_revision','runtime_id','observed_at','observation')},
                'plugins':rows,'approved_versions_available':catalog is not None}

    def reply(value):
        return JSONResponse(value,headers={'Cache-Control':'no-store'})

    if catalog is not None:
        @app.get(PREFIX+'/catalog')
        async def versions(principal=Depends(developer)):
            def choices():
                active=managed.catalog_sha256
                current=dict(managed.host.manifests)
                result=catalog.choices(active,current)
                if managed.catalog_sha256!=active:raise HTTPException(409,'catalog_revision_conflict')
                return {'current_catalog_sha256':active,'choices':result}
            try:return reply(await run_in_threadpool(choices))
            except (OSError,ValueError):
                raise HTTPException(503,'approved_catalog_package_mismatch') from None

        @app.post(PREFIX+'/catalog/preview')
        async def preview_version(body:ApprovedVersionPreview,principal=Depends(developer)):
            active=managed.catalog_sha256
            if body.expected_catalog_sha256!=active:
                raise HTTPException(409,'catalog_revision_conflict')
            try:
                changes=await run_in_threadpool(catalog.changes,body.target_catalog_sha256,dict(managed.host.manifests))
            except PermissionError:
                raise HTTPException(403,'catalog_core_protected') from None
            except (OSError,ValueError) as error:
                code=str(error) if str(error) in CORDIS_CONTROL_ERROR_STATUS else 'approved_catalog_package_mismatch'
                raise HTTPException(CORDIS_CONTROL_ERROR_STATUS[code],code) from None
            if not changes:raise HTTPException(422,'catalog_unchanged')
            plan=await call('catalog_preview',body.model_dump(),principal)
            return reply({key:plan[key] for key in ('preview_id','config_revision','affected','expires')}
                         | {'changes':changes})

        @app.post(PREFIX+'/catalog/apply')
        async def apply_version(body:ApplyPreview,principal=Depends(developer)):
            result=await call('catalog_apply',body.model_dump(mode='json'),principal)
            return reply({'application':result['application'],'current_catalog_sha256':managed.catalog_sha256})

    if settings is not None:
        @app.get(PREFIX+'/settings/diagnostics')
        async def read_intake(principal=Depends(developer)):
            state=await run_in_threadpool(settings.get_state,'diagnostics',principal.tenant_id)
            return reply({key:state[key] for key in ('config','revision')})

        @app.post(PREFIX+'/settings/diagnostics')
        async def save_intake(body:FeedbackIntakeEdit,principal=Depends(developer)):
            result=await run_in_threadpool(settings.update_for_tenant,'diagnostics',
                principal.tenant_id,body.config.model_dump(),body.expected_revision)
            if not result['ok']:
                raise HTTPException(result['status'],result['error'])
            return reply({key:result[key] for key in ('config','revision')})

    @app.get(PREFIX)
    async def snapshot(principal=Depends(developer)):
        return reply(project(await call('snapshot',principal)))

    @app.get(PREFIX+'/menu')
    async def menu(principal=Depends(developer)):
        rows=project(await call('snapshot',principal))['plugins']
        unavailable=[row['id'] for row in rows if row['mutable'] and (row['retired'] or not row['effective_enabled'])]
        return reply({'disabled':unavailable})

    @app.post(PREFIX+'/preview')
    async def preview(body:EntryPreview,principal=Depends(developer)):
        if body.operation not in OPERATIONS or body.cascade:
            raise HTTPException(403,'本台只允许单插件启停、退役和恢复')
        observed=project(await call('snapshot',principal))
        row=next((r for r in observed['plugins'] if r['entry_id']==body.entry_id),None)
        if not row or not row['mutable']:
            raise HTTPException(403,'核心服务及未批准条目只能查看')
        if observed['observation']['status']!='fresh' or body.expected_revision!=observed['config_revision']:
            raise HTTPException(409,'configuration_revision_conflict')
        return reply(await call('preview',body.model_dump(),principal))

    @app.post(PREFIX+'/apply')
    async def apply(body:ApplyPreview,principal=Depends(developer)):
        # The standalone app exposes no other Cordis preview entrypoints.
        # Native Cordis owns preview identity, expiry, revision and affected-work gates.
        receipt=await call('apply',body.model_dump(mode='json'),principal)
        return reply({**receipt,'snapshot':project(receipt['snapshot'])})

    @app.get(PREFIX+'/snapshot')
    async def real_assembly(principal=Depends(developer)):
        snapshot=await call('snapshot',principal)
        permitted={row['entry_id'] for row in project(snapshot)['plugins'] if row['mutable']}
        return reply({**snapshot,'nodes':[
            {**node,'read_only_reason':node.get('read_only_reason') or
             ('fde_read_only' if node['entry_id'] not in permitted else None)}
            for node in snapshot['nodes']]})

    @app.get('/workspace-ui/real-assembly/{asset}')
    def assembly_asset(asset: str):
        if asset not in {'assembly.js','assembly.css'}:
            raise HTTPException(404)
        path=Path(__file__).with_name('fde-cordis-ui')/'dist'/asset
        if not path.is_file():
            raise HTTPException(404)
        return FileResponse(path,media_type='text/javascript' if asset.endswith('.js') else 'text/css',headers=headers)

    @app.get('/workspace-content/governance')
    def page():
        path=Path(__file__).with_name('fde-cordis-ui')/'dist'/'assembly.js'
        html=PAGE if not path.is_file() else PAGE.replace('<!-- assembly -->',ASSEMBLY)
        return HTMLResponse(html,headers=headers)

    @app.get('/workspace-governance.js')
    def script():
        return Response(SCRIPT,media_type='application/javascript',headers=headers)


ASSEMBLY = '<link rel="stylesheet" href="/workspace-ui/real-assembly/assembly.css"><section id="real-assembly" aria-label="真实装配"></section><script type="module" src="/workspace-ui/real-assembly/assembly.js"></script>'

PAGE = '''<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>插件治理</title>
<link rel="stylesheet" href="/workspace.css"><body class="access">
<header class="access-intro"><div class="access-heading-row"><h1>插件治理</h1>
<a class="access-shortcut" href="/workspace/version-records" target="_top">查看版本记录</a></div>
<p>启停和采用前先预览。提交后以实际运行版和工具入口的读回为准。</p></header>
<div id="governance-tabs"></div><p id="feedback" role="status"></p>
<div id="assembly-panel"><!-- assembly --></div>
<div id="configuration-panel" hidden><div class="mg-toolbar"><button id="refresh" type="button">刷新已批准版本</button><button id="intake-settings" type="button">反馈接收设置</button></div>
<section id="review" hidden aria-label="操作预览"></section><section id="versions" hidden aria-label="已批准插件版本"></section></div>
<div id="records-panel" hidden><section><h2>版本与变更记录</h2><p>沿用完整版本记录，保留历史组合与登记操作。</p><a href="/workspace/version-records" target="_top">打开版本记录</a></section></div><script type="module" src="/workspace-governance.js"></script></body></html>'''


SCRIPT = r"""
import {table,pill,tabs} from "/management-ui/common.js";
const url='/api/v1/platform-governance', $=id=>document.getElementById(id);
const review=$('review'), feedback=$('feedback'), versions=$('versions');
const token=localStorage.getItem('dsh_token');
const toolPages={'diagnostics':'diagnostics','fde-testing':'fde-testing','development-assets':'development-assets',
 'fde-task-management':'fde-task-management','backup':'backup','security-audit':'security-audit','resource-library':'resource-library','version-records':'version-records'};
function readback(rows){
 review.replaceChildren(el('h2','采用后实际状态'));
 for(const row of rows){
  const item=el('p',row.label+' · '+(row.observed_manifest_version||'运行版本未确认')+' · '+actualState(row));
  if(row.instance?.state==='ACTIVE'&&toolPages[row.id]){
   const open=el('a','打开工具核验');open.href='/workspace/'+toolPages[row.id];open.target='_top';item.append(' · ',open);
  }
  review.append(item);
 }
 review.hidden=false;
}
const states={ACTIVE:'运行中',LOADING:'加载中',PENDING:'等待中',UNLOADING:'收束中',FAILED:'失败',DISPOSED:'已卸载'};
let snapshot=null, busy=false;
tabs($('governance-tabs'),[{id:'assembly',label:'装配管理',panel:$('assembly-panel')},{id:'configuration',label:'版本与配置',panel:$('configuration-panel')},{id:'records',label:'变更记录',panel:$('records-panel')}]);
function el(tag,text){const node=document.createElement(tag);if(text)node.textContent=text;return node;}
function notice(text,error=false){feedback.textContent=text;feedback.setAttribute('role',error?'alert':'status');}
function button(label,run){
 const node=el('button',label);node.type='button';node.onclick=()=>act(run);return node;
}
const errors={configuration_revision_conflict:'运行配置已变化，请刷新后重新预览。',
 catalog_revision_conflict:'已采用版本发生变化，请刷新后重新预览。',
 catalog_core_protected:'这项变更会影响受保护的核心服务，不能从此页应用。',
 approved_catalog_package_required:'工件尚未批准，请刷新版本列表。',
 approved_catalog_package_mismatch:'批准工件未通过核对，本次不会应用。',
 revision_conflict:'反馈设置已被其他人修改，请重新打开配置。',
 preview_missing_or_expired:'预览已过期或不属于当前账号，请重新预览。',
 in_flight_requests:'仍有请求在执行；本次未确认停止，请稍后重新核对。',
 preview_blocked:'当前依赖或运行条件不允许应用。',
 cordis_runtime_unavailable:'暂时无法读取运行时，请刷新确认。'};
async function call(suffix,body,timeout=18000){
 const r=await fetch(url+suffix,{method:body?'POST':'GET',headers:{Authorization:'Bearer '+token,'Content-Type':'application/json'},
  body:body?JSON.stringify(body):undefined,signal:AbortSignal.timeout(timeout)});
 if(r.status===401){window.top.location.replace('/login?return_to=/workspace/governance');throw Error('请重新登录。');}
 const result=await r.json();if(!r.ok)throw Error(errors[result.detail]||result.detail||'操作失败，请刷新。');
 return result;
}
async function act(work){
 if(busy)return;busy=true;
 notice('');
 const controls=[...$('configuration-panel').querySelectorAll('button')].filter(b=>!b.disabled);
 controls.forEach(b=>b.disabled=true);
 try{await work();}catch(e){notice(e.message||'结果未确认，请刷新。',true);}
 finally{busy=false;controls.forEach(b=>b.disabled=false);}
}
function reset(){review.hidden=true;review.replaceChildren();}
function actualState(row){if(snapshot?.observation.status!=='fresh'||!['fresh','no_instance'].includes(row.observation?.status))return '观测未确认';return row.observation.status==='no_instance'?'未运行':states[row.instance?.state]||'状态未识别';}
async function refresh(){
 reset();snapshot=await call('');
 await refreshVersions();
 notice(snapshot.observation.status==='fresh'?'已读取当前运行状态。':'运行观测未确认，暂不提供变更。');
}
function versionChange(item){
 return item.label+'：'+(item.from_version===null?'未安装':item.from_version)+' → '+item.to_version;
}
async function refreshVersions(){
 versions.replaceChildren();
 versions.hidden=!snapshot?.approved_versions_available;
 if(versions.hidden)return;
 versions.append(el('h2','已批准插件版本'));
 if(snapshot.observation.status!=='fresh')return;
 const available=await call('/catalog');
 if(!available.choices.length){versions.append(el('p','当前没有可采用的其他版本。'));return;}
 for(const choice of available.choices){
   const card=el('article');
   for(const row of choice.changes)card.append(el('p',versionChange(row)));
   card.append(button('预览采用',()=>previewVersion(available,choice)));
   versions.append(card);
 }
}
async function previewVersion(available,choice){
 reset();
 const versionPlan=await call('/catalog/preview',{expected_catalog_sha256:available.current_catalog_sha256,
   target_catalog_sha256:choice.catalog_sha256});
 review.append(el('h2','采用批准版本'));
 const list=el('ul');
 for(const row of versionPlan.changes)list.append(el('li',versionChange(row)));
 review.append(list,el('h3','影响范围'));
 const scope=el('ul');
 for(const id of versionPlan.affected)scope.append(el('li',snapshot.plugins.find(p=>p.id===id)?.label||id));
 review.append(scope,button('确认采用',async()=>{
   notice('正在应用版本，等待读回运行状态。');
   let result;
   try{
     result=await call('/catalog/apply',{preview_id:versionPlan.preview_id,
       expected_revision:versionPlan.config_revision},130000);
   }catch(error){
     const reconcile=button('查询运行状态（不重复提交）',async()=>{await refresh();readback(snapshot.plugins.filter(p=>versionPlan.affected.includes(p.id)));});
     review.replaceChildren(el('h2','采用结果未确认'),scope,reconcile);
     versions.replaceChildren();
     throw Error((error.message||'应用结果未确认。')+' 请先查询当前版本。');
   }
   await refresh();
   const actual=snapshot.plugins.filter(p=>versionPlan.affected.includes(p.id));
   const verified=result.application==='applied'&&snapshot.observation.status==='fresh'&&
    versionPlan.changes.every(c=>actual.some(p=>p.id===c.id&&p.observed_manifest_version===c.to_version&&p.instance?.state==='ACTIVE'));
   readback(actual);
   notice(verified?'实际运行版已读回。可打开工具验证。':'目录结果已收到，实际运行尚未全部确认，请核对下方状态。',!verified);
 }),button('取消预览',async()=>reset()));
 review.hidden=false;review.scrollIntoView({block:'nearest'});
}
async function reviewIntake(){
 reset();
 const state=await call('/settings/diagnostics');
 const next=!state.config.enabled;
 review.append(el('h2','反馈接收设置'),
   el('p',state.config.enabled?'当前接收新反馈。':'当前暂停接收新反馈。'),
   el('p',next?'恢复后可继续提交新反馈。':'暂停后无法新建或提交反馈，已有记录和处理功能仍可用。'));
 const save=button(next?'确认恢复接收':'确认暂停接收',async()=>{
   reset();
   const written=await call('/settings/diagnostics',{expected_revision:state.revision,config:{enabled:next}});
   const after=await call('/settings/diagnostics');
   if(after.revision!==written.revision||after.config.enabled!==next)throw Error('设置已变化，请重新打开核对。');
   notice(next?'已保存并读回：接收新反馈。':'已保存并读回：暂停接收新反馈。');
 });
 review.append(save,button('取消',async()=>reset()));review.hidden=false;
 review.scrollIntoView({block:'nearest'});
}
$('refresh').onclick=()=>act(refresh);
$('intake-settings').onclick=()=>act(reviewIntake);
act(refresh);
"""
