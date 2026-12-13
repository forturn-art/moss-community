"""插件注册/发现（§4.3 资源 = 插件 = 独立服务）。

插件实现由独立会话开发，落在工作区根 `plugins/<plugin-id>/`（DESIGN.md + plugin.json + src/）。
本模块只做「发现 + 登记」平台侧：扫描 plugin.json 读取元数据，登记进资源库；不内嵌插件逻辑。
"""
from __future__ import annotations

import json
from .platform_paths import workspace_root

from dsh_plugin_runtime.host import is_retired_plugin
from dsh_plugin_runtime.development_sources import SourceValidationError, validate_development_sources

# apps/server/app/plugin_registry.py → 工作区根
WORKSPACE_ROOT = workspace_root()
PLUGINS_DIR = WORKSPACE_ROOT / "plugins"


def discover_plugins() -> list[dict]:
    """扫描 plugins/*/plugin.json，返回插件元数据清单（含 dir 名）。"""
    from .hosting import get_host
    try:
        host=get_host()
    except RuntimeError:
        host=None
    approved=host.manifests if getattr(host,'native_lifecycle',False) is True else None
    out: list[dict] = []
    if not PLUGINS_DIR.exists():
        return out
    for meta_file in sorted(PLUGINS_DIR.glob("*/plugin.json")):
        try:
            meta = json.loads(meta_file.read_text(encoding="utf-8"))
            if is_retired_plugin(meta.get("plugin_type"), meta):
                continue
            if approved is not None and meta.get("plugin_type") not in approved:
                continue
            try:
                validate_development_sources(meta.get('development_sources'))
            except SourceValidationError as exc:
                # Safe field locations are visible; malformed raw values are not.
                meta.pop('development_sources', None)
                meta['development_sources_error'] = str(exc)
            meta["dir"] = meta_file.parent.name
            out.append(meta)
        except Exception:
            continue
    return out


def read_plugin_meta(plugin_type: str) -> dict | None:
    """按 plugin_type 查找插件元数据（目录名可能为下划线，与 plugin_type 不一致，故扫描匹配）。"""
    for meta in discover_plugins():
        if meta.get("plugin_type") == plugin_type:
            if meta.get('development_sources_error'):
                raise SourceValidationError(meta['development_sources_error'])
            return meta
    return None
