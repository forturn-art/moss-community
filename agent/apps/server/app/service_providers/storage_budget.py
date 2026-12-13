"""Public request adapter for the shared platform storage budget."""
from contextlib import contextmanager
from dsh_plugin_runtime.public_services import ServiceDescriptor

from ..storage_budget import StorageBudgetService, _bind_provider_cleanup, _public_facade


DESCRIPTORS = (
    ServiceDescriptor("platform.storage.budget.v1", "storage_budget", "platform.storage", "request"),
)


def create(options):
    # Construction only captures paths. No Store, table, or default policy is
    # initialized during provider assembly. Only the request facade crosses
    # into PluginHost contexts; it has no cleanup issuer/handle methods.
    service = StorageBudgetService(options.get("db_path"), options.get("datasets_root"), policy_rules=options.get("services",{}).get("storage_policy_rules"))
    return {"storage_budget": _public_facade(service)}


def bind_provider_cleanup(storage_budget_service, provider_id, verify_deleted):
    """Internal platform assembly API; this is not a ServiceDescriptor action."""
    from dsh_plugin_runtime.governance_usage import active_plugin
    from dsh_plugin_runtime.public_services import _ServiceReference
    from ..storage_budget import _StorageBudgetPublicFacade
    if active_plugin.get() is not None:raise PermissionError('platform_cleanup_assembly_required')
    if type(storage_budget_service) is _ServiceReference:
        reference=storage_budget_service
        binding=reference._binding
        if binding[0]!='storage_budget' or reference._path or binding[2] is not None:
            raise PermissionError('platform_cleanup_assembly_required')
        # A single fixed trusted-root operation under the original owner gate.
        # It neither returns raw exports nor exposes an unwrap to consumers.
        with reference._executor._service_lease(binding):
            raw=reference._executor._service_target(binding,())
            if type(raw) is not _StorageBudgetPublicFacade:
                raise PermissionError('platform_cleanup_assembly_required')
            return _ManagedProviderCleanupHandle(reference,raw,_bind_provider_cleanup(raw,provider_id,verify_deleted))
    return _bind_provider_cleanup(storage_budget_service, provider_id, verify_deleted)


class _ManagedProviderCleanupHandle:
    """Two root-only cleanup operations pinned to the issuing owner generation."""

    def __init__(self, reference, facade, handle):
        self._reference=reference
        self._facade=facade
        self._handle=handle

    @contextmanager
    def _lease(self):
        from dsh_plugin_runtime.execution_scope import current_execution_cancel,current_execution_deadline
        from ..storage_budget import _execution_limits
        reference=self._reference
        with reference._executor._service_lease(reference._binding):
            if reference._executor._service_target(reference._binding,()) is not self._facade:
                raise RuntimeError('provider_generation_expired')
            # The lease contributes its owner-dispose event to the existing
            # trusted scope. Carry that whole scope into SQLite and verification;
            # it remains held until every synchronous operation/DB close ends.
            with _execution_limits(current_execution_cancel(),current_execution_deadline()):
                yield

    @staticmethod
    def _known_completed(result, exc):
        from dsh_plugin_runtime.host import HostError
        return (isinstance(exc,(HostError,RuntimeError))
            and str(exc) in {'request_cancelled','request_timeout','provider_generation_expired','consumer_generation_expired'}
            and type(result) is dict and result.get('ok') is True and result.get('state')=='released')

    def release_deleted(self, reservation_id=None, resource_id=None, expected_revision=None,
                        idempotency_key=None, *, reserve_request=None):
        result=None
        try:
            with self._lease():
                result=self._handle.release_deleted(reservation_id,resource_id,expected_revision,
                    idempotency_key,reserve_request=reserve_request)
        except BaseException as exc:
            # Only an already completed/replayed receipt survives a known late
            # lease rejection. Unknown failures propagate; nothing is retried.
            if not self._known_completed(result,exc):raise
        return result

    def release_current_deleted(self, resource_id, idempotency_key):
        result=None
        try:
            with self._lease():
                result=self._handle.release_current_deleted(resource_id,idempotency_key)
        except BaseException as exc:
            if not self._known_completed(result,exc):raise
        return result

RULE_MANIFEST_OWNER = 'platform-storage-policy'
RULE_DESCRIPTORS = (ServiceDescriptor('platform.rules.storage-policy.v1', 'storage_policy_rules', 'platform.storage-policy', 'request'),)


class _Rules:
    def __init__(self, owner):self.owner=owner
    def decide(self, payload, principal, *, cancel_event=None):
        from dsh_plugin_runtime.public_services import validate_rule_dto
        request=validate_rule_dto(payload)
        result=self.owner.call('query',request,principal,cancel_event=cancel_event)
        result=validate_rule_dto(result,response=True,expected_action=request['action'])
        value=result['result']
        if set(value)=={'error_code'}:
            if value['error_code'] not in ['cleanup_in_progress', 'configuration_invalid', 'configuration_required', 'invalid_policy_request', 'invalid_reservation_state', 'policy_payload_too_large', 'policy_result_too_large', 'temporary_charge_remains', 'quota_exceeded_count_limit', 'quota_exceeded_size_limit', 'quota_exceeded_temporary_limit', 'quota_exceeded_tenant_count_limit', 'quota_exceeded_tenant_size_limit', 'quota_exceeded_tenant_temporary_limit']:raise ValueError('invalid_policy_result')
            raise ValueError(value['error_code'])
        return result


def bind_rules(owner, host_provider):return {'storage_policy_rules':_Rules(owner)}

CORDIS_OWNER = 'platform-storage'
DEPENDENCIES = ('platform.rules.storage-policy.v1',)
