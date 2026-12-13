"""Short-lived browser grants anchored to the APP's actual login session."""
from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import json
import secrets
import sqlite3
import time


class FederationError(ValueError):
    def __init__(self, code, status=400):
        self.code, self.status = code, status
        super().__init__(code)


def digest(value):
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


class FederationStore:
    def __init__(self, database):
        self.path = database
        with self.transaction() as db:
            if "federated_sid" not in {r[1] for r in db.execute("PRAGMA table_info(session)")}:
                db.execute("ALTER TABLE session ADD COLUMN federated_sid TEXT")
            db.execute("CREATE UNIQUE INDEX IF NOT EXISTS session_federated_sid ON session(federated_sid) "
                       "WHERE federated_sid IS NOT NULL")
            db.execute("CREATE TABLE IF NOT EXISTS federation_binding (client TEXT, account TEXT, tenant TEXT NOT NULL,"
                       "local_subject TEXT, roles TEXT NOT NULL, revision INTEGER NOT NULL, actor TEXT NOT NULL,"
                       "updated INTEGER NOT NULL, PRIMARY KEY(client,account), UNIQUE(client,local_subject))")
            db.execute("CREATE TABLE IF NOT EXISTS federation_binding_history (client TEXT,account TEXT,revision INTEGER,"
                       "actor TEXT,changed INTEGER,previous TEXT,current TEXT,PRIMARY KEY(client,account,revision))")
            db.execute("CREATE TABLE IF NOT EXISTS federation_ticket (hash TEXT PRIMARY KEY, kind TEXT NOT NULL,"
                       "expires INTEGER NOT NULL, data TEXT NOT NULL)")
            db.execute("CREATE INDEX IF NOT EXISTS federation_ticket_expiry ON federation_ticket(expires)")
            db.execute("""CREATE TABLE IF NOT EXISTS federation_relying_session (
                site_sid TEXT PRIMARY KEY, app_sid TEXT NOT NULL, client TEXT NOT NULL,
                account TEXT NOT NULL, revision INTEGER NOT NULL, notify_url TEXT,
                revoked INTEGER, delivered INTEGER, event_id TEXT NOT NULL,
                retry_at INTEGER NOT NULL DEFAULT 0, attempts INTEGER NOT NULL DEFAULT 0,
                UNIQUE(app_sid, client, revision))""")
            db.execute("CREATE INDEX IF NOT EXISTS federation_site_account ON federation_relying_session(client,account)")
            db.execute("""CREATE TRIGGER IF NOT EXISTS federation_session_removed AFTER DELETE ON session
                WHEN OLD.federated_sid IS NOT NULL BEGIN
                UPDATE federation_relying_session SET revoked=unixepoch()
                WHERE app_sid=OLD.federated_sid AND revoked IS NULL; END""")

    @contextmanager
    def transaction(self, *, write=True):
        db = sqlite3.connect(self.path, timeout=5, isolation_level=None)
        db.row_factory = sqlite3.Row
        try:
            db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            yield db
            db.commit()
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()

    @staticmethod
    def binding(db, client, account):
        row = db.execute("SELECT * FROM federation_binding WHERE client=? AND account=?", (client, account)).fetchone()
        if row is None:
            return None
        return {**dict(row), "roles": json.loads(row["roles"])}

    @staticmethod
    def require_trial_binding(binding, tenant, subject):
        if binding and (
            binding["tenant"] != tenant or binding["local_subject"] not in (None, subject) or binding["roles"]
        ):
            raise FederationError("trial_binding_conflict", 409)

    def set_binding(self, client, account, tenant, local_subject, roles, actor, expected,
                    *, restricted_subject=None):
        with self.transaction() as db:
            old = self.binding(db, client, account)
            version = old["revision"] if old else 0
            if expected != version:
                raise FederationError("binding_revision_conflict", 409)
            if restricted_subject is not None:
                self.require_trial_binding(old, tenant, restricted_subject)
            if old and (old["tenant"], old["local_subject"], old["roles"]) == (tenant, local_subject, roles):
                return old
            stamp = int(time.time())
            try:
                db.execute("INSERT INTO federation_binding VALUES (?,?,?,?,?,?,?,?) ON CONFLICT(client,account) "
                           "DO UPDATE SET tenant=excluded.tenant,local_subject=excluded.local_subject,roles=excluded.roles,"
                           "revision=excluded.revision,actor=excluded.actor,updated=excluded.updated",
                           (client, account, tenant, local_subject, json.dumps(roles), version+1, actor, stamp))
            except sqlite3.IntegrityError as exc:
                raise FederationError("site_account_already_bound", 409) from exc
            current = self.binding(db, client, account)
            db.execute("UPDATE federation_relying_session SET revoked=unixepoch() WHERE client=? AND account=? "
                       "AND revision<>? AND revoked IS NULL", (client, account, current["revision"]))
            db.execute("INSERT INTO federation_binding_history VALUES (?,?,?,?,?,?,?)",
                       (client, account, version+1, actor, stamp, json.dumps(old), json.dumps(current)))
            return current

    def register_session(self, db, app_sid, account, client, revision, notify_url):
        db.execute("INSERT INTO federation_relying_session (site_sid,app_sid,client,account,revision,notify_url,event_id) "
                   "VALUES (?,?,?,?,?,?,?) ON CONFLICT(app_sid,client,revision) DO NOTHING",
                   (secrets.token_urlsafe(32), app_sid, client, account, revision, notify_url, secrets.token_urlsafe(24)))
        row = db.execute("SELECT site_sid,revoked FROM federation_relying_session WHERE app_sid=? AND client=? AND revision=?",
                         (app_sid, client, revision)).fetchone()
        if row["revoked"] is not None:
            raise FederationError("authorization_changed", 401)
        return row["site_sid"]

    def claim_notices(self, now):
        with self.transaction() as db:
            db.execute("UPDATE federation_relying_session SET revoked=? WHERE revoked IS NULL AND NOT EXISTS "
                       "(SELECT 1 FROM session s WHERE s.federated_sid=app_sid AND julianday(s.expires_at)>julianday('now'))", (now,))
            db.execute("DELETE FROM federation_relying_session WHERE revoked<? AND (notify_url IS NULL OR delivered IS NOT NULL)", (now-604800,))
            rows = db.execute("SELECT * FROM federation_relying_session WHERE revoked IS NOT NULL AND notify_url IS NOT NULL "
                              "AND delivered IS NULL AND retry_at<=? ORDER BY retry_at,revoked LIMIT 8", (now,)).fetchall()
            db.executemany("UPDATE federation_relying_session SET retry_at=?,attempts=attempts+1 WHERE site_sid=?",
                           [(now+60, row["site_sid"]) for row in rows])
            return [dict(row) for row in rows]

    def acknowledge(self, row, now, succeeded):
        delay = min(300, 2 ** min(8, row["attempts"] + 1))
        with self.transaction() as db:
            db.execute("UPDATE federation_relying_session SET delivered=?,retry_at=? WHERE site_sid=? AND delivered IS NULL",
                       (now if succeeded else None, now+delay, row["site_sid"]))

    @staticmethod
    def put(db, kind, data, seconds):
        now = int(time.time())
        db.execute("DELETE FROM federation_ticket WHERE expires<=?", (now,))
        token = secrets.token_urlsafe(32)
        db.execute("INSERT INTO federation_ticket VALUES (?,?,?,?)",
                   (digest(token), kind, now+seconds, json.dumps(data)))
        return token

    @staticmethod
    def ticket(db, token, kind, *, consume=False):
        key = digest(token)
        row = db.execute("SELECT data FROM federation_ticket WHERE hash=? AND kind=? AND expires>?",
                         (key, kind, int(time.time()))).fetchone()
        if row is None:
            raise FederationError("invalid_token" if kind == "access" else "invalid_grant",
                                  401 if kind == "access" else 400)
        if consume:
            db.execute("DELETE FROM federation_ticket WHERE hash=?", (key,))
        return json.loads(row["data"])

    @staticmethod
    def session(db, *, token=None, sid=None):
        if token is not None:
            row = db.execute("SELECT account_id,expires_at,federated_sid FROM session WHERE token=?", (token,)).fetchone()
        else:
            row = db.execute("SELECT account_id,expires_at,federated_sid FROM session WHERE federated_sid=?", (sid,)).fetchone()
        if not row:
            raise FederationError("login_required", 401)
        try:
            expiry = datetime.fromisoformat(row["expires_at"])
            if expiry.tzinfo is None or expiry <= datetime.now(timezone.utc):
                raise ValueError()
        except (TypeError, ValueError):
            raise FederationError("login_required", 401) from None
        result = dict(row)
        if token is not None and not result["federated_sid"]:
            result["federated_sid"] = secrets.token_urlsafe(32)
            db.execute("UPDATE session SET federated_sid=? WHERE token=?", (result["federated_sid"], token))
        return result
