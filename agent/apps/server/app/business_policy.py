"""Tenant service and action decisions on the authoritative account database.

The provider's own data licence is an additional check at the data boundary.
No account identity, hospital entitlement or issuance provenance comes from a client payload.
"""
from contextlib import closing, contextmanager
import json
import sqlite3
import time
from uuid import uuid4

from .business_contract import OBJECT_ID, signature
from .security_audit import init_outbox, queue_event

SCHEMA = (
    """CREATE TABLE IF NOT EXISTS business_service_policy (
        tenant TEXT, service TEXT, enabled INTEGER, revision INTEGER NOT NULL DEFAULT 0,
        PRIMARY KEY (tenant,service))""",
    """CREATE TABLE IF NOT EXISTS business_action_grant (
        tenant TEXT, service TEXT, action TEXT, semantic TEXT, kind TEXT, subject TEXT,
        decision TEXT NOT NULL, objects TEXT NOT NULL, recipients TEXT NOT NULL, issued INTEGER NOT NULL,
        PRIMARY KEY(tenant,service,action,semantic,kind,subject))""",
    """CREATE TABLE IF NOT EXISTS business_policy_audit (
        id TEXT PRIMARY KEY, tenant TEXT, actor TEXT, service TEXT, action TEXT,
        operation TEXT, reason TEXT, revision INTEGER, reference TEXT, at INTEGER)""",
    """CREATE INDEX IF NOT EXISTS business_audit_subject ON business_policy_audit(tenant,actor,service,operation,at DESC)""",
    """CREATE TABLE IF NOT EXISTS business_market_artifact (plugin TEXT, artifact TEXT, issuer TEXT, PRIMARY KEY(plugin,artifact))""",
    """CREATE TABLE IF NOT EXISTS business_market_release (
        plugin TEXT PRIMARY KEY, artifact TEXT, issuer TEXT, service TEXT, actions TEXT,
        floors TEXT, pending TEXT)""",
)


class PolicyError(Exception):
    def __init__(self, status, code):
        super().__init__(code)
        self.status = status


def identifier_list(values, *, nullable=False):
    if values is None and nullable:
        return None
    if (not isinstance(values, list) or len(values) > 100
            or any(not isinstance(k, str) or not OBJECT_ID.fullmatch(k) for k in values)
            or len(set(values)) != len(values)):
        raise PolicyError(422, "invalid_business_scope")
    return sorted(values)


def within(values, ceiling):
    return ceiling is None or values is not None and set(values) <= set(ceiling)


def view_grant(row):
    return {"kind": row["kind"], "subject": row["subject"], "decision": row["decision"],
            "objects": json.loads(row["objects"]), "recipients": json.loads(row["recipients"])}


def _member_scope(rows, designated, legacy):
    grants = [view_grant(row) for row in rows]
    allows = [g for g in grants if g["decision"] == "allow"]
    denials = [g for g in grants if g["decision"] == "deny"]
    if legacy:
        allows.append({"kind": "legacy", "objects": None, "recipients": []})
    destinations = sorted({r for g in allows for r in g["recipients"]}) if designated else [None]
    scopes = []
    sources = set()
    for recipient in destinations:
        excludes = [g["objects"] for g in denials if not g["recipients"] or recipient in g["recipients"]]
        if None in excludes:
            continue
        excluded = {k for items in excludes for k in items}
        allowed = [g for g in allows if (not designated or recipient in g["recipients"])
                   and (g["objects"] is None or set(g["objects"]) - excluded)]
        if not allowed:
            continue
        sources.update(g["kind"] for g in allowed)
        unbounded = any(g["objects"] is None for g in allowed)
        objects = None if unbounded else sorted({k for g in allowed for k in g["objects"]} - excluded)
        scopes.append({"recipient": recipient, "objects": objects,
                       "excluded_objects": sorted(excluded) if unbounded else []})
    if "legacy" in sources:
        reason = "equivalent_organization_asset"
    elif len(sources) == 2:
        reason = "combined_grant"
    elif sources:
        reason = "personal_grant" if "account" in sources else "organization_grant"
    elif denials:
        reason = "personal_exclusion" if any(g["kind"] == "account" for g in denials) else "organization_exclusion"
    else:
        reason = "action_or_scope_required"
    return reason, scopes


