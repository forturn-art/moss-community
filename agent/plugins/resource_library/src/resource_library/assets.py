"""Public, owner-scoped file archival through the plugin FilesStore.

The service stages bounded chunks as hidden temporary FilesStore records, then
publishes only after a trusted user-originated confirmation of the sealed
version and its provider-generated preview digest. It never accepts a path or
identity from the plugin payload.
"""
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import base64
import binascii
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import sqlite3
import stat
import time
from uuid import uuid4

from dsh_plugin_runtime.call_source import get_call_source
from dsh_plugin_runtime.host import require_principal
from .dataset_scan import DatasetScanService
from .catalog import CatalogError
from contextlib import closing

MAX_ASSET_BYTES = 64 * 1024 * 1024
# The source protocol uses SQLite INTEGER; admission still belongs to quota.
MAX_SOURCE_ASSET_BYTES = (1 << 63) - 1
MAX_CHUNK_BYTES = 256 * 1024
MAX_READ_BYTES = 1024 * 1024
MAX_LEASE_SECONDS = 3600
_TOKEN = re.compile(r"[0-9a-f]{32}\Z")
_SHA256 = re.compile(r"[0-9a-f]{64}\Z")
_IDEMPOTENCY = re.compile(r"[A-Za-z0-9._:-]{8,128}\Z")
_FILE_ID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\Z")


def _stamp():
    return datetime.now(timezone.utc).isoformat()


def _canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")


def _sha(value):
    return hashlib.sha256(_canonical(value)).hexdigest()


class _BudgetRejected(ValueError):
    """An explicit provider denial, distinct from an unknown transport result."""


