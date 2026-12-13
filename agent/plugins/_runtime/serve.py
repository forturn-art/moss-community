#!/usr/bin/env python3
"""Product entry: one official SDK composition and the existing trusted services."""
import argparse
import ast
import re
import stat
import json
import os
import hashlib
from pathlib import Path
import sys
import sqlite3

# Configure before bootstrap/imports so a failed installation has a durable error.
# Importing this entry in tests or tools must not change their logging or streams.
if __name__ == '__main__':
    from runtime_logging import configure
    configure()
    import logging
    logging.getLogger('runtime').info('stage=startup begin')

# Select the fixed bootstrap by its exact entry tree before importing app/SDK.
_ENTRY_ROOT=Path(__file__).resolve().parents[2]
_project=os.environ.get('DSH_PROJECT_ROOT');_source=os.environ.get('DSH_PLATFORM_SOURCE_ROOT')
if _project is not None or _source is not None:
    if not _project or not _source:raise RuntimeError('platform_source_roots_required')
    for _raw in (_project,_source):
        _path=Path(_raw)
        if not _path.is_absolute() or '..' in _path.parts or not _path.is_dir() or any(p.is_symlink() for p in (_path,*_path.parents)):
            raise RuntimeError('platform_source_root_invalid')
    if _ENTRY_ROOT!=Path(_source):raise RuntimeError('platform_source_identity_mismatch')
_BOOTSTRAP=_ENTRY_ROOT/'plugins/_runtime/runtime_bootstrap.py'
if not _BOOTSTRAP.is_file() or any(p.is_symlink() for p in (_BOOTSTRAP,*_BOOTSTRAP.parents)):
    raise RuntimeError('platform_source_incomplete')
import importlib.util
_spec=importlib.util.spec_from_file_location('_dsh_selected_runtime_bootstrap',_BOOTSTRAP)
_bootstrap=importlib.util.module_from_spec(_spec);_spec.loader.exec_module(_bootstrap)
ROOT,SOURCE_ROOT,FIXED_PLATFORM_SOURCE=_bootstrap.platform_roots(__file__)
if FIXED_PLATFORM_SOURCE:_bootstrap.validate_existing_data_root()
_memory_wheel=os.environ.get('DSH_MEMORY_WHEEL')
if FIXED_PLATFORM_SOURCE and (not _memory_wheel or not os.environ.get('DSH_MEMORY_WHEEL_SHA256')):
    raise RuntimeError('memory_fixed_package_required')
_memory_package=Path(_memory_wheel) if _memory_wheel else SOURCE_ROOT/'plugins/memory/src'
if _memory_wheel:
    _memory_sha=os.environ.get('DSH_MEMORY_WHEEL_SHA256','')
    if (not _memory_package.is_file() or len(_memory_sha)!=64
            or (FIXED_PLATFORM_SOURCE and (not _memory_package.is_absolute() or '..' in _memory_package.parts or any(p.is_symlink() for p in (_memory_package,*_memory_package.parents))))
            or hashlib.sha256(_memory_package.read_bytes()).hexdigest()!=_memory_sha):
        raise RuntimeError('memory_public_package_unavailable')
_runtime_package=_bootstrap.bootstrap_runtime(ROOT)
if FIXED_PLATFORM_SOURCE:
    _app=SOURCE_ROOT/'apps/server/app'
    for _name,_module in tuple(sys.modules.items()):
        if _name!='app' and not _name.startswith('app.'):continue
        _paths=[getattr(_module,'__file__',None),getattr(getattr(_module,'__spec__',None),'origin',None),*getattr(_module,'__path__',())]
        if any(not value or not Path(value).resolve().is_relative_to(_app) for value in _paths):
            raise RuntimeError('platform_active_source_mismatch')
    sys.path[:]=[value for value in sys.path if value and not (Path(value)/'app').is_dir() and Path(value).resolve()!=ROOT]
sys.path[:0]=[str(_runtime_package),str(_memory_package),str(SOURCE_ROOT/'apps/server'),str(SOURCE_ROOT)]

