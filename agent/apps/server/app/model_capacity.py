"""Platform runtime limits; reuse the config table without tenant policy leakage."""
import json
import sqlite3
import threading
import urllib.request
from .store import ContextConfigStore, DB_PATH


class CapacityStore(ContextConfigStore):
    _KEY = 'model_capacity'
    _DEFAULT = {'conversation_limit':16, 'model_limit':16, 'queue_limit':128, 'queue_seconds':120, 'request_seconds':180}
    _BOUNDS = {'conversation_limit':(1,64), 'model_limit':(1,64), 'queue_limit':(0,256), 'queue_seconds':(1,300), 'request_seconds':(1,350)}

    def __init__(self, db_path=DB_PATH):
        super().__init__(db_path)
        self._capacity_lock = threading.RLock()

    @classmethod
    def _validate_values(cls, values):
        if not isinstance(values, dict) or set(values) - cls._DEFAULT.keys():
            raise ValueError('invalid_capacity')
        for key, value in values.items():
            low, high = cls._BOUNDS[key]
            if type(value) is not int or not low <= value <= high:
                raise ValueError('invalid_capacity')

    def _snapshot(self, db):
        row = db.execute('SELECT value FROM context_config WHERE tenant_id=? AND key=?', ('', self._KEY)).fetchone()
        try:
            raw = json.loads(row[0]) if row else {}
            if not isinstance(raw, dict): raise ValueError()
            revision = raw.get('_revision', 0)
            if type(revision) is not int or revision < 0 or set(raw) - self._DEFAULT.keys() - {'_revision'}:
                raise ValueError()
            values = {key: raw.get(key, default) for key, default in self._DEFAULT.items()}
            self._validate_values(values)
        except (ValueError, TypeError):
            raise ValueError('configuration_unreadable') from None
        return {'revision': revision, 'values': values}

    def snapshot(self):
        with self._capacity_lock, sqlite3.connect(self.db_path) as db:
            return self._snapshot(db)

    def get(self):
        # Keep the original consumer contract: only the five values reach admission/bridge.
        return self.snapshot()['values']

    def set(self, values, expected_revision=None):
        self._validate_values(values)
        if expected_revision is not None and (type(expected_revision) is not int or expected_revision < 0):
            raise ValueError('invalid_revision')
        # A separate connection + SQLite write transaction protects across Store instances.
        with self._capacity_lock, sqlite3.connect(self.db_path, timeout=10) as db:
            db.execute('BEGIN IMMEDIATE')
            previous = self._snapshot(db)
            if expected_revision is not None and previous['revision'] != expected_revision:
                raise ValueError('revision_conflict')
            saved = {**previous['values'], **values}
            raw = {**saved, '_revision': previous['revision'] + 1}
            db.execute('INSERT INTO context_config (tenant_id,key,value) VALUES (?,?,?) '
                       'ON CONFLICT(tenant_id,key) DO UPDATE SET value=excluded.value',
                       ('', self._KEY, json.dumps(raw)))
        return saved


class AdmissionGate:
    def __init__(self, limit=4):
        self.limit, self.active, self.waiting = limit, 0, 0
        self.lock = threading.Lock()

    def configure(self, limit):
        with self.lock: self.limit = limit

    def acquire(self, blocking=False):
        with self.lock:
            if self.active >= self.limit: return False
            self.active += 1
            return True

    def release(self):
        with self.lock:
            if self.active <= 0: raise ValueError('释放未取得的会话名额')
            self.active -= 1

    def queue(self, limit):
        with self.lock:
            if self.waiting >= limit: return False
            self.waiting += 1
            return True

    def unqueue(self):
        with self.lock: self.waiting -= 1

    def snapshot(self):
        with self.lock: return {'limit':self.limit, 'active':self.active, 'waiting':self.waiting}


_store = None
_sync_lock = threading.Lock()
_synced = None


def capacity_store():
    global _store
    if _store is None: _store = CapacityStore(DB_PATH)
    return _store


def bridge_startup_environment(inherited):
    """Read saved platform limits at process creation, before the bridge listens."""
    settings = capacity_store().get()
    limits = {'maxConcurrent': settings['model_limit'], 'maxQueue': settings['queue_limit'],
              'queueTimeoutMs': settings['queue_seconds'] * 1000,
              'timeoutMs': settings['request_seconds'] * 1000}
    from .model_catalog import requires_tenant_model_connection
    edition = {'MOSS_EDITION': 'community'} if requires_tenant_model_connection() else {}
    return {**inherited, **edition, 'PLUGIN_MODEL_BRIDGE_CAPACITY': json.dumps(limits)}


def bridge_capacity(bridge, settings=None):
    if not bridge or not bridge.get('base_url'): return None
    base = bridge['base_url'].removesuffix('/v1')
    value = None if settings is None else {'maxConcurrent':settings['model_limit'], 'maxQueue':settings['queue_limit'], 'queueTimeoutMs':settings['queue_seconds']*1000, 'timeoutMs':settings['request_seconds']*1000}
    req = urllib.request.Request(base+'/runtime/capacity', data=None if value is None else json.dumps(value).encode(),
                                 headers={'Authorization':'Bearer '+bridge['api_key'],'Content-Type':'application/json'}, method='GET' if value is None else 'PUT')
    with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req, timeout=2) as response:
        return json.loads(response.read())


def sync_bridge_capacity(bridge, settings, *, force=False):
    """Cache only a confirmed write; explicit saves repair restarted bridges."""
    global _synced
    identity = (bridge.get('base_url'), bridge.get('api_key'), tuple(settings.items()))
    with _sync_lock:
        if not force and _synced == identity: return
        # A failed attempt must not leave an earlier success suppressing retries.
        _synced = None
        actual = bridge_capacity(bridge, settings)
        expected = {'maxConcurrent':settings['model_limit'], 'maxQueue':settings['queue_limit'],
                    'queueTimeoutMs':settings['queue_seconds']*1000,
                    'timeoutMs':settings['request_seconds']*1000}
        if not isinstance(actual, dict) or any(actual.get(key) != value for key, value in expected.items()):
            raise RuntimeError('capacity_not_applied')
        _synced = identity
