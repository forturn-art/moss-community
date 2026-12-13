"""Bounded recovery of ordinary, owner-bound chat messages retained before source pairing."""
from datetime import datetime
import hashlib
import json
import time
import uuid


def install_history(db):
    db.execute("""CREATE TABLE IF NOT EXISTS interaction_history_progress(
        tenant TEXT PRIMARY KEY,through_rowid INTEGER NOT NULL,cursor INTEGER NOT NULL,cutoff REAL NOT NULL)""")
    # The opaque conversation marker survives source cleanup to prevent re-import from any old product copy.
    db.execute("""CREATE TABLE IF NOT EXISTS interaction_history_conversation(
        scope_digest BLOB PRIMARY KEY,receipt_id TEXT NOT NULL UNIQUE REFERENCES interaction_admission(receipt_id))""")
    db.execute("""CREATE INDEX IF NOT EXISTS interaction_history_conversation_links ON interaction_admission
        (tenant,account_id,json_extract(links,'$.conversation_id')) WHERE source='main_chat'""")


def _key(*parts):
    return hashlib.sha256(json.dumps(parts,ensure_ascii=False,separators=(",",":")).encode()).digest()


def _original_time(value):
    try:
        timestamp = datetime.fromisoformat(value)
        return timestamp.timestamp() if timestamp.tzinfo is not None else None
    except (TypeError,ValueError,OverflowError,OSError):
        return None


def _already_archived(db, tenant, message, stamp):
    account, conversation = message["owner_account_id"],message["conversation_id"]
    path = "$.user_message_id" if message["role"]=="user" else "$.message_id"
    # Old cleanup erased routing IDs. Within a tombstone's possible recording interval, attribution cannot be proved.
    if db.execute("""SELECT 1 FROM interaction_admission a WHERE a.tenant=? AND a.account_id=? AND a.source='main_chat'
        AND a.purged_at IS NOT NULL AND a.received_at<=? AND a.purged_at>=?
        AND NOT EXISTS(SELECT 1 FROM interaction_history_conversation h WHERE h.receipt_id=a.receipt_id) LIMIT 1""",
        (tenant,account,stamp+0.001,stamp-0.001)).fetchone():
        return True
    if db.execute("""SELECT 1 FROM interaction_admission a WHERE a.tenant=? AND a.account_id=? AND a.source='main_chat'
        AND json_extract(a.links,?)=? AND (json_extract(a.links,'$.conversation_id')=? OR json_extract(a.links,'$.conversation_id') IS NULL)
        LIMIT 1""",(tenant,account,path,message["id"],conversation)).fetchone():
        return True
    # A surviving recording with an unbound answer or request can cover this exact text.
    # An open admission can be executing while pairing starts. Its regular writer keeps ownership.
    payload = ("COALESCE(json_extract(b.input,'$.message'),json_extract(b.input,'$.text'),"
               "CASE WHEN json_type(b.input)='text' THEN json_extract(b.input,'$') END)" if message["role"]=="user"
               else "json_extract(b.output,'$.answer')")
    raw = db.execute("""SELECT 1 FROM interaction_admission a LEFT JOIN interaction_body b USING(receipt_id)
        WHERE a.tenant=? AND a.account_id=? AND a.source='main_chat' AND a.purged_at IS NULL
        AND a.received_at<=? AND (b.finished_at IS NULL OR b.finished_at>=?)
        AND json_extract(a.links,?) IS NULL AND (json_extract(a.links,'$.conversation_id')=? OR json_extract(a.links,'$.conversation_id') IS NULL)
        AND NOT EXISTS(SELECT 1 FROM interaction_history_conversation h WHERE h.receipt_id=a.receipt_id)
        AND (b.status IS NULL OR """+payload+"=?) LIMIT 1",
        (tenant,account,stamp+0.001,stamp-0.001,path,conversation,message["clean_text"])).fetchone()
    return raw is not None


