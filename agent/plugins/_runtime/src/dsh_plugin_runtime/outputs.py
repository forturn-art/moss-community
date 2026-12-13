"""Trusted call intent and immutable generated files; no library/index/worker path authority."""
from contextlib import contextmanager
from contextvars import ContextVar
import base64
import ctypes
import errno
import hashlib
import json
import math
import os
from pathlib import Path
import re
import secrets
import shutil
import stat
import sys
import tempfile
import threading
import time
import uuid

from dsh_plugin_runtime.host import require_principal
from dsh_plugin_runtime.file_access import FileAccess,scoped_file_access
from dsh_plugin_runtime.governance_usage import active_plugin
from dsh_plugin_runtime.execution_scope import current_execution_deadline,current_execution_cancel

CHUNK_BYTES=262144
OUTPUT_ERRORS=frozenset({'output_scope_required','output_scope_closed','output_scope_mismatch','invalid_output_request','output_budget_exceeded','output_stage_invalid','output_integrity_failed','output_already_published','output_not_found','output_publish_failed','request_cancelled','request_timeout'})

class OutputError(ValueError):pass
_INTENT=ContextVar('published_output_intent',default=None)
_BOUND=ContextVar('published_output_scope',default=None)


def _actor(principal):
    require_principal(principal)
    return principal.tenant_id,principal.account_id

def _check(cancel=None,deadline=None):
    if cancel is not None and cancel.is_set():raise OutputError('request_cancelled')
    if deadline is not None and time.monotonic()>=deadline:raise OutputError('request_timeout')

def _name(value):
    if (not isinstance(value,str) or not value or len(value.encode('utf-8'))>255
            or value in ('.','..') or any(x in value for x in ('/','\\')) or any(ord(c)<32 or ord(c)==127 for c in value)):
        raise OutputError('invalid_output_request')
    return value

def _receipt(record):
    return {k:record[k] for k in ('kind','file_id','name','size_bytes','sha256')} | {'download_path':'/api/v1/outputs/'+record['file_id']}

class _Intent:
    def __init__(self,principal,max_bytes,cancel,deadline):
        self.actor=_actor(principal);self.max_bytes=max_bytes;self.cancel=cancel;self.deadline=deadline;self.closed=False;self.used=False

@contextmanager
def published_outputs(principal,*,max_bytes=16777216,cancel_event=None,deadline=None):
    """Platform-only intent, never a plugin/payload API and never blanket writes."""
    if active_plugin.get() is not None or _INTENT.get() is not None:raise OutputError('output_scope_mismatch')
    if type(max_bytes) is not int or max_bytes<=0:raise OutputError('invalid_output_request')
    if deadline is not None and (type(deadline) not in (int,float) or not math.isfinite(deadline)):raise OutputError('invalid_output_request')
    inherited=current_execution_deadline()
    deadline=min(inherited,math.inf if deadline is None else deadline)
    current=current_execution_cancel()
    class Cancellation:
        def is_set(self):return bool(cancel_event is not None and cancel_event.is_set() or current is not None and current.is_set())
    intent=_Intent(principal,max_bytes,Cancellation(),deadline)
    _check(intent.cancel,intent.deadline)
    token=_INTENT.set(intent)
    try:yield
    finally:intent.closed=True;_INTENT.reset(token)

