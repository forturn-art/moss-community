"""Narrow, anonymous account-recovery applications and admin-operated notices.

Anonymous submissions create a platform acceptance record, then notify only
active same-tenant account managers through the public user-message contract.
The requester is unverified; this flow never resets or reveals credentials.
"""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import threading
import uuid
from datetime import datetime, timedelta, timezone

from fastapi import Depends, HTTPException, Request

from .api.request_models import AuthRecoveryRequest, PublicAuthRecoveryRequest
from .auth import (
    account_context,
    effective_account_permissions,
    management_scope,
    protect_management_target,
    require_any_permission,
    validate_capability_grants,
)


_RECOVERY_SYSTEM_ACCOUNT = "system:auth-recovery"
_PUBLIC_RATE_LIMIT_PER_MINUTE = 5


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _dump(value) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


class AuthRecoveryStore:
    """Platform-owned idempotency ledger; it never opens a plugin database."""

    def __init__(self, db_path):
        self._conn = sqlite3.connect(str(db_path), check_same_thread=False, isolation_level=None)
        self._conn.row_factory = sqlite3.Row
        self._lock = threading.RLock()
        self._conn.execute("""CREATE TABLE IF NOT EXISTS auth_recovery_acceptance (
            id TEXT PRIMARY KEY, tenant_id TEXT NOT NULL, actor_id TEXT NOT NULL,
            target_id TEXT NOT NULL, request_id TEXT NOT NULL, request_hash TEXT NOT NULL,
            state TEXT NOT NULL, delivery_message_id TEXT NOT NULL DEFAULT '',
            last_error TEXT NOT NULL DEFAULT '', request_data TEXT NOT NULL DEFAULT '{}',
            delivery_result TEXT NOT NULL DEFAULT '{}', created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
            UNIQUE(tenant_id,actor_id,request_id))""")
        for name in ("request_data", "delivery_result"):
            try:
                self._conn.execute(
                    f"ALTER TABLE auth_recovery_acceptance ADD COLUMN {name} TEXT NOT NULL DEFAULT '{{}}'"
                )
            except sqlite3.OperationalError:
                pass
        self._conn.execute("""CREATE INDEX IF NOT EXISTS auth_recovery_rate
            ON auth_recovery_acceptance(tenant_id,actor_id,created_at)""")

    @staticmethod
    def _value(row):
        if row is None:
            return None
        result = dict(row)
        for key in ("request_data", "delivery_result"):
            try:
                result[key] = json.loads(result.get(key) or "{}")
            except (TypeError, ValueError):
                result[key] = {}
        return result

    def get_by_request(self, tenant_id, actor_id, request_id):
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM auth_recovery_acceptance WHERE tenant_id=? AND actor_id=? AND request_id=?",
                (tenant_id, actor_id, request_id),
            ).fetchone()
        return self._value(row)

    def prepare(self, *, tenant_id, actor_id, target_id, request_id, request_hash,
                request_data=None, max_per_minute=10, rate_limit_by_actor=False):
        request_data_json = _dump(request_data or {})
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                old = self._conn.execute(
                    "SELECT * FROM auth_recovery_acceptance WHERE tenant_id=? AND actor_id=? AND request_id=?",
                    (tenant_id, actor_id, request_id),
                ).fetchone()
                if old is not None:
                    row = self._value(old)
                    if row["request_hash"] != request_hash:
                        raise ValueError("request_conflict")
                    self._conn.execute("COMMIT")
                    return row, True
                cutoff = (_now() - timedelta(minutes=1)).isoformat()
                if rate_limit_by_actor:
                    count = self._conn.execute(
                        "SELECT COUNT(*) FROM auth_recovery_acceptance WHERE actor_id=? AND created_at>=?",
                        (actor_id, cutoff),
                    ).fetchone()[0]
                else:
                    count = self._conn.execute(
                        "SELECT COUNT(*) FROM auth_recovery_acceptance WHERE tenant_id=? AND actor_id=? AND created_at>=?",
                        (tenant_id, actor_id, cutoff),
                    ).fetchone()[0]
                if int(count) >= max_per_minute:
                    raise ValueError("rate_limited")
                now = _now().isoformat()
                values = (uuid.uuid4().hex, tenant_id, actor_id, target_id, request_id,
                          request_hash, "pending", "", "", request_data_json, "{}", now, now)
                self._conn.execute("""INSERT INTO auth_recovery_acceptance
                    (id,tenant_id,actor_id,target_id,request_id,request_hash,state,
                     delivery_message_id,last_error,request_data,delivery_result,created_at,updated_at)
                    VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""", values)
                row = self._conn.execute(
                    "SELECT * FROM auth_recovery_acceptance WHERE id=?", (values[0],)
                ).fetchone()
                self._conn.execute("COMMIT")
                return self._value(row), False
            except Exception:
                if self._conn.in_transaction:
                    self._conn.execute("ROLLBACK")
                raise

    def set_target(self, acceptance_id, target_id):
        with self._lock:
            self._conn.execute("""UPDATE auth_recovery_acceptance
                SET target_id=?,updated_at=? WHERE id=? AND state IN ('pending','failed','partial')""",
                (str(target_id or ""), _now().isoformat(), acceptance_id))
            row = self._conn.execute(
                "SELECT * FROM auth_recovery_acceptance WHERE id=?", (acceptance_id,)
            ).fetchone()
        return self._value(row)

    def mark_sent(self, acceptance_id, message_id, result=None):
        with self._lock:
            self._conn.execute("""UPDATE auth_recovery_acceptance
                SET state='sent',delivery_message_id=?,delivery_result=?,last_error='',updated_at=?
                WHERE id=? AND state IN ('pending','failed','partial')""",
                (str(message_id), _dump(result or {"message_ids": [str(message_id)]}),
                 _now().isoformat(), acceptance_id))
            row = self._conn.execute(
                "SELECT * FROM auth_recovery_acceptance WHERE id=?", (acceptance_id,)
            ).fetchone()
        return self._value(row)

    def update_delivery_result(self, acceptance_id, result):
        with self._lock:
            self._conn.execute("""UPDATE auth_recovery_acceptance
                SET delivery_result=?,updated_at=? WHERE id=? AND state IN ('sent','unresolved')""",
                (_dump(result), _now().isoformat(), acceptance_id))
            row = self._conn.execute(
                "SELECT * FROM auth_recovery_acceptance WHERE id=?", (acceptance_id,)
            ).fetchone()
        return self._value(row)

    def mark_failed(self, acceptance_id, reason, result=None):
        with self._lock:
            self._conn.execute("""UPDATE auth_recovery_acceptance
                SET state='failed',delivery_result=?,last_error=?,updated_at=?
                WHERE id=? AND state IN ('pending','failed','partial')""",
                (_dump(result or {}), str(reason)[:80], _now().isoformat(), acceptance_id))

    def mark_partial(self, acceptance_id, result):
        with self._lock:
            self._conn.execute("""UPDATE auth_recovery_acceptance
                SET state='partial',delivery_result=?,last_error='delivery_partial',updated_at=?
                WHERE id=? AND state IN ('pending','failed','partial')""",
                (_dump(result), _now().isoformat(), acceptance_id))

    def mark_unresolved(self, acceptance_id, reason, result=None):
        with self._lock:
            self._conn.execute("""UPDATE auth_recovery_acceptance
                SET state='unresolved',delivery_result=?,last_error=?,updated_at=? WHERE id=?
                AND state IN ('pending','failed','partial','unresolved')""",
                (_dump(result or {}), str(reason)[:80], _now().isoformat(), acceptance_id))


