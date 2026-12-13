"""Authenticated, bounded protocol adapters to the sole library writer."""
import json
import time
from fastapi import Depends, HTTPException, Request

MAX_BODY = 360 * 1024


def install_intake_routes(app, account_dependency, principal, get_conv_store=None):
    async def bounded(request):
        body=bytearray()
        async for chunk in request.stream():
            body.extend(chunk)
            if len(body)>MAX_BODY:raise HTTPException(413,'上传块过大，请按256KiB分块')
        try:value=json.loads(body)
        except (ValueError,UnicodeError):raise HTTPException(400,'无效请求') from None
        if not isinstance(value,dict):raise HTTPException(400,'无效请求')
        return value

    @app.post('/api/v1/file-intake/uploads')
    async def upload(request: Request, account: dict=Depends(account_dependency)):
        from .api._library_file_bridge import upload_action
        q=await bounded(request);method=q.get('action')
        if method not in ('begin','append','seal','publish','status','cancel'):
            raise HTTPException(400,'invalid_upload_action')
        if method=='begin':
            if q.get('purpose','file-intake')!='file-intake':raise HTTPException(400,'invalid_upload_purpose')
            q={**q,'purpose':'file-intake'}
        # The adapter issues a fresh instance-bound action after authentication.
        # No model/plugin can manufacture or resume the opaque action itself.
        import asyncio
        return await asyncio.to_thread(upload_action,q,principal(account),deadline=time.monotonic()+115)

    @app.post('/api/v1/file-intake/preprocess')
    async def preprocess(request: Request, account: dict=Depends(account_dependency)):
        from .api._library_file_bridge import http_error
        from .service_providers._resource_library_bridge import _host,_result
        from .trusted_actions import trusted_call
        from dsh_plugin_runtime.host import HostError
        q=await bounded(request);method=q.get('action');p=principal(account)
        if method=='create':
            scope=q.get('scope','project')
            if scope=='personal':
                if any(key in q for key in ('project_id','folder_id')):
                    raise HTTPException(400,'invalid_preprocess_request')
            elif scope=='project':
                if get_conv_store is None:raise HTTPException(503,'project_service_unavailable')
                project=get_conv_store().get_project(q.get('project_id'),tenant=p.tenant_id,owner_account_id=p.account_id)
                if not project or not project.get('folder_id'):raise HTTPException(404,'project_not_found')
                if 'folder_id' in q and q['folder_id']!=project['folder_id']:raise HTTPException(409,'project_folder_changed')
                q={**q,'folder_id':project['folder_id']}
            else:raise HTTPException(400,'invalid_preprocess_request')
        payload={'action':'preprocess','request':q,'deadline':time.monotonic()+115}
        host=_host()
        try:
            import asyncio
            if method in ('list','status','parts'):
                return _result(await asyncio.to_thread(host.call,'resource-library','query',payload,p))
            if method not in ('create','attach','advance','pause','hide'):raise HTTPException(400,'invalid_preprocess_action')
            return _result(await asyncio.to_thread(trusted_call,host,'resource-library','preprocess.'+method,payload,p,deadline=payload['deadline']))
        except (ValueError,HostError,RuntimeError,PermissionError) as exc:http_error(exc)

    @app.post('/api/v1/file-intake/confirm-set')
    async def confirm_set(request: Request, account: dict=Depends(account_dependency)):
        from .api._library_file_bridge import http_error
        from .service_providers._resource_library_bridge import _host,_result
        from .trusted_actions import trusted_call
        from dsh_plugin_runtime.host import HostError
        q=await bounded(request)
        if set(q)!={'results','result_set_digest'}:raise HTTPException(400,'invalid_result_set')
        payload={'action':'dataset_confirm_set',**q}
        try:
            import asyncio
            return _result(await asyncio.to_thread(trusted_call,_host(),'resource-library','dataset.confirm_set',payload,principal(account)))
        except (ValueError,HostError,RuntimeError,PermissionError) as exc:http_error(exc)
