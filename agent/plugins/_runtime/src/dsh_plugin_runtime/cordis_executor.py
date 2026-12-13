"""Trusted Python execution; Cordis alone owns activation, disposal and recovery.

Factories and authorization callbacks come from authenticated application wiring,
never a model request. Invocation tickets carry existing scopes across the private
RPC boundary without reserializing principals, files or business payloads.
"""
from __future__ import annotations

from collections import OrderedDict
from contextvars import Context, copy_context
from contextlib import contextmanager, suppress
from dataclasses import dataclass, replace, field
from copy import deepcopy
from .development_sources import validate_source_snapshot, manifest_source_snapshot
import json
import logging
import math
from pathlib import Path
import re
import weakref
import secrets
import threading
import time
from typing import Callable

from .host import HostError, Principal, require_principal
from .host_authorization import (HostGrantVerifier, invocation_authorization, check_host_authorization_signature,
    AccountIdentityPageRequest, control_authorization, check_host_control_signature,
    require_non_control_context, validate_identity_page, parse_host_controls)
from .call_source import _host_source_scope
from .governance_usage import active_plugin, active_call_id, active_attempt, active_usage_kind, caller_origin, observation


class PythonInvocationCancelled(RuntimeError):
    """Trusted prestart cancellation, bound to the consumed invocation ticket."""
    def __init__(self, registration_id, instance_id, ticket):
        super().__init__('python_invocation_cancelled')
        self.registration_id, self.instance_id, self.ticket = registration_id, instance_id, ticket


@dataclass(frozen=True)
class PythonRegistration:
    registration_id: str
    factory: Callable[[], object]
    required_permissions: frozenset[str]
    operations: frozenset[str]
    source_snapshot: dict | None = None
    execution_timeout_s: float | None = 120.0
    supports_host_authorization: bool = False
    host_controls: tuple[tuple[str,str], ...] = ()
    max_result_bytes: int | None = None
    pending_reload: object | None = None
    reload_context: object | None = None
    reload_instance_id: str | None = None
    execution_actions: frozenset[str] = frozenset()
    action_timeouts: tuple[tuple[str,float],...] | None = None
    default_action: str | None = None
    activation_preflight: Callable | None = None
    deployment_diagnostics: Callable | None = None
    approved_manifest: object | None = None
    pending_registration: object | None = None
    provided_services: tuple = ()
    required_services: tuple = ()
    service_exports: Callable | None = None
    committed_candidate: Callable[[], dict | None] | None = None


@dataclass
class _Instance:
    instance_id: str
    service: object
    authorization_generation: object = field(default_factory=object)
    active: bool = True
    starting: bool = False
    in_flight: int = 0
    disposing: bool = False
    disposal_failed: bool = False
    initialization_failed: bool = False
    draining_reason: str | None = None
    draining_request_id: int | None = None
    transport_pending: dict = field(default_factory=dict)
    disposal_waiting: bool = False
    source_snapshot: dict | None = None
    ui_candidate: dict | None = None
    lifecycle_thread: int | None = None
    service_threads: dict = field(default_factory=dict)
    provider_bindings: dict = field(default_factory=dict)
    service_cancels: dict = field(default_factory=dict)
    service_resources: dict = field(default_factory=dict)


@dataclass
class _ProcessQueueWait:
    """Small ticket-local proof retained through the native terminal race."""
    condition: threading.Condition
    waiting: bool = False
    interruption: str | None = None

    def begin(self):
        with self.condition:
            self.waiting = True

    def claim(self):
        with self.condition:
            if self.interruption is not None:
                return False
            self.waiting = False
            return True


@dataclass
class _Invocation:
    registration_id: str
    instance_id: str
    operation: str
    payload: dict
    principal: Principal
    config: dict | None
    cancel_event: threading.Event
    context: Context
    expires_at: float
    call_id: str
    attempt: int
    usage_kind: str
    source_snapshot: dict | None = None
    started: bool = False
    host_grant: object = None
    execution_deadline: float = math.inf
    cleanup: object = None
    process_wait: _ProcessQueueWait | None = None
    service_entered: bool = False
    dispatch_sealed: bool = False


@dataclass
class _ControlInvocation:
    registration_id: str
    instance_id: str
    action: str
    request: AccountIdentityPageRequest
    cancel_event: threading.Event
    context: Context
    expires_at: float
    call_id: str
    attempt: int
    usage_kind: str
    control_grant: object
    source_snapshot: dict | None = None
    started: bool = False


