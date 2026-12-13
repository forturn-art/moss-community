"""Trusted platform adapters for the independent maintenance authority.

FDE task/claim data and grant references come only through injected public
providers. The platform's own existing session table is read-only; only a
matching boolean is returned, never the original browser credential.
"""
import hashlib
import json
import math
from pathlib import Path
import re
import sqlite3
import stat
import time
from contextlib import closing
from datetime import datetime,timezone


class PlatformMaintenanceIdentity:
    """Bind public live identity, source grant, current formal claim and session.

    account_lookup, subject_resolver and task_reader must be fixed trusted
    platform providers, not request fields. tool_resolver receives only the
    original tool bearer sent to this same trusted central authority.
    """
    def __init__(self,identity_path,*,account_lookup,subject_resolver,task_reader,
                 tool_resolver,grant_revision,clock=time.time):
        self.identity_path=Path(identity_path)
        self.grant_revision=grant_revision
        self.account_lookup=account_lookup;self.subject_resolver=subject_resolver
        self.task_reader=task_reader;self.tool_resolver=tool_resolver;self.clock=clock
        if any(not callable(v) for v in (account_lookup,subject_resolver,task_reader,tool_resolver,grant_revision,clock)):
            raise ValueError("maintenance_trusted_identity_providers_required")
        self._identity_file=self._file_identity()
        if self._identity_file is None:raise ValueError("maintenance_identity_source_required")

    def _file_identity(self):
        try:
            path=self.identity_path
            if not path.is_absolute() or any(p.is_symlink() for p in (path,*path.parents)):
                return None
            info=path.stat()
            if not stat.S_ISREG(info.st_mode):return None
            return info.st_dev,info.st_ino
        except OSError:return None

    def _account(self,subject):
        value=self.account_lookup(subject.get("account_id"))
        if (not isinstance(value,dict) or value.get("disabled") or value.get("status")=="disabled" or
                (value.get("account_id"),value.get("tenant_id")) !=
                (subject.get("account_id"),subject.get("tenant_id")) or
                "platform:admin" not in value.get("permissions",[])):
            raise PermissionError("maintenance_live_account_required")
        return value

    def tool_auth(self,authorization):
        if (type(authorization) is not str or not authorization.startswith("Bearer ") or
                authorization.startswith("Bearer dsh-maint.") or len(authorization)>256):
            raise PermissionError("maintenance_original_tool_required")
        account=self.tool_resolver(authorization[7:])
        if type(account) is not dict or type(account.get("_client_access")) is not dict:
            raise PermissionError("maintenance_original_conversation_required")
        client=account["_client_access"]
        fields={"account_id":account.get("account_id"),"tenant_id":account.get("tenant_id"),
                "client_id":client.get("client_id"),"conversation":client.get("conversation")}
        if (not isinstance(client,dict) or not client.get("grant_id") or
                client.get("grant_id")==client.get("client_id") or
                any(type(v) is not str or not v.strip() or len(v)>(500 if k=="conversation" else 200) for k,v in fields.items())):
            raise PermissionError("maintenance_original_conversation_required")
        self._account(fields)
        return fields

    def live_subject(self,subject,task):
        try:
            if self._file_identity()!=self._identity_file:return False
            self._account(subject)
            source=self.subject_resolver(subject)
            identity=source["subject"]
            if any(identity.get(k)!=v for k,v in subject.items()):return False
            grant=identity.get("grant_binding")
            if type(grant) is not str or not grant:return False
            revision=self.grant_revision(subject,grant)
            # Both observations surround the public live-subject/task checks.
            # A credential recovery cannot be spliced into a new valid binding.
            current=self.subject_resolver(subject)
            if current.get("subject")!=identity:return False
            source=current
            expiry=source.get("expires_at")
            if expiry is not None and (type(expiry) not in (int,float) or not math.isfinite(expiry) or expiry<=self.clock()):
                return False
            reply=self.task_reader(subject,task["id"])
            current=reply.get("result") if reply.get("ok") is True else None
            if (not isinstance(current,dict) or current.get("id")!=task["id"] or
                    current.get("status")!="进行中" or current.get("frozen") or current.get("archived") or
                    current.get("owner")!=subject["account_id"] or
                    current.get("claim_generation")!=task["generation"] or
                    current.get("owner_client",{}).get("conversation")!=subject["conversation"] or
                    current.get("owner_client",{}).get("client_id")!=subject["client_id"]):
                return False
            if self.grant_revision(subject,grant)!=revision:return False
            self._account(subject)
            if self._file_identity()!=self._identity_file:return False
            if expiry is not None and expiry<=self.clock():return False
            raw=json.dumps({"subject":subject,"grant_binding":grant,"grant_revision":revision,"task":task},
                           sort_keys=True,separators=(",",":"),ensure_ascii=False).encode()
            return hashlib.sha256(raw).hexdigest()
        except (OSError,sqlite3.Error,PermissionError,ValueError,TypeError,KeyError,AttributeError):
            return False

    def live_session(self,session_digest,subject):
        """Read one account's live source-session presence; never return token data."""
        if type(session_digest) is not str or not re.fullmatch(r"[a-f0-9]{64}",session_digest):
            return False
        if self._file_identity()!=self._identity_file:return False
        try:
            self._account(subject)
            db=sqlite3.connect(self.identity_path.as_uri()+"?mode=ro",uri=True,timeout=.25)
            try:
                db.create_function("maintenance_digest",1,
                    lambda raw:hashlib.sha256(raw.encode()).hexdigest() if isinstance(raw,str) else None,
                    deterministic=True)
                row=db.execute("SELECT expires_at FROM session WHERE account_id=? AND maintenance_digest(token)=?",
                               (subject["account_id"],session_digest)).fetchone()
                if row is None:return False
                deadline=datetime.fromisoformat(row[0].replace("Z","+00:00"))
                return deadline.tzinfo is not None and deadline.timestamp()>self.clock()
            finally:db.close()
        except (OSError,sqlite3.Error,PermissionError,ValueError,TypeError,KeyError,AttributeError):
            return False


class PlatformGrantRevision:
    """Read this platform's existing monotonic grant audit revision only.

    Credential recovery preserves the original grant ID. Its ordinary platform
    transaction increments client_audit_versions; no secret hashes or FDE data
    are read, and no source database is initialized or migrated here.
    """
    def __init__(self,path):
        self.path=Path(path)
        if (not self.path.is_absolute() or not self.path.is_file() or
                any(p.is_symlink() for p in (self.path,*self.path.parents))):
            raise ValueError("maintenance_client_source_required")
        info=self.path.stat();self.file_identity=(info.st_dev,info.st_ino)

    def __call__(self,subject,grant_id):
        if any(p.is_symlink() for p in (self.path,*self.path.parents)):
            raise PermissionError("maintenance_client_source_changed")
        info=self.path.stat()
        if (info.st_dev,info.st_ino)!=self.file_identity:
            raise PermissionError("maintenance_client_source_changed")
        db=sqlite3.connect(self.path.as_uri()+"?mode=ro",uri=True,timeout=.25)
        try:
            keys=["client-grant:"+identifier for identifier in (grant_id,subject["client_id"])]
            # A single SELECT gives both versions from one SQLite snapshot.
            rows=dict(db.execute("SELECT object_id,revision FROM client_audit_versions WHERE object_id IN (?,?)",keys))
            result=[]
            for key in keys:
                if key in rows and (type(rows[key]) is not int or rows[key]<1):
                    raise PermissionError("maintenance_client_revision_required")
                # The public Store starts historical grants at zero and writes
                # the first real mutation as one. No bootstrap writes/events.
                result.append(rows.get(key,0))
            info=self.path.stat()
            if (info.st_dev,info.st_ino)!=self.file_identity:
                raise PermissionError("maintenance_client_source_changed")
            return result
        finally:db.close()


def create_identity(identity_path,client_access_path,*,identity,receipt_service,host_provider):
    """Trusted composition of existing platform sources and FDE's public get.

    Neither identity, task principal, resolver nor host can be selected by HTTP
    payloads. The maintenance component never opens the FDE plugin's database.
    """
    from app.auth import AuthProvider
    from app.client_access import ClientAccessStore
    from app.service_providers.authority_receipts import AuthorityReceiptService
    from dsh_plugin_runtime.host import Principal
    from dsh_plugin_runtime.client_context import TrustedClientContext
    path=Path(identity_path)
    if (type(identity) is not AuthProvider or type(receipt_service) is not AuthorityReceiptService or
            not callable(host_provider) or not path.is_absolute() or
            Path(identity.store.db_path).resolve()!=path.resolve() or
            Path(receipt_service.store.db_path).resolve()!=path.resolve()):
        raise ValueError("maintenance_fixed_platform_sources_required")
    revision=PlatformGrantRevision(client_access_path)
    clients=ClientAccessStore(client_access_path,account_lookup=identity.account_context,
        local_ledger_only=True)
    def task_reader(subject,identifier):
        actor=identity.account_context(subject["account_id"])
        if (not actor or actor.get("tenant_id")!=subject["tenant_id"] or
                "platform:admin" not in actor.get("permissions",[])):
            raise PermissionError("maintenance_live_account_required")
        resolved=receipt_service.resolve_subject(subject)
        grant_id=resolved["subject"]["grant_binding"]
        context=TrustedClientContext(subject["tenant_id"],subject["account_id"],
            subject["conversation"],grant_id,subject["client_id"],"fde-task-management")
        principal=Principal(actor["tenant_id"],actor["account_id"],frozenset(actor["permissions"]),context)
        return host_provider().call("fde-task-management","invoke",
            {"action":"get","id":identifier,"view":"current"},principal)
    return PlatformMaintenanceIdentity(path,account_lookup=identity.account_context,
        subject_resolver=receipt_service.resolve_subject,task_reader=task_reader,
        tool_resolver=lambda raw:clients.resolve(raw,"fde-task-management",identity.account_context),
        grant_revision=revision)


def _audit_projection(fact):
    action=fact["action"]
    event={"event_id":fact["event_id"],"category":"maintenance","action":action,
        "object_id":fact["object_id"],"operation_id":fact["operation_id"],
        "request_id":fact["object_id"],"client_id":"client:"+hashlib.sha256(fact["client_id"].encode()).hexdigest(),
        "conversation":"conversation:"+hashlib.sha256(fact["conversation"].encode()).hexdigest(),"after_version":fact.get("preparation_digest",fact.get("plan_digest")),
        "phase":"started" if action=="maintenance.started" else "finished",
        "outcome":"unknown" if action=="maintenance.started" else "failed" if action=="maintenance.failed" else "success",
        "occurred_at":datetime.fromtimestamp(fact["occurred_at"],timezone.utc).isoformat()}
    actor={"account_id":fact["account_id"],"tenant_id":fact["tenant_id"]}
    return event,actor


def queue_audit_event(db,fact):
    """Same original state transaction; delivery never repeats maintenance."""
    from app.security_audit import init_outbox,queue_event
    event,actor=_audit_projection(fact)
    init_outbox(db)
    return queue_event(db,event,actor)


_PROBE_FIELDS=frozenset({'schema','binding','nonce','row_digest','plan_digest','phase',
    'action_digest','request_id','subject','images','issued_at','expires_at'})
_PROOF_FIELDS=(_PROBE_FIELDS-{'schema'})|{'schema','source_identity','receiver',
    'ack_count','ack_digest','image'}
_LEDGER_FIELDS=(_PROOF_FIELDS-{'ack_count','ack_digest'})|{'fact_count','fact_digest'}


def _local_facts(rows):
    """Delivery can change independently of these committed facts."""
    return [{k:v for k,v in row.items() if k!='delivered_at'} for row in rows]


def _maintenance_mac(key,domain,value):
    import hmac
    from app.maintenance_delegation import canonical
    if type(key) is not bytes or len(key)!=32:
        raise ValueError('maintenance_fixed_executor_key_required')
    return hmac.new(key,domain+canonical(value,16384),hashlib.sha256).hexdigest()


