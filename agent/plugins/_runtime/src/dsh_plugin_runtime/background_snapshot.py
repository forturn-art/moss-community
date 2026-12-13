"""Bounded code-only snapshots for declared background process actions.

These copies contain the plugin package, never its business database or the
platform source. A digest directory name alone is not evidence of intact code.
"""
from contextlib import contextmanager
import errno
import fnmatch
import hashlib
import json
import os
from pathlib import Path
import shutil
import re
import stat
import tomllib
import uuid
from .host import HostError

# Static source-layout extension only: no backend execution, discovery or MANIFEST
# interpretation. Missing pyproject retains the legacy flat/src/ui contract.
_EXCLUDED = {'node_modules', '__pycache__', '.venv', '.git', 'build', 'dist',
             'data', 'sandbox', 'artifacts', 'outputs', 'environment', 'loaded-code',
             'bytecode-cache', 'logs', '.pytest_cache'}
_PRIVATE_SUFFIXES = {'.pyc', '.pyo', '.db', '.sqlite', '.sqlite3'}
_MAX_FILES = 512
_MAX_ENTRIES = 4096


def _identity(info):
    return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)


@contextmanager
def _directory(source, relative):
    """Open every component without following a source symlink."""
    descriptors = []
    try:
        descriptor = os.open(source, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        descriptors.append(descriptor)
        for part in Path(relative).parts:
            descriptor = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW,
                                 dir_fd=descriptor)
            descriptors.append(descriptor)
        yield descriptor
    except OSError as exc:
        if exc.errno in (errno.ELOOP, errno.ENOTDIR):
            raise HostError('background_source_symlink') from None
        raise HostError('background_source_changed') from None
    finally:
        for descriptor in reversed(descriptors):
            os.close(descriptor)


def _read_source(source, relative, remaining):
    """Bound reads and compare file identity before open, during and after read."""
    path = source / relative
    try:
        before = path.stat(follow_symlinks=False)
        if stat.S_ISLNK(before.st_mode):
            raise HostError('background_source_symlink')
        if not stat.S_ISREG(before.st_mode):
            raise HostError('background_source_changed')
        if before.st_size > remaining:
            raise HostError('background_snapshot_limit')
        with _directory(source, Path(relative).parent) as parent:
            descriptor = os.open(Path(relative).name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK,
                                 dir_fd=parent)
            with os.fdopen(descriptor, 'rb') as stream:
                opened = os.fstat(stream.fileno())
                if opened.st_size > remaining:
                    raise HostError('background_snapshot_limit')
                if not stat.S_ISREG(opened.st_mode) or _identity(before) != _identity(opened):
                    raise HostError('background_source_changed')
                content = stream.read(remaining + 1)
                after = os.fstat(stream.fileno())
            current = path.stat(follow_symlinks=False)
        if len(content) > remaining:
            raise HostError('background_snapshot_limit')
        if (_identity(before) != _identity(after) or _identity(after) != _identity(current)
                or len(content) != after.st_size):
            raise HostError('background_source_changed')
        return content
    except OSError as exc:
        if exc.errno == errno.ELOOP:
            raise HostError('background_source_symlink') from None
        raise HostError('background_source_changed') from None


def _relative(value, *, pattern=False):
    if value == '.' and not pattern:
        return Path('.')
    if (not isinstance(value, str) or not value or len(value) > 400
            or any(ord(c) < 32 for c in value) or '\\' in value or ':' in value
            or any(part in ('', '.', '..') or part.startswith('.') or part in _EXCLUDED - {'data', 'dist'}
                   for part in value.split('/'))):
        raise HostError('background_package_declaration')
    parts = value.split('/')
    if ('**' in value or any(any(c in part for c in '*?[')
                           for part in (parts[:-1] if pattern else parts))
            or Path(value).suffix in _PRIVATE_SUFFIXES):
        raise HostError('background_package_declaration')
    return Path(value)


