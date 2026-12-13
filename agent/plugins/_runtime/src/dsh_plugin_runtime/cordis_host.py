"""Public call facade for existing consumers, backed only by actual Cordis.

No package discovery, instance factory, tick, activation, recovery or teardown
occurs here. The executor owns Python objects only on Cordis lifecycle commands.
"""
import time
import re
from contextlib import suppress
from dataclasses import dataclass
from types import MappingProxyType
from copy import deepcopy

from .cordis_executor import CordisPythonExecutor
from .development_sources import validate_source_snapshot
from .host import HostError, require_principal
from .adapters import principal_from_account
from .model_service import model_scope
from .native_process import invocation_cancellation_started, NativeSDKError, _NativePublicCallRejection, _native_exception_metadata, _LocalizedNativeSDKError
from .host_authorization import require_non_control_context, validate_identity_page
from .cordis_governance_client import CordisGovernanceClient
from .public_services import parse_interfaces, catalog_for, ManagedServices
from .governance_usage import UsageWindow, active_plugin, caller_origin, observation


class CordisInvocationInterrupted(HostError):
    """Program receipt retained even when cancellation/revocation prevents success."""
    def __init__(self, receipt):
        self.receipt = receipt
        super().__init__('cordis_invocation_'+receipt.get('status', 'unknown'))


@dataclass(frozen=True)
class _PublicEndpoint:
    manifest: object
    supports_cancellation: bool = True

    @property
    def label(self):
        return self.manifest.metadata.get('label') or self.manifest.plugin_id

    def principal(self, account):
        return require_principal(principal_from_account(account), self.manifest.required_permissions)


