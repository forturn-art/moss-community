"""Existing asset administration handlers; no state initialization at import."""
from fastapi import Depends, HTTPException, Request, Response
from ..auth import get_current_account
from .asset_read_projection import capability_for_reader
from pydantic import BaseModel
from ..services.audit_support import execute_asset_transition

class CapabilityCategoryRequest(BaseModel):
    category: str


class CapabilityTagsRequest(BaseModel):
    tags: list[str]


class CapabilityIconRequest(BaseModel):
    icon: str


class CapabilityRenameRequest(BaseModel):
    name: str


class CapabilityArchiveRequest(BaseModel):
    archived: bool = True


class CapabilityMountRequest(BaseModel):
    mount: str = "chat"


class CapabilityExpiryRequest(BaseModel):
    expires_at: str | None = None  # YYYY-MM-DD；None/空 = 永久有效


class CapabilityStatusRequest(BaseModel):
    status: str = "active"  # active 上架 / offline 下架


class CapabilityReorderRequest(BaseModel):
    ids: list[str]


def create_handlers(*, get_store, get_formal, require_permission, _audit_record, DefineRequest, UpdateRequest, resolve_account_context):
    if not callable(resolve_account_context):
        raise ValueError('audit_identity_resolver_required')

    def define_capability(req: DefineRequest, _acct: dict = Depends(require_permission("platform:admin")), request: Request = None):
        """MVP #1：正式定义一项业务能力。通用入口只能进草稿态（D03）。"""
        if req.status == get_formal():
            raise HTTPException(status_code=400, detail="通用新增入口不能直接落正式版本")
        cap = get_store().define(req.spec, status=req.status)
        _audit_record("定义能力", req.spec.goal, cap.id, _acct, request)
        return cap


    def list_capabilities(include_archived: bool = False, acct: dict = Depends(get_current_account)):
        return [visible for cap in get_store().list_all(include_archived=include_archived)
                if (visible := capability_for_reader(cap, acct, get_store())) is not None]


    def get_capability(cap_id: str, acct: dict = Depends(get_current_account)):
        cap = get_store().get(cap_id)
        if cap is not None:
            cap = capability_for_reader(cap, acct, get_store())
        if cap is None:
            raise HTTPException(status_code=404, detail="能力不存在")
        return cap


    def update_capability(cap_id: str, req: UpdateRequest, _acct: dict = Depends(require_permission("platform:admin"))):
        """MVP #5/#6：通过改动进入待发布版本。通用编辑入口不能直接落正式版本（D03）。"""
        if req.status == get_formal():
            raise HTTPException(status_code=400, detail="通用编辑入口不能直接落正式版本")
        cap = get_store().update(cap_id, req.spec, status=req.status)
        if cap is None:
            raise HTTPException(status_code=404, detail="能力不存在")
        return cap


    def publish_capability(cap_id: str, major: bool = False, _acct: dict = Depends(require_permission("platform:admin")), request: Request = None, response: Response = None):
        """Trusted shared asset publication and its durable audit commit together."""
        candidate = get_store().get(cap_id)
        if candidate is None:
            raise HTTPException(404, '能力不存在')
        return execute_asset_transition(get_store(), cap_id, 'publish', kind='capability',
            actor=_acct, resolve_account=resolve_account_context, expected=candidate,
            response=response, major=major)


    def rollback_capability(cap_id: str, _acct: dict = Depends(require_permission("platform:admin")), response: Response = None):
        candidate = get_store().get(cap_id)
        if candidate is None:
            raise HTTPException(404, '能力不存在')
        return execute_asset_transition(get_store(), cap_id, 'rollback', kind='capability',
            actor=_acct, resolve_account=resolve_account_context, expected=candidate,
            response=response)


    def reject_capability(cap_id: str, _acct: dict = Depends(require_permission("platform:admin"))):
        """驳回待发布版本（§14 人工确认：不批准即删除待发布，保持正式版）。"""
        cap = get_store().reject(cap_id)
        if cap is None:
            raise HTTPException(status_code=404, detail="能力不存在")
        return cap


    def delete_capability(cap_id: str, _acct: dict = Depends(require_permission("platform:admin"))):
        """删除能力（后台技能管理）。有未发布草稿时 409（决定账 #22 草稿保护）。"""
        try:
            ok = get_store().delete(cap_id)
        except ValueError as e:
            raise HTTPException(status_code=409, detail=str(e))
        if not ok:
            raise HTTPException(status_code=404, detail="能力不存在")
        return {"ok": True}


    def set_capability_category(cap_id: str, req: CapabilityCategoryRequest, _acct: dict = Depends(require_permission("platform:admin"))):
        """能力分类（后台能力治理维护）。"""
        c = get_store().set_category(cap_id, req.category)
        if c is None:
            raise HTTPException(status_code=404, detail="能力不存在")
        return c


    def set_capability_tags(cap_id: str, req: CapabilityTagsRequest, _acct: dict = Depends(require_permission("platform:admin"))):
        """能力标签（≤3，决定账 #41）。"""
        c = get_store().set_tags(cap_id, req.tags)
        if c is None:
            raise HTTPException(status_code=404, detail="能力不存在")
        return c


    def set_capability_icon(cap_id: str, req: CapabilityIconRequest, _acct: dict = Depends(require_permission("platform:admin"))):
        """能力图标（换图标，决定账 #41）。"""
        c = get_store().set_icon(cap_id, req.icon)
        if c is None:
            raise HTTPException(status_code=404, detail="能力不存在")
        return c


    def rename_capability(cap_id: str, req: CapabilityRenameRequest, _acct: dict = Depends(require_permission("platform:admin"))):
        """能力改名（⋯ 菜单）。"""
        c = get_store().rename_capability(cap_id, req.name)
        if c is None:
            raise HTTPException(status_code=404, detail="能力不存在或名称为空")
        return c


    def archive_capability(cap_id: str, req: CapabilityArchiveRequest, _acct: dict = Depends(require_permission("platform:admin"))):
        """归档 / 恢复能力（⋯ 菜单）。"""
        c = get_store().archive_capability(cap_id, req.archived)
        if c is None:
            raise HTTPException(status_code=404, detail="能力不存在")
        return c


    def set_capability_mount(cap_id: str, req: CapabilityMountRequest, _acct: dict = Depends(require_permission("platform:admin"))):
        """能力挂载方式（none 不挂 / task 挂任务 / chat 挂对话 / both 都挂）。"""
        c = get_store().set_mount(cap_id, req.mount)
        if c is None:
            raise HTTPException(status_code=404, detail="能力不存在")
        return c


    def set_capability_expiry(cap_id: str, req: CapabilityExpiryRequest, _acct: dict = Depends(require_permission("platform:admin"))):
        """设置/清除能力有效期（到期自动从对话/任务面卸载；数据保留，可续期恢复）。"""
        c = get_store().set_expiry(cap_id, req.expires_at)
        if c is None:
            raise HTTPException(status_code=404, detail="能力不存在")
        return c


    def set_capability_status(cap_id: str, req: CapabilityStatusRequest, _acct: dict = Depends(require_permission("platform:admin"))):
        """上架/下架单一开关（决定账 #22：合并归档/挂载/有效期为一个状态）。"""
        c = get_store().set_status(cap_id, req.status)
        if c is None:
            raise HTTPException(status_code=404, detail="能力不存在")
        return c


    def reorder_capabilities(req: CapabilityReorderRequest, _acct: dict = Depends(require_permission("platform:admin"))):
        return get_store().reorder_capabilities(req.ids)


    return {
        "define_capability": define_capability,
        "list_capabilities": list_capabilities,
        "get_capability": get_capability,
        "update_capability": update_capability,
        "publish_capability": publish_capability,
        "rollback_capability": rollback_capability,
        "reject_capability": reject_capability,
        "delete_capability": delete_capability,
        "set_capability_category": set_capability_category,
        "set_capability_tags": set_capability_tags,
        "set_capability_icon": set_capability_icon,
        "rename_capability": rename_capability,
        "archive_capability": archive_capability,
        "set_capability_mount": set_capability_mount,
        "set_capability_expiry": set_capability_expiry,
        "set_capability_status": set_capability_status,
        "reorder_capabilities": reorder_capabilities,
    }
