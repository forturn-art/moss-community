"""Private catalog, datasets and managed assets through declared public contracts.

query supports list_files/list_folders/get_file/get_folder. invoke supports these
and create_folder/rename_folder/move_folder/delete_folder/
update_file(name only)/move_file/touch_file/set_favorite. Payload is {action,
Catalog method keyword arguments}; update_file takes a `changes` object. Trusted
Principal is supplied separately by Host. No caller path, identity or config is
accepted. Success is {ok: true, result}; failure is {ok: false, error,
status_code}. Asset transactions use {action:"asset",request:{action,...}}; query permits
status/read only. Trusted user confirmation remains mandatory at asset commit.
Source reads and typed dataset sharing use the same plugin-owned storage.
"""
from threading import RLock
from contextvars import ContextVar
import math
import hashlib
import json
import re
from dsh_plugin_runtime.host import require_principal
from .catalog import CatalogError, ResourceCatalog

_READ = {'list_files','find_files','list_folders','folder_count','get_file','get_folder'}
_FIELDS = {
    'list_files': {'filter','q','folder_id','include_intake'}, 'find_files': {'name','limit'}, 'list_folders': set(), 'folder_count': set(),
    'get_file': {'file_id'}, 'get_folder': {'folder_id'},
    'create_folder': {'name','parent_id'},
    'rename_folder': {'folder_id','name'}, 'move_folder': {'folder_id','parent_id'},
    'delete_folder': {'folder_id'},
    'update_file': {'file_id','changes'}, 'move_file': {'file_id','folder_id'},
    'touch_file': {'file_id'},
    'set_favorite': {'file_id','on'},
}
_REQUIRED = {
    'find_files': {'name'},
    'get_file': {'file_id'}, 'get_folder': {'folder_id'}, 'create_folder': {'name'},
    'rename_folder': {'folder_id','name'}, 'move_folder': {'folder_id','parent_id'},
    'delete_folder': {'folder_id'},
    'update_file': {'file_id','changes'}, 'move_file': {'file_id','folder_id'},
    'touch_file': {'file_id'}, 'set_favorite': {'file_id'},
}


