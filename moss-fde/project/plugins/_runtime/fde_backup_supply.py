"""Trusted backup supply for the independent FDE instance."""
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import sqlite3
import stat
import tempfile
from types import SimpleNamespace

from dsh_plugin_runtime.backup import BackupRegistry, backup_subject
from dsh_plugin_runtime import backup_sqlite
from dsh_plugin_runtime.backup_sqlite import ScopedSQLiteProvider
from dsh_plugin_runtime.host import HostError


def instance_key(path, create):
    def load():
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, 'rb') as handle:
            mode = os.fstat(handle.fileno()).st_mode
            if not stat.S_ISREG(mode) or mode & 0o077:
                raise ValueError('backup_key_invalid')
            value = handle.read(33)
        if len(value) != 32:
            raise ValueError('backup_key_invalid')
        return value
    try:
        return load()
    except FileNotFoundError:
        if not create:
            raise ValueError('backup_key_missing') from None
    if any((path.parent/'backup-vault').rglob('*.manifest')):
        raise ValueError('backup_key_missing')
    fd, temporary = tempfile.mkstemp(prefix='.backup-key-', dir=path.parent)
    try:
        with os.fdopen(fd, 'wb') as handle:
            handle.write(secrets.token_bytes(32))
            handle.flush()
            os.fsync(handle.fileno())
        try:
            os.link(temporary, path)
        except FileExistsError:
            pass
        return load()
    finally:
        Path(temporary).unlink(missing_ok=True)


class TenantBackupProvider(ScopedSQLiteProvider):
    def __init__(self, target, path, specs, *, scope, name):
        self.expected_path = Path(path).absolute()
        self._target_available=None
        super().__init__(target, path, specs, scope=scope,
            name=name, authorize=lambda p: {'platform:admin','backup:tenant'} <= p.permissions,
            supports_restore=False, data_scopes=('tenant',))
        # The grant freezes the actual shipped provider plan, independent of
        # the deployment's absolute path and mutable source records.
        digest=hashlib.sha256(scope.encode()+b'\0')
        for component in (Path(__file__),Path(backup_sqlite.__file__)):
            digest.update(hashlib.sha256(component.read_bytes()).digest())
        self.digest=digest.hexdigest()

    def describe(self, p):
        info=super().describe(backup_subject(p,'tenant'))
        if self._target_available is not None and not self._target_available(self.target_id):
            return {**info,'ready':False,'limitation':'backup_target_disabled'}
        return info

    def connect(self):
        if self.expected_path.resolve() != self.expected_path:
            raise ValueError('backup_source_outside_instance')
        return sqlite3.connect(self.expected_path.as_uri()+'?mode=ro',uri=True,timeout=5)

    @staticmethod
    def tenant(p):
        if p.data_scope!='tenant':
            raise PermissionError('backup_tenant_authorization_required')
        return 'tenant=?',(p.tenant_id,)


class TaskBackupProvider(TenantBackupProvider):
    def __init__(self, path):
        super().__init__('fde-task-management',path,self._scope,scope='fde-task-sqlite',name='任务台及附件')

    @classmethod
    def _scope(cls,p):
        return {**{name:cls.tenant(p) for name in ('tasks','rules','requests','aliases','task_settings','attachments')},
                'sequence':('id=1',())}

    def validate_restore(self, p, staged, manifest):
        result = super().validate_restore(p,staged,manifest)
        path = Path(staged)/'database.sqlite'
        with closing(sqlite3.connect(path.as_uri()+'?mode=ro',uri=True)) as db:
            if db.execute('''SELECT 1 FROM attachments a
                WHERE NOT EXISTS(SELECT 1 FROM tasks t WHERE t.tenant=a.tenant AND t.id=a.task_id)
                LIMIT 1''').fetchone():
                raise ValueError('restore_attachment_reference_missing')
            result['attachment_count'] = db.execute('SELECT count(*) FROM attachments').fetchone()[0]
        return result


