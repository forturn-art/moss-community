"""Explicit one-use host proofs. No principal grants, JSON credentials or ambient mint."""
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
import hashlib
import inspect
import json
import math
import threading
import time

from .host import Principal, require_principal
from .governance_usage import active_plugin, active_call_id, active_attempt, observation

_current_invocation = ContextVar('host_authorized_invocation', default=None)
_CONSTRUCTION_KEY = object()
_control_invocation = ContextVar('host_control_invocation', default=None)


class _Opaque:
    __slots__ = ()

    def __reduce__(self):
        raise TypeError('host_authorization_not_serializable')

    def __deepcopy__(self, memo):
        raise TypeError('host_authorization_not_serializable')


class _Grant(_Opaque):
    __slots__ = ()


def _identity(principal):
    if not isinstance(principal, Principal):
        raise PermissionError('trusted_principal_required')
    require_principal(principal)
    return principal.tenant_id, principal.account_id, principal.permissions


def _request_digest(operation, payload, config):
    if (operation not in {'query', 'invoke'} or not isinstance(payload, dict)
            or not isinstance(payload.get('operation'), str) or not payload['operation']
            or not isinstance(payload.get('action'), str) or not payload['action']):
        raise ValueError('host_action_request_required')
    raw = json.dumps([operation, payload, config], sort_keys=True, separators=(',', ':'), allow_nan=False)
    return hashlib.sha256(raw.encode()).hexdigest()


@dataclass(frozen=True)
class _Binding:
    registration_id: str
    instance_id: str
    principal: Principal
    operation: str
    payload: dict
    config: dict | None
    digest: str
    call_id: str
    attempt: int
    deadline: float
    cancel_event: object
    authorize_action: object
    clock: object
    generation: object
    generation_current: object

    def check(self, registration_id, instance_id, operation, payload, principal, config,
              call_id, attempt, cancel_event, *, cancellation_terminal=False):
        if (registration_id != self.registration_id or instance_id != self.instance_id
                or _identity(principal) != _identity(self.principal)
                or call_id != self.call_id or attempt != self.attempt
                or cancel_event is not self.cancel_event
                or _request_digest(operation, payload, config) != self.digest):
            raise PermissionError('host_authorization_request_mismatch')
        if not self.generation_current(self.registration_id, self.instance_id, self.generation):
            raise PermissionError('host_authorization_instance_unavailable')
        if (not cancellation_terminal and self.cancel_event.is_set()) or self.clock() >= self.deadline:
            raise PermissionError('host_authorization_expired_or_cancelled')
        # This callback must resolve current trusted account/business state every time.
        result = self.authorize_action(self.principal, self.registration_id,
                                       self.operation, json.loads(json.dumps(self.payload)))
        if result is not True:
            raise PermissionError('host_action_not_allowed')
        if not self.generation_current(self.registration_id, self.instance_id, self.generation):
            raise PermissionError('host_authorization_instance_unavailable')
        if (not cancellation_terminal and self.cancel_event.is_set()) or self.clock() >= self.deadline:
            raise PermissionError('host_authorization_expired_or_cancelled')


class HostGrantVerifier(_Opaque):
    """Executor-only consumption end; no signing/issuing operation."""
    def __init__(self, pending, lock, *, _key=None):
        if _key is not _CONSTRUCTION_KEY:
            raise TypeError('trusted_host_authority_required')
        self._pending, self._lock = pending, lock
        self._generations = {}

    def _activate(self, registration_id, instance_id, generation):
        # Observes the existing executor lifecycle; never starts/stops a plugin.
        with self._lock:
            if registration_id in self._generations:
                raise RuntimeError('host_authorization_instance_busy')
            self._generations[registration_id] = (instance_id, generation)

    def _deactivate(self, registration_id, generation):
        with self._lock:
            current = self._generations.get(registration_id)
            if current is not None and current[1] is generation:
                del self._generations[registration_id]

    def _generation(self, registration_id, instance_id):
        with self._lock:
            current = self._generations.get(registration_id)
            if current is None or current[0] != instance_id:
                raise PermissionError('host_authorization_instance_unavailable')
            return current[1]

    def _current(self, registration_id, instance_id, generation):
        with self._lock:
            current = self._generations.get(registration_id)
            return current is not None and current[0] == instance_id and current[1] is generation

    def consume(self, grant, **request):
        if type(grant) is not _Grant:
            raise PermissionError('host_authorization_required')
        with self._lock:
            binding = self._pending.pop(grant, None)
        if binding is None:
            raise PermissionError('host_authorization_used_or_unknown')
        binding.check(**request)
        return binding


    def consume_control(self, grant, **request):
        if type(grant) is not _ControlGrant:
            raise PermissionError('host_control_required')
        with self._lock:
            binding=self._pending.pop(grant,None)
        if binding is None:raise PermissionError('host_control_used_or_unknown')
        binding.check(**request)
        return binding


