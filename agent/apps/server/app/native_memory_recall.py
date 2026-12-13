"""Current-account native memory reads through ordinary public documents only."""
import hashlib
import hmac
import json
import re
import threading

from .native_memory_access import (
    LAYERS as _LAYERS, MemoryAccessDenied as _ReadDenied,
    guard_memory_access as _guard, query_memory as _query,
)

_PAGE_CHARS = 4000
_LAYER_NAMES = {'custom_instructions':'使用总则.md','writing_style':'对话风格.md','auto':'全局记忆.md'}


class TurnMemoryBudget:
    """One ledger per admitted user turn. Identical source entries are charged once."""
    def __init__(self, window):
        self.limit = min(8192, max(1, window // 8)) if type(window) is int and window > 0 else 8192
        self.max_files = 8
        self.used = 0
        self.files, self.entries = set(), set()
        self.lock = threading.RLock()
        self.omitted = {}

    def take(self, key, version, text, label, *, occurrence=0, core_line=None):
        unit = (key, version, _digest(text), occurrence)
        with self.lock:
            if unit in self.entries:
                return 'seen'
            transmitted = text if core_line is None else core_line
            size = len(json.dumps(transmitted,ensure_ascii=False).encode()) - 2
            if key not in self.files:
                # Personal headings include a label and line separators. The
                # displayed filename conservatively covers the shorter label.
                heading = '【'+label+'】\n\n\n' if core_line is not None else label
                size += len(json.dumps(heading,ensure_ascii=False).encode()) - 2
            reason = ('file_budget' if key not in self.files and len(self.files)>=self.max_files
                      else 'input_budget' if self.used+size>self.limit else '')
            if reason:
                self.omitted[label] = reason
                return reason
            self.files.add(key)
            self.entries.add(unit)
            self.used += size
            return 'added'

    def take_projection(self, keys, size):
        """One atomic reservation includes JSON escaping, labels and every required attachment."""
        with self.lock:
            files = self.files.union(keys)
            if len(files)>self.max_files or self.used+size>self.limit:
                return False
            self.files = files
            self.used += size
            return True

    def lines(self, key, version, text, label):
        accepted, occurrences = [], {}
        for line in text.splitlines(keepends=True):
            # Position among equal lines is stable across different query pages.
            # Preserve repeated steps, CRLF and spacing in the transmitted text.
            plain = line.splitlines()[0]
            index = occurrences.get(plain, 0)
            occurrences[plain] = index + 1
            result = self.take(key, version, plain+'\n', label, occurrence=index, core_line=line)
            if result == 'added':
                accepted.append(line)
            elif result != 'seen':
                break
        return ''.join(accepted)

    def receipt(self):
        with self.lock:
            return {'files':len(self.files),'file_limit':self.max_files, 'input_upper_bound':self.used,
                    'input_limit':self.limit,'basis':'UTF-8 text byte upper bound', 'omitted':dict(self.omitted)}


def _digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
                                    separators=(',', ':')).encode('utf-8')).hexdigest()


def _arguments(arguments):
    if not isinstance(arguments, dict) or set(arguments) - {'query', 'offset', 'continuation_ref'}:
        raise _ReadDenied('invalid_memory_request')
    query, offset = arguments.get('query', ''), arguments.get('offset', 0)
    reference = arguments.get('continuation_ref')
    if (not isinstance(query, str) or type(offset) is not int or offset < 0
            or (reference is not None and (not isinstance(reference, str)
                or re.fullmatch('[0-9a-f]{64}', reference) is None))
            or (offset > 0 and reference is None)):
        raise _ReadDenied('invalid_memory_request')
    return query.strip().casefold(), offset, reference



def _bundle(app, account, conversation_id, cancel_event, *, query=None, offset=0, entries=False):
    _guard(app, account, conversation_id, cancel_event, observe=True)
    action = 'get_personal_memory_bundle' if query is None else 'select_personal_memory'
    params = {'include_content': False}
    if query is not None:
        params.update(query=query, offset=offset)
        if entries:
            params['complete_entries'] = True
    value = _query(app, account, conversation_id, cancel_event, action, params)
    if (not isinstance(value, dict) or value.get('enabled') is not True
            or type(value.get('generation')) is not int or value['generation'] < 0
            or not isinstance(value.get('documents'), dict)
            or set(value['documents']) != set(_LAYERS)):
        raise _ReadDenied('memory_unavailable')
    for layer, row in value['documents'].items():
        if row is not None and (not isinstance(row, dict)
                or row.get('account_id') != account['account_id']
                or row.get('tenant_id') != account['tenant_id'] or row.get('layer') != layer
                or not isinstance(row.get('version'), str)
                or re.fullmatch('[0-9a-f]{64}', str(row.get('digest', ''))) is None):
            raise _ReadDenied('memory_unavailable')
    return value


