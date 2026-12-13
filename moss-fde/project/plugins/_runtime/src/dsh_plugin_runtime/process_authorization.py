"""Request-local verification proxies; the opaque authority stays in the parent.

This is a transport for an already-authorized invocation, never a grant issuer.
"""
from contextlib import contextmanager
from contextvars import ContextVar
import hashlib
import json
import threading

from .host import Principal, require_principal
from .host_authorization import AccountIdentityPageRequest

_KEY=object()
_current=ContextVar('worker_host_authorization',default=None)


def authorization_digest(operation,payload,principal,config=None):
    if type(payload) is not dict or operation not in ('query','invoke','control'):
        raise ValueError('host_authorization_request_mismatch')
    if operation=='control':
        if principal is not None:raise PermissionError('host_control_request_mismatch')
        identity=None
    else:
        if not isinstance(principal,Principal):raise PermissionError('trusted_principal_required')
        require_principal(principal)
        from .client_context import get_client_context
        client=get_client_context(principal)
        if principal.client_context is not None and client is None:raise PermissionError('trusted_client_context_invalid')
        projection=None if client is None else {key:getattr(client,key) for key in ('tenant_id','account_id','conversation','grant_id','client_id','source_plugin')}
        identity=[principal.tenant_id,principal.account_id,sorted(principal.permissions),projection]
    raw=json.dumps([operation,payload,identity,config],sort_keys=True,separators=(',',':'),allow_nan=False)
    return hashlib.sha256(raw.encode()).hexdigest()


class _RemoteProof:
    def __init__(self,frame,request,principal,*,_key=None):
        if _key is not _KEY:raise TypeError('trusted_host_authorization_required')
        self._operation=frame['operation']
        self._digest=authorization_digest(self._operation,frame['payload'],principal,frame.get('config'))
        self._request=request
        self._thread=threading.get_ident()
        self._active=True

    def _require(self,digest):
        if not self._active or _current.get() is not self or threading.get_ident()!=self._thread:
            raise PermissionError('host_authorization_outside_invocation')
        if digest!=self._digest:raise PermissionError('host_authorization_request_mismatch')
        result=self._request('host_authorization',{'action':'require','request_digest':digest})
        if result!={'authorized':True}:raise PermissionError('host_authorization_required')

    def __reduce__(self):raise TypeError('host_authorization_not_serializable')
    def __deepcopy__(self,memo):raise TypeError('host_authorization_not_serializable')


class RemoteHostCallAuthorization(_RemoteProof):
    def require(self,operation,payload,principal,config=None):
        if operation not in ('query','invoke'):raise PermissionError('host_authorization_request_mismatch')
        self._require(authorization_digest(operation,payload,principal,config))


class RemoteHostControlAuthorization(_RemoteProof):
    def require(self,action,request):
        if type(request) is not AccountIdentityPageRequest:raise ValueError('typed_identity_page_required')
        self._require(authorization_digest('control',{'action':action,'request':{'limit':request.limit,
            'after':list(request.after) if request.after is not None else None}},None,{}))


@contextmanager
def worker_authorization(frame,request,principal):
    kind=frame.get('authority_kind')
    proof=None
    if kind is not None:
        if kind=='call' and frame.get('operation') in ('query','invoke'):
            proof=RemoteHostCallAuthorization(frame,request,principal,_key=_KEY)
        elif kind=='control' and frame.get('operation')=='control' and principal is None:
            proof=RemoteHostControlAuthorization(frame,request,None,_key=_KEY)
        else:raise PermissionError('host_authorization_request_mismatch')
    token=_current.set(proof)
    try:yield proof
    finally:
        if proof is not None:proof._active=False
        _current.reset(token)
