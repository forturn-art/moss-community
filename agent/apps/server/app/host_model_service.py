"""Single trusted host model route. No application singleton or public credentials."""
from __future__ import annotations

from copy import deepcopy
from contextlib import contextmanager
from contextvars import ContextVar, copy_context
import http.client
import hashlib
import json
import logging
import math
import re
import socket
import threading
import time
from urllib.parse import urlsplit

from dsh_plugin_runtime.model_receipts import public_model_receipt, public_model_usage
from .model_catalog import MAIN_ALIASES, resolve_model
from .model_catalog_store import ModelCatalogError
from dsh_plugin_runtime.native_process import execution_limits_snapshot, model_capabilities_snapshot, current_native_budget

_UNAVAILABLE_ENHANCEMENT = frozenset({
    'unknown_model', 'model_disabled', 'model_text_unavailable', 'model_capability_unavailable',
    'connection_unavailable', 'model_source_unavailable', 'model_alias_unconfirmed',
    'model_alias_source_conflict', 'model_unavailable', 'model_routing_unconfirmed',
})


def _routing_model_usable(selection, requires_images):
    capabilities = selection.get('model_capabilities') or {}
    modalities = capabilities.get('input_modalities') or []
    limits = selection.get('execution_limits') or {}
    output = limits.get('max_output') or selection.get('default_max_tokens') or capabilities.get('max_output_tokens')
    window = limits.get('context_budget') or selection.get('context_window') or capabilities.get('context_window')
    return (bool(selection.get('native_source_version')) and capabilities.get('verified') is True
            and 'text' in modalities and limits.get('allow_text') is not False
            and type(output) is int and output > 0
            and (window is None or type(window) is int and window > output)
            and (not requires_images or ('image' in modalities and limits.get('allow_images') is True)))


# Fixed diagnostic codes declared by model-bridge's errors, protocol, native and server paths.
_BRIDGE_ERROR_BODY_LIMIT = 16 * 1024
_BRIDGE_ERROR_CODES = frozenset({
    'MODEL_BUDGET_UNAVAILABLE', 'MODEL_CAPABILITY_UNAVAILABLE', 'MODEL_INPUT_DISABLED', 'ABORTED', 'AUTH', 'BODY_TOO_LARGE', 'CLIENT_DISCONNECTED', 'CONTENT_ENCODING',
    'CONTENT_TYPE', 'CONTEXT_WINDOW_EXCEEDED', 'CREDENTIAL_MIGRATION_REQUIRED', 'ENV_READ_FAILED',
    'EXTERNAL_CONFIG', 'INCOMPLETE_STREAM', 'INITIALIZATION_TIMEOUT',
    'INVALID_ARGUMENTS', 'INVALID_BUNDLE', 'INVALID_CAPACITY', 'INVALID_CATALOG', 'INVALID_CONNECTION',
    'INVALID_CONTROL_TOKEN', 'INVALID_CREDENTIAL', 'INVALID_DEADLINE', 'INVALID_JSON',
    'INVALID_MODEL_OUTPUT', 'INVALID_PATCH', 'INVALID_PORT', 'INVALID_PRODUCT_ROOT',
    'INVALID_PROFILE', 'INVALID_REQUEST', 'INVALID_ROUTE', 'INVALID_SETTINGS',
    'INVALID_STARTUP_CAPACITY', 'INVALID_TOKEN', 'MODEL_OVERRIDE', 'METHOD_NOT_ALLOWED',
    'MISSING_CREDENTIAL', 'MISSING_MAIN_MODEL', 'MISSING_NATIVE_SERVICE', 'MISSING_PROVIDER',
    'NATIVE_FAILURE', 'NO_ADAPTER', 'NOT_FOUND', 'OUTPUT_TOO_LARGE',
    'PRIVATE_ROUTE_FORBIDDEN', 'QUEUE_FULL', 'QUEUE_TIMEOUT', 'QUOTA_EXCEEDED', 'RATE_LIMIT',
    'SNAPSHOT_CONSUMED', 'MODEL_SNAPSHOT_CHANGED', 'STOPPING', 'TIMEOUT', 'TRANSPORT', 'UNAUTHORIZED',
    'UNSUPPORTED_COMPOSITION', 'UNSUPPORTED_CONNECTION_PROVIDER', 'UNSUPPORTED_CONTENT',
    'UNSUPPORTED_CREDENTIAL_SOURCE', 'UNSUPPORTED_OPTION',
    'UNSUPPORTED_REASONING_EFFORT', 'UNSUPPORTED_REQUEST_LIMIT',
    'REQUEST_EXTENSION', 'EMPTY_RESPONSE', 'MALFORMED_RESPONSE', 'STREAM_CLOSED', 'SERVER',
    'UPSTREAM_FAILED',
} | {f'UPSTREAM_HTTP_{status}' for status in range(400, 600)})
_HOST_DIAGNOSTIC_CODES = frozenset({
    'cancelled', 'request_timeout', 'model_bridge_rejected', 'model_stream_incomplete',
    'model_response_invalid', 'model_routing_unconfirmed', 'model_transport_failed',
    'invalid_model_output', 'output_too_large', 'invalid_model_request',
    'model_callback_failed', 'model_request_too_large', 'context_window_exceeded', 'model_request_limit_exhausted',
} | {code.lower() for code in _BRIDGE_ERROR_CODES})


class HostModelError(ValueError):
    """Only fixed diagnostic codes, never network/body/credential exception text."""

    def __init__(self, code, *, http_status=None, bridge_code=None, bridge_param=None):
        super().__init__(code)
        self.http_status = http_status
        self.bridge_code = bridge_code
        self.bridge_param = bridge_param


def _safe_bridge_error_code(raw):
    try:
        payload = json.loads(raw.decode('utf-8'))
    except (ValueError, UnicodeError, AttributeError):
        return 'unknown'
    error = payload.get('error') if isinstance(payload, dict) else None
    code = error.get('code') if isinstance(error, dict) else None
    return code if isinstance(code, str) and code in _BRIDGE_ERROR_CODES else 'unknown'



def _safe_bridge_error_param(raw):
    """Fixed protocol paths only; arbitrary extension keys may contain secrets."""
    try:
        payload = json.loads(raw.decode('utf-8'))
        error = payload.get('error') if isinstance(payload, dict) else None
        param = error.get('param') if isinstance(error, dict) else None
    except (ValueError, UnicodeError, AttributeError):
        return None
    if not isinstance(param, str) or len(param) > 120:
        return None
    if re.fullmatch(r'messages(?:\.\d{1,4}(?:\.(?:role|content|tool_call_id|reasoning_content|tool_calls(?:\.(?:id|type|function(?:\.(?:name|arguments))?))?))?)?', param):
        return param
    if re.fullmatch(r'output\.tool_call\.arguments\.(?:json_syntax|not_object)\.(?:stop|tool_calls|max_tokens|content_filter)', param):
        return param
    if param in {'model','tools','tools.type','tools.function.name','tools.function.description',
                 'tools.function.parameters','tools.function.strict','tool_choice','response_format',
                 'response_format.type','response_format.json_schema','temperature','max_tokens',
                 'max_completion_tokens','n','stream','stop',
                 'output.finish_reason','output.block_type','output.tool_call.identity',
                 'output.tool_call.arguments','output.tool_call.duplicate_id','output.tool_choice',
                 'output.json','output.usage'}:
        return param
    return None

def _remaining(deadline, clock, cancel):
    if cancel is not None and cancel.is_set():
        raise HostModelError('cancelled')
    if isinstance(deadline, bool) or not isinstance(deadline, (int, float)) or not math.isfinite(deadline):
        raise HostModelError('invalid_deadline')
    remaining = deadline - clock()
    if remaining <= 0 or int(remaining * 1000) <= 0:
        raise HostModelError('request_timeout')
    return min(remaining, 350)


