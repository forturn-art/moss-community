"""Offline, verified bundle adoption into an inactive owned library directory.

This is a constructor API for the trusted migration command, never a plugin
query/invoke action. It consumes a frozen export, not platform databases. The
caller reserves physical copy space before each write and installs ledger
receipts before enabling the imported directory.
"""
from dataclasses import dataclass
from datetime import datetime, timedelta
import hashlib
import json
import os
import re
from pathlib import Path
import stat
import sqlite3
from contextlib import closing

from dsh_plugin_runtime.governance_usage import active_plugin
from .files_store import FilesStore
from .source_files import FileSourceService
from .datasets import DatasetService
from .assets import LibraryAssetService
from .file_access import FileAccessService
from .uploads import UploadService, _canonical
from .office import OfficeService
from .file_sharing import FileSharingService, digest


_UUID = re.compile(r'[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\Z')


def _uuid(value):
    if not isinstance(value,str) or _UUID.fullmatch(value) is None:
        raise ValueError('migration_invalid_id')
    return value


def _hash(path):
    value=hashlib.sha256()
    with path.open('rb') as stream:
        for chunk in iter(lambda:stream.read(1024*1024),b''):value.update(chunk)
    return value.hexdigest()


def _identity(kind, value):
    return hashlib.sha256((kind+':'+value).encode()).hexdigest()[:32]


def _safe_file(root, relative):
    if not isinstance(relative,str):raise ValueError('migration_invalid_path')
    value=Path(relative)
    if value.is_absolute() or any(p in ('..','') for p in value.parts):
        raise ValueError('migration_invalid_path')
    path=root/value
    for parent in (path,*path.parents):
        if parent==root.parent:break
        if parent.is_symlink():raise ValueError('migration_invalid_path')
    if not path.is_file() or not path.resolve().is_relative_to(root):
        raise ValueError('migration_content_changed')
    return path


_DATA_TABLES = {
    'index.sqlite': {'dataset_transaction','dataset_batch','dataset_bytes','dataset_template','dataset_viewer','dataset_maintenance','dataset_copy_audit'},
    'managed-assets/index.sqlite': {'asset_transaction','asset_delete_journal','asset_rename_journal'},
    'calculation-grants/index.sqlite': {'scan_grant','scan_set_grant'},
}


def _encoded(value):
    return json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False).encode()


