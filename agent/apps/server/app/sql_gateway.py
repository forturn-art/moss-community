"""Sole, bounded business SQL execution. SQLite's compiler enforces read policy.

No caller supplies a URL or identity. Hive uses a host-owned asynchronous adapter;
other drivers stay unavailable until their contracts have been verified.
"""
from __future__ import annotations

from importlib.util import find_spec
import hashlib
import json
import math
from pathlib import Path
import re
import sqlite3
import time
import uuid

from dsh_plugin_runtime.host import SQLResult
from dsh_plugin_runtime.security import mask_value
from .store import DATA_DIR
from .sql_policy import validate_read_query

_SAFE_FUNCTIONS = frozenset('abs avg coalesce count date datetime glob ifnull instr julianday length like lower ltrim max min nullif replace round rtrim strftime substr substring sum time total trim typeof upper'.split())
_SENSITIVE = re.compile(r'(?:^|_)(?:password|secret|token|phone|email|certno|idcard|name|address)(?:$|_)|姓名|身份证|手机号', re.I)


def sensitive_column(name):
    return bool(_SENSITIVE.search(name or '')) or mask_value(name, '123456789012345678') != '123456789012345678'

def object_allowed(grants, table, column):
    for grant in grants:
        tables = grant["table_whitelist"]
        columns = grant["column_whitelist"]
        if tables is not None and table.casefold() not in {x.casefold() for x in tables}:
            continue
        if columns is not None and column:
            allowed = next((v for k, v in columns.items() if k.casefold() == table.casefold()), [])
            if column.casefold() not in {x.casefold() for x in allowed}:
                continue
        return True
    return False



def _hive_driver():
    if find_spec('pyhive') is None:
        raise PermissionError('driver_unavailable')
    from . import sql_drivers
    return sql_drivers


