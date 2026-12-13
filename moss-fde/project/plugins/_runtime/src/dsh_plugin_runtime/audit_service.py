"""Bounded public audit metadata; platform owns identity and its existing store."""
import json
import re
import sqlite3
import time
import uuid
from dsh_plugin_runtime.host import require_principal
from dsh_plugin_runtime.public_services import ServiceDescriptor, current_service_binding
from dsh_plugin_runtime.background_tasks import active_background, BackgroundRun

DESCRIPTORS = (ServiceDescriptor('platform.audit.emit.v1', 'audit', 'platform.audit', 'request'),
               ServiceDescriptor('platform.audit.receipt.v2', 'audit_receipts', 'platform.audit', 'request'))
EVENTS = frozenset({'configuration','submission','review','retirement','index_build','index_publish','index_rollback','background_run','access_change'})
FIELDS = frozenset({'event','phase','operation_id','object_id','before_version','after_version','outcome','reason_code'})

def legacy_audit_metadata(payload, *, plugin_id, event_id):
    """Lossless finite v1 projection; only the fixed receiver admits source facts."""
    PluginAudit._validate(payload)
    if (type(plugin_id) is not str or not re.fullmatch(r'[a-z0-9][a-z0-9_-]{0,79}',plugin_id)
            or type(event_id) is not str or not re.fullmatch(r'[a-f0-9]{32}',event_id)):
        raise ValueError('invalid_audit_event')
    return {'compatibility':'platform.audit.emit.v1','category':'plugin',
            'action':'plugin.'+payload['event'],'plugin':plugin_id,'event_id':event_id,
            **{key:payload[key] for key in FIELDS-{'event'}}}


def validate_legacy_audit_metadata(event):
    required={'compatibility','category','action','plugin','event_id',*(FIELDS-{'event'})}
    if type(event) is not dict or not required.issubset(event) or set(event)-required-{'occurred_at'}:
        raise ValueError('invalid_audit_event')
    if type(event['action']) is not str or not event['action'].startswith('plugin.'):
        raise ValueError('invalid_audit_event')
    payload={key:event[key] for key in FIELDS-{'event'}}
    payload['event']=event['action'][len('plugin.'):]
    expected=legacy_audit_metadata(payload,plugin_id=event['plugin'],event_id=event['event_id'])
    if {key:event[key] for key in required}!=expected:raise ValueError('invalid_audit_event')
    return dict(event)


