"""Protected formal resource metadata; never a client-side authorization proof."""
from pathlib import Path
from copy import deepcopy

BINDING_KEY = '_platform_binding'


def validate_binding(value):
    if (not isinstance(value, dict) or not {'owner_tenant_id', 'db_path'}.issubset(value)
            or set(value) - {'owner_tenant_id', 'db_path', 'admin_query_tenant_ids'}
            or not isinstance(value.get('owner_tenant_id'), str) or not value['owner_tenant_id'].strip()
            or not isinstance(value.get('db_path'), str) or not value['db_path']
            or not Path(value['db_path']).is_absolute()):
        raise ValueError('invalid_platform_binding')
    if 'admin_query_tenant_ids' in value:
        ids = value['admin_query_tenant_ids']
        if (not isinstance(ids, list) or len(ids) > 64
                or any(not isinstance(item, str) or not item.strip() or item != item.strip() for item in ids)
                or len(set(ids)) != len(ids)):
            raise ValueError('invalid_platform_binding')
    return deepcopy(value)


def has_platform_binding(resource):
    return resource is not None and any(BINDING_KEY in (v.spec.config or {}) for v in resource.versions)


def protected_resource_tenant_visible(resource, account):
    """Project existing ownership for tenant catalogues without exposing binding fields."""
    if "platform:admin" in (account.get("permissions") or ()):
        return True
    formal = next((version for version in resource.versions
                   if version.status == "formal" and version.version_no == resource.active_version_no), None)
    if formal is None or formal.spec.plugin != resource.plugin:
        return False
    try:
        binding = validate_binding(formal.spec.config.get(BINDING_KEY))
    except ValueError:
        return False
    tenant_id = account.get("tenant_id")
    permissions = set(account.get("permissions") or ())
    return (tenant_id == binding["owner_tenant_id"]
            or (tenant_id in binding.get("admin_query_tenant_ids", ())
                and {"tenant:admin", "resource:query"} <= permissions))


def retain_platform_binding(config, resource=None):
    result = deepcopy(config)
    if BINDING_KEY in result:
        result[BINDING_KEY] = validate_binding(result[BINDING_KEY])
    elif resource is not None:
        candidates = sorted(resource.versions, key=lambda v: v.version_no, reverse=True)
        candidate = next((v for v in candidates if v.status == 'pending'), None)
        if candidate is None:
            candidate = next((v for v in candidates if v.status == 'formal' and v.version_no == resource.active_version_no), None)
        if candidate is not None and BINDING_KEY in candidate.spec.config:
            result[BINDING_KEY] = validate_binding(candidate.spec.config[BINDING_KEY])
    return result



def uses_protected_resource_context(metadata):
    consumes = (metadata.get('hosting') or {}).get('public_interfaces', {}).get('consumes', [])
    return 'platform.resources.context.v1' in consumes


def requires_business_context(resource, manifests):
    """Declared protected consumers stay protected before binding and after rollback."""
    if resource is None:
        return False
    manifest = manifests.get(resource.plugin)
    metadata = getattr(manifest, 'metadata', {}) or {}
    return has_platform_binding(resource) or uses_protected_resource_context(metadata)
