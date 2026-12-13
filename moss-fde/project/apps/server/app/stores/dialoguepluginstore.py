"""`DialoguePluginStore`：从 store.py 拆分（2026-11-11），行为未变。"""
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

class DialoguePluginStore:
    """对话控制插件配置 · SQLite 存储（plugin_type -> config JSON）。旧表保留默认；单位覆盖复用公开 plugin_settings 表。"""

    def __init__(self, db_path: Path | str = DB_PATH):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False, isolation_level=None)
        self._conn.row_factory = sqlite3.Row
        self._init()
        from ..plugin_settings import PluginSettingsStore
        self._tenant_settings = PluginSettingsStore(self.db_path)

    def _init(self) -> None:
        _db_exec(self._conn, 
            "CREATE TABLE IF NOT EXISTS dialogue_plugin_config ("
            "plugin_type TEXT PRIMARY KEY, config TEXT NOT NULL)"
        )
        self._conn.commit()

    def get(self, plugin_type: str) -> dict | None:
        r = _db_exec(self._conn, 
            "SELECT config FROM dialogue_plugin_config WHERE plugin_type=?", (plugin_type,)
        ).fetchone()
        return json.loads(r["config"]) if r else None

    def set(self, plugin_type: str, config: dict) -> dict:
        _db_exec(self._conn, 
            "INSERT INTO dialogue_plugin_config (plugin_type, config) VALUES (?, ?) "
            "ON CONFLICT(plugin_type) DO UPDATE SET config=excluded.config",
            (plugin_type, json.dumps(config, ensure_ascii=False)),
        )
        self._conn.commit()
        return self.get(plugin_type) or {}


    @staticmethod
    def _trusted_tenant(tenant_id):
        if not isinstance(tenant_id, str) or not tenant_id.strip():
            raise ValueError('trusted_tenant_required')
        return tenant_id

    def state_for_tenant(self, plugin_type: str, tenant_id: str) -> dict:
        tenant_id = self._trusted_tenant(tenant_id)
        with self._tenant_settings.lock:
            baseline = self.get(plugin_type)
            override = self._tenant_settings.get(tenant_id, plugin_type)
            return {'config': {**(baseline or {}), **(override or {})},
                    'revision': self._tenant_settings.get_revision(tenant_id, plugin_type),
                    'source': 'tenant' if override is not None else 'legacy_defaults' if baseline is not None else 'manifest_defaults',
                    'configured': override is not None}

    def get_for_tenant(self, plugin_type: str, tenant_id: str) -> dict:
        return self.state_for_tenant(plugin_type, tenant_id)['config']

    def set_for_tenant(self, plugin_type: str, tenant_id: str, config: dict) -> dict:
        tenant_id = self._trusted_tenant(tenant_id)
        with self._tenant_settings.lock:
            current = self._tenant_settings.get(tenant_id, plugin_type) or {}
            revision = self._tenant_settings.get_revision(tenant_id, plugin_type)
            self._tenant_settings.upsert(tenant_id, plugin_type, {**current, **config}, revision + 1)
            return self.get_for_tenant(plugin_type, tenant_id)

