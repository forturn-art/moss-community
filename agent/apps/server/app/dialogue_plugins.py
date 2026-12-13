"""对话控制插件的路由表解析工具（历史遗留 · 决定账 #50）。

决定账 #48/#50：对话控制插件（kind=system + interface.mode=config_only）的
config_schema / default_config / 生命周期，真源已迁移到 plugins/*/plugin.json，
由 hosting 统一发现（apps/server/app/hosting.py 的 config_only_specs / effective_config）。

原 DIALOGUE_PLUGINS 字典（6 个：tool_display/markdown/retrieval/reasoning/style/guardrail）
已迁到对应 plugin.json，本文件不再维护二创副本。
parse_routes / routes_to_text 仅作为关键词路由表文本解析工具保留（无调用方时可按需删除）。
"""
from __future__ import annotations


def parse_routes(text: str) -> list[tuple[list[str], str, str]]:
    """解析关键词路由表文本：每行「关键词1、关键词2 => 类型:目标」。"""
    out = []
    for line in (text or "").splitlines():
        line = line.strip()
        if not line or "=>" not in line:
            continue
        lhs, rhs = line.split("=>", 1)
        kws = [k.strip() for k in lhs.replace("，", ",").replace("、", ",").split(",") if k.strip()]
        rhs = rhs.strip()
        if not kws or ":" not in rhs:
            continue
        rtype, target = rhs.split(":", 1)
        out.append((kws, rtype.strip(), target.strip()))
    return out


def routes_to_text(routes) -> str:
    return "\n".join("、".join(kws) + " => " + f"{rtype}:{target}" for kws, rtype, target in routes)


__all__ = ["parse_routes", "routes_to_text"]
