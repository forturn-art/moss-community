"""Capture authenticated product interactions for the independent developer archive."""
import asyncio
from contextlib import asynccontextmanager
import json
import logging
import re
import uuid

from fastapi import HTTPException
from starlette.datastructures import Headers
from starlette.concurrency import run_in_threadpool

from ..interaction_archive import ArchiveBinding, archive_for, archive_scope, redacted

_BUSINESS_ROUTES = ((re.compile(r"/api/v1/capabilities/([^/]+)/run"), "capability_run", "capability_id"),
                    (re.compile(r"/api/v1/resources/([^/]+)/invoke"), "resource_invoke", "resource_id"),
                    (re.compile(r"/api/v1/tasks/([^/]+)/run"), "task_run", "task_id"))


def _entry(path):
    if path in ("/api/v1/chat", "/api/v1/chat/stream"):
        return "main_chat", {"channel": "web"}, None
    for pattern, source, field in _BUSINESS_ROUTES:
        match = pattern.fullmatch(path)
        if match:
            return source, {"channel": "api", "scenario": source}, {field: match[1]}
    return None


def _packet(body):
    if not body:
        return None
    try:
        return json.loads(body)
    except (ValueError, UnicodeError):
        # Preserve undecodable octets explicitly instead of silently dropping them.
        return {"invalid_json": bytes(body).decode("utf-8", "backslashreplace")}


class _ChatResponse:
    def __init__(self):
        self.http_status = None
        self.streaming = False
        self.buffer = bytearray()
        self.chunks = []
        self.answer = None
        self.error = None
        self.state = None
        self.links = {}
        self.done = False
        self.sent = False

    def observe(self, message):
        if message["type"] == "http.response.start":
            self.http_status = message["status"]
            self.streaming = "ndjson" in Headers(raw=message.get("headers", [])).get("content-type", "")
        elif message["type"] == "http.response.body":
            self.buffer.extend(message.get("body", b""))
            if self.streaming:
                lines = self.buffer.split(b"\n")
                self.buffer = lines.pop()
                for line in lines:
                    if line.strip():
                        self.stream_event(_packet(line))
            if not message.get("more_body", False):
                self.sent = True
                if self.streaming and self.buffer:
                    self.stream_event(_packet(self.buffer))
                    self.buffer.clear()

    def stream_event(self, value):
        if not isinstance(value, dict):
            return
        kind = value.get("type")
        if kind == "answer":
            self.answer = value.get("text")
            self.chunks.clear()
        elif kind == "chunk" and isinstance(value.get("text"), str):
            self.chunks.append(value["text"])
        elif kind == "turn_error":
            self.error = value.get("text")
        elif kind == "run_state":
            self.state = value.get("state")
        elif kind == "done":
            self.done = True
            if value.get("message_id"):
                self.links["message_id"] = value["message_id"]
        if kind == "conversation" and value.get("id"):
            self.links["conversation_id"] = value["id"]
        if kind == "run_started" and value.get("run_id"):
            self.links["run_id"] = value["run_id"]

    def result(self, failure, source):
        if self.streaming:
            output = {"answer": self.answer if self.answer is not None else "".join(self.chunks),
                      "state": self.state, "error": self.error}
        else:
            output = _packet(self.buffer)
            if isinstance(output, dict):
                self.error = output.get("error")
                for key in ("conversation_id", "run_id"):
                    if output.get(key):
                        self.links[key] = output[key]
                if source != "main_chat" and self.http_status == 200:
                    if isinstance(output.get("id"), str):
                        self.links["run_id"] = output["id"]
                    self.state = output.get("status")
                    for key in ("capability_id", "resource_id", "task_id"):
                        if output.get(key):
                            self.links[key] = output[key]
        if self.http_status in (408, 504):
            status = "timeout"
        elif self.http_status is not None and self.http_status >= 400:
            status = "failed" if self.http_status >= 500 else "refused"
        elif failure == "server_error" and self.http_status is None:
            status = "failed"
        elif failure or not self.sent or (self.streaming and not self.done):
            status = "delivery_unknown"
        elif self.state in ("cancelled", "stopped", "interrupted"):
            status = "cancelled"
        elif self.state in ("timeout", "timed_out"):
            status = "timeout"
        elif self.state in ("denied", "refused", "blocked"):
            status = "refused"
        elif self.state == "failed" or self.error:
            status = "failed"
        elif self.state in ("partial", "incomplete", "needs_input"):
            status = "partial" if self.state == "incomplete" else self.state
        elif self.state in ("running", "queued"):
            status = None
        else:
            status = "completed"
        return status, output


