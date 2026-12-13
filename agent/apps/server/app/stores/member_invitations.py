"""Single-use activation for newly created member accounts; existing accounts cannot enroll."""
import hashlib
import secrets
from datetime import datetime, timedelta, timezone
from fastapi import HTTPException

from ..auth import (AuthProvider, effective_account_permissions, management_scope, protect_management_target,
                    validate_capability_grants)
from ..iam_policy import source_org
from ..passwords import hash_password
from ..security_audit import queue_event
from ..store_base import _db_exec, _db_fetchone
from ..tenant_authorization import tenant_authorization_live


def initialize_invitations(connection):
    _db_exec(connection, """CREATE TABLE IF NOT EXISTS member_invitation (
        account_id TEXT PRIMARY KEY, digest TEXT UNIQUE, issuer TEXT NOT NULL, issuer_tenant TEXT NOT NULL,
        expires_at TEXT NOT NULL, state TEXT NOT NULL, revision INTEGER NOT NULL)""")
    # Every credential/disable path invalidates outstanding invitations, including legacy writes.
    _db_exec(connection, """CREATE TRIGGER IF NOT EXISTS invalidate_member_invitation
        AFTER UPDATE OF password,status ON account
        WHEN OLD.password IS NOT NEW.password OR NEW.status='disabled'
        BEGIN UPDATE member_invitation SET state='closed',digest=NULL,revision=revision+1
        WHERE account_id=NEW.id AND state IN ('pending','revoked'); END""")
    _db_exec(connection, """CREATE TRIGGER IF NOT EXISTS delete_member_invitation AFTER DELETE ON account
        BEGIN DELETE FROM member_invitation WHERE account_id=OLD.id; END""")


def _digest(token):
    return hashlib.sha256(token.encode()).hexdigest()


def _new_link():
    return {"token":secrets.token_urlsafe(32),
            "expires_at":(datetime.now(timezone.utc) + timedelta(hours=24)).isoformat()}


def _audit(connection, action, principal, target):
    return queue_event(connection, {"category":"identity", "action":"identity.invitation_" + action,
                       "object_id":target["id"], "phase":"finished", "outcome":"success"}, principal,
                       scope_tenant_id=target["tenant_id"])


def open_new_account_invitation(connection, account, actor):
    """Called only by audited account insertion, in the same account/seat transaction."""
    if account.get("password"):
        raise HTTPException(422, "由成员设置密码时，请留空初始密码")
    link = _new_link()
    connection.execute("INSERT INTO member_invitation VALUES(?,?,?,?,?,'pending',1)",
        (account["id"], _digest(link["token"]), actor["account_id"], actor["tenant_id"], link["expires_at"]))
    _audit(connection, "issued", actor, account)
    return link


def _manageable(view, actor, aid):
    fresh = AuthProvider(view).account_context(actor["account_id"])
    if not fresh or fresh["tenant_id"] != actor["tenant_id"] or not set(fresh["permissions"]).intersection(
            {"platform:admin","account:manage","account:manage_tenant"}):
        raise HTTPException(403, "缺少成员管理权限")
    target = view.get_account(aid)
    if not target:
        raise HTTPException(404, "对象不存在")
    management_scope(fresh, target["tenant_id"], "account:manage")
    protect_management_target(fresh, effective_account_permissions(view, target))
    validate_capability_grants(fresh, source_org(view, target).get("capabilities") or [], [])
    return fresh, target


def invitation_status(store, actor, aid):
    _manageable(store, actor, aid)
    row = _db_fetchone(store._conn, "SELECT state,expires_at,revision FROM member_invitation WHERE account_id=?", (aid,))
    if not row:
        return {"state":"none"}
    result = dict(row)
    if result["state"] == "pending" and result["expires_at"] <= datetime.now(timezone.utc).isoformat():
        result["state"] = "expired"
    return result


def manage_invitation(store, actor, aid, operation, expected):
    with store._security_change_transaction() as (connection, view):
        fresh, target = _manageable(view, actor, aid)
        row = connection.execute("SELECT state,revision FROM member_invitation WHERE account_id=?", (aid,)).fetchone()
        if not row:
            raise HTTPException(404, "该成员没有入职邀请")
        if (row["state"] not in {"pending","revoked"} or target.get("password") or target["status"] != "active"
               or not tenant_authorization_live(view.get_tenant(target["tenant_id"]),datetime.now(timezone.utc))):
            raise HTTPException(409, "该成员不再处于邀请开通阶段")
        if row["revision"] != expected:
            raise HTTPException(409, "邀请状态已变化，请重新读取")
        if operation == "revoke":
            if row["state"] == "revoked":
                return {"state":"revoked","revision":expected}
            connection.execute("UPDATE member_invitation SET state='revoked',digest=NULL,revision=revision+1 "
                               "WHERE account_id=?", (aid,))
            _audit(connection, "revoked", fresh, target)
            return {"state":"revoked","revision":expected+1}
        link = _new_link()
        connection.execute("UPDATE member_invitation SET state='pending',digest=?,issuer=?,issuer_tenant=?,"
                           "expires_at=?,revision=revision+1 WHERE account_id=?",
                           (_digest(link["token"]),fresh["account_id"],fresh["tenant_id"],link["expires_at"],aid))
        _audit(connection, "reissued", fresh, target)
        return {**link, "state":"pending", "revision":expected+1}


def redeem_invitation(store, token, password):
    denied = "邀请已失效或不可用"
    if not 1 <= len(password) <= 256 or len(token) != 43:
        raise HTTPException(400, "请提供有效邀请和 1 至 256 个字符的密码")
    digest = _digest(token)
    now = datetime.now(timezone.utc).isoformat()
    pending = _db_fetchone(store._conn, "SELECT account_id FROM member_invitation WHERE digest=? "
                           "AND state='pending' AND expires_at>?", (digest,now))
    if not pending:
        raise HTTPException(410, denied)
    # Do expensive password work only after finding a live digest and outside the write lock.
    hashed = hash_password(password)
    with store._security_change_transaction() as (connection, view):
        current = datetime.now(timezone.utc)
        row = connection.execute("SELECT * FROM member_invitation WHERE digest=? AND state='pending' "
                                 "AND expires_at>?", (digest,current.isoformat())).fetchone()
        if not row:
            raise HTTPException(410, denied)
        try:
            _, account = _manageable(view, {"account_id":row["issuer"], "tenant_id":row["issuer_tenant"]}, row["account_id"])
        except HTTPException:
            raise HTTPException(410, denied) from None
        if (account.get("password") or account["status"] != "active" or not
                tenant_authorization_live(view.get_tenant(account["tenant_id"]), current)):
            raise HTTPException(410, denied)
        connection.execute("UPDATE member_invitation SET state='accepted',digest=NULL,revision=revision+1 WHERE account_id=?",
                           (account["id"],))
        connection.execute("UPDATE account SET password=? WHERE id=?", (hashed,account["id"]))
        connection.execute("DELETE FROM session WHERE account_id=?", (account["id"],))
        _audit(connection, "accepted", {"account_id":account["id"], "tenant_id":account["tenant_id"]}, account)
        return {"ok":True,"username":account["username"]}
