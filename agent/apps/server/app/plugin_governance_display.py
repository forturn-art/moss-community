"""Tenant entry policy in the existing governance display record."""
from copy import deepcopy
import json
from typing import Literal
from fastapi import Depends,HTTPException
from pydantic import BaseModel,ConfigDict,StrictBool,StrictInt

PREFIX='governance-display:'
DEFAULTS=dict(sidebar=True,conversation=True,workbench=True,front=True,admin=True)
WORKBENCH_USAGES=frozenset({'direct','query','hidden'})
WORKBENCH_SURFACE='workbench'
USE_SURFACES=(WORKBENCH_SURFACE,'conversation','bot','wechat')
WORKSPACE_SURFACES=frozenset({'bot','wechat'})
# These are the existing, bounded maintenance consumer integrations. A new
# declaration alone does not turn on a new external consumer.
WORKSPACE_SEARCH_TOOLS={
    'rule-library':('search_rule','dialogue_search_rule'),
    'caliber-library':('search_caliber','dialogue_search_caliber'),
    'policy-library':('search_policy','dialogue_search_policy'),
}


class DisplayPut(BaseModel):
    model_config=ConfigDict(extra='forbid')
    flags:dict[str,StrictBool]
    expected_revision:StrictInt
    workbench_usage:Literal['direct','query','hidden'] | None = None


class EntryPatch(BaseModel):
    model_config=ConfigDict(extra='forbid')
    surface:Literal['workbench','conversation','bot','wechat']
    enabled:StrictBool
    expected_revision:StrictInt


def workbench_default(asset):
    """Trusted declaration first; legacy business kind is independent of storage ID."""
    governance=asset.get('governance') or {}
    declared=governance.get('workbench_usage')
    if declared is not None:
        if not isinstance(declared,str) or declared not in WORKBENCH_USAGES:raise ValueError('invalid_workbench_usage')
        return declared,'declaration'
    kind=asset.get('plugin_kind')
    return ('direct' if kind=='action' or (not kind and asset.get('kind')=='tool') else 'query'),'kind_default'


def workbench_placement(asset):
    governance = asset.get('governance') or {}
    return 'shortcut' if governance.get('workbench_placement') == 'shortcut' else None


def shortcut_only_assets(assets, account):
    """Project discoverable asset IDs without granting a front or a business action."""
    authorized = set(account.get('org_capabilities') or ())
    admin = 'platform:admin' in (account.get('permissions') or ())
    return {
        key for asset in assets
        if asset.get('kind') in ('tool', 'resource')
        and not asset.get('archived')
        and workbench_placement(asset) == 'shortcut'
        and ((key := asset.get('resource_id') or asset['id']) in authorized or admin)
    }


def state(store,tenant,asset_id,*,asset=None):
    default,source=workbench_default(asset or {})
    row=store.get_row(tenant,PREFIX+asset_id) if store is not None else None
    if row is None:return dict(flags=deepcopy(DEFAULTS),workspace_entries={},revision=0,configured=False,scope='tenant',
                                workbench_usage=default,workbench_usage_source=source)
    try:config=json.loads(row['config_json'])
    except (ValueError,TypeError):raise ValueError('invalid_display_settings') from None
    if not isinstance(config,dict):raise ValueError('invalid_display_settings')
    flags={k:v for k,v in config.items() if k not in ('workbench_usage','workspace_entries')}
    if set(flags)!=set(DEFAULTS) or any(type(v) is not bool for v in flags.values()):raise ValueError('invalid_display_settings')
    if 'workbench_usage' in config:
        if not isinstance(config['workbench_usage'],str) or config['workbench_usage'] not in WORKBENCH_USAGES:raise ValueError('invalid_display_settings')
        default,source=config['workbench_usage'],'governance'
    workspace_entries=config.get('workspace_entries',{})
    if (not isinstance(workspace_entries,dict) or set(workspace_entries)-WORKSPACE_SURFACES
            or any(type(v) is not bool for v in workspace_entries.values())):
        raise ValueError('invalid_display_settings')
    return dict(flags=flags,workspace_entries=workspace_entries,revision=int(row['revision']),configured=True,scope='tenant',
                workbench_usage=default,workbench_usage_source=source)


