"""Only source-born public steps and consumer notes; no general path traversal."""
import re

from dsh_plugin_sdk.localization import MessageDescriptor, SUPPORTED_LOCALES
from .development_catalog import (
    CATALOG_REFERENCE, ProjectionError, _SERVICE_ALIASES, _UI_EXPORTS,
    load_catalog_json,
)
from .localization_resources import _read_bundle, LocalizationResourceError
from .development_catalog import read_catalog_source

UI_DIRECTORY = 'packages/dsh-ui/source-presentation-compound'
SDK_DIRECTORY = 'plugins/_runtime/src/dsh_plugin_runtime/source_presentation_compound'
UI_NAMESPACE = 'dsh-ui-catalog-compound'
SDK_NAMESPACE = 'dsh-runtime-catalog-compound'
README = 'packages/dsh-ui/README.md'
PACKAGE = 'packages/dsh-ui/package.json'
SDK_SOURCE = 'plugins/_runtime/src/dsh_plugin_runtime/public_services.py'
NOTE_FALLBACK = '{{consumerName}} · hosting.public_interfaces.consumes源码声明；运行未核验'
_SLOTS = re.compile(r'{{\s*([A-Za-z][A-Za-z0-9_]*)\s*}}', re.ASCII)
_NOTE_PATH = re.compile(r'details\.consumers\.(0|[1-9][0-9]?)\.note\Z')
_UI_IDS = frozenset(row[1] for row in _UI_EXPORTS)


def _note_index(field):
    match = _NOTE_PATH.fullmatch(field)
    return int(match[1]) if match and int(match[1]) < 64 else None


def _consumer_record(record):
    record_id = record.get('id');details = record.get('details');source = record.get('source')
    if type(record_id) is not str or type(details) is not dict or type(source) is not dict:
        return False
    interface = details.get('interface')
    if type(interface) is not str:
        return False
    if source.get('reference') == SDK_SOURCE:
        alias = _SERVICE_ALIASES.get(interface)
        return record_id == 'platform-sdk:' + interface or bool(alias and record_id == alias[0])
    provider = details.get('providerId')
    return (type(provider) is str and source.get('reference') == 'plugins/' + provider + '/plugin.json'
            and record_id == 'plugin:' + provider + ':' + interface)


def field_value(record, field):
    """The only two compound shapes. Unknown, noncanonical paths have no value."""
    details = record.get('details')
    if type(details) is not dict:
        return None
    if field in ('details.steps.0', 'details.steps.1') and record.get('id') in _UI_IDS:
        steps = details.get('steps');index = int(field[-1])
        return steps[index] if type(steps) is list and index < len(steps) else None
    index = _note_index(field)
    rows = details.get('consumers')
    if index is not None and _consumer_record(record) and type(rows) is list and index < len(rows):
        row = rows[index]
        return row.get('note') if type(row) is dict else None
    return None


def _parameters(template):
    names = _SLOTS.findall(template)
    if len(names) != len(set(names)):
        raise ValueError('repeated_compound_parameter')
    return names


def _format(template, params):
    return _SLOTS.sub(lambda match: str(params[match[1]]), template)


