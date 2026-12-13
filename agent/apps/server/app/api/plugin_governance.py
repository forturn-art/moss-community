"""Extracted handlers; retain existing behavior and explicit dynamic dependencies."""
from fastapi import Depends, HTTPException
from .asset_read_projection import capability_for_reader, resource_for_reader, plugin_front_allowed, public_plugin, public_unified
from pydantic import BaseModel
from ..models import ResourceSpec
from ..navigation_catalog import is_fde_migrated_front
from ..resource_binding import protected_resource_tenant_visible, requires_business_context, uses_protected_resource_context
from ..configuration_policy import (validate_projection_configuration, ConfigurationPolicyError, ConfigurationPolicyUnavailable)
from dsh_plugin_runtime.development_sources import SourceValidationError, manifest_source_snapshot

class PluginRenameRequest(BaseModel):
    name: str


class PluginRegisterRequest(BaseModel):
    plugin_type: str
    config: dict = {}


class PluginMetaRequest(BaseModel):
    category: str | None = None
    tags: list[str] | None = None
    icon: str | None = None
    description: str | None = None


class PluginReorderRequest(BaseModel):
    ids: list[str]


class ToolStatusRequest(BaseModel):
    status: str


def create_handlers(get_store, get_resource_store, get_tool_store, get_plugin_store, get_audit_store, require_permission, get_current_account, _plugin_kind_of, discover_plugins, hosting_get_host, _plugin_deps_status, plugin_assets, read_plugin_meta, default_config_from_meta, _tool_available, require_plugin_test_gate, get_consumers=lambda: {}):
    def presentation_host():
        try: return hosting_get_host()
        except RuntimeError: return None

    def hidden_tenant_assets(acct, host=None):
        if 'platform:admin' in (acct.get('permissions') or ()):
            return set()
        manifests = getattr(host, 'manifests', {}) or {}
        unavailable, visible_plugins = set(), set()
        protected_plugins = {plugin_id for plugin_id, manifest in manifests.items()
                             if uses_protected_resource_context(getattr(manifest, 'metadata', {}) or {})}
        for resource in get_resource_store().list_all(include_archived=True):
            if not requires_business_context(resource, manifests):
                continue
            protected_plugins.add(resource.plugin)
            if protected_resource_tenant_visible(resource, acct):
                visible_plugins.add(resource.plugin)
            else:
                unavailable.add(resource.id)
        return unavailable | (protected_plugins - visible_plugins)

    def rename_plugin(plugin_id: str, req: PluginRenameRequest, acct: dict = Depends(require_permission("platform:admin"))):
        """统一插件改名。按 kind 分发到对应 store 的 rename 方法，同步更新 plugin 表。"""
        new_name = (req.name or "").strip()
        if not new_name:
            raise HTTPException(status_code=422, detail="名称不能为空")
        kind = _plugin_kind_of(plugin_id)
        if kind is None:
            # 系统插件 / 对话插件：无旧表记录，写 plugin 表覆盖层改名（display 层据此覆盖宿主 label）
            host = hosting_get_host()
            manifests = getattr(host, "manifests", None) if host is not None else None
            if manifests is not None and plugin_id in manifests:
                get_plugin_store().rename(plugin_id, new_name, "system")
                return {"ok": True, "id": plugin_id, "name": new_name, "kind": "system"}
            raise HTTPException(status_code=404, detail="插件不存在")
        if kind == "capability":
            obj = get_store().rename_capability(plugin_id, new_name)
            if obj is None:
                raise HTTPException(status_code=404, detail="能力不存在")
        elif kind == "resource":
            old = get_resource_store().get(plugin_id)
            obj = get_resource_store().rename_resource(plugin_id, new_name)
            if obj is None:
                raise HTTPException(status_code=404, detail="资源不存在")
            # 同步更新能力引用（决定账 #26）
            if old and old.name != new_name:
                get_store().rename_resource_refs(old.name, new_name)
        elif kind == "tool":
            # get_tool_store() 补 rename（复用通用逻辑）
            obj = get_tool_store().get(plugin_id)
            if obj is None:
                raise HTTPException(status_code=404, detail="工具不存在")
            if hasattr(get_tool_store(), "rename"):
                obj = get_tool_store().rename(plugin_id, new_name)
            else:
                # 直接更新 tool 表
                from ..store import _db_exec
                _db_exec(get_tool_store()._conn, "UPDATE tool SET name=? WHERE id=?", (new_name, plugin_id))
                get_tool_store()._conn.commit()
                obj = get_tool_store().get(plugin_id)
        # 同步更新 plugin 表
        from ..store import _db_exec as _pexec
        _pexec(get_plugin_store()._conn, "UPDATE plugin SET name=? WHERE id=?", (new_name, plugin_id))
        get_plugin_store()._conn.commit()
        return {"ok": True, "id": plugin_id, "name": new_name, "kind": kind}


    def discover_plugins_endpoint(acct: dict = Depends(get_current_account)):
        """发现可用的资源插件（扫描 plugins/*/plugin.json）+ 登记状态 + Python 依赖状态 + hosting 运行时状态。

        决定账 #50/#58：hosting 状态（state/interface_mode/host_instance_scope/data_scope/governance）
        从 PluginHost inventory 合并，让前端治理概览按钮按实际运行时状态判定。
        """
        from ..presentation_metadata import strip_presentation, project_presentation
        discovered = [strip_presentation(meta) for meta in discover_plugins()]
        if 'platform:admin' not in acct.get('permissions', []):
            return [project_presentation(public_plugin(meta, acct), presentation_host(), meta.get("plugin_type"))
                    for meta in discovered
                    if plugin_front_allowed(meta, acct, get_resource_store(), get_tool_store())]
        registered = {r.plugin for r in get_resource_store().list_all()}

        # 合并 PluginHost 运行时状态（决定账 #58 一次性切换后，hosting 是唯一真相）
        host_state: dict[str, dict] = {}
        host = None
        try:
            host = hosting_get_host()
            host_state = host.inventory()
        except Exception:
            if getattr(host, 'native_lifecycle', False) is True:
                raise HTTPException(503, detail='plugin_runtime_unavailable') from None

        for meta in discovered:
            pid = meta.get("plugin_type")
            meta["registered"] = pid in registered
            meta["deps_status"] = _plugin_deps_status(meta.get("python_dependencies") or [])
            # 注入 hosting 运行时字段（前端 hostedPlugin/p.state/p.interface_mode 等消费）
            hs = host_state.get(pid, {})
            if hs:
                meta["state"] = hs.get("state")
                meta["interface_mode"] = hs.get("interface_mode")
                meta["host_instance_scope"] = hs.get("host_instance_scope")
                meta["data_scope"] = hs.get("data_scope")
                meta["governance"] = hs.get("governance") or {}
                meta["has_ui"] = hs.get("has_ui")
                meta["singleton"] = hs.get("singleton")
                meta["version_policy"] = hs.get("version_policy")
                meta["required_permissions"] = hs.get("required_permissions")
                if getattr(host, 'native_lifecycle', False) is True:
                    meta.update({key: hs.get(key) for key in ('instance', 'observation', 'availability', 'access')})
            elif getattr(host, 'native_lifecycle', False) is True:
                meta.update(state=None, loaded_version=None,
                    observation={'status':'unknown','reason':'not_registered_in_cordis'})
        return [project_presentation(meta, host, meta.get("plugin_type")) for meta in discovered]


    def governance_asset_check(plugin_id: str, acct: dict = Depends(get_current_account)):
        if not {'platform:admin','tenant:admin'}.intersection(acct.get('permissions') or []):
            raise HTTPException(403,detail='缺少插件治理权限')
        hidden = hidden_tenant_assets(acct, presentation_host())
        assets=[p for p in plugin_assets() if p['id']==plugin_id and
                not hidden.intersection((p['id'], p.get('resource_id'), p.get('hosted_plugin_id')))]
        if len(assets)!=1: raise HTTPException(404,detail='治理对象不存在')
        asset=assets[0]
        # Compatibility objects have no independent runtime receipt. Do not invent one.
        from datetime import datetime, timezone
        statuses={asset.get('state'),asset.get('status')}
        blocked=bool(asset.get('archived')) or bool(statuses.intersection({'disabled','stopped','failed','quarantined','archived'}))
        available=bool(statuses.intersection({'active','ready','available','可用'})) and not blocked
        availability='blocked' if blocked else 'passed' if available else 'unverified'
        return dict(schema_version=1,plugin_id=plugin_id,baseline_passed=available,complete=False,business_verified=False,
            registered_version=str(asset.get('active_version_no') or asset.get('version') or ''),loaded_version=None,
            checked_at=datetime.now(timezone.utc).isoformat(),configuration={},checks=[
                dict(id='registered',label='资产登记',status='passed',summary='当前统一资产清单存在此对象'),
                dict(id='availability',label='使用状态',status=availability,summary='已归档、停用或不可用' if blocked else '资产状态允许使用；专业业务未验证' if available else '当前使用状态未核验'),
                dict(id='public_runtime',label='独立宿主与公开接口',status='unverified',summary='兼容注册，尚无独立运行声明；原专业功能保留'),
                dict(id='consumer',label='配置实际消费',status='unverified',summary='需要原使用链回执，不能只凭登记判定可用'),
                dict(id='business',label='专业业务',status='unverified',summary='本次仅检查元数据，不执行业务')])

    def governance_network(acct: dict = Depends(get_current_account)):
        if not {'platform:admin','tenant:admin'}.intersection(acct.get('permissions') or []):
            raise HTTPException(403, detail='缺少插件治理权限')
        from dsh_plugin_runtime.governance import wiring_snapshot
        from ..plugin_governance_network import project_network, add_observations
        host = hosting_get_host()
        if host is None: raise HTTPException(503, detail='插件宿主未就绪')
        try:
            registered=wiring_snapshot(host)
        except Exception:
            if getattr(host, 'native_lifecycle', False) is True:
                raise HTTPException(503, detail='plugin_runtime_unavailable') from None
            raise
        # Platform managers see the full asset/consumer registry. Tenant managers
        # receive the published host graph plus directory metadata (category/icon)
        # for nodes already in that graph; private platform assets and consumer
        # relationships stay hidden.
        if 'platform:admin' in acct.get('permissions', []):
            result = project_network(registered, plugin_assets(), get_consumers())
        else:
            hidden = hidden_tenant_assets(acct, host)
            node_ids = {node['id'] for node in registered.get('nodes', []) if node['id'] not in hidden}
            registered = {**registered, 'nodes': [node for node in registered.get('nodes', []) if node['id'] in node_ids],
                          'edges': [edge for edge in registered.get('edges', [])
                                    if edge['source'] in node_ids and edge['target'] in node_ids]}
            public_assets = [a for a in plugin_assets() if (a.get('hosted_plugin_id') or a.get('id')) in node_ids
                             and a.get('resource_id') not in hidden]
            result = project_network(registered, public_assets, {})
        from dsh_plugin_runtime.adapters import principal_from_account
        usage = host.usage_snapshot(principal_from_account(acct))
        if 'platform:admin' not in acct.get('permissions', []):
            usage = {**usage, 'records': [record for record in usage.get('records', [])
                                         if record['caller'] not in hidden]}
        result=add_observations(result,usage)
        result['usage_statistics']='account_bounded_process_window'
        return result

    def unified_plugins_endpoint(acct: dict = Depends(get_current_account)):
        """统一插件资产清单（决定账 #41/#51）：系统插件 + 能力 + 资源 + 工具 + 任务，按 kind + category 区分。"""
        from ..hosting import presentation_for_asset
        rows = plugin_assets()
        def present(row):
            return presentation_for_asset(row, presentation_host())
        permissions = set(acct.get('permissions') or [])
        if 'platform:admin' in permissions:
            return [present(row) for row in rows]
        hidden = hidden_tenant_assets(acct, presentation_host())
        rows = [row for row in rows if not hidden.intersection(
            (row['id'], row.get('resource_id'), row.get('hosted_plugin_id'), row.get('plugin'), row.get('front_key')))]
        if permissions.intersection({'tenant:admin', 'group:manage', 'group:manage_tenant', 'org:manage'}):
            return [present(public_unified(row)) for row in rows]
        # The resource catalogue uses resource_id, never the hosting plugin id, for grants.
        capabilities = {c.id for c in get_store().list_all()
                        if capability_for_reader(c, acct, get_store()) is not None}
        resources = {r.id for r in get_resource_store().list_all()
                     if resource_for_reader(r, acct, get_resource_store()) is not None}
        tools = {t['id'] for t in get_tool_store().list_all()
                 if t['id'] in (acct.get('org_capabilities') or []) and _tool_available(t)}
        allowed_plugins = {m['plugin_type'] for m in discover_plugins()
                           if plugin_front_allowed(m, acct, get_resource_store(), get_tool_store())}
        return [present(public_unified(row)) for row in rows if not row.get('archived')
                and row.get('state') not in ('offline', 'disabled', 'suspended') and (
                    row.get('kind') == 'capability' and row.get('id') in capabilities
                    or row.get('kind') == 'resource' and row.get('resource_id', row.get('id')) in resources
                    or row.get('kind') == 'tool' and row.get('id') in tools
                    or row.get('kind') == 'system' and row.get('id') in allowed_plugins)]


    def register_plugin(req: PluginRegisterRequest, _acct: dict = Depends(require_permission("platform:admin"))):
        """登记插件：读取 plugins/<plugin_type>/plugin.json，登记进资源库（待发布）。已登记则幂等返回。"""
        try:
            meta = read_plugin_meta(req.plugin_type)
            snapshot = manifest_source_snapshot({k: v for k, v in meta.items() if k != 'dir'}) if meta is not None else None
        except SourceValidationError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from None
        if meta is None:
            raise HTTPException(status_code=404, detail=f"插件不存在：{req.plugin_type}")
        for r in get_resource_store().list_all():
            if r.plugin == req.plugin_type:
                try:
                    get_plugin_store().record_development_sources(snapshot)
                except Exception:
                    raise HTTPException(status_code=503, detail='来源登记暂不可用') from None
                return r
        require_plugin_test_gate(req.plugin_type, _acct)
        # Build and preflight before the existing source-record side effect.
        effective_config = {**default_config_from_meta(meta), **(req.config or {})}
        spec = ResourceSpec(
            name=meta.get("name", req.plugin_type),
            description=meta.get("description", meta.get("label", "")),
            plugin=req.plugin_type,
            config=effective_config,
        )
        try:
            validate_projection_configuration(meta, effective_config)
            get_resource_store().validate_configuration(spec)
        except ConfigurationPolicyError:
            raise HTTPException(422, detail='configuration_policy_invalid') from None
        except ConfigurationPolicyUnavailable:
            raise HTTPException(503, detail='configuration_policy_unavailable') from None
        try:
            get_plugin_store().record_development_sources(snapshot)
        except Exception:
            raise HTTPException(status_code=503, detail='来源登记暂不可用') from None
        try:
            res = get_resource_store().define(spec)
        except ConfigurationPolicyError:
            raise HTTPException(422, detail='configuration_policy_invalid') from None
        except ConfigurationPolicyUnavailable:
            raise HTTPException(503, detail='configuration_policy_unavailable') from None
        get_audit_store().record("登记插件", spec.name, res.id)
        return res


    def get_development_sources(plugin_id: str, acct: dict = Depends(get_current_account)):
        """Global shipped-code facts, never tenant config or credential metadata."""
        if not {'platform:admin', 'tenant:admin'}.intersection(acct.get('permissions') or []):
            raise HTTPException(status_code=403, detail='缺少插件治理查看权限')
        pid = plugin_id
        resource = get_resource_store().get(plugin_id)
        tool = get_tool_store().get(plugin_id)
        if resource is not None:
            pid = resource.plugin
        elif tool is not None:
            pid = tool.get('front_key') or plugin_id
        try:
            host = hosting_get_host()
            sources = host.development_sources(pid)
            native_unknown = (getattr(host, 'native_lifecycle', False) is True
                              and sources.get('error') == 'source_fingerprint_unverified')
            if native_unknown and pid not in host.manifests:
                raise KeyError(pid)
            if sources.get('error') and not native_unknown:
                raise ValueError('source_registration_unavailable')
            history = get_plugin_store().development_sources_history(pid)
        except KeyError:
            raise HTTPException(status_code=404, detail='插件不存在或无历史记录') from None
        except Exception:
            raise HTTPException(status_code=503, detail='来源记录暂不可用，请重试') from None
        if sources['registered'] is None and sources['loaded'] is None and not history and not native_unknown:
            raise HTTPException(status_code=404, detail='插件不存在或无历史记录')
        return {'plugin_id': pid, **sources, 'history': history}


    def get_public_services(plugin_id: str, acct: dict = Depends(get_current_account)):
        """Global shipped contract/binding facts, without tenant settings or service objects."""
        if not {'platform:admin', 'tenant:admin'}.intersection(acct.get('permissions') or []):
            raise HTTPException(status_code=403, detail='缺少插件治理查看权限')
        pid = plugin_id
        resource = get_resource_store().get(plugin_id)
        tool = get_tool_store().get(plugin_id)
        if resource is not None:
            pid = resource.plugin
        elif tool is not None:
            pid = tool.get('front_key') or plugin_id
        host = presentation_host()
        if hidden_tenant_assets(acct, host).intersection((plugin_id, pid)):
            raise HTTPException(status_code=404, detail='未托管插件，无公共服务装配记录')
        try:
            return host.public_services(pid)
        except KeyError:
            raise HTTPException(status_code=404, detail='未托管插件，无公共服务装配记录') from None
        except Exception:
            raise HTTPException(status_code=503, detail='公共服务记录暂不可用，请重试') from None


    def set_plugin_meta(plugin_id: str, req: PluginMetaRequest, acct: dict = Depends(require_permission("platform:admin"))):
        """统一改插件分类/标签/图标/描述（决定账 #41）。按 kind 落到各自旧表，双读期保持一致。任务不是插件，不在此列。"""
        targets = (
            ("capability", get_store()),
            ("resource", get_resource_store()),
            ("tool", get_tool_store()),
        )
        for _kind, s in targets:
            obj = s.get(plugin_id)
            if obj is None:
                continue
            if req.category is not None and hasattr(s, "set_category"):
                s.set_category(plugin_id, req.category)
            if req.tags is not None and hasattr(s, "set_tags"):
                s.set_tags(plugin_id, req.tags)
            if req.icon is not None and hasattr(s, "set_icon"):
                s.set_icon(plugin_id, req.icon)
            if req.description is not None:
                # 描述统一写 plugin 表覆盖层；缺记录则补建最小记录（不破坏旧表）
                get_plugin_store().ensure_record(plugin_id, getattr(obj, "name", plugin_id), _kind, getattr(obj, "category", "") or "")
                get_plugin_store().set_description(plugin_id, req.description)
            return {"ok": True, "id": plugin_id}
        host = hosting_get_host()
        manifest = getattr(host, 'manifests', {}).get(plugin_id)
        if manifest is not None:
            # Platform directory metadata only; method/tenant settings stay separate.
            store = get_plugin_store()
            store.ensure_record(plugin_id, manifest.metadata.get('name') or plugin_id, 'system')
            fields = {k: v for k, v in req.model_dump().items() if v is not None}
            if fields:
                import json
                from ..store import _db_exec
                values = [json.dumps(v, ensure_ascii=False) if k == 'tags' else v for k, v in fields.items()]
                _db_exec(store._conn, 'UPDATE plugin SET '+', '.join(k+'=?' for k in fields)+' WHERE id=?', (*values, plugin_id))
                store._conn.commit()
            return {'ok': True, 'id': plugin_id}
        raise HTTPException(status_code=404, detail="插件不存在")


    def archive_plugin(plugin_id: str, acct: dict = Depends(require_permission("platform:admin"))):
        """删除插件（软删 → 回收站）。系统基础插件不可删（无 DB 行）。"""
        kind = _plugin_kind_of(plugin_id)
        if kind == "capability":
            get_store().archive_capability(plugin_id, True)
        elif kind == "resource":
            get_resource_store().archive_resource(plugin_id, True)
        elif kind == "tool":
            get_tool_store().archive(plugin_id, True)
        else:
            raise HTTPException(status_code=404, detail="插件不存在或为系统插件（不可删除）")
        get_plugin_store().set_archived(plugin_id, True)
        return {"ok": True}


    def restore_plugin(plugin_id: str, acct: dict = Depends(require_permission("platform:admin"))):
        """从回收站恢复插件。"""
        kind = _plugin_kind_of(plugin_id)
        if kind == "capability":
            get_store().archive_capability(plugin_id, False)
        elif kind == "resource":
            get_resource_store().archive_resource(plugin_id, False)
        elif kind == "tool":
            get_tool_store().archive(plugin_id, False)
        else:
            raise HTTPException(status_code=404, detail="插件不存在或为系统插件")
        get_plugin_store().set_archived(plugin_id, False)
        return {"ok": True}


    def reorder_plugins(req: PluginReorderRequest, acct: dict = Depends(require_permission("platform:admin"))):
        """统一插件拖拽排序（决定账 #41）：按 ids 顺序写 sort_order，按 kind 落到各自表。"""
        for i, pid in enumerate(req.ids):
            kind = _plugin_kind_of(pid)
            if kind == "capability":
                get_store().set_sort_order(pid, i)
            elif kind == "resource":
                get_resource_store().set_sort_order(pid, i)
            elif kind == "tool":
                get_tool_store().set_sort_order(pid, i)
        return {"ok": True}


    def list_tools(acct: dict = Depends(get_current_account)):
        """工具注册表列表（决定账 #29：独立工具）。决定账 #41/#52：工具=业务插件，按组织授权，租户管理员及普通用户只看组织分配的；平台最高管理员保留治理范围。"""
        try:
            host = hosting_get_host()
        except RuntimeError:
            host = None
        if getattr(host, 'native_lifecycle', False) is True:
            try:
                host.inventory()
            except Exception:
                raise HTTPException(503, detail='plugin_runtime_unavailable') from None
        tools = [tool for tool in get_tool_store().list_all()
                 if not is_fde_migrated_front(tool.get('front_key')) and _tool_available(tool)]
        perms = set(acct.get("permissions") or [])
        if "platform:admin" in perms:
            return tools
        org_caps = set(acct.get("org_capabilities") or [])
        return [t for t in tools if t["id"] in org_caps]


    def set_tool_status(tool_id: str, req: ToolStatusRequest, _acct: dict = Depends(require_permission("platform:admin"))):
        """工具启停。"""
        if req.status not in ("active", "disabled"):
            raise HTTPException(422, "status must be active or disabled")
        t = get_tool_store().set_status(tool_id, req.status)
        if t is None:
            raise HTTPException(404, "工具不存在")
        return {"ok": True, "status": req.status}

    return {'governance_asset_check':governance_asset_check,'governance_network':governance_network, 'get_public_services': get_public_services, 'get_development_sources': get_development_sources, 'rename_plugin': rename_plugin, 'discover_plugins_endpoint': discover_plugins_endpoint, 'unified_plugins_endpoint': unified_plugins_endpoint, 'register_plugin': register_plugin, 'set_plugin_meta': set_plugin_meta, 'archive_plugin': archive_plugin, 'restore_plugin': restore_plugin, 'reorder_plugins': reorder_plugins, 'list_tools': list_tools, 'set_tool_status': set_tool_status}
