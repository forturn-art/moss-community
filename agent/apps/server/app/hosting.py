"""Public authenticated plugin-call entry (decision 50).

The selected native runtime supplies the single Cordis-backed facade. Calls keep
trusted Principal/configuration scopes; the legacy host is frozen compatibility
code and must not be constructed as a fallback by the native startup.
"""
from __future__ import annotations

import json
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path
from .platform_paths import workspace_root
from .panel_catalog import project_surface_panels

from dsh_plugin_runtime.adapters import principal_from_account
from dsh_plugin_runtime.governance_usage import caller_origin
from dsh_plugin_runtime.host import RETIRED_PLUGIN_IDS, is_retired_plugin, Principal, HostError

_host = None

# 模块级 Store 单例缓存：plugin_assets() 是高频只读接口，若每次调用 new Store 会各开一条
# SQLite 连接且从不关闭 → 文件描述符耗尽（Errno 24 Too many open files），拖垮整个后端（上传/识别全失败）。
_store_instances: dict = {}


def _cached_store(cls):
    key = cls.__name__
    inst = _store_instances.get(key)
    if inst is None:
        inst = cls()
        _store_instances[key] = inst
    return inst


def plugin_code_dir_map() -> dict[str, Path]:
    """plugin_type → 代码目录 映射（单次扫描 plugins/*/plugin.json）。

    plugin_type 与目录名不总一致（如 policy-library → policy_library），因此按 plugin.json 内
    plugin_type 精确匹配，而非目录名替换。绝不包含 _runtime / 顶层框架文件。
    """
    m: dict[str, Path] = {}
    root = workspace_root() / "plugins"
    if not root.is_dir():
        return m
    for d in sorted(root.iterdir()):
        if not d.is_dir() or d.name.startswith("_"):
            continue
        pj = d / "plugin.json"
        if not pj.exists():
            continue
        try:
            meta = json.loads(pj.read_text(encoding="utf-8"))
        except Exception:
            continue
        pid = meta.get("plugin_type")
        if pid:
            m[pid] = d
    return m


def plugin_code_dir(plugin_id: str) -> Path | None:
    """定位 plugin_id 对应的代码目录（单插件查找）。"""
    return plugin_code_dir_map().get(plugin_id)


def bind_host(host) -> None:
    """Bind the one selected public runtime facade at application startup."""
    global _host
    _host = host
    # The shared runtime calls a public platform service, never imports app stores.
    if hasattr(host, 'bind_source_recorder'):
        from .store import PluginStore
        host.bind_source_recorder(_cached_store(PluginStore).record_development_sources)


def get_host():
    if _host is None:
        raise RuntimeError('plugin_host_not_bound')
    return _host


def catalog_excluded_plugin_ids() -> frozenset[str]:
    """Stable IDs removed by the current catalog or the legacy deletion tombstones."""
    host = _host
    if getattr(host, 'native_lifecycle', False) is not True:
        return RETIRED_PLUGIN_IDS
    from fastapi import HTTPException
    from dsh_plugin_runtime.native_process import NativeSDKError
    observe = getattr(host, 'withdrawn_plugin_ids', None)
    try:
        if not callable(observe):
            raise RuntimeError('catalog_observer_unavailable')
        return RETIRED_PLUGIN_IDS | observe()
    except (NativeSDKError, RuntimeError):
        raise HTTPException(503, detail='plugin_runtime_unavailable') from None


def current_resource_rows(rows):
    """Filter one resource projection against one catalog observation."""
    excluded = catalog_excluded_plugin_ids()
    return [row for row in rows if row.plugin not in excluded]


def principal_from(account):
    """从 get_current_account 结果构造可信 Principal（唯一来源 = 登录会话）。"""
    return principal_from_account(account)


def configuration_token(plugin_id: str, principal: Principal) -> str:
    """Internal cache identity reads the same tenant settings service as hosted calls."""
    if not isinstance(principal, Principal):
        raise PermissionError('trusted_principal_required')
    if _host is None:
        raise RuntimeError('plugin_host_not_bound')
    settings = _host.services.get('plugin_settings')
    if settings is None:
        raise RuntimeError('plugin_settings_unavailable')
    state = settings.get_state(plugin_id, principal.tenant_id)
    if state is None:
        raise RuntimeError('plugin_settings_unavailable')
    # Existing public supply revisions include the actual centralized engine,
    # endpoint and credential identity. Return only the opaque revision.
    supply = (_host.services.get('config_supply') or {}).get(f'{plugin_id}-config')
    if supply is not None:
        snapshot = supply.read(principal)
        revision = snapshot.get('revision')
        if not isinstance(revision, str) or not revision:
            raise RuntimeError('configuration_revision_unavailable')
        state = {'settings':state, 'supply_revision':revision}
    return json.dumps(state, sort_keys=True, ensure_ascii=False)


