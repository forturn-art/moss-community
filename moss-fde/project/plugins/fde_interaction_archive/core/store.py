"""SQLite transaction boundary for the archive plugin's already authenticated entry points."""

from contextlib import closing
import hashlib
import hmac
import json
from pathlib import Path
import re
import sqlite3
import time

from . import batches, content, contributions, findings, maintenance, personal_lookup, projection, stations
from .projection import ArchiveError, check, fingerprint, pack
from .schema import ANALYSIS_TABLES, DETAIL_TABLES, READ_TABLES, SCHEMA, STATION_TABLES

# Permissions are capabilities, not an ordered role hierarchy.
ACTIONS = {
    "source.ingest": ("source", True, projection.ingest),
    "source.content.put": ("source", True, content.put),
    "source.identity.pending": ("source", False, personal_lookup.pending),
    "source.identity.answer": ("source", True, personal_lookup.answer),
    "identity.request": ("personal_identity", True, personal_lookup.request),
    "identity.get": ("personal_identity", True, personal_lookup.get),
    "source.withdraw": ("source", True, maintenance.withdraw),
    "outbox.list": ("source", False, findings.outbox),
    "outbox.ack": ("source", True, findings.outbox_ack),
    "records.list": ("read", False, projection.list_records),
    "records.get": ("read", False, projection.detail),
    "records.content": ("read", True, content.read),
    "records.content.ack": ("read", True, content.ack),
    "receipts.list": ("read", False, batches.receipts_list),
    "scope.save": (("work", "manage"), True, batches.scope_save),
    "scope.list": ("read", False, batches.scope_list),
    "batch.claim": ("work", True, batches.batch_claim),
    "batch.claim_due": ("work", True, batches.claim_due),
    "batch.list": ("read", False, batches.batch_list),
    "batch.get": ("read", False, batches.batch_get),
    "batch.receive": ("work", True, lambda c, p: batches.item_update(c, p, False)),
    "batch.process": ("work", True, lambda c, p: batches.item_update(c, p, True)),
    "copy.ack": ("work", True, batches.copy_ack),
    "conclusion.save": ("work", True, findings.save),
    "conclusion.get": ("read", False, findings.get),
    "conclusion.list": ("read", False, findings.list_findings),
    "contribution.propose": ("work", True, contributions.propose),
    "contribution.review": ("review", True, contributions.review),
    "contribution.list": ("read", False, contributions.list_contributions),
    "review.report": ("read", False, maintenance.report),
    "review.followup": (("work", "review"), True, maintenance.followup),
    "cleanup.preview": ("manage", True, maintenance.preview),
    "cleanup.execute": ("manage", True, maintenance.execute),
    "archive.export": (("read", "manage"), False, maintenance.export),
}


class Session:
    def __init__(self, db, tenant, actor, privileges):
        self.db = db
        self.tenant = tenant
        self.privileges = privileges
        self.now = time.time()
        secret = db.execute("SELECT secret FROM archive_keys WHERE key='local_identity'").fetchone()[0]
        self.secret = secret
        self.station = None

        def opaque(prefix, raw):
            message = pack([tenant, prefix, raw]).encode()
            return prefix + "-" + hmac.new(secret, message, hashlib.sha256).hexdigest()[:24].upper()

        reader = actor["actor_id"]
        tool = actor["tool"]
        conv = actor["conversation_ref"]
        self.reader = reader if re.fullmatch(r"R-[A-F0-9]{24}", reader) else opaque("R", reader)
        try:
            self.tool = projection.tool_code(tool)
        except ArchiveError:
            self.tool = opaque("T", tool)
        self.conversation = conv if re.fullmatch(r"C-[A-F0-9]{24}", conv) else opaque("C", conv)
        self.principal = opaque("P", [reader, tool, conv])

    def sql(self, query, **params):
        return self.db.execute(query, {**params, "t": self.tenant})

    def row(self, query, **params):
        return self.sql(query, **params).fetchone()

    def need(self, query, **params):
        row = self.row(query, **params)
        check(row is not None, "not_found", 404)
        return row


def compact_receipt(action, result):
    # A replay must consult live source availability. Never retain a second sample/summary snapshot.
    if action in ("batch.claim", "batch.claim_due") and "batch_id" in result:
        return {k: result[k] for k in ("batch_id", "generation", "due") if k in result}
    if action == "conclusion.save":
        return {k: result[k] for k in ("conclusion_id", "revision")}
    if action in ("contribution.propose", "contribution.review"):
        return {"contribution_id": result["contribution_id"]}
    if action == "outbox.ack":
        return {"dispatch_id": result["dispatch_id"]}
    return result


def replay(c, action, r):
    if action == "source.content.put":
        return content.receipt(c, r)
    if action in ("batch.claim", "batch.claim_due") and "batch_id" in r:
        return dict(batches.batch_get(c, r, unfinished=True), **r)
    if action == "conclusion.save":
        found = c.need(
            "SELECT * FROM findings WHERE tenant=:t AND id=:id AND revision=:v",
            id=r["conclusion_id"],
            v=r["revision"],
        )
        return findings.finding_view(c, found)
    if action in ("contribution.propose", "contribution.review"):
        return contributions.view(
            c,
            contributions.get_contribution(c, r["contribution_id"]),
            history=action == "contribution.review",
        )
    if action == "outbox.ack":
        found = c.need(
            "SELECT * FROM deliveries WHERE tenant=:t AND site=:site AND id=:id",
            site=c.principal,
            id=r["dispatch_id"],
        )
        return findings.delivery_view(c, found)
    return r


