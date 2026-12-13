"""Read-only hosted adapter for the development asset catalog."""
from __future__ import annotations

from collections import OrderedDict
from collections.abc import Mapping
import hashlib
import json
import re
import threading
from typing import Any

from dsh_plugin_runtime.adapters import principal_from_account
from dsh_plugin_runtime.client_context import get_client_context

from .catalog import CatalogError, CatalogSnapshot


_ACTION_NAMES = frozenset({
    "status", "rules_read", "snapshot", "assets_query", "interfaces_query", "asset_get",
})
_IDENTITY_FIELDS = frozenset({
    "tenant", "tenant_id", "account", "account_id", "permissions", "role", "roles",
    "user_id", "principal", "identity", "client_id", "client_context",
    "conversation", "grant_id", "source_plugin", "context",
})
_COMPAT_CLIENT_FIELDS = frozenset({
    "name", "tool", "conversation", "grant_id", "client_id", "client_name", "user",
})
_RULE_FIELDS = frozenset({"id", "name", "source", "text"})
_RULE_SOURCE_FIELDS = frozenset({"reference", "revision", "sha256"})
_INDEX_RULE_FIELDS = frozenset({"id", "name", "description", "source"})
_SNAPSHOT_FIELDS = frozenset({"schemaVersion", "revision", "records", "rules"})
_FILTER_FIELDS = frozenset({
    "category", "purposeTags", "serviceKeys", "errorCodes", "failureModes",
    "runtime", "providerId", "declaration",
})
_INTERFACE_FILTER_FIELDS = frozenset({"category", "providerId", "declaration"})
_REVISION_RE = re.compile(r"^[0-9a-f]{64}$")
_MAX_SOURCE_BYTES = 2 * 1024 * 1024
_MAX_RULE_TEXT_BYTES = 512 * 1024
_MAX_READ_IDENTITIES = 256
_ANY_REVISION = object()


class _RequestError(ValueError):
    def __init__(self, code: str, message: str = "请求无效") -> None:
        self.code = code
        super().__init__(message)


class _SourceError(RuntimeError):
    def __init__(self, code: str = "source_unavailable") -> None:
        self.code = code
        super().__init__(code)


def _field(value: object, name: str, default: Any = None) -> Any:
    if isinstance(value, Mapping):
        return value.get(name, default)
    return getattr(value, name, default)


