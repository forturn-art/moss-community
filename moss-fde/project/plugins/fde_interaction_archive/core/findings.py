import json
import re
from decimal import Decimal, InvalidOperation

from . import detail_review
from .batches import receipt
from .projection import (
    IMPACTS,
    SAFE_ACTIONS,
    SAFE_FINDINGS,
    TOPICS,
    check,
    enum,
    get_record,
    integer,
    key,
    limit,
    pack,
    page,
    proposal,
    ref,
    review_text,
    timestamp,
)

LATEST = """SELECT f.* FROM findings f WHERE f.tenant=:t AND NOT EXISTS
 (SELECT 1 FROM findings n WHERE n.tenant=f.tenant AND n.id=f.id AND n.revision>f.revision)"""


def latest(c, cid):
    return c.need(
        "SELECT * FROM findings WHERE tenant=:t AND id=:id ORDER BY revision DESC LIMIT 1",
        id=ref(cid, "cn"),
    )


def linked(c, cid, rev):
    return c.sql(
        """SELECT e.ref,e.version,r.site,r.body,r.state FROM evidence e JOIN records r
                   ON r.tenant=e.tenant AND r.ref=e.ref AND r.version=e.version
                   WHERE e.tenant=:t AND e.id=:id AND e.revision=:rev ORDER BY e.rowid""",
        id=cid,
        rev=rev,
    ).fetchall()


def task_ref(value):
    check(isinstance(value, str) and re.fullmatch(r"TASK-[0-9]{6,12}", value), "invalid_task_ref")
    return value


def sample_result(body):
    sample = body.get("sample")
    if not sample or sample.get("kind") == "business_case":
        return None
    if "kind" in sample:
        return "passed" if sample["actual"] == sample["expected"] else "failed"
    try:
        equal = Decimal(sample["actual"]) == Decimal(sample["expected"])
    except InvalidOperation:
        return None
    return "passed" if equal else "failed"


def supports_finding(finding, records):
    samples = [json.loads(r["body"]) for r in records if r["state"] == "live"]
    kinds = {
        "wrong_result": None,
        "missing_evidence": "citation",
        "delivery_failure": "delivery",
        "repeated_manual_work": "workflow",
    }
    if finding in kinds:
        if any(
            b.get("sample", {}).get("kind") == kinds[finding] and sample_result(b) == "failed"
            for b in samples
        ):
            return True
        return finding == "delivery_failure" and any(
            b["status"] in ("refused", "failed", "timeout") for b in samples
        )
    if finding in ("workflow_improvement", "recurrence", "no_issue"):
        return any(sample_result(b) == ("failed" if finding == "recurrence" else "passed") for b in samples)
    return False


def business_case_retested(evidence, case):
    if not case:
        return False
    reported = set()
    retested = set()
    for source in evidence:
        sample = source.get("sample", {})
        if source.get("case_ref") != case or sample.get("kind") != "business_case":
            continue
        condition = (sample["input"], sample["expected"])
        if source.get("contribution_event") == "sample":
            reported.add(condition)
        if source.get("contribution_event") == "verification" and source.get("release_ref"):
            retested.add(condition)
    return bool(reported & retested)


