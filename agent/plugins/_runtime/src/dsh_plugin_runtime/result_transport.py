"""Private v1 result fragments; no public result references or storage service."""
import base64
import hashlib
import json
import tempfile
import threading
import time
import uuid
from collections.abc import Mapping
from contextvars import ContextVar
from contextlib import contextmanager

CHUNK_BYTES = 256 * 1024
MAX_RESULT_BYTES = 64 * 1024**2
# Aggregate reserved transfer bytes per interpreter, across all receivers/senders.
_CAPACITY = MAX_RESULT_BYTES
_lock = threading.Lock()
_reserved = 0
_transport_cancel = ContextVar('private_result_cancel',default=None)


@contextmanager
def transport_cancellation(event):
    """Host-local scope only; event never enters protocol/business payload."""
    token=_transport_cancel.set(event)
    try:yield
    finally:_transport_cancel.reset(token)


def current_transport_cancel():
    return _transport_cancel.get()



def declared_result_bytes(metadata):
    hosting = metadata.get('hosting', {}) if isinstance(metadata, Mapping) else {}
    execution = hosting.get('execution', {}) if isinstance(hosting, Mapping) else {}
    value = execution.get('max_result_bytes') if isinstance(execution, Mapping) else None
    if value is not None and (type(value) is not int or not 1 <= value <= MAX_RESULT_BYTES):
        raise ValueError('invalid_result_budget')
    return value


def _reserve(size):
    global _reserved
    with _lock:
        if size > _CAPACITY - _reserved:
            raise ValueError('result_capacity')
        _reserved += size


def _release(size):
    global _reserved
    with _lock:
        _reserved -= size


def binding(frame):
    if frame.get('type') not in ('result', 'service_result', 'host_reply', 'reply') or frame.get('ok') is not True:
        raise ValueError('invalid_result_chunk')
    return {key: frame[key] for key in ('type', 'id', 'request_id', 'attempt') if key in frame}


def _small_scalar_bound(value):
    # Worst-case JSON escaping/UTF8 bytes; never allocate an unbounded encoding.
    kind = type(value)
    if kind is str:return 6 * len(value) + 2
    if value is None:return 4
    if kind is bool:return 5
    if kind is int and value.bit_length() <= 256:return 80
    if kind is float:return 40
    return None


def _small_flat_json(value, cap):
    # Capture at most 64 entries, then validate and encode that private snapshot.
    # Never re-read a mutable source after approving its allocation bound.
    kind = type(value)
    if kind not in (dict, list, tuple) or len(value) > 64:return None
    captured = []
    for index, item in enumerate(value.items() if kind is dict else value):
        if index >= 64:return None
        captured.append(item)
    bound = 2
    limit = min(cap, 65536)
    for item in captured:
        if kind is dict:
            key, item = item
            key_bound = _small_scalar_bound(key)
            if key_bound is None:return None
            bound += key_bound + 3
        item_bound = _small_scalar_bound(item)
        if item_bound is None:return None
        bound += item_bound + 1
        if bound > limit:return None
    if bound > limit:return None
    return dict(captured) if kind is dict else captured



def _small_tree_json(value, cap):
    # Only bounded exact builtins enter C encoding; snapshot every mutable node.
    remaining = 512
    bound = 0
    limit = min(cap, 65536)
    path = set()
    fallback = object()

    def capture(item, depth):
        nonlocal remaining, bound
        remaining -= 1
        if remaining < 0:return fallback
        kind = type(item)
        if kind not in (dict, list, tuple):
            size = _small_scalar_bound(item)
            if size is None:return fallback
            bound += size
            return item if bound <= limit else fallback
        if depth >= 8 or id(item) in path or len(item) > remaining:return fallback
        bound += 2
        if bound > limit:return fallback
        path.add(id(item))
        try:
            result = {} if kind is dict else []
            for entry in item.items() if kind is dict else item:
                bound += 1  # conservative comma, including the first entry
                if kind is dict:
                    key, entry = entry
                    remaining -= 1
                    size = _small_scalar_bound(key)
                    if remaining < 0 or size is None:return fallback
                    bound += size + 3  # colon plus possible numeric-key quotes
                if bound > limit:return fallback
                child = capture(entry, depth + 1)
                if child is fallback:return fallback
                if kind is dict:result[key] = child
                else:result.append(child)
            return result
        finally:path.remove(id(item))

    snapshot = capture(value, 0)
    return None if snapshot is fallback else snapshot


