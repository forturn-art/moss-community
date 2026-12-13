"""Public bounded configuration validation. Pure, with no host or storage imports."""
from __future__ import annotations

from copy import deepcopy
import json
import math
import re


_JSON_SCHEMA_KEYS = frozenset({
    'type', 'properties', 'required', 'additionalProperties', 'items', 'enum', 'const',
    'minimum', 'maximum', 'minLength', 'maxLength', 'minItems', 'maxItems',
    'minProperties', 'maxProperties',
})
_JSON_TYPES = frozenset({'object', 'array', 'string', 'integer', 'number', 'boolean', 'null'})
_MAX_JSON_SCHEMA_DEPTH = 24
_MAX_JSON_SCHEMA_NODES = 1000


class ConfigValidationError(ValueError):
    """Only safe error codes; never include submitted configuration values."""


_ALIASES = {'bool': 'boolean', 'int': 'integer', 'float': 'number'}
_SCALARS = {'boolean', 'number', 'integer', 'string', 'textarea'}


def is_nonsecret_configuration_field(key, spec, *, depth=0):
    """Fail closed for opaque structures, secret descendants and excessive nesting."""
    if (depth > 8 or not isinstance(key, str)
            or re.fullmatch(r'[a-zA-Z_][a-zA-Z0-9_]{0,63}', key) is None
            or not isinstance(spec, dict) or spec.get('writeOnly') is True or spec.get('sensitive') is True
            or re.search(r'secret|password|token|appkey|api_?key|access_?key|private_?key', key, re.I)):
        return False
    kind = _ALIASES.get(spec.get('type'), spec.get('type'))
    if kind in _SCALARS:
        return True
    if kind == 'object':
        properties = spec.get('properties')
        required = spec.get('required', [])
        return (isinstance(properties, dict) and len(properties) <= 32
                and spec.get('additionalProperties', False) is False
                and isinstance(required, list) and all(isinstance(k, str) and k in properties for k in required)
                and len(required) == len(set(required))
                and all(is_nonsecret_configuration_field(k, value, depth=depth + 1)
                        for k, value in properties.items()))
    if kind == 'array':
        maximum = spec.get('maxItems')
        return (type(maximum) is int and 0 <= maximum <= 128
                and is_nonsecret_configuration_field('item', spec.get('items'), depth=depth + 1))
    return False


def _value(spec, value, key, depth, remaining):
    remaining[0] -= 1
    if depth > 8 or remaining[0] < 0:
        raise ConfigValidationError('config_structure_too_large')
    if not isinstance(spec, dict):
        raise ConfigValidationError('invalid_config_schema')
    kind = _ALIASES.get(spec.get('type'), spec.get('type'))
    if kind == 'object':
        if not is_nonsecret_configuration_field('field', spec):
            raise ConfigValidationError('invalid_config_schema')
        properties = spec['properties']
        if not isinstance(value, dict):
            raise ConfigValidationError('invalid_config_type:' + key)
        if value.keys() - properties.keys():
            raise ConfigValidationError('unknown_config_field')
        if set(spec.get('required', [])) - value.keys():
            raise ConfigValidationError('required_config_field_missing')
        for child, item in value.items():
            _value(properties[child], item, key + '.' + child, depth + 1, remaining)
    elif kind == 'array':
        if not is_nonsecret_configuration_field('field', spec):
            raise ConfigValidationError('invalid_config_schema')
        if not isinstance(value, list):
            raise ConfigValidationError('invalid_config_type:' + key)
        if len(value) > spec['maxItems'] or len(value) < spec.get('minItems', 0):
            raise ConfigValidationError('invalid_config_array_length')
        for item in value:
            _value(spec['items'], item, key + '.item', depth + 1, remaining)
    else:
        valid = False
        if kind == 'boolean':
            valid = type(value) is bool
        elif kind in ('number', 'integer'):
            valid = type(value) is int or kind == 'number' and type(value) is float and math.isfinite(value)
        elif kind in ('string', 'textarea'):
            valid = isinstance(value, str)
        else:
            raise ConfigValidationError('unsupported_config_field_type')
        if not valid:
            raise ConfigValidationError('invalid_config_type:' + key)
        if kind in ('number', 'integer'):
            if 'minimum' in spec and value < spec['minimum']:
                raise ConfigValidationError('config_below_minimum:' + key)
            if 'maximum' in spec and value > spec['maximum']:
                raise ConfigValidationError('config_above_maximum:' + key)
        if kind in ('string', 'textarea'):
            maximum = spec.get('maxLength', 12000 if depth else None)
            if maximum is not None and len(value) > maximum:
                raise ConfigValidationError('config_too_long')
            if len(value) < spec.get('minLength', 0):
                raise ConfigValidationError('config_too_short')
    if 'enum' in spec and value not in spec['enum']:
        raise ConfigValidationError('invalid_config_choice:' + key)