def tenant_map(store,tenant):
    with store.lock:
        rows=store._conn.execute('SELECT plugin_id FROM plugin_settings WHERE tenant_id=? AND plugin_id LIKE ?',(tenant,PREFIX+'%')).fetchall()
        result={}
        for row in rows:
            asset_id=row[0][len(PREFIX):];current=state(store,tenant,asset_id)
            result[asset_id]={**current['flags'],**current['workspace_entries'],
                              **({'workbench':False} if current['workbench_usage']=='hidden' else {})}
        return result


def entry_allowed(plugin_id, flags, surface):
    if surface in WORKSPACE_SURFACES:
        return plugin_id in WORKSPACE_SEARCH_TOOLS and flags.get(surface,True)
    if surface=='selection':
        return (flags.get('conversation',True)
                or plugin_id in WORKSPACE_SEARCH_TOOLS and any(flags.get(key,True) for key in WORKSPACE_SURFACES))
    return surface=='conversation' and flags.get('conversation',True)


def filter_discovery(rows,flags,*,surface='conversation'):
    return [row for row in rows if entry_allowed(row.get('plugin'),flags.get(row['asset_id'],{}),surface)]


def _plugin_id(asset):
    return asset.get('hosted_plugin_id') or asset.get('plugin') or asset.get('front_key') or asset['id']


def _asset_entries(asset_id, asset, current, provider=None):
    plugin_id=_plugin_id(asset)
    provider=provider or asset
    hosting=provider.get('hosting') or {}
    declared=hosting.get('dialogue_tools') or ()
    governance=asset.get('governance') or {}
    kind=asset.get('kind')
    dialogue=kind in ('resource','capability') or governance.get('callable_by_session') is True or bool(declared)
    workspace=WORKSPACE_SEARCH_TOOLS.get(plugin_id)
    connected=bool(workspace and any(isinstance(tool,dict) and tool.get('read_only') is True
                   and (tool.get('name'),tool.get('action'))==workspace for tool in declared))
    supported={'workbench':asset.get('front_available') is True and kind in ('tool','resource'),
               'conversation':dialogue,'bot':connected,'wechat':connected}
    offline=(asset.get('retired') is True or asset.get('archived') is True or asset.get('status')=='offline'
             or provider.get('invocation_ready') is False
             or kind in ('resource','capability') and not asset.get('active_version_no'))
    all_flags={**current['flags'],**current['workspace_entries']}
    surfaces={}
    for surface in USE_SURFACES:
        enabled=(all_flags.get(surface,True) if supported[surface] else None)
        if not supported[surface]:
            status='unconnected' if surface in WORKSPACE_SURFACES and dialogue else 'not_applicable'
            reason='当前入口还没有接入' if status=='unconnected' else '此资产没有对应入口'
        elif not enabled:
            status,reason='disabled','管理员已关闭'
        elif surface==WORKBENCH_SURFACE and (not all_flags['front'] or current['workbench_usage']=='hidden'):
            status,reason='unavailable','专业前台关闭或工作台用途为不独立展示'
        elif offline:
            status,reason='unavailable','插件未就绪、未发布、已下架或已归档'
        else:
            status,reason='available','仍按账号权限与使用设置生效'
        surfaces[surface]={'enabled':enabled,'status':status,'reason':reason}
    return {'id':asset_id,'name':asset.get('name') or asset_id,'category':asset.get('category') or '',
            'revision':current['revision'],'surfaces':surfaces}

