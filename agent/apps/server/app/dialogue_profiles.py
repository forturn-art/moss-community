"""Generic host support for immutable, manifest-declared dialogue profiles."""
from __future__ import annotations

import re
from collections.abc import Mapping
from datetime import datetime
from typing import Any


class DialogueProfileError(ValueError):
    """A profile declaration or persisted binding is malformed or unavailable."""


class ProfessionalWorkInitializationError(RuntimeError):
    """Safe chat-visible setup failure; never carries provider payloads or credentials."""
    def __init__(self):
        super().__init__("专业工作初始化未完成，尚未处理本条要求；请在原会话重新发送，系统会接续原工作。")


_PROFILE_KEYS = {
    "id", "label", "title_prefix", "context_action", "provider_interface", "allowed_tools",
}
_PROFILE_OPTIONAL_KEYS = {"allowed_tool_sources", "default_project_name", "project_marker", "work_initialization"}
_BINDING_KEYS = {
    "schema_version", "type", "profile_id", "label", "title_prefix", "provider",
    "interface", "context_action", "allowed_tools", "platform_project_id", "work_id",
    "config_revision", "allowed_tool_sources",
}
_LEGACY_BINDING_KEYS = _BINDING_KEYS - {"allowed_tool_sources"}
_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$")
_TOOL = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


def _valid_text(value: Any, *, max_length: int = 160, allow_empty: bool = False) -> bool:
    return (isinstance(value, str) and len(value) <= max_length
            and (allow_empty or bool(value.strip())))


def _manifest_metadata(manifest: Any) -> dict | None:
    if isinstance(manifest, dict):
        return manifest
    value = getattr(manifest, "metadata", None)
    return value if isinstance(value, dict) else None


def _tool_sources(raw: Any, *, provider: str, manifests: Mapping | None,
                  own_tool_names: set[str] | None = None, require_manifests: bool = False) -> list[dict]:
    if raw is None:
        raw = []
    if not isinstance(raw, list):
        raise DialogueProfileError("dialogue_profile_tool_source_invalid")
    result = []
    seen_plugins: set[str] = set()
    seen_tools = set(own_tool_names or ())
    for source in raw:
        source_keys = {"plugin_id", "tools"} if isinstance(manifests, Mapping) else {"plugin_id", "tools", "manifest_version"}
        if (not isinstance(source, dict) or set(source) != source_keys
                or not isinstance(source.get("plugin_id"), str)
                or not _ID.fullmatch(source["plugin_id"])
                or source["plugin_id"] == provider
                or source["plugin_id"] in seen_plugins
                or not isinstance(source.get("tools"), list) or not source["tools"]
                or any(not isinstance(name, str) or not _TOOL.fullmatch(name) for name in source["tools"])
                or len(set(source["tools"])) != len(source["tools"])
                or seen_tools.intersection(source["tools"])):
            raise DialogueProfileError("dialogue_profile_tool_source_invalid")
        source_id = source["plugin_id"]
        source_manifest = manifests.get(source_id) if isinstance(manifests, Mapping) else None
        source_metadata = _manifest_metadata(source_manifest)
        if source_metadata is None:
            if require_manifests:
                raise DialogueProfileError("dialogue_profile_tool_source_unavailable")
            # Binding validation has no live manifest. Its source was already
            # validated when the server created the immutable snapshot.
            version = source.get("manifest_version")
            if not isinstance(version, str) or not version.strip():
                raise DialogueProfileError("dialogue_profile_tool_source_invalid")
        else:
            hosting = source_metadata.get("hosting")
            actions = source_metadata.get("actions")
            declarations = hosting.get("dialogue_tools") if isinstance(hosting, dict) else None
            governance = hosting.get("governance") if isinstance(hosting, dict) else None
            if (not isinstance(actions, list) or not isinstance(declarations, list)
                    or not isinstance(governance, dict)
                    or governance.get("callable_by_session") is not True):
                raise DialogueProfileError("dialogue_profile_tool_source_invalid")
            try:
                from .plugin_continuation import valid_contract
                declared = {
                    item.get("name") for item in declarations
                    if isinstance(item, dict)
                    and isinstance(item.get("name"), str)
                    and item.get("action") in actions
                    and isinstance(item.get("parameters"), dict)
                    and valid_contract(item)
                }
            except (AttributeError, TypeError, ValueError):
                declared = set()
            if not set(source["tools"]).issubset(declared):
                raise DialogueProfileError("dialogue_profile_tool_not_declared")
            version = source_metadata.get("version")
            if not isinstance(version, str) or not version.strip():
                raise DialogueProfileError("dialogue_profile_tool_source_version_missing")
        seen_plugins.add(source_id)
        seen_tools.update(source["tools"])
        result.append({
            "plugin_id": source_id,
            "tools": list(source["tools"]),
            "manifest_version": version,
        })
    return result



