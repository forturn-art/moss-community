"""Trusted formal-resource configuration; fields/permissions are plugin declarations."""
from copy import deepcopy, copy
import re
import threading
from dsh_plugin_runtime.host import require_principal
from dsh_plugin_runtime.public_services import ServiceDescriptor
from ..plugin_settings import PluginSettingsService, PluginSettingsStore
from ..store import ResourceStore
from ..configuration_policy import resource_configuration_validator, tenant_configuration_validator


def is_nonsecret_configuration_field(key, spec):
    """Share the SDK guard for scalar and explicitly bounded nonsecret structures."""
    from dsh_plugin_runtime.configuration import is_nonsecret_configuration_field as declared
    return declared(key, spec)


def _loaded_manifest(plugin_id):
    from ..hosting import get_host
    host = get_host()
    instance = host.instances.get(plugin_id)
    if instance is None:
        # A published backup provider retains the original trusted context after
        # stop. This grants no execution and never selects a new disk declaration.
        registry = host.services.get('backup_registry')
        instance = getattr(registry, 'providers', {}).get(plugin_id)
    return getattr(getattr(instance, 'context', None), 'manifest', None)


class HostedPluginConfig:
    """Only declared fields cross the public boundary; business defaults stay local."""
    def __init__(self, resources, *, manifest_for=None, owns_resources=False, on_close=None):
        self.resources = resources
        self.manifest_for = manifest_for or _loaded_manifest
        self._owns_resources = owns_resources
        self._closed = False
        self._resources_closed = False
        self._lock = getattr(resources, '_lock', None) or threading.RLock()
        self._on_close = on_close

    def close(self):
        with self._lock:
            self._closed = True
            if self._owns_resources and not self._resources_closed:
                self.resources._conn.close()
                self._resources_closed = True
            if self._on_close is not None:
                self._on_close()
                self._on_close = None

    @staticmethod
    def _declaration(manifest):
        metadata = manifest.metadata
        hosting = metadata.get('hosting', {})
        if 'formal_configuration' not in hosting:
            return None
        value = hosting['formal_configuration']
        invalid = ValueError('invalid_formal_configuration')
        if not isinstance(value, dict) or set(value) != {'fields', 'required_permissions'}:
            raise invalid
        fields, permissions = value['fields'], value['required_permissions']
        schema = metadata.get('config_schema', {})
        if (not isinstance(fields, list) or not 1 <= len(fields) <= 32
                or any(not isinstance(k, str) or not re.fullmatch(r'[a-zA-Z_][a-zA-Z0-9_]{0,63}', k) for k in fields)
                or len(set(fields)) != len(fields) or not isinstance(schema, dict)
                or any(k not in schema or not is_nonsecret_configuration_field(k, schema[k]) for k in fields)
                or not isinstance(permissions, list)
                or any(not isinstance(k,str) or not re.fullmatch(r'[a-z][a-z0-9_.:-]{0,127}',k) for k in permissions)
                or len(set(permissions)) != len(permissions)):
            raise invalid
        return fields, permissions

    def __call__(self, plugin_id, principal):
        with self._lock:
            if self._closed:
                raise RuntimeError('plugin_config_closed')
            return self._configuration(plugin_id, principal)

    def _configuration(self, plugin_id, principal):
        require_principal(principal)
        manifest = self.manifest_for(plugin_id)
        if manifest is None:
            raise ValueError('plugin_config_manifest_unavailable')
        if manifest.plugin_id != plugin_id or manifest.metadata.get('plugin_type') != plugin_id:
            raise ValueError('plugin_config_manifest_mismatch')
        declaration = self._declaration(manifest)
        if declaration is None:
            return None
        fields, permissions = declaration
        require_principal(principal, set(permissions))
        configs = []
        for resource in self.resources.list_all():
            if resource.plugin != plugin_id or resource.archived:
                continue
            active = self.resources.active_spec(resource.id)
            if active:
                spec = active[1]
                if spec.plugin != plugin_id:
                    raise ValueError('plugin_config_plugin_mismatch')
                configs.append(spec.config)
        if len(configs) > 1:
            raise ValueError('plugin_config_instance_required')
        config = configs[0] if configs else {}
        result = {key:deepcopy(config[key]) for key in fields if key in config}
        from dsh_plugin_runtime.configuration import validate_configuration, ConfigValidationError
        try:
            return validate_configuration(manifest.metadata.get('config_schema', {}), result)
        except ConfigValidationError:
            raise ValueError('invalid_formal_configuration_value') from None


DESCRIPTORS = (
    ServiceDescriptor('platform.plugin.settings.v1', 'plugin_settings', 'platform.settings', 'tenant', 'self'),
    ServiceDescriptor('platform.plugin.config.v1', 'plugin_config', 'platform.configuration', 'request', 'self'),
)
# These two SQLite adapters share one real Cordis owner. No factory runs at assembly.
CORDIS_OWNER = 'platform-plugin-configuration'
DEPENDENCIES = ()


def create(options):
    db_path = options.get('db_path')
    manifest_for = options.get('manifest_for')
    settings_store = options.get('settings_store')
    owns_settings = settings_store is None
    if owns_settings:
        settings_store = PluginSettingsStore(db_path)
    settings = PluginSettingsService(settings_store, manifest_for=manifest_for, owns_store=owns_settings)
    config = None
    resources = None
    deployment = options.get('_deployment_options', options)
    previous = deployment.get('_default_resources')
    try:
        resources = options.get('resource_store')
        owns_resources = resources is None
        if owns_resources:
            resources = ResourceStore(db_path)
        resources.configuration_validator = resource_configuration_validator(manifest_for or _loaded_manifest)
        settings.configuration_validator = tenant_configuration_validator(resources)
        def release_resources():
            if deployment.get('_default_resources') is resources:
                deployment.pop('_default_resources', None)
        config = HostedPluginConfig(resources, manifest_for=manifest_for,
            owns_resources=owns_resources, on_close=release_resources)
        deployment['_default_resources'] = resources
        from ..services.bootstrap_support import ensure_declared_default_resources
        approved = options.get('approved_manifests')
        bootstrap_resources = resources
        if approved:
            # The initial approved root is available before a loaded runtime.
            # Borrow the existing connection/lock in a local view; do not change
            # another caller's validation authority for the bootstrap window.
            from .record import _approved_manifests
            bootstrap_resources = copy(resources)
            bootstrap_resources.configuration_validator = resource_configuration_validator(_approved_manifests(approved).get)
        ensure_declared_default_resources(bootstrap_resources, approved, deployment_options=deployment, initial_catalog=True)
        return {'plugin_settings': settings, 'plugin_config': config}
    except BaseException:
        try:
            if config is not None:
                config.close()
        finally:
            try:
                settings.close()
            finally:
                if previous is not None:
                    deployment['_default_resources'] = previous
        raise
