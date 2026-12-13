"""`StorageControlStore`：从 store.py 拆分（2026-11-11），行为未变。"""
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
    _parse_size_bytes,
)

from ..file_lifecycle import FileLifecycle  # noqa: F401 基类

class StorageControlStore:
    """存储控制（§28 / 自动化任务交接 §3）：资料库 + 运行记录 每用户数量/容量配额 + 定期删除。

    计量单位：每个 (tenant_id, owner_account_id) 分开计算，不误做租户合计。
    配置写入需 platform:admin；查询/成果预览/下载/定时处理保持可信身份隔离。
    """

    _DEFAULT = {
        "library": {"count_limit": None, "size_limit_bytes": None},  # None = 显式不限
        "run_records": {
            "count_limit": None,
            "size_limit_bytes": None,
            "cleanup_enabled": False,  # 默认关闭
            "retention_days": 90,
        },
    }

    def __init__(self, db_path: Path | str = DB_PATH):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False, isolation_level=None)
        self._conn.row_factory = sqlite3.Row
        self._init()

    def _init(self) -> None:
        _db_exec(self._conn,
            "CREATE TABLE IF NOT EXISTS storage_control_config ("
            "tenant_id TEXT NOT NULL DEFAULT '', key TEXT NOT NULL, value TEXT NOT NULL, "
            "PRIMARY KEY (tenant_id, key))"
        )
        # 资料库文件补 owner_account_id（每用户计量；空=未归属，不误归管理员）
        try:
            _db_exec(self._conn, "ALTER TABLE file ADD COLUMN owner_account_id TEXT NOT NULL DEFAULT ''")
        except Exception:
            pass
        self._conn.commit()
        self._migrate_tenant()

    def _migrate_tenant(self) -> None:
        """决定账 #55：旧库单列 key 主键 → 复合主键。旧 'default' 行归平台默认（tenant_id=''）。"""
        cols = [r[1] for r in _db_exec(self._conn, "PRAGMA table_info(storage_control_config)").fetchall()]
        if "tenant_id" in cols:
            return
        _db_exec(self._conn, "ALTER TABLE storage_control_config RENAME TO storage_control_config_old")
        _db_exec(self._conn,
            "CREATE TABLE storage_control_config ("
            "tenant_id TEXT NOT NULL DEFAULT '', key TEXT NOT NULL, value TEXT NOT NULL, "
            "PRIMARY KEY (tenant_id, key))"
        )
        _db_exec(self._conn,
            "INSERT INTO storage_control_config (tenant_id, key, value) SELECT '', key, value FROM storage_control_config_old"
        )
        _db_exec(self._conn, "DROP TABLE storage_control_config_old")
        self._conn.commit()

    _KEY = "default"

    def _deep_merge_default(self, cfg: dict) -> dict:
        out = json.loads(json.dumps(self._DEFAULT))
        for section in ("library", "run_records"):
            if isinstance(cfg.get(section), dict):
                out[section].update(cfg[section])
        return out

    def get_config(self, tenant: str = "") -> dict:
        """按租户取配置。决定账 #55 复验阻断7：租户首次读取时复制平台默认为独立快照，平台默认后续更新不覆盖已复制租户。"""
        r = _db_exec(self._conn, "SELECT value FROM storage_control_config WHERE tenant_id=? AND key=?", (tenant, self._KEY)).fetchone()
        if r is None and tenant:
            base = _db_exec(self._conn, "SELECT value FROM storage_control_config WHERE tenant_id='' AND key=?", (self._KEY,)).fetchone()
            snapshot = self._deep_merge_default(json.loads(base["value"])) if base else json.loads(json.dumps(self._DEFAULT))
            _db_exec(self._conn,
                "INSERT INTO storage_control_config (tenant_id, key, value) VALUES (?, ?, ?)",
                (tenant, self._KEY, json.dumps(snapshot, ensure_ascii=False)))
            self._conn.commit()
            return snapshot
        if r is None:
            return json.loads(json.dumps(self._DEFAULT))
        return self._deep_merge_default(json.loads(r["value"]))

    def list_cleanup_configs(self) -> list[dict]:
        """只列出已保存且开启定期删除的租户配置；平台模板不参与清理。"""
        out: list[dict] = []
        try:
            rows = _db_exec(self._conn,
                "SELECT tenant_id, value FROM storage_control_config WHERE key=? AND tenant_id<>''",
                (self._KEY,)).fetchall()
        except Exception:
            return out
        for row in rows:
            tid = row["tenant_id"]
            if not tid.strip():
                continue
            cfg = self._deep_merge_default(json.loads(row["value"]))
            if ((cfg.get("run_records") or {}).get("cleanup_enabled")):
                out.append({"tenant": tid, "cfg": cfg})
        return out

    def set_config(self, cfg: dict, tenant: str = "") -> dict:
        _db_exec(self._conn,
            "INSERT INTO storage_control_config (tenant_id, key, value) VALUES (?, ?, ?) "
            "ON CONFLICT(tenant_id, key) DO UPDATE SET value=excluded.value",
            (tenant, self._KEY, json.dumps(cfg, ensure_ascii=False)),
        )
        self._conn.commit()
        return self.get_config(tenant)

    def _usage(self, table: str, tenant: str, owner: str, size_col: str) -> dict:
        """按 (tenant, owner) 统计某表记录数与容量（字节）。size 解析失败按 0 计。"""
        rows = _db_exec(self._conn,
            f"SELECT COUNT(*) AS c, {size_col} AS s FROM {table} WHERE tenant=? AND owner_account_id=?",
            (tenant, owner),
        ).fetchall()
        count = 0
        size = 0
        for r in rows:
            count += int(r["c"] or 0)
            try:
                size += int(r["s"] or 0)
            except (TypeError, ValueError):
                pass
        return {"count": count, "size_bytes": size}

    def library_usage(self, tenant: str, owner: str) -> dict:
        """资料库：统计本人文件与私有数据集实际/预留容量；旧文件大小沿原解析兼容。"""
        rows = _db_exec(self._conn,
            "SELECT size, size_bytes FROM file WHERE tenant=? AND owner_account_id=?" + (" AND id NOT IN (SELECT file_id FROM file_lifecycle WHERE lifecycle='expired')" if self._conn.execute("SELECT 1 FROM sqlite_master WHERE name='file_lifecycle'").fetchone() else ""),
            (tenant, owner),
        ).fetchall()
        count = len(rows)
        size = 0
        for r in rows:
            sb = r["size_bytes"] if "size_bytes" in r.keys() else 0
            try:
                sb = int(sb or 0)
            except (TypeError, ValueError):
                sb = 0
            size += sb if sb > 0 else _parse_size_bytes(r["size"])
        from ..library_datasets import dataset_reservations
        reserved = dataset_reservations(self.db_path.resolve().parent / "datasets", tenant, owner)
        return {"count": count + reserved["count"], "size_bytes": size + reserved["size_bytes"]}

    def run_records_usage(self, tenant: str, owner: str) -> dict:
        """运行记录：按 (tenant, owner) 统计记录数与 UTF-8 字节容量（LENGTH(CAST(x AS BLOB)) 才是字节数）。"""
        rows = _db_exec(self._conn,
            "SELECT COUNT(*) AS c, COALESCE(SUM(LENGTH(CAST(input AS BLOB)) + LENGTH(CAST(output AS BLOB))),0) AS s "
            "FROM task_run_record WHERE tenant=? AND owner_account_id=?",
            (tenant, owner),
        ).fetchone()
        return {"count": int(rows["c"] or 0), "size_bytes": int(rows["s"] or 0)}

    def cleanup_expired(self, cfg: dict, now: str, tenant: str | None = None) -> dict:
        """只删除指定租户的到期已结束运行记录和资源查询记录。"""
        if not isinstance(tenant, str) or not tenant.strip():
            return {"deleted": 0, "reason": "tenant_required"}
        rr = cfg.get("run_records", {})
        if not rr.get("cleanup_enabled"):
            return {"deleted": 0, "reason": "cleanup_disabled"}
        try:
            days = int(rr.get("retention_days") or 0)
        except (TypeError, ValueError):
            days = 0
        if days <= 0:
            return {"deleted": 0, "reason": "invalid_retention"}
        # 截止点 = now - days（按 ISO 时间字符串比较；结束时间缺失的记录跳过）
        from datetime import datetime, timedelta, timezone as _tz
        try:
            dt = datetime.fromisoformat(now)
        except (TypeError, ValueError):
            dt = datetime.now(_tz.utc)
        cutoff = (dt - timedelta(days=days)).isoformat()
        runs = _db_exec(self._conn,
            "DELETE FROM task_run_record WHERE tenant = ? AND finished_at != '' AND finished_at < ? "
            "AND status NOT IN ('running','stopping')", (tenant, cutoff)).rowcount
        queries = _db_exec(self._conn,
            "DELETE FROM resource_query_record WHERE tenant = ? AND created_at < ?",
            (tenant, cutoff)).rowcount
        return {"deleted": runs, "query_deleted": queries, "cutoff": cutoff}