class BusinessPolicy:
    def __init__(self, path):
        self.path = path

    @contextmanager
    def connection(self, write=False):
        with closing(sqlite3.connect(self.path, timeout=3)) as db, db:
            db.row_factory = sqlite3.Row
            for statement in SCHEMA:
                db.execute(statement)
            init_outbox(db)
            db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            yield db

    @staticmethod
    def _state(db, tenant, service):
        row = db.execute("SELECT enabled,revision FROM business_service_policy WHERE tenant=? AND service=?",
                         (tenant, service)).fetchone()
        return (None, 0) if row is None else (None if row["enabled"] is None else bool(row["enabled"]), row["revision"])

    @staticmethod
    def _grant(db, tenant, service, action, kind, subject):
        return db.execute("""SELECT * FROM business_action_grant
            WHERE tenant=? AND service=? AND action=? AND semantic=? AND kind=? AND subject=?""",
                          (tenant, service, action["id"], action["digest"], kind, subject)).fetchone()

    @staticmethod
    def _audit(db, tenant, actor, service, action, operation, reason, revision, reference):
        key = uuid4().hex
        db.execute("INSERT INTO business_policy_audit VALUES(?,?,?,?,?,?,?,?,?,?)",
                   (key, tenant, actor, service, action, operation, reason, revision,
                    json.dumps(reference, ensure_ascii=False), time.time_ns()))
        return key

    def mutate(self, actor, tenant, service, change, *, action=None, minimum=0):
        """One compare-and-swap for the decision, its scope and its audit record."""
        admin = "platform:admin" in actor["permissions"]
        own_manager = actor["tenant_id"] == tenant and bool(
            set(actor["permissions"]) & {"tenant:admin", "group:manage_tenant", "group:manage", "org:manage"})
        kind = change["kind"]
        if not (admin or own_manager) or kind in ("service", "delegation") and not admin:
            raise PolicyError(403, "business_delegation_required")
        with self.connection(write=True) as db:
            enabled, revision = self._state(db, tenant, service)
            if kind == "service":
                value = change["enabled"]
                if value == enabled:
                    return revision
                action_key = ""
            else:
                subject = change["subject"]
                decision = change["decision"]
                objects = identifier_list(change.get("objects"), nullable=True)
                recipients = identifier_list(change.get("recipients", []))
                if decision == "allow" and objects == []:
                    raise PolicyError(422, "business_object_scope_required")
                if ((action["recipient"] == "designated" and decision == "allow" and not recipients)
                        or (action["recipient"] != "designated" and recipients)):
                    raise PolicyError(422, "business_recipient_required")
                old = self._grant(db, tenant, service, action, kind, subject)
                if not admin:
                    limit = self._grant(db, tenant, service, action, "delegation", tenant)
                    if not limit or limit["decision"] != "allow" or limit["issued"] < minimum:
                        raise PolicyError(403, "business_delegation_required")
                    needs_scope = decision in {"allow", "deny"}
                    # An empty recipient exclusion covers every recipient and exceeds a finite delegation.
                    if (decision == "deny" and action["recipient"] == "designated" and not recipients
                            or needs_scope and not (within(objects, json.loads(limit["objects"]))
                                                    and within(recipients, json.loads(limit["recipients"])))):
                        raise PolicyError(403, "business_delegation_scope")
                    # Removing a personal exclusion or narrowing an existing denial can enlarge access.
                    # A bounded delegate may only remove/alter grants fully inside its delegation.
                    if old and (not within(json.loads(old["objects"]), json.loads(limit["objects"]))
                                or not within(json.loads(old["recipients"]), json.loads(limit["recipients"]))):
                        raise PolicyError(403, "business_delegation_scope")
                    if old and old["decision"] == "deny" and decision != "deny" and (
                            json.loads(limit["objects"]) is not None or action["recipient"] == "designated"):
                        raise PolicyError(403, "business_delegation_scope")
                requested = {"kind": kind, "subject": subject, "decision": decision,
                             "objects": objects, "recipients": recipients}
                if decision == "clear" and old is None or old and old["issued"] >= minimum and view_grant(old) == requested:
                    return revision
                action_key = action["id"]
            if change["expected_revision"] != revision:
                raise PolicyError(409, "business_policy_changed")
            if kind != "service":
                args = (tenant, service, action_key, action["digest"], kind, subject)
                if decision == "clear":
                    db.execute("""DELETE FROM business_action_grant WHERE tenant=? AND service=? AND action=?
                        AND semantic=? AND kind=? AND subject=?""", args)
                else:
                    db.execute("INSERT OR REPLACE INTO business_action_grant VALUES(?,?,?,?,?,?,?,?,?,?)",
                               (*args, decision, json.dumps(objects), json.dumps(recipients), time.time_ns()))
            else:
                enabled = value
            db.execute("INSERT OR REPLACE INTO business_service_policy VALUES(?,?,?,?)",
                       (tenant, service, enabled, revision + 1))
            event = self._audit(db, tenant, actor["account_id"], service, action_key, "change", kind, revision + 1, change)
            queue_event(db, {"category": "permission", "action": "business.grant_changed", "event_id": event,
                             "object_id": "business-service:" + signature([tenant, service])[:32],
                             "before_version": str(revision), "after_version": str(revision + 1),
                             "phase": "finished", "outcome": "success"}, actor, scope_tenant_id=tenant)
            return revision + 1

    def decide(self, account, service, action, objects, recipient, *, legacy=False, legacy_service=False,
               minimum=0, audit=True, log_denial=False, source=None, lookup_legacy=None):
        tenant, aid = account["tenant_id"], account["account_id"]
        with self.connection(write=audit) as db:
            enabled, revision = self._state(db, tenant, service)
            org = self._grant(db, tenant, service, action, "org", account.get("org_id"))
            personal = self._grant(db, tenant, service, action, "account", aid)
            rows = [r for r in (org, personal) if r and r["issued"] >= minimum]
            if enabled is None and not legacy_service and rows and lookup_legacy is not None:
                # A pre-existing service arrangement belongs to the tenant. A separately authorized
                # member in another organization can use it within their own action and data bounds.
                ids = {r[0] for r in db.execute("""SELECT DISTINCT obj.value FROM org
                    JOIN json_each(org.capabilities) AS obj WHERE org.tenant_id=?""", (tenant,))}
                legacy_service = bool(lookup_legacy(ids))
            def applies(row):
                return within(objects, json.loads(row["objects"])) and (
                    recipient is None or recipient in json.loads(row["recipients"]))
            def denied(row):
                excluded = json.loads(row["objects"])
                destinations = json.loads(row["recipients"])
                return (excluded is None or bool(set(objects) & set(excluded))) and (
                    recipient is None or not destinations or recipient in destinations)
            # Keep an explicit removal from the old account record, even when a new role grants a read action.
            excluded = set()
            if service == "platform.hospital-settlement" and db.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='account'").fetchone():
                old_account = db.execute("SELECT permission_remove FROM account WHERE id=? AND tenant_id=?", (aid, tenant)).fetchone()
                if old_account:
                    excluded = set(json.loads(old_account[0] or "[]"))
            project = not objects and recipient is None
            scopes = []
            if enabled is False or enabled is None and not legacy_service:
                reason = "service_disabled"
            elif (action["id"] in {"monthly-summary", "source-trace", "fee-summary"} and "resource:query" in excluded
                  or service + "." + action["id"] in excluded):
                reason = "personal_exclusion"
            elif project:
                reason, scopes = _member_scope(rows, action["recipient"] == "designated",
                                               legacy and not minimum and org is None)
            elif any(r["decision"] == "deny" and denied(r) for r in rows):
                reason = "personal_exclusion" if personal and personal["decision"] == "deny" and denied(personal) else "organization_exclusion"
            elif personal and personal in rows and personal["decision"] == "allow" and applies(personal):
                reason = "personal_grant"
            elif org and org in rows and org["decision"] == "allow" and applies(org):
                reason = "organization_grant"
            elif (objects and set(objects).issubset({item for r in rows if r["decision"] == "allow"
                    and (recipient is None or recipient in json.loads(r["recipients"]))
                    for item in (json.loads(r["objects"]) or [])})):
                reason = "combined_grant"
            elif legacy and not minimum and org is None:
                reason = "equivalent_organization_asset"
            else:
                reason = "action_or_scope_required"
            allowed = reason in ("personal_grant", "organization_grant", "combined_grant", "equivalent_organization_asset")
            audit_id = self._audit(db, tenant, aid, service, action["id"], "allow" if allowed else "deny",
                                   reason, revision, {"objects": objects, "recipient": recipient, "source": source}) if audit or log_denial and not allowed else None
            result = {"allowed": allowed, "reason": reason, "policy_revision": revision, "audit_id": audit_id}
            if project:
                result["scopes"] = scopes
            return result

    def latest_source_check(self, tenant, account, service):
        """A dated check on a particular request may be displayed; it never authorizes a later request."""
        with self.connection() as db:
            row = db.execute("""SELECT id,action,reference,revision,at FROM business_policy_audit
                WHERE tenant=? AND actor=? AND service=? AND operation='allow'
                AND json_extract(reference,'$.source')='hospital-data-owner' ORDER BY at DESC LIMIT 1""",
                             (tenant, account, service)).fetchone()
        if not row:
            return None
        reference = json.loads(row["reference"])
        return {"audit_id": row["id"], "action": row["action"], "objects": reference["objects"],
                "recipient": reference["recipient"], "policy_revision": row["revision"],
                "checked_at": row["at"] / 1_000_000_000}

    def inspect(self, tenant, service):
        with self.connection() as db:
            enabled, revision = self._state(db, tenant, service)
            grants = [{**view_grant(r), "action": r["action"], "semantic": r["semantic"], "issued": r["issued"]}
                      for r in db.execute("SELECT * FROM business_action_grant WHERE tenant=? AND service=?", (tenant, service))]
        return {"enabled": enabled, "revision": revision, "grants": grants}

    def installed(self, plugin):
        with self.connection() as db:
            row = db.execute("SELECT * FROM business_market_release WHERE plugin=?", (plugin,)).fetchone()
            return dict(row) if row else None

    def artifact_issuer(self, plugin, artifact):
        with self.connection() as db:
            row = db.execute("SELECT issuer FROM business_market_artifact WHERE plugin=? AND artifact=?", (plugin, artifact)).fetchone()
            return row["issuer"] if row else None

    def stage_release(self, plugin, previous, ticket):
        with self.connection(write=True) as db:
            db.execute("INSERT OR IGNORE INTO business_market_release(plugin) VALUES(?)", (plugin,))
            row = db.execute("SELECT artifact,pending FROM business_market_release WHERE plugin=?", (plugin,)).fetchone()
            if row["artifact"] != previous or row["pending"] not in (None, ticket):
                raise PolicyError(409, "market_install_stale")
            db.execute("UPDATE business_market_release SET pending=? WHERE plugin=?", (ticket, plugin))

    def restore_builtin_release(self, plugin, artifact, issuer):
        """Remove only the current contract-free market binding. Keep artifact history."""
        with self.connection(write=True) as db:
            row = db.execute("SELECT * FROM business_market_release WHERE plugin=?", (plugin,)).fetchone()
            if row is None:
                return
            if (row["artifact"] != artifact or row["issuer"] != issuer or row["pending"]
                    or row["service"] or json.loads(row["actions"] or "{}") or json.loads(row["floors"] or "{}")):
                raise PolicyError(409, "market_install_stale")
            db.execute("DELETE FROM business_market_release WHERE plugin=?", (plugin,))

    def finish_release(self, plugin, ticket, artifact=None, issuer=None, spec=None):
        with self.connection(write=True) as db:
            row = db.execute("SELECT * FROM business_market_release WHERE plugin=?", (plugin,)).fetchone()
            if row is None or row["pending"] != ticket:
                if artifact and row and row["artifact"] == artifact and not row["pending"]:
                    return
                raise PolicyError(409, "market_install_stale")
            if artifact is None:
                db.execute("UPDATE business_market_release SET pending=NULL WHERE plugin=?", (plugin,))
                return
            actions = {k: a["digest"] for k, a in spec["actions"].items()} if spec else {}
            previous = json.loads(row["actions"] or "{}")
            floors = json.loads(row["floors"] or "{}")
            # A code rollback cannot restore an old grant for a withdrawn or redefined action.
            for key in actions.keys() - previous.keys():
                if row["artifact"]:
                    floors[key] = time.time_ns()
            for key, old in previous.items():
                if actions.get(key) != old:
                    floors[key] = time.time_ns()
            db.execute("INSERT OR REPLACE INTO business_market_artifact VALUES(?,?,?)", (plugin, artifact, issuer))
            db.execute("""UPDATE business_market_release SET artifact=?,issuer=?,service=?,actions=?,
                floors=?,pending=NULL WHERE plugin=?""",
                       (artifact, issuer, spec["id"] if spec else None, json.dumps(actions), json.dumps(floors), plugin))


def market_issuer(approval):
    publisher = approval.get("publisher_id")
    origin = approval.get("market_origin")
    if not publisher or not origin:
        return None
    return "market-" + signature([origin, publisher])[:32]
