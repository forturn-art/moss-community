"""Account-owned WeChat text channel. The host receives jobs, never iLink credentials."""
from __future__ import annotations

import base64
import hashlib
import json
import logging
import re
import secrets
import threading
import time
from urllib import error, parse, request

from .im_archive import ChannelArchive

# The source dev server only enables INFO on its configured Uvicorn logger.
LOG = logging.getLogger('uvicorn.error')

ROOT = 'https://ilinkai.weixin.qq.com'
ENDPOINTS = {
    'qr': ('POST', 'get_bot_qrcode'), 'status': ('GET', 'get_qrcode_status'),
    'start': ('POST', 'msg/notifystart'), 'poll': ('POST', 'getupdates'),
    'send': ('POST', 'sendmessage'),
}


class WechatRejected(ValueError):
    def __init__(self, status):
        super().__init__('wechat_request_rejected')
        self.status = status


class _NoRedirect(request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def _origin(value):
    match = re.fullmatch(r'https://(ilinkai(?:-[a-z0-9]{1,16})?\.weixin\.qq\.com)/?', value or '')
    if not match:
        raise WechatRejected(502)
    return 'https://' + match[1]


def _upstream(action, *, origin=ROOT, token='', query=None, payload=None):
    method, path = ENDPOINTS[action]
    url = f'{_origin(origin)}/ilink/bot/{path}'
    if query:
        url += '?' + parse.urlencode(query)
    headers = {'iLink-App-Id': 'bot', 'iLink-App-ClientVersion': '132102',
               'Content-Type': 'application/json'}
    if token:
        headers.update(Authorization='Bearer ' + token, AuthorizationType='ilink_bot_token')
        headers['X-WECHAT-UIN'] = base64.b64encode(str(secrets.randbits(32)).encode()).decode()
    data = json.dumps(payload).encode() if payload is not None else None
    opener = request.build_opener(request.ProxyHandler({}), _NoRedirect())
    try:
        with opener.open(request.Request(url, data, headers, method=method), timeout=42) as resp:
            raw = resp.read(2_000_001)
        value = json.loads(raw) if len(raw) <= 2_000_000 else None
    except error.HTTPError as exc:
        code = exc.code
        exc.close()
        if code in (401, 403):
            return {'ret': code}
        raise WechatRejected(502) from None
    except (ValueError, OSError):
        raise WechatRejected(502) from None
    if not isinstance(value, dict):
        raise WechatRejected(502)
    return value


def _result_codes(result):
    return [result[key] for key in ('ret', 'errcode') if key in result]


def _result_ok(result, *, require_ack=False):
    codes = _result_codes(result)
    return (bool(codes) or not require_ack) and all(type(code) is int and code == 0 for code in codes)


def _string(value, limit=256):
    return isinstance(value, str) and 0 < len(value.strip()) <= limit and len(value) <= limit


def _keys(params, *keys):
    if set(params) != set(keys):
        raise WechatRejected(400)


VOICE_NOTICE = '收到语音了，但微信没有提供转写。请在微信里转成文字再发给我。'


def _message_text(items):
    parts = []
    voice = False
    for item in items:
        if not isinstance(item, dict):
            continue
        kind = item.get('type')
        if kind == 3:
            voice = True
        field = {1: 'text_item', 3: 'voice_item'}.get(kind) if type(kind) is int else None
        value = item.get(field) if field else None
        if isinstance(value, dict) and isinstance(value.get('text'), str) and value['text'].strip():
            parts.append(value['text'].strip())
    return '\n'.join(parts), voice


def _archive_items(items):
    # Keep exactly the submitted text or transcript, including whitespace.
    # Media envelopes can contain expiring download keys and are never copied.
    result = []
    for item in items:
        if not isinstance(item, dict) or type(item.get('type')) is not int:
            continue
        kind = item['type']
        entry = {'type': kind}
        field = item.get({1: 'text_item', 3: 'voice_item'}.get(kind))
        if isinstance(field, dict) and isinstance(field.get('text'), str):
            entry['text'] = field['text']
        result.append(entry)
    return result


class WechatIM:
    """All mutations happen on one gateway worker; durable cursor and jobs share a write."""
    def __init__(self, store, *, upstream=_upstream, archive=None):
        self.store, self.upstream = store, upstream
        self.archive = ChannelArchive(archive)
        self.lock = threading.RLock()
        self.logins, self.polling, self.started = {}, set(), set()
        self.sending = set()

    def _key(self, scope):
        tenant, account, _instance = scope
        return 'wechat-im-' + hashlib.sha256(account.encode()).hexdigest(), tenant

    def _get(self, scope):
        name, tenant = self._key(scope)
        return self.store.get_strict(name, tenant) or {}

    def _save(self, scope, value):
        name, tenant = self._key(scope)
        self.store.set(name, value, tenant)

    @staticmethod
    def _visible(row):
        public = {key: row[key] for key in ('id', 'bot_id', 'state')}
        latest = max(row.get('jobs', {}).values(), key=lambda job: job['at'], default=None)
        if latest is not None:
            public['delivery'] = {'state': latest['state']}
        return public

    def browser(self, scope, action, params):
        if action == 'list':
            _keys(params)
            with self.lock:
                row = self._get(scope)
                return {'connections': [self._visible(row)] if row else []}
        if action == 'start':
            _keys(params, 'bot_id')
            if not _string(params['bot_id'], 160):
                raise WechatRejected(400)
            with self.lock:
                now = time.monotonic()
                self.logins = {k: v for k, v in self.logins.items() if v['expires'] > now}
                if len(self.logins) >= 128 or any(v['scope'] == scope for v in self.logins.values()):
                    raise WechatRejected(409)
                if self._get(scope):
                    raise WechatRejected(409)
                identifier = secrets.token_hex(24)
                held = {'scope': scope, 'bot_id': params['bot_id'], 'expires': now + 300,
                        'origin': ROOT, 'busy': False}
                self.logins[identifier] = held
            try:
                data = self.upstream('qr', query={'bot_type': 3}, payload={'local_token_list': []})
                qr, code = data.get('qrcode_img_content'), data.get('qrcode')
                if not _string(code) or not _string(qr, 512):
                    raise WechatRejected(502)
                parsed = parse.urlsplit(qr)
                if (parsed.scheme, parsed.netloc) != ('https', 'liteapp.weixin.qq.com') or not re.fullmatch(r'/q/[a-zA-Z0-9]+', parsed.path) or parsed.fragment:
                    raise WechatRejected(502)
                with self.lock:
                    held['code'] = code
                return {'id': identifier, 'qr': qr, 'state': 'waiting'}
            except Exception:
                with self.lock:
                    self.logins.pop(identifier, None)
                raise
        _keys(params, 'id')
        identifier = params['id']
        if not _string(identifier, 64):
            raise WechatRejected(400)
        with self.lock:
            if action == 'disconnect':
                row = self._get(scope)
                if row.get('id') != identifier:
                    raise WechatRejected(404)
                self.archive.reconcile(scope, 'wechat', row, max_age=3600, close_reason='disconnected')
                self._save(scope, {})
                self.started.discard(identifier)
                return {'state': 'disconnected'}
            held = self.logins.get(identifier)
            if not held or held['scope'] != scope:
                row = self._get(scope)
                if action == 'status' and row.get('id') == identifier:
                    return self._visible(row)
                raise WechatRejected(404)
            if action == 'cancel':
                self.logins.pop(identifier)
                return {'state': 'cancelled'}
            if action != 'status':
                raise WechatRejected(404)
            if held['expires'] <= time.monotonic():
                self.logins.pop(identifier)
                return {'state': 'expired'}
            if held['busy'] or 'code' not in held:
                return {'state': 'waiting'}
            held['busy'] = True
        try:
            data = self.upstream('status', origin=held['origin'], query={'qrcode': held['code']})
            state = data.get('status')
            with self.lock:
                if self.logins.get(identifier) is not held:
                    return {'state': 'cancelled'}
                if held['expires'] <= time.monotonic() or state in ('expired', 'invalid'):
                    self.logins.pop(identifier)
                    return {'state': 'expired'}
                if state in ('scaned_but_redirect', 'binded_redirect') and data.get('redirect_host'):
                    held['origin'] = _origin('https://' + str(data['redirect_host']))
                if state != 'confirmed':
                    return {'state': 'scanned' if state in ('scaned', 'scaned_but_redirect', 'binded_redirect') else 'waiting'}
                if not all(_string(data.get(key), limit) for key, limit in
                           [('bot_token', 4096), ('ilink_bot_id', 256), ('ilink_user_id', 256)]):
                    raise WechatRejected(502)
                row = {'id': identifier, 'bot_id': held['bot_id'], 'state': 'connected',
                       'token': data['bot_token'], 'peer': data['ilink_user_id'],
                       'remote_id': data['ilink_bot_id'], 'origin': _origin(data.get('baseurl') or held['origin']),
                       'cursor': '', 'jobs': {}}
                self._save(scope, row)
                self.logins.pop(identifier)
                return self._visible(row)
        finally:
            with self.lock:
                held['busy'] = False

    def _wire(self, action, row, **data):
        return self.upstream(action, origin=row['origin'], token=row['token'],
                             payload=dict(data, base_info={'channel_version': 'ds-bot'}))

    def _reconcile(self, scope, row):
        if self.archive.reconcile(scope, 'wechat', row, max_age=3600, sending=self.sending):
            self._save(scope, row)

    def _poll(self, scope):
        with self.lock:
            row = self._get(scope)
            self._reconcile(scope, row)
            if not row or row['state'] == 'expired' or scope in self.polling:
                return {}
            self.polling.add(scope)
        try:
            if row['id'] not in self.started:
                started = self._wire('start', row)
                if not _result_ok(started):
                    return self._poll_error(scope, row['id'], started)
                with self.lock:
                    self.started.add(row['id'])
            result = self._wire('poll', row, get_updates_buf=row['cursor'])
            if not _result_ok(result):
                return self._poll_error(scope, row['id'], result)
            messages = result.get('msgs', [])
            cursor = result.get('get_updates_buf', row['cursor'])
            if not isinstance(messages, list) or not isinstance(cursor, str) or len(cursor) > 65536 or not ({'msgs', 'get_updates_buf'} & result.keys()):
                raise WechatRejected(502)
            with self.lock:
                current = self._get(scope)
                if current.get('id') != row['id']:
                    self.started.discard(row['id'])
                    return {}
                jobs = current['jobs']
                rejected, incomplete, duplicates, accepted = 0, 0, 0, 0
                for msg in messages:
                    if not isinstance(msg, dict) or msg.get('group_id') or msg.get('from_user_id') != current['peer'] or msg.get('message_type') not in (None, 1):
                        rejected += 1
                        continue
                    raw_id = msg.get('message_id') or msg.get('client_id')
                    source_id = str(raw_id) if type(raw_id) is int else raw_id
                    context = msg.get('context_token')
                    items = msg.get('item_list')
                    has_source = _string(source_id)
                    job_id = (hashlib.sha256((current['id'] + '\0' + source_id).encode()).hexdigest()[:32]
                              if has_source else secrets.token_hex(16))
                    safe_items = items if isinstance(items, list) else []
                    text, voice = _message_text(safe_items)
                    voice_notice = voice and not text
                    content = {'peer_id': current['peer'], 'text': text, 'items': _archive_items(safe_items)}
                    if not has_source or not _string(context, 8192) or not (voice_notice or _string(text, 16000)):
                        receipt = self.archive.received(scope, 'wechat', current, job_id,
                                                        source_id if has_source else None, content)
                        self.archive.finish(receipt, current, 'refused', {'reason': 'incomplete_message'})
                        incomplete += 1
                        continue
                    existing = jobs.get(job_id)
                    previous = (existing.get('receipt_id') if existing is not None
                                else self.archive.previous_delivery(scope, 'wechat', job_id))
                    receipt = self.archive.received(scope, 'wechat', current, job_id, source_id, content)
                    if existing is not None or previous is not None:
                        self.archive.duplicate(receipt, current, previous)
                        duplicates += 1
                        continue
                    if len(jobs) >= 2048:
                        oldest = next((k for k, value in jobs.items() if value['state'] in ('sent', 'unknown', 'ignored')
                                       and time.time() - value.get('at', 0) > 7*86400), None)
                        if oldest is None:
                            self.archive.finish(receipt, current, 'refused', {'reason': 'queue_full'})
                            if accepted:
                                self._save(scope, current)
                            raise WechatRejected(429)
                        jobs.pop(oldest)
                    jobs[job_id] = {'state': 'queued', 'text': text, 'context': context,
                                    'secret': secrets.token_hex(32), 'at': time.time(), **receipt}
                    if voice_notice:
                        jobs[job_id]['voice_notice'] = True
                    accepted += 1
                if messages:
                    LOG.info('wechat incoming batch count=%d accepted=%d scope_rejected=%d incomplete=%d duplicate=%d',
                             len(messages), accepted, rejected, incomplete, duplicates)
                if current['cursor'] != cursor or current['jobs'] != row['jobs'] or current['state'] != 'connected':
                    current['cursor'], current['state'] = cursor, 'connected'
                    self._save(scope, current)
                return {}
        except WechatRejected:
            self._poll_error(scope, row['id'], {})
            raise
        finally:
            with self.lock:
                self.polling.discard(scope)

    def _poll_error(self, scope, identifier, result):
        with self.lock:
            row = self._get(scope)
            if row.get('id') != identifier:
                return {}
            state = 'expired' if any(code in (-14, 401, 403) for code in _result_codes(result)) else 'reconnecting'
            if row['state'] != state:
                if state == 'expired':
                    self.archive.reconcile(scope, 'wechat', row, max_age=3600, sending=self.sending,
                                           close_reason='binding_expired')
                row['state'] = state
                self._save(scope, row)
            self.started.discard(identifier)
            if state == 'reconnecting':
                raise WechatRejected(502)
            return {}

    def _authority(self, row, handle):
        if row.get('state') not in ('connected', 'reconnecting') or not _string(handle, 64):
            return None
        return next(((key, job) for key, job in row['jobs'].items() if job.get('state') == 'working'
                     and time.time() - job['at'] < 3600 and secrets.compare_digest(job['secret'], handle)), None)

    def active(self, scope, handle):
        with self.lock:
            return self._authority(self._get(scope), handle) is not None

    def archive_receipt(self, scope, handle):
        with self.lock:
            found = self._authority(self._get(scope), handle)
            return found[1].get('receipt_id') if found else None

    def host(self, scope, action, params):
        if action == 'wechat_poll':
            _keys(params)
            return self._poll(scope)
        if action == 'wechat_next':
            _keys(params)
            with self.lock:
                row = self._get(scope)
                self._reconcile(scope, row)
                if row.get('state') not in ('connected', 'reconnecting'):
                    return {}
                for key, job in row['jobs'].items():
                    if job.get('state') in ('queued', 'working') and time.time() - job['at'] < 3600:
                        if job['state'] == 'queued':
                            job['state'] = 'working'
                            self._save(scope, row)
                        if job.get('voice_notice'):
                            handle = job['secret']
                            break
                        return {'id': key, 'connection_id': row['id'], 'bot_id': row['bot_id'],
                                'text': job['text'], 'handle': job['secret'], 'session_id': row.get('session_id'),
                                'admitted': job.get('admitted', False)}
                else:
                    return {}
            self._reply(scope, handle, VOICE_NOTICE)
            return {}
        if action in ('wechat_session', 'wechat_admit'):
            _keys(params, 'handle', 'session_id')
            if not _string(params['session_id'], 160):
                raise WechatRejected(400)
            with self.lock:
                row = self._get(scope)
                found = self._authority(row, params['handle'])
                if not found:
                    raise WechatRejected(404)
                if action == 'wechat_session':
                    if not row.get('session_id'):
                        row['session_id'] = params['session_id']
                        self._save(scope, row)
                    self.archive.session(found[1], row['session_id'])
                    return {'session_id': row['session_id']}
                if row.get('session_id') != params['session_id']:
                    raise WechatRejected(404)
                if found[1].get('admitted'):
                    return {'admitted': False}
                self.archive.event(found[1], 'bot_admitted', {'session_id': row['session_id']}, 'admitted')
                found[1]['admitted'] = True
                self._save(scope, row)
                return {'admitted': True}
        _keys(params, 'handle', 'text')
        if action != 'wechat_reply' or not isinstance(params['text'], str) or len(params['text']) > 16000:
            raise WechatRejected(400)
        return self._reply(scope, params['handle'], params['text'])

    def _reply(self, scope, handle, text):
        with self.lock:
            row = self._get(scope)
            found = self._authority(row, handle)
            if not found:
                raise WechatRejected(404)
            key, job = found
            text = text.strip()
            context = job['context']
            self.archive.event(job, 'reply_prepared', {'text': text}, 'reply')
            # Never retry a send whose delivery might have succeeded. Persist
            # the claim before any external request and drop the private input.
            row['jobs'][key] = self.archive.compact(job, 'sending')
            self._save(scope, row)
            self.sending.add(key)
        outcome = 'ignored'
        attempted = acknowledged = 0
        try:
            for offset in range(0, len(text), 900):
                part = text[offset:offset + 900]
                with self.lock:
                    if self._get(scope).get('id') != row['id']:
                        break
                    self.archive.event(job, 'send_attempt', {'part': attempted + 1, 'text': part},
                                       f'attempt-{offset}')
                attempted += 1
                outcome = 'unknown'
                try:
                    response = self._wire('send', row, msg={'from_user_id': '', 'to_user_id': row['peer'],
                        'client_id': f'dsh-{key}-{offset}', 'message_type': 2, 'message_state': 2,
                        'context_token': context, 'item_list': [{'type': 1, 'text_item': {'text': part}}]})
                except (WechatRejected, OSError):
                    self.archive.event(job, 'vendor_receipt', {'part': attempted, 'acknowledged': False,
                                       'reason': 'transport_error'}, f'receipt-{offset}')
                    break
                acknowledged_part = _result_ok(response, require_ack=True)
                codes = {k: response[k] for k in ('ret', 'errcode') if type(response.get(k)) is int}
                self.archive.event(job, 'vendor_receipt', {'part': attempted, 'acknowledged': acknowledged_part,
                                   **codes}, f'receipt-{offset}')
                if not acknowledged_part:
                    break
                acknowledged += 1
            else:
                if text:
                    outcome = 'sent'
            status = 'delivery_unknown' if outcome == 'unknown' else 'completed'
            facts = {'attempted_parts': attempted, 'acknowledged_parts': acknowledged}
            with self.lock:
                current = self._get(scope)
                if current.get('id') == row['id'] and current['jobs'][key]['state'] == 'sending':
                    terminal = current['jobs'][key] = self.archive.terminal(job, outcome, status, **facts)
                    self._save(scope, current)
                    if self.archive.flush(terminal, current):
                        self._save(scope, current)
                else:
                    self.archive.event(job, 'late_delivery_result', {'delivery_state': outcome, **facts},
                                       'late-delivery')
            return {'state': outcome}
        finally:
            with self.lock:
                self.sending.discard(key)
