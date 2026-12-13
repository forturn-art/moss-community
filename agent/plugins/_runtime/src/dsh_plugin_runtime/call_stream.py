"""Transient HTTP-consumer event adapter; no HTTP framework or stored task state."""
import asyncio
from contextvars import copy_context
import threading
import time
import json
from dsh_plugin_sdk import MessageDescriptor, normalize_message_code
from .call_progress import ProgressBuffer, call_progress_scope
from .execution_scope import execution_scope


def _stream_presentation(value):
    """Bounded plain display projection; caller alone proves the actual owner."""
    if type(value) is not dict or set(value)-{'code','message_descriptor'}:return {}
    try:
        if len(json.dumps(value,ensure_ascii=False).encode('utf-8'))>65536:return {}
        out={}
        code=normalize_message_code(value.get('code'))
        if code is not None:out['code']=code
        if 'message_descriptor' in value:
            try:out['message_descriptor']=MessageDescriptor.from_dict(value['message_descriptor']).to_dict()
            except (ValueError,TypeError):pass
        return out
    except (ValueError,TypeError,UnicodeError,RecursionError):return {}


def call_event_stream(invoke, principal, *, cancel_event=None, deadline=None, heartbeat_seconds=15, version=2,
                      exception_metadata=None):
    """Invoke a trusted local closure(cancel_event=...) and yield NDJSON event dicts.

    The HTTP owner encodes/yields these dicts. Closing this iterator signals the
    same cancellation event. v1 measurements require business-side conversion.
    Optional exception_metadata(error) must be bound to the actual provider by the caller.
    """
    context=copy_context()
    async def events():
        if not callable(invoke) or type(heartbeat_seconds) not in (int,float) or not 0<heartbeat_seconds<=60:
            raise ValueError('invalid_stream_observer')
        stop=threading.Event();pending=ProgressBuffer();lock=threading.Lock()
        terminal=[];observation_gap=[];done=threading.Event()
        class Cancellation:
            def is_set(self):return stop.is_set() or bool(cancel_event and cancel_event.is_set()) or deadline is not None and time.monotonic()>=deadline
        cancel=Cancellation()
        def sink(event):
            if 'kind' not in event:return
            with lock:
                if not cancel.is_set() and not pending.put(event):raise ValueError('observation_budget_limit')
        def work():
            try:
                with execution_scope(deadline=deadline,cancel_event=cancel), call_progress_scope(principal,sink,cancel_event=cancel,deadline=deadline,version=version) as scope:
                    result=invoke(cancel_event=cancel)
                    if not scope.flush(1):
                        if version==3:observation_gap.append(True)
                        else:raise ValueError('observation_flush_timeout')
                terminal.append({'type':'result','data':result})
            except Exception as exc:
                metadata={}
                if callable(exception_metadata) and not cancel.is_set():
                    try:metadata=_stream_presentation(exception_metadata(exc))
                    except Exception:pass
                if cancel.is_set():metadata={}
                terminal.append({'type':'error','detail':str(exc),**metadata})
            finally:done.set()
        worker=threading.Thread(target=lambda:context.run(work),daemon=True);worker.start()
        sequence=0
        last=time.monotonic()
        try:
            while True:
                if cancel.is_set():
                    if not stop.is_set() and deadline is not None and time.monotonic()>=deadline:
                        yield {'type':'error','detail':'request_timeout'}
                    return
                with lock:event=pending.pop() if pending else None
                if event is not None:
                    if event['kind']=='activity':
                        sequence+=1
                        yield {'type':'activity','sequence':sequence,'data':event['data']}
                    else:
                        yield {'type':'budget','data':event['data']} if event['kind']=='budget' else {'type':'progress','pct':event['pct'],'label':event['label']}
                    last=time.monotonic();continue
                if done.is_set():
                    if observation_gap:yield {'type':'observation_gap','code':'observation_incomplete'}
                    yield terminal[0];return
                if time.monotonic()-last>=heartbeat_seconds:
                    yield {'type':'heartbeat'};last=time.monotonic()
                await asyncio.sleep(.01)
        finally:
            stop.set()
            with lock:pending.clear()
            # The existing worker/provider cancellation contract owns bounded cleanup.
            # Never block an HTTP disconnect on a noncooperative business callback.
    return events()
