import json

from .projection import (
    check,
    current_rows,
    enum,
    get_record,
    integer,
    key,
    limit,
    pack,
    page,
    public_record,
    ref,
    timestamp,
    tool_code,
    validate_filters,
)


def scope_view(c, r):
    periods = 0
    if r["enabled"] and r["due"] <= c.now:
        periods = 1 + int((c.now - r["due"]) // (86400 * r["cadence"]))
    return {
        "scope_id": r["id"],
        "filters": json.loads(r["filters"]),
        "cadence_days": r["cadence"],
        "assigned_tool": r["tool"],
        "schedule_enabled": bool(r["enabled"]),
        "cursor": r["cursor"],
        "next_due_at": r["due"],
        "last_completed_at": r["completed"],
        "overdue_periods": periods,
        "mode": "scheduled" if r["enabled"] else "manual",
    }


def scope_save(c, p):
    sid = p.get("scope_id")
    previous = None
    if sid:
        previous = c.need("SELECT * FROM scopes WHERE tenant=:t AND id=:id", id=ref(sid, "sc"))
        check(previous["owner"] == c.reader or "manage" in c.privileges, "scope_owner_required", 403)
    else:
        sid = key("sc")
    filters = validate_filters(p.get("filters", json.loads(previous["filters"]) if previous else {}))
    cadence = integer(p.get("cadence_days", previous["cadence"] if previous else 7), 1, 365)
    tool = tool_code(p.get("assigned_tool", previous["tool"] if previous else c.tool))
    enabled = p.get("schedule_enabled", bool(previous and previous["enabled"]))
    check(type(enabled) is bool, "invalid_schedule")
    check(not enabled or tool != "web", "tool_required")
    check(not enabled or tool == c.tool or "manage" in c.privileges, "scope_tool_mismatch", 403)
    due = timestamp(p.get("next_due_at", previous["due"] if previous else c.now))
    if previous:
        f = pack(filters)
        if f != previous["filters"]:
            occupied = c.row(
                "SELECT id FROM batches WHERE tenant=:t AND scope=:id AND completed IS NULL", id=sid
            )
            check(not occupied, "scope_has_unfinished_batch", 409)
        c.sql(
            """UPDATE scopes SET cursor=CASE WHEN filters=:f THEN cursor ELSE 0 END,filters=:f,
                 cadence=:cad,tool=:tool,enabled=:ena,due=:due WHERE tenant=:t AND id=:id""",
            f=f,
            cad=cadence,
            tool=tool,
            ena=enabled,
            due=due,
            id=sid,
        )
    else:
        c.sql(
            """INSERT INTO scopes(tenant,id,filters,cadence,tool,enabled,cursor,due,owner)
                 VALUES(:t,:id,:f,:cad,:tool,:enabled,0,:due,:owner)""",
            id=sid,
            f=pack(filters),
            cad=cadence,
            tool=tool,
            enabled=enabled,
            due=due,
            owner=c.reader,
        )
    return scope_view(c, c.need("SELECT * FROM scopes WHERE tenant=:t AND id=:id", id=sid))


def scope_list(c, p):
    after, size = integer(p.get("after", 0)), limit(p)
    rows = c.sql(
        "SELECT rowid AS seq,* FROM scopes WHERE tenant=:t AND rowid>:after ORDER BY rowid LIMIT :n",
        after=after,
        n=size + 1,
    ).fetchall()
    return page(rows, size, lambda r: scope_view(c, r), after=after)


def receipt(
    c,
    event,
    batch=None,
    sr=None,
    version=None,
    generation=None,
    outcome=None,
    conclusion=None,
    page_index=None,
):
    rid = key("rc")
    c.sql(
        """INSERT INTO receipts(tenant,id,event,reader,tool,conversation,batch,ref,version,
             generation,outcome,conclusion,at,page_index) VALUES(:t,:id,:event,:reader,:tool,:conversation,:batch,
             :ref,:v,:generation,:outcome,:conclusion,:at,:idx)""",
        id=rid,
        event=event,
        reader=c.reader,
        tool=c.tool,
        conversation=c.conversation,
        batch=batch,
        ref=sr,
        v=version,
        generation=generation,
        outcome=outcome,
        conclusion=conclusion,
        at=c.now,
        idx=page_index,
    )
    return receipt_view(c.need("SELECT * FROM receipts WHERE tenant=:t AND id=:id", id=rid))


def receipt_view(r):
    return {
        "receipt_id": r["id"],
        "event": r["event"],
        "reader_ref": r["reader"],
        "tool": r["tool"],
        "conversation_ref": r["conversation"],
        "batch_id": r["batch"],
        "source_ref": r["ref"],
        "version": r["version"],
        "generation": r["generation"],
        "outcome": r["outcome"],
        "conclusion_id": r["conclusion"],
        "at": r["at"],
        **({"index": r["page_index"]} if r["page_index"] is not None else {}),
    }


def receipts_list(c, p):
    after, size = integer(p.get("after", 0)), limit(p)
    cond = ["seq>:after"]
    args = {"after": after, "n": size + 1}
    cols = {
        "batch_id": "batch",
        "source_ref": "ref",
        "reader_ref": "reader",
        "tool": "tool",
        "conclusion_id": "conclusion",
        "event": "event",
        "receipt_id": "id",
        "conversation_ref": "conversation",
    }
    for name, col in cols.items():
        if p.get(name):
            cond.append(f"{col}=:{name}")
            args[name] = p[name]
    if p.get("anonymous_id"):
        cond.append(
            """EXISTS (SELECT 1 FROM records r WHERE r.tenant=receipts.tenant AND r.ref=receipts.ref
                     AND r.version=receipts.version AND r.state='live' AND json_extract(r.body,'$.anonymous_id')=:anon)"""
        )
        args["anon"] = p["anonymous_id"]
    rows = c.sql(
        "SELECT * FROM receipts WHERE tenant=:t AND " + " AND ".join(cond) + " ORDER BY seq LIMIT :n",
        **args,
    ).fetchall()
    return page(rows, size, receipt_view, after=after)


def batch_header(c, b):
    counts = {"total": 0, "unreceived": 0, "received": 0, "processed": 0}
    for r in c.sql(
        "SELECT state,COUNT(*) AS n FROM batch_items WHERE tenant=:t AND batch=:id GROUP BY state",
        id=b["id"],
    ):
        counts[r["state"]] = r["n"]
        counts["total"] += r["n"]
    return {
        "batch_id": b["id"],
        "scope_id": b["scope"],
        "generation": b["generation"],
        "counts": counts,
        "created_at": b["created"],
        "completed_at": b["completed"],
    }


def batch_get(c, p, unfinished=False):
    b = c.need("SELECT * FROM batches WHERE tenant=:t AND id=:id", id=ref(p.get("batch_id"), "ba"))
    result = batch_header(c, b)
    after, size = integer(p.get("after", 0)), integer(p.get("limit", 100), 1, 100)
    where = "AND i.state IN ('unreceived','received')" if unfinished else ""
    rows = c.sql(
        """SELECT r.*,s.ref AS station_ref,s.position AS station_position,i.position,i.state AS item_state,i.outcome,i.conclusion
                 FROM batch_items i JOIN records r ON r.tenant=i.tenant AND r.ref=i.ref AND r.version=i.version
                 LEFT JOIN station_sites s ON s.tenant=r.tenant AND s.site=r.site WHERE i.tenant=:t AND i.batch=:id
                 AND i.position>:after """
        + where
        + " ORDER BY i.position LIMIT :n",
        id=b["id"],
        after=after,
        n=size + 1,
    ).fetchall()
    result.update(
        page(
            rows,
            size,
            lambda r: dict(
                public_record(r),
                processing_status=r["item_state"],
                outcome=r["outcome"],
                conclusion_id=r["conclusion"],
            ),
            cursor="position",
            after=after,
        )
    )
    return result


def batch_list(c, p):
    after, size = integer(p.get("after", 0)), limit(p)
    rows = c.sql(
        """SELECT * FROM batches WHERE tenant=:t AND seq>:after AND (:scope IS NULL OR scope=:scope)
                    ORDER BY seq LIMIT :n""",
        after=after,
        scope=p.get("scope_id"),
        n=size + 1,
    ).fetchall()
    return page(rows, size, lambda b: batch_header(c, b), after=after)


def complete_if_ready(c, bid):
    b = c.need("SELECT * FROM batches WHERE tenant=:t AND id=:id", id=bid)
    if b["completed"] is not None:
        return
    pending = c.row(
        """SELECT 1 FROM batch_items WHERE tenant=:t AND batch=:id
                     AND state IN ('received','unreceived') LIMIT 1""",
        id=bid,
    )
    if pending:
        return
    c.sql("UPDATE batches SET completed=:now WHERE tenant=:t AND id=:id", now=c.now, id=bid)
    c.sql(
        """UPDATE scopes SET cursor=MAX(cursor,:end),completed=:now,due=:now+cadence*86400
             WHERE tenant=:t AND id=:scope""",
        now=c.now,
        end=b["end_seq"],
        scope=b["scope"],
    )


def batch_claim(c, p):
    explicit = p.get("batch_id")
    if explicit:
        b = c.need("SELECT * FROM batches WHERE tenant=:t AND id=:id", id=ref(explicit, "ba"))
        s = c.need("SELECT * FROM scopes WHERE tenant=:t AND id=:id", id=b["scope"])
    else:
        s = c.need("SELECT * FROM scopes WHERE tenant=:t AND id=:id", id=ref(p.get("scope_id"), "sc"))
        b = c.row("SELECT * FROM batches WHERE tenant=:t AND scope=:id AND completed IS NULL", id=s["id"])
    if s["enabled"]:
        check(s["tool"] == c.tool, "different_scheduled_tool", 403)
    if b:
        if b["owner"] != c.principal and b["completed"] is None:
            check(explicit, "unfinished_batch_requires_takeover", 409)
            gen = b["generation"] + 1
            c.sql(
                "UPDATE batches SET owner=:owner,generation=:gen WHERE tenant=:t AND id=:id",
                owner=c.principal,
                gen=gen,
                id=b["id"],
            )
            for i in c.sql(
                """SELECT * FROM batch_items WHERE tenant=:t AND batch=:id
                              AND state IN ('received','unreceived') ORDER BY position""",
                id=b["id"],
            ):
                receipt(c, "claimed", b["id"], i["ref"], i["version"], gen)
        return batch_get(c, {"batch_id": b["id"]}, unfinished=True)
    size = integer(p.get("limit", 100), 1, 100)
    rows = current_rows(c, json.loads(s["filters"]), s["cursor"], size + 1)
    end = (
        rows[size - 1]["seq"]
        if len(rows) > size
        else c.row("SELECT COALESCE(MAX(seq),0) AS n FROM records WHERE tenant=:t")["n"]
    )
    bid = key("ba")
    c.sql(
        """INSERT INTO batches(tenant,id,scope,owner,generation,end_seq,created)
             VALUES(:t,:id,:scope,:owner,1,:end,:at)""",
        id=bid,
        scope=s["id"],
        owner=c.principal,
        end=end,
        at=c.now,
    )
    for i, r in enumerate(rows[:size], 1):
        c.sql(
            """INSERT INTO batch_items(tenant,batch,ref,version,position,state) VALUES
                 (:t,:batch,:ref,:v,:i,'unreceived')""",
            batch=bid,
            ref=r["ref"],
            v=r["version"],
            i=i,
        )
        receipt(c, "claimed", bid, r["ref"], r["version"], 1)
    complete_if_ready(c, bid)
    return batch_get(c, {"batch_id": bid}, unfinished=True)


def claim_due(c, p):
    s = c.row(
        """SELECT * FROM scopes WHERE tenant=:t AND enabled=1 AND tool=:tool AND due<=:now
                 AND (:scope IS NULL OR id=:scope) ORDER BY due,rowid LIMIT 1""",
        now=c.now,
        tool=c.tool,
        scope=p.get("scope_id"),
    )
    if not s:
        return {"due": False}
    active = c.row("SELECT id FROM batches WHERE tenant=:t AND scope=:id AND completed IS NULL", id=s["id"])
    target = {"batch_id": active["id"]} if active else {"scope_id": s["id"]}
    if "limit" in p:
        target["limit"] = p["limit"]
    return dict(batch_claim(c, target), due=True)


def item_update(c, p, process):
    batch = ref(p.get("batch_id"), "ba")
    gen = integer(p.get("generation"), 1)
    sr, v = ref(p.get("source_ref"), "ia"), integer(p.get("version"), 1)
    b = c.need("SELECT * FROM batches WHERE tenant=:t AND id=:id", id=batch)
    check(gen == b["generation"] and b["owner"] == c.principal, "stale_batch_claim", 409)
    args = dict(id=batch, ref=sr, v=v)
    item = c.need(
        "SELECT * FROM batch_items WHERE tenant=:t AND batch=:id AND ref=:ref AND version=:v", **args
    )
    check(get_record(c, sr, v)["state"] == "live", "source_unavailable", 410)
    event = "processed" if process else "received"
    result = c.row(
        """SELECT * FROM receipts WHERE tenant=:t AND batch=:id AND event=:event
                      AND ref=:ref AND version=:v ORDER BY seq LIMIT 1""",
        event=event,
        **args,
    )
    outcome, cn = None, None
    if process:
        outcome = enum(p.get("outcome"), {"conclusion", "needs_evidence", "no_change"})
        if outcome == "conclusion":
            cn = ref(p.get("conclusion_id"), "cn")
            c.need(
                """SELECT 1 FROM evidence WHERE tenant=:t AND id=:cid AND ref=:ref AND version=:v AND
                   revision=(SELECT MAX(revision) FROM findings WHERE tenant=:t AND id=:cid)""",
                cid=cn,
                ref=sr,
                v=v,
            )
        if result:
            check(result["outcome"] == outcome and result["conclusion"] == cn, "already_processed", 409)
        else:
            check(item["state"] == "received", "receipt_required", 409)
    if result:
        return receipt_view(result)
    c.sql(
        """UPDATE batch_items SET state=:state,outcome=:outcome,conclusion=:cn
             WHERE tenant=:t AND batch=:id AND ref=:ref AND version=:v""",
        state=event,
        outcome=outcome,
        cn=cn,
        **args,
    )
    result = receipt(c, event, batch, sr, v, gen, outcome, cn)
    if process:
        complete_if_ready(c, batch)
    return result


def copy_ack(c, p):
    bid, sr, v = ref(p.get("batch_id"), "ba"), ref(p.get("source_ref"), "ia"), integer(p.get("version"), 1)
    disposition = enum(p.get("disposition"), {"deleted", "retained", "unknown"})
    params = dict(id=bid, ref=sr, v=v, reader=c.reader, tool=c.tool, conversation=c.conversation)
    mine = """FROM receipts WHERE tenant=:t AND batch=:id AND ref=:ref AND version=:v AND reader=:reader
             AND tool=:tool AND conversation=:conversation"""
    c.need("SELECT id " + mine + " AND event='received'", **params)
    check(get_record(c, sr, v)["state"] in ("withdrawn", "purged"), "source_still_available", 409)
    old = c.row("SELECT * " + mine + " AND event='copy_disposition' ORDER BY seq DESC LIMIT 1", **params)
    if old:
        if old["outcome"] == disposition:
            return receipt_view(old)
        check(old["outcome"] != "deleted", "copy_already_deleted", 409)
    return receipt(c, "copy_disposition", bid, sr, v, outcome=disposition)
