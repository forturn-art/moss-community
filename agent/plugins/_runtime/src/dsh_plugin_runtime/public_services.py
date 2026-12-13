
from dsh_plugin_sdk.errors import ServiceContractError
from dsh_plugin_sdk.services import ServiceDescriptor, DirectoryReadContract
"""Public interface declarations and safe binding facts, shared by host and bridge.

No provider objects/configuration/paths are serialized. Binding is not a health check.
"""
from dataclasses import dataclass
from collections.abc import Mapping
from contextvars import ContextVar
from contextlib import contextmanager
import threading
import re




RULE_DTO_MAX_BYTES = 262144

def validate_rule_dto(value, *, response=False, expected_action=None):
    """Bounded JSON envelope only; each fixed rule owns its action/field policy."""
    import json
    import math
    fields = {'schema_version','action','result'} if response else {'schema_version','action','request','facts'}
    if (type(response) is not bool or type(value) is not dict or set(value) != fields
            or type(value.get('schema_version')) is not int or value['schema_version'] != 1
            or type(value.get('action')) is not str or re.fullmatch(r'[a-z][a-z0-9_]{0,63}',value['action']) is None
            or any(type(value[key]) is not dict for key in (('result',) if response else ('request','facts')))
            or response and (type(expected_action) is not str or value['action'] != expected_action)
            or expected_action is not None and value['action'] != expected_action):
        raise ServiceContractError('invalid_rule_dto')
    def plain(item, depth):
        if depth > 8:raise ServiceContractError('invalid_rule_dto')
        if item is None or type(item) in (bool,int):return
        if type(item) is float:
            if not math.isfinite(item):raise ServiceContractError('invalid_rule_dto')
            return
        if type(item) is str:
            if len(item.encode('utf-8')) > 65536:raise ServiceContractError('invalid_rule_dto')
            return
        if type(item) is list:
            if len(item) > 1000:raise ServiceContractError('invalid_rule_dto')
            for child in item:plain(child,depth+1)
            return
        if type(item) is dict:
            for key,child in item.items():
                if type(key) is not str:raise ServiceContractError('invalid_rule_dto')
                plain(key,depth+1);plain(child,depth+1)
            return
        raise ServiceContractError('invalid_rule_dto')
    try:
        plain(value,0)
        raw=json.dumps(value,ensure_ascii=False,allow_nan=False,separators=(',',':')).encode('utf-8')
        if len(raw) > RULE_DTO_MAX_BYTES:raise ServiceContractError('invalid_rule_dto')
        return json.loads(raw)
    except (ValueError,TypeError,UnicodeError,RecursionError):
        raise ServiceContractError('invalid_rule_dto') from None


_INTERFACE = re.compile(r'[a-z][a-z0-9_-]*(?:\.[a-z][a-z0-9_-]*)*\.v[1-9][0-9]*\Z')


def parse_interfaces(metadata):
    value = metadata.get('hosting', {}).get('public_interfaces')
    if value is None:
        _optional_dependencies(metadata, None)
        return None
    if not isinstance(value, dict) or set(value) - {'provides', 'consumes'}:
        raise ServiceContractError('invalid_public_interfaces')
    result = {}
    for field in ('provides', 'consumes'):
        items = value.get(field, [])
        if (not isinstance(items, list) or any(not isinstance(item, str) or not _INTERFACE.fullmatch(item) for item in items)
                or len(items) != len(set(items))):
            raise ServiceContractError('invalid_public_interfaces')
        result[field] = tuple(items)
    _optional_dependencies(metadata, result)
    return result


def _optional_dependencies(metadata, declarations):
    hosting = metadata.get('hosting', {})
    empty = {'plugins': (), 'interfaces': ()}
    if 'optional_dependencies' not in hosting:
        return empty
    value = hosting['optional_dependencies']
    if (not isinstance(value, dict) or set(value) - {'schema_version', 'plugins', 'interfaces'}
            or type(value.get('schema_version')) is not int or value['schema_version'] != 1):
        raise ServiceContractError('invalid_optional_dependencies')
    result = {}
    for field in ('plugins', 'interfaces'):
        items = value.get(field, [])
        if (not isinstance(items, list) or len(items) > 32
                or any(not isinstance(item, str) for item in items)
                or len(items) != len(set(items))):
            raise ServiceContractError('invalid_optional_dependencies')
        if field == 'plugins':
            allowed = hosting.get('dependencies', [])
            valid = all(re.fullmatch(r'[a-z][a-z0-9_-]{0,63}', item) for item in items)
        else:
            allowed = (declarations or {}).get('consumes', ())
            valid = all(_INTERFACE.fullmatch(item) and not item.startswith('platform.')
                        and item.rsplit('.', 2)[-2] in {'query', 'invoke'} for item in items)
            if items and 'platform.plugins.invoke.v1' not in allowed:
                valid = False
        if not valid or not isinstance(allowed, (list, tuple)) or not set(items).issubset(allowed):
            raise ServiceContractError('invalid_optional_dependencies')
        result[field] = tuple(items)
    return result


