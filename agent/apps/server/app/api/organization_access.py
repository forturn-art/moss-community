"""Organization access: equivalent handlers with explicit dynamic dependencies."""
from __future__ import annotations
import sqlite3
from ..store import PENDING
from ..hosting import current_resource_rows
from .request_models import OrgCapabilitiesRequest
from .request_models import OrgRightsRequest
from fastapi import Depends
from fastapi import HTTPException, Response
from ..auth import (require_any_permission, management_scope, protect_management_target,
                    validate_permission_grants, validate_capability_grants, effective_account_permissions)
from ..iam_policy import organization_rights_revision


def create_handlers(*,
    require_permission,
    get_resource_store,
    get_store,
    get_tenant_store,
):
    def change(oid, current, capabilities, permissions, data_permissions, acct, response):
        try:
            result = get_tenant_store().set_org_rights_audited(
                oid, capabilities, permissions, data_permissions, actor=acct, expected=current)
        except (sqlite3.Error, OSError):
            raise HTTPException(status_code=503, detail='无法持久保存安全变更及审计') from None
        except ValueError as error:
            if str(error) == 'security_change_conflict':
                raise HTTPException(status_code=409, detail='组织已变化，请刷新后重试') from None
            raise
        if response is not None:
            response.headers['X-Audit-Status'] = 'unchanged' if result == current else 'pending'
        return result

    def publish_queue(acct: dict = Depends(require_permission("platform:admin"))):
        """发布治理队列（仅平台管理员）：待发布的能力 + 资源（人工确认后 publish 生效）。"""
        items: list[dict] = []
        for cap in get_store().list_all():
            pending = [v.version_no for v in cap.versions if v.status == PENDING]
            if pending:
                items.append({"type": "capability", "id": cap.id, "name": cap.name, "pending_versions": pending})
        for res in current_resource_rows(get_resource_store().list_all()):
            pending = [v.version_no for v in res.versions if v.status == PENDING]
            if pending:
                items.append({"type": "resource", "id": res.id, "name": res.name, "pending_versions": pending})
        return items


    def set_org_capabilities(oid: str, req: OrgCapabilitiesRequest, response: Response = None, acct: dict = Depends(require_any_permission("group:manage", "group:manage_tenant", "org:manage"))):
        """给组织分配能力（决定账 #52：组织 = 用户组，账号经 org 自动继承）。仅平台管理员。"""
        current = get_tenant_store().get_org(oid)
        if current is None:
            raise HTTPException(status_code=404, detail="组织不存在")
        management_scope(acct, current["tenant_id"], "group:manage")
        current_rights = effective_account_permissions(get_tenant_store(), {"permission_add": current.get("permissions") or []})
        protect_management_target(acct, current_rights)
        validate_capability_grants(acct, req.capabilities, current.get("capabilities") or [])
        o = change(oid, current, req.capabilities, current['permissions'], current['data_permissions'], acct, response)
        if o is None:
            raise HTTPException(status_code=404, detail="组织不存在")
        return o


    def set_org_rights(oid: str, req: OrgRightsRequest, response: Response = None, acct: dict = Depends(require_any_permission("group:manage", "group:manage_tenant", "org:manage"))):
        """组织（权限组）统一分配三权（决定账 #59：能力 + 控制权限 + 数据权限）。仅平台管理员。"""
        current = get_tenant_store().get_org(oid)
        if current is None:
            raise HTTPException(status_code=404, detail="组织不存在")
        management_scope(acct, current["tenant_id"], "group:manage")
        current_rights = effective_account_permissions(get_tenant_store(), {"permission_add": current.get("permissions") or []})
        protect_management_target(acct, current_rights)
        if req.expected_revision is not None and req.expected_revision != organization_rights_revision(current):
            raise HTTPException(status_code=409, detail="组织已变化，请刷新后重试")
        validate_capability_grants(acct, req.capabilities, current.get("capabilities") or [])
        proposed_rights = effective_account_permissions(get_tenant_store(), {"permission_add": req.permissions})
        validate_permission_grants(acct, proposed_rights, current_rights)
        o = change(oid, current, req.capabilities, req.permissions, req.data_permissions, acct, response)
        if o is None:
            raise HTTPException(status_code=404, detail="组织不存在")
        return {**o, "rights_revision": organization_rights_revision(o)}


    return {
        'publish_queue': publish_queue,
        'set_org_capabilities': set_org_capabilities,
        'set_org_rights': set_org_rights,
    }