def read_checks(pairs, sources, case):
    check(isinstance(pairs, list) and len(pairs) <= 40, "invalid_checks")
    checks = []
    phases = set()
    for p in pairs:
        check(isinstance(p, dict), "invalid_check")
        sr, v = ref(p.get("source_ref"), "ia"), integer(p.get("version"), 1)
        check((sr, v) in sources, "unlinked_check")
        check(case and ref(p.get("case_ref"), "case") == case, "inconsistent_case")
        phase = enum(p.get("phase"), {"before", "after", "trial", "recurrence"})
        criterion = enum(
            p.get("criterion"),
            {"expected_value", "delivery_receipt", "source_citation", "steps_to_complete", "business_case"},
        )
        result = enum(p.get("result"), {"failed", "passed", "observed", "unknown"})
        b = json.loads(sources[sr, v]["body"])
        if b.get("case_ref"):
            check(b["case_ref"] == case, "case_source_mismatch")
        kind = b.get("sample", {}).get("kind")
        criterion_kind = {
            "source_citation": "citation",
            "steps_to_complete": "workflow",
            "expected_value": None,
            "delivery_receipt": "delivery",
            "business_case": "business_case",
        }[criterion]
        if criterion == "business_case":
            check(kind == "business_case" and b.get("case_ref") == case, "business_case_evidence_required")
            if result in ("failed", "passed"):
                sample = b["sample"]
                check(
                    b.get("contribution_event") in ("sample", "verification")
                    and (sample["actual"] == sample["expected"]) == (result == "passed"),
                    "check_not_supported",
                )
        elif result in ("failed", "passed") and (criterion != "delivery_receipt" or kind == "delivery"):
            check(kind == criterion_kind and sample_result(b) == result, "check_not_supported")
        if criterion == "delivery_receipt" and kind != "delivery" and result in ("failed", "passed"):
            expected = (
                "passed"
                if b.get("status") == "completed"
                else "failed" if b.get("status") in ("failed", "refused", "timeout", "cancelled") else None
            )
            check(expected == result, "check_not_supported")
        item = {
            "phase": phase,
            "case_ref": case,
            "source_ref": sr,
            "version": v,
            "result": result,
            "criterion": criterion,
        }
        if "value" in p:
            measured = b.get("measurement")
            check(
                measured and integer(p["value"], 0, 1000000) == measured["value"],
                "measurement_not_recorded",
            )
            item.update(measured)
        if result == "observed":
            check(b.get("measurement") or b.get("sample"), "observation_not_recorded")
        check((phase, sr, v, criterion) not in phases, "duplicate_check")
        phases.add((phase, sr, v, criterion))
        checks.append(item)
    return checks


def development_evidence(body, records):
    dev = body["development_state"]
    if dev in ("linked", "fixed", "released", "effective"):
        check(body.get("task_ref"), "task_evidence_required")
    if dev in ("fixed", "released", "effective"):
        checks = body["checks"]
        check(
            any(json.loads(r["body"]).get("case_ref") == body.get("case_ref") for r in records.values()),
            "case_evidence_required",
        )

        def conditions(r):
            sample = json.loads(records[r["source_ref"]]["body"]).get("sample", {})
            return (
                r["case_ref"],
                r["criterion"],
                sample.get("kind"),
                sample.get("input"),
                sample.get("expected"),
            )

        before = {conditions(r) for r in checks if r["phase"] == "before" and r["result"] == "failed"}
        after = {conditions(r) for r in checks if r["phase"] == "after" and r["result"] == "passed"}
        check(before & after, "comparable_checks_required")
        if dev in ("released", "effective"):
            check(
                body.get("release_ref")
                and any(
                    json.loads(r["body"]).get("release_ref") == body["release_ref"]
                    for r in records.values()
                ),
                "release_evidence_required",
            )
        if dev == "effective":
            plan = body.get("proposal", {})
            post_refs = {r["source_ref"] for r in checks if r["phase"] in ("before", "after")}
            trials = [
                r
                for r in checks
                if r["phase"] == "trial"
                and r["source_ref"] not in post_refs
                and conditions(r) in before & after
            ]
            observed = any(
                r["result"] == "observed"
                and r.get("metric")
                and r.get("metric") == plan.get("metric")
                and "target" in plan
                and r["value"] <= plan["target"]
                for r in trials
            )
            check(observed or any(r["result"] == "passed" for r in trials), "trial_observation_required")


def summary(finding, action):
    return SAFE_FINDINGS[finding] + "。" + SAFE_ACTIONS[action] + "。"


def decision(body):
    if body.get("reopened") and body["evidence_state"] not in ("withdrawn", "needs_review"):
        return "reopened"
    return body["evidence_state"]


def write_revision(c, cid, previous, body, sources, reason, draft=""):
    """A new revision, its sources, all addressed deliveries and the write receipt commit together."""
    version = previous["revision"] + 1 if previous else 1
    prior = {r["ref"]: r for r in linked(c, cid, version - 1)} if previous else {}
    c.sql(
        "INSERT INTO findings(tenant,id,revision,body,at) VALUES(:t,:id,:rev,:body,:at)",
        id=cid,
        rev=version,
        body=pack(body),
        at=c.now,
    )
    current = {r["ref"]: r for r in sources}
    if previous:
        detail_review.discard(c, cid)
    for r in current.values():
        c.sql(
            "INSERT INTO evidence VALUES(:t,:id,:rev,:ref,:v)",
            id=cid,
            rev=version,
            ref=r["ref"],
            v=r["version"],
        )
    for sr, r in {**prior, **current}.items():
        state = decision(body) if sr in current and r["state"] == "live" else "withdrawn"
        c.sql(
            """INSERT INTO deliveries(tenant,site,id,finding,revision,ref,version,status,state,at)
                 VALUES(:t,:site,:id,:finding,:rev,:ref,:v,:status,'pending',:at)""",
            site=r["site"],
            id=key("dx"),
            finding=cid,
            rev=version,
            ref=sr,
            v=r["version"],
            status=state,
            at=c.now,
        )
    receipt(c, "conclusion_saved", conclusion=cid, outcome=reason)
    detail_review.stage(c, cid, version, draft)
    if previous:
        from .contributions import revalidate

        revalidate(c, cid)
    return c.need(
        "SELECT * FROM findings WHERE tenant=:t AND id=:id AND revision=:rev", id=cid, rev=version
    )


