import json

from . import batches, contributions, findings
from .projection import (
    CURRENT,
    check,
    enum,
    filter_sql,
    get_record,
    integer,
    key,
    limit,
    list_records,
    pack,
    ref,
    timestamp,
    validate_filters,
)


def invalidate_sources(c, sr, state, version=None):
    args = dict(ref=sr, v=version)
    c.sql(
        """DELETE FROM content_versions WHERE tenant=:t AND ref=:ref AND
             (:v IS NULL OR version=:v)""",
        **args,
    )
    valid = c.sql(
        """SELECT version FROM records WHERE tenant=:t AND ref=:ref AND state='live'
                 AND (:v IS NULL OR version=:v)""",
        **args,
    ).fetchall()
    if state == "withdrawn":
        c.sql(
            """UPDATE records SET body='{}',digest='',state='withdrawn' WHERE tenant=:t AND ref=:ref
                 AND (:v IS NULL OR version=:v)""",
            **args,
        )
    else:
        c.sql(
            """UPDATE records SET body='{}',digest='',state='purged' WHERE tenant=:t AND ref=:ref AND state='live'
                 AND (:v IS NULL OR version=:v)""",
            **args,
        )
    if not valid:
        return
    pending = c.sql(
        """SELECT i.*,b.generation FROM batch_items i JOIN batches b ON b.tenant=i.tenant AND b.id=i.batch
                   WHERE i.tenant=:t AND i.ref=:ref AND (:v IS NULL OR i.version=:v)
                   AND i.state IN ('received','unreceived')""",
        **args,
    ).fetchall()
    for item in pending:
        c.sql(
            """UPDATE batch_items SET state='unavailable',outcome=:reason WHERE tenant=:t AND batch=:batch
                 AND ref=:ref AND version=:v""",
            reason=state,
            batch=item["batch"],
            ref=sr,
            v=item["version"],
        )
        batches.receipt(
            c, "source_unavailable", item["batch"], sr, item["version"], item["generation"], state
        )
        batches.complete_if_ready(c, item["batch"])
    affected = c.sql(
        "SELECT * FROM ("
        + findings.LATEST
        + """) f WHERE EXISTS(SELECT 1 FROM evidence e WHERE
                 e.tenant=:t AND e.id=f.id AND e.revision=f.revision AND e.ref=:ref AND (:v IS NULL OR e.version=:v))""",
        **args,
    ).fetchall()
    invalid_versions = {r["version"] for r in valid}
    for f in affected:
        links = findings.linked(c, f["id"], f["revision"])
        if not any(r["ref"] == sr and r["version"] in invalid_versions for r in links):
            continue
        body = json.loads(f["body"])
        available = [r for r in links if r["state"] == "live"]
        if body["evidence_state"] != "withdrawn" and not available:
            body["evidence_state"] = "needs_review"
        elif body["evidence_state"] == "verified":
            # A surviving report alone cannot replace the calculation sample that verified it.
            if not findings.supports_finding(body["finding"], available):
                body["evidence_state"] = "needs_review"
        body["reason"] = "source_" + state
        findings.write_revision(c, f["id"], f, body, links, body["reason"])
    batches.receipt(c, "source_unavailable", sr=sr, version=version, outcome=state)


def withdraw(c, p):
    sr = ref(p.get("source_ref"), "ia")
    current = get_record(c, sr)
    check(current["site"] == c.principal, "not_found", 404)
    c.sql("INSERT OR IGNORE INTO retired_sources VALUES(:t,:ref)", ref=sr)
    invalidate_sources(c, sr, "withdrawn")
    return {"source_ref": sr, "version": current["version"], "state": "withdrawn"}


