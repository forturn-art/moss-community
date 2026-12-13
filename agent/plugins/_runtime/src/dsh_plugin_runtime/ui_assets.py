"""Explicit, bounded and immutable published UI asset snapshots."""
from dataclasses import dataclass
import hashlib
import os
from pathlib import Path, PurePosixPath
import re
import stat
from types import MappingProxyType


class UiAssetError(ValueError):
    pass


@dataclass(frozen=True)
class PublishedBundle:
    revision: str
    files: object
    generation: str | None = None
    localization: object = None


CONTENT_TYPES={'.js':'application/javascript','.mjs':'application/javascript','.css':'text/css','.svg':'image/svg+xml','.png':'image/png','.json':'application/json'}
_EXCLUDED={'node_modules','vendor','src','tests','__pycache__'}


@dataclass(frozen=True)
class LoadedUiSource:
    root: Path
    files: object
    validate: object
    generation: str | None = None
    finalize: object = None


def is_ui_only(manifest):
    return (getattr(manifest,'interface_mode',None)=='config_only'
            and bool(manifest.metadata.get('hosting',{}).get('ui',{}).get('module')))


def is_resource_only(manifest):
    """A nonexecuting fixed package; not a UI or a process adapter."""
    if getattr(manifest,'interface_mode',None)!='config_only' or is_ui_only(manifest):return False
    hosting=manifest.metadata.get('hosting',{})
    if (hosting.get('execution',{}).get('mode')=='process'
            or hosting.get('entrypoint')!='dsh_plugin_runtime.adapters:create_config_only'):return False
    from .localization_resources import parse_localization
    declaration=parse_localization(manifest.metadata)
    return declaration is not None and declaration.schema_version==2


def is_nonexecuting_publication(manifest):
    return is_ui_only(manifest) or is_resource_only(manifest)


def ui_asset_paths(metadata):
    ui=metadata.get('hosting',{}).get('ui') or {}
    names=ui.get('asset_files');module=ui.get('module')
    if (not isinstance(names,list) or not 1<=len(names)<=128
            or any(not isinstance(name,str) for name in names)
            or len(set(names))!=len(names) or not isinstance(module,str)
            or PurePosixPath(module).is_absolute() or '..' in PurePosixPath(module).parts
            or PurePosixPath(module).name not in names):
        raise UiAssetError('ui_asset_manifest_invalid')
    from .localization_resources import parse_localization, LocalizationResourceError
    try:declaration=parse_localization(metadata)
    except LocalizationResourceError:raise UiAssetError('ui_asset_manifest_invalid') from None
    json_names=({name for _,name in declaration.files} if declaration.schema_version==1
        else {name for name in names if (PurePosixPath(module).parent/name) in
            {declaration.package_path(metadata,path) for _,path in declaration.files}}) if declaration else set()
    paths={}
    for name in sorted(names):
        parts=PurePosixPath(name).parts
        if (len(name)>240 or not re.fullmatch(r'[A-Za-z0-9_-][A-Za-z0-9_.-]*(?:/[A-Za-z0-9_-][A-Za-z0-9_.-]*)*',name)
                or any(part in {'.','..'}|_EXCLUDED for part in parts)
                or Path(name).suffix not in CONTENT_TYPES
                or Path(name).suffix=='.json' and name not in json_names):
            raise UiAssetError('ui_asset_manifest_invalid')
        paths[name]=PurePosixPath(module).parent/name
    return paths


def publication_asset_paths(metadata):
    """One explicit public map, preserving v1 UI-relative and v2 root-relative names."""
    from .localization_resources import parse_localization,LocalizationResourceError
    ui=metadata.get('hosting',{}).get('ui') or {}
    paths=ui_asset_paths(metadata) if 'asset_files' in ui else {}
    try:declaration=parse_localization(metadata)
    except LocalizationResourceError:raise UiAssetError('ui_asset_manifest_invalid') from None
    if declaration is not None:
        for _,name in declaration.files:
            relative=declaration.package_path(metadata,name)
            if name in paths and paths[name]!=relative:raise UiAssetError('ui_asset_manifest_invalid')
            paths[name]=relative
    return paths


def has_fixed_ui_process(host, plugin_id):
    # The trusted current declaration chooses the contract; the executor still
    # verifies the real service before any fixed bytes are returned.
    if not callable(getattr(host,'ui_asset_source',None)):return False
    manifest=host.current_manifest(plugin_id)
    return (manifest.metadata.get('hosting',{}).get('execution',{}).get('mode')=='process'
            or is_nonexecuting_publication(manifest))


def loaded_ui_source(host, plugin_id, manifest):
    reader=getattr(host,'ui_asset_source',None)
    return reader(plugin_id,manifest) if callable(reader) else None


