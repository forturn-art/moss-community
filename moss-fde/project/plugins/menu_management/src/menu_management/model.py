"""Menu layout defaults and validation. Page bindings always come from the live catalog."""
from __future__ import annotations

import json
from copy import deepcopy

from dsh_plugin_sdk.configuration import ConfigValidationError

ICON_IDS = (
    "box", "layers", "database", "shield", "file", "message", "sparkle", "user", "zap", "book",
    "search", "send", "mic", "hospital", "medicine", "stethoscope", "scale", "clipboard", "chart",
    "workflow", "plug", "settings", "globe", "folder", "archive", "calendar", "calculator", "bell",
    "scan", "briefcase", "receipt", "map", "code", "terminal", "flask", "heart", "bot",
)
SIDES = ("front", "admin")
PLACEMENTS = ("sidebar", "bottom")
MODULES = ("new", "search", "projects", "recent", "archive")
CONVERSATION_ACTIONS = ("pin", "rename", "share", "unread", "fork", "move", "archive", "delete", "purge")
PROJECT_ACTIONS = ("expand", "new", "rename", "all", "delete", "purge")

CHAT_DEFAULT = {
    "width": 270,
    "rowHeight": 36,
    "textLeft": 6,
    "indent": 12,
    "lines": 1,
    "fontSize": 13,
    "height": 0,
    "recentHeight": 0,
    "hoverSpeed": 28,
    "projectLimit": 3,
    "projectChatLimit": 2,
    "recentLimit": 3,
    "moduleOrder": list(MODULES),
    "projectLabel": "会话项目",
    "recentLabel": "最近会话",
    "showNew": True,
    "search": True,
    "projects": True,
    "recent": False,
    "more": True,
    "archive": False,
    "titles": True,
    "time": True,
    "counts": False,
    "emptyProjects": True,
    "projectOpen": True,
    "nested": True,
    "sortRecent": True,
    "newText": True,
    "chatFirst": True,
    "separator": True,
    "unreadState": True,
    "thinkingState": True,
    "hoverScroll": True,
    "initialCollapsed": False,
    "showConversationIcon": False,
    "pinnedMark": True,
    "context_actions": {
        "conversation": {"enabled": list(CONVERSATION_ACTIONS), "order": list(CONVERSATION_ACTIONS)},
        "project": {"enabled": list(PROJECT_ACTIONS), "order": list(PROJECT_ACTIONS)},
    },
}

NAV_DEFAULT = {
    "front": {
        "width": 270, "padX": 6, "padY": 0, "rowX": 10, "rowY": 6, "rowGap": 1,
        "groupGap": 0, "iconGap": 8, "headerX": 8, "headerY": 6, "footerX": 10, "footerY": 10,
        "allowCollapse": True, "collapsedMenus": True, "initialCollapsed": False, "collapsedNew": True,
    },
    "admin": {
        "width": 260, "collapsedWidth": 80, "padX": 6, "padY": 0, "rowX": 10, "rowY": 6,
        "rowGap": 1, "groupGap": 0, "iconGap": 8, "headerX": 8, "headerY": 6,
        "footerX": 10, "footerY": 10, "allowCollapse": True, "collapsedMenus": True,
        "initialCollapsed": False,
    },
}
BOTTOM_DEFAULT = {"size": 20, "rows": 1, "limit": 5}
LIST_DEFAULT = {"showRecent": True, "showUngrouped": True, "showArchived": True, "showUnread": True, "showPinned": True}


# Stable presentation recovered from the shipped pre-menu-plugin shell. Bindings
# and permissions still come exclusively from the current public catalog.
BASELINE_GROUPS = (
    ("front:workspace", "开发工作区", "front"),
    ("front:platform", "平台管理", "front"),
)
RETIRED_DIRECT_ENTRIES = frozenset({"conversation-list", "res", "kb", "cap"})


