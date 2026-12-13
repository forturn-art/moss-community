"""Host-owned fixed audit delivery; no user, peer RPC or lifecycle grant.

The parent alone retains a binding to a live approved ProcessPlugin. A worker
receives a typed, request-local delivery and acknowledges only after its commit.
Cordis composition reuses the existing generation lease and physical teardown.
"""
from contextlib import contextmanager, nullcontext
from contextvars import ContextVar
import hashlib
import json
import re
import threading

INTERFACE='security.audit.ingest.v1'
_KEY=object()
_CURRENT=ContextVar('audit_delivery',default=None)
_SOURCES=frozenset({'authenticated','anonymous_login_failure','platform_system'})


def _encoded(payload):
    if type(payload) is dict and payload=={'check':'durable'}:
        return '{"check":"durable"}'
    if (type(payload) is not dict or set(payload)!={'source','facts'} or payload['source'] not in _SOURCES
            or type(payload['facts']) is not dict or not payload['facts'].get('event_id')
            or any(type(k) is not str or type(v) is not str for k,v in payload['facts'].items())):
        raise ValueError('invalid_audit_delivery')
    raw=json.dumps(payload,sort_keys=True,ensure_ascii=False,separators=(',',':'),allow_nan=False)
    if len(raw.encode())>65536:raise ValueError('audit_delivery_limit')
    return raw


class _Delivery:
    __slots__=('_raw',)
    def __init__(self,raw,*,key=None):
        if key is not _KEY:raise TypeError('trusted_audit_delivery_required')
        object.__setattr__(self,'_raw',raw)
    def __setattr__(self,name,value):raise TypeError('audit_delivery_immutable')
    def __reduce__(self):raise TypeError('audit_delivery_not_serializable')


@contextmanager
def _worker_delivery(context,payload):
    delivery=_Delivery(_encoded(payload),key=_KEY)
    token=_CURRENT.set((context,delivery,threading.get_ident()))
    try:yield delivery
    finally:_CURRENT.reset(token)


def require_audit_delivery(context,delivery):
    if type(delivery) is not _Delivery or _CURRENT.get()!=(context,delivery,threading.get_ident()):
        raise PermissionError('trusted_audit_delivery_required')
    return json.loads(delivery._raw)


def delivery_ack(context,delivery):
    value=require_audit_delivery(context,delivery)
    return {'recorded':True,'event_id':value['facts']['event_id'],
            'fingerprint':hashlib.sha256(delivery._raw.encode()).hexdigest()}


def readiness_ack(context,delivery,*,storage_version):
    if require_audit_delivery(context,delivery)!={'check':'durable'}:
        raise ValueError('invalid_audit_probe')
    if type(storage_version) is not str or not re.fullmatch('[A-Za-z0-9_.-]{1,80}',storage_version):
        raise ValueError('invalid_audit_storage_version')
    return {'ready':True,'storage_version':storage_version,
            'fingerprint':hashlib.sha256(delivery._raw.encode()).hexdigest()}


