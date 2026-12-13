"""通用受控配置供给提供方：注册 vision-config 的 ConfigSupply，保留原全局文件与身份/写权限。

脱敏与引擎结构校验（单引擎规范化、空 key 保留、换序身份保护）为插件边界；
平台负责安全文件访问、可信身份与跨实例 CAS（FileStorage）。
"""
from pathlib import Path
from collections.abc import Mapping

from dsh_plugin_runtime.public_services import ServiceDescriptor
from dsh_plugin_runtime.config_supply import ConfigSupply, ConfigSupplyError, FileStorage


CORDIS_OWNER = 'platform-config-supply'

DESCRIPTORS = (ServiceDescriptor("platform.config.supply.v1", "config_supply", "platform.config", "request"),)


class ResourceConfigStorage:
    """只读正式资源配置存储：唯一来源 ResourceStore 非归档正式版本 config + 租户凭据合并。"""

    def __init__(self, load):
        self._load = load

    def get(self):
        return self._load(None)

    def read_for(self, principal):
        return self._load(principal)

    def cas(self, expected_revision, new_value):
        raise ConfigSupplyError("readonly_config")


def _legacy_asr_load(db_path):
    from ..store import CredentialStore, ResourceStore

    def load(principal):
        cfg: dict = {}
        rs = ResourceStore(db_path)
        for res in rs.list_all():
            if res.plugin != "asr" or getattr(res, "archived", False):
                continue
            active = rs.active_spec(res.id)
            if active is not None:
                cfg = dict(active[1].config or {})
                break
        tenant = getattr(principal, "tenant_id", "") if principal is not None else ""
        cs = CredentialStore(db_path)
        aliyun = dict(cs.get("aliyun", tenant) or {})
        cfg["__credential_source"] = "tenant" if tenant else "platform_default_template"
        # TASK82 preserves the existing explicit platform-default compatibility
        # source while no central record exists; never borrow another tenant.
        if not aliyun.get("access_key_id") and tenant:
            aliyun = dict(cs.get("aliyun", "") or {})
            cfg["__credential_source"] = "legacy_platform_default_compatibility"
        if aliyun.get("access_key_id"):
            cfg["access_key_id"] = aliyun["access_key_id"]
        if aliyun.get("access_key_secret"):
            cfg["access_key_secret"] = aliyun["access_key_secret"]
        return cfg

    return load


def _asr_load(db_path):
    from ..store import CredentialStore
    from ..central_model_config import CentralModelConfigStore
    credential = CredentialStore(db_path)
    central = CentralModelConfigStore(db_path, decrypt=credential._decrypt, encrypt=credential._encrypt)
    legacy = _legacy_asr_load(db_path)

    def load(principal):
        tenant = getattr(principal, 'tenant_id', '') if principal is not None else ''
        record = central.read(tenant, 'asr')
        value = record['value']
        return {**value, 'central_asr_configured': True, 'record_source_revision': record['revision']} if value is not None else legacy(principal)
    return load


def _asr_read_mask(value: dict) -> dict:
    out = dict(value)
    if out.get("access_key_id"):
        out["access_key_id_masked"] = (out["access_key_id"][:8] + "…") if len(str(out["access_key_id"])) > 8 else "***"
        out.pop("access_key_id", None)
    if out.get("appkey"):
        out["appkey_masked"] = "***"
        out.pop("appkey", None)
    out.pop("access_key_secret", None)
    out["access_key_secret_masked"] = "***"
    return out


def _build_asr(db_path) -> ConfigSupply:
    return ConfigSupply(
        "asr-config", storage=ResourceConfigStorage(_asr_load(db_path)),
        read_mask=_asr_read_mask, validate=lambda value, old: value,
        write_roles=frozenset({"platform:admin"}), run_fields=frozenset(),
        consumers=frozenset({"asr"}),
    )