def validate_configuration(schema: dict, values: dict) -> dict:
    """Validate explicit overrides. Objects are closed; arrays require bounded items.

    No coercion or default insertion. Old scalar declarations remain compatible;
    aliases used by the platform are accepted. The returned JSON tree is detached.
    """
    if not isinstance(schema, dict) or not isinstance(values, dict):
        raise ConfigValidationError('invalid_config_object')
    # Validate JSON content declarations before looking at submitted values. A
    # caller that omits a field must not make an invalid/unsupported declaration
    # silently fall back to scalar validation later.
    for key, spec in schema.items():
        if not isinstance(key, str) or not isinstance(spec, dict):
            raise ConfigValidationError('invalid_config_schema')
        if 'contentSchema' in spec and spec.get('format') != 'json':
            raise ConfigValidationError('unsupported_config_format')
        if spec.get('format') is not None:
            if spec.get('type') not in ('string', 'textarea') or spec.get('format') != 'json':
                raise ConfigValidationError('unsupported_config_format')
            _validate_json_schema(spec.get('contentSchema'))
            max_length = spec.get('maxLength', 65536)
            if type(max_length) is not int or max_length < 0:
                raise ConfigValidationError('invalid_config_schema')
    if values.keys() - schema.keys():
        raise ConfigValidationError('unknown_config_field')
    remaining = [1024]
    for key, value in values.items():
        if not isinstance(key, str):
            raise ConfigValidationError('invalid_config_schema')
        _value(schema[key], value, key, 0, remaining)
        if schema[key].get('format') is not None:
            _validate_json_value(value, schema[key].get('contentSchema'), schema[key].get('maxLength', 65536))
    if any(_ALIASES.get(schema[k].get('type'), schema[k].get('type')) in ('object', 'array') for k in values):
        if len(json.dumps(values, ensure_ascii=False, allow_nan=False).encode('utf-8')) > 65536:
            raise ConfigValidationError('config_structure_too_large')
    return deepcopy(values)