class SQLGateway:
    def __init__(self, connection_store, audit_store):
        self.store = connection_store
        self.audit = audit_store

    def execute(self, principal, connection_id, statement, purpose, export_mode=False,
                *, params=None, limit=1000, timeout=30, cancelled=None):
        started = time.monotonic()
        audit_id = uuid.uuid4().hex
        meta = {'columns': [], 'row_count': 0, 'truncated': False}
        error = ''
        rows = []
        conn = None
        deny = []
        accessed = set()
        read_grants = []
        export_grants = []
        try:
            if not principal.tenant_id or not principal.account_id:
                error = 'forbidden'
            registered = self.store.get_connection(connection_id)
            if registered is None or (registered['owner_scope'] == 'tenant' and registered['tenant_id'] != principal.tenant_id):
                error = 'not_found'
            elif not self.store.check_access(connection_id, principal):
                error = 'forbidden'
            if not error:
                read_grants = self.store.access_grants(connection_id, principal)
                if export_mode:
                    export_grants = self.store.access_grants(connection_id, principal, "data:export")
                    if not export_grants:
                        error = "export_forbidden"
            if not error:
                if (type(limit) is not int or not 1 <= limit <= 1000 or
                        type(timeout) not in (int, float) or not math.isfinite(timeout) or not 0 < timeout <= 30 or
                        not isinstance(statement, str) or len(statement) > 60000 or
                        not isinstance(params or {}, dict) or type(export_mode) is not bool or
                        not isinstance(purpose, str) or not 0 < len(purpose) <= 1000 or
                        params is not None and not isinstance(params,dict)):
                    error = 'invalid_request'
                elif not re.match(r'^\s*(?:SELECT|WITH)\b', statement, re.I):
                    error = 'readonly_required'
                elif registered['connection_type'] not in ('sqlite', 'hive'):
                    error = 'driver_unavailable'
            if not error:
                validate_read_query(statement, registered['connection_type'])
            if not error and registered['connection_type'] == 'sqlite':
                path = self._sqlite_path(registered)
            if not error and registered['connection_type'] == 'sqlite':
                deadline = started + timeout
                conn = sqlite3.connect(path.as_uri() + '?mode=ro', uri=True,
                    timeout=min(timeout, 1), cached_statements=0)
                conn.execute('PRAGMA query_only=ON')
                conn.enable_load_extension(False)
                conn.setlimit(sqlite3.SQLITE_LIMIT_SQL_LENGTH, 60000)
                conn.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, 1024 * 1024)
                conn.setlimit(sqlite3.SQLITE_LIMIT_COLUMN, 200)
                def authorize(action, first, second, database, source):
                    if action in (sqlite3.SQLITE_SELECT, sqlite3.SQLITE_RECURSIVE):
                        return sqlite3.SQLITE_OK
                    if action == sqlite3.SQLITE_READ:
                        if database not in (None, 'main') or first.lower().startswith('sqlite_'):
                            deny.append('object_forbidden')
                        elif not object_allowed(read_grants, first, second) or (
                                export_mode and not object_allowed(export_grants, first, second)):
                            deny.append('object_forbidden')
                        elif sensitive_column(second):
                            deny.append('sensitive_query_requires_projection')
                        else:
                            accessed.add((first, second))
                            return sqlite3.SQLITE_OK
                    elif action == sqlite3.SQLITE_FUNCTION and (second or first or '').lower() in _SAFE_FUNCTIONS:
                        return sqlite3.SQLITE_OK
                    else:
                        deny.append('readonly_required')
                    return sqlite3.SQLITE_DENY
                def interrupted():
                    return int(time.monotonic() >= deadline or bool(cancelled and cancelled()))
                conn.set_authorizer(authorize)
                conn.set_progress_handler(interrupted, 500)
                cursor = conn.execute(statement, params or {})
                if cursor.description is None:
                    error = 'readonly_required'
                else:
                    columns = [x[0] for x in cursor.description]
                    if len(set(columns)) != len(columns):
                        error = 'duplicate_columns'
                    else:
                        values = []
                        result_bytes = 0
                        for _ in range(limit + 1):
                            row = cursor.fetchone()
                            if row is None:
                                break
                            if any(isinstance(value, bytes) for value in row):
                                error = 'binary_result_not_supported'
                                break
                            result_bytes += len(json.dumps(row, ensure_ascii=False, allow_nan=False).encode())
                            if result_bytes > 4 * 1024 * 1024:
                                error = 'result_too_large'
                                break
                            values.append(row)
                        rows = [dict(zip(columns, row)) for row in values[:limit]]
                        if interrupted():
                            error = 'cancelled' if cancelled and cancelled() else 'timeout'
                        elif not error:
                            meta.update(columns=columns, row_count=len(rows), truncated=len(values) > limit)
            if not error and registered['connection_type'] == 'hive':
                driver = _hive_driver()
                def allowed(table, column):
                    return object_allowed(read_grants, table, column) and (
                        not export_mode or object_allowed(export_grants, table, column))
                database = registered['database']
                _, tables = driver.hive_sources(statement, database, allowed, accessed)
                conn = driver.connect_hive(registered, started + timeout, cancelled)
                schema = {table: conn.describe(table, database) for table in tables}
                bounded = driver.prepare_hive_query(statement, database, schema, allowed,
                    sensitive_column, accessed, params or {}, limit)
                rows, driver_meta = conn.query(bounded, limit)
                meta.update(driver_meta)
        except PermissionError as exc:
            error = str(exc)
        except (sqlite3.Error, OSError, ValueError, TypeError):
            error = (deny[0] if deny else 'cancelled' if cancelled and cancelled() else
                     'timeout' if isinstance(timeout, (int, float)) and time.monotonic() - started >= timeout else 'query_failed')
        finally:
            if conn is not None:
                try:
                    conn.close()
                except Exception:
                    error = 'cleanup_required'
        if not error:
            current_read = self.store.access_grants(connection_id, principal)
            current_export = self.store.access_grants(connection_id, principal, "data:export") if export_mode else []
            if not current_read or (export_mode and not current_export) or any(
                    not object_allowed(current_read, table, column) or
                    (export_mode and not object_allowed(current_export, table, column))
                    for table, column in accessed):
                error = 'forbidden'
        if error:
            rows = []
            meta.update(columns=[], row_count=0, truncated=False)
        meta['elapsed_ms'] = round((time.monotonic() - started) * 1000, 3)
        # Never retain SQL literals, binding values, result cells or driver messages.
        record = {'audit_id': audit_id, 'connection_id': connection_id,
                  'fingerprint': hashlib.sha256(statement.encode() if isinstance(statement, str) else b'').hexdigest(),
                  'purpose': purpose if purpose in ('查询', '导出', '后台调试', '会话查数', 'schema') else '自定义查询',
                  'purpose_fingerprint': hashlib.sha256(str(purpose).encode()).hexdigest(), 'ok': not bool(error), 'error_code': error,
                  'row_count': len(rows), 'truncated': meta['truncated'],
                  'elapsed_ms': meta['elapsed_ms'], 'export_mode': export_mode}
        try:
            self.audit.record('数据库查询', connection_id, json.dumps(record, ensure_ascii=False),
                              tenant=principal.tenant_id, account=principal.account_id)
        except Exception:
            return SQLResult(ok=False, error_code='audit_unavailable', meta={'elapsed_ms': meta['elapsed_ms']})
        return SQLResult(ok=not bool(error), rows=rows, meta=meta, error_code=error, audit_id=audit_id)


    def _sqlite_path(self, registered):
        path = Path(registered['database']).expanduser().resolve(strict=True)
        protected = DATA_DIR.resolve()
        if path == self.store.db_path.resolve() or path.samefile(self.store.db_path) or path == protected or protected in path.parents:
            raise PermissionError('internal_database_forbidden')
        # Hardlinks hide an internal file's origin; accept only a single canonical inode link.
        if path.stat().st_nlink > 1:
            raise PermissionError('internal_database_forbidden')
        if not path.is_file():
            raise OSError('connection_unavailable')
        return path

    def schema(self, principal, connection_id):
        """Only authorized live objects, never the old global schema text or data rows."""
        from dsh_plugin_runtime.host import require_principal
        require_principal(principal)
        registered = self.store.get_connection(connection_id)
        if not registered or (registered['owner_scope'] == 'tenant' and registered['tenant_id'] != principal.tenant_id):
            return SQLResult(ok=False, error_code='not_found')
        policies = self.store.access_grants(connection_id, principal)
        if not policies:
            return SQLResult(ok=False, error_code='forbidden')
        if registered['connection_type'] not in ('sqlite', 'hive'):
            return SQLResult(ok=False, error_code='driver_unavailable')
        started = time.monotonic()
        rows = []
        audit_id = uuid.uuid4().hex
        error = ''
        try:
            if registered['connection_type'] == 'sqlite':
                path = self._sqlite_path(registered)
                connection = sqlite3.connect(path.as_uri() + '?mode=ro', uri=True, timeout=1, cached_statements=0)
                try:
                    connection.execute('PRAGMA query_only=ON')
                    connection.set_progress_handler(lambda: int(time.monotonic() - started >= 5), 500)
                    objects = connection.execute("SELECT name FROM sqlite_schema WHERE type IN ('table','view') AND name NOT LIKE 'sqlite_%' ORDER BY name LIMIT 1001").fetchall()
                    if len(objects) > 1000:
                        raise ValueError('schema_too_large')
                    for (table,) in objects:
                        if not object_allowed(policies, table, ''):
                            continue
                        quoted = table.replace('"', '""')
                        fields = connection.execute(f'PRAGMA table_info("{quoted}")').fetchall()
                        columns = [{'name': field[1], 'type': field[2]} for field in fields
                                   if not sensitive_column(field[1]) and object_allowed(policies, table, field[1])]
                        if columns:
                            rows.append({'name': table, 'columns': columns})
                    current = self.store.access_grants(connection_id, principal)
                    if not current or any(not object_allowed(current, row['name'], field['name'])
                                          for row in rows for field in row['columns']):
                        error = 'forbidden'
                finally:
                    connection.close()
            else:
                connection = _hive_driver().connect_hive(registered, started + 5, None)
                try:
                    for table in connection.tables():
                        if not object_allowed(policies, table, ''):
                            continue
                        columns = [{'name': name, 'type': field_type}
                            for name, field_type in connection.describe(table, registered['database']).items()
                            if not sensitive_column(name) and object_allowed(policies, table, name)]
                        if columns:
                            rows.append({'name': table, 'columns': columns})
                    current = self.store.access_grants(connection_id, principal)
                    if not current or any(not object_allowed(current, row['name'], field['name'])
                            for row in rows for field in row['columns']):
                        error = 'forbidden'
                finally:
                    connection.close()
        except PermissionError as exc:
            error = str(exc)
        except (OSError, sqlite3.Error, ValueError):
            error = 'schema_unavailable'
        if error:
            rows = []
        elapsed = round((time.monotonic() - started) * 1000, 3)
        try:
            self.audit.record('数据库查询', connection_id, json.dumps({'audit_id': audit_id,
                'connection_id': connection_id, 'purpose': 'schema', 'ok': not bool(error),
                'fingerprint': hashlib.sha256(b'authorized-schema').hexdigest(),
                'purpose_fingerprint': hashlib.sha256(b'schema').hexdigest(),
                'error_code': error, 'row_count': len(rows), 'elapsed_ms': elapsed,
                'truncated': False, 'export_mode': False}),
                tenant=principal.tenant_id, account=principal.account_id)
        except Exception:
            return SQLResult(ok=False, error_code='audit_unavailable')
        return SQLResult(ok=not error, rows=rows, error_code=error, audit_id=audit_id,
                         meta={'elapsed_ms': elapsed, 'row_count': len(rows)})
