"""Public identity values; construction and shape checks confer no authority.

Only host-authenticated input may be mapped to these values. Runtime dispatch
still verifies trusted origin, current permissions, tenant and request lifetime.
"""
from dataclasses import dataclass

@dataclass(frozen=True, slots=True)
class TrustedClientContext:
    tenant_id: str
    account_id: str
    conversation: str
    grant_id: str
    client_id: str
    source_plugin: str

    def __post_init__(self):
        for value in (
            self.tenant_id,
            self.account_id,
            self.conversation,
            self.grant_id,
            self.client_id,
            self.source_plugin,
        ):
            if not isinstance(value, str):
                raise ValueError("trusted_client_context_invalid")
        if (not self.tenant_id.strip() or not self.account_id.strip()
                or not self.grant_id.strip() or not self.client_id.strip()
                or not self.source_plugin.strip() or len(self.conversation) > 500):
            raise ValueError("trusted_client_context_invalid")


@dataclass(frozen=True)
class Principal:
    """可信身份（决定账 #45 / 方案A′ §3 冻结）：唯一构造来源是宿主 get_current_account 登录会话。

    前端请求体传的 tenant/account/permissions 一律不可信，不得反序列化为 Principal。
    """
    tenant_id: str
    account_id: str
    permissions: frozenset[str]
    client_context: TrustedClientContext | None = None

    def __post_init__(self):
        for value in (self.tenant_id, self.account_id):
            if not isinstance(value, str) or not value.strip() or len(value) > 200:
                raise ValueError('tenant_id and account_id must be explicit')
        if not isinstance(self.permissions, frozenset) or not all(isinstance(p, str) for p in self.permissions):
            raise ValueError('permissions must be a trusted frozenset')
        if self.client_context is not None:
            if (not isinstance(self.client_context, TrustedClientContext)
                    or self.client_context.tenant_id != self.tenant_id
                    or self.client_context.account_id != self.account_id):
                raise ValueError('client_context_identity_mismatch')


def require_principal(principal, required_permissions=()):
    """宿主公共执行边界（决定账 #45/#50 + 2026-09-25 独立评审 R2）：
    校验可信身份 + manifest.required_permissions 求交，缺权限在业务执行前拒绝。

    可信身份必须由宿主登录会话构造（Principal 或插件专属映射结果），不接受 None、
    不接受请求体反序列化的裸 dict。鸭子类型判定：具备 .tenant_id / .account_id /
    .permissions（str 集合）的对象方为可信。资源/原生两类接入共用此边界。
    """
    if principal is None:
        raise PermissionError('untrusted_principal_required')
    permissions = getattr(principal, 'permissions', None)
    tenant_id = getattr(principal, 'tenant_id', None)
    account_id = getattr(principal, 'account_id', None)
    if (not isinstance(permissions, (set, frozenset))
            or not all(isinstance(p, str) for p in permissions)
            or not isinstance(tenant_id, str) or not tenant_id.strip()
            or not isinstance(account_id, str) or not account_id.strip()):
        raise PermissionError('trusted_principal_required')
    missing = sorted(set(required_permissions) - permissions)
    if missing:
        raise PermissionError(f"forbidden: missing_permissions={missing}")
    return principal


def get_client_context(principal):
    """Return only context bound to a real runtime Principal and its identity."""
    if not isinstance(principal, Principal):
        return None
    context = principal.client_context
    if (not isinstance(context, TrustedClientContext)
            or context.tenant_id != principal.tenant_id
            or context.account_id != principal.account_id):
        return None
    return context


def principal_from_account(account) -> Principal:
    """从 get_current_account 结果构造可信 Principal；绝不从请求体反序列化。"""
    if isinstance(account, Principal):
        return account
    if not isinstance(account, dict):
        raise ValueError('trusted_account_required')
    permissions = account.get('permissions', [])
    if (not isinstance(permissions, (list, tuple, set, frozenset))
            or not all(isinstance(p, str) for p in permissions)):
        raise ValueError('invalid_account_permissions')
    client_context = None
    if '_client_access' in account:
        client_access = account['_client_access']
        if not isinstance(client_access, dict):
            raise ValueError('invalid_client_access_context')
        try:
            client_context = TrustedClientContext(
                tenant_id=account.get('tenant_id'),
                account_id=account.get('account_id'),
                conversation=client_access.get('conversation'),
                grant_id=client_access.get('grant_id'),
                client_id=client_access.get('client_id'),
                source_plugin=client_access.get('source_plugin'),
            )
        except (TypeError, ValueError):
            raise ValueError('invalid_client_access_context') from None
    return Principal(account.get('tenant_id'), account.get('account_id'),
                     frozenset(permissions), client_context)

