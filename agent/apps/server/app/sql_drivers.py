"""Host-owned Hive adapter. Plugins only consume the public SQL gateway."""
from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
import json
import logging
import math
import re
import time

from thrift.transport.TSocket import TSocket
from thrift.transport.TTransport import TTransportException
from thrift.protocol.TProtocol import TProtocolException

from .sql_policy import validate_read_query


class DriverError(PermissionError):
    """Stable error code; never include SQL, credentials or vendor messages."""


_PURE_FUNCTIONS = frozenset('ABS AVG COALESCE COUNT LENGTH LOWER LTRIM MAX MIN NULLIF ROUND RTRIM SUBSTRING SUM TRIM UPPER CAST CASE IF CURRENT_DATE CURRENT_TIMESTAMP DATE_DIFF EXTRACT YEAR MONTH DAY REPLACE CONCAT'.split())
_IDENTIFIER = re.compile(r'^[\w\u4e00-\u9fff]+$', re.UNICODE)


def hive_sources(statement, database, allowed, accessed):
    """Resolve physical sources before opening a connection or reading metadata."""
    from sqlglot import exp, parse_one
    from sqlglot.optimizer.scope import traverse_scope
    try:
        validate_read_query(statement, 'hive')
    except PermissionError as exc:
        raise DriverError(str(exc)) from None
    if not _IDENTIFIER.fullmatch(database or ''):
        raise DriverError('invalid_connection')
    query = parse_one(statement, read='hive')
    for node in query.walk():
        if isinstance(node, (exp.QueryTransform, exp.Lateral)):
            raise DriverError('readonly_required')
        if isinstance(node, exp.Func):
            name = node.name.upper() if isinstance(node, exp.Anonymous) else node.sql_name()
            if name not in _PURE_FUNCTIONS:
                raise DriverError('readonly_required')
    tables = {}
    try:
        for scope in traverse_scope(query):
            for _, source in scope.selected_sources.values():
                if not isinstance(source, exp.Table):
                    continue
                if (not isinstance(source.this, exp.Identifier) or source.catalog or
                        source.db and source.db.casefold() != database.casefold()):
                    raise DriverError('object_forbidden')
                name = source.name
                if not _IDENTIFIER.fullmatch(name) or not allowed(name, ''):
                    raise DriverError('object_forbidden')
                accessed.add((name, ''))
                tables[name] = source
    except DriverError:
        raise
    except Exception:
        raise DriverError('query_invalid') from None
    return query, tables


def prepare_hive_query(statement, database, schema, allowed, sensitive, accessed, params, limit):
    """Use live schema and lexical scopes, including fields used only by predicates."""
    from sqlglot import exp
    from sqlglot.optimizer.qualify import qualify
    from sqlglot.optimizer.scope import traverse_scope
    query, _ = hive_sources(statement, database, allowed, accessed)
    try:
        query = qualify(query, dialect='hive', db=database,
                        schema={database: schema}, identify=False,
                        quote_identifiers=False, validate_qualify_columns=True, infer_schema=False)
        for scope in traverse_scope(query):
            for column in scope.columns:
                source = scope.sources.get(column.table)
                if isinstance(source, exp.Table):
                    if not allowed(source.name, column.name):
                        raise DriverError('object_forbidden')
                    if sensitive(column.name):
                        raise DriverError('sensitive_query_requires_projection')
                    accessed.add((source.name, column.name))
            for star in scope.expression.find_all(exp.Star):
                if not isinstance(star.parent, exp.Count):
                    raise DriverError('query_invalid')
        used = set()
        for placeholder in list(query.find_all(exp.Placeholder)):
            name = placeholder.name
            if not name or name not in params:
                raise DriverError('invalid_parameters')
            value = params[name]
            if type(value) not in (str, int, float, bool, type(None)) or (
                    isinstance(value, float) and not math.isfinite(value)):
                raise DriverError('invalid_parameters')
            placeholder.replace(exp.convert(value))
            used.add(name)
        if set(params) != used:
            raise DriverError('invalid_parameters')
        old_limit = query.args.get('limit')
        maximum = limit + 1
        if old_limit:
            value = old_limit.expression
            if not isinstance(value, exp.Literal) or not value.is_int or int(value.this) < 0:
                raise DriverError('invalid_request')
            maximum = min(maximum, int(value.this))
        sql = query.limit(maximum).sql(dialect='hive')
        if len(sql) > 60000:
            raise DriverError('invalid_request')
        validate_read_query(sql, 'hive')
        return sql
    except DriverError:
        raise
    except Exception:
        raise DriverError('query_invalid') from None


