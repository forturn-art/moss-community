"""Host-fixed, non-user notification transport; business and stores stay in plugins."""
from contextlib import contextmanager,nullcontext
from contextvars import ContextVar
import hashlib
import json
import re
import threading
from datetime import datetime

SOURCE='system-notification.source.v1'
RECEIVE='system-notification.receive.v1'
_KEY=object()
_CURRENT=ContextVar('system_notification_request',default=None)
_TRANSFER=ContextVar('system_notification_transfer',default=None)


def identifier(value):
    if type(value) is not str or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.:@/-]{0,159}',value):
        raise ValueError('invalid_notification_identifier')
    return value


def canonical(value):
    raw=json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False)
    if len(raw.encode())>65536:raise ValueError('notification_request_limit')
    return raw


def fingerprint(value):return hashlib.sha256(canonical(value).encode()).hexdigest()


def notification(value):
    fields={'notification_id','tenant_id','source_id','source_label','recipients','title','body','reference'}
    if type(value) is not dict or set(value)!=fields:raise ValueError('invalid_notification')
    for key in ('notification_id','tenant_id','source_id','reference'):identifier(value[key])
    if (type(value['recipients']) is not list or not 1<=len(value['recipients'])<=20
            or any(type(item) is not str for item in value['recipients'])
            or len(set(value['recipients']))!=len(value['recipients'])):raise ValueError('invalid_notification_recipients')
    for value_id in value['recipients']:identifier(value_id)
    for key,limit in (('source_label',80),('title',120),('body',2000)):
        text=value[key]
        if type(text) is not str or not text.strip() or len(text)>limit or '\x00' in text:raise ValueError('invalid_notification_text')
    canonical(value);return json.loads(canonical(value))


def _scope(value):
    fields={'tenant_id','recipients','source_id','source_label'}
    if type(value) is not dict or set(value)-fields-{'subscription'} or not fields<=set(value):raise ValueError('invalid_notification_scope')
    notification({**{k:value[k] for k in fields},'notification_id':'scope','title':'scope','body':'scope','reference':'scope'})
    return json.loads(canonical(value))


def receipt(value,row):
    """A durable per-recipient receipt, bound to the exact immutable content."""
    if type(value) is not dict or set(value)!={'notification_id','fingerprint','tenant_id','source_id','message_id','recipients'}:
        raise ValueError('invalid_notification_receipt')
    if any(value[k]!=row[k] for k in ('notification_id','tenant_id','source_id')) or value['fingerprint']!=fingerprint(row):
        raise ValueError('notification_receipt_mismatch')
    identifier(value['message_id'])
    if type(value['recipients']) is not list or len(value['recipients'])!=len(row['recipients']):raise ValueError('invalid_notification_receipt')
    for account,item in zip(row['recipients'],value['recipients']):
        if type(item) is not dict or set(item)!={'account_id','delivered_at','read_at'} or item['account_id']!=account:
            raise ValueError('invalid_notification_receipt')
        for key in ('delivered_at','read_at'):
            raw=item[key]
            if key=='read_at' and raw is None:continue
            if type(raw) is not str or len(raw)>40:raise ValueError('invalid_notification_receipt')
            try:
                if datetime.fromisoformat(raw).tzinfo is None:raise ValueError()
            except ValueError:raise ValueError('invalid_notification_receipt') from None
    return json.loads(canonical(value))


class _Request:
    __slots__=('raw',)
    def __init__(self,value,*,key=None):
        if key is not _KEY:raise TypeError('trusted_notification_required')
        object.__setattr__(self,'raw',canonical(value))
    def __setattr__(self,*args):raise TypeError('notification_request_immutable')
    def __reduce__(self):raise TypeError('notification_request_not_serializable')


@contextmanager
def _worker_notification(context,value,validate):
    proof=_Request(value,key=_KEY);token=_CURRENT.set((context,proof,threading.get_ident(),validate))
    try:yield proof
    finally:_CURRENT.reset(token)


def require_notification_request(context,proof):
    current=_CURRENT.get()
    if (type(proof) is not _Request or current is None
            or current[:3]!=(context,proof,threading.get_ident())):raise PermissionError('trusted_notification_required')
    return json.loads(proof.raw)


def validate_notification_recipients(context,proof):
    packet=require_notification_request(context,proof)
    if packet['role']!='receive' or _CURRENT.get()[3]()!={'valid':True}:
        raise PermissionError('notification_recipient_unavailable')