class ResourceLibraryPlugin:
    supports_cancellation = True

    def __init__(self, context):
        self.context = context
        self._catalog = None
        self._datasets = None
        self._assets = None
        self._file_sharing = None
        self._sharing = None
        self._files = None
        self._sources = None
        self._file_access = None
        self._organize = None
        self._office = None
        self._uploads = None
        self._preprocessing = None
        self._closed = False
        self._lock = RLock()
        self._writer_cancel = ContextVar("resource_library_writer_cancel", default=None)
        from .native_authorization import RemoteNativeActions
        self._remote_actions = RemoteNativeActions(self)

    def _trusted_actions(self):
        facade = getattr(self.context, 'services', {}).get('trusted_actions')
        return facade if callable(getattr(facade, 'consume', None)) else self._remote_actions

    def start(self):
        with self._lock:
            if self._closed:
                raise RuntimeError('plugin_closed')
            if self._catalog is None:
                self._catalog = ResourceCatalog(self.context.data_dir / 'catalog.sqlite',
                                                dataset_index=self.context.data_dir / 'datasets/index.sqlite')
            services = getattr(self.context, 'services', {})
            required = ('storage_budget', 'directory')
            if self._datasets is None and (getattr(self.context, 'cleanup_receiver', False) is True
                    or all(services.get(key) is not None for key in required)):
                from .datasets import DatasetService
                from .dataset_scan import LibraryDatasetService
                from .files_store import FilesStore
                from .assets import LibraryAssetService
                from .source_files import FileSourceService
                files = FilesStore(self.context.data_dir / 'catalog.sqlite', self.context.data_dir / 'files')
                try:
                    sources = FileSourceService(self.context.data_dir / 'catalog.sqlite', self.context.data_dir / 'files')
                    core = DatasetService(
                        self.context.data_dir / 'catalog.sqlite',
                        self.context.data_dir / 'datasets', sources,
                        storage_budget=services.get('storage_budget'), directory=services.get('directory'),folder_validator=files.get_folder)
                    assets = LibraryAssetService(core, files, self.context.data_dir / 'files',
                                                 storage_budget=services.get('storage_budget'))
                    assets._prepare_root()
                    core.write_file = lambda name, data, principal, folder_id=None: assets.write_generated_file(
                        name, data, principal, folder_id=folder_id,cancel_event=self._writer_cancel.get())
                    core.export_writer = lambda name, data, principal, folder_id=None, idempotency_key=None: assets.write_generated_file(
                        name, data, principal, folder_id=folder_id,idempotency_key=idempotency_key,
                        cancel_event=self._writer_cancel.get())
                    core.export_stream_writer = assets.write_generated_file
                    core.export_file_status = assets.describe_managed_file
                    self._datasets = LibraryDatasetService(core)
                    self._files = files
                    self._assets = assets
                    self._sources = sources
                    from .file_access import FileAccessService
                    self._file_access = FileAccessService(files, assets)
                    from .uploads import UploadService
                    self._uploads = UploadService(files,assets,services.get('storage_budget'),
                                                  file_access=self._file_access)
                    from .office import OfficeService
                    self._office=OfficeService(self._uploads)
                    from .preprocessing import PreprocessingService
                    settings = services.get('plugin_settings')
                    self._preprocessing=PreprocessingService(self._uploads,sources,files,settings=settings,settings_required=True)
                    from .file_sharing import FileSharingService
                    self._file_sharing=FileSharingService(files,assets,services.get('directory'),
                        self._file_access,self._uploads,independent=True)
                    from .organize import OrganizeService
                    self._organize = OrganizeService(self._catalog, services.get('models'),
                        validate_file=lambda ref,p,**kw: self._file_access.invoke(
                            {'action':'describe','file_ref':ref},p,**kw))
                    from .sharing import DatasetSharingService
                    def granted_source(grant, ref, sha, version, recipient):
                        # Ownership comes from the persisted grant, never a caller-supplied Principal.
                        result = sources.validate_granted_source(
                            ref, sha, grant['tenant'], grant['owner'], recipient)
                        if result.get('version') != version:
                            raise ValueError('source_changed')
                        return result
                    self._sharing = DatasetSharingService(core,self._catalog,
                                                          validate_granted_source=granted_source)
                except BaseException:
                    files.close()
                    raise

    def stop(self):
        with self._lock:
            self._assets = None
            self._file_sharing = None
            self._sharing = None
            if self._preprocessing is not None:
                self._preprocessing.close()
                self._preprocessing=None
            if self._sources is not None:
                self._sources.close()
            self._sources = None
            self._file_access = None
            self._organize = None
            self._office = None
            self._uploads = None
            self._datasets = None
            if self._files is not None:
                self._files.close()
                self._files = None
            if self._catalog is not None:
                self._catalog.close()
                self._catalog = None

    def close(self):
        with self._lock:
            self.stop()
            self._closed = True

    def health(self):
        return {'state': 'ready' if self._catalog is not None and not self._closed else 'stopped'}


    def verify_deleted(self, resource_id):
        """Fixed-provider deletion verifier for a platform-bound maintenance handle."""
        with self._lock:
            if self._closed or self._datasets is None:
                return False
            if self._datasets._datasets.verify_deleted(resource_id):
                return True
            if self._datasets._scan.verify_deleted(resource_id):
                return True
            if self._uploads is not None and self._uploads.verify_deleted(resource_id):return True
            return self._assets is not None and self._assets.verify_deleted(resource_id)

    def _visible_file(self,principal,row):
        # Directory metadata must obey the same durable publish/delete barrier
        # as byte reads. Expired and trashed material is not an AI discovery hit.
        if self._files is None:raise CatalogError(503,'service_not_ready')
        try:
            if self._files.is_access_barred(principal,row['id']):return None
            if row.get('owner_account_id')!=principal.account_id:
                status=self._file_sharing.resolve_reference(row['id'],principal)
                if status is None:return None
                status={k:v for k,v in status.items() if not k.startswith('_')}
            else:status=self._files.file_status(principal,row['id'])
        except CatalogError as exc:
            if exc.status_code==404:return None
            raise
        except ValueError:return None
        if not status or status.get('lifecycle') in ('expired','trashed'):return None
        if row.get('source')=='public_service:library_assets' and status.get('lifecycle')!='saved':return None
        return {**row,**status}

    def maintenance(self, *, capability, maintenance, limit=100):
        """Platform-only lifecycle dispatch; never an ordinary invoke action."""
        with self._lock:
            if self._closed or self._datasets is None:
                raise RuntimeError('plugin_not_running')
            if type(limit) is not int or not 1 <= limit <= 1000:
                raise ValueError('invalid_cleanup_limit')
            facade = self._trusted_actions()
            if facade is None:
                raise PermissionError('trusted_action_rejected')
            facade.consume(capability, 'maintenance', {'limit':limit}, None, self)
            return self.maintain_owned_storage(maintenance=maintenance,limit=limit)

    def cleanup_uncommitted_asset(self, *, tenant, owner, asset_ref, maintenance, expected_begin_key=None):
        """Fixed root receiver primitive, never registered as a public action."""
        from dsh_plugin_runtime.governance_usage import active_plugin
        if active_plugin.get() is not None:
            raise PermissionError('maintenance_platform_only')
        with self._lock:
            if self._closed or self._assets is None:raise RuntimeError('plugin_not_running')
            return self._assets.cleanup_uncommitted(tenant=tenant,owner=owner,
                asset_ref=asset_ref,maintenance=maintenance,expected_begin_key=expected_begin_key)

    def maintain_owned_storage(self,*,maintenance,limit=100):
        """Same-package lifecycle primitive for a fixed platform maintenance receiver.

        Not a query/invoke action or SDK service. The active receiver requires its
        opaque ticket above; the stopped receiver is constructed only by the fixed
        platform dispatcher and is never registered as a running business instance.
        """
        with self._lock:
            if self._closed or self._datasets is None:raise RuntimeError('plugin_not_running')
            if type(limit) is not int or not 1<=limit<=1000:raise ValueError('invalid_cleanup_limit')
            result=self._datasets._datasets.cleanup_expired(maintenance=maintenance,limit=limit)
            self._datasets._scan.maintain(maintenance=maintenance)
            for service in (self._uploads,self._assets):
                if service is None:continue
                extra=service.cleanup_expired(maintenance=maintenance,limit=limit)
                if isinstance(extra,dict):
                    for key,value in extra.items():
                        if key not in ('expired','released','errors'):continue
                        count=value if type(value) is int else len(value) if isinstance(value,list) else 0
                        if count:result[key]=result.get(key,0)+count
            return result

    def _cleanup_request(self, request, expected):
        from dsh_plugin_runtime.process_cleanup import require_cleanup_receiver
        if type(request) is not expected:
            raise PermissionError('cleanup_request_rejected')
        require_cleanup_receiver(self.context, request)
        from .cleanup_receiver import CleanupReceiver
        receiver = getattr(self, '_cleanup_receiver', None)
        if receiver is None:
            receiver = self._cleanup_receiver = CleanupReceiver(self)
        return receiver

    def cleanup_prepare(self, request):
        from dsh_plugin_runtime.process_cleanup import CleanupPrepareRequest
        with self._lock:
            return self._cleanup_request(request, CleanupPrepareRequest).prepare(request.to_payload())

    def cleanup_verify(self, request):
        from dsh_plugin_runtime.process_cleanup import CleanupVerifyRequest
        with self._lock:
            return self._cleanup_request(request, CleanupVerifyRequest).verify(request.to_payload())

    def cleanup_finalize(self, request):
        from dsh_plugin_runtime.process_cleanup import CleanupFinalizeRequest
        with self._lock:
            return self._cleanup_request(request, CleanupFinalizeRequest).finalize(request.to_payload())

    def call(self, operation, payload, principal, config=None, *, cancel_event=None, host_authorization=None):
        if isinstance(payload, dict) and 'operation' in payload:
            if payload.get('operation') != 'library' or host_authorization is None or config:
                return {'ok':False,'error':'explicit_user_action_required','status_code':403}
            from .native_authorization import is_call_authorization
            if not is_call_authorization(host_authorization):
                raise PermissionError('host_capability_unavailable')
            host_authorization.require(operation,payload,principal,config)
            payload = {key:value for key,value in payload.items() if key != 'operation'}
            config = {'_trusted_action':host_authorization}
        return self._call(operation,payload,principal,config,cancel_event=cancel_event)

    def _call(self, operation, payload, principal, config=None, *, cancel_event=None):
        manifest = getattr(self.context, 'manifest', None)
        principal = require_principal(principal, getattr(manifest,'required_permissions',()))
        with self._lock:
            if self._catalog is None or self._closed:
                raise RuntimeError('plugin_not_running')
            if operation not in ('query','invoke'):
                return {'ok':False,'error':'invalid_operation','status_code':400}
            if not isinstance(payload,dict):
                return {'ok':False,'error':'invalid_payload','status_code':400}
            action = payload.get('action')
            if self._files is None and (not isinstance(action, str) or action not in {
                    'list_files', 'find_files', 'list_folders', 'folder_count', 'get_folder',
                    'create_folder', 'rename_folder', 'move_folder', 'delete_folder'}):
                return {'ok':False,'error':'service_not_ready','status_code':503}
            if action == 'preprocess_settings':
                if not {'platform:admin', 'tenant:admin'} & set(principal.permissions):
                    return {'ok':False,'error':'forbidden','status_code':403}
                expected = {'action'} if operation == 'query' else {'action','part_rows','expected_revision'}
                if set(payload) != expected or config:
                    return {'ok':False,'error':'invalid_arguments','status_code':400}
                settings = getattr(self.context, 'services', {}).get('plugin_settings')
                if settings is None:
                    return {'ok':False,'error':'service_not_ready','status_code':503}
                if operation == 'invoke':
                    value = payload['part_rows']; revision = payload['expected_revision']
                    if type(value) is not int or not 1000 <= value <= 5000 or type(revision) is not int or revision < 0:
                        return {'ok':False,'error':'invalid_preprocess_part_rows','status_code':400}
                    result = settings.update_for_tenant('resource-library', principal.tenant_id,
                        {'preprocess_part_rows':value}, revision)
                    if result.get('ok') is not True:
                        return {'ok':False,'error':result.get('error','configuration_save_failed'),'status_code':result.get('status',409)}
                return {'ok':True,'result':settings.get_state('resource-library', principal.tenant_id)}
            if action in ('set_folder_shared','set_file_shared'):
                ident_key='folder_id' if action=='set_folder_shared' else 'file_id'
                trusted_action='folder.share' if action=='set_folder_shared' else 'file.share'
                if (operation!='invoke' or set(payload)!={'action',ident_key,'shared'}
                        or not isinstance(payload.get(ident_key),str)
                        or not 1<=len(payload[ident_key])<=100
                        or type(payload.get('shared')) is not bool):
                    return {'ok':False,'error':'invalid_arguments','status_code':400}
                facade=self._trusted_actions()
                if facade is None or not isinstance(config,dict) or set(config)!={'_trusted_action'}:
                    return {'ok':False,'error':'explicit_user_action_required','status_code':403}
                try:
                    facade.consume(config['_trusted_action'],trusted_action,payload,principal,self)
                    directory=getattr(self.context,'services',{}).get('directory')
                    if directory is None:raise CatalogError(503,'service_not_ready')
                    account=directory.validate_user(principal.account_id,principal)
                    if not isinstance(account,dict) or account.get('active') is not True:raise CatalogError(404,'resource_not_found')
                    result=getattr(self._catalog,action)(principal,payload[ident_key],payload['shared'])
                    return {'ok':True,'result':result}
                except PermissionError:return {'ok':False,'error':'explicit_user_action_required','status_code':403}
                except (ValueError,CatalogError) as exc:
                    return {'ok':False,'error':str(exc),'status_code':getattr(exc,'status_code',400)}
            if action == 'file_status':
                if (operation!='query' or set(payload)!={'action','file_ref'} or config
                        or not isinstance(payload.get('file_ref'),str)
                        or not 1<=len(payload['file_ref'])<=128):
                    return {'ok':False,'error':'invalid_arguments','status_code':400}
                if self._files is None:
                    return {'ok':False,'error':'service_not_ready','status_code':503}
                try:
                    shared=self._file_sharing.resolve_reference(payload['file_ref'],principal)
                    if shared is not None:
                        return {'ok':True,'result':{**{k:v for k,v in shared.items() if not k.startswith('_')},'versions':[], 'can_write':False}}
                    result=self._files.file_status(principal,payload['file_ref'])
                    if not result:raise ValueError('file_not_found')
                    if self._files.is_access_barred(principal,payload['file_ref']):
                        raise ValueError('file_not_found')
                    versions=self._files.file_versions(principal,payload['file_ref'])
                    return {'ok':True,'result':{**result,'versions':[
                        {k:v[k] for k in ('id','name','lifecycle','version')} for v in versions],
                        'can_write':True}}
                except (ValueError,CatalogError) as exc:
                    return {'ok':False,'error':getattr(exc,'code',str(exc)),'status_code':404}
            if action == 'office':
                request=payload.get('request')
                if set(payload)-{'action','request','deadline'} or type(request) is not dict:
                    return {'ok':False,'error':'invalid_office_request','status_code':400}
                method=request.get('action');read=method in ('describe','describe_file','versions','status')
                if operation!=('query' if read else 'invoke'):
                    return {'ok':False,'error':'invalid_operation','status_code':400}
                deadline=payload.get('deadline')
                if deadline is not None and (type(deadline) not in (int,float) or not math.isfinite(deadline)):
                    return {'ok':False,'error':'invalid_deadline','status_code':400}
                if self._office is None:return {'ok':False,'error':'service_not_ready','status_code':503}
                if not read:
                    facade=self._trusted_actions()
                    if facade is None or not isinstance(config,dict) or set(config)!={'_trusted_action'}:
                        return {'ok':False,'error':'explicit_user_action_required','status_code':403}
                    try:facade.consume(config['_trusted_action'],'office.'+str(method),payload,principal,self)
                    except PermissionError:return {'ok':False,'error':'explicit_user_action_required','status_code':403}
                elif config:return {'ok':False,'error':'invalid_arguments','status_code':400}
                try:
                    return {'ok':True,'result':self._office.invoke(request,principal,
                        cancel_event=cancel_event,deadline=deadline)}
                except (ValueError,CatalogError,TypeError) as exc:
                    code=getattr(exc,'code',str(exc))
                    return {'ok':False,'error':code,'status_code':404 if code in ('file_not_found','office_operation_not_found') else 409}
            if action == 'preprocess':
                request=payload.get('request')
                if set(payload)-{'action','request','deadline'} or not isinstance(request,dict):
                    return {'ok':False,'error':'invalid_arguments','status_code':400}
                method=request.get('action');read=method in ('status','parts','list')
                if method not in ('create','attach','advance','pause','hide','status','parts','list') or operation!=('query' if read else 'invoke'):
                    return {'ok':False,'error':'invalid_operation','status_code':400}
                if self._preprocessing is None:return {'ok':False,'error':'service_not_ready','status_code':503}
                if not read:
                    facade=self._trusted_actions()
                    if facade is None or not isinstance(config,dict) or set(config)!={'_trusted_action'}:
                        return {'ok':False,'error':'explicit_user_action_required','status_code':403}
                    try:facade.consume(config['_trusted_action'],'preprocess.'+method,payload,principal,self)
                    except PermissionError:return {'ok':False,'error':'explicit_user_action_required','status_code':403}
                elif config:return {'ok':False,'error':'invalid_arguments','status_code':400}
                deadline=payload.get('deadline')
                if deadline is not None and (type(deadline) not in (int,float) or not math.isfinite(deadline)):
                    return {'ok':False,'error':'invalid_deadline','status_code':400}
                try:return {'ok':True,'result':self._preprocessing.invoke(request,principal,cancel_event=cancel_event,deadline=deadline)}
                except (ValueError,CatalogError,OSError) as exc:
                    code=getattr(exc,'code',str(exc))
                    return {'ok':False,'error':code,'status_code':404 if code in ('preprocess_not_found','source_not_found') else 409}
            if action == 'upload':
                request=payload.get('request')
                if set(payload)-{'action','request','deadline'} or not isinstance(request,dict):
                    return {'ok':False,'error':'invalid_arguments','status_code':400}
                method=request.get('action')
                if method not in ('begin','append','seal','publish','status','cancel','save','restore'):
                    return {'ok':False,'error':'invalid_upload_action','status_code':400}
                if operation != ('query' if method=='status' else 'invoke'):
                    return {'ok':False,'error':'invalid_operation','status_code':400}
                deadline=payload.get('deadline')
                if deadline is not None and (type(deadline) not in (int,float) or not math.isfinite(deadline)):
                    return {'ok':False,'error':'invalid_deadline','status_code':400}
                if self._uploads is None:
                    return {'ok':False,'error':'service_not_ready','status_code':503}
                if method!='status':
                    facade=self._trusted_actions()
                    if facade is None or not isinstance(config,dict) or set(config)!={'_trusted_action'}:
                        return {'ok':False,'error':'explicit_user_action_required','status_code':403}
                    try:facade.consume(config['_trusted_action'],'upload.'+method,payload,principal,self)
                    except PermissionError:
                        return {'ok':False,'error':'explicit_user_action_required','status_code':403}
                elif config:return {'ok':False,'error':'invalid_arguments','status_code':400}
                try:
                    return {'ok':True,'result':self._uploads.invoke(request,principal,
                        cancel_event=cancel_event,deadline=deadline)}
                except (ValueError,CatalogError) as exc:
                    code=getattr(exc,'code',str(exc))
                    return {'ok':False,'error':code,'status_code':404 if code in ('upload_not_found','file_not_found') else 409}
            if action == 'recommend':
                if (operation != 'query' or set(payload)-{'action','folder_id','deadline'} or config):
                    return {'ok':False,'error':'invalid_arguments','status_code':400}
                if self._organize is None:
                    return {'ok':False,'error':'service_not_ready','status_code':503}
                try:
                    result=self._organize.recommend(payload.get('folder_id'),principal,
                        cancel_event=cancel_event,deadline=payload.get('deadline'))
                    return {'ok':True,'result':result}
                except (ValueError,CatalogError) as exc:
                    code=getattr(exc,'code',str(exc))
                    status=404 if code in ('file_not_found','folder_not_found') else 503 if code in ('configuration_required','service_not_ready') else 409
                    return {'ok':False,'error':code,'status_code':status}
            if action == 'file':
                if (operation != 'query' or set(payload) - {'action','request','deadline'}
                        or not isinstance(payload.get('request'),dict) or config):
                    return {'ok':False,'error':'invalid_arguments','status_code':400}
                deadline=payload.get('deadline')
                if deadline is not None and (type(deadline) not in (int,float) or not math.isfinite(deadline)):
                    return {'ok':False,'error':'invalid_deadline','status_code':400}
                if self._file_access is None:
                    return {'ok':False,'error':'service_not_ready','status_code':503}
                try:
                    result=self._file_access.invoke(payload['request'],principal,
                                                    cancel_event=cancel_event,deadline=deadline)
                    return {'ok':True,'result':result}
                except (ValueError,CatalogError) as exc:
                    code=getattr(exc,'code',str(exc))
                    return {'ok':False,'error':code,'status_code':404 if code in ('file_not_found','asset_not_found') else 400}
            if action == 'file_mutation':
                request=payload.get('request')
                if (operation != 'invoke' or set(payload)-{'action','request','deadline'}
                        or not isinstance(request,dict)):
                    return {'ok':False,'error':'invalid_arguments','status_code':400}
                method=request.get('action')
                fields={'action','file_ref','expected_version','idempotency_key'}
                if method=='rename':fields|={'name','expected_name'}
                if method not in ('rename','delete') or set(request)!=fields:
                    return {'ok':False,'error':'invalid_file_mutation','status_code':400}
                deadline=payload.get('deadline')
                if deadline is not None and (type(deadline) not in (int,float) or not math.isfinite(deadline)):
                    return {'ok':False,'error':'invalid_deadline','status_code':400}
                if self._file_access is None:
                    return {'ok':False,'error':'service_not_ready','status_code':503}
                facade=self._trusted_actions()
                if facade is None or not isinstance(config,dict) or set(config)!={'_trusted_action'}:
                    return {'ok':False,'error':'explicit_user_action_required','status_code':403}
                try:
                    facade.consume(config['_trusted_action'],'file.'+method,payload,principal,self)
                except PermissionError:
                    return {'ok':False,'error':'explicit_user_action_required','status_code':403}
                try:
                    options={'expected_version':request['expected_version'],
                             'idempotency_key':request['idempotency_key'],
                             'cancel_event':cancel_event,'deadline':deadline}
                    if method=='rename':
                        result=self._file_access.rename_file(request['file_ref'],request['name'],principal,
                                                           expected_name=request['expected_name'],**options)
                    elif self._uploads is not None and self._uploads.owns_file(request['file_ref'],principal):
                        result=self._uploads.delete(principal,file_ref=request['file_ref'],**options)
                    else:
                        result=self._assets.delete_committed_file(request['file_ref'],principal,**options)
                    return {'ok':True,'result':result}
                except PermissionError as exc:
                    return {'ok':False,'error':str(exc),'status_code':403}
                except (ValueError,CatalogError) as exc:
                    code=getattr(exc,'code',str(exc))
                    return {'ok':False,'error':code,'status_code':404 if code in ('file_not_found','asset_not_found') else 409}
            if action == 'source':
                if (operation != 'query' or set(payload) - {'action','request','deadline'}
                        or not isinstance(payload.get('request'),dict) or config):
                    return {'ok':False,'error':'invalid_arguments','status_code':400}
                deadline=payload.get('deadline')
                if deadline is not None and (type(deadline) not in (int,float) or not math.isfinite(deadline)):
                    return {'ok':False,'error':'invalid_deadline','status_code':400}
                if self._sources is None:
                    return {'ok':False,'error':'service_not_ready','status_code':503}
                try:
                    return {'ok':True,'result':self._sources.invoke(payload['request'],principal,
                                                                 cancel_event=cancel_event,deadline=deadline)}
                except ValueError as exc:
                    return {'ok':False,'error':str(exc),'status_code':400}
            if action == 'dataset_delete':
                if operation != 'invoke' or set(payload) != {'action','dataset_ref','expected_digest'}:
                    return {'ok':False,'error':'invalid_arguments','status_code':400}
                facade = self._trusted_actions()
                if self._datasets is None or facade is None or not isinstance(config,dict) or set(config)!={'_trusted_action'}:
                    return {'ok':False,'error':'explicit_user_action_required','status_code':403}
                try:
                    facade.consume(config['_trusted_action'],'dataset.delete',payload,principal,self)
                    return {'ok':True,'result':self._datasets.delete(payload['dataset_ref'],payload['expected_digest'],principal)}
                except PermissionError:
                    return {'ok':False,'error':'explicit_user_action_required','status_code':403}
                except ValueError as exc:
                    return {'ok':False,'error':str(exc),'status_code':400}
            if action == 'dataset_confirm_set':
                if operation!='invoke' or set(payload)!={'action','results','result_set_digest'}:
                    return {'ok':False,'error':'invalid_result_set','status_code':400}
                facade=self._trusted_actions()
                if self._datasets is None or facade is None or not isinstance(config,dict) or set(config)!={'_trusted_action'}:
                    return {'ok':False,'error':'user_confirmation_required','status_code':403}
                try:facade.consume(config['_trusted_action'],'dataset.confirm_set',payload,principal,self)
                except PermissionError:return {'ok':False,'error':'user_confirmation_required','status_code':403}
                fixed=payload['results']
                if not isinstance(fixed,list) or not 1<=len(fixed)<=256 or any(not isinstance(r,dict) or set(r)!={'transaction_ref','digest'} or not isinstance(r['transaction_ref'],str) or not re.fullmatch('[0-9a-f]{32}',r['transaction_ref']) or not isinstance(r['digest'],str) or not re.fullmatch('[0-9a-f]{64}',r['digest']) for r in fixed) or len({r['transaction_ref'] for r in fixed})!=len(fixed):
                    return {'ok':False,'error':'invalid_result_set','status_code':400}
                digest=hashlib.sha256(json.dumps(fixed,ensure_ascii=False,sort_keys=True,separators=(',',':')).encode()).hexdigest()
                if payload['result_set_digest']!=digest:return {'ok':False,'error':'confirmation_changed','status_code':409}
                try:
                    statuses=[]
                    for row in fixed:
                        actual=self._datasets.invoke({'action':'status','transaction_ref':row['transaction_ref']},principal)
                        if actual.get('digest')!=row['digest'] or actual.get('state') not in ('prepared','committed'):raise ValueError('confirmation_changed')
                        statuses.append(actual)
                    receipts=[]
                    for row,actual in zip(fixed,statuses):
                        if actual['state']=='committed':receipts.append({**row,'state':'committed','dataset_ref':actual.get('dataset_ref')})
                        else:receipts.append({**self._datasets._datasets.confirm(row['transaction_ref'],row['digest'],principal),'state':'prepared'})
                    return {'ok':True,'result':{'result_set_digest':digest,'results':receipts}}
                except ValueError as exc:return {'ok':False,'error':str(exc),'status_code':409}
            if action == 'dataset_confirm':
                if (operation != 'invoke' or set(payload) != {'action', 'transaction_ref', 'expected_digest'}
                        or any(not isinstance(payload[k], str) or not payload[k] for k in ('transaction_ref', 'expected_digest'))):
                    return {'ok':False,'error':'invalid_arguments','status_code':400}
                if self._datasets is None:
                    return {'ok':False,'error':'service_not_ready','status_code':503}
                facade = self._trusted_actions()
                if facade is None or not isinstance(config, dict) or set(config) != {'_trusted_action'}:
                    return {'ok':False,'error':'user_confirmation_required','status_code':403}
                try:
                    facade.consume(config['_trusted_action'], 'dataset.confirm', payload, principal, self)
                except PermissionError:
                    return {'ok':False,'error':'user_confirmation_required','status_code':403}
                try:
                    return {'ok':True,'result':self._datasets._datasets.confirm(
                        payload['transaction_ref'], payload['expected_digest'], principal)}
                except ValueError as exc:
                    return {'ok':False,'error':str(exc),'status_code':400}
            if action == 'legacy_file_share':
                if operation!='invoke' or set(payload) not in ({'action','request'},{'action','request','legacy_plan'}) or not isinstance(payload['request'],dict):
                    return {'ok':False,'error':'invalid_arguments','status_code':400}
                facade=self._trusted_actions()
                if facade is None or not isinstance(config,dict) or set(config)!={'_trusted_action'}:
                    return {'ok':False,'error':'explicit_user_action_required','status_code':403}
                try:
                    method=payload['request'].get('action')
                    if method not in ('share','copy','revoke'):raise ValueError('invalid_file_share_action')
                    facade.consume(config['_trusted_action'],'legacy.file.'+method,payload,principal,self)
                    if 'legacy_plan' in payload:
                        plan=payload['legacy_plan']
                        if type(plan) is not dict or set(plan)!={'schema_version','facts'} or type(plan['schema_version']) is not int or plan['schema_version']!=1 or type(plan['facts']) is not dict:
                            raise ValueError('invalid_legacy_file_plan')
                        result=self._file_sharing.legacy_decision(payload['request'],plan['facts'],principal)
                    else:result=self._file_sharing.legacy_request(payload['request'],principal,cancel_event=cancel_event)
                    return {'ok':True,'result':result}
                except PermissionError:return {'ok':False,'error':'explicit_user_action_required','status_code':403}
                except (ValueError,CatalogError) as exc:
                    return {'ok':False,'error':getattr(exc,'code',str(exc)),'status_code':getattr(exc,'status_code',403)}
            if action == 'sharing_list':
                if (operation!='query' or config or set(payload)!={'action','direction','offset'}
                        or payload['direction'] not in ('inbox','outbox')
                        or type(payload['offset']) is not int or not 0<=payload['offset']<=10000):
                    return {'ok':False,'error':'invalid_arguments','status_code':400}
                try:
                    return {'ok':True,'result':self._file_sharing.list_explicit(
                        principal,payload['direction'],payload['offset'])}
                except ValueError as exc:
                    return {'ok':False,'error':str(exc),'status_code':404}
            if action == 'sharing':
                if set(payload) != {'action','request'} or not isinstance(payload['request'],dict):
                    return {'ok':False,'error':'invalid_arguments','status_code':400}
                request=payload['request'];kind=request.get('action');resource=request.get('resource')
                if (not isinstance(resource,dict) or set(resource)!={'kind','provider','id','version'}
                        or resource.get('provider')!='resource-library'):
                    return {'ok':False,'error':'invalid_resource_reference','status_code':400}
                fields={'share':{'action','resource','recipient_id','idempotency_key'},
                        'describe':{'action','resource'},
                        'validate_grant':{'action','resource','recipient_id'},
                        'accept_copy':{'action','resource','folder_id','idempotency_key'},
                        'revoke':{'action','resource'}}
                if kind not in fields or set(request)!=fields[kind] or operation!=('query' if kind in ('describe','validate_grant') else 'invoke'):
                    return {'ok':False,'error':'invalid_arguments','status_code':400}
                if self._sharing is None:
                    return {'ok':False,'error':'service_not_ready','status_code':503}
                if kind in ('share','accept_copy','revoke'):
                    facade=self._trusted_actions()
                    if facade is None or not isinstance(config,dict) or set(config)!={'_trusted_action'}:
                        return {'ok':False,'error':'explicit_user_action_required','status_code':403}
                    try:facade.consume(config['_trusted_action'],'resource.'+kind,payload,principal,self)
                    except PermissionError:return {'ok':False,'error':'explicit_user_action_required','status_code':403}
                elif config:
                    return {'ok':False,'error':'invalid_payload','status_code':400}
                try:
                    if resource['kind'] in ('library_file','library_file_grant'):
                        service=self._file_sharing
                        if service is None:raise ValueError('service_not_ready')
                        if kind=='share' and resource['kind']=='library_file':
                            result=service.share(resource['id'],request['recipient_id'],resource['version'],principal,
                                                 idempotency_key=request['idempotency_key'])
                        elif resource['kind']!='library_file_grant':raise ValueError('invalid_resource_reference')
                        elif kind=='describe':
                            result=service.describe(resource['id'],principal)
                            if result['resource']['version']!=resource['version']:raise ValueError('file_version_changed')
                        elif kind=='validate_grant':
                            result=service.validate_grant(resource['id'],request['recipient_id'],principal,resource['version'])
                        elif kind=='accept_copy':
                            result=service.receive(resource['id'],principal,expected_resource_version=resource['version'],
                                folder_id=request['folder_id'],idempotency_key=request['idempotency_key'],cancel_event=cancel_event)
                        elif kind=='revoke':result=service.revoke(resource['id'],principal)
                        else:raise ValueError('invalid_resource_reference')
                        return {'ok':True,'result':result}
                    if kind=='share':
                        if resource['kind']!='library_dataset':raise ValueError('invalid_resource_reference')
                        result=self._sharing.share(resource['id'],request['recipient_id'],resource['version'],principal,idempotency_key=request['idempotency_key'])
                    elif resource['kind']!='library_dataset_grant':raise ValueError('invalid_resource_reference')
                    elif kind=='describe':result=self._sharing.describe_resource(resource,principal)
                    elif kind=='validate_grant':result=self._sharing.validate_grant(resource['id'],request['recipient_id'],principal,resource['version'])
                    elif kind=='accept_copy':result=self._sharing.accept_copy(resource['id'],resource['version'],request['folder_id'],request['idempotency_key'],principal,cancel_event=cancel_event)
                    else:result=self._sharing.revoke(resource['id'],principal)
                    return {'ok':True,'result':result}
                except (ValueError,CatalogError) as exc:
                    return {'ok':False,'error':str(exc),'status_code':400}
            if config:
                return {'ok':False,'error':'invalid_payload','status_code':400}
            if action in ('usage', 'policy'):
                if operation != 'query' or set(payload) != {'action'}:
                    return {'ok':False,'error':'invalid_arguments','status_code':400}
                budget = getattr(self.context, 'services', {}).get('storage_budget')
                if budget is None:
                    return {'ok':False,'error':'service_not_ready','status_code':503}
                try:
                    result=budget.request({'action':action},principal)
                    if not isinstance(result,dict) or result.get('ok') is not True:
                        return {'ok':False,'error':result.get('error','storage_budget_unavailable') if isinstance(result,dict) else 'storage_budget_unavailable','status_code':503}
                    return {'ok':True,'result':result}
                except ValueError as exc:
                    return {'ok':False,'error':str(exc),'status_code':400}
            if action in ('dataset_viewers','dataset_view','dataset_shared'):
                fields = {'dataset_viewers':{'action','dataset_ref','recipient_ids','expected_version'},
                          'dataset_view':{'action','dataset_ref','limit','max_bytes'},
                          'dataset_shared':{'action'}}[action]
                required = {'dataset_viewers':fields,'dataset_view':{'action','dataset_ref'},'dataset_shared':fields}[action]
                if set(payload)-fields or required-set(payload) or operation != ('invoke' if action=='dataset_viewers' else 'query'):
                    return {'ok':False,'error':'invalid_arguments','status_code':400}
                if self._datasets is None:
                    return {'ok':False,'error':'service_not_ready','status_code':503}
                try:
                    if action == 'dataset_shared':
                        result = self._datasets.shared_views(principal)
                    elif action == 'dataset_view':
                        result = self._datasets.view(payload['dataset_ref'],principal,
                                                    limit=payload.get('limit',100),max_bytes=payload.get('max_bytes',1048576))
                    else:
                        result = self._datasets.set_viewers(payload['dataset_ref'],payload['recipient_ids'],principal,
                                                          expected_version=payload['expected_version'])
                    return {'ok':True,'result':result}
                except ValueError as exc:
                    return {'ok':False,'error':str(exc),'status_code':400}
            if action == 'dataset_evidence':
                allowed = {'action','reference','expected_parameters','mode','deadline'}
                if (operation != 'query' or set(payload)-allowed or 'reference' not in payload
                        or not isinstance(payload['reference'], dict)):
                    return {'ok':False,'error':'invalid_arguments','status_code':400}
                if self._datasets is None:
                    return {'ok':False,'error':'service_not_ready','status_code':503}
                try:
                    return {'ok':True,'result':self._datasets.verify_evidence(
                        payload['reference'], principal, expected_parameters=payload.get('expected_parameters'),
                        mode=payload.get('mode','sealed_dataset'), cancel_event=cancel_event,
                        deadline=payload.get('deadline'))}
                except ValueError as exc:
                    return {'ok':False,'error':str(exc),'status_code':400}
            if action in ('asset','managed_asset','dataset'):
                deadline = payload.get('deadline')
                if deadline is not None and (type(deadline) not in (int,float) or not math.isfinite(deadline)):
                    return {'ok':False,'error':'invalid_deadline','status_code':400}
            if action == 'managed_asset':
                if set(payload)-{'action','request','deadline'} or type(payload.get('request')) is not dict:
                    return {'ok':False,'error':'invalid_arguments','status_code':400}
                request=payload['request']
                if operation=='query' and request.get('action')!='source_asset_status':
                    return {'ok':False,'error':'invalid_action','status_code':400}
                if self._assets is None:return {'ok':False,'error':'service_not_ready','status_code':503}
                try:
                    return {'ok':True,'result':self._assets.invoke_managed(request,principal,cancel_event=cancel_event,deadline=payload.get('deadline'))}
                except PermissionError as exc:return {'ok':False,'error':str(exc),'status_code':403}
                except ValueError as exc:return {'ok':False,'error':str(exc),'status_code':400}
            if action == 'asset':
                if set(payload)-{'action','request','deadline'} or 'request' not in payload or not isinstance(payload['request'], dict):
                    return {'ok':False,'error':'invalid_arguments','status_code':400}
                request = payload['request']
                allowed = ('status','read') if operation == 'query' else ('begin','append','seal','commit','status','read','cancel')
                if request.get('action') not in allowed:
                    return {'ok':False,'error':'invalid_action','status_code':400}
                if self._assets is None:
                    return {'ok':False,'error':'service_not_ready','status_code':503}
                try:
                    return {'ok':True,'result':self._assets.invoke(request, principal, cancel_event=cancel_event, deadline=payload.get('deadline'))}
                except ValueError as exc:
                    return {'ok':False,'error':str(exc),'status_code':400}
            if action == 'dataset':
                if set(payload)-{'action','request','deadline'} or 'request' not in payload or not isinstance(payload['request'], dict):
                    return {'ok':False,'error':'invalid_arguments','status_code':400}
                if operation == 'query' and payload['request'].get('action') not in ('status','read','list','template_get','template_list','scan_validate','capacity','export_status'):
                    return {'ok':False,'error':'invalid_action','status_code':400}
                if self._datasets is None:
                    return {'ok':False,'error':'service_not_ready','status_code':503}
                token = self._writer_cancel.set(cancel_event)
                try:
                    return {'ok':True,'result':self._datasets.invoke(payload['request'], principal, cancel_event=cancel_event, deadline=payload.get('deadline'))}
                except ValueError as exc:
                    if payload['request'].get('action')=='export_status' and str(exc)=='dataset_not_found':
                        return {'ok':False,'error':'dataset_not_found','code':'not_found','status_code':404}
                    return {'ok':False,'error':str(exc),'status_code':400}
                finally:
                    self._writer_cancel.reset(token)
            if action == 'delete_file':
                return {'ok':False,'error':'service_not_ready','status_code':503}
            if not isinstance(action,str) or action not in _FIELDS or (operation=='query' and action not in _READ):
                return {'ok':False,'error':'invalid_action','status_code':400}
            values = {k:v for k,v in payload.items() if k!='action'}
            if set(values)-_FIELDS[action] or _REQUIRED.get(action,set())-set(values):
                return {'ok':False,'error':'invalid_arguments','status_code':400}
            if action=='update_file':
                changes = values.pop('changes')
                if not isinstance(changes,dict) or set(changes)-{'name'}:
                    return {'ok':False,'error':'invalid_file_update','status_code':400}
                if changes:
                    return {'ok':False,'error':'physical_file_mutation_required','status_code':409}
                values.update(changes)
            # Validate IDs before SQLite sees unsupported types; null is only root.
            for key,value in values.items():
                if key.endswith('_id') and (value is not None and (not isinstance(value,str) or not value.strip())):
                    return {'ok':False,'error':'invalid_id','status_code':400}
                if key in ('file_id','folder_id') and value is None and action in ('get_file','get_folder','rename_folder','move_folder','delete_folder','update_file','delete_file','touch_file','set_favorite'):
                    return {'ok':False,'error':'invalid_id','status_code':400}
            try:
                directory=getattr(self.context,'services',{}).get('directory')
                if directory is None:raise CatalogError(503,'service_not_ready')
                try:account=directory.validate_user(principal.account_id,principal)
                except (ValueError,RuntimeError):raise CatalogError(503,'user_directory_unavailable')
                if not isinstance(account,dict) or account.get('active') is not True:
                    raise CatalogError(404,'resource_not_found')
                if 'file_id' in values:
                    try:shared=self._file_sharing.resolve_reference(values['file_id'],principal)
                    except ValueError as error:
                        if str(error)!='file_not_found':raise
                        raise CatalogError(404,'file_not_found') from None
                    if shared is not None and action in ('get_file','touch_file'):
                        return {'ok':True,'result':{k:v for k,v in shared.items() if not k.startswith('_')}}
                    existing=self._catalog.get_file(principal,values['file_id'])
                    if self._visible_file(principal,existing) is None:
                        raise CatalogError(404,'file_not_found')
                result = getattr(self._catalog,'list_folders' if action=='folder_count' else action)(principal,**values)
                if action in ('list_folders','folder_count'):
                    result=[row for row in result if row['can_write'] or directory.validate_user(row['owner_account_id'],principal).get('active') is True]
                    if action=='folder_count':
                        result={'count':len(result),'version':getattr(manifest,'version',None)}
                if action in ('list_files','find_files'):
                    result=[visible for row in result if (visible:=self._visible_file(principal,row)) is not None]
                    if action=='list_files' and not values.get('include_intake',False):
                        result=[row for row in result if row.get('policy')!='excel-intake' or row.get('lifecycle')=='saved']
                elif action in ('get_file','touch_file','set_favorite','move_file'):
                    result=self._visible_file(principal,result)
                    if result is None:raise CatalogError(404,'file_not_found')
                return {'ok':True,'result':result}
            except PermissionError as exc:
                return {'ok':False,'error':str(exc),'status_code':403}
            except CatalogError as exc:
                return {'ok':False,'error':exc.code,'status_code':exc.status_code}


