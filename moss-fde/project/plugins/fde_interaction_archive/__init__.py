"""Cordis entry for the standalone FDE interaction archive."""
from pathlib import Path
import re
import sqlite3

from dsh_plugin_sdk import Principal, get_client_context

from .access import ArchiveAccess, EntryError


PLUGIN_ID = "fde-interaction-archive"
READ = {"stations.list","records.list", "records.get", "records.content", "records.content.ack", "scope.list","batch.list", "batch.get", "receipts.list",
        "conclusion.get", "conclusion.list", "contribution.list", "review.report", "archive.export"}
WORK = {"scope.save", "batch.claim", "batch.claim_due", "batch.receive", "batch.process", "copy.ack",
        "conclusion.save", "contribution.propose", "review.followup"}
REVIEW = {"contribution.review"}
MANAGE = {"cleanup.preview", "cleanup.execute"}
SOURCE = {"source.ingest", "source.withdraw", "source.content.put", "source.identity.pending", "source.identity.answer",
          "outbox.list", "outbox.ack"}
PERSONAL = {"identity.request","identity.get"}
BINDING = {"source.binding.get", "source.binding.set"}

MESSAGES = {
    "forbidden": "当前身份未获此操作权限。",
    "source_not_paired": "本站尚未为这个供数连接配对，或配对已更换。",
    "revision_conflict": "资料已有更新，请刷新后核对。",
    "request_conflict": "该请求编号已经用于不同内容。",
    "not_found": "没有找到获准查看的记录。",
    "station_required": "检测到历史来源冲突，请由平台运维核对唯一 AAP。",
    "source_already_configured": "本站已绑定唯一 AAP，请由平台运维维护已有连接。",
    "code_already_bound": "该配对码已归属一个 AAP，请核对来源。",
    "invalid_request": "请核对操作及所需字段。",
    "archive_unavailable": "档案服务暂不可用，可用原请求编号核对并重试。",
}


