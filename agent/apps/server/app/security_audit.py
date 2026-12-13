"""Structured platform audit. Business outboxes own commit; delivery never repeats business.

Only bounded identifiers and reason codes cross this boundary. No business bodies,
credentials, or caller supplied identities are accepted as event fields.
"""
import json
import re
import secrets
import sqlite3
from contextlib import contextmanager, closing, nullcontext
from datetime import datetime, timezone
from pathlib import Path
from dsh_plugin_runtime.host import HostError


_IDENTIFIER = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:@/\-]{0,159}$")
_FIELDS = frozenset(('event_id', 'category', 'action', 'object_id', 'operation_id',
                     'request_id', 'parent_id', 'client_id', 'tool', 'conversation',
                     'plugin', 'before_version', 'after_version', 'phase', 'outcome',
                     'reason_code', 'occurred_at', 'proof_source', 'subject_account_id'))
# Shared public v2 reason contract: producers reject unsupported codes before commit.
from dsh_plugin_runtime.audit_outbox import AUDIT_REASON_CODES as _REASONS



def _now():
    return datetime.now(timezone.utc).isoformat()


def _json(value):
    return json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(',', ':'))


def _identifier(value, *, empty=True):
    if type(value) is not str or not ((empty and value == '') or _IDENTIFIER.fullmatch(value)):
        raise ValueError('invalid_audit_identifier')
    return value


def _timestamp(value):
    if type(value) is not str or len(value) > 40:
        raise ValueError('invalid_audit_time')
    try:
        parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
        if parsed.tzinfo is None:
            raise ValueError()
        return parsed.astimezone(timezone.utc).isoformat()
    except ValueError:
        raise ValueError('invalid_audit_time') from None


def _event_fields(event):
    if type(event) is dict and 'compatibility' in event:
        from dsh_plugin_runtime.audit_service import validate_legacy_audit_metadata
        row=validate_legacy_audit_metadata(event)
        if 'occurred_at' in row:row['occurred_at']=_timestamp(row['occurred_at'])
        return row
    if type(event) is not dict or set(event) - _FIELDS:
        raise ValueError('invalid_audit_fields')
    row = {key: _identifier(value) for key, value in event.items()
           if key != 'occurred_at'}
    for key in ('category', 'action', 'phase', 'outcome'):
        if not row.get(key):
            raise ValueError('missing_audit_field')
    if row['phase'] not in ('started', 'finished') or row['outcome'] not in (
            'unknown', 'success', 'failed', 'denied', 'cancelled'):
        raise ValueError('invalid_audit_outcome')
    if row['phase'] == 'started' and row['outcome'] != 'unknown':
        raise ValueError('unconfirmed_audit_outcome')
    if row.get('reason_code', '') not in _REASONS:
        raise ValueError('invalid_audit_reason')
    if 'proof_source' in row and row['proof_source'] != 'provider_transaction_recovered':
        raise ValueError('invalid_audit_proof_source')
    row['event_id'] = row.get('event_id') or secrets.token_hex(16)
    if 'occurred_at' in event:
        row['occurred_at'] = _timestamp(event['occurred_at'])
    return row


def _facts(event, actor, *, scope_tenant_id=None):
    row = _event_fields(event)
    anonymous = actor is None
    if anonymous and (row['category'], row['action'], row['phase'], row['outcome']) != (
            'auth', 'auth.login_failed', 'finished', 'denied'):
        raise ValueError('invalid_anonymous_audit')
    identity = actor or {}
    row['tenant_id'] = _identifier(identity.get('tenant_id', ''), empty=anonymous)
    row['account_id'] = _identifier(identity.get('account_id', ''), empty=anonymous)
    if scope_tenant_id is not None:
        if anonymous:
            raise ValueError('invalid_anonymous_audit_scope')
        target = _identifier(scope_tenant_id, empty=False)
        if target != row['tenant_id']:
            row['actor_tenant_id'] = row['tenant_id']
            row['tenant_id'] = target
    return row


_SYSTEM_ACTIONS = frozenset(('client.request_received', 'client.pending_expired',
                              'client.idle_expired', 'client.invitation_expired'))


def _system_facts(event, tenant_id):
    """Internal platform producer only; unavailable to normal events or SDK RPC."""
    row = _event_fields(event)
    if (row['category'] != 'client' or row['action'] not in _SYSTEM_ACTIONS or
            row['phase'] != 'finished' or row['outcome'] != 'success' or
            'proof_source' in row or 'subject_account_id' in row):
        raise ValueError('invalid_system_audit')
    return {**row, 'tenant_id': _identifier(tenant_id), 'account_id': '',
            'actor_kind': 'platform_system'}