def _maintenance_packet(packet,key,domain,fields,clock):
    import hmac
    if (type(packet) is not dict or set(packet)!={'payload','signature'} or
            type(packet['payload']) is not dict or set(packet['payload'])!=fields or
            type(packet['signature']) is not str or
            not hmac.compare_digest(packet['signature'],_maintenance_mac(key,domain,packet['payload']))):
        raise PermissionError('maintenance_audit_proof_invalid')
    value=packet['payload'];now=clock()
    if (any(type(value[k]) is not int for k in ('issued_at','expires_at')) or
            not 1<=value['expires_at']-value['issued_at']<=5 or
            not value['issued_at']<=now<value['expires_at'] or
            type(value['nonce']) is not str or not re.fullmatch('[a-f0-9]{32}',value['nonce'])):
        raise PermissionError('maintenance_audit_proof_expired')
    return value


def _online_plan(row,binding,phase,action):
    """This first consumer permits online catalog work, never stop/restore."""
    from app.maintenance_delegation import canonical,validate_plan,web_plan_request
    try:plan=validate_plan(row['plan'],binding)
    except ValueError:raise PermissionError('maintenance_online_plan_required') from None
    if phase not in {'confirm','exchange','begin'}:
        raise PermissionError('maintenance_online_phase_required')
    if hashlib.sha256(canonical(plan)).hexdigest()!=row['plan_digest']:
        raise PermissionError('maintenance_plan_digest_changed')
    base=plan['base']
    for image in [plan['target'],*plan['restore']]:
        if any(image[k]!=base[k] for k in ('source','sdk','native','capability')):
            raise PermissionError('maintenance_online_program_change_denied')
    names={'snapshot':'snapshot','preview':'catalog.preview','apply':'catalog.apply'}
    if web_plan_request(plan) is not None:
        if phase=='begin' and action not in plan['actions'] or phase!='begin' and action is not None:
            raise PermissionError('maintenance_online_action_changed')
        return [base,plan['target']]
    for item in plan['actions']:
        parameters=item['parameters']
        if (item['kind'] not in names or
                parameters.get('operation')!=names[item['kind']]):
            raise PermissionError('maintenance_online_operation_required')
        if item['kind']=='snapshot':
            if (set(parameters)!={'operation','expected_runtime_id','expected_config_revision'} or
                    type(parameters['expected_runtime_id']) is not str or
                    not re.fullmatch('[a-f0-9]{8}(-[a-f0-9]{4}){3}-[a-f0-9]{12}',parameters['expected_runtime_id']) or
                    not re.fullmatch('[a-f0-9]{64}',str(parameters['expected_config_revision']))):
                raise PermissionError('maintenance_online_snapshot_parameters_invalid')
        elif set(parameters)!={'operation','body'} or type(parameters['body']) is not dict:
            raise PermissionError('maintenance_online_catalog_parameters_invalid')
    if phase=='begin' and action not in plan['actions']:
        raise PermissionError('maintenance_online_action_changed')
    if phase!='begin' and action is not None:
        raise PermissionError('maintenance_online_action_changed')
    return [base,plan['target']]


class OnlineAuditProof:
    """Central adapter: network before SQLite writes, MAC/expiry checks inside.

    probe is a deployment-fixed target transport, never a request URL. The key
    uses the existing same-OS-user executor trust; this is not process isolation.
    """
    REQUEST=b'DSH_MAINTENANCE_ONLINE_AUDIT_REQUEST_V1\0'
    RESPONSE=b'DSH_MAINTENANCE_ONLINE_AUDIT_RESPONSE_V1\0'
    REQUEST_SCHEMA='dsh-maintenance-online-audit-request/v1'
    PROOF_SCHEMA='dsh-maintenance-online-audit-proof/v1'
    PROBE_FIELDS=_PROBE_FIELDS
    PROOF_FIELDS=_PROOF_FIELDS
    COUNT_FIELD='ack_count'
    DIGEST_FIELD='ack_digest'

    def material(self,row,phase,action):
        return {'images':_online_plan(row,self.binding,phase,action)}

    def __init__(self,binding,key,*,source_identity,receiver_binding,probe,clock=time.time):
        if not callable(probe) or not callable(clock):
            raise ValueError('maintenance_fixed_probe_required')
        self.binding=dict(binding);self.key=key;self.source_identity=dict(source_identity)
        self.receiver=dict(receiver_binding);self.receiver_provider=None;self.probe=probe;self.clock=clock
        _maintenance_mac(key,self.REQUEST,{})

    def prepare(self,row,phase,action):
        import secrets
        from app.maintenance_delegation import canonical
        material=self.material(row,phase,action);now=int(self.clock())
        request={'schema':self.REQUEST_SCHEMA,
            'binding':self.binding,'nonce':secrets.token_hex(16),
            'row_digest':hashlib.sha256(canonical(row,1048576)).hexdigest(),
            'plan_digest':row['plan_digest'],'phase':phase,
            'action_digest':hashlib.sha256(canonical(action)).hexdigest(),
            'request_id':row['id'],'subject':row['subject'],**material,
            'issued_at':now,'expires_at':now+5}
        proof=self.probe({'payload':request,
            'signature':_maintenance_mac(self.key,self.REQUEST,request)})
        self.ready(proof,row,phase,action)
        # Bind this response to the exact locally issued random challenge.
        if any(proof['payload'][k]!=v for k,v in request.items() if k!='schema'):
            raise PermissionError('maintenance_audit_challenge_changed')
        return proof

    def ready(self,proof,row,phase,action):
        from app.maintenance_delegation import canonical
        material=self.material(row,phase,action);images=material['images']
        value=_maintenance_packet(proof,self.key,self.RESPONSE,self.PROOF_FIELDS,self.clock)
        expected={'schema':self.PROOF_SCHEMA,
            'binding':self.binding,'row_digest':hashlib.sha256(canonical(row,1048576)).hexdigest(),
            'plan_digest':row['plan_digest'],'phase':phase,
            'action_digest':hashlib.sha256(canonical(action)).hexdigest(),
            'request_id':row['id'],'subject':row['subject'],**material,
            'source_identity':self.source_identity,'receiver':(self.receiver_provider(row,phase,action) if self.receiver_provider else self.receiver)}
        if (any(value[k]!=v for k,v in expected.items()) or value['image'] not in images or
                type(value[self.COUNT_FIELD]) is not int or not 1<=value[self.COUNT_FIELD]<=350 or
                type(value[self.DIGEST_FIELD]) is not str or not re.fullmatch('[a-f0-9]{64}',value[self.DIGEST_FIELD])):
            raise PermissionError('maintenance_audit_evidence_changed')
        return value


class LocalOnlineAuditProof(OnlineAuditProof):
    REQUEST=b'DSH_MAINTENANCE_ONLINE_LEDGER_REQUEST_V2\0'
    RESPONSE=b'DSH_MAINTENANCE_ONLINE_LEDGER_RESPONSE_V2\0'
    REQUEST_SCHEMA='dsh-maintenance-online-ledger-request/v2'
    PROOF_SCHEMA='dsh-maintenance-online-ledger-proof/v2'
    PROOF_FIELDS=_LEDGER_FIELDS
    COUNT_FIELD='fact_count'
    DIGEST_FIELD='fact_digest'


class TargetAuditProof:
    GATE=OnlineAuditProof
    LOCAL_GATE=LocalOnlineAuditProof

    def __init__(self,path,binding,key,*,receiver_binding,source=None,image_for,clock=time.time,local_facts=False):
        self.path=Path(path);self.binding=dict(binding);self.key=key
        self.receiver=dict(receiver_binding);self.source=source
        self.image_for=image_for;self.clock=clock
        self.local_facts=local_facts
        if (not callable(image_for) or not callable(clock) or
                not local_facts and (not callable(getattr(source,'ready',None)) or
                not callable(getattr(source,'drain_outbox',None)))):
            raise ValueError('maintenance_fixed_audit_source_required')
        self.source_identity=self._identity()
        _maintenance_mac(key,OnlineAuditProof.REQUEST,{})

    def _identity(self):
        if (not self.path.is_absolute() or
                any(p.is_symlink() for p in (self.path,*self.path.parents))):
            raise PermissionError('maintenance_fixed_source_changed')
        info=self.path.stat()
        if not stat.S_ISREG(info.st_mode):raise PermissionError('maintenance_fixed_source_changed')
        return {'device':info.st_dev,'inode':info.st_ino}

    def _rows(self,request):
        from app.maintenance_delegation import canonical,validate_subject
        if self._identity()!=self.source_identity:
            raise PermissionError('maintenance_fixed_source_changed')
        actors=[];finish_id=None
        with closing(sqlite3.connect(self.path.as_uri()+'?mode=ro',uri=True,timeout=.25)) as db:
            db.execute('BEGIN')
            binding=db.execute('SELECT body FROM maintenance_binding WHERE singleton=1').fetchone()
            if binding is None or json.loads(binding[0])!=self.binding:
                raise PermissionError('maintenance_fixed_source_changed')
            rows=db.execute('''SELECT m.event_id,m.body,o.body,o.delivered_at
                FROM maintenance_audit_outbox m LEFT JOIN security_audit_outbox o
                ON o.event_id=m.event_id WHERE json_extract(m.body,'$.object_id')=?
                ORDER BY m.sequence LIMIT 351''',(request['request_id'],)).fetchall()
            if any(json.loads(raw).get('action')=='maintenance.finish_takeover_issued' for _,raw,_,_ in rows):
                stored=db.execute('SELECT body FROM maintenance_requests WHERE id=?',
                    (request['request_id'],)).fetchone()
                if stored is None:raise PermissionError('maintenance_cold_original_request_missing')
                original=json.loads(stored[0])
                finish=original['plan']['actions'][-1]
                if (original['plan_digest']!=request['plan_digest'] or original['subject']!=request['subject'] or
                        finish['kind']!='finish' or not original.get('finish_takeover')):
                    raise PermissionError('maintenance_finish_takeover_audit_changed')
                finish_id=finish['id']
                for grant in [*original.get('finish_takeover_history',[]),original['finish_takeover']]:
                    actor=validate_subject(grant['subject'])
                    if any(actor[k]!=original['subject'][k] for k in ('account_id','tenant_id')):
                        raise PermissionError('maintenance_finish_takeover_audit_changed')
                    actors.append({**actor,'task_id':grant['task']['id']})
        if not 1<=len(rows)<=350:raise PermissionError('maintenance_original_audit_fact_required')
        validated=[]
        issued=0
        for identifier,fact_raw,body_raw,delivered in rows:
            fact=json.loads(fact_raw);body=json.loads(body_raw) if body_raw is not None else None
            expected={'event_id':identifier,'object_id':request['request_id'],
                'plan_digest':request['plan_digest']}
            action=fact.get('action')
            actor=next((a for a in actors if all(fact.get(k)==v for k,v in a.items())),None)
            if action=='maintenance.finish_takeover_issued':
                if (issued>=len(actors) or actor is None or actor!=actors[issued] or
                        fact.get('operation_id')!=finish_id):
                    raise PermissionError('maintenance_finish_takeover_audit_changed')
                issued+=1
            elif not (actor is not None and fact.get('operation_id')==finish_id and
                    action in {'maintenance.started','maintenance.succeeded'}):
                expected.update(request['subject'])
            if any(fact.get(k)!=v for k,v in expected.items()):
                raise PermissionError('maintenance_original_audit_fact_changed')
            event,actor=_audit_projection(fact)
            if body!={**event,**actor}:
                raise PermissionError('maintenance_standard_audit_fact_changed')
            validated.append({'event_id':identifier,'fact_digest':hashlib.sha256(canonical(fact)).hexdigest(),
                'body_digest':hashlib.sha256(canonical(body)).hexdigest(),'delivered_at':delivered})
        if len(actors)!=issued:
            raise PermissionError('maintenance_finish_takeover_audit_changed')
        return validated

    def _check_request(self,request):
        return None

    def _stable(self,request):
        return True

    def probe(self,packet):
        from app.maintenance_delegation import canonical
        gate=self.LOCAL_GATE if self.local_facts else self.GATE
        request=_maintenance_packet(packet,self.key,gate.REQUEST,gate.PROBE_FIELDS,self.clock)
        if (request['schema']!=gate.REQUEST_SCHEMA or
                request['binding']!=self.binding):
            raise PermissionError('maintenance_audit_target_changed')
        self._check_request(request)
        image=self.image_for()
        if image not in request['images']:
            raise PermissionError('maintenance_audit_target_image_changed')
        if not self.local_facts:
            self.source.ready()
        before=self._rows(request)
        if not self.local_facts:
            pending=[r for r in before if not r['delivered_at']]
            if len(pending)>20:raise ValueError('maintenance_audit_recovery_pending')
            for row in pending:
                _maintenance_packet(packet,self.key,gate.REQUEST,gate.PROBE_FIELDS,self.clock)
                self.source.drain_outbox(self.path,limit=1,event_id=row['event_id'])
        after=self._rows(request)
        if (not self.local_facts and any(not row['delivered_at'] for row in after) or
                _local_facts(before)!=_local_facts(after) or
                self._identity()!=self.source_identity or self.image_for()!=image or not self._stable(request)):
            code='maintenance_local_ledger_changed' if self.local_facts else 'maintenance_audit_ack_not_persisted'
            raise PermissionError(code)
        evidence=_local_facts(after) if self.local_facts else after
        _maintenance_packet(packet,self.key,gate.REQUEST,gate.PROBE_FIELDS,self.clock)
        value={**request,'schema':gate.PROOF_SCHEMA,
            'source_identity':self.source_identity,'receiver':self.receiver,
            gate.COUNT_FIELD:len(evidence),gate.DIGEST_FIELD:hashlib.sha256(canonical(evidence,1048576)).hexdigest(),
            'image':image}
        return {'payload':value,'signature':_maintenance_mac(self.key,gate.RESPONSE,value)}


