"""Purpose-scoped multipart admission; business quota stays in the original handler.

Intake parser spills after one MiB; the shared slots bound concurrent spools.
Limits bound shared-root parse buffers and request bytes, not
persistent tenant quota or ZIP inflation. Ordinary uploads use FastAPI unchanged.
"""
import asyncio
import errno
import fcntl
import os
import stat
from pathlib import Path
from collections.abc import Callable

from fastapi import HTTPException
from fastapi.routing import APIRoute
from python_multipart.exceptions import MultipartParseError
from starlette.concurrency import run_in_threadpool
from starlette.formparsers import MultiPartException, MultiPartParser, parse_options_header
from starlette.requests import ClientDisconnect

from .service_providers.source_files import MAX_TABULAR_BYTES as MAX_SOURCE_BYTES


class _ParseLimit(MultiPartException):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


class _IntakeParser(MultiPartParser):
    spool_max_size = 1024 * 1024
    max_context_field_bytes = 128
    context_fields = {b'conversation_id', b'terminal_id'}

    def __init__(self, headers, stream):
        super().__init__(headers, stream, max_files=1, max_fields=2,
                         max_part_size=self.max_context_field_bytes)
        self.file_bytes = 0
        self.header_bytes = 0
        self.complete = False
        self.context_field_names = set()
        self.file_field_seen = False

    def on_headers_finished(self):
        _, options = parse_options_header(self._current_part.content_disposition)
        name = options.get(b'name')
        if name == b'file':
            if b'filename' not in options or self.file_field_seen:
                raise _ParseLimit('Excel上传需要且仅能包含一个file文件')
            self.file_field_seen = True
        elif name in self.context_fields:
            if b'filename' in options or name in self.context_field_names:
                raise _ParseLimit('Excel上传上下文字段无效或重复')
            self.context_field_names.add(name)
        else:
            raise _ParseLimit('Excel上传字段无效')
        super().on_headers_finished()

    def on_part_data(self, data, start, end):
        if self._current_part.file is None:
            part_size = len(self._current_part.data) + end-start
            if part_size > self.max_context_field_bytes:
                raise _ParseLimit('上传上下文字段超过允许大小', 413)
        else:
            self.file_bytes += end-start
            if self.file_bytes > MAX_SOURCE_BYTES:
                raise _ParseLimit('单个文件超过1GB（1024MiB），请缩小文件后重试', 413)
        super().on_part_data(data, start, end)

    def _header_limit(self, amount):
        self.header_bytes += amount
        if self.header_bytes > 8*1024:
            raise _ParseLimit('上传文件头过大', 413)

    def on_header_field(self, data, start, end):
        self._header_limit(end-start)
        super().on_header_field(data, start, end)

    def on_header_value(self, data, start, end):
        self._header_limit(end-start)
        super().on_header_value(data, start, end)

    def on_end(self):
        self.complete = True


async def _bounded_stream(request):
    count = 0
    async for chunk in request.stream():
        count += len(chunk)
        if count > MAX_SOURCE_BYTES+64*1024:
            raise _ParseLimit('Excel上传请求超过允许大小', 413)
        # Bound parser callback queues even if the ASGI server supplies a large chunk.
        for offset in range(0, len(chunk), 64*1024):
            yield chunk[offset:offset+64*1024]


class _SharedPermit:
    """Stable slot inode, per-request FD. Process exit releases the OS lock."""
    def __init__(self, fd):
        self.fd = fd

    def close(self):
        fd, self.fd = self.fd, None
        if fd is not None:
            os.close(fd)


def _try_shared_slot(root, slots):
    root = Path(root)
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    directory = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        for number in range(slots):
            fd = os.open(f'slot-{number}.lock', os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW,
                         0o600, dir_fd=directory)
            try:
                if not stat.S_ISREG(os.fstat(fd).st_mode):
                    raise OSError(errno.EINVAL, 'upload slot must be a regular file')
                try:
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except OSError as exc:
                    if exc.errno not in (errno.EAGAIN, errno.EWOULDBLOCK):
                        raise
                else:
                    permit = _SharedPermit(fd)
                    fd = None
                    return permit
            finally:
                if fd is not None:
                    os.close(fd)
        return None
    finally:
        os.close(directory)


