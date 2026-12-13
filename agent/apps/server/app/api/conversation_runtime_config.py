"""Versioned tenant budgets and execution modes; personal selection API factory."""
from __future__ import annotations

from contextlib import nullcontext

from fastapi import Depends, HTTPException

from ..conversation_runtime_config import RevisionConflict
from ..execution_modes import mode_catalog, resolve_mode
from ..execution_mode_catalog import readiness_reason_descriptor
from dsh_plugin_sdk.localization import MessageDescriptor
from .request_models import ConversationExecutionModeRequest, ConversationRuntimeConfigRequest


def create_handlers(*, get_runtime_store, get_current_account, require_config_write_tenant,
                    get_conv_store=None, get_mode_catalog=None, get_active_turn=None,
                    own_conversation=None, get_selection_guard=None):
    def get_config(tenant_id: str | None = None, acct: dict = Depends(get_current_account)):
        tid = require_config_write_tenant(acct, tenant_id)
        return get_runtime_store().get(tid)

    def put_config(req: ConversationRuntimeConfigRequest, tenant_id: str | None = None, acct: dict = Depends(get_current_account)):
        tid = require_config_write_tenant(acct, tenant_id)
        values = {k: v for k, v in req.model_dump(exclude={"expected_revision"}).items() if v is not None}
        try:
            return get_runtime_store().put(values, tid, req.expected_revision)
        except RevisionConflict:
            raise HTTPException(status_code=409, detail="配置已被其他人修改，请重读后合并")
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc))

    def identity(acct):
        if not acct.get("tenant_id") or not acct.get("account_id"):
            raise HTTPException(401, "缺可信账号身份")
        return acct["tenant_id"], acct["account_id"]

    def own(cid, acct, *, allow_archived=False, allow_legacy_read=False):
        if get_conv_store is None:
            raise HTTPException(503, "会话存储不可用")
        conv = own_conversation(cid, acct) if own_conversation else get_conv_store().get(cid)
        tid, aid = identity(acct)
        legacy_read = bool(allow_legacy_read and own_conversation and conv and not conv.get("owner_account_id"))
        if (not conv or conv.get("tenant") != tid or (conv.get("owner_account_id") != aid and not legacy_read)
                or (not allow_archived and (conv.get("archived") or conv.get("status") == "archived"))):
            raise HTTPException(404, "会话不存在")
        return conv

    def availability(acct, cid):
        if get_mode_catalog is None:
            raise HTTPException(503, "执行方式就绪目录不可用")
        result = get_mode_catalog(acct, cid)
        if not isinstance(result, dict):
            raise HTTPException(503, "执行方式就绪目录无效")
        return result

    def get_execution_modes(conversation_id: str | None = None, acct: dict = Depends(get_current_account)):
        tid, aid = identity(acct)
        if conversation_id:
            own(conversation_id, acct, allow_archived=True, allow_legacy_read=True)
        snapshot = get_runtime_store().get(tid)
        preference = (get_runtime_store().get_mode_preference(tid, aid, conversation_id)
                      if conversation_id else {"execution_mode": None, "revision": 0})
        try:
            ready = availability(acct, conversation_id)
            modes = mode_catalog(snapshot, ready)
        except ValueError as exc:
            raise HTTPException(503, str(exc))
        selected = preference["execution_mode"] or snapshot["values"]["execution_modes"]["default_mode"]
        if selected not in {mode["id"] for mode in modes}:
            raise HTTPException(422, "未知执行方式")
        # HTTP-only display copies. The execution catalog remains the original mapping.
        display_modes = []
        for mode in modes:
            display = dict(mode)
            if mode['id'] == 'dsh_native':
                for field in ('label', 'description'):
                    display[field + '_descriptor'] = MessageDescriptor(
                        'platform.common', 'modelMode.native.' + field, {}, mode[field]).to_dict()
                if not mode['available']:
                    original = ready.get(mode['id'])
                    descriptor = readiness_reason_descriptor(original)
                    # These two messages are born in mode_catalog's structural defaults.
                    if original is None:
                        descriptor = MessageDescriptor('platform.common', 'modelMode.native.dependencies', {}, mode['reason']).to_dict()
                    elif not original.get('reason'):
                        descriptor = MessageDescriptor('platform.common', 'modelMode.dependencies', {}, mode['reason']).to_dict()
                    if descriptor is not None:
                        display['reason_descriptor'] = descriptor
            display_modes.append(display)
        return {"modes": display_modes, "default_mode": snapshot["values"]["execution_modes"]["default_mode"],
                "selected_mode": selected, "config_revision": snapshot["revision"],
                "selection_revision": preference["revision"], "effective_from": "next_turn"}

    def put_execution_mode(conversation_id: str, req: ConversationExecutionModeRequest,
                           acct: dict = Depends(get_current_account)):
        with get_selection_guard() if get_selection_guard else nullcontext():
            tid, aid = identity(acct)
            own(conversation_id, acct)
            if get_active_turn is None:
                raise HTTPException(503, "会话运行状态不可用")
            # Callback uses ConversationRunStore.turn_status and may also report active_for.
            active = get_active_turn(conversation_id, acct)
            if not isinstance(active, dict) or type(active.get("busy")) is not bool:
                raise HTTPException(503, "会话运行状态无效")
            if active["busy"]:
                raise HTTPException(409, "会话正在执行，请本轮结束后切换")
            conv_store = get_conv_store()
            if not callable(getattr(conv_store, "get_pending", None)):
                raise HTTPException(503, "待确认操作状态不可用")
            pending = conv_store.get_pending(conversation_id)
            if pending and pending.get("kind") == "plugin_confirmation":
                raise HTTPException(409, "会话有待确认操作，请完成或取消后切换")
            snapshot = get_runtime_store().get(tid)
            try:
                resolve_mode(snapshot, requested=req.execution_mode, availability=availability(acct, conversation_id))
                get_runtime_store().put_mode_preference(tid, aid, conversation_id, req.execution_mode, req.expected_revision)
            except RevisionConflict:
                raise HTTPException(409, "执行方式已被修改，请重读后切换")
            except ValueError as exc:
                raise HTTPException(422, str(exc))
            return get_execution_modes(conversation_id, acct)

    return {"get_config": get_config, "put_config": put_config,
            "get_execution_modes": get_execution_modes, "put_execution_mode": put_execution_mode}
