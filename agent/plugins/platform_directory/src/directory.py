"""Finite directory read policies; no identity store or filesystem access."""
import re
from dsh_plugin_runtime.public_services import validate_rule_dto

_ACTIONS={'list_users','validate_user','validate_receiver_tenant','list_clients','validate_receiver_assignment'}
def _id(value,code,maximum=200):
    if not isinstance(value,str) or not value.strip() or len(value)>maximum:raise ValueError(code)
    return value

def _plugin(value):
    if not isinstance(value,str) or not re.fullmatch(r'[\w.-]{1,100}',value):raise ValueError('invalid_plugin_id')
    return value

def _page(value):
    if type(value) is not int or value<0:raise ValueError('invalid_pagination')
    return min(value,100)

def decide(payload):
    payload=validate_rule_dto(payload)
    action=payload['action'];request=payload['request']
    if action not in _ACTIONS or payload['facts']!={}:raise ValueError('invalid_directory_request')
    fields={'list_users':{'query','org_id','limit','offset'},'validate_user':{'account_id'},
            'validate_receiver_tenant':{'tenant_id'},'list_clients':{'plugin_id','limit'},
            'validate_receiver_assignment':{'tenant_id','account_id','client_id','plugin_id'}}
    if set(request)!=fields[action]:raise ValueError('invalid_directory_request')
    try:
        if action=='list_users':
            query=request['query'];org=request['org_id'];offset=request['offset']
            if not isinstance(query,str) or len(query)>256:raise ValueError('invalid_query')
            if org is not None:_id(org,'invalid_org_id')
            if type(offset) is not int or not 0<=offset<=2147483647:raise ValueError('invalid_pagination')
            result={'kind':'users','match':'contains','query':query.strip().lower(),'org_id':org,
                    'limit':_page(request['limit']),'offset':offset,'fields':['id','name','org_id','status'],'order':'created_at'}
        elif action=='validate_user':
            result={'kind':'user_active','account_id':_id(request['account_id'],'invalid_account_id'),'fields':['id','active']}
        elif action=='validate_receiver_tenant':
            result={'kind':'receiver_tenant_active','tenant_id':_id(request['tenant_id'],'invalid_tenant_id'),'fields':['tenant_id','active']}
        elif action=='list_clients':
            result={'kind':'clients','plugin_id':_plugin(request['plugin_id']),'limit':_page(request['limit']),
                    'fields':['id','account_id','user','tool','source_plugin'],'order':'created_desc_id'}
        else:
            values={key:_id(value,'invalid_receiver_assignment') for key,value in request.items()}
            _plugin(values['plugin_id'])
            result={'kind':'receiver_assignment',**values,'fields':['eligible']}
    except ValueError as error:result={'error_code':str(error)}
    return validate_rule_dto({'schema_version':1,'action':action,'result':result},response=True,expected_action=action)
