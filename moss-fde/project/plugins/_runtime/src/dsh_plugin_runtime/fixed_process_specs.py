"""Static process specifications and deployment-only resource bindings.

The existing supervisor owns every Popen. No command or resource path comes
from a worker request, and no resource binding is sent to a worker.
"""
from copy import deepcopy
import hashlib
import json
import math
import os
from pathlib import Path
import re
import secrets
import shutil
import stat
import threading
import time
from .processes import ProcessError,free_port

_KEY=re.compile(r'[a-zA-Z0-9][a-zA-Z0-9_.-]{0,127}\Z')
_SHA=re.compile(r'[a-f0-9]{64}\Z')
_TOKEN=re.compile(r'\{([^{}]+)\}')

def _unique(pairs):
    result={}
    for key,value in pairs:
        if key in result:raise ValueError('duplicate_process_binding')
        result[key]=value
    return result

def _json(raw):return json.loads(raw,object_pairs_hook=_unique)
def _key(value):return isinstance(value,str) and _KEY.fullmatch(value)
def _sha(value):return isinstance(value,str) and _SHA.fullmatch(value)
def _relative(value):
    return isinstance(value,str) and bool(value) and not Path(value).is_absolute() and '..' not in Path(value).parts

def parse_process_specs(metadata):
    hosting=metadata.get('hosting',{})
    if 'processes' not in hosting:return {'resources':{},'specs':{}}
    value=hosting['processes']
    if (not isinstance(value,dict) or set(value)!={'schema_version','resources','specs'}
            or type(value['schema_version']) is not int or value['schema_version']!=1
            or metadata.get('hosting',{}).get('execution',{}).get('mode')!='process'):
        raise ValueError('invalid_process_specs')
    resources=value['resources'];specs=value['specs']
    if not isinstance(resources,dict) or not isinstance(specs,dict):raise ValueError('invalid_process_specs')
    for key,row in resources.items():
        if (not _key(key) or not isinstance(row,dict) or set(row)!={'ref','kind','sha256'}
                or not _key(row['ref']) or row['kind'] not in {'executable','manifest_tree'} or not _sha(row['sha256'])):
            raise ValueError('invalid_process_resource')
    for key,row in specs.items():
        if (not _key(key) or not isinstance(row,dict) or set(row)!={'executable','entry','args','env','health_path','ready_timeout_seconds','max_restarts'}
                or row['executable'] not in resources or resources[row['executable']]['kind']!='executable'
                or not _relative(row['entry']) or not isinstance(row['args'],list) or not isinstance(row['env'],dict)
                or row['health_path']!='/health'
                or type(row['ready_timeout_seconds']) not in (int,float) or not math.isfinite(row['ready_timeout_seconds']) or not 0<row['ready_timeout_seconds']<=1800
                or type(row['max_restarts']) is not int or not 0<=row['max_restarts']<=10):
            raise ValueError('invalid_process_spec')
        if any(not isinstance(k,str) or not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*',k) for k in row['env']):raise ValueError('invalid_process_env')
        for text in [*row['args'],*row['env'].values()]:
            if not isinstance(text,str) or '\x00' in text:raise ValueError('invalid_process_template')
            rest=_TOKEN.sub('',text)
            if '{' in rest or '}' in rest:raise ValueError('invalid_process_template')
            if any(part not in {'port','token','instance_id','work','home'} and not (part.startswith('resource:') and part[9:] in resources) for part in _TOKEN.findall(text)):
                raise ValueError('invalid_process_template')
    return deepcopy({'resources':resources,'specs':specs})


class ProcessResources:
    """Only trusted host construction supplies these bindings, never RPC."""
    def __init__(self,plugins):
        if not isinstance(plugins,dict):raise ValueError('invalid_process_bindings')
        for plugin,rows in plugins.items():
            if not _key(plugin) or not isinstance(rows,dict):raise ValueError('invalid_process_bindings')
            for ref,row in rows.items():
                if not _key(ref) or not isinstance(row,dict):raise ValueError('invalid_process_binding')
                fields={'kind','path','sha256'}|({'manifest'} if row.get('kind')=='manifest_tree' else set())
                if (set(row)!=fields or row.get('kind') not in {'executable','manifest_tree'} or not isinstance(row.get('path'),str)
                        or not Path(row['path']).is_absolute() or not _sha(row.get('sha256'))
                        or row['kind']=='manifest_tree' and not _relative(row.get('manifest'))):raise ValueError('invalid_process_binding')
        self._plugins=deepcopy(plugins)

    def resolve(self,plugin,declared):
        row=self._plugins.get(plugin,{}).get(declared['ref'])
        if row is None or row['kind']!=declared['kind'] or row['sha256']!=declared['sha256']:
            raise ProcessError('process_resource_unbound')
        path=Path(row['path'])
        source=path if row['kind']=='executable' else path/row['manifest']
        if row['kind']=='manifest_tree' and not source.resolve().is_relative_to(path.resolve()):raise ProcessError('process_resource_changed')
        try:
            if hashlib.sha256(source.read_bytes()).hexdigest()!=row['sha256']:raise ProcessError('process_resource_changed')
            if row['kind']=='executable':
                if not path.is_file() or not os.access(path,os.X_OK):raise ProcessError('process_resource_changed')
            else:
                files=_json(source.read_text())['files']
                if not isinstance(files,dict):raise ProcessError('process_resource_changed')
                for relative,digest in files.items():
                    child=(path/relative).resolve()
                    if not _relative(relative) or not _sha(digest) or not child.is_relative_to(path.resolve()) or hashlib.sha256(child.read_bytes()).hexdigest()!=digest:
                        raise ProcessError('process_resource_changed')
        except (OSError,ValueError,KeyError,TypeError):raise ProcessError('process_resource_changed') from None
        return path


def load_process_resources(runtime_dir):
    """One host-owned file; absence grants nothing. Never accept its path via RPC."""
    path=Path(runtime_dir)/'process-resources.json'
    try:fd=os.open(path,os.O_RDONLY|getattr(os,'O_NOFOLLOW',0))
    except FileNotFoundError:return ProcessResources({})
    except OSError:raise ValueError('unsafe_process_bindings_file') from None
    try:
        info=os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_uid!=os.getuid() or stat.S_IMODE(info.st_mode)&0o077 or info.st_nlink!=1 or info.st_size>1024*1024:
            raise ValueError('unsafe_process_bindings_file')
        with os.fdopen(fd) as stream:
            fd=None;value=_json(stream.read())
        if not isinstance(value,dict) or set(value)!={'schema_version','plugins'} or type(value['schema_version']) is not int or value['schema_version']!=1:
            raise ValueError('invalid_process_bindings')
        return ProcessResources(value['plugins'])
    finally:
        if fd is not None:os.close(fd)


def _stop(owner,key,item):
    with item.launch_lock:
        owner.context.processes.stop(key,retain=True,expected=item)
        if item.process is not None and item.process.poll() is None:raise ProcessError('process_cleanup_pending')
        if item.work_root is not None and item.work_root.exists():shutil.rmtree(item.work_root)
        item.connection.clear()
        owner.context.processes.release_fixed(key,item)


def stop_owned_processes(owner,*,terminal=False,owner_key=None,closing=None):
    if terminal:(closing or owner._fixed_process_closing).set()
    owner_key=owner.key if owner_key is None else owner_key
    for key,item in list(owner.context.processes.handles.items()):
        if key.startswith(owner_key+':engine:'):
            try:_stop(owner,key,item)
            except (OSError,ProcessError):
                owner._cleanup_required=True
                raise ProcessError('process_cleanup_pending') from None


def fixed_process_call(owner,payload,cancel,deadline):
    from .host import HostError
    action=payload.get('action')
    if set(payload)!=({'action','spec_key','instance_ref'} if action=='stop' else {'action','spec_key'}) or action not in {'ensure','stop'}:
        raise HostError('invalid_process_request')
    name=payload['spec_key'];spec=owner._fixed_process_specs['specs'].get(name) if isinstance(name,str) else None
    if spec is None:raise HostError('undeclared_process_spec')
    key=owner.key+':engine:'+name;supervisor=owner.context.processes
    item=supervisor.handles.get(key)
    if action=='stop':
        if not isinstance(payload['instance_ref'],str) or not payload['instance_ref']:raise HostError('invalid_process_request')
        if item is not None and item.connection.get('instance_ref')==payload['instance_ref']:
            try:_stop(owner,key,item)
            except (OSError,ProcessError):return {'stopped':False,'cleanup_pending':True}
        return {'stopped':True,'cleanup_pending':False}
    if owner._fixed_process_closing.is_set() or owner.handle is None or owner.handle.process.poll() is not None:raise HostError('worker_unavailable')
    if cancel.is_set():raise HostError('request_cancelled')
    if time.monotonic()>=deadline:raise HostError('request_timeout')
    if item is not None:
        if item.state!='ready' or item.process.poll() is not None:raise HostError('process_not_ready')
        return deepcopy(item.connection)
    bindings=owner.context.services.get('process_resources')
    if not isinstance(bindings,ProcessResources):raise HostError('process_resource_unbound')
    try:resources={alias:bindings.resolve(owner.context.plugin_id,row) for alias,row in owner._fixed_process_specs['resources'].items()}
    except ProcessError as error:raise HostError(str(error)) from None
    root=owner._fixed_process_root.resolve();entry=(root/spec['entry']).resolve()
    if not entry.is_relative_to(root) or not entry.is_file():raise HostError('invalid_process_entry')
    instance=secrets.token_hex(16);port=free_port();token=secrets.token_urlsafe(32)
    work_root=owner.context.data_dir/'.dsh-processes'/hashlib.sha256(owner.key.encode()).hexdigest()/instance
    work=work_root/'work';home=work_root/'home'
    work.mkdir(parents=True,mode=0o700);home.mkdir(mode=0o700)
    replacements={'port':str(port),'token':token,'instance_id':instance,'work':str(work),'home':str(home),**{'resource:'+k:str(v) for k,v in resources.items()}}
    def render(text):return _TOKEN.sub(lambda match:replacements[match[1]],text)
    env={key:value for key,value in os.environ.items() if key in {'PATH','LANG','LC_ALL','TMPDIR'}}
    env.update({key:render(value) for key,value in spec['env'].items()});env.update(HOME=str(home),XDG_CACHE_HOME=str(home/'cache'))
    connection={'state':'ready','instance_ref':instance,'base_url':f'http://127.0.0.1:{port}','headers':{'Authorization':'Bearer '+token}}
    if not getattr(owner,'_fixed_process_waiter',None):
        process=owner.handle.process;owner_key=owner.key;closing=owner._fixed_process_closing
        def exited():
            process.wait()
            try:stop_owned_processes(owner,terminal=True,owner_key=owner_key,closing=closing)
            except (OSError,ProcessError):owner._cleanup_required=True
        owner._fixed_process_waiter=threading.Thread(target=exited,name='fixed-process-owner-exit',daemon=True)
        owner._fixed_process_waiter.start()
    class Cancellation:
        def is_set(self):return cancel.is_set() or owner._fixed_process_closing.is_set()
    try:
        supervisor.ensure_fixed(key,[str(resources[spec['executable']]),str(entry),*(render(a) for a in spec['args'])],root,env,
            connection['base_url']+spec['health_path'],ready_timeout=spec['ready_timeout_seconds'],max_restarts=spec['max_restarts'],
            health_headers=connection['headers'],health_identity=instance,cancel_event=Cancellation(),deadline=deadline,
            connection=connection,work_root=work_root)
    except (ProcessError,OSError) as error:
        item=supervisor.handles.get(key)
        if item is not None:
            try:_stop(owner,key,item)
            except (ProcessError,OSError):owner._cleanup_required=True
        elif work_root.exists():shutil.rmtree(work_root)
        raise HostError(str(error) if isinstance(error,ProcessError) else 'process_start_failed') from None
    return deepcopy(connection)
