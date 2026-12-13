"""Versioned, metadata-only receipts. Providers own business transactions/databases.

An authenticated preparation seals identity/candidate, not business success.
Only trusted host recovery may supply committed rows from an installed provider.
This module never imports app code, opens provider databases, or executes business.
"""
from contextlib import closing, contextmanager
from contextvars import ContextVar
import threading
from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import secrets
import sqlite3
import stat
import time

from .host import require_principal

AUDIT_REASON_CODES = frozenset(('', 'permission_denied', 'invalid_credentials', 'disabled',
    'expired', 'cancelled', 'unavailable', 'invalid_request', 'not_found', 'conflict', 'audit_pending'))

_FIELDS = frozenset(('category', 'action', 'operation_id', 'object_id', 'before_version',
                     'after_version', 'phase', 'outcome', 'reason_code', 'scope_tenant_id'))
_REQUIRED = frozenset(('category', 'action', 'operation_id', 'object_id', 'phase', 'outcome'))
_ENVELOPE = frozenset(('version', 'installation_id', 'facts', 'fingerprint', 'seal'))
_IDENTITY_FIELDS = frozenset(('event_id', 'tenant_id', 'account_id', 'plugin', 'occurred_at'))
_RECEIPT = frozenset(('event_id', 'installation_id', 'fingerprint', 'recorded'))
_ID = re.compile(r'[A-Za-z0-9][A-Za-z0-9_.:@/\-]{0,159}\Z')
_HEX = re.compile(r'[a-f0-9]{64}\Z')
_ENTRY = re.compile(r'[a-zA-Z_][\w]*(?:\.[a-zA-Z_][\w]*)*:[a-zA-Z_][\w]*\Z', re.ASCII)
_LOCAL_ENVELOPE = (_ENVELOPE - {'seal'}) | {'proof_source', 'code_digest', 'sdk_digest'}
_FIXED_RECOVERY = ContextVar('audit_fixed_recovery', default=None)
_MAX_EVENT_BYTES = 8192
_MAX_BATCH_BYTES = 262144
AUDIT_REPLAY_BOOTSTRAP = "import sys,runpy;sys.path.insert(0,sys.argv[1]);runpy.run_module('dsh_plugin_runtime.audit_outbox',run_name='__main__')"
_REPLAY_IDENTITY_EXECUTION_FIELDS = ('code_root', 'environment', 'interpreter',
                                     'interpreter_sha256', 'venv_sha256')


def canonical(value):
    raw = json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(',', ':'),
                     allow_nan=False).encode()
    if len(raw) > _MAX_BATCH_BYTES:
        raise ValueError('audit_receipt_too_large')
    return raw


def _identifier(value, *, empty=False):
    if type(value) is not str or not ((empty and value == '') or _ID.fullmatch(value)):
        raise ValueError('invalid_audit_receipt_identifier')
    return value


def _limit(value):
    if type(value) is not int or not 1 <= value <= 100:
        raise ValueError('invalid_audit_receipt_limit')
    return value


def _envelope(value):
    if (type(value) is not dict or set(value) != _ENVELOPE or
            type(value['version']) is not int or value['version'] != 2 or
            type(value['facts']) is not dict or type(value['fingerprint']) is not str or
            not _HEX.fullmatch(value['fingerprint']) or type(value['seal']) is not str or
            not _HEX.fullmatch(value['seal'])):
        raise ValueError('invalid_audit_receipt')
    facts = value['facts']
    if (set(facts) - (_FIELDS | _IDENTITY_FIELDS) or
            not (_REQUIRED | _IDENTITY_FIELDS).issubset(facts) or
            any(type(v) is not str for v in facts.values())):
        raise ValueError('invalid_audit_receipt_fields')
    try:
        _identifier(value['installation_id'])
        for key, item in facts.items():
            if key != 'occurred_at': _identifier(item, empty=key in _FIELDS - _REQUIRED - {'scope_tenant_id'})
        occurred = datetime.fromisoformat(facts['occurred_at'])
        if occurred.tzinfo is None: raise ValueError('missing_timezone')
    except (ValueError, TypeError):
        raise ValueError('invalid_audit_receipt_fields') from None
    if (facts['phase'] not in ('started', 'finished') or
            facts['outcome'] not in ('unknown', 'success', 'denied', 'failed', 'cancelled') or
            facts['phase'] == 'started' and facts['outcome'] != 'unknown'):
        raise ValueError('invalid_audit_receipt_fields')
    if facts.get('reason_code', '') not in AUDIT_REASON_CODES:
        raise ValueError('invalid_audit_receipt_reason')
    if len(canonical(value)) > _MAX_EVENT_BYTES:
        raise ValueError('audit_receipt_too_large')
    if hashlib.sha256(canonical(facts)).hexdigest() != value['fingerprint']:
        raise ValueError('audit_receipt_content_conflict')
    return value



