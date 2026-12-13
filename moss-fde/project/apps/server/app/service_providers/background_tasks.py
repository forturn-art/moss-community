"""Trusted public background management over the existing platform task store.

The worker never supplies identity, permissions, grant fields or database paths.
Configuration and revocation persist through checked CAS transactions.
"""
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import threading
import time
import uuid
from types import SimpleNamespace
from datetime import datetime, timezone
from fastapi import HTTPException
from dsh_plugin_runtime.host import Principal, require_principal
from dsh_plugin_runtime.background_tasks import BackgroundRun, background_scope, AuthorityReadBusy, continuation_contract, external_occurrence_facts
from ..background_task_store import BackgroundTaskStore

# Exported only by the single platform-background-backup family factory.
MANAGEMENT=frozenset({'platform:admin','publish'})
PERMISSIONS=frozenset({'resource:query','task:run'})


class BackgroundTasks:
    def __init__(self,db_path,*,account_resolver=None,host_loader=None,resource_resolver=None,
                 task_store=None,quota_resolver=None,rules=None,owned_stores=(),require_binding=True,
                 binding_owner='platform-background-backup'):
        self.db_path=Path(db_path) if db_path else None
        self.repo=BackgroundTaskStore(self.db_path) if self.db_path else None
        self.account_resolver=account_resolver;self.host_loader=host_loader
        self.resource_resolver=resource_resolver;self.task_store=task_store;self.quota_resolver=quota_resolver
        self._jobs={};self._lock=threading.RLock();self._external_receipts={}
        self.rules=rules;self._require_binding=require_binding;self._closed=False;self._owned_stores=list(owned_stores);self._observer=None
        self._binding_owner=binding_owner

    def _ensure_open(self):
        if self._closed:raise ValueError('background_closed')

    def observe_provider_idle(self,callback):
        self._observer=callback
        admissions=getattr(self,'_backup_admissions',None)
        if admissions is not None and callable(getattr(admissions,'observe_provider_idle',None)):
            admissions.observe_provider_idle(callback)

    def provider_activity(self):
        # Never acquire an IO lock while executor.activity holds its condition.
        admissions=getattr(self,'_backup_admissions',None)
        count=len(self._jobs)
        if admissions is not None:count+=admissions.provider_activity()['in_flight']
        return count

    def _notify_idle(self):
        callback=self._observer
        if callback is not None:callback()

    def _retain_job(self,key,job):
        from dsh_plugin_runtime.public_services import current_service_binding
        binding=current_service_binding()
        job.binding=binding;job.resource=None;job.ready=threading.Event();job.complete=False;job.resource_released=False;job.unknown=False;job.release_lock=threading.Lock()
        if binding is None and self._require_binding:raise ValueError('background_binding_required')
        if binding is not None:
            def cancel(resource):
                job.run.leases.cancel.set()
                try:job.run.leases.revoke(timeout=0,terminate=lambda:self._exit_proof(job))
                except Exception:pass
                self._monitor_job(key,job)
            if getattr(job,'contract',{}).get('stepwise'):
                job.resource=binding.retain_background(cancel,deadline=job.deadline,
                    cancel_event=job.run.leases.cancel)
            else:job.resource=binding.retain(cancel)

    def _release_job(self,key,job):
        # No activity reader takes this finite release lock. A failing release
        # leaves both original table membership and retry capability intact.
        with job.release_lock:
            if job.resource_released:return
            resource=getattr(job,'resource',None)
            if resource is not None:resource.release()
            with self._lock:
                job.resource_released=True
                if self._jobs.get(key) is job:self._jobs.pop(key,None)
        self._notify_idle()

    def _monitor_job(self,key,job):
        if getattr(job,'external',False):return self._external_watch(key,job)
        job.ready.wait()
        thread=getattr(job,'thread',None)
        if thread is not None and thread.ident is not None:thread.join()
        watcher=getattr(job,'watcher',None)
        if watcher is not None and watcher.ident is not None:watcher.join()
        while self._jobs.get(key) is job:
            row=getattr(job,'row',None)
            if not job.complete and job.run.leases.cancel.is_set():
                try:job.run.leases.revoke(timeout=0,terminate=lambda:self._exit_proof(job))
                except Exception:pass
            if not job.complete:
                try:
                    if row is not None:self._reap(row,job.principal,job)
                    else:self._reap_continuation(key,job)
                except Exception:pass
            if job.complete:
                try:self._release_job(key,job)
                except Exception:job.release_error=True
                else:return
            time.sleep(.05)

    def close(self):
        self._closed=True
        admissions=getattr(self,'_backup_admissions',None)
        pending=False
        if admissions is not None:
            try:admissions.close()
            except RuntimeError:pending=True
        jobs=list(self._jobs.values())
        for job in jobs:job.run.leases.cancel.set()
        end=time.monotonic()+.25
        for job in jobs:
            thread=getattr(job,'thread',None)
            if thread is not None and thread is not threading.current_thread():thread.join(max(0,end-time.monotonic()))
            watcher=getattr(job,'watcher',None)
            if watcher is not None and watcher is not threading.current_thread():watcher.join(max(0,end-time.monotonic()))
            if getattr(job,'complete',False) and (watcher is None or not watcher.is_alive()):
                key=next((key for key,value in self._jobs.items() if value is job),None)
                self._release_job(key,job)
        if pending or self._jobs:raise RuntimeError('background_cleanup_pending')
        while self._owned_stores:
            value=self._owned_stores[-1]
            closer=getattr(value,'close',None)
            if callable(closer):closer()
            elif hasattr(value,'_conn'):value._conn.close()
            self._owned_stores.pop()
        self._notify_idle()

    def backup_admissions(self):
        with self._lock:
            if not hasattr(self,'_backup_admissions'):
                from .backup import BackupPolicyAdmissions
                self._backup_admissions=BackupPolicyAdmissions(self,binding_owner=self._binding_owner)
                if self._observer is not None:self._backup_admissions.observe_provider_idle(self._observer)
            return self._backup_admissions

    def invocation_scope(self,plugin_id,operation,principal,*,cancel_event=None):
        from contextlib import nullcontext
        if plugin_id!='backup' or operation!='invoke':return nullcontext()
        return self.backup_admissions().invocation_scope(principal,cancel_event=cancel_event)

    def bind_backup_executor(self,registry):
        if registry is not None:
            admissions=self.backup_admissions()
            registry.bind_executor(admissions.provider_request,admissions.provider_status)

    def wake_admitted_policies(self):
        return self.backup_admissions().wake()

    def require_backup_lifecycle(self,principal,payload):
        return self.backup_admissions().require_lifecycle(principal,payload)

    def finish_backup_request(self,state):
        self.backup_admissions().finish_request(state)

    def check_backup_admission(self,principal,service=None,payload=None):
        return self.backup_admissions().check_current(principal,service,payload)

    @staticmethod
    def _check(cancel_event,deadline):
        if cancel_event is not None and cancel_event.is_set():raise ValueError('request_cancelled')
        if deadline is not None and time.monotonic()>=deadline:raise ValueError('request_timeout')

    def _account(self,principal,*,management=True):
        p=require_principal(principal)
        resolver=self.account_resolver
        if resolver is None:
            from ..auth import account_context
            resolver=account_context
        ctx=resolver(p.account_id)
        if not isinstance(ctx,dict) or ctx.get('tenant_id')!=p.tenant_id or ctx.get('account_id')!=p.account_id:
            raise PermissionError('background_identity_revoked')
        rights=set(ctx.get('permissions') or ())
        # Re-check both current account and this caller; an old admin principal
        # cannot regain a permission withdrawn from the account.
        def manager(r):return bool(r.intersection(MANAGEMENT)) and ('platform:admin' in r or 'task:run' in r)
        if management and (not manager(rights) or not manager(p.permissions)):
            raise PermissionError('background_permission_revoked')
        if 'platform:admin' in rights:
            effective=set(p.permissions)
        elif 'platform:admin' in p.permissions:
            effective=rights
        else:effective=rights.intersection(p.permissions)
        return dict(ctx,permissions=sorted(effective))

    def _host(self):
        if self.host_loader is not None:return self.host_loader()
        from ..hosting import get_host
        return get_host()

    def _resource(self,ctx,plugin_id,resource_id):
        if self.resource_resolver is not None:return self.resource_resolver(ctx,plugin_id,resource_id)
        raise ValueError('background_unavailable')
    def _snapshot(self,ctx,plugin_id,resource_id,action,*,expected_instance_id=None):
        host=self._host()
        if not callable(getattr(host,'describe_call',None)) or not callable(getattr(host,'get_manifest',None)):
            raise ValueError('background_unavailable')
        actor=Principal(ctx['tenant_id'],ctx['account_id'],frozenset(ctx['permissions']))
        observed=host.describe_call(plugin_id,'invoke',actor,
            expected_instance_id=expected_instance_id,include_execution=True)
        if observed.get('permission',{}).get('status')!='allowed':
            raise PermissionError('background_permission_revoked')
        execution=observed.get('execution') or {}
        if observed.get('runtime',{}).get('status')!='ACTIVE' or execution.get('worker_exited') is True:
            raise ValueError('background_unavailable')
        instance_id=execution.get('instance_id')
        if not isinstance(instance_id,str) or not instance_id:raise ValueError('background_unavailable')
        artifact=execution.get('loaded_artifact_digest')
        if not isinstance(artifact,str) or not re.fullmatch('[a-f0-9]{64}',artifact):raise ValueError('background_artifact_unavailable')
        manifest=host.get_manifest(plugin_id)
        if manifest is None:raise ValueError('background_unavailable')
        metadata=manifest.metadata
        declaration=metadata.get('hosting',{}).get('background_actions',{}).get(action)
        if not isinstance(declaration,dict) or set(declaration)!={'permissions','services'}:
            raise ValueError('invalid_background_declaration')
        rights=declaration['permissions'];services=declaration['services']
        if (not isinstance(rights,list) or not rights or any(not isinstance(v,str) or v not in PERMISSIONS for v in rights)
            or len(rights)!=len(set(rights)) or not isinstance(services,list) or not services
            or any(not isinstance(v,str) or v not in {'background_tasks','models','embeddings','audit','plugin_calls','browser_html'} for v in services)
            or len(services)!=len(set(services))):raise ValueError('invalid_background_declaration')
        current=set(ctx.get('permissions') or ())
        if 'platform:admin' not in current and not set(rights).issubset(current):raise PermissionError('background_permission_revoked')
        try:resource=self._resource(ctx,plugin_id,resource_id)
        except HTTPException as error:
            if error.status_code in (403,404):raise PermissionError('background_resource_unavailable') from None
            raise
        if resource.get('resource_id')!=resource_id or resource.get('plugin_id')!=plugin_id:
            raise PermissionError('background_resource_unavailable')
        encoded=json.dumps(resource['config'],sort_keys=True,separators=(',',':'),ensure_ascii=False).encode()
        return {'instance_id':instance_id,'artifact_digest':artifact,'configuration_revision':str(resource['revision']),
                'configuration_digest':hashlib.sha256(encoded).hexdigest(),'permissions':sorted(rights),
                'services':services,'configuration':json.loads(encoded)}

    def _own(self,task_id,p,plugin_id):
        if not isinstance(task_id,str) or len(task_id)>100:raise ValueError('invalid_background_request')
        row=self.repo.get(task_id,p.tenant_id,p.account_id)
        if row is None or row['plugin_id']!=plugin_id:raise PermissionError('background_task_not_found')
        return row

    def _fresh(self,p,plugin_id,row,*,expected_instance_id=None):
        snapshot=self._snapshot(self._account(p),plugin_id,row['resource_id'],row['action'],
            expected_instance_id=expected_instance_id)
        if any(snapshot[k]!=row[k] for k in ('artifact_digest','configuration_revision','configuration_digest','permissions')):
            raise ValueError('background_binding_changed')
        return snapshot

    def _external_account(self,principal):
        """Current creator rights, with no administrator execution substitution."""
        p=require_principal(principal)
        resolver=self.account_resolver
        if resolver is None:
            from ..auth import account_context
            resolver=account_context
        ctx=resolver(p.account_id)
        if (not isinstance(ctx,dict) or ctx.get('tenant_id')!=p.tenant_id or ctx.get('account_id')!=p.account_id
            or ctx.get('disabled') is True or ctx.get('enabled') is False):
            raise PermissionError('background_identity_revoked')
        rights=set(ctx.get('permissions') or ()).intersection(p.permissions)
        if 'task:run' not in rights:raise PermissionError('background_permission_revoked')
        return dict(ctx,permissions=sorted(rights))

    def _external_snapshot(self,principal,plugin_id,instance_id,action):
        ctx=self._external_account(principal)
        host=self._host()
        observed=host.describe_call(plugin_id,'invoke',principal,expected_instance_id=instance_id,include_execution=True)
        execution=observed.get('execution') or {}
        if (observed.get('permission',{}).get('status')!='allowed' or observed.get('runtime',{}).get('status')!='ACTIVE'
            or execution.get('instance_id')!=instance_id or execution.get('worker_exited') is True):
            raise PermissionError('background_permission_revoked')
        digest=execution.get('loaded_artifact_digest')
        if not isinstance(digest,str) or not re.fullmatch('[a-f0-9]{64}',digest):raise ValueError('background_artifact_unavailable')
        manifest=host.get_manifest(plugin_id)
        if manifest is None or getattr(manifest,'plugin_id',plugin_id)!=plugin_id:raise ValueError('background_unavailable')
        declaration=manifest.metadata.get('hosting',{}).get('background_actions',{}).get(action)
        if not isinstance(declaration,dict) or set(declaration)!={'permissions','services'}:raise ValueError('invalid_background_declaration')
        rights=declaration['permissions'];services=declaration['services']
        if (not isinstance(rights,list) or not rights or any(not isinstance(v,str) for v in rights)
            or len(rights)!=len(set(rights)) or not set(rights).issubset(PERMISSIONS) or 'task:run' not in rights
            or not isinstance(services,list) or not services or len(services)>16 or any(not isinstance(v,str)
                or not re.fullmatch('[a-z][a-z_]{0,63}',v) for v in services)
            or len(services)!=len(set(services)) or 'background_tasks' not in services
            or not set(services).issubset({'background_tasks','models','embeddings','audit','plugin_calls','browser_html'})):
            raise ValueError('invalid_background_declaration')
        if not set(rights).issubset(ctx['permissions']):raise PermissionError('background_permission_revoked')
        return {'instance_id':instance_id,'artifact_digest':digest,'permissions':sorted(rights),'services':sorted(services)}

    @staticmethod
    def _external_public_grant(value):
        return {k:value[k] for k in ('grant_id','revision','epoch','state','session_id','schedule_id')}

    def _external_grant_authority(self,grant):
        current=self.repo.external_grant_get(grant['grant_id'])
        if current!=grant or current['state']!='active':raise ValueError('background_revoked')
        actor=Principal(grant['tenant'],grant['owner'],frozenset(grant['permissions']))
        snap=self._external_snapshot(actor,grant['plugin_id'],grant['instance_id'],grant['action'])
        if any(snap[k]!=grant[k] for k in ('instance_id','artifact_digest','permissions','services')):
            raise ValueError('background_binding_changed')
        return actor

    @staticmethod
    def _external_identity(expected_identity):
        if (type(expected_identity) is not tuple or len(expected_identity)!=2
            or any(not isinstance(v,str) or not v or len(v)>200 for v in expected_identity)):
            raise PermissionError('background_scope_mismatch')
        return expected_identity

    def _external_job(self,handle,plugin_id,instance_id,expected_identity):
        identity=self._external_identity(expected_identity)
        if not isinstance(handle,str) or not re.fullmatch('[a-f0-9]{64}',handle):raise PermissionError('background_run_required')
        hashed=hashlib.sha256(handle.encode()).hexdigest();key=('external',hashed)
        with self._lock:
            job=self._jobs.get(key) or self._external_receipts.get(hashed)
        if (job is None or job.run.plugin_id!=plugin_id or job.instance_id!=instance_id
            or (job.principal.tenant_id,job.principal.account_id)!=identity):
            raise PermissionError('background_run_required')
        return key,job

    def external_run_context(self,run_handle,*,plugin_id,instance_id,expected_identity):
        """Trusted Python gateway capability; never exported as a wire principal."""
        _,job=self._external_job(run_handle,plugin_id,instance_id,expected_identity)
        if job.complete:raise PermissionError('background_run_required')
        job.run.check()
        return job.run

    def _external_grant_jobs(self,grant,*,all_generations=False):
        # Cancel the captured authority, not a newer winning CAS with the same
        # grant ID. Explicit revocation withdraws every retained generation.
        with self._lock:
            return [(key,job) for key,job in self._jobs.items() if getattr(job,'external',False)
                and any(g==grant or all_generations and g['grant_id']==grant['grant_id'] for g in job.grants)]

    def external_rebind_instance(self,*,plugin_id,instance_id):
        """Only trusted serve composition calls this; never a Node action.

        The candidate instance is checked against current public host facts for
        each stored creator. Unknown old executions retain their reservation.
        """
        self._ensure_open()
        if self.repo is None:raise ValueError('background_unavailable')
        if not isinstance(instance_id,str) or not instance_id:raise ValueError('invalid_background_request')
        result={'rebound':0,'unchanged':0,'rejected':0}
        for grant in self.repo.external_active_grants(plugin_id):
            try:
                actor=Principal(grant['tenant'],grant['owner'],frozenset(grant['permissions']))
                def check():
                    snap=self._external_snapshot(actor,plugin_id,instance_id,grant['action'])
                    if any(snap[k]!=grant[k] for k in ('artifact_digest','permissions','services')):
                        raise ValueError('background_binding_changed')
                check()
                if grant['instance_id']==instance_id:
                    result['unchanged']+=1;continue
                jobs=self._external_grant_jobs(grant)
                for key,job in jobs:
                    job.run.leases.cancel.set()
                    if self._external_finish(key,job,'stopped',{})['status']=='cleanup_pending':
                        raise ValueError('background_cleanup_pending')
                self.repo.external_grant_rebind_instance(grant,instance_id,check=check)
                result['rebound']+=1
            except (PermissionError,ValueError,AuthorityReadBusy):result['rejected']+=1
        return result

    def _external_finish(self,key,job,status,output):
        # A result receipt is cleanup authority, not a fresh execution grant.
        try:encoded=json.dumps(output,separators=(',',':'),allow_nan=False)
        except (ValueError,TypeError):raise ValueError('background_result_invalid') from None
        if not isinstance(output,dict) or len(encoded.encode())>60000:raise ValueError('background_result_invalid')
        with job.finish_lock:
            if job.complete:return {'status':job.status,'run_id':job.run.run_id}
            state=job.run.leases.finish()
            if job.run.leases.cancel.is_set() or state['state']=='cleanup_pending':
                state=job.run.leases.revoke(timeout=0,terminate=lambda:self._exit_proof(job))
                status='stopped'
            if state['writes'] or state['callbacks']:status='cleanup_pending'
            elif state['commit_outcome']=='unknown':status='unknown'
            saved=dict(output,background=state)
            job.status=self.repo.external_run_finish(job.record_id,job.principal.tenant_id,job.principal.account_id,
                key[1],status=status,output=saved)
            if status!='cleanup_pending':
                job.complete=True;job.done.set()
                with self._lock:
                    self._external_receipts[key[1]]=job
                    while len(self._external_receipts)>128:self._external_receipts.pop(next(iter(self._external_receipts)))
                self._release_job(key,job)
            return {'status':job.status,'run_id':job.run.run_id}

    def _external_watch(self,key,job):
        job.ready.wait()
        while not job.done.wait(.025):
            try:
                job.run.check()
                if job.run.leases.write_expired():raise ValueError('background_write_expired')
            except AuthorityReadBusy:continue
            except Exception:
                job.run.leases.cancel.set()
                try:self._external_finish(key,job,'stopped',{})
                except ValueError as error:
                    if str(error)!='background_store_busy':raise

    def external_invoke(self,payload,*,plugin_id,instance_id,expected_identity=None,principal=None):
        """Instance-signed gateway bridge; not an anonymous plugin invoke action.

        Only the normal authenticated front path supplies a principal for grant
        changes. Background events provide exact official occurrence facts and
        opaque grants; creator identity is recovered from platform persistence.
        """
        if (not isinstance(payload,dict) or not isinstance(plugin_id,str) or not plugin_id
            or not isinstance(instance_id,str) or not instance_id):raise ValueError('invalid_background_request')
        action=payload.get('action')
        if not isinstance(action,str):raise ValueError('invalid_background_request')
        identity=self._external_identity(expected_identity)
        cleanup=action in {'external_run_cancel','external_run_finish'}
        if not cleanup:self._ensure_open()
        if self.repo is None:raise ValueError('background_unavailable')
        if action in {'external_grant_create','external_grant_rebind','external_grant_revoke'}:
            if principal is None:raise PermissionError('trusted_principal_required')
            p=require_principal(principal)
            if (p.tenant_id,p.account_id)!=identity:raise PermissionError('background_scope_mismatch')
            self._external_account(p)
            if action=='external_grant_create':
                if set(payload)!={'action','session_id','schedule_id','target_action'}:raise ValueError('invalid_background_request')
                if not isinstance(payload['target_action'],str) or not payload['target_action']:raise ValueError('invalid_background_request')
                snap=self._external_snapshot(p,plugin_id,instance_id,payload['target_action'])
                def check():
                    if self._external_snapshot(p,plugin_id,instance_id,payload['target_action'])!=snap:raise ValueError('background_binding_changed')
                value=self.repo.external_grant_create(tenant=p.tenant_id,owner=p.account_id,plugin_id=plugin_id,
                    session_id=payload['session_id'],schedule_id=payload['schedule_id'],action=payload['target_action'],**snap,check=check)
            else:
                fields={'action','grant_id','expected_revision'}
                if action=='external_grant_rebind':fields|={'session_id','schedule_id'}
                if set(payload)!=fields:raise ValueError('invalid_background_request')
                grant=self.repo.external_grant_get(payload['grant_id'])
                if (grant is None or grant['tenant']!=p.tenant_id or grant['owner']!=p.account_id
                    or grant['plugin_id']!=plugin_id):raise PermissionError('background_task_not_found')
                if action=='external_grant_revoke':
                    value=self.repo.external_grant_revoke(grant['grant_id'],p.tenant_id,p.account_id,payload['expected_revision'],
                        check=lambda:self._external_account(p))
                else:
                    snap=self._external_snapshot(p,plugin_id,instance_id,grant['action'])
                    if any(snap[k]!=grant[k] for k in ('permissions','services')):raise ValueError('background_binding_changed')
                    def rebind_check():
                        if self._external_snapshot(p,plugin_id,instance_id,grant['action'])!=snap:raise ValueError('background_binding_changed')
                    value=self.repo.external_grant_rebind(grant['grant_id'],p.tenant_id,p.account_id,payload['expected_revision'],
                        session_id=payload['session_id'],schedule_id=payload['schedule_id'],instance_id=instance_id,
                        artifact_digest=snap['artifact_digest'],check=rebind_check)
                jobs=self._external_grant_jobs(grant,all_generations=action=='external_grant_revoke')
                for key,job in jobs:
                    job.run.leases.cancel.set();self._external_finish(key,job,'stopped',{})
            return self._external_public_grant(value)
        if principal is not None:raise ValueError('invalid_background_request')
        if action=='external_grant_migrate':
            fields={'action','grant_id','expected_revision','old_session_id','old_schedule_id','session_id','schedule_id'}
            if set(payload)!=fields:raise ValueError('invalid_background_request')
            grant=self.repo.external_grant_get(payload['grant_id'])
            if (grant is None or (grant['tenant'],grant['owner'])!=identity or grant['plugin_id']!=plugin_id
                or grant['instance_id']!=instance_id):raise PermissionError('background_scope_mismatch')
            def migration_check():self._external_grant_authority(grant)
            migration_check()
            revision=payload['expected_revision']
            if type(revision) is not int or revision<1:raise ValueError('background_revision_conflict')
            receipt={k:payload[k] for k in ('old_session_id','old_schedule_id','session_id','schedule_id','expected_revision')}
            exact_retry=(grant.get('last_migration')==receipt and grant['revision']==revision+1
                and grant['session_id']==payload['session_id'] and grant['schedule_id']==payload['schedule_id'])
            if not exact_retry:
                if grant['revision']!=revision:raise ValueError('background_revision_conflict')
                if (grant['session_id']!=payload['old_session_id'] or grant['schedule_id']!=payload['old_schedule_id']):
                    raise ValueError('background_binding_changed')
                if (any(not isinstance(payload[k],str) or not payload[k] or len(payload[k])>200
                    or any(ord(c)<32 for c in payload[k]) for k in ('session_id','schedule_id'))
                    or payload['schedule_id']==grant['schedule_id']):raise ValueError('invalid_background_binding')
            # Validate old CAS before touching its execution. A lost-reply retry
            # is readback only and must not cancel work of the new schedule.
            jobs=[] if exact_retry else self._external_grant_jobs(grant)
            for key,job in jobs:
                job.run.leases.cancel.set()
                if self._external_finish(key,job,'stopped',{})['status']=='cleanup_pending':
                    raise ValueError('background_cleanup_pending')
            migrated=self.repo.external_grant_migrate(grant['grant_id'],grant['tenant'],grant['owner'],
                payload['expected_revision'],old_session_id=payload['old_session_id'],old_schedule_id=payload['old_schedule_id'],
                session_id=payload['session_id'],schedule_id=payload['schedule_id'],instance_id=instance_id,
                artifact_digest=grant['artifact_digest'],check=migration_check)
            return dict(self._external_public_grant(migrated),migration_status=migrated['migration_status'])
        if action=='external_run_begin':
            if set(payload)!={'action','grant_ids','session_id','message_id','message_hash','members'}:
                raise ValueError('invalid_background_request')
            facts=external_occurrence_facts({k:payload[k] for k in ('session_id','message_id','message_hash','members')})
            ids=payload['grant_ids']
            if (not isinstance(ids,list) or not 1<=len(ids)<=32 or any(not isinstance(v,str) for v in ids)
                or len(set(ids))!=len(ids)):raise ValueError('invalid_background_request')
            grants=[self.repo.external_grant_get(gid) for gid in ids]
            if any(g is None for g in grants):raise PermissionError('background_task_not_found')
            first=grants[0]
            if (first['tenant'],first['owner'])!=identity:raise PermissionError('background_scope_mismatch')
            for grant in grants:
                if (any(grant[k]!=first[k] for k in ('tenant','owner','action','artifact_digest','permissions','services'))
                    or grant['plugin_id']!=plugin_id or grant['instance_id']!=instance_id or grant['session_id']!=facts['session_id']):
                    raise PermissionError('background_scope_mismatch')
            def authority():
                for grant in grants:self._external_grant_authority(grant)
            authority()
            actor=Principal(first['tenant'],first['owner'],frozenset(first['permissions']))
            handle=secrets.token_hex(32);hashed=hashlib.sha256(handle.encode()).hexdigest();key=('external',hashed)
            with self._lock:
                if sum(getattr(j,'external',False) for j in self._jobs.values())>=32:raise ValueError('background_busy')
                quota=self._quota(actor.tenant_id)
                rec=self.repo.external_run_begin(tenant=actor.tenant_id,owner=actor.account_id,plugin_id=plugin_id,
                    instance_id=instance_id,grants=grants,handle_hash=hashed,count_limit=quota.get('count_limit'),
                    size_limit_bytes=quota.get('size_limit_bytes'),check=authority,**facts)
                if not rec['created']:return {'status':'duplicate','run_id':rec['record_id'],'previous_status':rec['status']}
                run=BackgroundRun(plugin_id=plugin_id,action=first['action'],principal=actor,
                    artifact_digest=first['artifact_digest'],services=first['services'],check=authority,
                    persist=lambda state:None,seconds=120,epoch=max(g['epoch'] for g in grants))
                job=SimpleNamespace(run=run,external=True,principal=actor,grants=grants,record_id=rec['record_id'],
                    done=threading.Event(),status='running',instance_id=instance_id,host=self._host(),finish_lock=threading.RLock())
                self._jobs[key]=job
                try:
                    self._retain_job(key,job)
                    job.watcher=threading.Thread(target=self._external_watch,args=(key,job),daemon=True)
                    job.ready.set();job.watcher.start()
                except BaseException:
                    job.run.leases.cancel.set()
                    if hasattr(job,'release_lock'):self._external_finish(key,job,'failed',{'error':'background_start_failed'})
                    else:
                        self._jobs.pop(key,None)
                        self.repo.external_run_finish(rec['record_id'],actor.tenant_id,actor.account_id,hashed,
                            status='failed',output={'error':'background_start_failed'})
                    raise
            return {'run_handle':handle,'run_id':run.run_id,'status':'running'}
        allowed={'external_run_check','external_run_cancel','external_run_finish'}
        fields={'action','run_handle'}|({'status'} if action=='external_run_finish' else set())
        if action not in allowed or set(payload)-{'output'}!=fields or ('output' in payload and action!='external_run_finish'):
            raise ValueError('invalid_background_request')
        key,job=self._external_job(payload['run_handle'],plugin_id,instance_id,identity)
        if action=='external_run_check':
            if job.status in {'stopped','unknown','cleanup_pending'}:raise ValueError('background_revoked')
            if not job.complete:job.run.check()
            return {'status':job.status,'run_id':job.run.run_id}
        if action=='external_run_cancel':
            job.run.leases.cancel.set()
            return self._external_finish(key,job,'stopped',{})
        if payload['status'] not in {'success','failed','stopped'} or not isinstance(payload.get('output',{}),dict):
            raise ValueError('invalid_background_request')
        if not job.run.leases.cancel.is_set():
            try:job.run.check()
            except (PermissionError,ValueError):pass
        return self._external_finish(key,job,payload['status'],payload.get('output',{}))

    def invoke(self,payload,principal,*,plugin_id,run=None,cancel_event=None,deadline=None,original_request=None,request_state=None):
        if run is None:self._ensure_open()
        if not isinstance(payload,dict) or not isinstance(plugin_id,str) or not plugin_id:
            raise ValueError('invalid_background_request')
        action=payload.get('action')
        if isinstance(action,str) and action.startswith('backup_'):
            if plugin_id!='backup' or run is not None:raise PermissionError('background_scope_mismatch')
            return self.backup_admissions().request(payload,principal,original_request,cancel_event,deadline,request_state=request_state)
        if action in {'continuation_start','continuation_status','continuation_cancel'}:
            if run is not None:raise PermissionError('background_scope_mismatch')
            return self._continuation(payload,principal,plugin_id,cancel_event,deadline)
        if run is None and action=='status' and set(payload)=={'action','resource_id'}:
            self._check(cancel_event,deadline);self._account(principal)
            rid=payload['resource_id']
            if not isinstance(rid,str) or not rid or len(rid)>200 or any(ord(c)<32 for c in rid):
                raise ValueError('invalid_background_request')
            if self.repo is None:raise ValueError('background_unavailable')
            p=require_principal(principal)
            tid=str(uuid.uuid5(uuid.NAMESPACE_URL,json.dumps([p.tenant_id,p.account_id,plugin_id,rid],separators=(',',':'))))
            row=self.repo.get(tid,p.tenant_id,p.account_id)
            if row is None:return {'configured':False,'resource_id':rid}
            if row['plugin_id']!=plugin_id or row['resource_id']!=rid:raise PermissionError('background_task_not_found')
            return dict(row,last_run=self.repo.last_run(tid,p.tenant_id,p.account_id))
        if run is not None:
            if not isinstance(run,BackgroundRun) or run.plugin_id!=plugin_id or run.principal!=principal:
                raise PermissionError('background_run_required')
            if action == 'continuation_checkpoint':
                if set(payload) != {'action','projection'}:raise ValueError('invalid_background_request')
                projection=self._continuation_projection(payload['projection'],principal)
                run.check()
                with self._lock:
                    job=next((j for key,j in self._jobs.items() if isinstance(key,tuple) and j.run is run),None)
                    if job is None:raise PermissionError('background_run_required')
                    job.projection=projection
                    self._store().finish_run(job.record_id,{'projection':projection},'running',plugin_id)
                return {'record_id':job.record_id}
            if action not in {'write_begin','write_end'}:raise PermissionError('background_run_required')
            return run.write_call(payload)
        if action in {'write_begin','write_end'}:raise PermissionError('background_run_required')
        self._check(cancel_event,deadline)
        ctx=self._account(principal);p=require_principal(principal)
        if self.repo is None:raise ValueError('background_unavailable')
        if self.rules is None:raise ValueError('task_rules_unavailable')
        self.rules.decide('background_plan',{'action':action,'keys':sorted(payload)},principal,cancel_event=cancel_event)
        def check():self._check(cancel_event,deadline);self._account(p);self._check(cancel_event,deadline)
        if action=='configure':
            snap=self._snapshot(ctx,plugin_id,payload['resource_id'],payload['target_action'])
            def configure_check():
                check()
                current=self._snapshot(self._account(p),plugin_id,payload['resource_id'],payload['target_action'])
                if current!=snap:raise ValueError('background_binding_changed')
            return self.repo.configure(tenant=p.tenant_id,owner=p.account_id,plugin_id=plugin_id,
                resource_id=payload['resource_id'],action=payload['target_action'],expected_revision=payload['expected_revision'],
                configuration_revision=snap['configuration_revision'],configuration_digest=snap['configuration_digest'],
                artifact_digest=snap['artifact_digest'],permissions=snap['permissions'],limits=payload['limits'],
                schedule=payload['schedule'],check=configure_check)
        row=self._own(payload['task_id'],p,plugin_id)
        if action=='status':return dict(row,last_run=self.repo.last_run(row['task_id'],p.tenant_id,p.account_id))
        if action=='recover_interrupted':
            def recovery_check():
                check();self._resource(self._account(p),plugin_id,row['resource_id']);check()
                if row['task_id'] in self._jobs:raise ValueError('background_processing_active')
            with self._lock:
                return self.repo.recover_interrupted(row['task_id'],p.tenant_id,p.account_id,
                    payload['expected_revision'],payload['record_id'],payload['verification'],check=recovery_check)
        if action=='run_now':
            if type(payload['expected_revision']) is not int or row['revision']!=payload['expected_revision']:
                raise ValueError('background_revision_conflict')
            return self._start(row,p,check=check)
        if action=='set_enabled':
            def enable_check():check();self._fresh(p,plugin_id,row)
            return self.repo.set_enabled(row['task_id'],p.tenant_id,p.account_id,payload['expected_revision'],payload['enabled'],check=enable_check)
        value=self.repo.revoke(row['task_id'],p.tenant_id,p.account_id,payload['expected_revision'],check=check)
        with self._lock:job=self._jobs.get(row['task_id'])
        if job is not None:
            state=job.run.leases.revoke()['state']
        else:
            # Empty in-memory registry after a restart proves nothing about the
            # previous physical worker. Retain its actual running reservation.
            state='cleanup_pending' if self.repo.has_running(row['task_id'],p.tenant_id,p.account_id) else 'revoked'
        result=self.repo.persist_drain(row['task_id'],p.tenant_id,p.account_id,value['epoch'],state,check=check)
        if job is not None and job.done.is_set() and state=='revoked':self._reap(row,p,job)
        return result


    def _continuation_snapshot(self, principal, plugin_id):
        # Continuation executes the owner's declared plugin rights, not task management.
        ctx = self._account(principal,management=False)
        host = self._host()
        observed = host.describe_call(plugin_id,'invoke',principal,include_execution=True)
        execution = observed.get('execution') or {}
        manifest = host.get_manifest(plugin_id)
        if manifest is not None and getattr(manifest,'plugin_id',manifest.metadata.get('plugin_type')) != plugin_id:raise PermissionError('background_scope_mismatch')
        contract = continuation_contract(manifest.metadata) if manifest else None
        if contract is None:raise PermissionError('background_scope_mismatch')
        rights=set(contract['permissions'])
        if (not rights.issubset(principal.permissions) or not rights.issubset(ctx['permissions'])):
            raise PermissionError('background_permission_revoked')
        if (observed.get('permission',{}).get('status') != 'allowed' or observed.get('runtime',{}).get('status') != 'ACTIVE'
            or execution.get('worker_exited') is True):raise ValueError('background_unavailable')
        digest = execution.get('loaded_artifact_digest'); instance = execution.get('instance_id')
        if not isinstance(digest,str) or not re.fullmatch('[a-f0-9]{64}',digest) or not isinstance(instance,str) or not instance:
            raise ValueError('background_artifact_unavailable')
        return {'artifact_digest':digest,'instance_id':instance,'contract':contract}

    def _retire_continuation_for_resume(self,key,revision,cancel_event,deadline):
        with self._lock:
            job=self._jobs.get(key)
            if (job is None or not job.contract.get('stepwise') or not job.done.is_set()
                or not job.complete or job.status in {'unknown','cleanup_pending'} or revision<=job.revision):return
            state=job.run.leases.status()
            if (state['state'] not in {'finished','revoked'} or state['writes'] or state['callbacks']
                or state['commit_outcome']=='unknown'):return
        # Release follows the existing release_lock -> table lock order. Never
        # join or wait for a resource release while holding the table lock.
        job.thread.join(.1)
        self._check(cancel_event,deadline)
        if job.thread.is_alive():raise ValueError('background_cleanup_pending')
        self._release_job(key,job)

    def _continuation(self, payload, principal, plugin_id, cancel_event, deadline):
        self._check(cancel_event,deadline)
        require_principal(principal)
        # The effective actor is narrowed by the trusted parent; payload cannot
        # select identity, permissions, action, service list, or a duration.
        action = payload['action']
        expected = {'action','run_id','projection'} if action == 'continuation_start' else {'action','run_id','record_id'}
        lookup=action=='continuation_status' and set(payload)=={'action','run_id'}
        if (not lookup and set(payload) != expected) or not isinstance(payload.get('run_id'),str) or not re.fullmatch('[a-f0-9]{32}',payload['run_id']):
            raise ValueError('invalid_background_request')
        snap = self._continuation_snapshot(principal,plugin_id)
        contract = snap['contract']
        principal = Principal(principal.tenant_id,principal.account_id,frozenset(contract['permissions']))
        store = self._store(); rid = payload['run_id']
        key = ('continuation',principal.tenant_id,principal.account_id,plugin_id,rid)
        projection=None
        stepwise=contract.get('stepwise')
        if action=='continuation_start' and stepwise:
            projection=self._continuation_projection(payload['projection'],principal)
            if type(projection.get('revision')) is not int or projection['revision']<0:
                raise ValueError('invalid_background_request')
            self._retire_continuation_for_resume(key,projection['revision'],cancel_event,deadline)
        with self._lock:
            job = self._jobs.get(key)
            if action != 'continuation_start':
                records = store.runs_all(principal.tenant_id,principal.account_id)
                if lookup:
                    # The record id is an observation, not a business cursor.
                    # Recover a lost start reply without creating or advancing work.
                    record=next((r for r in records if r.id==job.record_id),None) if job is not None else next(
                        (r for r in records if isinstance(r.input.get('plugin_continuation'),dict)
                         and r.input['plugin_continuation'].get('run_id')==rid
                         and r.input['plugin_continuation'].get('plugin_id')==plugin_id),None)
                else:record = next((r for r in records if r.id == payload['record_id']),None)
                if record is None or record.input.get('plugin_continuation',{}).get('run_id') != rid or record.input.get('plugin_continuation',{}).get('plugin_id') != plugin_id:
                    raise PermissionError('background_task_not_found')
                if job is None:
                    if record.status == 'running':
                        store.finish_run(record.id,{'error':'background_interrupted','replay':False},'blocked',plugin_id)
                        return {'record_id':record.id,'status':'blocked'}
                    return {'record_id':record.id,'status':record.status}
                if job.record_id != record.id:raise PermissionError('background_task_not_found')
                if action == 'continuation_cancel':self._request_continuation_stop(job)
                return {'record_id':record.id,'status':'running' if not job.done.is_set() else job.status}
            if job is not None:
                return {'record_id':job.record_id,'status':job.status if job.done.is_set() else 'running'}
            # Physical resources may be released after unknown is durable.
            # The original store remains the same-run non-replay barrier.
            for previous in store.runs_all(principal.tenant_id,principal.account_id):
                saved=previous.input.get('plugin_continuation')
                if saved is not None:
                    if not isinstance(saved,dict):raise ValueError('background_continuation_record_invalid')
                    if saved.get('plugin_id')!=plugin_id or saved.get('run_id')!=rid:continue
                    if previous.status in {'unknown','cleanup_pending'}:
                        return {'record_id':previous.id,'status':previous.status}
                    if stepwise and saved.get('contract',{}).get('stepwise'):
                        # After restart or monitor release, durable execution facts
                        # retain the same explicit-resume barrier as the live job.
                        if previous.status=='running':
                            store.finish_run(previous.id,{'error':'background_interrupted','replay':False,
                                'projection':previous.output.get('projection',{})},'blocked',plugin_id)
                            return {'record_id':previous.id,'status':'blocked'}
                        last=previous.output.get('projection',{}).get('revision',saved.get('initial_revision'))
                        if type(last) is not int or projection['revision']<=last:
                            return {'record_id':previous.id,'status':previous.status}
            if projection is None:projection=self._continuation_projection(payload['projection'],principal)
            quota = self._quota(principal.tenant_id)
            rec = store.reserve_run('','',principal.tenant_id,principal.account_id,
                {'plugin_continuation':dict(snap,plugin_id=plugin_id,run_id=rid,
                    **({'initial_revision':projection['revision']} if stepwise else {}))},False,
                quota.get('count_limit'),quota.get('size_limit_bytes'),task_name=plugin_id+' continuation')
            if rec is None:raise ValueError('background_busy')
            def authority():
                if self._continuation_snapshot(principal,plugin_id) != snap:raise ValueError('background_binding_changed')
            def make_run():
                return BackgroundRun(plugin_id=plugin_id,action=contract['execute_action'],principal=principal,
                    artifact_digest=snap['artifact_digest'],services=contract['services'],
                    check=authority,persist=lambda state:None,seconds=contract['seconds'],continuation=contract)
            run = make_run()
            job = SimpleNamespace(run=run,record_id=rec.id,done=threading.Event(),status='running',instance_id=snap['instance_id'],contract=contract,projection=projection,host=self._host())
            if stepwise:
                job.deadline=time.monotonic()+stepwise['seconds']
                job.steps=0;job.revision=projection['revision'];job.make_run=make_run
                run.deadline=min(run.deadline,job.deadline)
            self._jobs[key] = job
            try:
                self._retain_job(key,job)
                job.thread = threading.Thread(target=self._execute_continuation,args=(key,job,principal,rid),daemon=True)
                job.thread.start()
                job.ready.set()
                threading.Thread(target=self._monitor_job,args=(key,job),daemon=True).start()
            except Exception:
                if getattr(job,'thread',None) is not None and job.thread.is_alive():
                    job.run.leases.cancel.set();job.ready.set()
                    raise
                job.complete=True;job.ready.set()
                self._jobs.pop(key,None)
                if job.resource is not None:job.resource.release()
                store.finish_run(rec.id,{'error':'background_start_failed'},'blocked',plugin_id)
                raise
            return {'record_id':rec.id,'status':'running'}

    def _continuation_projection(self,value,principal):
        if self.rules is None:raise ValueError('task_rules_unavailable')
        return self.rules.decide('continuation_projection',{'value':value},principal)['value']

    def interrupt(self, plugin_id, operation, payload, principal):
        if plugin_id=='backup' and operation=='invoke' and isinstance(payload,dict):
            control=self.backup_admissions().interrupt(payload,principal)
            if control is not None:return control
        """Prequeue cancel or a plugin-published, explicitly partial read view."""
        if operation != 'invoke' or not isinstance(payload,dict):return None
        manifest=self._host().get_manifest(plugin_id)
        contract=continuation_contract(manifest.metadata) if manifest else None
        if contract is None or payload.get('action') not in {contract['cancel_action'],contract['status_action']}:return None
        principal=require_principal(principal)
        snapshot=self._continuation_snapshot(principal,plugin_id)
        rid=payload.get(contract['run_id_field'])
        if not isinstance(rid,str) or not re.fullmatch('[a-f0-9]{32}',rid):return None
        key=('continuation',principal.tenant_id,principal.account_id,plugin_id,rid)
        with self._lock:
            job=self._jobs.get(key)
            if job is None:return None
            if (snapshot['instance_id']!=job.instance_id or snapshot['artifact_digest']!=job.run.artifact_digest
                or snapshot['contract']!=job.contract):
                job.run.leases.cancel.set()
                raise ValueError('background_binding_changed')
            if payload['action']==contract['cancel_action']:
                self._request_continuation_stop(job)
                if not job.done.is_set():
                    # Do not enter the same worker while its background call is
                    # draining. Acknowledgement is not proof of physical stop;
                    # the consumer reads back settlement before clearing state.
                    return {'ok':True,'result':{'continuation_cancel':{
                        'run_id':rid,'state':'stopping'}},'error':''}
                return None
            if set(payload)!={'action',contract['run_id_field']}:return None
            if getattr(job,'step_terminal',False) and not job.done.is_set():return None
            # The worker is free to read durable terminal status. Publishing the
            # last business checkpoint here could falsely keep a failed job running.
            if job.done.is_set() and job.status not in {'running','success'} and not job.thread.is_alive():return None
            return {'ok':True,'result':self._continuation_projection(job.projection,principal),'error':''}

    @staticmethod
    def _request_continuation_stop(job):
        if job.contract.get('stepwise'):job.stop_requested=True
        else:job.run.leases.cancel.set()

    @staticmethod
    def _continuation_budget(job):
        if time.monotonic()>=job.deadline:raise ValueError('background_continuation_timeout')
        if job.run.leases.cancel.is_set():raise ValueError('background_cancelled')
        if getattr(job,'stop_requested',False):
            job.run.leases.cancel.set()
            raise ValueError('background_cancelled')
        if job.steps>=job.contract['stepwise']['max_steps']:raise ValueError('background_step_limit')

    def _continuation_step_result(self,result,job,principal):
        value=result.get('result')
        if not isinstance(value,dict) or set(value)!={'continuation'}:
            raise ValueError('invalid_background_step_result')
        value=value['continuation']
        if (not isinstance(value,dict) or set(value)!={'v','state','revision','projection'}
            or type(value['v']) is not int or value['v']!=1
            or value['state'] not in ('continue','completed','needs_review')
            or type(value['revision']) is not int or value['revision']<=job.revision
            or not isinstance(value['projection'],dict)):
            raise ValueError('invalid_background_step_result')
        projection=self._continuation_projection(dict(value['projection'],revision=value['revision']),principal)
        return value,projection

    def _execute_continuation(self, key, job, principal, rid):
        status = 'blocked'; output = {'replay':False}
        stepwise=job.contract.get('stepwise')
        try:
            while True:
                if stepwise:
                    self._continuation_budget(job)
                    job.steps+=1
                with background_scope(job.run):
                    result = self._host().call(key[3],'invoke',{'action':job.contract['execute_action'],job.contract['run_id_field']:rid},principal,
                        cancel_event=job.run.leases.cancel,origin='background_task',expected_instance_id=job.instance_id)
                if not isinstance(result,dict) or result.get('ok') is not True:raise ValueError('background_execution_failed')
                if not stepwise:
                    status = 'stopped' if job.run.leases.cancel.is_set() else 'success'
                    output['result'] = result.get('result')
                    break
                # A returned RPC is not sufficient: every write and callback must settle.
                state=job.run.leases.finish()
                if state['state']!='finished' or state['writes'] or state['callbacks'] or state['commit_outcome']=='unknown':
                    raise ValueError('background_step_unsettled')
                if time.monotonic()>=job.deadline:raise ValueError('background_continuation_timeout')
                job.run.check()
                value,projection=self._continuation_step_result(result,job,principal)
                with self._lock:
                    job.projection=projection;job.revision=value['revision']
                    job.step_terminal=value['state']!='continue'
                output.update(result={'continuation':dict(value,projection=projection)},projection=projection)
                self._store().finish_run(job.record_id,{'projection':projection},'running',key[3])
                if getattr(job,'stop_requested',False):
                    # The current RPC and every lease have settled; preserve
                    # its checkpoint before stopping without cancelling a child.
                    job.run.leases.cancel.set()
                    output['error']='background_cancelled';status='stopped'
                    break
                if value['state']!='continue':
                    status='success'
                    break
                with self._lock:
                    self._ensure_open()
                    self._continuation_budget(job)
                    # A new grant is issued only after fresh authority and complete settlement.
                    # All generations share one Event, including cancellation between steps.
                    following=job.make_run()
                    following.leases.cancel=job.run.leases.cancel
                    following.deadline=min(following.deadline,job.deadline)
                    following.check()
                    job.run=following
        except Exception as exc:
            if stepwise and time.monotonic()>=job.deadline:
                output['error']='background_continuation_timeout';status='blocked'
            else:
                code=str(exc)
                output['error'] = ('background_cancelled' if job.run.leases.cancel.is_set() else
                    code if stepwise and code in {'background_step_limit','invalid_background_step_result','background_step_unsettled'}
                    else 'background_execution_failed')
                status = 'stopped' if job.run.leases.cancel.is_set() else 'blocked'
        finally:
            persisted=False
            try:
                state = job.run.leases.finish()
                if state['state'] == 'cleanup_pending':status = 'cleanup_pending'
                elif state['commit_outcome'] == 'unknown':status = 'unknown'
                elif stepwise and status=='success' and job.run.leases.cancel.is_set():status='stopped'
                if stepwise:output['projection']=job.projection
                output['background'] = state
                job.output=output
                self._store().finish_run(job.record_id,output,status,key[3],finished_at=datetime.now(timezone.utc).isoformat())
                persisted=True
            finally:
                with self._lock:
                    job.status = status if persisted else 'cleanup_pending'
                    job.done.set()
                    if status=='unknown':job.unknown=True
                    if persisted and status not in {'cleanup_pending','unknown'}:job.complete=True

    def _reap_continuation(self,key,job):
        with self._lock:
            if self._jobs.get(key) is not job or not job.done.is_set():return
            if job.thread.is_alive():return
            state=job.run.leases.status()
            if state['state']!='revoked' or state['writes'] or state['callbacks']:return
            if state['commit_outcome']=='unknown':
                if self._exit_proof(job)!={'process_exited':True,'callbacks_settled':True}:return
            status='unknown' if state['commit_outcome']=='unknown' else 'stopped'
            output=dict(job.output,background=state)
            self._store().finish_run(job.record_id,output,status,key[3],finished_at=datetime.now(timezone.utc).isoformat())
            job.output=output;job.status=status;job.complete=True
        self._release_job(key,job)

    def _store(self):
        if self.task_store is not None:return self.task_store
        raise ValueError('background_unavailable')

    def _quota(self,tenant):
        if self.quota_resolver is not None:return self.quota_resolver(tenant)
        raise ValueError('background_unavailable')

    def _start(self,row,p,*,scheduled=False,check=lambda:None):
        self._ensure_open()
        check();snap=self._fresh(p,row['plugin_id'],row)
        if row['state']!='active':raise ValueError('background_revoked')
        host=self._host();instance_id=snap['instance_id']
        store=self._store();quota=self._quota(p.tenant_id)
        with self._lock:
            if row['task_id'] in self._jobs:raise ValueError('background_busy')
            rec=store.reserve_run(row['task_id'],'',p.tenant_id,p.account_id,
                {'background':{'grant_id':row['grant_id'],'epoch':row['epoch'],'artifact_digest':row['artifact_digest'],
                    'execution_owner':{'host_pid':os.getpid(),'worker_pid':None}}},
                False,quota.get('count_limit'),quota.get('size_limit_bytes'),task_name=row['plugin_id']+' '+row['action'])
            if rec is None:raise ValueError('background_busy')
            try:
                self.repo.start_run(row['task_id'],p.tenant_id,p.account_id,row['grant_id'],row['epoch'],rec.id,
                    scheduled=scheduled,check=lambda:(check(),self._fresh(p,row['plugin_id'],row,expected_instance_id=instance_id)))
                actor=Principal(p.tenant_id,p.account_id,frozenset(row['permissions']))
                def authority():
                    current=self._own(row['task_id'],p,row['plugin_id'])
                    if current['state']!='active' or current['grant_id']!=row['grant_id'] or current['epoch']!=row['epoch']:
                        raise ValueError('background_revoked')
                    self._fresh(p,row['plugin_id'],row,expected_instance_id=instance_id)
                def persist(state):
                    if state['state']=='finished':return
                    current=self._own(row['task_id'],p,row['plugin_id'])
                    if current['grant_id']!=row['grant_id']:raise ValueError('background_binding_changed')
                    if current['state']=='active':
                        current=self.repo.revoke(row['task_id'],p.tenant_id,p.account_id,current['revision'])
                    self.repo.persist_drain(row['task_id'],p.tenant_id,p.account_id,current['epoch'],state['state'])
                run=BackgroundRun(plugin_id=row['plugin_id'],action=row['action'],principal=actor,
                    artifact_digest=row['artifact_digest'],services=snap['services'],check=authority,persist=persist,
                    seconds=row['limits']['seconds'],epoch=row['epoch'])
                job=SimpleNamespace(run=run,done=threading.Event(),record_id=rec.id,host=host,instance_id=instance_id,configuration=snap['configuration'])
                job.row=row;job.principal=p
                self._retain_job(row['task_id'],job)
                self._jobs[row['task_id']]=job
                job.thread=threading.Thread(target=self._execute,args=(host,row,p,job),daemon=True)
                job.thread.start()
                job.watcher=threading.Thread(target=self._watch,args=(row,p,job),daemon=True)
                job.watcher.start()
                job.ready.set()
                threading.Thread(target=self._monitor_job,args=(row['task_id'],job),daemon=True).start()
            except Exception:
                if 'job' in locals() and getattr(job,'thread',None) is not None and job.thread.is_alive():
                    job.run.leases.cancel.set();job.ready.set()
                    raise
                if 'job' in locals() and hasattr(job,'ready'):job.complete=True;job.ready.set()
                self._jobs.pop(row['task_id'],None)
                if 'job' in locals() and getattr(job,'resource',None) is not None:job.resource.release()
                try:
                    self.repo.finish_task_run(row['task_id'],p.tenant_id,p.account_id,row['grant_id'],success=False)
                except ValueError as cleanup_error:
                    # A newer grant must remain untouched, but our failed
                    # reservation cannot retain a permanent running slot.
                    if str(cleanup_error)!='background_binding_changed':raise
                finally:
                    store.finish_run(rec.id,{'error':'background_start_failed'},'failed')
                raise
        return {'task_id':row['task_id'],'run_record_id':rec.id,'run_id':run.run_id,'status':'running'}

    @staticmethod
    def _exit_proof(job):
        # Observe only the captured public execution identity, including retained
        # physical-exit facts. A replacement/denial/missing record proves nothing.
        exited=None
        try:
            observed=job.host.describe_call(job.run.plugin_id,'invoke',job.run.principal,
                expected_instance_id=job.instance_id,include_execution=True)
            execution=observed.get('execution') or {}
            if (execution.get('instance_id')==job.instance_id
                    and type(execution.get('worker_exited')) is bool):
                exited=execution['worker_exited']
        except (PermissionError,ValueError,RuntimeError):
            pass
        return {'process_exited':exited,'callbacks_settled':job.run.leases.status()['callbacks']==0}

    def _watch(self,row,p,job):
        while not job.done.wait(.025):
            try:
                job.run.check()
                if job.run.leases.write_expired():raise ValueError('background_write_expired')
            except AuthorityReadBusy:
                # Transient contention rejects this check, without withdrawing
                # a still-valid grant; its own deadline remains enforced.
                continue
            except Exception:
                # Persist withdrawal before signalling worker cancellation.
                try:
                    job.run.leases.revoke(timeout=0)
                except ValueError as persist_error:
                    # A checked short transaction may lose a SQLite race.
                    # Retain cancellation/cleanup_pending and retry draining;
                    # never lose the watcher or acknowledge a durable revoke.
                    if str(persist_error)!='background_store_busy':raise
                    continue
                return

    def _execute(self,host,row,p,job):
        run=job.run;status='failed';values={};error=''
        try:
            with background_scope(run):
                result=host.call(row['plugin_id'],'invoke',{'action':row['action'],'resource_id':row['resource_id'],
                    'limits':row['limits'],'operation_id':run.run_id},run.principal,
                    config=job.configuration,cancel_event=run.leases.cancel,origin='background_task',
                    expected_instance_id=job.instance_id)
            if not isinstance(result,dict):raise ValueError('background_execution_failed')
            delivered=result.get('result')
            if not isinstance(delivered,dict) or len(json.dumps(delivered,ensure_ascii=False).encode())>262144:
                raise ValueError('background_result_invalid')
            values=delivered
            if result.get('ok') is not True:
                code=result.get('error','')
                raise ValueError(code if isinstance(code,str) and re.fullmatch('[a-z][a-z_]{0,79}',code) else 'background_execution_failed')
            status='stopped' if run.leases.cancel.is_set() else 'success'
        except Exception as exc:
            code=str(exc)
            error=code if re.fullmatch('[a-z][a-z_]{0,79}',code) else 'background_execution_failed'
            status='stopped' if run.leases.cancel.is_set() else 'failed'
        finally:
            try:
                state=run.leases.finish()
                if state['state']=='cleanup_pending' or run.leases.cancel.is_set():
                    state=run.leases.revoke(timeout=0,terminate=lambda:self._exit_proof(job))
                if state['state']=='cleanup_pending':status='cleanup_pending'
                elif state['commit_outcome']=='unknown':status='unknown'
                output={'values':values,'error':error,'background':state,'operation_id':run.run_id}
                job.output=output
                self.repo.finish_task_run(row['task_id'],p.tenant_id,p.account_id,row['grant_id'],success=status=='success')
                # A pending batch keeps its running reservation. It prevents
                # restart/new configuration from pretending a late writer ended.
                if status!='cleanup_pending':
                    self._store().finish_run(job.record_id,output,status,row['plugin_id'],finished_at=datetime.now(timezone.utc).isoformat())
                with self._lock:
                    if status=='unknown':job.unknown=True
                    if status not in {'cleanup_pending','unknown'}:job.complete=True
            finally:job.done.set()

    def _reap(self,row,p,job):
        with self._lock:
            if self._jobs.get(row['task_id']) is not job or not job.done.is_set():return
            thread=getattr(job,'thread',None);watcher=getattr(job,'watcher',None)
            if (thread is not None and thread.is_alive()) or (watcher is not None and watcher.is_alive()):return
            state=job.run.leases.status()
            if state['state']!='revoked' or state['writes'] or state['callbacks']:return
            if state['commit_outcome']=='unknown':
                proof=self._exit_proof(job)
                if proof!={'process_exited':True,'callbacks_settled':True}:return
            output=dict(job.output,background=state)
            status='unknown' if state['commit_outcome']=='unknown' else 'stopped'
            self.repo.finish_task_run(row['task_id'],p.tenant_id,p.account_id,row['grant_id'],success=False)
            self._store().finish_run(job.record_id,output,status,row['plugin_id'],finished_at=datetime.now(timezone.utc).isoformat())
            job.complete=True
        self._release_job(row['task_id'],job)

    def _invalidate(self,row):
        # Trusted poller safety path, not a way for an unprivileged HTTP caller
        # to operate another owner's slot. CAS cannot withdraw a newer grant.
        current=self.repo.revoke(row['task_id'],row['tenant'],row['owner'],row['revision'])
        with self._lock:job=self._jobs.get(row['task_id'])
        if job is not None:state=job.run.leases.revoke(timeout=0)['state']
        else:state='cleanup_pending' if self.repo.has_running(row['task_id'],row['tenant'],row['owner']) else 'revoked'
        self.repo.persist_drain(row['task_id'],row['tenant'],row['owner'],current['epoch'],state)

    def scheduled(self,task):
        self._ensure_open()
        row=self.repo.get(task.id,task.tenant,task.owner_account_id)
        if row is None or not row['enabled']:raise ValueError('background_not_due')
        resolver=self.account_resolver
        if resolver is None:
            from ..auth import account_context
            resolver=account_context
        try:
            ctx=resolver(task.owner_account_id)
            if not isinstance(ctx,dict):raise PermissionError('background_identity_revoked')
            p=Principal(task.tenant,task.owner_account_id,frozenset(ctx.get('permissions') or ()))
            return self._start(row,p,scheduled=True)
        except (PermissionError,ValueError) as error:
            # Deterministic withdrawal/config/artifact failures cannot endlessly
            # retry or reactivate after the old setting happens to return. Busy
            # and short store contention retain their ordinary retry semantics.
            if isinstance(error,PermissionError) or str(error) in {
                'background_binding_changed','background_unavailable','background_artifact_unavailable',
                'invalid_background_declaration','background_revoked'}:
                self._invalidate(dict(row,tenant=task.tenant,owner=task.owner_account_id))
            raise