def _validate_json_schema(schema):
    """Accept a bounded structural JSON Schema subset without resolving references."""
    count = [0]

    def visit(node, depth):
        count[0] += 1
        if (depth > _MAX_JSON_SCHEMA_DEPTH or count[0] > _MAX_JSON_SCHEMA_NODES
                or not isinstance(node, dict) or not node
                or node.keys() - _JSON_SCHEMA_KEYS):
            raise ConfigValidationError('invalid_json_content_schema')
        kind = node.get('type')
        if kind is not None and (not isinstance(kind, str) or kind not in _JSON_TYPES):
            raise ConfigValidationError('invalid_json_content_schema')
        object_keys = {'properties', 'required', 'additionalProperties', 'minProperties', 'maxProperties'}
        array_keys = {'items', 'minItems', 'maxItems'}
        string_keys = {'minLength', 'maxLength'}
        number_keys = {'minimum', 'maximum'}
        if ((object_keys.intersection(node) and kind not in (None, 'object'))
                or (array_keys.intersection(node) and kind not in (None, 'array'))
                or (string_keys.intersection(node) and kind not in (None, 'string'))
                or (number_keys.intersection(node) and kind not in (None, 'number', 'integer'))):
            raise ConfigValidationError('invalid_json_content_schema')
        for key in ('minimum', 'maximum'):
            if key in node and (type(node[key]) not in (int, float) or not _finite_json_number(node[key])):
                raise ConfigValidationError('invalid_json_content_schema')
        for key in ('minLength', 'maxLength', 'minItems', 'maxItems', 'minProperties', 'maxProperties'):
            if key in node and (type(node[key]) is not int or node[key] < 0):
                raise ConfigValidationError('invalid_json_content_schema')
        for low, high in (('minimum', 'maximum'), ('minLength', 'maxLength'),
                          ('minItems', 'maxItems'), ('minProperties', 'maxProperties')):
            if low in node and high in node and node[low] > node[high]:
                raise ConfigValidationError('invalid_json_content_schema')
        if 'required' in node:
            required = node['required']
            if (not isinstance(required, list) or any(not isinstance(item, str) or len(item) > 128 for item in required)
                    or len(required) != len(set(required))):
                raise ConfigValidationError('invalid_json_content_schema')
        if 'properties' in node:
            properties = node['properties']
            if (kind not in (None, 'object') or not isinstance(properties, dict)
                    or len(properties) > 256 or any(not isinstance(key, str) or len(key) > 128 for key in properties)):
                raise ConfigValidationError('invalid_json_content_schema')
            for child in properties.values():
                visit(child, depth + 1)
        if 'items' in node:
            if kind not in (None, 'array'):
                raise ConfigValidationError('invalid_json_content_schema')
            visit(node['items'], depth + 1)
        if 'additionalProperties' in node and isinstance(node['additionalProperties'], dict):
            if kind not in (None, 'object'):
                raise ConfigValidationError('invalid_json_content_schema')
            visit(node['additionalProperties'], depth + 1)
        elif 'additionalProperties' in node and type(node['additionalProperties']) is not bool:
            raise ConfigValidationError('invalid_json_content_schema')
        if 'enum' in node:
            values = node['enum']
            if not isinstance(values, list) or not values or len(values) > 256:
                raise ConfigValidationError('invalid_json_content_schema')
            _check_schema_literal(values)
        if 'const' in node:
            _check_schema_literal(node['const'])

    visit(schema, 0)


def _check_schema_literal(value):
    """Bound enum/const values as data, rather than treating them as schema nodes."""
    budget = [0]

    def visit(item, depth):
        budget[0] += 1
        if depth > _MAX_JSON_SCHEMA_DEPTH or budget[0] > _MAX_JSON_SCHEMA_NODES:
            raise ConfigValidationError('invalid_json_content_schema')
        if item is None or type(item) in (str, bool, int):
            return
        if type(item) is float:
            if not _finite_json_number(item):
                raise ConfigValidationError('invalid_json_content_schema')
            return
        if isinstance(item, list):
            for child in item:
                visit(child, depth + 1)
            return
        if isinstance(item, dict) and all(isinstance(key, str) for key in item):
            for child in item.values():
                visit(child, depth + 1)
            return
        raise ConfigValidationError('invalid_json_content_schema')

    visit(value, 0)
    try:
        encoded = json.dumps(value, ensure_ascii=False, allow_nan=False).encode('utf-8')
    except (TypeError, ValueError, RecursionError):
        raise ConfigValidationError('invalid_json_content_schema') from None
    if len(encoded) > 65536:
        raise ConfigValidationError('invalid_json_content_schema')


def _json_kind_matches(value, kind):
    if kind == 'object':
        return isinstance(value, dict)
    if kind == 'array':
        return isinstance(value, list)
    if kind == 'string':
        return isinstance(value, str)
    if kind == 'integer':
        return type(value) is int
    if kind == 'number':
        return type(value) in (int, float) and _finite_json_number(value)
    if kind == 'boolean':
        return type(value) is bool
    return kind == 'null' and value is None


def _finite_json_number(value):
    """JSON integers are arbitrary precision; only floating values can be non-finite."""
    return type(value) is int or type(value) is float and math.isfinite(value)


def _json_equal(left, right):
    """JSON equality that does not conflate booleans with integers in Python."""
    if type(left) is bool or type(right) is bool:
        return type(left) is bool and type(right) is bool and left is right
    if type(left) in (int, float) and type(right) in (int, float):
        return left == right
    if type(left) is not type(right):
        return False
    if isinstance(left, list):
        return len(left) == len(right) and all(_json_equal(a, b) for a, b in zip(left, right))
    if isinstance(left, dict):
        return (left.keys() == right.keys()
                and all(_json_equal(left[key], right[key]) for key in left))
    return left == right


