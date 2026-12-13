"""Selected public source fields, bound to the original catalog producer."""
from pathlib import PurePosixPath
import re

from dsh_plugin_sdk.localization import MessageDescriptor, SUPPORTED_LOCALES
from .development_catalog import ProjectionError, load_catalog_json, read_catalog_source, _SERVICE_ALIASES
from .localization_resources import _read_bundle, LocalizationResourceError

_PROVIDERS = (
    ('platform-sdk:', 'plugins/_runtime/src/dsh_plugin_runtime/source_presentation', 'dsh-runtime-catalog'),
    ('ui:', 'packages/dsh-ui/source-presentation', 'dsh-ui-catalog'),
)
_FIELDS = frozenset(('name', 'summary', 'details.provider', 'details.input',
                     'details.output', 'details.permissions', 'details.failure', 'details.limit'))


def _owns_record(prefix, record_id):
    return record_id.startswith(prefix) or (prefix == 'platform-sdk:' and
           record_id in frozenset(value[0] for value in _SERVICE_ALIASES.values()))


def _read_provider(root, directory, namespace, dependencies):
    reference = directory + '/bindings.json'
    stamp, declaration = load_catalog_json(root, reference)
    dependencies[reference] = stamp.sha256
    if (type(declaration) is not dict or set(declaration) != {'schema_version', 'namespace', 'bindings', 'locales'}
            or type(declaration['schema_version']) is not int or declaration['schema_version'] != 1
            or declaration['namespace'] != namespace
            or declaration['locales'] != {locale: 'locales/' + locale + '.json' for locale in SUPPORTED_LOCALES}
            or type(declaration['bindings']) is not list or not 1 <= len(declaration['bindings']) <= 512):
        raise ValueError('invalid_public_source_declaration')
    bindings = {}
    keys = set()
    contracts = {}
    prefix = next(prefix for prefix, owner_directory, _ in _PROVIDERS if owner_directory == directory)
    for binding in declaration['bindings']:
        if (type(binding) is not dict or set(binding) != {'record_id', 'field_path', 'source_reference', 'source_point', 'descriptor'}
                or type(binding['record_id']) is not str or not _owns_record(prefix, binding['record_id'])
                or len(binding['record_id']) > 256 or not re.fullmatch(r'[a-z0-9][a-z0-9:._-]*', binding['record_id'])
                or type(binding['field_path']) is not str or binding['field_path'] not in _FIELDS
                or type(binding['source_reference']) is not str or not 1 <= len(binding['source_reference']) <= 512
                or type(binding['source_point']) is not str or not 1 <= len(binding['source_point']) <= 1024):
            raise ValueError('invalid_public_source_binding')
        key = (binding['record_id'], binding['field_path'])
        if key in bindings:
            raise ValueError('duplicate_public_source_binding')
        descriptor = MessageDescriptor.from_dict(binding['descriptor'])
        if descriptor.namespace != namespace:
            raise ValueError('public_source_owner_mismatch')
        # These declarations describe fixed source text, never caller parameters.
        if descriptor.params:
            raise ValueError('public_source_parameters_forbidden')
        previous = contracts.setdefault(descriptor.key, descriptor.fallback)
        if previous != descriptor.fallback:
            raise ValueError('ambiguous_public_source_key')
        keys.add(descriptor.key)
        bindings[key] = (binding, descriptor)
    bundles = {}
    for locale in SUPPORTED_LOCALES:
        reference = (PurePosixPath(directory) / declaration['locales'][locale]).as_posix()
        stamp, raw = read_catalog_source(root, reference)
        dependencies[reference] = stamp.sha256
        value, parameters = _read_bundle(raw, namespace, locale)
        if set(value['messages']) != keys or any(parameters.values()):
            raise ValueError('public_source_resource_contract_mismatch')
        bundles[locale] = value['messages']
    return bindings, bundles


def build_public_fields(root, records, record_ids, births, schema_version):
    fields, gaps, dependencies = [], [], {}
    if not births:
        return fields, gaps, dependencies
    for prefix, directory, namespace in _PROVIDERS:
        selected = [record_id for record_id in record_ids if _owns_record(prefix, record_id) and record_id in records]
        if not selected:
            continue
        try:
            bindings, bundles = _read_provider(root, directory, namespace, dependencies)
        except (ValueError, TypeError, KeyError, UnicodeError, LocalizationResourceError):
            gaps.extend({'record_id': record_id, 'reason': 'invalid_public_source_declaration_or_resources'} for record_id in selected)
            continue
        for (record_id, field), (binding, descriptor) in bindings.items():
            if record_id not in selected:
                continue
            record = records[record_id]
            raw = record.get(field) if '.' not in field else record.get('details', {}).get(field[8:])
            birth = births['fields'].get((record_id, field))
            if (birth is None or type(raw) is not str or birth['raw'] != raw
                    or birth['source'] != record['source'] or descriptor.fallback != raw
                    or birth['reference'] != binding['source_reference'] or birth['point'] != binding['source_point']):
                gaps.append({'record_id': record_id, 'field_path': field, 'reason': 'public_source_birth_mismatch'})
                continue
            values = {locale: bundles[locale][descriptor.key] for locale in SUPPORTED_LOCALES}
            if schema_version == 1 and (field == 'details.limit' or values['zh-Hans'] != raw):
                gaps.append({'record_id': record_id, 'field_path': field, 'reason': 'requires_presentation_v2'})
                continue
            proof = {reference: digest for reference, digest in dependencies.items() if reference.startswith(directory + '/')}
            for reference in birth['references']:
                digest = births['sources'].get(reference)
                if digest is None:
                    raise ProjectionError('source_changed')
                proof[reference] = digest
            dependencies.update(proof)
            fields.append({'record_id': record_id, 'field_path': field, 'source': dict(record['source']), 'raw': raw,
                           'declaration': {'reference': directory + '/bindings.json',
                                           'field_path': 'bindings.' + record_id + '.' + field,
                                           'source_reference': birth['reference'], 'source_point': birth['point'],
                                           'descriptor': descriptor.to_dict()},
                           'dependencies': [{'reference': ref, 'sha256': digest} for ref, digest in sorted(proof.items())],
                           'values': values})
    return fields, gaps, dependencies
