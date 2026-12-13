"""Execution readiness and frozen selection from current public consumers."""
from __future__ import annotations

from copy import deepcopy

from .execution_modes import resolve_mode, MODE_IDS


def _live(app, account):
    if not isinstance(account, dict) or not account.get('account_id') or not account.get('tenant_id'):
        return None
    live = app.account_context(account['account_id'])
    return live if live and live.get('tenant_id') == account['tenant_id'] and live.get('account_id') == account['account_id'] else None


def _tools(app, account, cid):
    live = _live(app, account)
    return app._dialogue_tools_for(live, cid) if live else []


def _host(app):
    return app.hosting_get_host()


def _provides(host, pid):
    public = host.public_services(pid)
    return set((public.get('declared') or {}).get('provides') or []) if isinstance(public, dict) and public.get('state') == 'ready' else set()


def workflow_tool_names(app, account, conversation_id=None):
    live = _live(app, account)
    if not live:
        return set()
    tools = _tools(app, live, conversation_id)
    actual = {t['function']['name'] for t in tools} & set(getattr(tools, 'read_only_names', ()))
    host = _host(app)
    names = set()
    for row in app._chat_assets(live):
        pid = row.get('plugin')
        manifest = host.manifests.get(pid)
        if not manifest or not app.plugin_ready(pid):
            continue
        hosting = manifest.metadata.get('hosting') or {}
        declaration = hosting.get('conversation_workflows') or {}
        if declaration.get('schema_version') != 1:
            continue
        provides = _provides(host, pid)
        for item in declaration.get('items') or []:
            if (isinstance(item, dict) and item.get('read_only') is True
                    and item.get('tool_name') in actual and item.get('provider_interface') in provides):
                names.add(item['tool_name'])
    return names


def native_tool_names(app, account, conversation_id=None):
    tools = _tools(app, account, conversation_id)
    # Only the current authenticated public registry, never desktop/global tools.
    return {t['function']['name'] for t in tools} - {
        'read_memory', 'shell', 'run_code', 'exec', 'write_file', 'spawn_agent'}


def _expert_ready(app, account):
    live = _live(app, account)
    if not live or not app.plugin_ready('task-dialogue'):
        return False
    host = _host(app)
    manifest = host.manifests.get('task-dialogue')
    if not manifest or 'task-dialogue.invoke.v1' not in _provides(host, 'task-dialogue'):
        return False
    if not set(getattr(manifest, 'required_permissions', ()) or ()).issubset(set(live.get('permissions') or ())):
        return False
    declaration = (manifest.metadata.get('hosting') or {}).get('conversation_experts') or {}
    return declaration.get('schema_version') == 1 and any(
        isinstance(item, dict) and item.get('consumer') == 'main_program'
        and item.get('provider_interface') == 'task-dialogue.invoke.v1' and item.get('action') == 'turn'
        and item.get('tools') is False and item.get('read_only') is True and item.get('max_delegations') == 1
        for item in declaration.get('items') or [])


class _Readiness(dict):
    """Original execution mapping with non-serialized presentation provenance."""
    __slots__ = ('_display_reason',)

    def __init__(self, available, reason, key=None):
        super().__init__(available=available, reason=reason)
        self._display_reason = (key, reason)


def readiness_reason_descriptor(ready):
    """Read-only projection; plain same-text mappings never establish ownership."""
    if not isinstance(ready, _Readiness) or ready.get('available') is not False:
        return None
    key, original = ready._display_reason
    if not key or not original or ready.get('reason') != original:
        return None
    from dsh_plugin_sdk.localization import MessageDescriptor
    return MessageDescriptor('platform.common', key, {}, original).to_dict()


def execution_mode_catalog(app, account, conversation_id=None, *, only_mode=None):
    try:
        live = _live(app, account)
    except (AttributeError, KeyError, RuntimeError, TypeError, ValueError, OSError):
        return {'dsh_native': _Readiness(False, '原生运行暂不可用，请稍后重试', 'modelMode.native.unavailable')}
    if not live:
        return {'dsh_native': _Readiness(False, '当前账号不可用，请重新登录', 'modelMode.account.unavailable')}
    try:
        available = bool(app.native_agent_available())
    except (AttributeError, KeyError, RuntimeError, TypeError, ValueError, OSError):
        available = False
    return {'dsh_native': _Readiness(available, '' if available else '原生运行暂不可用，请稍后重试',
            None if available else 'modelMode.native.unavailable')}


def freeze_mode(app, account, conversation_id=None, requested=None, *, include_runtime_values=False):
    if requested is not None and requested not in MODE_IDS:
        raise ValueError('执行方式已退役或未知')
    live = _live(app, account)
    if not live:
        raise ValueError('执行方式缺可信当前账号')
    store = app.conversation_runtime_store()
    snapshot = store.get(live['tenant_id'])
    preference = store.get_mode_preference(live['tenant_id'], live['account_id'], conversation_id) if conversation_id else {'execution_mode': None, 'revision': 0}
    selected = requested if requested is not None else preference['execution_mode'] or snapshot['values']['execution_modes']['default_mode']
    mode = resolve_mode(snapshot, requested, preference['execution_mode'], execution_mode_catalog(app, live, conversation_id, only_mode=selected))
    names = native_tool_names(app, live, conversation_id)
    result = {**mode, 'engine': 'dsh-agent-loop@0.2.2-rc.5', 'config_revision': snapshot['revision'],
            'selection_revision': preference['revision'],
            'scope': {'tenant_id': live['tenant_id'], 'account_id': live['account_id'], 'conversation_id': conversation_id},
            'allowed_tool_names': sorted(names)}
    if include_runtime_values:
        result['runtime_values'] = deepcopy(snapshot['values'])
    return result
