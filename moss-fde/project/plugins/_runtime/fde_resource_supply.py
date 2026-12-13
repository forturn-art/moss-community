"""Independent root supplies original resource upload and quota contracts."""
import base64
import codecs
from pathlib import Path
import sqlite3
from contextlib import closing

from app.api._library_file_bridge import binary_response, http_error, human_mutation
from app.service_providers._resource_library_bridge import _result
from app.service_providers import storage_budget, trusted_actions
from dsh_plugin_runtime.host import HostError, Principal, read_manifest
from dsh_plugin_runtime.public_services import ManifestServices, ServiceCatalog, ServiceProvider
from fde_office_preview import MAX_RAW as MAX_OFFICE_PREVIEW, office_preview


def _preview_bytes(service,info,fid,principal,size):
    original=service._identity(info,fid)
    content=bytearray()
    while len(content)<size:
        offset=len(content)
        count=min(256*1024,size-offset)
        chunk=service.invoke({'action':'read','file_ref':fid,'offset':offset,'max_bytes':count,
            'expected_version':info['version'],'expected_sha256':info['sha256']},principal)
        if service._identity(chunk,fid)!=original:
            raise ValueError('file_changed')
        data=base64.b64decode(chunk['content_base64'],validate=True)
        end=offset+len(data)
        if (len(data)!=count or chunk.get('offset')!=offset or chunk.get('next_offset')!=end
                or chunk.get('eof') is not (end==info['total_bytes'])):
            raise ValueError('invalid_file_access_response')
        content.extend(data)
    return bytes(content)


def configure_storage(plugin_root, identity_path, runtime_dir, stores):
    from app.store import FileStore, StorageControlStore

    path = plugin_root / 'platform_storage_policy/plugin.json'
    if path.resolve(strict=True) != path:
        raise ValueError('independent_storage_policy_path_invalid')
    manifest = read_manifest(path)
    if manifest.plugin_id != storage_budget.RULE_MANIFEST_OWNER:
        raise ValueError('independent_storage_policy_mismatch')
    # The legacy aggregate reads this empty compatibility table; original file
    # bytes and catalog continue to belong exclusively to the resource plugin.
    stores.append(FileStore(identity_path))
    config = StorageControlStore(identity_path)
    stores.append(config)
    with closing(sqlite3.connect(identity_path)) as db:
        ready = db.execute("SELECT 1 FROM storage_control_config WHERE tenant_id='' AND key='default'").fetchone()
    if not ready:
        config.set_config(config.get_config())
    options = {'db_path': identity_path,
               'datasets_root': runtime_dir / 'resource-library' / 'datasets'}
    provider = ServiceProvider(storage_budget.CORDIS_OWNER, storage_budget.DESCRIPTORS,
        lambda managed: storage_budget.create({**options,'services':managed}), storage_budget.DEPENDENCIES)
    rules = ManifestServices(storage_budget.RULE_MANIFEST_OWNER,
        storage_budget.RULE_DESCRIPTORS, storage_budget.bind_rules)
    catalog = ServiceCatalog()
    for descriptor in trusted_actions.DESCRIPTORS:
        catalog.register(descriptor)
    return manifest, {'_cordis_manifest_services': (rules,), '_cordis_providers': (provider,),
        '_public_services': catalog, **trusted_actions.create({})}


