"""Logical SQLite snapshots. Only shipped providers supply table/row contracts."""
from contextlib import closing
import hashlib
from pathlib import Path
import re
import sqlite3
from .host import require_principal
from .backup import backup_subject


def ident(name):
    if not re.fullmatch(r'[a-zA-Z_][a-zA-Z_0-9]*', name):
        raise ValueError('invalid_backup_table')
    return '"' + name + '"'


def schema_check(conn, specs, error='provider_schema_mismatch'):
    if not specs:
        raise ValueError(error)
    for table in specs:
        ident(table)
        if not conn.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone():
            raise ValueError(error)


def revision(conn, specs):
    schema_check(conn, specs)
    sha = hashlib.sha256()
    for table, (where, args) in specs.items():
        schema = conn.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone()[0]
        columns = [r[1] for r in conn.execute('PRAGMA table_info(' + ident(table) + ')')]
        sha.update((table + schema).encode())
        statement = 'SELECT * FROM ' + ident(table) + ' WHERE ' + where + ' ORDER BY ' + ','.join(ident(c) for c in columns)
        for row in conn.execute(statement, args):
            sha.update(repr(tuple(row)).encode())
    return sha.hexdigest()


def restore_safety(conn, specs):
    """Reject implicit side effects across the provider's declared scope."""
    names = set(specs)
    for table in names:
        if conn.execute("SELECT 1 FROM sqlite_master WHERE type='trigger' AND tbl_name=?", (table,)).fetchone():
            raise ValueError('restore_trigger_not_supported')
    tables = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")]
    for table in tables:
        for fk in conn.execute('PRAGMA foreign_key_list(' + ident(table) + ')'):
            parent = fk[2]
            if (table in names) != (parent in names):
                raise ValueError('restore_dependency_not_supported')
            if table in names and (fk[5] not in ('NO ACTION', 'RESTRICT') or fk[6] not in ('NO ACTION', 'RESTRICT')):
                raise ValueError('restore_cascade_not_supported')