def system_principal():
    """平台级内部操作的受信 principal（附件解析/后台检索等无用户会话的内部调用）。"""
    return principal_from_account({"tenant_id": "platform", "account_id": "system", "permissions": ["platform:admin"]})


def call(plugin_id: str, operation: str, payload: dict, principal=None, config: dict | None = None, *, cancel_event=None):
    """唯一运行调用入口：主程序资源/系统插件调用一律经此。

    决定账 #52 R5：host 未绑定时 fail closed——不降级直接实例化插件执行（避免无身份调用旁路）。
    业务运行路径（serve.py）始终已 bind；测试/独立脚本需受控降级时由测试自行 monkeypatch。
    """
    if _host is None:
        raise RuntimeError("plugin_host_not_bound")
    if operation == 'query':
        manifest = getattr(_host, 'manifests', {}).get(plugin_id)
        metadata = getattr(manifest, 'metadata', {}) or {}
        interfaces = (metadata.get('hosting') or {}).get('public_interfaces') or metadata.get('public_interfaces') or {}
        provides = interfaces.get('provides') or []
        # invoke is the primary entry, not proof of a legacy query alias. Respect
        # explicit dual contracts (e.g. professional query+invoke plugins), and
        # leave manifests without public contracts on their existing path.
        if (getattr(manifest, 'interface_mode', None) == 'invoke' and provides
                and not any('.query.' in interface for interface in provides)):
            raise HostError('query_not_supported_use_declared_methods')
    from dsh_plugin_runtime.outputs import bind_published_outputs
    with bind_published_outputs(plugin_id,principal,_host.services.get('outputs')):
        return _host.call(plugin_id, operation, payload, principal, config, cancel_event=cancel_event, origin=caller_origin.get() or 'main_program')


def call_interface(interface: str, operation: str, payload: dict, principal=None, *, cancel_event=None, resource_store=None):
    """Trusted main entry; plugins must use their declared peer-call service.

    The public SDK selects a unique provider from the existing declarations.
    Ordinary call() remains responsible for authorization/runtime/cancellation.
    No interface or payload can choose a different trusted caller identity.
    resource_store is a trusted Python-only store adapter, never request data;
    when supplied, preserve its first visible formal resource/configuration.
    """
    if resource_store is not None:
        return call_first_formal_resource(interface, operation, payload, principal,
                                          resource_store, cancel_event=cancel_event)
    from dsh_plugin_runtime.interface_resolution import resolve_main_interface
    if _host is None:
        raise RuntimeError("plugin_host_not_bound")
    provider = resolve_main_interface(_host, interface, operation, principal)
    token = caller_origin.set('main_program')
    try:
        return call(provider, operation, payload, principal, cancel_event=cancel_event)
    finally:
        caller_origin.reset(token)


def call_first_formal_resource(interface: str, operation: str, payload: dict, principal,
                               resource_store, *, cancel_event=None):
    """Trusted main adapter for the first visible published resource.

    Use the store's existing visibility/order and its active configuration, never
    request-supplied configuration. No source returns None; provider selection,
    authorization, availability and cancellation still use the public SDK/call.
    This preserves existing first-resource behavior rather than selecting a new
    default or converting multiple configured resources into an error.
    """
    from dsh_plugin_runtime.interface_resolution import resolve_main_interface
    if _host is None:
        raise RuntimeError("plugin_host_not_bound")
    provider = resolve_main_interface(_host, interface, operation, principal)
    resource = next((r for r in resource_store.list_all()
                     if r.plugin == provider and r.active_version_no > 0), None)
    if resource is None:
        return None
    active = resource_store.active_spec(resource.id)
    if active is None or active[1].plugin != provider:
        raise HostError('resource_binding_unavailable')
    token = caller_origin.set('main_program')
    try:
        return call(provider, operation, payload, principal, active[1].config,
                    cancel_event=cancel_event)
    finally:
        caller_origin.reset(token)