def _http_json(url, headers, payload, *, deadline, cancel_event, clock, response_limit=None, method="POST", on_frame=None):
    """One HTTP attempt. Cancellation interrupts the actual request socket."""
    deadline = min(deadline, clock() + 350)
    parsed = urlsplit(url)
    conn = http.client.HTTPConnection(parsed.hostname, parsed.port,
                                      timeout=_remaining(deadline, clock, cancel_event))
    finished = threading.Event()
    interrupted = threading.Event()
    lock = threading.Lock()
    cancellation_socket = []
    outcome = []
    resource = None

    def stop():
        interrupted.set()
        with lock:
            for peer in cancellation_socket:
                try:
                    peer.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
        conn.close()

    def work():
        peer = None
        try:
            _remaining(deadline, clock, cancel_event)
            conn.connect()
            # A duplicate stays valid even if HTTPResponse detaches a close socket.
            peer = conn.sock.dup()
            with lock:
                cancellation_socket.append(peer)
            if interrupted.is_set():
                return
            remaining = _remaining(deadline, clock, cancel_event)
            conn.sock.settimeout(remaining)
            current_headers = {**headers, 'X-DSH-Execution-Timeout-Ms': str(int(remaining * 1000))}
            conn.request(method, parsed.path, body=payload, headers=current_headers)
            response = conn.getresponse()
            if response.status != 200:
                status = response.status
                code = 'model_bridge_rejected'
                bridge_param = None
                try:
                    raw_error = response.read(_BRIDGE_ERROR_BODY_LIMIT + 1)
                    if len(raw_error) <= _BRIDGE_ERROR_BODY_LIMIT:
                        bridge_code = _safe_bridge_error_code(raw_error)
                        if bridge_code == 'UNSUPPORTED_REQUEST_LIMIT': code = 'unsupported_request_limit'
                        bridge_param = _safe_bridge_error_param(raw_error)
                        try:
                            detail = json.loads(raw_error)
                            error = detail.get('error') if isinstance(detail, dict) else None
                            reported = error.get('code') if isinstance(error, dict) else None
                            allowed = {'TIMEOUT': 'request_timeout', 'CLIENT_DISCONNECTED': 'cancelled',
                                       'INVALID_MODEL_OUTPUT': 'invalid_model_output',
                                       'OUTPUT_TOO_LARGE': 'output_too_large',
                                       'UPSTREAM_FAILED': 'upstream_failed', 'UNSUPPORTED_REQUEST_LIMIT': 'unsupported_request_limit'}
                            if isinstance(reported, str):
                                code = allowed.get(reported, code)
                                if 400 <= status <= 599 and reported == f'UPSTREAM_HTTP_{status}':
                                    code = f'upstream_http_{status}'
                        except (ValueError, UnicodeError):
                            pass
                    else:
                        bridge_code = 'unknown'
                except Exception:
                    bridge_code = 'unknown'
                logging.getLogger(__name__).warning(
                    'model bridge rejected request: http_status=%d bridge_code=%s bridge_param=%s',
                    status, bridge_code, bridge_param or 'unavailable')
                outcome.append(('error', code, status, bridge_code, bridge_param))
            else:
                if on_frame is not None:
                    if response.getheader('Content-Type', '').split(';')[0].strip().lower() != 'application/x-ndjson':
                        raise HostModelError('model_response_invalid')
                    total = 0
                    result = None
                    while True:
                        _remaining(deadline, clock, cancel_event)
                        raw = response.readline(4 * 1024 * 1024 + 1)
                        if not raw:
                            break
                        total += len(raw)
                        if len(raw) > 4 * 1024 * 1024 or total > 16 * 1024 * 1024:
                            raise HostModelError('model_response_invalid')
                        if not raw.endswith(b'\n'):
                            raise HostModelError('model_response_invalid')
                        try:
                            frame = json.loads(raw)
                        except (ValueError, UnicodeError):
                            raise HostModelError('model_response_invalid') from None
                        value = on_frame(frame)
                        if value is not None:
                            result = value
                    if result is None:
                        raise HostModelError('model_stream_incomplete')
                    outcome.append(('ok', result))
                    return
                raw = response.read() if response_limit is None else response.read(response_limit+1)
                if response_limit is not None and len(raw)>response_limit:
                    raise HostModelError('model_response_invalid')
                try:
                    result = json.loads(raw)
                except (ValueError, UnicodeError):
                    raise HostModelError('model_response_invalid') from None
                if not isinstance(result, dict):
                    raise HostModelError('model_response_invalid')
                outcome.append(('ok', result))
        except HostModelError as error:
            outcome.append(('error', str(error), error.http_status, error.bridge_code, error.bridge_param))
        except Exception:
            outcome.append(('error', 'model_transport_failed', None, None))
        finally:
            conn.close()
            with lock:
                if peer is not None:
                    cancellation_socket.remove(peer)
                    peer.close()
            if resource is not None:resource.release()
            finished.set()

    from dsh_plugin_runtime.public_services import current_service_binding
    binding=current_service_binding()
    if binding is not None:resource=binding.retain(lambda retained:stop())
    context = copy_context()
    worker = threading.Thread(target=lambda: context.run(work), name='host-model-request', daemon=True)
    try:worker.start()
    except BaseException:
        if resource is not None:resource.release()
        raise
    try:
        while not finished.wait(min(.025, _remaining(deadline, clock, cancel_event))):
            pass
        _remaining(deadline, clock, cancel_event)
        if not outcome or outcome[0][0] != 'ok':
            failure = outcome[0] if outcome else ('error', 'model_transport_failed', None, None)
            raise HostModelError(failure[1], http_status=failure[2], bridge_code=failure[3],
                                 bridge_param=failure[4] if len(failure)>4 else None)
        return outcome[0][1]
    except HostModelError:
        stop()
        worker.join(.5)
        raise


_IDENTITY_DIAGNOSTIC_TOOLS = frozenset({
    'read_office', 'create_office', 'edit_office', 'document_help', 'review_office',
    'save_file', 'find_files', 'search_file', 'analyze_sheet', 'correct_input',
    'ask_user', 'read_conversation_history', 'read_project_doc', 'find_business_tools',
    'use_resource', 'use_capability', 'update_analysis', 'register_conversation_targets',
})


class _ToolIdentityObservation:
    """Bounded classifications of normalized chunks; never retain raw IDs or unknown names."""
    def __init__(self, request):
        self.offered = self.function_names(request.get('tools'))
        messages = request.get('messages')
        self.history = set()
        for message in messages if isinstance(messages, list) else []:
            if isinstance(message, dict):
                self.history.update(self.function_names(message.get('tool_calls')) & _IDENTITY_DIAGNOSTIC_TOOLS)
        self.observed = {}
        self.finished = set()
        self.truncated = False

    @staticmethod
    def function_names(rows):
        if not isinstance(rows, list): return set()
        return {row['function']['name'] for row in rows
                if isinstance(row, dict) and isinstance(row.get('function'), dict)
                and isinstance(row['function'].get('name'), str)}

    @staticmethod
    def field_state(value, field):
        if field not in value: return 'missing'
        if not isinstance(value[field], str): return 'non_string'
        return 'present_string' if value[field] else 'empty'

    def observe(self, chunk):
        final = chunk.get('type') == 'block-end'
        value = chunk.get('block') if final else chunk
        if not isinstance(value, dict) or (value.get('type') != 'tool-call' if final
                                          else chunk.get('type') != 'tool-call-delta'):
            return
        index = chunk.get('index')
        if type(index) is not int or not 0 <= index <= 1023:
            self.truncated = True
            return
        if index in self.finished: return
        if index not in self.observed and len(self.observed) >= 32:
            self.truncated = True
            return
        row = self.observed.setdefault(index, {
            'returned_known_tool': None, 'name_state': 'missing', 'id_state': 'missing',
            'name_seen_in_history': False, 'saw_offered_name_before_final': False,
        })
        # Match the installed BlockAssembler: every delta replaces ID, nonempty name
        # replaces partial name, and block-end's full block is authoritative.
        row['id_state'] = self.field_state(value, 'id')
        if final or value.get('name'):
            state = self.field_state(value, 'name')
            name = value.get('name')
            if state == 'present_string':
                state = ('offered' if name in self.offered else 'known_unoffered'
                         if name in _IDENTITY_DIAGNOSTIC_TOOLS else 'other_unoffered')
            row.update(name_state=state,
                       returned_known_tool=name if isinstance(name, str) and name in _IDENTITY_DIAGNOSTIC_TOOLS else None,
                       name_seen_in_history=isinstance(name, str) and name in self.history)
            if not final and state == 'offered': row['saw_offered_name_before_final'] = True
        if final: self.finished.add(index)

    def summary(self):
        return {'exposed_known_tools': sorted(self.offered & _IDENTITY_DIAGNOSTIC_TOOLS),
                'exposed_other_count': len(self.offered - _IDENTITY_DIAGNOSTIC_TOOLS),
                'observed': [dict(row) for row in self.observed.values()],
                'truncated': self.truncated}