def _json_chunks(value, cap, seen=None):
    """Bound string escaping/UTF8 allocations; iterencode alone does not."""
    seen=set() if seen is None else seen
    if isinstance(value,str):
        if len(value)>cap:raise ValueError('result_too_large')
        yield b'"'
        for at in range(0,len(value),16384):
            yield json.dumps(value[at:at+16384],ensure_ascii=False)[1:-1].encode('utf-8')
        yield b'"'
    elif isinstance(value,(dict,list,tuple)):
        snapshot = _small_flat_json(value, cap)
        if snapshot is None:snapshot = _small_tree_json(value, cap)
        if snapshot is not None:
            yield json.dumps(snapshot, ensure_ascii=False, allow_nan=False, separators=(',', ':')).encode('utf-8')
            return
        identity=id(value)
        if identity in seen:raise ValueError('invalid_result_json')
        seen.add(identity)
        try:
            is_dict=isinstance(value,dict)
            yield b'{' if is_dict else b'['
            for index,item in enumerate(value.items() if is_dict else value):
                if index:yield b','
                if is_dict:
                    key,item=item
                    if not isinstance(key,str):
                        if key is None:key='null'
                        elif isinstance(key,bool):key='true' if key else 'false'
                        elif isinstance(key,(int,float)):key=json.dumps(key,allow_nan=False)
                        else:raise ValueError('invalid_result_json')
                    yield from _json_chunks(key,cap,seen)
                    yield b':'
                yield from _json_chunks(item,cap,seen)
            yield b'}' if is_dict else b']'
        finally:seen.remove(identity)
    else:
        yield json.dumps(value,allow_nan=False,separators=(',',':')).encode('utf-8')


def _spool_chunks(value, cap, deadline, cancel):
    """Keep original per-piece guards, batch only bounded spool/hash writes."""
    pending = bytearray()
    size = 0
    for raw in _json_chunks(value, cap):
        if cancel is not None and cancel.is_set():raise ValueError('request_cancelled')
        if deadline is not None and time.monotonic() >= deadline:raise ValueError('request_timeout')
        if len(raw) > cap - size:raise ValueError('result_too_large')
        size += len(raw)
        if len(pending) + len(raw) > 65536:
            if pending:
                yield bytes(pending)
                pending.clear()
            if len(raw) >= 65536:
                for at in range(0, len(raw), 65536):
                    if cancel is not None and cancel.is_set():raise ValueError('request_cancelled')
                    if deadline is not None and time.monotonic() >= deadline:raise ValueError('request_timeout')
                    yield raw[at:at + 65536]
                continue
        pending.extend(raw)
    if pending:yield bytes(pending)


def frames(value, budget, physical_limit, *, deadline=None, cancel=None):
    """Reserve actual encoded bytes before every spool growth; drain each yield."""
    size=reserved=0
    cap=budget if budget is not None else physical_limit-1
    controlled=value.get('type') in ('result','service_result','host_reply','reply')
    try:
        with tempfile.TemporaryFile(mode='w+b') as spool:
            digest=hashlib.sha256()
            for raw in _spool_chunks(value,cap,deadline,cancel):
                if controlled:
                    _reserve(len(raw));reserved+=len(raw)
                size+=len(raw)
                spool.write(raw);digest.update(raw)
            spool.seek(0)
            if size+1<=physical_limit:
                yield value
                return
            bound=binding(value)
            message=uuid.uuid4().hex
            common={'type':'result_chunk','version':1,'message':message,'binding':bound}
            yield {**common,'phase':'begin','total':size,'sha256':digest.hexdigest()}
            seq=0
            while raw:=spool.read(CHUNK_BYTES):
                if cancel is not None and cancel.is_set():raise ValueError('request_cancelled')
                if deadline is not None and time.monotonic()>=deadline:raise ValueError('request_timeout')
                yield {**common,'phase':'data','seq':seq,'data':base64.b64encode(raw).decode('ascii')}
                seq+=1
            spool.close()
            if reserved:_release(reserved);reserved=0
            yield {**common,'phase':'end','seq':seq}
    finally:
        if reserved:_release(reserved)


