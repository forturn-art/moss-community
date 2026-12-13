"""API v1 private JSON pipes. The authenticated parent owns request scope.

No listening RPC port, pickle, arbitrary service lookup or automatic write replay.
Dependencies are copied from the approved interpreter into an instance venv;
this is an offline snapshot, not an installer or a link to platform source.
"""
from __future__ import annotations
from .public_services import ServiceContractError, parse_interfaces, require_service_declaration, process_bootstrap_services
from contextlib import nullcontext, suppress
from contextvars import ContextVar, copy_context
import hashlib
import math
import importlib.metadata
import json
import logging
import re
import os
from pathlib import Path
import select
import shutil
import sys
import subprocess
import threading
import time
import uuid
import venv

from dsh_plugin_sdk import (LocalizedMessageMixin, LocalizedPermissionError,
    exception_message_metadata, normalize_message_metadata, normalize_message_code)
from .host import HostError, Principal, require_principal
from .source_guard import SourceProtectedError
from .call_source import _source_frame, _peer_origin_frame, get_call_source
from . import __version__
from .process_services import TaskDialogueResult, task_dialogue_call, read_service, browser_call, browser_health, plain_result, bounded_read, dataset_call, asset_call, cancellable_service, record_call, record_backup_call, config_supply_call, write_call, BROWSER_ERRORS, ASSET_ERRORS
from .browser_skill import BrowserSkillError
from .audit import emit_audit, AUDIT_ERRORS, AUDIT_RECEIPT_ERRORS
from .background_tasks import active_background, BACKGROUND_ERRORS
from .input_budget import declared_request_bytes, declared_admin_request_bytes, material_frame_limit, PROTOCOL_BYTES

class _OutputsWriteResult:
    def __init__(self,value):self.value=value


class _PublishedFileWriteResult(_OutputsWriteResult):
    """Durable intermediate publication; normal later business failure is valid."""


class _RecordWriteResult(_OutputsWriteResult):
    def __init__(self,value,effect):
        self.value,self.effect=value,effect


class _ApplicationWriteResult(_RecordWriteResult):
    """A fixed application's actual durable receipt, never a model result."""


class _LocalizedHostError(LocalizedMessageMixin, HostError):
    """Presentation attached to the existing parent failure category only."""


def _frame_presentation(frame, owner):
    """Untrusted optional worker data, never public-service provenance."""
    value=frame.get('presentation')
    if type(value) is not dict or not value or set(value)-{'code','message_descriptor'}:
        return {}
    try:
        if len(json.dumps(value,ensure_ascii=False).encode('utf-8'))>65536:return {}
        out={}
        code=normalize_message_code(value.get('code'))
        if code is not None:out['code']=code
        checked=normalize_message_metadata({'message_descriptor':value.get('message_descriptor')},owner)
        if 'message_descriptor' in checked:out['message_descriptor']=checked['message_descriptor']
        return out
    except (ValueError,TypeError,UnicodeError,RecursionError):
        return {}


def _presented_failure(kind, error, presentation):
    if not presentation:return kind(error)
    return (LocalizedPermissionError if kind is PermissionError else _LocalizedHostError)(error,**presentation)


class _PublicServiceRejection(HostError):
    pass


# Existing readonly resource-share proofs report these public business refusals.
# Unknown provider exceptions and malformed protocol frames retain fail-closed handling.
_RESOURCE_SHARE_READ_ERRORS=frozenset({'file_share_not_found','dataset_share_not_found',
    'file_version_changed','dataset_version_changed','source_changed','service_not_ready',
    'resource_share_unavailable','invalid_resource_reference'})


_DATABASE_MANAGEMENT_ERRORS={
    'connection_save':frozenset({'connection_not_found'}),
    'grant_save':frozenset({'connection_not_found','invalid_grantee'}),
    'grants':frozenset({'connection_not_found'}),
    'audit':frozenset({'connection_not_found'}),
    'grant_revoke':frozenset({'connection_not_found','invalid_grantee'}),
    'connection_delete':frozenset({'connection_not_found'}),
    'credential_migrate':frozenset({'connection_not_found'}),
}


def _database_management_error(name,payload,code):
    return (name=='database' and type(payload) is dict and payload.get('action')=='manage'
            and type(payload.get('operation')) is str
            and code in _DATABASE_MANAGEMENT_ERRORS.get(payload['operation'],()))


class _ConfigWriteResult:
    """Successful provider CAS; retain its original revision receipt on late failure."""
    def __init__(self, value):
        self.value = value


CANCEL_SETTLED_SERVICES = frozenset(('backup_registry','backup_cipher','testing','library_uploads','library_files','attachment_cache','outputs','processes','call_progress_v3','call_progress_v2','tasks','background_tasks','audit','embeddings','models','memory_contributions','browser_skill','browser_html','file_access','plugin_settings','credentials','plugin_calls','file_sources','file_intake','storage_budget','library_datasets','library_assets'))

def _settled_sql_read(frame):
    payload=frame.get('payload')
    return (frame.get('service')=='sql_gateway' and type(payload) is dict
        and (payload.get('action')=='schema' and set(payload)=={'action','connection_id'}
            or payload.get('action')=='execute' and set(payload)=={'action','connection_id','sql','purpose','export_mode','params','limit','timeout'}))


def _settled_application_read(frame):
    payload = frame.get('payload')
    return (type(payload) is dict and (
        frame.get('service') == 'directory'
        and set(payload) == {'action', 'account_id'}
        and payload.get('action') == 'validate_user'
        or _settled_sql_read(frame)
        or frame.get('service') == 'navigation_catalog'
        and set(payload) == {'action'} and payload.get('action') == 'snapshot'))


def _settled_record_read(frame):
    payload = frame.get('payload')
    if frame.get('service') != 'record' or type(payload) is not dict:
        return False
    keys = set(payload)
    base = {'action', 'scope', 'table'}
    action = payload.get('action')
    if action == 'schema':
        return keys == base
    if action == 'count':
        return base <= keys <= base | {'filters'}
    if action == 'get_by_id':
        return keys == base | {'fields', 'id'}
    if action == 'query':
        required = base | {'fields', 'limit', 'offset', 'expected_revision'}
        return required <= keys <= required | {'filters', 'order_by', 'tie_breaker'}
    return False


def _cancel_settled_service(frame):
    # Exact application reads use the tracked provider path below; preserve the
    # existing terminal drain and authority checks for every other provider.
    return (frame.get('service') in CANCEL_SETTLED_SERVICES
            or _settled_application_read(frame) or _settled_record_read(frame))


MAX_FRAME = 16 * 1024 * 1024
PEER_CLEANUP_SECONDS = 5
DATASET_ERRORS = frozenset({'configuration_required','configuration_changed','quota_exceeded',
    'source_changed','source_not_found','source_not_ready','source_unavailable','source_too_large',
    'clarification_required','incomplete_import','confirmation_required','confirmation_expired',
    'confirmation_changed','transaction_cancelled','transaction_not_prepared',
    'transaction_not_building','dataset_not_found','dataset_version_changed','dataset_content_changed','dataset_row_too_large',
    'idempotency_conflict','library_busy','invalid_dataset_range','invalid_dataset_rows',
    'invalid_dataset_schema','invalid_dataset_name','batch_too_large','invalid_batch','invalid_template',
    'invalid_scan_request','invalid_scan_purpose','invalid_scan_lease','scan_expired','scan_closed',
    'scan_not_found','scan_content_changed','dataset_store_unavailable','unsupported_dataset_action'})
IDENTITY_FIELDS = {'tenant_id','account_id','permissions','principal','roles','role','owner','bank_id'}


def _principal_frame(principal):
    if principal is None:return None
    from .client_context import get_client_context
    value={'tenant_id':principal.tenant_id,'account_id':principal.account_id,'permissions':sorted(principal.permissions)}
    client=get_client_context(principal)
    if principal.client_context is not None and client is None:raise PermissionError('trusted_client_context_invalid')
    if client is not None:
        value['client_context']={key:getattr(client,key) for key in ('tenant_id','account_id','conversation','grant_id','client_id','source_plugin')}
    return value


def encode(value, limit=MAX_FRAME):
    raw=json.dumps(value,ensure_ascii=False,allow_nan=False,separators=(',',':')).encode()+b'\n'
    if len(raw)>limit:raise HostError('process_frame_too_large')
    return raw


def write_frame(stream,value,deadline,cancel=None,limit=MAX_FRAME,progress=None):
    deadline=min(deadline,time.monotonic()+30)
    raw=memoryview(encode(value,limit));offset=0
    if progress is not None:progress.update(bytes=0,size=len(raw))
    os.set_blocking(stream.fileno(),False)
    while offset<len(raw):
        if cancel is not None and cancel.is_set():raise HostError('request_cancelled')
        remaining=deadline-time.monotonic()
        if remaining<=0:raise HostError('request_timeout')
        if not select.select([], [stream], [], min(.05,remaining))[1]:continue
        try:count=os.write(stream.fileno(),raw[offset:offset+65536])
        except BlockingIOError:continue
        if count<=0:raise HostError('worker_disconnected')
        offset+=count
        if progress is not None:progress['bytes']=offset


_browser_request_scope = ContextVar('host_browser_request_scope', default=None)


class _InterruptedProcessResult(HostError):
    """Internal validated terminal, never a JSON success or public exception API."""
    def __init__(self, error, *, frame=None, service=None, handle=None, invocation=None, interruption=None, browser_scope=None):
        super().__init__(error)
        self.frame, self.service, self.handle = frame, service, handle
        self.known = bool(frame is not None and type(frame.get('ok')) is bool)
        self.result = frame.get('result') if self.known and frame['ok'] else None
        self.result_settled = self.known
        # Host-only provenance; a worker result cannot supply this request object.
        self.invocation, self.interruption = invocation, interruption
        self.browser_scope = browser_scope


class FrameReader:
    def __init__(self,stream,limit=MAX_FRAME,frame_limit=None):
        self.stream=stream;self.buffer=bytearray();self.limit=limit;self.frame_limit=frame_limit
        self.result_receiver=None
        self.receiver_lock=threading.RLock()
    def read(self,deadline,cancel=None,*,result_deadline=None):
        logical_deadline=deadline if result_deadline is None else result_deadline
        interrupted=None;cleanup_deadline=None;receiver=None
        def interrupt():
            nonlocal interrupted,cleanup_deadline
            if interrupted is None:
                interrupted='request_cancelled' if cancel is not None and cancel.is_set() else 'request_timeout'
                cleanup_deadline=time.monotonic()+PEER_CLEANUP_SECONDS
        try:
            while True:
                with self.receiver_lock:
                    receiver=self.result_receiver
                    active=receiver is not None and (receiver.state is not None or receiver.rejected is not None)
                expired=time.monotonic()>=logical_deadline or cancel is not None and cancel.is_set()
                if active and expired:interrupt()
                effective=cleanup_deadline or (logical_deadline if active else deadline)
                try:value=self._read_physical(effective,None if interrupted else cancel)
                except HostError as exc:
                    if active and str(exc) in ('request_timeout','request_cancelled') and interrupted is None:
                        interrupt();continue
                    raise
                # A service may bind while the sole reader waits on the pipe.
                # Lock only complete-frame processing, never the blocking read.
                with self.receiver_lock:
                    receiver=self.result_receiver
                    if receiver is None:return value
                    if value.get('type')=='result_chunk' and (time.monotonic()>=logical_deadline or cancel is not None and cancel.is_set()):interrupt()
                    value=receiver.accept(value,cleanup_deadline or logical_deadline,None)
                    if value is not None:
                        if value.get('type')=='result' and (interrupted or time.monotonic()>=logical_deadline):
                            raise _InterruptedProcessResult(interrupted or 'request_timeout',frame=value)
                        return value
        except BaseException:
            with self.receiver_lock:
                if receiver is not None:receiver.close()
            raise
    def _read_physical(self,deadline,cancel=None):
        searched=0
        while self.buffer.find(b'\n',searched)<0:
            searched=len(self.buffer)
            if cancel is not None and cancel.is_set():raise HostError('request_cancelled')
            remaining=deadline-time.monotonic()
            if remaining<=0:raise HostError('request_timeout')
            if not select.select([self.stream],[],[],min(.05,remaining))[0]:continue
            part=os.read(self.stream.fileno(),65536)
            if not part:raise HostError('worker_disconnected')
            self.buffer.extend(part)
            end=self.buffer.find(b'\n')
            if (end+1 if end>=0 else len(self.buffer))>self.limit:
                raise HostError('process_frame_too_large')
        line,self.buffer=self.buffer.split(b'\n',1)
        if len(line)+1>self.limit:raise HostError('process_frame_too_large')
        def pairs(values):
            out={}
            for key,value in values:
                if key in out:raise ValueError('duplicate_key')
                out[key]=value
            return out
        def invalid(_):raise ValueError('invalid_number')
        value=json.loads(line,object_pairs_hook=pairs,parse_constant=invalid)
        if not isinstance(value,dict):raise HostError('invalid_process_frame')
        if self.frame_limit is not None and len(line)+1>self.frame_limit(value):
            raise HostError('process_frame_too_large')
        return value


def _file_fingerprint(path):
    digest=hashlib.sha256();size=0
    with path.open('rb') as stream:
        for chunk in iter(lambda:stream.read(65536),b''):
            size+=len(chunk);digest.update(chunk)
    return {'sha256':digest.hexdigest(),'bytes':size}


def _environment_intact(site, expected):
    actual=set()
    if site.is_symlink() or not site.is_dir():return False
    for path in site.rglob('*'):
        # Unchecked-hash bytecode can execute despite matching source hashes.
        if path.suffix in ('.pyc','.pyo') or '__pycache__' in path.parts and path.is_file():return False
        if path.is_symlink():return False
        if not path.is_file():continue
        key=path.relative_to(site).as_posix();actual.add(key)
        item=expected.get(key)
        if item is None or path.stat().st_size!=item['bytes']:return False
        digest=hashlib.sha256();remaining=item['bytes']
        with path.open('rb') as stream:
            while remaining:
                chunk=stream.read(min(65536,remaining))
                if not chunk:return False
                remaining-=len(chunk);digest.update(chunk)
            if stream.read(1):return False
        if digest.hexdigest()!=item['sha256']:return False
    return actual==set(expected)


def _public_sdk_fingerprint():
    import dsh_plugin_sdk
    root=Path(dsh_plugin_sdk.__file__).parent
    return {'version':dsh_plugin_sdk.__version__, 'files':{
        'dsh_plugin_sdk/'+p.relative_to(root).as_posix():_file_fingerprint(p)
        for p in root.rglob('*') if p.is_file() and '__pycache__' not in p.parts and p.suffix not in ('.pyc','.pyo')}}


