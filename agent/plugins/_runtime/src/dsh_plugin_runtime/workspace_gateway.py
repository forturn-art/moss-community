"""Generic same-origin workspace gateway; normal sessions and private host jars.

Deployment bindings are operator input, never plugin/browser supplied addresses.
Only this module owns upstream authentication; exceptions never include URLs.
"""
from __future__ import annotations

import asyncio
import base64
from contextlib import asynccontextmanager, suppress, ExitStack
from contextvars import ContextVar, copy_context
from dataclasses import dataclass, field
from http.cookiejar import CookieJar
from http.cookies import SimpleCookie
import hashlib
import hmac
import http.client
import inspect
import json
import logging
import math
import os
from pathlib import Path
import re
import secrets
import socket
import stat
import threading
import time
from urllib.parse import unquote, urlsplit, urlunsplit
from urllib.request import Request
from .workspace_client_actions import WorkspaceClientActions, ClientActionRejected


# Bounded failure-only diagnostics. Neither context contains identity or inputs.
_post_diagnostic = ContextVar('workspace_post_diagnostic', default=None)
_actor_diagnostic = ContextVar('workspace_actor_diagnostic', default=None)
_diagnostic_quota = 16
_diagnostic_lock = threading.Lock()
_diagnostic_outputs = set()


def _diagnostic_emit(value):
    # Snapshots contain no live objects. The existing executor handles bounded
    # diagnostic I/O; a blocked output pipe must not stall revocation callbacks.
    def write():
        with suppress(Exception):
            logging.getLogger(__name__).warning('workspace_admission %s', json.dumps(value, separators=(',', ':')))
    with suppress(Exception):
        future = asyncio.get_running_loop().run_in_executor(None, write)
        _diagnostic_outputs.add(future)
        def done(result):
            _diagnostic_outputs.discard(result)
            if not result.cancelled(): result.exception()
        future.add_done_callback(done)


class _PostDiagnostic:
    def __init__(self):
        self.proxy_request = False
        self.start = time.monotonic()
        self.trace_id = secrets.token_hex(6)
        self.lock = threading.Lock()
        self.marks = {}
        self.actors = []
        self.actors_truncated = False
        self.pending = 0
        self.status = None
        self.reported = False
        self.late_reported = False

    def mark(self, name, actor=None, *, observed_at=None):
        with suppress(Exception), self.lock:
            now = time.monotonic()
            sampled = now if observed_at is None else observed_at
            if (type(sampled) not in (int, float) or not math.isfinite(sampled)
                    or not self.start <= sampled <= now):
                return
            if actor is not None and not any(item is actor for item in self.actors):
                return
            target = self.marks if actor is None else actor['marks']
            if len(target) < 64:
                target[name] = round((sampled - self.start) * 1000, 3)

    def begin(self, phase):
        with self.lock:
            if len(self.actors) >= 8:
                self.actors_truncated = True
                return None
            actor = {'phase': phase, 'outcome': 'pending', 'marks': {}}
            self.actors.append(actor)
            return actor

    def outcome(self, actor, value):
        if actor is not None:
            with self.lock: actor['outcome'] = value

    def snapshot(self, event):
        with self.lock:
            return {'event': event, 'event_sequence': 1 if event == 'failed' else 2,
                    'trace_id': self.trace_id, 'status': self.status,
                    'actors_truncated': self.actors_truncated,
                    'marks': dict(self.marks),
                    'actors': [dict(a, marks=dict(a['marks'])) for a in self.actors]}

    def fail(self, status):
        global _diagnostic_quota
        with suppress(Exception):
            self.status = status
            with _diagnostic_lock:
                remaining = _diagnostic_quota
                if remaining >= 0: _diagnostic_quota -= 1
            if remaining > 0:
                self.reported = True
                _diagnostic_emit(self.snapshot('failed'))
            elif remaining == 0:
                _diagnostic_emit({'event': 'truncated'})

    def complete(self):
        with suppress(Exception):
            self.pending -= 1
            if self.reported and not self.pending and not self.late_reported:
                self.late_reported = True
                _diagnostic_emit(self.snapshot('late_complete'))


def _diagnostic_mark(name, *, observed_at=None):
    diagnostic = _actor_diagnostic.get()
    if diagnostic is not None:
        diagnostic[0].mark(name, diagnostic[1], observed_at=observed_at)


class Rejected(ValueError):
    def __init__(self, status=502):
        self.status = status
        super().__init__('workspace_request_refused')


def private_path(value, *, directory=False, unix=False):
    path = Path(value)
    if (not path.is_absolute() or '..' in path.parts or str(value) != str(path.resolve())
            or any(p.is_symlink() for p in (path, *path.parents))):
        raise ValueError('workspace_private_path_required')
    info = path.stat()
    valid = stat.S_ISDIR(info.st_mode) if directory else stat.S_ISSOCK(info.st_mode) if unix else stat.S_ISREG(info.st_mode)
    if not valid or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise ValueError('workspace_private_path_required')
    return path


def origin(value, *, loopback=False):
    parsed = urlsplit(value)
    if (parsed.scheme not in ('http', 'https') or not parsed.hostname or parsed.username or parsed.password
            or parsed.path not in ('', '/') or parsed.query or parsed.fragment
            or loopback and (parsed.scheme != 'http' or parsed.hostname not in ('127.0.0.1', '::1') or not parsed.port)):
        raise ValueError('workspace_origin_invalid')
    return value.rstrip('/')


@dataclass(frozen=True)
class Binding:
    plugin_id: str
    tenant_id: str
    account_id: str
    instance_id: str
    profile: str
    socket_path: str
    key_file: str
    upstream: str

    def validate(self):
        if not all(isinstance(x, str) and x for x in (self.plugin_id, self.tenant_id, self.account_id, self.instance_id)):
            raise ValueError('workspace_binding_invalid')
        if not re.fullmatch(r'[A-Za-z0-9_-]{1,80}', self.instance_id) or not re.fullmatch(r'[a-zA-Z0-9_-]+', self.plugin_id):
            raise ValueError('workspace_binding_invalid')
        private_path(self.profile, directory=True)
        sock = private_path(self.socket_path, unix=True)
        key = private_path(self.key_file)
        if sock.parent != key.parent or key == sock or len(os.fsencode(sock)) > 100:
            raise ValueError('workspace_control_path_invalid')
        private_path(sock.parent, directory=True)
        origin(self.upstream, loopback=True)
        if not 32 <= key.stat().st_size <= 128:
            raise ValueError('workspace_key_invalid')
        return self


def load_bindings(path):
    value = json.loads(private_path(path).read_text())
    if not isinstance(value, list): raise ValueError('workspace_bindings_invalid')
    return exclusive_bindings([Binding(**row) for row in value])


def exclusive_bindings(bindings):
    bindings = [binding.validate() for binding in bindings]
    def file_identity(value):
        info = Path(value).stat()
        return info.st_dev, info.st_ino
    if (len({(x.plugin_id, x.tenant_id, x.account_id) for x in bindings}) != len(bindings)
            or len({file_identity(x.profile) for x in bindings}) != len(bindings)
            or len({file_identity(x.socket_path) for x in bindings}) != len(bindings)):
        raise ValueError('workspace_binding_not_exclusive')
    # The isolated host has one owner per plugin instance. Background controls
    # carry no Node identity selector, so an ambiguous deployment must fail at
    # composition rather than silently selecting the first account.
    owners = {}
    for binding in bindings:
        key = (binding.plugin_id,binding.instance_id)
        owner = (binding.tenant_id,binding.account_id)
        if key in owners and owners[key] != owner:
            raise ValueError('workspace_instance_identity_ambiguous')
        owners[key] = owner
    return bindings


async def resolved(value):
    return await value if inspect.isawaitable(value) else value


@dataclass(eq=False)
class Mount:
    binding: Binding
    token: str = field(repr=False)
    cookie: str = field(repr=False)
    expires: float
    verified_at: float = field(default_factory=time.monotonic)
    revoked: bool = False
    revoked_event: asyncio.Event = field(default_factory=asyncio.Event, repr=False)
    capability: str = field(default_factory=lambda: secrets.token_hex(32), repr=False)
    active: int = 0
    watcher: asyncio.Task | None = field(default=None, repr=False)
    entry_origin: str | None = field(default=None, repr=False)
    web_turns: dict = field(default_factory=dict, repr=False)
    retired_model_turns: dict[str, float] = field(default_factory=dict, repr=False)


@dataclass
class _PrivateMemoryRead:
    mount: Mount
    target: str
    request: str
    text: str = field(repr=False)
    expires: float
    used: bool = False
    prepared: str | None = None
    cancel: threading.Event = field(default_factory=threading.Event, repr=False)


class _Cookies:
    def __init__(self): self.jar = CookieJar()
    def header(self, url):
        request = Request(url); self.jar.add_cookie_header(request)
        return request.get_header('Cookie', '')
    def update(self, response, url):
        class Reply:
            def info(self): return response.headers
        self.jar.extract_cookies(Reply(), Request(url))


# Explicit finite server policy for generic workspace API requests only.
# Bootstrap and other transports retain their existing short socket timeout.
WORKSPACE_API_TIMEOUT = 45.0


