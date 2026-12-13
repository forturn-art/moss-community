"""Syntax-only read policy. Source/column authorization belongs to the SQL gateway."""
from __future__ import annotations

_DIALECTS = {"sqlite": "sqlite", "hive": "hive", "mysql": "mysql", "postgresql": "postgres"}

def validate_read_query(statement: str, connection_type: str) -> None:
    dialect = _DIALECTS.get(connection_type)
    if dialect is None:
        raise PermissionError("driver_unavailable")
    try:
        import sqlglot
        from sqlglot import exp
        from sqlglot.errors import SqlglotError
    except ImportError:
        raise PermissionError("parser_unavailable") from None
    try:
        parsed = sqlglot.parse(statement, read=dialect)
        queries = [node for node in parsed if node is not None]
        if len(queries) != 1:
            raise PermissionError("readonly_required")
        query = queries[0]
        if not isinstance(query, (exp.Select, exp.Union, exp.Intersect, exp.Except)):
            raise PermissionError("readonly_required")
        forbidden = (exp.DML, exp.DDL, exp.Command, exp.Into, exp.Lock, exp.Transaction, exp.QueryTransform)
        for count, node in enumerate(query.walk()):
            if count >= 10000:
                raise PermissionError("query_invalid")
            if isinstance(node, forbidden):
                raise PermissionError("readonly_required")
    except SqlglotError:
        raise PermissionError("query_invalid") from None
