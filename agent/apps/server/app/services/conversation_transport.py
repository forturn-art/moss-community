"""ASGI streaming and admission finalization; no business orchestration."""
import asyncio
import json
import logging
import queue
import re
import threading
import time
from contextvars import copy_context
from fastapi.responses import StreamingResponse

_TURN_FINALIZER_TASKS = set()


class _TurnTailTiming:
    """One content-free server log after producer/turn cleanup; never a public event."""
    def __init__(self, clock=time.monotonic):
        self._clock = clock
        self.started = clock()
        self.run_id = None
        self.pending = None
        self.elapsed = {}
        self.success = {}
        self._emitted = False
        self._lock = threading.Lock()

    def bind_run(self, run_id):
        if isinstance(run_id, str) and re.fullmatch(r'[A-Za-z0-9_.:-]{1,200}', run_id):
            self.run_id = run_id

    def mark(self, phase, success=True):
        if phase not in self.elapsed:
            self.elapsed[phase] = max(0, int((self._clock() - self.started) * 1000))
            self.success[phase] = success is True

    def queued(self):
        phase, self.pending = self.pending, None
        if phase in ('output', 'answer', 'done'):
            self.mark(phase + '_enqueued')

    def emit(self):
        with self._lock:
            if self._emitted or self.run_id is None:
                return
            self._emitted = True
        try:
            logging.getLogger('uvicorn.error').info('conversation_tail_timing %s', json.dumps({
                'run_id': self.run_id, 'elapsed_ms': self.elapsed, 'success': self.success}))
        except Exception:
            # Measurement cannot replace or interrupt the original cleanup result.
            pass



class _AdmissionStreamingResponse(StreamingResponse):
    """Always finish admission cleanup, including ASGI send errors and cancellation."""
    def __init__(self, content, *args, turn_finalizer, durable_native=False, tail_timing=None, **kwargs):
        self._tail_timing = tail_timing
        self._native_producer = None
        self._native_disconnected = threading.Event()
        self._native_queue = queue.Queue() if durable_native else None
        if durable_native:
            original = content
            sentinel = object()
            def produce():
                succeeded = False
                try:
                    for item in original:
                        if not self._native_disconnected.is_set():
                            self._native_queue.put((True, item))
                            if self._tail_timing is not None:
                                self._tail_timing.queued()
                    succeeded = True
                except BaseException as error:
                    if not self._native_disconnected.is_set():
                        self._native_queue.put((False, error))
                    else:
                        logging.getLogger(__name__).exception('native response producer failed')
                finally:
                    if self._tail_timing is not None:
                        self._tail_timing.mark('producer_finished', succeeded)
                    self._native_queue.put((True, sentinel))
            def consume():
                # Starting at first body consumption preserves the existing
                # no-work guarantee when response headers cannot be sent.
                self._native_producer = threading.Thread(
                    target=copy_context().run, args=(produce,),
                    name='native-response-producer', daemon=True)
                self._native_producer.start()
                try:
                    while True:
                        ok, item = self._native_queue.get()
                        if item is sentinel:
                            return
                        if not ok:
                            raise item
                        yield item
                finally:
                    self._native_disconnected.set()
            content = consume()
        super().__init__(content, *args, **kwargs)
        self.turn_finalizer = turn_finalizer
        if durable_native and self.background is not None:
            self.background.add_task(self._finish_response)

    def _finish_response(self):
        self._native_disconnected.set()
        if self._native_producer is not None and self._native_producer.ident is not None:
            # The same original generator owns durable events and the assistant
            # write. Never release admission while it still finalizes that turn.
            self._native_producer.join()
        if self._native_queue is not None:
            while True:
                try:
                    self._native_queue.get_nowait()
                except queue.Empty:
                    break
        succeeded = False
        try:
            self.turn_finalizer()
            succeeded = True
        finally:
            if self._tail_timing is not None:
                self._tail_timing.mark('response_finalizer_finished', succeeded)
                self._tail_timing.emit()

    async def __call__(self, scope, receive, send):
        try:
            await super().__call__(scope, receive, send)
        finally:
            task = asyncio.create_task(asyncio.to_thread(self._finish_response))
            _TURN_FINALIZER_TASKS.add(task)
            def finished(done):
                _TURN_FINALIZER_TASKS.discard(done)
                if not done.cancelled():
                    try:
                        error = done.exception()
                    except Exception:
                        error = None
                    if error:
                        logging.getLogger(__name__).error("conversation turn cleanup failed: %s", error)
            task.add_done_callback(finished)
            try:
                await asyncio.shield(task)
            except asyncio.CancelledError:
                # The strongly-referenced task continues cleanup after ASGI cancellation.
                raise
            except Exception:
                logging.getLogger(__name__).exception("conversation turn cleanup failed")

