"""Memory execution: equivalent handlers with explicit dynamic dependencies."""
from __future__ import annotations
from fastapi import HTTPException


def create_handlers(*,
    get_MEMORY_SWITCHES,
    _call__effective_memory_config,
    get_context_config_store,
    get_conv_store,
    get_memory_store,
):
    def _personal_memory_config(acct: dict) -> dict:
        """R11-V06：前台个人记忆设置——个人三开关 + 租户生效限额，不含后台运行配置。"""
        prefs = get_memory_store().get_user_preferences(acct["account_id"], acct["tenant_id"])
        tenant_cfg = get_context_config_store().get_config(acct["tenant_id"])
        return {
            "memory_enabled": bool(prefs.get("memory_enabled", True)),
            "memory_auto_capture": bool(prefs.get("memory_auto_capture", True)),
            "memory_tool_capture": bool(prefs.get("memory_tool_capture", True)),
            # available：租户是否启用记忆（个人开关之外的总闸）
            "available": bool(tenant_cfg.get("memory_enabled", True)),
            # 租户生效限额（用于前台字数上限显示，不在前台可写）
            "memory_custom_limit": int(tenant_cfg.get("memory_custom_limit", 2000)),
            "memory_style_limit": int(tenant_cfg.get("memory_style_limit", 500)),
            "memory_auto_limit": int(tenant_cfg.get("memory_auto_limit", 2000)),
            "memory_project_context_limit": int(tenant_cfg.get("memory_project_context_limit", 800)),
        }


    def _effective_memory_config(account_id: str, tenant: str) -> dict:
        cfg = get_context_config_store().get_config(tenant)
        prefs = get_memory_store().get_user_preferences(account_id, tenant)
        return {**cfg, **{key: bool(cfg.get(key, True) and prefs.get(key, True)) for key in get_MEMORY_SWITCHES()}}


    def _schedule_memory_capture(account_id: str, tenant: str, conversation_id: str,
                                 user_msg: str, assistant_msg: str, source: str = "chat", observation=None) -> bool:
        from ..model_observation import safe_background_state, observation_context, background_observation
        if observation is None:
            context = observation_context()
            if context.get('run_id'):
                observation = background_observation(get_conv_store().db_path,
                    {'account_id':account_id,'tenant_id':tenant},context['run_id'],conversation_id,'memory')
        try:
            cfg = _call__effective_memory_config(account_id, tenant)
            key = "memory_tool_capture" if source == "tool" else "memory_auto_capture"
            if not cfg.get("memory_enabled", True) or not cfg.get(key, True):
                safe_background_state(observation,'skipped')
                return False
            generation = get_memory_store().get_user_preferences(account_id,tenant)["memory_generation"]
            accepted = get_memory_store().enqueue_capture(account_id,tenant,conversation_id=conversation_id,
                user_msg=user_msg,assistant_msg=assistant_msg,source=source,generation=generation,
                observation_context=(observation or {}).get('context',{}))['accepted']
            safe_background_state(observation,'queued' if accepted else 'skipped')
            return accepted
        except Exception:
            safe_background_state(observation,'failed')
            return False

    def _require_owned_memory(memory_type: str, memory_id: str, acct: dict) -> None:
        if memory_type == "user_memory":
            records = [get_memory_store().get_user_memory(acct["account_id"], acct["tenant_id"], layer)
                       for layer in ("auto", "writing_style", "custom_instructions")]
            if any(record and record["id"] == memory_id for record in records):
                return
        elif memory_type == "project_context":
            record = get_memory_store().get_project_context_by_id(memory_id, acct["account_id"], acct["tenant_id"])
            if record and record["account_id"] == acct["account_id"] and record["tenant_id"] == acct["tenant_id"]:
                return
        elif memory_type == "project_document":
            if get_memory_store().get_project_document(memory_id, acct["account_id"], acct["tenant_id"]):
                return
        raise HTTPException(status_code=404, detail="记忆记录不存在")


    def _require_memory_project(pid: str, acct: dict):
        project = get_conv_store().get_project(pid, tenant=acct["tenant_id"], owner_account_id=acct["account_id"])
        if not project or project["tenant"] != acct["tenant_id"]:
            raise HTTPException(status_code=404, detail="项目不存在")
        return project


    return {
        '_personal_memory_config': _personal_memory_config,
        '_effective_memory_config': _effective_memory_config,
        '_schedule_memory_capture': _schedule_memory_capture,
        '_require_owned_memory': _require_owned_memory,
        '_require_memory_project': _require_memory_project,
    }
