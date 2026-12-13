"""Plugin-owned audit data. Source outboxes and platform identity remain outside this store.

Only bounded identifiers and reason codes cross this boundary. No business bodies,
credentials, or caller supplied identities are accepted as event fields.
"""
import csv
import hashlib
import io
import json
import re
import secrets
import sqlite3
from contextlib import contextmanager, nullcontext
from datetime import datetime, timedelta, timezone
from pathlib import Path
_IDENTIFIER = re.compile('^[A-Za-z0-9][A-Za-z0-9_.:@/\\-]{0,159}$')
_FIELDS = frozenset(('event_id', 'category', 'action', 'object_id', 'operation_id', 'request_id', 'parent_id', 'client_id', 'tool', 'conversation', 'plugin', 'before_version', 'after_version', 'phase', 'outcome', 'reason_code', 'occurred_at', 'proof_source', 'subject_account_id'))
from dsh_plugin_runtime.audit_outbox import AUDIT_REASON_CODES as _REASONS
_FILTERS = frozenset(('tenant_id', 'account_id', 'plugin', 'category', 'action', 'outcome', 'operation_id', 'from', 'to', 'q', 'tool', 'conversation'))

def _now():
    return datetime.now(timezone.utc).isoformat()

def _json(value):
    return json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(',', ':'))

def _identifier(value, *, empty=True):
    if type(value) is not str or not (empty and value == '' or _IDENTIFIER.fullmatch(value)):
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
    row = {key: _identifier(value) for key, value in event.items() if key != 'occurred_at'}
    for key in ('category', 'action', 'phase', 'outcome'):
        if not row.get(key):
            raise ValueError('missing_audit_field')
    if row['phase'] not in ('started', 'finished') or row['outcome'] not in ('unknown', 'success', 'failed', 'denied', 'cancelled'):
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
    if anonymous and (row['category'], row['action'], row['phase'], row['outcome']) != ('auth', 'auth.login_failed', 'finished', 'denied'):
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
_SYSTEM_ACTIONS = frozenset(('client.request_received', 'client.pending_expired', 'client.idle_expired', 'client.invitation_expired'))

def _system_facts(event, tenant_id):
    """Internal platform producer only; unavailable to normal events or SDK RPC."""
    row = _event_fields(event)
    if row['category'] != 'client' or row['action'] not in _SYSTEM_ACTIONS or row['phase'] != 'finished' or (row['outcome'] != 'success') or ('proof_source' in row) or ('subject_account_id' in row):
        raise ValueError('invalid_system_audit')
    return {**row, 'tenant_id': _identifier(tenant_id), 'account_id': '', 'actor_kind': 'platform_system'}
_CROSS_SCOPE_HIDDEN = ('actor_tenant_id', 'client_id', 'conversation', 'request_id', 'parent_id')

def _projection(row, scope):
    if scope != '*' and row.get('actor_tenant_id'):
        row = dict(row)
        row['account_id'] = 'platform-operator'
        for field in _CROSS_SCOPE_HIDDEN:
            row.pop(field, None)
        if 'tool' in row:
            row['tool'] = 'platform'
    return row

def _visible_expression(field, scope):
    raw = "COALESCE(json_extract(body,'$." + field + "'),'')"
    if scope == '*' or field not in ('account_id', 'tool', *_CROSS_SCOPE_HIDDEN):
        return raw
    replacement = 'platform-operator' if field == 'account_id' else 'platform' if field == 'tool' else ''
    return "CASE WHEN json_extract(body,'$.actor_tenant_id') IS NOT NULL THEN '" + replacement + "' ELSE " + raw + ' END'

_EXPORT_MAX_RECORDS=10000
_EXPORT_MAX_BYTES=8*1024*1024


class _ExportBuffer(io.StringIO):
    def __init__(self):
        super().__init__(newline='');self.bytes=0
    def write(self,text):
        self.bytes+=len(text.encode('utf-8'))
        if self.bytes>_EXPORT_MAX_BYTES:raise ValueError('audit_export_too_large_narrow_filters')
        return super().write(text)