_WITHDRAWN_DISCOVERY_TOOLS = frozenset({'read_project_doc', 'find_business_tools',
                                      'find_files', 'use_resource', 'use_capability'})
_native_withdrawn_feedback = ContextVar('native_withdrawn_feedback', default=())


@contextmanager
def native_tool_rejection_feedback(request, allowed_names):
    """Private actual SDK callback only: refusal transport is never tool authorization."""
    names = tuple(sorted(_ToolIdentityObservation(request).history &
                         _WITHDRAWN_DISCOVERY_TOOLS - set(allowed_names)))
    token = _native_withdrawn_feedback.set(names)
    try:
        yield
    finally:
        _native_withdrawn_feedback.reset(token)


class _HostStream:
    """Validate private frames; release executable/terminal blocks only after receipt validation."""
    def __init__(self, session, callback, request):
        self.session = session
        self.callback = callback
        self.tool_identity = _ToolIdentityObservation(request)
        service = session._service
        route = session._selection['route']
        self.secrets = [v for v in (service._public_token, service._control_token,
                        route.get('api_key') if route else None,
                        route.get('api_base') if route else None) if v]
        self.phase = 'start'
        self.start = None
        self.pending = []
        self.tails = {}
        self.terminal = False
        self.hold = False
        self.final_result = None

    def _safe(self, value):
        try:
            raw = json.dumps(value, ensure_ascii=False, allow_nan=False)
        except Exception:
            raise HostModelError('model_response_invalid') from None
        if any(secret in raw for secret in self.secrets):
            raise HostModelError('model_secret_response')

    def _start(self, frame):
        self._safe(frame)
        snapshot = frame.get('model_snapshot')
        routing = frame.get('routing')
        route = self.session._selection['route']
        if type(frame.get('schema_version')) is not int or frame['schema_version'] != 1 or not isinstance(snapshot, dict) or not isinstance(routing, dict):
            raise HostModelError('model_response_invalid')
        model = snapshot.get('resolved_model', snapshot.get('model'))
        provider = route.get('provider') if route else 'deepseek-official'
        if (provider not in {'deepseek-official', 'glm-official', 'openai-compatible'}
                or snapshot.get('provider') != provider or not isinstance(model, str) or not model):
            raise HostModelError('model_routing_unconfirmed')
        if route:
            expected = {'configuration_revision': route['configuration_revision'],
                        'requested_model': route['id'], 'resolved_model': route['model']}
            if model != route['model'] or any(routing.get(k) != v for k, v in expected.items()):
                raise HostModelError('model_routing_unconfirmed')
            if 'connection_source' in routing and routing['connection_source'] != route.get('connection_source', 'tenant_override'):
                raise HostModelError('model_routing_unconfirmed')
        version = snapshot.get('native_source_version')
        if version is not None and (not isinstance(version, str) or not re.fullmatch(r'native-v1:[a-f0-9]{64}', version)):
            raise HostModelError('model_routing_unconfirmed')
        if not route and not version:
            raise HostModelError('model_routing_unconfirmed')
        self.start = deepcopy(frame)
        self.phase = 'chunks'

    def frame(self, frame):
        if not isinstance(frame, dict) or self.phase == 'result':
            raise HostModelError('model_response_invalid')
        kind = frame.get('type')
        if kind == 'error':
            raw = json.dumps({'error': frame.get('error')}).encode()
            code = _safe_bridge_error_code(raw)
            mapped = {'TIMEOUT': 'request_timeout', 'CLIENT_DISCONNECTED': 'cancelled',
                      'ABORTED': 'cancelled', 'INVALID_MODEL_OUTPUT': 'invalid_model_output',
                      'OUTPUT_TOO_LARGE': 'output_too_large', 'INCOMPLETE_STREAM': 'model_stream_incomplete',
                      'UPSTREAM_FAILED': 'upstream_failed'}
            if code.startswith('UPSTREAM_HTTP_'):
                raise HostModelError(code.lower(), http_status=int(code.rsplit('_', 1)[1]),
                                     bridge_code=code, bridge_param=_safe_bridge_error_param(raw))
            raise HostModelError(mapped.get(code, 'model_bridge_rejected'), bridge_code=code,
                                 bridge_param=_safe_bridge_error_param(raw))
        if self.phase == 'start':
            if kind != 'start':
                raise HostModelError('model_response_invalid')
            self._start(frame)
            return None
        if kind == 'result':
            if not self.terminal or not isinstance(frame.get('result'), dict):
                raise HostModelError('model_stream_incomplete')
            self.phase = 'result'
            result = frame['result']
            self.final_result = result
            self._safe(result)
            snapshot = result.get('model_snapshot')
            start = self.start['model_snapshot']
            if start.get('native_source_version') and not isinstance(snapshot, dict):
                raise HostModelError('model_routing_unconfirmed')
            if isinstance(snapshot, dict):
                if (snapshot.get('provider') != start['provider'] or
                    snapshot.get('model', snapshot.get('resolved_model')) != start.get('resolved_model', start.get('model')) or
                    snapshot.get('native_source_version') != start.get('native_source_version')):
                    raise HostModelError('model_routing_unconfirmed')
            routing = result.get('routing')
            if self.session._selection['route'] and (not isinstance(routing, dict) or any(
                routing.get(key) != self.start['routing'].get(key) for key in
                ('configuration_revision', 'requested_model', 'resolved_model', 'connection_source')
            )):
                raise HostModelError('model_routing_unconfirmed')
            return result
        if kind != 'chunk' or self.terminal:
            raise HostModelError('model_response_invalid')
        chunk = frame.get('chunk')
        if not isinstance(chunk, dict) or chunk.get('type') not in {
            'block-start', 'text-delta', 'reasoning-delta', 'tool-call-delta', 'block-end', 'usage', 'finish'}:
            raise HostModelError('model_response_invalid')
        self._safe(chunk)
        self.tool_identity.observe(chunk)
        kind = chunk['type']
        if kind in {'text-delta', 'reasoning-delta', 'tool-call-delta'}:
            field = 'argumentsDelta' if kind == 'tool-call-delta' else 'text'
            text = chunk.get(field)
            if not isinstance(text, str) or type(chunk.get('index')) is not int or chunk['index'] < 0:
                raise HostModelError('model_response_invalid')
            lane = (chunk['index'], kind)
            value = self.tails.get(lane, '') + text
            if any(secret in value for secret in self.secrets):
                raise HostModelError('model_secret_response')
            maximum = max(map(len, self.secrets))
            self.tails[lane] = value[-maximum:]
        if kind in {'block-end', 'finish'}:
            self.hold = True
        if kind == 'finish':
            self.terminal = True
        self.pending.append(deepcopy(chunk))
        ambiguous = any(value.endswith(secret[:n]) for value in self.tails.values()
                        for secret in self.secrets for n in range(1, len(secret)))
        if not ambiguous and not self.hold:
            self.flush()
        return None

    def flush(self):
        for chunk in self.pending:
            _remaining(self.deadline, self.session._service._clock, self.cancel_event)
            try:
                self.callback(deepcopy(chunk))
            except Exception:
                raise HostModelError('model_stream_callback_failed') from None
        self.pending.clear()






