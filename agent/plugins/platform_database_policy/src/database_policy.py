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

def _decide(action,request,facts):
    if action=='connections':
        _fields(request,{'readable_only'});_fields(facts,{'connections'})
        if type(request.get('readable_only',False)) is not bool:raise ValueError('invalid_policy_request')
        rows=facts.get('connections')
        if not isinstance(rows,list) or len(rows)>1000:raise ValueError('database_candidates_too_large')
        ids=[]
        for row in rows:
            _fields(row,{'id','name','connection_type','owner_scope'})
            if set(row)!={'id','name','connection_type','owner_scope'}:raise ValueError('invalid_policy_request')
            for key,value in row.items():_string(value,1000 if key=='name' else 200)
            if row['owner_scope'] not in ('platform','tenant'):raise ValueError('invalid_policy_request')
            ids.append(row['id'])
        return {'connection_ids':ids}
    if action!='manage' or facts:raise ValueError('unsupported_management_action')
    operation=request.get('action')
    if operation not in {'connection_save','grant_save','grants','audit','grant_revoke','connection_delete','credential_migrate'}:
        raise ValueError('unsupported_management_action')
    fields={'connection_save':{'action','connection'},'grant_save':{'action','grant'},'grant_revoke':{'action','grantee_scope','grantee_id'},'audit':{'action','limit','offset'}}.get(operation,{'action'})
    _fields(request,fields)
    if operation=='connection_save':
        connection=request.get('connection');_fields(connection,{'name','connection_type','port','owner_scope'})
        _string(connection.get('name'),1000);_string(connection.get('connection_type','sqlite'),80)
        if connection.get('owner_scope','platform') not in ('platform','tenant'):raise ValueError('invalid_policy_request')
        port=connection.get('port',0)
        if type(port) is not int or not 0<=port<=65535:raise ValueError('invalid_policy_request')
    elif operation=='grant_save':
        grant=request.get('grant');_fields(grant,{'grantee_scope','grantee_id','permissions','table_whitelist','column_whitelist'})
        if grant.get('grantee_scope','tenant') not in ('tenant','account'):raise ValueError('invalid_grantee')
        _string(grant.get('grantee_id',''))
        permissions=grant.get('permissions',['data:read'])
        if not isinstance(permissions,list) or len(permissions)>2 or any(x not in ('data:read','data:export') for x in permissions):raise ValueError('invalid_policy_request')
        tables=grant.get('table_whitelist')
        columns=grant.get('column_whitelist')
        if tables is not None:
            if not isinstance(tables,list) or len(tables)>1000:raise ValueError('invalid_policy_request')
            for table in tables:_string(table)
        if columns is not None:
            if not isinstance(columns,dict) or len(columns)>1000:raise ValueError('invalid_policy_request')
            for table,names in columns.items():
                _string(table)
                if not isinstance(names,list) or len(names)>1000:raise ValueError('invalid_policy_request')
                for name in names:_string(name)
    elif operation=='grant_revoke':
        if request.get('grantee_scope') not in ('tenant','account') or not isinstance(request.get('grantee_id'),str) or not request['grantee_id']:raise ValueError('invalid_grantee')
        _string(request['grantee_id'])
    elif operation=='audit':
        for key,default,minimum,maximum in [('limit',100,1,1000),('offset',0,0,100000000)]:
            value=request.get(key,default)
            if type(value) is not int or not minimum<=value<=maximum:raise ValueError('invalid_policy_request')
    return dict(request)