def init_outbox(connection):
    """Initialize outside business transactions. Never used to commit business."""
    connection.execute('''CREATE TABLE IF NOT EXISTS security_audit_outbox (
        event_id TEXT PRIMARY KEY, body TEXT NOT NULL, delivered_at TEXT)''')


def queue_event(connection, event, actor, *, scope_tenant_id=None):
    """Called by trusted platform business code inside its own transaction."""
    return _queue_facts(connection, _facts(event, actor, scope_tenant_id=scope_tenant_id))


def queue_system_event(connection, event, *, tenant_id):
    return _queue_facts(connection, _system_facts(event, tenant_id))


def _queue_facts(connection, row):
    if not connection.in_transaction:
        raise ValueError('audit_outbox_requires_business_transaction')
    prior = connection.execute('SELECT body FROM security_audit_outbox WHERE event_id=?',
                               (row['event_id'],)).fetchone()
    if prior:
        row.setdefault('occurred_at', json.loads(prior[0])['occurred_at'])
        if prior[0] != _json(row):
            raise ValueError('audit_idempotency_conflict')
    else:
        row.setdefault('occurred_at', _now())
        connection.execute('INSERT INTO security_audit_outbox(event_id,body) VALUES (?,?)',
                           (row['event_id'], _json(row)))
    return row['event_id']


class _SourceOutbox:
    """Existing platform-owned durable source protocol, shared during migration."""
    def queue_durable_event(self, event, actor, *, scope_tenant_id=None, deliver=False):
        """Platform producer only; local commit precedes optional one-event delivery.

        Terminal HTTP cleanup uses deliver=False: one synchronous local write,
        no batch replay or detached worker, even after caller cancellation.
        """
        if self._platform_source is None:
            raise ValueError('audit_platform_source_required')
        facts = _facts(event, actor, scope_tenant_id=scope_tenant_id)
        uri = self._platform_source.resolve().as_uri() + '?mode=rw'
        with closing(sqlite3.connect(uri, uri=True, timeout=0.25)) as source:
            init_outbox(source)
            with source:
                source.execute('BEGIN IMMEDIATE')
                event_id = _queue_facts(source, facts)
        pending = True
        if deliver:
            try:
                pending = self.drain_outbox(self._platform_source, limit=1, event_id=event_id)['pending'] != 0
            except (sqlite3.Error, OSError, ValueError, HostError):
                pass  # The local fact is committed; recovery never repeats HTTP.
        return {'event_id': event_id, 'pending': pending}

    def recover_outboxes(self, sources):
        """A busy platform source must not take healthy audit history offline."""
        if not isinstance(sources, (tuple, list)) or len(sources) > 8:
            raise ValueError('invalid_audit_sources')
        results = []
        for source in sources:
            try:
                results.append(self.drain_outbox(source, limit=100))
            except (OSError, sqlite3.Error, ValueError, PermissionError):
                import logging
                logging.getLogger(__name__).warning('平台审计来源待补记；查询继续使用已接收记录')
                results.append({'delivered': None, 'pending': None, 'error': 'audit_source_pending'})
        return results

    def drain_outbox(self, source_path, *, limit=100, event_id=None):
        if type(limit) is not int or not 1 <= limit <= 1000:
            raise ValueError('invalid_outbox_limit')
        if event_id is not None:
            _identifier(event_id, empty=False)
        delivered = 0
        path = Path(source_path)
        if not path.is_file():
            return {'delivered': 0, 'pending': 0}
        with closing(sqlite3.connect(path.resolve().as_uri() + '?mode=rw', uri=True, timeout=0.25)) as source:
            if not source.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='security_audit_outbox'").fetchone():
                return {'delivered': 0, 'pending': 0}
            where = 'delivered_at IS NULL' + (' AND event_id=?' if event_id is not None else '')
            parameters = [event_id] if event_id is not None else []
            rows = source.execute('SELECT event_id,body FROM security_audit_outbox WHERE ' + where + ' ORDER BY rowid LIMIT ?',
                                  [*parameters, limit]).fetchall()
            for event_id, body in rows:
                with self._delivery_scope() if getattr(self,'_delivery_scope',None) else nullcontext():
                    saved = json.loads(body)
                    if type(saved) is not dict or not {'tenant_id','account_id'}.issubset(saved):
                        raise ValueError('invalid_audit_source_fact')
                    actor = {key: saved.pop(key) for key in ('tenant_id', 'account_id')}
                    target_tenant = actor['tenant_id']
                    actor['tenant_id'] = saved.pop('actor_tenant_id', actor['tenant_id'])
                    # Stored facts are revalidated; replay only inserts immutable audit.
                    kind = saved.pop('actor_kind', None)
                    if kind is not None:
                        if kind != 'platform_system' or actor['account_id'] or 'actor_tenant_id' in json.loads(body):
                            raise ValueError('invalid_system_audit')
                        self.record_system(saved, tenant_id=target_tenant)
                    elif not actor['tenant_id'] and not actor['account_id']:
                        self.record_anonymous(saved)
                    else:
                        self.record(saved, actor, scope_tenant_id=target_tenant)
                    source.execute('UPDATE security_audit_outbox SET delivered_at=? WHERE event_id=? AND delivered_at IS NULL',
                                   (_now(), event_id))
                    source.commit()
                    delivered += 1
            pending = source.execute('SELECT COUNT(*) FROM security_audit_outbox WHERE ' + where, parameters).fetchone()[0]
        return {'delivered': delivered, 'pending': pending}


