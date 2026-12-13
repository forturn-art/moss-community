"""Bounded, transient progress for the current trusted call, never task state."""
from contextlib import contextmanager
from contextvars import ContextVar
from collections import deque
import math
import json
import re
import sys
import threading
import time

from .call_source import _identity

_active = ContextVar('dsh_call_progress', default=None)
_worker = ContextVar('dsh_progress_worker_request', default=None)
STAGES = frozenset({'started', 'processing', 'completed'})
UNITS = frozenset({'items', 'pages', 'regions', 'bytes'})


def validate_progress(value):
    if (not isinstance(value, dict) or set(value) != {'stage', 'completed', 'total', 'unit'}
            or not isinstance(value['stage'], str) or value['stage'] not in STAGES
            or not isinstance(value['unit'], str) or value['unit'] not in UNITS
            or type(value['completed']) is not int or type(value['total']) is not int
            or not 0 <= value['completed'] <= value['total'] <= 2147483647):
        raise ValueError('invalid_call_progress')
    return dict(value)


def validate_observation(value):
    if not isinstance(value,dict):raise ValueError('invalid_call_observation')
    kind=value.get('kind')
    if kind=='progress':
        if (set(value)!={'kind','pct','label'} or type(value['pct']) is not int
                or not 0<=value['pct']<=100 or not isinstance(value['label'],str)
                or len(value['label'].encode('utf-8'))>256):raise ValueError('invalid_call_observation')
    elif kind=='budget':
        data=value.get('data')
        required={'schema_version','source','phase','execution_seconds','phase_timeout_ms'}
        if (set(value)!={'kind','data'} or not isinstance(data,dict) or not required<=set(data)
                or set(data)-required-{'queue_seconds','request_seconds','version','chunk_count'}
                or type(data['schema_version']) is not int or data['schema_version']!=1):raise ValueError('invalid_call_observation')
        for key in ('source','phase'):
            if not isinstance(data[key],str) or not re.fullmatch(r'[a-zA-Z0-9_.:-]{1,64}',data[key]):raise ValueError('invalid_call_observation')
        for key in ('execution_seconds','queue_seconds','request_seconds'):
            if key in data and (type(data[key]) not in (int,float) or not math.isfinite(data[key]) or not 0<data[key]<=2147483647):raise ValueError('invalid_call_observation')
        for key in ('phase_timeout_ms','chunk_count'):
            if key in data and (type(data[key]) is not int or not 0<data[key]<=2147483647):raise ValueError('invalid_call_observation')
        if 'version' in data and (not isinstance(data['version'],str) or not re.fullmatch(r'[a-zA-Z0-9_.:-]{1,96}',data['version'])):raise ValueError('invalid_call_observation')
    else:raise ValueError('invalid_call_observation')
    # Include the largest private relay envelope, not only the event body.
    envelope={'type':'progress','version':2,'request_id':'f'*32,'service_id':'f'*32,'attempt':1,'event':value}
    if len(json.dumps(envelope,ensure_ascii=False,separators=(',',':')).encode())+1>1024:raise ValueError('call_observation_too_large')
    return json.loads(json.dumps(value,ensure_ascii=False))


