"""平台受限备份事务：按插件有限计划执行原存储同事务快照/校验/恢复，插件不持有 DB/Connection/SQL。"""
from __future__ import annotations

from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import sqlite3

from dsh_plugin_runtime.backup_sqlite import ScopedSQLiteProvider, revision, restore_safety, ident
from dsh_plugin_runtime.backup_files import capture_files, validate_files
from dsh_plugin_runtime.backup_records import build_specs, plan_digest, HandleRegistry, ScopeBinding , RecordBackupCapability




# 平台审定 scope 绑定（Ben 批准的报销有限计划摘要）
_APPROVED_SCOPES = {
    "reimburse": ScopeBinding(
        scope_id="reimburse-business", consumer="reimburse",
        db_path="", file_root="", digest="7a4ce433c60ca79e",
        name="异地就医办理历史与原件",
    ),
}


def check_scope(plugin_id, plan) -> ScopeBinding:
    binding = _APPROVED_SCOPES.get(plugin_id)
    if binding is None:
        raise ValueError("scope_not_registered")
    if binding.consumer != plugin_id:
        raise ValueError("scope_consumer_mismatch")
    if binding.digest != plan_digest(plan):
        raise ValueError("plan_digest_mismatch")
    return binding


def bind_scope_storage(plugin_id, db_path, file_root):
    """平台固定装配时填充原存储绑定；参数只来自平台装配，不由插件请求。"""
    binding = _APPROVED_SCOPES.get(plugin_id)
    if binding is None:
        raise ValueError("scope_not_registered")
    from dataclasses import replace
    return replace(binding, db_path=str(db_path), file_root=str(file_root))


class RecordBackupServices(dict):
    """Owned finite providers; the borrowed database and original files survive."""
    def close(self):
        for value in tuple(self.values()):value.close()
        self.clear()
    def provider_activity(self):return sum(value.provider_activity() for value in tuple(self.values()))


def create(options):
    """Bind only approved finite plugin data, without importing its business code."""
    db_path = options.get("db_path")
    if not db_path:
        return {"record_backup": RecordBackupServices()}
    from ..backup_services import _discover_backup_providers
    providers, _missing = _discover_backup_providers(options.get("approved_manifests"))
    values = RecordBackupServices()
    file_root = Path(db_path).parent / "files"
    for plugin_id, factory in providers:
        plan = factory(None)
        check_scope(plugin_id, plan)
        binding = bind_scope_storage(plugin_id, db_path, file_root)
        values[plugin_id] = RecordBackupService(plugin_id, db_path, file_root, plan,
            name=binding.name, scope_id=binding.scope_id)
    return {"record_backup": values}


def file_hash(path, budget=None, total=0):
    before = path.stat()
    sha = hashlib.sha256()
    with path.open("rb") as f:
        while raw := f.read(4 * 1024 * 1024):
            total += len(raw)
            if budget:
                budget.check(total)
            sha.update(raw)
    after = path.stat()
    if (before.st_ino, before.st_size, before.st_mtime_ns) != (after.st_ino, after.st_size, after.st_mtime_ns):
        raise ValueError("original_changed")
    return sha.hexdigest(), before.st_size, total


