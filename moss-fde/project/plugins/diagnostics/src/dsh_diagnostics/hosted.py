"""Hosted application feedback service; legacy diagnostics operations are retired."""
from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
import threading

from dsh_plugin_runtime.host import require_principal
from dsh_plugin_runtime.client_context import get_client_context

from .feedback import FeedbackService
from .legacy_feedback import OPERATIONS as LEGACY_OPERATIONS, handle_legacy_feedback
from .store import FeedbackStore


_PERMISSIONS = {
    'diagnostics:overlay': {'diagnostics.overlay'},
    'diagnostics:analyze': {'diagnostics.analyze'},
    'diagnostics:manage': {'diagnostics.manage'},
    'diagnostics:process': {'diagnostics.process'},
    'platform:admin': {'diagnostics.manage', 'diagnostics.analyze', 'diagnostics.overlay'},
}


def _field(value, name, default=None):
    return value.get(name, default) if isinstance(value, Mapping) else getattr(value, name, default)


class Principal:
    """Trusted identity adapted for the feedback service's tenant/account checks."""

    __slots__ = ('tenant_id', 'account_id', 'permissions')

    def __init__(self, tenant_id, account_id, permissions=frozenset()):
        if not isinstance(tenant_id, str) or not tenant_id:
            raise ValueError('invalid_tenant')
        if not isinstance(account_id, str) or not account_id:
            raise ValueError('invalid_account')
        if not isinstance(permissions, (set, frozenset)) or not all(isinstance(p, str) for p in permissions):
            raise ValueError('invalid_permissions')
        self.tenant_id = tenant_id
        self.account_id = account_id
        self.permissions = frozenset(permissions)


class HostedDiagnostics:
    """Compatibility factory class; only the application feedback API is active."""

    supports_cancellation = True

    def __init__(self, context):
        self.context = context
        self._condition = threading.Condition(threading.RLock())
        self._state = 'stopped'
        self._error = None
        self._feedback_store = None
        self._feedback = None

    @staticmethod
    def principal(account):
        """Map a trusted host account to the existing plugin permission names."""
        if isinstance(account, Mapping):
            permissions = account.get('permissions', [])
            tenant_id = account.get('tenant_id')
            account_id = account.get('account_id')
        else:
            permissions = getattr(account, 'permissions', None)
            tenant_id = getattr(account, 'tenant_id', None)
            account_id = getattr(account, 'account_id', None)
        if (not isinstance(permissions, (list, tuple, set, frozenset))
                or not all(isinstance(permission, str) for permission in permissions)):
            raise ValueError('invalid_account_permissions')
        mapped = frozenset(
            right
            for permission in permissions
            for right in _PERMISSIONS.get(permission, ())
        )
        return Principal(tenant_id, account_id, mapped)

    def start(self):
        with self._condition:
            if self._state == 'ready':
                return
            self._state, self._error = 'starting', None
            try:
                data_dir = _field(self.context, 'data_dir')
                if not isinstance(data_dir, Path):
                    raise ValueError('invalid_data_dir')
                store = FeedbackStore(data_dir)
                self._feedback_store = store
                self._feedback = FeedbackService(store, self.context)
                self._state = 'ready'
            except Exception:
                if self._feedback_store is not None:
                    self._feedback_store.close()
                self._feedback_store = None
                self._feedback = None
                self._state, self._error = 'failed', 'feedback_start_failed'
                raise RuntimeError(self._error) from None

    def close(self):
        with self._condition:
            if self._state == 'stopped':
                return
            if self._feedback_store is not None:
                self._feedback_store.close()
            self._feedback_store = None
            self._feedback = None
            self._state = 'stopped'
            self._error = None

    def health(self):
        with self._condition:
            return {
                'state': self._state,
                'error': self._error,
                'service': 'application_feedback',
            }

    def call(self, operation, payload, principal, config=None, cancel_event=None):
        if operation not in ('query', 'invoke'):
            return self._err('invoke', 'unknown_operation', '不支持的Bug 台调用方式')
        try:
            require_principal(principal)
            internal = self.principal(principal)
            # Only the independent host sets this receiver for a live FDE tenant.
            # Tool conversations keep their original assignment scope.
            if (self._feedback is not None and self._feedback.client_sources == ('fde-platform',)
                    and isinstance(config, Mapping)
                    and config.get('feedback_receiver_tenant_id') == principal.tenant_id
                    and 'task:manage' in principal.permissions
                    and get_client_context(principal) is None):
                internal = Principal(internal.tenant_id, internal.account_id,
                                     internal.permissions | {'diagnostics.manage'})
        except (TypeError, ValueError, PermissionError):
            return self._err(operation, 'unauthenticated', '缺少可信登录身份')
        return self._dispatch(
            operation, payload, internal, host_principal=principal,
            config=config, cancel_event=cancel_event,
        )

    def query(self, payload, principal):
        return self._dispatch('query', payload, principal)

    def invoke(self, payload, principal):
        return self._dispatch('invoke', payload, principal)

    def _dispatch(self, method, payload, principal, *, host_principal=None,
                  config=None, cancel_event=None):
        if method not in ('query', 'invoke'):
            return self._err('invoke', 'unknown_operation', '不支持的Bug 台调用方式')
        if not isinstance(principal, Principal):
            return self._err(method, 'unauthenticated', '缺少可信登录身份')
        if not isinstance(payload, Mapping):
            return self._err(method, 'invalid_input', 'payload 必须是对象')
        if config is not None and not isinstance(config, Mapping):
            return self._err(method, 'invalid_input', 'config 必须是对象')
        operation = payload.get('operation') if 'operation' in payload else payload.get('action')
        if 'action' in payload and 'operation' in payload and payload.get('action') != operation:
            return self._err(method, 'invalid_input', 'action与operation必须一致')
        if not isinstance(operation, str) or not operation:
            return self._err(method, 'invalid_input', '缺少 operation')
        if method != 'invoke' or not (FeedbackService.supports(operation) or operation in LEGACY_OPERATIONS):
            return self._err(method, 'unknown_operation', '不支持的Bug 台操作')
        if (operation in {'feedback.prepare', 'feedback.submit'}
                and (config or {}).get('enabled') is False):
            return self._err('invoke', 'diagnostics_disabled', '暂时不接收新反馈；已有反馈仍可查看和处理。')

        with self._condition:
            if self._state != 'ready' or self._feedback is None:
                return self._err('invoke', 'feedback_not_running', 'Bug 台服务未运行')
            feedback = self._feedback
        if operation in LEGACY_OPERATIONS:
            if cancel_event is not None and cancel_event.is_set():
                return self._err(method, 'cancelled', '请求已取消')
            return handle_legacy_feedback(payload, host_principal, self.context.services)
        return feedback.handle(
            payload,
            host_principal if host_principal is not None else principal,
            principal,
            dict(config or {}),
            cancel_event=cancel_event,
        )

    @staticmethod
    def _err(method, code, message):
        envelope = {'items': [], 'total': 0} if method == 'query' else {'result': None}
        return {'ok': False, **envelope, 'error': {'code': code, 'message': message}}


def create_plugin(context):
    return HostedDiagnostics(context)


factory = create_plugin
