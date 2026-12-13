"""Scoped APP governance projections and confirmed writes."""
import sqlite3
from datetime import datetime, timezone
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, ConfigDict, Field, SecretStr, StringConstraints

from ..auth import (PRESET_GROUPS, effective_account_permissions, management_scope,
                    require_any_permission, require_permission)
from ..hosting import get_host, plugin_ready
from ..iam_policy import account_permission_options, account_projection, check_member_edit_target, permission_catalog, revision
from ..stores.iam_changes import adjust_license, confirm_permissions, license_state, preview_permissions, set_primary_contact
from ..stores.member_invitations import invitation_status, manage_invitation, redeem_invitation


_GROUPS = ("group:manage", "group:manage_tenant", "org:manage")
_ACCOUNTS = ("account:manage", "account:manage_tenant")
Key = Annotated[str, StringConstraints(min_length=1, max_length=1024)]
Revision = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]
RequestId = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$")]
Reason = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]


class Preview(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_revision: Revision
    permission_add: list[Key] = Field(max_length=4096)
    permission_remove: list[Key] = Field(max_length=4096)


class Confirm(BaseModel):
    model_config = ConfigDict(extra="forbid")
    request_id: RequestId
    expected_revision: Revision
    reason: Reason


class PermissionConfirm(Confirm):
    preview_id: Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{32}$")]


class LicenseAdjustment(Confirm):
    days: int = Field(ge=0, le=36500, strict=True)
    seats: int = Field(ge=0, le=2147483647, strict=True)


class PrimaryContact(Confirm):
    account_id: Annotated[str, StringConstraints(min_length=1, max_length=150)] | None


class InviteChange(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_revision: int = Field(ge=1, strict=True)


class InviteRedemption(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)
    token: SecretStr
    password: SecretStr


def _write(operation, *args):
    try:
        return operation(*args)
    except (sqlite3.Error, OSError):
        raise HTTPException(503, "无法保存变更及审计，可使用同一请求编号重试") from None


def create_router(get_store, tenant_license):
    router = APIRouter(prefix="/api/v1")

    @router.get("/admin/permission-catalog")
    def catalog(actor=Depends(require_permission("platform:admin"))):
        store = get_store()
        counts = store.permission_source_counts()
        entries = permission_catalog()
        for key in sorted(counts.keys() - {p["key"] for p in entries}):
            entries.append(dict(key=key, label=key, group="历史权限", lifecycle="待核实", scope="待核实",
                                consumer="未匹配到现行目录", explicit=False, review="保留原值及授权来源"))
        for entry in entries:
            entry["source_counts"] = counts.get(entry["key"], {})
            entry["templates"] = [name for name, keys in PRESET_GROUPS.items() if entry["key"] in keys]
        return {"items": entries, "templates": PRESET_GROUPS,
                "recent_changes": store.recent_governance_changes(),
                "as_of": datetime.now(timezone.utc).isoformat()}

    @router.get("/admin/account-permission-options")
    def options(actor=Depends(require_any_permission(*_ACCOUNTS, *_GROUPS))):
        return account_permission_options(actor)

    @router.get("/admin/identity-change-receipts")
    def change_receipts(tenant_id: str | None = None, account_id: str | None = None,
                        limit: int = Query(10, ge=1, le=25),
                        actor=Depends(require_any_permission("audit:read"))):
        store = get_store()
        if tenant_id is None:
            if account_id or "platform:admin" not in actor["permissions"]:
                raise HTTPException(403, "需要明确本租户范围")
        else:
            if tenant_id != actor["tenant_id"] and "platform:admin" not in actor["permissions"]:
                raise HTTPException(404, "对象不存在")
            if not store.get_tenant(tenant_id):
                raise HTTPException(404, "对象不存在")
            if account_id:
                target = store.get_account(account_id)
                if not target or target["tenant_id"] != tenant_id:
                    raise HTTPException(404, "对象不存在")
        try:
            audit_ready = "security-audit" in get_host().manifests and plugin_ready("security-audit")
        except (OSError, ValueError, RuntimeError):
            audit_ready = False
        return {"items": store.recent_governance_changes(tenant_id, account_id, limit),
                "audit_query_ready": audit_ready}

    @router.get("/tenants/{tid}/overview")
    def overview(tid: str, actor=Depends(require_any_permission("tenant:manage", *_ACCOUNTS, *_GROUPS))):
        permissions = set(actor["permissions"])
        if not permissions.intersection({"tenant:manage", "account:manage", "group:manage", "platform:admin"}):
            management_scope(actor, tid, "tenant:manage")
        store = get_store()
        tenant = store.get_tenant(tid)
        if not tenant:
            raise HTTPException(404, "对象不存在")
        now = datetime.now(timezone.utc)
        org_count, members = store.tenant_usage_counts(tid)
        can_list_members = bool(permissions & {"platform:admin", "account:manage"}
                                or tid == actor["tenant_id"] and "account:manage_tenant" in permissions)
        admins = None
        if can_list_members:
            admins = []
            for account in store.members_for_governance(tid):
                rights = effective_account_permissions(store, account)
                if "tenant:admin" in rights and "platform:admin" not in rights:
                    admins.append({"id": account["id"], "name": account["name"]})
        groups_allowed = bool(permissions & {"platform:admin", "group:manage"} or
                              tid == actor["tenant_id"] and permissions.intersection(_GROUPS))
        assignments = None
        if groups_allowed:
            assignments = [{"id": org["id"], "name": org["name"], "asset_ids": org["capabilities"]}
                           for org in store.list_orgs(tid) if org["capabilities"]]
        return {**tenant_license(tenant), "org_count": org_count, "used_accounts": members,
                "seats_left": max(0, tenant["seats"] - members), **store.tenant_contact(tid),
                "customer_admins": admins, "can_edit_contact": bool(permissions.intersection({"platform:admin", "tenant:manage"})
                                                         or tid == actor["tenant_id"] and "tenant:admin" in permissions),
                "org_assignments": assignments, "active_members_30d": store.active_tenant_members(tid, now),
                "activity_source": "近30天有对话运行或任务运行的当前成员，按账号去重",
                "license_revision": revision(license_state(tenant)), "as_of": now.isoformat()}

    @router.get("/tenants/{tid}/contact-candidates")
    def contact_candidates(tid: str, q: str = Query("", max_length=120),
                           actor=Depends(require_any_permission("tenant:manage","tenant:admin"))):
        management_scope(actor, tid, "tenant:manage")
        store = get_store()
        if not store.get_tenant(tid):
            raise HTTPException(404, "对象不存在")
        return store.tenant_contact_candidates(tid, q.strip())

    @router.post("/tenants/{tid}/primary-contact")
    def primary_contact(tid: str, body: PrimaryContact,
                        actor=Depends(require_any_permission("tenant:manage","tenant:admin"))):
        return _write(set_primary_contact, get_store(), actor, tid, body.model_dump())

    @router.get("/accounts/{aid}/effective-access")
    def effective_access(aid: str, action_key: str | None = Query(None, max_length=1024),
                         object_ref: str | None = Query(None, max_length=1024),
                         actor=Depends(require_any_permission(*_ACCOUNTS))):
        store = get_store()
        target = store.get_account(aid)
        if not target:
            raise HTTPException(404, "对象不存在")
        management_scope(actor, target["tenant_id"], "account:manage")
        result = account_projection(store, target, store.get_tenant(target["tenant_id"]))
        try:
            check_member_edit_target(store, actor, target)
        except HTTPException as error:
            if error.status_code != 403:
                raise
            result["can_edit"] = False
        else:
            result["can_edit"] = True
        if action_key:
            row = next((item for item in result["rows"] if item["key"] == action_key), None)
            if not row:
                raise HTTPException(404, "操作未登记")
            result = {**row, **{key: result[key] for key in ("subject_id", "policy_revision", "as_of")}}
        if object_ref is not None:
            result["object_decision"] = "具体对象待业务提供方判定"
            if action_key:
                result["account_decision"] = result["decision"]
                if result["decision"] == "允许":
                    result["decision"] = "待核实"
        return result

    @router.post("/accounts/{aid}/permission-preview")
    def preview(aid: str, body: Preview, actor=Depends(require_any_permission(*_ACCOUNTS))):
        proposal = {"permission_add": list(dict.fromkeys(body.permission_add)),
                    "permission_remove": list(dict.fromkeys(body.permission_remove))}
        return _write(preview_permissions, get_store(), actor, aid, proposal, body.expected_revision)

    @router.post("/accounts/{aid}/permission-confirm")
    def confirm(aid: str, body: PermissionConfirm, actor=Depends(require_any_permission(*_ACCOUNTS))):
        return _write(confirm_permissions, get_store(), actor, aid, body.model_dump())

    @router.post("/tenants/{tid}/license-adjustment")
    def license_adjustment(tid: str, body: LicenseAdjustment, actor=Depends(require_permission("tenant:manage"))):
        return _write(adjust_license, get_store(), actor, tid, body.model_dump())

    @router.get("/accounts/{aid}/invitation")
    def read_invitation(aid: str, actor=Depends(require_any_permission(*_ACCOUNTS))):
        return invitation_status(get_store(), actor, aid)

    @router.post("/accounts/{aid}/invitation/reissue")
    def reissue(aid: str, body: InviteChange, response: Response, actor=Depends(require_any_permission(*_ACCOUNTS))):
        response.headers["Cache-Control"] = "no-store"
        return _write(manage_invitation, get_store(), actor, aid, "reissue", body.expected_revision)

    @router.post("/accounts/{aid}/invitation/revoke")
    def revoke(aid: str, body: InviteChange, actor=Depends(require_any_permission(*_ACCOUNTS))):
        return _write(manage_invitation, get_store(), actor, aid, "revoke", body.expected_revision)

    @router.post("/auth/member-invitations/redeem")
    def redeem(body: InviteRedemption, response: Response):
        response.headers["Cache-Control"] = "no-store"
        return _write(redeem_invitation, get_store(), body.token.get_secret_value(), body.password.get_secret_value())

    return router
