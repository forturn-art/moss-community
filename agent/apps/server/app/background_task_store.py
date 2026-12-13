"""Host-only background bindings in the existing task JSON; no schema creation.

All mutations use one short checked transaction, including CAS and slot limits.
This persistence is not a public grant issuer or an already connected scheduler.
"""
from contextlib import closing, contextmanager
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import sqlite3
import time
import uuid

KEY='_platform_background'
EXTERNAL_KEY='_platform_external_background'


def is_background_task(value):
    payload=value if isinstance(value,dict) else getattr(value,'input',None)
    return isinstance(payload,dict) and (KEY in payload or EXTERNAL_KEY in payload)


def _text(value):
    return isinstance(value,str) and bool(value) and len(value)<=200 and not any(ord(c)<32 for c in value)


def _schedule(value):
    if not isinstance(value,dict):raise ValueError('invalid_background_schedule')
    allowed={'type','at','timezone'}|({'weekday'} if value.get('type')=='weekly' else set())
    if (set(value)!=allowed or value.get('type') not in ('daily','weekly') or value.get('timezone')!='Asia/Shanghai'
        or not isinstance(value.get('at'),str) or not re.fullmatch(r'(?:[01][0-9]|2[0-3]):[0-5][0-9]',value['at'])
        or value['type']=='weekly' and (type(value.get('weekday')) is not int or not 0<=value['weekday']<=6)):
        raise ValueError('invalid_background_schedule')
    return dict(value)


