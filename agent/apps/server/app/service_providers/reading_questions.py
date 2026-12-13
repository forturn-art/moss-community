"""Confirm a prepared reading question only at the owner's actual message commit."""
from contextlib import closing, contextmanager
from datetime import datetime, timedelta, timezone
import hashlib
import json
import logging
from pathlib import Path
import re
import sqlite3
import threading

from dsh_plugin_runtime.governance_usage import active_plugin
from dsh_plugin_runtime.host import require_principal
from dsh_plugin_runtime.public_services import ServiceDescriptor


INTERFACE = "platform.conversation.reading-questions.v1"
CORDIS_OWNER = "platform-reading-questions"
DESCRIPTORS = (ServiceDescriptor(INTERFACE, "reading_questions", "platform.conversation", "request"),)
_REF = re.compile(r"[a-f0-9]{32}\Z")
_DIGEST = re.compile(r"[a-f0-9]{64}\Z")
_RESOURCE = re.compile(r"[A-Za-z0-9_.-]{1,160}\Z")
_SCOPE = "tenant=? AND account=? AND consumer=?"
_OPT_IN = f"SELECT generation, enabled, rights_serial FROM reading_consent WHERE {_SCOPE}"
_PAGE = 32


def _matches(pattern, value):
    return isinstance(value, str) and pattern.fullmatch(value) is not None


