"""Provider-owned typed grants and byte-exact independent dataset copies.

These methods are trusted constructor APIs, not worker invoke actions. Public
confirmation capabilities are enforced by the resource-library host entry.
"""
from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
import re
import secrets
import stat
import sqlite3
from contextlib import closing

from dsh_plugin_runtime.host import require_principal
from .catalog import CatalogError
from .datasets import encode, digest, stamp, MAX_DATASET_ROWS

_TOKEN=re.compile(r'[0-9a-f]{32}\Z')
_VERSION=re.compile(r'[0-9a-f]{64}\Z')
_CELL=re.compile(r'\$?[A-Z]{1,4}\$?[1-9][0-9]{0,6}\Z')


class DatasetSharingService:
    def __init__(self, datasets, catalog, *, validate_granted_source=None):
        self.datasets=datasets
        self.catalog=catalog
        self.validate_granted_source=validate_granted_source

    @staticmethod
    def _tables(db):
        db.execute('''CREATE TABLE IF NOT EXISTS dataset_share_grant(
          id TEXT PRIMARY KEY,tenant TEXT NOT NULL,owner TEXT NOT NULL,recipient TEXT NOT NULL,
          dataset_id TEXT NOT NULL,version TEXT NOT NULL,state TEXT NOT NULL,
          expires_at TEXT NOT NULL,idem TEXT NOT NULL,fingerprint TEXT NOT NULL,created_at TEXT NOT NULL,
          source_version TEXT NOT NULL,source_ref TEXT NOT NULL,source_sha256 TEXT NOT NULL,UNIQUE(tenant,owner,idem))''')
        if 'source_version' not in {r[1] for r in db.execute('PRAGMA table_info(dataset_share_grant)')} :
            db.execute("ALTER TABLE dataset_share_grant ADD COLUMN source_version TEXT NOT NULL DEFAULT 'null'")
        grant_columns={r[1] for r in db.execute('PRAGMA table_info(dataset_share_grant)')}
        if 'source_ref' not in grant_columns:db.execute("ALTER TABLE dataset_share_grant ADD COLUMN source_ref TEXT NOT NULL DEFAULT '{}'")
        if 'source_sha256' not in grant_columns:db.execute("ALTER TABLE dataset_share_grant ADD COLUMN source_sha256 TEXT NOT NULL DEFAULT ''")
        db.execute('''CREATE TABLE IF NOT EXISTS dataset_copy_receipt(
          tenant TEXT NOT NULL,recipient TEXT NOT NULL,idem TEXT NOT NULL,fingerprint TEXT NOT NULL,
          grant_ref TEXT NOT NULL,copy_id TEXT NOT NULL,receipt TEXT NOT NULL,
          PRIMARY KEY(tenant,recipient,idem))''')
        db.execute('''CREATE TABLE IF NOT EXISTS dataset_copy_audit(
          copy_id TEXT PRIMARY KEY,tenant TEXT NOT NULL,owner TEXT NOT NULL,grant_ref TEXT NOT NULL,
          origin_id TEXT NOT NULL,origin_owner TEXT NOT NULL,origin_version TEXT NOT NULL,
          content_sha256 TEXT NOT NULL,received_at TEXT NOT NULL,policy TEXT NOT NULL)''')
        db.execute('''CREATE TABLE IF NOT EXISTS dataset_location(
          dataset_id TEXT PRIMARY KEY,tenant TEXT NOT NULL,owner TEXT NOT NULL,folder_id TEXT)''')

    def _active(self, principal):
        require_principal(principal)
        if not self.datasets._active_account(principal.account_id,principal):
            raise ValueError('dataset_share_not_found')

    @staticmethod
    def _key(value):
        if not isinstance(value,str) or not 1<=len(value)<=200:
            raise ValueError('idempotency_key_required')

    @staticmethod
    def _version(value):
        if not isinstance(value,str) or not _VERSION.fullmatch(value):
            raise ValueError('dataset_version_changed')

    def _folder(self, principal, folder_id):
        if folder_id is None:return
        if not isinstance(folder_id,str) or not folder_id or len(folder_id)>100:
            raise ValueError('folder_not_found')
        try:self.catalog.get_folder(principal,folder_id)
        except CatalogError as exc:
            if exc.status_code==404:raise ValueError('folder_not_found') from None
            raise

    def _grant(self, db, grant_ref, principal, *, owner=False):
        if not isinstance(grant_ref,str) or not _TOKEN.fullmatch(grant_ref):
            raise ValueError('dataset_share_not_found')
        column='owner' if owner else 'recipient'
        row=db.execute(f'SELECT * FROM dataset_share_grant WHERE id=? AND tenant=? AND {column}=?',
                       (grant_ref,principal.tenant_id,principal.account_id)).fetchone()
        if row is None:raise ValueError('dataset_share_not_found')
        return row

    def _source_metadata(self, db, grant, principal):
        if grant['state']!='active' or grant['expires_at']<=stamp():
            raise ValueError('dataset_share_not_found')
        if not self.datasets._active_account(grant['owner'],principal):
            raise ValueError('dataset_share_not_found')
        row=db.execute("SELECT * FROM dataset_transaction WHERE id=? AND tenant=? AND owner=? AND state='committed' AND expires_at>?",
                       (grant['dataset_id'],grant['tenant'],grant['owner'],stamp())).fetchone()
        if row is None or row['digest']!=grant['version']:
            raise ValueError('dataset_share_not_found')
        if not grant['source_sha256'] or json.loads(grant['source_ref'])=={}:raise ValueError('service_not_ready')
        if json.loads(grant['source_ref'])!=json.loads(row['source_ref']) or grant['source_sha256']!=row['source_hash']:
            raise ValueError('source_changed')
        evidence=db.execute('SELECT length,hash FROM dataset_bytes WHERE tx=?',(row['id'],)).fetchone()
        try:physical=os.stat(self.datasets._path(row['id'],final=True),follow_symlinks=False)
        except OSError:raise ValueError('dataset_share_not_found') from None
        if evidence is None or not stat.S_ISREG(physical.st_mode) or physical.st_nlink!=1 or physical.st_size!=evidence['length']:
            raise ValueError('dataset_share_not_found')
        return row

    def _source_row(self, db, grant, principal):
        row=self._source_metadata(db,grant,principal)
        source_ref=json.loads(grant['source_ref'])
        version=json.loads(grant['source_version'])
        if version is None:raise ValueError('service_not_ready')
        if source_ref.get('kind')=='library_dataset_snapshot':
            result=self.datasets._describe_snapshot_row(row,source_ref,grant['source_sha256'],principal,db,expected_version=version)
        else:
            if source_ref.get('kind')!='library_file' or self.validate_granted_source is None:
                raise ValueError('service_not_ready')
            result=self.validate_granted_source(dict(grant),source_ref,grant['source_sha256'],version,principal)
        if (not isinstance(result,dict) or result.get('source_ref')!=source_ref
                or result.get('source_sha256')!=row['source_hash'] or result.get('version')!=version
                or result.get('lifecycle') not in ('saved','temporary')):
            raise ValueError('source_changed')
        if result.get('expires_at'):
            try:
                expires=datetime.fromisoformat(result['expires_at'].replace('Z','+00:00'))
                if expires.tzinfo is None:expires=expires.replace(tzinfo=timezone.utc)
            except (ValueError,TypeError,AttributeError):raise ValueError('source_changed') from None
            if expires<=datetime.now(timezone.utc):raise ValueError('source_changed')
        return row

    @staticmethod
    def _schema(schema):
        allowed={'key','name','type','role','unit','conversion'}
        if not isinstance(schema,list) or not 1<=len(schema)<=256:
            raise ValueError('unshareable_dataset_metadata')
        for column in schema:
            if (not isinstance(column,dict) or set(column)-allowed
                    or column.get('type') not in ('exact_string','text','decimal')):
                raise ValueError('unshareable_dataset_metadata')
            for key in ('key','name','role','unit'):
                if key in column and (not isinstance(column[key],str) or len(column[key])>256):
                    raise ValueError('unshareable_dataset_metadata')
            if 'conversion' in column:
                c=column['conversion']
                if not isinstance(c,dict) or set(c)-{'multiplier','target_unit'}:
                    raise ValueError('unshareable_dataset_metadata')
        if len(encode(schema))>65536:raise ValueError('unshareable_dataset_metadata')
        return schema

    @staticmethod
    def _provenance(row, schema):
        provenance=row.get('__source')
        if provenance is None:
            if '__source' in row:raise ValueError('unshareable_dataset_metadata')
            return
        if not isinstance(provenance,dict) or set(provenance)-{'sheet','row','cells'}:
            raise ValueError('unshareable_dataset_metadata')
        if 'sheet' in provenance and (not isinstance(provenance['sheet'],str) or len(provenance['sheet'])>256):
            raise ValueError('unshareable_dataset_metadata')
        if 'row' in provenance and (type(provenance['row']) is not int or not 1<=provenance['row']<=1048576):
            raise ValueError('unshareable_dataset_metadata')
        if 'cells' in provenance:
            cells=provenance['cells'];keys={c.get('key') or c.get('name') for c in schema}
            if not isinstance(cells,dict) or set(cells)-keys or any(not isinstance(v,str) or not _CELL.fullmatch(v) for v in cells.values()):
                raise ValueError('unshareable_dataset_metadata')

    def share(self, dataset_ref, recipient_account_id, expected_resource_version, principal, *, idempotency_key=None):
        self._active(principal);self._version(expected_resource_version)
        key=idempotency_key or secrets.token_hex(16);self._key(key)
        if not self.datasets._active_account(recipient_account_id,principal):
            raise ValueError('dataset_share_not_found')
        fingerprint=digest({'dataset':dataset_ref,'recipient':recipient_account_id,'version':expected_resource_version})
        with self.datasets._db() as db:
            self._tables(db)
            existing=db.execute('SELECT * FROM dataset_share_grant WHERE tenant=? AND owner=? AND idem=?',
                (principal.tenant_id,principal.account_id,key)).fetchone()
            if existing:
                if existing['fingerprint']!=fingerprint:raise ValueError('idempotency_conflict')
                return self._grant_result(existing)
            row=self.datasets._owned(db,dataset_ref,principal,asset=True)
            if row['state']!='committed' or not row['expires_at'] or row['expires_at']<=stamp():
                raise ValueError('dataset_not_found')
            if row['digest']!=expected_resource_version:raise ValueError('dataset_version_changed')
            source_info=self.datasets._source(json.loads(row['source_ref']),row['source_hash'],principal,row=row,db=db)
            self._schema(json.loads(row['body'])['schema'])
            grant=secrets.token_hex(16)
            db.execute('INSERT INTO dataset_share_grant(id,tenant,owner,recipient,dataset_id,version,state,expires_at,idem,fingerprint,created_at,source_version,source_ref,source_sha256) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                (grant,principal.tenant_id,principal.account_id,recipient_account_id,row['id'],row['digest'],
                 'active',row['expires_at'],key,fingerprint,stamp(),encode(source_info['version']).decode(),encode(json.loads(row['source_ref'])).decode(),row['source_hash']))
            return self._grant_result(self._grant(db,grant,principal,owner=True))

    @staticmethod
    def _grant_result(grant):
        return {'grant_ref':grant['id'],'state':grant['state'],
                'resource':{'kind':'library_dataset_grant','provider':'resource-library','id':grant['id'],'version':grant['version']}}

    def validate_grant(self, grant_ref, recipient_account_id, principal, expected_resource_version=None):
        """Owner's notification authorization proof; metadata only, no receiver impersonation."""
        self._active(principal)
        if expected_resource_version is not None:self._version(expected_resource_version)
        if not self.datasets._active_account(recipient_account_id,principal):
            raise ValueError('dataset_share_not_found')
        with self.datasets._db(commit_read=False) as db:
            self._tables(db);grant=self._grant(db,grant_ref,principal,owner=True)
            if grant['recipient']!=recipient_account_id:
                raise ValueError('dataset_share_not_found')
            if expected_resource_version is not None and grant['version']!=expected_resource_version:
                raise ValueError('dataset_version_changed')
            self._source_metadata(db,grant,principal)
            return {'grant_ref':grant_ref,'resource':self._grant_result(grant)['resource'],
                    'recipient_id':grant['recipient'],'version':grant['version'],'expires_at':grant['expires_at']}

    def describe(self, grant_ref, principal):
        self._active(principal)
        with self.datasets._db(commit_read=False) as db:
            self._tables(db);grant=self._grant(db,grant_ref,principal)
            row=self._source_row(db,grant,principal);body=json.loads(row['body'])
            return {**self._grant_result(grant),'name':body['save_plan']['name'],
                    'schema':self._schema(body['schema']),'row_count':row['row_count']}

    def describe_resource(self, resource, principal):
        if (not isinstance(resource,dict) or set(resource)!={'kind','provider','id','version'}
                or resource.get('kind')!='library_dataset_grant' or resource.get('provider')!='resource-library'):
            raise ValueError('invalid_resource_reference')
        result=self.describe(resource['id'],principal)
        if result['resource']!=resource:raise ValueError('dataset_version_changed')
        return result

    def revoke(self, grant_ref, principal):
        self._active(principal)
        with self.datasets._db() as db:
            self._tables(db);grant=self._grant(db,grant_ref,principal,owner=True)
            db.execute("UPDATE dataset_share_grant SET state='revoked' WHERE id=?",(grant_ref,))
            return {'grant_ref':grant_ref,'state':'revoked'}

    def _copy_bytes(self, row, evidence, schema, target, cancel, deadline):
        source=self.datasets._path(row['id'],final=True)
        fd=os.open(source,os.O_RDONLY|getattr(os,'O_NOFOLLOW',0))
        try:output=os.open(target,os.O_WRONLY|os.O_CREAT|os.O_EXCL|getattr(os,'O_NOFOLLOW',0),0o600)
        except BaseException:
            os.close(fd)
            raise
        length=count=0;hasher=hashlib.sha256()
        with os.fdopen(fd,'rb') as inp,os.fdopen(output,'wb') as out:
            before=os.fstat(inp.fileno())
            if not stat.S_ISREG(before.st_mode) or before.st_nlink!=1 or before.st_size!=evidence['length']:
                raise ValueError('dataset_content_changed')
            while True:
                self.datasets._check(cancel,deadline)
                line=inp.readline(1024*1024+1)
                if not line:break
                if len(line)>1024*1024 or not line.endswith(b'\n'):raise ValueError('dataset_content_changed')
                value=json.loads(line);self.datasets._rows([value],schema);self._provenance(value,schema)
                length+=len(line);count+=1;hasher.update(line)
                if count>MAX_DATASET_ROWS:raise ValueError('dataset_content_changed')
                out.write(line)
            out.flush();os.fsync(out.fileno())
            after=os.fstat(inp.fileno());current=os.stat(source,follow_symlinks=False)
            identity=lambda v:(v.st_dev,v.st_ino,v.st_size,v.st_mtime_ns,v.st_ctime_ns)
            if identity(before)!=identity(after) or identity(after)!=identity(current):raise ValueError('dataset_content_changed')
        if length!=evidence['length'] or count!=row['row_count'] or hasher.hexdigest()!=evidence['hash']:
            raise ValueError('dataset_content_changed')
        return length,count,hasher.hexdigest()

    def _replay(self, principal, key, fingerprint):
        index=self.datasets.root/'index.sqlite'
        if not index.is_file():return None
        if index.is_symlink():raise ValueError('dataset_store_unavailable')
        with closing(sqlite3.connect(index.as_uri()+'?mode=ro',uri=True)) as db:
            db.row_factory=sqlite3.Row
            if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='dataset_copy_receipt'").fetchone():return None
            row=db.execute('SELECT * FROM dataset_copy_receipt WHERE tenant=? AND recipient=? AND idem=?',
                           (principal.tenant_id,principal.account_id,key)).fetchone()
            if row is None:return None
            if row['fingerprint']!=fingerprint:raise ValueError('idempotency_conflict')
            return json.loads(row['receipt'])

    def accept_copy(self, grant_ref, expected_resource_version, folder_id, idempotency_key, principal,
                    *, cancel_event=None, deadline=None):
        self._active(principal);self._version(expected_resource_version);self._key(idempotency_key)
        fingerprint=digest({'grant':grant_ref,'version':expected_resource_version,'folder':folder_id})
        replay=self._replay(principal,idempotency_key,fingerprint)
        if replay is not None:return replay
        self.datasets._check(cancel_event,deadline)
        with self.datasets._db(cancel_event,deadline,check_after_yield=False) as db:
            self._tables(db)
            existing=db.execute('SELECT * FROM dataset_copy_receipt WHERE tenant=? AND recipient=? AND idem=?',
                (principal.tenant_id,principal.account_id,idempotency_key)).fetchone()
            if existing:
                if existing['fingerprint']!=fingerprint:raise ValueError('idempotency_conflict')
                return json.loads(existing['receipt'])
            grant=self._grant(db,grant_ref,principal)
            if grant['version']!=expected_resource_version:raise ValueError('dataset_version_changed')
            row=self._source_row(db,grant,principal)
            self._folder(principal,folder_id)
            cfg=self.datasets._configuration(principal)
            evidence=db.execute('SELECT length,hash FROM dataset_bytes WHERE tx=?',(row['id'],)).fetchone()
            if evidence is None:raise ValueError('dataset_content_changed')
            original_body=json.loads(row['body']);schema=self._schema(original_body['schema'])
            identifier=secrets.token_hex(16)
            body={'schema':schema,'plan':{'complete':True,'scope':{'kind':'dataset_snapshot'}},
                  'summary':{'row_count':row['row_count']},'save_plan':{
                  'name':original_body['save_plan']['name'],'location':'library.datasets','visibility':'private',
                  'tenant_id':principal.tenant_id,'owner_account_id':principal.account_id,
                  'retention_days':cfg['dataset_retention_days'],'folder_id':folder_id}}
            charge=evidence['length']+len(encode(body))
            if charge>cfg['dataset_temp_limit_bytes']:raise ValueError('quota_exceeded')
            db.new_resources.append(identifier)
            self.datasets._budget_update(principal,identifier,'dataset',charge*2,1,charge)
            staging=self.datasets._path(identifier);target=self.datasets._path(identifier,final=True)
            db.undo.append(lambda:self._rollback(identifier,principal))
            length,count,content_hash=self._copy_bytes(row,evidence,schema,staging,cancel_event,deadline)
            self.datasets._check(cancel_event,deadline)
            self._active(principal);self._folder(principal,folder_id)
            current_grant=self._grant(db,grant_ref,principal)
            self._source_row(db,current_grant,principal)
            latest=self.datasets._configuration(principal)
            body['save_plan']['retention_days']=latest['dataset_retention_days']
            charge=length+len(encode(body))
            if charge>latest['dataset_temp_limit_bytes']:raise ValueError('quota_exceeded')
            new_version=digest({'copy_id':identifier,'content_sha256':content_hash,'schema_digest':digest(schema),'origin_version':row['digest']})
            source_ref={'kind':'library_dataset_snapshot','dataset_id':identifier,'version':new_version}
            self.datasets._budget_update(principal,identifier,'dataset',charge,1,0,formal=True)
            self.datasets._check(cancel_event,deadline)
            os.replace(staging,target)
            received_at=stamp()
            expires=(datetime.fromisoformat(received_at)+timedelta(days=latest['dataset_retention_days'])).isoformat()
            db.execute('''INSERT INTO dataset_transaction
              (id,tenant,owner,idem,request_digest,digest,source_ref,source_hash,state,body,bytes,row_count,config_digest,created_at,expires_at,dataset_id)
              VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)''',
              (identifier,principal.tenant_id,principal.account_id,'share-copy-'+idempotency_key,
               fingerprint,new_version,encode(source_ref).decode(),content_hash,'committed',encode(body).decode(),
               charge,count,digest(latest),received_at,expires,identifier))
            db.execute('INSERT INTO dataset_bytes VALUES(?,?,?)',(identifier,length,content_hash))
            db.execute('INSERT INTO dataset_location VALUES(?,?,?,?)',(identifier,principal.tenant_id,principal.account_id,folder_id))
            db.execute('INSERT INTO dataset_copy_audit VALUES(?,?,?,?,?,?,?,?,?,?)',
              (identifier,principal.tenant_id,principal.account_id,grant_ref,row['id'],row['owner'],row['digest'],content_hash,received_at,encode(latest).decode()))
            receipt={'dataset_ref':identifier,'digest':new_version,'folder_id':folder_id,'expires_at':expires,'received_at':received_at,
                     'resource':{'kind':'library_dataset','provider':'resource-library','id':identifier,'version':new_version}}
            db.execute('INSERT INTO dataset_copy_receipt VALUES(?,?,?,?,?,?,?)',
                (principal.tenant_id,principal.account_id,idempotency_key,fingerprint,grant_ref,identifier,encode(receipt).decode()))
            def barrier():
                self.datasets._check(cancel_event,deadline)
                self._active(principal);self._folder(principal,folder_id)
                self._source_row(db,self._grant(db,grant_ref,principal),principal)
                final_policy=self.datasets._configuration(principal)
                if digest(final_policy)!=digest(latest):raise ValueError('configuration_changed')
                # Start retention at the actual successful publication barrier,
                # after source/folder/policy checks, not at the start of copying.
                published=stamp()
                final_expiry=(datetime.fromisoformat(published)+timedelta(days=final_policy['dataset_retention_days'])).isoformat()
                receipt.update(received_at=published,expires_at=final_expiry)
                db.execute('UPDATE dataset_transaction SET created_at=?,expires_at=? WHERE id=?',(published,final_expiry,identifier))
                db.execute('UPDATE dataset_copy_audit SET received_at=? WHERE copy_id=?',(published,identifier))
                db.execute('UPDATE dataset_copy_receipt SET receipt=? WHERE copy_id=?',(encode(receipt).decode(),identifier))
            db.before_commit.append(barrier)
            return receipt

    def _rollback(self, identifier, principal):
        try:
            self.datasets._remove_owned_object(identifier)
            self.datasets._remove_owned_object(identifier,final=True)
        except (OSError,ValueError):
            try:self.datasets._budget_transition(principal,identifier,'cleanup_pending')
            except Exception:pass  # Durable charged/pending receipt remains for maintenance.
            return
        try:self.datasets._budget_transition(principal,identifier,'release')
        except Exception:pass  # Response loss is replayed; physical deletion is already proven.
