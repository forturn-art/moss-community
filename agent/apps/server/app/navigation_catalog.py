"""Trusted navigation facts and forwarding only; rules belong to the fixed owner."""
from collections.abc import Mapping
from copy import deepcopy
import hashlib
import json
from dsh_plugin_runtime.host import require_principal
from dsh_plugin_runtime.execution_scope import require_execution_active,current_execution_cancel


def _manifest_fact(manifest):
    if manifest is None:return None
    metadata=getattr(manifest,'metadata',None)
    if not isinstance(metadata,Mapping):return None
    hosting=metadata.get('hosting',{})
    hosting=hosting if isinstance(hosting,Mapping) else {}
    ui=hosting.get('ui',{})
    ui=ui if isinstance(ui,Mapping) else {}
    selected={key:deepcopy(metadata[key]) for key in ('label','label_descriptor','description_descriptor','icon','category') if key in metadata}
    selected['hosting']={'ui':deepcopy(dict(ui)),
                         'navigation':deepcopy(hosting.get('navigation',{}))}
    encoded=json.dumps(metadata,sort_keys=True,ensure_ascii=False,separators=(',',':'),allow_nan=False)
    return {'plugin_id':getattr(manifest,'plugin_id',None),'version':getattr(manifest,'version',None),
            'required_permissions':list(getattr(manifest,'required_permissions',())), 'metadata':selected,
            'metadata_fingerprint':hashlib.sha256(encoded.encode()).hexdigest()}


def navigation_manifest_facts(host):
    """One original host observation, copied as finite non-secret public values."""
    require_execution_active()
    if host is None:return {'schema_version':1,'plugins':[]}
    manifests=dict(getattr(host,'manifests',{}))
    native=callable(getattr(host,'manifest_snapshot',None))
    if native:
        batch=getattr(host,'manifest_snapshots',None)
        if not callable(batch):raise RuntimeError('navigation_snapshot_capability_required')
        snapshots=batch()
        if not isinstance(snapshots,Mapping):raise RuntimeError('navigation_snapshot_unavailable')
        statuses={}
    else:
        snapshots={};statuses=host.status()
        if not isinstance(statuses,Mapping):raise RuntimeError('navigation_snapshot_unavailable')
    if len(manifests)>256:raise RuntimeError('navigation_snapshot_limit')
    rows=[]
    for plugin_id,manifest in manifests.items():
        require_execution_active()
        if native:
            value=snapshots.get(plugin_id)
            if not isinstance(value,(tuple,list)) or len(value)!=4:raise RuntimeError('navigation_snapshot_unavailable')
            registered,loaded,status,sources=value
        else:
            registered=manifest
            loaded=getattr(getattr(getattr(host,'instances',{}).get(plugin_id),'context',None),'manifest',None)
            status=statuses.get(plugin_id,{})
            sources={}
        if not isinstance(status,Mapping) or not isinstance(sources,Mapping):raise RuntimeError('navigation_snapshot_unavailable')
        rows.append({'plugin_id':plugin_id,'native':native,'catalog':_manifest_fact(manifest),
            'registered':_manifest_fact(registered),'loaded':_manifest_fact(loaded),
            'status':{key:deepcopy(status[key]) for key in ('state','version','observation') if key in status},
            'sources':{key:{field:source.get(field) for field in ('plugin_id','plugin_version','manifest_sha256')}
                for key in ('registered','loaded') if isinstance((source:=sources.get(key)),Mapping)}})
    require_execution_active()
    return {'schema_version':1,'plugins':rows}


class NavigationProcessAdapter:
    """Thin export on the original ProcessPlugin, held by its executor lease."""
    def __init__(self,owner,host_provider):self._owner=owner;self._host_provider=host_provider
    def snapshot(self,principal):
        require_principal(principal);require_execution_active()
        host=self._host_provider()
        facts=navigation_manifest_facts(host)
        result=self._owner.call('query',{'action':'snapshot','manifest_facts':facts},principal,
                                cancel_event=current_execution_cancel())
        if not isinstance(result,dict) or not isinstance(result.get('catalog'),list) or not isinstance(result.get('catalog_revision'),str):
            raise RuntimeError('navigation_snapshot_unavailable')
        projection=getattr(host,'services',{}).get('_front_asset_catalog') if host is not None else None
        if callable(projection):
            assets=projection(principal)
            if not isinstance(assets,list):raise RuntimeError('front_asset_catalog_unavailable')
            result={**result,'front_assets':assets}
        require_execution_active()
        return result


class NavigationCatalog:
    """Compatibility forwarding entry; never computes directory rules."""
    def __init__(self,host_provider):self._host_provider=host_provider
    def snapshot(self,principal,*,host=None):
        require_principal(principal);require_execution_active()
        host=self._host_provider() if host is None else host
        service=getattr(host,'services',{}).get('navigation_catalog') if host is not None else None
        if service is None or not callable(getattr(service,'snapshot',None)):
            raise RuntimeError('navigation_provider_unavailable')
        return service.snapshot(principal)
    def list_for(self,principal,*,host=None):return self.snapshot(principal,host=host)['catalog']