def call_capability(capability_id: str, payload: dict, principal=None, tenant: str = "default",
                    key_requirement: str = "", cancel_event=None):
    """能力运行唯一入口（决定账 #51 装配层重构）：能力运行也经 hosting facade 统一。

    能力是动态定义对象（capabilities.db），编排逻辑（resolve_resources + compose_task + LLM）
    保持在主程序 _run_capability 内不动，这里只做「调用关系」统一——延迟 import 避免循环依赖。
    """
    from .auth import account_context
    from .business_access import require_capability_use
    account = account_context(getattr(principal, "account_id", ""))
    if not account or account.get("tenant_id") != getattr(principal, "tenant_id", None):
        raise PermissionError("trusted_current_account_required")
    from .main import _run_capability, store
    require_capability_use(account, capability_id, store)
    return _run_capability(capability_id, payload, account["tenant_id"], key_requirement, cancel_event, principal_from(account))


def plugin_default_config(plugin_id: str) -> dict:
    """读插件默认配置（启动初始化用）：从 manifest 元数据，不实例化插件。

    优先 plugin.json 顶层 default_config；否则从 config_schema 的 default 聚合。
    """
    host = get_host()
    manifest = host.manifests.get(plugin_id)
    if manifest is None or not manifest.metadata:
        return {}
    return default_config_from_meta(manifest.metadata)


def default_config_from_meta(meta: dict) -> dict:
    """从插件元数据（plugin.json）静态读默认配置，不依赖 host、不实例化。"""
    if not isinstance(meta, dict):
        return {}
    if isinstance(meta.get('default_config'), dict):
        return dict(meta['default_config'])
    schema = meta.get('config_schema') or {}
    if isinstance(schema, dict):
        return {k: v.get('default') for k, v in schema.items() if isinstance(v, dict) and 'default' in v}
    return {}


_readiness_scope = ContextVar('plugin_readiness_assembly', default=None)


@contextmanager
def plugin_readiness_scope():
    """Share only one pure, nested assembly's public readiness observation."""
    if _readiness_scope.get() is not None:
        yield
        return
    token = _readiness_scope.set({})
    try:
        yield
    finally:
        _readiness_scope.reset(token)


def plugin_readiness_observation(plugin_id: str) -> dict | None:
    """The unchanged native facade's public receipt, shared within one assembly.

    None retains legacy/custom readiness contracts; an absent native receipt is
    an explicit unknown observation, never fabricated ACTIVE or failed state.
    """
    host = get_host()
    native = getattr(host, 'can_invoke', None)
    from dsh_plugin_runtime.cordis_host import CordisHostFacade
    if (not isinstance(host, CordisHostFacade)
            or getattr(native, '__func__', None) is not CordisHostFacade.can_invoke):
        return None
    scope = _readiness_scope.get()
    if scope is None:
        states = host.status()
    else:
        if scope.get('host') is not host:
            scope.clear()
            scope['host'] = host
            try:
                scope['states'] = host.status()
            except Exception as error:
                scope['error'] = error
        if 'error' in scope:
            raise scope['error']
        states = scope['states']
    return states.get(plugin_id, {'state': None,
        'observation': {'status': 'unknown', 'reason': 'missing_receipt'}})


def plugin_ready(plugin_id: str) -> bool:
    """插件是否就绪（hosting 状态与实际执行准入）。"""
    host = get_host()
    observation = plugin_readiness_observation(plugin_id)
    if observation is not None:
        return observation.get('invocation_ready', False)
    native = getattr(host, 'can_invoke', None)
    return native(plugin_id) if callable(native) else host.status().get(plugin_id, {}).get('state') == 'ready'


def plugin_kind(plugin_id: str) -> str:
    """Read declared kind from the host, then the existing static manifest path.

    Capability pre-retrieval uses this before invoking resources. Static lookup
    only validates declarations; it never imports a plugin factory or starts it.
    Unknown/invalid declarations retain the historical retrieval default.
    """
    if _host is not None:
        manifest = _host.manifests.get(plugin_id)
        if manifest is not None:
            return manifest.kind
    directory = plugin_code_dir(plugin_id)
    if directory is not None:
        from dsh_plugin_runtime.host import read_manifest
        try:
            manifest = read_manifest(directory / 'plugin.json')
        except (OSError, ValueError, HostError):
            manifest = None
        if manifest is not None:
            return manifest.kind
    return 'retrieval'


