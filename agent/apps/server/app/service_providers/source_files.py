import base64
from contextlib import closing, nullcontext
import hashlib,json,os,re,sqlite3,stat,threading,time,uuid
from pathlib import Path
from ..file_lifecycle import intake_expired
"""Stable source protocol adapter to the current resource-library instance.

The provider does not open a legacy database or resolve a caller path.
"""
from dsh_plugin_runtime.host import HostError, require_principal
from dsh_plugin_runtime.public_services import ServiceDescriptor
from ._resource_library_bridge import _host, _result

MAX_SOURCE_BYTES = 8 * 1024 * 1024
MAX_TABULAR_BYTES = 2 * 1024**3
MAX_CHUNK_BYTES = 1024 * 1024
CORDIS_OWNER = 'platform-file-sources'
DEPENDENCIES = ('platform.identity.directory.v1',)
DESCRIPTORS = (ServiceDescriptor('platform.files.source.v1', 'file_sources', 'platform.files', 'request', 'library'),)


class HostedFileSourceService:
    supports_cancellation = True

    def __init__(self, db_path=None, files_root=None):
        # Keep constructor compatibility for existing consumers. Locations are
        # no longer a selector: the live Host owns the only active data root.
        pass

    def invoke(self, payload, principal, *, cancel_event=None, deadline=None):
        principal = require_principal(principal)
        from .library_files import HostedFileAccessService
        HostedFileAccessService._check(cancel_event,deadline)
        request = {'action':'source', 'request':payload}
        if deadline is not None:
            request['deadline'] = deadline
        response = _host().call('resource-library', 'query', request, principal,
                                cancel_event=cancel_event)
        if isinstance(response, dict) and response.get('ok') is False:
            # Only a trusted structured failure acquires the public error type.
            # Arbitrary provider exceptions never become public machine codes.
            code = response.get('error')
            if not isinstance(code, str) or re.fullmatch(r'[a-z][a-z0-9_]{0,100}', code) is None:
                code = 'public_service_failed'
            raise HostError(code) from None
        return _result(response)




