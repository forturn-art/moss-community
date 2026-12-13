"""Source-owned disclosure, revocation and review receipts for interaction archives."""
import hashlib
import json
import math
import re
import secrets
import time
import unicodedata

from .interaction_archive_content import install_content_schema, mask_document, project_content
from .interaction_archive_history import backfill, install_history
from .interaction_archive_privacy_revision import install_privacy_revisions, read_consistent, refresh_privacy


CHANNELS = frozenset(("web", "api", "workspace", "wechat", "telegram", "feishu", "dingtalk",
                      "wecom", "qq", "discord", "slack", "background", "internal"))
SOURCES = frozenset(("main_chat", "bot_web_private", "bot_web_group", "host_model",
                     "capability_run", "resource_invoke", "task_run", "memory_learning",
                     "background_task", "scheduled_bot", "plugin_continuation")) | {
    "external_bot." + channel for channel in ("wechat", "telegram", "feishu", "dingtalk",
                                             "wecom", "qq", "discord", "slack")}
STATUSES = frozenset(("completed", "partial", "failed", "refused", "cancelled", "timeout",
                      "delivery_unknown", "needs_input", "open", "missing_input", "purged"))
REVIEW_STATUS = {
    "pending": "这条反馈已进入核查。", "verified": "这条反馈的处理结论已验证。",
    "needs_review": "这条反馈的依据需要复核。", "withdrawn": "这条处理结论已撤回。",
    "reopened": "这条反馈已重新进入核查。"}
FINDINGS = ("计算结果与期望不符", "答复缺少可核对的依据", "送达未达预期", "相同步骤需要反复手工完成",
            "存在可复用的工作方法", "贡献归属需要更正", "原问题在新版本再次出现", "已检查，未发现改进项", "有待核实的交互现象")
ACTIONS = ("建议核对来源和复现条件", "建议加入同条件回归用例", "建议修正计算并复测", "建议提供可查验的依据",
           "建议简化重复操作", "建议核对送达回执并补送", "建议继续观察", "当前无需后续动作")
SAFE_SUMMARIES = frozenset(f"{finding}。{action}。" for finding in FINDINGS for action in ACTIONS)
SOURCE_REF = re.compile(r"ia_[a-f0-9]{32}")
CONCLUSION_ID = re.compile(r"cn_[a-f0-9]{32}")
ALIAS = re.compile(r"U-[A-F0-9]{8}")
SAMPLE_CHOICES = {
    "citation": (("verify_source","compare_sources"), ("missing","untraceable","traceable","mismatch")),
    "workflow": (("repeat_steps","verify_steps"), ("manual_repeat","step_missing","order_wrong","complete")),
    "delivery": (("send_message","verify_delivery"), ("unknown","delayed","failed","delivered"))}
PROPOSAL_WHEN = ("citation_check","repeated_steps","delivery_check","calculation_check","feedback_review")
PROPOSAL_STEPS = ("attach_source_link","show_evidence_location","compare_original","preserve_step_order",
    "list_missing_steps","merge_repeated_steps","add_preview_confirmation","record_delivery_receipt",
    "retry_unconfirmed_delivery","expose_delivery_status","recompute_expected","rerun_same_case","observe_trial")
PROPOSAL_METRICS = ("followup_rounds","manual_steps","missing_sources","delivery_failures","wrong_results")
_NEXT_SEQ = "(SELECT COALESCE(MAX(seq),0)+1 FROM interaction_review_index)"


def _exists(db, table):
    return bool(db.execute("SELECT 1 FROM sqlite_schema WHERE type='table' AND name=?", (table,)).fetchone())


def safe_sample(value, *, business=False):
    """Parse only complete, anonymous domain examples; reject unclassified text."""
    if isinstance(value,dict) and set(value)=={"kind","input","actual","expected"}:
        if business and value["kind"] == "business_case":
            if any(not isinstance(value[k], str) or not value[k].strip() or len(value[k])>240
                   for k in ("input","actual","expected")):
                raise ValueError("invalid_business_sample")
            return dict(value)
        options = SAMPLE_CHOICES.get(value["kind"]) if isinstance(value["kind"],str) else None
        if (not options or value["input"] not in options[0] or value["actual"] not in options[1]
                or value["expected"] not in options[1]):
            raise ValueError("unsafe_review_sample")
        return dict(value)
    if not isinstance(value, dict) or set(value) != {"input", "actual", "expected"}:
        raise ValueError("unsafe_review_sample")
    if not all(isinstance(part, str) and len(part) <= 32 for part in value.values()):
        raise ValueError("unsafe_review_sample")
    result = {key: text.strip() for key, text in value.items()}
    number = r"(?:0|[1-9][0-9]?)"
    if not re.fullmatch(number + r" ?[+×*/÷−-] ?" + number, result["input"]):
        raise ValueError("unsafe_review_sample")
    if not all(re.fullmatch(r"-?(?:0|[1-9][0-9]{0,3})", result[key]) for key in ("actual", "expected")):
        raise ValueError("unsafe_review_sample")
    return result


_FILE_TYPES = r"(?:xlsx?|xlsm|csv|tsv|pdf|ofd|docx?|docm|pptx?|ods|odt|rtf|wps|txt|md|json|xml|zip|rar|7z|jpe?g|png|gif|webp|heic|mp[34]|mov|wav|eml|msg|log)"
_PRIVATE_TEXT = (
    (re.compile(r"""(?:https?://|ftp://|file://|www\.)[^\s<>"'()《》「」【】,;!?，。；、！？]+""", re.I), "〔链接〕"),
    (re.compile(r"[\w.+%-]+@[\w.-]+\.[a-z]{2,63}", re.I), "〔联系〕"),
    (re.compile(r"""(?<![a-z0-9])(?:[a-z0-9-]+\.)+(?:com|net|org|cn|gov|edu|io|test|internal)(?:/[^\s<>"'()《》,;!?，。；、！？]*)?""",re.I), "〔链接〕"),
    (re.compile(r"(?<!\d)(?:(?:\+?86[- ]?)?1[3-9](?:[ -]?\d){9}|0\d{2,3}[- ]?\d{7,8}|\+\d{1,3}[- (]\d[\d ()-]{5,17}\d|(?:\(\d{3}\)|\d{3}[ -])\s*\d{3}[ -]\d{4})(?!\d)"), "〔联系〕"),
    (re.compile(r"(?<![0-9a-f])(?:[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}|[0-9a-f]{32,64}|\d{17}[\dx])(?![0-9a-f])",re.I), "〔标识〕"),
    (re.compile(r"""["'“《「【][^"'”》」】\n]{1,240}\."""+_FILE_TYPES+r"""["'”》」】]""",re.I), "〔附件〕"),
    (re.compile(r"""(?:[a-z]:[\\/]|/(?:users|home|tmp|var|private)/|~[/\\])[^"'(),;!?《》，。；、！？]{1,240}\."""+_FILE_TYPES+r"(?![a-z0-9])",re.I), "〔附件〕"),
    (re.compile(r"""[^/\\\s"'《》「」【】()（）,，.。;；:：、!?！？]{1,180}\."""+_FILE_TYPES+r"(?![a-z0-9])",re.I), "〔附件〕"),
)
_PLACEHOLDERS = re.compile(r"〔(?:人员|标识|联系|链接|附件|凭据|地址)〕")


