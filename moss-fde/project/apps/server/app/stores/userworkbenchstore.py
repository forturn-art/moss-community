"""`UserWorkbenchStore`：从 store.py 拆分（2026-11-11），行为未变。"""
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

class UserWorkbenchStore:
    """用户工作台快捷入口（决定账 #29 能力统一管理）：user_id → 能力列表。

    工作台 = 用户自定义的快捷操作入口：用户在「岗位与能力」里把能力「添加至工作台」，
    工作台只显示该用户添加的能力卡。用户级（每账号独立），租户隔离按 user(account) 归属。
    """

    def __init__(self, db_path: Path | str = DB_PATH):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False, isolation_level=None)
        self._conn.row_factory = sqlite3.Row
        self._init()

    def _init(self) -> None:
        _db_exec(self._conn,
            "CREATE TABLE IF NOT EXISTS user_workbench ("
            "user_id TEXT NOT NULL, tool_id TEXT NOT NULL, "
            "sort_order INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL, "
            "PRIMARY KEY (user_id, tool_id))"
        )
        self._conn.commit()

    def _row(self, r: sqlite3.Row) -> dict:
        return dict(r)

    def list_for_user(self, user_id: str) -> list[dict]:
        rows = _db_exec(self._conn,
            "SELECT * FROM user_workbench WHERE user_id=? ORDER BY sort_order, created_at", (user_id,)).fetchall()
        return [self._row(r) for r in rows]

    def initialize_defaults(self, user_id: str, tool_ids: list[str]) -> None:
        """仅初始化新账号一次；账号全局唯一，初始化标记随账号 tenant 归属。"""
        with _DB_LOCK:
            account = _db_exec(self._conn, "SELECT workbench_initialized FROM account WHERE id=?", (user_id,)).fetchone()
            if account is None or account["workbench_initialized"]:
                return
            if not self.list_for_user(user_id):
                for tool_id in tool_ids:
                    self.add(user_id, tool_id)
            _db_exec(self._conn, "UPDATE account SET workbench_initialized=1 WHERE id=?", (user_id,))
            self._conn.commit()

    def add(self, user_id: str, tool_id: str) -> dict:
        _db_exec(self._conn,
            "INSERT OR IGNORE INTO user_workbench (user_id, tool_id, sort_order, created_at) VALUES (?, ?, 0, ?)",
            (user_id, tool_id, now_iso()))
        self._conn.commit()
        r = _db_exec(self._conn, "SELECT * FROM user_workbench WHERE user_id=? AND tool_id=?",
                     (user_id, tool_id)).fetchone()
        return self._row(r)

    def remove(self, user_id: str, tool_id: str) -> bool:
        _db_exec(self._conn, "DELETE FROM user_workbench WHERE user_id=? AND tool_id=?",
                 (user_id, tool_id))
        self._conn.commit()
        return True

