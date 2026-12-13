"""Independent hosted backup plugin; no imports from product or other plugins."""
from pathlib import Path
import threading
import uuid
from dsh_plugin_runtime.adapters import principal_from_account
from dsh_plugin_runtime.host import require_principal
from .standalone import StandaloneBackupService

IDENTITY_FIELDS = {'tenant_id', 'account_id', 'permissions', 'principal', 'roles', 'owner', 'source_plugin'}

class BackupPlugin:
    def __init__(self, context):
        self.context = context
        self.registry = context.services.get('backup_registry')
        self.cipher = context.services.get('backup_cipher')
        self.service = None
        self.thread = None
        self.stop = threading.Event()
        self.last_error = ''
        self.init_lock = threading.RLock()
    def _service(self):
        with self.init_lock:
            return self._init_service()
    def _init_service(self):
        access=self.context.services.get('plugin_access')
        if not self.registry or not self.cipher:
            raise ValueError('backup_platform_services_missing')
        if self.service is None:
            self.service = StandaloneBackupService(self.context.data_dir, self.registry.providers, self.cipher,
                resolve_principal=self.context.services.get('backup_identity') or self._current_identity,
                target_access=access)
        else:
            self.service.providers = self.registry.providers
        return self.service
    def _current_identity(self,tenant,account):
        actor=getattr(self,'_actor',None)
        return actor if actor is not None and (actor.tenant_id,actor.account_id)==(tenant,account) else None
    def _admission(self,payload):
        service=self.context.services.get('background_tasks')
        if service is None:raise PermissionError('backup_admission_unavailable')
        return service.request(payload)
    def start(self):
        # No RPC or background authority exists during worker startup.
        self.stop.clear()
    def close(self):
        self.stop.set()
        if self.service:
            self.service.cancelled.set();self.service.close();self.service=None
    def health(self):
        return {'state': 'ready' if not self.stop.is_set() else 'stopped', 'error': self.last_error}
    @staticmethod
    def principal(account):
        return principal_from_account(account)
    def call(self, operation, payload, principal, config=None, cancel_event=None):
        require_principal(principal, {'platform:admin'})
        if operation != 'invoke' or IDENTITY_FIELDS.intersection(payload):
            raise PermissionError('invalid_backup_request')
        self._actor=principal
        s = self._service()
        s.cancelled=cancel_event or threading.Event()
        try:
            action = payload.get('action')
            if action in ('admission_projection','admission_confirm','admission_revoke','tick_one'):
                from .admission import projection
                policy_id=payload.get('policy_id') or payload.get('projection',{}).get('policy_id')
                current=projection(s,principal,policy_id)
                if action=='admission_projection':
                    result=self._admission({'action':'backup_prepare','projection':current})
                elif action=='admission_confirm':
                    approved=payload['projection']
                    if any(approved.get(k)!=v for k,v in current.items()):raise ValueError('backup_policy_changed')
                    result=self._admission({'action':'backup_confirm','projection':approved,'expected_revision':payload['expected_revision']})
                elif action=='admission_revoke':
                    result=self._admission({'action':'backup_revoke','policy_id':policy_id,'expected_revision':payload['expected_revision']})
                else:
                    authority=self._admission({'action':'backup_check','binding_ref':payload['binding_ref'],'projection':current})
                    s.on_run_start=lambda job:self._admission({'action':'backup_run_begin','job_id':job['id']})
                    try:result=s.tick_one(principal,policy_id) if authority['state']=='active' else {'state':'blocked'}
                    finally:s.on_run_start=None
            elif action == 'status':
                result = {'objects': s.objects(principal),
                    **{plural: s.catalog.list(k, principal) for k, plural in [('destination', 'destinations'), ('policy', 'policies'), ('job', 'jobs'), ('point', 'points')]},
                    'trials': s.catalog.list('trial', principal),
                    'retention': s.retention_view(principal),
                    'remote_connectors': [], 'storage':s.storage_inventory(principal),
                    'local_vault': str(s.vault), 'automatic_ready': True}
                for policy in result['policies']:
                    policy['admission']=self._admission({'action':'backup_status','policy_id':policy['id']})
            elif action == 'destination_save':
                result = s.save_destination(principal, payload['destination'])
                self._admission({'action':'backup_invalidate','destination_id':result['id']})
            elif action == 'destination_probe':
                result = s.probe_destination(principal,payload['destination'])
            elif action == 'destination_test':
                result = s.probe(principal, payload['id'])
            elif action == 'reindex':
                result = s.reindex(principal, payload['id'])
            elif action == 'policy_save':
                result = s.save_policy(principal, payload['policy'])
                self._admission({'action':'backup_invalidate','policy_id':result['id']})
            elif action == 'job':
                result=s.job(principal,payload['job_id'])
            elif action == 'request':
                origin=self._admission({'action':'backup_origin'})
                result = s.request(principal, payload['policy_id'], payload.get('idempotency_key') or uuid.uuid4().hex, payload.get('reason') or '手动', backup_type=payload.get('backup_type','full'),source_plugin=origin['source_plugin'])
                # This ordinary authenticated call has no durable background grant.
                # Execute its queued work only inside the same finite parent scope.
                s.on_run_start=lambda job:self._admission({'action':'backup_run_begin','job_id':job['id']})
                try:s.run_next(only=(principal.tenant_id,principal.account_id,payload['policy_id']))
                finally:s.on_run_start=None
                result = s.job(principal, result['id'])
            elif action == 'cancel':
                result = s.cancel_job(principal,payload['job_id'],settled=True)
            elif action == 'restore_prepare':
                result = s.prepare_restore(principal, payload['point_id'], guard_policy_id=payload.get('guard_policy_id'))
            elif action == 'restore_confirm':
                result = s.confirm_restore(principal, payload['ticket_id'], payload.get('confirmation'))
            elif action == 'restore_test':
                # Caller cannot choose a filesystem output path.
                import tempfile
                import shutil
                with tempfile.TemporaryDirectory(prefix='trial-', dir=s.root) as directory:
                    result = s.materialize(principal, payload['point_id'], Path(directory) / 'output')
                    shutil.rmtree(Path(directory) / 'output')
            else:
                raise ValueError('unknown_action')
            return {'ok': True, 'result': result, 'error': ''}
        except (ValueError, KeyError, OSError) as exc:
            return {'ok': False, 'result': {}, 'error': str(exc)[:200]}
        finally:
            s.cancelled=threading.Event()
            self._actor=None

def create_plugin(context):
    return BackupPlugin(context)
