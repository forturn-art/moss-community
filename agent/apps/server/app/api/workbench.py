"""Personal tool/resource references; permissions and assets remain platform-owned."""
from fastapi import Depends, HTTPException
from pydantic import BaseModel, ConfigDict


class WorkbenchAddRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    tool_id: str


from ..navigation_catalog import create_front_asset_projection


def create_handlers(get_backend,get_tool_store,get_current_account,tool_available=None,*,get_resource_store=None,get_host=None,get_display_store=None):
    """Temporary HTTP compatibility only. Personal state belongs to its plugin.

    Exit: capability-center and historical board deep links consume the plugin
    directly and their regression has passed. No private legacy store fallback.
    """
    get_host=get_host or get_backend
    project=create_front_asset_projection(get_tool_store,get_resource_store=get_resource_store,get_host=get_host,get_display_store=get_display_store)
    def invoke(acct,action,**payload):
        from dsh_plugin_runtime.adapters import principal_from_account
        host=get_host()
        if host is None:raise HTTPException(503,'plugin_runtime_unavailable')
        try:reply=host.call('workbench','invoke',{'action':action,**payload},principal_from_account(acct))
        except PermissionError:raise HTTPException(403,'workbench_access_denied') from None
        except Exception:raise HTTPException(503,'workbench_plugin_unavailable') from None
        if not isinstance(reply,dict) or reply.get('ok') is not True:
            error=reply.get('error','workbench_response_invalid') if isinstance(reply,dict) else 'workbench_response_invalid'
            raise HTTPException(409 if 'revision_conflict' in str(error) else 404 if error=='front_asset_unavailable' else 503,str(error))
        return reply['result']
    def list_workbench(acct:dict=Depends(get_current_account),catalog:bool=False):
        if catalog:return [asset for asset in project(acct) if asset.get('front_available') is True]
        return invoke(acct,'state')['tools']
    def add_workbench(req:WorkbenchAddRequest,acct:dict=Depends(get_current_account)):
        current=invoke(acct,'state');result=invoke(acct,'add',tool_id=req.tool_id,revision=current['revision'])
        return next((x for x in result['document']['tools'] if x['tool_id']==req.tool_id),{'tool_id':req.tool_id})
    def remove_workbench(tool_id:str,acct:dict=Depends(get_current_account)):
        current=invoke(acct,'state');invoke(acct,'remove',tool_id=tool_id,revision=current['revision']);return {'ok':True}
    return {'list_workbench':list_workbench,'add_workbench':add_workbench,'remove_workbench':remove_workbench}
