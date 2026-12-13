"""认证与权限（决定账 #17 / 权限系统设计.md）。

- 权限目录（单一权威源）：10 个动作权限点，挂 account.permissions。
- 身份模板：4 个「一键勾选」预设，不是领域对象（贴合 #15）。
- 鉴权依赖：get_current_account（解析 Bearer 令牌）+ require_permission（权限校验）。
"""
from __future__ import annotations

from datetime import datetime, timezone
import secrets

from fastapi import Depends, Header, HTTPException

from .store import TenantStore

# ---- 权限目录（单一权威源） ----
# 决定账 #52：删除 capability:use——能力可见性交给「组织分配；仅platform:admin保留最高治理范围」，不再用动作权限点。
# 决定账 #59：权限组=组织统一管三权，控制权限补齐为四类 20 个权限点。
PERMISSION_CATALOG: list[tuple[str, str]] = [
    # 平台管理
    ("platform:admin", "平台级管理"),
    ("tenant:manage", "管理租户（建/续/删）"),
    ("account:manage", "跨租户管理账号"),
    ("group:manage", "跨租户管理权限组"),
    # 租户管理
    ("tenant:admin", "管理本租户"),
    ("account:manage_tenant", "管理本租户账号"),
    ("group:manage_tenant", "管理本租户权限组"),
    ("org:manage", "管理组织 / 权限组"),
    # 资产 / 任务
    ("capability:edit", "修改能力 / 提交待发布"),
    ("publish", "正式发布能力 / 资源"),
    ("resource:query", "查询资源"),
    ("resource:manage", "管理资源"),
    ("task:run", "创建 / 运行任务"),
    ("task:manage", "管理任务"),
    # 数据 / 审计
    ("file:share", "共享文件"),
    ("data:export", "生成 / 修改办公文件（含数据导出）"),
    ("backup:tenant", "备份与恢复本客户业务数据（需显式授予）"),
    ("file:manage", "管理个人空间"),
    ("memory:read", "查看记忆"),
    ("memory:contribute", "贡献集体记忆"),
    ("cross_tenant:read", "跨租户只读"),
    ("audit:read", "查看审计日志"),
    ("audit:export", "导出审计日志（需显式授予）"),
    ("audit:manage", "管理安全草稿、检查与材料（需显式授予）"),
    ("audit:review", "追加审计复核（需显式授予）"),
]

ALL_PERMISSIONS = [k for k, _ in PERMISSION_CATALOG]
# Customer private-data backup is opt-in, not implicit administrator elevation.
EXPLICIT_DATA_PERMISSIONS = {"backup:tenant", "audit:export", "audit:manage", "audit:review"}
DEFAULT_ADMIN_PERMISSIONS = [p for p in ALL_PERMISSIONS if p not in EXPLICIT_DATA_PERMISSIONS]

# ---- 数据权限点（决定账 #59 §4：低优先级占位，先定义清单，隔离后续接）----
# 数据权限挂在权限组 data_permissions 字段，控制「能看哪些数据」；当前只定义占位，不接过滤。
DATA_PERMISSION_CATALOG: list[tuple[str, str]] = [
    ("data:tenant", "本租户数据"),
    ("data:cross_tenant", "跨租户只读"),
    ("data:org", "本权限组数据"),
]

_LINE = ["resource:query", "task:run", "memory:read", "capability:edit"]
IDENTITY_TEMPLATES: dict[str, list[str]] = {
    "一线经办": list(_LINE),
    "领导": _LINE + ["publish", "tenant:admin"],
    "专家 / FDE": _LINE + ["publish", "memory:contribute", "cross_tenant:read"],
    "平台管理员": list(DEFAULT_ADMIN_PERMISSIONS),
}

# ---- 预设权限组（决定账 #59 §6：替代身份模板，作为权限组的初始化模板）----
# 账号挂权限组（org）继承 permissions；这些预设组是「建组时的模板」，租户可复制后自定义。
PRESET_GROUPS: dict[str, list[str]] = {
    "平台管理员": list(DEFAULT_ADMIN_PERMISSIONS),
    "租户管理员": _LINE + ["publish", "tenant:admin", "account:manage_tenant", "group:manage_tenant", "org:manage", "file:share"],
    "专家": _LINE + ["publish", "memory:contribute", "cross_tenant:read"],
    "普通用户": _LINE + ["file:share"],
}

# ---- 租户管理员默认全权限（Ben 2026-09-28 小配置）----
# 租户管理员默认展开本租户控制权限，仍扣除账号排除。
# Ben 2026-10-06：管理权不自动开放业务插件；业务能力按组织显式分配。
# 排除平台级权限（platform:admin / tenant:manage / account:manage / group:manage / cross_tenant:read）。
_PLATFORM_ONLY = {"platform:admin", "tenant:manage", "account:manage", "group:manage", "cross_tenant:read"}
TENANT_ADMIN_PERMISSIONS = [p for p in ALL_PERMISSIONS if p not in _PLATFORM_ONLY and p not in EXPLICIT_DATA_PERMISSIONS]

