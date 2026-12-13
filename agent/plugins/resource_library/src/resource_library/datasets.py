"""Private library datasets. Provider-owned objects and atomic publication index.

Storage policy, atomic budget, identity and sources are injected public services. User confirmation is a
trusted HTTP operation, deliberately absent from the worker invoke interface.
"""
from contextlib import closing, contextmanager
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation, Inexact, Rounded, localcontext
import base64
import csv as _csv_module
import hashlib
import json
import os
import re
from pathlib import Path
import secrets
import sqlite3
import stat
import time
import zlib
import fcntl

MAX_DATASET_ROWS = 500_000
MAX_PACKED_SOURCE_BYTES = 12 * 1024**2
MAX_PACKED_WIRE_BYTES = 1700 * 1024
# Excel's hard limits; exceeding them must fail explicitly, never truncate.
MAX_XLSX_ROWS = 1_048_576 - 1
MAX_EXCEL_CELL_CHARS = 32_767

def require_principal(principal):
    # Quota helpers stay importable by legacy file handlers without an SDK
    # runtime or platform initialization. Trusted dataset calls load the SDK.
    from dsh_plugin_runtime.host import require_principal as check
    return check(principal)


def encode(value):
    return json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False).encode('utf-8')


def digest(value):
    return hashlib.sha256(encode(value)).hexdigest()


def stamp():
    return datetime.now(timezone.utc).isoformat()


class LibraryQuotaLease:
    """Nonblocking allocation lease; consumers must wait with a deadline."""
    def __init__(self, root):
        root = Path(root)
        root.mkdir(parents=True,exist_ok=True,mode=0o700)
        if root.is_symlink():
            raise ValueError('dataset_store_unavailable')
        root.chmod(0o700)
        self.stream = (root/'quota.lock').open('a+')

    def acquire(self):
        fcntl.flock(self.stream,fcntl.LOCK_EX|fcntl.LOCK_NB)

    def close(self):
        self.stream.close()


def dataset_reservations(root, tenant, owner):
    path = Path(root)/'index.sqlite'
    count = size = 0
    if path.exists():
        if path.is_symlink():
            raise ValueError('dataset_store_unavailable')
        with closing(sqlite3.connect(path.as_uri()+'?mode=ro',uri=True)) as db:
            exists = db.execute("SELECT 1 FROM sqlite_master WHERE name='dataset_transaction'").fetchone()
            if exists:
                count,size = db.execute("SELECT COUNT(*),COALESCE(SUM(CASE WHEN state='committed' THEN bytes ELSE bytes*2 END),0) FROM dataset_transaction WHERE tenant=? AND owner=? AND bytes>0",(tenant,owner)).fetchone()
                has_templates=db.execute("SELECT 1 FROM sqlite_master WHERE name='dataset_template'").fetchone()
                if has_templates:
                    template_count,template_size=db.execute('SELECT COUNT(*),COALESCE(SUM(bytes),0) FROM dataset_template WHERE tenant=? AND owner=?',(tenant,owner)).fetchone()
                    count+=template_count;size+=template_size
    size += dataset_scan_reservations(root, tenant, owner)
    return {'count':int(count),'size_bytes':int(size)}


def dataset_temporary_reservations(root, tenant, owner):
    path=Path(root)/'index.sqlite'
    total=0
    if path.exists():
        if path.is_symlink():raise ValueError('dataset_store_unavailable')
        with closing(sqlite3.connect(path.as_uri()+'?mode=ro',uri=True)) as db:
            if db.execute("SELECT 1 FROM sqlite_master WHERE name='dataset_transaction'").fetchone():
                total += int(db.execute("SELECT COALESCE(SUM(bytes),0) FROM dataset_transaction WHERE tenant=? AND owner=? AND state!='committed' AND bytes>0",(tenant,owner)).fetchone()[0])
    return total + dataset_scan_reservations(root, tenant, owner) + dataset_asset_reservations(root, tenant, owner)


def dataset_scan_reservations(root, tenant, owner):
    """Temporary snapshots count against both temporary and overall library bytes."""
    root = Path(root).resolve()
    grants = root / 'calculation-grants'
    if grants.is_symlink() or (grants.exists() and grants.resolve().parent != root):
        raise ValueError('dataset_store_unavailable')
    path = grants / 'index.sqlite'
    if not path.exists():
        return 0
    if path.is_symlink():
        raise ValueError('dataset_store_unavailable')
    try:
        with closing(sqlite3.connect(path.as_uri() + '?mode=ro', uri=True)) as db:
            if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='scan_grant'").fetchone():
                return 0
            columns = {row[1] for row in db.execute('PRAGMA table_info(scan_grant)')}
            if not {'tenant', 'owner', 'state', 'reserved_bytes'}.issubset(columns):
                raise ValueError('dataset_store_unavailable')
            value = db.execute("SELECT COALESCE(SUM(reserved_bytes),0) FROM scan_grant "
                               "WHERE tenant=? AND owner=? AND state IN ('preparing','open','cleanup_pending')",
                               (tenant, owner)).fetchone()[0]
            return int(value or 0)
    except sqlite3.Error:
        raise ValueError('dataset_store_unavailable') from None


def dataset_asset_reservations(root, tenant, owner):
    """Staged public assets remain in the shared temporary-byte budget."""
    root = Path(root).resolve()
    managed = root / 'managed-assets'
    if managed.is_symlink() or (managed.exists() and managed.resolve().parent != root):
        raise ValueError('dataset_store_unavailable')
    path = managed / 'index.sqlite'
    if not path.exists():
        return 0
    if path.is_symlink():
        raise ValueError('dataset_store_unavailable')
    try:
        with closing(sqlite3.connect(path.as_uri() + '?mode=ro', uri=True)) as db:
            if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='asset_transaction'").fetchone():
                return 0
            columns = {row[1] for row in db.execute('PRAGMA table_info(asset_transaction)')}
            if not {'tenant', 'owner', 'state', 'expected_size'}.issubset(columns):
                raise ValueError('dataset_store_unavailable')
            value = db.execute("SELECT COALESCE(SUM(expected_size),0) FROM asset_transaction "
                               "WHERE tenant=? AND owner=? AND state IN ('uploading','sealed','committing','cleanup_pending')",
                               (tenant, owner)).fetchone()[0]
            return int(value or 0)
    except sqlite3.Error:
        raise ValueError('dataset_store_unavailable') from None


class _DiskTransaction:
    """Include filesystem compensation inside the DB commit boundary."""
    def __init__(self, db):
        self.db = db
        self.undo = []
        self.before_commit = []
        self.after_commit = []
        self.new_resources = []

    def execute(self, *args):
        return self.db.execute(*args)

    def rollback_files(self):
        for action in reversed(self.undo):
            action()


def managed_file_writer(writer):
    """Use the plugin's injected managed byte transaction, never a private store."""
    if not callable(writer):
        raise ValueError('managed_writer_required')
    def write(name, data, principal):
        return writer(name, data, require_principal(principal))
    return write


class _BudgetDenied(ValueError):
    """Explicit provider rejection; unknown responses remain pending."""