def professional_provider_readiness(host, plugin_id: str, interface: str) -> tuple[str | None, str | None]:
    """Validate the host's public lifecycle contract without rewriting its states."""
    native = getattr(host, 'native_lifecycle', False) is True
    try:
        state = host.inventory().get(plugin_id)
        if (not isinstance(state, dict) or state.get('version') != state.get('loaded_version')):
            return 'provider_not_ready', None
        if native:
            if (state.get('state') != 'ACTIVE' or state.get('observation', {}).get('status') != 'fresh'
                    or not callable(getattr(host, 'can_invoke', None)) or host.can_invoke(plugin_id) is not True):
                return 'provider_not_ready', None
        elif state.get('state') != 'ready':
            return 'provider_not_ready', None
    except Exception:
        return 'provider_not_ready', None
    try:
        public = host.public_services(plugin_id)
        declared = public.get('declared') if isinstance(public, dict) else None
        if (not isinstance(declared, dict) or interface not in declared.get('provides', ())
                or (not isinstance(public.get('bindings'), list) if native else public.get('state') != 'ready')):
            return 'provider_interface_unavailable', None
    except Exception:
        return 'provider_interface_unavailable', None
    return None, state.get('loaded_version')


def declared_profile(plugin_id: str, metadata: dict, manifests: Mapping | None = None) -> dict | None:
    """Return a validated profile from a plugin manifest, or None if undeclared.

    Provider, interface and tool names come only from the host's registered
    manifest. A profile cannot add tools that are absent from its public dialogue
    tool declarations or target an interface the provider does not declare.
    """
    if not isinstance(plugin_id, str) or not _ID.fullmatch(plugin_id) or not isinstance(metadata, dict):
        return None
    hosting = metadata.get("hosting")
    if not isinstance(hosting, dict):
        return None
    raw = hosting.get("dialogue_profile")
    if raw is None:
        return None
    if (not isinstance(raw, dict)
            or not _PROFILE_KEYS.issubset(raw)
            or set(raw) - (_PROFILE_KEYS | _PROFILE_OPTIONAL_KEYS)):
        raise DialogueProfileError("dialogue_profile_declaration_invalid")
    for key, limit in (("default_project_name", 100), ("project_marker", 12)):
        if key in raw and not _valid_text(raw[key], max_length=limit):
            raise DialogueProfileError("dialogue_profile_declaration_invalid")
    if "work_initialization" in raw and raw["work_initialization"] != {"op": "ensure"}:
        raise DialogueProfileError("dialogue_profile_declaration_invalid")
    profile_id = raw.get("id")
    label = raw.get("label")
    title_prefix = raw.get("title_prefix")
    context_action = raw.get("context_action")
    provider_interface = raw.get("provider_interface")
    allowed_tools = raw.get("allowed_tools")
    actions = metadata.get("actions")
    interfaces = hosting.get("public_interfaces") or metadata.get("public_interfaces") or {}
    provides = interfaces.get("provides") if isinstance(interfaces, dict) else None
    tools = hosting.get("dialogue_tools")
    if (not isinstance(profile_id, str) or not _ID.fullmatch(profile_id)
            or not _valid_text(label, max_length=100)
            or not _valid_text(title_prefix, max_length=80)
            or not isinstance(context_action, str) or not _ID.fullmatch(context_action)
            or not isinstance(provider_interface, str) or not _ID.fullmatch(provider_interface)
            or not isinstance(actions, list) or context_action not in actions
            or not isinstance(provides, list) or provider_interface not in provides
            or not isinstance(allowed_tools, list) or not allowed_tools
            or any(not isinstance(name, str) or not _TOOL.fullmatch(name) for name in allowed_tools)
            or len(set(allowed_tools)) != len(allowed_tools)
            or not isinstance(tools, list)):
        raise DialogueProfileError("dialogue_profile_declaration_invalid")
    if (hosting.get("governance") or {}).get("callable_by_session") is not True:
        raise DialogueProfileError("dialogue_profile_not_callable_by_session")
    declared_tools = set()
    for item in tools:
        if not isinstance(item, dict):
            continue
        name, action, parameters = item.get("name"), item.get("action"), item.get("parameters")
        if (isinstance(name, str) and _TOOL.fullmatch(name) and isinstance(action, str)
                and action in actions and isinstance(parameters, dict)):
            declared_tools.add(name)
    if not set(allowed_tools).issubset(declared_tools):
        raise DialogueProfileError("dialogue_profile_tool_not_declared")
    allowed_tool_sources = _tool_sources(
        raw.get("allowed_tool_sources"), provider=plugin_id, manifests=manifests,
        own_tool_names=set(allowed_tools), require_manifests=raw.get("allowed_tool_sources") is not None,
    )
    profile = {
        "default_project_name": raw.get("default_project_name", label).strip(),
        "project_marker": raw.get("project_marker", "").strip(),
        "id": profile_id,
        "label": label.strip(),
        "title_prefix": title_prefix.strip(),
        "context_action": context_action,
        "provider_interface": provider_interface,
        "allowed_tools": list(allowed_tools),
        "allowed_tool_sources": allowed_tool_sources,
        "provider": plugin_id,
    }
    if "work_initialization" in raw:
        profile["work_initialization"] = {"op": "ensure"}
    return profile