class HostGrantVerifierRouter(HostGrantVerifier):
    """Composition-root routing to one verifier per exact registration.

    Never probes alternate issuers. Unknown registrations and duplicate entries
    fail closed; each issuer still owns all generation and one-use checks.
    """
    def __init__(self, bindings):
        from types import MappingProxyType
        pairs = list(bindings.items()) if isinstance(bindings, dict) else list(bindings)
        routes = {}
        for registration, verifier in pairs:
            if (not isinstance(registration, str) or not registration
                    or registration in routes or type(verifier) is not HostGrantVerifier):
                raise ValueError('invalid_host_authorization_routes')
            routes[registration] = verifier
        self._routes = MappingProxyType(routes)

    def _route(self, registration):
        try:
            return self._routes[registration]
        except KeyError:
            raise PermissionError('host_authorization_registration_unknown') from None

    def _activate(self, registration_id, instance_id, generation):
        self._route(registration_id)._activate(registration_id, instance_id, generation)

    def _deactivate(self, registration_id, generation):
        verifier = self._routes.get(registration_id)
        if verifier is not None:
            verifier._deactivate(registration_id, generation)

    def consume(self, grant, **request):
        return self._route(request['registration_id']).consume(grant, **request)

    def consume_control(self, grant, **request):
        return self._route(request['registration_id']).consume_control(grant, **request)