def system_category(interface_mode: str | None) -> str:
    """未显式分类的托管插件保持未分类，不按接口模式创建治理分组。"""
    return ""


def _plugin_description_override(asset_id: str) -> str:
    """读 plugin 表的描述覆盖值（后台可改）；无覆盖返回空串。"""
    try:
        from .store import PluginStore
        rec = _cached_store(PluginStore).get(asset_id)
        return (rec.get("description") or "").strip() if rec else ""
    except Exception:
        return ""


def _plugin_name_override(asset_id: str) -> str:
    """读 plugin 表的名称覆盖值（后台可改，系统/对话插件改名后覆盖宿主 label）；无覆盖返回空串。"""
    try:
        from .store import PluginStore
        rec = _cached_store(PluginStore).get(asset_id)
        return (rec.get("name") or "").strip() if rec else ""
    except Exception:
        return ""


def _public_plugin_explanation(manifest) -> dict | None:
    metadata = manifest if isinstance(manifest, dict) else getattr(manifest, "metadata", None)
    explanation = metadata.get("explanation") if isinstance(metadata, dict) else None
    if not isinstance(explanation, dict):
        return None
    from dsh_plugin_runtime.localization_metadata import EXPLANATION_FIELDS
    public = {}
    for key in (*EXPLANATION_FIELDS, "steps"):
        value = explanation.get(key)
        if isinstance(value, str) and 0 < len(value) <= 2000:
            public[key] = value
        elif (isinstance(value, list) and len(value) <= 16
                and all(isinstance(text, str) and 0 < len(text) <= 2000 for text in value)):
            public[key] = list(value)
    return public or None


def manifest_has_front(manifest) -> bool:
    """Trusted UI declaration only; runtime admission and account access are separate."""
    metadata = getattr(manifest, 'metadata', {}) or {}
    ui = metadata.get('hosting', {}).get('ui', {}) or {}
    return all(isinstance(ui.get(key), str) and bool(ui[key].strip()) for key in ('module', 'front'))


def _surface_panels(metadata, owner=None):
    """maintenance：投影 hosting.surface.panels 的公共声明供前端装配面板。

    只放面板身份与引用形状；不输出配置、凭据或私有实现字段。
    """
    hosting = metadata.get("hosting") if isinstance(metadata, dict) else None
    surface = (hosting or {}).get("surface") if isinstance(hosting, dict) else None
    return project_surface_panels(surface, owner)


