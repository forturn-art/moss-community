"""Platform-owned, read-only BrowserSkill cli-v0.3.0 adapter.

Never installs, upgrades, starts or stops the shared daemon. Browser bindings and
network restrictions must be prepared by the runtime owner, not model arguments.
"""
from __future__ import annotations
from dataclasses import dataclass
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timezone
from pathlib import Path
import hashlib
import ipaddress
import json
import logging
import math
import os
import re
import selectors
import subprocess
import threading
import time
import uuid
from urllib.parse import urlsplit

_log = logging.getLogger(__name__)

class BrowserSkillError(RuntimeError):
    pass


# Exact Chromium navigation failures, not arbitrary CLI/protocol messages.
# Proxy/TLS failures may require configuration changes; never call them transient.
_NAVIGATION_ERRORS = {
    'net::ERR_CONNECTION_CLOSED': 'browser_unavailable',
    'net::ERR_CONNECTION_RESET': 'browser_unavailable',
    'net::ERR_EMPTY_RESPONSE': 'browser_unavailable',
    'net::ERR_TIMED_OUT': 'browser_timeout',
    'net::ERR_CONNECTION_TIMED_OUT': 'browser_timeout',
    'net::ERR_TUNNEL_CONNECTION_FAILED': 'browser_proxy_failed',
    'net::ERR_PROXY_CONNECTION_FAILED': 'browser_proxy_failed',
    'net::ERR_CERT_DATE_INVALID': 'browser_tls_failed',
    'net::ERR_CERT_AUTHORITY_INVALID': 'browser_tls_failed',
    'net::ERR_CERT_COMMON_NAME_INVALID': 'browser_tls_failed',
    'net::ERR_SSL_PROTOCOL_ERROR': 'browser_tls_failed',
}

_browser_actor = ContextVar('trusted_browser_actor', default=None)

@contextmanager
def browser_principal_scope(principal):
    from .host import Principal, require_principal
    if not isinstance(principal, Principal): raise PermissionError('trusted_principal_required')
    require_principal(principal)
    token = _browser_actor.set(principal)
    try: yield
    finally: _browser_actor.reset(token)

def current_browser_principal(tenant, account):
    from .host import Principal
    principal = _browser_actor.get()
    if not isinstance(principal, Principal) or (principal.tenant_id, principal.account_id) != (tenant, account):
        raise PermissionError('trusted_principal_required')
    return principal

@dataclass(frozen=True)
class BrowserBinding:
    tenant_id: str
    account_id: str
    browser_id: str
    public_network_restricted: bool = False


def public_url(value):
    if not isinstance(value, str) or not value or len(value) > 4096 or any(ord(c) < 33 for c in value):
        raise BrowserSkillError('invalid_url')
    try:
        p = urlsplit(value)
        host = (p.hostname or '').lower().rstrip('.')
        if (p.scheme not in ('http', 'https') or not host or p.username or p.password
                or p.port not in (None, 80, 443) or '.' not in host and ':' not in host
                or host.endswith(('.localhost', '.local', '.internal')) or host == 'localhost'):
            raise ValueError()
        try:
            addr = ipaddress.ip_address(host)
        except ValueError:
            addr = None
        if addr is not None and not addr.is_global:
            raise ValueError()
    except ValueError:
        raise BrowserSkillError('invalid_url') from None
    return value


