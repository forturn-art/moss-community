"""Public vocabulary. Never serialize arbitrary input text into a review record."""

import hashlib
import json
import math
import re
import unicodedata
import uuid


class ArchiveError(ValueError):
    def __init__(self, status_code, code):
        super().__init__(code)
        self.status_code = status_code
        self.code = code


def check(condition, code="invalid_request", status=400):
    if not condition:
        raise ArchiveError(status, code)


def key(prefix):
    return prefix + "_" + uuid.uuid4().hex


def pack(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def fingerprint(value):
    return hashlib.sha256(pack(value).encode()).hexdigest()


def integer(value, minimum=0, maximum=2**63 - 1):
    check(type(value) is int and minimum <= value <= maximum, "invalid_integer")
    return value


def timestamp(value):
    check(
        type(value) in (int, float) and math.isfinite(value) and 0 <= value <= 253402300799,
        "invalid_timestamp",
    )
    return value


def enum(value, choices):
    check(isinstance(value, str) and value in choices, "unknown_option")
    return value


def ref(value, prefix):
    check(isinstance(value, str) and re.fullmatch(prefix + "_[a-f0-9]{32}", value), "invalid_reference")
    return value


def anonymous(value):
    if value is not None:
        check(isinstance(value, str) and re.fullmatch(r"U-[A-F0-9]{8}", value), "invalid_anonymous_id")
    return value


def limit(p):
    return integer(p.get("limit", 50), 1, 100)


def page(rows, size, convert, cursor="seq", after=0):
    kept = rows[:size]
    return {
        "items": [convert(r) for r in kept],
        "next_cursor": kept[-1][cursor] if kept else after,
        "has_more": len(rows) > size,
    }


CHANNELS = {
    "web",
    "workspace",
    "main",
    "chat",
    "bot",
    "private",
    "group",
    "internal",
    "api",
    "platform",
    "native",
    "background",
    "scheduled",
    "wechat",
    "telegram",
    "feishu",
    "dingtalk",
    "wecom",
    "qq",
    "discord",
    "slack",
    "external",
    "other",
    "unknown",
}
BOT_SOURCES = {"bot_web_private", "bot_web_group", "scheduled_bot"} | {
    "external_bot." + channel
    for channel in ("wechat", "telegram", "feishu", "dingtalk", "wecom", "qq", "discord", "slack")
}
SOURCES = BOT_SOURCES | {
    "main_chat",
    "host_model",
    "capability_run",
    "resource_invoke",
    "task_run",
    "memory_learning",
    "background_task",
    "plugin_continuation",
    "other",
}
SOURCE_GROUPS = {
    "main_chat": ("main_chat",),
    "bot": tuple(sorted(BOT_SOURCES)),
    "other": tuple(sorted(SOURCES - BOT_SOURCES - {"main_chat"})),
}
SCENARIOS = SOURCES | {
    "bot",
    "private",
    "group",
    "model",
    "capability",
    "resource",
    "task",
    "memory",
    "background",
    "scheduled",
    "chat",
    "main",
    "professional",
    "ordinary",
    "external_bot",
    "unknown",
}
STATUSES = {
    "completed",
    "partial",
    "failed",
    "refused",
    "cancelled",
    "timeout",
    "delivery_unknown",
    "needs_input",
    "open",
    "missing_input",
    "purged",
    "other",
}
KINDS = {"report", "sample", "method", "verification"}
ACCOUNT_KINDS = {"human", "test", "robot", "unknown"}
PROCESSING = {"unclaimed", "unreceived", "received", "processed"}
SAFE_FINDINGS = {
    "wrong_result": "计算结果与期望不符",
    "missing_evidence": "答复缺少可核对的依据",
    "delivery_failure": "送达未达预期",
    "repeated_manual_work": "相同步骤需要反复手工完成",
    "workflow_improvement": "存在可复用的工作方法",
    "incorrect_attribution": "贡献归属需要更正",
    "recurrence": "原问题在新版本再次出现",
    "no_issue": "已检查，未发现改进项",
    "other": "有待核实的交互现象",
}
SAFE_ACTIONS = {
    "investigate": "建议核对来源和复现条件",
    "add_regression": "建议加入同条件回归用例",
    "fix_calculation": "建议修正计算并复测",
    "show_evidence": "建议提供可查验的依据",
    "simplify_workflow": "建议简化重复操作",
    "retry_delivery": "建议核对送达回执并补送",
    "monitor": "建议继续观察",
    "none": "当前无需后续动作",
}
TOPICS = set(SAFE_FINDINGS) | {
    "calculation",
    "delivery",
    "evidence",
    "workflow",
    "attribution",
    "quality",
    "usability",
    "performance",
    "reliability",
    "other",
}
IMPACTS = {"low", "medium", "high", "critical"}
BUSINESS_SAMPLES = {
    "citation": ({"verify_source", "compare_sources"}, {"missing", "untraceable", "traceable", "mismatch"}),
    "workflow": (
        {"repeat_steps", "verify_steps"},
        {"manual_repeat", "step_missing", "order_wrong", "complete"},
    ),
    "delivery": ({"send_message", "verify_delivery"}, {"unknown", "delayed", "failed", "delivered"}),
}
TRIGGERS = {"citation_check", "repeated_steps", "delivery_check", "calculation_check", "feedback_review"}
STEPS = {
    "attach_source_link",
    "show_evidence_location",
    "compare_original",
    "preserve_step_order",
    "list_missing_steps",
    "merge_repeated_steps",
    "add_preview_confirmation",
    "record_delivery_receipt",
    "retry_unconfirmed_delivery",
    "expose_delivery_status",
    "recompute_expected",
    "rerun_same_case",
    "observe_trial",
}
METRICS = {"followup_rounds", "manual_steps", "missing_sources", "delivery_failures", "wrong_results"}


def proposal(value):
    check(
        isinstance(value, dict) and set(value) <= {"when", "steps", "metric", "target"}, "invalid_proposal"
    )
    steps = value.get("steps")
    check(isinstance(steps, list) and 1 <= len(steps) <= 5, "invalid_steps")
    clean = {
        "when": enum(value.get("when"), TRIGGERS),
        "steps": [enum(step, STEPS) for step in steps],
        "metric": enum(value.get("metric"), METRICS),
    }
    check(len(set(clean["steps"])) == len(steps), "duplicate_step")
    if "target" in value:
        clean["target"] = integer(value["target"], 0, 1000)
    return clean


def tool_code(value):
    check(
        isinstance(value, str)
        and (
            value in {"web", "codex", "cursor", "dsh", "claude", "gb", "tool"}
            or re.fullmatch(r"T-[A-F0-9]{24}", value)
        ),
        "invalid_tool",
    )
    return value


DIRECT_REFERENCE = re.compile(
    r"[\w.+%-]+@[\w.-]+\.[a-z]{2,}|(?<![a-z0-9])@[a-z][a-z0-9_.-]{2,}|(?:mailto:|tel:|https?://|www\.)"
    r"|(?<![0-9])(?:\+?86[-\s]?)?1[3-9][0-9][- ]?[0-9]{4}[- ]?[0-9]{4}(?![0-9])"
    r"|(?<![0-9])(?:\+?1[- ]?)?\(?[0-9]{3}\)?[- .][0-9]{3}[- .][0-9]{4}(?![0-9])"
    r"|(?<![0-9])0[0-9]{2,3}[- ][0-9]{7,8}(?![0-9])|\+[0-9](?:[\s().-]*[0-9]){7,14}"
    r"|(?<![0-9])[0-9]{11,18}[xX]?(?![0-9])"
    r"|(?<![0-9a-f])[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}(?![0-9a-f])"
    r"|(?<![0-9a-f])[0-9a-f]{32,64}(?![0-9a-f])"
    r"|(?:account(?:[_ -]?id)?|user(?:name|[_ -]?id)?|login|qq|账号(?:编号|标识|ID)?|账户(?:编号|标识|ID)?|"
    r"微信号|手机号|联系电话|邮箱|联系方式)"
    r"\s*[:=]\s*[\w+.-]{2,}|(?<![a-z])(?:acct|account|uid|user)[_-][a-z0-9][a-z0-9_-]{2,}"
    r"|[^\s<>《》〔〕]+\.(?:pdf|docx?|xlsx?|pptx?|csv|png|jpe?g|zip)(?![a-z0-9])",
    re.IGNORECASE,
)


def review_text(value, maximum, *, checked, allow_empty=False):
    check(isinstance(value, str) and len(value) <= maximum, "invalid_review_text")
    text = value.strip()
    check(allow_empty or bool(text), "invalid_review_text")
    check(
        not any(unicodedata.category(ch) in {"Cc", "Cf"} and ch not in "\t\r\n" for ch in text),
        "invalid_review_text",
    )
    if checked:
        # The paired source owns identity mapping. This rejects recognizable direct identifiers in
        # already approved text, rather than guessing which arbitrary words are personal names.
        check(not DIRECT_REFERENCE.search(unicodedata.normalize("NFKC", text)), "identifying_review_text")
    return text


def safe_sample(value):
    if not isinstance(value, dict):
        return None
    if value.get("kind") == "business_case":
        check(set(value) == {"kind", "input", "actual", "expected"}, "invalid_business_case")
        return {
            "kind": "business_case",
            **{
                name: review_text(value[name], 240, checked=True)
                for name in ("input", "actual", "expected")
            },
        }
    if set(value) == {"kind", "input", "actual", "expected"}:
        kind = value["kind"]
        if not isinstance(kind, str) or kind not in BUSINESS_SAMPLES:
            return None
        actions, outcomes = BUSINESS_SAMPLES[kind]
        fields = ("input", "actual", "expected")
        if not all(isinstance(value.get(name), str) for name in fields):
            return None
        if value["input"] in actions and all(value[k] in outcomes for k in ("actual", "expected")):
            return {"kind": kind, **{k: value[k] for k in fields}}
        return None
    if set(value) != {"input", "actual", "expected"} or not all(
        isinstance(v, str) and len(v) <= 32 for v in value.values()
    ):
        return None
    result = {k: v.strip() for k, v in value.items()}
    operand = r"(?:0|[1-9][0-9]?)"
    if not re.fullmatch(operand + r" ?[+×*/÷−-] ?" + operand, result["input"]):
        return None
    if not all(re.fullmatch(r"-?(?:0|[1-9][0-9]{0,3})", result[k]) for k in ("actual", "expected")):
        return None
    return result


def source_projection(item):
    check(isinstance(item, dict))
    sr = ref(item.get("source_ref"), "ia")
    version = integer(item.get("version"), 1)
    if item.get("withdrawn") is True:
        return sr, version, {"withdrawn": True}
    b = {
        "anonymous_id": anonymous(item.get("anonymous_id")),
        "occurred_at": timestamp(item.get("occurred_at")),
        "source": item.get("source") if item.get("source") in SOURCES else "other",
        "scenario": item.get("scenario") if item.get("scenario") in SCENARIOS else "other",
        "channel": item.get("channel") if item.get("channel") in CHANNELS else "other",
        "status": enum(item.get("status", "open"), STATUSES),
        "feedback": enum(item.get("feedback", "none"), {"none", "up", "down"}),
        "account_kind": enum(item.get("account_kind", "unknown"), ACCOUNT_KINDS),
        "followup_opt_in": item.get("followup_opt_in") is True,
    }
    for field, prefix in (
        ("bot_ref", "bot"),
        ("project_ref", "prj"),
        ("case_ref", "case"),
        ("release_ref", "rel"),
        ("return_conclusion_id", "cn"),
    ):
        if item.get(field):
            b[field] = ref(item[field], prefix)
    if item.get("contribution_event"):
        b["contribution_event"] = enum(item["contribution_event"], KINDS)
    if "content_privacy_revision" in item:
        b["content_privacy_revision"] = integer(item["content_privacy_revision"], 1, version)
    sample = safe_sample(item.get("sample"))
    if item.get("sample_withdrawn") is True:
        check(sample is None, "sample_disposition_conflict")
        b["sample_withdrawn"] = True
        if b.get("contribution_event") in {"sample", "verification", "method"}:
            for field in ("contribution_event", "measurement"):
                b.pop(field, None)
    elif sample is not None:
        b["sample"] = sample
    if item.get("measurement") is not None and not b.get("sample_withdrawn"):
        m = item["measurement"]
        check(isinstance(m, dict), "invalid_measurement")
        b["measurement"] = {
            "metric": enum(m.get("metric"), METRICS),
            "value": integer(m.get("value"), 0, 1000000),
        }
    return sr, version, b


def get_record(c, source_ref, version=None):
    ref(source_ref, "ia")
    if version is not None:
        integer(version, 1)
    return c.need(
        """SELECT * FROM records WHERE tenant=:t AND ref=:ref AND (:v IS NULL OR version=:v)
                     ORDER BY version DESC LIMIT 1""",
        ref=source_ref,
        v=version,
    )


def public_record(r, include_sample=False):
    item = {"source_ref": r["ref"], "version": r["version"], "state": r["state"]}
    if "station_ref" in r.keys() and r["station_ref"]:
        item.update(station_ref=r["station_ref"],station_label="AAP "+str(r["station_position"]))
    if r["state"] == "live":
        item.update(json.loads(r["body"]))
        item.pop("content_privacy_revision", None)
        if not include_sample:
            item.pop("sample", None)
    return item


def validate_filters(filters):
    check(isinstance(filters, dict), "invalid_filters")
    validators = dict(
        station_ref=station_reference,
        anonymous_id=anonymous,
        source=lambda v: enum(v, SOURCES),
        source_group=lambda v: enum(v, SOURCE_GROUPS),
        channel=lambda v: enum(v, CHANNELS),
        scenario=lambda v: enum(v, SCENARIOS),
        project_ref=lambda v: ref(v, "prj"),
        bot_ref=lambda v: ref(v, "bot"),
        feedback=lambda v: enum(v, {"none", "up", "down"}),
        status=lambda v: enum(v, STATUSES),
        processing_status=lambda v: enum(v, PROCESSING),
        since=timestamp,
        until=timestamp,
        account_kind=lambda v: enum(v, ACCOUNT_KINDS),
    )
    check(set(filters) <= set(validators), "unknown_filter")
    clean = {k: validators[k](v) for k, v in filters.items() if v is not None}
    check(clean.get("since", 0) <= clean.get("until", 253402300799), "invalid_period")
    return clean


def station_reference(value):
    check(isinstance(value,str) and re.fullmatch(r"F-[0-9A-F]{24}",value),"invalid_station_ref")
    return value


def filter_sql(filters):
    parts, args = [], {}
    for name, value in validate_filters(filters).items():
        if name == "station_ref":
            parts.append("site=(SELECT site FROM station_sites WHERE tenant=:t AND ref=:station_ref)")
        elif name == "source_group":
            parts.append("json_extract(body,'$.source') IN (SELECT value FROM json_each(:source_group))")
            value = pack(SOURCE_GROUPS[value])
        elif name == "processing_status":
            parts.append("processing_status=:processing_status")
        elif name in ("since", "until"):
            op = ">=" if name == "since" else "<"
            parts.append(f"json_extract(body,'$.occurred_at') {op} :{name}")
        else:
            parts.append(f"json_extract(body,'$.{name}')=:{name}")
        args[name] = value
    return (" AND " + " AND ".join(parts) if parts else ""), args


CURRENT = """
 SELECT r.*, ss.ref AS station_ref,ss.position AS station_position, COALESCE((SELECT i.state FROM batch_items i JOIN batches b
  ON b.tenant=i.tenant AND b.id=i.batch WHERE i.tenant=r.tenant AND i.ref=r.ref
  AND i.version=r.version ORDER BY b.seq DESC LIMIT 1),'unclaimed') AS processing_status
 FROM records r LEFT JOIN station_sites ss ON ss.tenant=r.tenant AND ss.site=r.site
 WHERE r.tenant=:t AND r.state='live'
 AND NOT EXISTS (SELECT 1 FROM records n WHERE n.tenant=r.tenant AND n.ref=r.ref AND n.version>r.version)
"""


def current_rows(c, filters, after, size):
    f, args = filter_sql(filters)
    return c.sql(
        "SELECT * FROM (" + CURRENT + ") WHERE seq>:after " + f + " ORDER BY seq LIMIT :cap",
        **args,
        after=after,
        cap=size,
    ).fetchall()


def list_records(c, p):
    after = integer(p.get("after", 0))
    size = limit(p)
    rows = current_rows(c, p.get("filters", {}), after, size + 1)
    return page(
        rows, size, lambda r: dict(public_record(r), processing_status=r["processing_status"]), after=after
    )


def detail(c, p):
    row = get_record(c, p.get("source_ref"), p.get("version"))
    site = c.row("SELECT ref,position FROM station_sites WHERE tenant=:t AND site=:site",site=row["site"])
    result = public_record(row, include_sample=p.get("include_sample") is True)
    if site: result.update(station_ref=site["ref"],station_label="AAP "+str(site["position"]))
    return result


def apply_profile(c, body):
    aid = body.get("anonymous_id")
    if not aid:
        return
    # Scope membership is versioned; permission to recontact and account classification are current.
    c.sql(
        """UPDATE records SET body=json_set(body,'$.account_kind',:kind,'$.followup_opt_in',json(:opt))
             WHERE tenant=:t AND state='live' AND json_extract(body,'$.anonymous_id')=:aid
             AND (json_extract(body,'$.account_kind')!=:kind OR json_extract(body,'$.followup_opt_in')!=:enabled)""",
        aid=aid,
        kind=body["account_kind"],
        enabled=body["followup_opt_in"],
        opt=pack(body["followup_opt_in"]),
    )
    c.sql(
        """UPDATE contributions SET account_kind=:kind WHERE tenant=:t AND person=:aid AND account_kind!=:kind""",
        aid=aid,
        kind=body["account_kind"],
    )


def ingest(c, p):
    from .findings import check_recurrence, invalidate_corrected_detail
    from .batches import receipt
    from .maintenance import invalidate_sources

    items = p.get("items")
    check(isinstance(items, list) and 0 < len(items) <= 100, "invalid_items")
    applied = 0
    results = []
    for item in items:
        sr, v, body = source_projection(item)
        digest = fingerprint(body)
        last = c.row(
            "SELECT * FROM records WHERE tenant=:t AND ref=:ref ORDER BY version DESC LIMIT 1", ref=sr
        )
        if last:
            check(last["site"] == c.principal, "not_found", 404)
            if v <= last["version"]:
                prior = c.row(
                    "SELECT * FROM records WHERE tenant=:t AND ref=:ref AND version=:v", ref=sr, v=v
                )
                if prior and prior["state"] in ("live", "echo"):
                    check(prior["digest"] == digest, "source_version_conflict", 409)
                results.append({"source_ref": sr, "version": v, "accepted": False})
                continue
        hard = bool(body.get("withdrawn") or body.get("status") == "purged")
        if hard:
            c.sql("INSERT OR IGNORE INTO retired_sources VALUES(:t,:ref)", ref=sr)
        old_withdrawn = last is not None and last["state"] == "withdrawn"
        correction = body.get("sample_withdrawn") and not c.row(
            "SELECT 1 FROM retired_sources WHERE tenant=:t AND ref=:ref", ref=sr
        )
        withdrawn = hard or (old_withdrawn and not correction)
        state = "withdrawn" if withdrawn else ("echo" if "return_conclusion_id" in body else "live")
        if last is not None and last["state"] == "purged" and not hard:
            state = "purged"
        stored = body if state == "live" else {}
        if state == "echo":
            # Source results return through their own receipt. An echo is never evidence.
            stored = {"return_conclusion_id": body["return_conclusion_id"]}
        c.sql(
            """INSERT INTO records(tenant,site,ref,version,state,body,digest,at)
                 VALUES(:t,:site,:ref,:v,:state,:body,:digest,:at)""",
            site=c.principal,
            ref=sr,
            v=v,
            state=state,
            body=pack(stored),
            digest=digest,
            at=c.now,
        )
        if state == "withdrawn":
            invalidate_sources(c, sr, "withdrawn")
        elif state == "live":
            apply_profile(c, body)
            if "content_privacy_revision" in body:
                # The source repeats the last privacy revision on later changes. A feedback
                # update can therefore advance the watermark even when intermediate versions coalesced.
                c.sql(
                    "DELETE FROM content_versions WHERE tenant=:t AND ref=:ref AND version<:floor",
                    ref=sr,
                    floor=body["content_privacy_revision"],
                )
            c.sql(
                "DELETE FROM content_versions WHERE tenant=:t AND ref=:ref AND version<:v AND ready!=1",
                ref=sr,
                v=v,
            )
            prior_sample = json.loads(last["body"]).get("sample") if last else None
            if body.get("sample_withdrawn"):
                from .findings import withdraw_sample

                withdraw_sample(c, sr, v)
            elif prior_sample and (
                not stored.get("sample")
                or (prior_sample.get("kind") == "business_case" and prior_sample != stored["sample"])
            ):
                c.sql(
                    """UPDATE records SET body=json_remove(body,'$.sample') WHERE tenant=:t AND ref=:ref
                         AND version<:v AND json_type(body,'$.sample') IS NOT NULL
                         AND (:removed OR json_extract(body,'$.sample.kind')='business_case')""",
                    ref=sr,
                    v=v,
                    removed=not stored.get("sample"),
                )
                invalidate_corrected_detail(c, sr, v)
            check_recurrence(c, sr, v, body)
        elif state == "echo":
            cid = body["return_conclusion_id"]
            if c.row(
                "SELECT 1 FROM deliveries WHERE tenant=:t AND site=:site AND finding=:cid LIMIT 1",
                site=c.principal,
                cid=cid,
            ):
                receipt(c, "returned_summary", sr=sr, version=v, conclusion=cid)
        applied += 1
        results.append({"source_ref": sr, "version": v, "accepted": True})
    return {"accepted": applied, "items": results}
