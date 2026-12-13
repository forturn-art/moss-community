"""Bounded projections of native facts; RunJournal remains product authority."""
import hashlib
import json
import math
import time
import uuid


def digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
        separators=(',', ':'), allow_nan=False).encode()).hexdigest()


def _text(value, limit=4000):
    return isinstance(value, str) and bool(value.strip()) and len(value) <= limit


def _bounded(value):
    if len(json.dumps(value, ensure_ascii=False, allow_nan=False).encode()) > 65536:
        raise ValueError('interaction_payload_too_large')
    return json.loads(json.dumps(value, ensure_ascii=False, allow_nan=False))


def _questions(value):
    if not isinstance(value, list) or not 1 <= len(value) <= 8:
        raise ValueError('invalid_interaction_questions')
    ids = set()
    for q in value:
        if (not isinstance(q, dict) or set(q) - {'id', 'question', 'detail', 'header', 'options', 'multiSelect', 'intent'}
                or not _text(q.get('id'), 160) or q['id'] in ids or not _text(q.get('question'))):
            raise ValueError('invalid_interaction_questions')
        ids.add(q['id'])
        for key, limit in (('detail', 16000), ('header', 200)):
            if key in q and not _text(q[key], limit):
                raise ValueError('invalid_interaction_questions')
        if 'multiSelect' in q and type(q['multiSelect']) is not bool:
            raise ValueError('invalid_interaction_questions')
        options = q.get('options', [])
        if not isinstance(options, list) or len(options) > 20:
            raise ValueError('invalid_interaction_questions')
        labels = set()
        for option in options:
            if (not isinstance(option, dict) or set(option) - {'label', 'description'}
                    or not _text(option.get('label'), 200) or option['label'] in labels
                    or ('description' in option and not _text(option['description'], 2000))):
                raise ValueError('invalid_interaction_questions')
            labels.add(option['label'])
        intent = q.get('intent')
        if intent is not None and (not isinstance(intent, dict) or set(intent) - {'kind', 'approve', 'callId'}
                or intent.get('kind') != 'plan-review' or intent.get('approve') not in labels or not q.get('detail')):
            raise ValueError('invalid_interaction_questions')
    return _bounded(value)


def make_request(run_id, payload, *, expires_at, waiting_policy=None):
    """Bind a live SDK call; only explicit ordinary-user waits omit expiry."""
    user_wait = isinstance(payload, dict) and payload.get("kind") == "questions" and waiting_policy == "user" and expires_at is None
    if (not _text(run_id, 160) or not isinstance(payload, dict)
            or payload.get('kind') not in {'questions', 'approval', 'client_action'}
            or not _text(payload.get('tool_name'), 160) or not _text(payload.get('call_id'), 200)
            or waiting_policy not in (None, "user") or (waiting_policy == "user" and not user_wait)
            or (not user_wait and (type(expires_at) not in (int, float) or not math.isfinite(expires_at)))):
        raise ValueError('invalid_interaction_request')
    record = {'type': 'interaction_request', 'schema_version': 1, 'run_id': run_id,
        'request_id': uuid.uuid4().hex, 'kind': payload['kind'], 'status': 'pending',
        'expires_at': expires_at, 'tool_name': payload['tool_name'], 'call_id': payload['call_id']}
    if user_wait:record['waiting_policy'] = 'user'
    if payload['kind'] == 'questions':
        record['questions'] = _questions(payload.get('questions'))
    elif payload['kind'] == 'client_action':
        action = payload.get('client_action')
        if (not isinstance(action, dict) or set(action) != {'handler','operation_digest','summary','requires_confirmation'}
                or not _text(action.get('handler'),64) or not _text(action.get('summary'),1000)
                or not _text(action.get('operation_digest'),64) or len(action['operation_digest']) != 64
                or type(action.get('requires_confirmation')) is not bool):
            raise ValueError('invalid_client_action_preparation')
        record['client_action'] = dict(action)
    else:
        op = payload.get('operation')
        if (not isinstance(op, dict) or set(op) - {'tool_name', 'call_id', 'arguments_sha256', 'arguments_summary', 'reason'}
                or op.get('tool_name') != record['tool_name'] or op.get('call_id') != record['call_id']
                or not isinstance(op.get('arguments_sha256'), str) or len(op['arguments_sha256']) != 64
                or any(c not in '0123456789abcdef' for c in op['arguments_sha256'])
                or not _text(op.get('reason'), 2000) or not _text(op.get('arguments_summary'), 4000)):
            raise ValueError('approval_operation_binding_required')
        record['operation'] = _bounded(op)
    record['version'] = 'interaction-v1:' + digest(record)
    return record