def make_binding(profile: dict, platform_project_id: str | None) -> dict:
    """Create the host-owned immutable identity snapshot for a conversation."""
    if (not isinstance(profile, dict) or not isinstance(profile.get("id"), str)
            or not _ID.fullmatch(profile["id"]) or not isinstance(profile.get("provider"), str)
            or not _ID.fullmatch(profile["provider"]) or not isinstance(profile.get("provider_interface"), str)
            or not _ID.fullmatch(profile["provider_interface"])):
        raise DialogueProfileError("dialogue_profile_declaration_invalid")
    if (platform_project_id is not None
            and (not isinstance(platform_project_id, str) or not _ID.fullmatch(platform_project_id))):
        raise DialogueProfileError("dialogue_profile_project_invalid")
    return validate_binding({
        "schema_version": 1,
        "type": profile["id"],
        "profile_id": profile["id"],
        "label": profile["label"],
        "title_prefix": profile["title_prefix"],
        "provider": profile["provider"],
        "interface": profile["provider_interface"],
        "context_action": profile["context_action"],
        "allowed_tools": list(profile["allowed_tools"]),
        "allowed_tool_sources": list(profile.get("allowed_tool_sources") or []),
        "platform_project_id": platform_project_id,
        "work_id": None,
        "config_revision": None,
    })


def validate_binding(binding: Any) -> dict:
    """Validate a stored host binding before any profile-specific discovery/use."""
    if not isinstance(binding, dict) or set(binding) not in (_BINDING_KEYS, _LEGACY_BINDING_KEYS) or binding.get("schema_version") != 1:
        raise DialogueProfileError("conversation_profile_binding_invalid")
    if set(binding) == _LEGACY_BINDING_KEYS:
        binding = {**binding, "allowed_tool_sources": []}
    if (not isinstance(binding.get("type"), str) or not _ID.fullmatch(binding["type"])
            or binding.get("type") != binding.get("profile_id")
            or not _valid_text(binding.get("label"), max_length=100)
            or not _valid_text(binding.get("title_prefix"), max_length=80)
            or not isinstance(binding.get("provider"), str) or not _ID.fullmatch(binding["provider"])
            or not isinstance(binding.get("interface"), str) or not _ID.fullmatch(binding["interface"])
            or not isinstance(binding.get("context_action"), str) or not _ID.fullmatch(binding["context_action"])
            or not isinstance(binding.get("allowed_tools"), list)
            or any(not isinstance(name, str) or not _TOOL.fullmatch(name) for name in binding["allowed_tools"])
            or len(set(binding["allowed_tools"])) != len(binding["allowed_tools"])):
        raise DialogueProfileError("conversation_profile_binding_invalid")
    try:
        sources = _tool_sources(
            binding.get("allowed_tool_sources"), provider=binding["provider"], manifests=None,
            own_tool_names=set(binding["allowed_tools"]), require_manifests=False,
        )
    except DialogueProfileError:
        raise DialogueProfileError("conversation_profile_binding_invalid") from None
    for key in ("platform_project_id", "work_id"):
        value = binding.get(key)
        if value is not None and (not isinstance(value, str) or not _ID.fullmatch(value)):
            raise DialogueProfileError("conversation_profile_binding_invalid")
    _validate_configuration_ref(binding.get("config_revision"))
    return {**binding, "allowed_tool_sources": sources}


