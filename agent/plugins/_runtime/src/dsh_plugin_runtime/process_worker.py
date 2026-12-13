"""Private worker: only the supervising process has its pipes."""
from __future__ import annotations
import importlib
import hashlib
import importlib.util
import math
import json
import os
from pathlib import Path
import sys
import time
import traceback
import threading
import inspect
from types import SimpleNamespace
import uuid

# Executed with -I in an instance venv containing the fixed runtime package.
from dsh_plugin_sdk import exception_message_metadata
from dsh_plugin_runtime import __version__
from dsh_plugin_runtime.host import HostError, Principal, read_manifest, load_factory
from dsh_plugin_runtime.process_services import TaskDialogueProxy, SettingsProxy, CredentialsProxy, BrowserProxy, PluginCallsProxy, RecordGatewayProxy, RecordBackupProxy, ConfigSupplyProxy, RemoteServiceError, RequestInterrupted
from dsh_plugin_runtime.process_transport import FrameReader, MAX_FRAME
from dsh_plugin_runtime.input_budget import material_frame_limit, declared_admin_request_bytes, MIN_REQUEST_BYTES, MAX_REQUEST_BYTES, PROTOCOL_BYTES

output=sys.stdout.buffer
reader=FrameReader(sys.stdin.buffer)
# Business/log output must never corrupt protocol stdout.
sys.stdout=sys.stderr
current_id=None
cleanup_receiver=False
initialization_receiver=False
material_input_bytes=None
result_bytes=None
request_deadline=None
request_timeout=300
write_lock=threading.Lock()
service_lock=threading.Lock()
rpc_lanes=False


def accepts_cancellation(method):
    if not callable(method):return False
    try:parameter=inspect.signature(method).parameters.get('cancel_event')
    except (ValueError,TypeError):return False
    return parameter is not None and parameter.kind in (inspect.Parameter.POSITIONAL_OR_KEYWORD,inspect.Parameter.KEYWORD_ONLY)