class _LazyTenantStore:
    """Legacy default source; importing authentication never opens a database."""
    def __init__(self):
        from threading import Lock
        self._lock = Lock()
        self._store = None

    def __getattr__(self, name):
        if self._store is None:
            with self._lock:
                if self._store is None:
                    self._store = TenantStore()
        return getattr(self._store, name)


_tenant_store = _LazyTenantStore()
DEFAULT_REMEMBER_DAYS = 7
MAX_REMEMBER_DAYS = 30


def issue_session(account_id: str, remember_days: int = DEFAULT_REMEMBER_DAYS) -> str:
    """登录成功：签发不透明令牌。"""
    return AuthProvider(_tenant_store).issue_session(account_id, remember_days)


def revoke_session(token: str) -> bool:
    return AuthProvider(_tenant_store).revoke_session(token)


def revoke_account_sessions(account_id: str) -> int:
    """撤销某账号全部会话（停用/改密共同调用，决定账 #52 任务3）。"""
    return AuthProvider(_tenant_store).revoke_account_sessions(account_id)


def effective_account_permissions(store, account: dict) -> list[str]:
    """One current-rights calculation for login, API and background tasks."""
    permissions = store.effective_permissions(account)
    if "tenant:admin" in permissions:
        excluded = set(account.get("permission_remove") or [])
        permissions += [p for p in TENANT_ADMIN_PERMISSIONS if p not in permissions and p not in excluded]
    return permissions


def _tenant_authorization_live(tenant: dict | None) -> bool:
    from .tenant_authorization import tenant_authorization_live
    return tenant_authorization_live(tenant, datetime.now(timezone.utc))


def require_any_permission(*permissions: str):
    def check(acct: dict = Depends(get_current_account)) -> dict:
        current = set(acct.get("permissions") or [])
        if "platform:admin" not in current and not current.intersection(permissions):
            raise HTTPException(status_code=403, detail="缺少权限：" + " / ".join(permissions))
        return acct
    return check


def management_scope(acct: dict, tenant_id: str, global_permission: str) -> None:
    current = set(acct.get("permissions") or [])
    if "platform:admin" not in current and global_permission not in current and tenant_id != acct.get("tenant_id"):
        raise HTTPException(status_code=404, detail="对象不存在")


def protect_management_target(acct: dict, permissions: list[str]) -> None:
    current = set(acct.get("permissions") or [])
    if "platform:admin" in current:
        return
    privileged = set(permissions)
    if not privileged.issubset(current):
        raise HTTPException(status_code=403, detail="不能管理权限高于自己的账号或组织")


def validate_permission_grants(acct: dict, proposed: list[str], existing: list[str] = ()) -> None:
    current = set(acct.get("permissions") or [])
    if "platform:admin" not in current and not (set(proposed) - set(existing)).issubset(current):
        raise HTTPException(status_code=403, detail="不能授予自己没有的权限")


def validate_capability_grants(acct: dict, proposed: list[str], existing: list[str]) -> None:
    if "platform:admin" not in (acct.get("permissions") or []):
        if not (set(proposed) - set(existing)).issubset(set(acct.get("org_capabilities") or [])):
            raise HTTPException(status_code=403, detail="不能分配自己未获授权的能力")


def account_context(account_id: str) -> dict | None:
    """Read current account rights without issuing a session; never inherit an administrator's rights."""
    return AuthProvider(_tenant_store).account_context(account_id)



def identity_source_for_account_resolver(resolver):
    """Use the exact identity authority selected by the platform bootstrap.

    Unknown adapters need an explicit audit factory; never infer from a client DB
    directory or import main to obtain its global runtime.
    """
    if resolver is account_context:
        store = _tenant_store
    elif (isinstance(getattr(resolver, '__self__', None), AuthProvider) and
          getattr(resolver, '__func__', None) is AuthProvider.account_context):
        store = resolver.__self__.store
    else:
        return None
    return store.db_path.resolve()


def security_audit_for_account_resolver(resolver):
    source = identity_source_for_account_resolver(resolver)
    if source is None:return None
    from .security_audit import AuditSource,register_platform_source,platform_source_receiver,platform_source_delivery
    def check_identity():
        if identity_source_for_account_resolver(resolver)!=source:
            raise PermissionError('audit_source_identity_changed')
    def register(path):
        check_identity()
        return register_platform_source(source,path)
    def receiver():
        check_identity()
        return platform_source_receiver(source)
    register(source)
    return AuditSource(source,receiver_factory=receiver,register_source=register,
                       delivery_scope=lambda:platform_source_delivery(source))