def _state_ref(account, conversation_id, query, generation, documents):
    return _digest({'account': account['account_id'], 'tenant': account['tenant_id'],
        'conversation': conversation_id, 'query': query, 'generation': generation,
        'documents': {layer: {'version': row['version'] if row else None,
            'digest': row['digest'] if row else None} for layer, row in documents.items()}})


def current_native_memory_refs(app, account, conversation_id, queries, cancel_event):
    """Revalidate this model send's consumed queries with one fresh public bundle.

    Return only version references. No body or cross-request snapshot is retained.
    """
    try:
        if not isinstance(queries, list) or not queries:
            raise _ReadDenied('invalid_memory_request')
        normalized = [(query, _arguments({'query': query})[0]) for query in queries]
        bundle = _bundle(app, account, conversation_id, cancel_event)
        generation, documents = bundle['generation'], bundle['documents']
        refs = {query: _state_ref(account, conversation_id, value, generation, documents)
                for query, value in normalized}
        _guard(app, account, conversation_id, cancel_event, observe=True)
        return {'ok': True, 'refs': refs}
    except _ReadDenied as exc:
        return {'ok': False, 'error': str(exc)}
    except Exception:
        return {'ok': False, 'error': 'memory_unavailable'}


def read_native_memory(app, account, conversation_id, arguments, cancel_event, *, budget=None):
    """Read at most 4,000 chars; references bind snapshots, never grant access.

    All failures omit document bodies. Every invocation reauthorizes the actor
    and reads current native documents; no snapshot, history or model fallback.
    """
    base = {'scope': 'current_account', 'is_background': True}
    try:
        query, offset, reference = _arguments(arguments)
        bundle = _bundle(app, account, conversation_id, cancel_event, query=query, offset=offset, entries=budget is not None)
        generation, documents = bundle['generation'], bundle['documents']
        versions = {layer: row['version'] if row else None for layer, row in documents.items()}
        state_ref = _state_ref(account, conversation_id, query, generation, documents)
        if offset and not hmac.compare_digest(reference, _digest([state_ref, offset])):
            raise _ReadDenied('version_conflict')
        selection = bundle.get('selection')
        if not isinstance(selection, dict):
            raise _ReadDenied('memory_unavailable')
        total_chars = selection.get('total_chars')
        if type(total_chars) is not int or offset > total_chars:
            raise _ReadDenied('invalid_memory_request')
        latest = _bundle(app, account, conversation_id, cancel_event)
        if not hmac.compare_digest(state_ref, _state_ref(account, conversation_id, query,
                latest['generation'], latest['documents'])):
            raise _ReadDenied('version_conflict')
        _guard(app, account, conversation_id, cancel_event, observe=True)
        documents_empty = all(row is None or row['digest'] == _digest('') for row in documents.values())
        coverage = {}
        if budget is not None:
            entries = selection.get('entries')
            next_offset = selection.get('next_offset')
            if (not isinstance(entries,list) or len(entries)>80 or
                    next_offset is not None and (type(next_offset) is not int or not offset<next_offset<=total_chars)
                    or any(not isinstance(e,dict) or e.get('layer') not in versions or not isinstance(e.get('text'),str)
                           or type(e.get('occurrence',0)) is not int or e.get('occurrence',0)<0
                           or versions[e['layer']] is None or e.get('version')!=versions[e['layer']] for e in entries)
                    or sum(len(e['text'])+1 for e in entries)>_PAGE_CHARS):
                raise _ReadDenied('memory_unavailable')
            kept, notes, sources, repeated = [], {}, {}, 0
            skipped = selection.get('skipped', 0)
            if type(skipped) is not int or skipped < 0:
                raise _ReadDenied('memory_unavailable')
            if skipped:
                notes['oversize_entry'] = skipped
            for entry in entries:
                layer = entry['layer']
                outcome = budget.take(layer, versions[layer], entry['text']+'\n', _LAYER_NAMES[layer],
                                      occurrence=entry.get('occurrence',0))
                if outcome == 'added':
                    kept.append(entry['text'])
                    sources[layer] = versions[layer]
                elif outcome == 'seen':
                    repeated += 1
                else:
                    notes[_LAYER_NAMES[layer]] = outcome
            page = '\n'.join(kept)
            coverage = {'omitted': notes, 'sources': sources, 'already_provided': repeated}
            if any(reason in ('file_budget','input_budget') for reason in notes.values()):
                next_offset = None
        else:
            page=selection.get('text')
            if not isinstance(page,str) or len(page)>_PAGE_CHARS:
                raise _ReadDenied('memory_unavailable')
            next_offset = offset+len(page) if offset+len(page)<total_chars else None
        return {**base, **coverage, 'ok': True, 'text': page, 'total_chars': total_chars, 'offset': offset,
            'next_offset': next_offset,
            'continuation_ref': _digest([state_ref, next_offset]) if next_offset is not None else None,
            'state_ref': state_ref, 'generation': generation, 'versions': versions,
            'complete': offset == 0 and next_offset is None and not coverage.get('omitted') and (not query or documents_empty),
            'documents_empty': documents_empty,
            'selection_complete': offset == 0 and next_offset is None and not coverage.get('omitted'),
            'selection_mode': selection.get('mode'), 'query_matched': selection.get('matched'),
            'hint': ('当前本人三层记忆均为空；项目约定不在本次个人检索范围。' if documents_empty else selection.get('hint', ''))}
    except _ReadDenied as exc:
        return {**base, 'ok': False, 'error': str(exc), 'restart_offset': 0}
    except Exception:
        return {**base, 'ok': False, 'error': 'memory_unavailable', 'restart_offset': 0}