class WorkerInbox:
    """One stdio owner, one active business request and one bounded RPC slot."""
    def __init__(self, pipe):
        self.pipe=pipe;self.condition=threading.Condition();self.active=None
        self.pending=None;self.last_id=None;self.service=None;self.slots={};self.failure=None;self.closed=False
        self.thread=threading.Thread(target=self._run,name='worker-stdio',daemon=True)
    def start(self):self.thread.start()
    def close(self):
        with self.condition:
            self.closed=True
            if self.active:self.active['cancel'].set()
            self.active=None;self.pending=None;self.service=None;self.slots.clear()
            self.condition.notify_all()
        self.thread.join(.2)
        with self.pipe.receiver_lock:
            if self.pipe.result_receiver:self.pipe.result_receiver.close()
            self.pipe.result_receiver=None
    def next_request(self):
        with self.condition:
            while self.pending is None:
                if self.closed or self.failure:raise HostError('worker_disconnected')
                self.condition.wait(.05)
            frame=self.pending;self.pending=None
            return frame,self.active
    def finish(self,identifier):
        with self.condition:
            if self.failure or self.slots:raise HostError('worker_protocol_failed')
            if self.active and self.active['id']==identifier:
                self.last_id=identifier;self.active=None
    def begin_service(self,identifier,*,chunks=True,lane=False):
        with self.condition:
            if (not self.active or self.slots and (not lane or any(not slot['lane'] for slot in self.slots.values()))
                    or len(self.slots)>=(4 if lane else 1)):
                raise ValueError('concurrent_public_service')
            from dsh_plugin_runtime.call_progress import ProgressBuffer
            slot={'id':identifier,'response':None,'progress':ProgressBuffer(),'lane':lane}
            self.slots[identifier]=slot;self.service=slot
            with self.pipe.receiver_lock:
                if chunks and self.pipe.result_receiver is None:
                    from dsh_plugin_runtime.result_transport import Receiver,MAX_RESULT_BYTES
                    request_id=self.active['id']
                    def budget(bound):
                        if (bound.get('type')=='service_result' and bound.get('request_id')==request_id
                                and bound.get('attempt')==1 and bound.get('id') in self.slots):return MAX_RESULT_BYTES
                        return None
                    self.pipe.result_receiver=Receiver(budget)
    def end_service(self,identifier=None):
        with self.condition:
            if identifier is None:self.slots.clear()
            else:self.slots.pop(identifier,None)
            self.service=next(iter(self.slots.values()),None)
            if not self.slots:
                with self.pipe.receiver_lock:
                    if self.pipe.result_receiver:self.pipe.result_receiver.close()
                    self.pipe.result_receiver=None
    def response(self,identifier,deadline):
        with self.condition:
            while True:
                if self.closed or self.failure:raise HostError('worker_disconnected')
                service=self.slots.get(identifier)
                if service is None:raise ValueError('public_service_failed')
                if service['progress']:
                    return service['progress'].pop()
                if service['response'] is not None:
                    result=service['response'];service['response']=None;return result
                remaining=deadline-time.monotonic()
                if remaining<=0:raise HostError('request_timeout')
                self.condition.wait(min(.025,remaining))
    def _route(self,frame):
        with self.condition:
            if self.closed:return
            kind=frame.get('type')
            if kind=='request_cancel':
                if (set(frame)!={'type','version','id','attempt'} or type(frame.get('version')) is not int
                        or frame['version']!=1 or not isinstance(frame.get('id'),str) or len(frame['id'])!=32
                        or any(c not in '0123456789abcdef' for c in frame['id']) or type(frame.get('attempt')) is not int or frame['attempt']!=1):
                    raise ValueError('invalid_request_cancel')
                if self.active and frame['id']==self.active['id']:
                    self.active['cancel'].set();return
                # Unknown/retired controls never acquire or affect a request.
                return
            if kind=='request':
                if self.active or self.pending or type(frame.get('attempt',1)) is not int or frame.get('attempt',1)!=1:
                    raise ValueError('invalid_request')
                remaining=frame.get('remaining_seconds',300)
                if remaining is None:
                    if request_timeout is not None:raise ValueError('invalid_request')
                elif type(remaining) not in (int,float) or not math.isfinite(remaining) or remaining<=0 or (request_timeout is not None and remaining>request_timeout):raise ValueError('invalid_request')
                self.active={'id':frame['id'],'cancel':threading.Event(),'deadline':math.inf if remaining is None else time.monotonic()+remaining,
                             'background_run':frame.get('background_run')}
                self.pending=frame;self.condition.notify_all();return
            service=self.slots.get(frame.get('service_id') if kind=='progress' else frame.get('id'))
            if not self.active or service is None:raise ValueError('invalid_service_response')
            if kind=='progress':
                if frame.get('request_id')!=self.active['id'] or frame.get('service_id')!=service['id']:
                    raise ValueError('invalid_call_progress_frame')
                if frame.get('version') in (2,3):
                    from dsh_plugin_runtime.call_progress import validate_observation, validate_activity
                    (validate_activity if frame['version']==3 else validate_observation)(frame['event'])
                if not service['progress'].put(frame,event=frame['event']):raise ValueError('observation_budget_limit')
            elif kind=='service_result' and frame.get('id')==service['id'] and service['response'] is None:
                if frame.get('request_id',self.active['id'])!=self.active['id']:raise ValueError('invalid_service_response')
                if 'attempt' in frame and (type(frame['attempt']) is not int or frame['attempt']!=1):raise ValueError('invalid_service_response')
                service['response']=frame
            else:raise ValueError('invalid_service_response')
            self.condition.notify_all()
    def _run(self):
        try:
            while not self.closed:
                with self.condition:
                    active=self.active
                    if active and time.monotonic()>=active['deadline']:active['cancel'].set()
                    logical=(active['deadline']+5) if active else time.monotonic()+86400
                try:frame=self.pipe.read(time.monotonic()+.025,result_deadline=logical)
                except HostError as exc:
                    if str(exc)=='request_timeout':continue
                    raise
                self._route(frame)
        except BaseException as exc:
            with self.condition:
                self.failure=exc
                if self.active:self.active['cancel'].set()
                self.condition.notify_all()

inbox=None


def _background_write_end_receipt(service,payload,request_id):
    """Cleanup shape only; the parent still validates its original lease/grant."""
    if (service!='background_tasks' or not isinstance(payload,dict)
            or set(payload)!={'action','lease_id','commit_outcome'} or payload['action']!='write_end'
            or payload['commit_outcome'] not in ('committed','rolled_back','unknown')
            or not isinstance(payload['lease_id'],str) or len(payload['lease_id'])!=32
            or any(c not in '0123456789abcdef' for c in payload['lease_id'])):return False
    owner=globals().get('inbox')
    if owner is None:return False
    with owner.condition:
        active=owner.active
        marker=active.get('background_run') if active else None
        return (request_id==current_id and active is not None and request_id==active['id']
            and isinstance(marker,dict) and set(marker)=={'run_id','action'}
            and isinstance(marker['run_id'],str) and len(marker['run_id'])==32
            and all(c in '0123456789abcdef' for c in marker['run_id'])
            and isinstance(marker['action'],str) and bool(marker['action']))


