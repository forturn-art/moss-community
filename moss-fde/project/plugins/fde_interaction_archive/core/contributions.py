import json

from .findings import latest
from .projection import (
    ACCOUNT_KINDS,
    KINDS,
    anonymous,
    check,
    enum,
    get_record,
    integer,
    key,
    limit,
    page,
    ref,
    timestamp,
)

LABELS = {
    "report": "指出已记录的问题",
    "sample": "提供可复现的样例或关键反例",
    "method": "提出可复用的工作方法",
    "verification": "参与同条件验证",
}
METHODS = {
    "source_receipt": "源端行为回执",
    "review": "授权复核",
    "inference": "工具提名",
    "invalidated": "原依据需要复核",
}


def evidence(c, uid):
    return c.sql(
        """SELECT e.ref,e.version,e.confirmed,r.body,r.state FROM contribution_evidence e JOIN records r
                 ON r.tenant=e.tenant AND r.ref=e.ref AND r.version=e.version WHERE e.tenant=:t AND e.id=:id
                 ORDER BY e.rowid""",
        id=uid,
    ).fetchall()


def event(c, id, decision, r=None):
    c.sql(
        """INSERT INTO contribution_history(tenant,id,decision,ref,version,reviewer,at)
             VALUES(:t,:id,:decision,:ref,:v,:reader,:at)""",
        id=id,
        decision=decision,
        ref=r["ref"] if r else None,
        v=r["version"] if r else None,
        reader=c.reader,
        at=c.now,
    )


def add_link(c, id, r, confirmed):
    c.sql(
        """INSERT INTO contribution_evidence(tenant,id,ref,version,confirmed) VALUES(:t,:id,:ref,:v,:yes)
          ON CONFLICT(tenant,id,ref,version) DO UPDATE SET confirmed=MAX(confirmed,excluded.confirmed)""",
        id=id,
        ref=r["ref"],
        v=r["version"],
        yes=bool(confirmed),
    )


def source_of(c, cid, src):
    check(isinstance(src, dict), "evidence_required")
    sr, v = ref(src.get("source_ref"), "ia"), integer(src.get("version"), 1)
    f = latest(c, cid)
    c.need(
        "SELECT 1 FROM evidence WHERE tenant=:t AND id=:id AND revision=:revision AND ref=:ref AND version=:v",
        id=cid,
        revision=f["revision"],
        ref=sr,
        v=v,
    )
    r = get_record(c, sr, v)
    check(r["state"] == "live", "source_unavailable", 410)
    return r, json.loads(f["body"])


def get_contribution(c, id):
    return c.need("SELECT * FROM contributions WHERE tenant=:t AND id=:id", id=ref(id, "co"))


def make(c, cid, person, kind, account_kind, at):
    id = key("co")
    c.sql(
        """INSERT INTO contributions(tenant,id,finding,person,kind,account_kind,state,method,occurred)
             VALUES(:t,:id,:cid,:person,:kind,:ak,'pending','inference',:at)""",
        id=id,
        cid=cid,
        person=person,
        kind=kind,
        ak=account_kind,
        at=at,
    )
    return get_contribution(c, id)


def view(c, r, history=False):
    ev = evidence(c, r["id"])
    has_live = any(e["state"] == "live" for e in ev)
    aid = r["person"] if has_live and r["person"].startswith("U-") else None
    judged = json.loads(latest(c, r["finding"])["body"])["evidence_state"]
    confirmed_count = 0
    first = None
    if aid:
        stats = c.row(
            """SELECT COUNT(DISTINCT finding) AS n FROM contributions
                       WHERE tenant=:t AND person=:person AND state='confirmed'""",
            person=aid,
        )
        confirmed_count = stats["n"]
        first = first_confirmation(c, aid)
    item = {
        "contribution_id": r["id"],
        "conclusion_id": r["finding"],
        "anonymous_id": aid,
        "kind": r["kind"],
        "account_kind": r["account_kind"],
        "state": r["state"],
        "verification_method": r["method"],
        "finding_evidence_state": judged,
        "reason": LABELS[r["kind"]] + "（" + METHODS[r["method"]] + "）",
        "occurred_at": r["occurred"],
        "verified_at": r["verified"],
        "reviewer_ref": r["reviewer"],
        "verified_items": confirmed_count,
        "first_verified_at": first,
        "followup_opt_in": any(
            e["state"] == "live"
            and json.loads(e["body"]).get("anonymous_id") == aid
            and json.loads(e["body"]).get("followup_opt_in")
            for e in ev
        ),
        "evidence": [
            {
                "source_ref": e["ref"],
                "version": e["version"],
                "valid": e["state"] == "live",
                "confirmed": bool(e["confirmed"]) and e["state"] == "live",
            }
            for e in ev
        ],
    }
    if history:
        item["history"] = [
            dict(
                decision=h["decision"],
                reviewer_ref=h["reviewer"],
                at=h["at"],
                source_ref=h["ref"],
                version=h["version"],
            )
            for h in c.sql(
                "SELECT * FROM contribution_history WHERE tenant=:t AND id=:id ORDER BY seq", id=r["id"]
            )
        ]
    return item