def validate_answer(request, answer):
    """Return a complete schema-checked answer, never an execution permission."""
    if not isinstance(answer, dict):
        raise ValueError('invalid_interaction_answer')
    if request['kind'] == 'client_action':
        if (set(answer) != {'outcome','receipt_digest'} or answer['outcome'] not in
                ('completed','rejected','unknown','unavailable') or not _text(answer['receipt_digest'],64)):
            raise ValueError('invalid_interaction_answer')
        return dict(answer)
    if request['kind'] == 'approval':
        if set(answer) != {'outcome'} or answer['outcome'] not in {'allowed-once', 'rejected'}:
            raise ValueError('invalid_interaction_answer')
        return dict(answer)
    if set(answer) != {'answers'} or not isinstance(answer['answers'], list):
        raise ValueError('invalid_interaction_answer')
    questions = {q['id']: q for q in request['questions']}
    seen = set()
    for item in answer['answers']:
        if (not isinstance(item, dict) or set(item) - {'id', 'selected', 'custom'}
                or not isinstance(item.get('id'), str) or item['id'] not in questions or item['id'] in seen
                or not isinstance(item.get('selected'), list)):
            raise ValueError('invalid_interaction_answer')
        q = questions[item['id']]
        selected = item['selected']
        labels = {opt['label'] for opt in q.get('options', [])}
        if (any(not isinstance(v, str) or v not in labels for v in selected)
                or len(set(selected)) != len(selected) or (not q.get('multiSelect', False) and len(selected) > 1)
                or ('custom' in item and (not _text(item['custom']) or (selected and not q.get('multiSelect', False))))):
            raise ValueError('invalid_interaction_answer')
        seen.add(item['id'])
    if seen != set(questions):
        raise ValueError('invalid_interaction_answer')
    return _bounded(answer)


def plan_event(run_id, event):
    """Whole native todo snapshot, with provider-issued run-scoped content IDs."""
    todos = event.get('todos')
    if (not isinstance(todos, list) or len(todos) > 100
            or type(event.get('native_seq')) is not int or event['native_seq'] < 1):
        raise ValueError('invalid_interaction_plan')
    items, seen = [], set()
    for item in todos:
        if (not isinstance(item, dict) or set(item) != {'content', 'status'}
                or not _text(item['content'], 2000) or item['content'] in seen
                or item['status'] not in {'pending', 'in_progress', 'completed'}):
            raise ValueError('invalid_interaction_plan')
        seen.add(item['content'])
        items.append({'id': digest([run_id, item['content']]), **item})
    return {'type': 'interaction_plan', 'schema_version': 1, 'run_id': run_id,
        'native_seq': event['native_seq'], 'version': 'plan-v1:' + digest([run_id, event['native_seq'], todos]),
        'items': _bounded(items)}