def resolve_account(token: str) -> dict | None:
    """Resolve a live session using current account and organization rights."""
    return AuthProvider(_tenant_store).resolve_account(token)


def get_current_account(authorization: str | None = Header(default=None)) -> dict:
    """FastAPI 依赖：解析 Bearer 令牌 → 当前账号；未登录 / 失效抛 401。"""
    return AuthProvider(_tenant_store).get_current_account(authorization)


def check_permission(acct: dict, perm: str) -> None:
    """平台管理不隐式授予须显式分配的权限。"""
    perms = set(acct.get("permissions") or [])
    if perm not in perms and (perm in ("audit:export", "audit:manage", "audit:review") or "platform:admin" not in perms):
        raise HTTPException(status_code=403, detail=f"缺少权限：{perm}")


def require_permission(perm: str):
    """FastAPI 依赖工厂：要求当前账号具备某权限（platform:admin 视为全通过）。"""

    def _check(acct: dict = Depends(get_current_account)) -> dict:
        check_permission(acct, perm)
        return acct

    return _check


class AuthProvider:
    """Live authentication bound to the host's trusted identity store.

    Construct explicitly for an independent host. Request payloads cannot select
    the store or supply an account context. Module functions retain the original
    default-source API for existing application consumers.
    """
    def __init__(self, store):
        self.store = store

    def issue_session(self, account_id: str, remember_days: int = DEFAULT_REMEMBER_DAYS) -> str:
        """登录成功：签发不透明令牌。"""
        token = secrets.token_urlsafe(32)
        self.store.create_session(account_id, token, remember_days)
        return token


    def revoke_session(self, token: str) -> bool:
        return self.store.delete_session(token)

    def issue_audited_session(self, account_id: str, remember_days: int = DEFAULT_REMEMBER_DAYS) -> str:
        if self.account_context(account_id) is None:
            raise PermissionError('session_account_unavailable')
        token = secrets.token_urlsafe(32)
        self.store.create_audited_session(account_id, token, remember_days)
        return token

    def revoke_audited_session(self, token: str) -> bool:
        # Revocation does not require a currently authorized account or live
        # central audit database. The business transaction owns durable intent.
        return self.store.delete_audited_session(token)


    def revoke_account_sessions(self, account_id: str) -> int:
        """撤销某账号全部会话（停用/改密共同调用，决定账 #52 任务3）。"""
        return self.store.revoke_account_sessions(account_id)


    def account_context(self, account_id: str) -> dict | None:
        """Read current account rights without issuing a session; never inherit an administrator's rights."""
        acct = self.store.get_account(account_id)
        if not acct:
            return None
        if acct.get("status") != "active":
            return None
        tenant = self.store.get_tenant(acct["tenant_id"])
        if not _tenant_authorization_live(tenant):
            return None
        org_capabilities: list[str] = []
        org_data_permissions: list[str] = []
        if acct.get("org_id"):
            org = self.store.get_org(acct["org_id"])
            if org and org.get("tenant_id") == acct["tenant_id"]:
                org_capabilities = org.get("capabilities") or []
                org_data_permissions = org.get("data_permissions") or []
        # 账号有效控制权限（决定账 #59）：组织继承 + 账号附加 - 排除，统一由 effective_permissions 计算
        permissions = effective_account_permissions(self.store, acct)
        return {
            "account_id": acct["id"],
            "tenant_id": acct["tenant_id"],
            "authorization_expires_at": tenant.get("expires_at") if tenant else None,
            "permissions": permissions,
            "name": acct.get("name") or "",
            "username": acct.get("username") or "",
            "phone": acct.get("phone") or "",
            "email": acct.get("email") or "",
            "phone_confirmed": bool(acct.get("phone_confirmed")),
            "email_confirmed": bool(acct.get("email_confirmed")),
            "org_id": acct.get("org_id"),
            "org_capabilities": org_capabilities,
            "org_data_permissions": org_data_permissions,
        }


    def resolve_account(self, token: str) -> dict | None:
        """Resolve a live session using current account and organization rights."""
        sess = self.store.get_session(token)
        if not sess:
            return None
        acct = self.account_context(sess["account_id"])
        if acct is not None:
            acct["session_expires_at"] = sess["expires_at"]
        return acct


    def get_current_account(self, authorization: str | None = Header(default=None)) -> dict:
        """FastAPI 依赖：解析 Bearer 令牌 → 当前账号；未登录 / 失效抛 401。"""
        if not authorization or not authorization.lower().startswith("bearer "):
            raise HTTPException(status_code=401, detail="未登录")
        token = authorization[7:].strip()
        acct = self.resolve_account(token)
        if not acct:
            raise HTTPException(status_code=401, detail="登录已失效，请重新登录")
        return acct

