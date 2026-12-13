"""Development feedback: equivalent handlers with explicit dynamic dependencies."""
from __future__ import annotations
from .request_models import DevFeedbackMarkRequest
from .request_models import DevFeedbackRequest
from fastapi import Depends
from fastapi import HTTPException


def create_handlers(*,
    get_audit_store,
    get_current_account,
    require_permission,
):
    def retired():
        raise HTTPException(status_code=410, detail={
            'code':'development_feedback_retired',
            'message':'旧台账写入入口已停用，请在Bug 台查看历史和处理问题。',
            'plugin_id':'diagnostics',
        })

    def record_dev_feedback(req: DevFeedbackRequest, acct: dict = Depends(get_current_account)):
        retired()


    def list_dev_feedback(status: str = "", limit: int = 200, acct: dict = Depends(require_permission("platform:admin"))):
        """后台「开发问题台账」读取（仅平台管理员）；status=open 只看未处理，空=全部。"""
        return get_audit_store().list_dev_feedback(limit, status)


    def mark_dev_feedback(fid: str, req: DevFeedbackMarkRequest, acct: dict = Depends(require_permission("platform:admin"))):
        retired()


    def delete_dev_feedback(fid: str, acct: dict = Depends(require_permission("platform:admin"))):
        retired()


    return {
        'record_dev_feedback': record_dev_feedback,
        'list_dev_feedback': list_dev_feedback,
        'mark_dev_feedback': mark_dev_feedback,
        'delete_dev_feedback': delete_dev_feedback,
    }