def default_config(catalog):
    groups = [{"id": key, "label": label, "side": side} for key, label, side in BASELINE_GROUPS]
    menus = []
    for entry in catalog:
        side, entry_id = entry.get("side"), entry.get("id")
        if side != "front" or not isinstance(entry_id, str) or entry_id in RETIRED_DIRECT_ENTRIES:
            continue
        group = "front:platform" if entry.get("section") == "platform" else "front:workspace"
        menus.append({"id": entry_id, "side": side,
                      "label": str(entry.get("label") or entry_id)[:80],
                      "icon": entry.get("icon") if entry.get("icon") in ICON_IDS else "plug",
                      "iconMode": "original", "group": group, "visible": True, "placement": "sidebar"})
    landing = next((m["id"] for m in menus), "")
    return {"menus": menus, "groups": groups,
            "frontDefault": landing, "adminDefault": "", "showSwitch": False,
            "rememberDays": 7, "chat": deepcopy(CHAT_DEFAULT), "nav": deepcopy(NAV_DEFAULT),
            "bottom": {"front": deepcopy(BOTTOM_DEFAULT), "admin": deepcopy(BOTTOM_DEFAULT)},
            "list": dict(LIST_DEFAULT), "footerLayout": "compact"}


def _obj(properties, required=None):
    return {"type": "object", "properties": properties,
            "required": list(required if required is not None else properties), "additionalProperties": False}


def _array(item, *, minimum=0, maximum=256):
    return {"type": "array", "items": item, "minItems": minimum, "maxItems": maximum}


def _integer(minimum, maximum):
    return {"type": "integer", "minimum": minimum, "maximum": maximum}


def _boolean():
    return {"type": "boolean"}


def _string(maximum=120, minimum=0):
    return {"type": "string", "minLength": minimum, "maxLength": maximum}


def layout_content_schema():
    menu = _obj({
        "id": _string(128, 1), "side": {"type": "string", "enum": list(SIDES)},
        "label": _string(80, 1), "icon": {"type": "string", "enum": list(ICON_IDS)},
        "iconMode": {"type": "string", "enum": ["original", "palette"]},
        "group": _string(128, 1), "visible": _boolean(),
        "placement": {"type": "string", "enum": list(PLACEMENTS)},
    }, required=["id", "side", "label", "icon", "group", "visible", "placement"])
    group = _obj({"id": _string(128, 1), "label": _string(48, 1),
                  "side": {"type": "string", "enum": list(SIDES)}})
    chat_properties = {
        "fontSize": _integer(12, 18), "width": _integer(180, 560), "rowHeight": _integer(24, 72), "textLeft": _integer(0, 48),
        "indent": _integer(0, 40), "lines": _integer(1, 4), "height": _integer(0, 2000),
        "recentHeight": _integer(0, 2000), "hoverSpeed": _integer(10, 120),
        "projectLimit": _integer(1, 100), "projectChatLimit": _integer(1, 100),
        "recentLimit": _integer(1, 100), "moduleOrder": _array({"type": "string", "enum": list(MODULES)}, minimum=5, maximum=5),
        "projectLabel": _string(48, 1), "recentLabel": _string(48, 1),
    }
    for key in ("showNew", "search", "projects", "recent", "more", "archive", "titles", "time", "counts",
                "emptyProjects", "projectOpen", "nested", "sortRecent", "newText", "chatFirst", "separator",
                "unreadState", "thinkingState", "hoverScroll", "initialCollapsed", "showConversationIcon", "pinnedMark"):
        chat_properties[key] = _boolean()
    action_schema = _obj({
        "enabled": _array({"type": "string", "enum": list(CONVERSATION_ACTIONS)}, maximum=len(CONVERSATION_ACTIONS)),
        "order": _array({"type": "string", "enum": list(CONVERSATION_ACTIONS)}, minimum=len(CONVERSATION_ACTIONS), maximum=len(CONVERSATION_ACTIONS)),
    })
    project_action_schema = _obj({
        "enabled": _array({"type": "string", "enum": list(PROJECT_ACTIONS)}, maximum=len(PROJECT_ACTIONS)),
        "order": _array({"type": "string", "enum": list(PROJECT_ACTIONS)}, minimum=len(PROJECT_ACTIONS), maximum=len(PROJECT_ACTIONS)),
    })
    chat_properties["context_actions"] = _obj({"conversation": action_schema, "project": project_action_schema})
    chat = _obj(chat_properties, required=[key for key in chat_properties if key != "fontSize"])

    nav_properties = {
        "width": _integer(180, 560), "collapsedWidth": _integer(64, 120),
        "padX": _integer(0, 48), "padY": _integer(0, 48), "rowX": _integer(0, 48),
        "rowY": _integer(0, 48), "rowGap": _integer(0, 48), "groupGap": _integer(0, 48),
        "iconGap": _integer(0, 48), "headerX": _integer(0, 48), "headerY": _integer(0, 48),
        "footerX": _integer(0, 48), "footerY": _integer(0, 48),
        "allowCollapse": _boolean(), "collapsedMenus": _boolean(), "initialCollapsed": _boolean(),
        "collapsedNew": _boolean(),
    }
    front_nav = _obj({key: value for key, value in nav_properties.items() if key != "collapsedWidth"})
    admin_nav = _obj({key: value for key, value in nav_properties.items() if key != "collapsedNew"})
    bottom = _obj({"size": {"type": "integer", "enum": [18, 20, 24]},
                   "rows": {"type": "integer", "enum": [1, 2]},
                   "limit": {"type": "integer", "enum": [2, 3, 5, 8]}})
    list_schema = _obj({key: _boolean() for key in LIST_DEFAULT})
    return _obj({
        "menus": _array(menu, maximum=256),
        "groups": _array(group, maximum=128),
        "frontDefault": _string(128, 1), "adminDefault": _string(128, 0),
        "showSwitch": _boolean(), "rememberDays": _integer(1, 30),
        "chat": chat,
        "nav": _obj({"front": front_nav, "admin": admin_nav}),
        "bottom": _obj({"front": bottom, "admin": bottom}),
        "list": list_schema,
        "footerLayout": {"type": "string", "enum": ["compact", "twoRows"]},
    })


