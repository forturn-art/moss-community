"""Operator-approved exact declaration bytes; never discover or inspect live sources."""
import base64
import hashlib
import json
import os
from pathlib import Path
import re
import stat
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


def read_manifest_catalog(path,sha256,approved_directories=None,*,plugin_root=None):
    """Select exact approved directories, or a hashed catalog under one trusted root.

    The root form is for product deployment selection. It never scans that root;
    the externally approved catalog digest selects the complete owner set.
    """
    manifests=_read_verified_catalog(path,sha256)
    if (approved_directories is None)==(plugin_root is None):
        raise ValueError('approved_manifest_catalog_invalid')
    if approved_directories is not None:
        if {m.plugin_dir for m in manifests.values()}!={Path(p).resolve() for p in approved_directories}:
            raise ValueError('approved_manifest_catalog_invalid')
    else:
        try:
            root=Path(plugin_root)
            if (not root.is_absolute() or '..' in root.parts
                    or any(p.is_symlink() for p in (root,*root.parents))):raise ValueError
            root=root.resolve()
            if any(m.plugin_dir.parent!=root for m in manifests.values()):raise ValueError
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


class ApprovedCatalogPackages:
    """Operator-private catalog→package mapping; the caller supplies no path."""

    def __init__(self, root):
        self.root=Path(root)
        if not self.root.is_absolute() or self.root!=self.root.resolve(strict=True):
            raise ValueError('approved_catalog_package_mismatch')

    @staticmethod
    def _open_private(path, *, directory=False, relative_to=None):
        flags=os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK
        if directory:flags|=os.O_DIRECTORY
        fd=os.open(path,flags,dir_fd=relative_to)
        try:
            info=os.fstat(fd)
            if (not (stat.S_ISDIR if directory else stat.S_ISREG)(info.st_mode)
                    or info.st_uid!=os.geteuid() or info.st_mode&0o077):
                raise ValueError('approved_catalog_package_mismatch')
            return fd
        except BaseException:
            os.close(fd)
            raise

    def __call__(self,catalog_digest,plugin_id):
        if (not isinstance(catalog_digest,str) or not re.fullmatch('[a-f0-9]{64}',catalog_digest)
                or not isinstance(plugin_id,str) or not re.fullmatch('[a-z][a-z0-9_-]{0,63}',plugin_id)):
            raise ValueError('approved_catalog_package_mismatch')
        root=self._open_private(self.root,directory=True)
        try:
            approval=self._open_private('approved',directory=True,relative_to=root)
            try:
                try:fd=self._open_private(catalog_digest+'.json',relative_to=approval)
                except FileNotFoundError:return None
                with os.fdopen(fd,'rb') as stream:
                    raw=stream.read(65537)
            finally:os.close(approval)
            if len(raw)>65536:raise ValueError('approved_catalog_package_mismatch')
            def unique(pairs):
                result=dict(pairs)
                if len(result)!=len(pairs):raise ValueError('approved_catalog_package_mismatch')
                return result
            data=json.loads(raw,object_pairs_hook=unique)
            if (not isinstance(data,dict) or set(data)!={'schema_version','catalog_sha256','packages'}
                    or type(data['schema_version']) is not int or data['schema_version']!=1
                    or data['catalog_sha256']!=catalog_digest or not isinstance(data['packages'],dict)
                    or len(data['packages'])>256
                    or any(not re.fullmatch('[a-z][a-z0-9_-]{0,63}',key) or not isinstance(value,str)
                           or not re.fullmatch('[a-f0-9]{64}',value)
                           for key,value in data['packages'].items())):
                raise ValueError('approved_catalog_package_mismatch')
            digest=data['packages'].get(plugin_id)
            if digest is None:return None
            packages=self._open_private('packages',directory=True,relative_to=root)
            os.close(packages)
            return self.root/'packages'/digest,digest
        finally:os.close(root)

    def catalog_digests(self):
        root=self._open_private(self.root,directory=True)
        try:
            directory=self._open_private('approved',directory=True,relative_to=root)
            try:names=os.listdir(directory)
            finally:os.close(directory)
        finally:os.close(root)
        if len(names)>128:raise ValueError('approved_catalog_package_mismatch')
        return sorted(name[:-5] for name in names if re.fullmatch('[a-f0-9]{64}\\.json',name))
