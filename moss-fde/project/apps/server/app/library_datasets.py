"""Private library datasets. Provider-owned objects and atomic publication index.

The platform metadata/configuration DB is read-only. User confirmation is a
trusted HTTP operation, deliberately absent from the worker invoke interface.
"""
from contextlib import closing, contextmanager
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation, Inexact, Rounded, localcontext
import hashlib
import json
import os
import re
from pathlib import Path
import secrets
import sqlite3
import stat
import time
import fcntl
from .library_sizes import parse_size_bytes
from .file_lifecycle import intake_reserved_bytes

MAX_DATASET_ROWS = 500_000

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

    def execute(self, *args):
        return self.db.execute(*args)

    def rollback_files(self):
        for action in reversed(self.undo):
            action()


def managed_file_writer(file_store, storage_control, disk_path, datasets_root):
    """Reusable platform managed writer (quota lease + owner + lifecycle + failure cleanup).

    Shared by the authenticated HTTP provider and the hosted provider factory so
    neither duplicates quota logic nor references a private HTTP closure.
    """
    import hashlib
    def write(name, data, principal):
        lease = LibraryQuotaLease(Path(datasets_root))
        lease.acquire()
        try:
            cfg = storage_control.get_config(principal.tenant_id).get('library', {})
            usage = storage_control.library_usage(principal.tenant_id, principal.account_id)
            cnt = cfg.get('count_limit'); sz = cfg.get('size_limit_bytes')
            if (cnt is not None and usage['count'] >= int(cnt)) or (sz is not None and usage['size_bytes'] + len(data) > int(sz)):
                raise ValueError('quota_exceeded')
            media_type = 'text/csv' if name.lower().endswith('.csv') else 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
            rec = file_store.define(name, media_type,
                                    source='数据导出', tenant=principal.tenant_id, owner_account_id=principal.account_id, size_bytes=0)
            path = Path(disk_path(rec['id'], rec['name']))
            try:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(data)
                content_hash = hashlib.sha256(data).hexdigest()
                file_store.update_size(rec['id'], f"{len(data)/1024:.1f} KB", len(data), content_hash)
                return {'file_id': rec['id'], 'name': rec['name']}
            except BaseException:
                path.unlink(missing_ok=True)
                file_store.delete(rec['id'])
                raise
        finally:
            lease.close()
    return write