class VersionBackupProvider(TenantBackupProvider):
    def __init__(self,path):
        super().__init__('version-records',path,lambda p:{'version_record':self.tenant(p)},
                         scope='fde-version-sqlite',name='版本登记及历史组合')

    def validate_restore(self,p,staged,manifest):
        result=super().validate_restore(p,staged,manifest)
        with closing(sqlite3.connect((Path(staged)/'database.sqlite').as_uri()+'?mode=ro',uri=True)) as db:
            result['version_record_count']=db.execute('SELECT count(*) FROM version_record').fetchone()[0]
        return result


class BugBackupProvider(TenantBackupProvider):
    def __init__(self,path):
        super().__init__('diagnostics',path,self._scope,scope='fde-bug-sqlite',name='Bug 记录、进展及附件')

    @classmethod
    def _scope(cls,p):
        _,args=cls.tenant(p)
        scoped='submitter_tenant_id=? AND receiver_tenant_id=?'
        records='SELECT feedback_id FROM feedback_records WHERE '+scoped
        child='feedback_id IN ('+records+')'
        return {'feedback_records':(scoped,args*2),
                'feedback_prepared':('0',()),
                'feedback_progress':(child,args*2),
                'feedback_materials':(child+' AND prepared_id IS NULL AND tenant_id=? AND account_id='
                    '(SELECT f.submitter_account_id FROM feedback_records f WHERE f.feedback_id=feedback_materials.feedback_id)',args*3),
                'feedback_material_chunks':('material_id IN (SELECT m.material_id FROM feedback_materials m '
                    'JOIN feedback_records f ON f.feedback_id=m.feedback_id WHERE f.'+scoped+
                    ' AND m.prepared_id IS NULL AND m.tenant_id=f.submitter_tenant_id AND m.account_id=f.submitter_account_id)',args*2)}

    @staticmethod
    def _verify(root,budget=None):
        path=root/'database.sqlite'
        with closing(sqlite3.connect(path.as_uri()+'?mode=ro',uri=True)) as db:
            db.execute('PRAGMA trusted_schema=OFF')
            count=attachments=0
            for feedback_id,raw in db.execute('SELECT feedback_id,snapshot_json FROM feedback_records'):
                count+=1
                refs={}
                for item in json.loads(raw).get('materials',[]):
                    if item.get('access')=='frozen':
                        identifier=item['material_id']
                        if identifier in refs:
                            raise ValueError('bug_material_reference_duplicate')
                        refs[identifier]=(item['source_sha256'],item['size'])
                for identifier,sha,size in db.execute('SELECT material_id,source_sha256,size FROM feedback_materials '
                                                       'WHERE feedback_id=?',(feedback_id,)):
                    if refs.pop(identifier,None)!=(sha,size):
                        raise ValueError('bug_material_reference_invalid')
                    digest=hashlib.sha256()
                    seen=0
                    for index,(seq,offset,chunk_sha,content) in enumerate(db.execute(
                        'SELECT chunk_index,offset,source_sha256,content FROM feedback_material_chunks '
                        'WHERE material_id=? ORDER BY chunk_index',(identifier,))):
                        if budget:
                            budget.check()
                        if seq!=index or offset!=seen or hashlib.sha256(content).hexdigest()!=chunk_sha:
                            raise ValueError('bug_material_chunk_invalid')
                        digest.update(content)
                        seen+=len(content)
                    if seen!=size or digest.hexdigest()!=sha:
                        raise ValueError('bug_material_digest_invalid')
                    attachments+=1
                if refs:
                    raise ValueError('bug_material_reference_missing')
            progress=db.execute('SELECT count(*) FROM feedback_progress').fetchone()[0]
        return dict(bug_record_count=count,bug_progress_count=progress,bug_attachment_count=attachments)

    def snapshot(self,p,destination,*,budget=None):
        result=super().snapshot(p,destination,budget=budget)
        self._verify(Path(destination),budget)
        return result

    def validate_restore(self,p,staged,manifest):
        return {**super().validate_restore(p,staged,manifest),**self._verify(Path(staged))}


