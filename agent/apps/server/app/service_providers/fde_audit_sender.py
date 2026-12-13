"""Background transfer of committed platform facts to the FDE audit ingress."""
import hashlib
import json
import logging
import os
import re
import sqlite3
import stat
import threading
import time
from contextlib import closing
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener


_ID = re.compile(r'[A-Za-z0-9_.:-]{1,128}')
_TOKEN = re.compile(r'[A-Za-z0-9_-]{40,100}')
_PATH = '/api/v1/operations/audit-deliveries/v1'
_LOG = logging.getLogger(__name__)


def _json(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(',', ':')).encode()


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _http_post(origin, token):
    opener = build_opener(ProxyHandler({}), _NoRedirect())

    def send(item):
        data = _json(item)
        if len(data) > 65536:
            raise ValueError('audit_delivery_limit')
        request = Request(origin + _PATH, data=data, headers={
            'Authorization': 'Bearer ' + token, 'Content-Type': 'application/json'})
        with opener.open(request, timeout=1.5) as response:
            if response.status != 200:
                raise ValueError('audit_ack_unconfirmed')
            return json.loads(response.read(513))  # Fixed, small ACK.
    return send


def _validate_source_binding(origin, tenant_map):
    url = urlsplit(origin)
    if (url.scheme != 'https' or not url.hostname or url.username or url.password
            or url.path or url.query or url.fragment or any(c.isspace() for c in origin)
            or not isinstance(tenant_map, dict) or not tenant_map
            or any(not isinstance(v, str) or not _ID.fullmatch(v)
                   for pair in tenant_map.items() for v in pair)):
        raise ValueError('audit_sender_config_invalid')


def _aware_timestamp(value):
    timestamp = datetime.fromisoformat(value)
    if timestamp.utcoffset() is None:
        raise ValueError('audit_timestamp_timezone_required')
    return timestamp


def load_fde_audit_cutoff(*, required=False):
    value = os.environ.get('DSH_FDE_AUDIT_NOT_BEFORE')
    if value is None and not required:
        return None
    if not value:
        raise ValueError('audit_cutoff_required')
    return _aware_timestamp(value)


