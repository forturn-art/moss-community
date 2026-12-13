"""Fixed platform byte-snapshot consumer of the sole storage budget ledger.

No identity/provider selection in RPC, no ambient plugin context substitution.
Cleanup uses the existing provider verifier and physical-deletion CAS even when
an account is revoked while a parser holds its disposable local copy.
"""
from contextlib import contextmanager
import uuid
import threading
import json
import re
import os
from pathlib import Path
import shutil
import sqlite3
import stat
from contextlib import closing
from dsh_plugin_runtime.governance_usage import active_plugin
from .storage_budget import StorageBudgetService, _owner_for_platform_binding, _execution_limits, _StorageBudgetPublicFacade

_PROVIDER='platform.file-snapshots'


class _SnapshotBudget(StorageBudgetService):
    def __init__(self,*args,**kwargs):
        if active_plugin.get() is not None:raise PermissionError('platform_snapshot_consumer_required')
        super().__init__(*args,**kwargs)
        from dsh_plugin_runtime.execution_scope import current_execution_cancel,current_execution_deadline
        self._scope_cancel=current_execution_cancel()
        self._scope_deadline=current_execution_deadline()

    def request(self,payload,principal,*,cancel_event=None,deadline=None):
        # Local request() installs its own limits. Rejoin the captured issuing
        # scope explicitly, including when Charge.before_write runs elsewhere.
        from dsh_plugin_runtime.execution_scope import execution_scope,current_execution_cancel,current_execution_deadline
        from dsh_plugin_runtime.host import HostError
        import math
        try:
            captured=None if math.isinf(self._scope_deadline) else self._scope_deadline
            with execution_scope(cancel_event=self._scope_cancel,deadline=captured),execution_scope(cancel_event=cancel_event,deadline=deadline):
                return super().request(payload,principal,cancel_event=current_execution_cancel(),deadline=current_execution_deadline())
        except HostError as exc:return {'ok':False,'error':str(exc)}

    def _provider_id(self):
        # The root-created object is held only by the opaque trusted file grant;
        # callbacks may run under the file consumer context without spoofing it.
        return _PROVIDER


