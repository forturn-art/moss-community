"""Keep tool drafts out of public records until the addressed source returns its privacy review."""

from .projection import check, review_text


def discard(c, finding):
    c.sql("DELETE FROM detail_drafts WHERE tenant=:t AND finding=:id", id=finding)
    c.sql(
        """DELETE FROM delivery_details WHERE tenant=:t AND dispatch IN
             (SELECT id FROM deliveries WHERE tenant=:t AND finding=:id)""",
        id=finding,
    )


def stage(c, finding, revision, draft):
    if draft:
        c.sql("INSERT INTO detail_drafts VALUES(:t,:id,:rev,:draft)", id=finding, rev=revision, draft=draft)


def approved(c, finding, revision):
    rows = c.sql(
        """SELECT d.ref, a.approved FROM deliveries d JOIN delivery_details a
                  ON a.tenant=d.tenant AND a.dispatch=d.id JOIN records r ON r.tenant=d.tenant
                  AND r.ref=d.ref AND r.version=d.version WHERE d.tenant=:t AND d.finding=:id
                  AND d.revision=:rev AND d.status!='withdrawn' AND d.state IN ('received','viewed')
                  AND r.state='live'""",
        id=finding,
        rev=revision,
    )
    return {r["ref"]: r["approved"] for r in rows}


def pending_text(c, delivery):
    if delivery["state"] not in ("pending", "failed") or delivery["status"] == "withdrawn":
        return None
    # This is called only in the paired site's queue projection, never by the public delivery view.
    r = c.row(
        "SELECT draft FROM detail_drafts WHERE tenant=:t AND finding=:id AND revision=:rev",
        id=delivery["finding"],
        rev=delivery["revision"],
    )
    return r["draft"] if r else None


def confirm(c, delivery, status, payload):
    """Runs in the same transaction as the receiving ACK, after checking its state transition."""
    if status != "received":
        check(payload.get("review_detail") in (None, ""), "detail_requires_receiving_ack")
        return
    cid, rev, dispatch = delivery["finding"], delivery["revision"], delivery["id"]
    details = c.row("SELECT approved FROM delivery_details WHERE tenant=:t AND dispatch=:did", did=dispatch)
    if details:
        if "review_detail" in payload:
            check(
                review_text(payload["review_detail"], 600, checked=True, allow_empty=True)
                == details["approved"],
                "review_detail_conflict",
                409,
            )
        return
    stage = c.row(
        "SELECT 1 FROM detail_drafts WHERE tenant=:t AND finding=:id AND revision=:rev", id=cid, rev=rev
    )
    if not stage or delivery["status"] == "withdrawn":
        if payload.get("review_detail"):
            newer = c.row(
                "SELECT 1 FROM findings WHERE tenant=:t AND id=:id AND revision>:rev LIMIT 1",
                id=cid,
                rev=rev,
            )
            # Honor a late transport receipt. A retired revision can never acquire public text again.
            check(newer is not None, "no_pending_detail_review", 409)
        return
    check("review_detail" in payload, "detail_review_required", 409)
    checked = review_text(payload["review_detail"], 600, checked=True, allow_empty=True)
    c.sql("INSERT INTO delivery_details VALUES(:t,:did,:text)", did=dispatch, text=checked)
    pending = c.row(
        """SELECT 1 FROM deliveries WHERE tenant=:t AND finding=:id AND revision=:rev
                     AND status!='withdrawn' AND state IN ('pending','failed') LIMIT 1""",
        id=cid,
        rev=rev,
    )
    if not pending:
        c.sql(
            "DELETE FROM detail_drafts WHERE tenant=:t AND finding=:id AND revision=:rev", id=cid, rev=rev
        )


def impacted(c, source_ref, before_version):
    return c.sql(
        """SELECT f.* FROM findings f JOIN evidence e ON e.tenant=f.tenant AND e.id=f.id AND e.revision=f.revision
                 WHERE e.tenant=:t AND e.ref=:ref AND e.version<:v AND NOT EXISTS(
                   SELECT 1 FROM findings n WHERE n.tenant=f.tenant AND n.id=f.id AND n.revision>f.revision)
                 AND (EXISTS(SELECT 1 FROM detail_drafts a WHERE a.tenant=f.tenant AND a.finding=f.id AND a.revision=f.revision)
                   OR EXISTS(SELECT 1 FROM deliveries d JOIN delivery_details a ON a.tenant=d.tenant AND a.dispatch=d.id
                         WHERE d.tenant=f.tenant AND d.finding=f.id AND d.revision=f.revision))""",
        ref=source_ref,
        v=before_version,
    ).fetchall()
