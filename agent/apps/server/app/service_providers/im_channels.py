"""Managed, account-owned IM. Vendor credentials and reply targets stay in the platform."""
from __future__ import annotations

import hashlib
import json
import re
import secrets
import threading
import time
from urllib import error, parse, request

from .im_archive import ChannelArchive

FIELDS = {
    'telegram': {'token'}, 'feishu': {'domain', 'app_id', 'app_secret'},
    'dingtalk': {'client_id', 'client_secret'}, 'wecom': {'bot_id', 'secret'},
    'qq': {'app_id', 'app_secret'}, 'discord': {'token'}, 'slack': {'app_token', 'bot_token'},
}
ACTIVE_STATES = {'ready_to_test', 'connected'}
MAX_JOBS = 512
MAX_JOB_AGE = 3600


class ImRejected(ValueError):
    def __init__(self, status):
        super().__init__('im_request_rejected')
        self.status = status


def check_endpoint(url, scheme, hosts):
    if not isinstance(url, str) or len(url) > 4096 or not url.isascii() or re.search(r'[\x00-\x20\x7f\\#]', url):
        raise ImRejected(502)
    try:
        endpoint = parse.urlsplit(url)
        valid = endpoint.scheme == scheme and endpoint.netloc in (set(hosts) | {h+':443' for h in hosts})
    except ValueError:
        valid = False
    if not valid:
        raise ImRejected(502)
    return url


