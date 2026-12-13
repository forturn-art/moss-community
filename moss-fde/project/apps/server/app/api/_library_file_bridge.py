"""Authenticated HTTP protocol adaptation; the plugin owns all file business."""
import asyncio
import base64
import hashlib
import mimetypes
import logging
import secrets
import sqlite3
from urllib.parse import quote
from fastapi import HTTPException
from fastapi.responses import StreamingResponse
from starlette.requests import ClientDisconnect
from dsh_plugin_runtime.host import HostError
from ..service_providers.library_files import HostedFileAccessService, MAX_CHUNK_BYTES
from ..service_providers._resource_library_bridge import _host, _result


def http_error(exc):
    code=str(exc)
    status=404 if code in ('file_not_found','asset_not_found','folder_not_found','upload_not_found','source_not_found','preprocess_not_found') else 409
    if code.startswith('quota_exceeded'):status=429
    elif code in ('file_expired','upload_expired'):status=410
    if isinstance(exc,(HostError,RuntimeError)):status=503
    elif isinstance(exc,PermissionError):
        status=503 if code in ('trusted_action_target_unavailable','trusted_service_unavailable') else 403
    raise HTTPException(status,detail=code or 'resource_library_unavailable') from None


def catalog(action,principal,**values):
    try:
        return _result(_host().call('resource-library','query' if action.startswith(('list_','get_')) else 'invoke',
                                   {'action':action,**values},principal))
    except (ValueError,HostError,RuntimeError,PermissionError) as exc:http_error(exc)


def describe(fid,principal):
    try:return HostedFileAccessService().invoke({'action':'describe','file_ref':fid},principal)
    except (ValueError,HostError,RuntimeError,PermissionError) as exc:http_error(exc)


def human_mutation(action,fid,principal,*,name=None,host_for=None):
    # This private adapter is called only after the HTTP account dependency.
    # Issuance rejects invocation from an active plugin context.
    from ..trusted_actions import trusted_call
    service=HostedFileAccessService(host_for)
    try:info=service.invoke({'action':'describe','file_ref':fid},principal)
    except (ValueError,HostError,RuntimeError,PermissionError) as exc:http_error(exc)
    request={'action':action,'file_ref':fid,'expected_version':info['version']}
    if action=='rename':request.update(name=name,expected_name=info['name'])
    encoded=repr(sorted(request.items())).encode()
    request['idempotency_key']='http-'+hashlib.sha256(encoded).hexdigest()
    payload={'action':'file_mutation','request':request};host=(host_for or _host)()
    try:
        return _result(trusted_call(host,'resource-library','file.'+action,payload,principal))
    except (ValueError,HostError,RuntimeError,PermissionError) as exc:http_error(exc)


def _transfer_outcome(error, *, source=False):
    if isinstance(error, asyncio.CancelledError):
        return 'cancelled', 'cancelled'
    if source:
        if isinstance(error, PermissionError) or isinstance(error, HTTPException) and error.status_code == 403:
            return 'denied', 'permission_denied'
        if isinstance(error, FileNotFoundError) or isinstance(error, HTTPException) and error.status_code == 404:
            return 'failed', 'not_found'
        if isinstance(error, OSError):
            return 'failed', 'unavailable'
        if isinstance(error, ValueError) or isinstance(error, HTTPException) and error.status_code == 409:
            return 'failed', 'conflict'
    if isinstance(error, (ClientDisconnect, OSError)):
        return 'cancelled', 'cancelled'
    nested = getattr(error, 'exceptions', ())
    if nested:
        return _transfer_outcome(nested[0], source=source)
    return 'failed', 'unavailable'