class PluginAudit:
    def __init__(self, store, *, account_resolver=None, plugin_enabled=None):
        self.store=store
        self.account_resolver=account_resolver
        self.plugin_enabled=plugin_enabled

    @staticmethod
    def _check(cancel_event, deadline):
        if deadline is not None and time.monotonic()>=deadline: raise ValueError('request_timeout')
        if cancel_event is not None and cancel_event.is_set(): raise ValueError('request_cancelled')

    def _authorize(self, principal, plugin_id, event):
        p=require_principal(principal)
        if not isinstance(plugin_id,str) or not re.fullmatch(r'[a-z0-9][a-z0-9_-]{0,79}',plugin_id):
            raise PermissionError('untrusted_audit_scope')
        resolver=self.account_resolver
        if resolver is None:
            raise PermissionError('audit_identity_unavailable')
        ctx=resolver(p.account_id)
        if not isinstance(ctx,dict) or ctx.get('tenant_id')!=p.tenant_id or ctx.get('account_id')!=p.account_id:
            raise PermissionError('audit_identity_revoked')
        rights=set(ctx.get('permissions') or ())
        run=active_background.get()
        if run is not None:
            if (not isinstance(run,BackgroundRun) or run.plugin_id!=plugin_id or run.principal!=p
                or 'audit' not in run.services or event!='background_run'):
                raise PermissionError('audit_permission_revoked')
            run.check()
            if 'platform:admin' not in rights and not p.permissions.issubset(rights):
                raise PermissionError('audit_permission_revoked')
            if self.plugin_enabled is not None and not self.plugin_enabled(plugin_id):
                raise PermissionError('audit_plugin_disabled')
            return p
        required={'resource:query','publish','platform:admin'} if event=='submission' else {'publish','platform:admin'}
        if not rights.intersection(required) or not p.permissions.intersection(required):
            raise PermissionError('audit_permission_revoked')
        if self.plugin_enabled is not None and not self.plugin_enabled(plugin_id):
            raise PermissionError('audit_plugin_disabled')
        return p

    @staticmethod
    def _validate(payload):
        if not isinstance(payload,dict) or set(payload)!=FIELDS:raise ValueError('invalid_audit_event')
        if any(not isinstance(payload[key],str) for key in ('event','phase','outcome')):raise ValueError('invalid_audit_event')
        if payload['event'] not in EVENTS or payload['phase'] not in {'started','finished'} or payload['outcome'] not in {'success','failed','cancelled','denied','unknown'}:
            raise ValueError('invalid_audit_event')
        if not isinstance(payload['operation_id'],str) or not re.fullmatch(r'[a-f0-9]{32}',payload['operation_id']):raise ValueError('invalid_audit_event')
        for key in ('object_id','before_version','after_version','reason_code'):
            value=payload[key]
            if not isinstance(value,str) or len(value)>200 or not re.fullmatch(r'[A-Za-z0-9_.:-]*',value) or re.search(r'(?i)bearer|sk-[A-Za-z0-9_-]{16,}',value):
                raise ValueError('invalid_audit_event')
        if not payload['object_id'] or payload['phase']=='started' and payload['outcome']!='unknown':raise ValueError('invalid_audit_event')

    def emit(self, payload, principal, *, plugin_id, cancel_event=None, deadline=None):
        self._check(cancel_event,deadline)
        self._validate(payload)
        run=active_background.get()
        if run is not None and (not isinstance(run,BackgroundRun) or payload['operation_id']!=run.run_id):
            raise PermissionError('audit_permission_revoked')
        p=self._authorize(principal,plugin_id,payload['event'])
        if self.store is None:raise ValueError('audit_unavailable')
        event_id=uuid.uuid4().hex
        body=json.dumps({**payload,'event_id':event_id},ensure_ascii=False,sort_keys=True)
        def check():
            self._check(cancel_event,deadline)
            self._authorize(p,plugin_id,payload['event'])
            self._check(cancel_event,deadline)
        try:
            delivery=self.store.record_checked('plugin.'+payload['event'],plugin_id,body,p.tenant_id,
                                      account=p.account_id,op_type='important',check=check)
        except PermissionError:raise
        except (sqlite3.Error,OSError):raise ValueError('audit_write_failed') from None
        # A source transaction is durable, but is not a destination ACK.
        if isinstance(delivery,dict):
            if (set(delivery)!={'recorded','pending','committed'} or delivery['committed'] is not True
                    or type(delivery['recorded']) is not bool or delivery['pending'] is not (not delivery['recorded'])):
                raise ValueError('audit_write_failed')
            if delivery['pending']:
                return {**delivery,'event_id':event_id,'operation_id':payload['operation_id']}
        return {'recorded':True,'event_id':event_id,'operation_id':payload['operation_id']}





