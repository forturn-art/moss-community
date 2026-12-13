"""Central-only file approval policy. No filesystem, private keys or local authority."""
from copy import deepcopy
import hashlib,json,re,time,uuid
from dsh_plugin_runtime.client_context import get_client_context

ACTIONS=frozenset({'write_authority_bootstrap','write_authority_delegate','write_authority_revoke_delegate','write_authority_rotate_key','write_scope_approve','write_scope_revoke','write_scope_get','write_scope_verify'})
DOMAIN='DSH_WRITE_AUTHORITY_V1'

def canonical(value):
    def check(v):
        if v is None or type(v) in (str,int,bool):return
        if type(v) is list:
            for x in v:check(x)
        elif type(v) is dict and all(type(k) is str for k in v):
            for x in v.values():check(x)
        else:raise ValueError('invalid_authority_json')
    check(value)
    raw=json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False).encode()
    if len(raw)>131072:raise ValueError('authority_payload_too_large')
    return raw

def normalize_paths(rows):
    if type(rows) is not list or not 1<=len(rows)<=256:raise ValueError('invalid_write_paths')
    out=[];seen=set()
    for row in rows:
        if type(row) is not dict or set(row)!={'relative_path','actions'}:raise ValueError('invalid_write_paths')
        path=row['relative_path'];acts=row['actions']
        if (type(path) is not str or len(path)>1000 or '\\' in path or any(c in path for c in '*?[]\0\r\n') or path.startswith('/')
                or any(p in ('','..','.') for p in path.split('/')) or path.split('/')[0]=='.git'):raise ValueError('invalid_write_paths')
        if type(acts) is not list or not acts or any(x not in ('add','modify','delete') for x in acts) or len(set(acts))!=len(acts) or path.casefold() in seen:raise ValueError('invalid_write_paths')
        seen.add(path.casefold());out.append({'relative_path':path,'actions':sorted(acts)})
    return sorted(out,key=lambda x:x['relative_path'])

def covers(allowed,requested):
    indexed={x['relative_path'].casefold():set(x['actions']) for x in normalize_paths(allowed)}
    return all(set(x['actions'])<=indexed.get(x['relative_path'].casefold(),set()) for x in normalize_paths(requested))

def _identity(principal):
    ctx=get_client_context(principal)
    return {'tenant_id':principal.tenant_id,'account_id':principal.account_id,'client_id':ctx.client_id if ctx else '',
            'conversation':ctx.conversation if ctx else '', 'grant_binding':ctx.grant_id if ctx else ''}

def _same(a,b):return all(a.get(k)==b.get(k) for k in ('tenant_id','account_id','client_id','conversation'))
def _live(until):return until is None or type(until) is int and int(time.time())<until

def _time(value):
    if value is not None and (type(value) is not int or value<=int(time.time())):raise ValueError('invalid_authority_expiry')
    return value

