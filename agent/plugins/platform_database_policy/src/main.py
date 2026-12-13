"""Fixed process rule owner; no platform callbacks."""
from database_policy import decide
ERRORS=frozenset(['database_candidates_too_large', 'invalid_grantee', 'invalid_policy_request', 'policy_payload_too_large', 'policy_result_too_large', 'unsupported_management_action'])

class Rules:
    def __init__(self,context):self._ready=False
    def start(self):self._ready=True
    def close(self):self._ready=False
    def health(self):return {'state':'ready' if self._ready else 'stopped'}
    def call(self,operation,payload,principal,config=None,*,cancel_event=None):
        if not self._ready:raise RuntimeError('policy_stopped')
        if operation!='query':raise ValueError('invalid_policy_request')
        if cancel_event is not None and cancel_event.is_set():raise ValueError('request_cancelled')
        from dsh_plugin_runtime.public_services import validate_rule_dto
        payload=validate_rule_dto(payload)
        try:result=decide(payload)
        except ValueError as error:
            code=str(error)
            if code not in ERRORS:raise
            result={'schema_version':1,'action':payload['action'],'result':{'error_code':code}}
        result=validate_rule_dto(result,response=True,expected_action=payload['action'])
        if cancel_event is not None and cancel_event.is_set():raise ValueError('request_cancelled')
        return result

def create_rules(context):return Rules(context)