class _Scope:
    def __init__(self,intent,producer,store):
        self.intent=intent;self.producer=producer;self.store=store;self.lock=threading.RLock();self.closed=False;self.stages={};self.reserved=0;self.allocating=None
        self.resource=None;self.finished=threading.Event()
        self.root=Path(tempfile.mkdtemp(prefix='.dsh-outputs-')).resolve();st=self.root.lstat();self.identity=(st.st_dev,st.st_ino)
    def retain(self):
        from .public_services import current_service_binding
        binding=current_service_binding()
        if binding is not None:
            if self.resource is None:self.resource=binding.retain(self.cancel)
            self.resource.check(binding)
    def cancel(self,resource):
        # The invocation owns FileAccess's open writers. Retain both generations
        # until its finally has joined them and removed the unpublished stage.
        self.closed=True
        self.finished.wait()
        resource.release()
    def finish(self):
        self.finished.set()
        if self.resource is not None:self.resource.release()
    def check(self,principal,producer,cancel=None,deadline=None):
        if self.closed or self.intent.closed:raise OutputError('output_scope_closed')
        if _actor(principal)!=self.intent.actor or producer!=self.producer:raise OutputError('output_scope_mismatch')
        _check(self.intent.cancel,self.intent.deadline);_check(cancel,deadline)
    def before_stage(self,path,principal):
        self.check(principal,active_plugin.get())
        if str(path)!=self.allocating:raise OutputError('output_stage_invalid')
    def before_write(self,path,size,principal,*,cancel_event=None,deadline=None):
        self.check(principal,active_plugin.get(),cancel_event,deadline)
        item=self.stages.get(str(path))
        if item is None:raise OutputError('output_stage_invalid')
        if size>item['size_bytes']:raise OutputError('output_budget_exceeded')

@contextmanager
def bind_published_outputs(producer,principal,store):
    """Only the actual trusted hosting.call provider may consume an intent."""
    intent=_INTENT.get()
    if intent is None:yield;return
    if (active_plugin.get() is not None or intent.used or intent.closed or _actor(principal)!=intent.actor
            or not isinstance(producer,str) or not producer):
        raise OutputError('output_scope_mismatch')
    store=output_service(store)
    scope=store.start_producer_scope(intent,producer,principal)
    if type(scope) is not _Scope or scope.intent is not intent or scope.producer!=producer:raise OutputError('output_scope_mismatch')
    intent.used=True;token=_BOUND.set(scope)
    try:
        with scoped_file_access(principal,write_directories=[scope.root],output_budget=scope):
            try:yield
            finally:
                scope.closed=True
                with scope.lock:pass  # Join the actual synchronous publication, never delete under its reader.
    finally:
        _BOUND.reset(token)
        st=scope.root.lstat()
        if scope.root.is_symlink() or (st.st_dev,st.st_ino)!=scope.identity:raise OutputError('output_stage_invalid')
        shutil.rmtree(scope.root)
        scope.finish()


def _directory(path,*,create=False):
    """Open every component anchored/no-follow; creation only on trusted roots."""
    path=Path(path)
    if not path.is_absolute() or '..' in path.parts:raise OSError('unsafe_directory')
    fd=os.open(path.anchor,os.O_RDONLY|os.O_DIRECTORY)
    try:
        for part in path.parts[1:]:
            if create:
                try:os.mkdir(part,0o700,dir_fd=fd)
                except FileExistsError:pass
            child=os.open(part,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW,dir_fd=fd)
            os.close(fd);fd=child
        return fd
    except BaseException:os.close(fd);raise


def _regular(directory,name,*,maximum=None):
    fd=os.open(name,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK,dir_fd=directory)
    st=os.fstat(fd)
    if not stat.S_ISREG(st.st_mode) or st.st_nlink!=1 or maximum is not None and st.st_size>maximum:
        os.close(fd);raise OSError('unsafe_file')
    return fd,st


def _rename_exclusive(directory,source,destination):
    """No check-then-overwrite fallback: the directory becomes visible once."""
    library=ctypes.CDLL(None,use_errno=True)
    name,flag=('renameatx_np',4) if sys.platform=='darwin' else ('renameat2',1)
    function=getattr(library,name,None)
    if function is None:raise OSError('atomic_publish_unavailable')
    function.argtypes=[ctypes.c_int,ctypes.c_char_p,ctypes.c_int,ctypes.c_char_p,ctypes.c_uint]
    function.restype=ctypes.c_int
    if function(directory,source.encode(),directory,destination.encode(),flag)!=0:
        code=ctypes.get_errno()
        if code==errno.EEXIST:raise FileExistsError('output_already_published')
        raise OSError('atomic_publish_failed')


