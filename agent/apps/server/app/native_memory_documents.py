"""Composition-root documents and typed-control bridge; never add account rights."""
import math
import threading
import time
import uuid

from dsh_plugin_runtime.adapters import principal_from_account
from dsh_plugin_runtime.host_authorization import AccountIdentityPageRequest, HostActionAuthority


_ACTIONS = {'query': frozenset({'native_capture_status'}),
            'invoke': frozenset({'touch_capture', 'activate_native_capture', 'enqueue_native_capture',
                                 'propose_document_compression', 'commit_document_compression'})}
_BACKGROUND_ACTIONS = {
    'query': frozenset({'native_capture_status', 'get_learning_run'}),
    'invoke': frozenset({'claim_native_capture', 'propose_native_learning',
                         'commit_native_learning', 'finish_capture'}),
}


class NativeMemoryDocuments:
    """Keep this object at the composition root; plugins receive only verifier.

    Actor/background callbacks re-read current tenant/plugin configuration and
    project access. Control uses its separate callback; all require exactly True. No old
    memory gateway, default account, role extension or model scope is supplied.
    """
    def __init__(self, *, host_for, account_for, authorize_actor,
                 authorize_background=None, authorize_control=None, config_for=None):
        self._host_for = host_for
        self._account_for = account_for
        self._authorize_actor = authorize_actor
        self._authorize_background = authorize_background
        self._authorize_control_callback = authorize_control
        if config_for is not None and not callable(config_for):
            raise ValueError('native_capture_config_provider_required')
        self._config_for = config_for
        self._authority = HostActionAuthority(authorize_action=self._authorize,
                                              authorize_control=self._authorize_control)

    @property
    def verifier(self):
        return self._authority.verifier

    def _current_account(self, principal):
        current = self._account_for(principal.account_id)
        if (not isinstance(current, dict) or current.get('account_id') != principal.account_id
                or current.get('tenant_id') != principal.tenant_id
                or not principal.permissions.issubset(current.get('permissions') or [])):
            return None
        return current

    def _idle_seconds(self, actor):
        config = self._config_for(actor) if self._config_for is not None else {}
        if not isinstance(config, dict):
            raise PermissionError('native_capture_idle_config_invalid')
        value = config.get('memory_capture_idle_seconds', 18000)
        if type(value) is not int or not 1 <= value <= 2592000:
            raise PermissionError('native_capture_idle_config_invalid')
        return value

    def _scheduling_params(self, action, params, principal):
        if action not in {'native_capture_status', 'claim_native_capture'}:
            return params
        current = self._current_account(principal)
        allowed = set() if action == 'native_capture_status' else {'after_id', 'manual_request'}
        if current is None or set(params) - allowed:
            raise PermissionError('native_capture_schedule_params_required')
        return {**params, 'idle_seconds': self._idle_seconds(current)}

    @staticmethod
    def _background_action(operation, action, params):
        if action not in _BACKGROUND_ACTIONS.get(operation, ()) or not isinstance(params, dict):
            return False
        if action == 'native_capture_status':
            return params == {}
        if action == 'claim_native_capture':
            return (not set(params) - {'after_id', 'manual_request'}
                and ('after_id' not in params or (type(params['after_id']) is int and params['after_id'] >= 0))
                and ('manual_request' not in params or (isinstance(params['manual_request'], str)
                     and len(params['manual_request']) == 32 and all(c in '0123456789abcdef' for c in params['manual_request']))))
        if action == 'finish_capture':
            return (set(params) == {'token', 'completed'} and params['completed'] is False
                    and isinstance(params['token'], str) and bool(params['token']))
        return True

    def _background_allowed(self, current, operation, action, params):
        return (self._background_action(operation, action, params)
                and callable(self._authorize_background)
                and self._authorize_background(current, action, params) is True)

    def _authorize(self, principal, plugin_id, operation, payload):
        if (plugin_id != 'memory' or not isinstance(payload, dict)
                or set(payload) != {'operation', 'action', 'params'}
                or payload['operation'] != 'documents' or not isinstance(payload['params'], dict)):
            return False
        current = self._current_account(principal)
        if current is None:
            return False
        action, params = payload['action'], payload['params']
        if action in ('propose_document_compression','commit_document_compression'):
            if (not callable(self._config_for) or not isinstance(params.get('config'),dict)
                    or params['config'] != self._config_for(current)):
                return False
        if action in {'native_capture_status', 'claim_native_capture'}:
            try:
                if (type(params.get('idle_seconds')) is not int
                        or params['idle_seconds'] != self._idle_seconds(current)):
                    return False
            except Exception:
                return False
            params = {key: value for key, value in params.items() if key != 'idle_seconds'}
            if not self._background_action(operation, action, params):
                return False
        # Only read-only status overlaps. No caller-thread marker authorizes writes;
        # the public SDK may execute its consumer on another thread.
        foreground = (action in _ACTIONS.get(operation, ())
                      and self._authorize_actor(current, action, params) is True)
        return foreground or self._background_allowed(current, operation, action, params)

    @staticmethod
    def _bounded_deadline(deadline):
        if (isinstance(deadline, bool) or not isinstance(deadline, (int, float))
                or not math.isfinite(deadline) or not 0 < deadline-time.monotonic() <= 90):
            raise ValueError('native_capture_deadline_required')
        return deadline

    @staticmethod
    def _active_instance(host):
        state = host.status().get('memory', {})
        instance = state.get('execution_instance_id') or (state.get('instance') or {}).get('instance_id')
        if (state.get('state') != 'ACTIVE' or state.get('effective_enabled') is not True
                or state.get('observation', {}).get('status') != 'fresh'
                or not isinstance(instance, str) or not instance):
            raise PermissionError('native_capture_instance_unavailable')
        return instance

    def _authorize_control(self, plugin_id, action, request):
        if (plugin_id != 'memory' or action != 'native_capture_accounts'
                or type(request) is not AccountIdentityPageRequest
                or not callable(self._authorize_control_callback)):
            return False
        self._active_instance(self._host_for())
        return self._authorize_control_callback(action, request) is True

    def background_call(self, action, params, account, *, write, cancel_event=None, deadline):
        """Call one allowed background action before an absolute monotonic deadline.

        The caller supplies its existing cancellation event and at most 90 seconds;
        no model scope, configuration projection or business policy is created here.
        """
        if type(write) is not bool:
            raise PermissionError('native_capture_operation_required')
        operation = 'invoke' if write else 'query'
        principal = principal_from_account(account)
        current = self._current_account(principal)
        if current is None or not self._background_allowed(current, operation, action, params):
            raise PermissionError('native_capture_background_action_required')
        deadline = self._bounded_deadline(deadline)
        host = self._host_for()
        instance = self._active_instance(host)
        return self._call(host, instance, operation, action, params, principal,
                          cancel_event=cancel_event, deadline=deadline)

    def control_accounts(self, request, *, cancel_event=None, deadline):
        """Read a bounded typed identity page without a Principal or model scope."""
        if type(request) is not AccountIdentityPageRequest:
            raise ValueError('typed_identity_page_required')
        if not callable(self._authorize_control_callback):
            raise PermissionError('native_capture_control_not_allowed')
        deadline = self._bounded_deadline(deadline)
        cancel = cancel_event if cancel_event is not None else threading.Event()
        host = self._host_for()
        instance = self._active_instance(host)
        call_id = uuid.uuid4().hex
        grant = self._authority.issue_control(registration_id='memory', instance_id=instance,
            action='native_capture_accounts', request=request, call_id=call_id,
            deadline=deadline, cancel_event=cancel)
        return host.control('memory', 'native_capture_accounts', request, control_grant=grant,
                            cancel_event=cancel, call_id=call_id)

    def __call__(self, action, params, account, *, write, cancel_event=None):
        if type(write) is not bool:
            raise PermissionError('native_capture_operation_required')
        operation = 'invoke' if write else 'query'
        if action not in _ACTIONS[operation] or not isinstance(params, dict):
            raise PermissionError('native_capture_foreground_action_required')
        principal = principal_from_account(account)
        host = self._host_for()
        facts = host.describe_call('memory', operation, principal, include_execution=True)
        instance = (facts.get('execution') or {}).get('instance_id')
        if (facts.get('permission', {}).get('status') != 'allowed'
                or facts.get('runtime', {}).get('status') != 'ACTIVE' or not instance):
            raise PermissionError('native_capture_instance_unavailable')
        return self._call(host, instance, operation, action, params, principal,
                          cancel_event=cancel_event, deadline=time.monotonic()+(90 if action=='propose_document_compression' else 20))

    def _call(self, host, instance, operation, action, params, principal, *, cancel_event, deadline):
        params = self._scheduling_params(action, params, principal)
        payload = {'operation': 'documents', 'action': action, 'params': params}
        cancel = cancel_event if cancel_event is not None else threading.Event()
        call_id = uuid.uuid4().hex
        ordinary_read = operation == 'query' and action == 'get_learning_run'
        if ordinary_read:
            # Existing personal record reads keep their ordinary memory:read right.
            # They never mint an internal capability unsupported by the provider.
            self._check_background_read(principal, params, cancel, deadline)
            authorization = {}
        else:
            grant = self._authority.issue(registration_id='memory', instance_id=instance,
                operation=operation, payload=payload, principal=principal, call_id=call_id,
                deadline=deadline, cancel_event=cancel)
            authorization = {'host_grant': grant}
        reply = host.call('memory', operation, payload, principal, cancel_event=cancel,
            call_id=call_id, expected_instance_id=instance, origin='main_program', **authorization)
        if ordinary_read:
            self._check_background_read(principal, params, cancel, deadline)
        if not isinstance(reply, dict) or reply.get('ok') is not True:
            raise RuntimeError('native_capture_documents_rejected')
        if operation == 'invoke':
            if 'result' not in reply:
                raise RuntimeError('native_capture_documents_receipt_invalid')
            return reply['result']
        items = reply.get('items')
        if not isinstance(items, list) or len(items) != 1:
            raise RuntimeError('native_capture_documents_receipt_invalid')
        return items[0]

    def _check_background_read(self, principal, params, cancel, deadline):
        current = self._current_account(principal)
        if (cancel.is_set() or time.monotonic() >= deadline or current is None
                or not self._background_allowed(current, 'query', 'get_learning_run', params)):
            raise PermissionError('native_capture_background_read_not_allowed')