class _NoVendorQueryLog(logging.Filter):
    def filter(self, record):
        return False


class DeadlineSocket(TSocket):
    """Bound every transport read/write, including fragmented RPC messages."""
    def __init__(self, host, port, deadline):
        super().__init__(host, port)
        self.deadline = deadline

    def _budget(self):
        remaining = self.deadline-time.monotonic()
        if remaining <= 0:
            raise TimeoutError('RPC deadline')
        self.setTimeout(max(1, min(3000, int(remaining*1000))))

    def open(self):
        self._budget()
        super().open()
        self._budget()

    def read(self, size):
        self._budget()
        data=super().read(size)
        self._budget()
        return data

    def write(self, data):
        self._budget()
        super().write(data)
        self._budget()


def connect_hive(registered, deadline, cancelled):
    """Pinned public thrift transport hook; never infer authentication from a password."""
    from pyhive.hive import Connection, get_installed_sasl
    from thrift_sasl import TSaslClientTransport
    if registered.get('password_encrypted'):
        raise DriverError('auth_configuration_required')
    if cancelled and cancelled():
        raise DriverError('cancelled')
    if time.monotonic() >= deadline:
        raise DriverError('timeout')
    host, port = registered.get('host'), registered.get('port')
    database, username = registered.get('database'), registered.get('username') or 'hive'
    if not host or type(port) is not int or not 0 < port < 65536 or not _IDENTIFIER.fullmatch(database or ''):
        raise DriverError('invalid_connection')
    logger = logging.getLogger('pyhive.hive')
    if not any(isinstance(f, _NoVendorQueryLog) for f in logger.filters):
        logger.addFilter(_NoVendorQueryLog())
    socket = DeadlineSocket(host, port, deadline)
    transport = TSaslClientTransport(lambda: get_installed_sasl(host=host,
        sasl_auth='PLAIN', service=None, username=username, password='x'), 'PLAIN', socket)
    try:
        connection = Connection(thrift_transport=transport, username=username, database=database,
            configuration={'hive.query.timeout.seconds': str(max(1, math.ceil(deadline-time.monotonic()))),
                           'hive.server2.long.polling.timeout': '100ms'})
        return HiveDriver(connection, deadline=deadline, cancelled=cancelled,
                          transport=transport, socket=socket)
    except Exception:
        transport.close()
        raise DriverError('connection_unavailable') from None


