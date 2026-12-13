"""maintenance：智能会话运行配置（三个执行预算 + 高级收尾预留），按租户版本化保存。

宿主执行策略，独立 conversation_runtime 记录/命名空间，不塞进个人记忆或插件私有库。
决定账 #55：按租户各一份，tenant='' 为平台默认模板；各租户未配置时回退默认。
版本原子保存：每次 PUT 递增 revision，旧 expected_revision 保存抛 RevisionConflict（API 转 409）。
max_rounds 只读，不开放编辑。
"""
from __future__ import annotations

import json
import sqlite3
import threading
from pathlib import Path

from .store import DB_PATH, _db_exec, now_iso
from .execution_modes import DEFAULT_EXECUTION_MODES, MODE_IDS, validate_mode_config, read_mode_config


class RevisionConflict(Exception):
    """配置已被其他人修改，需要重读后合并；由 API 层转 409。"""


class ConversationRuntimeStore:
    _DEFAULTS = {
        "query_budget_s": 180,          # 普通问答与查询
        "text_budget_s": 350,           # 纯文本成稿
        "office_budget_s": 300,         # Word/Excel 成稿
        "final_reply_reserve_s": 36,    # 收尾预留上限（高级）
        "execution_modes": DEFAULT_EXECUTION_MODES,
        "max_rounds": 24,               # 最多循环轮数（只读）
    }
    _LIMITS = {
        "query_budget_s": (30, 350),
        "text_budget_s": (30, 350),
        "office_budget_s": (30, 350),
        "final_reply_reserve_s": (1, 36),
    }
    _EDITABLE = ("query_budget_s", "text_budget_s", "office_budget_s", "final_reply_reserve_s")

    def __init__(self, db_path: Path | str = DB_PATH):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False, isolation_level=None)
        self._conn.row_factory = sqlite3.Row
        self._lock = threading.RLock()
        self._init()

    def _init(self) -> None:
        with self._lock:
            _db_exec(self._conn,
                "CREATE TABLE IF NOT EXISTS conversation_runtime_config ("
                "tenant_id TEXT NOT NULL DEFAULT '', value TEXT NOT NULL, "
                "revision INTEGER NOT NULL DEFAULT 1, updated_at TEXT NOT NULL DEFAULT '', "
                "PRIMARY KEY (tenant_id))"
            )
            _db_exec(self._conn,
                "CREATE TABLE IF NOT EXISTS conversation_execution_mode_preference ("
                "tenant_id TEXT NOT NULL, account_id TEXT NOT NULL, conversation_id TEXT NOT NULL, "
                "execution_mode TEXT NOT NULL, revision INTEGER NOT NULL, "
                "PRIMARY KEY (tenant_id, account_id, conversation_id))")
            self._conn.commit()

    def _merge(self, cfg: dict) -> dict:
        out = json.loads(json.dumps(self._DEFAULTS))
        if isinstance(cfg, dict):
            for k in self._DEFAULTS:
                if k in cfg and type(cfg[k]) is int:
                    out[k] = cfg[k]
        if isinstance(cfg, dict) and "execution_modes" in cfg:
            out["execution_modes"] = read_mode_config(cfg["execution_modes"])
        return out

    def get(self, tenant: str = "") -> dict:
        with self._lock:
            r = _db_exec(self._conn,
                "SELECT value, revision, updated_at FROM conversation_runtime_config WHERE tenant_id=?",
                (tenant,)).fetchone()
        values = self._merge(json.loads(r["value"])) if r else json.loads(json.dumps(self._DEFAULTS))
        return {
            "values": values,
            "defaults": json.loads(json.dumps(self._DEFAULTS)),
            "limits": json.loads(json.dumps(self._LIMITS)),
            "revision": (r["revision"] if r else 1),
            "updated_at": (r["updated_at"] if r else ""),
            "effective_from": "next_turn",
        }

    def get_values(self, tenant: str = "") -> dict:
        """运行时消费入口：返回三个预算、收尾预留与只读轮数。"""
        return self.get(tenant)["values"]

    def put(self, values: dict, tenant: str = "", expected_revision: int | None = None) -> dict:
        with self._lock:
            cur = self.get(tenant)
            if expected_revision is not None and expected_revision != cur["revision"]:
                raise RevisionConflict()
            merged = {**cur["values"], **{k: v for k, v in (values or {}).items() if k in self._EDITABLE}}
            for k in self._EDITABLE:
                v = merged[k]
                low, high = self._LIMITS[k]
                if type(v) is not int or not low <= v <= high:
                    raise ValueError(f"{k} 必须为 {low} 至 {high} 的整数")
            if "execution_modes" in (values or {}):
                merged["execution_modes"] = validate_mode_config(values["execution_modes"])
            new_rev = cur["revision"] + 1
            _db_exec(self._conn,
                "INSERT INTO conversation_runtime_config (tenant_id, value, revision, updated_at) VALUES (?, ?, ?, ?) "
                "ON CONFLICT(tenant_id) DO UPDATE SET value=excluded.value, revision=excluded.revision, updated_at=excluded.updated_at",
                (tenant, json.dumps(merged, ensure_ascii=False), new_rev, now_iso()))
            self._conn.commit()
            return self.get(tenant)

    def get_mode_preference(self, tenant: str, account: str, conversation_id: str) -> dict:
        with self._lock:
            row = _db_exec(self._conn,
                "SELECT execution_mode, revision FROM conversation_execution_mode_preference "
                "WHERE tenant_id=? AND account_id=? AND conversation_id=?",
                (tenant, account, conversation_id)).fetchone()
        return {"execution_mode": row["execution_mode"] if row and row["execution_mode"] in MODE_IDS else None,
                "revision": row["revision"] if row else 0}

    def put_mode_preference(self, tenant: str, account: str, conversation_id: str, mode: str, expected_revision: int) -> dict:
        if not all(isinstance(v, str) and v for v in (tenant, account, conversation_id)):
            raise ValueError("会话偏好缺可信身份")
        if mode not in MODE_IDS:
            raise ValueError("未知执行方式")
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                if mode not in self.get(tenant)["values"]["execution_modes"]["enabled"]:
                    raise ValueError("执行方式已停用")
                current = self.get_mode_preference(tenant, account, conversation_id)
                if type(expected_revision) is not int or expected_revision != current["revision"]:
                    raise RevisionConflict()
                _db_exec(self._conn,
                    "INSERT INTO conversation_execution_mode_preference VALUES (?, ?, ?, ?, ?) "
                    "ON CONFLICT(tenant_id,account_id,conversation_id) DO UPDATE SET "
                    "execution_mode=excluded.execution_mode,revision=excluded.revision",
                    (tenant, account, conversation_id, mode, current["revision"] + 1))
                self._conn.commit()
            except Exception:
                self._conn.rollback()
                raise
            return self.get_mode_preference(tenant, account, conversation_id)


_store = None
_store_lock = threading.Lock()


def conversation_runtime_store() -> ConversationRuntimeStore:
    global _store
    if _store is None:
        with _store_lock:
            if _store is None:
                _store = ConversationRuntimeStore(DB_PATH)
    return _store
