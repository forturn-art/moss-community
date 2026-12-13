"""`ToolStore`：从 store.py 拆分（2026-11-11），行为未变。"""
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

class ToolStore:
    """工具注册表（决定账 #29）：独立工具（异地就医/自动化任务）独立注册，不走 LLM 能力的版本/spec 那套。

    工具 = 独立插件，有自身的前台页面（front_key 对应前端组件）和后台配置页。工作台/岗位与能力从这里读工具。
    """

    def __init__(self, db_path: Path | str = DB_PATH):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False, isolation_level=None)
        self._conn.row_factory = sqlite3.Row
        self._init()

    def _init(self) -> None:
        _db_exec(self._conn,
            "CREATE TABLE IF NOT EXISTS tool ("
            "id TEXT PRIMARY KEY, name TEXT NOT NULL, description TEXT NOT NULL DEFAULT '', "
            "front_key TEXT NOT NULL DEFAULT '', icon TEXT NOT NULL DEFAULT '', "
            "sort_order INTEGER NOT NULL DEFAULT 0, archived INTEGER NOT NULL DEFAULT 0, "
            "created_at TEXT NOT NULL DEFAULT '')"
        )
        for col, ddl in (("category", "TEXT NOT NULL DEFAULT ''"), ("tags", "TEXT NOT NULL DEFAULT '[]'"), ("status", "TEXT NOT NULL DEFAULT 'active'")):
            try:
                _db_exec(self._conn, f"ALTER TABLE tool ADD COLUMN {col} {ddl}")
            except Exception:
                pass
        self._conn.commit()

    def _row(self, r: sqlite3.Row) -> dict:
        d = dict(r)
        d["archived"] = bool(d.get("archived"))
        try:
            d["tags"] = json.loads(d.get("tags") or "[]")
        except Exception:
            d["tags"] = []
        return d

    def ensure(self, name: str, front_key: str, description: str = "", icon: str = "") -> dict:
        """按 front_key 幂等注册工具。"""
        row = _db_exec(self._conn, "SELECT * FROM tool WHERE front_key=?", (front_key,)).fetchone()
        if row:
            return self._row(row)
        tid = str(uuid.uuid4())
        _db_exec(self._conn,
            "INSERT INTO tool (id, name, description, front_key, icon, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            (tid, name, description, front_key, icon, now_iso()))
        self._conn.commit()
        return self._row(_db_exec(self._conn, "SELECT * FROM tool WHERE id=?", (tid,)).fetchone())

    @staticmethod
    def initialization_snapshot(connection) -> list[dict]:
        """Trusted same-transaction public catalog; never reads personal choices."""
        return [dict(row) for row in connection.execute(
            'SELECT id, front_key FROM tool WHERE archived=0 ORDER BY sort_order, name').fetchall()]

    def list_all(self) -> list[dict]:
        rows = _db_exec(self._conn, "SELECT * FROM tool ORDER BY sort_order, name").fetchall()
        return [self._row(r) for r in rows]

    def get(self, tool_id: str) -> dict | None:
        r = _db_exec(self._conn, "SELECT * FROM tool WHERE id=?", (tool_id,)).fetchone()
        return self._row(r) if r else None

    def archive(self, tool_id: str, archived: bool = True) -> dict | None:
        """归档 / 恢复工具（决定账 #41 回收站）。"""
        if self.get(tool_id) is None:
            return None
        _db_exec(self._conn, "UPDATE tool SET archived=? WHERE id=?", (1 if archived else 0, tool_id))
        self._conn.commit()
        return self.get(tool_id)

    def delete(self, tool_id: str) -> bool:
        """彻底删除工具（决定账 #41 回收站→彻底删除）。"""
        if self.get(tool_id) is None:
            return False
        _db_exec(self._conn, "DELETE FROM tool WHERE id=?", (tool_id,))
        self._conn.commit()
        return True

    def set_category(self, tool_id: str, category: str) -> dict | None:
        """工具分类（插件统一分类，决定账 #41）。"""
        if self.get(tool_id) is None:
            return None
        _db_exec(self._conn, "UPDATE tool SET category=? WHERE id=?", (category or "", tool_id))
        self._conn.commit()
        return self.get(tool_id)

    def set_tags(self, tool_id: str, tags: list[str]) -> dict | None:
        """工具标签（≤3，决定账 #41）。"""
        if self.get(tool_id) is None:
            return None
        tags = [t.strip() for t in (tags or []) if isinstance(t, str) and t.strip()][:3]
        _db_exec(self._conn, "UPDATE tool SET tags=? WHERE id=?", (json.dumps(tags, ensure_ascii=False), tool_id))
        self._conn.commit()
        return self.get(tool_id)

    def set_icon(self, tool_id: str, icon: str) -> dict | None:
        """工具图标（换图标，决定账 #41）。"""
        if self.get(tool_id) is None:
            return None
        _db_exec(self._conn, "UPDATE tool SET icon=? WHERE id=?", (icon or "box", tool_id))
        self._conn.commit()
        return self.get(tool_id)

    def set_sort_order(self, tool_id: str, order: int) -> None:
        """工具拖拽排序（决定账 #41：治理页卡片拖拽）。"""
        _db_exec(self._conn, "UPDATE tool SET sort_order=? WHERE id=?", (order, tool_id))
        self._conn.commit()

    def set_status(self, tool_id: str, status: str) -> dict | None:
        """工具启停状态切换（active / disabled）。"""
        if self.get(tool_id) is None:
            return None
        _db_exec(self._conn, "UPDATE tool SET status=? WHERE id=?", (status, tool_id))
        self._conn.commit()
        return self.get(tool_id)