def cleanup_rows(c, params):
    where, args = filter_sql(params["filters"])
    query = (
        """SELECT * FROM (
        SELECT r.*,COALESCE((SELECT SUM(length(CAST(f.text AS BLOB))) FROM content_fragments f
         WHERE f.tenant=r.tenant AND f.ref=r.ref AND f.version=r.version),0) AS content_bytes,
         EXISTS(SELECT 1 FROM content_versions h WHERE h.tenant=r.tenant AND h.ref=r.ref
         AND h.version=r.version AND h.ready!=1) AS content_in_flight,
         COALESCE((SELECT i.state FROM batch_items i JOIN batches b ON b.tenant=i.tenant AND
         b.id=i.batch WHERE i.tenant=r.tenant AND i.ref=r.ref AND i.version=r.version
         ORDER BY b.seq DESC LIMIT 1),'unclaimed') AS processing_status,
         EXISTS(SELECT 1 FROM batch_items i WHERE i.tenant=r.tenant AND i.ref=r.ref AND i.version=r.version
         AND i.state IN ('unreceived','received')) AS in_batch
        FROM records r WHERE r.tenant=:t AND r.state='live'
        ) WHERE json_extract(body,'$.occurred_at')<=:cutoff """
        + where
        + " ORDER BY json_extract(body,'$.occurred_at'),seq"
    )
    return c.sql(query, cutoff=params["cutoff"], **args)


def protected(c, r):
    b = json.loads(r["body"])
    if r["in_batch"] or r["content_in_flight"] or b["status"] in ("open", "needs_input"):
        return True
    if b.get("sample"):
        return True
    # An unacknowledged result must retain its source until the receiving archive has taken it.
    if c.row(
        """SELECT 1 FROM deliveries d WHERE d.tenant=:t AND d.ref=:ref AND d.version=:v
             AND d.state IN ('pending','failed') AND NOT EXISTS(SELECT 1 FROM deliveries n WHERE n.tenant=d.tenant
             AND n.finding=d.finding AND n.ref=d.ref AND n.revision>d.revision) LIMIT 1""",
        ref=r["ref"],
        v=r["version"],
    ):
        return True
    return False


def payload_bytes(r):
    return max(0, len(r["body"].encode("utf-8")) - 2) + r["content_bytes"]


def storage(c):
    page_size = c.db.execute("PRAGMA page_size").fetchone()[0]
    return {
        "database_page_bytes": page_size * c.db.execute("PRAGMA page_count").fetchone()[0],
        "reusable_page_bytes": page_size * c.db.execute("PRAGMA freelist_count").fetchone()[0],
    }


def preview(c, p):
    filters = validate_filters(p.get("filters", {}))
    days = integer(p.get("retention_days", 30), 0, 36500)
    target = integer(p.get("target_bytes", 0), 0)
    params = {
        "filters": filters,
        "cutoff": max(0, c.now - days * 86400),
        "target_bytes": target,
        "retention_days": days,
    }
    cap = integer(p.get("limit", 500), 1, 1000)
    saved = []
    total_size = protected_count = remaining = 0
    for r in cleanup_rows(c, params):
        if protected(c, r):
            protected_count += 1
        elif len(saved) < cap and (not target or total_size < target):
            saved.append(r["seq"])
            total_size += payload_bytes(r)
        else:
            remaining += 1
    id = key("cl")
    c.sql(
        """INSERT INTO cleanup_plans(tenant,id,owner,params,candidates,at) VALUES(:t,:id,:owner,:params,:ids,:at)""",
        id=id,
        owner=c.principal,
        params=pack(params),
        ids=pack(saved),
        at=c.now,
    )
    return {
        "preview_id": id,
        "eligible_count": len(saved),
        "estimated_bytes": total_size,
        "protected_count": protected_count,
        "remaining_eligible": remaining,
        "measure": "analysis_payload_utf8",
        "storage": storage(c),
        "reason": "capacity" if target else "retention",
    }


