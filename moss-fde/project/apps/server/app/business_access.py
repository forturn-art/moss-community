"""Business grants are independent of management rights; no state at import."""
from fastapi import HTTPException

def parse_authorization(metadata):
    """Validate trusted hosting policy; each omitted entry requires an asset grant."""
    if metadata is None:
        metadata = {}
    if not isinstance(metadata, dict):
        raise HTTPException(403, 'invalid_plugin_authorization')
    hosting = metadata.get('hosting', {})
    if not isinstance(hosting, dict):
        raise HTTPException(403, 'invalid_plugin_authorization')
    policy = hosting.get('authorization', {})
    if not isinstance(policy, dict) or set(policy) - {'direct_plugin', 'registered_resource'}:
        raise HTTPException(403, 'invalid_plugin_authorization')
    result = {'direct_plugin': 'asset_grant', 'registered_resource': 'asset_grant'}
    for entry, mode in policy.items():
        allowed = {'asset_grant', 'declared_permissions'}
        if entry == 'direct_plugin':
            allowed.add('asset_grant_when_registered')
        if not isinstance(mode, str) or mode not in allowed:
            raise HTTPException(403, 'invalid_plugin_authorization')
        result[entry] = mode
    return result



def trusted_plugin_metadata(plugin_id, manifest_for):
    """Read one current trusted declaration and verify its exact plugin identity."""
    if not callable(manifest_for):
        raise HTTPException(503, 'business_authorization_unavailable')
    manifest = manifest_for(plugin_id)
    metadata = getattr(manifest, 'metadata', None)
    if (getattr(manifest, 'plugin_id', None) != plugin_id or not isinstance(metadata, dict)
            or metadata.get('plugin_type', plugin_id) != plugin_id):
        raise HTTPException(503, 'business_authorization_unavailable')
    return metadata


def _require_account(account):
    if (not isinstance(account, dict)
            or not isinstance(account.get('tenant_id'), str) or not account['tenant_id'].strip()
            or not isinstance(account.get('account_id'), str) or not account['account_id'].strip()):
        raise HTTPException(401, '需要当前可信登录身份')


def _require_declared_permissions(account, metadata):
    required = (metadata or {}).get('hosting', {}).get('required_permissions', [])
    if not isinstance(required, list) or not all(isinstance(p, str) and p for p in required):
        raise HTTPException(403, 'invalid_plugin_authorization')
    missing = set(required) - set(account.get('permissions') or ())
    if missing:
        raise HTTPException(403, '缺少插件声明权限：' + ', '.join(sorted(missing)))


def asset_granted(account, asset_id):
    return bool(account) and ('platform:admin' in (account.get('permissions') or [])
                             or asset_id in (account.get('org_capabilities') or []))


def require_asset_grant(account, asset_id):
    if not asset_granted(account, asset_id):
        raise HTTPException(404, '能力不存在或未获组织授权')


def require_plugin_grant(account, plugin_id, resource_store, tool_store, metadata=None):
    """Authorize direct HTTP from the current trusted host declaration and stores.

    The caller supplies current host metadata, never request/config metadata.
    Personal declaration permission removes only the organization asset gate.
    """
    _require_account(account)
    policy = parse_authorization(metadata)
    mode = policy['direct_plugin']
    if mode == 'declared_permissions':
        _require_declared_permissions(account, metadata)
        return
    tools = [t for t in tool_store.list_all() if t.get('front_key') == plugin_id]
    resources = [r for r in resource_store.list_all(include_archived=True) if r.plugin == plugin_id]
    if mode == 'asset_grant_when_registered' and not tools and not resources:
        _require_declared_permissions(account, metadata)
        return
    if 'platform:admin' in (account.get('permissions') or []):
        return
    granted = any(asset_granted(account, t['id']) and not t.get('archived')
                  and t.get('status', 'active') not in ('disabled', 'offline', 'suspended') for t in tools)
    granted = granted or any(asset_granted(account, r.id) and not r.archived
                             and r.active_version_no > 0 and r.status != 'offline' for r in resources)
    if not granted:
        raise HTTPException(403, '该业务插件尚未获组织授权或已停用')


def require_capability_use(account, capability_id, store):
    from .conversation_commands import find_capability
    require_asset_grant(account, capability_id)
    if find_capability(capability_id, account, store, ('none', 'chat', 'task', 'both')) is None:
        raise HTTPException(404, '能力不存在、已停用或未获授权')
    if 'platform:admin' not in (account.get('permissions') or []) and 'task:run' not in (account.get('permissions') or []):
        raise HTTPException(403, '缺少权限：task:run')


def require_resource_use(account, resource_id, store, *, manifest_for=None):
    """Authorize the exact formal resource using a fresh trusted host manifest."""
    from .conversation_commands import find_resource
    _require_account(account)
    resource = find_resource(resource_id, account, store, ('none', 'chat', 'task', 'both'))
    if resource is None:
        raise HTTPException(404, '资源不存在、已停用或未获授权')
    active = store.active_spec(resource_id)
    if active is None:
        raise HTTPException(409, '资源无正式版本，无法使用')
    spec = active[1]
    if getattr(spec, 'plugin', None) != resource.plugin:
        raise HTTPException(409, '资源正式版本与登记插件不一致，请刷新后重试')
    metadata = trusted_plugin_metadata(resource.plugin, manifest_for)
    policy = parse_authorization(metadata)
    if policy['registered_resource'] == 'declared_permissions':
        _require_declared_permissions(account, metadata)
    else:
        require_asset_grant(account, resource_id)
    return spec
