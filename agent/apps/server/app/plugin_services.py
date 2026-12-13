"""Compatible host assembly entry; adapters live with their trusted providers."""
from pathlib import Path
from .platform_paths import workspace_root
from .service_providers.access import PluginAccessService, PLUGIN_REQUIRED_PERMISSIONS
from .service_providers.configuration import HostedPluginConfig
from .service_providers.credentials import HostedCredentialResolver, CREDENTIAL_MAP
from .plugin_settings import PluginSettingsService, PluginSettingsStore
from .store import CredentialStore
from .service_providers import assemble

__all__ = ["build_host_services", "PluginAccessService", "PLUGIN_REQUIRED_PERMISSIONS",
           "HostedPluginConfig", "HostedCredentialResolver", "CREDENTIAL_MAP",
           "PluginSettingsService", "PluginSettingsStore"]

_WORKSPACE_ROOT = workspace_root()  # apps/server/app → 工作区根


def build_host_services(*, db_path=None, credential_store=None, plugin_enabled=None, browser_skill=None,
                        files_root=None, datasets_root=None, write_file=None, approved_manifests=None,
                        resource_store=None, settings_store=None, manifest_for=None,
                        background_supply=None, execution_app=None):
    services = assemble({"db_path": db_path, "plugin_enabled": plugin_enabled, "browser_skill": browser_skill,
                         "files_root": files_root, "datasets_root": datasets_root,
                         "workspace_root": str(_WORKSPACE_ROOT), "write_file": write_file,
                         "approved_manifests": approved_manifests,
                         "resource_store": resource_store, "settings_store": settings_store,
                         "manifest_for": manifest_for,
                         "_trusted_background_supply": background_supply or {},
                         "_trusted_execution_app": execution_app})
    return services, HostedCredentialResolver(credential_store or CredentialStore(db_path))
