"""Fresh business authorization and formal configuration for owned resources."""
from datetime import date
from copy import deepcopy
import threading
from dsh_plugin_runtime.host import HostError, require_principal
from dsh_plugin_runtime.public_services import ServiceDescriptor, validate_rule_dto
from dsh_plugin_runtime.execution_scope import require_execution_active, current_execution_cancel
from ..resource_binding import BINDING_KEY, validate_binding
from ..store import ResourceStore, TenantStore


class ResourceContext:
    def __init__(self, resources, tenants, current_account, plugin_enabled, *, rules=None, own_resources=False, own_tenants=False):
        self.resources,self.tenants=resources,tenants
        self.current_account,self.plugin_enabled=current_account,plugin_enabled
        self._rules=rules;self._owns=(own_resources,own_tenants)
        self._lock=threading.RLock();self._closed=False

    def close(self):
        with self._lock:
            if self._closed:return
            self._closed=True
            errors=[]
            for owned,store in zip(self._owns,(self.resources,self.tenants)):
                if owned:
                    try:store._conn.close()
                    except BaseException as error:errors.append(error)
            if errors:raise errors[0]

    def _actor(self,plugin_id,principal):
        account=self.current_account(principal.account_id)
        if not account or account.get('tenant_id')!=principal.tenant_id:raise HostError('not_found')
        if not callable(self.plugin_enabled) or not self.plugin_enabled(plugin_id):raise HostError('resource_unavailable')
        return account

    def resolve(self, plugin_id, principal, *, resource_id=None, operation='query'):
        principal=require_principal(principal)
        with self._lock:
            if self._closed or self._rules is None:raise HostError('resource_context_rules_unavailable')
            require_execution_active();account=self._actor(plugin_id,principal)
            candidates=[]
            for resource in self.resources.list_all():
                if resource.plugin==plugin_id and not resource.archived and resource.active_version_no>0 and (resource_id is None or resource.id==resource_id):
                    candidates.append(resource.id)
                    if len(candidates)==2:break
            selected=None
            if len(candidates)==1:selected=self._snapshot(self.resources.get(candidates[0]),plugin_id,principal,account)
            facts={'candidate_count':len(candidates),'candidate':None if selected is None else {key:selected[key] for key in ('resource_id','plugin_id','formal_version_no')}}
            payload=validate_rule_dto({'schema_version':1,'action':'resolve','request':{'plugin_id':plugin_id,'resource_id':resource_id,'operation':operation},'facts':facts})
            response=validate_rule_dto(self._rules.decide(payload,principal,cancel_event=current_execution_cancel()),response=True,expected_action='resolve')['result']
            if set(response)=={'error_code'}:
                if response['error_code'] not in {'not_found','resource_instance_required','unsupported_operation'}:raise HostError('resource_context_invalid_plan')
                raise HostError(response['error_code'])
            expected={**(facts['candidate'] or {}),'operation':'query'}
            if response!=expected or selected is None or operation!='query':raise HostError('resource_context_invalid_plan')
            account=self._actor(plugin_id,principal)
            current=self._snapshot(self.resources.get(response['resource_id']),plugin_id,principal,account)
            if current['formal_version_no']!=response['formal_version_no']:raise HostError('resource_changed')
            require_execution_active()
            return current

    def _snapshot(self, resource, plugin_id, principal, account):
        # Candidate selection is only an ID hint. One fresh object supplies status and version.
        if resource is None or resource.archived or resource.plugin != plugin_id:
            raise HostError('not_found')
        formal = next((v for v in resource.versions if v.status == 'formal'
                       and v.version_no == resource.active_version_no), None)
        if formal is None or formal.spec.plugin != plugin_id:
            raise HostError('resource_binding_unavailable')
        version_no, spec = formal.version_no, formal.spec
        try:
            binding = validate_binding(spec.config.get(BINDING_KEY))
        except ValueError:
            raise HostError('resource_binding_unavailable') from None
        owner = self.tenants.get_tenant(binding['owner_tenant_id'])
        management_permissions = {'platform:admin', 'tenant:admin'}
        admin_query_grant = (principal.tenant_id in binding.get('admin_query_tenant_ids', [])
                             and bool(management_permissions.intersection(account.get('permissions') or []))
                             and bool(management_permissions.intersection(principal.permissions)))
        if principal.tenant_id != binding['owner_tenant_id'] and not admin_query_grant:
            raise HostError('not_found')
        if not owner or owner.get('status') != 'active':
            raise HostError('resource_binding_unavailable')
        if (not admin_query_grant and resource.id not in (account.get('org_capabilities') or [])
                or 'resource:query' not in (account.get('permissions') or [])
                or 'resource:query' not in principal.permissions):
            raise PermissionError('resource_business_access_denied')
        today = date.today().isoformat()
        if (resource.status != 'active' or resource.expires_at and resource.expires_at[:10] < today
                or owner.get('expires_at') and owner['expires_at'][:10] < today):
            raise HostError('resource_unavailable')
        config = deepcopy(spec.config)
        config.pop(BINDING_KEY, None)
        config['db_path'] = binding['db_path']
        return {'resource_id': resource.id, 'plugin_id': plugin_id, 'formal_version_no': version_no,
                'owner_tenant_id': owner['id'], 'config': config}


CORDIS_OWNER='platform-resource-context-service'
DEPENDENCIES=('platform.rules.resource-context.v1',)
DESCRIPTORS=(ServiceDescriptor('platform.resources.context.v1','resource_context','platform.resources','request','platform.configuration'),)
RULE_MANIFEST_OWNER='platform-resource-context'
RULE_DESCRIPTORS=(ServiceDescriptor('platform.rules.resource-context.v1','resource_context_rules','platform.rules','request'),)

class _Rules:
    def __init__(self,owner):self._owner=owner
    def decide(self,payload,principal,*,cancel_event=None):
        request=validate_rule_dto(payload)
        value=self._owner.call('query',request,require_principal(principal),cancel_event=cancel_event)
        return validate_rule_dto(value,response=True,expected_action=request['action'])

def bind_rules(owner,host_provider):return {'resource_context_rules':_Rules(owner)}

def create(options):
    def current_account(account_id):
        from ..auth import account_context
        return account_context(account_id)
    resources=options.get('resource_store')
    owned_resources=resources is None
    if owned_resources:resources=ResourceStore(options.get('db_path'))
    tenants=options.get('tenant_store')
    owned_tenants=tenants is None
    try:
        if owned_tenants:tenants=TenantStore(options.get('db_path'))
        services=options.get('services')
        rules=services['resource_context_rules'] if services is not None else options.get('resource_context_rules')
        return {'resource_context':ResourceContext(resources,tenants,current_account,options.get('plugin_enabled'),rules=rules,
            own_resources=owned_resources,own_tenants=owned_tenants)}
    except BaseException:
        if owned_resources:resources._conn.close()
        if owned_tenants and tenants is not None:tenants._conn.close()
        raise
