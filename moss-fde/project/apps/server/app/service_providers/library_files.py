"""Protocol-only full-file access and disposable binary parsing snapshots."""
import base64
from contextlib import contextmanager
import hashlib
import math
import os
from pathlib import Path
import re
import tempfile
import time

from dsh_plugin_runtime.host import require_principal
from ._resource_library_bridge import _host, _result

MAX_CHUNK_BYTES = 1024 * 1024
_SHA256 = re.compile(r'[0-9a-f]{64}\Z')


class HostedFileAccessService:
    supports_cancellation = True

    def __init__(self, host_for=None):
        self._host_for = host_for or _host

    @staticmethod
    def _check(cancel_event, deadline):
        if deadline is not None and (isinstance(deadline,bool) or not isinstance(deadline,(int,float)) or not math.isfinite(deadline)):
            raise ValueError('invalid_deadline')
        if cancel_event is not None and cancel_event.is_set():raise ValueError('request_cancelled')
        if deadline is not None and time.monotonic()>=deadline:raise ValueError('request_timeout')

    def invoke(self,payload,principal,*,cancel_event=None,deadline=None):
        principal=require_principal(principal)
        self._check(cancel_event,deadline)
        if (not isinstance(payload,dict) or payload.get('action') not in ('describe','read')
                or set(payload)-{'action','file_ref','expected_version','expected_sha256','offset','max_bytes'}):
            raise ValueError('invalid_file_access_request')
        # Explicit old platform index selection precedes the new provider call;
        # no permission, cancellation or new-provider failure can trigger fallback.
        host=self._host_for()
        source=host.services.get('file_sources')
        legacy=getattr(source,'legacy',None)
        if legacy is not None and legacy.owns_reference(payload.get('file_ref')):
            return legacy.read_file(payload,principal,cancel_event=cancel_event,deadline=deadline)
        envelope={'action':'file','request':payload}
        if deadline is not None:envelope['deadline']=deadline
        value=_result(host.call('resource-library','query',envelope,principal,cancel_event=cancel_event))
        self._check(cancel_event,deadline)
        return value

    @staticmethod
    def _identity(info,file_ref):
        if (not isinstance(info,dict) or info.get('file_ref')!=file_ref
                or type(info.get('version')) is not int or info['version']<1
                or type(info.get('total_bytes')) is not int or info['total_bytes']<0
                or not isinstance(info.get('sha256'),str) or not _SHA256.fullmatch(info['sha256'])):
            raise ValueError('invalid_file_access_response')
        name=info.get('name')
        if (not isinstance(name,str) or not name or len(name)>240 or name in ('.','..')
                or '/' in name or '\\' in name or '\x00' in name):
            raise ValueError('invalid_file_access_response')
        return tuple(info[key] for key in ('file_ref','version','sha256','total_bytes','name'))

    @contextmanager
    def snapshot(self,file_ref,principal,*,temp_dir=None,cancel_event=None,deadline=None):
        """Yield metadata plus a local Path; bytes exist only inside this context.

        temp_dir is a trusted caller's task temporary root, never an RPC field.
        """
        info=self.invoke({'action':'describe','file_ref':file_ref},principal,cancel_event=cancel_event,deadline=deadline)
        identity=self._identity(info,file_ref)
        from ..file_snapshot_budget import snapshot_budget
        holder=[None]
        def deleted():
            path=holder[0]
            return path is None or not path.exists() and not path.is_symlink()
        with snapshot_budget(principal,info['total_bytes'],deleted,cancel_event=cancel_event,deadline=deadline) as charge:
            with tempfile.TemporaryDirectory(prefix='library-file-',dir=temp_dir) as directory:
                holder[0]=Path(directory)
                charge.register_directory(holder[0])
                path=Path(directory)/info['name']
                digest=hashlib.sha256();offset=0;size=info['total_bytes']
                with path.open('xb') as stream:
                    while offset<size:
                        self._check(cancel_event,deadline)
                        maximum=min(MAX_CHUNK_BYTES,size-offset)
                        chunk=self.invoke({'action':'read','file_ref':file_ref,'expected_version':info['version'],
                            'expected_sha256':info['sha256'],'offset':offset,'max_bytes':maximum},principal,
                            cancel_event=cancel_event,deadline=deadline)
                        if self._identity(chunk,file_ref)!=identity:raise ValueError('file_changed')
                        try:data=base64.b64decode(chunk['content_base64'],validate=True)
                        except (ValueError,TypeError,KeyError):raise ValueError('invalid_file_access_response') from None
                        end=offset+len(data)
                        if (not data or len(data)>maximum or type(chunk.get('offset')) is not int
                                or chunk['offset']!=offset or type(chunk.get('next_offset')) is not int
                                or chunk['next_offset']!=end or type(chunk.get('eof')) is not bool
                                or chunk['eof']!=(end==size)):
                            raise ValueError('invalid_file_access_response')
                        stream.write(data);digest.update(data);offset=end
                    stream.flush();os.fsync(stream.fileno())
                if digest.hexdigest()!=info['sha256']:raise ValueError('file_changed')
                fresh=self.invoke({'action':'describe','file_ref':file_ref},principal,cancel_event=cancel_event,deadline=deadline)
                if self._identity(fresh,file_ref)!=identity:raise ValueError('file_changed')
                self._check(cancel_event,deadline)
                yield {**info,'path':path}


@contextmanager
def selected_file_snapshots(file_ids, principal, *, consumer, cancel_event=None, deadline=None):
    """Trusted pre-invocation selection; never called from a plugin callback.

    Caller must retain its original business grant check. Only opaque metadata
    is yielded; exact paths stay in the parent invocation's peer-read scope.
    """
    from contextlib import ExitStack
    from dsh_plugin_runtime.file_access import selected_file_reads
    from dsh_plugin_runtime.governance_usage import active_plugin
    from ..attachments import OwnedAttachmentReader
    require_principal(principal)
    if active_plugin.get() is not None:
        raise PermissionError('platform_snapshot_consumer_required')
    if (not isinstance(file_ids, list)
            or not all(isinstance(fid,str) and re.fullmatch(r'[A-Za-z0-9_-]{1,100}',fid) for fid in file_ids)):
        raise ValueError('invalid_source_ref')
    stack=ExitStack();transferred=False
    reader=OwnedAttachmentReader(principal,cancel_event=cancel_event,deadline=deadline)
    try:
        paths={};metadata=[]
        for fid in dict.fromkeys(file_ids):
            rec=reader.get(fid)
            if rec is None:raise ValueError('file_not_found')
            snapshot=stack.enter_context(reader.service.snapshot(fid,principal,
                cancel_event=cancel_event,deadline=deadline))
            if reader.service._identity(snapshot,fid)!=reader.service._identity(rec,fid):
                raise ValueError('file_changed')
            paths[fid]=snapshot['path']
            metadata.append({key:value for key,value in snapshot.items() if key!='path'})
        # ExitStack runs this before removing copies, including exceptional exit.
        stack.callback(reader.verify_all)
        with selected_file_reads(principal,paths,consumer=consumer,cleanup=stack.close):
            transferred=True
            yield metadata
    finally:
        if not transferred:stack.close()
