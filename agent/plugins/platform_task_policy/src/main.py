from task_policy import decide
from dsh_plugin_runtime.host import require_principal

ERRORS=frozenset({'invalid_task_rule_request','invalid_test_rule_request','invalid_test_draft','invalid_background_request','invalid_task_rule_action','task_out_of_scope'})
class Rules:
    def __init__(self,context):self._ready=False
    def start(self):self._ready=True
    def health(self):return {'state':'ready' if self._ready else 'failed'}
    def close(self):self._ready=False
    def call(self,operation,payload,principal,config=None,*,cancel_event=None):
        require_principal(principal)
        if not self._ready:raise RuntimeError('task_rules_stopped')
        if operation!='query':raise ValueError('invalid_task_rule_action')
        if cancel_event is not None and cancel_event.is_set():raise RuntimeError('request_cancelled')
        if type(payload)is not dict:raise ValueError('invalid_task_rule_request')
        try:result=decide(payload)
        except (ValueError,TypeError,KeyError,OverflowError,RecursionError) as error:
            code=str(error) if type(error)is ValueError and str(error)in ERRORS else 'invalid_task_rule_request'
            return {'schema_version':1,'action':payload.get('action'),'result':{'error_code':code}}
        if cancel_event is not None and cancel_event.is_set():raise RuntimeError('request_cancelled')
        return result

def create_rules(context):return Rules(context)
