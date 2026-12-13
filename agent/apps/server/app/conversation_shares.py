"""Platform-owned, immutable conversation snapshots delivered via public user-message."""
from __future__ import annotations

import hashlib
import json
import sqlite3
import threading
import uuid
from datetime import datetime, timezone

from fastapi import Depends, HTTPException, Request

from .api.request_models import ConversationShareRequest


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _dump(value) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


class ConversationShareStore:
    """Keep the snapshot and delivery receipt in the platform conversation database."""

    def __init__(self, db_path):
        self.db_path = str(db_path)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(self.db_path, check_same_thread=False, isolation_level=None)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("""CREATE TABLE IF NOT EXISTS conversation_share (
            id TEXT PRIMARY KEY, snapshot_id TEXT NOT NULL DEFAULT '', tenant_id TEXT NOT NULL,
            sender_id TEXT NOT NULL, conversation_id TEXT NOT NULL, request_id TEXT NOT NULL,
            request_hash TEXT NOT NULL, source_title TEXT NOT NULL, note TEXT NOT NULL DEFAULT '',
            recipients_json TEXT NOT NULL, messages_json TEXT NOT NULL,
            source_message_ids_json TEXT NOT NULL DEFAULT '[]', attachments_json TEXT NOT NULL,
            state TEXT NOT NULL, message_ids_json TEXT NOT NULL DEFAULT '[]',
            last_error TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
            UNIQUE(tenant_id,sender_id,request_id))""")
        columns = {row[1] for row in self._conn.execute("PRAGMA table_info(conversation_share)")}
        for name, definition in (
            ("snapshot_id", "TEXT NOT NULL DEFAULT ''"),
            ("source_message_ids_json", "TEXT NOT NULL DEFAULT '[]'"),
        ):
            if name not in columns:
                self._conn.execute(f"ALTER TABLE conversation_share ADD COLUMN {name} {definition}")
        self._conn.execute("UPDATE conversation_share SET snapshot_id=id WHERE snapshot_id=''")
        self._conn.execute("CREATE INDEX IF NOT EXISTS conversation_share_tenant ON conversation_share(tenant_id,id)")

    @staticmethod
    def _row(row):
        if row is None:
            return None
        value = dict(row)
        aliases = (
            ("recipients_json", "recipients"), ("messages_json", "messages"),
            ("source_message_ids_json", "message_ids"), ("attachments_json", "attachments"),
            ("message_ids_json", "delivery_message_ids"),
        )
        for key, target in aliases:
            try:
                value[target] = json.loads(value.pop(key))
            except (ValueError, TypeError):
                value[target] = []
        return value

    def prepare(self, *, tenant_id, sender_id, conversation_id, request_id,
                source_title, note, recipients, messages, attachments):
        recipient_ids = list(dict.fromkeys(recipients))
        source_message_ids = [str(message["id"]) for message in messages if message.get("id")]
        request_hash = hashlib.sha256(_dump({
            "conversation_id": conversation_id, "note": note, "recipients": recipient_ids,
        }).encode("utf-8")).hexdigest()
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                old = self._conn.execute(
                    "SELECT * FROM conversation_share WHERE tenant_id=? AND sender_id=? AND request_id=?",
                    (tenant_id, sender_id, request_id),
                ).fetchone()
                if old:
                    value = self._row(old)
                    if value["request_hash"] != request_hash:
                        raise ValueError("request_conflict")
                    self._conn.execute("COMMIT")
                    return value, True
                share_id, snapshot_id, now = uuid.uuid4().hex, uuid.uuid4().hex, _now()
                self._conn.execute("""INSERT INTO conversation_share
                    (id,snapshot_id,tenant_id,sender_id,conversation_id,request_id,request_hash,
                     source_title,note,recipients_json,messages_json,source_message_ids_json,
                     attachments_json,state,message_ids_json,last_error,created_at,updated_at)
                    VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,'pending','[]','',?,?)""",
                    (share_id, snapshot_id, tenant_id, sender_id, conversation_id, request_id,
                     request_hash, source_title, note, _dump(recipient_ids), _dump(messages),
                     _dump(source_message_ids), _dump(attachments), now, now))
                row = self._conn.execute("SELECT * FROM conversation_share WHERE id=?", (share_id,)).fetchone()
                self._conn.execute("COMMIT")
                return self._row(row), False
            except Exception:
                if self._conn.in_transaction:
                    self._conn.execute("ROLLBACK")
                raise

    def mark_sent(self, share_id: str, message_ids: list[str]):
        with self._lock:
            self._conn.execute("""UPDATE conversation_share SET state='sent',message_ids_json=?,
                last_error='',updated_at=? WHERE id=? AND state='pending'""",
                (_dump(message_ids), _now(), share_id))
            row = self._conn.execute("SELECT * FROM conversation_share WHERE id=?", (share_id,)).fetchone()
        return self._row(row)

    def mark_failed(self, share_id: str, error: str):
        with self._lock:
            self._conn.execute("UPDATE conversation_share SET last_error=?,updated_at=? WHERE id=? AND state='pending'",
                               (str(error)[:120], _now(), share_id))

    def get(self, share_id: str):
        with self._lock:
            row = self._conn.execute("SELECT * FROM conversation_share WHERE id=?", (share_id,)).fetchone()
        return self._row(row)

    def get_by_request(self, tenant_id: str, sender_id: str, request_id: str):
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM conversation_share WHERE tenant_id=? AND sender_id=? AND request_id=?",
                (tenant_id, sender_id, request_id),
            ).fetchone()
        return self._row(row)

    def get_authorized(self, share_id: str, tenant_id: str, account_id: str):
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM conversation_share WHERE id=? AND tenant_id=? AND state='sent'",
                (share_id, tenant_id),
            ).fetchone()
        value = self._row(row)
        if value is None or (value["sender_id"] != account_id and account_id not in value["recipients"]):
            return None
        return value