def _candidate(candidate):
    if type(candidate) is not dict or set(candidate) - _FIELDS or not _REQUIRED.issubset(candidate):
        raise ValueError('invalid_audit_receipt_fields')
    facts = {key: _identifier(value, empty=key not in _REQUIRED and key != 'scope_tenant_id') for key, value in candidate.items()}
    if (facts['phase'] not in ('started', 'finished') or
            facts['outcome'] not in ('unknown', 'success', 'denied', 'failed', 'cancelled') or
            facts['phase'] == 'started' and facts['outcome'] != 'unknown'):
        raise ValueError('invalid_audit_receipt_outcome')
    if facts.get('reason_code', '') not in AUDIT_REASON_CODES:
        raise ValueError('invalid_audit_receipt_reason')
    return facts



def _authorize_scope(facts, principal):
    target = facts.get('scope_tenant_id', principal.tenant_id)
    if target != principal.tenant_id and 'platform:admin' not in principal.permissions:
        raise PermissionError('audit_receipt_scope_forbidden')


def _withdrawals(value):
    if (type(value) is not list or len(value) > 32 or
            any(type(item) is not str or not _ID.fullmatch(item) or
                item.rsplit('.', 1)[-1] not in ('revoke', 'disable', 'unpublish', 'unshare') for item in value) or
            len(set(value)) != len(value)):
        raise ValueError('invalid_audit_withdrawal_declaration')
    return sorted(value)


def _queued_envelope(value):
    if type(value) is not dict or 'proof_source' not in value:
        return _envelope(value)
    if (set(value) != _LOCAL_ENVELOPE or value['proof_source'] != 'provider_transaction' or
            any(type(value[key]) is not str or not _HEX.fullmatch(value[key])
                for key in ('code_digest', 'sdk_digest', 'fingerprint'))):
        raise ValueError('invalid_audit_receipt')
    # Reuse closed identity/time/candidate validation without treating this as sealed.
    shaped = {key: value[key] for key in _ENVELOPE - {'seal', 'fingerprint'}}
    shaped.update(seal='0'*64, fingerprint=hashlib.sha256(canonical(value['facts'])).hexdigest())
    _envelope(shaped)
    unsigned = {key: item for key, item in value.items() if key != 'fingerprint'}
    if hashlib.sha256(canonical(unsigned)).hexdigest() != value['fingerprint']:
        raise ValueError('audit_receipt_content_conflict')
    if len(canonical(value)) > _MAX_EVENT_BYTES: raise ValueError('audit_receipt_too_large')
    return value


def enqueue_withdrawal(connection, candidate, principal, binding):
    """Fixed provider calls only for a pure reduction in the same business transaction.

    The binding comes from its authenticated parent, never the ordinary request body.
    This is a provider transaction fact, not a signature from the original time.
    """
    p = require_principal(principal)
    fields = {'installation_id', 'provider', 'code_digest', 'sdk_digest', 'withdrawals'}
    if type(binding) is not dict or set(binding) != fields:
        raise ValueError('audit_fixed_binding_required')
    for key in ('installation_id', 'provider'): _identifier(binding[key])
    if any(type(binding[key]) is not str or not _HEX.fullmatch(binding[key]) for key in ('code_digest','sdk_digest')):
        raise ValueError('audit_fixed_binding_required')
    actions = _withdrawals(binding['withdrawals'])
    facts = _candidate(candidate)
    _authorize_scope(facts, p)
    if (facts['action'] not in actions or facts['phase'] != 'finished' or facts['outcome'] != 'success' or
            not facts.get('before_version') or not facts.get('after_version') or
            facts['before_version'] == facts['after_version']):
        raise ValueError('invalid_audit_withdrawal')
    facts.update(event_id=secrets.token_hex(16), tenant_id=_identifier(p.tenant_id),
                 account_id=_identifier(p.account_id), plugin=binding['provider'],
                 occurred_at=datetime.now(timezone.utc).isoformat())
    envelope = {'version':2, 'installation_id':binding['installation_id'], 'facts':facts,
                'proof_source':'provider_transaction', 'code_digest':binding['code_digest'],
                'sdk_digest':binding['sdk_digest']}
    envelope['fingerprint'] = hashlib.sha256(canonical(envelope)).hexdigest()
    return _enqueue(connection, _queued_envelope(envelope))

def init_outbox(connection):
    """Schema preparation only; never called to commit business."""
    if connection.in_transaction:
        raise ValueError('audit_outbox_schema_requires_idle_connection')
    connection.execute('''CREATE TABLE IF NOT EXISTS audit_receipt_outbox_v2(
        event_id TEXT PRIMARY KEY, installation_id TEXT NOT NULL,
        fingerprint TEXT NOT NULL, envelope TEXT NOT NULL, receipt TEXT)''')
    connection.execute('CREATE INDEX IF NOT EXISTS audit_receipt_outbox_installation ON audit_receipt_outbox_v2(installation_id,receipt)')


