"""`TenantStore`：从 store.py 拆分（2026-11-11），行为未变。"""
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
    _DB_LOCK,
    _audit_transaction,
    _db_exec,
    _db_fetchall,
    _db_fetchone,
    _store_read_lock,
    now_iso,
)

from ..file_lifecycle import FileLifecycle  # noqa: F401 基类

class TenantStore:
    """多租户（§17）：租户 / 组织 / 账号 / 角色权限 · SQLite 存储。

    隔离语义（§17）：不同租户间数据/会话/记忆/权限隔离；能力/资源按平台治理共享。
    账号 = 付费岗位账号（计费单位），角色 = 权限集合（resource:action 字符串数组）。
    """

    def __init__(self, db_path: Path | str = DB_PATH):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False, isolation_level=None)
        self._conn.row_factory = sqlite3.Row
        # 鉴权热路径跑在线程池，并发访问同一连接会触发 sqlite3.InterfaceError（SQLITE_MISUSE）→ 加锁串行化
        self._lock = threading.RLock()
        self._account_created_initializer = None
        self._init()

    def _init(self) -> None:
        _db_exec(self._conn, 
            "CREATE TABLE IF NOT EXISTS tenant ("
            "id TEXT PRIMARY KEY, name TEXT NOT NULL, code TEXT NOT NULL UNIQUE, "
            "status TEXT NOT NULL DEFAULT 'active', expires_at TEXT, seats INTEGER NOT NULL DEFAULT 20, "
            "created_at TEXT NOT NULL)"
        )
        _db_exec(self._conn, 
            "CREATE TABLE IF NOT EXISTS org ("
            "id TEXT PRIMARY KEY, tenant_id TEXT NOT NULL, parent_id TEXT, name TEXT NOT NULL, "
            "description TEXT NOT NULL DEFAULT '', capabilities TEXT NOT NULL DEFAULT '[]', created_at TEXT NOT NULL)"
        )
        _db_exec(self._conn, 
            "CREATE TABLE IF NOT EXISTS account ("
            "id TEXT PRIMARY KEY, tenant_id TEXT NOT NULL, org_id TEXT, username TEXT NOT NULL UNIQUE, "
            "name TEXT NOT NULL, role_id TEXT, status TEXT NOT NULL DEFAULT 'active', created_at TEXT NOT NULL)"
        )
        # 兼容旧库：追加 expires_at / description / capabilities / seats / 账号密码 / 权限 列
        try:
            _db_exec(self._conn, "ALTER TABLE tenant ADD COLUMN expires_at TEXT")
        except Exception:
            pass
        try:
            _db_exec(self._conn, "ALTER TABLE org ADD COLUMN description TEXT NOT NULL DEFAULT ''")
        except Exception:
            pass
        try:
            _db_exec(self._conn, "ALTER TABLE org ADD COLUMN capabilities TEXT NOT NULL DEFAULT '[]'")
        except Exception:
            pass
        # 决定账 #59 权限组=组织合并：org 升级为权限组，统一承载控制权限 + 数据权限
        try:
            _db_exec(self._conn, "ALTER TABLE org ADD COLUMN permissions TEXT NOT NULL DEFAULT '[]'")
        except Exception:
            pass
        try:
            _db_exec(self._conn, "ALTER TABLE org ADD COLUMN data_permissions TEXT NOT NULL DEFAULT '[]'")
        except Exception:
            pass
        try:
            _db_exec(self._conn, "ALTER TABLE tenant ADD COLUMN seats INTEGER NOT NULL DEFAULT 20")
        except Exception:
            pass
        try:
            _db_exec(self._conn, "ALTER TABLE account ADD COLUMN password TEXT")
        except Exception:
            pass
        try:
            _db_exec(self._conn, "ALTER TABLE account ADD COLUMN permissions TEXT NOT NULL DEFAULT '[]'")
        except Exception:
            pass
        # 决定账 #59：个人中心联系方式字段 + 账号级权限例外（附加/排除）
        try:
            _db_exec(self._conn, "ALTER TABLE account ADD COLUMN phone TEXT NOT NULL DEFAULT ''")
        except Exception:
            pass
        try:
            _db_exec(self._conn, "ALTER TABLE account ADD COLUMN email TEXT NOT NULL DEFAULT ''")
        except Exception:
            pass
        # 消息发送确认标记（短信/邮件插件生效时，账号确认该号码/地址为发送用）
        try:
            _db_exec(self._conn, "ALTER TABLE account ADD COLUMN phone_confirmed INTEGER NOT NULL DEFAULT 0")
        except Exception:
            pass
        try:
            _db_exec(self._conn, "ALTER TABLE account ADD COLUMN email_confirmed INTEGER NOT NULL DEFAULT 0")
        except Exception:
            pass
        self._legacy_permission_migration_ids: set[str] = set()
        # 只有缺少现代例外列的真实旧库可以自动迁移；空附加不代表未迁移。
        # 增列与搬移原权限同事务完成，失败回滚，避免下一次启动无法识别旧库。
        with _DB_LOCK:
            columns = {row["name"] for row in self._conn.execute("PRAGMA table_info(account)")}
            if "permission_add" not in columns:
                self._conn.execute("SAVEPOINT account_permission_exceptions")
                try:
                    self._conn.execute("ALTER TABLE account ADD COLUMN permission_add TEXT NOT NULL DEFAULT '[]'")
                    migrated_ids = {row["id"] for row in self._conn.execute("SELECT id FROM account")}
                    self._conn.execute("UPDATE account SET permission_add=permissions, permissions='[]'")
                    self._conn.execute("RELEASE SAVEPOINT account_permission_exceptions")
                    self._legacy_permission_migration_ids = migrated_ids
                except Exception:
                    self._conn.execute("ROLLBACK TO SAVEPOINT account_permission_exceptions")
                    self._conn.execute("RELEASE SAVEPOINT account_permission_exceptions")
                    raise
        try:
            _db_exec(self._conn, "ALTER TABLE account ADD COLUMN permission_remove TEXT NOT NULL DEFAULT '[]'")
        except Exception:
            pass
        try:
            # 存量账号保留原有工作台（包括空列表）；只有新账号需要默认入口。
            _db_exec(self._conn, "ALTER TABLE account ADD COLUMN workbench_initialized INTEGER NOT NULL DEFAULT 1")
        except sqlite3.OperationalError:
            pass
        _db_exec(self._conn, 
            "CREATE TABLE IF NOT EXISTS session ("
            "token TEXT PRIMARY KEY, account_id TEXT NOT NULL, created_at TEXT NOT NULL, expires_at TEXT)"
        )
        from ..security_audit import init_outbox
        init_outbox(self._conn)
        from .iam_changes import initialize_governance
        initialize_governance(self._conn)
        from .member_invitations import initialize_invitations
        initialize_invitations(self._conn)
        try:
            _db_exec(self._conn, "ALTER TABLE session ADD COLUMN expires_at TEXT")
        except Exception:
            pass
        # Old sessions had no TTL. Give them the same finite seven-day lifetime
        # they would have received at issuance; malformed legacy timestamps fail closed.
        legacy = _db_fetchall(self._conn, "SELECT token,created_at FROM session WHERE expires_at IS NULL")
        for row in legacy:
            try:
                created = datetime.fromisoformat(str(row["created_at"]).replace("Z", "+00:00"))
                if created.tzinfo is None:
                    created = created.replace(tzinfo=timezone.utc)
                expiry = (created + timedelta(days=7)).astimezone(timezone.utc).isoformat()
            except (TypeError, ValueError, OverflowError):
                expiry = datetime.now(timezone.utc).isoformat()
            _db_exec(self._conn, "UPDATE session SET expires_at=? WHERE token=?", (expiry, row["token"]))
        self._conn.commit()
        # 迁移（一次）：岗位卡（role）对象废弃（决定账 #52）——删除 role 表；权限与能力不再经岗位卡
        try:
            _db_exec(self._conn, "DROP TABLE IF EXISTS role")
            self._conn.commit()
        except Exception:
            pass

    # ---- 租户 ----
    def list_tenants(self) -> list[dict]:
        rows = _db_fetchall(self._conn, "SELECT * FROM tenant ORDER BY created_at")
        return [dict(r) for r in rows]

    def get_tenant(self, tid: str) -> dict | None:
        r = _db_fetchone(self._conn, "SELECT * FROM tenant WHERE id=?", (tid,))
        return dict(r) if r else None

    def create_tenant(self, name: str, code: str, expires_at: str | None = None, seats: int = 20) -> dict:
        tid = str(uuid.uuid4())
        _db_exec(self._conn, 
            "INSERT INTO tenant (id, name, code, status, expires_at, seats, created_at) VALUES (?, ?, ?, 'active', ?, ?, ?)",
            (tid, name, code, expires_at, seats, now_iso()),
        )
        self._conn.commit()
        return self.get_tenant(tid) or {}

    def update_tenant(self, tid: str, name: str, code: str, status: str, expires_at: str | None = None, seats: int | None = None) -> dict | None:
        if self.get_tenant(tid) is None:
            return None
        cur = self.get_tenant(tid)
        if expires_at is None:
            expires_at = cur["expires_at"]
        if seats is None:
            seats = cur["seats"]
        _db_exec(self._conn, 
            "UPDATE tenant SET name=?, code=?, status=?, expires_at=?, seats=? WHERE id=?",
            (name, code, status, expires_at, seats, tid),
        )
        self._conn.commit()
        return self.get_tenant(tid)

    def renew_tenant(self, tid: str, days: int) -> dict | None:
        """续期：expires_at 顺延 days 天（无到期时间则从今天起算）。"""
        t = self.get_tenant(tid)
        if t is None:
            return None
        from datetime import date, timedelta

        if t.get("expires_at"):
            base = date.fromisoformat(t["expires_at"])
        else:
            base = date.today()
        # 已过期 → 从今天起续期；未过期 → 从当前到期日起续期
        if base < date.today():
            base = date.today()
        new = base + timedelta(days=days)
        _db_exec(self._conn, "UPDATE tenant SET expires_at=? WHERE id=?", (new.isoformat(), tid))
        self._conn.commit()
        return self.get_tenant(tid)

    def _tenant_usage(self, tid: str) -> tuple[int, int]:
        orgs = _db_fetchone(self._conn, "SELECT COUNT(*) n FROM org WHERE tenant_id=?", (tid,))["n"]
        accts = _db_fetchone(self._conn, "SELECT COUNT(*) n FROM account WHERE tenant_id=?", (tid,))["n"]
        return orgs, accts

    def tenant_usage_counts(self, tid: str) -> tuple[int, int]:
        """Return directory counts without loading members' credentials or contact details."""
        return self._tenant_usage(tid)

    def tenant_directory(self, tid: str | None) -> list[dict]:
        where, args = ("WHERE t.id=?", (tid,)) if tid is not None else ("", ())
        rows = _db_fetchall(self._conn, f"""SELECT t.*,member.name AS primary_contact,
            member.status AS primary_contact_status,
            (SELECT COUNT(*) FROM org o WHERE o.tenant_id=t.id) AS org_count,
            (SELECT COUNT(*) FROM account a WHERE a.tenant_id=t.id) AS account_count
            FROM tenant t LEFT JOIN tenant_primary_contact c ON c.tenant_id=t.id
            LEFT JOIN account member ON member.id=c.account_id AND member.tenant_id=t.id
            {where} ORDER BY t.created_at""", args)
        return [dict(row) for row in rows]

    def tenant_contact(self, tid: str) -> dict:
        from ..iam_policy import revision
        row = _db_fetchone(self._conn, """SELECT c.revision,a.id,a.name,a.status FROM tenant_primary_contact c
            LEFT JOIN account a ON a.id=c.account_id AND a.tenant_id=c.tenant_id WHERE c.tenant_id=?""", (tid,))
        return {"primary_contact": row["name"] if row else None, "primary_contact_id": row["id"] if row else None,
                "primary_contact_status": row["status"] if row else None,
                "contact_revision": revision([tid, row["revision"] if row else 0])}

    def tenant_contact_candidates(self, tid: str, query: str) -> list[dict]:
        rows = _db_fetchall(self._conn, """SELECT id,name,username FROM account WHERE tenant_id=? AND status='active'
            AND (instr(lower(name),lower(?))>0 OR instr(lower(username),lower(?))>0)
            ORDER BY name,id LIMIT 50""", (tid, query, query))
        return [dict(row) for row in rows]

    def members_for_governance(self, tid: str) -> list[dict]:
        rows = _db_fetchall(self._conn, """SELECT id,name,status,tenant_id,org_id,permission_add,permission_remove
            FROM account WHERE tenant_id=? AND status='active' ORDER BY name,id""", (tid,))
        return [{**dict(row), "permission_add": json.loads(row["permission_add"]),
                 "permission_remove": json.loads(row["permission_remove"])} for row in rows]

    def active_tenant_members(self, tid: str, as_of: datetime) -> int | None:
        """Distinct current members with a conversation/task run during the last 30 days."""
        tables = _db_fetchall(self._conn, "SELECT name FROM sqlite_master WHERE type='table' "
                              "AND name IN ('conversation_run','task_run_record')")
        if len(tables) != 2:
            return None
        since = as_of - timedelta(days=30)
        row = _db_fetchone(self._conn, """
            SELECT COUNT(*) AS n FROM account a JOIN (
                SELECT account_id AS aid FROM conversation_run
                WHERE tenant=? AND started>=? AND started<=?
                UNION SELECT owner_account_id AS aid FROM task_run_record
                WHERE tenant=? AND julianday(created_at) BETWEEN julianday(?) AND julianday(?)
            ) activity ON activity.aid=a.id WHERE a.tenant_id=?""",
            (tid, since.timestamp(), as_of.timestamp(), tid, since.isoformat(), as_of.isoformat(), tid))
        return row["n"]

    def permission_source_counts(self) -> dict:
        """Count assignments without returning any account, credential or business data."""
        counts = {}
        for source, table, field in (("organizations", "org", "permissions"),
                                     ("data_records", "org", "data_permissions"),
                                     ("added", "account", "permission_add"),
                                     ("excluded", "account", "permission_remove"),
                                     ("legacy", "account", "permissions")):
            rows = _db_fetchall(self._conn, f"""SELECT valueset.value AS key, COUNT(DISTINCT t.id) AS n
                FROM {table} t, json_each(t.{field}) valueset GROUP BY valueset.value""")
            for row in rows:
                counts.setdefault(row["key"], {})[source] = row["n"]
        return counts

    def recent_governance_changes(self, tenant_id=None, account_id=None, limit=25) -> list[dict]:
        clauses, params = [], []
        for column, value in (("tenant", tenant_id), ("target", account_id)):
            if value is not None:
                clauses.append(column + "=?")
                params.append(value)
        where = " WHERE " + " AND ".join(clauses) if clauses else ""
        rows = _db_fetchall(self._conn, "SELECT operation,created_at,result FROM iam_governance_change"
                            + where + " ORDER BY created_at DESC,rowid DESC LIMIT ?", (*params, limit))
        return [{"operation": r["operation"], "created_at": r["created_at"],
                 "audit_ref": json.loads(r["result"])["audit_ref"]} for r in rows]

    def delete_tenant(self, tid: str) -> tuple[bool, str]:
        """删除租户。已有组织 / 账号时禁止删除（返回 False + 原因），防止误删业务数据。"""
        if self.get_tenant(tid) is None:
            return False, "租户不存在"
        orgs, accts = self._tenant_usage(tid)
        if orgs > 0 or accts > 0:
            return False, f"该租户下已有 {orgs} 个组织、{accts} 个账号，禁止删除；可先停用租户"
        _db_exec(self._conn, "DELETE FROM tenant WHERE id=?", (tid,))
        self._conn.commit()
        return True, ""

    # ---- 组织 ----
    def list_orgs(self, tenant_id: str) -> list[dict]:
        rows = _db_fetchall(self._conn, "SELECT * FROM org WHERE tenant_id=? ORDER BY created_at", (tenant_id,))
        return [self._org_row(r) for r in rows]

    def get_org(self, oid: str) -> dict | None:
        r = _db_fetchone(self._conn, "SELECT * FROM org WHERE id=?", (oid,))
        return self._org_row(r) if r else None

    def org_belongs_to(self, oid: str, tenant_id: str) -> bool:
        """组织是否属于目标租户（决定账 #52 任务1 A05：错误引用不改变对象）。"""
        o = self.get_org(oid)
        return o is not None and o.get("tenant_id") == tenant_id

    def _org_row(self, r) -> dict:
        d = dict(r)
        d["capabilities"] = json.loads(d.get("capabilities") or "[]")
        d["permissions"] = json.loads(d.get("permissions") or "[]")
        d["data_permissions"] = json.loads(d.get("data_permissions") or "[]")
        return d

    def create_org(self, tenant_id: str, name: str, parent_id: str | None = None, description: str = "", capabilities: list[str] | None = None, permissions: list[str] | None = None, data_permissions: list[str] | None = None) -> dict:
        oid = str(uuid.uuid4())
        _db_exec(self._conn, 
            "INSERT INTO org (id, tenant_id, parent_id, name, description, capabilities, permissions, data_permissions, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (oid, tenant_id, parent_id, name, description, json.dumps(capabilities or [], ensure_ascii=False), json.dumps(permissions or [], ensure_ascii=False), json.dumps(data_permissions or [], ensure_ascii=False), now_iso()),
        )
        self._conn.commit()
        r = _db_fetchone(self._conn, "SELECT * FROM org WHERE id=?", (oid,))
        return self._org_row(r)

    def update_org(self, oid: str, name: str, description: str = "", capabilities: list[str] | None = None, permissions: list[str] | None = None, data_permissions: list[str] | None = None) -> dict | None:
        """改名 + 改描述 + 分配能力/控制权限/数据权限（None 表示不变）。决定账 #59：权限组=组织统一管三权。"""
        r = _db_fetchone(self._conn, "SELECT * FROM org WHERE id=?", (oid,))
        if r is None:
            return None
        caps = r["capabilities"] if capabilities is None else json.dumps(capabilities, ensure_ascii=False)
        perms = r["permissions"] if permissions is None else json.dumps(permissions, ensure_ascii=False)
        dperms = r["data_permissions"] if data_permissions is None else json.dumps(data_permissions, ensure_ascii=False)
        _db_exec(self._conn, "UPDATE org SET name=?, description=?, capabilities=?, permissions=?, data_permissions=? WHERE id=?", (name, description, caps, perms, dperms, oid))
        self._conn.commit()
        return self._org_row(_db_fetchone(self._conn, "SELECT * FROM org WHERE id=?", (oid,)))

    def set_org_capabilities(self, oid: str, capabilities: list[str]) -> dict | None:
        """给组织分配能力（决定账 #52：组织 = 用户组，能力经组织自动继承）。"""
        r = _db_fetchone(self._conn, "SELECT id FROM org WHERE id=?", (oid,))
        if r is None:
            return None
        _db_exec(self._conn, "UPDATE org SET capabilities=? WHERE id=?", (json.dumps(capabilities, ensure_ascii=False), oid))
        self._conn.commit()
        return self._org_row(_db_fetchone(self._conn, "SELECT * FROM org WHERE id=?", (oid,)))

    def set_org_rights(self, oid: str, capabilities: list[str], permissions: list[str], data_permissions: list[str]) -> dict | None:
        """给组织（权限组）统一分配三权（决定账 #59：能力 + 控制权限 + 数据权限）。"""
        r = self.get_org(oid)
        if r is None:
            return None
        _db_exec(self._conn, "UPDATE org SET capabilities=?, permissions=?, data_permissions=? WHERE id=?",
                 (json.dumps(capabilities, ensure_ascii=False), json.dumps(permissions, ensure_ascii=False), json.dumps(data_permissions, ensure_ascii=False), oid))
        self._conn.commit()
        return self._org_row(_db_fetchone(self._conn, "SELECT * FROM org WHERE id=?", (oid,)))

    @contextmanager
    def _security_change_transaction(self):
        """Private SQLite view never acquires an original account-connection lock."""
        from copy import copy
        if not _DB_LOCK.acquire(timeout=0.25):
            raise sqlite3.OperationalError('security_change_busy')
        try:
            with self._auth_audit_transaction() as connection:
                connection.row_factory = sqlite3.Row
                connection.execute('BEGIN IMMEDIATE')
                view = copy(self)
                view._conn = connection
                view._lock = threading.RLock()
                yield connection, view
        finally:
            _DB_LOCK.release()

    def set_org_rights_audited(self, oid, capabilities, permissions, data_permissions, *, actor, expected):
        """Trusted platform change: live authority, target CAS and durable facts in one commit."""
        import hashlib
        from ..auth import DATA_PERMISSION_CATALOG
        from ..iam_policy import validate_catalog_change
        from fastapi import HTTPException
        from ..auth import (AuthProvider, effective_account_permissions, management_scope,
                           protect_management_target, validate_permission_grants,
                           validate_capability_grants)
        from ..security_audit import queue_event
        for values in (capabilities, permissions, data_permissions):
            if (type(values) is not list or len(values) > 4096 or
                    any(type(value) is not str or len(value) > 1024 for value in values)):
                raise ValueError('invalid_security_rights')
        with self._security_change_transaction() as (connection, view):
            current = view.get_org(oid)
            if current is None:
                raise HTTPException(status_code=404, detail='组织不存在')
            fresh = AuthProvider(view).account_context(actor.get('account_id', ''))
            if (not fresh or fresh['tenant_id'] != actor.get('tenant_id') or
                    not set(fresh['permissions']).intersection(('platform:admin', 'group:manage',
                                                               'group:manage_tenant', 'org:manage'))):
                raise HTTPException(status_code=403, detail='管理权限已失效')
            management_scope(fresh, current['tenant_id'], 'group:manage')
            old_rights = effective_account_permissions(view, {'permission_add': current['permissions']})
            protect_management_target(fresh, old_rights)
            validate_capability_grants(fresh, capabilities, current['capabilities'])
            validate_permission_grants(fresh,
                effective_account_permissions(view, {'permission_add': permissions}), old_rights)
            if current != expected:
                raise ValueError('security_change_conflict')
            validate_catalog_change(permissions, current['permissions'])
            validate_catalog_change(data_permissions, current['data_permissions'], DATA_PERMISSION_CATALOG)
            changed = {**current, 'capabilities': capabilities, 'permissions': permissions,
                       'data_permissions': data_permissions}
            if changed == current:
                return current
            connection.execute('UPDATE org SET capabilities=?,permissions=?,data_permissions=? WHERE id=?',
                               (json.dumps(capabilities, ensure_ascii=False),
                                json.dumps(permissions, ensure_ascii=False),
                                json.dumps(data_permissions, ensure_ascii=False), oid))
            version = lambda value: hashlib.sha256(json.dumps(value, sort_keys=True,
                                    separators=(',', ':')).encode()).hexdigest()
            queue_event(connection, {'category': 'identity', 'action': 'identity.organization_changed',
                        'object_id': oid, 'operation_id': uuid.uuid4().hex,
                        'before_version': version(current), 'after_version': version(changed),
                        'phase': 'finished', 'outcome': 'success'}, fresh,
                        scope_tenant_id=current['tenant_id'])
            return changed


    def delete_org(self, oid: str) -> tuple[bool, str]:
        """删除组织。已有账号挂在该组织时禁止删除（防止账号失去归属）。"""
        r = _db_fetchone(self._conn, "SELECT id FROM org WHERE id=?", (oid,))
        if r is None:
            return False, "组织不存在"
        n = _db_fetchone(self._conn, "SELECT COUNT(*) n FROM account WHERE org_id=?", (oid,))["n"]
        if n > 0:
            return False, f"该组织下已有 {n} 个账号，禁止删除；可先把账号移出该组织"
        _db_exec(self._conn, "DELETE FROM org WHERE id=?", (oid,))
        self._conn.commit()
        return True, ""

    # ---- 账号 ----
    def list_accounts(self, tenant_id: str | None = None) -> list[dict]:
        if tenant_id:
            rows = _db_fetchall(self._conn, "SELECT * FROM account WHERE tenant_id=? ORDER BY created_at", (tenant_id,))
        else:
            rows = _db_fetchall(self._conn, "SELECT * FROM account ORDER BY created_at")
        return [self._account_row(r) for r in rows]

    def set_account_created_initializer(self, initializer) -> None:
        """Trusted deployment wiring only; no request or plugin callback registration."""
        if initializer is not None and not callable(initializer):
            raise TypeError('account_created_initializer_required')
        with self._lock:
            self._account_created_initializer = initializer

    def _insert_account(self, connection, tenant_id, username, name, role_id, org_id, password,
                        permissions, phone, email, phone_confirmed, email_confirmed, permission_remove):
        """One insertion/initializer, under the caller's existing transaction."""
        aid = str(uuid.uuid4())
        connection.execute(
            "INSERT INTO account (id, tenant_id, org_id, username, name, role_id, password, permissions, permission_add, permission_remove, phone, email, phone_confirmed, email_confirmed, status, created_at, workbench_initialized) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, '[]', ?, ?, ?, ?, ?, ?, 'active', ?, 0)",
            (aid, tenant_id, org_id, username, name, role_id, password, json.dumps(permissions or [], ensure_ascii=False),
             json.dumps(permission_remove or [], ensure_ascii=False), phone or "", email or "",
             int(bool(phone_confirmed)), int(bool(email_confirmed)), now_iso()))
        account = self._account_row(connection.execute("SELECT * FROM account WHERE id=?", (aid,)).fetchone())
        if self._account_created_initializer is not None:self._account_created_initializer(connection, account)
        return account

    def create_account(self, tenant_id: str, username: str, name: str, role_id: str | None = None, org_id: str | None = None, password: str = "", permissions: list[str] | None = None, phone: str = "", email: str = "", phone_confirmed: bool = False, email_confirmed: bool = False, permission_remove: list[str] | None = None) -> dict:
        from ..passwords import hash_password
        # Bootstrap remains explicit; public HTTP uses create_account_audited.
        password = hash_password(password) if password else password
        with self._lock, _DB_LOCK:
            self._conn.execute('BEGIN IMMEDIATE')
            try:
                account=self._insert_account(self._conn,tenant_id,username,name,role_id,org_id,password,
                    permissions,phone,email,phone_confirmed,email_confirmed,permission_remove)
                self._conn.commit();return account
            except BaseException:
                self._conn.rollback();raise

    @staticmethod
    def _account_audit_version(account):
        import hashlib
        fields=('id','tenant_id','org_id','status','permission_add','permission_remove')
        return hashlib.sha256(json.dumps({key:account.get(key) for key in fields},sort_keys=True,separators=(',',':')).encode()).hexdigest()

    def create_account_audited(self, tenant_id, username, name, role_id=None, org_id=None, password='', permissions=None,
                               phone='', email='', phone_confirmed=False, email_confirmed=False, permission_remove=None, *, actor, invite_member=False):
        from ..iam_policy import validate_account_catalog_change
        from fastapi import HTTPException
        from ..auth import AuthProvider,management_scope,validate_permission_grants,validate_capability_grants,effective_account_permissions
        from ..passwords import hash_password
        from ..security_audit import queue_event
        password=hash_password(password) if password else password
        with self._security_change_transaction() as (connection,view):
            fresh=AuthProvider(view).account_context(actor.get('account_id',''))
            if (not fresh or fresh['tenant_id']!=actor.get('tenant_id') or
                    not set(fresh['permissions']).intersection(('platform:admin','account:manage','account:manage_tenant'))):
                raise HTTPException(403,'管理权限已失效')
            management_scope(fresh,tenant_id,'account:manage')
            tenant=view.get_tenant(tenant_id)
            if tenant is None:raise HTTPException(404,'租户不存在')
            if invite_member:
                from ..tenant_authorization import tenant_authorization_live
                if password or not tenant_authorization_live(tenant, datetime.now(timezone.utc)):
                    raise HTTPException(409,'发出邀请需要有效租户及尚未设置密码的新账号')
            if len(view.list_accounts(tenant_id)) >= (tenant.get('seats') or 0):raise HTTPException(409,'已达授权用户数上限')
            if org_id and not view.org_belongs_to(org_id,tenant_id):raise HTTPException(404,'组织不属于目标租户')
            proposed={'tenant_id':tenant_id,'org_id':org_id,'permission_add':permissions or [],'permission_remove':permission_remove or []}
            validate_account_catalog_change(view, proposed, {})
            validate_permission_grants(fresh,permissions or [])
            validate_permission_grants(fresh,effective_account_permissions(view,proposed))
            validate_capability_grants(fresh,(view.get_org(org_id) or {}).get('capabilities') or [] if org_id else [],[])
            if view.find_account_by_username(username):
                raise HTTPException(409, "登录账号已被使用")
            account=view._insert_account(connection,tenant_id,username,name,role_id,org_id,password,permissions,phone,email,phone_confirmed,email_confirmed,permission_remove)
            queue_event(connection,{'category':'identity','action':'identity.account_created','object_id':account['id'],
                'operation_id':uuid.uuid4().hex,'after_version':self._account_audit_version(account),
                'phase':'finished','outcome':'success'},fresh,scope_tenant_id=tenant_id)
            if invite_member:
                from .member_invitations import open_new_account_invitation
                account["new_invitation"] = open_new_account_invitation(connection, account, fresh)
            return account

    def delete_account_audited(self, aid, *, actor, expected):
        from fastapi import HTTPException
        from ..auth import AuthProvider,management_scope,protect_management_target,effective_account_permissions,validate_capability_grants
        from ..security_audit import queue_event
        with self._security_change_transaction() as (connection,view):
            current=view.get_account(aid)
            if current is None:raise HTTPException(404,'账号不存在')
            fresh=AuthProvider(view).account_context(actor.get('account_id',''))
            if (not fresh or fresh['tenant_id']!=actor.get('tenant_id') or
                    not set(fresh['permissions']).intersection(('platform:admin','account:manage','account:manage_tenant'))):
                raise HTTPException(403,'管理权限已失效')
            management_scope(fresh,current['tenant_id'],'account:manage')
            protect_management_target(fresh,effective_account_permissions(view,current))
            validate_capability_grants(fresh,(view.get_org(current.get('org_id')) or {}).get('capabilities') or [],[])
            if current!=expected:raise ValueError('security_change_conflict')
            connection.execute('DELETE FROM session WHERE account_id=?',(aid,))
            connection.execute('DELETE FROM account WHERE id=?',(aid,))
            queue_event(connection,{'category':'identity','action':'identity.account_deleted','object_id':aid,
                'operation_id':uuid.uuid4().hex,'before_version':self._account_audit_version(current),'after_version':'deleted',
                'phase':'finished','outcome':'success'},fresh,scope_tenant_id=current['tenant_id'])
            return True

    def update_account(self, aid: str, name: str, role_id: str | None, org_id: str | None, status: str, password: str | None = None, permissions: list[str] | None = None, phone: str | None = None, email: str | None = None, phone_confirmed: bool | None = None, email_confirmed: bool | None = None, permission_remove: list[str] | None = None) -> dict | None:
        if _db_fetchone(self._conn, "SELECT id FROM account WHERE id=?", (aid,)) is None:
            return None
        cur = dict(_db_fetchone(self._conn, "SELECT * FROM account WHERE id=?", (aid,)))
        from ..passwords import hash_password
        # 决定账 #52 R3：传 password 表示改密，一律当明文哈希 + 撤销旧会话；None 保持原密码不变。
        # is_hashed 只用于库内迁移判断（migrate_passwords），不用于用户提交输入。
        if password is not None:
            pwd = hash_password(password) if password else ""
            pwd_changed = True
        else:
            pwd = cur.get("password")
            pwd_changed = False
        # 决定账 #59：permissions 参数 = 账号级附加例外（permission_add）；phone/email None 表示不变
        if permissions is not None:
            _add = json.dumps(permissions, ensure_ascii=False)
        else:
            _add = cur.get("permission_add")
        _remove = cur.get("permission_remove") if permission_remove is None else json.dumps(permission_remove, ensure_ascii=False)
        _phone = cur.get("phone") if phone is None else phone
        _email = cur.get("email") if email is None else email
        _pc = cur.get("phone_confirmed") if phone_confirmed is None else (1 if phone_confirmed else 0)
        _ec = cur.get("email_confirmed") if email_confirmed is None else (1 if email_confirmed else 0)
        _db_exec(self._conn, 
            "UPDATE account SET name=?, role_id=?, org_id=?, status=?, password=?, permissions='[]', permission_add=?, permission_remove=?, phone=?, email=?, phone_confirmed=?, email_confirmed=? WHERE id=?",
            (name, role_id, org_id, status, pwd, _add, _remove, _phone, _email, _pc, _ec, aid),
        )
        self._conn.commit()
        # 决定账 #52 任务3：改密或停用 → 撤销该账号全部旧会话
        if pwd_changed or status == "disabled":
            self.revoke_account_sessions(aid)
        return self._account_row(_db_fetchone(self._conn, "SELECT * FROM account WHERE id=?", (aid,)))

    def update_account_audited(self, aid, changes, *, actor, expected):
        from ..iam_policy import validate_account_catalog_change
        """Current policy + account + required session invalidation + outbox commit once."""
        import hashlib
        from fastapi import HTTPException
        from ..auth import (AuthProvider, effective_account_permissions, management_scope,
                           protect_management_target, validate_permission_grants,
                           validate_capability_grants)
        from ..passwords import hash_password
        from ..security_audit import queue_event
        allowed = {'name', 'role_id', 'org_id', 'status', 'password', 'permissions',
                   'permission_remove', 'phone', 'email', 'phone_confirmed', 'email_confirmed'}
        if type(changes) is not dict or set(changes) - allowed:
            raise ValueError('invalid_account_change')
        password_changed = changes.get('password') is not None
        password = (hash_password(changes['password']) if changes['password'] else '') if password_changed else None
        with self._security_change_transaction() as (connection, view):
            current = view.get_account(aid)
            if current is None:
                raise HTTPException(status_code=404, detail='账号不存在')
            fresh = AuthProvider(view).account_context(actor.get('account_id', ''))
            if (not fresh or fresh['tenant_id'] != actor.get('tenant_id') or
                    not set(fresh['permissions']).intersection(('platform:admin', 'account:manage', 'account:manage_tenant'))):
                raise HTTPException(status_code=403, detail='管理权限已失效')
            management_scope(fresh, current['tenant_id'], 'account:manage')
            rights = effective_account_permissions(view, current)
            protect_management_target(fresh, rights)
            if current != expected:
                raise ValueError('security_change_conflict')
            changed = dict(current)
            for field in ('name', 'role_id', 'org_id', 'status'):
                if field in changes:
                    changed[field] = changes[field]
            for field in ('phone', 'email', 'phone_confirmed', 'email_confirmed'):
                if changes.get(field) is not None:
                    changed[field] = changes[field]
            for supplied, column in (('permissions', 'permission_add'), ('permission_remove', 'permission_remove')):
                if changes.get(supplied) is not None:
                    values = changes[supplied]
                    if (type(values) is not list or len(values) > 4096 or
                            any(type(value) is not str or len(value) > 1024 for value in values)):
                        raise ValueError('invalid_security_rights')
                    changed[column] = values
            changed['permissions'] = []
            if changed.get('org_id') and not view.org_belongs_to(changed['org_id'], current['tenant_id']):
                raise HTTPException(status_code=404, detail='组织不属于该账号租户')
            old_caps = (view.get_org(current.get('org_id')) or {}).get('capabilities') or []
            new_caps = (view.get_org(changed.get('org_id')) or {}).get('capabilities') or []
            validate_capability_grants(fresh, old_caps, [])
            validate_capability_grants(fresh, new_caps, old_caps)
            validate_account_catalog_change(view, changed, current)
            validate_permission_grants(fresh, changed['permission_add'], current['permission_add'])
            validate_permission_grants(fresh, effective_account_permissions(view, changed), rights)
            if changed == current and not password_changed:
                return current
            if password_changed:
                changed['password'] = password
            connection.execute("UPDATE account SET name=?,role_id=?,org_id=?,status=?,password=?,permissions='[]',permission_add=?,permission_remove=?,phone=?,email=?,phone_confirmed=?,email_confirmed=? WHERE id=?",
                (changed['name'], changed.get('role_id'), changed.get('org_id'), changed['status'],
                 changed.get('password'), json.dumps(changed['permission_add'], ensure_ascii=False),
                 json.dumps(changed['permission_remove'], ensure_ascii=False), changed.get('phone'),
                 changed.get('email'), int(bool(changed.get('phone_confirmed'))), int(bool(changed.get('email_confirmed'))), aid))
            if password_changed or changed['status'] == 'disabled':
                connection.execute('DELETE FROM session WHERE account_id=?', (aid,))
            # Policy projection only: credential hashes/contact details never
            # participate in the public version projection or event body.
            fields = ('id', 'tenant_id', 'org_id', 'status', 'permissions', 'permission_add', 'permission_remove')
            def policy_version(row):
                return hashlib.sha256(json.dumps({key: row.get(key) for key in fields},
                    sort_keys=True, separators=(',', ':')).encode()).hexdigest()
            queue_event(connection, {'category': 'identity',
                        'action': 'identity.credential_reset' if password_changed else 'identity.account_changed',
                        'object_id': aid, 'operation_id': uuid.uuid4().hex,
                        'before_version': policy_version(current), 'after_version': policy_version(changed),
                        'phase': 'finished', 'outcome': 'success'}, fresh, scope_tenant_id=current['tenant_id'])
            return changed

    def delete_account(self, aid: str) -> bool:
        if _db_fetchone(self._conn, "SELECT id FROM account WHERE id=?", (aid,)) is None:
            return False
        _db_exec(self._conn, "DELETE FROM account WHERE id=?", (aid,))
        self._conn.commit()
        return True

    def set_account_exceptions(self, aid: str, add: list[str] | None = None, remove: list[str] | None = None) -> dict | None:
        """账号级权限例外（决定账 #59 §8-11）：附加 permission_add / 排除 permission_remove。None 表示不变。"""
        r = _db_fetchone(self._conn, "SELECT * FROM account WHERE id=?", (aid,))
        if r is None:
            return None
        _add = r["permission_add"] if add is None else json.dumps(add, ensure_ascii=False)
        _rm = r["permission_remove"] if remove is None else json.dumps(remove, ensure_ascii=False)
        _db_exec(self._conn, "UPDATE account SET permissions='[]', permission_add=?, permission_remove=? WHERE id=?", (_add, _rm, aid))
        self._conn.commit()
        return self._account_row(_db_fetchone(self._conn, "SELECT * FROM account WHERE id=?", (aid,)))

    def effective_permissions(self, account: dict) -> list[str]:
        """账号有效控制权限 = 组织继承 + 账号附加例外 - 排除（决定账 #59 §2，去重保序）。"""
        org_perms: list[str] = []
        if account.get("org_id"):
            org = self.get_org(account["org_id"])
            org_perms = org.get("permissions") or [] if org and org.get("tenant_id") == account.get("tenant_id") else []
        add = account.get("permission_add") or []
        remove = account.get("permission_remove") or []
        merged = [p for p in (org_perms + add) if p not in remove]
        seen: set[str] = set()
        return [p for p in merged if not (p in seen or seen.add(p))]

    def migrate_permission_exceptions(self) -> int:
        """兼容启动入口：真实旧库已在增列事务中迁移，现代例外不能被历史值覆盖。

        既有 permission_add 列但例外全空的账号可能曾被撤权，也可能是历史迁移未执行；
        无可信迁移记录时不能恢复历史 permissions，原历史值保留供人工核对。
        """
        return 0

    def change_password(self, account_id: str, old_password: str, new_password: str) -> tuple[bool, str]:
        """个人中心改密（决定账 #59 阶段3）：验证旧密码通过才改新密 + 撤销旧会话。返回 (成功, 错误)。"""
        from ..passwords import hash_password, verify_password
        acct = self.get_account(account_id)
        if acct is None:
            return False, "账号不存在"
        stored = acct.get("password") or ""
        if not verify_password(old_password, stored):
            return False, "旧密码错误"
        _pwd = hash_password(new_password) if new_password else ""
        _db_exec(self._conn, "UPDATE account SET password=? WHERE id=?", (_pwd, account_id))
        self._conn.commit()
        self.revoke_account_sessions(account_id)
        return True, ""

    def update_profile(self, account_id: str, name: str, phone: str, email: str, phone_confirmed: bool = False, email_confirmed: bool = False) -> dict | None:
        """个人中心改资料（决定账 #59 阶段3）：姓名 + 电话 + 邮箱 + 发送确认标记。用户名仅后台可改，不在此处。"""
        if _db_fetchone(self._conn, "SELECT id FROM account WHERE id=?", (account_id,)) is None:
            return None
        _db_exec(self._conn, "UPDATE account SET name=?, phone=?, email=?, phone_confirmed=?, email_confirmed=? WHERE id=?",
                 (name, phone, email, 1 if phone_confirmed else 0, 1 if email_confirmed else 0, account_id))
        self._conn.commit()
        return self._account_row(_db_fetchone(self._conn, "SELECT * FROM account WHERE id=?", (account_id,)))

    def ensure_preset_groups(self, tenant_id: str) -> dict[str, str]:
        """给指定租户建预设权限组（决定账 #59 §6：平台级模板复制到租户）。幂等。返回 {组名: org_id}。"""
        from ..auth import PRESET_GROUPS
        existing = {o["name"]: o["id"] for o in self.list_orgs(tenant_id)}
        result: dict[str, str] = {}
        for name, perms in PRESET_GROUPS.items():
            if name in existing:
                result[name] = existing[name]
            else:
                o = self.create_org(tenant_id, name, permissions=list(perms))
                result[name] = o["id"]
        return result

    def migrate_identity_templates(self, tenant_id: str) -> int:
        """仅给本次真实旧schema搬移的无组织账号挂组，保持有效控制权限不变。

        现代账号清组织/定制例外是当前配置，启动不能替用户重新选择身份。
        保留原附加和排除，把目标组产生的额外控制权限显式排除。
        """
        from ..auth import effective_account_permissions

        eligible_ids = self._legacy_permission_migration_ids
        accounts = [acct for acct in self.list_accounts(tenant_id)
                    if acct["id"] in eligible_ids and not acct.get("org_id")
                    and acct.get("permission_add")]
        if not accounts:
            return 0
        groups = self.ensure_preset_groups(tenant_id)

        def _group_for(perms: list[str]) -> str:
            if "platform:admin" in perms:
                return "平台管理员"
            if "tenant:admin" in perms:
                return "租户管理员"
            return "普通用户"

        n = 0
        for acct in accounts:
            gid = groups.get(_group_for(acct["permission_add"]))
            if gid is None:
                continue
            # 历史组被定制了插件/数据授权时，挂组会扩大另一类权限；保留原账号。
            org = self.get_org(gid) or {}
            if org.get("capabilities") or org.get("data_permissions"):
                continue
            original = set(effective_account_permissions(self, acct))
            proposed = dict(acct, org_id=gid)
            expanded = effective_account_permissions(self, proposed)
            remove = list(acct.get("permission_remove") or [])
            remove += [permission for permission in expanded
                       if permission not in original and permission not in remove]
            # 组织与排除同一次更新；不短暂暴露新组的额外权限。
            _db_exec(self._conn,
                     "UPDATE account SET org_id=?, permissions='[]', permission_remove=? WHERE id=?",
                     (gid, json.dumps(remove, ensure_ascii=False), acct["id"]))
            self._conn.commit()
            eligible_ids.discard(acct["id"])
            n += 1
        return n

    def get_account(self, aid: str) -> dict | None:
        with _store_read_lock(self._lock):
            r = _db_fetchone(self._conn, "SELECT * FROM account WHERE id=?", (aid,))
        return self._account_row(r) if r else None

    def find_account_by_username(self, username: str) -> dict | None:
        with self._lock:
            r = _db_fetchone(self._conn, "SELECT * FROM account WHERE username=?", (username,))
        return self._account_row(r) if r else None

    def authenticate(self, username: str, password: str) -> dict | None:
        """账号密码登录校验（决定账 #52 任务3：pbkdf2 哈希验证，兼容旧明文）。"""
        from ..passwords import verify_password
        acct = self.find_account_by_username(username)
        if acct is None:
            return None
        stored = acct.get("password") or ""
        if not stored:
            return None
        if verify_password(password, stored):
            return acct
        return None

    # ---- 登录会话 ----
    @contextmanager
    def _auth_audit_transaction(self):
        with _audit_transaction(self.db_path) as connection:
            yield connection

    def record_failed_login(self, reason_code: str = 'invalid_credentials') -> str:
        from ..security_audit import queue_event
        with self._auth_audit_transaction() as connection:
            connection.execute('BEGIN IMMEDIATE')
            return queue_event(connection, {'category': 'auth', 'action': 'auth.login_failed',
                        'phase': 'finished', 'outcome': 'denied', 'reason_code': reason_code}, None)

    def create_audited_session(self, account_id: str, token: str, remember_days: int = 7) -> str:
        """Persist session and audit intent atomically with a bounded lock wait."""
        from ..security_audit import queue_event
        from ..tenant_authorization import tenant_authorization_live
        if type(remember_days) is not int or not 1 <= remember_days <= 30:
            raise ValueError('invalid_remember_days')
        created = datetime.now(timezone.utc)
        expires_at = (created + timedelta(days=remember_days)).isoformat()
        with self._auth_audit_transaction() as connection:
            connection.row_factory = sqlite3.Row
            connection.execute('BEGIN IMMEDIATE')
            account = connection.execute('SELECT id,tenant_id,status FROM account WHERE id=?',
                                         (account_id,)).fetchone()
            tenant = connection.execute('SELECT * FROM tenant WHERE id=?',
                                        (account['tenant_id'],)).fetchone() if account else None
            if (not account or account['status'] != 'active' or
                    not tenant_authorization_live(dict(tenant) if tenant else None, created)):
                raise PermissionError('session_account_unavailable')
            connection.execute('INSERT INTO session(token,account_id,created_at,expires_at) VALUES (?,?,?,?)',
                               (token, account_id, created.isoformat(), expires_at))
            queue_event(connection, {'category': 'auth', 'action': 'auth.session_issued',
                        'phase': 'finished', 'outcome': 'success', 'object_id': account_id},
                        {'account_id': account_id, 'tenant_id': account['tenant_id']})
        return expires_at

    def delete_audited_session(self, token: str) -> bool:
        from ..security_audit import queue_event
        with self._auth_audit_transaction() as connection:
            connection.row_factory = sqlite3.Row
            connection.execute('BEGIN IMMEDIATE')
            account = connection.execute('''SELECT a.id,a.tenant_id FROM session s
                JOIN account a ON a.id=s.account_id WHERE s.token=?''', (token,)).fetchone()
            connection.execute('DELETE FROM session WHERE token=?', (token,))
            if account:
                queue_event(connection, {'category': 'auth', 'action': 'auth.logout',
                            'phase': 'finished', 'outcome': 'success', 'object_id': account['id']},
                            {'account_id': account['id'], 'tenant_id': account['tenant_id']})
        return account is not None

    def create_session(self, account_id: str, token: str, remember_days: int = 7) -> str:
        if type(remember_days) is not int or not 1 <= remember_days <= 30:
            raise ValueError("invalid_remember_days")
        created = datetime.now(timezone.utc)
        expires_at = (created + timedelta(days=remember_days)).isoformat()
        _db_exec(self._conn, 
            "INSERT INTO session (token, account_id, created_at, expires_at) VALUES (?, ?, ?, ?)",
            (token, account_id, created.isoformat(), expires_at),
        )
        self._conn.commit()
        return expires_at

    def get_session(self, token: str) -> dict | None:
        with self._lock:
            r = _db_fetchone(self._conn, "SELECT * FROM session WHERE token=?", (token,))
            if r is None:
                return None
            row = dict(r)
            try:
                expiry = datetime.fromisoformat(str(row.get("expires_at") or "").replace("Z", "+00:00"))
                if expiry.tzinfo is None:
                    expiry = expiry.replace(tzinfo=timezone.utc)
            except (TypeError, ValueError, OverflowError):
                expiry = datetime.min.replace(tzinfo=timezone.utc)
            if expiry <= datetime.now(timezone.utc):
                _db_exec(self._conn, "DELETE FROM session WHERE token=?", (token,))
                self._conn.commit()
                return None
            return row

    def delete_session(self, token: str) -> bool:
        _db_exec(self._conn, "DELETE FROM session WHERE token=?", (token,))
        self._conn.commit()
        return True

    def revoke_account_sessions(self, account_id: str) -> int:
        """撤销某账号全部会话（停用/改密共同调用，决定账 #52 任务3 C03/C04）。返回撤销数量。"""
        cur = _db_exec(self._conn, "DELETE FROM session WHERE account_id=?", (account_id,))
        self._conn.commit()
        return cur.rowcount if cur.rowcount is not None else 0

    def set_account_password(self, account_id: str, password: str) -> bool:
        """改密：哈希后落库并撤销该账号全部旧会话。返回账号是否存在。"""
        from ..passwords import hash_password
        if _db_fetchone(self._conn, "SELECT id FROM account WHERE id=?", (account_id,)) is None:
            return False
        _db_exec(self._conn, "UPDATE account SET password=? WHERE id=?", (hash_password(password), account_id))
        self._conn.commit()
        self.revoke_account_sessions(account_id)
        return True

    def migrate_passwords(self) -> int:
        """幂等迁移：把非哈希明文密码哈希化（决定账 #52 任务3 C01/C02），返回迁移数量。"""
        from ..passwords import hash_password, is_hashed
        n = 0
        for _a in self.list_accounts():
            _pwd = _a.get("password")
            if not _pwd or is_hashed(_pwd):
                continue
            _db_exec(self._conn, "UPDATE account SET password=? WHERE id=?", (hash_password(_pwd), _a["id"]))
            n += 1
        if n:
            self._conn.commit()
        return n

    # ---- 账号行 ----
    def _account_row(self, r) -> dict:
        d = dict(r)
        d["permissions"] = json.loads(d.get("permissions") or "[]")
        # 决定账 #59：账号级例外（附加/排除）
        d["permission_add"] = json.loads(d.get("permission_add") or "[]")
        d["permission_remove"] = json.loads(d.get("permission_remove") or "[]")
        # 消息发送确认标记（短信/邮件插件生效时，账号确认该号码/地址为发送用）
        d["phone_confirmed"] = bool(d.get("phone_confirmed"))
        d["email_confirmed"] = bool(d.get("email_confirmed"))
        return d

    # 对外公开字段白名单（决定账 #52 任务1）：排除 password/role_id/workbench_initialized 等内部与凭据字段。
    # 决定账 #59：补 phone/email + 账号级例外（permission_add/permission_remove），供前台个人中心/账号编辑展示。
    _ACCOUNT_PUBLIC_FIELDS = ("id", "tenant_id", "org_id", "username", "name", "permissions", "status", "created_at",
                              "phone", "email", "phone_confirmed", "email_confirmed", "permission_add", "permission_remove")

    def account_public(self, account: dict) -> dict:
        """账号对外返回白名单：内部认证/迁移仍用 _account_row 全行，公开返回不含凭据。"""
        return {k: account.get(k) for k in self._ACCOUNT_PUBLIC_FIELDS}

