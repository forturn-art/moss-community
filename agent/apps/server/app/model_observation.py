"""Host-owned model measurement context; never accepts supplier routing authority."""
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timezone
import hashlib
import json
import re
import uuid

_context = ContextVar('model_observation_context', default={})
_sink = ContextVar('model_observation_sink', default=None)
_errors = ContextVar('model_observation_errors', default=None)
_KEYS = ('run_id', 'conversation_id', 'span_id', 'parent_span_id', 'tool', 'phase', 'background_job_id')

def observation_context():
    return dict(_context.get())

@contextmanager
def model_observation_scope(*, event_sink=None, **values):
    current = observation_context()
    for key, value in values.items():
        if key in _KEYS and isinstance(value, str) and re.fullmatch(r'[A-Za-z0-9_.:-]{1,200}', value):
            current[key] = value
    token = _context.set(current)
    sink_token = _sink.set(event_sink if callable(event_sink) else _sink.get())
    error_token = _errors.set(_errors.get() if _errors.get() is not None else [])
    try:
        yield dict(current)
    finally:
        _context.reset(token)
        _sink.reset(sink_token)
        _errors.reset(error_token)

def measured_total(usage):
    valid = lambda value: type(value) is int and 0 <= value <= 10**12
    if not isinstance(usage, dict): return None
    if valid(usage.get('total_tokens')): return usage['total_tokens']
    incoming = usage.get('prompt_tokens', usage.get('input_tokens'))
    outgoing = usage.get('completion_tokens', usage.get('output_tokens'))
    return incoming + outgoing if valid(incoming) and valid(outgoing) else None

def text_shape(value):
    raw = value.encode('utf-8')
    return {'characters': len(value), 'utf8_bytes': len(raw), 'sha256': hashlib.sha256(raw).hexdigest()}


def begin_model_attempt(request):
    """Measure public request serialization, never the private routing envelope."""
    def encoded(value):
        return json.dumps(value, ensure_ascii=False, allow_nan=False).encode('utf-8')
    raw = encoded(request)
    sections = {}
    for key, value in request.items():
        group = key if key in ('messages', 'tools') else 'other'
        sections[group] = sections.get(group, 0) + len(encoded(value))
    return {**observation_context(), 'attempt_id': uuid.uuid4().hex,
            'started_at': datetime.now(timezone.utc).isoformat(timespec='microseconds'),
            'request_shape': {'characters': len(raw.decode('utf-8')), 'utf8_bytes': len(raw),
                              'sha256': hashlib.sha256(raw).hexdigest(), 'section_utf8_bytes': sections,
                              'basis': 'request_serialization_not_tokens'}, 'schema_version': 1}

def safe_attempt(value):
    if not isinstance(value, dict): return None
    aid = value.get('attempt_id')
    if not isinstance(aid, str) or not re.fullmatch(r'[A-Za-z0-9_.:-]{1,200}', aid): return None
    result = {'attempt_id': aid, 'schema_version': 1}
    started = value.get('started_at')
    if isinstance(started, str) and re.fullmatch(r'\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{6}\+00:00', started):
        try:
            datetime.fromisoformat(started)
        except ValueError:
            pass
        else:
            result['started_at'] = started
    for key in _KEYS:
        v = value.get(key)
        if isinstance(v, str) and re.fullmatch(r'[A-Za-z0-9_.:-]{1,200}', v): result[key] = v
    if value.get('status') in ('ok', 'failed', 'cancelled', 'timeout'): result['status'] = value['status']
    shape = value.get('request_shape')
    if isinstance(shape, dict):
        result['request_shape'] = {k: shape[k] for k in ('characters', 'utf8_bytes') if type(shape.get(k)) is int and shape[k] >= 0}
        if isinstance(shape.get('sha256'), str) and re.fullmatch(r'[0-9a-f]{64}', shape['sha256']): result['request_shape']['sha256'] = shape['sha256']
        result['request_shape']['basis'] = 'request_serialization_not_tokens'
        if isinstance(shape.get('section_utf8_bytes'), dict):
            result['request_shape']['section_utf8_bytes'] = {k: v for k, v in shape['section_utf8_bytes'].items() if k in ('messages', 'tools', 'other') and type(v) is int and v >= 0}
    return result


