"""Stdlib-only deployment bootstrap, before importing the public runtime.

The reviewed wheel is the complete authority for cached bytes. No SDK code is
executed to decide which package to load, and a broken cache is never repaired.
"""
import base64
import csv
from email.parser import BytesParser
import fcntl
import hashlib
import io
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import sys
import tempfile
import time
import zipfile

_MAX_WHEEL=64*1024*1024
_MAX_TOTAL=128*1024*1024
_MAX_FILE=16*1024*1024
_MAX_FILES=1024


def _no_links(path):
    return not any(part.is_symlink() for part in (path,*path.parents))


def _inventory(raw, *, package='dsh_plugin_runtime'):
    try:
        if package not in {'dsh_plugin_runtime', 'dsh_plugin_sdk'}:raise ValueError
        result={};total=0;names=set()
        with zipfile.ZipFile(io.BytesIO(raw)) as archive:
            if len(archive.infolist())>_MAX_FILES:raise ValueError
            for item in archive.infolist():
                name=item.filename
                parts=PurePosixPath(name).parts
                mode=item.external_attr>>16
                if (not name or name.startswith('/') or '\\' in name or '\x00' in name
                        or any(part in ('','.','..') for part in name.rstrip('/').split('/'))
                        or len(name)>512 or name in names or item.flag_bits&1
                        or stat.S_IFMT(mode) not in (0,stat.S_IFREG,stat.S_IFDIR)
                        or not parts or not (parts[0]==package or re.fullmatch(re.escape(package)+r'-[A-Za-z0-9_.+-]+\.dist-info',parts[0]))
                        or any(part=='__pycache__' for part in parts) or name.endswith(('.pyc','.pyo','.pth'))):
                    raise ValueError
                names.add(name)
                if item.is_dir():continue
                if not 0<=item.file_size<=_MAX_FILE:raise ValueError
                total+=item.file_size
                if total>_MAX_TOTAL:raise ValueError
                data=archive.read(item)
                if len(data)!=item.file_size:raise ValueError
                result[name]=(data,hashlib.sha256(data).hexdigest())
        if package+'/__init__.py' not in result:raise ValueError
        if package=='dsh_plugin_sdk':return result
        native=json.loads(result['dsh_plugin_runtime/_native/SHA256.json'][0])
        if not isinstance(native,dict) or len(native)!=15:raise ValueError
        for name,digest in native.items():
            data,actual=result['dsh_plugin_runtime/_native/'+name]
            if actual!=digest:raise ValueError
        if {name.removeprefix('dsh_plugin_runtime/_native/') for name in result
                if name.startswith('dsh_plugin_runtime/_native/') and not name.endswith('/SHA256.json')}!=set(native):raise ValueError
        return result
    except (OSError,ValueError,KeyError,TypeError,zipfile.BadZipFile,RuntimeError):
        raise RuntimeError('runtime_public_package_unavailable') from None