class BrowserSkillService:
    supports_cancellation = True
    """A host service shared through HostContext.services['browser_skill'].

    Uses a dedicated CLI HOME. The daemon's real BSK_HOME stays explicit; no
    inherited credentials, BSK control flags, skill directories or implicit starts.
    Uncertain session creation fails closed, because this pinned CLI release does
    not expose recovery ownership metadata. The runtime owner must reconcile it.
    """
    def __init__(self, executable, bsk_home, data_dir, *, bindings=(), timeout_seconds=25):
        self.executable = str(Path(executable).resolve())
        self.bsk_home = Path(bsk_home).resolve()
        self.data_dir = Path(data_dir).resolve()
        self.bindings = tuple(bindings)
        self.timeout = max(.1, min(25, float(timeout_seconds)))
        self._lock = threading.Lock()
        self._verified = False
        self._home = self.data_dir / 'cli-home'
        self._journal = self.data_dir / 'pending-session.json'
        self._closed = False
        self._stopping = threading.Event()
        self._idle_observer = None

    def start(self):
        if self._closed: raise BrowserSkillError('runtime_not_prepared')
        for binding in self.bindings:
            self._binding(binding.tenant_id, binding.account_id, binding.browser_id)
        self._drain()

    def for_owner(self):
        """Fresh lifecycle instance, preserving the explicit borrowed daemon/binding identity."""
        return BrowserSkillService(self.executable,self.bsk_home,self.data_dir,
                                   bindings=self.bindings,timeout_seconds=self.timeout)

    def observe_provider_idle(self, callback): self._idle_observer = callback

    def provider_activity(self): return int(self._lock.locked())

    def close(self):
        self._stopping.set()
        self._closed = True
        if not self._lock.acquire(blocking=False): raise BrowserSkillError('cleanup_required')
        try: self._drain()
        finally:
            self._lock.release()
            if self._idle_observer is not None: self._idle_observer()

    def health(self):
        prepared = not self._closed and Path(self.executable).is_file() and bool(self.bindings)
        try:
            for binding in self.bindings:
                self._binding(binding.tenant_id, binding.account_id, binding.browser_id)
        except BrowserSkillError:
            prepared = False
        return {'state': 'ready' if prepared else 'unconfigured',
                'cleanup_required': self._journal.exists(), 'provider': 'browserskill',
                'browser_connection': 'checked_per_call'}

    def _binding(self, tenant, account, browser):
        b = next((b for b in self.bindings if (b.tenant_id, b.account_id, b.browser_id) == (tenant, account, browser)), None)
        if b is None or not b.public_network_restricted:
            raise BrowserSkillError('runtime_not_prepared')
        # A browser may not be shared across tenant/account owners.
        if any(x.browser_id == browser and (x.tenant_id, x.account_id) != (tenant, account) for x in self.bindings):
            raise BrowserSkillError('runtime_not_prepared')
        return b

    def _run(self, args, *, cancel=None, raw=False, deadline=None):
        if cancel is not None and cancel.is_set():raise BrowserSkillError('cancelled')
        if deadline is not None and time.monotonic()>=deadline:raise BrowserSkillError('browser_timeout')
        if not Path(self.executable).is_file(): raise BrowserSkillError('runtime_not_prepared')
        self._home.mkdir(parents=True, exist_ok=True, mode=0o700)
        env = {k: os.environ[k] for k in ('PATH', 'LANG', 'LC_ALL', 'SYSTEMROOT') if k in os.environ}
        env.update(HOME=str(self._home), BSK_HOME=str(self.bsk_home), BSK_AUTO_START='0', BSK_AUTO_UPDATE='off', BSK_CANCEL_ON_STDIN_CLOSE='1')
        try:
            proc = subprocess.Popen([self.executable, *args], env=env, cwd=self._home,
                                    stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        except OSError: raise BrowserSkillError('runtime_not_prepared') from None
        output = bytearray(); size = 0; deadline = min(deadline or float('inf'), time.monotonic() + self.timeout)
        with selectors.DefaultSelector() as sel:
            sel.register(proc.stdout, selectors.EVENT_READ, 'out'); sel.register(proc.stderr, selectors.EVENT_READ, 'err')
            try:
                while sel.get_map():
                    if cancel is not None and cancel.is_set(): raise BrowserSkillError('cancelled')
                    if time.monotonic() > deadline: raise BrowserSkillError('browser_timeout')
                    for key, _ in sel.select(.05):
                        part = os.read(key.fileobj.fileno(), 65536)
                        if not part: sel.unregister(key.fileobj); continue
                        size += len(part)
                        if size > 1048576: raise BrowserSkillError('response_too_large')
                        if key.data == 'out': output.extend(part)
                proc.wait(timeout=max(.01, deadline - time.monotonic()))
                if cancel is not None and cancel.is_set(): raise BrowserSkillError('cancelled')
                if time.monotonic() >= deadline: raise BrowserSkillError('browser_timeout')
                if proc.returncode:
                    phase = (args[0] if args[0] in ('navigate', 'get-html') else
                             'session-' + args[1] if args[:2] in (['session', 'start'], ['session', 'stop']) else
                             'version' if args == ['--version'] else 'other')
                    _log.warning('browserskill_cli_failed phase=%s exit_code=%d', phase, proc.returncode)
                    if phase == 'navigate' and proc.returncode in (3, 4):
                        # BrowserSkill 0.3.0 reports RPC errors as JSON on stdout.
                        # The exit status alone does not distinguish a failed URL from the browser transport.
                        try:
                            failure = json.loads(output)
                        except (ValueError, UnicodeError, RecursionError):
                            failure = None
                        if (isinstance(failure, dict) and type(failure.get('exit_code')) is int
                                and failure['exit_code'] == proc.returncode):
                            if proc.returncode == 4 and failure.get('code') == 'timeout':
                                raise BrowserSkillError('browser_timeout')
                            if proc.returncode == 3 and failure.get('code') == 'cdp_failed':
                                message = failure.get('message')
                                prefix = 'Page.navigate rejected: '
                                error = (message[len(prefix):] if isinstance(message, str)
                                         and message.startswith(prefix) else None)
                                if error in _NAVIGATION_ERRORS:
                                    raise BrowserSkillError(_NAVIGATION_ERRORS[error])
                    raise BrowserSkillError('browser_unavailable')
                try:
                    s = output.decode('utf-8')
                    return s if raw else json.loads(s)
                except (ValueError, UnicodeError): raise BrowserSkillError('invalid_browser_response') from None
            except subprocess.TimeoutExpired: raise BrowserSkillError('browser_timeout') from None
            finally:
                # Close stdin first so the official CLI can forward RPC cancellation.
                proc.stdin.close()
                if proc.poll() is None:
                    try: proc.wait(timeout=.2)
                    except subprocess.TimeoutExpired:
                        proc.terminate()
                        try: proc.wait(timeout=.5)
                        except subprocess.TimeoutExpired: proc.kill(); proc.wait(timeout=1)
                proc.stdout.close(); proc.stderr.close()

    def _save(self, record):
        self.data_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        tmp = self._journal.with_suffix('.tmp'); tmp.write_text(json.dumps(record)); tmp.chmod(0o600); tmp.replace(self._journal)

    def _drain(self):
        if not self._journal.exists(): return
        try: record = json.loads(self._journal.read_text())
        except (OSError, ValueError): raise BrowserSkillError('cleanup_required') from None
        sid = record.get('session_id')
        if not isinstance(sid, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,200}', sid):
            raise BrowserSkillError('cleanup_required')
        try: out = self._run(['session', 'stop', sid, '--json'], deadline=time.monotonic() + min(3, self.timeout))
        except BrowserSkillError: raise BrowserSkillError('cleanup_required') from None
        if not isinstance(out, dict) or sid not in out.get('stopped', []) or out.get('failed'):
            raise BrowserSkillError('cleanup_required')
        self._journal.unlink()

    def _page(self, tenant, account, browser, url, cancel, *, deadline=None, raw_html=False):
        if self._closed: raise BrowserSkillError('runtime_not_prepared')
        from .execution_scope import current_execution_cancel
        caller_cancel = cancel
        inherited_cancel = current_execution_cancel()
        owner_stopping = self._stopping
        class Cancellation:
            def is_set(self):
                return (owner_stopping.is_set() or caller_cancel is not None and caller_cancel.is_set()
                        or inherited_cancel is not None and inherited_cancel.is_set())
        cancel = Cancellation()
        self._binding(tenant, account, browser); public_url(url)
        if not self._lock.acquire(blocking=False): raise BrowserSkillError('browser_busy')
        try:
            deadline = min(time.monotonic() + self.timeout, deadline) if deadline is not None else time.monotonic() + self.timeout
            self._drain()
            if time.monotonic()>=deadline:raise BrowserSkillError('browser_timeout')
            if cancel is not None and cancel.is_set(): raise BrowserSkillError('cancelled')
            if not self._verified:
                version = self._run(['--version'], raw=True, deadline=deadline).strip()
                if version not in ('bsk 0.3.0', 'bsk-cli 0.3.0'): raise BrowserSkillError('unsupported_browser_version')
                self._verified = True
            if cancel is not None and cancel.is_set(): raise BrowserSkillError('cancelled')
            record = {'tenant_id': tenant, 'account_id': account, 'browser_id': browser, 'request_id': uuid.uuid4().hex, 'session_id': None}
            self._save(record)
            try:
                # Once creation is dispatched, collect its own ID before acting
                # on cancellation. Aborting the CLI here loses ownership and
                # leaves an unresolvable journal. Never navigate after cancel.
                out = self._run(['session', 'start', '--browser', browser, '--no-focus', '--json'],
                                deadline=min(deadline, time.monotonic() + 5))
                sid = out.get('session_id') if isinstance(out, dict) else None
                if not isinstance(sid, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,200}', sid):
                    raise BrowserSkillError('cleanup_required')
                record['session_id'] = sid; self._save(record)
                if out.get('browser_instance_id') != browser: raise BrowserSkillError('runtime_not_prepared')
                if cancel is not None and cancel.is_set(): raise BrowserSkillError('cancelled')
                nav = self._run(['navigate', url, '--session', sid, '--timeout', '15s', '--json'], cancel=cancel, deadline=deadline)
                if cancel.is_set(): raise BrowserSkillError('cancelled')
                if time.monotonic() >= deadline: raise BrowserSkillError('browser_timeout')
                reached = ('load', 'domcontentloaded', 'networkidle')
                if type(nav) is not dict or 'reached' not in nav:
                    _log.warning('browserskill_navigation_invalid reason=missing_lifecycle')
                    raise BrowserSkillError('browser_unavailable')
                error = nav.get('error_text')
                if error is not None and type(error) is not str:
                    _log.warning('browserskill_navigation_invalid reason=invalid_error_shape')
                    raise BrowserSkillError('browser_unavailable')
                if nav['reached'] == 'timeout' and error is None:
                    raise BrowserSkillError('browser_timeout')
                # Only an explicit, well-formed target navigation failure is skippable.
                # Missing/unknown state, CLI exits and protocol failures stay terminal.
                if error:
                    if not error.strip() or nav['reached'] not in (None, *reached):
                        _log.warning('browserskill_navigation_invalid reason=inconsistent_page_error')
                        raise BrowserSkillError('browser_unavailable')
                    if nav.get('final_url') is not None:
                        public_url(nav['final_url'])
                    raise BrowserSkillError(_NAVIGATION_ERRORS.get(error, 'page_unavailable'))
                if nav['reached'] not in reached:
                    _log.warning('browserskill_navigation_invalid reason=unknown_lifecycle')
                    raise BrowserSkillError('browser_unavailable')
                final_url = public_url(nav.get('final_url') or url)
                data = self._run(['get-html', '--session', sid, '--max-bytes', '262144', '--json'], cancel=cancel, deadline=deadline)
                if not isinstance(data, dict) or not isinstance(data.get('html'), str): raise BrowserSkillError('invalid_browser_response')
                if raw_html:return data['html'], final_url, bool(data.get('truncated'))
                raise BrowserSkillError('unsupported_service_operation')
            finally:
                self._drain()
        finally:
            self._lock.release()
            if self._idle_observer is not None: self._idle_observer()

    def render_html(self, tenant, account, url, *, deadline, cancel=None):
        """Bounded DOM for public collectors; binding is resolved by trusted owner."""
        if (isinstance(deadline,bool) or not isinstance(deadline,(int,float))
                or not math.isfinite(deadline) or deadline<=time.monotonic()):
            raise BrowserSkillError('browser_timeout')
        matches=[b for b in self.bindings if b.tenant_id==tenant and b.account_id==account]
        if len(matches)!=1:raise BrowserSkillError('runtime_not_prepared')
        return self.render_bound_html(tenant,account,matches[0].browser_id,url,deadline=deadline,cancel=cancel)

    def render_bound_html(self, tenant, account, browser, url, *, deadline, cancel=None):
        if (isinstance(deadline,bool) or not isinstance(deadline,(int,float))
                or not math.isfinite(deadline) or deadline<=time.monotonic()):
            raise BrowserSkillError('browser_timeout')
        started=time.monotonic()
        document,final_url,truncated=self._page(tenant,account,browser,url,cancel,
                                               deadline=deadline,raw_html=True)
        data=document.encode('utf-8')
        if len(data)>262144:raise BrowserSkillError('invalid_browser_response')
        if cancel is not None and cancel.is_set():raise BrowserSkillError('cancelled')
        if time.monotonic()>=deadline:raise BrowserSkillError('browser_timeout')
        return {'url':final_url,'html':document,'content_type':'text/html','encoding':'utf-8',
                'byte_size':len(data),'truncated':truncated,'elapsed_ms':round((time.monotonic()-started)*1000),
                'content_hash':hashlib.sha256(data).hexdigest(),
                'retrieved_at':datetime.now(timezone.utc).isoformat(),'provider':'browserskill'}




def configured_service(env, data_dir):
    """Platform bootstrap only; no defaults that silently attach a personal browser.

    BSK_PUBLIC_BINDINGS_JSON is a runtime-owner attestation AFTER enforcing public
    network isolation and dedicated ownership. It is not user/plugin configuration.
    Missing preparation leaves service absent, never starts the daemon.
    """
    executable, home = env.get('BSK_EXECUTABLE'), env.get('BSK_HOME')
    if not executable or not home: return None
    try:
        raw = json.loads(env.get('BSK_PUBLIC_BINDINGS_JSON', '[]'))
        if not isinstance(raw, list) or len(raw) > 10: return None
        bindings = []
        for item in raw:
            if not isinstance(item, dict): return None
            values = [item.get(k) for k in ('tenant_id', 'account_id', 'browser_id')]
            if any(not isinstance(v, str) or not 0 < len(v) <= 200 for v in values): return None
            bindings.append(BrowserBinding(*values, public_network_restricted=item.get('public_network_restricted') is True))
        return BrowserSkillService(executable, home, data_dir, bindings=bindings)
    except (ValueError, TypeError, OSError): return None
