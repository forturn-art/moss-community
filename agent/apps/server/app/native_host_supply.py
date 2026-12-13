"""Trusted platform factory for the public native host; no second authority.

CLI: dsh-native-host --factory app.native_host_supply:create_native_host
     --config <operator-owned explicit JSON> --check
Plugin directories, installation and data paths are trusted deployment inputs.
"""
from pathlib import Path


def approved_plugin_paths(root, runtime_dir):
    """Retain default approved sources; isolated contexts use their own data_dir."""
    return {}


# Only the root that installed the current account callback may remove it.
from weakref import WeakKeyDictionary
from threading import RLock
_ACCOUNT_BINDINGS = WeakKeyDictionary()
_ACCOUNT_BINDINGS_LOCK = RLock()


def bind_native_host_services(services, *, runtime_for, get_tool_store,
                              get_resource_store=None, get_display_store=None):
    """Complete both trusted roots before Runtime copies services; borrow stores.

    Returns (bind_accounts, release). The actual account writer is supplied only
    after it exists; neither this helper nor its cleanup imports main or owns a
    borrowed store connection.
    """
    if not callable(runtime_for) or not callable(get_tool_store):
        raise ValueError('native_host_services_supply_required')
    options = services.get('_deployment_options')
    if not isinstance(options, dict) or not options.get('db_path'):
        raise ValueError('native_host_services_supply_required')
    from . import auth, store
    from .navigation_catalog import create_front_asset_projection
    from .services.bootstrap_support import ensure_declared_workbench_tools
    from .service_providers.record import bind_account_created_records
    database = Path(options['db_path']).resolve()
    lease = object()
    bound = []
    closed = False

    def current_runtime():
        if closed:
            raise RuntimeError('native_host_services_closed')
        return runtime_for()

    def host_for():
        runtime = current_runtime()
        if runtime is None:
            raise RuntimeError('native_host_services_not_bound')
        return runtime.host

    def catalog_provider():
        runtime = current_runtime()
        return (runtime.host.manifests if runtime is not None
                and getattr(runtime, 'catalog_sha256', None) else None)

    def catalog_published(approved):
        current_runtime()
        ensure_declared_workbench_tools(get_tool_store(), approved)

    def file_share_dispatch(request, principal, *, legacy_facts=None):
        # Both the product entry and native factory install this before owner
        # activation. Each replacement owner binds this same root, never an old
        # FileShareService object or a callback chosen by manifest/request data.
        current_runtime()
        from .native_library_actions import actions_for
        return actions_for(host_for())._call_file_share(request, principal, legacy_facts=legacy_facts)

    options['_trusted_file_share_dispatch'] = file_share_dispatch
    supplied=options.setdefault('_trusted_background_supply',{})
    supplied.setdefault('account_resolver',auth.account_context)
    supplied.setdefault('host_loader',host_for)
    options['_trusted_catalog_provider'] = catalog_provider
    options['_catalog_published'] = catalog_published
    resources = get_resource_store or (lambda: host_for().services['plugin_config'].resources)
    display = get_display_store or (lambda: host_for().services['plugin_settings'].store)
    front_assets = create_front_asset_projection(get_tool_store,
        get_resource_store=resources, get_host=host_for, get_display_store=display)

    def trusted_front_assets(principal):
        current_runtime()
        account = auth.account_context(principal.account_id)
        if account is None or account.get('tenant_id') != principal.tenant_id:
            raise PermissionError('front_asset_identity_mismatch')
        return front_assets(account)

    services['_front_asset_catalog'] = trusted_front_assets

    def bind_accounts(tenant_store):
        if Path(tenant_store.db_path).resolve() != database:
            raise ValueError('native_account_store_authority_mismatch')
        with _ACCOUNT_BINDINGS_LOCK:
            current_runtime()
            bind_account_created_records(tenant_store, options, store.ToolStore.initialization_snapshot)
            _ACCOUNT_BINDINGS[tenant_store] = lease
            if tenant_store not in bound:
                bound.append(tenant_store)

    def release():
        nonlocal closed
        with _ACCOUNT_BINDINGS_LOCK:
            closed = True
            for tenant_store in bound:
                if _ACCOUNT_BINDINGS.get(tenant_store) is lease:
                    tenant_store.set_account_created_initializer(None)
                    del _ACCOUNT_BINDINGS[tenant_store]
            bound.clear()

    return bind_accounts, release


