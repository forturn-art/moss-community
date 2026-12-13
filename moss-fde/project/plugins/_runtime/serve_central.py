"""Trusted independent hosted-plugin composition; importing starts nothing.

The deployment supplies its already approved manifests and existing identity
source. Importing does not discover plugins, start a listener, or move data.
The explicit CLI validates trusted deployment JSON before using this factory.
"""
from contextlib import asynccontextmanager
import json
import sqlite3
from pathlib import Path

ROOT=Path(__file__).resolve().parents[2]
BACKUP_WAKE_SECONDS=30
BACKGROUND_OWNER='fde-test-background'


def create_app(*, approved_manifests, identity_path, client_access_path,
               runtime_dir, installation, sdk_state_root, critical_plugin_ids=(),
               project_root=None, platform_source_root=None, write_authority_binding=None, maintenance_config=None,
               developer_signup=False, self_registration=True, native_bridge_assets=None, background_dispatch=None,
               catalog_initial_sha256=None,catalog_plugin_root=None,catalog_sealed_baseline=False,
               sealed_core_ui=None,sealed_core_package=None,audit_ingress=None,frontend_error_ingress=None):
    import os
    project=Path(project_root).resolve() if project_root is not None else ROOT
    source=Path(platform_source_root).resolve() if platform_source_root is not None else ROOT
    if 'DSH_RUNTIME_WHEEL' in os.environ or 'DSH_RUNTIME_WHEEL_SHA256' in os.environ:
        _bootstrap_paths(project,source)
    if maintenance_config is not None or (write_authority_binding is not None and not developer_signup):
        raise ValueError('standalone_disallows_platform_maintenance')
    if catalog_initial_sha256 is not None and not developer_signup:
        raise ValueError('trusted_catalog_binding_required')
    if type(catalog_sealed_baseline) is not bool or (catalog_sealed_baseline and catalog_plugin_root is None):
        raise ValueError('trusted_catalog_binding_required')
    if (sealed_core_ui is not None or sealed_core_package is not None) and not catalog_sealed_baseline:
        raise ValueError('trusted_catalog_binding_required')
    plugin_root=project/'plugins'
    if catalog_plugin_root is not None:
        root=Path(catalog_plugin_root)
        if (catalog_initial_sha256 is None or not root.is_absolute()
                or root.resolve()!=root or not root.is_dir()):
            raise ValueError('trusted_catalog_binding_required')
        plugin_root=root
    if developer_signup and catalog_initial_sha256 is None:
        marker=Path(sdk_state_root)/'sdk-home/.product-native-owner.json'
        if marker.is_symlink() or (marker.exists() and 'approved_catalog' in json.loads(marker.read_text())):
            raise ValueError('standalone_catalog_binding_required_for_rollback')
    native_options={}
    if native_bridge_assets is not None:
        assets=Path(native_bridge_assets)
        if not developer_signup or not assets.is_absolute() or assets.resolve(strict=True)!=assets:
            raise ValueError('standalone_native_bridge_assets_invalid')
        native_options={
            'service_module':(assets/'cordis-bridge/python-service.mjs').as_uri(),
            'sdk_entry':assets/'native-agent/product-entry.mjs',
        }
    identity_path=Path(identity_path).resolve()
    approved=dict(approved_manifests)
    asset_supply=developer_signup and (project/'plugins/development_assets/plugin.json').is_file()
    scheduled_backup=developer_signup and 'backup' in approved
    if background_dispatch is not None and (not developer_signup or not callable(background_dispatch)):
        raise ValueError('standalone_background_dispatch_invalid')
    if (not approved or not identity_path.is_file()
            or any(key!=getattr(value,'plugin_id',None) for key,value in approved.items())):
        raise ValueError('central_trusted_supply_required')
    # Inspect the supplied authority without initializing or migrating it.
    try:
        connection=sqlite3.connect(identity_path.as_uri()+'?mode=ro',uri=True)
        try:
            tables={row[0] for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table'")}
            if not {'tenant','account','session'} <= tables:
                raise ValueError('central_trusted_supply_required')
        finally:
            connection.close()
    except sqlite3.Error:
        raise ValueError('central_trusted_supply_required') from None
    from fastapi import FastAPI, HTTPException, Request
    from pydantic import BaseModel, ConfigDict, Field
    from fastapi.responses import FileResponse, HTMLResponse, Response, RedirectResponse
    from app import auth
    from app.store import TenantStore, ResourceStore, ToolStore
    from app.api.auth_endpoints import create_handlers
    from app.api.request_models import LoginRequest
    from dsh_auth.fastapi import LoginVerificationFields, protected_login
    from app.business_access import require_plugin_grant
    from app.client_access import PLATFORM_ACCESS_SCOPE, mount_client_access, current_plugin_authorizer, plugin_enabled
    from app.service_providers.access import PluginAccessService
    from dsh_plugin_runtime.native_runtime import NativeRuntime
    from dsh_plugin_runtime.native_host import attach_native_to_app
    from dsh_plugin_runtime.source_guard import SourceProtectionPolicy

    enabled=lambda plugin_id:plugin_enabled(plugin_id,identity_path)
    access=PluginAccessService(enabled)
    stores=[]
    owned_services=[]
    library_actions=None
    governance_settings=None
    governance_catalog=None
    managed=None
    try:
        tenants=TenantStore(identity_path);stores.append(tenants)
        resources=ResourceStore(identity_path);stores.append(resources)
        tools=ToolStore(identity_path);stores.append(tools)
        from fde_federation import BrowserIdentity
        identity=BrowserIdentity(tenants,identity_path.parent)
        services={'plugin_enabled':enabled}
        if developer_signup:
            from dsh_plugin_runtime.identity import CurrentIdentity
            services['current_identity']=CurrentIdentity(identity.account_context,personal_superadmin=identity.personal_superadmin)
        if scheduled_backup:
            from fde_backup_supply import standalone_backup_services
            supplied=standalone_backup_services(instance=identity_path.parent,runtime=runtime_dir,
                account_lookup=identity.account_context,access=access,
                target_available=lambda target:managed.executor.admission(target)['invocation_ready'])
            services.update(supplied)
            owned_services.extend(supplied[k] for k in ('backup_registry','backup_cipher','backup_identity'))
        if write_authority_binding is not None:
            from app.service_providers.authority_receipts import create_authority_receipts
            if not isinstance(write_authority_binding,dict):
                raise ValueError('standalone_authority_binding_invalid')
            root=identity.account_context(write_authority_binding.get('account_id',''))
            if (not root or root['tenant_id']!=write_authority_binding.get('tenant_id')
                    or Path(client_access_path).resolve().parent!=identity_path.parent):
                raise ValueError('standalone_authority_binding_invalid')
            tenant=tenants.get_tenant(root['tenant_id'])
            if not tenant or tenant['code']!='standalone-fde':
                raise ValueError('standalone_authority_binding_invalid')
            receipt_service=create_authority_receipts(
                identity_path,client_access_path,write_authority_binding,identity.account_context,
                client_scope=PLATFORM_ACCESS_SCOPE)
            stores.append(receipt_service.store)
            services['authority_receipts']=receipt_service
        def standalone_account(principal):
            from dsh_plugin_runtime.host import require_principal
            require_principal(principal)
            account = identity.account_context(principal.account_id)
            tenant = tenants.get_tenant(principal.tenant_id)
            return bool(account and account['tenant_id'] == principal.tenant_id and tenant
                        and tenant['code'] == 'standalone-fde' and tenant['status'] == 'active')

        independent_diagnostics=developer_signup and 'diagnostics' in approved
        client_directory=None
        if independent_diagnostics:
            from app.service_providers.directory import DirectoryService
            access_path=Path(client_access_path).resolve()
            if access_path.parent!=identity_path.parent or access_path==identity_path:
                raise ValueError('standalone_client_directory_path_invalid')

            class StandaloneAssignmentRules:
                def decide(self, body, principal, *, cancel_event=None):
                    from dsh_plugin_runtime.client_context import get_client_context
                    current=identity.account_context(principal.account_id)
                    roles={'task:manage','platform:admin'}
                    if (not standalone_account(principal) or not current
                            or not roles.intersection(principal.permissions,current['permissions'])
                            or get_client_context(principal) is not None):
                        raise PermissionError('client_directory_forbidden')
                    action,request=body['action'],body['request']
                    if request.get('plugin_id')!=PLATFORM_ACCESS_SCOPE:
                        raise PermissionError('client_directory_source_forbidden')
                    if action=='list_clients':
                        plan={'kind':'clients','plugin_id':PLATFORM_ACCESS_SCOPE,
                              'limit':min(request['limit'],100),'order':'created_desc_id',
                              'fields':['id','account_id','user','tool','source_plugin']}
                    elif action=='validate_receiver_assignment':
                        plan={'kind':'receiver_assignment',**request,'fields':['eligible']}
                    else:
                        raise ValueError('client_directory_action_invalid')
                    return {'schema_version':1,'action':action,'result':plan}

            client_directory=DirectoryService(identity_path,client_access_path=access_path,
                rules=StandaloneAssignmentRules(),manifest_for=approved.get)
            owned_services.append(client_directory)
        if 'resource-library' in approved or independent_diagnostics:
            class CandidateDirectory:
                def validate_user(self, account_id, principal):
                    from dsh_plugin_runtime.host import require_principal
                    require_principal(principal)
                    current=identity.account_context(account_id)
                    return {'id': account_id, 'active': bool(current and
                        current.get('tenant_id')==principal.tenant_id and
                        current.get('status')!='disabled' and not current.get('disabled'))}
                def validate_receiver_tenant(self, tenant_id, principal):
                    return {'tenant_id': tenant_id, 'active': bool(developer_signup and
                        tenant_id == principal.tenant_id and standalone_account(principal))}
                def list_users(self, principal, query='', org_id=None, limit=100, offset=0):
                    if not developer_signup or not standalone_account(principal):
                        return []
                    if (not isinstance(query, str) or len(query) > 200
                            or type(limit) is not int or not 1 <= limit <= 100
                            or type(offset) is not int or not 0 <= offset <= 2147483647):
                        raise ValueError('invalid_directory_query')
                    users = (account for account in tenants.list_accounts(principal.tenant_id)
                             if account['status'] == 'active' and (org_id is None or account['org_id'] == org_id)
                             and (query.casefold() in (account.get('name') or '').casefold()
                                  or query.casefold() in account['username'].casefold()))
                    from itertools import islice
                    return [{key: account.get(key) for key in ('id', 'name', 'org_id', 'status')}
                            for account in islice(users, offset, offset + limit)]
            directory=CandidateDirectory()
            if client_directory is not None:
                directory.list_clients=client_directory.list_clients
                directory.validate_receiver_assignment=client_directory.validate_receiver_assignment
            services['directory']=directory
        if developer_signup:
            from app.plugin_settings import PluginSettingsService, PluginSettingsStore
            from fde_workbench import navigation_catalog
            intake_schema=({**approved['diagnostics'].metadata['config_schema']['enabled'],'default':True}
                           if independent_diagnostics else None)
            def settings_manifest(plugin_id):
                return current_manifest(plugin_id) if managed is not None else approved.get(plugin_id)
            def governance_schema(plugin_id):
                if plugin_id=='diagnostics' and intake_schema is not None:
                    return {'enabled':intake_schema}
                if plugin_id=='menu-management':
                    manifest=settings_manifest(plugin_id)
                    if manifest is not None:
                        return manifest.metadata['hosting']['tenant_settings']['schema']
                return None
            governance_settings=PluginSettingsService(PluginSettingsStore(identity_path),
                schema_provider=governance_schema,manifest_for=settings_manifest,owns_store=True)
            owned_services.append(governance_settings)
            def plugin_config(plugin_id, principal):
                if independent_diagnostics and plugin_id == 'diagnostics' and standalone_account(principal):
                    return {**governance_settings.get(plugin_id,principal),
                            'feedback_receiver_tenant_id':principal.tenant_id}
                return {}
            class WorkspaceCatalog:
                def snapshot(self,principal):
                    if not standalone_account(principal) or 'task:manage' not in principal.permissions:
                        raise PermissionError('standalone_developer_required')
                    ready=set(managed.host.manifests)|{'access','bot','governance','permissions','models'}
                    return navigation_catalog(ready)
            services.update(plugin_config=plugin_config,plugin_settings=governance_settings,
                            navigation_catalog=WorkspaceCatalog())
        if 'resource-library' in approved:
            if developer_signup:
                from fde_resource_supply import configure_storage
                from app.native_library_actions import NativeLibraryActions
                policy, storage=configure_storage(plugin_root,identity_path,Path(runtime_dir),stores)
                approved[policy.plugin_id]=policy
                services.update(storage)
                library_actions=NativeLibraryActions(host_for=lambda:managed.host, data_dir=runtime_dir,
                    manifest=approved['resource-library'],services=services,account_for=identity.account_context)
                owned_services.append(library_actions)
        model_store=None
        independent_testing=developer_signup and 'fde-testing' in approved
        if independent_testing:
            from fde_models import Connections
            from fde_testing_supply import ContinuationProjection, ModelTesting
            model_store=Connections(identity_path.parent,project/'plugins/_runtime/model-bridge/bin/fde-probe.mjs')
            services['testing']=ModelTesting(model_store,identity.account_context)
        if independent_testing or scheduled_backup:
            from fde_testing_supply import ContinuationProjection
            from app.store import TaskStore
            from app.service_providers.background_tasks import BackgroundTasks
            from dsh_plugin_runtime.public_services import ServiceProvider, ServiceDescriptor
            database=identity_path.parent/'fde-test-background.sqlite3'
            def background_service(_):
                task_runs=TaskStore(database)
                try:
                    background=BackgroundTasks(database,account_resolver=identity.account_context,
                        host_loader=lambda:managed.host,task_store=task_runs,
                        quota_resolver=lambda _:{'count_limit':2000,'size_limit_bytes':64*1024**2},
                        rules=ContinuationProjection(),owned_stores=(task_runs,),binding_owner=BACKGROUND_OWNER)
                    if scheduled_backup:
                        background.bind_backup_executor(services['backup_registry'])
                except BaseException:
                    task_runs._conn.close()
                    raise
                return {'background_tasks':background}
            services['_cordis_providers']=(*services.get('_cordis_providers',()),ServiceProvider(BACKGROUND_OWNER,(
                ServiceDescriptor('platform.tasks.background.v1','background_tasks','platform.tasks','request'),
            ),background_service),)
        if asset_supply:
            from app.service_providers.development_sources import DevelopmentSourceService
            # Standard read-only host service. Do not change the existing Cordis
            # profile before a developer adopts the approved asset plugin.
            services['development_sources']=DevelopmentSourceService(project,standalone=True)
        if catalog_initial_sha256 is not None:
            from fde_governance import FdeCatalogDirectory, MUTABLE
            governance_catalog=FdeCatalogDirectory(identity_path.parent/'plugin-catalog',
                plugin_root,catalog_initial_sha256,protected=frozenset(approved)-MUTABLE)
            services['_manifest_catalog']=governance_catalog.binding
            native_options.update(catalog_package_for=governance_catalog.packages,
                catalog_protected_ids=governance_catalog.protected,catalog_plugin_root=plugin_root,
                catalog_sealed_baseline=catalog_sealed_baseline,sealed_core_ui=sealed_core_ui,
                sealed_core_package=sealed_core_package)
        protected_sources=[project,source,*(m.plugin_dir for m in approved.values())]
        if governance_catalog is not None:protected_sources.append(plugin_root)
        def current_manifest(plugin_id):
            return managed.host.manifests.get(plugin_id)
        managed=NativeRuntime(project,runtime_dir,installation=installation,
            manifests=approved,services=services,credentials=None,
            model_bridge=None,model_service_factory=None,sdk_state_root=sdk_state_root,
            standalone_continuations=independent_testing or scheduled_backup,
            host_authorization_verifier=library_actions.verifier if library_actions else None,
            source_policy=SourceProtectionPolicy(list(dict.fromkeys(protected_sources)),[Path(runtime_dir).resolve()/key for key in approved]),
            authorize=current_plugin_authorizer(current_manifest,identity.account_context,access),
            entry_governance_permission='task:manage' if developer_signup else 'platform:admin',**native_options)
        if library_actions:
            from app.native_library_actions import bind_actions
            bind_actions(managed.host,library_actions)
    except BaseException:
        for service in reversed(owned_services):service.close()
        for store in reversed(stores):store._conn.close()
        raise

    @asynccontextmanager
    async def lifespan(application):
        try:yield
        finally:
            for service in reversed(owned_services):service.close()
            for store in reversed(stores):store._conn.close()
    app=FastAPI(title='Moss FDE',lifespan=lifespan)
    ui_root=project/'packages/dsh-ui'

    @app.get('/workspace-ui/resource-controls.js')
    def resource_controls():
        return FileResponse(ui_root/'resource-controls.mjs',media_type='text/javascript')

    @app.get('/workspace-ui/pagination.js')
    def pagination():
        return FileResponse(ui_root/'pagination.mjs',media_type='text/javascript')

    @app.get('/workspace-ui/preview/{asset}')
    def preview_asset(asset: str):
        if asset not in {'file-preview.js','pdf-renderer.js','pdf.core.js','pdf.worker.js','pdf.LICENSE.txt'}:
            raise HTTPException(404)
        return FileResponse(ui_root/'preview'/asset,media_type='text/javascript' if asset.endswith('.js') else 'text/plain')

    app.state.central_critical_plugin_ids=tuple(critical_plugin_ids)
    app.state.cutover_ready=lambda:managed.host.can_invoke('fde-task-management',timeout_s=1.5)
    handlers=create_handlers(get_data_permission_catalog=lambda:auth.DATA_PERMISSION_CATALOG,
        get_identity_templates=lambda:auth.IDENTITY_TEMPLATES,
        get_permission_catalog=lambda:auth.PERMISSION_CATALOG,
        get_current_account=identity.get_current_account,issue_session=identity.issue_session,
        require_permission=auth.require_permission,revoke_session=identity.revoke_session,
        get_tenant_store=lambda:tenants,resolve_account_context=identity.account_context)
    class WebLoginRequest(LoginRequest, LoginVerificationFields):
        pass

    authenticate = handlers['login']

    def web_login(body: WebLoginRequest, request: Request):
        if developer_signup:
            username=body.username.strip()
            canonical=username.lower() if username.isascii() else username
            # Preserve an exact legacy account, even if its password fails.
            if canonical!=username and tenants.find_account_by_username(username) is None:
                username=canonical
            body = body.model_copy(update={'username': username})
        return protected_login(request, body, identity_path, authenticate)

    handlers['login'] = web_login
    for method,path,name in [('POST','/auth/login','login'),('GET','/auth/me','me'),
            ('POST','/auth/logout','logout'),('GET','/auth/entry-policy','entry_policy')]:
        app.add_api_route(path,handlers[name],methods=[method])
    if developer_signup and self_registration:
        class Signup(BaseModel):
            model_config = ConfigDict(extra='forbid')
            username: str = Field(min_length=3, max_length=64, pattern=r'^[a-zA-Z0-9_.-]+$')
            password: str = Field(min_length=12, max_length=128)

        @app.post('/auth/register', status_code=201)
        def register_developer(body: Signup):
            matches = [t for t in tenants.list_tenants() if t['code'] == 'standalone-fde']
            if len(matches) != 1 or matches[0]['status'] != 'active':
                raise HTTPException(503, '独立开发空间未就绪')
            username = body.username.lower()
            try:
                tenants.create_account(matches[0]['id'], username, username,
                                       password=body.password, permissions=['task:manage'])
            except sqlite3.IntegrityError:
                raise HTTPException(409, '账号不可用，请使用其他账号') from None
            return {'username': username}

    platform_origin = None
    if developer_signup:
        platform_origin = json.loads((Path(runtime_dir)/'fde-task-management/central-instance.json').read_text())['origin']
    scoped=mount_client_access(app,client_access_path,identity.get_current_account,
        identity.account_context,lambda:managed.host,account_directory=tenants.list_accounts,personal_enrollment=developer_signup,
        platform_origin=platform_origin,
        business_authorizer=lambda account,plugin_id,metadata:require_plugin_grant(
            account,plugin_id,resources,tools,metadata),source_readiness=lambda plugin_id:managed.host.can_invoke(plugin_id,timeout_s=1.5))
    plugin_account=identity.personal_plugin_account(scoped) if developer_signup else scoped
    attach_native_to_app(app,managed,plugin_account,login_path='/login',cordis_http=not developer_signup)
    if developer_signup and independent_diagnostics and frontend_error_ingress is not None:
        import logging
        from app.api.frontend_error_reports import attach_fde_error_ingress
        try:
            attach_fde_error_ingress(app, frontend_error_ingress, identity_path.parent,
                                     identity.account_context, lambda: managed.host)
        except (OSError, ValueError, sqlite3.Error):
            logging.getLogger(__name__).warning('FDE frontend error ingress disabled: invalid private configuration')
    if scheduled_backup:
        attach_backup_wake(app,managed,background_dispatch)
    if library_actions:
        from fde_resource_supply import mount_resource_files
        mount_resource_files(app,library_actions,managed.host,identity)
    from fde_workbench import HEADERS, INSTALLED_WORK_TOOLS, mount_workbench
    if developer_signup:
        from fde_bot_framework import mount_bot
        from fde_governance import mount_governance
        from fde_permissions import mount_permissions, mount_team_accounts
        from fde_models import mount_models
        mount_bot(app,runtime_dir=runtime_dir,get_current_account=identity.get_current_account,
                  get_draft_account=scoped,headers=HEADERS)
        mount_governance(app,managed,identity.get_current_account,headers=HEADERS,
                         settings=governance_settings if independent_diagnostics else None,catalog=governance_catalog)
        mount_permissions(app,identity,tenants,headers=HEADERS)
        from app.client_access import ClientAccessStore
        from dsh_plugin_runtime.adapters import principal_from_account
        def read_admin_tasks(account,request):
            result=managed.host.call('fde-task-management','invoke',request,principal_from_account(account))
            if not isinstance(result,dict) or not result.get('ok'):raise ValueError('task_read_unconfirmed')
            return result['result']
        mount_team_accounts(app,identity,tenants,
            ClientAccessStore(client_access_path,account_lookup=identity.account_context),
            read_admin_tasks,headers=HEADERS)
        mount_models(app,instance=identity_path.parent,
            bridge=project/'plugins/_runtime/model-bridge/bin/fde-probe.mjs',identity=identity,headers=HEADERS,
            store=model_store)
    if developer_signup and audit_ingress is not None:
        import logging
        from datetime import datetime, timezone
        from app.tenant_authorization import tenant_authorization_live
        from fde_audit_ingress import SHA256, mount_audit_ingress
        from dsh_plugin_runtime.audit_receiver import AuditReceiverBinding
        def tenant_live(tenant_id):
            tenant=tenants.get_tenant(tenant_id)
            return bool(tenant and tenant.get('code')=='standalone-fde' and
                tenant_authorization_live(tenant,datetime.now(timezone.utc)))
        try:
            if (type(audit_ingress) is not dict or
                    set(audit_ingress)!={'sender_token_sha256','tenant_map','receiver_artifact'}):
                raise ValueError('standalone_audit_binding_required')
            digest=audit_ingress['receiver_artifact']
            tenant_map=audit_ingress['tenant_map']
            if (not isinstance(digest,str) or not SHA256.fullmatch(digest)
                    or type(tenant_map) is not dict or not tenant_map
                    or not all(type(value) is str and tenant_live(value) for value in tenant_map.values())):
                raise ValueError('standalone_audit_binding_invalid')
            mount_audit_ingress(app,sender_token_sha256=audit_ingress['sender_token_sha256'],
                tenant_map=tenant_map,tenant_live=tenant_live,
                bind_receiver=lambda:AuditReceiverBinding.from_host(managed.host,
                    receiver_id='security-audit',expected_artifact=digest))
        except (ValueError, TypeError, sqlite3.Error):
            logging.getLogger(__name__).warning('FDE audit ingress disabled: invalid independent binding')
    def effective_menu(account):
        from dsh_plugin_runtime.adapters import principal_from_account
        from dsh_plugin_runtime.host import HostError
        key='menu-management'
        if current_manifest(key) is None or not managed.executor.admission(key)['invocation_ready']:
            return None
        try:
            result=managed.host.call(key,'invoke',{'action':'effective'},principal_from_account(account))
        except (HostError,PermissionError,TimeoutError):
            return None
        if not isinstance(result,dict) or result.get('ok') is not True:
            return None
        value=result['result']
        config=value['config']
        rows=[r for r in config['menus'] if r['visible'] and r['id'] not in {'backup','security-audit'}]
        return {'source':key,'revision':value['revision'],'groups':[
            {'label':g['label'],'entries':[{'id':r['id'],'label':r['label']}
                                          for r in rows if r['group']==g['id']]}
            for g in config['groups'] if any(r['group']==g['id'] for r in rows)]}
    routes=mount_workbench(app,approved,bot_enabled=developer_signup,
                           registered_tools=(lambda: managed.host.manifests) if developer_signup else None,
                           asset_registered=(lambda: current_manifest('development-assets') is not None)
                           if asset_supply else None, account_for_request=identity.get_current_account,
                           effective_menu=effective_menu if developer_signup else None,
                           audit_registered=(lambda: current_manifest('security-audit') is not None)
                           if developer_signup else None)
    pages=routes+['/api/v1/hosted-plugins/'+key+'/page' for key in approved_manifests]
    if developer_signup:
        pages.extend('/api/v1/hosted-plugins/'+key+'/page' for key in INSTALLED_WORK_TOOLS if key not in approved_manifests)
    if asset_supply and 'development-assets' not in approved_manifests:
        pages.append('/api/v1/hosted-plugins/development-assets/page')

    @app.get('/')
    def index():return RedirectResponse(pages[0],status_code=307)

    from fde_login import mount_login
    mount_login(app,pages,developer_signup=developer_signup,self_registration=self_registration,federation=identity.rp)
    from fde_federation import mount_federation
    mount_federation(app,identity,pages)
    return app


def attach_backup_wake(app, managed, dispatch):
    """Use the Cordis-owned scheduler service inside the existing lifespan."""
    import asyncio
    import logging
    from starlette.concurrency import run_in_threadpool

    def wake():
        def admit():
            managed.host.services['background_tasks'].wake_admitted_policies()
        return dispatch(admit) if dispatch is not None else admit()

    previous=app.router.lifespan_context
    @asynccontextmanager
    async def lifespan(application):
        async with previous(application):
            stop=asyncio.Event()
            async def loop():
                while not stop.is_set():
                    try:
                        await asyncio.wait_for(stop.wait(),BACKUP_WAKE_SECONDS)
                    except TimeoutError:
                        try:await run_in_threadpool(wake)
                        except Exception as exc:
                            logging.getLogger(__name__).warning('fde_backup_wake_failed: %s',type(exc).__name__)
            task=asyncio.create_task(loop())
            try:yield
            finally:
                stop.set()
                await task
    app.router.lifespan_context=lifespan


def _source_roots(path):
    """Trusted deployment inputs only; data paths are never inferred from code."""
    raw=Path(path).read_bytes()
    if len(raw)>1024*1024:raise ValueError('central_config_invalid')
    value=json.loads(raw)
    roots={}
    for key in ('project_root','platform_source_root'):
        if key not in value:continue
        raw=value[key]
        if (not isinstance(raw,str) or not Path(raw).is_absolute()
                or any(p.is_symlink() for p in (Path(raw),*Path(raw).parents))
                or not Path(raw).is_dir()):
            raise ValueError('central_source_root_invalid')
        roots[key]=Path(raw).resolve()
    if bool(roots) and len(roots)!=2:raise ValueError('central_source_root_invalid')
    return roots


def _check_app_imports(source):
    import sys
    root=source/'apps/server/app'
    for name,module in tuple(sys.modules.items()):
        if name!='app' and not name.startswith('app.'):continue
        paths=[getattr(module,'__file__',None),getattr(getattr(module,'__spec__',None),'origin',None),
               *getattr(module,'__path__',())]
        if any(not p or not Path(p).resolve().is_relative_to(root) for p in paths):
            raise ValueError('central_active_source_already_imported')


def _bootstrap_paths(project_root=None, platform_source_root=None):
    """Same public source/memory-wheel startup convention as the product entry."""
    import hashlib
    import os
    import sys
    project=Path(project_root).resolve() if project_root is not None else ROOT
    source=Path(platform_source_root).resolve() if platform_source_root is not None else ROOT
    fixed=platform_source_root is not None
    if fixed:
        _check_app_imports(source)
        if not (source/'apps/server/app/__init__.py').is_file():
            raise ValueError('central_source_root_invalid')
        # app is a regular package; its frozen __path__ also closes lazy imports.
        sys.path[:]=[item for item in sys.path if item and not (Path(item)/'app').is_dir()
                     and Path(item).resolve()!=project]
        os.environ.setdefault('DSH_DATA_DIR',str(project/'apps/server/data'))
    sys.path.insert(0,str(source/'plugins/_runtime'))
    if fixed and 'runtime_bootstrap' in sys.modules:
        module=sys.modules['runtime_bootstrap']
        expected=source/'plugins/_runtime/runtime_bootstrap.py'
        if any(not p or Path(p).resolve()!=expected for p in
               (getattr(module,'__file__',None),getattr(getattr(module,'__spec__',None),'origin',None))):
            raise ValueError('central_active_bootstrap_already_imported')
    from runtime_bootstrap import bootstrap_runtime
    runtime=bootstrap_runtime(project)
    wheel=os.environ.get('DSH_MEMORY_WHEEL')
    memory=Path(wheel) if wheel else ROOT/'plugins/memory/src'
    if wheel:
        expected=os.environ.get('DSH_MEMORY_WHEEL_SHA256','')
        if not memory.is_file() or len(expected)!=64 or hashlib.sha256(memory.read_bytes()).hexdigest()!=expected:
            raise ValueError('memory_public_package_unavailable')
    sys.path[:0]=[str(runtime),*([str(memory)] if not fixed or wheel else []),str(source/'apps/server')]
    if not fixed:sys.path.append(str(ROOT))
    if fixed:_check_app_imports(source)


def _deployment_config(path):
    """Read-only validation. NativeRuntime repeats its state-root protection."""
    raw=Path(path).read_bytes()
    if len(raw)>1024*1024:raise ValueError('central_config_invalid')
    value=json.loads(raw)
    fields={'approved_manifest_paths','identity_path','client_access_path','runtime_dir','installation','sdk_state_root','port','critical_plugin_ids'}
    if not isinstance(value,dict) or not fields<=set(value) or set(value)-fields-{'host','project_root','platform_source_root','write_authority_binding','maintenance'}:
        raise ValueError('central_config_invalid')
    if value.get('host','127.0.0.1')!='127.0.0.1' or type(value['port']) is not int or not 1<=value['port']<=65535:
        raise ValueError('central_config_invalid')
    def absolute(item):
        if not isinstance(item,str) or not item or not Path(item).is_absolute():raise ValueError('central_config_invalid')
        return Path(item).resolve()
    paths={key:absolute(value[key]) for key in fields-{'approved_manifest_paths','port','critical_plugin_ids'}}
    manifests=value['approved_manifest_paths']
    if not isinstance(manifests,list) or not 1<=len(manifests)<=256:raise ValueError('central_config_invalid')
    from dsh_plugin_runtime.host import read_manifest
    approved={}
    for item in manifests:
        manifest=read_manifest(absolute(item))
        if manifest is None or manifest.plugin_id in approved:raise ValueError('central_config_invalid')
        approved[manifest.plugin_id]=manifest
    critical=value['critical_plugin_ids']
    if (not isinstance(critical,list) or not critical or any(not isinstance(key,str) for key in critical)
            or len(set(critical))!=len(critical) or not set(critical)<=set(approved)):
        raise ValueError('central_config_invalid')
    for field,tables in [('identity_path',{'tenant','account','session'}),('client_access_path',{'grants','client_invitations'})]:
        database=paths[field]
        if not database.is_file():raise ValueError('central_existing_authority_required')
        try:
            connection=sqlite3.connect(database.as_uri()+'?mode=ro&immutable=1',uri=True)
            try:actual={row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            finally:connection.close()
        except sqlite3.Error:raise ValueError('central_existing_authority_required') from None
        if not tables<=actual:raise ValueError('central_existing_authority_required')
    if not paths['installation'].is_dir():raise ValueError('central_config_invalid')
    state=paths['sdk_state_root'];original=Path(value['sdk_state_root'])
    roots=_source_roots(path)
    forbidden=[ROOT,*roots.values(),paths['runtime_dir'],paths['installation'],ROOT/'plugins/_runtime',*(m.plugin_dir for m in approved.values())]
    if (any(p.is_symlink() for p in (original,*original.parents)) or (state.exists() and not state.is_dir())
            or any(state==root or state.is_relative_to(root) or root.is_relative_to(state) for root in forbidden)):
        raise ValueError('native_sdk_state_root_invalid')
    authority=value.get('write_authority_binding')
    if 'write_authority_binding' in value and (type(authority) is not dict or set(authority)!={'central_id','project_id','tenant_id','account_id','approval_reference'} or any(type(v) is not str or not v or len(v)>2000 for v in authority.values())):raise ValueError('central_authority_binding_invalid')
    maintenance=value.get('maintenance')
    if maintenance is not None:
        from app.service_providers.maintenance_authority import validate_install_config
        maintenance=validate_install_config(maintenance,roots.get('project_root',ROOT))
    return {'approved_manifests':approved,'critical_plugin_ids':tuple(critical),**paths,**roots,**({'write_authority_binding':authority} if authority is not None else {}),**({'maintenance_config':maintenance} if maintenance is not None else {})},value['port']


def _supervised_server(app, port):
    """One existing Uvicorn lifecycle; launchd owns any subsequent restart."""
    import logging
    import uvicorn
    class CentralServer(uvicorn.Server):
        sdk_lost=False
        critical_seen=None
        async def on_tick(self, counter):
            if await super().on_tick(counter):return True
            managed=app.state.plugin_runtime
            # NativeRuntime enters running only after actual SDK startup.
            # Normal shutdown has already set should_exit in the parent hook.
            if self.started and managed.phase=='running' and managed.sdk.pid is None:
                self.sdk_lost=True
                self.should_exit=True
                logging.getLogger(__name__).error('central_sdk_exited_shutdown')
                return True
            if self.started and managed.phase=='running':
                critical=getattr(app.state,'central_critical_plugin_ids',())
                if critical:
                    if self.critical_seen is None:self.critical_seen={}
                    observed=managed.executor.execution_observation(critical)
                    for key,row in observed.items():
                        if row['state']=='ready':self.critical_seen[key]=row['instance_id']
                        elif row['state']=='failed':
                            self.sdk_lost=True;self.should_exit=True
                            logging.getLogger(__name__).error('central_critical_worker_failed_shutdown')
                            return True
            return False
    return CentralServer(uvicorn.Config(app,host='127.0.0.1',port=port,workers=1,reload=False))


def main(argv=None):
    import argparse
    import sys
    parser=argparse.ArgumentParser(description='Independent approved hosted-plugin deployment')
    parser.add_argument('--config',required=True)
    parser.add_argument('--check',action='store_true')
    args=parser.parse_args(argv)
    try:
        roots=_source_roots(args.config)
        _bootstrap_paths(roots.get('project_root'),roots.get('platform_source_root'))
        options,port=_deployment_config(args.config)
    except Exception:
        # Deployment JSON/paths and authority contents may contain private data.
        print('central_config_preflight_failed',file=sys.stderr)
        return 2
    if args.check:
        print(json.dumps({'ok':True,'checked':True,'plugin_ids':sorted(options['approved_manifests'])}))
        return 0
    server=_supervised_server(create_app(**options),port)
    server.run()
    return 1 if server.sdk_lost else 0


if __name__=='__main__':
    raise SystemExit(main())