async def _acquire_shared(root, slots, deadline):
    loop = asyncio.get_running_loop()
    while loop.time() < deadline:
        try:
            permit = _try_shared_slot(root, slots)
        except OSError as exc:
            raise HTTPException(503, 'Excel上传接收暂不可用，请稍后重试') from exc
        if permit is not None:
            return permit
        await asyncio.sleep(min(0.025, max(0, deadline-loop.time())))
    raise HTTPException(429, 'Excel上传繁忙，请稍后重试')


def bounded_upload_route(get_current_account: Callable, *, get_admission_root: Callable,
                         concurrent_uploads=4,
                         admission_wait=2.0, request_timeout=120.0):
    """Local semaphore plus shared-root slots, held through handler/save/close."""
    if concurrent_uploads < 1:
        raise ValueError("concurrent_uploads must be positive")
    admission = asyncio.Semaphore(concurrent_uploads)

    class IntakeUploadRoute(APIRoute):
        def get_route_handler(self):
            original = super().get_route_handler()

            async def handle(request):
                if request.query_params.get('purpose') != 'excel-intake':
                    return await original(request)
                # FastAPI normally consumes multipart before dependency evaluation.
                await run_in_threadpool(get_current_account, request.headers.get('authorization'))
                try:
                    deadline = asyncio.get_running_loop().time() + admission_wait
                    await asyncio.wait_for(admission.acquire(), admission_wait)
                except TimeoutError:
                    raise HTTPException(429, 'Excel上传繁忙，请稍后重试') from None
                form = None
                parser = None
                shared = None
                try:
                    # Resolve the trusted managed root once, after authentication.
                    shared = await _acquire_shared(get_admission_root(), concurrent_uploads, deadline)
                    async with asyncio.timeout(request_timeout):
                        mime, options = parse_options_header(request.headers.get('content-type'))
                        boundary = options.get(b'boundary', b'')
                        if mime != b'multipart/form-data' or not 1 <= len(boundary) <= 70:
                            raise _ParseLimit('上传请求的文件边界无效')
                        if any(c < 32 or c > 126 for c in boundary):
                            raise _ParseLimit('上传请求的文件边界无效')
                        parser = _IntakeParser(request.headers, _bounded_stream(request))
                        form = await parser.parse()
                        expected_items = 1 + len(parser.context_field_names)
                        if (not parser.complete or not parser.file_field_seen
                                or len(form.multi_items()) != expected_items):
                            raise _ParseLimit('上传未完成或包含无效字段，请重新上传')
                        request._form = form
                        return await original(request)
                except MultiPartException as exc:
                    # Starlette wraps parser FormParserError instances as a generic
                    # MultiPartException, which would otherwise hide the size limit.
                    cause = exc.__cause__
                    if isinstance(cause, MultipartParseError) and 'header size exceeded' in str(cause).lower():
                        raise HTTPException(413, '上传文件头过大') from exc
                    raise HTTPException(getattr(exc, 'status', 400), exc.message) from exc
                except MultipartParseError as exc:
                    status = 413 if 'header size' in str(exc).lower() else 400
                    raise HTTPException(status, '上传文件头过大' if status == 413 else '上传格式无效，请重新上传') from exc
                except ClientDisconnect:
                    raise HTTPException(400, '上传连接已中断，请重新上传') from None
                except TimeoutError:
                    raise HTTPException(408, 'Excel上传超时，请重新上传') from None
                finally:
                    # The original FastAPI handler may also close it; close is idempotent.
                    try:
                        if form is not None:
                            await form.close()
                    finally:
                        try:
                            if parser is not None:
                                for buffer in parser._files_to_close_on_error:
                                    buffer.close()
                        finally:
                            try:
                                if shared is not None:
                                    shared.close()
                            finally:
                                admission.release()

            return handle

    return IntakeUploadRoute
