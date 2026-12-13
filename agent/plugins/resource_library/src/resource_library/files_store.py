"""Trusted internal lifecycle facade for the plugin's own managed store.

This stage parallels the legacy provider pending unified cutover. It does not
export upload/delete actions to callers. Principal replaces legacy tenant/owner
arguments; the host supplies files_dir once, never through an invoke payload.
"""
from contextlib import closing, nullcontext
from datetime import datetime, timezone
from pathlib import Path
from threading import RLock
import hashlib
import json
import os
import re
import sqlite3
import stat
from dsh_plugin_runtime.host import require_principal
from .catalog import CatalogError, ResourceCatalog
from .file_lifecycle import FileLifecycle, intake_expired, intake_reserved_bytes, utc


class _LifecycleEngine(FileLifecycle):
    def __init__(self, db_path):
        self.db_path=db_path
        self._init_lifecycle()

    @staticmethod
    def _row(row):
        result=dict(row)
        result['shared']=bool(result.get('shared'))
        result['favorite']=bool(result.get('favorite'))
        return result


class FilesStore:
    _SAFE_FILE_ID = re.compile(r'[A-Za-z0-9_-]{1,100}\Z')
    _SAFE_HASH = re.compile(r'[0-9a-f]{64}\Z')

    def __init__(self, db_path, files_dir):
        self.catalog=ResourceCatalog(db_path)
        self.db_path=self.catalog.db_path
        self._files_dir_input=Path(files_dir)
        self.files_dir=self._files_dir_input.resolve()
        self._lock=RLock()
        self._engine=_LifecycleEngine(self.db_path)
        with self._engine._lifecycle_db() as db:
            db.execute('''CREATE TABLE IF NOT EXISTS file_access_operation(
                operation_id TEXT PRIMARY KEY, file_id TEXT NOT NULL,
                tenant TEXT NOT NULL, owner_account_id TEXT NOT NULL,
                operation TEXT NOT NULL, idempotency_key TEXT NOT NULL,
                fingerprint TEXT NOT NULL, expected_version INTEGER NOT NULL,
                old_name TEXT NOT NULL, new_name TEXT, size_bytes INTEGER NOT NULL,
                content_hash TEXT, state TEXT NOT NULL,
                created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
                UNIQUE(tenant,owner_account_id,idempotency_key))''')
            db.execute('''CREATE TABLE IF NOT EXISTS file_access_barrier(
                file_id TEXT PRIMARY KEY, operation_id TEXT NOT NULL UNIQUE,
                tenant TEXT NOT NULL, owner_account_id TEXT NOT NULL)''')

    def close(self):
        self.catalog.close()

    def define(self, principal, name, type, size='', source='', size_bytes=0, *, file_id=None,
               folder_id=None):
        p=require_principal(principal)
        with self._lock:
            # Internal managed writers persist this ID before allocation so a
            # crash cannot leave an unlocatable metadata record. Public invoke
            # deliberately offers no file registration or caller-selected ID.
            row=self.catalog.register_file(p,name,file_id=file_id,folder_id=folder_id,type=type,
                                           size=size,source=source,size_bytes=size_bytes)
            # Original FileStore considers a newly defined file recently used.
            return self.catalog.touch_file(p,row['id'])

    def _owned(self, principal, fid):
        return self.catalog.get_file(require_principal(principal),fid)

    def _life(self, method, principal, fid, *args):
        with self._lock:
            self._owned(principal,fid)
            return getattr(self._engine,method)(fid,*args)

    def file_status(self, principal, fid):
        return self._life('file_status',principal,fid)

    def file_status_for_owner(self, tenant, owner, fid):
        """Internal exact-owner lookup for fixed provider maintenance."""
        if (not isinstance(tenant,str) or not tenant or not isinstance(owner,str) or not owner
                or not isinstance(fid,str) or not self._SAFE_FILE_ID.fullmatch(fid)):
            return None
        with self._lock,self._engine._lifecycle_read_db() as db:
            row=db.execute('SELECT 1 FROM file WHERE id=? AND tenant=? AND owner_account_id=?',
                           (fid,tenant,owner)).fetchone()
            return self._engine._file_status_in_snapshot(db,fid,datetime.now(timezone.utc)) if row else None

    def office_retention_for_owner(self, tenant, owner, fid, now, *, apply=False):
        """Fixed-maintenance decision using current office metadata, never caller identity."""
        from datetime import timedelta
        from .file_lifecycle import utc
        with self._lock,self._engine._lifecycle_db() as db:
            row=db.execute("SELECT f.*,l.* FROM file f JOIN file_lifecycle l ON l.file_id=f.id WHERE f.id=? AND f.tenant=? AND f.owner_account_id=?",
                           (fid,tenant,owner)).fetchone()
            if row is None or row['policy']!='office' or row['lifecycle'] not in ('temporary','trashed'):
                return None
            from .source_protection import SourceProtection
            if SourceProtection(db)._policy('file',fid,tenant,owner):
                return None
            pending=db.execute("SELECT 1 FROM file_access_barrier b JOIN file_access_operation o ON o.operation_id=b.operation_id WHERE b.file_id=? AND o.state='pending'",(fid,)).fetchone()
            if pending or row['protected'] or row['shared'] or row['favorite'] or row['folder_id'] or (row['lease_until'] and row['lease_until']>utc(now)):
                return None
            newer=db.execute("SELECT COUNT(*) FROM file_lifecycle l JOIN file f ON f.id=l.file_id WHERE l.artifact_id=? AND f.tenant=? AND f.owner_account_id=? AND l.lifecycle IN ('temporary','trashed') AND l.version>?",
                             (row['artifact_id'],tenant,owner,row['version'])).fetchone()[0]
            if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='office_lineage'").fetchone():
                group=db.execute('SELECT * FROM office_lineage WHERE file_ref=? AND tenant=? AND owner=?',
                    (fid,tenant,owner)).fetchone()
                if group:
                    newer=db.execute('''SELECT COUNT(*) FROM office_lineage v
                        JOIN file_lifecycle l ON l.file_id=v.file_ref
                        JOIN office_operation o ON o.id=v.office_ref
                        WHERE v.tenant=? AND v.owner=? AND v.artifact_ref=?
                        AND v.artifact_version>? AND o.state='complete'
                        AND l.lifecycle IN ('temporary','trashed')''',
                        (tenant,owner,group['artifact_ref'],group['artifact_version'])).fetchone()[0]
            if newer>=3 or (row['lifecycle']=='trashed' and row['trashed_at'] and row['trashed_at']<=utc(now-timedelta(days=7))):
                return 'expired'
            if row['lifecycle']=='temporary' and row['used_at']<=utc(now-timedelta(days=15)):
                if apply:db.execute("UPDATE file_lifecycle SET lifecycle='trashed',trashed_at=? WHERE file_id=?",(utc(now),fid))
                return 'trashed'
            return None

    def define_upload_placeholder(self, principal, fid, name, content_type, folder_id, *,
                                  expected_size, content_hash, operation_key, fingerprint):
        """Atomically create a hidden upload placeholder and its read barrier."""
        p=require_principal(principal)
        if (not isinstance(fid,str) or not self._SAFE_FILE_ID.fullmatch(fid)
                or not self._safe_managed_name(name)
                or not isinstance(content_type,str) or not content_type or len(content_type)>100
                or type(expected_size) is not int or expected_size<0
                or not isinstance(content_hash,str) or not self._SAFE_HASH.fullmatch(content_hash)
                or not isinstance(operation_key,str) or not operation_key or len(operation_key)>240
                or not isinstance(fingerprint,str) or not fingerprint or len(fingerprint)>256):
            raise ValueError('upload_recovery_conflict')
        with self._lock,self._engine._lifecycle_db() as db:
            if folder_id is not None and db.execute(
                    'SELECT 1 FROM folder WHERE id=? AND tenant=? AND owner_account_id=?',
                    (folder_id,p.tenant_id,p.account_id)).fetchone() is None:
                raise CatalogError(404,'folder_not_found')
            current=db.execute('SELECT * FROM file WHERE id=?',(fid,)).fetchone()
            operation=db.execute('SELECT * FROM file_access_operation WHERE tenant=? AND owner_account_id=? AND idempotency_key=?',
                                 (p.tenant_id,p.account_id,operation_key)).fetchone()
            if current is None:
                if operation is not None:
                    raise ValueError('upload_recovery_conflict')
                stamp=utc()
                db.execute('''INSERT INTO file(id,name,tenant,owner_account_id,folder_id,created_at,
                    type,size,size_bytes,source,content_hash) VALUES(?,?,?,?,?,?,?,?,?,?,NULL)''',
                    (fid,name,p.tenant_id,p.account_id,folder_id,stamp,content_type,'…',0,
                     'public_service:library_uploads'))
                from .source_protection import SourceProtection
                SourceProtection(db).inherit('file',fid,folder_id,p.tenant_id,p.account_id)
                db.execute('''INSERT INTO file_lifecycle(file_id,lifecycle,artifact_id,conversation_id,
                    version,used_at) VALUES(?,'temporary',?,'',1,?)''',(fid,fid,stamp))
                operation_id=os.urandom(16).hex()
                db.execute('''INSERT INTO file_access_operation(operation_id,file_id,tenant,owner_account_id,
                    operation,idempotency_key,fingerprint,expected_version,old_name,new_name,size_bytes,
                    content_hash,state,created_at,updated_at)
                    VALUES(?,?,?,?,'publish',?,?,1,?,NULL,?,?,'pending',?,?)''',
                    (operation_id,fid,p.tenant_id,p.account_id,operation_key,fingerprint,name,
                     expected_size,content_hash,stamp,stamp))
                db.execute('''INSERT INTO file_access_barrier(file_id,operation_id,tenant,owner_account_id)
                    VALUES(?,?,?,?)''',(fid,operation_id,p.tenant_id,p.account_id))
            else:
                life=db.execute('SELECT * FROM file_lifecycle WHERE file_id=?',(fid,)).fetchone()
                barrier=db.execute('SELECT * FROM file_access_barrier WHERE file_id=?',(fid,)).fetchone()
                if (current['tenant']!=p.tenant_id or current['owner_account_id']!=p.account_id
                        or current['name']!=name or current['type']!=content_type
                        or current['folder_id']!=folder_id or current['source']!='public_service:library_uploads'
                        or current['size']!='…' or current['size_bytes']!=0 or current['content_hash'] is not None
                        or life is None or life['lifecycle']!='temporary' or life['version']!=1
                        or operation is None or operation['file_id']!=fid or operation['operation']!='publish'
                        or operation['fingerprint']!=fingerprint or operation['expected_version']!=1
                        or operation['old_name']!=name or operation['size_bytes']!=expected_size
                        or operation['content_hash']!=content_hash or operation['state']!='pending'
                        or barrier is None or barrier['operation_id']!=operation['operation_id']):
                    raise ValueError('upload_recovery_conflict')
        return self.file_status(p,fid)

    def find_by_hash(self, principal, content_hash, size_bytes):
        """Return only same-owner byte candidates; callers still verify bytes/readability."""
        p=require_principal(principal)
        if (not isinstance(content_hash,str) or not self._SAFE_HASH.fullmatch(content_hash)
                or type(size_bytes) is not int or size_bytes < 0):
            raise ValueError('invalid_file_hash')
        with self.catalog._lock:
            rows=self.catalog._conn.execute('''SELECT * FROM file WHERE tenant=?
                AND owner_account_id=? AND content_hash=? AND size_bytes=?
                ORDER BY created_at,id''',
                (p.tenant_id,p.account_id,content_hash,size_bytes)).fetchall()
            return [dict(row) for row in rows]

    def lifecycle(self, principal, fid):
        return self._life('lifecycle',principal,fid)

    def file_versions(self, principal, fid):
        return self._life('file_versions',principal,fid)

    def get(self, principal, fid):
        state=self.file_status(principal,fid)
        return None if state['lifecycle'] in ('trashed','expired') else self._owned(principal,fid)

    def mark_temporary(self, principal, fid, conversation_id, parent_id=None):
        with self._lock:
            self._owned(principal,fid)
            # The original engine ignores foreign parent IDs; retain this group
            # isolation without disclosing whether a foreign object exists.
            return self._engine.mark_temporary(fid,conversation_id,parent_id)

    def mark_intake_temporary(self, principal, fid, days):
        return self._life('mark_intake_temporary',principal,fid,days)

    def publish_excel_temporary(self, principal, fid, days, expected_version, expires_at):
        p=require_principal(principal)
        self._owned(p,fid)
        return self._engine.publish_excel_temporary(fid,days,expected_version,expires_at)

    def set_published_lifecycle(self, principal, fid, expected_version, lifecycle, *, expires_at=None):
        p=require_principal(principal)
        self._owned(p,fid)
        return self._engine.set_published_lifecycle(fid,expected_version,lifecycle,expires_at=expires_at)

    def save_file(self, principal, fid):
        return self._life('save_file',principal,fid)

    def save_source_file(self, principal, fid):
        p=require_principal(principal)
        def bind(db):
            from .source_protection import SourceProtection
            origin=self.catalog._source_origin(p)
            if origin is None:raise PermissionError('trusted_peer_required')
            SourceProtection(db).bind_tree('file',fid,p.tenant_id,p.account_id,origin)
        with self._lock:
            self._owned(p,fid)
            return self._engine.save_file(fid,_before_save=bind)

    def restore_file(self, principal, fid, expected_version=None):
        if expected_version is None:return self._life('restore_file',principal,fid)
        return self._life('restore_file',principal,fid,expected_version)

    def protect_file(self, principal, fid):
        return self._life('protect_file',principal,fid)

    def access_file(self, principal, fid):
        return self._life('access_file',principal,fid)

    def get_folder(self, principal, fid):
        return self.catalog.get_folder(principal,fid)

    def set_file_folder(self, principal, fid, folder_id):
        return self.catalog.move_file(principal,fid,folder_id)

    def update_size(self, principal, fid, size, size_bytes, content_hash=None):
        return self.catalog.update_file(principal,fid,size=size,size_bytes=size_bytes,content_hash=content_hash)

    def delete(self, principal, fid):
        """Internal metadata rollback only; byte transaction owns unlink/lease release."""
        with self._lock:
            self._owned(principal,fid)
            with self._engine._lifecycle_db() as db:
                from .source_protection import SourceProtection
                p=require_principal(principal)
                SourceProtection(db).authorize_delete('file',fid,p.tenant_id,p.account_id,
                    self.catalog._source_origin(p))
                db.execute('DELETE FROM file_lifecycle WHERE file_id=?',(fid,))
                db.execute('DELETE FROM file WHERE id=?',(fid,))
        return True

    def mark_delete_pending(self, principal, fid, expected_version, *, name, size_bytes, content_hash):
        """Persist an irreversible read barrier before a managed byte unlink."""
        p=require_principal(principal)
        if (type(expected_version) is not int or expected_version < 1
                or not self._safe_managed_name(name)
                or type(size_bytes) is not int or size_bytes < 0
                or not isinstance(content_hash,str)):
            raise ValueError('file_version_changed')
        with self._lock:
            record=self._owned(p,fid)
            if (record.get('name') != name or record.get('size_bytes') != size_bytes
                    or record.get('content_hash') != content_hash
                    or record.get('source') != 'public_service:library_assets'):
                raise ValueError('file_changed')
            with self._engine._lifecycle_db() as db:
                current=db.execute('SELECT * FROM file WHERE id=? AND tenant=? AND owner_account_id=?',
                                   (fid,p.tenant_id,p.account_id)).fetchone()
                life=db.execute('SELECT * FROM file_lifecycle WHERE file_id=?',(fid,)).fetchone()
                if current is None or life is None:
                    raise ValueError('file_not_found')
                if (current['name'] != name or current['size_bytes'] != size_bytes
                        or current['content_hash'] != content_hash
                        or current['source'] != 'public_service:library_assets'):
                    raise ValueError('file_changed')
                if life['version'] != expected_version:
                    raise ValueError('file_version_changed')
                if life['lifecycle'] not in ('saved','expired'):
                    raise ValueError('file_not_available')
                from .source_protection import SourceProtection
                SourceProtection(db).authorize_delete('file',fid,p.tenant_id,p.account_id,
                    self.catalog._source_origin(p))
                # `expired` is an existing terminal lifecycle state: readers,
                # sources, restore and cleanup all reject it. Keep size_bytes
                # intact until the byte owner proves physical deletion.
                db.execute("UPDATE file_lifecycle SET lifecycle='expired',trashed_at=NULL,expires_at=NULL,used_at=? WHERE file_id=?",
                           (utc(),fid))
        return self.file_status(p,fid)

    def begin_file_operation(self, principal, fid, operation, expected_version, *, old_name,
                             new_name=None, size_bytes, content_hash, idempotency_key,
                             fingerprint):
        """Durably install the source/read barrier before publish, save or unlink."""
        p=require_principal(principal)
        return self.begin_file_operation_for_owner(p.tenant_id,p.account_id,fid,operation,
            expected_version,old_name=old_name,new_name=new_name,size_bytes=size_bytes,
            content_hash=content_hash,idempotency_key=idempotency_key,fingerprint=fingerprint,
            _principal=p)

    def migrated_upload_for_owner(self, tenant, owner, fid, *, catalog_db=None):
        """Internal proof from the completed offline import and its original ledger.

        A legacy label or resource prefix alone is never deletion authority. This
        also works after metadata removal, so terminal cleanup can release exactly
        the already adopted allocation without creating a replacement reservation.
        """
        if not isinstance(fid, str) or not self._SAFE_FILE_ID.fullmatch(fid):
            return None
        root = getattr(self, '_asset_journal_root', None)
        if not isinstance(root, Path):
            return None
        upload_path = root.parent / 'managed-uploads' / 'index.sqlite'
        budget_path = root / 'budget.sqlite'
        for path in (upload_path, budget_path):
            if (not path.is_file() or path.is_symlink() or path.parent.is_symlink()
                    or root.parent.is_symlink() or path.resolve() != path):
                return None
        with closing(sqlite3.connect(upload_path.as_uri() + '?mode=ro', uri=True)) as db:
            db.row_factory = sqlite3.Row
            row = db.execute('SELECT * FROM upload_transaction WHERE file_ref=? AND tenant=? AND owner=?',
                             (fid, tenant, owner)).fetchone()
        if row is None:
            return None
        row = dict(row)
        ref = hashlib.sha256(('legacy-upload:' + fid).encode()).hexdigest()[:32]
        digest = row['fingerprint']
        if (row['upload_ref'] != ref or row['resource_id'] != 'upload-' + ref
                or row['idempotency_key'] != 'legacy-' + fid
                or not isinstance(digest, str) or not self._SAFE_HASH.fullmatch(digest)):
            return None
        with (nullcontext(catalog_db) if catalog_db is not None else self._engine._lifecycle_read_db()) as db:
            if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='migration_import'").fetchone():
                return None
            if not db.execute("SELECT 1 FROM migration_import WHERE manifest_sha256=? AND state='ready'",
                              (digest,)).fetchone():
                return None
        with closing(sqlite3.connect(budget_path.as_uri() + '?mode=ro', uri=True)) as db:
            db.row_factory = sqlite3.Row
            if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='migration_allocation'").fetchone():
                return None
            original = db.execute('SELECT * FROM migration_allocation WHERE resource_id=? AND manifest_sha256=?',
                                  (row['resource_id'], digest)).fetchone()
            current = db.execute("SELECT * FROM allocation WHERE resource_id=? AND tenant=? AND owner=? AND purpose='library-upload'",
                                 (row['resource_id'], tenant, owner)).fetchone()
        if original is None or current is None:
            return None
        try:
            before, after = json.loads(original['receipt']), json.loads(current['receipt'])
        except (ValueError, TypeError):
            return None
        # Imported accounting preserves the old catalog size. Some office
        # outputs recorded zero there while their frozen byte proof is nonempty.
        # Release exactly that original allocation; never resize or replace it.
        original_size = before.get('size_bytes') if isinstance(before, dict) else None
        if type(original_size) is not int or original_size not in (0, row['expected_size']):
            return None
        for receipt in (before, after):
            if (not isinstance(receipt, dict) or receipt.get('provider_id') != 'resource-library'
                    or receipt.get('resource_id') != row['resource_id']
                    or receipt.get('purpose') != 'library-upload'
                    or receipt.get('size_bytes') != original_size or receipt.get('count') != 1
                    or not isinstance(receipt.get('reservation_id'), str) or not receipt['reservation_id']
                    or type(receipt.get('revision')) is not int or receipt['revision'] < 1):
                return None
        if (before.get('state') not in ('committed', 'reserved', 'cleanup_pending')
                or after.get('state') not in ('committed', 'reserved', 'cleanup_pending', 'released')
                or before['reservation_id'] != after['reservation_id']
                or after['revision'] < before['revision']):
            return None
        return row

    @staticmethod
    def _matches_migrated_metadata(record, imported):
        # Older office outputs omitted these catalog fields. Only the completed
        # import and its original reservation may supply them; conflicts stay fatal.
        return bool(imported and record['size_bytes'] in (None, 0, imported['expected_size'])
                    and record['content_hash'] in (None, '', imported['expected_sha256']))

    def verified_read_metadata(self, record):
        if record['source'] in ('public_service:library_assets', 'public_service:library_uploads'):
            return record
        if record.get('size_bytes') and record.get('content_hash'):
            return record
        imported = self.migrated_upload_for_owner(record['tenant'], record['owner_account_id'], record['id'])
        if not self._matches_migrated_metadata(record, imported):
            return record
        return {**record, 'size_bytes': imported['expected_size'], 'content_hash': imported['expected_sha256']}

    def _unpublished_asset_cleanup(self, db, tenant, owner, fid, name, life, asset_ref):
        """Verify an exact never-published rollback against the durable journal.

        This private maintenance hint is not authority by itself. A saved or
        uncertain committing file can never use this exception.
        """
        if asset_ref is None:return False
        if not isinstance(asset_ref,str) or not re.fullmatch(r'[0-9a-f]{32}',asset_ref):return False
        if life is None or life['lifecycle'] not in ('temporary','trashed'):return False
        import sqlite3, json
        from contextlib import closing
        root=getattr(self,'_asset_journal_root',None)
        if not isinstance(root,Path) or root.is_symlink():return False
        path=root/'index.sqlite'
        if path.is_file() and not path.is_symlink():
            with closing(sqlite3.connect(path.resolve().as_uri()+'?mode=ro',uri=True)) as journal:
                journal.row_factory=sqlite3.Row
                row=journal.execute('SELECT * FROM asset_transaction WHERE asset_ref=? AND file_ref=? AND tenant=? AND owner=?',
                                    (asset_ref,fid,tenant,owner)).fetchone()
            if row is not None:
                return (row['file_version'] is None and row['name']==name and row['state'] in
                        ('uploading','sealed','cleanup_pending','cancelled','expired'))
        # The pre-begin reservation is a second durable exact target when the
        # metadata-create reply was lost before asset_transaction was inserted.
        path=root/'budget.sqlite'
        if not path.is_file() or path.is_symlink():return False
        with closing(sqlite3.connect(path.resolve().as_uri()+'?mode=ro',uri=True)) as journal:
            journal.row_factory=sqlite3.Row
            row=journal.execute("SELECT file_info FROM allocation WHERE resource_id=? AND tenant=? AND owner=? AND purpose='library-asset'",(asset_ref,tenant,owner)).fetchone()
        info=json.loads(row['file_info']) if row and row['file_info'] else {}
        return all(info.get(k)==v for k,v in {'asset_ref':asset_ref,'file_ref':fid,'name':name,
                    'tenant':tenant,'owner':owner,'termination':'failed'}.items())

    def begin_file_operation_for_owner(self, tenant, owner, fid, operation, expected_version, *,
                                       old_name, new_name=None, size_bytes, content_hash,
                                       idempotency_key, fingerprint, _principal=None, _unpublished_asset_ref=None):
        """Internal persisted-owner entry used only by fixed provider maintenance."""
        if (not isinstance(tenant,str) or not tenant or not isinstance(owner,str) or not owner
                or operation not in ('rename','delete','publish','save','restore')
                or type(expected_version) is not int or expected_version<1
                or not self._safe_managed_name(old_name)
                or (operation=='rename' and (not self._safe_managed_name(new_name) or new_name==old_name))
                or (operation!='rename' and new_name is not None)
                or type(size_bytes) is not int or size_bytes<0
                or (content_hash is not None and (not isinstance(content_hash,str)
                    or not self._SAFE_HASH.fullmatch(content_hash)))
                or not isinstance(idempotency_key,str) or not idempotency_key or len(idempotency_key)>240
                or not isinstance(fingerprint,str) or not fingerprint or len(fingerprint)>256
                or not isinstance(fid,str) or not self._SAFE_FILE_ID.fullmatch(fid)):
            raise ValueError('file_operation_invalid')
        with self._lock, self._engine._lifecycle_db() as db:
            prior=db.execute('SELECT * FROM file_access_operation WHERE tenant=? AND owner_account_id=? AND idempotency_key=?',
                             (tenant,owner,idempotency_key)).fetchone()
            if prior is not None:
                if (prior['file_id']!=fid or prior['operation']!=operation
                        or prior['fingerprint']!=fingerprint or prior['expected_version']!=expected_version
                        or prior['old_name']!=old_name or prior['new_name']!=new_name
                        or prior['size_bytes']!=size_bytes or prior['content_hash']!=content_hash):
                    raise ValueError('idempotency_conflict')
                return {**dict(prior),'replayed':True}

            current_barrier=db.execute('''SELECT o.state FROM file_access_barrier b
                JOIN file_access_operation o ON o.operation_id=b.operation_id
                WHERE b.file_id=? AND b.tenant=? AND b.owner_account_id=?''',
                (fid,tenant,owner)).fetchone()
            if current_barrier is not None:
                if current_barrier['state']=='deleted':raise ValueError('file_not_found')
                if current_barrier['state']=='pending':raise ValueError('file_operation_pending')

            row=db.execute('SELECT * FROM file WHERE id=? AND tenant=? AND owner_account_id=?',
                           (fid,tenant,owner)).fetchone()
            life=db.execute('SELECT * FROM file_lifecycle WHERE file_id=?',(fid,)).fetchone()
            if row is None:raise ValueError('file_not_found')
            life_version=life['version'] if life is not None else 1
            life_state=life['lifecycle'] if life is not None else 'saved'
            if life_version!=expected_version or row['name']!=old_name:
                raise ValueError('file_version_changed')
            if operation=='publish':
                if (row['source']!='public_service:library_uploads' or row['size']!='…'
                        or row['size_bytes']!=0 or row['content_hash'] is not None
                        or life_state!='temporary'):
                    raise ValueError('file_version_changed')
            elif operation in ('save','restore'):
                expected_life='temporary' if operation=='save' else 'trashed'
                if (row['source']!='public_service:library_uploads' or row['size']=='…'
                        or row['size_bytes']!=size_bytes or row['content_hash']!=content_hash
                        or life_state!=expected_life or life_version!=expected_version):
                    raise ValueError('file_version_changed')
                if life is not None and intake_expired(dict(life)):
                    raise ValueError('file_not_available')
            elif operation=='delete':
                migrated = (self.migrated_upload_for_owner(tenant, owner, fid, catalog_db=db)
                            if row['source'] not in ('public_service:library_assets','public_service:library_uploads')
                            else None)
                if ((row['source'] not in ('public_service:library_assets','public_service:library_uploads')
                        and (migrated is None or migrated['expected_size'] != size_bytes
                             or migrated['expected_sha256'] != content_hash))
                        or row['name']!=old_name
                        or (not self._matches_migrated_metadata(row, migrated)
                            and (row['size_bytes']!=size_bytes
                                 or (content_hash is not None and row['content_hash']!=content_hash)))
                        or life_state not in ('saved','temporary','trashed','expired')):
                    raise ValueError('file_version_changed')
            elif (row['size']=='…' or row['size_bytes']!=size_bytes
                    or (content_hash is not None and row['content_hash']!=content_hash)
                    or life_state!='saved'):
                raise ValueError('file_version_changed')

            if operation=='delete':
                from .source_protection import SourceProtection
                origin=None
                if _principal is not None:
                    p=require_principal(_principal)
                    if (p.tenant_id,p.account_id)!=(tenant,owner):
                        raise PermissionError('resource_not_found')
                    origin=self.catalog._source_origin(p)
                if not self._unpublished_asset_cleanup(db,tenant,owner,fid,old_name,life,_unpublished_asset_ref):
                    SourceProtection(db).authorize_delete('file',fid,tenant,owner,origin)

            operation_id=os.urandom(16).hex();stamp=utc()
            db.execute('''INSERT INTO file_access_operation(
                operation_id,file_id,tenant,owner_account_id,operation,idempotency_key,
                fingerprint,expected_version,old_name,new_name,size_bytes,content_hash,
                state,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,'pending',?,?)''',
                (operation_id,fid,tenant,owner,operation,idempotency_key,fingerprint,
                 expected_version,old_name,new_name,size_bytes,content_hash,stamp,stamp))
            db.execute('''INSERT INTO file_access_barrier(file_id,operation_id,tenant,owner_account_id)
                VALUES(?,?,?,?) ON CONFLICT(file_id) DO UPDATE SET operation_id=excluded.operation_id,
                tenant=excluded.tenant,owner_account_id=excluded.owner_account_id''',
                (fid,operation_id,tenant,owner))
            if operation=='delete':
                if life is None:
                    db.execute('''INSERT INTO file_lifecycle(file_id,lifecycle,artifact_id,conversation_id,
                        version,used_at) VALUES(?,'expired',?,'',?,?)''',(fid,fid,expected_version,stamp))
                else:
                    db.execute("UPDATE file_lifecycle SET lifecycle='expired',trashed_at=NULL,expires_at=NULL,used_at=? WHERE file_id=?",
                               (stamp,fid))
            result=db.execute('SELECT * FROM file_access_operation WHERE operation_id=?',(operation_id,)).fetchone()
            return {**dict(result),'replayed':False}

    def finish_file_operation(self, principal, fid, operation, expected_version, *,
                              idempotency_key, fingerprint, state, publication_check=None):
        p=require_principal(principal)
        return self.finish_file_operation_for_owner(p.tenant_id,p.account_id,fid,operation,
            expected_version,idempotency_key=idempotency_key,fingerprint=fingerprint,state=state,
            publication_check=publication_check)

    def finish_file_operation_for_owner(self, tenant, owner, fid, operation, expected_version, *,
                                        idempotency_key, fingerprint, state, publication_check=None):
        """Internal persisted-owner verifier used by fixed provider maintenance."""
        return self._finish_file_operation_for_owner(tenant,owner,fid,operation,expected_version,
            idempotency_key=idempotency_key,fingerprint=fingerprint,state=state,
            publication_check=publication_check)

    def finish_catalog_publication(self, principal, fid, expected_version, *,
                                   idempotency_key, fingerprint, publication_check):
        """Constructor-only publication; callback must never acquire files locks.

        The caller holds the allocation lease. SQLite, the durable barrier and
        full-byte proof provide serialization, without a Python lock spanning
        the permission/budget callback. Copy proofs reuse this same SQL snapshot.
        """
        p=require_principal(principal)
        if not callable(publication_check):raise ValueError('file_operation_invalid')
        return self._finish_file_operation_for_owner(p.tenant_id,p.account_id,fid,'publish',expected_version,
            idempotency_key=idempotency_key,fingerprint=fingerprint,state='complete',
            publication_check=publication_check,_catalog_only=True)

    def _finish_file_operation_for_owner(self, tenant, owner, fid, operation, expected_version, *,
                                        idempotency_key, fingerprint, state, publication_check=None,
                                        _catalog_only=False):
        final_state='deleted' if operation=='delete' else 'complete'
        if (not isinstance(tenant,str) or not tenant or not isinstance(owner,str) or not owner
                or operation not in ('rename','delete','publish','save','restore') or state!=final_state
                or type(expected_version) is not int or expected_version<1
                or not isinstance(fid,str) or not fid or not isinstance(idempotency_key,str)
                or not isinstance(fingerprint,str)):
            raise ValueError('file_operation_invalid')
        with (nullcontext() if _catalog_only else self._lock),self._engine._lifecycle_db() as db:
            row=db.execute('''SELECT * FROM file_access_operation WHERE tenant=? AND owner_account_id=?
                AND idempotency_key=?''',(tenant,owner,idempotency_key)).fetchone()
            if (row is None or row['file_id']!=fid or row['operation']!=operation
                    or row['fingerprint']!=fingerprint or row['expected_version']!=expected_version):
                raise ValueError('file_operation_changed')
            if row['state']==state:return True
            if row['state']!='pending':raise ValueError('file_operation_changed')
            barrier=db.execute('SELECT operation_id FROM file_access_barrier WHERE file_id=? AND tenant=? AND owner_account_id=?',
                               (fid,tenant,owner)).fetchone()
            if barrier is None or barrier['operation_id']!=row['operation_id']:
                raise ValueError('file_operation_changed')
            current=db.execute('SELECT * FROM file WHERE id=? AND tenant=? AND owner_account_id=?',
                               (fid,tenant,owner)).fetchone()
            if (self._files_dir_input.is_symlink() or self._files_dir_input.resolve()!=self.files_dir
                    or self.files_dir.is_symlink()):
                raise ValueError('file_store_unavailable')
            if operation=='delete':
                if current is not None:raise ValueError('file_operation_incomplete')
                names=self._file_operation_names_db(db,tenant,owner,fid)
                for name in names:
                    if self._path_exists_no_follow(fid,name):
                        raise ValueError('file_operation_incomplete')
            else:
                expected_name=row['new_name'] if operation=='rename' else row['old_name']
                if (current is None or current['name']!=expected_name
                        or current['size_bytes']!=row['size_bytes']
                        or (row['content_hash'] is not None and current['content_hash']!=row['content_hash'])):
                    raise ValueError('file_operation_incomplete')
                life=db.execute('SELECT * FROM file_lifecycle WHERE file_id=?',(fid,)).fetchone()
                lifecycle=life['lifecycle'] if life is not None else 'saved'
                if operation=='rename' and lifecycle!='saved':
                    raise ValueError('file_operation_incomplete')
                if operation=='publish' and lifecycle not in ('saved','temporary'):
                    raise ValueError('file_operation_incomplete')
                if operation=='save' and lifecycle!='saved':
                    raise ValueError('file_operation_incomplete')
                if operation=='restore' and lifecycle!='temporary':
                    raise ValueError('file_operation_incomplete')
                if not self._verify_managed_bytes(fid,expected_name,row['size_bytes'],row['content_hash']):
                    raise ValueError('file_operation_incomplete')
            if publication_check is not None:
                if operation!='publish' or not callable(publication_check):raise ValueError('file_operation_invalid')
                publication_check(db)
            stamp=utc()
            db.execute("UPDATE file_access_operation SET state=?,updated_at=? WHERE operation_id=? AND state='pending'",
                       (state,stamp,row['operation_id']))
            # The terminal delete barrier remains as durable proof. Completed
            # non-delete barriers are inactive and may be replaced by a later CAS.
            return True

    @staticmethod
    def _file_operation_names_db(db,tenant,owner,fid):
        names={entry['old_name'] for entry in db.execute(
            'SELECT old_name FROM file_access_operation WHERE file_id=? AND tenant=? AND owner_account_id=?',
            (fid,tenant,owner))}
        names.update(entry['new_name'] for entry in db.execute(
            'SELECT new_name FROM file_access_operation WHERE file_id=? AND tenant=? AND owner_account_id=? AND new_name IS NOT NULL',
            (fid,tenant,owner)))
        return names

    def file_operation_names(self,tenant,owner,fid):
        if (not isinstance(tenant,str) or not tenant or not isinstance(owner,str) or not owner
                or not isinstance(fid,str) or not self._SAFE_FILE_ID.fullmatch(fid)):
            return set()
        with self._lock,self._engine._lifecycle_read_db() as db:
            exists=db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='file_access_operation'").fetchone()
            return self._file_operation_names_db(db,tenant,owner,fid) if exists else set()

    def _path_exists_no_follow(self,fid,name):
        if not self._safe_managed_name(name):return True
        root_fd=None
        try:
            if (self._files_dir_input.is_symlink() or self._files_dir_input.resolve()!=self.files_dir
                    or self.files_dir.is_symlink()):return True
            root_fd=os.open(self.files_dir,os.O_RDONLY|getattr(os,'O_DIRECTORY',0)|getattr(os,'O_NOFOLLOW',0))
            os.stat(fid+'_'+name,dir_fd=root_fd,follow_symlinks=False)
            return True
        except FileNotFoundError:
            return False
        except OSError:
            return True
        finally:
            if root_fd is not None:os.close(root_fd)

    def _verify_managed_bytes(self,fid,name,size_bytes,content_hash):
        if (not self._safe_managed_name(name) or type(size_bytes) is not int or size_bytes<0
                or (content_hash is not None and (not isinstance(content_hash,str)
                    or not self._SAFE_HASH.fullmatch(content_hash)))):
            return False
        root_fd=None;fd=None
        try:
            root_fd=os.open(self.files_dir,os.O_RDONLY|getattr(os,'O_DIRECTORY',0)|getattr(os,'O_NOFOLLOW',0))
            leaf=fid+'_'+name
            fd=os.open(leaf,os.O_RDONLY|getattr(os,'O_NOFOLLOW',0),dir_fd=root_fd)
            with os.fdopen(fd,'rb') as stream:
                fd=None
                before=os.fstat(stream.fileno())
                if not stat.S_ISREG(before.st_mode) or before.st_nlink!=1 or before.st_size!=size_bytes:
                    return False
                digest=hashlib.sha256();length=0
                while True:
                    chunk=stream.read(1024*1024)
                    if not chunk:break
                    length+=len(chunk);digest.update(chunk)
                    if length>size_bytes:return False
                after=os.fstat(stream.fileno())
                current=os.stat(leaf,dir_fd=root_fd,follow_symlinks=False)
            identity=lambda value:(value.st_dev,value.st_ino,value.st_size,value.st_mtime_ns,value.st_ctime_ns)
            return (length==size_bytes and identity(before)==identity(after)==identity(current)
                    and (content_hash is None or digest.hexdigest()==content_hash))
        except OSError:
            return False
        finally:
            if fd is not None:os.close(fd)
            if root_fd is not None:os.close(root_fd)

    def is_access_barred(self, principal, fid):
        p=require_principal(principal)
        return self.is_access_barred_for_owner(p.tenant_id,p.account_id,fid)

    def is_access_barred_for_owner(self, tenant, owner, fid):
        # Constructor-only persisted grant / maintenance lookup, not an RPC.
        if not isinstance(tenant,str) or not tenant or not isinstance(owner,str) or not owner:
            return True
        if not isinstance(fid,str) or not fid:
            return True
        with self._lock, self._engine._lifecycle_read_db() as db:
            exists=db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='file_access_barrier'").fetchone()
            if not exists:
                return False
            row=db.execute('''SELECT o.state FROM file_access_barrier b
                JOIN file_access_operation o ON o.operation_id=b.operation_id
                WHERE b.file_id=? AND b.tenant=? AND b.owner_account_id=?''',
                (fid,tenant,owner)).fetchone()
            return bool(row and row['state'] in ('pending','deleted'))

    def remove_delete_pending_metadata(self, principal, fid, expected_version, *, name):
        p=require_principal(principal)
        return self.remove_delete_pending_metadata_for_owner(p.tenant_id,p.account_id,fid,
            expected_version,name=name)

    def remove_delete_pending_metadata_for_owner(self,tenant,owner,fid,expected_version,*,name):
        """Internal persisted-owner deletion after the fixed byte path is absent."""
        if (not isinstance(fid,str) or not self._safe_managed_name(name)
                or type(expected_version) is not int or expected_version < 1
                or not isinstance(tenant,str) or not tenant or not isinstance(owner,str) or not owner):
            raise ValueError('file_changed')
        if self._path_exists_no_follow(fid,name):raise ValueError('file_bytes_present')
        with self._lock,self._engine._lifecycle_db() as db:
            current=db.execute('SELECT * FROM file WHERE id=? AND tenant=? AND owner_account_id=?',
                               (fid,tenant,owner)).fetchone()
            life=db.execute('SELECT * FROM file_lifecycle WHERE file_id=?',(fid,)).fetchone()
            if current is None:return True
            managed = current['source'] in ('public_service:library_assets','public_service:library_uploads')
            if not managed:
                imported = self.migrated_upload_for_owner(tenant, owner, fid, catalog_db=db)
                barrier = db.execute('''SELECT o.* FROM file_access_barrier b
                    JOIN file_access_operation o ON o.operation_id=b.operation_id
                    WHERE b.file_id=? AND b.tenant=? AND b.owner_account_id=?
                    AND o.operation='delete' AND o.state='pending' ''', (fid, tenant, owner)).fetchone()
                managed = bool(imported and barrier
                    and barrier['expected_version'] == expected_version and barrier['old_name'] == name
                    and self._matches_migrated_metadata(current, imported)
                    and barrier['size_bytes'] == imported['expected_size']
                    and barrier['content_hash'] == imported['expected_sha256'])
            if current['name'] != name or not managed or life is None:
                raise ValueError('file_changed')
            if life['version']!=expected_version or life['lifecycle']!='expired':
                raise ValueError('file_version_changed')
            db.execute('DELETE FROM file_lifecycle WHERE file_id=?',(fid,))
            db.execute('DELETE FROM file WHERE id=? AND tenant=? AND owner_account_id=?',
                       (fid,tenant,owner))
        return True

    def remove_upload_pending_metadata_for_owner(self,tenant,owner,fid,expected_version,*,name,
                                                 operation_key,fingerprint):
        """Retire an unpublished upload behind its original publish barrier."""
        if (not isinstance(fid,str) or not self._safe_managed_name(name)
                or type(expected_version) is not int or expected_version<1
                or not isinstance(tenant,str) or not tenant or not isinstance(owner,str) or not owner
                or not isinstance(operation_key,str) or not operation_key
                or not isinstance(fingerprint,str) or not fingerprint):
            raise ValueError('file_operation_invalid')
        if self._path_exists_no_follow(fid,name):raise ValueError('file_bytes_present')
        with self._lock,self._engine._lifecycle_db() as db:
            operation=db.execute('''SELECT * FROM file_access_operation WHERE tenant=?
                AND owner_account_id=? AND idempotency_key=?''',(tenant,owner,operation_key)).fetchone()
            if (operation is None or operation['file_id']!=fid or operation['operation']!='publish'
                    or operation['fingerprint']!=fingerprint
                    or operation['expected_version']!=expected_version or operation['old_name']!=name):
                raise ValueError('file_operation_changed')
            barrier=db.execute('''SELECT operation_id FROM file_access_barrier WHERE file_id=?
                AND tenant=? AND owner_account_id=?''',(fid,tenant,owner)).fetchone()
            if barrier is None or barrier['operation_id']!=operation['operation_id']:
                raise ValueError('file_operation_changed')
            current=db.execute('SELECT * FROM file WHERE id=? AND tenant=? AND owner_account_id=?',
                               (fid,tenant,owner)).fetchone()
            if operation['state']=='deleted':
                if current is not None or any(self._path_exists_no_follow(fid,value)
                        for value in self._file_operation_names_db(db,tenant,owner,fid)):
                    raise ValueError('file_operation_incomplete')
                return True
            if operation['state']!='pending':raise ValueError('file_operation_changed')
            life=db.execute('SELECT * FROM file_lifecycle WHERE file_id=?',(fid,)).fetchone()
            if current is not None:
                if (current['source']!='public_service:library_uploads' or current['name']!=name
                        or current['size_bytes'] not in (0,operation['size_bytes'])
                        or current['content_hash'] not in (None,operation['content_hash'])
                        or life is None or life['version']!=expected_version
                        or life['lifecycle'] not in ('temporary','saved','expired')):
                    raise ValueError('file_version_changed')
                db.execute('DELETE FROM file_lifecycle WHERE file_id=?',(fid,))
                db.execute('DELETE FROM file WHERE id=? AND tenant=? AND owner_account_id=?',
                           (fid,tenant,owner))
            names=self._file_operation_names_db(db,tenant,owner,fid)
            if any(self._path_exists_no_follow(fid,value) for value in names):
                raise ValueError('file_operation_incomplete')
            db.execute("UPDATE file_access_operation SET state='deleted',updated_at=? WHERE operation_id=? AND state='pending'",
                       (utc(),operation['operation_id']))
        return True

    def verify_terminal_file_operation_for_owner(self,tenant,owner,fid,operation,expected_version,*,
                                                 operation_key,fingerprint):
        """Confirm one exact terminal operation and absence of all recorded paths."""
        if (not isinstance(tenant,str) or not tenant or not isinstance(owner,str) or not owner
                or not isinstance(fid,str) or not self._SAFE_FILE_ID.fullmatch(fid)
                or operation not in ('publish','delete') or type(expected_version) is not int
                or expected_version<1 or not isinstance(operation_key,str) or not operation_key
                or not isinstance(fingerprint,str) or not fingerprint):
            return False
        with self._lock,self._engine._lifecycle_read_db() as db:
            row=db.execute('''SELECT * FROM file_access_operation WHERE tenant=? AND owner_account_id=?
                AND idempotency_key=?''',(tenant,owner,operation_key)).fetchone()
            barrier=db.execute('''SELECT operation_id FROM file_access_barrier WHERE file_id=?
                AND tenant=? AND owner_account_id=?''',(fid,tenant,owner)).fetchone()
            current=db.execute('SELECT 1 FROM file WHERE id=? AND tenant=? AND owner_account_id=?',
                               (fid,tenant,owner)).fetchone()
            if (row is None or row['file_id']!=fid or row['operation']!=operation
                    or row['state']!='deleted' or row['fingerprint']!=fingerprint
                    or row['expected_version']!=expected_version or barrier is None
                    or barrier['operation_id']!=row['operation_id'] or current is not None):
                return False
            return not any(self._path_exists_no_follow(fid,name)
                           for name in self._file_operation_names_db(db,tenant,owner,fid))

    def file_operation_state_for_owner(self,tenant,owner,fid,operation,expected_version,*,
                                       operation_key,fingerprint):
        if (not isinstance(tenant,str) or not tenant or not isinstance(owner,str) or not owner
                or not isinstance(fid,str) or not self._SAFE_FILE_ID.fullmatch(fid)
                or operation not in ('publish','save','restore','delete','rename')
                or type(expected_version) is not int or expected_version<1
                or not isinstance(operation_key,str) or not isinstance(fingerprint,str)):
            return None
        with self._lock,self._engine._lifecycle_read_db() as db:
            row=db.execute('''SELECT state FROM file_access_operation WHERE tenant=? AND owner_account_id=?
                AND file_id=? AND operation=? AND idempotency_key=? AND fingerprint=? AND expected_version=?''',
                (tenant,owner,fid,operation,operation_key,fingerprint,expected_version)).fetchone()
            return row['state'] if row else None

    @staticmethod
    def _safe_managed_name(name):
        return (isinstance(name,str) and 0 < len(name) <= 240 and name not in ('.','..')
                and Path(name).name == name and '/' not in name and '\\' not in name
                and '\x00' not in name and not any(ord(ch) < 32 or ord(ch) == 127 for ch in name))

    def rename_managed_metadata(self, principal, fid, expected_version, *, old_name, new_name,
                                size_bytes, content_hash):
        """CAS the owned managed-file name after its bytes reached the new path."""
        p=require_principal(principal)
        if (type(expected_version) is not int or expected_version < 1
                or not self._safe_managed_name(old_name) or not self._safe_managed_name(new_name)
                or type(size_bytes) is not int or size_bytes < 0
                or (content_hash is not None and not isinstance(content_hash,str))):
            raise ValueError('file_changed')
        with self._lock:
            with self._engine._lifecycle_db() as db:
                row=db.execute('SELECT * FROM file WHERE id=? AND tenant=? AND owner_account_id=?',
                               (fid,p.tenant_id,p.account_id)).fetchone()
                life=db.execute('SELECT * FROM file_lifecycle WHERE file_id=?',(fid,)).fetchone()
                if row is None:
                    raise ValueError('file_not_found')
                life_version=life['version'] if life is not None else 1
                life_state=life['lifecycle'] if life is not None else 'saved'
                if (row['size_bytes'] != size_bytes
                        or (content_hash is not None and row['content_hash'] != content_hash)
                        or row['name'] not in (old_name,new_name)
                        or life_version != expected_version or life_state != 'saved'):
                    raise ValueError('file_changed')
                if row['name'] == old_name:
                    db.execute('UPDATE file SET name=? WHERE id=? AND tenant=? AND owner_account_id=? AND name=?',
                               (new_name,fid,p.tenant_id,p.account_id,old_name))
            return self._owned(p,fid)

    def verify_delete_barrier(self, tenant, owner, fid, expected_version):
        """Maintenance-only proof that bytes were barred or metadata is gone."""
        if (not isinstance(tenant,str) or not tenant or not isinstance(owner,str) or not owner
                or not isinstance(fid,str) or type(expected_version) is not int or expected_version < 1):
            return False
        with self._lock:
            with self._engine._lifecycle_read_db() as db:
                current=db.execute('SELECT tenant,owner_account_id FROM file WHERE id=?',(fid,)).fetchone()
                if current is None:
                    return True
                if current['tenant'] != tenant or current['owner_account_id'] != owner:
                    return False
                life=db.execute('SELECT lifecycle,version FROM file_lifecycle WHERE file_id=?',(fid,)).fetchone()
                return bool(life and life['lifecycle']=='expired' and life['version']==expected_version)

    def list_files(self, principal, **filters):
        with self._lock:
            return [f for f in self.catalog.list_files(principal,**filters)
                    if self._engine.lifecycle(f['id'])['lifecycle']=='saved']

    def touch(self, principal, fid):
        with self._lock:
            if not self.access_file(principal,fid):
                return None
            return self.catalog.touch_file(principal,fid)

    def set_favorite(self, principal, fid, on=True):
        return self.catalog.set_favorite(principal,fid,on)

    def intake_reserved_bytes(self, principal):
        p=require_principal(principal)
        return intake_reserved_bytes(self.db_path,p.tenant_id,p.account_id)

    def cleanup_files(self, principal, now=None, group_file_id=None):
        p=require_principal(principal)
        with self._lock:
            if group_file_id is not None:
                self._owned(p,group_file_id)
                groups=[group_file_id]
            else:
                with self._engine._lifecycle_read_db() as db:
                    groups=[r[0] for r in db.execute('SELECT MIN(f.id) FROM file f JOIN file_lifecycle l ON l.file_id=f.id WHERE f.tenant=? AND f.owner_account_id=? GROUP BY l.artifact_id',(p.tenant_id,p.account_id))]
            result={'trashed':0,'expired':0,'errors':[]}
            for fid in groups:
                partial=self._engine.cleanup_files(self.files_dir,now,group_file_id=fid)
                result['trashed']+=partial['trashed'];result['expired']+=partial['expired']
                result['errors'].extend(partial['errors'])
            return result
