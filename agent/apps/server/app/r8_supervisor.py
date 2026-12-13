"""Fixed trusted PID1 program for the existing nonprivileged R8 container.

Only this supervisor owns the host-facing stdout. User stdout is a separate,
bounded pipe. Export occurs after every other process is killed and reaped.
No extra capabilities, root UID, host mounts or network are required.
"""
import base64
import ctypes
import hashlib
import json
import os
from pathlib import Path
import selectors
import signal
import stat
import subprocess
import sys
import time

MAX_OUTPUT = 16 * 1024 * 1024
MAX_LOG = 64 * 1024


def collect_output(root):
    root = Path(root)
    if root.is_symlink() or not root.is_dir():
        raise ValueError('invalid_output_root')
    directory = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        names = sorted(os.listdir(directory))
        if len(names) > 16:
            raise ValueError('too_many_outputs')
        result = []
        total = 0
        for name in names:
            if (not name or len(name.encode('utf-8')) > 240 or name in ('.', '..')
                    or any(c in name for c in ('/', '\\', '\x00'))
                    or any(ord(c) < 32 for c in name)):
                raise ValueError('invalid_output_name')
            info = os.stat(name, dir_fd=directory, follow_symlinks=False)
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                raise ValueError('unsafe_output_type')
            total += info.st_size
            if total > MAX_OUTPUT:
                raise ValueError('output_limit')
            fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
            with os.fdopen(fd, 'rb') as stream:
                before = os.fstat(stream.fileno())
                if (before.st_dev, before.st_ino) != (info.st_dev, info.st_ino):
                    raise ValueError('output_changed')
                data = stream.read(info.st_size + 1)
                after = os.fstat(stream.fileno())
                identity = lambda item: (item.st_dev, item.st_ino, item.st_size, item.st_mtime_ns, item.st_ctime_ns)
                if len(data) != info.st_size or identity(before) != identity(after):
                    raise ValueError('output_changed')
            result.append({'name':name, 'size_bytes':len(data),
                           'sha256':hashlib.sha256(data).hexdigest(),
                           'content_base64':base64.b64encode(data).decode('ascii')})
        return result
    finally:
        os.close(directory)


def _other_pids():
    return [int(name) for name in os.listdir('/proc') if name.isdigit() and int(name) != 1]


def _stop_children():
    end = time.monotonic() + 3
    while True:
        for pid in _other_pids():
            try:os.kill(pid, signal.SIGKILL)
            except ProcessLookupError:pass
        while True:
            try:
                pid, _ = os.waitpid(-1, os.WNOHANG)
                if pid == 0:break
            except ChildProcessError:break
        if not _other_pids():return
        if time.monotonic() >= end:
            raise RuntimeError('process_tree_not_stopped')
        time.sleep(.01)


def supervise(script, seconds):
    if os.getpid() != 1 or os.getuid() != 65534 or not 0 < seconds <= 60:
        raise RuntimeError('invalid_supervisor_context')
    libc = ctypes.CDLL(None, use_errno=True)
    if libc.prctl(4, 0, 0, 0, 0) != 0 or libc.prctl(3, 0, 0, 0, 0) != 0:
        raise RuntimeError('supervisor_not_protected')
    flags = dict(line.split(':', 1) for line in Path('/proc/self/status').read_text().splitlines() if ':' in line)
    if int(flags['CapEff'].strip(), 16) != 0:
        raise RuntimeError('unexpected_capabilities')
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
    logs = bytearray()
    child = None
    failure = None
    exit_code = None
    try:
        child = subprocess.Popen([sys.executable, '-I', '-c', script], stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, close_fds=True,
            start_new_session=True, cwd='/out', env={'PATH':'/usr/local/bin:/usr/bin:/bin','LANG':'C.UTF-8','HOME':'/tmp'})
        os.set_blocking(child.stdout.fileno(), False)
        end = time.monotonic() + seconds
        with selectors.DefaultSelector() as selector:
            selector.register(child.stdout, selectors.EVENT_READ)
            while child.poll() is None:
                if time.monotonic() >= end:
                    failure = 'request_timeout';break
                for key, _ in selector.select(.02):
                    data = os.read(key.fd, 4096)
                    if not data:
                        selector.unregister(key.fileobj);continue
                    if len(logs) + len(data) > MAX_LOG:
                        failure = 'log_limit';break
                    logs.extend(data)
                if failure:break
            exit_code = child.poll()
    finally:
        _stop_children()
    # Once every untrusted writer is gone, drain the remaining bounded log pipe.
    if child is not None:
        while True:
            data = os.read(child.stdout.fileno(), 4096)
            if not data:break
            if len(logs) + len(data) > MAX_LOG:
                failure = 'log_limit';break
            logs.extend(data)
        child.stdout.close()
    if not failure and exit_code != 0:
        failure = 'script_failed'
    files = collect_output('/out') if not failure else []
    return {'protocol':'r8-supervisor-v1', 'ok':failure is None, 'error':failure,
            'exit_code':exit_code, 'tree_stopped':True, 'files':files,
            'log_base64':base64.b64encode(logs).decode('ascii')}


if __name__ == '__main__':
    try:
        script = base64.b64decode(sys.argv[1], validate=True).decode('utf-8')
        if len(script.encode('utf-8')) > 16384:raise ValueError('script_limit')
        result = supervise(script, float(sys.argv[2]))
    except BaseException as exc:
        result = {'protocol':'r8-supervisor-v1', 'ok':False,
                  'error':str(exc) if type(exc) in (ValueError, RuntimeError) else 'supervisor_failed',
                  'files':[]}
    sys.stdout.write(json.dumps(result, ensure_ascii=True))
    sys.stdout.flush()
