"""`AnnotationStore`：从 store.py 拆分（2026-11-11），行为未变。"""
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

class AnnotationStore:
    """标注系统（决定账 #42 后续版）：坏 case + 期望答案，作为回归测试素材（§25 演算）。

    定位：会话级「坏 case + 期望答案」，供后台标注、批量导出为回归测试集。
    多租户：tenant 列隔离（多租户隔离规则第 41 行）；列表按 tenant 过滤，跨租户不泄露。
    """

    def __init__(self, db_path: Path | str = DB_PATH):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False, isolation_level=None)
        self._conn.row_factory = sqlite3.Row
        self._init()

    def _init(self) -> None:
        _db_exec(self._conn,
            "CREATE TABLE IF NOT EXISTS annotation ("
            "id TEXT PRIMARY KEY, conversation_id TEXT NOT NULL, tenant TEXT NOT NULL DEFAULT 'default', "
            "message_id TEXT NOT NULL DEFAULT '', "
            "question TEXT NOT NULL, answer TEXT NOT NULL, "
            "better_answer TEXT NOT NULL DEFAULT '', "
            "status TEXT NOT NULL DEFAULT 'open', created_at TEXT NOT NULL)"
        )
        # 能力级标注扩展列（任务 #15）：capability_id / input_text / expected_output / actual_output / is_bad_case / tenant_id
        for _col, _default in (
            ("capability_id", "''"),
            ("input_text", "''"),
            ("expected_output", "''"),
            ("actual_output", "''"),
            ("is_bad_case", "1"),
            ("tenant_id", "''"),
            ("owner_account_id", "''"),
            ("shared_sample", "'0'"),
        ):
            try:
                _db_exec(self._conn, f"ALTER TABLE annotation ADD COLUMN {_col} TEXT NOT NULL DEFAULT {_default}")
            except Exception:
                pass
        self._conn.commit()

    def add(self, conversation_id: str = "", question: str = "", answer: str = "", tenant: str = "default",
            message_id: str = "", better_answer: str = "", *,
            capability_id: str = "", input_text: str = "", expected_output: str = "",
            actual_output: str = "", is_bad_case: bool = True, tenant_id: str = "",
            idempotent_id: str | None = None, owner_account_id: str = "", shared_sample: bool = False) -> dict:
        """新增一条标注。支持两种模式：
        - 会话级（旧）：conversation_id + question + answer + better_answer
        - 能力级（新·任务 #15）：capability_id + input_text + expected_output + actual_output + is_bad_case
        tenant_id 优先于 tenant（兼容旧调用）。
        """
        aid = idempotent_id or str(uuid.uuid4())
        now = now_iso()
        effective_tenant = tenant_id or tenant
        _db_exec(self._conn,
            "INSERT INTO annotation (id, conversation_id, tenant, message_id, question, answer, "
            "better_answer, status, created_at, capability_id, input_text, expected_output, "
            "actual_output, is_bad_case, tenant_id,owner_account_id,shared_sample) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT(id) DO NOTHING",
            (aid, conversation_id, effective_tenant, message_id, question, answer, better_answer,
             "open", now, capability_id, input_text, expected_output, actual_output,
             "1" if is_bad_case else "0", tenant_id or tenant, owner_account_id,
             "1" if shared_sample and owner_account_id else "0"),
        )
        self._conn.commit()
        if idempotent_id:
            stored = dict(_db_exec(self._conn, "SELECT * FROM annotation WHERE id=?", (aid,)).fetchone())
            if (stored["tenant"], stored["conversation_id"], stored["message_id"], stored["question"],
                stored["answer"], stored["better_answer"]) != (
                    effective_tenant, conversation_id, message_id, question, answer, better_answer):
                raise ValueError("annotation_id_conflict")
            stored["is_bad_case"] = stored["is_bad_case"] == "1"
            stored.pop("owner_account_id", None)
            stored.pop("shared_sample", None)
            return stored
        return {"id": aid, "conversation_id": conversation_id, "tenant": effective_tenant,
                "message_id": message_id, "question": question, "answer": answer,
                "better_answer": better_answer, "status": "open", "created_at": now,
                "capability_id": capability_id, "input_text": input_text,
                "expected_output": expected_output, "actual_output": actual_output,
                "is_bad_case": is_bad_case, "tenant_id": tenant_id or effective_tenant}

    def mark(self, aid: str, status: str = "applied") -> dict | None:
        """标记标注状态（applied=已用于优化 / open=待处理）。缺失返回 None。"""
        row = _db_exec(self._conn, "SELECT * FROM annotation WHERE id=?", (aid,)).fetchone()
        if row is None:
            return None
        _db_exec(self._conn, "UPDATE annotation SET status=? WHERE id=?", (status, aid))
        self._conn.commit()
        return dict(_db_exec(self._conn, "SELECT * FROM annotation WHERE id=?", (aid,)).fetchone())


    def list(self, status: str = "", tenant: str = "", limit: int = 500) -> list[dict]:
        """标注列表。status 按状态筛；tenant 按租户筛（空=全部，管理员跨租户视角）。"""
        conds: list[str] = []
        params: list = []
        if status:
            conds.append("status=?")
            params.append(status)
        if tenant:
            conds.append("tenant=?")
            params.append(tenant)
        where = (" WHERE " + " AND ".join(conds)) if conds else ""
        params.append(limit)
        rows = _db_exec(self._conn,
            f"SELECT * FROM annotation{where} ORDER BY created_at DESC LIMIT ?", tuple(params)
        ).fetchall()
        return [dict(r) for r in rows]

    def list_all(self, capability_id: str | None = None, include_archived: bool = False,
                 tenant_id: str = "") -> list[dict]:
        """能力级标注列表（任务 #15）：按 capability_id 筛选，tenant_id 隔离。
        include_archived=False 时只返回 status!='archived' 的记录。
        """
        conds: list[str] = []
        params: list = []
        if capability_id:
            conds.append("capability_id=?")
            params.append(capability_id)
        if tenant_id:
            conds.append("(tenant_id=? OR tenant=?)")
            params.extend([tenant_id, tenant_id])
        if not include_archived:
            conds.append("COALESCE(status,'open') != 'archived'")
        where = (" WHERE " + " AND ".join(conds)) if conds else ""
        rows = _db_exec(self._conn,
            f"SELECT * FROM annotation{where} ORDER BY created_at DESC", tuple(params)
        ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            # 兼容：is_bad_case 从字符串转布尔
            d["is_bad_case"] = str(d.get("is_bad_case", "1")) == "1"
            out.append(d)
        return out

    def export_regression_set(self, capability_id: str, tenant_id: str = "") -> list[dict]:
        """导出回归测试集（任务 #15）：把某能力的坏 case 标注导出为可重跑格式。

        返回格式：[{input, expected_output, actual_output, annotation_id}]
        只导出 is_bad_case=1 且有 expected_output 的记录（有期望答案才能断言）。
        """
        conds = ["COALESCE(capability_id,'')=?", "COALESCE(is_bad_case,'1')='1'",
                 "COALESCE(status,'open') != 'archived'",
                 "COALESCE(NULLIF(TRIM(expected_output),''), NULLIF(TRIM(better_answer),''), '') != ''"]
        params: list = [capability_id]
        if tenant_id:
            conds.append("(tenant_id=? OR tenant=?)")
            params.extend([tenant_id, tenant_id])
        where = " WHERE " + " AND ".join(conds)
        rows = _db_exec(self._conn,
            f"SELECT * FROM annotation{where} ORDER BY created_at", tuple(params)
        ).fetchall()
        result = []
        for r in rows:
            result.append({
                "input": r["input_text"] or r["question"] or "",
                "expected_output": (r["expected_output"] or "").strip() or (r["better_answer"] or "").strip(),
                "actual_output": r["actual_output"] or r["answer"] or "",
                "annotation_id": r["id"],
            })
        return result