def save(c, p):
    draft = review_text(p.get("detail_draft", ""), 600, checked=False, allow_empty=True)
    cid = p.get("conclusion_id")
    previous = latest(c, cid) if cid else None
    cid = cid or key("cn")
    if previous:
        check(integer(p.get("expected_revision"), 1) == previous["revision"], "revision_conflict", 409)
    old = json.loads(previous["body"]) if previous else {}
    batch = None
    if "batch_id" in p or "generation" in p:
        batch = c.need("SELECT * FROM batches WHERE tenant=:t AND id=:id", id=ref(p.get("batch_id"), "ba"))
        generation = integer(p.get("generation"), 1)
        check(batch["owner"] == c.principal and generation == batch["generation"], "stale_batch_claim", 409)
    if p.get("evidence_state") == "withdrawn":
        check(previous, "existing_conclusion_required")
        links = linked(c, cid, previous["revision"])
        body = dict(old, evidence_state="withdrawn", reopened=False, reason="withdrawn", owner_ref=c.reader)
        row = write_revision(c, cid, previous, body, links, "withdrawn")
        return finding_view(c, row)
    supplied = p.get("sources")
    if supplied is None and previous:
        supplied = [
            {"source_ref": r["ref"], "version": r["version"]} for r in linked(c, cid, previous["revision"])
        ]
    check(isinstance(supplied, list) and 0 < len(supplied) <= 100, "sources_required")
    records = {}
    for x in supplied:
        check(isinstance(x, dict), "invalid_source")
        sr, v = ref(x.get("source_ref"), "ia"), integer(x.get("version"), 1)
        r = get_record(c, sr, v)
        check(r["state"] == "live", "source_unavailable", 410)
        check(sr not in records, "duplicate_source")
        records[sr] = r
    if batch:
        matching = c.sql(
            """SELECT ref,version,state FROM batch_items WHERE tenant=:t AND batch=:id""", id=batch["id"]
        ).fetchall()
        check(
            any(
                i["ref"] in records
                and records[i["ref"]]["version"] == i["version"]
                and i["state"] in ("received", "processed")
                for i in matching
            ),
            "received_source_required",
            409,
        )
    body = dict(old)
    vocab = {
        "finding": (SAFE_FINDINGS, None),
        "action": (SAFE_ACTIONS, "investigate"),
        "topic": (TOPICS, "other"),
        "evidence_state": ({"pending", "verified", "needs_review", "withdrawn"}, "pending"),
        "development_state": ({"proposed", "linked", "fixed", "released", "effective"}, "proposed"),
        "impact": (IMPACTS, "medium"),
    }
    for name, (choices, default) in vocab.items():
        wire = "suggested_action" if name == "action" else name
        body[name] = enum(p.get(wire, old.get(name, default)), choices)
    if "proposal" in p:
        body["proposal"] = proposal(p["proposal"])
    for name, fn in (
        ("case_ref", lambda v: ref(v, "case")),
        ("task_ref", task_ref),
        ("release_ref", lambda v: ref(v, "rel")),
    ):
        if name in p:
            if p[name] is None:
                body.pop(name, None)
            else:
                body[name] = fn(p[name])
    by_version = {(sr, r["version"]): r for sr, r in records.items()}
    body["checks"] = read_checks(p.get("checks", old.get("checks", [])), by_version, body.get("case_ref"))
    if body["evidence_state"] == "verified":
        evidence = [json.loads(r["body"]) for r in records.values()]
        has_open_case = any(s.get("sample", {}).get("kind") == "business_case" for s in evidence)
        matched = business_case_retested(evidence, body.get("case_ref")) if has_open_case else False
        check(
            supports_finding(body["finding"], records.values())
            or matched
            or ("review" in c.privileges and not has_open_case),
            "verification_evidence_required",
        )
    development_evidence(body, records)
    if body["finding"] == "recurrence":
        check(
            previous
            and old.get("case_ref") == body.get("case_ref")
            and body.get("case_ref")
            and old["development_state"] in ("fixed", "released", "effective"),
            "prior_case_required",
        )
        body["reopened"] = True
    body["reason"] = "correction" if previous else "created"
    body["owner_ref"] = c.reader
    row = write_revision(c, cid, previous, body, list(records.values()), body["reason"], draft=draft)
    return finding_view(c, row, details=False)


