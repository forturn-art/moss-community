"""`AuditStore`：从 store.py 拆分（2026-11-11），行为未变。"""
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

class AuditStore:
    """审计日志（§14/§24 治理）：记录关键动作，供后台审计追溯。"""

    def __init__(self, db_path: Path | str = DB_PATH):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False, isolation_level=None)
        self._conn.row_factory = sqlite3.Row
        self._lock = threading.RLock()  # 线程池并发访问同一连接时串行化，防 InterfaceError
        self._init()

    def _init(self) -> None:
        _db_exec(self._conn,
            "CREATE TABLE IF NOT EXISTS audit ("
            "id TEXT PRIMARY KEY, action TEXT NOT NULL, subject TEXT NOT NULL, "
            "object TEXT NOT NULL, tenant TEXT NOT NULL DEFAULT 'default', "
            "account TEXT NOT NULL DEFAULT '', ip TEXT NOT NULL DEFAULT '', "
            "idempotency_key TEXT NOT NULL DEFAULT '', "
            "op_type TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL)"
        )
        # 兼容旧库：补齐人物/地点/操作类型列（已存在则跳过）
        for _ddl in (
            "ALTER TABLE audit ADD COLUMN account TEXT NOT NULL DEFAULT ''",
            "ALTER TABLE audit ADD COLUMN ip TEXT NOT NULL DEFAULT ''",
            "ALTER TABLE audit ADD COLUMN idempotency_key TEXT NOT NULL DEFAULT ''",
            "ALTER TABLE audit ADD COLUMN op_type TEXT NOT NULL DEFAULT ''",
        ):
            try:
                _db_exec(self._conn, _ddl)
            except Exception:
                pass
        _db_exec(self._conn, "CREATE UNIQUE INDEX IF NOT EXISTS audit_idempotency ON audit(idempotency_key) WHERE idempotency_key!=''")
        _db_exec(self._conn, 
            "CREATE TABLE IF NOT EXISTS dev_feedback ("
            "id TEXT PRIMARY KEY, answer TEXT NOT NULL, description TEXT NOT NULL, "
            "tenant TEXT NOT NULL DEFAULT 'default', created_at TEXT NOT NULL, "
            "capability_id TEXT NOT NULL DEFAULT '', conversation_id TEXT NOT NULL DEFAULT '', "
            "context TEXT NOT NULL DEFAULT '', status TEXT NOT NULL DEFAULT 'open', "
            "processed_at TEXT NOT NULL DEFAULT '', processed_note TEXT NOT NULL DEFAULT '', "
            "submitter TEXT NOT NULL DEFAULT '', file_ids TEXT NOT NULL DEFAULT '')"
        )
        # 兼容旧库：补齐历史库缺的列（已存在则跳过）
        for _ddl in (
            "ALTER TABLE dev_feedback ADD COLUMN capability_id TEXT NOT NULL DEFAULT ''",
            "ALTER TABLE dev_feedback ADD COLUMN conversation_id TEXT NOT NULL DEFAULT ''",
            "ALTER TABLE dev_feedback ADD COLUMN context TEXT NOT NULL DEFAULT ''",
            "ALTER TABLE dev_feedback ADD COLUMN status TEXT NOT NULL DEFAULT 'open'",
            "ALTER TABLE dev_feedback ADD COLUMN processed_at TEXT NOT NULL DEFAULT ''",
            "ALTER TABLE dev_feedback ADD COLUMN processed_note TEXT NOT NULL DEFAULT ''",
            "ALTER TABLE dev_feedback ADD COLUMN submitter TEXT NOT NULL DEFAULT ''",
            "ALTER TABLE dev_feedback ADD COLUMN file_ids TEXT NOT NULL DEFAULT ''",
        ):
            try:
                _db_exec(self._conn, _ddl)
            except Exception:
                pass
        self._conn.commit()

    def record_dev_feedback(self, answer: str, description: str, tenant: str = "default",
                            capability_id: str = "", conversation_id: str = "",
                            context: str = "", submitter: str = "", file_ids: list[str] | None = None) -> dict:
        with self._lock:
            fid = str(uuid.uuid4())
            _file_ids = json.dumps(file_ids or [], ensure_ascii=False)
            _db_exec(self._conn, 
                "INSERT INTO dev_feedback (id, answer, description, tenant, created_at, capability_id, conversation_id, context, status, processed_at, processed_note, submitter, file_ids) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (fid, answer, description, tenant, now_iso(), capability_id, conversation_id, context, "open", "", "", submitter, _file_ids),
            )
            self._conn.commit()
            return {"id": fid, "answer": answer, "description": description, "tenant": tenant,
                    "capability_id": capability_id, "conversation_id": conversation_id,
                    "context": context, "status": "open", "processed_at": "", "processed_note": "",
                    "submitter": submitter, "file_ids": file_ids or []}

    def mark_dev_feedback(self, fid: str, status: str, note: str = "") -> dict | None:
        """标记台账处理状态（status=done 已处理 / open 重新打开），附处理说明。"""
        with self._lock:
            row = _db_exec(self._conn, "SELECT * FROM dev_feedback WHERE id=?", (fid,)).fetchone()
            if row is None:
                return None
            processed_at = now_iso() if status == "done" else ""
            _db_exec(self._conn,
                "UPDATE dev_feedback SET status=?, processed_at=?, processed_note=? WHERE id=?",
                (status, processed_at, note, fid),
            )
            self._conn.commit()
            return dict(_db_exec(self._conn, "SELECT * FROM dev_feedback WHERE id=?", (fid,)).fetchone())

    def delete_dev_feedback(self, fid: str) -> bool:
        """删除一条台账记录（人工确认后彻底删除，不可恢复）。"""
        with self._lock:
            cur = _db_exec(self._conn, "DELETE FROM dev_feedback WHERE id=?", (fid,))
            self._conn.commit()
            return cur.rowcount > 0

    def list_dev_feedback(self, limit: int = 200, status: str = "") -> list[dict]:
        with self._lock:
            if status:
                rows = _db_exec(self._conn, 
                    "SELECT * FROM dev_feedback WHERE status=? ORDER BY created_at DESC LIMIT ?",
                    (status, limit),
                ).fetchall()
            else:
                rows = _db_exec(self._conn, 
                    "SELECT * FROM dev_feedback ORDER BY created_at DESC LIMIT ?", (limit,)
                ).fetchall()
            out = []
            for r in rows:
                d = dict(r)
                try:
                    d["file_ids"] = json.loads(d.get("file_ids") or "[]")
                except Exception:
                    d["file_ids"] = []
                out.append(d)
            return out

    @staticmethod
    def _legacy_feedback_record(row):
        import hashlib
        value = dict(row)
        value['revision'] = hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
        try:
            value['file_ids'] = json.loads(value.get('file_ids') or '[]')
        except (ValueError, TypeError):
            value['file_ids'] = []
        return value

    def legacy_feedback_page(self, limit: int, offset: int) -> list[dict]:
        """Bounded old ledger rows; authorization belongs to the public provider."""
        with self._lock:
            rows = _db_exec(self._conn, 'SELECT * FROM dev_feedback ORDER BY created_at DESC,id DESC LIMIT ? OFFSET ?', (limit, offset)).fetchall()
            return [self._legacy_feedback_record(row) for row in rows]

    def legacy_feedback_get(self, identifier: str) -> dict | None:
        with self._lock:
            row = _db_exec(self._conn, 'SELECT * FROM dev_feedback WHERE id=?', (identifier,)).fetchone()
            return self._legacy_feedback_record(row) if row else None

    def legacy_feedback_update(self, identifier: str, revision: str, status: str, note: str) -> dict:
        """CAS processing update; original submission/evidence columns are immutable."""
        with self._lock:
            # Do not reacquire the global mutex while holding SQLite's write lock:
            # another AuditStore writer may own that mutex waiting for this commit.
            self._conn.execute('BEGIN IMMEDIATE')
            try:
                raw = self._conn.execute('SELECT * FROM dev_feedback WHERE id=?', (identifier,)).fetchone()
                if raw is None:
                    raise ValueError('feedback_not_found')
                row = self._legacy_feedback_record(raw)
                if row['revision'] != revision:
                    raise ValueError('revision_conflict')
                self._conn.execute('UPDATE dev_feedback SET status=?,processed_at=?,processed_note=? WHERE id=?',
                                   (status, now_iso() if status == 'done' else '', note, identifier))
                result = self._legacy_feedback_record(self._conn.execute(
                    'SELECT * FROM dev_feedback WHERE id=?', (identifier,)).fetchone())
                self._conn.commit()
                return result
            except Exception:
                self._conn.rollback()
                raise

    # 重要操作关键词（人为主动改动 / 与数据相关）：导出/下载/上传/修改/删除/发布/审核/规则/政策/数据等。
    # 命中则 op_type=important（详细记录、重点展示）；其余（对话/改名/运行查询等）op_type=daily（简单记录）。
    _IMPORTANT_HINTS = ("导出", "下载", "上传", "修改", "删除", "发布", "审核", "录入", "新建", "创建",
                        "规则", "政策", "数据", "导入", "撤回", "回退", "恢复", "配置", "权限", "停用",
                        "启用", "续期", "归档", "还原", "重置", "保存")

    @classmethod
    def _classify(cls, action: str) -> str:
        return "important" if any(h in (action or "") for h in cls._IMPORTANT_HINTS) else "daily"

    def record(self, action: str, subject: str, obj: str, tenant: str = "default",
               account: str = "", ip: str = "", op_type: str = "") -> None:
        _op_type = op_type or self._classify(action)
        _db_exec(self._conn, 
            "INSERT INTO audit (id, action, subject, object, tenant, account, ip, op_type, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (str(uuid.uuid4()), action, subject, obj, tenant, account, ip, _op_type, now_iso()),
        )
        self._conn.commit()

    def record_checked(self, action: str, subject: str, obj: str, tenant: str = "default",
                       account: str = "", ip: str = "", op_type: str = "", *, check,
                       security_event=None) -> None:
        """Cancelable audit write; recheck after actual DB reservation and before commit.

        Reuse the existing audit schema. A separate short connection avoids
        changing another caller's busy_timeout or joining its transaction.
        Authority callbacks must not run under shared store locks: their
        resource readers acquire resource locks before the global DB lock.
        SQLite itself serializes this private connection's write transaction.
        """
        import time
        event_id=security_event['event_id'] if security_event is not None else str(uuid.uuid4())
        while True:
            conn=None
            try:
                check()
                conn=sqlite3.connect(str(self.db_path),timeout=0,isolation_level=None)
                if security_event is not None:
                    from ..security_audit import init_outbox, queue_event
                    init_outbox(conn)
                conn.execute('BEGIN IMMEDIATE')
                with _authority_read(check):check()
                values=(action,subject,obj,tenant,account,ip,op_type or self._classify(action))
                old=conn.execute('SELECT action,subject,object,tenant,account,ip,op_type FROM audit WHERE id=?', (event_id,)).fetchone()
                if old is not None:
                    if old!=values:raise ValueError('audit_idempotency_conflict')
                else:
                    conn.execute('INSERT INTO audit (id,action,subject,object,tenant,account,ip,op_type,created_at) VALUES (?,?,?,?,?,?,?,?,?)',
                                 (event_id,*values,now_iso()))
                if security_event is not None:
                    queue_event(conn,security_event,{'tenant_id':tenant,'account_id':account})
                with _authority_read(check):check()
                conn.commit()
                return
            except sqlite3.OperationalError as error:
                if getattr(error,'sqlite_errorcode',None) not in (sqlite3.SQLITE_BUSY,sqlite3.SQLITE_LOCKED):raise
            finally:
                if conn is not None:
                    try:
                        if conn.in_transaction:conn.rollback()
                    finally:conn.close()
            check()
            time.sleep(.02)

    def record_once(self, key: str, action: str, subject: str, obj: str, tenant: str = "default",
                    account: str = "", ip: str = "", op_type: str = "") -> bool:
        """Idempotent main-program audit write for externally delivered operations."""
        if not isinstance(key, str) or not key or len(key) > 200:
            raise ValueError("invalid_audit_idempotency_key")
        _op_type = op_type or self._classify(action)
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                old = self._conn.execute("SELECT action,subject,object,tenant,account FROM audit WHERE idempotency_key=?", (key,)).fetchone()
                expected = (action, subject, obj, tenant, account)
                if old is not None:
                    same = tuple(old) == expected
                    self._conn.execute("COMMIT")
                    return same
                self._conn.execute(
                    "INSERT INTO audit (id,action,subject,object,tenant,account,ip,idempotency_key,op_type,created_at) "
                    "VALUES (?,?,?,?,?,?,?,?,?,?)",
                    (str(uuid.uuid4()), action, subject, obj, tenant, account, ip, key, _op_type, now_iso()))
                self._conn.execute("COMMIT")
                return True
            except Exception:
                if self._conn.in_transaction:
                    self._conn.execute("ROLLBACK")
                raise

    def list_all(self, limit: int = 200, op_type: str = "", tenant: str = "") -> list[dict]:
        # Keep the public /audit response stable; idempotency is internal storage metadata.
        sql = "SELECT id,action,subject,object,tenant,account,ip,op_type,created_at FROM audit"
        conds, args = [], []
        if op_type:
            conds.append("op_type=?")
            args.append(op_type)
        if tenant:
            conds.append("tenant=?")
            args.append(tenant)
        if conds:
            sql += " WHERE " + " AND ".join(conds)
        sql += " ORDER BY created_at DESC LIMIT ?"
        args.append(limit)
        rows = _db_exec(self._conn, sql, tuple(args)).fetchall()
        return [dict(r) for r in rows]

    def list_database_queries(self, connection_id: str, tenant_id: str, limit: int = 100, offset: int = 0) -> list[dict]:
        """Public database audit slice; unrelated actions and tenants never enter output."""
        if type(limit) is not int or not 1 <= limit <= 100 or type(offset) is not int or not 0 <= offset <= 10000:
            raise ValueError('invalid_audit_page')
        with self._lock:
            rows = _db_exec(self._conn,
                "SELECT id,action,account,object,created_at FROM audit "
                "WHERE action='数据库查询' AND subject=? AND tenant=? "
                "ORDER BY created_at DESC,id DESC LIMIT ? OFFSET ?",
                (connection_id,tenant_id,limit,offset)).fetchall()
        result = []
        errors = {'','not_found','forbidden','export_forbidden','invalid_request','readonly_required',
                  'driver_unavailable','connection_unavailable','object_forbidden',
                  'sensitive_query_requires_projection','internal_database_forbidden','query_failed',
                  'duplicate_columns','binary_result_not_supported','result_too_large','cancelled',
                  'timeout','schema_unavailable','audit_unavailable'}
        for row in rows:
            entry = dict(row)
            try:
                facts = json.loads(entry.pop('object'))
            except (ValueError,TypeError):
                facts = {}
            safe = isinstance(facts,dict) and facts.get('connection_id') == connection_id
            for key,length in (('audit_id',32),('fingerprint',64),('purpose_fingerprint',64)):
                value = facts.get(key) if isinstance(facts,dict) else None
                safe = safe and isinstance(value,str) and len(value)==length and all(c in '0123456789abcdef' for c in value)
            if safe:
                safe = (facts.get('purpose') in ('查询','导出','后台调试','会话查数','schema','自定义查询')
                        and isinstance(facts.get('error_code'),str) and facts['error_code'] in errors
                        and all(type(facts.get(k)) is bool for k in ('ok','truncated','export_mode'))
                        and type(facts.get('row_count')) is int and 0 <= facts['row_count'] <= 1000
                        and type(facts.get('elapsed_ms')) in (int,float) and 0 <= facts['elapsed_ms'] <= 3600000)
            keys = ('audit_id','connection_id','fingerprint','purpose','purpose_fingerprint',
                    'ok','error_code','row_count','truncated','elapsed_ms','export_mode')
            entry['facts'] = {key:facts[key] for key in keys} if safe else {}
            result.append(entry)
        return result

    def by_object(self, obj: str, limit: int = 100) -> list[dict]:
        with self._lock:
            rows = _db_exec(self._conn, 
                "SELECT * FROM audit WHERE object=? ORDER BY created_at DESC LIMIT ?", (obj, limit)
            ).fetchall()
            return [dict(r) for r in rows]

