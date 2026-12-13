"""Platform-only model directory management, with safe validation errors."""
from fastapi import Body, Depends, HTTPException
from ..model_catalog_store import ModelCatalogError


def create_handlers(*, get_catalog_store, require_permission):
    admin = require_permission('platform:admin')

    def get_catalog(acct: dict = Depends(admin)):
        try:
            return get_catalog_store(acct).read()
        except ModelCatalogError as error:
            raise HTTPException(503, error.code) from None

    def put_catalog(body: object = Body(...), acct: dict = Depends(admin)):
        # Do not return Pydantic's raw input in an error when users paste a secret.
        if not isinstance(body, dict) or set(body) != {'items', 'expected_revision'}:
            raise HTTPException(422, 'invalid_catalog_request')
        try:
            return get_catalog_store(acct).save(body['items'], body['expected_revision'])
        except ModelCatalogError as error:
            status = {'revision_conflict': 409, 'model_in_use': 409,
                      'configuration_unreadable': 503}.get(error.code, 422)
            raise HTTPException(status, error.code) from None

    return {'get_catalog': get_catalog, 'put_catalog': put_catalog}
