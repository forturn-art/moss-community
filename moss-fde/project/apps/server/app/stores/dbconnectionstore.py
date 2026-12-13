"""`DbConnectionStore`：从 store.py 拆分（2026-11-11），行为未变。"""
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

class DbConnectionStore:
    """数据库连接安全闸门（S3 骨架 · 决定账 #46）。

    所有查库必须走 SQL 网关入口（/api/v1/sql/execute），本 Store 管理：
    - db_connection：数据库连接注册（AES-GCM，旧格式仅显式受控迁移）
    - db_grant：授权记录（哪些主体对哪些连接有 data:read / data:export 权限）

    多租户隔离：
    - owner_scope=platform 的连接全局可见；owner_scope=tenant 的连接仅同租户可见
    - db_grant 按 grantee_scope(tenant/account) + grantee_id 鉴权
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
            CREATE TABLE IF NOT EXISTS db_connection (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                connection_type TEXT NOT NULL DEFAULT 'sqlite',
                host TEXT NOT NULL DEFAULT '',
                port INTEGER NOT NULL DEFAULT 0,
                database TEXT NOT NULL DEFAULT '',
                username TEXT NOT NULL DEFAULT '',
                password_encrypted TEXT NOT NULL DEFAULT '',
                owner_scope TEXT NOT NULL DEFAULT 'platform',
                tenant_id TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL
            )
            """
        )
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS db_grant (
                id TEXT PRIMARY KEY,
                connection_id TEXT NOT NULL,
                grantee_scope TEXT NOT NULL DEFAULT 'tenant',
                grantee_id TEXT NOT NULL DEFAULT '',
                permissions TEXT NOT NULL DEFAULT '[]',
                tenant_id TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL
            )
            """
        )
        columns = {row[1] for row in cur.execute("PRAGMA table_info(db_grant)")}
        for column in ("table_whitelist", "column_whitelist"):
            if column not in columns:
                cur.execute(f"ALTER TABLE db_grant ADD COLUMN {column} TEXT NOT NULL DEFAULT 'null'")
        self._conn.commit()

    # ---------- 密码编解码（S4：AES-GCM 加密，复用 secrets_store；向后兼容 S3 base64） ----------

    @staticmethod
    def _encode_password(plaintext: str) -> str:
        """S4：使用 secrets_store AES-GCM 加密密码。密钥从 DSH_CREDENTIAL_KEY 环境变量读取。"""
        if not plaintext:
            return ""
        from ..secrets_store import encrypt_secret
        return encrypt_secret(plaintext)

    @staticmethod
    def _decode_password(stored: str) -> str:
        """S4：解密密码。兼容 S3 base64 旧格式（自动检测）。"""
        if not stored:
            return ""
        from ..secrets_store import is_encrypted, decrypt_secret
        if is_encrypted(stored):
            try:
                return decrypt_secret(stored)
            except Exception:
                raise ValueError("数据库凭据解密失败") from None
        # S3 旧 base64 兼容
        import base64
        try:
            return base64.b64decode(stored.encode("ascii"), validate=True).decode("utf-8")
        except Exception:
            raise ValueError("数据库凭据格式不正确") from None

    # ---------- 连接 CRUD ----------

    def list_connections(self, tenant_id: str | None = None) -> list[dict]:
        """列出连接。tenant_id 非空时返回 platform + 该租户的连接；为空返回全部。"""
        with self._lock:
            if tenant_id:
                rows = _db_exec(
                    self._conn,
                    "SELECT * FROM db_connection WHERE owner_scope='platform' OR tenant_id=? ORDER BY created_at DESC",
                    (tenant_id,),
                ).fetchall()
            else:
                rows = _db_exec(
                    self._conn,
                    "SELECT * FROM db_connection ORDER BY created_at DESC",
                ).fetchall()
            out = []
            for r in rows:
                d = dict(r)
                # 不返回密码明文
                d.pop("password_encrypted", None)
                out.append(d)
            return out

    def get_connection(self, conn_id: str) -> dict | None:
        """获取单个连接（含解密密码，内部使用）。"""
        with self._lock:
            row = _db_exec(self._conn, "SELECT * FROM db_connection WHERE id=?", (conn_id,)).fetchone()
            if row is None:
                return None
            return dict(row)

    def add_connection(
        self,
        name: str,
        connection_type: str = "sqlite",
        host: str = "",
        port: int = 0,
        database: str = "",
        username: str = "",
        password: str = "",
        owner_scope: str = "platform",
        tenant_id: str = "",
    ) -> dict:
        """Register ownership explicitly; credentials use the existing AES-GCM store."""
        if owner_scope not in ("platform", "tenant") or (owner_scope == "tenant" and not tenant_id) or (owner_scope == "platform" and tenant_id):
            raise ValueError("数据库连接归属不正确")
        conn_id = str(uuid.uuid4())
        now = now_iso()
        password_encrypted = self._encode_password(password) if password else ""
        _db_exec(
            self._conn,
            "INSERT INTO db_connection (id, name, connection_type, host, port, database, username, "
            "password_encrypted, owner_scope, tenant_id, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (conn_id, name, connection_type, host, port, database, username,
             password_encrypted, owner_scope, tenant_id, now),
        )
        self._conn.commit()
        result = dict(_db_exec(self._conn, "SELECT * FROM db_connection WHERE id=?", (conn_id,)).fetchone())
        result.pop("password_encrypted", None)
        return result

    def migrate_connection_credential(self, conn_id: str) -> dict:
        """Explicit one-connection upgrade; decrypt/encrypt failures leave the row intact."""
        from ..secrets_store import is_encrypted
        with self._lock:
            row = _db_exec(self._conn, "SELECT password_encrypted FROM db_connection WHERE id=?",(conn_id,)).fetchone()
            if row is None:
                raise ValueError('connection_not_found')
            stored = row['password_encrypted']
            if not stored:
                return {'changed':False,'format':'empty'}
            plaintext = self._decode_password(stored)
            if is_encrypted(stored):
                return {'changed':False,'format':'aes-gcm'}
            encrypted = self._encode_password(plaintext)
            cursor = _db_exec(self._conn,
                "UPDATE db_connection SET password_encrypted=? WHERE id=? AND password_encrypted=?",
                (encrypted,conn_id,stored))
            if cursor.rowcount != 1:
                raise ValueError('connection_changed')
            self._conn.commit()
            return {'changed':True,'format':'aes-gcm'}

    def delete_connection(self, conn_id: str) -> bool:
        """删除连接及其所有授权记录。"""
        with self._lock:
            row = _db_exec(self._conn, "SELECT id FROM db_connection WHERE id=?", (conn_id,)).fetchone()
            if row is None:
                return False
            _db_exec(self._conn, "DELETE FROM db_grant WHERE connection_id=?", (conn_id,))
            _db_exec(self._conn, "DELETE FROM db_connection WHERE id=?", (conn_id,))
            self._conn.commit()
            return True

    # ---------- 授权 ----------

    def grant_access(
        self,
        connection_id: str,
        grantee_scope: str,
        grantee_id: str,
        permissions: list[str],
        tenant_id: str = "",
        table_whitelist: list[str] | None = None,
        column_whitelist: dict[str, list[str]] | None = None,
    ) -> dict | None:
        """授予指定主体对连接的权限（data:read / data:export）。幂等：同组合覆盖。"""
        if grantee_scope not in ("tenant", "account") or not grantee_id:
            raise ValueError("授权主体不正确")
        if grantee_scope == "account" and not tenant_id:
            raise ValueError("账号授权必须绑定所属租户")
        if grantee_scope == "tenant":
            if tenant_id and tenant_id != grantee_id:
                raise ValueError("租户授权归属不一致")
            tenant_id = grantee_id
        if not permissions or not set(permissions) <= {"data:read", "data:export"}:
            raise ValueError("授权权限不正确")
        if table_whitelist is not None and (not isinstance(table_whitelist, list) or
                any(not isinstance(x, str) or not x for x in table_whitelist)):
            raise ValueError("表白名单不正确")
        if column_whitelist is not None and (not isinstance(column_whitelist, dict) or
                any(not isinstance(k, str) or not k or not isinstance(v, list) or
                    any(not isinstance(x, str) or not x for x in v)
                    for k, v in column_whitelist.items())):
            raise ValueError("字段白名单不正确")
        tables_json = json.dumps(table_whitelist, ensure_ascii=False)
        columns_json = json.dumps(column_whitelist, ensure_ascii=False)
        with self._lock:
            conn = _db_exec(self._conn, "SELECT id FROM db_connection WHERE id=?", (connection_id,)).fetchone()
            if conn is None:
                return None
            grant_id = str(uuid.uuid4())
            perms_json = json.dumps(permissions, ensure_ascii=False)
            # 幂等：同 connection + grantee 组合只保留一条
            existing = _db_exec(
                self._conn,
                "SELECT id FROM db_grant WHERE connection_id=? AND grantee_scope=? AND grantee_id=?",
                (connection_id, grantee_scope, grantee_id),
            ).fetchone()
            if existing:
                _db_exec(
                    self._conn,
                    "UPDATE db_grant SET permissions=?, tenant_id=?, table_whitelist=?, column_whitelist=?, created_at=? WHERE id=?",
                    (perms_json, tenant_id, tables_json, columns_json, now_iso(), existing["id"]),
                )
                grant_id = existing["id"]
            else:
                _db_exec(
                    self._conn,
                    "INSERT INTO db_grant (id, connection_id, grantee_scope, grantee_id, permissions, tenant_id, table_whitelist, column_whitelist, created_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (grant_id, connection_id, grantee_scope, grantee_id, perms_json, tenant_id, tables_json, columns_json, now_iso()),
                )
            self._conn.commit()
            row = _db_exec(self._conn, "SELECT * FROM db_grant WHERE id=?", (grant_id,)).fetchone()
            return dict(row) if row else None

    def revoke_access(self, connection_id: str, grantee_scope: str, grantee_id: str) -> bool:
        """撤销授权。"""
        with self._lock:
            cur = _db_exec(
                self._conn,
                "DELETE FROM db_grant WHERE connection_id=? AND grantee_scope=? AND grantee_id=?",
                (connection_id, grantee_scope, grantee_id),
            )
            self._conn.commit()
            return cur.rowcount > 0

    def access_grants(self, connection_id: str, principal, permission: str = "data:read") -> list[dict]:
        """Return current, tenant-bound policies. Legacy unbound account grants fail closed."""
        if isinstance(principal, dict):
            tenant = principal.get("tenant_id", "")
            account = principal.get("account_id", "")
        else:
            tenant = getattr(principal, "tenant_id", "")
            account = getattr(principal, "account_id", "")
        if not tenant or not account:
            return []
        with self._lock:
            connection = self.get_connection(connection_id)
            if not connection or (connection["owner_scope"] == "tenant" and connection["tenant_id"] != tenant):
                return []
            allowed = []
            for row in self.list_grants(connection_id):
                matches = (row["grantee_scope"] == "account" and row["grantee_id"] == account and row["tenant_id"] == tenant) or (
                    row["grantee_scope"] == "tenant" and row["grantee_id"] == tenant and row["tenant_id"] in ("", tenant))
                if not matches:
                    continue
                try:
                    permissions = json.loads(row["permissions"])
                    if not isinstance(permissions, list) or any(x not in ("data:read", "data:export") for x in permissions) or permission not in permissions:
                        continue
                    tables = json.loads(row["table_whitelist"])
                    columns = json.loads(row["column_whitelist"])
                    if tables is not None and (not isinstance(tables, list) or any(not isinstance(x, str) for x in tables)):
                        continue
                    if columns is not None and (not isinstance(columns, dict) or any(
                            not isinstance(k, str) or not isinstance(v, list) or any(not isinstance(x, str) for x in v)
                            for k, v in columns.items())):
                        continue
                    allowed.append({"table_whitelist": tables, "column_whitelist": columns})
                except (TypeError, ValueError):
                    continue
            return allowed

    def check_access(self, connection_id: str, principal) -> bool:
        """Data read requires a current trusted tenant/account grant."""
        return bool(self.access_grants(connection_id, principal))

    def list_grants(self, connection_id: str) -> list[dict]:
        """列出某连接的所有授权记录。"""
        rows = _db_exec(
            self._conn,
            "SELECT * FROM db_grant WHERE connection_id=? ORDER BY created_at",
            (connection_id,),
        ).fetchall()
        return [dict(r) for r in rows]