class FileSourceService:
    supports_cancellation = True

    @staticmethod
    def _check_request(cancel_event, deadline):
        if deadline is not None and time.monotonic() >= deadline:
            raise ValueError("request_timeout")
        if cancel_event is not None and cancel_event.is_set():
            raise ValueError("request_cancelled")

    def __init__(self, db_path, files_root, *, directory=None):
        self.directory = directory
        self.db_path = Path(db_path).resolve()
        self.files_root = Path(files_root).resolve()
        self._readers = {}
        self._reader_lock = threading.RLock()
        self._closed = False

    def _record(self, ref, principal):
        require_principal(principal)
        if self.directory is None or not self.directory.validate_user(principal.account_id,principal).get("active"):
            raise ValueError("source_not_found")
        if (not isinstance(ref, dict) or set(ref) != {'kind','fid'} or ref['kind'] != 'library_file'
                or not isinstance(ref['fid'], str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,100}', ref['fid'])):
            raise ValueError('invalid_source_ref')
        try:
            with closing(sqlite3.connect(self.db_path.as_uri() + '?mode=ro', uri=True)) as db:
                db.row_factory = sqlite3.Row
                row = db.execute('SELECT * FROM file WHERE id=? AND tenant=? AND owner_account_id=?',
                                 (ref['fid'],principal.tenant_id,principal.account_id)).fetchone()
                if not row:
                    raise ValueError('source_not_found')
                life = db.execute('SELECT * FROM file_lifecycle WHERE file_id=?',
                                  (ref['fid'],)).fetchone() if db.execute(
                    "SELECT 1 FROM sqlite_master WHERE name='file_lifecycle'").fetchone() else None
                if life and (life['lifecycle'] not in ('saved','temporary') or intake_expired(dict(life))):
                    raise ValueError('source_not_found')
                item = dict(row)
                # FileStore's existing upload placeholder is not a published
                # source, even when the first chunks form a readable ZIP.
                if item.get('size')=='…':
                    raise ValueError('source_not_ready')
                item['version'] = life['version'] if life else 1
                # Same legacy rule as FileLifecycle: an absent row is saved.
                item['lifecycle'] = life['lifecycle'] if life else 'saved'
                item['expires_at'] = life['expires_at'] if life else None
                return item
        except sqlite3.Error:
            raise ValueError('source_unavailable') from None

    def _snapshot(self, ref, principal, *, cancel_event=None, deadline=None):
        self._check_request(cancel_event, deadline)
        record = self._record(ref, principal)
        name = record['name']
        if not isinstance(name,str) or Path(name).name != name or '/' in name or '\\' in name or '\x00' in name:
            raise ValueError('source_not_found')
        path = self.files_root / (ref['fid'] + '_' + name)
        try:
            fd = os.open(path, os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0))
            with os.fdopen(fd, 'rb') as stream:
                before = os.fstat(stream.fileno())
                if not stat.S_ISREG(before.st_mode):
                    raise ValueError('source_not_found')
                if before.st_size > MAX_SOURCE_BYTES:
                    raise ValueError('source_too_large')
                chunks = []
                size = 0
                while size <= MAX_SOURCE_BYTES:
                    self._check_request(cancel_event, deadline)
                    chunk = stream.read(min(64 * 1024, MAX_SOURCE_BYTES + 1 - size))
                    self._check_request(cancel_event, deadline)
                    if not chunk:
                        break
                    chunks.append(chunk)
                    size += len(chunk)
                raw = b''.join(chunks)
                after = os.fstat(stream.fileno())
                current = os.stat(path, follow_symlinks=False)
            if len(raw) > MAX_SOURCE_BYTES:
                raise ValueError('source_too_large')
            identity = lambda s: (s.st_dev,s.st_ino,s.st_size,s.st_mtime_ns,s.st_ctime_ns)
            if identity(before) != identity(after) or identity(after) != identity(current):
                raise ValueError('source_changed')
        except OSError:
            raise ValueError('source_not_found') from None
        # Recheck metadata after the read: a revoke must not disclose a late chunk.
        fresh = self._record(ref, principal)
        if fresh['name'] != name or fresh['version'] != record['version']:
            raise ValueError('source_changed')
        return raw, {'source_ref':ref,'name':name,'filename':name,'size':len(raw),
                     'version':record['version'],'source_sha256':hashlib.sha256(raw).hexdigest(),
                     'lifecycle':record['lifecycle'],'expires_at':record['expires_at']}

    @staticmethod
    def _file_identity(value):
        return (value.st_dev,value.st_ino,value.st_size,value.st_mtime_ns,value.st_ctime_ns)

    def _verified_stream(self, ref, principal, *, cancel_event=None, deadline=None):
        self._check_request(cancel_event,deadline)
        record=self._record(ref,principal);name=record['name']
        if not isinstance(name,str) or Path(name).name!=name or '/' in name or '\\' in name or '\x00' in name:
            raise ValueError('source_not_found')
        path=self.files_root/(ref['fid']+'_'+name)
        stream=None
        try:
            stream=os.fdopen(os.open(path,os.O_RDONLY|getattr(os,'O_NOFOLLOW',0)),'rb')
            before=os.fstat(stream.fileno())
            if not stat.S_ISREG(before.st_mode):raise ValueError('source_not_found')
            if before.st_size>MAX_TABULAR_BYTES:raise ValueError('source_too_large')
            digest=hashlib.sha256()
            while chunk:=stream.read(1024*1024):
                self._check_request(cancel_event,deadline);digest.update(chunk)
            identity=self._file_identity(before)
            if identity!=self._file_identity(os.fstat(stream.fileno())) or identity!=self._file_identity(os.stat(path,follow_symlinks=False)):
                raise ValueError('source_changed')
            fresh=self._record(ref,principal)
            if fresh['name']!=name or fresh['version']!=record['version']:raise ValueError('source_changed')
            stream.seek(0)
            info={'source_ref':ref,'name':name,'filename':name,'size':before.st_size,'version':record['version'],'source_sha256':digest.hexdigest(),
                  'lifecycle':record['lifecycle'],'expires_at':record['expires_at']}
            return stream,info,identity,path
        except OSError:
            if stream is not None:stream.close()
            raise ValueError('source_not_found') from None
        except BaseException:
            if stream is not None:stream.close()
            raise

    def _close_reader(self, reader_ref, *, keep_result=False):
        entry=self._readers.get(reader_ref)
        if entry:
            if not entry.get('physical_closed'):
                # Keep the entry until every physical close succeeds, so a failed
                # cleanup cannot disappear from the owner's outstanding resources.
                errors=[]
                for resource in (entry['iterator'],entry['reader'],entry['stream']):
                    try:resource.close()
                    except BaseException as error:errors.append(error)
                if errors:raise errors[0]
                entry['physical_closed']=True
            if not keep_result:
                if entry.get('timer'):entry['timer'].cancel()
                self._readers.pop(reader_ref,None)

    def _expire_reader(self, reader_ref):
        with self._reader_lock:self._close_reader(reader_ref)

    def close(self):
        with self._reader_lock:
            self._closed=True
            errors=[]
            for ref in list(self._readers):
                try:self._close_reader(ref)
                except BaseException as error:errors.append(error)
            if errors:raise errors[0]

    @staticmethod
    def _project_page(result, projection):
        """The public six-field DTO; projection changes no cell values or types."""
        if projection is None:return result
        fields=('cell','value','type','raw_value','number_format','xml_type')
        cells=result['cells']
        if projection=='cell_rows/1':
            return {**result,'cells':[[cell.get(key) for key in fields] for cell in cells],
                    'projection':projection}
        columns={};constants={}
        for key in fields:
            values=[cell.get(key) for cell in cells]
            encoded=[json.dumps(value,ensure_ascii=False,separators=(',',':'),sort_keys=True) for value in values]
            if values and all(value==encoded[0] for value in encoded):constants[key]=values[0]
            else:columns[key]=values
        return {**{key:value for key,value in result.items() if key!='cells'},
                'cell_columns':columns,'cell_constants':constants,'cell_count':len(cells),
                'projection':projection}

    def _tabular(self, payload, principal, cancel_event, deadline):
        action=payload['action'];self._check_request(cancel_event,deadline)
        allowed={'action','source_ref','expected_source_sha256','expected_version','sheet','range','mode','projection','header_rows'} if action=='tabular.open' else {'action','reader_ref','page_index'}
        if set(payload)-allowed:raise ValueError('invalid_source_request')
        if action=='tabular.open':
            if payload.get('projection') not in (None,'cell_rows/1','cell_columns/1'):
                raise ValueError('invalid_source_request')
            rows=payload.get('header_rows',[])
            if (type(rows) is not list or len(rows)>32
                    or any(type(row) is not int or not 1<=row<=1048576 for row in rows)
                    or len(rows)!=len(set(rows))):raise ValueError('invalid_source_request')
        with self._reader_lock:
            if self._closed:raise ValueError('source_service_closed')
            for ref,entry in list(self._readers.items()):
                if entry['expires']<time.monotonic():self._close_reader(ref)
            if action=='tabular.open':
                if sum(e['owner']==(principal.tenant_id,principal.account_id) for e in self._readers.values())>=2 or len(self._readers)>=16:raise ValueError('tabular_reader_limit')
                stream,info,identity,path=self._verified_stream(payload.get('source_ref'),principal,cancel_event=cancel_event,deadline=deadline)
                if payload.get('expected_source_sha256',info['source_sha256'])!=info['source_sha256'] or payload.get('expected_version',info['version'])!=info['version']:
                    stream.close();raise ValueError('source_changed')
                from dsh_plugin_runtime.tabular import TabularStream
                try:
                    reader=TabularStream(info['name'],stream,{**{k:payload[k] for k in ('sheet','range','mode') if k in payload},'header_rows':list(rows),'cancel_check':lambda:self._check_request(cancel_event,deadline) or False})
                    iterator=reader.cells()
                except BaseException:stream.close();raise
                ref=uuid.uuid4().hex
                self._readers[ref]={'owner':(principal.tenant_id,principal.account_id),'stream':stream,'info':info,'identity':identity,'path':path,'reader':reader,'iterator':iterator,'expires':time.monotonic()+120,'next':0,'last':None,'pending':None,'eof':False,'projection':payload.get('projection')}
                timer=threading.Timer(120,self._expire_reader,args=(ref,));timer.daemon=True
                self._readers[ref]['timer']=timer;timer.start()
                return {**info,'reader_ref':ref,'metadata':dict(reader.metadata)}
            ref=payload.get('reader_ref');entry=self._readers.get(ref)
            if entry is None:
                if action=='tabular.close':return {'closed':True}
                raise ValueError('tabular_reader_expired')
            if entry['owner']!=(principal.tenant_id,principal.account_id):raise ValueError('source_not_found')
            if action=='tabular.close':self._close_reader(ref);return {'closed':True}
            try:
                # EOF closes the descriptor, not the authority of a cached page.
                fresh=self._record(entry['info']['source_ref'],principal)
                if (fresh['name']!=entry['info']['name'] or fresh['version']!=entry['info']['version']
                    or self._file_identity(os.stat(entry['path'],follow_symlinks=False))!=entry['identity']
                    or not entry.get('physical_closed') and self._file_identity(os.fstat(entry['stream'].fileno()))!=entry['identity']):
                    raise ValueError('source_changed')
                index=payload.get('page_index')
                if type(index) is not int or index<0:raise ValueError('invalid_source_range')
                if index==entry['next']-1 and entry['last'] is not None:
                    self._check_request(cancel_event,deadline)
                    return entry['last']
                if index!=entry['next'] or entry['eof']:raise ValueError('invalid_page_index')
                entry['reader'].options['cancel_check']=lambda:self._check_request(cancel_event,deadline) or False
                entry['reader'].deadline=time.monotonic()+30
                cells=[];used=0
                while len(cells)<1000:
                    self._check_request(cancel_event,deadline)
                    cell=entry['pending'];entry['pending']=None
                    if cell is None:
                        try:cell=next(entry['iterator'])
                        except StopIteration:entry['eof']=True;break
                    amount=len(json.dumps(cell,ensure_ascii=False).encode())
                    if amount>256*1024:raise ValueError('cell_payload_limit')
                    if used+amount>256*1024:entry['pending']=cell;break
                    cells.append(cell);used+=amount
                # Recheck after reading; no late revoked/changed page is returned.
                again=self._record(entry['info']['source_ref'],principal)
                if again['version']!=fresh['version'] or self._file_identity(os.fstat(entry['stream'].fileno()))!=entry['identity'] or self._file_identity(os.stat(entry['path'],follow_symlinks=False))!=entry['identity']:raise ValueError('source_changed')
                result={**entry['info'],'reader_ref':ref,'page_index':index,'cells':cells,'eof':entry['eof'],'metadata':dict(entry['reader'].metadata)}
                result=self._project_page(result,entry['projection'])
                if len(json.dumps(result,ensure_ascii=False).encode())>524288:raise ValueError('page_payload_limit')
                self._check_request(cancel_event,deadline)
                entry.update(next=index+1,last=result)
                if entry['eof']:self._close_reader(ref,keep_result=True)
                return result
            except BaseException:self._close_reader(ref);raise

    def owns_reference(self,fid):
        from ..library_migration import library_active
        if library_active(self.db_path):return False
        if not isinstance(fid,str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,100}',fid):return False
        with closing(sqlite3.connect(self.db_path.as_uri()+'?mode=ro',uri=True)) as db:
            return db.execute('SELECT 1 FROM file WHERE id=?',(fid,)).fetchone() is not None

    def read_file(self,payload,principal,*,cancel_event=None,deadline=None):
        from .library_files import HostedFileAccessService,MAX_CHUNK_BYTES
        HostedFileAccessService._check(cancel_event,deadline)
        if (not isinstance(payload,dict) or payload.get('action') not in ('describe','read')
                or set(payload)-{'action','file_ref','expected_version','expected_sha256','offset','max_bytes'}):
            raise ValueError('invalid_file_access_request')
        fid=payload.get('file_ref');ref={'kind':'library_file','fid':fid}
        try:stream,info,identity,path=self._verified_stream(ref,principal,cancel_event=cancel_event,deadline=deadline)
        except ValueError as exc:
            if str(exc)=='source_not_found':raise ValueError('file_not_found') from None
            raise
        try:
            result={'file_ref':fid,'version':info['version'],'sha256':info['source_sha256'],
                    'name':info['name'],'total_bytes':info['size'],
                    'lifecycle':info['lifecycle'],'expires_at':info['expires_at']}
            if (payload.get('expected_version',info['version'])!=info['version'] or
                    payload.get('expected_sha256',info['source_sha256'])!=info['source_sha256']):
                raise ValueError('file_changed')
            if payload['action']=='read':
                offset=payload.get('offset',0);maximum=payload.get('max_bytes',256*1024)
                if type(offset) is not int or not 0<=offset<=info['size'] or type(maximum) is not int or not 1<=maximum<=MAX_CHUNK_BYTES:
                    raise ValueError('invalid_file_access_request')
                if 'expected_version' not in payload or 'expected_sha256' not in payload:raise ValueError('file_version_required')
                stream.seek(offset);data=stream.read(maximum);end=offset+len(data)
                result.update(offset=offset,next_offset=end,eof=end==info['size'],content_base64=base64.b64encode(data).decode())
            fresh=self._record(ref,principal)
            if fresh['name']!=info['name'] or fresh['version']!=info['version'] or self._file_identity(os.fstat(stream.fileno()))!=identity or self._file_identity(os.stat(path,follow_symlinks=False))!=identity:
                raise ValueError('file_changed')
            HostedFileAccessService._check(cancel_event,deadline)
            return result
        finally:stream.close()

    def invoke(self, payload, principal, *, cancel_event=None, deadline=None):
        if self._closed:raise ValueError('source_service_closed')
        if deadline is not None and time.monotonic()>=deadline:
            raise ValueError('request_timeout')
        require_principal(principal)
        if isinstance(payload,dict) and payload.get('action') in ('tabular.open','tabular.page','tabular.close'):
            return self._tabular(payload,principal,cancel_event,deadline)
        if isinstance(payload,dict) and payload.get('action') in ('describe','tabular.validate'):
            if set(payload)-{'action','source_ref','expected_source_sha256','expected_version'}:raise ValueError('invalid_source_request')
            if payload['action']=='describe':
                try:_,info=self._snapshot(payload.get('source_ref'),principal,cancel_event=cancel_event,deadline=deadline)
                except ValueError as exc:
                    if str(exc)!='source_too_large':raise
                    stream,info,_,_=self._verified_stream(payload.get('source_ref'),principal,cancel_event=cancel_event,deadline=deadline)
                    stream.close()
            else:
                stream,info,_,_=self._verified_stream(payload.get('source_ref'),principal,cancel_event=cancel_event,deadline=deadline)
                stream.close()
            self._check_request(cancel_event,deadline)
            if payload.get('expected_source_sha256',info['source_sha256'])!=info['source_sha256'] or payload.get('expected_version',info['version'])!=info['version']:raise ValueError('source_changed')
            return info
        if not isinstance(payload,dict) or set(payload) - {
            'action','source_ref','offset','max_bytes','expected_source_sha256','expected_version'}:
            raise ValueError('invalid_source_request')
        if payload.get('action') not in ('describe','read'):
            raise ValueError('unsupported_source_action')
        if cancel_event is not None and cancel_event.is_set():
            raise ValueError('request_cancelled')
        if payload['action'] == 'read':
            offset = payload.get('offset',0)
            maximum = payload.get('max_bytes',256*1024)
            if type(offset) is not int or offset < 0 or type(maximum) is not int or not 1 <= maximum <= MAX_CHUNK_BYTES:
                raise ValueError('invalid_source_range')
            if not isinstance(payload.get('expected_source_sha256'),str) or len(payload['expected_source_sha256']) != 64:
                raise ValueError('source_version_required')
        raw, info = self._snapshot(payload.get('source_ref'),principal,cancel_event=cancel_event,deadline=deadline)
        if deadline is not None and time.monotonic()>=deadline:
            raise ValueError('request_timeout')
        if payload.get('expected_source_sha256',info['source_sha256']) != info['source_sha256']:
            raise ValueError('source_changed')
        if payload.get('expected_version',info['version']) != info['version']:
            raise ValueError('source_changed')
        if cancel_event is not None and cancel_event.is_set():
            raise ValueError('request_cancelled')
        if payload['action'] == 'describe':
            return info
        chunk = raw[offset:offset+maximum]
        return {**info,'offset':offset,'next_offset':offset+len(chunk),'eof':offset+len(chunk)>=len(raw),
                'content_base64':base64.b64encode(chunk).decode('ascii')}


