"""Small durable run journal and account-scoped stop/steer mailbox."""
from contextlib import closing, contextmanager
import hashlib
import hmac
import json
import os
import sqlite3
import threading
import time
import uuid

_LOCK = threading.RLock()
_ACTIVE = {}
_WORKERS = {}
_TURN_ACTIVE = {}


class ConversationBusy(Exception):
    """A different request already owns this conversation's current turn."""


def _pid_alive(pid):
    try:
        os.kill(int(pid), 0)
        return True
    except (ProcessLookupError, ValueError, TypeError):
        return False
    except PermissionError:
        return True


class RunJournal:
    def __init__(self, path):
        self.path = str(path)
        with _LOCK, closing(sqlite3.connect(self.path)) as db:
            db.executescript('''CREATE TABLE IF NOT EXISTS conversation_run (
                id TEXT PRIMARY KEY, conversation_id TEXT, tenant TEXT NOT NULL, account_id TEXT NOT NULL,
                started REAL NOT NULL, finished REAL, status TEXT NOT NULL, output TEXT NOT NULL DEFAULT '{}');
                CREATE INDEX IF NOT EXISTS conversation_run_owner ON conversation_run(tenant,account_id,conversation_id,started);
                CREATE TABLE IF NOT EXISTS conversation_run_event (
                run_id TEXT NOT NULL, seq INTEGER NOT NULL, event TEXT NOT NULL, PRIMARY KEY(run_id,seq));
                CREATE TABLE IF NOT EXISTS conversation_answer_control (
                run_id TEXT NOT NULL, request_id TEXT NOT NULL, revision INTEGER NOT NULL,
                terminal_id TEXT NOT NULL, token_hash TEXT NOT NULL, PRIMARY KEY(run_id,request_id));
                CREATE TRIGGER IF NOT EXISTS conversation_answer_control_on_delete
                AFTER DELETE ON conversation_run BEGIN
                  DELETE FROM conversation_answer_control WHERE run_id=OLD.id;
                END;
                CREATE TABLE IF NOT EXISTS conversation_turn (
                conversation_id TEXT PRIMARY KEY, tenant TEXT NOT NULL, account_id TEXT NOT NULL,
                turn_id TEXT NOT NULL, terminal_id TEXT NOT NULL DEFAULT '', control_token_hash TEXT NOT NULL DEFAULT '',
                process_id INTEGER NOT NULL, started REAL NOT NULL);''')
            columns = {row[1] for row in db.execute('PRAGMA table_info(conversation_run)')}
            for column in ('terminal_id', 'control_token_hash'):
                if column not in columns:
                    db.execute(f"ALTER TABLE conversation_run ADD COLUMN {column} TEXT NOT NULL DEFAULT ''")
            db.commit()

    def account_busy(self, account):
        """Live foreground turns for one trusted account, across its conversations."""
        with _LOCK, closing(sqlite3.connect(self.path)) as db:
            rows = db.execute('SELECT process_id FROM conversation_turn WHERE tenant=? AND account_id=?',
                              (account['tenant_id'],account['account_id'])).fetchall()
            return any(_pid_alive(row[0]) for row in rows)

    def owns_failed_run(self, rid, account):
        """Authorize a support log reference without returning run content."""
        with closing(sqlite3.connect(self.path)) as db:
            row = db.execute("""SELECT 1 FROM conversation_run WHERE id=? AND tenant=? AND account_id=?
                AND (status='failed' OR (status IN ('partial', 'budget_exhausted', 'no_result')
                    AND json_type(output,'$.failure')='object'))""",
                             (rid, account['tenant_id'], account['account_id'])).fetchone()
        return row is not None

    def _workers_for(self, conversation_id, tenant, account_id):
        with _LOCK:
            candidates = [rid for path, rid in _WORKERS if path == self.path]
            if not candidates:
                return []
            with closing(sqlite3.connect(self.path)) as db:
                rows = db.execute(
                    'SELECT r.id FROM json_each(?) AS bound CROSS JOIN conversation_run AS r '
                    'WHERE r.id=bound.value AND r.conversation_id=? AND r.tenant=? AND r.account_id=? '
                    'ORDER BY r.started, r.rowid',
                    (json.dumps(candidates), conversation_id, tenant, account_id)).fetchall()
            workers = []
            for (rid,) in rows:
                key = (self.path, rid)
                worker = _WORKERS[key]
                if worker.is_alive():
                    workers.append(worker)
                else:
                    del _WORKERS[key]
            return workers

    def admit_turn(self, conversation_id, account, terminal_id=None, control_token=None):
        """Atomically reserve one conversation turn in the serving process."""
        cid = str(conversation_id)
        terminal = terminal_id if isinstance(terminal_id, str) and len(terminal_id) <= 128 else ''
        token_hash = hashlib.sha256(control_token.encode('utf-8')).hexdigest() if isinstance(control_token, str) and len(control_token) <= 256 else ''
        key = (self.path, cid)
        with _LOCK, closing(sqlite3.connect(self.path, timeout=10)) as db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('SELECT turn_id,process_id,tenant,account_id FROM conversation_turn WHERE conversation_id=?', (cid,)).fetchone()
            if row:
                turn_id, pid, tenant, account_id = row
                local_turn = _TURN_ACTIVE.get(key)
                if pid == os.getpid() and local_turn == turn_id:
                    db.rollback()
                    raise ConversationBusy(cid)
                if pid != os.getpid() and _pid_alive(pid):
                    db.rollback()
                    raise ConversationBusy(cid)
                workers = self._workers_for(cid, tenant, account_id) if pid == os.getpid() else []
                if workers:
                    db.rollback()
                    raise ConversationBusy(cid)
                db.execute('DELETE FROM conversation_turn WHERE conversation_id=? AND turn_id=?', (cid, turn_id))
            turn_id = uuid.uuid4().hex
            db.execute('INSERT INTO conversation_turn (conversation_id,tenant,account_id,turn_id,terminal_id,control_token_hash,process_id,started) VALUES (?,?,?,?,?,?,?,?)',
                       (cid, account['tenant_id'], account['account_id'], turn_id, terminal, token_hash, os.getpid(), time.time()))
            db.commit()
            _TURN_ACTIVE[key] = turn_id
            return turn_id

    def latest_statuses(self, conversation_ids, account):
        """One metadata query for the requested IDs; never infer a terminal state."""
        tenant, owner = account.get('tenant_id'), account.get('account_id')
        if not isinstance(tenant, str) or not tenant or not isinstance(owner, str) or not owner:
            return {}
        ids = list(dict.fromkeys(cid for cid in conversation_ids if isinstance(cid, str) and cid))
        if not ids:
            return {}
        with _LOCK, closing(sqlite3.connect(self.path)) as db:
            # A correlated indexed lookup bounds each ID to one metadata row.
            # json_each avoids SQLite's bind-variable limit for the legacy list.
            rows = db.execute(
                "SELECT requested.value, (SELECT status FROM conversation_run "
                "WHERE tenant=? AND account_id=? AND conversation_id=requested.value "
                "ORDER BY started DESC, rowid DESC LIMIT 1) "
                "FROM json_each(?) AS requested", (tenant, owner, json.dumps(ids))).fetchall()
            return dict(rows)

    def busy_conversation_ids(self, conversation_ids: list[str]) -> set[str]:
        """Check turn ownership only for requested conversations that have a turn row."""
        if not conversation_ids:
            return set()
        with _LOCK:
            with closing(sqlite3.connect(self.path)) as db:
                candidates = db.execute(
                    'SELECT conversation_id FROM conversation_turn '
                    'WHERE conversation_id IN (SELECT value FROM json_each(?))',
                    (json.dumps(conversation_ids),),
                ).fetchall()
            # turn_status also checks detached workers and reclaims stale turns.
            return {cid for (cid,) in candidates if self.turn_status(cid)['busy']}

    def turn_status(self, conversation_id):
        """Return only non-secret busy metadata; stale process rows are reclaimed."""
        cid = str(conversation_id)
        key = (self.path, cid)
        with _LOCK, closing(sqlite3.connect(self.path)) as db:
            row = db.execute('SELECT tenant,account_id,turn_id,terminal_id,process_id,started FROM conversation_turn WHERE conversation_id=?', (cid,)).fetchone()
            if row is None:
                return {'busy': False, 'terminal_id': None, 'started_at': None}
            tenant, account_id, turn_id, terminal_id, pid, started = row
            if pid == os.getpid() and _TURN_ACTIVE.get(key) == turn_id:
                return {'busy': True, 'terminal_id': terminal_id or None, 'started_at': started}
            if pid != os.getpid() and _pid_alive(pid):
                return {'busy': True, 'terminal_id': terminal_id or None, 'started_at': started}
            if pid == os.getpid() and self._workers_for(cid, tenant, account_id):
                return {'busy': True, 'terminal_id': terminal_id or None, 'started_at': started}
            db.execute('DELETE FROM conversation_turn WHERE conversation_id=? AND turn_id=?', (cid, turn_id))
            db.commit()
            _TURN_ACTIVE.pop(key, None)
            return {'busy': False, 'terminal_id': None, 'started_at': None}

    def refresh_project_turns(self, project_id, account):
        """Recheck only persisted turn leases belonging to this personal project."""
        with _LOCK:
            with closing(sqlite3.connect(self.path)) as db:
                turns = db.execute(
                    'SELECT t.conversation_id FROM conversation_turn AS t CROSS JOIN conversation AS c '
                    'WHERE c.id=t.conversation_id AND c.tenant=? AND c.owner_account_id=? '
                    "AND c.owner_account_id<>'' AND c.project=?",
                    (account['tenant_id'], account['account_id'], project_id)).fetchall()
            for (cid,) in turns:
                self.turn_status(cid)

    def bind_worker(self, rid, worker):
        """Keep a thread reference so disconnect cleanup can join real work."""
        with _LOCK:
            _WORKERS[(self.path, rid)] = worker

    def finish_turn_after_workers(self, conversation_id, turn_id, account):
        """Release after the stream closes and any in-flight model/tool worker exits."""
        while True:
            workers = self._workers_for(conversation_id, account['tenant_id'], account['account_id'])
            if not workers:
                break
            for worker in workers:
                worker.join()
        self.release_turn(conversation_id, turn_id)

    def release_turn(self, conversation_id, turn_id):
        key = (self.path, str(conversation_id))
        with _LOCK, closing(sqlite3.connect(self.path)) as db:
            db.execute('DELETE FROM conversation_turn WHERE conversation_id=? AND turn_id=? AND process_id=?',
                       (str(conversation_id), turn_id, os.getpid()))
            db.commit()
            if _TURN_ACTIVE.get(key) == turn_id:
                _TURN_ACTIVE.pop(key, None)

    @contextmanager
    def admission_guard(self):
        """Serialize conversation creation/cleanup with turn admission in this process."""
        with _LOCK:
            yield

    @contextmanager
    def mutation_guard(self, conversation_id):
        """Serialize metadata edits with admissions in this single-process server."""
        with _LOCK:
            if self.turn_status(conversation_id)['busy']:
                raise ConversationBusy(str(conversation_id))
            yield

    def start(self, rid, cid, account, cancel, *, locale_snapshot=None):
        frozen=None
        if locale_snapshot is not None:
            from .localization import LocaleSnapshot
            if not isinstance(locale_snapshot,LocaleSnapshot):
                raise ValueError('invalid_locale_snapshot')
            frozen=LocaleSnapshot.from_dict(locale_snapshot.to_dict()).to_dict()
        with _LOCK:
            with closing(sqlite3.connect(self.path)) as db:
                binding = db.execute('SELECT terminal_id,control_token_hash FROM conversation_turn WHERE conversation_id=? AND tenant=? AND account_id=?',
                    (cid, account['tenant_id'], account['account_id'])).fetchone() or ('', '')
                db.execute('INSERT INTO conversation_run (id,conversation_id,tenant,account_id,started,status,terminal_id,control_token_hash) VALUES (?,?,?,?,?,?,?,?)',
                           (rid, cid, account['tenant_id'], account['account_id'], time.time(), 'running', *binding))
                if frozen is not None:
                    db.execute('INSERT INTO conversation_run_event VALUES (?,?,?)',
                               (rid,1,json.dumps({'type':'locale_snapshot','snapshot':frozen},ensure_ascii=False)))
                db.commit()
            _ACTIVE[(self.path, rid)] = {'cancel': cancel, 'input': [], 'accepting': True}

    def append(self, rid, value):
        with _LOCK, closing(sqlite3.connect(self.path)) as db:
            seq = db.execute('SELECT COALESCE(MAX(seq),0)+1 FROM conversation_run_event WHERE run_id=?', (rid,)).fetchone()[0]
            db.execute('INSERT INTO conversation_run_event VALUES (?,?,?)', (rid, seq, json.dumps(value, ensure_ascii=False, default=str)))
            db.commit()
            return seq

    def take_input(self, rid):
        with _LOCK:
            active = _ACTIVE.get((self.path, rid))
            if not active: return []
            values, active['input'] = active['input'], []
            return values

    def close_input(self, rid):
        """Atomically drain pending input or close acceptance before final answer."""
        with _LOCK:
            active = _ACTIVE.get((self.path, rid))
            if not active: return []
            if active['input']:
                values, active['input'] = active['input'], []
                return values
            active['accepting'] = False
            return []

    def finish(self, rid, status, output=None):
        with _LOCK, closing(sqlite3.connect(self.path)) as db:
            output = dict(output or {})
            pending = (_ACTIVE.get((self.path, rid)) or {}).get('input') or []
            if pending:
                output['unapplied_input'] = list(pending)
            db.execute('UPDATE conversation_run SET finished=?,status=?,output=? WHERE id=?',
                       (time.time(), status, json.dumps(output or {}, ensure_ascii=False, default=str), rid))
            db.commit()
            _ACTIVE.pop((self.path, rid), None)
            return output

    def abandon(self, rid):
        """Detach a run after storage failure; persisted running state becomes interrupted."""
        with _LOCK:
            active = _ACTIVE.pop((self.path, rid), None) or {}
            return list(active.get('input') or [])

    def get(self, rid, account, after=0):
        with _LOCK, closing(sqlite3.connect(self.path)) as db:
            db.row_factory = sqlite3.Row
            row = db.execute('SELECT * FROM conversation_run WHERE id=? AND tenant=? AND account_id=?',
                             (rid, account['tenant_id'], account['account_id'])).fetchone()
            if row is None: return None
            record = dict(row)
            record.pop('control_token_hash', None)
            record.pop('terminal_id', None)
            if record['status'] == 'running' and (self.path, rid) not in _ACTIVE:
                record['status'] = 'interrupted'
            end = record['finished'] if record['finished'] is not None else time.time() if record['status'] == 'running' else None
            record['elapsed'] = round(max(0, end - record['started']), 3) if end is not None else None
            record['output'] = json.loads(record['output'])
            frozen=db.execute("SELECT event FROM conversation_run_event WHERE run_id=? AND json_extract(event,'$.type')='locale_snapshot' ORDER BY seq LIMIT 1",(rid,)).fetchone()
            record['locale_snapshot']=None
            if frozen is not None:
                from .localization import LocaleSnapshot
                record['locale_snapshot']=LocaleSnapshot.from_dict(json.loads(frozen[0])['snapshot']).to_dict()
            # Lifecycle references are read independently of event pagination.
            observed = [json.loads(e[0]) for e in db.execute(
                "SELECT event FROM conversation_run_event WHERE run_id=? AND json_extract(event,'$.type') IN ('background_job','model_attempt','measurement_finalized') ORDER BY seq", (rid,))]
            from .model_observation import combined_usage, read_run_usage
            record['model_usage'] = combined_usage(read_run_usage(db.execute, rid, account['tenant_id'], account['account_id']),
                                                  observed, foreground_done=record['finished'] is not None and (not record['output'].get('measurement') or any(e.get('type') == 'measurement_finalized' for e in observed)))
            if record['output'].get('measurement', {}).get('incomplete'):
                record['model_usage'].update(completeness='incomplete', total_tokens=None)
            record['interactions'] = self.interactions(rid, account, run_status=record['status'])
            record['events'] = [{'seq': e['seq'], **json.loads(e['event'])} for e in db.execute(
                'SELECT seq,event FROM conversation_run_event WHERE run_id=? AND seq>? ORDER BY seq LIMIT 500', (rid, max(0, after)))]
            return record

    def interactions(self, rid, account, *, run_status=None):
        """Complete current projection, independent of ordinary event pagination."""
        from .native_interactions import fold_interactions
        with _LOCK, closing(sqlite3.connect(self.path)) as db:
            row = db.execute('SELECT status FROM conversation_run WHERE id=? AND tenant=? AND account_id=?',
                (rid, account['tenant_id'], account['account_id'])).fetchone()
            if row is None:
                return None
            active = _ACTIVE.get((self.path, rid))
            status = run_status or ('interrupted' if row[0] == 'running' and active is None else row[0])
            records = [{**json.loads(value), 'seq': seq} for seq, value in db.execute(
                "SELECT seq,event FROM conversation_run_event WHERE run_id=? AND json_extract(event,'$.type') IN ('interaction_request','interaction_answer','interaction_settled','interaction_wait_state') ORDER BY seq LIMIT 321", (rid,))]
            plan = db.execute("SELECT seq,event FROM conversation_run_event WHERE run_id=? AND json_extract(event,'$.type')='interaction_plan' ORDER BY seq DESC LIMIT 1", (rid,)).fetchone()
            if plan:
                records.append({**json.loads(plan[1]), 'seq': plan[0]})
            view = fold_interactions(records, run_status=status,
                cancelled=bool(active and active['cancel'].is_set()))
            pending = [q for q in view['requests'] if q['status'] == 'pending' and q.get('waiting_policy') == 'user']
            if pending:
                controls = {request_id: (revision, terminal_id) for request_id, revision, terminal_id in db.execute(
                    'SELECT request_id,revision,terminal_id FROM conversation_answer_control WHERE run_id=?', (rid,))}
                for request in pending:
                    revision, terminal_id = controls.get(request['request_id'], (0, None))
                    request.update(answer_revision=revision, answer_terminal_id=terminal_id)
            return view

    def interaction_available(self, rid, account):
        """Whether the producer has an original controller; never return its secret."""
        with _LOCK, closing(sqlite3.connect(self.path)) as db:
            row = db.execute('SELECT terminal_id,control_token_hash FROM conversation_run WHERE id=? AND tenant=? AND account_id=?',
                (rid, account['tenant_id'], account['account_id'])).fetchone()
            return bool(row and row[0] and row[1])

    def create_interaction(self, rid, account, payload, *, expires_at, waiting_policy=None, client_provider=None):
        """Only a current live producer creates a request in the existing journal."""
        from .native_interactions import make_request
        with _LOCK:
            view = self.interactions(rid, account)
            active = _ACTIVE.get((self.path, rid))
            if view is None or active is None or not active['accepting'] or active['cancel'].is_set():
                raise ValueError('interaction_not_running')
            if not self.interaction_available(rid, account):
                raise ValueError('interaction_control_required')
            if len(view['requests']) >= 64:
                raise ValueError('interaction_request_limit')
            record = make_request(rid, payload, expires_at=expires_at, waiting_policy=waiting_policy)
            if record['kind'] == 'client_action':
                if client_provider is None:
                    raise ValueError('client_action_provider_required')
                active.setdefault('client_actions', {})[record['request_id']] = {'provider':client_provider}
            record['seq'] = self.append(rid, record)
            return record

    def resume_interaction_answer(self, rid, account, request_id, *,
                                  version, expected_answer_revision, terminal_id, control_token):
        """Move only the right to answer this live ordinary question."""
        with _LOCK:
            view = self.interactions(rid, account)
            if view is None:
                return {'ok': False, 'error': 'not_found'}
            request = next((q for q in view['requests'] if q['request_id'] == request_id), None)
            if request is None:
                return {'ok': False, 'error': 'interaction_not_found'}
            if request['version'] != version:
                return {'ok': False, 'error': 'interaction_version_conflict'}
            active = _ACTIVE.get((self.path, rid))
            if (request['status'] != 'pending' or request.get('waiting_policy') != 'user'
                    or not active or not active['accepting'] or active['cancel'].is_set()):
                return {'ok': False, 'error': 'interaction_resume_unavailable'}
            token_hash = hashlib.sha256(control_token.encode('utf-8')).hexdigest()
            with closing(sqlite3.connect(self.path)) as db:
                row = db.execute(
                    'SELECT 1 FROM conversation_run AS r JOIN conversation AS c ON c.id=r.conversation_id '
                    'WHERE r.id=? AND c.tenant=r.tenant AND c.owner_account_id=r.account_id', (rid,)).fetchone()
                if row is None:
                    return {'ok': False, 'error': 'not_found'}
                previous = db.execute('SELECT revision,terminal_id,token_hash FROM conversation_answer_control '
                                      'WHERE run_id=? AND request_id=?', (rid, request_id)).fetchone()
                revision = previous[0] if previous else 0
                same_transfer = (previous is not None and expected_answer_revision == revision - 1
                                 and terminal_id == previous[1]
                                 and hmac.compare_digest(token_hash, previous[2]))
                if not same_transfer:
                    if expected_answer_revision != revision:
                        return {'ok': False, 'error': 'interaction_answer_revision_conflict'}
                    revision += 1
                    db.execute("""INSERT INTO conversation_answer_control(run_id,request_id,revision,terminal_id,token_hash)
                                  VALUES (?,?,?,?,?) ON CONFLICT(run_id,request_id) DO UPDATE
                                  SET revision=excluded.revision,terminal_id=excluded.terminal_id,token_hash=excluded.token_hash""",
                               (rid, request_id, revision, terminal_id, token_hash))
                    db.commit()
            return {'ok': True, 'state': 'answer_control_transferred', 'run_id': rid,
                    'request_id': request_id, 'answer_revision': revision}

    def claim_client_action(self, rid, account, request_id, *, version, terminal_id, control_token, preview=False):
        """Deliver the validated operation only once to the original live controller."""
        import secrets
        def check():
            view = self.interactions(rid, account)
            if view is None:
                raise ValueError('not_found')
            with closing(sqlite3.connect(self.path)) as db:
                bound = db.execute('SELECT terminal_id,control_token_hash FROM conversation_run '
                    'WHERE id=? AND tenant=? AND account_id=?',(rid,account['tenant_id'],account['account_id'])).fetchone()
            supplied = hashlib.sha256(control_token.encode()).hexdigest()
            if not bound or not bound[0] or terminal_id != bound[0] or not hmac.compare_digest(supplied,bound[1]):
                raise ValueError('not_owner')
            request = next((r for r in view['requests'] if r['request_id']==request_id and r['kind']=='client_action'), None)
            if not request:
                raise ValueError('interaction_not_found')
            if request['version'] != version:
                raise ValueError('interaction_version_conflict')
            active = _ACTIVE.get((self.path,rid),{})
            entry = active.get('client_actions',{}).get(request_id)
            if not entry or request['status']!='pending' or not active.get('accepting'):
                raise ValueError('client_action_inactive')
            if 'claim_hash' in entry:
                raise ValueError('client_action_already_claimed')
            return entry
        with _LOCK:
            provider = check()['provider']
        provider.authorize()
        with _LOCK:
            entry = check()
            if preview:
                return {'ok':True, 'request_id':request_id, 'version':version,
                        'handler':provider.handler, 'operation':provider.operation}
            token = secrets.token_urlsafe(32)
            entry['claim_hash'] = hashlib.sha256(token.encode()).hexdigest()
            self.append(rid, {'type':'client_action_claimed','request_id':request_id,'version':version,'token_digest':entry['claim_hash']})
            return {'ok':True, 'request_id':request_id, 'version':version, 'claim_token':token,
                    'handler':provider.handler, 'operation':provider.operation}

    def answer_interaction(self, rid, account, request_id, *, version, idempotency_key,
                           answer, terminal_id=None, control_token=None):
        """Only the fixed provider projects a local receipt. Database locks never surround plugin calls."""
        controls = dict(version=version,idempotency_key=idempotency_key,answer=answer,
                        terminal_id=terminal_id,control_token=control_token)
        result = self._record_answer(rid,account,request_id,**controls)
        if isinstance(result, dict):
            return result
        provider, raw = result
        try:
            projected = provider.project(raw)
        except PermissionError:
            return {'ok':False,'error':'client_action_access_changed'}
        except (ValueError, TypeError, RecursionError):
            return {'ok':False,'error':'invalid_interaction_answer'}
        # Recheck the immutable request, original credential, expiry, and first receipt
        # after the projection call. Projection itself cannot dispatch a device action.
        return self._record_answer(rid,account,request_id,**controls,projection=(provider,projected))

    def _record_answer(self,rid,account,request_id,*,version,idempotency_key,answer,
                       terminal_id,control_token,projection=None):
        from .native_interactions import digest, validate_answer
        def refused(error):
            return {'ok': False, 'error': error}
        with _LOCK:
            view = self.interactions(rid, account)
            if view is None:
                return refused('not_found')
            with closing(sqlite3.connect(self.path)) as db:
                row = db.execute("""SELECT COALESCE(c.terminal_id,r.terminal_id),COALESCE(c.token_hash,r.control_token_hash)
                                  FROM conversation_run r LEFT JOIN conversation_answer_control c
                                  ON c.run_id=r.id AND c.request_id=?
                                  WHERE r.id=? AND r.tenant=? AND r.account_id=?""",
                    (request_id, rid, account['tenant_id'], account['account_id'])).fetchone()
            token_hash = hashlib.sha256(control_token.encode()).hexdigest() if isinstance(control_token, str) and len(control_token) <= 256 else ''
            if row is None:
                return refused('not_found')
            expected_terminal, expected_hash = row
            if not terminal_id or terminal_id != expected_terminal or not token_hash or not hmac.compare_digest(token_hash, expected_hash):
                return refused('not_owner')
            request = next((q for q in view['requests'] if q['request_id'] == request_id), None)
            if request is None:
                return refused('interaction_not_found')
            if version != request['version']:
                return refused('interaction_version_conflict')
            if not isinstance(idempotency_key, str) or not idempotency_key.strip() or len(idempotency_key) > 160:
                return refused('invalid_idempotency_key')
            private_receipt = None
            if request['kind'] == 'client_action':
                from .client_action_provider import receipt_data
                active = _ACTIVE.get((self.path, rid), {})
                entry = active.get('client_actions', {}).get(request_id)
                token = answer.get('claim_token') if isinstance(answer, dict) else None
                claim_hash = entry.get('claim_hash') if entry else None
                if not claim_hash:
                    with closing(sqlite3.connect(self.path)) as db:
                        saved = db.execute("SELECT json_extract(event,'$.token_digest') FROM conversation_run_event "
                            "WHERE run_id=? AND json_extract(event,'$.type')='client_action_claimed' "
                            "AND json_extract(event,'$.request_id')=? LIMIT 1",(rid,request_id)).fetchone()
                    claim_hash = saved[0] if saved else None
                if (not claim_hash or not isinstance(token,str) or len(token)>100
                        or not hmac.compare_digest(claim_hash,hashlib.sha256(token.encode()).hexdigest())):
                    return refused('client_action_claim_required')
                try:
                    private_receipt = receipt_data({k:v for k,v in answer.items() if k!='claim_token'})
                    answer = {'outcome':private_receipt['outcome'],'receipt_digest':digest(private_receipt)}
                except (ValueError,TypeError,RecursionError):
                    return refused('invalid_interaction_answer')
            try:
                answer = validate_answer(request, answer)
                fingerprint = digest([version, answer])
            except (ValueError, TypeError):
                return refused('invalid_interaction_answer')
            key_hash = digest(idempotency_key)
            with closing(sqlite3.connect(self.path)) as db:
                previous = db.execute("SELECT seq,event FROM conversation_run_event WHERE run_id=? AND json_extract(event,'$.type')='interaction_answer' AND json_extract(event,'$.request_id')=? ORDER BY seq LIMIT 1", (rid, request_id)).fetchone()
            if previous:
                receipt = json.loads(previous[1])
                if receipt['key_hash'] != key_hash:
                    return refused('interaction_already_answered')
                if receipt['fingerprint'] != fingerprint:
                    return refused('idempotency_conflict')
                return {'ok': True, 'state': 'accepted', 'run_id': rid, 'request_id': request_id, 'seq': previous[0], 'replayed': True}
            if request['status'] != 'pending':
                return refused('interaction_' + request['status'])
            active = _ACTIVE.get((self.path, rid))
            if not active or not active['accepting']:
                return refused('interaction_interrupted')
            if private_receipt is not None:
                if not entry:
                    return refused('client_action_inactive')
                if projection is None:
                    return entry['provider'], private_receipt
                if entry['provider'] is not projection[0]:
                    return refused('client_action_access_changed')
            record = {'type': 'interaction_answer', 'schema_version': 1, 'run_id': rid,
                'request_id': request_id, 'version': version, 'answer': answer,
                'key_hash': key_hash, 'fingerprint': fingerprint}
            seq = self.append(rid, record)
            if private_receipt is not None and entry:
                entry['provider'].projected_receipt = projection[1]
            return {'ok': True, 'state': 'accepted', 'run_id': rid, 'request_id': request_id, 'seq': seq, 'replayed': False}

    def office_receipt_events(self, conversation_id, account, file_id, *, cursor=0, limit=100):
        """Only legacy Office outcomes for the exact requested file, never general events."""
        with _LOCK, closing(sqlite3.connect(self.path)) as db:
            rows = db.execute("""SELECT r.started, json_object('name',json_extract(e.event,'$.name'),
                'state',json_extract(e.event,'$.state'),'args',json_object(
                    'file_id',json_extract(e.event,'$.args.file_id'),
                    'parent_file_id',json_extract(e.event,'$.args.parent_file_id'),
                    'format',json_extract(e.event,'$.args.format'),
                    'title',json_extract(e.event,'$.args.title'),
                    'purpose',substr(json_extract(e.event,'$.args.purpose'),1,300)),
                'full',json_object('artifact',json_object('id',CASE WHEN json_valid(json_extract(e.event,'$.full')) THEN json_extract(json_extract(e.event,'$.full'),'$.artifact.id') END)))
                FROM conversation_run r JOIN conversation_run_event e ON e.run_id=r.id
                WHERE r.conversation_id=? AND r.tenant=? AND r.account_id=?
                AND json_valid(r.output) AND coalesce(json_array_length(json_extract(r.output,'$.office_updates')),0)=0
                AND json_valid(e.event) AND json_extract(e.event,'$.name') IN ('edit_office','create_office')
                AND (json_extract(e.event,'$.args.file_id')=? OR json_extract(e.event,'$.args.parent_file_id')=?)
                ORDER BY r.started,r.rowid,e.seq LIMIT ? OFFSET ?""", (conversation_id,account['tenant_id'],account['account_id'],file_id,file_id,max(1,min(int(limit),100)),max(0,int(cursor)))).fetchall()
        result = []
        for started, value in rows:
            event = json.loads(value)
            event['full'] = json.dumps(event['full'])
            result.append({'started': started, 'event': event})
        return result

    def receipt_page(self, conversation_id, account, kind, *, cursor=0, limit=50, file_id=None, continuation_ref=None):
        """Principal-bound metadata projection; cursor counts receipts, never turns.

        Exact lookups have no recent-turn cutoff. No output prose, usage or
        general event stream is deserialized by this interface.
        """
        paths = {'files': '$.files', 'office_updates': '$.office_updates',
                 'tool_continuations': '$.tool_continuations', 'input_files': '$.input_files'}
        path = paths[kind]
        where = ''
        params = [path, conversation_id, account['tenant_id'], account['account_id']]
        if kind == 'tool_continuations':
            where += " AND r.status IN ('ok','done','needs_input')"
        if file_id:
            where += " AND (json_extract(j.value,'$.id')=? OR json_extract(j.value,'$.file_id')=? OR json_extract(j.value,'$.parent_file_id')=? OR json_extract(j.value,'$.parent_id')=?)"
            params += [file_id] * 4
        if continuation_ref:
            where += " AND json_extract(j.value,'$.ref')=?"
            params.append(continuation_ref)
        params += [max(1, min(int(limit), 100)), max(0, int(cursor))]
        with _LOCK, closing(sqlite3.connect(self.path)) as db:
            rows = db.execute("""SELECT r.id, r.started, j.key, j.value FROM conversation_run r,
                json_each(CASE WHEN json_valid(r.output) THEN json_extract(r.output, ?) END) j
                WHERE r.conversation_id=? AND r.tenant=? AND r.account_id=?""" + where +
                " ORDER BY r.started DESC,r.rowid DESC,CAST(j.key AS INTEGER) DESC LIMIT ? OFFSET ?", params).fetchall()
        result = []
        allowed = {'files': ('id','name','parent_id','content_hash'),
                   'input_files': ('file_id','name'),
                   'office_updates': ('name','format','parent_file_id','change','state','file_id','content_hash'),
                   'tool_continuations': ('tenant','account_id','conversation_id','key','ref','tool','binding','declaration','inputs','summary')}
        for rid, started, ordinal, value in rows:
            item = json.loads(value)
            if isinstance(item, dict):
                result.append({'run_id': rid, 'started': started, 'ordinal': int(ordinal),
                               'value': {key: item[key] for key in allowed[kind] if key in item}})
        return result

    def input_files(self, conversation_id, account, *, file_id=None):
        """Bounded original-input identities; never load old prose or other principals."""
        with _LOCK, closing(sqlite3.connect(self.path)) as db:
            rows = db.execute("""SELECT json_extract(output, '$.input_files'),
                (SELECT value FROM json_each(json_extract(output, '$.context'))
                 WHERE json_extract(value, '$.source')='file_manifest' LIMIT 1)
                FROM conversation_run WHERE conversation_id=? AND tenant=? AND account_id=?
                AND json_valid(output) AND (
                    json_array_length(json_extract(output, '$.input_files'))>0 OR EXISTS (
                        SELECT 1 FROM json_each(json_extract(output, '$.context'))
                        WHERE json_extract(value, '$.source')='file_manifest'
                        AND json_extract(value, '$.included')=1))
                AND (? IS NULL OR EXISTS (SELECT 1 FROM json_each(json_extract(output,'$.input_files'))
                    WHERE json_extract(value,'$.file_id')=?) OR EXISTS (
                    SELECT 1 FROM json_each(json_extract(output,'$.context'))
                    WHERE json_extract(value,'$.source')='file_manifest'
                    AND instr(json_extract(value,'$.preview'),?)>0))
                ORDER BY started DESC LIMIT 100""",
                (conversation_id, account['tenant_id'], account['account_id'], file_id,file_id,file_id)).fetchall()
        result, seen = [], set()
        for direct, legacy in rows:
            try:
                values = json.loads(direct) if direct else json.loads(json.loads(legacy).get('preview') or '[]')
            except (ValueError, TypeError, AttributeError):
                continue
            for item in values if isinstance(values, list) else []:
                if not isinstance(item, dict): continue
                fid, name = item.get('file_id'), item.get('name')
                if not isinstance(fid, str) or not fid or len(fid)>100 or fid in seen or file_id and fid!=file_id: continue
                seen.add(fid)
                result.append({'file_id': fid, 'name': str(name or '')[:200]})
                if len(result)>=50: return result
        return result

    def active_for(self, conversation_id, account):
        with _LOCK, closing(sqlite3.connect(self.path)) as db:
            row = db.execute('SELECT id FROM conversation_run WHERE conversation_id=? AND tenant=? AND account_id=? AND status=? ORDER BY started DESC LIMIT 1',
                             (conversation_id, account['tenant_id'], account['account_id'], 'running')).fetchone()
            run = self.get(row[0], account) if row else None
            return run if run and run['status'] == 'running' else None

    def control(self, rid, account, action, text='', terminal_id=None, control_token=None):
        with _LOCK:
            if self.get(rid, account) is None: return 'not_found'
            with closing(sqlite3.connect(self.path)) as db:
                conversation_id = db.execute('SELECT conversation_id FROM conversation_run WHERE id=?', (rid,)).fetchone()
                turn = db.execute('SELECT tenant,account_id,terminal_id,control_token_hash FROM conversation_turn WHERE conversation_id=?',
                                  (conversation_id[0],)).fetchone() if conversation_id and conversation_id[0] else None
            if turn is not None:
                tenant, account_id, turn_terminal_id, token_hash = turn
                supplied_hash = hashlib.sha256(control_token.encode('utf-8')).hexdigest() if isinstance(control_token, str) and len(control_token) <= 256 else ''
                if (tenant != account.get('tenant_id') or account_id != account.get('account_id')
                        or not isinstance(terminal_id, str) or not terminal_id or terminal_id != turn_terminal_id
                        or not supplied_hash or not hmac.compare_digest(supplied_hash, token_hash)):
                    return 'not_owner'
            active = _ACTIVE.get((self.path, rid))
            if (not active or active['cancel'].is_set()
                    or (action != 'stop' and not active['accepting'])): return 'finished'
            if action == 'stop':
                active['cancel'].set()
                active['accepting'] = False
            elif action == 'steer' and text.strip() and len(text) <= 4000:
                if len(active['input']) >= 5: return 'queue_full'
                active['input'].append(text.strip())
            else: return 'invalid'
            self.append(rid, {'type': 'control', 'action': action, 'text': text if action == 'steer' else '', 'state': 'accepted'})
            return 'accepted'