class _UnixHTTP(http.client.HTTPConnection):
    def __init__(self, path, *, timeout=0.8):
        super().__init__('localhost', timeout=timeout); self.path = path
    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(self.timeout); self.sock.connect(self.path)
        if hasattr(self.sock, 'getpeereid'):
            uid, _ = self.sock.getpeereid()
            if uid != os.getuid(): self.close(); raise Rejected()
        elif __import__('sys').platform == 'darwin':
            # macOS Python doesn't expose getpeereid; use the OS API directly.
            import ctypes
            uid, gid = ctypes.c_uint(), ctypes.c_uint()
            getpeereid = ctypes.CDLL(None, use_errno=True).getpeereid
            getpeereid.argtypes = [ctypes.c_int, ctypes.POINTER(ctypes.c_uint), ctypes.POINTER(ctypes.c_uint)]
            getpeereid.restype = ctypes.c_int
            if getpeereid(self.sock.fileno(), ctypes.byref(uid), ctypes.byref(gid)) != 0 or uid.value != os.getuid():
                self.close(); raise Rejected()
        elif hasattr(socket, 'SO_PEERCRED'):
            import struct
            _, uid, _ = struct.unpack('3i', self.sock.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
            if uid != os.getuid(): self.close(); raise Rejected()
        else:
            self.close(); raise Rejected()


def abort(connection):
    if connection.sock:
        with suppress(OSError): connection.sock.shutdown(socket.SHUT_RDWR)
    connection.close()


class _AdmissionQueue:
    """One real worker call at a time; freshness monitors precede asset waiters."""
    def __init__(self):
        self.condition = asyncio.Condition()
        self.waiters = []
        self.busy = False
        self.closed = False
        self.sequence = 0

    async def acquire(self, *, monitor, deadline):
        async with self.condition:
            if self.closed: raise Rejected(503)
            priority = 0 if monitor else 1
            if sum(item[0] == priority for item in self.waiters) >= (256 if monitor else 64):
                raise Rejected(503)
            self.sequence += 1
            ticket = (priority, self.sequence)
            self.waiters.append(ticket)
            try:
                async with asyncio.timeout_at(deadline):
                    await self.condition.wait_for(lambda: self.closed or not self.busy and ticket == min(self.waiters))
                if self.closed: raise Rejected(503)
                self.busy = True
            except TimeoutError:
                raise Rejected(503) from None
            finally:
                self.waiters.remove(ticket)
                self.condition.notify_all()

    async def release(self):
        async with self.condition:
            self.busy = False
            self.condition.notify_all()

    async def close(self):
        async with self.condition:
            self.closed = True
            self.condition.notify_all()


@dataclass(eq=False)
class _BackgroundModelAuthority:
    """Python-only authority, independent of the lifetime of a browser mount."""
    binding: Binding
    capability: str = field(repr=False)
    run: object = field(repr=False)
    expires: float
    verified_at: float = field(default_factory=time.monotonic)
    revoked: bool = False
    revoked_event: asyncio.Event = field(default_factory=asyncio.Event, repr=False)
    active: int = 0
    watcher: asyncio.Task | None = field(default=None, repr=False)


# Two MiB of decoded images expands to 2,796,204 base64 bytes. Keep the
# complete signed JSON envelope bounded at 3 MiB, below the model bridge's
# separate 4 MiB envelope. Text and other fields share the remaining budget.
_MODEL_ENVELOPE_BYTES = 3 * 1024 * 1024
_MODEL_IMAGE_BYTES = 2 * 1024 * 1024
_EXTERNAL_GRANTS = frozenset({'external_grant_create','external_grant_rebind','external_grant_revoke'})
_EXTERNAL_RUNS = frozenset({'external_run_begin','external_run_check','external_run_cancel','external_run_finish'})
_EXTERNAL_MIGRATIONS = frozenset({'external_grant_migrate'})


_WECHAT_HOST = frozenset({'wechat_next', 'wechat_poll', 'wechat_reply', 'wechat_session', 'wechat_admit'})
_WECHAT_PAIR = frozenset({'wechat_list', 'wechat_start', 'wechat_status', 'wechat_cancel', 'wechat_disconnect'})
_IM_HOST = frozenset({'im_next', 'im_poll', 'im_reply', 'im_session', 'im_admit'})
_IM_PAIR = frozenset({'im_list', 'im_start', 'im_disconnect'})
_WORKSPACE_WEB = frozenset({'web_search', 'web_read'})
_WORKSPACE_LIBRARY = frozenset({'library_catalog', 'library_invoke'})


@dataclass(eq=False)
class _WechatModelAuthority:
    binding: Binding
    capability: str = field(repr=False)
    expires: float
    verified_at: float = field(default_factory=time.monotonic)
    revoked: bool = False
    revoked_event: asyncio.Event = field(default_factory=asyncio.Event, repr=False)
    active: int = 0
    watcher: asyncio.Task | None = field(default=None, repr=False)
    kind: str = 'wechat'
    web_turns: dict = field(default_factory=dict, repr=False)
    web_turn_id: str | None = field(default=None, repr=False)


def _wechat_scope(binding):
    return binding.tenant_id, binding.account_id, binding.instance_id


def _model_request_formats(selection):
    capabilities = selection.get('model_capabilities', {}) if isinstance(selection,dict) else {}
    source = capabilities.get('source')
    native = capabilities.get('verified') is True and isinstance(source,str) and source.startswith('dsh-native-v1:')
    return ['openai-chat', 'dsh-native-v1'] if native else ['openai-chat']


def _validate_model_images(body, selection):
    import base64
    # HostModelService uses these normal JSON separators for its internal
    # request. Reserve the remaining MiB of its 4 MiB cap for trusted metadata.
    try: encoded_body=json.dumps(body,ensure_ascii=False,allow_nan=False).encode()
    except (ValueError,TypeError,RecursionError):raise Rejected(400) from None
    if len(encoded_body)>_MODEL_ENVELOPE_BYTES:raise Rejected(413)
    count = total = encoded = references = reference_bytes = 0
    def accept(data, media_type):
        nonlocal count, total, encoded
        if (not isinstance(data,str) or not data or len(data) > ((_MODEL_IMAGE_BYTES + 2)//3)*4
                or media_type not in ('image/png','image/jpeg','image/gif','image/webp')): raise Rejected(400)
        try: decoded = base64.b64decode(data, validate=True)
        except ValueError: raise Rejected(400) from None
        if not decoded or base64.b64encode(decoded).decode() != data: raise Rejected(400)
        magic = {'image/png': decoded.startswith(bytes.fromhex('89504e470d0a1a0a')),
            'image/jpeg': decoded.startswith(b'\xff\xd8\xff'), 'image/gif':decoded[:6] in (b'GIF87a',b'GIF89a'),
            'image/webp':decoded[:4] == b'RIFF' and decoded[8:12] == b'WEBP'}
        if not magic[media_type]: raise Rejected(400)
        count += 1; total += len(decoded); encoded += len(data)
        # Up to eight individually padded canonical base64 strings. The whole
        # signed envelope has its own stricter byte cap above.
        if count > 8 or total > _MODEL_IMAGE_BYTES or encoded > ((_MODEL_IMAGE_BYTES+2)//3)*4 + 4*7:
            raise Rejected(413)
    def visit(value):
        nonlocal references, reference_bytes
        if isinstance(value,list):
            for item in value: visit(item)
        elif isinstance(value,dict):
            if body.get('format') == 'dsh-native-v1' and value.get('type') == 'image':
                reference=value.get('attachment')
                if not isinstance(reference,dict) or type(reference.get('bytes')) is not int or reference['bytes'] <= 0:raise Rejected(400)
                references += 1; reference_bytes += reference['bytes']
                if references > 8 or reference_bytes > _MODEL_IMAGE_BYTES:raise Rejected(413)
            if value.get('type') == 'image_url':
                image=value.get('image_url'); url=image.get('url') if isinstance(image,dict) else None
                match=re.fullmatch(r'data:(image/(?:png|jpeg|gif|webp));base64,([A-Za-z0-9+/]+={0,2})',url) if isinstance(url,str) else None
                if not match: raise Rejected(400)
                accept(match[2],match[1])
            for item in value.values():visit(item)
    visit(body)
    if body.get('format') == 'dsh-native-v1':
        images=body.get('images',[])
        if not isinstance(images,list):raise Rejected(400)
        for image in images:
            if not isinstance(image,dict):raise Rejected(400)
            accept(image.get('data'),image.get('mediaType'))
    if count:
        capabilities=selection.get('model_capabilities',{}) if isinstance(selection,dict) else {}
        limits=selection.get('execution_limits',{}) if isinstance(selection,dict) else {}
        if 'image' not in capabilities.get('input_modalities',[]) or limits.get('allow_images') is not True:raise Rejected(403)


class _WorkspaceComparisonScope:
    """One signed foreground turn with single-use child preparations."""

    def __init__(self, gateway, key, model, requires_images):
        self.gateway = gateway
        self.key = key
        self.mount, self.turn_id = key
        self.model = model
        self.requires_images = requires_images
        self.deadline = min(time.monotonic() + 600, self.mount.expires)
        self.cancelled = threading.Event()
        self.close_event = asyncio.Event()
        self.request_state = {}
        self.job = None
        self.task = asyncio.create_task(self.run())

    def stop(self):
        self.cancelled.set()
        self.close_event.set()

    async def run(self):
        from .model_service import close_model_request_state

        signals = (asyncio.create_task(self.close_event.wait()),
                   asyncio.create_task(self.mount.revoked_event.wait()))
        try:
            await asyncio.wait(signals, timeout=max(0, self.deadline - time.monotonic()),
                               return_when=asyncio.FIRST_COMPLETED)
        finally:
            self.stop()
            for signal in signals:
                signal.cancel()
            await asyncio.gather(*signals, return_exceptions=True)
            job = self.job
            try:
                if job is not None:
                    job.cancelled.set()
                    await asyncio.shield(job.task)
            finally:
                retired = self.mount.retired_model_turns
                # Reject immediate replay after completion, with bounded
                # metadata even if the mount stays open for a long time.
                if len(retired) >= 256:
                    retired.pop(next(iter(retired)))
                retired[self.turn_id] = time.monotonic() + 600
                try:
                    close_model_request_state(self.request_state)
                finally:
                    self.gateway.comparison_scopes.pop(self.key, None)


class _WorkspaceModelTurn:
    """One worker retains the exact public model scope across prepare and stream."""
    def __init__(self,gateway,mount,account,model,comparison=None,archive_receipt=None):
        import queue
        self.gateway,self.mount,self.account,self.model=gateway,mount,account,model
        self.id=secrets.token_hex(24);self.cancelled=threading.Event()
        self.loop=asyncio.get_running_loop();self.ready=self.loop.create_future()
        self.command=queue.Queue(maxsize=1);self.output=asyncio.Queue(maxsize=32)
        self.consumed=False;self.task=None;self.selection=None;self.deadline=min(time.monotonic()+600,mount.expires)
        self.comparison = comparison
        self.archive_receipt = archive_receipt
        if comparison is not None:
            self.deadline = comparison.deadline

    def _deliver(self,chunk):
        import concurrent.futures
        future=asyncio.run_coroutine_threadsafe(self.output.put(chunk),self.loop)
        try:
            while not self.cancelled.is_set() and time.monotonic()<self.deadline:
                try:return future.result(.1)
                except concurrent.futures.TimeoutError:continue
            raise Rejected(401)
        finally:
            if not future.done():future.cancel()

    def _selection(self,value=None,error=None):
        if not self.ready.done():
            if error:self.ready.set_exception(Rejected(error))
            else:self.ready.set_result(value)

    def _worker(self):
        import queue
        from .model_service import model_scope
        from .adapters import principal_from_account
        try:
            with ExitStack() as stack:
                if self.archive_receipt:
                    stack.enter_context(self.gateway.interaction_archive.model_scope(
                        self.mount.binding, self.archive_receipt))
                if isinstance(self.mount, _BackgroundModelAuthority):
                    from .background_tasks import background_scope
                    stack.enter_context(background_scope(self.mount.run))
                    stack.enter_context(self.mount.run.callback('models', {}))
                scope_options = {}
                selection_options = {}
                scope_cancelled = self.cancelled
                if self.comparison is not None:
                    scope_options['_request_state'] = self.comparison.request_state
                    scope_cancelled = self.comparison.cancelled
                    selection_options = {'routing_intent': 'direct_comparison',
                                         'requires_images': self.comparison.requires_images}
                stack.enter_context(model_scope(self.gateway.models,self.account['tenant_id'],self.account['account_id'],
                    deadline=self.deadline,cancel_event=scope_cancelled,
                    principal=self.mount.run.principal if isinstance(self.mount,_BackgroundModelAuthority) else principal_from_account(self.account),
                    consumer=f'plugin:{self.mount.binding.plugin_id}:workspace', **scope_options))
                selection=self.gateway.models.selection(requested_model=self.model,freeze=True,
                    cancel_event=self.cancelled, **selection_options)
                selection=dict(selection,request_formats=_model_request_formats(selection))
                self.selection=selection
                self.loop.call_soon_threadsafe(self._selection,selection)
                prepare_deadline=min(self.deadline, time.monotonic()+30)
                while True:
                    if self.cancelled.is_set() or time.monotonic()>=prepare_deadline:raise Rejected(401)
                    try:body=self.command.get(timeout=.05);break
                    except queue.Empty:continue
                if isinstance(self.mount,_BackgroundModelAuthority): self.mount.run.check()
                result=self.gateway.models.stream(body,requested_model=self.model,cancel_event=self.cancelled,on_chunk=self._deliver)
                self._deliver({'type':'workspace-end','result':result})
        except Exception:
            self.loop.call_soon_threadsafe(self._selection,None,401 if self.cancelled.is_set() else 502)
            if not self.cancelled.is_set():
                with suppress(Exception):self._deliver({'type':'workspace-error','error':'model_request_failed'})

    async def run(self):
        worker=None
        try:
            async with self.gateway._active(self.mount):
                worker=asyncio.create_task(asyncio.to_thread(self._worker))
                while not worker.done():
                    if not self.gateway._live(self.mount):self.cancelled.set()
                    await asyncio.wait({worker},timeout=.05)
                await worker
        finally:
            self.cancelled.set()
            if worker is not None:await asyncio.shield(worker)
            self._selection(None,401)
            self.gateway.model_jobs.pop(self.id,None)
            if self.comparison is not None and self.comparison.job is self:
                self.comparison.job = None


class WorkspaceGateway:
    def __init__(self, bindings, *, resolve_account, authorize, public_origin, workers=1, ttl=3600, models=None, background=None, account_lookup=None, wechat=None, im_channels=None, web_search_session=None, library_session=None, client_action_session=None, interaction_archive=None, memory_lookup=None):
        if int(workers) != 1: raise ValueError('workspace_single_worker_required')
        self.public_origin = origin(public_origin)
        self.bindings = {}
        for binding in exclusive_bindings(bindings):
            key = (binding.plugin_id, binding.tenant_id, binding.account_id)
            self.bindings[key] = binding
        self.resolve_account, self.authorize = resolve_account, authorize
        self.mounts, self.jars, self.locks = {}, {}, {}
        self.models = models
        self.background, self.account_lookup = background, account_lookup
        self.background_authorities = {}
        self.wechat, self.wechat_authorities = wechat, {}
        self.im_channels, self.im_authorities = im_channels, {}
        self.web_search_session = web_search_session
        self.library_session = library_session
        self.client_actions = WorkspaceClientActions(self, client_action_session)
        self.interaction_archive = interaction_archive
        self.web_workers = set()
        self.model_jobs, self.model_nonces = {}, {}
        self.memory_lookup = memory_lookup
        self.memory_reads = {}
        self.comparison_scopes = {}
        self.ttl = min(max(float(ttl), 1), 3600)
        self.closed = False
        self.inflight = set()
        self.sockets = set()
        self.watchers = set()
        self.admissions = {binding.plugin_id: _AdmissionQueue() for binding in self.bindings.values()}
        # Unknown names share one bounded rejection lane, never grow the registry
        # or consume a configured plugin's admission capacity.
        self.unbound_admission = _AdmissionQueue()
        self.admission_jobs = {}

    async def _actor(self, token, plugin, *, monitor=False, deadline=None, checked_at=None, phase="initial", account_lookup=None):
        if self.closed: raise Rejected(503)
        diagnostic = _post_diagnostic.get()
        actor = diagnostic.begin(phase) if diagnostic else None
        def mark(name):
            if actor is not None: diagnostic.mark(name, actor)
        queue = self.admissions.get(plugin, self.unbound_admission)
        def current_deadline():
            return deadline() if callable(deadline) else deadline
        mark('queue_start')
        try:
            await queue.acquire(monitor=monitor, deadline=current_deadline() or time.monotonic() + 2)
        except Rejected:
            if actor is not None: diagnostic.outcome(actor, 'queue_denied')
            mark('queue_end')
            raise
        mark('queue_acquired')
        cancelled = threading.Event()
        async def call(label, function, *args, **kwargs):
            mark(label + '_submitted')
            if inspect.iscoroutinefunction(function):
                mark(label + '_start')
                try: return await resolved(function(*args, **kwargs))
                finally: mark(label + '_end')
            def synchronous():
                mark(label + '_start')
                try: return function(*args, **kwargs)
                finally: mark(label + '_end')
            return await resolved(await asyncio.to_thread(synchronous))
        async def execute():
            context = _actor_diagnostic.set((diagnostic, actor) if actor is not None else None)
            try:
                if cancelled.is_set() or self.closed: raise Rejected(401)
                if checked_at is not None: checked_at.append(time.monotonic())
                account = await call("resolve", account_lookup or self.resolve_account, token)
                if not isinstance(account, dict) or '_client_access' in account: raise Rejected(401)
                if not account.get('tenant_id') or not account.get('account_id'): raise Rejected(401)
                if cancelled.is_set() or self.closed: raise Rejected(401)
                kwargs = {'cancel_event': cancelled} if 'cancel_event' in inspect.signature(self.authorize).parameters else {}
                if await call("authorize", self.authorize, account, plugin, **kwargs) is not True: raise Rejected(404)
                if cancelled.is_set() or self.closed: raise Rejected(401)
                return account
            finally:
                # Cancelling to_thread does not stop its thread. Only the actual
                # completion releases the slot, including late SDK responses.
                mark('actual_complete')
                _actor_diagnostic.reset(context)
                await queue.release()
        if actor is not None: diagnostic.pending += 1
        job = asyncio.create_task(execute())
        self.admission_jobs[job] = cancelled
        def finished(task):
            self.admission_jobs.pop(task, None)
            if not task.cancelled(): task.exception()
            if actor is not None: diagnostic.complete()
        job.add_done_callback(finished)
        try:
            # Execution has one fixed budget. A newer complete check of this
            # same mount may supersede an obsolete queued freshness deadline,
            # but cannot restart the worker or extend its execution budget.
            execution_deadline = time.monotonic() + 0.27
            while True:
                latest_deadline = current_deadline()
                limit = min(execution_deadline, latest_deadline) if latest_deadline is not None else execution_deadline
                try:
                    async with asyncio.timeout_at(limit):
                        await asyncio.wait({job}, return_when=asyncio.FIRST_COMPLETED)
                        result = job.result()
                        if actor is not None: diagnostic.outcome(actor, 'allowed')
                        return result
                except TimeoutError:
                    latest_deadline = current_deadline()
                    renewed_limit = min(execution_deadline, latest_deadline) if latest_deadline is not None else execution_deadline
                    if renewed_limit > limit and time.monotonic() < renewed_limit: continue
                    raise
        except asyncio.CancelledError:
            cancelled.set(); mark('cancel_notified')
            if actor is not None: diagnostic.outcome(actor, 'cancelled')
            raise
        except Rejected:
            if actor is not None: diagnostic.outcome(actor, 'denied')
            raise
        except TimeoutError:
            cancelled.set(); mark('cancel_notified')
            if actor is not None: diagnostic.outcome(actor, 'timeout')
            raise Rejected(503) from None
        except (PermissionError, ValueError):
            cancelled.set(); mark('cancel_notified')
            if actor is not None: diagnostic.outcome(actor, 'denied')
            raise Rejected(401) from None

    def _live(self, mount):
        now = time.monotonic()
        background_cancelled = isinstance(mount,_BackgroundModelAuthority) and mount.run.leases.cancel.is_set()
        if background_cancelled or self.closed or mount.revoked or now >= mount.expires or mount.active and now >= mount.verified_at + 0.55:
            mount.revoked = True
            mount.revoked_event.set()
            return False
        return True

    async def _valid(self, mount, *, monitor=False, deadline=None, phase="request", checked_account=None):
        diagnostic = _post_diagnostic.get() if not monitor else None
        if not self._live(mount):
            if diagnostic:
                with suppress(Exception): diagnostic.mark('valid_not_live')
            return False
        previous_verified_at = mount.verified_at
        try:
            checked_at = []
            if isinstance(mount,_BackgroundModelAuthority):
                await asyncio.to_thread(mount.run.check)
                identity = mount.run.principal.account_id
            elif isinstance(mount, _WechatModelAuthority):
                service = self.im_channels if mount.kind == 'im' else self.wechat
                if not await asyncio.to_thread(service.active, _wechat_scope(mount.binding), mount.capability):
                    raise Rejected(401)
                identity = mount.binding.account_id
            else: identity = mount.token
            account = await self._actor(identity, mount.binding.plugin_id, monitor=monitor,
                                        deadline=(lambda: deadline + max(0, mount.verified_at - previous_verified_at)) if monitor and deadline is not None else deadline, checked_at=checked_at,
                                        phase="bootstrap_monitor" if monitor else phase,
                                        account_lookup=self.account_lookup if isinstance(mount, (_BackgroundModelAuthority, _WechatModelAuthority)) else None)
            valid = (not self.closed and not mount.revoked and time.monotonic() < mount.expires
                     and (account['tenant_id'], account['account_id']) == (mount.binding.tenant_id, mount.binding.account_id))
            if valid:
                mount.verified_at = max(mount.verified_at, checked_at[0])
                if checked_account is not None: checked_account.append(account)
        except Rejected as error:
            if error.status == 503:
                if not monitor: raise
                # A queued monitor may retain an older deadline while another
                # complete check refreshes this same mount. Never discard that
                # fresh success merely because the obsolete monitor timed out.
                if mount.verified_at > previous_verified_at and self._live(mount): return True
            valid = False
        except (PermissionError, ValueError):
            valid = False
        if diagnostic:
            with suppress(Exception): diagnostic.mark('valid_allowed' if valid else 'valid_denied')
        if not valid:
            mount.revoked = True
            mount.revoked_event.set()
        return valid

    async def _watch(self, mount):
        try:
            while self._live(mount):
                await asyncio.sleep(max(0, mount.verified_at + 0.15 - time.monotonic()))
                if not await self._valid(mount, monitor=True, deadline=mount.verified_at + 0.55): return
        except asyncio.CancelledError:
            raise
        except Exception:
            # A failed monitor must fail closed; it cannot silently leave streams live.
            mount.revoked = True
            mount.revoked_event.set()

    @asynccontextmanager
    async def _active(self, mount):
        if not self._live(mount): raise Rejected(401)
        mount.active += 1
        if mount.watcher is None:
            # A mount's shared watcher can outlive the request that created it.
            # Keep its original authorization Context, but do not attribute its
            # later checks to a completed proxy request. Bootstrap is unchanged.
            watcher_context = None
            diagnostic = _post_diagnostic.get()
            if diagnostic is not None and diagnostic.proxy_request:
                watcher_context = copy_context()
                watcher_context.run(_post_diagnostic.set, None)
            mount.watcher = asyncio.create_task(self._watch(mount), context=watcher_context)
            self.watchers.add(mount.watcher)
            mount.watcher.add_done_callback(self.watchers.discard)
        try: yield
        finally:
            mount.active -= 1
            if not mount.active and mount.watcher is not None:
                watcher, mount.watcher = mount.watcher, None
                watcher.cancel()
                await asyncio.gather(watcher, return_exceptions=True)

    async def _guarded(self, operation, mount, cancel=None, abandon=None):
        if not self._live(mount):
            if inspect.iscoroutine(operation): operation.close()
            elif isinstance(operation, asyncio.Future): operation.cancel()
            raise Rejected(401)
        task = asyncio.ensure_future(operation)
        revoked = asyncio.create_task(mount.revoked_event.wait())
        self.inflight.add(task)
        returned = False
        try:
            while True:
                if not self._live(mount): raise Rejected(401)
                done, _ = await asyncio.wait({task, revoked}, timeout=0.25,
                                             return_when=asyncio.FIRST_COMPLETED)
                if revoked in done or not self._live(mount): raise Rejected(401)
                if task in done:
                    value = task.result(); returned = True
                    return value
        finally:
            revoked.cancel()
            if not task.done():
                if cancel: cancel()
                task.cancel()
            with suppress(asyncio.CancelledError, OSError, Rejected):
                if not task.done(): await task
            if not returned and abandon and task.done() and not task.cancelled() and task.exception() is None:
                await resolved(abandon(task.result()))
            self.inflight.discard(task)

    @staticmethod
    def _entry_headers(scope):
        headers = {}
        unique = {b'host', b'origin', b'authorization', b'sec-fetch-site'}
        for key, value in scope.get('headers', []):
            key = key.lower()
            if key in unique and key in headers: raise Rejected(403)
            # This direct platform entry does not grant authority to proxy headers.
            if key == b'forwarded' or key.startswith(b'x-forwarded-'): raise Rejected(403)
            headers[key] = value
        return headers

    @staticmethod
    def _normalized_entry(value):
        if (not value or len(value) > 2048 or re.search(r'[^\x21-\x7e]|[,\\%?#]', value)):
            raise Rejected(403)
        try:
            parsed = urlsplit(value)
            if (parsed.scheme not in ('http', 'https') or not parsed.hostname
                    or parsed.username is not None or parsed.password is not None
                    or parsed.path or parsed.query or parsed.fragment or parsed.netloc.endswith(':')):
                raise Rejected(403)
            host = parsed.hostname.lower()
            if ':' in host:
                import ipaddress
                host = '[' + ipaddress.IPv6Address(host).compressed + ']'
            elif not re.fullmatch(r'[a-z0-9.-]+', host):
                raise Rejected(403)
            port = parsed.port
            if port is not None and not 1 <= port <= 65535: raise Rejected(403)
        except ValueError:
            raise Rejected(403) from None
        default = 443 if parsed.scheme == 'https' else 80
        return parsed.scheme + '://' + host + (':' + str(port) if port is not None and port != default else '')

    def _entry_origin(self, scope, headers):
        scheme = scope.get('scheme', urlsplit(self.public_origin).scheme)
        scheme = {'ws': 'http', 'wss': 'https'}.get(scheme, scheme)
        if scheme not in ('http', 'https'): raise Rejected(403)
        return self._normalized_entry(scheme + '://' + headers.get(b'host', b'').decode('ascii'))

    def _source(self, scope, *, required=False, entry_origin=None):
        headers = self._entry_headers(scope)
        # Internal signed callbacks retain canonical origin. Browser mounts freeze
        # the authenticated platform entry instead of maintaining plugin URL lists.
        expected = self._normalized_entry(entry_origin or self.public_origin)
        if self._entry_origin(scope, headers) != expected: raise Rejected(403)
        value = headers.get(b'origin')
        if value is None:
            if required: raise Rejected(403)
        elif self._normalized_entry(value.decode('ascii')) != expected: raise Rejected(403)
        if headers.get(b'sec-fetch-site') == b'cross-site': raise Rejected(403)
        return headers

    async def _bootstrap(self, mount):
        binding = mount.binding
        binding.validate()
        keyfile = os.open(binding.key_file, os.O_RDONLY | os.O_NOFOLLOW)
        try:
            info = os.fstat(keyfile)
            if info.st_uid != os.getuid() or info.st_mode & 0o077: raise Rejected()
            key = os.read(keyfile, 129)
        finally: os.close(keyfile)
        nonce, stamp = secrets.token_hex(24), int(time.time())
        proof = hmac.new(key, f'{binding.instance_id}\n{nonce}\n{stamp}'.encode(), hashlib.sha256).hexdigest()
        control = _UnixHTTP(binding.socket_path)
        def exchange():
            control.request('POST', '/bootstrap', json.dumps({'instance_id': binding.instance_id, 'nonce': nonce,
                            'timestamp': stamp, 'proof': proof}), {'Content-Type': 'application/json'})
            response = control.getresponse(); raw = response.read(4097)
            if response.status != 200 or len(raw) > 4096: raise Rejected()
            data = json.loads(raw)
            if set(data) != {'instance_id', 'authenticated_url', 'proof'} or data['instance_id'] != binding.instance_id: raise Rejected()
            url = data['authenticated_url']
            expected = hmac.new(key, f'response\n{binding.instance_id}\n{nonce}\n{url}'.encode(), hashlib.sha256).hexdigest()
            if not isinstance(data['proof'], str) or not hmac.compare_digest(data['proof'], expected): raise Rejected()
            parsed = urlsplit(url)
            if (f'{parsed.scheme}://{parsed.netloc}' != binding.upstream.rstrip('/') or parsed.path not in ('', '/')
                    or parsed.username or parsed.password or parsed.fragment): raise Rejected()
            return url
        try: url = await self._guarded(asyncio.to_thread(exchange), mount, lambda: abort(control))
        finally: abort(control)
        parsed = urlsplit(url); connection = http.client.HTTPConnection(parsed.hostname, parsed.port, timeout=0.8)
        jar = _Cookies()
        def login():
            connection.request('GET', urlunsplit(('', '', parsed.path or '/', parsed.query, '')), headers={'Host': parsed.netloc})
            response = connection.getresponse(); response.read(65537)
            location = response.getheader('Location', '')
            if response.status != 303 or location not in ('/', './'):
                raise Rejected()
            jar.update(response, binding.upstream + '/')
            if not jar.header(binding.upstream + '/'): raise Rejected()
        try: await self._guarded(asyncio.to_thread(login), mount, lambda: abort(connection))
        finally: abort(connection)
        return jar

    async def _jar(self, mount):
        key = (mount.binding.plugin_id, mount.binding.tenant_id, mount.binding.account_id)
        async with self.locks.setdefault(key, asyncio.Lock()):
            if key not in self.jars: self.jars[key] = await self._bootstrap(mount)
            return self.jars[key]

    async def _body(self, receive, limit=1048576):
        data = bytearray()
        while True:
            message = await receive()
            if message['type'] == 'http.disconnect': raise Rejected(499)
            data.extend(message.get('body', b''))
            if len(data) > limit: raise Rejected(413)
            if not message.get('more_body'): return bytes(data)

    @staticmethod
    async def reply(send, status, body=b'', headers=()):
        await send({'type': 'http.response.start', 'status': status, 'headers': list(headers) + [(b'cache-control', b'no-store')]})
        await send({'type': 'http.response.body', 'body': body})

    def _control_key(self, binding):
        private_path(binding.key_file)
        descriptor = os.open(binding.key_file, os.O_RDONLY | os.O_NOFOLLOW)
        try:
            info = os.fstat(descriptor)
            if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
                raise Rejected()
            return os.read(descriptor, 129)
        finally:
            os.close(descriptor)

    def _workspace_envelope(self, binding, capability, method, path, headers, body, receipt=None):
        payload = dict(instance_id=binding.instance_id, nonce=secrets.token_hex(24), timestamp=int(time.time()),
                       capability=capability, method=method, path=path, headers=headers,
                       body=base64.b64encode(body).decode(), callback_origin=self.public_origin)
        if receipt:
            payload['archive_receipt'] = receipt
        unsigned = json.dumps(payload, separators=(',', ':'), ensure_ascii=False).encode()
        digest = hashlib.sha256(unsigned).hexdigest()
        payload['proof'] = hmac.new(self._control_key(binding), ('workspace-api\n' + digest).encode(), hashlib.sha256).hexdigest()
        return json.dumps(payload, separators=(',', ':'), ensure_ascii=False).encode()

    async def read_workspace_memory(self, token, account, bot, query, *, check_only=False):
        if not self.memory_lookup or not token or not isinstance(account, dict) or '_client_access' in account:
            raise Rejected(404)
        owner = account.get('tenant_id'), account.get('account_id')
        candidates = [(binding, rule) for (plugin, tenant, aid), binding in self.bindings.items()
                      if (tenant, aid) == owner and (rule := self.memory_lookup.declaration(plugin))]
        if len(candidates) != 1:
            raise Rejected(404)
        binding, rule = candidates[0]
        async def check():
            live = await self._actor(token, binding.plugin_id)
            if (live['tenant_id'], live['account_id']) != owner or self.memory_lookup.declaration(binding.plugin_id) != rule:
                raise Rejected(404)
        await check()
        if check_only: return True
        body = json.dumps({'endpoint': rule['lookup'], 'payload': {'bot': bot, 'query': query}},
                          ensure_ascii=False).encode()
        # This capability is never registered as a browser mount or model authority.
        envelope = self._workspace_envelope(binding, secrets.token_hex(32), 'POST', rule['path'],
                                            {'content-type': 'application/json'}, body)
        connection = _UnixHTTP(binding.socket_path, timeout=6)
        def read():
            try:
                connection.request('POST', '/workspace-api', envelope, {'Content-Type': 'application/json'})
                response = connection.getresponse()
                if response.status != 200:
                    raise Rejected(502)
                raw = response.read(256 * 1024 + 1)
                if len(raw) > 256 * 1024:
                    raise Rejected(502)
                return json.loads(raw)
            finally:
                connection.close()
        try:
            result = await asyncio.wait_for(asyncio.to_thread(read), timeout=8)
            await check()
            return result
        finally:
            abort(connection)

    async def read_market_role(self, token, identity, bot):
        aid, tenant = identity
        binding = self.bindings.get(('ds-bot', tenant, aid))
        if binding is None:
            raise Rejected(404)

        async def owner_is_live():
            current = await self._actor(token, binding.plugin_id)
            if (current['account_id'], current['tenant_id']) != identity:
                raise Rejected(404)

        await owner_is_live()
        body = json.dumps({'endpoint': 'market-role-projection', 'payload': {'botId': bot}}).encode()
        packet = self._workspace_envelope(binding, secrets.token_hex(32), 'POST', '/api/bot',
                                          {'content-type': 'application/json'}, body)
        connection = _UnixHTTP(binding.socket_path, timeout=6)

        def read():
            try:
                connection.request('POST', '/workspace-api', packet, {'Content-Type': 'application/json'})
                response = connection.getresponse()
                raw = response.read(64001)
                if response.status != 200 or len(raw) > 64000:
                    raise Rejected(502)
                return json.loads(raw)
            finally:
                connection.close()

        try:
            result = await asyncio.wait_for(asyncio.to_thread(read), timeout=8)
            await owner_is_live()
            profile = result.get('value')
            if result.get('ok') is not True:
                raise Rejected(404)
            if (not isinstance(profile, dict) or set(profile) != {'name', 'role', 'instructions'}
                    or any(not isinstance(value, str) for value in profile.values())):
                raise Rejected(502)
            return profile
        except Rejected:
            raise
        except (OSError, ValueError, TimeoutError, AttributeError):
            raise Rejected(503) from None
        finally:
            abort(connection)

    def _memory_capability(self, mount, method, path, body):
        value = self.memory_lookup.private_input(mount.binding.plugin_id, method, path, body) if self.memory_lookup else None
        if value is None:
            return mount.capability
        target, request, text = value
        now = time.monotonic()
        for cap, old in list(self.memory_reads.items()):
            if old.mount.revoked or now >= old.expires:
                old.cancel.set()
                del self.memory_reads[cap]
            elif old.mount.binding == mount.binding and old.target == target:
                if old.mount is mount and old.request == request and old.text == text:
                    return cap
                old.cancel.set()
                if old.request == request:
                    text = None
        if text is None or len(self.memory_reads) >= 256:
            return mount.capability
        cap = secrets.token_hex(32)
        self.memory_reads[cap] = _PrivateMemoryRead(mount, target, request, text, min(mount.expires, now + 120))
        return cap

    async def _read_platform_memory(self, receive, send, grant, params):
        if (grant is None or set(params) != {'turn', 'request_text'} or not isinstance(params['turn'], str)
                or not re.fullmatch('[a-f0-9]{32}', params['turn']) or grant.text != params['request_text']
                or grant.used or grant.cancel.is_set() or time.monotonic() >= grant.expires):
            raise Rejected(404)
        grant.used = True
        mount = grant.mount
        account = []
        if not await self._valid(mount, checked_account=account):
            raise Rejected(401)
        async with self._active(mount):
            delivered = False
            async def read():
                return await self._guarded(asyncio.to_thread(self.memory_lookup.read, account[0], grant.text, grant.cancel),
                                           mount, grant.cancel.set)
            task = asyncio.create_task(read())
            disconnected = asyncio.create_task(receive())
            try:
                done, _ = await asyncio.wait((task, disconnected), timeout=8, return_when=asyncio.FIRST_COMPLETED)
                if disconnected in done and disconnected.result().get('type') == 'http.disconnect':
                    raise Rejected(499)
                if task not in done:
                    raise Rejected(504)
                result = task.result()
                if (grant.cancel.is_set() or not await self._valid(mount)
                        or not self.memory_lookup.declaration(mount.binding.plugin_id)):
                    raise Rejected(401)
                if self.memory_lookup.continues_in_model(grant.text):
                    pending = [key for key, turn in self.model_jobs.items() if getattr(turn, 'memory_grant', None) is grant]
                    if len(pending) == 1: grant.prepared = pending[0]
                await self.reply(send, 200, json.dumps(result, ensure_ascii=False).encode(),
                                 [(b'content-type', b'application/json')])
                delivered = True
            finally:
                if not delivered: grant.cancel.set()
                disconnected.cancel()
                if not task.done():
                    task.cancel()
                    await asyncio.gather(task, return_exceptions=True)

    async def _background_authority(self, binding, capability):
        if self.background is None or self.account_lookup is None: raise Rejected(404)
        try:
            run = await asyncio.to_thread(self.background.external_run_context, capability,
                plugin_id=binding.plugin_id, workspace_instance_id=binding.instance_id,
                expected_identity=(binding.tenant_id,binding.account_id))
            from .background_tasks import BackgroundRun
            if (not isinstance(run,BackgroundRun) or run.plugin_id != binding.plugin_id
                    or (run.principal.tenant_id,run.principal.account_id) != (binding.tenant_id,binding.account_id)):
                raise Rejected(404)
        except (PermissionError, ValueError): raise Rejected(404) from None
        authority = self.background_authorities.get(capability)
        if authority is not None:
            if authority.run is not run or authority.binding is not binding: raise Rejected(404)
            return authority
        self.background_authorities = {k:v for k,v in self.background_authorities.items() if self._live(v)}
        if len(self.background_authorities) >= 256: raise Rejected(429)
        authority = _BackgroundModelAuthority(binding, capability, run, run.deadline)
        self.background_authorities[capability] = authority
        return authority

    async def _external_request(self, send, plugin, action, params, binding, mount, capability):
        if self.background is None or 'action' in params: raise Rejected(400)
        principal = None
        if action in _EXTERNAL_GRANTS:
            if mount is None or not await self._valid(mount): raise Rejected(401)
            account = await self._actor(mount.token,plugin)
            if (account['tenant_id'],account['account_id']) != (binding.tenant_id,binding.account_id): raise Rejected(401)
            from .adapters import principal_from_account
            principal = principal_from_account(account)
        elif action in {'external_run_begin','external_grant_migrate'}:
            if capability != '0'*64: raise Rejected(400)
            if action in _EXTERNAL_MIGRATIONS and set(params) != {'grant_id','expected_revision','old_session_id','old_schedule_id','session_id','schedule_id'}:
                raise Rejected(400)
        else:
            if params.get('run_handle') != capability: raise Rejected(404)
        try:
            result = await asyncio.to_thread(self.background.external_invoke,dict(params,action=action),
                plugin_id=plugin,workspace_instance_id=binding.instance_id,principal=principal,
                expected_identity=(binding.tenant_id,binding.account_id))
        except PermissionError: raise Rejected(404) from None
        except ValueError: raise Rejected(409) from None
        await self.reply(send,200,json.dumps(result,separators=(',',':')).encode(),[(b'content-type',b'application/json')])

    async def _model_request(self, scope, receive, send, plugin, action):
        # Browser cookies and the instance signature confer no model authority.
        # The signed context selects either a live mount or a platform-owned
        # run handle; their identity and revocation paths never substitute.
        if scope['type'] != 'http' or scope.get('method') != 'POST': raise Rejected(405)
        headers = self._source(scope)
        if b'origin' in headers or b'sec-fetch-site' in headers: raise Rejected(403)
        reporting = action == 'interaction_event'
        if reporting and self.interaction_archive is None: raise Rejected(404)
        if action == 'memory_read' and self.memory_lookup is None: raise Rejected(404)
        if self.models is None and not reporting and action not in _WORKSPACE_WEB | _WORKSPACE_LIBRARY | {'memory_read'}: raise Rejected(404)
        raw = await self._body(receive, _MODEL_ENVELOPE_BYTES)
        def unique_pairs(pairs):
            value = {}
            for key, item in pairs:
                if key in value: raise ValueError('duplicate JSON key')
                value[key] = item
            return value
        try: value = json.loads(raw, object_pairs_hook=unique_pairs)
        except (ValueError, UnicodeDecodeError): raise Rejected(400) from None
        if not isinstance(value, dict) or set(value) not in ({'instance_id','capability','nonce','timestamp','params','proof'}, {'instance_id','capability','nonce','timestamp','params','proof','context'}): raise Rejected(400)
        background = value.get('context') == {'kind':'background'}
        wechat = value.get('context') == {'kind':'wechat'}
        im = value.get('context') == {'kind':'im'}
        if (im or action in _IM_HOST | _IM_PAIR) and (plugin != 'ds-bot' or self.im_channels is None or self.account_lookup is None):
            raise Rejected(404)
        if im and action not in _IM_HOST | {'prepare', 'stream', 'cancel'}:
            raise Rejected(404)
        if (action in _IM_HOST and not im) or (action in _IM_PAIR and (im or wechat or background)):
            raise Rejected(404)
        if wechat and (plugin != 'ds-bot' or self.wechat is None or self.account_lookup is None):
            raise Rejected(404)
        if wechat and action not in _WECHAT_HOST | _WORKSPACE_WEB | _WORKSPACE_LIBRARY | {'prepare', 'stream', 'cancel'}:
            raise Rejected(404)
        if action in _WECHAT_HOST and not wechat or action in _WECHAT_PAIR and (wechat or background):
            raise Rejected(404)
        if 'context' in value and not (background or wechat or im): raise Rejected(400)
        if background and action in _EXTERNAL_GRANTS: raise Rejected(404)
        if not background and action in _EXTERNAL_RUNS | _EXTERNAL_MIGRATIONS: raise Rejected(404)
        cap = value['capability']
        if not isinstance(cap, str) or not re.fullmatch('[a-f0-9]{64}', cap): raise Rejected(404)
        if reporting and (cap != '0'*64 or 'context' in value): raise Rejected(403)
        memory = self.memory_reads.get(cap)
        if memory is not None and ('context' in value or memory.mount.binding.plugin_id != plugin
                or action not in {'prepare', 'cancel', 'memory_read', 'stream'}
                or action == 'prepare' and memory.used
                or action == 'stream' and memory.prepared is None
                or action != 'cancel' and (memory.cancel.is_set() or time.monotonic() >= memory.expires)):
            raise Rejected(404)
        if action == 'memory_read' and memory is None: raise Rejected(404)
        instance_signed = reporting or background or wechat or im
        mount = None if instance_signed else next((m for m in self.mounts.values() if m.binding.plugin_id == plugin and secrets.compare_digest(m.capability, cap)), None)
        if memory is not None: mount = memory.mount
        binding = next((b for b in self.bindings.values() if b.plugin_id == plugin and b.instance_id == value['instance_id']), None) if instance_signed else mount.binding if mount else None
        if binding is None or value['instance_id'] != binding.instance_id: raise Rejected(404)
        now = int(time.time()); nonce = value['nonce']; stamp = value['timestamp']
        if (type(stamp) is not int or abs(now-stamp)>15 or not isinstance(nonce,str)
                or not re.fullmatch('[a-f0-9]{32,128}',nonce)): raise Rejected(403)
        proof = value.pop('proof')
        # The sender appends proof last. Hash its original unsigned JSON bytes:
        # reserializing floats changes JavaScript 1e-7 into Python 1e-07.
        suffix = re.search(rb',"proof":"[0-9a-f]{64}"}$', raw)
        if suffix is None: raise Rejected(403)
        digest = hashlib.sha256(raw[:suffix.start()] + b'}').hexdigest()
        expected = hmac.new(self._control_key(binding),f'workspace-model\n{action}\n{digest}'.encode(),hashlib.sha256).hexdigest()
        if not isinstance(proof,str) or not secrets.compare_digest(expected,proof): raise Rejected(403)
        self.model_nonces = {k:v for k,v in self.model_nonces.items() if v>=now}
        nonce_key=(binding.instance_id,nonce)
        if nonce_key in self.model_nonces: raise Rejected(403)
        if len(self.model_nonces)>=4096: raise Rejected(429)
        self.model_nonces[nonce_key]=now+31
        params=value['params']
        if not isinstance(params,dict): raise Rejected(400)
        if action == 'memory_read':
            await self._read_platform_memory(receive, send, memory, params)
            return
        if reporting:
            try:
                await asyncio.to_thread(self.interaction_archive.report, binding, params)
            except ValueError as error:
                raise Rejected(getattr(error, 'status', 409)) from None
            await self.reply(send, 200, b'{"ok":true}', [(b'content-type', b'application/json')])
            return
        comparison = None
        if action == 'prepare':
            archive_fields = params.keys() & {'archive_receipt', 'archive_request_id'}
            if archive_fields and (len(archive_fields) != 2 or not isinstance(mount, Mount) or self.interaction_archive is None):
                raise Rejected(400)
            if params.keys() - {'model_id', 'turn_id', 'routing_intent', 'requires_images', 'archive_receipt', 'archive_request_id'}:
                raise Rejected(400)
            if params.keys() & {'turn_id', 'routing_intent', 'requires_images'}:
                turn_id = params.get('turn_id')
                if (not isinstance(mount, Mount) or not isinstance(turn_id, str)
                        or not re.fullmatch('[a-f0-9]{32}', turn_id)
                        or params.get('routing_intent') != 'direct_comparison'
                        or type(params.get('requires_images', False)) is not bool):
                    raise Rejected(400)
        if action in {'computer_catalog','computer_execute'}:
            if background or wechat or im or not isinstance(mount, Mount) or self.client_actions.factory is None:
                raise Rejected(404)
            try:
                result = await self.client_actions.callback(mount, action, params, receive)
                if not await self._valid(mount):raise Rejected(401)
            except ClientActionRejected as error:
                raise Rejected(error.status) from None
            except (ValueError, PermissionError):
                raise Rejected(403) from None
            raw = json.dumps(result,ensure_ascii=False).encode()
            if len(raw)>32000:raise Rejected(502)
            await self.reply(send,200,raw,[(b'content-type',b'application/json')])
            return
        if action in _WORKSPACE_WEB | _WORKSPACE_LIBRARY:
            if wechat:
                # Only the model preparation for the live, paired private job
                # can create this authority. A web action cannot mint one.
                mount = self.wechat_authorities.get((binding.instance_id, cap))
                if mount is not None and mount.binding is not binding: raise Rejected(404)
            factory = self.web_search_session if action in _WORKSPACE_WEB else self.library_session
            if background or im or factory is None or mount is None:
                raise Rejected(404)
            await self._source_request(send, receive, mount, action, params, factory)
            return
        if action in _EXTERNAL_GRANTS | _EXTERNAL_RUNS | _EXTERNAL_MIGRATIONS:
            await self._external_request(send, plugin, action, params, binding, mount, cap)
            return
        if action in _IM_HOST | _IM_PAIR:
            if action in _IM_PAIR:
                if not await self._valid(mount): raise Rejected(401)
                invoke = self.im_channels.browser
            else:
                if cap != '0'*64: raise Rejected(403)
                account = await self._actor(binding.account_id, plugin, account_lookup=self.account_lookup)
                if (account['tenant_id'], account['account_id']) != _wechat_scope(binding)[:2]:
                    raise Rejected(404)
                invoke = self.im_channels.host
            try:
                result = await asyncio.to_thread(invoke, _wechat_scope(binding), action.removeprefix('im_'), params)
            except ValueError as error:
                raise Rejected(getattr(error, 'status', 409)) from None
            await self.reply(send, 200, json.dumps(result).encode(), [(b'content-type', b'application/json'), (b'cache-control', b'no-store')])
            return
        if action in _WECHAT_HOST | _WECHAT_PAIR:
            if plugin != 'ds-bot' or self.wechat is None:
                raise Rejected(404)
            if action in _WECHAT_PAIR:
                if not await self._valid(mount): raise Rejected(401)
                invoke = self.wechat.browser
                action = action.removeprefix('wechat_')
            else:
                if cap != '0'*64: raise Rejected(403)
                account = await self._actor(binding.account_id, plugin, account_lookup=self.account_lookup)
                if (account['tenant_id'], account['account_id']) != _wechat_scope(binding)[:2]:
                    raise Rejected(404)
                invoke = self.wechat.host
            try:
                result = await asyncio.to_thread(invoke, _wechat_scope(binding), action, params)
            except ValueError as error:
                raise Rejected(getattr(error, 'status', 409)) from None
            await self.reply(send, 200, json.dumps(result).encode(), [(b'content-type', b'application/json'), (b'cache-control', b'no-store')])
            return
        if background:
            mount = await self._background_authority(binding, cap)
        if wechat:
            self.wechat_authorities = {k:v for k,v in self.wechat_authorities.items() if self._live(v)}
            mount = self.wechat_authorities.get((binding.instance_id, cap))
            if mount is None:
                if action != 'prepare' or len(self.wechat_authorities) >= 256:
                    raise Rejected(404)
                if not await asyncio.to_thread(self.wechat.active, _wechat_scope(binding), cap):
                    raise Rejected(404)
                mount = _WechatModelAuthority(binding, cap, time.monotonic()+600)
                self.wechat_authorities[binding.instance_id, cap] = mount
        if im:
            self.im_authorities = {k:v for k,v in self.im_authorities.items() if self._live(v)}
            mount = self.im_authorities.get((binding.instance_id, cap))
            if mount is None:
                if action != 'prepare' or len(self.im_authorities) >= 256:
                    raise Rejected(404)
                if not await asyncio.to_thread(self.im_channels.active, _wechat_scope(binding), cap):
                    raise Rejected(404)
                mount = _WechatModelAuthority(binding, cap, time.monotonic()+600, kind='im')
                self.im_authorities[binding.instance_id, cap] = mount
        if not await self._valid(mount): raise Rejected(401)
        if action=='prepare':
            model=params.get('model_id')
            if model is not None and (not isinstance(model,str) or not 0<len(model)<=200): raise Rejected(400)
            account=await self._actor(mount.run.principal.account_id if background else binding.account_id if wechat or im else mount.token,plugin,
                account_lookup=self.account_lookup if background or wechat or im else None)
            if ((account['tenant_id'],account['account_id']) != (mount.binding.tenant_id,mount.binding.account_id)
                    or not self._live(mount)):
                raise Rejected(401)
            if len(self.model_jobs)>=8 or sum(t.mount is mount for t in self.model_jobs.values())>=2: raise Rejected(429)
            archive_receipt = None
            if archive_fields:
                try:
                    archive_receipt = await asyncio.to_thread(self.interaction_archive.model_receipt,
                        binding, params['archive_receipt'], params['archive_request_id'])
                except ValueError as error:
                    raise Rejected(getattr(error, 'status', 409)) from None
            elif self.interaction_archive is not None and (wechat or im):
                channel = self.wechat if wechat else self.im_channels
                lookup = getattr(channel, 'archive_receipt', None)
                if lookup is not None:
                    archive_receipt = await asyncio.to_thread(lookup, _wechat_scope(binding), cap)
            elif self.interaction_archive is not None and background:
                archive_receipt = await asyncio.to_thread(self.interaction_archive.scheduled_receipt,
                                                          binding, mount.run.run_id)
            if 'turn_id' in params:
                comparison = self._comparison_for_prepare(mount, params, model)
            turn=_WorkspaceModelTurn(self,mount,account,model,comparison,archive_receipt)
            turn.memory_grant = memory
            self.model_jobs[turn.id]=turn
            if comparison is not None:
                comparison.job = turn
            turn.task=asyncio.create_task(turn.run())
            try:
                selection=await asyncio.shield(turn.ready)
                if (not self._live(mount) or turn.cancelled.is_set()
                        or comparison is not None and comparison.cancelled.is_set()):
                    raise Rejected(401)
                await self.reply(send,200,json.dumps({'prepared_id':turn.id,'selection':selection}).encode(),[(b'content-type',b'application/json')])
            except BaseException:
                turn.ready.cancel()
                turn.cancelled.set()
                await asyncio.shield(turn.task)
                if comparison is not None:
                    comparison.stop()
                    await asyncio.shield(comparison.task)
                raise
            return
        if action == 'cancel' and params.keys() == {'turn_id'}:
            if not isinstance(mount, Mount) or not isinstance(params['turn_id'], str) or not re.fullmatch('[a-f0-9]{32}', params['turn_id']):
                raise Rejected(400)
            comparison = self.comparison_scopes.get((mount, params['turn_id']))
            if comparison is not None:
                comparison.stop()
                await asyncio.shield(comparison.task)
            elif mount.retired_model_turns.get(params['turn_id'], 0) <= time.monotonic():
                raise Rejected(404)
            await self.reply(send,200,b'{"cancelled":true}',[(b'content-type',b'application/json')])
            return
        if set(params) != ({'prepared_id','body'} if action=='stream' else {'prepared_id'}): raise Rejected(400)
        turn=self.model_jobs.get(params['prepared_id']) if isinstance(params['prepared_id'],str) else None
        if turn is None or turn.mount is not mount: raise Rejected(404)
        if getattr(turn, 'memory_grant', None) is not memory: raise Rejected(404)
        if memory is not None and action == 'stream' and memory.prepared != params['prepared_id']: raise Rejected(404)
        if action=='cancel':
            turn.cancelled.set(); await asyncio.shield(turn.task)
            await self.reply(send,200,b'{"cancelled":true}',[(b'content-type',b'application/json')]);return
        if turn.consumed or not isinstance(params['body'],dict): raise Rejected(409)
        # A caller cannot replace the selection frozen by prepare.
        native = params['body'].get('format') == 'dsh-native-v1'
        if native and 'dsh-native-v1' not in _model_request_formats(turn.selection): raise Rejected(403)
        if 'model' in params['body'] and (not native or params['body']['model'] not in ('main','default','product-main',turn.model)): raise Rejected(400)
        _validate_model_images(params['body'],turn.selection)
        turn.consumed=True;turn.command.put_nowait(params['body'])
        disconnected=asyncio.create_task(receive())
        complete = False
        try:
            await send({'type':'http.response.start','status':200,'headers':[(b'content-type',b'application/x-ndjson'),(b'cache-control',b'no-store')]})
            while True:
                if disconnected.done() and disconnected.result().get('type')=='http.disconnect': raise Rejected(499)
                if not self._live(mount): raise Rejected(401)
                try: chunk=await asyncio.wait_for(turn.output.get(),.1)
                except TimeoutError:
                    if turn.task.done(): break
                    continue
                await asyncio.wait_for(send({'type':'http.response.body','body':json.dumps(chunk,separators=(',',':')).encode()+b'\n','more_body':True}),1)
                if chunk.get('type') in ('workspace-end','workspace-error'):
                    complete = chunk['type'] == 'workspace-end'
                    break
            await send({'type':'http.response.body','body':b'','more_body':False})
        except BaseException:
            complete = False
            raise
        finally:
            disconnected.cancel();turn.cancelled.set()
            await asyncio.shield(turn.task)
            if not complete and turn.comparison is not None:
                turn.comparison.stop()
                await asyncio.shield(turn.comparison.task)

    def _comparison_for_prepare(self, mount, params, model):
        turn_id = params['turn_id']
        now = time.monotonic()
        retired = mount.retired_model_turns
        if retired.get(turn_id, 0) > now:
            raise Rejected(409)
        key = (mount, turn_id)
        comparison = self.comparison_scopes.get(key)
        requires_images = params.get('requires_images', False)
        if comparison is not None:
            if (comparison.cancelled.is_set() or comparison.deadline <= now or comparison.job is not None
                    or comparison.model != model or comparison.requires_images != requires_images):
                raise Rejected(409)
            return comparison
        if len(self.comparison_scopes) >= 8 or sum(key[0] is mount for key in self.comparison_scopes) >= 2:
            raise Rejected(429)
        comparison = _WorkspaceComparisonScope(self, key, model, requires_images)
        self.comparison_scopes[key] = comparison
        return comparison

    async def _source_request(self, send, receive, mount, action, params, factory):
        library = action in _WORKSPACE_LIBRARY
        ui_catalog = action == 'library_catalog' and not params
        if ui_catalog and isinstance(mount, _WechatModelAuthority):
            raise Rejected(404)
        expected = ({'turn'} if action == 'library_catalog' else {'turn','name','args'} if library else {'turn','args'})
        if not ui_catalog and (set(params) != expected
                or not isinstance(params.get('args',{}),dict)
                or not isinstance(params.get('turn'),str) or not re.fullmatch('[a-f0-9]{32}',params['turn'])):
            raise Rejected(400)
        args, turn = params.get('args', {}), params.get('turn') or secrets.token_hex(16)
        if library:
            if action == 'library_invoke' and (
                not isinstance(params['name'],str) or not re.fullmatch(r'[a-z_]{1,48}',params['name'])
                or len(json.dumps(args,ensure_ascii=False))>16000):
                raise Rejected(400)
        elif action == 'web_search':
            if (set(args)-{'query','max_results'} or not isinstance(args.get('query'),str)
                    or not 1<=len(args['query'].strip())<=500 or
                    ('max_results' in args and (type(args['max_results']) is not int or not 1<=args['max_results']<=10))):
                raise Rejected(400)
        else:
            optional = {'offset','max_chars'}
            target = set(args)-optional
            if target not in ({'url'},{'source_ref'}): raise Rejected(400)
            key = next(iter(target))
            raw = args[key]
            if not isinstance(raw,str) or not 1<=len(raw)<=2048: raise Rejected(400)
            if key=='url':
                from .browser_skill import BrowserSkillError, public_url
                try: public_url(raw)
                except BrowserSkillError: raise Rejected(400) from None
            if any(type(args[k]) is not int or not lo<=args[k]<=hi
                   for k,lo,hi in [('offset',0,24000),('max_chars',1,8000)] if k in args):
                raise Rejected(400)
        checked_account = []
        if not await self._valid(mount, checked_account=checked_account): raise Rejected(401)
        account, = checked_account
        async with self._active(mount):
            now = time.monotonic()
            private_job = isinstance(mount, _WechatModelAuthority)
            already_pinned = private_job and mount.web_turn_id is not None
            if already_pinned and mount.web_turn_id != turn:
                raise Rejected(404)
            mount.web_turns = {k:v for k,v in mount.web_turns.items() if v[0]>now or v[2].locked()}
            state = mount.web_turns.get(turn) if not ui_catalog else None
            if state is None:
                slot_limit = 1 if private_job else 16
                live_turns = sum(
                    item[0] > now or item[2].locked()
                    for group in (self.mounts, self.wechat_authorities)
                    for authority in group.values()
                    if not authority.revoked and authority.expires > now
                    for item in authority.web_turns.values()
                )
                if not ui_catalog and (already_pinned or len(mount.web_turns)>=slot_limit or live_turns>=128):
                    raise Rejected(429)
                state = [now+120, threading.Event(), asyncio.Lock(), None, None]
                if not ui_catalog: mount.web_turns[turn] = state
                if private_job: mount.web_turn_id = turn
            _, cancel, lock, *_ = state
            if lock.locked() or len(self.web_workers)>=8: raise Rejected(429)
            async with lock:
                if not self._live(mount) or cancel.is_set(): raise Rejected(401)
                if len(self.web_workers)>=8: raise Rejected(429)
                def run():
                    slot = 4 if library else 3
                    if state[slot] is None:
                        if library:
                            state[slot] = factory(account,turn,cancel,surface='wechat' if private_job else 'bot')
                        else:
                            state[slot] = factory(account,turn,cancel)
                    session = state[slot]
                    if library:
                        return session.catalog() if action=='library_catalog' else session.execute(params['name'],args)
                    return session.search_web(args) if action=='web_search' else session.read_web_page(args)
                worker = asyncio.create_task(asyncio.to_thread(run))
                self.web_workers.add(worker)
                worker.add_done_callback(self.web_workers.discard)
                disconnected = asyncio.create_task(receive())
                revoked = asyncio.create_task(mount.revoked_event.wait())
                try:
                    await asyncio.wait({worker,disconnected,revoked},return_when=asyncio.FIRST_COMPLETED,timeout=36)
                    if not self._live(mount) or revoked.done(): raise Rejected(401)
                    if disconnected.done() and disconnected.result().get('type')=='http.disconnect': raise Rejected(499)
                    if not worker.done(): raise Rejected(504)
                    try: result = worker.result()
                    except (OSError,RuntimeError,ValueError): raise Rejected(502) from None
                    if (library or isinstance(mount, _WechatModelAuthority)) and not await self._valid(mount):
                        raise Rejected(401)
                    raw = json.dumps(result,ensure_ascii=False).encode()
                    if len(raw)>60000: raise Rejected(502)
                    await self.reply(send,200,raw,[(b'content-type',b'application/json'),(b'cache-control',b'no-store')])
                finally:
                    disconnected.cancel()
                    revoked.cancel()
                    if not worker.done():
                        cancel.set()
                        await asyncio.gather(asyncio.shield(worker),return_exceptions=True)

    async def _workspace_api(self, scope, receive, send, mount, path):
        async with asyncio.timeout(WORKSPACE_API_TIMEOUT) as deadline:
            body=await self._body(receive,16*1024*1024)
            incoming=dict(scope['headers'])
            self.client_actions.bind_message(mount,scope['method'],path,body)
            receipt = None
            if self.interaction_archive is not None and self.interaction_archive.enabled(mount.binding, scope['method'], path):
                receipt = await asyncio.to_thread(self.interaction_archive.receive, mount.binding, scope['method'], path, body)
            capability = self._memory_capability(mount, scope['method'], path, body)
            memory = self.memory_reads.get(capability)
            envelope = self._workspace_envelope(mount.binding, capability, scope['method'], path,
                {k.decode(): incoming[k].decode('latin1') for k in (b'content-type', b'accept') if k in incoming}, body, receipt)
            connection=_UnixHTTP(mount.binding.socket_path, timeout=WORKSPACE_API_TIMEOUT)
            response, wire = None, None
            def stop():
                if wire is not None:
                    with suppress(OSError): wire.shutdown(socket.SHUT_RDWR)
                abort(connection)
                if response is not None: response.close()
            def start():
                nonlocal response, wire
                connection.request('POST','/workspace-api',envelope,{'Content-Type':'application/json'})
                wire = connection.sock
                response=connection.getresponse();return response
            try:
                response=await self._guarded(asyncio.to_thread(start),mount,stop)
                if receipt:
                    await asyncio.to_thread(self.interaction_archive.transport, receipt, response.status)
                content=response.getheader('Content-Type','application/octet-stream')
                await self._guarded(send({'type':'http.response.start','status':response.status,'headers':[(b'content-type',content.encode()),(b'cache-control',b'no-store')]}),mount,stop)
                dispatch_reply = bytearray() if (receipt or memory) and response.status < 400 else None
                while True:
                    chunk=await self._guarded(asyncio.to_thread(response.read1,65536),mount,stop)
                    if not chunk:break
                    if dispatch_reply is not None:
                        if len(dispatch_reply) + len(chunk) <= 65536:
                            dispatch_reply.extend(chunk)
                        else:
                            dispatch_reply = None
                    await self._guarded(send({'type':'http.response.body','body':chunk,'more_body':True}),mount,stop)
                if memory is not None:
                    try: accepted = json.loads(dispatch_reply) if dispatch_reply is not None else {}
                    except (ValueError, UnicodeError): accepted = {}
                    if not isinstance(accepted, dict) or accepted.get('ok') is not True:
                        memory.cancel.set()
                if receipt and dispatch_reply is not None:
                    await asyncio.to_thread(self.interaction_archive.dispatch_response, receipt, dispatch_reply)
                await self._guarded(send({'type':'http.response.body','body':b'','more_body':False}),mount,stop)
            except (Rejected, asyncio.CancelledError, OSError, http.client.HTTPException) as error:
                if memory is not None: memory.cancel.set()
                if receipt:
                    if deadline.expired() or isinstance(error, TimeoutError):
                        reason = 'timeout'
                    elif isinstance(error, asyncio.CancelledError) or isinstance(error, Rejected) and error.status in (401, 499):
                        reason = 'cancelled'
                    else:
                        reason = 'delivery_unknown'
                    await asyncio.to_thread(self.interaction_archive.transport, receipt, None, reason)
                raise
            finally:
                if memory is not None and (response is None or response.status >= 400):
                    memory.cancel.set()
                stop()

    async def __call__(self, scope, receive, send):
        path = scope.get('path', '')
        match = re.fullmatch(r'/api/v1/hosted-plugins/([a-zA-Z0-9_-]+)/workspace-session(?:/([a-f0-9]{48}))?', path)
        data = re.fullmatch(r'/api/v1/hosted-plugins/([a-zA-Z0-9_-]+)/workspace/([a-f0-9]{48})/(.*)', path)
        model_route = re.fullmatch(r'/api/v1/hosted-plugins/([a-zA-Z0-9_-]+)/workspace-model/(prepare|stream|cancel|memory_read|interaction_event|external_grant_create|external_grant_rebind|external_grant_revoke|external_grant_migrate|external_run_begin|external_run_check|external_run_cancel|external_run_finish|wechat_list|wechat_start|wechat_status|wechat_cancel|wechat_disconnect|wechat_poll|wechat_next|wechat_reply|wechat_session|wechat_admit|im_list|im_start|im_disconnect|im_poll|im_next|im_reply|im_session|im_admit|web_search|web_read|library_catalog|library_invoke|computer_catalog|computer_execute)', path)
        client_route = re.fullmatch(r'/api/v1/hosted-plugins/([a-zA-Z0-9_-]+)/workspace-session/([a-f0-9]{48})/client-actions',path)
        if not match and not data and not model_route and not client_route: return False
        if scope['type'] not in ('http', 'websocket'): return False
        # Observe only the existing generic workspace API proxy, not static assets.
        proxy_api = (data is not None and scope['type'] == 'http'
                     and (data.group(3) == 'api' or data.group(3).startswith('api/')))
        diagnostic = (_PostDiagnostic() if (match and scope.get('method') == 'POST') or proxy_api else None)
        diagnostic_context = _post_diagnostic.set(diagnostic)
        if proxy_api:
            diagnostic.proxy_request = True
            with suppress(Exception): diagnostic.mark('proxy_received')
        started = False
        async def safe_send(message):
            nonlocal started
            if message['type'] in ('http.response.start', 'websocket.accept'): started = True
            await send(message)
        try:
            if client_route:
                if scope['type']!='http' or scope['method']!='POST':raise Rejected(405)
                plugin,mid=client_route.groups()
                mount=self.mounts.get(mid)
                if not mount or mount.binding.plugin_id!=plugin:raise Rejected(404)
                headers=self._source(scope,required=True,entry_origin=mount.entry_origin)
                bearer=headers.get(b'authorization',b'').decode('latin1')
                if not secrets.compare_digest(bearer,'Bearer '+mount.token) or not await self._valid(mount):raise Rejected(401)
                try:
                    payload=json.loads(await self._body(receive,32000))
                    result=await self.client_actions.browser(mount,payload)
                except ClientActionRejected as error:raise Rejected(error.status) from None
                except (PermissionError,ValueError):raise Rejected(403) from None
                await self.reply(safe_send,200,json.dumps(result,ensure_ascii=False).encode(),[(b'content-type',b'application/json')])
                return True
            if model_route:
                await self._model_request(scope, receive, safe_send, *model_route.groups())
                return True
            if match:
                if scope['type'] != 'http': raise Rejected(404)
                entry_origin = self._entry_origin(scope, self._entry_headers(scope))
                headers = self._source(scope, required=True, entry_origin=entry_origin)
                plugin, mid = match.groups()
                bearer = headers.get(b'authorization', b'').decode('latin1')
                if not bearer.startswith('Bearer ') or not bearer[7:]: raise Rejected(401)
                token = bearer[7:]; account = await self._actor(token, plugin)
                if scope['method'] == 'DELETE' and mid:
                    mount = self.mounts.get(mid)
                    if (not mount or mount.binding.plugin_id != plugin
                            or not secrets.compare_digest(mount.token, token)): raise Rejected(404)
                    self._source(scope, required=True, entry_origin=mount.entry_origin)
                    mount.revoked = True; mount.revoked_event.set(); self.mounts.pop(mid, None)
                    self.client_actions.forget(mount)
                    await self.reply(safe_send, 200, b'{"revoked":true}', [(b'content-type', b'application/json')]); return True
                if scope['method'] != 'POST' or mid: raise Rejected(405)
                try: payload = json.loads(await self._body(receive, 4096) or b'{}')
                except (ValueError, UnicodeDecodeError): raise Rejected(400) from None
                if payload != {}: raise Rejected(400)
                binding = self.bindings.get((plugin, account['tenant_id'], account['account_id']))
                if not binding: raise Rejected(404)
                if self.closed: raise Rejected(503)
                for old_id, old in list(self.mounts.items()):
                    if old.revoked or old.expires <= time.monotonic():
                        self.mounts.pop(old_id, None)
                        self.client_actions.forget(old)
                if len(self.mounts) >= 256: raise Rejected(429)
                mount = Mount(binding, token, secrets.token_hex(32), time.monotonic() + self.ttl,
                              entry_origin=entry_origin)
                async with self._active(mount):
                    if diagnostic: diagnostic.mark('bootstrap_start')
                    await self._jar(mount)
                    if diagnostic: diagnostic.mark('bootstrap_end')
                    if not await self._valid(mount, phase='final'): raise Rejected(401)
                if not self._live(mount): raise Rejected(401)
                mid = secrets.token_hex(24); self.mounts[mid] = mount
                prefix = f'/api/v1/hosted-plugins/{plugin}/workspace/{mid}/'
                cookie = f'wg_{mid}={mount.cookie}; Path={prefix}; HttpOnly; SameSite=Strict; Max-Age={int(self.ttl)}'
                if urlsplit(entry_origin).scheme == 'https': cookie += '; Secure'
                await self.reply(safe_send, 201, json.dumps({'mount_id': mid, 'url': prefix, **({'client_action_key': self.client_actions.page(mount).key} if self.client_actions.factory is not None else {})}).encode(),
                                 [(b'content-type', b'application/json'), (b'set-cookie', cookie.encode())])
                return True
            plugin, mid, relative = data.groups()
            mount = self.mounts.get(mid)
            if not mount or mount.binding.plugin_id != plugin: raise Rejected(404)
            headers = self._source(scope,
                required=scope['type'] == 'websocket' or scope.get('method') not in ('GET', 'HEAD'),
                entry_origin=mount.entry_origin)
            if diagnostic:
                with suppress(Exception): diagnostic.mark('proxy_mount_found')
            cookies = SimpleCookie(); cookies.load(headers.get(b'cookie', b'').decode('latin1'))
            cookie = cookies.get('wg_' + mid)
            if not cookie or not secrets.compare_digest(cookie.value, mount.cookie): raise Rejected(401)
            if diagnostic:
                with suppress(Exception): diagnostic.mark('proxy_cookie_verified')
            if not await self._valid(mount):
                self.mounts.pop(mid, None); raise Rejected(401)
            raw = scope.get('raw_path', path.encode()).decode('ascii')
            decoded = unquote(unquote(relative))
            if ('\\' in decoded or decoded.startswith('/') or any(x in ('.', '..') for x in decoded.split('/'))
                    or '%2f' in raw.lower() or '%5c' in raw.lower() or any(ord(x) < 32 for x in decoded)):
                raise Rejected(400)
            query = scope.get('query_string', b'').decode('ascii')
            if any(x in query.lower() for x in ('token=', 'login=', 'auth=')): raise Rejected(400)
            upstream_path = '/' + relative + ('?' + query if query else '')
            async with self._active(mount):
                if scope['type'] == 'websocket':
                    await self._websocket(scope, receive, safe_send, mount, upstream_path)
                elif self.models is not None and (relative == 'api' or relative.startswith('api/')):
                    await self._workspace_api(scope, receive, safe_send, mount, upstream_path)
                else:
                    await self._http(scope, receive, safe_send, mount, upstream_path)
        except (Rejected, ValueError, OSError, http.client.HTTPException, TimeoutError) as error:
            if not started:
                if scope['type'] == 'websocket': await send({'type': 'websocket.close', 'code': 1008})
                else: await self.reply(send, error.status if isinstance(error, Rejected) else 502)
            elif scope['type'] == 'http':
                with suppress(TimeoutError):
                    await asyncio.wait_for(send({'type': 'http.response.body', 'body': b'', 'more_body': False}), 0.2)
            if diagnostic: diagnostic.fail(error.status if isinstance(error, Rejected) else 502)
        finally:
            _post_diagnostic.reset(diagnostic_context)
        return True

    async def _http(self, scope, receive, send, mount, path):
        binding = mount.binding; parsed = urlsplit(binding.upstream)
        connection = http.client.HTTPConnection(parsed.hostname, parsed.port, timeout=0.8)
        jar = await self._jar(mount)
        body = await self._guarded(self._body(receive, 16 * 1024 * 1024), mount)
        headers = {'Host': parsed.netloc, 'Origin': binding.upstream, 'Referer': binding.upstream + '/',
                   'Cookie': jar.header(binding.upstream + path), 'Accept-Encoding': 'identity'}
        incoming = dict(scope['headers'])
        for name in (b'content-type', b'accept', b'range', b'if-none-match', b'if-modified-since'):
            if name in incoming: headers[name.decode()] = incoming[name].decode('latin1')
        response, wire = None, None
        def stop():
            # HTTP/1.0 detaches connection.sock while the response still owns a
            # makefile reference. Keep the transport to abort an in-flight read.
            if wire is not None:
                with suppress(OSError): wire.shutdown(socket.SHUT_RDWR)
            abort(connection)
            if response is not None: response.close()
        def begin():
            nonlocal response, wire
            connection.request(scope['method'], path, body, headers)
            wire = connection.sock
            response = connection.getresponse()
            jar.update(response, binding.upstream + path)
            return response
        try:
            response = await self._guarded(asyncio.to_thread(begin), mount, stop)
            output = []
            location = response.getheader('Location')
            if 300 <= response.status < 400 and location:
                p = urlsplit(location)
                if p.scheme or p.netloc or not p.path.startswith('/') or p.query or p.fragment or '..' in p.path.split('/'):
                    raise Rejected()
                prefix = scope['path'].split('/workspace/', 1)[0] + '/workspace/' + scope['path'].split('/workspace/', 1)[1].split('/', 1)[0]
                output.append((b'location', (prefix + location).encode()))
            for name in ('Content-Type', 'Content-Encoding', 'ETag', 'Last-Modified', 'Content-Range', 'Accept-Ranges'):
                value = response.getheader(name)
                if value is not None: output.append((name.lower().encode(), value.encode('latin1')))
            await self._guarded(send({'type': 'http.response.start', 'status': response.status,
                                     'headers': output + [(b'cache-control', b'no-store')]}), mount, stop)
            while scope['method'] != 'HEAD':
                chunk = await self._guarded(asyncio.to_thread(response.read1, 65536), mount, stop)
                if not chunk: break
                await self._guarded(send({'type': 'http.response.body', 'body': chunk, 'more_body': True}), mount, stop)
            await self._guarded(send({'type': 'http.response.body', 'body': b'', 'more_body': False}), mount, stop)
        finally: stop()

    async def _websocket(self, scope, receive, send, mount, path):
        from websockets.asyncio.client import connect
        # Only browser-visible protocol values are forwarded, never credentials.
        protocols = scope.get('subprotocols', [])
        if any(not re.fullmatch(r'[a-zA-Z0-9_.-]{1,80}', p) for p in protocols): raise Rejected(400)
        binding = mount.binding; jar = await self._jar(mount)
        url = 'ws' + binding.upstream[4:] + path
        class NoRedirect(connect):
            def process_redirect(self, exc):
                return Rejected()
        connector = NoRedirect(url, origin=binding.upstream, additional_headers={'Cookie': jar.header(binding.upstream + path)},
                            subprotocols=protocols or None, open_timeout=0.8, close_timeout=0.2, max_size=16 * 1024 * 1024,
                            proxy=None)
        upstream = await self._guarded(connector, mount, abandon=lambda ws: ws.close(code=1001))
        self.sockets.add(upstream)
        async def outbound():
            while True:
                event = await receive()
                if event['type'] == 'websocket.disconnect': return
                if event['type'] != 'websocket.receive': continue
                await upstream.send(event.get('text') if event.get('text') is not None else event.get('bytes', b''))
        async def inbound():
            async for value in upstream:
                await send({'type': 'websocket.send', 'text' if isinstance(value, str) else 'bytes': value})
        pumps = []
        accepted = False
        try:
            if not await self._valid(mount): raise Rejected(401)
            first = await self._guarded(receive(), mount)
            if first['type'] != 'websocket.connect': raise Rejected(400)
            async def accept():
                nonlocal accepted
                accepted = True
                await send({'type': 'websocket.accept', 'subprotocol': upstream.subprotocol})
            await self._guarded(accept(), mount)
            pumps = [asyncio.create_task(outbound()), asyncio.create_task(inbound())]
            await self._guarded(asyncio.wait(pumps, return_when=asyncio.FIRST_COMPLETED), mount)
        finally:
            for task in pumps: task.cancel()
            await asyncio.gather(*pumps, return_exceptions=True)
            try: await upstream.close(code=1000)
            finally: self.sockets.discard(upstream)
            if accepted:
                await asyncio.wait_for(send({'type': 'websocket.close', 'code': 1000 if self._live(mount) else 1008}), 0.2)

    async def close(self):
        self.closed = True
        self.client_actions.close()
        for cancelled in tuple(self.admission_jobs.values()): cancelled.set()
        await asyncio.gather(*(queue.close() for queue in (*self.admissions.values(), self.unbound_admission)))
        for mount in (*self.mounts.values(), *self.wechat_authorities.values()):
            mount.revoked = True
            mount.revoked_event.set()
        self.mounts.clear()
        for grant in self.memory_reads.values(): grant.cancel.set()
        self.memory_reads.clear()
        turns = list(self.model_jobs.values())
        comparisons = tuple(self.comparison_scopes.values())
        for comparison in comparisons: comparison.stop()
        for turn in turns: turn.cancelled.set()
        if turns: await asyncio.gather(*(asyncio.shield(turn.task) for turn in turns), return_exceptions=True)
        if comparisons: await asyncio.gather(*(asyncio.shield(turn.task) for turn in comparisons), return_exceptions=True)
        self.model_nonces.clear()
        await asyncio.gather(*(ws.close(code=1001) for ws in tuple(self.sockets)), return_exceptions=True)
        self.sockets.clear()
        if self.inflight: await asyncio.wait(tuple(self.inflight), timeout=1)
        for watcher in tuple(self.watchers): watcher.cancel()
        await asyncio.gather(*tuple(self.watchers), return_exceptions=True)
        if self.admission_jobs: await asyncio.wait(tuple(self.admission_jobs), timeout=0.2)
        self.jars.clear(); self.locks.clear(); self.background_authorities.clear(); self.wechat_authorities.clear(); self.im_authorities.clear()
        if self.im_channels is not None:
            await asyncio.to_thread(self.im_channels.close)


class WorkspaceMiddleware:
    def __init__(self, app, gateway): self.app, self.gateway = app, gateway
    async def __call__(self, scope, receive, send):
        if await self.gateway(scope, receive, send):
            return
        if scope['type'] == 'http' and self.gateway.memory_lookup is not None:
            loop = asyncio.get_running_loop()
            def lookup(account, bot, query, *, check_only=False):
                headers = self.gateway._entry_headers(scope)
                bearer = headers.get(b'authorization', b'').decode('latin1')
                if not bearer.startswith('Bearer '): raise Rejected(401)
                future = asyncio.run_coroutine_threadsafe(
                    self.gateway.read_workspace_memory(bearer[7:], account, bot, query, check_only=check_only), loop)
                try: return future.result(timeout=14)
                finally:
                    if not future.done(): future.cancel()
            scope.setdefault('state', {})['workspace_memory_lookup'] = lookup
        await self.app(scope, receive, send)


def compose_workspace_gateway(app, *, resolve_account, authorize, environ, models=None, background=None,
                              background_on_start=None, account_lookup=None, wechat=None, im_channels=None,
                              web_search_session=None, library_session=None, client_action_session=None, interaction_archive=None, memory_lookup=None):
    """Root composition only; disabled until a trusted exact deployment is supplied."""
    filename = environ.get('DSH_WORKSPACE_BINDINGS')
    if not filename: return None
    if background is not None and background_on_start is not None:
        raise ValueError('workspace_background_supplied_twice')
    bindings = load_bindings(filename)
    workers = environ.get('WEB_CONCURRENCY', environ.get('UVICORN_WORKERS', '1'))
    gateway = WorkspaceGateway(bindings, resolve_account=resolve_account, authorize=authorize,
                               public_origin=environ['DSH_WORKSPACE_PUBLIC_ORIGIN'], workers=workers, models=models, background=background, account_lookup=account_lookup, wechat=wechat, im_channels=im_channels, web_search_session=web_search_session, library_session=library_session, client_action_session=client_action_session, interaction_archive=interaction_archive, memory_lookup=memory_lookup)
    def bind_background(provider):
        # Rebind the verified deployment pairs before publishing this generation.
        for binding in bindings:
            provider.external_rebind_instance(plugin_id=binding.plugin_id,workspace_instance_id=binding.instance_id,
                expected_identity=(binding.tenant_id,binding.account_id))
        gateway.background = provider

    if background is not None:
        bind_background(background)
    app.add_middleware(WorkspaceMiddleware, gateway=gateway)
    previous = app.router.lifespan_context
    @asynccontextmanager
    async def lifespan(application):
        async with previous(application):
            try:
                # The inner lifespan has now started the managed providers.
                if background_on_start is not None and bindings:
                    provider = background_on_start()
                    if provider is not None:
                        await asyncio.to_thread(bind_background, provider)
                yield
            finally:
                try:
                    await gateway.close()
                finally:
                    if background_on_start is not None:
                        gateway.background = None
    app.router.lifespan_context = lifespan
    app.state.workspace_gateway = gateway
    return gateway


def create_workspace_authorizer(host, platform_authorize, business_authorize):
    """Live platform + business grant + consumer's declared minimal admission.

    Polls return one boolean, never full status/assets, model calls or chat state.
    """
    from .adapters import principal_from_account
    def check(account, plugin, cancel_event=None):
        _diagnostic_mark('authorize_thread_start')
        if not isinstance(account, dict) or '_client_access' in account: return False
        try:
            manifest = host.get_manifest(plugin)
            _diagnostic_mark('manifest_end')
            if not manifest: return False
        # host.call performs current native admission (state, dependencies,
        # principal and instance generation). A global status inventory here
        # repeats that check and can exhaust this request's bounded deadline.
            principal = principal_from_account(account)
            _diagnostic_mark('platform_start')
            platform_authorize(principal, plugin, 'invoke')
            _diagnostic_mark('platform_end')
            _diagnostic_mark('business_start')
            business_authorize(account, plugin, manifest.metadata)
            _diagnostic_mark('business_end')
            declaration = manifest.metadata.get('hosting', {}).get('workspace', {})
            action = declaration.get('admit_action')
            if not isinstance(action, str) or not re.fullmatch(r'[a-z][a-z0-9_]{0,63}', action): return False
            kwargs = {'cancel_event': cancel_event} if cancel_event is not None else {}
            _diagnostic_mark('host_call_start')
            try: result = host.call(plugin, 'invoke', {'action': action}, principal, **kwargs)
            finally: _diagnostic_mark('host_call_end')
            return (isinstance(result, dict) and result.get('ok') is True
                    and isinstance(result.get('result'), dict) and result['result'].get('admitted') is True)
        except Exception:
            _diagnostic_mark('authorize_denied')
            return False
        finally:
            _diagnostic_mark('authorize_thread_end')
    async def authorize(account, plugin, cancel_event=None):
        _diagnostic_mark('authorize_thread_submitted')
        return await asyncio.to_thread(check, account, plugin, cancel_event)
    return authorize
