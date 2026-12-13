"""Own durable catalog; every read binds trusted tenant AND account."""
import json
import sqlite3
import threading
from pathlib import Path

def encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)

class Catalog:
    def __init__(self, root):
        Path(root).mkdir(parents=True, exist_ok=True, mode=0o700)
        self.lock = threading.RLock()
        self.db = sqlite3.connect(Path(root) / 'catalog.sqlite', check_same_thread=False)
        self.db.execute('CREATE TABLE IF NOT EXISTS record(kind TEXT,id TEXT,tenant TEXT,account TEXT,body TEXT,PRIMARY KEY(kind,id))')
        self.db.commit()
    def put(self, kind, value, principal):
        with self.lock, self.db:
            row = self.db.execute('SELECT tenant,account FROM record WHERE kind=? AND id=?', (kind, value['id'])).fetchone()
            if row and tuple(row) != (principal.tenant_id, principal.account_id):
                raise ValueError('not_found')
            self.db.execute('INSERT INTO record VALUES(?,?,?,?,?) ON CONFLICT(kind,id) DO UPDATE SET body=excluded.body',
                (kind, value['id'], principal.tenant_id, principal.account_id, encode(value)))
        return value
    def get(self, kind, id, principal):
        with self.lock:
            row = self.db.execute('SELECT body FROM record WHERE kind=? AND id=? AND tenant=? AND account=?',
                (kind, id, principal.tenant_id, principal.account_id)).fetchone()
        if not row:
            raise ValueError('not_found')
        return json.loads(row[0])
    def list(self, kind, principal):
        with self.lock:
            return [json.loads(r[0]) for r in self.db.execute('SELECT body FROM record WHERE kind=? AND tenant=? AND account=? ORDER BY rowid DESC',
                (kind, principal.tenant_id, principal.account_id))]
    def all(self, kind):
        with self.lock:
            return [(r[0], r[1], json.loads(r[2])) for r in self.db.execute('SELECT tenant,account,body FROM record WHERE kind=? ORDER BY rowid', (kind,))]
    def delete(self, kind, id, principal):
        with self.lock, self.db:
            self.db.execute('DELETE FROM record WHERE kind=? AND id=? AND tenant=? AND account=?',
                (kind, id, principal.tenant_id, principal.account_id))
    def close(self):
        self.db.close()
