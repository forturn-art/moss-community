"""Authenticated effective navigation endpoint and shared safe auth default."""
from __future__ import annotations

from fastapi import Depends, HTTPException

from dsh_plugin_runtime.host import require_principal
from ..navigation_catalog import NavigationCatalog


_SAFE_CHAT = {
    "width": 270,
    "moduleOrder": ["new", "search", "projects", "recent", "archive"],
    "projectLabel": "会话项目",
    "recentLabel": "最近会话",
    "showNew": True,
    "search": True,
    "projects": True,
    "recent": False,
    "more": True,
    "archive": False,
    "initialCollapsed": False,
}

# Keep approved menu defaults when tenant menu settings cannot be read.
# This is presentation only; the live permission-filtered catalog still owns
# every route and plugin binding.
_SAFE_GROUPS = (
    ("front:primary", "主菜单", "front"),
    ("front:other", "其他入口", "front"),
    ("admin:tenant", "租户管理", "admin"),
    ("admin:plugins", "插件管理", "admin"),
    ("admin:fde", "FDE开发管理", "admin"),
    ("system", "系统配置", "admin"),
)
_SAFE_BUILTINS = {
    "cap": ("front:primary", True, "sidebar"),
    "lib": ("front:primary", True, "sidebar"),
    "board": ("front:primary", True, "sidebar"),
    "chat": ("front:other", True, "bottom"),
    "set": ("front:other", False, "sidebar"),
    "tenant": ("admin:tenant", True, "sidebar"),
    "authorization": ("admin:tenant", True, "sidebar"),
    "ops": ("admin:tenant", True, "sidebar"),
    "cfg": ("admin:tenant", True, "sidebar"),
    "host": ("admin:plugins", True, "sidebar"),
    "pub": ("admin:plugins", True, "sidebar"),
    "memory": ("system", True, "sidebar"),
    "menu-settings": ("system", True, "sidebar"),
}


def _call_effective(host, principal):
    if host is None:
        return None
    try:
        output = host.call("menu-management", "invoke", {"action": "effective"}, principal)
    except Exception:
        return None
    if not isinstance(output, dict) or output.get("ok") is not True:
        return None
    result = output.get("result")
    if not isinstance(result, dict) or not isinstance(result.get("config"), dict):
        return None
    if not isinstance(result.get("catalog"), list):
        return None
    revision = result.get("revision")
    catalog_revision = result.get("catalog_revision")
    if type(revision) is not int or revision < 0 or not isinstance(catalog_revision, str):
        return None
    return result


def _safe_result(principal, host=None):
    current = NavigationCatalog(lambda: host).snapshot(principal, host=host)
    catalog = current["catalog"]
    groups = [{"id": group_id, "label": label, "side": side}
              for group_id, label, side in _SAFE_GROUPS]
    menus = []
    order = {entry_id: index for index, entry_id in enumerate(_SAFE_BUILTINS)}
    for entry in sorted(catalog, key=lambda item: order.get(item["id"], len(order))):
        entry_id, side = entry["id"], entry["side"]
        baseline = _SAFE_BUILTINS.get(entry_id)
        if baseline is None:
            if side == "admin":
                is_fde = entry.get("category") == "FDE工具"
                baseline = ("admin:fde" if is_fde else "admin:plugins",
                            is_fde or entry.get("protected") is True, "sidebar")
            else:
                baseline = ("front:other", entry.get("protected") is True, "sidebar")
        group, visible, placement = baseline
        menus.append({"id": entry_id, "side": side, "label": entry["label"], "icon": entry["icon"],
                      "iconMode": "original" if entry.get("source") == "builtin" else "palette",
                      "group": group, "visible": visible, "placement": placement})
    front = next((item["id"] for item in menus if item["side"] == "front" and item["id"] == "chat"),
                 next((item["id"] for item in menus if item["side"] == "front" and item["visible"]), ""))
    admin = next((item["id"] for item in menus if item["side"] == "admin" and item["id"] == "menu-settings"),
                 next((item["id"] for item in menus if item["side"] == "admin" and item["visible"]), ""))
    config = {
        "menus": menus,
        "groups": groups,
        "frontDefault": front,
        "adminDefault": admin,
        "showSwitch": bool(admin),
        "rememberDays": 7,
        "chat": dict(_SAFE_CHAT),
        "nav": {"front": {"padX": 9, "padY": 0, "rowX": 6, "rowY": 7, "rowGap": 2,
                           "groupGap": 16, "iconGap": 7, "headerX": 12, "headerY": 17,
                           "footerX": 10, "footerY": 10, "allowCollapse": True,
                           "collapsedMenus": True, "initialCollapsed": False, "collapsedNew": True},
                "admin": {"width": 270, "collapsedWidth": 80, "padX": 9, "padY": 0,
                           "rowX": 6, "rowY": 8, "rowGap": 2, "groupGap": 16,
                           "iconGap": 7, "headerX": 12, "headerY": 17, "footerX": 10,
                           "footerY": 10, "allowCollapse": True, "collapsedMenus": True,
                           "initialCollapsed": False}},
        "bottom": {"front": {"size": 20, "rows": 1, "limit": 5},
                   "admin": {"size": 20, "rows": 1, "limit": 5}},
        "list": {"showRecent": True, "showUngrouped": True, "showArchived": True,
                 "showUnread": True, "showPinned": True},
        "footerLayout": "compact",
    }
    return {"config": config, "catalog": catalog, "revision": 0,
            "catalog_revision": current["catalog_revision"], "fallback": True}


def _trusted_principal(account, principal_from):
    try:
        principal = principal_from(account)
        require_principal(principal)
        return principal
    except Exception:
        # The caller has already authenticated, but never turn a principal
        # construction failure into a fallback navigation response.
        raise HTTPException(status_code=401, detail="trusted_principal_required") from None


def effective_menu_config(account, *, get_host, principal_from):
    """Read the current user's validated effective menu config for auth policy use."""
    principal = _trusted_principal(account, principal_from)
    try:
        result = _call_effective(get_host(), principal)
    except Exception:
        result = None
    if result is None:
        return {"rememberDays": 7}
    config = result.get("config")
    days = config.get("rememberDays") if isinstance(config, dict) else None
    if type(days) is not int or not 1 <= days <= 30:
        return {"rememberDays": 7}
    return config


def register_routes(app, *, get_current_account, get_host, principal_from):
    def get_navigation(account: dict = Depends(get_current_account)):
        principal = _trusted_principal(account, principal_from)
        host = None
        try:
            host = get_host()
        except Exception:
            pass
        effective = _call_effective(host, principal)
        if effective is None:
            return {"ok": True, "result": _safe_result(principal, host), "error": None}

        # Bindings always come from the live public catalog, never the saved
        # config. A stale config entry cannot turn into a route or permission.
        current = NavigationCatalog(lambda: host).snapshot(principal, host=host)
        catalog = current["catalog"]
        allowed = {(entry["id"], entry["side"]) for entry in catalog}
        config = effective["config"]
        menus = config.get("menus")
        if not isinstance(menus, list):
            return {"ok": True, "result": _safe_result(principal, host), "error": None}
        visible = [item for item in menus if isinstance(item, dict)
                   and (item.get("id"), item.get("side")) in allowed]
        result = {"config": {**config, "menus": visible}, "catalog": catalog,
                  "revision": effective["revision"], "catalog_revision": current["catalog_revision"]}
        return {"ok": True, "result": result, "error": None}

    app.get("/api/v1/navigation")(get_navigation)
    return {"get_navigation": get_navigation}