class AuditReceiverBinding:
    """Trusted-parent API. Never exported to Process services or user payloads."""
    def __init__(self,process,artifact,*,key=None,validate=None,lease=None):
        if key is not _KEY:raise TypeError('trusted_audit_receiver_binding_required')
        self._process=process;self._handle=process.handle;self._artifact=artifact
        self._validate=validate;self._lease=lease

    @classmethod
    def from_process(cls,process,*,expected_artifact):
        """Standalone trusted host: bind an already started fixed process only."""
        from .process_transport import ProcessPlugin
        from .public_services import parse_interfaces
        if type(process) is not ProcessPlugin or not isinstance(expected_artifact,str) or not re.fullmatch('[0-9a-f]{64}',expected_artifact):
            raise PermissionError('audit_fixed_receiver_required')
        if INTERFACE not in (parse_interfaces(process.context.manifest.metadata) or {}).get('provides',()):
            raise PermissionError('audit_receiver_not_declared')
        result=cls(process,expected_artifact,key=_KEY);result.require(process);return result

    @classmethod
    def from_host(cls,host,*,receiver_id,expected_artifact,source_runtime=False):
        """Bind the unique approved live Cordis receiver; never start/enable it.

        This SDK-internal composition uses the executor's existing instance,
        generation and service lease, rather than a second lifecycle registry.
        """
        from .cordis_host import CordisHostFacade
        from .public_services import parse_interfaces
        from .development_sources import manifest_source_snapshot
        if type(host) is not CordisHostFacade:raise PermissionError('trusted_audit_host_required')
        # Selection comes from the trusted deployment, never interface discovery
        # or the receiving worker's own reported digest.
        if type(receiver_id) is not str or receiver_id not in host.manifests:raise PermissionError('audit_receiver_unavailable')
        manifest=host.current_manifest(receiver_id)
        if INTERFACE not in (parse_interfaces(manifest.metadata) or {}).get('provides',()):raise PermissionError('audit_receiver_not_declared')
        owner_id=receiver_id;executor=host.executor
        with executor._condition:
            owner=executor._instances.get(owner_id)
            if not executor._service_live(owner):raise PermissionError('audit_receiver_unavailable')
            process=owner.service;generation=owner.authorization_generation
            source=manifest_source_snapshot(host.current_manifest(owner_id).metadata)
            if source!=owner.source_snapshot:raise PermissionError('audit_receiver_source_mismatch')
            binding=('audit_receiver',(owner_id,owner,generation),None)
            if source_runtime is True:
                expected_artifact=process.source_artifact_digest()
            result=cls.from_process(process,expected_artifact=expected_artifact)
        def validate():
            with executor._condition:
                executor._check_service_binding(binding)
                if owner.service is not process or owner.source_snapshot!=source:raise PermissionError('audit_receiver_source_mismatch')
        result._validate=validate;result._lease=lambda:executor._service_lease(binding)
        result.require(process);return result

    def require(self,process):
        if (process is not self._process or process.handle is None or process.handle is not self._handle
                or process.health().get('state')!='ready'
                or process.health().get('loaded_artifact_digest')!=self._artifact
                or process.handle.process.poll() is not None):
            raise PermissionError('audit_receiver_generation_expired')
        if self._validate is not None:
            try:self._validate()
            except RuntimeError as exc:
                from .host import HostError
                if isinstance(exc,HostError):raise
                raise PermissionError('audit_receiver_generation_expired') from exc

    def _exchange(self,payload,*,cancel_event=None):
        from .host import HostError
        try:
            with self._lease() if self._lease is not None else nullcontext():
                self.require(self._process)
                result=self._process._request('audit_receive',payload,cancel_event=cancel_event,
                    audit_receiver_authorization=self)
                self.require(self._process)
                return result
        except RuntimeError as exc:
            if isinstance(exc,HostError):raise
            raise PermissionError('audit_receiver_generation_expired') from exc

    @property
    def artifact_digest(self):
        self.require(self._process)
        return self._artifact

    def probe(self,*,cancel_event=None):
        payload={'check':'durable'}
        result=self._exchange(payload,cancel_event=cancel_event)
        if (type(result) is not dict or set(result)!={'ready','storage_version','fingerprint'}
                or result['ready'] is not True or type(result['storage_version']) is not str
                or not re.fullmatch('[A-Za-z0-9_.-]{1,80}',result['storage_version'])
                or result['fingerprint']!=hashlib.sha256(_encoded(payload).encode()).hexdigest()):
            raise ValueError('audit_receiver_storage_unavailable')
        return {'ready':True,'storage_version':result['storage_version']}

    def deliver(self,facts,*,source='authenticated',cancel_event=None):
        payload=json.loads(_encoded({'source':source,'facts':facts}))
        fingerprint=hashlib.sha256(_encoded(payload).encode()).hexdigest()
        result=self._exchange(payload,cancel_event=cancel_event)
        for reason in ('audit_delivery_content_conflict','invalid_audit_delivery'):
            if result=={'recorded':False,'error':reason}:
                raise ValueError(reason)
        expected={'recorded':True,'event_id':facts['event_id'],'fingerprint':fingerprint}
        if type(result) is not dict or result!=expected:raise ValueError('audit_receiver_ack_unconfirmed')
        return result
