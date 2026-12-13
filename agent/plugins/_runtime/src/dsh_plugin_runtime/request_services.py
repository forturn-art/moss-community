"""Root-issued, request-bound upload authority; no worker-side issuer or retry."""
from contextlib import contextmanager
from contextvars import ContextVar, copy_context
import math
import threading
import time

from .host import HostError, require_principal
from .governance_usage import active_plugin
from .execution_scope import current_execution_cancel, current_execution_deadline

_UPLOAD_SCOPE = ContextVar('request_upload_scope', default=None)
UPLOAD_ACTIONS = frozenset(('begin', 'append', 'seal', 'publish', 'status', 'cancel'))


def _actor(principal):
    require_principal(principal)
    return principal.tenant_id, principal.account_id


def _check(cancel, deadline):
    if cancel is not None and cancel.is_set():
        raise ValueError('request_cancelled')
    if deadline is not None and time.monotonic() >= deadline:
        raise ValueError('request_timeout')


@contextmanager
def authorized_uploads(principal, producer, *, cancel_event=None, deadline=None):
    """Trusted HTTP intent for one target plugin; never a JSON/payload authority."""
    if active_plugin.get() is not None or _UPLOAD_SCOPE.get() is not None:
        raise PermissionError('upload_root_only')
    if not isinstance(producer, str) or not producer:
        raise ValueError('invalid_upload_scope')
    if deadline is not None and (type(deadline) not in (int, float) or not math.isfinite(deadline)):
        raise ValueError('invalid_upload_scope')
    inherited = current_execution_deadline()
    effective = min(inherited, math.inf if deadline is None else deadline)
    inherited_cancel = current_execution_cancel()
    class Cancellation:
        def is_set(self):
            return bool(cancel_event is not None and cancel_event.is_set()
                        or inherited_cancel is not None and inherited_cancel.is_set())
    scope = {'actor': _actor(principal), 'producer': producer, 'cancel': Cancellation(),
             'deadline': effective, 'closed': False, 'refs': set(), 'lock': threading.RLock(),
             'issuer_context': copy_context()}
    _check(scope['cancel'], effective)
    token = _UPLOAD_SCOPE.set(scope)
    try:
        yield
    finally:
        scope['closed'] = True
        from .process_transport import PEER_CLEANUP_SECONDS
        try:
            joined=scope['lock'].acquire(timeout=PEER_CLEANUP_SECONDS)
            if joined:scope['lock'].release()
        finally:_UPLOAD_SCOPE.reset(token)
        if not joined:raise HostError('peer_cleanup_pending')


@contextmanager
def _scope_lock(scope, principal, producer, cancel_event, deadline):
    while True:
        if scope['closed']:raise PermissionError('upload_scope_closed')
        if _actor(principal)!=scope['actor'] or producer!=scope['producer']:
            raise PermissionError('upload_scope_mismatch')
        _check(scope['cancel'],scope['deadline']);_check(cancel_event,deadline)
        if scope['lock'].acquire(timeout=.025):break
    try:yield
    finally:scope['lock'].release()


class RequestUploadService:
    supports_cancellation = True

    def __init__(self, dispatch):
        self._dispatch = dispatch

    def invoke(self, payload, principal, *, producer, cancel_event=None, deadline=None):
        scope = _UPLOAD_SCOPE.get()
        if scope is None:
            raise PermissionError('upload_scope_required')
        with _scope_lock(scope,principal,producer,cancel_event,deadline):
            if scope['closed']:
                raise PermissionError('upload_scope_closed')
            if _actor(principal) != scope['actor'] or producer != scope['producer']:
                raise PermissionError('upload_scope_mismatch')
            if type(payload) is not dict or payload.get('action') not in UPLOAD_ACTIONS:
                raise PermissionError('upload_action_rejected')
            if payload['action'] != 'begin' and payload.get('upload_ref') not in scope['refs']:
                raise PermissionError('upload_reference_rejected')
            _check(scope['cancel'], scope['deadline'])
            _check(cancel_event, deadline)
            class Cancellation:
                def is_set(self):
                    return scope['closed'] or scope['cancel'].is_set() or bool(cancel_event is not None and cancel_event.is_set())
            effective = min(scope['deadline'], math.inf if deadline is None else deadline)
            result = scope['issuer_context'].run(self._dispatch, payload, principal, cancel_event=Cancellation(),
                                    deadline=None if math.isinf(effective) else effective)
            if type(result) is not dict or not isinstance(result.get('upload_ref'), str):
                raise ValueError('invalid_upload_response')
            if payload['action'] == 'begin':
                scope['refs'].add(result['upload_ref'])
            elif result['upload_ref'] != payload['upload_ref']:
                raise ValueError('invalid_upload_response')
            return result
