"""把配对业务源的匿名档案与处理回执同步到 FDE。"""
from __future__ import annotations

import argparse
from contextlib import closing, contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import stat
import sys
import time
import unicodedata
from urllib import error, parse, request
import uuid

from .interaction_archive_station import StationDirectory


class SyncError(RuntimeError):
    """A retryable or operator-actionable failure safe to print."""


def validate_origin(value: str) -> str:
    if (not isinstance(value, str) or any(char.isspace() or ord(char) < 32 for char in value)
            or any(char in value for char in ("?", "#", "\\", "%"))):
        raise ValueError("FDE 地址无效")
    url = parse.urlsplit(value)
    if (not url.hostname or url.port == 0 or url.username is not None or url.password is not None
            or url.query or url.fragment or url.path not in ("", "/")
            or not (url.scheme == "https" or (url.scheme == "http" and
                    url.hostname in ("localhost", "127.0.0.1", "::1")))):
        raise ValueError("FDE 需要 HTTPS 源地址；隔离开发可用本机回环地址")
    return value.rstrip("/")


def _private_json(path):
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as handle:
        meta = os.fstat(handle.fileno())
        if not stat.S_ISREG(meta.st_mode) or meta.st_mode & 0o077 or meta.st_size > 16384:
            raise ValueError("配置和凭据须为本机私有小文件")
        data = json.load(handle)
    if not isinstance(data, dict):
        raise ValueError("配置格式无效")
    return data