FIRST_CONFIRMATION = """SELECT MIN(h.at) FROM contribution_history h JOIN contributions s
 ON s.tenant=h.tenant AND s.id=h.id JOIN records r ON r.tenant=h.tenant AND r.ref=h.ref
 AND r.version=h.version WHERE h.tenant=:t AND s.person={person} AND s.state='confirmed'
 AND h.decision IN ('correct','confirm','direct_confirmation') AND r.state='live'
 AND json_extract(r.body,'$.anonymous_id')=s.person"""


def first_confirmation(c, person):
    return c.sql(FIRST_CONFIRMATION.format(person=":person"), person=person).fetchone()[0]


def propose(c, p):
    cid = ref(p.get("conclusion_id"), "cn")
    kind = enum(p.get("kind"), KINDS)
    r, f = source_of(c, cid, p)
    body = json.loads(r["body"])
    actual = body.get("anonymous_id")
    suggested = anonymous(p.get("contributor_id", actual))
    if suggested and suggested != actual:
        # A nomination alone cannot create a new person or demonstrate an action.
        c.need(
            """SELECT 1 FROM records WHERE tenant=:t AND state='live'
                  AND json_extract(body,'$.anonymous_id')=:aid LIMIT 1""",
            aid=suggested,
        )
    person = suggested or ("unknown_" + r["ref"])
    direct = (
        suggested is not None
        and suggested == actual
        and body.get("contribution_event") == kind
        and f["evidence_state"] == "verified"
    )
    ak = body["account_kind"] if actual == suggested else "unknown"
    existing = c.row(
        """SELECT * FROM contributions WHERE tenant=:t AND finding=:cid AND person=:person
                     AND kind=:kind""",
        cid=cid,
        person=person,
        kind=kind,
    )
    contribution = existing or make(c, cid, person, kind, ak, body["occurred_at"])
    id = contribution["id"]
    previously = c.row(
        "SELECT 1 FROM contribution_evidence WHERE tenant=:t AND id=:id AND ref=:ref AND version=:v",
        id=id,
        ref=r["ref"],
        v=r["version"],
    )
    can_confirm = direct and contribution["state"] not in ("rejected", "superseded")
    add_link(c, id, r, can_confirm)
    if can_confirm and (contribution["state"] != "confirmed" or not previously):
        c.sql(
            """UPDATE contributions SET state='confirmed',method=CASE WHEN method='review' THEN method
                 ELSE 'source_receipt' END,account_kind=:ak,verified=:at WHERE tenant=:t AND id=:id""",
            ak=ak,
            at=c.now,
            id=id,
        )
        event(c, id, "direct_confirmation", r)
    elif not previously:
        event(c, id, "proposed", r)
    return view(c, get_contribution(c, id))


def review(c, p):
    old = get_contribution(c, p.get("contribution_id"))
    check(old["state"] != "superseded", "contribution_replaced", 409)
    dec = enum(p.get("decision"), {"confirm", "reject", "correct"})
    r, f = source_of(c, old["finding"], p.get("evidence"))
    id = old["id"]
    if dec == "reject":
        c.sql(
            """UPDATE contributions SET state='rejected',method='review',verified=:at,reviewer=:reader
                 WHERE tenant=:t AND id=:id""",
            at=c.now,
            reader=c.reader,
            id=id,
        )
    else:
        b = json.loads(r["body"])
        actual = b.get("anonymous_id")
        check(actual and f["evidence_state"] == "verified", "verified_attribution_evidence_required")
        if dec == "confirm":
            check(actual == old["person"], "attribution_mismatch")
        elif actual != old["person"]:
            target = c.row(
                """SELECT * FROM contributions WHERE tenant=:t AND finding=:cid AND kind=:kind
                            AND person=:aid""",
                cid=old["finding"],
                kind=old["kind"],
                aid=actual,
            )
            independent = any(
                e["confirmed"]
                and e["state"] == "live"
                and json.loads(e["body"]).get("anonymous_id") == old["person"]
                for e in evidence(c, id)
            )
            if target or independent:
                target = target or make(
                    c, old["finding"], actual, old["kind"], b["account_kind"], b["occurred_at"]
                )
                event(c, id, "corrected_evidence", r)
                if not independent:
                    c.sql(
                        """UPDATE contributions SET state='superseded',person=:placeholder,method='review',
                             verified=:at,reviewer=:reader WHERE tenant=:t AND id=:id""",
                        placeholder="replaced_" + id,
                        at=c.now,
                        reader=c.reader,
                        id=id,
                    )
                id = target["id"]
            else:
                c.sql("UPDATE contributions SET person=:aid WHERE tenant=:t AND id=:id", aid=actual, id=id)
        add_link(c, id, r, True)
        c.sql(
            """UPDATE contributions SET state='confirmed',method='review',account_kind=:ak,verified=:at,
                 reviewer=:reader WHERE tenant=:t AND id=:id""",
            ak=b["account_kind"],
            at=c.now,
            reader=c.reader,
            id=id,
        )
    event(c, id, dec, r)
    return view(c, get_contribution(c, id), history=True)


