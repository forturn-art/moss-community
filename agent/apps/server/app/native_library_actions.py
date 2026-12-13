"""Trusted composition for library user actions and bounded owned-data cleanup."""
import hashlib
import json
from pathlib import Path
import threading
import re
import time
import uuid
import weakref
from types import MappingProxyType

from dsh_plugin_runtime.governance_usage import active_plugin
from dsh_plugin_runtime.host import HostContext, require_principal
from dsh_plugin_runtime.host_authorization import HostActionAuthority
from dsh_plugin_runtime.processes import ProcessSupervisor

_BINDINGS = weakref.WeakKeyDictionary()
_BINDINGS_LOCK = threading.Lock()


def bind_actions(host, actions):
    if active_plugin.get() is not None or not isinstance(actions, NativeLibraryActions):
        raise PermissionError('trusted_action_platform_only')
    with _BINDINGS_LOCK:
        if host in _BINDINGS and _BINDINGS[host] is not actions:
            raise RuntimeError('native_library_actions_already_bound')
        _BINDINGS[host] = actions
    from .service_providers.files_share import bind_file_share_service
    from dsh_plugin_runtime.public_services import ManagedServices
    if not isinstance(host.services,ManagedServices):bind_file_share_service(host.services.get('file_share'),actions._call_file_share)


def actions_for(host):
    if active_plugin.get() is not None:
        raise PermissionError('trusted_action_platform_only')
    with _BINDINGS_LOCK:
        actions = _BINDINGS.get(host)
    if actions is None:
        raise RuntimeError('native_library_actions_not_bound')
    return actions


def advance_preprocessing_for_service(host,batch_ref,principal,*,cancel_event=None,deadline=None):
    """One fixed service action; never exposes this root's opaque issuer."""
    with _BINDINGS_LOCK:
        actions=_BINDINGS.get(host)
    if actions is None:raise RuntimeError('native_library_actions_not_bound')
    return actions._advance_preprocessing(batch_ref,principal,cancel_event=cancel_event,deadline=deadline)


class _AssetCleanupAuthority:
    __slots__ = ('__weakref__',)

    def __reduce__(self):
        raise TypeError('asset_cleanup_authority_is_opaque')


class _AssetCleanupRecovery:
    __slots__ = ('__actions','__verify')

    def __init__(self, actions, verify):
        self.__actions,self.__verify = actions,verify

    def __reduce__(self):
        raise TypeError('asset_cleanup_recovery_is_opaque')

    def cleanup(self, reference):
        return self.__actions._recover_asset_cleanup(reference,self.__verify)