class RecordBackupService(RecordBackupCapability):
    """平台执行有限计划的备份事务；plan 为结构化 FinitePlan，不接 SQL/路径/Connection。"""

    def __init__(self, target_id, db_path, file_root, plan, name="业务记录与原件", scope_id=None):
        self.target_id = target_id
        self.file_root = Path(file_root).resolve()
        self.plan = plan
        self.scope_id = scope_id or target_id
        self.digest = plan_digest(plan)
        self.handle_registry = HandleRegistry()
        self.records = ScopedSQLiteProvider(target_id, db_path, lambda p: build_specs(self.plan, p),
            scope="record-backup", name=name, supports_restore=False,
            data_scopes=("account", "tenant"))

    def _actor(self, p):
        return f"{p.tenant_id}/{p.account_id}"

    def create_handle(self, p, purpose, staging_path, ttl=300):
        import uuid
        handle_id = str(uuid.uuid4())
        return self.handle_registry.create(handle_id, self._actor(p), self.target_id,
                                           purpose, self.digest, self.scope_id, str(staging_path), ttl)

    def _resolve(self, handle_id, p, purpose):
        return self.handle_registry.resolve(handle_id, self._actor(p), self.target_id,
                                           purpose, self.scope_id, self.digest)["staging_path"]

    def snapshot_handle(self, p, handle_id):
        with self.handle_registry.use(handle_id,self._actor(p),self.target_id,"snapshot",self.scope_id,self.digest) as handle:
            return self.snapshot(p,handle["staging_path"])

    def validate_handle(self, p, handle_id):
        with self.handle_registry.use(handle_id,self._actor(p),self.target_id,"restore",self.scope_id,self.digest) as handle:
            return self.validate_restore(p,handle["staging_path"],
                {"provider_version":self.records.provider_version,"scope":self.records.scope})

    def restore_handle(self, p, handle_id, expected_revision, budget=None):
        with self.handle_registry.use(handle_id,self._actor(p),self.target_id,"restore",self.scope_id,self.digest) as handle:
            return self.restore(p,handle["staging_path"],expected_revision,budget=budget)

    def _path(self, fid, name):
        if not fid or not name or any(Path(v).name != v or v in (".", "..") for v in (fid, name)):
            raise ValueError("original_outside_scope")
        path = self.file_root / (fid + "_" + name)
        if path.is_symlink() or not path.resolve().is_relative_to(self.file_root):
            raise ValueError("original_outside_scope")
        return path

    def describe(self, p):
        info = self.records.describe(p)
        return {**info, "supports_restore": True,
                "limitation": "历史引用缺件或归属不明时拒绝完整备份；正式恢复不覆盖已有文件或目录，冲突明确拒绝"}

    def _references(self, c, p):
        c.row_factory = sqlite3.Row
        specs = build_specs(self.plan, p)

        def rows(table):
            where, args = specs[table]
            return [dict(r) for r in c.execute("SELECT * FROM " + ident(table) + " WHERE " + where, args)]

        files = {r["id"]: r for r in rows(self.plan.file_table)}
        folders = {r["id"]: r for r in rows(self.plan.folder_table)}
        runs = rows(self.plan.subject_table)
        for run in runs:
            ids = []
            for a in self.plan.attachments:
                if a.table != self.plan.subject_table:
                    continue
                if a.kind == "csv":
                    ids += [v.strip() for v in str(run.get(a.column)).split(",") if v.strip()]
                else:
                    if run.get(a.column):
                        ids.append(run[a.column])
            for fid in ids:
                f = files.get(fid)
                if not f:
                    raise ValueError("original_metadata_missing")
                if f[self.plan.tenant_column] != run[self.plan.tenant_column] or (
                        f["owner_account_id"] != run[self.plan.account_column] and not f["shared"]):
                    raise ValueError("original_reference_forbidden")
        for f in files.values():
            if f[self.plan.tenant_column] != p.tenant_id or (not f["owner_account_id"] and not f["shared"]):
                raise ValueError("original_owner_unknown")
            if getattr(p, "data_scope", "account") == "account" and f["owner_account_id"] != p.account_id and not f["shared"]:
                raise ValueError("original_reference_forbidden")
            folder_id = f.get("folder_id")
            seen = set()
            while folder_id:
                folder = folders.get(folder_id)
                if folder_id in seen or not folder:
                    raise ValueError("original_folder_invalid")
                if folder[self.plan.tenant_column] != p.tenant_id or (
                        folder["owner_account_id"] != f["owner_account_id"] and not folder["shared"]):
                    raise ValueError("original_reference_forbidden")
                seen.add(folder_id)
                folder_id = folder.get("parent_id")
        for lifecycle in rows(self.plan.lifecycle_table):
            parent_id = lifecycle.get("parent_id")
            if parent_id and parent_id not in files:
                raise ValueError("original_metadata_missing")
            if parent_id and files[parent_id]["owner_account_id"] != files[lifecycle["file_id"]]["owner_account_id"]:
                raise ValueError("original_reference_forbidden")
        return [{"id": fid, "kind": "business_file", "path": str(self._path(fid, f["name"])),
                 "sha256": f.get("content_hash") or None} for fid, f in sorted(files.items())]

    def _revision(self, c, p, *, allow_missing=False):
        stamp = revision(c, build_specs(self.plan, p))
        facts = []
        for ref in self._references(c, p):
            path = Path(ref["path"])
            if not path.is_file():
                if not allow_missing:
                    raise ValueError("original_missing")
                facts.append((ref["id"], None, None))
                continue
            sha, size, _ = file_hash(path)
            if ref["sha256"] and sha != ref["sha256"]:
                raise ValueError("original_changed")
            facts.append((ref["id"], sha, size))
        return hashlib.sha256((stamp + json.dumps(facts)).encode()).hexdigest()

    def current_revision(self, p):
        with closing(self.records.connect()) as c:
            c.execute("BEGIN")
            return self._revision(c, p)

    def restore_revision(self, p):
        with closing(self.records.connect()) as c:
            c.execute("BEGIN")
            return self._revision(c, p, allow_missing=True)

    def snapshot(self, p, destination):
        return self.snapshot_with_limits(p, destination, None)

    def snapshot_with_limits(self, p, destination, budget):
        return self._snapshot(p, destination, budget, allow_missing=False)

    def protection_snapshot_with_limits(self, p, destination, budget):
        return self._snapshot(p, destination, budget, allow_missing=True)

    def _snapshot(self, p, destination, budget, *, allow_missing):
        destination = Path(destination)
        result = self.records.snapshot(p, destination, budget=budget)
        with closing(sqlite3.connect(destination / "database.sqlite")) as c:
            references = self._references(c, p)
        missing = [r["id"] for r in references if not Path(r["path"]).is_file()]
        if missing and not allow_missing:
            raise ValueError("original_missing")
        result["files"] += capture_files([r for r in references if r["id"] not in missing], [self.file_root], destination, budget)
        refs = {r["id"]: r for r in json.loads((destination / "file-references.json").read_text())}
        facts = [(r["id"], refs[r["id"]]["sha256"], refs[r["id"]]["size"]) if r["id"] in refs else (r["id"], None, None) for r in references]
        result["revision"] = hashlib.sha256((result["revision"] + json.dumps(facts)).encode()).hexdigest()
        result.update(business_complete=not missing, missing_originals=missing)
        current = self.restore_revision(p) if allow_missing else self.current_revision(p)
        if current != result["revision"]:
            raise ValueError("snapshot_changed")
        return result

    def validate_restore(self, p, staged, manifest):
        result = self.records.validate_restore(p, staged, manifest)
        staged = Path(staged)
        refs = validate_files(staged)
        with closing(sqlite3.connect((staged / "database.sqlite").as_uri() + "?mode=ro", uri=True)) as saved:
            expected = self._references(saved, p)
            if [(r["id"], r["source_path"]) for r in refs] != [(r["id"], r["path"]) for r in expected]:
                raise ValueError("restore_file_reference_mismatch")
        return {**result, "switch_supported": True, "files": len(refs),
                "file_policy": "已存在文件/目录不覆盖，内容或身份冲突拒绝；仅补回缺件"}

    def restore(self, p, staged, expected_revision, budget=None):
        staged = Path(staged)
        self.validate_restore(p, staged, {"provider_version": self.records.provider_version, "scope": self.records.scope})
        refs = validate_files(staged)
        created = []
        with closing(self.records.connect()) as live, closing(sqlite3.connect((staged / "database.sqlite").as_uri() + "?mode=ro", uri=True)) as saved:
            saved.row_factory = sqlite3.Row
            try:
                live.execute("BEGIN IMMEDIATE")
                if self._revision(live, p, allow_missing=True) != expected_revision:
                    raise ValueError("revision_conflict")
                specs = build_specs(self.plan, p)
                restore_safety(live, specs)
                live.execute("PRAGMA defer_foreign_keys=ON")
                for table, key in [(self.plan.folder_table, "id"), (self.plan.file_table, "id"), (self.plan.lifecycle_table, "file_id")]:
                    for row in saved.execute("SELECT * FROM " + ident(table)):
                        current = live.execute("SELECT * FROM " + ident(table) + " WHERE " + ident(key) + "=?", (row[key],)).fetchone()
                        if current is not None:
                            columns = [c[1] for c in live.execute("PRAGMA table_info(" + ident(table) + ")")]
                            old = dict(zip(columns, current))
                            immutable = ("tenant", "owner_account_id", "name") if table != self.plan.lifecycle_table else ("artifact_id", "parent_id", "version")
                            if any(old[k] != row[k] for k in immutable):
                                raise ValueError("restore_file_identity_conflict")
                        else:
                            live.execute("INSERT INTO " + ident(table) + " VALUES(" + ",".join("?" for _ in row) + ")", tuple(row))
                for ref in refs:
                    f = saved.execute("SELECT name FROM " + ident(self.plan.file_table) + " WHERE id=?", (ref["id"],)).fetchone()
                    path = self._path(ref["id"], f["name"])
                    if path.exists():
                        if file_hash(path, budget=budget)[:2] != (ref["sha256"], ref["size"]):
                            raise ValueError("restore_original_conflict")
                    else:
                        path.parent.mkdir(parents=True, exist_ok=True)
                        with path.open("xb") as out, (staged / ref["file"]).open("rb") as source:
                            created.append(path)
                            while raw := source.read(4 * 1024 * 1024):
                                if budget:
                                    budget.check(len(raw))
                                out.write(raw)
                            out.flush()
                            os.fsync(out.fileno())
                        if file_hash(path, budget=budget)[:2] != (ref["sha256"], ref["size"]):
                            raise ValueError("restore_original_conflict")
                # 冻结删除集合：子集合先删（主记录尚在），再删主记录；插入父→子，同一事务。
                subj_where, subj_args = specs[self.plan.subject_table]
                for link in self.plan.linked:
                    sub = f"SELECT {ident(link.subject_column)} FROM {ident(self.plan.subject_table)} WHERE " + subj_where
                    live.execute(
                        f"DELETE FROM {ident(link.table)} WHERE {ident(link.parent_column)} IN (" + sub + ")",
                        subj_args)
                live.execute(f"DELETE FROM {ident(self.plan.subject_table)} WHERE " + subj_where, subj_args)
                for row in saved.execute("SELECT * FROM " + ident(self.plan.subject_table)):
                    live.execute("INSERT INTO " + ident(self.plan.subject_table) + " VALUES(" + ",".join("?" for _ in row) + ")", tuple(row))
                for link in self.plan.linked:
                    for row in saved.execute("SELECT * FROM " + ident(link.table)):
                        live.execute("INSERT INTO " + ident(link.table) + " VALUES(" + ",".join("?" for _ in row) + ")", tuple(row))
                if live.execute("PRAGMA foreign_key_check").fetchone():
                    raise ValueError("restore_foreign_key_violation")
                restored_revision = self._revision(live, p)
                if budget:
                    budget.check()
                live.commit()
            except BaseException:
                live.rollback()
                for path in created:
                    path.unlink()
                raise
        return {"ok": True, "scope": self.records.scope, "revision": restored_revision}