def mount_resource_files(app, actions, host, identity):
    from app.api.library_files import create_handlers
    from app.api._library_file_bridge import _current_transfer_actor
    from app.service_providers.library_files import HostedFileAccessService
    from fastapi import Depends, HTTPException, Query
    from fastapi.responses import JSONResponse
    from pydantic import BaseModel, ConfigDict, Field

    def principal(account):
        return Principal(account['tenant_id'],account['account_id'],frozenset(account.get('permissions') or ()))

    def upload(request, actor, *, deadline=None, cancel_event=None):
        payload = {'action':'upload','request':request}
        if deadline is not None:
            payload['deadline'] = deadline
        try:
            return _result(actions.call(payload,actor,deadline=deadline,cancel_event=cancel_event))
        except (ValueError,HostError,RuntimeError,PermissionError) as error:
            http_error(error)

    def status(ref, actor):
        try:
            return _result(host.call('resource-library','query',{'action':'file_status','file_ref':ref},actor))
        except (ValueError,HostError,RuntimeError,PermissionError) as error:
            http_error(error)

    handlers = create_handlers(None,None,None,identity.get_current_account,None,None,None,None,None,principal,
        upload_bridge=(upload,status))
    app.add_api_route('/api/v1/files/upload',handlers['upload_file'],methods=['POST'])

    class Rename(BaseModel):
        model_config = ConfigDict(extra='forbid')
        name: str = Field(min_length=1,max_length=240)

    def host_for():
        return host

    def actor(account=Depends(identity.get_current_account)):
        value = principal(account)
        if 'task:manage' not in value.permissions or '_client_access' in account:
            raise HTTPException(403,'independent_developer_session_required')
        return value

    from app.dataset_routes import install_dataset_routes
    install_dataset_routes(app,actor,None,None,lambda p:p,host_for=host_for)

    @app.get('/api/v1/resource-sharing/recipients')
    def sharing_recipients(q: str=Query('',max_length=200),offset: int=Query(0,ge=0,le=10000),
                           who=Depends(actor)):
        directory=host.services.get('directory')
        if directory is None:
            raise HTTPException(503,'开发者目录暂不可用')
        page=directory.list_users(who,query=q,limit=50,offset=offset)
        return JSONResponse({'items':[{'id':row['id'],'name':row['name']}
                                      for row in page if row['id']!=who.account_id],
                             'next_offset':offset+50 if len(page)==50 and offset<10000 else None},
                            headers={'Cache-Control':'private, no-store'})

    @app.get('/api/v1/resource-sharing/{direction}')
    def sharing_list(direction: str,offset: int=Query(0,ge=0,le=10000),who=Depends(actor)):
        if direction not in {'inbox','outbox'}:
            raise HTTPException(404)
        try:
            result=_result(host.call('resource-library','query',
                {'action':'sharing_list','direction':direction,'offset':offset},who))
            for item in result['items']:
                account=identity.account_context(item.pop('peer_account_id'))
                item['peer_name']=(account.get('name') or account.get('username') or '开发者'
                    if account and account.get('tenant_id')==who.tenant_id else '不可用的开发者')
            return JSONResponse(result,headers={'Cache-Control':'private, no-store'})
        except (ValueError,HostError,RuntimeError,PermissionError) as exc:
            http_error(exc)

    @app.get('/api/v1/files/{fid}/download')
    def download(fid: str, who=Depends(actor)):
        return binary_response(fid,who,attachment=True,standalone=(host_for,identity.account_context))

    @app.get('/api/v1/files/{fid}/preview')
    def preview(fid: str, sheet: str=Query('',max_length=128), page: int=Query(1,ge=1,le=20000),
                who=Depends(actor)):
        service=HostedFileAccessService(host_for)
        try:
            info=service.invoke({'action':'describe','file_ref':fid},who)
            original=service._identity(info,fid)
            suffix=Path(info['name']).suffix.lower()
            size=info['total_bytes']
            data={'file_id':fid,'name':info['name'],'total_bytes':size}
            if suffix=='.pdf' and size<=32*1024**2:
                data['preview_kind']='pdf'
            elif suffix in {'.docx','.xlsx'} and size<=MAX_OFFICE_PREVIEW:
                raw=_preview_bytes(service,info,fid,who,size)
                try:
                    data.update(office_preview(info['name'],raw,digest=info['sha256'],sheet=sheet,page=page))
                except ValueError as error:
                    if str(error)!='invalid_office_preview':
                        raise
                    raise HTTPException(422,'无法读取此 Office 预览，请检查文件或下载原件。') from None
            elif suffix in {'.txt','.md','.csv','.tsv','.log','.json'}:
                count=min(size,256*1024)
                raw=_preview_bytes(service,info,fid,who,count)
                try:
                    content=codecs.getincrementaldecoder('utf-8-sig')().decode(raw,final=count==size)
                except UnicodeError:
                    raise HTTPException(415,'当前文件不是 UTF-8 文本，请下载原件。') from None
                data.update(preview_kind='text',text=content[:200000],truncated=count<size or len(content)>200000)
            else:
                raise HTTPException(415,'此格式或大小暂不支持独立预览，请下载原件。')
            fresh=service.invoke({'action':'describe','file_ref':fid},who)
            if service._identity(fresh,fid)!=original:
                raise ValueError('file_changed')
            _current_transfer_actor(who,identity.account_context)
            return JSONResponse(data,headers={'Cache-Control':'private, no-store','X-Content-Type-Options':'nosniff'})
        except (ValueError,HostError,RuntimeError,PermissionError) as exc:
            http_error(exc)

    @app.patch('/api/v1/files/{fid}')
    def rename(fid: str, body: Rename, who=Depends(actor)):
        return human_mutation('rename',fid,who,name=body.name,host_for=host_for)

    @app.delete('/api/v1/files/{fid}')
    def delete(fid: str, who=Depends(actor)):
        return human_mutation('delete',fid,who,host_for=host_for)
