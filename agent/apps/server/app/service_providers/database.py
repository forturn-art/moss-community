"""Platform owns identity, connection policies, audit, and the sole SQL execution."""
from dsh_plugin_runtime.public_services import ServiceDescriptor
from ..database_services import DatabaseService
from ..store import DbConnectionStore, AuditStore, DB_PATH

DESCRIPTORS = (
    ServiceDescriptor('platform.sql.execute.v1', 'sql_gateway', 'platform.database', 'request', 'database'),
    ServiceDescriptor('platform.database.management.v1', 'database', 'platform.database', 'request', 'database'),
)


def create(options):
    path = options.get('db_path') or DB_PATH
    store=options.get('connection_store')
    owned_store=store is None
    if owned_store:store=DbConnectionStore(path)
    audit=options.get('audit_store')
    owned_audit=audit is None
    try:
        if owned_audit:audit=AuditStore(path)
        service=DatabaseService(store,audit,policy_rules=options.get('services',{}).get('database_policy_rules'),owns_stores=False)
        service._owned_resources=tuple(resource for resource,owned in ((store,owned_store),(audit,owned_audit)) if owned)
        return {'sql_gateway':service.gateway,'database':service}
    except BaseException:
        if owned_audit and audit is not None:audit._conn.close()
        if owned_store:store._conn.close()
        raise

RULE_MANIFEST_OWNER = 'platform-database-policy'
RULE_DESCRIPTORS = (ServiceDescriptor('platform.rules.database-policy.v1', 'database_policy_rules', 'platform.database-policy', 'request'),)


class _Rules:
    def __init__(self, owner):self.owner=owner
    def decide(self, payload, principal, *, cancel_event=None):
        from dsh_plugin_runtime.public_services import validate_rule_dto
        request=validate_rule_dto(payload)
        result=self.owner.call('query',request,principal,cancel_event=cancel_event)
        result=validate_rule_dto(result,response=True,expected_action=request['action'])
        value=result['result']
        if set(value)=={'error_code'}:
            if value['error_code'] not in ['database_candidates_too_large', 'invalid_grantee', 'invalid_policy_request', 'policy_payload_too_large', 'policy_result_too_large', 'unsupported_management_action']:raise ValueError('invalid_policy_result')
            raise ValueError(value['error_code'])
        return result


def bind_rules(owner, host_provider):return {'database_policy_rules':_Rules(owner)}

CORDIS_OWNER = 'platform-database'
DEPENDENCIES = ('platform.rules.database-policy.v1',)
