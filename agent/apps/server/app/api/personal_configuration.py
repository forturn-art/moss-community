"""Personal configuration: equivalent handlers with explicit dynamic dependencies."""
from __future__ import annotations
from typing import Literal
from .request_models import AssetMountRequest
from .request_models import ContextConfigRequest
from .request_models import StorageControlRequest
from fastapi import Depends
from fastapi import HTTPException
from fastapi import Request


def create_handlers(*,
    _audit_record,
    _find_capability,
    _find_resource,
    _require_config_write_tenant,
    _resolve_config_tenant,
    _sanitize_storage_config,
    get_asset_mount_store,
    get_context_config_store,
    get_current_account,
    get_storage_control_store,
    get_tenant_store,
    get_chat_assets,
    get_account_context,
):
    def get_storage_control(tenant_id: str | None = None, acct: dict = Depends(get_current_account)):
        """存储控制配置。登录用户读本租户生效配置；platform:admin 可用 tenant_id 查任意租户。"""
        tid = _resolve_config_tenant(acct, tenant_id)
        return get_storage_control_store().get_config(tid)


    def set_storage_control(req: StorageControlRequest, tenant_id: str | None = None, acct: dict = Depends(get_current_account), request: Request = None):
        """保存存储控制配置。platform:admin 可写任意租户；tenant:admin 写本租户。降低额度不即时删数据，不覆盖未到期历史。"""
        tid = _require_config_write_tenant(acct, tenant_id)
        cfg = _sanitize_storage_config({"library": req.library, "run_records": req.run_records})
        saved = get_storage_control_store().set_config(cfg, tid)
        _audit_record("保存存储控制", acct["account_id"], "storage-control", acct, request)
        return saved


    def get_context_config(tenant_id: str | None = None, acct: dict = Depends(get_current_account)):
        """上下文管理配置。登录用户读本租户生效配置；platform:admin 可用 tenant_id 查任意租户。"""
        tid = _resolve_config_tenant(acct, tenant_id)
        return get_context_config_store().get_config(tid)


    def set_context_config(req: ContextConfigRequest, tenant_id: str | None = None, acct: dict = Depends(get_current_account), request: Request = None):
        """保存上下文管理配置。platform:admin 可写任意租户；tenant:admin 写本租户。"""
        tid = _require_config_write_tenant(acct, tenant_id)
        cfg = {
            "context_window": max(1000, int(req.context_window)),
            "auto_compact_pct": min(99, max(1, int(req.auto_compact_pct))),
            "auto_compact_enabled": bool(req.auto_compact_enabled),
            "history_rounds": max(1, int(req.history_rounds)),
            "auto_compact_min_msgs": max(2, int(req.auto_compact_min_msgs)),
        }
        # R12 闭环：记忆后台字段一并保存（写→存→读→用，不再丢弃）
        _mem_bool = ("memory_enabled", "memory_auto_capture", "memory_tool_capture", "memory_first_guide")
        for key in _mem_bool:
            value = getattr(req, key)
            if value is not None:
                cfg[key] = bool(value)
        _mem_int = ("memory_compress_threshold", "memory_custom_limit", "memory_style_limit", "memory_auto_limit", "memory_project_context_limit")
        for key in _mem_int:
            value = getattr(req, key)
            if value is not None:
                cfg[key] = max(100, int(value))
        if req.memory_capture_idle_seconds is not None:
            cfg["memory_capture_idle_seconds"] = req.memory_capture_idle_seconds
        # 规则控制：各层积累规则提示词（字符串，非空才覆盖，保留缺省值）
        _mem_rule = ("memory_rule_common", "memory_rule_priority", "memory_rule_auto",
                     "memory_rule_style", "memory_rule_project", "memory_rule_custom", "memory_rule_guide")
        for key in _mem_rule:
            value = getattr(req, key)
            if isinstance(value, str) and value.strip():
                cfg[key] = value.strip()
        saved = get_context_config_store().set_config(cfg, tid)
        _audit_record("保存上下文管理配置", acct["account_id"], "context-config", acct, request)
        return saved


    def get_my_asset_mounts(acct: dict = Depends(get_current_account)):
        """当前账号已挂载的资产（第二层 optional 的用户选择）。"""
        return {"mounted": get_asset_mount_store().mounted(acct["account_id"])}


    def _validate_mount(req, account):
        if req.asset_type not in ('capability', 'resource'):
            raise HTTPException(400, '只支持能力/资源的会话挂载')
        eligible = get_chat_assets(account, mounted_only=False, surface='selection')
        if not any(r['asset_type'] == req.asset_type and r['asset_id'] == req.asset_id for r in eligible):
            raise HTTPException(404, '该账号没有可挂载的对话能力，或能力已停用')

    def mount_asset(req: AssetMountRequest, acct: dict = Depends(get_current_account), request: Request = None):
        _validate_mount(req, acct)
        get_asset_mount_store().mount(acct['account_id'], req.asset_type, req.asset_id)
        _audit_record('调整会话挂载', acct['account_id'], req.asset_id, acct, request)
        return {'ok': True}

    def unmount_asset(req: AssetMountRequest, acct: dict = Depends(get_current_account), request: Request = None):
        get_asset_mount_store().unmount(acct['account_id'], req.asset_type, req.asset_id)
        _audit_record('取消会话挂载', acct['account_id'], req.asset_id, acct, request)
        return {'ok': True}

    def get_my_chat_assets(acct: dict = Depends(get_current_account), scope: Literal['conversation','selection']='conversation'):
        from ..conversation_mounts import public_catalog
        return public_catalog(get_chat_assets(acct, mounted_only=False, include_unavailable=True, surface=scope))

    def _target(aid, actor):
        rights = set(actor.get('permissions') or [])
        global_admin = bool(rights & {'platform:admin', 'account:manage'})
        local_admin = bool(rights & {'tenant:admin', 'account:manage_tenant'})
        if not (global_admin or local_admin):
            raise HTTPException(403, '无权管理账号的会话选择')
        target = get_tenant_store().get_account(aid)
        if not target or (not global_admin and target['tenant_id'] != actor['tenant_id']):
            raise HTTPException(404, '账号不存在')
        return get_account_context(aid) or {'account_id': aid, 'tenant_id': target['tenant_id'], 'permissions': []}

    def get_account_asset_mounts(aid: str, acct: dict = Depends(get_current_account)):
        from ..conversation_mounts import public_catalog
        target = _target(aid, acct)
        return {'mounted': get_asset_mount_store().mounted(aid),
                **public_catalog(get_chat_assets(target, mounted_only=False, include_unavailable=True, surface='selection'))}

    def mount_account_asset(aid: str, req: AssetMountRequest, acct: dict = Depends(get_current_account), request: Request = None):
        target = _target(aid, acct)
        _validate_mount(req, target)
        get_asset_mount_store().mount(aid, req.asset_type, req.asset_id)
        _audit_record('代调会话挂载', aid, req.asset_id, acct, request)
        return {'ok': True}

    def unmount_account_asset(aid: str, req: AssetMountRequest, acct: dict = Depends(get_current_account), request: Request = None):
        _target(aid, acct)
        get_asset_mount_store().unmount(aid, req.asset_type, req.asset_id)
        _audit_record('代取消会话挂载', aid, req.asset_id, acct, request)
        return {'ok': True}


    def my_storage_usage(acct: dict = Depends(get_current_account)):
        """当前账号的资料库/运行记录用量 + 生效上限（只读，不在前台编辑平台策略）。"""
        cfg = get_storage_control_store().get_config(acct["tenant_id"])
        lib = get_storage_control_store().library_usage(acct["tenant_id"], acct["account_id"])
        rr = get_storage_control_store().run_records_usage(acct["tenant_id"], acct["account_id"])
        return {
            "library": {
                "count": lib["count"], "size_bytes": lib["size_bytes"],
                "count_limit": cfg["library"]["count_limit"],
                "size_limit_bytes": cfg["library"]["size_limit_bytes"],
            },
            "run_records": {
                "count": rr["count"], "size_bytes": rr["size_bytes"],
                "count_limit": cfg["run_records"]["count_limit"],
                "size_limit_bytes": cfg["run_records"]["size_limit_bytes"],
                "cleanup_enabled": cfg["run_records"]["cleanup_enabled"],
                "retention_days": cfg["run_records"]["retention_days"],
            },
        }


    return {
        'get_storage_control': get_storage_control,
        'set_storage_control': set_storage_control,
        'get_context_config': get_context_config,
        'set_context_config': set_context_config,
        'get_my_asset_mounts': get_my_asset_mounts,
        'get_my_chat_assets': get_my_chat_assets,
        'get_account_asset_mounts': get_account_asset_mounts,
        'mount_account_asset': mount_account_asset,
        'unmount_account_asset': unmount_account_asset,
        'mount_asset': mount_asset,
        'unmount_asset': unmount_asset,
        'my_storage_usage': my_storage_usage,
    }
