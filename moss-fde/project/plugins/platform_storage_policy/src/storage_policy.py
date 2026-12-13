"""Bounded pure rules. No host callbacks, stores, credentials or execution authority."""
import json


def _envelope(payload):
    if (not isinstance(payload,dict) or set(payload)!={'schema_version','action','request','facts'}
            or type(payload['schema_version']) is not int or payload['schema_version']!=1
            or not isinstance(payload['request'],dict) or not isinstance(payload['facts'],dict)):
        raise ValueError('invalid_policy_request')
    try:
        if len(json.dumps(payload,ensure_ascii=False,allow_nan=False).encode())>262144:
            raise ValueError('policy_payload_too_large')
    except (TypeError,OverflowError):raise ValueError('invalid_policy_request') from None
    return payload['action'],payload['request'],payload['facts']


def _fields(value,allowed):
    if not isinstance(value,dict) or set(value)-set(allowed):raise ValueError('invalid_policy_request')


def _string(value,limit=200):
    if not isinstance(value,str) or len(value)>limit:raise ValueError('invalid_policy_request')
    return value


def decide(payload):
    action,request,facts=_envelope(payload)
    result=_decide(action,request,facts)
    response={'schema_version':1,'action':action,'result':result}
    if len(json.dumps(response,ensure_ascii=False,allow_nan=False).encode())>262144:
        raise ValueError('policy_result_too_large')
    return response

_POLICY=('count_limit','size_limit_bytes','dataset_retention_days','dataset_temp_limit_bytes')
_CHECKS=(('count','count_limit','count_limit'),('size_bytes','size_limit_bytes','size_limit'),('temporary_bytes','dataset_temp_limit_bytes','temporary_limit'))


def _capacity(policy,before,after,*,commit=False,tenant=False):
    for usage_key,limit_key,error in _CHECKS:
        limit=policy[limit_key]
        if limit is not None and after[usage_key]>limit and (commit or after[usage_key]>before[usage_key]):
            raise ValueError('quota_exceeded_'+('tenant_' if tenant else '')+error)


def _decide(action,request,facts):
    if action!='admission':raise ValueError('invalid_policy_request')
    _fields(request,{'operation'})
    operation=request.get('operation')
    if operation not in {'policy','usage','reserve','resize','commit','cleanup_pending','release'}:raise ValueError('invalid_policy_request')
    if set(facts)!={'policy','tenant_limits','before','after','tenant_before','tenant_after','current_state','temporary_bytes'}:raise ValueError('invalid_policy_request')
    raw=facts['policy']
    if not isinstance(raw,dict) or set(raw)!=set(_POLICY):raise ValueError('configuration_required')
    policy={}
    for key in _POLICY:
        value=raw[key]
        if value is not None and (type(value) is not int or value<=0 or key=='dataset_retention_days' and value>3650):raise ValueError('configuration_invalid')
        policy[key]=value
    limits=facts['tenant_limits']
    if not isinstance(limits,list) or len(limits)!=2:raise ValueError('configuration_invalid')
    tenant_policy={}
    for key in ('count_limit','size_limit_bytes','dataset_temp_limit_bytes'):
        values=[]
        for section in limits:
            _fields(section,{'count_limit','size_limit_bytes','dataset_temp_limit_bytes'})
            value=section.get(key)
            if value is not None and (type(value) is not int or value<=0):raise ValueError('configuration_invalid')
            if value is not None:values.append(value)
        tenant_policy[key]=min(values) if values else None
    for key in ('before','after','tenant_before','tenant_after'):
        value=facts[key]
        if not isinstance(value,dict) or set(value)!={'count','size_bytes','temporary_bytes'} or any(type(x) is not int or x<0 for x in value.values()):raise ValueError('invalid_policy_request')
    current=facts['current_state'];temporary=facts['temporary_bytes']
    if type(temporary) is not int or temporary<0:raise ValueError('invalid_policy_request')
    targets={'reserve':'reserved','resize':'reserved' if current=='committed' else current,'commit':'committed','cleanup_pending':'cleanup_pending','release':'released'}
    if operation in ('resize','release') and current not in ('reserved','committed','cleanup_pending'):raise ValueError('invalid_reservation_state')
    if operation=='resize' and current=='cleanup_pending':raise ValueError('cleanup_in_progress')
    if operation=='commit':
        if current!='reserved':raise ValueError('invalid_reservation_state')
        if temporary:raise ValueError('temporary_charge_remains')
    if operation=='cleanup_pending' and current not in ('reserved','committed'):raise ValueError('invalid_reservation_state')
    if operation in ('reserve','resize','commit'):
        _capacity(policy,facts['before'],facts['after'],commit=operation=='commit')
        _capacity(tenant_policy,facts['tenant_before'],facts['tenant_after'],commit=operation=='commit',tenant=True)
    return {'policy':policy,'tenant_policy':tenant_policy,'target_state':targets.get(operation)}
