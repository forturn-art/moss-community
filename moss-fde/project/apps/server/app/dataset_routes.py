"""Authenticated user confirmation and private dataset readback HTTP entry."""
from fastapi import Depends, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field
from .service_providers._resource_library_bridge import HostedDatasetService


class DatasetConfirmation(BaseModel):
    model_config = ConfigDict(extra='forbid')
    expected_digest: str = Field(min_length=64,max_length=64)


class DatasetViewers(BaseModel):
    model_config = ConfigDict(extra='forbid')
    recipient_ids: list[str] = Field(max_length=50)
    expected_version: str = Field(min_length=64,max_length=64)


def dataset_service(get_store, disk_path, get_storage_control=None, *, host_for=None):
    """Shared public provider for authenticated HTTP and human conversation confirmation."""
    # Keep the old installer signature, but never reconstruct the old business store.
    return HostedDatasetService(host_for=host_for)


def install_dataset_routes(app, account_dependency, get_store, disk_path, principal, get_storage_control=None, *, host_for=None):
    from .resource_sharing_routes import install_resource_sharing_routes
    install_resource_sharing_routes(app,account_dependency,principal,host_for=host_for)

    def service():
        return dataset_service(get_store, disk_path, get_storage_control, host_for=host_for)

    def run(fn):
        try:
            return fn()
        except ValueError as exc:
            code = str(exc)
            status = 404 if code in ('dataset_not_found','source_not_found','recipient_not_found') else 409 if code in (
                'confirmation_changed','source_changed','configuration_changed','transaction_cancelled') else 400
            raise HTTPException(status,code) from None

    @app.post('/api/v1/library/datasets/transactions/{transaction_ref}/confirm')
    def confirm(transaction_ref: str, req: DatasetConfirmation, account: dict=Depends(account_dependency)):
        # This endpoint is deliberately not accessible through worker service RPC.
        return run(lambda:service().confirm(transaction_ref,req.expected_digest,principal(account)))

    @app.get('/api/v1/library/datasets')
    def list_datasets(account: dict=Depends(account_dependency)):
        return run(lambda:service().invoke({'action':'list'},principal(account)))

    @app.delete('/api/v1/library/datasets/{dataset_ref}')
    def delete_dataset(dataset_ref: str, req: DatasetConfirmation, account: dict=Depends(account_dependency)):
        return run(lambda:service().delete(dataset_ref,req.expected_digest,principal(account)))

    @app.get('/api/v1/library/datasets/shared')
    def shared(account: dict=Depends(account_dependency)):
        return JSONResponse(run(lambda:service().shared_views(principal(account))),headers={'Cache-Control':'private, no-store'})

    @app.post('/api/v1/library/datasets/{dataset_ref}/viewers')
    def viewers(dataset_ref: str, req: DatasetViewers, account: dict=Depends(account_dependency)):
        return run(lambda:service().set_viewers(dataset_ref,req.recipient_ids,principal(account),expected_version=req.expected_version))

    @app.get('/api/v1/library/datasets/{dataset_ref}/view')
    def view(dataset_ref: str, offset: int=0, limit: int=100, max_bytes: int=1048576,
             account: dict=Depends(account_dependency)):
        if offset!=0:raise HTTPException(400,'invalid_shared_view')
        return JSONResponse(run(lambda:service().view(dataset_ref,principal(account),limit=limit,max_bytes=max_bytes)),headers={'Cache-Control':'private, no-store'})

    @app.get('/api/v1/library/datasets/{dataset_ref}')
    def read_dataset(dataset_ref: str, offset: int=0, limit: int=50, max_bytes: int=1048576,
                     account: dict=Depends(account_dependency)):
        return run(lambda:service().invoke({'action':'read','dataset_ref':dataset_ref,
                    'offset':offset,'limit':limit,'max_bytes':max_bytes},principal(account)))

    @app.post('/api/v1/library/datasets/{dataset_ref}/export')
    def export(dataset_ref: str, account: dict=Depends(account_dependency)):
        # Export is a write-side operation (managed writer / quota / lifecycle), so POST.
        return run(lambda:service().invoke({'action':'export','dataset_ref':dataset_ref},principal(account)))
