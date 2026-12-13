"""Trusted public database management; business execution stays in SQLGateway."""
from dsh_plugin_runtime.host import require_principal
from .api.request_models import DbConnectionCreateRequest, DbGrantRequest
from .sql_gateway import SQLGateway


class DatabaseService:
    def __init__(self, connection_store, audit_store, *, policy_rules=None, account_resolver=None, owns_stores=False):
        self.store = connection_store
        self.audit = audit_store
        self.gateway = SQLGateway(connection_store, audit_store)
        self.policy_rules=policy_rules
        self.account_resolver=account_resolver
        self.owns_stores=owns_stores
        self._closed=False

    def close(self):
        if self._closed:return
        self._closed=True
        resources=getattr(self,'_owned_resources',(self.audit,self.store) if self.owns_stores else ())
        if resources:
            seen=set()
            for store in resources:
                if id(store) not in seen:
                    seen.add(id(store));store._conn.close()

    def _authorize(self, principal, *, admin=False):
        principal=require_principal(principal, {'platform:admin'} if admin else set())
        if self._closed:raise RuntimeError('database_service_closed')
        resolver=self.account_resolver
        if resolver is None:
            from .auth import account_context
            resolver=account_context
        current=resolver(principal.account_id)
        if (not isinstance(current,dict) or current.get('tenant_id')!=principal.tenant_id
                or (current.get('account_id') or current.get('id'))!=principal.account_id):
            raise PermissionError('database_identity_revoked')
        if admin and 'platform:admin' not in current.get('permissions',[]):
            raise PermissionError('database_permission_revoked')
        return principal

    def _decide(self, action, request, facts, principal):
        from dsh_plugin_runtime.public_services import validate_rule_dto
        from dsh_plugin_runtime.execution_scope import current_execution_cancel, require_execution_active
        rules=self.policy_rules
        if rules is None:
            from .hosting import get_host
            rules=get_host().services['database_policy_rules']
        envelope=validate_rule_dto({'schema_version':1,'action':action,'request':request,'facts':facts})
        value=rules.decide(envelope,principal,cancel_event=current_execution_cancel())
        value=validate_rule_dto(value,response=True,expected_action=action)
        require_execution_active()
        return value['result']

    def connections(self, principal, *, readable_only=False):
        principal = self._authorize(principal)
        rows = self.store.list_connections(tenant_id=principal.tenant_id)
        full=not readable_only and 'platform:admin' in principal.permissions
        authorized=rows if full else [row for row in rows if self.store.check_access(row['id'],principal)]
        public=[{key:row[key] for key in ('id','name','connection_type','owner_scope')} for row in authorized]
        result=self._decide('connections',{'readable_only':readable_only},{'connections':public},principal)
        if set(result)!={'connection_ids'} or not isinstance(result['connection_ids'],list):raise ValueError('invalid_database_policy_result')
        ids=result['connection_ids']
        if len(ids)!=len(set(ids)) or any(not isinstance(value,str) for value in ids):raise ValueError('invalid_database_policy_result')
        by_id={row['id']:row for row in authorized}
        if any(value not in by_id for value in ids):raise ValueError('invalid_database_policy_result')
        self._authorize(principal)
        if full:
            self._authorize(principal,admin=True)
            return [by_id[value] for value in ids]
        # The worker selects only from already authorized IDs. Root checks grants
        # again after the rule process returns; withdrawal never widens a result.
        return [{key:by_id[value][key] for key in ('id','name','connection_type','owner_scope')}
                for value in ids if self.store.check_access(value,principal)]

    def _connection(self, principal, connection_id):
        registered = self.store.get_connection(connection_id)
        if not registered or registered['owner_scope'] == 'tenant' and registered['tenant_id'] != principal.tenant_id:
            raise ValueError('connection_not_found')
        return registered

    def manage(self, principal, action, payload):
        self._authorize(principal,admin=True)
        request={'action':action}
        if action=='connection_save':
            data=payload['connection']
            request['connection']={key:data[key] for key in ('name','connection_type','port','owner_scope') if key in data}
        elif action=='grant_save':
            data=payload['grant']
            request['grant']={key:data[key] for key in ('grantee_scope','grantee_id','permissions','table_whitelist','column_whitelist') if key in data}
        elif action=='grant_revoke':request.update({key:payload.get(key) for key in ('grantee_scope','grantee_id')})
        elif action=='audit':request.update({key:payload[key] for key in ('limit','offset') if key in payload})
        result=self._decide('manage',request,{},principal)
        # Validation rules may reject, but may never rewrite a management command.
        if result!=request:raise ValueError('invalid_database_policy_result')
        self._authorize(principal,admin=True)
        if action == 'connection_save':
            model = DbConnectionCreateRequest.model_validate(payload['connection'])
            if model.owner_scope == 'tenant' and model.tenant_id != principal.tenant_id:
                raise ValueError('connection_not_found')
            result = self.store.add_connection(**model.model_dump())
            self.audit.record('新增数据库连接', result['id'], '已注册',
                              tenant=principal.tenant_id, account=principal.account_id)
            return result
        if action == 'grant_save':
            model = DbGrantRequest.model_validate(payload['grant'])
            self._connection(principal,model.connection_id)
            result = self.store.grant_access(**model.model_dump())
            if result is None:
                raise ValueError('connection_not_found')
            self.audit.record('数据库授权', result['connection_id'], result['id'],
                              tenant=principal.tenant_id, account=principal.account_id)
            return result
        connection_id = payload['connection_id']
        self._connection(principal,connection_id)
        if action == 'grants':
            return self.store.list_grants(connection_id)
        if action == 'audit':
            return {'records':self.audit.list_database_queries(connection_id,principal.tenant_id,
                payload.get('limit',100),payload.get('offset',0))}
        if action == 'grant_revoke':
            scope = payload['grantee_scope']
            grantee = payload['grantee_id']
            if scope not in ('tenant','account') or not isinstance(grantee,str) or not grantee:
                raise ValueError('invalid_grantee')
            changed = self.store.revoke_access(connection_id,scope,grantee)
            self.audit.record('撤销数据库授权',connection_id,'已撤回' if changed else '无需变更',
                              tenant=principal.tenant_id,account=principal.account_id)
            return {'changed':changed}
        if action == 'connection_delete':
            changed = self.store.delete_connection(connection_id)
            self.audit.record('删除数据库连接登记',connection_id,'已移除登记',
                              tenant=principal.tenant_id,account=principal.account_id)
            return {'changed':changed}
        if action == 'credential_migrate':
            result = self.store.migrate_connection_credential(connection_id)
            self.audit.record('迁移数据库凭据',connection_id,'已升级' if result['changed'] else '无需变更',
                              tenant=principal.tenant_id,account=principal.account_id)
            return result
        raise ValueError('unsupported_management_action')
