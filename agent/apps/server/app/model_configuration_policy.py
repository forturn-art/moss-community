"""Narrow public rule assembly; no plugin imports, private instances or secret stores."""
from dsh_plugin_runtime.host import Principal
from dsh_plugin_runtime.public_services import parse_interfaces
from dsh_plugin_runtime.development_sources import manifest_source_snapshot
from .model_catalog_store import ModelCatalogError

INTERFACE='model-management.invoke.v1'
SAFE_ERRORS=frozenset({'forbidden','request_cancelled','invalid_entry_request','invalid_revision','invalid_catalog','invalid_entry_model','invalid_connections','invalid_model_policy','invalid_model_budget','model_capabilities_readonly','unsupported_provider','directory_invalid_response','model_configuration_policy_unavailable'})


def _read_target(host):
    try:
        matches=[]
        for pid in host.inventory():
            registered,loaded,state,sources=host.manifest_snapshot(pid)
            if loaded is None or INTERFACE not in (parse_interfaces(loaded.metadata) or {}).get('provides',()):continue
            matches.append((pid,loaded,state,sources))
    except Exception:raise ModelCatalogError('model_configuration_policy_unavailable') from None
    if len(matches)>1:raise ModelCatalogError('model_configuration_policy_ambiguous')
    if len(matches)!=1:raise ModelCatalogError('model_configuration_policy_unavailable')
    pid,loaded,state,sources=matches[0]
    native=getattr(host,'native_lifecycle',False) is True
    active=(state.get('state')=='ACTIVE' and state.get('observation',{}).get('status')=='fresh'
            and state.get('effective_enabled') is True) if native else state.get('state')=='ready'
    source=sources.get('loaded') if isinstance(sources,dict) else None
    expected=manifest_source_snapshot(loaded.metadata)
    if not active or sources.get('error') or not isinstance(source,dict) or any(source.get(k)!=expected[k] for k in ('plugin_id','plugin_version','manifest_sha256')):
        raise ModelCatalogError('model_configuration_policy_unavailable')
    instance=state.get('execution_instance_id') if native else None
    if native and (not isinstance(instance,str) or not instance):raise ModelCatalogError('model_configuration_policy_unavailable')
    return {'plugin_id':pid,'loaded_version':loaded.version,'manifest_sha256':source['manifest_sha256'],
            'instance_id':instance,'ui':loaded.metadata.get('hosting',{}).get('ui')}


def _target(host):
    try:return _read_target(host)
    except ModelCatalogError:raise
    except Exception:raise ModelCatalogError('model_configuration_policy_unavailable') from None


def management_ui_target(host):
    """Only actual loaded identity/version/admin declaration; no business execution."""
    try:row=_target(host)
    except ModelCatalogError as error:return {'available':False,'reason':error.code}
    ui=row['ui']
    if not isinstance(ui,dict) or not isinstance(ui.get('admin'),str) or not ui['admin'] or not isinstance(ui.get('module'),str) or not ui['module']:
        return {'available':False,'reason':'model_configuration_ui_unavailable'}
    return {'available':True,'plugin_id':row['plugin_id'],'view':'admin','version':row['loaded_version']}


class ModelConfigurationPolicy:
    def __init__(self,get_host,principal):
        if not isinstance(principal,Principal):raise ModelCatalogError('forbidden')
        self._get_host,self._principal=get_host,principal

    def ensure_available(self):
        try:return _target(self._get_host())
        except ModelCatalogError:raise
        except Exception:raise ModelCatalogError('model_configuration_policy_unavailable') from None

    def __call__(self,action,payload):
        if action not in {'normalize_entry','parse_directory'} or not isinstance(payload,dict) or 'action' in payload:
            raise ModelCatalogError('invalid_entry_request')
        try:
            host=self._get_host();row=_target(host)
            response=host.call(row['plugin_id'],'invoke',{'action':action,**payload},self._principal,origin='main_program',
                               **({'expected_instance_id':row['instance_id']} if row['instance_id'] else {}))
            after=_target(host)
            if any(after[key]!=row[key] for key in ('plugin_id','loaded_version','manifest_sha256','instance_id')):
                raise ModelCatalogError('model_configuration_policy_unavailable')
        except ModelCatalogError:raise
        except Exception:raise ModelCatalogError('model_configuration_policy_unavailable') from None
        if not isinstance(response,dict) or response.get('ok') is not True:
            code=(response.get('error') or {}).get('code') if isinstance(response,dict) and isinstance(response.get('error'),dict) else None
            raise ModelCatalogError(code if isinstance(code,str) and code in SAFE_ERRORS else 'model_configuration_policy_invalid_response')
        if not isinstance(response.get('result'),dict):raise ModelCatalogError('model_configuration_policy_invalid_response')
        return response['result']