def parse_optional_dependencies(metadata):
    """Validated explicit optional subsets; omission preserves every requirement."""
    return _optional_dependencies(metadata, parse_interfaces(metadata))


def validate_dependency_cycles(manifests, roots=None):
    """Optional means non-blocking availability, never exemption from graph cycles."""
    visiting=set();complete=set()
    def visit(plugin_id):
        if plugin_id in visiting:raise ServiceContractError('dependency_cycle')
        if plugin_id in complete or plugin_id not in manifests:return
        visiting.add(plugin_id)
        for dependency in manifests[plugin_id].dependencies:visit(dependency)
        visiting.remove(plugin_id);complete.add(plugin_id)
    for plugin_id in (manifests if roots is None else roots):visit(plugin_id)






# Stable SDK interfaces for separately injected platform adapters and package capabilities.
# Platform factories register their own descriptors; defaults also support standalone hosts.
STANDARD_DESCRIPTORS = (
    ServiceDescriptor('localization.context.v1','localization_context','platform.localization','request','none'),
    ServiceDescriptor('platform.authority.receipt.v1','authority_receipts','platform.authority','request','none'),
    ServiceDescriptor('platform.memory.source_access.v1','memory_source_access','platform.memory','request'),
    ServiceDescriptor('platform.testing.dialogue.v1','testing','platform.testing','request','none'),
    ServiceDescriptor('platform.database.management.v1','database','platform.database','request','database'),
    ServiceDescriptor('platform.sql.execute.v1','sql_gateway','platform.database','request','database'),
    ServiceDescriptor('platform.development.feedback.v1','development_feedback','platform.development','request','none'),
    ServiceDescriptor('platform.resources.share.v1','resource_share','platform.resources','request','none'),
    ServiceDescriptor('platform.files.share.v1','file_share','platform.files','request','none'),
    ServiceDescriptor('platform.identity.directory.v1', 'directory', 'platform.identity', 'request'),
    ServiceDescriptor('platform.identity.current.v1','current_identity','platform.identity','request','none'),
    ServiceDescriptor('platform.navigation.catalog.v1','navigation_catalog','platform.navigation','request','none'),
    ServiceDescriptor('platform.outputs.v1', 'outputs', 'platform.outputs', 'request', 'self'),
    ServiceDescriptor('platform.files.upload.v1', 'library_uploads', 'platform.files', 'request', 'library'),
    ServiceDescriptor('platform.files.library.v1', 'library_files', 'platform.files', 'request', 'library'),
    ServiceDescriptor('platform.files.cache.v1', 'attachment_cache', 'platform.files', 'request', 'self'),
    ServiceDescriptor('platform.processes.fixed.v1','processes','dsh-plugin-runtime','request'),
    ServiceDescriptor('platform.calls.progress.v1', 'call_progress', 'platform.calls', 'request'),
    ServiceDescriptor('platform.calls.progress.v2', 'call_progress_v2', 'platform.calls', 'request'),
    ServiceDescriptor('platform.calls.progress.v3', 'call_progress_v3', 'platform.calls', 'request'),
    ServiceDescriptor('platform.workbench.slot.v1', 'workbench_slots', 'platform.workbench', 'package', kind='package'),
    ServiceDescriptor('platform.plugins.invoke.v1', 'plugin_calls', 'platform.plugins', 'request'),
    ServiceDescriptor('platform.models.complete.v1', 'models', 'platform.models', 'request', 'platform.models'),
    ServiceDescriptor('platform.models.embed.v1', 'embeddings', 'platform.models', 'request', 'platform.models'),
    ServiceDescriptor('platform.tasks.dialogue.v1', 'tasks', 'platform.tasks', 'request'),
    ServiceDescriptor('platform.tasks.background.v1', 'background_tasks', 'platform.tasks', 'request'),
    ServiceDescriptor('platform.audit.emit.v1', 'audit', 'platform.audit', 'request'),
    ServiceDescriptor('platform.audit.receipt.v2', 'audit_receipts', 'platform.audit', 'request'),
    ServiceDescriptor('memory.contributions.v1', 'memory_contributions', 'platform.memory', 'request', 'memory'),
    ServiceDescriptor('runtime.office.inspect.v1', 'office', 'dsh-plugin-runtime', 'package', kind='package'),
    ServiceDescriptor('runtime.sqlite.local.v1', 'sqlite', 'python.sqlite3', 'package', kind='package'),
    ServiceDescriptor('backup.provider.v1', 'backup_registry', 'platform.backup', 'platform', 'backup'),
    ServiceDescriptor('platform.identity.v1', 'backup_identity', 'platform.identity', 'request'),
    ServiceDescriptor('platform.backup_crypto.v1', 'backup_cipher', 'platform.backup', 'platform', 'backup'),
    ServiceDescriptor('platform.backup.client.v1', 'backup', 'platform.backup', 'request', 'backup'),
    ServiceDescriptor('platform.record_backup.v1', 'record_backup', 'platform.record_backup', 'request'),
    ServiceDescriptor('platform.files.access.v1', 'file_access', 'platform.files', 'request', 'self'),
    ServiceDescriptor('platform.files.source.v1', 'file_sources', 'platform.files', 'request', 'library'),
    ServiceDescriptor('platform.files.preprocess.v1', 'file_intake', 'platform.files', 'request', 'library'),
    ServiceDescriptor('platform.storage.budget.v1', 'storage_budget', 'platform.storage', 'request'),
    ServiceDescriptor('platform.conversation.evidence.v1', 'conversation_evidence', 'platform.conversation', 'request'),
    ServiceDescriptor('platform.conversation.reading-questions.v1', 'reading_questions', 'platform.conversation', 'request'),
    ServiceDescriptor('platform.library.datasets.v1', 'library_datasets', 'platform.library', 'request', 'library'),
    ServiceDescriptor('platform.library.assets.v1', 'library_assets', 'platform.library', 'request', 'library'),
    ServiceDescriptor('platform.plugin.settings.v1', 'plugin_settings', 'platform.settings', 'tenant', 'self'),
    ServiceDescriptor('platform.plugin.config.v1', 'plugin_config', 'platform.configuration', 'request', 'self'),
    ServiceDescriptor('platform.resources.context.v1', 'resource_context', 'platform.resources', 'request', 'platform.configuration'),
    ServiceDescriptor('platform.plugin.access.v1', 'plugin_access', 'platform.access', 'request'),
    ServiceDescriptor('platform.credentials.v1', 'credentials', 'platform.credentials', 'request', 'credentials'),
    ServiceDescriptor('platform.record.v1', 'record', 'platform.record', 'request'),
    ServiceDescriptor('platform.development.sources.v1', 'development_sources', 'platform.development', 'request'),
    ServiceDescriptor('platform.config.supply.v1', 'config_supply', 'platform.config', 'request'),
    ServiceDescriptor('platform.browser.html.v1', 'browser_html', 'platform.browser', 'request', 'platform.browser'),
    ServiceDescriptor('platform.browser.v1', 'browser_skill', 'platform.browser', 'request', 'web-search'),
)


