"""Shared, tenant-scoped storage admission and accounting for hosted providers.

Legacy files and datasets remain the read-only baseline until their consumers
move to this ledger. New reservations are never seeded with that baseline.
"""
from __future__ import annotations

from contextlib import closing, contextmanager
from contextvars import ContextVar
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import sqlite3
import threading
import time
import uuid
import weakref


class StorageBudgetError(ValueError):
    """Stable public error codes for budget callers."""


_EXECUTION_LIMITS = ContextVar('storage_budget_limits',default=(None,None))
_POLICY_TRANSACTION = ContextVar('storage_policy_transaction',default=None)


def _check_limits():
    cancel,deadline=_EXECUTION_LIMITS.get()
    if cancel is not None and cancel.is_set():raise StorageBudgetError('request_cancelled')
    if deadline is not None and time.monotonic()>=deadline:raise StorageBudgetError('request_timeout')


def _wait_limit():
    _check_limits()
    deadline=_EXECUTION_LIMITS.get()[1]
    return 5.0 if deadline is None else max(0,min(5.0,deadline-time.monotonic()))


@contextmanager
def _execution_limits(cancel_event=None,deadline=None):
    token=_EXECUTION_LIMITS.set((cancel_event,deadline))
    try:
        _check_limits()
        yield
    finally:_EXECUTION_LIMITS.reset(token)


@contextmanager
def _bounded_lock(lock):
    end=time.monotonic()+_wait_limit()
    while not lock.acquire(timeout=min(.05,max(0,end-time.monotonic()))):
        _check_limits()
        if time.monotonic()>=end:raise StorageBudgetError('storage_busy')
    try:
        _check_limits()
        yield
    finally:lock.release()


_POLICY_FIELDS = (
    "count_limit",
    "size_limit_bytes",
    "dataset_retention_days",
    "dataset_temp_limit_bytes",
)
_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:/-]{0,199}$")
_PURPOSE = re.compile(r"^[a-z][a-z0-9_.-]{0,63}$")
_ACTIVE_STATES = ("reserved", "committed", "cleanup_pending")
_PUBLIC_FACADE_OWNERS = weakref.WeakKeyDictionary()
_PUBLIC_FACADE_LOCK = threading.RLock()


class _StorageBudgetPublicFacade:
    """Only the request entrypoint crosses the ordinary plugin boundary."""

    __slots__ = ("__weakref__",)

    supports_cancellation = True

    def close(self):
        with _bounded_lock(_PUBLIC_FACADE_LOCK):service=_PUBLIC_FACADE_OWNERS.pop(self,None)
        if service is not None:service.close()

    def request(self, payload, principal, *, cancel_event=None, deadline=None):
        try:
            with _execution_limits(cancel_event,deadline):
                with _bounded_lock(_PUBLIC_FACADE_LOCK):service=_PUBLIC_FACADE_OWNERS.get(self)
                if service is None:return {'ok':False,'error':'storage_service_unavailable'}
                return service.request(payload,principal,cancel_event=cancel_event,deadline=deadline)
        except StorageBudgetError as exc:return {'ok':False,'error':str(exc)}


def _public_facade(service):
    facade = _StorageBudgetPublicFacade()
    with _bounded_lock(_PUBLIC_FACADE_LOCK):
        _PUBLIC_FACADE_OWNERS[facade] = service
    return facade


def _owner_for_platform_binding(facade):
    with _bounded_lock(_PUBLIC_FACADE_LOCK):
        return _PUBLIC_FACADE_OWNERS.get(facade)


def _canonical(value) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _digest(value) -> str:
    return hashlib.sha256(_canonical(value).encode("utf-8")).hexdigest()


def _int(value, name: str, *, minimum: int = 0) -> int:
    if type(value) is not int or value < minimum:
        raise StorageBudgetError(f"invalid_{name}")
    return value


def _identifier(value, name: str) -> str:
    if not isinstance(value, str) or not _ID.fullmatch(value):
        raise StorageBudgetError(f"invalid_{name}")
    return value