def invalidate_corrected_detail(c, sr, version):
    for old in detail_review.impacted(c, sr, version):
        links = linked(c, old["id"], old["revision"])
        body = dict(
            json.loads(old["body"]), reason="source_sample_corrected", evidence_state="needs_review"
        )
        write_revision(c, old["id"], old, body, links, body["reason"])


def withdraw_sample(c, sr, version):
    # Find only findings linked to a copy of the withdrawn material, before scrubbing the
    # historical projection. Other records and independent anonymous conversation text stay live.
    impacted = c.sql(
        "SELECT f.* FROM (" + LATEST + """) f WHERE EXISTS (
        SELECT 1 FROM evidence e JOIN records r ON r.tenant=e.tenant AND r.ref=e.ref AND r.version=e.version
        WHERE e.tenant=:t AND e.id=f.id AND e.revision=f.revision AND e.ref=:ref AND e.version<:v AND
        (json_type(r.body,'$.sample') IS NOT NULL OR
        json_extract(r.body,'$.contribution_event') IN ('sample','verification','method')))""",
        ref=sr,
        v=version,
    ).fetchall()
    c.sql(
        """UPDATE records SET body=json_remove(body,'$.sample','$.contribution_event','$.measurement')
             WHERE tenant=:t AND ref=:ref AND version<:v AND
             json_extract(body,'$.contribution_event') IN ('sample','verification','method')""",
        ref=sr,
        v=version,
    )
    c.sql(
        """UPDATE records SET body=json_remove(body,'$.sample') WHERE tenant=:t AND ref=:ref
             AND version<:v AND json_type(body,'$.sample') IS NOT NULL""",
        ref=sr,
        v=version,
    )
    c.sql(
        """UPDATE contribution_evidence SET confirmed=0 WHERE tenant=:t AND ref=:ref AND version<:v AND
             EXISTS(SELECT 1 FROM contributions u WHERE u.tenant=:t AND u.id=contribution_evidence.id
             AND u.kind IN ('sample','verification','method'))""",
        ref=sr,
        v=version,
    )
    for old in impacted:
        links = linked(c, old["id"], old["revision"])
        body = json.loads(old["body"])
        if body["evidence_state"] != "withdrawn" and not supports_finding(body["finding"], links):
            body["evidence_state"] = "needs_review"
        body["reason"] = "source_sample_withdrawn"
        write_revision(c, old["id"], old, body, links, body["reason"])


def followup_for(c, cid):
    row = c.row(
        "SELECT body FROM followups WHERE tenant=:t AND finding=:id ORDER BY seq DESC LIMIT 1", id=cid
    )
    return json.loads(row["body"]) if row else None


def finding_view(c, row, details=False, source_ref=None):
    b = json.loads(row["body"])
    links = linked(c, row["id"], row["revision"])
    by_source = detail_review.approved(c, row["id"], row["revision"])
    if source_ref is not None:
        check(any(r["ref"] == source_ref for r in links), "not_found", 404)
        visible = by_source.get(source_ref, "")
    else:
        texts = {by_source.get(r["ref"], "") for r in links if r["state"] == "live"}
        visible = next(iter(texts)) if len(texts) == 1 else ""
    users = set()
    for r in links:
        if r["state"] == "live":
            aid = json.loads(r["body"]).get("anonymous_id")
            if aid:
                users.add(aid)
    result = dict(
        b,
        conclusion_id=row["id"],
        revision=row["revision"],
        updated_at=row["at"],
        summary=summary(b["finding"], b["action"]),
        review_detail=visible,
        suggested_action=b["action"],
        status=decision(b),
        independent_events=sum(r["state"] == "live" for r in links),
        user_count=len(users),
        sources=[
            {"source_ref": r["ref"], "version": r["version"], "valid": r["state"] == "live"} for r in links
        ],
        followup=followup_for(c, row["id"]),
    )
    if details:
        for source in result["sources"]:
            source["review_detail"] = by_source.get(source["source_ref"], "")
        result["revisions"] = [
            {
                "revision": r["revision"],
                "at": r["at"],
                "reason": json.loads(r["body"])["reason"],
                "evidence_state": json.loads(r["body"])["evidence_state"],
                "finding": json.loads(r["body"])["finding"],
                "action": json.loads(r["body"])["action"],
            }
            for r in c.sql(
                "SELECT * FROM findings WHERE tenant=:t AND id=:id ORDER BY revision", id=row["id"]
            )
        ]
        result["deliveries"] = [
            delivery_view(c, r, include_example=False)
            for r in c.sql(
                """SELECT * FROM deliveries WHERE tenant=:t
                              AND finding=:id AND revision=:rev ORDER BY seq""",
                id=row["id"],
                rev=row["revision"],
            )
        ]
    return result


