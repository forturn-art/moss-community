"""Durable, redacted frontend error delivery to the configured FDE Bug Desk."""
import hashlib
import hmac
import json
import logging
import os
import re
import sqlite3
import stat
import threading
import time
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from urllib.request import ProxyHandler, Request as HttpRequest, build_opener

from fastapi import Depends, HTTPException, Request
from starlette.concurrency import run_in_threadpool

SOURCE_PATH = '/api/v1/frontend-errors'
CENTRAL_PATH = '/api/v1/operations/frontend-errors/v1'
_LOG = logging.getLogger(__name__)
_ID = re.compile(r'[A-Za-z0-9_.:-]{1,100}')
_SHA = re.compile(r'[0-9a-f]{64}')
_TOKEN = re.compile(r'[A-Za-z0-9_-]{40,100}')
_RUN = re.compile(r'[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}|[0-9a-f]{32}')
_BUG = re.compile(r'fb_[0-9a-f]{24}')
_CODES = {
    'browser': {'script_error', 'promise_rejected', 'page_render_failed', 'crypto_uuid_unavailable',
                'type_error', 'reference_error', 'syntax_error', 'range_error'},
    'api': {'network_error'},
    'plugin': {'plugin_failed', 'plugin_receipt_invalid'},
    'conversation': {'execution_error', 'model_protocol', 'final_delivery_invalid', 'record_storage',
                     'conversation_worker_failed', 'timeout', 'model_request_limit_exhausted',
                     'budget_exhausted', 'model_unavailable', 'provider_rate_limit', 'no_result'},
}
_AREAS = {
    'browser': {'page'}, 'api': {'platform', 'conversation', 'hosted_plugin', 'files'},
    'plugin': {'hosted_plugin'}, 'conversation': {'conversation'},
}


def _json(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=False)


def _matches(pattern, value):
    return isinstance(value, str) and bool(pattern.fullmatch(value))


def _event(value):
    basic = {'kind', 'code', 'area'}
    if not isinstance(value, dict) or set(value) not in (basic, basic | {'run_id'}):
        raise ValueError('invalid_error_event')
    kind, code, area = (value[key] for key in ('kind', 'code', 'area'))
    if not all(isinstance(item, str) for item in (kind, code, area)) or area not in _AREAS.get(kind, ()):
        raise ValueError('invalid_error_event')
    if code not in _CODES[kind] and not (kind == 'api' and re.fullmatch(r'http_5\d\d', code)):
        raise ValueError('invalid_error_event')
    if 'run_id' in value and (kind != 'conversation' or not _matches(_RUN, value['run_id'])):
        raise ValueError('invalid_error_event')
    return value


async def _read_payload(request):
    if request.headers.get('content-type', '').split(';', 1)[0].strip().lower() != 'application/json':
        raise HTTPException(415, 'frontend_error_json_required')
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > 2048:
            raise HTTPException(413, 'frontend_error_body_limit')
        body.extend(chunk)
    try:
        return json.loads(body)
    except (ValueError, RecursionError):
        raise HTTPException(400, 'invalid_error_event') from None


