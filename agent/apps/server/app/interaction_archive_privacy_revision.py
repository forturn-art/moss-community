"""Invalidate only anonymous text that the source actually served before a privacy correction."""
import hashlib
import json
import re
import unicodedata


_DIRECTORY_FIELDS = ("id","name","username","login_name","display_name","nickname","email","phone")
_PLACEHOLDERS = re.compile(r"〔(?:人员|标识|联系|链接|附件|凭据|地址)〕")


def canonical(text):
    return "".join(unicodedata.normalize("NFKD",ch).casefold() for ch in text
                   if ch in "\r\n\t" or unicodedata.category(ch) not in ("Cf","Cc"))


def install_privacy_revisions(db):
    db.execute("""CREATE TABLE IF NOT EXISTS interaction_review_public_text(
        receipt_id TEXT NOT NULL REFERENCES interaction_admission(receipt_id),tenant TEXT NOT NULL,digest BLOB NOT NULL,
        searchable TEXT NOT NULL,PRIMARY KEY(receipt_id,digest))""")
    db.execute("CREATE INDEX IF NOT EXISTS interaction_review_public_tenant ON interaction_review_public_text(tenant)")
    db.execute("""CREATE TABLE IF NOT EXISTS interaction_review_public_render(
        receipt_id TEXT PRIMARY KEY REFERENCES interaction_admission(receipt_id),version INTEGER NOT NULL,digest BLOB NOT NULL)""")
    db.execute("""CREATE TABLE IF NOT EXISTS interaction_review_content_dependency(
        upstream TEXT NOT NULL,downstream TEXT NOT NULL,PRIMARY KEY(upstream,downstream))""")
    db.execute("""CREATE TABLE IF NOT EXISTS interaction_review_privacy_floor(
        receipt_id TEXT PRIMARY KEY REFERENCES interaction_admission(receipt_id),revision INTEGER NOT NULL)""")
    db.execute("""CREATE TABLE IF NOT EXISTS interaction_review_directory_epoch(
        tenant TEXT PRIMARY KEY,revision INTEGER NOT NULL)""")
    db.execute("""CREATE TABLE IF NOT EXISTS interaction_review_pending_identity(
        tenant TEXT NOT NULL,term TEXT NOT NULL,PRIMARY KEY(tenant,term))""")
    columns = {c[1] for c in db.execute("PRAGMA table_info(account)")}
    if {"tenant_id","id"}<=columns:
        fields = [k for k in _DIRECTORY_FIELDS if k in columns]
        epoch = """INSERT INTO interaction_review_directory_epoch VALUES(NEW.tenant_id,1)
            ON CONFLICT(tenant) DO UPDATE SET revision=revision+1;"""
        for name in ("inserted","changed"):
            change = name=="changed"
            checks = [f"OLD.{k} IS NOT NEW.{k} OR OLD.tenant_id IS NOT NEW.tenant_id" for k in fields]
            event = ("UPDATE OF "+",".join(["tenant_id",*fields])+" ON account WHEN "+" OR ".join(checks)
                     if change else "INSERT ON account")
            terms = " ".join(f"""INSERT OR IGNORE INTO interaction_review_pending_identity(tenant,term)
                SELECT NEW.tenant_id,NEW.{k} WHERE typeof(NEW.{k})='text' AND trim(NEW.{k})<>''
                AND EXISTS(SELECT 1 FROM interaction_review_public_text WHERE tenant=NEW.tenant_id)
                AND ({checks[i] if change else '1'});""" for i,k in enumerate(fields))
            db.execute(f"CREATE TRIGGER IF NOT EXISTS interaction_review_identity_{name} AFTER "+event+" BEGIN "+epoch+terms+" END")
    downstream = "SELECT downstream FROM interaction_review_content_dependency WHERE upstream=NEW.receipt_id"
    db.execute(f"""CREATE TRIGGER IF NOT EXISTS interaction_review_forget_public AFTER UPDATE OF purged_at ON interaction_admission
        WHEN NEW.purged_at IS NOT NULL AND OLD.purged_at IS NULL BEGIN
        INSERT INTO interaction_review_privacy_floor(receipt_id,revision)
            SELECT receipt_id,version+1 FROM interaction_review_index WHERE receipt_id IN ({downstream})
            ON CONFLICT(receipt_id) DO UPDATE SET revision=excluded.revision;
        UPDATE interaction_review_index SET version=version+1 WHERE receipt_id IN ({downstream});
        DELETE FROM interaction_review_public_text WHERE receipt_id=NEW.receipt_id OR receipt_id IN ({downstream});
        DELETE FROM interaction_review_public_render WHERE receipt_id=NEW.receipt_id OR receipt_id IN ({downstream});
        DELETE FROM interaction_review_content_dependency WHERE upstream=NEW.receipt_id OR downstream=NEW.receipt_id;
        END""")


def directory_epoch(db, tenant):
    row = db.execute("SELECT revision FROM interaction_review_directory_epoch WHERE tenant=?",(tenant,)).fetchone()
    return row[0] if row else 0