class WriteAuthority:
    def __init__(self,plugin):
        self.plugin=plugin;self.db=plugin.db
        self.service=plugin.context.services.get('authority_receipts')
    def rpc(self,action,principal,**fields):
        if self.service is None:raise ValueError('write_authority_unavailable')
        return self.service.request({'action':action,**fields},principal)
    def load(self,tenant):
        row=self.db.execute('SELECT data FROM task_settings WHERE tenant=?',(tenant,)).fetchone()
        settings=json.loads(row[0]) if row else {'revision':1}
        return settings,deepcopy(settings.get('write_authority'))
    def save(self,tenant,settings,state):
        settings['write_authority']=state
        self.db.execute('INSERT OR REPLACE INTO task_settings VALUES(?,?)',(tenant,json.dumps(settings,ensure_ascii=False)))
    def root(self,principal,binding):
        return get_client_context(principal) is None and (principal.tenant_id,principal.account_id)==(binding['tenant_id'],binding['account_id'])
    def delegation(self,state,principal):
        subject=_identity(principal)
        return next((x for x in state['delegations'] if x['status']=='active' and _same(x['subject'],subject) and _live(x['expires_at'])),None)
    def current(self,state,auth,principal,*,manager=False):
        if auth['status']!='active' or not _live(auth['expires_at']):raise ValueError('write_scope_inactive')
        if auth['delegation_id']:
            d=next((d for d in state['delegations'] if d['id']==auth['delegation_id']),None)
            if d is None or d['status']!='active' or d['revision']!=auth['delegation_revision'] or not _live(d['expires_at']):raise ValueError('write_scope_inactive')
        if not manager and _identity(principal)!=auth['subject']:raise ValueError('write_scope_subject_mismatch')
        verified=self.rpc('resolve_subject',principal,subject={k:auth['subject'][k] for k in ('tenant_id','account_id','client_id','conversation')})
        if verified['subject']!=auth['subject']:raise ValueError('write_scope_subject_mismatch')
        task=auth['task_binding']
        if task:
            current=self.plugin._get(principal.tenant_id,task['task_id'])
            client=current.get('owner_client',{})
            if (current.get('claim_generation')!=task['claim_generation'] or current.get('status')!='进行中' or current.get('owner')!=auth['subject']['account_id']
                    or client.get('client_id')!=auth['subject']['client_id'] or client.get('conversation')!=auth['subject']['conversation'] or current.get('frozen') or current.get('archived')):raise ValueError('write_scope_claim_changed')
    def contract(self,principal):
        if self.service is None:return {'schema_version':1,'available':False,'activated':False}
        binding=self.rpc('binding',principal);_,state=self.load(principal.tenant_id)
        root=self.root(principal,binding)
        return {'schema_version':1,'domain':DOMAIN,'available':True,'bootstrapped':state is not None,
                'can_bootstrap':root and state is None,'can_manage_root':root,
                'can_approve':root or bool(state and self.delegation(state,principal)),
                'authority_revision':state['revision'] if state else 0,'central_id':binding['central_id'],'project_id':binding['project_id'],
                'public':deepcopy(state['public']) if state else None,'online_verification_required_for_delivery':True}
    def handle(self,payload,principal):
        action=payload['action'];binding=self.rpc('binding',principal);subject=_identity(principal)
        settings,state=self.load(principal.tenant_id);uninitialized=state is None;root=self.root(principal,binding)
        common={'action','request_id','rules_revision','expected_authority_revision','client'}
        extra={
          'write_authority_bootstrap':set(), 'write_authority_delegate':{'subject','paths','expires_at','approval_reference'},
          'write_authority_revoke_delegate':{'delegation_id'},'write_authority_rotate_key':set(),
          'write_scope_approve':{'subject','paths','expires_at','task_binding','approval_reference'},
          'write_scope_revoke':{'authorization_id','expected_authorization_revision'},
          'write_scope_get':{'authorization_id'},'write_scope_verify':{'authorization_id','paths','expected_authorization_revision'}}[action]
        if set(payload)-common-extra:raise ValueError('invalid_write_authority_request')
        if state is None:
            if action!='write_authority_bootstrap' or not root:raise ValueError('write_authority_not_bootstrapped')
            if payload.get('expected_authority_revision')!=0:raise ValueError('write_authority_revision_conflict')
            settings=self.plugin._settings(principal.tenant_id)
            public=self.rpc('bootstrap',principal)
            state={'revision':0,'authority_epoch':1,'root_binding':binding,'public':public,'delegations':[],'authorizations':[],'events':[]}
        if state['root_binding']!=binding:raise ValueError('write_authority_binding_changed')
        read=action in ('write_scope_get','write_scope_verify')
        delegation=None if root else self.delegation(state,principal)
        if action.startswith('write_authority_') and not root:raise ValueError('write_authority_root_required')
        request_id=payload.get('request_id')
        digest=hashlib.sha256(canonical({'payload':payload,'subject':subject})).hexdigest()
        if not read:
            old=self.db.execute('SELECT digest,response FROM requests WHERE tenant=? AND actor=? AND id=?',(principal.tenant_id,principal.account_id,request_id)).fetchone()
            if old:
                if old[0]!=digest:raise ValueError('write_authority_request_conflict')
                prior=json.loads(old[1])['result']
                if action=='write_scope_approve':
                    receipt=next((x for x in state['authorizations'] if x['payload']['authorization_id']==prior['payload']['authorization_id']),None)
                    if receipt is None:raise ValueError('write_scope_not_found')
                    if not root and (delegation is None or receipt['payload']['delegation_id']!=delegation['id']):raise ValueError('write_authority_approver_required')
                    self.current(state,receipt['payload'],principal,manager=True)
                    prior=deepcopy(receipt)
                elif action=='write_authority_delegate':
                    prior=next((x for x in state['delegations'] if x['id']==prior['id']),None)
                    if prior is None or prior['status']!='active' or not _live(prior['expires_at']):raise ValueError('write_scope_inactive')
                elif action=='write_scope_revoke':
                    receipt=next((x for x in state['authorizations'] if x['payload']['authorization_id']==prior['payload']['authorization_id']),None)
                    if receipt is None or receipt['payload']['status']!='revoked':raise ValueError('write_scope_inactive')
                    if not root and (delegation is None or receipt['payload']['delegation_id']!=delegation['id']):raise ValueError('write_authority_approver_required')
                    prior=receipt
                elif action in ('write_authority_bootstrap','write_authority_rotate_key'):prior=state['public'] if action=='write_authority_rotate_key' else prior
                return {'authority_revision':state['revision'],'authority_epoch':state['authority_epoch'],'result':deepcopy(prior),'public':deepcopy(state['public'])}
            if action=='write_authority_bootstrap' and not uninitialized:raise ValueError('write_authority_already_bootstrapped')
            if payload.get('expected_authority_revision')!=state['revision']:raise ValueError('write_authority_revision_conflict')
        result={} 
        if action=='write_authority_delegate':
            verified=self.rpc('resolve_subject',principal,subject=payload['subject'],allow_login=True)
            expiry=_time(payload.get('expires_at'))
            if verified['expires_at'] is not None and (expiry is None or expiry>verified['expires_at']):expiry=verified['expires_at']
            d={'id':uuid.uuid4().hex,'revision':1,'subject':verified['subject'],'paths':normalize_paths(payload['paths']),'expires_at':expiry,'status':'active','approval_reference':self.reference(payload)}
            state['delegations'].append(d);result=d
        elif action=='write_authority_revoke_delegate':
            d=next((x for x in state['delegations'] if x['id']==payload.get('delegation_id')),None)
            if d is None:raise ValueError('write_authority_not_found')
            d.update(status='revoked',revision=d['revision']+1);state['authority_epoch']+=1;result=d
        elif action=='write_authority_rotate_key':
            state['public']=self.rpc('rotate',principal,key_id=state['public']['key_id']);state['authority_epoch']+=1;result=state['public']
        elif action=='write_scope_approve':
            if not root and delegation is None:raise ValueError('write_authority_approver_required')
            verified=self.rpc('resolve_subject',principal,subject=payload['subject'])
            target=verified['subject'];paths=normalize_paths(payload['paths'])
            if target['tenant_id']!=principal.tenant_id:raise ValueError('write_scope_subject_mismatch')
            if not root and _same(subject,target):raise ValueError('write_authority_self_approval')
            if delegation is not None and not covers(delegation['paths'],paths):raise ValueError('write_authority_scope_exceeded')
            expiry=_time(payload.get('expires_at'));bounds=[x for x in (expiry,verified['expires_at'],delegation['expires_at'] if delegation else None) if x is not None]
            expiry=min(bounds) if bounds else None
            task=payload.get('task_binding')
            if task is not None and (type(task) is not dict or set(task)!={'task_id','claim_generation'} or type(task['task_id']) is not str or type(task['claim_generation']) is not int):raise ValueError('invalid_task_binding')
            auth={'schema_version':1,'central_id':binding['central_id'],'project_id':binding['project_id'],'authorization_id':uuid.uuid4().hex,'revision':1,'authority_epoch':state['authority_epoch'],'status':'active',
                'subject':target,'paths':paths,'task_binding':task,'approver':subject,'delegation_id':delegation['id'] if delegation else None,'delegation_revision':delegation['revision'] if delegation else None,
                'approval_reference':self.reference(payload),'issued_at':int(time.time()),'expires_at':expiry,'offline_until':expiry,'policy_revision':1,'key_id':state['public']['key_id']}
            self.current(state,auth,principal,manager=True)
            result={'payload':auth,**self.rpc('sign',principal,payload=auth)};state['authorizations'].append(result)
            if task:
                t=self.plugin._get(principal.tenant_id,task['task_id']);t.setdefault('write_authorization_ids',[]).append(auth['authorization_id']);self.plugin._put(principal.tenant_id,t)
        elif action in ('write_scope_get','write_scope_verify','write_scope_revoke'):
            recover_latest=action=='write_scope_get' and 'authorization_id' not in payload
            if recover_latest:
                if get_client_context(principal) is None:raise ValueError('write_scope_client_required')
                # Select the last original approval for this trusted identity, including inactive ones.
                # current() below must reject a revoked/expired/changed grant rather than fall back.
                receipt=next((x for x in reversed(state['authorizations']) if _same(x['payload']['subject'],subject)),None)
            else:
                receipt=next((x for x in state['authorizations'] if x['payload']['authorization_id']==payload.get('authorization_id')),None)
            if receipt is None:raise ValueError('write_scope_not_found')
            auth=receipt['payload'];manager=root or delegation is not None and auth['delegation_id']==delegation['id']
            if action=='write_scope_revoke':
                if not manager:raise ValueError('write_authority_approver_required')
                if payload.get('expected_authorization_revision')!=auth['revision']:raise ValueError('write_scope_revision_conflict')
                auth.update(status='revoked',revision=auth['revision']+1,authority_epoch=state['authority_epoch']);receipt.update(self.rpc('sign',principal,payload=auth));result=receipt
            else:
                self.current(state,auth,principal,manager=manager and action=='write_scope_get' and not recover_latest)
                if action=='write_scope_verify':
                    if payload.get('expected_authorization_revision')!=auth['revision']:raise ValueError('write_scope_revision_conflict')
                    if not covers(auth['paths'],payload.get('paths')):raise ValueError('write_scope_outside_authorization')
                # Re-sign current epoch only after every live check, never replay an old active response.
                auth['authority_epoch']=state['authority_epoch'];receipt.update(self.rpc('sign',principal,payload=auth));result=receipt
        if not read:
            state['revision']+=1
            state['events'].append({'operation':action,'actor':subject,'at':int(time.time()),'request_id':payload.get('request_id'),'revision':state['revision'],'authorization_id':result.get('payload',{}).get('authorization_id')})
        self.save(principal.tenant_id,settings,state)
        response={'authority_revision':state['revision'],'authority_epoch':state['authority_epoch'],'result':deepcopy(result),'public':deepcopy(state['public'])}
        if not read:self.db.execute('INSERT INTO requests VALUES(?,?,?,?,?)',(principal.tenant_id,principal.account_id,request_id,digest,json.dumps(response,ensure_ascii=False)))
        return response
    @staticmethod
    def reference(payload):
        value=payload.get('approval_reference')
        if type(value) is not str or not value.strip() or len(value)>4000:raise ValueError('approval_reference_required')
        return value
