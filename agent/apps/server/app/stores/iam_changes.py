"""Preview, compare-and-set and idempotent receipt in the platform identity transaction."""
import json
import uuid
from datetime import date, datetime, timedelta, timezone

from fastapi import HTTPException

from ..auth import AuthProvider, effective_account_permissions, management_scope, validate_permission_grants
from ..iam_policy import account_projection, check_member_edit_target, revision, validate_account_catalog_change
from ..security_audit import queue_event
from ..store_base import _db_exec


def initialize_governance(connection):
    _db_exec(connection, """CREATE TABLE IF NOT EXISTS tenant_primary_contact (
        tenant_id TEXT PRIMARY KEY, account_id TEXT, revision INTEGER NOT NULL)""")
    _db_exec(connection, """CREATE TABLE IF NOT EXISTS iam_permission_preview (
        id TEXT PRIMARY KEY, actor TEXT NOT NULL, subject TEXT NOT NULL, revision TEXT NOT NULL,
        proposal TEXT NOT NULL, expires_at TEXT NOT NULL)""")
    _db_exec(connection, """CREATE TABLE IF NOT EXISTS iam_governance_change (
        actor TEXT NOT NULL, request_id TEXT NOT NULL, target TEXT NOT NULL, tenant TEXT NOT NULL,
        operation TEXT NOT NULL, fingerprint TEXT NOT NULL, previous_state TEXT NOT NULL,
        applied_state TEXT NOT NULL, reason TEXT NOT NULL, result TEXT NOT NULL, created_at TEXT NOT NULL,
        PRIMARY KEY(actor, request_id))""")


def license_state(tenant):
    return {key: tenant[key] for key in ("id", "status", "seats", "expires_at")}


def set_primary_contact(store, actor, tid, request):
    fingerprint = revision(["contact", tid, request])
    with store._security_change_transaction() as (connection, view):
        fresh = _authority(view, actor, ("tenant:manage", "tenant:admin"))
        management_scope(fresh, tid, "tenant:manage")
        if not view.get_tenant(tid):
            raise HTTPException(404, "对象不存在")
        replay = _replay(connection, fresh, request["request_id"], fingerprint)
        if replay:
            return replay
        before = view.tenant_contact(tid)
        if request["expected_revision"] != before["contact_revision"]:
            raise HTTPException(409, "主要联系人已变化，请重新读取")
        aid = request["account_id"]
        if aid is not None:
            member = connection.execute("SELECT status FROM account WHERE id=? AND tenant_id=?", (aid, tid)).fetchone()
            if not member:
                raise HTTPException(404, "对象不存在")
            if member["status"] != "active":
                raise HTTPException(409, "只能选择当前启用的成员")
        connection.execute("""INSERT INTO tenant_primary_contact(tenant_id,account_id,revision) VALUES(?,?,1)
              ON CONFLICT(tenant_id) DO UPDATE SET account_id=excluded.account_id,revision=revision+1""", (tid, aid))
        after = view.tenant_contact(tid)
        state = lambda row: {"account_id": row["primary_contact_id"], "revision": row["contact_revision"]}
        return _record(connection, fresh, tid, tid, "identity.tenant_contact_changed", request, fingerprint,
                       state(before), state(after), {"primary_contact_id": aid, "contact_revision": after["contact_revision"]})


def _authority(view, actor, permissions):
    fresh = AuthProvider(view).account_context(actor["account_id"])
    if not fresh or fresh["tenant_id"] != actor["tenant_id"] or not (
            set(fresh["permissions"]) & (set(permissions) | {"platform:admin"})):
        raise HTTPException(403, "管理权限已失效")
    return fresh


def _subject(view, actor, aid):
    target = view.get_account(aid)
    if not target:
        raise HTTPException(404, "对象不存在")
    management_scope(actor, target["tenant_id"], "account:manage")
    check_member_edit_target(view, actor, target)
    return target


def _check_proposal(view, actor, target, proposal):
    previous = {"permission_add": target["permission_add"], "permission_remove": target["permission_remove"]}
    proposed = {**target, **proposal}
    validate_account_catalog_change(view, proposed, target)
    validate_permission_grants(actor, proposal["permission_add"], previous["permission_add"])
    validate_permission_grants(actor, effective_account_permissions(view, proposed),
                               effective_account_permissions(view, target))
    return previous, proposed


def preview_permissions(store, actor, aid, proposal, expected):
    now = datetime.now(timezone.utc)
    with store._security_change_transaction() as (connection, view):
        fresh = _authority(view, actor, ("account:manage", "account:manage_tenant"))
        target = _subject(view, fresh, aid)
        before, proposed = _check_proposal(view, fresh, target, proposal)
        tenant = view.get_tenant(target["tenant_id"])
        current = account_projection(view, target, tenant, now)
        if current["policy_revision"] != expected:
            raise HTTPException(409, "成员或组织权限已变化，请重新读取后预览")
        after = account_projection(view, proposed, tenant, now)
        preview_id = uuid.uuid4().hex
        connection.execute("DELETE FROM iam_permission_preview WHERE expires_at<=?", (now.isoformat(),))
        connection.execute("INSERT INTO iam_permission_preview VALUES(?,?,?,?,?,?)",
            (preview_id, fresh["account_id"], aid, expected, json.dumps(proposal),
             (now + timedelta(minutes=15)).isoformat()))
        return {"preview_id": preview_id, "expected_revision": expected, "before": before, "after": proposal,
                "changes": [{"key": old["key"], "label": old["label"], "before": old["decision"],
                             "after": new["decision"], "sources_before": old["sources"], "sources_after": new["sources"]}
                            for old, new in zip(current["rows"], after["rows"])
                            if (old["decision"], old["sources"]) != (new["decision"], new["sources"])],
                "scope": {"tenant_id": target["tenant_id"], "subject_id": aid}}


