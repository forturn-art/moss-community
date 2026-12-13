"""Bounded public-data projection declarations; no imports, paths or execution.

A projection makes only the explicitly named, nonsecret policy fields readable
by the trusted platform adapter. It does not expose a plugin service or config.
"""
from dataclasses import dataclass
from dsh_plugin_sdk.configuration import is_nonsecret_configuration_field
from dsh_plugin_sdk.errors import ServiceContractError

_CONTRACTS = {'localization.policy.v1': frozenset({'default_locale', 'available_locales'})}


@dataclass(frozen=True)
class ConfigurationProjection:
    contract: str
    instance_fields: tuple[str, ...]
    tenant_fields: tuple[str, ...]


def parse_configuration_projections(metadata):
    hosting = metadata.get('hosting', {})
    if 'configuration_projections' not in hosting:
        return ()
    invalid = ServiceContractError('invalid_configuration_projection')
    value = hosting['configuration_projections']
    if (type(value) is not dict or set(value) != {'schema_version', 'provides'}
            or type(value['schema_version']) is not int or value['schema_version'] != 1
            or type(value['provides']) is not list or not 1 <= len(value['provides']) <= 8):
        raise invalid
    formal = hosting.get('formal_configuration', {})
    settings = hosting.get('tenant_settings', {})
    methods = hosting.get('methods', {})
    if (type(formal) is not dict or set(formal) != {'fields', 'required_permissions'}
            or type(formal['fields']) is not list or not 1 <= len(formal['fields']) <= 32
            or any(type(key) is not str for key in formal['fields'])
            or len(set(formal['fields'])) != len(formal['fields']) or formal['required_permissions'] != []
            or type(settings) is not dict or type(settings.get('schema')) is not dict
            or type(methods) is not dict or type(methods.get('settings')) is not dict
            or methods['settings'].get('service') != 'platform.plugin.settings.v1'):
        raise invalid
    schemas = {'instance_fields': metadata.get('config_schema'), 'tenant_fields': settings['schema']}
    result, seen = [], set()
    for row in value['provides']:
        if (type(row) is not dict or set(row) != {'contract', 'instance_fields', 'tenant_fields'}
                or type(row['contract']) is not str or row['contract'] not in _CONTRACTS
                or row['contract'] in seen):
            raise invalid
        seen.add(row['contract'])
        for field, schema in schemas.items():
            names = row[field]
            if (type(names) is not list or any(type(key) is not str for key in names)
                    or len(names) != len(set(names)) or set(names) != _CONTRACTS[row['contract']]
                    or type(schema) is not dict or any(key not in schema or not is_nonsecret_configuration_field(key, schema[key]) for key in names)
                    or field == 'instance_fields' and not set(names).issubset(formal['fields'])):
                raise invalid
        result.append(ConfigurationProjection(row['contract'], tuple(row['instance_fields']), tuple(row['tenant_fields'])))
    return tuple(result)


def validate_projection_providers(manifests):
    """Catalog preview validation; ambiguous cold reads separately degrade."""
    bindings = {}
    for provider, manifest in manifests.items():
        for row in parse_configuration_projections(manifest.metadata):
            if row.contract in bindings:
                raise ServiceContractError('duplicate_configuration_projection_provider')
            bindings[row.contract] = provider
    return bindings
