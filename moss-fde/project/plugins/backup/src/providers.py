"""Public reference provider for an exclusively owned SQLite database.

Shared databases must use a scoped logical provider, never this adapter.
"""
from __future__ import annotations
from contextlib import closing
import hashlib
from pathlib import Path
import sqlite3

class SQLiteProvider:
    provider_version = '1'
    def __init__(self, target_id, db_path, *, authorize=None):
        self.target_id = target_id
        self.db_path = Path(db_path).resolve()
        self.authorize = authorize or (lambda p: 'platform:admin' in p.permissions)
    def describe(self, principal):
        if not self.authorize(principal):
            raise PermissionError('provider_forbidden')
        return {'target_id': self.target_id, 'provider_version': self.provider_version,
                'scope': 'platform', 'ready': self.db_path.is_file(), 'supports_restore': False,
                'limitation': '独立数据库快照；恢复切换尚未接入'}
    def snapshot_with_limits(self, principal, destination, budget):
        return self.snapshot(principal, destination, budget=budget)
    def snapshot(self, principal, destination, *, budget=None):
        if not self.describe(principal)['ready']:
            raise ValueError('provider_not_ready')
        path = Path(destination) / 'database.sqlite'
        with closing(sqlite3.connect(self.db_path.as_uri() + '?mode=ro', uri=True, timeout=5)) as source:
            with closing(sqlite3.connect(path)) as target:
                def progress(status, remaining, total):
                    if budget:
                        budget.check(total * source.execute('PRAGMA page_size').fetchone()[0])
                source.backup(target, pages=256, sleep=.01, progress=progress)
                if target.execute('PRAGMA integrity_check').fetchone()[0] != 'ok':
                    raise ValueError('snapshot_invalid')
        sha = hashlib.sha256()
        with path.open('rb') as f:
            while chunk := f.read(4*1024*1024):
                if budget:
                    budget.check(path.stat().st_size)
                sha.update(chunk)
        return {'files': ['database.sqlite'], 'provider_version': self.provider_version,
                'scope': 'platform', 'revision': sha.hexdigest()}
    def validate_restore(self, principal, staged, manifest):
        self.describe(principal)
        if manifest['provider_version'] != self.provider_version:
            raise ValueError('provider_version_mismatch')
        path = Path(staged) / 'database.sqlite'
        with closing(sqlite3.connect(path.as_uri() + '?mode=ro', uri=True)) as conn:
            if conn.execute('PRAGMA integrity_check').fetchone()[0] != 'ok':
                raise ValueError('snapshot_invalid')
        return {'ok': True, 'switch_supported': False}