class _NoRedirect(request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def _remote(origin, token):
    if not isinstance(token, str) or not token or not token.isascii() or any(c.isspace() for c in token):
        raise ValueError("站间凭据无效")
    opener = request.build_opener(_NoRedirect(), request.ProxyHandler({}))
    endpoint = origin + "/api/v1/hosted-plugins/fde-interaction-archive/invoke"

    def invoke(action, payload):
        body = json.dumps({"action": action, **payload}, ensure_ascii=False).encode()
        req = request.Request(endpoint, data=body, headers={"Content-Type": "application/json",
                              "Authorization": "Bearer " + token}, method="POST")
        try:
            with opener.open(req, timeout=20) as response:
                encoded = response.read(2_000_001)
            if len(encoded) > 2_000_000:
                raise SyncError("FDE 响应超出页大小")
            reply = json.loads(encoded)
        except error.HTTPError as exc:
            exc.close()
            raise SyncError(f"FDE 返回 HTTP {exc.code}") from None
        except (OSError, ValueError):
            raise SyncError("FDE 连接或响应无效") from None
        if not isinstance(reply, dict) or reply.get("ok") is not True or not isinstance(reply.get("result"), dict):
            raise SyncError("FDE 未确认请求")
        return reply["result"]

    return invoke


def _request_id(parts):
    value = json.dumps(parts, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return str(uuid.uuid5(uuid.NAMESPACE_URL, value))


_CONTENT_PAGE_CHARS = 16384
_CONTENT_LABELS = {
    "question": "用户", "answer": "助手", "partial_answer": "已记录的部分答复",
    "prepared_reply": "准备发送的答复", "memory_candidate": "记忆候选",
    "memory_change": "已保存的记忆", "memory_used": "本轮实际使用的记忆", "memory_version": "记忆版本",
}
_EVIDENCE_GAPS = {
    "retained_messages_only": "来源为留存聊天消息，模型调用、记忆使用和送达情况没有随这些消息记录。",
    "input_not_recorded": "未采集用户提问", "answer_not_recorded": "未采集实际答复",
    "memory_document_not_recorded": "未采集记忆文档", "memory_write_not_verified": "未取得记忆写入回执",
    "memory_evidence_not_recorded": "未采集可核对的记忆依据", "source_turn_not_located": "未定位到原始对话轮次",
    "archive_purged": "后台档案已清理", "turn_incomplete": "本轮未完整结束",
    "text_withheld": "部分内容无法安全去名", "unsupported_source": "该来源没有可用的问答或记忆正文",
}
_WIRE_IDENTIFIERS = re.compile(
    r"(?P<anonymous>(?-i:(?<![a-zA-Z0-9_])(?:ia_|bot_|prj_|case_|rel_)[0-9a-f]{32}(?![a-zA-Z0-9_])))"
    r"|(?<![0-9])(?:\+?1[- ]?)?\(?[0-9]{3}\)?[- .][0-9]{3}[- .][0-9]{4}(?![0-9])"
    r"|(?<![0-9])(?:\+?86[-\s]?)?1[3-9][0-9][- ]?[0-9]{4}[- ]?[0-9]{4}(?![0-9])"
    r"|(?<![0-9])0[0-9]{2,3}[- ][0-9]{7,8}(?![0-9])|\+[0-9](?:[\s().-]*[0-9]){7,14}"
    r"|(?<![0-9])[0-9]{11,18}[xX]?(?![0-9])"
    r"|[\w.+%-]+@[\w.-]+\.[a-z]{2,}|(?<![a-z0-9])@[a-z][a-z0-9_.-]{2,}"
    r"|(?:mailto:|tel:|https?://|www\.)[^\s<>]*"
    r"|(?:account(?:[_ -]?id)?|user(?:name|[_ -]?id)?|login|qq|账号(?:编号|标识|ID)?|账户(?:编号|标识|ID)?|"
    r"微信号|手机号|联系电话|邮箱|联系方式)\s*[:=]\s*[\w+.-]{2,}"
    r"|(?<![a-z])(?:acct|account|uid|user)[_-][a-z0-9][a-z0-9_-]{2,}"
    r"|[^\s<>《》〔〕]+\.(?:pdf|docx?|xlsx?|pptx?|csv|png|jpe?g|zip)(?![a-z0-9])", re.IGNORECASE
)


def _wire_text(text):
    # Only apply the final transport mask when the archive reader would recognize
    # a residual contact or account reference, preserving pre-existing page bytes.
    normalized = unicodedata.normalize("NFKC", text)
    masked = _WIRE_IDENTIFIERS.sub(
        lambda match: match.group() if match.lastgroup == "anonymous" else "〔标识〕", normalized
    )
    return text if masked == normalized else masked


def _anonymous_text(projection):
    parts = []
    for row in projection["rows"]:
        if row.get("role") not in {"user", "assistant", "memory"} or not isinstance(row.get("text"), str):
            raise SyncError("源端档案正文格式无效")
        if row["text"]:
            label = _CONTENT_LABELS.get(row.get("kind"), "档案记录")
            speaker = row.get("speaker")
            if row["role"] == "assistant" and type(speaker) is int and speaker > 0:
                label = f"Bot {speaker}"
            parts.append(label + "\n" + _wire_text(row["text"]))
    refs = [ref for ref in projection.get("source_refs", []) if isinstance(ref, str) and re.fullmatch(r"ia_[0-9a-f]{32}", ref)]
    if refs:
        parts.append("关联档案\n" + "\n".join(dict.fromkeys(refs)))
    gaps = [_EVIDENCE_GAPS[gap] for gap in projection.get("gaps", []) if gap in _EVIDENCE_GAPS]
    if gaps:
        parts.append("记录说明\n" + "\n".join(dict.fromkeys(gaps)))
    return "\n\n".join(parts)


def _legacy_index(item):
    visible = {key: value for key, value in item.items() if key not in {"sample_withdrawn", "content_privacy_revision"}}
    if item.get("sample_withdrawn"):
        visible["withdrawn"] = True
    return visible


class ArchiveSync:
    """Checkpoints and outstanding owner-view receipts live next to the source records."""

    def __init__(self, *, source, invoke, db_path, tenant, origin, binding="", station_ref="",
                 actions=(), include_history=True):
        self.source = source
        self.invoke = invoke
        self.db_path = db_path
        self.tenant = tenant
        self.pair = _request_id([tenant, origin, station_ref or binding])
        self.origin, self.binding, self.station_ref = origin, binding, station_ref
        self.directory = StationDirectory(self._db, self.pair) if tenant is None else None
        self.members = {}
        self.actions = frozenset(actions)
        if type(include_history) is not bool:
            raise ValueError("历史档案范围需要布尔值")
        self.include_history = True  # Both boolean values from earlier pair files now share the complete scope.
        self.feed_pair = (_request_id([self.pair, "anonymous-content-v1", True])
                          if "source.content.put" in self.actions else self.pair)
        self.former_new_only = _request_id([self.pair, "anonymous-content-v1", False])
        with self._db() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS interaction_sync_checkpoint (
                    pair TEXT PRIMARY KEY, cursor INTEGER NOT NULL);
                CREATE TABLE IF NOT EXISTS interaction_sync_receipt (
                    pair TEXT NOT NULL, dispatch_id TEXT NOT NULL, source_ref TEXT NOT NULL,
                    conclusion_id TEXT NOT NULL, revision INTEGER NOT NULL, version INTEGER NOT NULL,
                    checked INTEGER NOT NULL DEFAULT 0, confirmed INTEGER NOT NULL DEFAULT 0,
                    PRIMARY KEY(pair,dispatch_id));
            """)
            if tenant is not None and station_ref and binding:
                # The first candidate indexed progress by concrete grant. Adopt its exact
                # cursor and undelivered view receipts when this same grant proves its station.
                former = _request_id([tenant, origin, binding])
                if former != self.pair:
                    checkpoints = [(former,self.pair)]
                    for historical in (False,True):
                        checkpoints.append((_request_id([former,"anonymous-content-v1",historical]),
                                            _request_id([self.pair,"anonymous-content-v1",historical])))
                    for previous,current in checkpoints:
                        db.execute("INSERT INTO interaction_sync_checkpoint SELECT ?,cursor FROM "
                                   "interaction_sync_checkpoint WHERE pair=? ON CONFLICT(pair) DO UPDATE "
                                   "SET cursor=max(cursor,excluded.cursor)",(current,previous))
                        db.execute("DELETE FROM interaction_sync_checkpoint WHERE pair=?",(previous,))
                    db.execute("INSERT OR IGNORE INTO interaction_sync_receipt SELECT ?,dispatch_id,"
                               "source_ref,conclusion_id,revision,version,checked,confirmed FROM "
                               "interaction_sync_receipt WHERE pair=?",(self.pair,former))
                    db.execute("DELETE FROM interaction_sync_receipt WHERE pair=?", (former,))

    @contextmanager
    def _db(self):
        db = sqlite3.connect(self.db_path, timeout=5)
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()

    def _member(self, tenant):
        if tenant == self.tenant:
            return self
        if tenant not in self.members:
            self.members[tenant] = ArchiveSync(source=self.source, invoke=self.invoke, db_path=self.db_path,
                                              tenant=tenant, origin=self.origin, binding=self.binding,
                                              station_ref=self.station_ref, actions=self.actions)
        return self.members[tenant]

    def _publish(self, limit, max_pages):
        with self._db() as db:
            positions = dict(db.execute("SELECT pair,cursor FROM interaction_sync_checkpoint WHERE pair IN (?,?)",
                                        (self.feed_pair,self.former_new_only)))
        cursor = positions.get(self.feed_pair,0)
        new_only_through = positions.get(self.former_new_only,0) if "source.content.put" in self.actions else 0
        count = 0
        for _ in range(max_pages):
            recovering = cursor<new_only_through
            scope = {"historical_through":new_only_through} if recovering else {}
            page = self.source.review_changes(tenant=self.tenant, after=cursor, limit=limit, **scope)
            items, next_cursor = page["items"], page["next_cursor"]
            if (type(next_cursor) is not int or next_cursor < cursor or ((items or page["has_more"] or recovering) and next_cursor==cursor)
                    or recovering and next_cursor>new_only_through):
                raise SyncError("源端变更游标未推进")
            if items:
                outgoing = items
                if "source.content.put" not in self.actions:
                    # Original stations treat a withdrawn voluntary sample as a tombstone.
                    outgoing = [_legacy_index(item) for item in items]
                response = self.invoke("source.ingest", {"items": outgoing, "request_id":
                    _request_id([self.pair, "ingest", cursor, next_cursor, outgoing])})
                confirmed = response.get("items")
                expected = [(item["source_ref"], item["version"]) for item in items]
                if not isinstance(confirmed, list) or [
                    (item.get("source_ref"), item.get("version")) for item in confirmed if isinstance(item, dict)
                ] != expected or len(confirmed) != len(expected):
                    raise SyncError("FDE 未逐项确认来源版本")
                if "source.content.put" in self.actions:
                    for item, ack in zip(items, confirmed):
                        if not item.get("withdrawn") and ack.get("disposition") not in {"purged", "superseded", "withdrawn"}:
                            self._publish_content(item["source_ref"], item["version"])
                count += len(items)
            if next_cursor != cursor:
                with self._db() as db:
                    db.execute("INSERT INTO interaction_sync_checkpoint(pair,cursor) VALUES(?,?) "
                               "ON CONFLICT(pair) DO UPDATE SET cursor=max(cursor,excluded.cursor)",
                               (self.feed_pair, next_cursor))
                cursor = next_cursor
            if not recovering and not page["has_more"]:
                break
        return count

    def _publish_content(self, source_ref, version):
        source = {"tenant": self.tenant, "source_ref": source_ref}
        try:
            record = self.source.review_content(**source, version=version)
        except ValueError as exc:
            if str(exc) == "stale_source_version":
                return  # The current version has its own newer index cursor.
            raise
        if record is None:
            return
        if (record.get("source_ref") != source_ref or record.get("version") != version
                or record.get("availability") not in {"available", "partial", "unavailable"}):
            raise SyncError("源端正文与档案版本不匹配")
        text = _anonymous_text(record)
        digest = hashlib.sha256(text.encode()).hexdigest()
        total = max(1, (len(text) + _CONTENT_PAGE_CHARS - 1) // _CONTENT_PAGE_CHARS)
        for index in range(total):
            keys = {"source_ref": source_ref, "version": version, "digest": digest, "index": index, "total": total}
            start = index * _CONTENT_PAGE_CHARS
            ack = self.invoke("source.content.put", {
                **keys, "request_id": _request_id([self.pair, "content", keys]), "availability": record["availability"],
                "text": text[start:start + _CONTENT_PAGE_CHARS]})
            if any(ack.get(key) != value for key, value in keys.items()):
                raise SyncError("FDE 正文分片回执与本次发送不匹配")
            if ack.get("disposition") in {"purged", "superseded", "withdrawn"}:
                return
            if ack.get("availability") != record["availability"] or (index + 1 == total and ack.get("complete") is not True):
                raise SyncError("FDE 尚未确认完整档案正文")

    def _answer_identity_requests(self, limit):
        tickets = self.invoke("source.identity.pending", {"limit": limit}).get("items")
        if not isinstance(tickets, list) or len(tickets) > limit:
            raise SyncError("FDE 查名请求列表无效")
        for item in tickets:
            ticket = item.get("ticket_id") if isinstance(item, dict) else None
            alias = item.get("anonymous_id") if isinstance(item, dict) else None
            if (not isinstance(ticket, str) or not re.fullmatch(r"[A-Za-z0-9_-]{12,96}", ticket)
                    or not isinstance(alias, str) or not re.fullmatch(r"U-[0-9A-F]{8}", alias)):
                raise SyncError("FDE 查名请求编号无效")
            tenant = self.directory.owner_of_alias(alias) if self.directory else self.tenant
            name = self.source.lookup_registered_name(tenant=tenant, anonymous_id=alias) if tenant is not None else None
            ack = self.invoke("source.identity.answer", {"ticket_id": ticket, "registered_name": name,
                              "request_id": _request_id([self.pair, "identity", ticket])})
            if ack.get("ticket_id") != ticket or ack.get("accepted") is not True:
                raise SyncError("FDE 未确认本次查名应答")

    def _ack(self, item, status, *, source_receipt=None):
        dispatch = item["dispatch_id"]
        payload = {"dispatch_id": dispatch, "status": status,
                   "request_id": _request_id([self.pair, dispatch, status])}
        if status == "received" and source_receipt is not None:
            reviewed = source_receipt.get("review_detail")
            if reviewed is not None:
                if not isinstance(reviewed, str) or len(reviewed) > 600:
                    raise SyncError("源端未返回可用的匿名结论详情")
                payload["review_detail"] = reviewed
        result = self.invoke("outbox.ack", payload)
        allowed = {"received", "viewed"} if status == "received" else {status}
        if (result.get("dispatch_id") != dispatch or result.get("delivery_state") not in allowed or
                any(result.get(key) != item[key] for key in ("source_ref", "version", "conclusion_id", "revision"))):
            raise SyncError("FDE 回传确认与来源不匹配")

    def _deliver(self, item):
        if self.directory:
            tenant = self.directory.owner_of_source(item["source_ref"])
            if tenant is None:
                raise SyncError("本站没有对应来源，结论仍待确认")
            return self._member(tenant)._deliver(item)
        fields = {key: item[key] for key in ("source_ref", "version", "conclusion_id", "revision", "status", "summary")}
        fields.update({key: item[key] for key in ("proposal", "example", "detail_draft") if item.get(key) is not None})
        try:
            receipt = self.source.receive_review(tenant=self.tenant, **fields)
        except ValueError as exc:
            if str(exc) == "stale_review_revision":
                self._ack(item, "stale")
                return False
            self._ack(item, "failed")
            raise SyncError("源端未能保存该条结论修订") from None
        if receipt is None:
            self._ack(item, "failed")
            raise SyncError("来源不可用，该条回传保留待核")
        keys = ("source_ref", "version", "conclusion_id", "revision")
        if (any(receipt.get(key) != item[key] for key in keys) or not receipt.get("receipt_id")
                or receipt.get("received_at") is None):
            raise SyncError("源端尚未确认收到结论")
        if "detail_draft" in fields and not isinstance(receipt.get("review_detail"), str):
            raise SyncError("源端尚未完成结论详情去名")
        with self._db() as db:
            db.execute("INSERT OR IGNORE INTO interaction_sync_receipt"
                       "(pair,dispatch_id,source_ref,version,conclusion_id,revision) VALUES(?,?,?,?,?,?)",
                       (self.pair, item["dispatch_id"], *(item[k] for k in keys)))
        self._ack(item, "received", source_receipt=receipt)
        with self._db() as db:
            db.execute("UPDATE interaction_sync_receipt SET confirmed=1 WHERE pair=? AND dispatch_id=?",
                       (self.pair, item["dispatch_id"]))
        return True

    def _views(self, limit):
        with self._db() as db:
            rows = db.execute("SELECT * FROM interaction_sync_receipt WHERE pair=? "
                              "ORDER BY checked,dispatch_id LIMIT ?", (self.pair, limit)).fetchall()
        viewed = 0
        for item in rows:
            receipt = self.source.review_receipt(tenant=self.tenant, **{
                k: item[k] for k in ("source_ref", "conclusion_id", "revision")})
            if receipt is not None:
                if any(receipt.get(k) != item[k] for k in ("source_ref", "version", "conclusion_id", "revision")):
                    raise SyncError("源端查看回执与修订不匹配")
                if not item["confirmed"]:
                    self._ack(item, "received", source_receipt=receipt)
                if receipt.get("viewed_at") is None:
                    with self._db() as db:
                        db.execute("UPDATE interaction_sync_receipt SET checked=?,confirmed=1 "
                                   "WHERE pair=? AND dispatch_id=?", (time.time_ns(), self.pair, item["dispatch_id"]))
                    continue
                self._ack(item, "viewed")
                viewed += 1
            # A locally purged durable receipt cannot establish a user view.
            with self._db() as db:
                db.execute("DELETE FROM interaction_sync_receipt WHERE pair=? AND dispatch_id=?",
                           (self.pair, item["dispatch_id"]))
        return viewed

    def _publish_tenant(self, limit, max_pages):
        restore = getattr(self.source,"backfill_retained_messages",None)
        if "source.content.put" in self.actions and restore is not None:
            for _ in range(max_pages):
                if not restore(tenant=self.tenant,limit=limit):
                    break
        return self._publish(limit, max_pages)

    def _receive_pending(self, limit, max_pages):
        received = 0
        first_error = None
        after = None
        for _ in range(max_pages):
            query = {"limit": limit}
            if after is not None:
                query["after"] = after
            page = self.invoke("outbox.list", query)
            for item in page["items"]:
                try:
                    received += int(self._deliver(item))
                except (SyncError, sqlite3.Error) as exc:
                    # A single unavailable origin must not block other owners' feedback.
                    if first_error is None:
                        first_error = exc
            if not page["has_more"]:
                break
            next_cursor = page.get("next_cursor")
            if next_cursor is None or next_cursor == after:
                raise SyncError("FDE 回传游标未推进")
            after = next_cursor
        return received, first_error

    def run_once(self, *, limit=50, max_pages=10, tenant_limit=25):
        if not all(type(size) is int and 1 <= size <= 100 for size in (limit,max_pages,tenant_limit)):
            raise ValueError("同步页数或大小无效")
        self.members.clear()
        if {"source.identity.pending", "source.identity.answer"} <= self.actions:
            self._answer_identity_requests(limit)
        tenants = self.directory.window(tenant_limit) if self.directory else [self.tenant]
        sent, viewed, first_error = 0, 0, None
        for tenant in tenants:
            try:
                sent += self._member(tenant)._publish_tenant(limit, max_pages)
            except (SyncError, sqlite3.Error, ValueError) as exc:
                first_error = first_error or exc
        received, delivery_error = self._receive_pending(limit, max_pages)
        for tenant in tenants:
            try:
                viewed += self._member(tenant)._views(limit)
            except (SyncError, sqlite3.Error, ValueError) as exc:
                first_error = first_error or exc
        if self.directory and tenants:
            self.directory.advance(tenants[-1])
        first_error = first_error or delivery_error
        if first_error is not None:
            raise first_error
        counters = {"source_versions": sent, "received": received, "viewed": viewed}
        if self.directory:
            counters["tenants_checked"] = len(tenants)
        return counters


def _connection(config_path, config):
    if "fde_connection_file" in config:
        connection_path = Path(config_path).parent / config["fde_connection_file"]
        origin = validate_origin(_private_json(connection_path)["origin"])
        if "origin" in config and validate_origin(config["origin"]) != origin:
            raise ValueError("档案目标与现有 FDE 对接不一致")
    else:
        origin = validate_origin(config["origin"])
    credential_path = Path(config_path).parent / config["credential_file"]
    credential = _private_json(credential_path)
    if credential.get("server") != origin:
        raise ValueError("站间凭据绑定了其他 FDE 地址")
    return origin, _remote(origin, credential["token"])


def _source_database(config):
    if "source_data_dir" in config:
        directory = config["source_data_dir"]
        if not isinstance(directory, str) or not Path(directory).is_absolute():
            raise ValueError("正式业务源需要明确指定现有数据目录的绝对路径")
        path = Path(directory).resolve() / "capabilities.db"
        tenant = None
    else:
        # Older explicitly scoped pair files may still be used by isolated
        # installations. They never promote an implicit workspace to an entire source.
        from .store_base import DB_PATH
        path, tenant = Path(DB_PATH), config.get("tenant")
        if not isinstance(tenant, str) or not 0 < len(tenant.strip()) <= 256:
            raise ValueError("选择整个正式业务源需在配置中指定 source_data_dir")
    if not path.is_file():
        raise ValueError("找不到当前 DSH 源数据库")
    if tenant is None:
        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
            accounts = {row[1] for row in db.execute("PRAGMA table_info(account)")}
            tables = {row[0] for row in db.execute("SELECT name FROM sqlite_schema WHERE type='table' "
                                                   "AND name IN ('tenant','conversation','interaction_admission')")}
        if not {"id","tenant_id"} <= accounts or not tables:
            raise ValueError("指定目录缺少可核实的 DSH 租户和归档来源")
    return path, tenant


def offer_pairing(config_path):
    config = _private_json(config_path)
    _, tenant = _source_database(config)
    _, invoke = _connection(config_path, config)
    result = invoke("source.pairing", {})
    for key, prefix in (("binding_code", "S"),("station_ref", "F")):
        value = result.get(key)
        if not isinstance(value, str) or not re.fullmatch(prefix+"-[A-F0-9]{24}", value):
            raise SyncError("FDE 未返回有效的源站配对信息")
    if tenant is None and result.get("station_scoped") is not True:
        raise SyncError("FDE 未声明独立 AAP 站点配对")
    return {key:result[key] for key in ("binding_code","station_ref")}


def configured_sync(config_path):
    from .interaction_archive import archive_for

    config = _private_json(config_path)
    path, tenant = _source_database(config)
    include_history = config.get("include_history", True)
    binding = config.get("binding_code")
    if type(include_history) is not bool:
        raise ValueError("历史档案范围需要布尔值")
    if not isinstance(binding, str) or not 0 < len(binding.strip()) <= 256:
        raise ValueError("需要已由 FDE 确认的配对码")
    expected_station = config.get("station_ref")
    if tenant is None and (not isinstance(expected_station, str) or
                           not re.fullmatch(r"F-[A-F0-9]{24}",expected_station)):
        raise ValueError("整个 AAP 供档须指定 FDE 已确认的 station_ref")
    origin, invoke = _connection(config_path, config)
    pairing = invoke("source.pairing", {})
    if pairing.get("binding_code") != binding:
        raise SyncError("当前机器凭据与配置的配对不一致")
    station = pairing.get("station_ref")
    if not isinstance(station, str) or not re.fullmatch(r"F-[A-F0-9]{24}",station):
        raise SyncError("FDE 尚未确认稳定的站点编号")
    if "station_ref" in config and config["station_ref"] != station:
        raise SyncError("当前机器的接收站点编号与本 AAP 配置不符")
    station_scoped = pairing.get("station_scoped") is True
    if tenant is None and not station_scoped:
        raise SyncError("FDE 未声明独立 AAP 站点配对")

    def station_invoke(action, payload):
        result = invoke(action, payload)
        check_station = "station_ref" in result or (station_scoped and action != "contract")
        if check_station and result.get("station_ref") != station:
            raise SyncError("FDE 此项回执缺少本 AAP 的站点归属")
        return result

    actions = station_invoke("contract", {}).get("actions")
    if not isinstance(actions, list) or not all(isinstance(action, str) for action in actions):
        raise SyncError("FDE 站间接口声明无效")
    required = {"source.ingest","source.content.put","source.identity.pending","source.identity.answer",
                "outbox.list","outbox.ack"}
    if tenant is None and not required.issubset(actions):
        raise SyncError("FDE 尚未为该机器配对开放完整供档、查名和回传")
    return ArchiveSync(source=archive_for(path), db_path=path, tenant=tenant,
                       origin=origin, binding=binding, station_ref=station, invoke=station_invoke,
                       actions=actions, include_history=include_history)


def main(argv=None):
    parser = argparse.ArgumentParser(description="同步已配对业务源的匿名档案及处理回执")
    parser.add_argument("--config", type=Path, required=True)
    operation = parser.add_mutually_exclusive_group()
    operation.add_argument("--interval", type=int, default=0, help="轮询间隔秒数，默认只同步一次")
    operation.add_argument("--pairing", action="store_true", help="仅向 FDE 登记机器配对候选并输出配对码")
    args = parser.parse_args(argv)
    if args.interval and args.interval < 5:
        parser.error("间隔至少 5 秒")
    while True:
        try:
            result = offer_pairing(args.config) if args.pairing else configured_sync(args.config).run_once()
            print(json.dumps(result), flush=True)
        except (SyncError, ValueError, KeyError, OSError, sqlite3.Error) as exc:
            print(str(exc) if isinstance(exc, SyncError) else "源端配对配置、响应或存储不可用",
                  file=sys.stderr, flush=True)
            if not args.interval:
                return 1
        if not args.interval:
            return 0
        time.sleep(args.interval)


if __name__ == "__main__":
    raise SystemExit(main())
