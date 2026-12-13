"""Persistent private stdio client for the complete, pinned official SDK profile."""
from __future__ import annotations

from collections import deque
from contextvars import copy_context, ContextVar, Context
from contextlib import contextmanager, nullcontext
from functools import wraps
from .execution_budget import ExecutionBudget
from dataclasses import dataclass, field
from itertools import count
from datetime import datetime, timezone
from pathlib import Path
from .native_assets import asset_path
import hashlib
import json
import logging
import math
import os
import re
import select
import shutil
import signal
import stat
import subprocess
import tempfile
import threading
import sys
import time
import traceback
from dsh_plugin_sdk import LocalizedMessageMixin, exception_message_metadata

_native_budget_context = ContextVar('native_budget_receipt', default=None)
_event_callback_owner = ContextVar('native_event_callback_owner', default=None)


def _native_dispatch_context():
    # Keep only the existing anonymous actor, never the caller's full Context.
    try:
        from .workspace_gateway import _actor_diagnostic
        return _actor_diagnostic.get()
    except Exception:
        return None


def _native_dispatch_mark(diagnostic, name, *, observed_at=None):
    # Diagnostics alone are best effort; execution/transport errors stay outside.
    if diagnostic is not None:
        try:
            if observed_at is None:
                diagnostic[0].mark(name, diagnostic[1])
            else:
                diagnostic[0].mark(name, diagnostic[1], observed_at=observed_at)
        except Exception:
            pass


_NATIVE_TIMING_THREAD=threading.local()
_NATIVE_TIMING_SERIAL=count(1)

@dataclass(frozen=True,repr=False)
class _NativeTimingBinding:
    diagnostic: object
    client: object
    child: object
    generation: int
    waiter: object
    native_id: int
    serial: int = field(default_factory=lambda:next(_NATIVE_TIMING_SERIAL))

_NATIVE_TIMING_STAGES=frozenset({'request','previous_frame','read_enter','read_return','decoded','receiver','reply_lock_wait','reply_lock_acquired','ready','caller_ready','finish_start','finish_end','release_start','release_end','host_start','host_reply_start','host_reply_end'})

def _native_timing_sample(binding,stage,*,observed_at=None,cpu=None,role='caller',size=0,request_id=None,node_pid=None,previous_frame=None):
    # Every point keeps the original waiter/child/epoch/id. No zero-id fallback.
    if not isinstance(binding,_NativeTimingBinding) or stage not in _NATIVE_TIMING_STAGES or role not in {'reader','caller','host','cleanup'}:return
    locked=False
    try:
        if (binding.child is not binding.client._process or binding.generation!=binding.client._native_timing_generation
                or binding.waiter.timing is not binding or binding.waiter.request_id!=binding.native_id):return
        identifier,pid=binding.native_id,binding.child.pid
        if (any(type(v) is not int or not 0<v<=2**53-1 for v in (identifier,pid,binding.generation,binding.serial))
                or request_id is not None and request_id!=identifier or node_pid is not None and node_pid!=pid):return
        if type(size) is not int or not 0<=size<=64*1024*1024:return
        if previous_frame is not None and (stage!='previous_frame' or type(previous_frame) is not tuple or len(previous_frame)!=2 or any(type(v) is not int or not 0<=v<=2**53-1 for v in previous_frame) or previous_frame[0]>6):return
        owner,actor=binding.diagnostic
        if type(actor) is not dict:return
        at=time.monotonic() if observed_at is None else observed_at
        cpu=time.thread_time() if cpu is None else cpu
        if (type(at) not in (int,float) or type(cpu) not in (int,float) or not math.isfinite(at) or not math.isfinite(cpu)
                or not owner.start<=at<=time.monotonic() or not 0<=cpu<=2**53/1000000):return
        locked=owner.lock.acquire(blocking=False)
        if not locked or not any(a is actor for a in owner.actors):return
        identity={'native_id':identifier,'node_pid':pid,'generation':binding.generation,'call':binding.serial}
        previous=actor.get('native_timing',{**identity,'samples':[],'truncated':False})
        if len(previous['samples'])>=24 or any(previous.get(key)!=value for key,value in identity.items()):
            actor['native_timing']={**previous,'truncated':True};return
        thread_token=getattr(_NATIVE_TIMING_THREAD,'token',None)
        if thread_token is None:
            thread_token=int.from_bytes(os.urandom(6));_NATIVE_TIMING_THREAD.token=thread_token
        row=[stage,round((at-owner.start)*1000,3),int(cpu*1000000),role,size,thread_token]
        if previous_frame is not None:row.extend(previous_frame)
        actor['native_timing']={**previous,'samples':[*previous['samples'],row]}
    except Exception:pass
    finally:
        if locked:owner.lock.release()


def _native_timing_line(raw,pid):
    # stderr is untrusted; never forward an unknown key or string-bearing row.
    if type(raw) is not bytes or len(raw)+len(b'DSH_NATIVE_CHAIN_TIMING ')>=4096:return None
    def unique(pairs):
        result={}
        for key,value in pairs:
            if key in result:raise ValueError('duplicate')
            result[key]=value
        return result
    try:
        value=json.loads(raw,object_pairs_hook=unique)
        if (type(value) is not dict or set(value)!={'schema_version','pid','rows','truncated'} or type(value['schema_version']) is not int or value['schema_version']!=1
                or type(value['truncated']) is not bool or type(value['pid']) is not int or value['pid']!=pid or type(value['rows']) is not list or len(value['rows'])>32):return None
        for row in value['rows']:
            if type(row) is not list or len(row)!=7:return None
            if any(type(row[i]) is not int or not 0<=row[i]<=2**53-1 for i in (0,1,2,4,5,6)):return None
            if row[0]>15 or row[1]>6 or row[4]>64*1024*1024:return None
            if type(row[3]) not in (int,float) or not math.isfinite(row[3]) or not 0<=row[3]<=2**31-1:return None
        return value
    except (ValueError,TypeError,KeyError,RecursionError):return None


def current_native_budget(body):
    """Private callback proof; removing identical tools preserves its upper bound.

    The platform selects a subset after SDK metering. The original measurement
    conservatively includes removed tools. No changed messages, output reserve,
    added/changed/duplicated tool definitions can inherit that proof.
    """
    value=_native_budget_context.get()
    if value is None or not isinstance(body,dict):return None
    original=value[0]
    if original!=body:
        if {k:v for k,v in original.items() if k!='tools'}!={k:v for k,v in body.items() if k!='tools'}:return None
        previous=original.get('tools',[]);current=body.get('tools',[])
        if not isinstance(previous,list) or not isinstance(current,list):return None
        remaining=list(previous)
        for tool in current:
            if tool not in remaining:return None
            remaining.remove(tool)
    return json.loads(json.dumps(value[1]))


_FRAME_LIMIT = 8 * 1024 * 1024
_STREAM_LIMIT = 16 * 1024 * 1024
_SDK_UPGRADE_FILE_LIMIT = 16 * 1024 * 1024
_SDK_UPGRADE_JOURNAL_LIMIT = 32 * 1024 * 1024
SDK_UPGRADE_READER_CAPABILITIES = {
    'schema_version': 1, 'formats': ['inline-v1', 'history-ref-v1'],
    'max_journal_bytes': 33554432,
}
_PENDING_LIMIT = 32
_INVOKE_CLEANUP_SECONDS = 5.0
_ENGINE = 'dsh-agent-loop@0.2.2-rc.5'
_METHODS = {'session/state', 'session/history', 'session/exists', 'session/close', 'session/fork', 'governance/snapshot', 'governance/registrations', 'governance/preview',
            'governance/apply', 'python/invoke', 'peer/bindings'}
_SNAPSHOT_METHODS = frozenset({'governance/snapshot', 'governance/registrations'})
_READ_ONLY_METHODS = _SNAPSHOT_METHODS | {'peer/bindings'}
_ALIASES = {name.replace('/', '.'): name for name in _METHODS}
_PYTHON_FIELDS = {'register': {'registration_id', 'instance_id'},
                  'dispose': {'registration_id', 'instance_id'},
                  'wait_dispose': {'registration_id', 'instance_id'},
                  'invoke': {'ticket', 'registration_id', 'instance_id'},
                  'cancel': {'ticket'}, 'activity': set(), 'preflight': {'registrations','target_registrations','phase','binding','candidates'}}
_GOVERNANCE_CODES = frozenset({'configuration_revision_conflict', 'runtime_changed_since_preview',
    'preview_missing_or_expired', 'preview_blocked', 'in_flight_requests', 'invalid_operation',
    'invalid_group_name', 'parent_id_required', 'invalid_service_scope', 'service_not_in_group',
    'group_cycle', 'invalid_managed_parent', 'disabled_entry_cannot_reload', 'entry_not_product_managed',
    'reload_result_unknown', 'reload_already_dispatched', 'reload_observation_capacity', 'reload_candidate_invalid',
    'plugin_retired', 'plugin_not_retired', 'retirement_requires_plugin_entry'})
_REQUEST_CODES = _GOVERNANCE_CODES | {'native_workspace_changed', 'native_models_unavailable'}
_DEFAULT_REQUEST_TIMEOUT = object()
_FORBIDDEN_TOOLS = {'shell', 'run_code', 'exec', 'write_file', 'spawn_agent'}


class NativeSDKError(ValueError):
    """Stable host codes only; child stdout/stderr and exception text are private."""
    def __init__(self, code, *, cancel_ticket=None):
        self.code = code
        self._native_cancel_ticket = cancel_ticket
        super().__init__(code)



class _LocalizedNativeSDKError(LocalizedMessageMixin, NativeSDKError):
    """Local waiter snapshot; Native wire fields cannot construct this provenance."""


def _presentation_source_live(check):
    try:return callable(check) and check() is True
    except Exception:return False


def _native_exception_metadata(error, owner, ticket):
    if type(error) is not _LocalizedNativeSDKError:return {}
    binding=getattr(error,'_presentation_binding',None)
    if (not binding or binding[:2]!=(owner,ticket) or binding[2].is_set()
            or binding[3].is_set() or time.monotonic()>=binding[4]
            or not _presentation_source_live(binding[5])):return {}
    return exception_message_metadata(error,owner)


class _NativePublicCallRejection(NativeSDKError):
    """Local SDK provenance only; never reconstructed from a Native wire code."""
    def __init__(self, code, invocation):
        self.invocation = invocation
        super().__init__(code)


class _CancelledInvocationReceipt(dict):
    """Local SDK provenance; JSON/business fields cannot create this marker."""
    def __init__(self, receipt, ticket):
        super().__init__(receipt)
        self._native_cancel_ticket = ticket


def invocation_cancellation_started(value, ticket):
    """Only this SDK's local, same-ticket cancellation may suppress a repeat."""
    return (isinstance(ticket, str) and bool(ticket)
            and isinstance(value, (NativeSDKError, _CancelledInvocationReceipt))
            and value._native_cancel_ticket == ticket)


def _frozen_capacity(value):
    """Copy trusted private model facts; never accept credentials or model input."""
    if value is None:
        return None
    if (not isinstance(value, dict)
            or set(value) - {'context_window', 'default_max_tokens', 'native_source_version'}
            or type(value.get('context_window')) is not int
            or not 0 < value['context_window'] < 2**53
            or not isinstance(value.get('native_source_version'), str)
            or re.fullmatch(r'native-v1:[a-f0-9]{64}', value['native_source_version']) is None
            or ('default_max_tokens' in value and
                (type(value['default_max_tokens']) is not int
                 or not 0 < value['default_max_tokens'] < 2**53))):
        raise NativeSDKError('native_invalid_capacity')
    return dict(value)


def execution_limits_snapshot(value):
    """Public runtime contract for host-owned per-turn policy, never model input."""
    if value is None: return None
    allowed={'context_budget','max_output','allow_text','allow_images','reasoning_effort','policy_revision','policy_hash'}
    if (not isinstance(value,dict) or set(value)-allowed
            or type(value.get('allow_text')) is not bool or type(value.get('allow_images')) is not bool
            or type(value.get('policy_revision')) is not int or value['policy_revision']<0
            or not isinstance(value.get('policy_hash'),str) or not re.fullmatch(r'[a-f0-9]{64}',value['policy_hash'])):
        raise NativeSDKError('native_invalid_policy')
    for key in ('context_budget','max_output'):
        if key in value and (type(value[key]) is not int or not 0<value[key]<2**53): raise NativeSDKError('native_invalid_policy')
    if value.get('reasoning_effort') is not None and value['reasoning_effort'] not in ('off','none','minimal','low','medium','high','xhigh','max'): raise NativeSDKError('native_invalid_policy')
    if 'context_budget' in value and value.get('max_output',0)>=value['context_budget']: raise NativeSDKError('native_invalid_policy')
    return dict(value)


def model_capabilities_snapshot(value):
    """Copy only known, verified provider capability fields."""
    if value is None: return None
    if (not isinstance(value,dict) or set(value)-{'context_window','max_output_tokens','adapter_default_output_guard','input_modalities','reasoning_efforts','source','source_version','verified'}
            or value.get('verified') is not True or not isinstance(value.get('source'),str) or not 0<len(value['source'])<=200):
        raise NativeSDKError('native_invalid_capability')
    for key in ('context_window','max_output_tokens','adapter_default_output_guard'):
        if key in value and (type(value[key]) is not int or not 0<value[key]<2**53): raise NativeSDKError('native_invalid_capability')
    for key,allowed in [('input_modalities',('text','image')),('reasoning_efforts',('off','none','minimal','low','medium','high','xhigh','max'))]:
        if key in value and (not isinstance(value[key],list) or any(v not in allowed for v in value[key])): raise NativeSDKError('native_invalid_capability')
    if 'source_version' in value and (not isinstance(value['source_version'],str) or len(value['source_version'])>200): raise NativeSDKError('native_invalid_capability')
    return json.loads(json.dumps(value))


def _identifier(value):
    return isinstance(value, str) and re.fullmatch(r'[A-Za-z0-9_-]{1,160}', value) is not None