class _CleanupReceiverFacade:
    """Three fixed RPC stages; the opaque budget capability stays here."""
    def __init__(self,receiver,scope):
        self.receiver,self.scope=receiver,scope
        self.handle=None;self.current=None
    def verify_deleted(self,resource):
        from dsh_plugin_runtime.process_cleanup import CleanupVerifyRequest
        self.scope.check(self.receiver)
        if self.current is None or self.current['request'].get('resource_id')!=resource:return False
        return self.receiver.cleanup_verify(CleanupVerifyRequest.from_payload({
            'batch_id':self.current['batch_id'],'intent_digest':self.current['intent_digest'],'resource_id':resource}))
    def _run(self,payload,maintenance):
        from dsh_plugin_runtime.process_cleanup import CleanupPrepareRequest,CleanupFinalizeRequest,MAX_CLEANUP_BYTES
        if maintenance is not self.handle:raise PermissionError('cleanup_handle_mismatch')
        self.scope.check(self.receiver)
        batch=self.receiver.cleanup_prepare(CleanupPrepareRequest.from_payload(payload))
        if (type(batch) is not dict or set(batch)-{'batch_id','result','intents','pending'}
            or not {'batch_id','result','intents'}.issubset(batch) or not isinstance(batch['batch_id'],str)
            or not 1<=len(batch['batch_id'])<=200 or type(batch['result']) is not dict
            or type(batch['intents']) is not list or len(batch['intents'])>1000
            or len(json.dumps(batch,ensure_ascii=False,allow_nan=False).encode())>MAX_CLEANUP_BYTES):
            raise ValueError('invalid_cleanup_batch')
        # Validate the complete intent set before granting any ledger release.
        seen=set()
        for intent in batch['intents']:
            if type(intent) is not dict or set(intent)!={'intent_digest','request'} or type(intent['request']) is not dict:
                raise ValueError('invalid_cleanup_intent')
            request=intent['request'];digest=intent['intent_digest']
            fields={'reservation_id','resource_id','expected_revision','idempotency_key'}
            if not fields.issubset(request) or set(request)-fields-{'reserve_request'}:raise ValueError('invalid_cleanup_intent')
            canonical=json.dumps(request,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False).encode()
            if hashlib.sha256(canonical).hexdigest()!=digest or digest in seen:raise ValueError('invalid_cleanup_intent')
            seen.add(digest)
        receipts=[]
        try:
            from .storage_budget import _execution_limits
            with _execution_limits(deadline=self.scope.deadline):
                for intent in batch['intents']:
                    self.scope.check(self.receiver)
                    self.current=dict(intent,batch_id=batch['batch_id'])
                    receipt=self.handle.release_deleted(**intent['request'])
                    if type(receipt) is not dict:raise ValueError('invalid_cleanup_receipt')
                    receipts.append(dict(intent,receipt=receipt))
            self.current=None
            self.scope.check(self.receiver)
            return self.receiver.cleanup_finalize(CleanupFinalizeRequest.from_payload({'batch_id':batch['batch_id'],'receipts':receipts}))
        finally:self.current=None
    def maintain_owned_storage(self,*,maintenance,limit):
        return self._run({'mode':'expired','limit':limit},maintenance)
    def cleanup_uncommitted_asset(self,*,tenant,owner,asset_ref,maintenance,expected_begin_key=None):
        return self._run({'mode':'uncommitted_asset','tenant':tenant,'owner':owner,
            'asset_ref':asset_ref,'expected_begin_key':expected_begin_key},maintenance)