def enqueue(connection, prepared):
    """Trusted provider passes its host preparation in the same business transaction."""
    return _enqueue(connection, _envelope(prepared))


def _enqueue(connection, prepared):
    if not connection.in_transaction:
        raise ValueError('audit_outbox_requires_business_transaction')
    body = canonical(prepared).decode()
    event_id = prepared['facts']['event_id']
    previous = connection.execute('SELECT envelope FROM audit_receipt_outbox_v2 WHERE event_id=?',
                                  (event_id,)).fetchone()
    if previous and previous[0] != body:
        raise ValueError('audit_receipt_content_conflict')
    if not previous:
        connection.execute('INSERT INTO audit_receipt_outbox_v2 VALUES (?,?,?,?,NULL)',
                           (event_id, prepared['installation_id'], prepared['fingerprint'], body))
    return event_id


def pending(connection, *, limit=20, installation_id=None):
    """A provider supplies an independent committed read, never a transaction preview."""
    _limit(limit)
    if connection.in_transaction:
        raise ValueError('audit_outbox_uncommitted_read')
    if installation_id is not None: _identifier(installation_id)
    predicate = '' if installation_id is None else ' AND installation_id=?'
    parameters = (limit,) if installation_id is None else (installation_id, limit)
    rows = connection.execute('SELECT envelope FROM audit_receipt_outbox_v2 WHERE receipt IS NULL'+
                              predicate+' ORDER BY rowid LIMIT ?', parameters).fetchall()
    values = [_queued_envelope(json.loads(row[0])) for row in rows]
    canonical(values)
    return values


def acknowledge(connection, receipts, *, installation_id=None):
    """Only exact durable confirmations may mark provider facts delivered; no commit."""
    if type(receipts) is not list or len(receipts) > 100:
        raise ValueError('invalid_audit_acknowledgement')
    if installation_id is not None: _identifier(installation_id)
    # Validate the entire batch before any update, including duplicate/conflicting IDs.
    verified = []
    seen = set()
    for receipt in receipts:
        if (type(receipt) is not dict or set(receipt) != _RECEIPT or
                receipt.get('recorded') is not True or
                type(receipt['event_id']) is not str or not _ID.fullmatch(receipt['event_id']) or
                type(receipt['installation_id']) is not str or not _ID.fullmatch(receipt['installation_id']) or
                type(receipt['fingerprint']) is not str or not _HEX.fullmatch(receipt['fingerprint']) or
                receipt['event_id'] in seen):
            raise ValueError('invalid_audit_acknowledgement')
        if installation_id is not None and receipt['installation_id'] != installation_id:
            raise ValueError('audit_acknowledgement_conflict')
        seen.add(receipt['event_id'])
        row = connection.execute('SELECT installation_id,fingerprint FROM audit_receipt_outbox_v2 WHERE event_id=?',
                                 (receipt['event_id'],)).fetchone()
        if not row or tuple(row) != (receipt['installation_id'], receipt['fingerprint']):
            raise ValueError('audit_acknowledgement_conflict')
        verified.append((canonical(receipt).decode(), receipt['event_id']))
    for body, event_id in verified:
        connection.execute('UPDATE audit_receipt_outbox_v2 SET receipt=? WHERE event_id=?', (body, event_id))


@dataclass(frozen=True)
class _Installation:
    owner: object
    identifier: str
    descriptor: str


