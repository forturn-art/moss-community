"""`ContextConfigStore`：从 store.py 拆分（2026-11-11），行为未变。"""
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

class ContextConfigStore:
    """上下文管理配置（§22.2 / Ben 2026-09-17）：上下文容量、自动压缩比例、注入轮数。

    决定账 #55：按租户各一份。tenant='' 为平台默认模板；各租户未配置时回退平台默认。
    存主程序 DB；记忆后台编辑，前台只展示容量与占用（前后台隔离规则第 11 条）。
    配置写入需 platform:admin（任意租户）或 tenant:admin（本租户）。
    """

    _DEFAULT = {
        "context_window": 128_000,      # 上下文窗口（token），对话框显示容量
        "auto_compact_pct": 80,         # 占用达到该百分比自动压缩（token 触发，保留兼容）
        "auto_compact_enabled": True,   # 是否启用自动压缩
        "history_rounds": 10,           # 上下文注入轮数
        "auto_compact_min_msgs": 12,    # 距上次压缩新增多少条消息后再次自动压缩（条数触发）
        # M28-03：记忆个人开关与容量（前台个人偏好，后台运行限额）
        "memory_enabled": True,         # 记忆总开关
        "memory_auto_capture": True,    # 对话自动捕获
        "memory_tool_capture": True,    # 工具使用捕获
        "memory_capture_idle_seconds": 18000,  # 账号空闲5小时后合并自动学习
        "memory_compress_threshold": 2000,  # 自动压缩触发字数
        "memory_first_guide": True,     # 新用户首次引导
        # R12 闭环：各层注入字数上限（默认与 memory_learning._LIMITS 一致）
        "memory_custom_limit": 1000,    # 自定义指令注入上限
        "memory_style_limit": 500,      # 写作风格注入上限
        "memory_auto_limit": 2000,      # 自动记忆注入上限
        "memory_project_context_limit": 800,  # 项目核心文档注入上限
    }

    _KEY = "default"

    def __init__(self, db_path: Path | str = DB_PATH, *, plugin_defaults=None):
        supplied = {} if plugin_defaults is None else plugin_defaults
        if (not isinstance(supplied, dict) or len(supplied) > 128
                or any(not isinstance(key, str) or not key or len(key) > 128 for key in supplied)
                or set(supplied).intersection(type(self)._DEFAULT)):
            raise ValueError('invalid_plugin_config_defaults')
        try:
            raw_defaults = json.dumps(supplied, ensure_ascii=False, allow_nan=False)
        except (TypeError, ValueError):
            raise ValueError('invalid_plugin_config_defaults') from None
        if len(raw_defaults.encode('utf-8')) > 65536:
            raise ValueError('invalid_plugin_config_defaults')
        self._DEFAULT = {**type(self)._DEFAULT, **json.loads(raw_defaults)}
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False, isolation_level=None)
        self._conn.row_factory = sqlite3.Row
        self._init()
        self._migrate_tenant()

    def _init(self) -> None:
        _db_exec(self._conn,
            "CREATE TABLE IF NOT EXISTS context_config ("
            "tenant_id TEXT NOT NULL DEFAULT '', key TEXT NOT NULL, value TEXT NOT NULL, "
            "PRIMARY KEY (tenant_id, key))"
        )
        self._conn.commit()

    def _migrate_tenant(self) -> None:
        """决定账 #55：旧库单列 key 主键 → 复合主键。旧 'default' 行归平台默认（tenant_id=''）。"""
        cols = [r[1] for r in _db_fetchall(self._conn, "PRAGMA table_info(context_config)")]
        if "tenant_id" in cols:
            return
        # 重建表：key 主键 → (tenant_id, key) 复合主键，旧数据 tenant_id=''
        _db_exec(self._conn, "ALTER TABLE context_config RENAME TO context_config_old")
        _db_exec(self._conn,
            "CREATE TABLE context_config ("
            "tenant_id TEXT NOT NULL DEFAULT '', key TEXT NOT NULL, value TEXT NOT NULL, "
            "PRIMARY KEY (tenant_id, key))"
        )
        _db_exec(self._conn,
            "INSERT INTO context_config (tenant_id, key, value) SELECT '', key, value FROM context_config_old"
        )
        _db_exec(self._conn, "DROP TABLE context_config_old")
        self._conn.commit()

    def _merge(self, cfg: dict) -> dict:
        out = json.loads(json.dumps(self._DEFAULT))
        if isinstance(cfg, dict):
            for k, v in cfg.items():
                if k in out:
                    out[k] = v
        return out

    def get_config(self, tenant: str = "") -> dict:
        """按租户取配置。决定账 #55 复验阻断7：租户首次读取时复制平台默认为独立快照，平台默认后续更新不覆盖已复制租户。"""
        r = _db_fetchone(self._conn, "SELECT value FROM context_config WHERE tenant_id=? AND key=?", (tenant, self._KEY))
        if r is None and tenant:
            # 首次访问：复制平台默认（或内置默认）为租户独立快照
            base = _db_fetchone(self._conn, "SELECT value FROM context_config WHERE tenant_id='' AND key=?", (self._KEY,))
            snapshot = self._merge(json.loads(base["value"])) if base else json.loads(json.dumps(self._DEFAULT))
            _db_exec(self._conn,
                "INSERT INTO context_config (tenant_id, key, value) VALUES (?, ?, ?)",
                (tenant, self._KEY, json.dumps(snapshot, ensure_ascii=False)))
            self._conn.commit()
            return snapshot
        if r is None:
            return json.loads(json.dumps(self._DEFAULT))
        return self._merge(json.loads(r["value"]))

    def set_config(self, cfg: dict, tenant: str = "") -> dict:
        merged = {**self.get_config(tenant), **{k: v for k, v in (cfg or {}).items() if k in self._DEFAULT}}
        _db_exec(self._conn,
            "INSERT INTO context_config (tenant_id, key, value) VALUES (?, ?, ?) "
            "ON CONFLICT(tenant_id, key) DO UPDATE SET value=excluded.value",
            (tenant, self._KEY, json.dumps(merged, ensure_ascii=False)),
        )
        self._conn.commit()
        return self.get_config(tenant)

