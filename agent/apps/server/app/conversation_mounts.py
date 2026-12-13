"""Current grants + governance + per-account conversation choices, without import side effects."""
from dsh_plugin_runtime.host import is_retired_plugin
from .conversation_commands import find_capability, find_resource
from .hosting import plugin_readiness_observation, plugin_readiness_scope
from .plugin_governance_display import entry_allowed

# Internal services are not independently selected conversational business entries.
BASE_RESOURCES = frozenset({'file', 'local', 'memory'})

def _plugin_states():
    from .hosting import get_host
    try:
        return get_host().status()
    except Exception:
        return {}

@plugin_readiness_scope()
def available_assets(account, capability_store, resource_store, mount_store, plugin_ready,
                     current_account, mounted_only=True, chat_only=True,
                     include_unavailable=False, display_flags=None, surface='conversation'):
    if not account or not account.get('account_id'):
        return []
    live = current_account(account['account_id'])
    if not live or live.get('tenant_id') != account.get('tenant_id'):
        return []
    permissions = set(live.get('permissions') or [])
    admin = 'platform:admin' in permissions
    org_assets = set(live.get('org_capabilities') or [])
    surfaces = ('chat', 'both') if chat_only or surface in ('bot','wechat','selection') else ('none', 'chat', 'task', 'both')
    out = []
    mount_epochs={(m['asset_type'],m['asset_id']):m.get('created_at') for m in mount_store.mounted(live['account_id'])}
    display_flags = display_flags or {}
    states = None
    for kind, store, finder in [('capability', capability_store, find_capability),
                                ('resource', resource_store, find_resource)]:
        for asset in store.list_all():
            pid = getattr(asset, 'plugin', '')
            if pid == 'ocr':
                continue
            allowed = finder(asset.id, live, store, surfaces)
            # Establish disclosure rights before explaining any disabled state.
            if kind == 'capability' and not admin and asset.id not in org_assets:
                continue
            if kind == 'resource' and not admin:
                if 'resource:query' not in permissions:
                    continue
                if pid != 'database' and asset.id not in org_assets:
                    continue
            if not allowed and not include_unavailable:
                continue
            if kind == 'resource':
                if is_retired_plugin(pid):
                    continue
                if pid in BASE_RESOURCES:
                    continue
                # Database is a system-provided service, authorized by resource:query.
                # Its direct conversational invocation still requires the personal choice.
                if not admin and pid != 'database' and asset.id not in org_assets:
                    continue
            observation_failed = False
            try:
                receipt = plugin_readiness_observation(pid)
            except Exception:
                receipt = None
                observation_failed = True
            if receipt is None:
                if states is None:
                    states = _plugin_states()
                state = states.get(pid, {})
            else:
                state = receipt
            reason_code = ''
            reason = ''
            if not allowed:
                if getattr(asset, 'archived', False):
                    reason_code, reason = 'archived', '已归档，请联系管理员核对'
                elif asset.active_version_no <= 0:
                    reason_code, reason = 'unpublished', '尚无正式版本，请联系管理员发布'
                elif getattr(asset, 'status', 'active') == 'offline':
                    reason_code, reason = 'offline', '已下架或到期，请联系管理员核对'
                else:
                    reason_code, reason = 'surface_disabled', '未开放对话用途，请联系管理员核对'
            if not reason_code and not entry_allowed(pid,display_flags.get(asset.id, {}),surface):
                reason_code = 'governance_disabled'
                reason = '管理员已关闭对话用途' if surface=='conversation' else '管理员未开放适用入口'
            if not reason_code and state.get('retired') is True:
                reason_code, reason = 'plugin_retired', '插件已退役，保留历史；仅管理员可恢复为停用'
            if not reason_code and (kind == 'resource' or 'invocation_ready' in state):
                try:
                    ready = state.get('invocation_ready', False) if receipt is not None else plugin_ready(pid)
                except Exception:
                    ready = False
                    reason_code, reason = 'plugin_state_unknown', '当前无法确认插件运行状态'
                if not ready and not reason_code:
                    if observation_failed or state.get('observation', {}).get('status') != 'fresh':
                        reason_code, reason = 'plugin_state_unknown', '当前无法确认插件运行状态'
                    elif state.get('effective_enabled') is False:
                        reason_code, reason = 'plugin_disabled', '插件已停用'
                    else:
                        admission = state.get('execution_admission', {}).get('reason')
                        reason_code, reason = {
                            'worker_exited': ('worker_unavailable', '插件工作进程已退出'),
                            'provider_dependency_unavailable': ('provider_dependency_unavailable', '插件所需的必需服务当前不可用'),
                        }.get(admission) or {
                            'PENDING': ('plugin_dependency_pending', '插件正在等待必需依赖'),
                            'LOADING': ('plugin_loading', '插件正在加载'),
                            'UNLOADING': ('plugin_stopping', '插件正在停止'),
                            'FAILED': ('plugin_failed', '插件加载失败'),
                        }.get(state.get('state'), ('plugin_not_ready', '插件未就绪，请检查加载与配置'))
            if reason_code and not include_unavailable:
                continue
            if mounted_only and not mount_store.is_mounted(live['account_id'], kind, asset.id):
                continue
            active = store.active_spec(asset.id)
            if not active and not reason_code:
                reason_code, reason = 'unpublished', '尚无可用正式版本'
            if not active and not include_unavailable:
                continue
            out.append({'asset_type': kind, 'asset_id': asset.id, 'name': asset.name,
                        'plugin': pid, 'mount': asset.mount, 'category': getattr(asset, 'category', ''),
                        'asset': asset, 'spec': active[1] if active else None, 'account': live,
                        '_mount_epoch':mount_epochs.get((kind,asset.id)),
                        **({'reason_code': reason_code, 'reason': reason,
                            'status': 'unavailable' if reason_code else 'ready'} if include_unavailable else {})})
    return out


def public_asset(row):
    return {key: row[key] for key in ('asset_type', 'asset_id', 'name', 'plugin', 'mount', 'category',
                                      'status', 'reason_code', 'reason') if key in row}


def public_catalog(rows):
    """One safe projection for the personal page and target-account administration."""
    return {key: [public_asset(r) for r in rows if (
        r.get('scope') == 'foundation' if key == 'foundation' else
        r.get('scope') != 'foundation' and (r.get('status') == 'unavailable') == (key == 'unavailable'))]
            for key in ('available', 'unavailable', 'foundation')}


def foundation_rows(account, ready):
    # Existing platform-provided services; readiness does not promise invocation or business health.
    if not account or not account.get('account_id'):
        return []
    result = []
    states=_plugin_states()
    for pid, name, reason in (
        ('file', '文件与材料处理', '按文件权限和本轮材料按需提供'),
        ('memory', '个人指令与记忆', '全局指令、对话风格、项目记忆；后台配置与个人内容分别管理'),
    ):
        try:
            observed=states.get(pid,{})
            available = observed['invocation_ready'] if type(observed.get('invocation_ready')) is bool else bool(ready(pid))
        except Exception:
            available = False
        is_retired=states.get(pid,{}).get('retired') is True
        result.append(dict(asset_type='plugin', asset_id=pid, plugin=pid, name=name,
                           scope='foundation', status='ready' if available else 'unavailable',
                           reason=reason if available else '插件未就绪，请联系管理员核对') |
                      ({'status':'retired','reason_code':'plugin_retired','reason':'插件已退役，保留历史；仅管理员可恢复为停用'} if is_retired else {}))
    return result