DIRECTORY_VALIDATE_USER = DirectoryReadContract(
    next(descriptor for descriptor in STANDARD_DESCRIPTORS if descriptor.key == 'directory'),
    'validate_user', frozenset({'action', 'account_id'}), frozenset({'id', 'active'}))


# Same-source, bounded development documentation; never runtime permissions.
STANDARD_USAGE = {
    'runtime.office.inspect.v1': {
        'name': 'Office有限读取',
        'summary': '按限定范围读取获权Word和Excel，保留截断与原件版本信息。',
        'input': '文件名filename、获权文件字节raw、options；不接收本机路径。Word使用offset/limit，Excel使用sheet/range；默认范围有限，不等于全文已读。',
        'output': 'Word返回段落、表格和truncated；Excel返回限定单元格及原件SHA。声明行数不是核验总行数，公式缓存不证明结果最新。',
        'permissions': '这是包内读取函数；调用插件须先通过平台文件接口取得获权字节，并声明消费runtime.office.inspect.v1。不得直接访问他人路径。',
        'example': "from dsh_plugin_runtime.office import inspect_office; result = inspect_office('材料.docx', authorized_raw, {'offset': 0, 'limit': 20})",
        'failure': '超过大小/展开限制、非法XML、非docx/xlsx或原件SHA变化明确失败；读取截断须继续按范围读取，不当作全量完成。',
    },
    'platform.plugin.config.v1': {
        'name': '读取正式插件配置',
        'summary': '宿主把已发布且本人获权的配置交给插件执行，pending草稿不供业务使用。',
        'input': '宿主服务plugin_config(plugin_id, trusted_principal)；插件通过公开hosting配置接收config，不自行读取主程序数据库。',
        'output': '本次执行获准的正式配置对象；没有正式可用配置时沿提供方既有缺失语义，不把草稿当正式配置。',
        'permissions': '身份由宿主提供，配置按本人权限及作用域筛选。声明消费platform.plugin.config.v1不自动赋予管理员或跨租户权限。',
        'example': '宿主：config = plugin_config(plugin_id, principal)；插件：call(operation, payload, principal, config=config)，按同版公开入口消费。',
        'failure': '未授权、资源缺失、配置无效及插件停用按提供方返回处理；保存成功不等于发布和下一次调用已生效。',
    },
}