class HostActionAuthority(_Opaque):
    """Keep at the trusted composition root; pass only verifier to the executor.

    authorize_action(principal, registration_id, operation, frozen_payload) must
    re-read current authorization and return exactly True to allow, not cache a prior grant.
    """
    def __init__(self, *, authorize_action, authorize_control=None, max_grants=128, clock=time.monotonic):
        if not callable(authorize_action) or type(max_grants) is not int or max_grants < 1 or not callable(clock):
            raise ValueError('trusted_host_action_authorizer_required')
        if authorize_control is not None and not callable(authorize_control):
            raise ValueError('trusted_control_authorizer_required')
        self._authorize_control = authorize_control
        self._authorize_action, self._maximum, self._clock = authorize_action, max_grants, clock
        self._pending, self._lock = {}, threading.RLock()
        self.verifier = HostGrantVerifier(self._pending, self._lock, _key=_CONSTRUCTION_KEY)

    def bind_service_issuer(self,registration_id,authorize_request):
        """Root-only opaque delegation for an existing narrow public service.

        The root retains this capability inside its service implementation. It
        fixes a single registration and permits invoke/config-free requests only.
        authorize_request checks the service's original caller/action contract;
        the ordinary current identity/action verifier still applies throughout.
        """
        require_non_control_context()
        if active_plugin.get() is not None:raise PermissionError('host_authorization_root_only')
        if not isinstance(registration_id,str) or not registration_id or not callable(authorize_request):
            raise ValueError('trusted_service_binding_required')
        authority=self
        class ServiceIssuer(_Opaque):
            __slots__=()
            def issue(self,*,registration_id,instance_id,operation,payload,principal,
                      call_id,attempt=1,deadline,cancel_event,config=None):
                require_non_control_context();_identity(principal)
                if registration_id!=fixed or operation!='invoke' or config is not None:
                    raise PermissionError('host_service_request_rejected')
                frozen=json.loads(json.dumps(payload,allow_nan=False))
                if authorize_request(principal,operation,frozen) is not True:
                    raise PermissionError('host_service_request_rejected')
                return authority._issue(registration_id=registration_id,instance_id=instance_id,
                    operation=operation,payload=payload,principal=principal,call_id=call_id,
                    attempt=attempt,deadline=deadline,cancel_event=cancel_event)
        fixed=registration_id
        return ServiceIssuer()

    def issue(self, *, registration_id, instance_id, operation, payload, principal,
              call_id, attempt=1, deadline, cancel_event, config=None):
        require_non_control_context()
        if active_plugin.get() is not None:
            raise PermissionError('host_authorization_root_only')
        return self._issue(registration_id=registration_id,instance_id=instance_id,operation=operation,
            payload=payload,principal=principal,call_id=call_id,attempt=attempt,
            deadline=deadline,cancel_event=cancel_event,config=config)

    def _issue(self, *, registration_id, instance_id, operation, payload, principal,
               call_id, attempt, deadline, cancel_event, config=None):
        _identity(principal)
        if (any(not isinstance(value, str) or not value for value in (registration_id, instance_id))
                or isinstance(deadline, bool) or not isinstance(deadline, (int, float))
                or not math.isfinite(deadline) or not 0 < deadline-self._clock() <= 300
                or not callable(getattr(cancel_event, 'is_set', None))):
            raise ValueError('invalid_host_authorization_request')
        _, logical_id, attempt = observation(call_id=call_id, attempt=attempt)
        if call_id is None:
            raise ValueError('host_authorization_call_id_required')
        digest = _request_digest(operation, payload, config)
        frozen_payload = json.loads(json.dumps(payload, allow_nan=False))
        frozen_config = json.loads(json.dumps(config, allow_nan=False)) if config is not None else None
        binding = _Binding(registration_id, instance_id, principal, operation, frozen_payload,
            frozen_config, digest, logical_id, attempt, deadline, cancel_event, self._authorize_action, self._clock,
            self.verifier._generation(registration_id, instance_id), self.verifier._current)
        binding.check(registration_id, instance_id, operation, frozen_payload, principal, frozen_config,
                      logical_id, attempt, cancel_event)
        with self._lock:
            for grant, old in list(self._pending.items()):
                if old.deadline <= self._clock() or old.cancel_event.is_set():
                    del self._pending[grant]
            if len(self._pending) >= self._maximum:
                raise RuntimeError('host_authorization_capacity')
            grant = _Grant()
            self._pending[grant] = binding
        return grant


    def issue_control(self, *, registration_id, instance_id, action, request,
                      call_id, attempt=1, deadline, cancel_event):
        require_non_control_context()
        if active_plugin.get() is not None:
            raise PermissionError('host_control_root_only')
        if self._authorize_control is None:
            raise PermissionError('host_control_not_configured')
        _require_page_request(request)
        if (any(not isinstance(value,str) or not value for value in (registration_id,instance_id,action))
                or isinstance(deadline,bool) or not isinstance(deadline,(int,float))
                or not math.isfinite(deadline) or not 0 < deadline-self._clock() <= 300
                or not callable(getattr(cancel_event,'is_set',None)) or call_id is None):
            raise ValueError('invalid_host_control_request')
        _,logical_id,attempt=observation(call_id=call_id,attempt=attempt)
        binding=_ControlBinding(registration_id,instance_id,action,request,logical_id,attempt,
            deadline,cancel_event,self._authorize_control,self._clock,
            self.verifier._generation(registration_id,instance_id),self.verifier._current)
        binding.check(registration_id,instance_id,action,request,logical_id,attempt,cancel_event)
        with self._lock:
            for old_grant,old in list(self._pending.items()):
                if old.deadline <= self._clock() or old.cancel_event.is_set():del self._pending[old_grant]
            if len(self._pending) >= self._maximum:raise RuntimeError('host_authorization_capacity')
            grant=_ControlGrant();self._pending[grant]=binding
        return grant


