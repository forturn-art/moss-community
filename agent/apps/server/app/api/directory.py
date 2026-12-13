"""Public same-tenant directory HTTP entry; consumes the directory service."""
from fastapi import Depends, HTTPException, Query
from dsh_plugin_runtime.adapters import principal_from_account


def create_handlers(*, get_directory, get_current_account):
    def list_directory(q: str = "", org_id: str | None = None,
                       limit: int = Query(100, ge=0, le=500), offset: int = Query(0, ge=0),
                       acct: dict = Depends(get_current_account)):
        directory = get_directory()
        if directory is None:
            raise HTTPException(503, "同租户用户目录暂不可用")
        users = directory.list_users(principal_from_account(acct), query=q,
                                     org_id=org_id, limit=limit, offset=offset)
        return {"users": users}
    return {"list_directory": list_directory}