def invalidate(db, rid):
    db.execute("UPDATE interaction_review_index SET version=version+1 WHERE receipt_id=?",(rid,))
    db.execute("""INSERT INTO interaction_review_privacy_floor SELECT receipt_id,version
        FROM interaction_review_index WHERE receipt_id=?
        ON CONFLICT(receipt_id) DO UPDATE SET revision=excluded.revision""",(rid,))
    db.execute("DELETE FROM interaction_review_public_text WHERE receipt_id=?",(rid,))
    db.execute("DELETE FROM interaction_review_public_render WHERE receipt_id=?",(rid,))


def refresh_privacy(db, tenant):
    # Short write transactions also let other writers proceed during a large directory import.
    while db.execute("SELECT 1 FROM interaction_review_pending_identity WHERE tenant=? LIMIT 1",(tenant,)).fetchone():
        db.execute("BEGIN IMMEDIATE")
        pending = [r[0] for r in db.execute("SELECT term FROM interaction_review_pending_identity WHERE tenant=? LIMIT 32",(tenant,))]
        touched = set()
        for raw in pending:
            term = canonical(raw.strip())
            if not term:
                continue
            query = " FROM interaction_review_public_text WHERE tenant=? AND instr(searchable,?)>0"
            args = tenant,term
            if len(term)<=2 and term.isascii():
                token = re.compile(r"(?<![a-z0-9_])"+re.escape(term)+r"(?![a-z0-9_])")
                touched.update(rid for rid,line in db.execute("SELECT receipt_id,searchable"+query,args) if token.search(line))
            else:
                touched.update(r[0] for r in db.execute("SELECT DISTINCT receipt_id"+query,args))
        for rid in touched:
            invalidate(db,rid)
        db.executemany("DELETE FROM interaction_review_pending_identity WHERE tenant=? AND term=?",((tenant,t) for t in pending))
        db.commit()


def public_words(projected):
    # A turn can have many content revisions. Keep each distinct already-redacted text once and retire it on invalidation.
    labels = {}
    for row in projected["rows"]:
        if row["kind"]=="memory_version":
            continue
        searchable = canonical(_PLACEHOLDERS.sub("\ufffc",row["text"]))
        digest = hashlib.sha256(searchable.encode()).digest()
        labels[digest] = searchable
    return labels.items()


def remember_public(db, tenant, row, words, source_refs):
    db.executemany("""INSERT OR IGNORE INTO interaction_review_public_text(receipt_id,tenant,digest,searchable)
        VALUES(?,?,?,?)""",((row["receipt_id"],tenant,digest,word) for digest,word in words))
    db.executemany("""INSERT OR IGNORE INTO interaction_review_content_dependency(upstream,downstream)
        SELECT receipt_id,? FROM interaction_review_index WHERE tenant=? AND source_ref=?""",
        ((row["receipt_id"],tenant,ref) for ref in source_refs))


def read_consistent(db, tenant, ref, version, query, project):
    # Project large turns without a writer lock. Commit the exposure only against the same source and identity snapshot.
    # If a directory is being edited continuously, the last attempt takes the lock up front for this one record.
    for serialized in (False,False,True):
        refresh_privacy(db,tenant)
        db.execute("BEGIN IMMEDIATE" if serialized else "BEGIN")
        epoch = directory_epoch(db,tenant)
        row = db.execute(query,(tenant,ref)).fetchone()
        if row is None:
            return None
        if row["version"]!=version:
            raise ValueError("stale_source_version")
        record = project(db,row)
        words = public_words(record)
        fingerprint = hashlib.sha256(json.dumps(record,sort_keys=True,ensure_ascii=False,separators=(",",":")).encode()).digest()
        if not serialized:
            db.commit()
            db.execute("BEGIN IMMEDIATE")
            current = db.execute("SELECT version FROM interaction_review_index WHERE tenant=? AND source_ref=?",
                                 (tenant,ref)).fetchone()
            if current is None or current[0]!=version:
                raise ValueError("stale_source_version")
            lost_source = any(not db.execute("""SELECT 1 FROM interaction_review_index i JOIN interaction_admission a
                USING(receipt_id) WHERE i.tenant=? AND i.source_ref=? AND a.purged_at IS NULL""",(tenant,source)).fetchone()
                              for source in record["source_refs"])
            if directory_epoch(db,tenant)!=epoch or lost_source:
                db.rollback()
                continue
        previous = db.execute("SELECT version,digest FROM interaction_review_public_render WHERE receipt_id=?",
                              (row["receipt_id"],)).fetchone()
        # Overlapping newly registered terms can replace an already partly masked word. Never serve two shapes at one version.
        if previous and previous[0]==version and previous[1]!=fingerprint:
            invalidate(db,row["receipt_id"])
            db.commit()
            raise ValueError("stale_source_version")
        if row["purged_at"] is None and (not previous or previous[0]!=version):
            remember_public(db,tenant,row,words,record["source_refs"])
            db.execute("""INSERT INTO interaction_review_public_render VALUES(?,?,?) ON CONFLICT(receipt_id)
                DO UPDATE SET version=excluded.version,digest=excluded.digest""",(row["receipt_id"],version,fingerprint))
        return record