def create_plugin(context):
    return ResourceLibraryPlugin(context)



def audit_replay(data_root,request):
    """Fixed host-only outbox export. No business factory or other services."""
    import sqlite3
    from pathlib import Path
    from dsh_plugin_runtime.audit_outbox import pending,acknowledge
    root=Path(data_root)
    if not root.is_absolute() or any(item.is_symlink() for item in (root,*root.parents)):
        raise ValueError('audit_provider_store_unavailable')
    path=root/'catalog.sqlite'
    if path.is_symlink() or not path.is_file():raise ValueError('audit_provider_store_unavailable')
    if type(request) is not dict:raise ValueError('invalid_audit_replay_request')
    action=request.get('action')
    fields={'pending':{'action','limit','installation_id'},
            'acknowledge':{'action','receipts','installation_id'}}
    if action not in fields or set(request)!=fields[action]:raise ValueError('invalid_audit_replay_request')
    from contextlib import closing
    with closing(sqlite3.connect(path.resolve().as_uri()+'?mode=rw',uri=True,timeout=.25)) as connection:
        with connection as db:
            if action=='pending':
                exists=db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='audit_receipt_outbox_v2'").fetchone()
                return pending(db,limit=request['limit'],installation_id=request['installation_id']) if exists else []
            acknowledge(db,request['receipts'],installation_id=request['installation_id'])
            return {'acknowledged':len(request['receipts'])}
