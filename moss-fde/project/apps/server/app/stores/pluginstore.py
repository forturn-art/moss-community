"""`PluginStore`：从 store.py 拆分（2026-11-11），行为未变。"""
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

class PluginStore:
    """统一插件对象（决定账 #41 唯一插件对象 / 决定账 #51 数据层转移）。

    能力 / 资源 / 工具 三类对象统一为「插件」：kind（内部类型）+ category（分类）区分，
    config 存各自特殊字段（CapabilitySpec / ResourceSpec / front_key）。
    任务不是插件——任务管理（「自动化任务」工具）才是插件，具体任务实例是其管理的数据。
    运行/管理统一经本 store 聚合，旧表（capability/resource/tool）保留（双读期可回滚）。
    """

    def __init__(self, db_path: Path | str = DB_PATH):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False, isolation_level=None)
        self._conn.row_factory = sqlite3.Row
        self._lock = threading.RLock()
        self._init()

    def _init(self) -> None:
        cur = self._conn.cursor()
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS plugin (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                kind TEXT NOT NULL,
                category TEXT NOT NULL DEFAULT '',
                tags TEXT NOT NULL DEFAULT '[]',
                icon TEXT NOT NULL DEFAULT 'box',
                sort_order INTEGER NOT NULL DEFAULT 0,
                archived INTEGER NOT NULL DEFAULT 0,
                mount TEXT NOT NULL DEFAULT 'chat',
                expires_at TEXT,
                config TEXT,
                created_at TEXT NOT NULL,
                description TEXT NOT NULL DEFAULT '',
                development_source_history TEXT NOT NULL DEFAULT '[]'
            )
            """
        )
        # 兼容旧库：plugin 补列 description（统一描述覆盖层，后台可改）
        try:
            cur.execute("ALTER TABLE plugin ADD COLUMN description TEXT NOT NULL DEFAULT ''")
        except Exception:
            pass
        # Sources share the existing plugin record; migration/upsert leave them untouched.
        columns = {row[1] for row in cur.execute('PRAGMA table_info(plugin)')}
        if 'development_source_history' not in columns:
            cur.execute("ALTER TABLE plugin ADD COLUMN development_source_history TEXT NOT NULL DEFAULT '[]'")
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS plugin_category (
                name TEXT PRIMARY KEY,
                sort_order INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL DEFAULT '',
                governance_scope TEXT NOT NULL DEFAULT 'unclassified'
                    CHECK(governance_scope IN ('business', 'infrastructure', 'unclassified'))
            )
            """
        )
        category_columns = {row[1] for row in cur.execute('PRAGMA table_info(plugin_category)')}
        if 'governance_scope' not in category_columns:
            cur.execute("ALTER TABLE plugin_category ADD COLUMN governance_scope TEXT NOT NULL DEFAULT 'unclassified' CHECK(governance_scope IN ('business', 'infrastructure', 'unclassified'))")
        if 'color' not in category_columns:
            cur.execute("ALTER TABLE plugin_category ADD COLUMN color TEXT")
        self._conn.commit()

    def development_sources_history(self, pid: str) -> list[dict]:
        """Read validated technical history only; corrupt data is not 'missing'."""
        from dsh_plugin_runtime.development_sources import validate_source_snapshot
        from datetime import datetime
        with self._lock:
            row = _db_exec(self._conn, 'SELECT development_source_history FROM plugin WHERE id=?', (pid,)).fetchone()
            if row is None:
                return []
            try:
                history = json.loads(row['development_source_history'])
                if not isinstance(history, list):
                    raise ValueError()
                for entry in history:
                    if not isinstance(entry, dict) or 'registered_at' not in entry:
                        raise ValueError()
                    snapshot = {k: v for k, v in entry.items() if k != 'registered_at'}
                    validate_source_snapshot(snapshot)
                    if snapshot['plugin_id'] != pid or datetime.fromisoformat(entry['registered_at']).utcoffset() is None:
                        raise ValueError()
            except (ValueError, TypeError, KeyError):
                raise ValueError('invalid_source_history') from None
            return history

    def record_development_sources(self, snapshot: dict) -> dict:
        """Append an immutable version/manifest snapshot, preserving user fields."""
        from dsh_plugin_runtime.development_sources import validate_source_snapshot
        from datetime import datetime, timezone
        snapshot = validate_source_snapshot(snapshot)
        pid = snapshot['plugin_id']
        with self._lock, _DB_LOCK:
            # Serialize read/append across separate Store connections too.
            self._conn.execute('BEGIN IMMEDIATE')
            try:
                history = self.development_sources_history(pid)
                for old in history:
                    if (old['plugin_version'], old['manifest_sha256']) == (snapshot['plugin_version'], snapshot['manifest_sha256']):
                        if {k: v for k, v in old.items() if k != 'registered_at'} != snapshot:
                            raise ValueError('source_snapshot_conflict')
                        self._conn.commit()
                        return old
                entry = {**snapshot, 'registered_at': datetime.now(timezone.utc).isoformat()}
                history.append(entry)
                # Unlike business migration, only insert a missing overlay, never update user fields.
                self._conn.execute("INSERT OR IGNORE INTO plugin (id, name, kind, created_at) VALUES (?,?,'system',?)",
                                   (pid, '', now_iso()))
                self._conn.execute('UPDATE plugin SET development_source_history=? WHERE id=?',
                                   (json.dumps(history, ensure_ascii=False), pid))
                self._conn.commit()
                return entry
            except Exception:
                self._conn.rollback()
                raise

    # ---------- 迁移（幂等，从旧表复制，不破坏旧表） ----------

    def migrate_from(self) -> dict:
        """把能力/资源/工具数据迁入 plugin 表（幂等，按 id 覆盖）。返回迁移计数。

        任务不是插件：任务管理（「自动化任务」工具）才是插件，具体任务实例是其管理的数据，
        不进 plugin 表（决定账 #41 修正）。
        """
        counts = {"capability": 0, "resource": 0, "tool": 0}

        # 能力（capability 表 + capability_version 表取正式 spec）
        for row in _db_exec(self._conn, "SELECT * FROM capability").fetchall():
            spec = self._formal_capability_spec(row["id"])
            config = json.dumps({"goal": spec["goal"], "inputs": spec["inputs"], "outputs": spec["outputs"],
                                 "refs": spec["refs"], "active_version_no": spec["active_version_no"]}, ensure_ascii=False) if spec else None
            self._upsert(row["id"], row["name"], "capability",
                         row["category"] if "category" in row.keys() else "",
                         row["tags"] if "tags" in row.keys() else "[]",
                         row["icon"] if "icon" in row.keys() else "box",
                         row["sort_order"] if "sort_order" in row.keys() else 0,
                         row["archived"] if "archived" in row.keys() else 0,
                         row["mount"] if "mount" in row.keys() else "chat",
                         row["expires_at"] if "expires_at" in row.keys() else None,
                         config, row["created_at"] if "created_at" in row.keys() else now_iso())
            counts["capability"] += 1

        # 资源（resource 表 + resource_version 表取正式 spec）
        for row in _db_exec(self._conn, "SELECT * FROM resource").fetchall():
            spec = self._formal_resource_spec(row["id"])
            config = json.dumps(spec, ensure_ascii=False) if spec else None
            self._upsert(row["id"], row["name"], "resource",
                         row["category"] if "category" in row.keys() else "",
                         row["tags"] if "tags" in row.keys() else "[]",
                         row["icon"] if "icon" in row.keys() else "database",
                         row["sort_order"] if "sort_order" in row.keys() else 0,
                         row["archived"] if "archived" in row.keys() else 0,
                         row["mount"] if "mount" in row.keys() else "chat",
                         row["expires_at"] if "expires_at" in row.keys() else None,
                         config, row["created_at"] if "created_at" in row.keys() else now_iso())
            counts["resource"] += 1

        # 工具（tool 表）
        for row in _db_exec(self._conn, "SELECT * FROM tool").fetchall():
            config = json.dumps({"front_key": row["front_key"], "description": row["description"]}, ensure_ascii=False)
            self._upsert(row["id"], row["name"], "tool",
                         row["category"] if "category" in row.keys() else "",
                         row["tags"] if "tags" in row.keys() else "[]",
                         row["icon"] or "box",
                         row["sort_order"], row["archived"], "chat", None, config, row["created_at"])
            # 工具描述迁入 plugin.description（统一描述覆盖层）
            _db_exec(self._conn, "UPDATE plugin SET description=? WHERE id=? AND (description='' OR description IS NULL)",
                     (row["description"] if "description" in row.keys() else "", row["id"]))
            counts["tool"] += 1

        self._conn.commit()
        return counts

    def _formal_capability_spec(self, cap_id: str) -> dict | None:
        rows = _db_exec(self._conn,
            "SELECT * FROM capability_version WHERE capability_id=? AND status='formal' ORDER BY version_no DESC, minor_no DESC",
            (cap_id,)).fetchall()
        if not rows:
            return None
        spec = json.loads(rows[0]["spec"])
        active = _db_exec(self._conn, "SELECT active_version_no, active_minor_no FROM capability WHERE id=?", (cap_id,)).fetchone()
        spec["active_version_no"] = active["active_version_no"] if active else 0
        return spec

    def _formal_resource_spec(self, res_id: str) -> dict | None:
        rows = _db_exec(self._conn,
            "SELECT * FROM resource_version WHERE resource_id=? AND status='formal' ORDER BY version_no DESC",
            (res_id,)).fetchall()
        return json.loads(rows[0]["spec"]) if rows else None

    def _upsert(self, pid, name, kind, category, tags, icon, sort_order, archived, mount, expires_at, config, created_at):
        _db_exec(self._conn,
            """INSERT INTO plugin (id, name, kind, category, tags, icon, sort_order, archived, mount, expires_at, config, created_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?)
               ON CONFLICT(id) DO UPDATE SET name=excluded.name, kind=excluded.kind, category=excluded.category,
                 tags=excluded.tags, icon=excluded.icon, sort_order=excluded.sort_order, archived=excluded.archived,
                 mount=excluded.mount, expires_at=excluded.expires_at, config=excluded.config""",
            (pid, name, kind, category, tags, icon, sort_order, archived, mount, expires_at, config, created_at))

    # ---------- 统一列表 ----------

    def list_all(self, kind: str | None = None) -> list[dict]:
        where, params = "", ()
        if kind:
            where, params = "WHERE kind=?", (kind,)
        rows = _db_exec(self._conn, f"SELECT * FROM plugin {where} ORDER BY kind, category, sort_order, name", params).fetchall()
        out = []
        for r in rows:
            tags = []
            try:
                tags = json.loads(r["tags"] or "[]")
            except Exception:
                tags = []
            out.append({
                "id": r["id"], "name": r["name"], "kind": r["kind"], "category": r["category"],
                "tags": tags if isinstance(tags, list) else [], "icon": r["icon"],
                "sort_order": r["sort_order"], "archived": bool(r["archived"]), "mount": r["mount"],
                "expires_at": r["expires_at"],
                "config": json.loads(r["config"]) if r["config"] else None,
                "description": r["description"] if "description" in r.keys() else "",
            })
        return out

    def get(self, pid: str) -> dict | None:
        """按 id 读单条插件（含 description 覆盖值）。"""
        row = _db_exec(self._conn, "SELECT * FROM plugin WHERE id=?", (pid,)).fetchone()
        if not row:
            return None
        try:
            tags = json.loads(row["tags"] or "[]")
        except Exception:
            tags = []
        return {
            "id": row["id"], "name": row["name"], "kind": row["kind"], "category": row["category"],
            "tags": tags if isinstance(tags, list) else [], "icon": row["icon"],
            "sort_order": row["sort_order"], "archived": bool(row["archived"]), "mount": row["mount"],
            "expires_at": row["expires_at"],
            "config": json.loads(row["config"]) if row["config"] else None,
            "description": row["description"] if "description" in row.keys() else "",
        }

    def set_description(self, pid: str, description: str) -> bool:
        """设置插件描述覆盖值（后台可改）。记录不存在返回 False。"""
        description = (description or "").strip()
        if _db_exec(self._conn, "SELECT id FROM plugin WHERE id=?", (pid,)).fetchone() is None:
            return False
        _db_exec(self._conn, "UPDATE plugin SET description=? WHERE id=?", (description, pid))
        self._conn.commit()
        return True

    def ensure_record(self, pid: str, name: str, kind: str, category: str = "") -> None:
        """补建最小插件记录（描述覆盖时，若 plugin 表缺记录则补建，不破坏旧表）。"""
        if _db_exec(self._conn, "SELECT id FROM plugin WHERE id=?", (pid,)).fetchone():
            return
        _db_exec(self._conn,
            "INSERT INTO plugin (id, name, kind, category, tags, icon, sort_order, archived, mount, description, created_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (pid, (name or pid).strip(), kind, (category or "").strip(), "[]", "box", 0, 0, "chat", "", now_iso()))
        self._conn.commit()

    def rename(self, pid: str, name: str, kind: str = "system", category: str = "") -> bool:
        """改插件名（系统/对话插件无旧表，写 plugin 表覆盖层改名；缺记录则补建）。"""
        name = (name or "").strip()
        if not name:
            return False
        if _db_exec(self._conn, "SELECT id FROM plugin WHERE id=?", (pid,)).fetchone():
            _db_exec(self._conn, "UPDATE plugin SET name=? WHERE id=?", (name, pid))
        else:
            _db_exec(self._conn,
                "INSERT INTO plugin (id, name, kind, category, tags, icon, sort_order, archived, mount, description, created_at) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (pid, name, kind, (category or "").strip(), "[]", "box", 0, 0, "chat", "", now_iso()))
        self._conn.commit()
        return True

    # ---------- 归档 / 删除（决定账 #41：回收站 → 彻底删除） ----------

    def set_archived(self, pid: str, archived: bool = True) -> bool:
        """同步 plugin 表的归档标记。"""
        if _db_exec(self._conn, "SELECT id FROM plugin WHERE id=?", (pid,)).fetchone() is None:
            return False
        _db_exec(self._conn, "UPDATE plugin SET archived=? WHERE id=?", (1 if archived else 0, pid))
        self._conn.commit()
        return True

    def delete(self, pid: str) -> bool:
        """从 plugin 表彻底删除。"""
        if _db_exec(self._conn, "SELECT id FROM plugin WHERE id=?", (pid,)).fetchone() is None:
            return False
        _db_exec(self._conn, "DELETE FROM plugin WHERE id=?", (pid,))
        self._conn.commit()
        return True

    # ---------- 统一分类（决定账 #41：能力/资源/工具统一插件分类） ----------

    # 旧内置分类只保留存储兼容和直接 API 保护，不再种子或展示。
    GOVERNANCE_SCOPES = frozenset({"business", "infrastructure", "unclassified"})
    BUILTIN_CATEGORIES = ("系统插件", "对话插件")
    RETIRED_CATEGORIES = frozenset(BUILTIN_CATEGORIES)

    def ensure_seed_categories(self) -> None:
        """统一分类表为唯一真源（决定账 #41）。

        仅当表为空（首次运行）时从历史分类表迁移一次；此后不再从旧表回填，
        否则改名/删除后的旧分类名会因旧表残留而复现。退役分类不再补种。
        """
        count = _db_exec(self._conn, "SELECT COUNT(*) AS c FROM plugin_category").fetchone()["c"]
        if count == 0:
            ordered: list[str] = []
            seen: set[str] = set()
            for tbl in ("capability_category", "resource_category"):
                try:
                    for r in _db_exec(self._conn, f"SELECT name FROM {tbl} ORDER BY sort_order, created_at").fetchall():
                        if r["name"] not in seen and r["name"] not in self.RETIRED_CATEGORIES:
                            seen.add(r["name"]); ordered.append(r["name"])
                except Exception:
                    pass
            for n in ("工具",):
                if n not in seen:
                    seen.add(n); ordered.append(n)
            for i, n in enumerate(ordered):
                _db_exec(self._conn, "INSERT INTO plugin_category (name, sort_order, created_at) VALUES (?, ?, ?)",
                         (n, i, now_iso()))
        # 工具默认分类落库（空分类回填为「工具」，保证改名/删除能命中）
        try:
            _db_exec(self._conn, "UPDATE tool SET category='工具' WHERE category='' OR category IS NULL")
            if _db_exec(self._conn, "SELECT 1 FROM tool WHERE category='工具' LIMIT 1").fetchone():
                _db_exec(self._conn,
                    "INSERT OR IGNORE INTO plugin_category (name, sort_order, created_at) "
                    "SELECT '工具', COALESCE(MAX(sort_order), -1) + 1, ? FROM plugin_category", (now_iso(),))
        except Exception:
            pass
        self._conn.commit()

    def list_categories(self) -> list[dict]:
        self.ensure_seed_categories()
        rows = _db_exec(self._conn, "SELECT * FROM plugin_category ORDER BY sort_order, created_at").fetchall()
        return [{k:v for k,v in dict(r).items() if k != "color" or v is not None}
                for r in rows if r["name"] not in self.RETIRED_CATEGORIES]

    def category_governance_scopes(self) -> dict[str, str]:
        """Read explicit category scope without seeding categories or moving assets."""
        rows = _db_exec(self._conn, "SELECT name, governance_scope FROM plugin_category").fetchall()
        return {row["name"]: row["governance_scope"] if row["governance_scope"] in self.GOVERNANCE_SCOPES
                else "unclassified" for row in rows if row["name"] not in self.RETIRED_CATEGORIES}

    def _category(self, name: str) -> dict | None:
        r = _db_exec(self._conn, "SELECT * FROM plugin_category WHERE name=?", (name,)).fetchone()
        return {k:v for k,v in dict(r).items() if k != "color" or v is not None} if r else None

    @staticmethod
    def _category_color(value: object) -> str | None:
        if value is None:
            return None
        if not isinstance(value, str) or len(value) != 7 or value[0] != '#' or any(c not in '0123456789abcdefABCDEF' for c in value[1:]):
            raise ValueError("invalid_category_color")
        return value.lower()

    def create_category(self, name: str, governance_scope: str = "unclassified", color: str | None = None) -> dict | None:
        color = self._category_color(color)
        if governance_scope not in self.GOVERNANCE_SCOPES:
            raise ValueError("invalid_governance_scope")
        name = (name or "").strip()
        if not name or name in self.RETIRED_CATEGORIES:
            return None
        self.ensure_seed_categories()
        order = _db_exec(self._conn, "SELECT COALESCE(MAX(sort_order), 0) + 1 AS m FROM plugin_category").fetchone()["m"]
        _db_exec(self._conn, "INSERT OR IGNORE INTO plugin_category (name, sort_order, created_at, governance_scope, color) VALUES (?, ?, ?, ?, ?)",
                 (name, order, now_iso(), governance_scope, color))
        self._conn.commit()
        return self._category(name)

    def rename_category(self, old: str, new: str, governance_scope: str | None = None, *, color: object = ...) -> dict | None:
        if color is not ...:
            color = self._category_color(color)
        if governance_scope is not None and governance_scope not in self.GOVERNANCE_SCOPES:
            raise ValueError("invalid_governance_scope")
        new = (new or "").strip()
        if old in self.RETIRED_CATEGORIES or new in self.RETIRED_CATEGORIES:
            return None
        if old in self.BUILTIN_CATEGORIES and (new != old or governance_scope is None and color is ...):
            return None  # 内置分类仅允许同名归属/颜色更新，不开放改名
        if not new or self._category(old) is None:
            return None
        if new != old and self._category(new) is not None:
            return None
        saved_color = self._category(old).get("color") if color is ... else color
        _db_exec(self._conn, "UPDATE plugin_category SET name=?, governance_scope=COALESCE(?, governance_scope), color=? WHERE name=?", (new, governance_scope, saved_color, old))
        # 双读期：统一插件表 + 旧表分类列保持一致（任务不是插件，无 category 列）
        for tbl in ("plugin", "capability", "resource", "tool"):
            try:
                _db_exec(self._conn, f"UPDATE {tbl} SET category=? WHERE category=?", (new, old))
            except Exception:
                pass
        # 能力/资源详情页仍读各自历史分类表，一并改名保持一致
        for tbl in ("capability_category", "resource_category"):
            try:
                _db_exec(self._conn, f"UPDATE {tbl} SET name=? WHERE name=?", (new, old))
            except Exception:
                pass
        self._conn.commit()
        return self._category(new)

    def category_has_plugins(self, name: str) -> bool:
        """包含回收站成员；双读期以来源表现行分类为准，忽略已移走成员的旧快照。"""
        tables = [table for table in ("capability", "resource", "tool")
                  if _db_exec(self._conn, "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone()]
        for table in tables:
            if _db_exec(self._conn, f"SELECT 1 FROM {table} WHERE category=? LIMIT 1", (name,)).fetchone():
                return True
        unmatched = "".join(f" AND id NOT IN (SELECT id FROM {table})" for table in tables)
        return _db_exec(self._conn, f"SELECT 1 FROM plugin WHERE category=?{unmatched} LIMIT 1", (name,)).fetchone() is not None

    def delete_category(self, name: str) -> bool:
        if name in self.BUILTIN_CATEGORIES:
            return False  # 内置分类不可删除
        if self._category(name) is None or self.category_has_plugins(name):
            return False
        _db_exec(self._conn, "DELETE FROM plugin_category WHERE name=?", (name,))
        for tbl in ("capability_category", "resource_category"):
            try:
                _db_exec(self._conn, f"DELETE FROM {tbl} WHERE name=?", (name,))
            except Exception:
                pass
        self._conn.commit()
        return True

    def reorder_categories(self, names: list[str]) -> list[dict]:
        for i, n in enumerate(names):
            _db_exec(self._conn, "UPDATE plugin_category SET sort_order=? WHERE name=?", (i, n))
        self._conn.commit()
        return self.list_categories()