PROCESS_SERVICE_KEYS = frozenset({'localization_context','authority_receipts','backup_registry','backup_cipher',
    'reading_questions',
    'resource_context','testing','memory_source_access','development_sources','navigation_catalog',DIRECTORY_VALIDATE_USER.descriptor.key,'current_identity','file_share','resource_share','plugin_config',
    'development_feedback','conversation_evidence','database','sql_gateway',"library_uploads", "library_files", "attachment_cache", "outputs", "processes", "call_progress_v3", "call_progress_v2", "call_progress", "tasks", "background_tasks", "audit", "audit_receipts", "embeddings", "models", "memory_contributions", "plugin_settings", "credentials", "browser_skill", "browser_html", "file_access", "plugin_calls", "file_sources", "file_intake", "storage_budget", "library_datasets", "library_assets", "record", "record_backup", "config_supply"})


def _request_bound_authorization(metadata, descriptor):
    """Registration of a fixed proof channel, never an ordinary service proxy."""
    if (descriptor is None or descriptor.interface != 'platform.host.actions.v1'
            or descriptor.key != 'trusted_actions' or descriptor.provider != 'platform.host'
            or descriptor.scope != 'request' or descriptor.kind != 'platform'):
        return False
    from .host_authorization import supports_host_authorization
    return supports_host_authorization(metadata)


class ServiceCatalog:
    def __init__(self):
        self.descriptors = {}

    def register(self, descriptor):
        if descriptor.interface in self.descriptors:
            raise ServiceContractError('duplicate_service_provider')
        if any(item.key == descriptor.key for item in self.descriptors.values()):
            raise ServiceContractError('duplicate_service_key')
        self.descriptors[descriptor.interface] = descriptor

    def with_defaults(self):
        result = ServiceCatalog()
        for descriptor in self.descriptors.values():
            result.register(descriptor)
        for descriptor in STANDARD_DESCRIPTORS:
            if descriptor.interface not in result.descriptors:
                result.register(descriptor)
        return result

    def validate(self, metadata, peer_interfaces=(), *, mode="in_process"):
        declared = parse_interfaces(metadata)
        if declared is None:
            return
        optional = set(parse_optional_dependencies(metadata)['interfaces'])
        available = set(self.descriptors) | set(peer_interfaces)
        for interface in declared['consumes']:
            if interface not in available:
                base = interface.rsplit('.v', 1)[0]
                code = 'service_version_mismatch' if any(item.rsplit('.v', 1)[0] == base for item in available) else 'unknown_service'
                if code == 'unknown_service' and interface in optional:
                    continue
                raise ServiceContractError(code + ':' + interface)
            descriptor = self.descriptors.get(interface)
            peer_supported=descriptor is None and interface in peer_interfaces and 'platform.plugins.invoke.v1' in declared['consumes']
            if mode == 'process' and not peer_supported and not _request_bound_authorization(metadata, descriptor) and (descriptor is None or descriptor.kind != 'package' and descriptor.key not in PROCESS_SERVICE_KEYS):
                raise ServiceContractError('service_transport_unsupported:' + interface)

    def bindings(self, metadata, services, *, state, credentials=None, peers=None, mode="in_process"):
        declared = parse_interfaces(metadata)
        explicit = set(declared['consumes']) if declared is not None else set()
        interfaces = list(declared['consumes']) if declared is not None else []
        # In-process legacy adapters stay visible, without claiming declaration migration.
        # A process only receives declared bridge capabilities; host object presence is insufficient.
        if mode != 'process':
            interfaces.extend(item.interface for item in self.descriptors.values()
                              if item.interface not in explicit and item.kind != 'package'
                              and (item.key in services or item.key == 'credentials' and credentials is not None))
        optional = set(parse_optional_dependencies(metadata)['interfaces'])
        rows = []
        for interface in interfaces:
            descriptor = self.descriptors.get(interface)
            if descriptor is None:
                peer = (peers or {}).get(interface)
                conflict = bool(peer and peer['state'] == 'conflict')
                status = 'bound' if peer and peer['state'] in ('ready', 'degraded') else 'unavailable'
                rows.append({'interface': interface, 'version': interface.rsplit('.v', 1)[1], 'key': '',
                             'provider': ', '.join(peer['providers']) if conflict else peer['plugin_id'] if peer else None, 'scope': 'plugin',
                             'config_owner': 'none', 'kind': 'plugin', 'required': interface not in optional, 'status': 'unavailable' if conflict else status if state in ('ready', 'degraded') else 'stopped',
                             'reason': 'duplicate_service_provider' if conflict else 'plugin_not_running' if status == 'bound' and state not in ('ready', 'degraded') else 'plugin_dependency_bound' if status == 'bound' else 'plugin_dependency_unavailable'})
                continue
            service = services.get(descriptor.key)
            present = service is not None
            reason = 'binding_only_not_health_check'
            if descriptor.kind == 'package':
                present = True
                reason = 'package_capability_not_remote_service'
            elif mode == 'process' and _request_bound_authorization(metadata, descriptor):
                present = True
                reason = 'request_bound_authorization_required'
            elif descriptor.key == 'processes':
                from .fixed_process_specs import parse_process_specs
                present=bool(parse_process_specs(metadata)['specs'])
                reason='static_specs_bound_resources_checked_on_ensure'
            elif descriptor.key == 'credentials':
                present = credentials is not None
            elif descriptor.key == 'models':
                present = bool(getattr(service, 'bound', False)) if getattr(service,'host_model_facade',False) else bool(getattr(service, 'base_url', ''))
                reason = 'model_configuration_required' if not present else reason
            elif descriptor.key in ('browser_skill','browser_html') and mode == 'process':
                present = getattr(service, 'supports_cancellation', False) is True
                reason = 'cancelable_dependency_required' if not present else reason
            elif descriptor.key == 'memory_contributions':
                present = getattr(service, 'supports_cancellation', False) is True
                reason = 'cancelable_dependency_required' if not present else reason
            status = ('bound' if interface in explicit else 'compatibility') if present else 'unavailable'
            if state not in ('ready', 'degraded'):
                status = 'stopped'
                reason = 'plugin_not_running'
            elif not present and reason == 'binding_only_not_health_check':
                reason = 'provider_not_assembled'
            if mode == 'process' and descriptor.kind != 'package' and descriptor.key not in PROCESS_SERVICE_KEYS and not _request_bound_authorization(metadata, descriptor):
                status, reason = 'unavailable', 'service_transport_unsupported'
            row={'interface': interface, 'version': interface.rsplit('.v', 1)[1], 'key': descriptor.key,
                 'provider': descriptor.provider, 'scope': descriptor.scope, 'config_owner': descriptor.config_owner,
                 'kind': descriptor.kind, 'status': status, 'reason': reason}
            lifecycle=services.binding_facts(descriptor.key) if isinstance(services,ManagedServices) else None
            if lifecycle is not None:
                row['lifecycle']=lifecycle
                if state in ('ready','degraded'):
                    row['reason']='cordis_owner_bound' if present else 'cordis_owner_unavailable'
            rows.append(row)
        return rows