def testing_assets(database):
    """Resolve only typed local material references in the frozen SQLite copy."""
    assets={}
    with closing(sqlite3.connect(database.as_uri()+'?mode=ro',uri=True)) as db:
        db.execute('PRAGMA trusted_schema=OFF')
        for identifier,raw in db.execute("SELECT id,data FROM records WHERE kind='material' ORDER BY id"):
            row=json.loads(raw)
            digest,size=row.get('source_sha256'),row.get('source_bytes')
            if (row.get('id')!=identifier or not re.fullmatch(r'[a-f0-9]{32}',identifier)
                    or type(digest) is not str or not re.fullmatch(r'[a-f0-9]{64}',digest)
                    or type(size) is not int or size<=0):
                raise ValueError('testing_material_metadata_invalid')
            assets[identifier]=(digest,size)
        for kind,raw in db.execute("SELECT kind,data FROM records WHERE kind IN ('case','run','regression_case','regression_run')"):
            row=json.loads(raw)
            case=row.get('case_snapshot',{}) if kind in {'run','regression_run'} else row
            if kind in {'case','run'}:
                for ref in case.get('materials',[]):
                    if ref.get('asset_id') and assets.get(ref['asset_id'])!=(ref.get('source_sha256'),ref.get('source_bytes')):
                        raise ValueError('testing_material_reference_missing')
            else:
                for prefix in ('input','baseline'):
                    asset=assets.get(case.get(prefix+'_asset'))
                    if asset is None or asset[0]!=case.get(prefix+'_sha256'):
                        raise ValueError('testing_regression_reference_missing')
                if kind=='regression_run' and row.get('output_asset'):
                    asset=assets.get(row['output_asset'])
                    if asset is None or asset[0]!=row.get('actual_sha256'):
                        raise ValueError('testing_regression_reference_missing')
        count=db.execute('SELECT count(*) FROM records').fetchone()[0]
    return assets,count