def _verify_resource_tree(source,manifest,indexed,blobs,scopes):
    tables=manifest.get('dataset_tables',{})
    indexes=manifest.get('dataset_indexes',[])
    if not isinstance(tables,dict) or set(tables)-set(_DATA_TABLES):
        raise ValueError('migration_dataset_schema_unknown')
    if {entry.get('path') for entry in indexes}!={'datasets/'+name for name in tables} or len(indexes)!=len(tables):
        raise ValueError('migration_dataset_index_missing')
    owners={};required=set()
    for relative,content in tables.items():
        if not isinstance(content,dict) or set(content)-_DATA_TABLES[relative]:
            raise ValueError('migration_dataset_schema_unknown')
        for table,rows in content.items():
            for row in rows:
                if {'tenant','owner'}<=set(row):
                    scope=(row['tenant'],row['owner'])
                    if scope not in scopes:raise ValueError('migration_unresolved_owner')
                if table=='dataset_transaction':
                    if re.fullmatch(r'[0-9a-f]{32}',row['id']) is None:raise ValueError('migration_invalid_id')
                    for folder in ('objects','staging'):owners['datasets/'+folder+'/'+row['id']+'.jsonl']=scope
                    if row['bytes']>0 and row['state'] in ('committed','building','prepared'):
                        required.add('datasets/'+('objects' if row['state']=='committed' else 'staging')+'/'+row['id']+'.jsonl')
                elif table=='dataset_template':
                    if re.fullmatch(r'tmpl_[0-9a-f]{32}',row['id']) is None:raise ValueError('migration_invalid_id')
                elif table=='scan_grant':
                    if re.fullmatch(r'[0-9a-f]{48}',row['scan_ref']) is None or row['snapshot_name']!=row['scan_ref']+'.jsonl':
                        raise ValueError('migration_invalid_id')
                    owners['datasets/calculation-grants/objects/'+row['snapshot_name']]=scope
                    if row['state']=='open':required.add('datasets/calculation-grants/objects/'+row['snapshot_name'])
                elif table=='asset_transaction':
                    if re.fullmatch(r'[0-9a-f]{32}',row['asset_ref']) is None:raise ValueError('migration_invalid_id')
                    _uuid(row['file_ref']);record=indexed.get(row['file_ref'])
                    if record is None:
                        # FileStore deletion can outlive a committed asset index.
                        # No file row and no blob means no readable authority;
                        # retain the exact old index as an inaccessible tombstone.
                        if row['file_ref'] not in blobs:
                            if row['state'] in ('cancelled','expired','deleted'):continue
                            if row['state']=='committed':
                                try:
                                    expiry=datetime.fromisoformat(row['expires_at'])
                                    if expiry.tzinfo is not None and expiry<=datetime.now(expiry.tzinfo):continue
                                except (ValueError,TypeError,KeyError):pass
                        raise ValueError('migration_asset_reference')
                    if (record['tenant'],record['owner_account_id'])!=scope:
                        raise ValueError('migration_asset_reference')
                    if row['state']=='committed':
                        entry=blobs.get(row['file_ref'])
                        if entry is None or (entry['size_bytes'],entry['sha256'])!=(row['expected_size'],row['expected_sha256']):
                            raise ValueError('migration_asset_reference')
    if required-{entry['path'] for entry in manifest.get('dataset_files',[])}:
        raise ValueError('migration_content_missing')
    seen=set()
    for entry in [*manifest.get('dataset_files',[]),*indexes]:
        relative=entry['path']
        if relative in seen:raise ValueError('migration_id_conflict')
        seen.add(relative)
        path=_safe_file(source,relative)
        if path.stat().st_size!=entry['size_bytes'] or _hash(path)!=entry['sha256']:
            raise ValueError('migration_content_changed')
        if relative in {'datasets/'+name for name in tables}:
            content=tables[str(Path(relative).relative_to('datasets'))]
            with closing(sqlite3.connect(path.as_uri()+'?mode=ro',uri=True)) as db:
                db.row_factory=sqlite3.Row
                structures=db.execute("SELECT type,name FROM sqlite_master WHERE name NOT LIKE 'sqlite_%'").fetchall()
                if any(row['type'] in ('trigger','view') for row in structures):raise ValueError('migration_dataset_schema_unknown')
                names={row['name'] for row in structures if row['type']=='table'}
                if names!=set(content):raise ValueError('migration_dataset_schema_unknown')
                actual={name:[dict(row) for row in db.execute('SELECT * FROM '+name+' ORDER BY rowid')] for name in sorted(names)}
            digest=hashlib.sha256(_encoded(actual)).hexdigest()
            if digest!=entry['tables_sha256'] or _encoded(actual)!=_encoded(content):
                raise ValueError('migration_content_changed')
        elif owners.get(relative)!=(entry.get('tenant'),entry.get('owner_account_id')):
            raise ValueError('migration_dataset_path_unmapped')


