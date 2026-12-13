"""One trusted Cordis family for the existing background and backup resources."""
from dsh_plugin_runtime.public_services import  ServiceDescriptor
from ..backup_services import backup_host_services, BackupIdentity

CORDIS_OWNER = 'platform-background-backup'
DEPENDENCIES = ('platform.rules.task.v1',)
DESCRIPTORS = (
    ServiceDescriptor('backup.provider.v1','backup_registry','platform.backup','platform','backup'),
    ServiceDescriptor('platform.identity.v1','backup_identity','platform.identity','request'),
    ServiceDescriptor('platform.backup_crypto.v1','backup_cipher','platform.backup','platform','backup'),
    ServiceDescriptor('platform.record_backup.v1','record_backup','platform.record_backup','request'),
    ServiceDescriptor('platform.tasks.background.v1','background_tasks','platform.tasks','request'),
)

def create(options):
    # Late, trusted composition input: no manifest or RPC can select callbacks.
    from .background_tasks import BackgroundTasks
    from .backup import create as create_record_backup
    from .. import store, auth
    from ..business_access import require_resource_use
    from ..interaction_archive import archive_for
    from dsh_plugin_runtime.host import Principal
    deployment = options.get('_deployment_options', options)
    supplied = deployment.get('_trusted_background_supply', {})
    if not isinstance(supplied, dict):raise ValueError('background_supply_invalid')
    database = options.get('db_path')
    services = backup_host_services(database, options.get('plugin_enabled'),
        approved_manifests=options.get('approved_manifests'))
    account_for = supplied.get('account_resolver', auth.account_context)
    host_for = supplied.get('host_loader')
    if host_for is None:
        from ..hosting import get_host
        host_for = get_host
    owned=[];background=None;records=None
    try:
        resources = supplied.get('resource_store') or options.get('resource_store')
        if resources is None and database:
            resources = store.ResourceStore(database);owned.append(resources)
        storage = supplied.get('storage_control_store')
        if storage is None and database:
            storage = store.StorageControlStore(database);owned.append(storage)
        task_store = supplied.get('task_store')
        if task_store is None and database:
            task_store = store.TaskStore(database);owned.append(task_store)
        def resource_for(account, plugin_id, resource_id):
            if resources is None:raise ValueError('background_unavailable')
            host = host_for()
            require_resource_use(account, resource_id, resources, manifest_for=host.get_manifest)
            resource = resources.get(resource_id)
            if resource is None or resource.plugin != plugin_id:raise PermissionError('background_resource_unavailable')
            return {'resource_id': resource_id, 'plugin_id': plugin_id,
                'revision': str(resource.active_version_no),
                'config': host.services['plugin_config'](plugin_id,
                    Principal(account['tenant_id'], account['account_id'], frozenset(account['permissions'])))}
        background = BackgroundTasks(database, account_resolver=account_for, host_loader=host_for,
            resource_resolver=resource_for, task_store=task_store,
            archive=archive_for(str(database)) if database else None,
            quota_resolver=(lambda tenant: storage.get_config(tenant).get('run_records', {})) if storage is not None else None,
            rules=options['services']['task_rules'],owned_stores=owned)
        background.bind_backup_executor(services['backup_registry'])
        records = create_record_backup(options)['record_backup']
        # ServiceProvider closes in reverse insertion order: background rejects new
        # work first. Borrowed stores/resolvers are never included as owned exports.
        return {'record_backup': records, 'backup_identity': BackupIdentity(account_for),
            'backup_cipher': services['backup_cipher'], 'backup_registry': services['backup_registry'],
            'background_tasks': background}

    except BaseException as failure:
        errors=[]
        if background is not None:
            try:background.close()
            except BaseException as error:errors.append(error)
        else:
            for value in reversed(owned):
                try:
                    close=getattr(value,'close',None)
                    if callable(close):close()
                    elif hasattr(value,'_conn'):value._conn.close()
                except BaseException as error:errors.append(error)
        seen=set()
        for value in [records,*reversed(list(services.values()))]:
            if value is None or id(value) in seen:continue
            seen.add(id(value));close=getattr(value,'close',None)
            if callable(close):
                try:close()
                except BaseException as error:errors.append(error)
        if errors:raise errors[0] from failure
        raise