def _replay(connection, actor, request_id, fingerprint):
    row = connection.execute("SELECT fingerprint,result FROM iam_governance_change "
                             "WHERE actor=? AND request_id=?", (actor["account_id"], request_id)).fetchone()
    if row and row["fingerprint"] != fingerprint:
        raise HTTPException(409, "该请求编号已用于其他变更")
    return json.loads(row["result"]) if row else None


def _record(connection, actor, tid, target, operation, request, fingerprint, before, after, result):
    audit_id = queue_event(connection, {"category": "identity", "action": operation, "object_id": target,
                           "operation_id": uuid.uuid4().hex, "request_id": request["request_id"],
                           "before_version": revision(before), "after_version": revision(after),
                           "phase": "finished", "outcome": "success"}, actor, scope_tenant_id=tid)
    result = {**result, "audit_ref": audit_id, "audit_status": "pending"}
    connection.execute("INSERT INTO iam_governance_change VALUES(?,?,?,?,?,?,?,?,?,?,?)",
        (actor["account_id"], request["request_id"], target, tid, operation, fingerprint,
         json.dumps(before), json.dumps(after), request["reason"], json.dumps(result),
         datetime.now(timezone.utc).isoformat()))
    return result


def confirm_permissions(store, actor, aid, request):
    now = datetime.now(timezone.utc)
    fingerprint = revision(["permission", aid, request])
    with store._security_change_transaction() as (connection, view):
        fresh = _authority(view, actor, ("account:manage", "account:manage_tenant"))
        target = _subject(view, fresh, aid)
        replay = _replay(connection, fresh, request["request_id"], fingerprint)
        if replay:
            return replay
        preview = connection.execute("SELECT * FROM iam_permission_preview WHERE id=? AND actor=? "
                    "AND subject=?", (request["preview_id"], fresh["account_id"], aid)).fetchone()
        if not preview or preview["expires_at"] <= now.isoformat():
            raise HTTPException(409, "预览已失效，请重新预览")
        tenant = view.get_tenant(target["tenant_id"])
        current = account_projection(view, target, tenant, now)
        if preview["revision"] != request["expected_revision"] or current["policy_revision"] != preview["revision"]:
            raise HTTPException(409, "成员或组织权限已变化，请重新预览")
        proposal = json.loads(preview["proposal"])
        before, proposed = _check_proposal(view, fresh, target, proposal)
        connection.execute("UPDATE account SET permissions='[]', permission_add=?, permission_remove=? WHERE id=?",
                           (json.dumps(proposal["permission_add"]), json.dumps(proposal["permission_remove"]), aid))
        connection.execute("DELETE FROM iam_permission_preview WHERE id=?", (preview["id"],))
        after = account_projection(view, proposed, tenant, now)
        return _record(connection, fresh, target["tenant_id"], aid, "identity.account_changed",
                       request, fingerprint, before, proposal, {"policy_revision": after["policy_revision"]})


def adjust_license(store, actor, tid, request):
    fingerprint = revision(["license", tid, request])
    with store._security_change_transaction() as (connection, view):
        fresh = _authority(view, actor, ("tenant:manage",))
        tenant = view.get_tenant(tid)
        if not tenant:
            raise HTTPException(404, "租户不存在")
        replay = _replay(connection, fresh, request["request_id"], fingerprint)
        if replay:
            return replay
        before = license_state(tenant)
        if request["expected_revision"] != revision(before):
            raise HTTPException(409, "租户授权已变化，请重新读取后确认")
        seats = request["seats"]
        _, used = view.tenant_usage_counts(tid)
        if seats < used:
            raise HTTPException(409, "席位不能少于已有账号数")
        expiry = before["expires_at"]
        if request["days"]:
            today = datetime.now(timezone(timedelta(hours=8))).date()
            try:
                base = date.fromisoformat(expiry) if expiry else today
                expiry = (max(base, today) + timedelta(days=request["days"])).isoformat()
            except (ValueError, OverflowError):
                raise HTTPException(409, "服务到期日无法按天顺延，请核对原记录") from None
        after = {**before, "seats": seats, "expires_at": expiry}
        connection.execute("UPDATE tenant SET seats=?,expires_at=? WHERE id=?", (seats, expiry, tid))
        return _record(connection, fresh, tid, tid, "identity.tenant_license_changed", request, fingerprint,
                       before, after, {**after, "license_revision": revision(after)})
