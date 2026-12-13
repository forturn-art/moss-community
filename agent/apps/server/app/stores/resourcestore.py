"""`ResourceStore`：从 store.py 拆分（2026-11-11），行为未变。"""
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
from functools import partial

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
    FORMAL,
    PENDING,
    Resource,
    ResourceQueryRecord,
    ResourceSpec,
    ResourceVersion,
    _audit_transaction,
    _asset_transition_audited,
    _db_exec,
    _db_fetchall,
    _db_fetchone,
    _derive_status,
    _store_read_lock,
    _today_bj,
    bound_json,
    now_iso,
)

from ..file_lifecycle import FileLifecycle  # noqa: F401 基类

class ResourceStore:
    """资源对象 · SQLite 存储（含版本历史 + 查询事实）。

    资源与能力并列（§4），各自建设、各自演化，通过「能力引用资源」发生关系。
    资源虽有版本管理（运行 + 修改 · 带版本），但原则保持单一权威当前版本（§4.2）。
    """

    def __init__(self, db_path: Path | str = DB_PATH, *, configuration_validator=None):
        if configuration_validator is not None and not callable(configuration_validator):
            raise ValueError("configuration_validator_required")
        self.configuration_validator = configuration_validator
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False, isolation_level=None)
        self._conn.row_factory = sqlite3.Row
        self._lock = threading.RLock()  # 线程池并发访问同一连接时串行化，防 InterfaceError
        self._init()

    def validate_configuration(self, spec, *, original_plugin=None):
        if self.configuration_validator is not None:
            self.configuration_validator(self, spec, original_plugin)

    def _init(self) -> None:
        with self._conn:
            self._conn.execute("BEGIN IMMEDIATE")
            self._init_schema()
        # 种子资源分类（专业资源 / 通用资源），对齐能力分类（决定账 #16）
        for name, order in (("专业资源", 0), ("通用资源", 1)):
            _db_exec(self._conn,
                "INSERT OR IGNORE INTO resource_category (name, sort_order, created_at) VALUES (?, ?, ?)",
                (name, order, now_iso()),
            )
        self._conn.commit()

    def _init_schema(self) -> None:
        cur = self._conn.cursor()
        fresh = not cur.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='resource'").fetchone()
        cur.execute(
            "CREATE TABLE IF NOT EXISTS resource ("
            "id TEXT PRIMARY KEY, name TEXT NOT NULL, plugin TEXT NOT NULL, created_at TEXT NOT NULL)"
        )
        cur.execute("CREATE TABLE IF NOT EXISTS resource_first_install (plugin TEXT PRIMARY KEY NOT NULL)")
        if fresh:
            # The empty key marks a new resource library awaiting its first approved catalog.
            cur.execute("INSERT INTO resource_first_install (plugin) VALUES ('')")
        try:
            cur.execute("ALTER TABLE resource ADD COLUMN category TEXT NOT NULL DEFAULT '通用资源'")
        except Exception:
            pass
        try:
            cur.execute("ALTER TABLE resource ADD COLUMN archived INTEGER NOT NULL DEFAULT 0")
        except Exception:
            pass
        try:
            cur.execute("ALTER TABLE resource ADD COLUMN sort_order INTEGER NOT NULL DEFAULT 0")
        except Exception:
            pass
        try:
            cur.execute("ALTER TABLE resource ADD COLUMN mount TEXT NOT NULL DEFAULT 'chat'")
        except Exception:
            pass
        try:
            cur.execute("ALTER TABLE resource ADD COLUMN expires_at TEXT")
        except Exception:
            pass
        try:
            cur.execute("ALTER TABLE resource ADD COLUMN tags TEXT NOT NULL DEFAULT '[]'")
        except Exception:
            pass
        try:
            cur.execute("ALTER TABLE resource ADD COLUMN icon TEXT NOT NULL DEFAULT 'database'")
        except Exception:
            pass
        cur.execute(
            "CREATE TABLE IF NOT EXISTS resource_version ("
            "id TEXT PRIMARY KEY, resource_id TEXT NOT NULL, version_no INTEGER NOT NULL, "
            "spec TEXT NOT NULL, status TEXT NOT NULL, created_at TEXT NOT NULL)"
        )
        cur.execute(
            "CREATE TABLE IF NOT EXISTS resource_query_record ("
            "id TEXT PRIMARY KEY, resource_id TEXT NOT NULL, version_no INTEGER NOT NULL, "
            "input TEXT NOT NULL, output TEXT NOT NULL, created_at TEXT NOT NULL, "
            "tenant TEXT NOT NULL DEFAULT 'default')"
        )
        try:
            cur.execute("ALTER TABLE resource_query_record ADD COLUMN tenant TEXT NOT NULL DEFAULT 'default'")
        except Exception:
            pass
        # S4 监控四维：resource_query_record 新增 ok/error/duration_ms/source 列
        # Legacy records have no trustworthy account owner; retain them without
        # exposing their private payloads through personal history.
        columns = {row[1] for row in cur.execute('PRAGMA table_info(resource_query_record)')}
        if 'account_id' not in columns:
            cur.execute("ALTER TABLE resource_query_record ADD COLUMN account_id TEXT NOT NULL DEFAULT ''")
        cur.execute('CREATE INDEX IF NOT EXISTS resource_query_owner ON resource_query_record(resource_id, tenant, account_id, created_at)')
        for _col, _ddl in (
            ("ok", "INTEGER"),
            ("error", "TEXT NOT NULL DEFAULT ''"),
            ("duration_ms", "INTEGER NOT NULL DEFAULT 0"),
            ("source", "TEXT NOT NULL DEFAULT ''"),
        ):
            try:
                cur.execute(f"ALTER TABLE resource_query_record ADD COLUMN {_col} {_ddl}")
            except Exception:
                pass
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS resource_category (
                name TEXT PRIMARY KEY,
                sort_order INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL
            )
            """
        )

    # ---------- 资源分类（决定账 #16 对齐能力分类：可增删改名 + 排序） ----------

    def list_resource_categories(self) -> list[dict]:
        rows = _db_fetchall(self._conn, "SELECT * FROM resource_category ORDER BY sort_order, created_at")
        return [dict(r) for r in rows]

    def create_resource_category(self, name: str) -> dict | None:
        name = (name or "").strip()
        if not name:
            return None
        order = _db_fetchone(self._conn, "SELECT COALESCE(MAX(sort_order), 0) + 1 AS m FROM resource_category")["m"]
        _db_exec(self._conn, "INSERT OR IGNORE INTO resource_category (name, sort_order, created_at) VALUES (?, ?, ?)", (name, order, now_iso()))
        self._conn.commit()
        return self._resource_category(name)

    def rename_resource_category(self, old: str, new: str) -> dict | None:
        new = (new or "").strip()
        if not new or _db_fetchone(self._conn, "SELECT name FROM resource_category WHERE name=?", (old,)) is None:
            return None
        _db_exec(self._conn, "UPDATE resource_category SET name=? WHERE name=?", (new, old))
        _db_exec(self._conn, "UPDATE resource SET category=? WHERE category=?", (new, old))
        self._conn.commit()
        return self._resource_category(new)

    def delete_resource_category(self, name: str) -> bool:
        if _db_fetchone(self._conn, "SELECT name FROM resource_category WHERE name=?", (name,)) is None:
            return False
        _db_exec(self._conn, "DELETE FROM resource_category WHERE name=?", (name,))
        _db_exec(self._conn, "UPDATE resource SET category='通用资源' WHERE category=?", (name,))
        self._conn.commit()
        return True

    def reorder_resource_categories(self, names: list[str]) -> list[dict]:
        for i, name in enumerate(names):
            _db_exec(self._conn, "UPDATE resource_category SET sort_order=? WHERE name=?", (i, name))
        self._conn.commit()
        return self.list_resource_categories()

    def _resource_category(self, name: str) -> dict | None:
        r = _db_fetchone(self._conn, "SELECT * FROM resource_category WHERE name=?", (name,))
        return dict(r) if r else None

    # ---------- 内部 ----------

    def _row_to_version(self, row: sqlite3.Row) -> ResourceVersion:
        return ResourceVersion(
            version_no=row["version_no"],
            spec=ResourceSpec(**json.loads(row["spec"])),
            status=row["status"],
            created_at=row["created_at"],
        )

    def _versions_of(self, res_id: str) -> list[ResourceVersion]:
        rows = _db_fetchall(self._conn, 
            "SELECT * FROM resource_version WHERE resource_id=? ORDER BY version_no",
            (res_id,),
        )
        return [self._row_to_version(r) for r in rows]

    def _next_formal_no(self, res_id: str) -> int:
        row = _db_fetchone(self._conn, 
            "SELECT MAX(version_no) AS m FROM resource_version WHERE resource_id=? AND status=?",
            (res_id, FORMAL),
        )
        return (row["m"] or 0) + 1

    # ---------- 查询 ----------

    def get(self, res_id: str) -> Resource | None:
        with _store_read_lock(self._lock):
            row = _db_fetchone(self._conn, 
                "SELECT * FROM resource WHERE id=?", (res_id,)
            )
            if not row:
                return None
            versions = self._versions_of(res_id)
            formal_nos = [v.version_no for v in versions if v.status == FORMAL]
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
            return Resource(
                id=row["id"],
                name=row["name"],
                plugin=row["plugin"],
                category=row["category"] if "category" in row.keys() else "通用资源",
                tags=_tags if isinstance(_tags, list) else [],
                icon=row["icon"] if "icon" in row.keys() and row["icon"] else "database",
                archived=_archived,
                sort_order=row["sort_order"] if "sort_order" in row.keys() else 0,
                mount=_mount,
                expires_at=_expires,
                status=_status,
                offline_reason=_reason,
                active_version_no=max(formal_nos, default=0),
                versions=versions,
            )

    def set_category(self, res_id: str, category: str) -> Resource | None:
        """资源分类（专业资源 / 通用资源）。"""
        if self.get(res_id) is None:
            return None
        _db_exec(self._conn, "UPDATE resource SET category=? WHERE id=?", (category or "通用资源", res_id))
        self._conn.commit()
        return self.get(res_id)

    def set_tags(self, res_id: str, tags: list[str]) -> Resource | None:
        """资源标签（≤3，决定账 #41）。"""
        if self.get(res_id) is None:
            return None
        tags = [t.strip() for t in (tags or []) if isinstance(t, str) and t.strip()][:3]
        _db_exec(self._conn, "UPDATE resource SET tags=? WHERE id=?", (json.dumps(tags, ensure_ascii=False), res_id))
        self._conn.commit()
        return self.get(res_id)

    def set_icon(self, res_id: str, icon: str) -> Resource | None:
        """资源图标（换图标，决定账 #41）。"""
        if self.get(res_id) is None:
            return None
        _db_exec(self._conn, "UPDATE resource SET icon=? WHERE id=?", (icon or "database", res_id))
        self._conn.commit()
        return self.get(res_id)

    def set_sort_order(self, res_id: str, order: int) -> None:
        """资源拖拽排序（决定账 #41：治理页卡片拖拽）。"""
        _db_exec(self._conn, "UPDATE resource SET sort_order=? WHERE id=?", (order, res_id))
        self._conn.commit()

    def rename_resource(self, res_id: str, name: str) -> Resource | None:
        """资源改名（⋯ 菜单）。"""
        if self.get(res_id) is None or not (name or "").strip():
            return None
        _db_exec(self._conn, "UPDATE resource SET name=? WHERE id=?", (name.strip(), res_id))
        self._conn.commit()
        return self.get(res_id)

    def archive_resource(self, res_id: str, archived: bool = True) -> Resource | None:
        """归档 / 恢复资源（⋯ 菜单）。"""
        if self.get(res_id) is None:
            return None
        _db_exec(self._conn, "UPDATE resource SET archived=? WHERE id=?", (1 if archived else 0, res_id))
        self._conn.commit()
        return self.get(res_id)

    def delete(self, res_id: str) -> bool:
        """彻底删除资源（含版本/查询记录）。决定账 #41 回收站→彻底删除。"""
        if self.get(res_id) is None:
            return False
        _db_exec(self._conn, "DELETE FROM resource_query_record WHERE resource_id=?", (res_id,))
        _db_exec(self._conn, "DELETE FROM resource_version WHERE resource_id=?", (res_id,))
        _db_exec(self._conn, "DELETE FROM resource WHERE id=?", (res_id,))
        self._conn.commit()
        return True

    def set_mount(self, res_id: str, mount: str) -> Resource | None:
        """设置资源挂载方式（none/task/chat/both）。非法值回退 chat。"""
        if self.get(res_id) is None:
            return None
        mount = mount if mount in ("none", "task", "chat", "both") else "chat"
        _db_exec(self._conn, "UPDATE resource SET mount=? WHERE id=?", (mount, res_id))
        self._conn.commit()
        return self.get(res_id)

    def set_expiry(self, res_id: str, expires_at: str | None) -> Resource | None:
        """设置/清除资源有效期。expires_at 为空或 None = 永久有效；否则取日期部分存 YYYY-MM-DD。

        到期后 list_all 默认（前台/对话面）自动卸载，数据保留、可续期（重新设更晚日期即恢复）。
        """
        if self.get(res_id) is None:
            return None
        val = (str(expires_at).strip()[:10] or None) if expires_at else None
        _db_exec(self._conn, "UPDATE resource SET expires_at=? WHERE id=?", (val, res_id))
        self._conn.commit()
        return self.get(res_id)

    def set_status(self, res_id: str, status: str) -> Resource | None:
        """上架/下架单一开关（决定账 #22）。下架=手动归档；上架=清归档 + 恢复挂载面 + 清有效期。"""
        if self.get(res_id) is None:
            return None
        if status == "offline":
            _db_exec(self._conn, "UPDATE resource SET archived=1 WHERE id=?", (res_id,))
        elif status == "active":
            _db_exec(self._conn, "UPDATE resource SET archived=0 WHERE id=?", (res_id,))
        elif status == "suspended":
            _db_exec(self._conn, "UPDATE resource SET asset_status='suspended' WHERE id=?", (res_id,))
        else:
            return self.get(res_id)
        self._conn.commit()
        return self.get(res_id)

    def reorder_resources(self, ids: list[str]) -> list[Resource]:
        """资源拖拽排序（分类内 sort_order = 序号）。"""
        for i, rid in enumerate(ids):
            _db_exec(self._conn, "UPDATE resource SET sort_order=? WHERE id=?", (i, rid))
        self._conn.commit()
        return self.list_all()

    def list_all(self, include_archived: bool = False) -> list[Resource]:
        with _store_read_lock(self._lock):
            if include_archived:
                where, params = "", ()
            else:
                # 默认前台/对话面：只返回「上架」资源（非归档、未到期、非不挂载）——决定账 #22
                where = ("WHERE COALESCE(archived,0)=0 "
                         "AND (expires_at IS NULL OR substr(expires_at, 1, 10) >= ?) "
                         "AND COALESCE(mount,'chat') != 'none' ")
                params = (_today_bj(),)
            rows = _db_fetchall(self._conn, 
                f"SELECT id FROM resource {where}ORDER BY category, sort_order, created_at DESC",
                params,
            )
            return [r for r in (self.get(x["id"]) for x in rows) if r]

    # ---------- 写入 ----------

    @contextmanager
    def _first_install_transaction(self):
        # A private disk connection prevents ordinary resource writes from committing this transaction.
        with self._lock:
            transaction = self._conn if str(self.db_path) == ':memory:' else _audit_transaction(self.db_path)
            with transaction as connection:
                connection.execute('BEGIN IMMEDIATE')
                yield connection

    def first_install_pending(self, plugin: str) -> bool:
        return _db_fetchone(self._conn, 'SELECT 1 FROM resource_first_install WHERE plugin=?', (plugin,)) is not None

    def capture_first_install_catalog(self, plugins) -> None:
        if not self.first_install_pending(''):
            return
        with self._first_install_transaction() as connection:
            if connection.execute("DELETE FROM resource_first_install WHERE plugin=''").rowcount:
                connection.executemany("INSERT INTO resource_first_install (plugin) VALUES (?)",
                                       ((plugin,) for plugin in plugins))

    def publish_first_install(self, spec: ResourceSpec) -> None:
        with self._first_install_transaction() as connection:
            pending = connection.execute("DELETE FROM resource_first_install WHERE plugin=?", (spec.plugin,))
            if pending.rowcount and not connection.execute("SELECT 1 FROM resource WHERE plugin=? LIMIT 1",
                                                          (spec.plugin,)).fetchone():
                self._insert_resource(connection.execute, spec, FORMAL)

    def define(self, spec: ResourceSpec, status: str = PENDING) -> Resource:
        """新增资源（插件独立存放）。默认落「待发布」，发布后进入运行线。"""
        res_id = self._insert_resource(partial(_db_exec, self._conn), spec, status)
        self._conn.commit()
        return self.get(res_id)  # type: ignore[return-value]

    def _insert_resource(self, execute, spec: ResourceSpec, status: str) -> str:
        self.validate_configuration(spec)
        res_id = str(uuid.uuid4())
        execute(
            "INSERT INTO resource (id, name, plugin, created_at) VALUES (?, ?, ?, ?)",
            (res_id, spec.name.strip(), spec.plugin, now_iso()),
        )
        self._insert_version(execute, res_id, spec, status, version_no=1)
        return res_id

    @staticmethod
    def _insert_version(execute, res_id: str, spec: ResourceSpec, status: str, version_no: int) -> None:
        execute(
            "INSERT INTO resource_version (id, resource_id, version_no, spec, status, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (
                str(uuid.uuid4()),
                res_id,
                version_no,
                spec.model_dump_json(),
                status,
                now_iso(),
            ),
        )

    def update(self, res_id: str, spec: ResourceSpec, status: str = PENDING) -> Resource | None:
        """改动 → 待发布版本（就地修订或新建），不污染正式版本。"""
        resource = self.get(res_id)
        if resource is None:
            return None
        self.validate_configuration(spec, original_plugin=resource.plugin)
        cur = self._conn.cursor()
        pending = _db_fetchone(self._conn,
            "SELECT id FROM resource_version WHERE resource_id=? AND status=?",
            (res_id, PENDING),
        )
        if pending:
            cur.execute(
                "UPDATE resource_version SET spec=?, created_at=? WHERE id=?",
                (spec.model_dump_json(), now_iso(), pending["id"]),
            )
        else:
            self._insert_version(partial(_db_exec, self._conn), res_id, spec, status, self._next_formal_no(res_id))
        self._conn.commit()
        return self.get(res_id)

    def publish(self, res_id: str) -> Resource | None:
        """Existing trusted internal API; audited HTTP uses publish_audited."""
        with self._lock:
            result = self._publish_transition(res_id)
            self._conn.commit()
            return result

    def publish_audited(self, res_id: str, *, actor, resolve_account, expected) -> dict:
        return _asset_transition_audited(self, res_id, 'publish', actor=actor,
            resolve_account=resolve_account, expected=expected, kind='resource')

    def _publish_transition(self, res_id: str) -> Resource | None:
        """人工确认后新版本生效（待发布 → 正式）。"""
        resource = self.get(res_id)
        if resource is None:
            return None
        cur = self._conn.cursor()
        pending = _db_fetchone(self._conn, 
            "SELECT id, spec FROM resource_version WHERE resource_id=? AND status=?",
            (res_id, PENDING),
        )
        if not pending:
            return self.get(res_id)
        self.validate_configuration(ResourceSpec.model_validate_json(pending["spec"]), original_plugin=resource.plugin)
        next_no = self._next_formal_no(res_id)
        cur.execute(
            "UPDATE resource_version SET status=?, version_no=?, created_at=? WHERE id=?",
            (FORMAL, next_no, now_iso(), pending["id"]),
        )
        return self.get(res_id)

    def has_queries(self, res_id: str) -> bool:
        """Metadata-only existence check; never materialize protected query contents."""
        with self._lock:
            return _db_fetchone(self._conn, 
                'SELECT 1 FROM resource_query_record WHERE resource_id=? LIMIT 1', (res_id,)
            ) is not None

    def rollback(self, res_id: str) -> Resource | None:
        """Existing trusted internal API; audited HTTP uses rollback_audited."""
        with self._lock:
            result = self._rollback_transition(res_id)
            self._conn.commit()
            return result

    def rollback_audited(self, res_id: str, *, actor, resolve_account, expected) -> dict:
        return _asset_transition_audited(self, res_id, 'rollback', actor=actor,
            resolve_account=resolve_account, expected=expected, kind='resource')

    def _rollback_transition(self, res_id: str) -> Resource | None:
        """回退到上一正式版本；不得删掉已用资源最后的归属保护。"""
        from ..resource_binding import BINDING_KEY, has_platform_binding
        with self._lock:
            resource = self.get(res_id)
            if resource is None:
                return None
            formal = sorted((v for v in resource.versions if v.status == FORMAL),
                            key=lambda v: v.version_no, reverse=True)
            if len(formal) < 2:
                return resource
            self.validate_configuration(formal[1].spec, original_plugin=resource.plugin)
            remaining = [v for v in resource.versions
                         if not (v.status == FORMAL and v.version_no == formal[0].version_no)]
            if (has_platform_binding(resource)
                    and not any(v.status == FORMAL and BINDING_KEY in (v.spec.config or {}) for v in remaining)
                    and self.has_queries(res_id)):
                raise ValueError('resource_binding_history_protected')
            self._conn.execute(
                'DELETE FROM resource_version WHERE resource_id=? AND status=? AND version_no=?',
                (res_id, FORMAL, formal[0].version_no))
            return self.get(res_id)

    def reject(self, res_id: str) -> Resource | None:
        """驳回：删除待发布版本，保持当前正式版本不变（§14 人工确认）。"""
        if self.get(res_id) is None:
            return None
        _db_exec(self._conn, 
            "DELETE FROM resource_version WHERE resource_id=? AND status=?",
            (res_id, PENDING),
        )
        self._conn.commit()
        return self.get(res_id)

    def active_spec(self, res_id: str) -> tuple[int, ResourceSpec] | None:
        """当前正式版本的 (version_no, spec)。"""
        res = self.get(res_id)
        if res is None or res.active_version_no == 0:
            return None
        spec = next(
            (v.spec for v in res.versions if v.status == FORMAL
             and v.version_no == res.active_version_no),
            None,
        )
        if spec is None:
            return None
        return res.active_version_no, spec

    def record_query(
        self, res_id: str, version_no: int, payload: dict, output: dict, tenant: str = "default",
        ok: bool | None = None, error: str = "", duration_ms: int = 0, source: str = "",
        *, account_id: str = "",
    ) -> ResourceQueryRecord:
        """把一次插件查询落为「查询事实」（运行线）。S4 监控四维：可选记录 ok/error/duration_ms/source。"""
        rec = ResourceQueryRecord(
            id=str(uuid.uuid4()),
            resource_id=res_id,
            version_no=version_no,
            input=payload,
            output=output,
            created_at=now_iso(),
            tenant=tenant,
        )
        _ok_val = 1 if ok is True else (0 if ok is False else None)
        _db_exec(self._conn, 
            "INSERT INTO resource_query_record (id, resource_id, version_no, input, output, created_at, tenant, "
            "ok, error, duration_ms, source, account_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                rec.id,
                rec.resource_id,
                rec.version_no,
                json.dumps(bound_json(payload), ensure_ascii=False),
                json.dumps(bound_json(output), ensure_ascii=False),
                rec.created_at,
                tenant,
                _ok_val,
                error or "",
                int(duration_ms) if duration_ms else 0,
                source or "",
                account_id,
            ),
        )
        self._conn.commit()
        return rec

    def queries(self, res_id: str, *, tenant: str, account_id: str | None = None) -> list[ResourceQueryRecord]:
        """HTTP consumers must supply their authenticated account; None is internal-only."""
        if account_id is not None and (not isinstance(account_id, str) or not account_id.strip()):
            raise ValueError('query_account_required')
        owner_filter = ' AND account_id=?' if account_id is not None else ''
        args = (res_id, tenant, account_id) if account_id is not None else (res_id, tenant)
        with self._lock:
            rows = _db_fetchall(self._conn, 
                "SELECT * FROM resource_query_record WHERE resource_id=? AND tenant=?" + owner_filter + " ORDER BY created_at DESC",
                args,
            )
            return [
                ResourceQueryRecord(
                    id=r["id"],
                    resource_id=r["resource_id"],
                    version_no=r["version_no"],
                    input=json.loads(r["input"]),
                    output=json.loads(r["output"]),
                    created_at=r["created_at"],
                    tenant=r["tenant"],
                )
                for r in rows
            ]