def _inspect_public_sdk(runtime_inventory):
    """Read-only split-v1 check. Unsupported dependency syntax fails closed.

    Both full wheel hashes remain separate; no public package code is executed.
    This bootstrap supports the initial >=1.0.0,<2 contract only. Future contract
    syntax must be deliberately supported before it can be adopted.
    """
    def metadata(inventory, package):
        keys=[name for name in inventory if re.fullmatch(re.escape(package)+r'-[^/]+\.dist-info/METADATA',name)]
        if len(keys)!=1:raise ValueError
        message=BytesParser().parsebytes(inventory[keys[0]][0])
        if message.get_all('Name')!=[package.replace('_','-')] or len(message.get_all('Version',[]))!=1:raise ValueError
        return message
    wheel=os.environ.get('DSH_PLUGIN_SDK_WHEEL')
    expected=os.environ.get('DSH_PLUGIN_SDK_WHEEL_SHA256')
    try:
        # Legacy wheels may predate metadata validation; no new input is inferred.
        if not any(name.endswith('.dist-info/METADATA') for name in runtime_inventory):
            if wheel is not None or expected is not None:raise ValueError
            return None
        runtime=metadata(runtime_inventory,'dsh_plugin_runtime')
        requirements=[value for value in runtime.get_all('Requires-Dist',[])
                      if re.match(r'dsh[-_]plugin[-_]sdk(?:\b|\[)',value,re.I)]
        if not requirements:
            if wheel is not None or expected is not None:raise ValueError
            return None
        if (len(requirements)!=1 or re.sub(r'\s','',requirements[0]).lower()
                not in {'dsh-plugin-sdk<2,>=1.0.0','dsh-plugin-sdk>=1.0.0,<2'}):raise ValueError
        if (not isinstance(wheel,str) or not Path(wheel).is_absolute()
                or not isinstance(expected,str) or not re.fullmatch('[a-f0-9]{64}',expected)):raise ValueError
        path=Path(wheel)
        if not _no_links(path) or not path.is_file() or not 0<path.stat().st_size<=_MAX_WHEEL:raise ValueError
        with path.open('rb') as stream:raw=stream.read(_MAX_WHEEL+1)
        if len(raw)>_MAX_WHEEL or hashlib.sha256(raw).hexdigest()!=expected:raise ValueError
        inventory=_inventory(raw,package='dsh_plugin_sdk')
        message=metadata(inventory,'dsh_plugin_sdk');version=message['Version']
        # A normalized local revision still satisfies >=1.0.0,<2. Keep its
        # complete identity; the independently approved wheel hash remains exact.
        if not re.fullmatch(r'1\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)(?:\+[a-z0-9]+(?:\.[a-z0-9]+)*)?',version):raise ValueError
        records=[name for name in inventory if name.endswith('.dist-info/RECORD')]
        if len(records)!=1:raise ValueError
        seen=set()
        for row in csv.reader(io.StringIO(inventory[records[0]][0].decode('utf-8'))):
            if len(row)!=3 or row[0] in seen or row[0] not in inventory:raise ValueError
            name,digest,size=row;seen.add(name)
            if name==records[0]:
                if digest or size:raise ValueError
            else:
                data,actual=inventory[name]
                encoded='sha256='+base64.urlsafe_b64encode(bytes.fromhex(actual)).decode().rstrip('=')
                if digest!=encoded or size!=str(len(data)):raise ValueError
        if seen!=set(inventory):raise ValueError
        return {'path':str(path),'sha256':expected,'bytes':len(raw),'version':version,'inventory':inventory}
    except (OSError,ValueError,KeyError,TypeError,UnicodeError):
        raise RuntimeError('runtime_public_sdk_incompatible') from None


def _directory(path,*,create=False):
    if not _no_links(path):raise RuntimeError('runtime_fixed_cache_invalid')
    if create:path.mkdir(mode=0o700,parents=True,exist_ok=True)
    info=path.stat()
    if (not stat.S_ISDIR(info.st_mode) or info.st_uid!=os.getuid() or info.st_mode&0o077):
        raise RuntimeError('runtime_fixed_cache_invalid')


def _verify(target,inventory):
    _directory(target)
    expected_dirs=set()
    for name in inventory:
        expected_dirs.update(str(parent) for parent in PurePosixPath(name).parents if str(parent)!='.')
    actual=set()
    for path in target.rglob('*'):
        name=path.relative_to(target).as_posix();actual.add(name)
        if path.is_symlink():raise RuntimeError('runtime_fixed_cache_invalid')
        info=path.stat()
        if info.st_uid!=os.getuid() or info.st_mode&0o077:raise RuntimeError('runtime_fixed_cache_invalid')
        if name in expected_dirs:
            if not stat.S_ISDIR(info.st_mode):raise RuntimeError('runtime_fixed_cache_invalid')
        elif name in inventory:
            data,digest=inventory[name]
            if (not stat.S_ISREG(info.st_mode) or info.st_nlink!=1 or info.st_size!=len(data)
                    or hashlib.sha256(path.read_bytes()).hexdigest()!=digest):
                raise RuntimeError('runtime_fixed_cache_invalid')
        else:raise RuntimeError('runtime_fixed_cache_invalid')
    if actual!=set(inventory)|expected_dirs:raise RuntimeError('runtime_fixed_cache_invalid')


def _check_imports(target, package="dsh_plugin_runtime"):
    for name,module in tuple(sys.modules.items()):
        if name!=package and not name.startswith(package+'.'):continue
        source=getattr(module,'__file__',None)
        origin=getattr(getattr(module,'__spec__',None),'origin',None)
        if (not source or not Path(source).resolve().is_relative_to(target)
                or origin and not Path(origin).resolve().is_relative_to(target)
                or any(not Path(item).resolve().is_relative_to(target) for item in getattr(module,'__path__',()))):
            raise RuntimeError('runtime_source_already_imported')



