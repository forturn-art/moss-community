
from dsh_plugin_sdk.errors import CALL_REJECTION_MESSAGES
"""Trusted peer invocation; manifests and the public host stay the single authority."""
from dsh_plugin_runtime.host import HostError, require_principal
import json
import uuid

from dsh_plugin_runtime.governance_usage import active_plugin, active_call_id, active_attempt, observation
from dsh_plugin_runtime.public_services import ServiceDescriptor

INTERFACE = "platform.plugins.invoke.v1"
DESCRIPTORS = (ServiceDescriptor(INTERFACE, "plugin_calls", "platform.plugins", "request"),)

# Public, safe failures only. Execution cancellation/unknown outcomes deliberately
# keep their existing terminal path; this is not a retry policy.


class PluginCallService:
    supports_cancellation = True
    def __init__(self, get_host):
        self._get_host = get_host

    def _peer(self, interface, operation, principal):
        from .host_authorization import require_non_control_context
        require_non_control_context()
        principal = require_principal(principal)
        caller = active_plugin.get()
        host = self._get_host()
        if not caller or host is None:
            raise PermissionError("trusted_plugin_caller_required")
        report = host.public_services(caller)
        declared = report.get("declared", {}).get("consumes", [])
        if INTERFACE not in declared or interface not in declared:
            raise PermissionError("undeclared_peer_interface")
        if operation not in ("query", "invoke") or not isinstance(interface, str) or interface.split(".")[-2] != operation:
            raise PermissionError("peer_operation_mismatch")
        rows = [row for row in report["bindings"] if row["interface"] == interface and row["kind"] == "plugin"]
        if len(rows) != 1:
            raise PermissionError("peer_dependency_not_declared")
        return host, rows[0], principal

    def result_budget(self, interface, operation, principal):
        """Resolve current authorized provider declaration, never caller payload."""
        from .result_transport import declared_result_bytes
        host, row, principal = self._peer(interface, operation, principal)
        if row.get('status') != 'bound' or not row.get('provider'):
            raise HostError('peer_interface_unavailable')
        describe = getattr(host, 'describe_call', None)
        if callable(describe):
            facts = describe(row['provider'], operation, principal)
            if facts['permission']['status'] != 'allowed':
                raise HostError('peer_interface_unavailable')
        getter=getattr(getattr(host,'executor',None),'invocation_result_bytes',None)
        if callable(getter):return getter(row['provider'])
        manifest = getattr(host,'_factory_manifests',{}).get(row['provider']) or host.manifests[row['provider']]
        return declared_result_bytes(manifest.metadata)

    def describe(self, interface, operation, principal):
        """Current trusted read-only facts, never a grant for a future call."""
        host, row, principal = self._peer(interface, operation, principal)
        facts = {'runtime': {'status': 'unknown'}, 'permission': {'status': 'unchecked'},
                 'health': {'status': 'unchecked', 'reason': 'business_health_not_checked'}}
        describe = getattr(host, 'describe_call', None)
        if row.get('provider') and callable(describe):
            facts = describe(row['provider'], operation, principal)
        binding = {key: row.get(key) for key in ('status', 'provider', 'provider_entry_id', 'scope')}
        if facts['permission']['status'] != 'allowed':
            binding = {'status': 'unknown', 'provider': None, 'provider_entry_id': None, 'scope': None}
            facts = {**facts, 'permission': {'status': 'unchecked'}, 'runtime': {'status': 'unknown'},
                     'health': {'status': 'unchecked', 'reason': 'business_health_not_checked'}}
        available = (binding['status'] == 'bound' and facts['runtime']['status'] == 'ACTIVE'
                     and facts['permission']['status'] == 'allowed' and facts['health']['status'] == 'available')
        return {'schema_version': 1, 'interface': interface, 'operation': operation, 'declared': True,
                'binding': binding, **facts, 'available': available}

    def call(self, interface, operation, payload, principal, config=None, *, cancel_event=None, call_id=None, attempt=None, source_reads=None):
        host, row, principal = self._peer(interface, operation, principal)
        if not row.get('provider'):
            if row.get('required') is False:
                raise HostError('peer_interface_unavailable')
            raise PermissionError('peer_dependency_not_declared')
        if row['status'] != 'bound':
            raise HostError('peer_interface_unavailable')
        caller = active_plugin.get()
        rows = [row]
        metadata = {}
        if call_id is None:
            if attempt is not None:
                raise ValueError('retry_requires_call_id')
        else:
            parent_id = active_call_id.get()
            if parent_id is None:
                raise ValueError('trusted_parent_call_required')
            child_attempt = active_attempt.get() if attempt is None else attempt
            _, child_id, child_attempt = observation(call_id=call_id, attempt=child_attempt)
            if child_attempt < active_attempt.get():
                raise ValueError('peer_attempt_before_parent')
            logical_id = str(uuid.uuid5(uuid.UUID(parent_id), json.dumps(
                [caller, rows[0]["provider"], interface, operation, child_id],
                ensure_ascii=False, separators=(',', ':'))))
            metadata = {'call_id': logical_id, 'attempt': child_attempt}
        from .file_access import selected_peer_reads
        with selected_peer_reads(principal, payload, source_reads) as effective_payload:
            try:
                return host.call(rows[0]["provider"], operation, effective_payload, principal, config,
                                 cancel_event=cancel_event, **metadata)
            except PermissionError:
                # A declaration is not permission to inspect the target's state.
                raise HostError('peer_interface_unavailable') from None
            except HostError as error:
                if str(error) == 'forbidden':
                    raise HostError('peer_interface_unavailable') from None
                raise