class StorageBudgetService:
    """Request-scoped policy adapter and atomic reservation ledger.

    Construction is deliberately inert. The first business request checks for
    an existing configured StorageControlStore policy before opening stores or
    creating the ledger.
    """

    def __init__(self, db_path=None, datasets_root=None, *, policy_rules=None):
        self.policy_rules=policy_rules
        self._closed=False
        self._db_path = Path(db_path) if db_path is not None else None
        self._datasets_root = Path(datasets_root) if datasets_root is not None else None

    def close(self):
        # Connections belong to individual transactions, never to this adapter.
        self._closed=True

    def _decide(self,principal,policy,operation,before=None,after=None,tenant_before=None,tenant_after=None,current_state=None,temporary_bytes=0):
        from dsh_plugin_runtime.public_services import validate_rule_dto
        if self._closed:raise StorageBudgetError('storage_service_unavailable')
        rules=self.policy_rules
        if rules is None:
            from .hosting import get_host
            rules=get_host().services['storage_policy_rules']
        zero={'count':0,'size_bytes':0,'temporary_bytes':0}
        facts={'policy':{key:policy.get(key) for key in _POLICY_FIELDS},
               'tenant_limits':policy['_tenant_limits'],
               'before':before or zero,'after':after or zero,
               'tenant_before':tenant_before or zero,'tenant_after':tenant_after or zero,
               'current_state':current_state,'temporary_bytes':temporary_bytes}
        request=validate_rule_dto({'schema_version':1,'action':'admission','request':{'operation':operation},'facts':facts})
        _check_limits()
        try:
            result=rules.decide(request,principal,cancel_event=_EXECUTION_LIMITS.get()[0])
            value=validate_rule_dto(result,response=True,expected_action='admission')['result']
        except ValueError as exc:raise StorageBudgetError(str(exc)) from None
        _check_limits()
        if (set(value)!={'policy','tenant_policy','target_state'} or not isinstance(value['policy'],dict)
                or set(value['policy'])!=set(_POLICY_FIELDS) or not isinstance(value['tenant_policy'],dict)
                or set(value['tenant_policy'])!={'count_limit','size_limit_bytes','dataset_temp_limit_bytes'}):
            raise StorageBudgetError('invalid_storage_policy_result')
        # Worker chooses finite policy, but cannot change the account's configured
        # values or manufacture an executed reservation/deletion receipt.
        if value['policy']!={key:policy[key] for key in _POLICY_FIELDS}:raise StorageBudgetError('invalid_storage_policy_result')
        for key,limit in value['tenant_policy'].items():
            candidates=[section.get(key) for section in policy['_tenant_limits'] if section.get(key) is not None]
            if limit!=(min(candidates) if candidates else None):raise StorageBudgetError('invalid_storage_policy_result')
        targets={'policy':None,'usage':None,'reserve':'reserved','resize':'reserved' if current_state=='committed' else current_state,
                 'commit':'committed','cleanup_pending':'cleanup_pending','release':'released'}
        if value['target_state']!=targets[operation]:raise StorageBudgetError('invalid_storage_policy_result')
        policy.update(value['policy']);policy['tenant_policy']=value['tenant_policy']
        identity={key:policy[key] for key in _POLICY_FIELDS}
        fingerprint=_digest(identity)
        base={**identity,'policy_version':'sha256:'+fingerprint,'policy_digest':fingerprint}
        policy['policy_digest']=_digest({**base,'tenant_policy':value['tenant_policy']})
        policy['policy_version']='sha256:'+policy['policy_digest']
        return value['target_state']

    def _admit(self,db,policy,principal,path,operation,before,after,*,current_state=None,temporary_bytes=0):
        _,root=self._paths()
        total=self._tenant_usage(db,path,root,principal.tenant_id)
        projected={key:total[key]+after[key]-before[key] for key in total}
        target=self._decide(principal,policy,operation,before,after,total,projected,current_state,temporary_bytes)
        if operation in ('reserve','resize','commit'):
            zero={'count':0,'size_bytes':0,'temporary_bytes':0}
            self._check_capacity(policy,zero if operation=='commit' else before,after)
            try:self._check_capacity(policy['tenant_policy'],zero if operation=='commit' else total,projected)
            except StorageBudgetError as error:raise StorageBudgetError(str(error).replace('quota_exceeded_','quota_exceeded_tenant_',1)) from None
        return target

    def _paths(self):
        from .store import DB_PATH

        db_path = self._db_path or Path(DB_PATH)
        db_path = db_path.resolve()
        root = (self._datasets_root or db_path.parent / "datasets").resolve()
        return db_path, root

    @staticmethod
    def _has_policy_row(db_path: Path, tenant_id: str) -> bool:
        """Read-only preflight; an absent config must not create a default row."""
        if not db_path.is_file():
            return False
        try:
            with closing(sqlite3.connect(db_path.as_uri() + "?mode=ro", uri=True, timeout=_wait_limit())) as db:
                table = db.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='storage_control_config'"
                ).fetchone()
                if not table:
                    return False
                columns = {row[1] for row in db.execute("PRAGMA table_info(storage_control_config)")}
                if not {"key", "value"}.issubset(columns):
                    return False
                if "tenant_id" in columns:
                    return db.execute(
                        "SELECT 1 FROM storage_control_config WHERE key='default' AND tenant_id IN (?, '') LIMIT 1",
                        (tenant_id,),
                    ).fetchone() is not None
                return db.execute(
                    "SELECT 1 FROM storage_control_config WHERE key='default' LIMIT 1"
                ).fetchone() is not None
        except sqlite3.Error as exc:
            _check_limits()
            if "locked" in str(exc).lower() or "busy" in str(exc).lower():raise StorageBudgetError("storage_busy") from None
            raise StorageBudgetError("storage_configuration_unavailable") from exc

    def _provider_id(self) -> str:
        from dsh_plugin_runtime.governance_usage import active_plugin

        caller = active_plugin.get()
        if not isinstance(caller, str) or not _ID.fullmatch(caller):
            raise PermissionError("trusted_plugin_caller_required")
        return caller

    @staticmethod
    def _trusted_principal(principal):
        from dsh_plugin_runtime.host import require_principal

        return require_principal(principal)

    @staticmethod
    def _authorize(db, principal):
        scope=_POLICY_TRANSACTION.get()
        if scope is not None and scope['db'] is db:
            scope['principal']=None;scope['config_digest']=None;scope['decision']=None
        from .tenant_authorization import tenant_authorization_live
        row=db.execute('''SELECT t.*,a.status AS account_status FROM account a
            JOIN tenant t ON t.id=a.tenant_id WHERE a.id=? AND a.tenant_id=?''',
            (principal.account_id,principal.tenant_id)).fetchone()
        if row is None or row['account_status']!='active' or not tenant_authorization_live(dict(row),datetime.now(timezone.utc)):
            raise PermissionError('principal_revoked')
        scope=_POLICY_TRANSACTION.get()
        if scope is not None and scope['db'] is db:
            scope['principal']=principal
            scope['config_digest']=None
            scope['decision']=None

    @staticmethod
    def _policy_config(db, tenant_id):
        from .store import StorageControlStore
        columns={r[1] for r in db.execute('PRAGMA table_info(storage_control_config)')}
        if 'tenant_id' not in columns:raise StorageBudgetError('storage_configuration_upgrade_required')
        row=db.execute("SELECT value FROM storage_control_config WHERE tenant_id=? AND key='default'",(tenant_id,)).fetchone()
        inherited=row is None
        if row is None:row=db.execute("SELECT value FROM storage_control_config WHERE tenant_id='' AND key='default'").fetchone()
        if row is None:raise StorageBudgetError('configuration_required')
        try:
            decoded=json.loads(row['value'])
            if not isinstance(decoded,dict):raise ValueError('invalid_config')
            # This existing merge routine is pure and uses only the class default;
            # do not instantiate Store or enter its shared connection/lock.
            config=StorageControlStore._deep_merge_default(StorageControlStore,decoded)
        except (ValueError,TypeError):raise StorageBudgetError('configuration_invalid') from None
        if inherited:
            db.execute("INSERT INTO storage_control_config(tenant_id,key,value) VALUES(?,'default',?)",
                (tenant_id,json.dumps(config,ensure_ascii=False)))
        return config

    @staticmethod
    def _raw_policy(config):
        library=config.get('library') if isinstance(config,dict) else None
        if not isinstance(library,dict) or any(key not in library for key in ('count_limit','size_limit_bytes')):
            raise StorageBudgetError('configuration_required')
        return {key:library.get(key) for key in _POLICY_FIELDS}

    @staticmethod
    def _policy_identity(policy):
        return {key:policy[key] for key in (*_POLICY_FIELDS,'policy_version','policy_digest')}

    def _migration_policy_scope(self,db=None):
        # Existing platform-only frozen-data migration is the sole compatibility
        # consumer. No plugin service or arbitrary identity can establish this.
        scope=_POLICY_TRANSACTION.get()
        if (scope is None or scope['service'] is not self or db is not None and scope['db'] is not db
                or scope['principal'] is None):raise StorageBudgetError('migration_policy_context_required')
        return scope

    def _policy(self,config):
        scope=self._migration_policy_scope();principal=scope['principal'];db=scope['db']
        self._authorize(db,principal)
        current=self._policy_config(db,principal.tenant_id)
        fingerprint=_digest(config)
        if fingerprint!=_digest(current):raise StorageBudgetError('configuration_changed')
        policy=self._raw_policy(config);policy['_tenant_limits']=self._tenant_limits(db,config)
        self._decide(principal,policy,'policy')
        decision={'principal':(principal.tenant_id,principal.account_id),
                  'tenant_policy':dict(policy['tenant_policy'])}
        scope['config_digest']=fingerprint;scope['decision']=decision
        # Preserve the legacy helper's base identity. Its caller combines the
        # validated tenant caps into the final digest exactly once.
        base=_digest({key:policy[key] for key in _POLICY_FIELDS})
        policy['policy_digest']=base;policy['policy_version']='sha256:'+base
        return policy

    def _tenant_policy(self,db,config):
        scope=self._migration_policy_scope(db);principal=scope['principal']
        decision=scope['decision'];fingerprint=scope['config_digest']
        if (not isinstance(decision,dict) or decision['principal']!=(principal.tenant_id,principal.account_id)
                or fingerprint!=_digest(config)):raise StorageBudgetError('migration_policy_context_required')
        self._authorize(db,principal)
        if fingerprint!=_digest(self._policy_config(db,principal.tenant_id)):
            raise StorageBudgetError('configuration_changed')
        scope['decision']=decision;scope['config_digest']=fingerprint
        return dict(decision['tenant_policy'])

    @staticmethod
    def _check_capacity(policy,before,after):
        # Final atomic ledger safety invariant; policy selection is exclusively
        # the fixed worker's decision. Shared by public writes and old migration.
        for usage_key,limit_key,error in (
            ('count','count_limit','quota_exceeded_count_limit'),
            ('size_bytes','size_limit_bytes','quota_exceeded_size_limit'),
            ('temporary_bytes','dataset_temp_limit_bytes','quota_exceeded_temporary_limit')):
            limit=policy[limit_key]
            if after[usage_key]>before[usage_key] and limit is not None and after[usage_key]>limit:
                raise StorageBudgetError(error)

    @contextmanager
    def _write_db(self, path, *, before_commit=None):
        if self._closed:raise StorageBudgetError('storage_service_unavailable')
        _check_limits()
        db=sqlite3.connect(str(path),timeout=_wait_limit(),isolation_level=None)
        db.row_factory=sqlite3.Row
        policy_token=_POLICY_TRANSACTION.set({'service':self,'db':db,'principal':None,'config_digest':None,'decision':None})
        def interrupted():
            cancel,deadline=_EXECUTION_LIMITS.get()
            return int((cancel is not None and cancel.is_set()) or (deadline is not None and time.monotonic()>=deadline))
        db.set_progress_handler(interrupted,1000)
        try:
            db.execute('BEGIN IMMEDIATE')
            _check_limits()
            yield db
            # COMMIT may wait for readers even after BEGIN IMMEDIATE succeeds.
            # Never let SQLite's blocking busy wait cross a cancellation/expiry.
            db.execute('PRAGMA busy_timeout=0')
            end=time.monotonic()+_wait_limit()
            while True:
                _check_limits()
                if before_commit is not None:before_commit(db)
                try:
                    db.commit()
                    break
                except sqlite3.OperationalError as exc:
                    if 'locked' not in str(exc).lower() and 'busy' not in str(exc).lower():raise
                    _check_limits()
                    if time.monotonic()>=end:raise StorageBudgetError('storage_busy') from None
                    time.sleep(min(.01,max(0,end-time.monotonic())))
        except sqlite3.OperationalError as exc:
            db.rollback();_check_limits()
            if 'locked' in str(exc).lower() or 'busy' in str(exc).lower():raise StorageBudgetError('storage_busy') from None
            raise StorageBudgetError('storage_store_unavailable') from exc
        except BaseException:
            db.rollback();raise
        finally:
            try:db.close()
            finally:_POLICY_TRANSACTION.reset(policy_token)

    @contextmanager
    def _transaction(self, principal):
        if self._closed:raise StorageBudgetError('storage_service_unavailable')
        principal=self._trusted_principal(principal)
        db_path,datasets_root=self._paths()
        if not self._has_policy_row(db_path,principal.tenant_id):raise StorageBudgetError('configuration_required')
        with self._write_db(db_path,before_commit=lambda db:self._authorize(db,principal)) as db:
            self._authorize(db,principal)
            config=self._policy_config(db,principal.tenant_id)
            policy=self._raw_policy(config)
            policy['_tenant_limits']=self._tenant_limits(db,config)
            legacy=self._legacy_usage(db,db_path,datasets_root,principal.tenant_id,principal.account_id)
            ledger=self._ledger_usage(db,principal.tenant_id,principal.account_id) if self._table_exists(db,'storage_budget_reservation') else {'count':0,'size_bytes':0,'temporary_bytes':0}
            _check_limits()
            yield db,policy,legacy,ledger,principal,db_path
            # Recheck time-dependent tenant expiry after work and before commit.
            self._authorize(db,principal)

    @staticmethod
    def _tenant_limits(db, config):
        """Tenant caps share the existing trusted configuration; platform wins.

        Missing caps preserve legacy unlimited policy. A configured platform cap
        cannot be raised or removed by a tenant snapshot.
        """
        row = db.execute("SELECT value FROM storage_control_config WHERE tenant_id='' AND key='default'").fetchone()
        try:
            platform = json.loads(row['value']).get('library', {}) if row else {}
        except (ValueError, TypeError, AttributeError):
            raise StorageBudgetError('configuration_invalid') from None
        return [{key:section.get('tenant_'+key) for key in ('count_limit','size_limit_bytes','dataset_temp_limit_bytes')}
                for section in (platform,config.get('library',{}))]

    def _tenant_usage(self, db, db_path, datasets_root, tenant_id):
        # Existing independent legacy stores remain read-only baselines. New
        # admissions and both ledger sums run in this same BEGIN IMMEDIATE.
        owners = {row[0] for row in db.execute('SELECT id FROM account WHERE tenant_id=?', (tenant_id,))}
        owners.update(row[0] for row in db.execute('SELECT DISTINCT owner_account_id FROM file WHERE tenant=?', (tenant_id,)))
        if self._table_exists(db, 'storage_budget_reservation'):
            owners.update(row[0] for row in db.execute('SELECT DISTINCT account_id FROM storage_budget_reservation WHERE tenant_id=?', (tenant_id,)))
        roots = {db_path.parent/'datasets', Path(datasets_root)}
        for root in roots:
            for relative, tables in (('index.sqlite', ('dataset_transaction', 'dataset_template')),
                                     ('calculation-grants/index.sqlite', ('scan_grant',)),
                                     ('managed-assets/index.sqlite', ('asset_transaction',))):
                path = root/relative
                if not path.exists():
                    continue
                if path.is_symlink():
                    raise StorageBudgetError('storage_usage_unavailable')
                with closing(sqlite3.connect(path.resolve().as_uri()+'?mode=ro', uri=True, timeout=_wait_limit())) as legacy:
                    for table in tables:
                        if self._table_exists(legacy, table):
                            columns = {r[1] for r in legacy.execute('PRAGMA table_info('+table+')')}
                            if {'tenant', 'owner'} <= columns:
                                owners.update(row[0] for row in legacy.execute('SELECT DISTINCT owner FROM '+table+' WHERE tenant=?', (tenant_id,)))
        usage = {'count':0, 'size_bytes':0, 'temporary_bytes':0}
        for owner in owners:
            _check_limits()
            baseline = self._legacy_usage(db,db_path,datasets_root,tenant_id,owner)
            ledger = self._ledger_usage(db,tenant_id,owner) if self._table_exists(db, 'storage_budget_reservation') else dict.fromkeys(usage,0)
            combined = self._sum_usage(baseline, ledger)
            for key in usage:
                usage[key] += combined[key]
        return usage

    @staticmethod
    def _table_exists(db, table: str) -> bool:
        return db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)
        ).fetchone() is not None

    @staticmethod
    def _legacy_usage(db, db_path, datasets_root, tenant_id, account_id):
        try:
            if StorageBudgetService._table_exists(db,'library_migration_batch'):
                active=db.execute("SELECT manifest_json,manifest_sha256 FROM library_migration_batch WHERE state='active'").fetchall()
                if active:
                    if len(active)!=1:raise StorageBudgetError('storage_usage_unavailable')
                    manifest=json.loads(active[0][0])
                    if _digest(manifest)!=active[0][1]:raise StorageBudgetError('storage_usage_unavailable')
                    return StorageBudgetService._quarantined_usage(manifest,tenant_id,account_id)
            from .store import _parse_size_bytes
            from .library_datasets import dataset_reservations,dataset_temporary_reservations
            query='SELECT size,size_bytes FROM file WHERE tenant=? AND owner_account_id=?'
            adopted=StorageBudgetService._table_exists(db,'storage_budget_migration_object')
            exclusion=" AND NOT EXISTS (SELECT 1 FROM storage_budget_migration_object m WHERE m.kind='file' AND m.object_id=file.id AND m.state='adopted')" if adopted else ''
            query+=exclusion
            has_lifecycle=StorageBudgetService._table_exists(db,'file_lifecycle')
            if has_lifecycle:query+=" AND id NOT IN (SELECT file_id FROM file_lifecycle WHERE lifecycle='expired')"
            rows=db.execute(query,(tenant_id,account_id)).fetchall()
            size=0
            for row in rows:
                try:value=int(row['size_bytes'] or 0)
                except (ValueError,TypeError):value=0
                size+=value if value>0 else _parse_size_bytes(row['size'])
            # Preserve the old permanent-dataset baseline and configured temporary
            # root semantics. Independent legacy stores remain bounded RO reads.
            reserved=dataset_reservations(db_path.parent/'datasets',tenant_id,account_id)
            _check_limits()
            temporary=dataset_temporary_reservations(datasets_root,tenant_id,account_id)
            if has_lifecycle and 'policy' in {r[1] for r in db.execute('PRAGMA table_info(file_lifecycle)')}:
                temporary+=int(db.execute("SELECT COALESCE(SUM(f.size_bytes),0) FROM file f JOIN file_lifecycle l ON l.file_id=f.id WHERE f.tenant=? AND f.owner_account_id=? AND l.policy='excel-intake' AND l.lifecycle!='saved'" + (" AND NOT EXISTS (SELECT 1 FROM storage_budget_migration_object m WHERE m.kind='file' AND m.object_id=f.id AND m.state='adopted')" if adopted else ''),(tenant_id,account_id)).fetchone()[0])
            _check_limits()
            result={'count':len(rows)+reserved['count'],'size_bytes':size+reserved['size_bytes'],'temporary_bytes':temporary}
            if adopted:
                for migration in db.execute("SELECT receipt_json FROM storage_budget_migration_object WHERE kind IN ('dataset','template','scan') AND state='adopted' AND tenant_id=? AND account_id=?",(tenant_id,account_id)):
                    receipt=json.loads(migration['receipt_json'])
                    for key in ('size_bytes','temporary_bytes'):result[key]-=receipt[key]
                    result['count']-=receipt['count']
            if any(type(value) is not int or value<0 for value in result.values()):
                raise ValueError('invalid_legacy_usage')
            return result
        except StorageBudgetError:raise
        except Exception as exc:raise StorageBudgetError('storage_usage_unavailable') from exc

    @staticmethod
    def _quarantined_usage(manifest, tenant_id, account_id):
        """Keep the frozen historical charge without making an unreadable row live.

        The active batch digest is checked by the caller. No old business table,
        new owner, discount, or new public budget authority is introduced here.
        """
        from .store import _parse_size_bytes
        archived={row['id'] for row in manifest.get('quarantine',[]) if row['table']=='file'}
        lifecycle={row['file_id']:row for row in manifest['tables'].get('file_lifecycle',[])}
        result={'count':0,'size_bytes':0,'temporary_bytes':0}
        for row in manifest['tables']['file']:
            if row['id'] not in archived or (row['tenant'],row['owner_account_id'])!=(tenant_id,account_id):continue
            life=lifecycle.get(row['id'],{})
            if life.get('lifecycle')!='expired':
                try:size=int(row.get('size_bytes') or 0)
                except (ValueError,TypeError):size=0
                result['size_bytes']+=size if size>0 else _parse_size_bytes(row.get('size'))
                result['count']+=1
            if life.get('policy')=='excel-intake' and life.get('lifecycle')!='saved':
                result['temporary_bytes']+=int(row.get('size_bytes') or 0)
        if any(type(value) is not int or value<0 for value in result.values()):
            raise StorageBudgetError('storage_usage_unavailable')
        return result

    @staticmethod
    def _ensure_schema(db):
        db.execute("""CREATE TABLE IF NOT EXISTS storage_budget_reservation (
            reservation_id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            account_id TEXT NOT NULL,
            provider_id TEXT NOT NULL,
            resource_id TEXT NOT NULL,
            reserve_key_hash TEXT NOT NULL,
            reserve_request_digest TEXT NOT NULL,
            purpose TEXT NOT NULL,
            state TEXT NOT NULL CHECK(state IN ('reserved','committed','cleanup_pending','released')),
            size_bytes INTEGER NOT NULL CHECK(size_bytes >= 0),
            count_units INTEGER NOT NULL CHECK(count_units >= 0),
            temporary_bytes INTEGER NOT NULL CHECK(temporary_bytes >= 0),
            revision INTEGER NOT NULL CHECK(revision >= 1),
            policy_digest TEXT NOT NULL,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            UNIQUE(tenant_id, account_id, provider_id, resource_id, reserve_key_hash)
        )""")
        db.execute("""CREATE INDEX IF NOT EXISTS storage_budget_scope_state
            ON storage_budget_reservation(tenant_id, account_id, provider_id, resource_id, state)""")
        db.execute("""CREATE TABLE IF NOT EXISTS storage_budget_operation (
            tenant_id TEXT NOT NULL,
            account_id TEXT NOT NULL,
            provider_id TEXT NOT NULL,
            resource_id TEXT NOT NULL,
            operation TEXT NOT NULL,
            idempotency_hash TEXT NOT NULL,
            request_digest TEXT NOT NULL,
            reservation_id TEXT NOT NULL,
            receipt_json TEXT NOT NULL,
            created_at TEXT NOT NULL,
            PRIMARY KEY(tenant_id, account_id, provider_id, resource_id, operation, idempotency_hash)
        )""")

    @staticmethod
    def _ledger_usage(db, tenant_id: str, account_id: str):
        row = db.execute(
            "SELECT COALESCE(SUM(count_units),0), COALESCE(SUM(size_bytes),0), COALESCE(SUM(temporary_bytes),0) "
            "FROM storage_budget_reservation WHERE tenant_id=? AND account_id=? "
            "AND state IN ('reserved','committed','cleanup_pending')",
            (tenant_id, account_id),
        ).fetchone()
        count, size, temporary = (int(row[0] or 0), int(row[1] or 0), int(row[2] or 0))
        return {"count": count, "size_bytes": size, "temporary_bytes": temporary}

    @staticmethod
    def _sum_usage(legacy, ledger):
        return {key: legacy[key] + ledger[key] for key in ("count", "size_bytes", "temporary_bytes")}

    @staticmethod
    def _key_hash(key):
        key = _identifier(key, "idempotency_key")
        return hashlib.sha256(key.encode("utf-8")).hexdigest()

    @staticmethod
    def _scope(principal, provider_id, resource_id):
        return (principal.tenant_id, principal.account_id, provider_id, resource_id)

    @staticmethod
    def _receipt(row, policy):
        return {
            "ok": True,
            "reservation_id": row["reservation_id"],
            "provider_id": row["provider_id"],
            "resource_id": row["resource_id"],
            "purpose": row["purpose"],
            "state": row["state"],
            "revision": row["revision"],
            "size_bytes": row["size_bytes"],
            "count": row["count_units"],
            "temporary_bytes": row["temporary_bytes"],
            "policy_version": policy["policy_version"],
            "policy_digest": policy["policy_digest"],
        }

    @staticmethod
    def _reservation(db, principal, provider_id, resource_id):
        return db.execute(
            "SELECT * FROM storage_budget_reservation WHERE tenant_id=? AND account_id=? "
            "AND provider_id=? AND resource_id=? AND state IN ('reserved','committed','cleanup_pending') "
            "ORDER BY created_at DESC LIMIT 1",
            (principal.tenant_id, principal.account_id, provider_id, resource_id),
        ).fetchone()

    @staticmethod
    def _existing_operation(db, scope, operation, idempotency_hash, request_digest):
        row = db.execute(
            "SELECT request_digest,receipt_json FROM storage_budget_operation WHERE "
            "tenant_id=? AND account_id=? AND provider_id=? AND resource_id=? AND operation=? AND idempotency_hash=?",
            (*scope, operation, idempotency_hash),
        ).fetchone()
        if row is None:
            return None
        if row["request_digest"] != request_digest:
            raise StorageBudgetError("idempotency_conflict")
        return json.loads(row["receipt_json"])

    @staticmethod
    def _save_operation(db, scope, operation, idempotency_hash, request_digest, reservation_id, receipt):
        db.execute(
            "INSERT INTO storage_budget_operation VALUES (?,?,?,?,?,?,?,?,?,?)",
            (*scope, operation, idempotency_hash, request_digest, reservation_id,
             _canonical(receipt), datetime.now(timezone.utc).isoformat()),
        )

    def policy(self, principal):
        with self._transaction(principal) as (_db, policy, _legacy, _ledger, _principal, _path):
            self._decide(_principal,policy,'policy')
            return {"ok": True, "policy": {key: policy[key] for key in _POLICY_FIELDS},
                    "policy_version": policy["policy_version"], "policy_digest": policy["policy_digest"],
                    "tenant_policy": policy["tenant_policy"]}

    def usage(self, principal):
        with self._transaction(principal) as (db, policy, legacy, ledger, principal, _path):
            self._decide(principal,policy,'usage')
            breakdown = []
            if self._table_exists(db, "storage_budget_reservation"):
                rows = db.execute(
                    "SELECT provider_id,purpose,SUM(count_units) AS count,SUM(size_bytes) AS size_bytes,"
                    "SUM(temporary_bytes) AS temporary_bytes FROM storage_budget_reservation "
                    "WHERE tenant_id=? AND account_id=? AND state IN ('reserved','committed','cleanup_pending') "
                    "GROUP BY provider_id,purpose ORDER BY provider_id,purpose",
                    (principal.tenant_id, principal.account_id),
                ).fetchall()
                breakdown = [{"provider_id": row["provider_id"], "purpose": row["purpose"],
                              "count": int(row["count"]), "size_bytes": int(row["size_bytes"]),
                              "temporary_bytes": int(row["temporary_bytes"])} for row in rows]
            return {"ok": True, "usage": self._sum_usage(legacy, ledger),
                    "legacy": legacy, "ledger": ledger, "ledger_breakdown": breakdown,
                    "tenant_usage": self._tenant_usage(db,_path,self._paths()[1],principal.tenant_id),
                    "tenant_policy": policy["tenant_policy"],
                    "policy_version": policy["policy_version"], "policy_digest": policy["policy_digest"]}

    def reserve(self, principal, resource_id, *, idempotency_key, purpose, size_bytes,
                count, temporary_bytes):
        provider_id = self._provider_id()
        resource_id = _identifier(resource_id, "resource_id")
        idempotency_hash = self._key_hash(idempotency_key)
        if not isinstance(purpose, str) or not _PURPOSE.fullmatch(purpose):
            raise StorageBudgetError("invalid_purpose")
        size_bytes = _int(size_bytes, "size_bytes")
        count = _int(count, "count")
        temporary_bytes = _int(temporary_bytes, "temporary_bytes")
        if temporary_bytes > size_bytes:
            raise StorageBudgetError("temporary_bytes_exceed_size")
        request = {"purpose": purpose, "size_bytes": size_bytes,
                   "count": count, "temporary_bytes": temporary_bytes}
        request_digest = _digest(request)
        with self._transaction(principal) as (db, policy, legacy, ledger, principal, _path):
            self._ensure_schema(db)
            scope = self._scope(principal, provider_id, resource_id)
            replay = self._existing_operation(db, scope, "reserve", idempotency_hash, request_digest)
            if replay is not None:
                return replay
            if self._reservation(db, principal, provider_id, resource_id) is not None:
                raise StorageBudgetError("resource_already_reserved")
            before = self._sum_usage(legacy, ledger)
            after = {"count": before["count"] + count,
                     "size_bytes": before["size_bytes"] + size_bytes,
                     "temporary_bytes": before["temporary_bytes"] + temporary_bytes}
            self._admit(db,policy,principal,_path,'reserve',before,after)
            reservation_id = str(uuid.uuid4())
            now = datetime.now(timezone.utc).isoformat()
            db.execute(
                "INSERT INTO storage_budget_reservation VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (reservation_id, principal.tenant_id, principal.account_id, provider_id, resource_id,
                 idempotency_hash, request_digest, purpose, "reserved", size_bytes, count,
                 temporary_bytes, 1, policy["policy_digest"], now, now),
            )
            row = db.execute("SELECT * FROM storage_budget_reservation WHERE reservation_id=?",
                             (reservation_id,)).fetchone()
            receipt = self._receipt(row, policy)
            self._save_operation(db, scope, "reserve", idempotency_hash, request_digest, reservation_id, receipt)
            return receipt

    def resize(self, principal, resource_id, *, idempotency_key, expected_revision,
               size_bytes, count, temporary_bytes):
        provider_id = self._provider_id()
        resource_id = _identifier(resource_id, "resource_id")
        idempotency_hash = self._key_hash(idempotency_key)
        expected_revision = _int(expected_revision, "expected_revision", minimum=1)
        size_bytes = _int(size_bytes, "size_bytes")
        count = _int(count, "count")
        temporary_bytes = _int(temporary_bytes, "temporary_bytes")
        if temporary_bytes > size_bytes:
            raise StorageBudgetError("temporary_bytes_exceed_size")
        request = {"expected_revision": expected_revision, "size_bytes": size_bytes,
                   "count": count, "temporary_bytes": temporary_bytes}
        request_digest = _digest(request)
        with self._transaction(principal) as (db, policy, legacy, ledger, principal, _path):
            self._ensure_schema(db)
            scope = self._scope(principal, provider_id, resource_id)
            replay = self._existing_operation(db, scope, "resize", idempotency_hash, request_digest)
            if replay is not None:
                return replay
            row = self._reservation(db, principal, provider_id, resource_id)
            if row is None:
                raise StorageBudgetError("reservation_not_found")
            if row["state"] == "cleanup_pending":
                raise StorageBudgetError("cleanup_in_progress")
            if row["revision"] != expected_revision:
                raise StorageBudgetError("revision_conflict")
            before = self._sum_usage(legacy, ledger)
            after = {"count": before["count"] - row["count_units"] + count,
                     "size_bytes": before["size_bytes"] - row["size_bytes"] + size_bytes,
                     "temporary_bytes": before["temporary_bytes"] - row["temporary_bytes"] + temporary_bytes}
            state=self._admit(db,policy,principal,_path,'resize',before,after,current_state=row['state'],temporary_bytes=row['temporary_bytes'])
            revision = row["revision"] + 1
            # A committed asset that is being appended returns to reserved
            # until its caller finishes the write and commits the new version.
            db.execute(
                "UPDATE storage_budget_reservation SET state=?,size_bytes=?,count_units=?,temporary_bytes=?,"
                "revision=?,policy_digest=?,updated_at=? WHERE reservation_id=? AND revision=?",
                (state, size_bytes, count, temporary_bytes, revision, policy["policy_digest"],
                 datetime.now(timezone.utc).isoformat(), row["reservation_id"], expected_revision),
            )
            updated = db.execute("SELECT * FROM storage_budget_reservation WHERE reservation_id=?",
                                 (row["reservation_id"],)).fetchone()
            receipt = self._receipt(updated, policy)
            self._save_operation(db, scope, "resize", idempotency_hash, request_digest, row["reservation_id"], receipt)
            return receipt

    def _transition(self, principal, resource_id, *, operation, idempotency_key,
                    expected_revision, target_state):
        provider_id = self._provider_id()
        resource_id = _identifier(resource_id, "resource_id")
        idempotency_hash = self._key_hash(idempotency_key)
        expected_revision = _int(expected_revision, "expected_revision", minimum=1)
        request_digest = _digest({"expected_revision": expected_revision, "target_state": target_state})
        with self._transaction(principal) as (db, policy, _legacy, _ledger, principal, _path):
            self._ensure_schema(db)
            scope = self._scope(principal, provider_id, resource_id)
            replay = self._existing_operation(db, scope, operation, idempotency_hash, request_digest)
            if replay is not None:
                return replay
            row = self._reservation(db, principal, provider_id, resource_id)
            if row is None:
                raise StorageBudgetError("reservation_not_found")
            if row["revision"] != expected_revision:
                raise StorageBudgetError("revision_conflict")
            before=self._sum_usage(_legacy,_ledger)
            target_state=self._admit(db,policy,principal,_path,operation,before,before,
                current_state=row['state'],temporary_bytes=row['temporary_bytes'])
            revision = row["revision"] + 1
            db.execute(
                "UPDATE storage_budget_reservation SET state=?,revision=?,policy_digest=?,updated_at=? "
                "WHERE reservation_id=? AND revision=?",
                (target_state, revision, policy["policy_digest"], datetime.now(timezone.utc).isoformat(),
                 row["reservation_id"], expected_revision),
            )
            updated = db.execute("SELECT * FROM storage_budget_reservation WHERE reservation_id=?",
                                 (row["reservation_id"],)).fetchone()
            receipt = self._receipt(updated, policy)
            self._save_operation(db, scope, operation, idempotency_hash, request_digest,
                                 row["reservation_id"], receipt)
            return receipt

    def commit(self, principal, resource_id, *, idempotency_key, expected_revision):
        return self._transition(principal, resource_id, operation="commit",
                                idempotency_key=idempotency_key, expected_revision=expected_revision,
                                target_state="committed")

    def cleanup_pending(self, principal, resource_id, *, idempotency_key, expected_revision):
        return self._transition(principal, resource_id, operation="cleanup_pending",
                                idempotency_key=idempotency_key, expected_revision=expected_revision,
                                target_state="cleanup_pending")

    def release(self, principal, resource_id, *, idempotency_key, expected_revision):
        """Release accounting after the consumer has physically removed its asset."""
        return self._transition(principal, resource_id, operation="release",
                                idempotency_key=idempotency_key, expected_revision=expected_revision,
                                target_state="released")

    def bind_provider_cleanup(self, provider_id, verify_deleted):
        """Issue a process-local release-only handle to platform assembly."""
        from dsh_plugin_runtime.governance_usage import active_plugin

        if active_plugin.get() is not None:
            raise PermissionError("platform_cleanup_assembly_required")
        provider_id = _identifier(provider_id, "provider_id")
        if not callable(verify_deleted):
            raise StorageBudgetError("invalid_cleanup_verifier")
        return _ProviderCleanupHandle(self, provider_id, verify_deleted)

    supports_cancellation = True

    def request(self, payload, principal, *, cancel_event=None, deadline=None):
        """SDK entrypoint; identity/provider and execution limits are out of band."""
        try:
            with _execution_limits(cancel_event,deadline):
                return self._request(payload,principal)
        except StorageBudgetError as exc:return {'ok':False,'error':str(exc)}

    def _request(self, payload, principal):
        try:
            if not isinstance(payload, dict) or any(key in payload for key in
                                                    ("tenant_id", "account_id", "provider_id")):
                raise StorageBudgetError("invalid_request")
            action = payload.get("action")
            fields = {
                "policy": set(),
                "usage": set(),
                "reserve": {"resource_id", "idempotency_key", "purpose", "size_bytes", "count", "temporary_bytes"},
                "resize": {"resource_id", "idempotency_key", "expected_revision", "size_bytes", "count", "temporary_bytes"},
                "commit": {"resource_id", "idempotency_key", "expected_revision"},
                "cleanup_pending": {"resource_id", "idempotency_key", "expected_revision"},
                "release": {"resource_id", "idempotency_key", "expected_revision"},
            }
            if action not in fields or set(payload) != {"action", *fields[action]}:
                raise StorageBudgetError("invalid_request")
            args = {key: payload[key] for key in fields[action]}
            return getattr(self, action)(principal, **args)
        except (StorageBudgetError, PermissionError) as exc:
            return {"ok": False, "error": str(exc)}


