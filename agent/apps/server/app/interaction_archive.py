"""Tenant- and owner-scoped archive for authenticated AI interactions."""
from contextlib import closing, contextmanager
from contextvars import ContextVar
from functools import lru_cache
import json
import math
import re
import sqlite3
import threading
import time
import uuid

from .interaction_archive_privacy import ReviewArchive, install_review_schema

TERMINAL = frozenset(("completed", "partial", "failed", "refused", "cancelled",
                      "timeout", "delivery_unknown", "needs_input"))
_SECRET_FIELDS = re.compile(
    r'^(?:authorization|proxy_authorization|cookie|set_cookie|password|passwd|secret|token|'
    r'api_?key|access_?token|refresh_?token|control_?token|session_?token|'
    r'session_?webhook|client_?secret|private_?key|signing_?key|'
    r'.*(?:_password|_secret|_api_key|_access_token|_private_key|_signing_key))$', re.I)
_SECRET_TEXT = re.compile(
    r'(?<![A-Za-z0-9])(?:Bearer|Basic)\s+[A-Za-z0-9._~+/=:-]+|\bsk-[a-zA-Z0-9_-]{10,}|'
    r'\b(?:xox[baprs]-[A-Za-z0-9-]+|xapp-[A-Za-z0-9-]+)|\b\d{6,16}:[A-Za-z0-9_-]{30,}|'
    r'(?P<label>(?<![A-Za-z0-9])(?:token|api[_-]?key|access[_-]?token|refresh[_-]?token|control[_-]?token|password|'
    r'client[_-]?secret)\s*["\']?\s*[:=]\s*["\']?)[^\s,;&}\]"\']+', re.I)
_LINK_FIELDS = frozenset(("channel", "scenario", "instance_id", "bot_id", "connection_id",
                          "session_id", "job_id", "project_id", "conversation_id", "message_id",
                          "user_message_id", "run_id", "source_message_id", "parent_receipt_id",
                          "feedback_id", "chat_log_id", "turn_id", "plugin_id",
                          "capability_id", "resource_id", "task_id"))
_binding = ContextVar("private_interaction_archive", default=None)
_active_guard = threading.Lock()
_active = set()


def redacted(value):
    if isinstance(value, dict):
        return {str(key): "[redacted]" if _SECRET_FIELDS.fullmatch(str(key).replace("-", "_"))
                else redacted(item) for key, item in value.items()}
    if isinstance(value, (tuple, list)):
        return [redacted(item) for item in value]
    if isinstance(value, str):
        value = _SECRET_TEXT.sub(lambda match: (match.group("label") or "") + "[redacted]", value)
        value = re.sub(r'(?i)(https?://)[^/\s@]+:[^/\s@]+@', r'\1[redacted]@', value)
        return re.sub(r'https://hooks\.slack\.com/services/[^\s?"\']+', 'https://hooks.slack.com/[redacted]', value)
    if isinstance(value, float) and not math.isfinite(value):
        return {"non_finite_number": str(value)}
    return value


def _encode(value):
    return json.dumps(redacted(value), ensure_ascii=False, separators=(",", ":"), sort_keys=True,
                      allow_nan=False)


def _identifier(value):
    if not isinstance(value, str) or not value.strip() or len(value) > 512:
        raise ValueError("invalid_archive_identifier")
    return value


def _links(values):
    return {key: _identifier(value) for key, value in (values or {}).items()
            if key in _LINK_FIELDS and value is not None and value != ""}


@lru_cache(maxsize=16)
def archive_for(path):
    return InteractionArchive(path)


