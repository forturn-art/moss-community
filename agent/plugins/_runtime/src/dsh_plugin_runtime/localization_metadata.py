"""Optional display declarations only; never inspect defaults or saved values."""
from dsh_plugin_sdk.localization import MessageDescriptor
from copy import deepcopy
import math
import re

SCHEMA_TEXT_FIELDS = ('label', 'hint', 'help', 'placeholder')
EXPLANATION_FIELDS = ('problem', 'input', 'output', 'dependencies', 'model_usage', 'limits', 'source')


def checked_descriptor(value, text, owner):
    descriptor = MessageDescriptor.from_dict(value)
    if type(text) is not str or descriptor.namespace != owner or descriptor.fallback != text:
        raise ValueError('invalid_presentation_descriptor')
    return descriptor.to_dict()


def schema_nodes(schema):
    """Yield field paths, following only properties/items, never arbitrary values."""
    def walk(node, path):
        if not isinstance(node, dict):
            return
        yield path, node
        properties = node.get('properties')
        if isinstance(properties, dict):
            for key, child in properties.items():
                yield from walk(child, (*path, 'properties', key))
        items = node.get('items')
        if isinstance(items, dict):
            yield from walk(items, (*path, 'items'))
        elif isinstance(items, list):
            for index, child in enumerate(items):
                yield from walk(child, (*path, 'items', index))
    if not isinstance(schema, dict):
        return
    if 'properties' in schema or isinstance(schema.get('type'), str):
        yield from walk(schema, ())
    else:
        for key, node in schema.items():
            yield from walk(node, (key,))


def _presentation_schema_nodes(metadata):
    """Two declared schema roots; never borrow across instance/tenant paths."""
    for path, node in schema_nodes(metadata.get('config_schema')):
        yield ('config_schema', *path), node
    hosting = metadata.get('hosting')
    settings = hosting.get('tenant_settings') if isinstance(hosting, dict) else None
    if isinstance(settings, dict):
        for path, node in schema_nodes(settings.get('schema')):
            yield ('hosting', 'tenant_settings', 'schema', *path), node


def validate_presentation_metadata(metadata):
    """Reject newly declared invalid MD; do not validate legacy schema semantics."""
    owner = metadata.get('plugin_type')
    def validate(node, fields):
        for field in fields:
            key = field + '_descriptor'
            if key in node:
                checked_descriptor(node[key], node.get(field), owner)
    validate(metadata, ('label', 'description'))
    for _, node in _presentation_schema_nodes(metadata):
        validate(node, SCHEMA_TEXT_FIELDS)
        if 'enumLabelDescriptors' in node:
            checked_enum_descriptors(node, owner)
    validate_method_descriptors(metadata)
    validate_slot_descriptors(metadata)
    explanation = metadata.get('explanation')
    if isinstance(explanation, dict):
        fields = (*EXPLANATION_FIELDS, 'steps')
        validate(explanation, fields)
        for field in fields:
            key = field + '_descriptors'
            if key not in explanation:
                continue
            texts, descriptors = explanation.get(field), explanation[key]
            if (type(texts) is not list or not all(type(text) is str for text in texts)
                    or type(descriptors) is not list or len(texts) != len(descriptors)):
                raise ValueError('invalid_presentation_descriptor')
            for text, descriptor in zip(texts, descriptors):
                if descriptor is not None:
                    checked_descriptor(descriptor, text, owner)


def enum_keys(node):
    values = node.get('enum')
    if type(values) is not list:
        raise ValueError('invalid_enum_descriptor')
    result, seen = [], set()
    for value in values:
        if type(value) is str: key = value
        elif value is None: key = 'null'
        elif type(value) is bool: key = 'true' if value else 'false'
        elif type(value) in (int, float) and abs(value) <= 2**53-1 and math.isfinite(value) and int(value) == value:
            key = str(int(value))
        else: raise ValueError('invalid_enum_descriptor')
        if key in seen: raise ValueError('invalid_enum_descriptor')
        result.append(key); seen.add(key)
    return result


def same_enum_values(left, right):
    """Bind primitive type/value/order; Python int/float both represent JS number."""
    if enum_keys(left) != enum_keys(right):
        return False
    def js_type(value):
        return 'number' if type(value) in (int, float) else type(value)
    return all(js_type(a) == js_type(b) for a, b in zip(left['enum'], right['enum']))