def _environment_supply(requirements,*,verify_integrity):
    """Resolve once; actual supply, rather than requirement ranges, selects a generation."""
    runtime=Path(__file__).parent
    import dsh_plugin_sdk
    public_sdk=Path(dsh_plugin_sdk.__file__).parent
    versions={};distributions={};seen_extras={}
    from packaging.requirements import Requirement
    def collect(name,extras=()):
        requirement=Requirement(name)
        if requirement.marker and not any(requirement.marker.evaluate({'extra':extra}) for extra in ('',*extras)):return
        key=requirement.name.lower().replace('_','-')
        if key in {'dsh-plugin-runtime','dsh-plugin-sdk'}:
            from . import __version__
            version=__version__ if key=='dsh-plugin-runtime' else dsh_plugin_sdk.__version__
            if version not in requirement.specifier:raise HostError('runtime_version_incompatible')
            if key=='dsh-plugin-sdk':versions[key]=version
            extras=({'office':['openpyxl>=3.1','python-docx>=1.1'],'resources':['pydantic>=2'],
                     'asgi':['fastapi>=0.110','uvicorn>=0.30']} if key=='dsh-plugin-runtime'
                    else {'resources':['pydantic>=2']})
            for extra in requirement.extras:
                for dependency in extras.get(extra,[]):collect(dependency)
            return
        dist=importlib.metadata.distribution(requirement.name)
        if requirement.specifier and dist.version not in requirement.specifier:
            raise HostError('dependency_version_unavailable: '+key)
        url=dist.read_text('direct_url.json')
        if url and json.loads(url).get('dir_info',{}).get('editable'):raise HostError('editable_dependency_rejected: '+key)
        if any(Path(file).suffix=='.pth' for file in dist.files or []):raise HostError('path_dependency_rejected: '+key)
        expanded=set(requirement.extras)
        if key in distributions and expanded.issubset(seen_extras[key]):return
        distributions[key]=dist;versions[key]=dist.version
        seen_extras.setdefault(key,set()).update(expanded)
        for child in dist.requires or []:collect(child,seen_extras[key])
    try:
        collect('packaging>=24')
        # Both contracts come from the trusted bootstrap selection. Source mode
        # has no installed distribution metadata; fixed mode selects wheel bytes.
        collect('dsh-plugin-sdk>=1.0.0,<2')
        for name in requirements:collect(name)
    except importlib.metadata.PackageNotFoundError as exc:
        raise HostError('dependency_not_installed: '+exc.name) from None
    hashes={p.relative_to(runtime).as_posix():hashlib.sha256(p.read_bytes()).hexdigest()
            for p in runtime.rglob('*') if p.is_file() and p.suffix in ('.py','.js','.css')}
    sdk_snapshot=_public_sdk_fingerprint()
    signature={'python':sys.version.split()[0],'dependencies':versions,'runtime':hashes}
    if verify_integrity:
        inventory={}
        for dist in distributions.values():
            for file in dist.files or []:
                parts=Path(file).parts
                if not parts or '..' in parts or file.suffix in ('.pyc','.pyo'):continue
                source=Path(dist.locate_file(file))
                if source.is_file():inventory[Path(file).as_posix()]=_file_fingerprint(source)
        for path in runtime.rglob('*'):
            if path.is_file() and '__pycache__' not in path.parts and path.suffix not in ('.pyc','.pyo'):
                inventory['dsh_plugin_runtime/'+path.relative_to(runtime).as_posix()]=_file_fingerprint(path)
        inventory.update(sdk_snapshot['files'])
        signature['integrity']=inventory
    return {'signature':signature,'distributions':distributions,'runtime':runtime,'public_sdk':public_sdk,
            'key':hashlib.sha256(json.dumps(signature,sort_keys=True,separators=(',',':')).encode()).hexdigest()}


def prepare_environment(directory,requirements,*,verify_integrity=False,_stage=None,_supply=None):
    """Snapshot the selected runtime/SDK and installed third-party dependencies."""
    directory=Path(directory)
    supply=_supply if _supply is not None else _environment_supply(requirements,verify_integrity=verify_integrity)
    signature=supply['signature'];distributions=supply['distributions']
    runtime=supply['runtime'];public_sdk=supply['public_sdk'];inventory=signature.get('integrity',{})
    receipt=directory/'environment.json'
    try:
        stored=json.loads(receipt.read_text()) if receipt.is_file() else None
    except (ValueError,OSError):
        if verify_integrity:raise HostError('background_environment_corrupt') from None
        raise
    if stored==signature:
        if verify_integrity:
            site=directory/'lib'/f'python{sys.version_info.major}.{sys.version_info.minor}'/'site-packages'
            if not _environment_intact(site,inventory):raise HostError('background_environment_corrupt')
        return directory/'bin/python'
    # Verified environments are immutable: never rebuild a path a live worker may use.
    if directory.exists() and verify_integrity:raise HostError('background_environment_corrupt')
    if directory.exists():shutil.rmtree(directory)
    if _stage is not None:
        directory.mkdir(parents=True)
        _stage('environment_create')
    venv.EnvBuilder(with_pip=False,symlinks=True).create(directory)
    sites=list((directory/'lib').glob('python*/site-packages'))
    if len(sites)!=1:raise HostError('dependency_environment_failed')
    site=sites[0]
    if _stage is not None:_stage('environment_copy')
    for dist in distributions.values():
        for file in dist.files or []:
            parts=Path(file).parts
            if not parts or '..' in parts or file.suffix in ('.pyc',):continue
            source=Path(dist.locate_file(file));target=site/Path(file)
            if not source.is_file():continue
            target.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(source,target)
    shutil.copytree(runtime,site/'dsh_plugin_runtime',ignore=shutil.ignore_patterns('__pycache__'))
    shutil.copytree(public_sdk,site/'dsh_plugin_sdk',ignore=shutil.ignore_patterns('__pycache__'))
    if _stage is not None:_stage('environment_verify')
    if verify_integrity and not _environment_intact(site,inventory):raise HostError('background_environment_corrupt')
    with receipt.open('w',encoding='utf-8') as stream:
        json.dump(signature,stream,ensure_ascii=False,sort_keys=True)
        if _stage is not None:
            stream.flush()
            os.fsync(stream.fileno())
    return directory/'bin/python'


def prepare_published_environment(directory,requirements,*,stage=None,_supply=None):
    """Select one immutable, verified environment without moving a venv."""
    import fcntl
    directory=Path(directory)
    supply=_supply if _supply is not None else _environment_supply(requirements,verify_integrity=True)
    parent=directory.parent
    parent.mkdir(parents=True,exist_ok=True)
    if parent.is_symlink():raise HostError('background_environment_corrupt')
    stage=stage or (lambda _:None)
    ref=directory.with_suffix('.ref')
    lock=directory.with_suffix('.lock')
    def existing(path):
        receipt=path/'environment.json'
        if path.is_symlink() or not path.is_dir() or receipt.is_symlink() or not receipt.is_file():
            raise HostError('background_environment_corrupt')
        stage('environment_verify')
        interpreter=prepare_environment(path,requirements,verify_integrity=True,_supply=supply)
        if not interpreter.is_file():raise HostError('background_environment_corrupt')
        return interpreter
    stage('environment_lock')
    with os.fdopen(os.open(lock,os.O_CREAT|os.O_RDWR|os.O_NOFOLLOW,0o600),'rb') as held:
        deadline=time.monotonic()+10
        while True:
            try:
                fcntl.flock(held,fcntl.LOCK_EX|fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic()>=deadline:raise HostError('background_environment_busy') from None
                time.sleep(.05)
        if ref.is_symlink():raise HostError('background_environment_corrupt')
        if ref.exists():
            if not ref.is_file():raise HostError('background_environment_corrupt')
            with ref.open('rb') as stream:name=stream.read(160)
            pattern=re.escape(directory.name.encode())+rb'-g[0-9a-f]{32}'
            if not re.fullmatch(pattern,name):raise HostError('background_environment_corrupt')
            return existing(parent/name.decode('ascii'))
        if directory.is_symlink() or (directory.exists() and not directory.is_dir()):
            raise HostError('background_environment_corrupt')
        receipt=directory/'environment.json'
        if receipt.exists() or receipt.is_symlink():
            return existing(directory)
        # Neither old partial directories nor abandoned generations are moved,
        # removed, reused or mistaken for a published environment.
        generation=parent/(directory.name+'-g'+uuid.uuid4().hex)
        interpreter=prepare_environment(generation,requirements,verify_integrity=True,_stage=stage,_supply=supply)
        if not interpreter.is_file():raise HostError('background_environment_corrupt')
        stage('environment_publish')
        temporary=parent/(ref.name+'.'+uuid.uuid4().hex+'.tmp')
        try:
            with temporary.open('xb') as stream:
                stream.write(generation.name.encode('ascii'))
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary,ref)
            descriptor=os.open(parent,os.O_RDONLY|os.O_DIRECTORY)
            try:os.fsync(descriptor)
            finally:os.close(descriptor)
        finally:
            temporary.unlink(missing_ok=True)
        return interpreter


def fixed_package(context, *, manifest=None, code_dir=None, ui_only=False):
    manifest=manifest or context.manifest
    from .source_guard import _policy_frame, _policy_from_frame, SourceProtectionPolicy
    source_protection = _policy_frame()
    artifact_root = getattr(context, 'artifact_root', None)
    if artifact_root is None or not Path(artifact_root).is_absolute():
        raise HostError('process_artifact_root_required')
    artifact_root = Path(artifact_root).resolve()
    policy = _policy_from_frame(source_protection)
    # Artifact store may live under the deployment root, but never inside a
    # plugin source or a writable business root (nor contain either).
    forbidden = [context.plugin_dir.resolve(), context.data_dir.resolve()]
    if policy is not None:
        forbidden.extend(policy.allowed_roots)
    if any(artifact_root == root or artifact_root.is_relative_to(root)
           or root.is_relative_to(artifact_root) for root in forbidden):
        raise HostError('process_artifact_root_overlap')
    protected = list(policy.protected_roots) if policy else [context.plugin_dir.resolve()]
    policy = SourceProtectionPolicy([*protected, artifact_root], policy.allowed_roots if policy else ())
    source_protection = {'version': '1', 'policy': {
        'protected_roots': [str(path) for path in policy.protected_roots],
        'allowed_roots': [str(path) for path in policy.allowed_roots]}}
    identity = hashlib.sha256(context.plugin_id.encode()).hexdigest()
    artifact_home = artifact_root / identity
    code_dir=code_dir or context.plugin_dir
    background=manifest.metadata['hosting'].get('background_actions',{})
    if background:
        if not isinstance(background,dict) or any(not isinstance(k,str) or not k or not isinstance(v,dict) for k,v in background.items()):
            raise HostError('invalid_background_declaration')
    from .background_snapshot import freeze_background_package
    from .ui_assets import is_resource_only
    resources_only=is_resource_only(manifest)
    fixed=freeze_background_package(code_dir,artifact_home/'loaded-code',manifest.metadata,
        ui_only=ui_only and not resources_only,resources_only=resources_only)
    return fixed,artifact_home,source_protection



def compatible_manifest(context):
    """Choose a live version only inside the approved full declaration."""
    from .host import read_manifest
    manifest=read_manifest(context.plugin_dir/'plugin.json')
    before=context.manifest.metadata
    if (manifest is None or not isinstance(manifest.metadata.get('version'),str)
            or not manifest.version or len(manifest.version)>128
            or json.dumps({k:v for k,v in before.items() if k!='version'},sort_keys=True,separators=(',',':')) !=
               json.dumps({k:v for k,v in manifest.metadata.items() if k!='version'},sort_keys=True,separators=(',',':'))):
        raise HostError('reload_candidate_invalid')
    return manifest



def prepare_fixed_reload(context, binding, old_source, old_instance, *, ui_only=False):
    """Pure fixed-byte candidate, restricted to the approved version field."""
    from .development_sources import manifest_source_snapshot
    manifest=compatible_manifest(context)
    fixed,_,_=fixed_package(context,manifest=manifest,ui_only=ui_only)
    root=Path(fixed['directory'])
    for relative in fixed['files']:
        if Path(relative).suffix=='.py':
            compile((root/relative).read_bytes(),relative,'exec',dont_inherit=True)
    source=manifest_source_snapshot(manifest.metadata)
    receipt={'version':manifest.version,'manifest_sha256':source['manifest_sha256'],
             'package_digest':fixed['digest'],'old_instance_id':old_instance,
             'old_manifest_sha256':old_source['manifest_sha256']}
    receipt['fingerprint']=hashlib.sha256(json.dumps({'binding':binding,'receipt':receipt},
        sort_keys=True,separators=(',',':')).encode()).hexdigest()
    return {'binding':dict(binding),'receipt':receipt,'fixed':fixed,'manifest':manifest,'source':source}



def prepare_current_fixed_reload(context, existing_package, binding, old_source, old_instance, *, ui_only=False):
    """Bind a trusted current package without reading or rewriting workspace bytes."""
    from .development_sources import manifest_source_snapshot
    if not isinstance(existing_package,dict) or set(existing_package)!={'fixed','source','manifest'}:
        raise HostError('reload_candidate_invalid')
    manifest=existing_package['manifest']
    expected=existing_package['fixed']
    if (manifest.plugin_id!=context.plugin_id or manifest.plugin_dir!=context.plugin_dir
            or {k:v for k,v in manifest.metadata.items() if k!='version'}!=
               {k:v for k,v in context.manifest.metadata.items() if k!='version'}
            or existing_package['source']!=manifest_source_snapshot(manifest.metadata)
            or existing_package['source']!=old_source):
        raise HostError('reload_candidate_invalid')
    digest=expected.get('digest') if isinstance(expected,dict) else None
    if not isinstance(digest,str) or len(digest)!=64 or any(c not in '0123456789abcdef' for c in digest):
        raise HostError('reload_candidate_invalid')
    root=Path(context.artifact_root)/hashlib.sha256(context.plugin_id.encode()).hexdigest()/'loaded-code'/digest
    if Path(expected.get('directory',''))!=root:raise HostError('reload_candidate_invalid')
    fixed,_,_=fixed_package(context,manifest=manifest,code_dir=root,ui_only=ui_only)
    if fixed!=expected:raise HostError('reload_candidate_invalid')
    for relative in fixed['files']:
        if Path(relative).suffix=='.py':
            compile((root/relative).read_bytes(),relative,'exec',dont_inherit=True)
    source=existing_package['source']
    receipt={'version':manifest.version,'manifest_sha256':source['manifest_sha256'],
             'package_digest':fixed['digest'],'old_instance_id':old_instance,
             'old_manifest_sha256':old_source['manifest_sha256'],
             'existing_package_source':'current_fixed'}
    receipt['fingerprint']=hashlib.sha256(json.dumps({'binding':binding,'receipt':receipt},
        sort_keys=True,separators=(',',':')).encode()).hexdigest()
    return {'binding':dict(binding),'receipt':receipt,'fixed':fixed,'manifest':manifest,'source':source}



def prepare_fixed_catalog(context, manifest, binding, old_source, old_instance, *, existing_package=None, ui_only=False):
    """Freeze a complete *operator-approved* declaration, never live discovery."""
    from .development_sources import manifest_source_snapshot
    if (manifest.plugin_id!=context.plugin_id or manifest.plugin_dir!=context.plugin_dir):
        raise HostError('reload_candidate_invalid')
    if existing_package is None:
        fixed,_,_=fixed_package(context,manifest=manifest,ui_only=ui_only)
    else:
        # Verify the complete original immutable package before copying a
        # single byte. The trusted runtime supplies this private capability.
        import tempfile
        from .background_snapshot import _read_source
        original=existing_package['manifest']
        expected=existing_package['fixed']
        expected_root=Path(context.artifact_root)/hashlib.sha256(context.plugin_id.encode()).hexdigest()/'loaded-code'/expected['digest']
        if (original.plugin_id!=manifest.plugin_id or original.plugin_dir!=manifest.plugin_dir
                or Path(expected['directory'])!=expected_root):raise HostError('reload_candidate_invalid')
        before,artifact_home,_=fixed_package(context,manifest=original,code_dir=expected_root,ui_only=ui_only)
        if before!=expected or existing_package['source']!=manifest_source_snapshot(original.metadata):
            raise HostError('reload_candidate_invalid')
        with tempfile.TemporaryDirectory(prefix='.catalog-',dir=artifact_home) as staging:
            stage=Path(staging);remaining=30*1024*1024
            for relative,digest in before['files'].items():
                content=_read_source(expected_root,Path(relative),remaining);remaining-=len(content)
                if hashlib.sha256(content).hexdigest()!=digest:raise HostError('reload_candidate_invalid')
                target=stage/relative;target.parent.mkdir(parents=True,exist_ok=True);target.write_bytes(content)
            (stage/'plugin.json').write_text(json.dumps(manifest.metadata,ensure_ascii=False,sort_keys=True,separators=(',',':')))
            fixed,_,_=fixed_package(context,manifest=manifest,code_dir=stage,ui_only=ui_only)
        if (set(fixed['files'])!=set(before['files']) or any(fixed['files'][key]!=value
                for key,value in before['files'].items() if key!='plugin.json')):
            raise HostError('reload_candidate_invalid')
    root=Path(fixed['directory'])
    for relative in fixed['files']:
        if Path(relative).suffix=='.py':
            compile((root/relative).read_bytes(),relative,'exec',dont_inherit=True)
    source=manifest_source_snapshot(manifest.metadata)
    receipt={'version':manifest.version,'manifest_sha256':source['manifest_sha256'],
             'target_manifest_sha256':source['manifest_sha256'],
             'package_digest':fixed['digest'],'old_instance_id':old_instance,
             'old_manifest_sha256':(old_source or source)['manifest_sha256']}
    if existing_package is not None:
        receipt.update(existing_package_source='current_fixed',
            base_package_digest=existing_package['fixed']['digest'],
            base_manifest_sha256=existing_package['source']['manifest_sha256'])
    receipt['fingerprint']=hashlib.sha256(json.dumps({'binding':binding,'receipt':receipt},
        sort_keys=True,separators=(',',':')).encode()).hexdigest()
    return {'binding':dict(binding),'receipt':receipt,'fixed':fixed,'manifest':manifest,'source':source}