def fold_interactions(events, *, run_status, cancelled=False, now=None):
    """Read-only recovery; no resumed call, queued reply, or side effect."""
    now = time.time() if now is None else now
    requests, plan, execution_wait = {}, None, None
    for value in events:
        kind = value.get('type')
        if kind == 'interaction_plan':
            plan = dict(value)
        elif kind == 'interaction_request':
            requests[value['request_id']] = dict(value)
            if value.get('waiting_policy') == 'user':
                execution_wait = {'request_id':value['request_id'],'version':value['version'],'state':'waiting_user'}
        elif kind == 'interaction_answer' and value.get('request_id') in requests:
            request = requests[value['request_id']]
            request.update(status='rejected' if value['answer'].get('outcome') == 'rejected' else 'answered',
                           answer=value['answer'], answer_seq=value['seq'])
            if execution_wait and execution_wait['request_id'] == value['request_id']:execution_wait = None
        elif kind == 'interaction_wait_state' and value.get('request_id') in requests:
            request = requests[value['request_id']]
            if request.get('waiting_policy') == 'user' and value.get('version') == request['version'] and value.get('state') in {'waiting_capacity','resumed'}:
                execution_wait = ({k:value[k] for k in ('request_id','version','state')} if value['state'] == 'waiting_capacity' else None)
        elif kind == 'interaction_settled' and value.get('request_id') in requests:
            requests[value['request_id']]['status'] = value['status']
            if value.get('reason_code') == 'permission_changed':
                requests[value['request_id']]['reason_code'] = 'permission_changed'
    for request in requests.values():
        if request['status'] == 'pending':
            request['status'] = ('cancelled' if cancelled or run_status == 'cancelled' else 'interrupted' if run_status != 'running'
                else 'expired' if request.get('expires_at') is not None and now >= request['expires_at'] else 'pending')
    if cancelled or run_status != 'running':execution_wait = None
    return {'schema_version': 1, 'plan': plan, 'requests': list(requests.values()), 'execution_wait': execution_wait}


def wait_for_answer(journal, run_id, account, payload, *, remaining_s, cancel_event,
                    publish, authorize, run_cancel=None, waiting_policy=None, client_provider=None):
    """One live wait; durable recovery is read-only and never invokes this function."""
    if type(remaining_s) not in (int, float) or not math.isfinite(remaining_s) or remaining_s <= 0:
        raise ValueError('interaction_expired')
    user_wait = waiting_policy == 'user' and payload.get('kind') == 'questions'
    deadline = None if user_wait else time.monotonic() + remaining_s
    authorize()
    request = journal.create_interaction(run_id, account, payload,
        expires_at=None if user_wait else time.time() + remaining_s,
        **({'waiting_policy':'user'} if user_wait else {}),
        **({'client_provider':client_provider} if client_provider is not None else {}))
    publish(request)
    status = 'interrupted'
    reason_code = None
    try:
        while True:
            # Client authority is also checked synchronously immediately before claim and return.
            if client_provider is None:
                authorize()
            if cancel_event.is_set() or (run_cancel is not None and run_cancel.is_set()):
                status = 'cancelled'
                raise ValueError('interaction_cancelled')
            if deadline is not None and time.monotonic() >= deadline:
                status = 'expired'
                raise ValueError('interaction_expired')
            current = next(q for q in journal.interactions(run_id, account)['requests']
                           if q['request_id'] == request['request_id'])
            if current['status'] in {'answered', 'rejected'}:
                authorize()
                if cancel_event.is_set() or (run_cancel is not None and run_cancel.is_set()):
                    status = 'cancelled'
                    raise ValueError('interaction_cancelled')
                if deadline is not None and time.monotonic() >= deadline:
                    status = 'expired'
                    raise ValueError('interaction_expired')
                status = current['status']
                return validate_answer(request, current['answer'])
            if current['status'] != 'pending':
                status = current['status']
                raise ValueError('interaction_' + status)
            cancel_event.wait(.05 if deadline is None else min(.05, max(0, deadline - time.monotonic())))
    except PermissionError:
        reason_code = 'permission_changed'
        raise
    finally:
        settled = {'type': 'interaction_settled', 'schema_version': 1, 'run_id': run_id,
                   'request_id': request['request_id'], 'version': request['version'], 'status': status}
        if reason_code:settled['reason_code'] = reason_code
        settled['seq'] = journal.append(run_id, settled)
        publish(settled)