def validate_layout(config, catalog, *, require_admin=False):
    if not isinstance(config, dict):
        raise ConfigValidationError("invalid_layout_object")
    # Reuse the exact same generic structural schema that is embedded in the
    # tenant settings declaration, then enforce relationships to this snapshot.
    from dsh_plugin_sdk.configuration import validate_configuration
    raw = json.dumps(config, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    validate_configuration({"layout_json": {
        "type": "string", "format": "json", "contentSchema": layout_content_schema(), "maxLength": 65536,
    }}, {"layout_json": raw})
    if config["chat"]["showConversationIcon"] is not False or config["chat"]["pinnedMark"] is not True:
        raise ConfigValidationError("fixed_chat_icon_behavior")
    if config["nav"]["front"]["width"] != config["chat"]["width"]:
        raise ConfigValidationError("front_width_must_match_chat_width")
    if config["nav"]["front"]["initialCollapsed"] != config["chat"]["initialCollapsed"]:
        raise ConfigValidationError("front_initial_collapsed_must_match")
    module_order = config["chat"]["moduleOrder"]
    if len(set(module_order)) != len(MODULES) or set(module_order) != set(MODULES):
        raise ConfigValidationError("invalid_chat_module_order")

    known = {entry["id"]: entry for entry in catalog if isinstance(entry, dict) and isinstance(entry.get("id"), str)}
    menu_ids = set()
    group_ids = set()
    groups = {}
    for group in config["groups"]:
        if group["id"] in group_ids:
            raise ConfigValidationError("duplicate_group_id")
        group_ids.add(group["id"])
        groups[group["id"]] = group["side"]
    for menu in config["menus"]:
        entry_id = menu["id"]
        if entry_id in menu_ids:
            raise ConfigValidationError("duplicate_menu_id")
        menu_ids.add(entry_id)
        declared = known.get(entry_id)
        if declared is None:
            raise ConfigValidationError("navigation_entry_unavailable")
        if menu["side"] != declared["side"]:
            raise ConfigValidationError("navigation_entry_side_mismatch")
        if groups.get(menu["group"]) != menu["side"]:
            raise ConfigValidationError("menu_group_side_mismatch")
        if declared.get("protected") is True and menu["visible"] is not True:
            raise ConfigValidationError("protected_navigation_entry_required")
    for entry_id, declared in known.items():
        if declared.get("protected") is True:
            if entry_id not in menu_ids:
                raise ConfigValidationError("protected_navigation_entry_required")
            menu = next(item for item in config["menus"] if item["id"] == entry_id)
            if menu["visible"] is not True:
                raise ConfigValidationError("protected_navigation_entry_required")

    for side in SIDES:
        default_id = config["frontDefault"] if side == "front" else config["adminDefault"]
        if default_id:
            menu = next((item for item in config["menus"] if item["id"] == default_id), None)
            if menu is None or menu["side"] != side or menu["visible"] is not True or default_id not in known:
                raise ConfigValidationError("invalid_default_navigation_entry")
        elif require_admin or side == "front":
            raise ConfigValidationError("default_navigation_entry_required")
    if any(m["placement"] != "sidebar" for m in config["menus"]):
        raise ConfigValidationError("fde_sidebar_only")
    if config["showSwitch"] is True and not any(item["side"] == "admin" for item in catalog):
        raise ConfigValidationError("admin_switch_without_admin_catalog")
    return deepcopy(config)


def merge_layout(raw_config, catalog, *, include_missing=True):
    """Drop stale IDs, add newly declared pages, and preserve existing presentation fields."""
    available = {entry["id"]: entry for entry in catalog if isinstance(entry, dict)
                 and isinstance(entry.get("id"), str) and entry["id"] not in RETIRED_DIRECT_ENTRIES}
    config = deepcopy(raw_config) if isinstance(raw_config, dict) else default_config(catalog)
    if isinstance(config.get("chat"), dict):
        config["chat"].setdefault("fontSize", 13)
    groups = config.get("groups") if isinstance(config.get("groups"), list) else []
    menus = config.get("menus") if isinstance(config.get("menus"), list) else []
    clean_menus = []
    seen = set()
    for item in menus:
        if not isinstance(item, dict) or item.get("id") not in available or item["id"] in seen:
            continue
        entry = available[item["id"]]
        if item.get("side") != entry.get("side"):
            continue
        seen.add(item["id"])
        if entry.get("protected") is True:
            item["visible"] = True
        clean_menus.append(item)
    config["groups"] = groups
    config["menus"] = clean_menus
    if include_missing:
        defaults = default_config(catalog)
        known_groups = {group.get("id") for group in groups if isinstance(group, dict)}
        baseline_groups = {group["id"]: group for group in defaults["groups"]}
        for item in defaults["menus"]:
            if item["id"] in seen:
                continue
            if item["group"] not in known_groups:
                groups.append(deepcopy(baseline_groups[item["group"]]))
                known_groups.add(item["group"])
            clean_menus.append(deepcopy(item))
    config["groups"] = groups
    config["menus"] = clean_menus
    visible = {(item["id"], item["side"]) for item in clean_menus if item.get("visible") is True}
    for field, side in (("frontDefault", "front"), ("adminDefault", "admin")):
        current = config.get(field)
        if (current, side) not in visible or current not in available:
            candidate = next(
                (entry["id"] for entry in catalog if entry["side"] == side and (entry["id"], side) in visible), "")
            config[field] = candidate
    if not any(entry["side"] == "admin" for entry in catalog):
        config["showSwitch"] = False
    else:
        config.setdefault("showSwitch", True)
    if not isinstance(config.get("chat"), dict):
        config["chat"] = deepcopy(CHAT_DEFAULT)
    if not isinstance(config.get("nav"), dict):
        config["nav"] = deepcopy(NAV_DEFAULT)
    if not isinstance(config.get("bottom"), dict):
        config["bottom"] = {"front": deepcopy(BOTTOM_DEFAULT), "admin": deepcopy(BOTTOM_DEFAULT)}
    if not isinstance(config.get("list"), dict):
        config["list"] = dict(LIST_DEFAULT)
    if not isinstance(config.get("rememberDays"), int) or isinstance(config.get("rememberDays"), bool) or not 1 <= config["rememberDays"] <= 30:
        config["rememberDays"] = 7
    return config
