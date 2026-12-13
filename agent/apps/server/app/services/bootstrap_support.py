"""Bootstrap support: equivalent handlers with explicit dynamic dependencies."""
from __future__ import annotations
from ..models import ResourceSpec
from pathlib import Path
from ..platform_paths import workspace_root
import json


def ensure_declared_default_resources(resources, approved_manifests, *, deployment_options=None, initial_catalog=False):
    """Validate and publish each trusted owner's defaults independently."""
    from ..service_providers.record import _approved_manifests,_failure,_state,_manifest_file
    approved=_approved_manifests(approved_manifests)
    if initial_catalog and approved_manifests is not None:
        resources.capture_first_install_catalog(
            owner for owner, manifest in approved.items()
            if isinstance(declaration := manifest.metadata.get('hosting', {}).get('default_resource'), dict)
            and declaration.get('schema_version') == 2
        )
    for plugin_id,manifest in approved.items():
        if deployment_options is not None and _state(deployment_options)['owners'].get(plugin_id,{}).get('status')=='failed':continue
        declaration=manifest.metadata.get('hosting',{}).get('default_resource')
        if declaration is None:continue
        try:
            if (not isinstance(declaration,dict) or set(declaration)!={'schema_version','name','description','config'}
                    or type(declaration['schema_version']) is not int or declaration['schema_version'] not in (1, 2)
                    or not isinstance(declaration['name'],str) or not declaration['name'].strip()
                    or not isinstance(declaration['description'],str) or not isinstance(declaration['config'],dict)):
                raise ValueError('invalid_default_resource_declaration')
            first_install = declaration['schema_version'] == 2
            if first_install and not resources.first_install_pending(plugin_id):
                continue
            if deployment_options is not None:
                override=deployment_options.get('_fixed_owner_package')
                _manifest_file(manifest,override[1] if override and override[0]==plugin_id else None)
            spec=ResourceSpec(name=declaration['name'],description=declaration['description'],plugin=plugin_id,config=declaration['config'])
            spec.model_dump_json()
            if first_install:
                resources.publish_first_install(spec)
                continue
            if any(resource.plugin==plugin_id for resource in resources.list_all()):continue
            resource=resources.define(spec,status='formal');resources.publish(resource.id)
        except Exception as error:
            if deployment_options is None:raise
            _failure(deployment_options,plugin_id,'default_resource',error)


def declared_workbench_tools(approved_manifests=None):
    """Consume the current trusted host catalog; startup retains its fixed source."""
    import os
    import re
    catalog = os.environ.get('DSH_MANIFEST_CATALOG')
    digest = os.environ.get('DSH_MANIFEST_CATALOG_SHA256')
    if approved_manifests is None:
        from ..hosting import get_host
        try:host=get_host()
        except RuntimeError:host=None
        if getattr(host,'native_lifecycle',False) is True:
            approved_manifests=host.manifests
    if approved_manifests is not None:
        owners=[(manifest.plugin_id,manifest.metadata) for manifest in approved_manifests.values()]
    elif catalog is not None or digest is not None:
        if not catalog or not digest:
            raise ValueError('approved_manifest_catalog_invalid')
        from dsh_plugin_runtime.manifest_catalog import read_manifest_catalog
        # Directories are selector inputs only. No metadata is consumed until the
        # public reader has verified the external digest and every catalog entry.
        try:
            path = Path(catalog)
            if not path.is_absolute() or any(part.is_symlink() for part in (path, *path.parents)) or not path.is_file():
                raise ValueError
            with path.open('rb') as source:
                raw = source.read(16 * 1024 * 1024 + 1)
            if len(raw) > 16 * 1024 * 1024:
                raise ValueError
            selectors = [entry['plugin_dir'] for entry in json.loads(raw)['plugins']]
            manifests = read_manifest_catalog(catalog, digest, selectors)
        except (OSError, ValueError, TypeError, KeyError):
            raise ValueError('approved_manifest_catalog_invalid') from None
        owners = [(manifest.plugin_id, manifest.metadata) for manifest in manifests.values()]
    else:
        from ..plugin_registry import discover_plugins
        owners = [(meta.get('plugin_type'), meta) for meta in discover_plugins()]
    result, seen = [], set()
    for plugin_id, metadata in owners:
        hosting = metadata.get('hosting', {})
        if not isinstance(hosting, dict):
            raise ValueError('invalid_workbench_tool_declaration')
        if 'workbench_tool' not in hosting:
            continue
        declaration = hosting['workbench_tool']
        if (not isinstance(plugin_id, str) or not re.fullmatch(r'[a-z][a-z0-9_-]{0,63}', plugin_id)
                or plugin_id == 'auto' or plugin_id in seen
                or not isinstance(declaration, dict)
                or set(declaration) != {'schema_version', 'name', 'description', 'icon', 'default_for_new_account'}
                or type(declaration['schema_version']) is not int or declaration['schema_version'] != 1
                or not isinstance(declaration['name'], str) or not declaration['name'].strip()
                or not isinstance(declaration['description'], str)
                or not isinstance(declaration['icon'], str)
                or type(declaration['default_for_new_account']) is not bool):
            raise ValueError('invalid_workbench_tool_declaration')
        seen.add(plugin_id)
        result.append((plugin_id, declaration))
    return result