def contract(allowed, actor, body):
    if not body:
        return {"version": 1, "reader": actor, "actions": sorted(allowed), "anonymous": True,
                "operation_help": {"action":"contract","operation":"records.list"}}
    if set(body) != {"operation"} or not isinstance(body["operation"], str) or body["operation"] not in allowed:
        raise EntryError("forbidden", 403)
    action = body["operation"]
    source = {"source_ref":"<来源编号>","version":1}
    item = {"batch_id":"<批次编号>","generation":1,**source}
    examples = {
        "records.list":{"filters":{"anonymous_id":"U-01234567"},"limit":20},
        "archive.export":{"filters":{},"limit":20},
        "records.get":{**source,"include_sample":True},
        "records.content":{**source,"index":0},
        "records.content.ack":{"receipt_id":"<该页返回的 read_receipt_id>"},
        "source.content.put":{**source,"index":0,"total":1,"availability":"available","text":"<去名正文>",
                              "digest":"<各片原文顺序拼接的 SHA-256>"},
        "identity.request":{"anonymous_id":"U-01234567"},
        "identity.get":{"ticket_id":"<本次查名票据>"},
        "source.identity.pending":{"limit":20},
        "source.identity.answer":{"ticket_id":"<配对源端收到的票据>","registered_name":None},
        "scope.save":{"filters":{},"assigned_tool":actor["tool"],"cadence_days":7,"schedule_enabled":False},
        "batch.claim":{"scope_id":"<已保存的范围编号>"},
        "batch.get":{"batch_id":"<批次编号>"},
        "batch.receive":item, "batch.process":{**item,"outcome":"no_change"},
        "copy.ack":{"batch_id":"<原领取的批次编号>",**source,"disposition":"deleted"},
        "conclusion.save":{"sources":[source],"finding":"missing_evidence","suggested_action":"show_evidence",
            "detail_draft":"在周报数字旁标明原表的页签和行号。导出后重新打开，核对两处金额能否定位到同一行。",
            "proposal":{"when":"citation_check","steps":["attach_source_link","show_evidence_location"],
                        "metric":"followup_rounds","target":1}},
        "conclusion.get":{"conclusion_id":"<结论编号>"},
        "contribution.propose":{"conclusion_id":"<结论编号>",**source,"kind":"sample"},
        "contribution.review":{"contribution_id":"<贡献编号>","decision":"confirm","evidence":source},
        "contribution.list":{"kind":"sample","state":"confirmed","limit":20},
        "review.followup":{"conclusion_id":"<结论编号>","decision":"handled","task_ref":""},
        "cleanup.preview":{"filters":{},"retention_days":30}, "cleanup.execute":{"preview_id":"<预览编号>"},
        "source.binding.set":{"expected_revision":0,"operation":"add","binding_code":"<源站配对码>","label":"<管理备注>"},
        "source.ingest":{"items":[{**source,"anonymous_id":"U-01234567","occurred_at":1700000000}]},
        "source.withdraw":source, "outbox.ack":{"dispatch_id":"<回传编号>","status":"received"},
    }
    write = action in WORK | REVIEW | MANAGE | {"source.binding.set","source.ingest","source.content.put","source.withdraw","outbox.ack"}
    example = {"action":action, **({"request_id":"<本次操作的唯一编号>"} if write else {}),
               **examples.get(action,{})}
    details = {"version":1, "operation":action, "example":example, "uses_request_id":write}
    if action in {"records.list","archive.export","scope.save"}:
        details["filters"] = {"station_ref":"stations.list 返回的 AAP 来源编号","source_group":["main_chat","bot","other"], "source":"精确来源类型",
                              "bot_ref":"获准的 Bot 编号", "since":"含起点的 Unix 秒", "until":"不含终点的 Unix 秒"}
    if action == "archive.export":
        details["filter_operation_by_kind"] = {"records":"records.list","conclusions":"conclusion.list",
                                               "contributions":"contribution.list","receipts":"receipts.list"}
    if action=="source.binding.set":
        details["operations"]={"add":["binding_code","label?"],"rotate":["station_ref","binding_code"],
                               "disable":["station_ref"],"rename":["station_ref","label"]}
        details["revision_scope"]="部署的唯一 AAP，站点编号在轮换时保留"
    if action in SOURCE:
        details["station_ref"]="由已配对凭据确认；结果顶层返回本站编号，回执中的来源和匿名号属于原 AAP。"
    if action == "contribution.list":
        details["filters"] = {"state":["pending","confirmed","rejected","needs_review"],
                              "verified_since":"含起点的核实时间", "verified_until":"不含终点的核实时间",
                              "min_verified_items":"此用户已核实的最少事项数"}
    if action == "records.get":
        details["business_case_fields"] = ["input","actual","expected"]
        details["sample"] = "本人同意分享且源端已去名时，include_sample 可取得 business_case 的三段文字，各最多 240 字。"
    if action in {"records.content","source.content.put"}:
        details["paging"] = "index 从 0 起。读取可省略 version 取最新版；依据固定批次时传入原版本。每页最多 16384 字。"
        details["availability"] = ["available","partial","unavailable","pending","superseded","withdrawn","purged"]
    if action=="records.content":
        details["read_receipt"]="正文成功送出返回 read_receipt_id。收到后调用 records.content.ack；按批取页可同时提供 batch_id。"
    if action in PERSONAL:
        details["personal_view"] = "同一位超级管理员本人在网页单查一个编号，查询结果可读取一次。"
    if action in {"conclusion.save","conclusion.get"}:
        details["returns"] = {"review_detail":"源端已去名核准的结论说明，尚无核准文字时为空。",
                              "sources[].review_detail":"该来源批准的说明。合并展示使用各有效来源共同批准的相同文字。"}
    if action == "conclusion.get":
        details["optional"] = {"source_ref":"查看该来源核准的说明。","revision":"查看指定结论修订。"}
    if action == "conclusion.save":
        details["detail_draft"] = "可选，最多 600 字。原稿仅交付配对源站核查，普通读取、导出及回传说明以 review_detail 为准。"
    if action == "source.pairing":
        details["returns"] = {"binding_code":"S- 加 24 位大写十六进制，当前专用凭据的配对码",
                              "station_ref":"F- 加 24 位大写十六进制，绑定后核对的稳定 AAP 编号","station_scoped":True}
    return details


def _reply_error(code, status):
    if not isinstance(code, str) or not re.fullmatch(r"[a-z][a-z0-9_]{0,70}", code):
        code = "invalid_request"
    return {"ok": False, "result": None, "code": code,
            "error": {"code": code, "status": status, "message": MESSAGES.get(code, "档案台未接受此次操作。")}}