class NativeLibraryActions:
    def __init__(self, *, host_for, data_dir, manifest, services, account_for=None, target_id=None):
        self._host_for = host_for
        self._data_dir = Path(data_dir).resolve()
        self._initial_services = services
        self._account_for = account_for
        self._authority = HostActionAuthority(authorize_action=self._authorize)
        self._target_id = manifest.plugin_id if manifest is not None else target_id
        self._file_share_issuer=(self._authority.bind_service_issuer(self._target_id,self._authorize_file_share_service)
            if self._target_id else None)
        self._preprocessing_issuer=(self._authority.bind_service_issuer(self._target_id,self._authorize_preprocessing_service)
            if self._target_id else None)
        self._cleanup_lock = threading.Lock()
        self._closed = False
        self._asset_cleanup = weakref.WeakKeyDictionary()

    @property
    def _services(self):
        host=self._host_for()
        return host.services if host is not None and hasattr(host,'services') else self._initial_services

    def _target_manifest(self):
        """Resolve this root's current approved and execution-compatible contract."""
        host=self._host_for()
        approved=host.manifests.get(self._target_id)
        current=getattr(host,'current_manifest',None)
        manifest=current(self._target_id) if callable(current) else approved
        if manifest is None or approved is None or not self._target_id or manifest.plugin_id!=self._target_id:
            raise PermissionError('native_library_target_rejected')
        from dsh_plugin_runtime.public_services import parse_interfaces
        from dsh_plugin_runtime.development_sources import manifest_source_snapshot
        metadata=manifest.metadata;hosting=metadata.get('hosting',{})
        interfaces=parse_interfaces(metadata)
        required={'resource.library.assets.invoke.v1','resource.library.assets.query.v1',
                  'resource.library.catalog.query.v1'}
        if (interfaces is None or not required.issubset(interfaces['provides'])
                or 'platform.storage.budget.v1' not in interfaces['consumes']
                or hosting.get('host_authorization')!={'schema_version':1}
                or hosting.get('execution',{}).get('mode')!='process'):
            raise PermissionError('native_library_target_rejected')
        if (approved.plugin_id!=self._target_id
                or manifest_source_snapshot(approved.metadata)!=manifest_source_snapshot(manifest.metadata)):
            raise PermissionError('native_library_target_rejected')
        return manifest

    @property
    def verifier(self):
        return self._authority.verifier

    def _authorize(self, principal, plugin_id, operation, payload):
        from .trusted_actions import action_for
        if self._closed or plugin_id != self._target_id or operation != 'invoke' or payload.get('operation') != 'library':
            return False
        try:
            action_for(payload)
            return self._identity_allowed(principal, plugin_id)
        except (ValueError,PermissionError,RuntimeError,KeyError):
            return False

    def _authorize_file_share_service(self,principal,operation,payload):
        if self._closed or operation!='invoke' or set(payload) not in ({'operation','action','request'},{'operation','action','request','legacy_plan'}) or payload.get('operation')!='library' or payload.get('action')!='legacy_file_share':return False
        if 'legacy_plan' in payload:
            from dsh_plugin_runtime.public_services import validate_rule_dto
            plan=payload['legacy_plan']
            try:
                if type(plan) is not dict or set(plan)!={'schema_version','facts'} or type(plan['schema_version']) is not int or plan['schema_version']!=1:return False
                validate_rule_dto({'schema_version':1,'action':'legacy_file_plan','request':payload['request'],'facts':plan['facts']})
            except (ValueError,TypeError):return False
        from .trusted_actions import action_for
        try:action_for(payload)
        except (PermissionError,ValueError):return False
        caller=active_plugin.get()
        if caller is not None:
            from dsh_plugin_runtime.public_services import parse_interfaces
            manifest=self._host_for().manifests.get(caller)
            interfaces=parse_interfaces(manifest.metadata) if manifest is not None else None
            if interfaces is None or 'platform.files.share.v1' not in interfaces['consumes']:return False
        return self._identity_allowed(principal)

    def _call_file_share(self,request,principal,*,legacy_facts=None):
        payload={'action':'legacy_file_share','request':request}
        if legacy_facts is not None:
            from dsh_plugin_runtime.public_services import validate_rule_dto
            value=validate_rule_dto({'schema_version':1,'action':'legacy_file_plan','request':request,'facts':legacy_facts})
            payload['legacy_plan']={'schema_version':1,'facts':value['facts']}
        return self._call(payload,principal,issuer=self._file_share_issuer.issue,origin='platform_service:platform.files.share.v1')

    def _authorize_preprocessing_service(self,principal,operation,payload):
        if (self._closed or operation!='invoke' or set(payload)!={'operation','action','request','deadline'}
            or payload.get('operation')!='library' or payload.get('action')!='preprocess'
            or not {'resource:query','task:run'}.issubset(principal.permissions)
            or self._account_for is None):return False
        request=payload.get('request')
        if (not isinstance(request,dict) or set(request)!={'action','batch_ref'}
            or request.get('action')!='advance' or not isinstance(request.get('batch_ref'),str)
            or not re.fullmatch('[a-f0-9]{32}',request['batch_ref'])):return False
        # The caller comes from the host's actual execution context, never JSON.
        caller=active_plugin.get()
        if caller is None:return False
        from dsh_plugin_runtime.public_services import parse_interfaces
        host=self._host_for()
        current=getattr(host,'current_manifest',None)
        manifest=current(caller) if callable(current) else host.get_manifest(caller)
        interfaces=parse_interfaces(manifest.metadata) if manifest is not None else None
        if interfaces is None or 'platform.files.preprocess.v1' not in interfaces['consumes']:return False
        return self._identity_allowed(principal)

    def _advance_preprocessing(self,batch_ref,principal,*,cancel_event=None,deadline=None):
        if not isinstance(batch_ref,str) or not re.fullmatch('[a-f0-9]{32}',batch_ref):
            raise ValueError('invalid_preprocess_request')
        require_principal(principal)
        deadline=min(deadline,time.monotonic()+120) if deadline is not None else time.monotonic()+120
        payload={'action':'preprocess','request':{'action':'advance','batch_ref':batch_ref},'deadline':deadline}
        return self._call(payload,principal,cancel_event=cancel_event,deadline=deadline,
            issuer=self._preprocessing_issuer.issue,origin='platform_service:platform.files.preprocess.v1')

    def _identity_allowed(self, principal, plugin_id=None):
        try:
            self._target_manifest()
            plugin_id=self._target_id if plugin_id is None else plugin_id
            if plugin_id!=self._target_id:return False
            if not self._services['directory'].validate_user(principal.account_id, principal).get('active'):
                return False
            if self._account_for is not None:
                account = self._account_for(principal.account_id)
                if (not isinstance(account,dict) or account.get('tenant_id') != principal.tenant_id
                        or not principal.permissions.issubset(account.get('permissions') or [])):
                    return False
            access = self._services.get('plugin_access')
            if access is not None and access.check(plugin_id, principal) is not True:
                return False
            return True
        except (ValueError,PermissionError,RuntimeError,KeyError):
            return False

    def issue_asset_cleanup(self, principal, asset_ref):
        """Root only: retain this opaque token immediately after assets.begin.

        It binds one original tenant/account/ref to this root; it is never a
        business authorization and cannot clean an already published asset.
        """
        if active_plugin.get() is not None:
            raise PermissionError('trusted_action_platform_only')
        require_principal(principal)
        if not isinstance(asset_ref,str) or re.fullmatch(r'[0-9a-f]{32}',asset_ref) is None:
            raise ValueError('invalid_asset_ref')
        with self._cleanup_lock:
            if self._closed or not self._identity_allowed(principal):
                raise PermissionError('asset_cleanup_authority_rejected')
            authority = _AssetCleanupAuthority()
            self._asset_cleanup[authority] = (principal.tenant_id,principal.account_id,asset_ref)
            return authority

    def cleanup_asset(self, authority):
        """No principal substitution: delete only the token's uncommitted asset."""
        if active_plugin.get() is not None or type(authority) is not _AssetCleanupAuthority:
            raise PermissionError('asset_cleanup_authority_rejected')
        def clean(receiver, handle):
            target = self._asset_cleanup.get(authority)
            if target is None:
                raise PermissionError('asset_cleanup_authority_rejected')
            tenant,owner,asset_ref = target
            return receiver.cleanup_uncommitted_asset(tenant=tenant,owner=owner,
                asset_ref=asset_ref,maintenance=handle)
        return self._with_cleanup_receiver(clean)

    def bind_asset_cleanup_recovery(self, verify_transaction):
        """Root verifier compares all five fields to its durable transaction.

        Not RPC/config input. A recovery reference itself is not authority.
        """
        if active_plugin.get() is not None or not callable(verify_transaction):
            raise PermissionError('trusted_action_platform_only')
        with self._cleanup_lock:
            if self._closed:raise RuntimeError('maintenance_host_unavailable')
            return _AssetCleanupRecovery(self,verify_transaction)

    def _recover_asset_cleanup(self, reference, verify_transaction):
        if active_plugin.get() is not None:
            raise PermissionError('trusted_action_platform_only')
        keys={'transaction_ref','tenant_id','account_id','asset_ref','begin_key'}
        if (type(reference) is not dict or set(reference)!=keys
                or any(not isinstance(reference[key],str) or not 1<=len(reference[key])<=200
                       for key in keys-{'asset_ref'})
                or (reference['asset_ref'] is not None and
                    (not isinstance(reference['asset_ref'],str)
                     or re.fullmatch(r'[0-9a-f]{32}',reference['asset_ref']) is None))):
            raise PermissionError('asset_cleanup_recovery_rejected')
        target=MappingProxyType(dict(reference))
        try:verified=verify_transaction(target)
        except Exception:verified=False
        if verified is not True:raise PermissionError('asset_cleanup_recovery_rejected')
        return self._with_cleanup_receiver(lambda receiver,handle:
            receiver.cleanup_uncommitted_asset(tenant=target['tenant_id'],owner=target['account_id'],
                asset_ref=target['asset_ref'],expected_begin_key=target['begin_key'],maintenance=handle))

    def call(self, payload, principal, *, cancel_event=None, deadline=None):
        if isinstance(payload,dict) and 'legacy_plan' in payload:raise PermissionError('legacy_plan_platform_service_only')
        if active_plugin.get() is not None:
            raise PermissionError('trusted_action_platform_only')
        return self._call(payload,principal,cancel_event=cancel_event,deadline=deadline)

    def _call(self,payload,principal,*,cancel_event=None,deadline=None,issuer=None,origin='main_program'):
        require_principal(principal)
        if self._closed:raise PermissionError('native_library_instance_unavailable')
        self._target_manifest()
        host = self._host_for()
        facts = host.describe_call(self._target_id,'invoke',principal,include_execution=True)
        instance = (facts.get('execution') or {}).get('instance_id')
        if (facts.get('permission',{}).get('status') != 'allowed'
                or facts.get('runtime',{}).get('status') != 'ACTIVE' or not instance):
            raise PermissionError('native_library_instance_unavailable')
        cancel = cancel_event if cancel_event is not None else threading.Event()
        deadline = min(deadline, time.monotonic()+120) if deadline is not None else time.monotonic()+120
        envelope = {'operation':'library', **payload}
        call_id = uuid.uuid4().hex
        issue=issuer or self._authority.issue
        grant = issue(registration_id=self._target_id,instance_id=instance,
            operation='invoke',payload=envelope,principal=principal,call_id=call_id,
            deadline=deadline,cancel_event=cancel)
        return host.call(self._target_id,'invoke',envelope,principal,cancel_event=cancel,
            call_id=call_id,expected_instance_id=instance,host_grant=grant,origin=origin)

    def close(self):
        self._closed = True
        if not self._cleanup_lock.acquire(blocking=False):
            return {'stopped': False, 'pending': 1}
        try:
            self._asset_cleanup.clear()
            return {'stopped': True, 'pending': 0}
        finally:
            self._cleanup_lock.release()

    def maintain(self, *, limit=100):
        """Fixed shipped receiver, no principal, enable, RPC or legacy host.

        This cleanup-only receiver is never registered with Cordis. Existing
        journals, catalog locks and verified-deletion CAS remain authoritative.
        """
        if active_plugin.get() is not None:
            raise PermissionError('trusted_action_platform_only')
        if type(limit) is not int or not 1 <= limit <= 1000:
            raise ValueError('invalid_cleanup_limit')
        return self._with_cleanup_receiver(
            lambda receiver, handle: receiver.maintain_owned_storage(maintenance=handle,limit=limit), missing_ok=True)

    def _with_cleanup_receiver(self, operation, *, missing_ok=False):
        if not self._cleanup_lock.acquire(blocking=False):
            raise RuntimeError('maintenance_busy')
        try:
            host = self._host_for()
            if self._closed:
                raise RuntimeError('maintenance_host_unavailable')
            manifest = self._target_manifest()
            from dsh_plugin_runtime.development_sources import manifest_source_snapshot
            registered_source = manifest_source_snapshot(manifest.metadata)
            state = host.status().get(self._target_id, {})
            if state.get('state') in ('FAILED',) or state.get('error') == 'quarantined':
                raise RuntimeError('maintenance_target_unavailable')
            directory = self._data_dir/self._target_id
            catalog = directory/'catalog.sqlite'
            if not catalog.exists():
                if not missing_ok:raise ValueError('asset_not_found')
                return {'expired':0,'released':0,'errors':0,'skipped':'not_initialized'}
            import stat
            info = catalog.lstat()
            if (directory.is_symlink() or catalog.is_symlink()
                    or not stat.S_ISREG(info.st_mode) or info.st_nlink != 1):
                raise RuntimeError('maintenance_storage_invalid')
            from .service_providers.storage_budget import bind_provider_cleanup
            from dsh_plugin_runtime.process_cleanup import CleanupScope
            from dsh_plugin_runtime.process_transport import ProcessPlugin
            def authorized_cleanup():
                if self._closed:return False
                try:current=self._target_manifest()
                except (PermissionError,ValueError,RuntimeError,KeyError):return False
                if manifest_source_snapshot(current.metadata)!=registered_source:return False
                state=host.status().get(manifest.plugin_id,{})
                return state.get('state')!='FAILED' and state.get('error')!='quarantined'
            scope=CleanupScope(authorized_cleanup)
            processes = ProcessSupervisor()
            context = HostContext(manifest.plugin_id,manifest.plugin_dir,directory,
                MappingProxyType({}),MappingProxyType({}),processes,manifest=manifest,
                artifact_root=self._data_dir/'cleanup-artifacts')
            receiver = ProcessPlugin(context,cleanup_scope=scope)
            facade = _CleanupReceiverFacade(receiver,scope)
            try:
                receiver.start()
                handle = bind_provider_cleanup(self._services['storage_budget'], manifest.plugin_id,facade.verify_deleted)
                facade.handle=handle
                return operation(facade,handle)
            finally:
                scope.close()
                try:receiver.close()
                finally:processes.close()
        finally:
            self._cleanup_lock.release()