class DatasetService:
    supports_cancellation = True

    def __init__(self, db_path, root, sources, write_file=None):
        self.db_path = Path(db_path).resolve()
        self.root = Path(root).resolve()
        self.sources = sources
        self.write_file = write_file
        self._page_indexes = {}  # At most 16 sparse indexes, never row values.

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
            db.execute('''CREATE TABLE IF NOT EXISTS dataset_template(
              id TEXT PRIMARY KEY,tenant TEXT NOT NULL,owner TEXT NOT NULL,idem TEXT NOT NULL,
              name TEXT NOT NULL,body TEXT NOT NULL,version TEXT NOT NULL,bytes INTEGER NOT NULL,created_at TEXT NOT NULL,
              UNIQUE(tenant,owner,idem))''')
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
            else:
                db.rollback()
        except BaseException:
            if db is not None:
                db.rollback()
            if 'transaction' in locals():
                transaction.rollback_files()
            raise
        finally:
            if db is not None:
                db.close()
            lease.close()

    def _configuration(self, principal):
        try:
            with closing(sqlite3.connect(self.db_path.as_uri()+'?mode=ro',uri=True)) as db:
                row = db.execute("SELECT value FROM storage_control_config WHERE tenant_id=? AND key='default'",
                                 (principal.tenant_id,)).fetchone()
                cfg = json.loads(row[0])['library'] if row else {}
        except (sqlite3.Error,ValueError,KeyError,TypeError):
            raise ValueError('configuration_required') from None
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

    def _legacy_usage(self, principal):
        with closing(sqlite3.connect(self.db_path.as_uri()+'?mode=ro',uri=True)) as db:
            columns = {row[1] for row in db.execute('PRAGMA table_info(file)')}
            readable_size = 'size' if 'size' in columns else "'' AS size"
            query = 'SELECT size_bytes,'+readable_size+' FROM file WHERE tenant=? AND owner_account_id=?'
            if db.execute("SELECT 1 FROM sqlite_master WHERE name='file_lifecycle'").fetchone():
                query += " AND id NOT IN (SELECT file_id FROM file_lifecycle WHERE lifecycle='expired')"
            rows = db.execute(query,(principal.tenant_id,principal.account_id)).fetchall()
        size = 0
        for raw_bytes,human_size in rows:
            try:
                actual = int(raw_bytes or 0)
            except (TypeError,ValueError):
                actual = 0
            size += actual if actual>0 else parse_size_bytes(human_size)
        return len(rows),size

    def _quota(self, db, principal, cfg, new_bytes=0, new_count=0, excluding=None, new_temporary_bytes=None, report=False):
        count,size = self._legacy_usage(principal)
        scan_bytes = dataset_scan_reservations(self.root, principal.tenant_id, principal.account_id)
        asset_bytes = dataset_asset_reservations(self.root, principal.tenant_id, principal.account_id)
        rows = db.execute("SELECT id,state,bytes FROM dataset_transaction WHERE tenant=? AND owner=? AND bytes>0",
                          (principal.tenant_id,principal.account_id)).fetchall()
        templates=db.execute('SELECT COUNT(*),COALESCE(SUM(bytes),0) FROM dataset_template WHERE tenant=? AND owner=?',(principal.tenant_id,principal.account_id)).fetchone()
        count+=templates[0];size+=templates[1]
        temporary = ((new_bytes//2 if new_temporary_bytes is None else new_temporary_bytes)
                     +intake_reserved_bytes(self.db_path,principal.tenant_id,principal.account_id)
                     +scan_bytes+asset_bytes)
        for row in rows:
            if row['id'] == excluding:
                continue
            count += 1
            if row['state']!='committed':
                temporary += row['bytes']
            size += row['bytes'] if row['state']=='committed' else row['bytes']*2
        size += scan_bytes
        count_exceeded = cfg['count_limit'] is not None and count+new_count > cfg['count_limit']
        size_exceeded = cfg['size_limit_bytes'] is not None and size+new_bytes > cfg['size_limit_bytes']
        if not report and (temporary>cfg['dataset_temp_limit_bytes'] or count_exceeded or size_exceeded):
            raise ValueError('quota_exceeded')
        return {'temporary_limit_bytes':cfg['dataset_temp_limit_bytes'],'temporary_used_bytes':temporary,'temporary_available_bytes':max(0,cfg['dataset_temp_limit_bytes']-temporary),'retention_days':cfg['dataset_retention_days'],'library_limit_bytes':cfg['size_limit_bytes'],'maximum_source_bytes':1024**3}

    def _owned(self, db, ref, principal, asset=False):
        if not isinstance(ref,str) or not ref or len(ref)>100:
            raise ValueError('dataset_not_found')
        field = 'dataset_id' if asset else 'id'
        row = db.execute(f'SELECT * FROM dataset_transaction WHERE {field}=? AND tenant=? AND owner=?',
                         (ref,principal.tenant_id,principal.account_id)).fetchone()
        if row is None:
            raise ValueError('dataset_not_found')
        return row

    def _source(self, source_ref, source_hash, principal, cancel=None, deadline=None):
        if isinstance(source_ref,dict) and source_ref.get('kind')=='source_set':
            if digest(source_ref)!=source_hash:
                raise ValueError('source_changed')
            for item in source_ref['sources']:
                self.sources.invoke({'action':'describe','source_ref':item['source_ref'],
                    'expected_source_sha256':item['source_sha256'],'expected_version':item['source_version']},
                    principal,cancel_event=cancel,deadline=deadline)
            return {'source_ref':source_ref,'source_sha256':source_hash,'version':source_hash,'name':'combined'}
        return self.sources.invoke({'action':'describe','source_ref':source_ref,
                                    'expected_source_sha256':source_hash},principal,
                                    cancel_event=cancel,deadline=deadline)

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
            if not 1<=start<=end<=1048576 or not col_number(left)<=col_number(right)<=16384 or any(not col_number(left)<=col_number(c)<=col_number(right) for c in columns):raise ValueError('invalid_source_manifest')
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
    def _row_location(manifest, schema, index, values, source_id=None):
        for item in manifest['sources']:
            if index>=item['record_count']:
                index-=item['record_count'];continue
            for lo,hi in item['row_spans']:
                if index>hi-lo:
                    index-=hi-lo+1;continue
                actual=lo+index
                expected={'source_id':item['source_id'],'sheet':item['sheet'],'row':actual,
                    'cells':[c['source_column']+str(actual) for c in schema]}
                if (not isinstance(values.get('__source'),dict) or type(values['__source'].get('row')) is not int
                        or values.get('__source')!=expected) or (source_id is not None and source_id!=item['source_id']):
                    raise ValueError('invalid_dataset_source_mapping')
                return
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

    def _result(self, row):
        body = json.loads(row['body'])
        return {'transaction_ref':row['id'],'digest':row['digest'],'state':row['state'],
                'summary':body.get('summary',{}),'row_count':row['row_count'],
                'save_plan':{} if row['state'] in ('cancelled','expired') else {**body.get('save_plan',{}),'estimated_bytes':row['bytes']},
                'cleanup_pending':row['state'] in ('cancelled','expired') and row['bytes']>0,
                'reserved_bytes':row['bytes'] if row['state']=='committed' else row['bytes']*2,
                'dataset_ref':row['dataset_id'],'expires_at':row['expires_at'],**self._source_metadata(row)}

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
                     (datetime.fromisoformat(row['created_at'])+timedelta(days=body['save_plan']['retention_days'])).isoformat())
            if row['state'] not in ('prepared','committed') or expires<=stamp():
                raise ValueError('evidence_state_unavailable')
            source=self._source(json.loads(row['source_ref']),row['source_hash'],principal,cancel_event,deadline)
            expected={'transaction_ref':row['id'],'dataset_ref':row['dataset_id'],'digest':row['digest'],
                      'version':row['digest'],'state':row['state'],'row_count':row['row_count'],
                      'source_ref':source['source_ref'],'source_sha256':row['source_hash'],
                      'source_version':source['version'],'summary':summary,**self._source_metadata(row)}
            if any(key in reference and reference[key]!=value for key,value in expected.items()):
                raise ValueError('evidence_reference_changed')
            result={'kind':'fact','source_ref':source['source_ref'],'source_sha256':row['source_hash'],
                    'source_version':source['version'],'transaction_ref':row['id'],'digest':row['digest'],
                    'state':row['state'],'scope':body['plan'].get('scope',{}),'expires_at':expires,**self._source_metadata(row)}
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
                    if source['source_ref'].get('kind')=='source_set':
                        self._row_location(source['source_ref'],body['schema'],count-1,values)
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
            self._source(source['source_ref'],row['source_hash'],principal,cancel_event,deadline)
            self._check(cancel_event,deadline)
            if expires<=stamp():raise ValueError('evidence_state_unavailable')
            return {**result,'kind':'calculation','statistics':statistics,'complete_dataset':True,
                    'completeness_scope':'sealed_dataset_only'}

    @staticmethod
    def _template_result(row):
        return {'template_ref':row['id'],'name':row['name'],'definition':json.loads(row['body']),'version':row['version']}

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
            cfg=self._configuration(principal);charge=len(raw)+len(name.encode('utf-8'))
            self._quota(db,principal,cfg,charge,1,new_temporary_bytes=0)
            self._check(cancel,deadline)
            identifier='tmpl_'+secrets.token_hex(16)
            db.execute('INSERT INTO dataset_template VALUES(?,?,?,?,?,?,?,?,?)',(identifier,principal.tenant_id,principal.account_id,key,name,raw.decode(),version,charge,stamp()))
            return self._template_result(db.execute('SELECT * FROM dataset_template WHERE id=?',(identifier,)).fetchone())

    @staticmethod
    def _close_transaction(db, row, state):
        # Make the access barrier and metadata purge durable before deletion.
        db.execute("UPDATE dataset_transaction SET state=?,body='{}',source_ref='{}',source_hash='',row_count=0,confirmation_hash=NULL,confirmation_at=NULL WHERE id=?",(state,row['id']))
        db.execute('DELETE FROM dataset_batch WHERE tx=?',(row['id'],))
        db.execute('DELETE FROM dataset_bytes WHERE tx=?',(row['id'],))
        db.execute('DELETE FROM dataset_viewer WHERE dataset_id=?',(row['id'],))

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
            status=os.fstat(stream.fileno());size=status.st_size
            if not stat.S_ISREG(status.st_mode) or status.st_nlink!=1: raise ValueError('dataset_store_unavailable')
            if size<evidence['length'] or moved and size!=evidence['length']: raise ValueError('dataset_content_changed')
            remaining=evidence['length'];hasher=hashlib.sha256()
            while remaining:
                self._check(cancel,deadline)
                block=stream.read(min(remaining,1024*1024))
                if not block: raise ValueError('dataset_content_changed')
                remaining-=len(block);hasher.update(block)
            if hasher.hexdigest()!=evidence['hash']: raise ValueError('dataset_content_changed')
            self._check(cancel,deadline)
            if not moved and size>evidence['length']:
                stream.truncate(evidence['length']);stream.flush();os.fsync(stream.fileno())
        if moved:
            self._check(cancel,deadline)
            os.replace(target,path)

    def _maintain(self, principal, cancel=None, deadline=None, *, recover_ref=None):
        if not (self.root/'index.sqlite').exists(): return
        with self._db(cancel,deadline,commit_read=False) as db:
            rows=db.execute("SELECT * FROM dataset_transaction WHERE tenant=? AND owner=? AND (state IN ('building','prepared','committed') OR bytes>0)",(principal.tenant_id,principal.account_id)).fetchall()
            for row in rows:
                self._check(cancel,deadline)
                if row['state'] in ('cancelled','expired'): continue
                expired=row['state']=='committed' and row['expires_at'] and row['expires_at']<=stamp()
                if row['state'] in ('building','prepared'):
                    body=json.loads(row['body']);days=body.get('save_plan',{}).get('retention_days')
                    if type(days) is not int or not 1<=days<=3650: raise ValueError('configuration_required')
                    expired=datetime.fromisoformat(row['created_at'])+timedelta(days=days)<=datetime.now(timezone.utc)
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
                    continue
                self._check(cancel,deadline)
                db.execute('UPDATE dataset_transaction SET bytes=0 WHERE id=?',(row['id'],))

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
        if action not in ('prepare','append','seal','commit','cancel','status','read','list','capacity','export','template_save','template_get','template_list'):
            raise ValueError('unsupported_dataset_action')
        if any(k in payload for k in ('tenant_id','account_id','principal','path','confirmed')):
            raise ValueError('untrusted_dataset_request')
        if 'include_definition' in payload and (
                action!='status' or type(payload['include_definition']) is not bool
                or set(payload)-{'action','transaction_ref','dataset_ref','include_definition'}):
            raise ValueError('invalid_dataset_status')
        self._check(cancel_event,deadline)
        if action.startswith('template_'):
            if action=='template_save': self._maintain(principal,cancel_event,deadline)
            return self._template(payload,principal,cancel_event,deadline)
        recover_ref=payload.get('transaction_ref') if action in ('append','seal','commit','status') else None
        self._maintain(principal,cancel_event,deadline,recover_ref=recover_ref)
        if action=='status' and (('transaction_ref' in payload)==('dataset_ref' in payload)):
            raise ValueError('invalid_dataset_reference')
        if action=='prepare':
            return self._prepare(payload,principal,cancel_event,deadline)
        if action in ('append','seal'):
            return self._append(payload,principal,cancel_event,deadline,seal=action=='seal')
        if action=='commit':
            return self._commit(payload,principal,cancel_event,deadline)
        if action=='read':
            return self._read(payload,principal,cancel_event,deadline)
        if action=='export':
            return self._export(payload,principal,cancel_event,deadline)
        with self._db(cancel_event,deadline) as db:
            if action=='capacity':
                if set(payload)!={'action'}:raise ValueError('untrusted_dataset_request')
                return self._quota(db,principal,self._configuration(principal),report=True)
            if action=='list':
                rows = db.execute("SELECT * FROM dataset_transaction WHERE tenant=? AND owner=? AND state='committed' AND expires_at>? ORDER BY created_at DESC LIMIT 100",
                                  (principal.tenant_id,principal.account_id,stamp())).fetchall()
                return {'items':[self._result(r) for r in rows]}
            by_dataset = action=='status' and 'dataset_ref' in payload
            row = self._owned(db,payload.get('dataset_ref' if by_dataset else 'transaction_ref'),principal,asset=by_dataset)
            if action=='cancel' and row['state'] not in ('committed','expired'):
                self._close_transaction(db,row,'cancelled')
            else:
                result=self._result(row)
                if action=='status' and payload.get('include_definition') is True and row['state'] not in ('cancelled','expired'):
                    source=(self._source(json.loads(row['source_ref']),row['source_hash'],principal,cancel_event,deadline)
                            if row['state']!='committed' else None)
                    body=json.loads(row['body'])
                    result.update(schema=body['schema'],plan=body['plan'])
                    if source and source['source_ref'].get('kind')!='source_set':
                        result.update(source_ref=source['source_ref'],source_sha256=row['source_hash'],source_version=source['version'])
                    self._check(cancel_event,deadline)
                return result
        self._maintain(principal,cancel_event,deadline)
        with self._db(cancel_event,deadline) as db:
            return self._result(self._owned(db,payload.get('transaction_ref'),principal))

    def _prepare(self, payload, principal, cancel, deadline):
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
        source_info = self._source(source_ref,source_hash,principal,cancel,deadline)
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
            self._quota(db,principal,cfg,charge*2,1)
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
            db.before_commit.append(lambda:self._source(source_ref,source_hash,principal,cancel,deadline))
            return self._result(self._owned(db,tx,principal))

    def _append(self,payload,principal,cancel,deadline,seal=False):
        cfg = self._configuration(principal)
        with self._db(cancel,deadline) as db:
            row = self._owned(db,payload.get('transaction_ref'),principal)
            if row['state']!='building':
                if seal and row['state']=='prepared':
                    self._source(json.loads(row['source_ref']),row['source_hash'],principal,cancel,deadline)
                    return self._result(row)
                raise ValueError('transaction_not_building')
            self._recover_staging(db,row,cancel,deadline)
            self._source(json.loads(row['source_ref']),row['source_hash'],principal,cancel,deadline)
            body = json.loads(row['body'])
            db.before_commit.append(lambda:self._source(json.loads(row['source_ref']),row['source_hash'],principal,cancel,deadline))
            if seal:
                expected = body['summary'].get('row_count')
                if type(expected) is not int or expected!=row['row_count']:
                    raise ValueError('incomplete_import')
                self._check(cancel,deadline)
                db.execute("UPDATE dataset_transaction SET state='prepared' WHERE id=?",(row['id'],))
                return self._result(self._owned(db,row['id'],principal))
            idx = payload.get('batch_index')
            if type(idx) is not int or idx<0:
                raise ValueError('invalid_batch')
            raw = self._rows(payload.get('rows'),body['schema'])
            if len(raw)>1024*1024:
                raise ValueError('batch_too_large')
            manifest=json.loads(row['source_ref'])
            multi=manifest.get('kind')=='source_set'
            sid=payload.get('source_id')
            if multi and (not isinstance(sid,str) or sid not in {i['source_id'] for i in manifest['sources']}):
                raise ValueError('invalid_dataset_source_mapping')
            h = digest({'source_id':sid,'rows':payload['rows']}) if multi else hashlib.sha256(raw).hexdigest()
            prior = db.execute('SELECT hash FROM dataset_batch WHERE tx=? AND idx=?',(row['id'],idx)).fetchone()
            if prior:
                if prior[0]!=h:
                    raise ValueError('idempotency_conflict')
                return self._result(row)
            next_idx = db.execute('SELECT COUNT(*) FROM dataset_batch WHERE tx=?',(row['id'],)).fetchone()[0]
            if idx!=next_idx or row['row_count']+len(payload['rows'])>MAX_DATASET_ROWS:
                raise ValueError('invalid_batch')
            if multi:
                for position,values in enumerate(payload['rows']):
                    self._row_location(manifest,body['schema'],row['row_count']+position,values,sid)
            charge = row['bytes']+len(raw)
            if charge>cfg['dataset_temp_limit_bytes']:
                raise ValueError('quota_exceeded')
            self._quota(db,principal,cfg,charge*2,1,excluding=row['id'])
            self._check(cancel,deadline)
            path = self._path(row['id'])
            before = path.stat().st_size
            try:
                db.undo.append(lambda:self._truncate(path,before))
                self._write(path,raw,append=True)
                db.execute('UPDATE dataset_bytes SET length=?,hash=? WHERE tx=?',
                           (path.stat().st_size,hashlib.sha256(path.read_bytes()).hexdigest(),row['id']))
                self._check(cancel,deadline)
                db.execute('INSERT INTO dataset_batch VALUES(?,?,?)',(row['id'],idx,h))
                db.execute('UPDATE dataset_transaction SET bytes=?,row_count=row_count+?,digest=? WHERE id=?',
                           (charge,len(payload['rows']),digest({'previous':row['digest'],'index':idx,'hash':h}),row['id']))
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
            self._source(json.loads(row['source_ref']),row['source_hash'],principal)
            token = secrets.token_urlsafe(32)
            db.execute('UPDATE dataset_transaction SET confirmation_hash=?,confirmation_at=? WHERE id=?',
                       (hashlib.sha256(token.encode()).hexdigest(),stamp(),tx))
            db.before_commit.append(lambda:self._source(json.loads(row['source_ref']),row['source_hash'],principal))
            return {'confirmation_ref':token,'transaction_ref':tx,'digest':expected_digest,**self._source_metadata(row)}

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
                self._source(json.loads(row['source_ref']),row['source_hash'],principal,cancel,deadline)
                return self._result(row)
            if row['state']!='prepared' or not row['confirmation_at'] or datetime.fromisoformat(row['confirmation_at']) < datetime.now(timezone.utc)-timedelta(minutes=15):
                raise ValueError('confirmation_expired')
            if row['config_digest']!=digest(cfg):
                raise ValueError('configuration_changed')
            self._source(json.loads(row['source_ref']),row['source_hash'],principal,cancel,deadline)
            self._quota(db,principal,cfg,row['bytes']*2,1,excluding=row['id'])
            self._check(cancel,deadline)
            source = self._path(row['id'])
            target = self._path(row['id'],final=True)
            evidence = db.execute('SELECT length,hash FROM dataset_bytes WHERE tx=?',(row['id'],)).fetchone()
            if source.is_symlink() or evidence is None:
                raise ValueError('dataset_content_changed')
            data = source.read_bytes()
            if len(data)!=evidence['length'] or hashlib.sha256(data).hexdigest()!=evidence['hash'] or data.count(b'\n')!=row['row_count']:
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
                db.before_commit.append(lambda:self._source(json.loads(row['source_ref']),row['source_hash'],principal,cancel,deadline))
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

    def _read(self,payload,principal,cancel,deadline):
        offset,limit = payload.get('offset',0),payload.get('limit',50)
        maximum = payload.get('max_bytes',1024*1024)
        if type(offset) is not int or offset<0 or type(limit) is not int or not 1<=limit<=100 or type(maximum) is not int or not 1<=maximum<=1024*1024:
            raise ValueError('invalid_dataset_range')
        with self._db(cancel,deadline) as db:
            row = self._owned(db,payload.get('dataset_ref'),principal,asset=True)
            if row['state']!='committed' or not row['expires_at'] or row['expires_at']<=stamp():
                raise ValueError('dataset_not_found')
            # Committed assets have their own identity/lifecycle; no source re-hash.
            return self._read_rows(row,offset,limit,maximum,cancel,deadline)

    def _read_rows(self,row,offset,limit,maximum,cancel=None,deadline=None):
        path = self._path(row['id'],final=True)
        if path.is_symlink():
            raise ValueError('dataset_store_unavailable')
        result,used = [],0
        with path.open('rb') as stream:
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

    def _export(self,payload,principal,cancel,deadline):
        import io as _io
        from openpyxl import Workbook
        from openpyxl.utils import get_column_letter
        ref=payload.get('dataset_ref')
        export_format=payload.get('format','xlsx')
        if export_format not in ('xlsx','csv'):raise ValueError('invalid_export_format')
        with self._db(cancel,deadline) as db:
            row=self._owned(db,ref,principal,asset=True)
            if row['state']!='committed' or not row['expires_at'] or row['expires_at']<=stamp():
                raise ValueError('dataset_not_found')
            body=json.loads(row['body']);schema=body.get('schema') or []
            total=row['row_count']
            if self.write_file is None:raise ValueError('export_write_unavailable')
            from openpyxl.cell import WriteOnlyCell
            keys=[c.get('key') or c.get('name') for c in schema]
            names=[(c.get('name') or c.get('key')) + ('（'+c['unit']+'）' if c.get('unit') and c['unit'] not in (c.get('name') or '') else '') for c in schema]
            csv_buffer=_io.BytesIO();csv_text=None
            if export_format=='csv':
                import csv
                csv_text=_io.TextIOWrapper(csv_buffer,encoding='utf-8-sig',newline='')
                csv_writer=csv.writer(csv_text)
            wb=Workbook(write_only=True);ws=wb.create_sheet('整理结果')
            ws.freeze_panes='A2';ws.auto_filter.ref='A1:'+get_column_letter(len(keys))+str(total+1)
            def append(values):
                if export_format=='csv':
                    csv_writer.writerow(values);return
                cells=[]
                for value in values:
                    if isinstance(value,str) and len(value)>32767:raise ValueError('excel_cell_limit_use_csv')
                    cell=WriteOnlyCell(ws,value=value)
                    if isinstance(value,str) and value.startswith(('=','+','-','@')):cell.data_type='s'
                    cells.append(cell)
                ws.append(cells)
            count=0
            try:
                append(names)
                path=self._path(row['id'],final=True)
                if path.is_symlink():raise ValueError('dataset_store_unavailable')
                with path.open('rb') as stream:
                    for line in stream:
                        self._check(cancel,deadline)
                        values=json.loads(line);append([values.get(k) for k in keys]);count+=1
                if count!=total:raise ValueError('export_incomplete')
                if export_format=='csv':
                    csv_text.flush();data=csv_buffer.getvalue()
                else:
                    buf=_io.BytesIO();wb.save(buf);data=buf.getvalue()
            finally:
                if csv_text:csv_text.close()
                if not ws.closed:ws.close()
                # openpyxl has no public abort operation for write-only sheets.
                # Remove only this writer's own temporary XML after cancellation.
                if ws._writer and os.path.exists(ws._writer.out):ws._writer.cleanup()
                wb.close()
        raw=(payload.get('name') or (body.get('save_plan') or {}).get('name') or '导出')
        if not isinstance(raw,str): raw='导出'
        # Safe basename: forbid path separators/control chars, always a single .xlsx.
        name=re.sub(r'[\x00-\x1f\x7f/\\]','',raw).strip().strip('.') or '导出'
        extension='.'+export_format
        if export_format=='csv':name=re.sub(r'\.(xlsx|xls|xlsm|xlsb|csv|txt)$','',name,flags=re.IGNORECASE)
        if not name.lower().endswith(extension):
            name=re.sub(r'\.(xls|xlsm|xlsb|csv|txt)$','',name,flags=re.IGNORECASE).strip() or '导出'
            name=name+extension
        if len(name)>200: name=name[:200-len(extension)]+extension
        self._check(cancel,deadline)
        if row['expires_at']<=stamp():raise ValueError('dataset_not_found')
        written=self.write_file(name,data,principal)
        if not isinstance(written,dict) or not written.get('file_id'): raise ValueError('export_write_unavailable')
        return {'ok':True,'result':{'file_id':written['file_id'],'name':written.get('name') or name,'version':row['digest']},'error':None}


    def _active_account(self, tenant, account):
        try:
            with closing(sqlite3.connect(self.db_path.as_uri()+'?mode=ro',uri=True)) as db:
                return db.execute("SELECT 1 FROM account WHERE id=? AND tenant_id=? AND status='active'",(account,tenant)).fetchone() is not None
        except sqlite3.Error:
            return False

    def set_viewers(self, dataset_ref, recipient_ids, principal, *, expected_version):
        require_principal(principal)
        if not isinstance(recipient_ids,list) or len(recipient_ids)>50 or any(not isinstance(x,str) or not x or len(x)>100 for x in recipient_ids):
            raise ValueError('invalid_dataset_viewers')
        if not self._active_account(principal.tenant_id,principal.account_id):
            raise ValueError('dataset_not_found')
        self._maintain(principal)
        with self._db() as db:
            row=self._owned(db,dataset_ref,principal,asset=True)
            if row['state']!='committed' or not row['expires_at'] or row['expires_at']<=stamp():
                raise ValueError('dataset_not_found')
            if row['digest']!=expected_version:
                raise ValueError('confirmation_changed')
            recipients=sorted(set(recipient_ids))
            if any(not self._active_account(principal.tenant_id,x) for x in recipients):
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
                or not self._active_account(row['tenant'],row['owner'])
                or not self._active_account(principal.tenant_id,principal.account_id)):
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
        if not self._active_account(principal.tenant_id,principal.account_id):return {'items':[]}
        with self._db() as db:
            rows=db.execute("SELECT t.* FROM dataset_transaction t JOIN dataset_viewer v ON v.dataset_id=t.id AND v.tenant=t.tenant AND v.owner=t.owner AND v.version=t.digest WHERE v.tenant=? AND v.recipient=? AND t.state='committed' AND t.expires_at>? ORDER BY t.created_at DESC LIMIT 100",(principal.tenant_id,principal.account_id,stamp())).fetchall()
            items=[]
            for row in rows:
                if not self._active_account(row['tenant'],row['owner']):continue
                body=json.loads(row['body'])
                items.append({'dataset_ref':row['id'],'name':body.get('save_plan',{}).get('name',''),'version':row['digest'],'expires_at':row['expires_at'],'row_count':row['row_count'],'permissions':self._view_permissions()})
            return {'items':items}

    def _maintenance_rows(self, db, key, where, args, limit):
        stored=db.execute('SELECT value FROM dataset_maintenance WHERE key=?',(key,)).fetchone()
        try:
            cursor=json.loads(stored[0]) if stored else None
            if not isinstance(cursor,list) or len(cursor)!=2 or any(not isinstance(x,str) for x in cursor):cursor=None
        except ValueError:cursor=None
        base='SELECT * FROM dataset_transaction WHERE ('+where+')'
        rows=db.execute(base+' AND (created_at,id)>(?,?) ORDER BY created_at,id LIMIT ?',(*args,*cursor,limit)).fetchall() if cursor else []
        if not rows:rows=db.execute(base+' ORDER BY created_at,id LIMIT ?',(*args,limit)).fetchall()
        if rows:db.execute('INSERT OR REPLACE INTO dataset_maintenance VALUES(?,?)',(key,json.dumps([rows[-1]['created_at'],rows[-1]['id']])))
        return rows

    def cleanup_expired(self, *, limit=100):
        """Internal platform maintenance; never exposed to worker/user RPC.

        Uses only registered provider metadata, not a fabricated owner identity.
        Access barriers commit before unlink, and failed unlinks remain charged.
        """
        if type(limit) is not int or not 1<=limit<=1000:raise ValueError('invalid_cleanup_limit')
        result={'expired':0,'errors':0,'released':0}
        if not (self.root/'index.sqlite').exists():return result
        current=stamp()
        with self._db(commit_read=False) as db:
            rows=self._maintenance_rows(db,'expiry',"(state='committed' AND expires_at<=?) OR (state IN ('building','prepared') AND json_valid(body) AND json_type(body,'$.save_plan.retention_days')='integer' AND json_extract(body,'$.save_plan.retention_days') BETWEEN 1 AND 3650 AND datetime(created_at,'+'||json_extract(body,'$.save_plan.retention_days')||' days')<=datetime(?))",(current,current),limit)
            for row in rows:
                try:
                    if row['state']!='committed':
                        days=json.loads(row['body']).get('save_plan',{}).get('retention_days')
                        if type(days) is not int or not 1<=days<=3650:raise ValueError('configuration_required')
                    self._close_transaction(db,row,'expired');result['expired']+=1
                except (ValueError,TypeError):result['errors']+=1
        with self._db(commit_read=False) as db:
            rows=self._maintenance_rows(db,'unlink',"state IN ('cancelled','expired') AND bytes>0",(),limit)
            for row in rows:
                try:
                    self._remove_owned_object(row['id']);self._remove_owned_object(row['id'],final=True)
                except (OSError,ValueError):
                    result['errors']+=1;continue
                db.execute('UPDATE dataset_transaction SET bytes=0 WHERE id=?',(row['id'],));result['released']+=1
        return result