def _cold_material(path,binding,row,phase,action):
    """Resolve exact durable lineage and runtime; callers select no source path."""
    from app.maintenance_delegation import canonical,validate_plan,cold_plan,digest
    plan=validate_plan(row['plan'],binding)
    if not cold_plan(plan) or digest(canonical(plan))!=row['plan_digest']:
        raise PermissionError('maintenance_cold_plan_required')
    if phase not in {'confirm','exchange','begin','seal'}:
        raise PermissionError('maintenance_cold_audit_phase_invalid')
    if ((phase in {'confirm','exchange'} and action is not None) or
            phase in {'begin','seal'} and action not in plan['actions'] or
            phase=='begin' and action['kind'] not in {'observe','public_surface','backup','stop','finish'} or
            phase=='seal' and action['kind']!='finish'):
        raise PermissionError('maintenance_cold_audit_action_invalid')
    context=plan['actions'][0]['parameters'];lineage=[];anchor=None
    with closing(sqlite3.connect(Path(path).as_uri()+'?mode=ro',uri=True,timeout=.25)) as db:
        def get(identifier):
            stored=db.execute('SELECT body FROM maintenance_requests WHERE id=?',(identifier,)).fetchone()
            if stored is None:raise PermissionError('maintenance_cold_original_request_missing')
            return json.loads(stored[0])
        actual=get(row['id'])
        if canonical(actual,1048576)!=canonical(row,1048576):
            raise PermissionError('maintenance_cold_original_request_changed')
        target=json.loads(db.execute('SELECT body FROM maintenance_target WHERE singleton=1').fetchone()[0])
        previous=context.get('recovery_from');seen={row['id']}
        while previous is not None:
            if len(lineage)>=8 or previous['request_id'] in seen:
                raise PermissionError('maintenance_cold_lineage_invalid')
            parent=get(previous['request_id']);seen.add(parent['id'])
            if parent['plan_digest']!=previous['plan_digest'] or parent['subject']!=row['subject']:
                raise PermissionError('maintenance_cold_lineage_changed')
            lineage.append({k:parent[k] for k in ('id','plan_digest','subject')})
            previous=parent['plan']['actions'][0]['parameters'].get('recovery_from')
        if 'stop_audit_anchor' in row or context.get('recovery_from'):
            stopped=get(target['stop_request_id']) if target.get('stop_request_id') else row
            proof=stopped.get('stop_audit_anchor')
            if type(proof) is not dict or digest(canonical(proof,16384))!=target.get('stop_anchor'):
                raise PermissionError('maintenance_cold_stop_proof_changed')
            anchor={'request_id':stopped['id'],'plan_digest':stopped['plan_digest'],
                'sha256':target['stop_anchor'],'proof':proof}
        rejoin=phase=='seal' or phase=='begin' and action['kind']=='finish'
        if rejoin:
            if target['phase']!='rejoin_pending' or target['lease']!=row['id']:
                raise PermissionError('maintenance_cold_rejoin_state_changed')
            if target['image'] not in [plan['target'],*plan['restore']]:
                raise PermissionError('maintenance_cold_rejoin_image_changed')
            images=[target['image']];runtime=target['runtime_id']
        else:images=[plan['base']];runtime=context['runtime_id']
    return {'images':images,'expected_runtime_id':runtime,'lineage':lineage,'stop_anchor':anchor}


class ColdAuditProof(OnlineAuditProof):
    REQUEST=b'DSH_MAINTENANCE_COLD_AUDIT_REQUEST_V1\0'
    RESPONSE=b'DSH_MAINTENANCE_COLD_AUDIT_RESPONSE_V1\0'
    REQUEST_SCHEMA='dsh-maintenance-cold-audit-request/v1'
    PROOF_SCHEMA='dsh-maintenance-cold-audit-proof/v1'
    PROBE_FIELDS=_PROBE_FIELDS|{'expected_runtime_id','lineage','stop_anchor'}
    PROOF_FIELDS=_PROOF_FIELDS|{'expected_runtime_id','lineage','stop_anchor'}

    def __init__(self,*args,store,**kwargs):
        self.store=Path(store)
        super().__init__(*args,**kwargs)

    def material(self,row,phase,action):
        return _cold_material(self.store,self.binding,row,phase,action)


class LocalColdAuditProof(ColdAuditProof):
    REQUEST=b'DSH_MAINTENANCE_COLD_LEDGER_REQUEST_V2\0'
    RESPONSE=b'DSH_MAINTENANCE_COLD_LEDGER_RESPONSE_V2\0'
    REQUEST_SCHEMA='dsh-maintenance-cold-ledger-request/v2'
    PROOF_SCHEMA='dsh-maintenance-cold-ledger-proof/v2'
    PROOF_FIELDS=(_LEDGER_FIELDS|ColdAuditProof.PROOF_FIELDS)-{'ack_count','ack_digest'}
    COUNT_FIELD='fact_count'
    DIGEST_FIELD='fact_digest'


class ColdTargetAuditProof(TargetAuditProof):
    GATE=ColdAuditProof
    LOCAL_GATE=LocalColdAuditProof

    def __init__(self,*args,runtime_for,**kwargs):
        if not callable(runtime_for):raise ValueError('maintenance_cold_runtime_source_required')
        self.runtime_for=runtime_for
        super().__init__(*args,**kwargs)

    def _check_request(self,request):
        from app.maintenance_delegation import canonical,digest
        with closing(sqlite3.connect(self.path.as_uri()+'?mode=ro',uri=True,timeout=.25)) as db:
            raw=db.execute('SELECT body FROM maintenance_requests WHERE id=?',(request['request_id'],)).fetchone()
        if raw is None:raise PermissionError('maintenance_cold_original_request_missing')
        row=json.loads(raw[0]);action=None
        if request['phase'] in {'begin','seal'}:
            action=next((a for a in row['plan']['actions'] if digest(canonical(a))==request['action_digest']),None)
        material=_cold_material(self.path,self.binding,row,request['phase'],action)
        if (request['row_digest']!=digest(canonical(row,1048576)) or
                request['plan_digest']!=row['plan_digest'] or request['subject']!=row['subject'] or
                any(request[k]!=v for k,v in material.items()) or not self._stable(request)):
            raise PermissionError('maintenance_cold_runtime_or_lineage_changed')

    def _stable(self,request):
        return self.runtime_for()==request['expected_runtime_id']

    def _rows(self,request):
        from app.maintenance_delegation import canonical,digest
        anchor=request['stop_anchor']
        if anchor is not None:
            proof=anchor['proof']
            if (proof.get('source_identity')!=self.source_identity or
                    digest(canonical(proof,16384))!=anchor['sha256']):
                raise PermissionError('maintenance_cold_original_source_changed')
            original=super()._rows({'request_id':anchor['request_id'],
                'plan_digest':anchor['plan_digest'],'subject':request['subject']})
            local=proof.get('schema')==LocalColdAuditProof.PROOF_SCHEMA
            if proof.get('schema') not in {LocalColdAuditProof.PROOF_SCHEMA,ColdAuditProof.PROOF_SCHEMA}:
                raise PermissionError('maintenance_cold_original_source_changed')
            count=proof.get('fact_count' if local else 'ack_count')
            expected=proof.get('fact_digest' if local else 'ack_digest')
            prefix=_local_facts(original) if local else original
            if (type(count) is not int or not 1<=count<=len(original) or
                    not local and any(not r['delivered_at'] for r in original[:count]) or
                    digest(canonical(prefix[:count],1048576))!=expected):
                raise PermissionError('maintenance_cold_original_ledger_changed' if local else
                                      'maintenance_cold_original_ack_changed')
        rows=[]
        for ref in [*request['lineage'],{'id':request['request_id'],
                'plan_digest':request['plan_digest'],'subject':request['subject']}]:
            if ref['subject']!=request['subject']:
                raise PermissionError('maintenance_cold_lineage_subject_changed')
            rows.extend(super()._rows({'request_id':ref['id'],
                'plan_digest':ref['plan_digest'],'subject':ref['subject']}))
        if len(rows)>350:raise PermissionError('maintenance_cold_source_fact_limit')
        return rows


class MaintenanceAuditProof:
    """One installed audit adapter selects only the two fixed wire contracts."""
    def __init__(self,*args,store,local_facts=False,**kwargs):
        self.online=(LocalOnlineAuditProof if local_facts else OnlineAuditProof)(*args,**kwargs)
        self.cold=(LocalColdAuditProof if local_facts else ColdAuditProof)(*args,store=store,**kwargs)

    def _select(self,row):
        return self.cold if any(a['kind'] in {'stop','start','restore'}
            for a in row['plan']['actions']) else self.online

    def prepare(self,row,phase,action):
        return self._select(row).prepare(row,phase,action)

    def ready(self,proof,row,phase,action):
        return self._select(row).ready(proof,row,phase,action)


class MaintenanceConversationMetadata:
    """Platform-owned read-only store projection; never invokes GET repair paths."""
    def __init__(self,*,list_owned,account_busy):
        if not callable(list_owned) or not callable(account_busy):
            raise ValueError('maintenance_fixed_metadata_producers_required')
        self.list_owned=list_owned;self.account_busy=account_busy

    def __call__(self,actor):
        if any(type(actor.get(k)) is not str or not actor[k] for k in ('account_id','tenant_id')):
            raise PermissionError('maintenance_metadata_subject_required')
        rows=self.list_owned(actor);busy=self.account_busy(actor)
        if type(rows) is not list or type(busy) is not bool:
            raise PermissionError('maintenance_complete_metadata_required')
        fields=('id','tenant','owner_account_id','status','archived','professional_profile','created_at','updated_at')
        values=[]
        for row in rows:
            if (type(row) is not dict or any(row.get(k)!=actor[k] for k in ('tenant_id',) if k in row) or
                    row.get('tenant')!=actor['tenant_id'] or row.get('owner_account_id')!=actor['account_id']):
                raise PermissionError('maintenance_owned_metadata_required')
            # account_busy is conservative for every conversation of this actor;
            # it never clears a stale turn or changes persisted conversation status.
            values.append({**{k:row.get(k) for k in fields},'turn_busy':busy})
        return values