def _validate_configuration_ref(value: Any) -> None:
    """Validate only the provider's actual configuration snapshot, never a guide version."""
    if value is None:
        return
    required = {"revision", "manifest_version", "sha256", "source", "captured_at"}
    if (not isinstance(value, dict) or set(value) != required
            or type(value.get("revision")) is not int or value["revision"] < 0
            or not _valid_text(value.get("manifest_version"), max_length=80)
            or not isinstance(value.get("sha256"), str) or not re.fullmatch(r"[0-9a-f]{64}", value["sha256"])
            or value.get("source") not in {"tenant_settings", "manifest_default"}
            or not _valid_text(value.get("captured_at"), max_length=64)):
        raise DialogueProfileError("conversation_profile_configuration_ref_invalid")
    try:
        parsed = datetime.fromisoformat(value["captured_at"].replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            raise ValueError
    except ValueError:
        raise DialogueProfileError("conversation_profile_configuration_ref_invalid") from None


def binding_matches_profile(binding: Any, profile: dict) -> bool:
    """Check immutable identity; live tool access is still a three-way intersection."""
    try:
        stored = validate_binding(binding)
    except DialogueProfileError:
        return False
    return (isinstance(profile, dict)
            and stored["type"] == profile.get("id")
            and stored["provider"] == profile.get("provider")
            and stored["interface"] == profile.get("provider_interface")
            and stored["context_action"] == profile.get("context_action"))


def filter_profile_tools(tools: list[dict], binding: Any, profile: dict | None,
                         core_tool_names: set[str] | frozenset[str] = frozenset(),
                         tool_sources: dict[str, Any] | None = None) -> list[dict]:
    """Keep common host tools and manifest-authorized tools from current sources."""
    try:
        stored = validate_binding(binding)
    except DialogueProfileError:
        return [tool for tool in tools if _tool_name(tool) in core_tool_names]
    if not binding_matches_profile(stored, profile or {}):
        return [tool for tool in tools if _tool_name(tool) in core_tool_names]
    allowed_by_source = {profile["provider"]: set(stored["allowed_tools"]) & set(profile.get("allowed_tools") or [])}
    stored_sources = {item["plugin_id"]: item for item in stored.get("allowed_tool_sources", [])}
    live_sources = {item["plugin_id"]: item for item in profile.get("allowed_tool_sources", [])}
    for plugin_id, snapshot in stored_sources.items():
        current = live_sources.get(plugin_id)
        if not current or current.get("manifest_version") != snapshot.get("manifest_version"):
            continue
        allowed_by_source[plugin_id] = set(snapshot["tools"]) & set(current.get("tools") or [])

    result = []
    for tool in tools:
        name = _tool_name(tool)
        if name in core_tool_names:
            result.append(tool)
            continue
        if tool_sources is None:
            # Compatibility for callers that only filter provider-owned tools.
            source_id = profile["provider"]
            source_version = None
        else:
            source = tool_sources.get(name)
            if isinstance(source, str):
                source_id, source_version = source, None
            elif isinstance(source, dict):
                source_id = source.get("plugin_id")
                source_version = source.get("manifest_version")
            else:
                continue
        if source_id == profile["provider"] and name in allowed_by_source.get(source_id, set()):
            result.append(tool)
        elif (source_id in allowed_by_source and name in allowed_by_source[source_id]
              and source_version == live_sources.get(source_id, {}).get("manifest_version")):
            result.append(tool)
    return result


def _tool_name(tool: Any) -> str | None:
    try:
        name = tool["function"]["name"]
        return name if isinstance(name, str) else None
    except (KeyError, TypeError):
        return None