def platform_roots(entry_file=None):
    """Validate operator double roots before any app or store can be imported."""
    project=os.environ.get('DSH_PROJECT_ROOT');source=os.environ.get('DSH_PLATFORM_SOURCE_ROOT')
    original=Path(__file__).resolve().parents[2]
    if project is None and source is None:return original,original,False
    if not project or not source:raise RuntimeError('platform_source_roots_required')
    roots=[]
    for raw in (project,source):
        path=Path(raw)
        if not path.is_absolute() or '..' in path.parts or not path.is_dir() or not _no_links(path):
            raise RuntimeError('platform_source_root_invalid')
        roots.append(path.resolve())
    project,source=roots
    expected=source/'plugins/_runtime/runtime_bootstrap.py'
    required=(expected,source/'plugins/_runtime/serve.py',source/'apps/server/app/__init__.py',source/'apps/server/app/platform_paths.py')
    if any(not item.is_file() or not _no_links(item) for item in required):raise RuntimeError('platform_source_incomplete')
    if Path(__file__).resolve()!=expected or entry_file is not None and Path(entry_file).resolve()!=source/'plugins/_runtime/serve.py':
        raise RuntimeError('platform_source_identity_mismatch')
    return project,source,True


def validate_existing_data_root():
    """Only inspect existing authority; never initialize, migrate or seed."""
    import sqlite3
    raw=os.environ.get('DSH_DATA_DIR')
    if not raw:raise RuntimeError('platform_existing_data_required')
    path=Path(raw)
    database=path/'capabilities.db'
    if not path.is_absolute() or '..' in path.parts or not path.is_dir() or not _no_links(database) or not database.is_file():
        raise RuntimeError('platform_existing_data_required')
    try:
        connection=sqlite3.connect(database.as_uri()+'?mode=ro',uri=True)
        try:
            tables={row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if not {'tenant','account','session'}<=tables:raise RuntimeError('platform_existing_data_required')
            if any(connection.execute('SELECT 1 FROM '+table+' LIMIT 1').fetchone() is None for table in ('tenant','account')):
                raise RuntimeError('platform_existing_data_required')
        finally:connection.close()
    except sqlite3.Error:raise RuntimeError('platform_existing_data_required') from None
    if not {'tenant','account','session'}<=tables:raise RuntimeError('platform_existing_data_required')
    return database

def _materialize(cache, expected, inventory):
    """Prepare one immutable cache. This does not select a running combination."""
    target=cache/expected
    try:
        # The artifact parent is pre-existing platform storage; new children are private.
        if not _no_links(cache):raise RuntimeError('runtime_fixed_cache_invalid')
        _directory(cache,create=True)
        descriptor=os.open(cache/(expected+'.lock'),os.O_RDWR|os.O_CREAT|os.O_NOFOLLOW,0o600)
        try:
            info=os.fstat(descriptor)
            if (not stat.S_ISREG(info.st_mode) or info.st_uid!=os.getuid()
                    or info.st_nlink!=1 or info.st_mode&0o077):raise RuntimeError('runtime_fixed_cache_invalid')
            deadline=time.monotonic()+10
            while True:
                try:
                    fcntl.flock(descriptor,fcntl.LOCK_EX|fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    if time.monotonic()>=deadline:raise RuntimeError('runtime_fixed_cache_busy') from None
                    time.sleep(.025)
            if target.exists() or target.is_symlink():
                _verify(target,inventory)
            else:
                stage=Path(tempfile.mkdtemp(prefix='.'+expected+'.',dir=cache))
                try:
                    for name,(data,_) in inventory.items():
                        output=stage/name;output.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
                        # parents=True intermediate modes follow umask; set every owned directory private.
                        for parent in output.parents:
                            if parent==stage:break
                            parent.chmod(0o700)
                        with output.open('xb') as stream:stream.write(data)
                        output.chmod(0o600)
                    _verify(stage,inventory)
                    os.rename(stage,target)
                finally:
                    if stage.exists():shutil.rmtree(stage)
                _verify(target,inventory)
        finally:os.close(descriptor)
    except (OSError,ValueError):raise RuntimeError('runtime_fixed_cache_invalid') from None
    return target


def _check_parent_sdk_binding(source, runtime_wheel, public):
    """Bind fixed startup selectors to the same immutable parent identity."""
    try:
        source=Path(source);path=source.parent/'manifest.json'
        if not _no_links(path) or not path.is_file():raise ValueError
        with path.open('rb')as stream:raw=stream.read(16*1024*1024+1)
        if len(raw)>16*1024*1024:raise ValueError
        manifest=json.loads(raw)
        values={key:value for key,value in manifest.items()
                if key not in {'package_id','platform_source_root','entry','package_inventory'}}
        identity=hashlib.sha256(json.dumps(values,sort_keys=True,separators=(',',':'),ensure_ascii=False).encode()).hexdigest()
        if (manifest['package_id']!=identity or source.parent.name!=identity
                or manifest['platform_source_root']!=str(source)
                or manifest['entry']!=str(source/'plugins/_runtime/serve.py')
                or manifest['wheel']!=runtime_wheel):raise ValueError
        declared=manifest.get('public_sdk')
        if public is None:
            if declared is not None:raise ValueError
        else:
            expected={'schema':'dsh-public-sdk/v1','name':'dsh-plugin-sdk','version':public['version'],
                      'wheel':{key:public[key]for key in ('path','sha256','bytes')}}
            if declared!=expected:raise ValueError
    except (OSError,ValueError,KeyError,TypeError):
        raise RuntimeError('runtime_parent_sdk_binding_mismatch') from None


def _runtime_inputs(project_root):
    root=Path(project_root).absolute();source=None
    if os.environ.get('DSH_PROJECT_ROOT')is not None or os.environ.get('DSH_PLATFORM_SOURCE_ROOT')is not None:
        project,source,fixed=platform_roots()
        if root!=project:raise RuntimeError('platform_workspace_identity_mismatch')
    wheel=os.environ.get('DSH_RUNTIME_WHEEL');expected=os.environ.get('DSH_RUNTIME_WHEEL_SHA256')
    if wheel is None and expected is None:
        if source is not None or any(os.environ.get(key)is not None for key in ('DSH_PLUGIN_SDK_WHEEL','DSH_PLUGIN_SDK_WHEEL_SHA256')):
            raise RuntimeError('runtime_fixed_package_required')
        return {'source':root/'plugins/_runtime/src','public_source':root/'packages/dsh-plugin-sdk/src'}
    if (not isinstance(wheel,str) or not Path(wheel).is_absolute()
            or not isinstance(expected,str) or not re.fullmatch(r'[a-f0-9]{64}',expected)):
        raise RuntimeError('runtime_public_package_unavailable')
    try:
        path=Path(wheel)
        if not _no_links(path) or not path.is_file() or path.stat().st_size>_MAX_WHEEL:raise ValueError
        with path.open('rb')as stream:raw=stream.read(_MAX_WHEEL+1)
        if len(raw)>_MAX_WHEEL or hashlib.sha256(raw).hexdigest()!=expected:raise ValueError
    except (OSError,ValueError):raise RuntimeError('runtime_public_package_unavailable') from None
    inventory=_inventory(raw);public=_inspect_public_sdk(inventory)
    if source is not None:
        _check_parent_sdk_binding(source,{'path':wheel,'sha256':expected,'bytes':len(raw)},public)
    layers=[(expected,inventory,'dsh_plugin_runtime')]
    if public is not None:layers.append((public['sha256'],public['inventory'],'dsh_plugin_sdk'))
    return {'cache':root/'.dsh-runtime-artifacts/sdk-packages','layers':layers}


def _prepare_runtime_inputs(inputs, *, verify_only=False):
    if 'source'in inputs:return {'runtime':str(inputs['source']),'sdk':str(inputs['public_source']),'fixed':False}
    cache=inputs['cache'];layers=inputs['layers']
    for digest,_,package in layers:_check_imports(cache/digest,package)
    for digest,items,_ in layers:
        if verify_only:_verify(cache/digest,items)
        else:_materialize(cache,digest,items)
    return {'runtime':str(cache/layers[0][0]),
            'sdk':str(cache/layers[1][0])if len(layers)==2 else None,'fixed':True}


def prepare_runtime_packages(project_root, *, verify_only=False):
    """Prepare/verify the whole fixed combination without selecting an import path.

    Immutable unused caches may remain after a preparation failure. They are not
    installed or active selectors; caller's existing transaction owns publication
    and cleanup of its new staging directories, never someone else's cache.
    """
    return _prepare_runtime_inputs(_runtime_inputs(project_root),verify_only=verify_only)


def bootstrap_runtime(project_root):
    """Select both verified packages together, retaining explicit source development."""
    inputs=_runtime_inputs(project_root);prepared=_prepare_runtime_inputs(inputs)
    if not prepared['fixed']:
        public=Path(prepared['sdk'])
        if public.is_dir():sys.path.insert(0,str(public))
        return Path(prepared['runtime'])
    paths=[prepared['runtime']]+([prepared['sdk']]if prepared['sdk']is not None else [])
    sys.dont_write_bytecode=True
    sys.path[:]=[*paths,*(item for item in sys.path if item not in paths)]
    for digest,_,package in inputs['layers']:_check_imports(inputs['cache']/digest,package)
    return Path(prepared['runtime'])