def _read_resources(root, directory, namespace, dependencies):
    reference = directory + '/bindings.json'
    stamp, data = load_catalog_json(root, reference);dependencies[reference] = stamp.sha256
    shape = {'schema_version', 'namespace', 'locales', 'bindings' if directory == UI_DIRECTORY else 'template'}
    if (type(data) is not dict or set(data) != shape or type(data['schema_version']) is not int
            or data['schema_version'] != 1 or data['namespace'] != namespace
            or data['locales'] != {locale: 'locales/' + locale + '.json' for locale in SUPPORTED_LOCALES}):
        raise ValueError('invalid_compound_declaration')
    contracts = {}
    bindings = {}
    if directory == UI_DIRECTORY:
        if type(data['bindings']) is not list or not 1 <= len(data['bindings']) <= 22:
            raise ValueError('invalid_compound_bindings')
        for binding in data['bindings']:
            if (type(binding) is not dict or set(binding) != {'record_id', 'field_path', 'source_reference', 'source_point', 'descriptor'}
                    or type(binding['record_id']) is not str or binding['record_id'] not in _UI_IDS
                    or binding['field_path'] not in ('details.steps.0', 'details.steps.1')
                    or binding['source_reference'] != README or type(binding['source_point']) is not str):
                raise ValueError('invalid_compound_step_binding')
            descriptor = MessageDescriptor.from_dict(binding['descriptor'])
            names = _parameters(descriptor.fallback)
            if (descriptor.namespace != namespace or set(names) != set(descriptor.params)
                    or len(names) > 8 or names != ['code' + str(index) for index in range(len(names))]
                    or any(type(v) is not str for v in descriptor.params.values())):
                raise ValueError('invalid_compound_step_parameters')
            pair = (binding['record_id'], binding['field_path'])
            if pair in bindings or descriptor.key in contracts:
                raise ValueError('duplicate_compound_step')
            contracts[descriptor.key] = names
            bindings[pair] = (binding, descriptor)
    else:
        template = data['template']
        if (type(template) is not dict or set(template) != {'key', 'fallback', 'parameter_names', 'source_reference', 'source_point'}
                or template['key'] != 'consumer.note' or template['fallback'] != NOTE_FALLBACK
                or template['parameter_names'] != ['consumerName'] or template['source_reference'] != CATALOG_REFERENCE
                or template['source_point'] != '_consumers_by_interface.note'):
            raise ValueError('invalid_consumer_note_template')
        contracts['consumer.note'] = ['consumerName']
    bundles = {}
    for locale in SUPPORTED_LOCALES:
        reference = directory + '/locales/' + locale + '.json'
        stamp, raw = read_catalog_source(root, reference);dependencies[reference] = stamp.sha256
        value, parameters = _read_bundle(raw, namespace, locale)
        if set(value['messages']) != set(contracts):
            raise ValueError('compound_resource_keys_mismatch')
        for key, expected in contracts.items():
            # The source contract is deliberately narrower than generic MessageDescriptor.
            actual = _parameters(value['messages'][key])
            if actual != expected or set(parameters[key]) != set(expected):
                raise ValueError('compound_resource_parameters_mismatch')
        bundles[locale] = value['messages']
    return data, bindings, bundles


def _note_context(record, field):
    index = _note_index(field)
    if index is None:
        return None
    details = record.get('details');rows = details.get('consumers') if type(details) is dict else None
    if type(rows) is not list or index >= len(rows) or type(rows[index]) is not dict:
        return None
    row = rows[index]
    if any(type(value) is not str for value in (row.get('file'), row.get('symbol'), details.get('interface'))):
        return None
    return {'index': index, 'file': row['file'], 'symbol': row['symbol'], 'interface': details['interface']}


def _mandatory_sources(record, *, note, context=None):
    if note:
        return {record['source']['reference'], CATALOG_REFERENCE, context['file']}
    else:
        mandatory = {record['source']['reference'], PACKAGE, README, CATALOG_REFERENCE}
        types = record['details'].get('typesReference')
        if types is not None:
            mandatory.add(types)
        return mandatory


def _source_proof(record, birth, directory, dependencies, sources, *, note):
    mandatory = _mandatory_sources(record, note=note, context=birth.get('context'))
    if set(birth['references']) != mandatory:
        raise ValueError('incomplete_compound_source_proof')
    proof = {ref: digest for ref, digest in dependencies.items() if ref.startswith(directory + '/')}
    for reference in mandatory:
        digest = sources.get(reference)
        if digest is None:
            raise ProjectionError('source_changed')
        proof[reference] = digest
    if proof.get(record['source']['reference']) != record['source']['sha256']:
        raise ProjectionError('source_changed')
    return proof


