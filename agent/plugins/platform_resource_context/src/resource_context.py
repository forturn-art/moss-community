"""Current resource selection rules from finite authorized metadata."""
from dsh_plugin_runtime.public_services import validate_rule_dto

def _id(value,limit=200):return isinstance(value,str) and bool(value.strip()) and len(value)<=limit

def decide(payload):
    payload=validate_rule_dto(payload)
    request=payload['request'];facts=payload['facts']
    if (payload['action']!='resolve' or set(request)!={'plugin_id','resource_id','operation'}
        or set(facts)!={'candidate_count','candidate'} or not _id(request['plugin_id'],100)
        or request['resource_id'] is not None and not _id(request['resource_id'])
        or not _id(request['operation'],32) or type(facts['candidate_count']) is not int
        or facts['candidate_count'] not in (0,1,2)):
        raise ValueError('invalid_resource_context_request')
    count=facts['candidate_count'];candidate=facts['candidate']
    if count!=1:
        if candidate is not None:raise ValueError('invalid_resource_context_facts')
        result={'error_code':'resource_instance_required' if count==2 and request['resource_id'] is None else 'not_found'}
    else:
        if (type(candidate) is not dict or set(candidate)!={'resource_id','plugin_id','formal_version_no'}
            or not _id(candidate['resource_id']) or candidate['plugin_id']!=request['plugin_id']
            or request['resource_id'] is not None and candidate['resource_id']!=request['resource_id']
            or type(candidate['formal_version_no']) is not int or candidate['formal_version_no']<1):
            raise ValueError('invalid_resource_context_facts')
        result=({'error_code':'unsupported_operation'} if request['operation']!='query' else {**candidate,'operation':'query'})
    return validate_rule_dto({'schema_version':1,'action':'resolve','result':result},response=True,expected_action='resolve')
