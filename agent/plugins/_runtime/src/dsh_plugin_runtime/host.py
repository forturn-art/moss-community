"""Manifest-driven lifecycle library. Only trusted, shipped code is loaded."""
from __future__ import annotations

from dsh_plugin_sdk.errors import HostError
from dsh_plugin_sdk.identity import Principal, require_principal
from dsh_plugin_sdk.contracts import MonitoringConfig, Manifest, SQLResult, CredentialResolver, SQLGateway, HostContext

from dataclasses import dataclass, field, replace
from copy import deepcopy
import fcntl
import importlib
import json
import os
from pathlib import Path
import re
import sys
import threading
import time
from types import MappingProxyType
from typing import Any, Protocol

from .client_context import TrustedClientContext
from .configuration_projections import parse_configuration_projections
from .public_services import ServiceContractError, catalog_for, parse_interfaces, parse_optional_dependencies, validate_dependency_cycles
from .governance import MethodContractError, OwnershipContractError, method_catalog, ownership_catalog
from .processes import ProcessSupervisor
from .development_sources import SourceValidationError, manifest_source_snapshot, validate_development_sources




# 已批准删除的ID不因旧目录/旧manifest被恢复而重新装载。
RETIRED_PLUGIN_IDS = frozenset({'document', 'browser-search', 'smart-query', 'intent'})

# 核心基础设施插件：被对话、文件上传、报销、知识库等功能隐式依赖，但没有任何插件在
# manifest.dependencies 里显式声明指向它们，故 S4 依赖保护拦不住。禁用/显式隔离其中任一
# 会导致系统功能大面积失效（曾发生 file/memory/reasoning/retrieval 被批量禁用，
# 上传文件解析报 plugin_unavailable）。显式 disable/quarantine 一律拒绝；启动失败自动
# 隔离不受此限制（失败隔离可 recover 恢复，是合理兜底）。
CORE_PLUGINS = frozenset({
    'file',            # 文件上传/解析（对话附件、报销票据、资料库）
    'memory',          # 用户/项目记忆
    'reasoning',       # 推理
    'retrieval',       # 检索
    'policy-library',  # 政策库
    'caliber-library', # 口径库
    'rule-library',    # 规则库
    'markdown',        # Markdown 渲染
    'style',           # 样式
    'tool_display',    # 工具展示
    'local',           # 本地
})


def is_retired_plugin(plugin_id, metadata=None):
    return (isinstance(plugin_id, str) and plugin_id in RETIRED_PLUGIN_IDS
            or bool(isinstance(metadata, dict) and metadata.get('deprecated')))


class DependencyInUseError(HostError):
    """S4 依赖保护：停用插件时有活跃依赖方，拒绝操作并列出受影响插件。"""

    def __init__(self, plugin_id: str, dependents: list[str]):
        self.plugin_id = plugin_id
        self.dependents = dependents
        super().__init__(f'dependency_in_use: {plugin_id} required by {dependents}')


class CorePluginProtectedError(HostError):
    """核心基础设施插件保护：禁止显式禁用/隔离，防止对话/文件/知识库功能大面积失效。"""

    def __init__(self, plugin_id: str, action: str):
        self.plugin_id = plugin_id
        self.action = action
        super().__init__(f'core_plugin_protected: {plugin_id} cannot be {action}（核心基础设施插件，禁用会导致对话/文件/知识库功能失效）')


















# 决定账 #45 冻结的枚举
_HOST_SCOPES = ('platform', 'tenant')
_KINDS = ('retrieval', 'action', 'mixed', 'system')
_INTERFACE_MODES = ('query', 'invoke', 'config_only')
_VERSION_POLICIES = ('single_active', 'per_tenant_revision', 'per_account_preference')
_DATA_SCOPES = ('account', 'tenant', 'platform')
# 旧字段（只允许迁移工具读取，新注册/启用/发布一律拒绝）
_LEGACY_FIELDS = ('mount', 'permissions')


def read_manifest(path):
    path = Path(path)
    return parse_manifest_bytes(path.read_bytes(), path.parent)


