"""Operator-approved exact declaration bytes; never discover or inspect live sources."""
import base64
import hashlib
import json
from pathlib import Path
import re
from .host import HostError,parse_manifest_bytes


def _read_verified_catalog(path,sha256):
    try:
        path=Path(path)
        if (not path.is_absolute() or any(p.is_symlink() for p in (path,*path.parents))
                or not path.is_file() or path.stat().st_size>16*1024*1024
                or not isinstance(sha256,str) or not re.fullmatch('[0-9a-f]{64}',sha256)):
            raise ValueError
        raw=path.read_bytes()
        if len(raw)>16*1024*1024 or hashlib.sha256(raw).hexdigest()!=sha256:raise ValueError
        value=json.loads(raw)
        if not isinstance(value,dict) or set(value)!={'version','plugins'} or type(value['version']) is not int or value['version']!=1:raise ValueError
        entries=value['plugins']
        if not isinstance(entries,list) or not 1<=len(entries)<=256:raise ValueError
        manifests={};directories=set()
        for entry in entries:
            if not isinstance(entry,dict) or set(entry)!={'plugin_id','plugin_dir','manifest_base64','manifest_sha256'}:raise ValueError
            name=entry['plugin_id'];directory=entry['plugin_dir'];encoded=entry['manifest_base64'];digest=entry['manifest_sha256']
            if (not isinstance(name,str) or name in manifests or not isinstance(directory,str)
                    or not Path(directory).is_absolute() or not isinstance(encoded,str) or len(encoded)>1400000
                    or not isinstance(digest,str) or not re.fullmatch('[0-9a-f]{64}',digest)):raise ValueError
            directory=Path(directory)
            if '..' in directory.parts or any(p.is_symlink() for p in (directory,*directory.parents)):
                raise ValueError
            directory=directory.resolve()
            if directory in directories:raise ValueError
            data=base64.b64decode(encoded,validate=True)
            if len(data)>1024*1024 or hashlib.sha256(data).hexdigest()!=digest:raise ValueError
            manifest=parse_manifest_bytes(data,directory)
            if manifest is None or manifest.plugin_id!=name:raise ValueError
            manifests[name]=manifest;directories.add(directory)
        return manifests
    except (ValueError,TypeError,KeyError,OSError,HostError):
        raise ValueError('approved_manifest_catalog_invalid') from None


def read_manifest_catalog(path,sha256,approved_directories=None,*,plugin_root=None,managed_root=None):
    """Select exact approved directories, or a hashed catalog under one trusted root.

    The root form is for product deployment selection. It never scans that root;
    the externally approved catalog digest selects the complete owner set.
    """
    manifests=_read_verified_catalog(path,sha256)
    if (approved_directories is None)==(plugin_root is None):
        raise ValueError('approved_manifest_catalog_invalid')
    if approved_directories is not None:
        if managed_root is not None:raise ValueError('approved_manifest_catalog_invalid')
        if {m.plugin_dir for m in manifests.values()}!={Path(p).resolve() for p in approved_directories}:
            raise ValueError('approved_manifest_catalog_invalid')
    else:
        try:
            root=Path(plugin_root)
            if (not root.is_absolute() or '..' in root.parts
                    or any(p.is_symlink() for p in (root,*root.parents))):raise ValueError
            root=root.resolve()
            managed=Path(managed_root) if managed_root is not None else None
            if managed is not None and (not managed.is_absolute() or '..' in managed.parts
                    or any(p.is_symlink() for p in (managed,*managed.parents))):
                raise ValueError
            if any(m.plugin_dir.parent!=root and
                   (managed is None or m.plugin_dir.parent!=managed or not re.fullmatch(
                       re.escape(m.plugin_id)+r'-[0-9a-f]{64}',m.plugin_dir.name))
                   for m in manifests.values()):
                raise ValueError
        except (TypeError,ValueError,OSError):
            raise ValueError('approved_manifest_catalog_invalid') from None
    return manifests


def read_manifest_catalog_member(path,sha256,*,plugin_id,plugin_dir):
    """Select one fixed owner only after validating every approved catalog entry."""
    manifests=_read_verified_catalog(path,sha256)
    owner=manifests.get(plugin_id)
    if owner is None or owner.plugin_dir!=Path(plugin_dir).resolve():
        raise ValueError('approved_manifest_catalog_invalid')
    return owner
