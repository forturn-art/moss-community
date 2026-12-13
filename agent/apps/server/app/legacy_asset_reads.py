"""Read-only compatibility for explicitly indexed pre-library managed assets.

Ownership remains with the platform's old index; no new writes, Host, migration,
quota reservation or retry after a new-provider error is permitted here.
"""
from contextlib import contextmanager
from pathlib import Path
import sqlite3

from dsh_plugin_runtime.host import require_principal
from .file_lifecycle import FileLifecycle
from .library_asset_service import LibraryAssetService, _TOKEN


class _ReadFiles(FileLifecycle):
    def __init__(self, path):
        self.db_path = Path(path)

    @staticmethod
    def _row(row):
        return dict(row)


class LegacyAssetReads(LibraryAssetService):
    def __init__(self, database, datasets_root, files_root, *, directory=None):
        self.asset_root = Path(datasets_root).resolve() / 'managed-assets'
        self.files_root = Path(files_root).resolve()
        self._files_root_input = Path(files_root)
        self.files = _ReadFiles(database)
        self.directory = directory

    @contextmanager
    def _db(self):
        path = self.asset_root / 'index.sqlite'
        if self.asset_root.is_symlink() or path.is_symlink() or not path.is_file():
            raise ValueError('asset_not_found')
        db = sqlite3.connect(path.as_uri() + '?mode=ro', uri=True, timeout=5)
        db.row_factory = sqlite3.Row
        try:
            db.execute('BEGIN')
            yield db
        finally:
            db.close()

    def owns_reference(self, reference):
        """Select storage by a real old index, never by a new-provider failure."""
        from .library_migration import library_active
        if library_active(self.files.db_path):return False
        if not isinstance(reference, str) or not _TOKEN.fullmatch(reference):
            return False
        if not (self.asset_root / 'index.sqlite').is_file():
            return False
        with self._db() as db:
            return db.execute('SELECT 1 FROM asset_transaction WHERE asset_ref=?',
                              (reference,)).fetchone() is not None

    def _path(self, row):
        if self._files_root_input.is_symlink() or self._files_root_input.resolve() != self.files_root:
            raise ValueError('asset_content_changed')
        return super()._path(row)

    def _file_status(self, row):
        value = super()._file_status(row)
        if value and value.get('version') != row['file_version']:
            raise ValueError('asset_commit_uncertain')
        return value

    def _active_owner(self, principal):
        if self.directory is None or self.directory.validate_user(principal.account_id, principal).get('active') is not True:
            raise ValueError('asset_not_found')

    def _status_action(self, payload, principal, cancel_event, deadline):
        if set(payload) != {'action', 'asset_ref'}:
            raise ValueError('invalid_asset_request')
        with self._db() as db:
            row = self._owned(db, payload['asset_ref'], principal)
            if row['state'] != 'committed':
                raise ValueError('asset_not_found')
            return self._receipt(row, cancel_event, deadline)

    def invoke(self, payload, principal, *, cancel_event=None, deadline=None):
        require_principal(principal)
        self._check(cancel_event, deadline)
        self._active_owner(principal)
        if not isinstance(payload, dict):
            raise ValueError('invalid_asset_request')
        action = payload.get('action')
        if action == 'status':
            result = self._status_action(payload, principal, cancel_event, deadline)
            self._active_owner(principal)
            self._check(cancel_event, deadline)
            return result
        if action == 'read':
            result = self._read(payload, principal, cancel_event, deadline)
            self._active_owner(principal)
            self._check(cancel_event, deadline)
            return result
        raise ValueError('unsupported_asset_action')


class AssetProtocol:
    supports_cancellation = True

    def __init__(self, current, legacy):
        self.current, self.legacy = current, legacy

    def invoke(self, payload, principal, *, cancel_event=None, deadline=None):
        require_principal(principal)
        if (isinstance(payload, dict) and payload.get('action') in ('status', 'read')
                and self.legacy.owns_reference(payload.get('asset_ref'))):
            return self.legacy.invoke(payload, principal, cancel_event=cancel_event, deadline=deadline)
        return self.current.invoke(payload, principal, cancel_event=cancel_event, deadline=deadline)
