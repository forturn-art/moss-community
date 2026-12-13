"""Small owner-only process supervisor; bounded recovery, no system daemon."""
from __future__ import annotations

from dataclasses import dataclass, field
from contextlib import nullcontext
import os
import json
import logging
from pathlib import Path
import signal
import socket
import subprocess
import threading
import time
from urllib.parse import urlsplit
from urllib.request import Request, build_opener, ProxyHandler, HTTPRedirectHandler


class ProcessError(RuntimeError):
    pass


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def free_port():
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        return sock.getsockname()[1]


@dataclass
class ProcessHandle:
    key: str
    command: tuple
    cwd: Path
    env: dict = field(repr=False)
    health_url: str
    ready_timeout: float
    max_restarts: int
    health_headers: dict = field(default_factory=dict, repr=False)
    health_identity: str | None = field(default=None, repr=False)
    process: subprocess.Popen | None = field(default=None, repr=False)
    state: str = 'starting'
    restarts: int = 0
    retry_at: float = 0
    failed_health: int = 0
    error: str | None = None
    pipe: bool = False
    parent_lifetime: bool = False
    lifetime_writer: int | None = field(default=None, repr=False)
    inherit_environment: bool = True
    exact_env: bool = False
    cancel_event: object = field(default=None,repr=False)
    deadline: float = float('inf')
    stop_event: threading.Event = field(default_factory=threading.Event,repr=False)
    launch_lock: object = field(default_factory=threading.RLock,repr=False)
    connection: dict = field(default_factory=dict,repr=False)
    work_root: Path | None = field(default=None,repr=False)
    log_readers: list = field(default_factory=list, repr=False)


