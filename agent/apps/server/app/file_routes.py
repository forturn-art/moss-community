"""Authorized artifact status, persistence and format-preview endpoints."""
from pathlib import Path
from dsh_plugin_runtime.file_access import scoped_file_access
from tempfile import TemporaryDirectory
from fastapi import Depends, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel

class FileRenameRequest(BaseModel):
    name: str


def install_file_routes(app, account_dependency, get_store, disk_path, call, principal, get_storage_control=None, get_conv_store=None):
    from .file_intake_routes import install_intake_routes
    install_intake_routes(app,account_dependency,principal,get_conv_store)
    from .dataset_routes import install_dataset_routes
    install_dataset_routes(app,account_dependency,get_store,disk_path,principal,get_storage_control)
    @app.get('/api/v1/files/{fid}/status')
    def status(fid: str, account: dict=Depends(account_dependency)):
        from .api._library_file_bridge import file_status
        return file_status(fid,principal(account))

    def change_lifecycle(action,fid,account):
        from .api._library_file_bridge import file_status,upload_action
        info=file_status(fid,principal(account))
        return upload_action({'action':action,'file_ref':fid,'expected_version':info['version'],
                             'idempotency_key':f'http-{action}-{fid}-{info["version"]}'},principal(account))

    @app.post('/api/v1/files/{fid}/save')
    def save(fid: str, account: dict=Depends(account_dependency)):
        return change_lifecycle('save',fid,account)

    @app.post('/api/v1/files/{fid}/restore')
    def restore(fid: str, account: dict=Depends(account_dependency)):
        return change_lifecycle('restore',fid,account)

    @app.get('/api/v1/files/{fid}/preview-sheet')
    def preview_sheet(fid: str,sheet: str='',account: dict=Depends(account_dependency)):
        from .service_providers.library_files import HostedFileAccessService
        from .api._library_file_bridge import describe,http_error
        from dsh_plugin_runtime.host import HostError
        identity=principal(account)
        try:
            with HostedFileAccessService().snapshot(fid,identity) as snapshot:
                source=snapshot['path']
                if source.suffix.lower()!='.xlsx':raise HTTPException(415,'此格式不支持工作表预览')
                with scoped_file_access(identity,read_files=[source]):
                    reply=call('file','invoke',{'action':'inspect_office','path':str(source),'sheet':sheet,'range':'A1:AD200'},identity)
                if not reply.get('ok') or not isinstance(reply.get('result'),dict):raise ValueError('sheet_preview_failed')
                fresh=describe(fid,identity)
                if (fresh['version'],fresh['sha256'])!=(snapshot['version'],snapshot['sha256']):raise ValueError('file_changed')
                return reply['result']
        except (ValueError,HostError,RuntimeError,PermissionError) as exc:http_error(exc)

    @app.get('/api/v1/files/{fid}/preview-pdf')
    def preview_pdf(fid: str,account: dict=Depends(account_dependency)):
        from .service_providers.library_files import HostedFileAccessService
        from .api._library_file_bridge import describe,http_error
        from dsh_plugin_runtime.host import HostError
        identity=principal(account)
        try:
            with HostedFileAccessService().snapshot(fid,identity) as snapshot:
                source=snapshot['path']
                if source.suffix.lower() not in ('.doc','.docx'):raise HTTPException(415,'此格式不提供文档排版预览')
                with TemporaryDirectory(prefix='dsh-preview-') as directory:
                    output=Path(directory)/'preview.pdf'
                    with scoped_file_access(identity,read_files=[source],write_files=[output]):
                        reply=call('file','invoke',{'action':'convert','path':str(source),'to_format':'pdf','out_path':str(output)},identity)
                    if not reply.get('ok') or not output.is_file():raise HTTPException(503,'排版预览暂不可用，已改用内容预览')
                    content=output.read_bytes()
                    if not content.startswith(b'%PDF'):raise HTTPException(503,'排版预览暂不可用，已改用内容预览')
                fresh=describe(fid,identity)
                if (fresh['version'],fresh['sha256'])!=(snapshot['version'],snapshot['sha256']):raise ValueError('file_changed')
                return Response(content,media_type='application/pdf',headers={'Cache-Control':'private, no-store'})
        except (ValueError,HostError,RuntimeError,PermissionError) as exc:http_error(exc)

    @app.patch('/api/v1/files/{fid}/name')
    def rename_file(fid: str,req: FileRenameRequest,account: dict=Depends(account_dependency)):
        from .api._library_file_bridge import human_mutation
        return human_mutation('rename',fid,principal(account),name=req.name)