def _write_end_deadline():
    # The existing terminal cleanup window, never a renewed business deadline.
    deadline=min(time.monotonic()+2,(request_deadline if request_deadline is not None else math.inf)+5)
    if deadline<=time.monotonic():raise RequestInterrupted('request_timeout')
    return deadline


def send(value):
    with write_lock:
        from dsh_plugin_runtime.result_transport import frames
        from dsh_plugin_runtime.process_transport import write_frame, encode
        receipt=(value.get('type')=='service' and _background_write_end_receipt(
            value.get('service'),value.get('payload'),value.get('request_id')))
        if value.get('type')=='service':
            from dsh_plugin_runtime.execution_scope import remaining_seconds
            try:remaining=max(.001,_write_end_deadline()-time.monotonic()) if receipt else remaining_seconds()
            except HostError as exc:raise RequestInterrupted(str(exc)) from None
            value={**value,'remaining_seconds':remaining}
        limit=material_frame_limit(value,material_input_bytes,direction='peer')
        budget=result_bytes if value.get('type')=='result' else None
        wire_deadline=_write_end_deadline() if receipt else request_deadline
        if wire_deadline is not None and time.monotonic()>=wire_deadline:
            # Existing cleanup controls/terminal only, never new business RPC or chunks.
            if value.get('type') not in ('result','service_cancel'):raise RequestInterrupted('request_timeout')
            raw=encode(value,MAX_FRAME)
            if budget is not None and len(raw)-1>budget:raise HostError('process_frame_too_large')
            wire_deadline=min(time.monotonic()+2,wire_deadline+5)
            budget=None
        parts=frames(value,budget,limit,deadline=wire_deadline)
        try:
            for part in parts:write_frame(output,part,wire_deadline or time.monotonic()+30,limit=limit)
        except ValueError as exc:raise HostError('process_frame_too_large' if str(exc)=='result_too_large' else str(exc)) from None
        finally:parts.close()


def record_failure(context, operation, payload, phase, exc):
    """Local bounded evidence, never exception text, request values or source lines."""
    declared = context.manifest.metadata.get('actions', [])
    action = payload.get('action') if isinstance(payload, dict) else None
    if not isinstance(action, str) or action not in declared:
        action = None
    code = 'process_frame_too_large' if exc.args and exc.args[0] == 'process_frame_too_large' else 'unclassified'
    record = {'at': time.time(), 'operation': operation, 'action': action, 'phase': phase,
              'type': type(exc).__name__, 'code': code,
              'frames': [{'file': Path(frame.filename).name, 'function': frame.name, 'line': frame.lineno}
                         for frame in traceback.extract_tb(exc.__traceback__)[-12:]]}
    path = context.data_dir / 'worker-errors.jsonl'
    try:
        if path.exists() and path.stat().st_size > 1024 * 1024:
            path.unlink()
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND | getattr(os, 'O_NOFOLLOW', 0), 0o600)
        with os.fdopen(descriptor, 'a') as stream:
            stream.write(json.dumps(record, ensure_ascii=False) + '\n')
    except OSError:
        pass  # Diagnosis must not replace the original failure response/cleanup.


