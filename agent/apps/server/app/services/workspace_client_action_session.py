"""Formal mounted client actions for one authenticated foreground Bot message."""

from ..client_action_provider import ClientActionProvider
from ..plugin_dialogue import declared, selected_declaration


class WorkspaceClientActionSession:
    def __init__(
        self,
        account,
        conversation_ref,
        cancel,
        *,
        account_lookup,
        get_chat_assets,
        ready,
        call,
        principal_from,
        consumer_handlers=lambda: ()
    ):
        self.consumer_handlers = consumer_handlers
        self.account = dict(account)
        self.conversation_ref, self.cancel = conversation_ref, cancel
        self.account_lookup, self.get_chat_assets = account_lookup, get_chat_assets
        self.ready, self.call, self.principal_from = ready, call, principal_from

    def _choice(self, name, args):
        try:
            handlers = self.consumer_handlers()
            if not isinstance(handlers, (list, tuple, set)) or not handlers:
                return None
        except (RuntimeError, AttributeError, ValueError):
            return None
        live = self.account_lookup(self.account["account_id"])
        if (
            self.cancel.is_set()
            or not live
            or any(
                live.get(k) != self.account.get(k) for k in ("account_id", "tenant_id")
            )
        ):
            return None
        rows = self.get_chat_assets(live, surface="bot")
        chosen = selected_declaration(declared(rows, self.ready).get(name), args)
        if not chosen:
            return None
        row, item = chosen
        if (
            row.get("plugin") not in handlers
            or item.get("action") != "client_action_prepare"
            or item.get("read_only") is True
            or item.get("client_action")
            != {"handler": row.get("plugin"), "operation_field": "operation"}
        ):
            return None
        return chosen

    def catalog(self):
        live = self.account_lookup(self.account["account_id"])
        if not live or self.cancel.is_set():
            return {"ok": True, "tools": []}
        tools = declared(self.get_chat_assets(live, surface="bot"), self.ready)
        return {
            "ok": True,
            "tools": [name for name in tools if self._choice(name, {"operation": {}})],
        }

    def provider(self, name, args):
        chosen = self._choice(name, args)
        if not chosen:
            raise PermissionError("client_action_unavailable")
        return ClientActionProvider(
            chosen,
            args,
            resolve=lambda: self._choice(name, args),
            call=self.call,
            principal_from=self.principal_from,
            conversation_ref=self.conversation_ref,
            cancel_event=self.cancel,
        )
