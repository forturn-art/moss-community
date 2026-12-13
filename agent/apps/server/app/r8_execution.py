"""R8 trusted input consumer; not an execution endpoint or Linux sandbox.

Execution stays disabled until safe bounded output retrieval and whole-tree stop
are verified. Snapshots and their sole budget/cleanup remain with file access.
"""
from contextlib import contextmanager
from dataclasses import dataclass
import math
from pathlib import Path
import re
import time
from dsh_plugin_runtime.host import require_principal

MAX_INPUT_BYTES = 8 * 1024 * 1024
MAX_SCRIPT_BYTES = 16 * 1024
MAX_RUN_SECONDS = 60
_SHA256 = re.compile(r'[0-9a-f]{64}\Z')


def _check(cancel_event, deadline):
    if cancel_event is not None and cancel_event.is_set():
        raise ValueError('request_cancelled')
    if time.monotonic() >= deadline:
        raise ValueError('request_timeout')


def _identity(value, file_ref):
    if (not isinstance(value, dict) or value.get('file_ref') != file_ref
            or type(value.get('version')) is not int or value['version'] < 1
            or type(value.get('total_bytes')) is not int
            or not 0 <= value['total_bytes'] <= MAX_INPUT_BYTES
            or not isinstance(value.get('sha256'), str) or not _SHA256.fullmatch(value['sha256'])
            or not isinstance(value.get('name'), str)
            or not value['name'] or len(value['name']) > 240
            or any(c in value['name'] for c in ('/', '\\', '\x00'))
            or Path(value['name']).suffix.lower() not in ('.txt', '.csv')):
        raise ValueError('r8_invalid_input')
    return tuple(value[key] for key in ('file_ref', 'version', 'sha256', 'total_bytes', 'name'))


@dataclass(frozen=True)
class R8Input:
    """Root-only local snapshot. Never serialize path into client/model replies.

    check re-reads live authority and version; it does not stop a process. A
    future verified engine must check while running and before accepting output,
    and stop its whole tree on failure.
    """
    file_ref: str
    version: int
    sha256: str
    size_bytes: int
    name: str
    path: Path
    script: str
    deadline: float
    check: object


class R8InputConsumer:
    def __init__(self, file_access):
        if (not callable(getattr(file_access, 'invoke', None))
                or not callable(getattr(file_access, 'snapshot', None))):
            raise ValueError('r8_file_access_unavailable')
        self.files = file_access

    @contextmanager
    def open(self, principal, *, file_ref, expected_version, expected_sha256,
             script, cancel_event=None, deadline=None):
        """Freeze one selected CSV/text reference; identity comes from the host.

        Accepts no caller directories, owners, environment, network policy,
        resource limits or confirmation flags. File snapshots keep quota cleanup.
        """
        principal = require_principal(principal)
        if (not isinstance(file_ref, str) or not file_ref or len(file_ref) > 200
                or type(expected_version) is not int or expected_version < 1
                or not isinstance(expected_sha256, str) or not _SHA256.fullmatch(expected_sha256)
                or not isinstance(script, str) or not script.strip() or '\x00' in script):
            raise ValueError('r8_invalid_request')
        try:
            if len(script.encode('utf-8')) > MAX_SCRIPT_BYTES:
                raise ValueError('r8_script_too_large')
        except UnicodeError:
            raise ValueError('r8_invalid_request') from None
        if deadline is not None and (isinstance(deadline, bool)
                or not isinstance(deadline, (int, float)) or not math.isfinite(deadline)):
            raise ValueError('invalid_deadline')
        end = min(deadline, time.monotonic() + MAX_RUN_SECONDS) if deadline is not None else time.monotonic() + MAX_RUN_SECONDS
        expected = None
        closed = False

        def current():
            if closed:
                raise ValueError('r8_input_closed')
            _check(cancel_event, end)
            value = self.files.invoke({'action':'describe', 'file_ref':file_ref}, principal,
                                     cancel_event=cancel_event, deadline=end)
            identity = _identity(value, file_ref)
            if identity[1:3] != (expected_version, expected_sha256) or expected is not None and identity != expected:
                raise ValueError('file_changed')
            _check(cancel_event, end)
            return identity

        expected = current()
        try:
            with self.files.snapshot(file_ref, principal, cancel_event=cancel_event, deadline=end) as snapshot:
                if _identity(snapshot, file_ref) != expected:
                    raise ValueError('file_changed')
                current()
                yield R8Input(*expected[:3], expected[3], expected[4], Path(snapshot['path']), script, end, current)
        finally:
            closed = True
