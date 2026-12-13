"""Own-account language preferences, isolated from business data.

The API supplies trusted tenant/account identifiers, never identifiers from a
client request. Each operation owns a short SQLite connection/transaction; no
module-level connection, scheduler, schema rewrite or application import.
"""
from contextlib import closing
from pathlib import Path
import re
import sqlite3

from .localization import normalize_locale


class PreferenceConflict(ValueError):
    def __init__(self, current: dict):
        self.current = dict(current)
        super().__init__("locale_preference_revision_conflict")


class LocalePreferenceStore:
    def __init__(self, db_path):
        self.db_path = Path(db_path).resolve()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self._connect()) as db, db:
            db.execute("""CREATE TABLE IF NOT EXISTS locale_preferences (
                tenant_id TEXT NOT NULL,
                account_id TEXT NOT NULL,
                locale TEXT,
                revision INTEGER NOT NULL CHECK(revision >= 1),
                PRIMARY KEY (tenant_id, account_id)
            )""")

    def _connect(self):
        return sqlite3.connect(self.db_path, timeout=5)

    @staticmethod
    def _identity(tenant_id, account_id):
        if any(not isinstance(value, str) or not value.strip() or len(value) > 256 for value in (tenant_id, account_id)):
            raise ValueError("trusted_identity_required")

    @staticmethod
    def _get(db, tenant_id, account_id):
        row = db.execute("SELECT locale, revision FROM locale_preferences WHERE tenant_id=? AND account_id=?",
                         (tenant_id, account_id)).fetchone()
        return {"locale": row[0], "revision": str(row[1])} if row else {"locale": None, "revision": "0"}

    def get(self, tenant_id: str, account_id: str) -> dict:
        self._identity(tenant_id, account_id)
        with closing(self._connect()) as db:
            return self._get(db, tenant_id, account_id)

    def put(self, tenant_id: str, account_id: str, locale: str | None, *, expected_revision: str) -> dict:
        self._identity(tenant_id, account_id)
        value = normalize_locale(locale) if locale is not None else None
        if (not isinstance(expected_revision, str)
                or re.fullmatch(r"0|[1-9][0-9]{0,17}", expected_revision) is None):
            raise ValueError("invalid_preference_revision")
        with closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            current = self._get(db, tenant_id, account_id)
            if current["revision"] != expected_revision:
                raise PreferenceConflict(current)
            revision = int(expected_revision) + 1
            db.execute("""INSERT INTO locale_preferences (tenant_id, account_id, locale, revision)
                VALUES (?, ?, ?, ?) ON CONFLICT(tenant_id, account_id)
                DO UPDATE SET locale=excluded.locale, revision=excluded.revision""",
                       (tenant_id, account_id, value, revision))
        return {"locale": value, "revision": str(revision)}