def plugin_assets() -> list[dict]:
    """统一插件资产清单（决定账 #41/#51）：实时聚合 系统插件 + 能力 + 资源 + 工具。

    用 kind（内部类型）区分：system / capability / resource / tool。
    任务不是插件——任务管理（「自动化任务」工具）才是插件，具体任务实例不进清单。
    category组织分类；governance_scope仅投影唯一分类真源，不推断业务归属。
    """
    out: list[dict] = []
    try:
        from .store import CapabilityStore, PluginStore, ResourceStore, ToolStore
    except Exception:
        return out
    _plugin_store = _cached_store(PluginStore)

    code_dirs = plugin_code_dir_map()

    # 资源 = 插件：资源表是资源的「分类/标签/图标」真源，按 plugin 字段与托管清单合并（决定账 #41）
    resources = {r.plugin: r for r in _cached_store(ResourceStore).list_all(include_archived=True)}
    emitted_resource_ids: set[str] = set()
    tools = _cached_store(ToolStore).list_all()
    tool_keys = {t.get("front_key") for t in tools}
    hosted_tools: dict[str, dict] = {}

    # 托管插件（hosting inventory）：资源插件并入资源分类，其他保留已保存/声明分类。
    # 收集已废弃插件 ID（plugin.json 里 deprecated=true），列表时跳过
    _deprecated_plugins: set[str] = set(RETIRED_PLUGIN_IDS)
    declared_explanations = {}
    for pid_dir, pdir in code_dirs.items():
        pj = pdir / "plugin.json"
        if pj.exists():
            try:
                import json as _json
                pj_data = _json.loads(pj.read_text(encoding="utf-8"))
                if is_retired_plugin(pid_dir, pj_data):
                    _deprecated_plugins.add(pid_dir)
                elif pj_data.get("plugin_type") == pid_dir:
                    declared_explanations[pid_dir] = _public_plugin_explanation(pj_data)
            except Exception:
                pass

    native = getattr(_host, 'native_lifecycle', False) is True
    if _host is not None:
        try:
            inventory = _host.inventory()
            if native:
                _deprecated_plugins.update(catalog_excluded_plugin_ids())
        except Exception:
            if not native:
                raise
            from fastapi import HTTPException
            raise HTTPException(503, detail='plugin_runtime_unavailable') from None
        for pid, s in inventory.items():
            if pid in _deprecated_plugins:
                continue  # 跳过已废弃插件
            manifest = getattr(_host, "manifests", {}).get(pid)
            base = {
                "id": pid, "state": s.get("state"), "error": s.get("error"),
                **({key: s.get(key) for key in ("instance", "observation", "availability", "access",
                    "entry_id", "desired_enabled", "effective_enabled", "retired",
                    "execution_admission", "invocation_ready", "deployment")} if native else {}),
                **({"native_state": s.get("state")} if native else {}),
                "front_available": manifest_has_front(manifest),
                "interface_mode": s.get("interface_mode"), "has_ui": s.get("has_ui"),
                "plugin_kind": s.get("kind"), "governance": s.get("governance") or {},
                "config_schema": s.get("config_schema") or {},
                "label": s.get("label") or pid, "description": s.get("description") or "",
                "host_instance_scope": s.get("host_instance_scope"), "data_scope": s.get("data_scope"),
                "singleton": s.get("singleton"), "version_policy": s.get("version_policy"),
                "required_permissions": s.get("required_permissions"), "version": s.get("version"),
                "entrypoint": s.get("entrypoint"), "methods": s.get("methods"), "loaded_version": s.get("loaded_version"),
                "explanation": _public_plugin_explanation(manifest),
                "hosting": (getattr(manifest, "metadata", {}) or {}).get("hosting") or {},
                "surface_panels": _surface_panels(getattr(manifest, "metadata", {}) or {}, manifest.plugin_id),
            }
            if pid in tool_keys:
                # 工具仍以自身 UUID 管理元数据，运行状态按 front_key 与统一宿主合并。
                hosted_tools[pid] = {**base, "hosted_plugin_id": pid,
                                     "can_permanently_delete": False}
                continue
            r = resources.get(pid)
            if r is not None:
                emitted_resource_ids.add(r.id)
                out.append({**base, "name": r.name, "kind": "resource", "resource_id": r.id, "plugin": r.plugin,
                            "category": r.category or "通用资源", "tags": list(r.tags or []), "icon": r.icon or "database",
                            "active_version_no": r.active_version_no, "archived": bool(r.archived),
                            "description": _plugin_description_override(r.id) or s.get("description") or "",
                            "code_dir": str(code_dirs[r.plugin]) if r.plugin in code_dirs else None})
            else:
                # 已保存分类优先，其次采用清单默认；旧插件保留接口类型缺省分类。
                record = _plugin_store.get(pid) or {}
                metadata = getattr(manifest, "metadata", {}) or {}
                cat = record.get("category") or metadata.get("category") or system_category(s.get("interface_mode"))
                out.append({**base, "name": _plugin_name_override(pid) or s.get("label") or pid, "kind": "system",
                            "category": cat, "tags": record.get("tags") or [], "icon": record.get("icon") or "layers", "archived": False,
                            "description": _plugin_description_override(pid) or s.get("description") or "",
                            "code_dir": str(code_dirs[pid]) if pid in code_dirs else None})

    # 能力
    for c in _cached_store(CapabilityStore).list_all(include_archived=True):
        out.append({"id": c.id, "name": c.name, "kind": "capability",
                    "category": c.category or "未分类", "tags": list(c.tags or []), "icon": c.icon or "box",
                    "state": c.status, "active_version_no": c.active_version_no,
                    "description": _plugin_description_override(c.id),
                    "archived": bool(c.archived)})

    # 工具
    for t in tools:
        if t.get("front_key") in _deprecated_plugins:
            continue
        hosted = hosted_tools.get(t.get("front_key"), {})
        if native and not hosted:
            hosted = {"state": None, "native_state": None, "loaded_version": None,
                "invocation_ready": False, "execution_admission": None,
                "observation": {"status": "unknown", "reason": "not_registered_in_cordis"},
                "availability": {"status": "unchecked", "reason": "business_health_not_checked", "checked_at": None},
                "access": {"status": "unchecked", "mounted": None}}
        st = hosted.get("state") if native else hosted.get("state") or t.get("status", "active")
        out.append({**hosted, "id": t["id"], "name": t["name"], "kind": "tool",
                    "category": t.get("category") or "工具", "tags": list(t.get("tags") or []), "icon": t.get("icon") or "box",
                    "state": st, "front_key": t.get("front_key"),
                    "front_available": t.get("front_key") == "auto" or hosted.get("front_available", False),
                    "description": _plugin_description_override(t["id"]) or t.get("description"),
                    "archived": bool(t.get("archived")), "status": t.get("status", "active")})

    # 资源表里有但托管清单没有的（未加载/待接入资源）
    for r in _cached_store(ResourceStore).list_all(include_archived=True):
        if r.plugin in _deprecated_plugins:
            continue
        if r.id not in emitted_resource_ids:
            out.append({"id": r.id, "name": r.name, "kind": "resource", "resource_id": r.id, "plugin": r.plugin,
                        "category": r.category or "通用资源", "tags": list(r.tags or []), "icon": r.icon or "database",
                        "state": None if native else r.status, "active_version_no": r.active_version_no,
                        "front_available": False,
                        **({"native_state": None, "invocation_ready": False, "execution_admission": None,
                            "observation": {"status": "unknown", "reason": "not_registered_in_cordis"},
                            "availability": {"status": "unchecked", "reason": "business_health_not_checked", "checked_at": None},
                            "access": {"status": "unchecked", "mounted": None}} if native else {}),
                        "description": _plugin_description_override(r.id),
                        "archived": bool(r.archived),
                        "code_dir": str(code_dirs[r.plugin]) if r.plugin in code_dirs else None})
    scopes = _plugin_store.category_governance_scopes()
    for asset in out:
        if asset.get("explanation") is None:
            pid = asset.get("hosted_plugin_id") or asset.get("front_key") or asset.get("plugin") or asset["id"]
            if pid in declared_explanations:
                asset["explanation"] = declared_explanations[pid]
        asset["governance_scope"] = scopes.get(asset.get("category"), "unclassified")
    from .presentation_metadata import strip_presentation
    return [strip_presentation(row) for row in out]


