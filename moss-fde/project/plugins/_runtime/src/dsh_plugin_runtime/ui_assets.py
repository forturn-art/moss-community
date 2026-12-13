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


CONTENT_TYPES={'.js':'application/javascript','.css':'text/css','.svg':'image/svg+xml','.png':'image/png'}
_EXCLUDED={'node_modules','vendor','src','tests','__pycache__'}


@dataclass(frozen=True)
class LoadedUiSource:
    root: Path
    files: object
    validate: object


def is_ui_only(manifest):
    return (getattr(manifest,'interface_mode',None)=='config_only'
            and bool(manifest.metadata.get('hosting',{}).get('ui',{}).get('module')))


def ui_asset_paths(metadata):
    ui=metadata.get('hosting',{}).get('ui') or {}
    names=ui.get('asset_files');module=ui.get('module')
    if (not isinstance(names,list) or not 1<=len(names)<=128
            or any(not isinstance(name,str) for name in names)
            or len(set(names))!=len(names) or not isinstance(module,str)
            or PurePosixPath(module).is_absolute() or '..' in PurePosixPath(module).parts
            or PurePosixPath(module).name not in names):
        raise UiAssetError('ui_asset_manifest_invalid')
    paths={}
    for name in sorted(names):
        parts=PurePosixPath(name).parts
        if (len(name)>240 or not re.fullmatch(r'[A-Za-z0-9_-][A-Za-z0-9_.-]*(?:/[A-Za-z0-9_-][A-Za-z0-9_.-]*)*',name)
                or any(part in {'.','..'}|_EXCLUDED for part in parts)
                or Path(name).suffix not in CONTENT_TYPES):
            raise UiAssetError('ui_asset_manifest_invalid')
        paths[name]=PurePosixPath(module).parent/name
    return paths


def has_fixed_ui_process(host, plugin_id):
    # The trusted current declaration chooses the contract; the executor still
    # verifies the real service before any fixed bytes are returned.
    if not callable(getattr(host,'ui_asset_source',None)):return False
    manifest=host.current_manifest(plugin_id)
    return (manifest.metadata.get('hosting',{}).get('execution',{}).get('mode')=='process'
            or is_ui_only(manifest))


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
    module=(manifest.metadata.get('hosting') or {}).get('ui',{}).get('module')
    if not isinstance(module,str):raise UiAssetError('ui_asset_manifest_invalid')
    relative=PurePosixPath(module).parent/PurePosixPath(name)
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


def fixed_ui_asset(manifest, name, source):
    # Legacy raw assets keep their size contract; only the captured fixed map grants a file.
    return _fixed_file(manifest,name,source)


def published_bundle(manifest, *, source=None):
    """Opt-in published set only; never traverse development dependencies or sources.

    All returned bytes are fixed during this request. A later mutation yields a
    different namespace, so relative ESM imports cannot silently mix versions.
    """
    ui=(manifest.metadata.get('hosting') or {}).get('ui') or {}
    if source is not None:source.validate()
    if 'asset_files' not in ui:return None
    names=ui_asset_paths(manifest.metadata)
    module=ui['module']
    root=source.root if source is not None else Path(manifest.plugin_dir).resolve()
    directory=(root/module).parent.resolve()
    if not directory.is_relative_to(root) or Path(module).name not in names:
        raise UiAssetError('ui_asset_manifest_invalid')
    files={};total=0
    digest=hashlib.sha256(b'dsh.ui.asset-bundle.v1\0')
    for name in sorted(names):
        if source is not None:
            data=_fixed_file(manifest,name,source,max_bytes=4*1024*1024)
        else:
            path=directory
            try:
                for part in name.split('/'):
                    path=path/part
                    if path.is_symlink():raise UiAssetError('ui_asset_path_invalid')
                if not path.resolve(strict=True).is_relative_to(directory):raise UiAssetError('ui_asset_path_invalid')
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
    if source is not None:source.validate()
    return PublishedBundle(digest.hexdigest(),MappingProxyType(files))