class SourceProtocol:
    supports_cancellation=True

    def __init__(self,current,legacy):
        self.current,self.legacy=current,legacy
        self._readers={}
        self._reader_lock=threading.RLock()
        self._closed=False

    @staticmethod
    def _binding():
        from dsh_plugin_runtime.public_services import current_service_binding
        return current_service_binding()

    def _check_owner(self,entry,principal):
        if entry['owner']!=(principal.tenant_id,principal.account_id):raise ValueError('source_not_found')
        current=self._binding()
        if entry['lease'] is not None:
            entry['lease'].check(current)
        elif entry['binding'] is not None and not entry['binding'].same_binding(current):
            raise RuntimeError('resource_binding_mismatch')
        elif entry['binding'] is None and current is not None:
            raise RuntimeError('resource_binding_mismatch')

    def _close_entry(self,entry,*,keep_result=False):
        if not entry.get('physical_closed'):
            cleanup=entry.get('cleanup')
            if cleanup is not None and cleanup.bound:
                # The slot targets the original invocation/worker even if the
                # current Host has moved to another provider generation.
                closed=cleanup.cancel_unstarted() or cleanup.worker_exited
                if not closed:
                    try:
                        if entry.get('backend_ref') is None:
                            response=cleanup.result(timeout_s=5)
                            reply=_result(response) if response is not None else None
                            raw=reply.get('reader_ref') if isinstance(reply,dict) else None
                            if isinstance(raw,str) and raw:entry['backend_ref']=raw
                        if entry.get('backend_ref') is not None:
                            response=cleanup.call('query',{'action':'source','request':{
                                'action':'tabular.close','reader_ref':entry['backend_ref']}},timeout_s=5)
                            reply=_result(response)
                            closed=isinstance(reply,dict) and reply.get('closed') is True
                    except Exception:
                        # Permission/transport failure is not a close receipt.
                        # Only this opt-in allocation's captured worker may stop.
                        closed=False
                    if not closed:closed=cleanup.stop_worker() or cleanup.worker_exited
                if not closed:raise RuntimeError('source_reader_cleanup_unknown')
            elif entry.get('backend_ref') is not None:
                reply=entry['backend'].invoke({'action':'tabular.close','reader_ref':entry['backend_ref']},entry['principal'])
                if not isinstance(reply,dict) or reply.get('closed') is not True:
                    raise RuntimeError('source_reader_cleanup_unknown')
            elif cleanup is not None and not cleanup.cancel_unstarted():
                raise RuntimeError('source_reader_cleanup_unknown')
            # The atomic cancelled ticket proves no dispatch. The local FileSourceService
            # inserts a reader only in its final successful open return path.
            entry['physical_closed']=True
            if entry['lease'] is not None:
                entry['lease'].release()
                entry['lease']=None
        if not keep_result:
            if entry.get('timer'):entry['timer'].cancel()
            self._readers.pop(entry['ref'],None)

    def _cancel_reader(self,entry,resource):
        # This callback owns exactly this previously opened handle. It may close
        # it through its original backend, never re-enter the expired source view.
        with self._reader_lock:
            entry['cancelled']=True
            self._close_entry(entry)

    def _expire_reader(self,ref):
        with self._reader_lock:
            entry=self._readers.get(ref)
            if entry is not None:self._close_entry(entry)

    def invoke(self,payload,principal,*,cancel_event=None,deadline=None):
        require_principal(principal)
        action=payload.get('action') if isinstance(payload,dict) else None
        with self._reader_lock:
            if self._closed:raise ValueError('source_service_closed')
            if action in ('tabular.page','tabular.close'):
                if set(payload)-{'action','reader_ref','page_index'}:raise ValueError('invalid_source_request')
                entry=self._readers.get(payload.get('reader_ref'))
                if entry is None:
                    if action=='tabular.close':return {'closed':True}
                    raise ValueError('tabular_reader_expired')
                self._check_owner(entry,principal)
                FileSourceService._check_request(cancel_event,deadline)
                if action=='tabular.close':
                    self._close_entry(entry)
                    return {'closed':True}
                try:
                    if entry.get('physical_closed'):
                        last=entry.get('last')
                        # The original backend handle is closed. Reuse its public
                        # pinned-source validation before disclosing retained cells.
                        fresh=entry['backend'].invoke({'action':'describe','source_ref':last['source_ref'],
                            'expected_version':last['version'],'expected_source_sha256':last['source_sha256']},
                            principal,cancel_event=cancel_event,deadline=deadline)
                        if not isinstance(fresh,dict) or fresh.get('name')!=last['name']:raise ValueError('source_changed')
                        self._check_owner(entry,principal)
                        FileSourceService._check_request(cancel_event,deadline)
                        index=payload.get('page_index')
                        if type(index) is not int or index<0:raise ValueError('invalid_source_range')
                        if index==last['page_index']:return last
                        raise ValueError('invalid_page_index')
                    reply=entry['backend'].invoke({**payload,'reader_ref':entry['backend_ref']},principal,cancel_event=cancel_event,deadline=deadline)
                    if isinstance(reply,dict):reply={**reply,'reader_ref':entry['ref']}
                    self._check_owner(entry,principal)
                    FileSourceService._check_request(cancel_event,deadline)
                    if isinstance(reply,dict) and reply.get('eof') is True:
                        entry['last']=reply
                        self._close_entry(entry,keep_result=True)
                    return reply
                except BaseException:
                    self._close_entry(entry)
                    raise
            ref=payload.get('source_ref') if isinstance(payload,dict) else None
            old=isinstance(ref,dict) and self.legacy.owns_reference(ref.get('fid'))
            backend=self.legacy if old else self.current
            if action!='tabular.open':
                return backend.invoke(payload,principal,cancel_event=cancel_event,deadline=deadline)
            binding=self._binding()
            reader_ref=uuid.uuid4().hex
            while reader_ref in self._readers:reader_ref=uuid.uuid4().hex
            entry={'owner':(principal.tenant_id,principal.account_id),'principal':principal,
                   'backend':backend,'binding':binding,'lease':None,'ref':reader_ref,
                   'backend_ref':None,'cancelled':False,'cleanup':None}
            # Register before dispatch: an unknown allocation remains visible to
            # owner close/recovery and keeps its retained resource until proven closed.
            self._readers[reader_ref]=entry
            if isinstance(backend,HostedFileSourceService):
                from dsh_plugin_runtime.public_services import invocation_cleanup
                scope=invocation_cleanup()
            else:scope=nullcontext(None)
            try:
                with scope as cleanup:
                    entry['cleanup']=cleanup
                    if binding is not None:entry['lease']=binding.retain(lambda resource:self._cancel_reader(entry,resource))
                    reply=backend.invoke(payload,principal,cancel_event=cancel_event,deadline=deadline)
                backend_ref=reply.get('reader_ref') if isinstance(reply,dict) else None
                if not isinstance(backend_ref,str) or not backend_ref:raise ValueError('invalid_source_reader')
                entry['backend_ref']=backend_ref
                # The public opaque ref must not be usable at the backend query.
                if reader_ref==backend_ref:
                    self._readers.pop(reader_ref)
                    reader_ref=uuid.uuid4().hex
                    while reader_ref==backend_ref or reader_ref in self._readers:reader_ref=uuid.uuid4().hex
                    entry['ref']=reader_ref;self._readers[reader_ref]=entry
                self._check_owner(entry,principal)
                FileSourceService._check_request(cancel_event,deadline)
                timer=threading.Timer(120,self._expire_reader,args=(reader_ref,));timer.daemon=True
                entry['timer']=timer;timer.start()
                return {**reply,'reader_ref':reader_ref}
            except BaseException:
                self._close_entry(entry)
                raise

    def close(self):
        with self._reader_lock:
            self._closed=True
            errors=[]
            for entry in list(self._readers.values()):
                try:self._close_entry(entry)
                except BaseException as error:errors.append(error)
            try:self.legacy.close()
            except BaseException as error:errors.append(error)
            if errors:raise errors[0]


def create(options):
    from ..store import DB_PATH,FILES_DIR
    database=Path(options.get('db_path') or DB_PATH)
    root=options.get('files_root') or (FILES_DIR if database.resolve()==Path(DB_PATH).resolve() else database.parent/'files')
    services=options.get('services')
    directory=services['directory'] if services is not None else options.get('directory')
    return {'file_sources':SourceProtocol(HostedFileSourceService(),FileSourceService(database,root,directory=directory))}
