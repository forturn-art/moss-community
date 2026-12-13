"""Optional FastAPI mounting; reuse the application's authentication dependency."""
import json
import logging
import traceback
import asyncio
import threading
import re
import time
from collections.abc import Mapping
from pathlib import Path
from starlette.requests import Request

from dsh_plugin_sdk import exception_message_metadata
from .call_stream import _stream_presentation
from .native_process import NativeSDKError
from .host import HostError
from .cordis_host import CordisInvocationInterrupted
from .adapters import principal_from_account
from .input_budget import declared_request_bytes, declared_admin_request_bytes


MAX_BODY = 1048576
IDENTITY_FIELDS = {'tenant_id', 'account_id', 'permissions', 'principal', 'roles', 'role', 'bank_id', 'owner'}


class _RequestBodyTooLarge(OverflowError):
    def __init__(self, observed, maximum):
        super().__init__('request_too_large')
        self.observed, self.maximum = observed, maximum

    def validation(self, operation):
        # Reading stops at the offending chunk; the total body may be larger.
        return {'operation': operation, 'parameter': 'request_body', 'reason': 'too_large',
                'expected': 'HTTP request body within the applicable byte limit',
                'actual': self.observed, 'maximum': self.maximum, 'unit': 'bytes',
                'scope': 'http_request_body', 'actual_is_lower_bound': True,
                'suggestion': 'Reduce this request body or use the declared material upload interface.'}



class _CancellationRegistry:
    """Process-local, bounded cancellation; no caller-supplied identity."""
    def __init__(self, max_total=1000, max_owner=100, clock=time.monotonic):
        self.entries = {}
        self.lock = threading.Lock()
        self.max_total, self.max_owner, self.clock = max_total, max_owner, clock

    def _prune(self):
        now = self.clock()
        for key, (_, expiry) in list(self.entries.items()):
            if expiry is not None and expiry <= now:
                del self.entries[key]

    def _capacity(self, key):
        if (len(self.entries) >= self.max_total or
                sum(k[:2] == key[:2] for k in self.entries) >= self.max_owner):
            raise ValueError('cancellation_capacity')

    def begin(self, key):
        with self.lock:
            self._prune()
            previous = self.entries.get(key)
            if previous and previous[1] is None:
                raise ValueError('duplicate_request')
            if previous:
                event = previous[0]
            else:
                self._capacity(key)
                event = threading.Event()
            self.entries[key] = (event, None)
            return event

    def cancel(self, key):
        with self.lock:
            self._prune()
            entry = self.entries.get(key)
            if entry:
                entry[0].set()
            else:
                self._capacity(key)
                event = threading.Event(); event.set()
                self.entries[key] = (event, self.clock()+30)

    def finish(self, key, event):
        with self.lock:
            current = self.entries.get(key)
            if current and current[0] is event:
                del self.entries[key]


def _request_id(value):
    if not isinstance(value, str) or not re.fullmatch(r'[0-9a-f]{32}', value):
        raise ValueError('invalid_request_id')
    return value



def _loaded_ui_manifest(host, plugin_id):
    """Prefer the public loaded snapshot; old hosts keep their existing contract."""
    snapshot = getattr(host, 'manifest_snapshot', None)
    if callable(snapshot):
        _, loaded, _, _ = snapshot(plugin_id)
        if loaded is None:
            raise HostError('plugin_unavailable')
        return loaded
    return host.manifests[plugin_id]