class OutputStore:
    """Deployment-root bound service. Construction does not create persistent data."""
    supports_cancellation=True
    def __init__(self,root):self.root=Path(root).absolute()
    def close(self):
        # Retained resources are cancelled/joined by the existing executor first.
        # Persistent published files belong to the account, not this generation.
        pass
    def start_producer_scope(self,intent,producer,principal):
        if (type(intent) is not _Intent or intent is not _INTENT.get() or intent.used or intent.closed
                or active_plugin.get() is not None or _actor(principal)!=intent.actor):
            raise OutputError('output_scope_mismatch')
        return _Scope(intent,producer,self)
    def _owner(self,principal):return hashlib.sha256(json.dumps(_actor(principal),separators=(',',':')).encode()).hexdigest()
    def _scope(self,principal,producer,cancel,deadline):
        scope=_BOUND.get()
        if scope is None:raise OutputError('output_scope_required')
        if scope.store is not self:raise OutputError('output_scope_mismatch')
        scope.check(principal,producer,cancel,deadline)
        scope.retain()
        return scope
    def invoke(self,payload,principal,*,cancel_event=None,deadline=None,producer=None):
        _actor(principal)
        if not isinstance(payload,dict):raise OutputError('invalid_output_request')
        action=payload.get('action')
        fields={'allocate':{'action','name','size_bytes'},'publish':{'action','stage_path','expected_size','expected_sha256'},'read':{'action','file_id','offset','max_bytes'}}
        if action not in fields or set(payload)!=fields[action]:raise OutputError('invalid_output_request')
        if action=='read':return self.read(payload,principal,cancel_event=cancel_event,deadline=deadline)
        scope=self._scope(principal,producer if producer is not None else active_plugin.get(),cancel_event,deadline)
        with scope.lock:
            scope.check(principal,scope.producer,cancel_event,deadline)
            if action=='allocate':
                name=_name(payload['name']);size=payload['size_bytes']
                if type(size) is not int or size<=0:raise OutputError('invalid_output_request')
                if scope.reserved+size>scope.intent.max_bytes:raise OutputError('output_budget_exceeded')
                target=scope.root/(uuid.uuid4().hex+Path(name).suffix)
                scope.allocating=str(target)
                try:stage=FileAccess().stage({'action':'stage','path':str(target)},principal)
                finally:scope.allocating=None
                path=str(Path(stage['stage_root'])/('output'+Path(name).suffix))
                scope.stages[path]={'name':name,'size_bytes':size,'published':False};scope.reserved+=size
                return {'stage_path':path,'name':name,'size_bytes':size}
            path=payload['stage_path'];item=scope.stages.get(path) if isinstance(path,str) else None
            if item is None:raise OutputError('output_stage_invalid')
            if item['published']:raise OutputError('output_already_published')
            size=payload['expected_size'];digest=payload['expected_sha256']
            if (type(size) is not int or size!=item['size_bytes'] or not isinstance(digest,str) or not re.fullmatch('[a-f0-9]{64}',digest)):
                raise OutputError('invalid_output_request')
            try:
                with FileAccess().seal_owned_stage(path,principal,expected_size=size,expected_sha256=digest,cancel_event=cancel_event,deadline=deadline) as stream:
                    result=self._publish(stream,item,scope,principal,digest,cancel_event,deadline)
            except OutputError:raise
            except (OSError,PermissionError,ValueError) as exc:
                code=str(exc)
                if code in ('request_cancelled','request_timeout'):raise OutputError(code) from None
                raise OutputError('output_integrity_failed') from None
            item['published']=True
            return result
    def _publish(self,stream,item,scope,principal,digest,cancel,deadline):
        parent=None;directory=None;pending=None;committed=False
        try:
            owner=self._owner(principal);parent=_directory(self.root/owner,create=True)
            identifier=uuid.uuid4().hex;pending='.pending-'+secrets.token_hex(16)
            os.mkdir(pending,0o700,dir_fd=parent);directory=os.open(pending,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW,dir_fd=parent)
            fd=os.open('content',os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o400,dir_fd=directory)
            total=0;actual=hashlib.sha256()
            with os.fdopen(fd,'wb') as destination:
                while True:
                    scope.check(principal,scope.producer,cancel,deadline)
                    chunk=stream.read(CHUNK_BYTES)
                    if not chunk:break
                    total+=len(chunk)
                    if total>item['size_bytes']:raise OutputError('output_integrity_failed')
                    actual.update(chunk);destination.write(chunk)
                if total!=item['size_bytes'] or actual.hexdigest()!=digest:raise OutputError('output_integrity_failed')
                destination.flush();os.fsync(destination.fileno());identity=os.fstat(destination.fileno())
            record={'schema_version':1,'kind':'published_output','file_id':identifier,'name':item['name'],'size_bytes':total,'sha256':digest,'producer':scope.producer,'owner':owner,'content_dev':identity.st_dev,'content_ino':identity.st_ino,'content_mtime_ns':identity.st_mtime_ns,'content_ctime_ns':identity.st_ctime_ns}
            fd=os.open('metadata.json',os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o400,dir_fd=directory)
            with os.fdopen(fd,'wb') as metadata:metadata.write(json.dumps(record,ensure_ascii=False,separators=(',',':')).encode());metadata.flush();os.fsync(metadata.fileno())
            os.fsync(directory);scope.check(principal,scope.producer,cancel,deadline)
            self._commit(parent,pending,identifier);committed=True
            # No late cancellation changes this durable publication fact.
            try:os.fsync(parent)
            except OSError:
                return _receipt(record) | {'commit_completed':True,'durability_confirmed':False,'warning':'output_durability_unconfirmed'}
            return _receipt(record)
        except FileExistsError:raise OutputError('output_already_published') from None
        except OutputError:raise
        except OSError:raise OutputError('output_publish_failed') from None
        finally:
            if directory is not None:
                if not committed:
                    for name in ('content','metadata.json'):
                        try:os.unlink(name,dir_fd=directory)
                        except FileNotFoundError:pass
                os.close(directory)
            if parent is not None:
                if pending is not None and not committed:
                    try:os.rmdir(pending,dir_fd=parent)
                    except FileNotFoundError:pass
                os.close(parent)
    def _commit(self,directory,pending,identifier):_rename_exclusive(directory,pending,identifier)
    def open_reader(self,identifier,principal):
        owner=self._owner(principal)
        if not isinstance(identifier,str) or not re.fullmatch('[a-f0-9]{32}',identifier):raise OutputError('output_not_found')
        directory=None;fd=None
        try:
            directory=_directory(self.root/owner/identifier)
            fd,_=_regular(directory,'metadata.json',maximum=65536)
            with os.fdopen(fd,'rb') as source:fd=None;record=json.load(source)
            if (type(record) is not dict or type(record.get('schema_version')) is not int or record.get('schema_version')!=1 or record.get('kind')!='published_output' or record.get('owner')!=owner
                    or record.get('file_id')!=identifier or type(record.get('size_bytes')) is not int or record['size_bytes']<0
                    or not isinstance(record.get('sha256'),str) or not re.fullmatch('[a-f0-9]{64}',record['sha256'])):raise OSError('invalid_metadata')
            try:_name(record['name'])
            except OutputError:raise OSError('invalid_metadata') from None
            fd,st=_regular(directory,'content')
            identity=(st.st_dev,st.st_ino,st.st_size,st.st_mtime_ns,st.st_ctime_ns)
            if identity!=(record['content_dev'],record['content_ino'],record['size_bytes'],record['content_mtime_ns'],record['content_ctime_ns']):raise OSError('identity_changed')
            reader=_Reader(self,_actor(principal),fd,identity,record);fd=None
            try:reader.retain()
            except BaseException:reader.close();raise
            return reader
        except (OSError,KeyError,TypeError,UnicodeError,json.JSONDecodeError):raise OutputError('output_not_found') from None
        finally:
            if fd is not None:os.close(fd)
            if directory is not None:os.close(directory)
    def read_reader(self,reader,offset,principal,*,max_bytes=CHUNK_BYTES,cancel_event=None,deadline=None):
        if type(reader) is not _Reader or reader._store is not self or reader._actor!=_actor(principal):raise OutputError('output_scope_mismatch')
        return reader.read(offset,max_bytes,cancel_event,deadline)
    def read(self,payload,principal,*,cancel_event=None,deadline=None):
        if (type(payload) is not dict or set(payload) not in ({'file_id','offset','max_bytes'},{'action','file_id','offset','max_bytes'})
                or 'action' in payload and payload['action']!='read'):raise OutputError('invalid_output_request')
        _check(cancel_event,deadline)
        reader=self.open_reader(payload['file_id'],principal)
        try:return self.read_reader(reader,payload['offset'],principal,max_bytes=payload['max_bytes'],cancel_event=cancel_event,deadline=deadline)
        finally:reader.close()


