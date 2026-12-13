"""Auth endpoints: equivalent handlers with explicit dynamic dependencies."""
from __future__ import annotations
from .request_models import ChangePasswordRequest
from .request_models import LoginRequest
from .request_models import ProfileRequest
import sqlite3

from fastapi import Depends
from fastapi import HTTPException
from fastapi import Header
from fastapi import Request
from packages.dsh_auth.fastapi import LoginVerificationFields, protected_login
from ..auth import effective_account_permissions, require_any_permission
from ..auth import DEFAULT_REMEMBER_DAYS, MAX_REMEMBER_DAYS


class WebLoginRequest(LoginRequest, LoginVerificationFields):
    pass


def create_handlers(*,
    get_data_permission_catalog,
    get_identity_templates,
    get_permission_catalog,

    get_current_account,
    issue_session,
    require_permission,
    revoke_session,
    get_tenant_store,
    resolve_remember_days=None,
    resolve_account_context=None,
    issue_audited_session=None,
    revoke_audited_session=None,
    record_login_failure=None,
    login_verification_available=None,
):
    def reject_login(status, message, reason):
        headers = {'X-DSH-Login-Error': reason}
        if callable(record_login_failure):
            try:
                record_login_failure(reason)
                state = 'pending'
            except (sqlite3.Error, OSError):
                state = 'unavailable'
            headers['X-Audit-Status'] = state
        raise HTTPException(status_code=status, detail=message, headers=headers)

    def authenticate(req: LoginRequest):
        """账号密码登录 → 签发会话令牌。"""
        acct = get_tenant_store().authenticate(req.username, req.password)
        if acct is None:
            reject_login(401, "用户名或密码错误", "invalid_credentials")
        if acct.get("status") == "disabled":
            reject_login(403, "账号已停用", "disabled")
        live_account = None
        if callable(resolve_account_context):
            live_account = resolve_account_context(acct["id"])
            if live_account is None:
                reject_login(403, "账号或租户授权已失效", "expired")
        if req.keep_login is True:
            # The explicit checkbox has a fixed server-side duration. Legacy duration
            # fields and tenant preferences apply only when older clients omit it.
            remember_days = DEFAULT_REMEMBER_DAYS
        elif req.keep_login is False:
            remember_days = 1
        else:
            # Preserve the old API: explicit days win; omission resolves tenant policy.
            remember_days = req.remember_days
        if remember_days is None:
            remember_days = DEFAULT_REMEMBER_DAYS
            if callable(resolve_remember_days):
                try:
                    configured = resolve_remember_days(live_account or acct)
                    if type(configured) is int and 1 <= configured <= MAX_REMEMBER_DAYS:
                        remember_days = configured
                except Exception:
                    # The menu provider is a preference source; failure uses the
                    # finite platform default and never creates an indefinite session.
                    remember_days = DEFAULT_REMEMBER_DAYS
        if type(remember_days) is not int or not 1 <= remember_days <= MAX_REMEMBER_DAYS:
            raise HTTPException(status_code=422, detail="remember_days 必须在 1 到 30 天之间")
        try:
            token = (issue_audited_session or issue_session)(acct["id"], remember_days)
        except PermissionError:
            raise HTTPException(403, '账号或租户授权已失效',
                                headers={'X-DSH-Login-Error': 'expired'}) from None
        except (sqlite3.Error, OSError):
            raise HTTPException(503, '登录暂不可用，请稍后重试',
                                headers={'X-DSH-Login-Error': 'temporarily_unavailable'}) from None
        audit_status = 'pending' if callable(issue_audited_session) else None
        session = get_tenant_store().get_session(token) or {}
        tenant = get_tenant_store().get_tenant(acct["tenant_id"])
        return {
            "token": token,
            **({"audit_status": audit_status} if audit_status else {}),
            "session_expires_at": session.get("expires_at"),
            "authorization_expires_at": (live_account or {}).get("authorization_expires_at", (tenant or {}).get("expires_at")),
            "account": {
                "id": acct["id"],
                "username": acct["username"],
                "name": acct["name"],
                "tenant_id": acct["tenant_id"],
                "permissions": (live_account or {}).get("permissions") or effective_account_permissions(get_tenant_store(), acct),
            },
        }

    def login(req: WebLoginRequest, request: Request = None):
        if request is None or (login_verification_available is not None and not login_verification_available()):
            return authenticate(req)
        return protected_login(request, req, get_tenant_store().db_path, authenticate)


    def me(acct: dict = Depends(get_current_account)):
        """当前登录账号（含权限与租户）。"""
        tenant = get_tenant_store().get_tenant(acct["tenant_id"])
        return {
            **acct,
            "tenant_name": (tenant or {}).get("name", ""),
            "authorization_expires_at": acct.get("authorization_expires_at", (tenant or {}).get("expires_at")),
            "session_expires_at": acct.get("session_expires_at"),
        }


    def entry_policy():
        """Tenant-neutral login policy for the unauthenticated login screen."""
        return {"ok": True, "result": {
            "remember_days": DEFAULT_REMEMBER_DAYS,
            "max_remember_days": MAX_REMEMBER_DAYS,
        }, "error": None}


    def change_password(req: ChangePasswordRequest, acct: dict = Depends(get_current_account)):
        """个人中心改密（决定账 #59 阶段3）：验证旧密码 → 改新密 + 撤销旧会话。"""
        ok, err = get_tenant_store().change_password(acct["account_id"], req.old_password, req.new_password)
        if not ok:
            raise HTTPException(status_code=400, detail=err)
        return {"ok": True}


    def update_profile(req: ProfileRequest, acct: dict = Depends(get_current_account)):
        """个人中心改资料（决定账 #59 阶段3）：姓名 + 电话 + 邮箱（用户名仅后台可改）。"""
        updated = get_tenant_store().update_profile(acct["account_id"], req.name.strip() or acct["name"], req.phone.strip(), req.email.strip(), req.phone_confirmed, req.email_confirmed)
        if updated is None:
            raise HTTPException(status_code=404, detail="账号不存在")
        return {"name": updated["name"], "phone": updated.get("phone", ""), "email": updated.get("email", "")}


    def logout(authorization: str | None = Header(default=None)):
        """退出登录，令牌失效。"""
        changed = False
        if authorization and authorization.lower().startswith("bearer "):
            try:
                changed = (revoke_audited_session or revoke_session)(authorization[7:].strip())
            except (sqlite3.Error, OSError):
                raise HTTPException(503, '退出未能持久化，请稍后重试') from None
        return {"ok": True, **({'audit_status': 'pending' if changed else 'unchanged'}
                               if callable(revoke_audited_session) else {})}


    def list_permissions(_: dict = Depends(require_any_permission("tenant:admin", "account:manage", "account:manage_tenant", "group:manage", "group:manage_tenant", "org:manage"))):
        """权限目录 + 身份模板 + 数据权限点（供后台组织/权限组勾选）。"""
        return {
            "catalog": [{"key": k, "label": v} for k, v in get_permission_catalog()],
            "templates": get_identity_templates(),
            "data_permissions": [{"key": k, "label": v} for k, v in get_data_permission_catalog()],
        }


    return {
        'login': login,
        'entry_policy': entry_policy,
        'me': me,
        'change_password': change_password,
        'update_profile': update_profile,
        'logout': logout,
        'list_permissions': list_permissions,
    }
