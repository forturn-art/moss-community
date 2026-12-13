"""Composition-root native learning scheduler; business state stays in memory.

All work uses the root's executor and nonblocking capacity admission. No RPC,
model call or account scan runs on the ordinary scheduler's tick thread.
"""
from contextlib import nullcontext
from copy import deepcopy
from dataclasses import dataclass, field
import hashlib
import logging
import sqlite3
import threading
from concurrent.futures import wait
import time
import uuid

from dsh_plugin_runtime.host_authorization import AccountIdentityPageRequest, validate_identity_page


_LOG = logging.getLogger(__name__)
_CONFIG_KEYS = frozenset({
    'memory_enabled', 'memory_auto_capture', 'memory_tool_capture', 'memory_first_guide',
    'memory_auto_limit', 'memory_style_limit', 'memory_project_context_limit',
    'memory_custom_limit', 'memory_compress_threshold', 'memory_rule_common',
    'memory_rule_priority', 'memory_rule_auto', 'memory_rule_style',
    'memory_rule_project', 'memory_rule_custom', 'memory_rule_guide',
})
_SUCCESS = frozenset({'committed', 'unchanged'})
_TERMINAL = _SUCCESS | {'conflict', 'disabled', 'failed', 'undone'}


def project_learning_config(value):
    """Return only the public memory learning config; never forward host secrets."""
    if not isinstance(value, dict):
        raise ValueError('native_memory_config_required')
    return {key: deepcopy(item) for key, item in value.items() if key in _CONFIG_KEYS}


@dataclass
class _AccountTask:
    tenant: str
    account: str
    cancel: threading.Event = field(default_factory=threading.Event)
    deadline: float = 0
    token: str | None = None
    items: list = field(default_factory=list)
    group: list = field(default_factory=list)
    expected: tuple | None = None
    generation: int | None = None
    read_attempt: str | None = None
    manual_request: str | None = None


@dataclass
class _UnknownCommit:
    attempt: str
    token: str
    items: list
    group: list
    generation: int
    next_commit_at: float = 0