def build_foreground_capture(*, host_for, account_for, conversation_for, project_for,
                             config_for, plugin_allowed, authorize_background=None,
                             authorize_control=None, on_activity=None):
    """Return root-only documents issuer and foreground intake; no background worker.

    All callbacks resolve current trusted platform state. config_for supplies only
    tenant switches and the existing idle threshold; personal preferences/generation remain provider-owned.
    """
    from .native_memory_capture import NativeMemoryCapture

    def project_allowed(actor, project_id):
        project = project_for(project_id, tenant=actor.get('tenant_id'), owner_account_id=actor.get('account_id'))
        return isinstance(project, dict) and project.get('tenant') == actor.get('tenant_id')

    def enabled(actor):
        config = config_for(actor)
        return {'memory_enabled': config.get('memory_enabled', True) is True,
                'memory_auto_capture': config.get('memory_auto_capture', True) is True}

    def authorize_actor(actor, action, params):
        if plugin_allowed(actor) is not True:
            return False
        # Foreground activity must cancel an old lease even with capture disabled.
        if action == 'touch_capture':
            return params == {}
        if action in ('propose_document_compression','commit_document_compression'):
            project_id=params.get('project_id')
            return (config_for(actor).get('memory_enabled',True) is True
                    and (project_id is None or project_allowed(actor,project_id)))
        if not all(enabled(actor).values()):
            return False
        if action != 'enqueue_native_capture':
            return True
        cid = params.get('conversation_id')
        if not isinstance(cid, str) or not cid:
            return False
        conv = conversation_for(cid)
        if (not isinstance(conv, dict) or conv.get('tenant') != actor.get('tenant_id')
                or conv.get('owner_account_id') != actor.get('account_id')
                or conv.get('project') != params.get('project_id')):
            return False
        return conv.get('project') is None or project_allowed(actor, conv['project'])

    documents = NativeMemoryDocuments(host_for=host_for, account_for=account_for,
                                      authorize_actor=authorize_actor,
                                      authorize_background=authorize_background,
                                      authorize_control=authorize_control, config_for=config_for)
    activity = {'on_activity': on_activity} if on_activity is not None else {}
    capture = NativeMemoryCapture(documents=documents, account_for=account_for,
        conversation_for=conversation_for, project_allowed=project_allowed, config_for=enabled, **activity)
    return documents, capture