def checked_enum_descriptors(node, owner):
    keys = set(enum_keys(node))
    labels, descriptors = node.get('enumLabels'), node.get('enumLabelDescriptors')
    if type(labels) is not dict or type(descriptors) is not dict:
        raise ValueError('invalid_enum_descriptor')
    result = {}
    for key, descriptor in descriptors.items():
        if type(key) is not str or key not in keys or key not in labels:
            raise ValueError('invalid_enum_descriptor')
        result[key] = checked_descriptor(descriptor, labels[key], owner)
    return result


def validate_method_descriptors(metadata):
    declared = _declared_method_items(metadata)
    groups = [declared]
    for items in groups:
        for item in items:
            if not isinstance(item, dict): continue
            for field in ('label', 'description'):
                key = field + '_descriptor'
                if key in item:
                    if (not isinstance(item.get('id'), str) or not item['id']
                            or sum(isinstance(peer, dict) and peer.get('id') == item['id'] for peer in items) != 1):
                        raise ValueError('invalid_method_descriptor')
                    checked_descriptor(item[key], item.get(field), metadata.get('plugin_type'))


def _declared_method_items(metadata):
    hosting = metadata.get('hosting')
    methods = hosting.get('methods') if isinstance(hosting, dict) else None
    items = methods.get('items') if isinstance(methods, dict) else None
    return items if isinstance(items, list) else []


def _declared_slots(metadata):
    hosting = metadata.get('hosting')
    slots = hosting.get('workbench_slots') if isinstance(hosting, dict) else None
    return slots if isinstance(slots, (list, tuple)) else ()


def _slot_key(slot):
    if (not isinstance(slot, dict) or slot.get('type') not in ('header', 'required', 'summary', 'optional')
            or not isinstance(slot.get('view'), str)
            or not re.fullmatch(r'[A-Za-z_$][\w$]*', slot['view'])):
        return None
    return slot['type'], slot['view']


def validate_slot_descriptors(metadata):
    slots = _declared_slots(metadata)
    for slot in slots:
        if not isinstance(slot, dict) or 'title_descriptor' not in slot:
            continue
        key = _slot_key(slot)
        if key is None or sum(_slot_key(peer) == key for peer in slots) != 1:
            raise ValueError('invalid_slot_descriptor')
        checked_descriptor(slot['title_descriptor'], slot.get('title'), metadata.get('plugin_type'))


def _method_groups(row, direct=False):
    hosting = row.get('hosting')
    candidates = [row.get('methods'), hosting.get('methods') if isinstance(hosting, dict) else None]
    if direct: candidates.append(row)
    for catalog in candidates:
        if isinstance(catalog, dict) and isinstance(catalog.get('items'), list):
            yield catalog['items']


def strip_presentation(row, *, method_catalog=False):
    """Strip only the newly supported display slots, keeping business data intact."""
    out = deepcopy(row)
    for field in ('label', 'description', 'name'):
        out.pop(field + '_descriptor', None)
    out.pop('presentation_generation', None)
    for _, node in _presentation_schema_nodes(out):
        for field in SCHEMA_TEXT_FIELDS:
            node.pop(field + '_descriptor', None)
        node.pop('enumLabelDescriptors', None)
    for items in _method_groups(out, method_catalog):
        for item in items:
            if isinstance(item, dict):
                item.pop('label_descriptor', None)
                item.pop('description_descriptor', None)
    for slot in _declared_slots(out):
        if isinstance(slot, dict):
            slot.pop('title_descriptor', None)
            slot.pop('presentation_generation', None)
    explanation = out.get('explanation')
    if isinstance(explanation, dict):
        for field in (*EXPLANATION_FIELDS, 'steps'):
            explanation.pop(field + '_descriptor', None)
            explanation.pop(field + '_descriptors', None)
    return out


