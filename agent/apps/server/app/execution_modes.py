"""Stable execution-mode directory; no plugin imports or runtime side effects."""
from __future__ import annotations

MODE_IDS = ("dsh_native",)
RETIRED_MODE_IDS = frozenset({"general", "workflow", "expert"})
MODE_INFO = (
    {"id": "dsh_native", "label": "DSH原生会话", "description": "官方Agent执行获权工具与持续会话"},
)
DEFAULT_EXECUTION_MODES = {"enabled": list(MODE_IDS), "default_mode": "dsh_native"}


def read_mode_config(value):
    """Project preserved legacy configuration into the approved single mode.

    Reading never edits stored audit data or its revision; new writes are strict.
    """
    if (isinstance(value, dict) and set(value) == {"enabled", "default_mode"}
            and isinstance(value['enabled'], list) and value['enabled']
            and all(isinstance(mode, str) for mode in value['enabled'])
            and len(set(value['enabled'])) == len(value['enabled'])
            and all(mode in {*MODE_IDS, *RETIRED_MODE_IDS} for mode in value['enabled'])
            and value['default_mode'] in value['enabled']):
        return {"enabled": list(MODE_IDS), "default_mode": "dsh_native"}
    return validate_mode_config(value)


def validate_mode_config(value):
    if not isinstance(value, dict) or set(value) != {"enabled", "default_mode"}:
        raise ValueError("execution_modes必须包含enabled和default_mode")
    enabled = value["enabled"]
    if not isinstance(enabled, list) or not enabled or any(m not in MODE_IDS for m in enabled) or len(set(enabled)) != len(enabled):
        raise ValueError("启用方式必须为非空且不重复的已知方式列表")
    if value["default_mode"] not in enabled:
        raise ValueError("默认执行方式必须已启用")
    return {"enabled": list(enabled), "default_mode": value["default_mode"]}


def mode_catalog(snapshot, availability=None):
    values = snapshot.get("values", snapshot)
    config = read_mode_config(values.get("execution_modes", DEFAULT_EXECUTION_MODES))
    result = []
    for info in MODE_INFO:
        ready = (availability or {}).get(info["id"])
        if ready is None:
            ready = {"available": False, "reason": "原生执行依赖尚未就绪"}
        if not isinstance(ready, dict) or type(ready.get("available")) is not bool:
            raise ValueError("执行方式就绪信息无效")
        available = ready["available"]
        result.append({**info, "enabled": info["id"] in config["enabled"], "available": available,
                       "reason": "" if available else str(ready.get("reason") or "执行依赖尚未就绪")})
    return result


def resolve_mode(snapshot, requested=None, preference=None, availability=None):
    config = read_mode_config(snapshot.get("values", snapshot).get("execution_modes", DEFAULT_EXECUTION_MODES))
    if preference in RETIRED_MODE_IDS:
        preference = None
    selected = requested if requested is not None else preference if preference is not None else config["default_mode"]
    if selected not in MODE_IDS:
        raise ValueError("未知执行方式")
    mode = next(m for m in mode_catalog(snapshot, availability) if m["id"] == selected)
    if not mode["enabled"]:
        raise ValueError("执行方式已停用")
    if not mode["available"]:
        raise ValueError(mode["reason"])
    return dict(mode)