class ReadingQuestions:
    def __init__(self, db_path, grant, *, clock=None):
        self.db_path = Path(db_path)
        self.grant = grant
        self.now = clock or (lambda: datetime.now(timezone.utc))
        self._schema_lock = threading.Lock()
        self._ready = False

    @contextmanager
    def _db(self):
        with closing(sqlite3.connect(self.db_path, timeout=2)) as db:
            db.row_factory = sqlite3.Row
            with self._schema_lock:
                if not self._ready:
                    self._init(db)
                    self._ready = True
            yield db

    @staticmethod
    def _init(db):
        db.executescript("""
            CREATE TABLE IF NOT EXISTS reading_consent (
                tenant TEXT, account TEXT, consumer TEXT, generation INTEGER NOT NULL,
                enabled INTEGER NOT NULL, rights_serial INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY (tenant,account,consumer));
            CREATE TABLE IF NOT EXISTS reading_submission (
                seq INTEGER PRIMARY KEY AUTOINCREMENT, tenant TEXT, account TEXT, consumer TEXT,
                generation INTEGER NOT NULL, resource TEXT NOT NULL, topic TEXT NOT NULL,
                ref TEXT NOT NULL, digest TEXT NOT NULL, binding TEXT NOT NULL,
                prepared_at TEXT NOT NULL, message_id TEXT, occurred_at TEXT,
                UNIQUE (tenant,account,ref));
            CREATE INDEX IF NOT EXISTS reading_events
                ON reading_submission(tenant,account,consumer,generation,seq) WHERE message_id IS NOT NULL;
            CREATE UNIQUE INDEX IF NOT EXISTS reading_message_once
                ON reading_submission(tenant,account,message_id) WHERE message_id IS NOT NULL;
            CREATE TABLE IF NOT EXISTS reading_used_ref (fingerprint BLOB PRIMARY KEY) WITHOUT ROWID;
            CREATE INDEX IF NOT EXISTS reading_expiry ON reading_submission(tenant,account,consumer,prepared_at);
        """)
        # Workbench removal/re-add changes its public added_at. Organization and
        # account rights can return to the very same value between two reads.
        # Fence existing readers in the transaction that actually changes rights.
        tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if {"org", "account"} <= tables:
            db.executescript("""
                CREATE TRIGGER IF NOT EXISTS reading_org_withdrawal
                AFTER UPDATE OF capabilities,permissions ON org
                WHEN OLD.capabilities IS NOT NEW.capabilities OR OLD.permissions IS NOT NEW.permissions
                BEGIN
                    UPDATE reading_consent SET rights_serial=rights_serial+1 WHERE tenant=OLD.tenant_id
                      AND account IN (SELECT id FROM account WHERE org_id=OLD.id)
                      AND (OLD.permissions IS NOT NEW.permissions OR EXISTS (
                        SELECT value FROM json_each(OLD.capabilities)
                        EXCEPT SELECT value FROM json_each(NEW.capabilities)));
                    DELETE FROM reading_submission WHERE tenant=OLD.tenant_id
                      AND account IN (SELECT id FROM account WHERE org_id=OLD.id)
                      AND (OLD.permissions IS NOT NEW.permissions
                        OR resource NOT IN (SELECT value FROM json_each(NEW.capabilities)));
                END;
                CREATE TRIGGER IF NOT EXISTS reading_identity_withdrawal
                AFTER UPDATE OF org_id,status,tenant_id,role_id,permission_add,permission_remove ON account
                WHEN OLD.org_id IS NOT NEW.org_id OR OLD.status IS NOT NEW.status
                     OR OLD.tenant_id IS NOT NEW.tenant_id OR OLD.role_id IS NOT NEW.role_id
                     OR OLD.permission_add IS NOT NEW.permission_add OR OLD.permission_remove IS NOT NEW.permission_remove
                BEGIN
                    UPDATE reading_consent SET rights_serial=rights_serial+1 WHERE account=OLD.id AND tenant=OLD.tenant_id;
                    DELETE FROM reading_submission WHERE account=OLD.id AND tenant=OLD.tenant_id;
                END;
            """)

    def request(self, payload, principal, *, consumer=None):
        principal = require_principal(principal)
        caller = active_plugin.get()
        if consumer is None:
            consumer = caller
        if not consumer or (caller is not None and caller != consumer):
            raise PermissionError("trusted_reading_consumer_required")
        fields = {"consent": {"action", "enabled", "generation"},
                  "prepare": {"action", "generation", "resource_id", "topic_ref", "submission_ref", "draft_sha256"},
                  "read": {"action", "generation"}}
        action = payload.get("action") if isinstance(payload, dict) else None
        if not isinstance(action, str) or action not in fields:
            raise ValueError("invalid_reading_request")
        expected = fields[action] | ({"after"} if action == "read" and "after" in payload else set())
        generation = payload.get("generation")
        if set(payload) != expected or type(generation) is not int or not 1 <= generation < 2**53:
            raise ValueError("invalid_reading_request")
        scope = (principal.tenant_id, principal.account_id, consumer)
        with self._db() as db:
            if action == "consent":
                return self._consent(db, scope, generation, payload["enabled"])
            if action == "prepare":
                return self._prepare(db, scope, generation, payload, principal)
            return self._read(db, scope, generation, payload.get("after"), principal)

    @staticmethod
    def _consent(db, scope, generation, enabled):
        if type(enabled) is not bool:
            raise ValueError("invalid_reading_consent")
        with db:
            db.execute("BEGIN IMMEDIATE")
            old = db.execute(_OPT_IN, scope).fetchone()
            if old and (generation < old["generation"] or
                        generation == old["generation"] and bool(old["enabled"]) != enabled):
                raise ValueError("stale_reading_consent")
            if not old or generation > old["generation"]:
                db.execute("""INSERT INTO reading_consent(tenant,account,consumer,generation,enabled)
                    VALUES (?,?,?,?,?) ON CONFLICT(tenant,account,consumer) DO UPDATE SET
                    generation=excluded.generation, enabled=excluded.enabled""", (*scope, generation, enabled))
                db.execute(f"DELETE FROM reading_submission WHERE {_SCOPE}", scope)
        return {"generation": generation, "enabled": enabled}

    def _prepare(self, db, scope, generation, payload, principal):
        resource, topic, ref, digest = (payload[k] for k in
            ("resource_id", "topic_ref", "submission_ref", "draft_sha256"))
        if not (_matches(_RESOURCE, resource) and _matches(_REF, topic) and
                _matches(_REF, ref) and _matches(_DIGEST, digest)):
            raise ValueError("invalid_reading_reference")
        state = db.execute(_OPT_IN, scope).fetchone()
        if not state or not state["enabled"] or state["generation"] != generation:
            return {"prepared": False}
        binding = self.grant(principal, scope[2], resource)
        if not binding:
            return {"prepared": False}
        now = self.now()
        with db:
            db.execute("BEGIN IMMEDIATE")
            if db.execute(_OPT_IN, scope).fetchone() != state:
                return {"prepared": False}
            db.execute(f"""DELETE FROM reading_submission WHERE {_SCOPE} AND
                ((message_id IS NULL AND prepared_at < ?) OR (message_id IS NOT NULL AND occurred_at <= ?))""",
                (*scope, (now - timedelta(hours=1)).isoformat(), (now - timedelta(days=14)).isoformat()))
            existing = db.execute(f"""SELECT generation,resource,topic,digest,binding FROM reading_submission
                                      WHERE {_SCOPE} AND ref=?""", (*scope, ref)).fetchone()
            if existing is None:
                # A withdrawn draft can arrive again after a new opt-in. Retain only
                # a one-way use marker, with no identity, topic, scene, message or time columns.
                fingerprint = hashlib.sha256(json.dumps([*scope[:2], ref]).encode()).digest()
                if not db.execute("INSERT OR IGNORE INTO reading_used_ref VALUES (?)", (fingerprint,)).rowcount:
                    return {"prepared": False}
                db.execute("""INSERT INTO reading_submission
                    (tenant,account,consumer,generation,resource,topic,ref,digest,binding,prepared_at)
                    VALUES (?,?,?,?,?,?,?,?,?,?)""",
                    (*scope, generation, resource, topic, ref, digest, binding, now.isoformat()))
            elif tuple(existing) != (generation, resource, topic, digest, binding):
                return {"prepared": False}
        return {"prepared": True, "submission_ref": ref}

    def commit(self, selection, message, conversation, principal):
        """Host-only. The conversation handler supplies the just-committed store result."""
        principal = require_principal(principal)
        if active_plugin.get() is not None:
            raise PermissionError("host_commit_required")
        if (conversation.get("owner_account_id") != principal.account_id or conversation.get("tenant") != principal.tenant_id
                or conversation.get("id") != message.get("conversation_id") or message.get("role") != "user"
                or not message.get("id") or not _matches(_REF, selection.get("submission_ref"))
                or not _matches(_RESOURCE, selection.get("resource_id"))):
            return
        key = (principal.tenant_id, principal.account_id, selection["resource_id"], selection["submission_ref"])
        with self._db() as db:
            row = db.execute("""SELECT * FROM reading_submission
                WHERE tenant=? AND account=? AND resource=? AND ref=? AND message_id IS NULL""", key).fetchone()
            if row is None or row["digest"] != hashlib.sha256(message["content"].encode()).hexdigest():
                return
            instant = datetime.fromisoformat(message["created_at"])
            now = self.now()
            if (instant.tzinfo is None or instant > now or
                    not timedelta(0) <= instant - datetime.fromisoformat(row["prepared_at"]) <= timedelta(hours=1)):
                return
            if self.grant(principal, row["consumer"], row["resource"]) != row["binding"]:
                return
            with db:
                db.execute("""UPDATE OR IGNORE reading_submission SET message_id=?, occurred_at=? WHERE seq=?
                    AND message_id IS NULL AND EXISTS (SELECT 1 FROM reading_consent c
                    WHERE c.tenant=reading_submission.tenant AND c.account=reading_submission.account
                    AND c.consumer=reading_submission.consumer AND c.generation=reading_submission.generation AND c.enabled=1)""",
                    (message["id"], instant.astimezone(timezone.utc).isoformat(), row["seq"]))

    def _read(self, db, scope, generation, after, principal):
        empty = {"events": [], "next_cursor": None}
        state = db.execute(_OPT_IN, scope).fetchone()
        if not state or not state["enabled"] or generation != state["generation"]:
            return empty
        start = 0
        if after is not None:
            if not _matches(_REF, after):
                raise ValueError("invalid_reading_cursor")
            anchor = db.execute(f"""SELECT seq FROM reading_submission WHERE {_SCOPE}
                AND generation=? AND ref=? AND message_id IS NOT NULL""", (*scope, generation, after)).fetchone()
            if anchor is None:
                raise ValueError("stale_reading_cursor")
            start = anchor[0]
        cutoff = (self.now() - timedelta(days=14)).isoformat()
        events, grants = [], {}
        while len(events) <= _PAGE:
            # Release the SQLite reader before checking mounts through the public workbench.
            rows = db.execute(f"""SELECT seq,resource,binding,ref,topic,occurred_at FROM reading_submission
                WHERE {_SCOPE} AND generation=? AND message_id IS NOT NULL AND occurred_at>? AND seq>?
                ORDER BY seq LIMIT ?""", (*scope, generation, cutoff, start, _PAGE + 1)).fetchall()
            if not rows:
                break
            for record in rows:
                resource = record["resource"]
                if resource not in grants:
                    grants[resource] = self.grant(principal, scope[2], resource)
                if grants[resource] != record["binding"]:
                    continue
                events.append({"submission_ref": record["ref"], "scene_ref": resource, "topic_ref": record["topic"],
                               "occurred_at": record["occurred_at"], "consent_generation": generation})
                if len(events) > _PAGE:
                    break
            start = rows[-1]["seq"]
        if db.execute(_OPT_IN, scope).fetchone() != state:
            return empty
        return {"events": events[:_PAGE], "next_cursor": events[_PAGE-1]["submission_ref"] if len(events) > _PAGE else None}