class _ProviderCleanupHandle:
    """Narrow release-only capability bound to one provider and verifier."""

    __slots__ = ("_service", "_provider_id", "_verify_deleted")

    def __init__(self, service, provider_id, verify_deleted):
        self._service = service
        self._provider_id = provider_id
        self._verify_deleted = verify_deleted

    def release_current_deleted(self, resource_id, idempotency_key):
        """Recover a provider's unknown response without requiring a live user.

        Read only the exact provider/resource; ambiguity fails closed. The normal
        deletion verifier and revision CAS still run in release_deleted.
        """
        try:
            if self._service._closed:raise StorageBudgetError('storage_service_unavailable')
            _check_limits()
            resource_id=_identifier(resource_id,'resource_id')
            path,_=self._service._paths()
            with closing(sqlite3.connect(path.as_uri()+'?mode=ro',uri=True)) as db:
                if not self._service._table_exists(db,'storage_budget_reservation'):
                    raise StorageBudgetError('reservation_not_found')
                rows=db.execute('SELECT reservation_id,revision,state FROM storage_budget_reservation '
                    'WHERE provider_id=? AND resource_id=? LIMIT 2',(self._provider_id,resource_id)).fetchall()
            _check_limits()
            if not rows:raise StorageBudgetError('reservation_not_found')
            if len(rows)!=1:raise StorageBudgetError('reservation_ambiguous')
            if rows[0][2]=='released':
                if self._verify_deleted(resource_id) is not True:
                    raise StorageBudgetError('physical_deletion_unverified')
                _check_limits()
                return {'ok':True,'state':'released','revision':rows[0][1]}
            return self.release_deleted(rows[0][0],resource_id,rows[0][1],idempotency_key)
        except (StorageBudgetError,PermissionError) as exc:
            return {'ok':False,'error':str(exc)}

    def release_deleted(self, reservation_id=None, resource_id=None, expected_revision=None,
                        idempotency_key=None, *, reserve_request=None):
        try:
            return _release_deleted(
                self._service, self._provider_id, self._verify_deleted, reservation_id,
                resource_id, expected_revision, idempotency_key, reserve_request=reserve_request,
            )
        except (StorageBudgetError, PermissionError) as exc:
            return {"ok": False, "error": str(exc)}