class Receiver:
    """One active transfer on one existing reader; policy resolves trusted cap."""
    def __init__(self, policy, *, recover=False):
        self.policy = policy
        self.recover = recover
        self.state = None
        self.rejected = None

    @property
    def reserved_bytes(self):
        return self.state['total'] if self.state else 0

    def close(self):
        state, self.state = self.state, None
        if state:
            try:state['spool'].close()
            finally:_release(state['total'])

    def accept(self, frame, deadline, cancel=None):
        if frame.get('type')=='result_chunk' and frame.get('phase')=='abort':
            return self._accept(frame,deadline,cancel)
        if self.rejected:
            state=self.rejected
            if (time.monotonic()>=deadline or frame.get('type')!='result_chunk'
                    or frame.get('message')!=state['message'] or frame.get('binding')!=state['binding']
                    or state['remaining']<=0):
                self.rejected=None
                raise ValueError('invalid_result_chunk')
            state['remaining']-=1
            if frame.get('phase')=='end':
                self.rejected=None
                return self._failure(state['binding'])
            return None
        try:
            return self._accept(frame, deadline, cancel)
        except BaseException as exc:
            self.close()
            bound=frame.get('binding')
            cap=self.policy(bound) if isinstance(bound,dict) else None
            if (self.recover and isinstance(exc,ValueError) and str(exc)=='invalid_result_chunk'
                    and frame.get('type')=='result_chunk' and type(cap) is int and cap>0
                    and isinstance(frame.get('message'),str) and len(frame['message'])==32):
                if frame.get('phase')=='end':return self._failure(bound)
                self.rejected={'binding':bound,'message':frame['message'],'remaining':(cap+CHUNK_BYTES-1)//CHUNK_BYTES+2}
                return None
            raise

    @staticmethod
    def _failure(bound):
        return {**bound,'ok':False,'error':'result_transfer_failed','code':'native_request_failed'}

    def _accept(self, frame, deadline, cancel):
        if frame.get('type') != 'result_chunk':
            if self.state:raise ValueError('invalid_result_chunk')
            return frame
        if frame.get('phase') == 'abort':
            state=self.state
            if (not state or set(frame)!={'type','version','message','binding','phase','seq','reason'}
                    or type(frame.get('version')) is not int or frame['version']!=1
                    or frame.get('message')!=state['message'] or frame.get('binding')!=state['binding']
                    or type(frame.get('seq')) is not int or frame['seq']!=state['seq']
                    or frame.get('reason') not in ('request_timeout','request_cancelled','result_transfer_failed')
                    or time.monotonic()>=state['cleanup_deadline']):
                raise ValueError('invalid_result_chunk')
            self.close()
            return self._failure(state['binding'])
        if cancel is not None and cancel.is_set():raise ValueError('request_cancelled')
        if time.monotonic() >= deadline:raise ValueError('request_timeout')
        common = {'type', 'version', 'message', 'binding', 'phase'}
        phase = frame.get('phase')
        extra = {'begin': {'total', 'sha256'}, 'data': {'seq', 'data'}, 'end': {'seq'}}.get(phase)
        if (extra is None or set(frame) != common | extra or type(frame.get('version')) is not int
                or frame['version'] != 1 or not isinstance(frame.get('message'), str)
                or len(frame['message']) != 32 or any(c not in '0123456789abcdef' for c in frame['message'])
                or not isinstance(frame.get('binding'), dict)):
            raise ValueError('invalid_result_chunk')
        cap = self.policy(frame['binding'])
        if type(cap) is not int or not 1 <= cap <= MAX_RESULT_BYTES:
            raise ValueError('invalid_result_chunk')
        if phase == 'begin':
            if (self.state or type(frame['total']) is not int or not 0 < frame['total'] <= cap
                    or not isinstance(frame['sha256'], str) or len(frame['sha256']) != 64
                    or any(c not in '0123456789abcdef' for c in frame['sha256'])):
                raise ValueError('invalid_result_chunk')
            _reserve(frame['total'])
            try:
                self.state = {**frame, 'spool': tempfile.TemporaryFile(mode='w+b'), 'seq': 0,
                              'size': 0, 'digest': hashlib.sha256(), 'cleanup_deadline':deadline+5}
            except BaseException:
                _release(frame['total'])
                raise
            return None
        state = self.state
        if (not state or frame['message'] != state['message'] or frame['binding'] != state['binding']
                or type(frame.get('seq')) is not int or frame['seq'] != state['seq']):
            raise ValueError('invalid_result_chunk')
        if phase == 'data':
            text = frame['data']
            if not isinstance(text, str) or len(text) > 4 * ((CHUNK_BYTES + 2) // 3):
                raise ValueError('invalid_result_chunk')
            try:
                raw = base64.b64decode(text, validate=True)
            except (ValueError, UnicodeError):
                raise ValueError('invalid_result_chunk') from None
            if len(raw) != min(CHUNK_BYTES,state['total']-state['size']):
                raise ValueError('invalid_result_chunk')
            state['spool'].write(raw)
            state['digest'].update(raw)
            state['size'] += len(raw)
            state['seq'] += 1
            return None
        if state['size'] != state['total'] or state['digest'].hexdigest() != state['sha256']:
            raise ValueError('invalid_result_chunk')
        state['spool'].seek(0)
        def pairs(rows):
            out = {}
            for key, value in rows:
                if key in out:raise ValueError('invalid_result_chunk')
                out[key] = value
            return out
        def invalid(_):raise ValueError('invalid_result_chunk')
        value = json.load(state['spool'], object_pairs_hook=pairs, parse_constant=invalid)
        if not isinstance(value, dict) or binding(value) != state['binding']:
            raise ValueError('invalid_result_chunk')
        self.close()
        return value