def create(options):
    from fastapi import HTTPException
    from ..auth import account_context
    from ..business_access import require_resource_use
    from ..hosting import get_host
    from ..store import DB_PATH

    def current_grant(principal, consumer, resource):
        host = get_host()
        account = account_context(principal.account_id)
        resources = options.get("resource_store")
        if resources is None:
            resources = getattr(host.services.get("plugin_config"), "resources", None)
        if (resources is None or not account or account.get("tenant_id") != principal.tenant_id
                or resource not in (account.get("org_capabilities") or []) or "resource:query" not in principal.permissions):
            return None
        manifest = host.current_manifest(consumer)
        if manifest is None:
            return None
        declaration = manifest.metadata.get("hosting", {}).get("public_interfaces", {})
        if INTERFACE not in declaration.get("consumes", ()):
            return None
        facts = host.describe_call(consumer, "invoke", principal)
        if facts["permission"]["status"] != "allowed" or facts["runtime"]["status"] != "ACTIVE":
            return None
        try:
            spec = require_resource_use(account, resource, resources, manifest_for=host.current_manifest)
        except HTTPException as exc:
            if exc.status_code in (401, 403, 404, 409):
                return None
            raise
        if spec.plugin != consumer:
            return None
        # The workbench owns personal mounts. Reuse its published state (no SQL
        # into its records); added_at changes on removal and explicit re-add.
        reply = host.call("workbench", "invoke", {"action": "state"}, principal)
        if reply.get("ok") is not True:
            return None
        row = next((r for r in reply["result"]["tools"] if r.get("asset_type") == "resource"
                    and r.get("asset_id") == resource and r.get("front_key") == consumer
                    and r.get("front_available") is True), None)
        if not row or not row.get("added_at"):
            return None
        return f"{account.get('org_id')}:{resources.get(resource).active_version_no}:{row['added_at']}"

    return {"reading_questions": ReadingQuestions(options.get("db_path") or DB_PATH, current_grant)}


def confirm_reading_submission(selection, message, conversation, principal):
    from ..hosting import get_host
    try:
        service = get_host().services.get("reading_questions")
        if service is not None:
            service.commit(selection, message, conversation, principal)
    except Exception:
        # An optional signal cannot turn a successfully stored user message into a failed chat.
        logging.getLogger(__name__).warning("reading_submission_unavailable")
