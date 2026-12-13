"""`CapabilityStore`：从 store.py 拆分（2026-11-11），行为未变。"""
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
    Capability,
    CapabilityInstance,
    CapabilitySpec,
    CapabilityVersion,
    DB_PATH,
    FORMAL,
    PENDING,
    RunRecord,
    _asset_transition_audited,
    _db_exec,
    _db_fetchall,
    _derive_status,
    _today_bj,
    now_iso,
)

from ..file_lifecycle import FileLifecycle  # noqa: F401 基类

class CapabilityStore:
    def __init__(self, db_path: Path | str = DB_PATH):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False, isolation_level=None)
        self._conn.row_factory = sqlite3.Row
        self._lock = threading.RLock()  # 线程池并发访问同一连接时串行化，防 InterfaceError
        self._init()

    def _init(self) -> None:
        cur = self._conn.cursor()
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS capability (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                category TEXT NOT NULL DEFAULT '未分类',
                sort_order INTEGER NOT NULL DEFAULT 0,
                mount TEXT NOT NULL DEFAULT 'chat',
                created_at TEXT NOT NULL
            )
            """
        )
        try:
            cur.execute("ALTER TABLE capability ADD COLUMN category TEXT NOT NULL DEFAULT '未分类'")
        except Exception:
            pass
        try:
            cur.execute("ALTER TABLE capability ADD COLUMN mount TEXT NOT NULL DEFAULT 'chat'")
        except Exception:
            pass
        try:
            cur.execute("ALTER TABLE capability ADD COLUMN sort_order INTEGER NOT NULL DEFAULT 0")
        except Exception:
            pass
        try:
            cur.execute("ALTER TABLE capability ADD COLUMN archived INTEGER NOT NULL DEFAULT 0")
        except Exception:
            pass
        try:
            cur.execute("ALTER TABLE capability ADD COLUMN expires_at TEXT")
        except Exception:
            pass
        try:
            cur.execute("ALTER TABLE capability ADD COLUMN tags TEXT NOT NULL DEFAULT '[]'")
        except Exception:
            pass
        try:
            cur.execute("ALTER TABLE capability ADD COLUMN icon TEXT NOT NULL DEFAULT 'box'")
        except Exception:
            pass
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS capability_version (
                id TEXT PRIMARY KEY,
                capability_id TEXT NOT NULL,
                version_no INTEGER NOT NULL,
                minor_no INTEGER NOT NULL DEFAULT 0,
                spec TEXT NOT NULL,
                status TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
            """
        )
        try:
            cur.execute("ALTER TABLE capability_version ADD COLUMN minor_no INTEGER NOT NULL DEFAULT 0")
        except Exception:
            pass
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS run_record (
                id TEXT PRIMARY KEY,
                capability_id TEXT NOT NULL,
                version_no INTEGER NOT NULL,
                input TEXT NOT NULL,
                output TEXT NOT NULL,
                created_at TEXT NOT NULL,
                tenant TEXT NOT NULL DEFAULT 'default',
                owner_account_id TEXT
            )
            """
        )
        try:
            cur.execute("ALTER TABLE run_record ADD COLUMN tenant TEXT NOT NULL DEFAULT 'default'")
        except Exception:
            pass
        if 'owner_account_id' not in {row['name'] for row in cur.execute('PRAGMA table_info(run_record)')}:
            try:
                cur.execute('ALTER TABLE run_record ADD COLUMN owner_account_id TEXT')
            except sqlite3.OperationalError:
                # Another process may have completed the same additive migration.
                if 'owner_account_id' not in {row['name'] for row in cur.execute('PRAGMA table_info(run_record)')}:
                    raise
        cur.execute('CREATE INDEX IF NOT EXISTS run_record_tenant_time ON run_record (tenant, created_at)')
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS capability_category (
                name TEXT PRIMARY KEY,
                sort_order INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL
            )
            """
        )
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS capability_instance (
                id TEXT PRIMARY KEY,
                capability_id TEXT NOT NULL,
                tenant_id TEXT NOT NULL,
                base_version_no INTEGER NOT NULL,
                local_spec TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
        self._conn.commit()
        self._seed_categories()

    def _seed_categories(self) -> None:
        """种子分类：仅在 capability_category 表为空（首次运行）时插入默认分类并一次性归类。

        R13 修复：此前每次启动都 INSERT OR IGNORE「通用能力/岗位专业能力」，导致用户删除的分类
        重启后复活、能力被强制归类。改为仅首次 seed，此后分类完全由用户管理（删除/改名/排序不被覆盖）。
        """
        count = _db_exec(self._conn, "SELECT COUNT(*) AS c FROM capability_category").fetchone()["c"]
        if count > 0:
            return  # 已有分类（含用户自定义），不再 seed，避免删除复活
        for name, order in (("通用能力", 0), ("岗位专业能力", 1)):
            _db_exec(self._conn, 
                "INSERT OR IGNORE INTO capability_category (name, sort_order, created_at) VALUES (?, ?, ?)",
                (name, order, now_iso()),
            )
        general = {"公文写作", "头脑风暴", "知识问答", "报表生成", "数据分析"}
        for r in _db_exec(self._conn, "SELECT id, name FROM capability WHERE category='未分类'").fetchall():
            if r["name"] in general:
                _db_exec(self._conn, "UPDATE capability SET category='通用能力' WHERE id=?", (r["id"],))
        self._conn.commit()

    # ---------- 内部 ----------

    def _row_to_version(self, row: sqlite3.Row) -> CapabilityVersion:
        return CapabilityVersion(
            version_no=row["version_no"],
            minor_no=row["minor_no"] if "minor_no" in row.keys() else 0,
            spec=CapabilitySpec(**json.loads(row["spec"])),
            status=row["status"],
            created_at=row["created_at"],
        )

    def _versions_of(self, cap_id: str) -> list[CapabilityVersion]:
        rows = _db_exec(self._conn, 
            "SELECT * FROM capability_version WHERE capability_id=? ORDER BY version_no, minor_no",
            (cap_id,),
        ).fetchall()
        return [self._row_to_version(r) for r in rows]

    def _next_formal_no(self, cap_id: str) -> int:
        row = _db_exec(self._conn, 
            "SELECT MAX(version_no) AS m FROM capability_version WHERE capability_id=? AND status=?",
            (cap_id, FORMAL),
        ).fetchone()
        return (row["m"] or 0) + 1

    def _next_minor_no(self, cap_id: str, major: int) -> int:
        row = _db_exec(self._conn, 
            "SELECT MAX(minor_no) AS m FROM capability_version WHERE capability_id=? AND status=? AND version_no=?",
            (cap_id, FORMAL, major),
        ).fetchone()
        return (row["m"] or 0) + 1

    # ---------- 查询 ----------

    def ensure_tool_capability(self, name: str, category: str = "工具") -> Capability:
        """工具型能力（决定账 #29）：按名幂等注册为能力（不带 LLM 版本，纯工具入口，如异地就医/自动化任务）。"""
        with self._lock:
            row = _db_exec(self._conn, "SELECT * FROM capability WHERE name=?", (name,)).fetchone()
            if row:
                if row["category"] in (None, "", "未分类"):
                    _db_exec(self._conn, "UPDATE capability SET category=? WHERE id=?", (category, row["id"]))
                    self._conn.commit()
                return self.get(row["id"])  # type: ignore[return-value]
            cap_id = str(uuid.uuid4())
            _db_exec(self._conn,
                "INSERT INTO capability (id, name, category, created_at) VALUES (?, ?, ?, ?)",
                (cap_id, name, category, now_iso()))
            self._conn.commit()
            return self.get(cap_id)  # type: ignore[return-value]

    def get(self, cap_id: str) -> Capability | None:
        with self._lock:
            row = _db_exec(self._conn, 
                "SELECT * FROM capability WHERE id=?", (cap_id,)
            ).fetchone()
            if not row:
                return None
            versions = self._versions_of(cap_id)
            formal = [v for v in versions if v.status == FORMAL]
            active_major = max((v.version_no for v in formal), default=0)
            active_minor = max(
                (v.minor_no for v in formal if v.version_no == active_major), default=0
            ) if active_major else 0
            _archived = bool(row["archived"]) if "archived" in row.keys() else False
            _mount = row["mount"] if "mount" in row.keys() else "chat"
            _expires = row["expires_at"] if "expires_at" in row.keys() else None
            _status, _reason = _derive_status(_archived, _mount, _expires)
            _tags = []
            if "tags" in row.keys() and row["tags"]:
                try:
                    _tags = json.loads(row["tags"])
                except Exception:
                    _tags = []
            return Capability(
                id=row["id"],
                name=row["name"],
                active_version_no=active_major,
                active_minor_no=active_minor,
                category=row["category"] if "category" in row.keys() else "未分类",
                sort_order=row["sort_order"] if "sort_order" in row.keys() else 0,
                tags=_tags if isinstance(_tags, list) else [],
                icon=row["icon"] if "icon" in row.keys() and row["icon"] else "box",
                archived=_archived,
                mount=_mount,
                expires_at=_expires,
                status=_status,
                offline_reason=_reason,
                versions=versions,
            )

    def set_category(self, cap_id: str, category: str) -> Capability | None:
        """能力分类（后台能力治理维护）。"""
        if self.get(cap_id) is None:
            return None
        _db_exec(self._conn, "UPDATE capability SET category=? WHERE id=?", (category or "未分类", cap_id))
        self._conn.commit()
        return self.get(cap_id)

    def set_tags(self, cap_id: str, tags: list[str]) -> Capability | None:
        """能力标签（≤3，决定账 #41）。"""
        if self.get(cap_id) is None:
            return None
        tags = [t.strip() for t in (tags or []) if isinstance(t, str) and t.strip()][:3]
        _db_exec(self._conn, "UPDATE capability SET tags=? WHERE id=?", (json.dumps(tags, ensure_ascii=False), cap_id))
        self._conn.commit()
        return self.get(cap_id)

    def set_icon(self, cap_id: str, icon: str) -> Capability | None:
        """能力图标（换图标，决定账 #41）。"""
        if self.get(cap_id) is None:
            return None
        _db_exec(self._conn, "UPDATE capability SET icon=? WHERE id=?", (icon or "box", cap_id))
        self._conn.commit()
        return self.get(cap_id)

    def set_sort_order(self, cap_id: str, order: int) -> None:
        """能力拖拽排序（决定账 #41：治理页卡片拖拽）。"""
        _db_exec(self._conn, "UPDATE capability SET sort_order=? WHERE id=?", (order, cap_id))
        self._conn.commit()

    def rename_capability(self, cap_id: str, name: str) -> Capability | None:
        """能力改名（⋯ 菜单）。name 为空返回 None。"""
        if self.get(cap_id) is None or not (name or "").strip():
            return None
        _db_exec(self._conn, "UPDATE capability SET name=? WHERE id=?", (name.strip(), cap_id))
        self._conn.commit()
        return self.get(cap_id)

    def archive_capability(self, cap_id: str, archived: bool = True) -> Capability | None:
        """归档 / 恢复能力（⋯ 菜单）。归档 = 从正式列表隐藏，能力定义保留可恢复。"""
        if self.get(cap_id) is None:
            return None
        _db_exec(self._conn, "UPDATE capability SET archived=? WHERE id=?", (1 if archived else 0, cap_id))
        self._conn.commit()
        return self.get(cap_id)

    def set_mount(self, cap_id: str, mount: str) -> Capability | None:
        """设置能力挂载方式（none/task/chat/both）。非法值回退 chat。"""
        if self.get(cap_id) is None:
            return None
        mount = mount if mount in ("none", "task", "chat", "both") else "chat"
        _db_exec(self._conn, "UPDATE capability SET mount=? WHERE id=?", (mount, cap_id))
        self._conn.commit()
        return self.get(cap_id)

    def set_expiry(self, cap_id: str, expires_at: str | None) -> Capability | None:
        """设置/清除能力有效期。expires_at 为空或 None = 永久有效；否则取日期部分存 YYYY-MM-DD。

        到期后 list_all 默认（前台/对话面）自动卸载，数据保留、可续期（重新设更晚日期即恢复）。
        """
        if self.get(cap_id) is None:
            return None
        val = (str(expires_at).strip()[:10] or None) if expires_at else None
        _db_exec(self._conn, "UPDATE capability SET expires_at=? WHERE id=?", (val, cap_id))
        self._conn.commit()
        return self.get(cap_id)

    def set_status(self, cap_id: str, status: str) -> Capability | None:
        """上架/下架（决定账 #58 拆耦）：只切换 archived 标志，不覆盖 mount/expires。"""
        if self.get(cap_id) is None:
            return None
        if status == "offline":
            _db_exec(self._conn, "UPDATE capability SET archived=1 WHERE id=?", (cap_id,))
        elif status == "active":
            _db_exec(self._conn, "UPDATE capability SET archived=0 WHERE id=?", (cap_id,))
        elif status == "suspended":
            _db_exec(self._conn, "UPDATE capability SET asset_status='suspended' WHERE id=?", (cap_id,))
        else:
            return self.get(cap_id)
        self._conn.commit()
        return self.get(cap_id)

    # ---------- 能力分类（可维护 + 排序） ----------
    def list_categories(self) -> list[dict]:
        rows = _db_exec(self._conn, "SELECT * FROM capability_category ORDER BY sort_order, created_at").fetchall()
        return [dict(r) for r in rows]

    def create_category(self, name: str) -> dict | None:
        name = (name or "").strip()
        if not name:
            return None
        order = _db_exec(self._conn, "SELECT COALESCE(MAX(sort_order), 0) + 1 AS m FROM capability_category").fetchone()["m"]
        _db_exec(self._conn, "INSERT OR IGNORE INTO capability_category (name, sort_order, created_at) VALUES (?, ?, ?)", (name, order, now_iso()))
        self._conn.commit()
        return self._category(name)

    def rename_category(self, old: str, new: str) -> dict | None:
        new = (new or "").strip()
        if not new or _db_exec(self._conn, "SELECT name FROM capability_category WHERE name=?", (old,)).fetchone() is None:
            return None
        _db_exec(self._conn, "UPDATE capability_category SET name=? WHERE name=?", (new, old))
        _db_exec(self._conn, "UPDATE capability SET category=? WHERE category=?", (new, old))
        self._conn.commit()
        return self._category(new)

    def delete_category(self, name: str) -> bool:
        if _db_exec(self._conn, "SELECT name FROM capability_category WHERE name=?", (name,)).fetchone() is None:
            return False
        _db_exec(self._conn, "DELETE FROM capability_category WHERE name=?", (name,))
        _db_exec(self._conn, "UPDATE capability SET category='未分类' WHERE category=?", (name,))
        self._conn.commit()
        return True

    def reorder_categories(self, names: list[str]) -> list[dict]:
        for i, name in enumerate(names):
            _db_exec(self._conn, "UPDATE capability_category SET sort_order=? WHERE name=?", (i, name))
        self._conn.commit()
        return self.list_categories()

    def _category(self, name: str) -> dict | None:
        r = _db_exec(self._conn, "SELECT * FROM capability_category WHERE name=?", (name,)).fetchone()
        return dict(r) if r else None

    def list_all(self, include_archived: bool = False) -> list[Capability]:
        with self._lock:
            if include_archived:
                where, params = "", ()
            else:
                # 默认前台/对话面：只返回「上架」能力（非归档、未到期、非不挂载）——决定账 #22 单一 status 的底层等价
                where = ("WHERE COALESCE(c.archived, 0) = 0 "
                         "AND (c.expires_at IS NULL OR substr(c.expires_at, 1, 10) >= ?) "
                         "AND COALESCE(c.mount, 'chat') != 'none' ")
                params = (_today_bj(),)
            rows = _db_exec(self._conn, 
                "SELECT c.id FROM capability c "
                "LEFT JOIN capability_category cc ON cc.name = c.category "
                f"{where}"
                "ORDER BY COALESCE(cc.sort_order, 999), c.sort_order, c.created_at DESC",
                params,
            ).fetchall()
            out = []
            for r in rows:
                c = self.get(r["id"])
                if c:
                    out.append(c)
            return out

    def reorder_capabilities(self, ids: list[str]) -> list[Capability]:
        """拖拽排序：按给定顺序重排能力（sort_order = 序号）。"""
        for i, cid in enumerate(ids):
            _db_exec(self._conn, "UPDATE capability SET sort_order=? WHERE id=?", (i, cid))
        self._conn.commit()
        return self.list_all()

    def stats(self, cap_id: str) -> dict:
        with self._lock:
            row = _db_exec(self._conn, 
                "SELECT COUNT(*) AS runs, MAX(created_at) AS last_run_at FROM run_record WHERE capability_id=?",
                (cap_id,),
            ).fetchone()
            return {"runs": row["runs"] or 0, "last_run_at": row["last_run_at"]}

    # ---------- 写入 ----------

    def define(self, spec: CapabilitySpec, status: str = PENDING) -> Capability:
        """MVP #1：一项业务能力可以被正式定义。默认落「待发布」。"""
        cap_id = str(uuid.uuid4())
        name = spec.goal.strip()[:24] or "未命名能力"
        now = now_iso()
        _db_exec(self._conn, 
            "INSERT INTO capability (id, name, created_at) VALUES (?, ?, ?)",
            (cap_id, name, now),
        )
        self._add_version(cap_id, spec, status)
        self._conn.commit()
        return self.get(cap_id)  # type: ignore[return-value]

    def _add_version(
        self, cap_id: str, spec: CapabilitySpec, status: str, version_no: int = 0, minor_no: int = 0
    ) -> None:
        _db_exec(self._conn, 
            """
            INSERT INTO capability_version (id, capability_id, version_no, minor_no, spec, status, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                str(uuid.uuid4()),
                cap_id,
                version_no,
                minor_no,
                spec.model_dump_json(),
                status,
                now_iso(),
            ),
        )

    def rename_resource_refs(self, old_name: str, new_name: str) -> int:
        """资源改名后，同步更新所有能力版本里引用旧名的 ref.target（决定账 #26）。

        只改引用同一资源名（target 相等）的 ref，不动其它字段；返回改动的版本条数。
        """
        with self._lock:
            rows = self._conn.execute("SELECT id, spec FROM capability_version").fetchall()
            n = 0
            for r in rows:
                try:
                    spec = json.loads(r["spec"])
                except Exception:
                    continue
                changed = False
                for ref in (spec.get("refs") or []):
                    if isinstance(ref, dict) and ref.get("kind", "resource") == "resource" and ref.get("target") == old_name:
                        ref["target"] = new_name
                        changed = True
                if changed:
                    self._conn.execute(
                        "UPDATE capability_version SET spec=? WHERE id=?",
                        (json.dumps(spec, ensure_ascii=False), r["id"]),
                    )
                    n += 1
            return n

    def update(self, cap_id: str, spec: CapabilitySpec, status: str = PENDING) -> Capability | None:
        """MVP #5/#6：通过改动进入待发布版本。若已有待发布版本则就地修订，否则新建。

        「只有发布了才动版本号」：待发布版本不预占版本号（version_no=0），发布时才定主.次。
        """
        if self.get(cap_id) is None:
            return None
        cur = self._conn.cursor()
        pending = cur.execute(
            "SELECT id FROM capability_version WHERE capability_id=? AND status=?",
            (cap_id, PENDING),
        ).fetchone()
        if pending:
            cur.execute(
                "UPDATE capability_version SET spec=?, created_at=? WHERE id=?",
                (spec.model_dump_json(), now_iso(), pending["id"]),
            )
        else:
            self._add_version(cap_id, spec, status)
        self._conn.commit()
        return self.get(cap_id)

    def publish(self, cap_id: str, major: bool = False) -> Capability | None:
        """Existing trusted internal API; audited HTTP uses publish_audited."""
        with self._lock:
            result = self._publish_transition(cap_id, major=major)
            self._conn.commit()
            return result

    def publish_audited(self, cap_id: str, major: bool = False, *, actor, resolve_account, expected) -> dict:
        return _asset_transition_audited(self, cap_id, 'publish', actor=actor,
            resolve_account=resolve_account, expected=expected, kind='capability', major=major)

    def _publish_transition(self, cap_id: str, major: bool = False) -> Capability | None:
        """MVP #7：人工确认后新版本生效（待发布 → 正式）。

        「只有发布了才动版本号」：小步发布（major=False）→ 次版本 +1（v1.0→v1.1）；
        重大发布（major=True）→ 主版本 +1、次版本归 0（v1.1→v2.0）。首个正式版本恒为 v1.0。
        """
        cap = self.get(cap_id)
        if cap is None:
            return None
        cur = self._conn.cursor()
        pending = cur.execute(
            "SELECT id FROM capability_version WHERE capability_id=? AND status=?",
            (cap_id, PENDING),
        ).fetchone()
        if not pending:
            return self.get(cap_id)  # 无待发布，视为幂等
        if cap.active_version_no == 0:
            version_no, minor_no = 1, 0  # 首个正式版本 v1.0
        elif major:
            version_no, minor_no = self._next_formal_no(cap_id), 0
        else:
            version_no = cap.active_version_no
            minor_no = self._next_minor_no(cap_id, version_no)
        cur.execute(
            "UPDATE capability_version SET status=?, version_no=?, minor_no=?, created_at=? WHERE id=?",
            (FORMAL, version_no, minor_no, now_iso(), pending["id"]),
        )
        return self.get(cap_id)

    def rollback(self, cap_id: str) -> Capability | None:
        """Existing trusted internal API; audited HTTP uses rollback_audited."""
        with self._lock:
            result = self._rollback_transition(cap_id)
            self._conn.commit()
            return result

    def rollback_audited(self, cap_id: str, *, actor, resolve_account, expected) -> dict:
        return _asset_transition_audited(self, cap_id, 'rollback', actor=actor,
            resolve_account=resolve_account, expected=expected, kind='capability')

    def _rollback_transition(self, cap_id: str) -> Capability | None:
        """MVP #8：可回退。将当前正式版本降级，回退到上一正式版本。"""
        if self.get(cap_id) is None:
            return None
        cur = self._conn.cursor()
        formal = cur.execute(
            "SELECT id FROM capability_version WHERE capability_id=? AND status=? ORDER BY version_no DESC, minor_no DESC",
            (cap_id, FORMAL),
        ).fetchall()
        if len(formal) < 2:
            return self.get(cap_id)  # 不足两个正式版本，无法回退
        cur.execute(
            "DELETE FROM capability_version WHERE id=?", (formal[0]["id"],)
        )
        return self.get(cap_id)

    def reject(self, cap_id: str) -> Capability | None:
        """驳回：删除待发布版本，保持当前正式版本不变（§14 人工确认）。"""
        if self.get(cap_id) is None:
            return None
        _db_exec(self._conn, 
            "DELETE FROM capability_version WHERE capability_id=? AND status=?",
            (cap_id, PENDING),
        )
        self._conn.commit()
        return self.get(cap_id)

    def delete(self, cap_id: str) -> bool:
        """删除能力（含全部版本）。有未发布草稿时抛 ValueError（决定账 #22 草稿保护，防丢草稿）。"""
        if self.get(cap_id) is None:
            return False
        pending = _db_exec(
            self._conn,
            "SELECT id FROM capability_version WHERE capability_id=? AND status=?",
            (cap_id, PENDING),
        ).fetchall()
        if pending:
            raise ValueError(f"该能力还有 {len(pending)} 个未发布草稿（待发布），请先发布或驳回后再删除")
        _db_exec(self._conn, "DELETE FROM capability_version WHERE capability_id=?", (cap_id,))
        _db_exec(self._conn, "DELETE FROM capability WHERE id=?", (cap_id,))
        self._conn.commit()
        return True

    def hard_delete(self, cap_id: str) -> bool:
        """彻底删除能力（含版本/运行记录），无视草稿保护（决定账 #41 回收站→彻底删除）。"""
        if self.get(cap_id) is None:
            return False
        _db_exec(self._conn, "DELETE FROM run_record WHERE capability_id=?", (cap_id,))
        _db_exec(self._conn, "DELETE FROM capability_version WHERE capability_id=?", (cap_id,))
        _db_exec(self._conn, "DELETE FROM capability WHERE id=?", (cap_id,))
        self._conn.commit()
        return True

    def active_spec(self, cap_id: str) -> tuple[int, CapabilitySpec] | None:
        """当前正式版本的 (主版本号, spec)。无正式版本返回 None。"""
        cap = self.get(cap_id)
        if cap is None or cap.active_version_no == 0:
            return None
        spec = next(
            (v.spec for v in cap.versions if v.status == FORMAL
             and v.version_no == cap.active_version_no
             and v.minor_no == cap.active_minor_no),
            None,
        )
        if spec is None:
            return None
        return cap.active_version_no, spec

    # ---------- 前台实例（§21.9 个人尝试 / 前台分支） ----------

    def create_instance(self, cap_id: str, tenant_id: str = "default") -> CapabilityInstance | None:
        """基于当前正式版本建立前台实例（local_spec = 正式 spec 副本）。"""
        active = self.active_spec(cap_id)
        if active is None:
            return None
        version_no, spec = active
        inst = CapabilityInstance(
            id=str(uuid.uuid4()),
            capability_id=cap_id,
            tenant_id=tenant_id,
            base_version_no=version_no,
            local_spec=spec,
            updated_at=now_iso(),
        )
        _db_exec(self._conn, 
            "INSERT INTO capability_instance (id, capability_id, tenant_id, base_version_no, local_spec, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (inst.id, inst.capability_id, inst.tenant_id, inst.base_version_no, inst.local_spec.model_dump_json(), inst.updated_at),
        )
        self._conn.commit()
        return inst

    def _row_to_instance(self, row: sqlite3.Row) -> CapabilityInstance:
        return CapabilityInstance(
            id=row["id"],
            capability_id=row["capability_id"],
            tenant_id=row["tenant_id"],
            base_version_no=row["base_version_no"],
            local_spec=CapabilitySpec(**json.loads(row["local_spec"])),
            updated_at=row["updated_at"],
        )

    def list_instances(self, cap_id: str | None = None) -> list[CapabilityInstance]:
        if cap_id:
            rows = _db_exec(self._conn, 
                "SELECT * FROM capability_instance WHERE capability_id=? ORDER BY updated_at DESC", (cap_id,)
            ).fetchall()
        else:
            rows = _db_exec(self._conn, "SELECT * FROM capability_instance ORDER BY updated_at DESC").fetchall()
        return [self._row_to_instance(r) for r in rows]

    def get_instance(self, instance_id: str) -> CapabilityInstance | None:
        row = _db_exec(self._conn, "SELECT * FROM capability_instance WHERE id=?", (instance_id,)).fetchone()
        return self._row_to_instance(row) if row else None

    def update_instance_local_spec(self, instance_id: str, local_spec: CapabilitySpec) -> CapabilityInstance | None:
        if self.get_instance(instance_id) is None:
            return None
        _db_exec(self._conn, 
            "UPDATE capability_instance SET local_spec=?, updated_at=? WHERE id=?",
            (local_spec.model_dump_json(), now_iso(), instance_id),
        )
        self._conn.commit()
        return self.get_instance(instance_id)

    def record_run(
        self, cap_id: str, version_no: int, payload: dict, output: dict, tenant: str = "default",
        *, owner_account_id: str | None = None,
    ) -> RunRecord:
        """运行线（§5.1）：把一次真实运行的产出落为运行事实（§8/§22.3 研发素材）。"""
        rec = RunRecord(
            id=str(uuid.uuid4()),
            capability_id=cap_id,
            version_no=version_no,
            input=payload,
            output=output,
            created_at=now_iso(),
            tenant=tenant,
        )
        _db_exec(self._conn, 
            "INSERT INTO run_record (id, capability_id, version_no, input, output, created_at, tenant, owner_account_id) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                rec.id,
                rec.capability_id,
                rec.version_no,
                json.dumps(payload, ensure_ascii=False),
                json.dumps(rec.output, ensure_ascii=False),
                rec.created_at,
                tenant,
                owner_account_id or None,
            ),
        )
        self._conn.commit()
        return rec

    @staticmethod
    def _row_to_run(r: sqlite3.Row) -> RunRecord:
        return RunRecord(
            id=r["id"],
            capability_id=r["capability_id"],
            version_no=r["version_no"],
            input=json.loads(r["input"]),
            output=json.loads(r["output"]),
            created_at=r["created_at"],
            tenant=r["tenant"],
        )

    def runs(self, cap_id: str, *, tenant: str) -> list[RunRecord]:
        """租户隔离（决定账 #52 任务2）：tenant 为必选过滤，不再有「查全部」默认。"""
        rows = _db_exec(self._conn, 
            "SELECT * FROM run_record WHERE capability_id=? AND tenant=? ORDER BY created_at DESC",
            (cap_id, tenant),
        ).fetchall()
        return [self._row_to_run(r) for r in rows]

    def run_history_for_viewer(self, cap_id: str, *, tenant: str, viewer_account_id: str) -> list[dict]:
        rows = _db_fetchall(self._conn, """
            SELECT id, capability_id, version_no, created_at, tenant,
                   COALESCE(owner_account_id = :viewer, 0) AS details_visible,
                   CASE WHEN owner_account_id = :viewer THEN input ELSE '{}' END AS input,
                   CASE WHEN owner_account_id = :viewer THEN output ELSE '{}' END AS output
              FROM run_record WHERE capability_id = :cap AND tenant = :tenant
             ORDER BY created_at DESC, rowid DESC
        """, {'cap': cap_id, 'tenant': tenant, 'viewer': viewer_account_id or None})
        return [{**dict(row), 'details_visible': bool(row['details_visible']),
                 'input': json.loads(row['input']), 'output': json.loads(row['output'])} for row in rows]

    def runs_by_tenant(self, tenant: str) -> list[RunRecord]:
        """租户隔离（§10）：按租户取运行事实。"""
        rows = _db_exec(self._conn, 
            "SELECT * FROM run_record WHERE tenant=? ORDER BY created_at DESC",
            (tenant,),
        ).fetchall()
        return [self._row_to_run(r) for r in rows]

    def recent_run_summary(self, tenant: str, viewer_account_id: str | None) -> tuple[int, list[dict]]:
        """Return recent activity and the viewer's own questions from the same database snapshot."""
        rows = _db_fetchall(self._conn, """
            SELECT r.capability_id, COALESCE(c.name, r.capability_id) AS capability, r.created_at,
                   CASE WHEN r.owner_account_id = :viewer AND json_valid(r.input)
                        THEN CASE WHEN json_type(r.input, '$.query') = 'text'
                                  THEN json_extract(r.input, '$.query') ELSE '' END
                        ELSE '' END AS input,
                   (SELECT COUNT(*) FROM run_record WHERE tenant = :tenant) AS total
              FROM run_record AS r LEFT JOIN capability AS c ON c.id = r.capability_id
             WHERE r.tenant = :tenant
             ORDER BY r.created_at DESC, r.rowid DESC LIMIT 10
        """, {'tenant': tenant, 'viewer': viewer_account_id or None})
        return (rows[0]['total'] if rows else 0), [
            {key: row[key] for key in ('capability_id', 'capability', 'created_at', 'input')} for row in rows
        ]

    def runs_all(self) -> list[RunRecord]:
        rows = _db_exec(self._conn, 
            "SELECT * FROM run_record ORDER BY created_at DESC"
        ).fetchall()
        return [self._row_to_run(r) for r in rows]