def mount_hosted_plugins(app, host, get_current_account, *, prefix='/api/v1/hosted-plugins', login_path=None, freeze_locale_context=None):
    from fastapi import Depends, HTTPException
    from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response, StreamingResponse
    from starlette.background import BackgroundTask
    from starlette.concurrency import run_in_threadpool

    if login_path is not None and (not isinstance(login_path,str)
            or not re.fullmatch(r'/[A-Za-z0-9/_-]{1,200}',login_path) or login_path.startswith('//')):
        raise ValueError('trusted_login_path_required')
    from .outputs import mount_outputs
    mount_outputs(app,host,get_current_account)
    cancellations = _CancellationRegistry()

    async def read_sync(request, function, *args, cancelled=None):
        """Use the existing bounded pool without blocking disconnect observation.

        ContextVars (including the parent absolute execution deadline) propagate
        through run_in_threadpool. Never abandon an unfinished synchronous read.
        """
        from .result_transport import current_transport_cancel, transport_cancellation
        local = cancelled if cancelled is not None else threading.Event()
        inherited = current_transport_cancel()
        class Cancellation:
            def is_set(self):
                return local.is_set() or bool(inherited and inherited.is_set())
        def work():
            with transport_cancellation(Cancellation()):
                return function(*args)
        task = asyncio.create_task(run_in_threadpool(work))
        try:
            while not task.done():
                await asyncio.wait({task}, timeout=.05)
                if not task.done() and await request.is_disconnected():
                    local.set()
            return task.result()
        finally:
            if not task.done():
                local.set()
                await asyncio.shield(task)

    def error(code, status=400, *, invoke=False, validation=None, presentation=None):
        body = {'ok': False, 'error': {'code': code, 'message': code}}
        body.update({'result': None} if invoke else {'items': [], 'total': 0})
        if validation is not None:
            body['meta'] = {'validation': validation}
        body.update(_stream_presentation(presentation))
        return JSONResponse(body, status_code=status, headers={'Cache-Control':'no-store'})

    def admin(account):
        if 'platform:admin' not in account.get('permissions', []):
            raise HTTPException(403, '需要平台管理权限')

    async def payload(request, *, max_body=MAX_BODY):
        if request.headers.get('content-type','').split(';')[0].strip().lower() != 'application/json':
            raise ValueError('invalid_json')
        chunks, size = [], 0
        async for chunk in request.stream():
            size += len(chunk)
            if size > max_body:
                raise _RequestBodyTooLarge(size, max_body)
            chunks.append(chunk)
        def pairs(items):
            value = {}
            for key, item in items:
                if key in value:
                    raise ValueError('duplicate_key')
                value[key] = item
            return value
        def constant(_):
            raise ValueError('invalid_number')
        value = json.loads(b''.join(chunks).decode('utf-8'), object_pairs_hook=pairs, parse_constant=constant)
        if not isinstance(value, dict):
            raise ValueError('invalid_json')
        if IDENTITY_FIELDS.intersection(value):
            raise ValueError('untrusted_scope')
        return value

    @app.get(prefix + '/{plugin_id}/ready')
    def hosted_ready(plugin_id: str):
        # Deployment-approved lifecycle only; no identity, inventory or business call.
        if plugin_id not in host.manifests:
            raise HTTPException(404)
        try:
            if getattr(host,'native_lifecycle',False) is True:
                ready=host.can_invoke(plugin_id,timeout_s=1.5) is True
            else:
                ready=host.status().get(plugin_id,{}).get('state') in ('ready','degraded')
        except Exception:
            ready=False
        return JSONResponse({'ready':ready},status_code=200 if ready else 503,
                            headers={'Cache-Control':'no-store'})

    @app.get(prefix)
    async def hosted_status(request: Request, account=Depends(get_current_account)):
        admin(account)
        return JSONResponse({'plugins': await read_sync(request, host.inventory)}, headers={'Cache-Control':'no-store'})

    @app.get(prefix + '/{plugin_id}/context')
    async def professional_context(plugin_id: str, request: Request, account=Depends(get_current_account)):
        # Read only the authenticated caller's effective method flags, never the
        # full inventory, credentials or another tenant's configuration.
        if request.query_params:
            return error('untrusted_scope')
        return await read_sync(request, context_projection, plugin_id, account)

    def context_projection(plugin_id, account):
        from .host import require_principal
        from .governance import _snapshot, method_catalog
        try:
            registered, loaded, state, _ = _snapshot(host, plugin_id)
            manifest = loaded or registered
            principal = require_principal(principal_from_account(account),
                set(registered.required_permissions) | set(manifest.required_permissions))
            methods = method_catalog(manifest.metadata)
            settings = host.services.get('plugin_settings')
            getter = getattr(settings, 'get_state', None)
            source = getter(plugin_id, principal.tenant_id) if callable(getter) else None
            keys = {'enabled'}
            keys.update(v for k, v in (methods.get('settings') or {}).items() if k != 'service')
            keys.update(m['enabled_key'] for m in methods['items'] if m.get('enabled_key'))
            config = {k: v for k, v in (source or {}).get('config', {}).items()
                      if k in keys and isinstance(v, (str, bool, int, float))}
            runtime_state = state.get('state')
            if not runtime_state:
                # An installed Cordis entry can be intentionally disabled with no instance.
                # Missing/stale observations must not be reported as disabled or ready.
                stopped = (getattr(host, 'native_lifecycle', False) is not True or (
                    state.get('desired_enabled') is False and state.get('effective_enabled') is False
                    and state.get('observation', {}).get('status') in ('fresh', 'no_instance')))
                runtime_state = 'stopped' if stopped else 'unavailable'
            return JSONResponse({'runtime': {'state': runtime_state,
                'retired': state.get('retired', False),
                'reason': 'plugin_retired' if state.get('retired') else (state.get('execution_admission') or {}).get('reason'),
                'version': loaded.version if loaded else None,
                # Admission is not business health or a successful execution.
                'invocation_ready': loaded is not None and (
                    state.get('invocation_ready') is True
                    if getattr(host, 'native_lifecycle', False) is True
                    else state.get('state') in ('ready', 'degraded'))},
                'settings': {'available': source is not None, 'config': config,
                    'revision': (source or {}).get('revision'),
                    'configured': (source or {}).get('configured', False)}},
                headers={'Cache-Control': 'no-store'})
        except KeyError: return error('not_found', 404)
        except PermissionError: return error('forbidden', 403)
        except Exception: return error('plugin_unavailable', 503)

    @app.post(prefix + '/{plugin_id}/control')
    async def hosted_control(plugin_id: str, request: Request, account=Depends(get_current_account)):
        admin(account)
        if getattr(host, 'native_lifecycle', False):
            return error('use_cordis_governance_preview', 409)
        try:
            body = await payload(request)
            action = body.get('action')
            # 治理生命周期：启停、显式隔离及恢复；宿主保护共享依赖。
            if action not in ('enable', 'disable', 'quarantine', 'recover'):
                return error('invalid_action')
            outcome = await run_in_threadpool(getattr(host, action), plugin_id)
            if action == 'enable' and outcome is not True:
                return error('plugin_enable_failed', 503)
            return JSONResponse({'ok': True, 'plugins': await read_sync(request, host.inventory)}, headers={'Cache-Control':'no-store'})
        except HostError as exc:
            return error(str(exc), 409)
        except Exception:
            return error('invalid_request')

    async def notify_observer(observer, account, plugin_id, operation, body, result):
        """Optional host learning/observation runs after the business response."""
        try:
            await BackgroundTask(observer, account, plugin_id, operation, body, result)()
        except Exception:
            pass

    async def dispatch(plugin_id, request, account, operation):
        from .governance_usage import caller_origin, active_usage_kind, http_usage_kind
        try:
            kind = http_usage_kind(request.headers, account.get('permissions', []))
        except ValueError:
            return error('invalid_usage_kind', 400, invoke=operation == 'invoke')
        except PermissionError:
            return error('forbidden', 403, invoke=operation == 'invoke')
        token = caller_origin.set('professional_test' if kind == 'test' else 'professional_ui')
        classification = active_usage_kind.set(kind)
        try:
            return await dispatch_unscoped(plugin_id, request, account, operation)
        finally:
            active_usage_kind.reset(classification)
            caller_origin.reset(token)

    @app.post(prefix + '/{plugin_id}/background')
    async def hosted_background(plugin_id: str, request: Request, account=Depends(get_current_account)):
        # Management goes to the platform provider directly. A running business
        # worker may own its pipe lock; cancellation must never queue behind it.
        from .public_services import require_service_declaration
        cancelled=threading.Event()
        try:
            if request.query_params:return error('untrusted_scope',invoke=True)
            body=await payload(request,max_body=65536)
            principal=principal_from_account(account)
            provider=getattr(host,'services',{}).get('background_tasks')
            if provider is None:return error('background_unavailable',503,invoke=True)
            if body.get('action') not in ('status','cancel','revoke'):
                if getattr(host,'native_lifecycle',False):
                    await read_sync(request, host.get, plugin_id, cancelled=cancelled)
                    manifest=host.manifests.get(plugin_id)
                else:
                    instance=getattr(host,'instances',{}).get(plugin_id)
                    manifest=getattr(getattr(instance,'context',None),'manifest',None)
                if manifest is None:return error('plugin_unavailable',503,invoke=True)
                require_service_declaration(manifest.metadata,'background_tasks')
            # The provider still authorizes cleanup/status against the persistent
            # exact owner+plugin binding, even when this worker has been disabled.
            task=asyncio.create_task(run_in_threadpool(provider.invoke,body,principal,
                plugin_id=plugin_id,cancel_event=cancelled,deadline=time.monotonic()+15))
            try:
                while not task.done():
                    await asyncio.wait({task},timeout=.05)
                    if not task.done() and await request.is_disconnected():cancelled.set()
                result=await task
            finally:
                if not task.done():
                    cancelled.set();await asyncio.shield(task)
            return JSONResponse({'ok':True,'result':result,'error':None},headers={'Cache-Control':'no-store'})
        except PermissionError:return error('forbidden',403,invoke=True)
        except _RequestBodyTooLarge as exc:
            return error('request_too_large',413,invoke=True,validation=exc.validation('background'))
        except (ValueError,TypeError,RecursionError) as exc:
            code=str(exc)
            safe=bool(re.fullmatch(r'(?:background|invalid_background)_[a-z_]{1,70}',code))
            status=409 if safe and code not in {'background_unavailable','background_artifact_unavailable'} else 400
            return error(code if safe else 'untrusted_scope' if code=='untrusted_scope' else 'invalid_request',status,invoke=True)
        except Exception:return error('background_unavailable',503,invoke=True)

    @app.post(prefix + '/{plugin_id}/cancel')
    async def hosted_cancel(plugin_id: str, request: Request, account=Depends(get_current_account)):
        try:
            body = await payload(request)
            if set(body) != {'request_id'}:
                return error('invalid_request_id')
            principal = principal_from_account(account)
            key = (principal.tenant_id, principal.account_id, plugin_id, _request_id(body['request_id']))
            cancellations.cancel(key)
            return JSONResponse({'ok': True, 'cancel_requested': True}, headers={'Cache-Control':'no-store'})
        except _RequestBodyTooLarge as exc:
            return error('request_too_large', 413, validation=exc.validation('cancel'))
        except ValueError as exc:
            code = str(exc)
            return error(code if code in ('invalid_request_id', 'cancellation_capacity', 'untrusted_scope') else 'invalid_json',
                         429 if code == 'cancellation_capacity' else 400)

    async def dispatch_unscoped(plugin_id, request, account, operation):
        key, cancelled = None, None
        streaming = False
        try:
            if 'x-dsh-request-id' in request.headers:
                principal = principal_from_account(account)
                key = (principal.tenant_id, principal.account_id, plugin_id,
                       _request_id(request.headers['x-dsh-request-id']))
                cancelled = cancellations.begin(key)
            if cancelled is not None and cancelled.is_set():
                return error('cancelled', 409, invoke=operation=='invoke')
            response = await execute_unscoped(plugin_id, request, account, operation, cancelled)
            if isinstance(response, StreamingResponse):
                streaming = True
                original = response.body_iterator
                async def scoped_body():
                    try:
                        async for chunk in original:yield chunk
                    finally:
                        await original.aclose()
                        if key is not None and cancelled is not None:cancellations.finish(key,cancelled)
                response.body_iterator = scoped_body()
            return response
        except ValueError as exc:
            code = str(exc)
            return error(code if code in ('invalid_request_id','duplicate_request','cancellation_capacity') else 'invalid_request',
                         409 if code == 'duplicate_request' else 429 if code == 'cancellation_capacity' else 400,
                         invoke=operation=='invoke')
        finally:
            if not streaming and key is not None and cancelled is not None:
                cancellations.finish(key, cancelled)

    async def execute_unscoped(plugin_id, request, account, operation, cancelled):
        max_body = MAX_BODY
        manifest=getattr(host,'manifests',{}).get(plugin_id)
        metadata=getattr(manifest,'metadata',{})
        declared=declared_request_bytes(metadata)
        if operation=='invoke' and declared is not None:
            max_body=max(max_body,declared)
        try:admin_declared=declared_admin_request_bytes(metadata)
        except HostError:return error('invalid_request_budget',503,invoke=operation=='invoke')
        if operation=='invoke' and admin_declared is not None and 'platform:admin' in principal_from_account(account).permissions:
            max_body=max(max_body,admin_declared)
        try:
            body = await payload(request, max_body=max_body)
        except _RequestBodyTooLarge as exc:
            return error('request_too_large', 413, invoke=operation=='invoke',
                         validation=exc.validation(operation))
        except (ValueError, TypeError, RecursionError) as exc:
            code = 'untrusted_scope' if str(exc) == 'untrusted_scope' else 'invalid_json'
            return error(code, invoke=operation=='invoke')
        if cancelled is not None and cancelled.is_set():
            return error('cancelled', 409, invoke=operation=='invoke')
        captured=[None,{}]
        def presentation_for(exc):
            return (dict(captured[1]) if captured[0] is exc
                    and not (cancelled is not None and cancelled.is_set()) else {})
        try:
            # F1（2026-09-26 复验）：HTTP 与内部统一——先以宿主身份构造可信 Principal，
            # 再由 host.call 先授权（required_permissions）后转换为插件业务身份（原生映射）。
            principal = principal_from_account(account)
            provider=getattr(host,'services',{}).get('plugin_config')
            cancelled=cancelled if cancelled is not None else threading.Event()
            def prepare():
                config=provider(plugin_id,principal) if callable(provider) else None
                endpoint=host.get(plugin_id)
                selected=getattr(endpoint,'manifest',None) or getattr(getattr(endpoint,'context',None),'manifest',None) or getattr(host,'_factory_manifests',{}).get(plugin_id) or manifest
                from .localization_context import _locale_frame
                frozen=_locale_frame(principal)
                if frozen is None and callable(freeze_locale_context) and selected is not None:
                    from .host import require_principal
                    requirements=set(getattr(selected,'required_permissions',()) or ())
                    requirements.update(getattr(manifest,'required_permissions',()) or ())
                    require_principal(principal,requirements)
                    describe=getattr(host,'describe_call',None)
                    allowed=True
                    if callable(describe):
                        try:
                            facts=describe(plugin_id,operation,principal)
                            allowed=facts.get('permission',{}).get('status')=='allowed'
                        except Exception:allowed=False
                    if allowed and not cancelled.is_set():frozen=freeze_locale_context(account)
                return config, getattr(endpoint,'supports_cancellation',False), selected, frozen
            config, supports_cancellation, selected_manifest, locale_snapshot = await read_sync(request, prepare, cancelled=cancelled)
            owner=None
            try:
                from .host import require_principal
                if (selected_manifest is not None and selected_manifest.plugin_id==plugin_id
                        and re.fullmatch(r'[a-z][a-z0-9_.-]{0,63}',selected_manifest.plugin_id)):
                    require_principal(principal,selected_manifest.required_permissions)
                    owner=selected_manifest.plugin_id
            except (AttributeError,TypeError,ValueError,PermissionError):pass
            selected_call=host.call
            def invoke_bound(cancel_event=None):
                try:
                    from .localization_context import _locale_scope
                    with _locale_scope(locale_snapshot,principal):
                        return (selected_call(plugin_id,operation,body,principal,config,cancel_event) if supports_cancellation
                                else selected_call(plugin_id,operation,body,principal,config))
                except Exception as exc:
                    try:
                        special=(isinstance(exc,HostError) and str(exc) in {'request_cancelled','request_timeout','plugin_retired'}
                            or isinstance(exc,(CordisInvocationInterrupted,NativeSDKError)) and
                            (not isinstance(exc,NativeSDKError) or exc.code!='native_request_failed'))
                        if owner is not None and not special and not (cancel_event is not None and cancel_event.is_set()):
                            captured[:]=[exc,_stream_presentation(exception_message_metadata(exc,owner))]
                    except Exception:pass
                    raise
            if cancelled.is_set():
                return error('cancelled', 409, invoke=operation=='invoke')
            if 'application/x-ndjson' in request.headers.get('accept','').split(','):
                if not supports_cancellation:return error('stream_unavailable',409,invoke=operation=='invoke')
                from .call_stream import call_event_stream
                from .host import bind_call_observation
                import inspect
                auth_parameters=inspect.signature(get_current_account).parameters
                if 'authorization' not in auth_parameters:
                    return error('stream_authorization_unavailable',409,invoke=operation=='invoke')
                auth_arguments={'authorization':request.headers.get('authorization')}
                if 'request' in auth_parameters:auth_arguments['request']=request
                check_observation=await run_in_threadpool(bind_call_observation,host,plugin_id,principal)
                def invoke_stream(*,cancel_event):
                    return invoke_bound(cancel_event)
                stream=call_event_stream(invoke_stream,principal,cancel_event=cancelled,version=3,exception_metadata=presentation_for)
                async def events():
                    try:
                        async for event in stream:
                            try:
                                if inspect.iscoroutinefunction(get_current_account):fresh_account=await get_current_account(**auth_arguments)
                                else:fresh_account=await run_in_threadpool(get_current_account,**auth_arguments)
                                await run_in_threadpool(check_observation,principal_from_account(fresh_account))
                                fresh_config=await run_in_threadpool(provider,plugin_id,principal) if callable(provider) else None
                                if fresh_config!=config:raise PermissionError('stream_configuration_changed')
                            except Exception:
                                cancelled.set()
                                yield json.dumps({'type':'error','detail':'stream_authorization_changed'})+'\n'
                                return
                            if event['type']=='error':event={'type':'error','detail':'plugin_request_failed',
                                **_stream_presentation({key:event[key] for key in ('code','message_descriptor') if key in event})}
                            if event['type']=='result':
                                observer=getattr(app.state,'hosted_operation_observer',None)
                                result=event['data']
                                if callable(observer) and isinstance(result,dict) and result.get('ok') is True:
                                    await notify_observer(observer,account,plugin_id,operation,body,result)
                            yield json.dumps(event,ensure_ascii=False,separators=(',',':'))+'\n'
                    finally:
                        cancelled.set()
                        await stream.aclose()
                return StreamingResponse(events(),media_type='application/x-ndjson',headers={'Cache-Control':'no-store','X-Accel-Buffering':'no'})
            if supports_cancellation:
                cancelled=cancelled if cancelled is not None else threading.Event()
                task=asyncio.create_task(run_in_threadpool(invoke_bound,cancelled))
                try:
                    while not task.done():
                        await asyncio.wait({task},timeout=.05)
                        if not task.done() and await request.is_disconnected():
                            cancelled.set()
                    result=await task
                finally:
                    if not task.done():
                        cancelled.set()
                        await asyncio.shield(task)
            else:
                result = await run_in_threadpool(invoke_bound)
            observer = getattr(app.state, 'hosted_operation_observer', None)
            background = (BackgroundTask(notify_observer, observer, account, plugin_id, operation, body, result)
                          if callable(observer) and isinstance(result, dict) and result.get('ok') is True else None)
            # Explicit public business absence preserves tenant isolation at HTTP level.
            # Legacy envelopes retain their historical status unless they declare this code.
            status = 404 if isinstance(result, dict) and result.get('ok') is False and result.get('code') == 'not_found' else 200
            return JSONResponse(result, status_code=status, headers={'Cache-Control':'no-store'}, background=background)
        except CordisInvocationInterrupted as exc:
            # Keep physical/business receipts inside the trusted program.
            # A cancellation is a distinct outcome; revoked data is never returned.
            revoked = exc.receipt.get('status') == 'revoked'
            return error('forbidden' if revoked else 'cancelled', 403 if revoked else 409,
                         invoke=operation=='invoke')
        except NativeSDKError as exc:
            if (exc.code == 'request_cancelled'
                    and isinstance(exc._native_cancel_ticket, str) and exc._native_cancel_ticket):
                return error('cancelled', 409, invoke=operation=='invoke')
            code = exc.code if exc.code in {'native_cancel_incomplete', 'native_timeout',
                'native_transport_failed', 'native_protocol_invalid'} else 'plugin_request_failed'
            return error(code, 503, invoke=operation=='invoke',presentation=presentation_for(exc))
        except PermissionError as exc:
            return error('forbidden', 403, invoke=operation=='invoke',presentation=presentation_for(exc))
        except HostError as exc:
            if (str(exc) == 'request_cancelled'
                    and cancelled is not None and cancelled.is_set()):
                return error('cancelled', 409, invoke=operation=='invoke')
            if str(exc) == 'plugin_retired':
                return error('plugin_retired', 409, invoke=operation=='invoke')
            return error('plugin_unavailable', 503, invoke=operation=='invoke',presentation=presentation_for(exc))
        except Exception as exc:
            # Record code locations, never exception text, source lines or locals.
            # These exact codes are generated by the trusted transport/executor.
            known_codes = {'native_timeout', 'native_request_failed', 'native_request_capacity',
                'native_runtime_closed', 'native_runtime_unavailable', 'native_workspace_changed',
                'native_cancel_incomplete', 'native_protocol_invalid', 'native_executor_unavailable',
                'python_instance_inactive', 'python_invocation_capacity', 'python_invocation_cancelled'}
            candidate = exc.args[0] if exc.args else None
            code = candidate if isinstance(candidate, str) and candidate in known_codes else 'unclassified'
            frames = traceback.extract_tb(exc.__traceback__)
            locations = [(Path(frame.filename).name, frame.name, frame.lineno) for frame in frames[-12:]]
            logging.getLogger(__name__).error('hosted_request_failed plugin=%s operation=%s type=%s code=%s frames=%s',
                plugin_id, operation, type(exc).__name__, code, locations)
            return error('plugin_request_failed', 503, invoke=operation=='invoke',presentation=presentation_for(exc))

    @app.post(prefix + '/{plugin_id}/query')
    async def hosted_query(plugin_id: str, request: Request, account=Depends(get_current_account)):
        return await dispatch(plugin_id, request, account, 'query')

    @app.post(prefix + '/{plugin_id}/invoke')
    async def hosted_invoke(plugin_id: str, request: Request, account=Depends(get_current_account)):
        return await dispatch(plugin_id, request, account, 'invoke')

    @app.get(prefix + '/{plugin_id}/relations')
    def hosted_relations(plugin_id: str,account=Depends(get_current_account)):
        try:
            instance=host.get(plugin_id)
            reader=getattr(instance,'relations',None)
            if not callable(reader):return error('relations_not_available',404)
            return JSONResponse(reader(principal_from_account(account)),headers={'Cache-Control':'no-store'})
        except PermissionError:return error('forbidden',403)
        except (HostError,ValueError):return error('plugin_unavailable',503)

    @app.get(prefix + '/{plugin_id}/identity')
    def hosted_identity(plugin_id: str, account=Depends(get_current_account)):
        try:
            if getattr(host, 'native_lifecycle', False) is True and plugin_id not in host.manifests:
                return error('not_found', 404)
            principal = host.get(plugin_id).principal(account)
            manifest = _loaded_ui_manifest(host, plugin_id)
            if callable(getattr(host,'ui_asset_source',None)):
                from .host import require_principal
                require_principal(principal,manifest.required_permissions)
            ui = manifest.metadata['hosting'].get('ui', {})
            identity = {'tenant_id': principal.tenant_id, 'account_id': principal.account_id,
                'permissions': sorted(principal.permissions)}
            authorization_expires_at = (account.get('authorization_expires_at')
                                        if isinstance(account, Mapping) else None)
            if isinstance(authorization_expires_at, str) and authorization_expires_at.strip():
                identity['authorization_expires_at'] = authorization_expires_at
            from .ui_assets import published_ui_bundle
            bundle = published_ui_bundle(host,plugin_id,manifest)
            public_ui = {'module': 'assets/' + Path(ui['module']).name if ui.get('module') else None,
                'front': ui.get('front'), 'admin': ui.get('admin'), 'summary': ui.get('summary'), 'overlay': ui.get('overlay')}
            for field in ('http_routes','slots','interfaces','overlay_purposes','client_actions'):
                if field in ui:public_ui[field]=ui[field]
            if bundle is not None:
                public_ui['asset_revision'] = bundle.revision
                if bundle.localization is not None:public_ui['localization']=bundle.localization
            return JSONResponse({'identity': identity, 'ui': public_ui}, headers={'Cache-Control':'no-store'})
        except PermissionError:
            return error('forbidden', 403) if getattr(host, 'native_lifecycle', False) else error('plugin_unavailable', 503)
        except Exception:
            return error('plugin_unavailable', 503)

    @app.get(prefix + '/{plugin_id}/localization/identity')
    def localization_identity(plugin_id:str,account=Depends(get_current_account)):
        from .host import require_principal
        from .ui_assets import published_bundle
        try:
            principal=principal_from_account(account)
            require_principal(principal,host.current_manifest(plugin_id).required_permissions)
            manifest,source=host.localization_source(plugin_id)
            require_principal(principal,manifest.required_permissions)
            bundle=published_bundle(manifest,source=source)
            if bundle is None or bundle.localization is None:raise HostError('plugin_unavailable')
            return JSONResponse({'asset_revision':bundle.revision,'localization':bundle.localization},headers={'Cache-Control':'no-store'})
        except PermissionError:return error('forbidden',403)
        except (KeyError,ValueError,AttributeError,HostError):return error('plugin_unavailable',503)

    @app.get(prefix + '/{plugin_id}/asset-bundles/{revision}/{asset:path}')
    async def hosted_versioned_asset(plugin_id: str, revision: str, asset: str, request: Request):
        # Published code only. Data remains authenticated by the original APIs.
        from .ui_assets import published_ui_bundle, CONTENT_TYPES
        try:
            if not re.fullmatch(r'[a-f0-9]{64}', revision):
                raise ValueError()
            if Path(asset).suffix=='.json' and callable(getattr(host,'localization_source',None)):
                from .ui_assets import published_bundle
                def fixed_text():
                    manifest,source=host.localization_source(plugin_id)
                    return published_bundle(manifest,source=source)
                try:text_bundle=await read_sync(request,fixed_text)
                except (KeyError,ValueError,AttributeError,HostError):text_bundle=None
                if (text_bundle is not None and text_bundle.localization is not None
                        and text_bundle.revision==revision and asset in text_bundle.files
                        and list(request.query_params.multi_items())==[('locale_generation',text_bundle.generation)]):
                    return Response(text_bundle.files[asset],media_type=CONTENT_TYPES['.json'],
                        headers={'X-Content-Type-Options':'nosniff','Cache-Control':'no-store'})
            manifest = await read_sync(request, _loaded_ui_manifest, host, plugin_id)
            bundle = await read_sync(request,published_ui_bundle,host,plugin_id,manifest)
            if bundle is None or bundle.revision != revision or asset not in bundle.files:
                raise ValueError()
            if Path(asset).suffix=='.json':
                if (bundle.localization is None or list(request.query_params.multi_items())!=[('locale_generation',bundle.generation)]):
                    raise ValueError()
                return Response(bundle.files[asset],media_type=CONTENT_TYPES['.json'],
                    headers={'X-Content-Type-Options':'nosniff','Cache-Control':'no-store'})
            return Response(bundle.files[asset], media_type=CONTENT_TYPES[Path(asset).suffix],
                headers={'X-Content-Type-Options':'nosniff', 'Cache-Control':'public, max-age=31536000, immutable',
                    'ETag':'"' + bundle.revision + '"'})
        except (KeyError, ValueError, OSError, AttributeError, HostError):
            raise HTTPException(404) from None

    @app.get(prefix + '/{plugin_id}/assets/{asset:path}')
    async def hosted_asset(plugin_id: str, asset: str, request: Request):
        # Published executable UI assets only; all data APIs remain authenticated.
        try:
            from .ui_assets import has_fixed_ui_process
            managed=has_fixed_ui_process(host,plugin_id)
            manifest = (await read_sync(request,_loaded_ui_manifest,host,plugin_id)
                        if managed else host.manifests[plugin_id])
            from .ui_assets import loaded_ui_source, fixed_ui_asset, CONTENT_TYPES
            source=(await read_sync(request,loaded_ui_source,host,plugin_id,manifest) if managed else None)
            if source is not None:
                data=await read_sync(request,fixed_ui_asset,manifest,asset,source)
                return Response(data,
                    media_type=CONTENT_TYPES[Path(asset).suffix],
                    headers={'X-Content-Type-Options':'nosniff','Cache-Control':'no-cache'})
            ui = manifest.metadata['hosting']['ui']
            directory = (manifest.plugin_dir / ui['module']).parent.resolve()
            path = (directory / asset).resolve()
            if (not directory.is_relative_to(manifest.plugin_dir) or not path.is_relative_to(directory)
                    or not path.is_file() or path.suffix not in ('.js', '.css', '.svg', '.png')):
                raise ValueError
            return FileResponse(path, headers={'X-Content-Type-Options':'nosniff', 'Cache-Control':'no-cache'})
        except Exception:
            raise HTTPException(404) from None

    @app.get(prefix + '/{plugin_id}/page')
    async def hosted_page(plugin_id: str, request: Request):
        if plugin_id not in host.manifests:
            raise HTTPException(404)
        if getattr(host, 'native_lifecycle', False) is True:
            state = (await read_sync(request, host.status)).get(plugin_id, {})
            if state.get('retired') is True or state.get('error') == 'not_registered_in_cordis':
                raise HTTPException(404)
        login_meta=('<meta name="dsh-login-path" content="'+login_path+'">') if login_path is not None else ''
        return HTMLResponse('''<!doctype html><html lang="zh-Hans" dir="ltr"><meta charset="utf-8">'''+login_meta+'''
<meta name="viewport" content="width=device-width,initial-scale=1"><title>Moss Agent · 插件</title>
<link rel="icon" type="image/png" href="/logo.png">
<link rel="stylesheet" href="../_theme.css"><body>
<nav id="page-controls" class="dsh-professional-ui" aria-label="页面显示" style="display:flex;justify-content:flex-end;max-width:1440px;margin:8px auto"><button id="theme-toggle" type="button" class="btn" aria-pressed="false">切换到深色</button></nav>
<main id="plugin" style="max-width:1440px;margin:auto"></main>
<script type="module" src="../_client.js"></script></body></html>''',
            headers={'Cache-Control':'no-store', 'X-Content-Type-Options':'nosniff',
                     'Content-Security-Policy':"default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' blob:; frame-src 'self' blob:; frame-ancestors 'self'"})

    @app.get(prefix + '/_api-client.js')
    async def professional_client():
        return FileResponse(Path(__file__).parent / 'ui' / 'client.js', media_type='application/javascript', headers={'Cache-Control':'no-cache'})

    @app.get(prefix + '/_client.js')
    async def hosted_client():
        return FileResponse(Path(__file__).parent/'ui'/'page.js', media_type='text/javascript',
                            headers={'X-Content-Type-Options':'nosniff', 'Cache-Control':'no-cache'})

    @app.get(prefix + '/_localization/{asset}')
    async def hosted_localization_asset(asset: str):
        # Built-in public host code only; never resolve a plugin or arbitrary path.
        allowed = {'index.js', 'hosted-zh-Hant.js', 'hosted-en.js', 'hosted-es.js',
                   'hosted-fr.js', 'hosted-de.js', 'hosted-pt-BR.js', 'hosted-ja.js',
                   'hosted-ru.js', 'hosted-ar.js', 'hosted-ko.js'}
        path = Path(__file__).parent / 'ui' / 'localization' / asset
        if asset not in allowed or not path.is_file() or path.is_symlink():
            raise HTTPException(404)
        return FileResponse(path, media_type='application/javascript',
                            headers={'X-Content-Type-Options': 'nosniff', 'Cache-Control': 'no-cache'})

    @app.get(prefix + '/_theme.css')
    async def hosted_theme():
        return FileResponse(Path(__file__).parent/'ui'/'theme.css',media_type='text/css',headers={'Cache-Control':'no-cache'})

    return host