class ScopedSQLiteProvider:
    provider_version = '1'
    def __init__(self, target_id, db_path, specs, *, scope, name, authorize=None, supports_restore=True, data_scopes=('account',)):
        self.target_id = target_id
        self.db_path = Path(db_path).resolve()
        self.specs = specs
        self.scope = scope
        self.name = name
        self.authorize = authorize or (lambda p: 'platform:admin' in p.permissions)
        self.supports_restore = supports_restore
        self.data_scopes = tuple(data_scopes)
    def describe(self, p):
        require_principal(p)
        p = backup_subject(p, getattr(p, 'data_scope', 'account'))
        if p.data_scope not in self.data_scopes:
            raise ValueError('provider_data_scope_not_supported')
        if not self.authorize(p):
            raise PermissionError('provider_forbidden')
        ready = self.db_path.is_file()
        limitation = ''
        if ready:
            try:
                with closing(self.connect()) as c:
                    schema_check(c, self.specs(p))
            except (ValueError, sqlite3.Error):
                ready, limitation = False, 'provider_schema_mismatch'
        return {'target_id': self.target_id, 'name': self.name, 'provider_version': self.provider_version,
                'scope': self.scope, 'data_scopes': list(self.data_scopes), 'ready': ready, 'supports_restore': self.supports_restore, 'limitation': limitation}
    def connect(self):
        c = sqlite3.connect(self.db_path.as_uri() + '?mode=rw', uri=True, timeout=5)
        c.execute('PRAGMA foreign_keys=ON')
        return c
    def current_revision(self, p):
        self.describe(p)
        with closing(self.connect()) as c:
            c.execute('BEGIN')
            return revision(c, self.specs(p))
    def snapshot_with_limits(self, p, destination, budget):
        return self.snapshot(p, destination, budget=budget)
    def snapshot(self, p, destination, *, budget=None):
        info = self.describe(p)
        if not info['ready']:
            raise ValueError(info['limitation'] or 'provider_not_ready')
        specs = self.specs(p)
        path = Path(destination) / 'database.sqlite'
        with closing(self.connect()) as source, closing(sqlite3.connect(path)) as target:
            source.execute('BEGIN')
            schema_check(source, specs)
            if budget:
                def progress():
                    try:
                        budget.check()
                    except (ValueError, TimeoutError):
                        return 1
                    return 0
                source.set_progress_handler(progress, 1000)
            for table, (where, args) in specs.items():
                schema = source.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone()
                target.execute(schema[0])
                columns = [r[1] for r in source.execute('PRAGMA table_info(' + ident(table) + ')')]
                query = 'SELECT * FROM ' + ident(table) + ' WHERE ' + where + ' ORDER BY ' + ','.join(ident(c) for c in columns)
                insert = 'INSERT INTO ' + ident(table) + ' VALUES(' + ','.join('?' for _ in columns) + ')'
                for row in source.execute(query, args):
                    target.execute(insert, tuple(row))
                    if budget:
                        budget.check(target.execute('PRAGMA page_count').fetchone()[0] * target.execute('PRAGMA page_size').fetchone()[0])
            target.commit()
            stamp = revision(source, specs)
        return {'files': ['database.sqlite'], 'scope': self.scope, 'provider_version': self.provider_version, 'revision': stamp}
    def validate_restore(self, p, staged, manifest):
        self.describe(p)
        if manifest['provider_version'] != self.provider_version or manifest['scope'] != self.scope:
            raise ValueError('provider_version_mismatch')
        path = Path(staged) / 'database.sqlite'
        with closing(sqlite3.connect(path.as_uri() + '?mode=ro', uri=True)) as saved, closing(self.connect()) as live:
            if saved.execute('PRAGMA integrity_check').fetchone()[0] != 'ok':
                raise ValueError('snapshot_invalid')
            specs = self.specs(p)
            tables = {r[0] for r in saved.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")}
            if tables != set(specs):
                raise ValueError('restore_schema_mismatch')
            if saved.execute("SELECT 1 FROM sqlite_master WHERE type IN ('trigger','view')").fetchone():
                raise ValueError('restore_schema_mismatch')
            schema_check(live, specs, 'restore_schema_mismatch')
            for table in tables:
                schema = live.execute("SELECT sql FROM sqlite_master WHERE name=? AND type='table'", (table,)).fetchone()
                original = saved.execute("SELECT sql FROM sqlite_master WHERE name=? AND type='table'", (table,)).fetchone()
                if schema[0] != original[0]:
                    raise ValueError('restore_schema_mismatch')
                where, args = specs[table]
                all_count = saved.execute('SELECT COUNT(*) FROM ' + ident(table)).fetchone()[0]
                scoped_count = saved.execute('SELECT COUNT(*) FROM ' + ident(table) + ' WHERE ' + where, args).fetchone()[0]
                if all_count != scoped_count:
                    raise ValueError('restore_scope_mismatch')
            if self.supports_restore:
                restore_safety(live, specs)
        return {'ok': True, 'switch_supported': self.supports_restore, 'tables': sorted(tables), 'scope': self.scope}
    def restore(self, p, staged, expected_revision):
        if not self.supports_restore:
            raise ValueError('restore_switch_not_supported')
        self.validate_restore(p, staged, {'provider_version': self.provider_version, 'scope': self.scope})
        specs = self.specs(p)
        with closing(self.connect()) as live, closing(sqlite3.connect((Path(staged) / 'database.sqlite').as_uri() + '?mode=ro', uri=True)) as saved:
            try:
                live.execute('BEGIN IMMEDIATE')
                restore_safety(live, specs)
                if revision(live, specs) != expected_revision:
                    raise ValueError('revision_conflict')
                live.execute('PRAGMA defer_foreign_keys=ON')
                # Freeze every selection before any parent/association is deleted.
                # TEMP tables keep large selections out of Python memory.
                selections = {}
                for index, (table, (where, args)) in enumerate(specs.items()):
                    columns = list(live.execute('PRAGMA table_info(' + ident(table) + ')'))
                    schema = live.execute("SELECT sql FROM sqlite_master WHERE name=? AND type='table'", (table,)).fetchone()[0]
                    if 'WITHOUT ROWID' in schema.upper():
                        keys = [r[1] for r in sorted(columns, key=lambda r: r[5]) if r[5]]
                    else:
                        names = {r[1].lower() for r in columns}
                        keys = [next((k for k in ('_rowid_', 'rowid', 'oid') if k not in names), '')]
                    if not all(keys):
                        raise ValueError('restore_row_identity_not_supported')
                    temp = 'backup_restore_keys_' + str(index)
                    projection = ','.join(ident(k) + ' AS ' + ident('key' + str(i)) for i, k in enumerate(keys))
                    live.execute('CREATE TEMP TABLE ' + ident(temp) + ' AS SELECT ' + projection + ' FROM ' + ident(table) + ' WHERE ' + where, args)
                    selections[table] = (temp, keys)
                for table in reversed(list(specs)):
                    temp, keys = selections[table]
                    matches = ' AND '.join(ident(table) + '.' + ident(k) + ' IS ' + ident(temp) + '.' + ident('key' + str(i)) for i, k in enumerate(keys))
                    live.execute('DELETE FROM ' + ident(table) + ' WHERE EXISTS (SELECT 1 FROM ' + ident(temp) + ' WHERE ' + matches + ')')
                for table in specs:
                    columns = [r[1] for r in saved.execute('PRAGMA table_info(' + ident(table) + ')')]
                    insert = 'INSERT INTO ' + ident(table) + ' VALUES(' + ','.join('?' for _ in columns) + ')'
                    for row in saved.execute('SELECT * FROM ' + ident(table)):
                        live.execute(insert, tuple(row))
                if live.execute('PRAGMA foreign_key_check').fetchone():
                    raise ValueError('restore_foreign_key_violation')
                live.commit()
            except BaseException:
                live.rollback()
                raise
        return {'ok': True, 'scope': self.scope, 'revision': self.current_revision(p)}
