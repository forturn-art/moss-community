"""Root-only frozen export: private platform backup and a resource-only bundle.

The caller owns a real admission/write freeze, source protection and copy-space
reservation. Nothing is enabled, migrated in place, or deleted by this module.
"""
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import stat

from dsh_plugin_runtime.governance_usage import active_plugin

_TABLES=('folder','file','file_lifecycle','file_share','office_artifact')
_INDEXES={'index.sqlite':{'dataset_transaction','dataset_batch','dataset_bytes','dataset_template','dataset_viewer','dataset_maintenance','dataset_copy_audit'},
    'managed-assets/index.sqlite':{'asset_transaction','asset_delete_journal','asset_rename_journal'},
    'calculation-grants/index.sqlite':{'scan_grant','scan_set_grant'}}
_UUID=re.compile(r'[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\Z')


def _encoded(value):
    return json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False).encode()


def _sha(value):return hashlib.sha256(_encoded(value)).hexdigest()


def _safe(path):
    path=Path(path).absolute()
    for parent in (path,*path.parents):
        if parent.is_symlink():raise ValueError('migration_invalid_path')
    return path


def _readonly(path):
    return sqlite3.connect(_safe(path).as_uri()+'?mode=ro',uri=True,timeout=5)


def _records(db,table):
    exists=db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",(table,)).fetchone()
    return [dict(row) for row in db.execute('SELECT * FROM '+table+' ORDER BY rowid')] if exists else []


def _file_info(path):
    digest=hashlib.sha256();size=0
    fd=os.open(_safe(path),os.O_RDONLY|os.O_NOFOLLOW)
    with os.fdopen(fd,'rb') as stream:
        before=os.fstat(stream.fileno())
        if not stat.S_ISREG(before.st_mode) or before.st_nlink!=1:raise ValueError('migration_invalid_path')
        for block in iter(lambda:stream.read(1024*1024),b''):digest.update(block);size+=len(block)
        after=os.fstat(stream.fileno())
    identity=lambda item:(item.st_dev,item.st_ino,item.st_size,item.st_mtime_ns,item.st_ctime_ns)
    if identity(before)!=identity(after):raise ValueError('migration_content_changed')
    return {'size_bytes':size,'sha256':digest.hexdigest()}