class BackgroundTaskStore:
    def __init__(self,db_path):self.db_path=Path(db_path)

    def conversation_activities(self, conversation_ids, tenant, owner):
        """Compact account-private activity from host-owned continuation records.

        This is presentation only: no plugin calls, recovery, lock changes, or
        output loading. Cleanup may have a finish timestamp while draining.
        """
        ids = list(dict.fromkeys(cid for cid in conversation_ids if isinstance(cid, str) and cid))
        if not ids or not tenant or not owner:
            return {}
        with closing(sqlite3.connect(self.db_path)) as conn:
            # Standalone conversation stores and older databases need no task
            # schema just to list chats. Do not initialize it in this read path.
            if not conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='task_run_record'").fetchone():
                return {}
            safe_input = "CASE WHEN json_valid(input) THEN input ELSE '{}' END"
            reference = f"json_extract({safe_input}, '$.plugin_continuation.conversation_ref')"
            rows = conn.execute(f"""
                SELECT {reference}, MAX(CASE status WHEN 'running' THEN 2 ELSE 1 END)
                FROM task_run_record
                WHERE tenant=? AND owner_account_id=?
                    AND status IN ('running','cleanup_pending')
                    AND {reference} IN (SELECT value FROM json_each(?))
                GROUP BY {reference}
                """, (tenant, owner, json.dumps(ids))).fetchall()
        return {cid: 'running' if priority == 2 else 'cleanup_pending' for cid, priority in rows}

    @staticmethod
    def _external_view(row):
        if row is None:return None
        payload=json.loads(row['input'])
        if set(payload)!={EXTERNAL_KEY} or not isinstance(payload[EXTERNAL_KEY],dict):
            raise PermissionError('background_task_not_found')
        return dict(payload[EXTERNAL_KEY],grant_id=row['id'],tenant=row['tenant'],owner=row['owner_account_id'])

    def external_grant_get(self,grant_id):
        if not isinstance(grant_id,str) or not re.fullmatch('[a-f0-9]{32}',grant_id):
            raise PermissionError('background_task_not_found')
        try:
            with closing(sqlite3.connect(self.db_path.resolve().as_uri()+'?mode=ro',uri=True,timeout=0)) as conn:
                conn.row_factory=sqlite3.Row
                return self._external_view(conn.execute('SELECT * FROM task WHERE id=?',(grant_id,)).fetchone())
        except sqlite3.OperationalError as error:
            if getattr(error,'sqlite_errorcode',None) in (sqlite3.SQLITE_BUSY,sqlite3.SQLITE_LOCKED):
                from dsh_plugin_runtime.background_tasks import AuthorityReadBusy
                raise AuthorityReadBusy() from None
            raise

    def external_active_grants(self,plugin_id,*,workspace_instance_id=None,identity=None):
        if not _text(plugin_id):raise ValueError('invalid_background_request')
        query="""SELECT * FROM task WHERE json_valid(input)
            AND json_extract(input,'$._platform_external_background.plugin_id')=?
            AND json_extract(input,'$._platform_external_background.state')='active'"""
        params=[plugin_id]
        if workspace_instance_id is None:
            query+=" AND json_type(input,'$._platform_external_background.execution_instance_id') IS NULL"
        else:
            query+=" AND tenant=? AND owner_account_id=? AND json_extract(input,'$._platform_external_background.instance_id')=?"
            params.extend((*identity,workspace_instance_id))
        with closing(sqlite3.connect(self.db_path.resolve().as_uri()+'?mode=ro',uri=True,timeout=0)) as conn:
            conn.row_factory=sqlite3.Row
            rows=conn.execute(query,params).fetchall()
            return [self._external_view(row) for row in rows]

    def external_grant_rebind_instance(self,grant,instance_id,*,execution_instance_id=None,check=lambda:None):
        """Trusted composition CAS; no owner, schedule, artifact or rights change."""
        self._external_binding(grant['tenant'],grant['owner'],grant['plugin_id'],grant['session_id'],
            grant['schedule_id'],instance_id,grant['artifact_digest'])
        with self._transaction(check) as conn:
            row=conn.execute('SELECT * FROM task WHERE id=?',(grant['grant_id'],)).fetchone()
            current=self._external_view(row)
            if current!=grant or current['state']!='active':raise ValueError('background_binding_changed')
            if execution_instance_id is not None:
                if (not _text(execution_instance_id) or current['instance_id']!=instance_id or
                    'execution_instance_id' not in current and current['instance_id']!=execution_instance_id):
                    raise ValueError('background_binding_changed')
            elif 'execution_instance_id' in current:
                raise ValueError('background_binding_changed')
            self._external_require_settled(conn,grant)
            # The creator's intent/revocation revision remains stable. Epoch is
            # the authority generation and invalidates every old run snapshot.
            changed=dict(current,instance_id=instance_id,epoch=current['epoch']+1)
            if execution_instance_id is not None:changed['execution_instance_id']=execution_instance_id
            saved={k:v for k,v in changed.items() if k not in {'grant_id','tenant','owner'}}
            conn.execute('UPDATE task SET input=? WHERE id=?',(json.dumps({EXTERNAL_KEY:saved},separators=(',',':')),grant['grant_id']))
        return changed

    @staticmethod
    def _external_binding(tenant,owner,plugin_id,session_id,schedule_id,instance_id,artifact_digest):
        if (any(not _text(v) for v in (tenant,owner,plugin_id,session_id,schedule_id,instance_id))
            or not isinstance(artifact_digest,str) or not re.fullmatch('[a-f0-9]{64}',artifact_digest)):
            raise ValueError('invalid_background_binding')

    def external_grant_create(self,*,tenant,owner,plugin_id,session_id,schedule_id,instance_id,
                              artifact_digest,action,permissions,services,execution_instance_id=None,check=lambda:None):
        self._external_binding(tenant,owner,plugin_id,session_id,schedule_id,instance_id,artifact_digest)
        if (not _text(action) or not isinstance(permissions,list) or not permissions
            or len(permissions)!=len(set(permissions)) or not set(permissions).issubset({'resource:query','task:run'})
            or 'task:run' not in permissions or not isinstance(services,list) or not services
            or len(services)!=len(set(services)) or 'background_tasks' not in services
            or len(services)>16 or any(not isinstance(v,str) or not re.fullmatch('[a-z][a-z_]{0,63}',v) for v in services)):
            raise ValueError('invalid_background_declaration')
        grant_id=uuid.uuid4().hex
        value={'plugin_id':plugin_id,'session_id':session_id,'schedule_id':schedule_id,'instance_id':instance_id,
            'artifact_digest':artifact_digest,'action':action,'permissions':sorted(permissions),'services':sorted(services),
            'revision':1,'epoch':1,'state':'active'}
        if execution_instance_id is not None:
            if not _text(execution_instance_id):raise ValueError('invalid_background_binding')
            value['execution_instance_id']=execution_instance_id
        with self._transaction(check) as conn:
            # A deleted/revoked ID is not authority for a newly created schedule.
            # Tombstones participate in this uniqueness check permanently.
            existing=conn.execute("SELECT input FROM task WHERE tenant=? AND owner_account_id=? AND json_valid(input) AND json_type(input,'$._platform_external_background')='object'",(tenant,owner)).fetchall()
            for row in existing:
                old=json.loads(row['input'])[EXTERNAL_KEY]
                bindings=[old,*old.get('binding_history',[])]
                if old.get('plugin_id')==plugin_id and any(all(binding.get(k)==value[k] for k in
                    ('session_id','schedule_id')) for binding in bindings):
                    raise ValueError('background_revision_conflict')
            if len(existing)>=128:raise ValueError('background_slot_limit')
            conn.execute("INSERT INTO task (id,name,capability_id,schedule,input,enabled,last_run_at,next_run_at,created_at,tenant,owner_account_id,status) VALUES (?,?,'','{}',?,0,NULL,NULL,?,?,?,'paused')",
                (grant_id,plugin_id+' external grant',json.dumps({EXTERNAL_KEY:value},separators=(',',':')),
                 datetime.now(timezone.utc).isoformat(),tenant,owner))
        return dict(value,grant_id=grant_id,tenant=tenant,owner=owner)

    @staticmethod
    def _external_require_settled(conn,grant):
        pending=conn.execute("SELECT input FROM task_run_record WHERE tenant=? AND owner_account_id=? AND status IN ('running','cleanup_pending') AND finished_at=''",(grant['tenant'],grant['owner'])).fetchall()
        for record in pending:
            saved=json.loads(record['input']).get(EXTERNAL_KEY,{})
            if any(item[0]==grant['grant_id'] for item in saved.get('occurrences',[])):
                raise ValueError('background_cleanup_pending')

    def _external_change(self,grant_id,tenant,owner,expected_revision,change,check,*,duplicate=None):
        with self._transaction(check) as conn:
            row=conn.execute('SELECT * FROM task WHERE id=? AND tenant=? AND owner_account_id=?',(grant_id,tenant,owner)).fetchone()
            if row is None:raise PermissionError('background_task_not_found')
            value=self._external_view(row)
            if type(expected_revision) is not int or expected_revision<1:raise ValueError('background_revision_conflict')
            if duplicate is not None and duplicate(value):return dict(value,migration_status='duplicate')
            if value['revision']!=expected_revision:raise ValueError('background_revision_conflict')
            changed=change(dict(value),conn)
            changed['revision']=value['revision']+1;changed['epoch']=value['epoch']+1
            saved={k:v for k,v in changed.items() if k not in {'grant_id','tenant','owner'}}
            conn.execute("UPDATE task SET input=?,enabled=0,next_run_at=NULL,status='paused' WHERE id=?",
                (json.dumps({EXTERNAL_KEY:saved},separators=(',',':')),grant_id))
        return changed

    def external_grant_revoke(self,grant_id,tenant,owner,expected_revision,*,check=lambda:None):
        return self._external_change(grant_id,tenant,owner,expected_revision,
            lambda value,conn:dict(value,state='revoked'),check)

    def _external_schedule_change(self,value,conn,*,session_id,schedule_id,instance_id,artifact_digest):
        self._external_binding(value['tenant'],value['owner'],value['plugin_id'],session_id,schedule_id,instance_id,artifact_digest)
        if schedule_id==value['schedule_id']:raise ValueError('invalid_background_binding')
        if 'execution_instance_id' in value and (instance_id!=value['instance_id'] or artifact_digest!=value['artifact_digest']):
            raise ValueError('background_binding_changed')
        rows=conn.execute("SELECT id,input FROM task WHERE tenant=? AND owner_account_id=? AND json_valid(input) AND json_type(input,'$._platform_external_background')='object'",(value['tenant'],value['owner'])).fetchall()
        for row in rows:
            other=json.loads(row['input'])[EXTERNAL_KEY]
            bindings=[other,*other.get('binding_history',[])]
            if other.get('plugin_id')==value['plugin_id'] and any(binding.get('session_id')==session_id
                and binding.get('schedule_id')==schedule_id for binding in bindings):
                raise ValueError('background_revision_conflict')
        history=value.get('binding_history',[])
        if len(history)>=32:raise ValueError('background_slot_limit')
        return dict(value,session_id=session_id,schedule_id=schedule_id,instance_id=instance_id,
            artifact_digest=artifact_digest,state='active',binding_history=[*history,
                {k:value[k] for k in ('session_id','schedule_id','instance_id','execution_instance_id','artifact_digest','epoch') if k in value}])

    def external_grant_rebind(self,grant_id,tenant,owner,expected_revision,*,session_id,schedule_id,
                              instance_id,artifact_digest,check=lambda:None):
        def change(value,conn):return self._external_schedule_change(value,conn,session_id=session_id,
            schedule_id=schedule_id,instance_id=instance_id,artifact_digest=artifact_digest)
        return self._external_change(grant_id,tenant,owner,expected_revision,change,check)

    def external_grant_migrate(self,grant_id,tenant,owner,expected_revision,*,old_session_id,old_schedule_id,
                               session_id,schedule_id,instance_id,artifact_digest,check=lambda:None):
        if any(not _text(v) for v in (old_session_id,old_schedule_id,session_id,schedule_id)):
            raise ValueError('invalid_background_binding')
        receipt={'old_session_id':old_session_id,'old_schedule_id':old_schedule_id,
            'session_id':session_id,'schedule_id':schedule_id,'expected_revision':expected_revision}
        def duplicate(value):
            return (value['state']=='active' and value.get('last_migration')==receipt
                and value['revision']==expected_revision+1 and value['session_id']==session_id
                and value['schedule_id']==schedule_id and value['instance_id']==instance_id
                and value['artifact_digest']==artifact_digest)
        def change(value,conn):
            if (value['state']!='active' or value['session_id']!=old_session_id or value['schedule_id']!=old_schedule_id
                or value['instance_id']!=instance_id or value['artifact_digest']!=artifact_digest):
                raise ValueError('background_binding_changed')
            self._external_require_settled(conn,value)
            return dict(self._external_schedule_change(value,conn,session_id=session_id,schedule_id=schedule_id,
                instance_id=instance_id,artifact_digest=artifact_digest),last_migration=receipt)
        result=self._external_change(grant_id,tenant,owner,expected_revision,change,check,duplicate=duplicate)
        return dict(result,migration_status=result.get('migration_status','migrated'))

    def external_run_begin(self,*,tenant,owner,plugin_id,instance_id,session_id,message_id,message_hash,
                           members,grants,handle_hash,count_limit,size_limit_bytes,check=lambda:None):
        from dsh_plugin_runtime.background_tasks import external_occurrence_facts
        facts=external_occurrence_facts(dict(session_id=session_id,message_id=message_id,message_hash=message_hash,members=members))
        if (not isinstance(grants,list) or not grants or len(grants)!=len(facts['members'])
            or not isinstance(handle_hash,str) or not re.fullmatch('[a-f0-9]{64}',handle_hash)):
            raise ValueError('invalid_background_request')
        with self._transaction(check) as conn:
            current=[]
            for supplied in grants:
                row=conn.execute('SELECT * FROM task WHERE id=? AND tenant=? AND owner_account_id=?',
                    (supplied['grant_id'],tenant,owner)).fetchone()
                grant=self._external_view(row)
                if grant is None:raise PermissionError('background_task_not_found')
                if grant!=supplied or grant['state']!='active':raise ValueError('background_binding_changed')
                if any(grant[k]!=v for k,v in (('plugin_id',plugin_id),('session_id',session_id),('instance_id',instance_id))):
                    raise PermissionError('background_scope_mismatch')
                current.append(grant)
            by_schedule={g['schedule_id']:g for g in current}
            if len(by_schedule)!=len(grants) or set(by_schedule)!={m['scheduleId'] for m in facts['members']}:
                raise ValueError('invalid_background_request')
            occurrences=[[by_schedule[m['scheduleId']]['grant_id'],by_schedule[m['scheduleId']]['epoch'],
                m['scheduleId'],m['scheduledAt']] for m in facts['members']]
            saved=dict(facts,plugin_id=plugin_id,instance_id=instance_id,occurrences=occurrences,handle_hash=handle_hash)
            if 'execution_instance_id' in current[0]:
                saved['execution_instance_id']=current[0]['execution_instance_id']
            records=conn.execute('SELECT * FROM task_run_record WHERE tenant=? AND owner_account_id=?',(tenant,owner)).fetchall()
            for row in records:
                old=json.loads(row['input']).get(EXTERNAL_KEY)
                if not isinstance(old,dict) or any(old.get(k)!=v for k,v in
                    (('plugin_id',plugin_id),('session_id',session_id))):continue
                if old.get('message_id')==message_id and old.get('message_hash')!=message_hash:
                    raise ValueError('background_occurrence_conflict')
                # Instance/epoch renewal cannot replay a consumed occurrence.
                # A migrated official schedule has a new exact schedule ID.
                consumed={(item[0],item[2],item[3]) for item in old.get('occurrences',[])}
                if old.get('message_id')==message_id or any((item[0],item[2],item[3]) in consumed for item in occurrences):
                    return {'created':False,'record_id':row['id'],'status':row['status']}
            if count_limit is not None and len(records)>=int(count_limit):raise ValueError('background_slot_limit')
            encoded=json.dumps({EXTERNAL_KEY:saved},separators=(',',':'))
            size=sum(len(r['input'].encode())+len(r['output'].encode()) for r in records)+len(encoded.encode())+2
            if size_limit_bytes is not None and size>int(size_limit_bytes):raise ValueError('background_slot_limit')
            record_id=uuid.uuid4().hex;now=datetime.now(timezone.utc).isoformat()
            conn.execute("INSERT INTO task_run_record (id,task_id,capability_id,input,output,created_at,tenant,owner_account_id,status,started_at,finished_at,is_trial,size_limit_bytes) VALUES (?,'','',?,'{}',?,?,?,'running',?,'',0,?)",
                (record_id,encoded,now,tenant,owner,now,size_limit_bytes))
        return {'created':True,'record_id':record_id,'status':'running'}

    def external_run_finish(self,record_id,tenant,owner,handle_hash,*,status,output,check=lambda:None):
        if status not in {'success','failed','stopped','cleanup_pending','unknown'}:raise ValueError('invalid_background_request')
        encoded=json.dumps(output,separators=(',',':'),allow_nan=False)
        if len(encoded.encode())>65536:raise ValueError('background_result_invalid')
        with self._transaction(check) as conn:
            row=conn.execute('SELECT * FROM task_run_record WHERE id=? AND tenant=? AND owner_account_id=?',(record_id,tenant,owner)).fetchone()
            if row is None or json.loads(row['input']).get(EXTERNAL_KEY,{}).get('handle_hash')!=handle_hash:
                raise PermissionError('background_run_required')
            if row['finished_at']:
                if row['status']!=status:raise ValueError('background_receipt_conflict')
                return row['status']
            finished='' if status=='cleanup_pending' else datetime.now(timezone.utc).isoformat()
            conn.execute('UPDATE task_run_record SET output=?,status=?,finished_at=? WHERE id=?',(encoded,status,finished,record_id))
        return status

    @contextmanager
    def _transaction(self,check):
        # Private transactions serialize through SQLite, never through a shared
        # Python store lock held across current-resource authority callbacks.
        from .store import _authority_read
        deadline=time.monotonic()+2;conn=None
        try:
            while True:
                check()
                if time.monotonic()>=deadline:raise ValueError('background_store_busy')
                try:
                    check();conn=sqlite3.connect(self.db_path.resolve().as_uri()+'?mode=rw',uri=True,timeout=0,isolation_level=None)
                    conn.row_factory=sqlite3.Row;conn.execute('BEGIN IMMEDIATE');break
                except sqlite3.OperationalError as error:
                    if conn is not None:conn.close();conn=None
                    if error.sqlite_errorcode not in (sqlite3.SQLITE_BUSY,sqlite3.SQLITE_LOCKED):raise
                    time.sleep(.01)
            with _authority_read(check):check()
            yield conn
            # BEGIN IMMEDIATE can coexist with a short read transaction.
            # A busy COMMIT keeps this transaction open: retry that commit,
            # never replay the body, and retain the original authority budget.
            while True:
                with _authority_read(check):
                    check()
                    if time.monotonic()>=deadline:raise ValueError('background_store_busy')
                    try:
                        conn.commit()
                        break
                    except sqlite3.OperationalError as error:
                        if error.sqlite_errorcode not in (sqlite3.SQLITE_BUSY,sqlite3.SQLITE_LOCKED):raise
                time.sleep(.01)
        except sqlite3.OperationalError as error:
            if getattr(error, "sqlite_errorcode", None) in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
                raise ValueError("background_store_busy") from None
            raise
        finally:
            if conn is not None:
                try:
                    if conn.in_transaction:conn.rollback()
                finally:conn.close()

    @staticmethod
    def _view(row):
        if row is None:return None
        payload=json.loads(row['input'])
        if set(payload)!={KEY} or not isinstance(payload[KEY],dict):raise ValueError('invalid_background_binding')
        binding=dict(payload[KEY]);binding.update(task_id=row['id'],enabled=bool(row['enabled']),task_status=row['status'],next_run_at=row['next_run_at'],schedule=json.loads(row['schedule']))
        return binding

    def get(self,task_id,tenant,owner):
        with closing(sqlite3.connect(self.db_path.resolve().as_uri()+'?mode=ro',uri=True,timeout=1)) as conn:
            conn.row_factory=sqlite3.Row
            row=conn.execute('SELECT * FROM task WHERE id=? AND tenant=? AND owner_account_id=?',(task_id,tenant,owner)).fetchone()
            return self._view(row)

    def configure(self,*,tenant,owner,plugin_id,resource_id,action,expected_revision,
                  configuration_revision,configuration_digest,artifact_digest,permissions,limits,schedule,check=lambda:None):
        if any(not _text(v) for v in (tenant,owner,plugin_id,resource_id,action,configuration_revision)):
            raise ValueError('invalid_background_binding')
        if type(expected_revision) is not int or expected_revision<0:raise ValueError('invalid_background_revision')
        if any(not isinstance(v,str) or not re.fullmatch('[a-f0-9]{64}',v) for v in (configuration_digest,artifact_digest)):
            raise ValueError('invalid_background_binding')
        if (not isinstance(permissions,list) or not permissions or len(permissions)>16
            or any(not isinstance(v,str) or not re.fullmatch('[a-z][a-z0-9_.:-]{0,100}',v)
                   or v not in {'resource:query','task:run'} for v in permissions)
            or len(set(permissions))!=len(permissions)):
            raise ValueError('invalid_background_permissions')
        if (not isinstance(limits,dict) or set(limits)!={'seconds','candidates'}
            or type(limits['seconds']) is not int or not 1<=limits['seconds']<=120
            or type(limits['candidates']) is not int or not 1<=limits['candidates']<=30):
            raise ValueError('invalid_background_limits')
        schedule=_schedule(schedule)
        task_id=str(uuid.uuid5(uuid.NAMESPACE_URL,json.dumps([tenant,owner,plugin_id,resource_id],separators=(',',':'))))
        from .store import compute_next_run
        with self._transaction(check) as conn:
            row=conn.execute('SELECT * FROM task WHERE id=?',(task_id,)).fetchone()
            old=self._view(row) if row else None
            if expected_revision!=(old['revision'] if old else 0):raise ValueError('background_revision_conflict')
            reserved=bool(conn.execute("SELECT 1 FROM task_run_record WHERE task_id=? AND status='running' LIMIT 1",(task_id,)).fetchone())
            if old and (old['state'] in {'revoking','cleanup_pending'} or row['status'] in {'running','stopping'} or reserved):
                raise ValueError('background_cleanup_pending')
            if row is None:
                count=conn.execute("SELECT COUNT(*) FROM task WHERE tenant=? AND owner_account_id=? AND json_valid(input) AND json_type(input,'$._platform_background')='object'",(tenant,owner)).fetchone()[0]
                if count>=4:raise ValueError('background_slot_limit')
            binding={'plugin_id':plugin_id,'resource_id':resource_id,'action':action,'revision':expected_revision+1,
                     'epoch':old['epoch']+1 if old else 1,'grant_id':uuid.uuid4().hex,'state':'active',
                     'configuration_revision':configuration_revision,'configuration_digest':configuration_digest,
                     'artifact_digest':artifact_digest,'permissions':sorted(permissions),'limits':dict(limits)}
            payload=json.dumps({KEY:binding},ensure_ascii=False,separators=(',',':'))
            enabled=bool(old and old['enabled']);next_run=compute_next_run(schedule) if enabled else None
            status='enabled' if enabled else 'paused'
            if row is None:
                conn.execute("INSERT INTO task (id,name,capability_id,schedule,input,enabled,last_run_at,next_run_at,created_at,tenant,owner_account_id,status,key_requirement,prompt,refined_prompt,capability_ids,project_id) VALUES (?,?,'',?,?,0,NULL,NULL,?,?,?,?,'','','','[]','')",(task_id,plugin_id+' '+action,json.dumps(schedule),payload,datetime.now(timezone.utc).isoformat(),tenant,owner,status))
            else:
                conn.execute('UPDATE task SET input=?,schedule=?,next_run_at=?,status=? WHERE id=?',(payload,json.dumps(schedule),next_run,status,task_id))
            result=self._view(conn.execute('SELECT * FROM task WHERE id=?',(task_id,)).fetchone())
        return result

    def revoke(self,task_id,tenant,owner,expected_revision,*,check=lambda:None):
        with self._transaction(check) as conn:
            row=conn.execute('SELECT * FROM task WHERE id=? AND tenant=? AND owner_account_id=?',(task_id,tenant,owner)).fetchone()
            if row is None:raise PermissionError('background_task_not_found')
            value=self._view(row)
            if type(expected_revision) is not int or value['revision']!=expected_revision:raise ValueError('background_revision_conflict')
            if value['state'] not in ('revoking','cleanup_pending','revoked'):
                value['epoch']+=1;value['revision']+=1;value['state']='revoking'
                payload={k:v for k,v in value.items() if k not in {'task_id','enabled','task_status','next_run_at','schedule'}}
                conn.execute('UPDATE task SET input=?,enabled=0,next_run_at=NULL,status=? WHERE id=?',
                    (json.dumps({KEY:payload}), 'stopping' if row['status']=='running' else 'paused',task_id))
            result=self._view(conn.execute('SELECT * FROM task WHERE id=?',(task_id,)).fetchone())
        return result

    def set_enabled(self,task_id,tenant,owner,expected_revision,enabled,*,check=lambda:None):
        if type(enabled) is not bool:raise ValueError('invalid_background_request')
        from .store import compute_next_run
        with self._transaction(check) as conn:
            row=conn.execute('SELECT * FROM task WHERE id=? AND tenant=? AND owner_account_id=?',(task_id,tenant,owner)).fetchone()
            if row is None:raise PermissionError('background_task_not_found')
            value=self._view(row)
            if type(expected_revision) is not int or value['revision']!=expected_revision:raise ValueError('background_revision_conflict')
            if value['state']!='active':raise ValueError('background_cleanup_pending')
            if row['status'] in {'running','stopping'} or self._running(conn,task_id):raise ValueError('background_cleanup_pending')
            payload={k:v for k,v in value.items() if k not in {'task_id','enabled','task_status','next_run_at','schedule'}}
            payload.update(revision=value['revision']+1,epoch=value['epoch']+1,grant_id=uuid.uuid4().hex)
            conn.execute('UPDATE task SET input=?,enabled=?,next_run_at=?,status=? WHERE id=?',
                (json.dumps({KEY:payload}),int(enabled),compute_next_run(json.loads(row['schedule'])) if enabled else None,
                 'enabled' if enabled else 'paused',task_id))
            result=self._view(conn.execute('SELECT * FROM task WHERE id=?',(task_id,)).fetchone())
        return result

    @staticmethod
    def _running(conn,task_id):
        return bool(conn.execute("SELECT 1 FROM task_run_record WHERE task_id=? AND status='running' LIMIT 1",(task_id,)).fetchone())

    def has_running(self,task_id,tenant,owner):
        with closing(sqlite3.connect(self.db_path.resolve().as_uri()+'?mode=ro',uri=True,timeout=1)) as conn:
            return bool(conn.execute("SELECT 1 FROM task_run_record WHERE task_id=? AND tenant=? AND owner_account_id=? AND status='running' LIMIT 1",(task_id,tenant,owner)).fetchone())

    def persist_drain(self,task_id,tenant,owner,epoch,state,*,check=lambda:None):
        if state not in {'revoking','cleanup_pending','revoked'}:raise ValueError('invalid_background_state')
        with self._transaction(check) as conn:
            row=conn.execute('SELECT * FROM task WHERE id=? AND tenant=? AND owner_account_id=?',(task_id,tenant,owner)).fetchone()
            if row is None:raise PermissionError('background_task_not_found')
            value=self._view(row)
            if type(epoch) is not int or value['epoch']!=epoch:raise ValueError('background_revision_conflict')
            if value['state'] not in {'revoking','cleanup_pending','revoked'}:raise ValueError('background_revision_conflict')
            if value['state']!='revoked':
                payload={k:v for k,v in value.items() if k not in {'task_id','enabled','task_status','next_run_at','schedule'}}
                payload['state']=state
                conn.execute('UPDATE task SET input=? WHERE id=?',(json.dumps({KEY:payload}),task_id))
            result=self._view(conn.execute('SELECT * FROM task WHERE id=?',(task_id,)).fetchone())
        return result


    def start_run(self,task_id,tenant,owner,grant_id,epoch,record_id,*,scheduled=False,check=lambda:None):
        with self._transaction(check) as conn:
            row=conn.execute('SELECT * FROM task WHERE id=? AND tenant=? AND owner_account_id=?',(task_id,tenant,owner)).fetchone()
            if row is None:raise PermissionError('background_task_not_found')
            value=self._view(row)
            if value['state']!='active' or value['grant_id']!=grant_id or value['epoch']!=epoch:
                raise ValueError('background_binding_changed')
            if scheduled and (not row['enabled'] or not row['next_run_at'] or row['next_run_at']>datetime.now(timezone.utc).isoformat()):
                raise ValueError('background_not_due')
            if not conn.execute("SELECT 1 FROM task_run_record WHERE id=? AND task_id=? AND tenant=? AND owner_account_id=? AND status='running'",(record_id,task_id,tenant,owner)).fetchone():
                raise ValueError('background_run_required')
            conn.execute("UPDATE task SET status='running' WHERE id=?",(task_id,))
        return value

    def finish_task_run(self,task_id,tenant,owner,grant_id,*,success,check=lambda:None):
        from .store import compute_next_run
        with self._transaction(check) as conn:
            row=conn.execute('SELECT * FROM task WHERE id=? AND tenant=? AND owner_account_id=?',(task_id,tenant,owner)).fetchone()
            if row is None:raise PermissionError('background_task_not_found')
            value=self._view(row)
            if value['grant_id']!=grant_id:raise ValueError('background_binding_changed')
            enabled=bool(success and row['enabled'] and value['state']=='active')
            conn.execute('UPDATE task SET status=?,enabled=?,last_run_at=?,next_run_at=? WHERE id=?',
                ('stopping' if value['state']=='cleanup_pending' else 'enabled' if enabled else 'paused',
                 int(enabled),datetime.now(timezone.utc).isoformat(),compute_next_run(json.loads(row['schedule'])) if enabled else None,task_id))


    def recover_interrupted(self,task_id,tenant,owner,expected_revision,record_id,verification,*,check=lambda:None):
        if (not isinstance(verification,dict) or set(verification)!={'original_host_pid','all_processing_exited','evidence'}
            or type(verification['original_host_pid']) is not int or verification['original_host_pid']<=0
            or verification['all_processing_exited'] is not True
            or not isinstance(verification['evidence'],str) or not 10<=len(verification['evidence'].strip())<=2000):
            raise ValueError('invalid_background_recovery')
        with self._transaction(check) as conn:
            row=conn.execute('SELECT * FROM task WHERE id=? AND tenant=? AND owner_account_id=?',(task_id,tenant,owner)).fetchone()
            if row is None:raise PermissionError('background_task_not_found')
            value=self._view(row)
            if type(expected_revision) is not int or value['revision']!=expected_revision:raise ValueError('background_revision_conflict')
            if value['state'] not in {'revoking','cleanup_pending','revoked'} or row['enabled']:
                raise ValueError('background_recovery_requires_revoke')
            rec=conn.execute("SELECT * FROM task_run_record WHERE id=? AND task_id=? AND tenant=? AND owner_account_id=? AND status='running' AND finished_at=''",(record_id,task_id,tenant,owner)).fetchone()
            if rec is None:raise ValueError('background_run_required')
            background=json.loads(rec['input']).get('background',{})
            if not isinstance(background,dict) or background.get('grant_id')!=value['grant_id']:
                raise ValueError('background_run_required')
            pids=[verification['original_host_pid']]
            if 'execution_owner' in background:
                physical=background['execution_owner']
                if (not isinstance(physical,dict) or set(physical)!={'host_pid','worker_pid'}
                    or type(physical['host_pid']) is not int or physical['host_pid']<=0
                    or physical['worker_pid'] is not None and (type(physical['worker_pid']) is not int or physical['worker_pid']<=0)
                    or physical['host_pid']!=verification['original_host_pid']):
                    raise ValueError('invalid_background_recovery')
                if physical['worker_pid'] is not None:pids.append(physical['worker_pid'])
            # PID reuse, permission failures and unknown probe errors are all
            # conservative refusals. Manual confirmation never overrides a live PID.
            for pid in pids:
                try:os.kill(pid,0)
                except ProcessLookupError:continue
                except (PermissionError,OSError,OverflowError):raise ValueError('background_processing_active') from None
                raise ValueError('background_processing_active')
            if conn.execute("SELECT 1 FROM task_run_record WHERE task_id=? AND status='running' AND id<>? LIMIT 1",(task_id,record_id)).fetchone():
                raise ValueError('background_processing_active')
            output=json.loads(rec['output'])
            if not isinstance(output,dict) or 'recovery' in output:raise ValueError('invalid_background_recovery')
            now=datetime.now(timezone.utc).isoformat()
            output['recovery']={'account_id':owner,'tenant_id':tenant,'verified_at':now,
                'verification':dict(verification,evidence=verification['evidence'].strip()),
                'commit_outcome':'unknown','result':'interrupted'}
            conn.execute("UPDATE task_run_record SET status='interrupted',finished_at=?,output=? WHERE id=?",(now,json.dumps(output,ensure_ascii=False),record_id))
            binding={k:v for k,v in value.items() if k not in {'task_id','enabled','task_status','next_run_at','schedule'}}
            binding.update(state='revoked',revision=value['revision']+1,epoch=value['epoch']+1)
            conn.execute("UPDATE task SET input=?,enabled=0,next_run_at=NULL,status='paused' WHERE id=?",(json.dumps({KEY:binding}),task_id))
            result=self._view(conn.execute('SELECT * FROM task WHERE id=?',(task_id,)).fetchone())
        return result

    def last_run(self,task_id,tenant,owner):
        with closing(sqlite3.connect(self.db_path.resolve().as_uri()+'?mode=ro',uri=True,timeout=1)) as conn:
            conn.row_factory=sqlite3.Row
            row=conn.execute('SELECT id,status,started_at,finished_at,input,output FROM task_run_record WHERE task_id=? AND tenant=? AND owner_account_id=? ORDER BY created_at DESC,id DESC LIMIT 1',(task_id,tenant,owner)).fetchone()
            if row is None:return None
            output=json.loads(row['output'])
            return {'id':row['id'],'status':row['status'],'started_at':row['started_at'],'finished_at':row['finished_at'],
                    'operation_id':output.get('operation_id'), 'commit_outcome':output.get('recovery',{}).get('commit_outcome',output.get('background',{}).get('commit_outcome')),
                    'execution_owner':json.loads(row['input']).get('background',{}).get('execution_owner')}

    def backup_bindings(self, tenant=None, owner=None):
        # Trusted lifecycle enumeration never derives an owner from worker JSON.
        filters = []
        values = []
        for column, value in (('tenant', tenant), ('owner_account_id', owner)):
            if value is not None:
                if not isinstance(value, str):
                    return []
                filters.append(f'{column} COLLATE BINARY = ?')
                values.append(value)
        filters.extend(("json_valid(input)", "json_extract(input,'$._platform_background.kind')='backup_policy_admission'"))
        sql = ("SELECT id, input, enabled, status, next_run_at, schedule, tenant, owner_account_id "
               "FROM task WHERE " + " AND ".join(filters) + " ORDER BY rowid")
        with closing(sqlite3.connect(self.db_path.resolve().as_uri()+'?mode=ro',uri=True,timeout=1)) as conn:
            conn.row_factory=sqlite3.Row
            return [dict(self._view(row), tenant=row['tenant'], owner=row['owner_account_id'])
                    for row in conn.execute(sql, values)]

    def backup_configure(self,tenant,owner,projection,artifact_digest,*,check=lambda:None):
        if not _text(tenant) or not _text(owner) or not isinstance(projection,dict):raise ValueError('invalid_background_binding')
        policy_id=projection.get('policy_id')
        if not _text(policy_id) or len(json.dumps(projection).encode())>262144:raise ValueError('invalid_background_binding')
        task_id=str(uuid.uuid5(uuid.NAMESPACE_URL,json.dumps([tenant,owner,'backup_policy_admission',policy_id],separators=(',',':'))))
        with self._transaction(check) as conn:
            row=conn.execute('SELECT * FROM task WHERE id=? AND tenant=? AND owner_account_id=?',(task_id,tenant,owner)).fetchone()
            old=self._view(row) if row else None
            if old and old.get('projection')==projection and old.get('artifact_digest')==artifact_digest and old['state'] in ('active','pending'):
                return old
            value={'kind':'backup_policy_admission','plugin_id':'backup','policy_id':policy_id,'projection':projection,
                   'artifact_digest':artifact_digest,'revision':old['revision']+1 if old else 1,
                   'epoch':old['epoch']+1 if old else 1,'grant_id':uuid.uuid4().hex,'state':'pending'}
            payload=json.dumps({KEY:value},ensure_ascii=False,separators=(',',':'))
            if row is None:
                conn.execute("INSERT INTO task (id,name,capability_id,schedule,input,enabled,last_run_at,next_run_at,created_at,tenant,owner_account_id,status,key_requirement,prompt,refined_prompt,capability_ids,project_id) VALUES (?,?,'','null',?,0,NULL,NULL,?,?,?,'paused','','','','[]','')",(task_id,'backup policy admission',payload,datetime.now(timezone.utc).isoformat(),tenant,owner))
            else:conn.execute("UPDATE task SET input=?,enabled=0,next_run_at=NULL,status='paused',schedule='null' WHERE id=?",(payload,task_id))
            return self._view(conn.execute('SELECT * FROM task WHERE id=?',(task_id,)).fetchone())

    def backup_state(self,task_id,tenant,owner,expected_revision,state,*,check=lambda:None):
        if state not in ('active','revoked','blocked'):raise ValueError('invalid_background_binding')
        with self._transaction(check) as conn:
            row=conn.execute('SELECT * FROM task WHERE id=? AND tenant=? AND owner_account_id=?',(task_id,tenant,owner)).fetchone()
            value=self._view(row)
            if value is None or value.get('kind')!='backup_policy_admission':raise PermissionError('background_task_not_found')
            if type(expected_revision) is not int or value['revision']!=expected_revision:raise ValueError('background_revision_conflict')
            if state=='active' and value['state'] not in ('pending','active'):raise ValueError('background_revoked')
            value={k:v for k,v in value.items() if k not in ('task_id','enabled','task_status','next_run_at','schedule')}
            value.update(state=state,revision=value['revision']+1,epoch=value['epoch']+(state!='active'))
            conn.execute('UPDATE task SET input=?,enabled=?,next_run_at=NULL,status=? WHERE id=?',(json.dumps({KEY:value}),int(state=='active'),'enabled' if state=='active' else 'paused',task_id))
            return self._view(conn.execute('SELECT * FROM task WHERE id=?',(task_id,)).fetchone())