class ArchiveReviewStore:
    def __init__(self, db_path):
        self.replies = personal_lookup.Replies()
        self.path = Path(db_path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self._connect()) as db:
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if version == 0:
                db.executescript(SCHEMA)
            elif version in (1, 2, 3, 4, 5):
                db.execute("BEGIN IMMEDIATE")
                current = db.execute("PRAGMA user_version").fetchone()[0]
                if current == 1:
                    db.execute("ALTER TABLE scopes ADD COLUMN owner TEXT NOT NULL DEFAULT ''")
                if current in (1, 2):
                    for statement in DETAIL_TABLES:
                        db.execute(statement)
                if current in (1, 2, 3):
                    for statement in ANALYSIS_TABLES:
                        db.execute(statement)
                if current in (1, 2, 3, 4):
                    if "page_index" not in {
                        row["name"] for row in db.execute("PRAGMA table_info(receipts)")
                    }:
                        db.execute("ALTER TABLE receipts ADD COLUMN page_index INTEGER")
                    for statement in READ_TABLES:
                        db.execute(statement)
                if current in (1,2,3,4,5):
                    for statement in STATION_TABLES:
                        db.execute(statement)
                    db.execute("PRAGMA user_version=6")
                db.commit()
            elif version != 6:
                raise ArchiveError(503, "unsupported_archive_schema")

    def _connect(self):
        db = sqlite3.connect(str(self.path), timeout=8, isolation_level=None)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("PRAGMA secure_delete=ON")
        return db

    def bind_station(self, tenant, actor, station):
        with closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            stations.bind(Session(db,tenant,actor,()),station)

    def invoke(self, action, payload, *, tenant, actor, privileges, station=None):
        check(isinstance(tenant, str) and 0 < len(tenant) <= 512, "identity_required", 403)
        check(
            isinstance(actor, dict)
            and all(
                isinstance(actor.get(k), str) and 0 < len(actor[k]) <= 512
                for k in ("actor_id", "tool", "conversation_ref")
            ),
            "identity_required",
            403,
        )
        check(isinstance(action, str) and action in ACTIONS, "unknown_action", 404)
        permission, mutating, handler = ACTIONS[action]
        grants = (permission,) if isinstance(permission, str) else permission
        check(
            isinstance(privileges, (set, frozenset, list, tuple)) and any(g in privileges for g in grants),
            "forbidden",
            403,
        )
        check(isinstance(payload, dict), "invalid_request")
        rid = payload.get("request_id")
        # Personal lookup uses the expiring ticket as its idempotency key. No name or personal
        # result (including a digest of a name) enters the ordinary request replay store.
        cache_receipt = mutating and action not in {
            "identity.request",
            "identity.get",
            "source.identity.answer",
            "records.content",
            "records.content.ack",
        }
        if cache_receipt:
            check(isinstance(rid, str) and 0 < len(rid) <= 160, "request_id_required")
        with closing(self._connect()) as db:
            try:
                db.execute("BEGIN IMMEDIATE" if mutating else "BEGIN")
                c = Session(db, tenant, actor, frozenset(privileges))
                c.replies = self.replies
                c.station = station
                if station is not None:
                    check("source" in c.privileges and permission=="source","forbidden",403)
                    # First write registers the business identity. Startup publishes older pairs.
                    if mutating: stations.bind(c,station)
                if cache_receipt:
                    request_digest = fingerprint(payload)
                    rid = hashlib.sha256(rid.encode()).hexdigest()
                    stored = c.row(
                        "SELECT * FROM requests WHERE tenant=:t AND actor=:actor AND key=:key",
                        actor=c.principal,
                        key=rid,
                    )
                    if stored:
                        check(
                            stored["action"] == action
                            and hmac.compare_digest(stored["digest"], request_digest),
                            "request_id_conflict",
                            409,
                        )
                        result = replay(c, action, json.loads(stored["receipt"]))
                        if station is not None: result=stations.outgoing(c,action,result)
                        db.commit()
                        return result
                result = handler(c, stations.incoming(c,action,payload) if station is not None else payload)
                if cache_receipt:
                    c.sql(
                        "INSERT INTO requests VALUES(:t,:actor,:key,:action,:digest,:receipt)",
                        actor=c.principal,
                        key=rid,
                        action=action,
                        digest=request_digest,
                        receipt=pack(compact_receipt(action, result)),
                    )
                if station is not None: result=stations.outgoing(c,action,result)
                db.commit()
                return result
            except content.RecheckPages:
                # Only the staging repair marker and the rejected page removal are committed.
                # No released data, request replay, or prior published content has changed.
                db.commit()
                raise
            except ArchiveError:
                db.rollback()
                raise
            except (ValueError, TypeError, OverflowError) as exc:
                db.rollback()
                raise ArchiveError(400, "invalid_request") from exc
            except sqlite3.OperationalError as exc:
                db.rollback()
                code = getattr(exc, "sqlite_errorcode", 0) or 0
                if code & 255 in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
                    raise ArchiveError(503, "archive_busy") from exc
                raise
            except BaseException:
                db.rollback()
                raise
