"""`ConversationStore`：从 store.py 拆分（2026-11-11），行为未变。"""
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

class ConversationStore:
    """会话（对话历史）· SQLite 存储。DSH 式：标题 + 状态（done/thinking）+ 消息。"""

    def __init__(self, db_path: Path | str = DB_PATH):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False, isolation_level=None)
        self._conn.row_factory = sqlite3.Row
        self._init()

    def _init(self) -> None:
        _db_exec(self._conn, 
            "CREATE TABLE IF NOT EXISTS conversation ("
            "id TEXT PRIMARY KEY, name TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'done', "
            "tenant TEXT NOT NULL DEFAULT 'default', archived INTEGER NOT NULL DEFAULT 0, "
            "project TEXT, model TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL)"
        )
        _db_exec(self._conn, 
            "CREATE TABLE IF NOT EXISTS message ("
            "id TEXT PRIMARY KEY, conversation_id TEXT NOT NULL, role TEXT NOT NULL, "
            "content TEXT NOT NULL, created_at TEXT NOT NULL, meta TEXT NOT NULL DEFAULT '')"
        )
        try:
            _db_exec(self._conn, "ALTER TABLE message ADD COLUMN meta TEXT NOT NULL DEFAULT ''")
        except Exception:
            pass
        _db_exec(self._conn, 
            "CREATE TABLE IF NOT EXISTS project ("
            "id TEXT PRIMARY KEY, name TEXT NOT NULL, description TEXT NOT NULL DEFAULT '', "
            "tenant TEXT NOT NULL DEFAULT 'default', created_at TEXT NOT NULL)"
        )
        if 'owner_account_id' not in {r[1] for r in self._conn.execute('PRAGMA table_info(conversation)')}:
            _db_exec(self._conn, "ALTER TABLE conversation ADD COLUMN owner_account_id TEXT NOT NULL DEFAULT ''")
        # 兼容旧库：project 补 tenant 列（决定账 #17 租户隔离；旧数据回填 default = 平台总部）
        try:
            _db_exec(self._conn, "ALTER TABLE project ADD COLUMN tenant TEXT NOT NULL DEFAULT 'default'")
        except Exception:
            pass
        # Phase 5：项目关联资源库目录
        try:
            _db_exec(self._conn, "ALTER TABLE project ADD COLUMN folder_id TEXT NOT NULL DEFAULT ''")
        except Exception:
            pass
        # Phase 5：项目软删除（30天保留期）
        try:
            _db_exec(self._conn, "ALTER TABLE project ADD COLUMN deleted_at TEXT")
        except Exception:
            pass
        # 兼容旧库：追加列
        try:
            _db_exec(self._conn, "ALTER TABLE conversation ADD COLUMN archived INTEGER NOT NULL DEFAULT 0")
        except Exception:
            pass
        try:
            _db_exec(self._conn, "ALTER TABLE conversation ADD COLUMN project TEXT")
        except Exception:
            pass
        try:
            _db_exec(self._conn, "ALTER TABLE conversation ADD COLUMN model TEXT")
        except Exception:
            pass
        # 会话指令（决定账 #19 / CC-05 计划模式 + CC-07 压缩摘要）：会话级持久状态
        try:
            _db_exec(self._conn, "ALTER TABLE conversation ADD COLUMN plan INTEGER NOT NULL DEFAULT 0")
        except Exception:
            pass
        try:
            _db_exec(self._conn, "ALTER TABLE conversation ADD COLUMN summary TEXT NOT NULL DEFAULT ''")
        except Exception:
            pass
        try:
            _db_exec(self._conn, "ALTER TABLE conversation ADD COLUMN pending TEXT NOT NULL DEFAULT ''")
        except Exception:
            pass
        try:
            _db_exec(self._conn, "ALTER TABLE conversation ADD COLUMN total_duration_ms INTEGER NOT NULL DEFAULT 0")
        except Exception:
            pass
        # 自动压缩进度：上次压缩时的消息数（决定账 #55 补：按条数触发 + 不每条消息重复压）
        try:
            _db_exec(self._conn, "ALTER TABLE conversation ADD COLUMN compacted_count INTEGER NOT NULL DEFAULT 0")
        except Exception:
            pass
        # 未读标记：运行完成但用户尚未查看的会话（done 时置 1，用户查看后清除）
        try:
            _db_exec(self._conn, "ALTER TABLE conversation ADD COLUMN unread INTEGER NOT NULL DEFAULT 0")
        except Exception:
            pass
        try:
            _db_exec(self._conn, "ALTER TABLE conversation ADD COLUMN pinned INTEGER NOT NULL DEFAULT 0")
        except Exception:
            pass
        try:
            _db_exec(self._conn, "ALTER TABLE conversation ADD COLUMN professional_profile TEXT NOT NULL DEFAULT ''")
        except Exception:
            pass
        # Trusted marker distinguishing a project-purge unlink from an ordinary
        # conversation with no sidebar group. It preserves the immutable
        # professional project binding without exposing it as a client field.
        try:
            _db_exec(self._conn, "ALTER TABLE conversation ADD COLUMN project_purge_id TEXT")
        except Exception:
            pass
        _db_exec(self._conn, "CREATE TABLE IF NOT EXISTS project_purge_receipt ("
                 "project_id TEXT NOT NULL, tenant TEXT NOT NULL, account_id TEXT NOT NULL, "
                 "moved_conversations INTEGER NOT NULL, purged_at TEXT NOT NULL, "
                 "PRIMARY KEY(project_id,tenant,account_id))")
        # 会话级点赞/点踩反馈（决定账 #42：Q2=B 会话级；message_id 预留日后消息级）
        _db_exec(self._conn,
            "CREATE TABLE IF NOT EXISTS conversation_feedback ("
            "id TEXT PRIMARY KEY, conversation_id TEXT NOT NULL, tenant TEXT NOT NULL DEFAULT 'default', "
            "vote TEXT NOT NULL, comment TEXT NOT NULL DEFAULT '', "
            "message_id TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL)"
        )
        try:
            _db_exec(self._conn, "ALTER TABLE conversation_feedback ADD COLUMN message_id TEXT NOT NULL DEFAULT ''")
        except Exception:
            pass
        _db_exec(self._conn,
            "CREATE TABLE IF NOT EXISTS professional_project_navigation ("
            "tenant TEXT NOT NULL, account_id TEXT NOT NULL, provider TEXT NOT NULL, "
            "profile_id TEXT NOT NULL, project_id TEXT NOT NULL, label TEXT NOT NULL DEFAULT '', "
            "marker TEXT NOT NULL DEFAULT '', is_default INTEGER NOT NULL DEFAULT 0, "
            "PRIMARY KEY (tenant, account_id, provider, profile_id, project_id))")
        _db_exec(self._conn,
            "CREATE UNIQUE INDEX IF NOT EXISTS professional_project_default ON "
            "professional_project_navigation (tenant, account_id, provider, profile_id) WHERE is_default=1")
        self._conn.commit()
        from ..personal_projects import PersonalProjects
        self.personal_projects = PersonalProjects(self.db_path)
        self.personal_projects.initialize()

    def _row(self, r: sqlite3.Row) -> dict:
        keys = r.keys()
        raw_profile = r["professional_profile"] if "professional_profile" in keys else ""
        try:
            professional_profile = json.loads(raw_profile) if raw_profile else None
            if professional_profile is not None and not isinstance(professional_profile, dict):
                professional_profile = {}
        except (ValueError, TypeError):
            # A malformed persisted profile is a bound-but-invalid conversation;
            # callers fail closed instead of treating it as an ordinary chat.
            professional_profile = {}
        return {
            "id": r["id"], "name": r["name"], "status": r["status"], "tenant": r["tenant"],
            "owner_account_id": r["owner_account_id"] if "owner_account_id" in keys else "",
            "archived": bool(r["archived"]), "project": r["project"], "model": r["model"],
            "plan": bool(r["plan"]) if "plan" in keys else False,
            "summary": r["summary"] if "summary" in keys else "",
            "total_duration_ms": int(r["total_duration_ms"] or 0) if "total_duration_ms" in keys else 0,
            "unread": bool(r["unread"]) if "unread" in keys else False,
            "pinned": bool(r["pinned"]) if "pinned" in keys else False,
            "professional_profile": professional_profile,
            "created_at": r["created_at"], "updated_at": r["updated_at"],
        }

    def create(self, name: str = "新对话", tenant: str = "default", project: str | None = None,
               owner_account_id: str = "", professional_profile: dict | None = None, *, require_project_owner: bool = False) -> dict:
        cid = str(uuid.uuid4())
        now = now_iso()
        profile_json = ""
        if professional_profile is not None:
            from ..dialogue_profiles import validate_binding
            profile_json = json.dumps(validate_binding(professional_profile), ensure_ascii=False, sort_keys=True)
        params = (cid, name, "done", tenant, project, owner_account_id, profile_json, now, now)
        sql = "INSERT INTO conversation (id,name,status,tenant,project,owner_account_id,professional_profile,created_at,updated_at) "
        if require_project_owner:
            sql += "SELECT ?,?,?,?,?,?,?,?,? WHERE EXISTS(SELECT 1 FROM project_account WHERE project_id=? AND tenant=? AND account_id=? AND deleted_at IS NULL AND purged_at IS NULL)"
            params += (project, tenant, owner_account_id)
        else:
            sql += "VALUES(?,?,?,?,?,?,?,?,?)"
        if not _db_exec(self._conn, sql, params).rowcount:
            raise ValueError('personal_project_not_found')
        self._conn.commit()
        if not require_project_owner and owner_account_id and project:
            # Trusted legacy import/fixtures may create historical references;
            # public creation always uses the atomic owner condition above.
            if _db_fetchone(self._conn, 'SELECT 1 FROM project_legacy_source WHERE project_id=? AND tenant=?', (project,tenant)):
                self.personal_projects.adopt_legacy()
        return self.get(cid)  # type: ignore[return-value]

    def get(self, cid: str) -> dict | None:
        r = _db_fetchone(self._conn, "SELECT * FROM conversation WHERE id=?", (cid,))
        return self._row(r) if r else None

    def list_all(self, tenant: str | None = None, owner_account_id: str | None = None) -> list[dict]:
        """会话列表。tenant 传则按租户过滤（决定账 #17 多租户隔离）。"""
        if tenant is None:
            rows = _db_fetchall(self._conn, "SELECT * FROM conversation ORDER BY updated_at DESC")
        else:
            rows = _db_fetchall(self._conn, "SELECT * FROM conversation WHERE tenant=? ORDER BY updated_at DESC", (tenant,))
        return [self._row(r) for r in rows if owner_account_id is None or (bool(owner_account_id) and r["owner_account_id"] == owner_account_id)]

    @staticmethod
    def _page_cursor_encode(updated_at: str, conversation_id: str) -> str:
        raw = json.dumps([updated_at, conversation_id], ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")

    @staticmethod
    def _page_cursor_decode(cursor: str) -> tuple[str, str]:
        try:
            raw = base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4))
            value = json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError, json.JSONDecodeError, binascii.Error):
            raise ValueError("invalid_cursor") from None
        if (not isinstance(value, list) or len(value) != 2
                or not all(isinstance(part, str) and part for part in value)):
            raise ValueError("invalid_cursor")
        return value[0], value[1]

    def list_page(self, *, tenant: str, owner_account_id: str, category: str = "recent",
                  query: str = "", cursor: str = "", limit: int = 50,
                  project_id: str | None = None) -> dict:
        """Search the complete authorized set, then return one stable keyset page."""
        if category not in {"recent", "unfiled", "archived", "unread", "pinned"}:
            raise ValueError("invalid_category")
        if type(limit) is not int or not 1 <= limit <= 100:
            raise ValueError("invalid_limit")
        where = ["c.tenant=?", "c.owner_account_id=?", "c.owner_account_id<>''"]
        args: list[object] = [tenant, owner_account_id]
        if category == "unfiled":
            where.extend(["c.project IS NULL", "c.archived=0"])
        elif category == "recent":
            where.append("c.archived=0")
        elif category == "archived":
            where.append("c.archived=1")
        elif category == "unread":
            where.append("c.unread=1")
        elif category == "pinned":
            where.append("c.pinned=1")
        if project_id is not None:
            where.append("c.project=?")
            args.append(project_id)
        query = (query or "").strip()
        if query:
            where.append("(instr(lower(c.name),lower(?))>0 OR EXISTS ("
                         "SELECT 1 FROM message m WHERE m.conversation_id=c.id "
                         "AND instr(lower(m.content),lower(?))>0))")
            args.extend([query, query])
        if cursor:
            updated_at, conversation_id = self._page_cursor_decode(cursor)
            where.append("(c.updated_at<? OR (c.updated_at=? AND c.id<?))")
            args.extend([updated_at, updated_at, conversation_id])
        rows = _db_fetchall(self._conn,
            "SELECT c.* FROM conversation c WHERE " + " AND ".join(where)
            + " ORDER BY c.updated_at DESC,c.id DESC LIMIT ?", (*args, limit + 1))
        has_more = len(rows) > limit
        page = rows[:limit]
        items = [self._row(row) for row in page]
        next_cursor = self._page_cursor_encode(page[-1]["updated_at"], page[-1]["id"]) if has_more and page else None
        return {"items": items, "next_cursor": next_cursor, "has_more": has_more}

    def rename(self, cid: str, name: str) -> dict | None:
        if self.get(cid) is None:
            return None
        _db_exec(self._conn, "UPDATE conversation SET name=?, updated_at=? WHERE id=?", (name, now_iso(), cid))
        self._conn.commit()
        return self.get(cid)

    def touch(self, cid: str, status: str, name: str | None = None) -> dict | None:
        """更新状态 + 可选改名（首条消息触发）。done 时标记未读（用户在看则前端随即清除）。"""
        cur = self.get(cid)
        if cur is None:
            return None
        now = now_iso()
        _db_exec(self._conn, 
            "UPDATE conversation SET status=?, unread=CASE WHEN ?='done' THEN 1 ELSE unread END, name=COALESCE(?, name), updated_at=? WHERE id=?",
            (status, status, name, now, cid),
        )
        self._conn.commit()
        return self.get(cid)

    def set_read(self, cid: str) -> None:
        """清除会话未读标记（用户查看后）。"""
        if self.get(cid) is None:
            return
        _db_exec(self._conn, "UPDATE conversation SET unread=0 WHERE id=?", (cid,))
        self._conn.commit()

    def set_unread(self, cid: str) -> dict | None:
        if self.get(cid) is None:
            return None
        _db_exec(self._conn, "UPDATE conversation SET unread=1 WHERE id=?", (cid,))
        self._conn.commit()
        return self.get(cid)

    def set_pinned(self, cid: str, pinned: bool) -> dict | None:
        if self.get(cid) is None:
            return None
        _db_exec(self._conn, "UPDATE conversation SET pinned=? WHERE id=?", (1 if pinned else 0, cid))
        self._conn.commit()
        return self.get(cid)

    def add_duration(self, cid: str, ms: int) -> None:
        """累加会话累计运行时长（每轮消息处理耗时）。前端「本对话累计运行」读取 total_duration_ms。"""
        if not ms or self.get(cid) is None:
            return
        _db_exec(self._conn,
            "UPDATE conversation SET total_duration_ms = total_duration_ms + ? WHERE id=?",
            (int(ms), cid),
        )
        self._conn.commit()

    def message_count(self, cid: str) -> int:
        """会话消息数（0 = 空会话，点「新会话」没输入就离开的残留）。"""
        r = _db_fetchone(self._conn, "SELECT COUNT(*) FROM message WHERE conversation_id=?", (cid,))
        return int(r[0]) if r else 0

    def delete(self, cid: str) -> bool:
        """物理删除会话及其消息 / 对话日志 / 目标 / 反馈（级联）。空会话自动取消用。"""
        if self.get(cid) is None:
            return False
        _db_exec(self._conn, "DELETE FROM message WHERE conversation_id=?", (cid,))
        for tbl in ("chat_log", "goal", "conversation_feedback"):
            try:
                _db_exec(self._conn, f"DELETE FROM {tbl} WHERE conversation_id=?", (cid,))
            except Exception:
                pass  # 表由其它 store 建，独立测试库里可能不存在
        _db_exec(self._conn, "DELETE FROM conversation WHERE id=?", (cid,))
        self._conn.commit()
        return True

    # ---- 会话级点赞/点踩反馈（决定账 #42：Q2=B）----
    def add_feedback(self, cid: str, vote: str, tenant: str = "default", comment: str = "", message_id: str = "") -> dict | None:
        """落一条会话级反馈（vote up/down）；message_id 预留日后消息级。"""
        if self.get(cid) is None:
            return None
        fid = str(uuid.uuid4())
        now = now_iso()
        _db_exec(self._conn,
            "INSERT INTO conversation_feedback (id, conversation_id, tenant, vote, comment, message_id, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (fid, cid, tenant, vote, comment, message_id, now),
        )
        self._conn.commit()
        return {"id": fid, "conversation_id": cid, "tenant": tenant, "vote": vote,
                "comment": comment, "message_id": message_id, "created_at": now}

    def feedbacks(self, cid: str) -> list[dict]:
        """读某会话的全部反馈（按时间正序）。"""
        rows = _db_fetchall(self._conn,
            "SELECT * FROM conversation_feedback WHERE conversation_id=? ORDER BY created_at", (cid,))
        return [dict(r) for r in rows]

    def purge_empty(self, tenant: str | None = None, owner_account_id: str | None = None) -> int:
        """删除空会话（无任何消息）——「新会话」点击后未输入就离开的残留。返回删除数。"""
        if tenant is not None:
            rows = _db_fetchall(self._conn,
                "SELECT id FROM conversation WHERE tenant=? AND id NOT IN (SELECT DISTINCT conversation_id FROM message)",
                (tenant,))
        else:
            rows = _db_fetchall(self._conn,
                "SELECT id FROM conversation WHERE id NOT IN (SELECT DISTINCT conversation_id FROM message)")
        n = 0
        for r in rows:
            if owner_account_id is not None and self.get(r["id"]).get("owner_account_id") not in ("",owner_account_id):
                continue
            self.delete(r["id"])
            n += 1
        return n

    def add_message(self, cid: str, role: str, content: str, meta: str = "") -> dict:
        with _confirmation_lock(self.db_path, cid):
            mid = str(uuid.uuid4())
            now = now_iso()
            _db_exec(self._conn, 
                "INSERT INTO message (id, conversation_id, role, content, created_at, meta) VALUES (?, ?, ?, ?, ?, ?)",
                (mid, cid, role, content, now, meta or ""),
            )
            self._conn.commit()
            return {"id": mid, "conversation_id": cid, "role": role, "content": content, "meta": meta or "", "created_at": now}

    # ---- 会话指令持久状态（CC-05 计划模式 / CC-07 压缩摘要） ----
    def get_plan(self, cid: str) -> bool:
        r = _db_fetchone(self._conn, "SELECT plan FROM conversation WHERE id=?", (cid,))
        return bool(r[0]) if r else False

    def set_plan(self, cid: str, on: bool) -> dict | None:
        if self.get(cid) is None:
            return None
        _db_exec(self._conn, "UPDATE conversation SET plan=?, updated_at=? WHERE id=?", (1 if on else 0, now_iso(), cid))
        self._conn.commit()
        return self.get(cid)

    def get_summary(self, cid: str) -> str:
        r = _db_fetchone(self._conn, "SELECT summary FROM conversation WHERE id=?", (cid,))
        return (r[0] or "") if r else ""

    def set_summary_if_current(self, cid: str, text: str, expected: str, *, covered_count=None, expected_count=None, account=None) -> bool:
        if covered_count is None:
            result = _db_exec(self._conn, "UPDATE conversation SET summary=?, updated_at=? WHERE id=? AND COALESCE(summary,'')=?", (text, now_iso(), cid, expected))
        else:
            if type(covered_count) is not int or type(expected_count) is not int or covered_count < expected_count or expected_count < 0:
                raise ValueError('invalid_checkpoint_progress')
            if not account or not account.get('tenant_id') or not account.get('account_id'):
                raise ValueError('trusted_account_required')
            # A single conditional statement commits summary and actual snapshot progress.
            # Existing conversations are tenant scoped; no ownership schema is introduced.
            result = _db_exec(self._conn, "UPDATE conversation SET summary=?, compacted_count=?, updated_at=? WHERE id=? AND tenant=? AND archived=0 AND COALESCE(summary,'')=? AND COALESCE(compacted_count,0)=?",
                             (text, covered_count, now_iso(), cid, account['tenant_id'], expected, expected_count))
        self._conn.commit()
        return result.rowcount == 1

    def set_summary(self, cid: str, text: str) -> dict | None:
        if self.get(cid) is None:
            return None
        _db_exec(self._conn, "UPDATE conversation SET summary=?, updated_at=? WHERE id=?", (text or "", now_iso(), cid))
        self._conn.commit()
        return self.get(cid)

    # ---- 待补输入（CC-03 / F-02）：会话级未完成能力调用的追问续接状态 ----
    def get_pending(self, cid: str) -> dict | None:
        r = _db_fetchone(self._conn, "SELECT pending FROM conversation WHERE id=?", (cid,))
        if not r or not r[0]:
            return None
        try:
            return json.loads(r[0])
        except Exception:
            return None

    def set_pending(self, cid: str, pending: dict | None) -> dict | None:
        with _confirmation_lock(self.db_path, cid):
            if self.get(cid) is None:
                return None
            _db_exec(self._conn, "UPDATE conversation SET pending=?, updated_at=? WHERE id=?",
                     (json.dumps(pending, ensure_ascii=False) if pending else "", now_iso(), cid))
            self._conn.commit()
            return self.get(cid)

    def replace_pending_if_current(self, cid, expected_pending, pending):
        with _confirmation_lock(self.db_path, cid):
            if self.get_pending(cid) != expected_pending or self.get(cid) is None:
                return False
            self.set_pending(cid, pending)
            return True

    def clear_pending_if_current(self, cid, expected_pending):
        with _confirmation_lock(self.db_path, cid):
            if self.get_pending(cid) != expected_pending:
                return False
            self.set_pending(cid, None)
            return True

    @contextmanager
    def pending_confirmation_guard(self, cid, expected_pending, user_message_id):
        """Single-host conversation gate; no model call while holding this lock."""
        with _confirmation_lock(self.db_path, cid):
            row = _db_fetchone(self._conn, "SELECT id FROM message WHERE conversation_id=? AND role='user' ORDER BY created_at DESC,rowid DESC LIMIT 1", (cid,))
            valid = self.get_pending(cid) == expected_pending and bool(row and row["id"] == user_message_id)
            yield valid

    def receipt_files(self, cid, account, *, cursor=0, limit=50, file_id=None):
        """Legacy message file metadata only, scoped before projection."""
        clause = " AND json_extract(j.value,'$.id')=?" if file_id else ''
        params = [cid, account['tenant_id'], account['account_id']]
        if file_id: params.append(file_id)
        params += [max(1, min(int(limit), 100)), max(0, int(cursor))]
        rows = _db_fetchall(self._conn, """SELECT j.value FROM message m
            JOIN conversation c ON c.id=m.conversation_id,
            json_each(CASE WHEN json_valid(m.meta) THEN json_extract(m.meta,'$.files') END) j
            WHERE c.id=? AND c.tenant=? AND c.owner_account_id=?
            AND (NOT json_valid(m.meta) OR json_extract(m.meta,'$.run_id') IS NULL)""" + clause +
            " ORDER BY m.created_at DESC,m.rowid DESC LIMIT ? OFFSET ?", tuple(params))
        return [{k: value[k] for k in ('id','name','parent_id','content_hash') if k in value}
                for row in rows for value in [json.loads(row[0])] if isinstance(value, dict)]

    def messages(self, cid: str) -> list[dict]:
        rows = _db_fetchall(self._conn,
            "SELECT * FROM message WHERE conversation_id=? ORDER BY created_at", (cid,)
        )
        return [dict(r) for r in rows]

    # ---- 自动压缩进度（决定账 #55 补）----
    def get_compacted_count(self, cid: str) -> int:
        """上次自动压缩时的消息数；从未压缩返回 0。"""
        r = _db_fetchone(self._conn, "SELECT compacted_count FROM conversation WHERE id=?", (cid,))
        if not r:
            return 0
        try:
            return int(r[0] or 0)
        except (TypeError, ValueError):
            return 0

    def set_compacted_count(self, cid: str, count: int) -> dict | None:
        if self.get(cid) is None:
            return None
        _db_exec(self._conn, "UPDATE conversation SET compacted_count=?, updated_at=? WHERE id=?",
                 (int(count), now_iso(), cid))
        self._conn.commit()
        return self.get(cid)

    def fork(self, cid: str) -> dict | None:
        """分支：复制会话 + 消息到新会话（DSH 式 branch）。"""
        return self._fork_messages(cid)

    def fork_at(self, cid: str, mid: str, *, branch_id=None, native_branch=None, identity=None) -> dict | None:
        """从指定消息分叉：复制该消息（含）之前的消息到新会话（DSH 式 branch-from-message）。"""
        return self._fork_messages(cid, mid, branch_id=branch_id, native_branch=native_branch, identity=identity)

    def _fork_messages(self, cid, mid=None, *, branch_id=None, native_branch=None, identity=None):
        """Publish the product branch atomically, after its native seed is durable."""
        branch_id = branch_id or str(uuid.uuid4())
        now = now_iso()
        with _audit_transaction(self.db_path) as conn:
            conn.row_factory = sqlite3.Row
            conn.execute('BEGIN IMMEDIATE')
            src = conn.execute('SELECT * FROM conversation WHERE id=?', (cid,)).fetchone()
            if src is None or (identity is not None and (src['tenant'], src['owner_account_id']) != identity):
                return None
            messages = conn.execute('SELECT * FROM message WHERE conversation_id=? ORDER BY created_at,rowid', (cid,)).fetchall()
            if mid is not None:
                idx = next((i for i, m in enumerate(messages) if m['id'] == mid), None)
                if idx is None:
                    return None
                messages = messages[:idx + 1]
            conn.execute('INSERT INTO conversation (id,name,status,tenant,project,owner_account_id,professional_profile,project_purge_id,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?,?,?)',
                (branch_id, src['name'] + '（分支）', 'done', src['tenant'], src['project'],
                 src['owner_account_id'], src['professional_profile'], src['project_purge_id'], now, now))
            for m in messages:
                meta = {}
                if native_branch:
                    try:
                        original = json.loads(m['meta'] or '{}')
                    except (TypeError, ValueError):
                        original = {}
                    if isinstance(original, dict):
                        # File references remain subject to the existing owner checks;
                        # parent execution receipts and usage never become child runs.
                        if 'files' in original:
                            meta['files'] = original['files']
                        if original.get('_conversation_office') is True:
                            meta['_conversation_office'] = True
                        source = original.get('native_source') or original.get('branch_source')
                        if (m['role'] == 'assistant' and isinstance(source, dict)
                                and source.get('session_id') == native_branch['source_session_id']
                                and (source.get('completed') is True or source.get('inherited') is True)):
                            meta['branch_source'] = {'inherited': True, 'session_id': native_branch['session_id'],
                                'turn': source.get('turn'), 'event_range': source.get('event_range'),
                                'source_conversation_id': cid, 'source_message_id': m['id']}
                conn.execute('INSERT INTO message (id,conversation_id,role,content,created_at,meta) VALUES (?,?,?,?,?,?)',
                    (str(uuid.uuid4()), branch_id, m['role'], m['content'], m['created_at'], json.dumps(meta, ensure_ascii=False)))
        return self.get(branch_id)

    def archive(self, cid: str, archived: bool = True) -> dict | None:
        """归档 / 取消归档会话（原型左侧导航：会话可归档）。"""
        if self.get(cid) is None:
            return None
        _db_exec(self._conn, 
            "UPDATE conversation SET archived=?, updated_at=? WHERE id=?",
            (1 if archived else 0, now_iso(), cid),
        )
        self._conn.commit()
        return self.get(cid)

    def set_project(self, cid: str, project: str | None, *, tenant: str | None = None, owner_account_id: str | None = None) -> dict | None:
        """装入 / 移出项目（project=None 表示移出分组）。"""
        current = self.get(cid)
        if current is None:
            return None
        profile = current.get("professional_profile")
        if profile is not None and project != profile.get("platform_project_id"):
            return None
        sql = "UPDATE conversation SET project=?, project_purge_id=CASE WHEN ? IS NULL THEN project_purge_id ELSE NULL END, updated_at=? WHERE id=?"
        params = (project, project, now_iso(), cid)
        if owner_account_id is not None:
            sql += " AND tenant=? AND owner_account_id=?"
            params += (tenant, owner_account_id)
            if project is not None:
                sql += " AND EXISTS(SELECT 1 FROM project_account WHERE project_id=? AND tenant=? AND account_id=? AND deleted_at IS NULL AND purged_at IS NULL)"
                params += (project, tenant, owner_account_id)
        if not _db_exec(self._conn, sql, params).rowcount:
            return None
        self._conn.commit()
        return self.get(cid)

    def set_professional_profile_context(self, cid: str, expected_profile: dict, *,
                                         work_id=_PROFILE_UNSET,
                                         config_revision=_PROFILE_UNSET,
                                         allowed_tools=_PROFILE_UNSET,
                                         tenant: str | None = None,
                                         owner_account_id: str | None = None) -> dict | None:
        """CAS-update observed context; explicit tool adoption also requires ownership."""
        sql = "SELECT professional_profile FROM conversation WHERE id=?"
        params = (cid,)
        if allowed_tools is not _PROFILE_UNSET:
            if not tenant or not owner_account_id:
                return None
            sql += " AND tenant=? AND owner_account_id=?"
            params += (tenant, owner_account_id)
        row = _db_fetchone(self._conn, sql, params)
        if row is None or not row[0]:
            return None
        try:
            from ..dialogue_profiles import validate_binding
            current = validate_binding(json.loads(row[0]))
            expected = validate_binding(expected_profile)
        except (ValueError, TypeError):
            return None
        if current != expected:
            return None
        updated = dict(current)
        if work_id is not _PROFILE_UNSET:
            if work_id is not None and (not isinstance(work_id, str) or not work_id or len(work_id) > 256):
                return None
            updated["work_id"] = work_id
        if config_revision is not _PROFILE_UNSET:
            updated["config_revision"] = config_revision
            try:
                validate_binding(updated)
            except ValueError:
                return None
        if allowed_tools is not _PROFILE_UNSET:
            updated["allowed_tools"] = allowed_tools
            try:
                validate_binding(updated)
            except ValueError:
                return None
        profile_json = json.dumps(updated, ensure_ascii=False, sort_keys=True)
        sql = "UPDATE conversation SET professional_profile=?, updated_at=? WHERE id=? AND professional_profile=?"
        params = (profile_json, now_iso(), cid, row[0])
        if allowed_tools is not _PROFILE_UNSET:
            sql += " AND tenant=? AND owner_account_id=?"
            params += (tenant, owner_account_id)
        changed = _db_exec(self._conn, sql, params)
        self._conn.commit()
        return self.get(cid) if changed.rowcount == 1 else None

    def _copy_project_purge_marker(self, source_id: str, branch_id: str) -> None:
        """Carry a server-observed purge unlink into a professional branch."""
        source = _db_fetchone(self._conn,
            "SELECT project_purge_id, professional_profile FROM conversation WHERE id=?", (source_id,))
        if source is None or not source["project_purge_id"] or not source["professional_profile"]:
            return
        try:
            profile = json.loads(source["professional_profile"])
        except (TypeError, ValueError):
            return
        if not isinstance(profile, dict) or profile.get("platform_project_id") != source["project_purge_id"]:
            return
        _db_exec(self._conn,
            "UPDATE conversation SET project_purge_id=? WHERE id=? AND project IS NULL "
            "AND COALESCE(professional_profile,'')!='' AND COALESCE(project_purge_id,'')=''",
            (source["project_purge_id"], branch_id))
        self._conn.commit()

    def set_model(self, cid: str, model: str | None) -> dict | None:
        """会话级模型切换（DSH 式 model selection）。model=None 表示用默认模型。"""
        if self.get(cid) is None:
            return None
        _db_exec(self._conn, 
            "UPDATE conversation SET model=?, updated_at=? WHERE id=?",
            (model, now_iso(), cid),
        )
        self._conn.commit()
        return self.get(cid)

    # ---------- 项目（工作区文件夹） ----------

    def create_project(self, name: str, description: str = "", tenant: str = "default", folder_id: str = "", owner_account_id: str = "") -> dict:
        if owner_account_id:
            return self.personal_projects.create(name, description, tenant, folder_id, owner_account_id)
        pid = str(uuid.uuid4())
        now = now_iso()
        _db_exec(self._conn, 
            "INSERT INTO project (id, name, description, tenant, folder_id, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            (pid, name, description, tenant, folder_id, now),
        )
        _db_exec(self._conn, "INSERT OR IGNORE INTO project_legacy_source VALUES(?,?)", (pid, tenant))
        self._conn.commit()
        self.personal_projects.adopt_legacy()
        return {"id": pid, "name": name, "description": description, "tenant": tenant, "folder_id": folder_id, "created_at": now}

    def ensure_professional_project(self, tenant: str, account_id: str, provider: str,
                                    profile_id: str, *, project_id: str | None = None,
                                    create_project=None, cleanup_project=None,
                                    label: str = "", marker: str = "") -> dict:
        """Owner-scoped navigation only; never a project/file permission grant.

        FileStore owns a separate connection, so hold an advisory lock rather
        than a DB transaction while invoking the existing project creation chain.
        The process lock also serializes use of this SQLite connection.
        """
        import fcntl
        if not all(isinstance(value, str) and value for value in (tenant, account_id, provider, profile_id)):
            raise ValueError("professional_project_identity_missing")
        scope = (tenant, account_id, provider, profile_id)
        with _DB_LOCK, open(str(self.db_path) + ".professional-project.lock", "a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            default = self._conn.execute(
                "SELECT project_id FROM professional_project_navigation WHERE tenant=? AND account_id=? "
                "AND provider=? AND profile_id=? AND is_default=1", scope).fetchone()
            existing = self.get_project(default[0], tenant=tenant, owner_account_id=account_id) if default else None
            if existing is not None and existing.get("tenant") != tenant:
                existing = None
            if default and existing is None:
                self._conn.execute(
                    "DELETE FROM professional_project_navigation WHERE tenant=? AND account_id=? "
                    "AND provider=? AND profile_id=? AND project_id=?", (*scope, default[0]))
            created = False
            if project_id is not None:
                project = self.get_project(project_id, tenant=tenant, owner_account_id=account_id)
                if project is None or project.get("tenant") != tenant:
                    raise ValueError("professional_project_not_found")
            elif existing is not None:
                project = existing
            else:
                if not callable(create_project):
                    raise ValueError("professional_project_creation_unavailable")
                project = create_project()
                created = True
            try:
                if not isinstance(project, dict) or project.get("tenant") != tenant or not self.get_project(project.get("id"), tenant=tenant, owner_account_id=account_id):
                    raise ValueError("professional_project_not_found")
                self._conn.execute(
                    "INSERT INTO professional_project_navigation "
                    "(tenant, account_id, provider, profile_id, project_id, label, marker, is_default) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT "
                    "(tenant, account_id, provider, profile_id, project_id) DO UPDATE SET label=excluded.label, marker=excluded.marker, "
                    "is_default=MAX(professional_project_navigation.is_default, excluded.is_default)",
                    (*scope, project["id"], label, marker, int(existing is None)))
            except Exception:
                if created and callable(cleanup_project):
                    cleanup_project(project)
                raise
            return project

    def professional_project_markers(self, tenant: str, account_id: str) -> dict[str, list[dict]]:
        rows = _db_fetchall(self._conn,
            "SELECT n.* FROM professional_project_navigation n JOIN project_account p ON p.project_id=n.project_id AND p.account_id=n.account_id AND p.tenant=n.tenant "
            "WHERE n.tenant=? AND n.account_id=? AND p.tenant=? AND p.deleted_at IS NULL AND p.purged_at IS NULL "
            "ORDER BY n.provider, n.profile_id", (tenant, account_id, tenant))
        result = {}
        for row in rows:
            result.setdefault(row["project_id"], []).append({
                "profile_id": row["profile_id"], "provider": row["provider"],
                "label": row["label"], "marker": row["marker"], "is_default": bool(row["is_default"]),
            })
        return result

    def list_projects(self, tenant: str = "default", include_deleted: bool = False, owner_account_id: str | None = None) -> list[dict]:
        if owner_account_id is not None:
            return self.personal_projects.list(tenant, owner_account_id, include_deleted)
        """Phase 5：默认过滤已软删除项目；include_deleted=True 时仅返回已删除但未过期的。"""
        if include_deleted:
            rows = _db_fetchall(self._conn, "SELECT * FROM project WHERE tenant=? AND deleted_at IS NOT NULL ORDER BY deleted_at DESC", (tenant,))
        else:
            rows = _db_fetchall(self._conn, "SELECT * FROM project WHERE tenant=? AND deleted_at IS NULL ORDER BY created_at", (tenant,))
        return [dict(r) for r in rows]

    def get_project(self, pid: str, include_deleted: bool = False, *, tenant: str | None = None, owner_account_id: str | None = None) -> dict | None:
        if tenant is not None or owner_account_id is not None:
            return self.personal_projects.get(pid, tenant, owner_account_id, include_deleted)
        """Phase 5：默认过滤已软删除项目。"""
        if include_deleted:
            r = _db_fetchone(self._conn, "SELECT * FROM project WHERE id=?", (pid,))
        else:
            r = _db_fetchone(self._conn, "SELECT * FROM project WHERE id=? AND deleted_at IS NULL", (pid,))
        return dict(r) if r else None

    def rename_project(self, pid: str, name: str, tenant: str = "default", owner_account_id: str | None = None) -> dict | None:
        if owner_account_id is not None:
            return self.personal_projects.rename(pid, name, tenant, owner_account_id)
        if _db_fetchone(self._conn, "SELECT id FROM project WHERE id=? AND tenant=? AND deleted_at IS NULL", (pid, tenant)) is None:
            return None
        _db_exec(self._conn, "UPDATE project SET name=? WHERE id=?", (name, pid))
        self._conn.commit()
        r = _db_fetchone(self._conn, "SELECT * FROM project WHERE id=?", (pid,))
        return dict(r)

    def delete_project(self, pid: str, tenant: str = "default", owner_account_id: str | None = None) -> bool:
        if owner_account_id is not None:
            return self.personal_projects.remove(pid, tenant, owner_account_id, False)["status"] == "deleted"
        """Phase 5：软删除项目（设 deleted_at，30天后由 cleanup_expired_projects 物理清理）。"""
        row = _db_fetchone(self._conn, "SELECT id FROM project WHERE id=? AND tenant=? AND deleted_at IS NULL", (pid, tenant))
        if row is None:
            return False
        # Professional bindings are immutable; preserve their project reference.
        _db_exec(self._conn, "UPDATE conversation SET project=NULL WHERE project=? AND COALESCE(professional_profile,'')=''", (pid,))
        _db_exec(self._conn, "UPDATE project SET deleted_at=? WHERE id=?", (now_iso(), pid))
        self._conn.commit()
        return True

    def delete_project_checked(self, pid: str, tenant: str, owner_account_id: str) -> dict:
        """Public soft deletion; legacy delete_project remains for trusted rollback."""
        if not isinstance(owner_account_id, str) or not owner_account_id:
            return {"status": "forbidden_conversation", "moved_conversations": 0}
        return self._remove_project(pid, tenant, owner_account_id, permanent=False)

    def purge_project(self, pid: str, tenant: str = "default", owner_account_id: str | None = None) -> dict:
        return self._remove_project(pid, tenant, owner_account_id, permanent=True)

    def _remove_project(self, pid: str, tenant: str, owner_account_id: str | None, *, permanent: bool) -> dict:
        """Atomically check, unlink conversations and remove or soft-delete a project.

        This transaction uses its own SQLite connection: regular ConversationStore
        methods commit on ``self._conn`` and must not be able to commit or roll back
        the purge between its in-flight check and project deletion.
        """
        if owner_account_id is not None:
            return self.personal_projects.remove(pid, tenant, owner_account_id, permanent)
        transaction = sqlite3.connect(str(self.db_path), isolation_level=None)
        transaction.row_factory = sqlite3.Row
        previous_transaction_id = getattr(_DB_LOCAL, "private_transaction_id", None)
        _DB_LOCAL.private_transaction_id = id(transaction)
        try:
            _db_exec(transaction, "BEGIN IMMEDIATE")
            if permanent and owner_account_id is not None:
                receipt = _db_fetchone(transaction,
                    "SELECT moved_conversations FROM project_purge_receipt WHERE project_id=? AND tenant=? AND account_id=?",
                    (pid, tenant, owner_account_id))
                if receipt is not None:
                    transaction.commit()
                    return {"status": "purged", "moved_conversations": int(receipt[0] or 0), "duplicate": True}
            row = _db_fetchone(transaction,
                "SELECT id FROM project WHERE id=? AND tenant=?" + ("" if permanent else " AND deleted_at IS NULL"), (pid, tenant))
            if row is None:
                transaction.rollback()
                return {"status": "not_found", "moved_conversations": 0}
            if owner_account_id is not None:
                foreign = _db_fetchone(transaction,
                    "SELECT 1 FROM conversation WHERE tenant=? AND project=? "
                    "AND COALESCE(owner_account_id,'') NOT IN ('',?) LIMIT 1",
                    (tenant, pid, owner_account_id))
                if foreign is not None:
                    transaction.rollback()
                    return {"status": "forbidden_conversation", "moved_conversations": 0}
            in_flight = _db_fetchone(transaction,
                "SELECT COUNT(*) FROM conversation WHERE tenant=? AND project=? AND status='thinking'",
                (tenant, pid))[0]
            if _db_fetchone(transaction,
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='conversation_run'"):
                in_flight += _db_fetchone(transaction,
                    "SELECT COUNT(*) FROM conversation_run r JOIN conversation c ON c.id=r.conversation_id "
                    "WHERE c.tenant=? AND c.project=? AND r.status='running'", (tenant, pid))[0]
            if _db_fetchone(transaction,
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='conversation_turn'"):
                in_flight += _db_fetchone(transaction,
                    "SELECT COUNT(*) FROM conversation_turn t JOIN conversation c ON c.id=t.conversation_id "
                    "WHERE c.tenant=? AND c.project=?", (tenant, pid))[0]
            if in_flight:
                transaction.rollback()
                return {"status": "in_flight", "moved_conversations": 0}
            if permanent:
                moved = _db_exec(transaction,
                    "UPDATE conversation SET project=NULL, project_purge_id=? WHERE tenant=? AND project=?",
                    (pid, tenant, pid)).rowcount
                _db_exec(transaction, "DELETE FROM project WHERE id=? AND tenant=?", (pid, tenant))
            else:
                # Keep the existing professional binding and restore window.
                moved = _db_exec(transaction,
                    "UPDATE conversation SET project=NULL WHERE tenant=? AND project=? "
                    "AND COALESCE(professional_profile,'')=''", (tenant, pid)).rowcount
                _db_exec(transaction, "UPDATE project SET deleted_at=? WHERE id=? AND tenant=?",
                         (now_iso(), pid, tenant))
            if permanent and owner_account_id is not None:
                _db_exec(transaction,
                    "INSERT INTO project_purge_receipt(project_id,tenant,account_id,moved_conversations,purged_at) VALUES(?,?,?,?,?)",
                    (pid, tenant, owner_account_id, int(moved or 0), now_iso()))
            transaction.commit()
            return {"status": "purged" if permanent else "deleted", "moved_conversations": int(moved or 0), "duplicate": False}
        except Exception:
            if transaction.in_transaction:
                transaction.rollback()
            raise
        finally:
            _DB_LOCAL.private_transaction_id = previous_transaction_id
            transaction.close()

    def is_unfiled_due_to_project_purge(self, cid: str, *, project_id: str,
                                        tenant: str, owner_account_id: str) -> bool:
        """Check the server-written purge marker for a trusted conversation binding."""
        row = _db_fetchone(self._conn,
            "SELECT 1 FROM conversation WHERE id=? AND tenant=? "
            "AND (COALESCE(owner_account_id,'')='' OR owner_account_id=?) "
            "AND project IS NULL AND project_purge_id=? LIMIT 1",
            (cid, tenant, owner_account_id, project_id))
        return row is not None

    def cleanup_expired_projects(self, days: int = 30) -> int:
        """Expire only personal records; preserve unknown legacy sources."""
        return self.personal_projects.expire(days)

    def cleanup_expired_projects_full(self, memory_store, days: int = 30) -> int:
        """No tenant-wide memory deletion: stable legacy IDs can belong to A/B."""
        return self.personal_projects.expire(days)

    # ---------- 上下文洞察 / 会话级成本（DSH 式 context / cost-meter） ----------

    @staticmethod
    def _est_tokens(text: str) -> int:
        """中英混合 token 估算：中文 1 字符≈1 token，其余 4 字符≈1 token。"""
        cn = sum(1 for ch in text if "\u4e00" <= ch <= "\u9fff")
        other = len(text) - cn
        return cn + max(1, other // 4)

    def insight(self, cid: str) -> dict | None:
        """会话上下文洞察：消息统计 + token 窗口占用 + 估算成本。"""
        conv = self.get(cid)
        if conv is None:
            return None
        msgs = self.messages(cid)
        est_tokens = sum(self._est_tokens(m["content"]) for m in msgs)
        context_window = 128_000  # 上下文窗口（token）
        price_per_m = 5.0        # 单价（元 / 百万 token，MVP 统一估算）
        return {
            "id": cid,
            "message_count": len(msgs),
            "user_msgs": sum(1 for m in msgs if m["role"] == "user"),
            "assistant_msgs": sum(1 for m in msgs if m["role"] == "assistant"),
            "est_tokens": est_tokens,
            "context_window": context_window,
            "usage_pct": round(est_tokens / context_window * 100, 2),
            "est_cost": round(est_tokens / 1_000_000 * price_per_m, 4),
            "currency": "CNY",
        }

