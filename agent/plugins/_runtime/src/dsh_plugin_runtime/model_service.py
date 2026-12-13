"""Opaque public model facade for trusted in-process plugins; not a Python sandbox."""
from contextlib import contextmanager
from contextvars import ContextVar
import threading
_scope=ContextVar('host_model_scope_id',default=None)
_dispatcher=None
_REQUEST_DEADLINE=object()

def install_model_dispatcher(dispatcher):
    global _dispatcher
    if not callable(dispatcher) or getattr(dispatcher,'__self__',None) is not None or getattr(dispatcher,'__closure__',None):raise ValueError('invalid_model_dispatcher')
    _dispatcher=dispatcher

def _dispatch(command,**kwargs):
    from .host_authorization import require_non_control_context
    require_non_control_context()
    if _dispatcher is None:raise ValueError('model_host_unavailable')
    return _dispatcher(command,**kwargs)

class HostModelFacade:
    __slots__=('binding_id',)
    base_url='host://authenticated-model'
    host_model_facade=True
    def __init__(self,binding_id):
        if not isinstance(binding_id,str) or not binding_id:raise ValueError('model_host_unavailable')
        self.binding_id=binding_id
    @property
    def bound(self):
        return bool(_dispatcher and _dispatch('available',binding_id=self.binding_id))
    def complete(self,body,*,requested_model=None,purpose=None,timeout_s=None,cancel_event=None):
        return _dispatch('complete',binding_id=self.binding_id,scope_id=_scope.get(),body=body,requested_model=requested_model,purpose=purpose,timeout_s=timeout_s,cancel_event=cancel_event)
    def stream(self,body,*,requested_model=None,purpose=None,timeout_s=None,cancel_event=None,on_chunk):
        """Trusted synchronous native chunks and final envelope; scope policy matches complete."""
        return _dispatch('stream',binding_id=self.binding_id,scope_id=_scope.get(),body=body,requested_model=requested_model,purpose=purpose,timeout_s=timeout_s,cancel_event=cancel_event,on_chunk=on_chunk)
    def execution_budget(self):
        """Applied time limits only; inherited scope deadlines still take priority."""
        return _dispatch('execution_budget',binding_id=self.binding_id,scope_id=_scope.get())
    def selection(self,*,requested_model=None,purpose=None,timeout_s=None,cancel_event=None,freeze=False,
                  routing_intent=None,requires_images=False):
        """Safe facts; optionally freeze this turn, never make a supplier request."""
        return _dispatch('selection',binding_id=self.binding_id,scope_id=_scope.get(),requested_model=requested_model,purpose=purpose,timeout_s=timeout_s,cancel_event=cancel_event,freeze=freeze,
                         **_routing_kwargs(routing_intent,requires_images))

def _routing_kwargs(intent, requires_images):
    if intent is None and requires_images is False:
        return {}
    return {'routing_intent':intent,'requires_images':requires_images}


class ProcessModelFacade:
    """Public process proxy; transport owns trusted identity and parent budgets."""
    __slots__=('_transport',)
    host_model_facade=True
    base_url='host://authenticated-model'
    def __init__(self,transport):self._transport=transport
    def execution_budget(self):
        return self._transport('execution_budget',{},None,None,None)
    def complete(self,body,*,requested_model=None,purpose=None,timeout_s=None,cancel_event=None):
        return self._transport('complete',body,requested_model,purpose,timeout_s,**({'cancel_event':cancel_event} if cancel_event is not None else {}))
    def selection(self,*,requested_model=None,purpose=None,timeout_s=None,cancel_event=None,freeze=False,
                  routing_intent=None,requires_images=False):
        return self._transport('selection',{},requested_model,purpose,timeout_s,freeze=freeze,**({'cancel_event':cancel_event} if cancel_event is not None else {}),
                               **_routing_kwargs(routing_intent,requires_images))
    def complete_internal(self,body,*,method_id,requested_model=None,timeout_s=None):
        return self._transport('complete_internal',body,requested_model,None,timeout_s,method_id)


@contextmanager
def _model_scope(facade,tenant_id,account_id,*,deadline=None,cancel_event=None,_request_state=None,consumer=None,isolate_selection=False,execution_budget=None,_request_deadline=_REQUEST_DEADLINE,principal=None,_isolated_request=False):
    """Optional plugin-use model freeze; identity, cancellation and deadline inherit."""
    if type(isolate_selection) is not bool or (isolate_selection and (not isinstance(consumer,str) or not consumer.startswith('plugin:') or consumer.count(':')<2)):
        raise ValueError('invalid_model_scope')
    if not isinstance(facade,HostModelFacade):
        yield
        return
    parent=_scope.get()
    if _request_state is not None and (parent is None or _isolated_request):
        retained=_request_state.get('_model_scope_id')
        if retained is None:
            retained=_facade_dispatch(facade,'enter_isolated' if parent is not None else 'enter',
                binding_id=facade.binding_id,parent=parent,tenant_id=tenant_id,account_id=account_id,
                deadline=deadline if _request_deadline is _REQUEST_DEADLINE else _request_deadline,
                cancel_event=cancel_event,consumer=consumer,principal=principal)
            _request_state['_model_scope_id']=retained
        parent=retained
    scope=_facade_dispatch(facade,'enter_isolated' if isolate_selection else 'enter',binding_id=facade.binding_id,parent=parent,tenant_id=tenant_id,account_id=account_id,deadline=deadline,cancel_event=cancel_event,consumer=consumer,isolate_selection=isolate_selection,execution_budget=execution_budget,principal=principal)
    token=_scope.set(scope)
    try:yield
    finally:
        _scope.reset(token)
        _dispatch('exit',scope_id=scope)