class HostModelService:
    """Host-only factory. Private configuration is never an SDK service object."""
    def __init__(self, store_factory, base_url, *, api_key, control_token=None,
                 clock=time.monotonic, transport=None, rules=None, principal_for=None, archive=None):
        try:
            parsed = urlsplit(base_url)
            valid = (parsed.scheme == 'http' and parsed.hostname in ('127.0.0.1', 'localhost', '::1')
                     and parsed.port and not parsed.username and not parsed.password
                     and not parsed.query and not parsed.fragment and parsed.path.rstrip('/') == '/v1')
        except (ValueError, TypeError):
            valid = False
        if not valid or not isinstance(api_key, str) or not api_key:
            raise HostModelError('model_bridge_unavailable')
        origin = f'{parsed.scheme}://{parsed.netloc}'
        self._store_factory = store_factory
        self._rules = rules
        self._principal_for = principal_for
        self._managed_owner = None
        self._public_url = origin + '/v1/chat/completions'
        self._private_url = origin + '/runtime/completions'
        self._stream_url = origin + '/runtime/stream'
        self._selection_url = origin + '/runtime/selection'
        self._budget_url = origin + '/runtime/capacity'
        self._public_token = api_key
        self._control_token = control_token
        self._clock = clock
        self._transport = transport or _http_json
        self._receipt_recorder = None
        self._archive = archive

    def principal_for(self, tenant_id, account_id, principal=None):
        from dsh_plugin_runtime.host import Principal
        from dsh_plugin_runtime.adapters import principal_from_account
        from dataclasses import replace
        if not callable(self._principal_for):raise HostModelError('model_identity_unavailable')
        try:
            account=self._principal_for(account_id)
            actor=principal_from_account(account)
        except Exception:raise HostModelError('model_identity_unavailable') from None
        if (actor.tenant_id,actor.account_id)!=(tenant_id,account_id):raise HostModelError('model_identity_unavailable')
        if principal is not None:
            if not isinstance(principal,Principal) or (principal.tenant_id,principal.account_id)!=(tenant_id,account_id):raise HostModelError('model_identity_conflict')
            actor=replace(actor,permissions=actor.permissions & principal.permissions,client_context=principal.client_context)
        return actor

    def _store_for(self, tenant_id, account_id, principal=None):
        from copy import copy
        actor=self.principal_for(tenant_id,account_id,principal)
        source=self._store_factory()
        store=copy(source)
        store.principal=actor
        if self._rules is not None:store.rules=self._rules
        return store,actor

    def set_receipt_recorder(self, recorder):
        if recorder is not None and not callable(recorder):
            raise HostModelError("model_recorder_invalid")
        self._receipt_recorder = recorder

    def execution_budget(self, tenant_id, account_id, *, deadline, cancel_event=None, principal=None):
        """Read applied bridge limits; this never grants a new execution scope."""
        self.open_session(tenant_id, account_id=account_id, principal=principal)
        value = _http_json(self._budget_url, {'Authorization':'Bearer '+self._public_token}, None,
                           deadline=deadline, cancel_event=cancel_event, clock=self._clock,
                           response_limit=8192, method='GET')
        _remaining(deadline, self._clock, cancel_event)
        limits = {}
        for key, maximum in (('queueTimeoutMs',300000), ('timeoutMs',350000)):
            number = value.get(key) if isinstance(value, dict) else None
            if type(number) is not int or not 1000 <= number <= maximum:
                raise HostModelError('model_budget_unavailable')
            limits[key] = number
        version = hashlib.sha256(json.dumps(limits, sort_keys=True, separators=(',',':')).encode()).hexdigest()
        return {'schema_version':1, 'source':'applied_model_bridge',
                'queue_seconds':limits['queueTimeoutMs']/1000,
                'request_seconds':limits['timeoutMs']/1000,
                'execution_seconds':min(sum(limits.values())/1000,350),
                'version':'budget-v1:'+version}

    def resolve_capabilities(self, route, *, deadline, cancel_event=None):
        """Host-only candidate connection preview; never dispatch a completion or read the catalog."""
        if not isinstance(route, dict) or not all(isinstance(route.get(k), str) and route[k] for k in ('id','provider','model')):
            raise HostModelError('invalid_model_request')
        candidate=deepcopy(route)
        candidate.pop('execution_limits',None)
        candidate.pop('model_capabilities',None)
        probe=HostModelSession(self, {'route':candidate,'receipt':{}}, candidate['id'], '', '')
        facts=probe.selection(deadline=deadline,cancel_event=cancel_event)
        if not facts.get('native_source_version'):
            raise HostModelError('model_routing_unconfirmed')
        capabilities=deepcopy(facts.get('model_capabilities'))
        if capabilities is not None:
            capabilities['source_version']=facts['native_source_version']
        return {'model_capabilities':capabilities,'model_capacity':deepcopy(probe._model_capacity),
                'native_source_version':facts['native_source_version']}

    def native_source_for(self, item, catalog_revision, *, deadline, cancel_event=None):
        """Discover a trusted product binding without tenant credentials or completion."""
        _remaining(deadline, self._clock, cancel_event)
        if (not isinstance(item, dict) or item.get('provider') != 'deepseek-official'
                or not all(isinstance(item.get(k), str) and item[k] for k in ('id', 'model'))
                or type(catalog_revision) is not int or catalog_revision < 0):
            raise HostModelError('model_source_unavailable')
        if (not isinstance(self._control_token, str) or not self._control_token
                or self._control_token == self._public_token):
            raise HostModelError('model_control_unavailable')
        route = {k: item[k] for k in ('id', 'provider', 'model')}
        route.update(configuration_revision=catalog_revision, connection_source='product')
        value = _http_json(self._selection_url,
            {'Authorization': 'Bearer ' + self._control_token, 'Content-Type': 'application/json'},
            json.dumps({'request': {'model': item['id']}, 'route': route}).encode(),
            deadline=deadline, cancel_event=cancel_event, clock=self._clock, response_limit=8192)
        _remaining(deadline, self._clock, cancel_event)
        expected = {'source_ref': 'product:deepseek-official', 'kind': 'product',
            'provider': 'deepseek-official', 'protocol': 'openai-chat', 'scope': 'product'}
        source = value.get('native_source') if isinstance(value, dict) else None
        if (not isinstance(source, dict) or any(source.get(k) != v for k, v in expected.items())
                or source.get('configured') is not True or source.get('available') is not True
                or not isinstance(source.get('source_revision'), str)
                or not re.fullmatch(r'native-binding-v1:[0-9a-f]{64}', source['source_revision'])
                or value.get('provider') != item['provider'] or value.get('resolved_model') != item['model']):
            raise HostModelError('model_source_unavailable')
        try:
            capabilities = model_capabilities_snapshot(value.get('model_capabilities'))
        except Exception:
            raise HostModelError('model_source_unavailable') from None
        if capabilities is None:
            raise HostModelError('model_source_unavailable')
        aliases = source.get('model_aliases', {})
        if (not isinstance(aliases, dict) or len(aliases) > 16 or
                any(not all(isinstance(value, str) and 1 <= len(value) <= 160 and
                    re.fullmatch(r'[A-Za-z0-9._:/-]+', value) and '://' not in value for value in (old, current))
                    or old == current or current in aliases for old, current in aliases.items())):
            raise HostModelError('model_source_unavailable')
        return {**expected, 'source_revision': source['source_revision'], 'configured': True,
            'available': True, 'models': [item['model']], 'capabilities': {item['model']: capabilities},
            **({'model_aliases': dict(aliases)} if aliases else {})}

    def native_sources(self, tenant_id, *, deadline, cancel_event=None):
        if not isinstance(tenant_id, str) or tenant_id != '' and not tenant_id.strip():
            raise HostModelError('model_identity_unavailable')
        snapshot = self._store_factory().snapshot(tenant_id)
        sources = {}
        for item in snapshot['items']:
            if (item.get('provider') != 'deepseek-official' or item.get('enabled') is False
                    or 'chat' not in item.get('capabilities', ['chat'])):
                continue
            source = self.native_source_for(item, snapshot['revision'], deadline=deadline, cancel_event=cancel_event)
            previous = sources.get(source['source_ref'])
            if previous is None:
                sources[source['source_ref']] = source
                continue
            if (previous['source_revision'] != source['source_revision'] or
                    previous.get('model_aliases', {}) != source.get('model_aliases', {})):
                raise HostModelError('model_source_unavailable')
            for model in source['models']:
                if model in previous['capabilities'] and previous['capabilities'][model] != source['capabilities'][model]:
                    raise HostModelError('model_source_unavailable')
                if model not in previous['models']:
                    previous['models'].append(model)
                previous['capabilities'][model] = source['capabilities'][model]
        return sources

    def inspect_selection(self, selection, *, tenant_id, account_id, deadline, cancel_event):
        """Read bridge metadata for a host-resolved snapshot without another store read."""
        if not all(isinstance(value, str) and value.strip() for value in (tenant_id, account_id)):
            raise HostModelError('model_identity_unavailable')
        return HostModelSession(self, deepcopy(selection), None, tenant_id, account_id).selection(
            deadline=deadline, cancel_event=cancel_event)

    def open_session(self, tenant_id, *, account_id, requested_model=None, purpose=None, consumer=None,
                     principal=None, routing_intent=None, requires_images=False, deadline=None,
                     cancel_event=None):
        if not all(isinstance(value, str) and value.strip() for value in (tenant_id, account_id)):
            raise HostModelError('model_identity_unavailable')
        try:
            store,actor=self._store_for(tenant_id,account_id,principal)
            def native_source(item, revision):
                lookup_deadline = self._clock()+5
                if deadline is not None:
                    lookup_deadline = min(lookup_deadline, deadline)
                return self.native_source_for(item, revision, deadline=lookup_deadline, cancel_event=cancel_event)

            if routing_intent is not None and requested_model is None:
                return self._open_routed_session(store, actor, routing_intent, requires_images,
                                                 tenant_id, account_id, purpose, consumer,
                                                 native_source, deadline, cancel_event)
            selection = resolve_model(store, tenant_id, requested_model=requested_model,
                                      purpose=purpose,consumer=consumer,native_source_resolver=native_source)
        except ModelCatalogError as error:
            raise HostModelError(error.code) from None
        except HostModelError:
            raise
        except Exception:
            raise HostModelError('model_configuration_unavailable') from None
        return HostModelSession(self, deepcopy(selection), requested_model, tenant_id, account_id, principal=actor)

    def _open_routed_session(self, store, actor, intent, requires_images, tenant_id, account_id,
                             purpose, consumer, native_source, deadline, cancel_event):
        _remaining(deadline,self._clock,cancel_event)
        snapshot = store.snapshot(tenant_id)
        entry = snapshot['entry']
        purposes = entry.get('purposes')
        candidate = purposes.get('complex') if isinstance(purposes, dict) else None
        if (entry.get('smart_routing') is True and isinstance(candidate,str)
                and candidate.strip() and candidate.strip() not in MAIN_ALIASES):
            try:
                selection = resolve_model(store,tenant_id,requested_model=candidate,purpose=purpose,
                    consumer=consumer,native_source_resolver=native_source,_snapshot=snapshot)
                selection['receipt']['source'] = 'smart_' + intent
                session = HostModelSession(self,deepcopy(selection),None,tenant_id,account_id,principal=actor)
                if _routing_model_usable(session.selection(deadline=deadline,cancel_event=cancel_event),requires_images):
                    return session
            except (ModelCatalogError,HostModelError) as error:
                if getattr(error,'code',str(error)) not in _UNAVAILABLE_ENHANCEMENT:
                    raise
        research = intent == 'confirmed_research'
        try:
            baseline = resolve_model(store,tenant_id,purpose=purpose,consumer=consumer,
                native_source_resolver=native_source,_snapshot=snapshot)
            session = HostModelSession(self,deepcopy(baseline),None,tenant_id,account_id,principal=actor)
            if research and not _routing_model_usable(
                    session.selection(deadline=deadline,cancel_event=cancel_event),requires_images):
                raise HostModelError('model_unavailable')
            return session
        except (ModelCatalogError,HostModelError) as error:
            if research and getattr(error,'code',str(error)) in _UNAVAILABLE_ENHANCEMENT:
                raise HostModelError('model_unavailable') from None
            raise