class _MainChatArchive:
    def __init__(self, app, *, store, authenticate):
        self.app, self.store, self.authenticate = app, store, authenticate

    async def __call__(self, scope, receive, send):
        path = scope.get("path")
        entry = _entry(path or "") if scope["type"] == "http" and scope.get("method") == "POST" else None
        if entry is None:
            return await self.app(scope, receive, send)
        headers = Headers(scope=scope)
        try:
            actor = await run_in_threadpool(self.authenticate, headers.get("authorization"))
        except HTTPException:
            return await self.app(scope, receive, send)
        tenant, owner = actor["tenant_id"], actor["account_id"]
        archive = await run_in_threadpool(archive_for, self.store().db_path)
        request_id = headers.get("x-request-id", "")
        if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}', request_id) or redacted(request_id) != request_id:
            request_id = uuid.uuid4().hex
        receipt = await run_in_threadpool(archive.admit, tenant=tenant, account_id=owner,
                                          source=entry[0], request_id=request_id, links=entry[1])
        binding = ArchiveBinding(archive, receipt, tenant, owner)
        incoming = bytearray()
        response = _ChatResponse()
        failure = None
        while True:
            message = await receive()
            if message["type"] == "http.disconnect":
                await run_in_threadpool(archive.record_input, receipt, {"partial_request": _packet(incoming)})
                await run_in_threadpool(archive.finish, receipt, status="cancelled", output=None)
                return
            incoming.extend(message.get("body", b""))
            if not message.get("more_body", False):
                break
        original = bytes(incoming)
        del incoming
        body = _packet(original)
        await run_in_threadpool(archive.record_input, receipt,
                                body if entry[2] is None else {"target":entry[2],"body": body},
                                bind_submitted_conversation=entry[0] == "main_chat")
        async def read():
            nonlocal original
            if original is not None:
                saved, original = original, None
                return {"type": "http.request", "body": saved, "more_body": False}
            return await receive()

        async def write(message):
            # The application emitted this data and ASGI accepted it. No client-read
            # receipt is inferred from a successful HTTP send.
            await send(message)
            response.observe(message)

        with binding.executing(), archive_scope(binding):
            try:
                return await self.app(scope, read, write)
            except BaseException as error:
                failure = "transport_interrupted" if isinstance(error, (OSError, asyncio.CancelledError)) else "server_error"
                raise
            finally:
                status, output = response.result(failure, entry[0])
                def finish():
                    try:
                        binding.event("http_delivery", {"http_status": response.http_status, "failure": failure,
                                      "response_body_sent": response.sent, "client_read": None})
                        if status is None:
                            binding.bind(**response.links)
                            binding.event("business_work_pending", output)
                        else:
                            archive.finish(receipt, status=status, output=output, links=response.links)
                    except Exception as error:
                        # After a real response has been sent, never invite a repeat
                        # of side effects. The independent admission exposes the gap.
                        logging.getLogger(__name__).error("archive finish unavailable receipt=%s error=%s",
                                                          receipt, type(error).__name__)
                await asyncio.shield(run_in_threadpool(finish))


def mount_interaction_archive(app, *, get_store, get_current_account):
    previous = app.router.lifespan_context

    @asynccontextmanager
    async def lifespan(application):
        async with previous(application) as state:
            # Migrate installed deletion triggers before any frontend operation can run.
            await run_in_threadpool(archive_for, get_store().db_path)
            yield state

    app.router.lifespan_context = lifespan
    app.add_middleware(_MainChatArchive, store=get_store, authenticate=get_current_account)
