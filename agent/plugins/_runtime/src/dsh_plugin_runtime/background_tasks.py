"""Public background control bridge and parent-only per-run write authority.

The worker's request marker is descriptive, never a grant or trusted identity.
"""
from contextlib import contextmanager
from contextvars import ContextVar
import re
import sqlite3
import time
import threading
import uuid
from .background_leases import RunWriteLeases
from .host import Principal,require_principal
from .public_services import require_service_declaration

_CONTINUATION_SECONDS = 600
_LONG_CONTINUATION_SECONDS = 900


def _continuation_limit(contract):
    if contract.get('long_running') is True and 'stepwise' not in contract:
        return _LONG_CONTINUATION_SECONDS
    return _CONTINUATION_SECONDS


class AuthorityReadBusy(sqlite3.OperationalError):
    """Trusted authority read contention; not a revoked grant or permission."""
    def __init__(self):
        super().__init__('authority read lock busy')
        self.sqlite_errorcode = sqlite3.SQLITE_BUSY


active_background=ContextVar('trusted_background_run',default=None)
BACKGROUND_ERRORS=frozenset({'background_run_required','invalid_background_request','background_revoked',
    'background_write_busy','background_write_limit','invalid_background_receipt','background_unknown_lease',
    'background_receipt_conflict','background_processing_active','background_recovery_requires_revoke','invalid_background_recovery','background_callback_limit','background_cleanup_pending',
    'background_revision_conflict','background_task_not_found','background_store_busy','background_unavailable'})


def external_occurrence_facts(value):
    """Bounded official occurrence projection; identity is never a wire field.

    The signed workspace gateway verifies the official history and whole message
    first. This validator cannot turn an arbitrary plugin message into evidence.
    """
    if (not isinstance(value,dict) or set(value)!={'session_id','message_id','message_hash','members'}
        or any(not isinstance(value[k],str) or not value[k] or len(value[k])>200
               or any(ord(c)<32 for c in value[k]) for k in ('session_id','message_id'))
        or not isinstance(value['message_hash'],str) or not re.fullmatch('[a-f0-9]{64}',value['message_hash'])
        or not isinstance(value['members'],list) or not 1<=len(value['members'])<=32):
        raise ValueError('invalid_background_request')
    members=[];seen=set()
    for member in value['members']:
        if (not isinstance(member,dict) or set(member)!={'scheduleId','scheduledAt'}
            or not isinstance(member['scheduleId'],str) or not member['scheduleId']
            or len(member['scheduleId'])>200 or any(ord(c)<32 for c in member['scheduleId'])
            or member['scheduleId'] in seen or type(member['scheduledAt']) is not int
            or not 0<=member['scheduledAt']<=8640000000000000):raise ValueError('invalid_background_request')
        seen.add(member['scheduleId']);members.append(dict(member))
    return dict(value,members=sorted(members,key=lambda m:m['scheduleId']))


def background_tasks(context,payload,principal):
    require_principal(principal)
    service=context.services.get('background_tasks')
    if service is None:raise ValueError('background_unavailable')
    if callable(getattr(service,'request',None)) and getattr(service,'name',None)=='background_tasks':
        return service.invoke(payload,principal)
    require_service_declaration(context.manifest.metadata,'background_tasks')
    return service.invoke(payload,principal,plugin_id=context.plugin_id,run=active_background.get())


@contextmanager
def background_scope(run):
    if not isinstance(run,BackgroundRun):raise PermissionError('background_run_required')
    token=active_background.set(run)
    try:yield run
    finally:active_background.reset(token)


def continuation_contract(metadata):
    """A trusted manifest projection; never accepted from worker arguments."""
    hosting = metadata.get('hosting', {})
    value = hosting.get('continuation')
    if value is None:return None
    fields = {'execute_action','cancel_action','status_action','run_id_field','permissions','services','seconds'}
    if not isinstance(value,dict) or set(value) not in (fields,fields|{'stepwise'},fields|{'long_running'}):
        raise ValueError('invalid_background_declaration')
    if 'long_running' in value and value['long_running'] is not True:
        raise ValueError('invalid_background_declaration')
    if 'stepwise' in value:
        steps=value['stepwise']
        if (not isinstance(steps,dict) or set(steps)!={'max_steps','seconds'}
            or type(steps['max_steps']) is not int or not 1<=steps['max_steps']<=65536
            or type(steps['seconds']) is not int or not 1<=steps['seconds']<=86400):
            raise ValueError('invalid_background_declaration')
    actions = metadata.get('actions', [])
    for key in ('execute_action','cancel_action','status_action'):
        if not isinstance(value[key],str) or value[key] not in actions:raise ValueError('invalid_background_declaration')
    if len({value[k] for k in ('execute_action','cancel_action','status_action')}) != 3:raise ValueError('invalid_background_declaration')
    if not isinstance(value['run_id_field'],str) or not re.fullmatch('[a-z][a-z_]{0,39}',value['run_id_field']):raise ValueError('invalid_background_declaration')
    rights,services = value['permissions'],value['services']
    if (not isinstance(rights,list) or not rights or any(not isinstance(item,str) for item in rights) or len(rights)!=len(set(rights))
        or not set(rights).issubset({'platform:admin','resource:query','task:run'})
        or not isinstance(services,list) or not services or any(not isinstance(item,str) for item in services) or len(services)!=len(set(services))
        or any(not isinstance(item,str) or not re.fullmatch('[a-z][a-z_]{0,63}',item) for item in services)
        or 'background_tasks' not in services or type(value['seconds']) is not int
        or not 1<=value['seconds']<=_continuation_limit(value)):
        raise ValueError('invalid_background_declaration')
    if hosting.get('background_actions',{}).get(value['execute_action']) != {'permissions':rights,'services':services}:
        raise ValueError('invalid_background_declaration')
    from .public_services import require_service_declaration
    for service in services:require_service_declaration(metadata,service)
    return dict(value,permissions=list(rights),services=list(services),
                **({'stepwise':dict(value['stepwise'])} if 'stepwise' in value else {}))


