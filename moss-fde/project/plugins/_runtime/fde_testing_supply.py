"""Supply the existing testing and continuation interfaces on the independent host."""
from hashlib import sha256
import json
from dsh_plugin_runtime.host import require_principal
from fde_models import approved_providers

MODEL_PROVIDER = 'fde-model-connection'
class ModelTesting:
    def __init__(self, connections, account_context):
        self.connections, self.account_context = connections, account_context

    def subject(self, principal):
        p = require_principal(principal, {'task:manage'})
        account = self.account_context(p.account_id)
        if (not account or (account['tenant_id'], account['account_id']) != (p.tenant_id,p.account_id)
                or 'task:manage' not in account['permissions']):
            raise PermissionError('test_identity_unavailable')
        return p.tenant_id,p.account_id

    @staticmethod
    def pin(row):
        return {k:row[k] for k in ('id','revision','model','name')}

    def health_for(self, principal):
        subject = self.subject(principal)
        permitted = {row['api_base'] for row in approved_providers(self.connections.instance)}
        available = [row for row in self.connections.list(subject)
                     if row['probe']['state']=='connected' and row['api_base'] in permitted]
        judge = next((row for row in available if row['default']),None)
        targets = []
        for row in available:
            independent = judge if judge and judge['model'] != row['model'] else None
            label = row['name'] + ' · ' + row['model']
            if independent:
                label += ' · 评分：' + independent['name']
            targets.append({'id':'fde-model-'+row['id'],'label':label,'provider':MODEL_PROVIDER,
                'connection':self.pin(row),'judge':self.pin(independent) if independent else None})
        return {'ready':bool(targets),'main_execution':False,'model_connections_only':True,
                'evaluation_targets':targets,
                'plugin_regression_targets':[]}

    def health(self):
        return {'ready':False,'main_execution':False,'model_connections_only':True,'evaluation_targets':[]}

    def _run(self, principal, session, messages, kind, timeout_s, cancel_event):
        subject = self.subject(principal)
        selected = session.get('evaluation_snapshot',{})
        if not isinstance(selected,dict):
            return {'state':'connection_unavailable','output':'','usage':None}
        pin = selected.get(kind)
        worker = selected.get('connection')
        if (selected.get('provider') != MODEL_PROVIDER or not isinstance(worker,dict)
                or session.get('evaluation_target') != 'fde-model-'+str(worker.get('id'))
                or not isinstance(pin,dict) or set(pin)!={'id','revision','model','name'}
                or kind=='judge' and (pin['id']==worker.get('id') or pin['model']==worker.get('model'))):
            return {'state':'connection_unavailable','output':'','usage':None}
        return self.connections.run_text(subject,pin['id'],pin['revision'],messages,
            timeout_s=timeout_s,cancel_event=cancel_event,still_active=lambda:self.subject(principal))

    def run(self, principal, message, history, *, session, cancel_event, timeout_s):
        result = self._run(principal,session,[*history,{'role':'user','content':message}],
                           'connection',timeout_s,cancel_event)
        state = result['state']
        evidence = {key:result[key] for key in ('connection','reported_model') if key in result}
        if evidence:
            evidence['provider'] = MODEL_PROVIDER
            target = session['evaluation_snapshot']
            evidence['configuration_sha256'] = sha256(json.dumps(
                [target['connection'],target.get('judge')],ensure_ascii=False,sort_keys=True).encode()).hexdigest()
        return {'state':state if state in {'completed','timeout','cancelled'} else 'blocked',
                'answer':result.get('output',''),'usage':result.get('usage'),'target_evidence':evidence,
                **({} if state=='completed' else {'error':'独立模型执行未完成：'+state,'reason_code':state})}

    def complete_for(self, principal, messages, *, session, cancel_event, timeout_s):
        return self._run(principal,session,messages,'judge',timeout_s,cancel_event)

    def complete(self, principal, messages, *, cancel_event, timeout_s):
        return {'state':'connection_unavailable','output':'','usage':None}

    def finish_session(self, principal, session):
        self.subject(principal)
        return {'state':'not_required'}


class ContinuationProjection:
    """Existing continuation's finite, non-model status projection on this host."""
    def decide(self, action, request, principal):
        require_principal(principal, {'task:manage'})
        if action != 'continuation_projection' or set(request)!={'value'} or type(request['value']) is not dict:
            raise ValueError('invalid_background_request')
        encoded = json.dumps(request['value'],ensure_ascii=False,allow_nan=False)
        if len(encoded.encode())>65536:
            raise ValueError('invalid_background_request')
        return {'value':json.loads(encoded)}
