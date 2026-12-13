"""插件设置 API：GET/PUT /api/v1/plugins/{plugin_id}/settings（租户级非密配置）。

只存非密字段（enabled / max_results）；密钥走 /api/v1/settings/credentials/{provider}。
鉴权：platform:admin 可指定任意租户；tenant:admin 本租户；其余 403。写用 revision 乐观锁（409）。
"""
from __future__ import annotations

from typing import Any, Optional

from fastapi import Depends, HTTPException
from pydantic import BaseModel


class PluginSettingsPut(BaseModel):
    config: dict[str, Any] = {}
    expected_revision: Optional[int] = None


def _resolve_settings_tenant(acct: dict, tenant_id: str | None) -> str:
    """设置租户解析：platform:admin 指定任意租户（缺省本人租户），tenant:admin 仅本租户，其余 403。"""
    perms = set(acct.get("permissions") or [])
    if "platform:admin" in perms:
        return tenant_id or acct.get("tenant_id", "")
    if "tenant:admin" in perms:
        if tenant_id and tenant_id != acct["tenant_id"]:
            raise HTTPException(status_code=403, detail="租户管理员只能配置本租户")
        return acct["tenant_id"]
    raise HTTPException(status_code=403, detail="缺少配置权限")


def create_handlers(*, get_plugin_settings_service, get_current_account):
    def get_settings(plugin_id: str, tenant_id: str | None = None, acct: dict = Depends(get_current_account)):
        """读插件设置（含 revision，供乐观锁）。"""
        tid = _resolve_settings_tenant(acct, tenant_id)
        state = get_plugin_settings_service().get_state(plugin_id, tid)
        if state is None:
            raise HTTPException(status_code=404, detail="未知插件")
        return state

    def put_settings(plugin_id: str, req: PluginSettingsPut, tenant_id: str | None = None, acct: dict = Depends(get_current_account)):
        """保存插件设置（revision 冲突返回 409）。"""
        tid = _resolve_settings_tenant(acct, tenant_id)
        result = get_plugin_settings_service().update_for_tenant(plugin_id, tid, req.config, req.expected_revision)
        if not result.get("ok"):
            raise HTTPException(status_code=result.get("status", 400), detail=result.get("error"))
        return result

    return {
        "get_plugin_settings": get_settings,
        "put_plugin_settings": put_settings,
    }
