"""Public backup.v1 contract. Providers own data consistency and restore scope."""
from __future__ import annotations
from dataclasses import dataclass
import threading
from contextlib import contextmanager
import time
from typing import Protocol
from .host import Principal, require_principal

BACKUP_API_VERSION = 1

@dataclass(frozen=True)
class BackupSubject(Principal):
    """Trusted actor plus separately authorized data scope; owners are never rewritten."""
    data_scope: str = 'account'


def backup_subject(principal, data_scope='account'):
    p = require_principal(principal)
    if data_scope not in ('account', 'tenant'):
        raise ValueError('invalid_backup_data_scope')
    if data_scope == 'tenant' and 'backup:tenant' not in p.permissions:
        raise PermissionError('backup_tenant_authorization_required')
    return BackupSubject(tenant_id=p.tenant_id, account_id=p.account_id,
        permissions=frozenset(p.permissions), client_context=p.client_context, data_scope=data_scope)


def describe_subject(principal):
    p = backup_subject(principal, getattr(principal, 'data_scope', 'account'))
    value = {'data_scope': p.data_scope, 'tenant_id': p.tenant_id}
    if p.data_scope == 'account':
        value['account_id'] = p.account_id
    return value


class BackupBudget:
    def __init__(self, max_bytes, timeout_seconds, cancelled):
        self.max_bytes = max_bytes
        self.deadline = time.monotonic() + timeout_seconds
        self.cancelled = cancelled
    def check(self, size=0):
        if self.cancelled.is_set():
            raise ValueError('cancelled')
        if time.monotonic() > self.deadline:
            raise TimeoutError('backup_deadline_exceeded')
        if size > self.max_bytes:
            raise ValueError('backup_quota_exceeded')


class BackupProvider(Protocol):
    target_id: str
    provider_version: str
    def describe(self, principal): ...
    def snapshot(self, principal, destination): ...
    def validate_restore(self, principal, staged, manifest): ...
    def restore(self, principal, staged, expected_revision): ...

class BackupClient:
    """Host-created facade; request arguments cannot choose another source."""
    def __init__(self, registry, plugin_id):
        self.__registry = registry
        self.__plugin_id = plugin_id
    def request(self, principal, *, policy_id, reason, idempotency_key):
        return self.__registry._request_for(self.__plugin_id, principal, policy_id=policy_id,
            reason=reason, idempotency_key=idempotency_key)
    def status(self, principal, job_id):
        return self.__registry._status_for(self.__plugin_id, principal, job_id)


class BackupRegistry:
    """One owned registry; external providers/stores remain explicitly borrowed."""
    def __init__(self):
        self.providers={};self.factories={};self._request=None;self._status=None
        self._lock=threading.RLock();self._closed=False;self._owned={};self._closed_owned=set()
        self._activity_lock=threading.Lock();self._activity_owned=()
    def _active(self):
        if self._closed:raise ValueError('provider_not_registered')
    def register_factory(self,plugin_id,factory):
        with self._lock:
            self._active()
            if plugin_id=='core':raise ValueError('invalid_core_provider')
            self.factories[plugin_id]=factory
    def bind_context(self,context):
        with self._lock:
            self._active();factory=self.factories.get(context.plugin_id)
            if factory:
                provider=factory(context)
                if provider.target_id!=context.plugin_id:raise PermissionError('backup_provider_source_mismatch')
                previous=self.providers.get(context.plugin_id)
                if previous is not provider and previous is not None and id(previous) in self._owned:
                    close=getattr(previous,'close',None)
                    if callable(close):close()
                    self._owned.pop(id(previous),None)
                self.providers[context.plugin_id]=provider;self._owned[id(provider)]=provider
                self._publish_activity()
    def register(self,context,provider):
        with self._lock:
            self._active()
            if context.plugin_id!=provider.target_id or provider.target_id=='core':raise PermissionError('backup_provider_source_mismatch')
            if provider.target_id in self.providers and self.providers[provider.target_id] is not provider:raise ValueError('backup_provider_already_registered')
            self.providers[provider.target_id]=provider  # caller-owned provider
    def register_core(self,provider):
        with self._lock:
            self._active()
            if provider.target_id!='core':raise ValueError('invalid_core_provider')
            self.providers['core']=provider;self._owned[id(provider)]=provider
            self._publish_activity()
    def bind_executor(self,execute,status=None):
        with self._lock:self._active();self._request=execute;self._status=status
    def client(self,plugin_id):
        with self._lock:self._active()
        return BackupClient(self,plugin_id)
    def request(self,context,principal,*,policy_id,reason,idempotency_key):raise PermissionError('backup_unbound_source')
    def _request_for(self,source,principal,*,policy_id,reason,idempotency_key):
        require_principal(principal)
        with self._lock:self._active();execute=self._request
        if not execute:raise ValueError('backup_plugin_unavailable')
        return execute(principal,policy_id,idempotency_key,reason,source_plugin=source)
    def _status_for(self,source,principal,job_id):
        require_principal(principal)
        with self._lock:self._active();status=self._status
        if not status:raise ValueError('backup_plugin_unavailable')
        result=status(principal,job_id)
        if result['source_plugin']!=source:raise PermissionError('cross_plugin_backup_forbidden')
        return result
    def _publish_activity(self):
        with self._activity_lock:self._activity_owned=tuple(self._owned.values())
    def provider_activity(self):
        # Registry close may wait for real handle IO/executor release. Status
        # readers must not take that lock, or executor.activity can deadlock.
        with self._activity_lock:owned=self._activity_owned
        return sum(value.provider_activity() for value in owned if callable(getattr(value,'provider_activity',None)))
    def close(self):
        with self._lock:
            self._closed=True
            for identity,value in self._owned.items():
                if identity in self._closed_owned:continue
                close=getattr(value,'close',None)
                if callable(close):close()
                self._closed_owned.add(identity)
            self.providers.clear();self.factories.clear();self._owned.clear();self._request=None;self._status=None
            self._publish_activity()