@contextmanager
def snapshot_budget(principal, size, verify_deleted, *, cancel_event=None, deadline=None, authorize=None, storage_owner=None):
    if active_plugin.get() is not None:
        raise PermissionError('platform_snapshot_consumer_required')
    from dsh_plugin_runtime.execution_scope import execution_scope
    with execution_scope(cancel_event=cancel_event,deadline=deadline):
        with _root_binding(storage_owner=storage_owner) as binding:
            database,datasets,rules=binding
            if storage_owner is None:_recover_snapshot_budgets_bound(binding,limit=20)
            budget=_SnapshotBudget(database,datasets,policy_rules=rules)
            try:
                resource='snapshot:'+uuid.uuid4().hex
                cleanup=budget.bind_provider_cleanup(_PROVIDER,lambda value:value==resource and verify_deleted() is True)
                key=uuid.uuid4().hex
                request={'action':'reserve','resource_id':resource,'idempotency_key':'snapshot-reserve-'+key,
                         'purpose':'file-snapshot','size_bytes':size,'count':0,'temporary_bytes':size}
                receipt=None
                class Charge:
                    def __init__(self):
                        self.closed=False;self.sizes={};self.lock=threading.Lock();self.directories=[];self.automatic=True
                    @property
                    def resource_id(self):return resource
                    def register_directory(self,path,*,automatic_recovery=True):
                        if active_plugin.get() is not None:raise PermissionError('platform_snapshot_consumer_required')
                        with self.lock:
                            if self.closed:raise PermissionError('file_output_budget_closed')
                            directory=Path(path)
                            if not directory.is_absolute() or directory.is_symlink():raise ValueError('temporary_directory_invalid')
                            directory=directory.resolve();info=directory.lstat()
                            if (not stat.S_ISDIR(info.st_mode) or info.st_uid!=os.getuid() or info.st_mode&0o077
                                    or type(automatic_recovery) is not bool or len(self.directories)>=32):
                                raise ValueError('temporary_directory_invalid')
                            value={'path':str(directory),'device':info.st_dev,'inode':info.st_ino}
                            if value not in self.directories:self.directories.append(value)
                            self.automatic=self.automatic and automatic_recovery
                            _journal(database,resource,self.directories,self.automatic,'active')
                    def before_write(self,path,total,actor,**limits):
                        nonlocal receipt
                        with self.lock:
                            if self.closed or actor!=principal:raise PermissionError('file_output_budget_closed')
                            if type(total) is not int or total<0:raise ValueError('invalid_file_output_size')
                            key_path=str(path);old=self.sizes.get(key_path,0)
                            if total<old:raise ValueError('file_output_size_conflict')
                            # A failed open may already have reserved these exact bytes.
                            # Reusing that reservation never reuses an old authorization.
                            if authorize is not None and authorize() is not True:
                                raise PermissionError('file_output_authorization_revoked')
                            live=budget.request({'action':'usage'},principal,**limits)
                            if live.get('ok') is not True:raise ValueError(live.get('error','snapshot_owner_inactive'))
                            if total==old:return
                            amount=size+sum(self.sizes.values())-old+total
                            value=budget.request({'action':'resize','resource_id':resource,
                                'idempotency_key':'snapshot-grow-'+uuid.uuid4().hex,
                                'expected_revision':receipt['revision'],'size_bytes':amount,'count':0,
                                'temporary_bytes':amount},principal,**limits)
                            if value.get('ok') is not True:raise ValueError(value.get('error','snapshot_resize_failed'))
                            receipt=value;self.sizes[key_path]=total
                charge=Charge()
                try:
                    receipt=budget.request(request,principal,cancel_event=cancel_event,deadline=deadline)
                    if receipt.get('ok') is not True:raise ValueError(receipt.get('error','snapshot_reserve_failed'))
                    # A disposable copy remains a temporary reservation throughout use;
                    # commit is for durable resources after temporary bytes have gone.
                    yield charge
                finally:
                    with charge.lock:charge.closed=True
                    # Resolve the latest durable revision after an unknown commit response;
                    # release still verifies physical deletion through the bound callback.
                    result=cleanup.release_current_deleted(resource,'snapshot-cleanup-'+key)
                    if result.get('ok') is not True and result.get('error')!='reservation_not_found':
                        # Missing path registration is not deletion proof. Persist a
                        # discoverable pending record and require explicit trusted
                        # verification for an empty directory set on recovery.
                        _journal(database,resource,charge.directories,
                                 charge.automatic if charge.directories else False,'cleanup_pending')
                        raise ValueError('snapshot_cleanup_pending')
                    _forget(database,resource)
            finally:budget.close()



def _journal(database,resource,directories,automatic,state):
    with closing(sqlite3.connect(database,timeout=5)) as db,db:
        db.execute('CREATE TABLE IF NOT EXISTS storage_budget_temporary_path('
            'resource_id TEXT PRIMARY KEY,directories TEXT NOT NULL,pid INTEGER NOT NULL,'
            'automatic INTEGER NOT NULL,state TEXT NOT NULL)')
        db.execute('INSERT INTO storage_budget_temporary_path VALUES(?,?,?,?,?) '
            'ON CONFLICT(resource_id) DO UPDATE SET directories=excluded.directories,'
            'automatic=excluded.automatic,state=excluded.state',
            (resource,json.dumps(directories),os.getpid(),int(automatic),state))


def _forget(database,resource):
    with closing(sqlite3.connect(database,timeout=5)) as db,db:
        if StorageBudgetService._table_exists(db,'storage_budget_temporary_path'):
            db.execute('DELETE FROM storage_budget_temporary_path WHERE resource_id=?',(resource,))


