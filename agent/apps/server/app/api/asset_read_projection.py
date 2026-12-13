"""Safe browsing projections; full asset definitions remain platform governance."""
from fastapi import HTTPException
from ..business_access import asset_granted, require_plugin_grant
from ..conversation_commands import find_capability, find_resource
from ..resource_binding import has_platform_binding, protected_resource_tenant_visible, uses_protected_resource_context
from ..panel_catalog import panel_owner, project_surface_panels
from ..presentation_metadata import strip_presentation


def capability_for_reader(cap, account, store):
    if 'platform:admin' in account.get('permissions', []):
        return cap
    if find_capability(cap.id, account, store, ('none', 'chat', 'task', 'both')) is None:
        return None
    versions = [v for v in cap.versions if v.status == 'formal'
                and (v.version_no, v.minor_no) == (cap.active_version_no, cap.active_minor_no)]
    return cap.model_copy(update={'versions': versions}) if versions else None


def resource_for_reader(resource, account, store):
    if 'platform:admin' in account.get('permissions', []):
        return resource
    if ((has_platform_binding(resource) and not protected_resource_tenant_visible(resource, account))
            or not asset_granted(account, resource.id)
            or find_resource(resource.id, account, store, ('none', 'chat', 'task', 'both')) is None):
        return None
    versions = [v.model_copy(update={'spec': v.spec.model_copy(update={'config': {}})})
                for v in resource.versions if v.status == 'formal' and v.version_no == resource.active_version_no]
    return resource.model_copy(update={'versions': versions}) if versions else None


def plugin_front_allowed(meta, account, resource_store, tool_store):
    """Use the existing direct-plugin grant and declared front permissions."""
    plugin_id = meta['plugin_type']
    if uses_protected_resource_context(meta):
        owned = any(resource.plugin == plugin_id and not resource.archived
                    and protected_resource_tenant_visible(resource, account)
                    for resource in resource_store.list_all())
        if not owned:
            return False
    try:
        require_plugin_grant(account, plugin_id, resource_store, tool_store, metadata=meta)
    except HTTPException as exc:
        if exc.status_code in (403, 404):
            return False
        raise
    required = meta.get('hosting', {}).get('navigation', {}).get('front', {}).get('required_permissions', [])
    return not set(required) - set(account.get('permissions') or [])


def public_plugin(meta, account):
    result = {k: meta[k] for k in ('plugin_type', 'name', 'label', 'description', 'version', 'kind',
                                 'actions', 'query_hint', 'state', 'registered', 'has_ui') if k in meta}
    hosting = meta.get('hosting') or {}
    ui = hosting.get('ui') or {}
    # Consumers need declarations to select the public mount, never the Python factory/path.
    mount_keys = ('module', 'front', 'summary', 'admin') if set(account.get('permissions') or []).intersection(
        {'tenant:admin', 'group:manage', 'group:manage_tenant', 'org:manage'}) else ('module', 'front', 'summary')
    result['hosting'] = {'entrypoint': bool(hosting.get('entrypoint'))}
    if hosting.get('ui') is not None:
        result['hosting']['ui'] = {k: ui[k] for k in mount_keys if k in ui}
    permissions = set(account.get('permissions') or [])
    result['hosting']['personal_documents'] = [
        {k: doc[k] for k in ('id', 'name', 'scope', 'hidden', 'context', 'required_permissions') if k in doc}
        for doc in hosting.get('personal_documents', [])
        if isinstance(doc, dict) and isinstance(doc.get('required_permissions'), list)
        and all(isinstance(permission, str) and bool(permission)
                and permission.strip() == permission and permission in permissions
                for permission in doc['required_permissions'])]
    return strip_presentation(result)


def surface_panels(row):
    """maintenance：投影 hosting.surface.panels 的公共声明，供前端装配面板。

    只放面板身份与引用形状；不输出配置、凭据、路径或任何私有实现字段。
    未声明 surface 时返回空列表（前端据此不装配）。
    """
    for source in (row.get('hosting'), row.get('metadata')):
        if not isinstance(source, dict):
            continue
        surface = source.get('surface')
        if not isinstance(surface, dict):
            continue
        return project_surface_panels(surface, panel_owner(row))
    return []


def public_unified(row):
    out = {k: row[k] for k in ('id', 'resource_id', 'kind', 'plugin', 'plugin_type', 'hosted_plugin_id', 'front_key',
                               'name', 'label', 'description', 'category', 'tags', 'icon', 'state',
                               'status', 'archived', 'active_version_no', 'front_available',
                               'effective_enabled', 'retired', 'native_state') if k in row}
    panels = surface_panels(row)
    if panels:
        out['surface_panels'] = panels
    return strip_presentation(out)