def parse_manifest_bytes(raw, plugin_dir):
    """The same full declaration parser for live files and trusted fixed bytes."""
    data = json.loads(raw.decode('utf-8'))
    if not isinstance(data, dict):
        raise HostError('invalid_manifest')
    if is_retired_plugin(data.get('plugin_type'), data):
        raise HostError('plugin_retired')
    try:
        validate_development_sources(data.get('development_sources'))
    except SourceValidationError as exc:
        raise HostError(str(exc)) from None
    # ---- 决定账 #48/#50：旧字段拒绝对所有 plugin.json 生效，不因无 hosting 旁路 ----
    # 顶层旧 mount/permissions 一律拒绝（资源发现路径也必须过这一道，不能绕过校验）
    for legacy in _LEGACY_FIELDS:
        if legacy in data:
            raise HostError('legacy_field_rejected')
    # 顶层旧 kind 值（plugin/resource/dialogue）一律拒绝
    if data.get('kind') in ('plugin', 'resource', 'dialogue'):
        raise HostError('legacy_kind_rejected')
    spec = data.get('hosting')
    if spec is None:
        return None
    pid = data.get('plugin_type')
    # 决定账 #50：plugin_type（业务标识，可含连字符，如 policy-library）与目录名
    # （Python 包名，下划线，如 policy_library）允许不同；只要求 plugin_type 是合法标识符，
    # 全局唯一性由 discover() 的 manifests dict 保证。
    if (not isinstance(pid, str) or not re.fullmatch(r'[a-z][a-z0-9_-]{0,63}', pid)
            or not isinstance(spec, dict)
            or spec.get('api_version') != 1 or type(spec.get('api_version')) is not int):
        raise HostError('invalid_manifest')
    entry = spec.get('entrypoint', '')
    if not isinstance(entry, str) or not re.fullmatch(r'[a-zA-Z_]\w*(?:\.[a-zA-Z_]\w*)*:[a-zA-Z_]\w*', entry):
        raise HostError('invalid_manifest')
    relative = spec.get('python_path', 'src')
    if not isinstance(relative, str) or Path(relative).is_absolute():
        raise HostError('invalid_manifest')
    directory = Path(plugin_dir).resolve()
    source = (directory / relative).resolve()
    if not source.is_relative_to(directory):
        raise HostError('invalid_manifest')
    try:
        parse_interfaces(data)
        parse_configuration_projections(data)
        from .localization_resources import parse_localization, LocalizationResourceError
        try:parse_localization(data)
        except LocalizationResourceError as exc:raise ServiceContractError(str(exc)) from None
    except ServiceContractError as exc:
        raise HostError(str(exc)) from None
    try:
        method_catalog(data)
        ownership_catalog(data)
    except (MethodContractError, OwnershipContractError) as exc:
        raise HostError(str(exc)) from None
    from .connections import platform_calls, compatibility_hooks, ConnectionContractError
    try:
        platform_calls(data)
        compatibility_hooks(data)
    except ConnectionContractError as exc:
        raise HostError(str(exc)) from None
    from .result_transport import declared_result_bytes
    try:declared_result_bytes(data)
    except ValueError as exc:raise HostError(str(exc)) from None
    dependencies = spec.get('dependencies', [])

    # ---- 决定账 #48：新字段校验 + 旧字段拒绝 ----
    # 旧字段只允许迁移工具读取；新注册/启用/发布一律拒绝旧字段
    for legacy in _LEGACY_FIELDS:
        if legacy in spec:
            raise HostError('legacy_field_rejected')
    # 顶层旧 mount/permissions 也拒绝（迁移工具另行处理）
    for legacy in _LEGACY_FIELDS:
        if legacy in data:
            raise HostError('legacy_field_rejected')

    host_scope = spec.get('host_instance_scope', 'platform')
    kind = spec.get('kind')
    if kind is None:
        kind = data.get('kind')
    if kind in ('plugin', 'resource'):
        # 旧 kind 值（决定账 #45 废弃），新注册一律拒绝
        raise HostError('legacy_kind_rejected')
    if kind is None:
        kind = 'retrieval'  # 兼容：缺 kind 的旧 manifest 默认 retrieval（有 query/invoke 的通用插件）
    if kind not in _KINDS:
        raise HostError('invalid_manifest')

    interface_mode = spec.get('interface', {}).get('mode', 'query') if isinstance(spec.get('interface'), dict) else 'query'
    if interface_mode not in _INTERFACE_MODES:
        raise HostError('invalid_manifest')

    data_scope = spec.get('data_scope', ['account'])
    if (not isinstance(data_scope, list) or not data_scope
            or not all(s in _DATA_SCOPES for s in data_scope)):
        raise HostError('invalid_manifest')

    singleton = spec.get('singleton', False)
    version_policy = spec.get('version_policy', 'single_active')
    required_permissions = spec.get('required_permissions', [])
    governance = spec.get('governance', {}) if isinstance(spec.get('governance'), dict) else {}

    if (not isinstance(dependencies, list) or len(dependencies) > 32
            or not all(isinstance(x, str) and re.fullmatch(r'[a-z][a-z0-9_-]{0,63}', x) for x in dependencies)
            or len(set(dependencies)) != len(dependencies)
            or type(spec.get('default_enabled', False)) is not bool
            or host_scope not in _HOST_SCOPES
            or type(singleton) is not bool
            or version_policy not in _VERSION_POLICIES
            or not isinstance(required_permissions, list)
            or not all(isinstance(p, str) for p in required_permissions)
            or not isinstance(governance, dict)
            or not isinstance(data.get('version'), str)):
        raise HostError('invalid_manifest')

    # S4 监控四维：解析 monitoring 字段（可选，默认关闭）
    _mon_raw = spec.get('monitoring', {})
    if not isinstance(_mon_raw, dict):
        _mon_raw = {}
    _mon_enabled = _mon_raw.get('enabled', False)
    if type(_mon_enabled) is not bool:
        _mon_enabled = False
    _mon_sample = _mon_raw.get('sample_rate', 1.0)
    try:
        _mon_sample = float(_mon_sample)
    except (TypeError, ValueError):
        _mon_sample = 1.0
    _mon_sample = max(0.0, min(1.0, _mon_sample))
    monitoring = MonitoringConfig(enabled=_mon_enabled, sample_rate=_mon_sample)

    # config_only 插件：config_schema 必填，不得声明 query/invoke 语义（由 interface.mode 表达）
    if interface_mode == 'config_only':
        if 'config_schema' not in data:
            raise HostError('config_only_requires_config_schema')

    # R3（2026-09-25 独立评审）：本期只支持 platform 实例作用域；tenant 声明明确拒绝，
    # 禁止接受后静默按 platform 共享。实现 tenant 实例键后再放开。
    if host_scope == 'tenant':
        raise HostError('tenant_scope_unsupported')

    try:
        manifest_source_snapshot(data)
    except (ValueError, TypeError):
        raise HostError('invalid_manifest') from None

    return Manifest(
        pid, data['version'], directory, entry, source, tuple(dependencies),
        spec.get('default_enabled', False), host_scope, kind, interface_mode,
        tuple(data_scope), singleton, version_policy, tuple(required_permissions),
        governance, data, monitoring,
    )


# 通用适配器 factory（资源/配置插件共用）由 runtime 自身提供，属可信装载（决定账 #50）
_TRUSTED_FACTORY_PREFIXES = ('dsh_plugin_runtime.',)


def load_factory(manifest):
    if manifest.metadata.get('hosting', {}).get('execution', {}).get('mode') == 'process':
        from .process_transport import create_process_plugin
        return create_process_plugin
    module_name, function_name = manifest.entrypoint.split(':')
    path = str(manifest.python_path)
    if path not in sys.path:
        sys.path.insert(0, path)
    module = importlib.import_module(module_name)
    mod_file = Path(module.__file__).resolve()
    if not (mod_file.is_relative_to(manifest.python_path)
            or any(module_name.startswith(p) for p in _TRUSTED_FACTORY_PREFIXES)):
        raise HostError('module_path_conflict')
    factory = getattr(module, function_name)
    if not callable(factory):
        raise HostError('invalid_factory')
    return factory