def catalog_for(services):
    catalog = services.get('_public_services')
    if catalog is not None and not isinstance(catalog, ServiceCatalog):
        raise ServiceContractError('invalid_service_catalog')
    return (catalog or ServiceCatalog()).with_defaults()


def require_service_declaration(metadata, key):
    interface = next((item.interface for item in STANDARD_DESCRIPTORS if item.key == key), None)
    declared = parse_interfaces(metadata)
    if key not in PROCESS_SERVICE_KEYS or interface is None or declared is None or interface not in declared['consumes']:
        raise ServiceContractError('undeclared_service')


def process_bootstrap_services(metadata, services, credentials=None):
    """Actual pipe capabilities; bootstrap and governance share the same supported keys."""
    contract = DIRECTORY_VALIDATE_USER
    declared = parse_interfaces(metadata)
    requested = declared['consumes'] if declared is not None else ()
    base = contract.descriptor.interface.rsplit('.v', 1)[0]
    if any(item.rsplit('.v', 1)[0] == base for item in requested):
        service = services.get(contract.descriptor.key)
        if service is not None:
            if contract.descriptor.interface not in requested:
                raise ServiceContractError('service_version_mismatch:' + contract.descriptor.interface)
            validate_directory_contract(services.get('_public_services'),
                getattr(service, 'validate_user', None))
    rows = catalog_for(services).bindings(metadata, services, state='ready', credentials=credentials, mode='process')
    return {row['key']: {'available': True} for row in rows
            if row['key'] in PROCESS_SERVICE_KEYS and row['status'] == 'bound'}


def validate_directory_contract(catalog, provider_method):
    """Preflight raw registrations and real endpoints, without invoking providers.

    None means the existing standalone host has no explicit registry. A supplied
    raw catalog must declare the pilot itself; SDK defaults cannot repair it.
    """
    descriptor = DIRECTORY_VALIDATE_USER.descriptor
    if catalog is not None:
        if not isinstance(catalog, ServiceCatalog):
            raise ServiceContractError('invalid_service_catalog')
        actual = catalog.descriptors.get(descriptor.interface)
        if actual is None:
            base = descriptor.interface.rsplit('.v', 1)[0]
            wrong_version = any(item.key == descriptor.key or item.interface.rsplit('.v', 1)[0] == base
                                for item in catalog.descriptors.values())
            code = 'service_version_mismatch' if wrong_version else 'unknown_service'
            raise ServiceContractError(code + ':' + descriptor.interface)
        if actual != descriptor:
            raise ServiceContractError('invalid_service_descriptor')
    if not callable(provider_method):
        raise ServiceContractError('service_transport_unsupported:' + descriptor.interface)
    from .process_services import validate_directory_process_binding
    validate_directory_process_binding()