class ErrorOutbox:
    def __init__(self, path, version):
        self.path = path
        if not _matches(_ID, version):
            raise ValueError('invalid_error_source_version')
        self.version = version
        with closing(sqlite3.connect(path)) as db, db:
            db.execute('''CREATE TABLE IF NOT EXISTS frontend_errors (
                event_id TEXT PRIMARY KEY, tenant_id TEXT NOT NULL, event TEXT NOT NULL, version TEXT NOT NULL,
                first_at INTEGER NOT NULL, last_at INTEGER NOT NULL, occurrences INTEGER NOT NULL,
                attempts INTEGER NOT NULL DEFAULT 0, retry_at INTEGER NOT NULL DEFAULT 0,
                feedback_id TEXT)''')
            db.execute('CREATE INDEX IF NOT EXISTS frontend_errors_delivery ON frontend_errors (retry_at) WHERE feedback_id IS NULL')
        os.chmod(path, 0o600)

    def record(self, event, tenant):
        event = _event(event)
        if not _matches(_ID, tenant):
            raise ValueError('invalid_error_tenant')
        now = int(time.time())
        # Keep each failed run traceable. Group repeated general errors in short windows.
        occurrence = event.get('run_id') or now // 900
        signature = [tenant, self.version, event['kind'], event['code'], event['area'], occurrence]
        event_id = hashlib.sha256(_json(signature).encode()).hexdigest()
        with closing(sqlite3.connect(self.path)) as db, db:
            inserted = db.execute('''INSERT INTO frontend_errors
                (event_id,tenant_id,event,version,first_at,last_at,occurrences) VALUES (?,?,?,?,?,?,1)
                ON CONFLICT(event_id) DO NOTHING''', (event_id, tenant, _json(event), self.version, now, now)).rowcount
            if not inserted:
                db.execute('UPDATE frontend_errors SET last_at=?, occurrences=occurrences+1 WHERE event_id=?', (now, event_id))
            feedback_id, = db.execute('SELECT feedback_id FROM frontend_errors WHERE event_id=?', (event_id,)).fetchone()
        if inserted:
            _LOG.warning('frontend_error event_id=%s area=%s kind=%s code=%s', event_id, event['area'], event['kind'], event['code'])
        return {'event_id': event_id, 'feedback_id': feedback_id}

    def deliver_once(self, binding, send, *, stopped=None):
        now = int(time.time())
        with closing(sqlite3.connect(self.path)) as db:
            rows = db.execute('''SELECT event_id, tenant_id, event, version, first_at, attempts FROM frontend_errors
                WHERE feedback_id IS NULL AND retry_at<=? ORDER BY retry_at, first_at LIMIT 24''', (now,)).fetchall()
        delivered = 0
        for event_id, tenant, event, version, first_at, attempts in rows:
            if stopped is not None and stopped.is_set():
                break
            feedback_id = None
            if tenant in binding['tenant_ids']:
                payload = {'event_id': event_id, 'source': binding['source'], 'tenant_id': tenant,
                           'version': version, 'occurred_at': first_at, 'event': json.loads(event)}
                try:
                    receipt = send(payload)
                    if receipt.get('event_id') == event_id and _matches(_BUG, receipt.get('feedback_id')):
                        feedback_id = receipt['feedback_id']
                except (OSError, RuntimeError, ValueError, AttributeError):
                    pass
            with closing(sqlite3.connect(self.path)) as db, db:
                db.execute('''UPDATE frontend_errors SET feedback_id=?, retry_at=?, attempts=attempts+1
                    WHERE event_id=? AND feedback_id IS NULL''',
                           (feedback_id, now + min(900, 15 * 2 ** min(attempts, 6)), event_id))
            if feedback_id:
                delivered += 1
                _LOG.info('frontend_error_delivered event_id=%s feedback_id=%s', event_id, feedback_id)
            elif not attempts:
                _LOG.warning('frontend_error_pending event_id=%s', event_id)
        return delivered


def mount_frontend_errors(app, outbox, current_account, owns_run):
    @app.post(SOURCE_PATH, status_code=202)
    async def record(request: Request, account=Depends(current_account)):
        try:
            event = _event(await _read_payload(request))
            if event.get('run_id') and not await run_in_threadpool(owns_run, event['run_id'], account):
                raise HTTPException(404, 'frontend_error_run_not_found')
            return await run_in_threadpool(outbox.record, event, account['tenant_id'])
        except ValueError:
            raise HTTPException(400, 'invalid_error_event') from None


def _config(path, fields):
    path = Path(path)
    info = path.stat()
    if path.is_symlink() or not stat.S_ISREG(info.st_mode) or info.st_mode & 0o077 or info.st_size > 8192:
        raise ValueError('frontend_error_private_config_required')
    value = json.loads(path.read_bytes())
    if not isinstance(value, dict) or set(value) != fields:
        raise ValueError('invalid_frontend_error_config')
    tenant_ids = value.get('tenant_ids')
    if (not _matches(_ID, value.get('source')) or not isinstance(tenant_ids, list) or not tenant_ids
            or not all(_matches(_ID, tenant) for tenant in tenant_ids)):
        raise ValueError('invalid_frontend_error_binding')
    return value