class PublicService:
    base_url='host://authenticated-model'
    def __init__(self,name):self.name=name
    def request(self,payload,*,cancel_event=None):
        if cleanup_receiver or initialization_receiver:raise PermissionError('restricted_receiver_service_rpc_forbidden')
        if not service_lock.acquire(blocking=False):raise ValueError('concurrent_public_service')
        id=None
        receipt=_background_write_end_receipt(self.name,payload,current_id)
        try:
            if not receipt and cancel_event is not None and cancel_event.is_set():
                if rpc_lanes and self.name=='plugin_calls':raise RemoteServiceError('request_cancelled')
                raise RequestInterrupted('request_cancelled')
            if request_deadline is not None and time.monotonic()>=request_deadline and not receipt:raise RequestInterrupted('request_timeout')
            id=uuid.uuid4().hex
            frame={'type':'service','service':self.name,'payload':payload,'id':id,'request_id':current_id}
            if cancel_event is not None and not receipt:
                frame.update(cancel_control=1,attempt=1)
                if rpc_lanes and self.name=='plugin_calls':frame['local_cancel']=1
            inbox.begin_service(id)
            send(frame)
            response=self._read_result(id,payload,cancel_event=None if receipt else cancel_event,request_id=frame['request_id'])
            if response.get('type')!='service_result' or response.get('id')!=id:
                raise ValueError('public_service_failed')
            if not response.get('ok'):
                error=response.get('error','public_service_failed')
                if error in ('request_cancelled','request_timeout'):
                    if frame.get('local_cancel')==1:raise RemoteServiceError(error)
                    raise RequestInterrupted(error)
                if self.name=='file_access':
                    if error=='source_protected':
                        from dsh_plugin_runtime.source_guard import SourceProtectedError
                        raise SourceProtectedError('source_protected: protected source write denied')
                    if error=='file_access_denied':raise PermissionError('file_access_denied')
                raise RemoteServiceError(error)
            return response['result']
        finally:
            if id is not None:inbox.end_service(id)
            service_lock.release()
    def _read_result(self,id,payload,*,cancel_event=None,request_id=None):
        from dsh_plugin_runtime.call_progress import CallProgressService, validate_progress, validate_observation, validate_activity, _worker
        from dsh_plugin_runtime.execution_scope import current_execution_deadline
        deadline=min(current_execution_deadline(),request_deadline if request_deadline is not None else math.inf)+5
        cancel_sent=False
        while True:
            if cancel_event is not None and cancel_event.is_set() and not cancel_sent:
                send({'type':'service_cancel','version':1,'request_id':request_id,'service_id':id,'attempt':1})
                cancel_sent=True
            try:
                response=inbox.response(id,min(deadline,time.monotonic()+.025) if cancel_event is not None else deadline)
            except HostError as exc:
                if str(exc)=='request_timeout' and time.monotonic()<deadline:continue
                raise
            if response.get('type')!='progress':return response
            bound=_worker.get()
            if (set(response)!={'type','version','request_id','service_id','attempt','event'}
                    or type(response.get('version')) is not int or response.get('version') not in (1,2,3) or bound is None or response.get('request_id')!=bound[1]
                    or response.get('service_id')!=id or type(response.get('attempt')) is not int or response.get('attempt')!=payload.get('attempt',1)):
                raise ValueError('invalid_call_progress_frame')
            principal=Principal(bound[0][0],bound[0][1],frozenset())
            version=response['version']
            CallProgressService(version=version).invoke((validate_activity if version==3 else validate_observation if version==2 else validate_progress)(response['event']),principal)
    def invoke(self,payload,principal,*,cancel_event=None):
        return self.request(payload,cancel_event=cancel_event)
    def complete(self,payload,*,requested_model=None,purpose=None,timeout_s=None,cancel_event=None):
        return self._model_request('complete',payload,requested_model,purpose,timeout_s)
    def selection(self,*,requested_model=None,purpose=None,timeout_s=None,cancel_event=None,
                  freeze=False,routing_intent=None,requires_images=False):
        return self._model_request('selection',{},requested_model,purpose,timeout_s,
            cancel_event=cancel_event,freeze=freeze,routing_intent=routing_intent,requires_images=requires_images)
    def _model_request(self,operation,payload,requested_model,purpose,timeout_s,method_id=None,*,cancel_event=None,freeze=False,
                       routing_intent=None,requires_images=False):
        if cleanup_receiver or initialization_receiver:raise PermissionError('restricted_receiver_service_rpc_forbidden')
        if not rpc_lanes and not service_lock.acquire(blocking=False):raise ValueError('concurrent_public_service')
        id=None
        try:
            if self.name!='models':raise ValueError('invalid_model_service')
            if cancel_event is not None and cancel_event.is_set():raise RemoteServiceError('request_cancelled')
            if not rpc_lanes and cancel_event is not None:raise RemoteServiceError('cancelable_dependency_unavailable')
            if request_deadline is not None and time.monotonic()>=request_deadline:raise RemoteServiceError('request_timeout')
            id=uuid.uuid4().hex
            metadata={k:v for k,v in {'requested_model':requested_model,'purpose':purpose,'timeout_s':timeout_s}.items() if v is not None}
            if method_id is not None:metadata['method_id']=method_id
            if operation=='selection':
                if type(freeze) is not bool:raise ValueError('invalid_model_selection')
                metadata['freeze']=freeze
                if routing_intent is not None or requires_images is not False:
                    if not freeze or routing_intent!='confirmed_research' or type(requires_images) is not bool:
                        raise ValueError('invalid_model_selection')
                    metadata.update(routing_intent=routing_intent,requires_images=requires_images)
            frame={'type':'service','service':self.name,'payload':payload,'model_selection':metadata,'id':id,'request_id':current_id}
            if operation!='complete':frame['model_operation']=operation
            if rpc_lanes:frame.update(rpc_lane=1,cancel_control=1,attempt=1)
            inbox.begin_service(id,chunks=rpc_lanes,lane=rpc_lanes)
            send(frame)
            response=self._read_result(id,payload,cancel_event=cancel_event,request_id=frame['request_id'])
            if response.get('type')!='service_result' or response.get('id')!=id:raise ValueError('public_service_failed')
            if not response.get('ok'):
                error=response.get('error','public_service_failed')
                if error in ('request_cancelled','request_timeout'):raise RemoteServiceError(error)
                raise RemoteServiceError(error)
            return response['result']
        finally:
            if id is not None:inbox.end_service(id)
            if not rpc_lanes:service_lock.release()


