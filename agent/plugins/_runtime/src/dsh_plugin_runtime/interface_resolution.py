"""Trusted main-program declaration selection, without a second binding registry.

Selection is not readiness or authorization. The caller must immediately use the
ordinary host call with the original Principal/cancellation and fixed main origin.
Plugins must keep using declared peer calls, never this main-only selector.
"""
from collections.abc import Mapping

from .governance_usage import active_plugin
from .host import HostError, require_principal
from .host_authorization import require_non_control_context
from .public_services import parse_interfaces


def resolve_main_interface(host, interface, operation, principal):
    """Return the unique declared provider id; never start/call a provider.

    Both current CordisHostFacade and the frozen PluginHost expose their existing
    manifest mapping. Read that source on every selection, without inventory(),
    health RPCs, provider configuration, persistent bindings or a cache. Runtime
    availability and tenant/permission checks remain in the subsequent host call.
    """
    require_non_control_context()
    if active_plugin.get() is not None:
        raise PermissionError("main_caller_required")
    require_principal(principal)
    parse_interfaces({"hosting": {"public_interfaces": {"provides": [interface]}}})
    if operation not in {"query", "invoke", "document"} or interface.rsplit(".", 2)[-2] != operation:
        raise ValueError("interface_operation_mismatch")
    manifests = getattr(host, "manifests", None)
    if not isinstance(manifests, Mapping):
        raise HostError("public_manifest_catalog_unavailable")
    matches = []
    other_versions = False
    base = interface.rsplit(".v", 1)[0]
    # Snapshot only references: the canonical host still owns manifests/lifecycle.
    for provider, manifest in tuple(manifests.items()):
        declarations = parse_interfaces(manifest.metadata)
        provides = (declarations or {}).get("provides", ())
        if interface in provides:
            matches.append(provider)
        other_versions = other_versions or any(name.rsplit(".v", 1)[0] == base for name in provides)
    if len(matches) > 1:
        raise HostError("duplicate_service_provider")
    if not matches:
        raise HostError("service_version_mismatch" if other_versions else "unknown_service")
    return matches[0]