def build_central_record_supply(db_path, *, namespace, config_id, owner, template_snapshot):
    """Parent-only authorized record projection; no vendor mapping or cloud ordering."""
    from ..store import CredentialStore
    from ..central_model_config import CentralModelConfigStore
    from ..model_template_catalog import TemplateSnapshot
    if type(template_snapshot) is not TemplateSnapshot or template_snapshot.owner!=owner:raise ConfigSupplyError('invalid_config_binding')
    declaration=template_snapshot.value()
    if namespace!=declaration['namespace'] or config_id!=declaration['config_id']:raise ConfigSupplyError('invalid_config_binding')
    credential=CredentialStore(db_path)
    central=CentralModelConfigStore(db_path,decrypt=credential._decrypt,encrypt=credential._encrypt,template_snapshot=template_snapshot)
    def load(principal):
        tenant=getattr(principal,'tenant_id','') if principal is not None else ''
        record=central.read(tenant,namespace) if tenant else {'revision':0,'value':None}
        value=record['value'];out={'schema_version':1,'revision':record['revision'],'configured':value is not None}
        if value is None:return out
        if set(value)-{'items','methods','managed_records','deleted_records'}:raise ConfigSupplyError('configuration_unreadable')
        result=out;managed=value.get('managed_records');deleted=value.get('deleted_records',[])
        for key in ('managed_records','deleted_records'):
            if key in value:result[key]=list(value[key])
        if 'methods' in value:
            result['methods']={key:{'enabled':row['enabled']} for key,row in value['methods'].items()}
        if 'items' in value:
            result['items']=[]
            for item in value['items']:
                if set(item)-{'id','name','model','api_base','enabled','priority','api_key','_credential_audit'}:raise ConfigSupplyError('configuration_unreadable')
                if item['id'] in deleted or (managed is not None and item['id'] not in managed):continue
                row={key:item[key] for key in ('id','model','api_base','enabled','priority')}
                if 'api_key' in item:row['api_key']=item['api_key']
                result['items'].append(row)
        return out
    def mask(wire):
        public={key:wire[key] for key in ('schema_version','revision','configured','methods','managed_records','deleted_records') if key in wire}
        if 'items' in wire:public['items']=[{key:item[key] for key in ('id','model','api_base','enabled','priority')} for item in wire['items']]
        return public
    supply=ConfigSupply(config_id,storage=ResourceConfigStorage(load),read_mask=mask,
        validate=lambda value,old:value,write_roles=frozenset({'platform:admin'}),run_fields=frozenset(),consumers=frozenset({owner}))
    supply.template_snapshot=template_snapshot
    return supply


def _approved_template_snapshot(approved,owner,*,trusted_catalog=None):
    """Deployment proof, not merely a typed live Manifest mapping."""
    import os
    from dsh_plugin_runtime.manifest_catalog import read_manifest_catalog
    from ..model_template_catalog import TemplateSnapshot
    if trusted_catalog is not None:
        manifest=trusted_catalog.get(owner)
        if manifest is None or manifest.metadata!=approved[owner].metadata:return None
        if manifest.metadata.get('hosting',{}).get('special_model_templates') is None:return None
        return TemplateSnapshot(manifest)
    path=os.environ.get('DSH_MANIFEST_CATALOG');digest=os.environ.get('DSH_MANIFEST_CATALOG_SHA256')
    if path is None and digest is None:return None
    if not path or not digest:return None
    try:
        catalog=read_manifest_catalog(path,digest,[m.plugin_dir for m in approved.values()])
        if set(catalog)!=set(approved) or any(catalog[k].metadata!=approved[k].metadata for k in catalog):raise ValueError()
        return TemplateSnapshot(catalog[owner])
    except Exception:return None


