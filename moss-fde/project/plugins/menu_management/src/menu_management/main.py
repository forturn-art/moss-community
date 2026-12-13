"""Tenant-owned menu layout configuration through public platform services."""
from __future__ import annotations

import json
from copy import deepcopy

from dsh_plugin_sdk.identity import require_principal
from dsh_plugin_sdk.configuration import ConfigValidationError

from .model import RETIRED_DIRECT_ENTRIES, default_config, merge_layout, validate_layout


_MESSAGES = {
    "forbidden": "需要独立平台管理权限。",
    "settings_unavailable": "菜单配置服务暂不可用，请稍后重试。",
    "catalog_unavailable": "当前页面目录暂不可用，请稍后重试。",
    "revision_conflict": "配置已被其他管理员更新，请刷新后重试。",
    "request_cancelled": "菜单操作已取消，未保存本次修改。",
    "invalid_config": "配置内容无效，修改仍保留。",
}


def _error(code):
    return {"ok": False, "result": None,
            "error": {"code": code, "message": _MESSAGES.get(code, "菜单操作未完成，请稍后重试。")}}


def _success(result):
    return {"ok": True, "result": result, "error": None}


def _parse_layout(raw):
    if not isinstance(raw, str):
        raise ConfigValidationError("invalid_layout_json")

    def unique_pairs(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("duplicate_key")
            result[key] = value
        return result

    try:
        result = json.loads(raw, object_pairs_hook=unique_pairs, parse_constant=lambda _value: (_ for _ in ()).throw(ValueError()))
    except (ValueError, TypeError, RecursionError):
        raise ConfigValidationError("invalid_layout_json") from None
    if not isinstance(result, dict):
        raise ConfigValidationError("invalid_layout_json")
    return result


class MenuManagement:
    def __init__(self, context):
        self.context = context
        self._started = False
        self._closed = False

    def _services_ready(self):
        services = self.context.services
        settings = services.get("plugin_settings")
        catalog = services.get("navigation_catalog")
        return (
            callable(getattr(settings, "get_state", None))
            and callable(getattr(settings, "update_for_tenant", None))
            and (callable(getattr(catalog, "snapshot", None)) or callable(catalog))
        )

    def start(self):
        if self._closed:
            raise RuntimeError("plugin_closed")
        if not self._services_ready():
            raise RuntimeError("required_service_unavailable")
        self._started = True

    def close(self):
        # The host owns the shared settings and navigation services.
        self._started = False
        self._closed = True

    def health(self):
        if self._closed:
            return {"state": "failed", "error": "plugin_closed"}
        if not self._started or not self._services_ready():
            return {"state": "failed", "error": "required_service_unavailable"}
        return {"state": "ready"}

    def principal(self, account):
        from dsh_plugin_sdk.identity import principal_from_account
        return principal_from_account(account)

    def _admin(self, principal):
        permissions = set(principal.permissions)
        return "platform:admin" in permissions

    def _catalog(self, principal):
        service = self.context.services.get("navigation_catalog")
        if service is None:
            raise RuntimeError("navigation_catalog_unavailable")
        snapshot = service.snapshot(principal) if hasattr(service, "snapshot") else service(principal)
        if not isinstance(snapshot, dict) or not isinstance(snapshot.get("catalog"), list) or not isinstance(snapshot.get("catalog_revision"), str):
            raise RuntimeError("navigation_catalog_unavailable")
        return {**snapshot, "catalog": [entry for entry in snapshot["catalog"]
                if not isinstance(entry, dict) or entry.get("id") not in RETIRED_DIRECT_ENTRIES]}

    def _settings(self):
        service = self.context.services.get("plugin_settings")
        if service is None or not callable(getattr(service, "get_state", None)) or not callable(getattr(service, "update_for_tenant", None)):
            raise RuntimeError("plugin_settings_unavailable")
        return service

    def _state(self, principal, *, tolerate_invalid_layout=False):
        settings = self._settings()
        state = settings.get_state("menu-management", principal.tenant_id)
        if not isinstance(state, dict) or not isinstance(state.get("config"), dict):
            raise RuntimeError("plugin_settings_unavailable")
        revision = state.get("revision")
        if type(revision) is not int or revision < 0:
            raise RuntimeError("plugin_settings_unavailable")
        raw = state["config"].get("layout_json")
        if not isinstance(raw, str):
            raise RuntimeError("plugin_settings_unavailable")
        try:
            layout = _parse_layout(raw)
        except ConfigValidationError:
            if not tolerate_invalid_layout:
                raise
            layout = None
        return settings, state, layout

    def _result(self, config, catalog_snapshot, revision):
        return {"config": config, "catalog": catalog_snapshot["catalog"], "revision": revision,
                "catalog_revision": catalog_snapshot["catalog_revision"]}

    def call(self, operation, payload, principal, config=None, *, cancel_event=None):
        try:
            require_principal(principal)
        except Exception:
            return _error("forbidden")
        if operation != "invoke" or not isinstance(payload, dict):
            return _error("invalid_config")
        action = payload.get("action")
        if action not in {"effective", "config", "save", "reset", "restore_menus"}:
            return _error("invalid_config")
        is_editor = action in {"config", "save", "reset", "restore_menus"}
        if is_editor and not self._admin(principal):
            return _error("forbidden")
        if cancel_event is not None and cancel_event.is_set():
            return _error("request_cancelled")
        try:
            catalog_snapshot = self._catalog(principal)
            if action == "effective":
                settings, state, stored = self._state(principal)
                config_value = merge_layout(stored, catalog_snapshot["catalog"])
                try:
                    validate_layout(config_value, catalog_snapshot["catalog"], require_admin=False)
                except ConfigValidationError:
                    config_value = merge_layout(default_config(catalog_snapshot["catalog"]), catalog_snapshot["catalog"])
                return _success(self._result(config_value, catalog_snapshot, state["revision"]))
            settings, state, stored = self._state(principal, tolerate_invalid_layout=action == "reset")
            config_value = merge_layout(stored, catalog_snapshot["catalog"])
            if action != "reset":
                validate_layout(config_value, catalog_snapshot["catalog"])
            if action == "config":
                return _success(self._result(config_value, catalog_snapshot, state["revision"]))
            expected = payload.get("expected_revision")
            if type(expected) is not int or expected < 0:
                return _error("invalid_config")
            if action == "reset":
                config_value = merge_layout(default_config(catalog_snapshot["catalog"]), catalog_snapshot["catalog"])
            elif action == "restore_menus":
                baseline = default_config(catalog_snapshot["catalog"])
                config_value["menus"] = baseline["menus"]
                config_value["groups"] = baseline["groups"]
                for side in ("front", "admin"):
                    previous = config_value["nav"][side]
                    preserved = {key: previous[key] for key in ("width", "collapsedWidth", "initialCollapsed", "allowCollapse", "collapsedMenus", "collapsedNew") if key in previous}
                    config_value["nav"][side] = {**baseline["nav"][side], **preserved}
                config_value = merge_layout(config_value, catalog_snapshot["catalog"])
                validate_layout(config_value, catalog_snapshot["catalog"])
            else:
                config_value = payload.get("config")
                # Validate the caller's binding IDs before normalization. A menu
                # edit must not silently turn an unavailable or unauthorized ID
                # into another route while reporting a successful save.
                validate_layout(config_value, catalog_snapshot["catalog"])
                config_value = merge_layout(config_value, catalog_snapshot["catalog"], include_missing=True)
                validate_layout(config_value, catalog_snapshot["catalog"])
            if cancel_event is not None and cancel_event.is_set():
                return _error("request_cancelled")
            encoded = json.dumps(config_value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
            saved = settings.update_for_tenant("menu-management", principal.tenant_id,
                                               {"layout_json": encoded}, expected)
            if not isinstance(saved, dict) or saved.get("ok") is not True:
                code = "revision_conflict" if isinstance(saved, dict) and saved.get("error") == "revision_conflict" else "invalid_config"
                return _error(code)
            readback = settings.get_state("menu-management", principal.tenant_id)
            if not isinstance(readback, dict) or readback.get("revision") != saved.get("revision"):
                return _error("settings_unavailable")
            read_config = _parse_layout(readback.get("config", {}).get("layout_json"))
            validate_layout(read_config, catalog_snapshot["catalog"])
            return _success(self._result(read_config, catalog_snapshot, readback["revision"]))
        except PermissionError:
            return _error("forbidden")
        except ConfigValidationError:
            return _error("invalid_config")
        except Exception:
            return _error("settings_unavailable" if action != "effective" else "catalog_unavailable")


def create_hosted_menu_management(context):
    return MenuManagement(context)