class ArchivePlugin:
    def __init__(self, context):
        self.directory = Path(context.data_dir)
        self.identity_service = (getattr(context, "services", None) or {}).get("current_identity")
        self.store = None
        self.access = None

    def start(self):
        from .core import ArchiveReviewStore
        self.directory.mkdir(parents=True, exist_ok=True)
        self.store = ArchiveReviewStore(self.directory / "archive-review.sqlite3")
        self.access = ArchiveAccess(self.directory / "archive-access.sqlite3")
        for station in self.access.existing_legacy():
            tenant=station["tenant"]
            self.store.bind_station(tenant,self.access.station_actor(tenant,station),station)

    def health(self):
        return {"state":"ready" if self.store is not None else "stopped", "storage":"SQLite"}

    def close(self):
        if self.store is not None:
            self.store.replies.clear_all()
        self.store = None
        self.access = None

    def call(self, operation, payload, principal, config=None, cancel_event=None):
        from .core import ArchiveError
        try:
            if self.store is None or cancel_event is not None and cancel_event.is_set():
                raise EntryError("archive_unavailable", 503)
            if operation != "invoke" or type(payload) is not dict or type(payload.get("action")) is not str:
                raise EntryError("invalid_request")
            if not isinstance(principal, Principal) or "task:manage" not in principal.permissions:
                raise EntryError("forbidden", 403)
            client = get_client_context(principal)
            if client and (client.source_plugin not in {"fde-platform", PLUGIN_ID}
                           or client.grant_id == client.client_id or not client.conversation.strip()):
                raise EntryError("forbidden", 403)
            if "client" in payload:
                wire = payload["client"]
                if not client or type(wire) is not dict or not all(
                    wire.get(key) == getattr(client, key) for key in ("client_id", "grant_id", "conversation")
                ):
                    raise EntryError("forbidden", 403)
            action = payload["action"]
            body = {key: value for key, value in payload.items() if key not in {"action", "client"}}
            allowed, roles = self._rights(principal, client, check_personal=action in PERSONAL or action=="contract")
            if action not in allowed:
                raise EntryError("forbidden", 403)
            actor = self.access.reader(principal, client)
            if action == "contract":
                result = contract(allowed, actor, body)
            elif action == "source.pairing":
                if body:
                    raise EntryError("invalid_request")
                result = self.access.offer(principal, client)
            elif action == "stations.list":
                if body: raise EntryError("invalid_request")
                result = self.access.directory(principal.tenant_id)
            elif action == "source.binding.get":
                if body:
                    raise EntryError("invalid_request")
                result = self.access.binding(principal.tenant_id)
            elif action == "source.binding.set":
                result = self.access.change(principal.tenant_id, actor["actor_id"], body)
            elif action in SOURCE:
                if "station_ref" in body: raise EntryError("invalid_request")
                with self.access.bound_source(principal, client) as station:
                    station_actor=self.access.station_actor(principal.tenant_id,station)
                    result=self.store.invoke(action,body,tenant=principal.tenant_id,actor=station_actor,
                                             privileges=roles,station=station)
            else:
                result = self.store.invoke(action, body, tenant=principal.tenant_id, actor=actor, privileges=roles)
            return {"ok": True, "result": result, "error": None}
        except (ArchiveError, EntryError) as exc:
            return _reply_error(exc.code, exc.status_code)
        except (sqlite3.Error, OSError):
            return _reply_error("archive_unavailable", 503)

    def _personal_admin(self, principal):
        # The public identity provider is bound by the host to this invocation. Older supplies
        # omit the derived fact. Names stay closed if this live check is unavailable.
        service = self.identity_service
        if service is None:
            return False
        try:
            current=getattr(service,"current",None)
            row=current(principal) if callable(current) else service.request({"action":"current"})
        except Exception:
            return False
        return (type(row) is dict and row.get("personal_superadmin") is True
                and (row.get("tenant_id"),row.get("account_id"))==(principal.tenant_id,principal.account_id)
                and "platform:admin" in (row.get("permissions") or ()) and not row.get("disabled"))

    def _rights(self, principal, client, *,check_personal=False):
        if client and client.source_plugin == PLUGIN_ID:
            allowed = {"contract", "source.pairing"}
            if self.access.paired(principal,client):
                allowed |= SOURCE
            return allowed, {"source"}
        allowed, roles = {"contract", *READ}, {"read"}
        if client:
            allowed |= WORK
            roles.add("work")
        if "platform:admin" in principal.permissions:
            roles.update({"review", "manage"})
            allowed |= REVIEW | MANAGE
            if not client:
                allowed |= BINDING | {"scope.save", "review.followup"}
                if check_personal and self._personal_admin(principal):
                    allowed |= PERSONAL
                    roles.add("personal_identity")
        return allowed, roles


def create_plugin(context):
    return ArchivePlugin(context)