def _review_scrubber(db, tenant, receipt):
    """Sources of names are the tenant directory and this receipt's routing/attachment metadata."""
    from .interaction_archive import redacted
    known = {}
    def remember(value, label):
        if isinstance(value,str) and value.strip():
            known[unicodedata.normalize("NFKC",value.strip()).casefold()] = label
    remember(tenant,"〔标识〕")
    if not _exists(db,"account"):
        return lambda text, limit: ""
    columns = {row[1] for row in db.execute("PRAGMA table_info(account)")}
    fields = [field for field in ("id","name","username","login_name","display_name","nickname","email","phone") if field in columns]
    def identity(value, field):
        remember(value,"〔标识〕" if field=="id" else "〔联系〕" if field in ("email","phone") else "〔人员〕")
    for row in db.execute("SELECT "+",".join(fields)+" FROM account WHERE tenant_id=?", (tenant,)):
        for field,value in zip(fields,row):
            identity(value,field)
    for field,value in db.execute("SELECT field,value FROM interaction_review_former_identity WHERE tenant=?", (tenant,)):
        identity(value,field)
    if _exists(db,"tenant"):
        tenant_info = db.execute("SELECT name,code FROM tenant WHERE id=?", (tenant,)).fetchone()
        for value in tenant_info or ():
            remember(value,"〔标识〕")
    own = db.execute("SELECT receipt_id,request_id,account_id,links FROM interaction_admission WHERE receipt_id=? AND tenant=?",
                     (receipt,tenant)).fetchone()
    if own:
        for value in (*own[:3],*(v for k,v in json.loads(own[3]).items() if k.endswith("_id"))):
            remember(value,"〔标识〕")
    for entry in db.execute("""SELECT DISTINCT j.value,j.key FROM interaction_stage s,json_tree(CASE WHEN json_valid(s.data) THEN s.data ELSE '{}' END) j
        WHERE s.receipt_id=? AND s.kind='source_versions' AND j.type='text'
        AND j.key IN ('name','filename','file_name','display_name','id','file_id','version_id','sha256')""",(receipt,)):
        remember(entry[0],"〔附件〕" if entry[1] in ('name','filename','file_name','display_name') else "〔标识〕")
    for entry in db.execute("""SELECT j.value,j.key FROM interaction_body b,json_tree(b.input) j
        WHERE b.receipt_id=? AND j.type='text' AND (j.key IN ('peer_id','peer','chat_id','sender_id','recipient_id','requestId',
            'botId','sessionId','context_token','from_user_id','to_user_id','room_id','file_id','resource_id','task_id','filename','file_name')
            OR j.fullkey GLOB '$.attachment_ids[[]*]')""",(receipt,)):
        remember(entry[0],"〔附件〕" if entry[1] in ('filename','file_name') else "〔标识〕")

    def scrub(text, limit):
        if limit is None:
            return mask_document(text, known, _PRIVATE_TEXT, _PLACEHOLDERS)
        text = unicodedata.normalize("NFKC",text)
        text = "".join(ch for ch in text if unicodedata.category(ch) not in ("Cc","Cf") or ch in "\r\n\t")
        text = " ".join(redacted(text).replace("[redacted]","〔凭据〕").split())
        # Mask complete source attachment names before replacing an embedded name or contact.
        lower = text.casefold()
        filenames = [word for word in known if known[word]=="〔附件〕" and word in lower]
        if filenames:
            text = re.sub("|".join(map(re.escape,sorted(filenames,key=len,reverse=True))),"〔附件〕",text,flags=re.I)
        for pattern, replacement in _PRIVATE_TEXT:
            text = pattern.sub(replacement,text)
        lower = text.casefold()
        found = sorted((word for word in known if word in lower),key=len,reverse=True)
        if found:
            text = re.sub("|".join(map(re.escape,found)),lambda m:known.get(m[0].casefold(),"〔标识〕"),text,flags=re.I)
        text = text[:limit].strip()
        return text if any(ch.isalnum() for ch in _PLACEHOLDERS.sub("",text)) else ""
    return scrub


def _business_sample(db, tenant, receipt, sample):
    sample = safe_sample(sample,business=True)
    if sample.get("kind")!="business_case":
        raise ValueError("invalid_business_sample")
    scrub = _review_scrubber(db,tenant,receipt)
    clean = {key:scrub(sample[key],240) for key in ("input","actual","expected")}
    if not all(clean.values()):
        raise ValueError("invalid_business_sample")
    return {"kind":"business_case",**clean}


def _confirmed_sample(db, tenant, receipt, sample, preview_id):
    if not isinstance(sample,dict) or sample.get("kind")!="business_case":
        return safe_sample(sample)
    clean = _business_sample(db,tenant,receipt,sample)
    digest = hashlib.sha256(_json(clean).encode()).hexdigest()
    preview = db.execute("""SELECT 1 FROM interaction_review_preview
        WHERE receipt_id=? AND preview_id=? AND sample_digest=?""",
        (receipt,preview_id,digest)).fetchone()
    if not preview:
        raise ValueError("review_preview_required")
    db.execute("""INSERT INTO interaction_review_business_consent VALUES(?,?)
        ON CONFLICT(receipt_id) DO UPDATE SET sample_digest=excluded.sample_digest""",(receipt,digest))
    return clean


def _stored_sample(db, receipt, encoded):
    if not encoded:
        return None
    try:
        sample = safe_sample(json.loads(encoded),business=True)
    except (TypeError,ValueError):
        return None
    if sample.get("kind")=="business_case" and not db.execute(
            "SELECT 1 FROM interaction_review_business_consent WHERE receipt_id=? AND sample_digest=?",
            (receipt,hashlib.sha256(_json(sample).encode()).hexdigest())).fetchone():
        return None
    return sample


def safe_proposal(value):
    if value is None:
        return None
    if (not isinstance(value,dict) or set(value)-{"when","steps","metric","target"}
            or value.get("when") not in PROPOSAL_WHEN or value.get("metric") not in PROPOSAL_METRICS
            or not isinstance(value.get("steps"),list) or not 1<=len(value["steps"])<=5
            or any(s not in PROPOSAL_STEPS for s in value["steps"])
            or "target" in value and (type(value["target"]) is not int or not 0<=value["target"]<=1000)):
        raise ValueError("unsafe_review_proposal")
    return value


def _json(value):
    return json.dumps(value, sort_keys=True, separators=(",",":"), ensure_ascii=False)


def _safe(value, allowed):
    return value if isinstance(value, str) and value in allowed else "other"


def personal_superadmin(actor):
    from .auth import ALL_PERMISSIONS
    return bool(actor.get("session_expires_at") and set(ALL_PERMISSIONS).issubset(actor.get("permissions", ())))


def _account_alias(db, tenant, account, has_accounts=True):
    args = tenant, account
    row = db.execute("SELECT anonymous_id FROM interaction_review_account WHERE tenant=? AND account_id=?", args).fetchone()
    if row:
        return row[0]
    if not has_accounts or not db.execute("SELECT 1 FROM account WHERE tenant_id=? AND id=?", args).fetchone():
        return None
    for _ in range(32):
        alias = "U-" + secrets.token_hex(4).upper()
        if db.execute("INSERT OR IGNORE INTO interaction_review_account VALUES(?,?,?)", (*args, alias)).rowcount:
            return alias
    raise RuntimeError("archive_alias_allocation_unavailable")