def start_delivery(app, outbox, path):
    from ..service_providers.fde_audit_sender import _NoRedirect, _validate_source_binding

    binding = _config(path, {'source', 'tenant_ids', 'origin', 'token'})
    if not isinstance(binding['origin'], str):
        raise ValueError('invalid_frontend_error_origin')
    _validate_source_binding(binding['origin'], dict.fromkeys(binding['tenant_ids'], 'approved'))
    if not _matches(_TOKEN, binding['token']):
        raise ValueError('invalid_frontend_error_token')
    opener = build_opener(ProxyHandler({}), _NoRedirect())
    stopped = threading.Event()

    def send(payload):
        request = HttpRequest(binding['origin'] + CENTRAL_PATH, data=_json(payload).encode(), method='POST',
                              headers={'Authorization': 'Bearer ' + binding['token'], 'Content-Type': 'application/json'})
        with opener.open(request, timeout=2) as response:
            if response.status != 200:
                raise ValueError('frontend_error_ack_required')
            return json.loads(response.read(2049))

    def deliver():
        while not stopped.is_set():
            try:
                outbox.deliver_once(binding, send, stopped=stopped)
            except sqlite3.Error:
                _LOG.warning('frontend_error_delivery_storage_unavailable')
            stopped.wait(5)

    worker = threading.Thread(target=deliver, name='frontend-error-delivery', daemon=True)
    def shutdown():
        stopped.set()
        worker.join(timeout=3)

    app.router.add_event_handler('startup', worker.start)
    app.router.add_event_handler('shutdown', shutdown)


def load_ingress_config(path):
    value = _config(path, {'source', 'tenant_ids', 'token_digest', 'account_id'})
    if not _matches(_SHA, value['token_digest']) or not _matches(_ID, value['account_id']):
        raise ValueError('invalid_frontend_error_binding')
    return value


class CentralErrorIngress:
    def __init__(self, path, *, source, tenant_ids, token_digest, invoke):
        self.path, self.source, self.tenant_ids = path, source, frozenset(tenant_ids)
        self.token_digest, self.invoke = token_digest, invoke
        self._lock = threading.Lock()
        with closing(sqlite3.connect(path)) as db, db:
            db.execute('''CREATE TABLE IF NOT EXISTS frontend_error_receipts (
                event_key TEXT PRIMARY KEY, request_digest TEXT NOT NULL,
                prepared_id TEXT NOT NULL, prepared_digest TEXT NOT NULL, feedback_id TEXT)''')
        os.chmod(path, 0o600)

    def authenticates(self, authorization):
        token = authorization.removeprefix('Bearer ') if authorization.startswith('Bearer ') else ''
        return _matches(_TOKEN, token) and hmac.compare_digest(hashlib.sha256(token.encode()).hexdigest(), self.token_digest)

    def ingest(self, payload):
        if not isinstance(payload, dict) or set(payload) != {'event_id', 'event', 'source', 'tenant_id', 'version', 'occurred_at'}:
            raise ValueError('invalid_error_delivery')
        event, event_id = _event(payload['event']), payload['event_id']
        occurred_at, version, tenant = payload['occurred_at'], payload['version'], payload['tenant_id']
        if payload['source'] != self.source or not _matches(_ID, tenant) or tenant not in self.tenant_ids:
            raise PermissionError('frontend_error_source_denied')
        if not _matches(_SHA, event_id) or not _matches(_ID, version) or type(occurred_at) is not int or not 0 < occurred_at < 4102444800:
            raise ValueError('invalid_error_delivery')
        stamp = datetime.fromtimestamp(occurred_at, timezone.utc).isoformat()
        event_key = hashlib.sha256(_json([self.source, tenant, event_id]).encode()).hexdigest()
        digest = hashlib.sha256(_json(payload).encode()).hexdigest()
        with self._lock, closing(sqlite3.connect(self.path)) as db:
            prior = db.execute('SELECT request_digest, prepared_id, prepared_digest, feedback_id FROM frontend_error_receipts WHERE event_key=?', (event_key,)).fetchone()
            if prior and prior[0] != digest:
                raise ValueError('frontend_error_delivery_changed')
            if prior and prior[3]:
                return {'event_id': event_id, 'feedback_id': prior[3]}
            description = (f"前台自动上报 · {event['area']} · {event['code']}\n"
                           f"来源 {self.source} · 版本 {version} · UTC {stamp}\n"
                           f"日志事件 {event_id}")
            if event.get('run_id'):
                description += f"\n本站运行 {event['run_id']}"
            if not prior:
                prior = self._prepare(db, event_key, digest)
            receipt = self._submit(prior, event_key, description)
            if (receipt.get('error') or {}).get('code') in {'prepared_not_found', 'prepare_expired'}:
                receipt = self._submit(self._prepare(db, event_key, digest), event_key, description)
            bug_id = (receipt.get('result') or {}).get('feedback_id')
            if receipt.get('ok') is not True or not _matches(_BUG, bug_id):
                raise RuntimeError('frontend_error_bug_receipt_unavailable')
            with db:
                db.execute('UPDATE frontend_error_receipts SET feedback_id=? WHERE event_key=?', (bug_id, event_key))
            return {'event_id': event_id, 'feedback_id': bug_id}

    def _prepare(self, db, event_key, digest):
        value = self.invoke({'operation': 'feedback.prepare', 'capture_mode': 'reported_only',
                             'location': {'title': '前台自动上报', 'route': '/frontend-errors'}})
        draft = value.get('result') or {}
        if (value.get('ok') is not True or not _matches(_SHA, draft.get('digest'))
                or not _matches(_ID, draft.get('prepared_id'))):
            raise RuntimeError('frontend_error_bug_prepare_unavailable')
        prepared_id, prepared_digest = draft['prepared_id'], draft['digest']
        with db:
            db.execute('''INSERT INTO frontend_error_receipts (event_key, request_digest, prepared_id, prepared_digest)
                VALUES (?,?,?,?) ON CONFLICT(event_key) DO UPDATE SET prepared_id=excluded.prepared_id,
                prepared_digest=excluded.prepared_digest''', (event_key, digest, prepared_id, prepared_digest))
        return digest, prepared_id, prepared_digest, None

    def _submit(self, prior, event_key, description):
        return self.invoke({'operation': 'feedback.submit', 'idempotency_key': 'frontend-' + event_key,
                            'prepared_id': prior[1], 'digest': prior[2], 'description': description, 'expected': ''})