def mount_display_api(app,*,get_store,get_assets,get_current_account):
    def scope(account,manage=False):
        if manage and not {'platform:admin','tenant:admin'}.intersection(account.get('permissions') or []):raise HTTPException(403,'缺少治理管理权限')
        tenant=account.get('tenant_id')
        if not isinstance(tenant,str) or not tenant:raise HTTPException(403,'缺少可信租户')
        return tenant
    def inventory():
        assets=get_assets()
        # A provider declaration lives on its hosted inventory row, not on every
        # independently versioned resource that uses the provider.
        return assets,{_plugin_id(asset):asset for asset in assets if asset.get('hosting')}
    def known(asset_id):
        assets,providers=inventory()
        for asset in assets:
            if asset_id in (asset['id'],asset.get('resource_id'),asset.get('hosted_plugin_id')):
                return asset.get('resource_id') or asset['id'],asset,providers.get(_plugin_id(asset))
        raise HTTPException(404,'插件不存在')
    def read_state(store, tenant, asset_id, asset):
        try:return state(store,tenant,asset_id,asset=asset)
        except ValueError:raise HTTPException(503,'显示配置无效，请修复') from None
    def save_state(store, tenant, asset_id, current, flags, usage, workspace):
        config=dict(flags)
        if usage is not None:config['workbench_usage']=usage
        elif current['workbench_usage_source']=='governance':config['workbench_usage']=current['workbench_usage']
        if workspace:config['workspace_entries']=workspace
        store.upsert(tenant,PREFIX+asset_id,config,current['revision']+1)
    @app.get('/api/v1/me/plugin-display')
    def my_display(account=Depends(get_current_account)):
        try:
            flags=tenant_map(get_store(),scope(account))
            for asset_id in shortcut_only_assets(get_assets(),account):
                flags.setdefault(asset_id,dict(DEFAULTS))['sidebar']=False
            return {'scope':'tenant','flags':flags}
        except ValueError:raise HTTPException(503,'显示配置无效，请联系管理员') from None
    @app.get('/api/v1/plugin-governance/assets/{asset_id}/display')
    def get_display(asset_id:str,account=Depends(get_current_account)):
        tenant=scope(account,True);asset_id,asset,_=known(asset_id)
        return read_state(get_store(),tenant,asset_id,asset)
    @app.put('/api/v1/plugin-governance/assets/{asset_id}/display')
    def put_display(asset_id:str,request:DisplayPut,account=Depends(get_current_account)):
        tenant=scope(account,True);asset_id,asset,_=known(asset_id)
        if set(request.flags)!=set(DEFAULTS):raise HTTPException(422,'显示字段不完整或包含未知字段')
        store=get_store()
        with store.lock:
            current=read_state(store,tenant,asset_id,asset)
            if request.expected_revision!=current['revision']:raise HTTPException(409,'显示设置已变化，请重新读取后保存')
            save_state(store,tenant,asset_id,current,request.flags,request.workbench_usage,current['workspace_entries'])
            return read_state(store,tenant,asset_id,asset)

    @app.get('/api/v1/plugin-governance/use-entries')
    def list_use_entries(account=Depends(get_current_account)):
        tenant=scope(account,True);store=get_store();entries={}
        assets,providers=inventory()
        for asset in assets:
            asset_id=asset.get('resource_id') or asset['id']
            if asset_id not in entries:
                entries[asset_id]=_asset_entries(asset_id,asset,read_state(store,tenant,asset_id,asset),providers.get(_plugin_id(asset)))
        return {'entries':list(entries.values()),'scope':'tenant'}

    @app.get('/api/v1/plugin-governance/use-entries/{asset_id}')
    def get_use_entry(asset_id:str,account=Depends(get_current_account)):
        tenant=scope(account,True);asset_id,asset,provider=known(asset_id)
        return _asset_entries(asset_id,asset,read_state(get_store(),tenant,asset_id,asset),provider)

    @app.patch('/api/v1/plugin-governance/use-entries/{asset_id}')
    def patch_use_entry(asset_id:str,request:EntryPatch,account=Depends(get_current_account)):
        tenant=scope(account,True);asset_id,asset,provider=known(asset_id);store=get_store()
        with store.lock:
            current=read_state(store,tenant,asset_id,asset)
            entry=_asset_entries(asset_id,asset,current,provider)
            if request.expected_revision!=current['revision']:
                raise HTTPException(409,'入口设置已变化，请重新读取后保存')
            previous=entry['surfaces'][request.surface]['enabled']
            if previous is None:
                raise HTTPException(422,'此插件未接入该入口，不能配置')
            if previous==request.enabled:return entry
            flags=dict(current['flags']);workspace=dict(current['workspace_entries'])
            target=workspace if request.surface in WORKSPACE_SURFACES else flags
            target[request.surface]=request.enabled
            save_state(store,tenant,asset_id,current,flags,None,workspace)
            return _asset_entries(asset_id,asset,read_state(store,tenant,asset_id,asset),provider)