class _AuditedFileResponse(StreamingResponse):
    def __init__(self, *args, audit, actor, target, terminal, source_errors, **kwargs):
        super().__init__(*args, **kwargs)
        self._audit = audit
        self._audit_actor = actor
        self._audit_target = target
        self._terminal = terminal
        self._source_errors = source_errors
        self._invoked = False

    async def __call__(self, scope, receive, send):
        if self._invoked:
            raise RuntimeError('file_response_already_sent')
        self._invoked = True
        complete = False
        error = None
        disconnected = False
        async def observed_send(message):
            nonlocal complete
            await send(message)
            if message['type'] == 'http.response.body' and not message.get('more_body', False):
                complete = True
        async def observed_receive():
            nonlocal disconnected
            message = await receive()
            if message['type'] == 'http.disconnect':
                disconnected = True
            return message
        try:
            await super().__call__(scope, observed_receive, observed_send)
        except BaseException as exc:
            error = exc
            raise
        finally:
            outcome, reason = (('success', '') if complete else
                               _transfer_outcome(self._source_errors[0], source=True) if self._source_errors else
                               _transfer_outcome(error) if error is not None else
                               ('cancelled', 'cancelled') if disconnected else ('unknown', 'unavailable'))
            try:
                # No await or detached thread here. SQLite timeout bounds lock
                # waiting, not a failing disk's complete system-call duration.
                from datetime import datetime, timezone
                self._audit.queue_durable_event({**self._terminal, 'occurred_at':datetime.now(timezone.utc).isoformat(), 'phase':'finished',
                    'outcome':outcome, 'reason_code':reason}, self._audit_actor,
                    scope_tenant_id=self._audit_target, deliver=False)
            except (sqlite3.Error, OSError, ValueError):
                try:
                    logging.getLogger(__name__).warning('文件传输结束审计未持久保存；开始记录保持结果未知')
                except Exception:
                    pass  # A failing log handler cannot replace the send failure.


def _current_transfer_actor(principal, resolve_account):
    from ..store import _authority_read
    from dsh_plugin_runtime.host import require_principal
    p = require_principal(principal)
    with _authority_read(resolve_account):
        actor = resolve_account(p.account_id)
    if (not actor or actor.get('disabled') or actor.get('status') == 'disabled' or
            (actor.get('account_id'), actor.get('tenant_id')) != (p.account_id, p.tenant_id)):
        raise HTTPException(403, '当前账号已失效')
    return actor


def _start_transfer(fid, principal, info, touched, attachment):
    from ..auth import account_context, security_audit_for_account_resolver
    from dsh_plugin_runtime.governance_usage import active_plugin
    if active_plugin.get() is not None:
        raise PermissionError('platform_transfer_required')
    actor = _current_transfer_actor(principal, account_context)
    if (not isinstance(touched, dict) or touched.get('id') != fid or
            not isinstance(touched.get('tenant'), str) or not touched['tenant']):
        raise ValueError('invalid_file_access_response')
    service = security_audit_for_account_resolver(account_context)
    if service is None:
        raise ValueError('audit_platform_source_required')
    if attachment:
        try:
            service.ready()
        except PermissionError as exc:
            raise ValueError('audit_receiver_unavailable') from exc
        actor = _current_transfer_actor(principal, account_context)
    operation_id = secrets.token_hex(16)
    action = 'file.download' if attachment else 'file.open'
    event = {'category':'file', 'operation_id':operation_id, 'object_id':fid,
             'before_version':'file-version:' + str(info['version'])}
    started = service.queue_durable_event({**event, 'action':action + '_started',
        'event_id':secrets.token_hex(16), 'phase':'started', 'outcome':'unknown'}, actor,
        scope_tenant_id=touched['tenant'], deliver=True)
    terminal = {**event, 'event_id':secrets.token_hex(16), 'action':action + '_server_finished'}
    return service, actor, touched['tenant'], terminal, started