class BlockCipher:
    """Key supplied by the platform; never persisted in the backup directory."""
    def __init__(self, key):
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
        if len(key) != 32:
            raise ValueError('backup_key_required')
        self.aes = AESGCM(key)
        self._key = bytes(key)
        self._closed=False
    def encrypt(self, raw, binding):
        if self._closed:raise ValueError('backup_key_missing')
        nonce = __import__("secrets").token_bytes(12)
        return b'DSHB1' + nonce + self.aes.encrypt(nonce, raw, binding.encode())
    def decrypt(self, raw, binding):
        if self._closed:raise ValueError('backup_key_missing')
        try:
            if not raw.startswith(b'DSHB1'):
                raise ValueError()
            return self.aes.decrypt(raw[5:17], raw[17:], binding.encode())
        except Exception:
            raise ValueError('block_corrupt') from None


    def encrypt_file(self, source, destination, binding, *, check):
        """DSHB1 nonce/cipher/tag compatibility with bounded parent memory."""
        if self._closed:raise ValueError('backup_key_missing')
        from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
        from pathlib import Path
        nonce=__import__('secrets').token_bytes(12)
        encoder=Cipher(algorithms.AES(self._key),modes.GCM(nonce)).encryptor()
        encoder.authenticate_additional_data(binding.encode())
        target=Path(destination);temporary=target.with_name(target.name+'.partial')
        try:
            with Path(source).open('rb') as incoming, temporary.open('xb') as outgoing:
                check();outgoing.write(b'DSHB1'+nonce)
                while raw:=incoming.read(BACKUP_RPC_CHUNK):
                    check();outgoing.write(encoder.update(raw))
                outgoing.write(encoder.finalize());outgoing.write(encoder.tag);check()
            temporary.replace(target)
        except BaseException:
            temporary.unlink(missing_ok=True);raise

    def decrypt_file(self, source, destination, binding, *, check):
        """Never publish unauthenticated plaintext; remove partials on failure."""
        if self._closed:raise ValueError('backup_key_missing')
        from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
        from cryptography.exceptions import InvalidTag
        from pathlib import Path
        target=Path(destination);temporary=target.with_name(target.name+'.partial')
        try:
            with Path(source).open('rb') as incoming:
                check();header=incoming.read(17);incoming.seek(0,2);size=incoming.tell()
                if len(header)!=17 or header[:5]!=b'DSHB1' or size<33:raise ValueError('block_corrupt')
                incoming.seek(-16,2);tag=incoming.read(16)
                decoder=Cipher(algorithms.AES(self._key),modes.GCM(header[5:],tag)).decryptor()
                decoder.authenticate_additional_data(binding.encode());incoming.seek(17);remaining=size-33
                with temporary.open('xb') as outgoing:
                    while remaining:
                        check();raw=incoming.read(min(BACKUP_RPC_CHUNK,remaining))
                        if not raw:raise ValueError('block_corrupt')
                        outgoing.write(decoder.update(raw));remaining-=len(raw)
                    outgoing.write(decoder.finalize());check()
            temporary.replace(target)
        except BaseException as exc:
            temporary.unlink(missing_ok=True)
            if isinstance(exc,InvalidTag):raise ValueError('block_corrupt') from None
            raise


    def close(self):
        self._closed=True;self.aes=None;self._key=None