class MaintenanceProjections:
    """Only owned metadata hashes and finite maintenance observations leave here."""
    def __init__(self,readers):
        self.readers=dict(readers)

    @staticmethod
    def _hash(value):
        # The maintained normal loader's encoded() contract; preserve Unicode,
        # ordering and final newline exactly, rather than inventing a new hash.
        raw=(json.dumps(value,ensure_ascii=False,sort_keys=True,indent=2,allow_nan=False)+'\n').encode()
        return hashlib.sha256(raw).hexdigest()

    def preservation(self,actor):
        subject={k:actor[k] for k in ('account_id','tenant_id')}
        resources=self.readers['resources'](actor)
        conversations=self.readers['conversations'](actor)
        if type(resources) is not list or type(conversations) is not list:
            raise PermissionError('maintenance_complete_metadata_required')
        fields=('id','name','plugin','category','tags','icon','archived','sort_order',
            'mount','expires_at','active_version_no','versions')
        if any(type(row) is not dict or type(row.get('id')) is not str or
                type(row.get('versions')) is not list for row in resources):
            raise PermissionError('maintenance_resource_metadata_invalid')
        projected=sorted(({key:row.get(key) for key in fields} for row in resources),key=lambda row:row['id'])
        if len({r['id'] for r in projected})!=len(projected):
            raise PermissionError('maintenance_duplicate_resource_metadata')
        fields=('id','status','archived','professional_profile','created_at','updated_at')
        owned=[];unknown=[];seen=set()
        for row in conversations:
            if (type(row) is not dict or not {'id','tenant','owner_account_id'}<=row.keys() or
                    type(row['id']) is not str or not row['id'] or row['id'] in seen or
                    row['tenant']!=subject['tenant_id']):
                raise PermissionError('maintenance_conversation_identity_invalid')
            seen.add(row['id']);owner=row['owner_account_id']
            if owner is None or owner=='':
                unknown.append({k:row[k] for k in ('id','tenant','owner_account_id')});continue
            if (owner!=subject['account_id'] or not set(fields)<=row.keys() or
                    type(row['status']) is not str or not row['status'] or type(row['archived']) is not bool or
                    row['professional_profile'] is not None and type(row['professional_profile']) is not dict or
                    any(type(row[k]) is not str or not row[k] for k in ('created_at','updated_at'))):
                raise PermissionError('maintenance_conversation_owner_or_metadata_invalid')
            owned.append({key:row[key] for key in fields})
        result={'resource_configuration':{'count':len(projected),'sha256':self._hash(projected)},
            'categories_sha256':self._hash(self.readers['categories'](actor)),
            'profiles_sha256':self._hash(self.readers['profiles'](actor)),
            'conversation_metadata':{'count':len(owned),'sha256':self._hash(sorted(owned,key=lambda r:r['id'])),
                'subject_sha256':self._hash(subject)}}
        return {'schema':'dsh-maintenance-preservation/v1','subject':subject,'preservation':result,
            'unknown_owner':{'count':len(unknown),'sha256':self._hash(sorted(unknown,key=lambda r:r['id']))}}

    def activity(self,actor):
        # These are activity flags, never conversation/task text or identifiers.
        result={}
        for kind in ('conversations','tasks'):
            rows=self.readers[kind](actor)
            if type(rows) is not list or any(type(row) is not dict for row in rows):
                raise PermissionError('maintenance_complete_activity_required')
            result[kind]=[{'status':row.get('status'),'turn_busy':row.get('turn_busy',False),
                'active_run':{'status':row['active_run'].get('status')} if type(row.get('active_run')) is dict else None}
                for row in rows]
        return {'schema':'dsh-maintenance-activity/v1',**result}


class MaintenanceTargetExecutor:
    """Finite public governance consumer; a delegate is never a normal session.

    Dispatch and completion are fixed authority transports. The target resolves
    current account rights itself, and apply consumes its own plan's persisted
    preview instead of an HTTP-supplied opaque preview identifier.
    """
    def __init__(self,*,binding,governance,account_lookup,dispatch,complete,image_for,resolve_projection=None,projections=None,audit_replay_page=None):
        self.binding=dict(binding);self.governance=governance
        self.account_lookup=account_lookup;self.dispatch=dispatch
        self.complete=complete;self.image_for=image_for
        self.resolve_projection=resolve_projection;self.projections=projections
        self.audit_replay_page=audit_replay_page

    def _projection_actor(self,subject):
        actor=self.account_lookup(subject['account_id'])
        if (type(actor) is not dict or actor.get('disabled') or actor.get('status')=='disabled' or
                any(actor.get(k)!=subject[k] for k in ('account_id','tenant_id')) or
                'platform:admin' not in actor.get('permissions',[])):
            raise PermissionError('maintenance_live_target_account_required')
        return actor

    def _audit_replay_identity(self,principal,snapshot):
        from app.maintenance_delegation import canonical
        if 'maintenance_audit_replay' in snapshot:
            raise PermissionError('maintenance_audit_replay_projection_reserved')
        if self.audit_replay_page is None:return None
        def digest(value):return type(value) is str and re.fullmatch('[a-f0-9]{64}',value)
        def path(value):
            return (type(value) is str and 0<len(value)<=4096 and '\x00' not in value
                and Path(value).is_absolute() and '..' not in Path(value).parts)
        if (type(snapshot.get('runtime_id')) is not str or not snapshot['runtime_id'] or
                not digest(snapshot.get('config_revision'))):
            raise PermissionError('maintenance_audit_replay_snapshot_invalid')
        after=0;bootstrap=None;items={}
        for _ in range(16):
            page=self.audit_replay_page(principal,after=after,limit=32)
            if (type(page) is not dict or set(page)!={'schema','items','next_after','bootstrap_sha256'} or
                    page['schema']!='dsh-audit-replay-identity-page/v1' or not digest(page['bootstrap_sha256']) or
                    bootstrap is not None and bootstrap!=page['bootstrap_sha256'] or
                    type(page['items']) is not list or len(page['items'])>32):
                raise PermissionError('maintenance_audit_replay_page_invalid')
            bootstrap=page['bootstrap_sha256']
            for item in page['items']:
                if (type(item) is not dict or set(item)!={'installation_id','binding_sha256','provider','code_digest','sdk_digest','execution'} or
                        type(item['installation_id']) is not str or not re.fullmatch('[a-f0-9]{32}',item['installation_id']) or
                        item['installation_id'] in items or type(item['provider']) is not str or
                        not re.fullmatch('[a-z0-9][a-z0-9_-]{0,79}',item['provider']) or
                        not all(digest(item[k]) for k in ('binding_sha256','code_digest','sdk_digest'))):
                    raise PermissionError('maintenance_audit_replay_item_invalid')
                execution=item['execution']
                if (type(execution) is not dict or set(execution)!={'code_root','environment','interpreter','interpreter_sha256','venv_sha256'} or
                        not all(path(execution[k]) for k in ('code_root','environment','interpreter')) or
                        not all(digest(execution[k]) for k in ('interpreter_sha256','venv_sha256'))):
                    raise PermissionError('maintenance_audit_replay_execution_invalid')
                items[item['installation_id']]={**item,'execution':dict(execution)}
                if len(items)>128:raise PermissionError('maintenance_audit_replay_projection_bound')
            cursor=page['next_after']
            if cursor is None:
                value={'schema':'dsh-maintenance-audit-replay/v1','runtime_id':snapshot['runtime_id'],
                    'config_revision':snapshot['config_revision'],'bootstrap_sha256':bootstrap,
                    'items':[items[k] for k in sorted(items)]}
                canonical(value,524288)
                return value
            if type(cursor) is not int or cursor<=after:
                raise PermissionError('maintenance_audit_replay_cursor_invalid')
            after=cursor
        raise PermissionError('maintenance_audit_replay_projection_bound')

    def _complete_audit_replay_snapshot(self,principal,snapshot,before):
        if before is None:return snapshot
        if self._audit_replay_identity(principal,snapshot)!=before:
            raise PermissionError('maintenance_audit_replay_registry_changed')
        return {**snapshot,'maintenance_audit_replay':before}

    def preparation(self,subject,task):
        """One preparation projection, called only after fixed authority MAC."""
        from app.maintenance_delegation import validate_subject,canonical
        from dsh_plugin_runtime.host import Principal
        from dsh_plugin_runtime.client_context import TrustedClientContext
        validate_subject(subject)
        actor=self._projection_actor(subject)
        client=TrustedClientContext(subject['tenant_id'],subject['account_id'],subject['conversation'],
            'maintenance-preparation',subject['client_id'],'platform-maintenance')
        principal=Principal(subject['tenant_id'],subject['account_id'],frozenset(actor['permissions']),client)
        snapshot=self.governance.snapshot(principal);image=self.image_for()
        audit_replay=self._audit_replay_identity(principal,snapshot)
        preservation=self.projections.preservation(actor)
        rows=self.projections.activity(actor)
        activity={}
        for kind in ('conversations','tasks'):
            activity[kind]={'count':len(rows[kind]),'busy':sum(1 for row in rows[kind] if
                row.get('turn_busy') or row.get('status') in {'running','streaming','pending','cancelling','executing'} or
                (row.get('active_run') or {}).get('status') in {'running','streaming','pending','cancelling','executing'})}
        raw_capacity=self.projections.readers['capacity'](actor)
        capacity={'error':raw_capacity.get('error')}
        if capacity['error'] is not None and type(capacity['error']) is not str:
            raise PermissionError('maintenance_capacity_metadata_invalid')
        for kind in ('conversation','model'):
            row=raw_capacity.get(kind)
            if row is None and kind=='model':capacity[kind]=None;continue
            if type(row) is not dict or any(type(row.get(k)) is not int or row[k]<0 for k in ('active','waiting')):
                raise PermissionError('maintenance_capacity_metadata_invalid')
            capacity[kind]={k:row[k] for k in ('active','waiting')}
        reader = getattr(self.governance, 'read_platform_selection', None)
        selected = None
        if callable(reader):
            selected = reader(principal)
            if (type(selected) is not dict or set(selected) != {'binding', 'owner_sha256', 'selection'}
                    or type(selected['binding']) is not dict
                    or set(selected['binding']) != {'backend', 'sdk', 'build_root'}
                    or selected['binding']['sdk']['sha256'] != image['sdk']
                    or selected['selection'] is None):
                raise PermissionError('maintenance_web_selection_unavailable')
        prepared_snapshot=self._complete_audit_replay_snapshot(principal,snapshot,audit_replay)
        after=self.governance.snapshot(principal)
        self._projection_actor(subject)
        if (canonical({k:v for k,v in snapshot.items() if k!='observed_at'},1048576)!=
                canonical({k:v for k,v in after.items() if k!='observed_at'},1048576) or self.image_for()!=image):
            raise PermissionError('maintenance_preparation_target_changed')
        result = {'schema':'dsh-maintenance-preparation-value/v1','image':image,
            'snapshot':prepared_snapshot,'preservation':preservation,'capacity':capacity,'activity':activity}
        if selected is not None: result['platform_selection'] = selected
        return result

    def projection(self,token,plan_digest,kind,parameters):
        from dsh_plugin_runtime.host import Principal
        from dsh_plugin_runtime.client_context import TrustedClientContext
        if not callable(self.resolve_projection) or self.projections is None:
            raise PermissionError('maintenance_projection_not_installed')
        allowed={'snapshot':set(),'capacity':set(),'activity':set(),'preservation':set(),
            'entry_idle':{'entry_id','expected_revision'},'hosted_identity':{'provider_id'}}
        if kind not in allowed or type(parameters) is not dict or set(parameters)!=allowed[kind]:
            raise PermissionError('maintenance_projection_not_permitted')
        context=self.resolve_projection(token,plan_digest,kind)
        if (type(context) is not dict or context.get('schema')!='dsh-maintenance-projection-context/v1' or
                context.get('binding')!=self.binding or context.get('plan_digest')!=plan_digest or context.get('kind')!=kind or
                self.image_for()!=context['expected_image']):
            raise PermissionError('maintenance_projection_target_changed')
        subject=context['subject'];actor=self._projection_actor(subject)
        client=TrustedClientContext(subject['tenant_id'],subject['account_id'],subject['conversation'],
            'maintenance:'+context['delegation_id'],subject['client_id'],'platform-maintenance')
        principal=Principal(subject['tenant_id'],subject['account_id'],frozenset(actor['permissions']),client)
        snapshot=self.governance.snapshot(principal)
        if snapshot.get('runtime_id')!=context['runtime_id']:
            raise PermissionError('maintenance_projection_runtime_changed')
        if kind=='snapshot':
            audit_replay=self._audit_replay_identity(principal,snapshot)
            value=self._complete_audit_replay_snapshot(principal,snapshot,audit_replay)
            if audit_replay is not None:self._projection_actor(subject)
        elif kind=='preservation':value=self.projections.preservation(actor)
        elif kind=='activity':value=self.projections.activity(actor)
        elif kind=='capacity':value=self.projections.readers['capacity'](actor)
        elif kind=='entry_idle':
            if (parameters['expected_revision']!=snapshot['config_revision'] or
                    not any(n.get('entry_id')==parameters['entry_id'] and
                        (n.get('instance') or {}).get('state')=='ACTIVE' for n in snapshot['nodes'])):
                raise PermissionError('maintenance_idle_preview_anchor_changed')
            value=self.governance.preview({'operation':'enable',**parameters,'cascade':False},principal)
        else:
            provider=parameters['provider_id']
            if type(provider) is not str or not any(n.get('registration_id')==provider for n in snapshot['nodes']):
                raise PermissionError('maintenance_identity_provider_not_registered')
            value=self.projections.readers['hosted_identity'](actor,provider)
        after=self.governance.snapshot(principal)
        if (any(after.get(k)!=snapshot.get(k) for k in ('runtime_id','config_revision')) or
                self.image_for()!=context['expected_image'] or
                self.resolve_projection(token,plan_digest,kind)!=context):
            raise PermissionError('maintenance_projection_changed_during_read')
        from dsh_plugin_runtime.cordis_governance_client import CordisGovernanceClient
        return {'schema':'dsh-maintenance-projection/v1','subject':subject,'kind':kind,
            'image':context['expected_image'],'runtime_id':context['runtime_id'],'value':value,
            'owner_key':CordisGovernanceClient.owner_key(principal)}

    def execute(self,token,plan_digest,action):
        from app.maintenance_delegation import canonical,validate_web_request,validate_web_preview,validate_web_result
        from dsh_plugin_runtime.host import Principal
        from dsh_plugin_runtime.client_context import TrustedClientContext
        reply=self.dispatch(token,plan_digest,action)
        if reply.get('dispatch') is False:
            if reply.get('state')=='running':
                raise PermissionError('maintenance_result_unknown_read_receipt')
            return {k:reply[k] for k in ('state','result')}
        dispatched=False
        try:
            context=reply['context'];subject=context['subject']
            if (context['binding']!=self.binding or context['action']!=action
                    or self.image_for() not in (context['base'],context['target'])):
                raise PermissionError('maintenance_target_image_changed')
            actor=self.account_lookup(subject['account_id'])
            if (type(actor) is not dict or actor.get('disabled')
                    or actor.get('status')=='disabled'
                    or actor.get('account_id')!=subject['account_id']
                    or actor.get('tenant_id')!=subject['tenant_id']
                    or 'platform:admin' not in actor.get('permissions',[])):
                raise PermissionError('maintenance_live_target_account_required')
            client=TrustedClientContext(subject['tenant_id'],subject['account_id'],
                subject['conversation'],'maintenance:'+reply['delegation_id'],
                subject['client_id'],'platform-maintenance')
            principal=Principal(subject['tenant_id'],subject['account_id'],
                frozenset(actor['permissions']),client)
            parameters=action['parameters'];kind=action['kind']
            if kind=='snapshot' and parameters.get('operation')=='snapshot':
                result=self.governance.snapshot(principal)
                if (result.get('runtime_id')!=parameters['expected_runtime_id'] or
                        result.get('config_revision')!=parameters['expected_config_revision']):
                    raise PermissionError('maintenance_target_runtime_changed')
            elif kind=='preview' and parameters.get('operation')=='web.selection.preview':
                body = validate_web_request(parameters['body'], context['base'])
                dispatched = True
                result = self.governance.preview_platform_selection(body, principal)
                validate_web_preview(body, result)
            elif kind=='apply' and parameters.get('operation')=='web.selection.apply':
                preview = context['preview']
                if type(preview) is not dict: raise PermissionError('maintenance_same_plan_preview_required')
                body = validate_web_request(preview['request'], context['base'])
                validate_web_preview(body, preview)
                dispatched = True
                result = self.governance.apply_platform_selection({'preview_id': preview['preview_id'],
                    'expected_revision': preview['expected_revision']}, principal)
                validate_web_result(body, preview, result)
            elif kind=='preview' and parameters.get('operation')=='catalog.preview':
                body=parameters['body']
                if (body.get('expected_catalog_sha256')!=context['base']['catalog'] or
                        body.get('target_catalog_sha256')!=context['target']['catalog']):
                    raise PermissionError('maintenance_catalog_target_changed')
                dispatched=True
                result=self.governance.catalog_preview(body,principal)
            elif kind=='apply' and parameters.get('operation')=='catalog.apply':
                preview=context['preview']
                if (type(preview) is not dict or
                        preview.get('new_catalog_sha256')!=context['target']['catalog']):
                    raise PermissionError('maintenance_same_plan_preview_required')
                dispatched=True
                result=self.governance.catalog_apply({'preview_id':preview['preview_id'],
                    'expected_revision':preview['config_revision']},principal)
                if result.get('application')=='unknown':
                    raise PermissionError('maintenance_result_unknown_read_receipt')
                return self.complete(token,plan_digest,action['id'],result,
                    success=result.get('application')=='applied')
            else:raise PermissionError('maintenance_target_operation_denied')
            canonical(result,524288)
        except (PermissionError,ValueError,KeyError,TypeError) as error:
            if not dispatched:
                self.complete(token,plan_digest,action['id'],
                    {'error':str(error) if isinstance(error,PermissionError) else 'maintenance_target_invalid'},
                    success=False)
            raise
        return self.complete(token,plan_digest,action['id'],result,success=True)


