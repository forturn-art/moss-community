"""Security-owned explicit rules, alerts and durable notification outbox."""
import hashlib
import json
from dsh_plugin_runtime.system_notifications import canonical,notification,receipt,identifier
from .store import _now


class Notifications:
    def __init__(self,store):
        self.store=store
        with store._connect() as c:
            c.executescript('''
                CREATE TABLE IF NOT EXISTS security_notification_rules (
                    tenant TEXT NOT NULL, id TEXT NOT NULL, binding TEXT NOT NULL, cursor INTEGER NOT NULL,
                    PRIMARY KEY(tenant,id));
                CREATE TABLE IF NOT EXISTS security_alerts (
                    id TEXT PRIMARY KEY, tenant TEXT NOT NULL, event_id TEXT NOT NULL, rule_id TEXT NOT NULL, created_at TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS security_notification_outbox (
                    seq INTEGER PRIMARY KEY AUTOINCREMENT, id TEXT NOT NULL UNIQUE, tenant TEXT NOT NULL,
                    rule_id TEXT NOT NULL, body TEXT NOT NULL, receipt TEXT, all_read INTEGER NOT NULL DEFAULT 0,
                    checked_at TEXT NOT NULL DEFAULT '');
                CREATE INDEX IF NOT EXISTS security_notification_pending ON security_notification_outbox(tenant,rule_id,all_read,checked_at,seq);
            ''')

    def _rule(self,scope):
        rule=scope.get('subscription')
        if rule is None:return None
        if (type(rule) is not dict or set(rule)!={'id','actions','start_after','enabled'}
                or rule['actions']!=['auth.session_issued'] or type(rule['enabled']) is not bool
                or type(rule['start_after']) is not int or rule['start_after']<0):raise ValueError('invalid_notification_rule')
        identifier(rule['id']);return rule

    def handle(self,packet):
        if packet['role']!='source':raise PermissionError('notification_source_required')
        scope=packet['scope'];request=packet['request'];rule=self._rule(scope)
        if rule is None or not rule['enabled']:return {'items':[]} if request=={'action':'pending','limit':request.get('limit')} else {'accepted':False}
        if request.get('action')=='pending' and set(request)=={'action','limit'}:
            limit=request['limit']
            if type(limit) is not int or not 1<=limit<=20:raise ValueError('invalid_notification_limit')
            with self.store._connect() as c:
                c.execute('BEGIN IMMEDIATE')
                current=c.execute('SELECT binding,cursor FROM security_notification_rules WHERE tenant=? AND id=?',(scope['tenant_id'],rule['id'])).fetchone()
                if current and current['binding']!=canonical(scope):raise ValueError('notification_rule_changed')
                cursor=current['cursor'] if current else rule['start_after']
                if current is None:c.execute('INSERT INTO security_notification_rules VALUES(?,?,?,?)',(scope['tenant_id'],rule['id'],canonical(scope),cursor))
                rows=c.execute('SELECT seq,event_id,body FROM security_audit_events WHERE tenant_id=? AND seq>? ORDER BY seq LIMIT 80',(scope['tenant_id'],cursor)).fetchall()
                for event in rows:
                    facts=json.loads(event['body'])
                    if (facts['action'] in rule['actions'] and facts['phase']=='finished' and facts['outcome']=='success'
                            and facts.get('account_id') and not facts.get('actor_tenant_id')):
                        nid=hashlib.sha256((canonical(scope)+':'+event['event_id']).encode()).hexdigest()
                        row=notification({**{k:scope[k] for k in ('tenant_id','source_id','source_label','recipients')},
                            'notification_id':nid,'title':'安全演练：会话签发','body':'记录到一条会话签发事件。请在安全与审计中核对。','reference':event['event_id']})
                        c.execute('INSERT INTO security_alerts VALUES(?,?,?,?,?)',(nid,scope['tenant_id'],event['event_id'],rule['id'],_now()))
                        c.execute('INSERT INTO security_notification_outbox(id,tenant,rule_id,body) VALUES(?,?,?,?)',(nid,scope['tenant_id'],rule['id'],canonical(row)))
                if rows:c.execute('UPDATE security_notification_rules SET cursor=? WHERE tenant=? AND id=?',(rows[-1]['seq'],scope['tenant_id'],rule['id']))
                items=c.execute('SELECT body FROM security_notification_outbox WHERE tenant=? AND rule_id=? AND all_read=0 ORDER BY checked_at,seq LIMIT ?',(scope['tenant_id'],rule['id'],limit)).fetchall()
            return {'items':[json.loads(row['body']) for row in items]}
        if request.get('action')=='ack' and set(request)=={'action','receipt'}:
            value=request['receipt']
            if type(value) is not dict:raise ValueError('invalid_notification_receipt')
            with self.store._connect() as c:
                c.execute('BEGIN IMMEDIATE')
                fixed=c.execute('SELECT binding FROM security_notification_rules WHERE tenant=? AND id=?',(scope['tenant_id'],rule['id'])).fetchone()
                if not fixed or fixed['binding']!=canonical(scope):raise ValueError('notification_rule_changed')
                row=c.execute('SELECT body,receipt FROM security_notification_outbox WHERE id=? AND tenant=? AND rule_id=?',
                    (value.get('notification_id'),scope['tenant_id'],rule['id'])).fetchone()
                if row is None:raise ValueError('invalid_notification_receipt')
                checked=receipt(value,json.loads(row['body']))
                if row['receipt']:
                    previous=json.loads(row['receipt'])
                    if checked['message_id']!=previous['message_id']:raise ValueError('notification_receipt_mismatch')
                    for old,new in zip(previous['recipients'],checked['recipients']):
                        if old['delivered_at']!=new['delivered_at'] or old['read_at'] is not None and old['read_at']!=new['read_at']:
                            raise ValueError('notification_receipt_regression')
                c.execute('UPDATE security_notification_outbox SET receipt=?,all_read=?,checked_at=? WHERE id=?',
                    (canonical(checked),int(all(r['read_at'] is not None for r in checked['recipients'])),_now(),value['notification_id']))
            return {'accepted':True}
        raise ValueError('invalid_notification_operation')

    def summary(self,actor):
        current,scope=self.store._actor(actor)
        where,args=('',()) if scope=='*' else (' WHERE tenant=?',(current['tenant_id'],))
        with self.store._connect() as c:
            row=c.execute('SELECT count(*),sum(receipt IS NOT NULL),sum(all_read) FROM security_notification_outbox'+where,args).fetchone()
        self.store._actor(actor)
        return dict(zip(('accepted','delivered','read'),[v or 0 for v in row]))
