"""Typed cleanup-only pipes and parent-held authority for short-lived receivers.

No account permission, business invocation, public service, or Cordis lifecycle
is granted by these DTOs. The supervising parent owns the bound process scope.
"""
from contextlib import contextmanager
from contextvars import ContextVar
import json
import re
import threading
import time

_DTO_KEY=object()
_worker_scope=ContextVar('cleanup_worker_request',default=None)
CLEANUP_OPERATIONS=frozenset({'cleanup_prepare','cleanup_verify','cleanup_finalize'})
MAX_CLEANUP_BYTES=16*1024*1024


def _text(value, maximum=200):
    return isinstance(value,str) and 0<len(value)<=maximum and not any(ord(c)<32 for c in value)


def _json(value):
    try:encoded=json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False)
    except (TypeError,ValueError,RecursionError):raise ValueError('invalid_cleanup_request') from None
    if len(encoded.encode())>MAX_CLEANUP_BYTES:raise ValueError('cleanup_request_limit')
    return encoded


class _CleanupRequest:
    __slots__=('_encoded',)
    def __init__(self,encoded,*,_key=None):
        if _key is not _DTO_KEY:raise TypeError('typed_cleanup_request_required')
        object.__setattr__(self,'_encoded',encoded)
    def __setattr__(self,name,value):raise TypeError('cleanup_request_immutable')
    def to_payload(self):return json.loads(self._encoded)
    def __reduce__(self):raise TypeError('cleanup_request_not_serializable')


class CleanupPrepareRequest(_CleanupRequest):
    @classmethod
    def from_payload(cls,value):
        if type(value) is not dict:raise ValueError('invalid_cleanup_request')
        mode=value.get('mode')
        if mode=='expired':
            if set(value)!={'mode','limit'} or type(value['limit']) is not int or not 1<=value['limit']<=1000:raise ValueError('invalid_cleanup_request')
        elif mode=='uncommitted_asset':
            if set(value)!={'mode','tenant','owner','asset_ref','expected_begin_key'}:raise ValueError('invalid_cleanup_request')
            if not _text(value['tenant']) or not _text(value['owner']):raise ValueError('invalid_cleanup_request')
            if value['asset_ref'] is not None and (not isinstance(value['asset_ref'],str) or re.fullmatch('[a-f0-9]{32}',value['asset_ref']) is None):raise ValueError('invalid_cleanup_request')
            if value['expected_begin_key'] is not None and not _text(value['expected_begin_key']):raise ValueError('invalid_cleanup_request')
        else:raise ValueError('invalid_cleanup_request')
        return cls(_json(value),_key=_DTO_KEY)
    @property
    def mode(self):return self.to_payload()['mode']
    @property
    def limit(self):return self.to_payload().get('limit')
    @property
    def tenant(self):return self.to_payload().get('tenant')
    @property
    def owner(self):return self.to_payload().get('owner')
    @property
    def asset_ref(self):return self.to_payload().get('asset_ref')
    @property
    def expected_begin_key(self):return self.to_payload().get('expected_begin_key')


class CleanupVerifyRequest(_CleanupRequest):
    @classmethod
    def from_payload(cls,value):
        if (type(value) is not dict or set(value)!={'batch_id','intent_digest','resource_id'}
            or any(not _text(value[k]) for k in value)):raise ValueError('invalid_cleanup_request')
        if re.fullmatch('[a-f0-9]{64}',value['intent_digest']) is None:raise ValueError('invalid_cleanup_request')
        return cls(_json(value),_key=_DTO_KEY)
    @property
    def batch_id(self):return self.to_payload()['batch_id']
    @property
    def intent_digest(self):return self.to_payload()['intent_digest']
    @property
    def resource_id(self):return self.to_payload()['resource_id']


class CleanupFinalizeRequest(_CleanupRequest):
    @classmethod
    def from_payload(cls,value):
        if (type(value) is not dict or set(value)!={'batch_id','receipts'} or not _text(value['batch_id'])
            or type(value['receipts']) is not list or len(value['receipts'])>1000):raise ValueError('invalid_cleanup_request')
        seen=set()
        for row in value['receipts']:
            if (type(row) is not dict or set(row)!={'intent_digest','request','receipt'}
                or not isinstance(row['intent_digest'],str) or re.fullmatch('[a-f0-9]{64}',row['intent_digest']) is None
                or row['intent_digest'] in seen or type(row['request']) is not dict or type(row['receipt']) is not dict):
                raise ValueError('invalid_cleanup_request')
            seen.add(row['intent_digest'])
        return cls(_json(value),_key=_DTO_KEY)
    @property
    def batch_id(self):return self.to_payload()['batch_id']
    @property
    def receipts(self):return tuple(self.to_payload()['receipts'])


_TYPES=(CleanupPrepareRequest,CleanupVerifyRequest,CleanupFinalizeRequest)


@contextmanager
def cleanup_worker_request(context,request):
    if getattr(context,'cleanup_receiver',None) is not True or type(request) not in _TYPES:
        raise PermissionError('cleanup_receiver_required')
    token=_worker_scope.set((context,request,threading.get_ident()))
    try:yield
    finally:_worker_scope.reset(token)


def require_cleanup_receiver(context,request):
    scope=_worker_scope.get()
    if (type(request) not in _TYPES or scope is None or scope[0] is not context or scope[1] is not request
        or scope[2]!=threading.get_ident() or getattr(context,'cleanup_receiver',None) is not True):
        raise PermissionError('cleanup_receiver_required')


class CleanupScope:
    """Parent-only, exact receiver/process/loaded-source scope, never a grant."""
    def __init__(self,check,*,seconds=120,cancel_event=None):
        from .governance_usage import active_plugin
        if active_plugin.get() is not None or not callable(check):raise PermissionError('cleanup_parent_required')
        if type(seconds) not in (int,float) or not 0<seconds<=120:raise ValueError('invalid_cleanup_limit')
        self._check=check;self._deadline=time.monotonic()+seconds
        self._cancel=cancel_event;self._closed=False;self._owner=None;self._binding=None
    @property
    def deadline(self):return self._deadline
    def claim(self,receiver):
        if self._owner is not None:raise PermissionError('cleanup_receiver_already_bound')
        self._owner=receiver;self.check(receiver,require_bound=False)
    def bind_running(self,receiver):
        self.check(receiver,require_bound=False)
        if self._binding is not None:raise PermissionError('cleanup_receiver_already_bound')
        process=receiver.handle.process
        self._binding=(process,process.pid,dict(receiver._loaded_digests),dict(receiver._loaded_source))
        self.check(receiver)
    def check(self,receiver,*,require_bound=True):
        from .host import HostError
        if self._closed or self._owner is not receiver:raise PermissionError('cleanup_scope_closed')
        if self._cancel is not None and self._cancel.is_set():raise HostError('request_cancelled')
        if time.monotonic()>=self._deadline:raise HostError('request_timeout')
        if self._check() is not True:raise PermissionError('cleanup_scope_revoked')
        if require_bound:
            if self._binding is None:raise PermissionError('cleanup_receiver_unbound')
            process,pid,digests,source=self._binding
            if (receiver.handle is None or receiver.handle.process is not process or process.pid!=pid or process.poll() is not None
                or receiver._loaded_digests!=digests or receiver._loaded_source!=source):
                raise PermissionError('cleanup_receiver_changed')
    def close(self):self._closed=True
    def __reduce__(self):raise TypeError('cleanup_scope_not_serializable')
