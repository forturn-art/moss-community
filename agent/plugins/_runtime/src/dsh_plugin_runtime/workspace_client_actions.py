"""Foreground-only original-page client action leases. No localhost access on server."""

import asyncio
from dataclasses import dataclass, field
import hashlib
import json
import secrets
import threading
import time


class ClientActionRejected(ValueError):
    def __init__(self, status=403):
        self.status = status


@dataclass
class Page:
    key: str = field(default_factory=lambda: secrets.token_hex(32), repr=False)
    seen: float = 0
    available: bool = False
    messages: dict = field(default_factory=dict, repr=False)
    calls: dict = field(default_factory=dict, repr=False)


class WorkspaceClientActions:
    def __init__(self, gateway, factory):
        self.gateway, self.factory = gateway, factory
        self.pages = (
            {}
        )  # keyed by the actual original Mount, never a user-provided account/device

    def page(self, mount):
        return self.pages.setdefault(mount, Page())

    def present(self, mount):
        page = self.page(mount)
        return (
            self.factory is not None
            and page.available
            and time.monotonic() - page.seen < 12
        )

    def bind_message(self, mount, method, path, body):
        if method != "POST" or path != "/api/bot" or not self.present(mount):
            return
        try:
            value = json.loads(body)
            p = value["payload"]
            if (
                value["endpoint"] != "send-content"
                or not isinstance(p["requestId"], str)
                or not 1 <= len(p["requestId"]) <= 160
                or not isinstance(p["botId"], str)
                or not 1 <= len(p["botId"]) <= 160
            ):
                return
        except (ValueError, TypeError, KeyError):
            return
        page = self.page(mount)
        now = time.monotonic()
        page.messages = {k: v for k, v in page.messages.items() if v["expires"] > now}
        page.calls = {
            k: c
            for k, c in page.calls.items()
            if not c["future"].done() or c["scope"][1] in page.messages
        }
        if len(page.messages) >= 32:
            return
        # Repeated submission never reassigns a prior message to a new Bot/session.
        page.messages.setdefault(
            p["requestId"], {"bot": p["botId"], "session": None, "expires": now + 600}
        )

    @staticmethod
    def scope(params):
        expected = {"turn", "session_id", "request_id", "bot_id"}
        if not expected <= set(params) or any(
            not isinstance(params[k], str) or not 1 <= len(params[k]) <= 160
            for k in expected
        ):
            raise ClientActionRejected(400)
        return tuple(params[k] for k in ("session_id", "request_id", "turn"))

    def origin(self, mount, params):
        if not self.present(mount):
            raise ClientActionRejected(409)
        self.scope(params)
        row = self.page(mount).messages.get(params["request_id"])
        if (
            not row
            or row["expires"] <= time.monotonic()
            or row["bot"] != params["bot_id"]
            or row["session"] not in (None, params["session_id"])
        ):
            raise ClientActionRejected(404)
        row["session"] = params["session_id"]
        return row

    async def callback(self, mount, action, params, receive):
        # Only the real foreground Mount enters here; IM/background authorities are rejected by caller.
        self.origin(mount, params)
        account = []
        if not await self.gateway._valid(mount, checked_account=account):
            raise ClientActionRejected(401)
        (account,) = account
        scope = self.scope(params)
        conversation = (
            "bot-client-action:"
            + hashlib.sha256(
                json.dumps(scope, separators=(",", ":")).encode()
                + mount.capability.encode()
            ).hexdigest()
        )
        cancel = threading.Event()
        session = self.factory(account, conversation, cancel, mount.binding.plugin_id)
        base = {"turn", "session_id", "request_id", "bot_id"}
        if action == "computer_catalog":
            if set(params) != base:
                raise ClientActionRejected(400)
            return await asyncio.to_thread(session.catalog)
        if action != "computer_execute" or set(params) != base | {
            "call_id",
            "name",
            "args",
        }:
            raise ClientActionRejected(400)
        if (
            not isinstance(params["call_id"], str)
            or not 1 <= len(params["call_id"]) <= 160
            or not isinstance(params["name"], str)
            or not 1 <= len(params["name"]) <= 160
            or not isinstance(params["args"], dict)
            or len(json.dumps(params["args"], ensure_ascii=False).encode()) > 18000
        ):
            raise ClientActionRejected(400)
        page = self.page(mount)
        key = (*scope, params["call_id"])
        fingerprint = hashlib.sha256(
            json.dumps(params["args"], sort_keys=True).encode()
        ).hexdigest()
        old = page.calls.get(key)
        if old:
            if old["fingerprint"] != fingerprint:
                raise ClientActionRejected(409)
            return await self.wait(mount, old, receive)
        if len(page.calls) >= 32:
            raise ClientActionRejected(429)
        provider = session.provider(params["name"], params["args"])
        call = {
            "id": secrets.token_hex(16),
            "fingerprint": fingerprint,
            "state": "preparing",
            "provider": provider,
            "cancel": cancel,
            "future": asyncio.get_running_loop().create_future(),
            "scope": scope,
            "summary": "",
            "requires_confirmation": True,
            "operation": provider.operation,
            "expires": time.monotonic() + 120,
            "ticket": None,
        }
        page.calls[key] = call
        try:
            prepared = await asyncio.to_thread(provider.prepare)
            call.update(
                state="prepared",
                summary=prepared["client_action"]["summary"],
                requires_confirmation=prepared["client_action"][
                    "requires_confirmation"
                ],
                operation=provider.operation,
            )
        except Exception:
            self.finish(
                call,
                {
                    "ok": False,
                    "result": {
                        "outcome": "unavailable",
                        "reason": "provider_rejected",
                        "content_trust": "untrusted_local_observation",
                    },
                },
            )
        return await self.wait(mount, call, receive)

    def finish(self, call, result):
        call["state"] = "closed"
        call["ticket"] = None
        call["operation"] = None
        if not call["future"].done():
            call["future"].set_result(result)

    async def wait(self, mount, call, receive):
        disconnected = asyncio.create_task(receive())
        try:
            while not call["future"].done():
                if (
                    not self.gateway._live(mount)
                    or not self.present(mount)
                    or call["expires"] <= time.monotonic()
                    or disconnected.done()
                    and disconnected.result().get("type") == "http.disconnect"
                ):
                    outcome = (
                        "unknown"
                        if call["state"] in ("claimed", "projecting")
                        else "unavailable"
                    )
                    self.finish(
                        call,
                        {
                            "ok": False,
                            "result": {
                                "outcome": outcome,
                                "reason": "original_page_unavailable",
                                "content_trust": "untrusted_local_observation",
                            },
                        },
                    )
                    call["cancel"].set()
                    break
                await asyncio.wait(
                    {call["future"], disconnected},
                    timeout=0.25,
                    return_when=asyncio.FIRST_COMPLETED,
                )
            return call["future"].result()
        finally:
            disconnected.cancel()
            await asyncio.gather(disconnected, return_exceptions=True)

    async def browser(self, mount, payload):
        page = self.page(mount)
        if (
            not isinstance(payload, dict)
            or not isinstance(payload.get("key"), str)
            or not secrets.compare_digest(payload["key"], page.key)
        ):
            raise ClientActionRejected(404)
        action = payload.get("action")
        if action == "presence":
            if (
                set(payload) != {"key", "action", "available"}
                or type(payload["available"]) is not bool
            ):
                raise ClientActionRejected(400)
            page.available = payload["available"]
            page.seen = time.monotonic()
            return {"ok": True}
        if action == "poll":
            if set(payload) != {"key", "action"}:
                raise ClientActionRejected(400)
            return {
                "items": [
                    {
                        "call_id": c["id"],
                        "session_id": c["scope"][0],
                        "request_id": c["scope"][1],
                        "summary": c["summary"],
                        "operation": c["operation"],
                        "requires_confirmation": c["requires_confirmation"],
                    }
                    for c in page.calls.values()
                    if c["state"] == "prepared" and not c["future"].done()
                ]
            }
        call = next(
            (c for c in page.calls.values() if c["id"] == payload.get("call_id")), None
        )
        if not call or call["future"].done() or not self.present(mount):
            raise ClientActionRejected(409)
        if action == "claim":
            if (
                set(payload) != {"key", "action", "call_id"}
                or call["state"] != "prepared"
                or call["expires"] <= time.monotonic()
            ):
                raise ClientActionRejected(409)
            await asyncio.to_thread(call["provider"].authorize)
            # Awaiting authorization may permit another claim. Recheck atomically after it.
            authorized = await self.gateway._valid(mount)
            if (
                not authorized
                or call["state"] != "prepared"
                or call["expires"] <= time.monotonic()
                or call["future"].done()
                or not self.present(mount)
            ):
                raise ClientActionRejected(409)
            call["state"] = "claimed"
            call["ticket"] = secrets.token_hex(32)
            return {
                "call_id": call["id"],
                "ticket": call["ticket"],
                "operation": call["operation"],
            }
        if (
            action != "result"
            or set(payload) != {"key", "action", "call_id", "ticket", "receipt"}
            or call["state"] != "claimed"
            or not isinstance(payload.get("ticket"), str)
            or not secrets.compare_digest(payload["ticket"], call["ticket"] or "")
        ):
            raise ClientActionRejected(409)
        call["state"] = "projecting"
        try:
            result = await asyncio.to_thread(
                call["provider"].project, payload["receipt"]
            )
        except Exception:
            self.finish(
                call,
                {
                    "ok": False,
                    "result": {
                        "outcome": "unknown",
                        "reason": "provider_rejected",
                        "content_trust": "untrusted_local_observation",
                    },
                },
            )
            raise ClientActionRejected(409) from None
        if call["future"].done():
            raise ClientActionRejected(409)
        if not await self.gateway._valid(mount):
            self.finish(
                call,
                {
                    "ok": False,
                    "result": {
                        "outcome": "unknown",
                        "reason": "access_changed",
                        "content_trust": "untrusted_local_observation",
                    },
                },
            )
            raise ClientActionRejected(401)
        self.finish(call, result)
        return {"ok": True}

    def forget(self, mount):
        page = self.pages.pop(mount, None)
        if page is None:
            return
        for call in page.calls.values():
            call["cancel"].set()
            self.finish(
                call,
                {
                    "ok": False,
                    "result": {
                        "outcome": (
                            "unknown"
                            if call["state"] in ("claimed", "projecting")
                            else "unavailable"
                        ),
                        "reason": "closed",
                        "content_trust": "untrusted_local_observation",
                    },
                },
            )
        page.messages.clear()

    def close(self):
        for mount in list(self.pages):
            self.forget(mount)
