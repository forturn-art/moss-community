"""Platform-only short maintenance transactions, never normal login sessions.

Callers supply identities resolved by trusted platform adapters. No plugin owns
this database; unknown dispatches stay unknown across restart and are not replayed.
"""
from contextlib import contextmanager, closing
import hashlib
import hmac
import json
from pathlib import Path
import re
import secrets
import sqlite3
import time
import threading

BINDING_FIELDS = frozenset({"project_id", "identity_instance", "host_id", "data_id"})
SUBJECT_FIELDS = frozenset({"tenant_id", "account_id", "client_id", "conversation"})
ACTION_KINDS = frozenset({"observe", "snapshot", "preview", "apply", "public_surface",
                          "backup", "stop", "start", "restore", "finish"})
TOKEN_PREFIX = "dsh-maint.v1."
_DIGEST = re.compile(r"[a-f0-9]{64}")
_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,159}")
# Captured while this trusted module is loaded, never from an HTTP parameter.
_START_COMPLETION_CORE = Path(__file__).resolve()
_START_COMPLETION_CORE_SHA = hashlib.sha256(_START_COMPLETION_CORE.read_bytes()).hexdigest()
_TRANSIENT_AUTH = frozenset({'_using_tail', '_using_start_completion', '_using_task', '_using_finish_takeover'})


def _start_completion_sha(value):
    return type(value) is str and _DIGEST.fullmatch(value) is not None


def canonical(value, limit=65536):
    """Canonical bounded JSON rejects floats, duplicate semantic types and NaN."""
    def check(item):
        if item is None or type(item) in (str, int, bool):
            return
        if type(item) is list:
            for child in item:check(child)
        elif type(item) is dict and all(type(k) is str for k in item):
            for child in item.values():check(child)
        else:raise ValueError("maintenance_invalid_json")
    check(value)
    raw = json.dumps(value, sort_keys=True, separators=(",", ":"),
                     ensure_ascii=False, allow_nan=False).encode()
    if len(raw)>limit:raise ValueError("maintenance_payload_too_large")
    return raw


def digest(value):
    return hashlib.sha256(value if isinstance(value, bytes) else value.encode()).hexdigest()


def validate_subject(subject):
    if type(subject) is not dict or set(subject)!=SUBJECT_FIELDS:
        raise ValueError("maintenance_invalid_subject")
    for field,value in subject.items():
        if type(value) is not str or not value.strip():
            raise ValueError("maintenance_invalid_subject")
        if field=="conversation":valid=len(value)<=500
        elif field=="client_id":valid=re.fullmatch(r"[A-Za-z0-9_-]{1,200}",value)
        else:valid=_NAME.fullmatch(value)
        if not valid:raise ValueError("maintenance_invalid_subject")
    return dict(subject)


def _web_sha(value):
    return digest(canonical(value, 524288))


def _web_path(value):
    return (type(value) is str and 1 <= len(value) <= 4096 and '\x00' not in value
            and value.startswith('/') and not {'..', '.'}.intersection(value.split('/')))


def _web_reference(value):
    if (type(value) is not dict or set(value) != {'path', 'sha256'}
            or not _web_path(value['path']) or type(value['sha256']) is not str
            or not _DIGEST.fullmatch(value['sha256'])):
        raise ValueError('maintenance_web_reference_invalid')


def _web_build(value):
    keys = {'build_id', 'frontend', 'compatibility'}
    if (type(value) is not dict or set(value) != keys or type(value['build_id']) is not str
            or not re.fullmatch('[A-Za-z0-9][A-Za-z0-9_.-]{0,127}', value['build_id'])
            or type(value['compatibility']) is not dict or set(value['compatibility']) != {'api', 'drafts'}
            or any(type(v) is not int or v != 1 for v in value['compatibility'].values())):
        raise ValueError('maintenance_web_build_invalid')
    front = value['frontend']
    if (type(front) is not dict or set(front) != {'path', 'files', 'index_sha256'}
            or not _web_path(front['path']) or type(front['files']) is not dict
            or not 1 <= len(front['files']) <= 10000
            or not {'index.html', 'build-manifest.json'} <= set(front['files'])
            or front['index_sha256'] != front['files']['index.html']):
        raise ValueError('maintenance_web_inventory_invalid')
    for name, sha in front['files'].items():
        if (type(name) is not str or not name or len(name) > 4096 or name.startswith('/')
                or '\\' in name or '\x00' in name or any(p in {'', '.', '..'} for p in name.split('/'))
                or type(sha) is not str or not _DIGEST.fullmatch(sha)):
            raise ValueError('maintenance_web_inventory_invalid')


def validate_web_request(body, image=None):
    if (type(body) is not dict or set(body) != {'schema', 'base_revision', 'expected_owner_sha256',
            'backend', 'sdk', 'target', 'retention_seconds'}
            or body['schema'] != 'dsh-web-selection-request/v1'
            or type(body['base_revision']) is not int or not 1 <= body['base_revision'] < 2**53 - 1
            or type(body['expected_owner_sha256']) is not str or not _DIGEST.fullmatch(body['expected_owner_sha256'])
            or type(body['retention_seconds']) is not int or body['retention_seconds'] != 0):
        raise ValueError('maintenance_web_request_invalid')
    for key in ('backend', 'sdk'): _web_reference(body[key])
    if image is not None and body['sdk']['sha256'] != image['sdk']:
        raise ValueError('maintenance_web_sdk_changed')
    _web_build(body['target'])
    canonical(body)
    return body


def _web_selection(value, body):
    if (type(value) is not dict or set(value) != {'schema', 'revision', 'backend', 'sdk', 'current', 'retained'}
            or value['schema'] != 'dsh-web-selection/v1' or type(value['revision']) is not int
            or not 1 <= value['revision'] <= 2**53 - 1
            or any(value[k] != body[k] for k in ('backend', 'sdk'))
            or value['retained'] != []):
        raise ValueError('maintenance_web_selection_invalid')
    _web_build(value['current'])


def validate_web_preview(body, preview):
    validate_web_request(body)
    if (type(preview) is not dict or set(preview) != {'schema', 'request', 'target_sha256',
            'selection_before', 'selection_before_sha256', 'preview_id', 'expected_revision', 'expires_at'}
            or preview['schema'] != 'dsh-web-selection-preview/v1' or preview['request'] != body
            or preview['target_sha256'] != _web_sha(body['target'])
            or preview['selection_before_sha256'] != _web_sha(preview['selection_before'])
            or type(preview['preview_id']) is not str or not re.fullmatch('[a-f0-9]{32}', preview['preview_id'])
            or type(preview['expected_revision']) is not int or preview['expected_revision'] != body['base_revision']
            or type(preview['expires_at']) is not int or preview['expires_at'] < 300):
        raise ValueError('maintenance_web_preview_invalid')
    before = preview['selection_before']
    _web_selection(before, body)
    if before['revision'] != body['base_revision']: raise ValueError('maintenance_web_preview_invalid')
    if before['current']['build_id'] == body['target']['build_id'] and before['current'] != body['target']:
        raise ValueError('maintenance_web_build_conflict')
    return preview


def validate_web_result(body, preview, result):
    validate_web_preview(body, preview)
    if (type(result) is not dict or set(result) != {'schema', 'owner_sha256', 'selection', 'committed_at',
            'target_sha256', 'selection_sha256', 'changed'}
            or result['schema'] != 'dsh-web-selection-result/v1' or type(result['changed']) is not bool
            or type(result['committed_at']) is not int
            or not preview['expires_at'] - 300 <= result['committed_at'] < preview['expires_at']
            or type(result['owner_sha256']) is not str or not _DIGEST.fullmatch(result['owner_sha256'])
            or result['target_sha256'] != preview['target_sha256']
            or result['selection_sha256'] != _web_sha(result['selection'])):
        raise ValueError('maintenance_web_result_invalid')
    before = preview['selection_before']; target = body['target']
    expected = json.loads(canonical(before, 524288))
    changed = before['current'] != target
    if changed:
        expected.update(revision=before['revision'] + 1, current=target, retained=[])
    _web_selection(result['selection'], body)
    if (result['selection'] != expected or result['changed'] != changed
            or (result['owner_sha256'] == body['expected_owner_sha256']) != (not changed)):
        raise ValueError('maintenance_web_result_changed')
    return result


def web_plan_request(plan):
    if not any(a['parameters'].get('operation', '').startswith('web.selection.')
               for a in plan['actions'] if type(a['parameters'].get('operation', '')) is str): return None
    if (len(plan['actions']) != 2 or [a['kind'] for a in plan['actions']] != ['preview', 'apply']
            or any(image != plan['base'] for image in [plan['target'], *plan['restore']])):
        raise ValueError('maintenance_web_plan_invalid')
    first, last = plan['actions']; params = first['parameters']; apply = last['parameters']
    if (set(params) != {'operation', 'body'} or params['operation'] != 'web.selection.preview'
            or set(apply) != {'operation', 'body'} or apply['operation'] != 'web.selection.apply'
            or apply['body'] != {'preview_from': first['id']}):
        raise ValueError('maintenance_web_plan_invalid')
    return validate_web_request(params['body'], plan['base'])


def validate_plan(plan, binding):
    fields=BINDING_FIELDS | {"task", "base", "target", "restore", "actions", "duration_seconds"}
    if type(plan) is not dict or set(plan)-{'receiver_transition','installed_basis_promotion'}!=fields:
        raise ValueError("maintenance_invalid_plan")
    if any(plan[k]!=binding[k] for k in BINDING_FIELDS):
        raise ValueError("maintenance_target_mismatch")
    task=plan["task"]
    if (type(task) is not dict or set(task)!={"id","generation"} or
            type(task["id"]) is not str or not re.fullmatch(r"TASK-[0-9]{6}",task["id"]) or
            type(task["generation"]) is not int or task["generation"]<1):
        raise ValueError("maintenance_invalid_task")
    images=[plan["base"],plan["target"]]
    if type(plan["restore"]) is not list or not 1<=len(plan["restore"])<=8:
        raise ValueError("maintenance_invalid_restore")
    images+=plan["restore"]
    for image in images:
        if (type(image) is not dict or set(image)!={"source","sdk","native","catalog","capability"} or
                image["capability"]!="dsh-maintenance.v1" or
                any(type(image[k]) is not str or not _DIGEST.fullmatch(image[k])
                    for k in ("source","sdk","native","catalog"))):
            raise ValueError("maintenance_invalid_image")
    if type(plan["duration_seconds"]) is not int or not 1<=plan["duration_seconds"]<=1800:
        raise ValueError("maintenance_invalid_duration")
    if type(plan["actions"]) is not list or not 1<=len(plan["actions"])<=100:
        raise ValueError("maintenance_invalid_actions")
    identifiers=set()
    for action in plan["actions"]:
        if (type(action) is not dict or set(action)!={"id","kind","parameters"} or
                type(action["id"]) is not str or not _NAME.fullmatch(action["id"]) or
                action["id"] in identifiers or action["kind"] not in ACTION_KINDS or
                type(action["parameters"]) is not dict):
            raise ValueError("maintenance_invalid_action")
        identifiers.add(action["id"])
    web_plan_request(plan)
    validate_cold_plan(plan)
    if 'receiver_transition' in plan:
        value=plan['receiver_transition']
        if (not cold_plan(plan) or 'recovery_from' in plan['actions'][0]['parameters'] or
                type(value) is not dict or set(value)!={'schema','installation_sha256','baseline_sha256',
                    'receiver_id','package_sha256','selection_sha256','before','after'} or
                value['schema']!='dsh-maintenance-receiver-transition/v1' or
                type(value['receiver_id']) is not str or not re.fullmatch('[a-z][a-z0-9_-]{0,63}',value['receiver_id']) or
                any(type(value[k]) is not str or not _DIGEST.fullmatch(value[k]) for k in
                    ('installation_sha256','baseline_sha256','package_sha256','selection_sha256'))):
            raise ValueError('maintenance_receiver_transition_invalid')
        for name,image in [('before',plan['base']),('after',plan['target'])]:
            item=value[name]
            if (type(item) is not dict or set(item)!={'sdk_sha256','artifact_sha256'} or
                    item['sdk_sha256']!=image['sdk'] or type(item['artifact_sha256']) is not str or
                    not _DIGEST.fullmatch(item['artifact_sha256'])):
                raise ValueError('maintenance_receiver_transition_invalid')
        if plan['base']['sdk']==plan['target']['sdk'] or any(i['sdk']!=plan['base']['sdk'] for i in plan['restore']):
            raise ValueError('maintenance_receiver_transition_sdk_required')
    if 'installed_basis_promotion' in plan:
        value=plan['installed_basis_promotion']
        if (not cold_plan(plan) or 'recovery_from' in plan['actions'][0]['parameters'] or
                type(value) is not dict or set(value)!={'schema','previous_basis_sha256','target_image','fixed_inputs_sha256','acceptance_contract'} or
                value['schema']!='dsh-installed-basis-promotion/v1' or value['target_image']!=plan['target'] or
                value['acceptance_contract']!='dsh-full-installation-acceptance/v1' or
                any(type(value[k]) is not str or not _DIGEST.fullmatch(value[k]) for k in ('previous_basis_sha256','fixed_inputs_sha256'))):
            raise ValueError('maintenance_installed_basis_promotion_invalid')
    return json.loads(canonical(plan))



def cold_plan(plan):
    return any(a['kind'] in {'stop','start','restore'} for a in plan['actions'])