def execute(c, p):
    id = ref(p.get("preview_id"), "cl")
    plan = c.need(
        "SELECT * FROM cleanup_plans WHERE tenant=:t AND id=:id AND owner=:owner", id=id, owner=c.principal
    )
    if plan["result"]:
        return json.loads(plan["result"])
    candidates = set(json.loads(plan["candidates"]))
    params = json.loads(plan["params"])
    removed = released = copies = 0
    before = storage(c)
    for r in cleanup_rows(c, params).fetchall():
        if r["seq"] not in candidates or protected(c, r):
            continue
        invalidate_sources(c, r["ref"], "purged", r["version"])
        released += payload_bytes(r)
        removed += 1
        copies += c.row(
            """SELECT COUNT(*) AS n FROM receipts WHERE tenant=:t AND (event='received' OR
                       (event='content_served' AND tool!='web'))
                       AND ref=:ref AND version=:v""",
            ref=r["ref"],
            v=r["version"],
        )["n"]
    result = {
        "preview_id": id,
        "removed_count": removed,
        "released_bytes": released,
        "measure": "analysis_payload_utf8",
        "reason": "capacity" if params["target_bytes"] else "retention",
        "protected_or_changed": len(candidates) - removed,
        "external_copy_disposition": "unconfirmed" if copies else "none_delivered",
        "external_copies": copies,
        "storage_before": before,
        "storage_after_material_cleanup": storage(c),
        "at": c.now,
    }
    c.sql("UPDATE cleanup_plans SET result=:result WHERE tenant=:t AND id=:id", result=pack(result), id=id)
    return result


def report(c, p):
    sid = p.get("scope_id")
    scopes = [
        batches.scope_view(c, r)
        for r in c.sql(
            """SELECT * FROM scopes WHERE tenant=:t AND
                          (:scope IS NULL OR id=:scope) ORDER BY due LIMIT 100""",
            scope=sid,
        )
    ]
    if sid:
        check(scopes, "not_found", 404)
    where, args = filter_sql(scopes[0]["filters"] if sid else {})
    selection = "SELECT * FROM (" + CURRENT + ") WHERE 1=1 " + where
    counts = dict(
        c.row(
            """SELECT COUNT(*) AS records,COUNT(DISTINCT json_extract(body,'$.anonymous_id')) AS users,
                   COUNT(CASE WHEN json_extract(body,'$.feedback')!='none' THEN 1 END) AS feedback,
                   COUNT(CASE WHEN json_extract(body,'$.status')='missing_input' THEN 1 END) AS missing_segments,
                   COUNT(CASE WHEN json_extract(body,'$.status')='delivery_unknown' THEN 1 END) AS unknown_delivery,
                   COUNT(CASE WHEN json_extract(body,'$.account_kind')='test' THEN 1 END) AS test_records,
                   COUNT(CASE WHEN json_extract(body,'$.account_kind')='robot' THEN 1 END) AS robot_records
                   FROM (""" + selection + ")",
            **args,
        )
    )
    base = "SELECT f.* FROM (" + findings.LATEST + ") f WHERE 1=1 "
    if sid:
        base += """ AND EXISTS (SELECT 1 FROM evidence e JOIN (""" + selection + """) r ON r.ref=e.ref
              WHERE e.tenant=:t AND e.id=f.id AND e.revision=f.revision)"""
    period = ""
    for field, op in (("since", ">="), ("until", "<")):
        if p.get(field) is not None:
            period += f" AND f.at{op}:{field}"
            args[field] = timestamp(p[field])
    new_rows = c.sql(base + period + " ORDER BY f.seq DESC LIMIT 100", **args)
    recent = [findings.summary_view(c, r) for r in new_rows]
    recur = [
        findings.summary_view(c, r)
        for r in c.sql(
            base + " AND json_extract(body,'$.reopened')=1 ORDER BY f.seq DESC LIMIT 100", **args
        )
    ]
    high = [
        findings.summary_view(c, r)
        for r in c.sql(
            base
            + """ AND json_extract(body,'$.impact') IN ('high','critical')
          AND json_extract(body,'$.evidence_state') IN ('pending','needs_review') ORDER BY f.seq DESC LIMIT 100""",
            **args,
        )
    ]
    contributor_sql = """SELECT u.* FROM contributions u WHERE u.tenant=:t AND u.state='confirmed'"""
    if sid:
        contributor_sql += (
            """ AND EXISTS(SELECT 1 FROM contribution_evidence e JOIN (""" + selection + """) r
              ON r.ref=e.ref WHERE e.tenant=u.tenant AND e.id=u.id)"""
        )
    period_contrib = period.replace("f.at", "u.verified")
    verified = [
        contributions.view(c, r)
        for r in c.sql(contributor_sql + period_contrib + " ORDER BY u.verified DESC LIMIT 100", **args)
    ]
    counts["confirmed_contributions"] = c.row(
        "SELECT COUNT(*) AS n FROM (" + contributor_sql + ")", **args
    )["n"]
    work_scope = " AND b.scope=:scope" if sid else ""
    stats = c.row(
        """SELECT COUNT(DISTINCT r.reader) AS readers,COUNT(CASE WHEN r.event='received' THEN 1 END) AS received,
                  COUNT(CASE WHEN r.event='content_served' THEN 1 END) AS pages_served,
                  COUNT(CASE WHEN r.event='content_received' THEN 1 END) AS pages_received
                  FROM receipts r LEFT JOIN batches b ON b.tenant=r.tenant AND b.id=r.batch WHERE r.tenant=:t
                  AND r.event IN ('received','processed','content_served','content_received')"""
        + work_scope,
        scope=sid,
    )
    counts.update(dict(stats))
    counts["needs_evidence"] = c.row(
        """SELECT COUNT(*) AS n FROM batch_items i JOIN batches b ON b.tenant=i.tenant
                         AND b.id=i.batch WHERE i.tenant=:t AND i.outcome='needs_evidence'""" + work_scope,
        scope=sid,
    )["n"]
    return {
        "scopes": scopes,
        "counts": counts,
        "findings": recent,
        "high_impact": high,
        "recurrences": recur,
        "contributions": verified,
        "observation_status": "observed" if any(f["trial_observed"] for f in recent) else "unobserved",
    }