class DatasetService:
    supports_cancellation = True

    def __init__(self, db_path, root, sources, write_file=None, *, storage_budget=None, directory=None, folder_validator=None, export_writer=None, export_file_status=None):
        self.db_path = Path(db_path).resolve()
        self.root = Path(root).resolve()
        self.sources = sources
        self.write_file = write_file
        self.export_writer = export_writer
        self.export_stream_writer = None
        self.export_file_status = export_file_status
        self.storage_budget = storage_budget
        self.directory = directory
        self.folder_validator=folder_validator
        self._page_indexes = {}
        # Running whole-file hashers, reused only while the on-disk fingerprint
        # (inode/size/mtime_ns) matches what the hasher already consumed.
        self._hashers = {}

    def _destination(self,folder_id,principal):
        if folder_id is None:return
        if not isinstance(folder_id,str) or not folder_id or self.folder_validator is None:raise ValueError('folder_not_found')
        folder=self.folder_validator(principal,folder_id)
        if not isinstance(folder,dict) or folder.get('owner_account_id')!=principal.account_id or folder.get('tenant')!=principal.tenant_id:
            raise ValueError('folder_not_found')

    @contextmanager
    def _db(self, cancel=None, deadline=None, *, commit_read=True, check_after_yield=True):
        self.root.mkdir(parents=True,exist_ok=True)
        lease = LibraryQuotaLease(self.root)
        lock_deadline = time.monotonic()+15
        try:
            while True:
                self._check(cancel,deadline)
                try:
                    lease.acquire()
                    break
                except BlockingIOError:
                    if time.monotonic()>=lock_deadline:
                        raise ValueError('library_busy')
                    time.sleep(.025)
        except BaseException:
            lease.close()
            raise
        db = None
        committed = False
        try:
            index = self.root/'index.sqlite'
            try:
                fd = os.open(index,os.O_RDWR|os.O_CREAT|getattr(os,'O_NOFOLLOW',0),0o600)
                try:
                    os.fchmod(fd,0o600)
                finally:
                    os.close(fd)
            except OSError:
                raise ValueError('dataset_store_unavailable') from None
            db = sqlite3.connect(index,timeout=15)
            db.row_factory = sqlite3.Row
            db.execute('PRAGMA secure_delete=ON')
            db.execute('BEGIN IMMEDIATE')
            db.execute('''CREATE TABLE IF NOT EXISTS dataset_transaction(
              id TEXT PRIMARY KEY,tenant TEXT NOT NULL,owner TEXT NOT NULL,idem TEXT NOT NULL,
              request_digest TEXT NOT NULL,digest TEXT NOT NULL,source_ref TEXT NOT NULL,source_hash TEXT NOT NULL,
              state TEXT NOT NULL,body TEXT NOT NULL,bytes INTEGER NOT NULL,row_count INTEGER NOT NULL,
              config_digest TEXT NOT NULL,created_at TEXT NOT NULL,confirmation_hash TEXT,
              confirmation_at TEXT,expires_at TEXT,dataset_id TEXT,
              UNIQUE(tenant,owner,idem))''')
            db.execute('''CREATE TABLE IF NOT EXISTS dataset_batch(
              tx TEXT NOT NULL,idx INTEGER NOT NULL,hash TEXT NOT NULL,
              PRIMARY KEY(tx,idx))''')
            db.execute('CREATE TABLE IF NOT EXISTS dataset_bytes(tx TEXT PRIMARY KEY,length INTEGER NOT NULL,hash TEXT NOT NULL)')
            db.execute('''CREATE TABLE IF NOT EXISTS dataset_export(
              export_key TEXT PRIMARY KEY,tx TEXT NOT NULL,version TEXT NOT NULL,format TEXT NOT NULL,
              default_name INTEGER NOT NULL,attempt INTEGER NOT NULL,state TEXT NOT NULL,receipt TEXT)''')
            db.execute('''CREATE TABLE IF NOT EXISTS dataset_template(
              id TEXT PRIMARY KEY,tenant TEXT NOT NULL,owner TEXT NOT NULL,idem TEXT NOT NULL,
              name TEXT NOT NULL,body TEXT NOT NULL,version TEXT NOT NULL,bytes INTEGER NOT NULL,created_at TEXT NOT NULL,
              UNIQUE(tenant,owner,idem))''')
            db.execute('''CREATE TABLE IF NOT EXISTS dataset_template_deleted(
              id TEXT PRIMARY KEY,tenant TEXT NOT NULL,owner TEXT NOT NULL,version TEXT NOT NULL)''')
            db.execute('CREATE TABLE IF NOT EXISTS dataset_viewer(dataset_id TEXT NOT NULL,tenant TEXT NOT NULL,owner TEXT NOT NULL,recipient TEXT NOT NULL,version TEXT NOT NULL,PRIMARY KEY(dataset_id,recipient))')
            db.execute('CREATE TABLE IF NOT EXISTS dataset_maintenance(key TEXT PRIMARY KEY,value TEXT NOT NULL)')
            transaction = _DiskTransaction(db)
            yield transaction
            for check in transaction.before_commit:
                check()
            if check_after_yield:
                self._check(cancel,deadline)
            if commit_read or db.total_changes:
                db.commit()
                committed = True
                for action in transaction.after_commit:
                    action()
            else:
                db.rollback()
        except BaseException:
            if db is not None:
                db.rollback()
            if not committed and 'transaction' in locals():
                for resource in transaction.new_resources:
                    with self._budget_db() as journal:
                        journal.execute("UPDATE allocation SET termination='failed' WHERE resource_id=?",(resource,))
                transaction.rollback_files()
            raise
        finally:
            if db is not None:
                db.close()
            lease.close()

    def _budget_request(self, payload, principal):
        if self.storage_budget is None:raise ValueError('storage_budget_unavailable')
        result=self.storage_budget.request(payload,require_principal(principal))
        if isinstance(result,dict) and result.get('ok') is False and isinstance(result.get('error'),str):
            raise _BudgetDenied(result['error'])
        if not isinstance(result,dict) or result.get('ok') is not True:
            raise ValueError('invalid_budget_receipt')
        if payload.get('action') not in ('policy','usage'):
            required={'reservation_id','provider_id','resource_id','purpose','state','revision','size_bytes','count','temporary_bytes','policy_version','policy_digest'}
            if not required.issubset(result) or result['resource_id']!=payload['resource_id'] or type(result['revision']) is not int or result['revision']<1 or not isinstance(result['reservation_id'],str) or not result['reservation_id'] or result['state'] not in ('reserved','committed','cleanup_pending','released'):
                raise ValueError('invalid_budget_receipt')
            if any(type(result[k]) is not int or result[k]<0 for k in ('size_bytes','count','temporary_bytes')) or result['temporary_bytes']>result['size_bytes'] or not isinstance(result['provider_id'],str) or not result['provider_id']:
                raise ValueError('invalid_budget_receipt')
        return result

    def _configuration(self, principal):
        if self.storage_budget is None:
            raise ValueError('storage_budget_unavailable')
        reply = self._budget_request({'action':'policy'},principal)
        cfg = reply.get('policy')
        fields = ('count_limit','size_limit_bytes','dataset_retention_days','dataset_temp_limit_bytes')
        if not isinstance(cfg,dict) or any(k not in cfg for k in fields):
            raise ValueError('configuration_required')
        # Existing storage control uses explicit null for an unlimited library
        # limit. Missing fields are invalid; dataset lifetime/temp stay bounded.
        for key in ('count_limit','size_limit_bytes'):
            if cfg[key] is not None and (type(cfg[key]) is not int or cfg[key] <= 0):
                raise ValueError('configuration_required')
        if any(type(cfg[k]) is not int or cfg[k] <= 0 for k in ('dataset_retention_days','dataset_temp_limit_bytes')):
            raise ValueError('configuration_required')
        if not 1 <= cfg['dataset_retention_days'] <= 3650:
            raise ValueError('configuration_required')
        return {k:cfg[k] for k in fields}

    @contextmanager
    def _budget_db(self):
        self.root.mkdir(parents=True,exist_ok=True)
        self.root.chmod(0o700)
        path=self.root/'budget.sqlite'
        if path.is_symlink():raise ValueError('dataset_store_unavailable')
        fd=os.open(path,os.O_RDWR|os.O_CREAT|getattr(os,'O_NOFOLLOW',0),0o600)
        try:os.fchmod(fd,0o600)
        finally:os.close(fd)
        with closing(sqlite3.connect(path,timeout=15)) as db:
            db.row_factory=sqlite3.Row
            db.execute('CREATE TABLE IF NOT EXISTS allocation(resource_id TEXT PRIMARY KEY,tenant TEXT NOT NULL,owner TEXT NOT NULL,purpose TEXT NOT NULL,receipt TEXT NOT NULL)')
            columns={r[1] for r in db.execute('PRAGMA table_info(allocation)')}
            # Idempotent migration: two threads may both observe the column missing
            # and race to add it; the loser's ALTER then fails harmlessly.
            for column in ('pending_request','termination'):
                if column in columns:continue
                try:db.execute(f"ALTER TABLE allocation ADD COLUMN {column} TEXT NOT NULL DEFAULT ''")
                except sqlite3.OperationalError as exc:
                    if 'duplicate column name' not in str(exc):raise
            yield db
            db.commit()

    def _budget_update(self, principal, resource_id, purpose, size_bytes, count, temporary_bytes, *, formal=False):
        """Durable provider journal; a failed data transaction stays conservatively charged."""
        require_principal(principal)
        if self.storage_budget is None:raise ValueError('storage_budget_unavailable')
        with self._budget_db() as db:
            old=db.execute('SELECT * FROM allocation WHERE resource_id=? AND tenant=? AND owner=?',(resource_id,principal.tenant_id,principal.account_id)).fetchone()
            receipt=(json.loads(old['receipt']) or None) if old else None
            if old and old['pending_request']:
                pending=json.loads(old['pending_request'])
                if pending.get('action')=='maintenance_release':raise ValueError('cleanup_in_progress')
                try:receipt=self._budget_request(pending,principal)
                except _BudgetDenied:
                    db.execute("UPDATE allocation SET pending_request='' WHERE resource_id=?",(resource_id,));db.commit()
                    raise
                db.execute("UPDATE allocation SET receipt=?,pending_request='' WHERE resource_id=?",(encode(receipt).decode(),resource_id));db.commit()
            action='resize' if receipt else 'reserve'
            payload={'action':action,'resource_id':resource_id,'idempotency_key':digest({'resource':resource_id,'action':action,'prior':receipt['revision'] if receipt else 0,'size':size_bytes,'count':count,'temporary':temporary_bytes}), 'size_bytes':size_bytes,'count':count,'temporary_bytes':temporary_bytes}
            if receipt:payload['expected_revision']=receipt['revision']
            else:payload['purpose']=purpose
            if receipt and receipt['state']!='released' and (receipt['size_bytes'],receipt['count'],receipt['temporary_bytes'])==(size_bytes,count,temporary_bytes):
                updated=receipt
            else:
                db.execute('INSERT INTO allocation(resource_id,tenant,owner,purpose,receipt,pending_request) VALUES(?,?,?,?,?,?) ON CONFLICT(resource_id) DO UPDATE SET receipt=excluded.receipt,pending_request=excluded.pending_request',(resource_id,principal.tenant_id,principal.account_id,purpose,encode(receipt or {}).decode(),encode(payload).decode()))
                db.commit()
                try:updated=self._budget_request(payload,principal)
                except _BudgetDenied:
                    db.execute("UPDATE allocation SET pending_request='' WHERE resource_id=?",(resource_id,));db.commit()
                    raise
            db.execute("INSERT INTO allocation(resource_id,tenant,owner,purpose,receipt,pending_request) VALUES(?,?,?,?,?,'') ON CONFLICT(resource_id) DO UPDATE SET receipt=excluded.receipt,pending_request='' ",(resource_id,principal.tenant_id,principal.account_id,purpose,encode(updated).decode()))
        if formal and updated['state']!='committed':
            self._budget_transition(principal,resource_id,'commit')
        return updated

    def _budget_transition(self, principal, resource_id, action):
        require_principal(principal)
        with self._budget_db() as db:
            row=db.execute('SELECT * FROM allocation WHERE resource_id=? AND tenant=? AND owner=?',(resource_id,principal.tenant_id,principal.account_id)).fetchone()
            if row is None:return
            receipt=json.loads(row['receipt'])
            if row['pending_request']:
                pending=json.loads(row['pending_request'])
                if pending.get('action')=='maintenance_release':raise ValueError('cleanup_in_progress')
                try:receipt=self._budget_request(pending,principal)
                except _BudgetDenied:
                    db.execute("UPDATE allocation SET pending_request='' WHERE resource_id=?",(resource_id,));db.commit()
                    raise
                db.execute("UPDATE allocation SET receipt=?,pending_request='' WHERE resource_id=?",(encode(receipt).decode(),resource_id));db.commit()
            if not receipt:return
            if (action=='release' and receipt['state']=='released') or (action=='cleanup_pending' and receipt['state']=='cleanup_pending'):return
            request={'action':action,'resource_id':resource_id,'idempotency_key':digest({'resource':resource_id,'action':action,'revision':receipt['revision']}),'expected_revision':receipt['revision']}
            db.execute('UPDATE allocation SET pending_request=? WHERE resource_id=?',(encode(request).decode(),resource_id));db.commit()
            try:result=self._budget_request(request,principal)
            except _BudgetDenied:
                db.execute("UPDATE allocation SET pending_request='' WHERE resource_id=?",(resource_id,));db.commit()
                raise
            db.execute("UPDATE allocation SET receipt=?,pending_request='' WHERE resource_id=?",(encode(result).decode(),resource_id))

    def _reconcile_budget(self, principal):
        """Retry physical orphan cleanup and conservative transaction-charge reconciliation."""
        with self._budget_db() as journal:
            allocations=journal.execute('SELECT * FROM allocation WHERE tenant=? AND owner=?',(principal.tenant_id,principal.account_id)).fetchall()
        with self._db(commit_read=False) as db:
            rows={row['id']:dict(row) for row in db.execute('SELECT * FROM dataset_transaction WHERE tenant=? AND owner=?',(principal.tenant_id,principal.account_id))}
            templates={row['id']:dict(row) for row in db.execute('SELECT id,bytes FROM dataset_template WHERE tenant=? AND owner=?',(principal.tenant_id,principal.account_id))}
            deleted_templates={row['id'] for row in db.execute('SELECT id FROM dataset_template_deleted WHERE tenant=? AND owner=?',(principal.tenant_id,principal.account_id))}
        for allocation in allocations:
            if allocation['purpose'] not in ('dataset','dataset-template'):continue
            resource=allocation['resource_id'];receipt=json.loads(allocation['receipt'])
            if allocation['pending_request'] and json.loads(allocation['pending_request']).get('action')!='maintenance_release':
                try:receipt=self._budget_request(json.loads(allocation['pending_request']),principal)
                except ValueError:continue
                with self._budget_db() as journal:
                    journal.execute("UPDATE allocation SET receipt=?,pending_request='' WHERE resource_id=?",(encode(receipt).decode(),resource))
            if not receipt:continue
            if receipt['state']=='released' or allocation['purpose']=='dataset-scan':continue
            row=rows.get(resource)
            if resource in templates:
                self._budget_update(principal,resource,'dataset-template',templates[resource]['bytes'],1,0,formal=True)
                continue
            if row is None:
                if allocation['purpose']=='dataset-template' and resource in deleted_templates:
                    self._budget_transition(principal,resource,'release')
                    continue
                if allocation['termination']!='failed':continue
                if allocation['purpose']=='dataset-template':
                    self._budget_transition(principal,resource,'release')
                    continue
                try:self._remove_owned_object(resource);self._remove_owned_object(resource,final=True)
                except (OSError,ValueError):
                    self._budget_transition(principal,resource,'cleanup_pending')
                    continue
                self._budget_transition(principal,resource,'release')
            elif row['bytes']>0 and row['state'] in ('building','prepared','committed'):
                formal=row['state']=='committed'
                self._budget_update(principal,resource,'dataset',row['bytes'] if formal else row['bytes']*2,1,0 if formal else row['bytes'],formal=formal)
            elif row['bytes']==0 and row['state'] in ('cancelled','expired'):
                try:self._remove_owned_object(resource);self._remove_owned_object(resource,final=True)
                except (OSError,ValueError):
                    self._budget_transition(principal,resource,'cleanup_pending')
                    continue
                self._budget_transition(principal,resource,'release')

    def _owned(self, db, ref, principal, asset=False):
        if not isinstance(ref,str) or not ref or len(ref)>100:
            raise ValueError('dataset_not_found')
        field = 'dataset_id' if asset else 'id'
        row = db.execute(f'SELECT * FROM dataset_transaction WHERE {field}=? AND tenant=? AND owner=?',
                         (ref,principal.tenant_id,principal.account_id)).fetchone()
        if row is None:
            raise ValueError('dataset_not_found')
        return row

    def _source(self, source_ref, source_hash, principal, *, row=None, db=None,
                cancel_event=None, deadline=None, expected_version=None):
        """One trusted source contract for original files and independent copies.

        Snapshot descriptions borrow the current transaction or a read-only
        connection. Never re-enter the quota flock or recurse into evidence.
        """
        require_principal(principal)
        self._check(cancel_event, deadline)
        if isinstance(source_ref,dict) and source_ref.get('kind')=='source_set':
            if (set(source_ref)!={'kind','schema_version','sources'} or source_ref['schema_version']!=1
                    or not isinstance(source_ref['sources'],list) or not 2<=len(source_ref['sources'])<=64
                    or digest(source_ref)!=source_hash):
                raise ValueError('source_changed')
            members = source_ref['sources']
            describe_many = getattr(self.sources, 'describe_many', None)
            if callable(describe_many):
                infos = describe_many([
                    {'source_ref': member['source_ref'], 'expected_source_sha256': member['source_sha256'],
                     'expected_version': member['source_version']} for member in members
                ], principal, cancel_event=cancel_event, deadline=deadline)
            else:
                infos = [self._source(member['source_ref'], member['source_sha256'], principal,
                         cancel_event=cancel_event, deadline=deadline, expected_version=member['source_version'])
                         for member in members]
            for member, info in zip(members, infos, strict=True):
                if int(re.search(r'([0-9]+)$',member['range']).group(1))>1048576 and info.get('tabular_format')!='csv':
                    raise ValueError('invalid_source_manifest')
            return {'name':'组合数据','source_ref':source_ref,'source_sha256':source_hash,'version':source_hash,
                    'expires_at':None}
        if isinstance(source_ref, dict) and source_ref.get('kind') == 'library_dataset_snapshot':
            if set(source_ref) != {'kind','dataset_id','version'}:
                raise ValueError('invalid_source_ref')
            if db is None:
                index=self.root/'index.sqlite'
                if index.is_symlink():raise ValueError('dataset_store_unavailable')
                with closing(sqlite3.connect(index.as_uri()+'?mode=ro',uri=True)) as connection:
                    connection.row_factory=sqlite3.Row
                    return self._source(source_ref,source_hash,principal,row=row,db=connection,
                                        cancel_event=cancel_event,deadline=deadline,expected_version=expected_version)
            current=self._owned(db,source_ref['dataset_id'],principal,asset=True)
            return self._describe_snapshot_row(current,source_ref,source_hash,principal,db,
                cancel_event=cancel_event,deadline=deadline,expected_version=expected_version)
        request={'action':'describe','source_ref':source_ref,'expected_source_sha256':source_hash}
        if expected_version is not None:request['expected_version']=expected_version
        if cancel_event is None and deadline is None:
            return self.sources.invoke(request,principal)
        return self.sources.invoke(request,principal,cancel_event=cancel_event,deadline=deadline)

    def _describe_snapshot_row(self, current, source_ref, source_hash, principal, db, *,
                               cancel_event=None, deadline=None, expected_version=None):
        """Validate an internally authorized snapshot row; never resolves arbitrary owners."""
        require_principal(principal)
        self._check(cancel_event,deadline)
        if set(source_ref)!={'kind','dataset_id','version'} or source_ref.get('kind')!='library_dataset_snapshot':
            raise ValueError('invalid_source_ref')
        if (current['tenant']!=principal.tenant_id or current['dataset_id']!=source_ref['dataset_id'] or current['state']!='committed' or not current['expires_at'] or current['expires_at']<=stamp()
                or current['digest']!=source_ref['version'] or json.loads(current['source_ref'])!=source_ref
                or current['source_hash']!=source_hash or (expected_version is not None and expected_version!=current['digest'])):
            raise ValueError('source_changed')
        if not self._active_account(current['owner'],principal):raise ValueError('dataset_not_found')
        evidence=db.execute('SELECT length,hash FROM dataset_bytes WHERE tx=?',(current['id'],)).fetchone()
        if evidence is None or evidence['hash']!=source_hash:raise ValueError('dataset_content_changed')
        body=json.loads(current['body'])
        try:
            audit=db.execute('SELECT origin_version,content_sha256 FROM dataset_copy_audit WHERE copy_id=? AND tenant=? AND owner=?',
                (current['id'],current['tenant'],current['owner'])).fetchone()
        except sqlite3.Error:raise ValueError('dataset_content_changed') from None
        if (audit is None or audit['content_sha256']!=source_hash or digest({'copy_id':current['id'],
                'content_sha256':source_hash,'schema_digest':digest(body['schema']),
                'origin_version':audit['origin_version']})!=current['digest']):
            raise ValueError('dataset_content_changed')
        path=self._path(current['id'],final=True)
        fd=os.open(path,os.O_RDONLY|getattr(os,'O_NOFOLLOW',0));length=count=0;hasher=hashlib.sha256()
        try:
            with os.fdopen(fd,'rb') as stream:
                before=os.fstat(stream.fileno())
                if not stat.S_ISREG(before.st_mode) or before.st_nlink!=1:raise ValueError('dataset_content_changed')
                while True:
                    self._check(cancel_event,deadline)
                    line=stream.readline(1024*1024+1)
                    if not line:break
                    if len(line)>1024*1024 or not line.endswith(b'\n'):raise ValueError('dataset_content_changed')
                    self._rows([json.loads(line)],body['schema'])
                    length+=len(line);count+=1;hasher.update(line)
                    if count>MAX_DATASET_ROWS:raise ValueError('dataset_content_changed')
                after=os.fstat(stream.fileno());current_stat=os.stat(path,follow_symlinks=False)
                identity=lambda value:(value.st_dev,value.st_ino,value.st_size,value.st_mtime_ns,value.st_ctime_ns)
                if identity(before)!=identity(after) or identity(after)!=identity(current_stat):raise ValueError('dataset_content_changed')
        except OSError:
            raise ValueError('dataset_content_changed') from None
        if length!=evidence['length'] or count!=current['row_count'] or hasher.hexdigest()!=evidence['hash']:
            raise ValueError('dataset_content_changed')
        return {'source_ref':source_ref,'source_sha256':source_hash,'version':current['digest'],
                'name':body['save_plan']['name'],'size':length,'lifecycle':'temporary','expires_at':current['expires_at']}

    def _validate_copy_source(self, row, principal, db, cancel=None, deadline=None):
        ref=json.loads(row['source_ref'])
        if ref.get('kind')=='library_dataset_snapshot':
            return self._source(ref,row['source_hash'],principal,row=row,db=db,cancel_event=cancel,deadline=deadline)

    @staticmethod
    def _manifest(sources, schema):
        fields={'source_id','source_ref','source_sha256','source_version','sheet','range','record_count','row_spans'}
        if not isinstance(sources,list) or not 2<=len(sources)<=64:
            raise ValueError('invalid_source_manifest')
        if len(encode(sources))>65536:raise ValueError('invalid_source_manifest')
        ids=set();refs=set();segments=0;total=0
        columns=[c.get('source_column') for c in schema]
        def col_number(value):
            n=0
            for letter in value:n=n*26+ord(letter)-64
            return n
        if any(not isinstance(c,str) or not re.fullmatch(r'[A-Z]{1,3}',c) or col_number(c)>16384 for c in columns) or len(set(columns))!=len(columns):
            raise ValueError('invalid_dataset_schema')
        for item in sources:
            if not isinstance(item,dict) or set(item)!=fields:raise ValueError('invalid_source_manifest')
            sid=item['source_id'];ref=item['source_ref'];sha=item['source_sha256'];version=item['source_version']
            if not isinstance(sid,str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,64}',sid) or sid in ids:
                raise ValueError('invalid_source_manifest')
            if (not isinstance(ref,dict) or set(ref)!={'kind','fid'} or ref['kind']!='library_file'
                    or not isinstance(ref['fid'],str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,100}',ref['fid']) or ref['fid'] in refs):
                raise ValueError('invalid_source_manifest')
            if not isinstance(sha,str) or not re.fullmatch(r'[0-9a-f]{64}',sha):raise ValueError('invalid_source_manifest')
            if not ((type(version) is int) or (isinstance(version,str) and version)):raise ValueError('invalid_source_manifest')
            if not isinstance(item['sheet'],str) or not item['sheet'].strip() or len(item['sheet'])>255:raise ValueError('invalid_source_manifest')
            area=re.fullmatch(r'([A-Z]{1,3})([1-9][0-9]*):([A-Z]{1,3})([1-9][0-9]*)',item['range']) if isinstance(item['range'],str) else None
            if area is None:raise ValueError('invalid_source_manifest')
            left,start,right,end=area.groups();start=int(start);end=int(end)
            if not 1<=start<=end<=2**53-1 or not col_number(left)<=col_number(right)<=16384 or any(not col_number(left)<=col_number(c)<=col_number(right) for c in columns):raise ValueError('invalid_source_manifest')
            spans=item['row_spans'];count=item['record_count']
            if type(count) is not int or count<0 or not isinstance(spans,list):raise ValueError('invalid_source_manifest')
            previous=0;actual=0
            for span in spans:
                if not isinstance(span,list) or len(span)!=2 or any(type(n) is not int for n in span):raise ValueError('invalid_source_manifest')
                lo,hi=span
                if not start<=lo<=hi<=end or (previous and lo<=previous+1):raise ValueError('invalid_source_manifest')
                previous=hi;actual+=hi-lo+1
            if actual!=count:raise ValueError('invalid_source_manifest')
            total+=count;segments+=len(spans);ids.add(sid);refs.add(ref['fid'])
        manifest={'kind':'source_set','schema_version':1,'sources':sources}
        if total>MAX_DATASET_ROWS or segments>4096 or len(encode(manifest))>65536:raise ValueError('invalid_source_manifest')
        return manifest,total


    @staticmethod
    def _source_metadata(row):
        ref=json.loads(row['source_ref'])
        if ref.get('kind')=='source_set':
            return {'source_kind':'source_set','source_manifest':ref,'source_sha256':row['source_hash'],'source_version':row['source_hash']}
        return {}


    @staticmethod
    def _check_source_rows(member, offset, columns, rows):
        # An append sub-batch belongs to one member. Walk its spans once and keep
        # checking every supplied coordinate, including gaps and non-A columns.
        if offset < 0 or offset + len(rows) > member['record_count']:
            raise ValueError('invalid_dataset_source_mapping')
        checked = 0
        for first, last in member['row_spans']:
            span = last - first + 1
            if offset >= span:
                offset -= span
                continue
            take = min(span - offset, len(rows) - checked)
            for actual in range(first + offset, first + offset + take):
                source = rows[checked].get('__source')
                number = str(actual)
                expected = {'source_id':member['source_id'], 'sheet':member['sheet'], 'row':actual,
                            'cells':[col + number for col in columns]}
                if not isinstance(source,dict) or type(source.get('row')) is not int or source != expected:
                    raise ValueError('invalid_dataset_source_mapping')
                checked += 1
            if checked == len(rows):
                return
            offset = 0
        if checked != len(rows):
            raise ValueError('invalid_dataset_source_mapping')

    def _path(self, tx, final=False):
        # All names originate from internal token_hex, never a public filename.
        folder = self.root/('objects' if final else 'staging')
        folder.mkdir(parents=True,exist_ok=True)
        if folder.is_symlink() or folder.resolve().parent != self.root:
            raise ValueError('dataset_store_unavailable')
        return folder/(tx+'.jsonl')

    def _check(self, cancel_event, deadline):
        if cancel_event is not None and cancel_event.is_set():
            raise ValueError('request_cancelled')
        if deadline is not None and time.monotonic()>=deadline:
            raise ValueError('request_timeout')

    def _rows(self, rows, schema):
        if not isinstance(rows,list) or len(rows)>100000:
            raise ValueError('invalid_dataset_rows')
        types = {(c.get('key') or c.get('name')):c.get('type') for c in schema}
        keys = set(types)
        if any(c.get('type') not in ('exact_string','text','decimal') for c in schema):
            raise ValueError('invalid_dataset_schema')
        for row in rows:
            if not isinstance(row,dict) or set(row)-keys-{'__source'}:
                raise ValueError('invalid_dataset_rows')
            for key,value in row.items():
                if key=='__source':
                    if not isinstance(value,dict):
                        raise ValueError('invalid_dataset_rows')
                elif value is not None and (not isinstance(value,str) or len(value)>32767):
                    raise ValueError('invalid_dataset_rows')
                elif value is not None and types[key]=='decimal':
                    try:
                        valid = Decimal(value).is_finite()
                    except InvalidOperation:
                        valid = False
                    if not valid:
                        raise ValueError('invalid_dataset_rows')
        return b''.join(encode(row)+b'\n' for row in rows)

    def _write(self, path, data, append=False):
        flags = os.O_WRONLY|os.O_CREAT|getattr(os,'O_NOFOLLOW',0)|(os.O_APPEND if append else os.O_EXCL)
        fd = os.open(path, flags, 0o600)
        with os.fdopen(fd,'ab' if append else 'wb') as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())

    def _fingerprint(self, path):
        return self._file_fingerprint(os.stat(path,follow_symlinks=False))

    @staticmethod
    def _file_fingerprint(status):
        if not stat.S_ISREG(status.st_mode) or status.st_nlink!=1:
            raise ValueError('dataset_store_unavailable')
        return (status.st_dev,status.st_ino,status.st_size,status.st_mtime_ns,status.st_ctime_ns)

    def _prefix_state(self, row, path, cancel, deadline):
        """Return (length, hasher) describing the bytes currently on disk.

        The running hasher for this transaction is reused only when the file
        fingerprint still matches what the hasher already consumed. Any change
        (including a same-length overwrite) forces a full re-read so tampering is
        rejected before new bytes are blessed.
        """
        self._check(cancel,deadline)
        fingerprint=self._fingerprint(path)
        cached=self._hashers.get(row['id'])
        if cached is not None and cached['fingerprint']==fingerprint:
            return cached['length'],cached['hasher']
        fd=os.open(path,os.O_RDONLY|getattr(os,'O_NOFOLLOW',0))
        hasher=hashlib.sha256();length=0
        with os.fdopen(fd,'rb') as stream:
            while True:
                self._check(cancel,deadline)
                block=stream.read(1024*1024)
                if not block:break
                hasher.update(block);length+=len(block)
            if self._file_fingerprint(os.fstat(stream.fileno()))!=fingerprint:
                raise ValueError('dataset_content_changed')
        if length!=fingerprint[2] or self._fingerprint(path)!=fingerprint:
            raise ValueError('dataset_content_changed')
        self._hashers[row['id']]={'fingerprint':fingerprint,'length':length,'hasher':hasher}
        return length,hasher

    def _append_evidence_hash(self, row, path, prefix, appended, cancel, deadline):
        """Extend a prefix hash captured *before* the write with the appended bytes.

        ``prefix`` is (length, hasher) describing the file as it was before this
        batch was written. The result is the true whole-file SHA; the running
        hasher is kept so the next batch can extend it instead of re-reading.
        """
        prefix_length,before=prefix
        fingerprint=self._fingerprint(path)
        size=fingerprint[2]
        if size!=prefix_length+len(appended):
            raise ValueError('dataset_content_changed')
        running=before.copy();running.update(appended)
        self._check(cancel,deadline)
        self._hashers[row['id']]={'fingerprint':fingerprint,'length':size,'hasher':running}
        return size,running.hexdigest()

    def _full_evidence_hash(self, row, path, cancel, deadline):
        """Recompute the whole-file SHA from scratch and adopt it as the prefix state."""
        self._hashers.pop(row['id'],None)
        length,hasher=self._prefix_state(row,path,cancel,deadline)
        return length,hasher.hexdigest()

    @staticmethod
    def _prepared_expiry(row):
        days=json.loads(row['body']).get('save_plan',{}).get('retention_days')
        if type(days) is not int or not 1<=days<=3650:
            raise ValueError('configuration_required')
        return datetime.fromisoformat(row['created_at'])+timedelta(days=days)

    def _result(self, row):
        body = json.loads(row['body'])
        progress = ({'next_offset':row['row_count'],'total_rows':body['summary']['row_count'],
                     'schema_revision_of':{k:body['plan']['schema_revision_of'][k] for k in ('dataset_ref','digest')}}
                    if 'schema_revision_of' in body.get('plan',{}) else {})
        prepared=({'source_sha256':row['source_hash']} if row['state']=='prepared' else {})
        expires=self._prepared_expiry(row).isoformat() if row['state']=='prepared' else row['expires_at']
        source=self._source_metadata(row)
        capabilities={'append_batch_sets':1, 'append_packed_sources':1} if source and row['state']=='building' and not progress else {}
        return {**progress,**source,**prepared,**capabilities,'transaction_ref':row['id'],'digest':row['digest'],'state':row['state'],
                'summary':body.get('summary',{}),'row_count':row['row_count'],
                'save_plan':{} if row['state'] in ('cancelled','expired') else {**body.get('save_plan',{}),'estimated_bytes':row['bytes']},
                'cleanup_pending':row['state'] in ('cancelled','expired') and row['bytes']>0,
                'reserved_bytes':row['bytes'] if row['state']=='committed' else row['bytes']*2,
                'dataset_ref':row['dataset_id'],'expires_at':expires,'created_at':row['created_at'],
                'folder_id':body.get('save_plan',{}).get('folder_id')}

    def verify_evidence(self, reference, principal, *, expected_parameters=None, mode="sealed_dataset", cancel_event=None, deadline=None):
        """Host-only proof of this sealed dataset; never confirmation or workbook completeness."""
        require_principal(principal)
        self._check(cancel_event,deadline)
        if mode not in ('sealed_dataset','dataset_page'):raise ValueError('evidence_mode_unavailable')
        if not isinstance(reference,dict): raise ValueError('invalid_evidence_reference')
        with self._db(cancel_event,deadline,commit_read=False) as db:
            row=self._owned(db,reference.get('transaction_ref') or reference.get('dataset_ref'),principal,
                            asset=not reference.get('transaction_ref'))
            if row['state'] not in ('prepared','committed'):raise ValueError('evidence_state_unavailable')
            body=json.loads(row['body']); summary=body['summary']
            if expected_parameters:
                if 'dataset_ref' in expected_parameters and expected_parameters['dataset_ref']!=row['dataset_id']:
                    raise ValueError('evidence_call_changed')
                scope=body['plan'].get('scope',{})
                for key in ('sheet','range','header_rows','data_start_row','excluded_rows'):
                    if key in expected_parameters and expected_parameters[key]!=scope.get(key):
                        raise ValueError('evidence_scope_changed')
                for key in ('units','columns','duplicate_policy'):
                    if key in expected_parameters and expected_parameters[key]!=body['plan'].get(key):
                        raise ValueError('evidence_scope_changed')
                if 'idempotency_key' in expected_parameters and expected_parameters['idempotency_key']!=row['idem']:
                    raise ValueError('evidence_call_changed')
            expires=(row['expires_at'] if row['state']=='committed' else
                     self._prepared_expiry(row).isoformat())
            if row['state'] not in ('prepared','committed') or expires<=stamp():
                raise ValueError('evidence_state_unavailable')
            source=self._source(json.loads(row['source_ref']),row['source_hash'],principal,row=row,db=db,cancel_event=cancel_event,deadline=deadline)
            expected={'transaction_ref':row['id'],'dataset_ref':row['dataset_id'],'digest':row['digest'],
                      'version':row['digest'],'state':row['state'],'row_count':row['row_count'],
                      'source_ref':source['source_ref'],'source_sha256':row['source_hash'],
                      'source_version':source['version'],'summary':summary}
            if any(key in reference and reference[key]!=value for key,value in expected.items()):
                raise ValueError('evidence_reference_changed')
            result={'kind':'fact','source_ref':source['source_ref'],'source_sha256':row['source_hash'],
                    'source_version':source['version'],'transaction_ref':row['id'],'digest':row['digest'],
                    'state':row['state'],'scope':body['plan'].get('scope',{}),'expires_at':expires}
            # A read page never implies complete calculation, even when the underlying dataset is complete.
            if mode=='dataset_page':
                parameters=expected_parameters or {}
                offset,limit,maximum=parameters.get('offset',0),parameters.get('limit',50),parameters.get('max_bytes',1024*1024)
                if (row['state']!='committed' or parameters.get('dataset_ref')!=row['dataset_id']
                        or type(offset) is not int or offset<0 or type(limit) is not int or not 1<=limit<=100
                        or type(maximum) is not int or not 1<=maximum<=1024*1024):raise ValueError('invalid_dataset_range')
                actual=self._read_rows(row,offset,limit,maximum,cancel_event,deadline)
                if any(reference.get(key)!=value for key,value in actual.items()):raise ValueError('evidence_page_changed')
                self._check(cancel_event,deadline)
                if expires<=stamp():raise ValueError('evidence_state_unavailable')
                return result
            if 'rows' in reference:raise ValueError('evidence_mode_changed')
            if (body['plan'].get('complete') is not True or summary.get('requirements')
                    or summary.get('accuracy',{}).get('formula_count',0)):
                return result
            evidence=db.execute('SELECT length,hash FROM dataset_bytes WHERE tx=?',(row['id'],)).fetchone()
            if evidence is None or evidence['length']>self._configuration(principal)['dataset_temp_limit_bytes']:
                raise ValueError('dataset_content_changed')
            path=self._path(row['id'],final=row['state']=='committed')
            fd=os.open(path,os.O_RDONLY|getattr(os,'O_NOFOLLOW',0))
            numeric={c['key']:c for c in body['schema'] if c.get('role') in ('amount','measure','numeric') or c.get('type')=='decimal'}
            sums={};count=0;length=0;hasher=hashlib.sha256()
            with os.fdopen(fd,'rb') as stream, localcontext() as ctx:
                ctx.traps[Inexact]=True;ctx.traps[Rounded]=True
                before=os.fstat(stream.fileno())
                if not stat.S_ISREG(before.st_mode) or before.st_nlink!=1 or before.st_size!=evidence['length']:
                    raise ValueError('dataset_content_changed')
                while True:
                    self._check(cancel_event,deadline)
                    line=stream.readline(1024*1024+1)
                    if not line: break
                    if len(line)>1024*1024 or not line.endswith(b'\n'):raise ValueError('dataset_content_changed')
                    hasher.update(line);length+=len(line);count+=1
                    if count>MAX_DATASET_ROWS:raise ValueError('dataset_content_changed')
                    values=json.loads(line);self._rows([values],body['schema'])
                    for key in numeric:
                        value=values.get(key)
                        if value is None or value=='':continue
                        n=Decimal(value)
                        if not n.is_finite():raise ValueError('invalid_dataset_rows')
                        old=sums.get(key,Decimal(0))
                        precision=max(n.adjusted(),old.adjusted())-min(n.as_tuple().exponent,old.as_tuple().exponent)+2
                        if precision>32768:raise ValueError('exact_numeric_precision_limit')
                        ctx.prec=max(100,precision);sums[key]=old+n
                after=os.fstat(stream.fileno());current=os.stat(path,follow_symlinks=False)
                identity=lambda x:(x.st_dev,x.st_ino,x.st_size,x.st_mtime_ns,x.st_ctime_ns)
                if identity(before)!=identity(after) or identity(after)!=identity(current):raise ValueError('dataset_content_changed')
            if length!=evidence['length'] or hasher.hexdigest()!=evidence['hash'] or count!=row['row_count'] or count!=summary['row_count']:
                raise ValueError('dataset_content_changed')
            normalized={}
            for key,value in sums.items():
                conversion=numeric[key].get('conversion')
                if conversion:
                    multiplier=Decimal(conversion['multiplier'])
                    if multiplier not in (Decimal(1),Decimal("0.01"),Decimal(10000)) or conversion.get('target_unit')!='元':
                        raise ValueError('unsupported_evidence_conversion')
                    t=value.as_tuple();normalized[key]=format(Decimal((t.sign,t.digits,t.exponent+multiplier.adjusted())),'f')
            statistics={'record_count':count,'numeric_sums':{k:format(v,'f') for k,v in sums.items()},
                        'normalized_amount_sums_yuan':normalized}
            claimed=summary.get('accuracy',{})
            if any(k in claimed and claimed[k]!=v for k,v in statistics.items()):raise ValueError('evidence_statistics_changed')
            self._source(source['source_ref'],row['source_hash'],principal,row=row,db=db,expected_version=source['version'],cancel_event=cancel_event,deadline=deadline)
            self._check(cancel_event,deadline)
            if expires<=stamp():raise ValueError('evidence_state_unavailable')
            return {**result,'kind':'calculation','statistics':statistics,'complete_dataset':True,
                    'completeness_scope':'sealed_dataset_only'}

    @staticmethod
    def _template_result(row):
        return {'template_ref':row['id'],'name':row['name'],'definition':json.loads(row['body']),'version':row['version'],
                'size_bytes':row['bytes'],'created_at':row['created_at']}

    def _delete_template(self, payload, principal, cancel, deadline):
        if set(payload)!={'action','template_ref','expected_version'}:
            raise ValueError('invalid_template')
        ref=payload['template_ref'];version=payload['expected_version']
        if not isinstance(ref,str) or not ref or len(ref)>100:
            raise ValueError('dataset_not_found')
        if not isinstance(version,str) or not version:
            raise ValueError('invalid_template')
        with self._db(cancel,deadline) as db:
            identity=(ref,principal.tenant_id,principal.account_id)
            row=db.execute('SELECT version FROM dataset_template WHERE id=? AND tenant=? AND owner=?',identity).fetchone()
            removed=db.execute('SELECT version FROM dataset_template_deleted WHERE id=? AND tenant=? AND owner=?',identity).fetchone()
            if row is None and removed is None:raise ValueError('dataset_not_found')
            if (row or removed)['version']!=version:raise ValueError('template_changed')
            if row is not None:
                # Persist the retry proof atomically with removing the definition.
                # Budget release happens only after this transaction is durable.
                db.execute('INSERT INTO dataset_template_deleted VALUES(?,?,?,?)',(*identity,version))
                db.execute('DELETE FROM dataset_template WHERE id=? AND tenant=? AND owner=?',identity)
            db.after_commit.append(lambda:self._budget_transition(principal,ref,'release'))
        return {'template_ref':ref,'deleted':True}

    def _template(self, payload, principal, cancel, deadline):
        action=payload['action']
        with self._db(cancel,deadline) as db:
            if action=='template_list':
                rows=db.execute('SELECT * FROM dataset_template WHERE tenant=? AND owner=? ORDER BY created_at DESC LIMIT 100',(principal.tenant_id,principal.account_id)).fetchall()
                return {'items':[self._template_result(row) for row in rows]}
            if action=='template_get':
                ref=payload.get('template_ref')
                if not isinstance(ref,str) or not ref or len(ref)>100: raise ValueError('dataset_not_found')
                row=db.execute('SELECT * FROM dataset_template WHERE id=? AND tenant=? AND owner=?',(payload.get('template_ref'),principal.tenant_id,principal.account_id)).fetchone()
                if row is None: raise ValueError('dataset_not_found')
                return self._template_result(row)
            definition=payload.get('definition');name=payload.get('name');key=payload.get('idempotency_key')
            if not isinstance(name,str) or not name.strip() or len(name)>200 or any(ord(c)<32 for c in name): raise ValueError('invalid_template')
            if not isinstance(key,str) or not 1<=len(key)<=200: raise ValueError('idempotency_key_required')
            if not isinstance(definition,dict) or not {'parameters','header_sha256','column_count'}.issubset(definition) or set(definition)-{'parameters','header_sha256','column_count','source'}: raise ValueError('invalid_template')
            sha=definition['header_sha256'];params=definition['parameters'];columns=definition['column_count']
            if not isinstance(sha,str) or len(sha)!=64 or any(c not in '0123456789abcdef' for c in sha): raise ValueError('invalid_template')
            if type(columns) is not int or not 1<=columns<=256: raise ValueError('invalid_template')
            source=definition.get('source')
            if source is not None:
                if not isinstance(source,dict) or set(source)!={'source_ref','source_sha256'}: raise ValueError('invalid_template')
                sref=source['source_ref']
                if not isinstance(sref,dict) or set(sref)!={'kind','fid'} or sref.get('kind')!='library_file' or not isinstance(sref.get('fid'),str) or not sref['fid'] or len(sref['fid'])>200: raise ValueError('invalid_template')
                if not isinstance(source['source_sha256'],str) or len(source['source_sha256'])!=64 or any(c not in '0123456789abcdef' for c in source['source_sha256']): raise ValueError('invalid_template')
            allowed={'sheet','range','header_rows','data_start_row','excluded_rows','units','columns','duplicate_policy'}
            if not isinstance(params,dict) or set(params)-allowed: raise ValueError('invalid_template')
            for field,value in params.items():
                if field in ('sheet','range','duplicate_policy'):
                    if not isinstance(value,str) or len(value)>200: raise ValueError('invalid_template')
                elif field in ('header_rows','excluded_rows'):
                    if not isinstance(value,list) or len(value)>10000 or any(type(i) is not int or not 1<=i<=1048576 for i in value): raise ValueError('invalid_template')
                elif field=='data_start_row':
                    if type(value) is not int or not 1<=value<=1048576: raise ValueError('invalid_template')
                elif field in ('units','columns'):
                    if not isinstance(value,dict) or len(value)>256: raise ValueError('invalid_template')
                    for column,meaning in value.items():
                        if not isinstance(column,str) or not column.startswith('c') or not column[1:].isdigit() or not 1<=int(column[1:])<=16384: raise ValueError('invalid_template')
                        if field=='units':
                            if not isinstance(meaning,str) or len(meaning)>100: raise ValueError('invalid_template')
                        elif isinstance(meaning,str):
                            if len(meaning)>200: raise ValueError('invalid_template')
                        elif not isinstance(meaning,dict) or set(meaning)-{'name','role','date_policy','duplicate_policy','precision_policy'} or any(not isinstance(v,str) or len(v)>200 for v in meaning.values()): raise ValueError('invalid_template')
            raw=encode(definition)
            if len(raw)>65536: raise ValueError('invalid_template')
            version=digest({'name':name,'definition':definition})
            prior=db.execute('SELECT * FROM dataset_template WHERE tenant=? AND owner=? AND idem=?',(principal.tenant_id,principal.account_id,key)).fetchone()
            if prior:
                if prior['version']!=version: raise ValueError('idempotency_conflict')
                return self._template_result(prior)
            self._configuration(principal);charge=len(raw)+len(name.encode('utf-8'))
            identifier='tmpl_'+secrets.token_hex(16)
            db.new_resources.append(identifier)
            self._budget_update(principal,identifier,'dataset-template',charge,1,0)
            self._check(cancel,deadline)
            db.execute('INSERT INTO dataset_template VALUES(?,?,?,?,?,?,?,?,?)',(identifier,principal.tenant_id,principal.account_id,key,name,raw.decode(),version,charge,stamp()))
            db.after_commit.append(lambda:self._budget_update(principal,identifier,'dataset-template',charge,1,0,formal=True))
            return self._template_result(db.execute('SELECT * FROM dataset_template WHERE id=?',(identifier,)).fetchone())

    @staticmethod
    def _close_transaction(db, row, state):
        # Make the access barrier and metadata purge durable before deletion.
        db.execute("UPDATE dataset_transaction SET state=?,body='{}',source_ref='{}',source_hash='',row_count=0,confirmation_hash=NULL,confirmation_at=NULL WHERE id=?",(state,row['id']))
        db.execute('DELETE FROM dataset_batch WHERE tx=?',(row['id'],))
        db.execute('DELETE FROM dataset_bytes WHERE tx=?',(row['id'],))
        db.execute('DELETE FROM dataset_viewer WHERE dataset_id=?',(row['id'],))
        if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='dataset_location'").fetchone():
            db.execute('DELETE FROM dataset_location WHERE dataset_id=?',(row['id'],))

    def _remove_owned_object(self, tx, final=False):
        if len(tx)!=32 or any(c not in '0123456789abcdef' for c in tx):
            raise ValueError('dataset_store_unavailable')
        try:
            path=self._path(tx,final=final)
        except ValueError as exc:
            if str(exc)=='dataset_store_unavailable': raise OSError('unsafe dataset directory') from None
            raise
        fd=os.open(path.parent,os.O_RDONLY|os.O_DIRECTORY|getattr(os,'O_NOFOLLOW',0))
        try:
            try:
                os.unlink(path.name,dir_fd=fd)
            except FileNotFoundError:
                pass
            os.fsync(fd)
        finally:
            os.close(fd)
        # Drop any cached state for this object: a deleted (or soon replaced)
        # dataset must never answer from a stale fingerprint or hasher.
        self._hashers.pop(tx,None)
        self._page_indexes.pop(tx,None)

    def _recover_staging(self, db, row, cancel, deadline):
        evidence=db.execute('SELECT length,hash FROM dataset_bytes WHERE tx=?',(row['id'],)).fetchone()
        if evidence is None: raise ValueError('dataset_content_changed')
        path=self._path(row['id']);target=self._path(row['id'],final=True)
        if path.is_symlink() or target.is_symlink(): raise ValueError('dataset_store_unavailable')
        moved=not path.exists() and target.exists()
        actual=target if moved else path
        if not actual.exists(): raise ValueError('dataset_content_changed')
        fd=os.open(actual,os.O_RDWR|getattr(os,'O_NOFOLLOW',0))
        with os.fdopen(fd,'r+b') as stream:
            fingerprint=self._file_fingerprint(os.fstat(stream.fileno()))
            size=fingerprint[2]
            if size<evidence['length'] or moved and size!=evidence['length']: raise ValueError('dataset_content_changed')
            # While a transaction is still building, dataset_bytes.hash may be empty
            # (only the cheap chain is maintained per append). The authoritative
            # whole-file SHA is established at seal; when it exists it is enforced.
            if evidence['hash']:
                prefix=self._hashers.get(row['id'])
                if prefix and prefix['fingerprint']==fingerprint and prefix['length']==evidence['length']:
                    hasher=prefix['hasher']
                else:
                    remaining=evidence['length'];hasher=hashlib.sha256()
                    while remaining:
                        self._check(cancel,deadline)
                        block=stream.read(min(remaining,1024*1024))
                        if not block: raise ValueError('dataset_content_changed')
                        remaining-=len(block);hasher.update(block)
                if (self._file_fingerprint(os.fstat(stream.fileno()))!=fingerprint
                        or self._fingerprint(actual)!=fingerprint):
                    raise ValueError('dataset_content_changed')
                if hasher.hexdigest()!=evidence['hash']: raise ValueError('dataset_content_changed')
            self._check(cancel,deadline)
            if not moved and size>evidence['length']:
                stream.truncate(evidence['length']);stream.flush();os.fsync(stream.fileno())
        if moved:
            self._check(cancel,deadline)
            os.replace(target,path)

    def _maintain(self, principal, cancel=None, deadline=None, *, recover_ref=None):
        self._reconcile_budget(principal)
        if not (self.root/'index.sqlite').exists(): return
        with self._db(cancel,deadline,commit_read=False) as db:
            rows=db.execute("SELECT * FROM dataset_transaction WHERE tenant=? AND owner=? AND (state IN ('building','prepared','committed') OR bytes>0)",(principal.tenant_id,principal.account_id)).fetchall()
            for row in rows:
                self._check(cancel,deadline)
                if row['state'] in ('cancelled','expired'): continue
                expired=row['state']=='committed' and row['expires_at'] and row['expires_at']<=stamp()
                if row['state'] in ('building','prepared'):
                    expired=self._prepared_expiry(row)<=datetime.now(timezone.utc)
                if expired: self._close_transaction(db,row,'expired')
                elif row['state'] in ('building','prepared') and row['id']==recover_ref: self._recover_staging(db,row,cancel,deadline)
        # Only the successfully committed access barrier permits unlink. A
        # failed cleanup or bytes=0 commit keeps the old reservation for retry.
        with self._db(cancel,deadline,commit_read=False) as db:
            rows=db.execute("SELECT * FROM dataset_transaction WHERE tenant=? AND owner=? AND state IN ('cancelled','expired') AND bytes>0",(principal.tenant_id,principal.account_id)).fetchall()
            for row in rows:
                self._check(cancel,deadline)
                try:
                    self._remove_owned_object(row['id'])
                    self._remove_owned_object(row['id'],final=True)
                except OSError:
                    self._budget_transition(principal,row['id'],'cleanup_pending')
                    continue
                self._check(cancel,deadline)
                db.execute('UPDATE dataset_transaction SET bytes=0 WHERE id=?',(row['id'],))
                db.after_commit.append(lambda resource=row['id']:self._budget_transition(principal,resource,'release'))

    def delete(self, dataset_ref, expected_digest, principal):
        """Explicit authenticated user deletion; deliberately absent from worker RPC."""
        require_principal(principal)
        with self._db() as db:
            row = self._owned(db, dataset_ref, principal, asset=True)
            if row['state'] not in ('committed', 'cancelled') or not row['dataset_id']:
                raise ValueError('dataset_not_found')
            if not isinstance(expected_digest, str) or expected_digest != row['digest']:
                raise ValueError('confirmation_changed')
            if row['state'] == 'committed':
                self._close_transaction(db, row, 'cancelled')
        self._maintain(principal)
        with self._db() as db:
            return self._result(self._owned(db, dataset_ref, principal, asset=True))


    def invoke(self, payload, principal, *, cancel_event=None, deadline=None):
        require_principal(principal)
        if not isinstance(payload,dict):
            raise ValueError('untrusted_dataset_request')
        action = payload.get('action')
        if action not in ('prepare','schema_revision_prepare','set_destination','append','seal','commit','cancel','status','read','preview','list','capacity','export','export_status','template_save','template_get','template_list','template_delete'):
            raise ValueError('unsupported_dataset_action')
        if any(k in payload for k in ('tenant_id','account_id','principal','path','confirmed','maintenance','provider_id','owner','owner_account_id','permissions')):
            raise ValueError('untrusted_dataset_request')
        if 'projection' in payload:
            if action != 'list':
                raise ValueError('invalid_dataset_projection')
            if (payload['projection'] not in ('folder', 'catalog') or
                    (payload['projection'] == 'catalog' and set(payload) != {'action', 'projection'})):
                raise ValueError('invalid_dataset_projection')
        if 'include_definition' in payload and (action!='status' or type(payload['include_definition']) is not bool
                or set(payload)-{'action','transaction_ref','dataset_ref','include_definition'}):
            raise ValueError('invalid_dataset_status')
        if action=='capacity':
            if set(payload)!={'action'}:raise ValueError('untrusted_dataset_request')
            cfg=self._configuration(principal)
            usage=self._budget_request({'action':'usage'},principal)['usage']
            return {'temporary_limit_bytes':cfg['dataset_temp_limit_bytes'],'temporary_used_bytes':usage['temporary_bytes'],
                    'available_temporary_bytes':max(0,cfg['dataset_temp_limit_bytes']-usage['temporary_bytes']),
                    'count_limit':cfg['count_limit'],'size_limit_bytes':cfg['size_limit_bytes'],**usage}
        self._check(cancel_event,deadline)
        if action=='template_delete':
            return self._delete_template(payload,principal,cancel_event,deadline)
        if action.startswith('template_'):
            if action=='template_save': self._maintain(principal,cancel_event,deadline)
            return self._template(payload,principal,cancel_event,deadline)
        if action=='export_status':
            if set(payload)!={'action','dataset_ref'}:raise ValueError('untrusted_dataset_request')
            return self.export_ok(payload,principal,cancel_event=cancel_event,deadline=deadline)
        recover_ref=payload.get('transaction_ref') if action in ('append','seal','commit','status') else None
        self._maintain(principal,cancel_event,deadline,recover_ref=recover_ref)
        if action == 'list' and payload.get('projection') == 'folder':
            return self._folder_catalog(payload, principal, cancel_event, deadline)
        if action=='status' and (('transaction_ref' in payload)==('dataset_ref' in payload)):
            raise ValueError('invalid_dataset_reference')
        if action=='prepare':
            return self._prepare(payload,principal,cancel_event,deadline)
        if action=='schema_revision_prepare':
            return self._schema_revision_prepare(payload,principal,cancel_event,deadline)
        if action=='set_destination':
            return self._set_destination(payload,principal,cancel_event,deadline)
        if action in ('append','seal'):
            return self._append(payload,principal,cancel_event,deadline,seal=action=='seal')
        if action=='commit':
            return self._commit(payload,principal,cancel_event,deadline)
        if action=='preview':
            return self._prepared_preview(payload,principal,cancel_event,deadline)
        if action=='read':
            return self._read(payload,principal,cancel_event,deadline)
        if action=='export':
            return self._export(payload,principal,cancel_event,deadline)
        with self._db(cancel_event,deadline) as db:
            if action=='list':
                catalog = payload.get('projection') == 'catalog'
                columns = ("dataset_id AS dataset_ref, digest, state, row_count, expires_at, "
                           "json_extract(body, '$.save_plan.name') AS name") if catalog else "*"
                rows = db.execute(f"SELECT {columns} FROM dataset_transaction "
                                  "WHERE tenant=? AND owner=? AND state='committed' AND expires_at>? "
                                  "ORDER BY created_at DESC LIMIT 100",
                                  (principal.tenant_id, principal.account_id, stamp())).fetchall()
                if catalog:
                    items = []
                    for row in rows:
                        item = dict(row)
                        item['save_plan'] = {'name': item.pop('name')}
                        items.append(item)
                    return {'items': items}
                return {'items': [self._result(row) for row in rows]}
            by_dataset = action=='status' and 'dataset_ref' in payload
            row = self._owned(db,payload.get('dataset_ref' if by_dataset else 'transaction_ref'),principal,asset=by_dataset)
            if action=='cancel' and row['state'] not in ('committed','expired'):
                self._close_transaction(db,row,'cancelled')
            else:
                result=self._result(row)
                if action=='status' and payload.get('include_definition') is True and row['state'] not in ('cancelled','expired'):
                    source_ref=json.loads(row['source_ref'])
                    source_info=self._source(source_ref,row['source_hash'],principal,db=db,
                                             cancel_event=cancel_event,deadline=deadline)
                    body=json.loads(row['body']);result.update(schema=body['schema'],plan=body['plan'])
                    if source_ref.get('kind')=='library_file':
                        result.update(source_ref=source_ref,source_sha256=row['source_hash'],
                                      source_version=source_info.get('version'))
                return result
        self._maintain(principal,cancel_event,deadline)
        with self._db(cancel_event,deadline) as db:
            return self._result(self._owned(db,payload.get('transaction_ref'),principal))

    def _folder_catalog(self, payload, principal, cancel_event, deadline):
        required = {'action', 'projection', 'folder_id'}
        folder, cursor = payload.get('folder_id'), payload.get('cursor', '')
        if (set(payload) - {'cursor'} != required or
                (folder is not None and (not isinstance(folder, str) or not 0 < len(folder) <= 160)) or
                ('cursor' in payload and (not isinstance(cursor, str) or not re.fullmatch('[0-9a-f]{32}', cursor)))):
            raise ValueError('invalid_dataset_projection')
        with self._db(cancel_event, deadline) as db:
            rows = db.execute("""
                SELECT dataset_id AS dataset_ref, digest, state, row_count, expires_at, created_at, bytes,
                       json_extract(body, '$.save_plan.name') AS name
                FROM dataset_transaction
                WHERE tenant=? AND owner=? AND state='committed' AND expires_at>? AND dataset_id>?
                  AND json_extract(body, '$.save_plan.folder_id') IS ?
                ORDER BY dataset_id LIMIT 101""",
                (principal.tenant_id, principal.account_id, stamp(), cursor, folder)).fetchall()
        items = []
        for row in rows[:100]:
            item = dict(row)
            item['folder_id'] = folder
            item['save_plan'] = {'name': item.pop('name'), 'estimated_bytes': item.pop('bytes')}
            items.append(item)
        return {'items': items, 'next_cursor': items[-1]['dataset_ref'] if len(rows) > 100 else None}

    def _destination_unique(self,db,row,name,folder,principal):
        rows=db.execute("SELECT id,body FROM dataset_transaction WHERE tenant=? AND owner=? AND id<>? AND state IN ('building','prepared','committed')",
                        (principal.tenant_id,principal.account_id,row['id'])).fetchall()
        for other in rows:
            plan=json.loads(other['body']).get('save_plan',{})
            if plan.get('folder_id')==folder and str(plan.get('name','')).strip().casefold()==name.casefold():
                raise ValueError('dataset_name_conflict')

    def _set_destination(self,payload,principal,cancel,deadline):
        if set(payload)!={'action','transaction_ref','expected_digest','name','folder_id'}:
            raise ValueError('invalid_dataset_destination')
        name=payload['name'];expected=payload['expected_digest'];folder=payload['folder_id']
        if not isinstance(name,str) or not name.strip() or len(name)>200 or any(ord(c)<32 for c in name):
            raise ValueError('invalid_dataset_name')
        if not isinstance(expected,str) or re.fullmatch('[a-f0-9]{64}',expected) is None:
            raise ValueError('invalid_dataset_destination')
        name=name.strip();self._destination(folder,principal)
        with self._db(cancel,deadline) as db:
            row=self._owned(db,payload['transaction_ref'],principal)
            if row['state']!='prepared':raise ValueError('transaction_not_prepared')
            body=json.loads(row['body']);plan=body['save_plan']
            self._source(json.loads(row['source_ref']),row['source_hash'],principal,cancel_event=cancel,deadline=deadline)
            new_digest=digest({'transaction_ref':row['id'],'previous_digest':expected,'name':name,'folder_id':folder})
            if row['digest']!=expected:
                if row['digest']==new_digest and plan['name']==name and plan.get('folder_id')==folder:
                    return self._result(row)
                raise ValueError('confirmation_changed')
            self._destination_unique(db,row,name,folder,principal)
            if plan['name']==name and plan.get('folder_id')==folder:return self._result(row)
            previous_length=len(encode(body))
            body['plan'].update(name=name,folder_id=folder,destination_selected=True)
            body['save_plan'].update(name=name,folder_id=folder)
            charge=row['bytes']-previous_length+len(encode(body))
            cfg=self._configuration(principal)
            if charge>cfg['dataset_temp_limit_bytes']:raise ValueError('quota_exceeded')
            # Keep the old allocation until the DB commits when metadata shrinks.
            reserved=max(charge,row['bytes'])
            self._budget_update(principal,row['id'],'dataset',reserved*2,1,reserved)
            db.execute('UPDATE dataset_transaction SET body=?,bytes=?,digest=?,confirmation_hash=NULL,confirmation_at=NULL WHERE id=?',
                       (encode(body).decode(),charge,new_digest,row['id']))
            db.execute('CREATE TABLE IF NOT EXISTS dataset_location(dataset_id TEXT PRIMARY KEY,tenant TEXT NOT NULL,owner TEXT NOT NULL,folder_id TEXT)')
            db.execute('INSERT INTO dataset_location VALUES(?,?,?,?) ON CONFLICT(dataset_id) DO UPDATE SET folder_id=excluded.folder_id',
                       (row['id'],principal.tenant_id,principal.account_id,folder))
            db.before_commit.append(lambda:self._destination(folder,principal))
            db.after_commit.append(lambda:self._budget_update(principal,row['id'],'dataset',charge*2,1,charge))
            return self._result(self._owned(db,row['id'],principal))

    def _schema_revision_origin(self, reference, principal, db, cancel=None, deadline=None):
        """Validate the original fixed result without changing its references."""
        row=self._owned(db,reference.get('dataset_ref'),principal,asset=True)
        if row['state']!='committed' or not row['expires_at'] or row['expires_at']<=stamp():
            raise ValueError('dataset_not_found')
        if row['digest']!=reference.get('digest'):
            raise ValueError('confirmation_changed')
        source=json.loads(row['source_ref'])
        if source.get('kind') not in ('library_file','source_set'):
            raise ValueError('invalid_source_ref')
        self._source(source,row['source_hash'],principal,db=db,cancel_event=cancel,deadline=deadline)
        return row

    @staticmethod
    def _schema_revision_definition(body, names):
        # Round-trip copies only metadata, never any of the dataset's rows.
        body=json.loads(encode(body))
        schema=body['schema'];columns={c.get('key'):c for c in schema}
        placeholder=lambda name:name is None or (isinstance(name,str) and
            (not name.strip() or re.fullmatch(r'c[0-9]+',name.strip(),re.IGNORECASE) is not None))
        if (not isinstance(names,dict) or not names or len(columns)!=len(schema)
                or any(not isinstance(key,str) or not key for key in columns)):
            raise ValueError('invalid_schema_revision')
        for key,name in names.items():
            if (key not in columns or not placeholder(columns[key].get('name'))
                    or not isinstance(name,str) or not name.strip() or len(name)>200
                    or any(ord(c)<32 or ord(c)==127 for c in name) or placeholder(name)):
                raise ValueError('invalid_schema_revision')
            columns[key]['name']=name
        plan=body['plan']
        for owner in [plan,*(plan.get('sources') or [])]:
            for key,column in (owner.get('columns') or {}).items():
                if key in names:
                    if isinstance(column,dict):column['name']=names[key]
                    else:owner['columns'][key]=names[key]
        return body

    def _schema_revision_prepare(self, payload, principal, cancel, deadline):
        if set(payload)!={'action','dataset_ref','expected_digest','names','idempotency_key'}:
            raise ValueError('invalid_schema_revision')
        reference={'dataset_ref':payload['dataset_ref'],'digest':payload['expected_digest'],'names':payload['names']}
        with self._db(cancel,deadline,commit_read=False) as db:
            origin=self._schema_revision_origin(reference,principal,db,cancel,deadline)
            body=self._schema_revision_definition(json.loads(origin['body']),payload['names'])
        body['plan']['schema_revision_of']=reference
        source=json.loads(origin['source_ref'])
        request={'action':'prepare','streaming':True,'schema':body['schema'],'plan':body['plan'],
                 'summary':body['summary'],'idempotency_key':payload['idempotency_key']}
        if source['kind']=='source_set':request['sources']=source['sources']
        else:request.update(source_ref=source,source_sha256=origin['source_hash'])
        prepared=self._prepare(request,principal,cancel,deadline,_schema_revision=True)
        if prepared['state']!='building':return prepared
        with self._db(cancel,deadline,commit_read=False) as db:
            origin=self._schema_revision_origin(reference,principal,db,cancel,deadline)
            current=self._owned(db,prepared['transaction_ref'],principal)
            prepared=self._result(current)
            if current['state']!='building':return prepared
            offset=current['row_count'];limit=1000;sid=None
            if source['kind']=='source_set':
                start=0
                for member in source['sources']:
                    end=start+member['record_count']
                    if start<=offset<end:
                        limit=min(limit,end-offset);sid=member['source_id'];break
                    start=end
            page=self._read_rows(origin,offset,limit,1024*1024,cancel,deadline)
            index=db.execute('SELECT COUNT(*) FROM dataset_batch WHERE tx=?',(current['id'],)).fetchone()[0]
        if page['rows']:
            request={'action':'append','transaction_ref':current['id'],'batch_index':index,'rows':page['rows']}
            if sid is not None:request['source_id']=sid
            try:
                prepared=self._append(request,principal,cancel,deadline)
            except ValueError as error:
                # Another identical request may have appended and sealed while
                # this request held no storage lock. Return its actual receipt.
                if str(error)!='transaction_not_building':raise
                with self._db(cancel,deadline,commit_read=False) as db:
                    self._schema_revision_origin(reference,principal,db,cancel,deadline)
                    latest=self._owned(db,current['id'],principal)
                    if latest['state'] not in ('prepared','committed'):raise
                    return self._result(latest)
        if prepared['row_count']==origin['row_count']:
            prepared=self._append({'action':'seal','transaction_ref':current['id']},principal,cancel,deadline,seal=True)
        return prepared

    def _prepare(self, payload, principal, cancel, deadline, *, _schema_revision=False):
        if isinstance(payload.get('source_ref'),dict) and payload['source_ref'].get('kind')=='library_dataset_snapshot':
            raise ValueError('invalid_source_ref')
        cfg = self._configuration(principal)
        schema = payload.get('schema')
        if (not isinstance(schema,list) or not 1<=len(schema)<=256 or any(
                not isinstance(c,dict) or not isinstance(c.get('key') or c.get('name'),str) for c in schema)):
            raise ValueError('invalid_dataset_schema')
        keys = [c.get('key') or c['name'] for c in schema]
        if len(keys)!=len(set(keys)):
            raise ValueError('invalid_dataset_schema')
        key = payload.get('idempotency_key')
        if not isinstance(key,str) or not 1<=len(key)<=200:
            raise ValueError('idempotency_key_required')
        plan = payload.get('plan')
        if not isinstance(plan,dict) or plan.get('complete') is not True:
            raise ValueError('incomplete_import')
        if 'schema_revision_of' in plan and not _schema_revision:
            raise ValueError('invalid_schema_revision')
        summary = payload.get('summary') or {'row_count':len(payload.get('rows') or [])}
        if not isinstance(summary,dict):
            raise ValueError('incomplete_import')
        if payload.get('requirements') or summary.get('requirements'):
            raise ValueError('clarification_required')
        streaming = payload.get('phase')=='begin' or payload.get('streaming') is True
        if 'sources' in payload:
            if 'source_ref' in payload or 'source_sha256' in payload or not streaming or payload.get('rows',[])!=[]:
                raise ValueError('invalid_source_manifest')
            source_ref,total=self._manifest(payload['sources'],schema)
            source_hash=digest(source_ref)
            if type(summary.get('row_count')) is not int or summary['row_count']!=total:
                raise ValueError('incomplete_import')
        else:
            source_ref=payload.get('source_ref');source_hash=payload.get('source_sha256')
        source_info = self._source(source_ref,source_hash,principal,cancel_event=cancel,deadline=deadline)
        name = plan.get('name',source_info['name'])
        if not isinstance(name,str) or not name.strip() or len(name)>200 or any(ord(c)<32 for c in name):
            raise ValueError('invalid_dataset_name')
        schema_bytes = encode(schema)
        if len(schema_bytes)>65536:
            raise ValueError('invalid_dataset_schema')
        streaming = payload.get('phase')=='begin' or payload.get('streaming') is True
        rows = payload.get('rows',[])
        raw = self._rows(rows,schema)
        body = {'schema':schema,'plan':plan,'summary':summary,'save_plan':{
            'name':name,'location':'library.datasets','visibility':'private',
            'tenant_id':principal.tenant_id,'owner_account_id':principal.account_id,
            'retention_days':cfg['dataset_retention_days']}}
        self._destination(plan.get('folder_id'),principal)
        if plan.get('folder_id') is not None:body['save_plan']['folder_id']=plan['folder_id']
        if not streaming and (type(body['summary'].get('row_count')) is not int or body['summary']['row_count']!=len(rows)):
            raise ValueError('incomplete_import')
        request = {'source_ref':source_ref,'source_sha256':source_hash,
                   'body':body,'rows':rows,'phase':'begin' if streaming else 'complete'}
        fingerprint = digest(request)
        charge = len(raw)+len(encode(body))
        if charge>cfg['dataset_temp_limit_bytes']:
            raise ValueError('quota_exceeded')
        tx = secrets.token_hex(16)
        path = self._path(tx)
        with self._db(cancel,deadline) as db:
            existing = db.execute('SELECT * FROM dataset_transaction WHERE tenant=? AND owner=? AND idem=?',
                                  (principal.tenant_id,principal.account_id,key)).fetchone()
            if existing:
                if existing['request_digest']!=fingerprint:
                    raise ValueError('idempotency_conflict')
                return self._result(existing)
            db.new_resources.append(tx)
            self._budget_update(principal,tx,'dataset',charge*2,1,charge)
            self._check(cancel,deadline)
            try:
                db.undo.append(lambda:path.unlink(missing_ok=True))
                self._write(path,raw)
                db.execute('INSERT INTO dataset_bytes VALUES(?,?,?)',(tx,len(raw),hashlib.sha256(raw).hexdigest()))
                self._check(cancel,deadline)
                state = 'building' if streaming else 'prepared'
                db.execute('''INSERT INTO dataset_transaction
                  (id,tenant,owner,idem,request_digest,digest,source_ref,source_hash,state,body,bytes,row_count,config_digest,created_at)
                  VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)''',
                  (tx,principal.tenant_id,principal.account_id,key,fingerprint,fingerprint,
                   json.dumps(source_ref),source_hash,state,encode(body).decode(),charge,len(rows),digest(cfg),stamp()))
            except BaseException:
                path.unlink(missing_ok=True)
                raise
            if plan.get('folder_id') is not None:
                db.execute('CREATE TABLE IF NOT EXISTS dataset_location(dataset_id TEXT PRIMARY KEY,tenant TEXT NOT NULL,owner TEXT NOT NULL,folder_id TEXT)')
                db.execute('INSERT INTO dataset_location VALUES(?,?,?,?)',(tx,principal.tenant_id,principal.account_id,plan['folder_id']))
                db.before_commit.append(lambda:self._destination(plan['folder_id'],principal))
            db.before_commit.append(lambda:self._source(source_ref,source_hash,principal,cancel_event=cancel,deadline=deadline))
            return self._result(self._owned(db,tx,principal))

    def _append(self,payload,principal,cancel,deadline,seal=False):
        cfg = self._configuration(principal)
        with self._db(cancel,deadline) as db:
            row = self._owned(db,payload.get('transaction_ref'),principal)
            body=json.loads(row['body'])
            revision=body.get('plan',{}).get('schema_revision_of')
            origin=self._schema_revision_origin(revision,principal,db,cancel,deadline) if revision else None
            if row['state']!='building':
                if seal and row['state']=='prepared':
                    self._source(json.loads(row['source_ref']),row['source_hash'],principal,cancel_event=cancel,deadline=deadline)
                    return self._result(row)
                raise ValueError('transaction_not_building')
            self._recover_staging(db,row,cancel,deadline)
            self._source(json.loads(row['source_ref']),row['source_hash'],principal,cancel_event=cancel,deadline=deadline)
            db.before_commit.append(lambda:self._source(json.loads(row['source_ref']),row['source_hash'],principal,cancel_event=cancel,deadline=deadline))
            if seal:
                expected = body['summary'].get('row_count')
                if type(expected) is not int or expected!=row['row_count']:
                    raise ValueError('incomplete_import')
                self._check(cancel,deadline)
                # Sealing verifies the whole file once more (the evidence hash must
                # describe what is actually on disk right now).
                path=self._path(row['id'])
                length,full_hash=self._full_evidence_hash(row,path,cancel,deadline)
                sealed_evidence=db.execute('SELECT length,hash FROM dataset_bytes WHERE tx=?',(row['id'],)).fetchone()
                if (sealed_evidence is None or length!=sealed_evidence['length']
                        or sealed_evidence['hash'] and full_hash!=sealed_evidence['hash']):
                    raise ValueError('dataset_content_changed')
                if origin is not None:
                    expected_bytes=db.execute('SELECT length,hash FROM dataset_bytes WHERE tx=?',(origin['id'],)).fetchone()
                    if expected_bytes is None or (length,full_hash)!=(expected_bytes['length'],expected_bytes['hash']):
                        raise ValueError('schema_revision_rows_changed')
                db.execute('UPDATE dataset_bytes SET length=?,hash=? WHERE tx=?',(length,full_hash,row['id']))
                self._hashers.pop(row['id'],None)
                db.execute("UPDATE dataset_transaction SET state='prepared' WHERE id=?",(row['id'],))
                return self._result(self._owned(db,row['id'],principal))
            return self._append_data(db,row,body['schema'],origin,payload,cfg,principal,cancel,deadline)

    def _packed_batches(self, payload, members, cancel, deadline):
        entries = payload['packed_sources']
        if (set(payload) != {'action','transaction_ref','packed_sources'} or not isinstance(entries,list)
                or not 1 <= len(entries) <= 8):
            raise ValueError('invalid_batch')
        wire_bytes = 0
        previous_order = -1
        for entry in entries:
            if (not isinstance(entry,dict) or set(entry) != {'source_id','batch_index','rows_gzip_base64'}
                    or type(entry['batch_index']) is not int or entry['batch_index'] < 0
                    or not isinstance(entry['rows_gzip_base64'],str)
                    or not isinstance(entry['source_id'],str) or entry['source_id'] not in members):
                raise ValueError('invalid_batch')
            order = members[entry['source_id']][0]
            if order <= previous_order:
                raise ValueError('invalid_batch')
            previous_order = order
            wire_bytes += len(entry['rows_gzip_base64'])
        if wire_bytes > MAX_PACKED_WIRE_BYTES:
            raise ValueError('batch_too_large')
        remaining = MAX_PACKED_SOURCE_BYTES
        for entry in entries:
            self._check(cancel,deadline)
            try:
                compressed = base64.b64decode(entry['rows_gzip_base64'],validate=True)
                reader = zlib.decompressobj(16 + zlib.MAX_WBITS)
                raw = reader.decompress(compressed,remaining + 1)
            except (ValueError,zlib.error):
                raise ValueError('invalid_batch') from None
            if len(raw) > remaining:
                raise ValueError('batch_too_large')
            if not reader.eof or reader.unused_data or reader.unconsumed_tail:
                raise ValueError('invalid_batch')
            remaining -= len(raw)
            try:
                batches = json.loads(raw.decode('utf-8'))
            except (ValueError,RecursionError):
                raise ValueError('invalid_batch') from None
            if not isinstance(batches,list) or not 1 <= len(batches) <= 16:
                raise ValueError('invalid_batch')
            for offset, rows in enumerate(batches):
                index = entry['batch_index'] + offset
                if index > 2**63 - 1 or not isinstance(rows,list) or not rows:
                    raise ValueError('invalid_batch')
                yield entry['source_id'], index, rows

    def _append_data(self, db, row, schema, origin, payload, cfg, principal, cancel, deadline):
        manifest=json.loads(row['source_ref'])
        multi=manifest.get('kind')=='source_set'
        members={}
        start=0
        for order, member in enumerate(manifest.get('sources',[])):
            members[member['source_id']]=(order,start,member)
            start+=member['record_count']
        columns=[c['source_column'] for c in schema] if multi else []
        packed='packed_sources' in payload
        grouped='batches' in payload
        if packed:
            if not multi or origin is not None:
                raise ValueError('invalid_batch')
            batches=self._packed_batches(payload,members,cancel,deadline)
        else:
            sid=payload.get('source_id')
            if multi and (not isinstance(sid,str) or sid not in members):
                raise ValueError('invalid_dataset_source_mapping')
            items=payload.get('batches') if grouped else [payload]
            if grouped and (not multi or origin is not None or set(payload)!={'action','transaction_ref','source_id','batches'}
                            or not isinstance(items,list) or not 1<=len(items)<=3
                            or any(not isinstance(item,dict) or set(item)!={'batch_index','rows'} for item in items)):
                raise ValueError('invalid_batch')
            batches=((sid,item.get('batch_index'),item.get('rows')) for item in items)
        next_index=db.execute('SELECT COUNT(*) FROM dataset_batch WHERE tx=?',(row['id'],)).fetchone()[0]
        position=row['row_count']
        dataset_digest=row['digest']
        encoded_batches=[];new_batches=[];total_bytes=0;previous_index=None
        for sid,idx,rows in batches:
            self._check(cancel,deadline)
            if type(idx) is not int or idx<0 or previous_index is not None and idx!=previous_index+1:
                raise ValueError('invalid_batch')
            previous_index=idx
            raw=self._rows(rows,schema)
            total_bytes+=len(raw)
            if len(raw)>1024*1024 or grouped and total_bytes>1536*1024 or packed and total_bytes>MAX_PACKED_SOURCE_BYTES:
                raise ValueError('batch_too_large')
            if multi:
                # Keep the existing canonical per-batch hash; a batch can be
                # retried individually after it was accepted in a set, or in a set
                # after its individual acknowledgement was lost.
                batch_hash=hashlib.sha256(b'{"rows":[')
                batch_hash.update(raw[:-1].replace(b'\n',b','))
                batch_hash.update(b'],"source_id":'+encode(sid)+b'}')
                fingerprint=batch_hash.hexdigest()
            else:
                fingerprint=hashlib.sha256(raw).hexdigest()
            prior=db.execute('SELECT hash FROM dataset_batch WHERE tx=? AND idx=?',(row['id'],idx)).fetchone()
            if prior:
                if prior[0]!=fingerprint:raise ValueError('idempotency_conflict')
                continue
            if idx!=next_index or position+len(rows)>MAX_DATASET_ROWS:
                raise ValueError('invalid_batch')
            if origin is not None:
                if not 1<=len(rows)<=1000:raise ValueError('schema_revision_rows_changed')
                expected=self._read_rows(origin,position,len(rows),1024*1024,cancel,deadline)
                if expected['rows']!=rows:raise ValueError('schema_revision_rows_changed')
            if multi and rows:
                _,start,member=members[sid]
                self._check_source_rows(member,position-start,columns,rows)
            new_batches.append((row['id'],idx,fingerprint))
            encoded_batches.append(raw)
            position+=len(rows);next_index+=1
            dataset_digest=digest({'previous':dataset_digest,'index':idx,'hash':fingerprint})
        if not new_batches:
            return self._result(row)
        raw=b''.join(encoded_batches)
        charge=row['bytes']+len(raw)
        if charge>cfg['dataset_temp_limit_bytes']:
            raise ValueError('quota_exceeded')
        self._budget_update(principal,row['id'],'dataset',charge*2,1,charge)
        self._check(cancel,deadline)
        path=self._path(row['id'])
        before=path.stat().st_size
        try:
            db.undo.append(lambda:self._truncate(path,before))
            prefix=self._prefix_state(row,path,cancel,deadline)
            self._write(path,raw,append=True)
            length,full_hash=self._append_evidence_hash(row,path,prefix,raw,cancel,deadline)
            db.execute('UPDATE dataset_bytes SET length=?,hash=? WHERE tx=?',(length,full_hash,row['id']))
            self._check(cancel,deadline)
            for receipt in new_batches:
                db.execute('INSERT INTO dataset_batch VALUES(?,?,?)',receipt)
            db.execute('UPDATE dataset_transaction SET bytes=?,row_count=?,digest=? WHERE id=?',
                       (charge,position,dataset_digest,row['id']))
        except BaseException:
            with path.open('r+b') as stream:
                stream.truncate(before)
            raise
        return self._result(self._owned(db,row['id'],principal))

    def confirm(self, tx, expected_digest, principal):
        """Only the authenticated user HTTP endpoint calls this method."""
        require_principal(principal)
        self._maintain(principal,recover_ref=tx)
        cfg = self._configuration(principal)
        with self._db() as db:
            row = self._owned(db,tx,principal)
            if row['state']!='prepared':
                raise ValueError('transaction_not_prepared')
            if row['digest']!=expected_digest:
                raise ValueError('confirmation_changed')
            if row['config_digest']!=digest(cfg):
                raise ValueError('configuration_changed')
            revision=json.loads(row['body']).get('plan',{}).get('schema_revision_of')
            if revision:self._schema_revision_origin(revision,principal,db)
            self._source(json.loads(row['source_ref']),row['source_hash'],principal)
            token = secrets.token_urlsafe(32)
            db.execute('UPDATE dataset_transaction SET confirmation_hash=?,confirmation_at=? WHERE id=?',
                       (hashlib.sha256(token.encode()).hexdigest(),stamp(),tx))
            return {'confirmation_ref':token,'transaction_ref':tx,'digest':expected_digest}

    def _commit(self,payload,principal,cancel,deadline):
        cfg = self._configuration(principal)
        with self._db(cancel,deadline) as db:
            row = self._owned(db,payload.get('transaction_ref'),principal)
            if row['state']=='cancelled':
                raise ValueError('transaction_cancelled')
            token = payload.get('confirmation_ref')
            if (not isinstance(token,str) or not row['confirmation_hash'] or
                    not secrets.compare_digest(hashlib.sha256(token.encode()).hexdigest(),row['confirmation_hash'])):
                raise ValueError('confirmation_required')
            if row['state']=='committed':
                return self._result(row)
            if row['state']!='prepared' or not row['confirmation_at'] or datetime.fromisoformat(row['confirmation_at']) < datetime.now(timezone.utc)-timedelta(minutes=15):
                raise ValueError('confirmation_expired')
            if row['config_digest']!=digest(cfg):
                raise ValueError('configuration_changed')
            revision=json.loads(row['body']).get('plan',{}).get('schema_revision_of')
            if revision:
                self._schema_revision_origin(revision,principal,db,cancel,deadline)
                db.before_commit.append(lambda:self._schema_revision_origin(revision,principal,db,cancel,deadline))
            self._destination(json.loads(row['body']).get('save_plan',{}).get('folder_id'),principal)
            destination=json.loads(row['body'])
            if destination.get('plan',{}).get('destination_selected'):
                self._destination_unique(db,row,destination['save_plan']['name'],destination['save_plan'].get('folder_id'),principal)
            self._source(json.loads(row['source_ref']),row['source_hash'],principal)
            self._budget_update(principal,row['id'],'dataset',row['bytes']*2,1,row['bytes'])
            self._check(cancel,deadline)
            source = self._path(row['id'])
            target = self._path(row['id'],final=True)
            evidence = db.execute('SELECT length,hash FROM dataset_bytes WHERE tx=?',(row['id'],)).fetchone()
            if source.is_symlink() or evidence is None:
                raise ValueError('dataset_content_changed')
            fingerprint = self._fingerprint(source)
            hasher = hashlib.sha256()
            lines = 0
            fd = os.open(source, os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0))
            with os.fdopen(fd, 'rb') as stream:
                while block := stream.read(1024 * 1024):
                    self._check(cancel, deadline)
                    hasher.update(block)
                    lines += block.count(b'\n')
                if self._file_fingerprint(os.fstat(stream.fileno())) != fingerprint:
                    raise ValueError('dataset_content_changed')
            if (self._fingerprint(source) != fingerprint or fingerprint[2] != evidence['length']
                    or hasher.hexdigest() != evidence['hash'] or lines != row['row_count']):
                raise ValueError('dataset_content_changed')
            moved = False
            try:
                os.replace(source,target)
                db.undo.append(lambda:os.replace(target,source) if target.exists() else None)
                moved = True
                self._check(cancel,deadline)
                expires = (datetime.now(timezone.utc)+timedelta(days=cfg['dataset_retention_days'])).isoformat()
                db.execute("UPDATE dataset_transaction SET state='committed',dataset_id=?,expires_at=? WHERE id=?",
                           (row['id'],expires,row['id']))
                db.before_commit.append(lambda:self._source(json.loads(row['source_ref']),row['source_hash'],principal))
                db.after_commit.append(lambda:self._budget_update(principal,row['id'],'dataset',row['bytes'],1,0,formal=True))
            except BaseException:
                if moved:
                    os.replace(target,source)
                raise
            return self._result(self._owned(db,row['id'],principal))

    @staticmethod
    def _truncate(path,length):
        fd = os.open(path,os.O_RDWR|getattr(os,'O_NOFOLLOW',0))
        with os.fdopen(fd,'r+b') as stream:
            stream.truncate(length)
            stream.flush()
            os.fsync(stream.fileno())

    def _prepared_preview(self,payload,principal,cancel,deadline):
        """Read a bounded prefix of the owner's sealed result, without saving it."""
        if set(payload)-{'action','transaction_ref','expected_digest','limit','max_bytes'}:
            raise ValueError('invalid_dataset_preview')
        limit=payload.get('limit',50);maximum=payload.get('max_bytes',512*1024)
        if (type(limit) is not int or not 1<=limit<=50 or type(maximum) is not int
                or not 1<=maximum<=512*1024 or not isinstance(payload.get('expected_digest'),str)):
            raise ValueError('invalid_dataset_preview')
        with self._db(cancel,deadline,commit_read=False) as db:
            row=self._owned(db,payload.get('transaction_ref'),principal)
            if row['state']!='prepared':raise ValueError('dataset_preview_not_ready')
            if row['digest']!=payload['expected_digest']:raise ValueError('confirmation_changed')
            self._source(json.loads(row['source_ref']),row['source_hash'],principal,db=db,
                         cancel_event=cancel,deadline=deadline)
            body=json.loads(row['body'])
            result={'transaction_ref':row['id'],'digest':row['digest'],'state':'prepared',
                    'preview_only':True,'schema':body['schema'],'rows':[],
                    'total_rows':row['row_count'],'offset':0,'next_offset':0,
                    'truncated':row['row_count']>0}
            if len(encode(result))>maximum:raise ValueError('dataset_preview_payload_limit')
            evidence=db.execute('SELECT length,hash FROM dataset_bytes WHERE tx=?',(row['id'],)).fetchone()
            if evidence is None or not evidence['hash']:raise ValueError('dataset_content_changed')
            fd=os.open(self._path(row['id']),os.O_RDONLY|getattr(os,'O_NOFOLLOW',0))
            with os.fdopen(fd,'rb') as stream:
                before=os.fstat(stream.fileno())
                if not stat.S_ISREG(before.st_mode) or before.st_nlink!=1:raise ValueError('dataset_store_unavailable')
                if before.st_size!=evidence['length']:raise ValueError('dataset_content_changed')
                # Bind the preview to seal's complete evidence, including rows
                # outside this bounded prefix. Stream bytes; never materialize it.
                hasher=hashlib.sha256()
                while True:
                    self._check(cancel,deadline)
                    block=stream.read(1024*1024)
                    if not block:break
                    hasher.update(block)
                if hasher.hexdigest()!=evidence['hash']:raise ValueError('dataset_content_changed')
                stream.seek(0)
                for _ in range(min(limit,row['row_count'])):
                    self._check(cancel,deadline)
                    line=stream.readline(maximum+1)
                    if not line:raise ValueError('dataset_store_unavailable')
                    if len(line)>maximum or not line.endswith(b'\n'):
                        if not result['rows']:raise ValueError('dataset_preview_payload_limit')
                        break
                    value=json.loads(line)
                    result['rows'].append(value)
                    result['next_offset']=len(result['rows'])
                    result['truncated']=result['next_offset']<row['row_count']
                    if len(encode(result))>maximum:
                        result['rows'].pop();result['next_offset']=len(result['rows']);result['truncated']=True
                        if not result['rows']:raise ValueError('dataset_preview_payload_limit')
                        break
                after=os.fstat(stream.fileno())
                if (before.st_size,before.st_mtime_ns,before.st_ctime_ns)!=(after.st_size,after.st_mtime_ns,after.st_ctime_ns):
                    raise ValueError('dataset_content_changed')
            self._check(cancel,deadline)
            return result

    def _read(self,payload,principal,cancel,deadline):
        offset,limit = payload.get('offset',0),payload.get('limit',50)
        maximum = payload.get('max_bytes',1024*1024)
        if type(offset) is not int or offset<0 or type(limit) is not int or not 1<=limit<=100 or type(maximum) is not int or not 1<=maximum<=1024*1024:
            raise ValueError('invalid_dataset_range')
        with self._db(cancel,deadline) as db:
            row = self._owned(db,payload.get('dataset_ref'),principal,asset=True)
            if row['state']!='committed' or not row['expires_at'] or row['expires_at']<=stamp():
                raise ValueError('dataset_not_found')
            self._validate_copy_source(row,principal,db,cancel,deadline)
            return self._read_rows(row,offset,limit,maximum,cancel,deadline)

    def _read_rows(self,row,offset,limit,maximum,cancel=None,deadline=None):
        path = self._path(row['id'],final=True)
        if path.is_symlink():
            raise ValueError('dataset_store_unavailable')
        result,used = [],0
        # Same O_NOFOLLOW discipline as _iter_rows: the descriptor is the regular
        # file we validated, not something swapped into the path afterwards.
        descriptor=os.open(path,os.O_RDONLY|getattr(os,'O_NOFOLLOW',0))
        with os.fdopen(descriptor,'rb') as stream:
            stat_result=os.fstat(stream.fileno())
            fingerprint=(row['digest'],stat_result.st_ino,stat_result.st_size,stat_result.st_mtime_ns)
            cached=self._page_indexes.get(row['id'])
            if cached is None or cached[0]!=fingerprint:
                offsets=[0];index=0
                for index,line in enumerate(stream,1):
                    self._check(cancel,deadline)
                    if index%512==0: offsets.append(stream.tell())
                if index!=row['row_count']:raise ValueError('dataset_store_unavailable')
                if len(self._page_indexes)>=16:self._page_indexes.pop(next(iter(self._page_indexes)))
                cached=(fingerprint,offsets);self._page_indexes[row['id']]=cached
            bucket=min(offset//512,len(cached[1])-1)
            stream.seek(cached[1][bucket])
            for index,line in enumerate(stream,bucket*512):
                self._check(cancel,deadline)
                if index<offset:continue
                if not result and len(line)>maximum:raise ValueError('dataset_row_too_large')
                if len(result)>=limit or used+len(line)>maximum:break
                result.append(json.loads(line));used+=len(line)
        body = json.loads(row['body'])
        return {'dataset_ref':row['id'],'schema':body['schema'],'rows':result,'total_rows':row['row_count'],
                'offset':offset,'next_offset':offset+len(result),'truncated':offset+len(result)<row['row_count'],
                'source_sha256':row['source_hash'],'version':row['digest'],'expires_at':row['expires_at'],**self._source_metadata(row)}

    def _iter_rows(self,row,cancel=None,deadline=None):
        """Stream every committed row from disk once, without holding the full set.

        The export path must not materialize all rows in memory and must not
        re-read the file per page: one forward pass keeps peak memory bounded and
        removes the quadratic behaviour of per-row prefix scans.
        """
        path = self._path(row['id'],final=True)
        # O_NOFOLLOW closes the is_symlink() race: the descriptor we read from is the
        # regular file we just checked, not one swapped in afterwards.
        total=row['row_count'];seen=0
        stream=os.open(path,os.O_RDONLY|getattr(os,'O_NOFOLLOW',0))
        try:
            if os.fstat(stream).st_size==0 and total==0:
                os.close(stream)
                stream=None
                return
        except BaseException:
            os.close(stream)
            raise
        with os.fdopen(stream,'rb') as handle:
            for line in handle:
                self._check(cancel,deadline)
                if not line.endswith(b'\n'):
                    raise ValueError('dataset_store_unavailable')
                seen+=1
                yield json.loads(line)
        if seen!=total:
            raise ValueError('dataset_store_unavailable')

    def export_ok(self,payload,principal,*,cancel_event=None,deadline=None):
        """Read existing owner metadata without initializing or maintaining stores."""
        require_principal(principal)
        self._check(cancel_event,deadline)
        index=self.root/'index.sqlite'
        try:
            info=index.lstat()
            if self.root.is_symlink() or not stat.S_ISREG(info.st_mode) or info.st_nlink!=1:
                raise ValueError('dataset_store_unavailable')
            timeout=15 if deadline is None else min(15,max(0,deadline-time.monotonic()))
            with closing(sqlite3.connect(index.resolve().as_uri()+'?mode=ro',uri=True,timeout=timeout)) as db:
                db.row_factory=sqlite3.Row
                db.execute('PRAGMA query_only=ON')
                row=self._owned(db,payload.get('dataset_ref'),principal,asset=True)
                self._check(cancel_event,deadline)
                available=row['state']=='committed' and bool(row['expires_at']) and row['expires_at']>stamp()
                exports={}
                if available and db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='dataset_export'").fetchone():
                    for item in db.execute('SELECT format,state,receipt FROM dataset_export WHERE tx=? AND version=? AND default_name=1',
                                           (row['id'],row['digest'])):
                        exports[item['format']]={'state':item['state']}
                        if item['state']=='complete':
                            receipt=json.loads(item['receipt'])
                            if self._export_receipt_available(receipt,principal,cancel_event,deadline):exports[item['format']]['receipt']=receipt
                            else:exports[item['format']]['state']='missing'
                return {'available':available,'row_count':row['row_count'],'version':row['digest'],
                        'expires_at':row['expires_at'] if available else None,'exports':exports}
        except FileNotFoundError:
            raise ValueError('dataset_not_found') from None
        except (OSError,sqlite3.Error):
            raise ValueError('dataset_store_unavailable') from None

    def _export_receipt_available(self,receipt,principal,cancel,deadline):
        if self.export_file_status is None:return True
        try:self.export_file_status(receipt['file_id'],principal,cancel_event=cancel,deadline=deadline)
        except ValueError as exc:
            if str(exc)=='file_not_found':return False
            raise
        return True

    def _export(self,payload,principal,cancel,deadline):
        fmt=payload.get('format') or 'xlsx'
        if fmt not in ('xlsx','csv'):raise ValueError('invalid_export_format')
        with self._db(cancel,deadline) as db:
            row=self._owned(db,payload.get('dataset_ref'),principal,asset=True)
            if row['state']!='committed' or not row['expires_at'] or row['expires_at']<=stamp():
                raise ValueError('dataset_not_found')
            key=digest([principal.tenant_id,principal.account_id,row['id'],row['digest'],fmt,payload.get('name')])
        # Serialize only this immutable version/format, never hold the global
        # quota lease while generating bytes or publishing an asset.
        lease=LibraryQuotaLease(self.root/'exports'/key)
        until=min(deadline,time.monotonic()+15) if deadline is not None else time.monotonic()+15
        try:
            while True:
                self._check(cancel,deadline)
                try:lease.acquire();break
                except BlockingIOError:
                    if time.monotonic()>=until:raise ValueError('export_in_progress')
                    time.sleep(.025)
            with self._db(cancel,deadline) as db:
                fresh=self._owned(db,payload.get('dataset_ref'),principal,asset=True)
                if fresh['state']!='committed' or fresh['digest']!=row['digest'] or not fresh['expires_at'] or fresh['expires_at']<=stamp():
                    raise ValueError('dataset_not_found')
                prior=db.execute('SELECT * FROM dataset_export WHERE export_key=?',(key,)).fetchone()
                if prior and prior['state']=='complete' and self._export_receipt_available(json.loads(prior['receipt']),principal,cancel,deadline):
                    self._validate_copy_source(fresh,principal,db,cancel,deadline)
                    return {'ok':True,'result':json.loads(prior['receipt']),'error':None}
                attempt=prior['attempt']+(prior['state'] in ('failed','complete')) if prior else 0
                db.execute('INSERT OR REPLACE INTO dataset_export VALUES(?,?,?,?,?,?,?,NULL)',
                           (key,row['id'],row['digest'],fmt,payload.get('name') is None,attempt,'generating'))
            try:
                reply=self._export_once(payload,principal,cancel,deadline,'dataset-export-'+digest([key,attempt]))
            except Exception as exc:
                # Only a writer-confirmed non-publication can get a new key.
                # Unknown ordinary exceptions replay the old key like crashes.
                state='failed' if getattr(exc,'export_retry_safe',False) else 'unknown'
                with self._db(None,None) as db:
                    db.execute('UPDATE dataset_export SET state=? WHERE export_key=?',(state,key))
                raise
            # Save the durable publication receipt even if the caller vanished.
            with self._db(None,None) as db:
                db.execute("UPDATE dataset_export SET state='complete',receipt=? WHERE export_key=?",
                           (encode(reply['result']).decode(),key))
            return reply
        finally:lease.close()

    def _export_once(self,payload,principal,cancel,deadline,writer_key):
        import io as _io
        fmt=(payload.get('format') or 'xlsx')
        if fmt not in ('xlsx','csv'):
            raise ValueError('invalid_export_format')
        ref=payload.get('dataset_ref')
        with self._db(cancel,deadline) as db:
            row=self._owned(db,ref,principal,asset=True)
            if row['state']!='committed' or not row['expires_at'] or row['expires_at']<=stamp():
                raise ValueError('dataset_not_found')
            self._validate_copy_source(row,principal,db,cancel,deadline)
            body=json.loads(row['body']);schema=body.get('schema') or []
        if self.write_file is None and self.export_writer is None and self.export_stream_writer is None:
            raise ValueError('export_write_unavailable')
        from .export_stream import ReplayableExport, emit_table
        if fmt=='xlsx' and row['row_count']>MAX_XLSX_ROWS:
            raise ValueError('excel_row_limit_use_csv')
        check=lambda:self._check(cancel,deadline)
        created=datetime.fromisoformat(row['created_at']).replace(tzinfo=None).isoformat(timespec='seconds')
        def source_check():
            with self._db(cancel,deadline,commit_read=False) as db:
                fresh=self._owned(db,ref,principal,asset=True)
                if fresh['state']!='committed' or fresh['digest']!=row['digest'] or not fresh['expires_at'] or fresh['expires_at']<=stamp():
                    raise ValueError('dataset_not_found')
                self._validate_copy_source(fresh,principal,db,cancel,deadline)
        def emit(sink):
            source_check()
            emit_table(fmt,schema,lambda:self._iter_rows(row,cancel,deadline),sink,check,created)
            source_check()
        output=ReplayableExport(emit,check)
        keys=[c.get('key') or c.get('name') for c in schema]
        raw=(payload.get('name') or (body.get('save_plan') or {}).get('name') or '导出')
        if not isinstance(raw,str): raw='导出'
        # Safe basename: forbid path separators/control chars.
        name=re.sub(r'[\x00-\x1f\x7f/\\]','',raw).strip().strip('.') or '导出'
        name=re.sub(r'\.(xls|xlsm|xlsb|csv|txt|xlsx)$','',name,flags=re.IGNORECASE).strip() or '导出'
        suffix='.csv' if fmt=='csv' else '.xlsx'
        if len(name)>200-suffix.__len__(): name=name[:200-suffix.__len__()]
        name=name+suffix
        self._check(cancel,deadline)
        folder_id=body.get('save_plan',{}).get('folder_id')
        self._destination(folder_id,principal)
        if self.export_stream_writer is not None:
            written=self.export_stream_writer(name,output,principal,folder_id=folder_id,
                idempotency_key=writer_key,cancel_event=cancel,deadline=deadline)
        else:
            # Legacy byte callback compatibility; native composition always
            # supplies the managed streaming writer below this boundary.
            buf=_io.BytesIO();output.write_to(buf);data=buf.getvalue()
            if self.export_writer is not None:
                written=self.export_writer(name,data,principal,folder_id=folder_id,idempotency_key=writer_key)
            else:
                written=self.write_file(name,data,principal,folder_id=folder_id) if folder_id else self.write_file(name,data,principal)
        if not isinstance(written,dict) or not written.get('file_id'): raise ValueError('export_write_unavailable')
        return {'ok':True,'result':{'file_id':written['file_id'],'name':written.get('name') or name,
                'version':row['digest'],'format':fmt,'row_count':row['row_count'],
                'column_count':len(keys),'size_bytes':written.get('size_bytes',output.size_bytes)},'error':None}


    def _active_account(self, account, principal):
        if self.directory is None:raise ValueError('user_directory_unavailable')
        result=self.directory.validate_user(account,require_principal(principal))
        return result.get('id')==account and result.get('active') is True

    def set_viewers(self, dataset_ref, recipient_ids, principal, *, expected_version):
        require_principal(principal)
        if not isinstance(recipient_ids,list) or len(recipient_ids)>50 or any(not isinstance(x,str) or not x or len(x)>100 for x in recipient_ids):
            raise ValueError('invalid_dataset_viewers')
        if not self._active_account(principal.account_id,principal):
            raise ValueError('dataset_not_found')
        self._maintain(principal)
        with self._db() as db:
            row=self._owned(db,dataset_ref,principal,asset=True)
            if row['state']!='committed' or not row['expires_at'] or row['expires_at']<=stamp():
                raise ValueError('dataset_not_found')
            if row['digest']!=expected_version:
                raise ValueError('confirmation_changed')
            recipients=sorted(set(recipient_ids))
            if any(not self._active_account(x,principal) for x in recipients):
                raise ValueError('recipient_not_found')
            db.execute('DELETE FROM dataset_viewer WHERE dataset_id=?',(row['id'],))
            for who in recipients:
                db.execute('INSERT INTO dataset_viewer VALUES(?,?,?,?,?)',(row['id'],row['tenant'],row['owner'],who,row['digest']))
            return {'dataset_ref':row['id'],'version':row['digest'],'recipients':recipients,'access':'view-only'}

    @staticmethod
    def _view_permissions():
        return {'view':True,'download':False,'copy':False,'reshare':False,'write':False}

    def _visible(self, db, dataset_ref, principal):
        row=db.execute("SELECT t.* FROM dataset_transaction t WHERE t.dataset_id=? AND t.tenant=? AND t.state='committed' AND (t.owner=? OR EXISTS(SELECT 1 FROM dataset_viewer v WHERE v.dataset_id=t.id AND v.tenant=t.tenant AND v.owner=t.owner AND v.recipient=? AND v.version=t.digest))",(dataset_ref,principal.tenant_id,principal.account_id,principal.account_id)).fetchone()
        if (row is None or not row['expires_at'] or row['expires_at']<=stamp()
                or not self._active_account(row['owner'],principal)
                or not self._active_account(principal.account_id,principal)):
            raise ValueError('dataset_not_found')
        return row

    def view(self, dataset_ref, principal, *, limit=100, max_bytes=1048576):
        require_principal(principal)
        if type(limit) is not int or not 1<=limit<=100 or type(max_bytes) is not int or not 1<=max_bytes<=1048576:
            raise ValueError('invalid_dataset_range')
        with self._db() as db:
            row=self._visible(db,dataset_ref,principal)
            result=self._read_rows(row,0,limit,max_bytes)
            # A stable prefix window cannot be changed into an unbounded export
            # by paging. Budget includes schema and the entire response.
            visible={k:result[k] for k in ('dataset_ref','schema','rows','total_rows','version','expires_at')}
            visible.update(permissions=self._view_permissions(),truncated=len(result['rows'])<result['total_rows'],preview_limit=100)
            while len(encode(visible))>max_bytes and visible['rows']:
                visible['rows'].pop();visible['truncated']=True
            if len(encode(visible))>max_bytes or not visible['rows'] and result['total_rows']:
                raise ValueError('dataset_row_too_large')
            self._visible(db,dataset_ref,principal)
            return visible

    def shared_views(self, principal):
        require_principal(principal)
        if not self._active_account(principal.account_id,principal):return {'items':[]}
        with self._db() as db:
            rows=db.execute("SELECT t.* FROM dataset_transaction t JOIN dataset_viewer v ON v.dataset_id=t.id AND v.tenant=t.tenant AND v.owner=t.owner AND v.version=t.digest WHERE v.tenant=? AND v.recipient=? AND t.state='committed' AND t.expires_at>? ORDER BY t.created_at DESC LIMIT 100",(principal.tenant_id,principal.account_id,stamp())).fetchall()
            items=[]
            for row in rows:
                if not self._active_account(row['owner'],principal):continue
                body=json.loads(row['body'])
                items.append({'dataset_ref':row['id'],'name':body.get('save_plan',{}).get('name',''),'version':row['digest'],'expires_at':row['expires_at'],'row_count':row['row_count'],'permissions':self._view_permissions()})
            return {'items':items}

    def _maintenance_rows(self, db, key, where, args, limit, principal):
        if principal is not None:key=key+":"+digest({"tenant":principal.tenant_id,"owner":principal.account_id})
        stored=db.execute('SELECT value FROM dataset_maintenance WHERE key=?',(key,)).fetchone()
        try:
            cursor=json.loads(stored[0]) if stored else None
            if not isinstance(cursor,list) or len(cursor)!=2 or any(not isinstance(x,str) for x in cursor):cursor=None
        except ValueError:cursor=None
        base='SELECT * FROM dataset_transaction WHERE ('+where+')'
        if principal is not None:
            base+=' AND tenant=? AND owner=?'
            args=(*args,principal.tenant_id,principal.account_id)
        rows=db.execute(base+' AND (created_at,id)>(?,?) ORDER BY created_at,id LIMIT ?',(*args,*cursor,limit)).fetchall() if cursor else []
        if not rows:rows=db.execute(base+' ORDER BY created_at,id LIMIT ?',(*args,limit)).fetchall()
        if rows:db.execute('INSERT OR REPLACE INTO dataset_maintenance VALUES(?,?)',(key,json.dumps([rows[-1]['created_at'],rows[-1]['id']])))
        return rows

    def cleanup_expired(self, principal=None, *, maintenance=None, limit=100):
        """Internal platform maintenance; never exposed to worker/user RPC.

        Uses only registered provider metadata, not a fabricated owner identity.
        Access barriers commit before unlink, and failed unlinks remain charged.
        """
        if principal is None and maintenance is None:raise ValueError('maintenance_unavailable')
        if principal is not None:require_principal(principal)
        if type(limit) is not int or not 1<=limit<=1000:raise ValueError('invalid_cleanup_limit')
        result={'expired':0,'errors':0,'released':0}
        if not (self.root/'index.sqlite').exists():return result
        if principal is not None:self._reconcile_budget(principal)
        current=stamp()
        with self._db(commit_read=False) as db:
            rows=self._maintenance_rows(db,'expiry',"(state='committed' AND expires_at<=?) OR (state IN ('building','prepared') AND json_valid(body) AND json_type(body,'$.save_plan.retention_days')='integer' AND json_extract(body,'$.save_plan.retention_days') BETWEEN 1 AND 3650 AND datetime(created_at,'+'||json_extract(body,'$.save_plan.retention_days')||' days')<=datetime(?))",(current,current),limit,principal)
            for row in rows:
                try:
                    if row['state']!='committed':
                        days=json.loads(row['body']).get('save_plan',{}).get('retention_days')
                        if type(days) is not int or not 1<=days<=3650:raise ValueError('configuration_required')
                    self._close_transaction(db,row,'expired');result['expired']+=1
                except (ValueError,TypeError):result['errors']+=1
        with self._db(commit_read=False) as db:
            rows=self._maintenance_rows(db,'unlink',"state IN ('cancelled','expired') AND bytes>0",(),limit,principal)
            for row in rows:
                try:
                    self._remove_owned_object(row['id']);self._remove_owned_object(row['id'],final=True)
                except (OSError,ValueError):
                    if principal is not None:self._budget_transition(principal,row['id'],'cleanup_pending')
                    result['errors']+=1;continue
                db.execute('UPDATE dataset_transaction SET bytes=0 WHERE id=?',(row['id'],));result['released']+=1
                if principal is not None:db.after_commit.append(lambda resource=row['id']:self._budget_transition(principal,resource,'release'))
        if maintenance is not None:
            with self._budget_db() as journal:
                failed=journal.execute("SELECT resource_id FROM allocation WHERE purpose='dataset' AND termination='failed'").fetchall()
            with self._db(commit_read=False) as db:
                for allocation in failed:
                    resource=allocation['resource_id']
                    existing=db.execute('SELECT state FROM dataset_transaction WHERE id=?',(resource,)).fetchone()
                    if existing is not None:continue
                    try:self._remove_owned_object(resource);self._remove_owned_object(resource,final=True)
                    except (OSError,ValueError):result['errors']+=1
            with self._budget_db() as journal:
                allocations=journal.execute("SELECT * FROM allocation WHERE purpose IN ('dataset','dataset-template')").fetchall()
            for allocation in allocations:
                if principal is not None and (allocation['tenant'],allocation['owner'])!=(principal.tenant_id,principal.account_id):continue
                if self.verify_deleted(allocation['resource_id']):
                    try:self._maintenance_release(allocation['resource_id'],maintenance)
                    except (ValueError, OSError):result['errors']+=1
        return result


    def verify_deleted(self, resource_id):
        """Internal budget verifier: no payload path/owner and no metadata-zero shortcut."""
        if not isinstance(resource_id,str) or not re.fullmatch('[0-9a-f]{32}',resource_id):return False
        index=self.root/'index.sqlite'
        if self.root.is_symlink() or self.root.resolve()!=self.root or index.is_symlink():return False
        state=None
        if index.exists():
            with closing(sqlite3.connect(index.as_uri()+'?mode=ro',uri=True)) as db:
                exists=db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='dataset_transaction'").fetchone()
                row=db.execute('SELECT state FROM dataset_transaction WHERE id=?',(resource_id,)).fetchone() if exists else None
                state=row[0] if row is not None else None
                if state is not None and state not in ('cancelled','expired'):return False
        for folder in ('staging','objects'):
            directory=self.root/folder
            if directory.is_symlink() or directory.resolve().parent!=self.root:return False
            if os.path.lexists(directory/(resource_id+'.jsonl')):return False
        with self._budget_db() as db:
            row=db.execute('SELECT purpose,termination FROM allocation WHERE resource_id=?',(resource_id,)).fetchone()
        return row is not None and row[0]=='dataset' and (state in ('cancelled','expired') or row[1]=='failed')

    def _maintenance_release(self, resource_id, maintenance):
        """Platform-injected fixed-provider handle; never present on worker RPC."""
        if not callable(getattr(maintenance,'release_deleted',None)):
            raise ValueError('maintenance_unavailable')
        with self._budget_db() as db:
            row=db.execute('SELECT * FROM allocation WHERE resource_id=?',(resource_id,)).fetchone()
            if row is None:return
            receipt=json.loads(row['receipt'])
            if receipt and receipt['state']=='released':return
            pending=json.loads(row['pending_request']) if row['pending_request'] else None
            if pending and pending.get('action')=='maintenance_release':
                request=pending
            elif receipt:
                request={'action':'maintenance_release','reservation_id':receipt['reservation_id'],'resource_id':resource_id,'expected_revision':receipt['revision'],'idempotency_key':digest({'resource':resource_id,'action':'maintenance_release','revision':receipt['revision']})}
            elif pending and pending.get('action')=='reserve' and row['termination']=='failed':
                request={'action':'maintenance_release','reservation_id':None,'resource_id':resource_id,'expected_revision':1,'idempotency_key':digest({'resource':resource_id,'action':'maintenance_release','reserve':pending}), 'reserve_request':pending}
            else:return
            db.execute('UPDATE allocation SET pending_request=? WHERE resource_id=?',(encode(request).decode(),resource_id));db.commit()
            result=maintenance.release_deleted(**{k:v for k,v in request.items() if k!='action'})
            if not isinstance(result,dict) or result.get('ok') is not True or result.get('state')!='released' or (receipt and result.get('reservation_id')!=receipt['reservation_id']) or not result.get('reservation_id') or result.get('resource_id')!=resource_id or type(result.get('revision')) is not int:
                raise ValueError(result.get('error','invalid_budget_receipt') if isinstance(result,dict) else 'invalid_budget_receipt')
            db.execute("UPDATE allocation SET receipt=?,pending_request='' WHERE resource_id=?",(encode(result).decode(),resource_id))