class BackupPolicyAdmissions:
    """Durable owner approval; due/queue/backup business remain in the plugin."""
    def __init__(self,background):
        from contextvars import ContextVar
        import threading
        self.background=background;self.active=ContextVar('backup_policy_execution',default=None);self.origin=ContextVar('backup_provider_origin',default=None)
        self.ordinary_scope=ContextVar('backup_ordinary_scope',default=None)
        self.jobs={};self.lock=threading.RLock();self.cursor=0;self.manual={}
        self._closing=False;self._activity_lock=threading.Lock();self._in_flight=0;self._observer=None

    def _publish_activity(self):
        # Caller serializes table mutations; status never waits for physical IO.
        with self._activity_lock:self._in_flight=len(self.jobs)+len(self.manual)

    def provider_activity(self):
        with self._activity_lock:return {'in_flight':self._in_flight}

    def observe_provider_idle(self,callback):
        with self._activity_lock:self._observer=callback

    def _notify_idle(self):
        with self._activity_lock:callback=self._observer
        if callable(callback):callback()

    def _retain(self,item):
        from dsh_plugin_runtime.public_services import current_service_binding
        binding=current_service_binding()
        if binding is None:return  # Explicit legacy raw-host compatibility only.
        if binding._binding[0] not in ('background_tasks','backup_registry') or binding._binding[1][0]!='platform-background-backup':
            raise PermissionError('resource_binding_mismatch')
        item['_binding']=binding
        item['_resource']=binding.retain(lambda resource:item['cancel'].set())

    def _check_retained(self,item):
        from dsh_plugin_runtime.public_services import current_service_binding
        binding=item.get('_binding');resource=item.get('_resource')
        if resource is not None:
            # Nested backup callbacks use a different finite key/consumer. Never
            # weaken same_binding: check the resource inside its issuing lease.
            with binding._executor._service_lease(binding._binding):resource.check(current_service_binding())

    def _drop(self,table,key,item):
        with self.lock:
            if table.get(key) is not item:return
            resource=item.get('_resource')
            if resource is not None:resource.release()
            del table[key];self._publish_activity()
        self._notify_idle()

    @staticmethod
    def _terminal_complete(state,*,retry=False):
        done=state.get('_backup_done')
        if not callable(getattr(done,'is_set',None)) or not done.is_set():return False
        if retry and callable(cleanup:=state.get('_backup_cleanup_retry')):cleanup()
        terminal=state.get('_backup_terminal')
        return (type(terminal) is dict and terminal.get('cleanup_pending') is False
            and terminal.get('commit_unknown') is False)

    def _settle_manual(self,key,item,*,retry=False):
        state=item['_state']
        try:
            if not self._terminal_complete(state,retry=retry):return
            self._drop(self.manual,key,item)
            if state.get('_backup_manual')==key:state.pop('_backup_manual',None)
        except BaseException as error:item['_cleanup_error']=type(error).__name__

    def _watch_manual(self,key,item):
        done=item['_state'].get('_backup_done')
        if callable(getattr(done,'wait',None)):
            done.wait();self._settle_manual(key,item)

    def _settle_job(self,key,item,*,retry=False):
        thread=item.get('thread')
        if thread is not None and thread.is_alive():return
        if not item.get('_physical_finished'):return
        try:
            state=item.get('_request_state')
            if state is not None:
                if not self._terminal_complete(state,retry=retry):return
            elif item.get('_host_started') and not item.get('_host_returned'):
                # An exception from the host may be failed physical cleanup,
                # not a safe business rejection. Missing receipt stays pending.
                return
            if item.get('_cleanup_error') or item.get('_commit_unknown'):return
            self._drop(self.jobs,key,item)
        except BaseException as error:item['_release_error']=type(error).__name__

    def _watch_job(self,key,item):
        item['thread'].join();self._settle_job(key,item)

    def close(self):
        with self.lock:
            self._closing=True;jobs=tuple(self.jobs.items());manual=tuple(self.manual.items())
            for _,item in (*jobs,*manual):item['cancel'].set()
        # No join/IO/executor operation under the activity snapshot lock.
        for key,item in jobs:self._settle_job(key,item,retry=True)
        for key,item in manual:self._settle_manual(key,item,retry=True)
        if self.provider_activity()['in_flight']:raise RuntimeError('backup_admission_cleanup_pending')

    def provider_request(self,p,policy_id,idempotency_key,reason,*,source_plugin):
        if self._closing:raise RuntimeError('backup_admission_closed')
        self.actor(p)
        token=self.origin.set({'source_plugin':source_plugin,'policy_id':policy_id,'idempotency_key':idempotency_key})
        try:
            result=self.background._host().call('backup','invoke',{'action':'request','policy_id':policy_id,'idempotency_key':idempotency_key,'reason':reason},p)
            if not result.get('ok'):raise ValueError(result.get('error') or 'backup_request_failed')
            return result['result']
        finally:self.origin.reset(token)

    def provider_status(self,p,job_id):
        self.actor(p)
        result=self.background._host().call('backup','invoke',{'action':'job','job_id':job_id},p)
        if not result.get('ok'):raise ValueError(result.get('error') or 'backup_request_failed')
        return result['result']

    def actor(self,p):
        from dsh_plugin_runtime.host import Principal,require_principal
        require_principal(p,{'platform:admin'});ctx=self.background._account(p)
        return require_principal(Principal(ctx['tenant_id'],ctx['account_id'],frozenset(ctx['permissions'])),{'platform:admin'})

    def snapshot(self,p,projection):
        from dsh_plugin_runtime.backup import  backup_subject
        actor=self.actor(p);host=self.background._host();view=host.describe_call('backup','invoke',actor,include_execution=True)
        if view.get('runtime',{}).get('status')!='ACTIVE' or view.get('permission',{}).get('status')!='allowed':raise PermissionError('background_unavailable')
        artifact=(view.get('execution') or {}).get('loaded_artifact_digest')
        if not isinstance(artifact,str) or len(artifact)!=64:raise ValueError('background_artifact_unavailable')
        fields={'policy_id','policy_revision','policy_scope_digest','destination_id','destination_revision','destination_digest','data_scope','provider_ids','limits','enabled'}
        if not isinstance(projection,dict) or set(projection)!=fields:raise ValueError('invalid_background_request')
        for field in ('policy_id','destination_id'):
            value=projection[field]
            if not isinstance(value,str) or not value or len(value)>200 or any(ord(c)<32 for c in value):raise ValueError('invalid_background_request')
        for field in ('policy_scope_digest','destination_digest'):
            value=projection[field]
            if not isinstance(value,str) or len(value)!=64 or any(c not in '0123456789abcdef' for c in value):raise ValueError('invalid_background_request')
        if any(type(projection[k]) is not int or projection[k]<1 for k in ('policy_revision','destination_revision')) or type(projection['enabled']) is not bool:raise ValueError('invalid_background_request')
        limits=projection['limits']
        if not isinstance(limits,dict) or set(limits)!={'seconds','max_bytes'} or type(limits['seconds']) is not int or not 1<=limits['seconds']<=3600 or type(limits['max_bytes']) is not int or not 1<=limits['max_bytes']<=100*1024**3:raise ValueError('invalid_background_limits')
        targets=projection['provider_ids']
        if not isinstance(targets,list) or not targets or any(not isinstance(t,str) or not t or len(t)>200 for t in targets) or len(targets)!=len(set(targets)):raise ValueError('invalid_background_request')
        subject=backup_subject(actor,projection['data_scope']);registry=host.services.get('backup_registry');digests={}
        from dsh_plugin_runtime.backup import backup_service_scope
        with backup_service_scope(registry,'backup_registry') as registry:
            return self._snapshot_providers(actor,artifact,projection,subject,host,registry,targets)

    def _snapshot_providers(self,actor,artifact,projection,subject,host,registry,targets):
        digests={}
        for target in targets:
            access=host.services.get('plugin_access');provider=registry.providers.get(target)
            if target!='core' and (access is None or not access.check(target,actor)):raise PermissionError('backup_target_disabled')
            if provider is None or not provider.describe(subject).get('ready'):raise ValueError('provider_not_ready')
            digest=getattr(provider,'digest',None)
            if not isinstance(digest,str) or not digest or len(digest)>128:raise ValueError('backup_plan_unavailable')
            factory=registry.factories.get(target)
            if factory:
                from types import SimpleNamespace
                current=factory(SimpleNamespace(plugin_id=target))
                try:
                    if (current.digest,current.scope_id)!=(provider.digest,provider.scope_id):raise PermissionError('backup_plan_changed')
                finally:
                    if current is not provider and callable(getattr(current,'close',None)):current.close()
            digests[target]=digest
        return actor,artifact,dict(projection,approved_plan_digests=digests)

    def row(self,p,policy_id):
        return next((r for r in self.background.repo.backup_bindings(p.tenant_id,p.account_id) if r['policy_id']==policy_id),None)

    @staticmethod
    def view(row):
        return {'state':'confirmation_required','revision':0} if row is None else {k:row[k] for k in ('task_id','projection','state','revision','epoch')}

    def invocation_scope(self,principal,*,cancel_event=None):
        from contextlib import contextmanager
        from dsh_plugin_runtime.execution_scope import execution_scope,current_execution_deadline
        import time
        @contextmanager
        def scope():
            self.actor(principal)
            run=self.active.get();previous=self.ordinary_scope.get()
            if run is not None:
                self.check_current(principal);deadline=run['deadline']
            elif previous is not None:
                if previous[:2]!=(principal.tenant_id,principal.account_id):raise PermissionError('background_scope_mismatch')
                deadline=previous[2]
            else:deadline=min(current_execution_deadline(),time.monotonic()+600)
            token=self.ordinary_scope.set((principal.tenant_id,principal.account_id,deadline))
            try:
                with execution_scope(deadline=deadline,cancel_event=cancel_event):yield
            finally:self.ordinary_scope.reset(token)
        return scope()

    def request(self,payload,p,original,cancel,deadline,*,request_state=None):
        self.background._check(cancel,deadline);p=self.actor(p);action=payload.get('action')
        if self._closing and action not in ('backup_status','backup_origin','backup_revoke','backup_invalidate'):
            raise RuntimeError('backup_admission_closed')
        if request_state is not None:
            key=request_state.get('_backup_manual')
            if key is not None:
                with self.lock:item=self.manual.get(key)
                if item is None:raise RuntimeError('resource_lease_expired')
                self._check_retained(item)
        if action=='backup_origin':
            origin=self.origin.get()
            if origin is None:return {'source_plugin':None}
            if not isinstance(original,dict) or original.get('action')!='request' or any(original.get(k)!=origin[k] for k in ('policy_id','idempotency_key')):raise PermissionError('backup_unbound_source')
            return {'source_plugin':origin['source_plugin']}
        if action=='backup_status':return self.view(self.row(p,payload.get('policy_id')))
        if action=='backup_run_begin':
            run=self.active.get()
            if run is None:
                import time,math,uuid
                if not isinstance(original,dict) or original.get('action')!='request' or request_state is None or cancel is None or not math.isfinite(deadline) or deadline<=time.monotonic():raise PermissionError('background_run_required')
                job_id=payload.get('job_id')
                if not isinstance(job_id,str) or not job_id or len(job_id)>200:raise ValueError('invalid_background_request')
                key=uuid.uuid4().hex
                item={'tenant':p.tenant_id,'owner':p.account_id,'job_id':job_id,'cancel':request_state['_backup_cancel'],
                    'deadline':deadline,'_state':request_state,'_scope':self.ordinary_scope.get()}
                with self.lock:
                    if self._closing:raise RuntimeError('backup_admission_closed')
                    self._retain(item);self.manual[key]=item;self._publish_activity()
                    request_state['_backup_manual']=key
                    import threading
                    watcher=threading.Thread(target=self._watch_manual,args=(key,item),name='backup-manual-cleanup',daemon=True)
                    item['_watcher']=watcher;watcher.start()
                return {'record_id':job_id}
            self.check_current(p)
            job_id=payload.get('job_id')
            if not isinstance(job_id,str) or not job_id or len(job_id)>200:raise ValueError('invalid_background_request')
            if 'record' not in run:
                quota=self.background._quota(p.tenant_id)
                record=self.background._store().reserve_run(run['row']['task_id'],'',p.tenant_id,p.account_id,
                    {'backup_job_id':job_id,'background':{'grant_id':run['row']['grant_id'],'epoch':run['row']['epoch']}},False,
                    quota.get('count_limit'),quota.get('size_limit_bytes'),task_name='backup policy execution')
                if record is None:raise ValueError('background_busy')
                run['record']=record
                run['backup_job_id']=job_id
            return {'record_id':run['record'].id}
        if action=='backup_check':
            run=self.active.get()
            if run is None:raise PermissionError('background_run_required')
            self.check_current(p);row=run['row'];current=payload.get('projection')
            if not isinstance(current,dict) or payload.get('binding_ref')!=row['grant_id'] or {k:v for k,v in row['projection'].items() if k!='approved_plan_digests'}!=current:raise PermissionError('background_binding_changed')
            return {'state':'active'}
        if not isinstance(original,dict):raise PermissionError('backup_owner_confirmation_required')
        if action=='backup_prepare':
            if original!={'action':'admission_projection','policy_id':payload.get('projection',{}).get('policy_id')}:raise PermissionError('backup_owner_confirmation_required')
            actor,artifact,projection=self.snapshot(p,payload['projection'])
            return self.view(self.background.repo.backup_configure(actor.tenant_id,actor.account_id,projection,artifact,check=lambda:(self.background._check(cancel,deadline),self.actor(actor))))
        if action=='backup_confirm':
            projection=payload.get('projection');expected=payload.get('expected_revision')
            if original!={'action':'admission_confirm','projection':projection,'expected_revision':expected}:raise PermissionError('backup_owner_confirmation_required')
            if not isinstance(projection,dict):raise ValueError('invalid_background_request')
            row=self.row(p,projection.get('policy_id'))
            if row is None or row['projection']!=projection or row['revision']!=expected:raise ValueError('background_revision_conflict')
            actor,artifact,approved=self.snapshot(p,{k:v for k,v in projection.items() if k!='approved_plan_digests'})
            if artifact!=row['artifact_digest'] or approved!=projection or not projection['enabled']:raise ValueError('background_binding_changed')
            return self.view(self.background.repo.backup_state(row['task_id'],p.tenant_id,p.account_id,expected,'active',check=lambda:(self.background._check(cancel,deadline),self.actor(p))))
        if action in ('backup_revoke','backup_invalidate'):
            if action=='backup_revoke' and original.get('action')!='admission_revoke':raise PermissionError('backup_owner_confirmation_required')
            if action=='backup_invalidate' and original.get('action') not in ('policy_save','destination_save'):raise PermissionError('backup_owner_confirmation_required')
            result=[]
            for row in self.background.repo.backup_bindings(p.tenant_id,p.account_id):
                if (payload.get('policy_id') and row['policy_id']==payload['policy_id']) or (payload.get('destination_id') and row['projection']['destination_id']==payload['destination_id']):
                    expected=payload['expected_revision'] if action=='backup_revoke' else row['revision']
                    result.append(self.view(self.background.repo.backup_state(row['task_id'],p.tenant_id,p.account_id,expected,'revoked',check=lambda:self.actor(p))))
                    with self.lock:
                        job=self.jobs.get(row['task_id'])
                        if job:job['cancel'].set()
            return {'bindings':result}
        raise ValueError('invalid_background_request')

    def require_lifecycle(self,p,payload):
        run=self.active.get()
        if run is None:raise PermissionError('background_run_required')
        row=run['row']
        if payload.get('policy_id')!=row['policy_id'] or payload.get('binding_ref')!=row['grant_id'] or payload.get('policy_revision')!=row['projection']['policy_revision']:raise PermissionError('background_binding_changed')
        self.check_current(p)

    def finish_request(self,state):
        # The existing transport calls this before its first worker message and
        # again after publishing terminal facts, always with the same RAM state.
        run=self.active.get()
        if run is not None:
            with self.lock:
                previous=run.get('_request_state')
                if previous is not None and previous is not state:
                    raise RuntimeError('backup_admission_request_state_mismatch')
                run['_request_state']=state
        key=state.get('_backup_manual')
        if key is not None:
            with self.lock:item=self.manual.get(key)
            if item is not None:self._settle_manual(key,item)

    def interrupt(self,payload,p):
        from dsh_plugin_runtime.execution_scope import current_execution_cancel,current_execution_deadline
        action=payload.get('action')
        if action not in ('admission_revoke','cancel'):return None
        p=self.actor(p)
        if action=='admission_revoke':
            value=self.request({'action':'backup_revoke','policy_id':payload.get('policy_id'),'expected_revision':payload.get('expected_revision')},
                p,payload,current_execution_cancel(),current_execution_deadline())
            return {'ok':True,'result':value,'error':''}
        with self.lock:
            for ordinary in self.manual.values():
                if ordinary['tenant']==p.tenant_id and ordinary['owner']==p.account_id and ordinary['job_id']==payload.get('job_id'):
                    ordinary['cancel'].set()
            for job in self.jobs.values():
                if job['row']['tenant']==p.tenant_id and job['row']['owner']==p.account_id and job.get('backup_job_id')==payload.get('job_id'):
                    job['cancel'].set()
        return None

    def check_current(self,p,service=None,payload=None):
        import time
        run=self.active.get()
        if run is None:
            scope=self.ordinary_scope.get()
            with self.lock:manual=tuple(item for item in self.manual.values() if scope is not None and item.get('_scope') is scope)
            for item in manual:self._check_retained(item)
            return
        self._check_retained(run)
        row=run['row']
        if run['cancel'].is_set() or time.monotonic()>=run['deadline']:raise ValueError('background_revoked')
        actor,artifact,projection=self.snapshot(p,{k:v for k,v in row['projection'].items() if k!='approved_plan_digests'})
        current=self.background.repo.get(row['task_id'],actor.tenant_id,actor.account_id)
        if current is None or current['state']!='active' or current['epoch']!=row['epoch'] or current['grant_id']!=row['grant_id'] or artifact!=row['artifact_digest'] or projection!=row['projection']:raise ValueError('background_binding_changed')
        if service=='backup_registry':
            payload=payload or {};action=payload.get('action');target=payload.get('provider_id')
            if target is not None and target not in projection['provider_ids']:raise PermissionError('background_scope_mismatch')
            # A scheduled backup approval never authorizes restoring business data.
            if action in ('open_restore','restore','validate'):raise PermissionError('background_scope_mismatch')
            if target is not None and payload.get('data_scope','account')!=projection['data_scope']:raise PermissionError('background_scope_mismatch')
            if action=='open_snapshot':
                if payload.get('max_bytes',100*1024**3)>projection['limits']['max_bytes'] or payload.get('timeout_seconds',3600)>projection['limits']['seconds']:raise ValueError('invalid_background_limits')
        return projection


    def wake(self):
        import threading,time
        from dsh_plugin_runtime.host import Principal
        outcomes=[]
        if self._closing:raise RuntimeError('backup_admission_closed')
        rows=[r for r in self.background.repo.backup_bindings() if r['state']=='active']
        with self.lock:
            if self.jobs:return outcomes
            if rows:
                offset=self.cursor%len(rows);rows=rows[offset:]+rows[:offset]
        for row in rows:
            if row['state']!='active':continue
            try:
                with self.lock:
                    if self._closing:raise RuntimeError('backup_admission_closed')
                    if self.jobs:break
                    resolver=self.background.account_resolver
                    if resolver is None:
                        from ..auth import account_context
                        resolver=account_context
                    ctx=resolver(row['owner'])
                    if not isinstance(ctx,dict) or ctx.get('tenant_id')!=row['tenant']:raise PermissionError('background_identity_revoked')
                    actor=Principal(row['tenant'],row['owner'],frozenset(ctx.get('permissions') or ()))
                    self.snapshot(actor,{k:v for k,v in row['projection'].items() if k!='approved_plan_digests'})
                    job={'row':row,'cancel':threading.Event(),'deadline':time.monotonic()+row['projection']['limits']['seconds']}
                    self._retain(job);self.jobs[row['task_id']]=job;self._publish_activity()
                    thread=threading.Thread(target=self.execute,args=(job,actor),name='background-execution',daemon=True)
                    job['thread']=thread
                try:thread.start()
                except BaseException:
                    job['_physical_finished']=True;self._drop(self.jobs,row['task_id'],job);raise
                watcher=threading.Thread(target=self._watch_job,args=(row['task_id'],job),name='backup-policy-cleanup',daemon=True)
                job['_watcher']=watcher;watcher.start()
                outcomes.append({'task_id':row['task_id'],'state':'started'})
                with self.lock:self.cursor+=1
                break
            except (ValueError,PermissionError):
                self.background.repo.backup_state(row['task_id'],row['tenant'],row['owner'],row['revision'],'blocked')
                outcomes.append({'task_id':row['task_id'],'state':'blocked'})
        return outcomes

    def execute(self,job,actor):
        from dsh_plugin_runtime.execution_scope import execution_scope
        from contextlib import nullcontext
        row=job['row'];token=self.active.set(job);binding=job.get('_binding')
        lease=binding._executor._service_lease(binding._binding) if binding is not None else nullcontext()
        try:
            with lease,execution_scope(deadline=job['deadline'],cancel_event=job['cancel']):
                self.check_current(actor)
                host=self.background._host()
                job['_host_started']=True
                job['result']=host.call('backup','invoke',{'action':'tick_one','policy_id':row['policy_id'],
                    'policy_revision':row['projection']['policy_revision'],'binding_ref':row['grant_id']},actor,cancel_event=job['cancel'])
                job['_host_returned']=True
                result=job['result']
                job['_commit_unknown']=(isinstance(result,dict) and (result.get('execution_complete') is False or
                    isinstance(result.get('result'),dict) and result['result'].get('state') in ('unknown','cleanup_pending')))
                if not isinstance(result,dict) or result.get('ok') is not True:raise ValueError('background_execution_failed')
        except Exception as exc:
            job['error']=type(exc).__name__
            try:self.background.repo.backup_state(row['task_id'],actor.tenant_id,actor.account_id,row['revision'],'blocked')
            except ValueError:pass
        finally:
            try:
                if 'record' in job:
                    result=job.get('result',{}).get('result') or {}
                    status='unknown' if job['cancel'].is_set() else 'failed' if 'error' in job or result.get('state') in ('failed','partial','cancelled') else 'success'
                    self.background._store().finish_run(job['record'].id,{'result':job.get('result'),'error':job.get('error'),'epoch':row['epoch']},status,'backup')
            except BaseException as error:
                job['_cleanup_error']=type(error).__name__;raise
            finally:
                self.active.reset(token);job['_physical_finished']=True