@contextmanager
def _root_binding(*,storage_owner=None,reference=None):
    """Root-only fixed budget binding; never export a raw facade or owner."""
    if active_plugin.get() is not None:raise PermissionError('platform_snapshot_consumer_required')
    def facts(owner):
        if type(owner) is not StorageBudgetService or owner._closed:
            raise ValueError('storage_budget_unavailable')
        if owner.policy_rules is None:raise ValueError('storage_policy_unavailable')
        database,datasets=owner._paths()
        return database,datasets,owner.policy_rules
    if storage_owner is not None:
        # Explicit offline authority must also carry its explicit policy rules.
        if reference is not None or type(storage_owner) is not StorageBudgetService:
            raise PermissionError('platform_snapshot_consumer_required')
        yield facts(storage_owner)
        return
    if reference is None:
        from .hosting import get_host
        reference=get_host().services.get('storage_budget')
    from dsh_plugin_runtime.public_services import _ServiceReference
    from dsh_plugin_runtime.execution_scope import current_execution_cancel,current_execution_deadline
    if type(reference) is _ServiceReference:
        binding=reference._binding
        if binding[0]!='storage_budget' or reference._path or binding[2] is not None:
            raise PermissionError('platform_snapshot_consumer_required')
        with reference._executor._service_lease(binding):
            facade=reference._executor._service_target(binding,())
            if type(facade) is not _StorageBudgetPublicFacade:
                raise PermissionError('platform_snapshot_consumer_required')
            owner=_owner_for_platform_binding(facade)
            with _execution_limits(current_execution_cancel(),current_execution_deadline()):
                yield facts(owner)
        return
    if type(reference) is not _StorageBudgetPublicFacade:
        raise ValueError('storage_budget_unavailable')
    yield facts(_owner_for_platform_binding(reference))


def _dead(pid):
    try:os.kill(pid,0)
    except ProcessLookupError:return True
    except PermissionError:return False
    return False


def _recover_snapshot_budget_bound(resource_id,verify_deleted,binding):
    """Root-only exact recovery. External runtimes require their own proof.

    The identifier is a journal reference, never an authority or an RPC option.
    Auto recovery does not release resources registered with external cleanup.
    """
    database,datasets,rules=binding
    with closing(sqlite3.connect(database,timeout=5)) as db:
        db.row_factory=sqlite3.Row
        if not StorageBudgetService._table_exists(db,'storage_budget_temporary_path'):
            return {'ok':False,'error':'temporary_journal_not_found'}
        row=db.execute('SELECT * FROM storage_budget_temporary_path WHERE resource_id=?',(resource_id,)).fetchone()
    if row is None:return {'ok':False,'error':'temporary_journal_not_found'}
    with closing(sqlite3.connect(database.resolve().as_uri()+'?mode=ro',uri=True,timeout=5)) as db:
        match=db.execute("SELECT 1 FROM storage_budget_reservation WHERE resource_id=? AND provider_id=? AND purpose='file-snapshot' AND state IN ('reserved','cleanup_pending')",(resource_id,_PROVIDER)).fetchone()
    if match is None:return {'ok':False,'error':'temporary_provider_mismatch'}
    if row['state']=='active' and not _dead(row['pid']):return {'ok':False,'error':'temporary_owner_active'}
    if not row['automatic'] and not callable(verify_deleted):return {'ok':False,'error':'external_cleanup_required'}
    directories=json.loads(row['directories'])
    if (not isinstance(directories,list) or len(directories)>32
            or not directories and (row['automatic'] or not callable(verify_deleted))):
        raise ValueError('temporary_journal_invalid')
    for entry in directories:
        if type(entry) is not dict or set(entry)!={'path','device','inode'}:raise ValueError('temporary_journal_invalid')
        path=Path(entry['path'])
        if not path.is_absolute() or path.resolve()!=path:raise ValueError('temporary_directory_changed')
        try:info=path.lstat()
        except FileNotFoundError:continue
        if (path.is_symlink() or not stat.S_ISDIR(info.st_mode) or info.st_uid!=os.getuid()
                or (info.st_dev,info.st_ino)!=(entry['device'],entry['inode'])):
            raise ValueError('temporary_directory_changed')
        shutil.rmtree(path)
    def deleted(value):
        local=all(not Path(item['path']).exists() and not Path(item['path']).is_symlink() for item in directories)
        return value==resource_id and local and (verify_deleted is None or verify_deleted() is True)
    budget=_SnapshotBudget(database,datasets,policy_rules=rules)
    try:
        cleanup=budget.bind_provider_cleanup(_PROVIDER,deleted)
        result=cleanup.release_current_deleted(resource_id,'snapshot-recover-'+resource_id)
        if result.get('ok') is True:_forget(database,resource_id)
        return result
    finally:budget.close()


def recover_snapshot_budget(resource_id,verify_deleted=None):
    with _root_binding() as binding:
        return _recover_snapshot_budget_bound(resource_id,verify_deleted,binding)


def recover_snapshot_budgets(*,limit=20):
    with _root_binding() as binding:
        return _recover_snapshot_budgets_bound(binding,limit=limit)