def _retirement_bytes(path, expected, bootstrap, *, limit, private):
    """One pinned deployment record, from one bounded verified descriptor."""
    try:
        path=Path(path)
        if (not path.is_absolute() or '..' in path.parts or not bootstrap._no_links(path)
                or not isinstance(expected,str) or re.fullmatch('[0-9a-f]{64}',expected) is None):raise ValueError
        flags=os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK
        descriptor=os.open(path,flags)
        try:
            before=os.fstat(descriptor)
            if (not stat.S_ISREG(before.st_mode) or before.st_uid!=os.getuid() or before.st_nlink!=1
                    or before.st_size>limit or before.st_mode&0o022
                    or private and stat.S_IMODE(before.st_mode)!=0o600):raise ValueError
            parts=[];size=0
            while True:
                part=os.read(descriptor,min(65536,limit+1-size))
                if not part:break
                parts.append(part);size+=len(part)
                if size>limit:raise ValueError
            after=os.fstat(descriptor);current=path.lstat()
            identity=lambda info:(info.st_dev,info.st_ino,info.st_mode,info.st_uid,info.st_nlink,
                                  info.st_size,info.st_mtime_ns,info.st_ctime_ns)
            if identity(before)!=identity(after) or identity(after)!=identity(current) or not bootstrap._no_links(path):raise ValueError
            raw=b''.join(parts)
            if len(raw)!=after.st_size or hashlib.sha256(raw).hexdigest()!=expected:raise ValueError
            return raw
        finally:os.close(descriptor)
    except (OSError,ValueError,TypeError,OverflowError):
        raise ValueError('trusted_provider_retirement_required') from None


def _retirement_json(path, expected, bootstrap, *, limit, private):
    def unique(pairs):
        result={}
        for key,value in pairs:
            if key in result:raise ValueError
            result[key]=value
        return result
    def constant(_):raise ValueError
    try:
        raw=_retirement_bytes(path,expected,bootstrap,limit=limit,private=private)
        value=json.loads(raw,object_pairs_hook=unique,parse_constant=constant)
        pending=[(value,0)];count=0
        while pending:
            item,depth=pending.pop();count+=1
            if depth>64 or count>500000:raise ValueError
            if type(item)is dict:pending.extend((v,depth+1)for v in item.values())
            elif type(item)is list:pending.extend((v,depth+1)for v in item)
        return value
    except (ValueError,TypeError,UnicodeError,RecursionError):
        raise ValueError('trusted_provider_retirement_required') from None