class _Reader:
    """Actual owned inode and provider-only lease; never a wire capability."""
    __slots__=('_store','_actor','_fd','_identity','_record','_lock','_resource','_closed')
    def __init__(self,store,actor,fd,identity,record):
        self._store=store;self._actor=actor;self._fd=fd;self._identity=identity;self._record=record
        self._lock=threading.RLock();self._resource=None;self._closed=False
    def retain(self):
        from .public_services import current_service_binding
        binding=current_service_binding()
        if binding is not None:
            def cancel(resource):
                self.close()
                resource.release()
            self._resource=binding.retain(cancel)
    def read(self,offset,limit,cancel,deadline):
        from .public_services import current_service_binding
        with self._lock:
            if self._closed:raise OutputError('output_scope_closed')
            if self._resource is not None:self._resource.check(current_service_binding())
            _check(cancel,deadline)
            if type(offset) is not int or offset<0 or offset>self._record['size_bytes'] or type(limit) is not int or not 1<=limit<=CHUNK_BYTES:
                raise OutputError('invalid_output_request')
            def identity():
                st=os.fstat(self._fd)
                return st.st_dev,st.st_ino,st.st_size,st.st_mtime_ns,st.st_ctime_ns
            if identity()!=self._identity:raise OutputError('output_not_found')
            content=os.pread(self._fd,limit,offset);_check(cancel,deadline)
            if identity()!=self._identity:raise OutputError('output_not_found')
            return _receipt(self._record) | {'offset':offset,'next_offset':offset+len(content),'eof':offset+len(content)==self._record['size_bytes'],'content_base64':base64.b64encode(content).decode('ascii')}
    def close(self):
        with self._lock:
            if self._closed:return
            os.close(self._fd);self._closed=True
            if self._resource is not None:self._resource.release()