def _static_declaration(content):
    try:
        project = tomllib.loads(content.decode('utf-8'))
        setup = project['tool']['setuptools']
        packages = setup.get('packages', [])
        modules = setup.get('py-modules', [])
        data_files = setup.get('data-files', {})
        mapping = setup.get('package-dir', {})
        resources = setup.get('package-data', {})
        if (project.get('project', {}).get('dynamic') or setup.get('dynamic')
                or project.get('build-system', {}).get('build-backend', 'setuptools.build_meta') != 'setuptools.build_meta'
                or project.get('build-system', {}).get('backend-path')
                or setup.get('include-package-data', False) is not False
                or setup.get('exclude-package-data')
                or not isinstance(packages, list) or len(packages) > 128
                or not isinstance(modules, list) or len(modules) > 128
                or not packages and not modules
                or not all(isinstance(name, str) and re.fullmatch(r'[A-Za-z_]\w*', name) for name in modules)
                or len(set(modules)) != len(modules)
                or not isinstance(data_files, dict) or len(data_files) > 128
                or not all(isinstance(name, str) and re.fullmatch(r'[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*', name)
                           for name in packages)
                or len(set(packages)) != len(packages)
                or not isinstance(mapping, dict) or len(mapping) > 128
                or not isinstance(resources, dict) or len(resources) > 128):
            raise ValueError()
        for name, value in mapping.items():
            if name and name not in packages and not any(p.startswith(name + '.') for p in packages):
                raise ValueError()
            _relative(value)
        directories = {}
        for name in packages:
            candidates = [key for key in mapping if not key or name == key or name.startswith(key + '.')]
            key = max(candidates, key=len) if candidates else ''
            suffix = name[len(key):].lstrip('.').replace('.', '/')
            directory = Path(mapping.get(key, '.')) / suffix
            _relative(directory.as_posix())
            directories[name] = directory
        patterns = []
        for name in modules:
            item = Path(mapping.get('', '.')) / (name + '.py')
            _relative(item.as_posix())
            patterns.append(item)
        # Destinations describe installation layout. Fixed source execution keeps
        # the declared source paths, never recreates an install tree or backend.
        for destination, values in data_files.items():
            _relative(destination)
            if not isinstance(values, list) or len(values) > 128:
                raise ValueError()
            for value in values:
                patterns.append(_relative(value))
                if len(patterns) > _MAX_FILES:
                    raise ValueError()
        for name, values in resources.items():
            if (name not in directories and name not in ('', '*') or not isinstance(values, list)
                    or len(values) > 128):
                raise ValueError()
            for value in values:
                relative = _relative(value, pattern=True)
                for directory in (directories.values() if name in ('', '*') else [directories[name]]):
                    item = directory / relative
                    _relative(item.as_posix(), pattern=True)
                    patterns.append(item)
                    if len(patterns) > _MAX_FILES:
                        raise ValueError()
        return list(directories.values()), patterns
    except (ValueError, KeyError, TypeError, AttributeError, UnicodeError):
        raise HostError('background_package_declaration') from None


def _entries(source, directory, budget):
    with _directory(source, directory) as descriptor:
        with os.scandir(descriptor) as entries:
            for entry in entries:
                budget[0] += 1
                if budget[0] > _MAX_ENTRIES:
                    raise HostError('background_snapshot_limit')
                yield entry.name, entry.stat(follow_symlinks=False).st_mode


def _selected_files(source, directories, patterns):
    selected = set()
    budget = [0]
    def add(relative):
        if relative.suffix in _PRIVATE_SUFFIXES:
            return
        selected.add(relative.as_posix())
        if len(selected) > _MAX_FILES:
            raise HostError('background_snapshot_limit')
    def scan(directory, recursive=False, root=False):
        for name, mode in _entries(source, directory, budget):
            if name in _EXCLUDED or name.startswith('.'):
                continue
            relative = directory / name
            if stat.S_ISLNK(mode):
                raise HostError('background_source_symlink')
            if stat.S_ISDIR(mode):
                if recursive:
                    scan(relative, True)
            elif stat.S_ISREG(mode):
                if recursive or relative.suffix == '.py' or root and name in {'plugin.json', 'pyproject.toml'}:
                    add(relative)
            else:
                raise HostError('background_source_changed')
    scan(Path('.'), root=True)
    for name in ('src', 'ui'):
        if (source / name).exists() or (source / name).is_symlink():
            scan(Path(name), True)
    for directory in set(directories):
        scan(directory)
    for pattern in patterns:
        matches = 0
        for name, mode in _entries(source, pattern.parent, budget):
            if not fnmatch.fnmatchcase(name, pattern.name):
                continue
            if stat.S_ISLNK(mode):
                raise HostError('background_source_symlink')
            if not stat.S_ISREG(mode):
                raise HostError('background_package_incomplete')
            relative = pattern.parent / name
            _relative(relative.as_posix())
            add(relative)
            matches += 1
        if not matches and not any(c in pattern.name for c in '*?['):
            raise HostError('background_package_incomplete')
    return selected


def _package_bytes(source, max_bytes):
    project_path = source / 'pyproject.toml'
    declaration = None
    directories, patterns = [], []
    if project_path.exists() or project_path.is_symlink():
        declaration = _read_source(source, 'pyproject.toml', min(max_bytes, 65536))
        directories, patterns = _static_declaration(declaration)
    selected = _selected_files(source, directories, patterns)
    values = {}
    size = 0
    for relative in sorted(selected):
        content = _read_source(source, relative, max_bytes - size)
        size += len(content)
        values[relative] = content
    if 'plugin.json' not in values or not any(name.endswith('.py') for name in values):
        raise HostError('background_package_incomplete')
    if declaration is not None and values.get('pyproject.toml') != declaration:
        raise HostError('background_source_changed')
    return values


def _intact(directory, files, sizes):
    if directory.is_symlink() or not directory.is_dir():return False
    actual=set()
    for path in directory.rglob('*'):
        if path.is_symlink():return False
        if path.is_file():
            key=path.relative_to(directory).as_posix();actual.add(key)
            if key not in files or path.stat().st_mode&0o222 or path.stat().st_size!=sizes[key]:return False
            with path.open('rb') as stream:content=stream.read(sizes[key]+1)
            if len(content)!=sizes[key] or hashlib.sha256(content).hexdigest()!=files[key]:return False
    return actual==set(files)