class PluginHost:
    def __init__(self, plugins_dir, data_dir, *, services=None, processes=None, factory_loader=None,
                 credentials=None, sql_gateway=None, workspace_dir=None, artifact_root=None):
        self.artifact_root = artifact_root
        self.plugins_dir = Path(plugins_dir).resolve()
        self.workspace_dir = Path(workspace_dir).resolve() if workspace_dir is not None else self.plugins_dir.parent
        self.data_dir = Path(data_dir).resolve()
        self.services = services if services is not None else {}
        from .call_progress import CallProgressService
        self.services.setdefault('call_progress',CallProgressService())
        self.services.setdefault('call_progress_v2',CallProgressService(version=2))
        self.services.setdefault('call_progress_v3',CallProgressService(version=3))
        self.processes = processes or ProcessSupervisor()
        self.factory_loader = factory_loader or load_factory
        self.credentials = credentials
        self.sql_gateway = sql_gateway
        self.manifests, self.instances, self.factories, self.states = {}, {}, {}, {}
        self._registered_sources, self._loaded_sources, self._factory_manifests = {}, {}, {}
        self._source_errors = {}
        self.roots = set()
        self._configured_roots = set()
        self._lock_file = None
        self._closed = False
        self._started = False
        self._busy = False
        self._stop = threading.Event()
        self._thread = None
        self._guard = threading.RLock()
        self._attempts, self._retry_at = {}, {}

    def _state(self, pid, state, error=None):
        m = self.manifests.get(pid)
        self.states[pid] = {'state': state, 'error': error,
            'version': m.version if m else None,
            'host_instance_scope': m.host_instance_scope if m else None,
            'kind': m.kind if m else None}

    def _acquire(self):
        if self._lock_file:
            return
        self.data_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        lock = (self.data_dir / '.host.lock').open('a+')
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            lock.close()
            raise HostError('host_already_running') from None
        self._lock_file = lock

    def reserve(self):
        """Acquire singleton ownership before shared services are started."""
        with self._guard:
            if self._closed:
                raise HostError('host_closed')
            self._acquire()

    def discover(self):
        # R4（2026-09-25 独立评审）：先全量收集，重复 plugin_id 明确报冲突，
        # 拒绝该 ID 所有候选进入可执行集（不按目录扫描顺序静默覆盖）。
        found: dict[str, list[tuple[Path, Manifest]]] = {}
        failures = {}
        for path in sorted(self.plugins_dir.glob('*/plugin.json')):
            if path.parent.is_symlink() or not path.resolve().is_relative_to(self.plugins_dir):
                failures[path.parent.name] = 'invalid_manifest'
                continue
            try:
                manifest = read_manifest(path)
            except HostError as exc:
                # 保留具体错误码（tenant_scope_unsupported / legacy_field_rejected 等），供 inventory 可见
                failures[path.parent.name] = str(exc)
                continue
            except Exception:
                failures[path.parent.name] = 'invalid_manifest'
                continue
            if manifest is None:
                continue
            found.setdefault(manifest.plugin_id, []).append((path.parent, manifest))
        # F2（2026-09-26 独立复验）：discover 是「发现快照替换」——每次重扫重建 manifests，
        # 不保留上一轮失效/冲突/移除的旧候选。唯一、合法候选才进入可执行清单。
        with self._guard:
            previous_sources = self._registered_sources.copy()
        manifests, registered_sources, source_errors = {}, {}, {}
        for pid, items in found.items():
            if len(items) > 1:
                dirs = sorted(d.name for d, _ in items)
                failures[pid] = f"duplicate_plugin_id: {', '.join(dirs)}"
                continue
            directory, manifest = items[0]
            snapshot = manifest_source_snapshot(manifest.metadata)
            callback = self.services.get('record_plugin_sources')
            try:
                if callable(callback):
                    callback(deepcopy(snapshot))
                registered_sources[pid] = snapshot
            except Exception:
                # A storage outage is not removal or invalid shipped code.
                source_errors[pid] = 'source_registration_unavailable'
                if pid in previous_sources:
                    registered_sources[pid] = previous_sources[pid]
            manifests[pid] = manifest
        # 原子发布完整发现结果。外部/可重入来源回调只会看到上一份完整登记，
        # 调用授权不能看到 clear 或逐项回填期间丢失的权限要求。
        with self._guard:
            self.manifests = manifests
            self._registered_sources = registered_sources
            self._source_errors = source_errors
            for pid, error in failures.items():
                self._state(pid, 'failed', error)
            for pid in manifests:
                if pid not in self.instances:
                    self._state(pid, 'stopped')
            # F2：停止本轮已移除/冲突插件残留的实例，防止继续被调用。
            for pid in list(self.instances):
                if pid not in manifests:
                    try:
                        self._stop_one(pid)
                    except HostError:
                        pass

    def _context_service_inputs(self, pid):
        """Pure filtering shared by context creation and startup supply projection."""
        services = dict(self.services)
        services.pop('_public_services', None)
        if isinstance(services.get('record'), dict):
            services['record'] = {
                key: gateway for key, gateway in services['record'].items()
                if getattr(getattr(gateway, 'scope', None), 'plugin_id', None) == pid
            }
        # Existing migration bridge: only its original initialization owner may receive it.
        if pid != 'memory':
            services.pop('memory_legacy_snapshot', None)
        if pid != 'backup':
            for key in ('backup_registry', 'backup_cipher', 'backup_identity'):
                services.pop(key, None)
        return services

    def _compatibility_hook_visibility(self, pid, manifest, key, optional):
        """Presence only. Never construct a context, client, or call a provider."""
        unknown = {'status': 'unverified', 'visibility': 'unverified'}
        if manifest.metadata.get('hosting', {}).get('execution', {}).get('mode', 'in_process') != 'in_process':
            return unknown
        instance = self.instances.get(pid)
        if instance is not None:
            # Do not execute arbitrary context/service properties during inspection.
            context = getattr(instance, '__dict__', {}).get('context')
            services = getattr(context, '__dict__', {}).get('services')
            if not isinstance(services, (dict, MappingProxyType)):
                return unknown
            status = 'injected' if services.get(key) is not None else 'optional_absent' if optional else 'not_injected'
            return {'status': status, 'visibility': 'loaded_context'}
        # Future context creation may synthesize a backup client. Do not create one to inspect it.
        if key == 'backup' and pid != 'backup' and self.services.get('backup_registry') is not None:
            return unknown
        services = self._context_service_inputs(pid)
        status = 'startup_available' if services.get(key) is not None else 'optional_absent' if optional else 'not_injected'
        if key in self.services and key not in services:
            status = 'not_injected'
        return {'status': status, 'visibility': 'startup_supply'}

    def _context(self, pid, manifest=None):
        manifest = manifest or self.manifests[pid]
        directory = self.data_dir / pid
        directory.mkdir(exist_ok=True, mode=0o700)
        if directory.is_symlink():
            raise HostError('invalid_data_directory')
        services = self._context_service_inputs(pid)
        try:
            catalog_for(self.services).validate(manifest.metadata, self._service_peers(manifest),
                mode=manifest.metadata.get('hosting', {}).get('execution', {}).get('mode', 'in_process'))
        except ServiceContractError as exc:
            raise HostError(str(exc)) from None
        registry = self.services.get('backup_registry')
        if pid != 'backup' and registry is not None:
            from .backup import backup_registry
            services['backup'] = backup_registry(registry).client(pid)
        context = HostContext(pid, manifest.plugin_dir, directory,
            MappingProxyType({key: self.instances[key] for key in manifest.dependencies if key in self.instances}),
            MappingProxyType(services), self.processes,
            manifest=replace(manifest, metadata=deepcopy(manifest.metadata)), credentials=self.credentials, sql_gateway=self.sql_gateway,
            workspace_dir=self.workspace_dir, artifact_root=self.artifact_root)
        return context

    def _required_dependencies(self, manifest):
        optional=parse_optional_dependencies(manifest.metadata)
        required_interfaces=set((parse_interfaces(manifest.metadata) or {}).get('consumes',()))-set(optional['interfaces'])
        result=[]
        for dependency in manifest.dependencies:
            peer=self._factory_manifests.get(dependency) if dependency in self.instances else self.manifests.get(dependency)
            provides=set((parse_interfaces(peer.metadata) or {}).get('provides',())) if peer else set()
            if dependency not in optional['plugins'] or provides & required_interfaces:
                result.append(dependency)
        return result

    def _service_peers(self, manifest, *, strict=True):
        peers = {}
        for pid in manifest.dependencies:
            peer = self._factory_manifests.get(pid) if pid in self.instances else self.manifests.get(pid)
            if peer is None:
                continue
            declared = parse_interfaces(peer.metadata)
            for interface in (declared or {}).get('provides', ()):
                if interface in peers or interface in catalog_for(self.services).descriptors:
                    if strict:
                        raise ServiceContractError('duplicate_service_provider')
                    previous = peers.get(interface, {'providers': ['platform']})
                    providers = previous.get('providers') or [previous['plugin_id']]
                    peers[interface] = {'plugin_id': None, 'state': 'conflict', 'providers': sorted(set(providers + [pid]))}
                else:
                    peers[interface] = {'plugin_id': pid, 'state': self.states.get(pid, {}).get('state')}
        return peers

    def public_services(self, pid):
        with self._guard:
            return self._public_services(pid)

    def _public_services(self, pid):
        """Safe projection of loaded manifest and live binding facts; never service values."""
        registered = self.manifests.get(pid)
        if registered is None:
            raise KeyError(pid)
        loaded = self._factory_manifests.get(pid) if pid in self.instances else None
        manifest = loaded or registered
        services = dict(self.services)
        services.pop('_public_services', None)
        if pid != 'backup':
            for key in ('backup_registry', 'backup_cipher', 'backup_identity'):
                services.pop(key, None)
            if self.services.get('backup_registry') is not None:
                services['backup'] = True  # Presence projection only, no new client side effects.
        declared = parse_interfaces(manifest.metadata)
        state = self.states.get(pid, {}).get('state', 'stopped')
        return {'plugin_id': pid, 'registered_version': registered.version,
                'loaded_version': loaded.version if loaded else None,
                'state': state, 'mode': 'declared' if declared is not None else 'compatibility',
                'declared': {key: list(value) for key, value in (declared or {}).items()},
                'bindings': catalog_for(self.services).bindings(manifest.metadata, services, state=state,
                    credentials=self.credentials, peers=self._service_peers(manifest, strict=False),
                    mode=manifest.metadata.get('hosting', {}).get('execution', {}).get('mode', 'in_process')),
                'error': self.states.get(pid, {}).get('error') if self.states.get(pid, {}).get('error') in {
                    'unknown_service', 'service_version_mismatch', 'duplicate_service_provider', 'service_transport_unsupported',
                    'startup_budget_exhausted', 'plugin_start_failed', 'dependency_unavailable'} else None,
                'health_verified': False}

    def _start_one(self, pid, visiting=None, *, manifest_override=None):
        if self.states.get(pid, {}).get('state') == 'quarantined':
            return False
        if pid in self.instances:
            return True
        if self._closed or pid not in self.manifests:
            return False
        if self._attempts.get(pid, 0) >= 3:
            return False
        if self._retry_at.get(pid, 0) > time.monotonic():
            return False
        if visiting is None:
            try:
                graph={**self.manifests, **{key:value for key,value in self._factory_manifests.items() if key in self.instances}}
                if manifest_override is not None:graph[pid]=manifest_override
                validate_dependency_cycles(graph, [pid])
            except ServiceContractError:
                self._state(pid, 'failed', 'dependency_cycle')
                return False
        visiting = set() if visiting is None else visiting
        if pid in visiting:
            self._state(pid, 'failed', 'dependency_cycle')
            return False
        visiting.add(pid)
        manifest = manifest_override or self.manifests[pid]
        bound = self._factory_manifests.get(pid)
        if pid in self.factories and bound is not None and manifest_source_snapshot(bound.metadata) != manifest_source_snapshot(manifest.metadata):
            self._state(pid, 'failed', 'manifest_reload_required')
            return False
        self._state(pid, 'starting')
        for dependency in self._required_dependencies(manifest):
            if not self._start_one(dependency, visiting):
                self._state(pid, 'failed', 'dependency_unavailable')
                visiting.remove(pid)
                return False
        visiting.remove(pid)
        instance = None
        try:
            self._attempts[pid] = self._attempts.get(pid, 0) + 1
            snapshot = manifest_source_snapshot(manifest.metadata)
            factory = self.factories.get(pid) or self.factory_loader(manifest)
            self.factories[pid] = factory
            self._factory_manifests[pid] = replace(manifest, metadata=deepcopy(manifest.metadata))
            context = self._context(pid, manifest)
            instance = factory(context)
            instance.start()
            health = instance.health()
            if not isinstance(health, dict) or health.get('state') not in ('ready', 'degraded'):
                raise HostError('plugin_not_ready')
            registry = self.services.get('backup_registry')
            if registry is not None and pid != 'backup':
                from .backup import backup_registry
                backup_registry(registry).bind_context(context)
            callback = self.services.get('record_plugin_sources')
            if callable(callback):
                try:
                    callback(deepcopy(snapshot))
                    if manifest_override is None:
                        self._registered_sources[pid] = snapshot
                        self._source_errors.pop(pid, None)
                except Exception:
                    self._source_errors[pid] = 'source_registration_unavailable'
            self.instances[pid] = instance
            self._loaded_sources[pid] = snapshot
            self._state(pid, health['state'], health.get('error'))
            return True
        except Exception as exc:
            service_error = str(exc).split(":", 1)[0] if isinstance(exc, HostError) else ""
            if service_error not in {"unknown_service", "service_version_mismatch", "duplicate_service_provider", "service_transport_unsupported"}:
                service_error = "plugin_start_failed"
            if instance is not None:
                try:
                    instance.close()
                except Exception:
                    pass
            exhausted = self._attempts[pid] >= 3
            # 决定账 #48：短暂故障自动重试（≤3 次，挂载规范 §3.6）；预算耗尽进入 quarantine（隔离），不再重试、不静默回退旧路径
            if exhausted:
                self._state(pid, 'quarantined', 'startup_budget_exhausted')
                self._retry_at.pop(pid, None)
            else:
                self._state(pid, 'failed', service_error)
                self._retry_at[pid] = time.monotonic() + 2 ** self._attempts[pid]
            return False

    def start(self):
        with self._guard:
            if self._started:
                return
            if self._closed:
                raise HostError('host_closed')
            self._acquire()
            self._started = True
            self._busy = True
        try:
            self.discover()
            overrides = {}
            config = self.data_dir / 'disabled.json'
            if config.exists():
                raw = json.loads(config.read_text())
                if isinstance(raw, list):
                    # 兼容旧格式（list of disabled）：default_enabled=True 但被停用
                    overrides = {pid: False for pid in raw}
                elif isinstance(raw, dict):
                    overrides = raw
            self._configured_roots = {pid for pid, m in self.manifests.items() if overrides.get(pid, m.default_enabled)}
            self.roots = {pid for pid in self._configured_roots if self._host_enabled(pid)}
            for pid in sorted(self.roots):
                self._start_one(pid)
        finally:
            self._busy = False

    def start_background(self):
        with self._guard:
            if self._thread and self._thread.is_alive():
                return
            self._thread = threading.Thread(target=self._run, name='dsh-plugin-host', daemon=True)
            self._thread.start()

    def _run(self):
        try:
            self.start()
            while not self._stop.wait(2):
                self.tick()
        except Exception:
            self._state('_host', 'failed', 'host_start_failed')

    def tick(self):
        with self._guard:
            self._tick_locked()

    def _tick_locked(self):
        if self._busy or self._closed:
            return
        self.processes.tick()
        desired = {pid for pid in self._configured_roots if self._host_enabled(pid)}
        if desired != self.roots:
            enabled = desired - self.roots
            self.roots = desired
            required = self._required()
            for pid in reversed(list(self.instances)):
                if pid not in required:
                    self._stop_one(pid)
            for pid in sorted(enabled):
                self._attempts.pop(pid, None)
                self._retry_at.pop(pid, None)
                self._start_one(pid)
        for pid in sorted(self.roots):
            st = self.states.get(pid, {})
            # 决定账 #48：quarantined 不自动重试
            if pid not in self.instances and st.get('state') != 'quarantined' and st.get('error') in ('plugin_start_failed', 'dependency_unavailable'):
                self._start_one(pid)
        for pid, instance in list(self.instances.items()):
            try:
                health = instance.health()
                self._state(pid, health.get('state', 'degraded'), health.get('error'))
            except Exception:
                self._state(pid, 'degraded', 'health_check_failed')

    def get(self, pid):
        instance = self.instances.get(pid)
        if instance is None:
            raise HostError('plugin_unavailable')
        return instance

    def call(self, plugin_id, operation, payload, principal=None, config=None, cancel_event=None, *, origin=None, usage_kind=None, call_id=None, attempt=1):
        from .governance_usage import UsageWindow, active_plugin, caller_origin, active_usage_kind, active_call_id, active_attempt, observation
        usage_kind, call_id, attempt = observation(usage_kind, call_id, attempt)
        with self._guard:
            if not hasattr(self, '_usage_window'):
                self._usage_window = UsageWindow()
        with self._guard:
            loaded = self._factory_manifests.get(plugin_id)
            started_version = loaded.version if loaded else None
            started_sha256 = (self._loaded_sources.get(plugin_id) or {}).get('manifest_sha256')
            execution_snapshot = (self.instances.get(plugin_id), self.manifests.get(plugin_id), loaded)
        parent = active_plugin.get()
        token = active_plugin.set(plugin_id)
        usage_token = active_usage_kind.set(usage_kind)
        call_token = active_call_id.set(call_id)
        attempt_token = active_attempt.set(attempt)
        started = time.monotonic()
        result = None
        failure = None
        try:
            from .call_source import _host_source_scope, _host_peer_scope
            with self._guard:
                parent_manifest = self._factory_manifests.get(parent) or self.manifests.get(parent)
                parent_label = (getattr(parent_manifest, 'metadata', {}).get('label') or getattr(parent_manifest, 'metadata', {}).get('name')) if parent_manifest else None
            with _host_peer_scope(principal, None, None), _host_source_scope(principal, parent if parent_manifest else None, origin or caller_origin.get(), parent_label):
                result = self._call_unobserved(plugin_id, operation, payload, principal, config, cancel_event, execution_snapshot=execution_snapshot)
            if operation in ('query', 'invoke'):
                from dsh_plugin_sdk.localization import normalize_message_metadata
                result = normalize_message_metadata(result, plugin_id)
            return result
        except Exception as exc:
            failure = type(exc).__name__
            raise
        finally:
            active_plugin.reset(token)
            active_usage_kind.reset(usage_token)
            active_call_id.reset(call_token)
            active_attempt.reset(attempt_token)
            if failure is not None:
                instance = execution_snapshot[0]
                if instance is not None:
                    try:
                        health = instance.health()
                    except Exception:
                        health = {'state': 'degraded', 'error': 'health_check_failed'}
                    with self._guard:
                        if self.instances.get(plugin_id) is instance:
                            self._state(plugin_id, health.get('state', 'degraded'), health.get('error'))
            self._usage_window.record(plugin_id, operation, principal, parent or origin or caller_origin.get(), started,
                                      result, failure, started_version, started_sha256,
                                      usage_kind=usage_kind, call_id=call_id, attempt=attempt)

    def usage_snapshot(self, principal, plugin_id=None, *, since=None, until=None):
        from .governance_usage import UsageWindow
        principal = require_principal(principal)
        with self._guard:
            if not hasattr(self, '_usage_window'):
                self._usage_window = UsageWindow()
        return self._usage_window.snapshot(principal, plugin_id, since=since, until=until)

    def _call_unobserved(self, plugin_id, operation, payload, principal=None, config=None, cancel_event=None, *, execution_snapshot=None):
        """唯一运行调用入口（决定账 #50 + 2026-09-25/26 独立评审 R1/R2）：主程序/HTTP 一律经此调用插件。

        F1 契约顺序：宿主先授权（可信身份 + 登记与执行实例清单的权限并集，用宿主权限词），
        通过后再转换为插件业务身份（原生插件 principal() 映射）；资源/原生两类一致。
        """
        if execution_snapshot is None:
            with self._guard:
                execution_snapshot = (self.instances.get(plugin_id), self.manifests.get(plugin_id),
                                      self._factory_manifests.get(plugin_id))
        instance, manifest, loaded = execution_snapshot
        if instance is None:
            raise HostError('plugin_unavailable')
        if operation not in ('query', 'invoke', 'document'):
            raise HostError('invalid_operation')
        # 移除登记权限不能放开旧实例；新增登记权限立即收紧。清单和实例取同一锁内快照。
        # 两清单均缺失时兼容直设 instance 的测试，不将此路径作为真实装载方式。
        requirements = set(manifest.required_permissions if manifest else ())
        requirements.update(loaded.required_permissions if loaded else ())
        principal = require_principal(principal, requirements)
        from .model_service import model_scope
        with model_scope(self.services.get('models'), principal.tenant_id, principal.account_id, cancel_event=cancel_event, consumer='plugin:'+plugin_id):
            if operation == 'document':
                reader = getattr(instance, 'document', None)
                if not callable(reader):
                    raise HostError('document_not_supported')
                doc = reader(str(payload.get('doc_id') or ''), config)
                return {'ok': doc is not None, 'result': doc, 'error': '' if doc is not None else 'document_not_found'}
            if hasattr(instance, 'call'):
                if getattr(instance, 'supports_cancellation', False):
                    return instance.call(operation, payload, principal, config, cancel_event=cancel_event)
                return instance.call(operation, payload, principal, config)
            # 原生插件（memory/diagnostics/medicare_case）：授权通过后再转换为插件业务身份
            if hasattr(instance, 'principal') and callable(instance.principal):
                principal = instance.principal(principal)
            return getattr(instance, operation)(payload, principal)

    def status(self):
        return {pid: dict(value) for pid, value in self.states.copy().items()}

    def bind_source_recorder(self, callback):
        """Attach a public platform recorder; metadata failures never stop business."""
        if not callable(callback):
            raise ValueError('invalid_source_recorder')
        with self._guard:
            callback = self.services.setdefault('record_plugin_sources', callback)
            for pid in self.manifests:
                try:
                    for snapshot in [self._registered_sources.get(pid), self._loaded_sources.get(pid)]:
                        if snapshot is not None:
                            callback(deepcopy(snapshot))
                    self._source_errors.pop(pid, None)
                except Exception:
                    self._source_errors[pid] = 'source_registration_unavailable'

    def development_sources(self, pid):
        """Detached registered and actually loaded manifests; no configs or paths."""
        with self._guard:
            return deepcopy({'registered': self._registered_sources.get(pid),
                             'loaded': self._loaded_sources.get(pid) if pid in self.instances else None,
                             'error': self._source_errors.get(pid)})

    def manifest_snapshot(self, pid):
        """Detached public registration, actual loaded declaration and runtime facts."""
        with self._guard:
            registered = self.manifests.get(pid)
            if registered is None:
                raise KeyError(pid)
            loaded = self._factory_manifests.get(pid) if pid in self.instances else None
            return deepcopy((registered, loaded, self.states.get(pid, {}),
                             self.development_sources(pid)))

    def inventory(self):
        """完整插件清单（决定账 #50）：manifest 契约字段 + 运行状态，供后台治理面板渲染。"""
        from .localization_metadata import strip_presentation
        out = {}
        for pid, m in self.manifests.items():
            st = self.states.get(pid, {})
            meta = m.metadata or {}
            out[pid] = {
                'plugin_id': pid,
                'label': meta.get('label') or pid,
                'description': meta.get('description') or '',
                'kind': m.kind,
                'interface_mode': m.interface_mode,
                'host_instance_scope': m.host_instance_scope,
                'data_scope': list(m.data_scope),
                'singleton': m.singleton,
                'version_policy': m.version_policy,
                'required_permissions': list(m.required_permissions),
                'governance': dict(m.governance),
                'entrypoint': m.entrypoint,
                'version': m.version,
                'state': st.get('state'),
                'error': st.get('error'),
                'config_schema': meta.get('config_schema') or {},
                'execution': deepcopy(meta.get('hosting', {}).get('execution', {})),
                'public_interfaces': deepcopy(meta.get('hosting', {}).get('public_interfaces', {})),
                'methods': method_catalog(strip_presentation(meta)),
                'loaded_version': self._factory_manifests[pid].version if pid in self.instances and pid in self._factory_manifests else None,
                'independent_publish_enabled': False,
                'has_ui': isinstance(meta.get('hosting'), dict) and isinstance(meta['hosting'].get('ui'), dict),
            }
        return {pid: strip_presentation(row) for pid, row in out.items()}

    def _persist_disabled(self):
        # R17 修复：记录所有偏离 default_enabled 的插件（显式启用或停用），
        # 否则 default_enabled=False 的插件启用后重启会丢状态、又变回停用。
        overrides = {pid: (pid in self._configured_roots) for pid, m in self.manifests.items() if (pid in self._configured_roots) != m.default_enabled}
        temporary = self.data_dir / 'disabled.json.tmp'
        temporary.write_text(json.dumps(overrides))
        os.replace(temporary, self.data_dir / 'disabled.json')

    def _host_enabled(self, pid):
        callback = self.services.get('plugin_enabled')
        try:
            return callback(pid) is True if callable(callback) else True
        except Exception:
            self._state(pid, 'failed', 'host_policy_unavailable')
            return False

    def _required(self):
        result = set()
        def walk(pid):
            if pid in result:
                return
            manifest = (self._factory_manifests.get(pid) if pid in self.instances else None) or self.manifests.get(pid)
            if manifest is None:
                return
            result.add(pid)
            for dependency in self._required_dependencies(manifest):
                walk(dependency)
        for pid in self.roots:
            walk(pid)
        return result

    def _stop_one(self, pid):
        instance = self.instances.pop(pid, None)
        self._loaded_sources.pop(pid, None)
        if instance:
            try:
                instance.close()
            except Exception:
                self._state(pid, 'failed', 'plugin_stop_failed')
                raise HostError('plugin_stop_failed') from None
        self._state(pid, 'stopped')

    def _loaded_file_backend_ready(self, pid):
        """Readiness belongs to a loaded fingerprint, never a newly scanned manifest."""
        loaded = self._loaded_sources.get(pid)
        registered = self._registered_sources.get(pid)
        factory = self._factory_manifests.get(pid)
        instance = self.instances.get(pid)
        if (not isinstance(loaded, dict) or not isinstance(registered, dict)
                or factory is None or instance is None
                or loaded.get('manifest_sha256') != registered.get('manifest_sha256')
                or loaded.get('plugin_version') != factory.version
                or self.states.get(pid, {}).get('state') != 'ready'):
            return False
        peer = self._factory_manifests.get('file_markitdown' if pid == 'file' else 'file')
        if peer is not None:
            actions = factory.metadata.get('actions')
            required = peer.metadata.get('actions')
            if (factory.kind != peer.kind or factory.interface_mode != peer.interface_mode
                    or factory.data_scope != peer.data_scope or factory.required_permissions != peer.required_permissions
                    or not isinstance(actions, list) or not isinstance(required, list)
                    or not all(isinstance(a, str) for a in actions + required)
                    or not set(required).issubset(actions)):
                return False
        try:
            return instance.health().get('state') == 'ready'
        except Exception:
            return False

    def _native_file_replacement_ready(self):
        """Only a platform-verified replacement may release native file protection.

        The callback is trusted HostContext service wiring, never tenant config or
        request data. Platform owns verifying every legacy consumer and dependency.
        No callback means existing deployments keep the original protection.
        """
        pid = 'file_markitdown'
        readiness = self.services.get('file_backend_switch_ready')
        native = self.manifests.get('file')
        replacement = self.manifests.get(pid)
        instance = self.instances.get(pid)
        if not callable(readiness) or native is None or replacement is None or instance is None:
            return False
        if not self._loaded_file_backend_ready(pid):
            return False
        if (replacement.kind != native.kind or replacement.interface_mode != native.interface_mode
                or replacement.data_scope != native.data_scope
                or replacement.required_permissions != native.required_permissions):
            return False
        original_actions = native.metadata.get('actions')
        replacement_actions = replacement.metadata.get('actions')
        if (not isinstance(original_actions, list) or not original_actions
                or not isinstance(replacement_actions, list)
                or not all(isinstance(a, str) for a in original_actions + replacement_actions)
                or not set(original_actions).issubset(replacement_actions)):
            return False
        try:
            if instance.health().get('state') != 'ready':
                return False
            return readiness(pid, self._factory_manifests[pid].version) is True
        except Exception:
            return False

    def _active_dependents(self, pid):
        """Protect dependencies used by loaded instances, not newly scanned declarations."""
        dependents = []
        for key in self.instances:
            if key == pid:
                continue
            manifest = self._factory_manifests.get(key) or self.manifests.get(key)
            if manifest is not None and pid in self._required_dependencies(manifest):
                dependents.append(key)
        return sorted(dependents)

    def disable(self, pid):
        """停用插件。核心基础设施插件保护 + S4 依赖保护：核心插件拒绝禁用，有依赖方也拒绝。"""
        with self._guard:
            if self._busy:
                raise HostError('host_busy')
            # 核心基础设施插件保护：防止误禁用导致对话/文件/知识库功能大面积失效
            if pid in CORE_PLUGINS and not (pid == 'file' and self._native_file_replacement_ready()):
                raise CorePluginProtectedError(pid, 'disabled')
            if pid == 'file_markitdown' and not self._loaded_file_backend_ready('file'):
                raise CorePluginProtectedError(pid, 'disabled')
            # S4 依赖保护：检查是否有其他活跃实例依赖此插件
            dependents = self._active_dependents(pid)
            if dependents:
                raise DependencyInUseError(pid, sorted(dependents))
            self.roots.discard(pid)
            self._configured_roots.discard(pid)
            self._stop_one(pid)
            required = self._required()
            for orphan in reversed(list(self.instances)):
                if orphan not in required:
                    self._stop_one(orphan)
            self._persist_disabled()

    def enable(self, pid):
        with self._guard:
            if self._busy or pid not in self.manifests:
                raise HostError('host_busy_or_unknown_plugin')
            # 决定账 #48：quarantined 插件阻止启用，不得静默绕过
            if self.states.get(pid, {}).get('state') == 'quarantined':
                raise HostError('plugin_quarantined')
            if not self._host_enabled(pid):
                return False
            self.roots.add(pid)
            self._configured_roots.add(pid)
            def reset(key, seen):
                if key in seen or key not in self.manifests:
                    return
                seen.add(key)
                self._attempts.pop(key, None)
                self._retry_at.pop(key, None)
                for dependency in self._required_dependencies(self.manifests[key]):
                    reset(dependency, seen)
            reset(pid, set())
            result = self._start_one(pid)
            self._persist_disabled()
            return result

    def quarantine(self, pid):
        """显式隔离（决定账 #48）：失败插件进入隔离状态，阻止启用，不自动回退旧路径。

        核心基础设施插件拒绝显式隔离（自动失败隔离在 _start_one 内直接落状态，不受此限制）。
        """
        with self._guard:
            if self._busy or pid not in self.manifests:
                raise HostError('host_busy_or_unknown_plugin')
            dependents = self._active_dependents(pid)
            if dependents:
                raise DependencyInUseError(pid, sorted(dependents))
            if pid in CORE_PLUGINS:
                raise CorePluginProtectedError(pid, 'quarantined')
            if pid == 'file_markitdown' and not self._loaded_file_backend_ready('file'):
                raise CorePluginProtectedError(pid, 'quarantined')
            self.roots.discard(pid)
            self._configured_roots.discard(pid)
            instance = self.instances.pop(pid, None)
            if instance:
                try:
                    instance.close()
                except Exception:
                    pass
            self._state(pid, 'quarantined', 'quarantined')
            self._persist_disabled()

    def recover(self, pid):
        """从隔离恢复：清状态、清重试预算，允许重新启用。"""
        with self._guard:
            if self._busy or pid not in self.manifests:
                raise HostError('host_busy_or_unknown_plugin')
            instance=self.instances.get(pid)
            if instance is not None and instance.health().get('state') not in ('ready','degraded'):
                self._stop_one(pid)
            self._attempts.pop(pid, None)
            self._retry_at.pop(pid, None)
            self._state(pid, 'stopped')
            self._configured_roots.add(pid)

    def replace(self, pid, factory, *, data_compatible=False):
        """Trusted release tooling only. No schema rollback is implied."""
        with self._guard:
            if not data_compatible or self._busy or not callable(factory):
                raise HostError('compatible_upgrade_required')
            if self._active_dependents(pid):
                raise HostError('dependency_upgrade_requires_draining')
            if pid not in self.instances:
                raise HostError('plugin_unavailable')
            old_factory = self.factories[pid]
            old_manifest = self._factory_manifests[pid]
            self._stop_one(pid)
            self._attempts.pop(pid, None)
            self._retry_at.pop(pid, None)
            self.factories[pid] = factory
            self._factory_manifests[pid] = replace(self.manifests[pid], metadata=deepcopy(self.manifests[pid].metadata))
            if self._start_one(pid):
                return True
            self.factories[pid] = old_factory
            self._factory_manifests[pid] = old_manifest
            self._attempts.pop(pid, None)
            self._retry_at.pop(pid, None)
            self._start_one(pid, manifest_override=old_manifest)
            return False

    def close(self):
        self._stop.set()
        self._closed = True
        if self._thread and self._thread is not threading.current_thread():
            self._thread.join()
        for pid in reversed(list(self.instances)):
            try:
                self._stop_one(pid)
            except HostError:
                pass
        self.processes.close()
        if self._lock_file:
            fcntl.flock(self._lock_file, fcntl.LOCK_UN)
            self._lock_file.close()
            self._lock_file = None