_STATE_FIELDS=frozenset({'schema','binding','nonce','issued_at','expires_at'})
_STATE_REQUEST=b'DSH_MAINTENANCE_TARGET_STATE_REQUEST_V1\x00'
_STATE_RESPONSE=b'DSH_MAINTENANCE_TARGET_STATE_RESPONSE_V1\x00'
_RUNTIME_STATE_REQUEST=b'DSH_MAINTENANCE_RUNTIME_STATE_REQUEST_V2\x00'
_RUNTIME_STATE_RESPONSE=b'DSH_MAINTENANCE_RUNTIME_STATE_RESPONSE_V2\x00'
_STATE_SCHEMA='dsh-maintenance-target-state-request/v1'
_RUNTIME_STATE_SCHEMA='dsh-maintenance-runtime-state-request/v2'


def _state_contract(local_facts):
    if local_facts:
        return (_RUNTIME_STATE_SCHEMA,'dsh-maintenance-runtime-state/v2',
                _RUNTIME_STATE_REQUEST,_RUNTIME_STATE_RESPONSE)
    return _STATE_SCHEMA,'dsh-maintenance-target-state/v1',_STATE_REQUEST,_STATE_RESPONSE


class TargetStateProof:
    def __init__(self,binding,key,*,read_state,clock=time.time,local_facts=False):
        self.binding=dict(binding);self.key=key;self.read_state=read_state;self.clock=clock
        self.contract=_state_contract(local_facts)

    def probe(self,packet):
        request_schema,response_schema,request_key,response_key=self.contract
        request=_maintenance_packet(packet,self.key,request_key,_STATE_FIELDS,self.clock)
        if (request['schema']!=request_schema or
                request['binding']!=self.binding):
            raise PermissionError('maintenance_target_state_mismatch')
        state=self.read_state()
        _maintenance_packet(packet,self.key,request_key,_STATE_FIELDS,self.clock)
        value={**request,'schema':response_schema,'state':state}
        return {'payload':value,'signature':_maintenance_mac(self.key,response_key,value)}


class RemoteTargetState:
    def __init__(self,binding,key,*,transport,clock=time.time,local_facts=False):
        self.binding=dict(binding);self.key=key;self.transport=transport;self.clock=clock
        self.contract=_state_contract(local_facts)

    def capture(self):
        import secrets
        now=int(self.clock())
        request_schema,_,request_key,_=self.contract
        request={'schema':request_schema,'binding':self.binding,
            'nonce':secrets.token_hex(16),'issued_at':now,'expires_at':now+5}
        packet={'payload':request,'signature':_maintenance_mac(self.key,request_key,request)}
        return {'request':request,'reply':self.transport(packet)}

    def verify(self,proof):
        request,reply=proof['request'],proof['reply']
        request_schema,response_schema,_,response_key=self.contract
        value=_maintenance_packet(reply,self.key,response_key,_STATE_FIELDS|{'state'},self.clock)
        if (value['schema']!=response_schema or
                set(request)!=_STATE_FIELDS or request.get('binding')!=self.binding or
                request.get('schema')!=request_schema or
                any(value[k]!=v for k,v in request.items() if k!='schema') or
                type(value['state']) is not dict):
            raise PermissionError('maintenance_target_state_mismatch')
        return value['state']

    def get(self):
        return self.verify(self.capture())


class FinishTakeoverAuditReadback(ColdTargetAuditProof):
    """Read the signed target state and the persisted source ledger."""
    def __init__(self,path,binding,state,receiver,*,local_facts=False):
        self.path=Path(path);self.binding=binding;self.state=state;self.receiver=receiver
        self.source_identity=self._identity()
        self.local_facts=local_facts
        self.field='facts' if local_facts else 'ack'
        self.schema=('dsh-finish-takeover-ledger-readback/v2' if local_facts else
                     'dsh-finish-takeover-audit-readback/v1')

    @classmethod
    def applies(cls,row,phase,action):
        return ('finish_takeover' in row and phase in {'begin','seal'} and
            action==row['plan']['actions'][-1] and action.get('kind')=='finish')

    def material(self,row,phase,action):
        from app.maintenance_delegation import canonical,digest
        if not self.applies(row,phase,action):
            raise PermissionError('maintenance_finish_takeover_audit_scope_changed')
        material=_cold_material(self.path,self.binding,row,phase,action)
        request={**material,'request_id':row['id'],'plan_digest':row['plan_digest'],'subject':row['subject']}
        rows=self._rows(request)
        evidence=_local_facts(rows) if self.local_facts else rows
        summary={'count':len(evidence),'sha256':digest(canonical(evidence,1048576))}
        scope=digest(canonical({'phase':phase,'row':digest(canonical(row,1048576)),'action':action}))
        return material,summary,scope,self.local_facts or all(r['delivered_at'] for r in rows)

    def prepare(self,row,phase,action):
        deadline=time.monotonic()+8
        while True:
            _,summary,scope,valid=self.material(row,phase,action)
            if valid:break
            if time.monotonic()>=deadline:raise PermissionError('maintenance_audit_ack_not_persisted')
            time.sleep(.15)  # Only the existing target delivery worker writes ACKs.
        target=self.state.capture()
        return {'schema':self.schema,'scope':scope,self.field:summary,
            'target':target,'receiver':self.state.verify(target)['receiver']}

    def ready(self,proof,row,phase,action):
        material,summary,scope,valid=self.material(row,phase,action)
        target=self.state.verify(proof['target'])
        if (set(proof)!={'schema','scope',self.field,'target','receiver'} or proof['schema']!=self.schema or
                proof['scope']!=scope or proof[self.field]!=summary or not valid or
                target['runtime_id']!=material['expected_runtime_id'] or target['image'] not in material['images'] or
                proof['receiver']!=target['receiver'] or target['receiver']!=self.receiver(row,phase,action)):
            raise PermissionError('maintenance_finish_takeover_audit_readback_changed')
        return proof