def _recover(db, tenant, message, cutoff):
    from .interaction_archive import redacted
    stamp = _original_time(message["created_at"])
    if stamp is None or not 0<stamp<=cutoff or not isinstance(message["content"],str) or not message["content"].strip():
        return None
    account, conversation = message["owner_account_id"],message["conversation_id"]
    key = _key(tenant,account,conversation)
    group = db.execute("""SELECT h.receipt_id,a.purged_at FROM interaction_history_conversation h
        JOIN interaction_admission a USING(receipt_id) WHERE h.scope_digest=?""",(key,)).fetchone()
    if group and group["purged_at"] is not None:
        return None
    message = dict(message,clean_text=redacted(message["content"]))
    if _already_archived(db,tenant,message,stamp):
        return None
    if group is None:
        rid = uuid.uuid4().hex
        links = {"channel":"web","conversation_id":conversation}
        if message["project"]:
            links["project_id"]=message["project"]
        db.execute("""INSERT INTO interaction_admission(receipt_id,tenant,account_id,source,request_id,received_at,links)
            VALUES(?,?,?,'main_chat',?,?,?)""",(rid,tenant,account,rid,stamp,json.dumps(links)))
        db.execute("INSERT INTO interaction_history_conversation VALUES(?,?)",(key,rid))
        db.execute("""INSERT INTO interaction_body(receipt_id,input,status,finished_at)
            VALUES(?,'{}','delivery_unknown',?)""",(rid,stamp))
    else:
        rid = group["receipt_id"]
    event = "mh_"+_key(tenant,account,conversation,message["id"]).hex()
    data = json.dumps({"role":message["role"],"text":message["clean_text"]},ensure_ascii=False,separators=(",",":"))
    inserted = db.execute("""INSERT INTO interaction_stage(receipt_id,event_id,kind,data,recorded_at)
        VALUES(?,?,'retained_chat_message',?,?) ON CONFLICT(receipt_id,event_id) DO NOTHING""",(rid,event,data,stamp)).rowcount
    if inserted:
        db.execute("UPDATE interaction_admission SET received_at=min(received_at,?) WHERE receipt_id=?",(stamp,rid))
        db.execute("UPDATE interaction_body SET finished_at=max(finished_at,?) WHERE receipt_id=?",(stamp,rid))
    return rid if inserted else None


def backfill(db, tenant, limit):
    # No global scan or archive write on startup. Each paired tenant snapshots the original message rowid boundary once.
    if not all(db.execute("SELECT 1 FROM sqlite_schema WHERE type='table' AND name=?",(t,)).fetchone()
               for t in ("message","conversation","account")):
        return False
    db.execute("BEGIN IMMEDIATE")
    state = db.execute("SELECT * FROM interaction_history_progress WHERE tenant=?",(tenant,)).fetchone()
    if state is None:
        # Originals from the current platform have a trusted per-conversation owner and a recorded message time.
        required = {"message":{"id","conversation_id","role","content","created_at"},
                    "conversation":{"id","tenant","owner_account_id","project"},"account":{"id","tenant_id"}}
        if any(not keys<={c[1] for c in db.execute("PRAGMA table_info("+table+")")} for table,keys in required.items()):
            return False
        through = db.execute("SELECT COALESCE(max(rowid),0) FROM message").fetchone()[0]
        cursor,cutoff = 0,time.time()
        db.execute("INSERT INTO interaction_history_progress VALUES(?,?,?,?)",(tenant,through,cursor,cutoff))
    else:
        cursor,through,cutoff = state["cursor"],state["through_rowid"],state["cutoff"]
    if cursor>=through:
        return False
    rows = db.execute("""SELECT m.rowid AS pos,m.id,m.conversation_id,m.role,m.content,m.created_at,c.owner_account_id,c.project
        FROM message m JOIN conversation c ON c.id=m.conversation_id
        JOIN account u ON u.id=c.owner_account_id AND u.tenant_id=c.tenant
        WHERE m.rowid>? AND m.rowid<=? AND c.tenant=? AND c.owner_account_id<>'' AND m.role IN ('user','assistant')
        ORDER BY m.rowid LIMIT ?""",(cursor,through,tenant,limit)).fetchall()
    changed = {rid for row in rows if (rid:=_recover(db,tenant,row,cutoff)) is not None}
    db.executemany("UPDATE interaction_review_index SET version=version+1 WHERE receipt_id=?",((rid,) for rid in changed))
    cursor = through if len(rows)<limit else rows[-1]["pos"]
    db.execute("UPDATE interaction_history_progress SET cursor=? WHERE tenant=?",(cursor,tenant))
    return cursor<through