def _scope_ref(db, tenant, account, kind, identifier):
    args = tenant, account, kind, identifier
    row = db.execute("""SELECT public_ref FROM interaction_review_scope
        WHERE tenant=? AND account_id=? AND kind=? AND private_id=?""", args).fetchone()
    if row:
        return row[0]
    ref = kind + "_" + secrets.token_hex(16)
    db.execute("INSERT INTO interaction_review_scope VALUES(?,?,?,?,?)", (*args, ref))
    return ref


def install_review_schema(db):
    # Triggers also observe writes by existing archive instances and originating store deletions.
    db.executescript("""
        BEGIN IMMEDIATE;
        CREATE TABLE IF NOT EXISTS interaction_review_index(
          receipt_id TEXT PRIMARY KEY REFERENCES interaction_admission(receipt_id), tenant TEXT NOT NULL,
          source_ref TEXT NOT NULL UNIQUE DEFAULT ('ia_'||lower(hex(randomblob(16)))),
          version INTEGER NOT NULL DEFAULT 1, seq INTEGER NOT NULL UNIQUE, withdrawn_at REAL, sample TEXT);
        CREATE INDEX IF NOT EXISTS interaction_review_feed ON interaction_review_index(tenant,seq);
        CREATE TABLE IF NOT EXISTS interaction_review_account(
          tenant TEXT NOT NULL, account_id TEXT NOT NULL, anonymous_id TEXT NOT NULL UNIQUE, PRIMARY KEY(tenant,account_id));
        CREATE TABLE IF NOT EXISTS interaction_review_scope(
          tenant TEXT NOT NULL, account_id TEXT NOT NULL, kind TEXT NOT NULL, private_id TEXT NOT NULL,
          public_ref TEXT NOT NULL UNIQUE, PRIMARY KEY(tenant,account_id,kind,private_id));
        CREATE TABLE IF NOT EXISTS interaction_review_profile(
          tenant TEXT NOT NULL,account_id TEXT NOT NULL,kind TEXT NOT NULL DEFAULT 'unknown',
          followup INTEGER NOT NULL DEFAULT 0,PRIMARY KEY(tenant,account_id));
        CREATE TABLE IF NOT EXISTS interaction_review_case(
          receipt_id TEXT PRIMARY KEY REFERENCES interaction_admission(receipt_id), case_ref TEXT NOT NULL UNIQUE);
        CREATE TABLE IF NOT EXISTS interaction_review_evidence(
          receipt_id TEXT PRIMARY KEY REFERENCES interaction_admission(receipt_id), case_ref TEXT NOT NULL,
          event TEXT NOT NULL,release_ref TEXT, recorded_at REAL NOT NULL);
        CREATE TABLE IF NOT EXISTS interaction_review_measurement(
          receipt_id TEXT PRIMARY KEY REFERENCES interaction_review_evidence(receipt_id),metric TEXT NOT NULL,value INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS interaction_review_advice(
          source_ref TEXT NOT NULL,conclusion_id TEXT NOT NULL,revision INTEGER NOT NULL,proposal TEXT,example TEXT,
          PRIMARY KEY(source_ref,conclusion_id,revision), FOREIGN KEY(source_ref,conclusion_id,revision)
          REFERENCES interaction_review_return(source_ref,conclusion_id,revision));
        CREATE TABLE IF NOT EXISTS interaction_review_return(
          source_ref TEXT NOT NULL REFERENCES interaction_review_index(source_ref), conclusion_id TEXT NOT NULL,
          revision INTEGER NOT NULL, version INTEGER NOT NULL, status TEXT NOT NULL, summary TEXT NOT NULL,
          receipt_id TEXT NOT NULL UNIQUE, received_at REAL NOT NULL, viewed_at REAL,
          PRIMARY KEY(source_ref,conclusion_id,revision));
        CREATE TABLE IF NOT EXISTS interaction_review_preview(
          receipt_id TEXT PRIMARY KEY REFERENCES interaction_admission(receipt_id),preview_id TEXT NOT NULL,sample_digest TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS interaction_review_business_consent(
          receipt_id TEXT PRIMARY KEY REFERENCES interaction_admission(receipt_id),sample_digest TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS interaction_review_detail(
          source_ref TEXT NOT NULL,conclusion_id TEXT NOT NULL,revision INTEGER NOT NULL,
          draft_digest TEXT NOT NULL,review_detail TEXT NOT NULL,
          PRIMARY KEY(source_ref,conclusion_id,revision),FOREIGN KEY(source_ref,conclusion_id,revision)
          REFERENCES interaction_review_return(source_ref,conclusion_id,revision));
        CREATE TABLE IF NOT EXISTS interaction_review_cleanup(
          source_ref TEXT PRIMARY KEY REFERENCES interaction_review_index(source_ref),
          version INTEGER NOT NULL, bytes INTEGER NOT NULL, cutoff REAL NOT NULL, removed_at REAL NOT NULL);
        """)
    if not db.execute("SELECT 1 FROM sqlite_schema WHERE name='interaction_review_admitted'").fetchone():
        db.execute("""INSERT INTO interaction_review_index(receipt_id,tenant,seq,withdrawn_at)
            SELECT a.receipt_id,a.tenant,a.ordinal,a.purged_at FROM interaction_admission a""")
    db.execute(f"""CREATE TRIGGER IF NOT EXISTS interaction_review_admitted AFTER INSERT ON interaction_admission BEGIN
        INSERT INTO interaction_review_index(receipt_id,tenant,seq) VALUES(NEW.receipt_id,NEW.tenant,{_NEXT_SEQ}); END""")
    db.execute(f"""CREATE TRIGGER IF NOT EXISTS interaction_review_updated AFTER UPDATE OF version ON interaction_review_index
        WHEN NEW.version<>OLD.version BEGIN UPDATE interaction_review_index SET seq={_NEXT_SEQ} WHERE receipt_id=NEW.receipt_id; END""")
    if not _exists(db, "interaction_review_boundary"):
        for name in ("links","body","finish","stage","native","chat_vote","private_text_withdrawn"):
            db.execute("DROP TRIGGER IF EXISTS interaction_review_"+name)
    for name, event, condition in (
        ("links", "UPDATE OF links ON interaction_admission", "NEW.links<>OLD.links"),
        ("body", "INSERT ON interaction_body", "1"),
        ("finish", "UPDATE OF status,output ON interaction_body", "NEW.status IS NOT OLD.status OR NEW.output IS NOT OLD.output"),
        ("stage", "INSERT ON interaction_stage",
         "NEW.kind IN ('archive_feedback','delivery','late_delivery_result','retained_example','delivery_result','send_result')"),
        ("native", "INSERT ON interaction_stage", """NEW.kind IN ('workspace_completed','workspace_output','reply_prepared','source_versions')
            OR (NEW.kind='workspace_accepted' AND json_type(NEW.data,'$.bot_id')='text')
            OR (NEW.kind='model_request' AND EXISTS (SELECT 1 FROM interaction_admission
                WHERE receipt_id=NEW.receipt_id AND source='main_chat'))
            OR (NEW.kind='model_result' AND EXISTS (SELECT 1 FROM interaction_admission
                WHERE receipt_id=NEW.receipt_id AND source='memory_learning'))"""),
    ):
        db.execute(f"""CREATE TRIGGER IF NOT EXISTS interaction_review_{name} AFTER {event} WHEN {condition} BEGIN
            UPDATE interaction_review_index SET version=version+1 WHERE receipt_id=NEW.receipt_id
            AND EXISTS(SELECT 1 FROM interaction_admission WHERE receipt_id=NEW.receipt_id AND purged_at IS NULL); END""")
    db.execute("""CREATE TRIGGER IF NOT EXISTS interaction_review_purged AFTER UPDATE OF purged_at ON interaction_admission
        WHEN NEW.purged_at IS NOT NULL AND OLD.purged_at IS NULL BEGIN
        UPDATE interaction_review_index SET sample=NULL,withdrawn_at=NEW.purged_at,version=version+1
        WHERE receipt_id=NEW.receipt_id; END""")
    db.execute("""CREATE TRIGGER IF NOT EXISTS interaction_review_example_removed AFTER UPDATE OF sample ON interaction_review_index
        WHEN OLD.sample IS NOT NEW.sample BEGIN UPDATE interaction_review_advice SET example=NULL
        WHERE source_ref=NEW.source_ref AND example IS NOT NEW.sample; END""")
    install_content_schema(db)
    install_privacy_revisions(db)
    install_history(db)
    db.execute("""CREATE TRIGGER IF NOT EXISTS interaction_review_private_text_withdrawn AFTER UPDATE OF withdrawn_at
        ON interaction_review_index WHEN NEW.withdrawn_at IS NOT NULL BEGIN
          DELETE FROM interaction_review_preview WHERE receipt_id=NEW.receipt_id;
          DELETE FROM interaction_review_business_consent WHERE receipt_id=NEW.receipt_id;
          UPDATE interaction_review_detail SET review_detail='' WHERE source_ref=NEW.source_ref AND
            (EXISTS(SELECT 1 FROM interaction_admission a WHERE a.receipt_id=NEW.receipt_id AND a.purged_at IS NOT NULL)
             OR conclusion_id IN (SELECT conclusion_id FROM interaction_review_sample_conclusion WHERE source_ref=NEW.source_ref));
        END""")
    from .security_audit import init_outbox
    init_outbox(db)