def close_model_request_state(state):
    scope=state.pop('_model_scope_id',None)
    if scope is not None:_dispatch('exit',scope_id=scope)

def current_model_receipt():return _dispatch('receipt',scope_id=_scope.get())


def set_model_deadline(deadline):return _dispatch('deadline',scope_id=_scope.get(),deadline=deadline)


@contextmanager
def model_scope(facade,tenant_id,account_id,*,deadline=None,cancel_event=None,_request_state=None,consumer=None,isolate_selection=False,execution_budget=None,_request_deadline=_REQUEST_DEADLINE,principal=None,_isolated_request=False):
    from .execution_scope import execution_scope
    with execution_scope(deadline=deadline,cancel_event=cancel_event,execution_budget=execution_budget):
        with _model_scope(facade,tenant_id,account_id,deadline=deadline,cancel_event=cancel_event,
                          _request_state=_request_state,consumer=consumer,isolate_selection=isolate_selection,
                          execution_budget=execution_budget,_request_deadline=_request_deadline,principal=principal,_isolated_request=_isolated_request):yield


class ManagedModelSupply:
    """Explicit trusted new-composition result; never inferred from a missing owner."""
    __slots__=('provider','dispatcher','gateway','bridge')
    def __init__(self,provider,dispatcher,gateway,bridge):
        from .public_services import ServiceProvider
        if (type(provider) is not ServiceProvider or provider.registration_id!='platform-model-runtime'
                or len(provider.descriptors)!=1 or provider.descriptors[0].key!='models'
                or provider.descriptors[0].interface!='platform.models.complete.v1'
                or not callable(dispatcher) or not callable(getattr(gateway,'attach',None))
                or not callable(getattr(gateway,'close_host',None))):
            raise ValueError('invalid_managed_model_supply')
        self.provider,self.dispatcher,self.gateway,self.bridge=provider,dispatcher,gateway,bridge

class _ManagedModelFacade(HostModelFacade):
    __slots__=('_executor','_consumer','_reference','_capture_lock')
    def __init__(self,executor,consumer):
        super().__init__('managed-model-not-yet-bound')
        self._executor,self._consumer,self._reference=executor,consumer,None
        self._capture_lock=threading.Lock()
    def _capture(self):
        with self._capture_lock:
            reference=self._reference
            if reference is None:
                reference=self._executor.service_reference('models',self._consumer)
                key,(owner_id,owner,generation),consumer=reference._binding
                if key!='models' or owner_id!='platform-model-runtime' or reference._path:
                    raise ValueError('model_host_unavailable')
                with self._executor._service_lease(reference._binding):
                    target=self._executor._service_target(reference._binding,())
                    if not isinstance(target,HostModelFacade) or isinstance(target,_ManagedModelFacade):
                        raise ValueError('model_host_unavailable')
                    self.binding_id=target.binding_id
                self._reference=reference
            return reference
    def _root_dispatch(self,command,**kwargs):
        reference=self._capture()
        with self._executor._service_lease(reference._binding):
            target=self._executor._service_target(reference._binding,())
            if not isinstance(target,HostModelFacade) or target.binding_id!=self.binding_id:
                raise ValueError('model_host_unavailable')
            return _dispatch(command,binding_id=self.binding_id,**{k:v for k,v in kwargs.items() if k!='binding_id'})
    @property
    def bound(self):
        try:return bool(self._root_dispatch('available'))
        except (KeyError,RuntimeError,ValueError):return False
    def complete(self,body,*,requested_model=None,purpose=None,timeout_s=None,cancel_event=None):
        return self._root_dispatch('complete',scope_id=_scope.get(),body=body,requested_model=requested_model,purpose=purpose,timeout_s=timeout_s,cancel_event=cancel_event)
    def stream(self,body,*,requested_model=None,purpose=None,timeout_s=None,cancel_event=None,on_chunk):
        return self._root_dispatch('stream',scope_id=_scope.get(),body=body,requested_model=requested_model,purpose=purpose,timeout_s=timeout_s,cancel_event=cancel_event,on_chunk=on_chunk)
    def execution_budget(self):return self._root_dispatch('execution_budget',scope_id=_scope.get())
    def selection(self,*,requested_model=None,purpose=None,timeout_s=None,cancel_event=None,freeze=False,
                  routing_intent=None,requires_images=False):
        return self._root_dispatch('selection',scope_id=_scope.get(),requested_model=requested_model,purpose=purpose,timeout_s=timeout_s,cancel_event=cancel_event,freeze=freeze,
                         **_routing_kwargs(routing_intent,requires_images))

def managed_model_facade(executor,consumer=None):
    """The only model-key adaptation; ordinary service objects are never unwrapped."""
    return _ManagedModelFacade(executor,consumer)

def _facade_dispatch(facade,command,**kwargs):
    if isinstance(facade,_ManagedModelFacade):return facade._root_dispatch(command,**kwargs)
    return _dispatch(command,**kwargs)