class PluginAuditReceipts:
    """Public prepare only; fixed bindings and committed replay are host capabilities."""
    def __init__(self, authority_factory):
        import threading
        if not callable(authority_factory): raise ValueError('audit_receipt_host_supply_required')
        self._factory = authority_factory
        self._authority = None
        self._lock = threading.RLock()
        self._recovery_lock = threading.Lock()
        self._recovery_after = 0

    @property
    def authority(self):
        with self._lock:
            if self._authority is None: self._authority = self._factory()
            return self._authority

    def bind_process(self, context, *, fixed, environment, interpreter, sdk_digest):
        from .public_services import require_service_declaration
        require_service_declaration(context.manifest.metadata, 'audit_receipts')
        declaration = context.manifest.metadata['hosting'].get('audit_replay')
        if (type(declaration) is not dict or set(declaration) - {'version', 'entrypoint', 'withdrawals'} or
                not {'version','entrypoint'}.issubset(declaration) or
                type(declaration['version']) is not int or declaration['version'] != 2):
            raise ValueError('invalid_audit_replay_declaration')
        return self.authority.install(context.plugin_id, code_digest=fixed['digest'], sdk_digest=sdk_digest,
            data_root=context.data_dir, replay_entry=declaration['entrypoint'],
            withdrawals=declaration.get('withdrawals'), execution={
                'code_root': fixed['directory'], 'code_files': fixed['files'],
                'environment': str(environment), 'interpreter': str(interpreter),
                'python_path': context.manifest.metadata['hosting'].get('python_path', '.')})

    def prepare(self, payload, principal, *, plugin_id, installation, cancel_event=None, deadline=None):
        PluginAudit._check(cancel_event, deadline)
        if type(payload) is not dict or set(payload) != {'action', 'candidate'} or payload['action'] != 'prepare':
            raise ValueError('invalid_audit_receipt_request')
        authority = self.authority
        if installation is None or authority._cached_binding(installation)['provider'] != plugin_id:
            raise PermissionError('audit_fixed_binding_required')
        result = authority.prepare(installation, payload['candidate'], principal)
        PluginAudit._check(cancel_event, deadline)
        return result

    def request(self, payload, principal, *, plugin_id, installation, cancel_event=None, deadline=None):
        PluginAudit._check(cancel_event, deadline)
        if type(payload) is dict and payload == {'action':'withdrawal_binding'}:
            # Never initialize a missing authority as an offline fallback.
            authority = self._authority
            if authority is None or installation is None or authority._cached_binding(installation)['provider'] != plugin_id:
                raise PermissionError('audit_fixed_binding_required')
            result = authority.withdrawal_binding(installation, principal)
            PluginAudit._check(cancel_event, deadline)
            return result
        return self.prepare(payload, principal, plugin_id=plugin_id, installation=installation,
                            cancel_event=cancel_event, deadline=deadline)

    def recovery_identity_page(self, principal, *, after=0, limit=20):
        """Host maintenance metadata, never a plugin RPC or live process proof.

        The host supplies its current authenticated principal under a global
        Cordis service lease. `sdk_digest` is the environment receipt digest.
        Continue even on an empty page unless `next_after` is None.
        """
        require_principal(principal, ('platform:admin',))
        service_binding = current_service_binding()
        if service_binding is None:
            raise PermissionError('trusted_audit_replay_service_required')
        key, (_, owner, _), consumer = service_binding._binding
        if key != 'audit_receipts' or consumer is not None or owner.service.exports.get(key) is not self:
            raise PermissionError('trusted_audit_replay_service_required')
        with self._lock:
            authority = self._authority
        if authority is None:
            raise ValueError('audit_replay_identity_registry_not_initialized')
        return authority._maintenance_recovery_identity_page(after=after, limit=limit)

    def recover_pending(self, *, installations=20, limit=20, deadline=None):
        """Host maintenance only; round-robin pages survive empty and failed sources."""
        if not self._recovery_lock.acquire(blocking=False):
            return {'recorded': 0, 'failed': 0, 'busy': True}
        try:
            deadline = time.monotonic()+5 if deadline is None else deadline
            if type(installations) is not int or not 1 <= installations <= 100:
                raise ValueError('invalid_audit_receipt_limit')
            recorded = failed = 0
            for _ in range(installations):
                if time.monotonic() >= deadline: break
                # Advance only for the installation actually attempted. If it
                # exhausts this deadline, the next tick starts with its successor.
                page = self.authority.recovery_page(after=self._recovery_after, limit=1)
                if not page['items']:
                    self._recovery_after = 0
                    break
                installation = page['items'][0]
                self._recovery_after = page['next_after'] or 0
                if 'execution' in json.loads(installation.descriptor):
                    try:
                        result = self.authority.recover_process(installation, limit=limit, deadline=deadline)
                        recorded += result['recorded']
                    except (ValueError, PermissionError, OSError, TimeoutError, sqlite3.Error):
                        failed += 1
                if page['next_after'] is None: break
            return {'recorded': recorded, 'failed': failed, 'busy': False}
        finally:
            self._recovery_lock.release()