# Front-asset authorization is a platform directory projection, independent of
# personal workbench state. The compatibility HTTP route consumes this source.
from .business_access import asset_granted
from .hosting import manifest_has_front
from dsh_plugin_runtime.host import is_retired_plugin
from .plugin_governance_display import state as display_state
from .plugin_governance_display import workbench_placement
from fastapi import HTTPException
_PLATFORM_FRONTS=frozenset({'auto'})
# This projection is owned by the main product. FDE has its own tool directory.
_FDE_MIGRATED_FRONTS = frozenset({'backend-dev-bot'})

def is_fde_migrated_front(plugin_id):
    return plugin_id in _FDE_MIGRATED_FRONTS

def create_front_asset_projection(get_tool_store, *, get_resource_store=None, get_host=None, get_display_store=None):
    """Trusted reusable platform asset projection; no personal choices/storage."""
    def manifest_for(plugin_id):
        host = get_host() if get_host else None
        return getattr(host, 'manifests', {}).get(plugin_id)

    def front_authorized(plugin_id, acct):
        manifest = manifest_for(plugin_id)
        metadata = getattr(manifest, 'metadata', {}) or {}
        perms = set(getattr(manifest, 'required_permissions', ()) or ())
        navigation = metadata.get('hosting', {}).get('navigation', {}).get('front', {}) or {}
        perms.update(navigation.get('required_permissions', []))
        return not perms - set(acct.get('permissions') or [])

    def declared_front(plugin_id):
        return plugin_id in _PLATFORM_FRONTS or manifest_has_front(manifest_for(plugin_id))

    def presentation(asset_id,plugin_id,acct,*,legacy_tool=False):
        host=get_host() if get_host else None
        manifest=getattr(host,'manifests',{}).get(plugin_id)
        metadata=getattr(manifest,'metadata',{}) or {}
        hosting=metadata.get('hosting',{})
        asset={'plugin_kind':getattr(manifest,'kind',None) or hosting.get('kind'),
               'governance':hosting.get('governance',{}),**({'kind':'tool'} if legacy_tool else {})}
        try:
            current=display_state(get_display_store() if get_display_store else None,
                                  acct.get('tenant_id'),asset_id,asset=asset)
        except ValueError:raise HTTPException(503,'工作台显示配置无效，请联系管理员') from None
        if (current['workbench_usage']=='hidden' or not current['flags']['workbench']
                or not current['flags']['front']):return None
        result = {key:current[key] for key in ('workbench_usage','workbench_usage_source')}
        placement = workbench_placement(asset)
        if placement:
            result['workbench_placement'] = placement
        # Display the current plugin's public presentation, retaining asset names
        # and references. Older manifests keep their existing asset fallback.
        for key in ('description',):
            value = metadata.get(key)
            if isinstance(value, str) and value.strip():
                result[key] = value.strip()
        return result

    def resource_entry(resource, acct):
        if resource is None or resource.archived or resource.status != 'active' or resource.active_version_no <= 0:
            return None
        if (is_fde_migrated_front(resource.plugin)
                or not asset_granted(acct, resource.id) or not declared_front(resource.plugin)
                or not front_authorized(resource.plugin, acct)):
            return None
        usage=presentation(resource.id,resource.plugin,acct)
        if usage is None:return None
        active = next((v for v in resource.versions if v.version_no == resource.active_version_no), None)
        description = getattr(getattr(active, 'spec', None), 'description', '') if active else ''
        return {'id': 'resource:' + resource.id, 'asset_id': resource.id, 'asset_type': 'resource',
                'resource_id': resource.id, 'name': resource.name, 'description': description,
                'category': resource.category, 'icon': resource.icon, 'front_key': resource.plugin,
                'front_available': True, 'archived': False, **usage}

    def available(reference, acct):
        if reference.startswith('resource:'):
            if not get_resource_store:
                return None
            return resource_entry(get_resource_store().get(reference.removeprefix('resource:')), acct)
        tool = get_tool_store().get(reference)
        # Browsing a declared front must remain possible while Cordis is stopped.
        # Business calls still use the public invocation/authorization chain.
        if (tool is None or tool.get('archived') or tool.get('status', 'active') != 'active'
                or is_fde_migrated_front(tool.get('front_key'))
                or is_retired_plugin(tool.get('front_key')) or not asset_granted(acct, tool['id'])
                or not front_authorized(tool.get('front_key'), acct)):
            return None
        usage=presentation(tool['id'],tool.get('front_key'),acct,legacy_tool=True)
        if usage is None:return None
        return {**tool, **usage, 'front_available': declared_front(tool.get('front_key'))}

    def project(acct):
        from dsh_plugin_runtime.execution_scope import require_execution_active
        require_execution_active()
        references=[t['id'] for t in get_tool_store().list_all()]
        if get_resource_store:references+=['resource:'+r.id for r in get_resource_store().list_all()]
        entries=[]
        for reference in references:
            require_execution_active()
            entry=available(reference,acct)
            if entry is not None:entries.append(entry)
        require_execution_active()
        return entries
    return project



