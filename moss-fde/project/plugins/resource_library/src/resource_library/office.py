"""Office provenance and publication bound to the library's sole byte writer.

Constructor-only facade for the first new-artifact chain. Parent-version editing
and public host assembly are deliberately not exposed by this stage.
"""
from contextlib import contextmanager
import json
import secrets
import sqlite3
import time

from dsh_plugin_runtime.host import require_principal
from .uploads import _canonical, _digest, _IDEMPOTENCY, _stamp
from .file_access import _SHA256, _FILE_ID


class OfficeService:
    def __init__(self, uploads):
        self.uploads=uploads
        self.files=uploads.files
        uploads.office_publication=self._publish

    @contextmanager
    def _db(self):
        with self.files._lock,self.files._engine._lifecycle_db() as db:
            db.execute('''CREATE TABLE IF NOT EXISTS office_operation(
                id TEXT PRIMARY KEY,tenant TEXT NOT NULL,owner TEXT NOT NULL,
                idempotency_key TEXT NOT NULL,fingerprint TEXT NOT NULL,
                conversation_id TEXT NOT NULL,metadata TEXT NOT NULL,
                upload_ref TEXT,state TEXT NOT NULL,receipt TEXT,
                created_at TEXT NOT NULL,updated_at TEXT NOT NULL,
                UNIQUE(tenant,owner,idempotency_key))''')
            db.execute('''CREATE TABLE IF NOT EXISTS office_lineage(
                office_ref TEXT PRIMARY KEY,tenant TEXT NOT NULL,owner TEXT NOT NULL,
                artifact_ref TEXT NOT NULL,artifact_version INTEGER,file_ref TEXT UNIQUE,
                parent_office_ref TEXT,parent_file_id TEXT,parent_file_version INTEGER,parent_sha256 TEXT,
                UNIQUE(tenant,owner,artifact_ref,artifact_version))''')
            yield db

    @staticmethod
    def _lineage(db, row):
        lineage=db.execute('SELECT * FROM office_lineage WHERE office_ref=?',(row['id'],)).fetchone()
        if lineage is None and row['state']=='complete':
            receipt=json.loads(row['receipt'])
            if (receipt.get('parent_file_id') is not None or receipt.get('artifact_ref',row['id'])!=row['id']
                    or receipt.get('artifact_version',1)!=1):raise ValueError('office_lineage_missing')
            db.execute('INSERT INTO office_lineage VALUES(?,?,?,?,?,?,NULL,NULL,NULL,NULL)',
                (row['id'],row['tenant'],row['owner'],row['id'],1,receipt['file_ref']))
            lineage=db.execute('SELECT * FROM office_lineage WHERE office_ref=?',(row['id'],)).fetchone()
        return dict(lineage) if lineage else None

    def begin(self, principal, *, name, content_type, size_bytes, content_sha256,
              conversation_id, metadata, idempotency_key, cancel_event=None, deadline=None,
              parent_office_ref=None, parent_file_id=None,
              expected_parent_file_version=None, expected_parent_sha256=None):
        p=require_principal(principal)
        self.uploads._check(cancel_event,deadline)
        self.uploads.assets._active_owner(p)
        if (not isinstance(conversation_id,str) or not 1<=len(conversation_id)<=128
                or type(metadata) is not dict or set(metadata)-{'format','render_status','formula_status','workbook_check','sources','method','title','summary','conversation_id','data_scope','parent_id','data_ref','query','query_meta','document_table_rows','statistics_bindings','consumed_data_refs','expected_pages','expected_pages_source','content_hash','document_review','returned_rows','total_rows'}
                or metadata.get('format') not in ('docx','xlsx')
                or not isinstance(name,str) or not name.endswith('.'+metadata['format'])
                or not isinstance(idempotency_key,str) or not _IDEMPOTENCY.fullmatch(idempotency_key)):
            raise ValueError('invalid_office_request')
        if 'expected_pages_source' in metadata:
            self._page_source(metadata['expected_pages_source'], metadata.get('expected_pages'), 'invalid_office_request')
        # JSON data only; immutable provenance has a bounded persisted footprint.
        try:encoded=_canonical(metadata)
        except (TypeError,ValueError,OverflowError):raise ValueError('invalid_office_request') from None
        if len(encoded)>65536:raise ValueError('invalid_office_request')
        self.uploads._validate(name,content_type,size_bytes,content_sha256,idempotency_key,'ordinary',False,None)
        parent=None
        parent_values=(parent_office_ref,parent_file_id,expected_parent_file_version,expected_parent_sha256)
        if any(value is not None for value in parent_values):
            if (not isinstance(parent_office_ref,str) or not isinstance(parent_file_id,str)
                    or not _FILE_ID.fullmatch(parent_file_id)
                    or type(expected_parent_file_version) is not int or expected_parent_file_version<1
                    or not isinstance(expected_parent_sha256,str) or not _SHA256.fullmatch(expected_parent_sha256)):
                raise ValueError('invalid_office_parent')
        identity={'name':name,'content_type':content_type,'size':size_bytes,
            'sha256':content_sha256,'conversation_id':conversation_id,'metadata':metadata}
        if any(value is not None for value in parent_values):identity['parent']={'office_ref':parent_office_ref,'file_ref':parent_file_id,
            'file_version':expected_parent_file_version,'sha256':expected_parent_sha256}
        fingerprint=_digest(identity)
        with self._db() as db:
            previous=db.execute('SELECT * FROM office_operation WHERE tenant=? AND owner=? AND idempotency_key=?',
                (p.tenant_id,p.account_id,idempotency_key)).fetchone()
            if previous is not None and previous['fingerprint']!=fingerprint:raise ValueError('idempotency_conflict')
        if previous is not None and previous['state']=='complete':
            # Recover the child's own completed result, independent of whether
            # its parent still exists. Current child access is still mandatory.
            self.describe(previous['id'],p,cancel_event=cancel_event,deadline=deadline)
            with self.uploads._for_office(previous['id']):
                result=self.uploads.begin(p,name=name,content_type=content_type,size_bytes=size_bytes,
                    content_sha256=content_sha256,idempotency_key='office-upload-'+previous['id'],
                    cancel_event=cancel_event,deadline=deadline)
            return {'office_ref':previous['id'],**result}
        if any(value is not None for value in parent_values):
            parent=self._owned(parent_office_ref,p)
            if parent['state']!='complete' or json.loads(parent['receipt'])['file_ref']!=parent_file_id:
                raise ValueError('office_parent_not_found')
            info=self.uploads.file_access.describe_for_metadata(parent_file_id,p,
                cancel_event=cancel_event,deadline=deadline)
            if info['version']!=expected_parent_file_version or info['sha256']!=expected_parent_sha256:
                raise ValueError('office_parent_changed')
        with self._db() as db:
            row=db.execute('SELECT * FROM office_operation WHERE tenant=? AND owner=? AND idempotency_key=?',
                           (p.tenant_id,p.account_id,idempotency_key)).fetchone()
            if row is None:
                binding=secrets.token_hex(16);stamp=_stamp()
                db.execute("INSERT INTO office_operation VALUES(?,?,?,?,?,?,?,NULL,'pending',NULL,?,?)",
                           (binding,p.tenant_id,p.account_id,idempotency_key,fingerprint,conversation_id,encoded.decode(),stamp,stamp))
            else:
                if row['fingerprint']!=fingerprint:raise ValueError('idempotency_conflict')
                binding=row['id']
            if row is not None and row['state']=='complete':self._lineage(db,row)
            if db.execute('SELECT 1 FROM office_lineage WHERE office_ref=?',(binding,)).fetchone() is None:
                artifact=self._lineage(db,parent)['artifact_ref'] if parent else binding
                db.execute('INSERT INTO office_lineage VALUES(?,?,?,?,NULL,NULL,?,?,?,?)',
                    (binding,p.tenant_id,p.account_id,artifact,parent_office_ref,parent_file_id,
                     expected_parent_file_version,expected_parent_sha256))
        with self.uploads._for_office(binding):
            result=self.uploads.begin(p,name=name,content_type=content_type,size_bytes=size_bytes,
                content_sha256=content_sha256,idempotency_key='office-upload-'+binding,
                cancel_event=cancel_event,deadline=deadline)
        with self._db() as db:
            db.execute('UPDATE office_operation SET upload_ref=?,updated_at=? WHERE id=? AND (upload_ref IS NULL OR upload_ref=?)',
                       (result['upload_ref'],_stamp(),binding,result['upload_ref']))
        return {'office_ref':binding,**result}

    def for_file(self, file_ref, principal, *, cancel_event=None, deadline=None):
        info=self.uploads.file_access.describe_for_metadata(file_ref,principal,
            cancel_event=cancel_event,deadline=deadline)
        p=require_principal(principal)
        with self._db() as db:
            row=db.execute('SELECT office_ref FROM office_lineage WHERE file_ref=? AND tenant=? AND owner=?',
                (file_ref,p.tenant_id,p.account_id)).fetchone()
        if row is None:
            self.uploads.assets._active_owner(p);self.uploads._check(cancel_event,deadline)
            return {'office_ref':None,'file':info,'metadata':{}}
        return self.describe(row['office_ref'],p,cancel_event=cancel_event,deadline=deadline)

    def invoke(self, request, principal, *, cancel_event=None, deadline=None):
        if type(request) is not dict or not isinstance(request.get('action'),str):
            raise ValueError('invalid_office_request')
        values=dict(request);action=values.pop('action')
        kw={'cancel_event':cancel_event,'deadline':deadline}
        if action=='begin':return self.begin(principal,**values,**kw)
        if action=='describe_file' and set(values)=={'file_ref'}:
            return self.for_file(values['file_ref'],principal,**kw)
        if action=='describe' and set(values)=={'office_ref'}:
            return self.describe(values['office_ref'],principal,**kw)
        if action=='versions' and set(values)<={'office_ref','limit','before_version'} and 'office_ref' in values:
            return self.versions(values.pop('office_ref'),principal,**values,**kw)
        if action=='review' and 'office_ref' in values:
            return self.update_review(values.pop('office_ref'),principal,**values,**kw)
        if action in ('status','append','seal','publish','cancel') and 'office_ref' in values:
            return self.invoke_upload(values.pop('office_ref'),principal,{'action':action,**values},**kw)
        raise ValueError('invalid_office_request')

    def _owned(self, binding, principal):
        p=require_principal(principal)
        try:self.uploads.assets._active_owner(p)
        except ValueError as exc:
            if str(exc)=='asset_not_found':raise ValueError('office_operation_not_found') from None
            raise
        if not isinstance(binding,str):raise ValueError('office_operation_not_found')
        with self._db() as db:
            row=db.execute('SELECT * FROM office_operation WHERE id=? AND tenant=? AND owner=?',
                           (binding,p.tenant_id,p.account_id)).fetchone()
            if row is None:raise ValueError('office_operation_not_found')
            return dict(row)

    def invoke_upload(self, binding, principal, request, *, cancel_event=None, deadline=None):
        row=self._owned(binding,principal)
        if type(request) is not dict or request.get('action') not in ('status','append','seal','publish','cancel'):
            raise ValueError('invalid_office_request')
        if request.get('upload_ref')!=row['upload_ref']:raise ValueError('office_operation_not_found')
        with self.uploads._for_office(binding):
            result=self.uploads.invoke(request,principal,cancel_event=cancel_event,deadline=deadline)
        if result.get('file_ref') and result.get('state') in ('published','published_temporary'):
            p=require_principal(principal)
            with self._db() as db:
                current=db.execute('SELECT * FROM office_operation WHERE id=? AND tenant=? AND owner=?',
                    (binding,p.tenant_id,p.account_id)).fetchone()
                lineage=self._lineage(db,current) if current else None
                if lineage is None or lineage['file_ref']!=result['file_ref']:raise ValueError('office_publication_changed')
                result={**result,'artifact_ref':lineage['artifact_ref'],
                    'artifact_version':lineage['artifact_version'],'parent_file_id':lineage['parent_file_id']}
            self.uploads.assets._active_owner(p);self.uploads._check(cancel_event,deadline)
        return result

    def describe(self, binding, principal, *, cancel_event=None, deadline=None):
        with self.uploads.datasets._db(cancel_event,deadline,check_after_yield=False):
            return self._describe_under_lease(binding,principal,cancel_event=cancel_event,deadline=deadline)

    def _describe_under_lease(self, binding, principal, *, cancel_event=None, deadline=None):
        row=self._owned(binding,principal)
        if row['state']!='complete':return {'office_ref':binding,'state':row['state']}
        receipt=json.loads(row['receipt'])
        info=self.uploads.file_access.describe_for_metadata(receipt['file_ref'],principal,
            cancel_event=cancel_event,deadline=deadline)
        with self._db() as db:lineage=self._lineage(db,row)
        result={'office_ref':binding,'state':'complete','file_version':info['version'],
                'artifact_ref':lineage['artifact_ref'],'artifact_version':lineage['artifact_version'],
                'parent_file_id':lineage['parent_file_id'],'file':info,
                'conversation_id':row['conversation_id'],'metadata':json.loads(row['metadata'])}
        with self._review_db(cancel_event,deadline) as db:
            state=db.execute('SELECT * FROM office_review WHERE office_ref=?',(binding,)).fetchone()
            result['metadata_revision']=state['revision'] if state else 0
            if state:
                if state['file_version']!=info['version'] or state['sha256']!=info['sha256']:
                    raise ValueError('office_review_context_changed')
                review=json.loads(state['review'])
                result['metadata'].update(document_review=review,render_status=review['render_status'])
                if review.get('expected_pages') is not None:
                    result['metadata']['expected_pages']=review['expected_pages']
                    if review.get('expected_pages_source') is not None:
                        result['metadata']['expected_pages_source']=review['expected_pages_source']
        fresh=self.uploads.file_access.describe_for_metadata(receipt['file_ref'],principal,
            cancel_event=cancel_event,deadline=deadline)
        if any(fresh.get(k)!=info.get(k) for k in ('version','sha256','name','lifecycle','expires_at','total_bytes')):
            raise ValueError('file_changed')
        self.uploads._check(cancel_event,deadline)
        return result


    @contextmanager
    def _review_db(self, cancel_event=None, deadline=None):
        """Short catalog transaction; never hold the shared Python storage lock."""
        self.uploads._check(cancel_event,deadline)
        timeout=5 if deadline is None else max(0,min(5,deadline-time.monotonic()))
        db=sqlite3.connect(self.files.db_path,timeout=timeout)
        db.row_factory=sqlite3.Row
        try:
            db.execute('BEGIN IMMEDIATE')
            db.execute('''CREATE TABLE IF NOT EXISTS office_review(
                office_ref TEXT PRIMARY KEY,revision INTEGER NOT NULL,
                file_version INTEGER NOT NULL,sha256 TEXT NOT NULL,review TEXT NOT NULL)''')
            db.execute('''CREATE TABLE IF NOT EXISTS office_review_operation(
                tenant TEXT NOT NULL,owner TEXT NOT NULL,idempotency_key TEXT NOT NULL,
                fingerprint TEXT NOT NULL,receipt TEXT NOT NULL,
                PRIMARY KEY(tenant,owner,idempotency_key))''')
            yield db
            self.uploads._check(cancel_event,deadline)
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    @staticmethod
    def _page_source(source, expected, error):
        if (type(source) is not dict or set(source) != {'kind','quote','request_sha256'}
                or source.get('kind') != 'user_request'
                or type(source.get('quote')) is not str or not 1 <= len(source['quote']) <= 400
                or type(source.get('request_sha256')) is not str or not _SHA256.fullmatch(source['request_sha256'])
                or type(expected) is not int or not 1 <= expected <= 100):
            raise ValueError(error)
        return dict(source)

    @staticmethod
    def _review_payload(review):
        allowed={'render_status','covered_pages','total_pages','issues','expected_pages','expected_pages_source'}
        if type(review) is not dict or set(review)-allowed:
            raise ValueError('invalid_office_review')
        status=review.get('render_status')
        pages=review.get('covered_pages',[]);total=review.get('total_pages')
        expected=review.get('expected_pages');issues=review.get('issues',[])
        if (status not in ('rendered','unavailable') or type(pages) is not list or len(pages)>1000
                or type(issues) is not list or len(issues)>100
                or any(type(v) is not str or not v or len(v)>1024 for v in issues)
                or (total is not None and (type(total) is not int or not 1<=total<=100000))
                or (expected is not None and (type(expected) is not int or not 1<=expected<=100))
                or any(type(v) is not int or v<1 or total is None or v>total for v in pages)
                or (status=='rendered' and total is None)
                or (status=='unavailable' and pages)):
            raise ValueError('invalid_office_review')
        result={'render_status':status,'covered_pages':sorted(set(pages)),
                'total_pages':total,'issues':list(dict.fromkeys(issues)),'expected_pages':expected}
        if 'expected_pages_source' in review:
            result['expected_pages_source']=OfficeService._page_source(
                review['expected_pages_source'], expected, 'invalid_office_review')
        try:encoded=_canonical(result)
        except (TypeError,ValueError,OverflowError,UnicodeError):
            raise ValueError('invalid_office_review') from None
        if len(encoded)>65536:raise ValueError('invalid_office_review')
        return result

    @classmethod
    def _merge_review(cls, old, incoming, sha256):
        if old:
            if (old.get('expected_pages_source') is None and incoming.get('expected_pages_source') is not None
                    and old.get('expected_pages') != incoming.get('expected_pages')):
                derived = {'expected_pages_mismatch', f"目标{old.get('expected_pages')}页，实际{old.get('total_pages')}页"}
                old = {**old, 'expected_pages': incoming['expected_pages'],
                       'issues': [issue for issue in old['issues'] if issue not in derived]}
            for field in ('total_pages','expected_pages'):
                if old.get(field) is not None and incoming.get(field) is not None and old[field]!=incoming[field]:
                    raise ValueError('office_review_context_changed')
            if 'expected_pages_source' not in incoming and old.get('expected_pages_source') is not None:
                incoming={**incoming,'expected_pages_source':old['expected_pages_source']}
            incoming={**incoming,
                'total_pages':incoming['total_pages'] if incoming['total_pages'] is not None else old['total_pages'],
                'expected_pages':incoming['expected_pages'] if incoming['expected_pages'] is not None else old['expected_pages'],
                'covered_pages':sorted(set(old['covered_pages']+incoming['covered_pages'])),
                'issues':list(dict.fromkeys(old['issues']+incoming['issues']))}
        if len(incoming['covered_pages'])>1000 or len(incoming['issues'])>100:
            raise ValueError('invalid_office_review')
        if incoming['expected_pages'] is not None and incoming['total_pages'] is not None and incoming['expected_pages']!=incoming['total_pages']:
            issue='expected_pages_mismatch'
            if issue not in incoming['issues']:incoming['issues'].append(issue)
        result={**incoming,'content_hash':sha256,'visual_status':'not_reviewed'}
        if len(result['issues'])>100 or len(_canonical(result))>65536:
            raise ValueError('invalid_office_review')
        return result

    def update_review(self, binding, principal, *, expected_file_version, expected_sha256,
                      expected_metadata_revision, idempotency_key, review,
                      cancel_event=None, deadline=None):
        p=require_principal(principal)
        if (type(expected_file_version) is not int or expected_file_version<1
                or type(expected_metadata_revision) is not int or expected_metadata_revision<0
                or not isinstance(expected_sha256,str) or not _SHA256.fullmatch(expected_sha256)
                or not isinstance(idempotency_key,str) or not _IDEMPOTENCY.fullmatch(idempotency_key)):
            raise ValueError('invalid_office_review')
        incoming=self._review_payload(review)
        fingerprint=_digest({'action':'office_review','office_ref':binding,
            'file_version':expected_file_version,'sha256':expected_sha256,
            'metadata_revision':expected_metadata_revision,'review':incoming})
        with self.uploads.datasets._db(cancel_event,deadline,check_after_yield=False):
            row=self._owned(binding,p)
            if row['state']!='complete':raise ValueError('office_not_published')
            original=json.loads(row['receipt'])
            fid=original['file_ref']
            def verify():
                info=self.uploads.file_access.describe_for_metadata(fid,p,
                    cancel_event=cancel_event,deadline=deadline)
                if info['version']!=expected_file_version or info['sha256']!=expected_sha256:
                    raise ValueError('file_changed')
                return info
            info=verify()
            with self._review_db(cancel_event,deadline) as db:
                current=db.execute('''SELECT f.*,l.version,l.lifecycle,l.expires_at
                    FROM file f JOIN file_lifecycle l ON l.file_id=f.id
                    WHERE f.id=? AND f.tenant=? AND f.owner_account_id=?''',
                    (fid,p.tenant_id,p.account_id)).fetchone()
                pending=db.execute('''SELECT 1 FROM file_access_barrier b
                    JOIN file_access_operation o ON o.operation_id=b.operation_id
                    WHERE b.file_id=? AND o.state='pending' ''',(fid,)).fetchone()
                if (current is None or pending or current['lifecycle'] not in ('saved','temporary')
                        or current['version']!=expected_file_version
                        or current['content_hash']!=expected_sha256 or current['size_bytes']!=info['total_bytes']
                        or current['name']!=info['name'] or current['expires_at']!=info.get('expires_at')):
                    raise ValueError('file_changed')
                prior=db.execute('''SELECT * FROM office_review_operation
                    WHERE tenant=? AND owner=? AND idempotency_key=?''',
                    (p.tenant_id,p.account_id,idempotency_key)).fetchone()
                if prior:
                    if prior['fingerprint']!=fingerprint:raise ValueError('idempotency_conflict')
                    receipt=json.loads(prior['receipt'])
                else:
                    state=db.execute('SELECT * FROM office_review WHERE office_ref=?',(binding,)).fetchone()
                    revision=state['revision'] if state else 0
                    if revision!=expected_metadata_revision:raise ValueError('office_metadata_changed')
                    if state and (state['file_version']!=expected_file_version or state['sha256']!=expected_sha256):
                        raise ValueError('office_review_context_changed')
                    merged=self._merge_review(json.loads(state['review']) if state else None,incoming,expected_sha256)
                    db.execute('''INSERT INTO office_review VALUES(?,?,?,?,?)
                        ON CONFLICT(office_ref) DO UPDATE SET revision=excluded.revision,
                        file_version=excluded.file_version,sha256=excluded.sha256,review=excluded.review''',
                        (binding,revision+1,expected_file_version,expected_sha256,_canonical(merged).decode()))
                    receipt={'office_ref':binding,'file_ref':fid,'file_version':expected_file_version,
                        'sha256':expected_sha256,'metadata_revision':revision+1,'idempotency_key':idempotency_key}
                    db.execute('INSERT INTO office_review_operation VALUES(?,?,?,?,?)',
                        (p.tenant_id,p.account_id,idempotency_key,fingerprint,_canonical(receipt).decode()))
                # No FileAccess/storage lock under this transaction. The fixed
                # directory provider checks current accounts using read-only SQL.
                self.uploads.assets._active_owner(p)
                self.uploads._check(cancel_event,deadline)
            verify()
            self.uploads._check(cancel_event,deadline)
            return receipt

    def versions(self, binding, principal, *, limit=20, before_version=None,
                 cancel_event=None, deadline=None):
        if type(limit) is not int or not 1<=limit<=100 or (before_version is not None
                and (type(before_version) is not int or before_version<1)):
            raise ValueError('invalid_office_versions')
        p=require_principal(principal)
        with self.uploads.datasets._db(cancel_event,deadline,check_after_yield=False):
            anchor=self._describe_under_lease(binding,p,cancel_event=cancel_event,deadline=deadline)
            if anchor['state']!='complete':raise ValueError('office_not_published')
            with self._db() as db:
                rows=db.execute('''SELECT l.office_ref,l.artifact_version FROM office_lineage l
                    JOIN office_operation o ON o.id=l.office_ref
                    WHERE l.tenant=? AND l.owner=? AND l.artifact_ref=? AND o.state='complete'
                    AND l.artifact_version IS NOT NULL AND (? IS NULL OR l.artifact_version<?)
                    ORDER BY l.artifact_version DESC LIMIT ?''',
                    (p.tenant_id,p.account_id,anchor['artifact_ref'],before_version,before_version,limit+1)).fetchall()
            items=[]
            for row in rows[:limit]:
                self.uploads._check(cancel_event,deadline)
                try:info=self._describe_under_lease(row['office_ref'],p,cancel_event=cancel_event,deadline=deadline)
                except ValueError as exc:
                    if str(exc) in ('file_not_found','file_changed','office_operation_not_found'):continue
                    raise
                f=info['file']
                items.append({'office_ref':row['office_ref'],'file_ref':f['file_ref'],'name':f['name'],
                    'file_version':f['version'],'sha256':f['sha256'],'lifecycle':f['lifecycle'],
                    'artifact_version':info['artifact_version'],'parent_file_id':info['parent_file_id']})
            self.uploads.assets._active_owner(p);self.uploads._check(cancel_event,deadline)
            return {'artifact_ref':anchor['artifact_ref'],'items':items,
                'next_before_version':rows[limit-1]['artifact_version'] if len(rows)>limit else None,
                'complete':len(rows)<=limit}

    def _check_parent(self, db, lineage, p, *, cancel_event=None, deadline=None):
        if not lineage['parent_office_ref']:return
        self.uploads._check(cancel_event,deadline)
        parent=db.execute('SELECT * FROM office_operation WHERE id=? AND tenant=? AND owner=?',
            (lineage['parent_office_ref'],p.tenant_id,p.account_id)).fetchone()
        fid=lineage['parent_file_id']
        if (parent is None or parent['state']!='complete'
                or json.loads(parent['receipt'])['file_ref']!=fid):raise ValueError('office_parent_changed')
        group=self._lineage(db,parent)
        if group['artifact_ref']!=lineage['artifact_ref']:raise ValueError('office_parent_changed')
        row=db.execute('''SELECT f.*,l.version,l.lifecycle,l.expires_at FROM file f
            JOIN file_lifecycle l ON l.file_id=f.id WHERE f.id=? AND f.tenant=? AND f.owner_account_id=?''',
            (fid,p.tenant_id,p.account_id)).fetchone()
        pending=db.execute('''SELECT 1 FROM file_access_barrier b JOIN file_access_operation o
            ON o.operation_id=b.operation_id WHERE b.file_id=? AND o.state='pending' ''',(fid,)).fetchone()
        if (row is None or pending or row['lifecycle'] not in ('saved','temporary')
                or row['version']!=lineage['parent_file_version'] or row['content_hash']!=lineage['parent_sha256']):
            raise ValueError('office_parent_changed')
        if row['expires_at']:
            from datetime import datetime,timezone
            try:expiry=datetime.fromisoformat(row['expires_at'])
            except (TypeError,ValueError):raise ValueError('office_parent_changed') from None
            if expiry.tzinfo is None:expiry=expiry.replace(tzinfo=timezone.utc)
            if expiry<=datetime.now(timezone.utc):raise ValueError('office_parent_changed')
        if not self.files._verify_managed_bytes(fid,row['name'],row['size_bytes'],lineage['parent_sha256']):
            raise ValueError('office_parent_changed')
        self.uploads._check(cancel_event,deadline)

    def _publish(self, db, upload, principal, *, cancel_event=None, deadline=None):
        p=require_principal(principal)
        self.uploads._check(cancel_event,deadline)
        self.uploads.assets._active_owner(p)
        row=db.execute('SELECT * FROM office_operation WHERE id=? AND tenant=? AND owner=?',
                       (upload['office_binding'],p.tenant_id,p.account_id)).fetchone()
        if row is None or row['upload_ref']!=upload['upload_ref'] or row['state']!='pending':
            raise ValueError('office_publication_changed')
        lineage=self._lineage(db,row)
        if lineage is None:
            # Only the original root fingerprint proves an older pending record
            # had no parent. Missing new child lineage must not fork a new root.
            legacy=_digest({'name':upload['name'],'content_type':upload['content_type'],
                'size':upload['expected_size'],'sha256':upload['expected_sha256'],
                'conversation_id':row['conversation_id'],'metadata':json.loads(row['metadata'])})
            if row['fingerprint']!=legacy:raise ValueError('office_lineage_missing')
            db.execute('INSERT INTO office_lineage VALUES(?,?,?,?,NULL,NULL,NULL,NULL,NULL,NULL)',
                (row['id'],row['tenant'],row['owner'],row['id']))
            lineage=self._lineage(db,row)
        if lineage['artifact_version'] is not None:raise ValueError('office_publication_changed')
        self._check_parent(db,lineage,p,cancel_event=cancel_event,deadline=deadline)
        # Revalidate the existing reservation against the current policy before exposure.
        self.uploads.assets._assert_current_budget(p)
        self.uploads._check(cancel_event,deadline)
        self.uploads.assets._active_owner(p)
        stamp=_stamp()
        db.execute("UPDATE file_lifecycle SET policy='office',conversation_id=?,used_at=?,expires_at=NULL WHERE file_id=? AND version=1 AND lifecycle='temporary'",
                   (row['conversation_id'],stamp,upload['file_ref']))
        version=db.execute('''SELECT COALESCE(MAX(artifact_version),0)+1 FROM office_lineage
            WHERE tenant=? AND owner=? AND artifact_ref=?''',
            (p.tenant_id,p.account_id,lineage['artifact_ref'])).fetchone()[0]
        db.execute('UPDATE office_lineage SET file_ref=?,artifact_version=? WHERE office_ref=? AND artifact_version IS NULL',
            (upload['file_ref'],version,row['id']))
        db.execute('UPDATE file_lifecycle SET parent_id=? WHERE file_id=?',
            (lineage['parent_file_id'],upload['file_ref']))
        receipt={'file_ref':upload['file_ref'],'version':1,'file_version':1,
                 'artifact_ref':lineage['artifact_ref'],'artifact_version':version,
                 'parent_file_id':lineage['parent_file_id'],'sha256':upload['expected_sha256'],
                 'size_bytes':upload['expected_size'],'lifecycle':'temporary'}
        db.execute("UPDATE office_operation SET state='complete',receipt=?,updated_at=? WHERE id=?",
                   (_canonical(receipt).decode(),stamp,row['id']))