class InteractionArchive(ReviewArchive):
    """Admission is committed independently of body capture and all later results."""

    def __init__(self, db_path):
        self.path = str(db_path)
        with self._db() as db:
            db.executescript("""
                BEGIN IMMEDIATE;
                CREATE TABLE IF NOT EXISTS interaction_admission (
                    ordinal INTEGER PRIMARY KEY, receipt_id TEXT NOT NULL UNIQUE, tenant TEXT NOT NULL,
                    account_id TEXT NOT NULL, source TEXT NOT NULL, request_id TEXT NOT NULL,
                    received_at REAL NOT NULL, links TEXT NOT NULL, purged_at REAL);
                CREATE INDEX IF NOT EXISTS interaction_actor ON interaction_admission
                    (tenant, account_id, ordinal DESC);
                CREATE INDEX IF NOT EXISTS interaction_request ON interaction_admission
                    (tenant, account_id, source, request_id);
                CREATE INDEX IF NOT EXISTS interaction_run ON interaction_admission
                    (tenant, account_id, json_extract(links,'$.run_id'));
                CREATE INDEX IF NOT EXISTS interaction_job ON interaction_admission
                    (tenant, account_id, json_extract(links,'$.job_id'));
                CREATE TABLE IF NOT EXISTS interaction_body (
                    receipt_id TEXT PRIMARY KEY REFERENCES interaction_admission(receipt_id),
                    input TEXT NOT NULL, status TEXT, output TEXT, finished_at REAL);
                CREATE TABLE IF NOT EXISTS interaction_stage (
                    seq INTEGER PRIMARY KEY, receipt_id TEXT NOT NULL REFERENCES interaction_body(receipt_id),
                    event_id TEXT NOT NULL, kind TEXT NOT NULL, data TEXT NOT NULL, recorded_at REAL NOT NULL,
                    UNIQUE(receipt_id,event_id));
                CREATE INDEX IF NOT EXISTS interaction_stage_receipt ON interaction_stage(receipt_id,seq);
                CREATE INDEX IF NOT EXISTS interaction_feedback_key ON interaction_stage(event_id)
                    WHERE kind='archive_feedback';
                CREATE TABLE IF NOT EXISTS interaction_conversation_source (
                    receipt_id TEXT NOT NULL REFERENCES interaction_admission(receipt_id),
                    conversation_id TEXT NOT NULL, PRIMARY KEY(conversation_id,receipt_id));
                DROP TRIGGER IF EXISTS interaction_conversation_deleted;
                DROP TRIGGER IF EXISTS interaction_derived_source_deleted;
                DROP TRIGGER IF EXISTS interaction_origin_deleted_task_run_record;
                DROP TRIGGER IF EXISTS interaction_origin_deleted_resource_query_record;
                COMMIT;
            """)
            install_review_schema(db)

    @contextmanager
    def _db(self):
        with closing(sqlite3.connect(self.path, timeout=10)) as db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys=ON")
            with db:
                yield db

    def admit(self, *, tenant, account_id, source, request_id=None, links=None):
        receipt_id = uuid.uuid4().hex
        with self._db() as db:
            db.execute("""INSERT INTO interaction_admission
                (receipt_id,tenant,account_id,source,request_id,received_at,links) VALUES (?,?,?,?,?,?,?)""",
                       (receipt_id, _identifier(tenant), _identifier(account_id), _identifier(source),
                        receipt_id if request_id is None else _identifier(request_id), time.time(), _encode(_links(links))))
        return receipt_id

    def record_input(self, receipt_id, value, *, bind_submitted_conversation=False):
        with self._db() as db:
            result = db.execute("""INSERT INTO interaction_body (receipt_id,input)
                SELECT receipt_id,? FROM interaction_admission WHERE receipt_id=? AND purged_at IS NULL""",
                                (_encode(value), receipt_id))
            if result.rowcount != 1:
                raise ValueError("archive_receipt_unavailable")
            if bind_submitted_conversation and isinstance(value, dict) and isinstance(value.get("conversation_id"), str):
                cid = value["conversation_id"]
                db.execute("""UPDATE interaction_admission AS a SET links=json_set(links,'$.conversation_id',?)
                    WHERE a.receipt_id=? AND a.source='main_chat' AND EXISTS
                      (SELECT 1 FROM conversation c WHERE c.id=? AND c.tenant=a.tenant
                       AND c.owner_account_id=a.account_id)""", (cid, receipt_id, cid))

    def receive(self, *, tenant, account_id, source, request_id=None, input, links=None):
        receipt_id = self.admit(tenant=tenant, account_id=account_id, source=source,
                                request_id=request_id, links=links)
        self.record_input(receipt_id, input)
        return receipt_id

    @staticmethod
    def _bind(db, receipt_id, links):
        for key, value in _links(links).items():
            path = "$." + key
            updated = db.execute("""UPDATE interaction_admission SET links=json_set(links,?,?)
                WHERE receipt_id=? AND purged_at IS NULL
                AND (json_extract(links,?) IS NULL OR json_extract(links,?)=?)""",
                                 (path, value, receipt_id, path, path, value))
            if updated.rowcount != 1:
                raise ValueError("archive_link_conflict")

    def bind(self, receipt_id, **links):
        with self._db() as db:
            self._bind(db, receipt_id, links)

    def bind_sources(self, receipt_id, conversation_ids):
        if not isinstance(conversation_ids, (list, tuple)) or not conversation_ids:
            raise ValueError("invalid_archive_sources")
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            for cid in dict.fromkeys(conversation_ids):
                if not db.execute("""SELECT 1 FROM interaction_admission a JOIN conversation c
                    ON c.tenant=a.tenant AND c.owner_account_id=a.account_id
                    WHERE a.receipt_id=? AND a.purged_at IS NULL AND c.id=?""",
                    (receipt_id, _identifier(cid))).fetchone():
                    raise ValueError("archive_source_unavailable")
                db.execute("""INSERT INTO interaction_conversation_source(receipt_id,conversation_id)
                    VALUES (?,?) ON CONFLICT DO NOTHING""", (receipt_id, cid))

    def event(self, receipt_id, *, kind, data, event_id=None):
        event_id = _identifier(event_id) if event_id is not None else uuid.uuid4().hex
        kind = _identifier(kind)
        body = _encode(data)
        with self._db() as db:
            db.execute("""INSERT INTO interaction_stage(receipt_id,event_id,kind,data,recorded_at)
                VALUES (?,?,?,?,?) ON CONFLICT(receipt_id,event_id) DO NOTHING""",
                       (receipt_id, event_id, kind, body, time.time()))
            row = db.execute("SELECT seq,kind,data FROM interaction_stage WHERE receipt_id=? AND event_id=?",
                             (receipt_id, event_id)).fetchone()
            if row["kind"] != kind or row["data"] != body:
                raise ValueError("archive_event_conflict")
            return row["seq"]

    def finish(self, receipt_id, *, status, output=None, links=None):
        if status not in TERMINAL:
            raise ValueError("invalid_archive_status")
        payload = _encode(output)
        with self._db() as db:
            changed = db.execute("""UPDATE interaction_body SET status=?,output=?,finished_at=?
                WHERE receipt_id=? AND status IS NULL""", (status, payload, time.time(), receipt_id))
            if not changed.rowcount:
                row = db.execute("SELECT status,output FROM interaction_body WHERE receipt_id=?",
                                 (receipt_id,)).fetchone()
                if row is None or (row["status"], row["output"]) != (status, payload):
                    raise ValueError("archive_terminal_conflict")
            self._bind(db, receipt_id, links)

    @staticmethod
    def _filters(tenant, account_id, source=None, request_id=None, since=None, until=None, receipt_id=None, **links):
        clauses = ["a.tenant=?", "a.account_id=?"]
        args = [_identifier(tenant), _identifier(account_id)]
        for key, value in (("source", source), ("request_id", request_id), ("receipt_id", receipt_id)):
            if value:
                clauses.append("a." + key + "=?")
                args.append(value)
        for key, operator, value in (("received_at", ">=", since), ("received_at", "<", until)):
            if value is not None:
                clauses.append("a." + key + operator + "?")
                args.append(value)
        for key, value in _links(links).items():
            clauses.append("json_extract(a.links,'$." + key + "')=?")
            args.append(value)
        return " AND ".join(clauses), args

    _SUMMARY = """a.receipt_id,a.source,a.request_id,a.received_at,a.links,b.finished_at,
        CASE WHEN a.purged_at IS NOT NULL THEN 'purged' WHEN b.receipt_id IS NULL THEN 'missing_input'
             ELSE COALESCE(b.status,'open') END AS status"""
    _JOIN = " FROM interaction_admission a LEFT JOIN interaction_body b USING(receipt_id) "

    @staticmethod
    def _public(row):
        return {**dict(row), "links": json.loads(row["links"]), "schema_version": 1}

    def page(self, *, tenant, account_id, cursor=None, limit=50, **filters):
        where, args = self._filters(tenant, account_id, **filters)
        if cursor is not None:
            where += " AND a.ordinal<?"
            args.append(int(cursor))
        limit = max(1, min(int(limit), 100))
        with self._db() as db:
            rows = db.execute("SELECT a.ordinal," + self._SUMMARY + self._JOIN + "WHERE " + where +
                              " ORDER BY a.ordinal DESC LIMIT ?", (*args, limit + 1)).fetchall()
        items = [self._public(row) for row in rows[:limit]]
        for item in items:
            item.pop("ordinal")
        return {"items": items, "next_cursor": rows[limit-1]["ordinal"] if len(rows) > limit else None}

    def summary(self, receipt_id, *, tenant, account_id):
        with self._db() as db:
            row = db.execute("SELECT " + self._SUMMARY + self._JOIN +
                             "WHERE a.receipt_id=? AND a.tenant=? AND a.account_id=?",
                             (receipt_id, _identifier(tenant), _identifier(account_id))).fetchone()
        return self._public(row) if row else None

    def attachment_source(self, receipt_id, file_id, *, tenant, account_id):
        with self._db() as db:
            row=db.execute("""SELECT item.value FROM interaction_admission a
                JOIN interaction_stage e USING(receipt_id) JOIN json_each(e.data) item
                WHERE a.receipt_id=? AND a.tenant=? AND a.account_id=? AND a.purged_at IS NULL
                  AND e.kind='source_versions' AND item.type='object'
                  AND json_extract(item.value,'$.file_id')=? ORDER BY e.seq LIMIT 1""",
                (receipt_id,tenant,account_id,file_id)).fetchone()
        if row:
            ref=json.loads(row[0])
            if (isinstance(ref.get("name"),str) and type(ref.get("version")) is int
                    and isinstance(ref.get("sha256"),str) and re.fullmatch("[a-f0-9]{64}",ref["sha256"])):
                return ref
        return None

    def tenant_summary(self, *, tenant, source=None, since=None, until=None, offset=0, limit=50):
        return self.anonymous_summary(tenant=_identifier(tenant), source=source, since=since, until=until,
                                      offset=max(0,offset), limit=max(1,min(limit,100)), terminal=TERMINAL)

    def detail(self, receipt_id, *, tenant, account_id, after=0, limit=100):
        limit = max(1, min(int(limit), 100))
        with self._db() as db:
            db.execute("BEGIN")
            row = db.execute("SELECT " + self._SUMMARY + ",b.input,b.output" + self._JOIN +
                             "WHERE a.receipt_id=? AND a.tenant=? AND a.account_id=?",
                             (receipt_id, _identifier(tenant), _identifier(account_id))).fetchone()
            if row is None:
                return None
            value = self._public(row)
            for key in ("input", "output"):
                if value[key] is not None:
                    value[key] = json.loads(value[key])
            rows = db.execute("""SELECT seq,event_id,kind,data,recorded_at FROM interaction_stage
                WHERE receipt_id=? AND seq>? ORDER BY seq LIMIT ?""",
                              (receipt_id, after, limit + 1)).fetchall()
            value["events"] = [{**dict(stage), "data": json.loads(stage["data"])} for stage in rows[:limit]]
            value["next_event_cursor"] = rows[limit-1]["seq"] if len(rows) > limit else None
            value.update(self.owner_review(db, receipt_id))
            return value

    def reconcile(self, *, tenant, account_id, since=None, until=None, source=None):
        where, args = self._filters(tenant, account_id, source=source, since=since, until=until)
        with _active_guard:
            running = json.dumps([receipt for path, receipt in _active if path == self.path])
        with self._db() as db:
            rows = db.execute("""SELECT a.source,COUNT(*) AS received,
                COUNT(b.receipt_id) AS archived,
                SUM(a.purged_at IS NOT NULL) AS purged,
                SUM(b.receipt_id IS NULL AND a.purged_at IS NULL) AS missing_input,
                SUM(b.receipt_id IS NOT NULL AND b.status IS NULL) AS open,
                SUM(b.status IS NULL AND a.receipt_id IN (SELECT value FROM json_each(?))) AS executing_here,
                COUNT(b.status) AS finished,
                SUM(EXISTS(SELECT 1 FROM interaction_admission previous
                    WHERE previous.tenant=a.tenant AND previous.account_id=a.account_id
                    AND previous.source=a.source AND previous.request_id=a.request_id
                    AND previous.ordinal<a.ordinal)) AS repeated_requests,
                SUM(EXISTS(SELECT 1 FROM interaction_stage started WHERE started.receipt_id=a.receipt_id
                    AND started.kind='model_request' AND NOT EXISTS(
                    SELECT 1 FROM interaction_stage ended WHERE ended.receipt_id=a.receipt_id
                    AND ended.event_id='result:'||json_extract(started.data,'$.attempt_id')))) AS missing_model_result,
                SUM(EXISTS(SELECT 1 FROM interaction_stage e WHERE e.receipt_id=a.receipt_id
                    AND e.kind NOT IN ('archive_feedback','retained_example','background_duplicate')
                    AND e.recorded_at>b.finished_at)) AS with_late_events""" + self._JOIN +
                "WHERE " + where + " GROUP BY a.source ORDER BY a.source", [running,*args]).fetchall()
        return {"sources": [dict(row) for row in rows], "since": since, "until": until}

    @staticmethod
    def _public_feedback(row):
        data=json.loads(row["data"])
        return {"id":row["event_id"], "feedback_id":row["event_id"], "receipt_id":row["receipt_id"],
                "vote":data["vote"], "note":data["note"], "event_seq":data["event_seq"],
                "feedback_event_seq":row["seq"], "created_at":row["recorded_at"]}

    def record_feedback(self, receipt_id, *, tenant, account_id, submission_id, vote, note="", event_seq=None):
        key=json.dumps([tenant,account_id,receipt_id,submission_id],ensure_ascii=False,separators=(",",":"))
        feedback_id="af_"+uuid.uuid5(uuid.NAMESPACE_URL,key).hex
        payload={"submission_id":submission_id,"vote":vote,"note":note,"event_seq":event_seq}
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            owned=db.execute("""SELECT 1 FROM interaction_admission a JOIN interaction_body b USING(receipt_id)
                WHERE a.receipt_id=? AND a.tenant=? AND a.account_id=? AND a.purged_at IS NULL""",
                (receipt_id,tenant,account_id)).fetchone()
            if not owned:
                return None
            select="SELECT * FROM interaction_stage WHERE receipt_id=? AND kind='archive_feedback' AND event_id=?"
            saved=db.execute(select,(receipt_id,feedback_id)).fetchone()
            if saved:
                previous=json.loads(saved["data"])
                if event_seq is None:
                    payload["event_seq"]=previous["event_seq"]
                if previous!=redacted(payload):
                    raise ValueError("archive_feedback_conflict")
                return self._public_feedback(saved)
            stages="""SELECT seq FROM interaction_stage WHERE receipt_id=?
                      AND kind NOT IN ('archive_feedback','retained_example')"""
            if event_seq is None:
                latest=db.execute(stages+" ORDER BY seq DESC LIMIT 1",(receipt_id,)).fetchone()
                payload["event_seq"]=latest["seq"] if latest else None
            elif not db.execute(stages+" AND seq=?",(receipt_id,event_seq)).fetchone():
                return None
            db.execute("""INSERT INTO interaction_stage(receipt_id,event_id,kind,data,recorded_at)
                       VALUES (?,?,'archive_feedback',?,?)""",(receipt_id,feedback_id,_encode(payload),time.time()))
            return self._public_feedback(db.execute(select,(receipt_id,feedback_id)).fetchone())

    def feedback_origin(self, feedback_id, *, tenant, account_id):
        with self._db() as db:
            if feedback_id.startswith("af_"):
                row=db.execute("""SELECT e.* FROM interaction_stage e JOIN interaction_admission a USING(receipt_id)
                    WHERE e.kind='archive_feedback' AND e.event_id=? AND a.tenant=? AND a.account_id=?
                    AND a.purged_at IS NULL""",(feedback_id,tenant,account_id)).fetchone()
                return self._public_feedback(row) if row else None
            row = db.execute("""SELECT f.id,f.conversation_id,f.message_id,f.vote,f.created_at
                FROM conversation_feedback f JOIN conversation c ON c.id=f.conversation_id
                WHERE f.id=? AND f.tenant=? AND c.tenant=? AND c.owner_account_id=?""",
                             (feedback_id, tenant, tenant, account_id)).fetchone()
        return dict(row) if row else None

    def regression_source(self, receipt_id, feedback_id, event_seq, *, tenant, account_id):
        with self._db() as db:
            if feedback_id.startswith("af_"):
                row=db.execute("""SELECT COALESCE(json_extract(a.links,'$.conversation_id'),'') AS conversation_id,
                    COALESCE(json_extract(a.links,'$.message_id'),'') AS message_id,e.kind
                    FROM interaction_admission a JOIN interaction_stage f USING(receipt_id)
                    JOIN interaction_stage e ON e.receipt_id=a.receipt_id AND e.seq=?
                    WHERE a.receipt_id=? AND a.tenant=? AND a.account_id=? AND a.purged_at IS NULL
                      AND f.kind='archive_feedback' AND f.event_id=?
                      AND e.kind NOT IN ('archive_feedback','retained_example')
                      AND (json_extract(f.data,'$.event_seq') IS NULL OR json_extract(f.data,'$.event_seq')=e.seq)""",
                    (event_seq,receipt_id,tenant,account_id,feedback_id)).fetchone()
                return dict(row) if row else None
            row = db.execute("""SELECT f.conversation_id,f.message_id,e.kind
                FROM interaction_admission a JOIN interaction_stage e USING(receipt_id)
                JOIN conversation_feedback f ON f.conversation_id=json_extract(a.links,'$.conversation_id')
                JOIN conversation c ON c.id=f.conversation_id
                WHERE a.receipt_id=? AND a.tenant=? AND a.account_id=? AND a.source='main_chat'
                  AND e.seq=? AND f.id=? AND c.owner_account_id=a.account_id
                  AND e.kind NOT IN ('archive_feedback','retained_example')
                  AND f.tenant=c.tenant AND c.tenant=a.tenant
                  AND (f.message_id='' OR f.message_id=json_extract(a.links,'$.message_id'))""",
                             (receipt_id, tenant, account_id, event_seq, feedback_id)).fetchone()
        return dict(row) if row else None


class ArchiveBinding:
    """Internal write-only observation scope for one authenticated request."""

    def __init__(self, archive, receipt_id, tenant, account_id):
        self.archive, self.receipt_id = archive, receipt_id
        self.identity = (tenant, account_id)

    def event(self, kind, data, event_id=None):
        return self.archive.event(self.receipt_id, kind=kind, data=data, event_id=event_id)

    def bind(self, **links):
        self.archive.bind(self.receipt_id, **links)

    @contextmanager
    def executing(self):
        key = (self.archive.path, self.receipt_id)
        with _active_guard:
            _active.add(key)
        try:
            yield
        finally:
            with _active_guard:
                _active.discard(key)


def current_archive():
    return _binding.get()


@contextmanager
def archive_scope(binding):
    token = _binding.set(binding)
    try:
        yield
    finally:
        _binding.reset(token)
