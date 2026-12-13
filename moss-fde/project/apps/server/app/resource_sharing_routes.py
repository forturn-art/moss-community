"""Authenticated explicit user actions for any declared typed-resource provider."""
from fastapi import Depends,HTTPException
from pydantic import BaseModel,ConfigDict,Field
from typing import Literal


class ResourceReference(BaseModel):
    model_config=ConfigDict(extra='forbid')
    kind:str=Field(min_length=1,max_length=80)
    provider:str=Field(min_length=1,max_length=80)
    id:str=Field(min_length=1,max_length=200)
    version:str=Field(min_length=1,max_length=200)


class ResourceSharingRequest(BaseModel):
    model_config=ConfigDict(extra='forbid')
    action:Literal['share','describe','accept_copy','revoke']
    resource:ResourceReference
    recipient_id:str|None=None
    folder_id:str|None=None
    idempotency_key:str|None=Field(default=None,min_length=1,max_length=200)


def install_resource_sharing_routes(app,account_dependency,principal,*,host_for=None):
    @app.post('/api/v1/resource-sharing/actions')
    def resource_action(req:ResourceSharingRequest,account:dict=Depends(account_dependency)):
        from .service_providers.resources_share import ResourceShareService,_dispatch_human
        p=principal(account)
        payload=req.model_dump(exclude_none=True)
        # Root is an explicit null folder, not omission disguised as a caller path.
        if req.action=='accept_copy':payload['folder_id']=req.folder_id
        try:
            if req.action=='describe':return ResourceShareService(host_for).request(payload,p)
            return _dispatch_human(payload,p,host_for=host_for)
        except PermissionError as exc:raise HTTPException(403,str(exc)) from None
        except ValueError as exc:
            code=str(exc)
            status=404 if code in ('dataset_share_not_found','dataset_not_found','file_share_not_found','file_not_found','folder_not_found','resource_share_unavailable') else 409 if code in ('dataset_version_changed','file_version_changed','idempotency_conflict','file_copy_busy') else 400
            raise HTTPException(status,code) from None
        except RuntimeError as exc:raise HTTPException(503,str(exc)) from None