_PREPARATION_REQUEST=b'dsh-maintenance-preparation-request/v1\0'
_PREPARATION_RESPONSE=b'dsh-maintenance-preparation-response/v1\0'
_PREPARATION_FIELDS=frozenset({'schema','binding','subject','task','nonce','issued_at','expires_at'})


class TargetPreparationProof:
    """Only a trusted fixed authority can request the single preparation bundle."""
    def __init__(self,binding,key,*,read,clock=time.time):
        self.binding=dict(binding);self.key=key;self.read=read;self.clock=clock

    def probe(self,packet):
        from app.maintenance_delegation import validate_subject,canonical
        request=_maintenance_packet(packet,self.key,_PREPARATION_REQUEST,_PREPARATION_FIELDS,self.clock)
        if (request['schema']!='dsh-maintenance-preparation-request/v1' or
                request['binding']!=self.binding):
            raise PermissionError('maintenance_preparation_realm_changed')
        validate_subject(request['subject'])
        task=request['task']
        if (type(task) is not dict or set(task)!={'id','generation'} or
                type(task['id']) is not str or not re.fullmatch(r'TASK-[0-9]{6}',task['id']) or
                type(task['generation']) is not int or task['generation']<1):
            raise PermissionError('maintenance_invalid_task')
        value=self.read(request['subject'],task)
        # Sign the exact bounded value digest, not an oversized MAC envelope.
        raw=canonical(value,1048576)
        _maintenance_packet(packet,self.key,_PREPARATION_REQUEST,_PREPARATION_FIELDS,self.clock)
        proof={**request,'schema':'dsh-maintenance-preparation-proof/v1',
            'value_sha256':hashlib.sha256(raw).hexdigest()}
        return {'payload':proof,'signature':_maintenance_mac(self.key,_PREPARATION_RESPONSE,proof),'value':value}


class RemotePreparation:
    def __init__(self,binding,key,*,transport,clock=time.time):
        self.binding=dict(binding);self.key=key;self.transport=transport;self.clock=clock

    def get(self,subject,task):
        import secrets
        from app.maintenance_delegation import canonical
        now=int(self.clock())
        request={'schema':'dsh-maintenance-preparation-request/v1','binding':self.binding,
            'subject':subject,'task':task,'nonce':secrets.token_hex(16),'issued_at':now,'expires_at':now+5}
        reply=self.transport({'payload':request,'signature':_maintenance_mac(self.key,_PREPARATION_REQUEST,request)})
        if type(reply) is not dict or set(reply)!={'payload','signature','value'}:
            raise PermissionError('maintenance_preparation_invalid')
        value=_maintenance_packet({k:reply[k] for k in ('payload','signature')},self.key,
            _PREPARATION_RESPONSE,_PREPARATION_FIELDS|{'value_sha256'},self.clock)
        if (value['schema']!='dsh-maintenance-preparation-proof/v1' or
                any(value[k]!=v for k,v in request.items() if k!='schema') or
                hashlib.sha256(canonical(reply['value'],1048576)).hexdigest()!=value['value_sha256']):
            raise PermissionError('maintenance_preparation_changed')
        return reply['value']


def validate_install_config(value,project_root):
    """Operator installation only; no HTTP caller chooses a root or issuer."""
    from urllib.parse import urlsplit
    from app.maintenance_delegation import BINDING_FIELDS,canonical
    fields={'schema','binding','store','authority_origin','target_origin','owner','receiver'}
    if type(value) is not dict or set(value)!=fields or value['schema']!='dsh-maintenance-install/v1':
        raise ValueError('maintenance_install_config_invalid')
    binding=value['binding']
    if (type(binding) is not dict or set(binding)!=BINDING_FIELDS or
            any(type(v) is not str or not 1<=len(v)<=500 for v in binding.values())):
        raise ValueError('maintenance_install_binding_invalid')
    root=Path(project_root).resolve();store=Path(value['store'])
    if (not store.is_absolute() or store!=root/'sandbox/platform-maintenance-authority/authority.sqlite3'
            or any(p.is_symlink() for p in (store,*store.parents))):
        raise ValueError('maintenance_install_store_invalid')
    authority=urlsplit(value['authority_origin'])
    if (authority.scheme!='https' or not authority.hostname or authority.path or
            authority.query or authority.fragment or authority.username or authority.password):
        raise ValueError('maintenance_install_authority_invalid')
    if value['target_origin']!='http://127.0.0.1:8000':
        raise ValueError('maintenance_install_target_invalid')
    owner=value['owner'];receiver=value['receiver']
    if (type(owner) is not dict or set(owner)!={'tenant_id','account_id'} or
            any(type(v) is not str or not 1<=len(v)<=200 for v in owner.values()) or
            type(receiver) is not dict or set(receiver)!={'receiver_id','expected_artifact'} or
            not re.fullmatch('[a-z][a-z0-9_-]{0,63}',str(receiver['receiver_id'])) or
            not re.fullmatch('[a-f0-9]{64}',str(receiver['expected_artifact']))):
        raise ValueError('maintenance_install_identity_invalid')
    return json.loads(canonical(value))


class FixedMaintenanceHTTP:
    """Fixed installation peer, bounded JSON, no proxy or redirects."""
    def __init__(self,origin):
        import urllib.request
        class NoRedirect(urllib.request.HTTPRedirectHandler):
            def redirect_request(self,*args,**kwargs):return None
        self.origin=origin;self.opener=urllib.request.build_opener(
            urllib.request.ProxyHandler({}),NoRedirect())

    def post(self,path,body,*,token=None,proof=None):
        import urllib.request,urllib.error
        from app.maintenance_delegation import canonical
        if path not in {'/api/v1/maintenance-target/state','/api/v1/maintenance-target/probe',
                '/api/v1/maintenance-target/preparation','/api/v1/maintenance-authority/projection-context',
                '/api/v1/maintenance-authority/identity','/api/v1/maintenance-authority/dispatch',
                '/api/v1/maintenance-authority/executor-result'}:
            raise PermissionError('maintenance_peer_operation_denied')
        headers={'Content-Type':'application/json','Accept':'application/json'}
        if token is not None:headers['Authorization']='Maintenance '+token
        if proof is not None:headers['X-DSH-Maintenance-Executor']=proof
        request=urllib.request.Request(self.origin+path,data=canonical(body,1048576),headers=headers)
        try:
            with self.opener.open(request,timeout=15) as reply:
                raw=reply.read(1048577)
                if len(raw)>1048576:raise ValueError('maintenance_peer_result_too_large')
                value=json.loads(raw)
                if type(value) is not dict:raise ValueError('maintenance_peer_result_invalid')
                return value
        except urllib.error.HTTPError as error:
            code=error.code;error.close()
            if code in (401,403,404):raise PermissionError('maintenance_peer_not_authorized') from None
            raise OSError('maintenance_peer_unavailable') from None
        except (urllib.error.URLError,TimeoutError):
            raise OSError('maintenance_peer_unavailable') from None


def compose_authority(app,config,*,project_root,client_access_path,identity,receipt_service,host_provider):
    """Install into the existing independent central; never another login service."""
    from app.maintenance_delegation import MaintenanceAuthority,read_executor_key
    from app.api.maintenance_delegation import mount_authority
    from app.maintenance_delegation_page import mount_page
    config=validate_install_config(config,project_root);binding=config['binding']
    fixed=receipt_service.binding
    if (binding['identity_instance']!=fixed['central_id'] or binding['project_id']!=fixed['project_id']
            or config['owner']!={k:fixed[k] for k in ('tenant_id','account_id')}):
        raise PermissionError('maintenance_install_identity_authority_changed')
    live=create_identity(identity.store.db_path,client_access_path,
        identity=identity,receipt_service=receipt_service,host_provider=host_provider)
    gate={}
    def audit_for(row,phase,action):
        return gate['finish'] if FinishTakeoverAuditReadback.applies(row,phase,action) else gate['audit']
    authority=MaintenanceAuthority(config['store'],binding,live_subject=live.live_subject,
        live_session=live.live_session,audit_queue=queue_audit_event,
        audit_prepare=lambda row,phase,action:audit_for(row,phase,action).prepare(row,phase,action),
        audit_ready=lambda proof,row,phase,action:audit_for(row,phase,action).ready(proof,row,phase,action))
    authority.bootstrap_executor();key=read_executor_key(authority.path.resolve(),binding)
    save_installation(authority.path,binding,key,config)
    policy=ReceiverBindingPolicy(authority.path,binding,key,config);authority.receiver_policy=policy
    info=authority.path.stat();peer=FixedMaintenanceHTTP(config['target_origin'])
    gate['audit']=MaintenanceAuditProof(binding,key,store=authority.path,
        source_identity={'device':info.st_dev,'inode':info.st_ino},receiver_binding=config['receiver'],
        probe=lambda packet:peer.post('/api/v1/maintenance-target/probe',packet),local_facts=True)
    gate['audit'].online.receiver_provider=policy.for_audit
    gate['audit'].cold.receiver_provider=policy.for_audit
    preparation=RemotePreparation(binding,key,transport=lambda packet:peer.post('/api/v1/maintenance-target/preparation',packet))
    authority.preparation_reader=preparation.get
    state_transport=lambda packet:peer.post('/api/v1/maintenance-target/state',packet)
    state=RemoteTargetState(binding,key,transport=state_transport,local_facts=True)
    gate['finish']=FinishTakeoverAuditReadback(authority.path,binding,state,policy.for_audit,local_facts=True)
    app.state.maintenance_client_audit=RemoteClientAudit(client_access_path,
        RemoteTargetState(binding,key,transport=state_transport),policy.current)
    mount_authority(app,authority,origin=config['authority_origin'],
        normal_auth=identity.get_current_account,tool_auth=live.tool_auth,target_info=state.get)
    mount_page(app)
    app.state.maintenance_authority=authority
    return authority


def installed_projection_readers(app):
    """Reuse these fixed mounted public producers with a trusted current actor.

    No caller path or generic ASGI proxy is accepted. Unknown producer changes
    fail closed instead of bypassing a new dependency or guessing arguments.
    """
    import inspect
    from fastapi.encoders import jsonable_encoder
    from fastapi.params import Depends
    def read(path,actor,**parameters):
        routes=[r for r in app.routes if getattr(r,'path',None)==path and 'GET' in (getattr(r,'methods',None) or set())]
        if len(routes)!=1:raise PermissionError('maintenance_projection_producer_missing')
        endpoint=routes[0].endpoint
        if inspect.iscoroutinefunction(endpoint):raise PermissionError('maintenance_projection_producer_changed')
        supplied=dict(parameters)
        for name,parameter in inspect.signature(endpoint).parameters.items():
            if name in {'account','acct','_acct'}:supplied[name]=actor
            elif name not in supplied and (parameter.default is inspect.Parameter.empty or isinstance(parameter.default,Depends)):
                raise PermissionError('maintenance_projection_producer_changed')
        result=endpoint(**supplied)
        if hasattr(result,'status_code'):
            raw=getattr(result,'body',None)
            if type(raw) is not bytes or len(raw)>1048576:
                raise PermissionError('maintenance_projection_response_invalid')
            if path.endswith('/identity'):
                value={'status':result.status_code,'body_sha256':hashlib.sha256(raw).hexdigest()}
                if result.status_code!=200:value['error_body']=json.loads(raw)
                return value
            if result.status_code!=200:raise PermissionError('maintenance_projection_producer_failed')
            return json.loads(raw)
        return jsonable_encoder(result)
    def conversations(actor):
        producer=getattr(app.state,'maintenance_conversation_reader',None)
        if not callable(producer):raise PermissionError('maintenance_readonly_metadata_not_installed')
        return producer(actor)
    return {
        'resources':lambda actor:read('/api/v1/resources',actor,include_archived=True),
        'categories':lambda actor:read('/api/v1/resource-categories',actor),
        'profiles':lambda actor:read('/api/v1/dialogue-profiles',actor),
        'conversations':conversations,
        'tasks':lambda actor:read('/api/v1/tasks',actor),
        'capacity':lambda actor:read('/api/v1/settings/model/capacity',actor),
        'hosted_identity':lambda actor,provider:read('/api/v1/hosted-plugins/{plugin_id}/identity',actor,plugin_id=provider)}