def _timeout(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or not 0 < value <= 3600:
        raise NativeSDKError('native_invalid_timeout')
    return float(value)


def _encode(frame):
    try:
        raw = json.dumps(frame, ensure_ascii=False, allow_nan=False, separators=(',', ':')).encode() + b'\n'
    except Exception:
        raise NativeSDKError('native_invalid_frame') from None
    if len(raw) > _FRAME_LIMIT:
        raise NativeSDKError('native_frame_too_large')
    return raw


@dataclass
class _Reply:
    result_bytes: int | None = None
    request_id: int | None = None
    deadline: float = 0
    ready: threading.Event = field(default_factory=threading.Event)
    result: object = None
    error: str | None = None
    received_at: float | None = None
    invocation: tuple | None = None
    reload_apply: bool = False
    abandoned: bool = False
    prestart_cancelled: bool = False
    permission_denied: bool = False
    public_call_rejection: tuple | None = None
    presentation: tuple | None = field(default=None, repr=False)
    run: object = None
    host_threads: list = field(default_factory=list)
    diagnostic: object = field(default=None, repr=False)
    diagnostic_instance: str | None = field(default=None, repr=False)
    timing: object = field(default=None, repr=False)
    context: object = field(default=None, repr=False)


@dataclass
class _Run:
    session_id: str
    context: object
    deadline: float
    cancel_event: object
    model_stream: object
    execute: object
    on_event: object
    allowed: frozenset
    interaction: object = None
    budget: object = None

    @property
    def effective_deadline(self):
        return self.budget.deadline if self.budget is not None else self.deadline
    event_bytes: int = 0
    events: object = field(default_factory=deque)
    event_active: bool = False
    cancel_sent: bool = False
    timed_out: bool = False
    callback_failed: bool = False
    draining: bool = False


def _owner_transaction(method):
    """All Python owner writers share one cross-process transaction boundary."""
    @wraps(method)
    def locked(self, *args, **kwargs):
        with self._owner_mutex():
            return method(self, *args, **kwargs)
    return locked


class NativeSDKProcess:
    """Program-owned paths/profile and callbacks, with no credentials or Agent Loop.

    `product_entries` and `approved_remote_ids` are trusted deployment inputs, never model input.
    Withdrawal only accepts known owned IDs; restoration uses the same owned journal.
    A home is empty on first use or has this client's matching ownership marker.
    """
    def __init__(self, installation, home, workspace, *, profile='product-native',
                 node=None, executor=None, product_entries=None, entry=None, models_enabled=True, approved_remote_ids=(),
                 approved_provider_retirement=None):
        self.installation = Path(installation).resolve()
        self.home = Path(home).resolve()
        self.workspace = Path(workspace).resolve()
        if not _identifier(profile) or profile in {'sdk', 'base', 'web', 'headless'}:
            raise NativeSDKError('native_invalid_profile')
        self.profile = profile
        self.node = str(Path(node or shutil.which('node') or shutil.which('node', path='/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin') or '').resolve())
        if type(models_enabled) is not bool:raise NativeSDKError('native_invalid_model_mode')
        self.models_enabled = models_enabled
        if (not isinstance(approved_remote_ids,(set,frozenset,list,tuple))
                or len(approved_remote_ids)>256 or any(not _identifier(value) for value in approved_remote_ids)
                or len(set(approved_remote_ids))!=len(approved_remote_ids)):
            raise NativeSDKError('native_invalid_remote_ids')
        self._approved_remote_ids=frozenset(approved_remote_ids)
        self._approved_provider_retirement=json.loads(json.dumps(approved_provider_retirement, allow_nan=False))
        self._retired_entries={}
        self._retiring_provider_ids=frozenset()
        self.executor = executor
        self._entry = Path(entry).resolve() if entry is not None else asset_path('native-agent/product-entry.mjs')
        self._cli = self.installation / 'node_modules/@deepseek-ai/dsh/lib/bin.js'
        try:
            package = json.loads((self._cli.parent.parent / 'package.json').read_text())
            cordis = json.loads((self.installation / 'node_modules/@deepseek-ai/cordis/package.json').read_text())
            if product_entries is not None and (not isinstance(product_entries, list) or any(not isinstance(row, dict) for row in product_entries)):
                raise ValueError('trusted_entry_list_required')
            if product_entries is not None and any(row.get('id') in {'product-owned', 'product-governance', 'product-entry'} for row in product_entries):
                raise NativeSDKError('native_product_entries_reserved')
            self._product_entries = None if product_entries is None else json.loads(json.dumps(product_entries, allow_nan=False))
        except NativeSDKError:
            raise
        except Exception:
            raise NativeSDKError('native_installation_invalid') from None
        if (package.get('version') != '0.2.2-rc.5' or cordis.get('version') != '4.1.0'
                or not self._cli.is_file() or not Path(self.node).is_file() or not self._entry.is_file()):
            raise NativeSDKError('native_installation_invalid')
        if self.home == self.workspace or self.home == self.installation:
            raise NativeSDKError('native_invalid_paths')
        self._process = None
        self._lock = threading.RLock()
        self._write_lock = threading.Lock()
        self._start_lock = threading.RLock()
        self._pending = {}
        self._expired_snapshots = set()
        self._reload_previews = {}
        self._reload_runtime_id = None
        self._expired_reload_applies = set()
        self._host = {}
        self._sessions = set()
        self._closing_sessions = set()
        self._runs = {}
        self._runs_stopped = False
        self._sequence = 0
        self._timeout_probe_capable = False
        self._timeout_probe_taken = False
        self._native_timing_lines = 0
        self._native_timing_generation = 0
        self._timeout_probe_event = threading.Event()
        self._ready = threading.Event()
        self._failure = None
        self._closing = False
        self._started = False
        self._owner_context = copy_context()
        self._owned_instances = set()
        self._approved_append = None
        self._approved_evolution = None
        self._catalog_deployment = None
        self._threads = []

    @property
    def pid(self):
        child = self._process
        return child.pid if child is not None and child.poll() is None else None

    @property
    def environment(self):
        """Owned runtime directories only; no inherited HOME, credentials or proxy."""
        return {'PATH': str(Path(self.node).parent) + os.pathsep + '/usr/bin:/bin',
                'DSH_HOME': str(self.home), 'DSH_TELEMETRY_MODE': 'DISABLED',
                'DSH_AGENTS_HOME': str(self.home / 'agents'),
                'XDG_CACHE_HOME': str(self.home / 'cache'), 'TMPDIR': str(self.home / 'tmp')}

    @staticmethod
    def _profile_append(previous, current):
        """Only a complete approved prefix may grow; every other field is fixed."""
        try:
            old = json.loads(json.dumps(previous))
            def initial(patch):
                rows = [row for block in patch for row in block.get('insert', [])
                        if row.get('id') == 'product-owned']
                if len(rows) != 1:
                    raise ValueError
                return rows[0]['config']
            old_config, new_config = initial(old), initial(current)
            before, after = old_config['initial'], new_config['initial']
            if not isinstance(before, list) or not isinstance(after, list) or len(before) >= len(after):
                return False
            for entries in (before, after):
                ids = [row.get('id') for row in entries]
                if any(not isinstance(key, str) or not key for key in ids) or len(set(ids)) != len(ids):
                    return False
            if after[:len(before)] != before:
                return False
            old_config['initial'] = after
            return old == current
        except (KeyError, TypeError, ValueError, AttributeError):
            return False

    @staticmethod
    def _approved_initial(patch):
        rows = [row for block in patch for row in block.get('insert', [])
                if row.get('id') == 'product-owned']
        if len(rows) != 1 or not isinstance(rows[0].get('config', {}).get('initial'), list):
            raise ValueError('native_home_not_owned')
        return rows[0]['config']['initial']

    @classmethod
    def _check_approved_append(self, value, patch, owner):
        if not isinstance(value, dict) or set(value) != {'migration_id', 'from_hash', 'old_approved_ids', 'new_entries', 'state'}:
            raise ValueError('native_home_not_owned')
        before, new = value['old_approved_ids'], value['new_entries']
        initial = self._approved_initial(patch)
        if (not isinstance(before, list) or not isinstance(new, list) or not new
                or len(before) + len(new) != len(initial)
                or before != [row['id'] for row in initial[:len(before)]]
                or new != initial[len(before):]
                or value['state'] not in {'pending', 'applied'}
                or not isinstance(value['from_hash'], str)
                or re.fullmatch(r'[0-9a-f]{64}', value['from_hash']) is None):
            raise ValueError('native_home_not_owned')
        previous = json.loads(json.dumps(patch))
        row = next(row for block in previous for row in block.get('insert', [])
                   if row.get('id') == 'product-owned')
        row['config']['initial'] = initial[:len(before)]
        previous_hash = hashlib.sha256(json.dumps(previous, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
        if value['from_hash'] != previous_hash:
            raise ValueError('native_home_not_owned')
        identity = hashlib.sha256((value['from_hash'] + ':' + owner['patch_sha256']).encode()).hexdigest()
        if value['migration_id'] != identity:
            raise ValueError('native_home_not_owned')
        return value

    @staticmethod
    def _provider_retirement_ids(before, after, proof):
        """Trusted composition-only proof against the complete owned declaration CAS."""
        if proof is None:
            return frozenset()
        try:
            if (type(proof) is not dict or set(proof) != {'before_initial_sha256', 'entries'}
                    or type(before) is not list or not before or type(after) is not list
                    or type(proof['entries']) is not list or not 0 < len(proof['entries']) <= 64):
                raise ValueError
            digest = hashlib.sha256(json.dumps(before, ensure_ascii=False, sort_keys=True,
                                               allow_nan=False).encode()).hexdigest()
            if proof['before_initial_sha256'] != digest:
                raise ValueError
            old = {row['id']:row for row in before}
            new = {row['id']:row for row in after}
            retired = {row['id']:row for row in proof['entries']}
            if (len(old) != len(before) or len(new) != len(after)
                    or len(retired) != len(proof['entries']) or set(old) - set(new) != set(retired)
                    or any(key not in old or row != old[key] for key,row in retired.items())
                    or proof['entries'] != [row for row in before if row['id'] in retired]
                    or len({row['name'] for row in before + after}) != 1):
                raise ValueError
            return frozenset(retired)
        except (ValueError, TypeError, KeyError, AttributeError):
            raise ValueError('native_provider_retirement_invalid') from None

    @staticmethod
    def _profile_evolution(previous, current, removed_ids=(), retired_entries=None):
        """Only trusted declarations may evolve; all other profile fields stay fixed."""
        try:
            old = json.loads(json.dumps(previous))
            before = NativeSDKProcess._approved_initial(old)
            after = NativeSDKProcess._approved_initial(current)
            if not before or not 0 < len(after) <= 256:
                return False
            for rows in (before, after):
                ids = [row['id'] for row in rows]
                if len(ids) != len(set(ids)):
                    return False
                for row in rows:
                    config = row['config']
                    if (set(row) - {'id', 'name', 'disabled', 'inject', 'config'}
                            or re.fullmatch(r'[a-z][a-z0-9_-]{0,63}', row['id']) is None
                            or type(row.get('disabled', False)) is not bool
                            or config['registration_id'] != row['id']
                            or config['service_name'] != 'product.python/' + row['id']
                            or set(config) - {'registration_id', 'service_name', 'provides', 'optional_services'}):
                        return False
                    for key, values in (('inject', row['inject']), ('provides', config['provides']),
                                        ('optional_services', config.get('optional_services', []))):
                        if (not isinstance(values, list) or len(values) > 65
                                or any(not isinstance(value, str) or not value or len(value) > 200 for value in values)
                                or len(values) != len(set(values))):
                            return False
                        if key == 'inject' and 'productPythonExecutor' not in values:
                            return False
            before_ids=[row['id'] for row in before];after_ids=[row['id'] for row in after]
            retired_entries=retired_entries or {}
            removed=set(before_ids)-set(after_ids)
            if not removed <= set(removed_ids):return False
            if [key for key in before_ids if key in after_ids] != [key for key in after_ids if key in before_ids]:return False
            added=[row for row in after if row['id'] not in before_ids]
            for row in added:
                retired=retired_entries.get(row['id'])
                if retired is not None and row != retired['declaration']:return False
            # Ordinary new declarations retain the established append-only order.
            fresh=[row['id'] for row in added if row['id'] not in retired_entries]
            if fresh and after_ids[-len(fresh):]!=fresh:return False
            def fixed(row):
                row = json.loads(json.dumps(row))
                row.pop('inject')
                row.pop('disabled', None)  # Bootstrap default; persisted user choice stays owned.
                row['config'].pop('provides')
                row['config'].pop('optional_services', None)
                return row
            if any(fixed(a) != fixed(b) for a in before for b in after if a['id']==b['id']):
                return False
            # New entries use the same fixed program bridge, never a new module path.
            names = {row['name'] for row in before}
            if len(names) != 1 or any(row['name'] not in names for row in after):
                return False
            next(row for block in old for row in block.get('insert', [])
                 if row.get('id') == 'product-owned')['config']['initial'] = after
            return old == current and previous != current
        except (KeyError, TypeError, ValueError, AttributeError):
            return False

    @staticmethod
    def _patch_hash(patch):
        return hashlib.sha256(json.dumps(patch, ensure_ascii=False, sort_keys=True).encode()).hexdigest()

    @classmethod
    def _check_evolution(self, control, target, owner):
        if (not isinstance(control, dict) or set(control) not in ({
                'migration_id', 'from_hash', 'old_entries', 'new_entries', 'state'}, {
                'migration_id', 'from_hash', 'old_entries', 'new_entries', 'state','deployment_removed_ids','retired_entries'})
                or control.get('state') not in {'pending', 'applied'}
                or control.get('new_entries') != self._approved_initial(target)):
            raise ValueError('native_home_not_owned')
        previous = json.loads(json.dumps(target))
        next(row for block in previous for row in block.get('insert', [])
             if row.get('id') == 'product-owned')['config']['initial'] = control['old_entries']
        target_hash = self._patch_hash(target)
        if (not self._profile_evolution(previous, target,control.get('deployment_removed_ids',()),control.get('retired_entries',{}))
                or control['from_hash'] != self._patch_hash(previous)
                or owner.get('patch_sha256') != target_hash
                or control['migration_id'] != hashlib.sha256(
                    (control['from_hash'] + ':' + target_hash).encode()).hexdigest()):
            raise ValueError('native_home_not_owned')
        return previous

    def _prepare_evolution(self, marker, patch, raw, owner):
        """Resume exact owned transitions, or stage a narrowly validated new one."""
        saved_owner = self._read_home_owner(marker)
        saved_patch = json.loads((self.home / 'cordis.patch.yml').read_text())
        saved_hash = self._patch_hash(saved_patch)
        control = saved_owner.get('approved_evolution')
        if (self._product_entries is None and not self._approved_remote_ids
                and self._approved_provider_retirement is None and control is None):
            # No declaration evolution in default mode. The caller still checks
            # the exact owner and patch, including any unexpected migration data.
            return False
        known={row['id'] for row in self._approved_initial(saved_patch)}|set((control or {}).get('retired_entries',{}))
        desired={row['id'] for row in self._approved_initial(patch)}
        if self._approved_remote_ids & desired or not self._approved_remote_ids <= known:
            raise ValueError('native_home_not_owned')
        if control is not None:
            if (set(saved_owner) - {*owner, 'approved_evolution', 'upgrade_from_patch_sha256'}
                    or any(saved_owner.get(key) != owner[key] for key in owner if key != 'patch_sha256')):
                raise ValueError('native_home_not_owned')
            target = saved_patch if saved_hash == saved_owner['patch_sha256'] else patch
            previous = self._check_evolution(control, target, saved_owner)
            self._retired_entries=control.get('retired_entries',{})
            transition = saved_owner.get('upgrade_from_patch_sha256')
            if transition is not None and transition != control['from_hash']:
                raise ValueError('native_home_not_owned')
            if saved_patch != target and not (saved_patch == previous and transition == control['from_hash']):
                raise ValueError('native_home_not_owned')
            if control['state'] == 'pending' or target == patch:
                if target != patch:
                    raise ValueError('native_home_not_owned')
                provider_ids=self._provider_retirement_ids(self._approved_initial(previous),
                    self._approved_initial(patch),self._approved_provider_retirement)
                self._retiring_provider_ids=provider_ids
                catalog_ids=set((self._catalog_deployment or {}).get('withdrawn', ()))
                saved_catalog_ids={key for key in catalog_ids
                                   if (control.get('retired_entries',{}).get(key,{}).get('options') or {}).get('product_retired') is True}
                if frozenset(control.get('deployment_removed_ids',()))!=(self._approved_remote_ids | provider_ids | saved_catalog_ids):
                    raise ValueError('native_home_not_owned')
                self._approved_evolution = control
                if saved_patch != patch or transition is not None:
                    self._save_home_patch(raw, {**owner, 'approved_evolution': control})
                return True
            # An applied evolution may be followed by a second approved evolution.
            saved_owner = {key: saved_owner[key] for key in owner}
        elif self._profile_append(saved_patch, patch):
            self._provider_retirement_ids(self._approved_initial(saved_patch),
                self._approved_initial(patch),self._approved_provider_retirement)
            return False  # Keep the established append protocol backward compatible.
        provider_ids=self._provider_retirement_ids(self._approved_initial(saved_patch),
            self._approved_initial(patch),self._approved_provider_retirement)
        self._retiring_provider_ids=provider_ids
        catalog_ids=set((self._catalog_deployment or {}).get('withdrawn', ()))
        authorized_removed=self._approved_remote_ids | provider_ids | catalog_ids
        if not self._profile_evolution(saved_patch, patch,authorized_removed,self._retired_entries):
            return False
        if saved_owner.get('approved_append') is not None:
            prior = saved_owner.pop('approved_append')
            if self._check_approved_append(prior, saved_patch, saved_owner)['state'] != 'applied':
                raise ValueError('native_home_not_owned')
        if saved_owner != {**owner, 'patch_sha256': saved_hash}:
            raise ValueError('native_home_not_owned')
        control = {'migration_id': hashlib.sha256((saved_hash + ':' + owner['patch_sha256']).encode()).hexdigest(),
                   'from_hash': saved_hash, 'old_entries': self._approved_initial(saved_patch),
                   'new_entries': self._approved_initial(patch), 'state': 'pending'}
        before={row['id']:row for row in self._approved_initial(saved_patch)}
        after={row['id'] for row in self._approved_initial(patch)}
        removed=set(before)-after
        if self._approved_remote_ids & after or not self._approved_remote_ids <= (set(before)|set(self._retired_entries)):
            raise ValueError('native_home_not_owned')
        if removed or self._retired_entries:
            owned=self.home/'product-owned.json'
            if owned.is_symlink():raise ValueError('native_home_not_owned')
            rows=json.loads(owned.read_text());actual={}
            def visit(items,parents=()):
                if not isinstance(items,list) or len(parents)>32:raise ValueError('native_home_not_owned')
                for position,row in enumerate(items):
                    key=row.get('id')
                    if key in actual:raise ValueError('native_home_not_owned')
                    actual[key]={'options':row,'parents':list(parents),'position':position,
                                 'siblings':[item.get('id') for item in items if item.get('id') not in removed]}
                    if row.get('group') or row.get('name')=='cordis:group':visit(row.get('config'),(*parents,key))
            visit(rows)
            retired=json.loads(json.dumps(self._retired_entries))
            for key in removed:
                snapshot=actual.get(key)
                if key in catalog_ids and (snapshot is None or snapshot['options'].get('product_retired') is not True
                                           or snapshot['options'].get('disabled') is not True):
                    raise ValueError('native_home_not_owned')
                if snapshot is not None:
                    options=snapshot['options']
                    if any(options.get(field)!=before[key].get(field) for field in ('name','inject','config')):
                        raise ValueError('native_home_not_owned')
                retired[key]={'declaration':before[key],**(snapshot or {'options':None,'parents':[],'position':0,'siblings':[]})}
            catalog_history={key for key in catalog_ids if (retired.get(key,{}).get('options') or {}).get('product_retired') is True}
            control.update(deployment_removed_ids=sorted(self._approved_remote_ids | provider_ids | catalog_history),
                           retired_entries=retired)
            self._retired_entries=retired
        self._approved_evolution = control
        self._save_home_patch(raw, {**owner, 'approved_evolution': control}, previous_patch_sha256=saved_hash)
        return True

    @contextmanager
    def _owner_mutex(self):
        """No RPC while held; nesting reuses this object's existing file lock."""
        import fcntl
        with self._start_lock, self._lock:
            depth = getattr(self, '_owner_transaction_depth', 0)
            if depth:
                self._owner_transaction_depth = depth + 1
                try:
                    yield
                finally:
                    self._owner_transaction_depth -= 1
                return
            if any(p.is_symlink() for p in (self.home, *self.home.parents)):
                raise NativeSDKError('native_invalid_paths')
            self.home.mkdir(parents=True, exist_ok=True, mode=0o700)
            path = self.home / '.product-native-owner.lock'
            descriptor = os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
            try:
                info = os.fstat(descriptor)
                if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_uid != os.getuid():
                    raise NativeSDKError('native_home_not_owned')
                fcntl.flock(descriptor, fcntl.LOCK_EX)
                if path.stat().st_ino != info.st_ino:
                    raise NativeSDKError('native_home_not_owned')
                self._owner_transaction_depth = 1
                try:
                    yield
                finally:
                    self._owner_transaction_depth = 0
            finally:
                os.close(descriptor)

    @staticmethod
    def _platform_json(raw):
        def unique(pairs):
            value = {}
            for key, item in pairs:
                if key in value:
                    raise ValueError
                value[key] = item
            return value
        try:
            return json.loads(raw, object_pairs_hook=unique,
                parse_constant=lambda value: (_ for _ in ()).throw(ValueError()))
        except (ValueError, TypeError, RecursionError, UnicodeError):
            raise NativeSDKError('platform_selection_invalid') from None

    @staticmethod
    def _platform_bytes(path, *, limit=16 * 1024 * 1024):
        """Bounded ordinary-file read, with no cache or read-time mutation."""
        try:
            path = Path(path)
            if (not path.is_absolute() or '..' in path.parts
                    or any(p.is_symlink() for p in (path, *path.parents))):
                raise ValueError
            descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
            with os.fdopen(descriptor, 'rb') as stream:
                before = os.fstat(stream.fileno())
                if not stat.S_ISREG(before.st_mode) or before.st_nlink != 1 or before.st_size > limit:
                    raise ValueError
                raw = stream.read(limit + 1)
                after = os.fstat(stream.fileno())
                identity = lambda st: (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns)
                if len(raw) > limit or identity(before) != identity(after) or identity(after) != identity(path.stat()):
                    raise ValueError
                return raw
        except (ValueError, OSError, TypeError):
            raise NativeSDKError('platform_selection_file_changed') from None

    @staticmethod
    def _platform_digest(value):
        try:
            raw = json.dumps(value, ensure_ascii=False, sort_keys=True,
                separators=(',', ':'), allow_nan=False).encode()
            return hashlib.sha256(raw).hexdigest()
        except (ValueError, TypeError, RecursionError):
            raise NativeSDKError('platform_selection_invalid') from None

    @classmethod
    def _platform_reference(cls, reference):
        if (type(reference) is not dict or set(reference) != {'path', 'sha256'}
                or type(reference['path']) is not str or type(reference['sha256']) is not str
                or re.fullmatch('[0-9a-f]{64}', reference['sha256']) is None):
            raise NativeSDKError('platform_selection_reference_invalid')
        if hashlib.sha256(cls._platform_bytes(reference['path'], limit=256 * 1024 * 1024)).hexdigest() != reference['sha256']:
            raise NativeSDKError('platform_selection_reference_changed')

    @classmethod
    def _platform_build(cls, item, *, build_root=None):
        fields = {'build_id', 'frontend', 'compatibility'}
        if type(item) is not dict or set(item) != fields:
            raise NativeSDKError('platform_selection_build_invalid')
        identity = item['build_id']
        if type(identity) is not str or re.fullmatch('[A-Za-z0-9][A-Za-z0-9._-]{0,127}', identity) is None:
            raise NativeSDKError('platform_selection_build_invalid')
        compatibility = item['compatibility']
        if (type(compatibility) is not dict or set(compatibility) != {'api', 'drafts'}
                or any(type(compatibility[key]) is not int or compatibility[key] != 1 for key in compatibility)):
            raise NativeSDKError('platform_selection_incompatible')
        receipt = item['frontend']
        if type(receipt) is not dict or set(receipt) != {'path', 'files', 'index_sha256'} or type(receipt['path']) is not str:
            raise NativeSDKError('platform_selection_frontend_invalid')
        root = Path(receipt['path'])
        if (not root.is_absolute() or '..' in root.parts or not root.is_dir()
                or any(p.is_symlink() for p in (root, *root.parents))
                or build_root is not None and (root == Path(build_root) or not root.is_relative_to(Path(build_root)))):
            raise NativeSDKError('platform_selection_frontend_invalid')
        files = receipt['files']
        if type(files) is not dict or not 1 <= len(files) <= 10000:
            raise NativeSDKError('platform_selection_inventory_invalid')
        for name, digest in files.items():
            if (type(name) is not str or not name or len(name) > 1000 or name.startswith('/')
                    or '\\' in name or any(c in name for c in ('\0', '\r', '\n'))
                    or any(part in ('', '.', '..') for part in name.split('/'))
                    or type(digest) is not str or re.fullmatch('[0-9a-f]{64}', digest) is None):
                raise NativeSDKError('platform_selection_inventory_invalid')
        actual = {}
        total = 0
        for path in root.rglob('*'):
            if path.is_symlink() or not (path.is_dir() or path.is_file()):
                raise NativeSDKError('platform_selection_inventory_invalid')
            if path.is_file():
                name = path.relative_to(root).as_posix()
                if name not in files:
                    raise NativeSDKError('platform_selection_inventory_changed')
                raw = cls._platform_bytes(path, limit=64 * 1024 * 1024)
                total += len(raw)
                if total > 1024 * 1024 * 1024:
                    raise NativeSDKError('platform_selection_inventory_invalid')
                actual[name] = hashlib.sha256(raw).hexdigest()
        if actual != files or files.get('index.html') != receipt['index_sha256']:
            raise NativeSDKError('platform_selection_inventory_changed')
        manifest = cls._platform_json(cls._platform_bytes(root / 'build-manifest.json'))
        if (type(manifest) is not dict or type(manifest.get('schemaVersion')) is not int
                or manifest['schemaVersion'] != 1 or manifest.get('buildId') != identity
                or manifest.get('compatibility', compatibility) != compatibility
                or 'assetBase' in manifest and 'compatibility' not in manifest):
            raise NativeSDKError('platform_selection_manifest_invalid')
        entry = manifest.get('entryAsset')
        base = manifest.get('assetBase', '/')
        if (type(entry) is not str or not entry.startswith('assets/') or not entry.endswith('.js')
                or entry not in files or base not in ('/', '/web-builds/' + identity + '/')
                or (base + entry).encode() not in cls._platform_bytes(root / 'index.html')):
            raise NativeSDKError('platform_selection_manifest_invalid')
        return item

    @classmethod
    def _validate_platform_selection(cls, value, *, backend=None, sdk=None, build_root=None, now=None):
        if (type(value) is not dict or set(value) != {'schema', 'revision', 'backend', 'sdk', 'current', 'retained'}
                or value['schema'] != 'dsh-web-selection/v1' or type(value['revision']) is not int
                or not 1 <= value['revision'] <= 2**53 - 1 or value['retained'] != []):
            raise NativeSDKError('platform_selection_invalid')
        for key, expected in (('backend', backend), ('sdk', sdk)):
            cls._platform_reference(value[key])
            if expected is not None and value[key] != expected:
                raise NativeSDKError('platform_selection_binding_changed')
        cls._platform_build(value['current'], build_root=build_root)
        return value

    @staticmethod
    def _validate_owner_catalog(catalog):
        if catalog is not None:
            if (not isinstance(catalog,dict) or catalog.get('state') not in {'pending','applied'}
                    or not isinstance(catalog.get('catalog'),dict)
                    or set(catalog['catalog'])!={'path','sha256'}
                    or not isinstance(catalog['catalog']['path'],str)
                    or not re.fullmatch('[0-9a-f]{64}',catalog['catalog'].get('sha256',''))):
                raise NativeSDKError('native_home_not_owned')
            withdrawn=catalog.get('withdrawn',[])
            if (type(withdrawn) is not list or len(withdrawn)>256
                    or any(type(key) is not str or re.fullmatch('[a-z][a-z0-9_-]{0,63}',key) is None for key in withdrawn)
                    or withdrawn!=sorted(set(withdrawn))):
                raise NativeSDKError('native_home_not_owned')

    def _platform_owner_record(self):
        marker = self.home / '.product-native-owner.json'
        raw = self._platform_bytes(marker)
        owner = self._platform_json(raw)
        required = {'schema_version', 'profile', 'installation', 'patch_sha256'}
        allowed = required | {'approved_catalog', 'approved_append', 'approved_evolution',
                              'upgrade_from_patch_sha256', 'platform_selection'}
        if (type(owner) is not dict or not required <= set(owner) or set(owner) - allowed
                or type(owner['schema_version']) is not int or owner['schema_version'] != 1
                or owner['profile'] != self.profile or owner['installation'] != str(self.installation)
                or type(owner['patch_sha256']) is not str or re.fullmatch('[0-9a-f]{64}', owner['patch_sha256']) is None):
            raise NativeSDKError('native_home_not_owned')
        self._validate_owner_catalog(owner.get('approved_catalog'))
        return owner, raw

    def read_platform_selection(self, *, backend, sdk, now=None):
        """Read the unique owner projection; never initialize or repair it."""
        self._platform_reference(backend)
        self._platform_reference(sdk)
        owner, raw = self._platform_owner_record()
        value = owner.get('platform_selection')
        if 'platform_selection' in owner:
            self._validate_platform_selection(value, backend=backend, sdk=sdk, now=now)
        if self._platform_bytes(self.home / '.product-native-owner.json') != raw:
            raise NativeSDKError('platform_selection_cas_changed')
        return {'owner_sha256': hashlib.sha256(raw).hexdigest(), 'selection': value}

    def preview_platform_selection(self, request, *, backend, sdk, build_root, now=None):
        """Validate the exact current and proposed build before the owner CAS."""
        expected = {'schema', 'base_revision', 'expected_owner_sha256', 'backend', 'sdk', 'target', 'retention_seconds'}
        if (type(request) is not dict or set(request) != expected
                or request['schema'] != 'dsh-web-selection-request/v1'
                or type(request['base_revision']) is not int or request['base_revision'] < 1
                or request['backend'] != backend or request['sdk'] != sdk
                or type(request['retention_seconds']) is not int or request['retention_seconds'] != 0):
            raise NativeSDKError('platform_selection_request_invalid')
        current = self.read_platform_selection(backend=backend, sdk=sdk, now=now)
        selection = current['selection']
        if (selection is None or current['owner_sha256'] != request['expected_owner_sha256']
                or selection['revision'] != request['base_revision']):
            raise NativeSDKError('platform_selection_cas_changed')
        self._validate_platform_selection(selection, backend=backend, sdk=sdk, build_root=build_root, now=now)
        target = self._platform_build(request['target'], build_root=build_root)
        if selection['current']['build_id'] == target['build_id'] and selection['current'] != target:
            raise NativeSDKError('platform_selection_build_conflict')
        return {'schema': 'dsh-web-selection-preview/v1', 'request': json.loads(json.dumps(request)),
                'target_sha256': self._platform_digest(target),
                'selection_before': json.loads(json.dumps(selection)),
                'selection_before_sha256': self._platform_digest(selection)}

    @_owner_transaction
    def apply_platform_selection(self, preview, *, backend, sdk, build_root, now=None):
        """Compare and commit under the same lock used by every owner writer."""
        if type(preview) is not dict or 'request' not in preview:
            raise NativeSDKError('platform_selection_preview_invalid')
        checked = self.preview_platform_selection(preview['request'], backend=backend, sdk=sdk, build_root=build_root, now=now)
        if checked != preview:
            raise NativeSDKError('platform_selection_preview_invalid')
        owner, raw = self._platform_owner_record()
        request = checked['request']
        if hashlib.sha256(raw).hexdigest() != request['expected_owner_sha256']:
            raise NativeSDKError('platform_selection_cas_changed')
        selection = owner['platform_selection']
        timestamp = int(time.time() if now is None else now)
        changed = selection['current'] != request['target']
        if changed:
            selection = {**selection, 'revision': selection['revision'] + 1,
                         'current': request['target'], 'retained': []}
            self._validate_platform_selection(selection, backend=backend, sdk=sdk, build_root=build_root, now=now)
            owner['platform_selection'] = selection
            self._write_home_files([('.product-native-owner.json', json.dumps(owner, sort_keys=True))])
        committed = self.read_platform_selection(backend=backend, sdk=sdk, now=now)
        return {**committed, 'schema': 'dsh-web-selection-result/v1', 'committed_at': timestamp,
                'target_sha256': checked['target_sha256'], 'selection_sha256': self._platform_digest(selection), 'changed': changed}

    @classmethod
    def preserve_platform_selection_owner(cls, before, after):
        """Typed projection for existing maintenance owner reconstruction."""
        if type(before) is not dict or type(after) is not dict:
            raise NativeSDKError('native_home_not_owned')
        result = json.loads(json.dumps(after))
        if 'platform_selection' not in before:
            if 'platform_selection' in after:
                raise NativeSDKError('platform_selection_cold_initial_required')
            return result
        value = before['platform_selection']
        cls._validate_platform_selection(value)
        if 'platform_selection' in after and after['platform_selection'] != value:
            raise NativeSDKError('platform_selection_cas_changed')
        result['platform_selection'] = json.loads(json.dumps(value))
        return result

    @classmethod
    def prepare_platform_selection_cold_profile(cls, before, *, old_native_root,
            new_native_root, selection, previous_selection=None,
            before_owner_sha256=None, reverse=False):
        """Pure exact URI projection for initial selection or precise same-generation rebind.

        This produces bytes for the original approved maintenance plan. It does
        not authorize maintenance, write HOME, or infer an installed selection.
        """
        names = {'cordis.patch.yml', '.product-native-owner.json', 'product-owned.json'}
        if (type(before) is not dict or set(before) != names or type(reverse) is not bool
                or any(type(raw) is not bytes or not 0 < len(raw) <= 16 * 1024 * 1024 for raw in before.values())):
            raise NativeSDKError('platform_selection_cold_profile_invalid')
        cls._validate_platform_selection(selection)
        rebind = previous_selection is not None
        if rebind:
            cls._validate_platform_selection(previous_selection)
            if (selection['revision'] != previous_selection['revision'] + 1
                    or selection['current'] != previous_selection['current']
                    or selection['retained'] != previous_selection['retained']
                    or all(selection[k] == previous_selection[k] for k in ('backend', 'sdk'))):
                raise NativeSDKError('platform_selection_rebind_target_changed')
        elif selection['revision'] != 1 or selection['retained']:
            raise NativeSDKError('platform_selection_cold_initial_required')
        if rebind or before_owner_sha256 is not None:
            if (type(before_owner_sha256) is not str
                    or re.fullmatch('[0-9a-f]{64}', before_owner_sha256) is None
                    or hashlib.sha256(before['.product-native-owner.json']).hexdigest() != before_owner_sha256):
                raise NativeSDKError('platform_selection_cold_owner_changed')
        old, new = Path(old_native_root), Path(new_native_root)
        source_selection = selection if reverse else previous_selection
        target_selection = previous_selection if reverse else selection
        if ((not rebind and old == new) or any(not p.is_absolute() or '..' in p.parts
                or p.name != '_native' or p.parent.name != 'dsh_plugin_runtime' for p in (old, new))
                or source_selection is not None and old.parent.parent.name != source_selection['sdk']['sha256']
                or target_selection is not None and new.parent.parent.name != target_selection['sdk']['sha256']):
            raise NativeSDKError('platform_selection_cold_sdk_changed')
        owner = cls._platform_json(before['.product-native-owner.json'])
        required = {'schema_version', 'profile', 'installation', 'patch_sha256'}
        if (type(owner) is not dict or not required <= set(owner)
                or set(owner) - required - {'approved_catalog', 'approved_evolution', 'approved_append', 'platform_selection'}
                or type(owner['schema_version']) is not int or owner['schema_version'] != 1
                or type(owner['profile']) is not str or type(owner['installation']) is not str
                or (owner.get('platform_selection') != source_selection
                    if source_selection is not None else 'platform_selection' in owner)):
            raise NativeSDKError('platform_selection_cold_predecessor_changed')
        detached = object.__new__(cls)
        cls._validate_owner_catalog(owner.get('approved_catalog'))
        detached.profile = owner['profile']; detached.installation = Path(owner['installation'])
        patch = cls._platform_json(before['cordis.patch.yml'])
        detached._product_entries = cls._approved_initial(patch)
        owner = dict(owner); owner.pop('platform_selection', None)
        source = {n: {'text': raw.decode('utf-8'), 'mode': 0o600} for n, raw in before.items()}
        source['.product-native-owner.json']['text'] = json.dumps(owner, sort_keys=True)
        projected = detached._sdk_upgrade_after(source, old, new)
        after_owner = cls._platform_json(projected['.product-native-owner.json']['text'].encode())
        if target_selection is not None:
            after_owner['platform_selection'] = json.loads(json.dumps(target_selection))
        projected['.product-native-owner.json']['text'] = json.dumps(after_owner, ensure_ascii=False, sort_keys=True)
        return {n: row['text'].encode('utf-8') for n, row in projected.items()}

    @_owner_transaction
    def commit_platform_selection_cold_profile(self, before, after, *, old_native_root,
            new_native_root, selection, process_ids, stopped, previous_selection=None,
            before_owner_sha256=None, reverse=False, repair=False, modes=None):
        """Original maintenance owns authorization, stopped proof and recovery log."""
        expected = self.prepare_platform_selection_cold_profile(before, old_native_root=old_native_root,
            new_native_root=new_native_root, selection=selection,
            previous_selection=previous_selection, before_owner_sha256=before_owner_sha256,
            reverse=reverse)
        if (type(after) is not dict or set(after) != set(expected) or type(repair) is not bool
                or any(type(raw) is not bytes or not 0 < len(raw) <= 16 * 1024 * 1024 for raw in after.values())
                or any(self._platform_json(after[n]) != self._platform_json(expected[n]) for n in after)):
            raise NativeSDKError('platform_selection_cold_target_changed')
        for values in (before, after):
            owner = self._platform_json(values['.product-native-owner.json'])
            if owner['profile'] != self.profile or owner['installation'] != str(self.installation):
                raise NativeSDKError('native_home_not_owned')
        if not process_ids: raise NativeSDKError('platform_selection_cold_stopped_proof_required')
        self._sdk_upgrade_stopped(process_ids, stopped)
        modes = {n: 0o600 for n in before} if modes is None else dict(modes)
        if set(modes) != set(before) or any(type(v) is not int or not 0 <= v <= 0o777 for v in modes.values()):
            raise NativeSDKError('platform_selection_cold_modes_invalid')
        for name in before:
            path = self.home / name; actual = self._platform_bytes(path); info = path.stat()
            allowed = (before[name], after[name]) if repair else (before[name],)
            if actual not in allowed or info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != modes[name]:
                raise NativeSDKError('platform_selection_cold_cas_changed')
            modes[name] = stat.S_IMODE(info.st_mode)
        self._sdk_upgrade_stopped(process_ids, stopped)
        self._write_home_files([(n, after[n].decode('utf-8'), modes[n])
            for n in ('product-owned.json', 'cordis.patch.yml', '.product-native-owner.json')])
        if any(self._platform_bytes(self.home / n) != raw for n, raw in after.items()):
            raise NativeSDKError('platform_selection_cold_commit_incomplete')
        return {'state': 'applied', 'selection_initialized': not reverse}

    @_owner_transaction
    def _prepare_home(self):
        migration = self.home / '.product-sdk-upgrade.json'
        if migration.exists() or migration.is_symlink():
            try:
                self._sdk_upgrade_decode_journal(self._sdk_upgrade_read(
                    migration, max_bytes=_SDK_UPGRADE_JOURNAL_LIMIT), terminal=True)
            except (ValueError, OSError, KeyError, TypeError):
                raise NativeSDKError('native_sdk_upgrade_recovery_required') from None
        config = {'anchor': str(self.installation / 'package.json')}
        if not self.models_enabled:config['models_enabled'] = False
        entries = [{'id': 'product-entry', 'name': str(self._entry), 'config': config}]
        if self._product_entries is not None:
            entries += [
                {'id': 'product-owned', 'name': 'cordis:include', 'config': {
                    'path': str(self.home / 'product-owned.json'), 'initial': self._product_entries}},
                {'id': 'product-governance', 'name': str(self._entry.parent.parent / 'cordis-bridge/governance.mjs'),
                 'config': {'managed_entry_id': 'product-owned', 'storage_root': str(self.home)}}]
        patch = [
                 {'id': 'sdk-jsonrpc-server', 'disabled': True},
                 {'id': 'session-log-deepseek', 'disabled': True},
                 {'id': 'agent-instructions', 'config': {
                     'projectRootMarkers': ['.product-native-root'], 'maxBytes': 65536}},
                 # Registered platform results are complete and frame-bounded.
                 # Generic middle pruning would destroy JSON and business clauses.
                 {'id': 'tool-result-pruner', 'config': {'thresholdChars': 4 * 1024 * 1024}},
                 {'id': 'session-telemetry-otel', 'config': {'mode': 'DISABLED'}},
                 {'insert': entries}]
        raw = json.dumps(patch, ensure_ascii=False, sort_keys=True)
        owner = {'schema_version': 1, 'profile': self.profile, 'installation': str(self.installation),
                 'patch_sha256': hashlib.sha256(raw.encode()).hexdigest()}
        marker = self.home / '.product-native-owner.json'
        if self._approved_provider_retirement is not None and not marker.exists():
            raise NativeSDKError('native_home_not_owned')
        self.home.mkdir(parents=True, exist_ok=True)
        try:
            evolved = marker.exists() and self._prepare_evolution(marker, patch, raw, owner)
        except (ValueError, KeyError, TypeError, AttributeError):
            raise NativeSDKError('native_home_not_owned') from None
        if evolved:
            pass
        elif marker.exists():
            try:
                saved_owner = self._read_home_owner(marker)
                saved_patch = json.loads((self.home / 'cordis.patch.yml').read_text())
                saved_hash = hashlib.sha256(json.dumps(saved_patch, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
                control = saved_owner.pop('approved_append', None)
                if control is not None:
                    control_patch = saved_patch if saved_hash == saved_owner.get('patch_sha256') else patch
                    self._approved_append = self._check_approved_append(control, control_patch, saved_owner)
                    owner = {**owner, 'approved_append': control}
                    saved_owner = {**saved_owner, 'approved_append': control}
                valid = saved_owner == owner and saved_patch == patch
                previous_patch = [row for row in patch if row.get('id') != 'agent-instructions']
                previous_raw = json.dumps(previous_patch, ensure_ascii=False, sort_keys=True)
                previous_owner = {**owner, 'patch_sha256': hashlib.sha256(previous_raw.encode()).hexdigest()}
                upgrade = saved_owner == previous_owner and saved_patch in (previous_patch, patch)
                saved_hash = hashlib.sha256(json.dumps(saved_patch, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
                addition = (saved_owner == {**owner, 'patch_sha256': saved_hash}
                            and self._profile_append(saved_patch, patch))
                transition_hash = saved_owner.get('upgrade_from_patch_sha256')
                transition = (isinstance(transition_hash, str)
                              and re.fullmatch(r'[0-9a-f]{64}', transition_hash) is not None
                              and saved_owner == {**owner, 'upgrade_from_patch_sha256': transition_hash}
                              and control is not None and transition_hash == control['from_hash']
                              and (saved_patch == patch or
                                   saved_hash == transition_hash and self._profile_append(saved_patch, patch)))
            except Exception:
                valid = upgrade = addition = transition = False
            if addition:
                if self._approved_append and self._approved_append['state'] != 'applied':
                    raise NativeSDKError('native_home_not_owned')
                before = self._approved_initial(saved_patch)
                initial = self._approved_initial(patch)
                control = {'migration_id': hashlib.sha256((saved_hash + ':' + owner['patch_sha256']).encode()).hexdigest(),
                           'from_hash': saved_hash, 'old_approved_ids': [row['id'] for row in before],
                           'new_entries': initial[len(before):], 'state': 'pending'}
                self._approved_append = control
                self._save_home_patch(raw, {**owner, 'approved_append': control}, previous_patch_sha256=saved_hash)
            elif upgrade or transition:
                # Recover only an exact known previous profile or append boundary.
                self._save_home_patch(raw, owner)
            elif not valid:
                raise NativeSDKError('native_home_not_owned')
        elif any(p.name != '.product-native-owner.lock' for p in self.home.iterdir()):
            raise NativeSDKError('native_home_not_owned')
        else:
            self._save_home_patch(raw, owner)
        self.workspace.mkdir(parents=True, exist_ok=True)
        boundary = self.workspace / '.product-native-root'
        if boundary.is_symlink():
            raise NativeSDKError('native_invalid_paths')
        if not boundary.exists():
            descriptor = os.open(boundary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            os.close(descriptor)
        for path in (self.home / 'tmp', self.home / 'cache', self.home / 'agents'):
            path.mkdir(exist_ok=True)

    @_owner_transaction
    def _save_home_patch(self, raw, owner, *, previous_patch_sha256=None):
        owner=dict(owner)
        marker = self.home / '.product-native-owner.json'
        if marker.exists() or marker.is_symlink():
            current = self._platform_owner_record()[0]
            self._read_home_owner(marker)  # Validate both typed non-identity fields.
            existing = current.get('platform_selection')
            if self._catalog_deployment is None and 'approved_catalog' not in owner and 'approved_catalog' in current:
                owner['approved_catalog'] = current['approved_catalog']
            if existing is not None:
                self._validate_platform_selection(existing)
                if 'platform_selection' in owner and owner['platform_selection'] != existing:
                    raise NativeSDKError('platform_selection_cas_changed')
                owner['platform_selection'] = existing
        if self._catalog_deployment is not None:owner['approved_catalog']=self._catalog_deployment
        writes = [('cordis.patch.yml', raw),
                  ('.product-native-owner.json', json.dumps(owner, sort_keys=True))]
        if previous_patch_sha256 is not None:
            transition = {**owner, 'upgrade_from_patch_sha256': previous_patch_sha256}
            writes.insert(0, ('.product-native-owner.json', json.dumps(transition, sort_keys=True)))
        self._write_home_files(writes)

    @_owner_transaction
    def _write_home_files(self, writes):
        """Single atomic-file/fsync implementation for owned profile persistence."""
        for write in writes:
            name, content = write[:2]
            mode = write[2] if len(write) == 3 else 0o600
            temporary = None
            try:
                with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8',
                        dir=self.home, prefix='.native-config-', delete=False) as stream:
                    temporary = stream.name
                    os.fchmod(stream.fileno(), mode)
                    stream.write(content)
                    stream.flush()
                    os.fsync(stream.fileno())
                os.replace(temporary, self.home / name)
                # The journal must survive a process/power boundary before the
                # native loader receives permission to unload the first owner.
                descriptor=os.open(self.home,os.O_RDONLY|getattr(os,'O_DIRECTORY',0))
                try:os.fsync(descriptor)
                finally:os.close(descriptor)
            finally:
                if temporary is not None and os.path.exists(temporary):
                    os.unlink(temporary)

    @staticmethod
    def _sdk_upgrade_hash(value):
        return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
                                        separators=(',', ':'), allow_nan=False).encode()).hexdigest()

    @staticmethod
    def _sdk_upgrade_path(path, *, directory=False):
        import stat
        path = Path(path)
        if (not path.is_absolute() or str(path) != str(path.resolve())
                or any(p.is_symlink() for p in (path, *path.parents))):
            raise NativeSDKError('native_sdk_upgrade_unsafe_path')
        info = path.stat()
        if (not (stat.S_ISDIR(info.st_mode) if directory else stat.S_ISREG(info.st_mode))
                or info.st_uid != os.getuid() or info.st_mode & 0o022
                or not directory and info.st_nlink != 1):
            raise NativeSDKError('native_sdk_upgrade_unsafe_path')
        return path

    @classmethod
    def _sdk_upgrade_read(cls, path, *, max_bytes=_SDK_UPGRADE_FILE_LIMIT):
        if cls._sdk_upgrade_path(path).stat().st_size > max_bytes:
            raise NativeSDKError('native_sdk_upgrade_oversize')
        raw, mode = cls._sdk_upgrade_bytes(path, max_bytes=max_bytes)
        return {'text': raw.decode('utf-8'), 'mode': mode}

    @staticmethod
    def _sdk_upgrade_journal(value):
        raw = json.dumps(value, ensure_ascii=False, sort_keys=True)
        if len(raw.encode('utf-8')) > _SDK_UPGRADE_JOURNAL_LIMIT:
            raise NativeSDKError('native_sdk_upgrade_oversize')
        return raw

    def _sdk_upgrade_previous_journal(self, plan, *, verify_next=False, source_path=None):
        previous = plan.get('previous_journal')
        if previous is None: return None
        path = None
        if type(previous) is dict and previous.get('kind') == 'sdk-upgrade-journal-ref/v1':
            row = self._sdk_upgrade_ref(previous, plan, source_path=source_path)
            path = previous['file']['path']
        else:
            row = previous
            # Legacy inline plans carry no trusted target-reader declaration.
            # Keep their original inline-v1/16MiB explicit-restore contract.
            if verify_next and (type(row) is not dict or type(row.get('text')) is not str
                    or len(row['text'].encode('utf-8')) > _SDK_UPGRADE_FILE_LIMIT):
                raise NativeSDKError('native_sdk_upgrade_previous_journal_invalid')
        value = self._sdk_upgrade_decode_journal(row, terminal=True, direct=verify_next, source_path=path)
        if verify_next and path is None and value['schema_version'] != 1:
            raise NativeSDKError('native_sdk_upgrade_previous_journal_invalid')
        return row

    @classmethod
    def _sdk_upgrade_bytes(cls, path, *, max_bytes):
        """Read one safe ordinary file and reject replacement during this read."""
        import stat
        path = cls._sdk_upgrade_path(path)
        descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
        try:
            before = os.fstat(descriptor)
            identity = lambda info: (info.st_dev, info.st_ino, info.st_size, info.st_mode,
                                     info.st_uid, info.st_nlink, info.st_mtime_ns, info.st_ctime_ns)
            if (identity(before) != identity(path.stat()) or not stat.S_ISREG(before.st_mode)
                    or before.st_uid != os.getuid() or before.st_mode & 0o022
                    or before.st_nlink != 1 or before.st_size > max_bytes):
                raise NativeSDKError('native_sdk_upgrade_unsafe_path')
            with os.fdopen(os.dup(descriptor), 'rb') as stream:
                raw = stream.read(max_bytes + 1)
            if len(raw) > max_bytes:
                raise NativeSDKError('native_sdk_upgrade_oversize')
            cls._sdk_upgrade_path(path)
            if (identity(before) != identity(os.fstat(descriptor))
                    or identity(before) != identity(path.stat()) or len(raw) != before.st_size):
                raise NativeSDKError('native_sdk_upgrade_cas_changed')
            return raw, before.st_mode & 0o777
        finally:
            os.close(descriptor)


    @staticmethod
    def _sdk_upgrade_reader_inventory(raw):
        """Validate the complete bounded wheel, its RECORD and exact Native inventory."""
        import base64
        import csv
        import io
        import stat
        import zipfile
        from pathlib import PurePosixPath
        from .native_assets import ASSETS
        result = {}; names = set(); total = 0
        with zipfile.ZipFile(io.BytesIO(raw)) as archive:
            if len(archive.infolist()) > 1024: raise ValueError
            for item in archive.infolist():
                name = item.filename; parts = PurePosixPath(name).parts
                if (not name or name.startswith('/') or '\\' in name or '\x00' in name
                        or any(part in ('', '.', '..') for part in name.rstrip('/').split('/'))
                        or len(name) > 512 or name in names or item.flag_bits & 1
                        or stat.S_IFMT(item.external_attr >> 16) not in (0, stat.S_IFREG, stat.S_IFDIR)
                        or not parts or not (parts[0] == 'dsh_plugin_runtime'
                            or re.fullmatch(r'dsh_plugin_runtime-[A-Za-z0-9_.+-]+\.dist-info', parts[0]))
                        or '__pycache__' in parts or name.endswith(('.pyc', '.pyo', '.pth'))):
                    raise ValueError
                names.add(name)
                if item.is_dir(): continue
                if not 0 <= item.file_size <= _SDK_UPGRADE_FILE_LIMIT: raise ValueError
                total += item.file_size
                if total > 128 * 1024 * 1024: raise ValueError
                with archive.open(item) as stream: data = stream.read(_SDK_UPGRADE_FILE_LIMIT + 1)
                if len(data) != item.file_size: raise ValueError
                result[name] = data
        records = [name for name in result if name.endswith('.dist-info/RECORD')]
        if len(records) != 1 or 'dsh_plugin_runtime/__init__.py' not in result: raise ValueError
        seen = set()
        for row in csv.reader(io.StringIO(result[records[0]].decode('utf-8'))):
            if len(row) != 3 or row[0] in seen or row[0] not in result: raise ValueError
            name, digest, size = row; seen.add(name)
            if name == records[0]:
                if digest or size: raise ValueError
            else:
                data = result[name]
                expected = 'sha256=' + base64.urlsafe_b64encode(hashlib.sha256(data).digest()).decode().rstrip('=')
                if digest != expected or size != str(len(data)): raise ValueError
        if seen != set(result): raise ValueError
        native = json.loads(result['dsh_plugin_runtime/_native/SHA256.json'])
        if type(native) is not dict or set(native) != set(ASSETS): raise ValueError
        if {name.removeprefix('dsh_plugin_runtime/_native/') for name in result
                if name.startswith('dsh_plugin_runtime/_native/') and name != 'dsh_plugin_runtime/_native/SHA256.json'} != set(ASSETS):
            raise ValueError
        if any(hashlib.sha256(result['dsh_plugin_runtime/_native/' + name]).hexdigest() != digest
               for name, digest in native.items()): raise ValueError
        return result


    @classmethod
    def sdk_upgrade_journal_reader(cls, wheel):
        """Read a trusted parent wheel's bound declaration, never execute its code.

        The canonical operator must separately authorize this exact old parent.
        This verifies bytes and declared capability, not arbitrary Python semantics.
        """
        import ast
        import csv
        import zipfile
        try:
            if (type(wheel) is not dict or set(wheel) != {'path', 'bytes', 'sha256'}
                    or type(wheel['path']) is not str or type(wheel['bytes']) is not int
                    or not 0 < wheel['bytes'] <= 64 * 1024 * 1024
                    or type(wheel['sha256']) is not str or re.fullmatch('[0-9a-f]{64}', wheel['sha256']) is None):
                raise ValueError
            raw, _ = cls._sdk_upgrade_bytes(wheel['path'], max_bytes=64 * 1024 * 1024)
            if len(raw) != wheel['bytes'] or hashlib.sha256(raw).hexdigest() != wheel['sha256']: raise ValueError
            inventory = cls._sdk_upgrade_reader_inventory(raw)
            source = inventory['dsh_plugin_runtime/native_process.py']
            digest = hashlib.sha256(source).hexdigest()
            tree = ast.parse(source)
            fixed = 'SDK_UPGRADE_READER_CAPABILITIES'
            stores = [n for n in ast.walk(tree) if isinstance(n, ast.Name) and n.id == fixed and isinstance(n.ctx, ast.Store)]
            declarations = [n for n in tree.body if isinstance(n, ast.Assign) and len(n.targets) == 1
                            and isinstance(n.targets[0], ast.Name) and n.targets[0].id == fixed]
            legacy = {'298a81f5d0c5c5fe83f44602fcab44756502797ed37f87b568171e70333bfdcc': 16 * 1024 * 1024,
                      '1ae8e27f709b9c440248793c6e01b19b6397652b3e4a587197f39ead6f47d88c': 32 * 1024 * 1024}
            if not stores and digest in legacy:
                capability = {'schema_version': 1, 'formats': ['inline-v1'], 'max_journal_bytes': legacy[digest]}
            else:
                if len(stores) != 1 or len(declarations) != 1 or not isinstance(declarations[0].value, ast.Dict): raise ValueError
                node = declarations[0].value
                keys = [ast.literal_eval(key) for key in node.keys]
                if len(keys) != 3 or len(set(keys)) != 3: raise ValueError
                capability = ast.literal_eval(node)
            if (type(capability) is not dict or set(capability) != {'schema_version', 'formats', 'max_journal_bytes'}
                    or type(capability['schema_version']) is not int or capability['schema_version'] != 1
                    or type(capability['formats']) is not list
                    or capability['formats'] not in (['inline-v1'], ['inline-v1', 'history-ref-v1'])
                    or type(capability['max_journal_bytes']) is not int
                    or capability['max_journal_bytes'] not in (16 * 1024 * 1024, 32 * 1024 * 1024)):
                raise ValueError
            return {'wheel': dict(wheel), 'native_process_sha256': digest, 'capability': capability}
        except (OSError, ValueError, KeyError, TypeError, SyntaxError, UnicodeError, RuntimeError,
                zipfile.BadZipFile, csv.Error, EOFError, NotImplementedError, RecursionError):
            raise NativeSDKError('native_sdk_upgrade_reader_invalid') from None


    def _sdk_upgrade_plan_shape(self, plan, *, completed=False):
        common = {'schema_version', 'home', 'home_identity', 'old_native_root', 'new_native_root',
                  'before', 'after', 'previous_journal', 'digest'}
        if type(plan) is not dict: raise ValueError
        version = plan.get('schema_version')
        assets = {'native_assets'} if version == 1 else {'old_native_assets', 'new_native_assets', 'approved_native_transition'}
        if type(version) is not int or version not in (1, 2) or not assets <= set(plan):
            raise ValueError
        source_transition = (self._sdk_upgrade_transition(plan['old_native_assets'],
            plan['new_native_assets'], plan['approved_native_transition']) if version == 2 else False)
        extra = {'source_scope_initialization'} if source_transition else set()
        if source_transition:
            seed = plan.get('source_scope_initialization')
            if (type(seed) is not dict or set(seed) != {'schema_version', 'seed'}
                    or type(seed['schema_version']) is not int or seed['schema_version'] != 1
                    or type(seed['seed']) is not str or re.fullmatch('[0-9a-f]{64}', seed['seed']) is None):
                raise ValueError
        info = self.home.stat()
        identity = plan.get('home_identity')
        # Completed history survives a remount's volatile device number, never
        # a different HOME/inode. Current transaction validation stays full CAS.
        if (type(version) is not int or version not in (1, 2) or set(plan) != common | assets | extra
                or plan['home'] != str(self.home) or type(identity) is not list or len(identity) != 2
                or any(type(part) is not int or part <= 0 for part in identity)
                or identity[1] != info.st_ino or not completed and identity[0] != info.st_dev
                or self._sdk_upgrade_hash({k: v for k, v in plan.items() if k != 'digest'}) != plan['digest']):
            raise ValueError


    def _sdk_upgrade_decode_journal(self, row, *, terminal=False, direct=True, source_path=None):
        try:
            if (type(row) is not dict or set(row) != {'text', 'mode'} or type(row['text']) is not str
                    or type(row['mode']) is not int or row['mode'] != 0o600
                    or len(row['text'].encode('utf-8')) > _SDK_UPGRADE_JOURNAL_LIMIT): raise ValueError
            value = json.loads(row['text'])
            if type(value) is not dict or set(value) != {'schema_version', 'state', 'plan'}: raise ValueError
            version = value['schema_version']; state = value['state']; plan = value['plan']
            self._sdk_upgrade_plan_shape(plan, completed=state in {
                'applied', 'rolled_back', 'applied_history', 'rolled_back_history'})
            history = type(plan['previous_journal']) is dict and plan['previous_journal'].get('kind') == 'sdk-upgrade-journal-ref/v1'
            states = {'applied_history', 'rolled_back_history'} if history else {'applied', 'rolled_back'}
            if not terminal: states |= {'pending_history' if history else 'pending'}
            if type(version) is not int or version != (2 if history else 1) or state not in states: raise ValueError
            if direct: self._sdk_upgrade_previous_journal(plan, source_path=source_path)
            return value
        except NativeSDKError:
            # Preserve the current Native transition's stable rejection codes.
            raise
        except (OSError, ValueError, KeyError, TypeError, UnicodeError):
            raise NativeSDKError('native_sdk_upgrade_previous_journal_invalid') from None


    def _sdk_upgrade_ref(self, reference, plan, *, source_path=None):
        try:
            if (type(reference) is not dict or set(reference) != {'kind', 'file', 'mode', 'restore_reader'}
                    or reference['kind'] != 'sdk-upgrade-journal-ref/v1'
                    or type(reference['mode']) is not int or reference['mode'] != 0o600): raise ValueError
            record = reference['file']
            if (type(record) is not dict or set(record) != {'path', 'bytes', 'sha256'}
                    or type(record['path']) is not str or type(record['bytes']) is not int
                    or not 0 < record['bytes'] <= _SDK_UPGRADE_JOURNAL_LIMIT
                    or type(record['sha256']) is not str or re.fullmatch('[0-9a-f]{64}', record['sha256']) is None): raise ValueError
            directory = self.home.parent / 'sdk-upgrade-history'
            self._sdk_upgrade_path(directory, directory=True)
            if directory.stat().st_mode & 0o777 != 0o700: raise ValueError
            path = directory / (record['sha256'] + '.json')
            if record['path'] != str(path) or source_path is not None and str(path) == str(source_path): raise ValueError
            raw, mode = self._sdk_upgrade_bytes(path, max_bytes=_SDK_UPGRADE_JOURNAL_LIMIT)
            if mode != 0o600 or len(raw) != record['bytes'] or hashlib.sha256(raw).hexdigest() != record['sha256']: raise ValueError
            reader = reference['restore_reader']
            if (type(reader) is not dict or set(reader) != {'wheel', 'native_process_sha256', 'capability'}
                    or self._sdk_upgrade_hash(self.sdk_upgrade_journal_reader(reader['wheel'])) != self._sdk_upgrade_hash(reader)): raise ValueError
            installed, _ = self._sdk_upgrade_bytes(Path(plan['old_native_root']).parent / 'native_process.py', max_bytes=_SDK_UPGRADE_FILE_LIMIT)
            if hashlib.sha256(installed).hexdigest() != reader['native_process_sha256']: raise ValueError
            row = {'text': raw.decode('utf-8'), 'mode': mode}
            value = self._sdk_upgrade_decode_journal(row, terminal=True, direct=False, source_path=path)
            needed = 'history-ref-v1' if value['schema_version'] == 2 else 'inline-v1'
            if len(raw) > reader['capability']['max_journal_bytes'] or needed not in reader['capability']['formats']: raise ValueError
            return row
        except (OSError, ValueError, KeyError, TypeError, UnicodeError):
            raise NativeSDKError('native_sdk_upgrade_previous_journal_invalid') from None


    @staticmethod
    def _sdk_upgrade_envelope(plan, state):
        history = type(plan.get('previous_journal')) is dict and plan['previous_journal'].get('kind') == 'sdk-upgrade-journal-ref/v1'
        return {'schema_version': 2 if history else 1, 'state': state + ('_history' if history else ''), 'plan': plan}


    def capture_sdk_upgrade_history(self):
        """Capture the actual terminal journal for a trusted canonical freeze.

        Read only: no HOME/archival write, lock creation, RPC or model exposure.
        Returns exact text/mode after envelope, direct-original and current CAS.
        """
        try:
            self._sdk_upgrade_path(self.home, directory=True)
            marker = self.home / '.product-sdk-upgrade.json'
            row = self._sdk_upgrade_read(marker, max_bytes=_SDK_UPGRADE_JOURNAL_LIMIT)
            self._sdk_upgrade_decode_journal(row, terminal=True)
            if self._sdk_upgrade_read(marker, max_bytes=_SDK_UPGRADE_JOURNAL_LIMIT) != row:
                raise NativeSDKError('native_sdk_upgrade_cas_changed')
            return row
        except NativeSDKError:
            raise
        except (OSError, ValueError, KeyError, TypeError, UnicodeError):
            raise NativeSDKError('native_sdk_upgrade_history_unavailable') from None


    def _sdk_upgrade_files(self):
        return {name: self._sdk_upgrade_read(self.home / name) for name in
                ('.product-native-owner.json', 'cordis.patch.yml', 'product-owned.json')}

    @classmethod
    def _sdk_upgrade_assets(cls, root, expected):
        from .native_assets import ASSETS
        root = cls._sdk_upgrade_path(root, directory=True)
        if type(expected) is not dict or set(expected) != set(ASSETS):
            raise NativeSDKError('native_sdk_upgrade_inventory_invalid')
        actual = set()
        for path in root.rglob('*'):
            cls._sdk_upgrade_path(path, directory=path.is_dir())
            if path.is_file(): actual.add(path.relative_to(root).as_posix())
        if actual != set(ASSETS) | {'SHA256.json'}:
            raise NativeSDKError('native_sdk_upgrade_inventory_invalid')
        if json.loads((root / 'SHA256.json').read_text()) != expected:
            raise NativeSDKError('native_sdk_upgrade_inventory_invalid')
        for name in ASSETS:
            if hashlib.sha256((root / name).read_bytes()).hexdigest() != expected[name]:
                raise NativeSDKError('native_sdk_upgrade_native_bytes_changed')
        return root

    def _sdk_upgrade_after(self, before, old, new, *, source_scope_initialization=None):
        if set(before) != {'.product-native-owner.json', 'cordis.patch.yml', 'product-owned.json'}:
            raise NativeSDKError('native_sdk_upgrade_plan_invalid')
        owner = json.loads(before['.product-native-owner.json']['text'])
        if 'platform_selection' in owner:
            raise NativeSDKError('platform_selection_rebind_required')
        patch = json.loads(before['cordis.patch.yml']['text'])
        if (owner.get('profile') != self.profile or owner.get('installation') != str(self.installation)
                or owner.get('patch_sha256') != self._patch_hash(patch)
                or owner.get('upgrade_from_patch_sha256') is not None
                or self._approved_initial(patch) != self._product_entries):
            raise NativeSDKError('native_sdk_upgrade_home_changed')
        for field in ('approved_evolution', 'approved_append', 'approved_catalog'):
            if owner.get(field) is not None and owner[field].get('state') != 'applied':
                raise NativeSDKError('native_sdk_upgrade_pending_journal')
        entry = [r for block in patch for r in block.get('insert', []) if r.get('id') == 'product-entry']
        governance = [r for block in patch for r in block.get('insert', []) if r.get('id') == 'product-governance']
        if (len(entry) != 1 or entry[0]['name'] != str(old / 'native-agent/product-entry.mjs')
                or len(governance) != 1 or governance[0]['name'] != str(old / 'cordis-bridge/governance.mjs')):
            raise NativeSDKError('native_sdk_upgrade_home_changed')
        paths = {}
        for name in ('native-agent/product-entry.mjs', 'cordis-bridge/governance.mjs', 'cordis-bridge/python-service.mjs'):
            paths[str(old / name)] = str(new / name)
            paths[(old / name).as_uri()] = (new / name).as_uri()
        def copy(value): return json.loads(json.dumps(value))
        def entries(value):
            result = copy(value)
            if not isinstance(result, list): raise NativeSDKError('native_sdk_upgrade_home_changed')
            def visit(rows):
                for row in rows:
                    if not isinstance(row, dict): raise NativeSDKError('native_sdk_upgrade_home_changed')
                    name = row.get('name')
                    if name in paths: row['name'] = paths[name]
                    elif isinstance(name, str) and (str(old) in name or old.as_uri() in name):
                        raise NativeSDKError('native_sdk_upgrade_unknown_path')
                    if row.get('group') or row.get('name') == 'cordis:group':
                        children = row.get('config')
                        if not isinstance(children, list): raise NativeSDKError('native_sdk_upgrade_home_changed')
                        visit(children)
            visit(result)
            return result
        def profile(value):
            result = copy(value)
            for block in result:
                if 'insert' not in block: continue
                block['insert'] = entries(block['insert'])
                for row in block['insert']:
                    if row.get('id') == 'product-owned':
                        row['config']['initial'] = entries(row['config']['initial'])
            return result
        previous = None
        if owner.get('approved_evolution') is not None:
            previous = self._check_evolution(owner['approved_evolution'], patch, owner)
        if owner.get('approved_append') is not None:
            control = self._check_approved_append(owner['approved_append'], patch, owner)
            previous = json.loads(json.dumps(patch))
            row = next(r for b in previous for r in b.get('insert', []) if r.get('id') == 'product-owned')
            row['config']['initial'] = row['config']['initial'][:len(control['old_approved_ids'])]
        target = profile(patch); replacement = copy(owner)
        for field in ('approved_evolution', 'approved_append'):
            control = replacement.get(field)
            if control is not None:
                for key in ('old_entries', 'new_entries'):
                    if key in control: control[key] = entries(control[key])
                for retired in control.get('retired_entries', {}).values():
                    retired['declaration'] = entries([retired['declaration']])[0]
                    if retired.get('options') is not None:
                        retired['options'] = entries([retired['options']])[0]
        # Catalog and immutable business source receipts are never migrated.
        if replacement.get('approved_catalog') != owner.get('approved_catalog'):
            raise NativeSDKError('native_sdk_upgrade_business_journal_changed')
        replacement['patch_sha256'] = self._patch_hash(target)
        if previous is not None:
            for field in ('approved_evolution', 'approved_append'):
                if field in replacement:
                    control = replacement[field]
                    control['from_hash'] = self._patch_hash(profile(previous))
                    control['migration_id'] = hashlib.sha256((control['from_hash'] + ':' + replacement['patch_sha256']).encode()).hexdigest()
                    if field == 'approved_evolution': self._check_evolution(control, target, replacement)
                    else: self._check_approved_append(control, target, replacement)
        owned = entries(json.loads(before['product-owned.json']['text']))
        if source_scope_initialization is not None:
            import uuid
            seed = source_scope_initialization
            if (type(seed) is not dict or set(seed) != {'schema_version', 'seed'}
                    or type(seed['schema_version']) is not int or seed['schema_version'] != 1
                    or type(seed['seed']) is not str or re.fullmatch('[0-9a-f]{64}', seed['seed']) is None):
                raise NativeSDKError('native_sdk_upgrade_source_initialization_invalid')
            initial = self._approved_initial(target)
            declarations = {row['id']: row for row in initial}
            if len(declarations) != len(initial):
                raise NativeSDKError('native_sdk_upgrade_source_identity_invalid')
            seen, scopes = set(), set()
            info = self.home.stat()
            original = {name: self._sdk_upgrade_hash(row) for name, row in before.items()}
            def initialize(rows):
                for row in rows:
                    if row.get('group') or row.get('name') == 'cordis:group':
                        initialize(row['config']); continue
                    key = row.get('id'); declaration = declarations.get(key)
                    registration = row.get('config', {}).get('registration_id')
                    if (type(key) is not str or key in seen or declaration is None
                            or type(registration) is not str or not registration
                            or declaration.get('config', {}).get('registration_id') != registration
                            or row.get('name') != declaration.get('name')
                            or row.get('name') not in {str(new / 'cordis-bridge/python-service.mjs'),
                                                       (new / 'cordis-bridge/python-service.mjs').as_uri()}):
                        raise NativeSDKError('native_sdk_upgrade_source_identity_invalid')
                    seen.add(key)
                    if 'product_installation_scope' not in row:
                        identity = self._sdk_upgrade_hash({'home': str(self.home),
                            'home_identity': [info.st_dev, info.st_ino], 'before': original,
                            'entry_id': key, 'registration_id': registration})
                        digest = hashlib.sha256(b'dsh-source-installation-scope/v1\0'
                            + bytes.fromhex(seed['seed']) + identity.encode()).digest()
                        row['product_installation_scope'] = str(uuid.UUID(bytes=digest[:16], version=4))
                    scope = row['product_installation_scope']
                    if (type(scope) is not str or re.fullmatch(
                            '[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}', scope) is None
                            or scope.lower() in scopes):
                        raise NativeSDKError('native_sdk_upgrade_source_identity_invalid')
                    scopes.add(scope.lower())
            initialize(owned)
            if seen != set(declarations):
                raise NativeSDKError('native_sdk_upgrade_source_identity_invalid')
        after = {name: dict(row) for name, row in before.items()}
        for name, value in (('.product-native-owner.json', replacement), ('cordis.patch.yml', target), ('product-owned.json', owned)):
            after[name] = {'text': json.dumps(value, ensure_ascii=False, sort_keys=True), 'mode': 0o600}
        return after

    @staticmethod
    def _sdk_upgrade_transition(old_assets, new_assets, approved):
        """Reviewed product adapter transitions; never approve an observed diff."""
        from .native_assets import ASSETS
        allowed = {'path': 'cordis-bridge/governance.mjs',
            'old_sha256': '5a340a1a9aa22f175a1d822f71669e251d140f94ed1b39ec885627899a4898ac',
            'new_sha256': '9666b9d62640ca790aa1acab52e4b357a583c56fa1dea9c9b31674f812833388'}
        source = {'transitions': [
            {'path': 'cordis-bridge/governance.mjs',
             'old_sha256': '9666b9d62640ca790aa1acab52e4b357a583c56fa1dea9c9b31674f812833388',
             'new_sha256': 'b3856ad8c741b1c653650fa5f55324b07e4e30c8188b320835b8bf2e69171fa9'},
            {'path': 'cordis-bridge/python-service.mjs',
             'old_sha256': '8c0a2a878f5ec376c8956e5c5f10fca4ab9df2544ce55e56ed806fde9a9ed4aa',
             'new_sha256': '953ce454df5688934ee735aa8cf965afa0ac77c949ed1e5a48a685548eccaca1'}]}
        source_disabled = {'transitions': [dict(row) for row in source['transitions']]}
        source_disabled['transitions'][0]['new_sha256'] = '484632ec1f6dd258fd1f67337edbe545c162e7ccad7a60ed0993c7a69a9bf373'
        retirement = {'path': 'cordis-bridge/governance.mjs',
            'old_sha256': '484632ec1f6dd258fd1f67337edbe545c162e7ccad7a60ed0993c7a69a9bf373',
            'new_sha256': '30dea96910d76d3c272474501408bf22234f8a5a8b8a356c9e968594a611c378'}
        central = {'transitions': [{'path': 'cordis-bridge/governance.mjs', 'old_sha256': 'eb8f723c14b5657c9a7fbbc2fc4cc233c6d8200c1c588c697b546db5e179e11c', 'new_sha256': '484632ec1f6dd258fd1f67337edbe545c162e7ccad7a60ed0993c7a69a9bf373'}, {'path': 'cordis-bridge/python-service.mjs', 'old_sha256': '8c0a2a878f5ec376c8956e5c5f10fca4ab9df2544ce55e56ed806fde9a9ed4aa', 'new_sha256': 'ad43eac026eed79b008cfd57d42bbbf80f4db25a7a5db12ab38115bacc836e45'}, {'path': 'model-bridge/src/compatible.mjs', 'old_sha256': 'c38887af882401e095c0679d8216a84b25a9afdddc85f4872dabe83426befb9c', 'new_sha256': '9fc3e8ce48e880dda49e80654d20b12a302da44f16bf3ea7249503d6a2761d51'}, {'path': 'model-bridge/src/native.mjs', 'old_sha256': '3313eaa3a2fad8ccfcf303e43a280c9f515904b148f272576d50ef6bc4c74891', 'new_sha256': '4a4137a4d4ef6f82b16196c52b316c4ded33face14fbe12b37f52f1a2389da9c'}, {'path': 'model-bridge/src/server.mjs', 'old_sha256': 'b7ca5d4df582bcdf6186c608f0e222dc34437b2f6e7a76419d804b5cee063b2b', 'new_sha256': 'd7d37bf04c36233d23abf9d33be815a8101f2b38d6e6da89c33710b3d31ef391'}, {'path': 'native-agent/product-entry.mjs', 'old_sha256': '58d6e359ff1ff2d36c9f2ddda94cbae736ced931541d29c24b91e521bb36cc1b', 'new_sha256': '23ee74bed27b9ed31bd6aef10adc25fe73c31e15e455b979632fe0bd6390c26b'}]}
        source_transition = approved in (source, source_disabled, central)
        rows = [approved] if approved in (allowed, retirement) else approved['transitions'] if source_transition else []
        if (type(approved) is not dict or not rows
                or type(old_assets) is not dict or type(new_assets) is not dict
                or set(old_assets) != set(ASSETS) or set(new_assets) != set(ASSETS)
                or any(type(value) is not str or re.fullmatch('[0-9a-f]{64}', value) is None
                       for values in (old_assets, new_assets) for value in values.values())
                or {name for name in ASSETS if old_assets[name] != new_assets[name]} != {row['path'] for row in rows}
                or any(old_assets[row['path']] != row['old_sha256']
                       or new_assets[row['path']] != row['new_sha256'] for row in rows)):
            raise NativeSDKError('native_sdk_upgrade_transition_unapproved')
        return source_transition

    def plan_sdk_path_upgrade(self, target_native_root, native_assets, *,
                              new_native_assets=None, approved_native_transition=None, previous_journal_ref=None):
        """Explicit local maintenance; v1 stays same-bytes, v2 binds both inventories."""
        self._sdk_upgrade_path(self.home, directory=True)
        transition = new_native_assets is not None or approved_native_transition is not None
        source_transition = False
        if transition:
            source_transition = self._sdk_upgrade_transition(native_assets, new_native_assets, approved_native_transition)
        old = self._sdk_upgrade_assets(self._entry.parent.parent, native_assets)
        new = self._sdk_upgrade_assets(target_native_root, new_native_assets if transition else native_assets)
        if old == new: raise NativeSDKError('native_sdk_upgrade_not_needed')
        marker = self.home / '.product-sdk-upgrade.json'
        previous = self._sdk_upgrade_read(marker, max_bytes=_SDK_UPGRADE_JOURNAL_LIMIT) if marker.exists() or marker.is_symlink() else None
        if previous is not None:
            try: self._sdk_upgrade_decode_journal(previous, terminal=True)
            except ValueError: raise NativeSDKError('native_sdk_upgrade_recovery_required') from None
        if previous_journal_ref is not None:
            bound = {'old_native_root': str(old)}
            if previous is None or self._sdk_upgrade_ref(previous_journal_ref, bound) != previous:
                raise NativeSDKError('native_sdk_upgrade_cas_changed')
            previous = json.loads(json.dumps(previous_journal_ref, allow_nan=False))
        self._baseline_home_receipt()
        before = self._sdk_upgrade_files(); info = self.home.stat()
        initialization = {'schema_version': 1, 'seed': __import__('secrets').token_hex(32)} if source_transition else None
        value = {'schema_version': 2 if transition else 1, 'home': str(self.home),
                 'home_identity': [info.st_dev, info.st_ino],
                 'old_native_root': str(old), 'new_native_root': str(new),
                 'before': before, 'after': self._sdk_upgrade_after(before, old, new, source_scope_initialization=initialization), 'previous_journal': previous}
        if source_transition:
            value['source_scope_initialization'] = initialization
        if transition:
            value.update(old_native_assets=dict(native_assets), new_native_assets=dict(new_native_assets),
                         approved_native_transition=dict(approved_native_transition))
        else:
            value['native_assets'] = dict(native_assets)
        return {**value, 'digest': self._sdk_upgrade_hash(value)}

    def _sdk_upgrade_validate(self, plan, expected_digest):
        value = {k: v for k, v in plan.items() if k != 'digest'}
        common = {'schema_version','home','home_identity','old_native_root','new_native_root','before','after','previous_journal'}
        version = value.get('schema_version')
        if type(version) is not int or version not in (1, 2):
            raise NativeSDKError('native_sdk_upgrade_plan_changed')
        assets = {'native_assets'} if version == 1 else {'old_native_assets','new_native_assets','approved_native_transition'}
        if not assets <= set(value): raise NativeSDKError('native_sdk_upgrade_plan_changed')
        source_transition = (self._sdk_upgrade_transition(value['old_native_assets'], value['new_native_assets'], value['approved_native_transition'])
                             if version == 2 else False)
        extra = {'source_scope_initialization'} if source_transition else set()
        if source_transition and type(value.get('source_scope_initialization')) is not dict:
            raise NativeSDKError('native_sdk_upgrade_source_initialization_invalid')
        if (set(value) != common | assets | extra
                or plan.get('digest') != expected_digest or self._sdk_upgrade_hash(value) != expected_digest
                or value['home'] != str(self.home)):
            raise NativeSDKError('native_sdk_upgrade_plan_changed')
        self._sdk_upgrade_path(self.home, directory=True); info = self.home.stat()
        if value['home_identity'] != [info.st_dev, info.st_ino]:
            raise NativeSDKError('native_sdk_upgrade_home_changed')
        if version == 2:
            self._sdk_upgrade_transition(value['old_native_assets'], value['new_native_assets'], value['approved_native_transition'])
            old_assets, new_assets = value['old_native_assets'], value['new_native_assets']
        else:
            old_assets = new_assets = value['native_assets']
        old = self._sdk_upgrade_assets(value['old_native_root'], old_assets)
        new = self._sdk_upgrade_assets(value['new_native_root'], new_assets)
        if self._entry != old / 'native-agent/product-entry.mjs' or old == new:
            raise NativeSDKError('native_sdk_upgrade_plan_changed')
        if self._sdk_upgrade_after(value['before'], old, new,
                source_scope_initialization=value.get('source_scope_initialization')) != value['after']:
            raise NativeSDKError('native_sdk_upgrade_plan_changed')

        self._sdk_upgrade_previous_journal(plan)

    def _sdk_upgrade_stopped(self, process_ids, stopped):
        if (not isinstance(process_ids, (list, tuple)) or any(type(pid) is not int or pid <= 0 for pid in process_ids)
                or self.pid is not None or any(self._baseline_process_alive(pid) for pid in process_ids)
                or not callable(stopped) or stopped() is not True):
            raise NativeSDKError('native_sdk_upgrade_process_live')

    @_owner_transaction
    def apply_sdk_path_upgrade(self, plan, *, expected_digest, process_ids, stopped):
        """Explicit maintenance only; journal intent precedes every profile change."""
        import fcntl
        with self._start_lock, self._lock:
            self._sdk_upgrade_validate(plan, expected_digest)
            lock = self.home / '.product-sdk-upgrade.lock'
            descriptor = os.open(lock, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
            try:
                self._sdk_upgrade_path(lock)
                try: fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError: raise NativeSDKError('native_sdk_upgrade_busy') from None
                self._sdk_upgrade_stopped(process_ids, stopped)
                if self._sdk_upgrade_files() != plan['before']:
                    raise NativeSDKError('native_sdk_upgrade_cas_changed')
                marker = self.home / '.product-sdk-upgrade.json'
                current = self._sdk_upgrade_read(marker, max_bytes=_SDK_UPGRADE_JOURNAL_LIMIT) if marker.exists() or marker.is_symlink() else None
                if current is not None: self._sdk_upgrade_decode_journal(current, terminal=True)
                if current != self._sdk_upgrade_previous_journal(plan): raise NativeSDKError('native_sdk_upgrade_cas_changed')
                pending = self._sdk_upgrade_envelope(plan, 'pending')
                writes = [('.product-sdk-upgrade.json', self._sdk_upgrade_journal(pending))]
                writes += [(name, plan['after'][name]['text']) for name in ('product-owned.json', 'cordis.patch.yml', '.product-native-owner.json')]
                writes += [('.product-sdk-upgrade.json', self._sdk_upgrade_journal(self._sdk_upgrade_envelope(plan, 'applied')))]
                self._write_home_files(writes)
                if self._sdk_upgrade_files() != plan['after']: raise NativeSDKError('native_sdk_upgrade_incomplete')
                return {'state': 'applied', 'digest': expected_digest}
            finally:
                os.close(descriptor)

    @_owner_transaction
    def recover_sdk_path_upgrade(self, expected_digest, *, direction, process_ids, stopped,
                                 restore_previous_journal=False):
        """Resume or roll back only the exact recorded before/after boundary.

        History rollback without explicit restore retains rolled_back_history.
        Old inline readers reject it: their canonical start requires this method's
        explicit restore_previous_journal=True and a compatible bound original.
        """
        import fcntl
        if (direction not in {'complete', 'rollback'} or type(restore_previous_journal) is not bool
                or restore_previous_journal and direction != 'rollback'):
            raise NativeSDKError('native_sdk_upgrade_direction_invalid')
        with self._start_lock, self._lock:
            lock = self._sdk_upgrade_path(self.home / '.product-sdk-upgrade.lock')
            descriptor = os.open(lock, os.O_RDWR | os.O_NOFOLLOW)
            try:
                try: fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError: raise NativeSDKError('native_sdk_upgrade_busy') from None
                self._sdk_upgrade_stopped(process_ids, stopped)
                marker = self.home / '.product-sdk-upgrade.json'
                journal = self._sdk_upgrade_decode_journal(self._sdk_upgrade_read(marker, max_bytes=_SDK_UPGRADE_JOURNAL_LIMIT)); plan = journal['plan']
                self._sdk_upgrade_validate(plan, expected_digest)
                actual = self._sdk_upgrade_files()
                if any(actual[name] not in (plan['before'][name], plan['after'][name]) for name in actual):
                    raise NativeSDKError('native_sdk_upgrade_cas_changed')
                target = plan['after'] if direction == 'complete' else plan['before']
                final_state = 'applied' if direction == 'complete' else 'rolled_back'
                previous = self._sdk_upgrade_previous_journal(plan, verify_next=True) if restore_previous_journal else None
                if restore_previous_journal and previous is None:
                    raise NativeSDKError('native_sdk_upgrade_previous_journal_invalid')
                pending = self._sdk_upgrade_envelope(plan, 'pending')
                pending_text = self._sdk_upgrade_journal(pending)
                final_text = previous['text'] if previous is not None else self._sdk_upgrade_journal(self._sdk_upgrade_envelope(plan, final_state))
                final_mode = previous['mode'] if previous is not None else 0o600
                self._write_home_files([('.product-sdk-upgrade.json', pending_text)])
                self._write_home_files([(name, target[name]['text'], target[name]['mode']) for name in ('product-owned.json', 'cordis.patch.yml', '.product-native-owner.json')])
                if self._sdk_upgrade_files() != target: raise NativeSDKError('native_sdk_upgrade_incomplete')
                self._write_home_files([('.product-sdk-upgrade.json', final_text, final_mode)])
                return {'state': final_state, 'digest': expected_digest,
                        **({'previous_journal_restored': True} if restore_previous_journal else {})}
            finally:
                os.close(descriptor)

    @classmethod
    def _read_home_owner(cls, marker):
        owner=cls._platform_json(cls._platform_bytes(marker))
        if 'platform_selection' in owner:
            cls._validate_platform_selection(owner.pop('platform_selection'))
        catalog=owner.pop('approved_catalog',None)
        cls._validate_owner_catalog(catalog)
        return owner

    def preview_catalog(self, request, *, timeout_s=30):
        """Read-only canonical native closure on the existing private evolution door."""
        result=self._request('governance/evolve-approved-entries',
            {'catalog_preview':request},deadline=time.monotonic()+timeout_s)
        fields={'schema_version','request','affected','generations','fingerprint'}
        if (type(result) is not dict or set(result)!=fields
                or type(result['schema_version']) is not int or result['schema_version']!=1
                or result['request']!=request
                or json.dumps(result['request'],sort_keys=True,allow_nan=False)!=json.dumps(request,sort_keys=True,allow_nan=False)
                or type(result['affected']) is not list
                or any(type(key) is not str for key in result['affected'])
                or result['affected']!=sorted(set(result['affected']))
                or not set(request['changed'])<=set(result['affected'])
                or not set(result['affected'])<={row['id'] for row in request['old_entries']+request['new_entries']}
                or type(result['generations']) is not dict or set(result['generations'])!=set(result['affected'])
                or any(value is not None and (type(value) is not str or not value) for value in result['generations'].values())):
            raise NativeSDKError('catalog_preview_invalid')
        payload={key:result[key] for key in ('request','affected','generations')}
        expected=hashlib.sha256(json.dumps(payload,ensure_ascii=False,allow_nan=False,separators=(',', ':')).encode()).hexdigest()
        if result['fingerprint']!=expected:raise NativeSDKError('catalog_preview_invalid')
        return result

    def deploy_catalog(self, request, journal, *, timeout_s=120):
        """Private operator composition; no public/model-controlled RPC method."""
        binding={key:request[key] for key in ('owner','runtime_id','expires')}
        binding.update(preview_id=request['migration_id'],revision=request['expected_revision'])
        self._catalog_dispatch_started=False
        def persist():
            with self._owner_mutex():
                self._catalog_dispatch_started=True
                self._catalog_deployment=journal
                self._product_entries=json.loads(json.dumps(request['new_entries']))
                self._prepare_home()
                # A declaration-only evolution may take the no-write branch;
                # commit its journal before the preflight ACK, under one lock.
                marker=self.home/'.product-native-owner.json'
                if json.loads(marker.read_text()).get('approved_catalog')!=journal:
                    self._save_home_patch((self.home/'cordis.patch.yml').read_text(),self._read_home_owner(marker))
        self.executor._catalog_commit=(request['affected'],binding,persist)
        try:
            result=self._request('governance/evolve-approved-entries',
                {'catalog_deployment':request},deadline=time.monotonic()+timeout_s)
        finally:self.executor._catalog_commit=None
        if result.get('adopted') and result.get('persisted'):
            self._mark_catalog_applied()
        return result

    @_owner_transaction
    def persist_reload_packages(self, catalog, packages):
        """Commit only trusted, already-consumed reloads to the existing owner journal."""
        # Reuse the complete existing home ownership/evolution checks, not a
        # weaker second owner format for code-only updates.
        self._prepare_home()
        marker=self.home/'.product-native-owner.json'
        if marker.is_symlink():raise NativeSDKError('native_home_not_owned')
        raw=(self.home/'cordis.patch.yml').read_text()
        saved=json.loads(marker.read_text())
        owner=self._read_home_owner(marker)
        if (saved.get('approved_catalog')!=self._catalog_deployment
                or owner.get('installation')!=str(self.installation.resolve())
                or owner.get('profile')!='product-native'
                or owner.get('patch_sha256')!=self._patch_hash(json.loads(raw))
                or owner.get('upgrade_from_patch_sha256') is not None):
            raise NativeSDKError('native_home_not_owned')
        previous=self._catalog_deployment
        if previous is not None and (previous.get('state')!='applied' or previous.get('catalog')!=catalog):
            raise NativeSDKError('native_home_not_owned')
        journal={**(previous or {'state':'applied','catalog':catalog}),
                 'packages':{**(previous or {}).get('packages',{}),**packages}}
        self._catalog_deployment=journal
        try:self._save_home_patch(raw,owner)
        except BaseException:
            self._catalog_deployment=previous
            raise

    @staticmethod
    def _baseline_process_alive(pid):
        try:os.kill(pid,0)
        except ProcessLookupError:return False
        except PermissionError:return True
        return True

    def _baseline_home_receipt(self):
        files={}
        for name in ('.product-native-owner.json','cordis.patch.yml','product-owned.json'):
            path=self.home/name
            if path.is_symlink() or not path.is_file():raise NativeSDKError('native_home_not_owned')
            files[name]={'sha256':hashlib.sha256(path.read_bytes()).hexdigest(),'mode':path.stat().st_mode&0o777}
        saved=json.loads((self.home/'.product-native-owner.json').read_text())
        owner=self._read_home_owner(self.home/'.product-native-owner.json')
        patch=json.loads((self.home/'cordis.patch.yml').read_text())
        entries=[row for block in patch for row in block.get('insert',[]) if row.get('id')=='product-entry']
        if (len(entries)!=1 or entries[0].get('name')!=str(self._entry)
                or entries[0].get('config')!={'anchor':str(self.installation/'package.json'),**({'models_enabled':False} if not self.models_enabled else {})}
                or self._approved_initial(patch)!=self._product_entries):
            raise NativeSDKError('loaded_baseline_profile_changed')
        if (owner.get('installation')!=str(self.installation.resolve()) or owner.get('profile')!=self.profile
                or owner.get('patch_sha256')!=self._patch_hash(patch) or owner.get('upgrade_from_patch_sha256') is not None):
            raise NativeSDKError('native_home_not_owned')
        for field in ('approved_evolution','approved_append'):
            if owner.get(field) is not None and owner[field].get('state')!='applied':raise NativeSDKError('native_home_not_owned')
        if owner.get('approved_evolution') is not None:self._check_evolution(owner['approved_evolution'],patch,owner)
        if owner.get('approved_append') is not None:self._check_approved_append(owner['approved_append'],patch,owner)
        return {'files':files,'journal':saved.get('approved_catalog')}

    @_owner_transaction
    def _persist_loaded_baseline(self,catalog,packages,expected):
        # Called only through the RAM capture after its live owner has exited.
        with self._start_lock,self._lock:
            if self.pid is not None or self._baseline_home_receipt()!=expected:
                raise NativeSDKError('loaded_baseline_home_changed')
            previous=expected['journal']
            if previous is not None and (previous.get('state')!='applied' or previous.get('catalog')!=catalog):
                raise NativeSDKError('loaded_baseline_journal_conflict')
            additions={}
            for key,row in packages.items():
                old=(previous or {}).get('packages',{}).get(key)
                if old is not None:
                    if old['fixed']!=row['fixed'] or old['source']!=row['source']:
                        raise NativeSDKError('loaded_baseline_journal_conflict')
                else:additions[key]=row
            self._catalog_deployment=json.loads(json.dumps(previous))
            self.persist_reload_packages(catalog,additions)
            actual=json.loads((self.home/'.product-native-owner.json').read_text()).get('approved_catalog')
            if actual!=self._catalog_deployment:raise NativeSDKError('loaded_baseline_persist_incomplete')

    @_owner_transaction
    def _mark_catalog_applied(self):
        self._catalog_deployment={**self._catalog_deployment,'state':'applied'}
        marker=self.home/'.product-native-owner.json'
        owner=self._read_home_owner(marker)
        for field in ('approved_append','approved_evolution'):
            if field in owner:owner[field]={**owner[field],'state':'applied'}
        if self._approved_append:self._approved_append={**self._approved_append,'state':'applied'}
        if self._approved_evolution:self._approved_evolution={**self._approved_evolution,'state':'applied'}
        self._save_home_patch((self.home/'cordis.patch.yml').read_text(),owner)

    def _adopt_approved_entries(self, deadline):
        if self._catalog_deployment and self._catalog_deployment['state']=='pending':
            # _wait_owned only observes the include root. Its children may still
            # be awaiting Python registration; disabling them then invalidates
            # the Context before python-service can publish its native effects.
            # Use the same official Loader barrier as approved graph recovery,
            # before binding this process's revision and execution generations.
            observation=self._settle_startup(deadline)
            if not isinstance(observation,dict) or type(observation.get('settled')) is not bool:
                raise NativeSDKError('native_invalid_startup_observation')
            if not observation['settled']:raise NativeSDKError('native_start_timeout')
            request=dict(self._catalog_deployment['request'])
            snapshot=self._request('governance/snapshot',{},deadline=deadline)
            request.update(expected_revision=snapshot['config_revision'],runtime_id=snapshot['runtime_id'],
                expires=int(time.time()*1000)+60000,generations={row['registration_id']:row.get('execution_instance_id')
                    for row in snapshot['nodes'] if row.get('registration_id') in request['affected']})
            binding={key:request[key] for key in ('owner','runtime_id','expires')}
            binding.update(preview_id=request['migration_id'],revision=request['expected_revision'])
            self.executor._catalog_commit=(request['affected'],binding,lambda:None)
            try:result=self._request('governance/evolve-approved-entries',{'catalog_deployment':request},deadline=deadline)
            finally:self.executor._catalog_commit=None
            if not result.get('adopted') or not result.get('persisted'):
                raise NativeSDKError('native_approved_evolution_not_persisted')
            self._mark_catalog_applied()
            return
        if getattr(self, '_approved_evolution', None) is not None:
            return self._adopt_evolution(deadline)
        control = self._approved_append
        if control is None or control['state'] == 'applied':
            return
        while True:
            snapshot = self._request('governance/snapshot', {}, deadline=deadline)
            request = {key: control[key] for key in ('migration_id', 'old_approved_ids', 'new_entries')}
            request['expected_revision'] = snapshot['config_revision']
            try:
                result = self._request('governance/append-approved-entries', request, deadline=deadline)
                break
            except NativeSDKError as error:
                if error.code not in {'configuration_revision_conflict', 'runtime_changed_since_preview'} or time.monotonic() >= deadline:
                    raise
                time.sleep(min(.05, max(0, deadline-time.monotonic())))
        if (not isinstance(result, dict) or result.get('schema_version') != 1
                or result.get('migration_id') != control['migration_id']
                or result.get('adopted') is not True or result.get('persisted') is not True):
            raise NativeSDKError('native_approved_append_not_persisted')
        self._commit_adopted_append(control)

    @_owner_transaction
    def _commit_adopted_append(self, control):
        # RPC has completed; compare and persist within the shared owner lock.
        marker = self.home / '.product-native-owner.json'
        owner = self._read_home_owner(marker)
        raw = (self.home / 'cordis.patch.yml').read_text()
        actual_hash = hashlib.sha256(json.dumps(json.loads(raw), ensure_ascii=False, sort_keys=True).encode()).hexdigest()
        if (owner.get('approved_append') != control or owner.get('patch_sha256') != actual_hash
                or owner.get('profile') != self.profile or owner.get('installation') != str(self.installation)):
            raise NativeSDKError('native_home_not_owned')
        adopted = {**control, 'state': 'applied'}
        self._save_home_patch(raw, {**owner, 'approved_append': adopted})
        self._approved_append = adopted

    def _adopt_evolution(self, deadline):
        control = self._approved_evolution
        if control['state'] == 'applied':
            return
        observation = self._settle_startup(deadline)
        if not isinstance(observation, dict) or type(observation.get('settled')) is not bool:
            raise NativeSDKError('native_invalid_startup_observation')
        if not observation['settled']:
            raise NativeSDKError('native_start_timeout')
        while True:
            snapshot = self._request('governance/snapshot', {}, deadline=deadline)
            request = {key: control[key] for key in ('migration_id', 'old_entries', 'new_entries')}
            if 'retired_entries' in control:
                request.update(deployment_removed_ids=control['deployment_removed_ids'],retired_entries=control['retired_entries'])
            request['expected_revision'] = snapshot['config_revision']
            try:
                result = self._request('governance/evolve-approved-entries', request, deadline=deadline)
                break
            except NativeSDKError as error:
                if error.code not in {'configuration_revision_conflict', 'runtime_changed_since_preview'} or time.monotonic() >= deadline:
                    raise
                time.sleep(min(.05, max(0, deadline-time.monotonic())))
        if ('retired_entries' in control and isinstance(result,dict)
                and result.get('reason')=='approved_entry_conflict'):
            raise NativeSDKError('native_approved_entry_conflict')
        if (not isinstance(result, dict) or result.get('schema_version') != 1
                or result.get('migration_id') != control['migration_id']
                or result.get('adopted') is not True or result.get('persisted') is not True):
            raise NativeSDKError('native_approved_evolution_not_persisted')
        self._commit_adopted_evolution(control)

    @_owner_transaction
    def _commit_adopted_evolution(self, control):
        marker = self.home / '.product-native-owner.json'
        owner = self._read_home_owner(marker)
        raw = (self.home / 'cordis.patch.yml').read_text()
        patch = json.loads(raw)
        if (owner.get('approved_evolution') != control or owner.get('profile') != self.profile
                or owner.get('installation') != str(self.installation)):
            raise NativeSDKError('native_home_not_owned')
        try:
            self._check_evolution(control, patch, owner)
        except (ValueError, KeyError, TypeError, AttributeError):
            raise NativeSDKError('native_home_not_owned') from None
        adopted = {**control, 'state': 'applied'}
        self._save_home_patch(raw, {**owner, 'approved_evolution': adopted})
        self._approved_evolution = adopted

    def start(self, *, timeout_s=10):
        deadline = time.monotonic() + _timeout(timeout_s)
        with self._start_lock:
            if self.pid is not None:
                if self._failure:
                    raise NativeSDKError(self._failure)
                return self
            with self._lock:
                if self._runs or self._host or self._owned_instances or any(t.is_alive() for t in self._threads):
                    raise NativeSDKError('native_previous_shutdown_incomplete')
            self._prepare_home()
            self._timeout_probe_capable=False
            self._timeout_probe_taken=False
            self._native_timing_lines=0
            self._native_timing_generation+=1
            self._timeout_probe_event.clear()
            self._ready.clear()
            self._reload_previews.clear()
            self._reload_runtime_id = None
            self._expired_reload_applies.clear()
            self._failure = None
            self._closing = False
            self._owner_context = copy_context()
            command = [self.node, str(self._cli), '--profile', self.profile]
            if not (self.home / 'profiles' / self.profile / 'package.json').exists():
                command += ['--from-default-profile', 'sdk']
            try:
                self._started = True
                self._process = subprocess.Popen(command, cwd=self.workspace, env=self.environment,
                    stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True)
            except Exception:
                self._failure = 'native_start_failed'
                raise NativeSDKError('native_start_failed') from None
            self._threads = [threading.Thread(target=self._read, name='native-sdk-reader', daemon=True),
                             threading.Thread(target=self._drain_stderr, name='native-sdk-stderr', daemon=True)]
            for thread in self._threads:
                thread.start()
            while not self._ready.wait(min(.025, max(0, deadline-time.monotonic()))):
                if self._failure or time.monotonic() >= deadline:
                    break
            if not self._ready.is_set() or self._failure or self.pid is None:
                code = self._failure or 'native_start_timeout'
                self._fail(code)
                self.close(timeout_s=1)
                raise NativeSDKError(code)
            if self._product_entries is not None:
                try:
                    self._wait_owned(deadline)
                    self._adopt_approved_entries(deadline)
                except NativeSDKError as error:
                    self._fail(error.code)
                    try:
                        self.close(timeout_s=1)
                    except NativeSDKError as cleanup_error:
                        raise error from cleanup_error
                    raise
            return self

    def settle_startup(self, *, timeout_s):
        """Trusted startup observation only; absent from the public request allowlist."""
        return self._settle_startup(time.monotonic() + _timeout(timeout_s))

    def _settle_startup(self, deadline):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise NativeSDKError('native_start_timeout')
        # Let the native timer report before this same remaining transport deadline.
        timeout_ms = max(1, math.floor(max(.001, remaining-.05)*1000))
        try:
            observation = self._request('startup/settle', {'timeout_ms':timeout_ms}, deadline=deadline)
        except NativeSDKError as error:
            if error.code == 'native_timeout' and time.monotonic() >= deadline:
                raise NativeSDKError('native_start_timeout') from error
            raise
        if time.monotonic() >= deadline:
            raise NativeSDKError('native_start_timeout')
        return observation

    def _wait_owned(self, deadline):
        while time.monotonic() < deadline:
            try:
                result = self._request('governance/snapshot', {}, deadline=deadline)
                roots = [row for row in result.get('nodes', []) if row.get('read_only_reason') == 'product_root_protected']
                state = (roots[0].get('instance') or {}).get('state') if len(roots) == 1 else None
                if state == 'ACTIVE':
                    return
                if state in {'FAILED', 'DISPOSED', 'UNLOADING'}:
                    raise NativeSDKError('native_owned_context_failed')
            except NativeSDKError as error:
                if error.code != 'native_request_failed':
                    raise
            time.sleep(min(.025, max(0, deadline-time.monotonic())))
        raise NativeSDKError('native_owned_context_timeout')

    def _capture_timeout_state(self, method, identifier):
        """One bounded, own-thread-only observation before original failclosed."""
        if self._timeout_probe_taken:return
        self._timeout_probe_taken=True
        limit=time.monotonic()+.2
        allowed=set(_METHODS)|{'python/'+name for name in _PYTHON_FIELDS}
        def counts(values):
            result={}
            for value in values:
                key=value if value in allowed else 'unknown'
                result[key]=result.get(key,0)+1
            return result
        record={'method':method if method in allowed else 'unknown','id':identifier if type(identifier) is int else 0}
        acquired=self._lock.acquire(timeout=.01)
        if acquired:
            try:
                threads=[t for t in self._threads if t.name=='native-sdk-reader'][:1]
                hosts=[row.get('thread') for row in self._host.values() if row.get('thread') is not None]
                threads+=hosts[:5]
                record.update(pending=len(self._pending),host=len(self._host),runs=len(self._runs),
                    omitted_host_threads=max(0,len(hosts)-5),
                    pending_methods=counts(getattr(row,'method','unknown') for row in self._pending.values()),
                    host_methods=counts(row.get('method','unknown') for row in self._host.values()))
            finally:self._lock.release()
            frames=sys._current_frames();positions=[]
            for thread in threads:
                frame=frames.get(thread.ident);stack=[]
                while frame is not None and len(stack)<3:
                    filename=Path(frame.f_code.co_filename).name;function=frame.f_code.co_name
                    safe=lambda text:text if re.fullmatch(r'[A-Za-z0-9_.<>-]{1,80}',text) else 'other'
                    stack.append({'basename':safe(filename),'function':safe(function),'line':frame.f_lineno});frame=frame.f_back
                positions.append({'kind':'reader' if thread.name=='native-sdk-reader' else 'host','frames':stack})
            record['threads']=positions
        else:record['threads']='unobservable_lock'
        child=self._process
        record['probe']='not_supported'
        if child is not None and child.poll() is None and self._timeout_probe_capable:
            try:
                os.kill(child.pid,signal.SIGUSR2)
                record['probe']='observed' if self._timeout_probe_event.wait(max(0,limit-time.monotonic())) else 'unobserved'
            except (OSError,ProcessLookupError):record['probe']='unobserved'
        elif child is None or child.poll() is not None:record['probe']='child_exited'
        logging.getLogger(__name__).warning('native_timeout_state %s',json.dumps(record,sort_keys=True))

    def _drain_stderr(self):
        child = self._process
        generation=getattr(self,'_native_timing_generation',0)
        logged = discarding = catalog_logged = False
        first_fail_keys = {'schema_version','stage','code','error_type','pending_requests','pending_host','sessions','buffer_bytes'}
        stages = {'input_json','input_frame','result_receiver','frame_dispatch','stream_end'}
        codes = {'INVALID_JSON','INPUT_ENDED','INVALID_FRAME','INVALID_RESULT_CHUNK','RESULT_CAPACITY',
                 'FRAME_TOO_LARGE','RESULT_CLEANUP_TIMEOUT','STREAM_TOO_LARGE','INVALID_EXECUTION_BUDGET',
                 'EXECUTION_BUDGET_FROZEN','RESULT_TIMEOUT','UNCLASSIFIED'}
        kinds = {'none','Error','SyntaxError','TypeError','RangeError','unknown'}
        try:
            while True:
                line = child.stderr.readline(4096)
                if not line:break
                ended = line.endswith(b'\n')
                if discarding:
                    discarding = not ended
                    continue
                if not ended:
                    discarding = True
                    continue
                if line.startswith(b'DSH_NATIVE_CHAIN_TIMING '):
                    if child is not self._process or generation!=getattr(self,'_native_timing_generation',0):continue
                    record=_native_timing_line(line[len(b'DSH_NATIVE_CHAIN_TIMING '):],child.pid)
                    if record is not None and self._native_timing_lines<4:
                        self._native_timing_lines+=1
                        logging.getLogger(__name__).warning('native_node_timing %s',json.dumps(record,separators=(',',':')))
                    continue
                if line.startswith(b'DSH_NATIVE_TIMEOUT_STATE '):
                    try:
                        record=json.loads(line[len(b'DSH_NATIVE_TIMEOUT_STATE '):])
                        timeout_keys={'schema_version','input','output','requests','host_calls','sessions','output_bytes','result_reserved','active_methods'}
                        allowed=set(_METHODS)|{'startup/settle','session/open','session/prompt','governance/append-approved-entries','governance/evolve-approved-entries','shutdown','unknown'}
                        if (type(record) is not dict or set(record)!=timeout_keys or type(record['schema_version']) is not int or record['schema_version']!=1
                                or record['input'] not in {'idle','parsing','dispatch'} or record['output'] not in {'idle','queued','write','drain'}
                                or any(type(record[k]) is not int or not 0<=record[k]<=2**31-1 for k in ('requests','host_calls','sessions','output_bytes','result_reserved'))
                                or type(record['active_methods']) is not dict or len(record['active_methods'])>len(allowed)
                                or any(k not in allowed or type(v) is not int or not 0<=v<=2**31-1 for k,v in record['active_methods'].items())):continue
                    except (ValueError,TypeError,KeyError):continue
                    event=getattr(self,'_timeout_probe_event',None)
                    if event is not None and not event.is_set():
                        logging.getLogger(__name__).warning('native_timeout_node_state %s',json.dumps(record,sort_keys=True))
                        event.set()
                    continue
                if line.startswith(b'DSH_NATIVE_CATALOG_FAIL '):
                    if catalog_logged:continue
                    try:
                        def unique_fields(pairs):
                            result={}
                            for key,value in pairs:
                                if key in result:raise ValueError('duplicate_catalog_diagnostic_field')
                                result[key]=value
                            return result
                        record=json.loads(line[len(b'DSH_NATIVE_CATALOG_FAIL '):],object_pairs_hook=unique_fields)
                        if (type(record) is not dict or set(record)!={'schema_version','operation','error_type','code_sha256','locations'}
                                or type(record['schema_version']) is not int or record['schema_version']!=1
                                or record['operation']!='catalog_apply'
                                or record['error_type'] not in {'Error','TypeError','RangeError','SyntaxError','ReferenceError','URIError','EvalError','unknown'}
                                or not (record['code_sha256'] is None or type(record['code_sha256']) is str and re.fullmatch('[0-9a-f]{64}',record['code_sha256']))
                                or type(record['locations']) is not list or len(record['locations'])>4
                                or any(type(item) is not dict or set(item)!={'module','line','column'}
                                    or item['module'] not in {'governance.mjs','python-service.mjs'}
                                    or any(type(item[key]) is not int or not 1<=item[key]<=1000000 for key in ('line','column'))
                                    for item in record['locations'])):continue
                    except (ValueError,TypeError,KeyError,RecursionError):continue
                    catalog_logged=True
                    logging.getLogger(__name__).warning('native_catalog_fail %s',json.dumps(record,sort_keys=True))
                    continue
                if logged or not line.startswith(b'DSH_NATIVE_FIRST_FAIL '):continue
                try:
                    record=json.loads(line[len(b'DSH_NATIVE_FIRST_FAIL '):])
                    if (not isinstance(record,dict) or set(record)!=first_fail_keys or type(record['schema_version']) is not int
                            or record['schema_version']!=1 or record['stage'] not in stages
                            or record['code'] not in codes or record['error_type'] not in kinds
                            or any(type(record[k]) is not int or not 0<=record[k]<=2**31-1
                                   for k in ('pending_requests','pending_host','sessions','buffer_bytes'))):continue
                except (ValueError,TypeError,KeyError):continue
                logged=True
                logging.getLogger(__name__).warning(
                    'native_first_fail stage=%s code=%s type=%s pending_requests=%s pending_host=%s sessions=%s buffer_bytes=%s',
                    record['stage'],record['code'],record['error_type'],record['pending_requests'],
                    record['pending_host'],record['sessions'],record['buffer_bytes'])
        except (OSError, ValueError):
            pass

    def _fail(self, code):
        with self._lock:
            self._failure = self._failure or code
            for waiter in self._pending.values():
                waiter.error = self._failure
                waiter.ready.set()
            for run in self._runs.values():
                run.cancel_event.set()
            for state in self._host.values():
                state['cancel'].set()
            child = self._process
        if child is not None and child.poll() is None:
            try:
                os.killpg(child.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            except OSError:
                # A group may have exited between poll and signal, or a host sandbox
                # may permit only this owned child PID. close still waits for exit.
                try:
                    child.kill()
                except OSError:
                    pass

    def _send(self, frame, *, deadline=None, result_bytes=None):
        from .result_transport import frames
        if result_bytes is None:_encode(frame)
        parts = frames(frame,result_bytes,_FRAME_LIMIT,deadline=deadline or time.monotonic()+2)
        deadline = min(deadline or math.inf,time.monotonic()+30)
        diagnostic = (_native_dispatch_context() if isinstance(frame, dict) and frame.get('type') == 'request'
                      and frame.get('method') == 'python/invoke' else None)
        _native_dispatch_mark(diagnostic, 'native_send_start')
        if not self._write_lock.acquire(timeout=max(0, deadline-time.monotonic())):
            # This frame has not started; its rejection cannot corrupt IPC.
            raise NativeSDKError('native_write_timeout')
        _native_dispatch_mark(diagnostic, 'native_write_lock_acquired')
        offset = total_written = 0
        active=None;next_seq=0;raw=b''
        try:
            child = self._process
            if child is None or child.poll() is not None or self._failure:
                raise NativeSDKError(self._failure or 'native_not_running')
            descriptor = child.stdin.fileno()
            os.set_blocking(descriptor, False)
            for part in parts:
                raw = _encode(part)
                offset = 0
                while offset < len(raw):
                    remaining = deadline-time.monotonic()
                    if remaining <= 0:
                        raise NativeSDKError('native_write_timeout')
                    _, writable, _ = select.select([], [descriptor], [], min(remaining, .05))
                    if writable:
                        try:
                            count=os.write(descriptor, raw[offset:])
                            offset += count;total_written += count
                        except BlockingIOError:
                            pass
                if part.get('type')=='result_chunk':
                    if part.get('phase')=='begin':active={key:part[key] for key in ('type','version','message','binding')}
                    elif part.get('phase')=='data':next_seq=part['seq']+1
                    elif part.get('phase')=='end':active=None
            _native_dispatch_mark(diagnostic, 'native_send_done')
        except Exception as error:
            mapped={'result_too_large':'native_frame_too_large','request_timeout':'native_write_timeout','request_cancelled':'native_cancelled','result_capacity':'native_result_capacity'}.get(str(error)) if type(error) is ValueError else None
            if mapped:error=NativeSDKError(mapped)
            code = error.code if isinstance(error, NativeSDKError) else 'native_transport_failed'
            if active and (offset==0 or offset==len(raw)) and code in ('native_write_timeout','native_cancelled'):
                # Only complete physical frames can be closed without corrupting IPC.
                abort=_encode({**active,'phase':'abort','seq':next_seq,
                               'reason':'request_timeout' if code=='native_write_timeout' else 'request_cancelled'})
                cleanup=min(time.monotonic()+2,deadline+_INVOKE_CLEANUP_SECONDS)
                sent=0
                try:
                    while sent<len(abort):
                        remaining=cleanup-time.monotonic()
                        if remaining<=0:raise NativeSDKError('native_write_timeout')
                        _,writable,_=select.select([],[descriptor],[],min(remaining,.05))
                        if writable:
                            try:sent+=os.write(descriptor,abort[sent:])
                            except BlockingIOError:pass
                    error.transfer_aborted=True
                    raise error
                except NativeSDKError as terminal:
                    if getattr(terminal,'transfer_aborted',False):raise
                    self._fail(terminal.code)
                    raise
            if total_written:
                # A partial line or incomplete fragment group cannot be replayed.
                # Newline-delimited JSON has no safe resynchronization after a
                # partial frame. A fallback error would append to corrupt bytes.
                logging.getLogger(__name__).warning(
                    'native_send_failed phase=partial_write code=%s written_bytes=%s frame_bytes=%s',
                    code, offset, len(raw))
                self._fail(code)
            if isinstance(error, NativeSDKError):
                raise error from None
            raise NativeSDKError('native_transport_failed') from None
        finally:
            parts.close()
            self._write_lock.release()

    def _read(self):
        self._reader_ident = threading.get_ident()
        from .result_transport import Receiver
        def policy(bound):
            if set(bound)!={'type','id','attempt'} or bound.get('type')!='reply' or type(bound.get('attempt')) is not int or bound['attempt']!=1:return None
            with self._lock:
                waiter=self._pending.get(bound['id'])
                return waiter.result_bytes if waiter and not waiter.ready.is_set() else None
        receiver=Receiver(policy,recover=True)
        child = self._process
        generation=self._native_timing_generation
        previous=None
        try:
            while True:
                entered=(time.monotonic(),time.thread_time())
                raw = child.stdout.readline(_FRAME_LIMIT+1)
                received_at = time.monotonic()
                read_cpu=time.thread_time()
                if not raw:
                    if not self._closing:
                        self._fail('native_process_exited')
                    return
                if len(raw) > _FRAME_LIMIT or not raw.endswith(b'\n'):
                    raise NativeSDKError('native_frame_too_large')
                try:
                    frame = json.loads(raw)
                    decoded=(time.monotonic(),time.thread_time())
                    timing_type={'request':0,'reply':1,'host_request':2,'host_reply':3,'result_chunk':4,'event':5}.get(frame.get('type'),6) if type(frame) is dict else 6
                    timing_identifier=frame.get('id',frame.get('binding',{}).get('id') if type(frame.get('binding')) is dict else 0) if type(frame) is dict else 0
                    if type(timing_identifier) is not int or not 0<=timing_identifier<=2**53-1:timing_identifier=0
                except (ValueError, UnicodeError):
                    raise NativeSDKError('native_protocol_invalid') from None
                if (receiver.state and frame.get('type') == 'result_chunk'
                        and (frame.get('binding') != receiver.state['binding']
                             or frame.get('message') != receiver.state['message'])):
                    raise NativeSDKError('native_protocol_invalid')
                frame=receiver.accept(frame,time.monotonic()+1)
                self._reader_timing=(child,generation,(previous,('read_enter',*entered,len(raw)),('read_return',received_at,read_cpu,len(raw)),('decoded',*decoded,len(raw)),('receiver',time.monotonic(),time.thread_time(),len(raw))))
                if frame is not None:
                    self._reader_received_at = received_at
                    try:
                        self._frame(frame, len(raw))
                    finally:
                        self._reader_received_at = None
                previous=('previous_frame',time.monotonic(),time.thread_time(),len(raw),timing_type,timing_identifier)
        except NativeSDKError as error:
            self._fail(str(error))
        except Exception:
            self._fail('native_protocol_invalid')
        finally:
            receiver.close()
            self._reader_ident = None

    def _timing_reader(self,diagnostic):
        captured=getattr(self,'_reader_timing',None)
        if not isinstance(diagnostic,_NativeTimingBinding) or diagnostic.client is not self:return
        if captured is None or captured[0] is not diagnostic.child or captured[1]!=diagnostic.generation:return
        for row in captured[2]:
            if row is not None:
                stage,at,cpu,size,*previous_frame=row
                _native_timing_sample(diagnostic,stage,observed_at=at,cpu=cpu,role='reader',size=size,previous_frame=tuple(previous_frame) if previous_frame else None)

    def _consume_events(self, run):
        while True:
            with self._lock:
                if not run.events or run.callback_failed or run.draining:
                    return
                event = run.events.popleft()
                run.event_active = True
            try:
                def deliver():
                    token = _event_callback_owner.set((self, threading.get_ident()))
                    try:run.on_event(event)
                    finally:_event_callback_owner.reset(token)
                run.context.copy().run(deliver)
            except Exception as error:
                run.callback_failed = True
                run.cancel_event.set()
                locations = [(Path(t.filename).name, t.name, t.lineno)
                             for t in traceback.extract_tb(error.__traceback__)[-6:]]
                logging.getLogger(__name__).warning(
                    'native_event_callback_failed class=%s event=%s locations=%s',
                    type(error).__name__, event.get('type'), locations)
            finally:
                with self._lock:
                    run.event_active = False

    def _frame(self, frame, size):
        if not isinstance(frame, dict):
            raise NativeSDKError('native_protocol_invalid')
        kind = frame.get('type')
        if kind == 'ready':
            if self._ready.is_set() or type(frame.get('schema_version')) is not int or frame['schema_version'] != 1 or frame.get('engine') != _ENGINE:
                raise NativeSDKError('native_protocol_invalid')
            self._timeout_probe_capable=type(frame.get('timeout_probe')) is int and frame['timeout_probe']==1
            self._result_chunks=frame.get('result_chunks')==1
            self._ready.set()
            return
        if not self._ready.is_set() and not (kind == 'host_request' and frame.get('method') in
                {'python/'+name for name in _PYTHON_FIELDS} and self.executor is not None):
            raise NativeSDKError('native_protocol_invalid')
        if kind == 'event':
            with self._lock:
                run = self._runs.get(frame.get('session_id'))
                if run is None or not isinstance(frame.get('event'), dict):
                    raise NativeSDKError('native_protocol_invalid')
                run.event_bytes += size
                if run.event_bytes > _STREAM_LIMIT:
                    # A local consumer's budget cannot close unrelated sessions.
                    run.callback_failed = True
                    run.cancel_event.set()
                    return
                if not run.callback_failed and not run.draining:
                    run.events.append(frame['event'])
            return
        identifier = frame.get('id')
        if type(identifier) is not int or not 0 < identifier < 2**53:
            raise NativeSDKError('native_protocol_invalid')
        if kind == 'reply':
            timing_wait=(time.monotonic(),time.thread_time())
            with self._lock:
                if identifier in self._expired_snapshots and type(frame.get('ok')) is bool:
                    self._expired_snapshots.remove(identifier)
                    return  # A late read-only reply cannot terminate live sessions.
                if identifier in self._expired_reload_applies and type(frame.get('ok')) is bool:
                    self._expired_reload_applies.remove(identifier)
                    return  # Result is unknown to the timed-out caller; never replay it.
                waiter = self._pending.get(identifier)
                if waiter is None or waiter.ready.is_set() or type(frame.get('ok')) is not bool:
                    raise NativeSDKError('native_protocol_invalid')
                waiter.received_at = time.monotonic()
                timing_acquired=(waiter.received_at,time.thread_time())
                waiter.result = frame.get('result')
                waiter.error = None if frame['ok'] else frame.get('code') if frame.get('code') in _REQUEST_CODES else 'native_request_failed'
                if (not frame['ok'] and frame.get('code') == 'forbidden'
                        and waiter.method == 'python/invoke' and waiter.invocation is not None
                        and waiter.permission_denied):
                    waiter.error = 'forbidden'
                # Only the fixed Node snapshot output path issues this deadline terminal.
                # Its millisecond wire budget can expire just before the host clock.
                if not frame['ok'] and waiter.method in _SNAPSHOT_METHODS and frame.get('code') == 'native_timeout':
                    waiter.error = 'native_timeout'
                waiter.ready.set()
                timing_ready=(time.monotonic(),time.thread_time())
                self._reap_abandoned_locked()
                diagnostic = waiter.diagnostic if waiter.method == 'python/invoke' else None
            received_at = time.monotonic()
            if getattr(self, '_reader_ident', None) == threading.get_ident():
                observed_at = getattr(self, '_reader_received_at', None)
                if observed_at is not None:
                    received_at = observed_at
            _native_dispatch_mark(diagnostic, 'native_reply_received', observed_at=received_at)
            _native_timing_sample(waiter.timing,'ready',observed_at=timing_ready[0],cpu=timing_ready[1],role='reader')
            _native_timing_sample(waiter.timing,'reply_lock_wait',observed_at=timing_wait[0],cpu=timing_wait[1],role='reader')
            _native_timing_sample(waiter.timing,'reply_lock_acquired',observed_at=timing_acquired[0],cpu=timing_acquired[1],role='reader')
            self._timing_reader(waiter.timing)
            return
        if kind == 'host_cancel':
            with self._lock:
                state = self._host.get(identifier)
            if state:
                if state['run'] is not None and state['method'] != 'interaction/request' and frame.get('reason') == 'timeout':
                    state['run'].timed_out = True
                state['cancel'].set()
                params = state['params']
                if state['method'] == 'python/invoke' and self.executor:
                    self.executor.cancel(params.get('ticket'))
            return
        if kind != 'host_request' or not isinstance(frame.get('params'), dict):
            raise NativeSDKError('native_protocol_invalid')
        self._host_request(identifier, frame['method'], frame['params'])

    def _host_request(self, identifier, method, params):
        received_at = time.monotonic()
        if getattr(self, '_reader_ident', None) == threading.get_ident():
            observed_at = getattr(self, '_reader_received_at', None)
            if observed_at is not None:
                received_at = observed_at
        with self._lock:
            if identifier in self._host:
                raise NativeSDKError('native_host_capacity')
            run = self._runs.get(params.get('session_id')) if method in {'model/stream', 'tool/invoke', 'interaction/request'} else None
            if method in {'model/stream', 'tool/invoke', 'interaction/request'} and run is None:
                raise NativeSDKError('native_model_scope_closed')
            if method not in {'model/stream', 'tool/invoke', 'interaction/request', *('python/'+name for name in _PYTHON_FIELDS)}:
                raise NativeSDKError('native_host_method_forbidden')
            if method == 'interaction/request' and not callable(run.interaction):
                raise NativeSDKError('native_interaction_unavailable')
            if len(self._host) >= _PENDING_LIMIT:
                state = None
            else:
                state = {'method': method, 'params': params, 'run': run,
                         'cancel': run.cancel_event if run is not None and method != 'interaction/request' else threading.Event(), 'bytes': 0}
                context = run.context.copy() if run is not None else self._owner_context.copy()
                if method == 'python/invoke':
                    # Lifecycle owner context is never a request's delegated authority.
                    context = Context()
                    binding = (params.get('registration_id'), params.get('ticket'))
                    parents = [waiter for waiter in self._pending.values()
                               if waiter.invocation == binding and not waiter.abandoned
                               and not waiter.ready.is_set() and waiter.deadline > time.monotonic()
                               and waiter.context is not None]
                    if len(parents) == 1:
                        context = parents[0].context.copy()
                self._host[identifier] = state
        if state is None:
            # Backpressure rejects only this call, not the shared transport.
            self._send({'type': 'host_reply', 'id': identifier, 'ok': False, 'error': 'HOST_CAPACITY'})
            return
        thread = threading.Thread(target=lambda: context.run(self._host_work, identifier, state),
                                  name='native-sdk-host-rpc', daemon=True)
        state['thread'] = thread
        with self._lock:
            self._threads = [item for item in self._threads if item.is_alive()] + [thread]
            if method == 'python/invoke':
                invocation = (params.get('registration_id'), params.get('ticket'))
                diagnostic_matches = 0
                diagnostic = timing = None
                for waiter in self._pending.values():
                    if waiter.invocation == invocation:
                        waiter.host_threads.append(thread)
                        state['deadline']=min(state.get('deadline',waiter.deadline),waiter.deadline)
                        if (not waiter.ready.is_set() and set(params) == _PYTHON_FIELDS['invoke']
                                and waiter.diagnostic_instance == params.get('instance_id')):
                            diagnostic_matches += 1
                            diagnostic = waiter.diagnostic
                            timing = waiter.timing
                if diagnostic_matches == 1:
                    state['diagnostic'] = diagnostic
                    state['timing'] = timing
        _native_dispatch_mark(state.get('diagnostic'), 'native_host_request_received', observed_at=received_at)
        thread.start()
        self._timing_reader(state.get('timing'))

    def _host_work(self, identifier, state):
        _native_timing_sample(state.get('timing'),'host_start',role='host')
        _native_dispatch_mark(state.get('diagnostic'), 'native_host_thread_start')
        run = state['run']
        phase = 'execute'
        method, params = state['method'], state['params']
        invocation_executing = False
        try:
            if state['cancel'].is_set():
                raise NativeSDKError('native_cancelled')
            if method == 'model/stream':
                def on_chunk(chunk):
                    if state['cancel'].is_set() or time.monotonic() >= run.effective_deadline:
                        raise NativeSDKError('native_cancelled')
                    frame = {'type': 'host_chunk', 'id': identifier, 'chunk': chunk}
                    state['bytes'] += len(_encode(frame))
                    if state['bytes'] > _STREAM_LIMIT:
                        raise NativeSDKError('native_stream_too_large')
                    self._send(frame, deadline=run.effective_deadline)
                if not isinstance(params.get('body'), dict):
                    raise NativeSDKError('native_protocol_invalid')
                purpose = params.get('purpose', 'ordinary')
                if purpose not in ('ordinary', 'compaction'):
                    raise NativeSDKError('native_protocol_invalid')
                stream_args = (params['body'], max(0, run.effective_deadline-time.monotonic()), on_chunk)
                receipt=params.get('budget_receipt')
                if receipt is not None and not isinstance(receipt,dict):raise NativeSDKError('native_protocol_invalid')
                budget_token=_native_budget_context.set((json.loads(json.dumps(params['body'])),receipt))
                try:
                    with run.budget.work() if run.budget else nullcontext():
                        result = (run.model_stream(*stream_args, native_purpose='compaction')
                                  if purpose == 'compaction' else run.model_stream(*stream_args))
                finally:
                    _native_budget_context.reset(budget_token)
            elif method == 'interaction/request':
                fields = {'session_id', 'kind', 'tool_name', 'call_id'}
                expected = fields | ({'questions'} if params.get('kind') == 'questions' else {'operation'})
                if (params.get('kind') not in {'questions', 'approval'} or set(params) != expected
                        or not _identifier(params.get('tool_name')) or not isinstance(params.get('call_id'), str)
                        or not params['call_id'] or len(params['call_id']) > 200
                        or len(_encode(params)) > 65536 or run.cancel_event.is_set()
                        or time.monotonic() >= run.effective_deadline):
                    raise NativeSDKError('native_protocol_invalid')
                with (run.budget.wait_for_user() if params['kind'] == 'questions' and run.budget else nullcontext()):
                    result = run.interaction({k: v for k, v in params.items() if k != 'session_id'},
                        max(0, run.effective_deadline-time.monotonic()), state['cancel'])
                if run.cancel_event.is_set() or time.monotonic() >= run.effective_deadline:
                    raise NativeSDKError('native_cancelled')
            elif method == 'tool/invoke':
                if params.get('name') not in run.allowed or not isinstance(params.get('args'), dict):
                    raise NativeSDKError('native_tool_not_allowed')
                with run.budget.work() if run.budget else nullcontext():
                    result = run.execute(params['name'], params['args'])
            else:
                operation = method.split('/')[1]
                if self.executor is None or set(params) != _PYTHON_FIELDS[operation]:
                    raise NativeSDKError('native_executor_unavailable')
                if params.get('registration_id') in self._approved_remote_ids | self._retiring_provider_ids:
                    raise NativeSDKError('native_registration_not_deployed')
                function = getattr(self.executor, operation)  # Fixed private program operations only.
                instance = (params.get('registration_id'), params.get('instance_id'))
                # Initialization can allocate an object and then fail cleanup.
                # Track the attempt before crossing into the factory.
                if operation == 'register':
                    with self._lock:
                        self._owned_instances.add(instance)
                result_getter=getattr(self.executor,'invocation_result_bytes',None)
                if operation=='invoke':
                    budget=self.executor.invocation_timeout(params['registration_id'])
                    state.setdefault('deadline',math.inf if budget is None else time.monotonic()+budget)
                    ticket_deadline=getattr(self.executor,'invocation_deadline',None)
                    if callable(ticket_deadline):state['deadline']=min(state['deadline'],ticket_deadline(params['registration_id'],params['ticket']))
                state['result_bytes']=(result_getter(params['registration_id'])
                    if operation=='invoke' and callable(result_getter) else None)
                invocation_executing = operation == 'invoke'
                from .cordis_executor import CordisPythonExecutor
                def observe_error(owner,ticket,actual_instance,call_cancel,metadata,permission,actual_deadline,source_live):
                    if (phase!='execute' or operation!='invoke' or state['cancel'].is_set() or call_cancel.is_set()
                            or (owner,ticket,actual_instance)!=(params.get('registration_id'),params.get('ticket'),params.get('instance_id'))
                            or time.monotonic()>=min(state.get('deadline',0),actual_deadline)):return
                    with self._lock:
                        matches=[waiter for waiter in self._pending.values()
                            if waiter.method=='python/invoke' and waiter.invocation==(owner,ticket)
                            and threading.current_thread() in waiter.host_threads
                            and not waiter.ready.is_set() and not waiter.abandoned
                            and time.monotonic()<waiter.deadline]
                        if len(matches)==1:
                            waiter=matches[0]
                            waiter.presentation=(waiter,owner,ticket,actual_instance,threading.current_thread(),
                                state['cancel'],call_cancel,metadata,permission,actual_deadline,source_live)
                result = (function(params['ticket']) if operation == 'cancel' else
                    function(**params, cancel_event=state['cancel']) if operation == 'wait_dispose' else
                    function(**params,_error_observer=observe_error) if operation=='invoke' and type(self.executor) is CordisPythonExecutor
                    else function(**params))
                with self._lock:
                    if operation == 'register' and isinstance(result, dict) and result.get('registered'):
                        self._owned_instances.add(instance)
                    elif operation in {'dispose', 'wait_dispose'} and isinstance(result, dict) and result.get('disposed'):
                        self._owned_instances.discard(instance)
            if not state['cancel'].is_set():
                phase = 'reply'
                frame = {'type': 'host_reply', 'id': identifier, 'attempt':1, 'ok': True, 'result': result}
                if run and run.budget:
                    receipt = run.budget.transport_receipt()
                    if receipt is not None:frame['execution_budget'] = receipt
                wire_deadline=run.effective_deadline if run else state.get('deadline')
                result_bytes=state.get('result_bytes') if getattr(self,'_result_chunks',False) else None
                if (method=='python/invoke' and wire_deadline is not None and time.monotonic()>=wire_deadline):
                    # Preserve existing small terminal/commit facts in the original
                    # finite cleanup window. Never restart large-result transfer.
                    if not isinstance(result,dict) or result.get('status') not in {'completed','cancelled','revoked'}:
                        raise NativeSDKError('native_write_timeout')
                    raw=_encode(frame)
                    if result_bytes is not None and len(raw)-1>result_bytes:raise NativeSDKError('native_frame_too_large')
                    wire_deadline=min(time.monotonic()+2,wire_deadline+_INVOKE_CLEANUP_SECONDS)
                    result_bytes=None
                _native_timing_sample(state.get('timing'),'host_reply_start',role='host')
                _native_dispatch_mark(state.get('diagnostic'), 'native_host_reply_start')
                self._send(frame,deadline=wire_deadline,result_bytes=result_bytes)
                _native_timing_sample(state.get('timing'),'host_reply_end',role='host')
                _native_dispatch_mark(state.get('diagnostic'), 'native_host_reply_done')
        except Exception as error:
            from .cordis_executor import PythonInvocationCancelled
            if method == 'python/invoke' and isinstance(error, PythonInvocationCancelled):
                binding = (error.registration_id, error.ticket)
                if (binding == (params.get('registration_id'), params.get('ticket'))
                        and error.instance_id == params.get('instance_id')):
                    with self._lock:
                        for waiter in self._pending.values():
                            if (waiter.invocation == binding
                                    and threading.current_thread() in waiter.host_threads):
                                waiter.prestart_cancelled = True
            permission_denied = False
            if method == 'python/invoke' and phase == 'execute' and isinstance(error, PermissionError):
                binding = (params.get('registration_id'), params.get('ticket'))
                with self._lock:
                    for waiter in self._pending.values():
                        if (waiter.method == 'python/invoke' and waiter.invocation == binding
                                and threading.current_thread() in waiter.host_threads):
                            waiter.permission_denied = permission_denied = True
            from .host import HostError
            from .plugin_calls import CALL_REJECTION_MESSAGES
            # invoke() validates registration/ticket/instance before executing.
            # Its mismatch path is PermissionError, never this exact HostError.
            # Bind the returned public rejection to this one local host thread;
            # no diagnostic context or Native-provided error code grants it.
            if (method == 'python/invoke' and phase == 'execute' and invocation_executing
                    and type(error) is HostError and str(error) in CALL_REJECTION_MESSAGES
                    and set(params) == {'registration_id', 'ticket', 'instance_id'}
                    and type(params['instance_id']) is str and params['instance_id']
                    and not state['cancel'].is_set()
                    and time.monotonic() < state.get('deadline', 0)):
                binding = (params['registration_id'], params['ticket'])
                with self._lock:
                    matches = [waiter for waiter in self._pending.values()
                        if waiter.method == 'python/invoke' and waiter.invocation == binding
                        and threading.current_thread() in waiter.host_threads
                        and not waiter.ready.is_set() and not waiter.abandoned
                        and time.monotonic() < waiter.deadline]
                    if len(matches) == 1:
                        matches[0].public_call_rejection = (*binding, params['instance_id'], str(error), state['cancel'])
            # Only locally selected facts: never exception text, payloads or stderr.
            code = (error.code if isinstance(error, NativeSDKError) and error.code in
                    {'native_frame_too_large', 'native_invalid_frame', 'native_write_timeout',
                     'native_transport_failed', 'native_cancelled'} else 'host_request_failed')
            logging.getLogger(__name__).warning(
                'native_host_request_failed phase=%s method=%s code=%s class=%s',
                phase, state['method'], code, type(error).__name__)
            if run is not None and time.monotonic() >= run.effective_deadline:
                run.timed_out = True
                state['cancel'].set()
            try:
                if not state['cancel'].is_set() and not getattr(error,'transfer_aborted',False):
                    frame = {'type': 'host_reply', 'id': identifier, 'ok': False,
                             'error': 'HOST_PERMISSION_DENIED' if permission_denied else 'HOST_REQUEST_FAILED'}
                    if permission_denied:frame['permission_denied'] = 1
                    _native_timing_sample(state.get('timing'),'host_reply_start',role='host')
                    _native_dispatch_mark(state.get('diagnostic'), 'native_host_reply_start')
                    self._send(frame)
                    _native_timing_sample(state.get('timing'),'host_reply_end',role='host')
                    _native_dispatch_mark(state.get('diagnostic'), 'native_host_reply_done')
            except Exception:
                self._fail('native_transport_failed')
        finally:
            with self._lock:
                self._host.pop(identifier, None)
                current = threading.current_thread()
                for waiter in self._pending.values():
                    if current in waiter.host_threads:waiter.host_threads.remove(current)
                self._reap_abandoned_locked()
                if (run is not None and run.draining and not run.event_active
                        and not any(item['run'] is run for item in self._host.values())
                        and not any(waiter.run is run for waiter in self._pending.values())):
                    if self._runs.get(run.session_id) is run:
                        self._runs.pop(run.session_id, None)

    def _reap_abandoned_locked(self):
        for identifier, waiter in list(self._pending.items()):
            if (waiter.abandoned and waiter.ready.is_set()
                    and not any(thread.is_alive() for thread in waiter.host_threads)):
                self._pending.pop(identifier, None)
                if waiter.run is not None and waiter.run.draining and not waiter.run.event_active and not any(
                        row['run'] is waiter.run for row in self._host.values()):
                    self._runs.pop(waiter.run.session_id, None)
                release = getattr(self.executor, 'release_transport', None)
                if waiter.invocation and callable(release):
                    release(waiter.invocation[1])

    def _finish_timed_out_invoke(self,waiter,reason='native_timeout'):
        _native_timing_sample(waiter.timing,'finish_start',role='cleanup')
        try:return self._finish_timed_out_invoke_observed(waiter,reason)
        finally:_native_timing_sample(waiter.timing,'finish_end',role='cleanup')

    def _finish_timed_out_invoke_observed(self, waiter, reason='native_timeout'):
        """Cancel one trusted ticket; only a settled terminal may preserve IPC."""
        cleanup_deadline = time.monotonic() + _INVOKE_CLEANUP_SECONDS
        incomplete_code = 'native_cancel_incomplete' if reason == 'request_cancelled' else reason
        quarantine = getattr(self.executor, 'quarantine', None)
        if callable(quarantine):quarantine(waiter.invocation[1], reason, request_id=waiter.request_id)
        cancel_failed = threading.Event()
        def cancel_ticket():
            try:
                self.executor.cancel(waiter.invocation[1])
            except Exception:
                cancel_failed.set()
            finally:
                with self._lock:
                    current = threading.current_thread()
                    if current in waiter.host_threads:waiter.host_threads.remove(current)
                    self._reap_abandoned_locked()
        # Executor cancellation may wait on a lifecycle/authorization lock. Keep
        # that physical work tracked too; it must block an explicit new start.
        cancellation = threading.Thread(target=cancel_ticket,
                                       name='native-sdk-ticket-cancel', daemon=True)
        with self._lock:
            self._threads = [thread for thread in self._threads if thread.is_alive()] + [cancellation]
            waiter.host_threads.append(cancellation)
            cancellation.start()
        while True:
            with self._lock:
                failure = self._failure
                settled = waiter.ready.is_set() and not any(
                    thread.is_alive() for thread in waiter.host_threads)
            if failure:
                raise NativeSDKError(failure, cancel_ticket=waiter.invocation[1])
            if cancel_failed.is_set():
                waiter.abandoned = True
                raise NativeSDKError(incomplete_code, cancel_ticket=waiter.invocation[1])
            if settled:
                if waiter.error:
                    # A physically ended failed invocation has no success receipt.
                    raise NativeSDKError(reason if waiter.prestart_cancelled else waiter.error,
                                         cancel_ticket=waiter.invocation[1])
                receipt = waiter.result
                if (not isinstance(receipt, dict) or 'result' not in receipt
                        or receipt.get('status') not in {'completed', 'cancelled', 'revoked'}):
                    self._fail('native_protocol_invalid')
                    raise NativeSDKError('native_protocol_invalid', cancel_ticket=waiter.invocation[1])
                if reason == 'request_cancelled' and receipt['status'] != 'completed':
                    return _CancelledInvocationReceipt(receipt, waiter.invocation[1])
                # Preserve trusted committed facts and execution errors. The facade
                # raises its existing interruption and never publishes late success.
                receipt = {**receipt, 'status': ('revoked' if receipt['status'] == 'revoked'
                                               else 'cancelled'),
                           'interruption_reason': reason}
                receipt.setdefault('error', {'code': reason})
                return _CancelledInvocationReceipt(receipt, waiter.invocation[1])
            if time.monotonic() >= cleanup_deadline:
                self._capture_timeout_state('python/invoke',0)
                waiter.abandoned = True
                logging.getLogger(__name__).warning(
                    'native_invocation_draining code=%s registration_id=%s', incomplete_code, waiter.invocation[0])
                raise NativeSDKError(incomplete_code, cancel_ticket=waiter.invocation[1])
            time.sleep(.01)

    def _request(self, method, params, *, deadline, run=None, after_send=None, reload_preview=None):
        if getattr(self, "_reader_ident", None) == threading.get_ident():
            raise NativeSDKError("native_reader_reentry")
        from .result_transport import current_transport_cancel
        local_cancel=current_transport_cancel()
        from .execution_scope import current_execution_cancel
        inherited_cancel=current_execution_cancel()
        if inherited_cancel is not None:
            previous_cancel=local_cancel
            class Cancellation:
                def is_set(self):return inherited_cancel.is_set() or bool(previous_cancel and previous_cancel.is_set())
            local_cancel=Cancellation()
        started = time.monotonic()
        request_budget = max(0.0, deadline-started)
        registration_id, approved_budget = 'unknown', None
        if method == 'python/invoke':
            candidate = params.get('registration_id')
            budget_getter = getattr(self.executor, 'invocation_timeout', None)
            if isinstance(candidate, str) and re.fullmatch(r'[a-zA-Z0-9_.-]{1,128}', candidate) and callable(budget_getter):
                try:
                    approved_budget = budget_getter(candidate)
                    registration_id = candidate
                except (KeyError, ValueError):
                    pass
        diagnostic_binding = None
        if method == 'python/invoke':
            try:
                projection = getattr(self.executor, '_invocation_diagnostic_binding', None)
                binding = (projection(registration_id=registration_id, ticket=params.get('ticket'))
                           if callable(projection) else None)
                if (type(binding) is tuple and len(binding) == 2
                        and type(binding[0]) is str and binding[0]):
                    diagnostic_binding = binding
            except Exception:
                pass
        with self._lock:
            self._reap_abandoned_locked()
            if (len(self._pending) >= _PENDING_LIMIT or
                    (method in _READ_ONLY_METHODS and len(self._expired_snapshots) >= _PENDING_LIMIT)):
                raise NativeSDKError('native_request_capacity')
            if reload_preview is not None:
                if reload_preview['issued']:
                    raise NativeSDKError('reload_already_dispatched')
                if len(self._expired_reload_applies)+sum(reply.reload_apply for reply in self._pending.values())>=_PENDING_LIMIT:
                    raise NativeSDKError('reload_observation_capacity')
                reload_preview['issued']=True
            self._sequence += 1
            identifier = self._sequence
            ticket = params.get('ticket')
            invocation = ((registration_id, ticket) if method == 'python/invoke'
                          and registration_id != 'unknown' and isinstance(ticket, str)
                          and 0 < len(ticket) <= 200 else None)
            getter=getattr(self.executor,'invocation_result_bytes',None)
            result_bytes=getter(registration_id) if invocation and callable(getter) else None
            waiter = _Reply(request_id=identifier,invocation=invocation,result_bytes=result_bytes,deadline=deadline,reload_apply=reload_preview is not None,run=run,
                            context=copy_context() if invocation is not None else None)
            waiter.method=method
            if invocation is not None and diagnostic_binding is not None:
                waiter.diagnostic_instance, waiter.diagnostic = diagnostic_binding
            self._pending[identifier] = waiter
            retain = getattr(self.executor, 'retain_transport', None)
            if invocation and callable(retain):retain(ticket)
        if waiter.diagnostic is not None:
            waiter.timing=_NativeTimingBinding(waiter.diagnostic,self,self._process,self._native_timing_generation,waiter,identifier)
        _native_timing_sample(waiter.timing,'request')
        try:
            self._send({'type': 'request', 'id': identifier, 'method': method, 'params': params,
                        'result_bytes':waiter.result_bytes,'result_chunks':1,
                        'execution_inherit':1 if invocation is not None and approved_budget is None else 0,
                        'result_timeout_ms':None if math.isinf(deadline) else max(1,int((deadline-time.monotonic())*1000))}, deadline=deadline)
            if after_send is not None:
                after_send()
            grace = None
            while True:
                if run is not None:
                    self._consume_events(run)
                if waiter.ready.is_set():
                    _native_timing_sample(waiter.timing,'caller_ready')
                    # The reader may receive terminal while a consumer is slow;
                    # publish only after all preceding events really completed.
                    if run is not None:self._consume_events(run)
                    break
                if waiter.ready.wait(.025):continue
                if waiter.invocation is not None and local_cancel is not None and local_cancel.is_set():
                    return self._finish_timed_out_invoke(waiter, 'request_cancelled')
                if (local_cancel is not None and local_cancel.is_set()
                        and method in _READ_ONLY_METHODS):
                    with self._lock:
                        if self._failure:raise NativeSDKError(self._failure)
                        if waiter.error:raise NativeSDKError(waiter.error)
                        if not waiter.ready.is_set():self._expired_snapshots.add(identifier)
                    raise NativeSDKError('request_cancelled')
                current_deadline = run.effective_deadline if run is not None else deadline
                if run is not None and (run.cancel_event.is_set() or time.monotonic() >= current_deadline):
                    if not run.cancel_sent:
                        if not run.cancel_event.is_set() and time.monotonic() >= current_deadline:
                            run.timed_out = True
                        self._cancel(run)
                    grace = grace or time.monotonic()+2
                    if time.monotonic() >= grace:
                        waiter.abandoned = True
                        run.draining = True
                        raise NativeSDKError('native_cancel_incomplete')
                elif time.monotonic() >= current_deadline:
                    with self._lock:
                        pending_count, host_count, run_count = len(self._pending), len(self._host), len(self._runs)
                        child = self._process
                        reader_alive = any(t.name == 'native-sdk-reader' and t.is_alive() for t in self._threads)
                    logging.getLogger(__name__).warning(
                        'native_request_timeout method=%s request_id=%s pending=%s host=%s runs=%s reader_alive=%s process_exit=%s registration_id=%s approved_budget_s=%s request_budget_s=%.3f elapsed_s=%.3f',
                        method if method in _METHODS else 'unknown', identifier, pending_count, host_count,
                        run_count, reader_alive, child.poll() if child is not None else None,
                        registration_id, approved_budget, request_budget, time.monotonic()-started)
                    if method in _READ_ONLY_METHODS:
                        with self._lock:
                            if method in _SNAPSHOT_METHODS and waiter.ready.is_set():
                                continue  # Preserve the existing snapshot race contract.
                            if not waiter.ready.is_set():
                                self._expired_snapshots.add(identifier)
                            self._pending.pop(identifier, None)
                        # Fix the timeout outcome before diagnostic waiting. A late
                        # read reply only consumes its expired ID, never extends budget.
                        self._capture_timeout_state(method,identifier)
                        raise NativeSDKError('native_timeout')
                    if waiter.reload_apply:
                        with self._lock:
                            if waiter.ready.is_set():continue
                            self._expired_reload_applies.add(identifier)
                            self._pending.pop(identifier,None)
                        raise NativeSDKError('reload_result_unknown')
                    if waiter.invocation is not None:
                        return self._finish_timed_out_invoke(waiter)
                    if method == 'session/cancel':
                        waiter.abandoned = True
                        raise NativeSDKError('native_cancel_incomplete')
                    self._capture_timeout_state(method,identifier)
                    self._fail('native_timeout')
                    raise NativeSDKError('native_timeout')
            if (local_cancel is not None and local_cancel.is_set()
                    and method in _READ_ONLY_METHODS):
                if self._failure:raise NativeSDKError(self._failure)
                if waiter.error:raise NativeSDKError(waiter.error)
                raise NativeSDKError('request_cancelled')
            if (waiter.invocation is not None and local_cancel is not None and local_cancel.is_set()):
                return self._finish_timed_out_invoke(waiter, 'request_cancelled')
            if (waiter.invocation is not None and waiter.received_at is not None
                    and waiter.received_at > deadline):
                return self._finish_timed_out_invoke(waiter)
            if waiter.error:
                rejection = waiter.public_call_rejection
                if (waiter.error == 'native_request_failed' and rejection is not None
                        and waiter.invocation == rejection[:2] and method == 'python/invoke'
                        and not waiter.abandoned and not self._failure
                        and not rejection[4].is_set()
                        and waiter.received_at is not None and waiter.received_at <= deadline
                        and time.monotonic() < deadline):
                    raise _NativePublicCallRejection(rejection[3], rejection[:3])
                snapshot=waiter.presentation
                if (snapshot is not None and snapshot[0] is waiter and method=='python/invoke'
                        and waiter.invocation==snapshot[1:3] and not waiter.abandoned and not self._failure
                        and not snapshot[5].is_set() and not snapshot[6].is_set()
                        and (local_cancel is None or not local_cancel.is_set())
                        and waiter.received_at is not None and waiter.received_at<=deadline
                        and time.monotonic()<min(deadline,snapshot[9])
                        and _presentation_source_live(snapshot[10])
                        and waiter.error==('forbidden' if snapshot[8] else 'native_request_failed')):
                    with self._lock:
                        current=(self._pending.get(identifier) is waiter
                            and sum(item.method=='python/invoke' and item.invocation==waiter.invocation
                                    for item in self._pending.values())==1)
                    if current:
                        error=_LocalizedNativeSDKError(waiter.error,**snapshot[7])
                        error._presentation_binding=(snapshot[1],snapshot[2],snapshot[5],snapshot[6],min(deadline,snapshot[9]),snapshot[10])
                        raise error
                raise NativeSDKError(waiter.error)
            return waiter.result
        finally:
            with self._lock:
                waiter.presentation=None
                if not waiter.abandoned:
                    self._pending.pop(identifier, None)
                    release = getattr(self.executor, 'release_transport', None)
                    _native_timing_sample(waiter.timing,'release_start')
                    if waiter.invocation and callable(release):release(waiter.invocation[1])
                    _native_timing_sample(waiter.timing,'release_end')
                self._reap_abandoned_locked()

    def _reload_preview_for_apply(self, method, params):
        if method!='governance/apply':return None
        request=params.get('request',{})
        if not isinstance(request,dict):return None
        with self._lock:
            row=self._reload_previews.get(request.get('preview_id'))
            if (row and row['pid']==self.pid and row['runtime_id']==self._reload_runtime_id
                    and row['expires']>time.monotonic()
                    and row['owner']==params.get('owner_key')
                    and row['revision']==request.get('expected_revision')):
                return row
        return None

    def _remember_reload_preview(self, params, result):
        request=params.get('request',{})
        if (not isinstance(request,dict) or request.get('operation')!='reload'
                or not isinstance(result,dict) or result.get('operation')!='reload'
                or result.get('blocking_reasons')!=[]
                or result.get('expected_revision')!=request.get('expected_revision')
                or not isinstance(params.get('owner_key'),str) or not params['owner_key']
                or not isinstance(result.get('preview_id'),str) or not result['preview_id']
                or not isinstance(result.get('runtime_id'),str) or not result['runtime_id']):return
        try:remaining=(datetime.fromisoformat(result['expires_at'].replace('Z','+00:00'))-datetime.now(timezone.utc)).total_seconds()
        except (KeyError,ValueError,TypeError,AttributeError):return
        if not 0<remaining<=61:return
        with self._lock:
            now=time.monotonic()
            self._reload_runtime_id=result['runtime_id']
            self._reload_previews={key:row for key,row in self._reload_previews.items() if row['expires']>now and row['pid']==self.pid and row['runtime_id']==self._reload_runtime_id}
            if len(self._reload_previews)>=128:raise NativeSDKError('reload_observation_capacity')
            self._reload_previews[result['preview_id']]={'owner':params['owner_key'],
                'revision':result['expected_revision'],'runtime_id':result['runtime_id'],
                'pid':self.pid,'expires':now+remaining,'issued':False}

    def request(self, method, params=None, *, timeout_s=_DEFAULT_REQUEST_TIMEOUT):
        """Fixed trusted program API; dot aliases match existing Cordis consumers."""
        if getattr(self, "_reader_ident", None) == threading.get_ident():
            raise NativeSDKError("native_reader_reentry")
        method = _ALIASES.get(method, method)
        if method not in _METHODS:
            raise NativeSDKError('native_method_forbidden')
        if not isinstance(params if params is not None else {}, dict):
            raise NativeSDKError('native_invalid_frame')
        timeout = 10.0 if timeout_s is _DEFAULT_REQUEST_TIMEOUT else _timeout(timeout_s)
        if method == 'python/invoke':
            from .execution_scope import require_execution_active
            require_execution_active()
            budget_getter = getattr(self.executor, 'invocation_timeout', None)
            if callable(budget_getter):
                try:
                    approved_budget = budget_getter((params or {}).get('registration_id'))
                except (KeyError, ValueError):
                    approved_budget = 10.0
                budget = math.inf if approved_budget is None else _timeout(approved_budget)
                timeout = budget if timeout_s is _DEFAULT_REQUEST_TIMEOUT else min(timeout, budget)
        self._ensure_running()
        reserved = ()
        with self._lock:
            if method in {'session/close', 'session/fork'} or (method == 'session/state' and (params or {}).get('session_id') not in self._sessions):
                reserved = ((params or {}).get('session_id'),)
                if method == 'session/fork':
                    reserved += ((params or {}).get('source_session_id'),)
                if any(not _identifier(sid) for sid in reserved) or len(set(reserved)) != len(reserved):
                    raise NativeSDKError('native_invalid_frame')
                if any(sid in self._runs or sid in self._closing_sessions for sid in reserved):
                    raise NativeSDKError('native_session_busy')
                self._closing_sessions.update(reserved)
        try:
            reload_preview=self._reload_preview_for_apply(method,params or {})
            from .execution_scope import current_execution_deadline
            deadline=time.monotonic()+timeout
            if method=='python/invoke':
                deadline=min(deadline,current_execution_deadline())
                ticket_deadline=getattr(self.executor,'invocation_deadline',None)
                if callable(ticket_deadline):deadline=min(deadline,ticket_deadline((params or {}).get('registration_id'),(params or {}).get('ticket')))
            if method=='python/invoke' and time.monotonic()>=deadline:raise NativeSDKError('native_timeout')
            result = self._request(method, params or {}, deadline=deadline,reload_preview=reload_preview)
            if method=='governance/preview':self._remember_reload_preview(params or {},result)
            if method == 'session/state' and isinstance(result, dict) and result.get('exists') is True:
                with self._lock:
                    self._sessions.add((params or {}).get('session_id'))
            if method == 'session/close' and isinstance(result, dict) and result.get('closed') is True:
                with self._lock:
                    self._sessions.discard((params or {}).get('session_id'))
            return result
        except NativeSDKError as error:
            if method in _SNAPSHOT_METHODS and error.code in {
                    'request_cancelled', 'native_cancel_incomplete', 'native_timeout',
                    'native_transport_failed', 'native_protocol_invalid'}:
                raise
            if method.startswith('governance/'):
                from dsh_plugin_runtime.cordis_governance_client import CordisControlError
                code = str(error) if str(error) in _GOVERNANCE_CODES else 'cordis_runtime_unavailable'
                raise CordisControlError(code) from None
            raise
        finally:
            if reserved:
                with self._lock:
                    self._closing_sessions.difference_update(reserved)

    def _cancel(self, run, *, deadline=None):
        with self._lock:
            if run.cancel_sent:
                return {'accepted': True}
            run.cancel_sent = True
        try:
            return self._request('session/cancel', {'session_id': run.session_id,
                'reason': 'timeout' if run.timed_out else 'cancelled'},
                deadline=deadline or time.monotonic()+2, after_send=run.cancel_event.set)
        finally:
            run.cancel_event.set()

    def cancel(self, session_id):
        with self._lock:
            run = self._runs.get(session_id)
        if run is None:
            raise NativeSDKError('native_session_not_running')
        return self._cancel(run)

    def stop_runs(self):
        """Stop prompt admission and request cancellation; keep cleanup RPCs usable.

        Each prompt's existing request waiter sends its own native cancellation
        after prompt dispatch. Do not race that dispatch from a shutdown thread.
        Physical SDK/plugin teardown remains owned by the normal close sequence.
        """
        with self._lock:
            self._runs_stopped = True
            for run in self._runs.values():
                run.cancel_event.set()

    def state(self, session_id):
        return self.request('session/state', {'session_id': session_id, 'cwd': str(self.workspace)})

    def run(self, session_id, restore, text, tools, *, system='', model_stream,
            execute, timeout_s, max_rounds, on_event, cancel_event=None,
            model_capacity=None, execution_limits=None, model_capabilities=None, interaction=None, execution_budget=None, command=None):
        """One current call per durable session; official SDK owns all model/tool rounds."""
        with self._lock:
            if self._runs_stopped:
                raise NativeSDKError('native_runtime_stopping')
        if not self.models_enabled:raise NativeSDKError('native_models_unavailable')
        if command is not None and (not isinstance(command, dict)
                or command.get('id') not in {'compact','plan-on','plan-off','goal','goal-pause','goal-resume','goal-clear'}
                or set(command) - {'id','objective'}
                or (command['id'] == 'goal' and (not isinstance(command.get('objective'), str) or not command['objective'].strip()))):
            raise NativeSDKError('native_invalid_command')
        capacity = _frozen_capacity(model_capacity)
        private_capacity = {} if capacity is None else {'model_capacity': capacity}
        limits=execution_limits_snapshot(execution_limits)
        capabilities=model_capabilities_snapshot(model_capabilities)
        if limits is not None: private_capacity['execution_limits']=limits
        if capabilities is not None: private_capacity['model_capabilities']=capabilities
        timeout = _timeout(timeout_s)
        definitions = [t.get('function') if isinstance(t, dict) and t.get('type') == 'function' else None for t in tools] if isinstance(tools, list) else []
        names = [f.get('name') if isinstance(f, dict) else None for f in definitions]
        if (not _identifier(session_id) or type(restore) is not bool or not isinstance(text, (str,list)) or (not text and command is None)
                or not isinstance(system, str) or not isinstance(tools, list) or len(tools) > 128
                or any(not _identifier(name) or name in _FORBIDDEN_TOOLS for name in names)
                or len(set(names)) != len(names) or type(max_rounds) is not int or not 1 <= max_rounds <= 128
                or not all(callable(f) for f in (model_stream, execute, on_event))
                or (interaction is not None and not callable(interaction))):
            raise NativeSDKError('native_invalid_run')
        cancel = cancel_event if cancel_event is not None else threading.Event()
        if cancel.is_set():
            raise NativeSDKError('native_cancelled')
        if execution_budget is not None and not isinstance(execution_budget, ExecutionBudget):
            raise NativeSDKError("native_invalid_budget")
        budget = execution_budget or ExecutionBudget(timeout)
        deadline = budget.deadline
        self._ensure_running(timeout_s=max(.001, budget.remaining))
        run = _Run(session_id, copy_context(), deadline, cancel,
                   model_stream, execute, on_event, frozenset(names), interaction, budget)
        if run.cancel_event.is_set():
            raise NativeSDKError('native_cancelled')
        with self._lock:
            if self._runs_stopped:
                raise NativeSDKError('native_runtime_stopping')
            if session_id in self._runs or session_id in self._closing_sessions:
                raise NativeSDKError('native_session_busy')
            if len(self._host) >= _PENDING_LIMIT or len(self._runs) >= _PENDING_LIMIT:
                raise NativeSDKError('native_request_capacity')
            self._runs[session_id] = run
        try:
            if session_id not in self._sessions:
                self._request('session/open', {'session_id': session_id, 'restore': restore, 'cwd': str(self.workspace), **private_capacity}, deadline=run.effective_deadline)
                self._sessions.add(session_id)
            if run.cancel_event.is_set():
                raise NativeSDKError('native_cancelled')
            result = self._request('session/prompt', {'session_id': session_id, 'text': text, 'tools': tools,
                'system': system, 'max_rounds': max_rounds, 'timeout_ms': max(1, int(budget.remaining*1000)),
                'native_interactions': callable(interaction), **({} if command is None else {'command':command}), **private_capacity}, deadline=run.effective_deadline, run=run)
            if (not isinstance(result, dict) or result.get('session_id') != session_id or result.get('engine') != _ENGINE
                    or result.get('status') not in {'completed', 'cancelled', 'timeout', 'failed', 'tool_failed', 'incomplete', 'empty'}
                    or type(result.get('ok')) is not bool or result['ok'] != (result['status'] == 'completed')
                    or not isinstance(result.get('output'), str)):
                self._fail('native_protocol_invalid')
                raise NativeSDKError('native_protocol_invalid')
            if time.monotonic() >= run.effective_deadline and result['status'] == 'completed':
                run.timed_out = True
                run.cancel_event.set()
            end = time.monotonic()+2
            while True:
                with self._lock:
                    active = any(state['run'] is run for state in self._host.values())
                if not active:
                    break
                if time.monotonic() >= end:
                    with self._lock:
                        pending = [state for state in self._host.values() if state['run'] is run]
                        if not pending:
                            break
                        # Node's terminal reply precedes physical host callback cleanup.
                        # Quarantine this session until its last callback really exits;
                        # it has no authority to kill other sessions or Cordis governance.
                        run.draining = True
                        run.cancel_event.set()
                        for state in pending:
                            state['cancel'].set()
                        methods = sorted({state['method'] for state in pending})
                    logging.getLogger(__name__).warning(
                        'native_run_cleanup_pending callbacks=%s methods=%s', len(pending), methods)
                    raise NativeSDKError('native_host_shutdown_incomplete')
                time.sleep(.01)
            if run.callback_failed:
                result = {**result, 'status': 'failed', 'ok': False,
                          'error': 'native_event_callback_failed'}
            elif run.timed_out:
                result = {**result, 'status': 'timeout', 'ok': False, 'error': 'native_timeout'}
            elif run.cancel_event.is_set() and result['status'] == 'completed':
                # Physical completion/output remain facts, but a cancelled caller
                # cannot receive success while its journal consumer was unfinished.
                result = {**result, 'status': 'cancelled', 'ok': False, 'error': 'native_cancelled'}
            return result
        finally:
            with self._lock:
                if not run.draining:
                    self._runs.pop(session_id, None)

    def close(self, *, timeout_s=5):
        """Bounded cancellation and physical process/RPC cleanup; incomplete work raises."""
        if _event_callback_owner.get() == (self, threading.get_ident()):
            raise NativeSDKError('native_shutdown_reentrant')
        with self._start_lock:
            return self._close(timeout_s=timeout_s)

    def _ensure_running(self, *, timeout_s=10):
        """Only the first use may start; restart requires explicit lifecycle start."""
        with self._start_lock:
            if self._closing:
                raise NativeSDKError('native_runtime_closed')
            if self._failure:
                raise NativeSDKError(self._failure)
            if self._started and self.pid is None:
                raise NativeSDKError('native_runtime_unavailable')
            self.start(timeout_s=timeout_s)

    def _close(self, *, timeout_s):
        deadline = time.monotonic()+_timeout(timeout_s)
        if threading.current_thread() in self._threads:
            raise NativeSDKError('native_shutdown_reentrant')
        child = self._process
        forced = False
        self._closing = True
        with self._lock:
            runs = list(self._runs.values())
        for run in runs:
            try:
                self._cancel(run, deadline=deadline)
            except Exception:
                forced = True
        while self._runs and time.monotonic() < deadline:
            time.sleep(.01)
        if child is not None and child.poll() is None and not self._failure and not self._runs:
            try:
                self._request('shutdown', {}, deadline=deadline)
            except Exception:
                forced = True
        try:
            if child is not None:
                child.wait(timeout=max(.01, deadline-time.monotonic()))
        except subprocess.TimeoutExpired:
            forced = True
            self._fail('native_shutdown_forced')
            try:
                child.wait(timeout=1)
            except subprocess.TimeoutExpired:
                raise NativeSDKError('native_process_shutdown_incomplete') from None
        for stream in (child.stdin, child.stdout, child.stderr) if child is not None else ():
            try:
                stream.close()
            except (OSError, ValueError):
                pass
        with self._lock:
            owned = list(self._owned_instances)
        if owned and self.executor:
            def dispose():
                for registration, instance in owned:
                    try:
                        result = self.executor.dispose(registration_id=registration, instance_id=instance)
                        if not isinstance(result, dict) or result.get('disposed') is not True:continue
                    except Exception:
                        continue
                    with self._lock:
                        self._owned_instances.discard((registration, instance))
            cleanup = threading.Thread(target=dispose, name='native-sdk-executor-cleanup', daemon=True)
            cleanup.start()
            cleanup.join(max(0, deadline-time.monotonic()))
        for thread in self._threads:
            thread.join(max(0, deadline-time.monotonic()))
        with self._lock:
            incomplete = bool(self._host or self._owned_instances or self._runs or any(t.is_alive() for t in self._threads))
            self._sessions.clear()
            self._process = None
        if incomplete:
            raise NativeSDKError('native_host_shutdown_incomplete')
        return {'stopped': True, 'forced': forced}
