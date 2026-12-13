"""Library folder handlers, preserving existing identity and ownership policy."""
from fastapi import Depends, HTTPException
from pydantic import BaseModel

class FolderCreateRequest(BaseModel):
    name: str
    parent_id: str | None = None


class FolderRenameRequest(BaseModel):
    name: str


class FolderShareRequest(BaseModel):
    shared: bool = True


def create_handlers(get_file_store, get_current_account, own_folder, get_conv_store=None):
    # The old factory dependencies remain for route registration compatibility.
    # All catalog operations use the current hosted provider and session identity.
    from .. import hosting
    from dsh_plugin_runtime.host import HostError

    def call(action, acct, **values):
        try:
            result = hosting.call('resource-library', 'query' if action in ('list_folders','get_folder') else 'invoke',
                                  {'action':action, **values}, hosting.principal_from(acct))
        except PermissionError:
            raise HTTPException(403, detail='plugin_access_denied') from None
        except (HostError, RuntimeError):
            raise HTTPException(503, detail='resource_library_unavailable') from None
        if not isinstance(result, dict) or not result.get('ok'):
            status = result.get('status_code',503) if isinstance(result,dict) else 503
            if status not in (400,403,404,409,503):status=503
            raise HTTPException(status, detail=result.get('error','resource_library_unavailable') if isinstance(result,dict) else 'resource_library_unavailable')
        return result['result']

    def list_folders(acct: dict = Depends(get_current_account)):
        return call('list_folders',acct)


    def create_folder(req: FolderCreateRequest, acct: dict = Depends(get_current_account)):
        return call('create_folder',acct,name=req.name,parent_id=req.parent_id)


    def rename_folder(fid: str, req: FolderRenameRequest, acct: dict = Depends(get_current_account)):
        return call('rename_folder',acct,folder_id=fid,name=req.name)


    def set_folder_shared(fid: str, req: FolderShareRequest, acct: dict = Depends(get_current_account)):
        # Original boolean controls directory visibility only, never recursive data access.
        from ..trusted_actions import trusted_call
        p=hosting.principal_from(acct);host=hosting.get_host()
        payload={'action':'set_folder_shared','folder_id':fid,'shared':req.shared}
        result=trusted_call(host,'resource-library','folder.share',payload,p)
        if not isinstance(result,dict) or result.get('ok') is not True:
            raise HTTPException(result.get('status_code',503) if isinstance(result,dict) else 503,
                                detail=result.get('error','resource_library_unavailable') if isinstance(result,dict) else 'resource_library_unavailable')
        return result['result']


    def delete_folder(fid: str, acct: dict = Depends(get_current_account)):
        """删除目录（限 owner 或 platform:admin）。

        R11-V02：有子目录时拒绝删除并说明，不擅自级联删除子目录或文件。
        """
        folder = call('get_folder',acct,folder_id=fid)
        if folder is None:
            raise HTTPException(status_code=404, detail="目录不存在")
        # A project folder is a stable public document mount. Delete projects
        # through their own lifecycle; ordinary folder deletion cannot orphan it.
        if get_conv_store is not None and any(
            project.get("folder_id") == fid for project in get_conv_store().list_projects(
                folder["tenant"], owner_account_id=folder["owner_account_id"])):
            raise HTTPException(status_code=409, detail="该目录关联项目，请在会话项目中管理，不能作为普通文件夹删除")
        return call('delete_folder',acct,folder_id=fid)


    return {"list_folders": list_folders, "create_folder": create_folder,
            "rename_folder": rename_folder, "set_folder_shared": set_folder_shared,
            "delete_folder": delete_folder}