@dataclass(frozen=True)
class ServiceProvider:
    """Trusted delayed Python owner; the existing Cordis registration owns it.

    Factories receive the supplied public-service mapping and return exactly the
    declared keys. Returned resources are owned here and closed in reverse order.
    Borrowed dependencies are never closed by this owner. No factory runs during
    assembly, directory projection, or dependency inspection.
    """
    registration_id: str
    descriptors: tuple
    factory: object
    dependencies: tuple = ()

    def __post_init__(self):
        if (not re.fullmatch(r'[a-z][a-z0-9_-]{0,63}',self.registration_id)
                or not callable(self.factory) or not self.descriptors
                or any(type(item) is not ServiceDescriptor or item.kind!='platform' for item in self.descriptors)
                or len({item.interface for item in self.descriptors})!=len(self.descriptors)
                or len({item.key for item in self.descriptors})!=len(self.descriptors)
                or type(self.dependencies) is not tuple
                or any(not isinstance(item,str) or not _INTERFACE.fullmatch(item) for item in self.dependencies)):
            raise ServiceContractError('invalid_service_provider')

    def registration(self, services):
        from .cordis_executor import PythonRegistration
        # Cordis owns all declared dependencies; only managed Python exports
        # belong to the Python generation gate (same rule as python_registration).
        required = (tuple(name for name in self.dependencies if name in services.managed_interfaces)
                    if isinstance(services,ManagedServices) else self.dependencies)
        return PythonRegistration(self.registration_id,
            lambda:_ServiceOwner(self, services.bind_current() if isinstance(services,ManagedServices) else services),
            frozenset(),frozenset(),provided_services=self.descriptors,required_services=required)

    def entry(self, service_module):
        return {'id':self.registration_id,'name':service_module,'disabled':False,
            'inject':['productPythonExecutor',*self.dependencies],
            'config':{'registration_id':self.registration_id,'service_name':'product.python/'+self.registration_id,
                      'provides':[row.interface for row in self.descriptors]}}


class _ServiceOwner:
    def __init__(self, provider, services):
        self.provider,self.services=provider,services
        self.exports={}
        self._closed=set()
        self._observer=None

    def start(self):
        values=self.provider.factory(self.services)
        if isinstance(values,dict):self.exports=values
        if (not isinstance(values,dict) or set(values)!={row.key for row in self.provider.descriptors}
                or any(value is None for value in values.values())):
            raise ServiceContractError('invalid_service_factory_exports')
        seen=set()
        for value in values.values():
            if id(value) in seen:continue
            seen.add(id(value))
            observe=getattr(value,'observe_provider_idle',None)
            if callable(observe) and self._observer is not None:observe(self._observer)
            start=getattr(value,'start',None)
            if callable(start):start()

    def observe_provider_idle(self,callback):self._observer=callback

    def provider_activity(self):
        resources={id(value):value for value in self.exports.values()}
        return sum(activity() for value in resources.values()
            if callable(activity:=getattr(value,'provider_activity',None)))

    def close(self):
        errors=[]
        for value in reversed(list(self.exports.values())):
            if id(value) in self._closed:continue
            close=getattr(value,'close',None)
            try:
                if callable(close):close()
            except BaseException as error:errors.append(error)
            else:self._closed.add(id(value))
        if errors:raise errors[0]


class ManagedServices(Mapping):
    """Public service view: direct and consumer calls use the same owner gate.

    A bound view retains the consumer's real generation. It never silently
    switches a still-held old consumer reference to a replacement provider.
    """
    def __init__(self, services, executor, consumer=None, managed_interfaces=()):
        self._services=services
        self._executor=executor
        self._consumer=consumer
        self.managed_interfaces=tuple(managed_interfaces)

    def bind_current(self):
        executor=self._executor()
        consumer=executor.service_consumer(self._consumer) if isinstance(self._consumer,str) else self._consumer
        return ManagedServices(self._services,self._executor,consumer,self.managed_interfaces)

    def __getitem__(self,key):
        executor=self._executor()
        if executor.manages_service(key):
            if key=='models':
                from .model_service import managed_model_facade
                return managed_model_facade(executor,self._consumer)
            return executor.service_reference(key,self._consumer)
        return self._services[key]

    def binding_facts(self,key):return self._executor().service_binding_facts(key,self._consumer)

    def __iter__(self):
        return iter(dict.fromkeys([*self._services,*self._executor().service_keys()]))

    def __len__(self):return len(tuple(iter(self)))


class _ServiceReference:
    """An opaque generation-bound handle. Raw provider objects never escape."""
    def __init__(self,executor,binding,path=()):
        self._executor,self._binding,self._path=executor,binding,path

    def __getattr__(self,name):
        if name.startswith('_'):raise AttributeError(name)
        path=(*self._path,('attr',name))
        return self._executor.service_member(self._binding,path)

    def __getitem__(self,key):
        return self._executor.service_member(self._binding,(*self._path,('key',key)))

    def get(self,*args,**kwargs):
        return self._executor.service_get(self._binding,self._path,args,kwargs)

    def __call__(self,*args,**kwargs):
        return self._executor.service_call(self._binding,self._path,args,kwargs)

    def __bool__(self):return self._executor.service_truth(self._binding,self._path)

    def __iter__(self):return iter(self._executor.service_keys_for(self._binding,self._path))

    def __len__(self):return len(self._executor.service_keys_for(self._binding,self._path))