class ReceiptAuthority:
    """Trusted host capability. Neither install nor recover is an ordinary RPC action."""
    def __init__(self, root, *, sink, authorize):
        if not callable(sink) or not callable(authorize):
            raise ValueError('audit_receipt_host_supply_required')
        raw = Path(root).absolute()
        if any(part.is_symlink() for part in (raw, *raw.parents)):
            raise ValueError('audit_receipt_unsafe_root')
        raw.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.root = raw.resolve()
        if not stat.S_ISDIR(self.root.stat().st_mode) or stat.S_IMODE(self.root.stat().st_mode) & 0o077:
            raise ValueError('audit_receipt_private_root_required')
        self.path = self.root / 'receipts.sqlite3'
        key_path = self.root / 'seal.key'
        if not key_path.exists() and self.path.exists():
            raise ValueError('audit_receipt_key_missing')
        if not key_path.exists():
            self._create_private(key_path, secrets.token_bytes(32))
        self._private_file(key_path)
        self._key = key_path.read_bytes()
        if len(self._key) != 32:
            raise ValueError('audit_receipt_key_corrupt')
        if not self.path.exists():
            self._create_private(self.path, b'')
        self._private_file(self.path)
        self.sink, self.authorize = sink, authorize
        self._retired = set()
        self._binding_lock = threading.RLock()
        with self._db() as connection:
            connection.executescript('''CREATE TABLE IF NOT EXISTS installations(
                id TEXT PRIMARY KEY, descriptor TEXT NOT NULL, state TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS receipts(event_id TEXT PRIMARY KEY,
                installation_id TEXT NOT NULL, fingerprint TEXT NOT NULL);''')

    @staticmethod
    def _private_file(path):
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or stat.S_IMODE(info.st_mode) & 0o077:
            raise ValueError('audit_receipt_private_file_required')

    @staticmethod
    def _create_private(path, content):
        try:
            descriptor = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, 'O_NOFOLLOW', 0), 0o600)
        except FileExistsError:
            return
        try:
            with os.fdopen(descriptor, 'wb') as output:
                output.write(content)
                output.flush()
                os.fsync(output.fileno())
            directory = os.open(path.parent, os.O_RDONLY)
            try: os.fsync(directory)
            finally: os.close(directory)
        except BaseException:
            # Keep a partial original visible for recovery; never silently rekey.
            raise

    @contextmanager
    def _db(self):
        self._private_file(self.path)
        with closing(sqlite3.connect(self.path, timeout=0.25)) as connection:
            with connection:
                yield connection

    def install(self, provider, *, code_digest, sdk_digest, data_root, replay_entry, execution=None, withdrawals=None):
        """Called only by the verified host loader, with its actual fixed inputs."""
        _identifier(provider)
        if not re.fullmatch(r'[a-z0-9][a-z0-9_-]{0,79}', provider):
            raise ValueError('invalid_audit_provider')
        if (type(code_digest) is not str or not _HEX.fullmatch(code_digest) or
                type(sdk_digest) is not str or not _HEX.fullmatch(sdk_digest) or
                type(replay_entry) is not str or not _ENTRY.fullmatch(replay_entry)):
            raise ValueError('invalid_audit_installation')
        data_root = Path(data_root).absolute()
        if any(part.is_symlink() for part in (data_root, *data_root.parents)):
            raise ValueError('audit_receipt_unsafe_root')
        binding = {'provider': provider, 'code_digest': code_digest, 'sdk_digest': sdk_digest,
                   'data_root': str(data_root.resolve()), 'replay_entry': replay_entry}
        if withdrawals is not None:
            actions = _withdrawals(withdrawals)
            if actions: binding['withdrawals'] = actions
        if execution is not None:
            binding['execution'] = _execution_inputs(execution)
            _verify_execution(binding)
        descriptor = canonical(binding).decode()
        with self._db() as connection:
            connection.execute('BEGIN IMMEDIATE')
            row = connection.execute("SELECT id FROM installations WHERE descriptor=? AND state='active'", (descriptor,)).fetchone()
            identifier = row[0] if row else secrets.token_hex(16)
            if not row:
                connection.execute("INSERT INTO installations VALUES (?,?,'active')", (identifier, descriptor))
        return _Installation(self, identifier, descriptor)

    def _cached_binding(self, installation):
        if not isinstance(installation, _Installation) or installation.owner is not self:
            raise ValueError('untrusted_audit_installation')
        with self._binding_lock:
            if installation.identifier in self._retired: raise ValueError('audit_installation_retired')
        return json.loads(installation.descriptor)

    def _installation(self, installation):
        self._cached_binding(installation)
        try:
            with self._db() as connection:
                row = connection.execute("SELECT descriptor FROM installations WHERE id=? AND state='active'",
                                         (installation.identifier,)).fetchone()
        except (OSError, sqlite3.Error):
            # Only registry I/O gets the narrowly allowed fallback code.
            raise ValueError('audit_receipt_storage_unavailable') from None
        if not row or row[0] != installation.descriptor:
            with self._binding_lock: self._retired.add(installation.identifier)
            raise ValueError('audit_installation_retired')
        return json.loads(row[0])

    def retire(self, installation):
        self._installation(installation)
        with self._db() as connection:
            connection.execute("UPDATE installations SET state='retired' WHERE id=?", (installation.identifier,))
        with self._binding_lock: self._retired.add(installation.identifier)

    def _authorize(self, binding, principal):
        principal = require_principal(principal)
        current = self.authorize(binding['provider'], principal)
        if (not isinstance(current, dict) or current.get('disabled') or
                current.get('account_id') != principal.account_id or current.get('tenant_id') != principal.tenant_id or
                not principal.permissions.issubset(set(current.get('permissions') or ()))):
            raise PermissionError('audit_receipt_identity_revoked')
        return principal

    def withdrawal_binding(self, installation, principal):
        """Last verified hot binding only, with fresh identity; no key or paths."""
        binding = self._cached_binding(installation)
        self._authorize(binding, principal)
        self._cached_binding(installation)
        return {key: binding[key] for key in ('provider', 'code_digest', 'sdk_digest')} | {
            'installation_id':installation.identifier, 'withdrawals':list(binding.get('withdrawals', []))}

    def prepare(self, installation, candidate, principal):
        binding = self._cached_binding(installation)
        principal = self._authorize(binding, principal)
        facts = _candidate(candidate)
        _authorize_scope(facts, principal)
        self._installation(installation)
        facts.update(event_id=secrets.token_hex(16), tenant_id=_identifier(principal.tenant_id),
                     account_id=_identifier(principal.account_id), plugin=binding['provider'],
                     occurred_at=datetime.now(timezone.utc).isoformat())
        result = {'version': 2, 'installation_id': installation.identifier, 'facts': facts,
                  'fingerprint': hashlib.sha256(canonical(facts)).hexdigest()}
        result['seal'] = hmac.new(self._key, canonical(result), hashlib.sha256).hexdigest()
        return _envelope(result)

    def _record(self, installation, envelope):
        envelope = _queued_envelope(envelope)
        if envelope['installation_id'] != installation.identifier:
            raise ValueError('audit_receipt_seal_invalid')
        local = envelope.get('proof_source') == 'provider_transaction'
        if local:
            if _FIXED_RECOVERY.get() != (self, installation.identifier):
                raise ValueError('audit_fixed_recovery_required')
            binding = self._installation(installation)
            facts = envelope['facts']
            if (any(envelope[key] != binding[key] for key in ('code_digest','sdk_digest')) or
                    facts['plugin'] != binding['provider'] or facts['action'] not in binding.get('withdrawals', []) or
                    facts['phase'] != 'finished' or facts['outcome'] != 'success' or
                    not facts.get('before_version') or not facts.get('after_version') or
                    facts['before_version'] == facts['after_version']):
                raise ValueError('invalid_audit_withdrawal')
        else:
            signed = {key:value for key,value in envelope.items() if key != 'seal'}
            if not hmac.compare_digest(envelope['seal'], hmac.new(self._key, canonical(signed), hashlib.sha256).hexdigest()):
                raise ValueError('audit_receipt_seal_invalid')
        event_id, fingerprint = envelope['facts']['event_id'], envelope['fingerprint']
        with self._db() as connection:
            connection.execute('BEGIN IMMEDIATE')
            old = connection.execute('SELECT installation_id,fingerprint FROM receipts WHERE event_id=?', (event_id,)).fetchone()
            if old and tuple(old) != (installation.identifier, fingerprint):
                raise ValueError('audit_receipt_content_conflict')
            if not old:
                facts = dict(envelope['facts'])
                if local: facts['proof_source'] = 'provider_transaction_recovered'
                result = self.sink(facts)
                if not isinstance(result, dict) or result.get('recorded') is not True or result.get('event_id') != event_id:
                    raise ValueError('audit_receipt_sink_unconfirmed')
                connection.execute('INSERT INTO receipts VALUES (?,?,?)', (event_id, installation.identifier, fingerprint))
        return {'event_id': event_id, 'installation_id': installation.identifier,
                'fingerprint': fingerprint, 'recorded': True}

    def recover(self, installation, read_committed, confirm, *, limit=20, deadline=None):
        """Host-only bounded coordination over a verified provider recovery channel.

        The reader is a trusted provider export using a new committed connection;
        it is never supplied by a normal request. The transport owns child timeout.
        """
        self._installation(installation)
        _limit(limit)
        if not callable(read_committed) or not callable(confirm):
            raise ValueError('audit_recovery_channel_required')
        deadline = time.monotonic() + 5 if deadline is None else deadline
        if time.monotonic() >= deadline:
            raise TimeoutError('audit_recovery_timeout')
        rows = read_committed(limit)
        if type(rows) is not list or len(rows) > limit:
            raise ValueError('invalid_audit_recovery_batch')
        canonical(rows)
        receipts = []
        for envelope in rows:
            if time.monotonic() >= deadline:
                raise TimeoutError('audit_recovery_timeout')
            self._installation(installation)
            receipts.append(self._record(installation, envelope))
        if receipts:
            confirm(receipts)
        return {'recorded': len(receipts), 'batch_full': len(rows) == limit}


    def recovery_page(self, *, after=0, limit=20):
        """Stable installation cursor. Empty/failed providers cannot starve later ones."""
        _limit(limit)
        if type(after) is not int or after < 0: raise ValueError('invalid_audit_recovery_cursor')
        self._private_file(self.path)
        with closing(sqlite3.connect(self.path.as_uri() + '?mode=ro', uri=True, timeout=0.25)) as connection:
            rows = connection.execute("SELECT rowid,id,descriptor FROM installations WHERE state='active' AND rowid>? ORDER BY rowid LIMIT ?",
                                      (after, limit+1)).fetchall()
        selected = rows[:limit]
        return {'items': [_Installation(self, row[1], row[2]) for row in selected],
                'next_after': selected[-1][0] if len(rows) > limit else None}

    def _maintenance_recovery_identity_page(self, *, after=0, limit=20):
        """Project the scheduler's registry, without probing or starting a child."""
        page = self.recovery_page(after=after, limit=limit)
        identities = []
        for installation in page['items']:
            binding = self._cached_binding(installation)
            if type(binding) is not dict or canonical(binding).decode() != installation.descriptor:
                raise ValueError('audit_replay_identity_binding_invalid')
            if 'execution' not in binding:  # The scheduler also skips these registrations.
                continue
            execution = binding['execution']
            if (set(binding) - {'withdrawals'} != {'provider', 'code_digest', 'sdk_digest',
                                                    'data_root', 'replay_entry', 'execution'} or
                    type(installation.identifier) is not str or
                    not re.fullmatch(r'[a-f0-9]{32}', installation.identifier) or
                    type(binding['provider']) is not str or
                    not re.fullmatch(r'[a-z0-9][a-z0-9_-]{0,79}', binding['provider']) or
                    type(execution) is not dict or
                    set(execution) != set(_REPLAY_IDENTITY_EXECUTION_FIELDS) | {'code_files', 'python_path'} or
                    any(type(value) is not str or not _HEX.fullmatch(value) for value in
                        (binding['code_digest'], binding['sdk_digest'],
                         execution['interpreter_sha256'], execution['venv_sha256'])) or
                    any(type(execution[key]) is not str or not Path(execution[key]).is_absolute()
                        for key in ('code_root', 'environment', 'interpreter')) or
                    Path(execution['interpreter']) != Path(execution['environment']) / 'bin/python'):
                raise ValueError('audit_replay_identity_binding_invalid')
            identities.append({'installation_id': installation.identifier,
                'binding_sha256': hashlib.sha256(installation.descriptor.encode()).hexdigest(),
                **{key: binding[key] for key in ('provider', 'code_digest', 'sdk_digest')},
                'execution': {key: execution[key] for key in _REPLAY_IDENTITY_EXECUTION_FIELDS}})
        # A filtered page can be empty. Only the scheduler cursor defines EOF.
        return {'schema': 'dsh-audit-replay-identity-page/v1', 'items': identities,
                'bootstrap_sha256': hashlib.sha256(AUDIT_REPLAY_BOOTSTRAP.encode()).hexdigest(),
                'next_after': page['next_after']}

    def recovery_installations(self, *, limit=20):
        """Compatibility first page; recurring hosts use recovery_page's cursor."""
        return [item for item in self.recovery_page(limit=limit)['items']
                if 'execution' in json.loads(item.descriptor)]

    def recover_process(self, installation, *, limit=20, deadline=None):
        """Separate verified children read and acknowledge; no worker/factory is started."""
        deadline = time.monotonic() + 5 if deadline is None else deadline
        binding = self._installation(installation)
        def exchange(request):
            self._installation(installation)
            return _recovery_exchange(binding, request, deadline)
        def read(batch_limit):
            return exchange({'action': 'pending', 'limit': batch_limit, 'installation_id': installation.identifier})
        def confirm(receipts):
            result = exchange({'action': 'acknowledge', 'receipts': receipts, 'installation_id': installation.identifier})
            if type(result) is not dict or result != {'acknowledged': len(receipts)}:
                raise ValueError('audit_recovery_unconfirmed')
        token = _FIXED_RECOVERY.set((self, installation.identifier))
        try:
            return self.recover(installation, read, confirm, limit=limit, deadline=deadline)
        finally:
            _FIXED_RECOVERY.reset(token)