def approved_provider_retirement(environment, *, source, runtime_dir, bootstrap):
    """Optional operator-only pair; validate before importing/creating any service."""
    filename=environment.get('DSH_PROVIDER_RETIREMENT_FILE');digest=environment.get('DSH_PROVIDER_RETIREMENT_SHA256')
    if filename is None and digest is None:return None
    try:
        if filename is None or digest is None:raise ValueError
        value=_retirement_json(filename,digest,bootstrap,limit=256*1024,private=True)
        if type(value)is not dict or set(value)!={'schema_version','from_parent','target_parent','source_root','sdk_sha256','runtime_dir','retirement'} or type(value['schema_version'])is not int or value['schema_version']!=1:raise ValueError
        target=value['target_parent']
        if type(target)is not dict or set(target)!={'path','sha256'}:raise ValueError
        parent=_retirement_json(target['path'],target['sha256'],bootstrap,limit=16*1024*1024,private=False)
        if (parent.get('schema')!='task150-platform-runtime/v2' or value['source_root']!=str(source)
                or parent['platform_source_root']!=str(source) or parent['entry']!=str(source/'plugins/_runtime/serve.py')
                or value['sdk_sha256']!=environment.get('DSH_RUNTIME_WHEEL_SHA256') or parent['wheel']['sha256']!=value['sdk_sha256']
                or value['runtime_dir']!=str(runtime_dir) or parent['runtime_root']!=str(runtime_dir)
                or parent['project_root']!=str(ROOT)):raise ValueError
        proof=value['retirement']
        if type(proof)is not dict or set(proof)!={'before_initial_sha256','entries'} or type(proof['entries'])is not list or not 0<len(proof['entries'])<=64:raise ValueError
        # Only hash-pinned program declarations establish historical root ownership.
        def owners(manifest):
            result=set();directory=Path(manifest['platform_source_root'])
            for relative,row in manifest['source_inventory'].items():
                if not relative.startswith('apps/server/app/service_providers/') or '/'in relative.removeprefix('apps/server/app/service_providers/') or not relative.endswith('.py') or row.get('type')!='file':continue
                raw=_retirement_bytes(directory/relative,row['sha256'],bootstrap,limit=256*1024,private=False)
                declarations=[node.value for node in ast.parse(raw).body if isinstance(node,ast.Assign) and len(node.targets)==1 and isinstance(node.targets[0],ast.Name) and node.targets[0].id=='CORDIS_OWNER']
                if len(declarations)>1:raise ValueError
                if declarations:
                    key=ast.literal_eval(declarations[0])
                    if type(key)is not str or key in result:raise ValueError
                    result.add(key)
            if not result:raise ValueError
            return result
        origin_record=value['from_parent']
        if type(origin_record)is not dict or set(origin_record)!={'path','sha256'}:raise ValueError
        origin=_retirement_json(origin_record['path'],origin_record['sha256'],bootstrap,limit=16*1024*1024,private=False)
        if origin.get('schema')!='task150-platform-runtime/v2' or any(origin[key]!=parent[key] for key in ('project_root','runtime_root','wheel')):raise ValueError
        target_roots=owners(parent);retired_roots=owners(origin)-target_roots
        if {row['id']for row in proof['entries']}!=retired_roots:raise ValueError
        from dsh_plugin_runtime.native_runtime import NativeRuntime
        from dsh_plugin_runtime.native_process import NativeSDKProcess
        installation=ROOT/'sandbox/dsh-standalone/0.2.2-rc.5'
        before=NativeRuntime._verified_home_initial(runtime_dir/'sdk-home',installation)
        checksum=lambda rows:hashlib.sha256(json.dumps(rows,ensure_ascii=False,sort_keys=True).encode()).hexdigest()
        if checksum(before)!=proof['before_initial_sha256']:
            before=NativeRuntime._verified_home_initial(runtime_dir/'sdk-home',installation,retirement_before=True)
        ids={row['id']for row in proof['entries']}
        if ids&target_roots:raise ValueError
        NativeSDKProcess._provider_retirement_ids(before,[row for row in before if row['id']not in ids],proof)
        return proof
    except (OSError,ValueError,TypeError,KeyError,AttributeError,RecursionError,SyntaxError):
        raise ValueError('trusted_provider_retirement_required') from None


def approved_native_manifests(root):
    """Use the operator's complete hashed catalog in source and fixed deployments."""
    catalog=os.environ.get('DSH_MANIFEST_CATALOG')
    digest=os.environ.get('DSH_MANIFEST_CATALOG_SHA256')
    if catalog is None and digest is None:
        raise ValueError('approved_manifest_catalog_required')
    from dsh_plugin_runtime.manifest_catalog import read_manifest_catalog
    manifests=list(read_manifest_catalog(catalog,digest,plugin_root=Path(root)/'plugins').values())
    # Keep the public factory on the same hash-verified package already imported
    # by the product entry; load_factory still enforces its normal path check.
    if _memory_wheel:
        from dataclasses import replace
        manifests = [replace(manifest, python_path=_memory_package.resolve())
                     if manifest.plugin_id == 'memory' else manifest for manifest in manifests]
    return {manifest.plugin_id: manifest for manifest in manifests}


def approved_remote_plugin_ids(manifests, value=None):
    """Parse only operator DSH_REMOTE_PLUGIN_IDS; never discover or enable IDs."""
    try:
        ids=[] if value is None else json.loads(value)
        if (not isinstance(ids,list) or any(not isinstance(key,str) or key not in manifests for key in ids)
                or len(set(ids))!=len(ids) or (ids and len(ids)>=len(manifests))):
            raise ValueError
    except (TypeError,ValueError):
        raise ValueError('approved_remote_plugin_ids_required') from None
    return tuple(ids)


from app.native_host_supply import approved_plugin_paths


# Compatibility re-export for existing trusted host factories.
from app.client_access import current_plugin_authorizer, plugin_enabled