def validate_activity(value):
    """Version 3 only: bounded public activity metadata, never arbitrary logs."""
    from urllib.parse import urlsplit, parse_qsl
    import ipaddress
    if not isinstance(value,dict) or set(value)!={'kind','data'} or value['kind']!='activity':
        raise ValueError('invalid_call_activity')
    data=value['data']
    if (not isinstance(data,dict) or set(data)!={'operation','label','urls'}
            or not isinstance(data['operation'],str) or data['operation'] not in {'planning','searching','reading','source_found','writing','checking','saving'}
            or not isinstance(data['label'],str) or len(data['label'].encode())>2048
            or not isinstance(data['urls'],list) or len(data['urls'])>8):raise ValueError('invalid_call_activity')
    for url in data['urls']:
        if not isinstance(url,str) or len(url)>4096 or any(ord(c)<33 for c in url):raise ValueError('invalid_call_activity')
        try:
            u=urlsplit(url);host=(u.hostname or '').lower().rstrip('.')
            if (u.scheme not in ('http','https') or not host or u.username or u.password or u.fragment
                    or u.port not in (None,80,443) or '.' not in host or host.endswith(('.local','.internal','.localhost'))):raise ValueError()
            try:
                if not ipaddress.ip_address(host).is_global:raise ValueError('private_address')
            except ValueError as exc:
                if str(exc)=='private_address':raise
                if re.fullmatch(r'[0-9.]+',host) or ':' in host:raise
            if any(any(secret in key.lower() for secret in ('token','password','secret','credential','signature','api_key','apikey')) for key,_ in parse_qsl(u.query,keep_blank_values=True)):raise ValueError()
        except (ValueError,TypeError):raise ValueError('invalid_call_activity') from None
    raw=json.dumps(value,ensure_ascii=False,allow_nan=False,separators=(',',':'))
    envelope={'type':'activity','sequence':1024,'data':data}
    if len(json.dumps(envelope,ensure_ascii=False,allow_nan=False,separators=(',',':')).encode())>8192:raise ValueError('call_activity_too_large')
    return json.loads(raw)


def _validate_observation_v3(value):
    if isinstance(value,dict) and value.get('kind')=='observation_gap':
        if value!={'kind':'observation_gap','code':'observation_incomplete'}:raise ValueError('invalid_call_activity')
        return dict(value)
    return validate_activity(value) if isinstance(value,dict) and value.get('kind')=='activity' else validate_observation(value)


class ProgressBuffer:
    """Existing transient pending carrier: two ordered budgets, one latest progress."""
    def __init__(self):self.values=deque();self.budgets=0;self.activities=0
    def __bool__(self):return bool(self.values)
    def __len__(self):return len(self.values)
    def put(self,value,*,event=None):
        event=value if event is None else event
        budget=event.get('kind')=='budget'
        activity=event.get('kind')=='activity'
        if activity:
            if self.activities>=128:return False
            self.activities+=1
        if budget:
            if self.budgets>=2:return False
            self.budgets+=1
        elif not activity:
            self.values=deque((v,e) for v,e in self.values if e.get('kind') in ('budget','activity'))
        self.values.append((value,event));return True
    def pop(self):
        value,event=self.values.popleft()
        if event.get('kind')=='activity':self.activities-=1
        return value
    def clear(self):self.values.clear();self.activities=0


class _Scope:
    def __init__(self, principal, sink, cancel, deadline, version):
        self.identity = _identity(principal)
        self.sink, self.cancel, self.deadline = sink, cancel, deadline
        self.condition = threading.Condition()
        self.pending = ProgressBuffer()
        self.version = version
        self.last_progress = 0
        self.closed = False
        self.busy = False
        self.failure = False
        self.activity_count = 0
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    def live(self):
        return not self.closed and not (self.cancel and self.cancel.is_set()) and (self.deadline is None or time.monotonic() < self.deadline)

    @property
    def pending_count(self):
        with self.condition:
            return len(self.pending)

    def publish(self, event, principal):
        event = _validate_observation_v3(event) if self.version==3 and 'kind' in event else validate_observation(event) if 'kind' in event else validate_progress(event)
        with self.condition:
            if self.identity != _identity(principal) or not self.live():
                return False
            if event.get('kind')=='observation_gap':
                self.failure=True
                return True
            if event.get('kind')=='activity' and self.activity_count>=1024:
                self.failure=True
                return False
            if not self.pending.put(event):
                if event.get('kind')=='activity':self.failure=True
                return False
            if event.get('kind')=='activity':self.activity_count+=1
            self.condition.notify()
            return True

    def _run(self):
        while True:
            with self.condition:
                while not self.pending and not self.closed:
                    self.condition.wait()
                if self.closed:
                    return
                event = self.pending.pop()
                if self.version in (2,3) and event.get('kind')=='progress':
                    remaining=.1-(time.monotonic()-self.last_progress)
                    while remaining>0 and self.live():
                        self.condition.wait(remaining)
                        remaining=.1-(time.monotonic()-self.last_progress)
                    self.last_progress=time.monotonic()
                if not self.live():
                    continue
                self.busy = True
            try:
                self.sink(event)
            except Exception:
                self.failure = self.failure or 'kind' in event  # v1 observers remain neutral.
            finally:
                with self.condition:
                    self.busy = False
                    self.condition.notify_all()

    def flush(self, timeout=.2):
        end = time.monotonic() + timeout
        with self.condition:
            while (self.pending or self.busy) and not self.closed:
                remaining = end - time.monotonic()
                if remaining <= 0:
                    return False
                self.condition.wait(remaining)
            return not self.failure

    def close(self):
        flushed=self.flush(1 if self.version in (2,3) else .2)
        with self.condition:
            self.closed = True
            self.pending.clear()
            self.condition.notify_all()
        return flushed


