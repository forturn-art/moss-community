"""Host-owned access checks for public memory documents, shared by reads and writes."""
import re
from dsh_plugin_runtime.adapters import principal_from_account

LAYERS = ('auto', 'writing_style', 'custom_instructions')

class MemoryAccessDenied(Exception):
    pass


def guard_memory_access(app, account, conversation_id, cancel_event, *, observe=False, learning=True):
    if cancel_event.is_set():
        raise MemoryAccessDenied('cancelled')
    principal = principal_from_account(account)
    current = app.account_context(principal.account_id)
    if (not isinstance(current, dict) or current.get('account_id') != principal.account_id
            or current.get('tenant_id') != principal.tenant_id
            or not principal.account_id or not principal.tenant_id
            or not principal.permissions.issubset(current.get('permissions') or [])
            or 'memory:read' not in principal.permissions):
        raise MemoryAccessDenied('permission_denied')
    conversation = app.conv_store.get(conversation_id)
    if (not isinstance(conversation, dict) or conversation.get('tenant') != principal.tenant_id
            or conversation.get('owner_account_id') != principal.account_id):
        raise MemoryAccessDenied('conversation_not_found')
    config = app.context_config_store.get_config(principal.tenant_id)
    if not isinstance(config, dict) or (learning and config.get('memory_enabled', True) is not True):
        raise MemoryAccessDenied('memory_unavailable')
    host = app.hosting_get_host()
    if observe:
        state = host.status().get('memory', {})
        if (state.get('state') != 'ACTIVE' or state.get('effective_enabled') is not True
                or state.get('observation', {}).get('status') != 'fresh'):
            raise MemoryAccessDenied('memory_unavailable')
    facts = host.describe_call('memory', 'query', principal)
    if (facts.get('permission', {}).get('status') != 'allowed'
            or facts.get('runtime', {}).get('status') != 'ACTIVE'):
        raise MemoryAccessDenied('permission_denied')
    if cancel_event.is_set():
        raise MemoryAccessDenied('cancelled')
    return principal


def query_memory(app, account, conversation_id, cancel_event, action, params, *, learning=True):
    principal = guard_memory_access(app, account, conversation_id, cancel_event, learning=learning)
    reply = app.hosting_call('memory', 'query',
        {'operation': 'documents', 'action': action, 'params': params}, principal,
        cancel_event=cancel_event)
    guard_memory_access(app, account, conversation_id, cancel_event, learning=learning)
    if (not isinstance(reply, dict) or reply.get('ok') is not True
            or not isinstance(reply.get('items'), list) or len(reply['items']) != 1):
        raise MemoryAccessDenied('memory_unavailable')
    return reply['items'][0]



def validate_write_snapshot(value, account, project_id):
    """Validate the public DTO before mutation and before accepting a commit receipt."""
    if (not isinstance(value, dict) or set(value) != {
            'account_id', 'tenant_id', 'generation', 'enabled', 'documents', 'project_id', 'project'}
            or value['account_id'] != account['account_id'] or value['tenant_id'] != account['tenant_id']
            or type(value['generation']) is not int or value['generation'] < 0
            or type(value['enabled']) is not bool or value['project_id'] != project_id
            or not isinstance(value['documents'], dict) or set(value['documents']) != set(LAYERS)
            or (project_id is None and value['project'] is not None)):
        raise MemoryAccessDenied('memory_write_snapshot_invalid')
    for row, project in [(row, False) for row in value['documents'].values()] + [(value['project'], True)]:
        if row is None:
            continue
        keys = {'version', 'digest', 'trim_digest'} if project else {'version', 'digest'}
        if (not isinstance(row, dict) or set(row) != keys
                or not isinstance(row.get('version'), str) or not row['version']
                or any(not isinstance(row.get(key), str) or re.fullmatch('[0-9a-f]{64}', row[key]) is None
                       for key in keys - {'version'})):
            raise MemoryAccessDenied('memory_write_snapshot_invalid')
    return value