def _target_audit_source(config,identity_path):
    from app.security_audit import (AuditSource,register_platform_source,
        platform_source_receiver,platform_source_delivery)
    register_platform_source(identity_path,config['store'])
    register_platform_source(identity_path,Path(identity_path).with_name('client-access.sqlite3'))
    return AuditSource(config['store'],receiver_factory=lambda:platform_source_receiver(identity_path),
        register_source=lambda path:register_platform_source(identity_path,path),
        delivery_scope=lambda:platform_source_delivery(identity_path))


def compose_source_audit_target(app,*,project_root,identity_path,account_lookup):
    """Source host exposes only the existing signed audit-state read contract."""
    import os
    from app.maintenance_delegation import read_executor_key
    from app.api.maintenance_delegation import mount_target
    from app.security_audit import platform_source_receiver
    root=Path(project_root).resolve()
    path=root/'sandbox/platform-maintenance-authority/authority.sqlite3'
    if not path.exists():return None
    config=validate_install_config(read_installation(path),root)
    key=read_executor_key(Path(config['store']),config['binding'])
    policy=ReceiverBindingPolicy(Path(config['store']),config['binding'],key,config)
    _target_audit_source(config,identity_path)
    def current_state():
        selected=policy.current()
        if json.loads(os.environ.get('DSH_AUDIT_RECEIVER_BINDING','null'))!=selected:
            raise PermissionError('maintenance_client_audit_receiver_changed')
        actor=account_lookup(config['owner']['account_id'])
        if (not actor or actor.get('tenant_id')!=config['owner']['tenant_id']
                or 'platform:admin' not in actor.get('permissions',[])):
            raise PermissionError('maintenance_install_owner_not_current')
        receiver=platform_source_receiver(identity_path)
        audit=receiver.probe()
        actual={'receiver_id':selected['receiver_id'],'expected_artifact':receiver.artifact_digest}
        return {'schema':'dsh-source-audit-target/v1','mode':'workspace-source',
            'selected_receiver':selected,'receiver':actual,'audit':audit}
    state=TargetStateProof(config['binding'],key,read_state=current_state)
    mount_target(app,None,origin=config['target_origin'],state=state.probe)
    return state


def compose_target(app,config,*,project_root,identity_path,account_lookup,governance,image_for,receiver_policy=None,
                   audit_replay_page=None):
    from app.maintenance_delegation import read_executor_key,executor_mac
    from app.api.maintenance_delegation import mount_target
    from dsh_plugin_runtime.host import Principal
    config=validate_install_config(config,project_root);binding=config['binding']
    key=read_executor_key(Path(config['store']),binding)
    source=_target_audit_source(config,identity_path)
    audit=TargetAuditProof(config['store'],binding,key,receiver_binding=config['receiver'],
        image_for=image_for,local_facts=True)
    def current_state():
        actor=account_lookup(config['owner']['account_id'])
        if (not actor or actor.get('tenant_id')!=config['owner']['tenant_id'] or
                'platform:admin' not in actor.get('permissions',[])):
            raise PermissionError('maintenance_install_owner_not_current')
        snapshot=governance.snapshot(Principal(actor['tenant_id'],actor['account_id'],
            frozenset(actor['permissions'])))
        return {'image':image_for(),'runtime_id':snapshot['runtime_id'],
            'config_revision':snapshot['config_revision'],'receiver':config['receiver'],
            'installed_basis_contract':{'schema':'dsh-installed-basis-contract/v1',
                'promotion_schema':'dsh-installed-basis-promotion/v1',
                'acceptance_contract':'dsh-full-installation-acceptance/v1',
                'projection_schema':'dsh-installed-basis-projection/v1'},
            **({'receiver_contract':receiver_policy.metadata()} if receiver_policy is not None else {})}
    cold_audit=ColdTargetAuditProof(Path(config['store']),binding,key,
        receiver_binding=config['receiver'],image_for=image_for,local_facts=True,
        runtime_for=lambda:current_state()['runtime_id'])
    def audit_probe(packet):
        schema=packet.get('payload',{}).get('schema') if type(packet) is dict else None
        if schema==LocalOnlineAuditProof.REQUEST_SCHEMA:return audit.probe(packet)
        if schema==LocalColdAuditProof.REQUEST_SCHEMA:return cold_audit.probe(packet)
        raise PermissionError('maintenance_audit_contract_required')
    def legacy_audit_state():
        source.ready()
        return current_state()
    state=TargetStateProof(binding,key,read_state=current_state,local_facts=True)
    readiness=TargetStateProof(binding,key,read_state=legacy_audit_state)
    def state_probe(packet):
        schema=packet.get('payload',{}).get('schema') if type(packet) is dict else None
        if schema==_RUNTIME_STATE_SCHEMA:return state.probe(packet)
        if schema==_STATE_SCHEMA:return readiness.probe(packet)
        raise PermissionError('maintenance_target_state_mismatch')
    peer=FixedMaintenanceHTTP(config['authority_origin'])
    def dispatch(token,digest,action):
        return peer.post('/api/v1/maintenance-authority/dispatch',
            {'plan_digest':digest,'action':action},token=token)
    def complete(token,digest,operation_id,result,*,success):
        proof=executor_mac(key,binding,token,digest,operation_id,result,success)
        return peer.post('/api/v1/maintenance-authority/executor-result',
            {'plan_digest':digest,'operation_id':operation_id,'result':result,'success':success},
            token=token,proof=proof)
    executor=MaintenanceTargetExecutor(binding=binding,governance=governance,
        account_lookup=account_lookup,dispatch=dispatch,complete=complete,image_for=image_for,
        resolve_projection=lambda token,digest,kind:peer.post('/api/v1/maintenance-authority/projection-context',
            {'plan_digest':digest,'kind':kind},token=token),
        projections=MaintenanceProjections(installed_projection_readers(app)),audit_replay_page=audit_replay_page)
    preparation=TargetPreparationProof(binding,key,read=executor.preparation)
    mount_target(app,executor,origin=config['target_origin'],probe=audit_probe,state=state_probe,preparation=preparation.probe)
    app.state.maintenance_target=executor
    return executor


class RemoteClientAudit:
    """Central grant writes retain their original transaction/outbox/version.

    Main owns the fixed receiver and recovers this explicitly registered source.
    A remote readiness proof is required before a new grant; post-commit status
    reads the original source and never invents an ACK or repeats a mutation.
    Revocation does not need this online probe.
    """
    def __init__(self,path,state,receiver):
        self.path=Path(path).resolve();self.state=state;self.receiver=receiver if callable(receiver) else dict(receiver)

    def ready(self):
        value=self.state.get()
        receiver=self.receiver() if callable(self.receiver) else self.receiver
        actual=value.get('receiver')
        if 'mode' in value or value.get('schema')=='dsh-source-audit-target/v1':
            audit=value.get('audit')
            valid=(set(value)=={'schema','mode','selected_receiver','receiver','audit'}
                and value['schema']=='dsh-source-audit-target/v1' and value['mode']=='workspace-source'
                and value['selected_receiver']==receiver
                and type(actual) is dict and set(actual)=={'receiver_id','expected_artifact'}
                and actual['receiver_id']==receiver['receiver_id']
                and type(actual['expected_artifact']) is str
                and re.fullmatch('[a-f0-9]{64}',actual['expected_artifact'])
                and type(audit) is dict and set(audit)=={'ready','storage_version'}
                and audit['ready'] is True and type(audit['storage_version']) is str
                and re.fullmatch('[A-Za-z0-9_.-]{1,80}',audit['storage_version']))
        else:
            valid=actual==receiver
        if not valid:
            raise ValueError('maintenance_client_audit_receiver_changed')
        return {'storage_protocol':'source-outbox-v1','receiver':dict(actual)}

    def drain_outbox(self,path,*,limit=100,event_id=None):
        if Path(path).resolve()!=self.path:
            raise PermissionError('maintenance_client_audit_source_changed')
        with closing(sqlite3.connect(self.path.as_uri()+'?mode=ro',uri=True,timeout=.25)) as db:
            pending=db.execute('SELECT COUNT(*) FROM security_audit_outbox WHERE delivered_at IS NULL').fetchone()[0]
        return {'delivered':0,'pending':pending}


_INSTALL_DOMAIN=b'DSH_MAINTENANCE_INSTALLATION_V1\x00'


def save_installation(path,binding,key,config):
    """Normal installation persists the explicit selection in its own store.

    A target never discovers trust from directory names or enumerates stores.
    Its one fixed platform store must contain this authenticated installation
    record, the same realm and the original private executor key.
    """
    from app.maintenance_delegation import canonical
    packet={'config':config,'signature':_maintenance_mac(key,_INSTALL_DOMAIN,config)}
    with closing(sqlite3.connect(path)) as db, db:
        db.execute('PRAGMA synchronous=FULL')
        db.execute('CREATE TABLE IF NOT EXISTS maintenance_installation(singleton INTEGER PRIMARY KEY CHECK(singleton=1),body TEXT NOT NULL)')
        old=db.execute('SELECT body FROM maintenance_installation WHERE singleton=1').fetchone()
        raw=canonical(packet).decode()
        if old is not None and old[0]!=raw:
            raise PermissionError('maintenance_installation_changed')
        if config['binding']!=binding:raise PermissionError('maintenance_installation_changed')
        db.execute('INSERT OR IGNORE INTO maintenance_installation VALUES(1,?)',(raw,))


def read_installation(path):
    import hmac
    from app.maintenance_delegation import read_executor_key
    path=Path(path)
    with closing(sqlite3.connect(path.as_uri()+'?mode=ro',uri=True,timeout=.25)) as db:
        row=db.execute('SELECT body FROM maintenance_binding WHERE singleton=1').fetchone()
        if row is None:raise PermissionError('maintenance_installation_required')
        binding=json.loads(row[0])
        row=db.execute('SELECT body FROM maintenance_installation WHERE singleton=1').fetchone()
    key=read_executor_key(path,binding)
    if row is None:raise PermissionError('maintenance_installation_required')
    value=json.loads(row[0])
    if (type(value) is not dict or set(value)!={'config','signature'} or
            type(value['config']) is not dict or value['config'].get('binding')!=binding or
            type(value['signature']) is not str or not hmac.compare_digest(
                value['signature'],_maintenance_mac(key,_INSTALL_DOMAIN,value['config']))):
        raise PermissionError('maintenance_installation_changed')
    return value['config']