class NotificationBinding:
    """Trusted supervisor capability: pinned process, artifact, scope and generation."""
    def __init__(self,process,scope,role,*,key=None,artifact=None,recipient_validator=None):
        if key is not _KEY:raise TypeError('trusted_notification_binding_required')
        self.process=process;self.handle=process.handle;self.scope=_scope(scope);self.role=role
        self.artifact=artifact;self.validator=recipient_validator;self._validate=None;self._lease=None

    @classmethod
    def from_process(cls,process,*,role,expected_artifact,scope,recipient_validator=None):
        from .process_transport import ProcessPlugin
        from .public_services import parse_interfaces
        if (type(process) is not ProcessPlugin or role not in ('source','receive')
                or type(expected_artifact) is not str or not re.fullmatch('[0-9a-f]{64}',expected_artifact)):
            raise PermissionError('fixed_notification_process_required')
        interface=SOURCE if role=='source' else RECEIVE
        if interface not in (parse_interfaces(process.context.manifest.metadata) or {}).get('provides',()):
            raise PermissionError('notification_interface_not_declared')
        if role=='receive' and not callable(recipient_validator):raise PermissionError('notification_recipient_validator_required')
        result=cls(process,scope,role,key=_KEY,artifact=expected_artifact,recipient_validator=recipient_validator)
        if role=='source' and scope['source_id']!=process.context.plugin_id:raise PermissionError('notification_source_mismatch')
        result.require(process);return result

    @classmethod
    def from_host(cls,host,*,plugin_id,role,expected_artifact,scope,recipient_validator=None):
        from .cordis_host import CordisHostFacade
        from .development_sources import manifest_source_snapshot
        if type(host) is not CordisHostFacade or plugin_id not in host.manifests:raise PermissionError('trusted_notification_host_required')
        executor=host.executor
        with executor._condition:
            owner=executor._instances.get(plugin_id)
            if not executor._service_live(owner):raise PermissionError('notification_plugin_unavailable')
            process=owner.service;source=manifest_source_snapshot(host.current_manifest(plugin_id).metadata)
            if source!=owner.source_snapshot:raise PermissionError('notification_source_mismatch')
            binding=('system_notification',(plugin_id,owner,owner.authorization_generation),None)
            result=cls.from_process(process,role=role,expected_artifact=expected_artifact,scope=scope,recipient_validator=recipient_validator)
        def validate():
            with executor._condition:
                executor._check_service_binding(binding)
                if owner.service is not process or owner.source_snapshot!=source:raise PermissionError('notification_source_mismatch')
        result._validate=validate;result._lease=lambda:executor._service_lease(binding)
        result.require(process);return result

    def require(self,process):
        if (process is not self.process or process.handle is None or process.handle is not self.handle
                or process.health().get('state')!='ready' or process.health().get('loaded_artifact_digest')!=self.artifact
                or process.handle.process.poll() is not None):raise PermissionError('notification_generation_expired')
        if self._validate is not None:
            try:self._validate()
            except RuntimeError as error:raise PermissionError('notification_generation_expired') from error

    def callback(self,frame):
        self.require(self.process)
        if (self.role!='receive' or frame.get('service')!='system_notification_recipients'
                or frame.get('payload')!={} or 'cancel_control' in frame or 'rpc_lane' in frame):
            raise PermissionError('notification_services_forbidden')
        transfer=_TRANSFER.get()
        def check_source():
            if transfer is not None:
                source,receiver,thread=transfer
                if receiver is not self or thread!=threading.get_ident():raise PermissionError('notification_source_mismatch')
                source.require(source.process)
        check_source()
        valid=self.validator(self.scope['tenant_id'],list(self.scope['recipients'])) is True
        check_source()
        self.require(self.process)
        from .execution_scope import require_execution_active
        require_execution_active()
        if not valid:raise PermissionError('notification_recipient_unavailable')
        return {'valid':True}

    @contextmanager
    def lease(self):
        try:
            with self._lease() if self._lease else nullcontext():
                self.require(self.process)
                yield
        except RuntimeError as error:
            if str(error) in ('provider_generation_expired','consumer_generation_expired'):
                raise PermissionError('notification_generation_expired') from error
            raise

    def exchange(self,request,*,cancel_event=None):
        if type(request) is not dict or request.get('action') not in (('pending','ack') if self.role=='source' else ('deliver','receipt')):
            raise ValueError('invalid_notification_operation')
        value={'role':self.role,'scope':self.scope,'request':request};canonical(value)
        with self.lease():
            result=self.process._request('system_notification',value,cancel_event=cancel_event,notification_authorization=self)
            self.require(self.process);return result


def relay(source,receiver,*,limit=20,cancel_event=None):
    """Bounded transport only. No risk rules, user impersonation or private storage."""
    if type(source) is not NotificationBinding or type(receiver) is not NotificationBinding:
        raise PermissionError('trusted_notification_binding_required')
    if source.role!='source' or receiver.role!='receive' or any(source.scope[k]!=receiver.scope[k] for k in ('tenant_id','source_id','source_label','recipients')):
        raise PermissionError('notification_binding_scope_mismatch')
    if type(limit) is not int or not 1<=limit<=20:raise ValueError('invalid_notification_limit')
    page=source.exchange({'action':'pending','limit':limit},cancel_event=cancel_event)
    if type(page) is not dict or set(page)!={'items'} or type(page['items']) is not list or len(page['items'])>limit:raise ValueError('invalid_notification_page')
    delivered=0
    for raw in page['items']:
        row=notification(raw)
        if any(row[k]!=source.scope[k] for k in ('tenant_id','source_id','source_label','recipients')):raise PermissionError('notification_scope_mismatch')
        with source.lease():
            source.require(source.process)
            token=_TRANSFER.set((source,receiver,threading.get_ident()))
            try:
                digest=fingerprint(row)
                delivered_receipt=receiver.exchange({'action':'receipt','notification_id':row['notification_id'],'fingerprint':digest},cancel_event=cancel_event)
                if delivered_receipt is None:delivered_receipt=receiver.exchange({'action':'deliver','notification':row},cancel_event=cancel_event)
                checked=receipt(delivered_receipt,row)
                source.require(source.process)
                source.exchange({'action':'ack','receipt':checked},cancel_event=cancel_event);delivered+=1
            finally:_TRANSFER.reset(token)
    return {'delivered':delivered}
