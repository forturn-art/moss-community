"""Request-scoped local-file grants issued only by a trusted host.

This is an application authorization boundary, not an OS sandbox for hostile code.
Callers must first authorize their resource and own all writable directories.
"""
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from pathlib import Path
import os
import math
import base64
import hashlib
import time
import stat
import shutil
import tempfile
import threading

from .host import require_principal
from .source_guard import enforce_write


class _OutputOwner:
    """Host-owned exact staging roots; never discover cleanup targets by glob."""
    def __init__(self):
        self.lock = threading.Lock()
        self.closed = False
        self.stages = []
        self.written = {}
        self.sealed = set()

    def create(self, destination):
        with self.lock:
            if self.closed:
                raise PermissionError('file_access_denied')
            if len(self.stages) >= 256:
                raise ValueError('file_stage_limit')
            target = Path(destination)
            if target.exists() or target.is_symlink():
                raise FileExistsError('output_already_exists')
            target.parent.mkdir(parents=True, exist_ok=True)
            root = Path(tempfile.mkdtemp(prefix='.dsh-file-', dir=target.parent))
            st = root.lstat()
            self.stages.append((root, st.st_dev, st.st_ino, target.suffix))
            return {'stage_root': str(root)}

    def close(self):
        with self.lock:
            self.closed = True
            stages, self.stages = self.stages, []
        errors = []
        for root, device, inode, _suffix in stages:
            try:
                st = root.lstat()
                if root.is_symlink() or (st.st_dev, st.st_ino) != (device, inode):
                    raise OSError('file_stage_identity_changed')
                shutil.rmtree(root)
            except FileNotFoundError:
                pass
            except OSError:
                errors.append(root)
        if errors:
            raise OSError('file_stage_cleanup_failed')


@dataclass(frozen=True)
class FileGrant:
    tenant: str
    account: str
    reads: frozenset[str]
    writes: frozenset[str]
    directories: frozenset[str]
    outputs: _OutputOwner = field(default_factory=_OutputOwner, compare=False)
    parents: tuple = field(default=(), compare=False)
    output_budget: object = field(default=None, compare=False)


_GRANTS = ContextVar('dsh_file_grants', default=())


def absolute_path(value):
    if not isinstance(value, (str, Path)) or not str(value) or '\x00' in str(value):
        raise ValueError('invalid_file_path')
    path = Path(value)
    if not path.is_absolute():
        raise ValueError('absolute_file_path_required')
    return str(path.resolve())


@contextmanager
def scoped_file_access(principal, *, read_files=(), write_files=(), write_directories=(), output_budget=None):
    """Trusted host only; never populate these lists from an unverified request."""
    require_principal(principal)
    # Hard platform baseline: a product-side caller may never write or delete program source,
    # even when the platform would otherwise grant a broad directory. Development tools do not
    # route through this chain, so their developer-authorized edits are unaffected.
    writes = frozenset(map(absolute_path, write_files))
    directories = frozenset(map(absolute_path, write_directories))
    enforce_write((*writes, *directories))
    grant = FileGrant(principal.tenant_id, principal.account_id,
                      frozenset(map(absolute_path, read_files)),
                      writes,
                      directories, output_budget=output_budget)
    token = _GRANTS.set((*_GRANTS.get(), grant))
    try:
        yield
    finally:
        _GRANTS.reset(token)
        grant.outputs.close()


def _grant_live(grant):
    return not grant.outputs.closed and all(_grant_live(parent) for parent in grant.parents)


@contextmanager
def restricted_file_access(principal, *, read_files=()):
    """Narrow existing trusted reads; preserve request context and parent lifetime.

    Grants no new authority, writes or directories. Copied child contexts cannot
    use this scope after either the child scope or its parent grants have ended.
    """
    require_principal(principal)
    reads = frozenset(map(absolute_path, read_files))
    parents = tuple(g for g in _GRANTS.get()
                    if (g.tenant, g.account) == (principal.tenant_id, principal.account_id))
    FileAccess().authorize({'reads': list(reads), 'writes': [], 'directories': []}, principal)
    if reads and (not parents or not all(_grant_live(g) for g in parents)):
        raise PermissionError('file_access_denied')
    grant = FileGrant(principal.tenant_id, principal.account_id, reads,
                      frozenset(), frozenset(), parents=parents)
    token = _GRANTS.set((grant,))
    try:
        yield
    finally:
        _GRANTS.reset(token)
        grant.outputs.close()


