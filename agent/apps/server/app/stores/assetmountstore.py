"""`AssetMountStore`：从 store.py 拆分（2026-11-11），行为未变。"""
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
from ..store_base import (
    DB_PATH,
    _db_exec,
    _db_fetchall,
    _db_fetchone,
    now_iso,
)

from ..file_lifecycle import FileLifecycle  # noqa: F401 基类

class AssetMountStore:
    """用户资产挂载表（Ben 2026-09-17）：第二层 optional 资产（能力/工具/插件）的用户选择。

    用户选择 = 真实挂载（per-账号）。global 层资产不落此表（注册即全局生效）。
    """

    def __init__(self, db_path: Path | str = DB_PATH):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False, isolation_level=None)
        self._conn.row_factory = sqlite3.Row
        _db_exec(self._conn, """
            CREATE TABLE IF NOT EXISTS user_asset_mounts (
                account_id TEXT NOT NULL,
                asset_type TEXT NOT NULL,
                asset_id TEXT NOT NULL,
                created_at TEXT NOT NULL,
                PRIMARY KEY(account_id, asset_type, asset_id)
            )""")
        self._conn.commit()

    def mount(self, account_id: str, asset_type: str, asset_id: str) -> bool:
        """用户选择挂载；幂等，返回是否新建。"""
        before = self.is_mounted(account_id, asset_type, asset_id)
        _db_exec(self._conn,
            "INSERT OR IGNORE INTO user_asset_mounts (account_id, asset_type, asset_id, created_at) VALUES (?, ?, ?, ?)",
            (account_id, asset_type, asset_id, now_iso()))
        self._conn.commit()
        return not before

    def unmount(self, account_id: str, asset_type: str, asset_id: str) -> bool:
        """用户取消挂载；返回是否删除了行。"""
        cur = _db_exec(self._conn,
            "DELETE FROM user_asset_mounts WHERE account_id=? AND asset_type=? AND asset_id=?",
            (account_id, asset_type, asset_id))
        self._conn.commit()
        return cur.rowcount > 0

    def mounted(self, account_id: str) -> list[dict]:
        """该账号已挂载的资产列表。"""
        return [dict(r) for r in _db_fetchall(self._conn,
            "SELECT asset_type, asset_id, created_at FROM user_asset_mounts WHERE account_id=? ORDER BY created_at",
            (account_id,))]

    def mounted_ids(self, account_id: str, asset_type: str) -> set[str]:
        """该账号某类资产的已挂载 id 集合。"""
        return {r["asset_id"] for r in _db_fetchall(self._conn,
            "SELECT asset_id FROM user_asset_mounts WHERE account_id=? AND asset_type=?",
            (account_id, asset_type))}

    def is_mounted(self, account_id: str, asset_type: str, asset_id: str) -> bool:
        return _db_fetchone(self._conn,
            "SELECT 1 FROM user_asset_mounts WHERE account_id=? AND asset_type=? AND asset_id=?",
            (account_id, asset_type, asset_id)) is not None