def _safe_absolute(value):
    if type(value) is not str or not Path(value).is_absolute():
        raise ValueError('invalid_audit_recovery_binding')
    path = Path(value)
    if any(item.is_symlink() for item in (path, *path.parents)):
        raise ValueError('audit_recovery_artifact_changed')
    return path


def _file_digest(path, *, max_bytes=30*1024*1024):
    if not path.is_file() or path.stat().st_size > max_bytes:
        raise ValueError('audit_recovery_artifact_changed')
    digest = hashlib.sha256()
    remaining = max_bytes + 1
    with path.open('rb') as source:
        while remaining:
            chunk = source.read(min(65536, remaining))
            if not chunk:
                return digest.hexdigest()
            remaining -= len(chunk)
            digest.update(chunk)
    raise ValueError('audit_recovery_artifact_changed')


def _execution_inputs(value):
    fields = {'code_root', 'code_files', 'environment', 'interpreter', 'python_path'}
    if type(value) is not dict or set(value) != fields or type(value['code_files']) is not dict:
        raise ValueError('invalid_audit_recovery_binding')
    # Registered only by the loader, using the interpreter it actually verified.
    environment = _safe_absolute(value['environment'])
    interpreter = Path(value['interpreter'])
    if interpreter != environment/'bin/python': raise ValueError('invalid_audit_recovery_binding')
    _safe_absolute(value['code_root'])
    python_path = value['python_path']
    if (type(python_path) is not str or not python_path or Path(python_path).is_absolute() or
            '..' in Path(python_path).parts):
        raise ValueError('invalid_audit_recovery_binding')
    return {**value, 'interpreter_sha256': _file_digest(interpreter.resolve()),
            'venv_sha256': _file_digest(environment/'pyvenv.cfg')}