def get(c, p):
    current = latest(c, p.get("conclusion_id"))
    r = current
    if p.get("revision") is not None:
        r = c.need(
            "SELECT * FROM findings WHERE tenant=:t AND id=:id AND revision=:rev",
            id=current["id"],
            rev=integer(p["revision"], 1),
        )
    return dict(
        finding_view(c, r, details=True, source_ref=p.get("source_ref")),
        current_revision=current["revision"],
    )


def summary_view(c, row, source_ref=None):
    result = finding_view(c, row, source_ref=source_ref)
    result["source_count"] = len(result.pop("sources"))
    checks = result.pop("checks")
    result["check_count"] = len(checks)
    result["trial_observed"] = any(
        r["phase"] == "trial" and r["result"] in ("passed", "failed", "observed") for r in checks
    )
    return result


def list_findings(c, p):
    size, after = limit(p), integer(p.get("after", 0))
    cond = ["seq>:after"]
    args = {"n": size + 1, "after": after}
    for field in ("conclusion_id", "topic", "source_ref", "batch_id"):
        if not p.get(field):
            continue
        args[field] = p[field]
        cond.append(
            {
                "conclusion_id": "id=:conclusion_id",
                "topic": "json_extract(body,'$.topic')=:topic",
                "source_ref": """EXISTS(SELECT 1 FROM evidence e WHERE e.tenant=:t AND e.id=x.id AND
                                   e.revision=x.revision AND e.ref=:source_ref)""",
                "batch_id": """EXISTS(SELECT 1 FROM evidence e JOIN batch_items i ON i.tenant=e.tenant AND
                                  i.ref=e.ref AND i.version=e.version WHERE e.tenant=:t AND e.id=x.id AND
                                  e.revision=x.revision AND i.batch=:batch_id)""",
            }[field]
        )
    for field, symbol in (("since", ">="), ("until", "<")):
        if p.get(field) is not None:
            cond.append(f"at{symbol}:{field}")
            args[field] = timestamp(p[field])
    rows = c.sql(
        "SELECT * FROM (" + LATEST + ") x WHERE " + " AND ".join(cond) + " ORDER BY seq LIMIT :n", **args
    ).fetchall()
    return page(rows, size, lambda r: summary_view(c, r, p.get("source_ref")), after=after)


def delivery_view(c, r, include_example=True):
    b = json.loads(
        c.need(
            "SELECT body FROM findings WHERE tenant=:t AND id=:id AND revision=:v",
            id=r["finding"],
            v=r["revision"],
        )["body"]
    )
    finding, action = (b["finding"], b["action"]) if r["status"] != "withdrawn" else ("other", "none")
    item = {
        "dispatch_id": r["id"],
        "source_ref": r["ref"],
        "version": r["version"],
        "conclusion_id": r["finding"],
        "revision": r["revision"],
        "status": r["status"],
        "finding": finding,
        "action": action,
        "summary": summary(finding, action),
        "updated_at": r["at"],
        "delivery_state": r["state"],
        "attempts": r["attempts"],
        "received_at": r["received"],
        "viewed_at": r["viewed"],
    }
    if r["status"] != "withdrawn":
        if b.get("proposal"):
            item["proposal"] = b["proposal"]
        source = get_record(c, r["ref"], r["version"]) if include_example else None
        if source and source["state"] == "live":
            own_example = json.loads(source["body"]).get("sample")
            if own_example:
                item["example"] = own_example
    return item


