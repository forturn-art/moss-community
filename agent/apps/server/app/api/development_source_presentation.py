"""Admin-only HTTP adaptation of the existing registered source service."""
from fastapi import Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, StrictStr
from dsh_plugin_runtime.host import Principal
from ..service_providers.development_sources import DevelopmentSourcesError

class PresentationRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    record_ids: list[StrictStr] = Field(min_length=1, max_length=64)


def create_handler(*, get_current_account, principal_from, get_service):
    def presentation(body: PresentationRequest, request: Request, account: dict = Depends(get_current_account)):
        principal = principal_from(account)
        if not isinstance(principal, Principal) or 'platform:admin' not in principal.permissions:
            raise HTTPException(403, detail={'code':'development_sources_forbidden'})
        if request.query_params:
            raise HTTPException(422, detail={'code':'presentation_parameters_forbidden'})
        versions = request.headers.getlist('x-dsh-presentation-version')
        if len(versions) > 1 or versions and versions[0] not in ('1', '2'):
            raise HTTPException(422, detail={'code':'invalid_presentation_version'})
        version = int(versions[0]) if versions else 1
        features = request.headers.getlist('x-dsh-presentation-features')
        if features and (len(features) != 1 or features[0] != 'compound-v1' or version != 2):
            raise HTTPException(422, detail={'code':'invalid_presentation_features'})
        service = get_service()
        if service is None:raise HTTPException(503, detail={'code':'development_sources_unavailable'})
        try:return service.presentation(principal, body.record_ids, schema_version=version,
                                        **({'compound': True} if features else {}))
        except PermissionError:raise HTTPException(403, detail={'code':'development_sources_forbidden'}) from None
        except DevelopmentSourcesError as exc:
            status=422 if exc.code=='invalid_presentation_record_ids' else 409 if exc.code=='source_changed' else 503
            raise HTTPException(status, detail={'code':exc.code}) from None
    return presentation
