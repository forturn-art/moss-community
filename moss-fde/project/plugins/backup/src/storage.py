"""Versioned encrypted blocks; storage keys never name arbitrary host files."""
from __future__ import annotations
import hashlib
import os
from pathlib import Path, PurePosixPath
import secrets
from dsh_plugin_runtime.backup import BlockCipher as BlockCipher  # public compatibility export

__all__ = ['LocalStorage', 'BlockCipher', 'BLOCK_SIZE', 'digest']

BLOCK_SIZE = 4 * 1024 * 1024

def digest(raw):
    return hashlib.sha256(raw).hexdigest()

class LocalStorage:
    def __init__(self, root, *, mount_root=None):
        root = Path(root)
        if not root.is_absolute() or root.is_symlink():
            raise ValueError('invalid_destination')
        self.root = root.resolve()
        self.mount_root = Path(mount_root) if mount_root else None
        self._mounted()
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
    def _mounted(self):
        if self.mount_root and (not self.mount_root.is_mount() or not self.root.is_relative_to(self.mount_root.resolve())):
            raise ValueError('destination_not_mounted')
    def path(self, key):
        self._mounted()
        parts = PurePosixPath(key)
        if not key or parts.is_absolute() or '..' in parts.parts or '\\' in key:
            raise ValueError('invalid_storage_key')
        candidate = self.root / key
        if not candidate.resolve().is_relative_to(self.root):
            raise ValueError('invalid_storage_key')
        current = candidate
        while current != self.root:
            if current.is_symlink():
                raise ValueError('invalid_storage_key')
            current = current.parent
        return candidate
    def put(self, key, raw):
        path = self.path(key)
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        temp = path.with_name('.' + path.name + '.' + secrets.token_hex(8))
        try:
            with temp.open('xb') as f:
                os.chmod(temp, 0o600)
                f.write(raw)
                f.flush()
                os.fsync(f.fileno())
            os.replace(temp, path)
            fd = os.open(path.parent, os.O_RDONLY)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)
        finally:
            temp.unlink(missing_ok=True)
    def read(self, key):
        try:
            return self.path(key).read_bytes()
        except FileNotFoundError:
            raise ValueError('block_missing') from None
    def exists(self, key):
        return self.path(key).is_file()
    def delete(self, key):
        self.path(key).unlink(missing_ok=True)
    def probe(self):
        key = '.probe/' + secrets.token_hex(12)
        raw = secrets.token_bytes(128)
        try:
            self.put(key, raw)
            if self.read(key) != raw:
                raise ValueError('destination_verification_failed')
            return {'ok': True, 'free_bytes': __import__('shutil').disk_usage(self.root).free}
        finally:
            self.delete(key)
