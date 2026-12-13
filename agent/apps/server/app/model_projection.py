"""Trusted host-only model views; raw provider receipts remain unchanged."""
from copy import deepcopy
import re


class PublicToolResult(dict):
    """Host-only provenance. A worker JSON field never establishes this type."""


class ProjectedToolResult(PublicToolResult):
    def __init__(self, raw, view):
        super().__init__(raw)
        self.model_result = view
        if isinstance(raw, PublicToolResult) and hasattr(raw, '_display_owner'):
            self._display_owner = raw._display_owner


def mark_public_result(result, owner):
    """Called only on the original envelope at the trusted public call boundary."""
    from dsh_plugin_sdk import MessageDescriptor
    if not isinstance(result, dict) or 'message_descriptor' not in result:
        return result
    try:
        descriptor = MessageDescriptor.from_dict(result['message_descriptor'])
        if descriptor.namespace != owner:
            return result
    except (ValueError, TypeError):
        return result
    marked = (ProjectedToolResult(result, result.model_result) if isinstance(result, ProjectedToolResult)
              else PublicToolResult(result))
    marked._display_owner = owner
    return marked


def presentation_model_value(result, view):
    """Omit owned display data at the model exit, after the caller's lossless checks.

    Raw evidence and nested business dictionaries stay intact. Rebuild exact
    references against the pruned value so none can point into the removed field.
    """
    from dsh_plugin_sdk import MessageDescriptor
    if not isinstance(result, PublicToolResult) or not hasattr(result, '_display_owner'):
        return view
    try:
        if MessageDescriptor.from_dict(result.get('message_descriptor')).namespace != result._display_owner:
            return view
    except (ValueError, TypeError):
        return view
    if not isinstance(view, dict) or 'message_descriptor' not in view:
        return view
    exact = isinstance(view.get(_VIEW), dict) and view[_VIEW].get('schema_version') in (2, 3)
    if exact:
        try:
            expanded = expand_exact_references(view)
            if _json_value(expanded) != _json_value(dict(result)):
                expanded = dict(result)
        except (ValueError, TypeError, KeyError, IndexError, RecursionError):
            expanded = dict(result)
    else:
        expanded = view
    pruned = {key: value for key, value in expanded.items() if key != 'message_descriptor'}
    if exact:
        seed = {_VIEW: {'schema_version': 2, 'representation': 'exact_json_pointer_references'}, **pruned}
        return model_value(compact_trusted_result(ProjectedToolResult(pruned, seed)))
    return pruned


def valid_projection(item):
    value = item.get('model_projection')
    if value is None:
        return True
    if not isinstance(value, dict) or set(value) != {'schema_version', 'canonical_state', 'omit_shadow_fields', 'requires_continuation'}:
        return False
    fields = value['omit_shadow_fields']
    canonical = value['canonical_state']
    continuation = item.get('continuation')
    return (type(value['schema_version']) is int and value['schema_version'] == 1
            and value['requires_continuation'] is True
            and isinstance(continuation, dict) and isinstance(continuation.get('fields'), dict)
            and isinstance(canonical, str) and re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]{0,100}', canonical)
            and canonical in continuation['fields'].values()
            and isinstance(fields, list) and 1 <= len(fields) <= 4
            and isinstance(continuation.get('summary'), str)
            and all(isinstance(key,str) and key in (set(continuation['fields']) | {continuation['summary']}) - {'source_ref','source_sha256'} for key in fields)
            and all(isinstance(key, str) and re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]{0,100}', key)
                    and key != canonical for key in fields))


def project_captured(raw, item, continuation_ref):
    """Only apply a declared view after the host verified and stored the snapshot."""
    declaration = item.get('model_projection')
    if not declaration or not continuation_ref:
        return raw
    body = raw.get('result')
    if not valid_projection(item) or not isinstance(body, dict) or declaration['canonical_state'] not in body:
        raise ValueError('model_projection_contract_invalid')
    view = deepcopy(dict(raw))
    for key in declaration['omit_shadow_fields']:
        view['result'].pop(key, None)
    view['result']['continuation_ref'] = continuation_ref
    return ProjectedToolResult(raw, view)


