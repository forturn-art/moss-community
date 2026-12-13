"""Tenant, organization and account handlers; existing policy is unchanged."""
import sqlite3
from fastapi import Depends, HTTPException, Response
from pydantic import BaseModel
from ..auth import (require_any_permission, management_scope, protect_management_target,
                    validate_permission_grants, validate_capability_grants, effective_account_permissions)
from ..iam_policy import organization_rights_revision

class TenantRequest(BaseModel):
    name: str
    code: str
    expires_at: str | None = None  # YYYY-MM-DD
    seats: int = 20  # 授权用户数（席位）


class TenantUpdateRequest(BaseModel):
    name: str
    code: str
    status: str = "active"
    expires_at: str | None = None
    seats: int | None = None


class TenantRenewRequest(BaseModel):
    days: int = 365


class OrgRequest(BaseModel):
    name: str
    parent_id: str | None = None
    description: str = ""


class AccountRequest(BaseModel):
    tenant_id: str
    username: str
    name: str
    org_id: str | None = None
    password: str = ""
    invite_member: bool = False
    permissions: list[str] = []  # 账号附加权限
    permission_remove: list[str] = []  # 账号排除权限
    phone: str = ""
    email: str = ""
    phone_confirmed: bool = False
    email_confirmed: bool = False


class AccountUpdateRequest(BaseModel):
    name: str
    org_id: str | None = None
    status: str = "active"
    password: str | None = None  # 传值则重置密码
    permissions: list[str] | None = None  # None=不变
    permission_remove: list[str] | None = None  # None=不变，[]=清空排除
    phone: str | None = None  # None=不变
    email: str | None = None  # None=不变
    phone_confirmed: bool | None = None  # None=不变
    email_confirmed: bool | None = None  # None=不变