class HostModelSession:
    """One host-owned logical turn; only safe metadata is public."""
    def __init__(self, service, selection, requested_model, tenant_id, account_id, *, principal=None):
        self._service = service
        self._principal = principal
        self._selection = selection
        self._requested_model = requested_model
        self._identity = (tenant_id, account_id)
        self._consumer = 'model-unknown'
        self._model_capacity = None
        self._capabilities_frozen = False
        self._frozen_selection = None
        self._execution_limits=execution_limits_snapshot(selection.get("execution_limits"))
        self._model_capabilities=model_capabilities_snapshot(selection.get("model_capabilities"))

    @property
    def metadata(self):
        receipt = deepcopy(self._selection['receipt'])
        route = self._selection['route']
        if route:
            receipt['provider'] = route['provider']
        if self._execution_limits is not None:receipt.update(execution_limits=deepcopy(self._execution_limits),policy_revision=self._execution_limits['policy_revision'],policy_hash=self._execution_limits['policy_hash'])
        if self._model_capabilities is not None:receipt['model_capabilities']=deepcopy(self._model_capabilities)
        return receipt

    def _native_receipt(self, value):
        if not isinstance(value,dict):return {}
        facts=public_model_receipt(value)
        route=self._selection['route']
        if (facts.get('provider') not in {'deepseek-official','glm-official','openai-compatible'} or not facts.get('resolved_model')
            or 'native_source_version' not in facts
            or route and (facts['provider']!=route['provider'] or facts['resolved_model']!=route['model'])):
            return {}
        return {key:facts[key] for key in ('provider','resolved_model','native_source_version',
            'context_window','default_max_tokens','model_capabilities') if key in facts}

    def selection(self, *, deadline, cancel_event):
        service=self._service
        _remaining(deadline,service._clock,cancel_event)
        if self._frozen_selection is not None:
            return deepcopy(self._frozen_selection)
        facts=public_model_receipt(self.metadata)
        token=service._control_token
        if not isinstance(token,str) or not token or token==service._public_token:
            raise HostModelError('model_control_unavailable')
        route=self._selection['route']
        envelope={'request':{'model':route['id'] if route else 'main'}}
        if route:
            envelope['route']=deepcopy(route)
            # Stored discovery versions are historical for every provider.
            # Refresh current facts before freezing a new turn after restart.
            envelope['route'].pop('model_capabilities',None)
        _remaining(deadline,service._clock,cancel_event)
        value=_http_json(service._selection_url,{'Authorization':'Bearer '+token,'Content-Type':'application/json'},
            json.dumps(envelope).encode(),deadline=deadline,cancel_event=cancel_event,clock=service._clock,response_limit=8192)
        _remaining(deadline,service._clock,cancel_event)
        native=self._native_receipt(value)
        self._capabilities_frozen=bool(native.get('native_source_version'))
        # Withdrawn or newly unknown facts must not survive in old receipts.
        for key in ('model_capabilities','context_window','default_max_tokens'):
            facts.pop(key,None)
        facts.update(native)
        self._model_capabilities=native.get('model_capabilities')
        self._model_capacity=None
        if route:
            route.pop('model_capabilities',None)
            if self._model_capabilities is not None:
                route['model_capabilities']={**deepcopy(self._model_capabilities),'source_version':native['native_source_version']}
        if 'context_window' in native:
            self._model_capacity = {key:native[key] for key in (
                'context_window','default_max_tokens','native_source_version') if key in native}
        facts['cacheable']=bool(native and 'configuration_revision' in facts)
        if self._capabilities_frozen:
            self._frozen_selection=deepcopy(facts)
        return facts

    def stream(self, body, *, deadline, cancel_event=None, on_chunk, principal=None):
        """Synchronously deliver safe native chunks, then return the complete host envelope."""
        if not callable(on_chunk):
            raise HostModelError('invalid_model_request')
        return self.complete(body, deadline=deadline, cancel_event=cancel_event, _on_chunk=on_chunk, principal=principal)

    def complete(self, body, *, deadline, cancel_event=None, _on_chunk=None, principal=None):
        from .interaction_archive import ArchiveBinding, archive_scope, current_archive
        archive = getattr(self._service, "_archive", None)
        parent = current_archive()
        if parent is not None and parent.identity != self._identity:
            parent = None
        options = dict(deadline=deadline, cancel_event=cancel_event, _on_chunk=_on_chunk, principal=principal)
        if parent is not None or archive is None:
            with archive_scope(parent):
                return self._complete(body, **options)
        actor = self._service.principal_for(*self._identity,
            principal=self._principal if principal is None else principal)
        from uuid import uuid4
        from .model_observation import observation_context
        observed = observation_context()
        links = {"scenario": self._consumer, "run_id": observed.get("run_id"),
                 "conversation_id": observed.get("conversation_id"), "job_id": observed.get("background_job_id")}
        rid = archive.receive(tenant=actor.tenant_id, account_id=actor.account_id, source="host_model",
                              request_id=uuid4().hex, input=body, links=links)
        binding = ArchiveBinding(archive, rid, *self._identity)
        def close_archive(status, output):
            try:
                archive.finish(rid, status=status, output=output)
            except Exception as error:
                from .model_observation import mark_observation_failure
                import logging
                mark_observation_failure()
                logging.getLogger(__name__).error("model archive finish unavailable receipt=%s error=%s",
                                                  rid, type(error).__name__)
        with binding.executing(), archive_scope(binding):
            try:
                result = self._complete(body, **options)
            except BaseException as error:
                code = str(error) if isinstance(error, HostModelError) else type(error).__name__
                state = ("cancelled" if code == "cancelled" else "timeout" if "timeout" in code
                         else "refused" if code in ("invalid_model_request","model_selection_conflict",
                             "model_identity_conflict","model_request_limit_reached") else "failed")
                close_archive(state, {"error": code})
                raise
            close_archive("completed", result)
            return result

    def _complete(self, body, *, deadline, cancel_event=None, _on_chunk=None, principal=None):
        service = self._service
        from .model_request_control import current_request_limit
        request_limit = current_request_limit()
        _remaining(deadline, service._clock, cancel_event)
        forbidden = {'api_key', 'api_base', 'route', 'tenant_id', 'account_id',
                     'selection_mode', 'configuration_revision', 'requested_model', 'purpose',
                     'model_capacity', 'context_window', 'default_max_tokens', 'native_source_version',
                     'single_request', 'model_request_limit','execution_limits','model_capabilities','policy_revision','policy_hash','budget_receipt'}
        if not isinstance(body, dict) or forbidden & body.keys():
            raise HostModelError('invalid_model_request')
        old_model = body.get('model')
        if old_model is not None and old_model not in MAIN_ALIASES:
            if self._requested_model is None or old_model != self._requested_model:
                raise HostModelError('model_selection_conflict')
        try:
            if self._selection['route'] is not None:
                try:
                    store,actor=service._store_for(*self._identity,principal=self._principal if principal is None else principal)
                    current=resolve_model(store, self._identity[0], requested_model=self._selection['receipt'].get('requested_model') or self._selection['route']['id'],
                        native_source_resolver=lambda item, revision: service.native_source_for(
                            item, revision, deadline=deadline, cancel_event=cancel_event))
                except HostModelError as error:
                    if str(error) in {'cancelled', 'request_timeout', 'invalid_deadline'}:
                        raise
                    raise HostModelError('model_snapshot_changed') from None
                except Exception:
                    raise HostModelError('model_snapshot_changed') from None
                # Ordinary policy/default edits apply next turn. Reauthorize the
                # frozen selected model, never substitute today's default/limits.
                # Actual connection identity and withdrawn permissions take effect
                # immediately; unrelated catalog/connection revisions do not.
                ignored={'configuration_revision','execution_limits','model_capabilities'}
                frozen_route={k:v for k,v in self._selection['route'].items() if k not in ignored}
                live_route=current.get('route')
                if (not isinstance(live_route,dict)
                    or {k:v for k,v in live_route.items() if k not in ignored}!=frozen_route
                    or (current.get('receipt') or {}).get('connection_id')!=self._selection['receipt'].get('connection_id')
                    or any((current.get('receipt') or {}).get(key)!=self._selection['receipt'].get(key)
                           for key in ('source_ref','source_revision','model_alias'))):
                    raise HostModelError('model_snapshot_changed')
                if self._execution_limits is not None:
                    live_limits=current.get('execution_limits') or {}
                    if any(self._execution_limits.get(key) is True and live_limits.get(key) is not True for key in ('allow_text','allow_images')):
                        raise HostModelError('model_snapshot_changed')
            if self._execution_limits is not None and not self._capabilities_frozen:
                self.selection(deadline=deadline,cancel_event=cancel_event)
            request = deepcopy(body)
            route = self._selection['route']
            request['model'] = route['id'] if route else 'main'
            if route or _on_chunk is not None or request_limit is not None:
                token = service._control_token
                if not isinstance(token, str) or not token or token == service._public_token:
                    raise HostModelError('model_control_unavailable')
                url = service._stream_url if _on_chunk is not None else service._private_url
                envelope = {'request': request}
                if request_limit is not None:
                    envelope['single_request'] = True
                if self._model_capacity is not None:
                    envelope['model_capacity'] = deepcopy(self._model_capacity)
                budget_receipt=current_native_budget(body)
                if budget_receipt is not None:
                    if (self._execution_limits is None or self._model_capacity is None
                        or budget_receipt.get('policy_hash')!=self._execution_limits['policy_hash']
                        or budget_receipt.get('policy_revision')!=self._execution_limits['policy_revision']
                        or budget_receipt.get('native_source_version')!=self._model_capacity['native_source_version']):
                        raise HostModelError('model_snapshot_changed')
                    envelope['budget_receipt']=budget_receipt
                feedback = _native_withdrawn_feedback.get()
                if feedback:
                    if _on_chunk is None or self._consumer != 'main-conversation':
                        raise HostModelError('invalid_model_request')
                    envelope['withdrawn_tool_feedback'] = list(feedback)
                if route:
                    envelope['route'] = deepcopy(route)
            else:
                token, url, envelope = service._public_token, service._public_url, request
            payload = json.dumps(envelope, ensure_ascii=False, allow_nan=False).encode()
        except HostModelError:
            raise
        except Exception:
            raise HostModelError('invalid_model_request') from None
        from .model_observation import begin_model_attempt, emit_observation, mark_observation_failure
        _remaining(deadline, service._clock, cancel_event)
        if request_limit is not None:
            try:
                request_limit.reserve(*self._identity)
            except ValueError as error:
                raise HostModelError(str(error)) from None
        attempt = begin_model_attempt(request)
        from .interaction_archive import current_archive
        archive = current_archive()
        if archive is not None:
            archive.event("model_request", {"attempt_id": attempt["attempt_id"], "consumer": self._consumer,
                          "request": request, "phase": attempt.get("phase"), "span_id": attempt.get("span_id")},
                          "request:" + attempt["attempt_id"])
        archived_result = None
        observed_usage = None
        status = 'failed'
        confirmed = False
        transport_ms = 0
        provider_reported = None
        native_facts = {}
        failure_diagnostic = None
        stream = _HostStream(self, _on_chunk, request) if _on_chunk is not None else None
        if stream is not None:
            stream.deadline, stream.cancel_event = deadline, cancel_event
        emit_observation({'type': 'model_attempt', 'attempt_id': attempt['attempt_id'], 'state': 'running', 'phase': attempt.get('phase'), 'span_id': attempt.get('span_id'),
                          'routing': public_model_receipt({**self.metadata, 'runtime_confirmed': False})})
        try:
            transport_start = service._clock()
            try:
                transport = _http_json if stream is not None else service._transport
                options = {'on_frame': stream.frame} if stream is not None else {}
                result = transport(url, {'Authorization': 'Bearer ' + token,
                                                 'Content-Type': 'application/json'}, payload,
                                            deadline=deadline, cancel_event=cancel_event, clock=service._clock, **options)
            except HostModelError:
                raise
            except Exception:
                raise HostModelError('model_transport_failed') from None
            finally:
                transport_ms = max(0, int((service._clock()-transport_start)*1000))
            if isinstance(result, dict):
                provider_reported = (public_model_receipt({'provider_reported_model': result.get('model')}) or {}).get('provider_reported_model')
            observed_usage = public_model_usage(result.get('usage')) if isinstance(result, dict) else None
            _remaining(deadline, service._clock, cancel_event)
            if not isinstance(result, dict):
                raise HostModelError('model_response_invalid')
            # Never trust an upstream echo of host connection/credentials as public data.
            try:
                serialized = json.dumps(result, ensure_ascii=False)
            except Exception:
                raise HostModelError('model_response_invalid') from None
            private_values = [service._public_token, service._control_token]
            if route:
                private_values += [route.get('api_key'), route.get('api_base')]
            if any(value and value in serialized for value in private_values):
                raise HostModelError('model_secret_response')
            if route:
                routing = result.get('routing')
                expected = {'configuration_revision': route['configuration_revision'],
                            'requested_model': route['id'], 'resolved_model': route['model']}
                if not isinstance(routing, dict) or any(routing.get(k) != v for k, v in expected.items()):
                    raise HostModelError('model_routing_unconfirmed')
            snapshot=result.get('model_snapshot')
            if isinstance(snapshot,dict):
                native_facts=self._native_receipt({**snapshot,'resolved_model':snapshot.get('model')})
            budget_estimate=(public_model_receipt(result.get('routing')) or {}).get('budget_estimate')
            result = {key: deepcopy(value) for key, value in result.items()
                      if key in {'id', 'object', 'created', 'model', 'choices', 'usage', 'system_fingerprint','dsh_capabilities'}}
            confirmed = bool(route) or bool(native_facts)
            result['routing'] = public_model_receipt({**self.metadata, **native_facts, 'connection_id': self.metadata.get('connection_id'), 'runtime_confirmed': confirmed,'budget_estimate':budget_estimate,
                'request_parameters': {key: body[key] for key in ('temperature', 'max_tokens', 'max_completion_tokens', 'reasoning_effort') if key in body}})
            if stream is not None:
                stream.flush()
            status = 'ok'
            archived_result = result
            return result

        except HostModelError as error:
            status = 'cancelled' if str(error) == 'cancelled' else 'timeout' if 'timeout' in str(error) else 'failed'
            failure_diagnostic = {
                'http_status': error.http_status if type(error.http_status) is int and 100 <= error.http_status <= 599 else None,
                'bridge_code': error.bridge_code if isinstance(error.bridge_code, str) and error.bridge_code in _BRIDGE_ERROR_CODES else 'unknown',
                'host_code': str(error) if str(error) in _HOST_DIAGNOSTIC_CODES else 'unknown',
                'phase': stream.phase if stream is not None else 'http',
            }
            if error.bridge_param is not None:
                failure_diagnostic['bridge_param'] = error.bridge_param
            if (stream is not None and error.bridge_code == 'INVALID_MODEL_OUTPUT'
                    and error.bridge_param == 'output.tool_call.identity'):
                failure_diagnostic['tool_identity'] = stream.tool_identity.summary()
            raise
        finally:
            if stream is not None and stream.final_result is not None:
                observed_usage = public_model_usage(stream.final_result.get('usage'))
                provider_reported = (public_model_receipt({'provider_reported_model': stream.final_result.get('model')}) or {}).get('provider_reported_model')
            event = {'type': 'model_attempt', 'attempt_id': attempt['attempt_id'], 'state': status, 'elapsed_ms': transport_ms, 'phase': attempt.get('phase'), 'span_id': attempt.get('span_id')}
            if failure_diagnostic is not None:
                event['failure'] = failure_diagnostic
            emit_observation(event)
            if archive is not None:
                try:
                    archive.event("model_result", {**event, "result": archived_result, "usage": observed_usage,
                        "routing": public_model_receipt({**self.metadata, **native_facts,
                            'connection_id': self.metadata.get('connection_id'), 'runtime_confirmed': confirmed,
                            'provider_reported_model': provider_reported})}, "result:" + attempt["attempt_id"])
                except Exception:
                    # A model call can be billable. Its durable starting event exposes
                    # missing results without inviting a repeat of the operation.
                    mark_observation_failure()
            recorder = service._receipt_recorder
            if recorder is not None:
                facts = public_model_receipt({**self.metadata, **native_facts, 'connection_id': self.metadata.get('connection_id'), 'runtime_confirmed': confirmed, 'provider_reported_model': provider_reported})
                facts['_model_attempt'] = {**attempt, 'status': status}
                try:
                    recorder(self._consumer, *self._identity, facts, observed_usage,
                             transport_ms)
                except Exception:
                    mark_observation_failure()  # Never replay or fail a model request.