class _ManagedOutputs:
    """Only five typed host operations; never unwrap the provider to a caller."""
    __slots__=('_reference',)
    supports_cancellation=True
    def __init__(self,reference):self._reference=reference
    def _call(self,method,args,kwargs):
        reference=self._reference;result=None
        try:
            with reference._executor._service_lease(reference._binding,kwargs.get('cancel_event')):
                target=reference._executor._service_target(reference._binding,())
                if not isinstance(target,OutputStore):raise OutputError('output_scope_mismatch')
                result=getattr(target,method)(*args,**kwargs)
            return result
        except BaseException as error:
            # Preserve only a definite immutable publication from the actual
            # store when cancellation/disposal races after its atomic commit.
            # Every earlier error still rejects; no replay or new authority.
            if (isinstance(error,RuntimeError) and str(error) in {'request_cancelled','request_timeout','provider_generation_expired','consumer_generation_expired'}
                    and method=='invoke' and type(args[0]) is dict and args[0].get('action')=='publish'
                    and type(result) is dict and result.get('kind')=='published_output'
                    and result.get('sha256')==args[0].get('expected_sha256')
                    and result.get('size_bytes')==args[0].get('expected_size')):
                return result
            if method=='open_reader' and type(result) is _Reader:result.close()
            if method=='start_producer_scope' and type(result) is _Scope:
                result.closed=True
                shutil.rmtree(result.root)
                result.finish()
            raise
    def start_producer_scope(self,intent,producer,principal):return self._call('start_producer_scope',(intent,producer,principal),{})
    def invoke(self,payload,principal,*,cancel_event=None,deadline=None,producer=None):
        return self._call('invoke',(payload,principal),{'cancel_event':cancel_event,'deadline':deadline,'producer':producer})
    def open_reader(self,identifier,principal):return self._call('open_reader',(identifier,principal),{})
    def read_reader(self,reader,offset,principal,*,max_bytes=CHUNK_BYTES,cancel_event=None,deadline=None):
        return self._call('read_reader',(reader,offset,principal),{'max_bytes':max_bytes,'cancel_event':cancel_event,'deadline':deadline})
    def read(self,payload,principal,*,cancel_event=None,deadline=None):return self._call('read',(payload,principal),{'cancel_event':cancel_event,'deadline':deadline})


