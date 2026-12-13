"""B2 finite rules and the Cordis-owned model resource supply."""
from dsh_plugin_runtime.host import require_principal
from dsh_plugin_runtime.public_services import ServiceDescriptor, validate_rule_dto

RULE_MANIFEST_OWNER = 'platform-model-policy'
RULE_DESCRIPTORS = (ServiceDescriptor('platform.rules.embedding-policy.v1','embedding_policy','platform.models','request'),
                    ServiceDescriptor('platform.rules.model-selection.v1','model_selection_rules','platform.models','request'))

class EmbeddingPolicy:
    def __init__(self, owner): self._owner=owner
    def decide(self, payload, principal, *, cancel_event=None):
        body=validate_rule_dto(payload)
        if body['action']!='embedding_profile': raise ValueError('invalid_model_policy_request')
        response=self._owner.call('query',body,require_principal(principal),cancel_event=cancel_event)
        return validate_rule_dto(response,response=True,expected_action=body['action'])

class ModelSelectionRules:
    def __init__(self,owner):self._owner=owner
    def decide(self,payload,principal,*,cancel_event=None):
        body=validate_rule_dto(payload)
        if body['action'] not in {'select_model','validate_catalog','policy','defaults','model_aliases','model_policies','validate_references'}:raise ValueError('invalid_model_policy_request')
        result=self._owner.call('query',body,require_principal(principal),cancel_event=cancel_event)
        return validate_rule_dto(result,response=True,expected_action=body['action'])

def bind_rules(owner, host_provider):
    return {'embedding_policy':EmbeddingPolicy(owner),'model_selection_rules':ModelSelectionRules(owner)}


from dsh_plugin_runtime.model_service import HostModelFacade, ManagedModelSupply, managed_model_facade
from dsh_plugin_runtime.public_services import ServiceProvider

class _ModelRoot(HostModelFacade):
    def __init__(self,bridge,gateway,store_factory,rules,principal_for,*,owns_bridge,archive=None):
        super().__init__('model-root-not-started')
        self._bridge,self._gateway,self._store_factory,self._rules,self._principal_for=bridge,gateway,store_factory,rules,principal_for
        self._owns_bridge=owns_bridge
        self._archive=archive
        self._service=None;self._closed=False;self._started=False
        gateway._owner=self
    def start(self):
        from ..host_model_service import HostModelService,bind_model_service
        if self._closed:raise ValueError('model_host_unavailable')
        if self._owns_bridge:self._bridge.start()
        if self._bridge.health().get('state')!='ready':raise ValueError('model_bridge_unavailable')
        self._service=HostModelService(self._store_factory,self._bridge.base_url,api_key=self._bridge.api_key,
            control_token=self._bridge._control_token,rules=self._rules,principal_for=self._principal_for,
            **({'archive': self._archive} if self._archive is not None else {}))
        if self._gateway._recorder is not None:self._service.set_receipt_recorder(self._gateway._recorder)
        self.binding_id=bind_model_service(self._service,owner=self);self._started=True
        self._gateway._publish()
    def health(self):
        value=dict(self._bridge.health())
        handle=getattr(self._bridge,'handle',None);process=getattr(handle,'process',None)
        if process is not None and process.poll() is not None:value['state']='failed'
        if not self._started or self._closed:value['state']='unavailable'
        return value
    def close(self):
        from ..host_model_service import unbind_model_service
        if self._closed:return
        if self._started:unbind_model_service(self.binding_id)
        if self._owns_bridge:
            self._bridge.close()
            process=getattr(getattr(self._bridge,'handle',None),'process',None)
            if process is not None and process.poll() is None:raise ValueError('model_cleanup_pending')
        self._closed=True;self._started=False;self._service=None
        self._gateway._publish()

class ModelRootGateway:
    """Finite root metadata API; it never hands out a raw model service/session."""
    def __init__(self,bridge,*,publish=None):
        if publish is not None and not callable(publish):raise ValueError('invalid_model_publisher')
        self._bridge,self._publisher=bridge,publish
        self._executor=None;self._owner=None;self._recorder=None
    def attach(self,executor):
        if self._executor is not None and self._executor is not executor:raise ValueError('model_host_already_attached')
        self._executor=executor
    def _publish(self):
        if self._publisher is not None:
            if self._executor is None:raise ValueError('model_host_unavailable')
            self._publisher(self,managed_model_facade(self._executor))
    def _call(self,name,*args,**kwargs):
        if self._executor is None:raise ValueError('model_host_unavailable')
        reference=self._executor.service_reference('models')
        with self._executor._service_lease(reference._binding):
            key,(owner_id,owner,generation),consumer=reference._binding
            target=self._executor._service_target(reference._binding,())
            if key!='models' or owner_id!='platform-model-runtime' or type(target) is not _ModelRoot or target._service is None:
                raise ValueError('model_host_unavailable')
            return getattr(target._service,name)(*args,**kwargs)
    def set_receipt_recorder(self,recorder):
        if recorder is not None and not callable(recorder):raise ValueError('model_recorder_invalid')
        self._recorder=recorder
        # Trusted root configuration, including before the Cordis owner starts.
        # No model operation or raw service is returned by this setter.
        owner=self._owner
        if owner is not None and owner._service is not None and not owner._closed:owner._service.set_receipt_recorder(recorder)
    def native_sources(self,*args,**kwargs):return self._call('native_sources',*args,**kwargs)
    def native_source_for(self,*args,**kwargs):return self._call('native_source_for',*args,**kwargs)
    def resolve_capabilities(self,*args,**kwargs):return self._call('resolve_capabilities',*args,**kwargs)
    def inspect_selection(self,*args,**kwargs):return self._call('inspect_selection',*args,**kwargs)
    def health(self):
        if self._executor is None:return {'state':'unavailable'}
        try:
            reference=self._executor.service_reference('models')
            with self._executor._service_lease(reference._binding):
                target=self._executor._service_target(reference._binding,())
                if type(target) is not _ModelRoot:raise ValueError('model_host_unavailable')
                return target.health()
        except (KeyError,RuntimeError,ValueError):return {'state':'unavailable','bridge':self._bridge.health()}
    def close_host(self):
        # The real owner alone controls start/stop. A pending physical owner is
        # retained; host shutdown cannot call an alternate eager cleanup path.
        if self._owner is not None and not self._owner._closed:raise ValueError('model_cleanup_pending')

def managed_model_supply(bridge,store_factory,*,principal_for,publish=None,owns_bridge=True,archive=None):
    from ..host_model_service import model_dispatch
    if not callable(store_factory) or not callable(principal_for) or type(owns_bridge) is not bool:raise ValueError('invalid_model_root_supply')
    gateway=ModelRootGateway(bridge,publish=publish)
    descriptor=ServiceDescriptor('platform.models.complete.v1','models','platform.models','request','platform.models')
    provider=ServiceProvider('platform-model-runtime',(descriptor,),
        lambda services:{'models':_ModelRoot(bridge,gateway,store_factory,services['model_selection_rules'],principal_for,
                                           owns_bridge=owns_bridge,archive=archive)},
        ('platform.rules.model-selection.v1',))
    return ManagedModelSupply(provider,model_dispatch,gateway,bridge)