def build_compound_fields(root, records, record_ids, births):
    fields, gaps, dependencies = [], [], {}
    for record_id in record_ids:
        record = records.get(record_id)
        if record and _consumer_record(record) and len(record['details'].get('consumers', [])) > 64:
            raise ProjectionError('presentation_too_large')
    selected = {(rid, field): birth for (rid, field), birth in births.get('compound_fields', {}).items()
                if rid in record_ids and rid in records}
    for directory, namespace, note in [(UI_DIRECTORY, UI_NAMESPACE, False), (SDK_DIRECTORY, SDK_NAMESPACE, True)]:
        own = {pair: birth for pair, birth in selected.items()
               if (_consumer_record(records[pair[0]]) if note else pair[0] in _UI_IDS)}
        if not own:
            continue
        provider_dependencies = {}
        try:
            declaration, bindings, bundles = _read_resources(root, directory, namespace, provider_dependencies)
        except (ValueError, TypeError, KeyError, UnicodeError, LocalizationResourceError):
            gaps.extend({'record_id': rid, 'field_path': field, 'reason': 'invalid_compound_declaration_or_resources'} for rid, field in own)
            continue
        dependencies.update(provider_dependencies)
        for (record_id, field), birth in own.items():
            record = records[record_id];raw = field_value(record, field)
            try:
                if (type(raw) is not str or birth['raw'] != raw or birth['source'] != record['source']
                        or _format(birth['template'], birth['params']) != raw):
                    raise ValueError('compound_birth_mismatch')
                if note:
                    context = _note_context(record, field)
                    if (context is None or birth.get('context') != context
                            or birth['reference'] != CATALOG_REFERENCE or birth['point'] != '_consumers_by_interface.note'
                            or birth['template'] != NOTE_FALLBACK or set(birth['params']) != {'consumerName'}):
                        raise ValueError('consumer_context_mismatch')
                    descriptor = MessageDescriptor(namespace, 'consumer.note', dict(birth['params']), NOTE_FALLBACK)
                else:
                    binding, descriptor = bindings[(record_id, field)]
                    if (birth['reference'] != binding['source_reference'] or birth['point'] != binding['source_point']
                            or birth['template'] != descriptor.fallback or birth['params'] != descriptor.params):
                        raise ValueError('step_contract_mismatch')
                proof = _source_proof(record, birth, directory, provider_dependencies, births['sources'], note=note)
                row = {'record_id': record_id, 'field_path': field, 'source': dict(record['source']), 'raw': raw,
                       'declaration': {'reference': directory + '/bindings.json',
                                       'field_path': 'template' if note else 'bindings.' + record_id + '.' + field,
                                       'source_reference': birth['reference'], 'source_point': birth['point'],
                                       'descriptor': descriptor.to_dict()},
                       'dependencies': [{'reference': ref, 'sha256': digest} for ref, digest in sorted(proof.items())],
                       'values': {locale: _format(bundles[locale][descriptor.key], descriptor.params) for locale in SUPPORTED_LOCALES}}
                if note:
                    row['context'] = dict(context)
                fields.append(row);dependencies.update(proof)
            except ProjectionError:
                raise
            except (ValueError, TypeError, KeyError, UnicodeError):
                gaps.append({'record_id': record_id, 'field_path': field, 'reason': 'compound_source_birth_mismatch'})
    return fields, gaps, dependencies


def encode_dependency_table(result, *, records):
    """Intern the existing proof sets only after the original final source recheck."""
    unique = {}
    by_id = {record['id']: record for record in records}
    for row in result['fields']:
        record = by_id.get(row['record_id'])
        field = row['field_path']
        note = _note_index(field) is not None
        step = field in ('details.steps.0', 'details.steps.1')
        if note or step:
            context = _note_context(record, field) if record and note else None
            if (record is None or row['raw'] != field_value(record, field)
                    or note and context != row.get('context')):
                raise ProjectionError('invalid_compound_source_context')
            directory = SDK_DIRECTORY if note else UI_DIRECTORY
            required = _mandatory_sources(record, note=note, context=context)
            required.update([directory + '/bindings.json',
                             *(directory + '/locales/' + locale + '.json' for locale in SUPPORTED_LOCALES)])
            if {item['reference'] for item in row['dependencies']} != required:
                raise ProjectionError('incomplete_presentation_dependencies')
        for dependency in row['dependencies']:
            reference, digest = dependency['reference'], dependency['sha256']
            if reference in unique and unique[reference] != digest:
                raise ProjectionError('source_changed')
            unique[reference] = digest
        if (row['source']['reference'] not in {p['reference'] for p in row['dependencies']}
                or row['declaration']['reference'] not in {p['reference'] for p in row['dependencies']}):
            raise ProjectionError('incomplete_presentation_dependencies')
    table = [{'reference': ref, 'sha256': digest} for ref, digest in sorted(unique.items())]
    indices = {row['reference']: index for index, row in enumerate(table)}
    for row in result['fields']:
        proof = row.pop('dependencies')
        row['dependency_refs'] = [indices[item['reference']] for item in proof]
        if len(set(row['dependency_refs'])) != len(row['dependency_refs']):
            raise ProjectionError('duplicate_presentation_dependencies')
    result['compound_format'] = 'dependency-table-v1'
    result['dependencies'] = table
    return result