def outbox(c, p):
    after, size = integer(p.get("after", 0)), limit(p)
    extra = (
        ""
        if p.get("include_done") is True
        else """AND d.state IN ('pending','failed') AND NOT EXISTS(
           SELECT 1 FROM deliveries n WHERE n.tenant=d.tenant AND n.site=d.site AND n.ref=d.ref
           AND n.finding=d.finding AND n.revision>d.revision)"""
    )
    rows = c.sql(
        """SELECT * FROM deliveries d WHERE d.tenant=:t AND site=:site AND seq>:after
               AND (:ref IS NULL OR ref=:ref) AND (:cid IS NULL OR finding=:cid) """
        + extra
        + " ORDER BY seq LIMIT :n",
        site=c.principal,
        after=after,
        ref=p.get("source_ref"),
        cid=p.get("conclusion_id"),
        n=size + 1,
    ).fetchall()

    def for_paired_site(row):
        item = delivery_view(c, row)
        pending = detail_review.pending_text(c, row)
        if pending:
            item["detail_draft"] = pending
        return item

    return page(rows, size, for_paired_site, after=after)


def outbox_ack(c, p):
    did = ref(p.get("dispatch_id"), "dx")
    r = c.need(
        "SELECT * FROM deliveries WHERE tenant=:t AND site=:site AND id=:id", site=c.principal, id=did
    )
    state = enum(p.get("status"), {"failed", "received", "viewed", "stale"})
    current = r["state"]
    if state != current and not (current == "viewed" and state == "received"):
        allowed = {
            "pending": {"failed", "received", "stale"},
            "failed": {"received", "stale"},
            "received": {"viewed"},
            "viewed": set(),
            "stale": set(),
        }
        check(state in allowed[current], "invalid_delivery_transition", 409)
        if state == "stale":
            newer = c.row(
                """SELECT 1 FROM deliveries WHERE tenant=:t AND site=:site AND ref=:ref
                          AND finding=:cid AND revision>:v LIMIT 1""",
                site=c.principal,
                ref=r["ref"],
                cid=r["finding"],
                v=r["revision"],
            )
            check(newer, "no_newer_delivery", 409)
        c.sql(
            """UPDATE deliveries SET state=:state,attempts=attempts+1,
                 received=CASE WHEN :state='received' AND received IS NULL THEN :at ELSE received END,
                 viewed=CASE WHEN :state='viewed' THEN :at ELSE viewed END WHERE tenant=:t AND id=:id""",
            state=state,
            at=c.now,
            id=did,
        )
    elif current == "failed" and state == "failed":
        c.sql("UPDATE deliveries SET attempts=attempts+1 WHERE tenant=:t AND id=:id", id=did)
    detail_review.confirm(c, r, state, p)
    return delivery_view(c, c.need("SELECT * FROM deliveries WHERE tenant=:t AND id=:id", id=did))


def check_recurrence(c, sr, v, b):
    if not (
        b.get("case_ref")
        and b.get("release_ref")
        and (b.get("feedback") == "down" or b.get("contribution_event") in ("sample", "verification"))
        and (sample_result(b) == "failed" or b["status"] in ("failed", "refused", "timeout"))
    ):
        return
    candidates = c.sql(
        "SELECT * FROM (" + LATEST + ") WHERE json_extract(body,'$.case_ref')=:case", case=b["case_ref"]
    ).fetchall()
    for previous in candidates:
        old = json.loads(previous["body"])
        if (
            old["development_state"] not in ("fixed", "released", "effective")
            or old.get("evidence_state") == "withdrawn"
        ):
            continue
        if b["occurred_at"] < previous["at"] and b.get("release_ref") != old.get("release_ref"):
            continue
        links = linked(c, previous["id"], previous["revision"])
        matching = next((r for r in links if r["ref"] == sr), None)
        if matching:
            before = json.loads(matching["body"])
            if all(
                before.get(k) == b.get(k)
                for k in ("case_ref", "release_ref", "sample", "feedback", "status")
            ):
                continue
        evidence = [r for r in links if r["ref"] != sr] + [get_record(c, sr, v)]
        body = dict(old, reopened=True, reason="recurrence")
        kind = b.get("sample", {}).get("kind")
        criterion = {
            "citation": "source_citation",
            "workflow": "steps_to_complete",
            "delivery": "delivery_receipt",
        }.get(kind, "expected_value" if sample_result(b) == "failed" else "delivery_receipt")
        body["checks"] = old["checks"] + [
            {
                "phase": "recurrence",
                "case_ref": b["case_ref"],
                "criterion": criterion,
                "source_ref": sr,
                "version": v,
                "result": "failed",
            }
        ]
        write_revision(c, previous["id"], previous, body, evidence, "recurrence")