def current_conversation_authorizer(conversations, account_for):
    import logging
    def denied(reason):
        logging.getLogger(__name__).warning('native_session_authorization_denied reason=%s', reason)
        return False
    def authorize(tenant, account_id, conversation_id):
        current = account_for(account_id)
        if not current:
            return denied('account_unavailable')
        if current.get('tenant_id') != tenant:
            return denied('account_tenant_mismatch')
        record = conversations.get(conversation_id)
        if not record:
            return denied('conversation_unavailable')
        if record.get('tenant') != tenant:
            return denied('conversation_tenant_mismatch')
        if record.get('owner_account_id') != account_id and record.get('shared') is not True:
            return denied('conversation_owner_mismatch')
        return True
    return authorize


def current_trial_authorizer(account_for):
    """Trials need a live exact actor, never a fabricated product conversation.

    Pure text retains the existing login contract. Actual tool permissions are
    still checked by their normal live executors; a trial ID grants no rights.
    """
    def authorize(tenant, account_id):
        current = account_for(account_id)
        return (isinstance(current, dict) and current.get('account_id') == account_id
                and current.get('tenant_id') == tenant)
    return authorize


def run_managed_server(app, managed, host, port):
    import uvicorn

    class ManagedServer(uvicorn.Server):
        lifespan_finished = False
        drain_error = None

        async def _wait_tasks_to_complete(self):
            # Uvicorn has stopped listening. Release native waits before waiting
            # for durable responses; leave gateway/R8/plugin teardown to lifespan.
            try:
                managed.sdk.stop_runs()
            except Exception as error:
                self.drain_error = error
            await super()._wait_tasks_to_complete()

        async def shutdown(self, sockets=None):
            await super().shutdown(sockets=sockets)
            shutdown_event = getattr(self.lifespan, 'shutdown_event', None)
            self.lifespan_finished = bool(shutdown_event and shutdown_event.is_set())
            if self.drain_error is not None:
                raise self.drain_error
            if getattr(self.lifespan, 'shutdown_failed', False):
                raise RuntimeError('native_lifespan_shutdown_failed')

    server = ManagedServer(uvicorn.Config(app, host=host, port=port, log_config=None))
    try:
        server.run()
    finally:
        if not server.lifespan_finished:
            managed.close()