_REVIEW_JOIN = """ FROM interaction_review_index i JOIN interaction_admission a USING(receipt_id)
    LEFT JOIN interaction_body b USING(receipt_id) """
_CHANGE_FIELDS = """i.receipt_id,i.source_ref,i.version,i.seq,i.withdrawn_at,i.sample,
    (SELECT revision FROM interaction_review_privacy_floor WHERE receipt_id=i.receipt_id) AS privacy_revision,
    a.tenant,a.account_id,a.source,a.received_at,a.links,a.purged_at,
    CASE WHEN a.purged_at IS NOT NULL THEN 'purged' WHEN b.receipt_id IS NULL THEN 'missing_input'
         ELSE COALESCE(b.status,'open') END AS status"""
_RECEIPT_FIELDS = "source_ref,version,conclusion_id,revision,status,receipt_id,received_at,viewed_at"


def _feedback(db, row):
    vote = db.execute("""SELECT json_extract(data,'$.vote'),recorded_at FROM interaction_stage WHERE receipt_id=?
        AND kind='archive_feedback' AND json_extract(data,'$.vote') IN ('up','down') ORDER BY seq DESC LIMIT 1""",
                      (row["receipt_id"],)).fetchone()
    if row["source"] == "main_chat":
        chat = db.execute("""SELECT vote,occurred_at FROM interaction_review_vote WHERE receipt_id=?
            ORDER BY occurred_at DESC,rowid DESC LIMIT 1""",(row["receipt_id"],)).fetchone()
        if chat and (vote is None or (chat[1] or 0) > vote[1]):
            vote = chat
    return vote[0] if vote else "none"


