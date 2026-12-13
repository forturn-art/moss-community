"""Personal settings through the hosted memory contract; trials use the same agent."""
from __future__ import annotations
import time
from fastapi import Depends, HTTPException
from fastapi.responses import StreamingResponse
from .request_models import ConversationSettingsRequest, ConversationTrialRequest


def create_handlers(*, get_memory_store, get_current_account, get_context_config_store, run_dialogue, ndjson):
    def settings_for(acct):
        snapshot = get_memory_store().get_conversation_settings(acct["account_id"], acct["tenant_id"])
        config = get_context_config_store().get_config(acct["tenant_id"])
        return {**snapshot, "memory_enabled": bool(snapshot["memory_enabled"] and config.get("memory_enabled", True))}

    def get_settings(acct: dict = Depends(get_current_account)):
        return settings_for(acct)

    def put_settings(req: ConversationSettingsRequest, acct: dict = Depends(get_current_account)):
        get_memory_store().set_conversation_mode(acct["account_id"], acct["tenant_id"], req.mode, req.expected_version, **req.model_dump(exclude_none=True, exclude={"mode", "expected_version"}))
        return settings_for(acct)

    def trial(req: ConversationTrialRequest, acct: dict = Depends(get_current_account)):
        if not req.msg.strip():
            raise HTTPException(422, "试用内容不能为空")
        snapshot = settings_for(acct)
        snapshot = {**snapshot, "mode": req.mode,
                    "writing_style": {"content": req.writing_style, "version": "trial"},
                    "missing_information": req.missing_information or snapshot.get("missing_information", "ask")}

        def stream():
            started = time.monotonic()
            state = {}
            try:
                answer = yield from run_dialogue(req.msg, [], tenant=acct["tenant_id"],
                    account_id=acct["account_id"], account=acct, conversation_id=None,
                    settings_override=snapshot, trial=True, status_holder=state)
                yield ndjson({"type": "answer", "text": answer})
            except Exception:
                yield ndjson({"type": "run_state", "state": "failed"})
                yield ndjson({"type": "error", "error": "试用未完成，请稍后重试。"})
            yield ndjson({"type": "trial_usage", "elapsed": round(time.monotonic() - started, 3),
                          "usage": (state.get("output") or {}).get("usage")})
            yield ndjson({"type": "done"})
        return StreamingResponse(stream(), media_type="application/x-ndjson", headers={"Cache-Control": "no-store"})

    return {"settings_for": settings_for, "get_settings": get_settings, "put_settings": put_settings, "trial": trial}
