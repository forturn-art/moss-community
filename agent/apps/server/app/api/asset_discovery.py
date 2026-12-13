"""Asset discovery: equivalent handlers with explicit dynamic dependencies."""
from __future__ import annotations
from fastapi import Depends


def create_handlers(*,
    get_current_account,
    get_store,
):
    def list_skills():
        """可用 skill（从正式能力聚合：skill 名 + 能力名 + 描述），供对话输入框 / 触发调用。"""
        skills = []
        for cap in get_store().list_all():
            active = get_store().active_spec(cap.id)
            if active is None:
                continue
            _v, spec = active
            if spec.ability.skill:
                skills.append({
                    "skill": spec.ability.skill,
                    "name": cap.name,
                    "description": spec.ability.description or spec.goal,
                })
        return skills


    def get_asset_usage(asset_type: str, asset_id: str, scene: str = "chat",
                        session_id: str | None = None, task_id: str | None = None,
                        acct: dict = Depends(get_current_account)):
        """统一使用判定（决定账 #58）：返回 resolve_usage 结果供前端治理面/卡片消费。"""
        from ..hosting import principal_from
        from ..asset_usage import resolve_usage
        result = resolve_usage(
            principal=principal_from(acct),
            asset_type=asset_type, asset_id=asset_id, scene=scene,
            session_id=session_id, task_id=task_id,
        )
        return {
            "selected": result.selected,
            "available": result.available,
            "effective": result.effective,
            "source": result.source.value,
            "reason_code": result.reason_code.value,
            "reason": result.reason,
        }


    return {
        'list_skills': list_skills,
        'get_asset_usage': get_asset_usage,
    }