class FileAccess:
    """Validate grants and own authorized staging until the host scope ends."""
    supports_cancellation=True
    def read_chunk(self,payload,principal,*,cancel_event=None,deadline=None):
        """Read a finite range under the current exact host grant, without links."""
        if (type(payload) is not dict or set(payload)!={'action','path','offset','max_bytes'}
                or payload['action']!='read' or type(payload['path']) is not str or not payload['path']
                or type(payload['offset']) is not int
                or payload['offset']<0 or type(payload['max_bytes']) is not int
                or not 1<=payload['max_bytes']<=262144):
            raise ValueError('invalid_file_access_request')
        original=Path(payload['path'])
        if not original.is_absolute() or '..' in original.parts:
            raise ValueError('canonical_absolute_path_required')
        def authorize():
            return self.authorize({'reads':[str(original)],'writes':[],'directories':[]},principal,
                cancel_event=cancel_event,deadline=deadline)
        authorized=authorize()['reads'][0]
        # Resolving a symlink must not turn it into a newly authorized read.
        if str(original)!=authorized:raise PermissionError('file_access_denied')
        if not all(hasattr(os,flag) for flag in ('O_DIRECTORY','O_NOFOLLOW','O_NONBLOCK')):
            raise OSError('secure_file_read_unavailable')
        directory=os.open(original.anchor,os.O_RDONLY|os.O_DIRECTORY)
        try:
            for component in original.parts[1:-1]:
                next_directory=os.open(component,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW,dir_fd=directory)
                os.close(directory);directory=next_directory
            descriptor=os.open(original.name,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK,dir_fd=directory)
            with os.fdopen(descriptor,'rb') as stream:
                before=os.fstat(stream.fileno())
                if not stat.S_ISREG(before.st_mode):raise OSError('regular_file_required')
                stream.seek(payload['offset']);content=stream.read(payload['max_bytes'])
                after=os.fstat(stream.fileno())
                if (before.st_ino,before.st_size,before.st_mtime_ns)!=(after.st_ino,after.st_size,after.st_mtime_ns):
                    raise ValueError('file_source_changed')
                authorize()
                return {'content_base64':base64.b64encode(content).decode(),'size':after.st_size,
                    'eof':payload['offset']+len(content)>=after.st_size}
        finally:os.close(directory)

    def authorize(self, payload, principal, *, cancel_event=None, deadline=None):
        require_principal(principal)
        if cancel_event is not None and not callable(getattr(cancel_event,'is_set',None)):raise ValueError('invalid_cancel_event')
        if deadline is not None and (type(deadline) not in (int,float) or not math.isfinite(deadline)):raise ValueError('invalid_file_access_deadline')
        def check():
            if cancel_event is not None and cancel_event.is_set():raise ValueError('request_cancelled')
            if deadline is not None and time.monotonic()>=deadline:raise ValueError('request_timeout')
        check()
        if not isinstance(payload, dict) or set(payload) != {'reads', 'writes', 'directories'}:
            raise ValueError('invalid_file_access_request')
        requested = {}
        for mode, values in payload.items():
            check()
            if not isinstance(values, list) or len(values) > 256:
                raise ValueError('invalid_file_access_request')
            requested[mode]=[]
            for value in values:
                check()
                requested[mode].append(absolute_path(value))
                check()
        grants=[]
        for grant in _GRANTS.get():
            check()
            if _grant_live(grant) and not grant.outputs.closed and (grant.tenant,grant.account)==(principal.tenant_id,principal.account_id):grants.append(grant)
            check()
        for mode, values in requested.items():
            check()
            if mode in ('writes', 'directories'):
                enforce_write(values)
            for value in values:
                check()
                exact = any(value in getattr(g, mode) for g in grants)
                inside = mode in ('writes', 'directories') and any(
                    Path(value).is_relative_to(directory) for g in grants for directory in g.directories)
                if not (exact or inside):
                    raise PermissionError('file_access_denied')
                check()
        check()
        return requested

    def stage(self, payload, principal):
        require_principal(principal)
        if not isinstance(payload, dict) or set(payload) != {'action', 'path'} or payload['action'] != 'stage':
            raise ValueError('invalid_file_access_request')
        destination = absolute_path(payload['path'])
        enforce_write((destination,))
        self.authorize({'reads': [], 'writes': [destination], 'directories': []}, principal)
        for grant in reversed(_GRANTS.get()):
            if (grant.tenant, grant.account) != (principal.tenant_id, principal.account_id):
                continue
            if destination in grant.writes or any(Path(destination).is_relative_to(d) for d in grant.directories):
                before_stage=getattr(grant.output_budget,'before_stage',None)
                if callable(before_stage):before_stage(destination,principal)
                return grant.outputs.create(destination)
        raise PermissionError('file_access_denied')


    def write_chunk(self,payload,principal,*,cancel_event=None,deadline=None):
        """Append only to this live grant's newly allocated Office stage.

        The budget is an opaque root-owned callback, never a JSON field. Reserve
        growth before opening/writing the target; only fixed bounded chunks cross
        the worker pipe. Existing files and committed hardlinks are immutable.
        """
        require_principal(principal)
        def check():
            if cancel_event is not None and cancel_event.is_set():raise ValueError('request_cancelled')
            if deadline is not None and time.monotonic()>=deadline:raise ValueError('request_timeout')
        check()
        if (type(payload) is not dict or set(payload)!={'action','path','offset','content_base64'}
                or payload['action']!='write_chunk' or type(payload['offset']) is not int or payload['offset']<0
                or not isinstance(payload['content_base64'],str) or len(payload['content_base64'])>349528):
            raise ValueError('invalid_file_output_chunk')
        try:data=base64.b64decode(payload['content_base64'],validate=True)
        except (ValueError,TypeError):raise ValueError('invalid_file_output_chunk') from None
        if not data or len(data)>256*1024:raise ValueError('invalid_file_output_chunk')
        path=Path(absolute_path(payload['path']));enforce_write((str(path),))
        for grant in reversed(_GRANTS.get()):
            if ((grant.tenant,grant.account)!=(principal.tenant_id,principal.account_id)
                    or not _grant_live(grant)):continue
            owner=grant.outputs
            with owner.lock:
                if owner.closed:continue
                if str(path) in owner.sealed:raise PermissionError('file_stage_sealed')
                stage=next((item for item in owner.stages if path.parent==item[0]
                    and path.name=='output'+item[3]),None)
                if stage is None:continue
                root,device,inode,_=stage
                current=root.lstat()
                if root.is_symlink() or (current.st_dev,current.st_ino)!=(device,inode):
                    raise PermissionError('file_stage_identity_changed')
                if not callable(getattr(grant.output_budget,'before_write',None)):
                    raise PermissionError('file_output_budget_required')
                previous=owner.written.get(str(path));offset=payload['offset']
                if offset!=(previous[2] if previous else 0):raise ValueError('file_output_offset_conflict')
                check()
                grant.output_budget.before_write(path,offset+len(data),principal,cancel_event=cancel_event,deadline=deadline)
                check()
                flags=os.O_WRONLY|getattr(os,'O_NOFOLLOW',0)
                if previous is None:flags|=os.O_CREAT|os.O_EXCL
                fd=os.open(path,flags,0o600)
                try:
                    st=os.fstat(fd)
                    if (not stat.S_ISREG(st.st_mode) or st.st_nlink!=1 or st.st_size!=offset
                            or previous is not None and (st.st_dev,st.st_ino)!=previous[:2]):
                        raise PermissionError('file_stage_identity_changed')
                    os.lseek(fd,offset,os.SEEK_SET)
                    remaining=memoryview(data)
                    while remaining:
                        check()
                        count=os.write(fd,remaining)
                        if count<=0:raise OSError('file_output_write_failed')
                        remaining=remaining[count:]
                    os.fsync(fd)
                    owner.written[str(path)]=(st.st_dev,st.st_ino,offset+len(data))
                finally:os.close(fd)
                return {'next_offset':offset+len(data)}
        raise PermissionError('file_access_denied')


    @contextmanager
    def seal_owned_stage(self,path,principal,*,expected_size,expected_sha256,cancel_event=None,deadline=None):
        """Seal only a live grant's own complete stage; yield its verified open inode."""
        require_principal(principal)
        if (type(expected_size) is not int or expected_size<0 or not isinstance(expected_sha256,str)
                or len(expected_sha256)!=64 or any(c not in '0123456789abcdef' for c in expected_sha256)):
            raise ValueError('invalid_file_output_seal')
        path=Path(path)
        if not path.is_absolute():raise PermissionError('file_access_denied')
        def check(grant):
            if not _grant_live(grant):raise PermissionError('file_access_denied')
            if cancel_event is not None and cancel_event.is_set():raise ValueError('request_cancelled')
            if deadline is not None and time.monotonic()>=deadline:raise ValueError('request_timeout')
        for grant in reversed(_GRANTS.get()):
            if (grant.tenant,grant.account)!=(principal.tenant_id,principal.account_id):continue
            owner=grant.outputs
            with owner.lock:
                check(grant)
                stage=next((item for item in owner.stages if path.parent==item[0] and path.name=='output'+item[3]),None)
                if stage is None:continue
                previous=owner.written.get(str(path))
                if previous is None or str(path) in owner.sealed:raise PermissionError('file_stage_sealed')
                root,device,inode,_=stage
                current=root.lstat()
                if not stat.S_ISDIR(current.st_mode) or (current.st_dev,current.st_ino)!=(device,inode):raise PermissionError('file_stage_identity_changed')
                directory=os.open(root,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
                try:
                    if (os.fstat(directory).st_dev,os.fstat(directory).st_ino)!=(device,inode):raise PermissionError('file_stage_identity_changed')
                    fd=os.open(path.name,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK,dir_fd=directory)
                    with os.fdopen(fd,'rb') as stream:
                        st=os.fstat(stream.fileno())
                        if (not stat.S_ISREG(st.st_mode) or st.st_nlink!=1 or (st.st_dev,st.st_ino,st.st_size)!=previous or st.st_size!=expected_size):raise PermissionError('file_stage_identity_changed')
                        digest=hashlib.sha256()
                        while True:
                            check(grant)
                            chunk=stream.read(256*1024)
                            if not chunk:break
                            digest.update(chunk)
                        if digest.hexdigest()!=expected_sha256:raise ValueError('file_stage_integrity_failed')
                        check(grant);owner.sealed.add(str(path));stream.seek(0)
                        yield stream
                        return
                finally:os.close(directory)
        raise PermissionError('file_access_denied')



def read_file_bytes(path, *, max_bytes=None):
    """Read an already-authorized canonical file without following symlinks.

    This local utility does not issue a grant. The host-facing caller must first
    authorize the current identity and use the exact returned canonical path.
    Directory descriptors anchor every component against replacement; opening a
    FIFO cannot block, and only a regular file is read. No unsafe OS fallback.
    """
    path = Path(path)
    if not path.is_absolute() or '..' in path.parts:
        raise ValueError('canonical_absolute_path_required')
    if max_bytes is not None and (type(max_bytes) is not int or max_bytes < 1):
        raise ValueError('invalid_file_size_limit')
    if not all(hasattr(os, flag) for flag in ('O_DIRECTORY', 'O_NOFOLLOW', 'O_NONBLOCK')):
        raise OSError('secure_file_read_unavailable')
    directory = os.open(path.anchor, os.O_RDONLY | os.O_DIRECTORY)
    try:
        for component in path.parts[1:-1]:
            next_directory = os.open(component, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=directory)
            os.close(directory)
            directory = next_directory
        descriptor = os.open(path.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
        with os.fdopen(descriptor, 'rb') as stream:
            if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                raise OSError('regular_file_required')
            content = stream.read() if max_bytes is None else stream.read(max_bytes + 1)
            if max_bytes is not None and len(content) > max_bytes:
                raise ValueError('file_size_limit')
            return content
    finally:
        os.close(directory)

# One parent invocation's pre-authorized source copies, never a global registry.
_SELECTED_READS = ContextVar('selected_source_reads', default=None)
_SELECTED_PEER = ContextVar('selected_source_peer', default=None)


class _SelectedReads:
    def __init__(self, principal, paths, consumer, cleanup):
        from contextvars import copy_context
        self.principal = principal
        self.paths = paths
        self.consumer = consumer
        self.cleanup = cleanup
        self.cleanup_context = copy_context()
        self.lock = threading.RLock()
        self.closed = False
        self.leases = 0
        self.cleaned = False
        self.error = None

    def acquire(self):
        with self.lock:
            if self.closed:
                raise PermissionError('selected_sources_closed')
            if self.leases >= 256:
                raise ValueError('selected_sources_capacity')
            self.leases += 1

    def finish(self):
        callback = None
        with self.lock:
            if self.closed and not self.leases and not self.cleaned:
                self.cleaned = True
                callback = self.cleanup
        if callback is not None:
            try:
                self.cleanup_context.run(callback)
            except BaseException as exc:
                self.error = exc
                raise

    def release(self):
        with self.lock:
            self.leases -= 1
        self.finish()


@contextmanager
def selected_file_reads(principal, snapshots, *, consumer, cleanup):
    """Trusted host binds already-verified copies; no paths are exposed to callers."""
    from .governance_usage import active_plugin
    require_principal(principal)
    if active_plugin.get() is not None:
        raise PermissionError('platform_snapshot_consumer_required')
    if (not isinstance(consumer, str) or not consumer or not callable(cleanup)
            or not isinstance(snapshots, dict)):
        raise ValueError('invalid_selected_sources')
    paths = {}
    import re
    for fid, path in snapshots.items():
        if not isinstance(fid, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,100}', fid):
            raise ValueError('invalid_source_ref')
        value = Path(absolute_path(path))
        if value.is_symlink() or not value.is_file():
            raise ValueError('invalid_selected_source')
        paths[fid] = str(value)
    state = _SelectedReads(principal, paths, consumer, cleanup)
    token = _SELECTED_READS.set(state)
    try:
        yield
    finally:
        _SELECTED_READS.reset(token)
        with state.lock:
            state.closed = True
            pending = bool(state.leases)
        state.finish()
        if pending:
            raise RuntimeError('peer_cleanup_pending')


@contextmanager
def selected_peer_reads(principal, payload, source_reads):
    """Resolve only fixed path<-library_file bindings after actual peer selection."""
    from .governance_usage import active_plugin
    state = _SELECTED_READS.get()
    inherited = _SELECTED_PEER.get()
    if source_reads is None:
        if inherited is None:
            yield payload
            return
        state = inherited
        paths = None
    else:
        if (not isinstance(source_reads, dict) or set(source_reads) != {'path'}
                or not isinstance(payload, dict) or 'path' in payload):
            raise ValueError('invalid_source_reads')
        ref = source_reads['path']
        if (not isinstance(ref, dict) or set(ref) != {'kind', 'fid'}
                or ref['kind'] != 'library_file' or not isinstance(ref['fid'], str)):
            raise ValueError('invalid_source_ref')
        if (state is None or active_plugin.get() != state.consumer
                or principal != state.principal or ref['fid'] not in state.paths):
            raise PermissionError('selected_source_denied')
        paths = [state.paths[ref['fid']]]
    if principal != state.principal:
        raise PermissionError('selected_source_denied')
    state.acquire()
    token = _SELECTED_PEER.set(state)
    try:
        if paths is None:
            yield payload
        else:
            with scoped_file_access(principal, read_files=paths):
                with restricted_file_access(principal, read_files=paths):
                    yield {**payload, 'path': paths[0]}
    finally:
        _SELECTED_PEER.reset(token)
        state.release()


@contextmanager
def selected_source_work():
    """Hold the existing source lease for actual provider work, never a waiter."""
    state = _SELECTED_PEER.get()
    if state is None:
        yield
        return
    state.acquire()
    try:
        yield
    finally:
        state.release()