def mount_central_error_ingress(app, ingress):
    @app.post(CENTRAL_PATH)
    async def receive(request: Request):
        if not ingress.authenticates(request.headers.get('authorization', '')):
            raise HTTPException(403, 'frontend_error_source_denied')
        try:
            return await run_in_threadpool(ingress.ingest, await _read_payload(request))
        except (PermissionError, ValueError) as error:
            status = 403 if isinstance(error, PermissionError) else 400
            raise HTTPException(status, 'frontend_error_delivery_rejected') from None
        except (RuntimeError, sqlite3.Error):
            raise HTTPException(503, 'frontend_error_bug_desk_unavailable') from None


def attach_fde_error_ingress(app, path, state_dir, account_context, host_provider):
    """Compose the fixed central route against the approved hosted Bug Desk."""
    from dsh_plugin_runtime.adapters import principal_from_account

    binding = load_ingress_config(path)
    account_id = binding.pop('account_id')

    def invoke(payload):
        account = account_context(account_id)
        if not account or account.get('account_id') != account_id:
            raise RuntimeError('frontend_error_receiver_account_unavailable')
        principal = principal_from_account(account)
        host = host_provider()
        provider = host.services.get('plugin_config')
        if not callable(provider):
            raise RuntimeError('frontend_error_receiver_config_unavailable')
        config = provider('diagnostics', principal)
        if config.get('enabled') is not True or not config.get('feedback_receiver_tenant_id'):
            raise RuntimeError('frontend_error_receiver_config_unavailable')
        try:
            return host.call('diagnostics', 'invoke', payload, principal, config)
        except PermissionError:
            raise RuntimeError('frontend_error_receiver_account_unavailable') from None

    ingress = CentralErrorIngress(Path(state_dir) / 'frontend-error-receipts.sqlite3', invoke=invoke, **binding)
    mount_central_error_ingress(app, ingress)