from threading import RLock
import weakref

_source_lock = RLock()
_source_namespaces = {}
_source_owners = {}


def register_platform_source(identity_path, source_path):
    """Trusted composition only. No caller paths or directory-based discovery."""
    identity = Path(identity_path).resolve()
    source = Path(source_path).resolve()
    with _source_lock:
        if source in _source_owners and _source_owners[source] != identity:
            raise PermissionError('audit_source_identity_conflict')
        entry = _source_namespaces.get(identity)
        if entry is None:
            if len(_source_namespaces) >= 64:raise ValueError('audit_identity_source_limit')
            entry = {'sources':set(), 'provider':None, 'delivery_lock':RLock()}
        if source not in entry['sources'] and len(entry['sources']) >= 8:
            raise ValueError('audit_source_limit')
        entry['sources'].add(source)
        _source_namespaces[identity] = entry
        _source_owners[source] = identity
        provider = entry['provider']() if entry['provider'] is not None else None
    if provider is not None and provider._worker is None:provider._start_delivery()
    return source


def bind_platform_sources(identity_path, provider):
    import time
    import threading
    identity = register_platform_source(identity_path, identity_path)
    with _source_lock:entry=_source_namespaces[identity]
    deadline=time.monotonic()+4
    while True:
        with _source_lock:
            prior=entry['provider']() if entry['provider'] is not None else None
            if prior is not None and prior is not provider:
                prior._platform_cancel.set();prior._stop.set()
        if entry['delivery_lock'].acquire(timeout=.05):break
        if time.monotonic()>=deadline:raise RuntimeError('audit_source_handoff_pending')
    try:
        with _source_lock:
            prior=entry['provider']() if entry['provider'] is not None else None
            if prior is not None and prior is not provider:
                prior._platform_cancel.set();prior._stop.set()
        if prior is not None and prior is not provider and prior._worker is not None:
            if prior._worker is threading.current_thread():raise RuntimeError('audit_source_handoff_pending')
            prior._worker.join(max(0,deadline-time.monotonic()))
            if prior._worker.is_alive():raise RuntimeError('audit_source_handoff_pending')
        with _source_lock:entry['provider']=weakref.ref(provider)
    finally:entry['delivery_lock'].release()
    provider._start_delivery()


@contextmanager
def platform_source_delivery(identity_path, owner=None):
    """Pin one source fact through complete ACK and source-side commit at handoff."""
    from dsh_plugin_runtime.execution_scope import execution_scope,require_execution_active
    with _source_lock:entry=_source_namespaces.get(Path(identity_path).resolve())
    if entry is None:raise ValueError('audit_receiver_unavailable')
    while not entry['delivery_lock'].acquire(timeout=.05):require_execution_active()
    try:
        with _source_lock:
            provider=entry['provider']() if entry['provider'] is not None else None
            if (provider is None or provider._stop.is_set() or provider._platform_cancel.is_set()
                    or (owner is not None and provider is not owner)):
                raise ValueError('audit_receiver_unavailable')
        with execution_scope(cancel_event=provider._platform_cancel):yield
    finally:entry['delivery_lock'].release()


