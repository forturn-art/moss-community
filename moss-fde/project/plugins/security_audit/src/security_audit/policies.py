"""Versioned private drafts; customer example numbers never become active controls."""
import json
from .store import _now

BASELINE={'version':'baseline-v1','fail_closed_high_risk':True,'revoke_outbox':True,'automatic_delete':False}
LIMITS={'retention_days':36500,'capacity_mb':1000000000,'login_window_minutes':1440,'login_attempts':10000}

class PolicyStore:
    def __init__(self,store):
        self.store=store
        with store._connect() as conn:
            conn.execute('CREATE TABLE IF NOT EXISTS security_policy_drafts (tenant TEXT PRIMARY KEY, revision INTEGER NOT NULL, body TEXT NOT NULL)')

    def read(self,actor):
        current,_=self.store._actor(actor)
        with self.store._connect() as conn:
            row=conn.execute('SELECT body FROM security_policy_drafts WHERE tenant=?',(current['tenant_id'],)).fetchone()
        result=json.loads(row[0]) if row else {'revision':0,'state':'draft_only','settings':{}}
        self.store._access(current,'audit.policy_read')
        self.store._actor(actor)
        return {**result,'baseline':dict(BASELINE)}

    def save(self,actor,*,expected_revision,settings):
        if type(expected_revision) is not int or expected_revision<0:raise ValueError('invalid_policy_revision')
        if (type(settings) is not dict or set(settings)-set(LIMITS)
            or any(v is not None and (type(v) is not int or not 1<=v<=LIMITS[k]) for k,v in settings.items())):
            raise ValueError('invalid_policy_draft')
        def change(conn,current):
            tenant=current['tenant_id'];row=conn.execute('SELECT revision FROM security_policy_drafts WHERE tenant=?',(tenant,)).fetchone()
            revision=row[0] if row else 0
            if revision!=expected_revision:raise ValueError('policy_revision_changed')
            result={'revision':revision+1,'state':'draft_only','settings':dict(settings),'created_at':_now(),
                    'actor':{'tenant_id':tenant,'account_id':current['account_id']}}
            conn.execute('INSERT OR REPLACE INTO security_policy_drafts VALUES(?,?,?)',(tenant,result['revision'],json.dumps(result)))
            return {**result,'baseline':dict(BASELINE)}
        return self.store.mutation(actor,'audit:manage','audit.policy_draft_saved','policy-draft',change)
