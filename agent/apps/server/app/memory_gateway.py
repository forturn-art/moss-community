"""Compatibility facade for the memory plugin's public documents contract.

No database, private plugin imports or fallback. All identity parameters are
supplied by authenticated controllers or trusted background jobs.
"""
import threading
from fastapi import HTTPException
from .hosting import call, principal_from


class HostedMemoryStore:
    def __init__(self, *, account_for=None):
        self._lock = threading.RLock()
        if account_for is not None and not callable(account_for):
            raise ValueError('memory_account_resolver_required')
        self._account_for = account_for

    def _call(self, action, account_id, tenant_id, params=None, write=False):
        if not account_id or not tenant_id:
            raise ValueError('memory_identity_required')
        resolve = self._account_for
        if resolve is None:
            from .auth import account_context
            resolve = account_context
        account = resolve(account_id)
        if (not isinstance(account, dict) or account.get('account_id') != account_id
                or account.get('tenant_id') != tenant_id):
            raise HTTPException(404, '记忆记录不存在')
        principal = principal_from(account)
        try:
            reply = call('memory', 'invoke' if write else 'query', {'operation':'documents', 'action':action, 'params':params or {}}, principal)
        except Exception as exc:
            raise HTTPException(503, '记忆插件暂不可用，未读取或写入旧记忆。') from exc
        if not reply.get('ok'):
            code = (reply.get('error') or {}).get('code')
            status = {'not_found':404, 'forbidden':403, 'conflict':409, 'invalid_input':422}.get(code,503)
            raise HTTPException(status, '记忆记录不存在' if status == 404 else '记忆插件操作未成功')
        return reply.get('result') if write else reply['items'][0]

    def get_user_memory(self, account_id, tenant_id, layer='auto'):
        return self._call('get_user_memory', account_id, tenant_id, {'layer':layer})

    def set_user_memory(self, account_id, tenant_id, content, layer='auto', expected_version=None):
        params = {'content':content,'layer':layer}
        if expected_version is not None:
            params['expected_version'] = expected_version
        return self._call('set_user_memory', account_id, tenant_id, params, True)

    def get_conversation_settings(self, account_id, tenant_id):
        return self._call('get_conversation_settings', account_id, tenant_id)

    def set_conversation_mode(self, account_id, tenant_id, mode, expected_version, **preferences):
        return self._call('set_conversation_mode', account_id, tenant_id, {'mode':mode,'expected_version':expected_version, **preferences}, True)

    def get_user_preferences(self, account_id, tenant_id):
        return self._call('get_user_preferences', account_id, tenant_id)

    def set_user_preference(self, account_id, tenant_id, key, value):
        return self._call('set_user_preference', account_id, tenant_id, {'key':key,'value':value}, True)

    def list_project_scopes(self, account_id, tenant_id, *, cursor='', limit=100):
        return self._call('list_project_scopes', account_id, tenant_id, {'cursor':cursor, 'limit':limit})

    def get_project_context(self, project_id, account_id, tenant_id):
        return self._call('get_project_context', account_id, tenant_id, {'project_id':project_id})

    def set_project_context(self, project_id, account_id, tenant_id, content):
        return self._call('set_project_context', account_id, tenant_id, {'project_id':project_id,'content':content}, True)

    def get_project_context_by_id(self, context_id, account_id, tenant_id):
        return self._call('get_project_context_by_id', account_id, tenant_id, {'context_id':context_id})

    def list_project_documents(self, project_id, account_id, tenant_id):
        return self._call('list_project_documents', account_id, tenant_id, {'project_id':project_id})

    def search_project_documents(self, project_id, account_id, tenant_id, terms):
        return self._call('search_project_documents', account_id, tenant_id,
                          {'project_id': project_id, 'terms': terms})

    def get_project_document(self, doc_id, account_id, tenant_id):
        return self._call('get_project_document', account_id, tenant_id, {'doc_id':doc_id})

    def create_project_document(self, project_id, account_id, tenant_id, title, content=''):
        return self._call('create_project_document', account_id, tenant_id, {'project_id':project_id,'title':title,'content':content}, True)

    def update_project_document(self, doc_id, content, title, account_id, tenant_id):
        return self._call('update_project_document', account_id, tenant_id, {'doc_id':doc_id,'content':content,'title':title}, True)

    def delete_project_document(self, doc_id, account_id, tenant_id):
        return self._call('delete_project_document', account_id, tenant_id, {'doc_id':doc_id}, True)

    def get_versions(self, memory_type, memory_id, limit, account_id, tenant_id):
        return self._call('get_versions', account_id, tenant_id, {'memory_type':memory_type,'memory_id':memory_id,'limit':limit})

    def restore_version(self, version_id, account_id, tenant_id, expected_version=None):
        params = {'version_id':version_id}
        if expected_version is not None:
            params['expected_version'] = expected_version
        return self._call('restore_version', account_id, tenant_id, params, True)

    def get_version_by_id(self, version_id, account_id, tenant_id):
        return self._call('get_version_by_id', account_id, tenant_id, {'version_id':version_id})

    def export_memory(self, account_id, tenant_id):
        return self._call('export_memory', account_id, tenant_id)

    def clear_user_memory(self, account_id, tenant_id):
        return self._call('clear_user_memory', account_id, tenant_id, write=True)

    def delete_project_memory(self, project_id, tenant_id):
        raise HTTPException(403, '项目记忆管理需要真实管理账号，未执行删除。')

    def commit_learning(self, account_id, tenant_id, **params):
        return self._call('commit_learning', account_id, tenant_id, params, True)

    def accept_proposal(self, account_id, tenant_id, content):
        return self._call('accept_proposal', account_id, tenant_id, {'content':content}, True)

    def enqueue_capture(self, account_id, tenant_id, **params):
        return self._call('enqueue_capture',account_id,tenant_id,params,True)

    def touch_capture(self, account_id, tenant_id):
        return self._call('touch_capture',account_id,tenant_id,write=True)

    def capture_accounts(self, limit=32, after=None):
        raise HTTPException(403, '旧记忆队列枚举未开放，请使用原生受信控制入口。')

    def claim_capture(self, account_id, tenant_id, **params):
        return self._call('claim_capture',account_id,tenant_id,params,True)

    def capture_current(self, account_id, tenant_id, **params):
        return self._call('capture_current',account_id,tenant_id,params)

    def finish_capture(self, account_id, tenant_id, **params):
        return self._call('finish_capture',account_id,tenant_id,params,True)

    def acknowledge_capture(self, account_id, tenant_id, **params):
        return self._call('acknowledge_capture',account_id,tenant_id,params,True)
