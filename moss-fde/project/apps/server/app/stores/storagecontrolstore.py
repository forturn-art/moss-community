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
from ..store_base import *  # noqa: F401,F403
from ..store_base import _DB_LOCK  # noqa: F401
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
        """B5：列出**所有已开启定期删除**的租户配置，供调度循环按租户清理。

        返回 `[{"tenant": <租户id>, "cfg": <完整配置>}]`，平台默认租户为 `""`。
        ⚠️ 这是「租户级开关能真正生效」的关键：调度循环原只读平台默认，
        租户管理员开启后写的是自己的租户 id，永远读不到。
        无任何租户开启时返回空列表，调用方可整段跳过。
        """
        out: list[dict] = []
        try:
            rows = _db_exec(self._conn,
                "SELECT DISTINCT tenant_id FROM storage_control_config WHERE key=?",
                (self._KEY,)).fetchall()
        except Exception:
            return out
        seen: set[str] = set()
        for row in rows:
            tid = row["tenant_id"] or ""
            if tid in seen:
                continue
            seen.add(tid)
            cfg = self.get_config(tid)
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
        """定期删除到期已结束的运行记录。只清理成功/失败/停止等已结束记录，跳过运行中/时间缺失。

        B5：`tenant=None` 时按**全局**清理（保持既有调用方与测试的原行为）；
        传入租户时**只清该租户**——否则「某租户开启定期删除」会把别的租户的记录一起删掉。
        """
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
        cur = self._conn.cursor()
        _where = "finished_at != '' AND finished_at < ? AND status NOT IN ('running','stopping')"
        _params: tuple = (cutoff,)
        if tenant is not None:
            _where += " AND tenant = ?"
            _params = (cutoff, tenant)
        rows = _db_exec(self._conn,
            "SELECT id FROM task_run_record WHERE " + _where, _params,
        ).fetchall()
        ids = [r["id"] for r in rows]
        if ids:
            _db_exec(self._conn,
                f"DELETE FROM task_run_record WHERE id IN ({','.join('?' for _ in ids)})",
                tuple(ids),
            )
            self._conn.commit()
        # 资源查询记录（查询日志，2026-09-18 纳入同一保留期）：按 created_at 到期删除，防无限膨胀
        _qwhere = "created_at < ?"
        _qparams: tuple = (cutoff,)
        if tenant is not None:
            _qwhere += " AND tenant = ?"
            _qparams = (cutoff, tenant)
        qids = [r["id"] for r in _db_exec(self._conn,
            "SELECT id FROM resource_query_record WHERE " + _qwhere, _qparams).fetchall()]
        if qids:
            _db_exec(self._conn,
                f"DELETE FROM resource_query_record WHERE id IN ({','.join('?' for _ in qids)})",
                tuple(qids),
            )
            self._conn.commit()
        return {"deleted": len(ids), "query_deleted": len(qids), "cutoff": cutoff}