class HiveDriver:
    def __init__(self, connection, *, deadline, cancelled, transport=None, socket=None):
        self.connection = connection
        self.deadline = deadline if deadline is not None else time.monotonic()+30
        self.cancelled = cancelled
        self.transport = transport
        self.closed = False
        self.socket = socket
        self.broken = False

    def _stop(self):
        if self.cancelled and self.cancelled():
            return 'cancelled'
        if time.monotonic() >= self.deadline:
            return 'timeout'
        return ''

    def _rpc(self, operation, *, cleanup=False, cleanup_deadline=None):
        if self.broken:
            raise DriverError('cleanup_required')
        if self.socket is not None:
            self.socket.deadline = (cleanup_deadline or time.monotonic()+3) if cleanup else self.deadline
        try:
            return operation()
        except (TTransportException, TProtocolException, OSError, EOFError):
            self.broken = True
            if self.transport is not None:
                self.transport.close()
            raise DriverError('cleanup_required') from None

    def _cancel(self, cursor):
        cleanup_deadline=time.monotonic()+3
        self._rpc(cursor.cancel, cleanup=True, cleanup_deadline=cleanup_deadline)
        from TCLIService.ttypes import TOperationState as State
        while time.monotonic()<cleanup_deadline:
            state=self._rpc(lambda: cursor.poll(get_progress_update=False), cleanup=True, cleanup_deadline=cleanup_deadline).operationState
            if state in (State.CANCELED_STATE, State.TIMEDOUT_STATE, State.FINISHED_STATE, State.CLOSED_STATE, State.ERROR_STATE):
                return
            time.sleep(.02)
        raise DriverError('cleanup_required')

    def query(self, statement, limit):
        from TCLIService.ttypes import TOperationState as State
        error = self._stop()
        if error:
            raise DriverError(error)
        cursor = self.connection.cursor()
        cursor.arraysize = min(limit+1, 1001)
        accepted = False
        try:
            self._rpc(lambda: cursor.execute(statement, async_=True))
            accepted = True
            while True:
                stop = self._stop()
                if stop:
                    try:
                        self._cancel(cursor)
                    except Exception:
                        raise DriverError('cleanup_required') from None
                    accepted = False
                    raise DriverError(stop)
                state = self._rpc(lambda: cursor.poll(get_progress_update=False)).operationState
                if state == State.FINISHED_STATE:
                    accepted = False
                    break
                if state in (State.CANCELED_STATE, State.TIMEDOUT_STATE):
                    accepted = False
                    raise DriverError('cancelled' if state == State.CANCELED_STATE else 'timeout')
                if state in (State.ERROR_STATE, State.CLOSED_STATE, State.UKNOWN_STATE):
                    accepted = False
                    raise DriverError('query_failed')
                time.sleep(.02)
            columns = [field[0] for field in self._rpc(lambda: cursor.description) or []]
            if not columns or len(columns)>200 or len(set(columns))!=len(columns):
                raise DriverError('invalid_result')
            rows, size = [], 0
            for _ in range(limit+1):
                if self._stop():
                    raise DriverError(self._stop())
                row = self._rpc(cursor.fetchone)
                if row is None:
                    break
                values=[]
                for value in row:
                    if isinstance(value, Decimal): value=format(value, 'f')
                    elif isinstance(value, (date,datetime)): value=value.isoformat()
                    if isinstance(value, bytes): raise DriverError('binary_result_not_supported')
                    values.append(value)
                size += len(json.dumps(values,ensure_ascii=False,allow_nan=False).encode())
                if size>4*1024*1024: raise DriverError('result_too_large')
                rows.append(dict(zip(columns,values)))
            return rows[:limit], {'columns':columns,'row_count':min(len(rows),limit),
                                  'truncated':len(rows)>limit}
        except DriverError:
            raise
        except Exception:
            if accepted:
                try: self._cancel(cursor)
                except Exception: raise DriverError('cleanup_required') from None
            raise DriverError('query_failed') from None
        finally:
            if not self.broken:
                try: self._rpc(cursor.close, cleanup=True)
                except Exception: raise DriverError('cleanup_required') from None

    def describe(self, table, database):
        if not _IDENTIFIER.fullmatch(table) or not _IDENTIFIER.fullmatch(database):
            raise DriverError('object_forbidden')
        rows, meta=self.query(f'DESCRIBE FORMATTED `{database}`.`{table}`',1000)
        if meta['truncated']: raise DriverError('schema_too_large')
        kinds=[str(list(row.values())[1]).strip().upper() for row in rows
               if len(row)>1 and str(next(iter(row.values())) or '').strip()=='Table Type:']
        if not kinds or kinds[0] not in ('MANAGED_TABLE','EXTERNAL_TABLE'):
            raise DriverError('view_not_supported')
        columns={}
        in_fields=True
        for row in rows:
            values=list(row.values())
            name=str(values[0] or '').strip()
            if name.startswith('#'):
                in_fields=name.lower().startswith('# col_name')
                continue
            if not name:
                if columns: in_fields=False
                continue
            if not in_fields: continue
            if len(values)<2 or not _IDENTIFIER.fullmatch(name): raise DriverError('schema_unavailable')
            columns[name]=str(values[1] or '')
        if not columns or len(columns)>200: raise DriverError('schema_unavailable')
        return columns

    def tables(self):
        rows, meta=self.query('SHOW TABLES',1000)
        if meta['truncated']: raise DriverError('schema_too_large')
        return [str(next(iter(row.values()))) for row in rows]

    def close(self):
        if self.closed: return
        self.closed=True
        try: self._rpc(self.connection.close, cleanup=True)
        except Exception:
            raise DriverError('cleanup_required') from None
        finally:
            if self.transport is not None: self.transport.close()