def main():
    global current_id, material_input_bytes, result_bytes, request_deadline, request_timeout, inbox
    bootstrap=reader.read(time.monotonic()+30)
    if bootstrap.get('type')!='bootstrap':raise ValueError('invalid_bootstrap')
    if bootstrap.get('runtime_version')!=__version__:raise ValueError('runtime_version_incompatible')
    if 'source_receipt' in bootstrap and (type(bootstrap['source_receipt']) is not int or bootstrap['source_receipt']!=1):raise ValueError('invalid_bootstrap')
    from dsh_plugin_runtime.source_guard import _install_policy_frame
    _install_policy_frame(bootstrap['source_protection'])
    declared=bootstrap.get('material_input_bytes')
    if declared is not None and (type(declared) is not int or not MIN_REQUEST_BYTES<=declared<=MAX_REQUEST_BYTES):
        raise ValueError('invalid_bootstrap')
    from dsh_plugin_runtime.result_transport import declared_result_bytes
    result_bytes=declared_result_bytes({'hosting':{'execution':{'max_result_bytes':bootstrap.get('result_bytes')}}})
    if result_bytes is not None and bootstrap.get('result_chunks')!=1:raise ValueError('invalid_bootstrap')
    material_input_bytes=declared
    admin_declared=bootstrap.get('admin_material_input_bytes')
    if admin_declared is not None:
        admin_declared=declared_admin_request_bytes({'client_access':{
            'max_request_bytes':declared,'admin_max_request_bytes':admin_declared}})
    reader.limit=max(MAX_FRAME,(declared or MAX_FRAME)+PROTOCOL_BYTES,
                     (admin_declared or MAX_FRAME)+PROTOCOL_BYTES)
    def request_frame_limit(frame):
        return material_frame_limit(frame,material_input_bytes,direction='request',
                                    admin_request_bytes=admin_declared)
    reader.frame_limit=request_frame_limit
    root=Path(bootstrap['plugin_dir']).resolve();entry=bootstrap['entrypoint']
    artifact=bootstrap.get('artifact')
    if not isinstance(artifact,dict) or artifact.get('root') != str(root):
        raise HostError('worker_artifact_mismatch')
    files=artifact.get('files')
    actual={}
    for path in root.rglob('*'):
        if path.is_symlink():raise HostError('worker_artifact_mismatch')
        if path.is_file():
            if path.stat().st_mode & 0o222:raise HostError('worker_artifact_mismatch')
            actual[path.relative_to(root).as_posix()]=hashlib.sha256(path.read_bytes()).hexdigest()
    package_digest=hashlib.sha256(json.dumps(actual,ensure_ascii=False,sort_keys=True,separators=(',',':')).encode()).hexdigest()
    receipt_path=Path(sys.prefix)/'environment.json'
    receipt=json.loads(receipt_path.read_text())
    runtime_digest=hashlib.sha256(json.dumps(receipt,sort_keys=True,separators=(',',':')).encode()).hexdigest()
    artifact_digest=hashlib.sha256((package_digest+':'+runtime_digest).encode()).hexdigest()
    from dsh_plugin_runtime.process_transport import _environment_intact
    site=Path(__file__).parent.parent
    if (actual != files or artifact.get('loaded_package_digest') != package_digest
            or artifact.get('loaded_runtime_digest') != runtime_digest
            or artifact.get('loaded_artifact_digest') != artifact_digest
            or not _environment_intact(site,receipt['integrity'])):
        raise HostError('worker_artifact_mismatch')
    artifact_receipt={'root':str(root),'loaded_package_digest':package_digest,
                      'loaded_runtime_digest':runtime_digest,'loaded_artifact_digest':artifact_digest}
    # Same-size source edits within one timestamp tick must take effect on reload.
    # Use an absent instance-local cache namespace; never remove shared source caches.
    # Keep the trusted parent's fresh artifact cache prefix.
    if not sys.pycache_prefix:raise HostError('worker_artifact_mismatch')
    sys.dont_write_bytecode=True
    from dataclasses import replace
    manifest = read_manifest(root / 'plugin.json')
    from dsh_plugin_runtime.execution_scope import declared_execution_timeout
    request_timeout=declared_execution_timeout(manifest.metadata)
    from dsh_plugin_runtime.development_sources import manifest_source_snapshot
    actual_source=manifest_source_snapshot(manifest.metadata)
    if bootstrap.get('source_receipt')==1:
        artifact_receipt.update(plugin_version=actual_source['plugin_version'],manifest_sha256=actual_source['manifest_sha256'])
    hosting = dict(manifest.metadata.get('hosting', {}))
    hosting['execution'] = {**hosting.get('execution', {}), 'mode': 'in_process'}
    loading_manifest = replace(manifest, entrypoint=entry, metadata={**manifest.metadata, 'hosting': hosting})
    package = entry.split(':')[0].split('.')[0]
    # Preserve the original flat-package layout; normal namespace/src packages
    # use the same declared import root and containment checks as in-process loading.
    flat_init = manifest.python_path / '__init__.py'
    if flat_init.is_file() and not (manifest.python_path / package).is_dir():
        spec = importlib.util.spec_from_file_location(package, flat_init,
            submodule_search_locations=[str(manifest.python_path)])
        module = importlib.util.module_from_spec(spec)
        sys.modules[package] = module
        spec.loader.exec_module(module)
    plugin_factory = load_factory(loading_manifest)
    def request(service,payload,*,cancel_event=None):return PublicService(service).request(payload,cancel_event=cancel_event)
    globals()['cleanup_receiver']=type(bootstrap.get('cleanup_receiver')) is int and bootstrap['cleanup_receiver']==1
    globals()['initialization_receiver']=type(bootstrap.get('initialization_receiver')) is int and bootstrap['initialization_receiver']==1
    if cleanup_receiver and initialization_receiver:raise PermissionError('exclusive_receiver_required')
    if (cleanup_receiver or initialization_receiver) and bootstrap['services']:raise PermissionError('restricted_receiver_services_forbidden')
    services={name:PublicService(name) for name in bootstrap['services']}
    from dsh_plugin_runtime.localization_context import LocalizationContextService, _locale_scope
    if 'localization_context' in services:services['localization_context']=LocalizationContextService()
    from dsh_plugin_runtime.model_service import ProcessModelFacade
    if 'outputs' in services:
        from dsh_plugin_runtime.outputs import OutputsProxy
        services['outputs']=OutputsProxy(services['outputs'].request)
    if 'models' in services:services['models']=ProcessModelFacade(services['models']._model_request)
    if 'call_progress' in services:
        from dsh_plugin_runtime.call_progress import ProcessProgressProxy
        services['call_progress']=ProcessProgressProxy(send)
    if 'tasks' in services:services['tasks']=TaskDialogueProxy(request)
    if 'authority_receipts' in services:
        from dsh_plugin_runtime.process_services import AuthorityReceiptProxy
        services['authority_receipts']=AuthorityReceiptProxy(request)
    if 'plugin_calls' in services:services['plugin_calls']=PluginCallsProxy(request)
    if 'plugin_settings' in services:services['plugin_settings']=SettingsProxy(request)
    if 'resource_context' in services:
        from dsh_plugin_runtime.process_services import ResourceContextProxy
        services['resource_context']=ResourceContextProxy(request,manifest.plugin_id)
    from dsh_plugin_runtime.process_services import application_service_proxies, MemorySourceAccessProxy, StorageBudgetProxy, TestingProxy, FileAccessProxy
    application_service_proxies(services,request)
    if 'testing' in services:services['testing']=TestingProxy(request)
    if 'file_access' in services:services['file_access']=FileAccessProxy(request)
    if 'memory_source_access' in services:services['memory_source_access']=MemorySourceAccessProxy(request)
    if 'storage_budget' in services:services['storage_budget']=StorageBudgetProxy(request)
    credentials=CredentialsProxy(request) if 'credentials' in services else None
    services.pop('credentials',None)
    from dsh_plugin_runtime.process_services import BrowserHTMLProxy
    if 'browser_html' in services:services['browser_html']=BrowserHTMLProxy(request)
    if 'browser_skill' in services:services['browser_skill']=BrowserProxy(request,bootstrap['services']['browser_skill']['health'])
    if 'record' in services:
        record_scopes = bootstrap['services']['record'].get('scope_ids', [])
        services['record'] = {key: RecordGatewayProxy(request, key) for key in record_scopes}
    from dsh_plugin_runtime.process_services import BackupRegistryProxy,BackupCipherProxy
    if 'backup_registry' in services:services['backup_registry']=BackupRegistryProxy(request)
    if 'backup_cipher' in services:services['backup_cipher']=BackupCipherProxy(request)
    if 'record_backup' in services:services['record_backup']={key:RecordBackupProxy(request,key) for key in bootstrap['services']['record_backup']['scope_ids']}
    if 'config_supply' in services:
        config_ids=bootstrap['services']['config_supply'].get('config_ids',[]) if isinstance(bootstrap['services'].get('config_supply'),dict) else []
        services['config_supply']={cid:ConfigSupplyProxy(request,cid) for cid in config_ids}
    from dsh_plugin_runtime.process_services import FixedProcessesProxy
    fixed_processes=FixedProcessesProxy(services['processes'].request) if 'processes' in services else None
    context=SimpleNamespace(plugin_id=bootstrap['plugin_id'],plugin_dir=root,data_dir=Path(bootstrap['data_dir']),
        cleanup_receiver=cleanup_receiver,initialization_receiver=initialization_receiver,services=services,credentials=credentials,sql_gateway=services.get('sql_gateway'),
        paths=bootstrap.get('paths',{}),dependencies={},processes=fixed_processes,manifest=manifest,ai_uses=bootstrap.get('ai_uses'))
    instance=plugin_factory(context)
    globals()['rpc_lanes']=type(bootstrap.get('rpc_lanes')) is int and bootstrap['rpc_lanes']==1
    from dsh_plugin_runtime.runtime_layers import loaded_packages
    instance.start();send({'type':'ready',**instance.health(),'runtime_version':__version__,'runtime_packages':loaded_packages(),'artifact':artifact_receipt,'result_chunks':1,'request_cancel':1,'progress_observations':3,
        **({'rpc_lanes':1} if rpc_lanes else {}),
        'cancellable_operations':[operation for operation in ('query','invoke') if accepts_cancellation(getattr(instance,'call',None) or getattr(instance,operation,None))]})
    inbox=WorkerInbox(reader);inbox.start()
    try:
        while True:
            frame,active=inbox.next_request()
            if frame.get('type')!='request':raise ValueError('invalid_request')
            current_id=frame['id'];p=frame.get('principal');operation=frame['operation']
            request_deadline=active['deadline']
            client=None
            if p and p.get('client_context') is not None:
                from dsh_plugin_runtime.client_context import TrustedClientContext
                value=p['client_context']
                if type(value) is not dict or set(value)!={'tenant_id','account_id','conversation','grant_id','client_id','source_plugin'}:raise ValueError('trusted_client_context_invalid')
                client=TrustedClientContext(**value)
            principal=Principal(p['tenant_id'],p['account_id'],frozenset(p['permissions']),client_context=client) if p else None
            # Only the supervising parent constructs this private frame marker.
            # Payload fields cannot create it; reset it for every request.
            context.background_run=frame.get('background_run')
            phase = 'business'
            try:
                from dsh_plugin_runtime.call_source import _process_source_scope, _process_peer_scope
                from dsh_plugin_runtime.call_progress import _worker_progress_request
                from dsh_plugin_runtime.execution_scope import execution_scope
                from dsh_plugin_runtime.process_authorization import worker_authorization
                with _locale_scope(frame.get('locale_snapshot'),principal), worker_authorization(frame,request,principal) as proof, execution_scope(deadline=None if math.isinf(request_deadline) else request_deadline,cancel_event=active['cancel']), _process_source_scope(principal, frame.get('call_source')), _process_peer_scope(principal, frame.get('peer_origin'), lambda: PublicService('peer_origin').request({}).get('valid') is True), _worker_progress_request(principal,current_id):
                    cleanup_operations=('cleanup_prepare','cleanup_verify','cleanup_finalize')
                    if operation=='system_notification':
                        if type(frame.get('system_notification')) is not int or frame['system_notification']!=1 or principal is not None or proof is not None or cleanup_receiver or initialization_receiver:
                            raise PermissionError('trusted_notification_required')
                        from dsh_plugin_runtime.system_notifications import _worker_notification
                        with _worker_notification(context,frame['payload'],lambda:PublicService('system_notification_recipients').request({})) as notice:
                            result=instance.system_notification(notice)
                    elif frame.get('system_notification') is not None:raise PermissionError('notification_operation_required')
                    elif operation=='audit_receive':
                        if type(frame.get('audit_receiver')) is not int or frame['audit_receiver']!=1 or principal is not None or proof is not None or cleanup_receiver or initialization_receiver:
                            raise PermissionError('trusted_audit_receiver_required')
                        from dsh_plugin_runtime.audit_receiver import _worker_delivery
                        import sqlite3
                        with _worker_delivery(context,frame['payload']) as delivery:
                            try:result=instance.receive(delivery)
                            except (ValueError,OSError,sqlite3.Error):
                                result={'recorded':False,'error':'audit_delivery_rejected'}
                    elif frame.get('audit_receiver') is not None:raise PermissionError('audit_receiver_operation_required')
                    elif initialization_receiver:
                        if operation!='initialization_plan' or principal is not None:raise PermissionError('initialization_operation_required')
                        from dsh_plugin_runtime.process_initialization import InitializationRequest,initialization_worker_request
                        typed=InitializationRequest.from_payload(frame['payload'])
                        with initialization_worker_request(context,typed):result=instance.initialization_plan(typed)
                    elif operation=='initialization_plan':raise PermissionError('initialization_receiver_required')
                    elif cleanup_receiver:
                        if operation not in cleanup_operations or principal is not None:raise PermissionError('cleanup_operation_required')
                        from dsh_plugin_runtime.process_cleanup import CleanupPrepareRequest,CleanupVerifyRequest,CleanupFinalizeRequest,cleanup_worker_request
                        if operation=='cleanup_prepare':method=instance.cleanup_prepare;typed=CleanupPrepareRequest.from_payload(frame['payload'])
                        elif operation=='cleanup_verify':method=instance.cleanup_verify;typed=CleanupVerifyRequest.from_payload(frame['payload'])
                        else:method=instance.cleanup_finalize;typed=CleanupFinalizeRequest.from_payload(frame['payload'])
                        with cleanup_worker_request(context,typed):
                            result=method(typed,**({'cancel_event':active['cancel']} if accepts_cancellation(method) else {}))
                    elif operation in cleanup_operations:raise PermissionError('cleanup_receiver_required')
                    elif operation in ('query','invoke'):
                        payload=dict(frame['payload']);config=frame.get('config') if proof is not None else frame.get('config') or {}
                        if active['cancel'].is_set():raise RequestInterrupted('request_timeout' if time.monotonic()>=request_deadline else 'request_cancelled')
                        method=getattr(instance,'call',None)
                        args=(operation,payload,principal,config) if callable(method) else (payload,principal)
                        if not callable(method):method=getattr(instance,operation)
                        kwargs={'cancel_event':active['cancel']} if accepts_cancellation(method) else {}
                        if proof is not None:kwargs['host_authorization']=proof
                        result=method(*args,**kwargs)
                    elif operation=='control':
                        from dsh_plugin_runtime.host_authorization import AccountIdentityPageRequest
                        body=frame['payload'];page=body['request']
                        if set(body)!={'action','request'} or set(page)!={'limit','after'}:raise ValueError('invalid_control_request')
                        typed=AccountIdentityPageRequest(limit=page['limit'],after=tuple(page['after']) if page['after'] is not None else None)
                        result=instance.control(body['action'],typed,cancel_event=active['cancel'],control_authorization=proof)
                    elif operation=='document':result=instance.document(frame['payload']['code'],frame.get('config'))
                    elif operation in ('stats','categories'):result=getattr(instance,operation)(frame.get('config'))
                    else:raise ValueError('invalid_operation')
                    phase = 'response'
                    inbox.finish(current_id)
                    send({'type':'result','id':current_id,'attempt':1,'ok':True,'result':result})
            except RequestInterrupted as exc:
                inbox.finish(current_id)
                send({'type':'result','id':current_id,'ok':False,'error':str(exc)})
            except PermissionError as exc:
                inbox.finish(current_id)
                presentation=exception_message_metadata(exc,context.plugin_id)
                send({'type':'result','id':current_id,'ok':False,'error':'forbidden',
                      **({'presentation':presentation} if presentation else {})})
            except RemoteServiceError as exc:
                inbox.finish(current_id)
                # The parent validates this code against errors actually delivered
                # on this request; a plugin-created exception grants no provenance.
                code=str(exc)
                send({'type':'result','id':current_id,'ok':False,'error':code,'public_service_error':1})
            except Exception as exc:
                inbox.finish(current_id)
                record_failure(context, operation, frame.get('payload'), phase, exc)
                if phase == 'response' and isinstance(exc, HostError) and exc.args == ('process_frame_too_large',):
                    # Encoding failed before writing any bytes. The protocol remains
                    # usable, but the action may have committed: never auto-retry it.
                    send({'type':'result','id':current_id,'ok':True,'result':{
                        'ok':False,'error':'response_too_large','code':'response_too_large','retryable':False}})
                else:
                    presentation=exception_message_metadata(exc,context.plugin_id)
                    send({'type':'result','id':current_id,'ok':False,'error':'plugin_request_failed',
                          **({'presentation':presentation} if presentation else {})})
    finally:
        inbox.close()
        instance.close()


if __name__=='__main__':
    try:main()
    except Exception:sys.exit(1)
