"""Finite retired-ledger adapter. Identity and final CAS remain trusted root."""
from dsh_plugin_runtime.host import require_principal
from dsh_plugin_runtime.public_services import ServiceDescriptor

DESCRIPTORS=(ServiceDescriptor('platform.development.feedback.v1','development_feedback','platform.development','request'),)

class DevelopmentFeedbackService:
    def __init__(self,store,*,policy_rules=None,account_resolver=None,owns_store=False):
        self.store=store;self.policy_rules=policy_rules;self.account_resolver=account_resolver
        self.owns_store=owns_store;self._closed=False

    def close(self):
        if self._closed:return
        self._closed=True
        if self.owns_store:self.store._conn.close()

    def _authorize(self,principal):
        require_principal(principal)
        if self._closed:raise RuntimeError('legacy_feedback_closed')
        if 'platform:admin' not in principal.permissions:raise PermissionError('legacy_feedback_forbidden')
        resolver=self.account_resolver
        if resolver is None:
            from ..auth import account_context
            resolver=account_context
        from dsh_plugin_runtime.execution_scope import require_execution_active
        require_execution_active()
        current=resolver(principal.account_id)
        if (not isinstance(current,dict) or current.get('tenant_id')!=principal.tenant_id
                or (current.get('account_id') or current.get('id'))!=principal.account_id
                or 'platform:admin' not in current.get('permissions',[])):
            raise PermissionError('legacy_feedback_forbidden')

    def _decide(self,action,payload,principal):
        from dsh_plugin_runtime.public_services import validate_rule_dto
        from dsh_plugin_runtime.execution_scope import current_execution_cancel,require_execution_active
        self._authorize(principal)
        rules=self.policy_rules
        if rules is None:
            from ..hosting import get_host
            rules=get_host().services['legacy_feedback_rules']
        request=validate_rule_dto({'schema_version':1,'action':action,'request':payload,'facts':{}})
        result=rules.decide(request,principal,cancel_event=current_execution_cancel())
        value=validate_rule_dto(result,response=True,expected_action=action)['result']
        require_execution_active();self._authorize(principal)
        return value

    def list(self,payload,principal):
        plan=self._decide('list',payload,principal)
        if set(plan)!={'limit','offset'} or type(plan['limit']) is not int or not 1<=plan['limit']<=100 or type(plan['offset']) is not int or not 0<=plan['offset']<=99999999:raise ValueError('invalid_legacy_feedback_result')
        limit,offset=plan['limit'],plan['offset']
        rows=self.store.legacy_feedback_page(limit+1,offset)
        self._authorize(principal)
        return {'items':rows[:limit],'next_cursor':str(offset+limit) if len(rows)>limit else None}

    def get(self,payload,principal):
        plan=self._decide('get',payload,principal)
        if set(plan)!={'id'} or plan.get('id')!=payload.get('id'):raise ValueError('invalid_legacy_feedback_result')
        row=self.store.legacy_feedback_get(plan['id'])
        self._authorize(principal)
        if row is None:raise ValueError('feedback_not_found')
        return row

    def update(self,payload,principal):
        plan=self._decide('update',payload,principal)
        expected={**payload,'status':'done' if payload.get('status')=='resolved' else 'open'}
        if plan!=expected:raise ValueError('invalid_legacy_feedback_result')
        # Root retains the store's exact revision CAS; the worker cannot write.
        self._authorize(principal)
        return self._update_checked(plan,principal)

    def _update_checked(self,plan,principal):
        import sqlite3,time
        from ..store import now_iso
        from dsh_plugin_runtime.execution_scope import require_execution_active,current_execution_deadline
        # SQLite synchronous work is not preemptible. A short busy poll keeps
        # admission/commit checks bounded and this owner closes only its connection.
        db=sqlite3.connect(self.store.db_path,isolation_level=None,timeout=0)
        db.row_factory=sqlite3.Row
        end=min(time.monotonic()+5,current_execution_deadline())
        def checked_execute(sql,params=()):
            while True:
                require_execution_active();self._authorize(principal)
                try:return db.execute(sql,params)
                except sqlite3.OperationalError as error:
                    if not any(code in str(error).lower() for code in ('locked','busy')):raise
                    if time.monotonic()>=end:raise ValueError('legacy_feedback_busy') from None
                    time.sleep(.01)
        try:
            checked_execute('BEGIN IMMEDIATE')
            raw=db.execute('SELECT * FROM dev_feedback WHERE id=?',(plan['id'],)).fetchone()
            if raw is None:raise ValueError('feedback_not_found')
            row=self.store._legacy_feedback_record(raw)
            if row['revision']!=plan['expected_revision']:raise ValueError('revision_conflict')
            db.execute('UPDATE dev_feedback SET status=?,processed_at=?,processed_note=? WHERE id=?',
                (plan['status'],now_iso() if plan['status']=='done' else '',plan['processing_note'],plan['id']))
            result=self.store._legacy_feedback_record(db.execute('SELECT * FROM dev_feedback WHERE id=?',(plan['id'],)).fetchone())
            checked_execute('COMMIT')
            return result
        except BaseException:
            if db.in_transaction:db.rollback()
            raise
        finally:db.close()


def create(options):
    from ..store import AuditStore,DB_PATH
    store=options.get('audit_store');owned=store is None
    if owned:store=AuditStore(options.get('db_path') or DB_PATH)
    try:return {'development_feedback':DevelopmentFeedbackService(store,policy_rules=options.get('services',{}).get('legacy_feedback_rules'),owns_store=owned)}
    except BaseException:
        if owned:store._conn.close()
        raise

RULE_MANIFEST_OWNER = 'platform-legacy-feedback'
RULE_DESCRIPTORS = (ServiceDescriptor('platform.rules.legacy-feedback.v1', 'legacy_feedback_rules', 'platform.legacy-feedback', 'request'),)


class _Rules:
    def __init__(self, owner):self.owner=owner
    def decide(self, payload, principal, *, cancel_event=None):
        from dsh_plugin_runtime.public_services import validate_rule_dto
        request=validate_rule_dto(payload)
        result=self.owner.call('query',request,principal,cancel_event=cancel_event)
        result=validate_rule_dto(result,response=True,expected_action=request['action'])
        value=result['result']
        if set(value)=={'error_code'}:
            if value['error_code'] not in ['invalid_cursor', 'invalid_legacy_feedback_request', 'invalid_policy_request', 'policy_payload_too_large', 'policy_result_too_large']:raise ValueError('invalid_policy_result')
            raise ValueError(value['error_code'])
        return result


def bind_rules(owner, host_provider):return {'legacy_feedback_rules':_Rules(owner)}

CORDIS_OWNER = 'platform-development'
DEPENDENCIES = ('platform.rules.legacy-feedback.v1',)
