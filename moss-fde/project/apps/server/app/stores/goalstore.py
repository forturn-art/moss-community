"""`GoalStore`：从 store.py 拆分（2026-11-11），行为未变。"""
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

class GoalStore:
    """目标模式（决定账 #19）：持久目标 + 多轮续跑 + 断点续做 + 状态跟踪。

    一个账号同一时刻可有一个「进行中」目标（或按 conversation 维度一个）。
    目标不是对话日志的替代，而是「长期任务」的独立凭证：目标文本 + 进度摘要 + 下一步。
    """

    def __init__(self, db_path: Path | str = DB_PATH):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False, isolation_level=None)
        self._conn.row_factory = sqlite3.Row
        self._init()

    def _init(self) -> None:
        _db_exec(self._conn, 
            "CREATE TABLE IF NOT EXISTS goal ("
            "id TEXT PRIMARY KEY, tenant TEXT NOT NULL DEFAULT 'default', account_id TEXT, "
            "conversation_id TEXT, objective TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'active', "
            "rounds INTEGER NOT NULL DEFAULT 0, progress TEXT NOT NULL DEFAULT '', "
            "next_step TEXT NOT NULL DEFAULT '', blocker TEXT NOT NULL DEFAULT '', "
            "created_at TEXT NOT NULL, updated_at TEXT NOT NULL)"
        )
        self._conn.commit()

    def _row(self, r: sqlite3.Row) -> dict:
        return dict(r)

    def active(self, account_id: str | None = None, conversation_id: str | None = None) -> dict | None:
        if conversation_id:
            r = _db_exec(self._conn, 
                "SELECT * FROM goal WHERE conversation_id=? AND status='active' ORDER BY updated_at DESC LIMIT 1",
                (conversation_id,),
            ).fetchone()
        elif account_id:
            r = _db_exec(self._conn, 
                "SELECT * FROM goal WHERE account_id=? AND status='active' ORDER BY updated_at DESC LIMIT 1",
                (account_id,),
            ).fetchone()
        else:
            r = _db_exec(self._conn, "SELECT * FROM goal WHERE status='active' ORDER BY updated_at DESC LIMIT 1").fetchone()
        return self._row(r) if r else None

    def upsert(self, account_id: str, tenant: str, conversation_id: str | None, objective: str,
               status: str, progress: str, next_step: str, blocker: str = "") -> dict:
        """写入/更新目标：优先复用该会话的进行中目标，否则新建。"""
        now = now_iso()
        cur = self.active(conversation_id=conversation_id) or self.active(account_id=account_id)
        if cur:
            _db_exec(self._conn, 
                "UPDATE goal SET objective=?, status=?, rounds=rounds+1, progress=?, next_step=?, blocker=?, updated_at=? WHERE id=?",
                (objective, status, progress, next_step, blocker, now, cur["id"]),
            )
            gid = cur["id"]
        else:
            gid = str(uuid.uuid4())
            _db_exec(self._conn, 
                "INSERT INTO goal (id, tenant, account_id, conversation_id, objective, status, rounds, progress, next_step, blocker, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, 1, ?, ?, ?, ?, ?)",
                (gid, tenant, account_id, conversation_id, objective, status, progress, next_step, blocker, now, now),
            )
        self._conn.commit()
        return self._row(_db_exec(self._conn, "SELECT * FROM goal WHERE id=?", (gid,)).fetchone())

    def set_status(self, gid: str, status: str) -> dict | None:
        if _db_exec(self._conn, "SELECT id FROM goal WHERE id=?", (gid,)).fetchone() is None:
            return None
        _db_exec(self._conn, "UPDATE goal SET status=?, updated_at=? WHERE id=?", (status, now_iso(), gid))
        self._conn.commit()
        return self._row(_db_exec(self._conn, "SELECT * FROM goal WHERE id=?", (gid,)).fetchone())

    def list(self, account_id: str | None = None, tenant: str | None = None) -> list[dict]:
        if account_id:
            rows = _db_exec(self._conn, "SELECT * FROM goal WHERE account_id=? ORDER BY updated_at DESC", (account_id,)).fetchall()
        elif tenant:
            rows = _db_exec(self._conn, "SELECT * FROM goal WHERE tenant=? ORDER BY updated_at DESC", (tenant,)).fetchall()
        else:
            rows = _db_exec(self._conn, "SELECT * FROM goal ORDER BY updated_at DESC").fetchall()
        return [self._row(r) for r in rows]