def native_learning_config(value):
    """Project the 16 public memory DESIGN fields, never old context/model settings."""
    from app.native_memory_background import project_learning_config
    return project_learning_config(value)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', nargs='?', choices=('serve', 'check'), default='serve')
    parser.add_argument('--port', type=int, default=8000)
    parser.add_argument('--timeout', type=int, default=900)
    parser.add_argument('--host', default='0.0.0.0')
    args = parser.parse_args()
    runtime_dir=Path(os.environ.get('DSH_RUNTIME_DIR') or ROOT/'sandbox'/'plugin-runtime')
    retirement=approved_provider_retirement(os.environ,source=SOURCE_ROOT,runtime_dir=runtime_dir,bootstrap=_bootstrap)
    from dsh_plugin_runtime.product import build_source_protection_policy
    from app.native_sdk_runtime import ProductNativeRuntime, attach_native_to_app
    from app.store import DB_PATH
    from app.model_capacity import bridge_startup_environment
    def _enabled(plugin_id):
        return plugin_enabled(plugin_id, DB_PATH)
    # 插件运行时数据目录可被 DSH_RUNTIME_DIR 覆盖：生产实例用独立目录，避免与开发实例抢单例锁（决定账 #33 环境分离）
    import os as _os
    from dsh_plugin_runtime.fixed_process_specs import load_process_resources
    process_resources=load_process_resources(runtime_dir.resolve())
    manifests = approved_native_manifests(ROOT)
    remote_ids = approved_remote_plugin_ids(manifests, _os.environ.get("DSH_REMOTE_PLUGIN_IDS"))
    from dsh_plugin_runtime.remote_http import approved_remote_origins,RemoteHTTP,remote_ready,RemoteHTTPMiddleware
    remote_origins=approved_remote_origins(remote_ids,_os.environ.get('DSH_REMOTE_PLUGIN_ORIGINS'))
    # 决定账（WEB-SEARCH-01）：注入插件设置/可调用授权服务 + 凭据解析器（宿主端，插件经 HostContext 使用）
    from app.plugin_services import build_host_services
    from app.library_datasets import managed_file_writer
    from dsh_plugin_runtime.browser_skill import configured_service
    browser_skill = configured_service(_os.environ, runtime_dir / "browser-skill")
    datasets_root = Path(DB_PATH).parent/'datasets'
    def _lazy_export_writer():
        resolved = None
        def write(name, data, principal):
            nonlocal resolved
            if resolved is None:
                from app.main import file_store, storage_control_store, _disk_path
                resolved = managed_file_writer(file_store, storage_control_store, _disk_path, datasets_root)
            return resolved(name, data, principal)
        return write
    runtime_ref = {}
    _host_services, _credential_resolver = build_host_services(db_path=DB_PATH, plugin_enabled=_enabled, browser_skill=browser_skill,
        files_root=Path(DB_PATH).parent/'files', datasets_root=datasets_root, write_file=_lazy_export_writer(),
        approved_manifests=manifests,
        manifest_for=lambda plugin: runtime_ref['runtime'].host.get_manifest(plugin),
        background_supply={'account_resolver':__import__('app.auth',fromlist=['account_context']).account_context,
            'source_runtime':not FIXED_PLATFORM_SOURCE and _runtime_package.resolve()==(SOURCE_ROOT/'plugins/_runtime/src').resolve(),
            'host_loader':lambda:runtime_ref['runtime'].host})
    from app.service_providers.governance_audit import create_governance_audit
    _services = {'plugin_enabled':_enabled,
                 'governance_audit':create_governance_audit(DB_PATH),
                 **_host_services,
                 'plugin_paths': approved_plugin_paths(ROOT, runtime_dir), 'process_resources':process_resources}
    from app.native_host_supply import bind_native_host_services
    bind_native_accounts, release_native_services = bind_native_host_services(_services,
        runtime_for=lambda: runtime_ref.get('runtime'),
        get_tool_store=lambda: _memory_state().tool_store,
        get_resource_store=lambda: _memory_state().resource_store)
    from app.host_model_service import HostModelService,bind_model_service,model_dispatch,unbind_model_service
    from app.model_catalog import catalog_store
    from app.interaction_archive import InteractionArchive
    interaction_archive = InteractionArchive(DB_PATH)
    def model_service_factory(bridge):
        from app.service_providers.model_runtime import managed_model_supply
        from app.runtime import set_host_model_service
        return managed_model_supply(bridge,catalog_store,principal_for=account_context,archive=interaction_archive,
            publish=lambda service,facade:set_host_model_service(service,facade))
    from app.auth import account_context
    from app.native_memory_documents import build_foreground_capture
    from dsh_plugin_runtime.adapters import principal_from_account
    # Late store resolution preserves startup ordering and never calls the old gateway.
    def _memory_state():
        from app import main as state
        return state
    background_ref = {}
    def memory_allowed(actor=None):
        if 'memory' not in manifests or not _enabled('memory'):
            return False
        return (actor is None or _host_services['plugin_access'].check(
            'memory', principal_from_account(actor)) is True)
    def background_authorized(actor, action, params):
        worker = background_ref.get('worker')
        return worker is not None and worker.authorize(actor, action, params) is True
    def foreground_activity(tenant, account):
        worker = background_ref.get('worker')
        if worker is not None:
            worker.cancel_account(tenant, account)
    def close_background():
        worker = background_ref.get('worker')
        receipt = worker.close() if worker is not None else None
        if worker is not None and receipt.get('stopped') is not True:
            return receipt  # Keep both owned objects for truthful subsequent close.
        if worker is not None:
            _memory_state().set_native_memory_background(None)
            background_ref.pop('worker')
        executor = background_ref.pop('executor', None)
        if executor is not None:
            executor.shutdown(wait=False, cancel_futures=True)
        return receipt
    native_documents, native_capture = build_foreground_capture(
        host_for=lambda: managed.host, account_for=account_context,
        conversation_for=lambda cid: _memory_state().conv_store.get(cid),
        project_for=lambda pid, **scope: _memory_state().conv_store.get_project(pid, **scope),
        config_for=lambda actor: _memory_state().context_config_store.get_config(actor['tenant_id']),
        plugin_allowed=memory_allowed,
        authorize_background=background_authorized,
        authorize_control=lambda action, request: memory_allowed(),
        on_activity=foreground_activity)
    from app.native_library_actions import NativeLibraryActions, bind_actions
    from dsh_plugin_runtime.host_authorization import HostGrantVerifierRouter
    library_actions = NativeLibraryActions(host_for=lambda: managed.host, data_dir=runtime_dir,
        manifest=manifests.get('resource-library'), services=_services, account_for=account_context)
    host_verifiers = HostGrantVerifierRouter({'memory':native_documents.verifier,
                                            'resource-library':library_actions.verifier})
    def quiesce_owned_work():
        from app.memory_learning import bind_documents
        bind_documents()
        # Each known owner rejects new work before bounded physical teardown.
        try:
            library_receipt = library_actions.close()
            background_receipt = close_background()
            if (not library_receipt['stopped'] or
                    background_receipt is not None and not background_receipt['stopped']):
                raise RuntimeError('native_host_shutdown_incomplete')
        finally:
            release_native_services()
    _services['_manifest_catalog']=(os.environ['DSH_MANIFEST_CATALOG'],os.environ['DSH_MANIFEST_CATALOG_SHA256'])
    managed = ProductNativeRuntime(ROOT, runtime_dir, manifests=manifests,
                                   env_provider=lambda: bridge_startup_environment({}),
                                   services=_services, credentials=_credential_resolver, model_service_factory=model_service_factory,
                                   source_policy=build_source_protection_policy(ROOT),
                                   authorize=current_plugin_authorizer(manifests, account_context, _host_services['plugin_access'],
                                       business_asset_stores=lambda: (_memory_state().resource_store, _memory_state().tool_store)),
                                   host_authorization_verifier=host_verifiers,
                                   before_close=quiesce_owned_work,
                                   **({"approved_remote_ids":remote_ids} if remote_ids else {}),
                                   **({"approved_provider_retirement":retirement} if retirement is not None else {}))
    runtime_ref['runtime'] = managed
    bind_actions(managed.host, library_actions)
    from app.memory_learning import bind_documents
    bind_documents(native_documents, account_context,
                   lambda actor: _memory_state().context_config_store.get_config(actor['tenant_id']))
    try:
        from app.main import app, tenant_store, conv_store, set_native_memory_capture
        bind_native_accounts(tenant_store)
        set_native_memory_capture(native_capture if 'memory' in manifests else None)
        from app.native_memory_background import NativeMemoryBackground
        from app.model_observation import background_observation, background_work
        from dsh_plugin_runtime.model_service import model_scope
        def learning_scope(actor, cancel_event, deadline):
            return model_scope(managed.host.services.get('models'), actor['tenant_id'], actor['account_id'],
                deadline=deadline, cancel_event=cancel_event, consumer='plugin:memory:native_learning')
        def learning_observation(actor, items):
            # One real source run owns the batch cost; all sources stay in the provider receipt.
            first = items[0]
            info = background_observation(DB_PATH, actor, first.get('native_run_id'),
                first.get('conversation_id'), 'native_personal_memory')
            return background_work(info)
        def learning_project_allowed(actor, project_id):
            project = conv_store.get_project(project_id, tenant=actor["tenant_id"], owner_account_id=actor["account_id"])
            return isinstance(project, dict) and project.get('tenant') == actor['tenant_id']
        state = _memory_state()
        _services['_deployment_options']['_trusted_execution_app']=lambda:state
        from concurrent.futures import ThreadPoolExecutor
        from threading import BoundedSemaphore
        learning_executor = ThreadPoolExecutor(max_workers=4, thread_name_prefix="native-memory-learning")
        learning_slots = BoundedSemaphore(16)
        background_ref['executor'] = learning_executor
        background = NativeMemoryBackground(documents=native_documents, account_for=account_context,
            conversation_for=conv_store.get, project_for=learning_project_allowed,
            config_for=lambda actor: native_learning_config(state.context_config_store.get_config(actor['tenant_id'])),
            plugin_allowed=memory_allowed, submit=learning_executor.submit,
            acquire_slot=lambda: learning_slots.acquire(blocking=False), release_slot=learning_slots.release,
            model_scope_for=learning_scope, observation_for=learning_observation, archive=interaction_archive)
        background_ref['worker'] = background
        state.set_native_memory_background(background)
        from app.auth import get_current_account
        from app.client_access import mount_client_access
        from app.business_access import require_plugin_grant
        from app.main import resource_store, tool_store
        from app.client_access import ClientAccessStore
        from app.security_audit import register_platform_source
        client_access_path = Path(DB_PATH).with_name('client-access.sqlite3')
        register_platform_source(tenant_store.db_path, client_access_path)
        remote_proxy=RemoteHTTP(remote_origins,allow_loopback_http=True,
            locate_plugin=ClientAccessStore(client_access_path).locate_plugin_hash)
        scoped_account = mount_client_access(app, client_access_path,
                                            get_current_account, account_context, lambda: managed.host,
                                            account_directory=tenant_store.list_accounts,
                                            local_ledger_only=True,
                                            business_authorizer=lambda account, plugin_id, metadata: require_plugin_grant(
                                                account, plugin_id, resource_store, tool_store, metadata),
                                            source_readiness=lambda plugin: remote_ready(remote_proxy,plugin) if plugin in remote_ids else managed.host.can_invoke(plugin))
        from app.main import freeze_locale_context
        from app.conversation_locale import freeze_conversation_locale
        attach_native_to_app(app, managed, scoped_account, 
            freeze_locale_context=lambda account: freeze_conversation_locale(freeze_locale_context, account))
        if FIXED_PLATFORM_SOURCE:
            from app.service_providers.maintenance_authority import compose_installed_target
            compose_installed_target(app,project_root=ROOT,source_root=SOURCE_ROOT,
                identity_path=DB_PATH,account_lookup=account_context,managed=managed)
        elif _runtime_package.resolve()==(SOURCE_ROOT/'plugins/_runtime/src').resolve():
            from app.service_providers.maintenance_authority import compose_source_audit_target
            compose_source_audit_target(app,project_root=ROOT,identity_path=DB_PATH,
                account_lookup=account_context)

        # 决定账 #50：绑定 hosting facade 单例，主程序运行调用统一走 host.call
        from app.hosting import bind_host, call as hosting_call, principal_from
        bind_host(managed.host)
        # Root-owned R8 routes close workers before native assets/SDK teardown.
        from app.r8_http import compose_r8
        from app.auth import resolve_account
        compose_r8(app, managed, runtime_dir, get_current_account, account_context, resolve_account)
        from dsh_plugin_runtime.workspace_gateway import compose_workspace_gateway, create_workspace_authorizer
        workspace_authorize = current_plugin_authorizer(manifests, account_context, _host_services['plugin_access'])
        workspace_allowed = create_workspace_authorizer(managed.host, workspace_authorize,
            lambda account, plugin_id, metadata: require_plugin_grant(
                account, plugin_id, resource_store, tool_store, metadata))
        def workspace_web_search(account, turn, cancel):
            # Match ordinary chat's visible provider and budgets. Holds no login
            # token and never lets the workspace choose a target plugin/action.
            from app.main import _chat_assets, plugin_ready
            from app.web_search_session import WebSearchSession, select_web_plugin
            from dsh_plugin_runtime.host import HostError
            from dsh_plugin_runtime.native_process import NativeSDKError
            binding = select_web_plugin(_chat_assets(account), plugin_ready)
            principal = principal_from(account)
            def call(*args, **kwargs):
                live = account_context(account['account_id'])
                if (not live or live['tenant_id'] != account['tenant_id']
                        or select_web_plugin(_chat_assets(live), plugin_ready) != binding):
                    return {'ok':False,'error':'source_authority_changed',
                            'message':'网页工具授权或配置已经变化。'}
                try:
                    return hosting_call(*args, **kwargs)
                except NativeSDKError as error:
                    if error.code == 'native_timeout':
                        raise HostError('request_timeout') from None
                    if error.code in {'request_cancelled','native_cancelled'}:
                        raise HostError('request_cancelled') from None
                    raise
            return WebSearchSession(call, principal, account, f'workspace-web:{turn}', turn, cancel, binding=binding)
        def workspace_library(account, turn, cancel, *, surface):
            from app.main import _chat_assets, plugin_ready
            from app.services.conversation_execution import WorkspaceLibrarySession
            return WorkspaceLibrarySession(account, turn, cancel, surface=surface, account_lookup=account_context,
                get_chat_assets=_chat_assets, ready=plugin_ready, call=hosting_call, principal_from=principal_from)
        def workspace_client_action(account, conversation_ref, cancel, consumer_plugin):
            from app.main import _chat_assets, plugin_ready
            from app.services.workspace_client_action_session import WorkspaceClientActionSession
            return WorkspaceClientActionSession(account, conversation_ref, cancel,
                account_lookup=account_context, get_chat_assets=_chat_assets, ready=plugin_ready,
                call=hosting_call, principal_from=principal_from,
                consumer_handlers=lambda: (managed.host.get_manifest(consumer_plugin).metadata.get('hosting',{}).get('ui',{}).get('client_actions') or {}).get('consumes',[]))
        wechat = im_channels = workspace_archive = workspace_memory = None
        if _os.environ.get('DSH_WORKSPACE_BINDINGS'):
            from app import main as platform_app
            from app.explicit_cross_memory import WorkspaceMemoryLookup
            from app.service_providers.workspace_interaction_archive import WorkspaceInteractionArchive
            from app.service_providers.wechat_im import WechatIM
            from app.service_providers.im_channels import ImChannels
            from app.store import CredentialStore
            # Same encryption/store, separate file so system credential
            # enumeration cannot expose account-owned channel credentials.
            wechat = WechatIM(CredentialStore(Path(DB_PATH).with_name('wechat-im.sqlite3')), archive=interaction_archive)
            im_channels = ImChannels(CredentialStore(Path(DB_PATH).with_name('im-channels.sqlite3')), archive=interaction_archive)
            workspace_archive = WorkspaceInteractionArchive(interaction_archive, managed.host.get_manifest)
            workspace_memory = WorkspaceMemoryLookup(platform_app, managed.host.get_manifest)
        compose_workspace_gateway(app, resolve_account=resolve_account, authorize=workspace_allowed, environ=_os.environ,
                                  models=managed.host.services['models'],
                                  background_on_start=lambda: managed.host.services.get('background_tasks'),
                                  account_lookup=account_context, wechat=wechat, im_channels=im_channels,
                                  web_search_session=workspace_web_search, library_session=workspace_library,
                                  client_action_session=workspace_client_action,
                                  interaction_archive=workspace_archive, memory_lookup=workspace_memory)
        # 决定账 #54 集中模型 API：注入 DSH 模型桥地址，run_llm 优先走原生 ctx.llm.stream（继承产品主模型）
        from app.runtime import set_model_bridge,set_host_model_service,set_native_sdk_sessions
        from app.native_sdk_sessions import NativeSessionService
        set_model_bridge(managed.models.base_url, managed.models.api_key, apply_capacity=False)
        set_host_model_service(managed._model_service,managed.host.services['models'])
        set_native_sdk_sessions(NativeSessionService(managed.sdk,
            authorize=current_conversation_authorizer(conv_store, account_context),
            authorize_trial=current_trial_authorizer(account_context)))
        if remote_origins:
            from dsh_plugin_runtime.input_budget import declared_request_bytes
            app.add_middleware(RemoteHTTPMiddleware,proxy=remote_proxy,
                request_limits={key:declared_request_bytes(manifests[key].metadata) or 1048576 for key in remote_ids})
    except BaseException as startup_error:
        # run_managed_server owns normal teardown; this covers only earlier setup.
        try:
            managed.close()
        except BaseException as cleanup_error:
            raise startup_error from cleanup_error
        raise
    if args.command == 'check':
        try:
            managed.start(timeout_s=args.timeout)
            state = managed.status()
            print(json.dumps(state, ensure_ascii=False), flush=True)
            return 0 if state['phase']=='running' and all(
                not row.get('desired_enabled') or row.get('state')=='ACTIVE'
                for row in state['plugins'].values()) else 1
        finally:
            managed.close()
    from app.security_audit import platform_audit_source_paths
    from app.service_providers.fde_audit_sender import start_fde_audit_sender
    sender = start_fde_audit_sender(runtime_dir/'fde-audit-ack.sqlite3',
        lambda: platform_audit_source_paths(tenant_store.db_path))
    try:
        run_managed_server(app, managed, args.host, args.port)
    finally:
        if sender is not None:
            sender.close()
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
