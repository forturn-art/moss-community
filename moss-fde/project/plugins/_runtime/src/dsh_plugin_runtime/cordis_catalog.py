"""Pure mapping of approved manifests into one native Loader composition.

Discovery/approval stays in the product registry. This module does not scan,
start a plugin, register a model tool or create another plugin manager.
"""
from copy import deepcopy
from collections.abc import Mapping
from dataclasses import replace
from .development_sources import manifest_source_snapshot
from .cordis_executor import PythonRegistration
from .execution_scope import declared_execution_timeout,declared_action_timeouts
from .host import HostContext, Manifest, load_factory
from .host_authorization import supports_host_authorization, parse_host_controls
from .public_services import parse_interfaces, parse_optional_dependencies


def python_registration(manifest, context, *, factory_loader=load_factory):
    if (not isinstance(manifest, Manifest) or not isinstance(context, HostContext)
            or context.manifest is not manifest or context.plugin_id != manifest.plugin_id
            or context.plugin_dir.resolve() != manifest.plugin_dir.resolve()):
        raise ValueError('trusted_manifest_context_required')
    manifest = replace(manifest, metadata=deepcopy(manifest.metadata),
                       governance=deepcopy(manifest.governance))
    context = replace(context, manifest=manifest)
    host_authorization = supports_host_authorization(manifest.metadata)
    host_controls = parse_host_controls(manifest.metadata)
    source = manifest_source_snapshot(manifest.metadata)
    if source["plugin_id"] != manifest.plugin_id or source["plugin_version"] != manifest.version:
        raise ValueError("manifest_source_identity_mismatch")
    def create():
        # Imports belong to the owner's Cordis activation boundary. A disabled
        # business module must never execute while constructing sibling entries.
        factory = factory_loader(manifest)
        if not callable(factory):
            raise ValueError('approved_python_factory_required')
        bind=getattr(context.services,"bind_current",None)
        effective=replace(context,services=bind()) if callable(bind) else context
        if manifest.metadata.get('hosting',{}).get('execution',{}).get('mode','in_process')!='process':
            local=_LocalDeploymentServices(effective)
            if local._typed:effective=replace(effective,services=local)
        return factory(effective)
    declarations = parse_interfaces(manifest.metadata) or {'provides': (), 'consumes': ()}
    declared_operations = {name.rsplit('.', 2)[-2] for name in declarations['provides']
                           if name.rsplit('.', 2)[-2] in {'query', 'invoke', 'document'}}
    operations = (frozenset() if manifest.interface_mode == 'config_only'
                  else frozenset({manifest.interface_mode, *declared_operations}))
    from .result_transport import declared_result_bytes
    actions,limits,default=declared_action_timeouts(manifest.metadata)
    return PythonRegistration(manifest.plugin_id, create,
                              frozenset(manifest.required_permissions), operations, source_snapshot=source,
                              execution_timeout_s=declared_execution_timeout(manifest.metadata),
                              supports_host_authorization=host_authorization,host_controls=host_controls,
                              max_result_bytes=declared_result_bytes(manifest.metadata),approved_manifest=manifest,
                              execution_actions=actions,action_timeouts=limits,default_action=default,
                              required_services=tuple(name for name in declarations["consumes"]
                                  if name in getattr(context.services,"managed_interfaces",())))


def cordis_entry(manifest, service_module, *, managed_interfaces=()):
    if not isinstance(manifest, Manifest) or not isinstance(service_module, str) or not service_module:
        raise ValueError('trusted_manifest_and_module_required')
    declarations = parse_interfaces(manifest.metadata) or {'provides': (), 'consumes': ()}
    # Python platform adapters stay in the authenticated execution boundary.
    # Real peer dependencies additionally bind through native service injection.
    peers = [name for name in declarations['consumes']
             if name in managed_interfaces or not name.startswith('platform.') and name.split('.')[-2] in {'query', 'invoke'}]
    optional = parse_optional_dependencies(manifest.metadata)
    dependencies = [*(name for name in peers if name not in optional['interfaces']),
                    *('product.python/'+name for name in manifest.dependencies if name not in optional['plugins'])]
    config = {'registration_id': manifest.plugin_id,
              'service_name': 'product.python/'+manifest.plugin_id,
              'provides': list(declarations['provides'])}
    optional_services = [*optional['interfaces'], *('product.python/'+name for name in optional['plugins'])]
    if optional_services:
        config['optional_services'] = list(dict.fromkeys(optional_services))
    return {'id': manifest.plugin_id, 'name': service_module, 'disabled': not manifest.default_enabled,
            'inject': list(dict.fromkeys(['productPythonExecutor', *dependencies])),
            'config': config}


class _LocalDeploymentServices(Mapping):
    """Two existing typed wire facades, bound to the actual parent HostContext.

    Keep staged/current selection and both real generations in the original
    managed references; never place a raw gateway/supply into consumer code.
    """
    def __init__(self,context):
        self._context=context
        self._services=context.services
        self.managed_interfaces=getattr(context.services,'managed_interfaces',())
        declarations=parse_interfaces(context.manifest.metadata) or {'consumes':()}
        self._typed={key for key,interface in (('record','platform.record.v1'),('config_supply','platform.config.supply.v1'))
                     if interface in declarations['consumes'] and interface in self.managed_interfaces}
    def __iter__(self):return iter(self._services)
    def __len__(self):return len(self._services)
    def bind_current(self):return self
    def binding_facts(self,key):return self._services.binding_facts(key)
    def __getitem__(self,key):
        from .process_services import RecordGatewayProxy,ConfigSupplyProxy,record_bootstrap,config_supply_bootstrap
        if key not in self._typed:return self._services[key]
        if key=='record':return {scope:RecordGatewayProxy(self._request,scope) for scope in record_bootstrap(self._context)}
        return {config_id:ConfigSupplyProxy(self._request,config_id) for config_id in config_supply_bootstrap(self._context)}
    def _request(self,name,payload):
        from .host_authorization import _current_invocation
        from .host import HostError,Principal
        from .execution_scope import current_execution_deadline,require_execution_active
        from .process_services import record_call,config_supply_call,write_call
        request=_current_invocation.get()
        if (request is None or getattr(request,'_local_services_active',False) is not True
                or request.registration_id!=self._context.plugin_id
                or not isinstance(request.principal,Principal)):
            raise HostError('trusted_invocation_required')
        executor=self._services._executor()
        with executor._condition:instance=executor._instances.get(request.registration_id)
        if instance is None:raise HostError('trusted_invocation_required')
        def validate():
            if getattr(request,'_local_services_active',False) is not True:
                raise HostError('trusted_invocation_required')
            executor._revalidate_host_call(instance,request)
            require_execution_active()
        validate()
        if name=='record':
            call=lambda budget=None:record_call(self._context,payload,request.principal,budget)
            write=payload.get('action') in ('insert','update','delete')
        elif name=='config_supply':
            state=getattr(request,'_local_config_supply_state',None)
            if state is None:state={};request._local_config_supply_state=state
            call=lambda budget=None:config_supply_call(self._context,payload,request.principal,state,budget)
            write=payload.get('action') in ('replace','commit_replace')
        else:raise HostError('unsupported_service_operation')
        if not write:return call()
        def checked_write(budget=None):
            original=budget.check
            def check(size=0):validate();original(size)
            budget.check=check
            return call(budget)
        return write_call(checked_write,request.cancel_event,current_execution_deadline())
