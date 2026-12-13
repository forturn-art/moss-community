"""Cordis governance HTTP boundary; A mounts this once in the Web entrypoint."""
from typing import Annotated, Literal
from uuid import UUID
from fastapi import Depends, HTTPException
from pydantic import BaseModel, ConfigDict, StrictBool, StringConstraints, model_validator
from starlette.concurrency import run_in_threadpool
from dsh_plugin_runtime.adapters import principal_from_account
from dsh_plugin_runtime.cordis_governance_client import CordisControlError, CORDIS_CONTROL_ERROR_STATUS

Revision = Annotated[str, StringConstraints(strict=True, pattern=r'^[0-9a-f]{64}$')]
Identifier = Annotated[str, StringConstraints(strict=True, min_length=1, max_length=1024)]
Name = Annotated[str, StringConstraints(strict=True, strip_whitespace=True, min_length=1, max_length=80)]

class GroupPreview(BaseModel):
    model_config = ConfigDict(extra='forbid')
    expected_revision: Revision
    operation: Literal['create', 'move', 'isolate', 'remove']
    name: Name | None = None
    entry_id: Identifier | None = None
    parent_id: Identifier | None = None
    service: Identifier | None = None
    scope: Name | None = None

    @model_validator(mode='after')
    def combinations(self):
        fields = {key for key in self.model_fields_set if getattr(self, key) is not None} - {'expected_revision', 'operation'}
        required, permitted = {
            'create': ({'name'}, {'name', 'parent_id'}),
            'move': ({'entry_id', 'parent_id'}, {'entry_id', 'parent_id'}),
            'isolate': ({'entry_id', 'service', 'scope'}, {'entry_id', 'service', 'scope'}),
            'remove': ({'entry_id'}, {'entry_id'}),
        }[self.operation]
        if not required <= fields or not fields <= permitted:
            raise ValueError('invalid_operation_fields')
        if self.service in {'__proto__', 'constructor', 'prototype'}:
            raise ValueError('invalid_service')
        return self

class EntryPreview(BaseModel):
    model_config = ConfigDict(extra='forbid')
    expected_revision: Revision
    operation: Literal['enable', 'disable', 'reload', 'retire', 'retire_and_withdraw', 'restore']
    entry_id: Identifier
    cascade: StrictBool = False

    @model_validator(mode='after')
    def disable_cascade_only(self):
        if self.cascade and self.operation != 'disable':
            raise ValueError('cascade_requires_disable')
        return self

class CatalogPreview(BaseModel):
    model_config = ConfigDict(extra='forbid')
    expected_catalog_sha256: Revision
    target_catalog_sha256: Revision
    existing_package_source: Literal["current_fixed", "changed_workspace", "current_fixed_ui"] | None = None
    ui_updates: dict[str, dict] | None = None

    @model_validator(mode='after')
    def ui_delta_mode(self):
        if self.existing_package_source == 'current_fixed_ui':
            from .ui_package_delta import validate_ui_updates
            try:
                validate_ui_updates(self.ui_updates)
            except Exception as exc:
                from .host import HostError
                if not isinstance(exc, HostError): raise
                raise ValueError('ui_delta_invalid') from None
        elif self.ui_updates is not None:
            raise ValueError('ui_delta_invalid')
        return self

class ApplyPreview(BaseModel):
    model_config = ConfigDict(extra='forbid')
    expected_revision: Revision
    preview_id: UUID

class SubmissionQuery(BaseModel):
    model_config = ConfigDict(extra='forbid')
    preview_id: UUID
    original_revision: Revision
    operation: Literal['enable','disable','reload','retire','retire_and_withdraw','restore','create','move','isolate','remove','catalog']
    entry_id: Identifier | None = None
    catalog_sha256: Revision | None = None

    @model_validator(mode='after')
    def category(self):
        if self.operation=='catalog':
            if self.catalog_sha256 is None or self.entry_id is not None:raise ValueError('submission_mismatch')
        elif self.catalog_sha256 is not None or (self.operation=='create')!=(self.entry_id is None):
            raise ValueError('submission_mismatch')
        return self

class SubmissionWithdrawal(SubmissionQuery):
    expected_revision: Revision
    runtime_id: Identifier


def mount_cordis_governance(app, runtime_provider, get_current_account):
    """Use actual private client; never fallback to DB.enabled or old host."""
    def manager(acct=Depends(get_current_account)):
        if 'platform:admin' not in (acct.get('permissions') or []):
            raise HTTPException(403, '缺少插件治理权限')
        return principal_from_account(acct)

    async def invoke(method, body, principal):
        try:
            runtime = runtime_provider()
            if runtime is None:
                raise CordisControlError('cordis_runtime_unavailable')
            function = getattr(runtime, method)
            if method == 'snapshot':
                return await run_in_threadpool(function, principal)
            return await run_in_threadpool(function, body, principal)
        except PermissionError:
            raise HTTPException(403, '缺少插件治理权限') from None
        except CordisControlError as exc:
            code = exc.code if isinstance(exc.code, str) and exc.code in CORDIS_CONTROL_ERROR_STATUS else 'cordis_runtime_unavailable'
            raise HTTPException(CORDIS_CONTROL_ERROR_STATUS[code], code) from None

        except Exception:
            raise HTTPException(503, 'cordis_runtime_unavailable') from None

    prefix = '/api/v1/plugin-governance/cordis'
    @app.post(prefix+'/submissions/status')
    async def submission_status(body: SubmissionQuery, principal=Depends(manager)):
        return await invoke('submission_status',body.model_dump(mode='json',exclude_none=True),principal)
    @app.post(prefix+'/submissions/withdraw')
    async def submission_withdraw(body: SubmissionWithdrawal, principal=Depends(manager)):
        return await invoke('withdraw_submission',body.model_dump(mode='json',exclude_none=True),principal)
    @app.get(prefix+'/snapshot')
    async def snapshot(principal=Depends(manager)):
        return await invoke('snapshot', None, principal)
    @app.post(prefix+'/groups/preview')
    async def group_preview(body: GroupPreview, principal=Depends(manager)):
        return await invoke('preview', body.model_dump(exclude_none=True), principal)
    @app.post(prefix+'/entries/preview')
    async def entry_preview(body: EntryPreview, principal=Depends(manager)):
        return await invoke('preview', body.model_dump(), principal)
    @app.post(prefix+'/groups/apply')
    @app.post(prefix+'/entries/apply')
    async def apply_preview(body: ApplyPreview, principal=Depends(manager)):
        return await invoke('apply', body.model_dump(mode='json'), principal)

    @app.post(prefix+'/catalog/preview')
    async def catalog_preview(body: CatalogPreview, principal=Depends(manager)):
        return await invoke('catalog_preview',body.model_dump(exclude_none=True),principal)
    @app.post(prefix+'/catalog/apply')
    async def catalog_apply(body: ApplyPreview, principal=Depends(manager)):
        return await invoke('catalog_apply',body.model_dump(mode='json'),principal)