def prepare(options):
    from .record import _approved_manifests,_manifest_file,_state,_failure,_publish
    from dsh_plugin_runtime.config_supply import SecretConfigSupply
    approved=_approved_manifests(options.get('approved_manifests'))
    cfg_dir=options.get('config_dir') or options.get('workspace_root')
    state=_state(options);result=state['outputs'].setdefault('config_supply',{})
    fixed={'vision-config':('sandbox/vision-config.json',frozenset({'vision-executor'}))}
    selected=options.get('_selected_owners')
    db_path=options.get('db_path')
    if not db_path:
        from ..store import DB_PATH
        db_path=DB_PATH
    from ..model_template_catalog import AUTHORIZED_TEMPLATE_BINDINGS
    trusted_catalog=options.get('_trusted_catalog_manifests')
    provider=options.get('_trusted_catalog_provider')
    if trusted_catalog is None and callable(provider):trusted_catalog=provider()
    for owner,manifest in approved.items():
        if selected is not None and owner not in selected:continue
        if state['owners'].get(owner,{}).get('status')=='failed':continue
        declared_bindings=manifest.metadata.get('hosting',{}).get('config_supply_bindings',[])
        if (type(declared_bindings) is list and not declared_bindings
                and not any(binding['owner']==owner for binding in AUTHORIZED_TEMPLATE_BINDINGS.values())):
            continue  # No approved supply means no workspace deployment to validate.
        try:
            override=options.get('_fixed_owner_package')
            actual=_manifest_file(manifest,override[1] if override and override[0]==owner else None)
            declarations=actual.get('hosting',{}).get('config_supply_bindings',[])
            if type(declarations) is not list or len(declarations)>16:raise ConfigSupplyError('invalid_config_binding')
            pending={}
            for declaration in declarations:
                if type(declaration) is not dict:raise ConfigSupplyError('invalid_config_binding')
                config_id=declaration.get('config_id')
                if config_id not in fixed or config_id in pending or not cfg_dir:raise ConfigSupplyError('invalid_config_binding')
                relative,consumers=fixed[config_id]
                pending[config_id]=SecretConfigSupply(config_id,storage=FileStorage(Path(cfg_dir)/relative),
                    owner_plugin=owner,declaration=declaration,consumers=consumers)
            for config_id,binding in AUTHORIZED_TEMPLATE_BINDINGS.items():
                if owner!=binding['owner']:continue
                snapshot=_approved_template_snapshot(approved,owner,
                    trusted_catalog=trusted_catalog)
                if snapshot is not None:
                    pending[config_id]=build_central_record_supply(db_path,namespace=binding['namespace'],
                        config_id=config_id,owner=owner,template_snapshot=snapshot)
            _publish(options,'config_supply',owner,pending,result)
            state['owners'].setdefault(owner,{'owner':owner,'schema_commit':False,'initialization_commit':None,'cleanup':'not_started','source_digest':None})
        except Exception as error:_failure(options,owner,'configuration',error)
    result["asr-config"] = _build_asr(db_path)
    return {"config_supply": result}


class _ConfigRuntime(Mapping):
    """Configuration objects retain exact types inside a managed invocation."""
    def __init__(self,options):self.options=options
    def _current(self):
        from .record import _state
        return _state(self.options)['outputs'].get('config_supply',{})
    def __iter__(self):return iter(self._current())
    def __len__(self):return len(self._current())
    def __getitem__(self,key):return self._current()[key]
    def get(self,key,default=None):return self._current().get(key,default)
    def keys(self):return tuple(self._current())
    def get_model_template_snapshot(self,config_id):
        """Parent-only trusted metadata call; never a worker configuration action.

        Return through the managed invocation, retaining the provider gate and
        exact approved type, as config_supply_call does for typed record access.
        """
        from ..model_template_catalog import AUTHORIZED_TEMPLATE_BINDINGS,TemplateSnapshot
        if config_id not in AUTHORIZED_TEMPLATE_BINDINGS:return None
        supply=self._current().get(config_id)
        snapshot=getattr(supply,'template_snapshot',None)
        if type(snapshot) is not TemplateSnapshot:return None
        if snapshot.owner!=AUTHORIZED_TEMPLATE_BINDINGS[config_id]['owner']:return None
        return snapshot
    def bootstrap(self,context):
        from .record import _runtime_view
        return [str(key) for key in _runtime_view(self.options,context,'config_supply')]
    def config_supply_call(self,context,payload,principal,request_state=None,budget=None,*,_commit_receipt=None):
        from types import SimpleNamespace
        from .record import _runtime_view
        from dsh_plugin_runtime.process_services import _config_supply_call_raw,_ManagedWriteReceipt
        raw=SimpleNamespace(plugin_id=context.plugin_id,services={'config_supply':_runtime_view(self.options,context,'config_supply')})
        value=_config_supply_call_raw(raw,payload,principal,request_state,budget)
        if type(_commit_receipt) is _ManagedWriteReceipt and payload.get('action') in ('replace','commit_replace'):
            _commit_receipt.capture(value)
        return value


def create(options):
    return {'config_supply':_ConfigRuntime(options)}