class ProcessSupervisor:
    def __init__(self, *, backoff_seconds=2):
        self.handles = {}
        self.backoff_seconds = backoff_seconds
        self._lock = threading.RLock()
        self._closed = False
        self._cancel_startup = threading.Event()
        self._http = build_opener(ProxyHandler({}), _NoRedirect())

    @staticmethod
    def _endpoint(url):
        parts = urlsplit(url)
        if (parts.scheme != 'http' or parts.hostname != '127.0.0.1' or not parts.port
                or parts.username or parts.password or parts.query or parts.fragment):
            raise ProcessError('invalid_local_health_url')
        return parts.hostname, parts.port

    def _healthy(self, item):
        if item.pipe:
            return item.process is not None and item.process.poll() is None
        try:
            with self._http.open(Request(item.health_url, headers=item.health_headers), timeout=max(.001,min(2,item.deadline-time.monotonic()))) as response:
                if response.status != 200:
                    return False
                if item.health_identity is None:
                    return True
                raw = response.read(4097)
                return len(raw) <= 4096 and json.loads(raw).get('instance_id') == item.health_identity and (not item.exact_env or json.loads(raw).get('state')=='ready')
        except Exception:
            return False

    @staticmethod
    def _capture_stderr(item):
        """Drain bounded chunks; copy only the bridge's finite public error codes."""
        stream = item.process.stderr
        allowed = {'MISSING_CREDENTIAL', 'INVALID_CREDENTIAL', 'AUTH', 'NO_ADAPTER',
            'EXTERNAL_CONFIG', 'NATIVE_FAILURE', 'STARTUP_TIMEOUT', 'UNCAUGHT_FAILURE',
            'UNHANDLED_FAILURE', 'RATE_LIMIT', 'QUOTA_EXCEEDED', 'TIMEOUT', 'TRANSPORT',
            'INVALID_REQUEST', 'SERVER', 'ABORTED'}
        def drain():
            unclassified = 0
            try:
                for raw in iter(lambda: stream.readline(4096), b''):
                    try: value = json.loads(raw)
                    except (ValueError, UnicodeError): value = None
                    code = value.get('code') if isinstance(value, dict) else None
                    if isinstance(code, str) and code in allowed:
                        logging.getLogger(__name__).warning('child_error plugin=%s pid=%s code=%s',
                            item.key, item.process.pid, code)
                    else: unclassified += len(raw)
            except (OSError, ValueError):
                pass  # The owner may close a stream while tearing down its process.
            finally:
                if unclassified:
                    logging.getLogger(__name__).warning('child_stderr_unclassified plugin=%s bytes=%s',
                        item.key, unclassified)
        reader = threading.Thread(target=drain, name='plugin-stderr', daemon=True)
        item.log_readers.append(reader)
        reader.start()

    def _launch(self, item):
        host, port = self._endpoint(item.health_url)
        with socket.socket() as probe:
            probe.settimeout(.2)
            if probe.connect_ex((host, port)) == 0:
                raise ProcessError('service_port_occupied')
        item.state, item.error = 'starting', None
        with item.launch_lock:
            if item.stop_event.is_set() or item.cancel_event is not None and item.cancel_event.is_set():raise ProcessError('request_cancelled')
            if time.monotonic()>=item.deadline:raise ProcessError('request_timeout')
            environment = dict(item.env) if item.exact_env or not item.inherit_environment else {**os.environ, **item.env}
            environment.pop('DSH_OWNED_PARENT_FD', None)
            reader = writer = None
            try:
                if item.parent_lifetime:
                    reader, writer = os.pipe()
                    environment['DSH_OWNED_PARENT_FD'] = str(reader)
                item.process = subprocess.Popen(item.command, cwd=item.cwd,
                    env=environment, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                    stderr=subprocess.PIPE, start_new_session=True,
                    pass_fds=(() if reader is None else (reader,)))
                item.lifetime_writer = writer
                writer = None
                self._capture_stderr(item)
            finally:
                if reader is not None: os.close(reader)
                if writer is not None: os.close(writer)
        deadline = min(item.deadline,time.monotonic() + item.ready_timeout)
        while time.monotonic() < deadline:
            if self._closed or self._cancel_startup.is_set() or item.stop_event.is_set() or (item.cancel_event is not None and item.cancel_event.is_set()) or item.process.poll() is not None:
                break
            if self._healthy(item):
                # Reject a launcher that exits immediately after failing to bind.
                time.sleep(.1)
                if item.process.poll() is None:
                    item.state, item.failed_health = 'ready', 0
                    return
                break
            time.sleep(.1)
        exit_code = item.process.poll()
        self._terminate(item)
        logging.getLogger(__name__).warning('child_start_failed plugin=%s exit=%s stage=readiness', item.key, exit_code)
        raise ProcessError('request_cancelled' if item.stop_event.is_set() or item.cancel_event is not None and item.cancel_event.is_set() else 'request_timeout' if time.monotonic()>=item.deadline else 'service_not_ready')

    def ensure(self, key, command, cwd, env, health_url, ready_timeout=120, max_restarts=3, health_headers=None, health_identity=None, *, parent_lifetime=False, inherit_environment=True):
        if type(inherit_environment) is not bool:
            raise ProcessError('invalid_process_spec')
        if type(parent_lifetime) is not bool:
            raise ProcessError('invalid_parent_lifetime')
        if not isinstance(key, str) or not key or not isinstance(command, (tuple, list)) or not command:
            raise ProcessError('invalid_process_spec')
        if not 0 < ready_timeout <= 1800 or not 0 <= max_restarts <= 10:
            raise ProcessError('invalid_process_limits')
        self._endpoint(health_url)
        with self._lock:
            if self._closed or self._cancel_startup.is_set():
                raise ProcessError('supervisor_closed')
            old = self.handles.get(key)
            if old:
                if (tuple(command), Path(cwd).resolve(), dict(env), health_url, dict(health_headers or {}), health_identity, parent_lifetime, inherit_environment) != (old.command, old.cwd, old.env, old.health_url, old.health_headers, old.health_identity, old.parent_lifetime, old.inherit_environment):
                    raise ProcessError('conflicting_process_spec')
                if old.state in ('starting', 'ready', 'retry'):
                    return old
                raise ProcessError('explicit_recovery_required')
            item = ProcessHandle(key, tuple(command), Path(cwd).resolve(), dict(env), health_url,
                                 float(ready_timeout), int(max_restarts), dict(health_headers or {}), health_identity,
                                 parent_lifetime=parent_lifetime, inherit_environment=inherit_environment)
            self.handles[key] = item
            try:
                self._launch(item)
            except Exception as exc:
                item.state = 'retry' if item.max_restarts and not self._cancel_startup.is_set() else 'failed'
                item.error = str(exc) if isinstance(exc, ProcessError) else 'process_start_failed'
                item.retry_at = time.monotonic() + self.backoff_seconds
                raise ProcessError(item.error) from None
            return item

    def ensure_fixed(self,key,command,cwd,env,health_url,*,ready_timeout,max_restarts,
                     health_headers,health_identity,cancel_event,deadline,connection,work_root):
        """Trusted static-spec adapter only; startup never holds the global lock."""
        self._endpoint(health_url)
        item=ProcessHandle(key,tuple(command),Path(cwd).resolve(),dict(env),health_url,
            ready_timeout,max_restarts,dict(health_headers),health_identity,exact_env=True,
            cancel_event=cancel_event,deadline=deadline,connection=connection,work_root=work_root)
        with self._lock:
            if self._closed or self._cancel_startup.is_set():raise ProcessError('supervisor_closed')
            if key in self.handles:raise ProcessError('conflicting_process_spec')
            self.handles[key]=item
        try:self._launch(item)
        except BaseException:
            item.state='failed'
            self._terminate(item)
            raise
        return item

    def ensure_pipe(self, key, command, cwd, env):
        """Exclusive parent/worker channel; never autorestart an interrupted write."""
        with self._lock:
            if self._closed or self._cancel_startup.is_set():
                raise ProcessError('supervisor_closed')
            if key in self.handles:
                raise ProcessError('explicit_recovery_required')
            item = ProcessHandle(key, tuple(command), Path(cwd).resolve(), dict(env), '', 30, 0, pipe=True)
            self.handles[key] = item
            try:
                item.process = subprocess.Popen(item.command, cwd=item.cwd, env=item.env,
                    stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                    start_new_session=True, bufsize=0)
                self._capture_stderr(item)
            except Exception:
                self.handles.pop(key)
                raise ProcessError('process_start_failed') from None
            return item

    @staticmethod
    def _terminate(item):
        with getattr(item,'launch_lock',nullcontext()):
            proc = item.process
            writer = getattr(item, 'lifetime_writer', None)
            item.lifetime_writer = None
        if writer is not None:
            os.close(writer)
        if not proc:
            return
        # Reap a crashed root before signaling its group (macOS may reject
        # signals to a zombie group). Still kill surviving children below.
        proc.poll()
        # Kill this process group only, including children left by a crashed root.
        try:
            os.killpg(proc.pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            pass
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        proc.wait(timeout=5)
        for reader in getattr(item, 'log_readers', ()):
            reader.join(timeout=1)
        if hasattr(item, 'log_readers'): item.log_readers.clear()
        for stream in (proc.stdin, proc.stdout, proc.stderr):
            if stream is not None:
                stream.close()

    def tick(self):
        with self._lock:
            if self._closed or self._cancel_startup.is_set():
                return
            for item in self.handles.values():
                if item.exact_env or item.state in ('failed', 'stopped', 'starting'):
                    continue
                if item.state == 'ready':
                    alive = item.process is not None and item.process.poll() is None
                    item.failed_health = 0 if alive and self._healthy(item) else item.failed_health + 1
                    if alive and item.failed_health < 3:
                        continue
                    logging.getLogger(__name__).warning('child_runtime_failed plugin=%s exit=%s stage=health',
                        item.key, item.process.poll() if item.process is not None else None)
                    self._terminate(item)
                    if item.restarts >= item.max_restarts:
                        item.state, item.error = 'failed', 'restart_budget_exhausted'
                        continue
                    item.state, item.error = 'retry', 'service_unavailable'
                    item.retry_at = time.monotonic() + min(60, self.backoff_seconds * 2 ** item.restarts)
                if item.state == 'retry' and time.monotonic() >= item.retry_at:
                    item.restarts += 1
                    try:
                        self._launch(item)
                    except Exception:
                        item.state = 'failed' if item.restarts >= item.max_restarts else 'retry'
                        item.error = 'restart_budget_exhausted' if item.state == 'failed' else 'service_unavailable'
                        item.retry_at = time.monotonic() + min(60, self.backoff_seconds * 2 ** item.restarts)

    def release_fixed(self,key,item):
        with self._lock:
            if item.state!='stopped' or item.process is not None and item.process.poll() is None:raise ProcessError('process_cleanup_pending')
            if self.handles.get(key) is item:self.handles.pop(key)

    def stop(self, key, *, retain=False, expected=None):
        with self._lock:
            item = self.handles.get(key)
            if expected is not None and item is not expected:return
            if item is not None:item.stop_event.set()
        if item is not None:
            self._terminate(item)
            item.state='stopped'
            with self._lock:
                if not retain and self.handles.get(key) is item:self.handles.pop(key)

    def status(self):
        return {key: {'state': item.state, 'restarts': item.restarts, 'error': item.error}
                for key, item in list(self.handles.items())}

    def close(self):
        self.cancel_startup()
        self._closed = True
        with self._lock:
            for key in reversed(list(self.handles)):
                self.stop(key)

    def cancel_startup(self):
        """Nonblocking signal, usable while ensure() owns its mutation lock."""
        self._cancel_startup.set()