def presentation_for_asset(row, host=None):
    """Called only after the endpoint retained this asset through its access filter."""
    from .panel_catalog import panel_owner
    from .presentation_metadata import project_presentation
    owner = panel_owner(row)
    excluded = ["name", "description"]
    if owner is not None:
        try:
            from .store import PluginStore
            record = _cached_store(PluginStore).get(row.get("id")) or {}
            if row.get("kind") == "system" and not (record.get("name") or "").strip():
                excluded.remove("name")
            if (row.get("kind") in ("system", "resource")
                    and not (record.get("description") or "").strip()):
                excluded.remove("description")
        except Exception:
            pass  # Unknown override provenance must retain the original text.
    return project_presentation(row, host if host is not None else _host, owner, excluded=excluded)



def config_only_specs() -> list[dict]:
    """列出所有 config_only 插件（kind=system + interface.mode=config_only）的配置规格。

    决定账 #50：配置 schema/default 真源只有 plugin.json，不再维护 Python 字典副本（DIALOGUE_PLUGINS）。
    """
    host = get_host()
    out = []
    for pid in sorted(host.manifests):
        m = host.manifests[pid]
        if m.interface_mode != 'config_only':
            continue
        meta = m.metadata or {}
        receipt = plugin_readiness_observation(pid)
        state = host.states.get(pid, {}) if receipt is None else receipt
        out.append({
            "plugin_type": pid,
            "label": meta.get("label") or pid,
            "description": meta.get("description") or "",
            "config_schema": meta.get("config_schema") or {},
            "default_config": meta.get("default_config") or default_config_from_meta(meta),
            "state": state.get("state"),
        })
    from .presentation_metadata import strip_presentation
    return [strip_presentation(row) for row in out]