def validate_cold_plan(plan):
    """Versioned finite graph; restoration is a sealed conditional branch."""
    if not cold_plan(plan):return
    actions=plan['actions']
    graph=['observe','public_surface','backup','stop','apply','start','restore','finish']
    recovery='recovery_from' in actions[0]['parameters']
    if recovery:graph=['observe','restore','finish']
    if [a['kind'] for a in actions]!=graph:
        raise ValueError('maintenance_cold_graph_invalid')
    context=actions[0]['parameters']
    if (set(context)!=({'schema','instance','job','runtime_id','processes','executor','preservation_sha256'}|({'recovery_from'} if recovery else set())) or
            context['schema']!='dsh-maintenance-cold-context/v1' or context['instance']!='dev-8000' or
            type(context['job']) is not str or not re.fullmatch(r'gui/[0-9]+/com\.dsh\.serve-dev',context['job']) or
            type(context['runtime_id']) is not str or not re.fullmatch(r'[a-f0-9]{8}(-[a-f0-9]{4}){3}-[a-f0-9]{12}',context['runtime_id']) or
            type(context['executor']) is not dict or set(context['executor'])!={'normal','canonical','bundle'} or
            any(type(v) is not str or not _DIGEST.fullmatch(v) for v in context['executor'].values()) or
            type(context['preservation_sha256']) is not str or not _DIGEST.fullmatch(context['preservation_sha256']) or
            type(context['processes']) is not list or not 1<=len(context['processes'])<=350):
        raise ValueError('maintenance_cold_context_invalid')
    if recovery:
        origin=context['recovery_from']
        if (type(origin) is not dict or set(origin)!={'request_id','plan_digest','stop_anchor','stop_receipt_sha256'} or
                type(origin['request_id']) is not str or not re.fullmatch('[a-f0-9]{32}',origin['request_id']) or
                any(type(origin[k]) is not str or not _DIGEST.fullmatch(origin[k])
                    for k in ('plan_digest','stop_anchor','stop_receipt_sha256'))):
            raise ValueError('maintenance_cold_recovery_reference_invalid')
    pids=set()
    for process in context['processes']:
        if (type(process) is not dict or set(process)!={'pid','ppid','birth','command_sha256'} or
                type(process['pid']) is not int or process['pid']<=1 or process['pid'] in pids or
                type(process['ppid']) is not int or process['ppid']<0 or
                type(process['birth']) is not str or not 1<=len(process['birth'])<=100 or
                type(process['command_sha256']) is not str or not _DIGEST.fullmatch(process['command_sha256'])):
            raise ValueError('maintenance_cold_process_identity_invalid')
        pids.add(process['pid'])
    reference=digest(canonical(context))
    for action in actions[1:]:
        parameters=action['parameters'];kind=action['kind']
        expected={'context_sha256'}|({'image'} if kind in {'apply','start','restore'} else set())
        if set(parameters)!=expected or parameters['context_sha256']!=reference:
            raise ValueError('maintenance_cold_context_changed')
        if kind in {'apply','start'} and parameters['image']!=plan['target']:
            raise ValueError('maintenance_cold_target_changed')
        if kind=='restore' and parameters['image'] not in plan['restore']:
            raise ValueError('maintenance_cold_restore_changed')


def executor_begin_mac(key,binding,token,plan_digest,action):
    if type(key) is not bytes or len(key)!=32:
        raise ValueError('maintenance_executor_proof_invalid')
    value={'domain':'DSH_MAINTENANCE_EXECUTOR_BEGIN_V1','audience':binding,
        'token_digest':digest(token),'plan_digest':plan_digest,'action':action}
    return hmac.new(key,canonical(value),hashlib.sha256).hexdigest()


def target_state_mac(key,value,*,response=False):
    """Fixed target-state wire contract, shared with the trusted external loader."""
    if type(key) is not bytes or len(key)!=32:raise ValueError('maintenance_executor_proof_invalid')
    domain=b'DSH_MAINTENANCE_TARGET_STATE_RESPONSE_V1\0' if response else b'DSH_MAINTENANCE_TARGET_STATE_REQUEST_V1\0'
    return hmac.new(key,domain+canonical(value,16384),hashlib.sha256).hexdigest()


def executor_rejoin_mac(key,binding,token,plan_digest,operation_id,result):
    if type(key) is not bytes or len(key)!=32:raise ValueError('maintenance_executor_proof_invalid')
    value={'domain':'DSH_MAINTENANCE_EXECUTOR_REJOIN_V1','audience':binding,
        'token_digest':digest(token),'plan_digest':plan_digest,'operation_id':operation_id,'result':result}
    return hmac.new(key,canonical(value,524544),hashlib.sha256).hexdigest()


def read_executor_key(path,binding):
    """Trusted local platform/external loader only; never exposed over HTTP.

    This shares the existing same-OS-user filesystem trust. It is not process
    attestation or isolation from an arbitrary same-user file-reading tool.
    """
    import stat
    path=Path(path)
    if (not path.is_absolute() or any(p.is_symlink() for p in (path,*path.parents)) or
            not path.is_file() or stat.S_IMODE(path.stat().st_mode)&0o077):
        raise PermissionError("maintenance_fixed_executor_store_required")
    db=sqlite3.connect(path.as_uri()+"?mode=ro",uri=True,timeout=.25)
    try:
        row=db.execute("SELECT body FROM maintenance_binding WHERE singleton=1").fetchone()
        if row is None or json.loads(row[0])!=binding:
            raise PermissionError("maintenance_executor_target_mismatch")
        row=db.execute("SELECT secret FROM maintenance_executor_key WHERE singleton=1").fetchone()
        if row is None or type(row[0]) is not bytes or len(row[0])!=32:
            raise PermissionError("maintenance_executor_not_bootstrapped")
        return row[0]
    finally:db.close()


def executor_mac(key,binding,token,plan_digest,operation_id,result,success):
    if type(key) is not bytes or len(key)!=32 or type(success) is not bool:
        raise ValueError("maintenance_executor_proof_invalid")
    value={"domain":"DSH_MAINTENANCE_EXECUTOR_RESULT_V1","audience":binding,
        "token_digest":digest(token),"plan_digest":plan_digest,"operation_id":operation_id,
        "result":result,"success":success}
    return hmac.new(key,canonical(value,1048576),hashlib.sha256).hexdigest()


def executor_seal_mac(key,binding,token,plan_digest):
    if type(key) is not bytes or len(key)!=32:
        raise ValueError('maintenance_executor_proof_invalid')
    value={'domain':'DSH_MAINTENANCE_EXECUTOR_SEAL_V1','audience':binding,
        'token_digest':digest(token),'plan_digest':plan_digest}
    return hmac.new(key,canonical(value),hashlib.sha256).hexdigest()


