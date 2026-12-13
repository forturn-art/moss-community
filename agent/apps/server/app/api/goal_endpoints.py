"""Goal endpoints: equivalent handlers with explicit dynamic dependencies."""
from __future__ import annotations
from .request_models import GoalStatusRequest
from fastapi import Depends
from fastapi import HTTPException


def create_handlers(*,
    get_current_account,
    get_goal_store,
):
    def list_goals(acct: dict = Depends(get_current_account)):
        """当前账号的目标列表（进行中优先）。"""
        return [goal for goal in get_goal_store().list(account_id=acct["account_id"])
                if goal.get("tenant") == acct["tenant_id"]]


    def set_goal_status(gid: str, req: GoalStatusRequest, acct: dict = Depends(get_current_account)):
        """目标状态流转：complete（完成）/ blocked（受阻）/ active（恢复继续）。"""
        own = next((goal for goal in list_goals(acct) if goal["id"] == gid), None)
        if own is None:
            raise HTTPException(status_code=404, detail="目标不存在")
        g = get_goal_store().set_status(gid, req.status)
        if g is None:
            raise HTTPException(status_code=404, detail="目标不存在")
        return g


    return {
        'list_goals': list_goals,
        'set_goal_status': set_goal_status,
    }