def supports_host_authorization(metadata):
    hosting = metadata.get('hosting', {})
    if 'host_authorization' not in hosting:
        return False
    declaration = hosting['host_authorization']
    if (not isinstance(declaration, dict) or set(declaration) != {'schema_version'}
            or type(declaration['schema_version']) is not int or declaration['schema_version'] != 1):
        raise ValueError('invalid_host_authorization_declaration')
    if hosting.get('execution', {}).get('mode', 'in_process') not in ('in_process','process'):
        raise ValueError('host_authorization_transport_unsupported')
    return True


def check_host_authorization_signature(service):
    try:
        parameter = inspect.signature(service.call).parameters['host_authorization']
    except (AttributeError, KeyError, ValueError, TypeError):
        raise ValueError('host_authorization_signature_required') from None
    if (parameter.kind not in (inspect.Parameter.KEYWORD_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD)
            or parameter.default is not None):
        raise ValueError('host_authorization_signature_required')


class HostCallAuthorization(_Opaque):
    """Only the current business call receives this repeated commit-time verifier."""
    def __init__(self, binding, revalidate, request, *, _key=None):
        if _key is not _CONSTRUCTION_KEY:
            raise TypeError('trusted_host_authorization_required')
        self._binding, self._revalidate, self._request = binding, revalidate, request
        self._thread, self._active = threading.get_ident(), True

    def require(self, operation, payload, principal, config=None):
        binding = self._binding
        if (not self._active or threading.get_ident() != self._thread
                or _current_invocation.get() is not self._request
                or active_plugin.get() != binding.registration_id
                or active_call_id.get() != binding.call_id or active_attempt.get() != binding.attempt):
            raise PermissionError('host_authorization_outside_invocation')
        self._revalidate()
        binding.check(binding.registration_id, binding.instance_id, operation, payload, principal, config,
                      binding.call_id, binding.attempt, binding.cancel_event)


@contextmanager
def invocation_authorization(binding, revalidate, request):
    # Every invocation, including ordinary/peer calls, replaces the marker.
    token = _current_invocation.set(request)
    scoped=hasattr(request,'__dict__')
    if scoped:request._local_services_active=True
    authorization = (HostCallAuthorization(binding, revalidate, request, _key=_CONSTRUCTION_KEY)
                     if binding is not None else None)
    try:
        yield authorization
    finally:
        if scoped:
            request._local_services_active=False
            state=vars(request).pop('_local_config_supply_state',None)
            if type(state) is dict:
                secrets=state.pop('_config_secret_refs',None)
                if type(secrets) is dict:
                    refs=secrets.get('refs')
                    if type(refs) is dict:refs.clear()
                    secrets.clear()
                state.clear()
        if authorization is not None:
            authorization._active = False
        _current_invocation.reset(token)


@dataclass(frozen=True)
class AccountIdentityPageRequest:
    limit: int = 32
    after: tuple[str,str] | None = None

    def __post_init__(self):
        if type(self.limit) is not int or not 1 <= self.limit <= 100:
            raise ValueError('invalid_identity_page_limit')
        if self.after is not None:
            if (type(self.after) not in (list,tuple) or len(self.after)!=2
                    or any(type(value) is not str or len(value)>200 for value in self.after)):
                raise ValueError('invalid_identity_page_cursor')
            object.__setattr__(self,'after',tuple(self.after))


def _require_page_request(request):
    if type(request) is not AccountIdentityPageRequest:
        raise ValueError('typed_identity_page_required')


def validate_identity_page(result, request):
    _require_page_request(request)
    if type(result) is not list or len(result)>request.limit:
        raise ValueError('invalid_identity_page_result')
    previous=request.after
    rows=[]
    for row in result:
        if (type(row) is not dict or set(row)!={'account','tenant'}
                or any(type(row[key]) is not str or not row[key] or len(row[key])>200
                       for key in ('account','tenant'))):
            raise ValueError('invalid_identity_page_result')
        current=(row['tenant'],row['account'])
        if previous is not None and current<=previous:
            raise ValueError('invalid_identity_page_order')
        rows.append({'account':row['account'],'tenant':row['tenant']});previous=current
    return rows