def revalidate(c, cid):
    current = latest(c, cid)
    cf = json.loads(current["body"])
    current_refs = {
        (x["ref"], x["version"])
        for x in c.sql(
            "SELECT ref,version FROM evidence WHERE tenant=:t AND id=:id AND revision=:rev",
            id=cid,
            rev=current["revision"],
        )
    }
    for r in c.sql("SELECT * FROM contributions WHERE tenant=:t AND finding=:cid", cid=cid).fetchall():
        ev = evidence(c, r["id"])
        live = [e for e in ev if e["state"] == "live" and (e["ref"], e["version"]) in current_refs]
        scrub = not any(e["state"] == "live" for e in ev)
        if scrub and r["person"].startswith("U-"):
            c.sql(
                "UPDATE contributions SET person=:replacement WHERE tenant=:t AND id=:id",
                replacement="withdrawn_" + r["id"],
                id=r["id"],
            )
        if r["state"] in ("rejected", "superseded", "needs_review"):
            continue
        independent = any(
            e["confirmed"]
            and json.loads(e["body"]).get("contribution_event") == r["kind"]
            and json.loads(e["body"]).get("sample")
            for e in live
        ) and r["kind"] in ("sample", "verification", "method")
        if (
            (cf["evidence_state"] != "verified" and not independent)
            or not live
            or (r["state"] == "confirmed" and not any(e["confirmed"] for e in live))
        ):
            c.sql(
                """UPDATE contributions SET state='needs_review',method='invalidated' WHERE tenant=:t AND id=:id""",
                id=r["id"],
            )
            event(c, r["id"], "evidence_changed")


def list_contributions(c, p):
    size, after = limit(p), integer(p.get("after", 0))
    args = {"after": after, "n": size + 1}
    cond = ["u.seq>:after", "u.state!='superseded'"]
    for name, col in (
        ("anonymous_id", "person"),
        ("kind", "kind"),
        ("state", "state"),
        ("account_kind", "account_kind"),
        ("conclusion_id", "finding"),
        ("contribution_id", "id"),
    ):
        if p.get(name):
            cond.append(f"u.{col}=:{name}")
            args[name] = p[name]
    for name, col, op in (
        ("since", "occurred", ">="),
        ("until", "occurred", "<"),
        ("verified_since", "verified", ">="),
        ("verified_until", "verified", "<"),
    ):
        if p.get(name) is not None:
            cond.append(f"u.{col}{op}:{name}")
            args[name] = timestamp(p[name])
    for name in ("topic", "impact", "adopted"):
        if p.get(name) is not None:
            test = f"json_extract(f.body,'$.{name}')=:{name}"
            if name == "adopted":
                check(type(p[name]) is bool, "invalid_filter")
                test = "(json_extract(f.body,'$.development_state') IN ('linked','fixed','released','effective'))=:adopted"
            cond.append(
                "EXISTS(SELECT 1 FROM findings f WHERE f.tenant=u.tenant AND f.id=u.finding AND f.revision="
                "(SELECT MAX(ff.revision) FROM findings ff WHERE ff.tenant=f.tenant AND ff.id=f.id) AND "
                + test
                + ")"
            )
            args[name] = p[name]
    for name in ("project_ref", "bot_ref", "followup_opt_in"):
        if p.get(name) is not None:
            match = f"json_extract(r.body,'$.{name}')=:{name}"
            if name == "followup_opt_in":
                check(type(p[name]) is bool, "invalid_filter")
                match += " AND json_extract(r.body,'$.anonymous_id')=u.person"
            cond.append("""EXISTS(SELECT 1 FROM contribution_evidence e JOIN records r ON r.tenant=e.tenant
                        AND r.ref=e.ref AND r.version=e.version WHERE e.tenant=u.tenant AND e.id=u.id
                        AND r.state='live' AND """ + match + ")")
            args[name] = p[name]
    if "min_verified_items" in p:
        cond.append("""(SELECT COUNT(DISTINCT s.finding) FROM contributions s WHERE s.tenant=u.tenant
                    AND s.person=u.person AND s.state='confirmed')>=:minimum""")
        args["minimum"] = integer(p["min_verified_items"], 0)
    if "first_verified_since" in p:
        cond.append(
            "u.state='confirmed' AND (" + FIRST_CONFIRMATION.format(person="u.person") + ")>=:first"
        )
        args["first"] = timestamp(p["first_verified_since"])
    rows = c.sql(
        "SELECT u.* FROM contributions u WHERE u.tenant=:t AND "
        + " AND ".join(cond)
        + " ORDER BY u.seq LIMIT :n",
        **args,
    ).fetchall()
    return page(rows, size, lambda r: view(c, r, history=bool(p.get("contribution_id"))), after=after)
