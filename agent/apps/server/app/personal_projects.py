"""Account-owned project metadata; legacy IDs stay stable for bound business data.

Only this store authorizes public projects. The old project table is an internal
ID registry/migration source, never an authorization fallback. All mutations use
short independent SQLite transactions and preserve tombstones.
"""
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import sqlite3
import uuid


def stamp():
    return datetime.now(timezone.utc).isoformat()


class PersonalProjects:
    def __init__(self, path):
        self.path = str(path)

    @contextmanager
    def db(self, write=False):
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        try:
            if write:
                db.execute('BEGIN IMMEDIATE')
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    def initialize(self):
        with self.db(True) as db:
            first = db.execute("SELECT 1 FROM sqlite_master WHERE name='project_account'").fetchone() is None
            db.execute('CREATE TABLE IF NOT EXISTS project_account ('
                'project_id TEXT NOT NULL, tenant TEXT NOT NULL, account_id TEXT NOT NULL, '
                'name TEXT NOT NULL, description TEXT NOT NULL DEFAULT "", folder_id TEXT NOT NULL DEFAULT "", '
                'created_at TEXT NOT NULL, deleted_at TEXT, purged_at TEXT, '
                'PRIMARY KEY(tenant,account_id,project_id))')
            db.execute('CREATE TABLE IF NOT EXISTS project_legacy_source ('
                'project_id TEXT PRIMARY KEY,tenant TEXT NOT NULL)')
            db.execute('CREATE TABLE IF NOT EXISTS project_legacy_memory_scan ('
                'tenant TEXT NOT NULL,account_id TEXT NOT NULL,completed_at TEXT NOT NULL,PRIMARY KEY(tenant,account_id))')
            if first:
                db.execute('INSERT INTO project_legacy_source SELECT id,tenant FROM project')
            self._adopt(db)

    def _adopt(self, db, tenant=None, account=None):
        """Only original legacy IDs and server-recorded owners establish membership."""
        evidence = ["SELECT project AS project_id,tenant,owner_account_id AS account_id FROM conversation WHERE project IS NOT NULL AND owner_account_id<>''",
            "SELECT project_id,tenant,account_id FROM professional_project_navigation WHERE account_id<>''"]
        has_folders = db.execute("SELECT 1 FROM sqlite_master WHERE name='folder'").fetchone() is not None
        if has_folders:
            evidence.append("SELECT p.id AS project_id,p.tenant,f.owner_account_id AS account_id FROM project p JOIN folder f ON f.id=p.folder_id AND f.tenant=p.tenant WHERE f.owner_account_id<>''")
        folder = ("CASE WHEN EXISTS(SELECT 1 FROM folder f WHERE f.id=p.folder_id AND f.tenant=p.tenant AND f.owner_account_id=e.account_id) THEN p.folder_id ELSE '' END" if has_folders else "''")
        filters, params = ('', ()) if tenant is None else (' AND e.tenant=? AND e.account_id=?', (tenant, account))
        db.execute('INSERT OR IGNORE INTO project_account '
            '(project_id,tenant,account_id,name,description,folder_id,created_at,deleted_at) '
            f'SELECT p.id,p.tenant,e.account_id,p.name,p.description,{folder},p.created_at,p.deleted_at '
            f'FROM ({" UNION ".join(evidence)}) e JOIN project_legacy_source l ON l.project_id=e.project_id AND l.tenant=e.tenant '
            'JOIN project p ON p.id=l.project_id AND p.tenant=l.tenant WHERE e.account_id<>\'\'' + filters, params)

    def adopt_legacy(self):
        with self.db(True) as db:
            self._adopt(db)

    @staticmethod
    def row(row):
        if row is None:
            return None
        result = dict(row)
        result['id'] = result.pop('project_id')
        result['owner_account_id'] = result.pop('account_id')
        return result

    def create(self, name, description, tenant, folder_id, account):
        pid, now = str(uuid.uuid4()), stamp()
        with self.db(True) as db:
            db.execute('INSERT INTO project(id,name,description,tenant,folder_id,created_at) VALUES(?,?,?,?,?,?)',
                (pid, name, description, tenant, folder_id, now))
            db.execute('INSERT INTO project_account(project_id,tenant,account_id,name,description,folder_id,created_at) VALUES(?,?,?,?,?,?,?)',
                (pid, tenant, account, name, description, folder_id, now))
        return self.get(pid, tenant, account)

    def get(self, pid, tenant, account, include_deleted=False):
        if not all(isinstance(v, str) and v for v in (pid, tenant, account)):
            return None
        with self.db() as db:
            row = db.execute('SELECT * FROM project_account WHERE project_id=? AND tenant=? AND account_id=? AND purged_at IS NULL' +
                ('' if include_deleted else ' AND deleted_at IS NULL'), (pid, tenant, account)).fetchone()
            return self.row(row)

    def list(self, tenant, account, deleted=False):
        if not tenant or not account:
            return []
        with self.db() as db:
            rows = db.execute('SELECT * FROM project_account WHERE tenant=? AND account_id=? AND purged_at IS NULL AND deleted_at IS ' +
                ('NOT NULL ORDER BY deleted_at DESC' if deleted else 'NULL ORDER BY created_at'), (tenant, account)).fetchall()
            return [self.row(row) for row in rows]

    def rename(self, pid, name, tenant, account):
        if self.get(pid, tenant, account) is None:
            return None
        with self.db(True) as db:
            changed = db.execute('UPDATE project_account SET name=? WHERE project_id=? AND tenant=? AND account_id=? AND deleted_at IS NULL AND purged_at IS NULL',
                (name, pid, tenant, account)).rowcount
        return self.get(pid, tenant, account) if changed else None

    def repair_folder(self, pid, tenant, account, expected_folder_id, folder_id, *, folder_exists=None):
        """Narrow legacy-directory repair; membership stays project_account-only.

        The original directory and bytes are never moved/deleted. Both durable
        bindings and the rollback receipt change in one writer transaction.
        """
        if not all(isinstance(v,str) and v for v in (pid,tenant,account,folder_id)) or not isinstance(expected_folder_id,str):
            return {'status':'not_found'}
        with self.db(True) as db:
            current=db.execute('SELECT * FROM project_account WHERE project_id=? AND tenant=? AND account_id=? AND deleted_at IS NULL AND purged_at IS NULL',
                               (pid,tenant,account)).fetchone()
            if current is None:return {'status':'not_found'}
            destination=folder_exists(folder_id) if folder_exists is not None else db.execute('SELECT id FROM folder WHERE id=? AND tenant=? AND owner_account_id=?',
                                   (folder_id,tenant,account)).fetchone()
            if not destination:return {'status':'not_found'}
            registry=db.execute('SELECT folder_id FROM project WHERE id=? AND tenant=?',(pid,tenant)).fetchone()
            if current['folder_id']==folder_id and registry is not None and registry['folder_id']==folder_id:
                return {'status':'unchanged','project':self.row(current)}
            if current['folder_id']!=expected_folder_id or registry is None or registry['folder_id']!=expected_folder_id:
                return {'status':'conflict'}
            valid=folder_exists(current['folder_id']) if folder_exists is not None else db.execute('SELECT id FROM folder WHERE id=? AND tenant=? AND owner_account_id=?',
                             (current['folder_id'],tenant,account)).fetchone()
            if valid:return {'status':'repair_not_needed'}
            db.execute('CREATE TABLE IF NOT EXISTS project_folder_repair(project_id TEXT NOT NULL,tenant TEXT NOT NULL,account_id TEXT NOT NULL,previous_folder_id TEXT NOT NULL,folder_id TEXT NOT NULL,created_at TEXT NOT NULL,PRIMARY KEY(project_id,tenant,account_id,previous_folder_id,folder_id))')
            db.execute('INSERT INTO project_folder_repair VALUES(?,?,?,?,?,?)',(pid,tenant,account,expected_folder_id,folder_id,stamp()))
            db.execute('UPDATE project_account SET folder_id=? WHERE project_id=? AND tenant=? AND account_id=? AND folder_id=?',
                       (folder_id,pid,tenant,account,expected_folder_id))
            db.execute('UPDATE project SET folder_id=? WHERE id=? AND tenant=? AND folder_id=?',
                       (folder_id,pid,tenant,expected_folder_id))
            value=db.execute('SELECT * FROM project_account WHERE project_id=? AND tenant=? AND account_id=?',
                             (pid,tenant,account)).fetchone()
            return {'status':'repaired','project':self.row(value)}

    def remove(self, pid, tenant, account, permanent):
        with self.db(True) as db:
            self._adopt(db, tenant, account)
            if permanent:
                receipt = db.execute('SELECT moved_conversations FROM project_purge_receipt WHERE project_id=? AND tenant=? AND account_id=?',
                    (pid, tenant, account)).fetchone()
                if receipt is not None:
                    return {'status': 'purged', 'moved_conversations': receipt[0], 'duplicate': True}
            project = db.execute('SELECT * FROM project_account WHERE project_id=? AND tenant=? AND account_id=? AND purged_at IS NULL' +
                ('' if permanent else ' AND deleted_at IS NULL'), (pid, tenant, account)).fetchone()
            if project is None:
                return {'status': 'not_found', 'moved_conversations': 0}
            scope = (tenant, account, pid)
            busy = db.execute('SELECT 1 FROM conversation WHERE tenant=? AND owner_account_id=? AND project=? AND status="thinking" LIMIT 1', scope).fetchone()
            for table, condition in [('conversation_run', ' AND r.status="running"'), ('conversation_turn', '')]:
                if db.execute("SELECT 1 FROM sqlite_master WHERE name=?", (table,)).fetchone():
                    busy = busy or db.execute(f'SELECT 1 FROM {table} r JOIN conversation c ON c.id=r.conversation_id WHERE c.tenant=? AND c.owner_account_id=? AND c.project=?' + condition + ' LIMIT 1', scope).fetchone()
            if busy:
                return {'status': 'in_flight', 'moved_conversations': 0}
            if permanent:
                moved = db.execute('UPDATE conversation SET project=NULL,project_purge_id=? WHERE tenant=? AND owner_account_id=? AND project=?', (pid, *scope)).rowcount
                db.execute('UPDATE project_account SET purged_at=? WHERE project_id=? AND tenant=? AND account_id=?', (stamp(), pid, tenant, account))
                db.execute('DELETE FROM professional_project_navigation WHERE project_id=? AND tenant=? AND account_id=?', (pid, tenant, account))
                db.execute('INSERT INTO project_purge_receipt VALUES(?,?,?,?,?)', (pid, tenant, account, moved, stamp()))
            else:
                moved = db.execute('UPDATE conversation SET project=NULL WHERE tenant=? AND owner_account_id=? AND project=? AND COALESCE(professional_profile,\'\')=\'\'', scope).rowcount
                db.execute('UPDATE project_account SET deleted_at=? WHERE project_id=? AND tenant=? AND account_id=?', (stamp(), pid, tenant, account))
            return {'status': 'purged' if permanent else 'deleted', 'moved_conversations': moved, 'duplicate': False}

    def expire(self, days):
        cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
        with self.db() as db:
            rows = db.execute('SELECT * FROM project_account WHERE deleted_at<? AND purged_at IS NULL', (cutoff,)).fetchall()
        return sum(self.remove(row['project_id'], row['tenant'], row['account_id'], True)['status'] == 'purged' for row in rows)

    def import_memory(self, tenant, account, memory):
        """One metadata-only public scan per account; failed scans remain retryable."""
        if memory is None or not callable(getattr(memory, 'list_project_scopes', None)):
            return
        with self.db() as db:
            if db.execute('SELECT 1 FROM project_legacy_memory_scan WHERE tenant=? AND account_id=?', (tenant, account)).fetchone():
                return
            if not db.execute('SELECT 1 FROM project_legacy_source WHERE tenant=?', (tenant,)).fetchone():
                return
        cursor = ''
        while True:
            page = memory.list_project_scopes(account, tenant, cursor=cursor, limit=100)
            if not isinstance(page, dict) or not isinstance(page.get('items'), list):
                raise ValueError('invalid_project_scope_page')
            with self.db(True) as db:
                for pid in page['items']:
                    if not isinstance(pid, str) or not pid:
                        raise ValueError('invalid_project_scope_id')
                    # Existence of an account-scoped memory is proof only for
                    # pre-migration IDs, never access to another new project.
                    db.execute('INSERT OR IGNORE INTO project_account(project_id,tenant,account_id,name,description,folder_id,created_at,deleted_at) '
                        'SELECT p.id,p.tenant,?,p.name,p.description,\'\',p.created_at,p.deleted_at FROM project p JOIN project_legacy_source l ON l.project_id=p.id AND l.tenant=p.tenant WHERE p.id=? AND p.tenant=?', (account, pid, tenant))
            following = page.get('next_cursor')
            if not following:
                break
            if not isinstance(following, str) or following <= cursor:
                raise ValueError('invalid_project_scope_cursor')
            cursor = following
        with self.db(True) as db:
            db.execute('INSERT OR IGNORE INTO project_legacy_memory_scan VALUES(?,?,?)', (tenant, account, stamp()))