def output_service(value):
    """Narrow outputs-only typed capability, no generic raw-service fallback."""
    from .public_services import _ServiceReference
    if isinstance(value,OutputStore):return value
    reference=value._reference if type(value) is _ManagedOutputs else value
    if type(reference) is not _ServiceReference or reference._path or reference._binding[0]!='outputs':
        raise OutputError('output_scope_mismatch')
    with reference._executor._service_lease(reference._binding):
        if not isinstance(reference._executor._service_target(reference._binding,()),OutputStore):
            raise OutputError('output_scope_mismatch')
    return value if type(value) is _ManagedOutputs else _ManagedOutputs(reference)


class OutputsProxy:
    def __init__(self,request):self.request=request
    def _call(self,action,payload,cancel_event):
        if type(payload) is not dict or 'action' in payload:raise OutputError('invalid_output_request')
        from .process_services import RemoteServiceError
        try:return self.request({**payload,'action':action},cancel_event=cancel_event)
        except RemoteServiceError as exc:
            raise OutputError(str(exc) if str(exc) in OUTPUT_ERRORS else 'output_publish_failed') from None
    def allocate(self,payload,*,cancel_event=None):return self._call('allocate',payload,cancel_event)
    def publish(self,payload,*,cancel_event=None):return self._call('publish',payload,cancel_event)
    def read(self,payload,*,cancel_event=None):return self._call('read',payload,cancel_event)


def mount_outputs(app,host,get_current_account):
    """Owner authenticated bytes only; independent of producer lifecycle."""
    from fastapi import Depends,HTTPException
    from fastapi.responses import StreamingResponse
    from starlette.concurrency import run_in_threadpool
    from urllib.parse import quote
    from dsh_plugin_runtime.adapters import principal_from_account
    @app.get('/api/v1/outputs/{file_id}')
    async def download(file_id:str,account=Depends(get_current_account)):
        try:service=output_service(host.services.get('outputs'))
        except (OutputError,RuntimeError):raise HTTPException(404) from None
        principal=principal_from_account(account)
        holder={'reader':None,'closed':False};lock=threading.Lock()
        def close():
            with lock:
                holder['closed']=True;reader=holder['reader'];holder['reader']=None
            if reader is not None:reader.close()
        def open_reader():
            reader=service.open_reader(file_id,principal)
            with lock:
                if holder['closed']:
                    reader.close();raise OutputError('output_scope_closed')
                holder['reader']=reader
            return reader
        try:
            reader=await run_in_threadpool(open_reader)
            first=await run_in_threadpool(service.read_reader,reader,0,principal)
        except (OutputError,RuntimeError):
            close();raise HTTPException(404) from None
        except BaseException:
            close();raise
        async def body():
            try:
                value=first
                while True:
                    yield base64.b64decode(value['content_base64'],validate=True)
                    if value['eof']:break
                    value=await run_in_threadpool(service.read_reader,reader,value['next_offset'],principal)
            finally:close()
        from starlette.background import BackgroundTask
        return StreamingResponse(body(),background=BackgroundTask(close),media_type='application/octet-stream',headers={'Content-Length':str(first['size_bytes']),'Content-Disposition':"attachment; filename*=UTF-8''"+quote(first['name'],safe=''),'Cache-Control':'no-store','X-Content-Type-Options':'nosniff'})
