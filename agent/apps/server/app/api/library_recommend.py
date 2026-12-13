"""Stable HTTP recommendation protocol to the current hosted library."""
from fastapi import Depends, HTTPException
from .library_files import FileFolderRequest


def create_handlers(get_file_store,get_runtime,get_current_account,_extract_json_object):
    from .. import hosting
    from dsh_plugin_runtime.host import HostError

    def recommend_organize(req: FileFolderRequest,acct: dict=Depends(get_current_account)):
        try:
            result=hosting.call('resource-library','query',{'action':'recommend','folder_id':req.folder_id},hosting.principal_from(acct))
        except PermissionError:raise HTTPException(403,detail='plugin_access_denied') from None
        except (HostError,RuntimeError):raise HTTPException(503,detail='resource_library_unavailable') from None
        if not isinstance(result,dict) or result.get('ok') is not True:
            status=result.get('status_code',503) if isinstance(result,dict) else 503
            if status not in (400,403,404,409,503):status=503
            raise HTTPException(status,detail=result.get('error','resource_library_unavailable') if isinstance(result,dict) else 'resource_library_unavailable')
        return result['result']
    return {'recommend_organize':recommend_organize}
