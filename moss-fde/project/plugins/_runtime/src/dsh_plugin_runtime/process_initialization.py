"""Parent-bound startup pure-plan receiver. No business or cleanup authority."""
from contextlib import contextmanager
from contextvars import ContextVar
import json
import threading
import time

_worker_scope=ContextVar('initialization_worker_request',default=None)
_KEY=object()
class InitializationRequest:
    __slots__=('_encoded',)
    def __init__(self,value,*,_key=None):
        if _key is not _KEY:raise TypeError('typed_initialization_request_required')
        object.__setattr__(self,'_encoded',value)
    def __setattr__(self,name,value):raise TypeError('initialization_request_immutable')
    def to_payload(self):return json.loads(self._encoded)
    @classmethod
    def from_payload(cls,value):
        if type(value) is not dict or set(value)!={'capabilities','rules_snapshot'}:raise ValueError('invalid_initialization_request')
        caps=value['capabilities'];snapshot=value['rules_snapshot']
        if type(caps) is not list or type(snapshot) is not dict or set(snapshot)!={'revision','rows'} or type(snapshot['revision']) is not str or type(snapshot['rows']) is not list:raise ValueError('invalid_initialization_request')
        for cap in caps:
            if type(cap) is not dict or set(cap)!={'name','steps'} or type(cap['name']) is not str:raise ValueError('invalid_initialization_request')
            if cap['steps'] is None:continue
            if type(cap['steps']) is not list:raise ValueError('invalid_initialization_request')
            for step in cap['steps']:
                if type(step) is not dict or set(step)!={'name','rules'} or type(step['name']) is not str or type(step['rules']) is not list or any(type(r) not in (str,int,float,bool,type(None)) for r in step['rules']):raise ValueError('invalid_initialization_request')
        if any(type(row) is not dict for row in snapshot['rows']):raise ValueError('invalid_initialization_request')
        encoded=json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False)
        if len(encoded.encode())>16*1024*1024:raise ValueError('initialization_request_limit')
        return cls(encoded,_key=_KEY)
    def __reduce__(self):raise TypeError('initialization_request_not_serializable')

@contextmanager
def initialization_worker_request(context,request):
    if getattr(context,'initialization_receiver',None) is not True or type(request) is not InitializationRequest:raise PermissionError('initialization_receiver_required')
    token=_worker_scope.set((context,request,threading.get_ident()))
    try:yield
    finally:_worker_scope.reset(token)

def require_initialization_receiver(context,request):
    scope=_worker_scope.get()
    if type(request) is not InitializationRequest or scope is None or scope[0] is not context or scope[1] is not request or scope[2]!=threading.get_ident() or getattr(context,'initialization_receiver',None) is not True:raise PermissionError('initialization_receiver_required')

class InitializationScope:
    """Parent-only, exact receiver/process/loaded-source scope, never a grant."""
    def __init__(self,check,*,seconds=120,cancel_event=None):
        from .governance_usage import active_plugin
        if active_plugin.get() is not None or not callable(check):raise PermissionError('initialization_parent_required')
        if type(seconds) not in (int,float) or not 0<seconds<=120:raise ValueError('invalid_initialization_limit')
        self._check=check;self._deadline=time.monotonic()+seconds
        self._cancel=cancel_event;self._closed=False;self._owner=None;self._binding=None
    @property
    def deadline(self):return self._deadline
    def claim(self,receiver):
        if self._owner is not None:raise PermissionError('initialization_receiver_already_bound')
        self._owner=receiver;self.check(receiver,require_bound=False)
    def bind_running(self,receiver):
        self.check(receiver,require_bound=False)
        if self._binding is not None:raise PermissionError('initialization_receiver_already_bound')
        process=receiver.handle.process
        self._binding=(process,process.pid,dict(receiver._loaded_digests),dict(receiver._loaded_source))
        self.check(receiver)
    def check(self,receiver,*,require_bound=True):
        from .host import HostError
        if self._closed or self._owner is not receiver:raise PermissionError('initialization_scope_closed')
        if self._cancel is not None and self._cancel.is_set():raise HostError('request_cancelled')
        if time.monotonic()>=self._deadline:raise HostError('request_timeout')
        if self._check() is not True:raise PermissionError('initialization_scope_revoked')
        if require_bound:
            if self._binding is None:raise PermissionError('initialization_receiver_unbound')
            process,pid,digests,source=self._binding
            if (receiver.handle is None or receiver.handle.process is not process or process.pid!=pid or process.poll() is not None
                or receiver._loaded_digests!=digests or receiver._loaded_source!=source):
                raise PermissionError('initialization_receiver_changed')
    def close(self):self._closed=True
    def __reduce__(self):raise TypeError('initialization_scope_not_serializable')
