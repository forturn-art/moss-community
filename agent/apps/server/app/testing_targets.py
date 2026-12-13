"""Manifest-declared evaluation consumers in ephemeral public native Cordis assemblies."""
from copy import deepcopy
from contextvars import copy_context
from dataclasses import replace
from pathlib import Path
from types import MappingProxyType
import base64
import binascii
import hashlib
import json
import re
import tempfile
import threading
import time
import uuid
from dsh_plugin_runtime.host import HostContext, HostError, Principal, require_principal, load_factory
from dsh_plugin_runtime.cordis_catalog import python_registration, cordis_entry
from dsh_plugin_runtime.cordis_executor import CordisPythonExecutor
from dsh_plugin_runtime.cordis_host import CordisHostFacade
from dsh_plugin_runtime.processes import ProcessSupervisor
from dsh_plugin_runtime.model_service import model_scope
from dsh_plugin_runtime.public_services import parse_interfaces, parse_optional_dependencies, catalog_for
from app.native_sdk_runtime import create_isolated_sdk, native_service_module
from app.service_providers.plugin_calls import PluginCallService
from .testing_materials import EvaluationMaterials, freeze_material

FORBIDDEN = re.compile(r'(^|_)(tenant|account|principal|credential|token|password|secret|url|path|system_prompt|file_id|object_id)(_|$)', re.I)
SOURCE = re.compile(r'^(message|history|context(?:\.[A-Za-z0-9_-]+)*|session_id|turn|material\.(?:source_ref|source_sha256)|materials\.(?:[0-9]|1[01])\.(?:name|base64|source_bytes|source_sha256)|setup\.[0-2]\.result(?:\.[A-Za-z0-9_-]+)*)$')
MAX_INPUT_BYTES = 120517260


