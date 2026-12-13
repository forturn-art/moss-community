"""Database access: equivalent handlers with explicit dynamic dependencies."""
from __future__ import annotations
from .request_models import DbConnectionCreateRequest
from .request_models import DbGrantRequest
from .request_models import SqlExecuteRequest
from fastapi import Depends
from fastapi import HTTPException


def create_handlers(*,
    get_audit_store,
    get_db_connection_store,
    get_current_account,
    principal_from,
    require_permission,
):
    def list_db_connections(acct: dict = Depends(get_current_account)):
        """列出数据库连接（按租户过滤：platform + 当前租户）。"""
        from ..database_services import DatabaseService
        return DatabaseService(get_db_connection_store(), get_audit_store()).connections(principal_from(acct))


    def manage_database(acct, action, payload):
        from ..database_services import DatabaseService
        try:
            return DatabaseService(get_db_connection_store(),get_audit_store()).manage(principal_from(acct),action,payload)
        except ValueError as exc:
            if str(exc) == 'connection_not_found':
                raise HTTPException(status_code=404,detail="连接不存在") from None
            raise HTTPException(status_code=422,detail="连接或授权范围不正确") from None


    def create_db_connection(req: DbConnectionCreateRequest, acct: dict = Depends(require_permission("platform:admin"))):
        """Legacy HTTP entry consumes the same public management service."""
        return manage_database(acct,'connection_save',{'connection':req.model_dump()})


    def delete_db_connection(conn_id: str, acct: dict = Depends(require_permission("platform:admin"))):
        manage_database(acct,'connection_delete',{'connection_id':conn_id})
        return {"ok":True}


    def create_db_grant(req: DbGrantRequest, acct: dict = Depends(require_permission("platform:admin"))):
        return manage_database(acct,'grant_save',{'grant':req.model_dump()})


    def sql_execute(req: SqlExecuteRequest, acct: dict = Depends(get_current_account)):
        """Execute registered business connections through the trusted gateway."""
        from ..sql_gateway import SQLGateway
        result = SQLGateway(get_db_connection_store(), get_audit_store()).execute(
            principal_from(acct), req.connection_id, req.sql, req.purpose,
            req.export_mode, params=req.params, limit=req.limit, timeout=req.timeout)
        if not result.ok:
            status = 404 if result.error_code == "not_found" else 403 if result.error_code in {
                "forbidden", "export_forbidden", "readonly_required", "object_forbidden",
                "sensitive_query_requires_projection", "internal_database_forbidden"} else 503 if result.error_code in {
                "driver_unavailable", "audit_unavailable", "connection_unavailable"} else 408 if result.error_code == "timeout" else 400
            raise HTTPException(status_code=status, detail={
                "error_code": result.error_code, "audit_id": result.audit_id,
                "message": "无权访问该查询" if status == 403 else "查询未完成，请核对连接或查询条件"})
        return {"connection_id": req.connection_id, "columns": result.meta["columns"],
                "rows": result.rows, "row_count": len(result.rows), "meta": result.meta,
                "audit_id": result.audit_id, "masked": result.masked}



    return {
        'list_db_connections': list_db_connections,
        'create_db_connection': create_db_connection,
        'delete_db_connection': delete_db_connection,
        'create_db_grant': create_db_grant,
        'sql_execute': sql_execute,
    }