def followup(c, p):
    cid = ref(p.get("conclusion_id"), "cn")
    f = findings.latest(c, cid)
    if "review" not in c.privileges and json.loads(f["body"]).get("owner_ref") != c.reader:
        assigned = c.row(
            """SELECT 1 FROM evidence e JOIN batch_items i ON i.tenant=e.tenant AND i.ref=e.ref
                      AND i.version=e.version JOIN batches b ON b.tenant=i.tenant AND b.id=i.batch
                      WHERE e.tenant=:t AND e.id=:cid AND e.revision=:rev AND b.owner=:owner
                      AND b.completed IS NULL LIMIT 1""",
            cid=cid,
            rev=f["revision"],
            owner=c.principal,
        )
        check(assigned, "followup_owner_required", 403)
    decision = enum(p.get("decision"), {"handled", "deferred"})
    body = {
        "conclusion_id": cid,
        "revision": f["revision"],
        "decision": decision,
        "owner_ref": c.reader,
        "at": c.now,
    }
    if p.get("task_ref"):
        body["task_ref"] = findings.task_ref(p["task_ref"])
    if decision == "deferred":
        body["due_at"] = timestamp(p.get("due_at"))
        check(body["due_at"] > c.now, "future_review_required")
        body["reason"] = enum(
            p.get("reason"),
            {"awaiting_evidence", "awaiting_release", "awaiting_user", "capacity", "scheduled_retest"},
        )
    else:
        if p.get("result"):
            body["result"] = enum(
                p["result"], {"case_added", "linked_task", "verified", "corrected", "no_change"}
            )
        check(body.get("result") or body.get("task_ref"), "disposition_required")
    c.sql(
        "INSERT INTO followups(tenant,finding,body,at) VALUES(:t,:id,:body,:at)",
        id=cid,
        body=pack(body),
        at=c.now,
    )
    return body


def export(c, p):
    data = dict(p)
    kind = enum(data.pop("kind", "records"), {"records", "conclusions", "contributions", "receipts"})
    fn = {
        "records": list_records,
        "conclusions": findings.list_findings,
        "contributions": contributions.list_contributions,
        "receipts": batches.receipts_list,
    }[kind]
    if kind != "records":
        filters = data.pop("filters", {})
        check(isinstance(filters, dict), "invalid_filters")
        data.update(filters)
    result = fn(c, data)
    return dict(result, kind=kind)