class CordisPythonExecutor:
    """No loader or retry loop; synchronous methods are wrapped by trusted IPC.

    `authorize` must read current account permission/mount state on every call.
    This object does not grant paths or substitute a model for authorization.
    """
    def __init__(self, registrations, *, authorize, max_tickets=128, ticket_ttl=30.0, host_authorization_verifier=None, fixed_reload_resolver=None):
        if not callable(authorize) or max_tickets < 1 or ticket_ttl <= 0:
            raise ValueError('trusted_authorization_and_limits_required')
        if host_authorization_verifier is not None and not isinstance(host_authorization_verifier, HostGrantVerifier):
            raise ValueError('trusted_host_authorization_verifier_required')
        if fixed_reload_resolver is not None and not callable(fixed_reload_resolver):
            raise ValueError('trusted_fixed_reload_resolver_required')
        self._fixed_reload_resolver = fixed_reload_resolver
        self._host_authorization_verifier = host_authorization_verifier
        self._registrations = {}
        for registration in registrations:
            if (not isinstance(registration, PythonRegistration)
                    or type(registration.supports_host_authorization) is not bool
                    or not registration.registration_id or not callable(registration.factory)
                    or registration.registration_id in self._registrations):
                raise ValueError('invalid_python_registration')
            if registration.committed_candidate is not None and not callable(registration.committed_candidate):
                raise ValueError('invalid_committed_candidate_supplier')
            if type(registration.host_controls) is not tuple:
                raise ValueError('invalid_host_control_declaration')
            if registration.host_controls:
                try:
                    actions=dict(registration.host_controls)
                except (ValueError,TypeError):
                    raise ValueError('invalid_host_control_declaration') from None
                parsed=parse_host_controls({'hosting':{'host_control':{'schema_version':1,'actions':actions}}})
                if len(parsed)!=len(registration.host_controls):raise ValueError('invalid_host_control_declaration')
            from .result_transport import declared_result_bytes
            declared_result_bytes({'hosting':{'execution':{'max_result_bytes':registration.max_result_bytes}}})
            budget = registration.execution_timeout_s
            if budget is not None and (isinstance(budget, bool) or not isinstance(budget, (int, float))
                    or not math.isfinite(budget) or not 0 < budget <= 300):
                raise ValueError('invalid_python_execution_timeout')
            if registration.action_timeouts is not None:
                from .execution_scope import declared_action_timeouts
                if type(registration.action_timeouts) is not tuple or type(registration.execution_actions) is not frozenset:
                    raise ValueError('invalid_action_timeouts')
                limits=dict(registration.action_timeouts)
                if len(limits)!=len(registration.action_timeouts):raise ValueError('invalid_action_timeouts')
                declaration={'mode':'process','action_timeouts':limits}
                if registration.default_action is not None:declaration['default_action']=registration.default_action
                declared_action_timeouts({'actions':list(registration.execution_actions),'hosting':{'execution':declaration}})
            elif registration.default_action is not None:raise ValueError('invalid_default_action')
            source = (validate_source_snapshot(registration.source_snapshot)
                      if registration.source_snapshot is not None else None)
            if source is not None and source['plugin_id'] != registration.registration_id:
                raise ValueError('registration_source_mismatch')
            self._registrations[registration.registration_id] = replace(registration, source_snapshot=source)
        self._service_owners,self._service_interfaces=self._service_index(self._registrations)
        self._authorize = authorize
        self._instances = {}
        self._tickets = {}
        self._closed_execution = OrderedDict()
        self._condition = threading.Condition(threading.RLock())
        self._catalog_staged = {}
        self._catalog_staged_services = None
        self._catalog_commit = None
        self._localization_publications = {}
        self._max_tickets = max_tickets
        self._ticket_ttl = ticket_ttl

    @staticmethod
    def _service_index(registrations):
        from .public_services import ServiceDescriptor
        owners={};interfaces={}
        for registration in registrations.values():
            if (type(registration.provided_services) is not tuple or type(registration.required_services) is not tuple
                    or any(not isinstance(row,str) for row in registration.required_services)):
                raise ValueError('invalid_provider_registration')
            for descriptor in registration.provided_services:
                if (type(descriptor) is not ServiceDescriptor or descriptor.kind!='platform'
                        or descriptor.key in owners or descriptor.interface in interfaces):
                    raise ValueError('duplicate_or_invalid_provider_registration')
                owners[descriptor.key]=registration.registration_id
                interfaces[descriptor.interface]=descriptor.key
        return owners,interfaces

    def _registration(self, registration_id):
        try:
            return self._registrations[registration_id]
        except KeyError:
            raise ValueError('unknown_python_registration') from None

    def preflight(self, *, registrations, phase, binding, candidates, target_registrations=None):
        """Bound private reload candidate; no independent candidate registry."""
        if phase=='catalog_commit':
            command=self._catalog_commit
            if not command or registrations!=command[0] or binding!=command[1] or candidates!={} or target_registrations is not None:
                raise ValueError('invalid_reload_candidate')
            command[2]()
            return {'staged':True}
        if (phase not in {'inspect','stage','discard'} or not isinstance(registrations,list)
                or any(not isinstance(i,str) for i in registrations) or len(registrations)!=len(set(registrations))
                or type(target_registrations) is not list
                or any(not isinstance(i,str) for i in target_registrations)
                or len(target_registrations)!=len(set(target_registrations))
                or not set(target_registrations)<=set(registrations)
                or not isinstance(candidates,dict) or not isinstance(binding,dict)
                or set(binding)!={'preview_id','owner','runtime_id','revision','expires'}
                or any(not isinstance(binding[k],str) or not binding[k] or len(binding[k])>128
                       for k in ('preview_id','owner','runtime_id','revision'))
                or type(binding['expires']) is not int):
            raise ValueError('invalid_reload_candidate')
        if phase!='discard' and not time.time()*1000<binding['expires']<=time.time()*1000+61000:
            raise ValueError('reload_candidate_expired')
        from .process_transport import ProcessPlugin, prepare_fixed_reload, prepare_current_fixed_reload
        from .ui_assets import is_nonexecuting_publication
        with self._condition:
            if phase=='discard':
                for key in registrations:
                    row=self._registration(key)
                    if row.pending_reload and row.pending_reload['binding']==binding:
                        self._registrations[key]=replace(row,pending_reload=None)
                return {'discarded':True}
            selected=[]
            for key in registrations:
                row=self._registration(key)
                instance=self._instances.get(key)
                if instance is not None:
                    if instance.starting or instance.disposing or not instance.active:
                        raise ValueError('python_instance_not_ready')
                    service=instance.service
                    generation=instance.instance_id
                elif row.reload_context is not None:
                    # Last trusted context survives a failed start; constructing
                    # its process adapter does not import/start business code.
                    service=None if is_nonexecuting_publication(row.approved_manifest) else ProcessPlugin(row.reload_context)
                    generation=row.reload_instance_id
                else:continue
                if isinstance(service,ProcessPlugin) or is_nonexecuting_publication(row.approved_manifest):
                    if row.pending_reload and row.pending_reload['binding']!=binding:
                        raise ValueError('reload_candidate_busy')
                    selected.append((key,row,instance,service,generation))
        prepared={}
        for key,row,instance,service,generation in selected:
            ui_only=is_nonexecuting_publication(row.approved_manifest)
            if key in target_registrations:
                prepared[key]=(prepare_fixed_reload(row.reload_context,binding,row.source_snapshot,generation,ui_only=True)
                    if ui_only else service.prepare_reload_candidate(binding,row.source_snapshot,generation))
            else:
                if self._fixed_reload_resolver is None:raise ValueError('reload_candidate_invalid')
                current=self._fixed_reload_resolver(key)
                context=row.reload_context if ui_only else service.context
                prepared[key]=prepare_current_fixed_reload(context,current,binding,row.source_snapshot,generation,ui_only=ui_only)
        checked={key:plan['receipt'] for key,plan in prepared.items()}
        if phase=='stage' and checked!=candidates:
            raise ValueError('reload_candidate_changed')
        with self._condition:
            if any(self._instances.get(key) is not instance or (instance is not None and not instance.active)
                   or self._registrations[key] is not row for key,row,instance,service,generation in selected):
                raise ValueError('python_instance_changed')
            if phase=='stage':
                for key,row,instance,service,generation in selected:
                    self._registrations[key]=replace(row,pending_reload=prepared[key])
        return {'checked':checked}

    def stage_catalog(self, registrations, candidates, generations, *, approved_pending=None):
        """Called only by the trusted runtime after complete catalog verification.

        Existing instances retain their original policy until Cordis disposes
        them. Only the following native register consumes the new registration.
        """
        validated=CordisPythonExecutor(registrations,authorize=self._authorize,
            host_authorization_verifier=self._host_authorization_verifier)._registrations
        with self._condition:
            if self._catalog_staged_services is not None:raise ValueError("reload_candidate_busy")
            indexes=self._service_index({**self._registrations,**validated})
            for key in validated:
                old=self._registrations.get(key)
                instance=self._instances.get(key)
                if (instance.instance_id if instance else None)!=generations.get(key):
                    raise ValueError('runtime_changed_since_preview')
                if old and (old.pending_reload or old.pending_registration):
                    proof=approved_pending.get(key) if type(approved_pending) is dict else None
                    # Only the runtime's exact durable inactive package may be
                    # replaced; an ordinary/fresh staged reload stays busy.
                    if (type(proof) is not tuple or len(proof)!=2 or old is not proof[0]
                            or old.pending_registration is not None or instance is not None
                            or generations.get(key) is not None or old.pending_reload!=proof[1]
                            or candidates.get(key) is None):
                        raise ValueError('reload_candidate_busy')
                if instance and (instance.starting or instance.disposing or instance.in_flight or instance.transport_pending):
                    raise ValueError('in_flight_requests')
            self._catalog_staged={key:self._registrations.get(key) for key in validated}
            self._catalog_staged_services=(self._service_owners,self._service_interfaces)
            self._service_owners,self._service_interfaces=indexes
            for key,new in validated.items():
                old=self._registrations.get(key,new)
                self._registrations[key]=replace(old,pending_registration=new,pending_reload=candidates.get(key))

    def finish_catalog(self, registrations, *, committed, withdrawn=()):
        with self._condition:
            for key in registrations:
                old=self._registrations.get(key)
                if old and old.pending_registration is not None:
                    if committed:
                        # Disabled/user-deleted entries still receive the approved
                        # policy and fixed package for their next native enable.
                        self._registrations[key]=replace(old.pending_registration,
                            pending_reload=old.pending_reload,pending_registration=None)
                    elif self._catalog_staged.get(key) is None:
                        self._registrations.pop(key,None)
                    else:self._registrations[key]=self._catalog_staged[key]
            self._catalog_staged={}
            if committed and withdrawn:
                for key in withdrawn:
                    self._registrations.pop(key,None)
                self._service_owners,self._service_interfaces=self._service_index(self._registrations)
            if not committed and self._catalog_staged_services is not None:
                self._service_owners,self._service_interfaces=self._catalog_staged_services
            self._catalog_staged_services=None

    def register(self, *, registration_id, instance_id):
        """Reserve one generation under the lock; run its lifecycle outside it."""
        if not isinstance(instance_id, str) or not instance_id:
            raise ValueError('instance_id_required')
        with self._condition:
            registration = self._registration(registration_id)
            reserved_registration = registration
            existing = self._instances.get(registration_id)
            if existing is not None:
                if existing.instance_id == instance_id:
                    while existing.starting:
                        if existing.lifecycle_thread==threading.get_ident():raise RuntimeError('python_lifecycle_reentry')
                        self._condition.wait()
                    if self._instances.get(registration_id) is existing and existing.active and not existing.draining_reason:
                        return {'registered': True, 'instance_id': instance_id}
                raise RuntimeError('python_instance_busy')
            from .ui_assets import is_nonexecuting_publication
            candidate=registration.pending_reload
            replacement=registration.pending_registration
            if replacement is not None:
                registration=replace(replacement,pending_reload=candidate,pending_registration=None)
            ui_only=is_nonexecuting_publication(registration.approved_manifest)
            if candidate is not None:
                expected=(candidate['source'] if replacement is not None else registration.source_snapshot)
                if candidate['receipt'].get('target_manifest_sha256',candidate['receipt']['old_manifest_sha256'])!=expected['manifest_sha256']:
                    raise ValueError('reload_candidate_expired')
                registration=replace(registration,pending_reload=None)
            instance = _Instance(instance_id, None, active=False, starting=True,lifecycle_thread=threading.get_ident())
            instance.provider_bindings={key:(owner_id,owner,owner.authorization_generation)
                for key,owner_id in self._service_owners.items()
                if (owner:=self._instances.get(owner_id)) is not None and self._service_live(owner)}
            self._instances[registration_id] = instance
            self._closed_execution.pop((registration_id, instance_id), None)
        try:
            # A failed admitted generation must use the same physical cleanup
            # receipt as every other initialization failure, even before factory.
            with self._condition:
                if not self._service_dependencies_ready(registration,instance):
                    raise RuntimeError('provider_dependency_unavailable')
                if self._registrations.get(registration_id) is not reserved_registration:
                    raise ValueError('reload_candidate_changed')
                # Consume the exact staged candidate only when dependencies
                # admitted this generation and its factory is about to run.
                self._registrations[registration_id]=registration
            if candidate is None and registration.committed_candidate is not None:
                # A normal enable is not a source update. Resolve the current
                # durable fixed package without manufacturing a reload binding.
                candidate=registration.committed_candidate()
                if candidate is not None and (not isinstance(candidate,dict)
                        or validate_source_snapshot(candidate.get('source'))!=registration.source_snapshot):
                    raise ValueError('committed_candidate_source_mismatch')
                with self._condition:
                    if (self._registrations.get(registration_id) is not registration
                            or self._instances.get(registration_id) is not instance):
                        raise ValueError('reload_candidate_changed')
            begin=getattr(registration.activation_preflight,"begin",None)
            if begin is not None:begin(registration_id)
            service = registration.factory()
            instance.service = service
            observer = getattr(service, 'observe_provider_idle', None)
            if callable(observer):observer(lambda:self._provider_finished(registration_id, instance))
            from .process_transport import ProcessPlugin
            if isinstance(service,ProcessPlugin):
                service.context=replace(service.context,manifest=self.effective_manifest(
                    registration_id,service.context.manifest,source=registration.source_snapshot))
                with self._condition:
                    if self._instances.get(registration_id) is not instance:raise RuntimeError('python_instance_mismatch')
                    registration=replace(registration,reload_context=service.context,reload_instance_id=instance_id)
                    self._registrations[registration_id]=registration
            if candidate is not None:
                from .process_transport import ProcessPlugin
                if not isinstance(service,ProcessPlugin) and not ui_only:raise ValueError('reload_candidate_process_required')
                if isinstance(service,ProcessPlugin):service._reload_candidate=candidate
            if registration.supports_host_authorization:
                check_host_authorization_signature(service)
            if registration.host_controls:
                check_host_control_signature(service)
            if isinstance(service,ProcessPlugin) and getattr(service,'_reload_candidate',None) is None:
                service._reload_candidate=service.prepare_start_candidate()
            if registration.activation_preflight is not None:
                if not callable(registration.activation_preflight):raise ValueError('activation_preflight_required')
                if not isinstance(service,ProcessPlugin):raise ValueError('activation_preflight_process_required')
                fixed_candidate=service._reload_candidate
                registration.activation_preflight(fixed_candidate['manifest'],
                    __import__('pathlib').Path(fixed_candidate['fixed']['directory']),fixed_candidate['fixed']['digest'])
            service.start()
            if registration.service_exports is not None:
                if not isinstance(service,ProcessPlugin):raise ValueError('fixed_process_provider_required')
                exports=registration.service_exports(service)
                if (not isinstance(exports,dict) or set(exports)!={row.key for row in registration.provided_services}
                        or any(value is None for value in exports.values())):
                    raise ValueError('invalid_service_factory_exports')
                service.exports=exports
            from .process_transport import ProcessPlugin
            actual=(service.loaded_source_snapshot() if isinstance(service,ProcessPlugin)
                    else candidate['source'] if ui_only and candidate is not None else registration.source_snapshot)
            if ui_only:instance.ui_candidate=deepcopy(candidate)
            actual=validate_source_snapshot(actual) if actual is not None else None
            if candidate is not None and actual!=candidate['source']:
                raise RuntimeError('reload_candidate_receipt_mismatch')
            if (registration.supports_host_authorization or registration.host_controls) and self._host_authorization_verifier is not None:
                self._host_authorization_verifier._activate(
                    registration_id, instance_id, instance.authorization_generation)
        except BaseException as initialization_error:
            failed=getattr(registration.activation_preflight,"failed",None)
            if failed is not None:failed(registration_id,initialization_error)
            with self._condition:
                instance.initialization_failed = True
                for resource in tuple(instance.service_resources.values()):self._cancel_service_resource_locked(resource)
            reasons={'background_environment_corrupt','dependency_environment_failed','runtime_version_incompatible',
                'process_artifact_root_required','worker_start_failed','worker_artifact_mismatch',
                'progress_version_incompatible','process_cleanup_pending','explicit_recovery_required',
                'service_not_ready','service_port_occupied','process_start_failed','request_timeout',
                'request_cancelled','invalid_process_spec','invalid_process_limits','invalid_local_health_url'}
            classes={'ValueError','RuntimeError','PermissionError','ProcessError','TypeError','OSError','TimeoutError'}
            kind=type(initialization_error).__name__
            reason=str(initialization_error) if kind in classes else 'unknown'
            logging.getLogger(__name__).warning('python_registration_failed registration_id=%s class=%s reason=%s',
                registration_id,kind if kind in classes else 'unknown',reason if reason in reasons else 'unknown')
            # Preserve an actionable source location/errno without exception text or locals.
            tb=initialization_error.__traceback__
            while tb is not None and tb.tb_next is not None:tb=tb.tb_next
            if tb is not None:
                logging.getLogger(__name__).warning('python_registration_location registration_id=%s file=%s line=%s errno=%s',
                    registration_id,Path(tb.tb_frame.f_code.co_filename).name,tb.tb_lineno,
                    initialization_error.errno if isinstance(initialization_error,OSError) else None)
            try:
                if instance.service is not None:
                    instance.service.close()
            except BaseException as cleanup_error:
                with self._condition:
                    instance.disposal_failed = True
                raise initialization_error from cleanup_error
            else:
                with self._condition:
                    if self._instances.get(registration_id) is instance:
                        activity = getattr(instance.service, 'provider_activity', None)
                        if instance.in_flight or instance.transport_pending or instance.service_resources or callable(activity) and activity():
                            instance.draining_reason = instance.draining_reason or 'provider_cleanup_pending'
                        else:
                            facts=self._execution_facts(instance)
                            facts['_initialization_failed']=True
                            self._remember_closed_locked(registration_id, instance, facts)
                            del self._instances[registration_id]
            finally:
                with self._condition:
                    instance.starting = False
                    instance.lifecycle_thread = None
                    self._condition.notify_all()
            raise
        with self._condition:
            if self._instances.get(registration_id) is not instance:
                raise RuntimeError('python_instance_mismatch')
            self._registrations[registration_id]=replace(registration,source_snapshot=deepcopy(actual))
            instance.source_snapshot = deepcopy(actual)
            instance.active = True
            instance.starting = False
            instance.lifecycle_thread = None
            if registration_id not in self._catalog_staged:
                fixed_candidate=(getattr(service,'_reload_candidate',None) if isinstance(service,ProcessPlugin) else candidate)
                previous=self._localization_publications.get(registration_id)
                if fixed_candidate is not None and previous is not None:
                    if (previous['fixed']==fixed_candidate['fixed'] and previous['source']==fixed_candidate['source']):
                        self.publish_localization_candidates({registration_id:fixed_candidate})
                    else:self._localization_publications.pop(registration_id,None)
            self._condition.notify_all()
        return {'registered': True, 'instance_id': instance_id}

    def dispose(self, *, registration_id, instance_id):
        """Drain only this generation; slow physical close cannot lock peers."""
        def confirmed():
            # Physical close may have completed while registering or draining.
            if (registration_id, instance_id) in self._closed_execution:
                return {'disposed': True, 'instance_id': instance_id}
            return {'disposed': False}

        with self._condition:
            instance = self._instances.get(registration_id)
            if instance is None or instance.instance_id != instance_id:
                return confirmed()
            while instance.starting or instance.disposing:
                if instance.lifecycle_thread==threading.get_ident():raise RuntimeError('python_lifecycle_reentry')
                self._condition.wait()
                if self._instances.get(registration_id) is not instance:
                    return confirmed()
            instance.disposing = True
            instance.lifecycle_thread = threading.get_ident()
            instance.active = False
            if self._host_authorization_verifier is not None:
                self._host_authorization_verifier._deactivate(registration_id, instance.authorization_generation)
            for resource in tuple(instance.service_resources.values()):self._cancel_service_resource_locked(resource)
            for event in instance.service_cancels.values():
                setter=getattr(event,"set",None)
                if callable(setter):setter()
            for ticket, request in list(self._tickets.items()):
                if request.registration_id == registration_id:
                    request.cancel_event.set()
                    if not request.started and ticket not in instance.transport_pending:
                        del self._tickets[ticket]
            if instance.service_threads.get(threading.get_ident()):
                instance.draining_reason=instance.draining_reason or 'provider_cleanup_pending'
                instance.disposing=False
                instance.lifecycle_thread=None
                self._condition.notify_all()
                return {'disposed':False,'instance_id':instance_id,'reason':'provider_cleanup_pending'}
            cleanup_deadline = time.monotonic() + 5
            while instance.in_flight or instance.service_resources:
                remaining = cleanup_deadline - time.monotonic()
                if remaining <= 0:
                    instance.draining_reason = instance.draining_reason or 'python_instance_draining'
                    instance.disposing = False
                    instance.lifecycle_thread = None
                    self._condition.notify_all()
                    return {'disposed': False, 'instance_id': instance_id, 'reason': 'python_instance_draining'}
                self._condition.wait(remaining)
            if instance.transport_pending:
                instance.disposing = False
                instance.lifecycle_thread = None
                self._condition.notify_all()
                return {'disposed': False, 'instance_id': instance_id, 'reason': 'python_instance_draining'}
        try:
            instance.service.close()
            activity = getattr(instance.service, 'provider_activity', None)
            if callable(activity) and activity():
                with self._condition:
                    instance.draining_reason = instance.draining_reason or 'provider_cleanup_pending'
                return {'disposed': False, 'instance_id': instance_id, 'reason': 'provider_cleanup_pending'}
        except BaseException:
            with self._condition:
                instance.disposal_failed = True
            raise
        else:
            facts = self._execution_facts(instance)
            with self._condition:
                if self._instances.get(registration_id) is instance:
                    self._remember_closed_locked(registration_id, instance, facts)
                    del self._instances[registration_id]
        finally:
            with self._condition:
                instance.disposing = False
                instance.lifecycle_thread = None
                self._condition.notify_all()
        return {'disposed': True, 'instance_id': instance_id}

    @staticmethod
    def _service_live(instance, *, initializing=False):
        return bool(instance and (instance.active or initializing and instance.starting)
            and not instance.disposing and not instance.draining_reason and not instance.initialization_failed)

    def manages_service(self,key):return key in self._service_owners

    def service_keys(self):return tuple(self._service_owners)

    def service_consumer(self,registration_id):
        with self._condition:
            instance=self._instances.get(registration_id)
            if not self._service_live(instance,initializing=True):raise RuntimeError('consumer_generation_expired')
            return (registration_id,instance,instance.authorization_generation)

    def service_binding_facts(self,key,consumer=None):
        with self._condition:
            owner_id=self._service_owners.get(key)
            if owner_id is None:return None
            if isinstance(consumer,str):consumer=self.service_consumer(consumer)
            binding=consumer[1].provider_bindings.get(key) if consumer is not None else None
            owner=binding[1] if binding is not None else self._instances.get(owner_id)
            return {'source':'cordis_python_registration','provider_registration_id':owner_id,
                'provider_instance_id':owner.instance_id if owner else None,
                'consumer_instance_id':consumer[1].instance_id if consumer is not None else None}

    def service_reference(self,key,consumer=None):
        from .public_services import _ServiceReference
        with self._condition:
            if isinstance(consumer,str):consumer=self.service_consumer(consumer)
            if consumer is not None:
                self._check_service_consumer(consumer)
                provider=consumer[1].provider_bindings.get(key)
            else:
                owner_id=self._service_owners[key]
                owner=self._instances.get(owner_id)
                provider=(owner_id,owner,owner.authorization_generation) if self._service_live(owner) else None
            if provider is None:raise KeyError(key)
            binding=(key,provider,consumer)
            self._check_service_binding(binding)
            return _ServiceReference(self,binding)

    def _check_service_consumer(self,consumer):
        key,instance,generation=consumer
        if (self._instances.get(key) is not instance or instance.authorization_generation is not generation
                or not self._service_live(instance,initializing=True)):
            raise RuntimeError('consumer_generation_expired')

    def _check_service_binding(self,binding):
        key,(owner_id,owner,generation),consumer=binding
        if (self._instances.get(owner_id) is not owner or owner.authorization_generation is not generation
                or not self._service_live(owner)):
            raise RuntimeError('provider_generation_expired')
        if consumer is not None:self._check_service_consumer(consumer)

    def _service_dependencies_ready(self,registration,instance):
        if instance is None:return not registration.required_services
        for interface in registration.required_services:
            key=self._service_interfaces.get(interface)
            provider=instance.provider_bindings.get(key)
            if provider is None:return False
            try:self._check_service_binding((key,provider,None))
            except RuntimeError:return False
        return True

    @contextmanager
    def _service_lease(self,binding,cancel_event=None):
        from .execution_scope import require_execution_active,execution_scope
        require_execution_active()
        owned_cancel=threading.Event()
        with self._condition:
            self._check_service_binding(binding)
            _,(_,owner,_),consumer=binding
            instances=[owner]
            if consumer is not None and consumer[1] is not owner:instances.append(consumer[1])
            thread=threading.get_ident()
            cancel_token=object()
            for instance in instances:
                instance.in_flight+=1
                instance.service_threads[thread]=instance.service_threads.get(thread,0)+1
                instance.service_cancels[cancel_token]=owned_cancel
                if cancel_event is not None:instance.service_cancels[(cancel_token,"caller")]=cancel_event
        try:
            from .public_services import _service_binding_scope
            with execution_scope(cancel_event=owned_cancel),execution_scope(cancel_event=cancel_event),_service_binding_scope(self,binding):
                try:yield
                except Exception as exc:
                    from .process_transport import _InterruptedProcessResult
                    if type(exc) is _InterruptedProcessResult and exc.interruption is not None:
                        # A settled direct-owner interruption is not permission to
                        # recover a provider/consumer generation revoked in flight.
                        with self._condition:self._check_service_interruption(binding,exc)
                    raise
                with self._condition:self._check_service_binding(binding)
                require_execution_active()
        finally:
            with self._condition:
                for instance in instances:
                    instance.in_flight-=1
                    instance.service_cancels.pop(cancel_token,None)
                    instance.service_cancels.pop((cancel_token,"caller"),None)
                    count=instance.service_threads[thread]-1
                    if count:instance.service_threads[thread]=count
                    else:del instance.service_threads[thread]
                    self._maybe_resume_locked(instance)
                self._condition.notify_all()

    def _check_service_interruption(self,binding,exc):
        key,provider,consumer=binding
        self._check_service_binding((key,provider,None))
        if consumer is None:return
        registration_id,instance,generation=consumer
        if not instance.draining_reason:
            self._check_service_consumer(consumer)
            return
        from .host_authorization import _current_invocation
        request=_current_invocation.get()
        # Native temporarily quarantines a stopped invocation while its
        # providers finish. This permits only its empty interruption receipt,
        # never a new call, a successful result or an early quarantine release.
        expected_reason=('native_timeout' if exc.interruption=='request_timeout' else 'request_cancelled')
        if (instance.draining_reason!=expected_reason
                or self._instances.get(registration_id) is not instance
                or instance.authorization_generation is not generation
                or not instance.active or instance.disposing or instance.disposal_waiting
                or instance.disposal_failed or instance.initialization_failed
                or exc.service is not provider[1].service or exc.handle is not exc.service.handle
                or not isinstance(request,_Invocation) or not request.started
                or request.registration_id!=registration_id or request.instance_id!=instance.instance_id
                or not request.cancel_event.is_set()
                or not any(self._tickets.get(ticket) is request for ticket in instance.transport_pending)):
            raise RuntimeError('consumer_generation_expired')

    def retain_service_resource(self,binding,on_cancel,*,background_lifetime=None):
        from .public_services import _ServiceResource,current_service_binding,_ServiceBinding
        current=current_service_binding()
        if (not callable(on_cancel) or current is None
                or not current.same_binding(_ServiceBinding(self,binding))):
            raise RuntimeError('resource_binding_mismatch')
        if background_lifetime is not None:
            from .execution_scope import require_execution_active
            if type(background_lifetime) is not tuple or len(background_lifetime)!=2:
                raise ValueError('invalid_background_resource_limits')
            deadline,cancel_event=background_lifetime
            now=time.monotonic()
            if (type(deadline) not in (int,float) or not math.isfinite(deadline)
                    or deadline-now>86400 or not isinstance(cancel_event,threading.Event)):
                raise ValueError('invalid_background_resource_limits')
            require_execution_active()
            if deadline<=now or cancel_event.is_set():raise RuntimeError('resource_lease_expired')
        resource=_ServiceResource(self,binding,on_cancel,background_lifetime=background_lifetime)
        with self._condition:
            self._check_service_binding(binding)
            existing={id(value) for instance in self._instances.values() for value in instance.service_resources.values()}
            if len(existing)>=self._max_tickets:raise RuntimeError('service_resource_capacity')
            _,(_,owner,_),consumer=binding
            instances=[owner]
            if consumer is not None and consumer[1] is not owner:instances.append(consumer[1])
            for instance in instances:instance.service_resources[id(resource)]=resource
            if math.isfinite(resource._deadline):
                resource._timer=threading.Timer(max(0,resource._deadline-time.monotonic()),self._expire_service_resource,args=(resource,))
                resource._timer.daemon=True;resource._timer.start()
        return resource

    def check_service_resource(self,resource,binding):
        from .public_services import current_service_binding,_ServiceBinding
        from .execution_scope import require_execution_active
        with self._condition:
            if resource._released or resource._cancelling:raise RuntimeError('resource_lease_expired')
            current=current_service_binding()
            original=_ServiceBinding(self,resource._binding)
            if (type(binding) is not _ServiceBinding or current is None
                    or not current.same_binding(binding) or not original.same_binding(current)):
                raise RuntimeError('resource_binding_mismatch')
            expired=(resource._cancelled.is_set() or time.monotonic()>=resource._deadline
                or resource._parent_cancel is not None and resource._parent_cancel.is_set())
            try:self._check_service_binding(resource._binding)
            except RuntimeError:expired=True
            if expired:
                self._cancel_service_resource_locked(resource)
                raise RuntimeError('resource_lease_expired')
        require_execution_active()

    def release_service_resource(self,resource):
        with self._condition:
            if resource._released:return
            resource._released=True
            if resource._timer is not None:resource._timer.cancel()
            _,(_,owner,_),consumer=resource._binding
            instances=[owner]
            if consumer is not None and consumer[1] is not owner:instances.append(consumer[1])
            for instance in instances:instance.service_resources.pop(id(resource),None)
            self._condition.notify_all()

    def _expire_service_resource(self,resource):
        with self._condition:self._cancel_service_resource_locked(resource)

    def _cancel_service_resource_locked(self,resource):
        if resource._released or resource._cancelling:return
        resource._cancelling=True;resource._cancelled.set()
        def cleanup():
            # Cleanup uses only the already-owned finite resource. It must not
            # inherit the cancelled invocation scope or acquire new authority.
            try:Context().run(resource._on_cancel,resource)
            except BaseException:
                with self._condition:
                    resource._cleanup_failed=True
                    self._condition.notify_all()
        threading.Thread(target=cleanup,name='cordis-resource-close',daemon=True).start()

    @staticmethod
    def _service_target(binding,path):
        key,(_,owner,_),_=binding
        value=owner.service.exports[key]
        for kind,name in path:value=getattr(value,name) if kind=='attr' else value[name]
        return value

    def service_member(self,binding,path):
        from .public_services import _ServiceReference
        with self._service_lease(binding):
            value=self._service_target(binding,path)
            if callable(value):
                def call(*args,**kwargs):
                    with self._service_lease(binding,kwargs.get("cancel_event")):return self._service_target(binding,path)(*args,**kwargs)
                return call
            if value is None or type(value) in (str,int,float,bool,bytes):return value
            return _ServiceReference(self,binding,path)

    def service_call(self,binding,path,args,kwargs):
        with self._service_lease(binding,kwargs.get('cancel_event')):
            return self._service_target(binding,path)(*args,**kwargs)

    def service_get(self,binding,path,args,kwargs):
        from collections.abc import Mapping
        with self._service_lease(binding,kwargs.get('cancel_event')):
            target=self._service_target(binding,path)
            if not isinstance(target,Mapping):return target.get(*args,**kwargs)
            value=target.get(*args,**kwargs)
            key=args[0] if args else kwargs.get('key')
            return self.service_member(binding,(*path,('key',key))) if key in target else value

    def service_truth(self,binding,path):
        with self._service_lease(binding):return bool(self._service_target(binding,path))

    def service_keys_for(self,binding,path):
        with self._service_lease(binding):return tuple(self._service_target(binding,path))

    def _remember_closed_locked(self, registration_id, instance, facts):
        # Presence proves service.close really returned and the generation was
        # removed. In-process worker_exited remains unknown, never fabricated.
        self._closed_execution[(registration_id, instance.instance_id)] = facts
        while len(self._closed_execution) > 128:self._closed_execution.popitem(last=False)

    def _check(self, registration, principal, operation, *, request=None, phase=None):
        if not isinstance(principal, Principal):
            raise PermissionError('trusted_principal_required')
        require_principal(principal, registration.required_permissions)
        if operation not in registration.operations:
            raise ValueError('operation_not_declared')
        account = self._authorize(principal, registration.registration_id, operation)
        manifest = registration.approved_manifest
        if request is not None and manifest is not None and (
                "business_service" in manifest.metadata or manifest.plugin_dir.parent.name == ".dsh-market-imports"):
            checker = getattr(self._authorize, "business_request", None)
            if not callable(checker):
                raise PermissionError("business_authority_unavailable")
            if request.source_snapshot != manifest_source_snapshot(manifest.metadata):
                raise PermissionError("business_execution_version_changed")
            checker(manifest, account, operation, request.payload, phase)

    @staticmethod
    def _execution_facts(instance):
        from .process_transport import ProcessPlugin
        facts = {'instance_id': instance.instance_id if instance else None,
                 'loaded_artifact_digest': None, 'worker_exited': None,
                 'in_flight': instance.in_flight if instance else None}
        if instance is not None and instance.initialization_failed:
            facts['_initialization_failed']=True
        if instance is not None and isinstance(instance.service, ProcessPlugin):
            facts.update(instance.service.execution_snapshot())
        return facts

    def describe_call(self, registration_id, operation, principal, *, expected_instance_id=None,
                      include_execution=False):
        """Reuse current authorization without tickets, factory calls or probes."""
        require_principal(principal)
        if type(include_execution) is not bool:
            raise ValueError('invalid_execution_selection')
        if expected_instance_id is not None and (not isinstance(expected_instance_id, str)
                or not expected_instance_id or len(expected_instance_id) > 200):
            raise ValueError('invalid_expected_instance_id')
        registration = self._registration(registration_id)
        try:
            self._check(registration, principal, operation)
            permission = 'allowed'
        except PermissionError:
            permission = 'denied'
        except ValueError as error:
            if str(error) != 'operation_not_declared':
                raise
            permission = 'unsupported'
        with self._condition:
            instance = self._instances.get(registration_id)
            active = bool(instance and instance.active and not instance.disposing and not instance.draining_reason)
            facts = None
            if permission == 'allowed' and (include_execution or expected_instance_id is not None):
                if expected_instance_id is not None and (instance is None or instance.instance_id != expected_instance_id):
                    facts = self._closed_execution.get((registration_id, expected_instance_id))
                    if facts is None:
                        raise ValueError('python_instance_mismatch')
                    active = False
                else:
                    facts = self._execution_facts(instance)
            result = {'runtime': {'status': 'ACTIVE' if active else 'INACTIVE'},
                      'permission': {'status': permission},
                      'health': {'status': 'unchecked', 'reason': 'business_health_not_checked'}}
            if include_execution:
                result['execution'] = deepcopy({key:value for key,value in facts.items() if not key.startswith('_')} if facts is not None else None)
            return result

    def _authorization_target_locked(self, registration, instance, generation, *, check_draining=True):
        if (self._registrations.get(registration.registration_id) is not registration
                or self._instances.get(registration.registration_id) is not instance
                or instance.authorization_generation is not generation):
            raise RuntimeError('python_instance_mismatch')
        if not instance.active or instance.disposing or (check_draining and instance.draining_reason):
            raise RuntimeError('python_instance_draining' if instance.disposing or instance.draining_reason
                               else 'python_instance_inactive')

    @staticmethod
    def _binding_live(binding, *, cancellation_terminal=False):
        if binding is None:return
        if (not binding.generation_current(binding.registration_id,binding.instance_id,binding.generation)
                or binding.clock()>=binding.deadline
                or (not cancellation_terminal and binding.cancel_event.is_set())):
            raise PermissionError('host_authorization_expired_or_cancelled')

    def prepare_call(self, registration_id, operation, payload, principal,
                     config=None, cancel_event=None, *, call_id=None, attempt=1, usage_kind=None,
                     expected_instance_id=None, host_grant=None, _cleanup=None, _cleanup_host=None):
        """Reserve this generation, authorize outside the condition, then publish."""
        require_non_control_context()
        if not isinstance(payload, dict) or {'tenant_id', 'account_id', 'principal', 'permissions'} & payload.keys():
            raise ValueError('invalid_payload_or_request_identity')
        with self._condition:
            registration = self._registration(registration_id)
            require_principal(principal, registration.required_permissions)
            if operation not in registration.operations:raise ValueError('operation_not_declared')
            instance = self._instances.get(registration_id)
            if instance is None or not instance.active or instance.disposing or instance.draining_reason:
                raise RuntimeError('python_instance_draining' if instance and (instance.disposing or instance.draining_reason) else 'python_instance_inactive')
            if not self._service_dependencies_ready(registration,instance):raise RuntimeError("provider_dependency_unavailable")
            if expected_instance_id is not None and (not isinstance(expected_instance_id, str)
                    or not expected_instance_id or instance.instance_id != expected_instance_id):
                raise ValueError('python_instance_mismatch')
            from .execution_scope import select_action_timeout,current_execution_deadline,execution_scope
            budget=select_action_timeout(registration.execution_timeout_s,registration.execution_actions,
                registration.action_timeouts,registration.default_action,operation,payload)
            now=time.monotonic()
            authorization_deadline=current_execution_deadline()
            deadline=math.inf
            context=copy_context()
            if registration.action_timeouts is not None and operation in {'query','invoke'}:
                deadline=min(authorization_deadline,math.inf if budget is None else now+budget)
                with execution_scope(deadline=None if math.isinf(deadline) else deadline,cancel_event=cancel_event):
                    context=copy_context()
            for key, old in list(self._tickets.items()):
                if not old.started and old.expires_at<=now:del self._tickets[key]
            if len(self._tickets)>=self._max_tickets:raise RuntimeError('python_invocation_capacity')
            kind,logical_id,attempt=observation(usage_kind,call_id,attempt)
            if host_grant is not None and (not registration.supports_host_authorization
                    or self._host_authorization_verifier is None):
                raise PermissionError('host_authorization_unsupported')
            ticket=secrets.token_urlsafe(32)
            request=_Invocation(registration_id,instance.instance_id,operation,
                json.loads(json.dumps(payload,allow_nan=False)),principal,
                json.loads(json.dumps(config,allow_nan=False)) if config is not None else None,
                cancel_event if cancel_event is not None else threading.Event(),context,
                now+self._ticket_ttl,logical_id,attempt,kind,source_snapshot=deepcopy(instance.source_snapshot),
                started=True,execution_deadline=deadline,process_wait=_ProcessQueueWait(self._condition))
            if _cleanup is not None:
                from .public_services import _InvocationCleanup
                if type(_cleanup) is not _InvocationCleanup or _cleanup_host is None:
                    raise TypeError('trusted_cleanup_attempt_required')
                _cleanup._bind(self, _cleanup_host, request, instance, ticket)
                request.cleanup = _cleanup
            generation=instance.authorization_generation
            self._tickets[ticket]=request
            instance.in_flight+=1
        published=False
        try:
            with suppress(Exception): from .workspace_gateway import _diagnostic_mark
            with suppress(Exception): _diagnostic_mark('prepare_auth_start')
            self._check(registration,principal,operation,request=request,phase="prepare")
            with suppress(Exception): _diagnostic_mark('prepare_auth_end')
            binding=None
            if host_grant is not None:
                binding=self._host_authorization_verifier.consume(host_grant,
                    registration_id=registration_id,instance_id=instance.instance_id,operation=operation,
                    payload=request.payload,principal=principal,config=request.config,call_id=logical_id,
                    attempt=attempt,cancel_event=cancel_event)
            with self._condition:
                self._authorization_target_locked(registration,instance,generation)
                if self._tickets.get(ticket) is not request:raise PermissionError('invalid_or_consumed_invocation_ticket')
                if time.monotonic()>=request.expires_at:raise PermissionError('expired_invocation_ticket')
                if time.monotonic()>=min(authorization_deadline,deadline):raise RuntimeError('request_timeout')
                # Preserve the original Event for typed prestart cancellation; never clear it.
                self._binding_live(binding)
                request.host_grant=binding
                request.started=False
                published=True
                return ticket
        finally:
            with self._condition:
                if not published and self._tickets.get(ticket) is request:self._tickets.pop(ticket)
                instance.in_flight-=1
                self._maybe_resume_locked(instance)
                self._condition.notify_all()

    def prepare_control(self, registration_id, action, request, *, control_grant,
                        cancel_event=None, call_id=None, attempt=1):
        require_non_control_context()
        if active_plugin.get() is not None:raise PermissionError('host_control_root_only')
        if type(request) is not AccountIdentityPageRequest:raise ValueError('typed_identity_page_required')
        from .execution_scope import current_execution_deadline
        with self._condition:
            registration=self._registration(registration_id)
            if (not isinstance(action,str) or action not in dict(registration.host_controls)
                    or self._host_authorization_verifier is None):raise PermissionError('host_control_unsupported')
            instance=self._instances.get(registration_id)
            if instance is None or not instance.active or instance.disposing or instance.draining_reason:
                raise RuntimeError('python_instance_draining' if instance and (instance.disposing or instance.draining_reason) else 'python_instance_inactive')
            now=time.monotonic();authorization_deadline=current_execution_deadline()
            for key,old in list(self._tickets.items()):
                if not old.started and old.expires_at<=now:del self._tickets[key]
            if len(self._tickets)>=self._max_tickets:raise RuntimeError('python_invocation_capacity')
            kind,logical_id,attempt=observation(call_id=call_id,attempt=attempt)
            ticket=secrets.token_urlsafe(32)
            pending=_ControlInvocation(registration_id,instance.instance_id,action,request,
                cancel_event,Context(),now+self._ticket_ttl,logical_id,attempt,kind,None,
                source_snapshot=deepcopy(instance.source_snapshot),started=True)
            generation=instance.authorization_generation
            self._tickets[ticket]=pending;instance.in_flight+=1
        published=False
        try:
            binding=self._host_authorization_verifier.consume_control(control_grant,
                registration_id=registration_id,instance_id=instance.instance_id,action=action,request=request,
                call_id=logical_id,attempt=attempt,cancel_event=cancel_event)
            with self._condition:
                self._authorization_target_locked(registration,instance,generation)
                if self._tickets.get(ticket) is not pending:raise PermissionError('invalid_or_consumed_invocation_ticket')
                if time.monotonic()>=pending.expires_at:raise PermissionError('expired_invocation_ticket')
                if time.monotonic()>=authorization_deadline:raise RuntimeError('request_timeout')
                self._binding_live(binding)
                pending.control_grant=binding;pending.started=False;published=True
                return ticket
        finally:
            with self._condition:
                if not published and self._tickets.get(ticket) is pending:self._tickets.pop(ticket)
                instance.in_flight-=1
                self._maybe_resume_locked(instance)
                self._condition.notify_all()

    @staticmethod
    def _check_control_grant(request, *, cancellation_terminal=False):
        request.control_grant.check(request.registration_id,request.instance_id,request.action,request.request,
            request.call_id,request.attempt,request.cancel_event,cancellation_terminal=cancellation_terminal)

    def invoke(self, *, ticket, registration_id, instance_id, _error_observer=None):
        """Consume the recorded request; RPC cannot replace its identity/payload."""
        entered_at = time.monotonic()
        with self._condition:
            condition_at = time.monotonic()
            request = self._tickets.get(ticket)
            if request is None or request.started:
                raise PermissionError('invalid_or_consumed_invocation_ticket')
            if (request.registration_id != registration_id or request.instance_id != instance_id):
                raise PermissionError('invocation_ticket_instance_mismatch')
            if request.expires_at <= time.monotonic():
                del self._tickets[ticket]
                raise PermissionError('expired_invocation_ticket')
            instance = self._instances.get(registration_id)
            if instance is None or not instance.active or instance.instance_id != instance_id:
                del self._tickets[ticket]
                raise RuntimeError('python_instance_draining' if instance and instance.draining_reason else 'python_instance_inactive')
            registration = self._registration(registration_id)
            if not self._service_dependencies_ready(registration,instance):raise RuntimeError("provider_dependency_unavailable")
            generation = instance.authorization_generation
            request.started = True
            instance.in_flight += 1
        try:
            if isinstance(request,_ControlInvocation):
                self._check_control_grant(request, cancellation_terminal=True)
            else:
                with suppress(Exception):
                    from .workspace_gateway import _actor_diagnostic
                    diagnostic = request.context.get(_actor_diagnostic)
                    if diagnostic is not None:
                        diagnostic[0].mark('invoke_enter', diagnostic[1], observed_at=entered_at)
                        diagnostic[0].mark('invoke_condition_acquired', diagnostic[1], observed_at=condition_at)
                with suppress(Exception): from .workspace_gateway import _diagnostic_mark
                with suppress(Exception): request.context.run(_diagnostic_mark, 'invoke_auth_start')
                self._check(registration, request.principal, request.operation, request=request, phase="dispatch")
                with suppress(Exception): request.context.run(_diagnostic_mark, 'invoke_auth_end')
                self._check_host_grant(request, cancellation_terminal=True)
            with self._condition:
                self._authorization_target_locked(registration,instance,generation,check_draining=False)
                if self._tickets.get(ticket) is not request:raise PermissionError('invalid_or_consumed_invocation_ticket')
                if time.monotonic()>=request.expires_at:raise PermissionError('expired_invocation_ticket')
                if isinstance(request,_Invocation) and time.monotonic()>=request.execution_deadline:raise RuntimeError('request_timeout')
                self._binding_live(request.control_grant if isinstance(request,_ControlInvocation) else request.host_grant,cancellation_terminal=True)
                if request.cancel_event.is_set():raise PythonInvocationCancelled(registration_id,instance_id,ticket)
                if instance.draining_reason:raise RuntimeError('python_instance_draining')
            failure = None
            interruption = None
            terminal_result = None
            terminal_known = False
            try:
                result = (request.context.run(self._execute, instance, request, (ticket,_error_observer,registration,generation))
                          if callable(_error_observer) else request.context.run(self._execute, instance, request))
                terminal_result, terminal_known = result, True
            except Exception as exc:
                from .process_transport import _InterruptedProcessResult
                if (type(exc) is _InterruptedProcessResult and isinstance(request,_Invocation)
                        and request.cleanup is not None and exc.service is instance.service
                        and exc.handle is request.cleanup._handle):
                    terminal_result, terminal_known = exc.result, exc.known
                if isinstance(request,_Invocation) and request.cleanup is not None:
                    request.cleanup._finish(terminal_result, known=terminal_known)
                if (type(exc) is _InterruptedProcessResult and isinstance(request,_Invocation)
                        and exc.invocation is request and exc.service is instance.service
                        and exc.handle is instance.service.handle
                        and exc.interruption in ('request_timeout','request_cancelled')):
                    interruption=('native_timeout' if exc.interruption=='request_timeout'
                                  else 'request_cancelled')
                if (type(exc) is HostError and str(exc) == 'request_cancelled'
                        and isinstance(request, _Invocation) and request.process_wait is not None
                        and request.process_wait.interruption is not None):
                    interruption = request.process_wait.interruption
                if not request.cancel_event.is_set() and interruption is None:
                    raise
                # A physically ended cancellation may raise instead of returning.
                # Preserve failure as a separate safe fact, never as success.
                result = None
                failure = {'code': interruption or 'execution_failed'}
            status = 'cancelled' if request.cancel_event.is_set() or interruption else 'completed'
            # Revocation during execution cannot publish a successful receipt.
            try:
                if isinstance(request,_ControlInvocation):
                    if status=='completed':
                        result=validate_identity_page(result,request.request)
                        self._check_control_grant(request)
                else:
                    with suppress(Exception):
                        diagnostic = request.context.get(_actor_diagnostic)
                        if diagnostic is not None:
                            diagnostic[0].mark('result_auth_start', diagnostic[1])
                    self._check(self._registration(registration_id), request.principal, request.operation, request=request, phase="result")
                    with suppress(Exception):
                        diagnostic = request.context.get(_actor_diagnostic)
                        if diagnostic is not None:
                            diagnostic[0].mark('result_auth_end', diagnostic[1])
            except PermissionError:
                status = ('cancelled' if isinstance(request,_ControlInvocation)
                          and request.cancel_event.is_set() else 'revoked')
                result = None
            if isinstance(request,_Invocation) and request.cleanup is not None:
                request.cleanup._finish(terminal_result, known=terminal_known)
                if status != 'completed':result = None
            receipt = {'status': status, 'result': result}
            if interruption is not None:receipt['interruption_reason']=interruption
            if request.source_snapshot is not None:
                receipt['execution_source'] = {'plugin_id': request.registration_id,
                    'plugin_version': request.source_snapshot['plugin_version'],
                    'manifest_sha256': request.source_snapshot['manifest_sha256'],
                    'instance_id': request.instance_id}
            if failure is not None:
                receipt['error'] = failure
            return receipt
        finally:
            if isinstance(request,_Invocation) and request.cleanup is not None:
                request.cleanup._finish(None, known=False)
            with self._condition:
                if self._tickets.get(ticket) is request:self._tickets.pop(ticket)
                instance.in_flight -= 1
                self._maybe_resume_locked(instance)
                self._condition.notify_all()

    def _check_host_grant(self, request, *, cancellation_terminal=False):
        binding = request.host_grant
        if binding is not None:
            binding.check(request.registration_id, request.instance_id, request.operation, request.payload,
                          request.principal, request.config, request.call_id, request.attempt, request.cancel_event,
                          cancellation_terminal=cancellation_terminal)

    def _revalidate_host_call(self, instance, request):
        def current_locked():
            if (self._instances.get(request.registration_id) is not instance or not instance.active
                    or instance.disposing or instance.draining_reason or instance.instance_id != request.instance_id
                    or not request.started or self._tickets.get(ticket) is not request
                    or self._registrations.get(request.registration_id) is not registration
                    or instance.authorization_generation is not generation):
                raise PermissionError('host_authorization_instance_unavailable')
        with self._condition:
            ticket=next((key for key,item in self._tickets.items() if item is request),None)
            registration=self._registration(request.registration_id)
            generation=instance.authorization_generation
            current_locked()
        if not isinstance(request,_ControlInvocation):
            self._check(registration,request.principal,request.operation,request=request,phase="service")
        with self._condition:
            current_locked()
            self._binding_live(request.control_grant if isinstance(request,_ControlInvocation) else request.host_grant)
            if request.cancel_event.is_set() or (isinstance(request,_Invocation)
                    and time.monotonic()>=request.execution_deadline):
                raise PermissionError('host_authorization_expired_or_cancelled')

    def _observe_invocation_error(self, instance, request, observer, error):
        """Called only by the actual service.call catch, after invoke authorization."""
        if observer is None or type(request) is not _Invocation:return
        ticket,callback,authorized_registration,authorized_generation=observer
        try:
            from dsh_plugin_sdk import exception_message_metadata
            owner=request.registration_id
            if type(owner) is not str or not re.fullmatch(r'[a-z][a-z0-9_.-]{0,63}',owner):return
            metadata=exception_message_metadata(error,owner)
            if not metadata:return
            with self._condition:
                registration=self._registrations.get(owner)
                approved=registration.approved_manifest if registration is not None else None
                if (registration is not authorized_registration or instance.authorization_generation is not authorized_generation
                        or self._tickets.get(ticket) is not request or not request.started
                        or self._instances.get(owner) is not instance or not instance.active
                        or instance.disposing or instance.draining_reason or request.instance_id!=instance.instance_id
                        or request.cancel_event.is_set() or time.monotonic()>=min(request.expires_at,request.execution_deadline)
                        or approved is None or approved.plugin_id!=owner
                        or registration.source_snapshot is None
                        or registration.source_snapshot!=instance.source_snapshot
                        or request.source_snapshot!=instance.source_snapshot
                        or manifest_source_snapshot(approved.metadata)!=instance.source_snapshot):return
            # Tickets are consumed normally before Native delivery. Recheck the
            # live source generation, without retaining request/principal/payload.
            executor_ref=weakref.ref(self);instance_ref=weakref.ref(instance);registration_ref=weakref.ref(registration)
            source=deepcopy(instance.source_snapshot)
            def source_live():
                executor=executor_ref();current_instance=instance_ref();current_registration=registration_ref()
                if executor is None or current_instance is None or current_registration is None:return False
                if not executor._condition.acquire(blocking=False):return False
                try:
                    approved=current_registration.approved_manifest
                    return (executor._instances.get(owner) is current_instance and current_instance.active
                        and not current_instance.disposing and not current_instance.draining_reason
                        and executor._registrations.get(owner) is current_registration
                        and current_instance.authorization_generation is authorized_generation
                        and current_registration.source_snapshot==source and current_instance.source_snapshot==source
                        and approved is not None and approved.plugin_id==owner
                        and manifest_source_snapshot(approved.metadata)==source)
                except Exception:return False
                finally:executor._condition.release()
            # Native owns its lock; never call it while holding executor's condition.
            callback(owner,ticket,request.instance_id,request.cancel_event,metadata,isinstance(error,PermissionError),
                     min(request.expires_at,request.execution_deadline),source_live)
        except Exception:
            pass  # Optional display cannot replace the original failure.

    def _execute(self, instance, request, _error_observer=None):
        with suppress(Exception): from .workspace_gateway import _diagnostic_mark
        if isinstance(request, _Invocation):
            with suppress(Exception): _diagnostic_mark('execute_start')
        from .public_services import _invocation_cleanup
        parent = active_plugin.get()
        variables = ((active_plugin, request.registration_id), (active_call_id, request.call_id),
                     (active_attempt, request.attempt), (active_usage_kind, request.usage_kind),
                     (_invocation_cleanup, None))
        tokens = [(variable, variable.set(value)) for variable, value in variables]
        try:
            if isinstance(request,_ControlInvocation):
                with control_authorization(request.control_grant,
                        lambda:self._revalidate_host_call(instance,request),request) as authorization:
                    return instance.service.control(request.action,request.request,
                        cancel_event=request.cancel_event,control_authorization=authorization)
            with _host_source_scope(request.principal, parent=parent, origin=caller_origin.get()):
                with invocation_authorization(request.host_grant,
                        lambda: self._revalidate_host_call(instance, request), request) as authorization:
                    kwargs = {'cancel_event': request.cancel_event}
                    from .process_transport import ProcessPlugin
                    if isinstance(instance.service, ProcessPlugin):kwargs['_invocation']=request
                    if request.cleanup is not None and isinstance(instance.service, ProcessPlugin):
                        kwargs['_invocation_cleanup'] = request.cleanup
                    if authorization is not None:
                        kwargs['host_authorization'] = authorization
                    if request.cleanup is not None:
                        with self._condition:
                            if (request.dispatch_sealed or request.cancel_event.is_set()
                                    or self._tickets.get(request.cleanup._ticket) is not request):
                                raise PythonInvocationCancelled(request.registration_id,
                                    request.instance_id,request.cleanup._ticket)
                            request.service_entered = True
                    try:
                        result = instance.service.call(request.operation, request.payload, request.principal,
                                                       request.config, **kwargs)
                    except Exception as error:
                        self._observe_invocation_error(instance,request,_error_observer,error)
                        raise
                    if request.operation in ('query', 'invoke'):
                        from dsh_plugin_sdk.localization import normalize_message_metadata
                        result = normalize_message_metadata(result, request.registration_id)
                    return result
        finally:
            for variable, token in reversed(tokens):
                variable.reset(token)

    def _cleanup_cancel_unstarted(self, attempt):
        # The same condition protects the precise service.call entry below.
        # Reservation/consumed `started` is deliberately not allocation evidence.
        with self._condition:
            request = attempt._request
            if request.cleanup is not attempt or request.service_entered:return False
            request.dispatch_sealed = True
            request.cancel_event.set()
            if self._tickets.get(attempt._ticket) is request and not request.started:
                self._tickets.pop(attempt._ticket)
            # The original prepare/invoke finally remains the sole activity owner.
            with attempt._lock:attempt._no_dispatch = True
            attempt._finish(None,known=False)
            self._condition.notify_all()
            return True

    def _cleanup_stop_worker(self, attempt):
        from .process_transport import ProcessPlugin
        instance = attempt._instance
        service = instance.service
        if not isinstance(service, ProcessPlugin) or attempt._handle is None:return False
        with self._condition:
            if (self._instances.get(attempt._request.registration_id) is instance
                    and instance.authorization_generation is attempt._generation):
                instance.draining_reason = 'resource_cleanup_failed'
                self._condition.notify_all()
        # Process termination can wait: never hold the executor condition or
        # re-enter _request's pipe lock. CAS prevents killing a replacement.
        try:service._fail(expected_handle=attempt._handle,expected_key=attempt._process_key)
        except Exception:return attempt.worker_exited
        return attempt.worker_exited

    def retain_transport(self, ticket):
        with self._condition:
            request = self._tickets.get(ticket)
            if request is not None:
                instance = self._instances.get(request.registration_id)
                if instance is not None and instance.instance_id == request.instance_id:
                    instance.transport_pending[ticket] = getattr(request, 'process_wait', None)

    def quarantine(self, ticket, reason, *, request_id=None):
        """Seal the queued ticket or quarantine the captured generation."""
        with self._condition:
            request = self._tickets.get(ticket)
            instance = (self._instances.get(request.registration_id) if request else
                next((row for row in self._instances.values() if ticket in row.transport_pending), None))
            if instance is None or request is not None and instance.instance_id != request.instance_id:
                return False
            wait = instance.transport_pending.setdefault(ticket, getattr(request, 'process_wait', None))
            if wait is not None and wait.waiting and reason in ('request_cancelled', 'native_timeout'):
                # This ticket has not sent a business frame. Seal it before it
                # can acquire the slot; other tickets retain their existing leases.
                wait.interruption = reason
                return True
            if instance.draining_reason is None:
                instance.draining_reason = reason
                instance.draining_request_id = request_id
            return True

    def _maybe_resume_locked(self, instance):
        activity = getattr(instance.service, 'provider_activity', None)
        providers = activity() if callable(activity) else 0
        service = instance.service
        from .process_transport import ProcessPlugin
        healthy = (not isinstance(service, ProcessPlugin) or service._state == 'ready'
            and service.handle is not None and service.handle.process.poll() is None)
        if (instance.draining_reason and not instance.transport_pending and not instance.in_flight
                and not providers and not getattr(service, '_cleanup_required', False)
                and instance.active and not instance.disposing and not instance.disposal_waiting and healthy):
            instance.draining_reason = None
            instance.draining_request_id = None

    def _provider_finished(self, registration_id, instance):
        with self._condition:
            if self._instances.get(registration_id) is instance:
                self._maybe_resume_locked(instance)
                self._condition.notify_all()

    def release_transport(self, ticket):
        with self._condition:
            for registration_id, instance in self._instances.items():
                if ticket not in instance.transport_pending:continue
                instance.transport_pending.pop(ticket)
                request = self._tickets.get(ticket)
                if (request is not None and not request.started and request.cancel_event.is_set()
                        and request.registration_id == registration_id and request.instance_id == instance.instance_id):
                    del self._tickets[ticket]
                self._maybe_resume_locked(instance)
            self._condition.notify_all()

    def wait_dispose(self, *, registration_id, instance_id, cancel_event):
        """Private lifecycle continuation; one waiter for the captured generation."""
        with self._condition:
            instance = self._instances.get(registration_id)
            if instance is None or instance.instance_id != instance_id:
                closed = (registration_id, instance_id) in self._closed_execution
                return {'disposed': closed, 'instance_id': instance_id,
                        **({} if closed else {'reason': 'python_disposal_unknown'})}
            if instance.disposal_waiting:raise RuntimeError('python_disposal_waiter_busy')
            instance.disposal_waiting = True
            instance.active = False
            try:
                while True:
                    if cancel_event.is_set():raise RuntimeError('python_disposal_cancelled')
                    if self._instances.get(registration_id) is not instance:
                        closed = (registration_id, instance_id) in self._closed_execution
                        return {'disposed': closed, 'instance_id': instance_id,
                                **({} if closed else {'reason': 'python_disposal_unknown'})}
                    activity = getattr(instance.service, 'provider_activity', None)
                    providers = activity() if callable(activity) else 0
                    if not (instance.starting or instance.disposing or instance.disposal_failed or instance.in_flight
                            or instance.transport_pending or providers or instance.service_resources):break
                    # Completion notifies this Condition. Bounded wakes only
                    # observe channel shutdown; no business/close is replayed.
                    self._condition.wait(.1)
            finally:
                instance.disposal_waiting = False
        return self.dispose(registration_id=registration_id, instance_id=instance_id)

    def admission(self, registration_id):
        with self._condition:
            instance = self._instances.get(registration_id)
            reason = instance.draining_reason if instance else None
            if reason is None and instance and not self._service_dependencies_ready(self._registration(registration_id),instance):
                reason="provider_dependency_unavailable"
            from .process_transport import ProcessPlugin
            if (reason is None and instance is not None and isinstance(instance.service,ProcessPlugin)
                    and instance.service.execution_snapshot()['worker_exited'] is True):
                reason='worker_exited'
            activity = getattr(instance.service, 'provider_activity', None) if instance else None
            providers = activity() if callable(activity) else 0
            return {'invocation_ready': bool(instance and instance.active and not instance.disposing and not reason),
                    'instance_id': instance.instance_id if instance else None,
                    'reason': reason, 'first_failure': ({'code': reason,
                        'stage': 'invoke_cancel' if reason in {'native_cancel_incomplete', 'request_cancelled'} else
                            'invoke_timeout' if reason == 'native_timeout' else
                            'worker_exit' if reason == 'worker_exited' else 'physical_dispose',
                        'instance_id': instance.instance_id, 'request_id': instance.draining_request_id}
                        if instance and reason else None),
                    'pending_transport': len(instance.transport_pending) if instance else 0,
                    'pending_providers': providers}

    def cancel(self, ticket):
        """The authenticated caller may cancel only the ticket it already owns."""
        with self._condition:
            request = self._tickets.get(ticket)
            if request is None:
                return {'cancelled': False}
            request.cancel_event.set()
            instance = self._instances.get(request.registration_id)
            retained = (instance is not None and instance.instance_id == request.instance_id
                        and ticket in instance.transport_pending)
            if not request.started and not retained:
                del self._tickets[ticket]
            return {'cancelled': True}

    def _invocation_diagnostic_binding(self, *, registration_id, ticket):
        """Read only the frozen ticket generation and anonymous trace reference."""
        if type(registration_id) is not str or type(ticket) is not str:
            return None
        from .workspace_gateway import _actor_diagnostic
        if not self._condition.acquire(blocking=False):
            return None
        try:
            request = self._tickets.get(ticket)
            if not isinstance(request, _Invocation) or request.registration_id != registration_id:
                return None
            diagnostic = request.context.get(_actor_diagnostic)
            if diagnostic is None:
                return None
            return request.instance_id, diagnostic
        finally:
            self._condition.release()

    def invocation_result_bytes(self, registration_id):
        """Frozen trusted declaration; no invocation payload override."""
        from .result_transport import declared_result_bytes
        with self._condition:
            return declared_result_bytes({'hosting': {'execution': {
                'max_result_bytes': self._registration(registration_id).max_result_bytes}}})

    def invocation_deadline(self,registration_id,ticket):
        """Actual prepared call deadline; reading it cannot renew the ticket."""
        with self._condition:
            if self._registration(registration_id).action_timeouts is None:return math.inf
            request=self._tickets.get(ticket)
            if request is None or request.registration_id!=registration_id:raise ValueError('unknown_python_invocation')
            return getattr(request,'execution_deadline',math.inf)

    def invocation_timeout(self, registration_id):
        """Approved execution budget only; never taken from a request payload."""
        with self._condition:
            return self._registration(registration_id).execution_timeout_s

    def effective_manifest(self, registration_id, baseline, *, source=None):
        """Project only version from a verified actual registration receipt."""
        with self._condition:
            registered=self._registrations.get(registration_id)
            approved=registered.approved_manifest if registered else None
        if approved is not None:baseline=approved
        if baseline is None:return None
        if source is None:
            try:source=self.source_snapshot(registration_id)['registered']
            except ValueError as error:
                if str(error)!='unknown_python_registration':raise
                return baseline  # Original unregistered/non-process display contract.
        if source is None or manifest_source_snapshot(baseline.metadata)==source:return baseline
        manifest=replace(baseline,version=source['plugin_version'],
                         metadata={**deepcopy(baseline.metadata),'version':source['plugin_version']})
        if manifest_source_snapshot(manifest.metadata)!=source:
            raise ValueError('manifest_receipt_mismatch')
        return manifest

    def publish_localization_candidates(self,candidates,*,expected_registrations=None):
        """Trusted commit-time capture only. No HTTP supplier, journal or source reads."""
        from pathlib import Path
        import hashlib
        from .localization_resources import parse_localization
        with self._condition:
            for key,candidate in candidates.items():
                row=self._registration(key);manifest=candidate['manifest'];fixed=candidate['fixed']
                if expected_registrations is not None and expected_registrations.get(key) is not row:
                    raise ValueError('localization_publication_changed')
                if (manifest.plugin_id!=key or row.approved_manifest is None
                        or {k:v for k,v in manifest.metadata.items() if k!='version'}!=
                           {k:v for k,v in row.approved_manifest.metadata.items() if k!='version'}
                        or validate_source_snapshot(candidate['source'])!=manifest_source_snapshot(manifest.metadata)
                        or not Path(fixed['directory']).is_absolute()
                        or hashlib.sha256(json.dumps(fixed['files'],ensure_ascii=False,sort_keys=True,
                            separators=(',',':')).encode()).hexdigest()!=fixed['digest']):
                    raise ValueError('localization_publication_invalid')
                if parse_localization(manifest.metadata) is None:
                    self._localization_publications.pop(key,None);continue
                self._localization_publications[key]={'manifest':deepcopy(manifest),'fixed':deepcopy(fixed),
                    'source':deepcopy(candidate['source']),'policy':deepcopy(row.approved_manifest.metadata),
                    'registered':deepcopy(row.source_snapshot),'epoch':secrets.token_hex(32)}

    def revoke_localization_publications(self,plugin_ids,*,expected=None):
        with self._condition:
            for key in plugin_ids:
                if expected is None or self._localization_publications.get(key) is expected.get(key):
                    self._localization_publications.pop(key,None)

    def _localization_publication(self,key):
        row=self._registrations.get(key);record=self._localization_publications.get(key)
        if (record is None or row is None or key in self._catalog_staged or row.approved_manifest is None
                or row.approved_manifest.metadata!=record['policy'] or row.source_snapshot!=record['registered']):
            return None
        return record

    def localization_source(self,key):
        from pathlib import Path
        from types import MappingProxyType
        import hashlib
        from .ui_assets import LoadedUiSource
        from .host import HostError
        with self._condition:
            record=self._localization_publication(key)
            if record is None:raise HostError('plugin_unavailable')
            fixed=record['fixed'];generation=hashlib.sha256((record['epoch']+':'+fixed['digest']).encode()).hexdigest()
        def validate():
            with self._condition:
                if self._localization_publication(key) is not record:raise HostError('plugin_unavailable')
        validate()
        return record['manifest'],LoadedUiSource(Path(fixed['directory']),MappingProxyType(dict(fixed['files'])),validate,generation)

    def ui_asset_source(self, registration_id, manifest, *, expected_instance_id=None):
        """Project current active fixed process or UI-only publication, never the journal."""
        from pathlib import Path
        from types import MappingProxyType
        import hashlib
        from .host import HostError
        from .process_transport import ProcessPlugin
        from .ui_assets import LoadedUiSource, is_nonexecuting_publication
        with self._condition:
            instance=self._instances.get(registration_id)
            if (instance is None or not instance.active or instance.starting or instance.disposing
                    or instance.disposal_failed or instance.draining_reason
                    or (expected_instance_id is not None and instance.instance_id != expected_instance_id)):
                raise HostError('plugin_unavailable')
            service=instance.service;process=isinstance(service,ProcessPlugin);ui_only=is_nonexecuting_publication(manifest)
            if not process and not ui_only:
                if manifest.metadata.get('hosting',{}).get('execution',{}).get('mode')=='process':
                    raise HostError('plugin_unavailable')
                return None
            if manifest_source_snapshot(manifest.metadata)!=instance.source_snapshot:
                raise HostError('plugin_unavailable')
            candidate=getattr(service,'_reload_candidate',None) if process else instance.ui_candidate
            fixed=candidate.get('fixed') if isinstance(candidate,dict) else None
            root=getattr(service,'_fixed_process_root',None) if process else (fixed or {}).get('directory')
            digest=(getattr(service,'_loaded_digests',{}).get('loaded_package_digest') if process else (fixed or {}).get('digest'))
            if (not isinstance(fixed,dict) or not isinstance(fixed.get('files'),dict)
                    or root is None or not Path(root).is_absolute() or Path(root)!=Path(fixed.get('directory',''))
                    or digest!=fixed.get('digest') or candidate.get('source')!=instance.source_snapshot
                    or hashlib.sha256(json.dumps(fixed['files'],ensure_ascii=False,sort_keys=True,
                        separators=(',',':')).encode()).hexdigest()!=fixed.get('digest')):
                raise HostError('plugin_unavailable')
            root=Path(root);files=MappingProxyType(dict(fixed['files']));source=deepcopy(instance.source_snapshot)
            publication=self._localization_publication(registration_id)
            if publication is not None and publication['fixed']!=fixed:publication=None
        def validate():
            with self._condition:
                if (self._instances.get(registration_id) is not instance or instance.service is not service
                        or not instance.active or instance.starting or instance.disposing
                        or instance.disposal_failed or instance.draining_reason or instance.source_snapshot!=source):
                    raise HostError('plugin_unavailable')
                if process:
                    if (service._fixed_process_root!=root or service.execution_snapshot().get('worker_exited') is not False):
                        raise HostError('plugin_unavailable')
                elif instance.ui_candidate is not candidate:raise HostError('plugin_unavailable')
                current=self._localization_publication(registration_id)
                if current is not None and current['fixed']!=fixed:current=None
                if current is not publication:raise HostError('plugin_unavailable')
        validate()
        generation=hashlib.sha256(((publication['epoch'] if publication else instance.instance_id)+':'+digest).encode()).hexdigest()
        return LoadedUiSource(root,files,validate,generation)

    def source_snapshot(self, registration_id):
        """Trusted registration/start facts; excludes principals and payloads."""
        with self._condition:
            registration = self._registration(registration_id)
            instance = self._instances.get(registration_id)
            active = bool(instance and instance.active and not instance.disposing
                          and not instance.disposal_failed)
            result={'registered': deepcopy(registration.source_snapshot),
                    'loaded': deepcopy(instance.source_snapshot) if active else None,
                    'instance_id': instance.instance_id if active else None}
            if registration.deployment_diagnostics is not None:
                result['deployment']=self._deployment_diagnostics(registration)
            return result

    @staticmethod
    def _deployment_diagnostics(registration):
        import re
        callback=registration.deployment_diagnostics
        if not callable(callback):raise ValueError('trusted_deployment_diagnostics_required')
        value=callback()
        fields={'owner','phase','safe_code','source_digest','schema_commit','initialization_commit','cleanup'}
        if (type(value) is not dict or set(value)!=fields or value['owner']!=registration.registration_id
                or not isinstance(value['phase'],str) or not re.fullmatch('[a-z_]{1,64}',value['phase'])
                or value['safe_code'] is not None and (not isinstance(value['safe_code'],str) or not re.fullmatch('[a-z_]{1,80}',value['safe_code']))
                or value['source_digest'] is not None and (not isinstance(value['source_digest'],str) or not re.fullmatch('[0-9a-f]{64}',value['source_digest']))
                or type(value['schema_commit']) is not bool or value['cleanup'] not in {'not_started','closed','failed'}):
            raise ValueError('invalid_deployment_diagnostics')
        receipt=value['initialization_commit']
        if receipt is not None and (type(receipt) is not dict or set(receipt)!={'commit_completed','revision','affected_count'}
                or receipt['commit_completed'] is not True or not isinstance(receipt['revision'],str)
                or not re.fullmatch('[A-Za-z0-9:_-]{1,128}',receipt['revision']) or type(receipt['affected_count']) is not int or not 0<=receipt['affected_count']<=10000):
            raise ValueError('invalid_deployment_diagnostics')
        return deepcopy(value)

    def execution_observation(self, registration_ids):
        """Trusted local lifecycle facts only; never authorize or call a provider."""
        if (not isinstance(registration_ids, (list, tuple)) or not 1 <= len(registration_ids) <= 256
                or any(not isinstance(key, str) for key in registration_ids)
                or len(set(registration_ids)) != len(registration_ids)):
            raise ValueError('invalid_execution_selection')
        from .process_transport import ProcessPlugin
        with self._condition:
            for key in registration_ids:self._registration(key)
            selected=[(key,self._instances.get(key)) for key in registration_ids]
        result={}
        for key,instance in selected:
            exited=None
            if instance is not None and isinstance(instance.service,ProcessPlugin):
                exited=instance.service.execution_snapshot()['worker_exited']
            with self._condition:
                current=self._instances.get(key)
                if current is not instance:
                    result[key]={'instance_id':None,'state':'starting','worker_exited':None}
                    continue
                state='inactive'
                failed_generation=None
                if instance is None:
                    last=next((facts for (registered,_),facts in reversed(self._closed_execution.items()) if registered==key),None)
                    if last and last.get('_initialization_failed'):
                        state='failed';failed_generation=last['instance_id'];exited=last['worker_exited']
                if instance is not None:
                    if instance.starting:state='starting'
                    elif instance.disposing:state='inactive'
                    elif instance.disposal_failed or instance.initialization_failed:state='failed'
                    elif not instance.active:state='inactive'
                    elif exited is True:state='failed'
                    elif isinstance(instance.service,ProcessPlugin) and (instance.service._state=='failed'
                            or getattr(instance.service,'_cleanup_required',False)):state='failed'
                    elif instance.draining_reason:state='draining'
                    else:state='ready'
                result[key]={'instance_id':instance.instance_id if instance else failed_generation,
                             'state':state,'worker_exited':exited}
        return result

    def activity(self):
        """Safe readiness evidence; contains no principal, payload or ticket."""
        with self._condition:
            return {key: {'instance_id': value.instance_id, 'active': value.active,
                          'in_flight': value.in_flight, 'disposing': value.disposing,
                          'disposal_failed': value.disposal_failed, 'draining_reason': value.draining_reason,
                          'pending_transport': len(value.transport_pending),
                          'retained_resources': len(value.service_resources),
                          'pending_providers': (value.service.provider_activity()
                              if callable(getattr(value.service, 'provider_activity', None)) else 0)}
                    for key, value in self._instances.items()}