class ReceiverBindingPolicy:
    """One authenticated installation, exact approved transitions and sealed baseline.

    Original installation bytes stay immutable. Provisional bindings never
    authorize client grants; only the actual audited seal advances the baseline.
    """
    DOMAIN=b'DSH_MAINTENANCE_RECEIVER_BINDING_V1\0'

    def __init__(self,path,binding,key,config,*,clock=time.time):
        from app.maintenance_delegation import canonical,digest
        self.path=Path(path).resolve();self.binding=dict(binding);self.key=key;self.config=dict(config)
        if read_installation(self.path)!=config or config['binding']!=binding:
            raise PermissionError('maintenance_receiver_installation_changed')
        self.installation=digest(canonical(config));self.clock=clock
        with closing(sqlite3.connect(self.path)) as db,db:
            db.execute('CREATE TABLE IF NOT EXISTS maintenance_receiver_approvals(request_id TEXT PRIMARY KEY,body TEXT NOT NULL)')
            db.execute('CREATE TABLE IF NOT EXISTS maintenance_receiver_commits(sequence INTEGER PRIMARY KEY AUTOINCREMENT,body TEXT NOT NULL)')

    def _packet(self,value):
        return {'payload':value,'signature':_maintenance_mac(self.key,self.DOMAIN,value)}

    def _unpack(self,raw):
        import hmac
        value=json.loads(raw)
        if (type(value) is not dict or set(value)!={'payload','signature'} or
                type(value['payload']) is not dict or type(value['signature']) is not str or
                not hmac.compare_digest(value['signature'],_maintenance_mac(self.key,self.DOMAIN,value['payload'])) or
                value['payload'].get('installation_sha256')!=self.installation or
                value['payload'].get('binding')!=self.binding):
            raise PermissionError('maintenance_receiver_record_changed')
        return value['payload']

    def _current(self,db):
        from app.maintenance_delegation import digest
        row=db.execute('SELECT sequence,body FROM maintenance_receiver_commits ORDER BY sequence DESC LIMIT 1').fetchone()
        if row is None:return dict(self.config['receiver']),self.installation
        value=self._unpack(row[1])
        if value.get('schema')!='dsh-maintenance-receiver-commit/v1' or value.get('sequence')!=row[0]:
            raise PermissionError('maintenance_receiver_record_changed')
        return dict(value['receiver']),digest(row[1])

    def current(self):
        with closing(sqlite3.connect(self.path.as_uri()+'?mode=ro',uri=True,timeout=.25)) as db:
            return self._current(db)[0]

    def metadata(self):
        with closing(sqlite3.connect(self.path.as_uri()+'?mode=ro',uri=True,timeout=.25)) as db:
            db.execute('BEGIN')
            receiver,baseline=self._current(db)
            last=db.execute('SELECT body FROM maintenance_receiver_commits ORDER BY sequence DESC LIMIT 1').fetchone()
            package=self._unpack(last[0]).get('package_sha256') if last else None
        return {'schema':'dsh-maintenance-receiver-policy/v1','installation_sha256':self.installation,
            'baseline_sha256':baseline,'receiver':receiver,'package_sha256':package,
            'transition_schema':'dsh-maintenance-receiver-transition/v1'}

    def basis(self,db):
        return {'installation_sha256':self.installation,'receiver_commit_sha256':self._current(db)[1]}

    def request(self,db,row):
        value=row['plan']['receiver_transition'];receiver,baseline=self._current(db)
        last=db.execute('SELECT body FROM maintenance_receiver_commits ORDER BY sequence DESC LIMIT 1').fetchone()
        if last and self._unpack(last[0]).get('package_sha256')!=value['package_sha256']:
            raise PermissionError('maintenance_receiver_package_changed')
        if (value['installation_sha256']!=self.installation or value['baseline_sha256']!=baseline or
                value['receiver_id']!=receiver['receiver_id'] or
                value['before']['artifact_sha256']!=receiver['expected_artifact']):
            raise PermissionError('maintenance_receiver_baseline_changed')

    def approve(self,db,row):
        from app.maintenance_delegation import canonical
        self.request(db,row)
        payload={'schema':'dsh-maintenance-receiver-approval/v1','binding':self.binding,
            'installation_sha256':self.installation,'request_id':row['id'],'plan_digest':row['plan_digest'],
            'subject':row['subject'],'task':row['plan']['task'],'transition':row['plan']['receiver_transition']}
        db.execute('INSERT INTO maintenance_receiver_approvals VALUES(?,?)',
            (row['id'],canonical(self._packet(payload)).decode()))

    def _approved(self,db,row):
        record=db.execute('SELECT body FROM maintenance_receiver_approvals WHERE request_id=?',(row['id'],)).fetchone()
        if record is None:raise PermissionError('maintenance_receiver_approval_required')
        from app.maintenance_delegation import canonical,digest,validate_plan
        value=self._unpack(record[0])
        if digest(canonical(validate_plan(row['plan'],self.binding)))!=row['plan_digest']:
            raise PermissionError('maintenance_receiver_plan_changed')
        if (value.get('schema')!='dsh-maintenance-receiver-approval/v1' or
                any(value.get(k)!=row[k] for k in ('plan_digest','subject')) or
                value.get('request_id')!=row['id'] or value.get('task')!=row['plan']['task'] or
                value.get('transition')!=row['plan']['receiver_transition']):
            raise PermissionError('maintenance_receiver_approval_changed')
        self.request(db,row)
        return value['transition']

    def begin(self,db,row,action):
        self._approved(db,row)

    def _resolve(self,db,actual,image,request_id):
        baseline,_=self._current(db)
        if actual==baseline:return baseline
        target=json.loads(db.execute('SELECT body FROM maintenance_target WHERE singleton=1').fetchone()[0])
        identifier=request_id or target.get('lease')
        if (not identifier or target.get('lease')!=identifier or target.get('phase') not in {'stopped','rejoin_pending'}):
            raise PermissionError('maintenance_receiver_no_active_transition')
        record=db.execute('SELECT body FROM maintenance_requests WHERE id=?',(identifier,)).fetchone()
        if record is None:raise PermissionError('maintenance_receiver_approval_required')
        row=json.loads(record[0]);value=self._approved(db,row)
        expected={'receiver_id':value['receiver_id'],'expected_artifact':value['after']['artifact_sha256']}
        allowed=[a for a in row['plan']['actions'] if a['kind'] in {'start','restore'} and
            a['parameters']['image']==image and row['operations'].get(a['id'],{}).get('state') in {'running','succeeded'}]
        if (actual!=expected or image!=row['plan']['target'] or not allowed or
                row.get('state') not in {'active','closing'} or
                target['phase']=='rejoin_pending' and target.get('image')!=image):
            raise PermissionError('maintenance_receiver_unapproved_target')
        return expected

    def resolve(self,*,actual,image,request_id=None):
        with closing(sqlite3.connect(self.path.as_uri()+'?mode=ro',uri=True,timeout=.25)) as db:
            return self._resolve(db,actual,image,request_id)

    def for_audit(self,row,phase,action):
        with closing(sqlite3.connect(self.path.as_uri()+'?mode=ro',uri=True,timeout=.25)) as db:
            if 'receiver_transition' not in row['plan']:return self._current(db)[0]
            if phase=='confirm':
                self.request(db,row);return self._current(db)[0]
            value=self._approved(db,row)
            if phase in {'confirm','exchange'} or phase=='begin' and action['kind']!='finish':
                return {'receiver_id':value['receiver_id'],'expected_artifact':value['before']['artifact_sha256']}
            target=json.loads(db.execute('SELECT body FROM maintenance_target WHERE singleton=1').fetchone()[0])
            actual={'receiver_id':value['receiver_id'],'expected_artifact':value['after' if target.get('image')==row['plan']['target'] else 'before']['artifact_sha256']}
            return self._resolve(db,actual,target.get('image'),row['id'])

    def seal(self,db,row):
        from app.maintenance_delegation import canonical,digest
        value=self._approved(db,row);target=json.loads(db.execute('SELECT body FROM maintenance_target WHERE singleton=1').fetchone()[0])
        if target.get('lease')!=row['id'] or target.get('phase')!='rejoin_pending':
            raise PermissionError('maintenance_receiver_seal_required')
        image=target.get('image')
        if image==row['plan']['target']:which='after'
        elif image in row['plan']['restore']:which='before'
        else:raise PermissionError('maintenance_receiver_restoration_changed')
        expected={'receiver_id':value['receiver_id'],'expected_artifact':value[which]['artifact_sha256']}
        if row.get('audit_evidence',{}).get('receiver')!=expected:
            raise PermissionError('maintenance_receiver_final_ack_required')
        sequence=db.execute('SELECT COALESCE(MAX(sequence),0)+1 FROM maintenance_receiver_commits').fetchone()[0]
        packet=self._packet({'schema':'dsh-maintenance-receiver-commit/v1','binding':self.binding,
            'installation_sha256':self.installation,'sequence':sequence,'request_id':row['id'],
            'plan_digest':row['plan_digest'],'prior_sha256':value['baseline_sha256'],
            'receiver':expected,'image':image,'package_sha256':value['package_sha256'],
            'selection_sha256':value['selection_sha256'],'outcome':'committed' if which=='after' else 'restored',
            'proof_sha256':digest(canonical(row['audit_evidence'],16384))})
        db.execute('INSERT INTO maintenance_receiver_commits(sequence,body) VALUES(?,?)',(sequence,canonical(packet).decode()))

def _read_installed_audit_replay_page(services,principal,*,after,limit):
    # Resolve through the fixed platform host lease; no request selects a service.
    reader=getattr(services['audit_receipts'],'recovery_identity_page',None)
    if not callable(reader):raise PermissionError('maintenance_audit_replay_reader_unavailable')
    return reader(principal,after=after,limit=limit)


def compose_installed_target(app,*,project_root,source_root,identity_path,account_lookup,managed):
    """Product composition reads only the explicitly installed platform record."""
    import os
    import dsh_plugin_runtime
    root=Path(project_root).resolve();source=Path(source_root).resolve()
    path=root/'sandbox/platform-maintenance-authority/authority.sqlite3'
    if not path.exists():return None  # existing installations retain normal login
    config=validate_install_config(read_installation(path),root)
    actual_receiver=json.loads(os.environ.get('DSH_AUDIT_RECEIVER_BINDING','null'))
    manifest=source.parent/'manifest.json'
    raw=manifest.read_bytes();manifest_sha=hashlib.sha256(raw).hexdigest();parent=json.loads(raw)
    if (parent.get('platform_source_root')!=str(source) or parent.get('project_root')!=str(root)
            or parent['wheel']['sha256']!=os.environ.get('DSH_RUNTIME_WHEEL_SHA256')):
        raise PermissionError('maintenance_fixed_parent_required')
    # Only this trusted installed-target composition can bind public readers.
    # Request JSON, environment directory hints and preview bodies supply no refs.
    bind_selection=getattr(managed,'bind_platform_selection',None)
    if callable(bind_selection):
        bind_selection(backend={'path':str(manifest),'sha256':manifest_sha},
            sdk={key:parent['wheel'][key]for key in ('path','sha256')},build_root=str(root))
    native=Path(dsh_plugin_runtime.__file__).parent/'_native/SHA256.json'
    native_sha=hashlib.sha256(native.read_bytes()).hexdigest()
    def image():
        if (hashlib.sha256(manifest.read_bytes()).hexdigest()!=manifest_sha or
                hashlib.sha256(native.read_bytes()).hexdigest()!=native_sha):
            raise PermissionError('maintenance_fixed_parent_changed')
        catalog=managed.catalog_sha256
        if callable(catalog):catalog=catalog()
        if type(catalog) is not str or not re.fullmatch('[a-f0-9]{64}',catalog):
            raise PermissionError('maintenance_fixed_catalog_required')
        return {'source':parent['package_id'],'sdk':parent['wheel']['sha256'],
            'native':native_sha,'catalog':catalog,'capability':'dsh-maintenance.v1'}
    from app.maintenance_delegation import read_executor_key
    key=read_executor_key(path,config['binding'])
    policy=ReceiverBindingPolicy(path,config['binding'],key,config)
    selected=policy.resolve(actual=actual_receiver,image=image())
    def audit_replay_page(principal,*,after,limit):
        return _read_installed_audit_replay_page(managed.host.services,principal,after=after,limit=limit)
    return compose_target(app,{**config,'receiver':selected},project_root=root,identity_path=identity_path,
        account_lookup=account_lookup,governance=managed.governance,image_for=image,receiver_policy=policy,
        audit_replay_page=audit_replay_page)