def effective_config(plugin_id: str, saved: dict | None = None) -> dict:
    """合并插件默认配置 + 已保存配置（已保存覆盖默认）。真源 = plugin.json。"""
    host = get_host()
    m = host.manifests.get(plugin_id)
    if m is None or not m.metadata:
        # No valid declaration: ignore stale overrides; consumers use safe defaults.
        return {}
    default = m.metadata.get("default_config") if isinstance(m.metadata.get("default_config"), dict) else default_config_from_meta(m.metadata)
    # Config-only consumers must not keep using overrides from an inactive instance.
    # Shipped defaults preserve baseline rendering and safety without deleting settings.
    if m.interface_mode == 'config_only':
        receipt = plugin_readiness_observation(plugin_id)
        active = (receipt.get('invocation_ready') is True if receipt is not None
                  else host.can_invoke(plugin_id) if callable(getattr(host, 'can_invoke', None))
                  else host.states.get(plugin_id, {}).get('state') == 'ready')
        if not active:
            return dict(default)
    return {**default, **(saved or {})}


def resource_label(plugin_id: str) -> str:
    """资源插件展示名（走 hosting 实例，不直接 import）。"""
    instance = get_host().get(plugin_id)
    return getattr(instance, 'label', plugin_id)


def resource_stats(plugin_id: str, config: dict | None = None, *, principal=None) -> dict:
    """Public query projection; a metadata endpoint is never an instance bypass."""
    from dsh_plugin_runtime.host import require_principal
    result = call(plugin_id, 'query', {'action': 'stats'}, require_principal(principal), config)
    if not isinstance(result, dict):
        raise HostError('resource_stats_invalid_result')
    if not result.get('ok'):
        code = result.get('error')
        if code in {'unknown_query_action', 'unknown_action', 'unsupported_action'}:
            raise HostError('resource_stats_unsupported')
        if code in {'document_unavailable', 'permission_denied', 'policy_review_required'}:
            raise PermissionError('resource_stats_denied')
        raise HostError('resource_stats_unavailable')
    rows = result.get('items')
    # 计数器字段名属于各插件自身（由清单 hosting.resource_coverage.count_key 声明），
    # 主程序只要求"恰好一行且非空"，不写死任何一个插件的私有字段名或插件名。
    # 空行仍拒绝：stats 必须返回真实内容，不能让调用方把静默读成 0。
    if (result.get('total') != 1 or not isinstance(rows, list) or len(rows) != 1
            or not isinstance(rows[0], dict) or not rows[0]):
        raise HostError('resource_stats_invalid_result')
    return rows[0]


def resource_categories(plugin_id: str, config: dict | None = None) -> list[dict]:
    instance = get_host().get(plugin_id)
    fn = getattr(instance, 'categories', None)
    return fn(config) if callable(fn) else []


def resource_document(plugin_id: str, doc_id: str, config: dict | None = None):
    instance = get_host().get(plugin_id)
    fn = getattr(instance, 'document', None)
    return fn(doc_id, config) if callable(fn) else None


def resource_instance(plugin_id: str, config: dict | None = None):
    """拿资源适配器的 request-scope 实例（政策管线等需 ResourcePlugin 扩展方法时经 host 获取）。

    返回 HostedResourceAdapter 实例；扩展方法（list_policies/find_duplicate/drilldown 等）
    经 adapter.instance(config) 落到 request-scope ResourcePlugin 实例。
    """
    return get_host().get(plugin_id)


def resource_method(plugin_id: str, method: str, config: dict | None = None, *args, **kwargs):
    """调用资源插件扩展方法（非 query/invoke 契约，如 list_policies/find_duplicate）。"""
    adapter = get_host().get(plugin_id)
    inner = adapter.instance(config) if hasattr(adapter, 'instance') else adapter
    fn = getattr(inner, method, None)
    if fn is None:
        raise AttributeError(f'{plugin_id}.{method} 不存在')
    return fn(*args, **kwargs)


def is_monitoring_enabled(plugin_id: str) -> bool:
    """S4 监控四维：检查插件 manifest 的 monitoring.enabled。"""
    if _host is None:
        return False
    m = _host.manifests.get(plugin_id)
    if m is None:
        return False
    return m.monitoring.enabled


def monitoring_sample_rate(plugin_id: str) -> float:
    """S4 监控四维：获取插件 manifest 的 monitoring.sample_rate。"""
    if _host is None:
        return 1.0
    m = _host.manifests.get(plugin_id)
    if m is None:
        return 1.0
    return m.monitoring.sample_rate