@dataclass(frozen=True)
class ManifestServices:
    """Trusted exports on the existing fixed-process manifest owner.

    This is a declaration, not a lifecycle wrapper. The real ProcessPlugin is
    retained by its normal registration, reload candidate and physical observer.
    Provider-only calls are private; public ticket operations remain empty.
    """
    registration_id: str
    descriptors: tuple
    factory: object

    def __post_init__(self):
        ServiceProvider(self.registration_id,self.descriptors,self.factory)


_service_binding=ContextVar('public_service_binding',default=None)


def current_service_binding():
    """Trusted in-process capability, never an identity accepted from an RPC."""
    return _service_binding.get()


@contextmanager
def _service_binding_scope(executor,binding):
    token=_service_binding.set(_ServiceBinding(executor,binding))
    try:yield
    finally:_service_binding.reset(token)


class _ServiceBinding:
    def __init__(self,executor,binding):self._executor,self._binding=executor,binding
    def same_binding(self,other):
        return (type(other) is _ServiceBinding and other._executor is self._executor
                and self._identity(self._binding)==self._identity(other._binding))
    @staticmethod
    def _identity(binding):
        key,(_,owner,generation),consumer=binding
        return key,generation,consumer[2] if consumer is not None else None
    def retain(self,on_cancel):return self._executor.retain_service_resource(self._binding,on_cancel)
    def retain_background(self,on_cancel,*,deadline,cancel_event):
        """Host-local finite lifetime; never a worker/RPC-selected grant."""
        return self._executor.retain_service_resource(self._binding,on_cancel,
            background_lifetime=(deadline,cancel_event))


class _ServiceResource:
    """Retained physical resource, owned by the same existing executor instances.

    Normal page/use checks require the current trusted provider/consumer binding.
    Cancellation invokes the finite cleanup callback once, with this capability;
    the callback releases it only after physical close is known to have ended.
    """
    def __init__(self,executor,binding,on_cancel,*,background_lifetime=None):
        from .execution_scope import current_execution_deadline,current_execution_cancel
        self._executor,self._binding,self._on_cancel=executor,binding,on_cancel
        self._cancelled=threading.Event()
        if background_lifetime is None:
            self._parent_cancel=current_execution_cancel()
            self._deadline=current_execution_deadline()
        else:
            self._deadline,self._parent_cancel=background_lifetime
        self._released=False;self._cancelling=False;self._cleanup_failed=False;self._timer=None
    def check(self,binding):return self._executor.check_service_resource(self,binding)
    def release(self):return self._executor.release_service_resource(self)


_invocation_cleanup = ContextVar('trusted_invocation_cleanup', default=None)


class _InvocationCleanup:
    """One trusted host attempt, retained outside its lossy JSON receipt.

    No wire constructor or user-selected identity. The original executor request
    owns the terminal fact; this object is only its cleanup capability.
    """
    def __init__(self):
        self._host = self._request = self._instance = self._handle = None
        self._executor = None
        self._terminal = threading.Event()
        self._result = None
        self._known = False
        self._no_dispatch = False
        self._lock = threading.Lock()

    @property
    def bound(self):return self._request is not None

    def _bind(self, executor, host, request, instance, ticket):
        with self._lock:
            if self._no_dispatch:raise RuntimeError('cleanup_attempt_cancelled_before_bind')
            if self.bound:raise RuntimeError('cleanup_attempt_already_bound')
            self._executor, self._host, self._request = executor, host, request
            self._instance, self._ticket = instance, ticket
            self._generation = instance.authorization_generation
            self._service = instance.service
            self._handle = getattr(instance.service, 'handle', None)
            self._process_key = getattr(instance.service, 'key', None)
            self._binding = current_service_binding()

    @property
    def no_dispatch(self):
        with self._lock:return self._no_dispatch

    def cancel_unstarted(self):
        """Atomically seal this attempt before service.call, never a stop receipt."""
        with self._lock:
            if self._request is None:
                # Race against _bind under this same lock. A later prepare can
                # no longer publish the attempt, even if its caller cleared cancel.
                self._no_dispatch = True
                return True
            executor = self._executor
        return executor._cleanup_cancel_unstarted(self)

    def _finish(self, result, *, known):
        from copy import deepcopy
        with self._lock:
            if not self._terminal.is_set():
                self._result = deepcopy(result) if known else None
                self._known = known
                self._terminal.set()

    def result(self, *, timeout_s=5):
        from copy import deepcopy
        timeout_s = self._timeout(timeout_s)
        if not self.bound:return None
        self._terminal.wait(timeout_s)
        with self._lock:
            return deepcopy(self._result) if self._terminal.is_set() and self._known else None

    @staticmethod
    def _timeout(value):
        import math
        if isinstance(value,bool) or not isinstance(value,(int,float)) or not math.isfinite(value) or not 0 < value <= 5:
            raise ValueError('invalid_cleanup_timeout')
        return value

    def call(self, operation, payload, *, timeout_s=5):
        """Finite cleanup only, with original actor and generation admission."""
        from contextvars import Context
        from .execution_scope import execution_scope
        import time
        timeout_s = self._timeout(timeout_s)
        if not self.bound:raise RuntimeError('cleanup_attempt_unbound')
        request = self._request
        if operation != request.operation:raise PermissionError('cleanup_operation_mismatch')
        def invoke():
            with execution_scope(deadline=time.monotonic()+timeout_s):
                return self._host.call(request.registration_id, operation, payload, request.principal,
                    expected_instance_id=request.instance_id)
        return Context().run(invoke)

    @property
    def worker_exited(self):
        process = getattr(self._handle, 'process', None)
        return process is not None and process.poll() is not None

    def stop_worker(self):
        """Seal and stop the captured provider, never a replacement generation."""
        if not self.bound:return False
        return self._executor._cleanup_stop_worker(self)