def _recovery_reserve_identity(reserve_request, resource_id):
    if not isinstance(reserve_request, dict) or set(reserve_request) != {
        "action", "resource_id", "idempotency_key", "purpose", "size_bytes", "count", "temporary_bytes",
    }:
        raise StorageBudgetError("invalid_reserve_recovery_request")
    if reserve_request.get("action") != "reserve" or reserve_request.get("resource_id") != resource_id:
        raise StorageBudgetError("invalid_reserve_recovery_request")
    purpose = reserve_request.get("purpose")
    if not isinstance(purpose, str) or not _PURPOSE.fullmatch(purpose):
        raise StorageBudgetError("invalid_reserve_recovery_request")
    size_bytes = _int(reserve_request.get("size_bytes"), "size_bytes")
    count = _int(reserve_request.get("count"), "count")
    temporary_bytes = _int(reserve_request.get("temporary_bytes"), "temporary_bytes")
    if temporary_bytes > size_bytes:
        raise StorageBudgetError("invalid_reserve_recovery_request")
    reserve_key_hash = StorageBudgetService._key_hash(reserve_request.get("idempotency_key"))
    request_digest = _digest({"purpose": purpose, "size_bytes": size_bytes,
                              "count": count, "temporary_bytes": temporary_bytes})
    return reserve_key_hash, request_digest