def model_value(result):
    return result.model_result if isinstance(result, ProjectedToolResult) else result


def with_metadata(result, /, **metadata):
    raw = {**result, **metadata}
    if isinstance(result, ProjectedToolResult):
        output = ProjectedToolResult(result, {**result.model_result, **metadata})
        output.update(metadata)
        return output
    if isinstance(result, PublicToolResult) and hasattr(result, '_display_owner'):
        output = PublicToolResult(raw)
        output._display_owner = result._display_owner
        return output
    return raw


_REF = '$dsh_model_ref'
_VIEW = '_dsh_model_view'


def _json_value(value):
    import json
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)


def _at(value, path):
    for part in path.split('/')[1:]:
        if isinstance(value, list) and part.isdigit():
            value = value[int(part)]
        elif isinstance(value, dict):
            value = value[part]
        else:
            raise ValueError('model_reference_invalid')
    return value


def _has_marker(value):
    if isinstance(value, dict):
        return _REF in value or _VIEW in value or any(_has_marker(v) for v in value.values())
    return isinstance(value, list) and any(_has_marker(v) for v in value)


def expand_exact_references(view):
    """Audit verifier: references are local values, never retrieval or authority."""
    if isinstance(view, dict) and isinstance(view.get(_VIEW), dict) and view[_VIEW].get('schema_version') == 3:
        from .exact_model_values import expand_compact_references
        return expand_compact_references(view)
    if not isinstance(view, dict) or not isinstance(view.get(_VIEW), dict) or view[_VIEW].get('schema_version') != 2:
        raise ValueError('model_reference_invalid')
    def expand(value, visited=()):
        if isinstance(value, dict):
            if _REF in value:
                path = value[_REF]
                if set(value) != {_REF} or not isinstance(path, str) or not path.startswith('/') or path in visited:
                    raise ValueError('model_reference_invalid')
                try:
                    target = _at(view, path)
                except (KeyError, IndexError, ValueError, TypeError) as exc:
                    raise ValueError('model_reference_invalid') from exc
                if not isinstance(target, list):
                    raise ValueError('model_reference_invalid')
                return expand(target, (*visited, path))
            return {k:expand(v, visited) for k,v in value.items()}
        if isinstance(value, list):
            return [expand(v, visited) for v in value]
        return value
    return expand({k:v for k,v in view.items() if k != _VIEW})


def project_exact_references(raw, declaration):
    """Only exact large arrays at provider-declared paths may share a value."""
    if (not isinstance(raw, dict) or raw.get('ok') is not True or not isinstance(declaration, dict)
            or set(declaration) != {'schema_version','strategy','paths','min_characters'}
            or type(declaration['schema_version']) is not int or declaration['schema_version'] != 2
            or declaration['strategy'] != 'exact_value_references'
            or type(declaration['min_characters']) is not int or not 512 <= declaration['min_characters'] <= 10000
            or not isinstance(declaration['paths'], list) or not 1 <= len(declaration['paths']) <= 12):
        return raw
    patterns=declaration['paths']
    if any(not isinstance(p,str) or not re.fullmatch(r'(?:/(?:[A-Za-z_][A-Za-z0-9_]*|\*)){1,8}',p) for p in patterns):
        return raw
    try:
        if _has_marker(raw):return raw
        matches={}
        def find(value, parts, path=''):
            if not parts:
                if isinstance(value,list):matches[path]=value
                return
            part,*tail=parts
            if part == '*' and isinstance(value,list):
                for i,v in enumerate(value):find(v,tail,path+'/'+str(i))
            elif isinstance(value,dict) and part in value:
                find(value[part],tail,path+'/'+part)
        for pattern in patterns:find(raw,pattern.split('/')[1:])
        if len(matches)>512:return raw
        paths=list(matches)
        if any(a != b and b.startswith(a+'/') for a in paths for b in paths):return raw
        view=deepcopy(dict(raw));known={};changed=False
        for path,value in matches.items():
            encoded=_json_value(value)
            if len(encoded)<declaration['min_characters']:continue
            target=known.setdefault(encoded,path)
            if target == path:continue
            parent,key=path.rsplit('/',1)
            container=_at(view,parent)
            container[int(key) if isinstance(container,list) else key]={_REF:target}
            changed=True
        view={_VIEW:{'schema_version':2,'representation':'exact_json_pointer_references',
                     'note':'$dsh_model_ref is the identical complete array at that path in this result. Preserve each surrounding source/period/binding. Not an ID or authorization.'}, **view}
        if not changed:
            # A validated declaration is independent of finding duplicate arrays.
            # Seed the existing strict compactor with a host-created identity view;
            # provider JSON and lossy shadow views never acquire this provenance.
            seed = ProjectedToolResult(raw, view)
            compacted = compact_trusted_result(seed)
            if compacted is seed or len(_json_value(model_value(compacted))) >= len(_json_value(raw)):
                return raw
            return compacted
        if _json_value(expand_exact_references(view)) != _json_value(dict(raw)) or len(_json_value(view))>=len(_json_value(dict(raw))):
            return raw
        return ProjectedToolResult(raw,view)
    except (ValueError, TypeError, KeyError, IndexError, RecursionError, OverflowError):
        return raw


