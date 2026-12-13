"""Permission-filtered navigation catalog from built-in targets and loaded plugin UI declarations."""
from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping

from dsh_plugin_runtime.host import require_principal
from dsh_plugin_runtime.execution_scope import require_execution_active
from dsh_plugin_sdk.localization import normalize_message_metadata


_ID = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._:-]{0,127}$")
_ADMIN_PERMISSION = "tenant:admin"
_ADMIN_ACCESS_ANY = frozenset({
    "tenant:admin", "tenant:manage", "account:manage", "account:manage_tenant",
    "group:manage", "group:manage_tenant", "org:manage", "audit:read",
})
_USER_MANAGEMENT_ANY = frozenset({
    "account:manage", "account:manage_tenant", "group:manage", "group:manage_tenant", "org:manage",
})
_RETIRED_ENTRY_IDS = frozenset({"user", "platforms", "permission-catalog", "business-authorization", "sessions"})

# These are real shell targets. Plugin views come only from a loaded manifest's
# hosting.ui declarations and use the hosted-plugin binding below.
_BUILTIN = (
    # id, side, label, icon, real shell target, all-of permissions, any-of permissions
    ("chat", "front", "对话", "message", "chat", (), ()),
    ("cap", "front", "对话管理", "user", "cap", (), ()),
    ("lib", "front", "个人空间", "folder", "lib", (), ()),
    ("set", "front", "设置", "settings", "set", (), ()),
    ("ops", "admin", "运营数据", "chart", "ops", (_ADMIN_PERMISSION,), ()),
    ("tenant", "admin", "租户与用户", "layers", "tenant", (), tuple(sorted(_USER_MANAGEMENT_ANY | {"tenant:admin", "tenant:manage"}))),
    ("authorization", "admin", "授权管理", "shield", "authorization", (), ()),
    ("host", "admin", "能力/插件治理", "plug", "host", (_ADMIN_PERMISSION,), ()),
    ("pub", "admin", "版本发布", "workflow", "pub", (_ADMIN_PERMISSION,), ()),
    ("cfg", "admin", "系统配置", "settings", "cfg", (_ADMIN_PERMISSION,), ()),
)


def _allowed(principal, required: tuple[str, ...], *, side: str,
             required_any: tuple[str, ...] = ()) -> bool:
    permissions = set(principal.permissions)
    if "platform:admin" in permissions:
        return True
    if side == "admin" and not permissions.intersection(_ADMIN_ACCESS_ANY):
        return False
    return set(required).issubset(permissions) and (not required_any or bool(permissions.intersection(required_any)))


