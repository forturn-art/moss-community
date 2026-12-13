"""Human-session R8 routes; deployment/runtime options never come from requests."""
from contextlib import asynccontextmanager
import re
from fastapi import Depends, Header, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from starlette.concurrency import run_in_threadpool
from dsh_plugin_runtime.host import Principal


class StartRun(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    file_ref: str = Field(min_length=1, max_length=200)
    expected_version: int = Field(ge=1)
    expected_sha256: str = Field(pattern=r'^[0-9a-f]{64}$')
    script: str = Field(min_length=1, max_length=16384)


class ConfirmRun(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    review_digest: str = Field(pattern=r'^[0-9a-f]{64}$')


def mount_r8(app, service, get_current_account, *, resolve_session):
    """Mount after native lifespan so workers stop before native cleanup closes."""
    def actor(account=Depends(get_current_account), authorization: str=Header(default='')):
        if '_client_access' in account or not authorization.lower().startswith('bearer '):
            raise HTTPException(403,detail='r8_human_session_required')
        principal=Principal(account['tenant_id'],account['account_id'],frozenset(account.get('permissions') or []))
        if not {'task:run','resource:query'} <= principal.permissions:
            raise HTTPException(403,detail='r8_permission_denied')
        token=authorization[7:].strip()
        def live():
            current=resolve_session(token)
            return (isinstance(current,dict) and '_client_access' not in current
                    and (current.get('tenant_id'),current.get('account_id')) == (principal.tenant_id,principal.account_id)
                    and principal.permissions.issubset(current.get('permissions') or []))
        if not live():raise HTTPException(401,detail='r8_session_expired')
        return principal,live

    def invoke(method,*args,**kwargs):
        try:return method(*args,**kwargs)
        except PermissionError:raise HTTPException(404,detail='r8_access_denied') from None
        except (ValueError,RuntimeError) as error:
            code=str(error)
            if re.fullmatch(r'[a-z][a-z0-9_]{0,79}',code) is None:code='r8_operation_failed'
            raise HTTPException(503 if code=='r8_environment_unavailable' else 409,detail=code) from None

    @app.get('/api/v1/user-space/files/{file_ref}')
    def describe(file_ref:str,who=Depends(actor)):
        return invoke(service.describe,who[0],file_ref)

    base='/api/v1/user-space/runs'
    @app.get(base)
    def availability(who=Depends(actor)):
        return invoke(service.availability,who[0])

    @app.post(base,status_code=202)
    def start(body:StartRun,who=Depends(actor)):
        if '\x00' in body.script or not body.script.strip() or len(body.script.encode('utf-8'))>16384:
            raise HTTPException(422,detail='r8_invalid_script')
        return invoke(service.start,who[0],**body.model_dump(),session_check=who[1])

    def run_id(value):
        if re.fullmatch(r'[0-9a-f]{32}',value) is None:raise HTTPException(404,detail='r8_run_not_found')
        return value

    @app.get(base+'/{identifier}')
    def status(identifier:str,who=Depends(actor)):
        return invoke(service.status,who[0],run_id(identifier))

    @app.get(base+'/{identifier}/preview')
    def preview(identifier:str,who=Depends(actor)):
        return invoke(service.preview,who[0],run_id(identifier))

    @app.post(base+'/{identifier}/confirm')
    def confirm(identifier:str,body:ConfirmRun,who=Depends(actor)):
        return invoke(service.confirm,who[0],run_id(identifier),body.review_digest)

    @app.post(base+'/{identifier}/cancel')
    def cancel(identifier:str,who=Depends(actor)):
        return invoke(service.cancel,who[0],run_id(identifier))

    previous=app.router.lifespan_context
    @asynccontextmanager
    async def lifespan(application):
        async with previous(application):
            try:
                recover=getattr(service,'recover_pending',None)
                if callable(recover):await run_in_threadpool(recover)
                yield
            finally:await run_in_threadpool(service.close)
    app.router.lifespan_context=lifespan
    app.state.r8_service=service
    return service


def compose_r8(app,managed,runtime_dir,get_current_account,account_for,resolve_session):
    """Product root, sole public providers and one existing Linux environment."""
    from .r8_sessions import R8Service
    from .r8_linux import R8LinuxRunner
    from .service_providers.library_files import HostedFileAccessService
    from .service_providers._resource_library_bridge import HostedLibraryService, _result
    from .native_library_actions import actions_for
    from pathlib import Path
    def authorize(principal):
        current=account_for(principal.account_id)
        return (isinstance(current,dict) and current.get('tenant_id')==principal.tenant_id
                and principal.permissions.issubset(current.get('permissions') or []))
    def confirm(payload,principal):
        # Only R8.confirm after authenticated preview-digest confirmation reaches
        # this root callback; no user-source flag is accepted in public payloads.
        return _result(managed.host.call('resource-library','invoke',{'action':'asset','request':payload},
                                        principal,origin='professional_ui'))
    from .r8_recovery import R8Journal, R8Recovery
    from .file_snapshot_budget import bind_external_snapshot_recovery
    journal=R8Journal(Path(runtime_dir)/'r8-transactions.sqlite')
    asset_recovery=actions_for(managed.host).bind_asset_cleanup_recovery(journal.verify)
    runner=R8LinuxRunner()
    recovery=R8Recovery(journal,runner,asset_recovery)
    service=R8Service(files=HostedFileAccessService(),assets=HostedLibraryService('asset'),
        runner=runner,data_dir=Path(runtime_dir)/'r8-runs',authorize=authorize,
        journal=journal,cleanup_reference=recovery.cleanup_asset,
        confirm_asset=confirm,
        issue_cleanup=lambda p,ref:actions_for(managed.host).issue_asset_cleanup(p,ref),
        cleanup_asset=lambda token:actions_for(managed.host).cleanup_asset(token))
    def recover_pending():
        # mount_r8 runs this only after the preceding native lifespan started
        # the managed providers, before the application is allowed to serve.
        recovery.snapshots=bind_external_snapshot_recovery(recovery.verify_external)
        return recovery.run()
    service.recover_pending=recover_pending
    return mount_r8(app,service,get_current_account,resolve_session=resolve_session)