class ProcessPlugin:
    supports_cancellation=True
    def __init__(self,context,*,cleanup_scope=None,initialization_scope=None):
        from .process_cleanup import CleanupScope
        if cleanup_scope is not None and type(cleanup_scope) is not CleanupScope:raise TypeError('typed_cleanup_scope_required')
        from .process_initialization import InitializationScope
        if initialization_scope is not None and type(initialization_scope) is not InitializationScope:raise TypeError("typed_initialization_scope_required")
        if initialization_scope is not None and cleanup_scope is not None:raise TypeError("exclusive_receiver_scope_required")
        self._initialization_scope=initialization_scope
        self._restricted_scope=cleanup_scope if cleanup_scope is not None else initialization_scope
        self._cleanup_scope=cleanup_scope
        self.context=context;self.handle=None;self.reader=None;self.lock=threading.Lock()
        self.key=f'{context.plugin_id}:{context.data_dir.resolve()}:{uuid.uuid4().hex}'
        self.shutdown=threading.Event()
        self._provider_lock=threading.Lock()
        self._provider_active=0
        self._provider_idle_observer=None
        from .execution_scope import declared_execution_timeout,declared_action_timeouts
        try:
            self.timeout=declared_execution_timeout(context.manifest.metadata)
            self.execution_actions,self.action_timeouts,self.default_action=declared_action_timeouts(context.manifest.metadata)
        except ValueError:raise HostError('invalid_request_timeout') from None
        from .fixed_process_specs import parse_process_specs
        self._fixed_process_specs=parse_process_specs(context.manifest.metadata)
        self._fixed_process_closing=threading.Event()
        self._fixed_process_waiter=None
        self._state='stopped'
        self._execution_process=None
        if self._restricted_scope is not None:self._restricted_scope.claim(self)
    def provider_activity(self):
        """Physical host callbacks survive logical worker cancellation."""
        with self._provider_lock:return self._provider_active

    def observe_provider_idle(self, callback):
        self._provider_idle_observer=callback

    def _start_provider(self, function):
        from .localization_context import _capture_locale, _run_with_locale
        language=_capture_locale()
        with self._provider_lock:self._provider_active += 1
        def tracked():
            try:_run_with_locale(language,function)
            finally:
                with self._provider_lock:
                    self._provider_active -= 1
                    observer=self._provider_idle_observer if not self._provider_active else None
                if observer is not None:observer()
        thread=threading.Thread(target=tracked,daemon=True)
        try:thread.start()
        except BaseException:
            with self._provider_lock:self._provider_active -= 1
            raise
        return thread

    def _read_with_provider_cleanup(self, read, cancel, deadline):
        scope = copy_context()
        values = []
        done = threading.Event()

        def run():
            try:
                values.append((True, scope.run(read)))
            except BaseException as exc:
                values.append((False, exc))
            finally:
                done.set()

        provider = self._start_provider(run)
        while not done.wait(.025):
            if cancel.is_set() or time.monotonic() >= deadline:
                if not done.wait(PEER_CLEANUP_SECONDS):
                    self._cleanup_required = True
                    raise HostError('peer_cleanup_pending')
                break
        # The result is never reused after interruption. The callback must
        # finish and leave the provider ledger before the worker is reusable.
        provider.join(timeout=PEER_CLEANUP_SECONDS)
        if provider.is_alive():
            self._cleanup_required = True
            raise HostError('peer_cleanup_pending')
        if cancel.is_set():
            raise HostError('request_cancelled')
        if time.monotonic() >= deadline:
            raise HostError('request_timeout')
        if not values[0][0]:
            raise values[0][1]
        return values[0][1]

    @property
    def pid(self):return self.handle.process.pid if self.handle else None
    @staticmethod
    def principal(account):
        from .adapters import principal_from_account
        return principal_from_account(account)
    def _fixed_package(self, *, manifest=None, code_dir=None):
        return fixed_package(self.context,manifest=manifest,code_dir=code_dir)

    def _current_compatible_manifest(self):
        return compatible_manifest(self.context)

    def prepare_start_candidate(self):
        manifest=self._current_compatible_manifest()
        fixed,_,_=self._fixed_package(manifest=manifest)
        from .development_sources import manifest_source_snapshot
        return {'manifest':manifest,'fixed':fixed,'source':manifest_source_snapshot(manifest.metadata),
                'receipt':{'package_digest':fixed['digest']}}

    def prepare_reload_candidate(self, binding, old_source, old_instance):
        return prepare_fixed_reload(self.context,binding,old_source,old_instance)

    def prepare_catalog_candidate(self, manifest, binding, old_source, old_instance, *, existing_package=None):
        return prepare_fixed_catalog(self.context,manifest,binding,old_source,old_instance,existing_package=existing_package)

    def loaded_source_snapshot(self):
        from copy import deepcopy
        return deepcopy(getattr(self,'_loaded_source',None))

    def source_artifact_digest(self):
        """Parent-verified startup inputs, never a worker-selected approval."""
        identity=getattr(self,'_startup_artifact_identity',None)
        if (identity is None or identity[0] is not self.handle or self._state!='ready'
                or identity[3]!=json.dumps(self.loaded_source_snapshot(),sort_keys=True)):
            raise PermissionError('audit_receiver_generation_expired')
        return hashlib.sha256((identity[1]+':'+identity[2]).encode()).hexdigest()

    def start(self):
        if self._restricted_scope is not None:self._restricted_scope.check(self,require_bound=False)
        if self.handle is not None:raise HostError('explicit_recovery_required')
        if any(key.startswith(self.key+':engine:') for key in self.context.processes.handles):raise HostError('process_cleanup_pending')
        self.key=f'{self.context.plugin_id}:{self.context.data_dir.resolve()}:{uuid.uuid4().hex}'
        self._fixed_process_closing=threading.Event()
        self._fixed_process_waiter=None
        startup=time.monotonic()
        def stage(name):
            logging.getLogger('uvicorn.error').info(
                'plugin_start plugin_id=%s stage=%s elapsed_ms=%d',
                self.context.plugin_id,name,(time.monotonic()-startup)*1000)
        stage('fixed_package')
        candidate=getattr(self,'_reload_candidate',None)
        if candidate is None:
            candidate=self.prepare_start_candidate()
        if candidate is not None:
            from dataclasses import replace
            self.context=replace(self.context,manifest=candidate['manifest'])
        fixed,artifact_home,source_protection=self._fixed_package(
            code_dir=Path(candidate['fixed']['directory']) if candidate else None)
        if candidate and fixed['digest']!=candidate['receipt']['package_digest']:
            raise HostError('reload_candidate_invalid')
        self._admin_material_input_bytes=declared_admin_request_bytes(self.context.manifest.metadata)
        self._loaded_source=None
        self._startup_artifact_identity=None
        self.context.data_dir.mkdir(parents=True,exist_ok=True,mode=0o700)
        self.shutdown.clear()
        self._loaded_digests={'loaded_package_digest':fixed['digest']}
        self._execution_process=None
        code_dir=Path(fixed['directory'])
        self._fixed_process_root=code_dir
        requirements=self.context.manifest.metadata.get('python_dependencies',[])
        pyproject=code_dir/'pyproject.toml'
        if pyproject.exists():
            import tomllib
            requirements=tomllib.loads(pyproject.read_text()).get('project',{}).get('dependencies',requirements)
        supply=_environment_supply(requirements,verify_integrity=True)
        environment_key=supply['key']
        interpreter=prepare_published_environment(artifact_home/'environments'/environment_key,
                                                  requirements,stage=stage,_supply=supply)
        environment=interpreter.parent.parent
        runtime_receipt=json.loads((environment/'environment.json').read_text())
        runtime_digest=hashlib.sha256(json.dumps(runtime_receipt,sort_keys=True,separators=(',',':')).encode()).hexdigest()
        artifact=hashlib.sha256((fixed['digest']+':'+runtime_digest).encode()).hexdigest()
        self._loaded_digests.update(loaded_runtime_digest=runtime_digest,loaded_artifact_digest=artifact)
        self._audit_installation = None
        declared = parse_interfaces(self.context.manifest.metadata) or {}
        if self._restricted_scope is None and 'platform.audit.receipt.v2' in declared.get('consumes', ()):
            receipts = self.context.services.get('audit_receipts')
            bind = getattr(receipts, 'bind_process', None)
            if not callable(bind): raise HostError('audit_receipt_unavailable')
            self._audit_installation = bind(self.context, fixed=fixed, environment=environment,
                                             interpreter=interpreter, sdk_digest=runtime_digest)

        worker=interpreter.parent.parent/'lib'/f'python{sys.version_info.major}.{sys.version_info.minor}'/'site-packages/dsh_plugin_runtime/process_worker.py'
        env={key:value for key,value in os.environ.items() if key in ('PATH','LANG','LC_ALL','TMPDIR')}
        cache=artifact_home/'bytecode-cache'/uuid.uuid4().hex
        if cache.exists():raise HostError('background_environment_corrupt')
        command=(str(interpreter),'-I','-B','-X','pycache_prefix='+str(cache),str(worker))
        stage('worker_spawn')
        self.handle=self.context.processes.ensure_pipe(self.key,command,code_dir,env)
        self._execution_process=self.handle.process
        self._material_input_bytes=declared_request_bytes(self.context.manifest.metadata)
        from .result_transport import declared_result_bytes
        self._result_bytes=declared_result_bytes(self.context.manifest.metadata)
        self.reader=FrameReader(self.handle.process.stdout,
            limit=max(MAX_FRAME,(self._material_input_bytes or MAX_FRAME)+PROTOCOL_BYTES),
            frame_limit=lambda frame:material_frame_limit(frame,self._material_input_bytes,direction='peer'))
        # The same registry gates actual pipe bootstrap and governance facts.
        services={} if self._restricted_scope is not None else process_bootstrap_services(self.context.manifest.metadata, self.context.services, self.context.credentials)
        if 'record' in services:
            from .process_services import record_bootstrap
            services['record'] = {'scope_ids': record_bootstrap(self.context)}
        if 'record_backup' in services:
            services['record_backup']={'scope_ids':[str(key) for key,provider in (self.context.services.get('record_backup') or {}).items()
                if key==self.context.plugin_id and getattr(provider,'plugin_id',key)==self.context.plugin_id]}
        if 'config_supply' in services:
            from .process_services import config_supply_bootstrap
            services['config_supply'] = {'config_ids': config_supply_bootstrap(self.context)}
        if 'browser_skill' in services:services['browser_skill']['health']=browser_health(self.context.services.get('browser_skill'))
        paths=self.context.services.get('plugin_paths',{}).get(self.context.plugin_id,{})
        self._send({**({'cleanup_receiver':1} if self._cleanup_scope is not None else {'initialization_receiver':1} if self._initialization_scope is not None else {}),'type':'bootstrap','instance_id':uuid.uuid4().hex,'plugin_id':self.context.plugin_id,
                    'plugin_dir':str(code_dir),'data_dir':str(self.context.data_dir),
                    'entrypoint':self.context.manifest.entrypoint,'services':services,'paths':paths,'runtime_version':__version__,
                    'source_protection':source_protection,'source_receipt':1,'rpc_lanes':1,
                    'artifact':{'root':str(code_dir), 'files':fixed['files'], **self._loaded_digests},
                    'ai_uses':self.context.manifest.metadata.get('hosting',{}).get('ai_uses'),
                    'material_input_bytes':self._material_input_bytes,
                    'admin_material_input_bytes':self._admin_material_input_bytes,
                    'result_bytes':self._result_bytes,'result_chunks':1})
        try:
            stage('worker_handshake')
            frame=self.reader.read(time.monotonic()+30)
            if frame.get('type')!='ready' or frame.get('state')!='ready':raise HostError('worker_start_failed')
            if frame.get('runtime_version')!=__version__:raise HostError('runtime_version_incompatible')
            from dsh_plugin_sdk import __version__ as sdk_version
            packages=frame.get('runtime_packages')
            if (type(packages)is not dict or set(packages)!={'schema_version','pid','runtime','sdk'}
                    or type(packages['schema_version'])is not int or packages['schema_version']!=1
                    or type(packages['pid'])is not int or packages['pid']!=self.pid):
                raise HostError('runtime_package_mismatch')
            sdk_site=environment/'lib'/f'python{sys.version_info.major}.{sys.version_info.minor}'/'site-packages'
            for key,name,version in [('runtime','dsh_plugin_runtime',__version__),('sdk','dsh_plugin_sdk',sdk_version)]:
                module=sdk_site/name/'__init__.py'
                expected_package={'version':version,'module':str(module.resolve()),
                                  'module_sha256':_file_fingerprint(module)['sha256']}
                if packages[key]!=expected_package:raise HostError('runtime_package_mismatch')
            self._runtime_packages=packages
            from .development_sources import manifest_source_snapshot
            source=manifest_source_snapshot(self.context.manifest.metadata)
            expected={'root':str(code_dir),**self._loaded_digests,
                      'plugin_version':source['plugin_version'],'manifest_sha256':source['manifest_sha256']}
            if frame.get('artifact') != expected:raise HostError('worker_artifact_mismatch')
            self._loaded_source=source
            self._startup_artifact_identity=(self.handle,fixed['digest'],runtime_digest,
                                             json.dumps(source,sort_keys=True))
            self._result_chunks=frame.get('result_chunks')==1
            self._rpc_lanes=type(frame.get('rpc_lanes')) is int and frame['rpc_lanes']==1
            if 'call_progress_v3' in services and frame.get('progress_observations')!=3:raise HostError('progress_version_incompatible')
            if ('call_progress_v2' in services or 'call_progress_v3' in services) and (type(frame.get('progress_observations')) is not int or frame['progress_observations'] not in (2,3)):raise HostError('progress_version_incompatible')
            self._request_cancel=type(frame.get('request_cancel')) is int and frame['request_cancel']==1
            operations=frame.get('cancellable_operations',[])
            if not isinstance(operations,list) or len(operations)>2 or any(value not in ('query','invoke') for value in operations):raise HostError('worker_start_failed')
            self._cancellable_operations=frozenset(operations)
            self.handle.state=self._state='ready'
            if self._restricted_scope is not None:self._restricted_scope.bind_running(self)
            stage('ready')
        except Exception:
            # EOF can arrive just before waitpid sees the rejected worker exit.
            # Reuse request-failure reaping before process-group cleanup.
            self._fail();self.close();raise
    def _send(self,value,deadline=None,cancel=None):
        limit=material_frame_limit(value,getattr(self,'_material_input_bytes',None),direction='request',
            admin_request_bytes=getattr(self,'_admin_material_input_bytes',None))
        self._write_progress={'bytes':0}
        from .result_transport import frames
        budget=value.pop('_result_budget',None) if getattr(self,'_result_chunks',False) else None
        value.pop('_result_budget',None)
        parts=frames(value,budget,limit,deadline=deadline or time.monotonic()+30,cancel=cancel)
        try:
            for part in parts:
                part_progress={}
                try:write_frame(self.handle.process.stdin,part,deadline or time.monotonic()+30,cancel,limit,part_progress)
                finally:self._write_progress['bytes']+=part_progress.get('bytes',0)
        except ValueError as exc:raise HostError('process_frame_too_large' if str(exc)=='result_too_large' else str(exc)) from None
        finally:parts.close()
    def health(self):
        alive=self.handle is not None and self.handle.process.poll() is None
        state=self._state if alive else ('stopped' if self._state=='stopped' else 'failed')
        return {'state':state,'error':'' if state=='ready' else 'worker_unavailable',
                'execution':'process','pid':self.pid,'runtime_version':__version__,'storage':'SQLite',
                'independent_publish_enabled':False,'audit_error':getattr(self,'_audit_error',''),
                'cleanup_required':getattr(self,'_cleanup_required',False),**getattr(self,'_loaded_digests',{})}
    def execution_snapshot(self):
        """Read the captured physical worker only; no RPC, probe or cancellation."""
        process=self._execution_process
        exited=None if process is None else process.poll() is not None
        return {'loaded_artifact_digest':getattr(self,'_loaded_digests',{}).get('loaded_artifact_digest'),
                'worker_exited':exited}

    def close(self):
        if self._restricted_scope is not None:self._restricted_scope.close()
        self.shutdown.set()
        from .fixed_process_specs import stop_owned_processes
        try:stop_owned_processes(self,terminal=True)
        finally:
            for key in list(self.context.processes.handles):
                if key.startswith(self.key+':model:'):self.context.processes.stop(key)
            self.context.processes.stop(self.key)
            with self.lock:self.handle=None;self._state='stopped'
    def _fail(self, *, expected_handle=None, expected_key=None):
        # EOF can precede waitpid reporting a forcibly killed root. Reap it
        # before group cleanup; a live/protocol-failed worker still gets killed.
        handle = self.handle if expected_handle is None else expected_handle
        process_key = self.key if expected_key is None else expected_key
        if handle is None:return
        if expected_handle is not None and self.handle is not expected_handle:
            # Only reap that captured handle; never touch current owned engines.
            self.context.processes.stop(process_key, expected=handle)
            return
        if handle is not None:
            try:handle.process.wait(timeout=.1)
            except subprocess.TimeoutExpired:pass
        from .fixed_process_specs import stop_owned_processes
        try:stop_owned_processes(self,terminal=True,owner_key=process_key)
        finally:
            self.context.processes.stop(process_key,expected=handle);self._state='failed'
    def relations(self,principal):
        require_principal(principal)
        path=self.context.data_dir/'calls.jsonl'
        records=[]
        if path.exists():
            for line in path.read_text().splitlines():
                try:record=json.loads(line)
                except ValueError:continue
                if ('platform:admin' in principal.permissions or
                    (record.get('tenant')==principal.tenant_id and record.get('account')==principal.account_id)):
                    records.append(record)
        declared={key:list(value) for key,value in (parse_interfaces(self.context.manifest.metadata) or {}).items()}
        return {'plugin':self.context.plugin_id,'version':self.context.manifest.version,'runtime_version':__version__,
            'declared':declared,'assembled':{'office':'runtime.office.inspect.v1','storage':'SQLite',
                'models':'platform.models.complete.v1' in declared.get('consumes',[]) and (bool(getattr(self.context.services.get('models'),'bound',False)) if getattr(self.context.services.get('models'),'host_model_facade',False) else bool(getattr(self.context.services.get('models'),'base_url',''))),
                'memory':getattr(self.context.services.get('memory_contributions'),'supports_cancellation',False) is True},
            'calls':records[-50:],'independent_publish_enabled':False}
    def _record(self,operation,principal,started,error,services,outcome):
        record={'at':time.time(),'plugin':self.context.plugin_id,'version':self.context.manifest.version,
            'operation':operation,'duration_ms':round((time.monotonic()-started)*1000),
            'tenant':principal.tenant_id if principal else None,'account':principal.account_id if principal else None,
            'error':error,'status':outcome,'business_ok':True if outcome=='success' else False if outcome=='business_rejected' else None,
            'transport_ok':outcome!='transport_failed' and self._state!='failed','services':sorted(services),'runtime_version':__version__,
            'cleanup_required':getattr(self,'_cleanup_required',False)}
        path=self.context.data_dir/'calls.jsonl'
        if path.exists() and path.stat().st_size>1024*1024:path.unlink()
        with path.open('a') as file:file.write(json.dumps(record,ensure_ascii=False)+'\n')
    def _receive_progress(self,frame,principal):
        from .call_progress import CallProgressService, validate_progress
        try:
            require_service_declaration(self.context.manifest.metadata,'call_progress')
            if set(frame)!={'type','version','request_id','event'} or type(frame.get('version')) is not int or frame['version']!=1:
                raise ValueError('invalid_call_progress_frame')
            event=validate_progress(frame['event'])
        except (ValueError,ServiceContractError):raise HostError('invalid_call_progress_frame') from None
        CallProgressService().invoke(event,principal)

    def _accept_service_cancel(self,frame,request_id,controls,active=None):
        if (set(frame)!={'type','version','request_id','service_id','attempt'}
                or type(frame.get('version')) is not int or frame['version']!=1
                or frame.get('request_id')!=request_id or not isinstance(frame.get('service_id'),str)
                or type(frame.get('attempt')) is not int):raise HostError('invalid_service_cancel')
        entry=(controls or {}).get(frame['service_id'])
        if (entry is None or frame['attempt']!=entry['attempt'] or entry['cancelled']
                or active is not None and frame['service_id']!=active
                or active is None and not entry['finished']):raise HostError('invalid_service_cancel')
        entry['cancelled']=True

    def _controlled_service(self,frame,principal,deadline,cancel,request_state):
        if request_state.get('_audit_receiver'):raise HostError('audit_receiver_services_forbidden')
        if self._restricted_scope is not None:raise HostError('cleanup_services_forbidden' if self._cleanup_scope is not None else 'initialization_services_forbidden')
        # Exactly one active callback. This request thread remains the sole pipe
        # reader; only the trusted provider work is moved into a bounded waiter.
        if (type(frame.get('cancel_control')) is not int or frame['cancel_control']!=1
                or type(frame.get('attempt')) is not int or frame['attempt']!=1
                or not isinstance(frame.get('id'),str) or len(frame['id'])!=32
                or any(c not in '0123456789abcdef' for c in frame['id'])):raise HostError('invalid_service_cancel')
        name=frame.get('service')
        try:require_service_declaration(self.context.manifest.metadata,name)
        except ServiceContractError:raise HostError('undeclared_service') from None
        controls=request_state.setdefault('_service_controls',{})
        if frame['id'] in controls:raise HostError('invalid_service_cancel')
        if len(controls)>=32:controls.pop(next(iter(controls)))
        entry={'attempt':1,'cancelled':False,'finished':False}
        controls[frame['id']]=entry
        testing_action=(frame.get('payload') or {}).get('action')
        testing_cancel=(name=='testing' and testing_action in ('run','complete')
            and callable(getattr(self.context.services.get(name),testing_action,None)))
        # SQL's existing execute(cancelled=...) is a fixed synchronous call.
        # The tracked application path joins its real completion; this does not
        # advertise arbitrary gateway methods as asynchronously cancellable.
        sql_cancel=(_settled_sql_read(frame) and testing_action=='execute'
            and callable(getattr(self.context.services.get(name),'execute',None)))
        if name!='processes' and not testing_cancel and not sql_cancel and getattr(self.context.services.get(name),'supports_cancellation',False) is not True:
            entry['finished']=True
            raise HostError('cancelable_dependency_unavailable')
        local_cancel=threading.Event();done=threading.Event();values=[]
        class Cancellation:
            parent_cancel=cancel
            def is_set(self):return local_cancel.is_set() or cancel.is_set()
        combined=Cancellation()
        from contextvars import copy_context
        context=copy_context()
        def run():
            try:values.append((True,context.run(self._service,frame,principal,deadline,combined,request_state)))
            except BaseException as exc:values.append((False,exc))
            finally:done.set()
        provider=self._start_provider(run)
        cleanup_deadline=None
        try:
            while not done.is_set():
                if combined.is_set() or time.monotonic()>=deadline:
                    local_cancel.set()
                    if cleanup_deadline is None:cleanup_deadline=time.monotonic()+PEER_CLEANUP_SECONDS
                    if not frame.get('local_cancel') or cancel.is_set() or time.monotonic()>=deadline:
                        self._signal_request_cancel(frame['request_id'],cleanup_deadline)
                    if time.monotonic()>=cleanup_deadline:raise HostError('peer_cleanup_pending')
                try:control=self.reader.read(time.monotonic()+.025)
                except HostError as exc:
                    if str(exc)=='request_timeout':continue
                    raise
                if control.get('type')=='service_cancel':
                    self._accept_service_cancel(control,frame['request_id'],controls,active=frame['id'])
                    local_cancel.set()
                elif control.get('type')=='progress' and control.get('request_id')==frame['request_id']:
                    if not combined.is_set() and time.monotonic()<deadline:self._receive_progress(control,principal)
                else:raise HostError('invalid_service_cancel')
        except BaseException:
            local_cancel.set()
            remaining=PEER_CLEANUP_SECONDS if cleanup_deadline is None else max(0,cleanup_deadline-time.monotonic())
            if not done.wait(remaining):
                self._cleanup_required=True
                raise HostError('peer_cleanup_pending') from None
            raise
        finally:
            entry['finished']=True
            if name in ('browser_skill','browser_html') and done.is_set():
                remaining=PEER_CLEANUP_SECONDS if cleanup_deadline is None else max(0,cleanup_deadline-time.monotonic())
                provider.join(remaining)
                if provider.is_alive():
                    self._cleanup_required=True
                    raise HostError('peer_cleanup_pending')
        if not values[0][0]:
            if name not in ('browser_skill','browser_html') and time.monotonic()>=deadline:raise HostError('request_timeout')
            raise values[0][1]
        return values[0][1]

    def _service(self,frame,principal,deadline,cancel,request_state):
        notice=request_state.get('_notification')
        if notice is not None:
            from .execution_scope import execution_scope,require_execution_active
            with execution_scope(deadline=None if math.isinf(deadline) else deadline,cancel_event=cancel):
                value=notice.callback(frame)
                require_execution_active();return value
        if request_state.get('_audit_receiver'):raise HostError('audit_receiver_services_forbidden')
        if self._restricted_scope is not None:raise HostError('cleanup_services_forbidden' if self._cleanup_scope is not None else 'initialization_services_forbidden')
        from .file_access import selected_source_work
        from .execution_scope import execution_scope
        remaining=frame.get('remaining_seconds')
        if remaining is not None:
            if type(remaining) not in (int,float) or not math.isfinite(remaining) or remaining<=0:raise HostError('invalid_service_payload')
            deadline=min(deadline,time.monotonic()+remaining)
        with selected_source_work(), execution_scope(deadline=None if math.isinf(deadline) else deadline,cancel_event=cancel):
            try:
                return self._source_service(frame,principal,deadline,cancel,request_state)
            except (HostError, BrowserSkillError):
                raise
            except RuntimeError as exc:
                # A synchronous provider rejection still owes this RPC a reply.
                # Only fixed categories cross the diagnostic boundary.
                allowed = ('consumer_generation_expired', 'provider_generation_expired')
                detail = exc.args[0] if len(exc.args) == 1 else None
                category = detail if type(detail) is str and detail in allowed else 'provider_exception'
                logging.getLogger(__name__).warning(
                    'process_service_failure plugin=%s request_id=%s category=%s',
                    self.context.plugin_id, frame['request_id'], category)
                raise HostError('public_service_failed') from None

    def _source_service(self,frame,principal,deadline,cancel,request_state):
        background=request_state.get('_background')
        if background is None:return self._service_impl(frame,principal,deadline,cancel,request_state)
        payload=frame.get('payload')
        if not isinstance(payload,dict):raise HostError('invalid_service_payload')
        try:
            with background.callback(frame.get('service'),payload) as callback_id:
                request_state['_background_callback_id']=callback_id
                try:return self._service_impl(frame,principal,deadline,cancel,request_state)
                finally:request_state.pop('_background_callback_id',None)
        except ValueError as exc:raise HostError(str(exc) if str(exc) in BACKGROUND_ERRORS|{'request_timeout'} else 'public_service_failed') from None

    def _service_impl(self,frame,principal,deadline,cancel,request_state):
        # Service names/operations are a public allowlist. No worker-supplied identity.
        if frame.get('service') == 'peer_origin':
            # Private supervisor round trip: the worker supplies no source,
            # tenant or account. Recheck the original live host scope now.
            if frame.get('payload') != {}:
                raise PermissionError('invalid_peer_origin')
            return {'valid': _peer_origin_frame(principal) is not None}
        if frame.get('service')=='host_authorization':
            from .process_authorization import authorization_digest
            from .host_authorization import HostCallAuthorization,HostControlAuthorization,AccountIdentityPageRequest
            payload=frame.get('payload')
            binding=request_state.get('_host_authorization')
            if (type(payload) is not dict or set(payload)!={'action','request_digest'}
                    or payload['action']!='require' or type(payload['request_digest']) is not str
                    or binding is None):raise PermissionError('host_authorization_required')
            proof,operation,original,actor,config=binding
            if payload['request_digest']!=authorization_digest(operation,original,actor,config):
                raise PermissionError('host_authorization_request_mismatch')
            # Run on the original executor thread, retaining its opaque proof,
            # generation, current authorization, cancellation and absolute limit.
            if type(proof) is HostCallAuthorization:
                proof.require(operation,original,actor,config)
            elif type(proof) is HostControlAuthorization and operation=='control':
                page=original['request']
                proof.require(original['action'],AccountIdentityPageRequest(page['limit'],page['after']))
            else:raise PermissionError('host_authorization_required')
            return {'authorized':True}
        if principal is None:raise PermissionError('trusted_principal_required')
        name=frame.get('service');payload=frame.get('payload')
        try:
            require_service_declaration(self.context.manifest.metadata, name)
        except ServiceContractError as exc:
            raise HostError(str(exc)) from None
        if not isinstance(payload,dict):raise HostError('invalid_service_payload')
        if name=='current_identity':
            if payload != {'action':'current'}:raise HostError('invalid_current_identity_request')
            service=self.context.services.get(name)
            if not callable(getattr(service,'current',None)):raise HostError('current_identity_unavailable')
            try:
                return plain_result(service.current(principal,cancel_event=cancel,deadline=deadline))
            except ValueError as exc:
                code=str(exc)
                raise HostError(code if code in ('request_cancelled','request_timeout') else 'current_identity_unavailable') from None
        if name=='authority_receipts':
            from .process_services import authority_receipt_call
            return authority_receipt_call(self.context,payload,principal,cancel_event=cancel,deadline=deadline)
        if name in ('backup_registry','backup_cipher'):
            admission=self.context.services.get('background_tasks')
            if admission is not None and callable(getattr(admission,'check_backup_admission',None)):
                admitted_scope=admission.check_backup_admission(principal,name,payload)
            else:admitted_scope=None
            from .backup import BackupTransferSession
            session=request_state.get('_backup_transfers')
            if session is None:
                try:session=BackupTransferSession(self.context,principal,cancel,deadline)
                except ValueError as exc:raise HostError('backup_budget_unavailable' if str(exc)=='backup_budget_unavailable' else 'public_service_failed') from None
                request_state['_backup_transfers']=session
            def transfer(budget=None):
                try:value=plain_result(session.call(name,payload,principal))
                except (ValueError,PermissionError,TimeoutError) as exc:
                    allowed={'revision_conflict','cancelled','backup_deadline_exceeded','backup_quota_exceeded',
                        'backup_budget_unavailable','backup_transfer_busy','backup_transfer_closed','invalid_backup_budget','backup_transfer_quota_exceeded',
                        'backup_streaming_cipher_required','backup_control_invalid','backup_file_invalid','invalid_backup_file_kind',
                        'provider_version_mismatch','backup_provider_metadata_invalid','backup_authority_revoked','backup_authority_unavailable','backup_handle_forbidden',
                        'backup_target_disabled','backup_provider_generation_changed','backup_plan_changed','provider_not_registered','provider_not_ready',
                        'backup_digest_mismatch','backup_binding_forbidden','invalid_backup_chunk','backup_offset_conflict',
                        'backup_transfer_sealed','backup_transfer_unsealed','backup_restore_already_committed',
                        'invalid_backup_action','invalid_backup_relative_name','block_corrupt','backup_key_missing',
                        'original_missing','original_changed','snapshot_changed','backup_tenant_authorization_required'}
                    raise HostError(str(exc) if str(exc) in allowed else 'public_service_failed') from None
                if admitted_scope is not None and name=='backup_registry' and payload.get('action')=='list':
                    value=dict(value,items=[item for item in value['items'] if item in admitted_scope['provider_ids']])
                if name=='backup_registry' and payload.get('action')=='restore':
                    return _RecordWriteResult(value,{'service':name,'action':'restore','result':value})
                return value
            if name=='backup_registry' and payload.get('action')=='restore':
                self._reserve_effect(request_state,frame,65536)
                return write_call(transfer,cancel,deadline)
            return transfer()
        if name=='resource_context':
            from .process_services import resource_context_call
            return resource_context_call(self.context,payload,principal)
        from .process_services import APPLICATION_SERVICE_NAMES,application_service_call,application_service_mutates
        if name in APPLICATION_SERVICE_NAMES and (name!='plugin_settings' or payload.get('action')=='update_for_tenant'):
            persistent=application_service_mutates(name,payload) and name!='testing'
            if persistent:self._reserve_effect(request_state,frame,16384)
            def application_call(budget=None):
                try:
                    value=plain_result(application_service_call(self.context,name,payload,principal,
                        cancel_event=cancel,deadline=None if math.isinf(deadline) else deadline))
                except ValueError as exc:
                    if type(exc) is ValueError and _database_management_error(name,payload,str(exc)):
                        raise HostError(str(exc)) from None
                    if (type(exc) is ValueError and name=='resource_share'
                            and payload.get('action') in ('describe','validate_grant')
                            and str(exc) in _RESOURCE_SHARE_READ_ERRORS):
                        raise HostError(str(exc)) from None
                    raise
                if not persistent:return value
                committed=False
                if isinstance(value,dict):
                    if name=='plugin_settings':committed=value.get('ok') is True and type(value.get('revision')) is int
                    elif name=='file_share':committed=value.get('ok') is True and isinstance(value.get('copy_id') or value.get('file_id'),str)
                    elif name=='development_feedback':committed=isinstance(value.get('id'),str) and isinstance(value.get('revision'),str)
                    elif name=='database':
                        action=payload.get('operation')
                        committed=(isinstance(value.get('id'),str) if action in ('connection_save','grant_save') else value.get('changed') is True)
                if not committed:return value
                keys={'id','revision','changed','connection_id','file_id','copy_id','recipients','duplicate','status'}
                receipt={key:item for key,item in value.items() if key in keys}
                return _ApplicationWriteResult(value,{'service':name,'action':payload.get('operation') if name=='database' else payload['action'],'result':receipt})
            if _settled_application_read(frame):
                return self._read_with_provider_cleanup(application_call, cancel, deadline)
            return (write_call(application_call,cancel,deadline) if application_service_mutates(name,payload)
                    else bounded_read(application_call,cancel,deadline))
        if name=='memory_source_access':
            source=payload.get('source')
            if (set(payload)!={'source'} or type(source) is not dict or set(source)!={'project_id'}
                    or type(source['project_id']) is not str or not 1<=len(source['project_id'])<=200):
                raise HostError('invalid_service_payload')
            service=self.context.services.get(name)
            if not callable(service):raise HostError('public_service_unavailable')
            return bounded_read(lambda:service(principal,source) is True,cancel,deadline)
        if name=='processes':
            from .fixed_process_specs import fixed_process_call
            return fixed_process_call(self,payload,cancel,deadline)
        if name in ('call_progress_v2','call_progress_v3'):
            if cancel.is_set() or time.monotonic()>=deadline:return {'accepted':False,'reason':'closed'}
            from .call_progress import CallProgressService
            return CallProgressService(version=3 if name=='call_progress_v3' else 2).invoke(payload,principal,cancel_event=cancel)
        if name=='file_access' and payload.get('action')=='read':
            service=self.context.services.get(name)
            if service is None:raise HostError('public_service_unavailable')
            path=payload.get('path')
            if not isinstance(path,str):raise HostError('invalid_file_access_request')
            if not Path(path).is_absolute():
                workspace=getattr(self.context,'workspace_dir',None)
                if workspace is None:raise PermissionError('file_access_denied')
                path=str(Path(workspace)/path)
            try:
                return plain_result(service.read_chunk({**payload,'path':path},principal,
                    cancel_event=cancel,deadline=None if math.isinf(deadline) else deadline))
            except (ValueError,OSError) as exc:
                code=str(exc)
                raise HostError(code if code in {'invalid_file_access_request','canonical_absolute_path_required',
                    'request_cancelled','request_timeout','file_source_changed','regular_file_required',
                    'secure_file_read_unavailable'} else 'file_access_denied') from None
        if name == 'file_access' and payload.get('action') in ('stage','write_chunk'):
            # A tiny local mutation must finish in the request thread. Never
            # abandon it in bounded_read: the trusted grant owns its cleanup.
            if cancel.is_set():raise HostError('request_cancelled')
            if time.monotonic() >= deadline:raise HostError('request_timeout')
            service = self.context.services.get('file_access')
            if service is None:raise HostError('public_service_unavailable')
            try:
                value=plain_result(service.stage(payload,principal) if payload['action']=='stage' else
                    service.write_chunk(payload,principal,cancel_event=cancel,deadline=deadline))
            except (PermissionError, HostError):raise
            except (ValueError,OSError) as exc:
                code=str(exc)
                safe=code in ('request_cancelled','request_timeout','file_output_size_conflict','file_output_offset_conflict') or code.startswith('quota_exceeded_')
                raise HostError(code if safe else 'public_service_failed') from None
            if cancel.is_set():raise HostError('request_cancelled')
            if time.monotonic() >= deadline:raise HostError('request_timeout')
            return value
        if name=='tasks':
            return task_dialogue_call(self.context,payload,principal,cancel,deadline)
        if name=='background_tasks':
            service=self.context.services.get(name)
            if service is None:raise HostError('background_unavailable')
            try:
                return plain_result(service.invoke(payload,principal,plugin_id=self.context.plugin_id,
                    run=request_state.get('_background'),cancel_event=cancel,deadline=deadline,**({'original_request':request_state.get('_original_request'),'request_state':request_state} if self.context.plugin_id=='backup' else {})))
            except ValueError as exc:raise HostError(str(exc) if str(exc) in BACKGROUND_ERRORS else 'invalid_background_request') from None
        if name=='audit_receipts':
            service = self.context.services.get(name)
            method = getattr(service, 'request', None)
            if not callable(method): method = getattr(service, 'prepare', None)
            if not callable(method): raise HostError('audit_receipt_unavailable')
            # Only this authenticated parent owns the installed fixed binding.
            # No ordinary payload can select/recover an installation or identity.
            try:
                return plain_result(method(payload, principal, plugin_id=self.context.plugin_id,
                    installation=getattr(self, '_audit_installation', None), cancel_event=cancel, deadline=deadline))
            except ValueError as exc:
                code = str(exc)
                allowed = code in AUDIT_RECEIPT_ERRORS or code in ('request_cancelled', 'request_timeout')
                raise HostError(code if allowed else 'audit_receipt_unavailable') from None
        if name=='audit':
            from re import fullmatch as audit_fullmatch
            # Reserve the bounded intermediate receipt before allowing its source commit.
            self._reserve_effect(request_state,frame,512)
            try:
                value=plain_result(emit_audit(self.context,payload,principal,cancel_event=cancel,deadline=deadline))
                success=(type(value) is dict and set(value)=={'recorded','event_id','operation_id'} and value['recorded'] is True)
                pending=(type(value) is dict and set(value)=={'recorded','event_id','operation_id','pending','committed'}
                         and value['recorded'] is False and value['pending'] is True and value['committed'] is True)
                if ((success or pending) and type(value.get('event_id')) is str
                        and audit_fullmatch('[a-f0-9]{32}',value['event_id'])
                        and value.get('operation_id')==payload.get('operation_id')):
                    # This commits only the audit fact, never the caller's whole business.
                    return _RecordWriteResult(value,{'service':'audit','action':'emit','result':dict(value)})
                return value
            except ValueError as exc:
                code=str(exc)
                raise HostError(code if code in AUDIT_ERRORS or code in ('request_cancelled','request_timeout') else 'public_service_failed') from None
        if name=='embeddings':
            try:
                return cancellable_service(self.context,name,payload,principal,cancel,deadline)
            except ValueError as exc:
                code=str(exc)
                allowed={'request_cancelled','request_timeout','embedding_busy','embedding_unavailable','embedding_asset_mismatch','embedding_input_limit','invalid_embedding_request','embedding_execution_failed','invalid_embedding'}
                raise HostError(code if code in allowed else 'public_service_failed') from None
        if name=='outputs':
            from .outputs import output_service,OutputError,OUTPUT_ERRORS
            try:service=output_service(self.context.services.get(name))
            except (OutputError,RuntimeError):raise HostError('dependency_unavailable') from None
            try:
                value=service.invoke(payload,principal,cancel_event=cancel,deadline=None if math.isinf(deadline) else deadline,producer=self.context.plugin_id)
            except OutputError as exc:
                raise HostError(str(exc) if str(exc) in OUTPUT_ERRORS else 'public_service_failed') from None
            return _OutputsWriteResult(value) if payload.get('action')=='publish' else value
        if name in ('file_intake','storage_budget'):
            service=self.context.services.get(name)
            method=getattr(service,'request' if name=='storage_budget' else 'invoke',None)
            if method is None or getattr(service,'supports_cancellation',False) is not True:
                raise HostError('cancelable_dependency_unavailable')
            try:
                return plain_result(method(payload,principal,cancel_event=cancel,deadline=deadline))
            except (ValueError,PermissionError) as exc:
                code=str(exc)
                import re
                raise HostError(code if re.fullmatch(r'[a-z][a-z0-9_]{0,100}',code) else 'public_service_failed') from None
        if name in ('library_uploads','library_files','attachment_cache'):
            service=self.context.services.get(name)
            if service is None or getattr(service,'supports_cancellation',False) is not True:
                raise HostError('cancelable_dependency_unavailable')
            try:
                if name=='library_uploads' and payload.get('action')=='publish':
                    self._reserve_effect(request_state,frame,65536)
                options={'cancel_event':cancel,'deadline':None if math.isinf(deadline) else deadline}
                if name=='library_uploads':
                    from .request_services import RequestUploadService
                    if not isinstance(service,RequestUploadService):raise HostError('dependency_unavailable')
                    options['producer']=self.context.plugin_id
                result=plain_result(service.invoke(payload,principal,**options))
                if (name=='library_uploads' and payload.get('action')=='publish'
                        and isinstance(result,dict) and result.get('state')=='published'
                        and isinstance(result.get('file_ref'),str) and result['file_ref']):
                    return _PublishedFileWriteResult(result)
                return result
            except (ValueError,PermissionError) as exc:
                code=str(exc)
                import re
                raise HostError(code if re.fullmatch(r'[a-z][a-z0-9_]{0,100}',code) else 'public_service_failed') from None
        if name=='library_datasets':
            return dataset_call(self.context,payload,principal,cancel,deadline)
        if name=='library_assets':
            return asset_call(self.context,payload,principal,cancel,deadline)
        if name == 'record':
            if payload.get('action') in ('insert', 'update', 'delete'):
                rows=payload.get('rows')
                ids=[row.get('id','0'*36) for row in rows if isinstance(row,dict)] if payload.get('action') in ('insert','update') and isinstance(rows,list) else payload.get('ids',[])
                self._reserve_effect(request_state,frame,len(json.dumps(ids,ensure_ascii=False).encode())+4096)
                def record_write(budget=None):
                    value=plain_result(record_call(self.context,payload,principal,budget))
                    if not getattr(budget,'record_write_committed',False):return value
                    return _RecordWriteResult(value,{'service':'record','action':payload['action'],
                        'scope':payload.get('scope'),'table':payload.get('table'),
                        'affected_ids':list(budget.record_affected_ids),'result':value})
                return write_call(record_write,cancel,deadline)
            read = lambda: plain_result(record_call(self.context, payload, principal))
            if _settled_record_read(frame):
                return self._read_with_provider_cleanup(read, cancel, deadline)
            return bounded_read(read, cancel, deadline)
        if name == 'record_backup':
            if payload.get('action') == 'restore':
                return write_call(lambda budget=None: plain_result(record_backup_call(self.context, payload, principal, budget)), cancel, deadline)
            return bounded_read(lambda: plain_result(record_backup_call(self.context, payload, principal)), cancel, deadline)
        if name == 'config_supply':
            if payload.get('action') in ('replace','commit_replace'):
                self._reserve_effect(request_state,frame,4096)
                def commit_config(budget=None):
                    value=plain_result(config_supply_call(self.context,payload,principal,request_state,budget))
                    return _RecordWriteResult(value,{'service':'config_supply','action':payload['action'],
                        'config_id':payload.get('config_id'),'result':value})
                return write_call(commit_config,cancel,deadline)
            return bounded_read(lambda: plain_result(config_supply_call(self.context,payload,principal,request_state)),cancel,deadline)
        if name in ('plugin_settings','credentials','file_access','file_sources'):
            # Read-only providers may block. A late read has no right to mutate
            # this request's observed settings or deliver a credential to a worker.
            local_state=dict(request_state)
            if name=='plugin_settings':
                with suppress(Exception):
                    from .workspace_gateway import _diagnostic_mark
                    _diagnostic_mark('process_settings_start')
            try:
                if name=='file_access' and getattr(self.context.services.get(name),'supports_cancellation',False) is True:
                    # Join the actual authorization loop; no detached read can
                    # authorize another path after this parent has cancelled.
                    value=plain_result(self.context.services[name].authorize(payload,principal,cancel_event=cancel,deadline=None if math.isinf(deadline) else deadline))
                elif name=='file_sources' and getattr(self.context.services.get(name),'supports_cancellation',False) is True:
                    # A cancelled source read must physically finish before this
                    # request's lock is released. Never orphan its read thread.
                    value=cancellable_service(self.context,name,payload,principal,cancel,None if math.isinf(deadline) else deadline)
                else:
                    value=bounded_read(lambda:plain_result(read_service(self.context,name,payload,principal,local_state)),cancel,deadline)
            except (HostError,PermissionError):raise
            except Exception as exc:
                code=str(exc) if (name=='file_sources' and str(exc) in DATASET_ERRORS | {'request_cancelled','request_timeout'}) or name=='file_access' and str(exc) in {'request_cancelled','request_timeout'} else 'public_service_failed'
                raise HostError(code) from None
            finally:
                if name=='plugin_settings':
                    with suppress(Exception): _diagnostic_mark('process_settings_end')
            request_state.update(local_state)
            return value
        if name=='plugin_calls':
            action=payload.get('action','call')
            if action=='describe':
                if (set(payload)!={'action','interface','operation'} or not isinstance(payload['interface'],str)
                        or payload['operation'] not in ('query','invoke')):raise HostError('invalid_service_payload')
                if cancel.is_set():raise HostError('request_cancelled')
                if time.monotonic()>=deadline:raise HostError('request_timeout')
                service=self.context.services.get(name)
                describe=getattr(service,'describe',None)
                if not callable(describe):raise HostError('public_service_unavailable')
                return bounded_read(lambda:plain_result(describe(payload['interface'],payload['operation'],principal)),cancel,deadline)
            if action!='call':raise HostError('invalid_service_payload')
            required={'interface','operation','payload'}
            if not required.issubset(payload) or set(payload)-required-{'action','call_id','attempt','source_reads'} or not isinstance(payload['interface'],str) or payload['operation'] not in ('query','invoke') or not isinstance(payload['payload'],dict):raise HostError('invalid_service_payload')
            metadata={key:payload[key] for key in ('call_id','attempt') if key in payload}
            if metadata:
                from .governance_usage import observation
                if 'call_id' not in metadata or metadata['call_id'] is None:raise HostError('invalid_service_payload')
                try:observation(call_id=metadata['call_id'],attempt=metadata.get('attempt',1))
                except ValueError:raise HostError('invalid_service_payload') from None
            if 'source_reads' in payload:metadata['source_reads']=payload['source_reads']
            service=self.context.services.get(name)
            if service is None:raise HostError('public_service_unavailable')
            from contextvars import copy_context
            from .call_progress import call_progress_scope, CallProgressService, ProgressBuffer, _active
            progress_queue=ProgressBuffer()
            progress_lock=threading.Lock()
            outer_progress=CallProgressService()
            observer_context=copy_context()
            outer_scope=_active.get()
            observation_version=3 if outer_scope is not None and outer_scope.version==3 else 2
            def relay(event):
                # Deliver the same structured event to an optional outer observer.
                observer=CallProgressService(version=observation_version) if 'kind' in event else outer_progress
                accepted=observer_context.run(observer.invoke,event,principal)
                if event.get('kind')=='budget' and accepted.get('reason')=='budget_limit':raise ValueError('observation_budget_limit')
                with progress_lock:
                    if not progress_queue.put(event):raise ValueError('observation_budget_limit')
            def drain_progress():
                while not cancel.is_set() and time.monotonic()<deadline:
                    with progress_lock:
                        if not progress_queue:return
                        event=progress_queue.pop()
                    self._send({'type':'progress','version':3 if event.get('kind')=='activity' else 2 if 'kind' in event else 1,'request_id':frame['request_id'],
                                'service_id':frame['id'],'attempt':payload.get('attempt',1),'event':event},deadline,cancel)
            budget_getter=getattr(service,'result_budget',None)
            peer_budget=budget_getter(payload['interface'],payload['operation'],principal) if callable(budget_getter) else None
            request_state['_peer_result_budget']=peer_budget
            request_state['_peer_result_budget_value']=peer_budget
            caller=copy_context()
            # Unlike read-only services, a peer may be writing. Cancellation
            # means its request has settled, not merely that we stopped waiting.
            result=[];done=threading.Event();service_cancel=threading.Event()
            background=request_state.get('_background');callback_id=request_state.get('_background_callback_id')
            if background is not None:background.defer_callback(callback_id)
            class PeerCancellation:
                def is_set(self):return service_cancel.is_set() or cancel.is_set()
            def run():
                try:
                    def invoke_peer():
                        with call_progress_scope(principal,relay,cancel_event=PeerCancellation(),deadline=None if math.isinf(deadline) else deadline,version=observation_version):
                            return service.call(payload['interface'],payload['operation'],payload['payload'],principal,cancel_event=PeerCancellation(),**metadata)
                    result.append((True,plain_result(caller.run(invoke_peer),limit=peer_budget or 2*1024*1024)))
                except Exception as exc:result.append((False,exc))
                finally:
                    try:
                        if background is not None:
                            settled=bool(result) and not (not result[0][0] and str(result[0][1])=='peer_cleanup_pending')
                            background.settle_callback(callback_id,physically_settled=settled)
                    finally:done.set()
            self._start_provider(run)
            cancellation=None
            while not done.wait(.025):
                drain_progress()
                if cancel.is_set():cancellation='request_cancelled'
                elif time.monotonic()>=deadline:cancellation='request_timeout'
                if cancellation:
                    cleanup_deadline=time.monotonic()+PEER_CLEANUP_SECONDS
                    if not frame.get('local_cancel') or getattr(cancel,'parent_cancel',cancel).is_set() or time.monotonic()>=deadline:
                        self._signal_request_cancel(frame['request_id'],cleanup_deadline)
                    service_cancel.set()
                    if not done.wait(max(0,cleanup_deadline-time.monotonic())):
                        self._cleanup_required=True
                        raise HostError('peer_cleanup_pending')
                    break
            drain_progress()
            # A nested peer can still be running after this target thread exits.
            # Never replace that evidence with our own cancelled/timeout result.
            if not result[0][0] and isinstance(result[0][1],HostError) and str(result[0][1])=='peer_cleanup_pending':
                self._cleanup_required=True
                raise result[0][1]
            if cancel.is_set():raise HostError('request_cancelled')
            if cancellation or time.monotonic()>=deadline:raise HostError(cancellation or 'request_timeout')
            if not result[0][0]:
                if isinstance(result[0][1],(HostError,PermissionError)):raise result[0][1]
                raise HostError('public_service_failed') from None
            return result[0][1]
        if name in ('browser_skill','browser_html'):
            result=[];done=threading.Event();service_cancel=threading.Event()
            from contextvars import copy_context
            from .execution_scope import execution_scope
            caller=copy_context()
            browser_scope=object()
            class Cancellation:
                def is_set(self):return service_cancel.is_set() or cancel.is_set()
            def run():
                try:
                    if name=='browser_html':
                        from .process_services import browser_html_call
                        value=browser_html_call(self.context,payload,principal,Cancellation(),deadline)
                    else:value=browser_call(self.context,payload,principal,request_state,Cancellation(),deadline)
                    result.append((True,value))
                except Exception as exc:result.append((False,exc))
                finally:done.set()
            def scoped_run():
                token=_browser_request_scope.set(browser_scope)
                try:
                    with execution_scope(deadline=None if math.isinf(deadline) else deadline,
                                         cancel_event=Cancellation()):run()
                except Exception as exc:
                    result.append((False,exc));done.set()
                finally:_browser_request_scope.reset(token)
            provider=self._start_provider(lambda:caller.run(scoped_run))
            cancellation=None
            while not done.wait(.025):
                if cancel.is_set():cancellation='request_cancelled'
                if time.monotonic()>=deadline:cancellation='request_timeout'
                if cancellation:
                    service_cancel.set();done.wait()
                    break
            provider.join()
            if time.monotonic()>=deadline:cancellation='request_timeout'
            elif cancel.is_set():cancellation='request_cancelled'
            if not result[0][0]:
                exc=result[0][1]
                from .cordis_host import CordisInvocationInterrupted
                clean=False
                if type(exc) is CordisInvocationInterrupted:
                    receipt=exc.receipt
                    clean=(isinstance(receipt,dict) and receipt.get('status')=='cancelled'
                        and receipt.get('interruption_reason') in (None,'native_timeout','request_cancelled')
                        and ('error' not in receipt or isinstance(receipt['error'],dict)
                            and receipt['error'].get('code') in ('native_timeout','request_cancelled')))
                    if clean and receipt.get('interruption_reason')=='native_timeout':
                        cancellation=cancellation or 'request_timeout'
                elif type(exc) is _InterruptedProcessResult:
                    clean=(exc.browser_scope is browser_scope
                        and isinstance(exc.service,ProcessPlugin) and exc.handle is exc.service.handle
                        and exc.interruption in ('request_timeout','request_cancelled'))
                    if clean and exc.interruption=='request_timeout':
                        cancellation=cancellation or 'request_timeout'
                elif type(exc) is BrowserSkillError:
                    clean=str(exc) in ('cancelled','browser_timeout')
                    if str(exc)=='cleanup_required':self._cleanup_required=True
                # An exited callback is not proof that it exited successfully.
                if not clean or not cancellation:raise exc
            if cancellation:
                request_state['_browser_interruption']=(frame['id'],cancellation)
                raise HostError(cancellation)
            if not result[0][0]:
                exc=result[0][1]
                if isinstance(exc,(BrowserSkillError,HostError,PermissionError)):raise exc
                raise HostError('public_service_failed')
            return plain_result(result[0][1])
        if name=='models':
            bridge=self.context.services.get('models')
            if not getattr(bridge,'host_model_facade',False):raise HostError('model_unavailable')
            operation=frame.get('model_operation','complete')
            if operation not in {'complete','selection','complete_internal','execution_budget'}:
                raise HostError('unsupported_model_operation')
            if operation=='selection' and payload:
                raise HostError('invalid_model_selection')
            if operation in {'complete','complete_internal'} and (payload.get('stream') is not False or payload.get('tools') or payload.get('tool_choice')):
                raise HostError('unsupported_model_operation')
            selection=frame.get('model_selection') or {}
            if not isinstance(selection,dict) or set(selection)-{'requested_model','purpose','timeout_s','method_id','freeze',
                                                              'routing_intent','requires_images'}:
                raise HostError('invalid_model_selection')
            if 'freeze' in selection and (operation!='selection' or type(selection['freeze']) is not bool):raise HostError('invalid_model_selection')
            if operation=='execution_budget' and (payload or selection):raise HostError('invalid_model_budget_request')
            research_scope = request_state.get('_model_routing_continuation') is True
            routing_options = {}
            if {'routing_intent','requires_images'} & selection.keys():
                if (not research_scope or operation != 'selection' or selection.get('freeze') is not True
                        or selection.get('routing_intent') != 'confirmed_research'
                        or selection.get('requires_images',False) is not False
                        or selection.get('requested_model') is not None):
                    raise HostError('invalid_model_selection')
                routing_options['routing_intent'] = 'confirmed_research'
            from .model_service import model_scope
            request_deadline=request_state.get('_request_deadline',deadline)
            deadline=min(deadline,time.monotonic()+350)
            remaining=deadline-time.monotonic()
            if remaining<=0:raise HostError('request_timeout')
            requested_timeout=selection.get('timeout_s')
            if requested_timeout is not None:
                if isinstance(requested_timeout,bool) or not isinstance(requested_timeout,(int,float)) or requested_timeout<=0:raise HostError('invalid_model_selection')
                remaining=min(remaining,requested_timeout)
            method_id=selection.get('method_id')
            if operation=='complete_internal':
                from .governance import internal_ai_catalog
                catalog=internal_ai_catalog(self.context.manifest.metadata)
                if not isinstance(method_id,str) or not any(item['id']==method_id for item in (catalog or {}).get('items',[])):
                    raise HostError('undeclared_ai_method')
            elif method_id is not None:
                raise HostError('invalid_model_selection')
            suffix = (':'+method_id if operation=='complete_internal' else ':continuation' if research_scope else '')
            consumer='plugin:'+self.context.plugin_id+suffix
            with model_scope(bridge,principal.tenant_id,principal.account_id,
                    deadline=None if math.isinf(deadline) else deadline,cancel_event=cancel,_request_state=request_state,
                    _request_deadline=None if math.isinf(request_deadline) else request_deadline,consumer=consumer,
                    principal=principal,_isolated_request=research_scope,
                    isolate_selection=operation=='complete_internal' and selection.get('requested_model') not in (None,'','main')):
                try:
                    kwargs={'requested_model':selection.get('requested_model'),'purpose':selection.get('purpose'),'timeout_s':remaining,'cancel_event':cancel}
                    if 'freeze' in selection:kwargs['freeze']=selection['freeze']
                    kwargs.update(routing_options)
                    if operation=='execution_budget':return plain_result(bridge.execution_budget())
                    return plain_result(bridge.selection(**kwargs) if operation=='selection' else bridge.complete(payload,**kwargs))
                except Exception as error:
                    code={'model_cancelled':'request_cancelled','cancelled':'request_cancelled','model_timeout':'request_timeout','timeout':'request_timeout','request_timeout':'request_timeout','request_cancelled':'request_cancelled'}.get(str(error),str(error) if str(error) in {'model_disabled','model_unavailable','model_not_found','model_selection_conflict','model_scope_unavailable'} else str(error) if operation=='execution_budget' and str(error) in {'model_budget_unavailable','model_identity_unavailable'} else 'public_service_failed')
                    raise HostError(code) from None
        if name!='memory_contributions':raise HostError('undeclared_service')
        service=self.context.services.get(name)
        if getattr(service,'supports_cancellation',False) is not True:raise HostError('cancelable_dependency_unavailable')
        if payload.get('source_plugin')!=self.context.plugin_id:raise PermissionError('untrusted_source')
        result=[];done=threading.Event();service_cancel=threading.Event()
        def run():
            try:result.append((True,service.invoke(payload,principal,cancel_event=service_cancel)))
            except Exception:result.append((False,None))
            finally:done.set()
        self._start_provider(run)
        cancellation=None
        while not done.wait(.025):
            if cancel and cancel.is_set():cancellation='request_cancelled'
            if time.monotonic()>=deadline:cancellation='request_timeout'
            if cancellation:
                service_cancel.set()
                # A cancelable bridge must return with no pending writes. Do not
                # declare cancellation complete while its transaction is alive.
                done.wait()
                raise HostError(cancellation)
        if cancel and cancel.is_set():raise HostError('request_cancelled')
        if not result[0][0]:raise HostError('public_service_failed')
        return result[0][1]
    def _signal_request_cancel(self,request_id,deadline=None):
        if not getattr(self,'_request_cancel',False):return False
        if getattr(self,'_cancelled_request_id',None)!=request_id:
            try:
                self._send({'type':'request_cancel','version':1,'id':request_id,'attempt':1},min(time.monotonic()+2,deadline or float('inf')),None)
            except (OSError,ValueError,HostError):
                # A failed control may have written half a frame. Never append
                # a fallback or replay it into a possibly damaged pipe.
                self._fail()
                raise HostError('worker_control_failed') from None
            self._cancelled_request_id=request_id
        return True

    def _finish_cancelled_business(self,request_id,error):
        if getattr(self,'_active_operation',None) not in getattr(self,'_cancellable_operations',()):return False
        deadline=time.monotonic()+5
        if not self._signal_request_cancel(request_id,deadline):return False
        try:
            for _ in range(32):
                reply=self.reader.read(deadline,None)
                if reply.get('request_id',reply.get('id'))!=request_id:return False
                if reply.get('type')=='result':
                    self._cancelled_terminal = reply
                    return type(reply.get('ok')) is bool
                if reply.get('type')=='progress':continue
                if reply.get('type')!='service':return False
                self._send({'type':'service_result','id':reply['id'],'ok':False,'error':error},deadline,None)
            return False
        except (OSError,ValueError,HostError):return False

    def _finish_cancelled_service(self, frame, request_id, error, *, response_pending=True, background=None, controls=None):
        # _service has already joined/terminated these providers' request work.
        # Other providers do not yet promise that cancellation has settled.
        if not _cancel_settled_service(frame):
            return False
        if self.shutdown.is_set() or getattr(self, '_cleanup_required', False):
            return False
        deadline = time.monotonic() + 5
        try:
            controlled=self._signal_request_cancel(request_id,deadline) and getattr(self,'_active_operation',None) in getattr(self,'_cancellable_operations',())
            if not controlled and not response_pending and background is None:
                # A sent success can have resumed arbitrary business work.
                # Reuse only when a terminal or blocked callback is already
                # available, never wait for running business to write late.
                if b'\n' not in self.reader.buffer and not select.select([self.reader.stream],[],[],0)[0]:
                    return False
            for _ in range(32):
                if response_pending:
                    self._send({'type': 'service_result', 'id': frame['id'],
                                'ok': False, 'error': error}, deadline, None)
                frame = self.reader.read(deadline)
                if frame.get('request_id', frame.get('id')) != request_id:
                    return False
                if frame.get('type') == 'service_cancel':
                    self._accept_service_cancel(frame,request_id,controls)
                    response_pending=False
                    continue
                if frame.get('type') == 'result':
                    self._cancelled_terminal = frame
                    return type(frame.get('ok')) is bool
                if frame.get('type') != 'service':
                    return False
                if background is not None and frame.get('service')=='background_tasks' and isinstance(frame.get('payload'),dict) and frame['payload'].get('action')=='write_end':
                    try:
                        value=background.write_call(frame['payload'])
                        self._send({'type':'service_result','id':frame['id'],'ok':True,'result':value},deadline,None)
                    except ValueError:
                        self._send({'type':'service_result','id':frame['id'],'ok':False,'error':'invalid_background_receipt'},deadline,None)
                    response_pending=False;continue
                response_pending=True
                # Refuse further callbacks. Never execute or replay business work.
            return False
        except (OSError, ValueError, HostError):
            return False

    def _finish_dataset_commit(self, frame, request_id, committed_callback_id, receipt, *, response_pending):
        """Commit won before cancellation; deliver its authoritative receipt.

        Drain only the terminal reply. Further callbacks are refused, never
        executed. If the worker cannot finish, reset it but retain the receipt.
        """
        deadline=time.monotonic()+5
        refused_callback = response_pending and frame.get('id') != committed_callback_id
        try:
            if response_pending:
                committed_callback = frame.get('id') == committed_callback_id
                response = ({'type':'service_result','id':frame['id'],'ok':True,'result':receipt} if committed_callback else
                            {'type':'service_result','id':frame['id'],'ok':False,'error':'request_cancelled'})
                self._send(response,deadline,None)
            for _ in range(32):
                reply=self.reader.read(deadline,None)
                if reply.get('request_id',reply.get('id'))!=request_id:raise HostError('invalid_response_id')
                if reply.get('type')=='result':
                    result=reply.get('result')
                    if not refused_callback and reply.get('ok') and isinstance(result,dict) and result.get('ok') and result.get('result')==receipt:
                        return result
                    break
                if reply.get('type')!='service':break
                refused_callback = True
                self._send({'type':'service_result','id':reply['id'],'ok':False,'error':'request_cancelled'},deadline,None)
        except (OSError,ValueError,HostError):
            pass
        return self._dataset_commit_failure(receipt)

    def _dataset_commit_failure(self, receipt):
        self._fail()
        return {'ok':True,'result':receipt,'error':None,'warning':'commit_completed_worker_reset',
                'commit_completed':True,'execution_complete':False}

    @staticmethod
    def _reserve_effect(state,frame,size):
        effects=state.get('_effects',[])
        if any(effect['callback_id']==frame['id'] for effect in effects):raise HostError('duplicate_service_callback')
        used=sum(len(json.dumps(effect,ensure_ascii=False).encode()) for effect in effects)
        if len(effects)>=32 or size+used>MAX_FRAME:raise HostError('commit_receipt_limit')

    def _intermediate_commit_failure(self,receipt,effects):
        self._fail()
        return {'ok':False,'result':receipt,'error':'execution_incomplete','warning':'commit_completed_worker_reset',
            'commit_completed':True,'execution_complete':False,'effects':list(effects)}

    def _is_dialogue_memory_commit(self, operation, payload, principal):
        if operation != 'invoke' or payload.get('op') != 'commit':
            return False
        source = get_call_source(principal)
        if source is None or source.kind != 'user' or source.label != 'dialogue_personal_memory.v1' or not source.conversation_ref:
            return False
        metadata = self.context.manifest.metadata
        hosting = metadata.get('hosting') or {}
        declaration = hosting.get('dialogue_personal_memory')
        if type(declaration) is not dict or set(declaration) != {'schema_version', 'action', 'purpose', 'interface'}:
            return False
        action, purpose = payload.get('action'), payload.get('purpose')
        return (type(declaration['schema_version']) is int and declaration['schema_version'] == 1
                and isinstance(action, str) and action and action == declaration['action']
                and action in (metadata.get('actions') or ())
                and isinstance(purpose, str) and purpose and purpose == declaration['purpose']
                and declaration['interface'] in (hosting.get('public_interfaces') or {}).get('provides', ()))

    def _request(self,operation,payload,principal=None,config=None,cancel_event=None,*,host_authorization=None,control_authorization=None,_invocation_cleanup=None,audit_receiver_authorization=None,notification_authorization=None,_invocation=None):
        from .process_cleanup import CLEANUP_OPERATIONS
        from .audit_receiver import AuditReceiverBinding
        if operation=='system_notification':
            from .system_notifications import NotificationBinding
            if (type(notification_authorization) is not NotificationBinding or principal is not None or config is not None
                    or host_authorization is not None or control_authorization is not None or self._restricted_scope is not None
                    or self._cleanup_scope is not None or self._initialization_scope is not None):raise PermissionError('trusted_notification_required')
            notification_authorization.require(self)
        elif notification_authorization is not None:raise PermissionError('notification_operation_required')
        if operation=='audit_receive':
            if (type(audit_receiver_authorization) is not AuditReceiverBinding or principal is not None
                    or config is not None or host_authorization is not None or control_authorization is not None
                    or self._restricted_scope is not None):raise PermissionError('trusted_audit_receiver_required')
            audit_receiver_authorization.require(self)
        elif audit_receiver_authorization is not None:raise PermissionError('audit_receiver_operation_required')
        if self._initialization_scope is not None:
            if operation!="initialization_plan" or principal is not None or config is not None or host_authorization is not None or control_authorization is not None:raise PermissionError("initialization_operation_required")
            self._initialization_scope.check(self)
        elif operation=="initialization_plan":raise PermissionError("initialization_receiver_required")
        if self._cleanup_scope is not None:
            if operation not in CLEANUP_OPERATIONS or principal is not None or config is not None or host_authorization is not None or control_authorization is not None:
                raise PermissionError('cleanup_operation_required')
            self._cleanup_scope.check(self)
        elif operation in CLEANUP_OPERATIONS:raise PermissionError('cleanup_receiver_required')
        if self.health()['state']!='ready':raise HostError('worker_unavailable')
        if config is not None and not isinstance(config,dict):raise HostError('invalid_config')
        configured_cancel=config.get('cancel_event') if isinstance(config,dict) else None
        if configured_cancel is not None and not isinstance(configured_cancel,threading.Event):raise HostError('invalid_cancel_event')
        safe_config=plain_result({key:value for key,value in (config or {}).items() if key!='cancel_event'})
        from .execution_scope import current_execution_deadline,current_execution_cancel,require_execution_active
        require_execution_active()
        external_cancel=cancel_event
        inherited_cancel=current_execution_cancel()
        shutdown=self.shutdown
        backup_cancel=threading.Event() if self.context.plugin_id=='backup' else None
        class Cancellation:
            def is_set(self):return bool(backup_cancel and backup_cancel.is_set()) or shutdown.is_set() or bool(external_cancel and external_cancel.is_set()) or bool(configured_cancel and configured_cancel.is_set()) or bool(inherited_cancel and inherited_cancel.is_set())
        cancel_event=Cancellation()
        from .execution_scope import select_action_timeout
        try:timeout=select_action_timeout(self.timeout,self.execution_actions,self.action_timeouts,self.default_action,operation,payload)
        except ValueError as error:raise HostError(str(error)) from None
        started=time.monotonic();deadline=min(current_execution_deadline(),math.inf if timeout is None else started+timeout)
        if self._restricted_scope is not None:deadline=min(deadline,self._restricted_scope.deadline)
        with suppress(Exception): from .workspace_gateway import _diagnostic_mark
        with suppress(Exception): _diagnostic_mark('process_lock_start')
        if self._is_dialogue_memory_commit(operation, payload, principal):
            # The host already checked the current permission and switches.
            # A caller must get a fresh decision before trying a busy worker again.
            if cancel_event.is_set():raise HostError('request_cancelled')
            if not self.lock.acquire(blocking=False):
                return {'ok': True, 'result': {'saved': False, 'retryable': True, 'reason': 'write_busy'}}
        else:
            wait = _invocation.process_wait if _invocation is not None else None
            if wait is not None:
                wait.begin()
            while not self.lock.acquire(timeout=.05):
                if cancel_event.is_set() or (wait is not None and wait.interruption is not None):
                    raise HostError('request_cancelled')
                if time.monotonic()>=deadline:raise HostError('request_timeout')
            if wait is not None and not wait.claim():
                self.lock.release()
                raise HostError('request_cancelled')
        with suppress(Exception): _diagnostic_mark('process_lock_acquired')
        if self._restricted_scope is not None:
            try:self._restricted_scope.check(self)
            except BaseException:
                self.lock.release();raise
        if audit_receiver_authorization is not None:
            try:audit_receiver_authorization.require(self)
            except BaseException:
                self.lock.release();raise
        if notification_authorization is not None:
            try:notification_authorization.require(self)
            except BaseException:
                self.lock.release();raise
        background=active_background.get()
        if background is not None:
            try:background.validate(self.context.plugin_id,principal,operation,payload,self.health().get('loaded_artifact_digest'))
            except BaseException:
                self.lock.release();raise
            deadline=min(deadline,background.deadline)
        services=set();error='';outcome='transport_failed';request_state={'_background':background,'_request_deadline':deadline,'_audit_receiver':audit_receiver_authorization is not None,'_notification':notification_authorization}
        authority_kind=None
        if host_authorization is not None:
            from .host_authorization import HostCallAuthorization,supports_host_authorization
            if type(host_authorization) is not HostCallAuthorization or not supports_host_authorization(self.context.manifest.metadata):
                self.lock.release();raise PermissionError('host_authorization_required')
            authority_kind='call'
            request_state['_host_authorization']=(host_authorization,operation,payload,principal,config)
        elif control_authorization is not None:
            from .host_authorization import HostControlAuthorization,parse_host_controls
            if (type(control_authorization) is not HostControlAuthorization or operation!='control'
                    or payload['action'] not in dict(parse_host_controls(self.context.manifest.metadata))):
                self.lock.release();raise PermissionError('host_control_required')
            authority_kind='control'
            request_state['_host_authorization']=(control_authorization,operation,payload,None,{})
        request_started=False;settled=False
        captured_handle = self.handle
        browser_parent_scope = _browser_request_scope.get()
        self._cancelled_terminal = None
        if _invocation_cleanup is not None:
            from .public_services import _InvocationCleanup
            if (type(_invocation_cleanup) is not _InvocationCleanup
                    or _invocation_cleanup._service is not self
                    or _invocation_cleanup._handle is not captured_handle):
                self.lock.release();raise PermissionError('cleanup_attempt_instance_mismatch')
        committed_receipt=None
        committed_callback_id=None
        intermediate_file_commit=False
        request_state['_original_request']=payload
        metadata = self.context.manifest.metadata if self.context.manifest else {}
        if (background is not None and
                metadata.get('hosting',{}).get('model_routing') == {'continuation':'confirmed_research'}):
            from .background_tasks import continuation_contract
            try:
                continuation = continuation_contract(metadata)
            except BaseException:
                self.lock.release()
                raise
            if (continuation and continuation.get('long_running') is True and
                    background.action == continuation['execute_action']):
                request_state['_model_routing_continuation'] = True
        if backup_cancel is not None:
            request_state['_backup_cancel']=backup_cancel
            request_state['_backup_done']=threading.Event()
        effects=request_state['_effects']=[]
        cleanup_lock=threading.RLock()
        def close_request_resources():
            errors=[]
            from .model_service import close_model_request_state
            try:close_model_request_state(request_state)
            except BaseException as close_error:errors.append(close_error)
            backup=request_state.get('_backup_transfers')
            if backup is not None:
                try:backup.close()
                except BaseException as close_error:errors.append(close_error)
                else:request_state.pop('_backup_transfers',None)
            secrets=request_state.pop('_config_secret_refs',None)
            if secrets is not None:secrets.clear()
            return errors
        def retry_backup_cleanup():
            done=request_state.get('_backup_done')
            if done is None or not done.is_set():raise RuntimeError('backup_cleanup_not_finished')
            with cleanup_lock:
                terminal=request_state.get('_backup_terminal')
                if (type(terminal) is not dict or set(terminal)!={'error','outcome','cleanup_pending','commit_unknown'}
                        or type(terminal['cleanup_pending']) is not bool or type(terminal['commit_unknown']) is not bool):
                    raise RuntimeError('backup_cleanup_not_finished')
                errors=close_request_resources()
                terminal['cleanup_pending']=bool(errors or getattr(self,'_cleanup_required',False))
                if errors:raise errors[0]
        if backup_cancel is not None:request_state['_backup_cleanup_retry']=retry_backup_cleanup
        try:
            # First anchor the genuine state before the worker can issue a
            # callback. A missing terminal is observation only, never completion.
            if backup_cancel is not None:
                owner=self.context.services.get('background_tasks')
                observe=getattr(owner,'finish_backup_request',None)
                if callable(observe):observe(request_state)
            if cancel_event and cancel_event.is_set():raise HostError('request_cancelled')
            if self.health()['state']!='ready':raise HostError('worker_unavailable')
            request_id=uuid.uuid4().hex
            self._active_operation=operation
            from .result_transport import Receiver
            self.reader.result_receiver=Receiver(lambda bound:self._result_bytes if bound=={'type':'result','id':request_id,'attempt':1} else None,recover=True)
            try:
                with suppress(Exception): _diagnostic_mark('process_write_' + hashlib.sha256(request_id.encode('ascii')).hexdigest()[:12])
                from .localization_context import _locale_frame
                self._send({'type':'request','id':request_id,'attempt':1,'operation':operation,'payload':payload,
                    'config':None if authority_kind=='call' and config is None else safe_config,
                    **({'authority_kind':authority_kind} if authority_kind else {}),
                    **({'audit_receiver':1} if audit_receiver_authorization is not None else {}),
                    **({'system_notification':1} if notification_authorization is not None else {}),
                    'call_source':_source_frame(principal),'peer_origin':_peer_origin_frame(principal),'remaining_seconds':None if math.isinf(deadline) else max(.001,deadline-time.monotonic()),
                    'background_run':{'run_id':background.run_id,'action':background.action} if background is not None else None,
                    'locale_snapshot':_locale_frame(principal),
                    'principal':_principal_frame(principal)},deadline,cancel_event)
                with suppress(Exception): _diagnostic_mark('process_write_done')
            finally:
                request_started=getattr(self,'_write_progress',{}).get('bytes',0)>0
            last_service=None
            diagnostic_first_frame=True
            diagnostic_first_service=True
            while True:
                try:
                    frame=self.reader.read(deadline,cancel_event)
                    if diagnostic_first_frame:
                        with suppress(Exception): _diagnostic_mark('process_first_frame')
                        diagnostic_first_frame=False
                except HostError as exc:
                    if getattr(exc,'result_settled',False):
                        if type(exc) is _InterruptedProcessResult:
                            terminal=exc.frame
                            if terminal.get('request_id',terminal.get('id'))!=request_id:raise HostError('invalid_response_id')
                            self._cancelled_terminal=terminal
                        settled=True
                        raise
                    if str(exc) in ('request_timeout','request_cancelled') and last_service is None:
                        settled=self._finish_cancelled_business(request_id,str(exc))
                    if str(exc) in ('request_timeout','request_cancelled') and last_service is not None:
                        if committed_callback_id is not None:
                            outcome='success'
                            if intermediate_file_commit:return self._intermediate_commit_failure(committed_receipt,effects)
                            return self._finish_dataset_commit(last_service,request_id,committed_callback_id,committed_receipt,response_pending=False)
                        settled=self._finish_cancelled_service(last_service,request_id,str(exc),response_pending=False,background=background,controls=request_state.get('_service_controls'))
                    raise
                if frame.get('request_id',frame.get('id'))!=request_id:raise HostError('invalid_response_id')
                if frame.get('type')=='service_cancel':
                    if notification_authorization is not None:raise HostError('notification_services_forbidden')
                    self._accept_service_cancel(frame,request_id,request_state.get('_service_controls'))
                    continue
                if frame.get('type')=='progress':
                    if notification_authorization is not None:raise HostError('notification_services_forbidden')
                    if not cancel_event.is_set() and time.monotonic()<deadline:self._receive_progress(frame,principal)
                    continue
                if frame.get('type')=='service':
                    if diagnostic_first_service:
                        with suppress(Exception): _diagnostic_mark('process_first_service_frame')
                        diagnostic_first_service=False
                    if audit_receiver_authorization is not None:raise HostError('audit_receiver_services_forbidden')
                    if notification_authorization is not None and (frame.get('service')!='system_notification_recipients' or frame.get('payload')!={} or 'rpc_lane' in frame or 'cancel_control' in frame):raise HostError('notification_services_forbidden')
                    if 'local_cancel' in frame and (not getattr(self,'_rpc_lanes',False) or frame.get('service')!='plugin_calls' or type(frame['local_cancel']) is not int or frame['local_cancel']!=1 or type(frame.get('cancel_control')) is not int or frame['cancel_control']!=1 or type(frame.get('attempt')) is not int or frame['attempt']!=1):raise HostError('invalid_service_cancel')
                    if 'rpc_lane' in frame:
                        if not getattr(self,'_rpc_lanes',False):raise HostError('invalid_service_lane')
                        from .model_lanes import serve_model_lanes
                        serve_model_lanes(self,frame,principal,deadline,cancel_event,request_state)
                        services.add('models');continue
                    services.add(frame.get('service','unknown'))
                    try:
                        handler=self._controlled_service if 'cancel_control' in frame else self._service
                        value=handler(frame,principal,deadline,cancel_event,request_state)
                        task_commit = isinstance(value, TaskDialogueResult)
                        if task_commit:value = value.value
                        dataset_commit = (frame.get('service') in ('library_datasets','library_assets')
                                          and frame['payload'].get('action')=='commit'
                                          and isinstance(value,dict) and value.get('state')=='committed')
                        config_commit = isinstance(value, (_ConfigWriteResult,_OutputsWriteResult))
                        intermediate_commit=isinstance(value,(_PublishedFileWriteResult,_RecordWriteResult))
                        if isinstance(value,_RecordWriteResult):
                            effects.append({'callback_id':frame['id'],**value.effect})
                        elif isinstance(value,_PublishedFileWriteResult):
                            effects.append({'callback_id':frame['id'],'service':'library_uploads','action':'publish',
                                'result':{key:item for key,item in value.value.items() if key in ('file_ref','state','version','sha256','size')}})
                        if config_commit:value = value.value
                        if task_commit or dataset_commit or config_commit:
                            committed_receipt=value
                            committed_callback_id=frame['id']
                            intermediate_file_commit=intermediate_commit
                        response={'type':'service_result','id':frame['id'],'request_id':request_id,'attempt':1,'ok':True,'result':value}
                        if frame.get('service')=='plugin_calls' and request_state.pop('_peer_result_budget',None) is not None:
                            response['_result_budget']=request_state.pop('_peer_result_budget_value')
                    except (HostError,PermissionError,BrowserSkillError) as exc:
                        if str(exc) in ('peer_cleanup_pending','invalid_service_cancel'):raise
                        if str(exc) in ('request_timeout','request_cancelled'):
                            if frame.get('local_cancel')==1 and not cancel_event.is_set() and time.monotonic()<deadline:
                                self._send({'type':'service_result','id':frame['id'],'request_id':request_id,'attempt':1,'ok':False,'error':str(exc)},deadline,cancel_event)
                                continue
                            settled=self._finish_cancelled_service(frame,request_id,str(exc),background=background,controls=request_state.get('_service_controls'))
                            raise
                        from .outputs import OUTPUT_ERRORS
                        known_output=frame.get('service')=='outputs' and str(exc) in OUTPUT_ERRORS
                        known_request_service=frame.get('service') in ('library_uploads','library_files','attachment_cache') and re.fullmatch(r'[a-z][a-z0-9_]{0,100}',str(exc)) is not None
                        known_process=frame.get('service')=='processes' and str(exc) in {'invalid_process_request','undeclared_process_spec','process_resource_unbound','process_resource_changed','process_not_ready','service_not_ready','process_start_failed','process_cleanup_pending'}
                        known_control = frame.get('cancel_control') == 1 and str(exc) == 'cancelable_dependency_unavailable'
                        known_dataset = frame.get('service') in ('library_datasets','file_sources') and str(exc) in DATASET_ERRORS
                        known_source = (frame.get('service')=='file_sources' and isinstance(exc,HostError)
                                        and re.fullmatch(r'[a-z][a-z0-9_]{0,100}',str(exc)) is not None)
                        known_embedding = frame.get('service')=='embeddings' and str(exc) in {'embedding_busy','embedding_unavailable','embedding_asset_mismatch','embedding_input_limit','invalid_embedding_request','embedding_execution_failed','invalid_embedding'}
                        known_background=frame.get('service')=='background_tasks' and str(exc) in BACKGROUND_ERRORS
                        known_audit = (frame.get('service')=='audit' and str(exc) in AUDIT_ERRORS or
                            frame.get('service')=='audit_receipts' and str(exc) in AUDIT_RECEIPT_ERRORS)
                        known_file = frame.get('service')=='file_access' and (str(exc).startswith('quota_exceeded_') or isinstance(exc,PermissionError) and str(exc)=='file_access_denied')
                        known_record = (frame.get('service')=='record' and isinstance(exc,HostError)
                                        and re.fullmatch(r'[a-z][a-z0-9_]{0,100}',str(exc)) is not None)
                        known_asset = frame.get('service')=='library_assets' and str(exc) in ASSET_ERRORS
                        known_share = (frame.get('service')=='resource_share' and type(frame.get('payload')) is dict and frame['payload'].get('action') in ('describe','validate_grant')
                                       and isinstance(exc,HostError) and str(exc) in _RESOURCE_SHARE_READ_ERRORS)
                        known_database = (isinstance(exc,HostError) and
                                          _database_management_error(frame.get('service'),frame.get('payload'),str(exc)))
                        known_model_budget=frame.get('service')=='models' and frame.get('model_operation')=='execution_budget' and str(exc) in {'model_budget_unavailable','model_identity_unavailable','invalid_model_budget_request','model_scope_unavailable','model_unavailable'}
                        known_backup=frame.get('service') in ('backup_registry','backup_cipher') and isinstance(exc,HostError)
                        known_config = frame.get('service')=='config_supply' and re.fullmatch(r'[a-z][a-z0-9_]{0,100}',str(exc)) is not None
                        known_authorization=frame.get('service')=='host_authorization' and isinstance(exc,PermissionError) and re.fullmatch(r'[a-z][a-z0-9_]{0,100}',str(exc)) is not None
                        from .plugin_calls import CALL_REJECTION_MESSAGES
                        known_peer = (frame.get('service') == 'plugin_calls'
                                      and isinstance(exc, HostError) and str(exc) in CALL_REJECTION_MESSAGES)
                        code=str(exc) if known_backup or known_authorization or known_request_service or known_output or known_process or known_config or known_model_budget or known_control or known_record or known_file or known_background or known_dataset or known_source or known_asset or known_share or known_embedding or known_audit or isinstance(exc,BrowserSkillError) and str(exc) in BROWSER_ERRORS else 'public_service_failed'
                        if known_peer:
                            code = str(exc)
                        elif known_database:
                            code = str(exc)
                        elif frame.get('service') == 'plugin_calls' and isinstance(exc, PermissionError):
                            code = 'peer_interface_unavailable'
                        if frame.get('service')=='file_access' and isinstance(exc,SourceProtectedError):code='source_protected'
                        response={'type':'service_result','id':frame['id'],'ok':False,'error':code}
                    try:
                        self._send(response,deadline,cancel_event)
                    except HostError as exc:
                        written=getattr(self,'_write_progress',{}).get('bytes',0)
                        # Only our new atomic dataset commit has a durable
                        # receipt. Leave every legacy cancellation branch intact.
                        if committed_callback_id is not None and written>0 and str(exc) in ('request_timeout','request_cancelled'):
                            outcome='success'
                            if intermediate_file_commit:return self._intermediate_commit_failure(committed_receipt,effects)
                            return self._finish_dataset_commit(frame,request_id,committed_callback_id,committed_receipt,response_pending=False)
                        if str(exc)=='process_frame_too_large' and written==0:
                            self._send({'type':'service_result','id':frame['id'],'ok':False,'error':'response_too_large'},deadline,cancel_event)
                            request_state.setdefault('_delivered_public_errors',set()).add('response_too_large')
                            last_service=frame
                            continue
                        if str(exc) in ('request_timeout','request_cancelled') and written==0:
                            if committed_callback_id is not None:
                                outcome='success'
                                if intermediate_file_commit:return self._intermediate_commit_failure(committed_receipt,effects)
                                return self._finish_dataset_commit(frame,request_id,committed_callback_id,committed_receipt,response_pending=True)
                            settled=self._finish_cancelled_service(frame,request_id,str(exc),background=background,controls=request_state.get('_service_controls'))
                        raise
                    if response.get('ok') is False:
                        request_state.setdefault('_delivered_public_errors',set()).add(response['error'])
                    last_service=frame
                    continue
                if frame.get('type')!='result' or type(frame.get('ok')) is not bool:raise HostError('invalid_response')
                with suppress(Exception): _diagnostic_mark('process_terminal_received')
                self._cancelled_terminal=frame
                if cancel_event.is_set() and committed_callback_id is None:
                    settled=(last_service is not None and _cancel_settled_service(last_service) and not getattr(self,'_cleanup_required',False)) or operation in self._cancellable_operations
                    raise HostError('request_cancelled')
                if not frame.get('ok'):
                    if frame.get('public_service_error')==1:
                        code=frame.get('error')
                        if type(code) is str and re.fullmatch(r'[a-z][a-z0-9_]{0,100}',code) and code in request_state.get('_delivered_public_errors',set()):
                            settled=True
                            raise _PublicServiceRejection(code)
                        raise HostError('worker_request_failed')
                    if frame.get('error')=='forbidden':
                        settled=True
                        raise _presented_failure(PermissionError,'forbidden',_frame_presentation(frame,self.context.plugin_id))
                    if frame.get('error')=='result_transfer_failed':
                        settled=True
                        raise HostError('result_transfer_failed')
                    if frame.get('error') in ('request_cancelled','request_timeout'):
                        local_cancel=frame['error']=='request_cancelled' and not cancel_event.is_set() and time.monotonic()<deadline
                        settled=local_cancel or (last_service is not None and _cancel_settled_service(last_service) and not getattr(self,'_cleanup_required',False)) or operation in self._cancellable_operations
                        raise HostError(frame['error'])
                    raise _presented_failure(HostError,'worker_request_failed',_frame_presentation(frame,self.context.plugin_id))
                result=frame['result']
                if committed_callback_id is not None and not intermediate_file_commit and isinstance(result,dict) and result.get('ok') is False:
                    error='commit_completed_worker_reset';outcome='success'
                    return self._dataset_commit_failure(committed_receipt)
                outcome='business_rejected' if isinstance(result,dict) and result.get('ok') is False else 'success'
                if outcome=='business_rejected':error='business_rejected'
                request_state['_backup_execution_complete']=True
                return result
        except _PublicServiceRejection as exc:
            error=str(exc);outcome='business_rejected'
            if effects:
                return {'ok':False,'result':{},'error':error,'commit_completed':True,'execution_complete':False,'effects':list(effects)}
            raise HostError(error) from None
        except PermissionError as exc:
            error='forbidden';outcome='business_rejected'
            presentation=exception_message_metadata(exc,self.context.plugin_id)
            if effects:
                return {'ok':False,'result':{},'error':'forbidden','commit_completed':True,
                        'execution_complete':False,'effects':list(effects),**presentation}
            raise _presented_failure(PermissionError,'forbidden',presentation) from None
        except Exception as exc:
            if committed_callback_id is not None:
                error='commit_completed_worker_reset';outcome='success'
                if intermediate_file_commit:return self._intermediate_commit_failure(committed_receipt,effects)
                return self._dataset_commit_failure(committed_receipt)
            error=str(exc) if isinstance(exc,HostError) else 'worker_protocol_failed'
            if error=='result_transfer_failed' and settled:
                outcome='transport_rejected'
            elif error in ('request_cancelled','request_timeout') and (settled or not request_started):
                outcome='cancelled' if error=='request_cancelled' else 'timed_out'
            else:
                self._fail()
            terminal=self._cancelled_terminal
            browser_interruption=request_state.get('_browser_interruption')
            clean_browser=(browser_interruption is not None and browser_interruption[1]==error
                and settled and not self.shutdown.is_set() and not getattr(self,'_cleanup_required',False)
                and self.provider_activity()==0 and isinstance(terminal,dict)
                and terminal.get('request_id',terminal.get('id'))==request_id
                and (terminal.get('ok') is True or terminal.get('ok') is False
                    and terminal.get('error') in ('request_cancelled','request_timeout')))
            if error in ('request_cancelled','request_timeout') and services.intersection({'browser_skill','browser_html'}):
                logging.getLogger(__name__).warning(
                    'browser_interruption_settlement plugin=%s observed=%s settled=%s clean=%s providers=%s cleanup=%s terminal_known=%s',
                    self.context.plugin_id,browser_interruption is not None,settled,clean_browser,
                    self.provider_activity(),bool(getattr(self,'_cleanup_required',False)),isinstance(terminal,dict))
            if (_invocation_cleanup is not None or clean_browser) and error in ('request_cancelled','request_timeout'):
                raise _InterruptedProcessResult(error,frame=self._cancelled_terminal,
                    service=self,handle=captured_handle,invocation=_invocation,
                    interruption=error if clean_browser else None,browser_scope=browser_parent_scope) from None
            raise _presented_failure(HostError,error,exception_message_metadata(exc,self.context.plugin_id)) from None
        finally:
            try:
                if error in {'request_timeout','request_cancelled'}:
                    from .fixed_process_specs import stop_owned_processes
                    stop_owned_processes(self)
                self._record(operation,principal,started,error,services,outcome)
            except OSError:
                self._audit_error='audit_write_failed'
            finally:
                cleanup_errors=[]
                try:
                    with cleanup_lock:
                        cleanup_errors=close_request_resources()
                        request_state['_backup_terminal']={
                            'error':error,'outcome':outcome,
                            'cleanup_pending':bool(cleanup_errors or getattr(self,'_cleanup_required',False)),
                            'commit_unknown':bool(effects and not request_state.get('_backup_execution_complete',False))}
                    if self.context.plugin_id=='backup':
                        backup_background=self.context.services.get('background_tasks')
                        if callable(getattr(backup_background,'finish_backup_request',None)):
                            try:backup_background.finish_backup_request(request_state)
                            except BaseException as close_error:cleanup_errors.append(close_error)
                finally:
                    self.lock.release()
                    done=request_state.get('_backup_done')
                    if done is not None:done.set()
                    with suppress(Exception): _diagnostic_mark('process_cleanup_end')
                if cleanup_errors:raise cleanup_errors[0]
    def initialization_plan(self,request):
        from .process_initialization import InitializationRequest
        if type(request) is not InitializationRequest:raise TypeError('typed_initialization_request_required')
        scope=self._initialization_scope
        if scope is None:raise PermissionError('initialization_receiver_required')
        scope.check(self)
        result=self._request('initialization_plan',request.to_payload())
        scope.check(self)
        return result

    def _cleanup_request(self,operation,request,expected):
        if type(request) is not expected:raise TypeError('typed_cleanup_request_required')
        scope=self._cleanup_scope
        if scope is None:raise PermissionError('cleanup_receiver_required')
        scope.check(self)
        result=self._request(operation,request.to_payload())
        scope.check(self)
        return result
    def cleanup_prepare(self,request):
        from .process_cleanup import CleanupPrepareRequest
        return self._cleanup_request('cleanup_prepare',request,CleanupPrepareRequest)
    def cleanup_verify(self,request):
        from .process_cleanup import CleanupVerifyRequest
        result=self._cleanup_request('cleanup_verify',request,CleanupVerifyRequest)
        if type(result) is not bool:raise HostError('invalid_cleanup_verification')
        return result
    def cleanup_finalize(self,request):
        from .process_cleanup import CleanupFinalizeRequest
        return self._cleanup_request('cleanup_finalize',request,CleanupFinalizeRequest)

    def call(self,operation,payload,principal,config=None,cancel_event=None,*,host_authorization=None,_invocation_cleanup=None,_invocation=None):
        if self._restricted_scope is not None:raise PermissionError('restricted_receiver_operation_required')
        if not isinstance(principal,Principal):raise PermissionError('trusted_principal_required')
        require_principal(principal,self.context.manifest.required_permissions)
        if not isinstance(payload,dict):raise ValueError('invalid_payload')
        if IDENTITY_FIELDS.intersection(payload):raise PermissionError('untrusted_scope')
        background=self.context.services.get('background_tasks')
        scope=getattr(background,'invocation_scope',None)
        from .public_services import _read_plan_scope
        with _read_plan_scope(principal,cancel_event=cancel_event), (scope(self.context.plugin_id,operation,principal,cancel_event=cancel_event) if callable(scope) else nullcontext()):
            if self.context.plugin_id=='backup' and operation=='invoke' and payload.get('action')=='tick_one':
                gate=getattr(background,'require_backup_lifecycle',None)
                if not callable(gate):raise PermissionError('background_run_required')
                gate(principal,payload)
            interrupt=getattr(background,'interrupt',None)
            if callable(interrupt):
                # Current trusted provider checks its frozen declaration and actor.
                # Cancel before taking this worker's business lock; do not wait for
                # the running operation to finish before signalling its cancellation.
                view=interrupt(self.context.plugin_id,operation,payload,principal)
                if view is not None:return plain_result(view)
            return self._request(operation,payload,principal,config,cancel_event,host_authorization=host_authorization,_invocation_cleanup=_invocation_cleanup,_invocation=_invocation)
    def control(self,action,request,*,cancel_event=None,control_authorization=None):
        from .host_authorization import AccountIdentityPageRequest,HostControlAuthorization,parse_host_controls,validate_identity_page
        if type(request) is not AccountIdentityPageRequest:raise ValueError('typed_identity_page_required')
        if type(control_authorization) is not HostControlAuthorization:raise PermissionError('host_control_required')
        if action not in dict(parse_host_controls(self.context.manifest.metadata)):raise PermissionError('host_control_not_allowed')
        control_authorization.require(action,request)
        payload={'action':action,'request':{'limit':request.limit,'after':list(request.after) if request.after is not None else None}}
        result=self._request('control',payload,None,{},cancel_event,control_authorization=control_authorization)
        control_authorization.require(action,request)
        return validate_identity_page(result,request)
    def query(self,payload,principal=None):return self.call('query',payload,principal)
    def invoke(self,payload,principal=None):return self.call('invoke',payload,principal)
    def stats(self,config=None):return self._request('stats',{},config=config)
    def categories(self,config=None):return self._request('categories',{},config=config)
    def document(self,code,config=None):return self._request('document',{'code':code},config=config)


def create_process_plugin(context):return ProcessPlugin(context)