def method_context(app, account, conversation_id, cancel, project_id, action, params):
    """A model or a stored link cannot choose the admission's account or project."""
    def scope():
        _guard(app, account, conversation_id, cancel, observe=True)
        conversation = app.conv_store.get(conversation_id)
        if not conversation or (conversation.get('project') or None) != project_id:
            raise _ReadDenied('project_changed')
        if project_id:
            project = app.conv_store.get_project(project_id, tenant=account['tenant_id'],
                                                 owner_account_id=account['account_id'])
            if not project or project.get('deleted_at'):
                raise _ReadDenied('project_not_found')
    scope()
    value = _query(app, account, conversation_id, cancel, action, {**params,'project_id':project_id})
    scope()
    if not isinstance(value,dict):
        raise _ReadDenied('memory_unavailable')
    return value


def current_native_project_core(app, account, conversation_id, cancel_event, *, complete_entries=False):
    """Current owned project's core only; learning switches do not revoke saved documents."""
    try:
        _guard(app, account, conversation_id, cancel_event, observe=True, learning=False)
        conversation = app.conv_store.get(conversation_id)
        project_id = conversation.get('project')
        if not project_id:
            return {'ok': True, 'project_id': None, 'text': '', 'applied': {}}
        project = app.conv_store.get_project(project_id, tenant=account['tenant_id'],
                                             owner_account_id=account['account_id'])
        if not project or project.get('deleted_at'):
            raise _ReadDenied('project_not_found')
        row = _query(app, account, conversation_id, cancel_event, 'get_project_context',
                     {'project_id': project_id}, learning=False)
        if row is not None and (not isinstance(row, dict) or row.get('project_id') != project_id
                or row.get('account_id') != account['account_id'] or row.get('tenant_id') != account['tenant_id']
                or not isinstance(row.get('content'), str) or not isinstance(row.get('version'), str)):
            raise _ReadDenied('memory_unavailable')
        content = row['content'].strip() if row else ''
        config = app.context_config_store.get_config(account['tenant_id'])
        limit = config.get('memory_project_context_limit', 800)
        if type(limit) is not int or limit < 1:
            raise _ReadDenied('memory_unavailable')
        text = content[:limit]
        if complete_entries and len(content)>limit and content[limit] not in '\r\n':
            boundary = max(text.rfind('\r'), text.rfind('\n'))
            text = text[:boundary+1].rstrip('\r\n')
        applied = {'version': row['version'] if row else '', 'included': bool(text),
                   'characters': len(text), 'total_characters': len(content),
                   'truncated': len(text) < len(content), 'reason': 'partial' if len(text) < len(content) else ''}
        _guard(app, account, conversation_id, cancel_event, observe=True, learning=False)
        if app.conv_store.get(conversation_id).get('project') != project_id:
            raise _ReadDenied('version_conflict')
        return {'ok': True, 'project_id': project_id, 'text': text, 'applied': applied,
                'state_ref': _digest([project_id, applied['version'], content])}
    except _ReadDenied as exc:
        return {'ok': False, 'error': str(exc), 'text': '', 'applied': {'included': False, 'reason': str(exc)}}
    except Exception:
        return {'ok': False, 'error': 'memory_unavailable', 'text': '',
                'applied': {'included': False, 'reason': 'memory_unavailable'}}
