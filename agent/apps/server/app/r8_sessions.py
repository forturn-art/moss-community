"""Bounded R8 run/review lifecycle using public files/assets and one budget.

No model, installation or generic shell routing. Temporary outputs stay charged
until deleted. Asset confirmation is a separately injected trusted user action.
"""
import base64
from contextvars import Context
import hashlib
import hmac
import json
import os
from pathlib import Path
import shutil
import stat
import tempfile
import threading
import time
from types import SimpleNamespace

from dsh_plugin_runtime.governance_usage import active_plugin
from dsh_plugin_runtime.host import require_principal
from .r8_execution import R8InputConsumer
from .r8_linux import RESERVED_BYTES


class R8Service:
    def __init__(self, *, files, assets, runner, data_dir, authorize,
                 budget_factory=None, confirm_asset=None,
                 issue_cleanup=None, cleanup_asset=None, recover_budget=None, journal=None, cleanup_reference=None, preview_seconds=900):
        if budget_factory is None:
            from .file_snapshot_budget import snapshot_budget
            budget_factory = snapshot_budget
        if recover_budget is None:
            from .file_snapshot_budget import recover_snapshot_budget
            recover_budget = recover_snapshot_budget
        self.recover_budget = recover_budget
        self.journal, self.cleanup_reference = journal, cleanup_reference
        self.files, self.assets, self.runner = files, assets, runner
        self.authorize, self.budget_factory = authorize, budget_factory
        self.confirm_asset = confirm_asset
        self.issue_cleanup, self.cleanup_asset = issue_cleanup, cleanup_asset
        self.root = Path(data_dir).resolve()
        self.root.mkdir(parents=True, mode=0o700, exist_ok=True)
        if self.root.is_symlink() or self.root.stat().st_uid != os.getuid():raise ValueError('invalid_r8_root')
        self.root.chmod(0o700)
        self.preview_seconds = preview_seconds
        self._runs, self._lock, self._closed = {}, threading.RLock(), False
        self._monitor = None

    @staticmethod
    def _root_only():
        if active_plugin.get() is not None:raise PermissionError('r8_root_entry_required')

    def _ensure(self, item, *, source=False):
        if item.cancel.is_set():raise ValueError('request_cancelled')
        if self.authorize(item.principal) is not True or item.session_check() is not True:
            raise PermissionError('r8_authorization_revoked')
        if source:
            value = self.files.invoke({'action':'describe','file_ref':item.request['file_ref']},item.principal)
            if (value.get('version') != item.request['expected_version']
                    or value.get('sha256') != item.request['expected_sha256']):raise ValueError('file_changed')

    def _owned(self, principal, run_id):
        self._root_only();principal = require_principal(principal)
        with self._lock:item = self._runs.get(run_id)
        if item is None or (principal.tenant_id,principal.account_id) != (item.principal.tenant_id,item.principal.account_id):
            raise PermissionError('r8_run_not_found')
        return item

    def _record(self, item):
        if item.folder is None:return
        if self.journal is not None:
            self.journal.run(item.resource_id,item.principal.tenant_id,item.principal.account_id)
        value = {'run_id':item.run_id,'resource_id':item.resource_id,
                 'tenant':item.principal.tenant_id,'account':item.principal.account_id,
                 'source':{key:item.request[key] for key in ('file_ref','expected_version','expected_sha256')},
                 'script_sha256':hashlib.sha256(item.request['script'].encode()).hexdigest(),
                 'state':item.state,'files':item.outputs,'assets':item.assets,'receipts':item.receipts}
        pending = item.folder/'session.pending'
        pending.write_text(json.dumps(value));pending.chmod(0o600)
        pending.replace(item.folder/'session.json')

    def describe(self, principal, file_ref):
        self._root_only();principal = require_principal(principal)
        if (not {'task:run','resource:query'} <= principal.permissions
                or self.authorize(principal) is not True):raise PermissionError('r8_permission_denied')
        if not isinstance(file_ref,str) or not 1<=len(file_ref)<=200:raise ValueError('r8_invalid_request')
        value = self.files.invoke({'action':'describe','file_ref':file_ref},principal)
        from .r8_execution import _identity
        _identity(value,file_ref)
        return {key:value[key] for key in ('file_ref','version','sha256','name','total_bytes')}

    def availability(self, principal):
        self._root_only();principal = require_principal(principal)
        if (not {'task:run','resource:query'} <= principal.permissions
                or self.authorize(principal) is not True):raise PermissionError('r8_permission_denied')
        try:self._require_available()
        except RuntimeError:return {'available':False,'reason':'r8_environment_unavailable'}
        return {'available':True}

    def _require_available(self):
        # The product root supplies the Linux provider; injected test runners
        # may omit the deployment probe because they never execute user code.
        probe = getattr(self.runner, 'require_available', None)
        if callable(probe):probe()

    def start(self, principal, *, file_ref, expected_version, expected_sha256, script,
              session_check=lambda:True, cancel_event=None, deadline=None):
        self._root_only()
        # Admission stays serialized through registration. Finished histories
        # cannot retain an unbounded number of scripts/session closures.
        with self._lock:
            if len(self._runs)>=256:
                for key,item in list(self._runs.items()):
                    if (item.charge is None and item.state in ('saved','partially_saved','cancelled','failed')
                            and (item.worker is None or not item.worker.is_alive())):
                        del self._runs[key]
                        if len(self._runs)<256:break
            if len(self._runs)>=256:raise ValueError('r8_capacity')
            return self._start_locked(principal,file_ref=file_ref,expected_version=expected_version,
                expected_sha256=expected_sha256,script=script,session_check=session_check,
                cancel_event=cancel_event,deadline=deadline)

    def _start_locked(self, principal, *, file_ref, expected_version, expected_sha256, script,
              session_check=lambda:True, cancel_event=None, deadline=None):
        self._root_only();principal = require_principal(principal)
        if not {'task:run','resource:query'} <= principal.permissions:raise PermissionError('r8_permission_denied')
        with self._lock:
            if self._closed:raise ValueError('r8_closed')
            if sum(item.state not in ('saved','partially_saved','cancelled','failed') for item in self._runs.values()) >= 16:
                raise ValueError('r8_capacity')
        item = SimpleNamespace(principal=principal,request={'file_ref':file_ref,'expected_version':expected_version,
            'expected_sha256':expected_sha256,'script':script},session_check=session_check,
            cancel=cancel_event or threading.Event(),deadline=deadline,state='preparing',
            terminal_state='failed',run_id=None,resource_id=None,folder=None,charge=None,budget=None,budget_exit_attempted=False,guest_verified=True,
            outputs=[],assets=[],tokens={},receipts=[],review_digest=None,error=None,
            lock=threading.RLock(),worker=None,expires=time.monotonic()+self.preview_seconds)
        self._ensure(item)
        self._require_available()
        self._ensure(item,source=True)
        # Admission precedes every run directory and user byte written to disk.
        item.budget = self.budget_factory(principal,RESERVED_BYTES,
            lambda:item.guest_verified and (item.folder is None or not item.folder.exists() and not item.folder.is_symlink()),
            cancel_event=item.cancel,deadline=deadline)
        item.charge = item.budget.__enter__()
        item.resource_id = item.charge.resource_id
        item.run_id = item.resource_id.removeprefix('snapshot:')
        try:
            item.folder = Path(tempfile.mkdtemp(prefix=item.run_id+'-',dir=self.root))
            item.charge.register_directory(item.folder,automatic_recovery=False)
            self._record(item)
            with self._lock:self._runs[item.run_id] = item
            item.worker = threading.Thread(target=lambda:Context().run(self._work,item),daemon=True,name='r8-run-'+item.run_id[:8])
            item.worker.start()
            with self._lock:
                if self._monitor is None:
                    self._monitor = threading.Thread(target=self._watch,daemon=True,name='r8-review-cleanup')
                    self._monitor.start()
            return {'run_id':item.run_id,'state':'preparing'}
        except BaseException:
            self._dispose(item);raise

    def _work(self, item):
        try:
            item.state = 'running';self._record(item)
            with R8InputConsumer(self.files).open(item.principal,**item.request,
                    cancel_event=item.cancel,deadline=item.deadline) as selected:
                from dataclasses import replace
                original = selected.check
                def check():
                    self._ensure(item);original()
                result = self.runner.execute(replace(selected,check=check),item.charge,item.folder)
                check()
            self._guest_state(item)
            if not item.guest_verified:raise ValueError('r8_cleanup_pending')
            output_dir = item.folder/'outputs';output_dir.mkdir(mode=0o700)
            total = 0
            for index, value in enumerate(result['files']):
                content = value['content'];total += len(content)
                if (not content or total > 16*1024*1024 or index >= 16
                        or hashlib.sha256(content).hexdigest() != value['sha256']):raise ValueError('r8_invalid_output')
                self._ensure(item,source=True)
                path = output_dir/str(index)
                with path.open('xb') as stream:stream.write(content)
                path.chmod(0o600)
                item.outputs.append({'name':value['name'],'size_bytes':len(content),'sha256':value['sha256'],'slot':str(index)})
            if not item.outputs:raise ValueError('r8_empty_output')
            logs = result['log']
            if len(logs)>65536:raise ValueError('r8_log_limit')
            (item.folder/'run.log').write_bytes(logs)
            self._ensure(item,source=True)
            digest_value = [item.run_id,item.request['file_ref'],item.request['expected_version'],item.request['expected_sha256'],item.outputs]
            item.review_digest = hashlib.sha256(json.dumps(digest_value,sort_keys=True).encode()).hexdigest()
            with item.lock:
                self._ensure(item,source=True)
                item.state = 'review';item.expires = time.monotonic()+self.preview_seconds;self._record(item)
        except BaseException as exc:
            item.error = str(exc) if str(exc) in ('request_cancelled','request_timeout','file_changed','r8_busy') else 'r8_run_failed'
            item.terminal_state = 'cancelled' if item.cancel.is_set() else 'failed'
            item.state = 'cancelling' if item.cancel.is_set() else 'cleaning'
            self._guest_state(item)
            self._dispose(item)

    @staticmethod
    def _guest_state(item):
        if item.folder is None:return
        marker = item.folder/'runtime.json'
        if marker.exists():
            value = json.loads(marker.read_text())
            item.guest_verified = value.get('guest_deleted') is True and value.get('vm_stopped') is True

    def status(self, principal, run_id):
        item = self._owned(principal,run_id)
        return {'run_id':run_id,'state':item.state,'error':item.error,'receipts':list(item.receipts)}

    def preview(self, principal, run_id):
        item = self._owned(principal,run_id)
        with item.lock:
            self._ensure(item,source=True)
            if item.state != 'review':raise ValueError('r8_not_ready')
            files = []
            for output in item.outputs:
                content = self._read(item,output)
                files.append({key:output[key] for key in ('name','size_bytes','sha256')} |
                    {'preview':content[:8192].decode('utf-8','replace'),'truncated':len(content)>8192})
            return {'run_id':run_id,'review_digest':item.review_digest,'files':files,'requires_confirmation':True}

    @staticmethod
    def _read(item, output):
        path = item.folder/'outputs'/output['slot']
        fd = os.open(path,os.O_RDONLY|os.O_NOFOLLOW)
        with os.fdopen(fd,'rb') as stream:
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size != output['size_bytes']:
                raise ValueError('r8_output_changed')
            content = stream.read(output['size_bytes']+1)
        if len(content)!=output['size_bytes'] or hashlib.sha256(content).hexdigest()!=output['sha256']:
            raise ValueError('r8_output_changed')
        return content

    def confirm(self, principal, run_id, review_digest):
        item = self._owned(principal,run_id)
        with item.lock:
            self._ensure(item,source=True)
            if item.state == 'saved':return self.status(principal,run_id)
            if (item.state != 'review' or not isinstance(review_digest,str)
                    or not hmac.compare_digest(review_digest,item.review_digest)):raise ValueError('r8_preview_changed')
            if not callable(self.confirm_asset):raise PermissionError('user_confirmation_required')
            item.state = 'confirming';self._record(item)
            try:
                for index, output in enumerate(item.outputs):
                    self._ensure(item,source=True)
                    content = self._read(item,output)
                    transaction = (self.journal.prepare(item.resource_id,index) if self.journal is not None
                                   else {'transaction_ref':'r8-'+run_id+'-'+str(index),
                                         'begin_key':'r8-'+run_id+'-'+str(index)})
                    begun = self.assets.invoke({'action':'begin','name':output['name'],'content_type':'application/octet-stream',
                        'size_bytes':len(content),'content_sha256':output['sha256'],
                        'idempotency_key':transaction['begin_key']},item.principal,cancel_event=item.cancel)
                    reference = begun['asset_ref'];item.assets.append(reference)
                    if self.journal is not None:self.journal.begun(transaction['transaction_ref'],reference)
                    self._record(item)
                    if self.issue_cleanup is not None:item.tokens[reference] = self.issue_cleanup(item.principal,reference)
                    offset = 0;version = begun['version']
                    while offset < len(content):
                        self._ensure(item,source=True)
                        chunk = content[offset:offset+1024*1024]
                        appended = self.assets.invoke({'action':'append','asset_ref':reference,'offset':offset,
                            'content_base64':base64.b64encode(chunk).decode()},item.principal,cancel_event=item.cancel)
                        offset += len(chunk);version = appended['version']
                    self._ensure(item,source=True)
                    sealed = self.assets.invoke({'action':'seal','asset_ref':reference,'expected_version':version},
                        item.principal,cancel_event=item.cancel)
                    self._ensure(item,source=True)
                    receipt = self.confirm_asset({'action':'commit','asset_ref':reference,
                        'expected_version':sealed['version'],'preview_digest':sealed['preview_digest']},item.principal)
                    if receipt.get('state') != 'committed':raise ValueError('r8_commit_uncertain')
                    item.receipts.append(receipt)
                    if self.journal is not None:self.journal.saved(transaction['transaction_ref'])
                    self._record(item)
                item.terminal_state = 'saved';self._dispose(item)
                return self.status(principal,run_id)
            except BaseException:
                item.terminal_state = 'failed';item.state = 'cleaning'
                item.error = 'r8_save_failed';self._dispose(item);raise

    def cancel(self, principal, run_id):
        item = self._owned(principal,run_id);item.cancel.set()
        if item.worker is not None and item.worker.is_alive():return {'run_id':run_id,'state':'cancelling'}
        with item.lock:
            if item.state != 'saved':
                item.terminal_state = 'cancelled';item.state = 'cancelling'
            self._dispose(item)
        return self.status(principal,run_id)

    def _dispose(self, item):
        with item.lock:
            if item.charge is None:return
            try:
                committed = {value.get('asset_ref') for value in item.receipts}
                references = ({value['asset_ref']:value for value in self.journal.references(item.resource_id)}
                              if self.journal is not None else {})
                for reference in item.assets:
                    if reference in committed:continue
                    proof = references.get(reference)
                    if self.journal is not None and proof is None:
                        if self.journal.has_unknown(item.resource_id):raise ValueError('r8_begin_outcome_unknown')
                        continue  # Already durably cleaned by an earlier attempt.
                    if self.cleanup_asset is not None and reference in item.tokens:
                        result = self.cleanup_asset(item.tokens[reference])
                    elif proof is not None and self.cleanup_reference is not None:
                        result = self.cleanup_reference(proof)
                    else:
                        raise ValueError('r8_asset_cleanup_authority_missing')
                    if (not isinstance(result,dict) or result.get('asset_ref') != reference
                            or result.get('state') not in ('cancelled','expired') or result.get('budget_released') is not True):
                        raise ValueError('r8_asset_cleanup_pending')
                    if proof is not None:self.journal.settled(proof['transaction_ref'])
                if self.journal is not None:
                    # A lost begin reply never entered item.assets. The durable
                    # root callback resolves only that original transaction.
                    for proof in self.journal.references(item.resource_id,include_unknown=True):
                        if self.cleanup_reference is None:
                            raise ValueError('r8_asset_cleanup_authority_missing')
                        self.cleanup_reference(proof)
                    if self.journal.has_unknown(item.resource_id):
                        raise ValueError('r8_begin_outcome_unknown')
                self._guest_state(item)
                if not item.guest_verified:raise ValueError('r8_guest_cleanup_pending')
                if item.folder is not None and item.folder.exists():shutil.rmtree(item.folder)
                if item.budget_exit_attempted:
                    # A failed generator __exit__ is closed, so retrying it can
                    # never prove that the durable reservation was released.
                    result = self.recover_budget(item.resource_id,verify_deleted=lambda:
                        item.guest_verified and not item.folder.exists() and not item.folder.is_symlink())
                    if not isinstance(result,dict) or result.get('ok') is not True:
                        raise ValueError('r8_budget_cleanup_pending')
                else:
                    item.budget_exit_attempted = True
                    item.budget.__exit__(None,None,None)
                item.charge = None
                if self.journal is not None:self.journal.forget(item.resource_id)
                if item.receipts:
                    item.state = 'saved' if len(item.receipts)==len(item.outputs) else 'partially_saved'
                else:item.state = item.terminal_state
            except BaseException:
                item.state = 'saved_cleanup_pending' if item.receipts else 'cleanup_pending'
                item.error = 'r8_cleanup_pending'
                if item.folder is not None and item.folder.exists():self._record(item)

    def _watch(self):
        while True:
            with self._lock:
                runs = list(self._runs.values())
                if self._closed or not any(item.state in ('preparing','running','review','confirming') for item in runs):
                    self._monitor = None;return
            for item in runs:
                if item.state != 'review':continue
                try:
                    self._ensure(item,source=True)
                    if time.monotonic() >= item.expires:raise ValueError('r8_preview_expired')
                except (ValueError,PermissionError,RuntimeError):self.cancel(item.principal,item.run_id)
            time.sleep(.2)

    def close(self):
        self._root_only()
        with self._lock:self._closed = True;runs = list(self._runs.values())
        for item in runs:item.cancel.set()
        for item in runs:
            if item.worker is not None:item.worker.join(75)
            if item.worker is not None and item.worker.is_alive():raise RuntimeError('r8_worker_not_stopped')
            self._dispose(item)