class LibraryAssetService:
    supports_cancellation = True

    def __init__(self, datasets, files, files_root, *, storage_budget=None):
        self.storage_budget = storage_budget
        self.datasets = datasets
        self.files = files
        self._files_root_input = Path(files_root)
        self.files_root = self._files_root_input.resolve()
        self.root = datasets.root
        self.asset_root = self.root / "managed-assets"
        self.files._asset_journal_root = self.asset_root
        self.scan_grants = DatasetScanService(datasets)

    def _budget_request(self, payload, principal, *, expected_purpose="library-asset"):
        if self.storage_budget is None:raise ValueError('storage_budget_unavailable')
        result=self.storage_budget.request(payload,require_principal(principal))
        if isinstance(result,dict) and result.get('ok') is False and isinstance(result.get('error'),str):
            raise _BudgetRejected(result['error'])
        if not isinstance(result,dict) or result.get('ok') is not True:
            raise ValueError('invalid_budget_receipt')
        if payload.get('action') not in ('policy','usage'):
            required={'reservation_id','provider_id','resource_id','purpose','state','revision','size_bytes','count','temporary_bytes','policy_version','policy_digest'}
            if not required.issubset(result) or result['resource_id']!=payload['resource_id'] or type(result['revision']) is not int or result['revision']<1 or not isinstance(result['reservation_id'],str) or not result['reservation_id'] or result['state'] not in ('reserved','committed','cleanup_pending','released'):
                raise ValueError('invalid_budget_receipt')
            if any(type(result[k]) is not int or result[k]<0 for k in ('size_bytes','count','temporary_bytes')) or result['temporary_bytes']>result['size_bytes'] or not isinstance(result['provider_id'],str) or not result['provider_id']:
                raise ValueError('invalid_budget_receipt')
            action=payload['action']
            expected_state={'reserve':'reserved','resize':'reserved','commit':'committed','release':'released','cleanup_pending':'cleanup_pending'}[action]
            if result['state']!=expected_state or result['purpose']!=expected_purpose:
                raise ValueError('invalid_budget_receipt')
            if action in ('reserve','resize') and any(result[k]!=payload[k] for k in ('size_bytes','count','temporary_bytes')):
                raise ValueError('invalid_budget_receipt')
            if action!='reserve' and result['revision']!=payload['expected_revision']+1:
                raise ValueError('invalid_budget_receipt')
        return result

    @contextmanager
    def _budget_db(self):
        self._prepare_root()
        self.asset_root.mkdir(parents=True,exist_ok=True)
        self.asset_root.chmod(0o700)
        path=self.asset_root/'budget.sqlite'
        if path.is_symlink():raise ValueError('dataset_store_unavailable')
        fd=os.open(path,os.O_RDWR|os.O_CREAT|getattr(os,'O_NOFOLLOW',0),0o600)
        try:os.fchmod(fd,0o600)
        finally:os.close(fd)
        with closing(sqlite3.connect(path,timeout=15)) as db:
            db.row_factory=sqlite3.Row
            db.execute('CREATE TABLE IF NOT EXISTS allocation(resource_id TEXT PRIMARY KEY,tenant TEXT NOT NULL,owner TEXT NOT NULL,purpose TEXT NOT NULL,receipt TEXT NOT NULL)')
            columns={r[1] for r in db.execute('PRAGMA table_info(allocation)')}
            if 'pending_request' not in columns:db.execute("ALTER TABLE allocation ADD COLUMN pending_request TEXT NOT NULL DEFAULT ''")
            if 'file_info' not in columns:db.execute("ALTER TABLE allocation ADD COLUMN file_info TEXT NOT NULL DEFAULT ''")
            yield db
            db.commit()

    def _budget_update(self, principal, resource_id, size_bytes, temporary_bytes, *, purpose="library-asset"):
        if purpose not in ("library-asset", "library-upload"):
            raise ValueError("invalid_budget_receipt")
        count = 1
        """Durable provider journal; a failed data transaction stays conservatively charged."""
        require_principal(principal)
        if self.storage_budget is None:raise ValueError('storage_budget_unavailable')
        with self._budget_db() as db:
            old=db.execute('SELECT * FROM allocation WHERE resource_id=? AND tenant=? AND owner=?',(resource_id,principal.tenant_id,principal.account_id)).fetchone()
            if old is not None and old['purpose'] != purpose:
                raise ValueError('invalid_budget_receipt')
            receipt=(json.loads(old['receipt']) or None) if old else None
            if old and old['pending_request']:
                receipt=self._budget_request(json.loads(old['pending_request']),principal,
                                             expected_purpose=purpose)
                db.execute("UPDATE allocation SET receipt=?,pending_request='' WHERE resource_id=?",(_canonical(receipt).decode(),resource_id))
                db.commit()
            action='resize' if receipt else 'reserve'
            payload={'action':action,'resource_id':resource_id,'idempotency_key':_sha({'resource':resource_id,'action':action,'prior':receipt['revision'] if receipt else 0,'size':size_bytes,'count':count,'temporary':temporary_bytes}), 'size_bytes':size_bytes,'count':count,'temporary_bytes':temporary_bytes}
            if receipt:payload['expected_revision']=receipt['revision']
            else:payload['purpose']=purpose
            if receipt and receipt['state']!='released' and (receipt['size_bytes'],receipt['count'],receipt['temporary_bytes'])==(size_bytes,count,temporary_bytes):
                updated=receipt
            else:
                db.execute('INSERT INTO allocation(resource_id,tenant,owner,purpose,receipt,pending_request) VALUES(?,?,?,?,?,?) ON CONFLICT(resource_id) DO UPDATE SET receipt=excluded.receipt,pending_request=excluded.pending_request',(resource_id,principal.tenant_id,principal.account_id,purpose,_canonical(receipt or {}).decode(),_canonical(payload).decode()))
                db.commit()
                try:
                    updated=self._budget_request(payload,principal,expected_purpose=purpose)
                except _BudgetRejected:
                    db.execute("UPDATE allocation SET pending_request='' WHERE resource_id=?",(resource_id,))
                    db.commit()
                    raise
            db.execute("INSERT INTO allocation(resource_id,tenant,owner,purpose,receipt,pending_request) VALUES(?,?,?,?,?,'') ON CONFLICT(resource_id) DO UPDATE SET receipt=excluded.receipt,pending_request='' ",(resource_id,principal.tenant_id,principal.account_id,purpose,_canonical(updated).decode()))
        return updated

    def _assert_current_budget(self, p):
        policy=self._budget_request({'action':'policy'},p)
        usage=self._budget_request({'action':'usage'},p)
        if not isinstance(policy.get('policy_digest'),str) or not re.fullmatch(r'[0-9a-f]{64}',policy['policy_digest']):
            raise ValueError('invalid_budget_receipt')
        if policy.get('policy_digest')!=usage.get('policy_digest'):
            raise ValueError('storage_policy_changed')
        if not isinstance(policy.get('policy'),dict) or not isinstance(usage.get('usage'),dict):
            raise ValueError('invalid_budget_receipt')
        for field,limit_field in (('count','count_limit'),('size_bytes','size_limit_bytes'),('temporary_bytes','dataset_temp_limit_bytes')):
            amount=usage['usage'].get(field);limit=policy['policy'].get(limit_field)
            if type(amount) is not int or amount<0 or (limit is not None and (type(limit) is not int or limit<0)):
                raise ValueError('invalid_budget_receipt')
            if limit is not None and amount>limit:raise ValueError('quota_exceeded_'+limit_field)

    def _budget_transition(self, principal, resource_id, action, *, purpose="library-asset"):
        require_principal(principal)
        with self._budget_db() as db:
            row=db.execute('SELECT * FROM allocation WHERE resource_id=? AND tenant=? AND owner=? AND purpose=?',
                           (resource_id,principal.tenant_id,principal.account_id,purpose)).fetchone()
            if row is None:return
            receipt=json.loads(row['receipt'])
            if row['pending_request']:
                receipt=self._budget_request(json.loads(row['pending_request']),principal,
                                             expected_purpose=purpose)
                db.execute("UPDATE allocation SET receipt=?,pending_request='' WHERE resource_id=?",(_canonical(receipt).decode(),resource_id))
                db.commit()
            if not receipt:return
            if ((action=='release' and receipt['state']=='released')
                    or (action=='cleanup_pending' and receipt['state']=='cleanup_pending')
                    or (action=='commit' and receipt['state']=='committed')):return receipt
            request={'action':action,'resource_id':resource_id,'idempotency_key':_sha({'resource':resource_id,'action':action,'revision':receipt['revision']}),'expected_revision':receipt['revision']}
            db.execute('UPDATE allocation SET pending_request=? WHERE resource_id=?',(_canonical(request).decode(),resource_id));db.commit()
            try:
                result=self._budget_request(request,principal,expected_purpose=purpose)
            except _BudgetRejected:
                db.execute("UPDATE allocation SET pending_request='' WHERE resource_id=?",(resource_id,))
                db.commit()
                raise
            db.execute("UPDATE allocation SET receipt=?,pending_request='' WHERE resource_id=?",(_canonical(result).decode(),resource_id))

    def _owned_file_status(self, fid, principal):
        try:
            return self.files.file_status(principal, fid)
        except CatalogError as exc:
            if exc.status_code == 404:
                return None
            raise

    def _owned_folder(self, fid, principal):
        try:
            return self.files.get_folder(principal, fid)
        except CatalogError as exc:
            if exc.status_code == 404:
                return None
            raise

    def _reconcile_budget(self, principal):
        """Replay unknown responses, then reconcile only this provider's assets.

        Receipt updates never replace a successful reservation with an error.
        Missing transactions are unpublished orphans, not zero-byte proof.
        """
        with self._budget_db() as journal:
            allocations = journal.execute(
                "SELECT * FROM allocation WHERE tenant=? AND owner=? AND purpose='library-asset'",
                (principal.tenant_id, principal.account_id)).fetchall()
        with self._db() as db:
            rows = {r['asset_ref']:r for r in db.execute(
                'SELECT * FROM asset_transaction WHERE tenant=? AND owner=?',
                (principal.tenant_id, principal.account_id))}
        for allocation in allocations:
            resource = allocation['resource_id']
            receipt = json.loads(allocation['receipt'])
            if allocation['pending_request']:
                try:
                    receipt = self._budget_request(json.loads(allocation['pending_request']), principal,
                                                   expected_purpose='library-asset')
                except ValueError:
                    continue
                with self._budget_db() as journal:
                    journal.execute("UPDATE allocation SET receipt=?,pending_request='' WHERE resource_id=?",
                                    (_canonical(receipt).decode(), resource))
            if not receipt or receipt['state'] == 'released':
                continue
            row = rows.get(resource)
            if row is None:
                # A stable FileStore identifier survives a lost create reply.
                # Recover it only after its own barrier, unlink, and proof.
                pending_file=json.loads(allocation['file_info']) if allocation['file_info'] else None
                if pending_file is not None:
                    try:
                        removed=self._cleanup_orphan_asset(pending_file,principal)
                    except (ValueError,OSError):
                        removed=False
                    if not removed:
                        try:self._budget_transition(principal,resource,'cleanup_pending')
                        except (ValueError,OSError):pass
                continue
            elif row['state'] == 'committed':
                # Budget already committed before saved publication. A response
                # loss is replayed above; never let a late error hide its receipt.
                continue
            elif row['state'] in ('delete_pending','deleted'):
                # Deletion has a separate irreversible barrier. The upload
                # reconciler must never cancel, restore or release it.
                continue
            elif row['state'] in ('expired','cancelled','cleanup_pending'):
                # These states are completed by _cleanup_asset after it
                # installs a persistent reader barrier.
                continue
            elif receipt['temporary_bytes'] == 0:
                # Publication failed before a durable saved file. Restore the
                # staging charge; failure keeps the existing charged receipt.
                file = self._file_status(row, principal)
                if not file or file.get('lifecycle') != 'saved':
                    try:
                        self._budget_update(principal, resource, row['expected_size'], row['expected_size'])
                    except ValueError:
                        pass

    @staticmethod
    def _check(cancel_event, deadline):
        if cancel_event is not None and cancel_event.is_set():
            raise ValueError("request_cancelled")
        if deadline is not None and time.monotonic() >= deadline:
            raise ValueError("request_timeout")

    def _prepare_root(self):
        self.asset_root.mkdir(parents=True, exist_ok=True, mode=0o700)
        if self.asset_root.is_symlink() or self.asset_root.resolve().parent != self.root:
            raise ValueError("asset_store_unavailable")
        self.asset_root.chmod(0o700)
        if (self._files_root_input.is_symlink()
                or self._files_root_input.resolve() != self.files_root):
            raise ValueError("asset_store_unavailable")
        self.files_root.mkdir(parents=True, exist_ok=True, mode=0o700)
        if self.files_root.is_symlink():
            raise ValueError("asset_store_unavailable")

    @contextmanager
    def _read_db(self, *, cancel_event=None, deadline=None):
        """Read-only proof snapshot; never initialize or take an asset writer lock."""
        self._check(cancel_event,deadline)
        path=self.asset_root/'index.sqlite'
        if (self.asset_root.is_symlink() or self.asset_root.resolve().parent!=self.root
                or path.is_symlink() or not path.is_file()):raise ValueError('asset_store_unavailable')
        timeout=5 if deadline is None else max(0,min(5,deadline-time.monotonic()))
        db=None
        try:
            db=sqlite3.connect(path.resolve().as_uri()+'?mode=ro',uri=True,timeout=timeout)
            db.row_factory=sqlite3.Row
            db.execute('BEGIN')
            yield db
            self._check(cancel_event,deadline)
        except sqlite3.Error as exc:
            self._check(cancel_event,deadline)
            if 'locked' in str(exc).lower() or 'busy' in str(exc).lower():raise ValueError('asset_store_busy') from None
            raise ValueError('asset_store_unavailable') from None
        finally:
            if db is not None:
                if db.in_transaction:db.rollback()
                db.close()

    @contextmanager
    def _db(self):
        self._prepare_root()
        path = self.asset_root / "index.sqlite"
        if path.is_symlink():
            raise ValueError("asset_store_unavailable")
        db = sqlite3.connect(path, timeout=15, isolation_level=None)
        db.row_factory = sqlite3.Row
        try:
            db.execute("PRAGMA secure_delete=ON")
            db.execute("PRAGMA busy_timeout=15000")
            db.execute("""CREATE TABLE IF NOT EXISTS asset_transaction(
              asset_ref TEXT PRIMARY KEY, tenant TEXT NOT NULL, owner TEXT NOT NULL,
              idempotency_key TEXT NOT NULL, fingerprint TEXT NOT NULL, file_ref TEXT NOT NULL,
              name TEXT NOT NULL, content_type TEXT NOT NULL, folder_id TEXT,
              expected_size INTEGER NOT NULL, expected_sha256 TEXT NOT NULL,
              received INTEGER NOT NULL, state TEXT NOT NULL, version INTEGER NOT NULL,
              seal_from_version INTEGER, sealed_version INTEGER, preview_digest TEXT,
              file_version INTEGER, expires_at TEXT NOT NULL, failure_code TEXT,
              created_at TEXT NOT NULL, UNIQUE(tenant,owner,idempotency_key), UNIQUE(file_ref))""")
            db.execute("""CREATE TABLE IF NOT EXISTS asset_delete_journal(
              asset_ref TEXT PRIMARY KEY, tenant TEXT NOT NULL, owner TEXT NOT NULL,
              file_ref TEXT NOT NULL UNIQUE, idempotency_key TEXT NOT NULL,
              fingerprint TEXT NOT NULL, expected_version INTEGER NOT NULL,
              state TEXT NOT NULL, barrier_set INTEGER NOT NULL DEFAULT 0,
              created_at TEXT NOT NULL, updated_at TEXT NOT NULL, failure_code TEXT,
              UNIQUE(tenant,owner,idempotency_key))""")
            db.execute("""CREATE TABLE IF NOT EXISTS asset_rename_journal(
              asset_ref TEXT PRIMARY KEY, tenant TEXT NOT NULL, owner TEXT NOT NULL,
              file_ref TEXT NOT NULL UNIQUE, idempotency_key TEXT NOT NULL,
              fingerprint TEXT NOT NULL, expected_version INTEGER NOT NULL,
              old_name TEXT NOT NULL, new_name TEXT NOT NULL, state TEXT NOT NULL,
              created_at TEXT NOT NULL, updated_at TEXT NOT NULL, failure_code TEXT,
              UNIQUE(tenant,owner,idempotency_key))""")
            db.execute("""CREATE TABLE IF NOT EXISTS asset_rename_operation(
              operation_id TEXT PRIMARY KEY, asset_ref TEXT, tenant TEXT NOT NULL, owner TEXT NOT NULL,
              file_ref TEXT NOT NULL, idempotency_key TEXT NOT NULL, fingerprint TEXT NOT NULL,
              expected_version INTEGER NOT NULL, old_name TEXT NOT NULL, new_name TEXT NOT NULL,
              content_sha256 TEXT NOT NULL,
              state TEXT NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
              failure_code TEXT, UNIQUE(tenant,owner,idempotency_key))""")
            db.execute("BEGIN IMMEDIATE")
            columns={row[1] for row in db.execute('PRAGMA table_info(asset_transaction)')}
            if 'source_origin' not in columns:db.execute('ALTER TABLE asset_transaction ADD COLUMN source_origin TEXT')
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    def _active_owner(self, principal):
        if not self.datasets._active_account(principal.account_id, principal):
            raise ValueError("asset_not_found")

    def _path(self, row):
        if (not _TOKEN.fullmatch(row["asset_ref"])
                or not isinstance(row["file_ref"], str) or not _FILE_ID.fullmatch(row["file_ref"])):
            raise ValueError("asset_not_found")
        if (not isinstance(row["name"], str) or Path(row["name"]).name != row["name"]
                or "/" in row["name"] or "\\" in row["name"] or "\x00" in row["name"]):
            raise ValueError("asset_content_changed")
        path = self.files_root / (row["file_ref"] + "_" + row["name"])
        if path.parent.resolve() != self.files_root:
            raise ValueError("asset_content_changed")
        return path

    def _remove_file(self, row, principal):
        # Creation may fail before asset_transaction is inserted. Its exact
        # resource and managed-file identity were already persisted alongside
        # the reservation, so route compensation through the same durable
        # barrier and verifier used for ordinary cleanup.
        try:
            with self._budget_db() as db:
                allocation=db.execute("SELECT file_info FROM allocation WHERE resource_id=? "
                    "AND tenant=? AND owner=? AND purpose='library-asset'",
                    (row['asset_ref'],principal.tenant_id,principal.account_id)).fetchone()
            info=json.loads(allocation['file_info']) if allocation and allocation['file_info'] else None
            if (not isinstance(info,dict) or info.get('file_ref')!=row['file_ref']
                    or info.get('name')!=row['name']):
                return False
            return self._cleanup_orphan_asset(info,principal)
        except (OSError,ValueError,sqlite3.Error):
            return False

    def _cleanup_orphan_asset(self, file_info, principal):
        """Recover a reservation whose FileStore create reply was lost."""
        if not isinstance(file_info,dict):return False
        asset_ref=file_info.get('asset_ref');file_ref=file_info.get('file_ref');name=file_info.get('name')
        tenant=file_info.get('tenant');owner=file_info.get('owner')
        if (not isinstance(asset_ref,str) or not _TOKEN.fullmatch(asset_ref)
                or not isinstance(file_ref,str) or not _FILE_ID.fullmatch(file_ref)
                or not isinstance(name,str) or not self.files._safe_managed_name(name)
                or (tenant,owner)!=(principal.tenant_id,principal.account_id)):
            return False
        with self._budget_db() as db:
            allocation=db.execute("SELECT * FROM allocation WHERE resource_id=? AND tenant=? AND owner=? AND purpose='library-asset'",
                (asset_ref,tenant,owner)).fetchone()
        if allocation is None:return False
        receipt=json.loads(allocation['receipt']) if allocation['receipt'] else None
        if not receipt:return False
        size=receipt.get('size_bytes')
        if type(size) is not int or size<0:return False
        status=self.files.file_status_for_owner(tenant,owner,file_ref)
        version=status.get('version',1) if status else 1
        key='asset-orphan-cleanup-'+asset_ref
        fingerprint=_sha({'asset_ref':asset_ref,'file_ref':file_ref,'name':name,'version':version})
        durable={**file_info,'termination':'failed','cleanup_key':key,
                 'cleanup_fingerprint':fingerprint,'expected_version':version}
        with self._budget_db() as db:
            db.execute('UPDATE allocation SET file_info=? WHERE resource_id=?',
                       (_canonical(durable).decode(),asset_ref))
        row={'asset_ref':asset_ref,'file_ref':file_ref,'name':status['name'] if status else name,
             'tenant':tenant,'owner':owner,'expected_size':size,'expected_sha256':None,'file_version':None}
        if status is not None:
            self.files.begin_file_operation_for_owner(tenant,owner,file_ref,'delete',version,
                old_name=status['name'],size_bytes=status['size_bytes'],
                content_hash=status.get('content_hash'),idempotency_key=key,fingerprint=fingerprint,_unpublished_asset_ref=row['asset_ref'])
        self._unlink_asset_paths(row,allow_partial=True)
        if status is not None:
            self.files.remove_delete_pending_metadata_for_owner(tenant,owner,file_ref,version,name=status['name'])
        if self.files.file_operation_state_for_owner(tenant,owner,file_ref,'delete',version,
                operation_key=key,fingerprint=fingerprint) is not None:
            self.files.finish_file_operation_for_owner(tenant,owner,file_ref,'delete',version,
                idempotency_key=key,fingerprint=fingerprint,state='deleted')
        if not self.verify_deleted(asset_ref):return False
        self._budget_transition(principal,asset_ref,'release')
        with self._budget_db() as db:
            current=db.execute('SELECT receipt FROM allocation WHERE resource_id=?',(asset_ref,)).fetchone()
        released=json.loads(current['receipt']) if current and current['receipt'] else None
        return bool(released and released.get('state')=='released')

    def _asset_file_names(self, row):
        names=self.files.file_operation_names(row['tenant'],row['owner'],row['file_ref'])
        names.add(row['name'])
        return {name for name in names if self.files._safe_managed_name(name)}

    def _unlink_asset_paths(self, row, *, allow_partial):
        """Unlink only the transaction's recorded regular files under files_root."""
        names=self._asset_file_names(row)
        if not names:raise ValueError('asset_cleanup_pending')
        self._prepare_root()
        root_fd=os.open(self.files_root,os.O_RDONLY|getattr(os,'O_DIRECTORY',0)|getattr(os,'O_NOFOLLOW',0))
        try:
            existing=[]
            for name in names:
                leaf=row['file_ref']+'_'+name
                try:info=os.stat(leaf,dir_fd=root_fd,follow_symlinks=False)
                except FileNotFoundError:continue
                if not stat.S_ISREG(info.st_mode):raise ValueError('asset_cleanup_pending')
                existing.append((name,info))
            if not existing:return
            identities={(info.st_dev,info.st_ino) for _,info in existing}
            # Rename recovery may leave the same inode at old and new names;
            # every link must be one of this transaction's recorded names.
            if len(identities)!=1 or any(info.st_nlink!=len(existing) for _,info in existing):
                raise ValueError('asset_cleanup_pending')
            digest=hashlib.sha256();length=0
            for name,info in existing:
                leaf=row['file_ref']+'_'+name
                fd=os.open(leaf,os.O_RDONLY|getattr(os,'O_NOFOLLOW',0),dir_fd=root_fd)
                with os.fdopen(fd,'rb') as stream:
                    before=os.fstat(stream.fileno())
                    if (not stat.S_ISREG(before.st_mode) or before.st_nlink!=len(existing)
                            or (before.st_dev,before.st_ino)!=(info.st_dev,info.st_ino)):
                        raise ValueError('asset_cleanup_pending')
                    if not allow_partial and name==existing[0][0]:
                        while True:
                            block=stream.read(1024*1024)
                            if not block:break
                            digest.update(block);length+=len(block)
                    after=os.fstat(stream.fileno())
                current=os.stat(leaf,dir_fd=root_fd,follow_symlinks=False)
                ident=lambda value:(value.st_dev,value.st_ino,value.st_size,value.st_mtime_ns,value.st_ctime_ns)
                if ident(before)!=ident(after) or ident(after)!=ident(current):
                    raise ValueError('asset_cleanup_pending')
                if allow_partial and before.st_size>row['expected_size']:
                    raise ValueError('asset_cleanup_pending')
                if not allow_partial and before.st_size!=row['expected_size']:
                    raise ValueError('asset_content_changed')
            if not allow_partial and (length!=row['expected_size'] or digest.hexdigest()!=row['expected_sha256']):
                raise ValueError('asset_content_changed')
            for name,info in existing:
                self._check(None,None)
                current=os.stat(row['file_ref']+'_'+name,dir_fd=root_fd,follow_symlinks=False)
                if (current.st_dev,current.st_ino,current.st_size)!=(info.st_dev,info.st_ino,info.st_size):
                    raise ValueError('asset_cleanup_pending')
                os.unlink(row['file_ref']+'_'+name,dir_fd=root_fd)
            os.fsync(root_fd)
        except OSError:
            raise ValueError('asset_cleanup_pending') from None
        finally:
            os.close(root_fd)

    def _asset_release_public(self, principal, asset_ref):
        self._budget_transition(principal,asset_ref,'release')
        with self._budget_db() as db:
            allocation=db.execute("SELECT * FROM allocation WHERE resource_id=? AND tenant=? AND owner=? AND purpose='library-asset'",
                (asset_ref,principal.tenant_id,principal.account_id)).fetchone()
        receipt=json.loads(allocation['receipt']) if allocation and allocation['receipt'] else None
        if not receipt or receipt.get('state')!='released' or receipt.get('resource_id')!=asset_ref:
            raise ValueError('asset_budget_release_pending')
        return receipt

    def _asset_release_maintenance(self, asset_ref, maintenance):
        if not callable(getattr(maintenance,'release_deleted',None)):
            raise ValueError('maintenance_unavailable')
        with self._budget_db() as db:
            allocation=db.execute("SELECT * FROM allocation WHERE resource_id=? AND purpose='library-asset'",
                                  (asset_ref,)).fetchone()
            if allocation is None:raise ValueError('asset_budget_unmapped')
            receipt=json.loads(allocation['receipt']) if allocation['receipt'] else None
            pending=json.loads(allocation['pending_request']) if allocation['pending_request'] else None
            if receipt and receipt.get('state')=='released':return receipt
            if pending and pending.get('action')=='maintenance_release':
                request=pending
            elif receipt and receipt.get('state') in ('reserved','committed','cleanup_pending'):
                request={'action':'maintenance_release','reservation_id':receipt['reservation_id'],
                    'resource_id':asset_ref,'expected_revision':receipt['revision'],
                    'idempotency_key':_sha({'resource':asset_ref,'action':'maintenance_release',
                                            'revision':receipt['revision']})}
            elif pending and pending.get('action')=='reserve':
                request={'action':'maintenance_release','reservation_id':None,'resource_id':asset_ref,
                    'expected_revision':1,'reserve_request':pending,
                    'idempotency_key':_sha({'resource':asset_ref,'action':'maintenance_release',
                                            'reserve':pending})}
            else:raise ValueError('asset_budget_unmapped')
            db.execute('UPDATE allocation SET pending_request=? WHERE resource_id=?',
                       (_canonical(request).decode(),asset_ref));db.commit()
        result=maintenance.release_deleted(**{k:v for k,v in request.items() if k!='action'})
        if (not isinstance(result,dict) or result.get('ok') is not True
                or result.get('state')!='released' or result.get('provider_id')!='resource-library'
                or result.get('resource_id')!=asset_ref or result.get('purpose')!='library-asset'
                or not result.get('reservation_id') or type(result.get('revision')) is not int
                or (receipt and result.get('reservation_id')!=receipt.get('reservation_id'))
                or result.get('revision')!=request['expected_revision']+1):
            raise ValueError(result.get('error','invalid_budget_receipt') if isinstance(result,dict)
                             else 'invalid_budget_receipt')
        with self._budget_db() as db:
            db.execute('UPDATE allocation SET receipt=?,pending_request=\'\' WHERE resource_id=?',
                       (_canonical(result).decode(),asset_ref))
        return result

    def _cleanup_asset(self, row, *, principal=None, maintenance=None, final_state='deleted'):
        if (principal is None)==(maintenance is None):raise ValueError('maintenance_unavailable')
        row=dict(row)
        if final_state not in ('expired','cancelled','deleted'):raise ValueError('asset_cleanup_pending')
        with self._db() as db:
            journal=db.execute('SELECT * FROM asset_delete_journal WHERE asset_ref=?',(row['asset_ref'],)).fetchone()
        status=self.files.file_status_for_owner(row['tenant'],row['owner'],row['file_ref'])
        if journal is not None:
            if (journal['tenant']!=row['tenant'] or journal['owner']!=row['owner']
                    or journal['file_ref']!=row['file_ref']):raise ValueError('asset_delete_unverified')
            expected_version=journal['expected_version'];key=journal['idempotency_key'];fingerprint=journal['fingerprint']
            name=journal.get('old_name') if isinstance(journal,dict) else None
            name=name or (status['name'] if status else row['name'])
        else:
            expected_version=(status.get('version',1) if status else (row['file_version'] or 1))
            name=status['name'] if status else row['name']
            key='asset-maintenance-'+row['asset_ref']
            fingerprint=_sha({'asset_ref':row['asset_ref'],'file_ref':row['file_ref'],
                'expected_version':expected_version,'reason':final_state})
            if status is not None:
                self.files.begin_file_operation_for_owner(row['tenant'],row['owner'],row['file_ref'],'delete',
                    expected_version,old_name=name,size_bytes=row['expected_size'],
                    content_hash=(row['expected_sha256'] if status.get('content_hash') else None),
                    idempotency_key=key,fingerprint=fingerprint,_unpublished_asset_ref=row['asset_ref'])
            with self._db() as db:
                db.execute("INSERT INTO asset_delete_journal(asset_ref,tenant,owner,file_ref,idempotency_key,fingerprint,expected_version,state,barrier_set,created_at,updated_at) VALUES(?,?,?,?,?,?,?,'pending',1,?,?)",
                    (row['asset_ref'],row['tenant'],row['owner'],row['file_ref'],key,fingerprint,
                     expected_version,_stamp(),_stamp()))
                db.execute("UPDATE asset_transaction SET state='delete_pending',failure_code='asset_delete_pending' WHERE asset_ref=?",
                           (row['asset_ref'],))
            journal={'expected_version':expected_version,'idempotency_key':key,'fingerprint':fingerprint,
                     'state':'pending','barrier_set':1}
        # A previous process may have installed the file barrier but stopped
        # before it persisted the provider journal's barrier bit.
        if not journal['barrier_set']:
            if status is not None:
                self.files.begin_file_operation_for_owner(row['tenant'],row['owner'],row['file_ref'],'delete',
                    expected_version,old_name=name,size_bytes=row['expected_size'],
                    content_hash=(row['expected_sha256'] if status.get('content_hash') else None),
                    idempotency_key=key,fingerprint=fingerprint,_unpublished_asset_ref=row['asset_ref'])
            with self._db() as db:
                db.execute("UPDATE asset_delete_journal SET barrier_set=1,updated_at=? WHERE asset_ref=?",
                           (_stamp(),row['asset_ref']))
        with self._db() as db:
            db.execute("UPDATE asset_delete_journal SET state='unlinking',barrier_set=1,updated_at=?,failure_code=NULL WHERE asset_ref=?",
                       (_stamp(),row['asset_ref']))
        try:
            self._unlink_asset_paths(row,allow_partial=row['file_version'] is None)
            if status is not None:
                self.files.remove_delete_pending_metadata_for_owner(row['tenant'],row['owner'],row['file_ref'],
                    expected_version,name=name)
                self.files.finish_file_operation_for_owner(row['tenant'],row['owner'],row['file_ref'],'delete',
                    expected_version,idempotency_key=key,fingerprint=fingerprint,state='deleted')
        except (OSError,ValueError) as exc:
            with self._db() as db:
                db.execute("UPDATE asset_delete_journal SET state='cleanup_pending',updated_at=?,failure_code='asset_cleanup_pending' WHERE asset_ref=?",
                           (_stamp(),row['asset_ref']))
                pending_state='delete_pending' if final_state=='deleted' else 'cleanup_pending'
                db.execute("UPDATE asset_transaction SET state=?,failure_code='asset_cleanup_pending' WHERE asset_ref=?",
                           (pending_state,row['asset_ref']))
            if principal is not None:
                try:self._budget_transition(principal,row['asset_ref'],'cleanup_pending')
                except (ValueError,OSError):pass
            if str(exc) in ('request_cancelled','request_timeout'):raise
            raise ValueError('asset_cleanup_pending') from None
        with self._db() as db:
            db.execute("UPDATE asset_delete_journal SET state='deleted',updated_at=?,failure_code=NULL WHERE asset_ref=?",
                       (_stamp(),row['asset_ref']))
            db.execute("UPDATE asset_transaction SET state=?,failure_code=NULL WHERE asset_ref=?",
                       (final_state,row['asset_ref']))
        if not self.verify_deleted(row['asset_ref']):raise ValueError('asset_delete_unverified')
        if principal is not None:
            self._asset_release_public(principal,row['asset_ref'])
        else:
            self._asset_release_maintenance(row['asset_ref'],maintenance)
        return {'asset_ref':row['asset_ref'],'file_ref':row['file_ref'],'state':final_state,
                'budget_released':True}

    def _cleanup_expired(self, *, principal=None, maintenance=None, limit=100, now=None):
        if (principal is None)==(maintenance is None):raise ValueError('maintenance_unavailable')
        if principal is not None:require_principal(principal)
        if type(limit) is not int or not 1<=limit<=1000:raise ValueError('invalid_cleanup_limit')
        current=datetime.now(timezone.utc) if now is None else now
        if not isinstance(current,datetime):raise ValueError('invalid_cleanup_time')
        current=current if current.tzinfo else current.replace(tzinfo=timezone.utc)
        current=current.astimezone(timezone.utc).isoformat()
        with self._db() as db:
            sql="SELECT * FROM asset_transaction WHERE state IN ('uploading','sealed','committing','cleanup_pending','delete_pending','expired','cancelled','deleted')"
            args=[]
            if principal is not None:
                sql+=' AND tenant=? AND owner=?';args.extend((principal.tenant_id,principal.account_id))
            sql+=' ORDER BY expires_at,asset_ref LIMIT ?';args.append(limit*4)
            rows=db.execute(sql,args).fetchall()
        result={'expired':0,'errors':0,'released':0}
        processed=0
        for snapshot in rows:
            row=dict(snapshot)
            if processed>=limit:break
            journal=None
            with self._db() as db:
                journal=db.execute('SELECT * FROM asset_delete_journal WHERE asset_ref=?',(row['asset_ref'],)).fetchone()
            if row['state']=='committing' and principal is not None:
                with self._db() as db:
                    if self._reconcile(row,db,principal):continue
            eligible=(row['state'] in ('cleanup_pending','delete_pending','expired','cancelled','deleted')
                      or (row['state'] in ('uploading','sealed','committing') and row['expires_at']<=current))
            if not eligible:continue
            if row['state']=='deleted' and journal is None:continue
            final_state=('expired' if row['state'] in ('uploading','sealed','committing')
                         else row['state'] if row['state'] in ('expired','cancelled') else 'deleted')
            try:
                with self.datasets._db(check_after_yield=False):
                    self._cleanup_asset(row,principal=principal,maintenance=maintenance,
                                        final_state=final_state)
                processed+=1;result['released']+=1
                if final_state=='expired':result['expired']+=1
            except (OSError,ValueError,sqlite3.Error):
                processed+=1;result['errors']+=1
        return result

    def _maintain(self, principal, cancel_event=None, deadline=None):
        # Quota and FileStore reservations share the same lease as dataset writes.
        self.scan_grants.maintain(principal, cancel_event=cancel_event, deadline=deadline)
        with self.datasets._db(cancel_event, deadline) as _:
            self._reconcile_budget(principal)
        self._cleanup_expired(principal=principal,limit=100)

    def cleanup_expired(self, *, maintenance, limit=100):
        """Run fixed-provider cleanup without a fabricated or active principal."""
        return self._cleanup_expired(maintenance=maintenance,limit=limit)

    def _owned(self, db, asset_ref, principal):
        if not isinstance(asset_ref, str) or not _TOKEN.fullmatch(asset_ref):
            raise ValueError("asset_not_found")
        row = db.execute("SELECT * FROM asset_transaction WHERE asset_ref=? AND tenant=? AND owner=?",
                         (asset_ref, principal.tenant_id, principal.account_id)).fetchone()
        if row is None:
            raise ValueError("asset_not_found")
        self._require_row_origin(row,principal)
        return row

    def _require_row_origin(self, row, principal):
        if not row['source_origin']:return
        origin=self.files.catalog._source_origin(principal)
        stored=json.loads(row['source_origin'])
        if origin is None or any(origin[k]!=stored[k] for k in ('registration_id','installation_scope')):
            raise PermissionError('source_delete_required')

    def _status(self, row):
        value = {"asset_ref": row["asset_ref"], "state": row["state"], "version": row["version"],
                 "received_bytes": row["received"], "size_bytes": row["expected_size"],
                 "content_sha256": row["expected_sha256"], "expires_at": row["expires_at"],
                 "folder_id": row["folder_id"]}
        if row["preview_digest"]:
            value.update(preview=self._preview(row), preview_digest=row["preview_digest"])
        if row["state"] == "committed":
            value.update(file_ref=row["file_ref"], file_version=row["file_version"])
        if row["failure_code"]:
            value["failure_code"] = row["failure_code"]
        return value

    @staticmethod
    def _preview(row):
        return {"name": row["name"], "content_type": row["content_type"],
                "size_bytes": row["expected_size"], "content_sha256": row["expected_sha256"],
                "folder_id": row["folder_id"]}

    def _file_status(self, row, principal):
        value = self._owned_file_status(row["file_ref"], principal)
        if (not value or value.get("tenant") != row["tenant"]
                or value.get("owner_account_id") != row["owner"]):
            return None
        return value

    def _reconcile(self, row, db, principal):
        file = self._file_status(row, principal)
        if file is None:
            return False
        if (file.get("lifecycle") == "saved" and file.get("size_bytes") == row["expected_size"]
                and file.get("content_hash") == row["expected_sha256"]):
            db.execute("UPDATE asset_transaction SET state='committed',file_version=?,failure_code=NULL WHERE asset_ref=?",
                       (file.get("version", 1), row["asset_ref"]))
            return True
        return False

    def _verify_file(self, row, cancel_event, deadline, *, read_range=None):
        path = self._path(row)
        try:
            fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
            with os.fdopen(fd, "rb") as stream:
                before = os.fstat(stream.fileno())
                if (not stat.S_ISREG(before.st_mode) or before.st_nlink != 1
                        or before.st_size != row["expected_size"]):
                    raise ValueError("asset_content_changed")
                digest = hashlib.sha256()
                length = 0
                selected = bytearray() if read_range is not None else None
                range_start, range_end = read_range if read_range is not None else (0, 0)
                while True:
                    self._check(cancel_event, deadline)
                    chunk = stream.read(1024 * 1024)
                    if not chunk:
                        break
                    if selected is not None:
                        start = max(range_start, length)
                        end = min(range_end, length + len(chunk))
                        if start < end:
                            selected.extend(chunk[start - length:end - length])
                    digest.update(chunk)
                    length += len(chunk)
                after = os.fstat(stream.fileno())
                current = os.stat(path, follow_symlinks=False)
                identity = lambda value: (value.st_dev, value.st_ino, value.st_size, value.st_mtime_ns, value.st_ctime_ns)
                if identity(before) != identity(after) or identity(after) != identity(current):
                    raise ValueError("asset_content_changed")
        except OSError:
            raise ValueError("asset_content_changed") from None
        actual = digest.hexdigest()
        if length != row["expected_size"] or actual != row["expected_sha256"]:
            raise ValueError("asset_content_changed")
        return (path, actual, bytes(selected)) if selected is not None else (path, actual)

    def _append_managed_chunk(self, file_ref, name, offset, chunk, cancel_event=None, deadline=None):
        """One secure sequential writer shared by generated assets and ordinary uploads."""
        if (not isinstance(file_ref,str) or not _FILE_ID.fullmatch(file_ref)
                or not isinstance(chunk,bytes) or not chunk or len(chunk)>MAX_CHUNK_BYTES
                or type(offset) is not int or offset<0):
            raise ValueError('invalid_asset_request')
        self._validate_name(name)
        self._check(cancel_event,deadline)
        self._prepare_root()
        root_fd=os.open(self.files_root,os.O_RDONLY|getattr(os,'O_DIRECTORY',0)|getattr(os,'O_NOFOLLOW',0))
        leaf=file_ref+'_'+name
        fd=None
        try:
            fd=os.open(leaf,os.O_RDWR|os.O_CREAT|getattr(os,'O_NOFOLLOW',0),0o600,dir_fd=root_fd)
            with os.fdopen(fd,'r+b') as target:
                fd=None
                before=os.fstat(target.fileno())
                if not stat.S_ISREG(before.st_mode) or before.st_nlink!=1 or before.st_size<offset:
                    raise ValueError('asset_content_changed')
                if before.st_size!=offset:
                    target.truncate(offset)
                    target.flush();os.fsync(target.fileno())
                self._check(cancel_event,deadline)
                target.seek(offset)
                target.write(chunk)
                target.flush();os.fsync(target.fileno())
                self._check(cancel_event,deadline)
                after=os.fstat(target.fileno())
                current=os.stat(leaf,dir_fd=root_fd,follow_symlinks=False)
                if (not stat.S_ISREG(after.st_mode) or after.st_nlink!=1
                        or (before.st_dev,before.st_ino)!=(after.st_dev,after.st_ino)
                        or (after.st_dev,after.st_ino,after.st_size)!=(current.st_dev,current.st_ino,current.st_size)
                        or after.st_size!=offset+len(chunk)):
                    raise ValueError('asset_content_changed')
        except BaseException:
            # File bytes may reach disk before the journal offset. Restore the
            # committed prefix so an exact retry can safely write the chunk.
            try:
                rollback=os.open(leaf,os.O_RDWR|getattr(os,'O_NOFOLLOW',0),dir_fd=root_fd)
                with os.fdopen(rollback,'r+b') as target:
                    status=os.fstat(target.fileno())
                    if stat.S_ISREG(status.st_mode) and status.st_nlink==1 and status.st_size>=offset:
                        target.truncate(offset);target.flush();os.fsync(target.fileno())
            except OSError:
                pass
            raise
        finally:
            if fd is not None:os.close(fd)
            os.close(root_fd)

    def _ensure_managed_file(self, file_ref, name):
        """Create or validate an empty regular file below the managed root."""
        if not isinstance(file_ref,str) or not _FILE_ID.fullmatch(file_ref):
            raise ValueError('invalid_asset_request')
        self._validate_name(name)
        self._prepare_root()
        root_fd=os.open(self.files_root,os.O_RDONLY|getattr(os,'O_DIRECTORY',0)|getattr(os,'O_NOFOLLOW',0))
        leaf=file_ref+'_'+name
        try:
            try:
                fd=os.open(leaf,os.O_RDWR|os.O_CREAT|os.O_EXCL|getattr(os,'O_NOFOLLOW',0),0o600,dir_fd=root_fd)
            except FileExistsError:
                fd=os.open(leaf,os.O_RDWR|getattr(os,'O_NOFOLLOW',0),dir_fd=root_fd)
            with os.fdopen(fd,'r+b') as stream:
                record=os.fstat(stream.fileno())
                current=os.stat(leaf,dir_fd=root_fd,follow_symlinks=False)
                if (not stat.S_ISREG(record.st_mode) or record.st_nlink!=1 or record.st_size!=0
                        or (record.st_dev,record.st_ino)!=(current.st_dev,current.st_ino)):
                    raise ValueError('asset_content_changed')
                os.fsync(stream.fileno())
            os.fsync(root_fd)
        except OSError:
            raise ValueError('asset_content_changed') from None
        finally:
            os.close(root_fd)

    @staticmethod
    def _validate_name(name):
        if (not isinstance(name, str) or not name or len(name) > 240 or Path(name).name != name
                or name in (".", "..") or "/" in name or "\\" in name
                or any(ord(ch) < 32 or ord(ch) == 127 for ch in name)):
            raise ValueError("invalid_asset_request")

    def _validate_begin(self, payload, *, source=False):
        allowed = {"action", "name", "content_type", "size_bytes", "content_sha256", "idempotency_key", "folder_id"}
        if set(payload) - allowed or not {"action", "name", "content_type", "size_bytes", "content_sha256", "idempotency_key"}.issubset(payload):
            raise ValueError("invalid_asset_request")
        self._validate_name(payload["name"])
        if (not isinstance(payload["content_type"], str) or not re.fullmatch(r"[A-Za-z0-9!#$&^_.+-]+/[A-Za-z0-9!#$&^_.+-]+", payload["content_type"])
                or len(payload["content_type"]) > 100):
            raise ValueError("invalid_asset_request")
        minimum, maximum = (0, MAX_SOURCE_ASSET_BYTES) if source else (1, MAX_ASSET_BYTES)
        if type(payload["size_bytes"]) is not int or not minimum <= payload["size_bytes"] <= maximum:
            raise ValueError("invalid_asset_request")
        if not isinstance(payload["content_sha256"], str) or not _SHA256.fullmatch(payload["content_sha256"]):
            raise ValueError("invalid_asset_request")
        if not isinstance(payload["idempotency_key"], str) or not _IDEMPOTENCY.fullmatch(payload["idempotency_key"]):
            raise ValueError("invalid_asset_request")
        folder = payload.get("folder_id")
        if folder is not None and (not isinstance(folder, str) or not folder or len(folder) > 100):
            raise ValueError("invalid_asset_request")

    def _begin(self, payload, principal, cancel_event, deadline, *, _origin=None):
        self._check(cancel_event, deadline)
        self._active_owner(principal)
        fingerprint_value = {key: payload.get(key) for key in ("name", "content_type", "size_bytes", "content_sha256", "folder_id")}
        if _origin is not None:fingerprint_value['source_origin']={k:_origin[k] for k in ('registration_id','installation_scope')}
        fingerprint = _sha(fingerprint_value)
        with self.datasets._db(cancel_event, deadline) as dsdb:
            with self._db() as db:
                existing = db.execute("SELECT * FROM asset_transaction WHERE tenant=? AND owner=? AND idempotency_key=?",
                                      (principal.tenant_id, principal.account_id, payload["idempotency_key"])).fetchone()
                if existing:
                    self._require_row_origin(existing,principal)
                    if existing["fingerprint"] != fingerprint:
                        raise ValueError("idempotency_conflict")
                    return self._receipt(existing, principal, cancel_event, deadline, durable_commit=True) if existing["state"] == "committed" else self._status(existing)
                if payload.get("folder_id") is not None:
                    folder = self._owned_folder(payload["folder_id"], principal)
                    if (folder is None or folder.get("tenant") != principal.tenant_id
                            or folder.get("owner_account_id") != principal.account_id):
                        raise ValueError("folder_not_found")
                asset_ref = secrets.token_hex(16)
                self._budget_update(principal, asset_ref, payload["size_bytes"], payload["size_bytes"])
                # A crash between metadata creation and the transaction commit
                # must retain a known physical cleanup target in the journal.
                file_info = {"asset_ref":asset_ref,"file_ref":str(uuid4()),"name":payload["name"],"tenant":principal.tenant_id,"owner":principal.account_id}
                with self._budget_db() as journal:
                    journal.execute("UPDATE allocation SET file_info=? WHERE resource_id=?", (_canonical(file_info).decode(), asset_ref))
                file = self.files.define(principal, payload["name"], payload["content_type"], "…",
                                         "public_service:library_assets", size_bytes=payload["size_bytes"],
                                         file_id=file_info["file_ref"])
                path = self.files_root / (file["id"] + "_" + payload["name"])
                try:
                    self.files.mark_temporary(principal, file["id"], "library_asset")
                    self.files.protect_file(principal, file["id"])
                    if payload.get("folder_id") is not None and self.files.set_file_folder(
                            principal, file["id"], payload["folder_id"]) is None:
                        raise ValueError("folder_not_found")
                    if _origin is not None and payload["size_bytes"] == 0:
                        self._ensure_managed_file(file["id"], payload["name"])
                    expires = datetime.now(timezone.utc) + timedelta(seconds=MAX_LEASE_SECONDS)
                    db.execute("""INSERT INTO asset_transaction
                      (asset_ref,tenant,owner,idempotency_key,fingerprint,file_ref,name,content_type,folder_id,
                       expected_size,expected_sha256,received,state,version,expires_at,created_at)
                      VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""", (
                        asset_ref, principal.tenant_id, principal.account_id, payload["idempotency_key"],
                        fingerprint, file["id"], payload["name"], payload["content_type"], payload.get("folder_id"),
                        payload["size_bytes"], payload["content_sha256"], 0, "uploading", 1,
                        expires.isoformat(), _stamp()))
                    if _origin is not None:
                        current=self.files.catalog._source_origin(principal)
                        if current is None or any(current[k]!=_origin[k] for k in ('registration_id','installation_scope')):
                            raise PermissionError('trusted_peer_required')
                        db.execute('UPDATE asset_transaction SET source_origin=? WHERE asset_ref=?',(_canonical(_origin).decode(),asset_ref))
                    row = db.execute("SELECT * FROM asset_transaction WHERE asset_ref=?", (asset_ref,)).fetchone()
                    self._check(cancel_event, deadline)
                    return self._status(row)
                except BaseException:
                    removed = self._remove_file({"asset_ref":asset_ref,"file_ref":file["id"],"name":payload["name"],"tenant":principal.tenant_id,"owner":principal.account_id}, principal)
                    self._budget_transition(principal, asset_ref, "release" if removed else "cleanup_pending")
                    raise

    def _append(self, payload, principal, cancel_event, deadline):
        if set(payload) != {"action", "asset_ref", "offset", "content_base64"}:
            raise ValueError("invalid_asset_request")
        if type(payload["offset"]) is not int or payload["offset"] < 0:
            raise ValueError("invalid_asset_request")
        encoded = payload["content_base64"]
        if not isinstance(encoded, str) or len(encoded) > ((MAX_CHUNK_BYTES + 2) // 3) * 4:
            raise ValueError("invalid_asset_request")
        try:
            chunk = base64.b64decode(encoded, validate=True)
        except (binascii.Error, ValueError):
            raise ValueError("invalid_asset_request") from None
        if not chunk or len(chunk) > MAX_CHUNK_BYTES:
            raise ValueError("invalid_asset_request")
        self._check(cancel_event, deadline)
        self._active_owner(principal)
        with self._db() as db:
            row = self._owned(db, payload["asset_ref"], principal)
            if row["state"] != "uploading" or row["expires_at"] <= _stamp():
                raise ValueError("asset_not_uploading")
            if payload["offset"] < row["received"] and payload["offset"] + len(chunk) <= row["received"]:
                path = self._path(row)
                try:
                    fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
                    with os.fdopen(fd, "rb") as source:
                        before = os.fstat(source.fileno())
                        if not stat.S_ISREG(before.st_mode) or before.st_nlink != 1:
                            raise ValueError("asset_content_changed")
                        source.seek(payload["offset"])
                        prior = source.read(len(chunk))
                        after = os.fstat(source.fileno())
                        if (before.st_dev, before.st_ino, before.st_size) != (after.st_dev, after.st_ino, after.st_size):
                            raise ValueError("asset_content_changed")
                except OSError:
                    raise ValueError("asset_content_changed") from None
                if prior != chunk:
                    raise ValueError("asset_offset_conflict")
                return self._status(row)
            if payload["offset"] != row["received"] or row["received"] + len(chunk) > row["expected_size"]:
                raise ValueError("asset_offset_conflict")
            self._append_managed_chunk(row["file_ref"],row["name"],row["received"],chunk,
                                       cancel_event,deadline)
            db.execute("UPDATE asset_transaction SET received=received+?,version=version+1 WHERE asset_ref=?",
                       (len(chunk), row["asset_ref"]))
            updated = db.execute("SELECT * FROM asset_transaction WHERE asset_ref=?", (row["asset_ref"],)).fetchone()
            return self._status(updated)

    def _seal(self, payload, principal, cancel_event, deadline):
        if set(payload) != {"action", "asset_ref", "expected_version"} or type(payload["expected_version"]) is not int:
            raise ValueError("invalid_asset_request")
        self._check(cancel_event, deadline)
        self._active_owner(principal)
        with self._db() as db:
            row = self._owned(db, payload["asset_ref"], principal)
            if row["state"] in ("sealed", "committing", "committed") and payload["expected_version"] == row["seal_from_version"]:
                return self._receipt(row, principal, cancel_event, deadline, durable_commit=True) if row["state"] == "committed" else self._status(row)
            if row["state"] != "uploading":
                raise ValueError("asset_not_uploading")
            if row["version"] != payload["expected_version"]:
                raise ValueError("asset_version_changed")
            if row["received"] != row["expected_size"]:
                raise ValueError("asset_size_mismatch")
            path, actual = self._verify_file(row, cancel_event, deadline)
            if actual != row["expected_sha256"]:
                raise ValueError("asset_content_changed")
            os.chmod(path, 0o400, follow_symlinks=False)
            preview = self._preview(row)
            preview_digest = _sha(preview)
            version = row["version"] + 1
            db.execute("UPDATE asset_transaction SET state='sealed',seal_from_version=?,sealed_version=?,version=?,preview_digest=? WHERE asset_ref=?",
                       (row["version"], version, version, preview_digest, row["asset_ref"]))
            sealed = db.execute("SELECT * FROM asset_transaction WHERE asset_ref=?", (row["asset_ref"],)).fetchone()
            return self._status(sealed)

    def _receipt(self, row, principal, cancel_event=None, deadline=None, *, durable_commit=False):
        value = self._status(row)
        if row["state"] != "committed":
            return value
        file = self._file_status(row, principal)
        if (file is None or file.get("lifecycle") != "saved"
                or file.get("size_bytes") != row["expected_size"]
                or file.get("content_hash") != row["expected_sha256"]):
            raise ValueError("asset_commit_uncertain")
        try:
            # A durable save has to return its authoritative receipt so the
            # process transport can preserve it across caller cancellation.
            self._verify_file(row, None if durable_commit else cancel_event,
                              None if durable_commit else deadline)
        except ValueError as exc:
            if str(exc) in ("request_cancelled", "request_timeout"):
                raise
            raise ValueError("asset_commit_uncertain") from None
        file_version = file.get("version", row["file_version"] or 1)
        if type(file_version) is not int or file_version < 1:
            raise ValueError("asset_commit_uncertain")
        value.update(file_ref=row["file_ref"], file_version=file_version,
                     content_sha256=file.get("content_hash"))
        return value

    def _commit(self, payload, principal, cancel_event, deadline):
        # The shared quota lease is still held through publication, but a
        # cancellation arriving after FileStore has durably saved the asset
        # must not replace the authoritative commit receipt.
        with self.datasets._db(cancel_event, deadline, check_after_yield=False):
            return self._commit_locked(payload, principal, cancel_event, deadline)

    def _commit_locked(self, payload, principal, cancel_event, deadline, *, require_user=True):
        if set(payload) != {"action", "asset_ref", "expected_version", "preview_digest"} or type(payload["expected_version"]) is not int:
            raise ValueError("invalid_asset_request")
        source = get_call_source(principal)
        if require_user and (source is None or source.kind != "user"):
            raise ValueError("user_confirmation_required")
        self._check(cancel_event, deadline)
        self._active_owner(principal)
        with self._db() as db:
            row = self._owned(db, payload["asset_ref"], principal)
            expected_version = row["sealed_version"]
            if (expected_version is None or payload["expected_version"] != expected_version
                    or payload["preview_digest"] != row["preview_digest"]):
                raise ValueError("asset_preview_changed")
            if row["state"] == "committed":
                return self._receipt(row, principal, cancel_event, deadline, durable_commit=True)
            if row["state"] not in ("sealed", "committing"):
                raise ValueError("asset_not_sealed")
            self._verify_file(row, cancel_event, deadline)
            if row["state"] == "sealed":
                self._check(cancel_event, deadline)
                db.execute("UPDATE asset_transaction SET state='committing',failure_code=NULL WHERE asset_ref=?", (row["asset_ref"],))
                row = db.execute("SELECT * FROM asset_transaction WHERE asset_ref=?", (row["asset_ref"],)).fetchone()
        try:
            self._check(cancel_event, deadline)
            size_label = f"{row['expected_size'] / 1024:.1f} KB"
            self.files.update_size(principal, row["file_ref"], size_label, row["expected_size"], row["expected_sha256"])
            self._check(cancel_event, deadline)
            self._budget_update(principal, row["asset_ref"], row["expected_size"], 0)
            self._budget_transition(principal, row["asset_ref"], "commit")
            self._check(cancel_event, deadline)
            saved = (self.files.save_source_file if row["source_origin"] else self.files.save_file)(principal, row["file_ref"])
            if saved is None:
                raise ValueError("asset_commit_failed")
            file_version = saved.get("version", 1)
            with self._db() as db:
                current = self._owned(db, row["asset_ref"], principal)
                db.execute("UPDATE asset_transaction SET state='committed',file_version=?,failure_code=NULL WHERE asset_ref=?",
                           (file_version, row["asset_ref"]))
                committed = db.execute("SELECT * FROM asset_transaction WHERE asset_ref=?", (row["asset_ref"],)).fetchone()
                return self._receipt(committed, principal, cancel_event, deadline, durable_commit=True)
        except (ValueError, OSError) as exc:
            with self._db() as db:
                current = self._owned(db, row["asset_ref"], principal)
                if self._reconcile(current, db, principal):
                    committed = db.execute("SELECT * FROM asset_transaction WHERE asset_ref=?", (row["asset_ref"],)).fetchone()
                    return self._receipt(committed, principal, cancel_event, deadline, durable_commit=True)
                try:
                    self._budget_update(principal, row["asset_ref"], row["expected_size"], row["expected_size"])
                except (ValueError, OSError):
                    # A failed compensation never clears the charged receipt.
                    pass
                code = str(exc) if str(exc) in ("request_cancelled", "request_timeout") else "asset_commit_failed"
                db.execute("UPDATE asset_transaction SET failure_code=? WHERE asset_ref=?", (code, row["asset_ref"]))
            if str(exc) in ("request_cancelled", "request_timeout"):
                raise ValueError(str(exc)) from None
            raise ValueError("asset_commit_failed") from None

    def _status_action(self, payload, principal, cancel_event, deadline):
        if set(payload) != {"action", "asset_ref"}:
            raise ValueError("invalid_asset_request")
        self._active_owner(principal)
        with self._db() as db:
            row = self._owned(db, payload["asset_ref"], principal)
            if row["state"] == "committing" and self._reconcile(row, db, principal):
                row = db.execute("SELECT * FROM asset_transaction WHERE asset_ref=?", (row["asset_ref"],)).fetchone()
            return self._receipt(row, principal, cancel_event, deadline) if row["state"] == "committed" else self._status(row)

    def cleanup_uncommitted(self, *, tenant, owner, asset_ref, maintenance, expected_begin_key=None):
        """Constructor-only exact target; no RPC or current-user impersonation."""
        from dsh_plugin_runtime.governance_usage import active_plugin
        from .cleanup_receiver import ReleaseCollector
        if active_plugin.get() is not None and type(maintenance) is not ReleaseCollector:
            raise PermissionError('maintenance_platform_only')
        if not callable(getattr(maintenance,'release_deleted',None)):
            raise ValueError('maintenance_unavailable')
        with self.datasets._db(None,None):
            with self._db() as db:
                if asset_ref is None:
                    # Only the fixed root receiver can supply this durable begin
                    # proof. Never replay begin or infer absence means no writes.
                    if not isinstance(expected_begin_key,str) or not _IDEMPOTENCY.fullmatch(expected_begin_key):
                        raise ValueError('asset_cleanup_target_mismatch')
                    row=db.execute('SELECT * FROM asset_transaction WHERE tenant=? AND owner=? AND idempotency_key=?',
                        (tenant,owner,expected_begin_key)).fetchone()
                else:
                    row=db.execute('SELECT * FROM asset_transaction WHERE asset_ref=? AND tenant=? AND owner=?',
                        (asset_ref,tenant,owner)).fetchone()
                if row is None:raise ValueError('asset_not_found')
                if expected_begin_key is not None and row['idempotency_key']!=expected_begin_key:
                    raise ValueError('asset_cleanup_target_mismatch')
                # Committing is uncertain: it may already have published bytes.
                # Do not reconcile it with a revoked/borrowed principal.
                if row['file_version'] is not None or row['state'] not in (
                        'uploading','sealed','cleanup_pending','cancelled','expired'):
                    raise ValueError('asset_already_published')
                snapshot=dict(row)
            return self._cleanup_asset(snapshot,maintenance=maintenance,
                final_state='expired' if row['state']=='expired' else 'cancelled')

    def _cancel(self, payload, principal, cancel_event, deadline):
        if set(payload) != {"action", "asset_ref"}:
            raise ValueError("invalid_asset_request")
        self._check(cancel_event, deadline)
        self._active_owner(principal)
        with self.datasets._db(cancel_event, deadline):
            with self._db() as db:
                row = self._owned(db, payload["asset_ref"], principal)
                if row["state"] == "committing" and self._reconcile(row, db, principal):
                    row = db.execute("SELECT * FROM asset_transaction WHERE asset_ref=?", (row["asset_ref"],)).fetchone()
                if row["state"] in ("delete_pending", "deleted"):
                    raise ValueError("asset_delete_pending")
                if row["state"] == "committed":
                    return self._receipt(row, principal, cancel_event, deadline, durable_commit=True)
                final_state=row["state"] if row["state"] in ("cancelled","expired") else "cancelled"
                snapshot=dict(row)
            # Install the persistent reader barrier before unlinking and reuse
            # the exact same path verification/release flow for retries.
            try:
                self._cleanup_asset(snapshot,principal=principal,final_state=final_state)
            except ValueError as exc:
                if str(exc)!='asset_cleanup_pending':raise
            with self._db() as db:
                result=db.execute("SELECT * FROM asset_transaction WHERE asset_ref=?",
                                  (snapshot["asset_ref"],)).fetchone()
            return self._status(result)

    def _read(self, payload, principal, cancel_event, deadline):
        if set(payload) != {"action", "asset_ref", "offset", "max_bytes"}:
            raise ValueError("invalid_asset_request")
        if (type(payload["offset"]) is not int or payload["offset"] < 0
                or type(payload["max_bytes"]) is not int or not 1 <= payload["max_bytes"] <= MAX_READ_BYTES):
            raise ValueError("invalid_asset_request")
        self._check(cancel_event, deadline)
        self._active_owner(principal)
        with self._db() as db:
            row = self._owned(db, payload["asset_ref"], principal)
            if row["state"] != "committed":
                raise ValueError("asset_not_found")
            file = self._file_status(row, principal)
            if (file is None or file.get("lifecycle") != "saved"
                    or file.get("size_bytes") != row["expected_size"]
                    or file.get("content_hash") != row["expected_sha256"]):
                raise ValueError("asset_commit_uncertain")
            file_version = file.get("version", row["file_version"] or 1)
            if type(file_version) is not int or file_version < 1:
                raise ValueError("asset_commit_uncertain")
            if payload["offset"] > row["expected_size"]:
                raise ValueError("invalid_asset_range")
            if self.files.is_access_barred(principal, row["file_ref"]):
                raise ValueError("asset_not_found")
            _, _, value = self._verify_file(row, cancel_event, deadline,
                                            read_range=(payload["offset"], payload["offset"] + payload["max_bytes"]))
            if self.files.is_access_barred(principal, row["file_ref"]):
                raise ValueError("asset_not_found")
            return {"asset_ref": row["asset_ref"], "file_ref": row["file_ref"],
                    "file_version": file_version, "content_sha256": file["content_hash"],
                    "offset": payload["offset"], "next_offset": payload["offset"] + len(value),
                    "eof": payload["offset"] + len(value) >= row["expected_size"],
                    "content_base64": base64.b64encode(value).decode("ascii")}

    def _file_ref_row(self, db, file_ref, principal):
        return db.execute("SELECT * FROM asset_transaction WHERE file_ref=? AND tenant=? AND owner=?",
                          (file_ref,principal.tenant_id,principal.account_id)).fetchone()

    def _rename_pending(self, file_ref, principal):
        with self._db() as db:
            row=db.execute("SELECT 1 FROM asset_rename_operation WHERE file_ref=? AND tenant=? AND owner=? AND state='pending' LIMIT 1",
                            (file_ref,principal.tenant_id,principal.account_id)).fetchone()
            return row is not None

    def _rename_history_names(self, db, file_ref, principal):
        names=set()
        for row in db.execute("SELECT old_name,new_name FROM asset_rename_operation WHERE file_ref=? AND tenant=? AND owner=?",
                              (file_ref,principal.tenant_id,principal.account_id)):
            names.add(row['old_name']); names.add(row['new_name'])
        return names

    def _managed_path(self, file_ref, name):
        self._validate_name(name)
        if not isinstance(file_ref,str) or not _FILE_ID.fullmatch(file_ref):
            raise ValueError('file_not_found')
        path=self.files_root/(file_ref+'_'+name)
        if path.parent.resolve() != self.files_root:
            raise ValueError('file_not_found')
        return path

    def _hash_named_file(self, root_fd, name, expected_size, cancel_event, deadline, *, allowed_links=(1,)):
        if (not isinstance(name,str) or not name or len(name)>300 or name in ('.','..')
                or '/' in name or '\\' in name or '\x00' in name):
            raise ValueError('file_not_found')
        try:
            fd=os.open(name,os.O_RDONLY|getattr(os,'O_NOFOLLOW',0),dir_fd=root_fd)
            with os.fdopen(fd,'rb') as stream:
                before=os.fstat(stream.fileno())
                if (not stat.S_ISREG(before.st_mode) or before.st_nlink not in allowed_links
                        or before.st_size != expected_size):
                    raise ValueError('file_changed')
                digest=hashlib.sha256()
                while True:
                    self._check(cancel_event,deadline)
                    chunk=stream.read(1024*1024)
                    if not chunk:break
                    digest.update(chunk)
                after=os.fstat(stream.fileno())
                current=os.stat(name,dir_fd=root_fd,follow_symlinks=False)
        except OSError:
            raise ValueError('file_not_found') from None
        identity=lambda s:(s.st_dev,s.st_ino,s.st_size,s.st_mtime_ns,s.st_ctime_ns)
        if identity(before)!=identity(after) or identity(after)!=identity(current):
            raise ValueError('file_changed')
        return digest.hexdigest(),after

    def _safe_link_rename(self, file_ref, old_name, new_name, size_bytes, content_sha256,
                          cancel_event, deadline):
        self._prepare_root()
        flags=os.O_RDONLY|getattr(os,'O_DIRECTORY',0)|getattr(os,'O_NOFOLLOW',0)
        try:
            root_fd=os.open(self.files_root,flags)
        except OSError:
            raise ValueError('file_store_unavailable') from None
        old_leaf=file_ref+'_'+old_name
        new_leaf=file_ref+'_'+new_name
        try:
            def exists(leaf):
                try:return os.stat(leaf,dir_fd=root_fd,follow_symlinks=False)
                except FileNotFoundError:return None
                except OSError:raise ValueError('file_changed') from None
            old_stat=exists(old_leaf); new_stat=exists(new_leaf)
            if old_stat is not None and new_stat is None:
                digest,verified=self._hash_named_file(root_fd,old_leaf,size_bytes,cancel_event,deadline)
                if digest != content_sha256 or (verified.st_dev,verified.st_ino)!=(old_stat.st_dev,old_stat.st_ino):
                    raise ValueError('file_changed')
                self._check(cancel_event,deadline)
                try:
                    os.link(old_leaf,new_leaf,src_dir_fd=root_fd,dst_dir_fd=root_fd,follow_symlinks=False)
                    os.fsync(root_fd)
                except FileExistsError:
                    pass
                except OSError:
                    raise ValueError('file_rename_failed') from None
                old_stat=exists(old_leaf); new_stat=exists(new_leaf)
            if old_stat is not None and new_stat is not None:
                if ((old_stat.st_dev,old_stat.st_ino)!=(new_stat.st_dev,new_stat.st_ino)
                        or old_stat.st_nlink!=2 or new_stat.st_nlink!=2
                        or not stat.S_ISREG(old_stat.st_mode) or not stat.S_ISREG(new_stat.st_mode)):
                    raise ValueError('file_name_exists')
                digest,verified=self._hash_named_file(root_fd,new_leaf,size_bytes,cancel_event,deadline,allowed_links=(2,))
                if digest != content_sha256 or (verified.st_dev,verified.st_ino)!=(new_stat.st_dev,new_stat.st_ino):
                    raise ValueError('file_changed')
                self._check(cancel_event,deadline)
                current_old=exists(old_leaf); current_new=exists(new_leaf)
                if (current_old is None or current_new is None
                        or (current_old.st_dev,current_old.st_ino)!=(current_new.st_dev,current_new.st_ino)):
                    raise ValueError('file_changed')
                os.unlink(old_leaf,dir_fd=root_fd)
                os.fsync(root_fd)
                old_stat=None; new_stat=exists(new_leaf)
            if old_stat is None and new_stat is not None:
                digest,verified=self._hash_named_file(root_fd,new_leaf,size_bytes,cancel_event,deadline)
                if digest != content_sha256 or (verified.st_dev,verified.st_ino)!=(new_stat.st_dev,new_stat.st_ino):
                    raise ValueError('file_changed')
                return
            if old_stat is None and new_stat is None:
                raise ValueError('file_not_found')
            raise ValueError('file_rename_failed')
        finally:
            os.close(root_fd)

    def describe_managed_file(self, file_ref, principal, *, cancel_event=None, deadline=None):
        p=require_principal(principal); self._active_owner(p)
        self._check(cancel_event,deadline)
        with self._read_db(cancel_event=cancel_event,deadline=deadline) as db:
            row=self._file_ref_row(db,file_ref,p)
            if row is None or row['state']!='committed':raise ValueError('file_not_found')
            pending=db.execute("SELECT 1 FROM asset_rename_operation WHERE file_ref=? AND tenant=? AND owner=? AND state='pending' LIMIT 1",
                               (file_ref,p.tenant_id,p.account_id)).fetchone()
            if pending:raise ValueError('file_not_found')
            delete=db.execute("SELECT 1 FROM asset_delete_journal WHERE file_ref=? AND tenant=? AND owner=? AND state!='deleted' LIMIT 1",
                              (file_ref,p.tenant_id,p.account_id)).fetchone()
            if delete:raise ValueError('file_not_found')
            status=self._file_status(row,p)
            if (status is None or status.get('lifecycle')!='saved' or status.get('name')!=row['name']
                    or status.get('size_bytes')!=row['expected_size'] or status.get('content_hash')!=row['expected_sha256']
                    or status.get('version')!=row['file_version']):raise ValueError('file_changed')
            self._verify_file(row,cancel_event,deadline)
            return {'file_ref':file_ref,'name':row['name'],'content_type':row['content_type'],
                    'total_bytes':row['expected_size'],'version':row['file_version'],
                    'lifecycle':status['lifecycle'],'expires_at':status.get('expires_at'),
                    'sha256':row['expected_sha256']}

    def read_managed_file(self, file_ref, principal, *, offset=0, max_bytes=MAX_READ_BYTES,
                          expected_version=None, expected_sha256=None, cancel_event=None, deadline=None):
        if (type(offset) is not int or offset<0 or type(max_bytes) is not int or not 1<=max_bytes<=MAX_READ_BYTES):
            raise ValueError('invalid_file_range')
        self._check(cancel_event,deadline)
        info=self.describe_managed_file(file_ref,principal,cancel_event=cancel_event,deadline=deadline)
        if expected_version is not None and expected_version!=info['version']:
            raise ValueError('file_changed')
        if expected_sha256 is not None and expected_sha256!=info['sha256']:
            raise ValueError('file_changed')
        if offset>info['total_bytes']:raise ValueError('invalid_file_range')
        p=require_principal(principal)
        with self._db() as db:
            row=self._file_ref_row(db,file_ref,p)
            if row is None or row['state']!='committed':raise ValueError('file_not_found')
            _,_,chunk=self._verify_file(row,cancel_event,deadline,read_range=(offset,offset+max_bytes))
        return {**info,'offset':offset,'next_offset':offset+len(chunk),
                'eof':offset+len(chunk)>=info['total_bytes'],
                'content_base64':base64.b64encode(chunk).decode('ascii')}

    def rename_file(self, file_ref, name, principal, *, expected_version, expected_name,
                    idempotency_key, cancel_event=None, deadline=None):
        p=require_principal(principal); self._check(cancel_event,deadline); self._active_owner(p)
        self._validate_name(name); self._validate_name(expected_name)
        if (type(expected_version) is not int or expected_version<1
                or not isinstance(idempotency_key,str) or not _IDEMPOTENCY.fullmatch(idempotency_key)):
            raise ValueError('invalid_file_rename')
        if not isinstance(file_ref,str) or not _FILE_ID.fullmatch(file_ref):raise ValueError('file_not_found')
        fingerprint=_sha({'file_ref':file_ref,'old_name':expected_name,'new_name':name,'version':expected_version})
        with self.datasets._db(cancel_event,deadline):
            with self._db() as db:
                asset=self._file_ref_row(db,file_ref,p)
                status=self._owned_file_status(file_ref,p)
                if status is None:raise ValueError('file_not_found')
                existing=db.execute('SELECT * FROM asset_rename_operation WHERE tenant=? AND owner=? AND idempotency_key=?',
                                    (p.tenant_id,p.account_id,idempotency_key)).fetchone()
                if existing and existing['fingerprint']!=fingerprint:raise ValueError('idempotency_conflict')
                if existing is not None and existing['state']=='complete':
                    return {'file_ref':file_ref,'name':name,'version':expected_version,'lifecycle':'saved','renamed':True}
                if asset is not None and asset['state']!='committed':raise ValueError('file_not_found')
                if asset is None and status.get('source')=='public_service:library_assets':
                    raise ValueError('file_not_found')
                if status.get('lifecycle')!='saved' or status.get('version')!=expected_version:
                    raise ValueError('file_version_changed')
                if existing is None:
                    if status.get('name')!=expected_name:raise ValueError('file_changed')
                    if name==expected_name:
                        return {'file_ref':file_ref,'name':name,'version':expected_version,'lifecycle':'saved','renamed':False}
                    if asset is not None and (asset['name']!=expected_name or asset['file_version']!=expected_version):
                        raise ValueError('file_changed')
                    content_hash=status.get('content_hash')
                    if asset is not None:
                        if status.get('size_bytes')!=asset['expected_size'] or content_hash!=asset['expected_sha256']:
                            raise ValueError('file_changed')
                        content_sha256=asset['expected_sha256']
                    else:
                        content_sha256=None
                    old_path=self._managed_path(file_ref,expected_name)
                    new_path=self._managed_path(file_ref,name)
                    if len(new_path.name)>255:raise ValueError('invalid_asset_request')
                    root_fd=os.open(self.files_root,os.O_RDONLY|getattr(os,'O_DIRECTORY',0)|getattr(os,'O_NOFOLLOW',0))
                    try:
                        try:os.stat(new_path.name,dir_fd=root_fd,follow_symlinks=False)
                        except FileNotFoundError:pass
                        else:raise ValueError('file_name_exists')
                        actual,_=self._hash_named_file(root_fd,old_path.name,status['size_bytes'],cancel_event,deadline)
                    finally:os.close(root_fd)
                    if content_hash is not None and actual!=content_hash:raise ValueError('file_changed')
                    content_sha256=actual
                    operation_id=uuid4().hex
                    now=_stamp()
                    self.files.begin_file_operation(p,file_ref,'rename',expected_version,
                        old_name=expected_name,new_name=name,size_bytes=status['size_bytes'],
                        content_hash=status.get('content_hash'),idempotency_key=idempotency_key,
                        fingerprint=fingerprint)
                    db.execute("INSERT INTO asset_rename_operation(operation_id,asset_ref,tenant,owner,file_ref,idempotency_key,fingerprint,expected_version,old_name,new_name,content_sha256,state,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,'pending',?,?)",
                               (operation_id,asset['asset_ref'] if asset is not None else None,p.tenant_id,p.account_id,file_ref,idempotency_key,fingerprint,expected_version,expected_name,name,content_sha256,now,now))
                    operation=db.execute('SELECT * FROM asset_rename_operation WHERE operation_id=?',(operation_id,)).fetchone()
                else:
                    operation=existing
                    if operation['file_ref']!=file_ref:raise ValueError('idempotency_conflict')
                    content_sha256=operation['content_sha256']
                    if status.get('name') not in (operation['old_name'],operation['new_name']):
                        raise ValueError('file_changed')
                    self.files.begin_file_operation(p,file_ref,'rename',expected_version,
                        old_name=operation['old_name'],new_name=operation['new_name'],
                        size_bytes=status['size_bytes'],content_hash=status.get('content_hash'),
                        idempotency_key=idempotency_key,fingerprint=fingerprint)
            self._check(cancel_event,deadline)
            size_bytes=status.get('size_bytes')
            self._safe_link_rename(file_ref,operation['old_name'],operation['new_name'],size_bytes,
                                   content_sha256,cancel_event,deadline)
            self.files.rename_managed_metadata(p,file_ref,expected_version,
                old_name=operation['old_name'],new_name=operation['new_name'],
                size_bytes=size_bytes,content_hash=status.get('content_hash'))
            self.files.finish_file_operation(p,file_ref,'rename',expected_version,
                idempotency_key=idempotency_key,fingerprint=fingerprint,state='complete')
            with self._db() as db:
                current=db.execute('SELECT * FROM asset_rename_operation WHERE operation_id=?',(operation['operation_id'],)).fetchone()
                if current is None or current['fingerprint']!=fingerprint:raise ValueError('file_changed')
                if current['asset_ref']:
                    db.execute("UPDATE asset_transaction SET name=? WHERE asset_ref=? AND tenant=? AND owner=? AND state='committed'",
                               (name,current['asset_ref'],p.tenant_id,p.account_id))
                db.execute("UPDATE asset_rename_operation SET state='complete',updated_at=?,failure_code=NULL WHERE operation_id=?",
                           (_stamp(),operation['operation_id']))
        return {'file_ref':file_ref,'name':name,'version':expected_version,'lifecycle':'saved','renamed':True}

    def delete_committed_file(self, file_ref, principal, *, expected_version, idempotency_key,
                              cancel_event=None, deadline=None):
        p=require_principal(principal); self._check(cancel_event,deadline); self._active_owner(p)
        if (not isinstance(file_ref,str) or not _FILE_ID.fullmatch(file_ref)
                or type(expected_version) is not int or expected_version<1
                or not isinstance(idempotency_key,str) or not _IDEMPOTENCY.fullmatch(idempotency_key)):
            raise ValueError('invalid_file_delete')
        fingerprint=_sha({'file_ref':file_ref,'version':expected_version})
        with self.datasets._db(cancel_event,deadline):
            self._active_owner(p)
            with self._db() as db:
                row=self._file_ref_row(db,file_ref,p)
                if row is None or row['state'] not in ('committed','delete_pending','deleted'):
                    raise ValueError('asset_not_found')
                journal=db.execute('SELECT * FROM asset_delete_journal WHERE asset_ref=?',(row['asset_ref'],)).fetchone()
                if journal and (journal['idempotency_key']!=idempotency_key or journal['fingerprint']!=fingerprint):
                    raise ValueError('idempotency_conflict')
                idem=db.execute('SELECT asset_ref,fingerprint FROM asset_delete_journal WHERE tenant=? AND owner=? AND idempotency_key=?',
                                (p.tenant_id,p.account_id,idempotency_key)).fetchone()
                if idem and (idem['asset_ref']!=row['asset_ref'] or idem['fingerprint']!=fingerprint):
                    raise ValueError('idempotency_conflict')
                if db.execute("SELECT 1 FROM asset_rename_operation WHERE file_ref=? AND tenant=? AND owner=? AND state='pending' LIMIT 1",
                              (file_ref,p.tenant_id,p.account_id)).fetchone():
                    raise ValueError('file_rename_pending')
                with self._budget_db() as budget_db:
                    allocation=budget_db.execute('SELECT * FROM allocation WHERE resource_id=? AND tenant=? AND owner=?',
                                                 (row['asset_ref'],p.tenant_id,p.account_id)).fetchone()
                receipt=json.loads(allocation['receipt']) if allocation and allocation['receipt'] else None
                valid_budget_states=('committed','cleanup_pending')
                if row['state']=='deleted':valid_budget_states=(*valid_budget_states,'released')
                if (not receipt or receipt.get('provider_id')!='resource-library'
                        or receipt.get('resource_id')!=row['asset_ref'] or receipt.get('purpose')!='library-asset'
                        or receipt.get('state') not in valid_budget_states):
                    raise ValueError('asset_budget_unmapped')
                status=self._file_status(row,p)
                if status is not None and (status.get('name')!=row['name']
                        or status.get('version')!=expected_version
                        or status.get('size_bytes')!=row['expected_size']
                        or status.get('content_hash')!=row['expected_sha256']):
                    raise ValueError('file_version_changed')

                # FileStore owns the durable access barrier. It commits first,
                # so both its normal reader and FileSourceService reject reads
                # before either the asset journal or physical bytes can change.
                operation=self.files.begin_file_operation(p,file_ref,'delete',expected_version,
                    old_name=row['name'],size_bytes=row['expected_size'],
                    content_hash=row['expected_sha256'],idempotency_key=idempotency_key,
                    fingerprint=fingerprint)
                if journal is None:
                    if row['state']!='committed':
                        raise ValueError('asset_not_found')
                    if status is None:
                        if not operation['replayed']:
                            raise ValueError('file_not_found')
                    else:
                        if status.get('lifecycle') not in ('saved','expired'):
                            raise ValueError('file_version_changed')
                        if not operation['replayed'] and status.get('lifecycle')!='saved':
                            raise ValueError('file_version_changed')
                    if not operation['replayed']:
                        self._verify_file(row,cancel_event,deadline)
                    elif status is not None:
                        path=self._path(row)
                        try:os.stat(path,follow_symlinks=False)
                        except FileNotFoundError:pass
                        except OSError:raise ValueError('asset_content_changed') from None
                        else:self._verify_file(row,cancel_event,deadline)
                    now=_stamp()
                    db.execute("INSERT INTO asset_delete_journal(asset_ref,tenant,owner,file_ref,idempotency_key,fingerprint,expected_version,state,barrier_set,created_at,updated_at) VALUES(?,?,?,?,?,?,?,'pending',0,?,?)",
                               (row['asset_ref'],p.tenant_id,p.account_id,file_ref,idempotency_key,fingerprint,expected_version,now,now))
                    db.execute("UPDATE asset_transaction SET state='delete_pending',failure_code='asset_delete_pending' WHERE asset_ref=?",
                               (row['asset_ref'],))
                    db.commit()
                elif journal['expected_version']!=expected_version:
                    raise ValueError('file_version_changed')
                elif not operation['replayed']:
                    raise ValueError('file_delete_barrier_missing')
                current=db.execute('SELECT * FROM asset_transaction WHERE asset_ref=?',(row['asset_ref'],)).fetchone()
                already_deleted=current['state']=='deleted'
            if already_deleted:
                if not self.verify_deleted(current['asset_ref']):raise ValueError('asset_delete_unverified')
                try:self._budget_transition(p,current['asset_ref'],'release')
                except (ValueError,OSError):
                    return {'file_ref':file_ref,'resource_id':current['asset_ref'],'state':'deleted',
                            'revision':expected_version,'budget_released':False}
                return {'file_ref':file_ref,'resource_id':current['asset_ref'],'state':'deleted',
                        'revision':expected_version,'budget_released':True}

            file_status=self._owned_file_status(file_ref,p)
            if file_status is None:
                if not self.files.verify_delete_barrier(p.tenant_id,p.account_id,file_ref,expected_version):
                    raise ValueError('file_delete_barrier_missing')
            elif (file_status.get('name')!=current['name']
                    or file_status.get('lifecycle')!='expired'
                    or file_status.get('version')!=expected_version):
                raise ValueError('file_delete_barrier_missing')
            with self._db() as db:
                db.execute("UPDATE asset_delete_journal SET state='unlinking',barrier_set=1,updated_at=?,failure_code=NULL WHERE asset_ref=?",
                           (_stamp(),current['asset_ref']))
            path=self._path(current)
            try:
                try:before=os.stat(path,follow_symlinks=False)
                except FileNotFoundError:before=None
                if before is not None:
                    self._verify_file(current,cancel_event,deadline)
                    root_fd=os.open(self.files_root,os.O_RDONLY|getattr(os,'O_DIRECTORY',0)|getattr(os,'O_NOFOLLOW',0))
                    try:
                        now=os.stat(path.name,dir_fd=root_fd,follow_symlinks=False)
                        if (not stat.S_ISREG(now.st_mode) or now.st_nlink!=1
                                or (now.st_dev,now.st_ino,now.st_size)!=(before.st_dev,before.st_ino,before.st_size)):
                            raise ValueError('asset_content_changed')
                        os.unlink(path.name,dir_fd=root_fd); os.fsync(root_fd)
                    finally:os.close(root_fd)
                self.files.remove_delete_pending_metadata(p,file_ref,expected_version,name=current['name'])
                self.files.finish_file_operation(p,file_ref,'delete',expected_version,
                    idempotency_key=idempotency_key,fingerprint=fingerprint,state='deleted')
            except (OSError,ValueError) as exc:
                with self._db() as db:
                    db.execute("UPDATE asset_delete_journal SET state='cleanup_pending',updated_at=?,failure_code='asset_cleanup_pending' WHERE asset_ref=?",
                               (_stamp(),current['asset_ref']))
                    db.execute("UPDATE asset_transaction SET state='delete_pending',failure_code='asset_cleanup_pending' WHERE asset_ref=?",
                               (current['asset_ref'],))
                try:self._budget_transition(p,current['asset_ref'],'cleanup_pending')
                except (ValueError,OSError):pass
                if str(exc) in ('request_cancelled','request_timeout'):raise
                raise ValueError('asset_delete_pending') from None
            with self._db() as db:
                db.execute("UPDATE asset_delete_journal SET state='deleted',updated_at=?,failure_code=NULL WHERE asset_ref=?",
                           (_stamp(),current['asset_ref']))
                db.execute("UPDATE asset_transaction SET state='deleted',failure_code=NULL WHERE asset_ref=?",
                           (current['asset_ref'],))
            budget_released=True
            try:self._budget_transition(p,current['asset_ref'],'release')
            except (ValueError,OSError):budget_released=False
            return {'file_ref':file_ref,'resource_id':current['asset_ref'],'state':'deleted',
                    'revision':expected_version,'budget_released':budget_released}

    def verify_deleted(self, resource_id):
        """Trusted maintenance verifier: only terminal intent plus absent paths proves deletion."""
        if not isinstance(resource_id,str) or not _TOKEN.fullmatch(resource_id):return False
        try:
            with self._db() as db:
                row=db.execute('SELECT * FROM asset_transaction WHERE asset_ref=?',(resource_id,)).fetchone()
                journal=db.execute('SELECT * FROM asset_delete_journal WHERE asset_ref=?',(resource_id,)).fetchone()
                if row is None:
                    if journal is not None:
                        return False
                    asset=None
                else:
                    if (journal is None or row['state'] not in
                            ('delete_pending','deleted','expired','cancelled')):
                        return False
                    if (journal['barrier_set']!=1 or journal['state'] not in
                            ('unlinking','cleanup_pending','deleted')):
                        return False
                    asset={'tenant':row['tenant'],'owner':row['owner'],'file_ref':row['file_ref'],
                           'expected_version':journal['expected_version'],
                           'names':self.files.file_operation_names(row['tenant'],row['owner'],row['file_ref'])}
                    asset['names'].add(row['name'])
            if asset is None:
                # The only supported missing transaction is a failed create
                # whose exact reservation and file identity were durably
                # recorded before FileStore creation. This closes the lost
                # create-reply gap without treating a caller-supplied ID as
                # proof that an existing asset may be discounted.
                with self._budget_db() as db:
                    allocation=db.execute("SELECT * FROM allocation WHERE resource_id=? "
                        "AND purpose='library-asset'",(resource_id,)).fetchone()
                if allocation is None or not allocation['file_info']:
                    return False
                info=json.loads(allocation['file_info'])
                if (not isinstance(info,dict) or info.get('asset_ref')!=resource_id
                        or info.get('termination')!='failed'
                        or (info.get('tenant'),info.get('owner'))!=(allocation['tenant'],allocation['owner'])
                        or not isinstance(info.get('file_ref'),str)
                        or not _FILE_ID.fullmatch(info['file_ref'])
                        or not self.files._safe_managed_name(info.get('name'))
                        or not isinstance(info.get('cleanup_key'),str)
                        or not isinstance(info.get('cleanup_fingerprint'),str)
                        or type(info.get('expected_version')) is not int
                        or info['expected_version']<1):
                    return False
                asset={'tenant':allocation['tenant'],'owner':allocation['owner'],
                       'file_ref':info['file_ref'],'expected_version':info['expected_version'],
                       'names':self.files.file_operation_names(allocation['tenant'],allocation['owner'],
                                                               info['file_ref'])}
                asset['names'].add(info['name'])
                operation=self.files.file_operation_state_for_owner(
                    asset['tenant'],asset['owner'],asset['file_ref'],'delete',asset['expected_version'],
                    operation_key=info['cleanup_key'],fingerprint=info['cleanup_fingerprint'])
                status=self.files.file_status_for_owner(asset['tenant'],asset['owner'],asset['file_ref'])
                if status is not None and operation!='deleted':
                    return False
                if operation is not None and not self.files.verify_terminal_file_operation_for_owner(
                        asset['tenant'],asset['owner'],asset['file_ref'],'delete',asset['expected_version'],
                        operation_key=info['cleanup_key'],fingerprint=info['cleanup_fingerprint']):
                    return False
            if not asset['names'] or any(not self.files._safe_managed_name(name) for name in asset['names']):
                return False
            if any(self.files._path_exists_no_follow(asset['file_ref'],name) for name in asset['names']):
                return False
            return self.files.verify_delete_barrier(asset['tenant'],asset['owner'],asset['file_ref'],
                                                    asset['expected_version'])
        except (OSError,ValueError,sqlite3.Error):
            return False

    def write_generated_file(self, name, data, principal, *, folder_id=None, cancel_event=None, deadline=None, idempotency_key=None):
        """Internal constructor-injected writer for validated committed datasets.

        Not an invoke action or payload flag. Dataset export has already checked
        committed state, owner and expiry. This path still stages and verifies
        every byte and uses the same CAS publication and budget transaction.
        """
        require_principal(principal)
        from .export_stream import ReplayableExport
        streaming=isinstance(data,ReplayableExport)
        if streaming:
            size=data.size_bytes;content_hash=data.content_sha256
        elif isinstance(data,bytes):
            size=len(data);content_hash=hashlib.sha256(data).hexdigest()
        else:raise ValueError("invalid_asset_request")
        if not 1 <= size <= MAX_ASSET_BYTES:raise ValueError("invalid_asset_request")
        begun = None
        try:
            begun = self.invoke({"action":"begin", "name":name,"folder_id":folder_id,
                "content_type":"text/csv" if name.lower().endswith(".csv") else "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                "size_bytes":size, "content_sha256":content_hash,
                "idempotency_key":idempotency_key or "dataset-export-" + secrets.token_hex(16)}, principal,
                cancel_event=cancel_event, deadline=deadline)
            if begun['state']=='committed':
                return {"file_id":begun["file_ref"], "name":name,
                        "file_ref":begun["file_ref"], "file_version":begun["file_version"],
                        "size_bytes":begun["size_bytes"], "content_sha256":begun["content_sha256"]}
            uploaded = begun
            if begun['state']=='uploading':
                if streaming:
                    service=self
                    class AssetSink:
                        position=0
                        pending=bytearray()
                        offset=begun['received_bytes']
                        def write(target,raw):
                            nonlocal uploaded
                            service._check(cancel_event,deadline)
                            skip=max(0,min(len(raw),begun['received_bytes']-target.position))
                            target.position+=len(raw)
                            view=memoryview(raw)[skip:]
                            while view:
                                take=min(MAX_CHUNK_BYTES-len(target.pending),len(view))
                                target.pending.extend(view[:take]);view=view[take:]
                                if len(target.pending)==MAX_CHUNK_BYTES:target.flush_chunk()
                            return len(raw)
                        def flush_chunk(target):
                            nonlocal uploaded
                            if not target.pending:return
                            uploaded=service.invoke({"action":"append","asset_ref":begun['asset_ref'],
                                "offset":target.offset,"content_base64":base64.b64encode(target.pending).decode('ascii')},
                                principal,cancel_event=cancel_event,deadline=deadline)
                            target.offset+=len(target.pending);target.pending.clear()
                    sink=AssetSink();data.write_to(sink);sink.flush_chunk()
                else:
                    for offset in range(begun['received_bytes'], size, MAX_CHUNK_BYTES):
                        uploaded = self.invoke({"action":"append", "asset_ref":begun["asset_ref"],
                            "offset":offset, "content_base64":base64.b64encode(data[offset:offset+MAX_CHUNK_BYTES]).decode("ascii")},
                            principal, cancel_event=cancel_event, deadline=deadline)
                sealed = self.invoke({"action":"seal", "asset_ref":begun["asset_ref"],
                    "expected_version":uploaded["version"]}, principal,
                    cancel_event=cancel_event, deadline=deadline)
            elif begun['state'] in ('sealed','committing'):
                sealed=begun
            else:raise ValueError('asset_not_uploading')
            with self.datasets._db(cancel_event, deadline, check_after_yield=False):
                receipt = self._commit_locked({"action":"commit", "asset_ref":begun["asset_ref"],
                    "expected_version":sealed["version"], "preview_digest":sealed["preview_digest"]},
                    principal, cancel_event, deadline, require_user=False)
            return {"file_id":receipt["file_ref"], "name":name,
                    "file_ref":receipt["file_ref"], "file_version":receipt["file_version"],
                    "size_bytes":receipt["size_bytes"], "content_sha256":receipt["content_sha256"]}
        except BaseException as failure:
            retry_safe=False
            if begun is None and idempotency_key is not None:
                try:
                    with self._db() as db:
                        prior=db.execute('SELECT asset_ref FROM asset_transaction WHERE tenant=? AND owner=? AND idempotency_key=?',
                                         (principal.tenant_id,principal.account_id,idempotency_key)).fetchone()
                    if prior is None:retry_safe=True
                    else:begun={'asset_ref':prior['asset_ref']}
                except Exception:pass  # Unknown publication must keep its key.
            if begun is not None:
                try:
                    # Cancel reconciles an already durable save and never deletes
                    # an older successful asset. Cleanup owns only this new ref.
                    result = self._cancel({"action":"cancel", "asset_ref":begun["asset_ref"]}, principal, None, None)
                    if result["state"] == "committed":
                        return {"file_id":result["file_ref"], "name":name,
                                "file_ref":result["file_ref"], "file_version":result["file_version"],
                                "size_bytes":result["size_bytes"], "content_sha256":result["content_sha256"]}
                    retry_safe=result['state'] in ('cancelled','expired')
                except Exception:
                    # Failed cleanup stays conservatively charged in its journal.
                    pass
            if isinstance(failure,Exception):failure.export_retry_safe=retry_safe
            raise

    def invoke_managed(self, payload, principal, *, cancel_event=None, deadline=None):
        """Declared peer API. Origin is always read from the live trusted SDK."""
        p=require_principal(principal)
        origin=self.files.catalog._source_origin(p)
        if origin is None:raise PermissionError('trusted_peer_required')
        if type(payload) is not dict:raise ValueError('invalid_asset_request')
        self._check(cancel_event,deadline)
        self._active_owner(p)
        action=payload.get('action')
        if action=='source_folder_create':
            if set(payload)-{'action','name','parent_id','idempotency_key'} or not {'name','idempotency_key'}.issubset(payload) or not isinstance(payload['idempotency_key'],str) or not _IDEMPOTENCY.fullmatch(payload['idempotency_key']):
                raise ValueError('invalid_asset_request')
            return self.files.catalog.source_folder_create(p,payload['name'],payload.get('parent_id'),payload['idempotency_key'])
        if action in ('source_protect','source_delete'):
            allowed={'action','object_kind','object_ref','protection_revision'}
            if action=='source_delete':allowed|={'expected_version','idempotency_key'}
            if set(payload)-allowed or not {'object_kind','object_ref'}.issubset(payload):raise ValueError('invalid_asset_request')
            kind=payload['object_kind'];key=payload['object_ref'];revision=payload.get('protection_revision')
            if revision is not None and (type(revision) is not int or revision<1):raise ValueError('invalid_asset_request')
            if action=='source_delete' and revision is None:raise ValueError('protection_revision_required')
            if kind=='folder':
                if 'expected_version' in payload:raise ValueError('invalid_asset_request')
                if action=='source_delete':
                    return self.files.catalog.source_folder_delete(p,key,revision,payload.get('idempotency_key'))
                return self.files.catalog.source_folder_check(p,key,revision)
            if kind!='file':raise ValueError('invalid_asset_request')
            with self.files.catalog._lock:
                policy=self.files.catalog._protection()._policy('file',key,p.tenant_id,p.account_id)
                if not policy or any(policy[k]!=origin[k] for k in ('registration_id','installation_scope')):
                    raise PermissionError('source_delete_required')
                if revision not in (None,policy['revision']):raise ValueError('protection_revision_changed')
            if action=='source_protect':
                with self._db() as db:
                    row=self._file_ref_row(db,key,p)
                    if row is None or not row['source_origin']:raise PermissionError('source_object_required')
                    self._require_row_origin(row,p)
                return self.files.catalog.get_file(p,key)
            uploads=getattr(self,'_managed_uploads',None)
            if uploads is not None and uploads.owns_file(key,p):
                return uploads.delete(p,file_ref=key,expected_version=payload.get('expected_version'),
                    idempotency_key=payload.get('idempotency_key'),cancel_event=cancel_event,deadline=deadline)
            return self.delete_committed_file(key,p,expected_version=payload.get('expected_version'),
                idempotency_key=payload.get('idempotency_key'),cancel_event=cancel_event,deadline=deadline)
        if not isinstance(action,str) or not action.startswith('source_asset_'):raise ValueError('unsupported_asset_action')
        request={**payload,'action':action[len('source_asset_'):]}
        if request['action']=='begin':
            if request.pop('delete_control',None)!='source':raise ValueError('invalid_asset_request')
            self._validate_begin(request, source=True)
            return self._begin(request,p,cancel_event,deadline,_origin=origin)
        if request['action'] not in ('append','seal','status','commit','cancel'):raise ValueError('unsupported_asset_action')
        with self._db() as db:
            row=self._owned(db,request.get('asset_ref'),p)
            if not row['source_origin']:raise PermissionError('source_object_required')
        if request['action']=='commit':
            with self.datasets._db(cancel_event,deadline,check_after_yield=False):
                return self._commit_locked(request,p,cancel_event,deadline,require_user=False)
        return self.invoke(request,p,cancel_event=cancel_event,deadline=deadline)

    def invoke(self, payload, principal, *, cancel_event=None, deadline=None):
        require_principal(principal)
        self._active_owner(principal)
        if not isinstance(payload, dict):
            raise ValueError("invalid_asset_request")
        self._check(cancel_event, deadline)
        action = payload.get("action")
        self._maintain(principal, cancel_event, deadline)
        if action == "begin":
            self._validate_begin(payload)
            return self._begin(payload, principal, cancel_event, deadline)
        if action == "append":
            return self._append(payload, principal, cancel_event, deadline)
        if action == "seal":
            return self._seal(payload, principal, cancel_event, deadline)
        if action == "commit":
            return self._commit(payload, principal, cancel_event, deadline)
        if action == "status":
            if set(payload) != {"action", "asset_ref"}:
                raise ValueError("invalid_asset_request")
            return self._status_action(payload, principal, cancel_event, deadline)
        if action == "read":
            return self._read(payload, principal, cancel_event, deadline)
        if action == "cancel":
            return self._cancel(payload, principal, cancel_event, deadline)
        raise ValueError("unsupported_asset_action")