def published_ui_bundle(host, plugin_id, manifest):
    source=loaded_ui_source(host,plugin_id,manifest)
    try:
        return published_bundle(manifest,source=source)
    except UiAssetError:
        if source is not None:
            from .host import HostError
            raise HostError('plugin_unavailable') from None
        raise


def _fixed_file(manifest, name, source, *, max_bytes=None):
    from .file_access import read_file_bytes
    source.validate()
    paths=publication_asset_paths(manifest.metadata)
    if Path(name).suffix=='.json' and name not in paths:
        raise UiAssetError('ui_asset_path_invalid')
    module=(manifest.metadata.get('hosting') or {}).get('ui',{}).get('module')
    if name in paths:relative=paths[name]
    elif isinstance(module,str):relative=PurePosixPath(module).parent/PurePosixPath(name)
    else:raise UiAssetError('ui_asset_manifest_invalid')
    if (relative.is_absolute() or '..' in relative.parts
            or Path(name).suffix not in CONTENT_TYPES):
        raise UiAssetError('ui_asset_path_invalid')
    expected=source.files.get(relative.as_posix())
    if not isinstance(expected,str):raise UiAssetError('ui_asset_unavailable')
    try:data=read_file_bytes(source.root/relative,max_bytes=max_bytes)
    except (ValueError,OSError):raise UiAssetError('ui_asset_unavailable') from None
    if hashlib.sha256(data).hexdigest()!=expected:raise UiAssetError('ui_asset_changed')
    source.validate()
    return data


def fixed_localization_coverage(manifest, source, locale):
    from .localization_resources import MAX_BUNDLE_BYTES, localization_coverage, parse_localization

    declaration = parse_localization(manifest.metadata)
    if declaration is None or source is None:
        raise UiAssetError('ui_asset_unavailable')
    result = localization_coverage(declaration, locale,
        lambda name: _fixed_file(manifest, name, source, max_bytes=MAX_BUNDLE_BYTES))
    source.validate()
    if source.finalize is not None:
        source.finalize()
    return result


def fixed_ui_asset(manifest, name, source):
    # Legacy raw assets keep their size contract; only the captured fixed map grants a file.
    if Path(name).suffix=='.json':raise UiAssetError('ui_asset_path_invalid')
    return _fixed_file(manifest,name,source)


def published_bundle(manifest, *, source=None):
    """Opt-in published set only; never traverse development dependencies or sources.

    All returned bytes are fixed during this request. A later mutation yields a
    different namespace, so relative ESM imports cannot silently mix versions.
    """
    ui=(manifest.metadata.get('hosting') or {}).get('ui') or {}
    if source is not None:source.validate()
    if 'asset_files' not in ui and 'localization' not in manifest.metadata.get('hosting',{}):return None
    names=publication_asset_paths(manifest.metadata)
    root=source.root if source is not None else Path(manifest.plugin_dir).resolve()
    files={};total=0
    digest=hashlib.sha256(b'dsh.ui.asset-bundle.v1\0')
    for name in sorted(names):
        if source is not None:
            data=_fixed_file(manifest,name,source,max_bytes=4*1024*1024)
        else:
            path=root
            try:
                for part in names[name].parts:
                    path=path/part
                    if path.is_symlink():raise UiAssetError('ui_asset_path_invalid')
                if not path.resolve(strict=True).is_relative_to(root):raise UiAssetError('ui_asset_path_invalid')
                fd=os.open(path,os.O_RDONLY|getattr(os,'O_NOFOLLOW',0))
                with os.fdopen(fd,'rb') as stream:
                    if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):raise UiAssetError('ui_asset_path_invalid')
                    data=stream.read(4*1024*1024+1)
            except OSError:raise UiAssetError('ui_asset_unavailable') from None
        total+=len(data)
        if len(data)>4*1024*1024 or total>16*1024*1024:raise UiAssetError('ui_asset_bundle_too_large')
        files[name]=data
        encoded=name.encode('utf-8');digest.update(len(encoded).to_bytes(4,'big'));digest.update(encoded)
        digest.update(len(data).to_bytes(8,'big'));digest.update(data)
    from .localization_resources import validate_localization_values, public_localization_index, LocalizationResourceError
    try:
        checked=validate_localization_values(manifest.metadata,{names[name].as_posix():raw for name,raw in files.items()})
        generation=source.generation if source is not None else None
        # Source-less callers also perform build/initial-package preflight. They
        # validate content but cannot manufacture an active-publication generation.
        localization=public_localization_index(manifest.metadata,checked,generation) if source is not None else None
    except LocalizationResourceError:raise UiAssetError('ui_localization_invalid') from None
    if source is not None:
        source.validate()
        if source.finalize is not None:source.finalize()
    return PublishedBundle(digest.hexdigest(),MappingProxyType(files),generation,localization)
