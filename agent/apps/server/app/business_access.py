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
    if metadata and 'business_service' in metadata:
        _require_declared_permissions(account, metadata)
        return require_declared_service(account, plugin_id, resource_store, tool_store)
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


def equivalent_read_assets(resources, tools, candidates=None):
    return set()


def action_source(manifest, policy):
    """Bind the active declaration to the exact issuer and current approved action floor."""
    import json
    from pathlib import Path
    from .business_contract import contract

    metadata = manifest.metadata
    spec = contract(metadata)
    directory = Path(manifest.plugin_dir)
    if directory.parent.name != ".dsh-market-imports":
        return ("platform." + spec["id"], spec, {}) if spec else None
    binding = policy.installed(manifest.plugin_id)
    if not binding:
        if spec:
            raise PermissionError("business_issuer_unverified")
        return None
    if binding["pending"]:
        raise PermissionError("business_release_pending")
    if spec is None:
        if binding["service"]:
            raise PermissionError("business_release_changed")
        return None
    artifact = directory.name.removeprefix(manifest.plugin_id + "-")
    if (not binding["issuer"] or binding["service"] != spec["id"]
            or policy.artifact_issuer(manifest.plugin_id, artifact) != binding["issuer"]):
        raise PermissionError("business_issuer_unverified")
    live = json.loads(binding["actions"] or "{}")
    binding_floors = json.loads(binding["floors"] or "{}")
    # Rollbacks expose only actions that still exist with the current approved semantics.
    spec = {**spec, "actions": {k: a for k, a in spec["actions"].items() if live.get(k) == a["digest"]}}
    return binding["issuer"] + "." + spec["id"], spec, binding_floors


def native_business_action(manifest, account, operation, payload, phase, resolver, asset_stores=None):
    """Invoked by the executor on the frozen request before dispatch and before returning data."""
    import sqlite3
    from .auth import identity_source_for_account_resolver
    from .business_contract import select_request
    from .business_policy import BusinessPolicy
    path = identity_source_for_account_resolver(resolver)
    if path is None:
        raise PermissionError("business_authority_unavailable")
    policy = BusinessPolicy(path)
    try:
        source = action_source(manifest, policy)
        if source is None:
            return
        service, spec, floors = source
        action, objects, recipient = select_request(spec, operation, payload)
        legacy = False
        lookup_legacy = None
        result = policy.decide(account, service, action, objects, recipient, legacy_service=legacy,
                               legacy=legacy and action["id"] == "monthly-summary",
                               minimum=floors.get(action["id"], 0), audit=phase == "dispatch", log_denial=True, lookup_legacy=lookup_legacy)
    except PermissionError:
        raise
    except (ValueError, sqlite3.Error, OSError):
        raise PermissionError("business_authority_unavailable") from None
    if not result["allowed"]:
        raise PermissionError("business_" + result["reason"])


def require_declared_service(account, plugin_id, resource_store, tool_store):
    """Permit entry when a live business action is available. The actual call checks the selected objects."""
    import sqlite3
    from .business_policy import BusinessPolicy
    from .hosting import get_host
    try:
        manifest = get_host().get_manifest(plugin_id)
        policy = BusinessPolicy(resource_store.db_path)
        service, spec, floors = action_source(manifest, policy)
        legacy_assets = set()
        legacy = ("resource:query" in (account.get("permissions") or [])
                  and bool(legacy_assets.intersection(account.get("org_capabilities") or [])))
        if any(policy.decide(account, service, action, [], None, legacy_service=legacy,
                             legacy=legacy and action["id"] == "monthly-summary",
                             minimum=floors.get(action["id"], 0), audit=False, lookup_legacy=legacy_assets.intersection if legacy_assets else None)["allowed"]
               for action in spec["actions"].values()):
            return
    except (AttributeError, TypeError, ValueError, PermissionError, RuntimeError, sqlite3.Error, OSError):
        raise HTTPException(503, "业务授权来源未验证") from None
    raise HTTPException(403, "租户服务、组织动作或个人例外未授权此入口")