class ReviewArchive:
    """Public source methods share the archive's tenant-bound database and transactions."""

    def backfill_retained_messages(self, *, tenant, limit=50):
        if type(limit) is not int or not 1<=limit<=100:
            raise ValueError("invalid_review_cursor")
        with self._db() as db:
            return backfill(db,tenant,limit)

    def review_changes(self, *, tenant, after=0, limit=50, historical_through=None):
        if type(after) is not int or after < 0 or type(limit) is not int or not 1 <= limit <= 100:
            raise ValueError("invalid_review_cursor")
        if historical_through is not None and (type(historical_through) is not int or not after<=historical_through<2**63):
            raise ValueError("invalid_review_cursor")
        with self._db() as db:
            refresh_privacy(db,tenant)
            if historical_through is None and not db.execute(
                    "SELECT 1 FROM interaction_review_index WHERE tenant=? AND seq>? LIMIT 1",(tenant,after)).fetchone():
                return {"items": [], "next_cursor": after, "has_more": False}
            db.execute("BEGIN IMMEDIATE")
            filters, args = "WHERE i.tenant=? AND i.seq>?", [tenant,after]
            if historical_through is not None:
                # The old new-only pump already delivered every newer admission through this exact checkpoint.
                filters += """ AND i.seq<=? AND a.ordinal<=(SELECT historical_ordinal FROM interaction_review_boundary)
                    AND a.purged_at IS NULL AND b.receipt_id IS NOT NULL"""
                args.append(historical_through)
            rows = db.execute("SELECT "+_CHANGE_FIELDS+_REVIEW_JOIN+filters+" ORDER BY i.seq LIMIT ?",
                              (*args,limit+1)).fetchall()
            has_accounts = _exists(db, "account")
            items = [self._review_item(db, row, has_accounts) for row in rows[:limit]]
            more = len(rows)>limit
            cursor = rows[len(items)-1]["seq"] if items else after
            if historical_through is not None and not more:
                cursor = historical_through
            return {"items":items,"next_cursor":cursor,"has_more":more}

    @staticmethod
    def _review_item(db, row, has_accounts):
        withdrawn = row["purged_at"] is not None
        source = _safe(row["source"], SOURCES)
        data = {"source_ref": row["source_ref"], "version": row["version"], "anonymous_id": None,
                "occurred_at": row["received_at"], "source": source, "scenario": "other", "channel": "other",
                "status": _safe(row["status"], STATUSES), "feedback": "none", "withdrawn": withdrawn}
        if withdrawn:
            return data
        if row["privacy_revision"] is not None:
            data["content_privacy_revision"] = row["privacy_revision"]
        if row["withdrawn_at"] is not None:
            data["sample_withdrawn"] = True
        links = json.loads(row["links"])
        tenant, account = row["tenant"], row["account_id"]
        data["anonymous_id"] = _account_alias(db, tenant, account, has_accounts)
        data["scenario"] = _safe(links.get("scenario", source), SOURCES | {"external_bot"})
        if row["source"]=="workspace_legacy" and data["scenario"] in ("bot_web_private","bot_web_group"):
            data["source"] = data["scenario"]
        data["channel"] = _safe(links.get("channel"), CHANNELS)
        data["feedback"] = _feedback(db, row)
        profile = db.execute("SELECT kind,followup FROM interaction_review_profile WHERE tenant=? AND account_id=?",
                             (tenant,account)).fetchone()
        data.update(account_kind=profile[0] if profile else "unknown", followup_opt_in=bool(profile and profile[1]))
        data.update(ReviewArchive._object_refs(db,row,links))
        evidence = db.execute("SELECT case_ref,event,release_ref FROM interaction_review_evidence WHERE receipt_id=?",
                              (row["receipt_id"],)).fetchone()
        sample = _stored_sample(db,row["receipt_id"],row["sample"])
        if sample:
            data["sample"] = sample
            data["contribution_event"] = "sample"
            case = db.execute("SELECT case_ref FROM interaction_review_case WHERE receipt_id=?",(row["receipt_id"],)).fetchone()
            if case:
                data["case_ref"] = case[0]
        elif data["feedback"] == "down":
            data["contribution_event"] = "report"
        if evidence and sample:
            data.update(case_ref=evidence["case_ref"],contribution_event=evidence["event"])
            if evidence["release_ref"]:
                data["release_ref"] = evidence["release_ref"]
            measurement = db.execute("SELECT metric,value FROM interaction_review_measurement WHERE receipt_id=?",(row["receipt_id"],)).fetchone()
            if measurement:
                data["measurement"] = dict(measurement)
        return data

    @staticmethod
    def _object_refs(db, row, links):
        tenant, account = row["tenant"], row["account_id"]
        refs = {}
        project = links.get("project_id")
        if _exists(db,"conversation") and links.get("conversation_id"):
            found = db.execute("SELECT project FROM conversation WHERE id=? AND tenant=? AND owner_account_id=?",
                               (links["conversation_id"],tenant,account)).fetchone()
            if found and found[0]:
                project = found[0]
        if isinstance(project,str) and project:
            # Current personal projects key by owner, even migrated IDs can repeat under two accounts.
            # Only a legacy tenant-wide project validated by its originating catalog shares a reference.
            shared = (not _exists(db,"project_account") and _exists(db,"project") and
                      db.execute("SELECT 1 FROM project WHERE tenant=? AND id=?",(tenant,project)).fetchone())
            refs["project_ref"] = _scope_ref(db,tenant,"" if shared else account,"prj",project)
        bot = links.get("bot_id")
        instance = links.get("instance_id")
        native = []
        if instance and (links.get("channel")=="workspace" or not bot):
            native = [r[0] for r in db.execute("""SELECT DISTINCT json_extract(data,'$.bot_id') FROM interaction_stage
                WHERE receipt_id=? AND kind IN ('workspace_accepted','workspace_completed','workspace_output')
                AND json_type(data,'$.bot_id')='text' LIMIT 2""",(row["receipt_id"],))]
            if not bot and len(native)==1:
                bot = native[0]
        if isinstance(bot,str) and bot:
            bound = instance and (bot in native or row["source"].startswith("external_bot.") and
                                  links.get("channel") in CHANNELS and links.get("connection_id"))
            scope = _json(["instance",links.get("plugin_id"),instance]) if bound else account
            refs["bot_ref"] = _scope_ref(db,tenant,scope,"bot",bot)
        return refs

    def anonymous_summary(self, *, tenant, source, since, until, offset, limit, terminal):
        clauses, args = ["a.tenant=?"], [tenant]
        for clause, value in (("a.received_at>=?", since), ("a.received_at<?", until)):
            if value is not None:
                clauses.append(clause)
                args.append(value)
        if source is not None and source not in SOURCES | {"other"}:
            return {"rows": [], "next_offset": None}
        allowed = json.dumps(sorted(SOURCES))
        where = " AND ".join(clauses)
        counts = ",".join(f"SUM(state='{s}') AS {s}" for s in sorted(terminal))
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            if _exists(db, "account"):
                pending = db.execute("""SELECT DISTINCT a.account_id FROM interaction_admission a
                    JOIN account c ON c.id=a.account_id AND c.tenant_id=a.tenant
                    LEFT JOIN interaction_review_account r ON r.account_id=a.account_id AND r.tenant=a.tenant
                    WHERE r.anonymous_id IS NULL AND """ + where, args)
                for row in pending:
                    _account_alias(db, tenant, row[0])
            rows = db.execute("""WITH entries AS (SELECT r.anonymous_id,
                CASE WHEN a.source IN (SELECT value FROM json_each(?)) THEN a.source ELSE 'other' END AS source,
                a.purged_at,b.receipt_id IS NOT NULL AS archived,
                CASE WHEN a.purged_at IS NOT NULL THEN 'purged' WHEN b.receipt_id IS NULL THEN 'missing_input'
                     ELSE COALESCE(b.status,'open') END AS state
                FROM interaction_admission a LEFT JOIN interaction_body b USING(receipt_id)
                LEFT JOIN interaction_review_account r ON r.account_id=a.account_id AND r.tenant=a.tenant WHERE """ +
                where + """) SELECT anonymous_id,source,COUNT(*) AS received,SUM(archived) AS archived,
                SUM(state='open') AS open,SUM(state='missing_input') AS missing_input,SUM(state='purged') AS purged,""" +
                counts + " FROM entries WHERE (? IS NULL OR source=?) GROUP BY anonymous_id,source " +
                "ORDER BY anonymous_id,source LIMIT ? OFFSET ?", (allowed, *args, source, source, limit+1, offset)).fetchall()
            result = []
            for row in rows[:limit]:
                profile = db.execute("""SELECT p.kind FROM interaction_review_account r JOIN interaction_review_profile p
                    USING(tenant,account_id) WHERE r.tenant=? AND r.anonymous_id=?""", (tenant,row["anonymous_id"])).fetchone()
                result.append({**dict(row),"account_kind":profile[0] if profile else "unknown"})
        return {"rows": result, "next_offset": offset+limit if len(rows)>limit else None}

    def registered_name(self, *, anonymous_id, actor):
        from .security_audit import queue_event
        if not ALIAS.fullmatch(anonymous_id):
            raise ValueError("invalid_anonymous_id")
        tenant, allowed = actor["tenant_id"], personal_superadmin(actor)
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            row = None
            if allowed and _exists(db, "account"):
                row = db.execute("""SELECT c.name FROM interaction_review_account r LEFT JOIN account c
                    ON c.id=r.account_id AND c.tenant_id=r.tenant WHERE r.tenant=? AND r.anonymous_id=?""",
                                 (tenant, anonymous_id)).fetchone()
            reason = "permission_denied" if not allowed else "not_found" if not row else ""
            result = "denied" if not allowed else "failed" if not row else "success"
            event = {"category":"identity","action":"identity.archive_registered_name","object_id":anonymous_id,
                     "phase":"finished","outcome":result,"reason_code":reason}
            if row:
                event["after_version"] = "registered" if row[0] else "unregistered"
            receipt = queue_event(db, event, actor)
            return ({"anonymous_id":anonymous_id, "registered_name":row[0] or None, "audit_receipt":receipt}
                    if row else None)

    def preview_review_sample(self, receipt_id, *, tenant, account_id, sample):
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            owner = db.execute("SELECT i.withdrawn_at"+_REVIEW_JOIN+
                "WHERE i.receipt_id=? AND i.tenant=? AND a.account_id=? AND b.receipt_id IS NOT NULL",
                (receipt_id,tenant,account_id)).fetchone()
            if not owner:
                return None
            if owner[0] is not None:
                raise ValueError("source_withdrawn")
            clean = _business_sample(db,tenant,receipt_id,sample)
            digest = hashlib.sha256(_json(clean).encode()).hexdigest()
            preview_id = "pv_"+secrets.token_hex(16)
            db.execute("""INSERT INTO interaction_review_preview VALUES(?,?,?)
                ON CONFLICT(receipt_id) DO UPDATE SET preview_id=excluded.preview_id,sample_digest=excluded.sample_digest""",
                (receipt_id,preview_id,digest))
            return {"sample":clean,"preview_id":preview_id}

    def set_review_sample(self, receipt_id, *, tenant, account_id, sample, preview_id=None):
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT i.sample,i.withdrawn_at" + _REVIEW_JOIN +
                "WHERE i.receipt_id=? AND i.tenant=? AND a.account_id=? AND b.receipt_id IS NOT NULL",
                (receipt_id, tenant, account_id)).fetchone()
            if not row:
                return None
            if row["withdrawn_at"] is not None:
                raise ValueError("source_withdrawn")
            content = _json(_confirmed_sample(db,tenant,receipt_id,sample,preview_id))
            if row["sample"] != content:
                if db.execute("SELECT 1 FROM interaction_review_evidence WHERE receipt_id=?",(receipt_id,)).fetchone():
                    raise ValueError("review_evidence_exists")
                db.execute("INSERT OR IGNORE INTO interaction_review_case VALUES(?,?)",(receipt_id,"case_"+secrets.token_hex(16)))
                db.execute("UPDATE interaction_review_index SET sample=?,version=version+1 WHERE receipt_id=?", (content,receipt_id))
            case = db.execute("SELECT case_ref FROM interaction_review_case WHERE receipt_id=?",(receipt_id,)).fetchone()
            return {"sample_shared":True,"case_ref":case[0] if case else None}

    def set_review_followup(self, receipt_id, *, tenant, account_id, opt_in):
        if type(opt_in) is not bool:
            raise ValueError("invalid_followup_choice")
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            if not db.execute("SELECT 1 FROM interaction_admission WHERE receipt_id=? AND tenant=? AND account_id=?",
                              (receipt_id,tenant,account_id)).fetchone():
                return None
            changed = db.execute("""INSERT INTO interaction_review_profile(tenant,account_id,followup) VALUES(?,?,?)
                ON CONFLICT(tenant,account_id) DO UPDATE SET followup=excluded.followup WHERE followup<>excluded.followup""",
                                 (tenant,account_id,int(opt_in))).rowcount
            if changed:
                self._profile_changed(db,tenant,account_id)
            return {"followup_opt_in":opt_in}

    @staticmethod
    def _profile_changed(db, tenant, account):
        db.execute("""UPDATE interaction_review_index SET version=version+1 WHERE tenant=?
            AND receipt_id IN (SELECT receipt_id FROM interaction_admission WHERE tenant=? AND account_id=? AND purged_at IS NULL)""",
                   (tenant,tenant,account))

    def classify_review_account(self, *, anonymous_id, kind, actor):
        from .security_audit import queue_event
        if "platform:admin" not in actor.get("permissions",()):
            raise PermissionError("review_operator_required")
        if not ALIAS.fullmatch(anonymous_id) or kind not in ("human","test","robot","unknown"):
            raise ValueError("invalid_review_classification")
        tenant = actor["tenant_id"]
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT account_id FROM interaction_review_account WHERE tenant=? AND anonymous_id=?",
                             (tenant,anonymous_id)).fetchone()
            if not row:
                return None
            changed = db.execute("""INSERT INTO interaction_review_profile(tenant,account_id,kind) VALUES(?,?,?)
                ON CONFLICT(tenant,account_id) DO UPDATE SET kind=excluded.kind WHERE kind<>excluded.kind""",
                                 (tenant,row[0],kind)).rowcount
            if changed:
                self._profile_changed(db,tenant,row[0])
                queue_event(db,{"category":"identity","action":"identity.archive_account_classified","object_id":anonymous_id,
                                "after_version":kind,"phase":"finished","outcome":"success"},actor)
            return {"anonymous_id":anonymous_id,"account_kind":kind}

    def submit_review_evidence(self, receipt_id, *, tenant, account_id, case_ref, event, sample, measurement=None, preview_id=None):
        from .version import __version__
        if event not in ("method","verification") or not isinstance(case_ref,str) or not re.fullmatch(r"case_[0-9a-f]{32}",case_ref):
            raise ValueError("invalid_review_evidence")
        if measurement is not None and (event!="verification" or not isinstance(measurement,dict)
                or set(measurement)!={"metric","value"} or measurement.get("metric") not in PROPOSAL_METRICS
                or type(measurement.get("value")) is not int or not 0<=measurement["value"]<=1000000):
            raise ValueError("invalid_review_measurement")
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            own = db.execute("SELECT i.withdrawn_at,i.sample" + _REVIEW_JOIN +
                "WHERE i.receipt_id=? AND i.tenant=? AND a.account_id=? AND b.receipt_id IS NOT NULL",
                (receipt_id,tenant,account_id)).fetchone()
            if not own:
                return None
            if own["withdrawn_at"] is not None:
                raise ValueError("source_withdrawn")
            sample = _confirmed_sample(db,tenant,receipt_id,sample,preview_id)
            case = db.execute("""SELECT i.receipt_id,i.sample FROM interaction_review_case c JOIN interaction_review_index i USING(receipt_id)
                WHERE c.case_ref=? AND i.tenant=? AND i.withdrawn_at IS NULL AND i.sample IS NOT NULL""",
                              (case_ref,tenant)).fetchone()
            original = _stored_sample(db,*case) if case else None
            if not original:
                raise ValueError("review_case_unavailable")
            if any(sample.get(k) != original.get(k) for k in ("kind","input","expected")):
                raise ValueError("review_case_conditions_differ")
            encoded = _json(sample)
            release = _scope_ref(db,tenant,"","rel",__version__) if event=="verification" else None
            previous = db.execute("SELECT case_ref,event,release_ref FROM interaction_review_evidence WHERE receipt_id=?",
                                  (receipt_id,)).fetchone()
            observed = db.execute("SELECT metric,value FROM interaction_review_measurement WHERE receipt_id=?",(receipt_id,)).fetchone()
            if previous and (tuple(previous)!=(case_ref,event,release) or own["sample"] != encoded or
                             (dict(observed) if observed else None)!=measurement):
                raise ValueError("review_evidence_conflict")
            if not previous:
                db.execute("INSERT INTO interaction_review_evidence VALUES(?,?,?,?,?)",(receipt_id,case_ref,event,release,time.time()))
                if measurement:
                    db.execute("INSERT INTO interaction_review_measurement VALUES(?,?,?)",(receipt_id,measurement["metric"],measurement["value"]))
                db.execute("UPDATE interaction_review_index SET sample=?,version=version+1 WHERE receipt_id=?",(encoded,receipt_id))
            return {"case_ref":case_ref,"contribution_event":event,"release_ref":release,"measurement":measurement}

    def withdraw_review(self, receipt_id, *, tenant, account_id):
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT i.withdrawn_at,i.source_ref" + _REVIEW_JOIN +
                "WHERE i.receipt_id=? AND i.tenant=? AND a.account_id=?", (receipt_id, tenant, account_id)).fetchone()
            if not row:
                return None
            if row["withdrawn_at"] is None:
                db.execute("UPDATE interaction_review_index SET withdrawn_at=?,sample=NULL,version=version+1 WHERE receipt_id=?",
                           (time.time(), receipt_id))
            return dict(db.execute("SELECT source_ref,version,withdrawn_at FROM interaction_review_index WHERE receipt_id=?",
                                   (receipt_id,)).fetchone())

    def receive_review(self, *, tenant, source_ref, version, conclusion_id, revision, status, summary, proposal=None, example=None, detail_draft=None):
        if (not isinstance(source_ref,str) or not SOURCE_REF.fullmatch(source_ref)
                or not isinstance(conclusion_id,str) or not CONCLUSION_ID.fullmatch(conclusion_id)
                or type(revision) is not int or not 0 < revision <= 2**53-1
                or type(version) is not int or not 0 < version <= 2**53-1 or not isinstance(status,str) or status not in REVIEW_STATUS):
            raise ValueError("invalid_review_return")
        proposal = safe_proposal(proposal)
        encoded_proposal = _json(proposal) if proposal and status != "withdrawn" else None
        encoded_example = _json(safe_sample(example,business=True)) if example is not None else None
        if detail_draft is not None and (not isinstance(detail_draft,str) or len(detail_draft)>600):
            raise ValueError("invalid_review_detail")
        draft_digest = hashlib.sha256(detail_draft.encode()).hexdigest() if detail_draft is not None else None
        safe = summary if isinstance(summary,str) and summary in SAFE_SUMMARIES and status != "withdrawn" else REVIEW_STATUS[status]
        key = source_ref, conclusion_id
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            source = db.execute("SELECT i.receipt_id,i.version,i.withdrawn_at,i.sample,a.purged_at" + _REVIEW_JOIN
                                + "WHERE i.tenant=? AND i.source_ref=?", (tenant, source_ref)).fetchone()
            if not source:
                return None
            sample_dependent = encoded_example is not None or db.execute("""SELECT 1 FROM interaction_review_sample_conclusion
                WHERE source_ref=? AND conclusion_id=?""", key).fetchone() is not None
            unavailable = source["purged_at"] is not None or source["withdrawn_at"] is not None and sample_dependent
            if (source["withdrawn_at"] is not None or source["sample"] != encoded_example or status=="withdrawn" or
                    encoded_example and _stored_sample(db,source["receipt_id"],source["sample"]) is None):
                encoded_example = None
            previous = db.execute("SELECT * FROM interaction_review_return WHERE source_ref=? AND conclusion_id=? "+
                                  "ORDER BY revision DESC LIMIT 1", key).fetchone()
            if previous and revision < previous["revision"]:
                raise ValueError("stale_review_revision")
            if previous and revision == previous["revision"]:
                stored = db.execute("SELECT draft_digest FROM interaction_review_detail WHERE source_ref=? AND conclusion_id=? AND revision=?",
                                    (*key,revision)).fetchone()
                advice = db.execute("SELECT proposal,example FROM interaction_review_advice WHERE source_ref=? AND conclusion_id=? AND revision=?",
                                    (*key,revision)).fetchone()
                if ((version,status,safe) != (previous["version"],previous["status"],previous["summary"])
                        or (encoded_proposal,encoded_example) != (tuple(advice) if advice else (None,None))
                        or draft_digest != (stored[0] if stored else None)):
                    raise ValueError("review_revision_conflict")
            else:
                if version > source["version"]:
                    raise ValueError("unknown_source_version")
                if unavailable and status not in ("withdrawn", "needs_review"):
                    raise ValueError("source_withdrawn")
                db.execute("""INSERT INTO interaction_review_return
                    (source_ref,conclusion_id,revision,version,status,summary,receipt_id,received_at)
                    VALUES(?,?,?,?,?,?,?,?)""", (*key, revision, version, status, safe, "ar_"+secrets.token_hex(16), time.time()))
                if encoded_proposal or encoded_example:
                    db.execute("INSERT INTO interaction_review_advice VALUES(?,?,?,?,?)",
                               (*key,revision,encoded_proposal,encoded_example))
                if encoded_example:
                    db.execute("INSERT OR IGNORE INTO interaction_review_sample_conclusion VALUES(?,?)",key)
                if status=="withdrawn":
                    db.execute("UPDATE interaction_review_detail SET review_detail='' WHERE source_ref=? AND conclusion_id=?",key)
                if detail_draft is not None:
                    clean = "" if status=="withdrawn" or unavailable else _review_scrubber(
                        db,tenant,source["receipt_id"])(detail_draft,600)
                    db.execute("INSERT INTO interaction_review_detail VALUES(?,?,?,?,?)",(*key,revision,draft_digest,clean))
            return self._return_receipt(db,tenant,source_ref,conclusion_id,revision)

    @staticmethod
    def _return_receipt(db, tenant, source_ref, conclusion_id, revision):
        row = db.execute("SELECT "+_RECEIPT_FIELDS+""",d.review_detail FROM interaction_review_return
            LEFT JOIN interaction_review_detail d USING(source_ref,conclusion_id,revision)
            WHERE source_ref=? AND conclusion_id=? AND revision=? AND EXISTS(SELECT 1 FROM interaction_review_index
            WHERE source_ref=? AND tenant=?)""",(source_ref,conclusion_id,revision,source_ref,tenant)).fetchone()
        return {k:v for k,v in dict(row).items() if k!="review_detail" or v is not None} if row else None

    def review_receipt(self, *, tenant, source_ref, conclusion_id, revision):
        with self._db() as db:
            return self._return_receipt(db,tenant,source_ref,conclusion_id,revision)

    def mark_review_viewed(self, receipt_id, *, tenant, account_id, conclusion_id, revision):
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            owner = db.execute("SELECT i.source_ref" + _REVIEW_JOIN +
                "WHERE i.receipt_id=? AND i.tenant=? AND a.account_id=?", (receipt_id,tenant,account_id)).fetchone()
            if not owner:
                return None
            row = db.execute("SELECT revision,viewed_at FROM interaction_review_return WHERE source_ref=? AND conclusion_id=? " +
                             "ORDER BY revision DESC LIMIT 1", (owner[0],conclusion_id)).fetchone()
            if not row:
                return None
            if row["revision"] != revision:
                raise ValueError("stale_review_revision")
            viewed_at = row["viewed_at"] or time.time()
            db.execute("UPDATE interaction_review_return SET viewed_at=? WHERE source_ref=? AND conclusion_id=? AND revision=?",
                       (viewed_at,owner[0],conclusion_id,revision))
            return {"viewed_at":viewed_at,"revision":revision}

    @staticmethod
    def owner_review(db, receipt_id):
        index = db.execute("""SELECT i.source_ref,i.sample,i.withdrawn_at IS NOT NULL AS withdrawn,p.followup,
            COALESCE(e.case_ref,c.case_ref) AS case_ref,e.event FROM interaction_review_index i
            JOIN interaction_admission a USING(receipt_id) LEFT JOIN interaction_review_evidence e USING(receipt_id)
            LEFT JOIN interaction_review_case c USING(receipt_id)
            LEFT JOIN interaction_review_profile p ON p.tenant=i.tenant AND p.account_id=a.account_id WHERE i.receipt_id=?""",
                           (receipt_id,)).fetchone()
        rows = db.execute("""SELECT r.conclusion_id,r.revision,r.status,r.summary,r.received_at,r.viewed_at,adv.proposal,adv.example,
            d.review_detail,sc.conclusion_id IS NOT NULL AS sample_dependent
            FROM interaction_review_return r LEFT JOIN interaction_review_advice adv USING(source_ref,conclusion_id,revision)
            LEFT JOIN interaction_review_detail d USING(source_ref,conclusion_id,revision)
            LEFT JOIN interaction_review_sample_conclusion sc USING(source_ref,conclusion_id)
            WHERE r.source_ref=? AND NOT EXISTS(SELECT 1 FROM interaction_review_return n
            WHERE n.source_ref=r.source_ref AND n.conclusion_id=r.conclusion_id AND n.revision>r.revision)
            ORDER BY r.received_at DESC""", (index[0],)).fetchall()
        confirmed_sample = _stored_sample(db,receipt_id,index["sample"])
        conclusions = []
        for row in rows:
            item = dict(row)
            item["proposal"] = json.loads(row["proposal"]) if row["proposal"] else None
            item["example"] = (confirmed_sample if row["example"] and row["example"]==index["sample"]
                               and not index["withdrawn"] else None)
            if item.pop("sample_dependent") and index["withdrawn"]:
                item.update(status="withdrawn",summary=REVIEW_STATUS["withdrawn"],proposal=None)
            conclusions.append(item)
        return {"conclusions":conclusions, "review_sharing":{
            "source_ref":index["source_ref"],"sample_shared":bool(confirmed_sample),"withdrawn":bool(index["withdrawn"]),
            "followup_opt_in":bool(index["followup"]),"case_ref":index["case_ref"],"contribution_event":index["event"]}}

    @staticmethod
    def _cleanup_cutoff(before):
        if type(before) not in (float,int) or not math.isfinite(before) or not 0 < before <= time.time():
            raise ValueError("invalid_review_cleanup_cutoff")

    @staticmethod
    def _cleanup_selection(db, tenant, account_id, before, source_ref, limit):
        # Count actual encoded payload bytes; SQLite pages may remain allocated after deletion.
        return db.execute("""SELECT i.source_ref,i.version,i.receipt_id,
            (i.sample IS NOT NULL OR EXISTS(SELECT 1 FROM interaction_stage s
              WHERE s.receipt_id=i.receipt_id AND s.kind='retained_example')) AS retained,
            length(CAST(b.input AS BLOB))+COALESCE(length(CAST(b.output AS BLOB)),0)+
              COALESCE((SELECT SUM(length(CAST(s.data AS BLOB))) FROM interaction_stage s
                        WHERE s.receipt_id=i.receipt_id),0) AS bytes""" + _REVIEW_JOIN +
            """WHERE i.tenant=? AND a.account_id=? AND a.purged_at IS NULL AND b.finished_at<=?
            AND (? IS NULL OR i.source_ref=?) ORDER BY retained,b.finished_at,i.source_ref LIMIT ?""",
            (tenant,account_id,before,source_ref,source_ref,limit)).fetchall()

    def preview_review_cleanup(self, *, tenant, account_id, before, source_ref=None, limit=100):
        self._cleanup_cutoff(before)
        if type(limit) is not int or not 1 <= limit <= 100 or (source_ref is not None and
                (not isinstance(source_ref,str) or not SOURCE_REF.fullmatch(source_ref))):
            raise ValueError("invalid_review_cleanup_scope")
        with self._db() as db:
            rows = self._cleanup_selection(db, tenant, account_id, before, source_ref, limit+1)
        sources = [{k:row[k] for k in ("source_ref","version","bytes")} for row in rows[:limit] if not row["retained"]]
        return {"sources":sources, "count":len(sources), "bytes":sum(row["bytes"] for row in sources),
                "retained_count":sum(row["retained"] for row in rows[:limit]), "has_more":len(rows)>limit,
                "byte_basis":"private_payload_utf8"}

    def apply_review_cleanup(self, *, tenant, account_id, before, sources):
        self._cleanup_cutoff(before)
        if not isinstance(sources,list) or not 1 <= len(sources) <= 100:
            raise ValueError("invalid_review_cleanup_scope")
        seen, results = set(), []
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            for expected in sources:
                if (not isinstance(expected,dict) or set(expected)-{"source_ref","version","bytes"}
                        or not isinstance(expected.get("source_ref"),str) or not SOURCE_REF.fullmatch(expected["source_ref"])
                        or type(expected.get("version")) is not int or not 0 < expected["version"] <= 2**53-1
                        or expected["source_ref"] in seen):
                    raise ValueError("invalid_review_cleanup_scope")
                ref, version = expected["source_ref"], expected["version"]
                seen.add(ref)
                prior = db.execute("""SELECT x.source_ref,x.version,x.bytes,x.cutoff FROM interaction_review_cleanup x
                    JOIN interaction_review_index i USING(source_ref) JOIN interaction_admission a USING(receipt_id)
                    WHERE x.source_ref=? AND i.tenant=? AND a.account_id=?""", (ref,tenant,account_id)).fetchone()
                if prior and (prior["version"],prior["cutoff"]) == (version,before):
                    size = prior["bytes"]
                else:
                    rows = self._cleanup_selection(db, tenant, account_id, before, ref, 1)
                    if not rows or rows[0]["version"] != version or rows[0]["retained"]:
                        raise ValueError("review_cleanup_scope_changed")
                    row = rows[0]
                    receipt, size, now = row["receipt_id"], row["bytes"], time.time()
                    db.execute("UPDATE interaction_admission SET purged_at=?,links='{}' WHERE receipt_id=?", (now,receipt))
                    db.execute("DELETE FROM interaction_stage WHERE receipt_id=?", (receipt,))
                    db.execute("DELETE FROM interaction_body WHERE receipt_id=?", (receipt,))
                    db.execute("DELETE FROM interaction_conversation_source WHERE receipt_id=?", (receipt,))
                    db.execute("INSERT INTO interaction_review_cleanup VALUES(?,?,?,?,?)", (ref,version,size,before,now))
                results.append({"source_ref":ref,"version":version,"bytes":size})
        return {"sources":results, "count":len(results), "bytes":sum(row["bytes"] for row in results),
                "byte_basis":"private_payload_utf8"}
    def is_historical_review(self, *, tenant, source_ref):
        with self._db() as db:
            value = db.execute("""SELECT a.ordinal<=b.historical_ordinal OR EXISTS(
                SELECT 1 FROM interaction_history_conversation h WHERE h.receipt_id=a.receipt_id)
                FROM interaction_review_index i
                JOIN interaction_admission a USING(receipt_id) CROSS JOIN interaction_review_boundary b
                WHERE i.tenant=? AND i.source_ref=?""",(tenant,source_ref)).fetchone()
            return bool(value[0]) if value else None

    def review_content(self, *, tenant, source_ref, version):
        if not isinstance(source_ref,str) or not SOURCE_REF.fullmatch(source_ref) or type(version) is not int or not 0<version<2**53:
            raise ValueError("invalid_review_content")
        with self._db() as db:
            query = """SELECT i.source_ref,i.version,a.receipt_id,a.tenant,a.account_id,a.source,a.purged_at,
                b.input,b.output,b.status""" + _REVIEW_JOIN + "WHERE i.tenant=? AND i.source_ref=?"
            return read_consistent(db,tenant,source_ref,version,query,
                                   lambda connection,row:project_content(connection,row,_review_scrubber,SOURCES))

    def lookup_registered_name(self, *, tenant, anonymous_id):
        if not isinstance(anonymous_id,str) or not ALIAS.fullmatch(anonymous_id):
            raise ValueError("invalid_anonymous_id")
        with self._db() as db:
            if not _exists(db,"account"):
                return None
            row = db.execute("""SELECT a.name FROM interaction_review_account r JOIN account a
                ON a.id=r.account_id AND a.tenant_id=r.tenant WHERE r.tenant=? AND r.anonymous_id=?""",
                (tenant,anonymous_id)).fetchone()
            return row[0] if row and isinstance(row[0],str) and row[0].strip() else None