def _release_deleted(service, provider_id, verify_deleted, reservation_id, resource_id,
                     expected_revision, idempotency_key, *, reserve_request=None):
    resource_id = _identifier(resource_id, "resource_id")
    idempotency_hash = StorageBudgetService._key_hash(idempotency_key)
    if reservation_id is not None:
        reservation_id = _identifier(reservation_id, "reservation_id")
        expected_revision = _int(expected_revision, "expected_revision", minimum=1)
        reserve_identity = None
    else:
        expected_revision = _int(expected_revision, "expected_revision", minimum=1)
        if expected_revision != 1:
            raise StorageBudgetError("revision_conflict")
        reserve_identity = _recovery_reserve_identity(reserve_request, resource_id)

    request_digest = _digest({
        "reservation_id": reservation_id,
        "resource_id": resource_id,
        "expected_revision": expected_revision,
        "reserve_request": reserve_identity,
    })
    db_path, _datasets_root = service._paths()
    if not db_path.is_file():
        raise StorageBudgetError("reservation_not_found")

    def read_row(db):
        if not service._table_exists(db, "storage_budget_reservation"):
            raise StorageBudgetError("reservation_not_found")
        if reservation_id is not None:
            row = db.execute(
                "SELECT * FROM storage_budget_reservation WHERE reservation_id=? AND provider_id=? "
                "AND resource_id=?",
                (reservation_id, provider_id, resource_id),
            ).fetchone()
        else:
            reserve_key_hash, original_digest = reserve_identity
            rows = db.execute(
                "SELECT * FROM storage_budget_reservation WHERE provider_id=? AND resource_id=? "
                "AND reserve_key_hash=? AND reserve_request_digest=? ORDER BY created_at DESC LIMIT 2",
                (provider_id, resource_id, reserve_key_hash, original_digest),
            ).fetchall()
            if len(rows) > 1:
                raise StorageBudgetError("reservation_ambiguous")
            row = rows[0] if rows else None
        if row is None:
            raise StorageBudgetError("reservation_not_found")

        return row

    def replay_or_validate(db,row):
        scope=(row['tenant_id'],row['account_id'],provider_id,resource_id)
        replay=StorageBudgetService._existing_operation(db,scope,'release_deleted',idempotency_hash,request_digest)
        if replay is not None:return scope,replay
        if row['revision']!=expected_revision:raise StorageBudgetError('revision_conflict')
        if row['state'] not in _ACTIVE_STATES:raise StorageBudgetError('invalid_reservation_state')
        return scope,None

    with service._write_db(db_path) as db:
        row=read_row(db);scope,replay=replay_or_validate(db,row)
        if replay is not None:return replay
        identity=(row['reservation_id'],scope)
    # The fixed provider proves terminal deletion for this resource generation.
    # No budget Python lock/main SQLite transaction is held across the callback.
    _check_limits()
    try:verified=verify_deleted(resource_id)
    except Exception as exc:raise StorageBudgetError('cleanup_verification_failed') from exc
    if verified is not True:raise StorageBudgetError('cleanup_not_verified')
    _check_limits()
    with service._write_db(db_path) as db:
        row=read_row(db);scope,replay=replay_or_validate(db,row)
        if replay is not None:return replay
        if (row['reservation_id'],scope)!=identity:raise StorageBudgetError('revision_conflict')
        revision = row["revision"] + 1
        now = datetime.now(timezone.utc).isoformat()
        updated_count = db.execute(
            "UPDATE storage_budget_reservation SET state='released',revision=?,updated_at=? "
            "WHERE reservation_id=? AND provider_id=? AND resource_id=? AND revision=? "
            "AND state IN ('reserved','committed','cleanup_pending')",
            (revision, now, row["reservation_id"], provider_id, resource_id, expected_revision),
        ).rowcount
        if updated_count != 1:
            raise StorageBudgetError("revision_conflict")
        updated = db.execute(
            "SELECT * FROM storage_budget_reservation WHERE reservation_id=?",
            (row["reservation_id"],),
        ).fetchone()
        policy = {"policy_version": f"sha256:{row['policy_digest']}",
                  "policy_digest": row["policy_digest"]}
        receipt = StorageBudgetService._receipt(updated, policy)
        StorageBudgetService._save_operation(
            db, scope, "release_deleted", idempotency_hash, request_digest,
            row["reservation_id"], receipt,
        )
        return receipt


def _bind_provider_cleanup(service, provider_id, verify_deleted):
    """Platform assembly entrypoint; never added to a Host service mapping."""
    from dsh_plugin_runtime.governance_usage import active_plugin

    if active_plugin.get() is not None:
        raise PermissionError("platform_cleanup_assembly_required")
    owner = _owner_for_platform_binding(service)
    if owner is None:
        raise StorageBudgetError("storage_service_unavailable")
    return owner.bind_provider_cleanup(provider_id, verify_deleted)