class CordisHostFacade:
    native_lifecycle = True

    def __init__(self, executor, transport, get_manifest, *, manifests=None, services=None, remote_ids=(), withdrawn_plugin_ids=None):
        if not isinstance(executor, CordisPythonExecutor) or not callable(transport) or not callable(get_manifest):
            raise ValueError('trusted_cordis_execution_wiring_required')
        self.executor = executor
        self.transport = transport
        self.get_manifest = get_manifest
        self._withdrawn_plugin_ids = withdrawn_plugin_ids
        self._usage_window = UsageWindow()
        self.manifests = MappingProxyType(manifests if isinstance(manifests,dict) else dict(manifests or {}))
        if (not isinstance(remote_ids,(tuple,list))
                or any(not isinstance(key,str) or key not in self.manifests for key in remote_ids)
                or len(set(remote_ids)) != len(remote_ids)):
            raise ValueError('trusted_remote_plugin_ids_required')
        self._remote_ids = frozenset(remote_ids)
        self.services = services if isinstance(services,ManagedServices) else MappingProxyType(dict(services or {}))

    def withdrawn_plugin_ids(self):
        """Stable IDs formally removed from this instance’s approved catalog."""
        return self._withdrawn_plugin_ids() if self._withdrawn_plugin_ids is not None else frozenset()

    def registration_snapshot(self, plugin_ids, *, timeout_s=None):
        """Bounded lifecycle/source facts for trusted platform consumers.

        Uses the same Cordis authority as status(), without loading its full
        dependency/service graph. Readiness is not user access or business health.
        """
        from .execution_scope import require_execution_active, remaining_seconds
        require_execution_active()
        if (not isinstance(plugin_ids, (list, tuple)) or not 1 <= len(plugin_ids) <= 32
                or any(not isinstance(pid, str) or pid not in self.manifests for pid in plugin_ids)
                or len(set(plugin_ids)) != len(plugin_ids)):
            raise ValueError('invalid_registration_selection')
        remaining = remaining_seconds()
        timeout = remaining if timeout_s is None else timeout_s if remaining is None else min(timeout_s, remaining)
        try:
            reply = self.transport('governance.registrations', {'registration_ids': list(plugin_ids)},
                                   **({'timeout_s': timeout} if timeout is not None else {}))
        except NativeSDKError as exc:
            if exc.code == 'request_cancelled':
                raise CordisInvocationInterrupted({'status': 'cancelled', 'result': None,
                    'error': {'code': 'request_cancelled'}}) from exc
            raise
        except PermissionError:
            raise
        except Exception as exc:
            raise HostError('cordis_registration_snapshot_unavailable') from exc
        require_execution_active()
        invalid = HostError('cordis_registration_snapshot_invalid')
        envelope = {'schema_version', 'runtime_id', 'config_revision', 'registrations'}
        row_fields = {'registration_id', 'presence', 'desired_enabled', 'effective_enabled',
                      'retired', 'state', 'generation', 'execution_instance_id'}
        identity = lambda value: isinstance(value, str) and re.fullmatch(r'[A-Za-z0-9_.:-]{1,128}', value) is not None
        if (type(reply) is not dict or set(reply) != envelope or type(reply['schema_version']) is not int
                or reply['schema_version'] != 1 or not identity(reply['runtime_id'])
                or not isinstance(reply['config_revision'], str) or re.fullmatch(r'[0-9a-f]{64}', reply['config_revision']) is None
                or type(reply['registrations']) is not list or len(reply['registrations']) != len(plugin_ids)):
            raise invalid
        seen = set()
        for row in reply['registrations']:
            if (type(row) is not dict or set(row) != row_fields or type(row['registration_id']) is not str
                    or row['registration_id'] not in plugin_ids or row['registration_id'] in seen
                    or row['presence'] not in ('present', 'absent', 'conflict')):
                raise invalid
            seen.add(row['registration_id'])
            if row['presence'] != 'present':
                if any(row[key] is not None for key in row_fields - {'registration_id', 'presence'}):
                    raise invalid
            elif (any(type(row[key]) is not bool for key in ('desired_enabled', 'effective_enabled', 'retired'))
                    or row['state'] not in (None, 'PENDING', 'LOADING', 'ACTIVE', 'FAILED', 'DISPOSED', 'UNLOADING')
                    or (row['generation'] is not None and (type(row['generation']) is not int or not 1 <= row['generation'] <= 2**53-1))
                    or (row['execution_instance_id'] is not None and not identity(row['execution_instance_id']))
                    or (row['state'] is None) != (row['generation'] is None)):
                raise invalid
        result = deepcopy(reply)
        for row in result['registrations']:
            require_execution_active()
            pid = row['registration_id']
            try:
                admission = self.executor.admission(pid)
                source = self.executor.source_snapshot(pid)
                execution = self.executor.execution_observation([pid])[pid]
            except ValueError:
                admission, source, execution = {}, {}, {}
            bound = (row['presence'] == 'present' and row['desired_enabled'] is True
                     and row['effective_enabled'] is True and row['retired'] is False
                     and row['state'] == 'ACTIVE' and row['execution_instance_id'] is not None
                     and row['execution_instance_id'] == admission.get('instance_id') == source.get('instance_id') == execution.get('instance_id')
                     and admission.get('invocation_ready') is True and execution.get('state') == 'ready')
            row['invocation_ready'] = bound
            row['sources'] = {'registered': source.get('registered'), 'loaded': source.get('loaded') if bound else None}
        require_execution_active()
        return result

    def status(self, *, timeout_s=None):
        from .execution_scope import require_execution_active, remaining_seconds
        require_execution_active()
        remaining = remaining_seconds()
        timeout_s = remaining if timeout_s is None else timeout_s if remaining is None else min(timeout_s, remaining)
        try:
            snapshot = CordisGovernanceClient.validate_snapshot(
                self.transport('governance.snapshot', {}, **({'timeout_s':timeout_s} if timeout_s is not None else {})))
        except NativeSDKError as exc:
            if exc.code == 'request_cancelled':
                raise CordisInvocationInterrupted({'status': 'cancelled', 'result': None,
                    'error': {'code': 'request_cancelled'}}) from exc
            raise
        except PermissionError:
            raise
        except Exception as exc:
            raise HostError('cordis_snapshot_unavailable') from exc
        from .execution_scope import require_execution_active
        require_execution_active()
        rows = {}
        for node in snapshot['nodes']:
            pid = node.get('registration_id')
            if pid not in self.manifests:
                continue
            if pid in rows:
                raise HostError('duplicate_native_python_registration')
            instance = node['instance']
            rows[pid] = {'state': instance['state'] if instance else None,
                         'instance': deepcopy(instance), 'execution_instance_id': node.get('execution_instance_id'),
                         'installation_scope': node.get('installation_scope'),
                         'observation': deepcopy(node['observation']),
                         'availability': deepcopy(node['availability']), 'access': deepcopy(node['access']),
                         'entry_id': node['entry_id'], 'desired_enabled': node['desired_enabled'],
                         'effective_enabled': node['effective_enabled'],
                         'retired': node.get('retired', False),
                         'error': node['observation']['reason']}
            try:
                source = self.executor.source_snapshot(pid)
            except ValueError as exc:
                if str(exc) != 'unknown_python_registration':
                    raise
            else:
                if 'deployment' in source:
                    rows[pid]['deployment'] = source['deployment']
        for pid in self.manifests:
            if pid in self._remote_ids and pid not in rows:
                rows[pid] = {'state': None, 'instance': None, 'error': None,
                    'observation': {'status': 'unknown', 'reason': 'remote_deployment'}}
            rows.setdefault(pid, {'state': None, 'instance': None, 'error': 'not_registered_in_cordis',
                'observation': {'status': 'unknown', 'reason': 'not_registered_in_cordis'}})
        for pid, row in rows.items():
            admission = self.executor.admission(pid)
            if row.get('retired'):
                admission = {**admission, 'invocation_ready': False, 'reason': 'plugin_retired'}
            row['execution_admission'] = admission
            row['invocation_ready'] = (row.get('state') == 'ACTIVE'
                and row.get('observation', {}).get('status') == 'fresh' and admission['invocation_ready'])
        require_execution_active()
        return rows

    @property
    def states(self):
        return self.status()

    def can_invoke(self, plugin_id, *, timeout_s=None):
        if plugin_id not in self.manifests:
            return False
        state = self.status(timeout_s=timeout_s).get(plugin_id, {})
        return state.get('invocation_ready', False)

    def current_manifest(self, plugin_id):
        return self.executor.effective_manifest(plugin_id,self.manifests.get(plugin_id))

    def get(self, plugin_id):
        manifest = self.current_manifest(plugin_id)
        if manifest is None or not self.can_invoke(plugin_id):
            raise HostError('plugin_unavailable')
        # Identity/cancellation metadata only. Never return the Python service.
        return _PublicEndpoint(manifest)

    def _snapshot_states(self, timeout_s=None):
        from .execution_scope import require_execution_active, remaining_seconds
        require_execution_active()
        remaining = remaining_seconds()
        timeout = remaining if timeout_s is None else timeout_s if remaining is None else min(timeout_s, remaining)
        states = self.status(timeout_s=timeout)
        require_execution_active()
        return states

    def can_invoke_many(self, plugin_ids, *, timeout_s=None):
        from .execution_scope import require_execution_active
        states = self._snapshot_states(timeout_s)
        result = {}
        for pid in plugin_ids:
            require_execution_active()
            result[pid] = states.get(pid, {}).get('invocation_ready', False)
        require_execution_active()
        return result

    def ui_asset_source(self, plugin_id, manifest):
        return self.executor.ui_asset_source(plugin_id,manifest)

    def localization_coverage_catalog(self):
        """Observe the registered text owners without opening packages or starting workers."""
        from .localization_resources import parse_localization

        manifests = dict(self.manifests)
        owners = sorted(manifests)
        revision = None
        assets = {}
        deadline = time.monotonic() + 4
        for start in range(0, len(owners), 32):
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise HostError('localization_coverage_unavailable')
            reply = self.registration_snapshot(owners[start:start + 32], timeout_s=remaining)
            marker = (reply['runtime_id'], reply['config_revision'])
            if revision is not None and revision != marker:
                raise HostError('localization_coverage_changed')
            revision = marker
            for row in reply['registrations']:
                if row['presence'] != 'present' or row['retired']:
                    continue
                owner = row['registration_id']
                registered = manifests[owner]
                fixed = None
                if parse_localization(registered.metadata) is not None:
                    try:
                        registered, fixed = self.executor.localization_source(owner)
                    except HostError:
                        # Older active fixed packages may lack a separate text publication.
                        # The observed active execution must match the local fixed UI generation.
                        if row['invocation_ready']:
                            try:
                                current = self.current_manifest(owner)
                                fixed = self.executor.ui_asset_source(
                                    owner, current, expected_instance_id=row['execution_instance_id'])
                                if fixed is not None:
                                    registered = current
                            except (HostError, ValueError):
                                pass
                assets[owner] = registered, fixed
        if manifests != self.manifests:
            raise HostError('localization_coverage_changed')
        return revision, assets

    def localization_source(self,plugin_id):
        """Read-only fixed text; stopped execution remains stopped."""
        from dataclasses import replace
        def observe():
            with self.executor._condition:expected={plugin_id:self.executor._localization_publications.get(plugin_id)}
            reply=self.registration_snapshot([plugin_id])
            row=reply['registrations'][0]
            if row['presence']!='present' or row['retired'] is True:
                self.executor.revoke_localization_publications([plugin_id],expected=expected)
                raise HostError('plugin_unavailable')
        observe()
        manifest,source=self.executor.localization_source(plugin_id)
        def finalize():
            observe();source.validate()
        return manifest,replace(source,finalize=finalize)

    def manifest_snapshot(self, plugin_id):
        return self.manifest_snapshots([plugin_id])[plugin_id]

    def manifest_snapshots(self, plugin_ids=None, *, timeout_s=None):
        """One trusted governance observation; retain per-entry source binding."""
        from .execution_scope import require_execution_active
        states = self._snapshot_states(timeout_s)
        result = {}
        for pid in self.manifests if plugin_ids is None else plugin_ids:
            require_execution_active()
            manifest = self.current_manifest(pid)
            if manifest is None:
                raise KeyError(pid)
            state = states[pid]
            sources = self._development_sources(pid, state)
            loaded = (manifest if state.get('state') == 'ACTIVE' and sources['registered'] is None
                else self.executor.effective_manifest(pid, manifest, source=sources['loaded'])
                if state.get('state') == 'ACTIVE' and sources['loaded'] is not None else None)
            result[pid] = manifest, loaded, state, sources
            require_execution_active()
        return result

    def development_sources(self, plugin_id):
        if plugin_id not in self.manifests:
            raise KeyError(plugin_id)
        return self._development_sources(plugin_id, self.status()[plugin_id])

    def _development_sources(self, plugin_id, state):
        try:
            source = self.executor.source_snapshot(plugin_id)
        except ValueError:
            return {'registered': None, 'loaded': None, 'error': 'source_fingerprint_unverified'}
        bound = (state.get('state') == 'ACTIVE'
                 and state.get('observation', {}).get('status') == 'fresh'
                 and state.get('execution_instance_id') is not None
                 and state['execution_instance_id'] == source['instance_id'])
        loaded = source['loaded'] if bound else None
        return {'registered': source['registered'], 'loaded': loaded,
                'error': None if loaded is not None else 'source_fingerprint_unverified'}

    def inventory(self):
        from .localization_metadata import strip_presentation
        from .governance import method_catalog
        states = self.status()
        result = {}
        for pid in self.manifests:
            manifest=self.current_manifest(pid)
            metadata = manifest.metadata or {}
            state = states[pid]
            result[pid] = {'plugin_id': pid, 'label': metadata.get('label') or pid,
                'description': metadata.get('description') or '', 'kind': manifest.kind,
                'interface_mode': manifest.interface_mode, 'required_permissions': list(manifest.required_permissions),
                'host_instance_scope': manifest.host_instance_scope, 'data_scope': list(manifest.data_scope),
                'singleton': manifest.singleton, 'version_policy': manifest.version_policy, 'entrypoint': manifest.entrypoint,
                'version': manifest.version, 'loaded_version': manifest.version if state['state'] == 'ACTIVE' else None,
                'governance': dict(manifest.governance), 'config_schema': deepcopy(metadata.get('config_schema') or {}),
                'execution': deepcopy(metadata.get('hosting', {}).get('execution', {})),
                'public_interfaces': deepcopy(metadata.get('hosting', {}).get('public_interfaces', {})),
                'methods': method_catalog(strip_presentation(metadata)), 'has_ui': isinstance(metadata.get('hosting', {}).get('ui'), dict),
                'independent_publish_enabled': False, **state}
        return {pid: strip_presentation(row) for pid, row in result.items()}

    def describe_call(self, plugin_id, operation, principal, *, expected_instance_id=None, include_execution=False):
        """Read-only authorized execution facts, optionally bound to one instance."""
        return self.executor.describe_call(plugin_id, operation, require_principal(principal),
            expected_instance_id=expected_instance_id, include_execution=include_execution)

    def public_services(self, caller):
        manifest = self.get_manifest(caller)
        if manifest is None:
            raise PermissionError('trusted_plugin_caller_required')
        declarations = parse_interfaces(manifest.metadata) or {'provides': (), 'consumes': ()}
        # Provider ids/scopes come from the actual native Fiber dependency store.
        state = self.status()[caller]
        active = state.get('state') == 'ACTIVE' and state.get('observation', {}).get('status') == 'fresh'
        # Disabled entries retain an instance descriptor after scope disposal.
        # Only a fresh active scope can provide actual native bindings.
        response = (self.transport('peer.bindings', {'registration_id': caller})
                    if active and state.get('instance') is not None else {'bindings': []})
        if not isinstance(response, dict) or not isinstance(response.get('bindings'), list):
            raise HostError('cordis_binding_unavailable')
        bindings = list(response['bindings'])
        # Platform adapters live in the trusted Python boundary, not a fabricated
        # native Fiber. Reuse their published catalog and actual supplied services.
        platform = [name for name in declarations['consumes'] if name.startswith('platform.')]
        metadata = {'hosting': {'public_interfaces': {'consumes': platform}}}
        mode = manifest.metadata.get('hosting', {}).get('execution', {}).get('mode', 'in_process')
        rows = catalog_for(self.services).bindings(metadata, self.services,
            state='ready' if active else 'stopped', mode=mode, credentials=self.services.get('credentials'))
        seen = {row.get('interface') for row in bindings}
        bindings.extend({**row, 'evidence': 'python_adapter_binding'} for row in rows
                        if row['interface'] in platform and row['interface'] not in seen)
        return {'declared': declarations, 'bindings': bindings}

    def wiring_snapshot(self):
        """Public native graph; bindings are observed facts, never business health."""
        import json
        snapshot = CordisGovernanceClient.validate_snapshot(self.transport('governance.snapshot', {}))
        entries = {node['entry_id']: node for node in snapshot['nodes']}
        identifiers = {}
        seen = set()
        for node in snapshot['nodes']:
            pid = node.get('registration_id')
            identifier = pid if pid in self.manifests else node['entry_id']
            if identifier in seen:
                raise HostError('duplicate_native_graph_identity')
            seen.add(identifier)
            identifiers[node['entry_id']] = identifier
        nodes = {}
        for node in snapshot['nodes']:
            identifier = identifiers[node['entry_id']]
            manifest = self.current_manifest(node.get('registration_id'))
            instance = node['instance']
            nodes[identifier] = {
                'id': identifier, 'kind': node['node_type'], 'label': node['label'],
                'entry_id': node['entry_id'], 'parent_id': identifiers.get(node['parent_id']),
                'state': instance['state'] if instance else None,
                'instance': deepcopy(instance), 'observation': deepcopy(node['observation']),
                'availability': deepcopy(node['availability']), 'access': deepcopy(node['access']),
                'desired_enabled': node['desired_enabled'], 'effective_enabled': node['effective_enabled'],
                'provides': deepcopy(node['provides']), 'isolation': deepcopy(node['isolation']),
                'registered_version': manifest.version if manifest else None,
                'loaded_version': manifest.version if manifest and instance and instance['state'] == 'ACTIVE' else None}
        edges = []
        for node in snapshot['nodes']:
            source = identifiers[node['entry_id']]
            for index, binding in enumerate(node['dependencies']):
                provider = entries.get(binding['provider_entry_id'])
                instance = provider['instance'] if provider else None
                matches = (binding['status'] == 'bound' and instance is not None
                           and instance['instance_id'] == binding['provider_instance_id'])
                if matches:
                    target = identifiers[provider['entry_id']]
                else:
                    # Preserve distinct scope/provider identities without claiming
                    # a Context service has an observed Fiber lifecycle.
                    identity = json.dumps([binding['service'], binding['scope'],
                        binding['provider_entry_id'], binding['provider_instance_id']], separators=(',', ':'))
                    target = 'native-service:' + identity
                    if target in identifiers.values():
                        raise HostError('duplicate_native_graph_identity')
                    nodes.setdefault(target, {'id': target, 'kind': 'platform_service',
                        'label': binding['service'], 'state': None,
                        'observation': {'status': 'unknown', 'reason': 'provider_fiber_unobserved'},
                        'provider_entry_id': binding['provider_entry_id'],
                        'provider_instance_id': binding['provider_instance_id'], 'scope': binding['scope']})
                edges.append({'id': source + ':native-binding:' + str(index),
                    'source': source, 'target': target, 'kind': 'interface',
                    'interface': binding['service'], 'required': binding['required'],
                    'status': binding['status'], 'scope': binding['scope'],
                    'provider_entry_id': binding['provider_entry_id'],
                    'provider_instance_id': binding['provider_instance_id'],
                    'evidence': 'native_service_binding', 'business_verified': False})
        catalog = catalog_for(self.services)
        interfaces = [{'interface': row.interface, 'provider': row.provider,
                       'scope': row.scope, 'kind': row.kind}
                      for row in catalog.descriptors.values()]
        return {'schema_version': 1, 'runtime_id': snapshot['runtime_id'],
                'config_revision': snapshot['config_revision'], 'checked_at': snapshot['observed_at'],
                'observation': deepcopy(snapshot['observation']), 'nodes': list(nodes.values()),
                'edges': edges, 'platform_interfaces': interfaces,
                'call_tracing': 'not_collected', 'usage_statistics': 'not_collected'}

    def _peer_origin(self, parent, principal):
        """Bind the exact live parent request, never the newest same-name worker."""
        from .host_authorization import _current_invocation
        from .call_source import _identity, _validate_peer_origin
        request = _current_invocation.get()
        if (not parent or request is None or getattr(request, '_local_services_active', False) is not True
                or getattr(request, 'registration_id', None) != parent
                or _identity(getattr(request, 'principal', None)) != _identity(principal)):
            return None, None
        try:
            consumer = self.executor.service_consumer(parent)
            instance = consumer[1]
            generation = consumer[2]
            def revalidate():
                if (getattr(request, '_local_services_active', False) is not True
                        or self.executor.service_consumer(parent) != consumer
                        or instance.authorization_generation is not generation):
                    return False
                self.executor._revalidate_host_call(instance, request)
                return True
            if not revalidate():
                return None, None
            state = self.status().get(parent, {})
            observed = state.get('instance') or {}
            if (not state.get('desired_enabled') or not state.get('effective_enabled')
                    or state.get('state') != 'ACTIVE'
                    or state.get('observation', {}).get('status') != 'fresh'
                    or state.get('execution_instance_id') != request.instance_id):
                return None, None
            manifest = self.current_manifest(parent)
            metadata = getattr(manifest, 'metadata', {})
            value = dict(registration_id=parent, installation_scope=state.get('installation_scope'),
                         instance_id=request.instance_id, generation=observed.get('generation'),
                         label=metadata.get('label') or metadata.get('name') or parent)
            _validate_peer_origin(value)
            return value, revalidate
        except (ValueError, PermissionError, RuntimeError):
            # Legacy/unobserved/stale callers retain ordinary calls, but cannot
            # acquire source-controlled assets by claiming a display plugin ID.
            return None, None

    def call(self, plugin_id, operation, payload, principal=None, config=None,
             cancel_event=None, *, origin=None, usage_kind=None, call_id=None, attempt=1,
             expected_instance_id=None, host_grant=None):
        require_non_control_context()
        principal = require_principal(principal)
        # Healthy calls retain the existing single invoke path. Only a closed
        # admission needs a fresh management snapshot to distinguish retirement
        # from a temporarily inactive worker; it never creates a business ticket.
        if not self.executor.admission(plugin_id)['invocation_ready']:
            facts = self.executor.describe_call(plugin_id, operation, principal)
            if facts['permission']['status'] == 'denied':
                raise PermissionError('forbidden')
            if self.status().get(plugin_id, {}).get('retired'):
                raise HostError('plugin_retired')
        usage_kind, call_id, attempt = observation(usage_kind, call_id, attempt)
        from .public_services import _invocation_cleanup
        cleanup = _invocation_cleanup.get()
        if cleanup is not None and cleanup.bound:raise RuntimeError("cleanup_attempt_already_bound")
        source = origin or caller_origin.get()
        parent = active_plugin.get()
        token = caller_origin.set(source)
        started = time.monotonic()
        result = None
        failure = None
        ticket = None
        executed_source = None
        reply = None
        try:
            from .result_transport import transport_cancellation
            from .call_source import _host_peer_scope
            peer, revalidate_peer = self._peer_origin(parent, principal)
            with _host_peer_scope(principal, peer, revalidate_peer), transport_cancellation(cancel_event), model_scope(self.services.get('models'), principal.tenant_id, principal.account_id,
                             cancel_event=cancel_event, consumer='plugin:'+plugin_id):
                try:
                    ticket = self.executor.prepare_call(plugin_id, operation, payload, principal, config,
                        cancel_event=cancel_event, usage_kind=usage_kind, call_id=call_id, attempt=attempt,
                        host_grant=host_grant, _cleanup=cleanup, _cleanup_host=self,
                        **({} if expected_instance_id is None else {'expected_instance_id': expected_instance_id}))
                except RuntimeError as error:
                    # Only this not-yet-dispatched request can be classified.
                    # Preparation may observe state before live authorization.
                    code = {'python_instance_inactive': 'plugin_unavailable',
                            'python_instance_draining': 'plugin_unavailable',
                            'provider_dependency_unavailable': 'provider_dependency_unavailable',
                            'worker_unavailable': 'worker_unavailable'}.get(str(error))
                    if code is None:
                        raise
                    facts = self.executor.describe_call(plugin_id, operation, principal)
                    if facts['permission']['status'] != 'allowed':
                        raise PermissionError('forbidden') from None
                    raise HostError(code) from None
                with suppress(Exception): from .workspace_gateway import _diagnostic_mark
                with suppress(Exception): _diagnostic_mark('ticket_ready')
                try:
                    reply = self.transport('python.invoke', {'registration_id': plugin_id, 'ticket': ticket})
                except NativeSDKError as exc:
                    if exc.code == 'forbidden':
                        from dsh_plugin_sdk import LocalizedPermissionError
                        metadata=_native_exception_metadata(exc,plugin_id,ticket)
                        raise (LocalizedPermissionError('forbidden',**metadata) if metadata else PermissionError('forbidden')) from None
                    if (type(exc) is _NativePublicCallRejection
                            and exc.invocation[:2] == (plugin_id, ticket)):
                        from .plugin_calls import CALL_REJECTION_MESSAGES
                        if exc.code in CALL_REJECTION_MESSAGES:
                            raise HostError(exc.code) from None
                    if type(exc) is _LocalizedNativeSDKError and not _native_exception_metadata(exc,plugin_id,ticket):
                        raise NativeSDKError(exc.code,cancel_ticket=exc._native_cancel_ticket) from None
                    raise
            if not isinstance(reply, dict) or reply.get('status') not in {'completed', 'cancelled', 'revoked'}:
                raise HostError('cordis_invocation_receipt_invalid')
            if reply.get('execution_source') is not None:
                raw_source = reply['execution_source']
                if (not isinstance(raw_source, dict) or set(raw_source) != {
                        'plugin_id', 'plugin_version', 'manifest_sha256', 'instance_id'}
                        or not isinstance(raw_source['instance_id'], str) or not raw_source['instance_id']):
                    raise HostError('cordis_invocation_source_invalid')
                executed_source = validate_source_snapshot({
                    'schema_version': 1, 'development_sources': None,
                    **{key: raw_source[key] for key in ('plugin_id', 'plugin_version', 'manifest_sha256')}})
                executed_source['instance_id'] = raw_source['instance_id']
                if executed_source['plugin_id'] != plugin_id:
                    raise HostError('cordis_invocation_source_mismatch')
            if cancel_event is not None and cancel_event.is_set() and reply['status']=='completed':
                reply={**reply,'status':'cancelled',**({'result':None} if cleanup is not None else {})}
            if reply['status'] != 'completed':
                raise CordisInvocationInterrupted(reply)
            result = reply.get('result')
            return result
        except BaseException as exc:
            failure = type(exc).__name__
            if (ticket is not None and not invocation_cancellation_started(exc, ticket)
                    and not invocation_cancellation_started(reply, ticket)):
                self.executor.cancel(ticket)
            raise
        finally:
            caller_origin.reset(token)
            self._usage_window.record(plugin_id, operation, principal, parent or source, started,
                result, failure, version=(executed_source or {}).get('plugin_version'),
                fingerprint=(executed_source or {}).get('manifest_sha256'),
                execution_instance_id=(executed_source or {}).get('instance_id'),
                usage_kind=usage_kind, call_id=call_id, attempt=attempt)

    def control(self, plugin_id, action, request, *, control_grant,
                cancel_event=None, call_id=None, attempt=1):
        require_non_control_context()
        ticket=None
        reply=None
        try:
            ticket=self.executor.prepare_control(plugin_id,action,request,control_grant=control_grant,
                cancel_event=cancel_event,call_id=call_id,attempt=attempt)
            reply=self.transport('python.invoke',{'registration_id':plugin_id,'ticket':ticket})
            if not isinstance(reply,dict) or reply.get('status') not in {'completed','cancelled','revoked'}:
                raise HostError('cordis_invocation_receipt_invalid')
            if reply['status']!='completed':raise CordisInvocationInterrupted(reply)
            return validate_identity_page(reply.get('result'),request)
        except BaseException as exc:
            if (ticket is not None and not invocation_cancellation_started(exc, ticket)
                    and not invocation_cancellation_started(reply, ticket)):
                self.executor.cancel(ticket)
            raise

    def usage_snapshot(self, principal, plugin_id=None, *, since=None, until=None):
        return self._usage_window.snapshot(require_principal(principal), plugin_id,
                                          since=since, until=until)
