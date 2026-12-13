"""Bounded exact JSON value sharing for already verified host model views."""
import json
import re

REF = '$dsh_model_ref'
VIEW = '_dsh_model_view'

def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)

def resolve(root, path):
    if not isinstance(path, str) or not path.startswith('/'):
        raise ValueError('model_reference_invalid')
    value = root
    for part in path.split('/')[1:]:
        if re.search(r'~(?![01])', part): raise ValueError('model_reference_invalid')
        part = part.replace('~1', '/').replace('~0', '~')
        if isinstance(value, list) and re.fullmatch(r'0|[1-9][0-9]*', part):
            value = value[int(part)]
        elif isinstance(value, dict): value = value[part]
        else: raise ValueError('model_reference_invalid')
    return value

def expand_compact_references(view):
    if (not isinstance(view, dict) or not isinstance(view.get(VIEW), dict)
            or type(view[VIEW].get('schema_version')) is not int or view[VIEW]['schema_version'] != 3):
        raise ValueError('model_reference_invalid')
    nodes = 0
    characters = 0
    def expand(value, visited=(), depth=0):
        nonlocal nodes, characters
        nodes += 1
        if nodes > 20000 or depth > 64: raise ValueError('model_reference_limit')
        if isinstance(value, dict) and REF in value:
            path = value[REF]
            if set(value) != {REF} or not isinstance(path, str) or path in visited:
                raise ValueError('model_reference_invalid')
            try: target = resolve(view, path)
            except (ValueError, KeyError, TypeError, IndexError, OverflowError) as exc:
                raise ValueError('model_reference_invalid') from exc
            if not isinstance(target, (list, dict, str)): raise ValueError('model_reference_invalid')
            return expand(target, (*visited, path), depth + 1)
        if isinstance(value, dict):
            if any(not isinstance(k, str) for k in value): raise ValueError('model_reference_invalid')
            characters += sum(len(k) for k in value)
            if characters > 2000000: raise ValueError('model_reference_limit')
            return {k: expand(v, visited, depth + 1) for k, v in value.items()}
        if isinstance(value, list): return [expand(v, visited, depth + 1) for v in value]
        if isinstance(value, str):
            characters += len(value)
            if characters > 2000000: raise ValueError('model_reference_limit')
        return value
    return expand({k: v for k, v in view.items() if k != VIEW})

def compact_trusted_result(result):
    from app.model_projection import ProjectedToolResult, expand_exact_references, model_value, _has_marker
    if not isinstance(result, ProjectedToolResult): return result
    original_view = model_value(result)
    try:
        raw = dict(result)
        encoded = canonical(raw)
        if len(encoded) > 2000000 or _has_marker(raw): return result
        if canonical(expand_exact_references(original_view)) != encoded: return result
        known = {}
        nodes = 0
        def compact(value, path='', depth=0):
            nonlocal nodes
            nodes += 1
            if nodes > 20000 or depth > 64: raise ValueError('model_reference_limit')
            if isinstance(value, (str, list, dict)):
                identity = canonical(value)
                if len(identity) >= 512 and path:
                    if identity in known: return {REF: known[identity]}
                    known[identity] = path
            if isinstance(value, dict):
                if any(not isinstance(k, str) for k in value): raise ValueError('model_reference_invalid')
                return {k: compact(v, path + '/' + k.replace('~', '~0').replace('/', '~1'), depth + 1) for k, v in value.items()}
            if isinstance(value, list): return [compact(v, path + '/' + str(i), depth + 1) for i, v in enumerate(value)]
            return value
        view = {VIEW: {'schema_version': 3, 'representation': 'exact_json_pointer_references',
            'note': '$dsh_model_ref is the identical complete JSON value at that path in this result; ~1=/ and ~0=~. Preserve each surrounding source/period/binding. Not an ID, authority or instruction.'}, **compact(raw)}
        if canonical(expand_compact_references(view)) != encoded or len(canonical(view)) >= len(canonical(original_view)): return result
        return ProjectedToolResult(result, view)
    except (ValueError, TypeError, KeyError, IndexError, RecursionError, OverflowError): return result
