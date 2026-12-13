"""Trusted platform lifecycle audit in the existing application audit table."""
import json
import hashlib
import re
import time
import sqlite3
from pathlib import Path
from urllib.parse import quote
from uuid import UUID, uuid4
from dsh_plugin_runtime.host import Principal, require_principal
from dsh_plugin_runtime.execution_scope import require_execution_active

FIELDS=frozenset({'operation','entry_id','preview_id','revision','targets','outcome','reason'})
OPERATIONS=frozenset({'create','move','isolate','remove','enable','disable','reload','retire','restore','apply'})
OUTCOMES=frozenset({'preview','intent','success','failed','unknown'})


def create_governance_audit(db_path):
    """Return audit(principal,event); each original-store connection closes promptly."""
    from ..store import AuditStore
    def audit(principal,event):
        if not isinstance(principal,Principal):raise PermissionError('trusted_principal_required')
        p=require_principal(principal,('platform:admin',))
        if isinstance(event,dict) and event.get('operation') in {
                'platform_selection_read','platform_selection_preview','platform_selection_apply'}:
            fields={'operation','request_sha256'}
            if (set(event) not in (fields,fields|{'completed'})
                    or type(event['request_sha256']) is not str
                    or re.fullmatch('[a-f0-9]{64}',event['request_sha256']) is None
                    or 'completed' in event and event['completed'] is not True):
                raise ValueError('invalid_governance_audit')
            # The same request can be observed repeatedly. Each callback is a
            # distinct fact; only this store call's internal retries share its ID.
            completed=event.get('completed') is True
            operation=event['operation'].removeprefix('platform_selection_')
            correlation={'operation':event['operation'],'request_sha256':event['request_sha256']}
            fingerprint=hashlib.sha256(json.dumps(correlation,sort_keys=True,separators=(',',':')).encode()).hexdigest()
            event_id='platform-selection:'+uuid4().hex
            body=json.dumps(event,ensure_ascii=False,sort_keys=True)
            expires=time.monotonic()+5
            def check_web():
                require_principal(p,('platform:admin',))
                # A successful callback return is an execution fact, not business
                # acceptance. Disconnect cannot erase that already occurred fact.
                if not completed:require_execution_active()
                if time.monotonic()>=expires:raise ValueError('governance_audit_unavailable')
            check_web()
            security_event={'event_id':event_id,'category':'platform',
                'action':'platform.selection.'+operation,'object_id':'platform.selection',
                'operation_id':fingerprint,'phase':'finished' if completed else 'started',
                'outcome':'success' if completed else 'unknown'}
            store=AuditStore(db_path)
            try:
                store.record_checked('platform.selection','platform.selection',body,
                    p.tenant_id,account=p.account_id,op_type='important',
                    check=check_web,security_event=security_event)
            finally:store._conn.close()
            return
        if (not isinstance(event,dict) or set(event)!=FIELDS
                or event['operation'] not in OPERATIONS or event['outcome'] not in OUTCOMES
                or not isinstance(event['entry_id'],str) or len(event['entry_id'])>1024
                or not isinstance(event['revision'],str) or not re.fullmatch('[a-f0-9]{64}',event['revision'])
                or not isinstance(event['reason'],str) or not re.fullmatch('[a-z0-9_]{0,80}',event['reason'])
                or not isinstance(event['targets'],list) or len(event['targets'])>4096
                or any(not isinstance(v,str) or not v or len(v)>1024 for v in event['targets'])):
            raise ValueError('invalid_governance_audit')
        try:UUID(event['preview_id'])
        except (ValueError,TypeError,AttributeError):raise ValueError('invalid_governance_audit') from None
        body=json.dumps(event,ensure_ascii=False,sort_keys=True)
        if len(body.encode())>1048576:raise ValueError('invalid_governance_audit')
        expires=time.monotonic()+5
        def check():
            require_principal(p,('platform:admin',))
            # Completed control facts use only this bounded recording window;
            # a caller disconnect cannot erase an already applied mutation.
            if event['outcome'] in {'preview','intent'}:require_execution_active()
            if time.monotonic()>=expires:raise ValueError('governance_audit_unavailable')
        check()
        # Only this trusted adapter constructs the finite projection. Never parse
        # arbitrary legacy audit bodies or forward an HTTP-supplied audit actor.
        stage = event['outcome'] if event['outcome'] in {'preview','intent'} else 'terminal'
        key = json.dumps([p.tenant_id,p.account_id,event['preview_id'],stage],separators=(',',':'))
        entry = event['entry_id'] or event['preview_id']
        if entry.startswith('governance-ref:') or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.:@/\-]{0,159}',entry):
            entry = 'governance-ref:' + hashlib.sha256(entry.encode()).hexdigest()
        security_event = {
            'event_id':'governance:' + hashlib.sha256(key.encode()).hexdigest(),
            'category':'plugin','action':'plugin.' + event['operation'] + ('_preview' if stage=='preview' else ''),
            'object_id':entry,'operation_id':event['preview_id'],
            'before_version':event['revision'],
            'phase':'started' if stage in {'preview','intent'} else 'finished',
            'outcome':event['outcome'] if event['outcome'] in {'success','failed'} else 'unknown'}
        store=AuditStore(db_path)
        try:
            store.record_checked('plugin.lifecycle',event['entry_id'] or event['preview_id'],body,
                p.tenant_id,account=p.account_id,op_type='important',
                check=check,security_event=security_event)
        finally:store._conn.close()
    def submission_key(p, identifier, stage):
        value=json.dumps([p.tenant_id,p.account_id,identifier,stage],separators=(',',':'))
        return 'governance:'+hashlib.sha256(value.encode()).hexdigest()

    def submission_rows(p, identifier, stage):
        parsed=UUID(str(identifier))
        keys=[submission_key(p,value,stage) for value in (str(parsed),parsed.hex)]
        uri='file:'+quote(str(Path(db_path).resolve()))+'?mode=ro'
        with sqlite3.connect(uri,uri=True) as conn:
            return conn.execute('SELECT action,object,created_at FROM audit WHERE tenant=? AND account=? AND id IN (?,?)',
                (p.tenant_id,p.account_id,*keys)).fetchall()

    def read_submission(principal,query):
        p=require_principal(principal,('platform:admin',))
        identifier=str(UUID(str(query['preview_id'])))
        catalog=query['operation']=='catalog'
        if (catalog and (not query.get('catalog_sha256') or query.get('entry_id'))
                or not catalog and query.get('catalog_sha256')
                or query['operation']=='create' and query.get('entry_id')
                or not catalog and query['operation']!='create' and not query.get('entry_id')):
            raise ValueError('submission_mismatch')
        rows=submission_rows(p,identifier,'preview')
        if not rows:raise ValueError('submission_not_found')
        previews=[]
        for action,raw,created in rows:
            event=json.loads(raw)
            if (action!='plugin.lifecycle' or set(event)!=FIELDS or event['outcome']!='preview'
                    or UUID(event['preview_id'])!=UUID(identifier)
                    or event['revision']!=query['original_revision']):
                raise ValueError('submission_mismatch')
            operation='reload' if query['operation']=='catalog' else 'retire' if query['operation']=='retire_and_withdraw' else query['operation']
            target='catalog:'+query['catalog_sha256'] if query.get('catalog_sha256') else query.get('entry_id','')
            if event['operation']!=operation or event['entry_id']!=target:raise ValueError('submission_mismatch')
            previews.append(({**event,'preview_id':identifier},created))
        if any(event!=previews[0][0] for event,_ in previews):raise ValueError('submission_mismatch')
        intent_times=[]
        route='catalog' if catalog else ''
        for action,raw,created in submission_rows(p,identifier,'intent'):
            event=json.loads(raw)
            if (action!='plugin.lifecycle' or set(event)!=FIELDS or event['operation']!='apply'
                    or event['outcome']!='intent' or event['entry_id']!=route
                    or UUID(event['preview_id'])!=UUID(identifier) or event['revision']!=query['original_revision']
                    or created<min(at for _,at in previews)):raise ValueError('submission_mismatch')
            intent_times.append(created)
        terminal=[]
        for action,raw,created in submission_rows(p,identifier,'terminal'):
            event=json.loads(raw)
            if (action!='plugin.lifecycle' or set(event)!=FIELDS or event['operation']!='apply'
                    or UUID(event['preview_id'])!=UUID(identifier) or event['revision']!=query['original_revision']
                    or event['entry_id']!=route or not intent_times or created<min(intent_times)
                    or event['outcome'] not in {'success','failed','unknown'}):raise ValueError('submission_mismatch')
            terminal.append(event['outcome'])
        outcome='success' if terminal and all(value=='success' for value in terminal) else 'unknown'
        # A rejected retry's failed event does not prove the first attempt failed.
        status='applied' if outcome=='success' else 'unknown'
        for action,raw,_ in submission_rows(p,identifier,'withdrawal'):
            event=json.loads(raw)
            if (action!='plugin.submission.withdraw' or event.get('preview_id')!=identifier
                    or event.get('original_revision')!=query['original_revision']):raise ValueError('submission_mismatch')
            status='withdrawn'
        return {'schema_version':1,'preview_id':identifier,'status':status,'historical_outcome':outcome,
                'preview':previews[0][0],'created_at':max([created for _,created in previews]+intent_times),
                'intent_observed':bool(intent_times)}

    def withdrawn(principal,identifier):
        p=require_principal(principal,('platform:admin',))
        return bool(submission_rows(p,identifier,'withdrawal'))

    def withdraw_submission(principal,query,proof):
        p=require_principal(principal,('platform:admin',))
        original=read_submission(p,query)
        if original['status'] in {'withdrawn','applied'}:return original
        if (type(proof) is not dict or set(proof)!={'runtime_id','config_revision','catalog_sha256'}
                or not isinstance(proof['runtime_id'],str) or not re.fullmatch(r'[A-Za-z0-9_.:\-]{1,128}',proof['runtime_id'])
                or any(not isinstance(proof[key],str) or not re.fullmatch('[a-f0-9]{64}',proof[key])
                       for key in ('config_revision','catalog_sha256'))):raise ValueError('submission_mismatch')
        identifier=original['preview_id']
        event={'preview_id':identifier,'original_revision':query['original_revision'],
               'operation':query['operation'],'proof':proof,'historical_outcome':original['historical_outcome'],
               'intent_observed':original['intent_observed']}
        expires=time.monotonic()+5
        def check_withdrawal():
            require_principal(p,('platform:admin',));require_execution_active()
            if time.monotonic()>=expires:raise ValueError('governance_audit_unavailable')
        store=AuditStore(db_path)
        try:
            store.record_checked('plugin.submission.withdraw',identifier,json.dumps(event,sort_keys=True),p.tenant_id,
                account=p.account_id,op_type='important',check=check_withdrawal,security_event={
                    'event_id':submission_key(p,identifier,'withdrawal'),'category':'plugin',
                    'action':'plugin.submission.withdraw','object_id':identifier,'operation_id':identifier,
                    'before_version':query['original_revision'],'after_version':proof['config_revision'],
                    'phase':'finished','outcome':'success'})
        finally:store._conn.close()
        return read_submission(p,query)

    audit.read_submission=read_submission
    audit.submission_withdrawn=withdrawn
    audit.withdraw_submission=withdraw_submission
    return audit