def create_handlers(get_tenant_store, require_permission, _tenant_license):
    def committed_audit_status(response):
        # The account transaction already committed its local fact. Only the
        # asynchronous consumer may confirm delivery to the audit receiver.
        if response is not None:response.headers['X-Audit-Status']='pending'

    def list_tenants(acct: dict = Depends(require_any_permission("tenant:manage", "account:manage", "account:manage_tenant", "group:manage", "group:manage_tenant", "org:manage"))):
        """管理目录：全局管理者看其范围，本租户管理者仅返回自己的租户。"""
        out = []
        global_scope = bool(set(acct.get("permissions") or []) & {"platform:admin", "tenant:manage", "account:manage", "group:manage"})
        for t in get_tenant_store().tenant_directory(None if global_scope else acct["tenant_id"]):
            item = _tenant_license(t)
            item["seats_left"] = max(0, (t.get("seats") or 0) - item["account_count"])
            out.append(item)
        return out


    def create_tenant(req: TenantRequest, _: dict = Depends(require_permission("tenant:manage"))):
        return _tenant_license(get_tenant_store().create_tenant(req.name, req.code, req.expires_at, req.seats))


    def update_tenant(tid: str, req: TenantUpdateRequest, _: dict = Depends(require_permission("tenant:manage"))):
        t = get_tenant_store().update_tenant(tid, req.name, req.code, req.status, req.expires_at, req.seats)
        if t is None:
            raise HTTPException(status_code=404, detail="租户不存在")
        return _tenant_license(t)


    def renew_tenant(tid: str, req: TenantRenewRequest, _: dict = Depends(require_permission("tenant:manage"))):
        """续期：到期时间顺延 days 天（已过期则从今天起）。"""
        t = get_tenant_store().renew_tenant(tid, max(1, req.days))
        if t is None:
            raise HTTPException(status_code=404, detail="租户不存在")
        return _tenant_license(t)


    def delete_tenant(tid: str, _: dict = Depends(require_permission("tenant:manage"))):
        """有管理租户权限才允许删除；已有组织/账号仍拒绝（409）。"""
        ok, reason = get_tenant_store().delete_tenant(tid)
        if not ok:
            raise HTTPException(status_code=409, detail=reason)
        return {"ok": True}


    def list_orgs(tid: str, acct: dict = Depends(require_any_permission("group:manage", "group:manage_tenant", "org:manage", "account:manage", "account:manage_tenant"))):
        global_permission = "account:manage" if "account:manage" in (acct.get("permissions") or []) else "group:manage"
        management_scope(acct, tid, global_permission)
        return [{**org, "rights_revision": organization_rights_revision(org)}
                for org in get_tenant_store().list_orgs(tid)]


    def create_org(tid: str, req: OrgRequest, acct: dict = Depends(require_any_permission("group:manage", "group:manage_tenant", "org:manage"))):
        management_scope(acct, tid, "group:manage")
        # A05：父组织必须属于同一租户，否则 404（不改变对象）
        if req.parent_id and not get_tenant_store().org_belongs_to(req.parent_id, tid):
            raise HTTPException(status_code=404, detail="父组织不属于该租户")
        return get_tenant_store().create_org(tid, req.name, req.parent_id, req.description)


    def update_org(oid: str, req: OrgRequest, acct: dict = Depends(require_any_permission("group:manage", "group:manage_tenant", "org:manage"))):
        target = get_tenant_store().get_org(oid)
        if target is None:
            raise HTTPException(status_code=404, detail="组织不存在")
        management_scope(acct, target["tenant_id"], "group:manage")
        protect_management_target(acct, target.get("permissions") or [])
        o = get_tenant_store().update_org(oid, req.name, req.description)
        if o is None:
            raise HTTPException(status_code=404, detail="组织不存在")
        return o


    def delete_org(oid: str, acct: dict = Depends(require_any_permission("group:manage", "group:manage_tenant", "org:manage"))):
        target = get_tenant_store().get_org(oid)
        if target is None:
            raise HTTPException(status_code=404, detail="组织不存在")
        management_scope(acct, target["tenant_id"], "group:manage")
        protect_management_target(acct, target.get("permissions") or [])
        """删除组织。组织下有账号时拒绝（409）。"""
        ok, reason = get_tenant_store().delete_org(oid)
        if not ok:
            raise HTTPException(status_code=409, detail=reason)
        return {"ok": True}


    def list_accounts(tenant_id: str | None = None, acct: dict = Depends(require_any_permission("account:manage", "account:manage_tenant"))):
        if "platform:admin" not in acct["permissions"] and "account:manage" not in acct["permissions"]:
            tenant_id = tenant_id or acct["tenant_id"]
        if tenant_id is not None:
            management_scope(acct, tenant_id, "account:manage")
        return [get_tenant_store().account_public(a) for a in get_tenant_store().list_accounts(tenant_id)]


    def create_account(req: AccountRequest, acct: dict = Depends(require_any_permission("account:manage", "account:manage_tenant")), response: Response = None):
        management_scope(acct, req.tenant_id, "account:manage")
        validate_permission_grants(acct, req.permissions)
        # 授权用户数（席位）校验：已用 >= 授权 → 拒绝
        t = get_tenant_store().get_tenant(req.tenant_id)
        seats = (t or {}).get("seats") or 0
        used = len(get_tenant_store().list_accounts(req.tenant_id))
        if t is None:
            raise HTTPException(status_code=404, detail="租户不存在")
        if used >= seats:
            raise HTTPException(status_code=409, detail=f"已达授权用户数上限（{seats} 席），请到「租户管理」提升授权")
        # A05：账号绑定的组织必须属于目标租户，否则 404（不改变对象）
        if req.org_id and not get_tenant_store().org_belongs_to(req.org_id, req.tenant_id):
            raise HTTPException(status_code=404, detail="组织不属于目标租户")
        proposed = {"tenant_id": req.tenant_id, "org_id": req.org_id, "permission_add": req.permissions, "permission_remove": req.permission_remove}
        validate_permission_grants(acct, effective_account_permissions(get_tenant_store(), proposed))
        validate_capability_grants(acct, (get_tenant_store().get_org(req.org_id) or {}).get("capabilities") or [] if req.org_id else [], [])
        try:
            account = get_tenant_store().create_account_audited(req.tenant_id, req.username, req.name, None, req.org_id, req.password, req.permissions, req.phone, req.email, req.phone_confirmed, req.email_confirmed, permission_remove=req.permission_remove, actor=acct, invite_member=req.invite_member)
        except (sqlite3.Error,OSError):raise HTTPException(503,'无法持久保存账号及审计') from None
        committed_audit_status(response)
        link = account.pop("new_invitation", None)
        result = get_tenant_store().account_public(account)
        if link:
            if response is not None:
                response.headers["Cache-Control"] = "no-store"
            result["invitation"] = link
        return result


    def update_account(aid: str, req: AccountUpdateRequest, response: Response = None, acct: dict = Depends(require_any_permission("account:manage", "account:manage_tenant"))):
        cur = get_tenant_store().get_account(aid)
        if cur is None:
            raise HTTPException(status_code=404, detail="账号不存在")
        management_scope(acct, cur["tenant_id"], "account:manage")
        current_rights = effective_account_permissions(get_tenant_store(), cur)
        protect_management_target(acct, current_rights)
        # A05：账号绑定的组织必须属于该账号自己的租户，否则 404（原关联不变）
        if req.org_id and not get_tenant_store().org_belongs_to(req.org_id, cur["tenant_id"]):
            raise HTTPException(status_code=404, detail="组织不属于该账号租户")
        current_caps = (get_tenant_store().get_org(cur.get("org_id")) or {}).get("capabilities") or []
        validate_capability_grants(acct, current_caps, [])
        proposed_org = req.org_id if "org_id" in req.model_fields_set else cur.get("org_id")
        proposed_status = req.status if "status" in req.model_fields_set else cur["status"]
        proposed_caps = (get_tenant_store().get_org(proposed_org) or {}).get("capabilities") or []
        validate_capability_grants(acct, proposed_caps, current_caps)
        proposed = {**cur, "org_id": proposed_org}
        if req.permissions is not None:
            proposed["permission_add"] = req.permissions
        if req.permission_remove is not None:
            proposed["permission_remove"] = req.permission_remove
        validate_permission_grants(acct, effective_account_permissions(get_tenant_store(), proposed), current_rights)
        changes = {'name': req.name, 'role_id': None, 'org_id': proposed_org, 'status': proposed_status,
                   'password': req.password, 'permissions': req.permissions, 'phone': req.phone,
                   'email': req.email, 'phone_confirmed': req.phone_confirmed,
                   'email_confirmed': req.email_confirmed, 'permission_remove': req.permission_remove}
        try:
            a = get_tenant_store().update_account_audited(aid, changes, actor=acct, expected=cur)
        except (sqlite3.Error, OSError):
            raise HTTPException(status_code=503, detail='无法持久保存安全变更及审计') from None
        except ValueError as error:
            if str(error) == 'security_change_conflict':
                raise HTTPException(status_code=409, detail='账号已变化，请刷新后重试') from None
            raise
        if a == cur:
            if response is not None:response.headers['X-Audit-Status']='unchanged'
        else:
            committed_audit_status(response)
        if a is None:
            raise HTTPException(status_code=404, detail="账号不存在")
        return get_tenant_store().account_public(a)


    def delete_account(aid: str, acct: dict = Depends(require_any_permission("account:manage", "account:manage_tenant")), response: Response = None):
        target = get_tenant_store().get_account(aid)
        if target is None:
            raise HTTPException(status_code=404, detail="账号不存在")
        management_scope(acct, target["tenant_id"], "account:manage")
        protect_management_target(acct, effective_account_permissions(get_tenant_store(), target))
        target_caps = (get_tenant_store().get_org(target.get("org_id")) or {}).get("capabilities") or []
        validate_capability_grants(acct, target_caps, [])
        try:get_tenant_store().delete_account_audited(aid,actor=acct,expected=target)
        except (sqlite3.Error,OSError):raise HTTPException(503,'无法持久保存撤权及审计') from None
        except ValueError as error:
            if str(error)=='security_change_conflict':raise HTTPException(409,'账号已变化，请刷新后重试') from None
            raise
        committed_audit_status(response)
        return {"ok": True}

    return {'list_tenants': list_tenants, 'create_tenant': create_tenant, 'update_tenant': update_tenant, 'renew_tenant': renew_tenant, 'delete_tenant': delete_tenant, 'list_orgs': list_orgs, 'create_org': create_org, 'update_org': update_org, 'delete_org': delete_org, 'list_accounts': list_accounts, 'create_account': create_account, 'update_account': update_account, 'delete_account': delete_account}