def _freeze_inputs(values, target):
    requests=[*target.get('setup',[]),target['request']]
    required={int(source.split('.')[1]) for request in requests
              for source in request.get('bindings',{}).values() if source.startswith('materials.')}
    if not required and not values:return []
    if (not isinstance(values,list) or not values or len(values)>12
            or required!=set(range(len(values)))):raise ValueError('target_materials_unsupported')
    output=[];total=0
    for item in values:
        if not isinstance(item,dict) or set(item)-{'id','asset_id','name','source_bytes','source_sha256','base64_parts'}:
            raise ValueError('invalid_test_material')
        name=item.get('name');size=item.get('source_bytes');digest=item.get('source_sha256');parts=item.get('base64_parts')
        if (not isinstance(name,str) or not 1<=len(name)<=160 or re.search(r'[/\\\x00-\x1f]',name)
                or name in {'.','..'} or type(size) is not int or not 0<size<=MAX_INPUT_BYTES
                or not isinstance(digest,str) or not re.fullmatch('[0-9a-f]{64}',digest)
                or not isinstance(parts,list) or not 1<=len(parts)<=(MAX_INPUT_BYTES+14999)//15000):
            raise ValueError('invalid_test_material')
        total+=size
        if total>MAX_INPUT_BYTES:raise ValueError('test_material_budget_exceeded')
        actual=0;checksum=hashlib.sha256()
        for index,part in enumerate(parts):
            try:
                if not isinstance(part,str) or not 0<len(part)<=20000:raise ValueError()
                chunk=base64.b64decode(part,validate=True)
                if not chunk or len(chunk)>15000 or index<len(parts)-1 and len(chunk)%3:raise ValueError()
            except (ValueError,binascii.Error):raise ValueError('invalid_test_material') from None
            actual+=len(chunk)
            if actual>size:raise ValueError('test_material_changed')
            checksum.update(chunk)
        if actual!=size or checksum.hexdigest()!=digest:raise ValueError('test_material_changed')
        output.append({'name':name,'source_bytes':size,'source_sha256':digest,'base64':''.join(parts)})
    return output


def _result_projection(value, target):
    if target.get('result_projection')!='binary_digest_v1':return deepcopy(value)
    def project(item):
        if isinstance(item,list):return [project(v) for v in item]
        if not isinstance(item,dict):return deepcopy(item)
        result={}
        for key,v in item.items():
            if key=='path' or key.endswith('_path'):continue
            if key.endswith('_base64') and isinstance(v,str):
                raw=base64.b64decode(v,validate=True)
                result[key]={'projection':'binary_digest_v1','source_bytes':len(raw),'sha256':hashlib.sha256(raw).hexdigest()}
            else:result[key]=project(v)
        return result
    result=project(value)
    # The declared reply can have a generic field name, not only *_base64.
    path=target.get('reply_path','').split('.')
    if path!=['']:
        original=_get(value,target['reply_path'])
        if isinstance(original,str):
            raw=base64.b64decode(original,validate=True);destination=result
            for key in path[:-1]:destination=destination[key]
            destination[path[-1]]={'projection':'binary_digest_v1','source_bytes':len(raw),'sha256':hashlib.sha256(raw).hexdigest()}
    return result

def _uses_material(target):
    return any(source.startswith('material.') for request in [*target.get('setup',[]),target['request']]
               for source in request.get('bindings',{}).values())


def _get(value, path):
    for part in path.split('.'):
        if isinstance(value, list) and part.isdigit(): value=value[int(part)]
        elif isinstance(value, dict) and part in value: value=value[part]
        else: raise ValueError('target_binding_missing')
    return deepcopy(value)


def _diagnostic_key(key):
    """Echo known structural labels only; arbitrary keys can contain user data."""
    if not isinstance(key, str):
        return '<non_string_key>'
    structural = {'tenant', 'account', 'principal', 'credential', 'token', 'password',
                  'secret', 'url', 'path', 'system', 'prompt', 'file', 'object',
                  'name', 'id', 'key', 'ref', 'type', 'value', 'scope', 'context',
                  'config', 'access', 'auth'}
    parts = key.lower().split('_')
    if len(key) <= 80 and all(part in structural for part in parts):
        return key
    matched = FORBIDDEN.search(key)
    return '<forbidden:' + matched.group(2).lower() + '>' if matched else '<invalid_key>'


def _constant_keys(value):
    if isinstance(value,dict):
        for key,item in value.items():
            if not isinstance(key,str) or FORBIDDEN.search(key): raise ValueError('unsafe_target_constants:' + _diagnostic_key(key))
            _constant_keys(item)
    elif isinstance(value,list):
        for item in value: _constant_keys(item)

def _safe(value):
    if isinstance(value, dict):
        for key, item in value.items():
            if not isinstance(key,str) or FORBIDDEN.search(key): raise ValueError('unsafe_target_context:' + _diagnostic_key(key))
            _safe(item)
    elif isinstance(value,list):
        for item in value: _safe(item)
    elif not isinstance(value,(str,int,float,bool,type(None))): raise ValueError('unsafe_target_context')
    elif isinstance(value,str) and (value.startswith(('/', '~/', 'file:', 'http:', 'https:'))): raise ValueError('unsafe_target_context')

def _configuration_receipts(result):
    nested=result.get('result',result) if isinstance(result,dict) else {}
    found=[]
    def collect(item,depth=0):
        if depth>8 or not isinstance(item,dict): return
        if isinstance(item.get('configuration'),dict):
            config=item['configuration']; allowed={k:deepcopy(config[k]) for k in ('revision','prompt_version','prompt_sha256') if k in config and isinstance(config[k],(str,int))}
            if allowed: found.append(allowed)
        # Internal AI uses return a method receipt, not the assistant's configuration
        # wrapper. Keep only its version identity; timing, prompts and claims are
        # evidence, not part of the frozen configuration baseline.
        method=item.get('method_receipt',item)
        if isinstance(method,dict):
            mid=method.get('method_id'); version=method.get('method_version'); revision=method.get('configuration_revision')
            if (isinstance(mid,str) and re.fullmatch(r'[a-z][a-z0-9_-]{0,63}',mid)
                    and isinstance(version,str) and re.fullmatch(r'[0-9a-f]{64}',version)
                    and type(revision) is int and revision>=0):
                found.append({'method_id':mid,'method_version':version,'revision':revision})
        if isinstance(item.get('ai'),dict): collect(item['ai'],depth+1)
        for name in ('receipts','assistant_receipts'):
            for receipt in item.get(name,[]) if isinstance(item.get(name),list) else []:
                if isinstance(receipt,dict): collect(receipt.get('result',receipt),depth+1)
    collect(nested)
    unique={json.dumps(r,sort_keys=True,separators=(',',':')):r for r in found}
    found=[unique[k] for k in sorted(unique)]
    return {'state':'reported' if found else 'unknown','receipts':found,'configuration_sha256':hashlib.sha256(json.dumps(found,sort_keys=True,separators=(',',':')).encode()).hexdigest() if found else None}

class ReadOnlySettings:
    def __init__(self, service, tenant_id): self._service=service; self._tenant_id=tenant_id
    def get_state(self, plugin_id, tenant_id):
        if tenant_id!=self._tenant_id: raise PermissionError('test_session_owner_mismatch')
        return deepcopy(self._service.get_state(plugin_id,tenant_id))

class ReauthorizedMaterialService:
    supports_cancellation = True

    def __init__(self,host,service): self.host=host; self.service=service

    def invoke(self,payload,principal,*,cancel_event=None,deadline=None):
        current=self.host.current()
        require_principal(principal)
        if ((principal.tenant_id,principal.account_id)!=(current.tenant_id,current.account_id)
                or not principal.permissions.issubset(current.permissions)):
            raise PermissionError('test_identity_unavailable')
        effective_deadline=min(self.host.deadline,deadline) if deadline is not None else self.host.deadline
        def check_budget():
            if cancel_event is not None and cancel_event.is_set():raise ValueError('request_cancelled')
            if self.host.clock()>=effective_deadline:raise ValueError('request_timeout')
        check_budget()
        result=self.service.invoke(payload,current,cancel_event=self.host.cancel_event,deadline=effective_deadline)
        self.host.current()
        check_budget()
        return result


class ReauthorizedPluginCalls(PluginCallService):
    def __init__(self,get_host):
        super().__init__(get_host)
        self.refresh=None
        self.cancel_event=None

    def call(self,interface,operation,payload,principal,config=None,**kwargs):
        if self.refresh is None: raise PermissionError('test_identity_unavailable')
        current=self.refresh()
        require_principal(principal)
        if ((principal.tenant_id,principal.account_id)!=(current.tenant_id,current.account_id)
                or not principal.permissions.issubset(current.permissions)):
            raise PermissionError('test_identity_unavailable')
        # A consumer cannot omit or replace the enclosing run's cancellation.
        kwargs['cancel_event']=self.cancel_event
        result=super().call(interface,operation,payload,current,config,**kwargs)
        self.refresh()
        return result


def _required_manifests(base, target):
    approved=dict(base.manifests)
    providers={}
    for pid,manifest in approved.items():
        for interface in (parse_interfaces(manifest.metadata) or {}).get('provides',()):
            providers.setdefault(interface,[]).append(pid)
    selected={}; visiting=set()
    def visit(pid):
        if pid in visiting: raise HostError('dependency_unavailable')
        if pid in selected: return
        manifest=approved.get(pid)
        if manifest is None or manifest.plugin_id!=pid: raise HostError('dependency_unavailable')
        visiting.add(pid)
        optional=parse_optional_dependencies(manifest.metadata)
        dependencies=[dep for dep in manifest.dependencies if dep not in optional['plugins']]
        for interface in (parse_interfaces(manifest.metadata) or {}).get('consumes',()):
            descriptor=catalog_for(base.services).descriptors.get(interface)
            if interface.startswith('platform.') or interface in optional['interfaces'] or (descriptor is not None and descriptor.kind=='package'): continue
            peers=providers.get(interface,[])
            if len(peers)!=1: raise HostError('dependency_unavailable')
            dependencies.extend(peers)
        for dep in dependencies: visit(dep)
        visiting.remove(pid)
        selected[pid]=replace(manifest,metadata=deepcopy(manifest.metadata),governance=deepcopy(manifest.governance))
    visit(target)
    return selected


def _assembly_fingerprint(manifests):
    # Freeze the approved closure, including execution/permission facts outside metadata.
    rows={pid:{'metadata':m.metadata,'version':m.version,'permissions':m.required_permissions,
               'dependencies':m.dependencies,'entrypoint':m.entrypoint,'mode':m.interface_mode,
               'plugin_dir':str(m.plugin_dir.resolve())}
          for pid,m in sorted(manifests.items())}
    return hashlib.sha256(json.dumps(rows,sort_keys=True,separators=(',',':'),allow_nan=False).encode()).hexdigest()


class IsolatedNativeHost:
    """Own only this test's native process, Python instances and temporary roots."""
    def __init__(self,base,directory,target,owner,*,factory_loader=load_factory,material=None):
        self.material_snapshot=material; self.materials=None; self.closed=False
        self._identity_directory=base.services.get('directory')
        self.data_dir=self.workspace_dir=Path(directory).resolve()
        self.artifact_root=self.data_dir/'artifacts'
        self.artifact_root.mkdir(mode=0o700)
        self.manifests=_required_manifests(base,target)
        self.assembly_sha256=_assembly_fingerprint(self.manifests)
        services={name:base.services[name] for name in ('models',) if name in base.services}
        # Copy the catalog container, never deepcopy trusted facade instances.
        services['_public_services']=catalog_for(base.services)
        if base.services.get('plugin_settings') is not None:
            services['plugin_settings']=ReadOnlySettings(base.services['plugin_settings'],owner[0])
        self.services=services
        self.services['plugin_calls']=ReauthorizedPluginCalls(lambda:self.facade)
        self.processes=ProcessSupervisor()
        self.factory_loader=factory_loader
        self.sdk=None
        self.started=False

    def bind(self,refresh,cancel_event,deadline,clock):
        self.refresh=refresh; self.cancel_event=cancel_event; self.deadline=deadline; self.clock=clock
        self.services['plugin_calls'].refresh=self.current
        self.services['plugin_calls'].cancel_event=cancel_event

    def remaining(self):
        if self.closed: raise HostError('target_closed')
        if self.cancel_event.is_set(): raise PermissionError('test_cancelled')
        remaining=self.deadline-self.clock()
        if remaining<=0:
            self.cancel_event.set()
            raise HostError('target_timeout')
        return remaining

    def current(self):
        self.remaining()
        return self.refresh()

    def authorize(self,principal,pid,operation):
        current=self.current()
        if ((principal.tenant_id,principal.account_id)!=(current.tenant_id,current.account_id)
                or not principal.permissions.issubset(current.permissions)):
            raise PermissionError('test_identity_unavailable')
        require_principal(current,self.manifests[pid].required_permissions)

    def transport(self,method,params,*,timeout_s=None):
        remaining=self.remaining()
        return self.sdk.request(method,params,timeout_s=remaining if timeout_s is None else min(remaining,timeout_s))

    def start(self):
        if self.started: return
        self.current()
        if self.material_snapshot is not None and self.materials is None:
            self.materials=EvaluationMaterials(self.data_dir,self.current(),self.material_snapshot,identity_directory=self._identity_directory)
            self.current()
            self.services.update(file_sources=ReauthorizedMaterialService(self,self.materials.sources),
                library_datasets=ReauthorizedMaterialService(self,self.materials.datasets),office=self.materials.office)
        registrations=[]; entries=[]
        interfaces={interface for m in self.manifests.values()
                    for interface in (parse_interfaces(m.metadata) or {}).get('provides',())}
        for manifest in self.manifests.values():
            catalog_for(self.services).validate(manifest.metadata,interfaces,
                mode=manifest.metadata.get('hosting',{}).get('execution',{}).get('mode','in_process'))
            declared=(parse_interfaces(manifest.metadata) or {}).get('consumes',())
            bindings=catalog_for(self.services).bindings(manifest.metadata,self.services,state='ready',
                mode=manifest.metadata.get('hosting',{}).get('execution',{}).get('mode','in_process'))
            if any(row['interface'] in declared and row['interface'].startswith('platform.')
                   and row['status']!='bound' for row in bindings):
                raise HostError('dependency_unavailable')
            directory=self.data_dir/manifest.plugin_id
            directory.mkdir(mode=0o700)
            context=HostContext(manifest.plugin_id,manifest.plugin_dir,directory,
                MappingProxyType({}),MappingProxyType(self.services),self.processes,
                manifest=manifest,credentials=None,workspace_dir=self.workspace_dir,artifact_root=self.artifact_root)
            registrations.append(python_registration(manifest,context,factory_loader=self.factory_loader))
            entries.append(cordis_entry(replace(manifest,default_enabled=True),native_service_module()))
        executor=CordisPythonExecutor(registrations,authorize=self.authorize)
        self.sdk=create_isolated_sdk(self.data_dir,executor=executor,entries=entries)
        self.facade=CordisHostFacade(executor,self.transport,self.manifests.get,
            manifests=self.manifests,services=self.services)
        self.sdk.start(timeout_s=self.remaining())
        while True:
            states=self.facade.status()
            if all(states[pid]['state']=='ACTIVE' for pid in self.manifests): break
            if any(states[pid]['state']=='FAILED' for pid in self.manifests):
                raise HostError('dependency_unavailable')
            time.sleep(min(.025,self.remaining()))
        self.started=True

    def call(self,*args,**kwargs):
        self.current()
        kwargs['cancel_event']=self.cancel_event
        result=self.facade.call(*args,**kwargs)
        self.current()
        return result

    def close(self):
        self.closed=True
        if self.sdk is not None:
            stopped=self.sdk.close()
            if not isinstance(stopped,dict) or stopped.get('stopped') is not True or self.sdk.pid is not None:
                raise HostError('target_cleanup_pending')
        self.processes.close()
        if any(handle.process is not None and handle.process.poll() is None
               for handle in self.processes.handles.values()):
            raise HostError('target_cleanup_pending')
        if self.materials is not None: self.materials.close()


class TestingTargetRunner:
    def __init__(self, get_base_host, *, factory_loader=load_factory, clock=time.monotonic):
        self.get_base_host=get_base_host; self.factory_loader=factory_loader; self.clock=clock
        self._leases={}; self._retired={}; self._lock=threading.RLock()
        self._closed=False;self._observer=None;self._activity=0

    def observe_provider_idle(self,callback):self._observer=callback

    def provider_activity(self):
        # A scalar, without the physical host/temporary-directory cleanup lock.
        return self._activity

    def _changed(self):
        self._activity=len(self._leases)+len(self._retired)

    def _notify_idle(self):
        if self._observer is not None:self._observer()

    def close(self):
        self._closed=True
        with self._lock:
            for lease in list(self._leases.values())+list(self._retired.values()):
                cancel=lease.get('cancel')
                if cancel is not None:cancel.set()
            for key in list(set(self._leases)|set(self._retired)):self._close(key)
            pending=bool(self._leases or self._retired)
        self._notify_idle()
        if pending:raise RuntimeError('target_cleanup_pending')

    def _targets(self):
        base=self.get_base_host(); found={}; duplicates=set(); seen=set()
        if base is None: return found
        for pid, manifest in list(base.manifests.items()):
            ev=manifest.metadata.get('hosting',{}).get('evaluation',{})
            if not isinstance(ev,dict) or ev.get('schema_version') != 1: continue
            provides=manifest.metadata.get('hosting',{}).get('public_interfaces',{}).get('provides',[])
            if not isinstance(ev.get('targets'),list): continue
            for raw in ev['targets']:
                try:
                    target=deepcopy(raw)
                    if not isinstance(target,dict): continue
                    tid=target.get('id')
                    if isinstance(tid,str):
                        if tid in seen: duplicates.add(tid)
                        seen.add(tid)
                    if set(target)-{'id','label','interface','operation','setup','request','reply_path','state_path','state_context','result_projection'}: continue
                    if target.get('result_projection') not in (None,'binary_digest_v1'):continue
                    if not isinstance(target.get('setup',[]),list): continue
                    for field in ('reply_path','state_path'):
                        if field in target and (not isinstance(target[field],str) or not re.fullmatch(r'[A-Za-z0-9_-]+(?:\.[A-Za-z0-9_-]+)*',target[field])): raise ValueError()
                    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.:/-]{0,127}',target['id']): continue
                    if not isinstance(target['label'],str) or target['interface'] not in provides or target.get('operation')!='invoke': continue
                    if len(target.get('setup',[]))>3: continue
                    for request in [*target.get('setup',[]),target['request']]:
                        if set(request)-{'constants','bindings'}: raise ValueError()
                        if not isinstance(request.get('constants',{}),dict) or not isinstance(request.get('bindings',{}),dict): raise ValueError()
                        _constant_keys(request.get('constants',{}))
                        for key in request.get('constants',{}):
                            if FORBIDDEN.search(key): raise ValueError()
                        for key,source in request.get('bindings',{}).items():
                            if key in {'action','operation','method','command'} or FORBIDDEN.search(key) or not isinstance(source,str) or not SOURCE.fullmatch(source): raise ValueError()
                    try: assembly=_assembly_fingerprint(_required_manifests(base,pid))
                    except (HostError,ValueError,AttributeError): assembly=None
                    digest=hashlib.sha256(json.dumps({'provider':pid,'version':manifest.version,'target':target,'assembly_sha256':assembly},sort_keys=True,separators=(',',':'),allow_nan=False).encode()).hexdigest()
                    found[target['id']]={'target':target,'manifest':manifest,'provider':pid,'descriptor_sha256':digest,'assembly_sha256':assembly}
                except (KeyError,TypeError,ValueError): continue
        for tid in duplicates: found.pop(tid,None)
        return found

    def descriptors(self):
        if self._closed:raise ValueError('testing_closed')
        return [{'id':tid,'label':row['target']['label'],'provider':row['provider'],
                 'version':row['manifest'].version,'interface':row['target']['interface'],
                 'isolation':'ephemeral_plugin_host','descriptor_sha256':row['descriptor_sha256'],
                 **({'material_input':'csv'} if _uses_material(row['target']) else
                    {'material_input':'files'} if any(source.startswith('materials.') for request in [*row['target'].get('setup',[]),row['target']['request']] for source in request.get('bindings',{}).values()) else {})} for tid,row in self._targets().items()]

    def _close(self,key):
        lease=self._leases.pop(key,None) or self._retired.get(key)
        if lease is None: return 'closed'
        self._retired[key]=lease;self._changed()
        if lease['busy']: return 'pending'
        try:
            lease['host'].close()
            lease['tmp'].cleanup()
        except Exception:
            return 'pending'
        self._retired.pop(key,None);self._changed()
        resource=lease.get('resource')
        if resource is not None:resource.release()
        return 'closed'

    def _expire(self):
        for key,lease in list(self._leases.items()):
            if self.clock()-lease['touched']>=900 and not lease['busy']: self._close(key)

    def finish(self, principal, session):
        require_principal(principal)
        with self._lock:
            self._expire(); key=session.get('evaluation_lease'); lease=self._leases.get(key) or self._retired.get(key)
            if lease and lease['owner']!=(principal.tenant_id,principal.account_id): raise PermissionError('test_session_owner_mismatch')
            if lease and lease['busy']:
                if key in self._retired: return {'state':'pending'}
                raise HostError('target_run_busy')
            state=self._close(key)
            if state=='closed': session.pop('evaluation_lease',None)
            return {'state':state}

    def _payload(self, request, sources):
        payload=deepcopy(request.get('constants',{}))
        for key,source in request.get('bindings',{}).items(): payload[key]=_get(sources,source)
        return payload

    def run(self, principal, message, history, *, session, cancel_event, timeout_s, reauthorize=None):
        if self._closed:raise ValueError('testing_closed')
        require_principal(principal)
        deadline=self.clock()+max(.01,min(180,float(timeout_s)))
        owner=(principal.tenant_id,principal.account_id); row=self._targets().get(session.get('evaluation_target'))
        empty={'answer':'','events':[],'artifacts':[],'usage':{}}
        if row is None: return {**empty,'state':'blocked','error':'target_unavailable'}
        expected=session.get('evaluation_snapshot')
        if isinstance(expected,dict): expected=expected.get('descriptor_sha256')
        if expected is not None and expected!=row['descriptor_sha256']:
            cleanup=self.finish(principal,session)
            return {**empty,'state':'blocked','error':'target_declaration_changed','cleanup':cleanup['state']}
        session.setdefault('evaluation_snapshot',row['descriptor_sha256'])
        def refresh():
            try:
                current=reauthorize() if reauthorize else principal
                if isinstance(current,dict): current=Principal(current.get('tenant_id',''),current.get('account_id',''),frozenset(current.get('permissions',())))
                current=require_principal(current)
                if (current.tenant_id,current.account_id)!=owner: raise PermissionError('test_identity_unavailable')
                if cancel_event.is_set(): raise PermissionError('test_cancelled')
                return current
            except Exception:
                cancel_event.set()
                raise PermissionError('test_identity_unavailable') from None
        if cancel_event.is_set():
            cleanup=self.finish(principal,session)
            return {**empty,'state':'cancelled','cleanup':cleanup['state']}
        context=deepcopy(session.get('business_context',{})); _safe(context)
        material=None
        if _uses_material(row['target']):
            try: material=freeze_material(session.get('evaluation_materials'))
            except ValueError as exc:
                cleanup=self.finish(principal,session)
                return {**empty,'state':'blocked','error':str(exc),'cleanup':cleanup['state']}
        try:inputs=_freeze_inputs(session.get('input_materials'),row['target'])
        except ValueError as exc:
            cleanup=self.finish(principal,session)
            return {**empty,'state':'blocked','error':str(exc),'cleanup':cleanup['state']}
        material_fingerprint=hashlib.sha256(json.dumps([material,[{k:v for k,v in item.items() if k!='base64'} for item in inputs]],ensure_ascii=False,sort_keys=True,separators=(',',':')).encode()).hexdigest()

        with self._lock:
            self._expire(); key=session.get('evaluation_lease'); lease=self._leases.get(key)
            if key in self._retired: return {**empty,'state':'blocked','error':'target_cleanup_pending','cleanup':'pending'}
            if key and lease is None: raise ValueError('target_lease_expired')
            if lease and (lease['owner']!=owner or lease['target_id']!=session['evaluation_target']): raise PermissionError('test_session_owner_mismatch')
            if lease and lease['descriptor_sha256']!=row['descriptor_sha256']:
                cleanup=self._close(key)
                if cleanup=='closed': session.pop('evaluation_lease',None)
                return {**empty,'state':'blocked','error':'target_declaration_changed','cleanup':cleanup}
            if lease and lease.get('material_fingerprint')!=material_fingerprint:
                cleanup=self._close(key)
                if cleanup=='closed':session.pop('evaluation_lease',None)
                return {**empty,'state':'blocked','error':'target_material_changed','cleanup':cleanup}
            if lease and lease['busy']: raise HostError('target_run_busy')
            if lease is None:
                if len(self._leases)+len(self._retired)>=8: return {**empty,'state':'blocked','error':'target_capacity'}
                base=self.get_base_host(); tmp=tempfile.TemporaryDirectory(prefix='dsh-evaluation-')
                try:
                    host=IsolatedNativeHost(base,tmp.name,row['provider'],owner,factory_loader=self.factory_loader,material=material)
                    if host.assembly_sha256!=row['assembly_sha256']: raise HostError('dependency_unavailable')
                except Exception:
                    tmp.cleanup()
                    return {**empty,'state':'blocked','error':'dependency_unavailable','cleanup':'closed'}
                key=uuid.uuid4().hex
                lease={'host':host,'tmp':tmp,'owner':owner,'target_id':session['evaluation_target'],'row':row,'setup':[],'session_id':uuid.uuid4().hex,'touched':self.clock(),'busy':False,'turn':0,'descriptor_sha256':row['descriptor_sha256'],'material_fingerprint':material_fingerprint}
                self._leases[key]=lease; session['evaluation_lease']=key
            from dsh_plugin_runtime.public_services import current_service_binding
            binding=current_service_binding()
            lease['cancel']=cancel_event
            if 'resource' not in lease:
                lease['binding']=binding;lease['resource']=None
                if binding is not None:
                    def cancelled(resource):
                        lease['cancel'].set()
                        with self._lock:self._close(key)
                        self._notify_idle()
                    lease['resource']=binding.retain(cancelled)
            elif lease['resource'] is not None:lease['resource'].check(binding)
            self._changed()
            lease['host'].bind(refresh,cancel_event,deadline,self.clock)
            lease['busy']=True
        holder={}; done=threading.Event(); host=lease['host']; target=lease['row']['target']; events=[]
        def execute():
            try:
                with model_scope(host.services.get('models'),owner[0],owner[1],
                        deadline=deadline,cancel_event=cancel_event,consumer='testing-target'):
                    refresh()
                    require_principal(refresh(),lease['row']['manifest'].required_permissions)
                    host.start()
                    sources={'message':message,'history':deepcopy(history),'context':context,'session_id':lease['session_id'],'turn':lease['turn'],'setup':lease['setup'],'materials':inputs}
                    if host.materials is not None:sources['material']=deepcopy(host.materials.reference)
                    for request in target.get('setup',[])[len(lease['setup']):]:
                        if cancel_event.is_set(): return
                        result=host.call(lease['row']['provider'],'invoke',self._payload(request,sources),refresh(),cancel_event=cancel_event)
                        if isinstance(result,dict) and result.get('ok') is False: raise ValueError('target_setup_rejected')
                        lease['setup'].append({'result':deepcopy(result)})
                        # Setup receipts may contain the same ZIP as the final reply.
                        projection_target={**target,'reply_path':''}
                        events.append({'name':'target_setup','result':_result_projection(result,projection_target)})
                    if not cancel_event.is_set(): holder['result']=host.call(lease['row']['provider'],'invoke',self._payload(target['request'],sources),refresh(),cancel_event=cancel_event)
            except Exception as exc: holder['error']=str(exc) if isinstance(exc,(HostError,ValueError,PermissionError)) and re.fullmatch(r'[a-z_]{1,80}',str(exc)) else 'target_execution_failed'
            finally:
                if 'result' in holder:
                    try: refresh()
                    except Exception: holder.pop('result',None);holder['error']='test_identity_unavailable';cancel_event.set()
                done.set()
        parent_context=copy_context()
        worker=threading.Thread(target=lambda:parent_context.run(execute),daemon=True); worker.start()
        while not done.wait(.025):
            if cancel_event.is_set() or self.clock()>=deadline: break
        state='timeout' if self.clock()>=deadline else 'cancelled' if cancel_event.is_set() else 'blocked' if holder.get('error')=='dependency_unavailable' else 'failed' if 'error' in holder else 'completed'
        if state in ('timeout','cancelled'): cancel_event.set()
        with self._lock:
            lease['busy']=not done.is_set(); lease['touched']=self.clock()
            if state!='completed':
                if done.is_set():
                    if self._close(key)=='closed': session.pop('evaluation_lease',None)
                else:
                    retired=self._leases.pop(key,None)
                    self._retired[key]=retired
                    def clean_late():
                        done.wait()
                        with self._lock:
                            retired['busy']=False
                            self._close(key)
                        self._notify_idle()
                    threading.Thread(target=clean_late,daemon=True).start()
        if state!='completed': return {**empty,'state':state,'error':holder.get('error',''),'cleanup':'pending' if key in self._retired else 'closed'}
        result=holder.get('result',{})
        if isinstance(result,dict) and result.get('ok') is False:
            self.finish(principal,session)
            return {**empty,'state':'failed','error':'consumer_rejected','target_evidence':{'provider':row['provider'],'result':deepcopy(result)}}
        lease['turn']+=1
        try: answer=_get(result,target['reply_path']) if target.get('reply_path') else json.dumps(result,ensure_ascii=False)
        except (ValueError,IndexError):
            self.finish(principal,session)
            return {**empty,'state':'failed','error':'target_reply_missing'}
        try: target_state=_get(result,target['state_path']) if target.get('state_path') else None
        except (ValueError,IndexError): target_state=None
        if target.get('state_context') and isinstance(target_state,dict):
            destination=target['state_context']
            if not isinstance(destination,str) or not re.fullmatch(r'[A-Za-z0-9_-]+',destination): raise ValueError('invalid_state_context')
            context.setdefault(destination,{})
            if not isinstance(context[destination],dict): raise ValueError('invalid_state_context')
            context[destination].update(deepcopy(target_state));session['business_context']=context
        nested=result.get('result',result) if isinstance(result,dict) else {}
        reported_usage=nested.get('usage') if isinstance(nested,dict) else None
        if reported_usage is None and isinstance(nested,dict) and isinstance(nested.get('ai'),dict):
            usage=nested['ai'].get('usage')
            if isinstance(usage,dict):
                reported_usage={k:v for k,v in usage.items() if k in ('prompt_tokens','completion_tokens','total_tokens')
                                and type(v) is int and 0<=v<=10**12} or None
        if reported_usage is None and isinstance(nested,dict) and isinstance(nested.get('receipts'),list):
            values=[r.get('usage') for r in nested['receipts'] if isinstance(r,dict) and isinstance(r.get('usage'),dict)]
            reported_usage={k:sum(u.get(k,0) for u in values if isinstance(u.get(k),(int,float)) and not isinstance(u.get(k),bool)) for k in ('prompt_tokens','completion_tokens','total_tokens')} if values else None
        if isinstance(nested,dict) and nested.get('status')=='needs_input':state='needs_input'
        return {**empty,'answer':str(answer),'state':state,'events':events,'usage':deepcopy(reported_usage),
                'target_evidence':{**({'material':deepcopy(host.materials.receipt)} if host.materials is not None else {}),'provider':lease['row']['provider'],'version':lease['row']['manifest'].version,'interface':target['interface'],'descriptor_sha256':lease['descriptor_sha256'],'configuration':_configuration_receipts(result),'configuration_sha256':_configuration_receipts(result)['configuration_sha256'],'result':_result_projection(result,target)},
                'target_state':target_state}