# Private host registries. Public SDK objects/context carry only opaque handles.
import secrets as _opaque
from dataclasses import dataclass as _dataclass, field as _field
_bindings={}
_scopes={}
_registry_lock=threading.RLock()

@_dataclass
class _Holder:
    service:object
    identity:tuple
    principal:object=None
    session:object=None
    requested:object=None
    purpose:object=None
    routing_intent:object=None
    requires_images:bool=False
    receipt:object=None
    consumer:str="model-unknown"
    stop:object=_field(default_factory=threading.Event)
    lock:object=_field(default_factory=threading.Lock)

@_dataclass(frozen=True)
class _Scope:
    binding:str
    holder:object
    principal:object
    deadline:object
    events:tuple
    maximum:object
    budget:object=None
    excluded_at_entry:float=0.0
    request_limit:object=None

def _scope_deadline(scope, *, maximum=False):
    value = scope.maximum if maximum else scope.deadline
    if value is not None and scope.budget:
        value += scope.budget.excluded - scope.excluded_at_entry
        if not maximum:value = min(value, scope.budget.deadline)
    return value

def bind_model_service(service, *, owner=None):
    if not isinstance(service,HostModelService):raise HostModelError('model_host_unavailable')
    if owner is not None:
        from dsh_plugin_runtime.model_service import HostModelFacade
        if not isinstance(owner,HostModelFacade):raise HostModelError('model_host_unavailable')
        service._managed_owner=owner
    binding=_opaque.token_hex(16)
    with _registry_lock:_bindings[binding]=service
    return binding