def unbind_platform_sources(identity_path, provider):
    if identity_path is None:return
    with _source_lock:
        entry = _source_namespaces.get(Path(identity_path).resolve())
        if entry and entry['provider'] is not None and entry['provider']() is provider:
            entry['provider'] = None


def platform_source_receiver(identity_path):
    with _source_lock:
        entry = _source_namespaces.get(Path(identity_path).resolve())
        provider = entry['provider']() if entry and entry['provider'] is not None else None
        if provider is None or provider._stop.is_set():raise ValueError('audit_receiver_unavailable')
    return provider._receiver()


def registered_platform_sources(identity_path, provider):
    if identity_path is None:return ()
    with _source_lock:
        entry = _source_namespaces.get(Path(identity_path).resolve())
        if not entry or entry['provider'] is None or entry['provider']() is not provider:return ()
        return tuple(sorted(entry['sources']))


def platform_audit_source_paths(identity_path):
    """Internal snapshot of trusted source stores, independent of legacy receiver state."""
    with _source_lock:
        entry = _source_namespaces.get(Path(identity_path).resolve())
        return tuple(sorted(entry['sources'])) if entry else ()


class AuditSource(_SourceOutbox):
    """Platform source facts and outboxes only; no plugin data or query store."""
    def __init__(self,source_path,*,receiver_factory,register_source=None,delivery_scope=None):
        if not callable(receiver_factory):raise ValueError('audit_receiver_not_configured')
        self._platform_source=Path(source_path)
        self.source_path=self._platform_source
        self._receiver_factory=receiver_factory
        self._register_source=register_source
        self._delivery_scope=delivery_scope

    def drain_outbox(self,source_path,*,limit=100,event_id=None):
        if self._register_source is not None:self._register_source(source_path)
        return super().drain_outbox(source_path,limit=limit,event_id=event_id)

    def recover_outbox_page(self,source_path,*,after=0,limit=20,deadline=None,cancel_event=None):
        """Bounded keyset recovery; poison rows stay pending without starving peers."""
        import time
        from dsh_plugin_runtime.execution_scope import execution_scope
        from dsh_plugin_runtime.host import HostError
        path=Path(source_path)
        if not path.is_file():return {'cursor':0,'recorded':0,'failed':0}
        with closing(sqlite3.connect(path.resolve().as_uri()+'?mode=rw',uri=True,timeout=.25)) as conn:
            if not conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='security_audit_outbox'").fetchone():
                return {'cursor':0,'recorded':0,'failed':0}
            rows=conn.execute('SELECT rowid,event_id FROM security_audit_outbox WHERE delivered_at IS NULL AND rowid>? ORDER BY rowid LIMIT ?', (after,limit)).fetchall()
        result={'cursor':after,'recorded':0,'failed':0}
        for rowid,event_id in rows:
            if (cancel_event is not None and cancel_event.is_set()) or (deadline is not None and time.monotonic()>=deadline):break
            result['cursor']=rowid
            try:
                with execution_scope(deadline=deadline,cancel_event=cancel_event):
                    result['recorded']+=self.drain_outbox(path,limit=1,event_id=event_id)['delivered']
            except (ValueError,PermissionError,OSError,sqlite3.Error,KeyError,TypeError,HostError):result['failed']+=1
        if not rows:result['cursor']=0
        return result

    def _receiver(self):
        from dsh_plugin_runtime.audit_receiver import AuditReceiverBinding
        receiver=self._receiver_factory()
        if type(receiver) is not AuditReceiverBinding:raise PermissionError('trusted_audit_receiver_binding_required')
        return receiver

    def ready(self):
        from dsh_plugin_runtime.host import HostError
        try:return self._receiver().probe()
        except HostError as exc:raise ValueError('audit_receiver_unavailable') from exc

    def _send(self,facts,source):
        from dsh_plugin_runtime.host import HostError
        try:return self._receiver().deliver(facts,source=source)
        except HostError as exc:raise ValueError('audit_receiver_unavailable') from exc

    def record(self,event,actor,*,scope_tenant_id=None):
        return self._send(_facts(event,actor,scope_tenant_id=scope_tenant_id),'authenticated')

    def record_anonymous(self,event):
        return self._send(_facts(event,None),'anonymous_login_failure')

    def record_system(self,event,*,tenant_id):
        return self._send(_system_facts(event,tenant_id),'platform_system')