class AuditStore:

    def __init__(self, path, *, identity, initialize=True):
        if not callable(getattr(identity, 'current', None)):
            raise ValueError('current_identity_supply_required')
        self.path = Path(path)
        self.identity = identity
        self._initialized = False
        if initialize:
            self._initialize()

    def _initialize(self):
        if self._initialized:
            return
        with self._connect() as conn:
            conn.executescript('\n                CREATE TABLE IF NOT EXISTS security_audit_events (\n                    seq INTEGER PRIMARY KEY AUTOINCREMENT,\n                    event_id TEXT NOT NULL UNIQUE, tenant_id TEXT NOT NULL,\n                    account_id TEXT NOT NULL, category TEXT NOT NULL,\n                    action TEXT NOT NULL, outcome TEXT NOT NULL,\n                    plugin TEXT NOT NULL, operation_id TEXT NOT NULL,\n                    occurred_at TEXT NOT NULL, received_at TEXT NOT NULL,\n                    body TEXT NOT NULL, fingerprint TEXT NOT NULL);\n                CREATE INDEX IF NOT EXISTS security_audit_scope\n                    ON security_audit_events(tenant_id,seq);\n                CREATE TABLE IF NOT EXISTS security_audit_deliveries (event_id TEXT PRIMARY KEY, fingerprint TEXT NOT NULL);\n                CREATE TABLE IF NOT EXISTS security_audit_snapshots (\n                    reference TEXT PRIMARY KEY, viewer TEXT NOT NULL,\n                    scope TEXT NOT NULL, filters TEXT NOT NULL,\n                    upper_seq INTEGER NOT NULL, expires_at TEXT NOT NULL);\n            ')
        self._initialized = True

    @contextmanager
    def _connect(self):
        conn = sqlite3.connect(self.path, timeout=0.25)
        conn.row_factory = sqlite3.Row
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    def probe(self):
        """Commit a bounded health row, without inventing an audit event."""
        with self._connect() as conn:
            conn.execute('BEGIN IMMEDIATE')
            conn.execute('CREATE TABLE IF NOT EXISTS security_audit_health '
                         '(slot INTEGER PRIMARY KEY CHECK(slot=1), token TEXT NOT NULL)')
            conn.execute('INSERT OR REPLACE INTO security_audit_health VALUES(1,?)',
                         (secrets.token_hex(16),))
            conn.commit()

    def _actor(self, actor, *, export=False):
        from dsh_plugin_runtime.host import require_principal
        principal = require_principal(actor)
        current = self.identity.current(principal)
        if (not isinstance(current, dict) or current.get('disabled') or
                (current.get('tenant_id'), current.get('account_id')) !=
                (principal.tenant_id, principal.account_id)):
            raise PermissionError('audit_access_denied')
        permissions = set(current.get('permissions', [])) & set(principal.permissions)
        if 'platform:admin' not in permissions:
            raise PermissionError('audit_access_denied')
        if export and 'audit:export' not in permissions:
            raise PermissionError('audit_export_denied')
        current = {**current, 'permissions': sorted(permissions)}
        return current, current['tenant_id']

    def record(self, event, actor, *, scope_tenant_id=None):
        """Internal storage entry; only the fixed receiver or plugin self-audit supplies facts. Never dispatched by ordinary query/invoke."""
        return self._insert(_facts(event, actor, scope_tenant_id=scope_tenant_id))

    def record_system(self, event, *, tenant_id):
        return self._insert(_system_facts(event, tenant_id))

    def record_anonymous(self, event):
        return self._insert(_facts(event, None))

    def ingest(self,packet,*,fingerprint):
        """Fixed receiver only: original envelope receipt and event commit together."""
        if type(fingerprint) is not str or not re.fullmatch('[0-9a-f]{64}',fingerprint):
            raise ValueError('invalid_audit_delivery_fingerprint')
        event=dict(packet['facts']);tenant=event.pop('tenant_id','');account=event.pop('account_id','')
        actor_tenant=event.pop('actor_tenant_id',None)
        if packet['source']=='authenticated':
            if not tenant or not account:raise ValueError('invalid_audit_source')
            facts=_facts(event,{'tenant_id':actor_tenant or tenant,'account_id':account},
                         scope_tenant_id=tenant if actor_tenant is not None else None)
        elif packet['source']=='anonymous_login_failure':
            if tenant or account or actor_tenant is not None:raise ValueError('invalid_anonymous_audit_source')
            facts=_facts(event,None)
        elif packet['source']=='platform_system':
            if account or actor_tenant is not None or event.pop('actor_kind','platform_system')!='platform_system':
                raise ValueError('invalid_system_audit_source')
            facts=_system_facts(event,tenant)
        else:raise ValueError('invalid_audit_source')
        return self._insert(facts,delivery_fingerprint=fingerprint)

    def _insert(self, facts, *, delivery_fingerprint=None, _connection=None):
        self._initialize()
        supplied_time = 'occurred_at' in facts
        comparison = dict(facts)
        comparison.pop('occurred_at', None)
        fingerprint = hashlib.sha256(_json(comparison).encode()).hexdigest()
        with self._connect() if _connection is None else nullcontext(_connection) as conn:
            if _connection is None:conn.execute('BEGIN IMMEDIATE')
            existing = conn.execute('SELECT body,fingerprint FROM security_audit_events WHERE event_id=?', (facts['event_id'],)).fetchone()
            if delivery_fingerprint is not None:
                receipt=conn.execute('SELECT fingerprint FROM security_audit_deliveries WHERE event_id=?',(facts['event_id'],)).fetchone()
                if ((receipt is not None and receipt['fingerprint']!=delivery_fingerprint)
                        or (existing is not None and receipt is None)):
                    raise ValueError('audit_delivery_content_conflict')
            if existing:
                previous = json.loads(existing['body'])
                if fingerprint != existing['fingerprint'] or (supplied_time and facts['occurred_at'] != previous['occurred_at']):
                    raise ValueError('audit_idempotency_conflict')
                return previous
            row = {**facts, 'occurred_at': facts.get('occurred_at', _now()), 'received_at': _now()}
            if facts.get('proof_source') == 'provider_transaction_recovered':
                row['verified_at'] = row['received_at']
            cursor = conn.execute('INSERT INTO security_audit_events\n                (event_id,tenant_id,account_id,category,action,outcome,plugin,operation_id,\n                 occurred_at,received_at,body,fingerprint) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)', tuple((row.get(key, '') for key in ('event_id', 'tenant_id', 'account_id', 'category', 'action', 'outcome', 'plugin', 'operation_id', 'occurred_at', 'received_at'))) + (_json(row), fingerprint))
            if delivery_fingerprint is not None:
                conn.execute('INSERT INTO security_audit_deliveries VALUES (?,?)',(facts['event_id'],delivery_fingerprint))
            row['seq'] = cursor.lastrowid
            conn.execute('UPDATE security_audit_events SET body=? WHERE event_id=?', (_json(row), row['event_id']))
            return row

    def mutation(self, actor, permission, action, object_id, perform):
        """Own business change and audit evidence commit in the same transaction."""
        current,_=self._actor(actor)
        if permission not in current['permissions']:raise PermissionError('audit_write_denied')
        with self._connect() as conn:
            conn.execute('BEGIN IMMEDIATE')
            result=perform(conn,current)
            self._insert(_facts({'category':'audit','action':action,'object_id':object_id,
                                 'phase':'finished','outcome':'success'},current),_connection=conn)
            latest,_=self._actor(actor)
            if permission not in latest['permissions']:raise PermissionError('audit_write_denied')
            return result

    def _query(self, actor, filters, snapshot, *, export=False):
        current, scope = self._actor(actor, export=export)
        self._initialize()
        if type(filters) is not dict or set(filters) - _FILTERS:
            raise ValueError('invalid_audit_filter')
        normalized = {key: _timestamp(value) if key in ('from', 'to') else _identifier(value) for key, value in filters.items() if value != ''}
        if normalized.get('from') and normalized.get('to') and (normalized['from'] > normalized['to']):
            raise ValueError('invalid_audit_time_range')
        if scope != '*' and normalized.get('tenant_id', scope) != scope:
            raise PermissionError('audit_tenant_denied')
        serialized = _json(normalized)
        with self._connect() as conn:
            if snapshot:
                saved = conn.execute('SELECT * FROM security_audit_snapshots WHERE reference=?', (snapshot,)).fetchone()
                if not saved or saved['expires_at'] <= _now():
                    raise ValueError('audit_snapshot_expired')
                if saved['viewer'] != current['account_id'] or saved['scope'] != scope:
                    raise PermissionError('audit_snapshot_denied')
                if saved['filters'] != serialized:
                    raise ValueError('audit_snapshot_filter_changed')
                upper = saved['upper_seq']
            else:
                upper = conn.execute('SELECT COALESCE(MAX(seq),0) FROM security_audit_events').fetchone()[0]
                snapshot = secrets.token_hex(24)
                expiry = (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()
                conn.execute('INSERT INTO security_audit_snapshots VALUES (?,?,?,?,?,?)', (snapshot, current['account_id'], scope, serialized, upper, expiry))
        clauses, parameters = (['seq<=?'], [upper])
        if scope != '*':
            clauses.append('tenant_id=?')
            parameters.append(scope)
        for key, value in normalized.items():
            if key == 'q':
                fields = ('event_id', 'account_id', 'action', 'object_id', 'tool', 'client_id', 'conversation', 'plugin', 'operation_id')
                clauses.append('(' + ' OR '.join(('instr(' + _visible_expression(field, scope) + ',?)>0' for field in fields)) + ')')
                parameters.extend([value] * len(fields))
                continue
            if key in ('tool', 'conversation'):
                clauses.append(_visible_expression(key, scope) + '=?')
                parameters.append(value)
                continue
            column, operator = ('occurred_at', '>=') if key == 'from' else ('occurred_at', '<=') if key == 'to' else (key, '=')
            column = _visible_expression('account_id', scope) if column == 'account_id' else column
            clauses.append(column + operator + '?')
            parameters.append(value)
        return (current, snapshot, ' AND '.join(clauses), parameters, scope)

    def _access(self, actor, action, *, object_id=''):
        self.record({'category': 'audit', 'action': action, 'object_id': object_id, 'phase': 'finished', 'outcome': 'success'}, actor)

    def page(self, actor, *, filters=None, page=1, page_size=20, snapshot=None):
        if type(page) is not int or page < 1 or type(page_size) is not int or (not 1 <= page_size <= 100):
            raise ValueError('invalid_audit_page')
        current, reference, where, parameters, _scope = self._query(actor, filters or {}, snapshot)
        with self._connect() as conn:
            total = conn.execute('SELECT COUNT(*) FROM security_audit_events WHERE ' + where, parameters).fetchone()[0]
            rows = conn.execute('SELECT body FROM security_audit_events WHERE ' + where + ' ORDER BY seq DESC LIMIT ? OFFSET ?', parameters + [page_size, (page - 1) * page_size]).fetchall()
        self._access(current, 'audit.read')
        if self._actor(actor)[1] != _scope:
            raise PermissionError('audit_scope_changed')
        return {'items': [_projection(json.loads(row['body']), _scope) for row in rows], 'total': total, 'page': page, 'page_size': page_size, 'snapshot': reference}

    def detail(self, actor, event_id):
        current, scope = self._actor(actor)
        self._initialize()
        _identifier(event_id, empty=False)
        with self._connect() as conn:
            row = conn.execute('SELECT body,tenant_id FROM security_audit_events WHERE event_id=?', (event_id,)).fetchone()
        if not row or (scope != '*' and row['tenant_id'] != scope):
            raise LookupError('audit_event_not_found')
        self._access(current, 'audit.detail', object_id=event_id)
        if self._actor(actor)[1] != scope:
            raise PermissionError('audit_scope_changed')
        return _projection(json.loads(row['body']), scope)

    def export(self, actor, *, filters=None, snapshot=None):
        current, reference, where, parameters, export_scope = self._query(actor, filters or {}, snapshot, export=True)
        output = _ExportBuffer()
        columns = ['event_id', 'tenant_id', 'account_id', 'category', 'action', 'object_id', 'phase', 'outcome', 'reason_code', 'operation_id', 'occurred_at', 'received_at', 'proof_source', 'verified_at', 'subject_account_id', 'actor_kind']
        writer = csv.DictWriter(output, fieldnames=columns, extrasaction='ignore')
        writer.writeheader()
        count = 0
        with self._connect() as conn:
            total=conn.execute('SELECT COUNT(*) FROM security_audit_events WHERE '+where,parameters).fetchone()[0]
            if total>_EXPORT_MAX_RECORDS:raise ValueError('audit_export_too_large_narrow_filters')
            cursor = conn.execute('SELECT body FROM security_audit_events WHERE ' + where + ' ORDER BY seq DESC', parameters)
            while (rows := cursor.fetchmany(100)):
                if self._actor(actor, export=True)[1] != export_scope:
                    raise PermissionError('audit_export_scope_changed')
                for row in rows:
                    writer.writerow(_projection(json.loads(row['body']), export_scope))
                    count += 1
        if self._actor(actor, export=True)[1] != export_scope:
            raise PermissionError('audit_export_scope_changed')
        self._access(current, 'audit.export_prepared')
        if self._actor(actor, export=True)[1] != export_scope:
            raise PermissionError('audit_export_scope_changed')
        return {'content': output.getvalue(), 'count': count, 'snapshot': reference}
