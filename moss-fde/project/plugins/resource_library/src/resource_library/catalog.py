"""Owned catalog metadata. Byte storage and lifecycle are separate public consumers."""
from datetime import datetime, timezone
from contextlib import closing
from pathlib import Path
import sqlite3
from threading import RLock
from functools import wraps
from uuid import uuid4
from dsh_plugin_runtime.host import require_principal


class CatalogError(ValueError):
    def __init__(self, status_code, code):
        self.status_code, self.code = status_code, code
        super().__init__(code)


def _now():
    return datetime.now(timezone.utc).isoformat()


def _name(value):
    if not isinstance(value, str) or not value.strip() or value in ('.', '..') or any(c in value for c in ('/', '\\', '\x00')):
        raise CatalogError(400, 'invalid_name')
    return value.strip()


def _serialized(method):
    """Serialize whole operations, including their validation, across threads/connections."""
    @wraps(method)
    def operation(self, *args, **kwargs):
        with self._lock:
            outer = not self._conn.in_transaction
            if outer:
                self._conn.execute('BEGIN IMMEDIATE')
            try:
                result = method(self, *args, **kwargs)
                if outer:
                    self._conn.commit()
                return result
            except BaseException:
                if outer:
                    self._conn.rollback()
                raise
    return operation


class ResourceCatalog:
    def __init__(self, db_path, *, dataset_index=None):
        self.db_path = Path(db_path)
        self._dataset_index_input = Path(dataset_index).absolute() if dataset_index is not None else None
        self._dataset_index = self._dataset_index_input.resolve() if self._dataset_index_input is not None else None
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(self.db_path, check_same_thread=False, isolation_level=None)
        self._lock = RLock()
        self._conn.row_factory = sqlite3.Row
        self._conn.executescript('''
        PRAGMA foreign_keys=ON;
        CREATE TABLE IF NOT EXISTS folder(id TEXT PRIMARY KEY,name TEXT NOT NULL,tenant TEXT NOT NULL,owner_account_id TEXT NOT NULL,parent_id TEXT REFERENCES folder(id),shared INTEGER NOT NULL DEFAULT 0,created_at TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS file(id TEXT PRIMARY KEY,name TEXT NOT NULL,tenant TEXT NOT NULL,owner_account_id TEXT NOT NULL,folder_id TEXT REFERENCES folder(id),shared INTEGER NOT NULL DEFAULT 0,created_at TEXT NOT NULL,type TEXT NOT NULL,size TEXT NOT NULL,size_bytes INTEGER NOT NULL DEFAULT 0,source TEXT NOT NULL,content_hash TEXT,favorite INTEGER NOT NULL DEFAULT 0,accessed_at TEXT);
        ''')

    def close(self):
        with self._lock:
            self._conn.close()

    def _get(self, table, principal, ident, write=False):
        p = require_principal(principal)
        row = self._conn.execute(f'SELECT * FROM {table} WHERE id=? AND tenant=?', (ident, p.tenant_id)).fetchone()
        if row is None or row['owner_account_id'] != p.account_id:
            raise CatalogError(404, f'{table}_not_found')
        return dict(row)

    @_serialized
    def get_file(self, principal, file_id):
        return self._project('file',self._get('file',principal,file_id),principal)

    @_serialized
    def get_folder(self, principal, folder_id):
        return self._project('folder',self._get('folder',principal,folder_id),principal)

    def _destination(self, principal, ident):
        if ident is not None:
            return self._get('folder', principal, ident, write=True)

    @_serialized
    def list_folders(self, principal):
        p = require_principal(principal)
        rows=[dict(r) for r in self._conn.execute('SELECT * FROM folder WHERE tenant=? AND (owner_account_id=? OR shared=1) ORDER BY created_at,id', (p.tenant_id,p.account_id))]
        visible={row['id'] for row in rows}
        return [{**self._project('folder',row,p),'can_write':row['owner_account_id']==p.account_id,
                 'parent_id':row['parent_id'] if row['parent_id'] in visible else None} for row in rows]

    @_serialized
    def set_folder_shared(self,principal,folder_id,shared):
        if type_of(shared) is not bool:raise CatalogError(400,'invalid_folder_share')
        self._get('folder',principal,folder_id,write=True)
        self._conn.execute('UPDATE folder SET shared=? WHERE id=?',(int(shared),folder_id))
        return self.get_folder(principal,folder_id)

    @_serialized
    def set_file_shared(self,principal,file_id,shared):
        if type_of(shared) is not bool:raise CatalogError(400,'invalid_file_share')
        return self._update('file',principal,file_id,{'shared':int(shared)})

    @_serialized
    def create_folder(self, principal, name, parent_id=None, *, folder_id=None):
        p = require_principal(principal)
        self._destination(p, parent_id)
        ident = str(uuid4()) if folder_id is None else _name(folder_id)
        self._conn.execute('INSERT INTO folder(id,name,tenant,owner_account_id,parent_id,created_at) VALUES(?,?,?,?,?,?)',(ident,_name(name),p.tenant_id,p.account_id,parent_id,_now()))
        self._protection().inherit('folder',ident,parent_id,p.tenant_id,p.account_id)
        return self.get_folder(p,ident)

    @staticmethod
    def _source_origin(principal):
        # This optional public capability must be supplied by the trusted SDK.
        # Missing/old SDKs fail closed for every protected deletion.
        try:
            from dsh_plugin_runtime.call_source import get_peer_origin
        except ImportError:
            return None
        origin=get_peer_origin(principal)
        if origin is None:
            return None
        return {key:getattr(origin,key) for key in ('registration_id','installation_scope','label')}

    def _project(self, kind, row, principal):
        p=require_principal(principal)
        policy=self._protection().view(kind,row['id'],row['tenant'],row['owner_account_id'],
                                      self._source_origin(p))
        if row['owner_account_id']!=p.account_id:
            policy.update(can_delete=False,delete_denied_reason='owner_required')
        return {**row,**policy}

    def _protection(self):
        from .source_protection import SourceProtection
        return SourceProtection(self._conn)

    @_serialized
    def source_folder_create(self, principal, name, parent_id, idempotency_key):
        from uuid import uuid5, NAMESPACE_URL
        import json
        p=require_principal(principal)
        origin=self._source_origin(p)
        if origin is None:raise PermissionError('trusted_peer_required')
        identity=json.dumps([p.tenant_id,p.account_id,origin['registration_id'],origin['installation_scope'],idempotency_key],ensure_ascii=False)
        ident=str(uuid5(NAMESPACE_URL,'dsh:managed-folder:'+identity))
        fingerprint=json.dumps([name,parent_id],ensure_ascii=False)
        self._conn.execute('CREATE TABLE IF NOT EXISTS managed_folder(id TEXT PRIMARY KEY,fingerprint TEXT NOT NULL,deleted INTEGER NOT NULL DEFAULT 0)')
        old=self._conn.execute('SELECT * FROM managed_folder WHERE id=?',(ident,)).fetchone()
        if old:
            if old['fingerprint']!=fingerprint:raise ValueError('idempotency_conflict')
            if old['deleted']:raise ValueError('folder_deleted')
            return self.get_folder(p,ident)
        folder=self.create_folder(p,name,parent_id,folder_id=ident)
        self._protection().bind_tree('folder',ident,p.tenant_id,p.account_id,origin)
        self._conn.execute('INSERT INTO managed_folder(id,fingerprint) VALUES(?,?)',(ident,fingerprint))
        return self.get_folder(p,ident)

    @_serialized
    def source_folder_check(self, principal, ident, revision=None):
        p=require_principal(principal)
        origin=self._source_origin(p)
        if origin is None:raise PermissionError('trusted_peer_required')
        self._get('folder',p,ident)
        if not self._conn.execute("SELECT 1 FROM sqlite_master WHERE name='managed_folder' AND type='table'").fetchone() or not self._conn.execute('SELECT 1 FROM managed_folder WHERE id=? AND deleted=0',(ident,)).fetchone():
            raise PermissionError('source_object_required')
        self._protection().authorize_delete('folder',ident,p.tenant_id,p.account_id,origin,expected_revision=revision)
        return self.get_folder(p,ident)

    @_serialized
    def source_folder_delete(self, principal, ident, revision, idempotency_key):
        import json, re
        p=require_principal(principal)
        if not isinstance(idempotency_key,str) or not re.fullmatch(r'[A-Za-z0-9._:-]{8,128}',idempotency_key):raise ValueError('invalid_asset_request')
        origin=self._source_origin(p)
        if origin is None:raise PermissionError('trusted_peer_required')
        policy=self._protection()._policy('folder',ident,p.tenant_id,p.account_id)
        if not policy or any(policy[k]!=origin[k] for k in ('registration_id','installation_scope')):raise PermissionError('source_delete_required')
        if type(revision) is not int or policy['revision']!=revision:raise ValueError('protection_revision_changed')
        self._conn.execute('CREATE TABLE IF NOT EXISTS managed_folder_delete(tenant TEXT,owner TEXT,key TEXT,fingerprint TEXT,receipt TEXT,PRIMARY KEY(tenant,owner,key))')
        fingerprint=json.dumps([ident,revision])
        old=self._conn.execute('SELECT * FROM managed_folder_delete WHERE tenant=? AND owner=? AND key=?',(p.tenant_id,p.account_id,idempotency_key)).fetchone()
        if old:
            if old['fingerprint']!=fingerprint:raise ValueError('idempotency_conflict')
            return json.loads(old['receipt'])
        self.source_folder_check(p,ident,revision)
        self.delete_folder(p,ident)
        self._conn.execute('UPDATE managed_folder SET deleted=1 WHERE id=?',(ident,))
        result={'object_ref':ident,'state':'deleted','protection_revision':revision}
        self._conn.execute('INSERT INTO managed_folder_delete VALUES(?,?,?,?,?)',(p.tenant_id,p.account_id,idempotency_key,fingerprint,json.dumps(result)))
        return result

    def _update(self, table, principal, ident, changes):
        self._get(table,principal,ident,write=True)
        self._conn.execute(f'UPDATE {table} SET '+','.join(f'{k}=?' for k in changes)+' WHERE id=?', (*changes.values(),ident))
        return self._get(table,principal,ident)

    @_serialized
    def rename_folder(self, principal, folder_id, name):
        return self._update('folder',principal,folder_id,{'name':_name(name)})

    @_serialized
    def move_folder(self, principal, folder_id, parent_id):
        self._get('folder',principal,folder_id,write=True)
        self._destination(principal,parent_id)
        ancestor = parent_id
        while ancestor is not None:
            if ancestor == folder_id:
                raise CatalogError(409,'folder_cycle')
            ancestor = self._get('folder',principal,ancestor,write=True)['parent_id']
        p=require_principal(principal)
        self._protection().inherit('folder',folder_id,parent_id,p.tenant_id,p.account_id)
        return self._update('folder',principal,folder_id,{'parent_id':parent_id})

    @_serialized
    def delete_folder(self, principal, folder_id):
        row = self._get('folder',principal,folder_id,write=True)
        p=require_principal(principal)
        self._protection().authorize_delete('folder',folder_id,p.tenant_id,p.account_id,self._source_origin(p))
        if self._conn.execute('SELECT 1 FROM folder WHERE parent_id=?',(folder_id,)).fetchone():
            raise CatalogError(409,'folder_has_children')
        # Trusted constructor path to this plugin's own dataset index, never RPC.
        # Read only: a missing dataset index must not create a second data store.
        index=self._dataset_index
        if index is not None and (self._dataset_index_input.is_symlink()
                or self._dataset_index_input.parent.is_symlink()
                or self._dataset_index_input.resolve()!=index):
            raise CatalogError(503,'dataset_store_unavailable')
        if index is not None and index.exists():
            try:
                with closing(sqlite3.connect(index.as_uri()+'?mode=ro',uri=True)) as datasets:
                    if datasets.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='dataset_location'").fetchone():
                        if datasets.execute('SELECT 1 FROM dataset_location WHERE folder_id=? AND tenant=? AND owner=? LIMIT 1',
                                            (folder_id,row['tenant'],row['owner_account_id'])).fetchone():
                            raise CatalogError(409,'folder_has_datasets')
            except sqlite3.Error:raise CatalogError(503,'dataset_store_unavailable') from None
        self._conn.execute('UPDATE file SET folder_id=NULL WHERE folder_id=? AND tenant=? AND owner_account_id=?',
                           (folder_id,row['tenant'],row['owner_account_id']))
        self._conn.execute('DELETE FROM folder WHERE id=?',(folder_id,))
        return {'ok':True}

    @_serialized
    def register_file(self, principal, name, *, file_id=None, folder_id=None, type='file', size='', size_bytes=0, source='', content_hash=None):
        p = require_principal(principal)
        self._destination(p,folder_id)
        if type_of(size_bytes) is not int or size_bytes < 0:
            raise CatalogError(400,'invalid_size_bytes')
        if any(not isinstance(v, str) for v in (type, size, source)) or (content_hash is not None and not isinstance(content_hash, str)):
            raise CatalogError(400, 'invalid_file_metadata')
        ident = str(uuid4()) if file_id is None else _name(file_id)
        self._conn.execute('INSERT INTO file(id,name,tenant,owner_account_id,folder_id,created_at,type,size,size_bytes,source,content_hash) VALUES(?,?,?,?,?,?,?,?,?,?,?)',(ident,_name(name),p.tenant_id,p.account_id,folder_id,_now(),type,size,size_bytes,source,content_hash))
        self._protection().inherit('file',ident,folder_id,p.tenant_id,p.account_id)
        return self.get_file(p,ident)

    @_serialized
    def update_file(self, principal, file_id, **changes):
        if not changes or set(changes)-{'name','type','size','size_bytes','source','content_hash'}:
            raise CatalogError(400,'invalid_file_update')
        if any(not isinstance(v, str) for k,v in changes.items() if k not in ('size_bytes','content_hash')) or ('content_hash' in changes and changes['content_hash'] is not None and not isinstance(changes['content_hash'],str)):
            raise CatalogError(400,'invalid_file_metadata')
        if 'name' in changes:
            changes['name'] = _name(changes['name'])
        if 'size_bytes' in changes and (type_of(changes['size_bytes']) is not int or changes['size_bytes'] < 0):
            raise CatalogError(400,'invalid_size_bytes')
        return self._update('file',principal,file_id,changes)

    @_serialized
    def move_file(self, principal, file_id, folder_id):
        self._get('file',principal,file_id,write=True)
        self._destination(principal,folder_id)
        p=require_principal(principal)
        self._protection().inherit('file',file_id,folder_id,p.tenant_id,p.account_id)
        return self._update('file',principal,file_id,{'folder_id':folder_id})

    @_serialized
    def delete_file(self, principal, file_id):
        self._get('file',principal,file_id,write=True)
        p=require_principal(principal)
        self._protection().authorize_delete('file',file_id,p.tenant_id,p.account_id,self._source_origin(p))
        self._conn.execute('DELETE FROM file WHERE id=?',(file_id,))
        return {'ok':True}

    @_serialized
    def touch_file(self, principal, file_id):
        self._get('file',principal,file_id)
        self._conn.execute('UPDATE file SET accessed_at=? WHERE id=?',(_now(),file_id))
        return self.get_file(principal,file_id)

    @_serialized
    def set_favorite(self, principal, file_id, on=True):
        if type_of(on) is not bool:
            raise CatalogError(400,'invalid_favorite')
        return self._update('file',principal,file_id,{'favorite':int(on)})

    @_serialized
    def list_files(self, principal, *, filter='all', q='', folder_id=None, include_intake=False):
        p = require_principal(principal)
        if type(include_intake) is not bool:
            raise CatalogError(400,'invalid_filter')
        if filter not in ('all','recent','favorites') or not isinstance(q,str):
            raise CatalogError(400,'invalid_filter')
        if folder_id is not None:
            folder=self._conn.execute('SELECT * FROM folder WHERE id=? AND tenant=?',(folder_id,p.tenant_id)).fetchone()
            if folder is None or (folder['owner_account_id']!=p.account_id and not folder['shared']):
                raise CatalogError(404,'folder_not_found')
            if folder['owner_account_id']!=p.account_id:return []  # Visibility grants no contained file access.
        clauses = ['tenant=?','(owner_account_id=? OR shared=1)']
        args = [p.tenant_id,p.account_id]
        if folder_id is None:
            clauses.append('folder_id IS NULL')
        else:
            clauses.append('folder_id=?'); args.append(folder_id)
        if filter == 'favorites': clauses.append('favorite=1')
        if filter == 'recent': clauses.append('accessed_at IS NOT NULL')
        if q.strip():
            clauses.append('instr(lower(name),lower(?))>0'); args.append(q.strip())
        order = 'accessed_at DESC' if filter == 'recent' else 'created_at DESC'
        return [self._project('file',dict(r),p) for r in self._conn.execute('SELECT * FROM file WHERE '+' AND '.join(clauses)+' ORDER BY '+order+',id',args)]


    @_serialized
    def find_files(self, principal, name, *, limit=2):
        """Exact name across own folders; barriers filtered before bounded LIMIT."""
        p=require_principal(principal)
        if not isinstance(name,str) or not 1<=len(name)<=200 or type_of(limit) is not int or not 1<=limit<=2:
            raise CatalogError(400,'invalid_file_search')
        tables={r[0] for r in self._conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        clauses=['f.tenant=?','f.owner_account_id=?','f.name=?']
        joins=''
        if {'file_access_barrier','file_access_operation'}<=tables:
            clauses.append("NOT EXISTS (SELECT 1 FROM file_access_barrier b JOIN file_access_operation o ON o.operation_id=b.operation_id WHERE b.file_id=f.id AND b.tenant=f.tenant AND b.owner_account_id=f.owner_account_id AND o.state IN ('pending','deleted'))")
        if 'file_lifecycle' in tables:
            joins=' LEFT JOIN file_lifecycle l ON l.file_id=f.id'
            clauses.append("(f.source!='public_service:library_assets' OR l.lifecycle='saved')")
            clauses.append("(l.file_id IS NULL OR (l.lifecycle NOT IN ('expired','trashed') AND NOT (COALESCE(l.policy,'')='excel-intake' AND l.lifecycle!='saved' AND (julianday(l.expires_at) IS NULL OR julianday(l.expires_at)<=julianday('now')))))")
        return [self._project('file',dict(r),p) for r in self._conn.execute('SELECT f.* FROM file f'+joins+' WHERE '+' AND '.join(clauses)+' ORDER BY f.created_at DESC,f.id LIMIT ?',
            (p.tenant_id,p.account_id,name,limit))]


type_of = type
