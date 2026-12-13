"""Non-secret public rules. No database, network, filesystem or model access."""
import json
from dsh_plugin_runtime.host import Principal

PROVIDERS=frozenset({'deepseek-official','glm-official','openai-compatible'})
MODEL_FIELDS=frozenset({'id','provider','model','display_name','description','capabilities'})
POLICY_FIELDS=frozenset({'connection_id','source_ref','source_revision','tenant_enabled','allow_text','allow_images','managed','context_budget','max_output','reasoning_effort'})


class Invalid(ValueError):
    pass


def fail(code):raise Invalid(code)


def exact_id(value):
    return isinstance(value,str) and 1<=len(value)<=160 and all(ord(c)>=33 and ord(c)!=127 for c in value)


def normalize_entry(value,snapshot):
    if not isinstance(value,dict) or set(value)-{'models','connection','policies'} or 'models' not in value:fail('invalid_entry_request')
    if not isinstance(snapshot,dict) or set(snapshot)!={'models'} or not isinstance(snapshot['models'],list):fail('invalid_entry_request')
    for item in snapshot['models']:
        if not isinstance(item,dict) or set(item)!={'id','provider','model'} or not all(isinstance(v,str) for v in item.values()):fail('invalid_entry_request')
    models=value['models']
    if not isinstance(models,list) or not 1<=len(models)<=64:fail('invalid_catalog')
    result=[];seen=set()
    for item in models:
        if isinstance(item,dict) and 'capability_metadata' in item:fail('model_capabilities_readonly')
        if not isinstance(item,dict) or not {'id','provider','model'}<=set(item) or set(item)-MODEL_FIELDS:fail('invalid_entry_model')
        row={}
        for key,raw in item.items():
            if key=='capabilities':
                if raw not in (['chat'],['asr']):fail('invalid_catalog')
                row[key]=list(raw)
            else:
                if not isinstance(raw,str):fail('invalid_catalog')
                row[key]=raw.strip()
        if not all(exact_id(row[k]) for k in ('id','model')) or row['id'] in seen or row['id'] in {'main','default','product-main'}:fail('invalid_catalog')
        if row['provider'] not in PROVIDERS:fail('unsupported_provider')
        if len(row.get('display_name',''))>80 or len(row.get('description',''))>240:fail('invalid_catalog')
        seen.add(row['id']);result.append(row)
    if 'connection' in value:
        connection=value['connection']
        if not isinstance(connection,dict) or set(connection)-{'id','provider','name','api_base','capabilities','transport'}:fail('invalid_connections')
        for key,raw in connection.items():
            if key=='transport':
                if not isinstance(raw,dict) or set(raw)-{'profile','auth','host','allow_private_http','thinking'}:fail('invalid_connections')
                if any(type(v)is not bool if k=='allow_private_http' else not isinstance(v,str) for k,v in raw.items()):fail('invalid_connections')
            elif key=='capabilities':
                if not isinstance(raw,list) or not raw or any(v not in ('chat','asr','ocr') for v in raw):fail('invalid_connections')
            elif not isinstance(raw,str):fail('invalid_connections')
    policies=value.get('policies',{})
    if not isinstance(policies,dict) or set(policies)-seen:fail('invalid_model_policy')
    for policy in policies.values():
        if not isinstance(policy,dict) or set(policy)-POLICY_FIELDS:fail('invalid_model_policy')
        for key,raw in policy.items():
            if key in {'tenant_enabled','allow_text','allow_images','managed'} and type(raw)is not bool:fail('invalid_model_policy')
            if key in {'context_budget','max_output'} and raw is not None and (type(raw)is not int or raw<=0):fail('invalid_model_policy')
            if key in {'connection_id','reasoning_effort'} and (not isinstance(raw,str) or raw!=raw.strip() or key=='reasoning_effort' and not raw):fail('invalid_model_policy')
        source=policy.get('source_ref','');revision=policy.get('source_revision','')
        if not isinstance(source,str) or not isinstance(revision,str) or bool(source)!=bool(revision):fail('invalid_model_policy')
        if source and (not exact_id(source) or not exact_id(revision)):fail('invalid_model_policy')
        if source and policy.get('connection_id'):fail('invalid_model_policy')
        if source and policy.get('managed') is not True:fail('invalid_model_policy')
        if policy.get('context_budget') is not None and policy.get('max_output') is not None and policy['max_output']>=policy['context_budget']:fail('invalid_model_budget')
    return {'models':result}


def parse_directory(items):
    if not isinstance(items,list) or len(items)>5000:fail('directory_invalid_response')
    result=[];seen=set()
    for item in items:
        if not isinstance(item,dict) or set(item)!={'id'} or not exact_id(item['id']):fail('directory_invalid_response')
        if item['id'] not in seen:
            seen.add(item['id']);result.append({'id':item['id']})
    return {'items':result}


class ModelManagement:
    supports_cancellation=True

    def __init__(self):self.started=False
    def start(self):self.started=True
    def close(self):self.started=False
    def health(self):return {'state':'ready' if self.started else 'failed'}

    def call(self,operation,payload,principal,config=None,*,cancel_event=None):
        try:
            if not isinstance(principal,Principal) or not {'platform:admin','tenant:admin'}&principal.permissions:fail('forbidden')
            if not self.started:fail('model_configuration_policy_unavailable')
            if cancel_event is not None and cancel_event.is_set():fail('request_cancelled')
            if operation!='invoke' or not isinstance(payload,dict):fail('invalid_entry_request')
            # Reject non-JSON objects/non-finite numbers, without reflecting input.
            try:encoded=json.dumps(payload,allow_nan=False)
            except (TypeError,ValueError,RecursionError):fail('invalid_entry_request')
            if len(encoded)>2*1024*1024:fail('invalid_entry_request')
            if payload.get('action')=='normalize_entry' and set(payload)=={'action','entry','snapshot'}:
                result=normalize_entry(payload['entry'],payload['snapshot'])
            elif payload.get('action')=='parse_directory' and set(payload)=={'action','items'}:
                result=parse_directory(payload['items'])
            else:fail('invalid_entry_request')
            return {'ok':True,'result':result,'error':None}
        except Invalid as error:
            return {'ok':False,'result':None,'error':{'code':str(error),'message':'配置规则未通过校验。'}}


def create_plugin(context):return ModelManagement()
