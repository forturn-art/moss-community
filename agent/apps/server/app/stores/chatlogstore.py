"""`ChatLogStore`：从 store.py 拆分（2026-11-11），行为未变。"""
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
    now_iso,
)

from ..file_lifecycle import FileLifecycle  # noqa: F401 基类

# 名称可由模型、插件或用户给出。只有产品内建分类可随匿名摘要展示。
_PUBLIC_CLASSES = ("greeting", "task", "resource", "question", "change", "command",
                   "agent", "error", "other", "goal", "compact", "edit-capability")


def _public_class(column):
    names = ", ".join("'" + name + "'" for name in _PUBLIC_CLASSES)
    return f"CASE WHEN {column} IN ({names}) THEN {column} ELSE 'other' END"

class ChatLogStore:
    """对话日志：记录每次对话的完整链路（意图识别 → 路由 → 执行 → 回答）。

    用途：
    1. 排查「所问非所答」——还原每次对话的意图/路由/回答全链路；
    2. 分级别总结提炼（summary）——按路由/意图聚合，为持续升级交互体验提供素材。
    """

    def __init__(self, db_path: Path | str = DB_PATH):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False, isolation_level=None)
        self._conn.row_factory = sqlite3.Row
        self._init()

    def _init(self) -> None:
        _db_exec(self._conn, 
            "CREATE TABLE IF NOT EXISTS chat_log ("
            "id TEXT PRIMARY KEY, conversation_id TEXT, tenant TEXT NOT NULL DEFAULT 'default', "
            "message TEXT NOT NULL, intent TEXT, intent_raw TEXT, route TEXT NOT NULL, "
            "capability_id TEXT, resource_id TEXT, answer TEXT, detail TEXT, "
            "duration_ms INTEGER, reason TEXT, trajectory TEXT, reasoning TEXT, created_at TEXT NOT NULL)"
        )
        for _ddl in (
            "ALTER TABLE chat_log ADD COLUMN reason TEXT",
            "ALTER TABLE chat_log ADD COLUMN trajectory TEXT",
            "ALTER TABLE chat_log ADD COLUMN reasoning TEXT",
        ):
            try:
                _db_exec(self._conn, _ddl)
            except Exception:
                pass
        self._conn.commit()

    def record(
        self,
        conversation_id: str | None,
        message: str,
        route: str,
        intent: str | None = None,
        intent_raw: str | None = None,
        capability_id: str | None = None,
        resource_id: str | None = None,
        answer: str | None = None,
        detail: dict | None = None,
        duration_ms: int | None = None,
        reason: str | None = None,
        tenant: str = "default",
        trajectory: list[dict] | None = None,
        reasoning: str | None = None,
    ) -> dict:
        lid = str(uuid.uuid4())
        now = now_iso()
        _db_exec(self._conn, 
            "INSERT INTO chat_log (id, conversation_id, tenant, message, intent, intent_raw, route, "
            "capability_id, resource_id, answer, detail, duration_ms, reason, trajectory, reasoning, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                lid, conversation_id, tenant, message, intent, intent_raw, route,
                capability_id, resource_id, answer,
                json.dumps(detail, ensure_ascii=False) if detail is not None else None,
                duration_ms, reason,
                json.dumps(trajectory, ensure_ascii=False) if trajectory else None,
                reasoning,
                now,
            ),
        )
        self._conn.commit()
        return {"id": lid, "conversation_id": conversation_id, "route": route, "created_at": now}

    @staticmethod
    def _row(r: sqlite3.Row) -> dict:
        d = dict(r)
        for _f in ("detail", "trajectory"):
            if d.get(_f):
                try:
                    d[_f] = json.loads(d[_f])
                except Exception:
                    pass
        return d

    def list_all(self, limit: int = 200) -> list[dict]:
        rows = _db_exec(self._conn, 
            "SELECT * FROM chat_log ORDER BY created_at DESC LIMIT ?", (limit,)
        ).fetchall()
        return [self._row(r) for r in rows]


    def by_conversation(self, cid: str, *, tenant: str | None = None) -> list[dict]:
        rows = _db_exec(self._conn, 
            "SELECT * FROM chat_log WHERE conversation_id=?" +
            (" AND tenant=?" if tenant is not None else "") + " ORDER BY created_at",
            (cid, tenant) if tenant is not None else (cid,)
        ).fetchall()
        return [self._row(r) for r in rows]

    def timings_for_runs(self, cid: str, tenant: str, run_ids: list[str]) -> dict[str, int]:
        """Bounded scalar projection; caller first authorizes the conversation owner."""
        ids = list(dict.fromkeys(rid for rid in run_ids if isinstance(rid, str) and 0 < len(rid) <= 128))[:10]
        if not ids:
            return {}
        slots = ','.join('?' for _ in ids)
        rows = _db_fetchall(self._conn,
            "WITH timings AS (SELECT CASE WHEN json_valid(detail) THEN "
            "COALESCE(json_extract(detail,'$.output.run_id'),json_extract(detail,'$.run_id')) END AS run_id, "
            "duration_ms FROM chat_log WHERE conversation_id=? AND tenant=?) "
            f"SELECT run_id,duration_ms FROM timings WHERE run_id IN ({slots}) GROUP BY run_id "
            "HAVING COUNT(*)=1 AND typeof(duration_ms)='integer' AND duration_ms>=0",
            (cid, tenant, *ids))
        return {row['run_id']: row['duration_ms'] for row in rows}

    def total_duration_by_conversation(self) -> dict[str, int]:
        """每个会话的累计运行时长（ms）：聚合该会话所有对话的 duration_ms。"""
        rows = _db_exec(self._conn, 
            "SELECT conversation_id, SUM(duration_ms) AS total FROM chat_log "
            "WHERE duration_ms IS NOT NULL AND conversation_id IS NOT NULL GROUP BY conversation_id"
        ).fetchall()
        return {r["conversation_id"]: int(r["total"]) for r in rows}

    def summary(self, *, tenant: str | None = None) -> dict:
        """分级别总结：按路由/意图聚合统计（对话日志的提炼入口）。"""
        view = "chat_log"
        args = ()
        if tenant is not None:
            view = ("(SELECT " + _public_class("route") + " AS route, " + _public_class("intent") +
                    " AS intent FROM chat_log WHERE tenant=?)")
            args = (tenant,)
        rows = _db_exec(self._conn, "SELECT route, intent, COUNT(*) AS n FROM " + view +
                        " GROUP BY route, intent ORDER BY n DESC", args).fetchall()
        total = sum(row["n"] for row in rows)
        by_route: dict[str, int] = {}
        by_intent: dict[str, int] = {}
        for r in rows:
            by_route[r["route"]] = by_route.get(r["route"], 0) + r["n"]
            if r["intent"]:
                by_intent[r["intent"]] = by_intent.get(r["intent"], 0) + r["n"]
        return {
            "total": total,
            "by_route": by_route,
            "by_intent": by_intent,
            "breakdown": [dict(r) for r in rows],
        }