def _validate_json_instance(value, schema, depth=0, budget=None):
    if budget is None:
        budget = [0]
    budget[0] += 1
    if budget[0] > 10000:
        raise ConfigValidationError('json_content_too_complex')
    if depth > _MAX_JSON_SCHEMA_DEPTH:
        raise ConfigValidationError('json_content_too_deep')
    kind = schema.get('type')
    if kind is not None and not _json_kind_matches(value, kind):
        raise ConfigValidationError('json_content_type_mismatch')
    if 'enum' in schema and not any(_json_equal(value, choice) for choice in schema['enum']):
        raise ConfigValidationError('json_content_choice_invalid')
    if 'const' in schema and not _json_equal(value, schema['const']):
        raise ConfigValidationError('json_content_constant_mismatch')
    if isinstance(value, dict):
        if 'minProperties' in schema and len(value) < schema['minProperties']:
            raise ConfigValidationError('json_content_too_few_properties')
        if 'maxProperties' in schema and len(value) > schema['maxProperties']:
            raise ConfigValidationError('json_content_too_many_properties')
        if any(key not in value for key in schema.get('required', [])):
            raise ConfigValidationError('json_content_required_property_missing')
        properties = schema.get('properties', {})
        extra = schema.get('additionalProperties', True)
        for key, child_value in value.items():
            if key in properties:
                _validate_json_instance(child_value, properties[key], depth + 1, budget)
            elif extra is False:
                raise ConfigValidationError('json_content_unknown_property')
            elif isinstance(extra, dict):
                _validate_json_instance(child_value, extra, depth + 1, budget)
    elif isinstance(value, list):
        if 'minItems' in schema and len(value) < schema['minItems']:
            raise ConfigValidationError('json_content_too_few_items')
        if 'maxItems' in schema and len(value) > schema['maxItems']:
            raise ConfigValidationError('json_content_too_many_items')
        if 'items' in schema:
            for item in value:
                _validate_json_instance(item, schema['items'], depth + 1, budget)
    elif isinstance(value, str):
        if 'minLength' in schema and len(value) < schema['minLength']:
            raise ConfigValidationError('json_content_string_too_short')
        if 'maxLength' in schema and len(value) > schema['maxLength']:
            raise ConfigValidationError('json_content_string_too_long')
    elif type(value) in (int, float):
        if not _finite_json_number(value):
            raise ConfigValidationError('json_content_number_invalid')
        if 'minimum' in schema and value < schema['minimum']:
            raise ConfigValidationError('json_content_number_below_minimum')
        if 'maximum' in schema and value > schema['maximum']:
            raise ConfigValidationError('json_content_number_above_maximum')


def _validate_json_value(value, content_schema, max_length):
    if not isinstance(value, str) or type(max_length) is not int or max_length < 0:
        raise ConfigValidationError('invalid_json_configuration')
    try:
        encoded = value.encode('utf-8')
    except UnicodeEncodeError:
        raise ConfigValidationError('invalid_json_configuration') from None
    if len(encoded) > max_length:
        raise ConfigValidationError('json_configuration_too_large')

    def object_from_pairs(pairs):
        result = {}
        for key, item in pairs:
            if key in result:
                raise ValueError('duplicate_json_key')
            result[key] = item
        return result

    def reject_constant(_constant):
        raise ValueError('invalid_json_number')

    try:
        parsed = json.loads(value, object_pairs_hook=object_from_pairs, parse_constant=reject_constant)
    except (json.JSONDecodeError, ValueError, RecursionError):
        raise ConfigValidationError('invalid_json_configuration') from None
    _check_json_instance_budget(parsed)
    _validate_json_instance(parsed, content_schema)


def _check_json_instance_budget(value):
    budget = [0]

    def visit(item, depth):
        budget[0] += 1
        if budget[0] > 10000:
            raise ConfigValidationError('json_content_too_complex')
        if depth > _MAX_JSON_SCHEMA_DEPTH:
            raise ConfigValidationError('json_content_too_deep')
        if type(item) is float and not math.isfinite(item):
            raise ConfigValidationError('json_content_number_invalid')
        if isinstance(item, dict):
            for child in item.values():
                visit(child, depth + 1)
        elif isinstance(item, list):
            for child in item:
                visit(child, depth + 1)

    visit(value, 0)
