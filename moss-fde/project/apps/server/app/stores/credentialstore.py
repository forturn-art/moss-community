"""`CredentialStore`：从 store.py 拆分（2026-11-11），行为未变。"""
from __future__ import annotations

import json
import base64
import binascii
import os
import sqlite3
import secrets
import threading
import uuid
import weakref
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path

import json
import base64
import binascii
import os
import sqlite3
import secrets
import threading
import uuid
import weakref
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from ..store_base import *  # noqa: F401,F403
from ..store_base import _DB_LOCK  # noqa: F401
from ..file_lifecycle import FileLifecycle  # noqa: F401 基类

class CredentialStore:
    """外部账号/API 凭据托管（决定账 #43 / #55 阶段3）。

    按 (tenant_id, provider) 存储加密后的凭据 JSON；tenant_id='' 为平台级模板。
    value 用 secrets_store AES-GCM 加密，绝不落明文。
    """

    def __init__(self, db_path: Path | str = DB_PATH):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False, isolation_level=None)
        self._conn.row_factory = sqlite3.Row
        self._init()

    def _init(self) -> None:
        _db_exec(self._conn,
            "CREATE TABLE IF NOT EXISTS credential ("
            "tenant_id TEXT NOT NULL DEFAULT '', provider TEXT NOT NULL, value TEXT NOT NULL, "
            "created_at TEXT NOT NULL, PRIMARY KEY (tenant_id, provider))"
        )
        self._conn.commit()

    def _encrypt(self, value: dict) -> str:
        from ..secrets_store import encrypt_secret
        return encrypt_secret(json.dumps(value, ensure_ascii=False))

    def _decrypt(self, stored: str) -> dict:
        from ..secrets_store import decrypt_secret, is_encrypted
        if is_encrypted(stored):
            return json.loads(decrypt_secret(stored))
        # 旧明文（迁移前）直接解析
        return json.loads(stored)

    def get(self, provider: str, tenant: str = "") -> dict | None:
        r = _db_fetchone(self._conn, "SELECT value FROM credential WHERE tenant_id=? AND provider=?", (tenant, provider))
        if r is None:
            return None
        try:
            return self._decrypt(r["value"])
        except Exception:
            return None

    def get_strict(self, provider: str, tenant: str = "") -> dict | None:
        """Internal key consumers must distinguish absence from corrupt ciphertext."""
        row = _db_fetchone(self._conn, "SELECT value FROM credential WHERE tenant_id=? AND provider=?", (tenant, provider))
        if row is None:return None
        try:
            value = self._decrypt(row["value"])
            if type(value) is not dict:raise ValueError()
            return value
        except Exception:
            raise ValueError("credential_storage_corrupt") from None

    def set(self, provider: str, value: dict, tenant: str = "") -> dict:
        encrypted = self._encrypt(value)
        _db_exec(self._conn,
            "INSERT INTO credential (tenant_id, provider, value, created_at) VALUES (?, ?, ?, ?) "
            "ON CONFLICT(tenant_id, provider) DO UPDATE SET value=excluded.value",
            (tenant, provider, encrypted, now_iso()),
        )
        self._conn.commit()
        return self.get(provider, tenant) or {}

    def list_providers(self, tenant: str = "") -> list[str]:
        rows = _db_fetchall(self._conn, "SELECT provider FROM credential WHERE tenant_id=? ORDER BY provider", (tenant,))
        return [r["provider"] for r in rows]

    def migrate_plaintext(self, providers: dict[str, dict], tenant: str = "") -> int:
        """幂等迁移：把旧明文凭据 dict（如 product-config.json 的 credentials）加密入库。返回迁移数。"""
        n = 0
        for provider, value in (providers or {}).items():
            existing = self.get(provider, tenant)
            if existing is not None:
                continue  # 已存在，不覆盖
            self.set(provider, dict(value), tenant)
            n += 1
        return n