class FdeAuditSender:
    def __init__(self, ack_path, origin, tenant_map, sources, post, *, not_before=None):
        _validate_source_binding(origin, tenant_map)
        self.ack_path = Path(ack_path)
        self.origin, self.tenant_map = origin, dict(tenant_map)
        self.sources, self.post = sources, post
        self.not_before = not_before
        self.cursors = {}
        self.offset = 0
        self.stop = threading.Event()
        self.worker = None

    def _envelope(self, event, raw):
        facts = json.loads(raw)
        if (not isinstance(facts, dict) or facts.get('event_id') != event or not _ID.fullmatch(event)
                or not facts.get('occurred_at') or any(type(v) is not str for v in facts.values())):
            raise ValueError('audit_source_fact_invalid')
        target = self.tenant_map.get(facts.get('tenant_id'))
        if not target or 'actor_tenant_id' in facts:
            return None
        if self.not_before is not None and _aware_timestamp(facts['occurred_at']) < self.not_before:
            return None
        if facts.get('actor_kind') == 'platform_system' and facts.get('account_id') == '':
            source = 'platform_system'
        elif 'actor_kind' not in facts and facts.get('account_id'):
            source = 'authenticated'
        else:
            return None
        envelope = {'source': source, 'facts': facts}
        fingerprint = hashlib.sha256(_json({**envelope, 'facts':{**facts,'tenant_id':target}})).hexdigest()
        return envelope, fingerprint

    @staticmethod
    def _read(path, after, not_before=None):
        if not path.is_file():
            return []
        with closing(sqlite3.connect(path.resolve().as_uri()+'?mode=ro', uri=True, timeout=.25)) as db:
            if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='security_audit_outbox'").fetchone():
                return []
            where = 'rowid>?'
            params = (after,)
            if not_before is not None:
                where += (" AND julianday(CASE WHEN json_valid(body) "
                          "THEN json_extract(body, '$.occurred_at') END) >= julianday(?)")
                params += (not_before.isoformat(),)
            return db.execute('SELECT rowid,event_id,body FROM security_audit_outbox '
                              'WHERE '+where+' ORDER BY rowid LIMIT 24', params).fetchall()

    def _send(self, db, event, raw):
        item = self._envelope(event, raw)
        if item is None:
            return False
        payload, fingerprint = item
        key = (self.origin, event)
        prior = db.execute('SELECT fingerprint FROM fde_ack WHERE origin=? AND event_id=?', key).fetchone()
        if prior is not None:
            if prior[0] != fingerprint:
                raise ValueError('audit_source_fact_changed')
            return False
        ack = self.post(payload)
        if (type(ack) is not dict or ack.get('recorded') is not True or
                ack != {'recorded':True,'event_id':event,'fingerprint':fingerprint}):
            raise ValueError('audit_ack_unconfirmed')
        with db:
            db.execute('INSERT INTO fde_ack(origin,event_id,fingerprint) VALUES(?,?,?)', (*key,fingerprint))
        return True

    def poll(self):
        """One bounded scan. Network requests never hold a source transaction."""
        delivered = failed = 0
        paths = tuple(self.sources())
        if not paths:
            return (0, 0)
        offset = self.offset % len(paths)
        self.offset += 1
        deadline = time.monotonic() + 2
        with closing(sqlite3.connect(self.ack_path, timeout=.25)) as db:
            db.execute('CREATE TABLE IF NOT EXISTS fde_ack (origin TEXT,event_id TEXT,fingerprint TEXT,'
                       'PRIMARY KEY(origin,event_id))')
            for path in paths[offset:]+paths[:offset]:
                if self.stop.is_set() or time.monotonic() >= deadline:
                    break
                try:
                    rows = self._read(path, self.cursors.get(path, 0), self.not_before)
                except (OSError, sqlite3.Error):
                    failed += 1
                    continue
                for index, (rowid, event, raw) in enumerate(rows):
                    if self.stop.is_set() or time.monotonic() >= deadline:
                        break
                    try:
                        delivered += self._send(db, event, raw)
                    except (OSError, sqlite3.Error, ValueError, TypeError):
                        failed += 1
                    self.cursors[path] = 0 if len(rows) < 24 and index == len(rows)-1 else rowid
                if not rows:
                    self.cursors[path] = 0
        return delivered, failed

    def _work(self):
        delay = 2
        while not self.stop.is_set():
            try:
                delivered, failed = self.poll()
            except (OSError, sqlite3.Error):
                delivered, failed = 0, 1
            delay = min(delay*2, 60) if failed and not delivered else 2
            self.stop.wait(delay)

    def close(self):
        self.stop.set()
        if self.worker is not None:
            self.worker.join(timeout=4)


def load_fde_audit_sender_config(path):
    if not path:
        raise ValueError('audit_sender_config_required')
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), 'rb') as file:
        mode = os.fstat(file.fileno())
        if not stat.S_ISREG(mode.st_mode) or mode.st_uid != os.getuid() or mode.st_mode & 0o077:
            raise ValueError('audit_sender_config_permissions')
        raw = file.read(8193)
        if len(raw) > 8192:
            raise ValueError('audit_sender_config_limit')
        config = json.loads(raw)
    if (type(config) is not dict or set(config) != {'origin','tenant_map','token'}
            or not isinstance(config['origin'], str) or not isinstance(config['token'], str)
            or not _TOKEN.fullmatch(config['token'])):
        raise ValueError('audit_sender_config_invalid')
    _validate_source_binding(config['origin'], config['tenant_map'])
    return config


def start_fde_audit_sender(ack_path, sources):
    path = os.environ.get('DSH_FDE_AUDIT_SENDER_FILE')
    if not path or os.environ.get('DSH_PAUSE_BACKGROUND') == '1':
        return None
    try:
        config = load_fde_audit_sender_config(path)
        not_before = load_fde_audit_cutoff(required=os.environ.get('DSH_FDE_AUDIT_LOCAL_FIRST') == '1')
        origin = config['origin']
        sender = FdeAuditSender(ack_path, origin, config['tenant_map'], sources,
                                _http_post(origin, config['token']), not_before=not_before)
        sender.worker = threading.Thread(target=sender._work, name='fde-audit-sender', daemon=True)
        sender.worker.start()
        return sender
    except (ValueError, OSError, RuntimeError):
        _LOG.error('FDE 审计发送未启用：请检查源站专用配置')
        return None