class MaintenanceAuthority:
    """Durable, online authority for a single fixed target identity realm.

    live_subject(subject, task) checks real account/grant/current formal claim;
    live_session(digest, subject) checks the confirming normal session. Neither
    callback may accept request-provided authentication sources. audit_ready
    proves the original durable pre-effect channel; revocation needs only this
    database's durable transaction and records its own pending audit fact.
    """
    def __init__(self,path,binding,*,live_subject,live_session,audit_prepare,audit_ready,audit_queue,clock=time.time,preparation_reader=None,receiver_policy=None):
        if type(binding) is not dict or set(binding)!=BINDING_FIELDS or any(
                type(v) is not str or not v or len(v)>500 for v in binding.values()):
            raise ValueError("maintenance_binding_required")
        self.path=Path(path);self.binding=dict(binding)
        self.live_subject=live_subject;self.live_session=live_session
        if any(not callable(v) for v in (live_subject,live_session,audit_prepare,audit_ready,audit_queue,clock)):
            raise ValueError("maintenance_trusted_supplies_required")
        self.audit_prepare=audit_prepare;self.audit_ready=audit_ready
        self.audit_queue=audit_queue;self.clock=clock
        self.preparation_reader=preparation_reader
        self.receiver_policy=receiver_policy
        self._start_completion_api_source = None
        self._preparation_lock=threading.BoundedSemaphore(1)
        self._preparation_recent={}
        if any(p.is_symlink() for p in (self.path,*self.path.parents)):
            raise ValueError("maintenance_unsafe_store")
        self.path.parent.mkdir(parents=True,exist_ok=True)
        with self._transaction() as db:
            db.execute("CREATE TABLE IF NOT EXISTS maintenance_requests(id TEXT PRIMARY KEY, body TEXT NOT NULL)")
            db.execute("CREATE UNIQUE INDEX IF NOT EXISTS maintenance_token ON maintenance_requests(json_extract(body, '$.token_digest')) WHERE json_extract(body, '$.token_digest') IS NOT NULL")
            db.execute("CREATE TABLE IF NOT EXISTS maintenance_audit_outbox(sequence INTEGER PRIMARY KEY AUTOINCREMENT, event_id TEXT UNIQUE NOT NULL, body TEXT NOT NULL, delivered_at INTEGER)")
            db.execute("CREATE TABLE IF NOT EXISTS maintenance_receipts(request_id TEXT NOT NULL,operation_id TEXT NOT NULL,body TEXT NOT NULL,PRIMARY KEY(request_id,operation_id))")
            db.execute("CREATE TABLE IF NOT EXISTS maintenance_binding(singleton INTEGER PRIMARY KEY CHECK(singleton=1), body TEXT NOT NULL)")
            db.execute("CREATE TABLE IF NOT EXISTS maintenance_target(singleton INTEGER PRIMARY KEY CHECK(singleton=1),body TEXT NOT NULL)")
            db.execute("INSERT OR IGNORE INTO maintenance_target VALUES(1,?)",(canonical({'phase':'online','lease':None,'revision':0}).decode(),))
            raw=canonical(self.binding).decode()
            old=db.execute("SELECT body FROM maintenance_binding WHERE singleton=1").fetchone()
            if old and old[0]!=raw:raise ValueError("maintenance_binding_changed")
            db.execute("INSERT OR IGNORE INTO maintenance_binding VALUES(1,?)",(raw,))
        self.path.chmod(0o600)

    @contextmanager
    def _transaction(self,check=None):
        db=sqlite3.connect(self.path,timeout=2,isolation_level=None)
        try:
            db.execute("PRAGMA synchronous=FULL")
            db.execute("BEGIN IMMEDIATE")
            yield db
            if check is not None:check()
            db.commit()
        except BaseException:
            db.rollback();raise
        finally:db.close()

    @staticmethod
    def _get(db,identifier):
        row=db.execute("SELECT body FROM maintenance_requests WHERE id=?",(identifier,)).fetchone()
        if not row:raise PermissionError("maintenance_not_found")
        return json.loads(row[0])

    @staticmethod
    def _save(db,row):
        db.execute("INSERT INTO maintenance_requests VALUES(?,?) ON CONFLICT(id) DO UPDATE SET body=excluded.body",
                   (row["id"],canonical({k:v for k,v in row.items() if k not in _TRANSIENT_AUTH},1048576).decode()))

    def _fact(self,db,row,action,operation_id=""):
        event_id=secrets.token_hex(16)
        actor=row['finish_takeover'] if row.get('_using_finish_takeover') else {
            'subject':row['subject'],'task':row['plan']['task']}
        fact={"event_id":event_id,"action":"maintenance."+action,"object_id":row["id"],
              **actor['subject'],"task_id":actor['task']['id'],"plan_digest":row["plan_digest"],
              "operation_id":operation_id,"occurred_at":int(self.clock())}
        db.execute("INSERT INTO maintenance_audit_outbox(event_id,body) VALUES(?,?)",
                   (event_id,canonical(fact).decode()))
        self.audit_queue(db,fact)

    @staticmethod
    def _owner(row,actor,admin=False):
        if (type(actor) is not dict or
                (actor.get("account_id"),actor.get("tenant_id")) !=
                (row["subject"]["account_id"],row["subject"]["tenant_id"]) or
                (admin and "platform:admin" not in actor.get("permissions",[]))):
            raise PermissionError("maintenance_owner_required")

    def _live(self,row,*,session=True):
        if row.get('_using_finish_takeover'):
            grant=row['finish_takeover']
            binding=self.live_subject(grant['subject'],grant['task'])
            if not binding or binding!=grant['subject_binding']:
                raise PermissionError('maintenance_finish_takeover_claim_changed')
            return binding
        binding=self.live_subject(row["subject"],row["plan"]["task"])
        if not binding or ("subject_binding" in row and row["subject_binding"]!=binding):
            raise PermissionError("maintenance_subject_expired")
        # The approved task and its current claim are the execution authority.
        # A separate administrator login/short maintenance grant is not needed.
        return binding

    def preparation(self,subject,task):
        """Read one fixed bundle; never issue a lease or execution credential."""
        subject=validate_subject(subject)
        if (type(task) is not dict or set(task)!={'id','generation'} or
                type(task['id']) is not str or not re.fullmatch(r'TASK-[0-9]{6}',task['id']) or
                type(task['generation']) is not int or task['generation']<1):
            raise ValueError('maintenance_invalid_task')
        if not callable(self.preparation_reader):
            raise PermissionError('maintenance_preparation_not_installed')
        if not self._preparation_lock.acquire(blocking=False):
            raise PermissionError('maintenance_preparation_busy')
        try:
            now=int(self.clock());marker=digest(canonical(subject))
            self._preparation_recent={k:v for k,v in self._preparation_recent.items() if now-v<300}
            if (marker in self._preparation_recent and now-self._preparation_recent[marker]<1 or
                    marker not in self._preparation_recent and len(self._preparation_recent)>=128):
                raise PermissionError('maintenance_preparation_rate_limited')
            self._preparation_recent[marker]=now
            binding=self.live_subject(subject,task)
            if not binding:raise PermissionError('maintenance_subject_expired')
            value=self.preparation_reader(subject,dict(task))
            if type(value) is not dict or value.get('schema')!='dsh-maintenance-preparation-value/v1':
                raise PermissionError('maintenance_preparation_invalid')
            receipt={'schema':'dsh-maintenance-preparation/v1','binding':self.binding,
                'subject':subject,'task':dict(task),'subject_binding':binding,
                'observed_at':now,'value':value}
            fingerprint=digest(canonical(receipt,1048576))
            def recheck():
                if (not 0<=self.clock()-now<5 or self.live_subject(subject,task)!=binding):
                    raise PermissionError('maintenance_preparation_subject_changed')
            recheck()
            with self._transaction(check=recheck) as db:
                event_id=secrets.token_hex(16)
                fact={'schema':'dsh-maintenance-prepared-fact/v1','event_id':event_id,
                    'action':'maintenance.prepared','object_id':event_id,**subject,
                    'task_id':task['id'],'preparation_digest':fingerprint,
                    'operation_id':'','occurred_at':int(self.clock())}
                db.execute('INSERT INTO maintenance_audit_outbox(event_id,body) VALUES(?,?)',
                    (event_id,canonical(fact).decode()))
                self.audit_queue(db,fact)
            return {**receipt,'digest':fingerprint}
        finally:self._preparation_lock.release()

    def request(self,subject,plan,challenge):
        subject=validate_subject(subject);plan=validate_plan(plan,self.binding)
        if type(challenge) is not str or not _DIGEST.fullmatch(challenge):
            raise ValueError("maintenance_invalid_challenge")
        token=TOKEN_PREFIX+secrets.token_urlsafe(32)
        row={"id":secrets.token_hex(16),"subject":subject,"plan":plan,
             "plan_digest":digest(canonical(plan)),"challenge":challenge,
             "state":"active","request_deadline":int(self.clock()),
             "token_digest":digest(token),"expires_at":0,
             "operations":{},"cursor":0}
        row["subject_binding"]=self._live(row,session=False)
        with self._transaction() as db:
            if 'receiver_transition' in plan:
                if self.receiver_policy is None:raise PermissionError('maintenance_receiver_transition_not_supported')
                # Task authorization replaces browser confirmation. Preserve
                # its existing exact receiver record in the same transaction.
                self.receiver_policy.approve(db,row)
            if cold_plan(plan) and 'recovery_from' in plan['actions'][0]['parameters']:
                self._recovery_gate(db,row)
                row['recovery_only']=True
            self._save(db,row);self._fact(db,row,"requested")
        # The opaque handle selects this transaction; every use rechecks the
        # live task claim. expires_at is retained only for old file formats.
        return {**self._public(row),'token':token,'task_authorized':True}

    @staticmethod
    def _public(row):
        keys=("id","subject","plan","plan_digest","state","request_deadline",
              "exchange_deadline","expires_at","operations")
        result={k:row[k] for k in keys if k in row}
        if 'start_completion' in row:
            result['start_completion']=MaintenanceAuthority._start_completion_public(row)
        if 'start_completion_history' in row:
            result['start_completion_history']=[{
                'child':{**MaintenanceAuthority._start_completion_public({'id':row['id'],'start_completion':v['child']}),
                    'state':'superseded'},'previous_state':v['child']['state'],
                'invalidated_at':v['invalidated_at'],'reason':v['reason']}
                for v in row['start_completion_history']]
        return result

    def status(self,identifier,subject):
        with self._transaction() as db:row=self._get(db,identifier)
        subject=validate_subject(subject)
        if row.get('finish_takeover',{}).get('subject')==subject:
            row['_using_finish_takeover']=True
        elif row['subject']!=subject:raise PermissionError('maintenance_not_found')
        self._live(row,session=False)
        result=self._public(row)
        if self._cold_stop_failure_scope(row,'stop-211'):
            result['stop_failure_exit']='dsh-maintenance-stop-failure/v1'
        return result

    def _finish_takeover_scope(self,db,row,grant):
        target=self._target(db)
        actions={a['kind']:a for a in row['plan']['actions']}
        subject=grant['subject']
        if (any(subject[k]!=row['subject'][k] for k in ('tenant_id','account_id')) or
                row['state'] not in {'active','closing'} or row.get('recovery_only') is not True or
                not {'start','restore','finish'}<=actions.keys() or not cold_plan(row['plan']) or
                any(target.get(k)!=grant[k] for k in ('image','runtime_id','revision')) or
                target.get('phase')!='rejoin_pending' or target.get('lease')!=row['id']):
            raise PermissionError('maintenance_finish_takeover_scope_changed')
        start,restore=(self._receipt(db,row,actions[k]['id']) for k in ('start','restore'))
        if (start.get('state')!='failed' or restore.get('state')!='succeeded' or
                restore['result'].get('image')!=target['image'] or restore['result'].get('runtime_id')!=target['runtime_id'] or
                digest(canonical(restore,524544))!=grant['restore_receipt_sha256'] or
                any(v['state']=='running' and k!=actions['finish']['id'] for k,v in row['operations'].items())):
            raise PermissionError('maintenance_finish_takeover_restore_changed')

    def issue_finish_takeover(self,identifier,subject,task,plan_digest,runtime_id):
        subject=validate_subject(subject)
        if (type(task) is not dict or set(task)!={'id','generation'} or
                type(task['id']) is not str or not re.fullmatch(r'TASK-[0-9]{6}',task['id']) or
                type(task['generation']) is not int or task['generation']<1):
            raise PermissionError('maintenance_finish_takeover_scope_changed')
        binding=self.live_subject(subject,task)
        if not binding:raise PermissionError('maintenance_finish_takeover_claim_changed')
        token=TOKEN_PREFIX+secrets.token_urlsafe(32)
        with self._transaction() as db:
            row=self._get(db,identifier);target=self._target(db)
            previous=row.get('finish_takeover')
            finish=row['operations'].get(row['plan']['actions'][-1]['id'])
            if (row['plan_digest']!=plan_digest or target.get('runtime_id')!=runtime_id or
                    row['state'] not in {'active','closing'} or
                    finish is not None and finish.get('state')!='succeeded' or
                    previous is not None and previous['subject']==subject and previous['task']==task or
                    len(row.get('finish_takeover_history',[]))>=32):
                raise PermissionError('maintenance_finish_takeover_not_pending')
            restore=next((a['id'] for a in row['plan']['actions'] if a['kind']=='restore'),None)
            grant={'subject':subject,'task':task,'subject_binding':binding,'token_digest':digest(token),
                'image':target['image'],'runtime_id':runtime_id,'revision':target['revision'],
                'restore_receipt_sha256':digest(canonical(self._receipt(db,row,restore),524544))}
            self._finish_takeover_scope(db,row,grant)
            if previous is not None:
                row.setdefault('finish_takeover_history',[]).append({k:previous[k] for k in ('subject','task')})
            row.update(finish_takeover=grant,_using_finish_takeover=True)
            self._live(row,session=False);self._save(db,row)
            self._fact(db,row,'finish_takeover_issued',row['plan']['actions'][-1]['id'])
        return {'token':token,'id':identifier,'plan_digest':plan_digest,'expires_at':row['expires_at']}

    def review(self,identifier,actor,session_digest):
        if type(session_digest) is not str or not _DIGEST.fullmatch(session_digest):
            raise PermissionError("maintenance_source_session_required")
        with self._transaction() as db:
            row=self._get(db,identifier)
            self._owner(row,actor,admin=row["state"]=="pending")
            if row["state"]=="pending" and self.clock()>=row["request_deadline"]:
                raise PermissionError("maintenance_request_expired")
            if row["state"]=="pending":self._live(row,session=False)
            if not self.live_session(session_digest,row["subject"]):
                raise PermissionError("maintenance_source_session_expired")
            csrf=secrets.token_urlsafe(32)
            row.update(csrf_digest=digest(csrf),csrf_session=session_digest)
            self._save(db,row)
        return {**self._public(row),"csrf_token":csrf}

    def _audit_preflight(self,load,phase,action=None):
        """Resolve trusted state, then perform network/ACK work outside writes.

        audit_prepare may probe and deliver a fact from this same SQLite source.
        audit_ready must only validate that evidence locally inside the commit.
        Neither callback nor its evidence is selected by an HTTP caller.
        """
        with closing(sqlite3.connect(self.path.resolve().as_uri()+"?mode=ro",uri=True,timeout=2)) as db:
            row=load(db)
        snapshot=digest(canonical(row,1048576))
        if phase=="begin" and action["id"] in row["operations"]:
            return snapshot,None
        if cold_plan(row['plan']):
            with closing(sqlite3.connect(self.path.resolve().as_uri()+"?mode=ro",uri=True,timeout=2)) as db:
                recovery='recovery_from' in row['plan']['actions'][0]['parameters']
                if recovery:self._recovery_gate(db,row)
                if phase=='begin':self._cold_gate(db,row,action)
                if (phase in {'recovery_confirm','recovery_exchange'} or (recovery and phase in {'confirm','exchange'}) or
                        phase=='begin' and (action['kind'] in {'apply','start','restore'} or recovery and action['kind']=='observe')):
                    return snapshot,self._cold_offline(db,row,action),'offline'
        evidence=self.audit_prepare({k:v for k,v in row.items() if k not in _TRANSIENT_AUTH},phase,
            None if action is None else json.loads(canonical(action)))
        return snapshot,evidence

    def _audit_accept(self,row,prepared,phase,action=None,db=None):
        if digest(canonical(row,1048576))!=prepared[0]:
            raise PermissionError("maintenance_plan_changed_during_preflight")
        if len(prepared)==3 and prepared[2]=='offline':
            def offline_validate():
                if db is None or self._cold_offline(db,row,action)!=prepared[1]:
                    raise PermissionError('maintenance_cold_anchor_changed')
            offline_validate();row['audit_evidence']=prepared[1]
            return offline_validate
        context=canonical({k:v for k,v in row.items() if k not in _TRANSIENT_AUTH},1048576)
        evidence=canonical(prepared[1],16384)
        action_context=None if action is None else canonical(action)
        def validate():
            validated=self.audit_ready(json.loads(evidence),json.loads(context),phase,
                None if action_context is None else json.loads(action_context))
            if type(validated) is not dict:
                raise ValueError("maintenance_audit_evidence_required")
            return canonical(validated,16384)
        accepted=validate()
        row["audit_evidence"]=json.loads(accepted)
        def recheck():
            if validate()!=accepted:
                raise PermissionError("maintenance_audit_evidence_changed")
        return recheck

    def _audit_commit(self,row,deadline,recheck):
        self._deadline(row,deadline)
        if recheck is not None:recheck()
        self._deadline(row,deadline)

    def _confirm_candidate(self,db,identifier,actor,session_digest,csrf):
        row=self._get(db,identifier);self._owner(row,actor,admin=True)
        if (row["state"]!="pending" or self.clock()>=row["request_deadline"] or
                row.get("csrf_session")!=session_digest or type(csrf) is not str or
                not hmac.compare_digest(row.get("csrf_digest",""),digest(csrf))):
            raise PermissionError("maintenance_confirmation_invalid")
        self._live(row,session=False)
        if not self.live_session(session_digest,row["subject"]):
            raise PermissionError("maintenance_source_session_expired")
        self._deadline(row,"request_deadline")
        return row

    def confirm(self,identifier,actor,session_digest,csrf):
        load=lambda db:self._confirm_candidate(db,identifier,actor,session_digest,csrf)
        prepared=self._audit_preflight(load,"confirm")
        recheck=None
        with self._transaction(check=lambda:self._audit_commit(row,"request_deadline",recheck)) as db:
            row=load(db)
            recheck=self._audit_accept(row,prepared,"confirm",db=db)
            self._deadline(row,"request_deadline")
            row.update(state="approved",session_digest=session_digest,
                       exchange_deadline=int(self.clock())+120)
            row.pop("csrf_digest",None);row.pop("csrf_session",None)
            if 'receiver_transition' in row['plan']:
                if self.receiver_policy is None:raise PermissionError('maintenance_receiver_transition_not_supported')
                self.receiver_policy.approve(db,row)
            self._save(db,row);self._fact(db,row,"approved")
        return self._public(row)

    def _exchange_candidate(self,db,identifier,subject,verifier):
        row=self._get(db,identifier)
        if (row["state"]!="approved" or self.clock()>=row["exchange_deadline"] or
                row["subject"]!=validate_subject(subject) or
                type(verifier) is not str or not 40<=len(verifier)<=100 or
                not hmac.compare_digest(row["challenge"],digest(verifier))):
            raise PermissionError("maintenance_exchange_invalid")
        self._live(row);self._deadline(row,"exchange_deadline")
        return row

    def exchange(self,identifier,subject,verifier):
        load=lambda db:self._exchange_candidate(db,identifier,subject,verifier)
        prepared=self._audit_preflight(load,"exchange")
        recheck=None
        with self._transaction(check=lambda:self._audit_commit(row,"exchange_deadline",recheck)) as db:
            row=load(db)
            recheck=self._audit_accept(row,prepared,"exchange",db=db)
            self._deadline(row,"exchange_deadline")
            token=TOKEN_PREFIX+secrets.token_urlsafe(32)
            row.update(state="active",token_digest=digest(token),
                       expires_at=int(self.clock())+row["plan"]["duration_seconds"])
            self._save(db,row);self._fact(db,row,"issued")
        return {"token":token,"id":row["id"],"plan_digest":row["plan_digest"],"expires_at":row["expires_at"]}

    def _tail_scope(self,db,row):
        target=self._target(db);tail=row.get('recovery_tail')
        if (not cold_plan(row['plan']) or row.get('recovery_only') is not True or
                row['state'] not in {'active','closing','completed'} or not tail or
                target['lease']!=row['id'] or target['phase'] not in {'stopped','rejoin_pending'}):
            raise PermissionError('maintenance_recovery_tail_scope_changed')
        op=row['operations'].get(tail['operation_id'])
        action=next((a for a in row['plan']['actions'] if a['id']==tail['operation_id']),None)
        if (not action or action['kind']!='restore' or action['parameters']['image']!=tail['old_image'] or
                tail['old_image'] not in row['plan']['restore'] or not op or
                op['state'] not in {'running','succeeded'} or
                any(v['state']=='running' and k not in {tail['operation_id'],row['plan']['actions'][-1]['id']}
                    for k,v in row['operations'].items()) or
                target['phase']=='rejoin_pending' and (target.get('image')!=tail['old_image'] or
                    target.get('runtime_id')!=tail['runtime_id'])):
            raise PermissionError('maintenance_recovery_tail_scope_changed')

    def request_recovery_tail(self,identifier,subject,*,plan_digest,challenge,current_executor,operation_id,old_image,runtime_id):
        subject=validate_subject(subject)
        if (type(challenge) is not str or not _DIGEST.fullmatch(challenge) or
                type(current_executor) is not dict or set(current_executor)!={'normal','operator','core','canonical','bundle'} or
                any(type(v) is not str or not _DIGEST.fullmatch(v) for v in current_executor.values()) or
                type(runtime_id) is not str or not re.fullmatch(r'[a-f0-9]{8}(-[a-f0-9]{4}){3}-[a-f0-9]{12}',runtime_id)):
            raise ValueError('maintenance_recovery_tail_invalid')
        with self._transaction() as db:
            row=self._get(db,identifier)
            if (row['subject']!=subject or row['plan_digest']!=plan_digest or 'recovery_tail' in row or 'start_completion' in row or
                    not cold_plan(row['plan']) or row.get('recovery_only') is not True or
                    self.clock()<row.get('expires_at',2**63) or
                    runtime_id==row['plan']['actions'][0]['parameters']['runtime_id'] or
                    not any(a['kind']=='start' and row['operations'].get(a['id'],{}).get('state')=='failed'
                            for a in row['plan']['actions'])):
                raise PermissionError('maintenance_recovery_tail_not_permitted')
            row['recovery_tail']={'id':secrets.token_hex(16),'state':'pending','challenge':challenge,
                'request_deadline':int(self.clock())+600,'current_executor':current_executor,
                'operation_id':operation_id,'old_image':old_image,'runtime_id':runtime_id}
            self._live(row,session=False);self._tail_scope(db,row)
            if self._target(db)['phase']!='stopped':raise PermissionError('maintenance_recovery_tail_already_rejoined')
            self._cold_offline(db,row,None)
            self._save(db,row);self._fact(db,row,'recovery_tail_requested',operation_id)
        return self._tail_public(row)

    @staticmethod
    def _tail_public(row):
        tail=row['recovery_tail']
        return {'id':tail['id'],'request_id':row['id'],'plan':row['plan'],'plan_digest':row['plan_digest'],
            'subject':row['subject'],'duration_seconds':900,
            **{k:tail[k] for k in ('state','request_deadline','exchange_deadline','expires_at','current_executor',
                'operation_id','old_image','runtime_id') if k in tail}}

    def _tail_row(self,db,identifier):
        value=db.execute("SELECT body FROM maintenance_requests WHERE json_extract(body,'$.recovery_tail.id')=?",(identifier,)).fetchone()
        if not value:raise PermissionError('maintenance_not_found')
        return json.loads(value[0])

    def review_recovery_tail(self,identifier,actor,session_digest):
        with self._transaction() as db:
            row=self._tail_row(db,identifier);self._owner(row,actor,admin=True)
            if not self.live_session(session_digest,row['subject']):raise PermissionError('maintenance_source_session_expired')
            self._live(row,session=False)
            tail=row['recovery_tail'];csrf=secrets.token_urlsafe(32)
            tail.update(csrf_digest=digest(csrf),csrf_session=session_digest)
            self._save(db,row)
        return {**self._tail_public(row),'csrf_token':csrf}

    def _tail_confirmation(self,row,actor,session_digest,csrf):
        self._owner(row,actor,admin=True);tail=row['recovery_tail']
        if (type(csrf) is not str or tail.get('csrf_session')!=session_digest or
                not hmac.compare_digest(tail.get('csrf_digest',''),digest(csrf)) or
                not self.live_session(session_digest,row['subject'])):
            raise PermissionError('maintenance_confirmation_invalid')
        self._live(row,session=False)

    def confirm_recovery_tail(self,identifier,actor,session_digest,csrf):
        def load(db):
            row=self._tail_row(db,identifier);self._tail_confirmation(row,actor,session_digest,csrf)
            tail=row['recovery_tail']
            if tail['state']!='pending' or self.clock()>=tail['request_deadline']:
                raise PermissionError('maintenance_recovery_tail_expired')
            self._tail_scope(db,row);return row
        prepared=self._audit_preflight(load,'recovery_confirm');recheck=None
        with self._transaction(check=lambda:self._audit_commit(row,'tail_request_deadline',recheck)) as db:
            row=load(db);recheck=self._audit_accept(row,prepared,'recovery_confirm',db=db)
            tail=row['recovery_tail'];tail.update(state='approved',session_digest=session_digest,
                expires_at=int(self.clock())+900,exchange_deadline=int(self.clock())+120)
            tail.pop('csrf_digest',None);tail.pop('csrf_session',None)
            self._save(db,row);self._fact(db,row,'recovery_tail_approved',tail['operation_id'])
        return self._tail_public(row)

    def exchange_recovery_tail(self,identifier,subject,verifier):
        def load(db):
            row=self._tail_row(db,identifier);tail=row['recovery_tail']
            if (row['subject']!=validate_subject(subject) or tail['state']!='approved' or
                    self.clock()>=min(tail['exchange_deadline'],tail['expires_at']) or
                    type(verifier) is not str or not 40<=len(verifier)<=100 or
                    not hmac.compare_digest(tail['challenge'],digest(verifier))):
                raise PermissionError('maintenance_exchange_invalid')
            row['_using_tail']=True;self._live(row);self._tail_scope(db,row);return row
        prepared=self._audit_preflight(load,'recovery_exchange');recheck=None
        with self._transaction(check=lambda:self._audit_commit(row,'tail_exchange_deadline',recheck)) as db:
            row=load(db);recheck=self._audit_accept(row,prepared,'recovery_exchange',db=db)
            token=TOKEN_PREFIX+secrets.token_urlsafe(32);tail=row['recovery_tail']
            tail.update(state='active',token_digest=digest(token),superseded_token_digest=row.pop('token_digest'))
            self._save(db,row);self._fact(db,row,'recovery_tail_issued',tail['operation_id'])
        return {'id':row['id'],'token':token,'plan_digest':row['plan_digest'],'expires_at':tail['expires_at']}

    def revoke_recovery_tail(self,identifier,actor,session_digest,csrf):
        with self._transaction() as db:
            row=self._tail_row(db,identifier);self._tail_confirmation(row,actor,session_digest,csrf)
            row['recovery_tail']['state']='revoked';self._save(db,row)
            self._fact(db,row,'recovery_tail_revoked',row['recovery_tail']['operation_id'])
        return self._tail_public(row)

    def register_start_completion_api(self, source, loaded_sha256):
        """Trusted mount-time supply only; no endpoint can select this source."""
        source = Path(source).resolve()
        if (not _start_completion_sha(loaded_sha256) or source.is_symlink() or not source.is_file() or
                hashlib.sha256(source.read_bytes()).hexdigest() != loaded_sha256):
            raise PermissionError('maintenance_start_completion_api_source_invalid')
        value = {'path': str(source), 'sha256': loaded_sha256}
        if self._start_completion_api_source not in (None, value):
            raise PermissionError('maintenance_start_completion_api_source_changed')
        self._start_completion_api_source = value

    def start_completion_sources(self):
        sources = {'core': {'path': str(_START_COMPLETION_CORE), 'sha256': _START_COMPLETION_CORE_SHA},
            'api': self._start_completion_api_source}
        if sources['api'] is None:
            raise PermissionError('maintenance_start_completion_api_not_loaded')
        for value in sources.values():
            path = Path(value['path'])
            if path.is_symlink() or hashlib.sha256(path.read_bytes()).hexdigest() != value['sha256']:
                raise PermissionError('maintenance_start_completion_loaded_source_changed')
        return json.loads(canonical(sources))

    def _start_completion_scope(self, db, row, *, initial=False):
        child = row.get('start_completion'); target = self._target(db)
        if not child: raise PermissionError('maintenance_start_completion_required')
        contract = child['contract']; body = contract['body']; oid = body['operation_id']
        history=row.get('start_completion_history',[])
        if 'supersedes' in contract:
            if (len(history)!=1 or contract['supersedes']!={'id':history[0]['child']['id'],
                    'contract_digest':history[0]['child']['contract_digest']} or
                    digest(canonical(history[0]['child']['contract']))!=history[0]['child']['contract_digest'] or
                    history[0]['reason']!='finite_start_completion_renewal'):
                raise PermissionError('maintenance_start_completion_history_changed')
        elif history:
            raise PermissionError('maintenance_start_completion_history_changed')
        finish = row['plan']['actions'][-1]['id']; op = row['operations'].get(oid, {})
        if (digest(canonical(contract)) != child['contract_digest'] or
                self.start_completion_sources() != contract['authority_sources'] or
                row['state'] not in {'active', 'closing', 'completed'} or row.get('recovery_only') or
                row.get('recovery_tail') or row['plan_digest'] != contract['plan_digest'] or
                row.get('expires_at') != contract['original_expires_at'] or
                row['subject'] != contract['subject'] or row['plan']['task'] != contract['task'] or
                row['plan']['actions'][0]['parameters']['executor'] != contract['original_context_executor'] or
                any(v['state'] == 'running' and k not in {oid, finish} for k,v in row['operations'].items()) or
                any(row['operations'].get(a['id'], {}).get('state') != 'succeeded'
                    for a in row['plan']['actions'] if a['kind'] in {'stop', 'apply'}) or
                op.get('state') not in {'running', 'succeeded'}):
            raise PermissionError('maintenance_start_completion_scope_changed')
        for kind, expected in contract['receipts'].items():
            action = next(a for a in row['plan']['actions'] if a['kind'] == kind)
            if digest(canonical(self._receipt(db, row, action['id']),524544)) != expected:
                raise PermissionError('maintenance_start_completion_receipt_changed')
        if op['state'] == 'running':
            original = {k:v for k,v in op.items() if k not in {'rejoin', 'target_revision'}}
            if original != {k:v for k,v in contract['start_operation'].items() if k != 'target_revision'}:
                raise PermissionError('maintenance_start_completion_operation_changed')
        if initial and (target != contract['stopped_target'] or op != contract['start_operation'] or
                op.get('target_revision') != target['revision'] or
                target['phase'] != 'stopped'):
            raise PermissionError('maintenance_start_completion_initial_changed')
        if row.get('audit_finalization'):
            if target['phase'] != 'online' or target['lease'] is not None:
                raise PermissionError('maintenance_start_completion_scope_changed')
        elif (target['lease'] != row['id'] or target['phase'] not in {'stopped', 'rejoin_pending'} or
                target.get('stop_anchor') != contract['stopped_target']['stop_anchor'] or
                target.get('stop_receipt_sha256') != contract['stopped_target']['stop_receipt_sha256'] or
                target['phase'] == 'rejoin_pending' and
                any(target.get(k) != body['target'][k] for k in ('image', 'runtime_id'))):
            raise PermissionError('maintenance_start_completion_target_changed')
        revision = contract['stopped_target']['revision'] + (
            2 if op['state']=='succeeded' else 1 if 'rejoin' in op else 0) + bool(row.get('audit_finalization'))
        if target['revision'] != revision:
            raise PermissionError('maintenance_start_completion_target_revision_changed')

    def request_start_completion(self, identifier, subject, *, plan_digest, challenge, body):
        subject = validate_subject(subject)
        if (not _start_completion_sha(challenge) or type(body) is not dict or set(body) !=
                {'schema','original_executor','current_executor','operation_id','target','references'} or
                body['schema'] != 'dsh-maintenance-start-completion-request/v1'):
            raise ValueError('maintenance_start_completion_invalid')
        # Detach caller-owned dictionaries before storing or computing the review digest.
        body = json.loads(canonical(body)); original = body['original_executor']; current = body['current_executor']
        pins = {'normal','operator','core','canonical','bundle'}; target = body['target']; refs = body['references']
        if (any(type(v) is not dict or set(v) != pins or not all(_start_completion_sha(s) for s in v.values())
                    for v in (original,current)) or
                type(target) is not dict or set(target) != {'image','runtime_id','config_revision','pid','birth','uid','job'} or
                not _start_completion_sha(target['config_revision']) or type(target['pid']) is not int or target['pid'] <= 1 or
                type(target['uid']) is not int or target['uid'] < 0 or
                type(target['birth']) is not str or not 1 <= len(target['birth']) <= 100 or
                type(target['runtime_id']) is not str or not re.fullmatch(r'[a-f0-9]{8}(-[a-f0-9]{4}){3}-[a-f0-9]{12}',target['runtime_id']) or
                type(refs) is not dict or set(refs) != {'owner_binding','input_freeze','entity_plan','failed_actual',
                    'failed_backup','ledger','pre_stop_seal','journal','homes','artifacts','plist'} or
                any(type(v) is not dict or set(v) != {'path','sha256'} or not _start_completion_sha(v['sha256']) or
                    type(v['path']) is not str or not v['path'].startswith('/') or
                    '..' in Path(v['path']).parts for v in refs.values()) or
                refs['failed_actual']['sha256'] != refs['failed_backup']['sha256']):
            raise ValueError('maintenance_start_completion_invalid')
        sources = self.start_completion_sources()
        if current['core'] != sources['core']['sha256'] or current['canonical'] != original['canonical']:
            raise PermissionError('maintenance_start_completion_source_mismatch')
        with self._transaction() as db:
            row = self._get(db, identifier)
            if (row['subject'] != subject or row['plan_digest'] != plan_digest or not cold_plan(row['plan']) or
                    'start_completion_history' in row or 'recovery_tail' in row or
                    self.clock() < row.get('expires_at',2**63) or row['state'] != 'active' or row.get('recovery_only')):
                raise PermissionError('maintenance_start_completion_not_permitted')
            context = row['plan']['actions'][0]['parameters']
            action = next((a for a in row['plan']['actions'] if a['id'] == body['operation_id']),None)
            if (not action or action['kind'] != 'start' or action['parameters']['image'] != target['image'] or
                    target['image'] != row['plan']['target'] or target['runtime_id'] == context['runtime_id'] or
                    target['job'] != context['job'] or any(original.get(k) != v for k,v in context['executor'].items())):
                raise PermissionError('maintenance_start_completion_not_permitted')
            self._live(row,session=False)
            previous=row.get('start_completion')
            if previous is not None:
                old=previous['contract'];old_body=old['body'];op=row['operations'].get(body['operation_id'],{})
                deadline=(previous.get('request_deadline') if previous['state']=='pending' else
                    min(previous.get('exchange_deadline',0),previous.get('expires_at',0)) if previous['state']=='approved' else
                    previous.get('expires_at'))
                if (previous['state']!='revoked' and (previous['state']not in {'pending','approved','active'} or
                        type(deadline)not in (int,float) or self.clock()<deadline) or
                        digest(canonical(old))!=previous['contract_digest'] or
                        old['request_id']!=row['id'] or old['subject']!=subject or old['task']!=row['plan']['task'] or
                        old['plan_digest']!=plan_digest or old['original_expires_at']!=row['expires_at'] or
                        old['original_context_executor']!=context['executor'] or
                        any(old_body[k]!=body[k] for k in ('schema','original_executor','operation_id','target','references')) or
                        self._target(db)!=old['stopped_target'] or op!=old['start_operation'] or
                        op.get('state')!='running' or 'rejoin'in op or op.get('result')is not None or
                        any(a['id']in row['operations']for a in row['plan']['actions']if a['kind']in {'restore','finish'}) or
                        any(digest(canonical(self._receipt(db,row,next(a['id']for a in row['plan']['actions']if a['kind']==kind)),524544))!=pin
                            for kind,pin in old['receipts'].items())):
                    raise PermissionError('maintenance_start_completion_renewal_changed')
                row['start_completion_history']=[{'child':previous,'invalidated_at':self.clock(),
                    'reason':'finite_start_completion_renewal'}]
            contract = {'schema':'dsh-maintenance-start-completion-contract/v1', 'request_id':row['id'],
                'subject':subject, 'task':row['plan']['task'], 'plan_digest':row['plan_digest'],
                'original_expires_at':row['expires_at'], 'original_executor':original,
                'original_context_executor':context['executor'], 'authority_sources':sources, 'body':body,
                'stopped_target':self._target(db), 'start_operation':row['operations'].get(body['operation_id']),
                'receipts': {a['kind']:digest(canonical(self._receipt(db,row,a['id']),524544))
                    for a in row['plan']['actions'] if a['kind'] in {'stop','apply'}},
                'allowed':['identity','target_state','start.rejoin','verification.projections','start.complete','finish','seal'],
                'duration_seconds':900}
            if previous is not None:
                contract['supersedes']={'id':previous['id'],'contract_digest':previous['contract_digest']}
            row['start_completion'] = {'id':secrets.token_hex(16),'state':'pending','challenge':challenge,
                'request_deadline':int(self.clock())+600,'contract':contract,'contract_digest':digest(canonical(contract))}
            self._start_completion_scope(db,row,initial=True); self._cold_offline(db,row,None)
            self._save(db,row); self._fact(db,row,'start_completion_requested',body['operation_id'])
        return self._start_completion_public(row)

    @staticmethod
    def _start_completion_public(row):
        child = row['start_completion']
        return {'id':child['id'],'request_id':row['id'],'state':child['state'],
            'contract':child['contract'],'contract_digest':child['contract_digest'],
            **{k:child[k] for k in ('request_deadline','exchange_deadline','expires_at') if k in child}}

    def _start_completion_row(self,db,identifier):
        value = db.execute("SELECT body FROM maintenance_requests WHERE json_extract(body,'$.start_completion.id')=?",(identifier,)).fetchone()
        if value is None: raise PermissionError('maintenance_not_found')
        return json.loads(value[0])

    def review_start_completion(self,identifier,actor,session_digest):
        with self._transaction() as db:
            row = self._start_completion_row(db,identifier); self._owner(row,actor,admin=True)
            if not self.live_session(session_digest,row['subject']): raise PermissionError('maintenance_source_session_expired')
            self._live(row,session=False); self._start_completion_scope(db,row)
            csrf = secrets.token_urlsafe(32); child = row['start_completion']
            child.update(csrf_digest=digest(csrf),csrf_session=session_digest,csrf_contract=child['contract_digest'])
            self._save(db,row)
        return {**self._start_completion_public(row),'csrf_token':csrf}

    def _start_completion_confirmation(self,row,actor,session_digest,csrf):
        self._owner(row,actor,admin=True); child = row['start_completion']
        if (type(csrf) is not str or child.get('csrf_session') != session_digest or
                child.get('csrf_contract') != child['contract_digest'] or
                not hmac.compare_digest(child.get('csrf_digest',''),digest(csrf)) or
                not self.live_session(session_digest,row['subject'])):
            raise PermissionError('maintenance_confirmation_invalid')
        self._live(row,session=False)

    def confirm_start_completion(self,identifier,actor,session_digest,csrf):
        def load(db):
            row = self._start_completion_row(db,identifier); self._start_completion_confirmation(row,actor,session_digest,csrf)
            child = row['start_completion']
            if child['state'] != 'pending' or self.clock() >= child['request_deadline']:
                raise PermissionError('maintenance_start_completion_expired')
            self._start_completion_scope(db,row,initial=True); return row
        prepared = self._audit_preflight(load,'recovery_confirm'); recheck = None
        def final_check():
            self._live(row,session=False);self._start_completion_scope(db,row,initial=True)
            self._audit_commit(row,'start_completion_request_deadline',recheck)
        with self._transaction(check=final_check) as db:
            row = load(db); recheck = self._audit_accept(row,prepared,'recovery_confirm',db=db)
            child = row['start_completion']; child.update(state='approved',session_digest=session_digest,
                expires_at=int(self.clock())+900,exchange_deadline=int(self.clock())+120)
            for k in ('csrf_digest','csrf_session','csrf_contract'): child.pop(k,None)
            self._save(db,row); self._fact(db,row,'start_completion_approved',child['contract']['body']['operation_id'])
        return self._start_completion_public(row)

    def exchange_start_completion(self,identifier,subject,verifier):
        def load(db):
            row = self._start_completion_row(db,identifier); child = row['start_completion']
            if (row['subject'] != validate_subject(subject) or child['state'] != 'approved' or
                    self.clock() >= min(child['exchange_deadline'],child['expires_at']) or
                    type(verifier) is not str or not 40 <= len(verifier) <= 100 or
                    not hmac.compare_digest(child['challenge'],digest(verifier))):
                raise PermissionError('maintenance_exchange_invalid')
            row['_using_start_completion'] = True
            self._live(row); self._start_completion_scope(db,row,initial=True); return row
        prepared = self._audit_preflight(load,'recovery_exchange'); recheck = None
        def final_check():
            self._live(row);self._start_completion_scope(db,row,initial=True)
            self._audit_commit(row,'start_completion_exchange_deadline',recheck)
            self._deadline(row,'expires_at')
        with self._transaction(check=final_check) as db:
            row = load(db); recheck = self._audit_accept(row,prepared,'recovery_exchange',db=db)
            token = TOKEN_PREFIX+secrets.token_urlsafe(32); child = row['start_completion']
            history=row.get('start_completion_history')
            superseded=(row.pop('token_digest',history[0]['child'].get('token_digest'))
                if history else row.pop('token_digest'))
            if not _start_completion_sha(superseded):
                raise PermissionError('maintenance_start_completion_previous_token_missing')
            child.update(state='active',token_digest=digest(token),superseded_token_digest=superseded)
            self._save(db,row); self._fact(db,row,'start_completion_issued',child['contract']['body']['operation_id'])
        return {'id':row['id'],'token':token,'plan_digest':row['plan_digest'],'expires_at':child['expires_at']}

    def revoke_start_completion(self,identifier,actor,session_digest,csrf):
        with self._transaction() as db:
            row = self._start_completion_row(db,identifier); self._start_completion_confirmation(row,actor,session_digest,csrf)
            row['start_completion']['state'] = 'revoked'; self._save(db,row)
            self._fact(db,row,'start_completion_revoked')
        return self._start_completion_public(row)

    def _credential(self,db,token,plan_digest,*,completion=False):
        if type(token) is not str or not token.startswith(TOKEN_PREFIX) or len(token)>100:
            raise PermissionError("maintenance_credential_required")
        token_hash=digest(token)
        stored=db.execute("SELECT body FROM maintenance_requests WHERE json_extract(body,'$.token_digest')=? OR json_extract(body,'$.recovery_tail.token_digest')=? OR json_extract(body,'$.start_completion.token_digest')=? OR json_extract(body,'$.finish_takeover.token_digest')=?",(token_hash,token_hash,token_hash,token_hash)).fetchone()
        found=json.loads(stored[0]) if stored else None
        if found is None or type(plan_digest) is not str or found['plan_digest']!=plan_digest:
            raise PermissionError('maintenance_credential_expired')
        if found['state'] not in {'active','closing','completed'}:
            raise PermissionError('maintenance_transaction_inactive')
        for name in ('recovery_tail','start_completion'):
            child=found.get(name,{})
            if child.get('token_digest')==token_hash and child.get('state')=='revoked':
                raise PermissionError('maintenance_transaction_revoked')
        found['_using_task']=True
        if 'finish_takeover' in found:
            grant=found['finish_takeover']
            if not hmac.compare_digest(token_hash,grant['token_digest']):
                raise PermissionError('maintenance_finish_takeover_original_credential_disabled')
            self._finish_takeover_scope(db,found,grant)
            found['_using_finish_takeover']=True
        self._live(found,session=False)
        return found

    def _begin_candidate(self,db,token,plan_digest,action):
        row=self._credential(db,token,plan_digest)
        if row.get('_using_finish_takeover') and action!=row['plan']['actions'][-1]:
            raise PermissionError('maintenance_finish_takeover_finish_only')
        if row.get('_using_start_completion'):
            child=row['start_completion'];start=child['contract']['body']['operation_id']
            if (action!=row['plan']['actions'][-1] or row['operations'].get(start,{}).get('state')!='succeeded'):
                raise PermissionError('maintenance_start_completion_finish_only')
        if 'receiver_transition' in row['plan']:
            if self.receiver_policy is None:raise PermissionError('maintenance_receiver_transition_not_supported')
            self.receiver_policy.begin(db,row,action)
        if row.get('_using_tail') and (type(action) is not dict or action.get('kind')!='finish'):
            raise PermissionError('maintenance_recovery_tail_finish_only')
        if row.get('_using_tail'):self._tail_scope(db,row)
        if type(action) is not dict or type(action.get("id")) is not str:
            raise PermissionError("maintenance_action_mismatch")
        expected=next((a for a in row["plan"]["actions"] if a["id"]==action["id"]),None)
        if expected is None or canonical(action)!=canonical(expected):
            raise PermissionError("maintenance_action_mismatch")
        if action["id"] not in row["operations"] and (
                row["cursor"]>=len(row["plan"]["actions"]) or
                row["plan"]["actions"][row["cursor"]]!=action):
            raise PermissionError("maintenance_action_out_of_order")
        if not cold_plan(row['plan']) and action['id'] not in row['operations']:
            target=self._target(db)
            if target['phase']!='online' or target['lease'] is not None:
                raise PermissionError('maintenance_cold_target_reserved')
        return row

    def executor_begin(self,token,plan_digest,action,*,proof):
        key=read_executor_key(self.path.resolve(),self.binding)
        expected=executor_begin_mac(key,self.binding,token,plan_digest,action)
        if type(proof) is not str or not hmac.compare_digest(expected,proof):
            raise PermissionError('maintenance_executor_proof_mismatch')
        return self.begin(token,plan_digest,action,_executor=True)

    def begin(self,token,plan_digest,action,*,_executor=False):
        with closing(sqlite3.connect(self.path.resolve().as_uri()+"?mode=ro",uri=True,timeout=2)) as db:
            candidate=self._begin_candidate(db,token,plan_digest,action)
            if cold_plan(candidate['plan']) and not _executor:
                raise PermissionError('maintenance_cold_executor_required')
        load=lambda db:self._begin_candidate(db,token,plan_digest,action)
        prepared=self._audit_preflight(load,"begin",action)
        recheck=None
        def commit_check():
            if row.get('_using_start_completion'):
                self._live(row);self._start_completion_scope(db,row)
            else:
                self._live(row,session=False)
            self._audit_commit(row,"expires_at",recheck)
        with self._transaction(check=commit_check) as db:
            row=load(db)
            prior=row["operations"].get(action["id"])
            if prior:return {"dispatch":False,"state":prior["state"],"result":prior.get("result")}
            is_cold=cold_plan(row['plan'])
            if is_cold:self._cold_gate(db,row,action)
            recheck=self._audit_accept(row,prepared,"begin",action,db=db)
            self._deadline(row,"expires_at")
            row["operations"][action["id"]]={"state":"running","result":None}
            if is_cold:
                target=self._target(db)
                if target['lease'] is None or 'recovery_from' in row['plan']['actions'][0]['parameters'] and target['lease']!=row['id']:
                    target.update(lease=row['id']);self._save_target(db,target)
                evidence_sha=digest(canonical(row['audit_evidence'],16384))
                row['operations'][action['id']].update(started_at=int(self.clock()),
                    audit_evidence_sha256=evidence_sha,target_revision=target['revision'])
                if action['kind']=='stop':
                    row['operations'][action['id']]['stop_anchor']=evidence_sha
                    if 'stop_audit_anchor' in row:raise PermissionError('maintenance_cold_anchor_already_sealed')
                    row['stop_audit_anchor']=row['audit_evidence']
            self._save(db,row);self._fact(db,row,"started",action["id"])
        answer={"dispatch":True,"state":"running","result":None}
        if is_cold:
            operation=row['operations'][action['id']]
            answer.update(audit_evidence_sha256=operation['audit_evidence_sha256'])
            if action['kind']=='stop':answer['stop_anchor']=operation['stop_anchor']
        return answer

    @staticmethod
    def _target(db):
        row=db.execute('SELECT body FROM maintenance_target WHERE singleton=1').fetchone()
        if row is None:raise PermissionError('maintenance_cold_target_missing')
        return json.loads(row[0])

    @staticmethod
    def _save_target(db,target):
        target['revision']+=1
        db.execute('UPDATE maintenance_target SET body=? WHERE singleton=1',(canonical(target).decode(),))

    def target_phase(self):
        with closing(sqlite3.connect(self.path.resolve().as_uri()+'?mode=ro',uri=True,timeout=2)) as db:
            return self._target(db)

    def _cold_gate(self,db,row,action):
        target=self._target(db)
        recovery='recovery_from' in row['plan']['actions'][0]['parameters']
        if recovery:self._recovery_gate(db,row)
        elif target['lease'] not in {None,row['id']}:
            raise PermissionError('maintenance_cold_other_plan_active')
        if action['id'] in row['operations']:return
        expected={'observe':'online','public_surface':'online','backup':'online','stop':'online',
            'apply':'stopped','start':'stopped','restore':'stopped','finish':'rejoin_pending'}
        if recovery:expected['observe']='stopped'
        if target['phase']!=expected[action['kind']]:
            raise PermissionError('maintenance_cold_phase_mismatch')
        if action['kind']=='restore' and row.get('recovery_only') is not True:
            raise PermissionError('maintenance_cold_recovery_not_permitted')
        if row.get('recovery_only') and action['kind'] not in ({'observe','restore','finish'} if recovery else {'restore','finish'}):
            raise PermissionError('maintenance_cold_recovery_only')

    def _recovery_gate(self,db,row):
        target=self._target(db);context=row['plan']['actions'][0]['parameters']
        origin=context.get('recovery_from')
        if origin is None:raise PermissionError('maintenance_cold_recovery_required')
        if (target['phase']!='stopped' and not (target['phase']=='rejoin_pending' and target['lease']==row['id']) or
                target['lease'] not in {origin['request_id'],row['id']} or
                origin['stop_anchor']!=target.get('stop_anchor') or
                origin['stop_receipt_sha256']!=target.get('stop_receipt_sha256')):
            raise PermissionError('maintenance_cold_recovery_channel_changed')
        old=self._get(db,origin['request_id'])
        inactive=(old['state'] in {'revoked','failed'} or
            old.get('expires_at',2**63)<=self.clock() or
            old['state']=='approved' and old.get('exchange_deadline',2**63)<=self.clock())
        original=old['plan']['actions'][0]['parameters']
        if any(context[k]!=original[k] for k in ('instance','job','runtime_id','processes','preservation_sha256')):
            raise PermissionError('maintenance_cold_recovery_baseline_changed')
        if (not inactive or old['subject']!=row['subject'] or old['plan_digest']!=origin['plan_digest'] or
                row['plan']['base']!=old['plan']['base'] or
                any(image not in old['plan']['restore'] for image in [row['plan']['target'],*row['plan']['restore']]) or
                any(op['state']=='running' for op in old['operations'].values())):
            raise PermissionError('maintenance_cold_recovery_not_permitted')

    def _cold_offline(self,db,row,action):
        target=self._target(db)
        recovery='recovery_from' in row['plan']['actions'][0]['parameters']
        if recovery:self._recovery_gate(db,row)
        elif target['lease']!=row['id']:
            raise PermissionError('maintenance_cold_stop_anchor_required')
        if target['phase']!='stopped':
            raise PermissionError('maintenance_cold_stop_anchor_required')
        stopped=self._get(db,target['stop_request_id'])
        receipt=self._receipt(db,stopped,target['stop_operation_id'])
        if (type(stopped.get('stop_audit_anchor')) is not dict or
                digest(canonical(stopped['stop_audit_anchor'],16384))!=target['stop_anchor']):
            raise PermissionError('maintenance_cold_original_audit_proof_changed')
        failed_stop=(not recovery and action is not None and action['kind']=='restore' and row.get('recovery_only') is True
            and stopped['id']==row['id'] and receipt.get('state')=='failed'
            and receipt.get('result',{}).get('disposition')=='stopped_restore_only'
            and self._cold_stop_failure_scope(row,target['stop_operation_id']))
        if (receipt.get('state')!='succeeded' and not failed_stop or
                target.get('stop_receipt_sha256')!=digest(canonical(receipt,524544))):
            raise PermissionError('maintenance_cold_stop_receipt_changed')
        return {'schema':'dsh-maintenance-offline-channel/v1','binding':self.binding,
            'request_id':row['id'],'plan_digest':row['plan_digest'],
            'stop_request_id':target['stop_request_id'],
            'stop_anchor':target['stop_anchor'],
            'stop_receipt_sha256':target['stop_receipt_sha256']}

    def _restored_finish_observation(self,db,row,target,value):
        """Record a separately observed projection on the already restored transaction."""
        if (row.get('recovery_only') is not True or target.get('lease')!=row['id'] or
                target.get('phase')!='rejoin_pending'):
            raise PermissionError('maintenance_cold_post_restore_scope_changed')
        actions={a['kind']:a for a in row['plan']['actions']}
        start=self._receipt(db,row,actions['start']['id'])
        restore=self._receipt(db,row,actions['restore']['id'])
        if (start.get('state')!='failed' or restore.get('state')!='succeeded' or
                restore['result'].get('image')!=actions['restore']['parameters']['image'] or
                any(restore['result'].get(k)!=target.get(k) for k in ('image','runtime_id'))):
            raise PermissionError('maintenance_cold_post_restore_receipt_changed')
        if (type(value) is not dict or set(value)!={'schema','restore_readback_sha256','historical','current',
                'current_preservation_sha256','original_conversation_rows'} or
                value['schema']!='dsh-post-restore-observation/v1' or
                type(value['restore_readback_sha256']) is not str or not _DIGEST.fullmatch(value['restore_readback_sha256']) or
                value['original_conversation_rows']!='unverified'):
            raise PermissionError('maintenance_cold_post_restore_observation_invalid')
        stable={'resource_configuration','categories_sha256','profiles_sha256'}
        original,current=value['historical'],value['current']
        def digest_field(s):return type(s) is str and _DIGEST.fullmatch(s) is not None
        def projection(v):
            if type(v) is not dict or set(v)!=stable|{'conversation_metadata'}:return False
            for k in ('categories_sha256','profiles_sha256'):
                if not digest_field(v[k]):return False
            for k,extra in (('resource_configuration',set()),('conversation_metadata',{'subject_sha256'})):
                p=v[k]
                if (type(p) is not dict or set(p)!={'count','sha256'}|extra or
                        type(p['count']) is not int or p['count']<0 or
                        any(not digest_field(p[f]) for f in {'sha256'}|extra)):return False
            return True
        def preservation(v):
            return digest((json.dumps(v,ensure_ascii=False,sort_keys=True,indent=2)+'\n').encode())
        if (not projection(original) or not projection(current) or
                any(original[k]!=current[k] for k in stable) or
                original['conversation_metadata']['subject_sha256']!=current['conversation_metadata']['subject_sha256'] or
                preservation(original)!=actions['observe']['parameters']['preservation_sha256'] or
                preservation(current)!=value['current_preservation_sha256']):
            raise PermissionError('maintenance_cold_post_restore_preservation_changed')

    @staticmethod
    def _cold_stop_failure_scope(row,operation_id):
        plan=row['plan'];context=plan['actions'][0]['parameters']
        return (plan['task']=={'id':'maintenance','generation':1}
            and row['subject']['conversation']=='01a1a07a-ad93-7523-b3f7-e9b025ef646a'
            and context.get('instance')=='dev-8000' and context.get('runtime_id')=='b8ff006c-5748-43a0-bc32-b52450b5e646'
            and plan['base']['source']=='cebd1deeea3244c16bbe8a97304fa2ce7260c1b01cc2e6531d2816bd16c22550'
            and plan['target']['source']=='8cf8bad8bbdc69017f65e4d399dedb83178cc0b0a0ff48fa1d6cb687b7228e81'
            and 'recovery_from' not in context
            and any(a['id']==operation_id and a['kind']=='stop' for a in plan['actions'])
            and any(a['kind']=='restore' and a['parameters']['image']==plan['base'] for a in plan['actions']))

    def _cold_result(self,db,row,operation_id,result,success):
        action=next(a for a in row['plan']['actions'] if a['id']==operation_id)
        kind=action['kind'];context=row['plan']['actions'][0]['parameters']
        operation=row['operations'][operation_id];target=self._target(db)
        if target['lease']!=row['id'] or target['revision']!=operation['target_revision']:
            raise PermissionError('maintenance_cold_target_changed')
        common={'schema','kind','plan_digest','operation_id','context_sha256','observed_at'}
        expected={'schema':'dsh-maintenance-cold-result/v1','kind':kind,
            'plan_digest':row['plan_digest'],'operation_id':operation_id,
            'context_sha256':digest(canonical(context))}
        if (type(result) is not dict or any(result.get(k)!=v for k,v in expected.items()) or
                type(result.get('observed_at')) is not int or
                not operation['started_at']<=result['observed_at']<=self.clock()+5):
            raise PermissionError('maintenance_cold_result_context_invalid')
        fields={
            'observe':{'preservation_sha256'},'public_surface':{'preservation_sha256'},
            'backup':{'preservation_sha256'},
            'stop':{'anchor','processes','job','listener_absent','job_absent','children_absent'},
            'apply':{'image','restorable'},
            'start':{'image','runtime_id','pid','birth','job'},
            'restore':{'image','runtime_id','pid','birth','job'},
            'finish':{'preservation_sha256','audit_evidence_sha256'}}
        if kind in {'start','restore'} and not success:
            fields[kind]={'image','job','stage','listener_absent','job_absent','children_absent'}
        if kind=='stop' and not success:
            fields[kind]|={'disposition','image','runtime_id','preservation_sha256','evidence_sha256'}
        if kind=='finish' and self._basis_eligible(row):fields[kind]=fields[kind]|{'installed_basis'}
        if kind=='finish' and 'post_restore_observation' in result:
            self._restored_finish_observation(db,row,target,result['post_restore_observation'])
            fields[kind]=fields[kind]|{'post_restore_observation'}
        if set(result)!=common|fields[kind]:
            raise PermissionError('maintenance_cold_result_fields_invalid')
        if kind in {'observe','public_surface','backup','finish'}:
            if result['preservation_sha256']!=context['preservation_sha256'] or not success:
                raise PermissionError('maintenance_cold_preservation_changed')
        if kind=='stop':
            if (result['anchor']!=operation['stop_anchor'] or
                    result['processes']!=context['processes'] or result['job']!=context['job']):
                raise PermissionError('maintenance_cold_stop_receipt_invalid')
            absent=(result['listener_absent'],result['job_absent'],result['children_absent'])
            if not success:
                prior={a['id'] for a in row['plan']['actions'][:row['cursor']+1]}
                if (not self._cold_stop_failure_scope(row,operation_id) or row['state']!='active' or
                        target['phase']!='online' or row['plan']['actions'][row['cursor']]!=action or
                        set(row['operations'])!=prior or result['image']!=row['plan']['base'] or
                        result['runtime_id']!=context['runtime_id'] or
                        result['preservation_sha256']!=context['preservation_sha256'] or
                        not _start_completion_sha(result['evidence_sha256'])):
                    raise PermissionError('maintenance_cold_stop_failure_scope_changed')
                if result['disposition']=='old_runtime_online' and all(v is False for v in absent):
                    target['lease']=None;self._save_target(db,target)
                    return
                if result['disposition']!='stopped_restore_only':
                    raise PermissionError('maintenance_cold_stop_failure_disposition_invalid')
            if any(v is not True for v in absent):
                raise PermissionError('maintenance_cold_stop_receipt_invalid')
            receipt={'state':'succeeded' if success else 'failed','result':result}
            target.update(phase='stopped',stop_anchor=operation['stop_anchor'],
                stop_request_id=row['id'],stop_operation_id=operation_id,
                stop_receipt_sha256=digest(canonical(receipt,524544)))
        elif kind=='apply':
            if result['image']!=row['plan']['target'] or result['restorable'] is not True:
                raise PermissionError('maintenance_cold_apply_result_invalid')
        elif kind in {'start','restore'} and not success:
            if (result['image']!=action['parameters']['image'] or result['job']!=context['job'] or
                    result['stage'] not in {'before_start','start_exited'} or
                    any(result[k] is not True for k in ('listener_absent','job_absent','children_absent'))):
                raise PermissionError('maintenance_cold_failed_start_not_stopped')
            target.update(phase='stopped');target.pop('image',None);target.pop('runtime_id',None)
            self._save_target(db,target)
        elif kind in {'start','restore'}:
            if (result['image']!=action['parameters']['image'] or
                    type(result['pid']) is not int or result['pid']<=1 or
                    type(result['birth']) is not str or not 1<=len(result['birth'])<=100 or
                    result['job']!=context['job'] or type(result['runtime_id']) is not str or
                    result['runtime_id']==context['runtime_id'] or
                    not re.fullmatch(r'[a-f0-9]{8}(-[a-f0-9]{4}){3}-[a-f0-9]{12}',result['runtime_id'])):
                raise PermissionError('maintenance_cold_start_receipt_invalid')
            target.update(phase='rejoin_pending',image=result['image'],runtime_id=result['runtime_id'])
        elif kind=='finish':
            if self._basis_eligible(row):self._basis_acceptance(row,result.get('installed_basis'),target)
            if result['audit_evidence_sha256']!=operation['audit_evidence_sha256']:
                raise PermissionError('maintenance_cold_rejoin_proof_changed')
        if kind=='stop' or success and kind in {'start','restore'}:self._save_target(db,target)

    def target_dispatch(self,token,plan_digest,action):
        """Trusted online target context, never caller-supplied actor fields.

        Running/unknown work is not dispatched again. Completed receipts remain
        available through the existing authenticated owner/tool receipt routes.
        """
        from app.service_providers.maintenance_authority import _online_plan
        with closing(sqlite3.connect(self.path.resolve().as_uri()+'?mode=ro',uri=True,timeout=2)) as db:
            row=self._begin_candidate(db,token,plan_digest,action)
            _online_plan(row,self.binding,'begin',action)
            preview=None
            if action['kind']=='apply':
                body=action['parameters']['body']
                if set(body)!={'preview_from'}:
                    raise PermissionError('maintenance_same_plan_preview_required')
                reference=next((a for a in row['plan']['actions']
                    if a['id']==body['preview_from'] and a['kind']=='preview'),None)
                if reference is None:
                    raise PermissionError('maintenance_same_plan_preview_required')
                receipt=self._receipt(db,row,reference['id'])
                if receipt.get('state')!='succeeded' or type(receipt.get('result')) is not dict:
                    raise PermissionError('maintenance_same_plan_preview_required')
                preview=receipt['result']
                web = web_plan_request(row['plan'])
                if web is not None:
                    validate_web_preview(web, preview)
                elif preview.get('new_catalog_sha256')!=row['plan']['target']['catalog']:
                    raise PermissionError('maintenance_preview_target_changed')
        result=self.begin(token,plan_digest,action)
        if result['dispatch'] is False:return result
        return {**result,'delegation_id':row['id'],'context':{'binding':dict(self.binding),
            'subject':dict(row['subject']),'task':dict(row['plan']['task']),
            'base':row['plan']['base'],'target':row['plan']['target'],
            'action':action,'preview':preview}}

    def projection_context(self,token,plan_digest,kind):
        if kind not in {'snapshot','capacity','activity','preservation','entry_idle','hosted_identity'}:
            raise PermissionError('maintenance_projection_not_permitted')
        with closing(sqlite3.connect(self.path.resolve().as_uri()+'?mode=ro',uri=True,timeout=2)) as db:
            row=self._credential(db,token,plan_digest);target=self._target(db)
            if not cold_plan(row['plan']) or target['lease'] not in {None,row['id']}:
                raise PermissionError('maintenance_projection_plan_required')
            if row.get('_using_tail'):
                self._tail_scope(db,row)
                if target['phase']!='rejoin_pending':raise PermissionError('maintenance_recovery_tail_rejoin_required')
            if row.get('_using_start_completion') and target['phase']!='rejoin_pending':
                raise PermissionError('maintenance_start_completion_rejoin_required')
            if target['phase']=='online':
                image=row['plan']['base'];runtime=row['plan']['actions'][0]['parameters']['runtime_id']
            elif target['phase']=='rejoin_pending' and target['lease']==row['id']:
                image=target['image'];runtime=target['runtime_id']
            else:raise PermissionError('maintenance_projection_target_stopped')
        return {'schema':'dsh-maintenance-projection-context/v1','binding':dict(self.binding),
            'delegation_id':row['id'],'subject':row['subject'],'task':row['plan']['task'],
            'plan_digest':row['plan_digest'],'kind':kind,'expected_image':image,
            'runtime_id':runtime,'expires_at':self._effective_expiry(row)}

    def delegated_identity(self,token,plan_digest):
        with closing(sqlite3.connect(self.path.resolve().as_uri()+'?mode=ro',uri=True,timeout=2)) as db:
            row=self._credential(db,token,plan_digest)
        result={'schema':'dsh-maintenance-identity/v1','delegation_id':row['id'],
            'subject':row['subject'],'binding':dict(self.binding),
            'task':row['plan']['task'],'plan_digest':row['plan_digest'],
            'expires_at':self._effective_expiry(row)}
        result['task_authorized']=True
        if row.get('_using_finish_takeover'):
            result['finish_takeover']={k:row['finish_takeover'][k] for k in ('subject','task','runtime_id')}
        if cold_plan(row['plan']):result['executor']=row['plan']['actions'][0]['parameters']['executor']
        if row.get('_using_tail'):
            tail=row['recovery_tail']
            result['recovery_authorization']={'schema':'dsh-maintenance-recovery-tail-identity/v1',
                'original_executor':result['executor'],**{k:tail[k] for k in
                    ('current_executor','operation_id','old_image','runtime_id','expires_at')}}
        if row.get('_using_start_completion'):
            child=row['start_completion']
            result['start_completion_authorization']={
                'schema':'dsh-maintenance-start-completion-identity/v1',
                'contract':child['contract'],'contract_digest':child['contract_digest'],'expires_at':child['expires_at']}
        return result

    @staticmethod
    def _effective_expiry(row):
        return (row['start_completion']['expires_at'] if row.get('_using_start_completion') else
            row['recovery_tail']['expires_at'] if row.get('_using_tail') else row['expires_at'])

    def _deadline(self,row,field):
        if row.get('_using_task') and field=='expires_at':return
        cutoff=(row['start_completion'][field[len('start_completion_'):]] if field.startswith('start_completion_') else
            row['recovery_tail'][field[5:]] if field.startswith('tail_') else
            self._effective_expiry(row) if field=='expires_at' else row[field])
        if self.clock()>=cutoff:raise PermissionError("maintenance_phase_expired")

    @staticmethod
    def _receipt(db,row,operation_id):
        operation=row["operations"].get(operation_id)
        if operation is None:raise PermissionError("maintenance_not_found")
        stored=db.execute("SELECT body FROM maintenance_receipts WHERE request_id=? AND operation_id=?",(row["id"],operation_id)).fetchone()
        return json.loads(stored[0]) if stored else dict(operation)

    def receipt(self,identifier,actor,session_digest,operation_id):
        with self._transaction() as db:
            row=self._get(db,identifier);self._owner(row,actor)
            if not self.live_session(session_digest,row["subject"]):
                raise PermissionError("maintenance_source_session_expired")
            return self._receipt(db,row,operation_id)

    def receipt_for_subject(self,identifier,subject,operation_id):
        with self._transaction() as db:
            row=self._get(db,identifier);subject=validate_subject(subject)
            if row.get('finish_takeover',{}).get('subject')==subject:
                row['_using_finish_takeover']=True
            elif row['subject']!=subject:raise PermissionError('maintenance_owner_required')
            self._live(row,session=False)
            return self._receipt(db,row,operation_id)

    def bootstrap_executor(self):
        """Explicit normal first install, never a daemon restart fallback."""
        with self._transaction() as db:
            exists=db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='maintenance_executor_key'").fetchone()
            if exists:
                row=db.execute("SELECT secret FROM maintenance_executor_key WHERE singleton=1").fetchone()
                if row is None or type(row[0]) is not bytes or len(row[0])!=32:
                    raise PermissionError("maintenance_executor_not_bootstrapped")
                return
            if db.execute("SELECT COUNT(*) FROM maintenance_requests").fetchone()[0]:
                raise PermissionError("maintenance_executor_requires_first_install")
            db.execute("CREATE TABLE maintenance_executor_key(singleton INTEGER PRIMARY KEY CHECK(singleton=1),secret BLOB NOT NULL)")
            db.execute("INSERT INTO maintenance_executor_key VALUES(1,?)",(secrets.token_bytes(32),))

    def executor_seal(self,token,plan_digest,*,proof):
        key=read_executor_key(self.path.resolve(),self.binding)
        expected=executor_seal_mac(key,self.binding,token,plan_digest)
        if type(proof) is not str or not hmac.compare_digest(expected,proof):
            raise PermissionError('maintenance_executor_proof_mismatch')
        def load(db):
            row=self._credential(db,token,plan_digest,completion=True)
            if row.get('_using_tail') or row.get('_using_start_completion') or 'receiver_transition' in row['plan'] or 'installed_basis_promotion' in row['plan']:
                if row['state'] not in {'active','closing','completed'}:raise PermissionError('maintenance_seal_authority_expired')
                self._live(row);self._deadline(row,'expires_at')
            if not cold_plan(row['plan']):raise PermissionError('maintenance_cold_plan_required')
            action=row['plan']['actions'][-1]
            if action['kind']!='finish':
                raise PermissionError('maintenance_cold_finish_required')
            finish=self._receipt(db,row,action['id'])
            if finish['state']!='succeeded':
                raise PermissionError('maintenance_cold_finish_required')
            target=self._target(db)
            if row.get('audit_finalization') and target['phase']=='online':return row
            if row.get('_using_tail'):self._tail_scope(db,row)
            if target['phase']!='rejoin_pending' or target['lease']!=row['id']:
                raise PermissionError('maintenance_cold_target_changed')
            if 'post_restore_observation' in finish['result']:
                self._restored_finish_observation(db,row,target,finish['result']['post_restore_observation'])
            return row
        with closing(sqlite3.connect(self.path.resolve().as_uri()+'?mode=ro',uri=True,timeout=2)) as db:
            prior=load(db)
        if prior.get('audit_finalization'):return self._public(prior)
        action=prior['plan']['actions'][-1]
        prepared=self._audit_preflight(load,'seal',action)
        recheck=None
        def commit_check():
            if row.get('_using_finish_takeover'):self._live(row,session=False)
            recheck()
            if row.get('_using_tail') or row.get('_using_start_completion') or 'receiver_transition' in row['plan'] or 'installed_basis_promotion' in row['plan']:
                self._live(row)
            # Live subject/session lookups may take time. Validate the short
            # audit proof after those calls, then the authorization deadline.
            recheck()
            if row.get('_using_tail') or row.get('_using_start_completion') or 'receiver_transition' in row['plan'] or 'installed_basis_promotion' in row['plan']:
                self._deadline(row,'expires_at')
            if row.get('_using_start_completion'):self._start_completion_scope(db,row)
            if row.get('_using_start_completion'):self._deadline(row,'expires_at')
        with self._transaction(check=commit_check) as db:
            row=load(db)
            recheck=self._audit_accept(row,prepared,'seal',action,db=db)
            row['audit_finalization']={'sha256':digest(canonical(row['audit_evidence'],16384)),
                'at':int(self.clock())}
            if row['state']=='closing':row['state']='completed'
            if 'receiver_transition' in row['plan']:
                if self.receiver_policy is None:raise PermissionError('maintenance_receiver_transition_not_supported')
                self.receiver_policy.seal(db,row)
            if self._basis_eligible(row):self._commit_installed_basis(db,row,key)
            target=self._target(db);target.update(phase='online',lease=None)
            self._save_target(db,target);self._save(db,row)
        # The actual finish fact was queued by complete(). This ACK-only receipt
        # adds no new audit event and cannot grant another execution right.
        return self._public(row)

    @staticmethod
    def _basis_eligible(row):
        if 'installed_basis_promotion' not in row['plan'] or row.get('recovery_only'):return False
        actions=row['plan']['actions'];operations=row['operations']
        return (any(a['kind']=='start' and operations.get(a['id'],{}).get('state')=='succeeded' for a in actions) and
            not any(a['kind']=='restore' and a['id'] in operations for a in actions))

    @staticmethod
    def _basis_acceptance(row,value,target):
        if (type(value) is not dict or set(value)!={'schema','installation_image_sha256','consumer_proof_sha256','fixed_inputs_sha256','runtime_id'} or
                value['schema']!='dsh-installed-basis-acceptance/v1' or
                any(type(value[k]) is not str or not _DIGEST.fullmatch(value[k]) for k in
                    ('installation_image_sha256','consumer_proof_sha256','fixed_inputs_sha256')) or
                value['fixed_inputs_sha256']!=row['plan']['installed_basis_promotion']['fixed_inputs_sha256'] or
                target.get('lease')!=row['id'] or target.get('phase')!='rejoin_pending' or
                target.get('image')!=row['plan']['target'] or value['runtime_id']!=target.get('runtime_id')):
            raise PermissionError('maintenance_installed_basis_acceptance_invalid')
        return value

    def _commit_installed_basis(self,db,row,key):
        target=self._target(db);finish=row['plan']['actions'][-1]
        receipt=self._receipt(db,row,finish['id'])
        if finish['kind']!='finish' or receipt.get('state')!='succeeded' or not row.get('audit_finalization'):
            raise PermissionError('maintenance_installed_basis_finish_required')
        value=self._basis_acceptance(row,receipt['result'].get('installed_basis'),target)
        if self.receiver_policy is None:raise PermissionError('maintenance_installed_basis_receiver_required')
        receiver=self.receiver_policy.basis(db)
        payload={'schema':'dsh-installed-basis-commit/v1','binding':self.binding,
            'installation_sha256':receiver['installation_sha256'],'request_id':row['id'],'plan_digest':row['plan_digest'],
            'subject_account_tenant':{k:row['subject'][k] for k in ('account_id','tenant_id')},
            'previous_basis_sha256':row['plan']['installed_basis_promotion']['previous_basis_sha256'],
            'target_image':row['plan']['target'],**{k:value[k] for k in
                ('installation_image_sha256','consumer_proof_sha256','fixed_inputs_sha256','runtime_id')},
            'receiver_commit_sha256':receiver['receiver_commit_sha256'],'outcome':'installed'}
        signature=hmac.new(key,b'DSH_INSTALLED_BASIS_COMMIT_V1\0'+canonical(payload,16384),hashlib.sha256).hexdigest()
        row['installed_basis_commit']={'payload':payload,'signature':signature}

    def sealed_transaction_basis(self,identifier,subject,task):
        """Read existing sealed facts under a current claim; never promote them."""
        subject=validate_subject(subject)
        if (type(task) is not dict or set(task)!={'id','generation'} or
                type(task['id']) is not str or not re.fullmatch(r'TASK-[0-9]{6}',task['id']) or
                type(task['generation']) is not int or task['generation']<1):
            raise ValueError('maintenance_invalid_task')
        current={'subject':subject,'plan':{'task':task}}
        self._live(current,session=False)
        with closing(sqlite3.connect(self.path.resolve().as_uri()+'?mode=ro',uri=True,timeout=.25)) as db:
            db.execute('BEGIN')
            row=self._get(db,identifier);self._owner(row,subject)
            final=row.get('audit_finalization');plan=row['plan']
            if (not cold_plan(plan) or row['state'] not in {'completed','revoked'} or
                    type(final) is not dict or set(final)!={'sha256','at'} or
                    type(final['at']) is not int or
                    final['sha256']!=digest(canonical(row.get('audit_evidence'),16384)) or
                    any(a['kind']=='restore' and a['id'] in row['operations'] for a in plan['actions'])):
                raise PermissionError('maintenance_sealed_transaction_required')
            operations={}
            for kind in ('stop','apply','start','finish'):
                actions=[a for a in plan['actions'] if a['kind']==kind]
                if len(actions)!=1:raise PermissionError('maintenance_sealed_transaction_required')
                action=actions[0];receipt=self._receipt(db,row,action['id'])
                result=receipt.get('result',{})
                if (receipt.get('state')!='succeeded' or result.get('kind')!=kind or
                        result.get('operation_id')!=action['id'] or result.get('plan_digest')!=row['plan_digest']):
                    raise PermissionError('maintenance_sealed_transaction_required')
                operations[kind]=receipt
            child=row.get('start_completion');source=None
            if child is not None:
                contract=child['contract']
                if digest(canonical(contract))!=child['contract_digest']:
                    raise PermissionError('maintenance_sealed_transaction_source_changed')
                source={'contract':contract,'contract_digest':child['contract_digest']}
            projection={'schema':'dsh-sealed-maintenance-transaction/v1','binding':dict(self.binding),
                'request_id':row['id'],'plan_digest':row['plan_digest'],'plan':plan,
                'subject_account_tenant':{k:row['subject'][k] for k in ('account_id','tenant_id')},
                'operations':operations,'audit_finalization':final,'start_completion':source}
            canonical(projection,1048576)
        self._live(current,session=False)
        return projection

    def installed_basis(self,identifier,subject,task):
        subject=validate_subject(subject)
        if (type(task) is not dict or set(task)!={'id','generation'} or type(task['id']) is not str or
                not re.fullmatch(r'TASK-[0-9]{6}',task['id']) or type(task['generation']) is not int or task['generation']<1):
            raise ValueError('maintenance_invalid_task')
        current={'subject':subject,'plan':{'task':task}}
        self._live(current,session=False)
        with closing(sqlite3.connect(self.path.resolve().as_uri()+'?mode=ro',uri=True,timeout=.25)) as db:
            row=self._get(db,identifier)
        self._owner(row,subject)
        packet=row.get('installed_basis_commit');key=read_executor_key(self.path.resolve(),self.binding)
        if type(packet) is not dict or set(packet)!={'payload','signature'} or type(packet['payload']) is not dict or type(packet['signature']) is not str:
            raise PermissionError('maintenance_installed_basis_not_available')
        value=packet['payload']
        expected=hmac.new(key,b'DSH_INSTALLED_BASIS_COMMIT_V1\0'+canonical(value,16384),hashlib.sha256).hexdigest()
        if (not hmac.compare_digest(packet['signature'],expected) or
                value.get('schema')!='dsh-installed-basis-commit/v1' or value.get('binding')!=self.binding or
                value.get('request_id')!=row['id'] or value.get('plan_digest')!=row['plan_digest'] or
                value.get('target_image')!=row['plan']['target'] or value.get('outcome')!='installed' or
                value.get('subject_account_tenant')!={k:subject[k] for k in ('account_id','tenant_id')} or
                row['state'] not in {'completed','revoked'} or not row.get('audit_finalization') or not self._basis_eligible(row)):
            raise PermissionError('maintenance_installed_basis_changed')
        self._live(current,session=False)
        return {'schema':'dsh-installed-basis-projection/v1','commit':value,'commit_sha256':digest(canonical(value))}

    def executor_rejoin(self,token,plan_digest,operation_id,result,*,proof):
        key=read_executor_key(self.path.resolve(),self.binding)
        expected=executor_rejoin_mac(key,self.binding,token,plan_digest,operation_id,result)
        if type(proof) is not str or not hmac.compare_digest(expected,proof):
            raise PermissionError('maintenance_executor_proof_mismatch')
        def final_check():
            if row.get('_using_start_completion'):
                self._live(row);self._deadline(row,'expires_at');self._start_completion_scope(db,row)
                self._deadline(row,'expires_at')
        with self._transaction(check=final_check) as db:
            row=self._credential(db,token,plan_digest)
            if row.get('_using_start_completion'):
                body=row['start_completion']['contract']['body'];target=body['target']
                if (operation_id!=body['operation_id'] or type(result) is not dict or
                        any(result.get(k)!=target[k] for k in ('image','runtime_id','pid','birth','job'))):
                    raise PermissionError('maintenance_start_completion_checkpoint_mismatch')
            if row.get('_using_tail'):
                tail=row['recovery_tail']
                if (operation_id!=tail['operation_id'] or type(result) is not dict or
                        result.get('runtime_id')!=tail['runtime_id'] or result.get('image')!=tail['old_image']):
                    raise PermissionError('maintenance_recovery_tail_checkpoint_mismatch')
                self._tail_scope(db,row)
            operation=row['operations'].get(operation_id)
            action=next((a for a in row['plan']['actions'] if a['id']==operation_id),None)
            if (not cold_plan(row['plan']) or not action or action['kind'] not in {'start','restore'} or
                    not operation or operation['state']!='running'):
                raise PermissionError('maintenance_rejoin_not_dispatched')
            if 'rejoin' in operation:
                if operation['rejoin']!=result:raise PermissionError('maintenance_rejoin_conflict')
                return {'state':'running','checkpoint':result}
            if self._target(db)['phase']!='stopped':
                raise PermissionError('maintenance_rejoin_phase_changed')
            self._cold_result(db,row,operation_id,result,True)
            operation['target_revision']=self._target(db)['revision']
            operation['rejoin']=result
            self._save(db,row);self._fact(db,row,'rejoined',operation_id)
            self._live(row);self._deadline(row,'expires_at')
        return {'state':'running','checkpoint':result}

    def executor_complete(self,token,plan_digest,operation_id,result,*,success,proof):
        if type(proof) is not str or not _DIGEST.fullmatch(proof):
            raise PermissionError("maintenance_executor_proof_required")
        key=read_executor_key(self.path.resolve(),self.binding)
        expected=executor_mac(key,self.binding,token,plan_digest,operation_id,result,success)
        if not hmac.compare_digest(expected,proof):
            raise PermissionError("maintenance_executor_proof_mismatch")
        return self.complete(token,plan_digest,operation_id,result,success=success,_executor=True)

    def complete(self,token,plan_digest,operation_id,result,*,success,_executor=False):
        if type(success) is not bool:raise ValueError("maintenance_invalid_outcome")
        raw_result=canonical(result,524288)
        def final_check():
            if row.get('_using_finish_takeover'):self._live(row,session=False)
            if row.get('_using_start_completion'):
                self._live(row);self._deadline(row,'expires_at');self._start_completion_scope(db,row)
                self._deadline(row,'expires_at')
        with self._transaction(check=final_check) as db:
            row=self._credential(db,token,plan_digest,completion=True)
            operation=row["operations"].get(operation_id)
            if row.get('_using_finish_takeover') and (operation_id!=row['plan']['actions'][-1]['id'] or
                    not success or not isinstance(result,dict) or 'post_restore_observation' not in result):
                raise PermissionError('maintenance_finish_takeover_finish_only')
            if row.get('_using_start_completion'):
                start=row['start_completion']['contract']['body']['operation_id'];finish=row['plan']['actions'][-1]['id']
                if (operation_id not in {start,finish} or not operation or not success or
                        operation_id==start and operation['state']=='running' and 'rejoin' not in operation):
                    raise PermissionError('maintenance_start_completion_result_not_permitted')
            if row.get('_using_tail'):
                tail=row['recovery_tail'];finish=row['plan']['actions'][-1]['id']
                if (operation_id not in {tail['operation_id'],finish} or not operation or
                        operation_id==tail['operation_id'] and (not success or operation['state']=='running' and 'rejoin' not in operation)):
                    raise PermissionError('maintenance_recovery_tail_result_not_permitted')
            if not operation:raise PermissionError("maintenance_operation_not_dispatched")
            outcome={"state":"succeeded" if success else "failed","result":result}
            if operation["state"]!="running":
                if self._receipt(db,row,operation_id)!=outcome:raise PermissionError("maintenance_outcome_conflict")
                return dict(outcome)
            is_cold=cold_plan(row['plan'])
            web = web_plan_request(row['plan'])
            if web is not None:
                if not _executor: raise PermissionError('maintenance_web_executor_required')
                if success:
                    first, last = row['plan']['actions']
                    if operation_id == first['id']: validate_web_preview(web, result)
                    elif operation_id == last['id']:
                        prior = self._receipt(db, row, first['id'])
                        if prior.get('state') != 'succeeded': raise PermissionError('maintenance_same_plan_preview_required')
                        validate_web_result(web, prior['result'], result)
                    else: raise PermissionError('maintenance_web_operation_invalid')
            if is_cold:
                if not _executor:raise PermissionError('maintenance_cold_executor_required')
                if success and 'rejoin' in operation and operation['rejoin']!=result:
                    raise PermissionError('maintenance_rejoin_result_changed')
                self._cold_result(db,row,operation_id,result,success)
            db.execute("INSERT INTO maintenance_receipts VALUES(?,?,?)",
                (row["id"],operation_id,canonical(outcome,524544).decode()))
            # Full bounded result stays in its own row; the transaction header
            # remains under 1 MiB even at the declared 100-action maximum.
            public_result=result if len(raw_result)<=8192 else {
                "receipt_ref":operation_id,"sha256":digest(raw_result),"bytes":len(raw_result),
                "representation":"separate_receipt.v1"}
            row["operations"][operation_id]={"state":outcome["state"],"result":public_result}
            if is_cold:
                kind=next(a['kind'] for a in row['plan']['actions'] if a['id']==operation_id)
                if not success and kind=='stop' and result['disposition']=='old_runtime_online':
                    row['state']='failed'
                elif not success and kind in {'stop','apply','start'}:
                    row['recovery_only']=True;row['cursor']=next(i for i,a in enumerate(row['plan']['actions']) if a['kind']=='restore')
                elif success and kind in {'start','restore'}:
                    row['cursor']=next(i for i,a in enumerate(row['plan']['actions']) if a['kind']=='finish')
                elif success:row['cursor']+=1
                elif kind=='restore' and row['state']=='active':row['state']='failed'
                if success and kind=='finish' and row['state']=='active':row['state']='closing'
            elif success:
                row["cursor"]+=1
                if row["state"]=="active" and row["cursor"]==len(row["plan"]["actions"]):
                    row["state"]="completed"
            elif row["state"]=="active":row["state"]="failed"
            self._release_idle_cold_lease(db,row)
            self._save(db,row);self._fact(db,row,"succeeded" if success else "failed",operation_id)
        return outcome

    def _release_idle_cold_lease(self,db,row):
        if not cold_plan(row['plan']) or row['state'] not in {'revoked','failed'}:return
        target=self._target(db)
        stopped={a['id'] for a in row['plan']['actions'] if a['kind']=='stop'}
        if (target['phase']=='online' and target['lease']==row['id'] and
                not stopped.intersection(row['operations']) and
                not any(op['state']=='running' for op in row['operations'].values())):
            target['lease']=None;self._save_target(db,target)

    def revoke(self,identifier,actor,*,session_digest=None,csrf=None):
        with self._transaction() as db:
            row=self._get(db,identifier);self._owner(row,actor)
            if session_digest is not None or csrf is not None:
                if (row.get("csrf_session")!=session_digest or type(csrf) is not str or
                        not hmac.compare_digest(row.get("csrf_digest",""),digest(csrf)) or
                        not self.live_session(session_digest,row["subject"])):
                    raise PermissionError("maintenance_confirmation_invalid")
            if row["state"]!="revoked":
                row["state"]="revoked"
                self._release_idle_cold_lease(db,row)
                self._save(db,row);self._fact(db,row,"revoked")
        return self._public(row)