def binary_response(fid,principal,*,attachment,standalone=None):
    # Reads remain available at quota: stream bounded verified chunks rather than
    # creating a second physical file. Parser snapshots still reserve disk bytes.
    if standalone is None:
        from ..auth import account_context
        host_for = _host
    else:
        host_for, account_context = standalone
        if not attachment:raise ValueError('independent_inline_open_unavailable')
    service=HostedFileAccessService(host_for)
    def current_description(fid, principal):
        try:return service.invoke({'action':'describe','file_ref':fid},principal)
        except (ValueError,HostError,RuntimeError,PermissionError) as exc:http_error(exc)
    info=current_description(fid,principal)
    identity=service._identity(info,fid)
    if standalone is None:
        touched = catalog('touch_file',principal,file_id=fid)
        try:
            audit, actor, target, terminal, started = _start_transfer(fid, principal, info, touched, attachment)
        except (sqlite3.Error, OSError, ValueError):
            raise HTTPException(503, '无法持久记录文件传输，请稍后重试') from None
    else:
        _current_transfer_actor(principal, account_context)
        try:_result(host_for().call('resource-library','invoke',{'action':'touch_file','file_id':fid},principal))
        except (ValueError,HostError,RuntimeError,PermissionError) as exc:http_error(exc)
    source_errors = []
    async def chunks():
        try:
            offset=0
            while offset<info['total_bytes']:
                maximum=min(MAX_CHUNK_BYTES,info['total_bytes']-offset)
                reply=await asyncio.to_thread(service.invoke,{'action':'read','file_ref':fid,
                    'expected_version':info['version'],'expected_sha256':info['sha256'],
                    'offset':offset,'max_bytes':maximum},principal)
                if service._identity(reply,fid)!=identity:raise ValueError('file_changed')
                data=base64.b64decode(reply['content_base64'],validate=True)
                end=offset+len(data)
                if (not data or len(data)>maximum or reply.get('offset')!=offset
                        or reply.get('next_offset')!=end or type(reply.get('eof')) is not bool
                        or reply['eof']!=(end==info['total_bytes'])):
                    raise ValueError('invalid_file_access_response')
                # Final current identity/authority check precedes exposing each body.
                fresh=await asyncio.to_thread(current_description,fid,principal)
                if service._identity(fresh,fid)!=identity:raise ValueError('file_changed')
                await asyncio.to_thread(_current_transfer_actor, principal, account_context)
                yield data
                offset=end
        except BaseException as error:
            # Preserve provider/read errors before Starlette converts OSError
            # into ClientDisconnect. This does not intercept send() failures.
            source_errors.append(error)
            raise
    kind='attachment' if attachment else 'inline'
    filename=quote(info['name'],safe='')
    if standalone is not None:
        return StreamingResponse(chunks(),media_type='application/octet-stream',headers={
            'Cache-Control':'private, no-store','Content-Length':str(info['total_bytes']),
            'X-Content-Type-Options':'nosniff','Content-Disposition':f"attachment; filename*=UTF-8''{filename}"})
    return _AuditedFileResponse(chunks(), audit=audit, actor=actor, target=target, terminal=terminal, source_errors=source_errors, media_type=mimetypes.guess_type(info['name'])[0] or 'application/octet-stream',
        headers={'Cache-Control':'private, no-store','Content-Length':str(info['total_bytes']),
                 'X-Audit-Operation':terminal['operation_id'], 'X-Audit-Event':started['event_id'],
                 'X-Audit-Status':'pending' if started['pending'] else 'recorded',
                 'Content-Disposition':f"{kind}; filename*=UTF-8''{filename}"})


def file_status(fid,principal):
    try:return _result(_host().call('resource-library','query',{'action':'file_status','file_ref':fid},principal))
    except (ValueError,HostError,RuntimeError,PermissionError) as exc:http_error(exc)


def upload_action(request,principal,*,deadline=None,cancel_event=None):
    """Private authenticated upload/lifecycle adapter, not an ordinary SDK issuer."""
    from ..trusted_actions import trusted_call
    payload={'action':'upload','request':request}
    if deadline is not None:payload['deadline']=deadline
    host=_host();method=request['action']
    try:
        if method=='status':return _result(host.call('resource-library','query',payload,principal,cancel_event=cancel_event))
        return _result(trusted_call(host,'resource-library','upload.'+method,payload,principal,
                                   cancel_event=cancel_event,deadline=deadline))
    except (ValueError,HostError,RuntimeError,PermissionError) as exc:http_error(exc)
