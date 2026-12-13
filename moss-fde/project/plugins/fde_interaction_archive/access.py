"""Anonymous reader references and authorization for the deployment's AAP."""
from contextlib import closing, contextmanager
import hashlib
import hmac
import json
import re
import sqlite3


class EntryError(Exception):
    def __init__(self, code, status=400):
        super().__init__(code)
        self.code = code
        self.status_code = status


class ArchiveAccess:
    def __init__(self, path):
        self.path = path
        with closing(sqlite3.connect(path)) as db, db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS archive_station_state (
                    tenant TEXT PRIMARY KEY, revision INTEGER NOT NULL);
                CREATE TABLE IF NOT EXISTS archive_stations (
                    tenant TEXT NOT NULL, ref TEXT NOT NULL, position INTEGER NOT NULL, label TEXT NOT NULL,
                    code TEXT, legacy INTEGER NOT NULL, PRIMARY KEY(tenant,ref),
                    UNIQUE(tenant,position), UNIQUE(tenant,code));
                CREATE TABLE IF NOT EXISTS archive_station_offers (
                    tenant TEXT NOT NULL, code TEXT NOT NULL, device TEXT NOT NULL, proposal TEXT NOT NULL,
                    assigned TEXT, PRIMARY KEY(tenant,code), UNIQUE(tenant,proposal));
                CREATE TABLE IF NOT EXISTS archive_station_changes (
                    tenant TEXT NOT NULL, key TEXT NOT NULL, digest TEXT NOT NULL, result TEXT NOT NULL,
                    PRIMARY KEY(tenant,key));
                CREATE TABLE IF NOT EXISTS archive_entry_key (
                    id INTEGER PRIMARY KEY CHECK(id=1), secret BLOB NOT NULL);
                CREATE TABLE IF NOT EXISTS archive_feed_candidate (
                    tenant TEXT, code TEXT, PRIMARY KEY(tenant, code));
                CREATE TABLE IF NOT EXISTS archive_feed_binding (
                    tenant TEXT PRIMARY KEY, code TEXT, revision INTEGER NOT NULL);
                CREATE TABLE IF NOT EXISTS archive_feed_change (
                    tenant TEXT, request_hash TEXT, old_revision INTEGER, code TEXT,
                    revision INTEGER NOT NULL, reviewer TEXT, changed_at INTEGER NOT NULL,
                    PRIMARY KEY(tenant, request_hash));
            """)
            db.row_factory = sqlite3.Row
            db.execute("BEGIN IMMEDIATE")
            db.execute("INSERT OR IGNORE INTO archive_entry_key VALUES (1, randomblob(32))")
            self.key = db.execute("SELECT secret FROM archive_entry_key WHERE id=1").fetchone()[0]
            for row in db.execute("""SELECT * FROM archive_feed_binding b WHERE NOT EXISTS
                  (SELECT 1 FROM archive_station_state s WHERE s.tenant=b.tenant)""").fetchall():
                tenant, code, revision = row["tenant"], row["code"], row["revision"]
                ref = self.reference("F", tenant, "paired-source")
                db.execute("INSERT INTO archive_station_state VALUES(?,?)", (tenant, revision))
                db.execute("INSERT INTO archive_stations VALUES(?,?,1,'',?,1)", (tenant,ref,code))
                if code:
                    db.execute("INSERT INTO archive_station_offers VALUES(?,?,'',?,?)", (tenant,code,ref,ref))

    def reference(self, prefix, *fields):
        raw = json.dumps([prefix, *fields], ensure_ascii=False, separators=(",", ":")).encode()
        return prefix + "-" + hmac.new(self.key, raw, hashlib.sha256).hexdigest()[:24].upper()

    def reader(self, principal, client):
        identity = (principal.tenant_id, principal.account_id)
        return {
            "actor_id": self.reference("R", *identity),
            "tool": self.reference("T", *identity, client.client_id) if client else "web",
            "conversation_ref": self.reference("C", *identity, client.client_id, client.grant_id)
                                  if client else self.reference("C", *identity, "web"),
        }

    def pairing_code(self, principal, client):
        return self.reference("S", principal.tenant_id, principal.account_id,
                              client.source_plugin, client.client_id, client.grant_id)

    def _db(self):
        db = sqlite3.connect(self.path, timeout=8)
        db.row_factory = sqlite3.Row
        return db

    def _offer(self, db, tenant, code, device):
        offer = db.execute("SELECT * FROM archive_station_offers WHERE tenant=? AND code=?", (tenant,code)).fetchone()
        if offer:
            if device and not offer["device"]:
                db.execute("UPDATE archive_station_offers SET device=? WHERE tenant=? AND code=?", (device,tenant,code))
            return offer
        first = db.execute("SELECT 1 FROM archive_stations WHERE tenant=? UNION ALL SELECT 1 FROM archive_station_offers WHERE tenant=? LIMIT 1",
                           (tenant,tenant)).fetchone() is None
        proposal = self.reference("F", tenant, "paired-source") if first else self.reference("F", tenant, "candidate", code)
        attempt = 0
        while db.execute("SELECT 1 FROM archive_station_offers WHERE tenant=? AND proposal=? UNION ALL SELECT 1 FROM archive_stations WHERE tenant=? AND ref=?",
                         (tenant,proposal,tenant,proposal)).fetchone():
            attempt += 1
            proposal = self.reference("F", tenant, "candidate",code,attempt)
        db.execute("INSERT INTO archive_station_offers VALUES(?,?,?,?,NULL)",(tenant,code,device,proposal))
        return db.execute("SELECT * FROM archive_station_offers WHERE tenant=? AND code=?", (tenant,code)).fetchone()

    def offer(self, principal, client):
        tenant = principal.tenant_id
        code = self.pairing_code(principal, client)
        device = self.reference("D",tenant,principal.account_id,client.source_plugin,client.client_id)
        with closing(self._db()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("INSERT OR IGNORE INTO archive_feed_candidate VALUES (?,?)", (tenant,code))
            offer = self._offer(db,tenant,code,device)
            station = offer["assigned"] or offer["proposal"]
            if not offer["assigned"]:
                # The old single-station protocol asks for its receiving ID before rotating
                # a child on the same approved device. Only the administrator can bind it.
                prior = db.execute("""SELECT s.ref FROM archive_stations s JOIN archive_station_offers o
                        ON o.tenant=s.tenant AND o.code=s.code WHERE s.tenant=? AND s.legacy=1
                        AND o.device=? AND (SELECT count(*) FROM archive_stations WHERE tenant=s.tenant)=1""",
                        (tenant,device)).fetchone()
                if prior: station = prior["ref"]
            return {"binding_code":code,"station_ref":station,"station_scoped":True}

    @staticmethod
    def public_station(row):
        return {"station_ref":row["ref"],"display_label":"AAP "+str(row["position"]),"enabled":row["code"] is not None}

    def _binding(self, db, tenant):
        rows = db.execute("SELECT * FROM archive_stations WHERE tenant=? ORDER BY position", (tenant,)).fetchall()
        revision = db.execute("SELECT revision FROM archive_station_state WHERE tenant=?",(tenant,)).fetchone()
        return {"revision":revision[0] if revision else 0, "configured":any(r["code"] for r in rows),
                "binding_code":rows[0]["code"] if len(rows)==1 else None,
                "stations":[{**self.public_station(r),"label":r["label"],"binding_code":r["code"]} for r in rows]}

    def binding(self, tenant):
        with closing(self._db()) as db:
            return self._binding(db,tenant)

    def directory(self, tenant):
        with closing(self._db()) as db:
            return {"items":[self.public_station(r) for r in db.execute(
                "SELECT * FROM archive_stations WHERE tenant=? ORDER BY position",(tenant,))]}

    def _active_source(self, db, principal, client):
        # Older snapshots can contain parallel feeds. Keep history, but stop machine
        # traffic until the operator leaves exactly one of those feeds enabled.
        code = self.pairing_code(principal, client)
        return db.execute("""SELECT * FROM archive_stations WHERE tenant=? AND code=?
            AND (SELECT count(*) FROM archive_stations WHERE code IS NOT NULL)=1""",
            (principal.tenant_id, code)).fetchone()

    def existing_legacy(self):
        with closing(self._db()) as db:
            return [dict(r) for r in db.execute("SELECT * FROM archive_stations WHERE legacy=1")]

    def station_actor(self, tenant, station):
        scope = "paired-source" if station["legacy"] else station["ref"]
        return {field:self.reference(prefix,tenant,scope) for field,prefix in
                (("actor_id","R"),("tool","T"),("conversation_ref","C"))}

    def paired(self, principal, client):
        with closing(self._db()) as db:
            return self._active_source(db, principal, client) is not None

    @contextmanager
    def bound_source(self, principal, client):
        # The station is selected by the presented grant for the whole operation,
        # including its write in the separate managed business database.
        with closing(self._db()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            row = self._active_source(db, principal, client)
            if not row: raise EntryError("source_not_paired",403)
            yield row

    def change(self, tenant, actor, body):
        modes={"legacy":({"binding_code"},set()),"add":({"binding_code"},{"label"}),
               "rotate":({"station_ref","binding_code"},set()),"disable":({"station_ref"},set()),
               "rename":({"station_ref","label"},set())}
        mode=body.get("operation","legacy")
        if not isinstance(mode,str) or mode not in modes or ("operation" in body and mode=="legacy"):
            raise EntryError("invalid_request")
        required,optional=modes[mode]
        required=required|{"expected_revision","request_id"}|({"operation"} if mode!="legacy" else set())
        if required-set(body) or set(body)-required-optional: raise EntryError("invalid_request")
        req,expected=body["request_id"],body["expected_revision"]
        code,ref,label=body.get("binding_code"),body.get("station_ref"),body.get("label","")
        if (not isinstance(req,str) or not 1<=len(req)<=128 or type(expected) is not int or expected<0
            or "binding_code" in body and not (mode=="legacy" and code is None) and not
               (isinstance(code,str) and re.fullmatch(r"S-[0-9A-F]{24}",code))
            or "station_ref" in body and not (isinstance(ref,str) and re.fullmatch(r"F-[0-9A-F]{24}",ref))
            or not isinstance(label,str) or len(label)>48 or not label.isprintable() and label):
            raise EntryError("invalid_request")
        key=hashlib.sha256(req.encode()).hexdigest()
        digest=hashlib.sha256(json.dumps([actor,body],ensure_ascii=False,sort_keys=True).encode()).hexdigest()
        with closing(self._db()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            old=db.execute("SELECT digest,result FROM archive_station_changes WHERE tenant=? AND key=?",(tenant,key)).fetchone()
            if old:
                if old["digest"]!=digest: raise EntryError("request_conflict",409)
                return json.loads(old["result"])
            old=db.execute("SELECT * FROM archive_feed_change WHERE tenant=? AND request_hash=?",(tenant,key)).fetchone()
            if old:
                if mode!="legacy" or (old["old_revision"],old["code"],old["reviewer"])!=(expected,code,actor):
                    raise EntryError("request_conflict",409)
                return {"binding_code":code,"configured":code is not None,"revision":old["revision"]}
            state=self._binding(db,tenant)
            if state["revision"]!=expected: raise EntryError("revision_conflict",409)
            if mode=="legacy" and len(state["stations"])>1: raise EntryError("station_required",409)
            if mode=="legacy" and state["stations"]: ref=state["stations"][0]["station_ref"]
            if mode in {"rotate","disable","rename"} and not any(r["station_ref"]==ref for r in state["stations"]):
                raise EntryError("not_found",404)
            creates_source = mode == "add" or mode == "legacy" and ref is None and code
            if creates_source and db.execute("SELECT 1 FROM archive_stations LIMIT 1").fetchone():
                raise EntryError("source_already_configured", 409)
            if not creates_source and code and db.execute(
                "SELECT 1 FROM archive_stations WHERE code IS NOT NULL AND (tenant!=? OR ref!=?) LIMIT 1",
                (tenant, ref),
            ).fetchone():
                raise EntryError("source_already_configured", 409)
            offer=None
            if code:
                if not db.execute("SELECT 1 FROM archive_feed_candidate WHERE tenant=? AND code=?",(tenant,code)).fetchone():
                    raise EntryError("not_found",404)
                offer=self._offer(db,tenant,code,"")
                if offer["assigned"] and (mode=="add" or offer["assigned"]!=ref): raise EntryError("code_already_bound",409)
            if creates_source:
                ref=offer["proposal"] if mode=="add" else self.reference("F",tenant,"paired-source")
                position=len(state["stations"])+1
                db.execute("INSERT INTO archive_stations VALUES(?,?,?,?,?,?)",(tenant,ref,position,label.strip(),code,int(mode=="legacy")))
            elif mode=="rename":
                db.execute("UPDATE archive_stations SET label=? WHERE tenant=? AND ref=?",(label.strip(),tenant,ref))
            elif ref is not None:
                db.execute("UPDATE archive_stations SET code=? WHERE tenant=? AND ref=?",(code,tenant,ref))
            if offer:
                db.execute("UPDATE archive_station_offers SET assigned=? WHERE tenant=? AND code=?",(ref,tenant,code))
            db.execute("INSERT OR REPLACE INTO archive_station_state VALUES(?,?)",(tenant,expected+1))
            result={**self._binding(db,tenant),"station_ref":ref}
            db.execute("INSERT INTO archive_station_changes VALUES(?,?,?,?)",(tenant,key,digest,json.dumps(result)))
            return result