def unbind_model_service(binding):
    with _registry_lock:
        _bindings.pop(binding,None)
        for key,scope in list(_scopes.items()):
            if scope.binding==binding:
                scope.holder.stop.set();_scopes.pop(key,None)

def _require_model_owner(service):
    owner=service._managed_owner
    if owner is None:return  # Explicit historical, non-managed composition only.
    from dsh_plugin_runtime.public_services import current_service_binding
    binding=current_service_binding()
    if binding is None:raise HostModelError('model_host_unavailable')
    key,(registration,instance,generation),consumer=binding._binding
    if key!='models' or registration!='platform-model-runtime' or binding._executor._service_target(binding._binding,()) is not owner:
        raise HostModelError('model_host_unavailable')

def model_dispatch(command,**arguments):
    """Stateless SDK dispatcher; private state stays in this host module."""
    from dsh_plugin_runtime.host import Principal
    if command=='available':
        with _registry_lock:service=_bindings.get(arguments.get('binding_id'))
        if service is None:return False
        _require_model_owner(service)
        return True
    if command=='exit':
        with _registry_lock:_scopes.pop(arguments['scope_id'],None)
        return
    if command in {'enter','enter_isolated'}:
        binding=arguments['binding_id'];tenant=arguments['tenant_id'];account=arguments['account_id'];deadline=arguments['deadline']
        if deadline is not None and (isinstance(deadline,bool) or not isinstance(deadline,(int,float)) or not math.isfinite(deadline)):raise HostModelError('model_timeout')
        with _registry_lock:
            service=_bindings.get(binding)
            if service is None:raise HostModelError('model_host_unavailable')
            _require_model_owner(service)
            parent_id=arguments['parent'];parent=_scopes.get(parent_id)
            if parent_id is not None and parent is None:raise HostModelError('model_scope_unavailable')
            consumer=arguments.get('consumer') or 'model-unknown'
            budget = arguments.get('execution_budget')
            if budget is not None:
                from dsh_plugin_runtime.execution_budget import ExecutionBudget
                if (not isinstance(budget, ExecutionBudget)
                        or (parent and parent.budget is not None and budget is not parent.budget)
                        or consumer != 'main-conversation'):
                    raise HostModelError('invalid_execution_budget')
            if parent and budget is None:budget = parent.budget
            isolate=command=='enter_isolated' or arguments.get('isolate_selection',False)
            if type(isolate) is not bool or (isolate and (not isinstance(consumer,str) or not consumer.startswith('plugin:') or consumer.count(':')<2)):
                raise HostModelError('invalid_model_scope')
            if not isinstance(consumer,str) or len(consumer)>160 or not all(c.isalnum() or c in '._:-' for c in consumer):raise HostModelError('invalid_model_consumer')
            supplied_actor=arguments.get('principal')
            if parent:
                if supplied_actor is not None and (not isinstance(supplied_actor, Principal) or (supplied_actor.tenant_id,supplied_actor.account_id)!=parent.holder.identity or not supplied_actor.permissions.issubset(parent.principal.permissions)):
                    raise HostModelError('model_identity_conflict')
                if tenant == '':tenant=parent.holder.identity[0]
                if account == '':account=parent.holder.identity[1]
                if parent.binding!=binding or parent.holder.identity!=(tenant,account):raise HostModelError('model_identity_conflict')
                actor=service.principal_for(tenant,account,parent.principal if supplied_actor is None else supplied_actor)
                holder=(_Holder(service,(tenant,account),principal=actor,consumer=consumer)
                        if isolate or consumer == 'plugin:task-dialogue' and parent.holder.consumer != consumer
                        else parent.holder)
                events=parent.events
                parent_deadline = _scope_deadline(parent)
                if parent_deadline is not None:deadline=min(parent_deadline,deadline) if deadline is not None else parent_deadline
            else:
                if not all(isinstance(value,str) and value.strip() for value in (tenant,account)):raise HostModelError('model_identity_unavailable')
                consumer=arguments.get('consumer') or 'model-unknown'
                if not isinstance(consumer,str) or len(consumer)>160 or not all(c.isalnum() or c in '._:-' for c in consumer):raise HostModelError('invalid_model_consumer')
                actor=service.principal_for(tenant,account,supplied_actor)
                holder=_Holder(service,(tenant,account),principal=actor,consumer=consumer);events=()
            from .model_request_control import current_request_limit
            request_limit = parent.request_limit if parent and parent.request_limit is not None else current_request_limit()
            scope_id=_opaque.token_hex(16)
            _scopes[scope_id]=_Scope(binding,holder,actor,deadline,events+(arguments['cancel_event'],holder.stop),deadline,budget,budget.excluded if budget else 0.0,request_limit)
            return scope_id
    with _registry_lock:scope=_scopes.get(arguments.get('scope_id'))
    if scope is None:raise HostModelError('model_scope_unavailable')
    if command=='deadline':
        from dataclasses import replace
        deadline=arguments['deadline']
        if isinstance(deadline,bool) or not isinstance(deadline,(int,float)) or not math.isfinite(deadline) :raise HostModelError('model_timeout')
        maximum = _scope_deadline(scope, maximum=True)
        if maximum is not None:deadline=min(deadline,maximum)
        if scope.budget:deadline -= scope.budget.excluded - scope.excluded_at_entry
        with _registry_lock:_scopes[arguments['scope_id']]=replace(scope,deadline=deadline)
        return
    if command=='receipt':return deepcopy(scope.holder.receipt)
    if command not in {'complete','stream','selection','execution_budget'} or scope.binding!=arguments.get('binding_id'):raise HostModelError('model_scope_unavailable')
    _require_model_owner(scope.holder.service)
    holder=scope.holder;deadline=_scope_deadline(scope);timeout=arguments.get('timeout_s');clock=holder.service._clock
    if timeout is not None:
        if isinstance(timeout,bool) or not isinstance(timeout,(int,float)) or not math.isfinite(timeout) or timeout<=0:raise HostModelError('model_timeout')
        own=clock()+timeout;deadline=min(deadline,own) if deadline is not None else own
    if deadline is None:raise HostModelError('model_deadline_unavailable')
    events=scope.events+(arguments.get('cancel_event'),)
    class Cancellation:
        def is_set(self):return any(event is not None and event.is_set() for event in events)
    cancel=Cancellation();_remaining(deadline,clock,cancel)
    # Selection state may be shared; authorization belongs to this exact scope.
    actor=holder.service.principal_for(*holder.identity,principal=scope.principal)
    if command == 'execution_budget':
        return holder.service.execution_budget(*holder.identity, deadline=deadline, cancel_event=cancel, principal=actor)
    freeze=arguments.get('freeze',False)
    if command=='selection' and type(freeze) is not bool:raise HostModelError('invalid_model_request')
    intent = arguments.get('routing_intent')
    requires_images = arguments.get('requires_images', False)
    if intent is not None or requires_images is not False:
        consumer = holder.consumer
        valid_consumer = (intent == 'direct_comparison' and (
            consumer == 'main-conversation' or consumer.startswith('plugin:') and consumer.endswith(':workspace'))
            or intent == 'confirmed_research' and consumer.startswith('plugin:') and consumer.endswith(':continuation'))
        if command != 'selection' or not freeze or type(requires_images) is not bool or not valid_consumer:
            raise HostModelError('invalid_model_request')
    if command=='selection' and not freeze:
        # Read a fresh configuration snapshot without freezing the logical
        # completion session or recording a fictitious supplier call.
        session=holder.service.open_session(holder.identity[0],account_id=holder.identity[1],
            requested_model=arguments.get('requested_model'),purpose=arguments.get('purpose'),consumer=holder.consumer,principal=actor)
        _remaining(deadline,clock,cancel)
        return session.selection(deadline=deadline,cancel_event=cancel)
    with holder.lock:
        requested=arguments.get('requested_model');purpose=arguments.get('purpose')
        if holder.session is None:
            routing_options = ({'routing_intent':intent,'requires_images':requires_images,
                                'deadline':deadline,'cancel_event':cancel} if intent is not None else {})
            holder.session=holder.service.open_session(holder.identity[0],account_id=holder.identity[1],
                requested_model=requested,purpose=purpose,consumer=holder.consumer,principal=actor,**routing_options)
            holder.requested,holder.purpose=requested,purpose
            holder.routing_intent,holder.requires_images=intent,requires_images
        elif requested is not None and requested!=holder.requested or purpose is not None and purpose!=holder.purpose:raise HostModelError('model_selection_conflict')
        elif intent is not None and (intent,requires_images)!=(holder.routing_intent,holder.requires_images):
            raise HostModelError('model_selection_conflict')
        session=holder.session
        session._consumer=holder.consumer
        # Serialize the first freeze only within this logical scope. A repeated
        # public freeze cannot replace its version after a bridge restart.
        if command=='selection':
            return session.selection(deadline=deadline,cancel_event=cancel)
    from .model_request_control import model_request_scope
    with model_request_scope(scope.request_limit):
        if command == 'stream':
            result=session.stream(arguments['body'],deadline=deadline,cancel_event=cancel,on_chunk=arguments.get('on_chunk'),principal=actor)
        else:
            result=session.complete(arguments['body'],deadline=deadline,cancel_event=cancel,principal=actor)
    _remaining(deadline,clock,cancel)
    with holder.lock:holder.receipt=deepcopy(result.get('routing'))
    return result