def project_native_result(plugin_id, method, payload, result):
    """Consume an optional provider declaration after the actual authorized call."""
    from .hosting import get_host
    try:
        manifest=get_host().manifests.get(plugin_id)
        declaration=(getattr(manifest,'metadata',{}) or {}).get('hosting',{}).get('model_projections',{}).get(method)
        if not isinstance(declaration,dict):return result
        when=declaration.get('when')
        if not isinstance(when,dict) or not 1 <= len(when) <= 8 or any(
                key not in payload or _json_value(payload[key]) != _json_value(value) for key,value in when.items()):
            return result
        projected = project_exact_references(result,{k:v for k,v in declaration.items() if k!='when'})
        return compact_trusted_result(projected)
    except (RuntimeError, AttributeError, ValueError, TypeError, KeyError):
        return result


def result_field_paths(value):
    """Bounded real field navigation, including nested evidence bodies."""
    if not isinstance(value, dict):return []
    from collections import deque
    paths = {}
    visited = 0

    def escaped(key):return str(key).replace('~', '~0').replace('/', '~1')

    pending = deque()
    candidates = {}

    def enqueue(body, path, depth):
        prior = candidates.get(path)
        if prior is not None:
            # A later row can contain the first nonempty value at this path.
            if not prior[0] and body:
                candidates[path] = (body, depth)
            return
        if len(candidates) < 2048:
            candidates[path] = (body, depth)
            pending.append(path)

    for key, body in value.items():
        enqueue(body, '/' + escaped(key), 1)
    while pending and visited < 2048 and len(paths) < 256:
        path = pending.popleft()
        body, depth = candidates[path]
        visited += 1
        if depth > 7 or len(path) > 300 or body is None or isinstance(body, str) and not body.strip():
            continue
        # Record sibling fields before descending into large evidence arrays.
        # Empty collections, false and zero remain valid reading destinations.
        paths.setdefault(path, None)
        if depth >= 7:
            continue
        if isinstance(body, dict):
            for key, child in body.items():
                # Metadata mappings stay at their parent unless a nested
                # container or real text field offers another useful path.
                if isinstance(child, (dict, list)) or key in ('body', 'text', 'content'):
                    enqueue(child, path + '/' + escaped(key), depth + 1)
        elif isinstance(body, list):
            for row in body:
                visited += 1
                if visited >= 2048:
                    break
                if isinstance(row, dict):
                    # Wildcard paths retain exact missing-branch reporting when read.
                    for key, child in row.items():
                        enqueue(child, path + '/*/' + escaped(key), depth + 2)

    # Keep shallow fields, but reserve a few slots for exact nested body paths.
    # A directory entry does not select or verify its value.
    ranked = sorted(paths, key=lambda path: (path.count('/'),
                    path.rsplit('/', 1)[-1] not in ('body', 'text', 'content')))
    nested_bodies = [path for path in ranked if path.count('/') >= 4 and
                     path.rsplit('/', 1)[-1] in ('body', 'text', 'content', 'condition')]
    selected = list(dict.fromkeys([*ranked[:60], *nested_bodies[:4]]))
    selected.extend(path for path in ranked if path not in selected)
    return selected[:64]