def _attachments_in(messages, file_store, tenant_id, sender_id):
    found = {}
    for message in messages:
        if message.get("role") != "user":
            continue
        values = message.get("attachments", [])
        if not isinstance(values, list):
            continue
        for item in values:
            if not isinstance(item, dict) or not isinstance(item.get("file_id"), str):
                continue
            fid = item["file_id"].strip()
            if not fid:
                continue
            record = file_store.get(fid)
            # The existing public file-share service grants per-recipient access only
            # to a file's owner. Refuse guessed, expired, foreign, or re-shared files.
            if (record is None or record.get("tenant") != tenant_id
                    or record.get("owner_account_id") != sender_id):
                raise HTTPException(status_code=404, detail="附件不存在或无权分享")
            found[fid] = {"file_id": fid, "name": str(item.get("name") or record.get("name") or "")}
    return list(found.values())


def create_handlers(*, get_share_store, get_conv_store, get_file_store,
                    get_tenant_store, get_audit_store, get_current_account,
                    get_host, principal_from):
    def _audit_rejected(acct, req, request, cid, reason):
        audit = get_audit_store()
        if audit is None:
            return False
        source_ip = ""
        if request is not None and request.client is not None:
            source_ip = str(request.client.host or "")[:64]
        obj = _dump({
            "request_id": req.request_id,
            "source_conversation_id": cid,
            "source_scope": "same_tenant_owned_conversation",
            "request_source_scope": "authenticated_api",
            "outcome": "rejected",
            "reason": reason,
        })
        key = f"conversation-share:rejected:{acct['tenant_id']}:{acct['account_id']}:{req.request_id}:{reason}"[:200]
        try:
            return bool(audit.record_once(
                key, "会话分享请求拒绝", "会话分享", obj,
                tenant=acct["tenant_id"], account=acct["account_id"], ip=source_ip,
            ))
        except Exception:
            return False

    def _reject(acct, req, request, cid, reason, status, detail):
        if not _audit_rejected(acct, req, request, cid, reason):
            raise HTTPException(status_code=503, detail="分享审计暂不可用，请稍后重试")
        raise HTTPException(status_code=status, detail=detail)

    def _audit_delivery_failure(row, acct, reason, request):
        audit = get_audit_store()
        if audit is None:
            return False
        source_ip = ""
        if request is not None and request.client is not None:
            source_ip = str(request.client.host or "")[:64]
        obj = _dump({
            "share_id": row["id"], "snapshot_id": row["snapshot_id"],
            "request_id": row["request_id"], "request_source_scope": "authenticated_api",
            "outcome": "delivery_failed", "reason": reason,
        })
        try:
            return bool(audit.record_once(
                f"conversation-share:{row['id']}:failed", "会话分享投递失败", "会话分享", obj,
                tenant=acct["tenant_id"], account=acct["account_id"], ip=source_ip,
            ))
        except Exception:
            return False

    def _fail_delivery(row, acct, store, reason, request):
        store.mark_failed(row["id"], reason)
        if not _audit_delivery_failure(row, acct, reason, request):
            raise HTTPException(status_code=503, detail="分享审计暂不可用，请稍后重试")
        if reason == "user_message_unavailable":
            raise HTTPException(status_code=503, detail="用户消息服务暂不可用，原分享可安全重试")
        raise HTTPException(status_code=502, detail="分享投递失败，原分享可安全重试")

    def _response(row, duplicate):
        # POST message_ids are the source conversation message IDs frozen into
        # this snapshot. The hosted user-message delivery ID is intentionally
        # separate and is exposed by the authorized read-only snapshot as
        # delivery_message_ids (and in the linked audit record).
        return {
            "ok": True,
            "share_id": row["id"],
            "snapshot_id": row["snapshot_id"],
            "message_ids": row["message_ids"],
            "duplicate": bool(duplicate),
            "delivery": "sent",
        }

    def share_conversation(cid: str, req: ConversationShareRequest, request: Request,
                           acct: dict = Depends(get_current_account)):
        recipients = list(dict.fromkeys(req.recipients))
        if len(recipients) != len(req.recipients):
            _reject(acct, req, request, cid, "duplicate_recipients", 422, "接收人不能重复")
        store = get_share_store()
        existing = store.get_by_request(acct["tenant_id"], acct["account_id"], req.request_id)
        request_hash = hashlib.sha256(_dump({
            "conversation_id": cid, "note": req.note.strip(), "recipients": recipients,
        }).encode("utf-8")).hexdigest()
        if existing is not None:
            if existing["request_hash"] != request_hash:
                _reject(acct, req, request, cid, "request_id_conflict", 409,
                        "该请求编号已用于不同的分享内容")
            if existing["state"] == "sent":
                return _response(existing, True)
            row, was_duplicate = existing, True
        else:
            conversation = get_conv_store().get(cid)
            if (conversation is None or conversation.get("tenant") != acct["tenant_id"]
                    or conversation.get("owner_account_id") != acct["account_id"]):
                _reject(acct, req, request, cid, "source_unavailable", 404, "会话不存在")
            tenant_store = get_tenant_store()
            for recipient_id in recipients:
                recipient = tenant_store.get_account(recipient_id)
                if (recipient is None or recipient.get("tenant_id") != acct["tenant_id"]
                        or recipient.get("status") != "active"):
                    _reject(acct, req, request, cid, "recipient_unavailable", 404, "接收人不存在")

            raw_messages = get_conv_store().messages(cid)
            snapshot_messages = []
            for message in raw_messages:
                if message.get("role") not in {"user", "assistant"}:
                    continue
                item = {key: message.get(key) for key in ("id", "role", "content", "created_at")}
                if message.get("role") == "user":
                    try:
                        meta = json.loads(message.get("meta") or "{}")
                    except (ValueError, TypeError):
                        meta = {}
                    attachments = meta.get("attachments", []) if isinstance(meta, dict) else []
                    if isinstance(attachments, list) and attachments:
                        item["attachments"] = attachments
                snapshot_messages.append(item)
            if not snapshot_messages:
                _reject(acct, req, request, cid, "empty_source", 409, "空会话不能分享")
            try:
                attachments = _attachments_in(
                    snapshot_messages, get_file_store(), acct["tenant_id"], acct["account_id"]
                )
            except HTTPException:
                _reject(acct, req, request, cid, "attachment_unavailable", 404,
                        "附件不存在或无权分享")
            try:
                row, was_duplicate = store.prepare(
                    tenant_id=acct["tenant_id"], sender_id=acct["account_id"], conversation_id=cid,
                    request_id=req.request_id, source_title=str(conversation.get("name") or "会话")[:160],
                    note=req.note.strip(), recipients=recipients, messages=snapshot_messages,
                    attachments=attachments,
                )
            except ValueError as exc:
                if str(exc) == "request_conflict":
                    _reject(acct, req, request, cid, "request_id_conflict", 409,
                            "该请求编号已用于不同的分享内容")
                raise
        if row["state"] == "sent":
            return _response(row, True)
        body_lines = [f"只读会话副本：{row['source_title']}"]
        if row["note"]:
            body_lines.extend(["", row["note"]])
        body_lines.extend(["", f"查看只读副本：?share={row['id']}"])
        payload = {
            "action": "send", "request_id": f"conversation-share-{row['id']}",
            "recipients": row["recipients"], "title": f"对话分享：{row['source_title']}",
            "body": "\n".join(body_lines), "attachments": row["attachments"],
        }
        try:
            host = get_host()
            if host is None or not callable(getattr(host, "call", None)):
                _fail_delivery(row, acct, store, "user_message_unavailable", request)
            delivery = host.call("user-message", "invoke", payload, principal_from(acct))
        except HTTPException:
            raise
        except Exception:
            _fail_delivery(row, acct, store, "user_message_unavailable", request)
        if not isinstance(delivery, dict) or delivery.get("ok") is not True or not delivery.get("message_id"):
            _fail_delivery(row, acct, store, "delivery_rejected", request)

        delivery_ids = [str(delivery["message_id"])]
        audit = get_audit_store()
        audit_object = _dump({"share_id": row["id"], "snapshot_id": row["snapshot_id"],
                              "request_id": row["request_id"], "conversation_id": cid,
                              "source_scope": "same_tenant_owned_conversation",
                              "request_source_scope": "authenticated_api",
                              "message_ids": row["message_ids"],
                              "delivery_message_ids": delivery_ids,
                              "recipient_ids": row["recipients"], "outcome": "sent"})
        try:
            recorded = audit is not None and audit.record_once(
                f"conversation-share:{row['id']}:sent", "分享会话只读副本", "会话分享", audit_object,
                tenant=acct["tenant_id"], account=acct["account_id"],
                ip=(str(request.client.host or "")[:64] if request and request.client else ""),
            )
        except Exception:
            recorded = False
        if not recorded:
            store.mark_failed(row["id"], "audit_unavailable")
            raise HTTPException(status_code=503, detail="分享审计暂不可用，请重试")
        sent = store.mark_sent(row["id"], delivery_ids)
        return _response(sent or row, was_duplicate or bool(delivery.get("duplicate")))

    def get_shared_conversation(share_id: str, acct: dict = Depends(get_current_account)):
        row = get_share_store().get_authorized(share_id, acct["tenant_id"], acct["account_id"])
        if row is None:
            raise HTTPException(status_code=404, detail="分享副本不存在")
        file_store = get_file_store()
        attachments = []
        for item in row["attachments"]:
            file_id = item.get("file_id") if isinstance(item, dict) else None
            record = file_store.get(file_id) if isinstance(file_id, str) else None
            if record is None or record.get("tenant") != acct["tenant_id"]:
                continue
            if (acct["account_id"] != row["sender_id"]
                    and acct["account_id"] not in file_store.shared_with(file_id)
                    and not record.get("shared")):
                continue
            attachments.append({
                "file_id": file_id,
                "name": str(item.get("name") or record.get("name") or ""),
                "open_url": f"/api/v1/files/{file_id}/open",
                "download_url": f"/api/v1/files/{file_id}/download",
            })
        return {
            "share_id": row["id"], "snapshot_id": row["snapshot_id"],
            "source_title": row["source_title"], "note": row["note"],
            "created_at": row["created_at"], "message_ids": row["message_ids"],
            "delivery": "sent", "delivery_message_ids": row["delivery_message_ids"],
            "messages": row["messages"], "attachments": attachments,
        }

    return {"share_conversation": share_conversation, "get_shared_conversation": get_shared_conversation}
