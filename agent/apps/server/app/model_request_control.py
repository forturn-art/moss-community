"""Host-owned, ephemeral run restriction; usage accounting remains in LLMUsageStore."""
from contextlib import contextmanager
from contextvars import ContextVar
import threading
import re

_current = ContextVar('host_run_model_request_limit', default=None)


class ModelRequestLimit:
    def __init__(self, limit, tenant_id, account_id, run_id):
        if type(limit) is not int or not 1 <= limit <= 3:
            raise ValueError('invalid_model_request_limit')
        if not all(isinstance(v, str) and v.strip() for v in (tenant_id, account_id, run_id)):
            raise ValueError('model_identity_unavailable')
        self._limit = limit
        self._identity = (tenant_id, account_id)
        self._run_id = run_id
        self._reserved = 0
        self._denied = False
        self._lock = threading.Lock()

    def reserve(self, tenant_id, account_id):
        with self._lock:
            if self._identity != (tenant_id, account_id):
                raise ValueError('model_identity_conflict')
            if self._reserved >= self._limit:
                self._denied = True
                raise ValueError('model_request_limit_exhausted')
            self._reserved += 1

    def snapshot(self):
        with self._lock:
            return {'limit': self._limit, 'reserved': self._reserved, 'denied': self._denied,
                    'basis': 'conservative_host_reservations'}


def current_request_limit():
    return _current.get()


@contextmanager
def model_request_scope(limit):
    """Internal host entry; children may inherit, never replace an active restriction."""
    parent = _current.get()
    if limit is not None and not isinstance(limit, ModelRequestLimit):
        raise ValueError('invalid_model_request_limit')
    if parent is not None and limit is not None and limit is not parent:
        raise ValueError('model_request_limit_conflict')
    token = _current.set(parent if parent is not None else limit)
    try:
        yield _current.get()
    finally:
        _current.reset(token)


def enforce_request_limit(result, limit):
    """A swallowed plugin error cannot convert a denied request into run success."""
    if limit is not None and limit.snapshot()['denied']:
        result.ok = False
        result.status = 'failed'
        result.error = 'model_request_limit_exhausted'
        result.terminal_complete = False
        result.exit_code = -1
    return result


def parse_request_limit_prefix(message, explicit=None):
    """Only the literal first line controls this request; body text is otherwise untouched."""
    first, separator, body = message.partition('\n')
    first = first.removesuffix('\r')
    if first != '/限模型请求' and not first.startswith('/限模型请求 '):
        return message, explicit
    match = re.fullmatch(r'/限模型请求 ([1-3])', first)
    if not match or not separator or not body.strip():
        raise ValueError('限模型请求格式：首行 /限模型请求 3，换行填写本轮问题')
    limit = int(match[1])
    if explicit is not None and explicit != limit:
        raise ValueError('model_request_limit_conflict')
    return body, limit