def select_result_fields(value, paths, *, max_characters=12000):
    """Exact complete JSON fields, with honest missing and whole-result scope."""
    if (type(max_characters) is not int or not 12000 <= max_characters <= 64000
            or not isinstance(paths,list) or not 1<=len(paths)<=16
            or any(not isinstance(path,str) or not path.startswith('/') or len(path)>300
                   or not 1<=len(path.split('/')[1:])<=8
                   or any(not part or re.search(r'~(?![01])',part) for part in path.split('/')[1:])
                   for path in paths)):
        raise ValueError('invalid_result_paths')
    selected={};missing=[];missing_branches=[];empty_branches=[]
    def visit(body,parts,path):
        if not parts:
            selected[path]=body
            if len(selected)>512:raise ValueError('selected_fields_too_large')
            return True
        part,*tail=parts
        if part=='*':
            branch=path+'/'+('/'.join(parts))
            if not isinstance(body,(list,dict)):
                if len(missing_branches)>=512:raise ValueError('selected_fields_too_large')
                missing_branches.append(branch)
                return False
            if not body:
                if len(empty_branches)>=512:raise ValueError('selected_fields_too_large')
                empty_branches.append(branch)
                return True
            children=enumerate(body) if isinstance(body,list) else body.items()
            found=False
            for key,child in children:
                token=str(key).replace('~','~0').replace('/','~1')
                found=visit(child,tail,path+'/'+token) or found
            return found
        key=part.replace('~1','/').replace('~0','~')
        if isinstance(body,dict) and key in body:return visit(body[key],tail,path+'/'+part)
        if isinstance(body,list) and key.isdigit() and int(key)<len(body):return visit(body[int(key)],tail,path+'/'+part)
        if len(missing_branches)>=512:raise ValueError('selected_fields_too_large')
        missing_branches.append(path+'/'+('/'.join(parts)))
        return False
    for path in dict.fromkeys(paths):
        if not visit(value,path.split('/')[1:],''):missing.append(path)
    result={'values':[{'path':key,'value':body} for key,body in selected.items()],
            'requested_paths':list(dict.fromkeys(paths)), 'missing_paths':missing,
            'missing_branches':list(dict.fromkeys(missing_branches)),
            'empty_branches':list(dict.fromkeys(empty_branches)),
            'whole_result_complete':False,
            'scope_note':'仅所选字段完整返回；未选字段及未匹配路径未核验，不代表完整原件已读。'}
    if len(_json_value(result))>max_characters:raise ValueError('selected_fields_too_large')
    return result


def result_field_character_hints(value, paths):
    """Estimate each listed path's selected JSON size; None needs a narrower path."""
    if not isinstance(value, dict) or not isinstance(paths, list):
        return {}
    hints = {}
    for path in paths[:64]:
        try:
            hints[path] = len(_json_value(select_result_fields(
                value, [path], max_characters=64000)))
        except ValueError:
            hints[path] = None
    return hints