def _verify_execution(binding):
    """Verify persisted fixed bytes, never rebuild or fall back to active sources."""
    import sys
    from .process_transport import _environment_intact
    execution = binding.get('execution')
    if type(execution) is not dict: raise ValueError('audit_recovery_binding_unavailable')
    try:
        code_root = _safe_absolute(execution['code_root'])
        environment = _safe_absolute(execution['environment'])
        files = execution['code_files']
        if type(files) is not dict or not files or len(files) > 10000: raise ValueError()
        digest = hashlib.sha256(json.dumps(files, ensure_ascii=False, sort_keys=True,
                                           separators=(',', ':')).encode()).hexdigest()
        if digest != binding['code_digest']: raise ValueError()
        actual = set(); remaining = 30*1024*1024
        for path in code_root.rglob('*'):
            if path.is_symlink(): raise ValueError()
            if not path.is_file(): continue
            key = path.relative_to(code_root).as_posix(); actual.add(key)
            if key not in files or path.stat().st_mode & 0o222: raise ValueError()
            size = path.stat().st_size
            if size > remaining: raise ValueError()
            if _file_digest(path, max_bytes=remaining) != files[key]: raise ValueError()
            remaining -= size
        if actual != set(files): raise ValueError()
        receipt_path = environment/'environment.json'
        if receipt_path.is_symlink() or receipt_path.stat().st_size > 4*1024*1024: raise ValueError()
        receipt = json.loads(receipt_path.read_text())
        # This is the loader's actual SDK/dependency inventory digest, not a version label.
        sdk_digest = hashlib.sha256(json.dumps(receipt, sort_keys=True, separators=(',', ':')).encode()).hexdigest()
        if sdk_digest != binding['sdk_digest']: raise ValueError()
        version = '.'.join(receipt['python'].split('.')[:2])
        site = environment/'lib'/('python'+version)/'site-packages'
        if not _environment_intact(site, receipt['integrity']): raise ValueError()
        if (_file_digest(Path(execution['interpreter']).resolve()) != execution['interpreter_sha256'] or
                _file_digest(environment/'pyvenv.cfg') != execution['venv_sha256']): raise ValueError()
        provider_path = code_root/execution['python_path']
        if not provider_path.is_dir() or not provider_path.resolve().is_relative_to(code_root): raise ValueError()
        module = binding['replay_entry'].split(':')[0]
        relative = Path(execution['python_path'])/Path(*module.split('.'))
        if not any((relative.as_posix()+suffix).removeprefix('./') in files for suffix in ('.py', '/__init__.py')):
            # Same declared flat package supported by the ordinary fixed worker.
            # Resolve only the already verified snapshot, never active sources.
            parts = module.split('.')
            flat_init = (Path(execution['python_path'])/'__init__.py').as_posix().removeprefix('./')
            flat_relative = Path(execution['python_path'])/Path(*parts[1:])
            if (flat_init not in files or (provider_path/parts[0]).is_dir() or
                    not any((flat_relative.as_posix()+suffix).removeprefix('./') in files
                            for suffix in ('.py', '/__init__.py'))):
                raise ValueError()
        # The host must be able to understand this Python's fixed protocol.
        if version != f'{sys.version_info.major}.{sys.version_info.minor}': raise ValueError()
        return site
    except (KeyError, TypeError, ValueError, OSError):
        raise ValueError('audit_recovery_artifact_changed') from None


