"""Hard platform baseline: product-side writes may not modify program source.

Public policy judgment consumed by the platform file-authorization chain
(``platform.files.access.v1``). Protected and business roots come from the
deployment configuration; no machine-absolute path is baked into a plugin. This
guards the product dialogue and its plugin sub-calls. Development tools keep
editing source through their own developer-authorized entry points, which never
route through this chain.
"""
from __future__ import annotations

from pathlib import Path


class SourceProtectedError(PermissionError):
    """Product-side write/delete/overwrite of protected program source."""

    code = 'source_protected'


def _norm(value) -> Path:
    path = Path(value)
    if not path.is_absolute():
        raise ValueError('absolute_file_path_required')
    # resolve() collapses '..' and symlinks so a link into the source tree is caught.
    return path.resolve()


def _inside(target: Path, root: Path) -> bool:
    return target == root or target.is_relative_to(root)


class SourceProtectionPolicy:
    """Deny writes inside a protected root unless a business root covers them."""

    version = '1'

    def __init__(self, protected_roots, allowed_roots=()):
        self.protected_roots = tuple(_norm(p) for p in protected_roots)
        self.allowed_roots = tuple(_norm(p) for p in allowed_roots)
        if not self.protected_roots:
            raise ValueError('protected_roots_required')

    def is_protected(self, value) -> bool:
        target = _norm(value)
        if any(_inside(target, root) for root in self.allowed_roots):
            return False
        return any(_inside(target, root) for root in self.protected_roots)

    def require_allowed(self, value) -> None:
        if self.is_protected(value):
            raise SourceProtectedError(
                'source_protected: 产品对话不能修改程序源码；请把源码改动交给有授权的开发工具，'
                '业务文件请写入授权目录')


_ACTIVE = None


def set_policy(policy) -> None:
    global _ACTIVE
    if policy is not None and not isinstance(policy, SourceProtectionPolicy):
        raise TypeError('invalid_source_protection_policy')
    _ACTIVE = policy


def active_policy():
    return _ACTIVE


def _policy_frame():
    """Snapshot only the trusted parent's policy for a private worker bootstrap."""
    policy = active_policy()
    if policy is not None and type(policy) is not SourceProtectionPolicy:
        raise ValueError('invalid_source_protection_policy')
    frame = {'version': '1', 'policy': None if policy is None else {
        'protected_roots': [str(path) for path in policy.protected_roots],
        'allowed_roots': [str(path) for path in policy.allowed_roots]}}
    _policy_from_frame(frame)  # Invalid parent state must fail before spawning.
    return frame


def _policy_from_frame(frame):
    if (not isinstance(frame, dict) or set(frame) != {'version', 'policy'}
            or frame['version'] != '1'):
        raise ValueError('invalid_source_protection_policy')
    policy = frame['policy']
    if policy is None:
        return None  # Explicit unconfigured standalone host, never a missing field.
    if not isinstance(policy, dict) or set(policy) != {'protected_roots', 'allowed_roots'}:
        raise ValueError('invalid_source_protection_policy')
    for roots in policy.values():
        if not isinstance(roots, list) or any(not isinstance(path, str) or not path for path in roots):
            raise ValueError('invalid_source_protection_policy')
    return SourceProtectionPolicy(policy['protected_roots'], policy['allowed_roots'])


def _install_policy_frame(frame):
    """Validate the private bootstrap and install before importing plugin code."""
    set_policy(_policy_from_frame(frame))


def enforce_write(values, *, policy=None) -> None:
    """Deny any protected write. Fail closed: a policy error never falls back to allow."""
    current = policy if policy is not None else _ACTIVE
    if current is None:
        return
    try:
        for value in values:
            current.require_allowed(value)
    except SourceProtectedError:
        raise
    except Exception:
        raise SourceProtectedError(
            'source_protected: 安全策略暂不可用，受保护写入已默认拒绝') from None