def mark_observation_failure():
    errors = _errors.get()
    if errors is not None: errors.append(True)


def observation_failed():
    return bool(_errors.get())


def emit_observation(event):
    sink = _sink.get()
    if callable(sink):
        try: sink(event)
        except Exception:
            mark_observation_failure()
            return False  # Cost diagnostics must not alter the business result.
    return True


def background_observation(path, account, run_id, conversation_id, kind):
    """Trusted callers associate work without letting diagnostic faults affect business."""
    if not run_id: return {}
    info = {'incomplete': False, 'context': {'run_id': run_id, 'conversation_id': conversation_id, 'phase': 'background'}}
    from .conversation_runs import RunJournal
    try:
        journal = RunJournal(path)
        if journal.get(run_id, account) is None: return {'incomplete': True}
        job_id = uuid.uuid4().hex
        def append(event):
            try: journal.append(run_id, event)
            except Exception: info['incomplete'] = True
        def state(value):
            import time
            append({'type': 'background_job', 'job_id': job_id, 'kind': kind,
                    'state': value, 'recorded_at': time.time()})
        info.update(context={'run_id': run_id, 'conversation_id': conversation_id,
                             'background_job_id': job_id, 'span_id': job_id, 'phase': 'background'},
                    event_sink=append, state=state)
        state('queued')
        return info
    except Exception:
        info['incomplete'] = True
        return info


def safe_background_state(observation, value):
    observation = observation or {}
    try: observation.get('state', lambda _: None)(value)
    except Exception: observation['incomplete'] = True


@contextmanager
def background_work(observation):
    observation = observation or {}
    safe_background_state(observation, 'running')
    try:
        with model_observation_scope(event_sink=observation.get('event_sink'), **observation.get('context', {})):
            yield
            if observation_failed(): observation['incomplete'] = True
    except Exception:
        safe_background_state(observation, 'failed')
        raise
    else:
        safe_background_state(observation, 'failed' if observation.get('incomplete') else 'completed')


def combined_usage(usage, events, *, foreground_done):
    """Merge ledger facts and lifecycle references, never sum duplicate event receipts."""
    jobs = {}; attempts = set()
    for event in events:
        if event.get('type') == 'background_job' and event.get('job_id'):
            jobs[event['job_id']] = event.get('state')
        if event.get('type') == 'model_attempt' and event.get('attempt_id'):
            attempts.add(event['attempt_id'])
    pending = sum(state in ('queued', 'running') for state in jobs.values())
    failed = sum(state in ('failed', 'interrupted') for state in jobs.values())
    incomplete = bool(usage.get('unknown_attempts') or failed or len(attempts) > usage.get('attempts', 0) or any(e.get('type') == 'measurement_finalized' and e.get('state') != 'scheduled' for e in events))
    provisional = not foreground_done or bool(pending)
    status = 'provisional' if provisional else 'incomplete' if incomplete else usage.get('completeness', 'unknown')
    return {**usage, 'completeness': status, 'total_tokens': usage.get('total_tokens') if status == 'complete' else None,
            'background_jobs': len(jobs), 'background_pending': pending, 'background_failed': failed,
            'observed_attempts': len(attempts)}


def read_run_usage(query, run_id, tenant, account):
    """Single projection of the existing ledger; does not create or migrate storage on read."""
    import sqlite3
    totals = []
    if all(isinstance(v, str) and v for v in (run_id, tenant, account)):
        try:
            rows = query("SELECT receipt_json FROM llm_usage WHERE tenant=? AND account=? AND receipt_json<>'' AND json_extract(receipt_json,'$.measurement.run_id')=?", (tenant, account, run_id)).fetchall()
            for row in rows:
                try: facts = json.loads(row[0])
                except (ValueError, TypeError): continue
                totals.append(measured_total(facts.get('usage')))
        except sqlite3.OperationalError:
            # Old journals without the measurement table have no trustworthy bill.
            totals = []
    known = [v for v in totals if v is not None]
    unknown = len(totals) - len(known)
    return {'attempts': len(totals), 'reported_attempts': len(known), 'unknown_attempts': unknown,
            'known_tokens': sum(known), 'total_tokens': sum(known) if totals and not unknown else None,
            'completeness': 'unknown' if not totals else 'incomplete' if unknown else 'complete'}