def _recovery_exchange(binding, request, deadline):
    import subprocess
    import signal
    from .process_transport import FrameReader, write_frame
    if time.monotonic() >= deadline: raise TimeoutError('audit_recovery_timeout')
    if os.name != 'posix': raise ValueError('audit_recovery_platform_unsupported')
    site = _verify_execution(binding)
    execution = binding['execution']
    # -S prevents sitecustomize/.pth startup; only the verified fixed site is added.
    bootstrap = AUDIT_REPLAY_BOOTSTRAP
    command = [execution['interpreter'], '-I', '-B', '-S', '-c', bootstrap, str(site)]
    frame = {'code_root': execution['code_root'], 'python_path': execution['python_path'],
             'data_root': binding['data_root'], 'entry': binding['replay_entry'], 'request': request}
    canonical(frame)
    process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL, start_new_session=True, cwd=execution['code_root'], env={key: value for key, value in os.environ.items()
                                                               if key in ('PATH', 'LANG', 'LC_ALL', 'TMPDIR')})
    try:
        write_frame(process.stdin, frame, deadline, limit=_MAX_BATCH_BYTES)
        process.stdin.close()
        result = FrameReader(process.stdout, limit=_MAX_BATCH_BYTES).read(deadline)
        remaining = deadline-time.monotonic()
        if remaining <= 0: raise TimeoutError('audit_recovery_timeout')
        if (type(result) is not dict or set(result) != {'ok', 'result'} or
                result['ok'] is not True): raise ValueError('audit_recovery_process_failed')
        return result['result']
    except BaseException as exc:
        if isinstance(exc, (KeyboardInterrupt, SystemExit)): raise
        if isinstance(exc, (TimeoutError, subprocess.TimeoutExpired)) or str(exc) == 'request_timeout':
            raise TimeoutError('audit_recovery_timeout') from None
        raise ValueError('audit_recovery_process_failed') from None
    finally:
        # Keep the leader unreaped until group cleanup; its PID cannot be reused.
        # A complete frame confirms only the provider function's finished result.
        try: os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError: pass
        except PermissionError:
            # Darwin reports EPERM for an already empty process group (including
            # an unreaped leader). Accept only a bounded OS read proving no live member remains.
            import sys
            if sys.platform != 'darwin': raise
            probe = subprocess.run(['/bin/ps', '-o', 'stat=', '-g', str(process.pid)],
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=.25)
            if probe.returncode not in (0, 1) or any(not line.strip().startswith(b'Z')
                    for line in probe.stdout.splitlines() if line.strip()): raise
        process.wait(timeout=1)

        if process.stdout: process.stdout.close()
        if process.stdin and not process.stdin.closed: process.stdin.close()


