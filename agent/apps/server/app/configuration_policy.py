"""Platform configuration contract checks; no business-plugin IDs or RPC in writes."""
from copy import deepcopy
import hashlib
import json
import sqlite3
from dsh_plugin_sdk.configuration import validate_configuration
from dsh_plugin_runtime.configuration_projections import parse_configuration_projections
from .localization import LocalePolicy,validate_policy,normalize_locale

_FIELDS=('default_locale','available_locales')

class ConfigurationPolicyError(ValueError):
    def __init__(self):super().__init__('configuration_policy_invalid')

class ConfigurationPolicyUnavailable(RuntimeError):
    def __init__(self):super().__init__('configuration_policy_unavailable')

def _revision(value):
    return hashlib.sha256(json.dumps(value,sort_keys=True,ensure_ascii=True,separators=(',', ':')).encode()).hexdigest()

def read_instance_policy(resources,provider,metadata):
    schema = {key: metadata['config_schema'][key] for key in _FIELDS}
    values = {key: deepcopy(spec['default']) for key, spec in schema.items() if 'default' in spec}
    configs = []
    formal_seen = False
    # Account mount choice must never reopen a restricted platform policy.
    # Enumerate the formal authority independently of front-desk filtering.
    for resource in resources.list_all(include_archived=True):
        if resource.plugin != provider:
            continue
        active = resources.active_spec(resource.id)
        if active is not None:
            formal_seen = True
            if resource.archived or resource.status != 'active':
                continue
            version, spec = active
            if spec.plugin != provider or type(spec.config) is not dict:
                raise ValueError('policy_invalid')
            configs.append((resource.id, version, spec.config))
    if len(configs) > 1 or formal_seen and not configs:
        raise ValueError('policy_invalid')
    source = None
    if configs:
        rid, version, config = configs[0]
        values.update({key: deepcopy(config[key]) for key in _FIELDS if key in config})
        source = [rid, version]
    values = validate_configuration(schema, values)
    if set(values) != set(_FIELDS):
        raise ValueError('policy_invalid')
    policy = LocalePolicy(values['default_locale'], tuple(values['available_locales']), _revision([source, values]))
    validate_policy(policy)
    return policy


def _has_policy(metadata):
    return any(row.contract=='localization.policy.v1' for row in parse_configuration_projections(metadata))

def validate_projection_configuration(metadata,config,*,tenant=False,resources=None):
    """Validate a complete candidate; preserve old stored descendants on ancestor edits."""
    try:
        if not _has_policy(metadata):return
        schema=metadata['hosting']['tenant_settings']['schema'] if tenant else metadata['config_schema']
        schema={key:schema[key] for key in _FIELDS}
        values={key:deepcopy(spec['default']) for key,spec in schema.items() if 'default' in spec}
        values.update({key:deepcopy(config[key]) for key in _FIELDS if key in config})
        values=validate_configuration(schema,values)
        if set(values)!=set(_FIELDS):raise ValueError('missing_policy_fields')
        default,available=values['default_locale'],values['available_locales']
        policy=LocalePolicy(None if tenant and default=='' else default,
            None if tenant and available==[] else tuple(available),'candidate')
        validate_policy(policy,tenant=tenant)
        if tenant:
            if resources is None:raise ConfigurationPolicyUnavailable()
            instance=read_instance_policy(resources,metadata['plugin_type'],metadata)
            if policy.default_locale is not None and normalize_locale(policy.default_locale) not in instance.available_locales:
                raise ValueError('default_locale_not_available')
    except ConfigurationPolicyUnavailable:raise
    except (sqlite3.Error,OSError):raise ConfigurationPolicyUnavailable() from None
    except (ValueError,TypeError,KeyError,AttributeError):raise ConfigurationPolicyError() from None

def platform_resource_manifest(plugin_id):
    # Current in-memory declaration only; no Cordis status/graph read in a DB transaction.
    from .hosting import get_host
    return get_host().current_manifest(plugin_id)

def resource_configuration_validator(manifest_for=platform_resource_manifest):
    def validate(resources,spec,original_plugin=None):
        # resources is the actual transaction view supplied by ResourceStore, never
        # a captured original connection. Instance rules need no descendant reads.
        try:
            manifest=manifest_for(spec.plugin)
            if original_plugin is not None and original_plugin!=spec.plugin:
                original=manifest_for(original_plugin)
                if any(item is not None and _has_policy(item.metadata) for item in (original,manifest)):
                    raise ConfigurationPolicyError()
        except ConfigurationPolicyError:raise
        except Exception:raise ConfigurationPolicyUnavailable() from None
        if manifest is None:return  # No currently registered projection provider.
        if manifest.plugin_id!=spec.plugin:raise ConfigurationPolicyError()
        validate_projection_configuration(manifest.metadata,spec.config)
    return validate

def tenant_configuration_validator(resources):
    return lambda metadata,config:validate_projection_configuration(metadata,config,tenant=True,resources=resources)
