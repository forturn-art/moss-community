"""Library file HTTP handlers; storage, paths and identity supplied by main."""
import hashlib
import asyncio
import base64
import threading
import uuid
import time
from pathlib import Path
from ..service_providers.source_files import MAX_TABULAR_BYTES as MAX_SOURCE_BYTES
from fastapi import Depends, File, Form, Header, HTTPException, UploadFile
from pydantic import BaseModel

class FileFolderRequest(BaseModel):
    folder_id: str | None = None

class FileShareRequest(BaseModel):
    shared: bool = True

class FileFavoriteRequest(BaseModel):
    on: bool = True


def create_handlers(get_file_store, get_storage_control_store, get_files_dir, get_current_account,
                    _disk_path, _own_file, _own_file_write, _account_from_token_or_header,
                    hosting_call, principal_from, get_conv_store=None, own_conversation=None,
                    *, upload_bridge=None):
    def list_files(filter: str='all',q: str='',folder_id: str|None=None,acct: dict=Depends(get_current_account),include_intake: bool=False):
        from ._library_file_bridge import catalog
        return catalog('list_files',principal_from(acct),filter=filter,q=q,folder_id=folder_id,include_intake=include_intake)
    def set_file_folder(fid: str,req: FileFolderRequest,acct: dict=Depends(get_current_account)):
        from ._library_file_bridge import catalog,describe
        identity=principal_from(acct);describe(fid,identity)
        return catalog('move_file',identity,file_id=fid,folder_id=req.folder_id)

    def set_file_shared(fid: str, req: FileShareRequest, acct: dict = Depends(get_current_account)):
        """决定账 #55 阶段2：标记文件为本租户共享/取消共享（仅 owner 或 platform:admin 可操作）。"""
        from ..trusted_actions import trusted_call
        from ._library_file_bridge import _host,_result,http_error
        payload={'action':'set_file_shared','file_id':fid,'shared':req.shared}
        try:return _result(trusted_call(_host(),'resource-library','file.share',payload,principal_from(acct)))
        except (ValueError,RuntimeError,PermissionError) as exc:http_error(exc)

    async def upload_file(file: UploadFile = File(...), acct: dict = Depends(get_current_account),
                          purpose: str='', save_original: bool=False,
                          conversation_id: str | None = Form(None), terminal_id: str | None = Form(None)):
        if purpose not in ('','excel-intake') or type(save_original) is not bool:
            raise HTTPException(400,'invalid_upload_purpose')
        if purpose=='excel-intake' and Path(file.filename or '').suffix.lower() not in ('.xlsx','.csv'):
            raise HTTPException(415,'整理入库支持.xlsx和.csv')
        turn_journal = None
        turn_id = None
        if conversation_id:
            from ..conversation_runs import ConversationBusy, RunJournal
            if get_conv_store is None or own_conversation is None:
                raise HTTPException(404, '会话不存在')
            turn_journal = RunJournal(get_conv_store().db_path)
            try:
                with turn_journal.admission_guard():
                    if own_conversation(conversation_id, acct) is None:
                        raise HTTPException(404, '会话不存在')
                    turn_id = turn_journal.admit_turn(conversation_id, acct, terminal_id)
            except ConversationBusy as exc:
                raise HTTPException(409, '另外一个终端正在操作，此对话无法使用') from exc
        try:
            return await _upload_file_locked(file,acct,purpose=purpose,save_original=save_original)
        finally:
            if turn_journal is not None:
                turn_journal.release_turn(conversation_id, turn_id)

    async def _upload_file_locked(file,acct,*,purpose='',save_original=False):
        """Adapt the already-spooled HTTP upload to the unique hosted byte store."""
        if upload_bridge is None:
            from ._library_file_bridge import upload_action,file_status
        else:
            upload_action,file_status = upload_bridge
        deadline=time.monotonic()+120
        cancelled=threading.Event();identity=principal_from(acct)
        digest=hashlib.sha256();size=0;upload=None
        # UploadFile is the existing bounded-memory request spool. Scan and seek
        # it once; no second private disk copy or whole-file Python buffer.
        try:
            while True:
                if time.monotonic()>=deadline:raise HTTPException(408,'upload_timeout')
                chunk=await file.read(256*1024)
                if not chunk:break
                size+=len(chunk);digest.update(chunk)
                if purpose=='excel-intake' and size>MAX_SOURCE_BYTES:
                    raise HTTPException(413,'source_size_limit_exceeded')
            if file.size is not None and size!=file.size:raise HTTPException(409,'upload_size_changed')
            await file.seek(0)
            key='http-upload-'+uuid.uuid4().hex
            async def dispatch(request):
                return await asyncio.to_thread(upload_action,request,identity,
                    deadline=deadline,cancel_event=cancelled)
            upload=await dispatch({'action':'begin','name':file.filename or '',
                'content_type':file.content_type or 'application/octet-stream','size_bytes':size,
                'content_sha256':digest.hexdigest(),'idempotency_key':key,
                'purpose':purpose or 'ordinary','save_original':save_original})
            # Same-owner hash deduplication can finish at begin, including when
            # the account has reached its quota. It never exposes another owner.
            if upload.get('file_ref'):
                return await asyncio.to_thread(file_status,upload['file_ref'],identity)
            offset=0
            while True:
                chunk=await file.read(256*1024)
                if not chunk:break
                upload=await dispatch({'action':'append','upload_ref':upload['upload_ref'],
                    'offset':offset,'content_base64':base64.b64encode(chunk).decode('ascii')})
                offset+=len(chunk)
            if offset!=size:raise HTTPException(409,'upload_size_changed')
            upload=await dispatch({'action':'seal','upload_ref':upload['upload_ref'],
                                   'expected_version':upload['version']})
            upload=await dispatch({'action':'publish','upload_ref':upload['upload_ref'],
                'expected_version':upload['version'],'idempotency_key':key+'-publish'})
            return await asyncio.to_thread(file_status,upload['file_ref'],identity)
        except BaseException:
            cancelled.set()
            if upload and upload.get('upload_ref') and not upload.get('file_ref'):
                # Cancellation only aborts an unpublished transaction. A durable
                # published file is never removed to hide a late HTTP failure.
                try:
                    await asyncio.shield(asyncio.to_thread(upload_action,
                        {'action':'cancel','upload_ref':upload['upload_ref'],
                         'expected_version':upload['version'],
                         'idempotency_key':'http-cancel-'+upload['upload_ref']},identity))
                except Exception:
                    import logging
                    logging.getLogger(__name__).exception('Upload cancellation pending durable maintenance')
            raise

    def delete_file(fid: str,acct: dict=Depends(get_current_account)):
        from ._library_file_bridge import human_mutation
        human_mutation('delete',fid,principal_from(acct))
        return {'ok':True}

    def favorite_file(fid: str,req: FileFavoriteRequest,acct: dict=Depends(get_current_account)):
        from ._library_file_bridge import catalog,describe
        identity=principal_from(acct);describe(fid,identity)
        return catalog('set_favorite',identity,file_id=fid,on=req.on)

    def download_file(fid: str,token: str|None=None,authorization: str|None=Header(default=None)):
        from ._library_file_bridge import binary_response
        account=_account_from_token_or_header(token,authorization)
        if account is None:raise HTTPException(401,'未登录')
        return binary_response(fid,principal_from(account),attachment=True)

    def preview_file(fid: str,acct: dict=Depends(get_current_account)):
        from ._library_file_bridge import catalog,describe,http_error
        from ..service_providers.library_files import HostedFileAccessService
        from dsh_plugin_runtime.file_access import scoped_file_access
        from dsh_plugin_runtime.host import HostError
        identity=principal_from(acct)
        try:
            with HostedFileAccessService().snapshot(fid,identity) as snapshot:
                with scoped_file_access(identity,read_files=[snapshot['path']]):
                    from ..hosting import call_interface
                    reply=call_interface('attachment.invoke.v1','invoke',{'action':'extract_document','path':str(snapshot['path']),'format':Path(snapshot['name']).suffix.lstrip('.').lower(),'mode':'text'},identity)
                if not reply.get('ok') or not isinstance(reply.get('result'),dict):raise ValueError('file_preview_unavailable')
                text=reply['result'].get('text')
                if not isinstance(text,str):raise ValueError('file_preview_unavailable')
                fresh=describe(fid,identity)
                if (fresh['version'],fresh['sha256'])!=(snapshot['version'],snapshot['sha256']):raise ValueError('file_changed')
                catalog('touch_file',identity,file_id=fid)
                return {'file_id':fid,'name':snapshot['name'],'text':text[:200000],
                        'truncated':len(text)>200000,'preview_kind':'extracted_text'}
        except (ValueError,HostError,RuntimeError,PermissionError) as exc:http_error(exc)

    def open_file(fid: str,token: str|None=None,authorization: str|None=Header(default=None)):
        from ._library_file_bridge import binary_response
        account=_account_from_token_or_header(token,authorization)
        if account is None:raise HTTPException(401,'未登录')
        return binary_response(fid,principal_from(account),attachment=False)
    return {
        "list_files": list_files,
        "set_file_folder": set_file_folder,
        "set_file_shared": set_file_shared,
        "upload_file": upload_file,
        "delete_file": delete_file,
        "favorite_file": favorite_file,
        "download_file": download_file,
        "preview_file": preview_file,
        "open_file": open_file,
    }

