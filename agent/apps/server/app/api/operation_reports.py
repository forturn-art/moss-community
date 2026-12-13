"""Operation reports: equivalent handlers with explicit dynamic dependencies."""
from __future__ import annotations
from fastapi import Depends, HTTPException


def create_handlers(*,
    _capability_calls_stats,
    _own_conversation,
    _user_usage_stats,
    get_audit_store,
    get_chat_log_store,
    get_current_account,
    get_llm_usage_store,
    require_permission,
):
    def conversation_traces(cid: str, acct: dict = Depends(get_current_account)):
        """单会话完整轨迹（决定账 #42：轨迹回看 B 打底 + C 展开）。限本租户会话，返回 trajectory + reasoning。"""
        if _own_conversation(cid, acct) is None:
            raise HTTPException(status_code=404, detail="会话不存在")
        logs = get_chat_log_store().by_conversation(cid, tenant=acct["tenant_id"])
        # 只回带轨迹的 agent/能力执行轮次；trajectory 已由 _row 反序列化
        return [l for l in logs if l.get("trajectory")]


    def chat_logs_summary(acct: dict = Depends(require_permission("platform:admin"))):
        """对话日志分级别总结（仅平台管理员）：按路由/意图聚合统计。"""
        return get_chat_log_store().summary(tenant=acct["tenant_id"])


    def capability_calls_stats(acct: dict = Depends(require_permission("platform:admin"))):
        """能力调用统计（后台概览）：通用能力调用 + 工具型能力使用核心指标。"""
        return _capability_calls_stats()


    def operations_stats(acct: dict = Depends(require_permission("platform:admin"))):
        """运营数据聚合（后台「运营数据」三 tab）：用户使用 + 能力使用 + 审计汇总。

    仅平台管理员。汇总口径：
    - llm：直连主模型调用计量（token / 时长 / 按租户 / 按模型），见 LLMUsageStore.stats
    - conversation：对话运行概览（按路由/意图），见 ChatLogStore.summary
    - capabilities：能力/工具调用统计（含成功率、按能力排行、按天趋势）
    - audit：审计汇总（重要操作 important vs 日常操作 daily 计数）
    """
        from datetime import datetime
        audit_rows = get_audit_store().list_all(limit=10000)
        return {
            "generated_at": datetime.now().astimezone().isoformat(),
            "llm": get_llm_usage_store().stats(),
            "conversation": get_chat_log_store().summary(tenant=acct["tenant_id"]),
            "capabilities": _capability_calls_stats(),
            "users": _user_usage_stats(),
            "audit": {
                "important_count": sum(1 for r in audit_rows if r.get("op_type") == "important"),
                "daily_count": sum(1 for r in audit_rows if r.get("op_type") == "daily"),
            },
        }


    return {
        'conversation_traces': conversation_traces,
        'chat_logs_summary': chat_logs_summary,
        'capability_calls_stats': capability_calls_stats,
        'operations_stats': operations_stats,
    }