# Wire chunks deliberately differ from the unchanged 4MiB backup business blocks.
BACKUP_RPC_CHUNK = 256 * 1024
BACKUP_MAX_TRANSFER_BYTES = 100 * 1024**3
BACKUP_MAX_SECONDS = 3600
BACKUP_CRYPTO_OVERHEAD = 33



def backup_namespace(principal):
    import hashlib, json
    p = require_principal(principal)
    raw = json.dumps([p.tenant_id, p.account_id], ensure_ascii=False,
                     sort_keys=True, separators=(',', ':'), allow_nan=False)
    return hashlib.sha256(raw.encode()).hexdigest()


def _backup_relative(value):
    from pathlib import PurePosixPath
    if (not isinstance(value, str) or not value or '\\' in value
            or PurePosixPath(value).is_absolute() or '..' in PurePosixPath(value).parts
            or str(PurePosixPath(value)) != value or value.startswith('.wire-')):
        raise ValueError('invalid_backup_relative_name')
    return value


class BackupIdentityProvider:
    """Trusted platform identity resolver type; no credentials or stores exported."""
    def __call__(self,tenant,account):raise NotImplementedError


@contextmanager
def backup_service_scope(value,key):
    """Only the backup family's three finite root services, never a raw unwrap API."""
    from .public_services import _ServiceReference
    expected={'backup_registry':BackupRegistry,'backup_cipher':BlockCipher,'backup_identity':BackupIdentityProvider}
    if key not in expected:raise ValueError('provider_not_registered')
    if type(value) is _ServiceReference:
        if value._path or value._binding[0]!=key or value._binding[1][0]!='platform-background-backup':
            raise ValueError('provider_not_registered')
        with value._executor._service_lease(value._binding):
            target=value._executor._service_target(value._binding,())
            if not isinstance(target,expected[key]):raise ValueError('provider_not_registered')
            yield target
    else:
        # Explicit raw-host compatibility; managed refs can never fall through.
        if key=='backup_identity':valid=callable(value)
        else:valid=isinstance(value,expected[key])
        if not valid:raise ValueError('provider_not_registered')
        yield value


class _ManagedBackupClient:
    def __init__(self,reference,plugin_id):self._reference,self._plugin_id=reference,plugin_id
    def request(self,principal,*,policy_id,reason,idempotency_key):
        with backup_service_scope(self._reference,'backup_registry') as registry:
            return registry._request_for(self._plugin_id,principal,policy_id=policy_id,reason=reason,idempotency_key=idempotency_key)
    def status(self,principal,job_id):
        with backup_service_scope(self._reference,'backup_registry') as registry:
            return registry._status_for(self._plugin_id,principal,job_id)


class _ManagedBackupRegistry:
    def __init__(self,reference):self._reference=reference
    def client(self,plugin_id):
        consumer=self._reference._binding[2]
        if consumer is not None and plugin_id!=consumer[0]:
            raise PermissionError('backup_provider_source_mismatch')
        with backup_service_scope(self._reference,'backup_registry'):pass
        return _ManagedBackupClient(self._reference,plugin_id)
    def bind_context(self,context):
        with backup_service_scope(self._reference,'backup_registry') as registry:return registry.bind_context(context)


def backup_registry(value):
    if isinstance(value,BackupRegistry):return value
    with backup_service_scope(value,'backup_registry'):pass
    return _ManagedBackupRegistry(value)