def _plugin_entries(facts, principal):
    entries=[]
    for row in sorted(facts['plugins'],key=lambda row:str(row.get('plugin_id',''))):
        require_execution_active()
        if not isinstance(row,Mapping):continue
        plugin_id=row.get('plugin_id')
        if not isinstance(plugin_id,str) or not _ID.fullmatch(plugin_id):continue
        manifest=row.get('catalog');registered=row.get('registered');loaded=row.get('loaded')
        status=row.get('status');sources=row.get('sources')
        if not all(isinstance(item,Mapping) for item in (manifest,registered,loaded,status,sources)):continue
        if row.get('native') is True:
            if status.get('state')!='ACTIVE' or status.get('observation',{}).get('status')!='fresh':continue
            registered_source,loaded_source=sources.get('registered'),sources.get('loaded')
            if (not isinstance(registered_source,Mapping) or not isinstance(loaded_source,Mapping)
                    or registered_source.get('manifest_sha256')!=loaded_source.get('manifest_sha256')
                    or not isinstance(loaded_source.get('manifest_sha256'),str)
                    or not re.fullmatch('[0-9a-f]{64}',loaded_source['manifest_sha256'])
                    or any(source.get('plugin_id')!=plugin_id or source.get('plugin_version')!=manifest.get('version') for source in (registered_source,loaded_source))):continue
        elif row.get('native') is False:
            if status.get('state')!='ready' or status.get('version')!=loaded.get('version'):continue
        else:continue
        if (any(item.get('plugin_id')!=plugin_id or item.get('version')!=manifest.get('version') for item in (registered,loaded))
                or manifest.get('metadata_fingerprint')!=loaded.get('metadata_fingerprint')
                or registered.get('metadata_fingerprint')!=manifest.get('metadata_fingerprint')):continue
        metadata=loaded.get('metadata')
        if not isinstance(metadata,Mapping):continue
        def clean_permissions(value):
            if not isinstance(value,(list,tuple)) or any(not isinstance(item,str) or not item for item in value):return None
            return tuple(sorted(set(value)))
        registered_permissions=clean_permissions(manifest.get('required_permissions'))
        loaded_permissions=clean_permissions(loaded.get('required_permissions'))
        if registered_permissions is None or registered_permissions!=loaded_permissions:continue
        hosting = metadata.get("hosting")
        if not isinstance(hosting, Mapping):
            continue
        ui = hosting.get("ui")
        if not isinstance(ui, Mapping):
            continue
        declaration = hosting.get("navigation", {})
        if not isinstance(declaration, Mapping):
            declaration = {}
        label = metadata.get("label") if isinstance(metadata.get("label"), str) else plugin_id
        for side in ("front", "admin"):
            exported = ui.get(side)
            if not isinstance(exported, str) or not exported:
                continue
            page = declaration.get(side, {})
            if not isinstance(page, Mapping):
                page = {}
            page_permissions = clean_permissions(page.get("required_permissions", ()))
            required_any = clean_permissions(page.get("required_any_permissions", ()))
            if page_permissions is None or required_any is None:
                continue
            required = tuple(sorted(set(loaded_permissions).union(page_permissions)))
            if not _allowed(principal, required, side=side, required_any=required_any):
                continue
            entry_id = page.get("id", f"plugin:{plugin_id}:{side}")
            if not isinstance(entry_id, str) or not _ID.fullmatch(entry_id):
                continue
            page_label = page.get("label", label)
            icon = page.get("icon", metadata.get("icon", "plug"))
            if not isinstance(page_label, str) or not page_label.strip() or len(page_label) > 120:
                page_label = label
            if not isinstance(icon, str) or not re.fullmatch(r"[a-z][a-z0-9-]{0,31}", icon):
                icon = "plug"
            entry = {
                "id": entry_id,
                "side": side,
                "label": page_label.strip(),
                "icon": icon,
                "source": "plugin",
                "provider_id": plugin_id,
                "required_permissions": list(required),
                "enabled": True,
                "ready": True,
                "binding": {"kind": "hosted-plugin", "plugin_id": plugin_id, "view": side},
            }
            # A page-specific name must never inherit the plugin's global name.
            descriptor = page.get("label_descriptor") if "label" in page else metadata.get("label_descriptor")
            checked = normalize_message_metadata({"message_descriptor": descriptor}, plugin_id)
            if "message_descriptor" in checked:
                entry["label_descriptor"] = checked["message_descriptor"]
            workspace_mode = page.get("workspace_mode")
            if (side == "front" and isinstance(workspace_mode, Mapping)
                    and isinstance(workspace_mode.get("label"), str)
                    and 0 < len(workspace_mode["label"].strip()) <= 40
                    and type(workspace_mode.get("owns_sidebar")) is bool):
                entry["workspace_mode"] = {
                    "label": workspace_mode["label"].strip(),
                    "owns_sidebar": workspace_mode["owns_sidebar"],
                }
            if isinstance(metadata.get("category"), str):
                entry["category"] = metadata["category"]
            if required_any:
                entry["required_any_permissions"] = list(required_any)
            if page.get("protected") is True:
                entry["protected"] = True
            entries.append(entry)
    return entries

def snapshot(facts, principal):
    require_principal(principal)
    require_execution_active()
    if (not isinstance(facts,dict) or set(facts)!={'schema_version','plugins'} or facts['schema_version']!=1
            or not isinstance(facts['plugins'],list) or len(facts['plugins'])>256
            or any(not isinstance(row,dict) for row in facts['plugins'])):
        raise ValueError('navigation_snapshot_invalid')
    permissions = set(principal.permissions)
    catalog = []
    for entry_id, side, label, icon, target, required, required_any in _BUILTIN:
        require_execution_active()
        if _allowed(principal, required, side=side, required_any=required_any):
            row = {
                "id": entry_id,
                "side": side,
                "label": label,
                "label_descriptor": {"namespace": "platform-navigation", "key": "nav." + entry_id,
                                     "params": {}, "fallback": label},
                "icon": icon,
                "source": "builtin",
                "provider_id": "platform",
                "required_permissions": list(required),
                "enabled": True,
                "ready": True,
                "binding": {"kind": "builtin", "target": target},
            }
            legacy_icons = {"board": "grid", "cap": "user", "kb": "brain", "set": "gear", "ops": "grid", "tenant": "building", "host": "layers", "pub": "send", "devledger": "file", "cfg": "sliders", "memory": "brain"}
            row["default_icon"] = icon
            row["shell_icon"] = legacy_icons.get(entry_id, icon)
            if required_any:
                # This route accepts one of several existing grants; expose
                # the OR rule explicitly instead of mislabeling it as all-of.
                row["required_any_permissions"] = list(required_any)
            catalog.append(row)
    candidates = catalog + _plugin_entries(facts, principal)
    require_execution_active()
    # Built-in IDs are authoritative and every public ID must be unique.
    counts = {}
    for entry in candidates:
        counts[entry["id"]] = counts.get(entry["id"], 0) + 1
    reserved = _RETIRED_ENTRY_IDS.union(row[0] for row in _BUILTIN)
    result = catalog + [entry for entry in candidates[len(catalog):]
                        if counts[entry["id"]] == 1 and entry["id"] not in reserved]
    require_execution_active()
    encoded = json.dumps(result, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    revision = hashlib.sha256(encoded.encode("utf-8")).hexdigest()
    require_execution_active()
    output={"catalog":result,"catalog_revision":revision}
    return output