def _json_size(value: Any) -> int:
    try:
        return len(json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8"))
    except (TypeError, ValueError, RecursionError, UnicodeEncodeError):
        raise _SourceError("source_invalid") from None


def _is_revision(value: object) -> bool:
    return isinstance(value, str) and _REVISION_RE.fullmatch(value) is not None


def _safe_text(value: object, *, nonempty: bool = False) -> bool:
    return isinstance(value, str) and (not nonempty or bool(value.strip()))


def _ok(result: Any) -> dict[str, Any]:
    return {"ok": True, "result": result, "error": None}


def _error(code: str, message: str) -> dict[str, Any]:
    return {"ok": False, "result": None, "error": {"code": code, "message": message}}


class HostedDevelopmentAssets:
    """Native PluginHost entry point; source data is never cached."""

    supports_cancellation = True

    def __init__(self, context: object) -> None:
        self.context = context
        self._lock = threading.RLock()
        self._read_revisions: OrderedDict[tuple[str, ...], str] = OrderedDict()
        self._closed = False
        self._generation = 0

    @staticmethod
    def principal(account: object):
        """Use the SDK's trusted-account mapping used by native hosted plugins."""
        return principal_from_account(account)

    def start(self) -> None:
        with self._lock:
            self._generation += 1
            self._closed = False

    def close(self) -> None:
        with self._lock:
            self._closed = True
            self._generation += 1
            self._read_revisions.clear()

    def health(self) -> dict[str, str]:
        with self._lock:
            return {"state": "stopped" if self._closed else "ready"}

    def call(self, operation: str, payload: object, principal: object, config=None, cancel_event=None):
        if operation not in {"query", "invoke"}:
            return _error("invalid_operation", "仅支持只读查询")
        return self.invoke(payload, principal, cancel_event=cancel_event)

    def query(self, payload: object, principal: object):
        return self.invoke(payload, principal)

    def invoke(self, payload: object, principal: object, *, cancel_event=None):
        identity: tuple[str, ...] = ()
        access_mode = None
        served_revision_at_start = None
        try:
            trusted_principal = principal_from_account(principal)
            access_mode, client_context, identity = self._authorize(trusted_principal)
            if access_mode == "client":
                served_revision_at_start = self._served_revision(identity)
            generation = self._generation_snapshot()
            self._ensure_active(generation, cancel_event)
            self._validate_payload(payload)
            action = payload.get("action")
            if action not in _ACTION_NAMES:
                raise _RequestError("invalid_action")
            if cancel_event is not None and cancel_event.is_set():
                raise _RequestError("cancelled", "读取已取消")

            if action == "status":
                result = self._status(trusted_principal, access_mode, client_context, identity,
                                      generation, cancel_event, served_revision_at_start)
                return self._success(result, generation, cancel_event)
            if action == "rules_read":
                rules = self._read_rules(trusted_principal, generation, cancel_event)
                remember = (identity, rules["revision"]) if access_mode == "client" else None
                return self._success(rules, generation, cancel_event, remember=remember)

            rules_revision = self._current_rules_revision(trusted_principal, generation, cancel_event)
            if access_mode == "client" and served_revision_at_start != rules_revision:
                self._forget_read(identity, expected_revision=served_revision_at_start)
                self._ensure_active(generation, cancel_event)
                return _error("rules_read_required", "请先读取当前六份开发规范全文，再查找开发资产。")
            raw_snapshot = self._source_call("snapshot", trusted_principal, generation, cancel_event)
            source_snapshot, catalog, records = self._normalize_snapshot(raw_snapshot)
            snapshot_rules_revision = self._rules_revision_from_index(source_snapshot["rules"])
            if access_mode == "client" and (
                snapshot_rules_revision != rules_revision
                or snapshot_rules_revision != served_revision_at_start
            ):
                self._forget_read(identity, expected_revision=served_revision_at_start)
                self._ensure_active(generation, cancel_event)
                return _error("rules_read_required", "开发规范在读取期间已变化，请重新读取当前六份全文。")
            self._ensure_active(generation, cancel_event)
            expected_revision = payload.get("expected_revision")
            if expected_revision is not None:
                if not _is_revision(expected_revision):
                    raise _RequestError("invalid_expected_revision")
                if expected_revision != source_snapshot["revision"]:
                    raise _RequestError("source_revision_changed", "开发资产来源已更新，请重新读取。")

            if action == "snapshot":
                return self._success(source_snapshot, generation, cancel_event)
            if action == "assets_query":
                result = self._query(catalog, records, source_snapshot["revision"], payload, interfaces_only=False)
                return self._success(result, generation, cancel_event)
            if action == "interfaces_query":
                result = self._query(catalog, records, source_snapshot["revision"], payload, interfaces_only=True)
                return self._success(result, generation, cancel_event)
            if action == "asset_get":
                asset_id = payload.get("id")
                if not _safe_text(asset_id, nonempty=True) or len(asset_id) > 200:
                    raise _RequestError("invalid_id")
                asset = catalog.get(asset_id)
                return self._success({"asset": asset, "revision": source_snapshot["revision"]}, generation, cancel_event)
            raise _RequestError("invalid_action")
        except PermissionError:
            raise
        except _RequestError as exc:
            return _error(exc.code, str(exc))
        except CatalogError as exc:
            message = "开发资产来源已变化，请重新读取。" if exc.code == "source_revision_changed" else "开发资产请求无效。"
            return _error(exc.code, message)
        except _SourceError as exc:
            if access_mode == "client" and identity:
                self._forget_read(identity, expected_revision=served_revision_at_start)
            messages = {
                "source_unavailable": "开发资产来源暂不可用。",
                "source_invalid": "开发资产来源返回了无效资料。",
                "source_response_too_large": "开发资产来源内容超过读取上限。",
            }
            return _error(exc.code, messages.get(exc.code, "开发资产来源暂不可用。"))
        except Exception:
            if access_mode == "client" and identity:
                self._forget_read(identity, expected_revision=served_revision_at_start)
            return _error("source_unavailable", "开发资产来源暂不可用。")

    def _ensure_open(self) -> None:
        with self._lock:
            if self._closed:
                raise _SourceError("source_unavailable")

    def _generation_snapshot(self) -> int:
        with self._lock:
            if self._closed:
                raise _SourceError("source_unavailable")
            return self._generation

    def _ensure_active_locked(self, generation: int, cancel_event=None) -> None:
        if cancel_event is not None and cancel_event.is_set():
            raise _RequestError("cancelled", "读取已取消")
        if self._closed or self._generation != generation:
            raise _SourceError("source_unavailable")

    def _ensure_active(self, generation: int, cancel_event=None) -> None:
        with self._lock:
            self._ensure_active_locked(generation, cancel_event)

    def _success(self, result: Any, generation: int, cancel_event=None, *, remember=None):
        # This is the read-cache and response linearization point: a cancelled or
        # closed read cannot be remembered while returning an error.
        with self._lock:
            self._ensure_active_locked(generation, cancel_event)
            if remember is not None:
                identity, revision = remember
                self._remember_read_locked(identity, revision)
            return _ok(result)

    def _authorize(self, principal: object):
        if not isinstance(getattr(principal, "permissions", None), (set, frozenset)):
            raise PermissionError("trusted_principal_required")
        try:
            client = get_client_context(principal)
        except Exception:
            client = None
        if client is None:
            if getattr(principal, "client_context", None) is not None:
                raise PermissionError("forbidden")
            if not principal.permissions.intersection({"task:manage", "platform:admin"}):
                raise PermissionError("forbidden")
            return "admin", None, ()

        fields = ("tenant_id", "account_id", "conversation", "grant_id", "client_id", "source_plugin")
        values = tuple(getattr(client, name, None) for name in fields)
        if (not all(_safe_text(value, nonempty=True) for value in values)
                or values[0] != principal.tenant_id or values[1] != principal.account_id
                or values[3] == values[4] or values[5] != "fde-platform"):
            raise PermissionError("forbidden")
        return "client", client, values

    def _validate_payload(self, payload: object) -> None:
        if type(payload) is not dict:
            raise _RequestError("invalid_input")
        forged = _IDENTITY_FIELDS.intersection(payload)
        if forged:
            raise _RequestError("untrusted_identity")
        action = payload.get("action")
        if type(action) is not str:
            raise _RequestError("invalid_action")
        if "client" in payload:
            compat = payload["client"]
            if (type(compat) is not dict or set(compat) - _COMPAT_CLIENT_FIELDS
                    or any(type(value) is not str or len(value) > 500 for value in compat.values())):
                raise _RequestError("invalid_input")
        fields_by_action = {
            "status": {"action", "client"},
            "rules_read": {"action", "client"},
            "snapshot": {"action", "client"},
            "assets_query": {"action", "client", "query", "category", "page", "page_size", "filters", "expected_revision"},
            "interfaces_query": {"action", "client", "query", "page", "page_size", "filters", "expected_revision"},
            "asset_get": {"action", "client", "id", "expected_revision"},
        }
        allowed = fields_by_action.get(action)
        if allowed is None:
            raise _RequestError("invalid_action")
        if set(payload) - allowed:
            raise _RequestError("invalid_input")
        if "expected_revision" in payload and not _is_revision(payload["expected_revision"]):
            raise _RequestError("invalid_expected_revision")
        if action in {"assets_query", "interfaces_query"}:
            query = payload.get("query", "")
            if not isinstance(query, str) or len(query) > 500:
                raise _RequestError("invalid_query")
            page = payload.get("page", 1)
            page_size = payload.get("page_size", 20)
            if type(page) is not int or page < 1:
                raise _RequestError("invalid_page")
            if type(page_size) is not int or not 1 <= page_size <= 100:
                raise _RequestError("invalid_page_size")
            if action == "assets_query" and "category" in payload and not _safe_text(payload["category"]):
                raise _RequestError("invalid_category")
            self._validate_filters(payload.get("filters", {}), interfaces_only=action == "interfaces_query")
        if action == "asset_get" and (not _safe_text(payload.get("id"), nonempty=True) or len(payload["id"]) > 200):
            raise _RequestError("invalid_id")

    @staticmethod
    def _validate_filters(filters: object, *, interfaces_only: bool) -> None:
        if type(filters) is not dict:
            raise _RequestError("invalid_filters")
        if _IDENTITY_FIELDS.intersection(filters):
            raise _RequestError("untrusted_identity")
        allowed = _INTERFACE_FILTER_FIELDS if interfaces_only else _FILTER_FIELDS
        if set(filters) - allowed:
            raise _RequestError("invalid_filters")
        for key, value in filters.items():
            if key in {"purposeTags", "serviceKeys", "errorCodes", "failureModes"}:
                if type(value) is str:
                    values = [value]
                elif type(value) is list and all(type(item) is str for item in value):
                    values = value
                else:
                    raise _RequestError("invalid_filters")
                if any(len(item) > 200 for item in values):
                    raise _RequestError("invalid_filters")
            elif not _safe_text(value, nonempty=True) or len(value) > 200:
                raise _RequestError("invalid_filters")
        if interfaces_only and "category" in filters and filters["category"] != "接口":
            raise _RequestError("invalid_filters")
        if "declaration" in filters and filters["declaration"] not in {"declared", "missing", "none"}:
            raise _RequestError("invalid_filters")

    def _status(self, principal, access_mode, client_context, identity, generation, cancel_event,
                served_revision_at_start):
        revision = self._current_rules_revision(principal, generation, cancel_event)
        if access_mode == "client" and served_revision_at_start != revision:
            self._forget_read(identity, expected_revision=served_revision_at_start)
        needs_read = access_mode == "client" and self._served_revision(identity) != revision
        attribution = {
            "tenant_id": principal.tenant_id,
            "account_id": principal.account_id,
            "source_plugin": getattr(client_context, "source_plugin", None),
            "client_id": getattr(client_context, "client_id", None),
            "conversation": getattr(client_context, "conversation", None),
            "grant_id": getattr(client_context, "grant_id", None),
        }
        return {"revision": revision, "needs_rules_read": needs_read, "access_mode": access_mode,
                "client": attribution, "read_cache": {"capacity": _MAX_READ_IDENTITIES, "lifecycle": "cleared_on_close"}}

    def _source_service(self):
        services = _field(self.context, "services", {})
        service = services.get("development_sources") if isinstance(services, Mapping) else None
        if service is None:
            raise _SourceError("source_unavailable")
        return service

    def _source_call(self, method: str, principal: object, generation: int, cancel_event=None):
        self._ensure_active(generation, cancel_event)
        service = self._source_service()
        callback = getattr(service, method, None)
        if not callable(callback):
            raise _SourceError("source_unavailable")
        try:
            result = callback(principal)
        except Exception:
            raise _SourceError("source_unavailable") from None
        self._ensure_active(generation, cancel_event)
        return result

    def _read_rules(self, principal: object, generation: int, cancel_event=None) -> dict[str, Any]:
        raw = self._source_call("rules", principal, generation, cancel_event)
        if type(raw) is not dict or set(raw) != {"revision", "rules"} or not _is_revision(raw.get("revision")):
            raise _SourceError("source_invalid")
        source_rules = raw.get("rules")
        if type(source_rules) is not list or len(source_rules) != 6:
            raise _SourceError("source_invalid")
        normalized = []
        seen_ids = set()
        for rule in source_rules:
            if type(rule) is not dict or set(rule) != _RULE_FIELDS:
                raise _SourceError("source_invalid")
            rule_id, name, text = rule.get("id"), rule.get("name"), rule.get("text")
            source = rule.get("source")
            if (not _safe_text(rule_id, nonempty=True) or not _safe_text(name, nonempty=True)
                    or type(text) is not str or not text.strip() or len(text.encode("utf-8")) > _MAX_RULE_TEXT_BYTES
                    or type(source) is not dict or set(source) != _RULE_SOURCE_FIELDS
                    or not _safe_text(source.get("reference"), nonempty=True)
                    or not _safe_text(source.get("revision"), nonempty=True)
                    or not _is_revision(source.get("sha256")) or rule_id in seen_ids):
                raise _SourceError("source_invalid")
            seen_ids.add(rule_id)
            normalized.append({"id": rule_id, "name": name, "source": dict(source), "text": text})
        result = {"revision": raw["revision"], "rules": normalized}
        if _json_size(result) > _MAX_SOURCE_BYTES:
            raise _SourceError("source_response_too_large")
        return result

    def _current_rules_revision(self, principal: object, generation: int, cancel_event=None) -> str:
        return self._read_rules(principal, generation, cancel_event)["revision"]

    def _remember_read_locked(self, identity: tuple[str, ...], revision: str) -> None:
        self._read_revisions[identity] = revision
        self._read_revisions.move_to_end(identity)
        while len(self._read_revisions) > _MAX_READ_IDENTITIES:
            self._read_revisions.popitem(last=False)

    def _forget_read(self, identity: tuple[str, ...], *, expected_revision: object = _ANY_REVISION) -> None:
        with self._lock:
            if (expected_revision is not _ANY_REVISION
                    and self._read_revisions.get(identity) != expected_revision):
                return
            self._read_revisions.pop(identity, None)

    def _served_revision(self, identity: tuple[str, ...]) -> str | None:
        with self._lock:
            revision = self._read_revisions.get(identity)
            if revision is not None:
                self._read_revisions.move_to_end(identity)
            return revision

    def _normalize_snapshot(self, raw: object):
        if type(raw) is not dict or set(raw) != _SNAPSHOT_FIELDS:
            raise _SourceError("source_invalid")
        if (type(raw.get("schemaVersion")) is not int or raw["schemaVersion"] != 1
                or not _is_revision(raw.get("revision")) or type(raw.get("records")) is not list
                or type(raw.get("rules")) is not list):
            raise _SourceError("source_invalid")
        try:
            catalog = CatalogSnapshot(raw["records"])
            record_ids = [record.get("id") if type(record) is dict else None for record in raw["records"]]
            records = [catalog.get(record_id) for record_id in record_ids]
        except (CatalogError, TypeError):
            raise _SourceError("source_invalid") from None
        rules = []
        seen = set()
        for item in raw["rules"]:
            if (type(item) is not dict or set(item) != _INDEX_RULE_FIELDS
                    or not _safe_text(item.get("id"), nonempty=True)
                    or not _safe_text(item.get("name"), nonempty=True)
                    or not _safe_text(item.get("description"))
                    or type(item.get("source")) is not dict
                    or set(item["source"]) != _RULE_SOURCE_FIELDS
                    or not _safe_text(item["source"].get("reference"), nonempty=True)
                    or not _safe_text(item["source"].get("revision"), nonempty=True)
                    or not _is_revision(item["source"].get("sha256"))
                    or item["id"] in seen):
                raise _SourceError("source_invalid")
            seen.add(item["id"])
            rules.append({"id": item["id"], "name": item["name"], "description": item["description"],
                          "source": dict(item["source"])})
        snapshot = {"schemaVersion": 1, "revision": raw["revision"], "records": records, "rules": rules}
        if _json_size(snapshot) > _MAX_SOURCE_BYTES:
            raise _SourceError("source_response_too_large")
        return snapshot, catalog, records

    @staticmethod
    def _rules_revision_from_index(rules: list[dict[str, Any]]) -> str:
        """Hash the actual snapshot rule index using the platform's public revision contract."""
        if type(rules) is not list or len(rules) != 6:
            raise _SourceError("source_invalid")
        pairs = []
        seen = set()
        for rule in rules:
            source = rule.get("source") if type(rule) is dict else None
            rule_id = rule.get("id") if type(rule) is dict else None
            digest = source.get("sha256") if type(source) is dict else None
            if (not _safe_text(rule_id, nonempty=True) or rule_id in seen
                    or not _is_revision(digest) or source.get("revision") != digest):
                raise _SourceError("source_invalid")
            seen.add(rule_id)
            pairs.append({"id": rule_id, "sourceSha256": digest})
        serialized = json.dumps(
            {"rules": sorted(pairs, key=lambda item: item["id"])},
            ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(",", ":"),
        )
        return hashlib.sha256(serialized.encode("utf-8")).hexdigest()

    @staticmethod
    def _matches_filter(record: dict[str, Any], filters: dict[str, Any]) -> bool:
        for key, expected in filters.items():
            if key == "category":
                actual = record.get("category")
                values = [expected]
            elif key in {"purposeTags", "serviceKeys", "errorCodes", "failureModes"}:
                actual = record.get(key, [])
                values = [expected] if type(expected) is str else expected
            elif key == "runtime":
                actual = record.get("verification", {}).get("runtime")
                values = [expected]
            elif key == "providerId":
                actual = record.get("details", {}).get("providerId")
                values = [expected]
            else:  # declaration
                actual = record.get("details", {}).get("declaration")
                values = [expected]
            if isinstance(actual, list):
                if not any(item in actual for item in values):
                    return False
            elif actual not in values:
                return False
        return True

    def _query(self, catalog: CatalogSnapshot, records: list[dict[str, Any]], revision: str,
               payload: dict[str, Any], *, interfaces_only: bool):
        page = payload.get("page", 1)
        page_size = payload.get("page_size", 20)
        query = payload.get("query", "")
        filters = dict(payload.get("filters") or {})
        category = "接口" if interfaces_only else payload.get("category")
        if interfaces_only and "category" in filters:
            filters.pop("category")

        matched = []
        query_page = 1
        while True:
            found = catalog.query(query=query, category=category, page=query_page, page_size=100)
            matched.extend(found["items"])
            if len(matched) >= found["total"]:
                break
            query_page += 1
        if interfaces_only:
            matched = [record for record in matched if record.get("category") == "接口"]
        if filters:
            matched = [record for record in matched if self._matches_filter(record, filters)]
        start = (page - 1) * page_size
        return {"items": matched[start:start + page_size], "total": len(matched), "page": page,
                "page_size": page_size, "revision": revision}


def create_plugin(context: object) -> HostedDevelopmentAssets:
    return HostedDevelopmentAssets(context)


factory = create_plugin
