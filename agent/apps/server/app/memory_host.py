"""Legacy summary API compatibility: public forwarding only, no capture policy.

Current Native document learning is wired independently. Unsupported/rejected
public summary calls are never rewritten as success or direct-instance calls.
"""
from __future__ import annotations


def _memory_plugin(app) -> object | None:
    """取托管里的 memory 插件实例；未托管/未就绪返回 None。"""
    try:
        runtime = getattr(app.state, "plugin_runtime", None)
        if runtime is None:
            return None
        return runtime.host.get("memory")
    except Exception:
        return None


def _memory_call(app, operation, payload, principal):
    """Public execution boundary; rejected calls never fall back to the instance."""
    runtime = getattr(app.state, "plugin_runtime", None)
    if runtime is None:
        return None
    return runtime.host.call("memory", operation, payload, principal, origin="main_program")


def memory_summary(app, account: dict, scope: str = "personal"):
    """读取某范围记忆摘要（summary）；未托管/未就绪返回 None。"""
    plugin = _memory_plugin(app)
    if plugin is None:
        return None
    from dsh_plugin_runtime.adapters import principal_from_account
    principal = principal_from_account(account)
    return _memory_call(app, "query", {"operation": "summary", "scope": scope}, principal)