class BackgroundRun:
    def __init__(self,*,plugin_id,action,principal,artifact_digest,services,check,persist,seconds,epoch=0,continuation=None):
        continued = continuation is not None
        allowed = set(continuation['permissions']) if continued else {'resource:query','task:run'}
        if (not isinstance(principal,Principal) or not principal.permissions or not principal.permissions.issubset(allowed)):
            raise PermissionError('invalid_background_permissions')
        if not isinstance(artifact_digest,str) or not re.fullmatch('[a-f0-9]{64}',artifact_digest):
            raise ValueError('invalid_background_artifact')
        if continued and (principal.permissions != frozenset(continuation['permissions'])
            or set(services) != set(continuation['services']) or action != continuation['execute_action'] or seconds != continuation['seconds']):
            raise PermissionError('invalid_background_permissions')
        limit = _continuation_limit(continuation) if continued else 120
        if type(seconds) is not int or not 1<=seconds<=limit:raise ValueError('invalid_background_limits')
        if not callable(check) or not isinstance(plugin_id,str) or not plugin_id or not isinstance(action,str) or not action:
            raise ValueError('invalid_background_binding')
        self.plugin_id,self.action,self.principal=plugin_id,action,principal
        self.artifact_digest,self.services=artifact_digest,frozenset(services)
        self.run_id=uuid.uuid4().hex;self.deadline=time.monotonic()+seconds;self._check=check
        self._deferred=set();self._callback_lock=threading.Lock()
        # A continuous research run persists each successful page. Keep ordinary
        # and stepwise grants unchanged; only the trusted long-running contract
        # receives the already bounded lease implementation's larger allowance.
        max_writes=1024 if continued and continuation.get('long_running') is True else 64
        max_callbacks=4096 if continued and continuation.get('long_running') is True else 256
        self.leases=RunWriteLeases(check=self.check,persist=persist,grant_epoch=epoch,
                                   max_writes=max_writes,max_callbacks=max_callbacks)

    def check(self):
        if self.leases.cancel.is_set():raise ValueError('background_revoked')
        if time.monotonic()>=self.deadline:
            self.leases.cancel.set();raise ValueError('request_timeout')
        try:self._check()
        except AuthorityReadBusy:
            raise
        except Exception:
            self.leases.cancel.set();raise

    def validate(self,plugin_id,principal,operation,payload,artifact_digest):
        if (plugin_id!=self.plugin_id or principal!=self.principal or operation!='invoke'
            or payload.get('action')!=self.action or artifact_digest!=self.artifact_digest):
            raise PermissionError('background_scope_mismatch')
        self.check()

    @contextmanager
    def callback(self,name,payload):
        if name=='background_tasks':
            if payload.get('action') not in ('write_begin','write_end','continuation_checkpoint'):raise PermissionError('background_scope_mismatch')
            if payload.get('action')!='write_end':self.check()
            yield;return
        if name not in self.services:raise PermissionError('background_service_not_granted')
        if name=='plugin_calls' and payload.get('operation')!='query':
            raise PermissionError('background_scope_mismatch')
        callback_id=self.leases.callback_begin()
        # The marker authorizes only this worker/action/artifact. A declared
        # public service may call another worker under the same actual Principal,
        # deadline and cancellation, but must not pass that worker our marker.
        from .execution_scope import execution_scope
        token=active_background.set(None)
        try:
            with execution_scope(deadline=self.deadline,cancel_event=self.leases.cancel):
                yield callback_id
        except Exception as exc:
            if str(exc)=='peer_cleanup_pending':
                # A nested call returning is not proof its physical work ended.
                # Only a trusted settler with exit evidence may release this slot.
                self.defer_callback(callback_id)
                self.leases.cancel.set()
            raise
        finally:
            active_background.reset(token)
            with self._callback_lock:
                if callback_id not in self._deferred:self.leases.callback_end(callback_id)

    def defer_callback(self,callback_id):
        # The transporter takes ownership before starting external work.
        with self._callback_lock:self._deferred.add(callback_id)

    def settle_callback(self,callback_id,*,physically_settled):
        # An outer thread returning nested cleanup_pending is not exit proof.
        if not physically_settled:return
        with self._callback_lock:
            self.leases.callback_end(callback_id);self._deferred.discard(callback_id)

    def write_call(self,payload):
        if not isinstance(payload,dict):raise ValueError('invalid_background_request')
        if payload=={'action':'write_begin'}:return self.leases.write_begin()
        if set(payload)=={'action','lease_id','commit_outcome'} and payload['action']=='write_end':
            return self.leases.write_end(payload['lease_id'],payload['commit_outcome'])
        raise ValueError('invalid_background_request')


def is_background_request(context,action):
    marker=getattr(context,'background_run',None)
    return (isinstance(marker,dict) and set(marker)=={'run_id','action'} and marker['action']==action
        and isinstance(marker['run_id'],str) and re.fullmatch('[a-f0-9]{32}',marker['run_id']) is not None)