def _receiver_main():
    """Private inherited pipe, no port, credentials, service proxies or factory."""
    import importlib
    import sys
    from contextlib import redirect_stdout
    try:
        raw = sys.stdin.buffer.readline(_MAX_BATCH_BYTES+1)
        if not raw.endswith(b'\n') or len(raw) > _MAX_BATCH_BYTES: raise ValueError()
        frame = json.loads(raw)
        if type(frame) is not dict or set(frame) != {'code_root', 'python_path', 'data_root', 'entry', 'request'}:
            raise ValueError()
        request = frame['request']
        if type(request) is not dict: raise ValueError()
        if request.get('action') == 'pending' and set(request) == {'action', 'limit', 'installation_id'}:
            _limit(request['limit'])
        elif request.get('action') == 'acknowledge' and set(request) == {'action', 'receipts', 'installation_id'}:
            if type(request['receipts']) is not list or len(request['receipts']) > 100: raise ValueError()
        else: raise ValueError()
        _identifier(request['installation_id'])
        if type(frame['entry']) is not str or not _ENTRY.fullmatch(frame['entry']): raise ValueError()
        root = _safe_absolute(frame['code_root'])
        python_path = root/frame['python_path']
        if not python_path.resolve().is_relative_to(root): raise ValueError()
        data = _safe_absolute(frame['data_root'])
        module_name, function = frame['entry'].split(':')
        sys.path.insert(0, str(python_path))
        with redirect_stdout(sys.stderr):
            package = module_name.split('.')[0]
            flat_init = python_path/'__init__.py'
            normal_module = python_path/Path(*module_name.split('.'))
            if (not normal_module.with_suffix('.py').is_file() and
                    not (normal_module/'__init__.py').is_file() and
                    flat_init.is_file() and not (python_path/package).is_dir()):
                spec = importlib.util.spec_from_file_location(package, flat_init,
                    submodule_search_locations=[str(python_path)])
                package_module = importlib.util.module_from_spec(spec)
                sys.modules[package] = package_module
                spec.loader.exec_module(package_module)
            module = importlib.import_module(module_name)
            result = getattr(module, function)(str(data), request)
        raw = canonical({'ok': True, 'result': result}) + b'\n'
        sys.stdout.buffer.write(raw); sys.stdout.buffer.flush()
    except Exception:
        sys.stdout.buffer.write(b'{"ok":false,"result":null}\n');sys.stdout.buffer.flush()
        raise SystemExit(1)


if __name__ == '__main__':
    _receiver_main()