def bind_call_observation(host, plugin_id, principal):
    """Public transient guard for the current loaded call; creates no authority."""
    principal=require_principal(principal)
    identity=(principal.tenant_id,principal.account_id,frozenset(principal.permissions))
    def snapshot():
        reader=getattr(host,'manifest_snapshot',None)
        if callable(reader):
            registered,loaded,state,sources=reader(plugin_id)
            if loaded is None:raise HostError('stream_binding_changed')
            if getattr(host,'native_lifecycle',False):
                if (state.get('invocation_ready') is not True
                        or state.get('execution_admission',{}).get('invocation_ready') is not True
                        or state.get('observation',{}).get('status')!='fresh'
                        or type(state.get('desired_enabled')) is not bool or state.get('effective_enabled') is not True):
                    raise HostError('stream_binding_changed')
            elif any(state.get(key) is False for key in ('desired_enabled','effective_enabled','invocation_ready')):
                raise HostError('stream_binding_changed')
            instance=state.get('instance') or {}
            generation=(state.get('execution_instance_id'),instance.get('instance_id'),instance.get('generation'))
            if all(value is None for value in generation):
                value=getattr(host,'instances',{}).get(plugin_id)
                if value is None:raise HostError('stream_binding_unavailable')
                generation=(id(value),id(getattr(value,'authorization_generation',None)))
            if getattr(host,'native_lifecycle',False):generation=(*generation,state['desired_enabled'],state['effective_enabled'])
            manifests=(registered,loaded)
        else:
            value=getattr(host,'instances',{}).get(plugin_id)
            if value is None:raise HostError('stream_binding_unavailable')
            generation=(id(value),id(getattr(value,'authorization_generation',None)))
            manifests=(getattr(host,'manifests',{}).get(plugin_id),getattr(host,'_factory_manifests',{}).get(plugin_id))
        requirements=set()
        for manifest in manifests:
            if manifest is not None:requirements.update(getattr(manifest,'required_permissions',()) or ())
        return generation,manifests,requirements
    generation,manifests,requirements=snapshot()
    require_principal(principal,requirements)
    def check(current_principal):
        current_principal=require_principal(current_principal)
        if (current_principal.tenant_id,current_principal.account_id,frozenset(current_principal.permissions))!=identity:
            raise PermissionError('stream_authorization_changed')
        current_generation,current_manifests,current_requirements=snapshot()
        require_principal(current_principal,current_requirements)
        if current_generation!=generation or current_manifests!=manifests:
            raise HostError('stream_binding_changed')
        return True
    return check
