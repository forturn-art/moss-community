"""Provider-owned ordinary-file grants; constructor APIs, never raw worker actions.

Copy publication is wired separately to the sole managed UploadService. These
proofs authorize no owner impersonation or public filesystem access.
"""
from contextlib import contextmanager
from datetime import datetime,timedelta,timezone
import base64
import fcntl
import os
import hashlib
import json
import secrets
import sqlite3

from dsh_plugin_runtime.host import require_principal
from dsh_plugin_runtime.audit_outbox import init_outbox, enqueue
from .file_access import FileAccessService


def digest(value):
    return hashlib.sha256(json.dumps(value,sort_keys=True,separators=(',',':')).encode()).hexdigest()


def stamp():return datetime.now(timezone.utc).isoformat()


class FileSharingService:
    def __init__(self,files,assets,directory,file_access,uploads=None,*,audit_prepare=None,audit_withdrawal=None,independent=False):
        self.files,self.assets,self.directory,self.access=files,assets,directory,file_access
        self.db_path=files.db_path
        self.stream=FileAccessService(files,assets,granted_record=self.resolve_read)
        self.uploads=uploads
        self.audit_prepare=audit_prepare
        self.audit_withdrawal=audit_withdrawal
        self.independent=independent
        self.access.readable_record=self.resolve_reference
        if uploads is not None:uploads.copy_publication=self._publish_copy

    @contextmanager
    def _db(self):
        db=sqlite3.connect(self.db_path,timeout=15);db.row_factory=sqlite3.Row
        try:
            if not self.independent:
                init_outbox(db)
            db.execute('BEGIN IMMEDIATE')
            db.execute('''CREATE TABLE IF NOT EXISTS file_share_grant(
              id TEXT PRIMARY KEY,tenant TEXT NOT NULL,owner TEXT NOT NULL,recipient TEXT NOT NULL,
              file_id TEXT NOT NULL,file_version INTEGER NOT NULL,sha256 TEXT NOT NULL,
              size INTEGER NOT NULL,name TEXT NOT NULL,content_type TEXT NOT NULL,
              typed_version TEXT NOT NULL,source_expires_at TEXT,state TEXT NOT NULL,
              idem TEXT NOT NULL,fingerprint TEXT NOT NULL,created_at TEXT NOT NULL,
              UNIQUE(tenant,owner,idem))''')
            if 'authorization_scope' not in {r[1] for r in db.execute('PRAGMA table_info(file_share_grant)')}:
                db.execute("ALTER TABLE file_share_grant ADD COLUMN authorization_scope TEXT NOT NULL DEFAULT 'explicit'")
            for column in ('share_audit_event_id','revoke_audit_event_id'):
                if column not in {r[1] for r in db.execute('PRAGMA table_info(file_share_grant)')}:
                    db.execute('ALTER TABLE file_share_grant ADD COLUMN '+column+' TEXT')

            db.execute('''CREATE TABLE IF NOT EXISTS file_copy_operation(
              id TEXT PRIMARY KEY,tenant TEXT NOT NULL,recipient TEXT NOT NULL,grant_ref TEXT NOT NULL,
              typed_version TEXT NOT NULL,folder_id TEXT,idem TEXT NOT NULL,fingerprint TEXT NOT NULL,
              upload_ref TEXT,state TEXT NOT NULL,receipt TEXT,created_at TEXT NOT NULL,
              UNIQUE(tenant,recipient,idem))''')
            db.execute('''CREATE TABLE IF NOT EXISTS file_share_operation_receipt(
                tenant TEXT NOT NULL,owner TEXT NOT NULL,file_id TEXT NOT NULL,
                operation TEXT NOT NULL,event_id TEXT NOT NULL,
                PRIMARY KEY(tenant,owner,file_id,operation))''')
            yield db;db.commit()
        except BaseException:
            db.rollback();raise
        finally:db.close()

    def _audit(self,db,p,action,file_id,operation_id,before,after,*,withdrawal=False):
        if self.independent:
            return None
        candidate={'category':'file','action':action,'operation_id':operation_id,
            'object_id':file_id,'before_version':before,'after_version':after,
            'phase':'finished','outcome':'success'}
        if withdrawal and callable(self.audit_withdrawal):
            return self.audit_withdrawal(db,candidate,p)
        if not callable(self.audit_prepare):raise ValueError('audit_receipt_unavailable')
        return enqueue(db,self.audit_prepare(candidate,p))

    @staticmethod
    def _version(row,state):
        return digest({'file':row['file_id'],'version':row['typed_version'],
                       'recipient':row['recipient'],'state':state})

    def _operation_result(self,row,column):
        if self.independent:
            return self._result(row)
        return {**self._result(row),'audit_event_id':row[column] if column in row.keys() else None}

    def _active(self,p,account_id=None):
        require_principal(p);account_id=account_id or p.account_id
        if self.directory is None:raise ValueError('file_share_service_not_ready')
        result=self.directory.validate_user(account_id,p)
        if not isinstance(result,dict) or result.get('id')!=account_id or result.get('active') is not True:
            raise ValueError('file_share_not_found')

    @staticmethod
    def _expiry(record):
        if not isinstance(record,dict):raise ValueError('file_share_not_found')
        if record.get('lifecycle')!='temporary':return None
        end=record.get('expires_at')
        if end:return end
        # Historical office temporaries use their existing 15-day last-use policy.
        try:
            used=datetime.fromisoformat(record['used_at'].replace('Z','+00:00'))
            if used.tzinfo is None:used=used.replace(tzinfo=timezone.utc)
        except (KeyError,ValueError,TypeError,AttributeError):raise ValueError('file_share_not_found') from None
        return (used+timedelta(days=15)).isoformat()

    @staticmethod
    def _due(end):
        if end is None:return False
        try:
            value=datetime.fromisoformat(end.replace('Z','+00:00'))
            if value.tzinfo is None:value=value.replace(tzinfo=timezone.utc)
        except (ValueError,TypeError,AttributeError):return True
        return value<=datetime.now(timezone.utc)

    @staticmethod
    def _result(row):
        return {'grant_ref':row['id'],'state':row['state'],
                'resource':{'kind':'library_file_grant','provider':'resource-library',
                            'id':row['id'],'version':row['typed_version']}}

    @staticmethod
    def _grant(db,ref,p,*,owner=False):
        if not isinstance(ref,str) or len(ref)!=32 or any(c not in '0123456789abcdef' for c in ref):
            raise ValueError('file_share_not_found')
        column='owner' if owner else 'recipient'
        row=db.execute(f'SELECT * FROM file_share_grant WHERE id=? AND tenant=? AND {column}=?',
                       (ref,p.tenant_id,p.account_id)).fetchone()
        if row is None:raise ValueError('file_share_not_found')
        return dict(row)

    def _source(self,grant,p,*,verify_bytes=False,cancel_event=None,deadline=None,catalog_db=None):
        self.access._check(cancel_event,deadline);self._active(p);self._active(p,grant['owner'])
        if grant['tenant']!=p.tenant_id or grant['state']!='active' or self._due(grant['source_expires_at']):
            raise ValueError('file_share_not_found')
        fid=grant['file_id'];tenant=grant['tenant'];owner=grant['owner']
        if catalog_db is None:
            if self.files.is_access_barred_for_owner(tenant,owner,fid):raise ValueError('file_share_not_found')
            row=self.files.file_status_for_owner(tenant,owner,fid)
        else:
            owned=catalog_db.execute('SELECT 1 FROM file WHERE id=? AND tenant=? AND owner_account_id=?',
                (fid,tenant,owner)).fetchone()
            if not owned:raise ValueError('file_share_not_found')
            barred=catalog_db.execute('''SELECT 1 FROM file_access_barrier b
                JOIN file_access_operation o ON o.operation_id=b.operation_id
                WHERE b.file_id=? AND b.tenant=? AND b.owner_account_id=?
                AND o.state IN ('pending','deleted')''',(fid,tenant,owner)).fetchone()
            if barred:raise ValueError('file_share_not_found')
            row=self.files._engine._file_status_in_snapshot(catalog_db,fid,datetime.now(timezone.utc))
        if grant.get('authorization_scope')=='tenant' and (not row or not row.get('shared')):raise ValueError('file_share_not_found')
        if (not row or row.get('lifecycle') not in ('saved','temporary')
                or self._due(self._expiry(row))
                or (row.get('name'),row.get('size_bytes'),row.get('version',1))!=
                   (grant['name'],grant['size'],grant['file_version'])
                or row.get('content_hash') not in (None,grant['sha256'])):
            raise ValueError('file_share_not_found')
        if row.get('source')=='public_service:library_assets':
            with self.assets._read_db(cancel_event=cancel_event,deadline=deadline) as assets:
                proof=assets.execute("SELECT * FROM asset_transaction WHERE file_ref=? AND tenant=? AND owner=?",
                                     (fid,tenant,owner)).fetchone()
                pending=assets.execute("SELECT 1 FROM asset_rename_operation WHERE file_ref=? AND tenant=? AND owner=? AND state='pending'",
                                       (fid,tenant,owner)).fetchone()
                deleting=assets.execute("SELECT 1 FROM asset_delete_journal WHERE file_ref=? AND tenant=? AND owner=? AND state!='deleted'",
                                        (fid,tenant,owner)).fetchone()
                if (proof is None or proof['state']!='committed' or pending or deleting
                        or (proof['file_version'],proof['expected_size'],proof['expected_sha256'],proof['name'])!=
                           (grant['file_version'],grant['size'],grant['sha256'],grant['name'])):
                    raise ValueError('file_share_not_found')
        if verify_bytes and not self.files._verify_managed_bytes(fid,grant['name'],grant['size'],grant['sha256']):
            raise ValueError('file_share_not_found')
        self.access._check(cancel_event,deadline)
        if verify_bytes:
            return self._source(grant,p,cancel_event=cancel_event,deadline=deadline,catalog_db=catalog_db)
        return {**row,'content_hash':grant['sha256']}

    def share(self,file_ref,recipient_id,expected_resource_version,p,*,idempotency_key):
        if not isinstance(recipient_id,str) or not 1<=len(recipient_id)<=200:raise ValueError('file_share_not_found')
        self._active(p);self._active(p,recipient_id)
        if not isinstance(idempotency_key,str) or not 1<=len(idempotency_key)<=200:
            raise ValueError('idempotency_key_required')
        info=self.access.invoke({'action':'describe','file_ref':file_ref},p)
        version=digest({'file_id':file_ref,'file_version':info['version'],'sha256':info['sha256']})
        if version!=expected_resource_version:raise ValueError('file_version_changed')
        fingerprint=digest({'file':file_ref,'version':version,'recipient':recipient_id})
        record=self.files.file_status(p,file_ref)
        with self._db() as db:
            old=db.execute('SELECT * FROM file_share_grant WHERE tenant=? AND owner=? AND idem=?',
                           (p.tenant_id,p.account_id,idempotency_key)).fetchone()
            if old:
                if old['fingerprint']!=fingerprint:raise ValueError('idempotency_conflict')
                return self._operation_result(old,'share_audit_event_id')
            ref=secrets.token_hex(16)
            values=(ref,p.tenant_id,p.account_id,recipient_id,file_ref,info['version'],info['sha256'],
                    info['total_bytes'],info['name'],info['content_type'],version,self._expiry(record),
                    'active',idempotency_key,fingerprint,stamp())
            db.execute('INSERT INTO file_share_grant(id,tenant,owner,recipient,file_id,file_version,sha256,size,name,content_type,typed_version,source_expires_at,state,idem,fingerprint,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',values)
            row=dict(db.execute('SELECT * FROM file_share_grant WHERE id=?',(ref,)).fetchone())
            self._source(row,p,verify_bytes=True,catalog_db=db)
            self._active(p,recipient_id)
            event_id=self._audit(db,p,'file.share',file_ref,'share-'+ref,'none',self._version(row,'active'))
            db.execute('UPDATE file_share_grant SET share_audit_event_id=? WHERE id=?',(event_id,ref))
            row['share_audit_event_id']=event_id
            return self._operation_result(row,'share_audit_event_id')

    @staticmethod
    def legacy_decision(request,facts,principal):
        """Pure legacy-index policy. Root retains private stores and every write."""
        from dsh_plugin_runtime.public_services import validate_rule_dto
        value=validate_rule_dto({'schema_version':1,'action':'legacy_file_plan','request':request,'facts':facts})
        request=value['request'];facts=value['facts'];method=request.get('action')
        fields={'share':{'action','file_id','recipient_ids'},'copy':{'action','file_id'},'revoke':{'action','file_id'}}
        if (method not in fields or set(request)!=fields[method] or not isinstance(request['file_id'],str)
            or not 1<=len(request['file_id'])<=200 or set(facts)!={'file','recipients','copy'}):raise ValueError('invalid_legacy_file_plan')
        file=facts['file'];recipients=facts['recipients'];copy=facts['copy']
        if (type(file) is not dict or set(file)!={'file_id','owner','accessible','source_exists'}
            or file['file_id']!=request['file_id'] or any(type(file[key]) is not bool for key in ('owner','accessible','source_exists'))
            or type(recipients) is not list):raise ValueError('invalid_legacy_file_plan')
        if method=='share':
            if copy is not None:raise ValueError('invalid_legacy_file_plan')
            ids=request['recipient_ids']
            if (type(ids) is not list or not 1<=len(ids)<=1000
                or any(not isinstance(item,str) or not item.strip() or len(item)>200 for item in ids)):
                return {'error_code':'invalid_recipients'}
            if len(recipients)!=len(ids) or any(type(row) is not dict or set(row)!={'id','active'}
                    or row['id']!=item or type(row['active']) is not bool for row,item in zip(recipients,ids)):
                raise ValueError('invalid_legacy_file_plan')
            if not file['owner']:return {'error_code':'forbidden'}
            if not all(row['active'] for row in recipients):return {'error_code':'invalid_recipient'}
            return {'mode':'share_grant','file_id':file['file_id'],'recipient_ids':list(dict.fromkeys(ids))}
        if recipients:raise ValueError('invalid_legacy_file_plan')
        if method=='revoke':
            if copy is not None:raise ValueError('invalid_legacy_file_plan')
            return {'mode':'revoke_grants','file_id':file['file_id']} if file['owner'] else {'error_code':'forbidden'}
        keys={'size_bytes','duplicate_id','duplicate_valid','quota_count','quota_size_bytes','count_limit','size_limit_bytes'}
        if (type(copy) is not dict or set(copy)!=keys or type(copy['duplicate_valid']) is not bool
            or any(type(copy[key]) is not int or copy[key]<0 for key in ('size_bytes','quota_count','quota_size_bytes'))
            or any(copy[key] is not None and (type(copy[key]) is not int or copy[key]<0) for key in ('count_limit','size_limit_bytes'))
            or copy['duplicate_id'] is not None and (not isinstance(copy['duplicate_id'],str) or not 1<=len(copy['duplicate_id'])<=200)):
            raise ValueError('invalid_legacy_file_plan')
        if not file['accessible']:return {'error_code':'forbidden'}
        if not file['source_exists']:return {'error_code':'source_missing'}
        if copy['duplicate_id'] is not None and copy['duplicate_valid']:
            return {'mode':'copy_duplicate','file_id':file['file_id'],'copy_id':copy['duplicate_id']}
        if (copy['count_limit'] is not None and copy['quota_count']+1>copy['count_limit']
            or copy['size_limit_bytes'] is not None and copy['quota_size_bytes']+copy['size_bytes']>copy['size_limit_bytes']):
            return {'error_code':'quota_exceeded'}
        return {'mode':'copy_publish','file_id':file['file_id']}

    def legacy_request(self,request,p,*,cancel_event=None):
        """Constructor dispatch behind the root-bound ORIGINAL service authority."""
        method=request['action'];fid=request['file_id'];self._active(p)
        if method=='share':
            recipients=request['recipient_ids']
            if not isinstance(recipients,list) or not recipients or any(not isinstance(r,str) or not r.strip() for r in recipients):raise ValueError('invalid_recipients')
            recipients=list(dict.fromkeys(recipients))
            for recipient in recipients:self._active(p,recipient)
            self.files.catalog.get_file(p,fid)
            info=self.access.invoke({'action':'describe','file_ref':fid},p,cancel_event=cancel_event)
            version=info['resource']['version'];record=self.files.file_status(p,fid)
            with self._db() as db:
                before=[tuple(r) for r in db.execute("SELECT id,typed_version FROM file_share_grant WHERE tenant=? AND owner=? AND file_id=? AND state='active' ORDER BY id",(p.tenant_id,p.account_id,fid))]
                inserted=[]
                for recipient in recipients:
                    existing=db.execute("SELECT * FROM file_share_grant WHERE tenant=? AND owner=? AND recipient=? AND file_id=? AND typed_version=? AND state='active' AND authorization_scope='explicit'",(p.tenant_id,p.account_id,recipient,fid,version)).fetchone()
                    if existing is not None:continue
                    ref=secrets.token_hex(16);inserted.append(ref)
                    db.execute('INSERT INTO file_share_grant(id,tenant,owner,recipient,file_id,file_version,sha256,size,name,content_type,typed_version,source_expires_at,state,idem,fingerprint,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                        (ref,p.tenant_id,p.account_id,recipient,fid,info['version'],info['sha256'],info['total_bytes'],info['name'],info['content_type'],version,self._expiry(record),'active','legacy-service-'+ref,digest({'file':fid,'version':version,'recipient':recipient}),stamp()))
                row=dict(db.execute("SELECT * FROM file_share_grant WHERE tenant=? AND owner=? AND file_id=? AND state='active' LIMIT 1",(p.tenant_id,p.account_id,fid)).fetchone())
                self._source(row,p,verify_bytes=True,catalog_db=db,cancel_event=cancel_event)
                for recipient in recipients:self._active(p,recipient)
                if inserted:
                    after=[tuple(r) for r in db.execute("SELECT id,typed_version FROM file_share_grant WHERE tenant=? AND owner=? AND file_id=? AND state='active' ORDER BY id",(p.tenant_id,p.account_id,fid))]
                    event_id=self._audit(db,p,'file.share',fid,'legacy-share-'+secrets.token_hex(16),digest(before),digest(after))
                    db.executemany('UPDATE file_share_grant SET share_audit_event_id=? WHERE id=?',[(event_id,ref) for ref in inserted])
                all_recipients=[r[0] for r in db.execute("SELECT DISTINCT recipient FROM file_share_grant WHERE tenant=? AND owner=? AND file_id=? AND state='active' AND authorization_scope='explicit' ORDER BY recipient",(p.tenant_id,p.account_id,fid))]
                associations=[dict(r) for r in db.execute("SELECT recipient,share_audit_event_id FROM file_share_grant WHERE tenant=? AND owner=? AND file_id=? AND state='active' AND typed_version=? AND authorization_scope='explicit'",(p.tenant_id,p.account_id,fid,version))]
                event_ids=sorted({r['share_audit_event_id'] for r in associations if r['recipient'] in recipients and r['share_audit_event_id']})
            return {'ok':True,'file_id':fid,'recipients':all_recipients,'audit_event_ids':event_ids}
        if method=='revoke':
            self.files.catalog.get_file(p,fid);self._active(p)
            with self._db() as db:
                active=[tuple(r) for r in db.execute("SELECT id,typed_version FROM file_share_grant WHERE tenant=? AND owner=? AND file_id=? AND state='active' ORDER BY id",(p.tenant_id,p.account_id,fid))]
                if active:
                    db.execute("UPDATE file_share_grant SET state='revoked' WHERE tenant=? AND owner=? AND file_id=? AND state='active'",(p.tenant_id,p.account_id,fid))
                    self._active(p)
                    event_id=self._audit(db,p,'file.revoke',fid,'legacy-revoke-'+secrets.token_hex(16),digest(active),digest({'revoked':[r[0] for r in active]}),withdrawal=True)
                    db.executemany('UPDATE file_share_grant SET revoke_audit_event_id=? WHERE id=?',[(event_id,r[0]) for r in active])
                    db.execute("INSERT INTO file_share_operation_receipt VALUES (?,?,?,'legacy_revoke',?) ON CONFLICT(tenant,owner,file_id,operation) DO UPDATE SET event_id=excluded.event_id",(p.tenant_id,p.account_id,fid,event_id))
                previous=db.execute("SELECT event_id FROM file_share_operation_receipt WHERE tenant=? AND owner=? AND file_id=? AND operation='legacy_revoke'",(p.tenant_id,p.account_id,fid)).fetchone()
            return {'ok':True,'file_id':fid,'audit_event_ids':[previous[0]] if previous else []}
        if method!='copy':raise ValueError('invalid_file_share_action')
        info=self.access.invoke({'action':'describe','file_ref':fid},p,cancel_event=cancel_event)
        with self._db() as db:
            raw=db.execute('SELECT * FROM file WHERE id=? AND tenant=?',(fid,p.tenant_id)).fetchone()
            if raw is None:raise ValueError('file_not_found')
            row=dict(raw)
            if row['owner_account_id']==p.account_id:
                own=True;grant=None
            else:
                own=False
                grant=db.execute("SELECT * FROM file_share_grant WHERE tenant=? AND recipient=? AND file_id=? AND typed_version=? AND state='active' ORDER BY created_at DESC,id DESC LIMIT 1",(p.tenant_id,p.account_id,fid,info['resource']['version'])).fetchone()
                if grant is None:
                    if not row['shared']:raise ValueError('file_share_not_found')
                    # Derived conditional read authority, never an owner Principal.
                    ref=secrets.token_hex(16);record=self.files.file_status_for_owner(p.tenant_id,row['owner_account_id'],fid)
                    db.execute('INSERT INTO file_share_grant(id,tenant,owner,recipient,file_id,file_version,sha256,size,name,content_type,typed_version,source_expires_at,state,idem,fingerprint,created_at,authorization_scope) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                        (ref,p.tenant_id,row['owner_account_id'],p.account_id,fid,info['version'],info['sha256'],info['total_bytes'],info['name'],info['content_type'],info['resource']['version'],self._expiry(record),'active','tenant-copy-'+ref,digest({'file':fid,'recipient':p.account_id}),stamp(),'tenant'))
                    grant=db.execute('SELECT * FROM file_share_grant WHERE id=?',(ref,)).fetchone()
                grant=dict(grant);self._source(grant,p,catalog_db=db,cancel_event=cancel_event)
        if own:
            status=self.files.file_status(p,fid)
            if status['lifecycle']!='saved':
                self.uploads.save(p,file_ref=fid,expected_version=info['version'],idempotency_key='legacy-own-copy-'+fid)
            return {'ok':True,'copy_id':fid,'name':info['name'],'owner':p.account_id,'duplicate':True}
        copied=self.receive(grant['id'],p,expected_resource_version=grant['typed_version'],folder_id=None,
            idempotency_key='legacy-copy-'+digest({'file':fid,'recipient':p.account_id,'version':grant['typed_version']}),cancel_event=cancel_event)
        return {'ok':True,'copy_id':copied['file_ref'],'name':info['name'],'owner':p.account_id}

    def resolve_reference(self,file_ref,p,*,cancel_event=None,deadline=None):
        """Resolve old fid links through current owned metadata or exact grants.

        No owner Principal is created. This internal resolver supplies readonly
        records to the byte reader; it grants no catalog mutation or RPC proof.
        """
        self.access._check(cancel_event,deadline);self._active(p)
        with self._db() as db:
            raw=db.execute('SELECT * FROM file WHERE id=? AND tenant=?',(file_ref,p.tenant_id)).fetchone()
            if raw is None:raise ValueError('file_not_found')
            row=dict(raw)
            if row['owner_account_id']==p.account_id:return None
            if row['shared']:
                self._active(p,row['owner_account_id'])
                record=self.files.file_status_for_owner(p.tenant_id,row['owner_account_id'],file_ref)
                if not record:raise ValueError('file_not_found')
                # Same source/version/lifecycle/asset barriers as a durable grant.
                proof={'tenant':p.tenant_id,'owner':row['owner_account_id'],'state':'active',
                    'source_expires_at':self._expiry(record),'file_id':file_ref,
                    'name':record['name'],'size':record['size_bytes'],'file_version':record.get('version',1),
                    'sha256':record.get('content_hash')}
                if not isinstance(proof['sha256'],str):raise ValueError('file_not_found')
                return {**self._source(proof,p,catalog_db=db,cancel_event=cancel_event,deadline=deadline),
                        '_read_authority':'tenant-shared'}
            grant=db.execute("SELECT * FROM file_share_grant WHERE tenant=? AND recipient=? AND file_id=? AND state='active' ORDER BY created_at,id LIMIT 1",
                             (p.tenant_id,p.account_id,file_ref)).fetchone()
            if grant is None:raise ValueError('file_not_found')
            grant=dict(grant)
            return {**self._source(grant,p,catalog_db=db,cancel_event=cancel_event,deadline=deadline),
                    '_read_authority':grant['id']}

    def resolve_read(self,grant_ref,p,*,cancel_event=None,deadline=None):
        self._active(p)
        with self._db() as db:
            grant=self._grant(db,grant_ref,p)
            return self._source(grant,p,cancel_event=cancel_event,deadline=deadline,catalog_db=db)

    def validate_grant(self,grant_ref,recipient_id,p,expected_resource_version=None):
        if not isinstance(recipient_id,str) or not 1<=len(recipient_id)<=200:raise ValueError('file_share_not_found')
        self._active(p);self._active(p,recipient_id)
        with self._db() as db:
            grant=self._grant(db,grant_ref,p,owner=True)
            if grant['recipient']!=recipient_id:raise ValueError('file_share_not_found')
            if expected_resource_version is not None and grant['typed_version']!=expected_resource_version:
                raise ValueError('file_version_changed')
            self._source(grant,p,verify_bytes=True,catalog_db=db)
            self._active(p,recipient_id)
            return {'resource':self._result(grant)['resource'],'recipient_id':recipient_id,
                    'version':grant['typed_version'],'expires_at':grant['source_expires_at']}

    def describe(self,grant_ref,p):
        self._active(p)
        with self._db() as db:
            grant=self._grant(db,grant_ref,p)
            self._source(grant,p,verify_bytes=True,catalog_db=db)
            self._active(p)
            return {**self._result(grant),'name':grant['name'],'content_type':grant['content_type'],
                    'total_bytes':grant['size'],'expires_at':grant['source_expires_at']}

    def list_explicit(self,p,direction,offset):
        self._active(p)
        target='recipient' if direction=='inbox' else 'owner'
        with self._db() as db:
            rows=db.execute(f'''SELECT g.*, EXISTS(SELECT 1 FROM file_copy_operation c
                WHERE c.tenant=g.tenant AND c.recipient=g.recipient AND c.grant_ref=g.id
                AND c.state='complete') AS copied FROM file_share_grant g
                WHERE g.tenant=? AND g.{target}=? AND authorization_scope='explicit'
                ORDER BY g.created_at DESC,g.id DESC LIMIT 51 OFFSET ?''',
                (p.tenant_id,p.account_id,offset)).fetchall()
        result=[]
        for row in rows[:50]:
            state='expired' if row['state']=='active' and self._due(row['source_expires_at']) else row['state']
            result.append({**self._result(row),'state':state,'name':row['name'],'total_bytes':row['size'],
                           'created_at':row['created_at'],'copied':bool(row['copied']),
                           'peer_account_id':row['owner' if direction=='inbox' else 'recipient']})
        return {'items':result,'next_offset':offset+50 if len(rows)>50 and offset<10000 else None}

    def revoke(self,grant_ref,p):
        self._active(p)
        with self._db() as db:
            grant=self._grant(db,grant_ref,p,owner=True)
            if grant['state']=='revoked':return self._operation_result(grant,'revoke_audit_event_id')
            before=self._version(grant,grant['state'])
            db.execute("UPDATE file_share_grant SET state='revoked' WHERE id=?",(grant_ref,))
            grant['state']='revoked'
            event_id=self._audit(db,p,'file.revoke',grant['file_id'],'revoke-'+grant_ref,
                                 before,self._version(grant,'revoked'),withdrawal=True)
            db.execute('UPDATE file_share_grant SET revoke_audit_event_id=? WHERE id=?',(event_id,grant_ref))
            grant['revoke_audit_event_id']=event_id
            return self._operation_result(grant,'revoke_audit_event_id')


    @contextmanager
    def _copy_lease(self,operation):
        self.assets._prepare_root()
        path=self.assets.root/('file-copy-'+operation+'.lock')
        fd=os.open(path,os.O_RDWR|os.O_CREAT|getattr(os,'O_NOFOLLOW',0),0o600)
        try:
            try:fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
            except BlockingIOError:raise ValueError('file_copy_busy') from None
            yield
        finally:os.close(fd)

    def _publish_copy(self,db,upload,p,*,cancel_event=None,deadline=None):
        """Trusted callback within the catalog transaction that opens the barrier."""
        self.access._check(cancel_event,deadline);self._active(p)
        op=db.execute('SELECT * FROM file_copy_operation WHERE id=? AND tenant=? AND recipient=?',
                      (upload['copy_binding'],p.tenant_id,p.account_id)).fetchone()
        if op is None or op['upload_ref']!=upload['upload_ref'] or op['state']!='pending':
            raise ValueError('file_copy_not_found')
        grant=self._grant(db,op['grant_ref'],p)
        if grant['typed_version']!=op['typed_version']:raise ValueError('file_version_changed')
        self._source(grant,p,verify_bytes=True,cancel_event=cancel_event,deadline=deadline,catalog_db=db)
        if (grant['name'],grant['size'],grant['sha256'],op['folder_id'])!=(
                upload['name'],upload['expected_size'],upload['expected_sha256'],upload['folder_id']):
            raise ValueError('file_copy_changed')
        if op['folder_id'] is not None and db.execute(
                'SELECT 1 FROM folder WHERE id=? AND tenant=? AND owner_account_id=?',
                (op['folder_id'],p.tenant_id,p.account_id)).fetchone() is None:
            raise ValueError('folder_not_found')
        # Actor checks are last, after potentially long hash verification.
        self.assets._assert_current_budget(p)
        self._active(p);self._active(p,grant['owner']);self.access._check(cancel_event,deadline)
        receipt={'copy_ref':op['id'],'file_ref':upload['file_ref'],'version':1,
                 'sha256':grant['sha256'],'total_bytes':grant['size'],'folder_id':op['folder_id'],
                 'lifecycle':'saved','grant_ref':grant['id'],'resource_version':grant['typed_version'],
                 'resource':{'kind':'library_file','provider':'resource-library','id':upload['file_ref'],
                     'version':digest({'file_id':upload['file_ref'],'file_version':1,'sha256':grant['sha256']})}}
        db.execute("UPDATE file_copy_operation SET state='complete',receipt=? WHERE id=?",
                   (json.dumps(receipt,sort_keys=True,separators=(',',':')),op['id']))

    def receive(self,grant_ref,p,*,expected_resource_version,folder_id,idempotency_key,
                cancel_event=None,deadline=None):
        """Explicit recipient copy; streaming bytes remain hidden until durable receipt."""
        self._active(p);self.access._check(cancel_event,deadline)
        if self.uploads is None:raise ValueError('file_copy_service_not_ready')
        if not isinstance(idempotency_key,str) or not 1<=len(idempotency_key)<=200:
            raise ValueError('idempotency_key_required')
        if folder_id is not None:self.files.get_folder(p,folder_id)
        fingerprint=digest({'grant':grant_ref,'version':expected_resource_version,'folder':folder_id})
        with self._db() as db:
            op=db.execute('SELECT * FROM file_copy_operation WHERE tenant=? AND recipient=? AND idem=?',
                          (p.tenant_id,p.account_id,idempotency_key)).fetchone()
            if op is not None:
                if op['fingerprint']!=fingerprint:raise ValueError('idempotency_conflict')
            else:
                grant=self._grant(db,grant_ref,p)
                if grant['typed_version']!=expected_resource_version:raise ValueError('file_version_changed')
                self._source(grant,p,catalog_db=db)
                ref=secrets.token_hex(16)
                db.execute("INSERT INTO file_copy_operation VALUES(?,?,?,?,?,?,?,?,NULL,'pending',NULL,?)",
                           (ref,p.tenant_id,p.account_id,grant_ref,expected_resource_version,folder_id,
                            idempotency_key,fingerprint,stamp()))
                op=db.execute('SELECT * FROM file_copy_operation WHERE id=?',(ref,)).fetchone()
            op=dict(op)
        with self._copy_lease(op['id']):
            with self._db() as db:
                op=dict(db.execute('SELECT * FROM file_copy_operation WHERE id=?',(op['id'],)).fetchone())
                if op['state']=='complete':return json.loads(op['receipt'])
                if op['state']!='pending':raise ValueError('file_copy_failed')
                grant=self._grant(db,grant_ref,p);self._source(grant,p,catalog_db=db)
            with self.uploads._for_copy(op['id']):
                try:
                    value=self.uploads.begin(p,name=grant['name'],content_type=grant['content_type'],
                        size_bytes=grant['size'],content_sha256=grant['sha256'],folder_id=folder_id,
                        idempotency_key='copy-'+op['id'],save_original=True,
                        cancel_event=cancel_event,deadline=deadline)
                    with self._db() as db:
                        db.execute('UPDATE file_copy_operation SET upload_ref=? WHERE id=? AND state=?',
                                   (value['upload_ref'],op['id'],'pending'))
                    # Retry replays bounded chunks against persisted bytes, never trusts an offset alone.
                    if value['state']=='uploading':
                        offset=0
                        def append(chunk):
                            nonlocal offset,value
                            value=self.uploads.append(p,upload_ref=value['upload_ref'],offset=offset,
                                content_base64=base64.b64encode(chunk).decode(),
                                cancel_event=cancel_event,deadline=deadline)
                            offset+=len(chunk)
                        self.stream.stream_granted_file(grant_ref,p,append,cancel_event=cancel_event,deadline=deadline)
                        value=self.uploads.seal(p,upload_ref=value['upload_ref'],expected_version=value['version'],
                                               cancel_event=cancel_event,deadline=deadline)
                    self.uploads.publish(p,upload_ref=value['upload_ref'],expected_version=value['version'],
                        idempotency_key='copy-publish-'+op['id'],cancel_event=cancel_event,deadline=deadline)
                    with self._db() as db:
                        done=db.execute('SELECT state,receipt FROM file_copy_operation WHERE id=?',(op['id'],)).fetchone()
                        if done is None or done['state']!='complete':raise ValueError('file_copy_unverified')
                        return json.loads(done['receipt'])
                except Exception:
                    # A completed catalog proof survives a lost upload reply. Never delete that copy.
                    with self._db() as db:
                        current=db.execute('SELECT state FROM file_copy_operation WHERE id=?',(op['id'],)).fetchone()
                    if current is not None and current['state']=='pending':
                        try:
                            with self.uploads._db() as db:
                                staged=db.execute('SELECT * FROM upload_transaction WHERE tenant=? AND owner=? AND copy_binding=?',
                                                  (p.tenant_id,p.account_id,op['id'])).fetchone()
                            if staged is not None and staged['state'] in ('uploading','sealed','publishing','cleanup_pending'):
                                cancelled=self.uploads.cancel(p,upload_ref=staged['upload_ref'],expected_version=staged['version'],
                                                              idempotency_key='copy-cancel-'+op['id'])
                                if cancelled['state']=='cancelled':
                                    with self._db() as db:db.execute("UPDATE file_copy_operation SET state='failed' WHERE id=? AND state='pending'",(op['id'],))
                        except (ValueError,OSError,sqlite3.Error):
                            # Existing upload cleanup journal/lease recovers verified deletion and release.
                            pass
                    raise