class BackupTransferSession:
    """Parent-only request-local transfers; no paths/keys/authority cross the pipe."""
    def __init__(self, context, principal, cancel, deadline):
        import tempfile,math
        if type(deadline) not in (int,float) or not math.isfinite(deadline):raise ValueError('backup_budget_unavailable')
        deadline=min(deadline,time.monotonic()+BACKUP_MAX_SECONDS)
        self.ledger={}
        self.context, self.actor, self.cancel, self.deadline = context, principal, cancel, deadline
        self.root = tempfile.TemporaryDirectory(prefix='dsh-backup-transfer-')
        self.handles = {}
        self.released = set()
        self._lock=threading.RLock();self._closing=False;self._closed=False
        self._resources={}
        self._targets={}

    def close(self):
        # Reject new calls immediately; the lock waits for physical callbacks.
        self._closing=True
        with self._lock:
            if self._closed:return
            self.root.cleanup()  # cleanup failure retains handles and leases
            self.handles.clear();self._closed=True
            for binding,resource in self._resources.values():resource.release()
            self._resources.clear()

    def _cancel_resource(self,resource):
        self.cancel.set()
        self.close()

    def _retain(self, key):
        from .public_services import _ServiceReference, current_service_binding
        # A trusted raw-host supply was type-checked by backup_service_scope.
        # Its outer scheduler lease is not a lease for this transfer key.
        if type(self.context.services.get(key)) is not _ServiceReference:
            return
        binding=current_service_binding()
        if (binding is None or binding._binding[0]!=key or
                key not in ('backup_registry','backup_cipher') or binding._binding[1][0]!='platform-background-backup'):
            raise ValueError('provider_not_registered')
        if key not in self._resources:self._resources[key]=(binding,binding.retain(self._cancel_resource))

    def _check_resources(self):
        from .public_services import current_service_binding
        current=current_service_binding()
        def identity(binding):
            if binding is None:return None
            _,(owner_id,owner,generation),consumer=binding._binding
            return (binding._executor,owner_id,id(owner),id(generation),
                None if consumer is None else (consumer[0],id(consumer[1]),id(consumer[2])))
        for binding,resource in self._resources.values():
            if identity(current)!=identity(binding):raise RuntimeError('resource_binding_mismatch')
            # Distinct keys remain distinct: re-enter the original signing key.
            with binding._executor._service_lease(binding._binding):resource.check(current_service_binding())

    def _check(self, principal):
        import math
        if self._closing or self._closed:raise ValueError('backup_transfer_closed')
        p = require_principal(principal, {'platform:admin'})
        if (p.tenant_id, p.account_id) != (self.actor.tenant_id, self.actor.account_id):
            raise PermissionError('backup_handle_forbidden')
        if self.cancel.is_set(): raise ValueError('cancelled')
        if time.monotonic() >= self.deadline: raise TimeoutError('backup_deadline_exceeded')
        lookup = self.context.services.get('backup_identity')
        if not callable(lookup): raise PermissionError('backup_authority_unavailable')
        with backup_service_scope(lookup,'backup_identity') as identity:
            live = identity(p.tenant_id, p.account_id)
        try:require_principal(live, {'platform:admin'})
        except PermissionError:raise PermissionError('backup_authority_revoked') from None
        if (live.tenant_id, live.account_id) != (p.tenant_id, p.account_id):
            raise PermissionError('backup_authority_revoked')
        return live

    def _provider(self, target, principal):
        from types import SimpleNamespace
        registry = self._targets.get('backup_registry')
        if not isinstance(registry, BackupRegistry): raise ValueError('provider_not_registered')
        if target != 'core':
            access = self.context.services.get('plugin_access')
            if access is None or not access.check(target, principal):
                raise PermissionError('backup_target_disabled')
        if target not in registry.providers and target in registry.factories:
            registry.bind_context(SimpleNamespace(plugin_id=target))
        provider = registry.providers.get(target)
        if provider is None: raise ValueError('provider_not_registered')
        # Re-resolve the approved factory on every operation to recheck its plan.
        if target in registry.factories:
            current = registry.factories[target](SimpleNamespace(plugin_id=target))
            try:
                if (getattr(current,'digest',None),getattr(current,'scope_id',None)) != (getattr(provider,'digest',None),getattr(provider,'scope_id',None)):
                    raise PermissionError('backup_plan_changed')
            finally:
                if current is not provider and callable(getattr(current,'close',None)):current.close()
        if not provider.describe(principal).get('ready'): raise ValueError('provider_not_ready')
        return provider

    def _new(self, **value):
        import secrets,math
        from pathlib import Path
        if self.handles:raise ValueError('backup_transfer_busy')
        business=value.get('max_bytes',BACKUP_MAX_TRANSFER_BYTES)
        if type(business) not in (int,float) or not math.isfinite(business) or not 1<=business<=BACKUP_MAX_TRANSFER_BYTES:
            raise ValueError('invalid_backup_budget')
        maximum=value.pop('transfer_max_bytes',BACKUP_MAX_TRANSFER_BYTES)
        seconds=value.pop('transfer_seconds',BACKUP_MAX_SECONDS)
        if (type(maximum) is not int or not 1<=maximum<=BACKUP_MAX_TRANSFER_BYTES
                or type(seconds) not in (int,float) or not math.isfinite(seconds) or not 0<seconds<=BACKUP_MAX_SECONDS):
            raise ValueError('invalid_backup_budget')
        self._retain(value['service'])
        handle=secrets.token_urlsafe(32);root=Path(self.root.name)/handle;root.mkdir()
        value.update(root=root,transfer_max_bytes=maximum,limit_deadline=min(self.deadline,time.monotonic()+seconds),
                     input_bytes=0,output_bytes=0,read_offsets={})
        self.handles[handle]=value
        return handle,value

    def _reserve_output(self,item,size):
        self._charge(item,'output',size,commit=False)
        overhead=BACKUP_CRYPTO_OVERHEAD if item['service']=='backup_cipher' and item['purpose']=='encrypt' else 0
        key=(item['service'],item['purpose'],'generated');amount=max(0,size-overhead)
        if self.ledger.get(key,0)+amount>BACKUP_MAX_TRANSFER_BYTES:raise ValueError('backup_transfer_quota_exceeded')
        overhead_key=(*key,'overhead')
        if self.ledger.get(overhead_key,0)+size-amount>BACKUP_MAX_TRANSFER_BYTES+BACKUP_CRYPTO_OVERHEAD:raise ValueError('backup_transfer_quota_exceeded')
        self.ledger[key]=self.ledger.get(key,0)+amount
        self.ledger[overhead_key]=self.ledger.get(overhead_key,0)+size-amount

    def _item_check(self,item):
        if self.cancel.is_set():raise ValueError('cancelled')
        if time.monotonic()>=min(self.deadline,item['limit_deadline']):raise TimeoutError('backup_deadline_exceeded')

    def _charge(self,item,direction,size,*,commit=True):
        self._item_check(item)
        old=item[direction+'_bytes'];new=old+size
        overhead=BACKUP_CRYPTO_OVERHEAD if (item['service']=='backup_cipher' and
            ((item['purpose']=='encrypt' and direction=='output') or (item['purpose']=='decrypt' and direction=='input'))) else 0
        if new>item['transfer_max_bytes']+overhead:raise ValueError('backup_transfer_quota_exceeded')
        key=(item['service'],item['purpose'],direction)
        delta=max(0,new-overhead)-max(0,old-overhead)
        if self.ledger.get(key,0)+delta>BACKUP_MAX_TRANSFER_BYTES:raise ValueError('backup_transfer_quota_exceeded')
        overhead_delta=(new-old)-delta;overhead_key=(*key,'overhead')
        if self.ledger.get(overhead_key,0)+overhead_delta>BACKUP_MAX_TRANSFER_BYTES+BACKUP_CRYPTO_OVERHEAD:raise ValueError('backup_transfer_quota_exceeded')
        if commit:
            item[direction+'_bytes']=new;self.ledger[key]=self.ledger.get(key,0)+delta
            self.ledger[overhead_key]=self.ledger.get(overhead_key,0)+overhead_delta

    def _hash(self,path,item):
        import hashlib
        sha = hashlib.sha256()
        with path.open('rb') as stream:
            while raw := stream.read(BACKUP_RPC_CHUNK):
                self._item_check(item);sha.update(raw)
        return sha.hexdigest()

    def call(self, service, payload, principal):
        with self._lock:
            if self._closing or self._closed:raise ValueError('backup_transfer_closed')
            value=self.context.services.get(service);result=None
            try:
                with backup_service_scope(value,service) as target:
                    self._check_resources()
                    self._targets[service]=target
                    result=self._call(service,payload,principal)
                return result
            except RuntimeError as error:
                # A definitely returned restore remains committed when the lease
                # exit observes late cancellation. Never replay unknown results.
                item=self.handles.get(payload.get('handle'),{})
                if (service=='backup_registry' and payload.get('action')=='restore'
                        and item.get('restored') and isinstance(result,dict)
                        and str(error) in {'request_cancelled','request_timeout','provider_generation_expired','consumer_generation_expired'}):return result
                raise
            finally:self._targets.pop(service,None)

    def _call(self, service, payload, principal):
        import base64, json, math, re
        from pathlib import Path
        p = self._check(principal)
        action = payload.get('action')
        if service == 'backup_registry' and action == 'describe':
            target = payload.get('provider_id')
            subject = backup_subject(p, payload.get('data_scope', 'account'))
            return self._provider(target, subject).describe(subject)
        if service == 'backup_registry' and action == 'list':
            registry = self._targets['backup_registry']
            # IDs only; no metadata or unbounded directory is sent by this endpoint.
            ids = sorted(set(registry.providers) | set(registry.factories))
            offset = payload.get('offset', 0)
            if type(offset) is not int or offset < 0: raise ValueError('invalid_backup_offset')
            return {'items': ids[offset:offset+100], 'next_offset': offset+100 if offset+100<len(ids) else None}
        if service == 'backup_registry' and action in ('revision', 'open_snapshot', 'open_restore'):
            target = payload.get('provider_id')
            subject = backup_subject(p, payload.get('data_scope', 'account'))
            provider = self._provider(target, subject)
            if action == 'revision':
                return {'revision': (provider.restore_revision(subject) if payload.get('restore') else provider.current_revision(subject))}
            control=None
            if action=='open_restore':
                if set(payload)-{'action','provider_id','data_scope','control','max_bytes','timeout_seconds','transfer_max_bytes'}:
                    raise ValueError('backup_control_invalid')
                info=provider.describe(subject)
                expected={key:info.get(key) for key in ('provider_version','scope')}
                if any(type(value) is not str or not value for value in expected.values()):raise ValueError('backup_provider_metadata_invalid')
                supplied=payload.get('control',{})
                if type(supplied) is not dict or (supplied and set(supplied)!=set(expected)):
                    raise ValueError('backup_control_invalid')
                if supplied and any(type(supplied[key]) is not str or len(supplied[key])>len(expected[key]) or supplied[key]!=expected[key] for key in expected):
                    raise ValueError('provider_version_mismatch')
                control=expected
            handle, item = self._new(service=service, provider_id=target, subject=subject,
                                     purpose=action, sealed=False, provider=provider,control=control,files={},
                                     max_bytes=payload.get('max_bytes',BACKUP_MAX_TRANSFER_BYTES),
                                     timeout_seconds=payload.get('timeout_seconds',BACKUP_MAX_SECONDS),
                                     transfer_max_bytes=payload.get('transfer_max_bytes',BACKUP_MAX_TRANSFER_BYTES),
                                     transfer_seconds=payload.get('timeout_seconds',BACKUP_MAX_SECONDS))
            if action == 'open_snapshot':
                maximum=item['max_bytes'];seconds=item['timeout_seconds']
                if (type(maximum) not in (int,float) or not 0<maximum<=BACKUP_MAX_TRANSFER_BYTES or not math.isfinite(maximum)
                        or type(seconds) not in (int,float) or not 0<seconds<=BACKUP_MAX_SECONDS or not math.isfinite(seconds)):
                    raise ValueError('invalid_backup_budget')
                budget = BackupBudget(maximum, min(seconds,max(0, self.deadline-time.monotonic())), self.cancel)
                fn = provider.protection_snapshot_with_limits if payload.get('protection') else provider.snapshot_with_limits
                result = fn(subject, item['root'], budget)
                files = []
                for name in result['files']:
                    path = item['root'] / _backup_relative(name)
                    if path.is_symlink() or not path.is_file(): raise ValueError('backup_snapshot_invalid')
                    files.append({'name': name, 'size': path.stat().st_size, 'sha256': self._hash(path,item)})
                metadata = item['root'] / '.wire-metadata'
                file_bytes=sum(row['size'] for row in files);session=self
                with metadata.open('w',encoding='utf-8') as stream:
                    class CheckedWriter:
                        written=0
                        def write(writer,text):
                            writer.written+=len(text.encode('utf-8'))
                            session._charge(item,'output',file_bytes+writer.written,commit=False)
                            return stream.write(text)
                    json.dump({'result':result,'files':files},CheckedWriter(),ensure_ascii=False,separators=(',',':'),allow_nan=False)
                produced=metadata.stat().st_size+file_bytes
                self._reserve_output(item,produced)
                item.update(sealed=True, files={row['name']: row for row in files})
                return {'handle':handle, 'metadata_bytes': metadata.stat().st_size,
                        'metadata_sha256': self._hash(metadata,item), 'file_count':len(files)}
            seconds=item['timeout_seconds']
            if type(seconds) not in (int,float) or not 0<seconds<=BACKUP_MAX_SECONDS or not math.isfinite(seconds):raise ValueError('invalid_backup_budget')
            return {'handle': handle}
        if service == 'backup_cipher' and action == 'begin':
            binding = payload.get('binding')
            namespace = backup_namespace(p)
            # Exact original block/manifest/deletion AAD forms only.
            suffix = binding[len(namespace)+1:] if isinstance(binding,str) and binding.startswith(namespace+':') else ''
            if not (re.fullmatch('[0-9a-f]{64}', suffix) or re.fullmatch('(manifest|deleted):[A-Za-z0-9_-]{1,200}', suffix)):
                raise PermissionError('backup_binding_forbidden')
            mode = payload.get('mode')
            if mode not in ('encrypt', 'decrypt'): raise ValueError('invalid_backup_cipher_mode')
            handle, item = self._new(service=service, purpose=mode, binding=binding, sealed=False,
                                     cipher=self._targets.get('backup_cipher'),
                                     transfer_max_bytes=payload.get('transfer_max_bytes',BACKUP_MAX_TRANSFER_BYTES),
                                     transfer_seconds=payload.get('timeout_seconds',BACKUP_MAX_SECONDS))
            return {'handle': handle}
        handle = payload.get('handle')
        if action=='release' and (service,handle) in self.released:return {'released':True}
        item = self.handles.get(handle)
        if item is None or item['service'] != service: raise PermissionError('backup_handle_forbidden')
        if service == 'backup_registry':
            subject=backup_subject(p,item['subject'].data_scope)
            if self._provider(item['provider_id'],subject) is not item['provider']:
                raise PermissionError('backup_provider_generation_changed')
        elif self._targets.get('backup_cipher') is not item['cipher']:
            raise PermissionError('backup_provider_generation_changed')
        if action == 'release':
            import shutil
            shutil.rmtree(item['root']); del self.handles[handle]
            self.released.add((service,handle))
            return {'released': True}
        self._item_check(item)
        name = payload.get('relative_name')
        if service == 'backup_cipher': path = item['root'] / ('output' if action == 'read_chunk' else 'input')
        elif item['purpose']=='open_snapshot' and payload.get('kind')=='metadata': path=item['root']/'.wire-metadata'
        elif action in ('append_chunk','seal_file') and (item['purpose']!='open_restore' or payload.get('kind','file')!='file'):
            raise ValueError('invalid_backup_file_kind')
        elif action in ('seal','validate','restore'):path=item['root']
        else: path = item['root'] / _backup_relative(name)
        if action == 'append_chunk':
            if item['sealed'] or item['purpose'] == 'open_snapshot' or (service=='backup_registry' and name in item['files']): raise ValueError('backup_transfer_sealed')
            encoded=payload.get('content_base64','')
            if type(encoded) is not str or len(encoded)>((BACKUP_RPC_CHUNK+2)//3)*4:
                raise ValueError('invalid_backup_chunk')
            try: raw = base64.b64decode(encoded, validate=True)
            except (ValueError, TypeError): raise ValueError('invalid_backup_chunk') from None
            if not raw or len(raw)>BACKUP_RPC_CHUNK: raise ValueError('invalid_backup_chunk')
            offset=payload.get('offset')
            if type(offset) is not int or offset != (path.stat().st_size if path.exists() else 0): raise ValueError('backup_offset_conflict')
            self._charge(item,'input',len(raw))
            path.parent.mkdir(parents=True,exist_ok=True)
            with path.open('ab') as stream: stream.write(raw)
            return {'next_offset':offset+len(raw)}
        if action == 'read_chunk':
            if not item['sealed']: raise ValueError('backup_transfer_unsealed')
            if service == 'backup_registry' and payload.get('kind') != 'metadata' and name not in item['files']:
                raise ValueError('backup_file_not_registered')
            offset, size = payload.get('offset'), payload.get('max_bytes', BACKUP_RPC_CHUNK)
            if type(offset) is not int or offset<0 or type(size) is not int or not 1<=size<=BACKUP_RPC_CHUNK:
                raise ValueError('invalid_backup_chunk')
            cursor=item['read_offsets'].get(str(path),0)
            if offset!=cursor:raise ValueError('backup_offset_conflict')
            with path.open('rb') as stream: stream.seek(offset); raw=stream.read(size)
            self._charge(item,'output',len(raw));item['read_offsets'][str(path)]=offset+len(raw)
            total=path.stat().st_size
            return {'content_base64':base64.b64encode(raw).decode(), 'offset':offset,
                    'next_offset':offset+len(raw), 'eof':offset+len(raw)>=total, 'total_bytes':total}
        if action == 'seal':
            if service=='backup_registry' and set(payload)!={'action','handle'}:raise ValueError('backup_control_invalid')
            if item['sealed']: raise ValueError('backup_transfer_sealed')
            if service == 'backup_cipher':
                source=item['root']/'input'
                if not source.exists():source.touch()
                if self._hash(source,item)!=payload.get('sha256'): raise ValueError('backup_digest_mismatch')
                cipher=self._targets.get('backup_cipher')
                output=item['root']/'output'
                output_size=source.stat().st_size+(BACKUP_CRYPTO_OVERHEAD if item['purpose']=='encrypt' else -BACKUP_CRYPTO_OVERHEAD)
                if output_size<0:raise ValueError('block_corrupt')
                self._reserve_output(item,output_size)
                method=getattr(cipher,item['purpose']+'_file',None)
                if not callable(method):raise ValueError('backup_streaming_cipher_required')
                method(source,output,item['binding'],check=lambda:self._item_check(item))
                item['sealed']=True
                return {'size':output.stat().st_size,'sha256':self._hash(output,item)}
            if item['purpose']!='open_restore':raise ValueError('invalid_backup_action')
            count=0
            for candidate in item['root'].rglob('*'):
                self._item_check(item)
                if candidate.is_symlink():raise ValueError('backup_digest_mismatch')
                if not candidate.is_file():continue
                relative=candidate.relative_to(item['root']).as_posix();row=item['files'].get(relative)
                if row is None or candidate.stat().st_size!=row['size'] or self._hash(candidate,item)!=row['sha256']:
                    raise ValueError('backup_digest_mismatch')
                count+=1
            if count!=len(item['files']):raise ValueError('backup_digest_mismatch')
            item['sealed']=True
            return {'sealed':True,'file_count':count}
        if service=='backup_registry' and action=='seal_file':
            if set(payload)-{'action','handle','kind','relative_name','size','sha256'}:raise ValueError('backup_file_invalid')
            if item['sealed'] or name in item['files']:raise ValueError('backup_transfer_sealed')
            size=payload.get('size');sha=payload.get('sha256')
            if type(size) is not int or size<0 or type(sha) is not str or not re.fullmatch('[0-9a-f]{64}',sha):
                raise ValueError('backup_file_invalid')
            control_size=len(json.dumps({'relative_name':name,'size':size,'sha256':sha},ensure_ascii=False).encode())
            self._charge(item,'input',control_size)
            if size==0 and not path.exists():path.parent.mkdir(parents=True,exist_ok=True);path.touch()
            if path.is_symlink() or not path.is_file() or path.stat().st_size!=size or self._hash(path,item)!=sha:
                raise ValueError('backup_digest_mismatch')
            item['files'][name]={'size':size,'sha256':sha}
            return {'sealed':True}
        if service == 'backup_registry' and action in ('validate','restore'):
            if not item['sealed'] or item['purpose']!='open_restore': raise ValueError('backup_transfer_unsealed')
            provider=self._provider(item['provider_id'],subject)
            if action=='validate':return provider.validate_restore(subject,item['root'],item['control'])
            if item.get('restored'): raise ValueError('backup_restore_already_committed')
            maximum=item['max_bytes'];seconds=item['timeout_seconds']
            if (type(maximum) not in (int,float) or not 0<maximum<=BACKUP_MAX_TRANSFER_BYTES or not math.isfinite(maximum)
                    or type(seconds) not in (int,float) or not 0<seconds<=BACKUP_MAX_SECONDS or not math.isfinite(seconds)):
                raise ValueError('invalid_backup_budget')
            provider.validate_restore(subject,item['root'],item['control'])
            self._item_check(item)
            budget=BackupBudget(maximum,max(0,item['limit_deadline']-time.monotonic()),self.cancel)
            result=provider.restore(subject,item['root'],payload.get('expected_revision'),budget)
            item['restored']=True  # no post-commit budget check
            return result
        raise ValueError('invalid_backup_action')
