"""`FileStore`：从 store.py 拆分（2026-11-11），行为未变。"""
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
    FileLifecycle,
    _db_exec,
    _db_fetchall,
    _db_fetchone,
    now_iso,
)

from ..file_lifecycle import FileLifecycle  # noqa: F401 基类

class FileStore(FileLifecycle):
    """资料库文件 · SQLite 存储（文件元数据）。"""

    def __init__(self, db_path: Path | str = DB_PATH):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False, isolation_level=None)
        self._conn.row_factory = sqlite3.Row
        self._init()
        self._init_lifecycle()

    def _init(self) -> None:
        _db_exec(self._conn, 
            "CREATE TABLE IF NOT EXISTS file ("
            "id TEXT PRIMARY KEY, name TEXT NOT NULL, type TEXT NOT NULL, size TEXT, "
            "source TEXT, tenant TEXT NOT NULL DEFAULT 'default', favorite INTEGER NOT NULL DEFAULT 0, "
            "accessed_at TEXT, created_at TEXT NOT NULL)"
        )
        _db_exec(self._conn, 
            "CREATE TABLE IF NOT EXISTS folder ("
            "id TEXT PRIMARY KEY, name TEXT NOT NULL, tenant TEXT NOT NULL DEFAULT 'default', created_at TEXT NOT NULL)"
        )
        # 兼容旧库：folder 补 tenant 列（决定账 #17 租户隔离；旧数据回填 default = 平台总部）
        try:
            _db_exec(self._conn, "ALTER TABLE folder ADD COLUMN tenant TEXT NOT NULL DEFAULT 'default'")
        except Exception:
            pass
        # 决定账 #55 阶段2：资料库按人私有 + 租户内共享
        try:
            _db_exec(self._conn, "ALTER TABLE folder ADD COLUMN owner_account_id TEXT NOT NULL DEFAULT ''")
        except Exception:
            pass
        try:
            _db_exec(self._conn, "ALTER TABLE folder ADD COLUMN shared INTEGER NOT NULL DEFAULT 0")
        except Exception:
            pass
        # R11: 子文件夹支持（parent_id）
        try:
            _db_exec(self._conn, "ALTER TABLE folder ADD COLUMN parent_id TEXT DEFAULT NULL")
        except Exception:
            pass
        try:
            _db_exec(self._conn, "ALTER TABLE file ADD COLUMN shared INTEGER NOT NULL DEFAULT 0")
        except Exception:
            pass
        # 兼容旧库：追加 favorite / accessed_at 列
        try:
            _db_exec(self._conn, "ALTER TABLE file ADD COLUMN favorite INTEGER NOT NULL DEFAULT 0")
        except Exception:
            pass
        try:
            _db_exec(self._conn, "ALTER TABLE file ADD COLUMN accessed_at TEXT")
        except Exception:
            pass
        try:
            _db_exec(self._conn, "ALTER TABLE file ADD COLUMN folder_id TEXT")
        except Exception:
            pass
        try:
            _db_exec(self._conn, "ALTER TABLE file ADD COLUMN size_bytes INTEGER NOT NULL DEFAULT 0")
        except Exception:
            pass
        try:
            _db_exec(self._conn, "ALTER TABLE file ADD COLUMN owner_account_id TEXT")
        except Exception:
            pass
        try:
            _db_exec(self._conn, "ALTER TABLE file ADD COLUMN content_hash TEXT")
        except Exception:
            pass
        self._conn.commit()

    def _row(self, r) -> dict:
        return {
            "id": r["id"], "name": r["name"], "type": r["type"], "size": r["size"],
            "size_bytes": r["size_bytes"] if "size_bytes" in r.keys() else 0,
            "source": r["source"], "tenant": r["tenant"],
            "owner_account_id": r["owner_account_id"] if "owner_account_id" in r.keys() else "",
            "shared": bool(r["shared"]) if "shared" in r.keys() else False,
            "content_hash": r["content_hash"] if "content_hash" in r.keys() else None,
            "favorite": bool(r["favorite"]), "accessed_at": r["accessed_at"],
            "folder_id": r["folder_id"] if "folder_id" in r.keys() else None,
            "created_at": r["created_at"],
        }

    def define(self, name: str, type: str, size: str = "", source: str = "", tenant: str = "default", owner_account_id: str = "", size_bytes: int = 0) -> dict:
        fid = str(uuid.uuid4())
        now = now_iso()
        _db_exec(self._conn, 
            "INSERT INTO file (id, name, type, size, source, tenant, favorite, accessed_at, created_at, owner_account_id, size_bytes) "
            "VALUES (?, ?, ?, ?, ?, ?, 0, ?, ?, ?, ?)",
            (fid, name, type, size, source, tenant, now, now, owner_account_id, size_bytes),
        )
        self._conn.commit()
        return self._row(_db_fetchone(self._conn, "SELECT * FROM file WHERE id=?", (fid,)))

    def _init_shares(self) -> None:
        _db_exec(self._conn,
            "CREATE TABLE IF NOT EXISTS file_share ("
            "file_id TEXT NOT NULL, recipient_id TEXT NOT NULL, granted_at TEXT NOT NULL, "
            "PRIMARY KEY (file_id, recipient_id))"
        )
        self._conn.commit()

    def grant_share(self, file_id: str, recipient_ids: list[str]) -> None:
        self._init_shares()
        for rid in dict.fromkeys(recipient_ids):
            _db_exec(self._conn,
                "INSERT OR IGNORE INTO file_share (file_id, recipient_id, granted_at) VALUES (?, ?, ?)",
                (file_id, rid, now_iso()))
        self._conn.commit()

    def revoke_share(self, file_id: str) -> None:
        self._init_shares()
        _db_exec(self._conn, "DELETE FROM file_share WHERE file_id=?", (file_id,))
        self._conn.commit()

    def shared_with(self, file_id: str) -> list[str]:
        self._init_shares()
        rows = _db_fetchall(self._conn, "SELECT recipient_id FROM file_share WHERE file_id=?", (file_id,))
        return [r["recipient_id"] for r in rows]

    def get(self, fid: str) -> dict | None:
        r = _db_fetchone(self._conn, "SELECT * FROM file WHERE id=?", (fid,))
        return self._row(r) if r and self.lifecycle(fid)["lifecycle"] not in ("trashed", "expired") else None

    def has_visible_saved_files(self, tenant: str, owner_account_id: str) -> bool:
        """Bounded catalog availability; mirror saved/private/shared discovery."""
        if not tenant or not owner_account_id:
            return False
        return _db_fetchone(self._conn,
            "SELECT 1 FROM file WHERE tenant=? AND (owner_account_id=? OR shared=1) "
            "AND id NOT IN (SELECT file_id FROM file_lifecycle WHERE lifecycle!='saved') LIMIT 1",
            (tenant, owner_account_id)) is not None

    def list_all(self, tenant: str = "default", favorite_only: bool = False, recent_only: bool = False) -> list[dict]:
        """全部文件 / 仅收藏 / 仅最近使用（accessed_at 有值且最近，按访问时间降序）。按租户隔离。"""
        if favorite_only:
            rows = _db_fetchall(self._conn, "SELECT * FROM file WHERE tenant=? AND favorite=1 ORDER BY created_at DESC", (tenant,))
        elif recent_only:
            rows = _db_fetchall(self._conn, 
                "SELECT * FROM file WHERE tenant=? AND accessed_at IS NOT NULL ORDER BY accessed_at DESC LIMIT 20", (tenant,)
            )
        else:
            rows = _db_fetchall(self._conn, "SELECT * FROM file WHERE tenant=? ORDER BY created_at DESC", (tenant,))
        return [self._row(r) for r in rows if self.lifecycle(r["id"])["lifecycle"] == "saved"]

    def search(self, q: str, tenant: str = "default") -> list[dict]:
        rows = _db_fetchall(self._conn, 
            "SELECT * FROM file WHERE id NOT IN (SELECT file_id FROM file_lifecycle WHERE lifecycle!='saved') AND tenant=? AND name LIKE ? ORDER BY created_at DESC", (tenant, f"%{q}%")
        )
        return [self._row(r) for r in rows if self.lifecycle(r["id"])["lifecycle"] == "saved"]

    def find_by_name(self, name: str, tenant: str = "default", owner_account_id: str = "") -> dict | None:
        """按文件名精确查找（同名取最近上传的一条）。决定账 #55：owner 私有 + 共享；owner 为空则不加该过滤（向后兼容）。"""
        if owner_account_id:
            row = _db_fetchone(self._conn, 
                "SELECT * FROM file WHERE id NOT IN (SELECT file_id FROM file_lifecycle WHERE lifecycle!='saved') AND tenant=? AND name=? AND (owner_account_id=? OR shared=1) ORDER BY created_at DESC LIMIT 1",
                (tenant, name, owner_account_id)
            )
        else:
            row = _db_fetchone(self._conn, 
                "SELECT * FROM file WHERE id NOT IN (SELECT file_id FROM file_lifecycle WHERE lifecycle!='saved') AND tenant=? AND name = ? ORDER BY created_at DESC LIMIT 1", (tenant, name)
            )
        return self._row(row) if row else None

    def find_by_hash(self, content_hash: str, tenant: str = "default", owner_account_id: str = "", *, policy: str | None = None) -> dict | None:
        """账号内去重；入库用途可限定现有受管原件，不改普通文件用途。"""
        if policy not in (None, 'excel-intake'):
            raise ValueError('invalid_upload_purpose')
        if not content_hash:
            return None
        query = "SELECT * FROM file WHERE id NOT IN (SELECT file_id FROM file_lifecycle WHERE lifecycle IN ('trashed','expired')) AND tenant=? AND owner_account_id=? AND content_hash=?"
        parameters = [tenant, owner_account_id, content_hash]
        if policy is not None:
            query += " AND id IN (SELECT file_id FROM file_lifecycle WHERE policy=?)"
            parameters.append(policy)
        row = _db_fetchone(self._conn, query + " ORDER BY created_at ASC LIMIT 1", parameters)
        return self._row(row) if row else None

    def set_favorite(self, fid: str, on: bool) -> dict | None:
        if self.get(fid) is None:
            return None
        _db_exec(self._conn, "UPDATE file SET favorite=? WHERE id=?", (1 if on else 0, fid))
        self._conn.commit()
        return self.get(fid)

    def set_file_folder(self, fid: str, folder_id: str | None, tenant: str = "", owner_account_id: str = "") -> dict | None:
        """把文件移入/移出文件夹（folder_id=None 移出到根目录）。决定账 #55 复验反例④：校验目标目录本租户 + owner/shared。"""
        if self.get(fid) is None:
            return None
        if folder_id is not None:
            # 目标目录必须存在、同租户、且当前账号有权使用（owner 或 shared）
            f = _db_fetchone(self._conn, "SELECT * FROM folder WHERE id=? AND tenant=?", (folder_id, tenant))
            if f is None:
                return None
            if owner_account_id and f["owner_account_id"] and f["owner_account_id"] != owner_account_id and not f["shared"]:
                return None
        _db_exec(self._conn, "UPDATE file SET folder_id=? WHERE id=?", (folder_id, fid))
        self._conn.commit()
        return self.get(fid)

    def list_files(self, tenant: str = "default", folder_id: str | None = None, favorite_only: bool = False, recent_only: bool = False, q: str | None = None, owner_account_id: str = "", include_intake: bool = False) -> list[dict]:
        """按文件夹 + 收藏/最近 + 名称搜索组合列出文件。决定账 #55 阶段2：owner 私有 + 租户内共享（shared=1）。"""
        clauses: list[str] = ["tenant=?", "(owner_account_id=? OR shared=1)"]
        params: list[str] = [tenant, owner_account_id]
        if favorite_only:
            clauses.append("favorite=1")
        if recent_only:
            clauses.append("accessed_at IS NOT NULL")
        if folder_id is None:
            clauses.append("folder_id IS NULL")
        else:
            clauses.append("folder_id=?")
            params.append(folder_id)
        if q:
            clauses.append("name LIKE ?")
            params.append(f"%{q}%")
        where = " WHERE " + " AND ".join(clauses)
        order = "accessed_at DESC" if recent_only else "created_at DESC"
        rows = _db_fetchall(self._conn, f"SELECT * FROM file{where} ORDER BY {order}", params)
        result = []
        for r in rows:
            state = self.lifecycle(r["id"])
            intake = (include_intake and r["owner_account_id"] == owner_account_id
                      and state.get("policy") == "excel-intake" and state["lifecycle"] == "temporary"
                     )
            if state["lifecycle"] == "saved" or intake:
                item = self._row(r)
                if include_intake:
                    item.update(lifecycle=state["lifecycle"], expires_at=state.get("expires_at"))
                result.append(item)
        return result

    def set_shared(self, fid: str, shared: bool, tenant: str, owner_account_id: str) -> dict | None:
        """决定账 #55 阶段2：标记文件为本租户共享/取消共享（仅 owner 可操作）。"""
        r = _db_fetchone(self._conn, "SELECT id FROM file WHERE id=? AND tenant=? AND owner_account_id=?",
                     (fid, tenant, owner_account_id))
        if r is None:
            return None
        _db_exec(self._conn, "UPDATE file SET shared=? WHERE id=?", (1 if shared else 0, fid))
        self._conn.commit()
        return self.get(fid)

    def migrate_orphan_ownership(self) -> int:
        """决定账 #55 复验反例⑤：空 owner 旧文件/目录明确转「租户内共享」（不盲目归任一账号）。返回迁移数。"""
        n = 0
        for table in ("file", "folder"):
            cur = _db_exec(self._conn,
                f"UPDATE {table} SET shared=1 WHERE (owner_account_id='' OR owner_account_id IS NULL) AND shared=0")
            n += cur.rowcount
        self._conn.commit()
        return n

    def touch(self, fid: str) -> dict | None:
        """标记最近使用（打开 / 加入对话时调用）。"""
        if self.get(fid) is None or not self.access_file(fid):
            return None
        _db_exec(self._conn, "UPDATE file SET accessed_at=? WHERE id=?", (now_iso(), fid))
        self._conn.commit()
        return self.get(fid)

    def update_size(self, fid: str, size: str, size_bytes: int, content_hash: str | None = None) -> dict | None:
        """回写文件大小与内容哈希（流式上传后统计）。"""
        if self.get(fid) is None:
            return None
        _db_exec(self._conn, "UPDATE file SET size=?, size_bytes=?, content_hash=? WHERE id=?",
                 (size, size_bytes, content_hash, fid))
        self._conn.commit()
        return self.get(fid)

    def delete(self, fid: str) -> bool:
        if self.get(fid) is None:
            return False
        _db_exec(self._conn, "DELETE FROM file WHERE id=?", (fid,))
        self._conn.commit()
        return True

    # ---------- 目录（文件夹） ----------

    def create_folder(self, name: str, tenant: str = "default", owner_account_id: str = "", parent_id: str | None = None) -> dict:
        fid = str(uuid.uuid4())
        now = now_iso()
        _db_exec(self._conn, "INSERT INTO folder (id, name, tenant, owner_account_id, parent_id, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                 (fid, name, tenant, owner_account_id, parent_id, now))
        self._conn.commit()
        return {"id": fid, "name": name, "tenant": tenant, "owner_account_id": owner_account_id, "parent_id": parent_id, "shared": 0, "created_at": now}

    def list_folders(self, tenant: str = "default", owner_account_id: str = "") -> list[dict]:
        """决定账 #55 阶段2：按 owner 私有 + 租户内共享。owner 为空 = 平台管理员看全部（向后兼容）。"""
        if owner_account_id:
            rows = _db_fetchall(self._conn,
                "SELECT * FROM folder WHERE tenant=? AND (owner_account_id=? OR shared=1) ORDER BY created_at",
                (tenant, owner_account_id))
        else:
            rows = _db_fetchall(self._conn, "SELECT * FROM folder WHERE tenant=? ORDER BY created_at", (tenant,))
        return [dict(r) for r in rows]

    def get_folder(self, fid: str) -> dict | None:
        r = _db_fetchone(self._conn, "SELECT * FROM folder WHERE id=?", (fid,))
        return dict(r) if r else None

    def set_folder_shared(self, fid: str, shared: bool, tenant: str, owner_account_id: str) -> dict | None:
        """决定账 #55 阶段2：标记目录为本租户共享/取消共享（仅 owner）。"""
        if _db_fetchone(self._conn, "SELECT id FROM folder WHERE id=? AND tenant=? AND owner_account_id=?",
                    (fid, tenant, owner_account_id)) is None:
            return None
        _db_exec(self._conn, "UPDATE folder SET shared=? WHERE id=?", (1 if shared else 0, fid))
        self._conn.commit()
        return self.get_folder(fid)

    def rename_folder(self, fid: str, name: str, tenant: str = "default", owner_account_id: str | None = None) -> dict | None:
        """决定账 #55：owner 校验（非 owner 不可改名）。owner_account_id=None 表示仅按 tenant（向后兼容/平台管理员）。"""
        if owner_account_id is not None:
            if _db_fetchone(self._conn, "SELECT id FROM folder WHERE id=? AND tenant=? AND owner_account_id=?",
                        (fid, tenant, owner_account_id)) is None:
                return None
        elif _db_fetchone(self._conn, "SELECT id FROM folder WHERE id=? AND tenant=?", (fid, tenant)) is None:
            return None
        _db_exec(self._conn, "UPDATE folder SET name=? WHERE id=?", (name, fid))
        self._conn.commit()
        r = _db_fetchone(self._conn, "SELECT * FROM folder WHERE id=?", (fid,))
        return dict(r)

    def has_child_folders(self, fid: str) -> bool:
        """R11-V02：目录是否存在子目录。"""
        return _db_fetchone(self._conn, "SELECT id FROM folder WHERE parent_id=? LIMIT 1", (fid,)) is not None

    def delete_folder(self, fid: str, tenant: str = "default", owner_account_id: str | None = None) -> bool:
        """决定账 #55：owner 校验（非 owner 不可删）。owner_account_id=None 表示仅按 tenant（向后兼容/平台管理员）。

        R11-V02：调用方需先 has_child_folders 拒绝有子目录的删除，避免留下孤儿；
        本方法不擅自级联删除子目录或文件。
        """
        if owner_account_id is not None:
            if _db_fetchone(self._conn, "SELECT id FROM folder WHERE id=? AND tenant=? AND owner_account_id=?",
                        (fid, tenant, owner_account_id)) is None:
                return False
        elif _db_fetchone(self._conn, "SELECT id FROM folder WHERE id=? AND tenant=?", (fid, tenant)) is None:
            return False
        # 删除目录只移除分类关系，文件本身必须留在资料库根目录。
        _db_exec(self._conn, "UPDATE file SET folder_id=NULL WHERE folder_id=? AND tenant=?", (fid, tenant))
        _db_exec(self._conn, "DELETE FROM folder WHERE id=?", (fid,))
        self._conn.commit()
        return True