def complete_selected_source_fields(original, selected, host_groups):
    """Complete only the host-qualified groups of actual whole selected fields."""
    if not host_groups:
        return selected
    from .source_coverage import capture_units, delivered_body_hashes
    scope, _, _ = capture_units(original, original.get('evidence_ref', ''),
        container_path=(original.get('source_coverage') or {}).get('container_path',''))
    if scope['_field_groups'] != host_groups:
        raise ValueError('source_field_group_changed')
    actual = delivered_body_hashes(selected.get('values', []))
    original_hashes = delivered_body_hashes([{'path':'', 'value':original}])
    additions = list(dict.fromkeys(required for path, digest in actual.items()
        if digest == original_hashes.get(path)
        for required in host_groups.get(path, []) if required not in actual))
    if not additions:
        return selected
    values = list(selected['values'])
    for offset in range(0, len(additions), 16):
        extra = select_result_fields(original, additions[offset:offset+16], max_characters=64000)
        if extra['missing_paths'] or extra['missing_branches']:
            raise ValueError('source_field_group_changed')
        values.extend(extra['values'])
    response = {**selected, 'values': values, 'condition_paths_added': additions,
        'scope_note': selected['scope_note'] + ' 已补齐明确读取来源字段所属的同条目条件组；补齐不等于自动采用或语义通过。'}
    if len(values) > 512 or len(_json_value(response)) > 64000:
        raise ValueError('selected_fields_too_large')
    return response


def compact_trusted_result(result):
    """Share identical values only after strict full-result roundtrip proof."""
    from .exact_model_values import compact_trusted_result as compact
    return compact(result)


def bounded_result_metadata(source):
    """Retain whole metadata as data, or expose its exact run-local read path.

    Metadata delivery never proves delivery of the result's evidence bodies.
    No provider-specific fields or decisions are selected or interpreted here.
    """
    if not isinstance(source, dict):
        return {}
    path = '/meta'
    meta = source.get('meta')
    if meta is None and isinstance(source.get('result'), dict):
        path, meta = '/result/meta', source['result'].get('meta')
    if meta is None:
        return {}
    delivery = {'complete': False, 'path': path, 'read_with': 'read_tool_result'}
    try:
        if len(_json_value(meta)) <= 8000:
            return {'meta': deepcopy(meta), 'metadata_delivery': {**delivery, 'complete': True}}
    except (ValueError, TypeError, RecursionError, OverflowError):
        pass
    return {'metadata_delivery': delivery}


def bounded_result_status(source):
    """Whole public failure facts or an exact continuation path, never a prefix."""
    if not isinstance(source, dict):
        return {}
    status = {}
    code = source.get('code')
    if isinstance(code, str) and re.fullmatch(r'[A-Za-z][A-Za-z0-9_.:-]{0,127}', code):
        status['code'] = code
    if source.get('error') is not None:
        try:
            if len(_json_value(source['error'])) <= 8000:
                status['error'] = deepcopy(source['error'])
            else:
                status['error_delivery'] = {'complete': False, 'path': '/error', 'read_with': 'read_tool_result'}
        except (ValueError, TypeError, RecursionError, OverflowError):
            pass
    return status


def bounded_selected_response(result):
    """Check the final selected wire body, including source metadata, in full."""
    import json
    refuse = {'ok': False, 'error': 'selected_fields_too_large', 'limit_characters': 64000,
              'message': '所选字段及来源仍过大，请按单条items序号分别读取；不要重复同一过大字段组合。'}
    try:
        raw_size = len(json.dumps(result, ensure_ascii=False, allow_nan=False))
        if raw_size <= 12000:
            return result
        if raw_size > 64000 or _has_marker(result):
            return {**refuse, 'selected_characters': raw_size}
        if result.get('ok') is not True or result.get('whole_result_complete') is not False:
            return refuse
        view = {_VIEW: {'schema_version': 2, 'representation': 'exact_json_pointer_references',
                        'note': 'This complete host-selected response preserves all requested fields and source metadata; unselected fields remain unverified.'}, **deepcopy(result)}
        projected = compact_trusted_result(ProjectedToolResult(result, view))
        encoded = json.dumps(model_value(projected), ensure_ascii=False, allow_nan=False)
        if len(encoded) > 64000 or _json_value(expand_exact_references(model_value(projected))) != _json_value(result):
            return {**refuse, 'selected_characters': raw_size}
        return projected
    except (ValueError, TypeError, KeyError, IndexError, RecursionError, OverflowError):
        return refuse