def ensure_declared_workbench_tools(tools, approved_manifests=None):
    """Apply approved declarations without replacing existing values or choices."""
    declarations=declared_workbench_tools(approved_manifests)
    _apply_workbench_tools(tools,declarations)


def _apply_workbench_tools(tools,declarations):
    for plugin_id,declaration in declarations:
        tools.ensure(declaration['name'],plugin_id,declaration['description'],declaration['icon'])
    tools.ensure("定时任务","auto","用自然语言描述要定期做的事，AI 自动按时执行并记录运行结果；可引用能力、指定项目。","calendar")


def create_handlers(*,
    get_identity_templates,
    original_file,
    get_credential_store,
    default_config_from_meta,
    read_plugin_meta,
    get_resource_store,
    get_store,
    get_tenant_store,
    get_tool_store,
):
    def _ensure_system_plugins() -> None:
        for _pt in ("file", "database"):
            _meta = read_plugin_meta(_pt)
            if _meta is None:
                continue
            _res = next((_r for _r in get_resource_store().list_all() if _r.plugin == _pt), None)
            if _res is None:
                # 决定账 #50：启动初始化从 plugin.json 元数据读默认配置，不实例化插件
                _cfg = default_config_from_meta(_meta)
                _spec = ResourceSpec(
                    name=_meta.get("name", _pt),
                    description=_meta.get("description", _meta.get("label", "")),
                    plugin=_pt,
                    config=_cfg,
                )
                _res = get_resource_store().define(_spec)
            if _res.active_version_no == 0:
                _res = get_resource_store().publish(_res.id)
            if getattr(_res, "mount", "chat") != "both" and _res.active_version_no == 0:
                # 只对新创建未发布的资源默认挂 both；已有 mount 的不覆盖（决定账 #58：初始化不覆盖管理员选择）
                get_resource_store().set_mount(_res.id, "both")


    def _ensure_tool_capabilities() -> None:
        # Validate every trusted declaration before any tool/default writes.
        declarations = declared_workbench_tools()
        try:
            _apply_workbench_tools(get_tool_store(),declarations)
        except Exception:
            # Storage bootstrap compatibility remains unchanged; declaration and
            # catalog validation errors are deliberately outside this handler.
            pass


    def _migrate_auth() -> None:
        _old = {"capability:read", "capability:write", "resource:invoke", "capability:use"}
        _map = {"capability:write": "capability:edit", "resource:invoke": "resource:query"}
        _drop = {"capability:read", "capability:use"}  # 决定账 #52：能力可见性交组织分配，两个能力权限点废弃
        for _a in get_tenant_store().list_accounts():
            _cur = _a.get("permission_add") or []
            _needs = bool((set(_cur) | set(_a.get("permission_remove") or [])) & _old)
            if not _needs:
                continue
            _seen: set[str] = set()
            _perms = []
            for _p in _cur:
                if _p in _drop:
                    continue
                _np = _map.get(_p, _p)
                if _np not in _seen:
                    _seen.add(_np)
                    _perms.append(_np)
            # Modern empty passwords are deliberate; startup must never restore a default password.
            _pwd_val = None
            _remove = list(dict.fromkeys(_map.get(p, p) for p in (_a.get("permission_remove") or []) if p not in _drop))
            get_tenant_store().update_account(_a["id"], _a["name"], None, _a.get("org_id"), _a.get("status") or "active", _pwd_val, _perms, permission_remove=_remove)


    def _migrate_passwords() -> None:
        """密码迁移（决定账 #52 任务3，幂等）：把所有非哈希明文密码哈希化，不重置已有密码/权限。

    - 已哈希跳过，绝不重复哈希；
    - 明文密码原样哈希，保持原密码可登录；
    - 空密码跳过（不凭空补默认密码）。
    """
        get_tenant_store().migrate_passwords()


    return {
        '_ensure_system_plugins': _ensure_system_plugins,
        '_ensure_tool_capabilities': _ensure_tool_capabilities,
        '_migrate_auth': _migrate_auth,
        '_migrate_passwords': _migrate_passwords,
    }