def require_non_control_context():
    if _control_invocation.get() is not None:
        raise PermissionError('host_control_business_call_forbidden')


class _ControlGrant(_Opaque):
    __slots__=()


@dataclass(frozen=True)
class _ControlBinding:
    registration_id: str
    instance_id: str
    action: str
    request: AccountIdentityPageRequest
    call_id: str
    attempt: int
    deadline: float
    cancel_event: object
    authorize_control: object
    clock: object
    generation: object
    generation_current: object

    def check(self, registration_id, instance_id, action, request, call_id, attempt, cancel_event, *, cancellation_terminal=False):
        _require_page_request(request)
        if (registration_id!=self.registration_id or instance_id!=self.instance_id
                or action!=self.action or request!=self.request or call_id!=self.call_id
                or attempt!=self.attempt or cancel_event is not self.cancel_event):
            raise PermissionError('host_control_request_mismatch')
        self._live(cancellation_terminal=cancellation_terminal)
        if self.authorize_control(registration_id,action,request) is not True:
            raise PermissionError('host_control_not_allowed')
        self._live(cancellation_terminal=cancellation_terminal)

    def _live(self, *, cancellation_terminal=False):
        if (not self.generation_current(self.registration_id,self.instance_id,self.generation)
                or (not cancellation_terminal and self.cancel_event.is_set()) or self.clock()>=self.deadline):
            raise PermissionError('host_control_unavailable')


class HostControlAuthorization(_Opaque):
    def __init__(self,binding,revalidate,request,*,_key=None):
        if _key is not _CONSTRUCTION_KEY:raise TypeError('trusted_host_control_required')
        self._binding,self._revalidate,self._request=binding,revalidate,request
        self._thread,self._active=threading.get_ident(),True

    def require(self,action,request):
        binding=self._binding
        if (not self._active or self._thread!=threading.get_ident()
                or _control_invocation.get() is not self._request
                or _current_invocation.get() is not self._request
                or active_plugin.get()!=binding.registration_id
                or active_call_id.get()!=binding.call_id or active_attempt.get()!=binding.attempt):
            raise PermissionError('host_control_outside_invocation')
        self._revalidate()
        binding.check(binding.registration_id,binding.instance_id,action,request,
                      binding.call_id,binding.attempt,binding.cancel_event)


@contextmanager
def control_authorization(binding,revalidate,request):
    control_token=_control_invocation.set(request)
    invocation_token=_current_invocation.set(request)
    authorization=HostControlAuthorization(binding,revalidate,request,_key=_CONSTRUCTION_KEY)
    try:yield authorization
    finally:
        authorization._active=False
        _current_invocation.reset(invocation_token)
        _control_invocation.reset(control_token)


def parse_host_controls(metadata):
    hosting=metadata.get('hosting',{})
    if 'host_control' not in hosting:return ()
    raw=hosting['host_control']
    if (type(raw) is not dict or set(raw)!={'schema_version','actions'}
            or type(raw['schema_version']) is not int or raw['schema_version']!=1
            or type(raw['actions']) is not dict or not raw['actions']
            or len(raw['actions'])>16 or any(type(key) is not str or not key or len(key)>100
                or value!='account_identity_page.v1' for key,value in raw['actions'].items())):
        raise ValueError('invalid_host_control_declaration')
    if hosting.get('execution',{}).get('mode','in_process') not in ('in_process','process'):
        raise ValueError('host_control_transport_unsupported')
    return tuple(sorted(raw['actions'].items()))


def check_host_control_signature(service):
    try:
        signature=inspect.signature(service.control)
        parameter=signature.parameters['control_authorization']
        signature.bind('action',AccountIdentityPageRequest(),cancel_event=None,control_authorization=None)
    except (AttributeError,KeyError,ValueError,TypeError):
        raise ValueError('host_control_signature_required') from None
    if (parameter.kind not in (inspect.Parameter.KEYWORD_ONLY,inspect.Parameter.POSITIONAL_OR_KEYWORD)
            or parameter.default is not None):raise ValueError('host_control_signature_required')