def create_handlers(*, get_recovery_store, get_tenant_store, get_audit_store,
                    get_current_account, get_host, principal_from):
    def _system_principal(tenant_id):
        return principal_from({
            "tenant_id": tenant_id,
            "account_id": _RECOVERY_SYSTEM_ACCOUNT,
            "permissions": [],
        })

    def _source_ip(request):
        return str(request.client.host or "")[:64] if request and request.client else ""

    def _public_audit(audit, request, *, key, outcome, request_hash,
                      reason="", attempted=0, sent=0, failed=0):
        value = _dump({
            "request_source_scope": "anonymous_auth_recovery",
            "request_hash": request_hash,
            "outcome": outcome,
            "reason": reason,
            "attempted": attempted,
            "sent": sent,
            "failed": failed,
        })
        try:
            return bool(audit.record_once(
                key, "账号恢复申请", "账号恢复", value,
                tenant="platform", account=_RECOVERY_SYSTEM_ACCOUNT,
                ip=_source_ip(request),
            ))
        except Exception:
            return None

    def _accepted_response(duplicate):
        return {
            "ok": True,
            "accepted": True,
            "duplicate": bool(duplicate),
            "message": "申请已受理，请联系所属单位管理员核实处理进度。",
        }

    def _anonymous_actor(request):
        # Do not persist the address in the application ledger. The audit store
        # receives the source IP through its ordinary audited field.
        source = _source_ip(request) or "missing-client-address"
        digest = hashlib.sha256(source.encode("utf-8")).hexdigest()[:32]
        return "anonymous:" + digest

    def _directory_users(directory, principal):
        users = []
        offset = 0
        while True:
            page = directory.list_users(principal, limit=500, offset=offset)
            if not isinstance(page, list):
                raise RuntimeError("directory_unavailable")
            users.extend(page)
            if len(page) < 500:
                break
            offset += len(page)
        return users

    def _legal_admin_ids(tenants, directory, principal, target):
        tenant_id = target["tenant_id"]
        listed = _directory_users(directory, principal)
        listed_ids = {row.get("id") for row in listed
                      if isinstance(row, dict) and isinstance(row.get("id"), str)}
        accounts = tenants.list_accounts(tenant_id)
        result = []
        for account in accounts:
            account_id = account.get("id")
            if (account_id not in listed_ids or account.get("tenant_id") != tenant_id
                    or account.get("status") != "active"):
                continue
            # Mirror the account reset endpoint's current authorization checks
            # using the shared permission functions. An admin label or tenant
            # role alone is not proof that the account can reset this target.
            manager = account_context(account_id)
            if manager is None or manager.get("tenant_id") != tenant_id:
                continue
            try:
                require_any_permission("account:manage", "account:manage_tenant")(acct=manager)
                management_scope(manager, tenant_id, "account:manage")
                protect_management_target(
                    manager, effective_account_permissions(tenants, target),
                )
                target_org = tenants.get_org(target.get("org_id")) if target.get("org_id") else None
                target_capabilities = (target_org or {}).get("capabilities") or []
                validate_capability_grants(manager, target_capabilities, [])
            except HTTPException:
                continue
            result.append(account_id)
        return sorted(set(result))

    def _resolve_target(tenants, data, tenant_rows, target_id=""):
        if target_id:
            target = tenants.get_account(target_id)
        else:
            target = tenants.find_account_by_username(data["username"])
        if (target is None or target.get("username") != data["username"]
                or target.get("status") != "active"):
            return None
        tenant = tenants.get_tenant(target.get("tenant_id"))
        if tenant is None or tenant.get("status") != "active":
            return None
        if data.get("tenant_code"):
            matching_unit = next((row for row in tenant_rows
                                  if row.get("code") == data["tenant_code"]), None)
            if (matching_unit is None or matching_unit.get("id") != target.get("tenant_id")
                    or tenant.get("code") != data["tenant_code"]):
                return None
        return target, tenant

    def _record_public_outcome(audit, request, row, outcome, request_hash,
                               reason="", attempted=0, sent=0, failed=0):
        key = f"auth-recovery-public:{row['id']}:{outcome}"[:200]
        return _public_audit(
            audit, request, key=key, outcome=outcome, request_hash=request_hash,
            reason=reason, attempted=attempted, sent=sent, failed=failed,
        )

    def _audit(acct, req, request, target_id, outcome, reason=""):
        audit = get_audit_store()
        if audit is None:
            return False
        source_ip = str(request.client.host or "")[:64] if request and request.client else ""
        value = _dump({
            "request_id": req.request_id,
            "request_source_scope": "authenticated_tenant_admin_api",
            "target_account_id": target_id or "",
            "outcome": outcome,
            "reason": reason,
        })
        key = f"auth-recovery:{acct['tenant_id']}:{acct['account_id']}:{req.request_id}:{outcome}"[:200]
        try:
            return bool(audit.record_once(
                key, "账号恢复受理", "账号恢复", value,
                tenant=acct["tenant_id"], account=acct["account_id"], ip=source_ip,
            ))
        except Exception:
            return False

    def accept_recovery(req: AuthRecoveryRequest, request: Request,
                        acct: dict = Depends(get_current_account)):
        permissions = set(acct.get("permissions") or [])
        if not permissions.intersection({"platform:admin", "tenant:admin", "account:manage_tenant"}):
            raise HTTPException(status_code=403, detail="缺少账号管理权限")

        tenants = get_tenant_store()
        target = tenants.find_account_by_username(req.username.strip())
        if (target is None or target.get("status") != "active"
                or target.get("tenant_id") != acct["tenant_id"]):
            if not _audit(acct, req, request, "", "rejected", "target_unavailable"):
                raise HTTPException(status_code=503, detail="受理审计暂不可用，请稍后重试")
            raise HTTPException(status_code=404, detail="账号不存在或不可受理")
        tenant = tenants.get_tenant(target["tenant_id"])
        if (tenant is None or tenant.get("status") != "active"
                or (req.tenant_code and tenant.get("code") != req.tenant_code)):
            if not _audit(acct, req, request, "", "rejected", "tenant_unavailable"):
                raise HTTPException(status_code=503, detail="受理审计暂不可用，请稍后重试")
            raise HTTPException(status_code=404, detail="账号不存在或不可受理")

        # The free-text note is not sent or stored. Its digest binds retries without
        # copying potentially sensitive request details into this ledger or audit.
        request_hash = hashlib.sha256(_dump({
            "target_id": target["id"], "tenant_id": target["tenant_id"],
            "note_hash": hashlib.sha256(req.note.strip().encode("utf-8")).hexdigest(),
        }).encode("utf-8")).hexdigest()
        try:
            row, duplicate = get_recovery_store().prepare(
                tenant_id=acct["tenant_id"], actor_id=acct["account_id"],
                target_id=target["id"], request_id=req.request_id, request_hash=request_hash,
            )
        except ValueError as exc:
            if str(exc) == "request_conflict":
                if not _audit(acct, req, request, target["id"], "rejected", "request_id_conflict"):
                    raise HTTPException(status_code=503, detail="受理审计暂不可用，请稍后重试")
                raise HTTPException(status_code=409, detail="该请求编号已用于不同的受理内容") from None
            if str(exc) == "rate_limited":
                if not _audit(acct, req, request, target["id"], "rejected", "rate_limited"):
                    raise HTTPException(status_code=503, detail="受理审计暂不可用，请稍后重试")
                raise HTTPException(status_code=429, detail="受理过于频繁，请稍后重试") from None
            raise
        if row["state"] == "sent":
            return {
                "ok": True, "acceptance_id": row["id"],
                "delivery_message_id": row["delivery_message_id"], "duplicate": True,
            }

        payload = {
            "action": "send",
            "request_id": f"auth-recovery-{row['id']}",
            "recipients": [row["target_id"]],
            "title": "账号恢复申请已受理",
            "body": "管理员已受理你的账号恢复申请，请通过你已知的官方联系渠道完成身份核验。此消息不包含密码或登录凭据。",
            "attachments": [],
        }
        try:
            host = get_host()
            if host is None or not callable(getattr(host, "call", None)):
                raise RuntimeError("user_message_unavailable")
            delivery = host.call("user-message", "invoke", payload, principal_from(acct))
        except Exception:
            get_recovery_store().mark_failed(row["id"], "user_message_unavailable")
            if not _audit(acct, req, request, target["id"], "delivery_failed", "user_message_unavailable"):
                raise HTTPException(status_code=503, detail="受理审计暂不可用，请稍后重试") from None
            raise HTTPException(status_code=502, detail="用户消息服务暂不可用，受理可安全重试") from None
        if not isinstance(delivery, dict) or delivery.get("ok") is not True or not delivery.get("message_id"):
            get_recovery_store().mark_failed(row["id"], "delivery_rejected")
            if not _audit(acct, req, request, target["id"], "delivery_failed", "delivery_rejected"):
                raise HTTPException(status_code=503, detail="受理审计暂不可用，请稍后重试")
            raise HTTPException(status_code=502, detail="用户消息服务暂不可用，受理可安全重试")

        if not _audit(acct, req, request, target["id"], "delivered"):
            get_recovery_store().mark_failed(row["id"], "audit_unavailable")
            raise HTTPException(status_code=503, detail="受理审计暂不可用，请稍后重试")
        sent = get_recovery_store().mark_sent(row["id"], delivery["message_id"])
        return {
            "ok": True, "acceptance_id": row["id"],
            "delivery_message_id": (sent or row)["delivery_message_id"],
            "duplicate": bool(duplicate or delivery.get("duplicate")),
        }

    def submit_public_recovery(req: PublicAuthRecoveryRequest, request: Request):
        data = {
            "username": req.username.strip(),
            "tenant_code": (req.tenant_code or "").strip(),
            "note": req.note.strip(),
        }
        request_id = req.request_id.strip()
        request_hash = hashlib.sha256(_dump(data).encode("utf-8")).hexdigest()
        actor_id = _anonymous_actor(request)
        request_id_hash = hashlib.sha256(request_id.encode("utf-8")).hexdigest()[:32]
        preflight_key = f"auth-recovery-public-request:{actor_id}:{request_id_hash}"[:200]

        # Check shared services before resolving the submitted account. This
        # keeps account existence from affecting global-unavailable feedback.
        try:
            recovery = get_recovery_store()
            tenants = get_tenant_store()
            audit = get_audit_store()
            host = get_host()
            if (recovery is None or tenants is None or audit is None or host is None
                    or not callable(getattr(host, "call", None))):
                raise RuntimeError("recovery_dependency_unavailable")
            preflight_audit = _public_audit(
                audit, request, key=preflight_key, outcome="request_received",
                request_hash=request_hash,
            )
            if preflight_audit is None:
                raise HTTPException(
                    status_code=503,
                    detail="找回服务暂不可用，请联系所属单位管理员",
                )
            if not preflight_audit:
                raise HTTPException(status_code=409, detail="请求编号已用于不同内容，请更换编号后重试")
            tenant_rows = tenants.list_tenants()
            recovery.get_by_request("__health_check__", "__health_check__", "__health_check__")
            services = getattr(host, "services", None)
            directory = services.get("directory") if hasattr(services, "get") else None
            if directory is None or not callable(getattr(directory, "list_users", None)):
                raise RuntimeError("directory_unavailable")
            platform_principal = _system_principal("platform")
            directory.list_users(platform_principal, limit=0, offset=0)
            readiness = host.call(
                "user-message", "invoke", {"action": "settings"}, platform_principal,
            )
            if (not isinstance(readiness, dict) or readiness.get("ok") is not True
                    or not isinstance(readiness.get("settings"), dict)):
                raise RuntimeError("user_message_unavailable")
        except HTTPException:
            raise
        except Exception:
            raise HTTPException(
                status_code=503,
                detail="找回服务暂不可用，请联系所属单位管理员",
            ) from None

        # Anonymous records belong to the platform ledger; no tenant association
        # is trusted until the submitted account and optional unit code resolve.
        scope_id = "platform"
        try:
            row, duplicate = recovery.prepare(
                tenant_id=scope_id,
                actor_id=actor_id,
                target_id="",
                request_id=request_id,
                request_hash=request_hash,
                request_data=data,
                max_per_minute=_PUBLIC_RATE_LIMIT_PER_MINUTE,
                rate_limit_by_actor=True,
            )
        except ValueError as exc:
            if str(exc) == "request_conflict":
                raise HTTPException(status_code=409, detail="请求编号已用于不同内容，请更换编号后重试") from None
            if str(exc) == "rate_limited":
                _public_audit(
                    audit, request,
                    key=f"auth-recovery-public-rate:{actor_id}:{request_id_hash}"[:200],
                    outcome="rate_limited", request_hash=request_hash, reason="rate_limited",
                )
                raise HTTPException(status_code=429, detail="请求过于频繁，请稍后重试或联系所属单位管理员") from None
            raise HTTPException(status_code=503, detail="找回服务暂不可用，请联系所属单位管理员") from None
        except Exception:
            raise HTTPException(status_code=503, detail="找回服务暂不可用，请联系所属单位管理员") from None

        if not _record_public_outcome(audit, request, row, "accepted", request_hash):
            raise HTTPException(status_code=503, detail="找回服务暂不可用，请联系所属单位管理员")
        if duplicate and row["state"] in {"sent", "unresolved"}:
            result = row.get("delivery_result") or {}
            if result.get("audit_recorded") is not True:
                is_sent = row["state"] == "sent"
                outcome = "delivery_sent" if is_sent else "unresolved"
                audit_recorded = _record_public_outcome(
                    audit, request, row, outcome, request_hash,
                    reason="" if is_sent else row.get("last_error") or "target_unavailable",
                    attempted=result.get("attempted", 0),
                    sent=result.get("sent", len(result.get("message_ids", []))),
                    failed=result.get("failed", 0),
                )
                result["audit_recorded"] = bool(audit_recorded)
                try:
                    recovery.update_delivery_result(row["id"], result)
                except Exception:
                    # The audit write is idempotent, so a later same-request retry
                    # can safely re-check it without resolving or sending again.
                    pass
            return _accepted_response(True)

        try:
            target_result = _resolve_target(
                tenants, data, tenant_rows, row.get("target_id") or "",
            )
        except Exception:
            recovery.mark_failed(row["id"], "target_lookup_unavailable", {
                "attempted": 0, "sent": 0, "failed": 0,
            })
            _record_public_outcome(
                audit, request, row, "delivery_failed", request_hash,
                reason="target_lookup_unavailable",
            )
            return _accepted_response(duplicate)

        if target_result is None:
            audit_recorded = _record_public_outcome(
                audit, request, row, "unresolved", request_hash,
                reason="target_unavailable",
            )
            recovery.mark_unresolved(row["id"], "target_unavailable", {
                "attempted": 0, "sent": 0, "failed": 0,
                "audit_recorded": bool(audit_recorded),
            })
            return _accepted_response(duplicate)

        target, tenant = target_result
        row = recovery.set_target(row["id"], target["id"]) or row
        delivery_principal = _system_principal(target["tenant_id"])
        try:
            admin_ids = _legal_admin_ids(tenants, directory, delivery_principal, target)
        except Exception:
            result = {"attempted": 0, "sent": 0, "failed": 0}
            recovery.mark_failed(row["id"], "directory_unavailable", result)
            _record_public_outcome(
                audit, request, row, "delivery_failed", request_hash,
                reason="directory_unavailable",
            )
            return _accepted_response(duplicate)

        if not admin_ids:
            result = {"attempted": 0, "sent": 0, "failed": 0}
            recovery.mark_failed(row["id"], "no_legal_admin", result)
            _record_public_outcome(
                audit, request, row, "delivery_failed", request_hash,
                reason="no_legal_admin",
            )
            return _accepted_response(duplicate)

        # The message renderer turns the platform's own ?share=<id> references
        # into links. Keep applicant-controlled text plain even if it contains
        # a string that resembles such a reference, and quote it on one line.
        contact_note = re.sub(r"\?share=", "？share=", data["note"], flags=re.IGNORECASE)
        quoted_note = json.dumps(contact_note, ensure_ascii=False)
        notice = "\n".join((
            "【未核实申请者】收到一条账号找回申请。",
            f"申请者自报登录账号：{data['username']}",
            f"所属单位：{tenant.get('name') or tenant.get('code')}",
            f"联系说明（申请者自填、未核验；单行引用）：{quoted_note if contact_note else '未提供'}",
            "申请者身份尚未核验。请沿现有账号管理流程人工核验并处理；此通知不会自动修改密码或权限。",
        ))
        message_ids = []
        failed_count = 0
        for admin_id in admin_ids:
            recipient_digest = hashlib.sha256(admin_id.encode("utf-8")).hexdigest()[:24]
            payload = {
                "action": "send",
                "request_id": f"auth-recovery-{row['id']}-{recipient_digest}",
                "recipients": [admin_id],
                "title": "账号找回申请（申请者未核实）",
                "body": notice,
                "attachments": [],
            }
            try:
                delivery = host.call("user-message", "invoke", payload, delivery_principal)
            except Exception:
                delivery = None
            if (isinstance(delivery, dict) and delivery.get("ok") is True
                    and isinstance(delivery.get("message_id"), str) and delivery["message_id"]):
                message_ids.append(delivery["message_id"])
            else:
                failed_count += 1

        sent_count = len(message_ids)
        state = "sent" if sent_count == len(admin_ids) else "partial" if sent_count else "failed"
        result = {
            "attempted": len(admin_ids),
            "sent": sent_count,
            "failed": failed_count,
            "message_ids": message_ids,
        }
        outcome = "delivery_sent" if state == "sent" else "delivery_failed"
        audit_recorded = _record_public_outcome(
            audit, request, row, outcome, request_hash,
            reason="" if state == "sent" else state,
            attempted=len(admin_ids), sent=sent_count, failed=failed_count,
        )
        result["audit_recorded"] = audit_recorded
        if state == "sent":
            recovery.mark_sent(row["id"], message_ids[0], result)
        elif state == "partial":
            recovery.mark_partial(row["id"], result)
        else:
            recovery.mark_failed(row["id"], "user_message_delivery_failed", result)
        return _accepted_response(duplicate)

    return {
        "accept_recovery": accept_recovery,
        "submit_public_recovery": submit_public_recovery,
    }
