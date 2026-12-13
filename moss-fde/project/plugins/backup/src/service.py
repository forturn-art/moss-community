"""Backup business engine. Platform provides providers, identity and encryption only."""
from __future__ import annotations
import fcntl
import json
from pathlib import Path, PurePosixPath
import shutil
import tempfile
import threading
import time
import uuid
from dsh_plugin_runtime.host import Principal, require_principal
from dsh_plugin_runtime.backup import BackupBudget, backup_subject, describe_subject
from .storage import LocalStorage, BLOCK_SIZE, digest
from .store import Catalog, encode
from .retention import retention_labels, scoped_points
from .schedule import normalize_schedule, normalize_retry, due_plan, advance_plan, retry_delay


def uid():
    return uuid.uuid4().hex


def owner_key(p):
    require_principal(p)
    return digest(encode([p.tenant_id, p.account_id]).encode())


class BackupService:
    def __init__(self, root, providers, cipher, *, resolve_principal=None, target_enabled=None, target_access=None):
        self.root = Path(root).resolve()
        self.catalog = Catalog(self.root)
        self.providers = providers
        self.cipher = cipher
        self.resolve_principal = resolve_principal
        self.target_enabled = target_enabled
        self.target_access = target_access
        self.lock = threading.RLock()
        self.cancelled = threading.Event()
        self._principals = {}
        self.job_cancellations = {}
        # Interrupted work cannot be represented as success or silently duplicated.
        for tenant, account, job in self.catalog.all('job'):
            if job['state'] == 'running':
                job.update(state='failed', error='interrupted', finished_at=time.time())
                self.catalog.put('job', job, Principal(tenant, account, frozenset()))

    def close(self):
        self.cancelled.set()
        with self.lock:
            self.catalog.close()

    def admin(self, p):
        require_principal(p, {'platform:admin'})

    def subject(self, p, value):
        if self.resolve_principal:
            live = self.live_principal(p.tenant_id, p.account_id)
            if live is None or (live.tenant_id, live.account_id) != (p.tenant_id, p.account_id):
                raise PermissionError('backup_authority_revoked')
            self.admin(live)
            p = live
        saved = value.get('data_subject')
        scope = saved['data_scope'] if saved else value.get('data_scope', 'account')
        subject = backup_subject(p, scope)
        if saved and saved != describe_subject(subject):
            raise PermissionError('backup_data_subject_mismatch')
        return subject

    def provider(self, p, target):
        if target != 'core' and ((self.target_access and not self.target_access.check(target,p)) or (self.target_enabled and not self.target_enabled(target))):
            raise ValueError('backup_target_disabled')
        value = self.providers.get(target)
        if value is None:
            raise ValueError('provider_not_registered')
        info = value.describe(p)
        if not info.get('ready'):
            raise ValueError('provider_not_ready')
        return value

    def objects(self, p):
        require_principal(p)
        values = []
        for key, provider in self.providers.items():
            try:
                info = provider.describe(p)
                if key != 'core' and ((self.target_access and not self.target_access.check(key,p)) or (self.target_enabled and not self.target_enabled(key))):
                    info = {**info, 'ready': False, 'limitation': '提供方已停用'}
                values.append(info)
            except PermissionError:
                continue
            except (OSError, ValueError) as exc:
                values.append({'target_id': key, 'name': key, 'ready': False, 'limitation': str(exc)[:200]})
        return values

    def save_destination(self, p, data):
        self.admin(p)
        allowed = {'id', 'name', 'kind', 'root', 'mount_root', 'enabled', 'revision', 'max_storage_bytes'}
        if set(data) - allowed or data.get('kind') not in ('local', 'mounted'):
            raise ValueError('destination_type_not_connected')
        root = data.get('root', '')
        if not isinstance(root, str) or not Path(root).is_absolute() or Path(root).is_symlink():
            raise ValueError('invalid_destination')
        # Repository or source directories must not become recursively backed-up storage.
        if self.root.is_relative_to(Path(root).resolve()) or Path(root).resolve().is_relative_to(self.root):
            raise ValueError('recursive_destination')
        value = {k: v for k, v in data.items() if k in allowed}
        value['max_storage_bytes'] = data.get('max_storage_bytes', 20*1024**3)
        if type(value['max_storage_bytes']) is not int or not 1 <= value['max_storage_bytes'] <= 1000*1024**3:
            raise ValueError('invalid_destination_quota')
        value.update(id=data.get('id') or uid(), name=str(data.get('name') or '')[:100], enabled=data.get('enabled', True))
        if type(value['enabled']) is not bool:
            raise ValueError('invalid_destination')
        with self.lock:
            revision = 1
            if data.get('id'):
                old = self.destination(p, data['id'])
                if data.get('revision') != old['revision']:
                    raise ValueError('revision_conflict')
                revision = old['revision'] + 1
            if value['enabled']:
                self.probe_destination(p,value)
            value['revision'] = revision
            self.catalog.put('destination_revision', {**value, 'id': value['id'] + ':' + str(revision)}, p)
            return self.catalog.put('destination', value, p)

    def destination(self, p, id):
        require_principal(p)
        return self.catalog.get('destination', id, p)

    def storage(self, p, id, revision=None):
        dest = (self.catalog.get('destination_revision', id + ':' + str(revision), p)
                if revision is not None else self.destination(p, id))
        if dest['kind'] == 'mounted' and not dest.get('mount_root'):
            raise ValueError('mount_root_required')
        return LocalStorage(dest['root'], mount_root=dest.get('mount_root') if dest['kind'] == 'mounted' else None)

    def probe(self, p, id):
        self.admin(p)
        return self.storage(p, id).probe()

    def probe_destination(self, p, data):
        self.admin(p)
        if data.get('kind') not in ('local','mounted'): raise ValueError('destination_type_not_connected')
        root=data.get('root','')
        if not isinstance(root,str) or not Path(root).is_absolute() or Path(root).is_symlink(): raise ValueError('invalid_destination')
        path=Path(root).resolve()
        if self.root.is_relative_to(path) or path.is_relative_to(self.root): raise ValueError('recursive_destination')
        if data['kind']=='mounted' and not data.get('mount_root'): raise ValueError('destination_not_mounted')
        return LocalStorage(root,mount_root=data.get('mount_root') if data['kind']=='mounted' else None).probe()

    def storage_inventory(self, p):
        self.admin(p)
        roots=set();total=0;errors=[]
        for dest in self.catalog.list('destination_revision',p):
            try:
                if not Path(dest['root']).is_dir(): raise ValueError('destination_unavailable')
                store=LocalStorage(dest['root'],mount_root=dest.get('mount_root'))
                key=str(store.root)
                if key in roots: continue
                roots.add(key)
                total+=sum(path.stat().st_size for path in store.path(owner_key(p)).rglob('*') if path.is_file())
            except (OSError,ValueError) as exc: errors.append(f"{dest.get('name','位置')}：{exc}")
        return {'physical_bytes':total,'errors':errors}

    def save_policy(self, p, data):
        self.admin(p)
        allowed = {'id', 'target_id', 'destination_id', 'enabled', 'revision', 'max_bytes', 'keep_count', 'interval_hours', 'window_start', 'window_end', 'next_run', 'timeout_seconds', 'data_scope', 'keep_daily', 'keep_weekly', 'keep_monthly', 'name', 'target_ids', 'schedule', 'retry', 'coverage_ack'}
        if set(data) - allowed:
            raise ValueError('invalid_policy')
        targets = data.get('target_ids', [data.get('target_id')])
        if not isinstance(targets, list) or not targets or len(targets)>50 or any(not isinstance(t,str) or not t for t in targets) or len(set(targets))!=len(targets):
            raise ValueError('invalid_targets')
        subject = self.subject(p, data)
        previous = self.catalog.get('policy',data['id'],p) if data.get('id') else None
        pausing = previous and data.get('enabled') is False and targets==previous.get('target_ids',[previous['target_id']]) and data.get('data_scope','account')==previous.get('data_scope','account')
        for target in ([] if pausing else targets):
            provider = self.provider(subject, target)
            info = provider.describe(subject)
            if info.get('data_scopes') and subject.data_scope not in info['data_scopes']:
                raise PermissionError('provider_scope_not_supported')
            if info.get('limitation') and not data.get('coverage_ack', False) and 'target_ids' in data:
                raise ValueError('coverage_ack_required')
        self.destination(p, data['destination_id'])
        value = dict(data)
        value.update(target_id=targets[0], name=str(data.get('name') or '备份策略')[:100])
        if 'target_ids' in data: value['target_ids']=targets
        if 'coverage_ack' in data and type(data['coverage_ack']) is not bool:
            raise ValueError('invalid_coverage_ack')
        value['data_scope'] = data.get('data_scope', 'account')
        value.update(id=data.get('id') or uid(), enabled=data.get('enabled', False))
        if type(value['enabled']) is not bool:
            raise ValueError('invalid_policy')
        for key, default, low, high in [('timeout_seconds', 600, 1, 3600), ('max_bytes', 1024**3, 1, 100*1024**3), ('keep_count', 7, 1, 1000), ('keep_daily', 0, 0, 1000), ('keep_weekly', 0, 0, 1000), ('keep_monthly', 0, 0, 1000), ('interval_hours', 0, 0, 24*365), ('window_start', 2, 0, 23), ('window_end', 5, 0, 23)]:
            value[key] = data.get(key, default)
            if type(value[key]) is not int or not low <= value[key] <= high:
                raise ValueError('invalid_policy')
        with self.lock:
            old = self.catalog.get('policy', data['id'], p) if data.get('id') else None
            if old and data.get('revision') != old['revision']:
                raise ValueError('revision_conflict')
            if 'schedule' in data:
                value['schedule'] = normalize_schedule(data['schedule'], time.time())
                same = old and 'schedule' in old and all(value['schedule'][k]==old['schedule'].get(k) for k in value['schedule'] if not k.startswith('next_'))
                if same:
                    value['schedule'].update({k:old['schedule'][k] for k in ('next_full','next_incremental')})
            if 'retry' in data:
                value['retry'] = normalize_retry(data['retry'])
            value['revision'] = old['revision'] + 1 if old else 1
            value['next_run'] = old.get('next_run', time.time()) if old else time.time()
            return self.catalog.put('policy', value, p)

    def request(self, p, policy_id, idempotency_key, reason, *, source_plugin=None, backup_type="full"):
        require_principal(p)
        if reason == 'restore-guard':
            raise ValueError('reserved_backup_reason')
        if not isinstance(idempotency_key, str) or not 1 <= len(idempotency_key) <= 200:
            raise ValueError('idempotency_key_required')
        with self.lock:
            policy = self.catalog.get('policy', policy_id, p)
            if not policy['enabled']:
                raise ValueError('policy_disabled')
            targets = policy.get('target_ids', [policy['target_id']])
            if source_plugin and (len(targets)!=1 or source_plugin != targets[0]):
                raise PermissionError('cross_plugin_backup_forbidden')
            for target in targets:
                self.provider(self.subject(p, policy), target)
            dest = self.destination(p, policy['destination_id'])
            if not dest['enabled']:
                raise ValueError('destination_disabled')
            jobs = self.catalog.list('job', p)
            for job in jobs:
                if job['policy_id'] == policy_id and job['policy_revision'] == policy['revision'] and job['idempotency_key'] == idempotency_key:
                    return job
            for job in jobs:
                if job['policy_id']==policy_id and job['state'] in ('queued','running'):
                    return job
            if backup_type not in ('full','incremental'):
                raise ValueError('invalid_backup_type')
            actual_type = backup_type
            if backup_type=='incremental' and not self.valid_baseline(p,policy,dest):
                actual_type='full'
            if sum(j['state'] in ('queued', 'running') for j in jobs) >= 20:
                raise ValueError('queue_full')
            job = {'id': uid(), 'policy_id': policy_id, 'policy_revision': policy['revision'],
                   'target_id': policy['target_id'], 'destination_id': dest['id'], 'destination_revision': dest['revision'],
                   'idempotency_key': idempotency_key, 'reason': str(reason)[:200], 'source_plugin': source_plugin or 'admin',
                   'state': 'queued', 'requested_at': time.time(), 'rounds': 0, 'error': '',
                   'target_ids':targets, 'requested_type':backup_type, 'backup_type':actual_type,
                   'policy_snapshot':{**policy,'source_names':{target:self.provider(self.subject(p,policy),target).describe(self.subject(p,policy)).get('name',target) for target in targets}}, 'destination_snapshot':dict(dest),
                   'data_subject':describe_subject(self.subject(p,policy)), 'source_results':[], 'point_ids':[]}
            self._principals[(p.tenant_id, p.account_id)] = p
            return self.catalog.put('job', job, p)

    def valid_baseline(self, p, policy, dest):
        points=self.catalog.list('point',p)
        for target in policy.get('target_ids',[policy['target_id']]):
            provider=self.provider(self.subject(p,policy),target)
            current_version=provider.describe(self.subject(p,policy)).get('provider_version',getattr(provider,'provider_version',None))
            compatible=[point for point in points if point['target_id']==target
                and point.get('policy_id')==policy['id'] and point.get('data_subject')==describe_subject(self.subject(p,policy))
                and point['destination_id']==dest['id'] and point['destination_revision']==dest['revision']
                and point.get('policy_targets',[target])==policy.get('target_ids',[policy['target_id']])
                and point.get('provider_version')==current_version and point.get('business_complete',True)]
            if not compatible: return False
            point=max(compatible,key=lambda v:v['created_at'])
            try:
                with tempfile.TemporaryDirectory(prefix='baseline-',dir=self.root) as directory:
                    self._materialize(p,point['id'],Path(directory)/'output',validate_provider=False)
            except (ValueError,OSError):
                return False
        return True

    def cancel_job(self, p, job_id, *, settled=False):
        self.admin(p)
        job=self.catalog.get('job',job_id,p)
        if job['state'] not in ('queued','running'): return job
        self.job_cancellations.setdefault(job_id,threading.Event()).set()
        if job['state']=='queued':
            job.update(state='cancelled',finished_at=time.time(),error='cancelled')
            self.catalog.put('job',job,p)
        elif settled:
            # The serialized worker's previous call has returned. The same
            # lock also prevents a direct threaded caller cleaning live work.
            with self.lock:
                job=self.catalog.get('job',job_id,p)
                if job['state']!='running':return job
                published=None
                if job.get('pending_manifest'):
                    try:published=self.catalog.get('point',Path(job['pending_manifest']).stem,p)
                    except ValueError as exc:
                        if str(exc)!='not_found':raise
                self._cleanup_partial(p,job)
                if published is not None:
                    ids=list(dict.fromkeys([*job.get('point_ids',[]),published['id']]))
                    job.update(point_id=published['id'],point_ids=ids,
                        state='succeeded' if len(ids)==len(job.get('target_ids',[job['target_id']])) else 'partial',error='')
                else:job.update(state='cancelled',error='cancelled')
                job['finished_at']=time.time();self.catalog.put('job',job,p)
        return job

    def job(self, p, id):
        require_principal(p)
        return self.catalog.get('job', id, p)

    def live_principal(self, tenant, account):
        return (self.resolve_principal(tenant, account) if self.resolve_principal
                else self._principals.get((tenant, account)))

    def recheck_authority(self, p, target, policy, *, destination_revision=None):
        live = self.live_principal(p.tenant_id, p.account_id) if self.resolve_principal else p
        if live is None:
            raise PermissionError('backup_authority_revoked')
        self.admin(live)
        self.provider(self.subject(live, policy), target)
        current = self.catalog.get('policy', policy['id'], live)
        if not current['enabled'] or current['revision'] != policy['revision'] or target not in current.get('target_ids',[current['target_id']]):
            raise ValueError('policy_changed')
        destination=self.destination(live,current['destination_id'])
        if not destination['enabled']:
            raise ValueError('destination_disabled')
        if destination_revision is not None and destination['revision']!=destination_revision:
            raise ValueError('destination_changed')
        return live

    def tick(self):
        with self.lock:
            return self._tick_locked()

    def tick_one(self,principal,policy_id):
        with self.lock:
            return self._tick_locked(only=(principal.tenant_id,principal.account_id,policy_id))

    def _tick_locked(self,only=None):
        # Durable schedules require live authority resolution, never cached admin elevation.
        if self.resolve_principal:
            for tenant, account, policy in self.catalog.all('policy'):
                if only is not None and (tenant,account,policy['id'])!=only:continue
                now = time.time()
                if not policy['enabled']: continue
                schedule=policy.get('schedule')
                if schedule:
                    kind=due_plan(schedule,now)
                    if not kind: continue
                    key='schedule:'+str(int(min(schedule[k] for k in ('next_full','next_incremental') if schedule['full_enabled' if k=='next_full' else 'incremental_enabled'])))
                else:
                    hour = time.localtime(now).tm_hour
                    start,end=policy['window_start'],policy['window_end']
                    inside=start<=hour<end if start<end else hour>=start or hour<end
                    if not policy['interval_hours'] or policy['next_run']>now or not inside: continue
                    kind='incremental';key='schedule:'+str(int(policy['next_run']))
                p=self.live_principal(tenant,account)
                if not p: continue
                try:
                    self.admin(p)
                    accepted=self.request(p,policy['id'],key,'定时',backup_type=kind)
                    current=self.catalog.get('policy',policy['id'],p)
                    if current['revision']!=policy['revision'] or accepted['policy_revision']!=policy['revision']:
                        continue
                    if kind=='full' and accepted.get('backup_type')!='full':
                        continue
                    if schedule: policy['schedule']=advance_plan(schedule,now)
                    else: policy['next_run']=now+policy['interval_hours']*3600
                    self.catalog.put('policy',policy,p)
                except (PermissionError,ValueError):
                    continue
        return self.run_next(only=only)

    def run_next(self,only=None):
        if self.cancelled.is_set() or not self.lock.acquire(blocking=False):
            return None
        lease = None
        try:
            lease = (self.root / '.worker.lock').open('a+')
            try:
                fcntl.flock(lease, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return None
            for tenant, account, job in self.catalog.all('job'):
                if only is not None and (tenant,account,job['policy_id'])!=only:continue
                if job['state'] != 'queued' or job.get('retry_at', 0) > time.time():
                    continue
                p = self.live_principal(tenant, account)
                if p is None:
                    if self.resolve_principal:
                        job.update(state='failed', error='backup_authority_revoked', finished_at=time.time())
                        self.catalog.put('job', job, Principal(tenant, account, frozenset()))
                        return job
                    continue
                policy = self.catalog.get('policy', job['policy_id'], p)
                if callable(getattr(self,'on_run_start',None)):self.on_run_start(job)
                job.update(state='running', started_at=time.time(), rounds=job['rounds'] + 1)
                self.catalog.put('job', job, p)
                try:
                    self.admin(p)
                    if not policy['enabled'] or policy['revision'] != job['policy_revision']:
                        raise ValueError('policy_changed')
                    if not self.destination(p, job['destination_id'])['enabled']:
                        raise ValueError('destination_disabled')
                    errors=[]
                    done={v['target_id'] for v in job.get('source_results',[]) if v['state']=='succeeded'}
                    results=[v for v in job.get('source_results',[]) if v['state']=='succeeded']
                    for target in job.get('target_ids',[job['target_id']]):
                        if target in done: continue
                        token=self.job_cancellations.setdefault(job['id'],threading.Event())
                        if token.is_set() or self.cancelled.is_set(): raise ValueError('cancelled')
                        try:
                            provider=self.provider(self.subject(p,policy),target)
                            used=sum(v.get('stats',{}).get('scanned_bytes',0) for v in results)
                            remaining=policy['max_bytes']-used
                            if remaining<=0: raise ValueError('backup_quota_exceeded')
                            remaining_time=policy['timeout_seconds']-(time.time()-job['started_at'])
                            if remaining_time<=0: raise ValueError('backup_timeout')
                            point=self._snapshot(p,provider,{**policy,'max_bytes':remaining,'timeout_seconds':remaining_time},job)
                            results.append({'target_id':target,'state':'succeeded','point_id':point['id'],'stats':point['stats']})
                            try: self.prune(p,{**policy,'target_id':target})
                            except (OSError,ValueError) as cleanup: job['cleanup_error']=str(cleanup)[:200]
                        except Exception as exc:
                            errors.append(exc)
                            results.append({'target_id':target,'state':'failed','error':str(exc)[:200]})
                            self._cleanup_partial(p,job)
                        job['source_results']=results
                        self.catalog.put('job',job,p)
                    job['point_ids']=[v['point_id'] for v in results if v['state']=='succeeded']
                    if job['point_ids']: job['point_id']=job['point_ids'][0]
                    job['stats']={k:sum(v.get('stats',{}).get(k,0) for v in results) for k in ('scanned_bytes','new_bytes','new_blocks','reused_blocks')}
                    job.update(state='partial' if errors and job['point_ids'] else 'failed' if errors else 'succeeded',error='; '.join(str(e)[:200] for e in errors)[:200])
                    delays=[retry_delay(policy.get('retry'),e,job['rounds']) for e in errors]
                    if errors and all(delay is not None for delay in delays) and not token.is_set() and not self.cancelled.is_set():
                        job.update(state='queued',retry_at=time.time()+max(delays))
                    if token.is_set() or self.cancelled.is_set(): job.update(state='cancelled',error='cancelled')
                except Exception as exc:
                    try: self._cleanup_partial(p,job)
                    except (OSError,ValueError) as cleanup: job['cleanup_error']=str(cleanup)[:200]
                    stopped=self.cancelled.is_set() or self.job_cancellations.get(job['id'],threading.Event()).is_set()
                    job.update(state='cancelled' if stopped else 'failed',error=str(exc)[:200])
                job['finished_at'] = time.time()
                self.catalog.put('job', job, p)
                return job
            return None
        finally:
            if lease:
                lease.close()
            self.lock.release()

    def _snapshot(self, p, provider, policy, job):
        storage = self.storage(p, job['destination_id'], job['destination_revision'])
        namespace = owner_key(p)
        dest_config = self.catalog.get('destination_revision', job['destination_id'] + ':' + str(job['destination_revision']), p)
        limit = min(dest_config.get('max_storage_bytes', 20*1024**3), self.destination(p, job['destination_id']).get('max_storage_bytes', 20*1024**3))
        used = sum(path.stat().st_size for path in storage.path(namespace).rglob('*') if path.is_file())
        def put(key, raw):
            nonlocal used
            if used + len(raw) > limit:
                raise ValueError('destination_quota_exceeded')
            storage.put(key, raw)
            used += len(raw)
        point_id = uid()
        stats = {'scanned_bytes': 0, 'new_blocks': 0, 'reused_blocks': 0, 'new_bytes': 0}
        entries = []
        token=self.job_cancellations.setdefault(job['id'],threading.Event())
        service_cancelled=self.cancelled
        class Cancellation:
            def is_set(self): return token.is_set() or service_cancelled.is_set()
        cancellation=Cancellation()
        budget = BackupBudget(policy.get('max_bytes', 1024**3), policy.get('timeout_seconds', 600), cancellation)
        with tempfile.TemporaryDirectory(prefix='snapshot-', dir=self.root) as directory:
            root = Path(directory)
            bounded = getattr(provider, 'protection_snapshot_with_limits', None) if job.get('reason') == 'restore-guard' else None
            bounded = bounded or getattr(provider, 'snapshot_with_limits', None)
            subject = self.subject(p, policy)
            snapshot = bounded(subject, root, budget) if bounded else provider.snapshot(subject, root)
            budget.check()
            for name in snapshot.get('files', []):
                path = root / name
                if not path.resolve().is_relative_to(root) or path.is_symlink() or not path.is_file():
                    raise ValueError('invalid_snapshot_file')
            if not snapshot.get('files') or sum((root / name).stat().st_size for name in snapshot['files']) > policy['max_bytes']:
                raise ValueError('backup_quota_exceeded')
            for name in snapshot['files']:
                rel = PurePosixPath(name)
                path = root / name
                if rel.is_absolute() or '..' in rel.parts or path.is_symlink() or not path.resolve().is_relative_to(root) or not path.is_file():
                    raise ValueError('invalid_snapshot_file')
                file_stats = path.stat()
                blocks = []
                with path.open('rb') as f:
                    while raw := f.read(BLOCK_SIZE):
                        budget.check(stats['scanned_bytes'])
                        if cancellation.is_set():
                            raise ValueError('cancelled')
                        stats['scanned_bytes'] += len(raw)
                        if stats['scanned_bytes'] > policy['max_bytes']:
                            raise ValueError('backup_quota_exceeded')
                        sha = digest(raw)
                        key = namespace + '/blocks/' + sha + '.block'
                        if storage.exists(key):
                            decoded = self.cipher.decrypt(storage.read(key), namespace + ':' + sha)
                            if digest(decoded) != sha:
                                raise ValueError('block_corrupt')
                            stats['reused_blocks'] += 1
                        else:
                            encoded = self.cipher.encrypt(raw, namespace + ':' + sha)
                            job.setdefault('new_keys', []).append(key)
                            self.catalog.put('job', job, p)
                            put(key, encoded)
                            decoded = self.cipher.decrypt(storage.read(key), namespace + ':' + sha)
                            if decoded != raw:
                                raise ValueError('block_corrupt')
                            stats['new_blocks'] += 1
                            stats['new_bytes'] += len(encoded)
                        blocks.append({'sha256': sha, 'size': len(raw)})
                after = path.stat()
                if (after.st_size, after.st_mtime_ns) != (file_stats.st_size, file_stats.st_mtime_ns):
                    raise ValueError('snapshot_changed')
                entries.append({'name': name, 'size': file_stats.st_size, 'blocks': blocks})
        point = {'id': point_id, 'schema_version': 1, 'target_id': provider.target_id,
                 'data_subject': describe_subject(self.subject(p, policy)), 'executed_by': {'tenant_id': p.tenant_id, 'account_id': p.account_id},
                 'policy_id': policy['id'], 'policy_targets':policy.get('target_ids',[policy['target_id']]), 'backup_type':job.get('backup_type','full'), 'provider_version': snapshot['provider_version'], 'scope': snapshot['scope'], 'source_revision': snapshot['revision'],
                 'destination_id': job['destination_id'], 'destination_revision': job['destination_revision'],
                 'destination': {k: v for k, v in self.catalog.get('destination_revision', job['destination_id'] + ':' + str(job['destination_revision']), p).items() if k != 'id'},
                 'protected': job.get('reason') == 'restore-guard',
                 'business_complete': snapshot.get('business_complete', True), 'missing_originals': snapshot.get('missing_originals', []),
                 'owner_key': namespace, 'created_at': time.time(), 'files': entries, 'stats': stats, 'verified': True, 'restore_verified': False}
        key = namespace + '/points/' + point_id + '.manifest'
        budget.check(stats['scanned_bytes'])
        encoded = self.cipher.encrypt(encode(point).encode(), namespace + ':manifest:' + point_id)
        if cancellation.is_set():
            raise ValueError('cancelled')
        self.recheck_authority(p, provider.target_id, policy, destination_revision=job['destination_revision'])
        job['pending_manifest'] = key
        self.catalog.put('job', job, p)
        put(key, encoded)
        if self.cipher.decrypt(storage.read(key), namespace + ':manifest:' + point_id) != encode(point).encode():
            raise ValueError('manifest_corrupt')
        if cancellation.is_set(): raise ValueError('cancelled')
        result = self.catalog.put('point', point, p)
        job.pop('new_keys', None)
        job.pop('pending_manifest', None)
        return result

    def _cleanup_partial(self, p, job):
        keys = job.get('new_keys', [])
        if not keys and not job.get('pending_manifest'):
            return
        if job.get('pending_manifest'):
            point_id = Path(job['pending_manifest']).stem
            try:
                self.catalog.get('point', point_id, p)
            except ValueError as exc:
                if str(exc) != 'not_found':
                    raise
            else:
                job.pop('new_keys', None)
                job.pop('pending_manifest', None)
                return
        storage = self.storage(p, job['destination_id'], job['destination_revision'])
        namespace = owner_key(p)
        referenced = set()
        # Read every published manifest, including a point not indexed after a crash.
        for path in storage.path(namespace + '/points').glob('*.manifest'):
            point_id = path.stem
            if namespace + '/points/' + path.name == job.get('pending_manifest'):
                continue
            value = json.loads(self.cipher.decrypt(storage.read(namespace + '/points/' + path.name), namespace + ':manifest:' + point_id))
            if value.get('owner_key') != namespace:
                raise ValueError('manifest_corrupt')
            referenced.update(namespace + '/blocks/' + b['sha256'] + '.block' for f in value['files'] for b in f['blocks'])
        if job.get('pending_manifest'):
            storage.delete(job['pending_manifest'])
        for key in keys:
            if key not in referenced:
                storage.delete(key)
        job.pop('new_keys', None)
        job.pop('pending_manifest', None)

    def retention_view(self, p):
        self.admin(p)
        points = self.catalog.list('point', p)
        labels = {point['id']: ['protected' if point.get('protected') else 'historical'] for point in points}
        for policy in self.catalog.list('policy', p):
            try:
                subject = describe_subject(self.subject(p, policy))
            except PermissionError:
                continue
            for target in policy.get('target_ids',[policy['target_id']]):
                group = scoped_points(points, {**policy,'target_id':target}, subject)
                selected = retention_labels(group, policy)
                for point in group:
                    if not point.get('protected') and point.get('verified', True) and point.get('business_complete', True):
                        labels[point['id']] = selected.get(point['id'], ['pending_cleanup'])
        return labels

    def prune(self, p, policy):
        """Calendar selection; block GC still proves ALL live references first."""
        namespace = owner_key(p)
        points = self.catalog.list('point', p)
        own = scoped_points(points, policy, describe_subject(self.subject(p, policy)))
        selected = retention_labels(own, policy)
        expired = [x for x in own if x['id'] not in selected and not x.get('protected')
                   and x.get('verified', True) and x.get('business_complete', True)]
        if not expired:
            return
        surviving = [x for x in points if x not in expired]
        referenced = {}
        # Missing historical storage aborts cleanup, never assumes zero references.
        for point in surviving:
            storage = self.storage(p, point['destination_id'], point['destination_revision'])
            key = namespace + '/points/' + point['id'] + '.manifest'
            original = json.loads(self.cipher.decrypt(storage.read(key), namespace + ':manifest:' + point['id']))
            if original != point:
                raise ValueError('manifest_corrupt')
            referenced.setdefault(str(storage.root), set()).update(block['sha256'] for entry in point['files'] for block in entry['blocks'])
        # Published manifests can outlive a crash before catalog insertion. Their
        # references are authoritative even when this catalog has not reindexed.
        all_stores = {}
        for point in points:
            store = self.storage(p, point['destination_id'], point['destination_revision'])
            all_stores[str(store.root)] = store
        expired_ids = {point['id'] for point in expired}
        for root, store in all_stores.items():
            for path in store.path(namespace + '/points').glob('*.manifest'):
                point_id = path.stem
                if point_id in expired_ids:
                    continue
                if store.exists(namespace + '/points/' + point_id + '.deleted'):
                    deleted = self.cipher.decrypt(store.read(namespace + '/points/' + point_id + '.deleted'), namespace + ':deleted:' + point_id)
                    if deleted != point_id.encode():
                        raise ValueError('manifest_corrupt')
                    continue
                saved = json.loads(self.cipher.decrypt(store.read(namespace + '/points/' + path.name), namespace + ':manifest:' + point_id))
                if saved.get('id') != point_id or saved.get('owner_key') != namespace or saved.get('schema_version') != 1:
                    raise ValueError('manifest_corrupt')
                referenced.setdefault(root, set()).update(block['sha256'] for entry in saved['files'] for block in entry['blocks'])
        for point in expired:
            storage = self.storage(p, point['destination_id'], point['destination_revision'])
            prefix = namespace + '/points/' + point['id']
            # Durable tombstone prevents catalog reconstruction reviving an expired point.
            storage.put(prefix + '.deleted', self.cipher.encrypt(point['id'].encode(), namespace + ':deleted:' + point['id']))
            self.catalog.delete('point', point['id'], p)
            storage.delete(prefix + '.manifest')
            for entry in point['files']:
                for block in entry['blocks']:
                    sha = block['sha256']
                    if sha not in referenced.get(str(storage.root), set()):
                        storage.delete(namespace + '/blocks/' + sha + '.block')

    def materialize(self, p, point_id, destination):
        with self.lock, (self.root / '.worker.lock').open('a+') as lease:
            try:
                fcntl.flock(lease, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise ValueError('backup_worker_busy') from None
            result = self._materialize(p, point_id, destination)
            self.catalog.put('trial', {'id': point_id, 'verified_at': time.time(), 'result': result}, p)
            return result

    def export_verified(self, p, point_id, destination):
        self.admin(p)
        with self.lock, (self.root / '.worker.lock').open('a+') as lease:
            try:
                fcntl.flock(lease, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise ValueError('backup_worker_busy') from None
            return self._materialize(p, point_id, destination, validate_provider=False)

    def _materialize(self, p, point_id, destination, *, validate_provider=True):
        require_principal(p)
        point = self.catalog.get('point', point_id, p)
        subject = self.subject(p, point)
        namespace = owner_key(p)
        storage = self.storage(p, point['destination_id'], point['destination_revision'])
        manifest = json.loads(self.cipher.decrypt(storage.read(namespace + '/points/' + point_id + '.manifest'), namespace + ':manifest:' + point_id))
        if manifest != point or manifest['owner_key'] != namespace or manifest['schema_version'] != 1:
            raise ValueError('manifest_corrupt')
        destination = Path(destination).absolute()
        if destination.exists() or destination.is_symlink():
            raise ValueError('restore_destination_exists')
        destination.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix='restore-', dir=destination.parent) as directory:
            root = Path(directory)
            for entry in manifest['files']:
                path = root / entry['name']
                if not path.resolve().is_relative_to(root) or Path(entry['name']).is_absolute():
                    raise ValueError('invalid_snapshot_file')
                path.parent.mkdir(parents=True, exist_ok=True)
                size = 0
                with path.open('xb') as output:
                    for block in entry['blocks']:
                        sha = block['sha256']
                        raw = self.cipher.decrypt(storage.read(namespace + '/blocks/' + sha + '.block'), namespace + ':' + sha)
                        if digest(raw) != sha or len(raw) != block['size']:
                            raise ValueError('block_corrupt')
                        output.write(raw)
                        size += len(raw)
                if size != entry['size']:
                    raise ValueError('block_corrupt')
            validation = self.provider(subject, point['target_id']).validate_restore(subject, root, point) if validate_provider else {'ok': True, 'switch_supported': False}
            shutil.copytree(root, destination)
        return {'ok': True, 'point_id': point_id, 'files': len(point['files']), 'stage': 'isolated_restore_verified' if validate_provider else 'verified_export', **validation}

    @staticmethod
    def restore_revision(provider, subject):
        read = getattr(provider, 'restore_revision', None) or provider.current_revision
        return read(subject)

    def prepare_restore(self, p, point_id, *, guard_policy_id=None):
        self.admin(p)
        with self.lock:
            point = self.catalog.get('point', point_id, p)
            if point.get('business_complete') is False:
                raise ValueError('restore_point_incomplete')
            subject = self.subject(p, point)
            provider = self.provider(subject, point['target_id'])
            policy = self.catalog.get('policy', guard_policy_id or point['policy_id'], p)
            if describe_subject(self.subject(p, policy)) != describe_subject(subject):
                raise ValueError('restore_guard_scope_mismatch')
            self.recheck_authority(p, point['target_id'], policy)
            if not provider.describe(subject).get('supports_restore'):
                raise ValueError('restore_switch_not_supported')
            with tempfile.TemporaryDirectory(prefix='preview-', dir=self.root) as directory:
                validation = self.materialize(p, point_id, Path(directory) / 'output')
            ticket = {'id': uid(), 'point_id': point_id, 'target_id': point['target_id'], 'state': 'ready',
                      'guard_policy_id': policy['id'], 'guard_policy_revision': policy['revision'],
                      'expected_revision': self.restore_revision(provider, subject), 'expires_at': time.time() + 900,
                      'scope': point['scope'], 'data_subject': describe_subject(subject), 'tables': validation.get('tables', []), 'confirmation': point_id}
            return self.catalog.put('restore_ticket', ticket, p)

    def confirm_restore(self, p, ticket_id, confirmation):
        self.admin(p)
        with self.lock, (self.root / '.worker.lock').open('a+') as lease:
            try:
                fcntl.flock(lease, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise ValueError('backup_worker_busy') from None
            ticket = self.catalog.get('restore_ticket', ticket_id, p)
            if ticket['state'] != 'ready':
                raise ValueError('restore_ticket_used')
            if ticket['expires_at'] < time.time():
                raise ValueError('restore_ticket_expired')
            if confirmation != ticket['point_id']:
                raise ValueError('restore_confirmation_required')
            live = self.live_principal(p.tenant_id, p.account_id) if self.resolve_principal else p
            if live is None:
                raise PermissionError('backup_authority_revoked')
            self.admin(live)
            point = self.catalog.get('point', ticket['point_id'], live)
            subject = self.subject(live, point)
            provider = self.provider(subject, ticket['target_id'])
            if self.restore_revision(provider, subject) != ticket['expected_revision']:
                raise ValueError('revision_conflict')
            policy = self.catalog.get('policy', ticket['guard_policy_id'], live)
            if policy['revision'] != ticket['guard_policy_revision'] or point['target_id'] not in policy.get('target_ids',[policy['target_id']]):
                raise ValueError('policy_changed')
            if describe_subject(self.subject(live, policy)) != describe_subject(subject):
                raise ValueError('restore_guard_scope_mismatch')
            dest = self.destination(live, policy['destination_id'])
            if not policy['enabled'] or not dest['enabled']:
                raise ValueError('restore_guard_policy_disabled')
            with tempfile.TemporaryDirectory(prefix='switch-', dir=self.root) as directory:
                staged = Path(directory) / 'output'
                self._materialize(live, point['id'], staged)
                job = {'id': uid(), 'policy_id': policy['id'], 'policy_revision': policy['revision'],
                       'target_id': point['target_id'], 'destination_id': dest['id'], 'destination_revision': dest['revision'],
                       'state': 'running', 'reason': 'restore-guard', 'source_plugin': 'admin',
                       'requested_at': time.time(), 'started_at': time.time(), 'rounds': 1, 'error': ''}
                self.catalog.put('job', job, live)
                try:
                    guard = self._snapshot(live, provider, policy, job)
                    if guard['source_revision'] != ticket['expected_revision']:
                        raise ValueError('revision_conflict')
                    # Consume before switching. A process crash cannot replay a destructive action.
                    ticket.update(state='used', guard_point_id=guard['id'])
                    self.catalog.put('restore_ticket', ticket, live)
                    live = self.recheck_authority(live, ticket['target_id'], policy)
                    result = provider.restore(self.subject(live, point), staged, ticket['expected_revision'])
                    if not result.get('ok'):
                        raise ValueError('restore_verification_failed')
                    job.update(state='succeeded', point_id=guard['id'], stats=guard['stats'])
                    return {**result, 'guard_point_id': guard['id'], 'point_id': point['id']}
                except Exception as exc:
                    job.update(state='failed', error=str(exc)[:200])
                    self._cleanup_partial(live, job)
                    raise
                finally:
                    job['finished_at'] = time.time()
                    self.catalog.put('job', job, live)

    def reindex(self, p, destination_id):
        """Rebuild encrypted point indices only; never restore grants or schedules."""
        self.admin(p)
        with self.lock, (self.root / '.worker.lock').open('a+') as lease:
            try:
                fcntl.flock(lease, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise ValueError('backup_worker_busy') from None
            storage = self.storage(p, destination_id)
            namespace = owner_key(p)
            recovered = 0
            for path in storage.path(namespace + '/points').glob('*.manifest'):
                point_id = path.stem
                if storage.exists(namespace + '/points/' + point_id + '.deleted'):
                    continue
                point = json.loads(self.cipher.decrypt(storage.read(namespace + '/points/' + path.name), namespace + ':manifest:' + point_id))
                if point.get('owner_key') != namespace or point.get('id') != point_id or point.get('schema_version') != 1:
                    raise ValueError('manifest_corrupt')
                dest = point.get('destination', {})
                if dest.get('kind') not in ('local', 'mounted') or Path(dest.get('root', '')).resolve() != storage.root:
                    raise ValueError('destination_version_mismatch')
                for entry in point['files']:
                    if PurePosixPath(entry['name']).is_absolute() or '..' in PurePosixPath(entry['name']).parts:
                        raise ValueError('manifest_corrupt')
                    size = 0
                    for block in entry['blocks']:
                        sha = block['sha256']
                        raw = self.cipher.decrypt(storage.read(namespace + '/blocks/' + sha + '.block'), namespace + ':' + sha)
                        if digest(raw) != sha or len(raw) != block['size']:
                            raise ValueError('block_corrupt')
                        size += len(raw)
                    if size != entry['size']:
                        raise ValueError('block_corrupt')
                original_id = point['destination_id']
                version_id = original_id + ':' + str(point['destination_revision'])
                try:
                    current = self.catalog.get('destination_revision', version_id, p)
                    if current['root'] != dest['root'] or current['kind'] != dest['kind']:
                        raise ValueError('destination_version_mismatch')
                except ValueError as exc:
                    if str(exc) != 'not_found':
                        raise
                    self.catalog.put('destination_revision', {**dest, 'id': version_id, 'enabled': False}, p)
                try:
                    self.destination(p, original_id)
                except ValueError as exc:
                    if str(exc) != 'not_found':
                        raise
                    self.catalog.put('destination', {**dest, 'id': original_id, 'enabled': False}, p)
                self.catalog.put('point', point, p)
                recovered += 1
            return {'ok': True, 'recovered': recovered, 'schedules_restored': False}