def preflight_legacy(*,database,files_root,datasets_root):
    """Read-only identity/reference/byte inventory; unresolved ownership is explicit."""
    if active_plugin.get() is not None:raise PermissionError('migration_platform_only')
    database=_safe(database);files_root=_safe(files_root);datasets_root=_safe(datasets_root)
    with closing(_readonly(database)) as db:
        db.row_factory=sqlite3.Row;db.execute('BEGIN')
        tables={name:_records(db,name) for name in _TABLES}
        accounts={(row['tenant_id'],row['id']) for row in db.execute('SELECT id,tenant_id FROM account')}
        projects=[]
        for row in _records(db,'project_account'):
            projects.append({key:row[key] for key in ('project_id','tenant','account_id','folder_id','deleted_at')})
    unresolved=[];quarantine=[];scopes=set();files={row['id']:row for row in tables['file']};life={row['file_id']:row for row in tables['file_lifecycle']}
    for table in ('file','folder'):
        for row in tables[table]:
            scope=(row['tenant'],row['owner_account_id'])
            if scope not in accounts:unresolved.append({'kind':table,'id':row['id'],'tenant':row['tenant'],'owner_account_id':row['owner_account_id']})
            else:scopes.add(scope)
            if table=='folder' and scope not in accounts:
                quarantine.append({'table':'folder','id':row['id'],'reasons':['owner_unresolved']})
    artifacts=[]
    for original in tables['office_artifact']:
        row=dict(original);file=files.get(row['file_id'])
        if file is None:raise ValueError('migration_office_reference')
        row.setdefault('tenant',file['tenant']);row.setdefault('account_id',file['owner_account_id']);artifacts.append(row)
    tables['office_artifact']=artifacts
    blobs=[]
    for fid,row in files.items():
        if _UUID.fullmatch(fid) is None or not isinstance(row['name'],str) or not row['name'] or Path(row['name']).name!=row['name'] or '\\' in row['name']:
            raise ValueError('migration_invalid_id')
        source=files_root/(fid+'_'+row['name'])
        if not source.exists() and not source.is_symlink():
            unknown=(row['tenant'],row['owner_account_id']) not in accounts
            if life.get(fid,{}).get('lifecycle')!='expired' or unknown:
                reasons=['missing_blob']+(['owner_unresolved'] if unknown else [])
                quarantine.append({'table':'file','id':fid,'reasons':reasons})
            continue
        info=_file_info(source)
        if row.get('size_bytes') not in (0,info['size_bytes']) or row.get('content_hash') not in (None,'',info['sha256']):
            raise ValueError('migration_metadata_changed')
        blobs.append({'file_id':fid,'path':'blobs/'+source.name,**info})
    indexes={};owners={};required=set()
    for relative,allowed in _INDEXES.items():
        path=datasets_root/relative
        if not path.exists():continue
        with closing(_readonly(path)) as db:
            db.row_factory=sqlite3.Row;db.execute('BEGIN')
            names={row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")}
            if names-allowed:raise ValueError('migration_dataset_schema_unknown')
            indexes[relative]={table:_records(db,table) for table in sorted(names)}
        for table,rows in indexes[relative].items():
            for row in rows:
                if not {'tenant','owner'}<=set(row):continue
                scope=(row['tenant'],row['owner']);identifier=row.get('id') or row.get('scan_ref') or row.get('asset_ref')
                if scope not in accounts:unresolved.append({'kind':table,'id':identifier,'tenant':scope[0],'owner_account_id':scope[1]})
                else:scopes.add(scope)
                if table=='dataset_transaction':
                    for folder in ('objects','staging'):owners[folder+'/'+row['id']+'.jsonl']=scope
                    if row['bytes']>0 and row['state'] in ('committed','building','prepared'):
                        required.add(('objects' if row['state']=='committed' else 'staging')+'/'+row['id']+'.jsonl')
                if table=='scan_grant':
                    owners['calculation-grants/objects/'+row['snapshot_name']]=scope
                    if row['state']=='open':required.add('calculation-grants/objects/'+row['snapshot_name'])
    dataset_files=[]
    if datasets_root.exists():
        for path in sorted(datasets_root.rglob('*')):
            if path.is_symlink():raise ValueError('migration_invalid_path')
            if path.is_dir():continue
            relative=path.relative_to(datasets_root).as_posix()
            if relative in indexes or path.name.endswith(('.lock','-wal','-shm','-journal')):continue
            if relative not in owners:raise ValueError('migration_dataset_path_unmapped')
            tenant,owner=owners[relative]
            dataset_files.append({'path':'datasets/'+relative,'tenant':tenant,'owner_account_id':owner,**_file_info(path)})
    if required-{entry['path'][len('datasets/'):] for entry in dataset_files}:
        raise ValueError('migration_content_missing')
    return {'tables':tables,'files':blobs,'dataset_tables':indexes,'dataset_files':dataset_files,
        'accounts':[list(pair) for pair in sorted(accounts)],'authorized_scopes':[list(pair) for pair in sorted(scopes)],
        'references':{'project_account':projects},'unresolved':unresolved,'quarantine':quarantine}


def _unresolved_owners(inventory):
    archived={(row['table'],row['id']) for row in inventory.get('quarantine',[])
              if 'owner_unresolved' in row['reasons']}
    return [row for row in inventory['unresolved'] if (row['kind'],row['id']) not in archived]


def _copy(source,destination,expected,before_write,row):
    destination.parent.mkdir(parents=True,exist_ok=True,mode=0o700)
    src=os.open(_safe(source),os.O_RDONLY|os.O_NOFOLLOW)
    try:dst=os.open(destination,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600)
    except BaseException:os.close(src);raise
    digest=hashlib.sha256();size=0
    with os.fdopen(src,'rb') as reader,os.fdopen(dst,'wb') as writer:
        first=os.fstat(reader.fileno())
        if not stat.S_ISREG(first.st_mode) or first.st_nlink!=1:raise ValueError('migration_invalid_path')
        for chunk in iter(lambda:reader.read(1024*1024),b''):
            before_write(row,size+len(chunk));writer.write(chunk);digest.update(chunk);size+=len(chunk)
        writer.flush();os.fsync(writer.fileno());last=os.fstat(reader.fileno())
    identity=lambda item:(item.st_dev,item.st_ino,item.st_size,item.st_mtime_ns,item.st_ctime_ns)
    if identity(first)!=identity(last) or size!=expected['size_bytes'] or digest.hexdigest()!=expected['sha256']:
        raise ValueError('migration_content_changed')


def _backup(database,destination,before_write,identifier):
    destination.parent.mkdir(parents=True,exist_ok=True,mode=0o700)
    # SQLite backup writes whole pages; reserve their frozen upper bound first.
    with closing(_readonly(database)) as reader:
        amount=reader.execute('PRAGMA page_count').fetchone()[0]*reader.execute('PRAGMA page_size').fetchone()[0]
        before_write({'id':'migration-metadata:'+identifier},amount)
        fd=os.open(destination,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600)
        os.close(fd)
        with closing(sqlite3.connect(destination)) as writer:reader.backup(writer)
    if destination.stat().st_size>amount:raise ValueError('migration_content_changed')


def freeze_export(*,database,files_root,datasets_root,output_root,assert_frozen,before_write):
    """Export after real writer admission is closed; callbacks remain root-only.

    Full platform credentials/configuration stay in rollback/platform.sqlite.
    The plugin bundle receives whitelisted resource rows and exact byte copies.
    Caller keeps failed partial output for audited cleanup, never installation.
    """
    if active_plugin.get() is not None:raise PermissionError('migration_platform_only')
    if not callable(assert_frozen) or assert_frozen() is not True:raise ValueError('migration_write_freeze_required')
    if not callable(before_write):raise ValueError('migration_copy_budget_required')
    database=_safe(database);files_root=_safe(files_root);datasets_root=_safe(datasets_root);output=_safe(output_root)
    if output.exists() and any(output.iterdir()):raise ValueError('migration_target_not_empty')
    if any(output==root or output.is_relative_to(root) for root in (files_root,datasets_root)):
        raise ValueError('migration_invalid_path')
    inventory=preflight_legacy(database=database,files_root=files_root,datasets_root=datasets_root)
    if _unresolved_owners(inventory):raise ValueError('migration_unresolved_owner')
    if assert_frozen() is not True:raise ValueError('migration_write_freeze_required')
    output.mkdir(parents=True,exist_ok=True,mode=0o700);output.chmod(0o700)
    backup=output/'rollback/platform.sqlite';_backup(database,backup,before_write,'rollback/platform.sqlite')
    bundle=output/'bundle';bundle.mkdir(mode=0o700);(bundle/'blobs').mkdir(mode=0o700)
    rows={row['id']:row for row in inventory['tables']['file']}
    for entry in inventory['files']:
        _copy(files_root/Path(entry['path']).name,bundle/entry['path'],entry,before_write,rows[entry['file_id']])
    for entry in inventory['dataset_files']:
        relative=Path(entry['path']).relative_to('datasets')
        _copy(datasets_root/relative,bundle/entry['path'],entry,before_write,
            {'id':'dataset:'+str(relative),'tenant':entry['tenant'],'owner_account_id':entry['owner_account_id']})
    snapshots=[]
    for relative,tables in inventory['dataset_tables'].items():
        destination=bundle/'datasets'/relative;_backup(datasets_root/relative,destination,before_write,'datasets/'+relative)
        snapshots.append({'path':'datasets/'+relative,'tables_sha256':_sha(tables),**_file_info(destination)})
    inventory.pop('unresolved');inventory['dataset_indexes']=snapshots
    manifest={'schema_version':1,'source_epoch':'legacy:'+_sha(inventory),**inventory}
    raw=_encoded(manifest)
    before_write({'id':'migration-metadata:manifest.json'},len(raw))
    fd=os.open(bundle/'manifest.json',os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600)
    with os.fdopen(fd,'wb') as stream:
        stream.write(raw);stream.flush();os.fsync(stream.fileno())
    if assert_frozen() is not True:raise ValueError('migration_write_freeze_required')
    return {'bundle_root':bundle,'backup_database':backup,'manifest_sha256':hashlib.sha256(raw).hexdigest(),
        'source_epoch':manifest['source_epoch'],'file_count':len(rows),'state':'exported_inactive'}


def _batch_schema(db):
    db.execute('CREATE TABLE IF NOT EXISTS library_migration_batch(source_epoch TEXT PRIMARY KEY,manifest_sha256 TEXT NOT NULL,target_root TEXT NOT NULL,target_device INTEGER NOT NULL,target_inode INTEGER NOT NULL,target_digest TEXT NOT NULL,manifest_json TEXT NOT NULL,state TEXT NOT NULL)')


def library_active(database):
    """Readonly generation selector, fixed by the root constructor's database."""
    database=_safe(database)
    if not database.exists():return False
    with closing(_readonly(database)) as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='library_migration_batch' AND type='table'").fetchone():return False
        rows=db.execute("SELECT source_epoch FROM library_migration_batch WHERE state='active'").fetchall()
        if len(rows)>1:raise ValueError('migration_generation_conflict')
        return bool(rows)


def _target_digest(root):
    """Logical SQLite snapshots include WAL, bytes include every non-lock object.

    Sole-ledger rollback/re-adopt advances receipt revisions. Only those volatile
    receipt fields are normalized; resource quantities and all business rows stay
    bound. The ledger itself separately refuses any advanced consumer receipt.
    """
    result=[]
    for path in sorted(root.rglob('*')):
        if path.is_symlink():raise ValueError('migration_invalid_path')
        if path.is_dir() or path.name.endswith(('.lock','-wal','-shm','-journal')):continue
        relative=path.relative_to(root).as_posix()
        if path.suffix not in ('.sqlite','.db'):
            result.append([relative,_file_info(path)]);continue
        with closing(_readonly(path)) as db:
            db.row_factory=sqlite3.Row;db.execute('BEGIN');content=[]
            schema=db.execute("SELECT name,sql FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name").fetchall()
            for table in schema:
                name=table['name'];quoted='"'+name.replace('"','""')+'"'
                rows=[dict(row) for row in db.execute('SELECT * FROM '+quoted)]
                if name in ('allocation','migration_allocation'):
                    for row in rows:
                        receipt=json.loads(row['receipt'])
                        row['receipt']={key:receipt.get(key) for key in ('reservation_id','provider_id','resource_id','purpose','state','size_bytes','count','temporary_bytes')}
                rows.sort(key=lambda row:_encoded(row))
                content.append([name,table['sql'],rows])
        result.append([relative,_sha(content)])
    return _sha(result)


def _frozen(check):
    if not callable(check) or check() is not True:raise ValueError('migration_write_freeze_required')


def _batch(service,epoch,digest):
    from .storage_budget_migration import _root
    _root(service,epoch,digest);database,datasets=service._paths()
    with closing(_readonly(database)) as db:
        db.row_factory=sqlite3.Row
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='library_migration_batch'").fetchone():raise ValueError('migration_batch_not_found')
        row=db.execute('SELECT * FROM library_migration_batch WHERE source_epoch=? AND manifest_sha256=?',(epoch,digest)).fetchone()
    if row is None:raise ValueError('migration_batch_not_found')
    return database,datasets,dict(row)


def _check_batch_target(row):
    root=_safe(row['target_root']);info=root.stat()
    if (info.st_dev,info.st_ino)!=(row['target_device'],row['target_inode']) or _target_digest(root)!=row['target_digest']:
        raise ValueError('migration_target_changed')
    return root


def _check_batch_source(database,datasets,manifest):
    live=preflight_legacy(database=database,files_root=database.parent/'files',datasets_root=datasets)
    keys=('tables','files','dataset_tables','dataset_files','accounts','references')
    if (_unresolved_owners(live) or any(live[key]!=manifest[key] for key in keys)
            or live.get('quarantine',[])!=manifest.get('quarantine',[])):
        raise ValueError('migration_source_changed')


def stage_migration(service,*,manifest,manifest_sha256,target_root,verify_frozen):
    from .storage_budget_migration import _root
    epoch=manifest['source_epoch'];_root(service,epoch,manifest_sha256);_frozen(verify_frozen)
    if hashlib.sha256(_encoded(manifest)).hexdigest()!=manifest_sha256:raise ValueError('migration_manifest_changed')
    database,datasets=service._paths();_check_batch_source(database,datasets,manifest)
    root=_safe(target_root)
    with closing(_readonly(root/'catalog.sqlite')) as db:
        imported=db.execute('SELECT state FROM migration_import WHERE manifest_sha256=? AND source_epoch=?',(manifest_sha256,epoch)).fetchone()
        if imported is None or imported[0]!='ready':raise ValueError('migration_import_state')
    signature=_target_digest(root);info=root.stat();_frozen(verify_frozen)
    with closing(sqlite3.connect(database,timeout=5)) as db,db:
        db.row_factory=sqlite3.Row;db.execute('BEGIN IMMEDIATE');_batch_schema(db)
        old=db.execute('SELECT * FROM library_migration_batch WHERE source_epoch=?',(epoch,)).fetchone()
        if old is not None:
            if (old['manifest_sha256'],old['target_root'],old['target_device'],old['target_inode'],old['target_digest'])!=(manifest_sha256,str(root),info.st_dev,info.st_ino,signature):raise ValueError('migration_target_changed')
            if old['state']=='active':raise ValueError('migration_already_active')
            if old['state'] not in ('staged','rolled_back'):raise ValueError('migration_batch_state')
            db.execute("UPDATE library_migration_batch SET state='staged' WHERE source_epoch=?",(epoch,))
        else:
            if db.execute("SELECT 1 FROM library_migration_batch WHERE state!='rolled_back'").fetchone():raise ValueError('migration_generation_conflict')
            db.execute('INSERT INTO library_migration_batch VALUES(?,?,?,?,?,?,?,?)',(epoch,manifest_sha256,str(root),info.st_dev,info.st_ino,signature,_encoded(manifest).decode(),'staged'))
    return {'source_epoch':epoch,'manifest_sha256':manifest_sha256,'state':'staged','target_digest':signature}


def activate_migration(service,*,source_epoch,manifest_sha256,verify_frozen,verify_resources=None):
    from .storage_budget_migration import _verified_resources
    _frozen(verify_frozen);database,datasets,row=_batch(service,source_epoch,manifest_sha256)
    objects=_verified_resources(verify_resources,source_epoch,manifest_sha256)
    if _sha(json.loads(row['manifest_json']))!=manifest_sha256:raise ValueError('migration_manifest_changed')
    result={'source_epoch':source_epoch,'manifest_sha256':manifest_sha256,'state':'active'}
    if row['state']=='active':return result
    if row['state']!='staged':raise ValueError('migration_batch_state')
    root=_check_batch_target(row);manifest=json.loads(row['manifest_json']);_check_batch_source(database,datasets,manifest)
    with closing(_readonly(root/'catalog.sqlite')) as db:
        ready=db.execute("SELECT 1 FROM migration_import WHERE manifest_sha256=? AND state='ready'",(manifest_sha256,)).fetchone()
        if ready is None:raise ValueError('migration_import_state')
    expected={(item['kind'],item['source'].get('scan_ref',item['source'].get('id'))) for item in objects}
    with closing(sqlite3.connect(database,timeout=5)) as db,db:
        db.execute('BEGIN IMMEDIATE')
        rows=db.execute("SELECT kind,object_id FROM storage_budget_migration_object WHERE source_epoch=? AND manifest_sha256=? AND state='adopted'",(source_epoch,manifest_sha256)).fetchall()
        if set(rows)!=expected:raise ValueError('migration_budget_receipt_missing')
        _frozen(verify_frozen)
        changed=db.execute("UPDATE library_migration_batch SET state='active' WHERE source_epoch=? AND manifest_sha256=? AND state='staged'",(source_epoch,manifest_sha256)).rowcount
        if changed!=1:raise ValueError('migration_batch_state')
    return result


def rollback_migration(service,*,source_epoch,manifest_sha256,verify_frozen):
    from .storage_budget_migration import rollback_files
    _frozen(verify_frozen);database,datasets,row=_batch(service,source_epoch,manifest_sha256)
    # Once activated, business writes may have occurred even after a lost reply.
    # Preserve the authoritative generation; recover it forward under maintenance.
    if row['state']=='active':raise ValueError('migration_active_requires_forward_recovery')
    if row['state']=='rolled_back':return {'state':'rolled_back','source_epoch':source_epoch}
    if row['state'] not in ('staged','rollback_pending'):raise ValueError('migration_batch_state')
    _check_batch_target(row);_check_batch_source(database,datasets,json.loads(row['manifest_json']));_frozen(verify_frozen)
    with closing(sqlite3.connect(database,timeout=5)) as db,db:
        db.execute("UPDATE library_migration_batch SET state='rollback_pending' WHERE source_epoch=? AND state='staged'",(source_epoch,))
    rollback_files(service,source_epoch=source_epoch,manifest_sha256=manifest_sha256,verify_inactive=lambda:not library_active(database))
    with closing(sqlite3.connect(database,timeout=5)) as db,db:
        db.execute("UPDATE library_migration_batch SET state='rolled_back' WHERE source_epoch=? AND state='rollback_pending'",(source_epoch,))
    return {'state':'rolled_back','source_epoch':source_epoch}