def _ui_package_bytes(source, metadata, max_bytes):
    from .ui_assets import publication_asset_paths, UiAssetError
    try:paths=publication_asset_paths(metadata)
    except UiAssetError:raise HostError('background_package_declaration') from None
    values={'plugin.json':_read_source(source,Path('plugin.json'),min(max_bytes,1024*1024))}
    total=0
    for relative in paths.values():
        data=_read_source(source,Path(relative),min(4*1024*1024,max_bytes-sum(map(len,values.values()))))
        total+=len(data)
        if total>16*1024*1024:raise HostError('background_snapshot_limit')
        values[str(relative)]=data
    return values


def freeze_background_package(source, output, metadata, *, max_bytes=30*1024*1024, ui_only=False, resources_only=False):
    if Path(source).is_symlink():raise HostError('background_source_symlink')
    source=Path(source).resolve();output=Path(output)
    if type(max_bytes) is not int or max_bytes<=0:raise HostError('background_snapshot_limit')
    if output.is_symlink() or source==output.resolve() or source in output.resolve().parents:
        raise HostError('background_snapshot_path')
    if type(ui_only) is not bool or type(resources_only) is not bool or ui_only and resources_only:
        raise HostError('background_package_declaration')
    if ui_only:
        from .ui_assets import ui_asset_paths,UiAssetError
        try:ui_asset_paths(metadata)
        except UiAssetError:raise HostError('background_package_declaration') from None
    if resources_only:
        from .localization_resources import parse_localization
        declaration=parse_localization(metadata)
        if (metadata.get('hosting',{}).get('interface',{}).get('mode')!='config_only'
                or metadata.get('hosting',{}).get('entrypoint')!='dsh_plugin_runtime.adapters:create_config_only'
                or metadata.get('hosting',{}).get('execution',{}).get('mode')=='process'
                or metadata.get('hosting',{}).get('ui') or declaration is None or declaration.schema_version!=2):
            raise HostError('background_package_declaration')
    values=_ui_package_bytes(source,metadata,max_bytes) if ui_only or resources_only else _package_bytes(source,max_bytes)
    try:registered=json.loads(values['plugin.json'])
    except (ValueError,UnicodeError):raise HostError('background_source_changed') from None
    if registered!=metadata:raise HostError('background_source_changed')
    from .localization_resources import (parse_localization, validate_localization_values,
                                         LocalizationResourceError, MAX_BUNDLE_BYTES)
    try:
        declaration = parse_localization(metadata)
        if declaration is not None and declaration.schema_version == 2:
            size = sum(map(len, values.values()))
            for _, name in declaration.files:
                relative = declaration.package_path(metadata, name).as_posix()
                if relative not in values:
                    content = _read_source(source, relative, min(MAX_BUNDLE_BYTES, max_bytes - size))
                    values[relative] = content
                    size += len(content)
        validate_localization_values(metadata,values)
    except LocalizationResourceError as exc:raise HostError(str(exc)) from None
    return _freeze_values(output,values)


def freeze_localization_package(source, output, metadata):
    """Approved text bytes only; never an execution package or a factory choice."""
    from .localization_resources import parse_localization, validate_localization_values, MAX_BUNDLE_BYTES
    if Path(source).is_symlink():raise HostError('background_source_symlink')
    source=Path(source).resolve();output=Path(output)
    declaration=parse_localization(metadata)
    if declaration is None or declaration.schema_version!=2:
        raise HostError('background_package_declaration')
    values={'plugin.json':_read_source(source,Path('plugin.json'),1024*1024)}
    if json.loads(values['plugin.json'])!=metadata:raise HostError('background_source_changed')
    for _,name in declaration.files:
        relative=declaration.package_path(metadata,name)
        values[relative.as_posix()]=_read_source(source,Path(relative),MAX_BUNDLE_BYTES)
    validate_localization_values(metadata,values)
    return _freeze_values(output,values)


def _freeze_values(output, values):
    files={key:hashlib.sha256(value).hexdigest() for key,value in values.items()}
    sizes={key:len(value) for key,value in values.items()}
    digest=hashlib.sha256(json.dumps(files,ensure_ascii=False,sort_keys=True,separators=(',',':')).encode()).hexdigest()
    target=output/digest
    if target.exists():
        if not _intact(target,files,sizes):raise HostError('background_snapshot_corrupt')
        return {'digest':digest,'directory':str(target),'files':files}
    output.mkdir(parents=True,exist_ok=True)
    temporary=output/('.building-'+uuid.uuid4().hex)
    temporary.mkdir()
    try:
        for key,value in values.items():
            path=temporary/key;path.parent.mkdir(parents=True,exist_ok=True)
            path.write_bytes(value);path.chmod(0o444)
        try:temporary.rename(target)
        except FileExistsError:
            if not _intact(target,files,sizes):raise HostError('background_snapshot_corrupt') from None
        if not _intact(target,files,sizes):raise HostError('background_snapshot_corrupt')
    finally:
        # Only this invocation's unpublished staging directory is removed.
        if temporary.exists():shutil.rmtree(temporary)
    return {'digest':digest,'directory':str(target),'files':files}