class NativeMemoryBackground:
    """Trusted root callbacks supply current actors, permissions and model scopes.

    project_for(actor, project_id) and plugin_allowed(actor_or_None) return bool;
    None is the platform-only approval gate before typed identity control.
    submit(fn) returns a Future; acquire_slot() must be nonblocking. close waits
    for this object's physical Futures, and never shuts down the shared pool.
    """
    def __init__(self, *, documents, account_for, conversation_for, project_for,
                 config_for, plugin_allowed, submit, acquire_slot, release_slot,
                 model_scope_for, observation_for=None, archive=None):
        self._documents = documents
        self._account_for, self._conversation_for = account_for, conversation_for
        self._project_for, self._config_for = project_for, config_for
        self._plugin_allowed, self._submit = plugin_allowed, submit
        self._acquire_slot, self._release_slot = acquire_slot, release_slot
        self._model_scope_for, self._observation_for = model_scope_for, observation_for
        self._archive = archive
        self._lock = threading.RLock()
        self._closed = False
        self._scan_cancel = threading.Event()
        self._scan_pending = False
        self._after = None
        self._accounts = {}
        self._futures = set()
        self._unknown = {}
        self._recovery_after = None
        self._stale = {}
        self._stale_after = {}
        self._claim_after = {}
        self._generations = {}

    def tick(self):
        """Submit at most one identity-page job without waiting for capacity/RPC."""
        with self._lock:
            if self._closed or self._scan_pending:
                return False
        if self._plugin_allowed(None) is not True:
            return False
        with self._lock:
            if self._closed or self._scan_pending:
                return False
            self._scan_pending = True
            if self._schedule(self._scan, None):
                return True
            self._scan_pending = False
            return False

    def _schedule(self, fn, key):
        # Caller holds the root-local lock; close cannot miss a submitted Future.
        if self._closed or not self._acquire_slot():
            return False
        try:
            future = self._submit(fn)
        except Exception:
            self._release_slot()
            _LOG.warning('Native memory executor rejected submission')
            return False
        self._futures.add(future)
        future.add_done_callback(lambda done: self._done(done, key))
        return True

    def _done(self, future, key):
        with self._lock:
            self._futures.discard(future)
            if key is None:
                self._scan_pending = False
            else:
                self._accounts.pop(key, None)
            self._release_slot()
        if not future.cancelled() and future.exception() is not None:
            # Never log source text, account configuration or provider exceptions.
            _LOG.warning('Native memory background task failed')

    def _scan(self):
        if self._scan_cancel.is_set() or self._plugin_allowed(None) is not True:
            return
        # A committed-but-unreadable run may have consumed its last increment.
        # Recover only those already-known identities, independent of enumeration.
        with self._lock:
            known = sorted(set(self._unknown) | {key for key, records in self._stale.items()
                           if any(row['state'] == 'unknown' for row in records.values())})
        later = [key for key in known if self._recovery_after is None or key > self._recovery_after]
        earlier = [key for key in known if self._recovery_after is not None and key <= self._recovery_after]
        for key in (later+earlier)[:32]:
            if not self._dispatch(key):
                return
            self._recovery_after = key
        request = AccountIdentityPageRequest(limit=32, after=self._after)
        rows = self._documents.control_accounts(request, cancel_event=self._scan_cancel,
                                                deadline=time.monotonic()+90)
        rows = validate_identity_page(rows, request)
        if self._scan_cancel.is_set() or self._plugin_allowed(None) is not True:
            return
        for row in rows:
            key = row['tenant'], row['account']
            if key not in known and not self._dispatch(key):
                return  # Cursor leaves the unscheduled identity for the next tick.
            self._after = key
        if len(rows) < request.limit:
            self._after = None

    def request_run(self, actor):
        """Admit one current user's manual batch into the existing bounded scheduler."""
        if not isinstance(actor, dict):
            return {'accepted': False, 'reason': 'unavailable'}
        key = actor.get('tenant_id'), actor.get('account_id')
        if not all(isinstance(value, str) and value for value in key):
            return {'accepted': False, 'reason': 'unavailable'}
        task = _AccountTask(*key)
        current = self._read_actor(task)
        if current is None:
            return {'accepted': False, 'reason': 'unavailable'}
        if self._actor(task) is None:
            return {'accepted': False, 'reason': 'disabled'}
        with self._lock:
            if self._closed:
                return {'accepted': False, 'reason': 'unavailable'}
            if key in self._accounts:
                return {'accepted': False, 'reason': 'already_running'}
        accepted = self._dispatch(key, manual_request=uuid.uuid4().hex)
        return {'accepted': accepted, 'reason': 'scheduled' if accepted else 'busy'}

    def _dispatch(self, key, *, manual_request=None):
        # Current platform callbacks run outside our lock, avoiding lock inversion
        # with provider commit-time callbacks on SDK execution threads.
        task = _AccountTask(*key, manual_request=manual_request)
        with self._lock:
            history = key in self._unknown or any(row['state'] == 'unknown'
                        for row in self._stale.get(key, {}).values())
        if (self._read_actor(task) if history else self._actor(task)) is None:
            return manual_request is None
        with self._lock:
            if self._closed:
                return False
            if key in self._accounts:
                return manual_request is None
            self._accounts[key] = task
            if self._schedule(lambda: self._run(task), key):
                return True
            self._accounts.pop(key, None)
            return False

    def _config(self, actor):
        try:
            return project_learning_config(self._config_for(actor))
        except ValueError:
            return None

    def _actor(self, task):
        actor = self._identity(task)
        if actor is None:
            return None
        config = self._config(actor)
        if (config is None or config.get('memory_enabled', True) is not True
                or config.get('memory_auto_capture', True) is not True):
            return None
        return actor

    def _identity(self, task):
        actor = self._account_for(task.account)
        if (not isinstance(actor, dict) or actor.get('account_id') != task.account
                or actor.get('tenant_id') != task.tenant or self._plugin_allowed(actor) is not True):
            return None
        return actor

    def _read_actor(self, task):
        actor = self._identity(task)
        if actor is None or 'memory:read' not in (actor.get('permissions') or []):
            return None
        return actor

    def _valid_items(self, task, actor, items):
        for item in items:
            if (not isinstance(item, dict) or type(item.get('increment_id')) is not int
                    or item['increment_id'] <= 0 or type(item.get('generation')) is not int
                    or item['generation'] != task.generation):
                return False
            cid, pid = item.get('conversation_id'), item.get('project_id')
            if not isinstance(cid, str) or not cid or (pid is not None and not isinstance(pid, str)):
                return False
            conv = self._conversation_for(cid)
            if (not isinstance(conv, dict) or conv.get('tenant') != task.tenant
                    or conv.get('owner_account_id') != task.account or conv.get('project') != pid
                    or (pid is not None and self._project_for(actor, pid) is not True)):
                return False
        return True

    def authorize(self, actor, action, params):
        """Repeatable SDK callback: only this active task's exact live invocation."""
        if not isinstance(actor, dict) or not isinstance(params, dict):
            return False
        key = actor.get('tenant_id'), actor.get('account_id')
        with self._lock:
            task = self._accounts.get(key)
            expected = task.expected if task else None
            if (self._closed or task is None or task.cancel.is_set()
                    or time.monotonic() >= task.deadline or expected != (action, params)):
                return False
        current = self._read_actor(task) if action == 'get_learning_run' else self._actor(task)
        if current is None:
            return False
        if action == 'native_capture_status':
            valid = params == {}
        elif action == 'claim_native_capture':
            after = 0 if task.manual_request else self._claim_after.get(key, 0)
            expected_claim = {'after_id': after} if after else {}
            if task.manual_request:
                expected_claim['manual_request'] = task.manual_request
            valid = params == expected_claim and task.token is None
        elif action == 'finish_capture':
            valid = (params == {'token': task.token, 'completed': False}
                     and isinstance(task.token, str) and len(task.token) == 32)
        elif action == 'propose_native_learning':
            valid = (bool(task.group) and self._valid_items(task, current, task.group)
                     and params == {'token': task.token,
                        'ids': [item['increment_id'] for item in task.group],
                        'project_id': task.group[0]['project_id'], 'generation': task.generation,
                        'config': self._config(current)})
        elif action == 'get_learning_run':
            valid = params == {'attempt_id': task.read_attempt} and bool(task.read_attempt)
        elif action == 'commit_native_learning':
            valid = bool(task.group) and self._valid_items(task, current, task.group)
            valid = valid and params.get('config') == self._config(current)
        else:
            valid = False
        with self._lock:
            return bool(valid and not self._closed and not task.cancel.is_set()
                        and time.monotonic() < task.deadline and task.expected is expected
                        and self._accounts.get(key) is task)

    def _call(self, task, action, params, *, write):
        with self._lock:
            task.expected = (action, deepcopy(params))
        try:
            actor = self._read_actor(task) if action == 'get_learning_run' else self._actor(task)
            if actor is None or not self.authorize(actor, action, params):
                raise PermissionError('native_memory_background_not_authorized')
            if self._archive is not None and action in {
                    'propose_native_learning', 'commit_native_learning', 'get_learning_run'}:
                return self._archived_learning_call(task, actor, action, params, write)
            return self._documents.background_call(action, params, actor, write=write,
                cancel_event=task.cancel, deadline=task.deadline)
        finally:
            with self._lock:
                task.expected = None

    def _archived_learning_call(self, task, actor, action, params, write):
        from .interaction_archive import ArchiveBinding, archive_scope

        refs = [{key: item[key] for key in ('increment_id', 'conversation_id', 'native_run_id', 'project_id',
                                            'generation') if item.get(key) is not None} for item in task.group]
        attempt = params.get('attempt_id')
        batch = ','.join(str(ref['increment_id']) for ref in refs)
        request_id = attempt or f'learning:{task.generation}:{hashlib.sha256(batch.encode()).hexdigest()}'
        links = {'scenario': action, 'channel': 'background', 'job_id': attempt,
                 'project_id': refs[0].get('project_id') if refs else None}
        archive = self._archive
        receipt = archive.admit(tenant=task.tenant, account_id=task.account, source='memory_learning',
                                request_id=request_id, links=links)
        if refs:
            archive.bind_sources(receipt, [r['conversation_id'] for r in refs])
        archive.record_input(receipt, {'sources': refs, 'action': action, 'config': params.get('config')})
        binding = ArchiveBinding(archive, receipt, task.tenant, task.account)
        with binding.executing(), archive_scope(binding):
            try:
                result = self._documents.background_call(action, params, actor, write=write,
                                                         cancel_event=task.cancel, deadline=task.deadline)
            except Exception as exc:
                status = ('cancelled' if task.cancel.is_set() else 'timeout' if isinstance(exc, TimeoutError)
                          else 'refused' if isinstance(exc, PermissionError) else 'delivery_unknown')
                try:
                    archive.finish(receipt, status=status, output={'action': action, 'error_type': type(exc).__name__})
                except (ValueError, OSError, sqlite3.Error):
                    _LOG.warning('Native memory archival error could not be attached')
                raise
        state = result.get('state') if isinstance(result, dict) else None
        status = 'completed' if state in _SUCCESS | {'proposed'} else 'failed' if state in _TERMINAL else 'delivery_unknown'
        try:
            archive.finish(receipt, status=status, output=result,
                           links={'job_id': result.get('id')} if isinstance(result, dict) else None)
        except (ValueError, OSError, sqlite3.Error):
            # A source may have been deleted while the trusted worker was active.
            # A reporting failure must never cause an already accepted write to run again.
            _LOG.warning('Native memory archival result could not be attached')
        return result

    def _run(self, task):
        task.deadline = time.monotonic()+90
        key = task.tenant, task.account
        self._poll_stale(task)
        pending = self._unknown.get(key)
        try:
            status = self._call(task, 'native_capture_status', {}, write=False)
        except Exception:
            if pending is not None:
                self._resume_unknown(task, pending, current_generation=None)
            return
        try:
            if (not isinstance(status, dict) or status.get('enabled') is not True
                    or status.get('processing_version') != 'native-personal-v1'
                    or type(status.get('generation')) is not int or status['generation'] < 0):
                return
            task.generation = status['generation']
            if self._generations.get(key) != task.generation:
                self._claim_after[key] = 0
                self._generations[key] = task.generation
            if pending is not None:
                if pending.generation != task.generation:
                    self._detach_unknown(task, pending, 'generation_changed', 'unknown')
                else:
                    self._resume_unknown(task, pending, current_generation=task.generation)
                    if key in self._unknown:
                        return
                    if pending.attempt not in self._stale.get(key, {}):
                        self._finish_remaining(task)
                        return
                task.token, task.items, task.group = None, [], []
                task.generation = status['generation']
            after = 0 if task.manual_request else self._claim_after.get(key, 0)
            claim_params = {'after_id': after} if after else {}
            if task.manual_request:
                claim_params['manual_request'] = task.manual_request
            claim = self._call(task, 'claim_native_capture', claim_params, write=True)
            if not isinstance(claim, dict):
                return
            if claim.get('cursor_exhausted') is True:
                if (set(claim) == {'cursor_exhausted', 'after_id', 'items'}
                        and type(claim['after_id']) is int and claim['after_id'] == after
                        and claim['items'] == [] and after > 0):
                    self._claim_after[key] = 0
                return
            token, items = claim.get('token'), claim.get('items')
            if (not isinstance(token, str) or len(token) != 32 or not isinstance(items, list)
                    or not 1 <= len(items) <= 64):
                return
            ids = [item.get('increment_id') if isinstance(item, dict) else None for item in items]
            if any(type(ident) is not int or ident <= after for ident in ids) or len(set(ids)) != len(ids):
                return
            task.token, task.items = token, deepcopy(items)
            self._claim_after[key] = max(ids)
            self._consume(task)
        except Exception:
            _LOG.warning('Native memory account task ended without success')
        finally:
            if key not in self._unknown:
                self._finish_remaining(task)

    def _consume(self, task):
        groups = {}
        actor = self._actor(task)
        if actor is None:
            return
        seen = set()
        for item in task.items:
            if any(row['generation'] == item.get('generation') and item.get('increment_id') in row['ids']
                   for row in self._stale.get((task.tenant, task.account), {}).values()):
                continue
            if not self._valid_items(task, actor, [item]):
                continue
            ident = item['increment_id']
            if ident in seen:
                return
            seen.add(ident)
            groups.setdefault((item['project_id'], item['generation']), []).append(item)
        for group in groups.values():
            task.group = sorted(group, key=lambda item: item['increment_id'])
            actor = self._actor(task)
            if actor is None or not self._valid_items(task, actor, task.group):
                return
            config = self._config(actor)
            params = {'token': task.token, 'ids': [item['increment_id'] for item in task.group],
                      'project_id': group[0]['project_id'], 'generation': task.generation, 'config': config}
            observation = (self._observation_for(actor, deepcopy(task.group))
                           if self._observation_for is not None else nullcontext())
            with observation, self._model_scope_for(actor, task.cancel, task.deadline):
                receipt = self._call(task, 'propose_native_learning', params, write=True)
            if (not isinstance(receipt, dict) or not isinstance(receipt.get('id'), str)
                    or not 0 < len(receipt['id'].strip()) <= 200):
                return
            if receipt.get('state') in _SUCCESS:
                self._remove_group(task)
            elif receipt.get('state') == 'proposed' and isinstance(receipt.get('id'), str):
                if not self._commit(task, receipt['id']):
                    return

    def _remove_group(self, task):
        ids = {item['increment_id'] for item in task.group}
        task.items = [item for item in task.items if item.get('increment_id') not in ids]

    def _commit(self, task, attempt):
        actor = self._actor(task)
        if actor is None or not self._valid_items(task, actor, task.group):
            return False
        pending = _UnknownCommit(attempt, task.token, deepcopy(task.items),
                                 deepcopy(task.group), task.generation)
        try:
            receipt = self._call(task, 'commit_native_learning',
                                 {'attempt_id': attempt, 'config': self._config(actor)}, write=True)
        except Exception:
            with self._lock:
                self._unknown[(task.tenant, task.account)] = pending
            return self._resume_unknown(task, pending, current_generation=task.generation)
        if (not isinstance(receipt, dict) or receipt.get('id') != attempt
                or receipt.get('state') not in _TERMINAL):
            with self._lock:
                self._unknown[(task.tenant, task.account)] = pending
            return False
        if receipt['state'] in _SUCCESS:
            self._remove_group(task)
            return True
        return False

    def _resume_unknown(self, task, pending, *, current_generation):
        key = task.tenant, task.account
        task.token, task.generation = pending.token, pending.generation
        task.items, task.group = deepcopy(pending.items), deepcopy(pending.group)
        task.read_attempt = pending.attempt
        try:
            reader = self._read_actor(task)
            if reader is None:
                return False
            if (current_generation is not None and not task.cancel.is_set()
                    and self._actor(task) is not None and not self._valid_items(task, reader, task.group)):
                # Project-source privacy can deny even the ordinary receipt.
                # Keep its unknown outcome separate so new valid batches can run.
                self._detach_unknown(task, pending, 'sources_stale', 'unknown')
                task.token, task.items, task.group = None, [], []
                return False
            receipt = self._call(task, 'get_learning_run', {'attempt_id': pending.attempt}, write=False)
            if not isinstance(receipt, dict) or receipt.get('id') != pending.attempt:
                return False
            if isinstance(receipt, dict) and receipt.get('state') == 'proposed':
                reader = self._read_actor(task)
                if reader is not None and not self._valid_items(task, reader, task.group):
                    self._detach_unknown(task, pending, 'sources_stale', 'proposed')
                    return False
                actor = self._actor(task)
                if (actor is None or current_generation != pending.generation
                        or time.monotonic() < pending.next_commit_at):
                    return False
                pending.next_commit_at = time.monotonic()+30
                receipt = self._call(task, 'commit_native_learning',
                    {'attempt_id': pending.attempt, 'config': self._config(actor)}, write=True)
            if (not isinstance(receipt, dict) or receipt.get('id') != pending.attempt
                    or receipt.get('state') not in _TERMINAL):
                return False
        except Exception:
            return False  # Keep the known attempt; neither false-finish nor another model.
        with self._lock:
            self._unknown.pop(key, None)
        if receipt['state'] in _SUCCESS:
            self._remove_group(task)
            return True
        return False

    def _detach_unknown(self, task, pending, reason, state):
        key = task.tenant, task.account
        with self._lock:
            self._stale.setdefault(key, {})[pending.attempt] = {
                'attempt_id': pending.attempt, 'token': pending.token, 'generation': pending.generation,
                'ids': [item['increment_id'] for item in pending.group], 'state': state, 'reason': reason}
            self._unknown.pop(key, None)

    def _poll_stale(self, task):
        """Read one known historical receipt; unresolved history never blocks new work."""
        key = task.tenant, task.account
        records = self._stale.get(key, {})
        attempts = sorted(attempt for attempt, row in records.items() if row['state'] == 'unknown')
        if not attempts:
            return
        previous = self._stale_after.get(key, '')
        attempt = next((ident for ident in attempts if ident > previous), attempts[0])
        self._stale_after[key], task.read_attempt = attempt, attempt
        try:
            receipt = self._call(task, 'get_learning_run', {'attempt_id': attempt}, write=False)
            if (isinstance(receipt, dict) and receipt.get('id') == attempt
                    and receipt.get('state') in _TERMINAL | {'proposed'}):
                records[attempt]['state'] = receipt['state']
        except Exception:
            pass  # Retain the precise unknown fact, without any provider write.

    def _finish_remaining(self, task):
        if task.token is None or not task.items:
            return
        try:
            self._call(task, 'finish_capture', {'token': task.token, 'completed': False}, write=True)
        except Exception:
            # Cancellation or revoked rights cannot be borrowed for cleanup: lease expires.
            _LOG.debug('Native memory remaining lease was not released')

    def cancel_account(self, tenant, account):
        """Foreground starts immediately signal the same physical model cancellation."""
        with self._lock:
            task = self._accounts.get((tenant, account))
            if task is not None:
                task.cancel.set()

    def close(self, *, timeout_s=5):
        """Reject/cancel first; retain a truthful receipt for unfinished work."""
        if not isinstance(timeout_s, (int, float)) or not 0 <= timeout_s <= 5:
            raise ValueError("invalid_shutdown_timeout")
        with self._lock:
            self._closed = True
            self._scan_cancel.set()
            for task in self._accounts.values():
                task.cancel.set()
            futures = tuple(self._futures)
            for future in futures:
                future.cancel()
        running = tuple(future for future in futures if not future.done())
        if running:
            wait(running, timeout=timeout_s)
        pending = sum(not future.done() for future in running)
        return {'stopped': not pending, 'pending': pending}