@contextmanager
def invocation_cleanup():
    """Trusted local allocation opt-in; never exposed in plugin RPC payloads."""
    attempt = _InvocationCleanup()
    token = _invocation_cleanup.set(attempt)
    try:yield attempt
    finally:_invocation_cleanup.reset(token)

# A finite trusted invocation-local read-plan memo, never a service or authority.
_read_plan_memo = ContextVar('invocation_read_plan_memo', default=None)


@contextmanager
def _read_plan_scope(principal, *, cancel_event=None):
    from .execution_scope import current_execution_cancel,current_execution_deadline
    from .host import require_principal
    import threading
    actor=require_principal(principal)
    existing=_read_plan_memo.get()
    if existing is not None:
        _check_read_plan_scope(existing)
        yield
        return
    state={'actor':(actor.tenant_id,actor.account_id,tuple(sorted(actor.permissions)),actor.client_context),
           'cancel':current_execution_cancel(),'caller_cancel':cancel_event,
           'deadline':current_execution_deadline(),'closed':False,
           'lock':threading.RLock(),'plans':{},'bytes':0}
    token=_read_plan_memo.set(state)
    try:
        _check_read_plan_scope(state)
        yield
    finally:
        # Copied callback contexts retain this same closed object, never its data.
        state['closed']=True
        # No blocking join of a cancelled provider callback. It checks closed
        # before publishing; clearing under the GIL retains no late plan data.
        state['plans'].clear();state['bytes']=0
        _read_plan_memo.reset(token)


def _check_read_plan_scope(state):
    from .execution_scope import require_execution_active
    from .host import HostError
    import time
    require_execution_active()
    if state['closed']:raise RuntimeError('read_plan_scope_closed')
    if any(event is not None and event.is_set() for event in (state['cancel'],state['caller_cancel'])):
        raise HostError('request_cancelled')
    if time.monotonic()>=state['deadline']:raise HostError('request_timeout')


def _memoized_read_plan(payload, principal, load):
    """Trusted pure-plan facade only; never wrap a live qualification read."""
    from .host import require_principal
    from copy import deepcopy
    import json
    actor=require_principal(principal)
    request=validate_rule_dto(payload)
    state=_read_plan_memo.get();binding=current_service_binding()
    if state is None or binding is None:return load()
    _check_read_plan_scope(state)
    actor_key=(actor.tenant_id,actor.account_id,tuple(sorted(actor.permissions)),actor.client_context)
    if actor_key!=state['actor']:raise PermissionError('read_plan_principal_mismatch')
    key,(owner_id,owner,generation),consumer=binding._binding
    consumer_key=None if consumer is None else (consumer[0],id(consumer[1]),consumer[2])
    encoded=json.dumps(request,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False).encode('utf-8')
    memo_key=(id(binding._executor),key,owner_id,id(owner),generation,consumer_key,actor_key,encoded)
    while not state['lock'].acquire(timeout=.025):_check_read_plan_scope(state)
    try:
        _check_read_plan_scope(state)
        cached=state['plans'].get(memo_key)
        if cached is not None:
            result=deepcopy(cached)
            _check_read_plan_scope(state)
            return result
        result=validate_rule_dto(load(),response=True,expected_action=request['action'])
        _check_read_plan_scope(state)
        if set(result['result'])!={'error_code'}:
            size=len(encoded)+len(json.dumps(result,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False).encode('utf-8'))
            if len(state['plans'])<32 and state['bytes']+size<=262144:
                stored=deepcopy(result)
                _check_read_plan_scope(state)
                state['plans'][memo_key]=stored;state['bytes']+=size
        returned=deepcopy(result)
        _check_read_plan_scope(state)
        return returned
    finally:
        if state['closed']:
            state['plans'].clear();state['bytes']=0
        state['lock'].release()