@contextmanager
def call_progress_scope(principal, sink, *, cancel_event=None, deadline=None, version=1):
    """Trusted caller observer. A worker can observe only its current identity.

    Sinks run outside the RPC reader; a single pending event is coalesced under
    backpressure. A sink already executing may finish after closure; no new sink
    invocation starts for that closed scope.
    """
    if type(version) is not int or version not in (1,2,3):raise ValueError('unsupported_progress_version')
    identity = _identity(principal)
    worker = _worker.get()
    if identity is None or not callable(sink) or worker is not None and worker[0] != identity:
        raise ValueError('untrusted_progress_scope')
    if deadline is not None and (isinstance(deadline, bool) or not isinstance(deadline, (int, float)) or not math.isfinite(deadline)):
        raise ValueError('invalid_progress_deadline')
    parent = _active.get()
    deadlines = [d for d in (deadline, parent.deadline if parent else None) if d is not None]
    class Cancellation:
        def is_set(self):
            return bool(cancel_event and cancel_event.is_set()) or bool(parent and not parent.live())
    scope = _Scope(principal, sink, Cancellation(), min(deadlines) if deadlines else None, version)
    token = _active.set(scope)
    try:
        yield scope
    finally:
        flushed=scope.close()
        _active.reset(token)
        if version==2 and not flushed and sys.exc_info()[0] is None:raise ValueError('observation_flush_timeout')


class CallProgressService:
    supports_cancellation = True
    def __init__(self,*,version=1):self.version=version
    def invoke(self, payload, principal, *, cancel_event=None):
        scope = _active.get()
        try:
            event = _validate_observation_v3(payload) if self.version==3 else validate_observation(payload) if self.version==2 else validate_progress(payload)
        except (ValueError,TypeError):
            if self.version==3 and scope is not None and scope.identity==_identity(principal) and scope.live():scope.failure=True
            raise
        accepted = (self.version==1 or scope is not None and (scope.version==self.version or self.version==2 and scope.version==3)) and not (cancel_event and cancel_event.is_set()) and scope is not None and scope.publish(event, principal)
        return {'accepted': bool(accepted), **({'reason':('budget_limit' if scope is not None and scope.identity==_identity(principal) and scope.live() and not (cancel_event and cancel_event.is_set()) and event.get('kind')=='budget' and scope.pending.budgets>=2 else 'observation_rejected')} if self.version in (2,3) and not accepted else {})}


@contextmanager
def _worker_progress_request(principal, request_id):
    token = _worker.set((_identity(principal), request_id))
    try:
        yield
    finally:
        _worker.reset(token)


class ProcessProgressProxy:
    def __init__(self, send):
        self.send = send

    def invoke(self, payload, principal, *, cancel_event=None):
        event = validate_progress(payload)
        worker = _worker.get()
        if worker is None or worker[0] != _identity(principal) or cancel_event and cancel_event.is_set():
            return {'accepted': False}
        self.send({'type': 'progress', 'version': 1, 'request_id': worker[1], 'event': event})
        return {'accepted': True}