def check_material(path,expected,total=0,budget=None,output=None,*,kind='testing_material'):
    if path.parent.resolve()!=path.parent:
        raise HostError(kind+'_path_invalid')
    sha=hashlib.sha256()
    digest,size=expected
    seen=0
    try:
        fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
    except FileNotFoundError:
        raise HostError(kind+'_missing') from None
    except OSError:
        raise HostError(kind+'_path_invalid') from None
    with os.fdopen(fd,'rb') as handle:
        info=os.fstat(handle.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_size!=size:
            raise HostError(kind+'_changed')
        while chunk:=handle.read(256*1024):
            seen+=len(chunk)
            if budget:
                budget.check(total+seen)
            if seen>size:
                raise HostError(kind+'_changed')
            sha.update(chunk)
            if output is not None:
                output.write(chunk)
    if seen!=size or sha.hexdigest()!=digest:
        raise HostError(kind+'_changed')


class TestingBackupProvider(TenantBackupProvider):
    def __init__(self,path):
        super().__init__('fde-testing',path,lambda p:{'records':self.tenant(p)},
                         scope='fde-testing-local',name='测试历史及本地原件')

    def snapshot(self,p,destination,*,budget=None):
        result=super().snapshot(p,destination,budget=budget)
        root=Path(destination)
        database=root/'database.sqlite'
        assets,_=testing_assets(database)
        total=database.stat().st_size
        if assets:
            (root/'materials').mkdir(mode=0o700)
        for identifier,metadata in assets.items():
            relative='materials/'+identifier
            with (root/relative).open('xb') as handle:
                check_material(self.expected_path.parent/relative,metadata,total,budget,handle)
            total+=metadata[1]
            result['files'].append(relative)
        return result

    def validate_restore(self,p,staged,manifest):
        result=super().validate_restore(p,staged,manifest)
        # The transport owns this temp root; macOS may report it through
        # /var even when the actual location starts with /private/var.
        root=Path(staged).resolve(strict=True)
        assets,count=testing_assets(root/'database.sqlite')
        folder=root/'materials'
        if folder.is_symlink() or (set(p.name for p in folder.iterdir()) if folder.exists() else set())!=set(assets):
            raise ValueError('testing_material_restore_set_invalid')
        for identifier,metadata in assets.items():
            check_material(folder/identifier,metadata)
        return {**result,'testing_record_count':count,'local_material_count':len(assets)}


class ResourceBackupProvider(TenantBackupProvider):
    """Back up workspace folders and stored file originals, excluding grants and transient work."""
    def __init__(self,path):
        super().__init__('resource-library',path,self._scope,
                         scope='fde-resource-saved-files',name='资源库目录及已保存原件')

    @classmethod
    def _scope(cls,p):
        tenant,args=cls.tenant(p)
        saved="id IN (SELECT file_id FROM file_lifecycle WHERE lifecycle='saved')"
        return {'folder':(tenant,args),'file':(tenant+' AND '+saved,args),
                'file_lifecycle':('file_id IN (SELECT id FROM file WHERE '+tenant+') AND lifecycle=\'saved\'',args)}

    @staticmethod
    def _assets(root):
        path=root/'database.sqlite'
        assets={}
        with closing(sqlite3.connect(path.as_uri()+'?mode=ro',uri=True)) as db:
            db.execute('PRAGMA trusted_schema=OFF')
            for table,parent in (('folder','parent_id'),('file','folder_id')):
                if db.execute(f'SELECT 1 FROM {table} x WHERE x.{parent} IS NOT NULL AND NOT EXISTS '
                              f'(SELECT 1 FROM folder f WHERE f.id=x.{parent} AND f.tenant=x.tenant '
                              'AND f.owner_account_id=x.owner_account_id) LIMIT 1').fetchone():
                    raise ValueError('resource_folder_reference_invalid')
            for identifier,name,sha,size in db.execute('SELECT id,name,content_hash,size_bytes FROM file'):
                if (not re.fullmatch(r'[A-Za-z0-9_-]{1,100}',identifier)
                        or not name or len(name)>240 or name in {'.','..'} or any(
                            ch in '/\\' or ord(ch)<32 or ord(ch)==127 for ch in name)
                        or type(sha) is not str or not re.fullmatch(r'[a-f0-9]{64}',sha)
                        or type(size) is not int or size<0):
                    raise ValueError('resource_file_metadata_invalid')
                assets[identifier+'_'+name]=(sha,size)
            folders=db.execute('SELECT count(*) FROM folder').fetchone()[0]
        return assets,folders

    def snapshot(self,p,destination,*,budget=None):
        result=super().snapshot(p,destination,budget=budget)
        root=Path(destination).resolve(strict=True)
        assets,_=self._assets(root)
        total=(root/'database.sqlite').stat().st_size
        if assets:
            (root/'files').mkdir(mode=0o700)
        for leaf,metadata in assets.items():
            relative='files/'+leaf
            with (root/relative).open('xb') as handle:
                check_material(self.expected_path.parent/relative,metadata,total,budget,handle,kind='resource_file')
            total+=metadata[1]
            result['files'].append(relative)
        return result

    def validate_restore(self,p,staged,manifest):
        result=super().validate_restore(p,staged,manifest)
        root=Path(staged).resolve(strict=True)
        assets,folders=self._assets(root)
        folder=root/'files'
        if folder.is_symlink() or (set(p.name for p in folder.iterdir()) if folder.exists() else set())!=set(assets):
            raise ValueError('resource_file_restore_set_invalid')
        for leaf,metadata in assets.items():
            check_material(folder/leaf,metadata,kind='resource_file')
        return {**result,'resource_folder_count':folders,'resource_file_count':len(assets)}


def standalone_backup_services(*, instance, runtime, account_lookup, access, target_available=None):
    from app.backup_services import BackupCrypto, BackupIdentity
    instance, runtime = Path(instance), Path(runtime).absolute()
    if runtime.parent != instance or runtime.resolve() != runtime:
        raise ValueError('standalone_backup_runtime_invalid')
    registry = BackupRegistry()
    for provider in (TaskBackupProvider(runtime/'fde-task-management/tasks.sqlite3'),
                     TestingBackupProvider(runtime/'fde-testing/testing.sqlite3'),
                     BugBackupProvider(runtime/'diagnostics/feedback.sqlite3'),
                     ResourceBackupProvider(runtime/'resource-library/catalog.sqlite'),
                     VersionBackupProvider(runtime/'version-records/version-records.sqlite3')):
        provider._target_available=target_available
        registry.register(SimpleNamespace(plugin_id=provider.target_id),provider)
    key = instance/'backup-key'
    cipher = BackupCrypto(load_key=lambda create:instance_key(key,create))
    return dict(backup_registry=registry, backup_cipher=cipher,
                backup_identity=BackupIdentity(account_lookup), plugin_access=access)
