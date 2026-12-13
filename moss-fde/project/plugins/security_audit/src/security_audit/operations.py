"""Append-only local review/check evidence. Original event outcomes are immutable."""
import json
import secrets
from .store import _identifier,_now

def validate_note(value):
    if type(value) is not str or not value.strip() or len(value)>2000:raise ValueError('invalid_audit_note')
    return value.strip()

def validate_page(page,page_size):
    if type(page) is not int or page<1 or type(page_size) is not int or not 1<=page_size<=100:
        raise ValueError('invalid_audit_page')

def actor_ref(current):return {key:current[key] for key in ('tenant_id','account_id')}

class Operations:
    def __init__(self,store,*,plugin_version=None):
        self.store=store
        self.plugin_version=plugin_version or 'unverified'
        with store._connect() as conn:
            conn.executescript('CREATE TABLE IF NOT EXISTS security_audit_reviews (tenant TEXT NOT NULL, operation_id TEXT NOT NULL, event_id TEXT NOT NULL, body TEXT NOT NULL, PRIMARY KEY(tenant,operation_id)); CREATE TABLE IF NOT EXISTS security_audit_checks (id TEXT PRIMARY KEY, tenant TEXT NOT NULL, body TEXT NOT NULL);')

    def reviews(self,actor,*,event_id,page=1,page_size=20):
        validate_page(page,page_size)
        event=self.store.detail(actor,event_id)
        with self.store._connect() as conn:
            total=conn.execute('SELECT count(*) FROM security_audit_reviews WHERE tenant=? AND event_id=?',(event['tenant_id'],event_id)).fetchone()[0]
            rows=conn.execute('SELECT body FROM security_audit_reviews WHERE tenant=? AND event_id=? ORDER BY rowid LIMIT ? OFFSET ?',(event['tenant_id'],event_id,page_size,(page-1)*page_size)).fetchall()
        _,scope=self.store._actor(actor)
        if scope!='*' and scope!=event['tenant_id']:raise PermissionError('audit_scope_changed')
        return {'items':[json.loads(row[0]) for row in rows],'total':total,'page':page,'page_size':page_size}

    def append_review(self,actor,*,event_id,operation_id,note: str,status):
        current,_=self.store._actor(actor)
        if 'audit:review' not in current['permissions']:raise PermissionError('audit_review_denied')
        original=self.store.detail(actor,event_id)
        if original['tenant_id']!=current['tenant_id']:raise LookupError('audit_event_not_found')
        _identifier(operation_id,empty=False)
        text=validate_note(note)
        if status not in ('open','follow_up','reviewed'):raise ValueError('invalid_review_status')
        def change(conn,current):
            old=conn.execute('SELECT body FROM security_audit_reviews WHERE tenant=? AND operation_id=?',(current['tenant_id'],operation_id)).fetchone()
            fields={'event_id':event_id,'operation_id':operation_id,'note':text,'status':status,'actor':actor_ref(current)}
            if old:
                result=json.loads(old[0])
                if any(result[k]!=v for k,v in fields.items()):raise ValueError('review_idempotency_conflict')
                return result
            result={'id':secrets.token_hex(16),'created_at':_now(),**fields}
            conn.execute('INSERT INTO security_audit_reviews VALUES(?,?,?,?)',(current['tenant_id'],operation_id,event_id,json.dumps(result)))
            return result
        return self.store.mutation(actor,'audit:review','audit.review_appended',event_id,change)

    def checks(self,actor,*,page=1,page_size=20):
        validate_page(page,page_size)
        current,_=self.store._actor(actor)
        with self.store._connect() as conn:
            total=conn.execute('SELECT count(*) FROM security_audit_checks WHERE tenant=?',(current['tenant_id'],)).fetchone()[0]
            rows=conn.execute('SELECT body FROM security_audit_checks WHERE tenant=? ORDER BY rowid DESC LIMIT ? OFFSET ?',(current['tenant_id'],page_size,(page-1)*page_size)).fetchall()
        self.store._access(current,'audit.checks_read');self.store._actor(actor)
        return {'items':[json.loads(row[0]) for row in rows],'total':total,'page':page,'page_size':page_size}

    def run_checks(self,actor):
        current,_=self.store._actor(actor)
        if 'audit:manage' not in current['permissions']:raise PermissionError('audit_manage_denied')
        self.store.probe()
        def change(conn,current):
            result={'id':secrets.token_hex(16),'created_at':_now(),'actor':actor_ref(current),'environment':'local_development',
                    'plugin_version':self.plugin_version,'baseline_version':'unverified',
                    'checks':{'storage':'passed','baseline_definition':'unverified','runtime_enforcement':'unverified','customer_network':'unverified','customer_retention':'unverified',
                              'notification_delivery':'unverified','backup_restore':'unverified'}}
            conn.execute('INSERT INTO security_audit_checks VALUES(?,?,?)',(result['id'],current['tenant_id'],json.dumps(result)))
            return result
        return self.store.mutation(actor,'audit:manage','audit.local_check_recorded','local-check',change)