def create_native_host(config):
    required = {'project_root', 'data_dir', 'installation', 'plugins', 'db_path'}
    if (not isinstance(config, dict) or not required.issubset(config)
            or set(config)-required-{'manifest_catalog'}):
        raise ValueError('native_trusted_supply_required')
    paths = {}
    for key in required - {'plugins'}:
        value = config[key]
        if not isinstance(value, str) or not Path(value).is_absolute():
            raise ValueError('native_trusted_supply_required')
        paths[key] = Path(value).resolve()
    database = paths['db_path']
    if not database.is_file():
        raise ValueError('native_platform_authority_mismatch')
    from . import store
    if database != Path(store.DB_PATH).resolve():
        raise ValueError('native_platform_authority_mismatch')
    from . import auth
    if database != Path(auth._tenant_store.db_path).resolve():
        raise ValueError('native_platform_authority_mismatch')
    root = paths['project_root']
    from .platform_paths import workspace_root
    if root != workspace_root():
        raise ValueError('native_platform_authority_mismatch')
    approved = config['plugins']
    if not isinstance(approved, dict) or not approved:
        raise ValueError('native_trusted_supply_required')
    from dsh_plugin_runtime.host import read_manifest 
    directories={}
    for plugin_id,directory in approved.items():
        if not isinstance(plugin_id,str) or not isinstance(directory,str) or not Path(directory).is_absolute():
            raise ValueError('native_trusted_supply_required')
        directories[plugin_id]=Path(directory)
    if 'manifest_catalog' in config:
        fixed=config['manifest_catalog']
        if not isinstance(fixed,dict) or set(fixed)!={'path','sha256'}:
            raise ValueError('approved_manifest_catalog_invalid')
        from dsh_plugin_runtime.manifest_catalog import read_manifest_catalog
        manifests=read_manifest_catalog(fixed['path'],fixed['sha256'],directories.values())
        if set(manifests)!=set(directories) or any(manifests[key].plugin_dir!=directory.resolve() for key,directory in directories.items()):
            raise ValueError('approved_manifest_identity_required')
    else:
        manifests={}
        for plugin_id,directory in directories.items():
            manifest=read_manifest(directory/'plugin.json')
            if manifest.plugin_id!=plugin_id:raise ValueError('approved_manifest_identity_required')
            manifests[plugin_id]=manifest
    from dsh_plugin_runtime.native_host import NativeHost
    from dsh_plugin_runtime.native_runtime import NativeRuntime, NativeModelBridge
    from dsh_plugin_runtime.plugin_calls import PluginCallService
    from dsh_plugin_runtime.processes import ProcessSupervisor
    from dsh_plugin_runtime.product import build_source_protection_policy
    from .plugin_services import build_host_services
    from .model_capacity import bridge_startup_environment
    from .model_catalog import catalog_store
    from .client_access import current_plugin_authorizer, plugin_enabled
    enabled = lambda plugin_id: plugin_enabled(plugin_id, database)
    datasets = database.parent/'datasets'

    from .library_datasets import managed_file_writer
    file_store = store.FileStore(database)
    storage_control = store.StorageControlStore(database)
    write_file = managed_file_writer(file_store, storage_control, store.file_disk_path, datasets)

    box = {}
    host_for = lambda: box['runtime'].host
    resources = store.ResourceStore(database)  # Borrowed by the managed configuration adapter.
    services, credentials = build_host_services(db_path=database, plugin_enabled=enabled,
        files_root=database.parent/'files', datasets_root=datasets, write_file=write_file,
        approved_manifests=manifests, resource_store=resources,
        manifest_for=lambda plugin: host_for().get_manifest(plugin) if 'runtime' in box else manifests.get(plugin),
        background_supply={'account_resolver':auth.account_context,'host_loader':host_for,
            'resource_store':resources,'storage_control_store':storage_control})
    if 'manifest_catalog' in config:
        services['_manifest_catalog']=(config['manifest_catalog']['path'],config['manifest_catalog']['sha256'])
    services['plugin_enabled'] = enabled
    services['plugin_paths'] = approved_plugin_paths(root, paths['data_dir'])
    services['_plugin_data_roots'] = {
        plugin:values['data_root'] for plugin,values in services['plugin_paths'].items()
        if 'data_root' in values}
    from dsh_plugin_runtime.fixed_process_specs import load_process_resources
    services['process_resources']=load_process_resources(paths['data_dir'])
    tools = store.ToolStore(database)
    bind_accounts, release_services = bind_native_host_services(services,
        runtime_for=lambda: box.get('runtime'), get_tool_store=lambda: tools,
        get_resource_store=lambda: resources)
    services['plugin_calls'] = PluginCallService(host_for)

    processes = ProcessSupervisor()

    def model_environment():
        return {**bridge_startup_environment({}),
                'PLUGIN_MODEL_BRIDGE_INSTALLATION_ROOT': str(paths['installation'])}

    bridge = NativeModelBridge(root, processes, env_provider=model_environment)

    def model_factory(model):
        from .service_providers.model_runtime import managed_model_supply
        return managed_model_supply(model,catalog_store,principal_for=auth.account_context)

    from .native_library_actions import NativeLibraryActions, bind_actions
    library_actions = NativeLibraryActions(host_for=host_for, data_dir=paths['data_dir'],
        manifest=manifests.get('resource-library'),services=services,account_for=auth.account_context,
        target_id='resource-library')
    class PlatformNativeRuntime(NativeRuntime):
        def close(self):
            try:
                library_actions.close()
                return super().close()
            finally:
                release_services()
    try:
        bind_accounts(auth._tenant_store)
        runtime = PlatformNativeRuntime(root, paths['data_dir'], installation=paths['installation'],
            manifests=manifests, services=services, credentials=credentials,
            model_bridge=bridge, model_service_factory=model_factory, processes=processes,
            authorize=current_plugin_authorizer(manifests, auth.account_context, services['plugin_access'],
                business_asset_stores=lambda: (resources, tools)),
            source_policy=build_source_protection_policy(root),
            host_authorization_verifier=library_actions.verifier)
        box['runtime'] = runtime
        bind_actions(runtime.host, library_actions)
        return NativeHost(runtime, auth.get_current_account)
    except BaseException:
        try:
            bridge.close()
            processes.close()
        finally:
            release_services()
        raise


def create_platform_native_app(config):
    """Expose the same authenticated platform settings routes for this host."""
    from dsh_plugin_runtime.native_host import create_native_app
    from .api.plugin_settings import create_handlers
    spec = create_native_host(config)
    app = create_native_app(spec.runtime, spec.authenticate)
    handlers = create_handlers(get_plugin_settings_service=lambda: spec.runtime.host.services['plugin_settings'],
                               get_current_account=spec.authenticate)
    app.get('/api/v1/plugins/{plugin_id}/settings')(handlers['get_plugin_settings'])
    app.put('/api/v1/plugins/{plugin_id}/settings')(handlers['put_plugin_settings'])
    return app
