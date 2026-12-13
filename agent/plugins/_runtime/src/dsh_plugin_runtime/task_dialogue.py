"""Public client for task-dialogue.invoke.v1; no business implementation imports."""
import json
import re
import time
from .host import require_principal

INTERFACE='task-dialogue.invoke.v1'

REQUESTED_MODEL_SCHEMA={'type':'string','minLength':1,'maxLength':128,
                        'pattern':r'^[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}$'}

def validate_requested_model(value):
    """Validate a per-call catalog ID; never select a model from message text."""
    if not isinstance(value,str) or not re.fullmatch(REQUESTED_MODEL_SCHEMA['pattern'],value):
        raise ValueError('invalid_requested_model')
    return value


class DialogueClient:
    def __init__(self,services,principal,*,cancel_event=None,deadline=None,task_id=None,output_schema=None):
        require_principal(principal)
        self.service=services.get('plugin_calls');self.principal=principal;self.cancel_event=cancel_event;self.deadline=deadline or time.monotonic()+120;self.task_id=task_id;self.receipts=[];self.configuration_revision=None;self.output_schema=output_schema
    def turn(self,payload):
        if self.service is None:raise ValueError('assistant_service_missing')
        left=self.deadline-time.monotonic()
        if left<=0:raise TimeoutError('timeout')
        result=self.service.call(INTERFACE,'invoke',{**payload,**({'output_schema':self.output_schema} if self.output_schema is not None else {}),'action':'turn','timeout_s':min(180,left),'task_id':self.task_id,**({'expected_configuration_revision':self.configuration_revision} if self.configuration_revision is not None else {})},self.principal,cancel_event=self.cancel_event)
        receipt=result.get('result')or{};self.receipts.append(receipt)
        if result.get('ok'):self.configuration_revision=(receipt.get('configuration')or{}).get('revision')
        if not result.get('ok'):raise ValueError(result.get('error') or 'assistant_failed')
        return receipt
    def complete(self,body,*,requested_model=None):
        selection={} if requested_model is None else {'requested_model':validate_requested_model(requested_model)}
        result=self.turn({'mode':'structured','messages':body['messages'],
                          **({'max_tokens':body['max_tokens']} if 'max_tokens' in body else {}),**selection})
        return {'model':result.get('model'),'usage':result.get('usage'),'choices':[{'finish_reason':'stop','message':{'content':json.dumps(result['output'],ensure_ascii=False)}}]}
    def __call__(self,messages):
        return self.turn({'mode':'structured','messages':messages})['output']

class DialogueBridge:
    def __init__(self,services):self.services=services
    def describe(self,principal):
        principal=require_principal(principal)
        describe=getattr(self.services.get('plugin_calls'),'describe',None)
        if callable(describe):return describe(INTERFACE,'invoke',principal)
        return {'schema_version':1,'interface':INTERFACE,'operation':'invoke','declared':None,
                'binding':{'status':'unknown','provider':None},'runtime':{'status':'unknown'},
                'permission':{'status':'unchecked'},'health':{'status':'unchecked'},'available':False}
    def for_principal(self,principal,**kwargs):return DialogueClient(self.services,principal,**kwargs)