def _recover_snapshot_budgets_bound(binding,*,limit=20):
    if type(limit) is not int or not 1<=limit<=100:raise ValueError('temporary_recovery_limit')
    database,_,_=binding
    with closing(sqlite3.connect(database,timeout=5)) as db:
        if not StorageBudgetService._table_exists(db,'storage_budget_temporary_path'):return []
        rows=db.execute('SELECT resource_id FROM storage_budget_temporary_path WHERE automatic=1 '
            'ORDER BY rowid LIMIT ?',(limit,)).fetchall()
    result=[]
    for row in rows:
        try:result.append(_recover_snapshot_budget_bound(row[0],None,binding))
        except (ValueError,OSError,sqlite3.Error):result.append({'ok':False,'error':'temporary_recovery_pending'})
    return result


def _external_snapshot_journal_bound(binding,*, limit=100, cursor=None):
    """Root-only fixed-provider metadata; no recovery, content or schema writes."""
    database,_,_=binding
    if type(limit) is not int or not 1<=limit<=100:raise ValueError('temporary_recovery_limit')
    if cursor is not None and (not isinstance(cursor,str) or re.fullmatch(r'snapshot:[0-9a-f]{32}',cursor) is None):
        raise ValueError('temporary_recovery_cursor')
    if not database.is_file():return {'provider_id':_PROVIDER,'items':[],'next_cursor':None}
    with closing(sqlite3.connect(database.resolve().as_uri()+'?mode=ro',uri=True,timeout=5)) as db:
        db.row_factory=sqlite3.Row
        if not all(StorageBudgetService._table_exists(db,name) for name in ('storage_budget_temporary_path','storage_budget_reservation')):
            return {'provider_id':_PROVIDER,'items':[],'next_cursor':None}
        rows=db.execute("SELECT p.resource_id,p.pid,p.state AS journal_state,r.tenant_id,r.account_id,r.state,r.size_bytes,r.temporary_bytes FROM storage_budget_temporary_path p JOIN storage_budget_reservation r ON r.resource_id=p.resource_id WHERE p.automatic=0 AND r.provider_id=? AND r.purpose='file-snapshot' AND r.state IN ('reserved','cleanup_pending') AND p.resource_id>? ORDER BY p.resource_id LIMIT ?",(_PROVIDER,cursor or '',limit+1)).fetchall()
    items=[dict(row) for row in rows[:limit]]
    return {'provider_id':_PROVIDER,'items':items,
        'next_cursor':items[-1]['resource_id'] if len(rows)>limit else None}


def external_snapshot_journal(*,limit=100,cursor=None):
    with _root_binding() as binding:
        return _external_snapshot_journal_bound(binding,limit=limit,cursor=cursor)


def bind_external_snapshot_recovery(verify_external):
    """Root binds durable guest-cleanup proof; no callback or handle in RPC.

    The opaque handle fixes the budget database/provider, returns bounded
    metadata only, and uses the original verified-deletion CAS to recover.
    """
    if active_plugin.get() is not None or not callable(verify_external):
        raise PermissionError('platform_snapshot_consumer_required')
    from .hosting import get_host
    reference=get_host().services.get('storage_budget')
    with _root_binding(reference=reference) as binding:
        database,_,_=binding
        identity=database.stat()
    @contextmanager
    def check():
        with _root_binding(reference=reference) as binding:
            current,_,_=binding;info=current.stat()
            if (current!=database or (info.st_dev,info.st_ino)!=(identity.st_dev,identity.st_ino)):
                raise PermissionError('snapshot_recovery_root_changed')
            yield binding
    class Recovery:
        def __reduce__(self):raise TypeError('snapshot_recovery_is_opaque')
        def list(self, *, limit=100, cursor=None):
            with check() as binding:return _external_snapshot_journal_bound(binding,limit=limit,cursor=cursor)
        def recover(self, resource_id):
            if not isinstance(resource_id,str) or re.fullmatch(r'snapshot:[0-9a-f]{32}',resource_id) is None:
                raise ValueError('temporary_recovery_resource')
            def verified():
                try:return verify_external(resource_id) is True
                except Exception:return False
            with check() as binding:return _recover_snapshot_budget_bound(resource_id,verified,binding)
    return Recovery()