def project_fixed_presentation(row, fixed, owner, *, excluded=('name',), method_catalog=False):
    """Pure whitelist only; caller owns account checks and fixed source lifetime."""
    out = strip_presentation(row, method_catalog=method_catalog)
    if not isinstance(fixed, dict) or fixed.get('plugin_type') != owner:
        return out
    projected = deepcopy(out)
    def attach(target, original, fields):
        for field in fields:
            try:
                if field in target and target[field] == original.get(field):
                    target[field + '_descriptor'] = checked_descriptor(
                        original.get(field + '_descriptor'), target[field], owner)
            except (ValueError, TypeError):
                pass
    attach(projected, fixed, [f for f in ('label', 'description') if f not in excluded])
    # name is an alias only where the caller proved factory provenance.
    if 'name' not in excluded and projected.get('name') == fixed.get('label'):
        alias = {'label': projected['name']}
        attach(alias, fixed, ('label',))
        if 'label_descriptor' in alias:
            projected['name_descriptor'] = alias['label_descriptor']
    fixed_nodes = dict(_presentation_schema_nodes(fixed))
    for path, node in _presentation_schema_nodes(projected):
        original = fixed_nodes.get(path)
        if original is not None:
            attach(node, original, SCHEMA_TEXT_FIELDS)
            try:
                if same_enum_values(node, original):
                    normalized = checked_enum_descriptors(original, owner)
                    labels = node.get('enumLabels')
                    if isinstance(labels, dict):
                        accepted = {key: descriptor for key, descriptor in normalized.items()
                            if key in labels and type(labels[key]) is str and labels[key] == descriptor['fallback']}
                        if accepted: node['enumLabelDescriptors'] = accepted
            except (ValueError, TypeError, OverflowError):
                pass
    target, original = projected.get('explanation'), fixed.get('explanation')
    if isinstance(target, dict) and isinstance(original, dict):
        fields = (*EXPLANATION_FIELDS, 'steps')
        attach(target, original, fields)
        for field in fields:
            texts, descriptors = target.get(field), original.get(field + '_descriptors')
            if (type(texts) is not list or not all(type(text) is str for text in texts)
                    or texts != original.get(field) or type(descriptors) is not list
                    or len(texts) != len(descriptors)):
                continue
            normalized = []
            for text, descriptor in zip(texts, descriptors):
                try: normalized.append(checked_descriptor(descriptor, text, owner))
                except (ValueError, TypeError): normalized.append(None)
            if any(item is not None for item in normalized):
                target[field + '_descriptors'] = normalized

    fixed_items = _declared_method_items(fixed)
    def unique(items):
        result = {}
        for item in items:
            if isinstance(item, dict) and isinstance(item.get('id'), str):
                result.setdefault(item['id'], []).append(item)
        return {key: values[0] for key, values in result.items() if len(values) == 1}
    originals = unique(fixed_items)
    for items in _method_groups(projected, method_catalog):
        for method_id, item in unique(items).items():
            original = originals.get(method_id)
            if original is not None:
                attach(item, original, ('label', 'description'))
    return projected


_OWNER = re.compile(r'[a-z][a-z0-9_-]{0,63}\Z')
_GENERATION = re.compile(r'[a-f0-9]{64}\Z')


def project_presentation(row, host, owner, *, excluded=('name',), method_catalog=False):
    """No schema/default/value replacement and no owner or override inference."""
    out = strip_presentation(row, method_catalog=method_catalog)
    if (not isinstance(owner, str) or not _OWNER.fullmatch(owner)
            or not callable(getattr(host, 'localization_source', None))):
        return out
    try:
        manifest, source = host.localization_source(owner)
        source.validate()
        if (manifest.plugin_id != owner or manifest.metadata.get('plugin_type') != owner
                or not isinstance(source.generation, str) or not _GENERATION.fullmatch(source.generation)
                or not callable(source.finalize)):
            return out
        projected = project_fixed_presentation(out, manifest.metadata, owner,
            excluded=excluded, method_catalog=method_catalog)
        source.finalize()
        projected['presentation_generation'] = source.generation
        return projected
    except Exception:
        # Metadata proof failure never changes the original DTO or its permissions.
        return out


def project_workbench_slots(rows, host, owner):
    """Proof once per admitted provider; preserve original rows and ordering."""
    out = deepcopy(rows)
    for row in out:
        row.pop('title_descriptor', None)
        row.pop('presentation_generation', None)
    if (not isinstance(owner, str) or not _OWNER.fullmatch(owner)
            or not callable(getattr(host, 'localization_source', None))):
        return out
    try:
        manifest, source = host.localization_source(owner)
        source.validate()
        if (manifest.plugin_id != owner or manifest.metadata.get('plugin_type') != owner
                or not isinstance(source.generation, str) or not _GENERATION.fullmatch(source.generation)
                or not callable(source.finalize)):
            return out
        def unique(slots):
            groups = {}
            for slot in slots:
                key = _slot_key(slot)
                if key is not None:
                    groups.setdefault(key, []).append(slot)
            return {key: items[0] for key, items in groups.items() if len(items) == 1}
        fixed = unique(_declared_slots(manifest.metadata))
        projected = deepcopy(out)
        for key, row in unique(projected).items():
            original = fixed.get(key)
            if original is None or row.get('plugin_id') != owner or row.get('title') != original.get('title'):
                continue
            try:
                descriptor = checked_descriptor(original.get('title_descriptor'), row.get('title'), owner)
            except (ValueError, TypeError):
                continue
            row['title_descriptor'] = descriptor
            row['presentation_generation'] = source.generation
        source.finalize()
        return projected
    except Exception:
        return out
