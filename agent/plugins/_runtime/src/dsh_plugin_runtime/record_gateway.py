"""受限公开业务记录接口（maintenance 公共契约，2026-10-08 Ben 批准边界）。

平台绑定可信插件 + data_scope_id 到原物理 SQLite；插件定义业务字段/键/选择及结果组织。
平台执行身份过滤、字段白名单、预算、revision CAS，不接收任意 SQL/路径/Connection。
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
import time
import weakref
from pathlib import Path
from threading import RLock
from contextlib import contextmanager

from dsh_plugin_runtime.host import Principal, require_principal


class RecordGatewayError(ValueError):
    pass


def _real_principal(principal):
    """业务记录写/读只接受真实 Principal 实例，拒绝请求体反序列化的伪对象/鸭子类型。"""
    if not isinstance(principal, Principal):
        raise PermissionError("trusted_principal_required")
    return require_principal(principal)


def _opaque_revision(rows: list[dict]) -> str:
    payload = json.dumps(rows, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


class RecordScope:
    """平台注册的业务记录范围：表/字段白名单 + 租户/账号列绑定 + 原物理库路径。"""

    def __init__(self, *, plugin_id: str, data_scope_id: str, db_path: str,
                 tables: dict[str, frozenset], tenant_column: str = "tenant_id",
                 account_column: str = "account_id", data_scope: str = "account",
                 revision_table: str = "__revision", write_operations=None, write_required_permissions=None):
        if not plugin_id or not data_scope_id or not isinstance(tables, dict) or not tables:
            raise RecordGatewayError("invalid_scope")
        if data_scope not in ("account", "tenant", "global_readonly", "global_shared"):
            raise RecordGatewayError("invalid_data_scope")
        if account_column is not None and not account_column:
            raise RecordGatewayError("invalid_scope")
        if data_scope == "global_shared":
            if (not isinstance(write_operations, (list, tuple, frozenset, set)) or not write_operations
                    or any(type(op) is not str or op not in {"insert", "update", "delete"} for op in write_operations)
                    or len(set(write_operations)) != len(write_operations)):
                raise RecordGatewayError("invalid_write_operations")
        elif write_operations is not None:
            raise RecordGatewayError("invalid_write_operations")
        if write_required_permissions is not None and (type(write_required_permissions) is not list or any(type(p) is not str or p not in {"platform:admin"} for p in write_required_permissions)):
            raise RecordGatewayError("invalid_write_permissions")
        self.write_required_permissions=frozenset(write_required_permissions or ())
        self.write_operations = frozenset(write_operations or ())
        self.plugin_id = plugin_id
        self.data_scope_id = data_scope_id
        self.db_path = db_path
        self.tables = {t: frozenset(fs) for t, fs in tables.items()}
        self.tenant_column = tenant_column
        self.account_column = account_column
        self.data_scope = data_scope
        self.revision_table = revision_table
        # 归属列由平台可信上下文维护，插件不得通过 update 改写
        self.ownership_columns = frozenset({tenant_column} | ({account_column} if account_column else set()))

    def _allowed(self, table, fields):
        if table not in self.tables:
            raise RecordGatewayError("table_not_registered")
        allowed = self.tables[table]
        if not fields or not set(fields).issubset(allowed):
            raise RecordGatewayError("field_not_registered")


class RecordGateway:
    """平台侧受限记录查询/更新；一个 scope 绑定一个 data_scope_id。"""

    def __init__(self, scope: RecordScope):
        self.scope = scope
        self._revision_lock = RLock()
        self._revision_reader = None
        self._revision_binding = None
        self._revision_finalizer = None
        self._revision_memo = None

    def _revision_source(self):
        # File identity is only a connection-binding check. Content freshness is
        # checked by SQLite data_version on the SAME connection, never mtime.
        path = Path(self.scope.db_path).resolve(strict=True)
        info = path.stat()
        return (str(path), info.st_dev, info.st_ino, self.scope.data_scope)

    def _forget_revision_reader(self):
        self._revision_memo = None
        self._revision_binding = None
        self._revision_reader = None
        finalizer, self._revision_finalizer = self._revision_finalizer, None
        if finalizer is not None:
            finalizer()

    @contextmanager
    def _revision_guard(self):
        from dsh_plugin_runtime.execution_scope import require_execution_active
        require_execution_active()
        while not self._revision_lock.acquire(timeout=.05):
            require_execution_active()
        try:
            require_execution_active()
            yield
        finally:
            self._revision_lock.release()

    @contextmanager
    def _query_connection(self, storage):
        if not storage:
            with self._connect() as conn:
                yield conn, None, None
            return
        # A connection belongs to this gateway, never a global cache. No read
        # transaction survives a query. The existing provider lock is unchanged.
        with self._revision_guard():
            try:
                binding = self._revision_source()
                if self._revision_reader is None or binding != self._revision_binding:
                    self._forget_revision_reader()
                    conn = self._connect()
                    try:
                        conn.execute('PRAGMA query_only=ON')
                    except BaseException:
                        conn.close()
                        raise
                    self._revision_reader = conn
                    self._revision_binding = binding
                    # Only captures the connection; retaining self would leak it.
                    self._revision_finalizer = weakref.finalize(self, conn.close)
                conn = self._revision_reader
                conn.execute('BEGIN')
                # Inside the read transaction this pins the same SQLite snapshot
                # as revision/count/page, including concurrent WAL commits.
                version = conn.execute('PRAGMA data_version').fetchone()[0]
                if self._revision_source() != binding:
                    raise RecordGatewayError('record_source_changed')
                next_memo = [None]
                yield conn, version, next_memo
                if self._revision_source() != binding:
                    raise RecordGatewayError('record_source_changed')
                from dsh_plugin_runtime.execution_scope import require_execution_active
                require_execution_active()
                conn.commit()
                # Never associate a post-COMMIT version with an older snapshot.
                self._revision_memo = next_memo[0]
            except BaseException:
                conn = self._revision_reader
                try:
                    if conn is not None:
                        conn.rollback()
                finally:
                    self._forget_revision_reader()
                raise

    def _scoped_principal(self, principal):
        """可信主体 + 数据范围授权：仅显式 tenant 数据范围要求 backup:tenant；租户级表不额外加权限。"""
        principal = _real_principal(principal)
        if self.scope.data_scope == "tenant" and "backup:tenant" not in principal.permissions:
            raise PermissionError("backup_tenant_authorization_required")
        return principal

    def _connect(self):
        if self.scope.data_scope == "global_readonly":
            from pathlib import Path
            uri = Path(self.scope.db_path).resolve().as_uri() + "?mode=ro"
            return sqlite3.connect(uri, uri=True, check_same_thread=False)
        return sqlite3.connect(self.scope.db_path, check_same_thread=False)

    def schema(self, table, principal):
        """Observe only the registered table and declared present columns.

        Absence is a successful observation, never a projection of an I/O error.
        Schema metadata does not expose rows or unregistered column names.
        """
        self._scoped_principal(principal)
        if not isinstance(table, str) or table not in self.scope.tables:
            raise RecordGatewayError("table_not_registered")
        quoted = table.replace('"', '""')
        with self._connect() as conn:
            exists = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type IN ('table','view') AND name=?", (table,)).fetchone() is not None
            columns = {row[1] for row in conn.execute(f'PRAGMA table_xinfo("{quoted}")')} if exists else set()
        return {"exists": exists, "columns": sorted(columns.intersection(self.scope.tables[table]))}

    def _writable(self, operation):
        if self.scope.data_scope == "global_readonly":
            raise RecordGatewayError("global_readonly")
        if self.scope.data_scope == "global_shared" and operation not in self.scope.write_operations:
            raise RecordGatewayError("write_operation_not_registered")

    @staticmethod
    def _check_budget(budget):
        if budget is None:
            return
        try:
            budget.check()
        except TimeoutError:
            raise RecordGatewayError("request_timeout") from None
        except ValueError as exc:
            if str(exc) == "cancelled":
                raise RecordGatewayError("request_cancelled") from None
            raise

    @contextmanager
    def _transaction(self, budget):
        self._check_budget(budget)
        if budget is not None:
            budget.record_write_committed=False
            budget.record_affected_ids=[]
        conn = sqlite3.connect(self.scope.db_path, check_same_thread=False, timeout=0)
        limit = time.monotonic() + 5
        try:
            while True:
                self._check_budget(budget)
                try:
                    conn.execute("BEGIN IMMEDIATE")
                    break
                except sqlite3.OperationalError as exc:
                    if getattr(exc, 'sqlite_errorcode', None) not in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
                        raise
                    if budget is None and time.monotonic() >= limit:
                        raise
                    time.sleep(.01)
            try:
                yield conn
                while True:
                    self._check_budget(budget)
                    try:
                        conn.commit()
                        break
                    except sqlite3.OperationalError as exc:
                        if getattr(exc,'sqlite_errorcode',None) not in (sqlite3.SQLITE_BUSY,sqlite3.SQLITE_LOCKED):raise
                        if budget is None and time.monotonic()>=limit:raise
                        time.sleep(.01)
                if budget is not None:budget.record_write_committed=True
            except sqlite3.IntegrityError as exc:
                conn.rollback()
                if getattr(exc, 'sqlite_errorcode', None) in (sqlite3.SQLITE_CONSTRAINT_UNIQUE, sqlite3.SQLITE_CONSTRAINT_PRIMARYKEY):
                    raise RecordGatewayError("record_conflict") from None
                raise RecordGatewayError("record_constraint_failed") from None
            except BaseException:
                conn.rollback()
                raise
        finally:
            conn.close()

    def _filters(self, table, filters):
        if filters is None:
            return "", ()
        if not isinstance(filters, list) or len(filters) > 32:
            raise RecordGatewayError("invalid_filters")
        clauses, values = [], []
        for item in filters:
            if not isinstance(item, dict) or set(item) != {"field", "op", "value"}:
                raise RecordGatewayError("invalid_filter")
            field, op, value = item["field"], item["op"], item["value"]
            self.scope._allowed(table, [field])
            if op == "in":
                if not isinstance(value, list) or len(value) > 600:
                    raise RecordGatewayError("invalid_filter")
                if any(type(v) not in (str, int, float, type(None)) for v in value):
                    raise RecordGatewayError("invalid_filter")
                clauses.append(f"{field} IN ({','.join('?' for _ in value)})" if value else "0")
                values.extend(value)
            elif op == "eq" and type(value) in (str, int, float, type(None)):
                clauses.append(f"{field} IS ?")
                values.append(value)
            elif op == "contains" and isinstance(value, str):
                clauses.append(f"{field} LIKE ?")
                values.append("%" + value + "%")
            else:
                raise RecordGatewayError("invalid_filter")
        return (" AND " + " AND ".join(clauses) if clauses else ""), tuple(values)

    def _order(self, table, order_by, *, storage_column=None):
        if order_by is None:
            return storage_column or "id"
        if not isinstance(order_by, list) or len(order_by) > 8:
            raise RecordGatewayError("invalid_order")
        parts, fields = [], set()
        for item in order_by:
            if not isinstance(item, dict) or set(item) != {"field", "direction"}:
                raise RecordGatewayError("invalid_order")
            field, direction = item["field"], item["direction"]
            self.scope._allowed(table, [field])
            if direction not in ("asc", "desc") or field in fields:
                raise RecordGatewayError("invalid_order")
            fields.add(field)
            parts.append(f"{field} {direction.upper()}")
        if storage_column is not None:
            parts.append(storage_column + " ASC")
        elif "id" not in fields:
            parts.append("id ASC")
        return ", ".join(parts)

    def _storage_column(self, conn, table):
        if self.scope.data_scope not in ("global_readonly", "global_shared"):
            raise RecordGatewayError("storage_order_unsupported")
        return self.storage_order_column(conn,table)

    @staticmethod
    def storage_order_column(conn,table):
        # Only a real rowid table with an unshadowed built-in alias is supported.
        tables = conn.execute("PRAGMA main.table_list").fetchall()
        if not any(row[0] == "main" and row[1] == table and row[2] == "table" and row[4] == 0 for row in tables):
            raise RecordGatewayError("storage_order_unsupported")
        quoted = '"' + table.replace('"', '""') + '"'
        columns = {row[1].casefold() for row in conn.execute("PRAGMA main.table_xinfo(" + quoted + ")")}
        for alias in ("rowid", "_rowid_", "oid"):
            if alias not in columns:
                return alias
        raise RecordGatewayError("storage_order_unsupported")

    def _rows_in(self, conn, table, tenant, account):
        scope = self.scope
        conn.row_factory = sqlite3.Row
        if scope.data_scope == "global_shared":
            column = self._storage_column(conn, table)
            cur = conn.execute(f"SELECT * FROM {table} ORDER BY {column}")
        elif scope.data_scope == "global_readonly":
            cur = conn.execute(f"SELECT * FROM {table} ORDER BY id")
        elif scope.account_column is None:
            cur = conn.execute(
                f"SELECT * FROM {table} WHERE {scope.tenant_column}=? ORDER BY id",
                (tenant,))
        elif scope.data_scope == "tenant":
            cur = conn.execute(
                f"SELECT * FROM {table} WHERE {scope.tenant_column}=? AND {scope.account_column} != '' ORDER BY id",
                (tenant,))
        else:
            cur = conn.execute(
                f"SELECT * FROM {table} WHERE {scope.tenant_column}=? AND {scope.account_column}=? ORDER BY id",
                (tenant, account))
        return [dict(r) for r in cur.fetchall()]

    def _where(self, tenant, account):
        scope = self.scope
        if scope.data_scope in ("global_readonly", "global_shared"):
            return ("1", ())
        if scope.account_column is None:
            return (f"{scope.tenant_column}=?", (tenant,))
        if scope.data_scope == "tenant":
            return (f"{scope.tenant_column}=? AND {scope.account_column} != ''", (tenant,))
        return (f"{scope.tenant_column}=? AND {scope.account_column}=?", (tenant, account))

    def count(self, table, principal, *, filters=None):
        principal = self._scoped_principal(principal)
        if table not in self.scope.tables:
            raise RecordGatewayError("table_not_registered")
        tenant, account = principal.tenant_id, principal.account_id
        where, params = self._where(tenant, account)
        extra, filter_values = self._filters(table, filters)
        with self._connect() as conn:
            n = conn.execute(f"SELECT COUNT(*) FROM {table} WHERE {where}{extra}", (*params, *filter_values)).fetchone()[0]
        return n

    def get_by_id(self, table, select_fields, principal, record_id):
        """按主键取单条（不依赖分页截断），保持同作用域过滤。"""
        principal = self._scoped_principal(principal)
        self.scope._allowed(table, select_fields)
        if not isinstance(record_id, str) or not record_id:
            raise RecordGatewayError("invalid_record_id")
        tenant, account = principal.tenant_id, principal.account_id
        where, params = self._where(tenant, account)
        with self._connect() as conn:
            conn.row_factory = sqlite3.Row
            row = conn.execute(
                f"SELECT * FROM {table} WHERE id=? AND {where}", (record_id, *params)).fetchone()
        if row is None:
            return None
        return {k: dict(row)[k] for k in select_fields}

    def insert(self, table, rows, principal, *, budget=None):
        """受限插入：字段白名单 + 归属列由平台注入（不接自报 tenant/account）。"""
        principal = self._scoped_principal(principal)
        if not self.scope.write_required_permissions.issubset(principal.permissions):raise PermissionError("record_write_permission_required")
        self._writable("insert")
        scope = self.scope
        if not isinstance(rows, list) or not rows:
            raise RecordGatewayError("invalid_records")
        fields = set()
        for r in rows:
            if not isinstance(r, dict):
                raise RecordGatewayError("invalid_record")
            fields |= set(r.keys())
        if fields & scope.ownership_columns:
            raise RecordGatewayError("ownership_field_not_writable")
        scope._allowed(table, fields)
        tenant = principal.tenant_id
        import uuid
        with self._transaction(budget) as conn:
            for r in rows:
                self._check_budget(budget)
                data = {k: v for k, v in r.items() if k in scope.tables[table]}
                if scope.data_scope != "global_shared":
                    data[scope.tenant_column] = tenant
                    if scope.account_column is not None:
                        data[scope.account_column] = principal.account_id
                if "id" not in data:
                    data["id"] = str(uuid.uuid4())
                cols = ", ".join(data.keys())
                marks = ", ".join(["?"] * len(data))
                conn.execute(f"INSERT INTO {table} ({cols}) VALUES ({marks})", tuple(data.values()))
                if budget is not None:budget.record_affected_ids.append(data['id'])

        return {"ok": True}

    def delete(self, table, record_ids, principal, expected_revision=None, *, budget=None):
        """受限删除：按主键删除同作用域行，不接受任意 WHERE。"""
        principal = self._scoped_principal(principal)
        if not self.scope.write_required_permissions.issubset(principal.permissions):raise PermissionError("record_write_permission_required")
        self._writable("delete")
        if table not in self.scope.tables:
            raise RecordGatewayError("table_not_registered")
        if not isinstance(record_ids, list) or not record_ids:
            raise RecordGatewayError("invalid_records")
        tenant, account = principal.tenant_id, principal.account_id
        where, params = self._where(tenant, account)
        with self._transaction(budget) as conn:
            if expected_revision is not None:
                current = self._rows_in(conn, table, tenant, account)
                if expected_revision != _opaque_revision(current):
                    raise RecordGatewayError("revision_conflict")
            for rid in record_ids:
                self._check_budget(budget)
                cursor=conn.execute(f"DELETE FROM {table} WHERE id=? AND {where}", (rid, *params))
                if budget is not None and cursor.rowcount:budget.record_affected_ids.append(rid)

        return {"ok": True}

    def query(self, table, select_fields, principal, limit, offset=0, expected_revision=None, *, filters=None, order_by=None, tie_breaker="id"):
        """可信主体 + 字段白名单 + 租户/账号过滤 + 预算；revision 用同一作用范围全表行。"""
        principal = self._scoped_principal(principal)
        scope = self.scope
        scope._allowed(table, select_fields)
        if not isinstance(limit, int) or limit <= 0 or limit > 500:
            raise RecordGatewayError("invalid_budget")
        if not isinstance(offset, int) or offset < 0:
            raise RecordGatewayError("invalid_offset")
        tenant, account = principal.tenant_id, principal.account_id
        where, params = self._where(tenant, account)
        extra, filter_values = self._filters(table, filters)
        if type(tie_breaker) is not str or tie_breaker not in ("id", "storage"):
            raise RecordGatewayError("invalid_order")
        if tie_breaker == "storage" and scope.data_scope not in ("global_readonly", "global_shared"):
            raise RecordGatewayError("storage_order_unsupported")
        order = self._order(table, order_by)
        with self._query_connection(tie_breaker == "storage") as (conn, version, next_memo):
            # One read transaction binds revision, count and page to one snapshot.
            if version is None:
                conn.execute("BEGIN")
            if tie_breaker == "storage":
                column = self._storage_column(conn, table)
                order = self._order(table, order_by, storage_column=column)
                conn.row_factory = sqlite3.Row
                memo = self._revision_memo
                if (expected_revision is not None and memo is not None
                        and memo == (table, version, expected_revision)):
                    revision = memo[2]
                else:
                    rows = [dict(row) for row in conn.execute(
                        f"SELECT * FROM {table} WHERE {where} ORDER BY {column} ASC", params)]
                    revision = _opaque_revision(rows)
                next_memo[0] = (table, version, revision)
            else:
                rows = self._rows_in(conn, table, tenant, account)
                revision = _opaque_revision(rows)
            if expected_revision is not None and expected_revision != revision:
                raise RecordGatewayError("revision_conflict")
            total = conn.execute(f"SELECT COUNT(*) FROM {table} WHERE {where}{extra}",
                                 (*params, *filter_values)).fetchone()[0]
            page = conn.execute(f"SELECT * FROM {table} WHERE {where}{extra} ORDER BY {order} LIMIT ? OFFSET ?",
                                (*params, *filter_values, limit, offset)).fetchall()
        return {
            "rows": [{k: r[k] for k in select_fields} for r in page],
            "total": total,
            "revision": revision,
        }

    def update(self, table, rows, principal, expected_revision, *, budget=None):
        """受限更新：字段白名单 + 同事务 revision CAS + 租户/账号过滤，不接受任意 WHERE。"""
        principal = self._scoped_principal(principal)
        if not self.scope.write_required_permissions.issubset(principal.permissions):raise PermissionError("record_write_permission_required")
        self._writable("update")
        scope = self.scope
        if not isinstance(rows, list):
            raise RecordGatewayError("invalid_records")
        fields = set()
        for r in rows:
            if not isinstance(r, dict) or "id" not in r:
                raise RecordGatewayError("invalid_record")
            fields |= set(r.keys())
        if fields & scope.ownership_columns:
            raise RecordGatewayError("ownership_field_not_writable")
        scope._allowed(table, fields - {"id"})
        tenant, account = principal.tenant_id, principal.account_id
        with self._transaction(budget) as conn:
            current = self._rows_in(conn, table, tenant, account)
            revision = _opaque_revision(current)
            if expected_revision is None or expected_revision != revision:
                raise RecordGatewayError("revision_conflict")
            for r in rows:
                self._check_budget(budget)
                before_changes=conn.total_changes
                allowed = {k: v for k, v in r.items() if k != "id" and k in scope.tables[table]}
                cols = ", ".join(allowed.keys())
                marks = ", ".join(["?"] * len(allowed))
                if scope.data_scope == "global_shared":
                    conn.execute(f"UPDATE {table} SET ({cols}) = ({marks}) WHERE id=?", (*allowed.values(), r["id"]))
                elif scope.account_column is None:
                    conn.execute(f"UPDATE {table} SET ({cols}) = ({marks}) WHERE id=? AND {scope.tenant_column}=?",
                                 (*allowed.values(), r["id"], tenant))
                elif scope.data_scope == "tenant":
                    conn.execute(f"UPDATE {table} SET ({cols}) = ({marks}) WHERE id=? AND {scope.tenant_column}=? AND {scope.account_column} != ''",
                                 (*allowed.values(), r["id"], tenant))
                else:
                    conn.execute(f"UPDATE {table} SET ({cols}) = ({marks}) WHERE id=? AND {scope.tenant_column}=? AND {scope.account_column}=?",
                                 (*allowed.values(), r["id"], tenant, account))
                if budget is not None and conn.total_changes>before_changes:budget.record_affected_ids.append(r['id'])
            new_rows = self._rows_in(conn, table, tenant, account)
            new_revision=_opaque_revision(new_rows)
        return {"revision":new_revision}