class _NoRedirect(request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def _post(url, payload=None, headers=None):
    opener = request.build_opener(request.ProxyHandler({}), _NoRedirect())
    req = request.Request(url, None if payload is None else json.dumps(payload).encode(),
                          {'Content-Type': 'application/json', **(headers or {})})
    try:
        with opener.open(req, timeout=20) as resp:
            raw = resp.read(1_000_001)
        value = json.loads(raw) if len(raw) <= 1_000_000 else None
    except error.HTTPError as exc:
        code = exc.code
        exc.close()
        raise ImRejected(422 if code in (401, 403, 404) else 502) from None
    except (ValueError, OSError):
        raise ImRejected(502) from None
    if not isinstance(value, dict):
        raise ImRejected(502)
    return value


def _text(value, size=256):
    return isinstance(value, str) and 0 < len(value) <= size and bool(value.strip())


def _keys(value, *expected):
    if type(value) is not dict or set(value) != set(expected):
        raise ImRejected(400)


class Telegram:
    def __init__(self, *, request=_post):
        self.request = request

    def _call(self, fields, operation, data):
        token = fields['token']
        if operation not in {'getMe', 'getUpdates', 'sendMessage'} or not re.fullmatch(r'[0-9]{4,20}:[a-zA-Z0-9_-]{16,150}', token):
            raise ImRejected(400)
        url = check_endpoint(f'https://api.telegram.org/bot{token}/{operation}', 'https', {'api.telegram.org'})
        value = self.request(url, data)
        if not isinstance(value, dict) or value.get('ok') is not True:
            raise ImRejected(422 if isinstance(value, dict) and value.get('error_code') in (401, 403, 404, 409) else 502)
        return value.get('result')

    def validate(self, fields):
        actor = self._call(fields, 'getMe', {})
        if not isinstance(actor, dict) or type(actor.get('id')) is not int or not _text(actor.get('username'), 100):
            raise ImRejected(502)
        return str(actor['id']), '@' + actor['username']

    def poll(self, fields, cursor, accept):
        events = self._call(fields, 'getUpdates', {'timeout': 0, 'offset': cursor, 'limit': 25, 'allowed_updates': ['message']})
        if not isinstance(events, list) or len(events) > 25:
            raise ImRejected(502)
        for event in events:
            if not isinstance(event, dict) or type(event.get('update_id')) is not int:
                raise ImRejected(502)
            update_id = event['update_id']
            if update_id < cursor:
                continue
            msg = event.get('message')
            if isinstance(msg, dict):
                chat, sender, message_id = msg.get('chat'), msg.get('from'), msg.get('message_id')
                if (isinstance(chat, dict) and isinstance(sender, dict)
                        and chat.get('type') == 'private' and not sender.get('is_bot')
                        and type(chat.get('id')) is int and type(sender.get('id')) is int
                        and type(message_id) is int and message_id > 0 and _text(msg.get('text'), 4096)):
                    accept(str(sender['id']), str(chat['id']), str(message_id), msg['text'], [chat['id'], message_id])
            cursor = update_id + 1
        return cursor

    def reply(self, fields, target, text):
        return self.reply_with_receipt(fields, target, text)[0]

    def reply_with_receipt(self, fields, target, text, *, before_send=None):
        chat, message_id = target
        outgoing = text[:4096]
        if before_send is not None:
            before_send(outgoing)
        answer = self._call(fields, 'sendMessage', {'chat_id': chat, 'text': outgoing,
            'reply_parameters': {'message_id': message_id, 'allow_sending_without_reply': False}})
        acknowledged = isinstance(answer, dict) and type(answer.get('message_id')) is int
        return acknowledged, {'vendor_message_id': str(answer['message_id'])} if acknowledged else {}


class ImChannels:
    def __init__(self, store, adapters=None, *, archive=None):
        self.store = store
        self.archive = ChannelArchive(archive)
        self.adapters = ({'telegram': Telegram(), **{k: SocketVendor(k) for k in SocketVendor.hosts}}
                         if adapters is None else dict(adapters))
        self.lock = threading.RLock()
        self.polling = set()
        self.workers = {}
        self.closed = False

    def _name(self, scope):
        tenant, account, instance = scope
        if not all(_text(v, 500) for v in scope):
            raise ImRejected(404)
        return 'im-channels-' + hashlib.sha256(json.dumps([account, instance]).encode()).hexdigest(), tenant

    def _load(self, scope):
        if self.closed:
            raise ImRejected(404)
        name, tenant = self._name(scope)
        return self.store.get_strict(name, tenant) or {}

    def _save(self, scope, rows):
        name, tenant = self._name(scope)
        self.store.set(name, rows, tenant)

    @staticmethod
    def _visible(row):
        return {k: row[k] for k in ('id', 'channel', 'bot_id', 'name', 'state', 'delivery', 'transport') if k in row}

    def browser(self, scope, action, params):
        if action == 'list':
            _keys(params)
            with self.lock:
                return {'channels': list(self.adapters), 'connections': [self._visible(r) for r in self._load(scope).values()]}
        if action == 'start':
            _keys(params, 'channel', 'bot_id', 'fields')
            channel, bot_id, fields = (params[k] for k in ('channel', 'bot_id', 'fields'))
            if not isinstance(channel, str) or channel not in self.adapters:
                raise ImRejected(404)
            _keys(fields, *FIELDS[channel])
            if (not _text(bot_id, 160) or not all(_text(v, 2048) for v in fields.values())
                    or channel == 'feishu' and fields['domain'] not in ('feishu', 'lark')):
                raise ImRejected(400)
            with self.lock:
                if channel in self._load(scope):
                    raise ImRejected(409)
            application, name = self.adapters[channel].validate(fields)
            if not _text(application) or not _text(name, 160):
                raise ImRejected(502)
            with self.lock:
                rows = self._load(scope)
                if channel in rows:
                    raise ImRejected(409)
                # One active connection per external application across the service.
                # The private store index contains owner references, never credentials.
                owner = self._name(scope)
                key = hashlib.sha256(json.dumps([channel, application]).encode()).hexdigest()
                index = self.store.get_strict('im-channel-applications', '') or {}
                if key in index:
                    raise ImRejected(409)
                pair_code = 'DSH-' + secrets.token_hex(8)
                row = {'id': secrets.token_hex(24), 'channel': channel, 'bot_id': bot_id, 'name': name,
                       'fields': fields, 'app_key': key, 'state': 'pairing', 'pair_code': pair_code,
                       'pair_expires': time.time()+600, 'cursor': 0, 'jobs': {}}
                # If persisting the connection fails, release its reservation.
                index[key] = list(owner)
                self.store.set('im-channel-applications', index, '')
                try:
                    rows[channel] = row
                    self._save(scope, rows)
                except Exception:
                    index.pop(key, None)
                    self.store.set('im-channel-applications', index, '')
                    raise
                return {**self._visible(row), 'pair_code': pair_code}
        _keys(params, 'id')
        if action != 'disconnect':
            raise ImRejected(404)
        with self.lock:
            rows = self._load(scope)
            channel = next((k for k, row in rows.items() if row['id'] == params['id']), None)
            if channel is None:
                raise ImRejected(404)
            self.archive.reconcile(scope, channel, rows[channel], max_age=MAX_JOB_AGE, close_reason='disconnected')
            worker = self.workers.pop((scope, channel), None)
            if worker:
                worker.stop.set()
            key = rows.pop(channel)['app_key']
            self._save(scope, rows)
            index = self.store.get_strict('im-channel-applications', '') or {}
            if index.get(key) == list(self._name(scope)):
                index.pop(key)
                self.store.set('im-channel-applications', index, '')
            return {'state': 'disconnected'}

    def _accept(self, scope, row, peer, chat, source, text, target):
        if not all(_text(v) for v in (peer, chat, source)):
            return False
        if row['state'] == 'pairing':
            if (_text(text, 16000) and time.time() < row['pair_expires']
                    and secrets.compare_digest(text.encode(), row['pair_code'].encode())):
                row.update(peer=peer, chat=chat, state='ready_to_test', pair_message_id=source,
                           pair_digest=hashlib.sha256(text.encode()).hexdigest())
                row.pop('pair_code')
                row.pop('pair_expires')
                return True
            return False
        if row['state'] not in ACTIVE_STATES or (peer, chat) != (row['peer'], row['chat']):
            return False
        if (source == row.get('pair_message_id') or isinstance(text, str) and len(text) == 20
                and hashlib.sha256(text.encode()).hexdigest() == row.get('pair_digest')):
            return False
        job_id = hashlib.sha256(json.dumps([row['id'], source]).encode()).hexdigest()[:32]
        channel = row['channel']
        content = {'peer_id': peer, 'chat_id': chat, 'text': text if isinstance(text, str) else None}
        if not _text(text, 16000):
            receipt = self.archive.received(scope, channel, row, job_id, source, content)
            self.archive.finish(receipt, row, 'refused', {'reason': 'unsupported_text'})
            return False
        jobs = row['jobs']
        existing = jobs.get(job_id)
        previous = (existing.get('receipt_id') if existing is not None
                    else self.archive.previous_delivery(scope, channel, job_id))
        receipt = self.archive.received(scope, channel, row, job_id, source, content)
        if existing is not None or previous is not None:
            self.archive.duplicate(receipt, row, previous)
            return False
        if len(jobs) >= MAX_JOBS:
            oldest = next((k for k, job in jobs.items() if job['state'] in ('sent', 'unknown', 'ignored')
                           and not job.get('archive_pending') and time.time() - job['at'] > 7*86400), None)
            if oldest is None:
                self.archive.finish(receipt, row, 'refused', {'reason': 'queue_full'})
                raise ImRejected(429)
            del jobs[oldest]
        jobs[job_id] = {'state': 'queued', 'handle': secrets.token_hex(32), 'text': text,
                        'target': target, 'at': time.time(), **receipt}
        row['delivery'] = 'received'
        return True

    def _reconcile(self, scope, rows):
        changed = False
        for channel, row in rows.items():
            if self.archive.reconcile(scope, channel, row, max_age=MAX_JOB_AGE):
                changed = True
        if changed:
            self._save(scope, rows)

    def _poll(self, scope):
        with self.lock:
            rows = self._load(scope)
            self._reconcile(scope, rows)
            pending = [row for k, row in rows.items() if k in self.adapters and (scope, k) not in self.polling]
        for row in pending:
            key = row['channel']
            with self.lock:
                current = self._load(scope).get(key)
                if not current or current['id'] != row['id'] or (scope, key) in self.polling:
                    continue
                if current['state'] == 'expired':
                    continue
                if current['state'] == 'pairing' and current['pair_expires'] <= time.time():
                    current.pop('pair_code')
                    current.pop('pair_expires')
                    current.pop('fields')
                    worker = self.workers.pop((scope, key), None)
                    if worker:
                        worker.stop.set()
                    current['state'] = 'expired'
                    self._save(scope, {**self._load(scope), key: current})
                    continue
                if isinstance(self.adapters[key], SocketVendor):
                    self._socket_worker(scope, current)
                    continue
                self.polling.add((scope, key))
            events = []
            try:
                try:
                    cursor = self.adapters[key].poll(current['fields'], current['cursor'],
                                                     lambda *args: events.append(args))
                except (ImRejected, OSError):
                    with self.lock:
                        if self.closed:
                            return {}
                        rows = self._load(scope)
                        row = rows.get(key)
                        if row and row['id'] == current['id'] and row.get('transport') != 'reconnecting':
                            row['transport'] = 'reconnecting'
                            self._save(scope, rows)
                    continue
                with self.lock:
                    rows = self._load(scope)
                    row = rows.get(key)
                    if row is None or row['id'] != current['id']:
                        continue
                    dirty = cursor != row['cursor'] or bool(events) or row.get('transport') == 'reconnecting'
                    accepted = False
                    try:
                        for args in events:
                            if self._accept(scope, row, *args):
                                accepted = True
                    except Exception:
                        if accepted:
                            self._save(scope, rows)
                        raise
                    row.update(cursor=cursor, transport='ready')
                    if dirty:
                        self._save(scope, rows)
            finally:
                with self.lock:
                    self.polling.discard((scope, key))
        return {}

    def _socket_worker(self, scope, row):
        key = (scope, row['channel'])
        worker = self.workers.get(key)
        if worker and worker.thread.is_alive() and not worker.stop.is_set():
            worker.renew()
            return
        if len(self.workers) >= 64 and key not in self.workers:
            return
        adapter = self.adapters[row['channel']]
        worker = SocketWorker(adapter, row['fields'])

        def current(rows):
            item = rows.get(row['channel'])
            if (item is None or item['id'] != row['id'] or worker.stop.is_set()
                    or self.workers.get(key) is not worker):
                raise ImRejected(404)
            if item['state'] == 'pairing' and item['pair_expires'] <= time.time():
                raise ImRejected(404)
            return item

        def incoming(*event):
            with self.lock:
                rows = self._load(scope)
                item = current(rows)
                if row['channel'] == 'wecom':
                    peer, chat, source, text, target = event
                    event = (peer, chat, source, text, [worker.generation, *target])
                if self._accept(scope, item, *event):
                    self._save(scope, rows)

        def status(value):
            with self.lock:
                rows = self._load(scope)
                item = current(rows)
                if item.get('transport') != value:
                    item['transport'] = value
                    self._save(scope, rows)

        def run():
            try:
                worker.run(incoming, status)
            finally:
                with self.lock:
                    if self.workers.get(key) is worker:
                        self.workers.pop(key, None)

        worker.thread = threading.Thread(target=run, name='im-vendor', daemon=True)
        self.workers[key] = worker
        worker.thread.start()

    @staticmethod
    def _job(rows, handle):
        if not isinstance(handle, str) or not re.fullmatch('[0-9a-f]{64}', handle):
            return None
        for row in rows.values():
            if row['state'] not in ACTIVE_STATES:
                continue
            for key, job in row['jobs'].items():
                if job['state'] == 'working' and time.time()-job['at'] < MAX_JOB_AGE and secrets.compare_digest(handle, job['handle']):
                    return row, key, job
        return None

    def active(self, scope, handle):
        with self.lock:
            return not self.closed and self._job(self._load(scope), handle) is not None

    def archive_receipt(self, scope, handle):
        with self.lock:
            found = self._job(self._load(scope), handle) if not self.closed else None
            return found[2].get('receipt_id') if found else None

    def host(self, scope, action, params):
        if action == 'poll':
            _keys(params)
            return self._poll(scope)
        if action == 'reply':
            _keys(params, 'handle', 'text')
            if not isinstance(params['text'], str) or len(params['text']) > 16000:
                raise ImRejected(400)
            return self._reply(scope, params['handle'], params['text'].strip())
        with self.lock:
            rows = self._load(scope)
            if action == 'next':
                _keys(params)
                self._reconcile(scope, rows)
                for row in rows.values():
                    if row['state'] not in ACTIVE_STATES:
                        continue
                    for key, job in row['jobs'].items():
                        if job['state'] in {'working', 'queued'} and time.time()-job['at'] < MAX_JOB_AGE:
                            if job['state'] == 'queued':
                                job['state'] = 'working'
                                self._save(scope, rows)
                            return {'id': key, 'channel': row['channel'], 'bot_id': row['bot_id'], 'text': job['text'],
                                    'handle': job['handle'], 'session_id': row.get('session_id'),
                                    'admitted': job.get('admitted', False)}
                return {}
            _keys(params, 'handle', 'session_id')
            if action not in {'session', 'admit'} or not _text(params['session_id'], 160):
                raise ImRejected(400)
            found = self._job(rows, params['handle'])
            if not found:
                raise ImRejected(404)
            row, _, job = found
            if action == 'session':
                if 'session_id' not in row:
                    row['session_id'] = params['session_id']
                    self._save(scope, rows)
                self.archive.session(job, row['session_id'])
                return {'session_id': row['session_id']}
            if row.get('session_id') != params['session_id']:
                raise ImRejected(404)
            if job.get('admitted'):
                return {'admitted': False}
            self.archive.event(job, 'bot_admitted', {'session_id': row['session_id']}, 'admitted')
            job['admitted'] = True
            self._save(scope, rows)
            return {'admitted': True}

    def _reply(self, scope, handle, text):
        # Hold this connection's revocation lock across its bounded vendor send.
        # A successful disconnect cannot race a later send with stale credentials.
        with self.lock:
            rows = self._load(scope)
            found = self._job(rows, handle)
            if not found:
                raise ImRejected(404)
            row, key, job = found
            if text and not job.get('admitted'):
                self.archive.event(job, 'reply_refused', {'reason': 'job_not_admitted'}, 'unadmitted-reply')
                raise ImRejected(409)
            self.archive.event(job, 'reply_prepared', {'text': text}, 'reply')
            row['jobs'][key] = self.archive.compact(job, 'sending')
            self._save(scope, rows)
            attempted = False

            def before_send(outgoing, *, boundary='vendor'):
                nonlocal attempted
                self.archive.event(job, 'send_attempt', {'text': outgoing, 'boundary': boundary}, 'attempt')
                attempted = True

            state = 'ignored'
            receipt = {}
            if text:
                adapter = self.adapters[row['channel']]
                target = job['target']
                try:
                    if row['channel'] == 'wecom' and isinstance(adapter, SocketVendor):
                        worker = self.workers.get((scope, 'wecom'))
                        if (worker and worker.live() and len(target) == 2
                                and getattr(worker, 'generation', None) == target[0]):
                            sent, receipt = adapter.reply_with_receipt(row['fields'], target[1:], text,
                                socket_send=lambda packet: worker.send(packet, generation=target[0]),
                                before_send=before_send)
                        else:
                            sent, receipt = False, {'reason': 'original_socket_unavailable', 'socket_written': False}
                    elif hasattr(adapter, 'reply_with_receipt'):
                        sent, receipt = adapter.reply_with_receipt(row['fields'], target, text, before_send=before_send)
                    else:
                        before_send(text, boundary='adapter')
                        sent = adapter.reply(row['fields'], target, text)
                    state = 'sent' if sent is True else 'unknown'
                except (ImRejected, OSError) as exc:
                    state = 'unknown'
                    receipt = {'reason': 'transport_error'}
                    if isinstance(exc, ImRejected):
                        receipt['gateway_status'] = exc.status
                        if row['channel'] == 'wecom' and exc.status == 404:
                            receipt.update(reason='original_socket_unavailable', socket_written=False)
            row['delivery'] = state
            if state == 'sent':
                row['state'] = 'connected'
            status = 'delivery_unknown' if state == 'unknown' else 'completed'
            facts = {'attempted': attempted, 'acknowledged': state == 'sent', **receipt}
            terminal = row['jobs'][key] = self.archive.terminal(job, state, status, **facts)
            self._save(scope, rows)
            if self.archive.flush(terminal, row):
                self._save(scope, rows)
            return {'state': state}

    def close(self):
        with self.lock:
            self.closed = True
            workers = list(self.workers.values())
            self.workers.clear()
            for worker in workers:
                worker.stop.set()
        for worker in workers:
            worker.thread.join(timeout=0.2)


def _nested(value, *keys):
    for key in keys:
        if not isinstance(value, dict):
            return None
        value = value.get(key)
    return value


def _json(raw):
    if not isinstance(raw, (str, bytes)) or len(raw) > 262144:
        raise ImRejected(502)
    try:
        data = json.loads(raw)
    except (ValueError, UnicodeError, RecursionError):
        raise ImRejected(502) from None
    if not isinstance(data, dict):
        raise ImRejected(502)
    return data


# The five protobuf fields used by the Feishu/Lark pbbp2 frame. See
# vendor/ds-bot-im-0.3.6/NOTICE for upstream protocol attribution.
def _varint(number):
    if not 0 <= number < 2**64:
        raise ImRejected(502)
    out = bytearray()
    while number >= 128:
        out.append((number & 127) | 128)
        number >>= 7
    return bytes(out) + bytes([number])


def _wire_field(number, value):
    if isinstance(value, int):
        return _varint(number*8) + _varint(value)
    if isinstance(value, str):
        value = value.encode()
    return _varint(number*8+2) + _varint(len(value)) + value


def _wire_fields(raw):
    if not isinstance(raw, bytes) or len(raw) > 262144:
        raise ImRejected(502)
    pos = 0

    def number():
        nonlocal pos
        result = 0
        for shift in range(0, 70, 7):
            if pos >= len(raw):
                break
            byte = raw[pos]
            pos += 1
            result |= (byte & 127) << shift
            if byte < 128 and result < 2**64:
                return result
        raise ImRejected(502)

    while pos < len(raw):
        tag = number()
        if tag & 7 == 0:
            yield tag >> 3, number()
        elif tag & 7 == 2:
            length = number()
            if length > len(raw)-pos:
                raise ImRejected(502)
            yield tag >> 3, raw[pos:pos+length]
            pos += length
        else:
            raise ImRejected(502)


def feishu_frame(seq, log, service, method, headers, body=None):
    data = b''.join(_wire_field(i, value) for i, value in enumerate((seq, log, service, method), 1))
    for key, value in headers.items():
        data += _wire_field(5, _wire_field(1, key) + _wire_field(2, value))
    if body is not None:
        data += _wire_field(8, body if isinstance(body, bytes) else json.dumps(body).encode())
    return data


def _feishu_parse(raw):
    numbers, headers, body = {}, {}, b''
    for key, value in _wire_fields(raw):
        if key in (1, 2, 3, 4) and type(value) is int:
            numbers[key] = value
        elif key == 5:
            pair = dict(_wire_fields(value))
            if all(isinstance(pair.get(k), bytes) for k in (1, 2)):
                headers[pair[1].decode()] = pair[2].decode()
        elif key == 8 and isinstance(value, bytes):
            body = value
    return [numbers.get(k, 0) for k in (1, 2, 3, 4)], headers, body


def _id(value, pattern=r'[a-zA-Z0-9_.-]{1,256}'):
    if not isinstance(value, str) or not re.fullmatch(pattern, value):
        raise ImRejected(502)
    return value


def _socket(url):
    from websockets.sync.client import reconnect

    class NoRedirectSocket(reconnect):
        def process_redirect(self, exc):
            return exc

    return NoRedirectSocket(url, proxy=None, open_timeout=8, close_timeout=0.5,
                            max_size=262144, max_queue=16, compression=None).connect()


class SocketVendor:
    # Exact known gateway hosts; connections outside these sets fail closed.
    hosts = {
        'slack': {'wss.slack.com','wss-primary.slack.com','wss-backup.slack.com'},
        'discord': {'gateway.discord.gg'},
        'qq': {'api.sgroup.qq.com','api.bot.qq.com'},
        'dingtalk': {'wss-open-connection.dingtalk.com','wss-open-connection.dg-work.cn'},
        'wecom': {'openws.work.weixin.qq.com'},
        'feishu': {'msg-frontier.feishu.cn','msg-frontier.larksuite.com'},
    }

    def __init__(self, channel, *, request=_post, socket=_socket):
        self.channel, self.request, self.socket = channel, request, socket

    def _http(self, url, data=None, auth=None):
        check_endpoint(url, 'https', {'slack.com','discord.com','api.sgroup.qq.com','bots.qq.com',
            'api.dingtalk.com','oapi.dingtalk.com','open.feishu.cn','open.larksuite.com'})
        return self.request(url, data, {'Authorization': auth} if auth else None)

    def _base(self, fields):
        return 'https://open.larksuite.com' if fields['domain'] == 'lark' else 'https://open.feishu.cn'

    def _token(self, fields):
        if self.channel == 'qq':
            value = self._http('https://bots.qq.com/app/getAppAccessToken',
                               {'appId':fields['app_id'],'clientSecret':fields['app_secret']}).get('access_token')
        elif self.channel == 'feishu':
            value = self._http(self._base(fields)+'/open-apis/auth/v3/tenant_access_token/internal',
                               {'app_id':fields['app_id'],'app_secret':fields['app_secret']}).get('tenant_access_token')
        else:
            value = fields.get('bot_token') or fields.get('token')
        if not _text(value, 2048) or not value.isascii() or re.search(r'[^a-zA-Z0-9_./+-]', value):
            raise ImRejected(422)
        return value

    def _discover(self, fields):
        key = self.channel
        if key == 'slack':
            token = _id(fields['app_token'], r'xapp-[a-zA-Z0-9-]{5,512}')
            url = self._http('https://slack.com/api/apps.connections.open', {}, 'Bearer '+token).get('url')
        elif key == 'discord':
            url = 'wss://gateway.discord.gg/?v=10&encoding=json'
        elif key == 'qq':
            url = self._http('https://api.sgroup.qq.com/gateway', auth='QQBot '+self._token(fields)).get('url')
        elif key == 'dingtalk':
            answer = self._http('https://api.dingtalk.com/v1.0/gateway/connections/open',
                {'clientId':fields['client_id'],'clientSecret':fields['client_secret'],'ua':'dsh',
                 'subscriptions':[{'type':'CALLBACK','topic':'/v1.0/im/bot/messages/get'}]})
            endpoint = check_endpoint(answer.get('endpoint'), 'wss', self.hosts[key])
            if parse.urlsplit(endpoint).query or not _text(answer.get('ticket'), 1000):
                raise ImRejected(422)
            url = endpoint+'?'+parse.urlencode({'ticket':answer['ticket']})
        elif key == 'wecom':
            url = 'wss://openws.work.weixin.qq.com'
        else:
            value = self._http(self._base(fields)+'/callback/ws/endpoint',
                 {'AppID':fields['app_id'],'AppSecret':fields['app_secret']}, 'Bearer '+self._token(fields))
            url = _nested(value, 'data', 'URL')
        return check_endpoint(url, 'wss', self.hosts[key])

    def validate(self, fields):
        key = self.channel
        if key == 'slack':
            value = self._http('https://slack.com/api/auth.test', {}, 'Bearer '+self._token(fields))
            if value.get('ok') is not True or not value.get('bot_id'):
                raise ImRejected(422)
            self._discover(fields)
            return _id(value.get('user_id')), str(value.get('user') or value['user_id'])[:160]
        if key == 'discord':
            value = self._http('https://discord.com/api/v10/users/@me', auth='Bot '+self._token(fields))
            if value.get('bot') is not True:
                raise ImRejected(422)
            return _id(value.get('id')), str(value.get('username') or value['id'])[:160]
        application = fields.get('app_id') or fields.get('client_id') or fields.get('bot_id')
        if key == 'wecom':
            with self.socket(self._discover(fields)) as socket:
                socket.send(json.dumps(self._subscription(fields)))
                answer = _json(socket.recv(timeout=6))
                if answer.get('errcode') != 0 or _nested(answer, 'headers','req_id') != 'dsh-subscribe':
                    raise ImRejected(422)
        else:
            self._discover(fields)
        return _id(application), application

    @staticmethod
    def _subscription(fields):
        return {'cmd':'aibot_subscribe','headers':{'req_id':'dsh-subscribe'},
                'body':{'bot_id':fields['bot_id'],'secret':fields['secret']}}

    def event(self, fields, packet, send, accept):
        key = self.channel
        if key == 'feishu':
            nums, headers, payload = _feishu_parse(packet)
            if nums[3] == 0 and headers.get('type') == 'ping':
                send(feishu_frame(*nums, {**headers,'type':'pong'}))
            if nums[3] != 1 or headers.get('type') != 'event':
                return
            # First release accepts single-frame private text only.
            if headers.get('sum', '1') != '1':
                return
            event = _json(payload)
            if _nested(event,'header','event_type') == 'im.message.receive_v1':
                peer = _nested(event,'event','sender','sender_id','open_id')
                msg = _nested(event,'event','message')
                if (isinstance(msg,dict) and msg.get('chat_type') == 'p2p' and msg.get('message_type') == 'text'
                        and _nested(event,'event','sender','sender_type') == 'user'):
                    source = msg.get('message_id')
                    accept(peer, msg.get('chat_id'), source, _json(msg.get('content')).get('text'), [source])
            send(feishu_frame(*nums, {**headers,'biz_rt':'0'}, {'code':200}))
        elif key == 'slack':
            event = _nested(packet, 'payload','event')
            if (packet.get('type') == 'events_api' and isinstance(event,dict)
                    and event.get('type') == 'message' and event.get('channel_type') == 'im'
                    and not any(event.get(k) for k in ('bot_id','subtype','files'))):
                peer, chat, source = (event.get(k) for k in ('user','channel','ts'))
                accept(peer, chat, source, event.get('text'), [chat, event.get('thread_ts') or source])
            if _text(packet.get('envelope_id')):
                send({'envelope_id':packet['envelope_id']})
        elif key in ('discord','qq'):
            msg = packet.get('d')
            if packet.get('op') != 0 or not isinstance(msg,dict):
                return
            if key == 'discord' and packet.get('t') == 'MESSAGE_CREATE' and not any(msg.get(k) for k in ('guild_id','webhook_id','attachments')) and not _nested(msg,'author','bot'):
                peer, chat, source = _nested(msg,'author','id'), msg.get('channel_id'), msg.get('id')
            elif key == 'qq' and packet.get('t') == 'C2C_MESSAGE_CREATE' and not msg.get('attachments'):
                chat = peer = _nested(msg,'author','user_openid')
                source = msg.get('id')
            else:
                return
            accept(peer, chat, source, msg.get('content'), [chat, source])
        elif key == 'dingtalk':
            message_id = _nested(packet,'headers','messageId')
            if not _text(message_id):
                return
            msg = _json(packet.get('data') or '{}')
            if packet.get('type') == 'CALLBACK' and msg.get('conversationType') == '1' and msg.get('msgtype') == 'text':
                peer = msg.get('senderStaffId') or msg.get('senderId')
                hook = check_endpoint(msg.get('sessionWebhook'), 'https', {'oapi.dingtalk.com','api.dingtalk.com'})
                if parse.urlsplit(hook).path != '/robot/sendBySession':
                    raise ImRejected(502)
                expires = msg.get('sessionWebhookExpiredTime')
                if type(expires) is not int:
                    expires = int((time.time()+600)*1000)
                accept(peer, msg.get('conversationId') or peer, msg.get('msgId'), _nested(msg,'text','content'), [hook, expires])
            send({'specVersion':'1.0','code':200,'headers':{'appType':'STREAM','clientId':fields['client_id'],
                    'messageId':message_id,'time':str(int(time.time()*1000))},'message':'OK',
                    'data':json.dumps('pong' if packet.get('type') == 'SYSTEM' else {})})
        elif packet.get('cmd') == 'aibot_msg_callback':
            body = packet.get('body')
            if isinstance(body,dict) and body.get('chattype') == 'single' and body.get('msgtype') == 'text':
                peer = _nested(body,'from','userid')
                req_id = _id(_nested(packet,'headers','req_id'))
                accept(peer, peer, body.get('msgid'), _nested(body,'text','content'), [req_id])

    def reply(self, fields, target, text, *, socket_send=None):
        return self.reply_with_receipt(fields, target, text, socket_send=socket_send)[0]

    def reply_with_receipt(self, fields, target, text, *, socket_send=None, before_send=None):
        key = self.channel
        outgoing = text[:2000 if key in ('discord', 'qq') else 3000]

        def dispatch():
            if before_send is not None:
                before_send(outgoing)

        if key == 'wecom':
            if socket_send is not None:
                request_id = _id(target[0])
                dispatch()
                socket_send({'cmd':'aibot_respond_msg','headers':{'req_id':request_id},
                             'body':{'msgtype':'markdown','markdown':{'content':outgoing}}})
            # This callback writes a socket frame. It cannot confirm vendor acceptance.
            return False, {'reason': 'no_vendor_receipt' if socket_send is not None else 'original_socket_unavailable',
                           'socket_written': socket_send is not None}
        if key == 'dingtalk':
            url = check_endpoint(target[0], 'https', {'oapi.dingtalk.com','api.dingtalk.com'})
            if parse.urlsplit(url).path != '/robot/sendBySession' or time.time()*1000 >= target[1]:
                raise ImRejected(502)
            dispatch()
            value = self.request(url, {'msgtype':'markdown','markdown':{'title':'机器人回复','text':outgoing}}, None)
            code = value.get('errcode')
            return type(code) is int and code == 0, {'vendor_code': code} if type(code) is int else {}
        token = self._token(fields)
        if key == 'slack':
            payload = {'channel':_id(target[0]), 'thread_ts':_id(target[1],r'[0-9]{1,20}\.[0-9]{1,12}'),
                       'text':outgoing,'mrkdwn':False}
            dispatch()
            value = self._http('https://slack.com/api/chat.postMessage', payload, 'Bearer '+token)
            acknowledged, message_id = value.get('ok') is True, value.get('ts')
        elif key == 'discord':
            url = 'https://discord.com/api/v10/channels/'+_id(target[0],r'[0-9]{1,25}')+'/messages'
            payload = {'content':outgoing,'message_reference':{'message_id':_id(target[1],r'[0-9]{1,25}'),
                       'fail_if_not_exists':True},'allowed_mentions':{'parse':[],'replied_user':False}}
            dispatch()
            value = self._http(url, payload, 'Bot '+token)
            message_id = value.get('id')
            acknowledged = bool(message_id)
        elif key == 'qq':
            url = 'https://api.sgroup.qq.com/v2/users/'+_id(target[0])+'/messages'
            payload = {'content':outgoing,'msg_type':0,'msg_id':_id(target[1]),'msg_seq':1}
            dispatch()
            value = self._http(url, payload, 'QQBot '+token)
            message_id = value.get('id')
            acknowledged = bool(message_id) and value.get('code') is None
        else:
            url = self._base(fields)+'/open-apis/im/v1/messages/'+_id(target[0])+'/reply'
            dispatch()
            value = self._http(url, {'msg_type':'text','content':json.dumps({'text':outgoing},ensure_ascii=False)},
                               'Bearer '+token)
            message_id = _nested(value,'data','message_id')
            acknowledged = type(value.get('code')) is int and value['code'] == 0 and bool(message_id)
        facts = {}
        if isinstance(message_id, str) and re.fullmatch(r'[a-zA-Z0-9_.-]{1,256}', message_id):
            facts['vendor_message_id'] = message_id
        if type(value.get('code')) is int:
            facts['vendor_code'] = value['code']
        return acknowledged, facts


class SocketWorker:
    """The host renews a short lease; a disabled plugin stops vendor traffic."""
    def __init__(self, adapter, fields):
        self.adapter, self.fields = adapter, fields
        self.stop = threading.Event()
        self.thread = self.socket = None
        self.deadline = 0
        self.renew()

    def renew(self):
        self.deadline = time.monotonic()+30

    def live(self):
        return not self.stop.is_set() and time.monotonic() < self.deadline

    def send(self, packet, *, generation=None):
        socket = self.socket
        if (socket is None or not self.live()
                or generation is not None and generation != getattr(self, 'generation', None)):
            raise ImRejected(404)
        try:
            socket.send(packet if isinstance(packet,bytes) else json.dumps(packet))
        except Exception:
            raise ImRejected(502) from None

    def run(self, accept, status):
        sequence = session = None
        attempt = 0
        while self.live():
            try:
                status('connecting' if not attempt else 'reconnecting')
                url = self.adapter._discover(self.fields)
                if not self.live():
                    break
                with self.adapter.socket(url) as socket:
                    self.adapter_url = url
                    self.generation = secrets.token_hex(16)
                    self.socket = socket
                    sequence, session = self._listen(socket, accept, status, sequence, session)
            except ImRejected as exc:
                if exc.status == 404:
                    break
            except (OSError, ValueError, UnicodeError, TypeError):
                pass
            except Exception:
                # Vendor clients can raise transport-specific handshake/close errors.
                pass
            finally:
                self.socket = None
            attempt += 1
            self.stop.wait(min(2**min(attempt, 5), 20))

    def _listen(self, socket, accept, status, sequence, session):
        key = self.adapter.channel
        now = time.monotonic
        ready = key in ('dingtalk','feishu')
        if ready:
            status('ready')
        if key == 'wecom':
            self.send(self.adapter._subscription(self.fields))
        token = self.adapter._token(self.fields) if key in ('discord','qq') else None
        if key == 'qq':
            token = 'QQBot '+token
        step = 30 if key in ('wecom', 'feishu') else None
        heartbeat = now()+step if step else float('inf')
        service_id = parse.parse_qs(parse.urlsplit(self.adapter_url).query).get('service_id',[''])[0] if key == 'feishu' else ''
        feishu_service = int(service_id) if service_id.isascii() and service_id.isdecimal() and len(service_id) < 9 else None
        if feishu_service is not None:
            self.send(feishu_frame(0, 0, feishu_service, 0, {'type':'ping'}))
        authenticated = now()+12
        waiting_ack = False
        while self.live():
            if not ready and now() > authenticated:
                break
            if now() >= heartbeat:
                if key in ('discord','qq'):
                    if waiting_ack:
                        break
                    self.send({'op':1,'d':sequence})
                    waiting_ack = True
                elif key == 'wecom':
                    self.send({'cmd':'ping','headers':{'req_id':secrets.token_hex(8)}})
                elif feishu_service is not None:
                    self.send(feishu_frame(0, 0, feishu_service, 0, {'type':'ping'}))
                heartbeat = now()+step
            try:
                raw = socket.recv(timeout=1)
            except TimeoutError:
                continue
            if key == 'feishu':
                if feishu_service is None:
                    feishu_service = _feishu_parse(raw)[0][2]
                self.adapter.event(self.fields, raw, self.send, accept)
                continue
            packet = _json(raw)
            if key in ('discord','qq'):
                op, kind, data = packet.get('op'), packet.get('t'), packet.get('d')
                if op == 10:
                    ms = _nested(data,'heartbeat_interval')
                    step = min(max(ms/1000, 1), 120) if type(ms) is int else 30
                    heartbeat = now()+step
                    if session is not None and sequence is not None:
                        self.send({'op':6,'d':{'token':token,'session_id':session,'seq':sequence}})
                    else:
                        props = {'os':'macos','browser':'dsh','device':'dsh'}
                        self.send({'op':2,'d':{'token':token,'intents':1<<12 if key=='discord' else 1<<25,
                                             'properties':props, **({'shard':[0,1]} if key=='qq' else {})}})
                    continue
                if op == 11:
                    waiting_ack = False
                if op == 1:
                    self.send({'op':1,'d':sequence})
                if op == 7:
                    break
                if op == 9:
                    if data is not True:
                        sequence = session = None
                    break
                if kind in ('READY','RESUMED'):
                    if kind == 'READY':
                        session = _nested(data,'session_id')
                    status('ready')
                    ready = True
                if ready:
                    self.adapter.event(self.fields, packet, self.send, accept)
                if type(packet.get('s')) is int:
                    sequence = packet['s']
            elif key == 'wecom':
                if _nested(packet,'headers','req_id') == 'dsh-subscribe':
                    if packet.get('errcode') != 0:
                        break
                    status('ready')
                    ready = True
                elif ready:
                    self.adapter.event(self.fields, packet, self.send, accept)
            elif key == 'slack':
                if packet.get('type') == 'hello':
                    status('ready')
                    ready = True
                elif packet.get('type') == 'disconnect' and packet.get('reason') != 'warning':
                    break
                elif ready:
                    self.adapter.event(self.fields, packet, self.send, accept)
            else:
                self.adapter.event(self.fields, packet, self.send, accept)
        return sequence, session