def _copy_tree(source,target,manifest,before_write):
    # Verified paths are a fixed provider-owned layout; every destination leaf
    # is opened relative to its no-follow directory descriptor, never a raw ID.
    for entry in [*manifest.get('dataset_files',[]),*manifest.get('dataset_indexes',[])]:
        relative=Path(entry['path']);destination=target/relative
        destination.parent.mkdir(parents=True,exist_ok=True,mode=0o700)
        for parent in (destination.parent,*destination.parent.parents):
            if parent==target.parent:break
            if parent.is_symlink():raise ValueError('migration_invalid_path')
        root_fd=os.open(destination.parent,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
        source_fd=os.open(_safe_file(source,entry['path']),os.O_RDONLY|os.O_NOFOLLOW)
        try:
            fd=os.open(destination.name,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600,dir_fd=root_fd)
        except BaseException:
            os.close(source_fd);os.close(root_fd);raise
        try:
            length=0;hasher=hashlib.sha256()
            with os.fdopen(source_fd,'rb') as reader,os.fdopen(fd,'wb') as writer:
                before=os.fstat(reader.fileno())
                if not stat.S_ISREG(before.st_mode) or before.st_nlink!=1:raise ValueError('migration_content_changed')
                for chunk in iter(lambda:reader.read(1024*1024),b''):
                    before_write({'id':entry['path'],'tenant':entry.get('tenant'),'owner_account_id':entry.get('owner_account_id')},length+len(chunk))
                    writer.write(chunk);hasher.update(chunk);length+=len(chunk)
                writer.flush();os.fsync(writer.fileno());after=os.fstat(reader.fileno())
            identity=lambda st:(st.st_dev,st.st_ino,st.st_size,st.st_mtime_ns,st.st_ctime_ns)
            if identity(before)!=identity(after) or length!=entry['size_bytes'] or hasher.hexdigest()!=entry['sha256']:
                raise ValueError('migration_content_changed')
            os.fsync(root_fd)
        finally:os.close(root_fd)


def quarantined_records(manifest):
    """Validate the exact non-authorizing historical projection of a frozen manifest.

    Missing declared content is never tolerated without its explicit audit entry.
    This is a trusted offline constructor contract, not a caller-supplied skip list.
    """
    accounts={tuple(pair) for pair in manifest['accounts']}
    blobs={row['file_id'] for row in manifest['files']}
    life={row['file_id']:row for row in manifest['tables'].get('file_lifecycle',[])}
    expected={}
    for table in ('folder','file'):
        for row in manifest['tables'].get(table,[]):
            unknown=(row['tenant'],row['owner_account_id']) not in accounts
            reasons=[]
            if table=='file':
                if row['id'] in blobs:
                    if unknown:raise ValueError('migration_unresolved_owner')
                elif life.get(row['id'],{}).get('lifecycle')!='expired' or unknown:
                    reasons.append('missing_blob')
            if unknown:reasons.append('owner_unresolved')
            if reasons:expected[(table,row['id'])]=reasons
    actual={}
    rows=manifest.get('quarantine',[])
    if not isinstance(rows,list):raise ValueError('migration_invalid_quarantine')
    for row in rows:
        if not isinstance(row,dict) or set(row)!={'table','id','reasons'}:
            raise ValueError('migration_invalid_quarantine')
        key=(row['table'],row['id'])
        if key in actual:raise ValueError('migration_invalid_quarantine')
        actual[key]=row['reasons']
    if actual!=expected:raise ValueError('migration_invalid_quarantine')
    return actual


def verify_bundle(bundle_root, expected_digest):
    """Validate the entire frozen input before creating any target directory."""
    source=Path(bundle_root)
    if source.is_symlink():raise ValueError('migration_invalid_path')
    source=source.resolve()
    raw=_safe_file(source,'manifest.json').read_bytes()
    if hashlib.sha256(raw).hexdigest()!=expected_digest:
        raise ValueError('migration_manifest_changed')
    manifest=json.loads(raw)
    if manifest.get('schema_version')!=1 or not isinstance(manifest.get('source_epoch'),str):
        raise ValueError('migration_invalid_manifest')
    tables=manifest['tables'];scopes={tuple(p) for p in manifest['authorized_scopes']}
    accounts={tuple(p) for p in manifest['accounts']}
    if not isinstance(tables,dict) or set(tables)-{'folder','file','file_lifecycle','file_share','office_artifact'}:
        raise ValueError('migration_invalid_manifest')
    for scope in scopes|accounts:
        if len(scope)!=2:raise ValueError('migration_invalid_manifest')
        for ident in scope:_uuid(ident)
    if not scopes<=accounts:raise ValueError('migration_unresolved_owner')
    quarantine=quarantined_records(manifest)
    for table,id_keys in (('folder',('id','parent_id','tenant','owner_account_id')),
            ('file',('id','folder_id','tenant','owner_account_id')),
            ('file_lifecycle',('file_id','parent_id','artifact_id')),
            ('office_artifact',('file_id','tenant','account_id')),
            ('file_share',('file_id','recipient_id'))):
        for row in tables.get(table,[]):
            archived=(table,row.get('id')) in quarantine
            for key in id_keys:
                if archived and key in ('tenant','owner_account_id'):continue
                if table=='office_artifact' and ('file',row['file_id']) in quarantine and key in ('tenant','account_id'):continue
                if key in row and row[key] is not None:_uuid(row[key])
    for entry in manifest['files']:_uuid(entry['file_id'])
    indexed={};folders={}
    for table, index in [('folder',folders),('file',indexed)]:
        for row in tables.get(table,[]):
            ident=row['id']
            if ident in index:raise ValueError('migration_id_conflict')
            if (table,ident) in quarantine:continue
            if (row['tenant'],row['owner_account_id']) not in scopes:
                raise ValueError('migration_unresolved_owner')
            index[ident]=row
    for row in folders.values():
        seen={row['id']};parent=row.get('parent_id')
        while parent:
            if parent in seen:raise ValueError('migration_directory_cycle')
            other=folders.get(parent)
            if not other or (other['tenant'],other['owner_account_id'])!=(row['tenant'],row['owner_account_id']):
                raise ValueError('migration_directory_reference')
            seen.add(parent);parent=other.get('parent_id')
    for row in indexed.values():
        folder=folders.get(row.get('folder_id'))
        if row.get('folder_id') and (not folder or (folder['tenant'],folder['owner_account_id'])!=(row['tenant'],row['owner_account_id'])):
            raise ValueError('migration_directory_reference')
    for row in tables.get('file',[]):
        if ('file',row['id']) not in quarantine:continue
        name=row['name']
        if not isinstance(name,str) or not name or Path(name).name!=name or '\\' in name or '\x00' in name:
            raise ValueError('migration_invalid_path')
        absent=source/'blobs'/(row['id']+'_'+name)
        if absent.exists() or absent.is_symlink():raise ValueError('migration_content_changed')
    blobs={}
    for entry in manifest['files']:
        fid=entry['file_id'];row=indexed.get(fid)
        if row is None or fid in blobs:raise ValueError('migration_id_conflict')
        path=_safe_file(source,entry['path'])
        if path.stat().st_size!=entry['size_bytes'] or _hash(path)!=entry['sha256']:
            raise ValueError('migration_content_changed')
        if row.get('size_bytes') not in (0,entry['size_bytes']) or row.get('content_hash') not in (None,'',entry['sha256']):
            raise ValueError('migration_metadata_changed')
        if '/' in row['name'] or '\\' in row['name'] or '\x00' in row['name']:
            raise ValueError('migration_invalid_path')
        blobs[fid]={**entry,'source_path':path}
    lifecycle={r['file_id']:r for r in tables.get('file_lifecycle',[])}
    for fid in indexed:
        if fid not in blobs and lifecycle.get(fid,{}).get('lifecycle')!='expired':
            raise ValueError('migration_content_missing')
    versions=set()
    original_files={row['id']:row for row in tables.get('file',[])}
    for artifact in tables.get('office_artifact',[]):
        row=original_files.get(artifact['file_id'])
        if row is None or (artifact['tenant'],artifact['account_id'])!=(row['tenant'],row['owner_account_id']):
            raise ValueError('migration_office_identity')
        life=lifecycle.get(row['id'],{});version=life.get('version',1)
        identity=(row['tenant'],row['owner_account_id'],life.get('artifact_id') or row['id'],version)
        if type(version) is not int or version<1 or identity in versions:
            raise ValueError('migration_office_version_conflict')
        versions.add(identity)
        if not isinstance(json.loads(artifact['metadata']),dict):raise ValueError('migration_office_metadata')
    for grant in tables.get('file_share',[]):
        row=indexed.get(grant['file_id'])
        # Old FileStore deletions leave non-authorizing share tombstones.
        # Preserve these only as migration audit; never synthesize a source or
        # recipient and never convert them into an active typed grant.
        if row is None or (row['tenant'],grant['recipient_id']) not in accounts:continue
    _verify_resource_tree(source,manifest,indexed,blobs,scopes)
    return manifest,blobs


def _insert(db,table,row):
    columns={r[1] for r in db.execute('PRAGMA table_info('+table+')')}
    if not set(row)<=columns:raise ValueError('migration_schema_mismatch:'+table)
    keys=list(row)
    db.execute('INSERT INTO '+table+'('+','.join(keys)+') VALUES('+','.join('?' for _ in keys)+')',list(row.values()))


def _open_services(target,directory,storage_budget):
    files=FilesStore(target/'catalog.sqlite',target/'files')
    source=FileSourceService(files.db_path,files.files_dir)
    core=DatasetService(files.db_path,target/'datasets',source,storage_budget=storage_budget,
                        directory=directory,folder_validator=files.get_folder)
    assets=LibraryAssetService(core,files,files.files_dir,storage_budget=storage_budget)
    access=FileAccessService(files,assets)
    uploads=UploadService(files,assets,storage_budget,file_access=access)
    office=OfficeService(uploads)
    sharing=FileSharingService(files,assets,directory,access,uploads)
    return {'files':files,'datasets':core,'assets':assets,'access':access,
            'uploads':uploads,'office':office,'sharing':sharing}


def open_imported_bundle(target_root,*,manifest_sha256,directory,storage_budget):
    """Trusted inactive recovery; never imports over an existing directory."""
    if active_plugin.get() is not None:raise PermissionError('migration_platform_only')
    target=Path(target_root).absolute()
    for parent in (target,*target.parents):
        if parent.is_symlink():raise ValueError('migration_invalid_path')
    catalog=target/'catalog.sqlite'
    if not catalog.is_file() or catalog.is_symlink():raise ValueError('migration_import_state')
    with closing(sqlite3.connect(catalog.as_uri()+'?mode=ro',uri=True)) as db:
        row=db.execute('SELECT state FROM migration_import WHERE manifest_sha256=?',(manifest_sha256,)).fetchone()
        if row is None or row[0] not in ('ready','awaiting_budget'):raise ValueError('migration_import_state')
    return {'manifest_sha256':manifest_sha256,
            'services':_open_services(target,directory,storage_budget),'state':row[0]}


@dataclass(frozen=True)
class VerifiedResourceProjection:
    """Immutable offline result; root constructor, not a tenant credential."""
    payload: bytes

    @property
    def objects(self):
        return json.loads(self.payload)['objects']

    def verify(self, source_epoch, manifest_sha256):
        value=json.loads(self.payload)
        if value['source_epoch']!=source_epoch or value['manifest_sha256']!=manifest_sha256:
            raise ValueError('migration_manifest_changed')
        return self.payload


def verified_resource_projection(bundle_root, expected_digest, size_parser):
    """Fully verify frozen input before producing the complete finite projection.

    size_parser is the host's existing pure legacy format parser. The trusted
    offline command injects this result's verifier into platform constructors.
    Python root authority is trusted; this is not an opaque anti-root token.
    """
    if active_plugin.get() is not None:raise PermissionError('migration_platform_only')
    if not callable(size_parser):raise ValueError('migration_size_parser_required')
    manifest,_=verify_bundle(bundle_root,expected_digest)
    quarantine=quarantined_records(manifest)
    return VerifiedResourceProjection(_encoded({'source_epoch':manifest['source_epoch'],
        'manifest_sha256':expected_digest,'objects':_resource_objects(manifest,size_parser),
        'quarantine':[{'table':table,'id':ident,'reasons':reasons}
            for (table,ident),reasons in sorted(quarantine.items())]}))


_RESOURCE_SOURCES = {
    'dataset': ('index.sqlite','dataset_transaction','id','dataset'),
    'template': ('index.sqlite','dataset_template','id','dataset-template'),
    'scan': ('calculation-grants/index.sqlite','scan_grant','scan_ref','dataset-scan'),
}


def _resource_objects(manifest, size_parser):
    """Root plan from the verified frozen manifest; not an adoption authority."""
    archived={ident for table,ident in quarantined_records(manifest) if table=='file'}
    life={row['file_id']:row for row in manifest['tables'].get('file_lifecycle',[])}
    datasets=manifest.get('dataset_tables',{})
    assets={row['file_ref']:row for row in datasets.get('managed-assets/index.sqlite',{}).get('asset_transaction',[])}
    result=[]
    for row in manifest['tables']['file']:
        if row['id'] in archived:continue
        lifecycle=life.get(row['id'])
        if lifecycle and lifecycle['lifecycle']=='expired':continue
        size=int(row.get('size_bytes') or 0)
        if size<=0:size=size_parser(row.get('size'))
        temporary=int(row.get('size_bytes') or 0) if lifecycle and lifecycle.get('policy')=='excel-intake' and lifecycle['lifecycle']!='saved' else 0
        asset=assets.get(row['id'])
        resource=asset['asset_ref'] if asset else 'upload-'+hashlib.sha256(('legacy-upload:'+row['id']).encode()).hexdigest()[:32]
        result.append({'kind':'file','source':row,'lifecycle':lifecycle,'resource_id':resource,
            'purpose':'library-asset' if asset else 'library-upload','size_bytes':size,'count':1,'temporary_bytes':temporary})
    for kind,(relative,table,key,purpose) in _RESOURCE_SOURCES.items():
        for row in datasets.get(relative,{}).get(table,[]):
            if kind=='dataset':
                if row['bytes']<=0:continue
                size=row['bytes'] if row['state']=='committed' else row['bytes']*2
                count=1;temporary=0 if row['state']=='committed' else row['bytes']
            elif kind=='template':size=row['bytes'];count=1;temporary=0
            else:
                if row['state'] not in ('preparing','open','cleanup_pending') or row['reserved_bytes']<=0:continue
                size=temporary=row['reserved_bytes'];count=0
            result.append({'kind':kind,'source':row,'lifecycle':None,'resource_id':row[key],
                'purpose':purpose,'size_bytes':size,'count':count,'temporary_bytes':temporary})
    return result



def import_bundle(bundle_root, *, expected_digest, target_root, directory,
                  before_write, storage_budget=None, verify_inactive_append=None):
    """Import a new library, or append private saved files to a verified clone."""
    if active_plugin.get() is not None:raise PermissionError('migration_platform_only')
    if not callable(before_write):raise ValueError('migration_budget_required')
    target=Path(target_root)
    for parent in (target,*target.parents):
        if parent.is_symlink():raise ValueError('migration_invalid_path')
    append=verify_inactive_append is not None
    if append:
        if (not callable(verify_inactive_append) or not target.is_dir()
                or verify_inactive_append(target) is not True):
            raise ValueError('migration_inactive_append_required')
    elif target.exists() and (target.is_symlink() or any(target.iterdir())):
        raise ValueError('migration_target_not_empty')
    manifest,blobs=verify_bundle(bundle_root,expected_digest)
    tables=manifest['tables']
    if append:
        files=tables.get('file',[])
        lives=tables.get('file_lifecycle',[])
        if (not files or any(rows for name,rows in tables.items() if name not in ('file','file_lifecycle'))
                or any(manifest.get(key) for key in ('dataset_files','dataset_indexes','dataset_tables'))
                or quarantined_records(manifest) or {row['id'] for row in files}!=set(blobs)
                or {row['file_id'] for row in lives}!=set(blobs)
                or any(row.get('shared') or row.get('folder_id') for row in files)
                or any(row.get('lifecycle')!='saved' or row.get('parent_id') or row.get('conversation_id')
                       for row in lives)):
            raise ValueError('migration_append_only_private_saved_files')
    target.mkdir(parents=True,exist_ok=True,mode=0o700)
    _copy_tree(Path(bundle_root).resolve(),target,manifest,before_write)
    services=_open_services(target,directory,storage_budget)
    files,core,assets,access,uploads,office,sharing=(services[key] for key in
        ('files','datasets','assets','access','uploads','office','sharing'))
    share_map={};quarantine=quarantined_records(manifest)
    archived_files={ident for table,ident in quarantine if table=='file'}
    try:
        with files._engine._lifecycle_db() as db:
            db.execute('CREATE TABLE IF NOT EXISTS migration_record_tombstone(source_table TEXT NOT NULL,source_key TEXT NOT NULL,reasons_json TEXT NOT NULL,source_json TEXT NOT NULL,PRIMARY KEY(source_table,source_key))')
            for table,records in tables.items():
                for row in records:
                    key=row.get('id') if table in ('file','folder') else row.get('file_id')
                    reasons=quarantine.get((table,key)) if table in ('file','folder') else quarantine.get(('file',key))
                    if reasons:
                        source_key=key+':'+row['recipient_id'] if table=='file_share' else key
                        _insert(db,'migration_record_tombstone',{'source_table':table,'source_key':source_key,
                            'reasons_json':_canonical(reasons).decode(),'source_json':_canonical(row).decode()})
                    elif table in ('folder','file','file_lifecycle'):_insert(db,table,row)
            for fid,entry in blobs.items():
                db.execute("UPDATE file SET content_hash=? WHERE id=? AND (content_hash IS NULL OR content_hash='')",(entry['sha256'],fid))
            db.execute('CREATE TABLE IF NOT EXISTS migration_import(manifest_sha256 TEXT PRIMARY KEY,source_epoch TEXT NOT NULL,state TEXT NOT NULL)')
            db.execute('INSERT INTO migration_import VALUES(?,?,?)',(expected_digest,manifest['source_epoch'],'copying'))
            db.execute('CREATE TABLE IF NOT EXISTS migration_asset_tombstone(asset_ref TEXT PRIMARY KEY,file_ref TEXT NOT NULL,source_state TEXT NOT NULL)')
            for asset in manifest.get('dataset_tables',{}).get('managed-assets/index.sqlite',{}).get('asset_transaction',[]):
                if asset['file_ref'] not in {r['id'] for r in tables['file']}:
                    _insert(db,'migration_asset_tombstone',{'asset_ref':asset['asset_ref'],'file_ref':asset['file_ref'],'source_state':asset['state']})
        files.files_dir.mkdir(exist_ok=True,mode=0o700)
        rows={r['id']:r for r in tables['file']}
        root_fd=os.open(files.files_dir,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
        try:
            for fid,entry in blobs.items():
                row=rows[fid];leaf=fid+'_'+row['name']
                if not leaf or Path(leaf).name!=leaf:raise ValueError('migration_invalid_path')
                digestor=hashlib.sha256();written=0
                source_fd=os.open(entry['source_path'],os.O_RDONLY|os.O_NOFOLLOW)
                try:
                    destination_fd=os.open(leaf,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600,dir_fd=root_fd)
                except BaseException:
                    os.close(source_fd);raise
                with os.fdopen(source_fd,'rb') as reader,os.fdopen(destination_fd,'wb') as writer:
                    old=os.fstat(reader.fileno())
                    if not stat.S_ISREG(old.st_mode) or old.st_nlink!=1:raise ValueError('migration_content_changed')
                    while chunk:=reader.read(1024*1024):
                        before_write(row,written+len(chunk));writer.write(chunk)
                        digestor.update(chunk);written+=len(chunk)
                    writer.flush();os.fsync(writer.fileno());current=os.fstat(reader.fileno())
                if ((old.st_dev,old.st_ino,old.st_size,old.st_mtime_ns,old.st_ctime_ns)!=
                        (current.st_dev,current.st_ino,current.st_size,current.st_mtime_ns,current.st_ctime_ns)
                        or written!=entry['size_bytes'] or digestor.hexdigest()!=entry['sha256']):
                    raise ValueError('migration_content_changed')
            os.fsync(root_fd)
        finally:os.close(root_fd)
        lifecycle={r['file_id']:r for r in tables.get('file_lifecycle',[])}
        artifacts={r['file_id']:r for r in tables.get('office_artifact',[])}
        refs={fid:_identity('legacy-office',fid) for fid in artifacts}
        asset_files={row['file_ref'] for row in manifest.get('dataset_tables',{}).get('managed-assets/index.sqlite',{}).get('asset_transaction',[])}
        with uploads._db() as db:
            for fid,entry in blobs.items():
                if fid in asset_files:continue
                row=rows[fid];life=lifecycle.get(fid,{})
                ref=_identity('legacy-upload',fid);created=row['created_at']
                values={k:None for k in (r[1] for r in db.execute('PRAGMA table_info(upload_transaction)'))}
                values.update(upload_ref=ref,resource_id='upload-'+ref,tenant=row['tenant'],owner=row['owner_account_id'],
                    idempotency_key='legacy-'+fid,fingerprint=expected_digest,file_ref=fid,result_file_ref=fid,
                    name=row['name'],content_type=row['type'] or 'application/octet-stream',folder_id=row.get('folder_id'),
                    purpose='ordinary',save_original=int(life.get('lifecycle','saved')=='saved'),
                    expected_size=entry['size_bytes'],expected_sha256=entry['sha256'],received=entry['size_bytes'],
                    state='published' if life.get('lifecycle','saved')=='saved' else 'published_temporary',version=1,
                    stage_expires_at=created,retention_expires_at=life.get('expires_at'),file_version=life.get('version',1),
                    reserve_request='',created_at=created,updated_at=created,office_binding=refs.get(fid))
                _insert(db,'upload_transaction',values)
        with office._db() as db:
            for fid,artifact in artifacts.items():
                row=rows[fid];entry=blobs.get(fid);life=lifecycle.get(fid,{})
                if 'owner_unresolved' in quarantine.get(('file',fid),[]):continue
                if (artifact['tenant'],artifact['account_id'])!=(row['tenant'],row['owner_account_id']):
                    raise ValueError('migration_office_identity')
                metadata=json.loads(artifact['metadata']);parent=life.get('parent_id')
                group=life.get('artifact_id') or fid;version=life.get('version',1);ref=refs[fid]
                _insert(db,'office_lineage',{'office_ref':ref,'tenant':row['tenant'],'owner':row['owner_account_id'],
                    'artifact_ref':group,'artifact_version':version,'file_ref':fid,'parent_office_ref':refs.get(parent),
                    'parent_file_id':parent,'parent_file_version':lifecycle.get(parent,{}).get('version'),
                    'parent_sha256':blobs.get(parent,{}).get('sha256')})
                if entry is None:continue # Retain inaccessible history as a version high-water mark.
                receipt={'file_ref':fid,'version':version,'file_version':version,'artifact_ref':group,
                    'artifact_version':version,'parent_file_id':parent,'sha256':entry['sha256'],
                    'size_bytes':entry['size_bytes'],'lifecycle':life.get('lifecycle','saved')}
                _insert(db,'office_operation',{'id':ref,'tenant':row['tenant'],'owner':row['owner_account_id'],
                    'idempotency_key':'legacy-'+fid,'fingerprint':expected_digest,
                    'conversation_id':life.get('conversation_id') or metadata.get('conversation_id') or 'legacy-import',
                    'metadata':_canonical(metadata).decode(),'upload_ref':_identity('legacy-upload',fid),
                    'state':'complete','receipt':_canonical(receipt).decode(),'created_at':row['created_at'],'updated_at':row['created_at']})

        with sharing._db() as db:
            db.execute('CREATE TABLE IF NOT EXISTS migration_share_tombstone(legacy_key TEXT PRIMARY KEY,reason TEXT NOT NULL,source_json TEXT NOT NULL)')
            accounts={tuple(item) for item in manifest.get('accounts',[])}
            for old in tables.get('file_share',[]):
                fid=old['file_id'];row=rows.get(fid);entry=blobs.get(fid)
                if fid in archived_files:continue
                if row is None or (row['tenant'],old['recipient_id']) not in accounts:
                    _insert(db,'migration_share_tombstone',{'legacy_key':fid+':'+old['recipient_id'],'reason':'source_deleted' if row is None else 'recipient_unavailable','source_json':_canonical(old).decode()})
                    continue
                if entry is None:continue
                life=lifecycle.get(fid,{});version=life.get('version',1)
                typed=digest({'file_id':fid,'file_version':version,'sha256':entry['sha256']})
                key=fid+':'+old['recipient_id'];ref=_identity('legacy-share',key)
                expiry=life.get('expires_at')
                if life.get('lifecycle')=='temporary' and expiry is None:
                    expiry=(datetime.fromisoformat(life['used_at'])+timedelta(days=15)).isoformat()
                _insert(db,'file_share_grant',{'id':ref,'tenant':row['tenant'],'owner':row['owner_account_id'],
                    'recipient':old['recipient_id'],'file_id':fid,'file_version':version,'sha256':entry['sha256'],
                    'size':entry['size_bytes'],'name':row['name'],'content_type':row['type'] or 'application/octet-stream',
                    'typed_version':typed,'source_expires_at':expiry,'state':'active','idem':'legacy-'+ref,
                    'fingerprint':digest({'file':fid,'version':typed,'recipient':old['recipient_id']}),
                    'created_at':old.get('granted_at',row['created_at'])})
                share_map[key]=ref
        with files._engine._lifecycle_db() as db:
            db.execute("UPDATE migration_import SET state='awaiting_budget' WHERE manifest_sha256=?",(expected_digest,))
        return {'manifest_sha256':expected_digest,'file_count':len(rows),'legacy_share_map':share_map,
            'services':{'files':files,'access':access,'sharing':sharing,'office':office,'uploads':uploads,'assets':assets,'datasets':core},
            'state':'awaiting_budget'}
    except BaseException:
        files.close()
        raise


def install_budget_receipts(imported,objects,receipts,*,verify_inactive=None):
    """Root adoption completion; persist exact sole-ledger receipts in own journals.

    No ordinary RPC accepts these receipts or changes migration activation.
    Replaying an identical batch is harmless; a different allocation conflicts.
    """
    if active_plugin.get() is not None:raise PermissionError('migration_platform_only')
    services=imported['services'];files=services['files'];assets=services['assets'];core=services['datasets']
    expected={row['source'].get('scan_ref',row['source'].get('id')):row for row in objects}
    if set(expected)!=set(receipts):raise ValueError('migration_budget_receipt_missing')
    for ident,item in expected.items():
        receipt=receipts[ident]
        if (receipt.get('provider_id')!='resource-library' or receipt.get('resource_id')!=item['resource_id']
                or receipt.get('purpose')!=item['purpose'] or type(receipt.get('revision')) is not int
                or receipt['revision']<1 or receipt.get('state') not in ('committed','reserved','cleanup_pending')
                or any(receipt.get(key)!=item[key] for key in ('size_bytes','count','temporary_bytes'))):
            raise ValueError('migration_budget_receipt_invalid')
    for ident,item in expected.items():
        receipt=receipts[ident];tenant=item['source']['tenant'];owner=item['source'].get('owner_account_id',item['source'].get('owner'))
        service=assets if item.get('kind','file')=='file' else core
        with service._budget_db() as db:
            prior=db.execute('SELECT * FROM allocation WHERE resource_id=?',(item['resource_id'],)).fetchone()
            db.execute('CREATE TABLE IF NOT EXISTS migration_allocation(resource_id TEXT PRIMARY KEY,manifest_sha256 TEXT NOT NULL,receipt TEXT NOT NULL)')
            original=db.execute('SELECT * FROM migration_allocation WHERE resource_id=?',(item['resource_id'],)).fetchone()
            if prior is not None:
                old=json.loads(prior['receipt'])
                if prior['tenant']!=tenant or prior['owner']!=owner or prior['purpose']!=item['purpose']:
                    raise ValueError('migration_budget_receipt_conflict')
                if old!=receipt:
                    # Same frozen batch may advance its original reservation after
                    # inactive rollback. Never replace an actual consumer's state.
                    if (not callable(verify_inactive) or verify_inactive() is not True
                            or original is None or original['manifest_sha256']!=imported['manifest_sha256']
                            or json.loads(original['receipt'])!=old or prior['pending_request']
                            or old.get('reservation_id')!=receipt['reservation_id']
                            or old.get('revision',0)>=receipt['revision']):
                        raise ValueError('migration_budget_receipt_conflict')
            db.execute("INSERT INTO allocation(resource_id,tenant,owner,purpose,receipt,pending_request) VALUES(?,?,?,?,?,'') ON CONFLICT(resource_id) DO UPDATE SET receipt=excluded.receipt",
                (item['resource_id'],tenant,owner,item['purpose'],_encoded(receipt).decode()))
            db.execute('INSERT INTO migration_allocation VALUES(?,?,?) ON CONFLICT(resource_id) DO UPDATE SET receipt=excluded.receipt',
                (item['resource_id'],imported['manifest_sha256'],_encoded(receipt).decode()))
    with files._engine._lifecycle_db() as db:
        record=db.execute('SELECT state FROM migration_import WHERE manifest_sha256=?',(imported['manifest_sha256'],)).fetchone()
        if record is None or record['state'] not in ('awaiting_budget','ready'):raise ValueError('migration_import_state')
        db.execute("UPDATE migration_import SET state='ready' WHERE manifest_sha256=?",(imported['manifest_sha256'],))
    imported['state']='ready'
    return {'state':'ready','allocations':len(receipts)}
