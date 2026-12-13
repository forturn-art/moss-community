"""Standard bounded logs; also wraps an offline install command without a shell."""
import argparse
import atexit
import copy
import logging
from logging.handlers import RotatingFileHandler
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import threading
import traceback

MAX_BYTES = 10 * 1024 * 1024
BACKUPS = 2
MAX_RECORD = 4096
ROOT = Path(__file__).resolve().parents[2]
SECRET_NAME = re.compile(r'key|token|secret|password|credential|authorization|cookie', re.I)
PRIVATE_FIELD = re.compile(
    r'''(?i)((?:["']?)(?:[\w-]*(?:password|token|secret|api[_-]?key|authorization|cookie)|prompt|content|body|messages)(?:["']?)\s*[:=]\s*)("[^"\n]*"|'[^'\n]*'|[^\s,;]+)''')
SAFE_CODES = frozenset(('platform_source_roots_required', 'platform_source_root_invalid',
    'platform_source_identity_mismatch', 'platform_source_incomplete', 'memory_fixed_package_required',
    'memory_public_package_unavailable', 'service_not_ready', 'service_port_occupied',
    'request_cancelled', 'request_timeout', 'process_start_failed'))


def redact(text):
    text = str(text)
    for key, value in os.environ.items():
        if len(value) >= 6 and SECRET_NAME.search(key):
            text = text.replace(value, '[redacted]')
    text = re.sub(r'(?i)\bBearer\s+[^\s,;"\']+', 'Bearer [redacted]', text)
    text = re.sub(r'(https?://)[^/\s@]+@', r'\1[redacted]@', text)
    text = re.sub(r'\?[^\s"\']+', '?[query_redacted]', text)
    text = PRIVATE_FIELD.sub(lambda m: m[1] + '[redacted]', text)
    return text[:MAX_RECORD] + (' [record_limited]' if len(text) > MAX_RECORD else '')


class SafeFormatter(logging.Formatter):
    def formatException(self, info):
        kind, error, tb = info
        frames = traceback.extract_tb(tb)
        places = ' <- '.join(f'{Path(f.filename).name}:{f.lineno}:{f.name}' for f in frames[-8:])
        code = str(error) if str(error) in SAFE_CODES else 'unclassified_exception'
        errno = getattr(error, 'errno', None)
        return f'class={kind.__name__} code={code} errno={errno} at={places}'

    def format(self, record):
        record = copy.copy(record)
        record.exc_text = None
        return redact(super().format(record))


class PrivateRotatingFileHandler(RotatingFileHandler):
    def _open(self):
        return open(self.baseFilename, self.mode, encoding=self.encoding, errors=self.errors,
                    opener=lambda path, flags: os.open(path, flags | getattr(os, 'O_NOFOLLOW', 0), 0o600))

    def handleError(self, record):
        if not getattr(self, '_reported_failure', False):
            self._reported_failure = True
            print('log_write_failed; check log directory permissions/space', file=sys.__stderr__)


def file_handler(path, *, max_bytes=MAX_BYTES, backups=BACKUPS):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    # Private logs, including subsequently rotated files, inherit this mode.
    descriptor = os.open(path, os.O_CREAT | os.O_APPEND | os.O_WRONLY | getattr(os, 'O_NOFOLLOW', 0), 0o600)
    if hasattr(os, 'fchmod'): os.fchmod(descriptor, 0o600)
    os.close(descriptor)
    handler = PrivateRotatingFileHandler(path, maxBytes=max_bytes, backupCount=backups, encoding='utf-8')
    handler.setFormatter(SafeFormatter('%(asctime)s %(levelname)s %(name)s %(message)s'))
    return handler


class LogStream:
    """Bound partial writes; this is never used as a plugin protocol channel."""
    def __init__(self, logger, level):
        self.logger, self.level = logger, level
        self.pending = ''
        self.lock = threading.RLock()
        self.encoding = 'utf-8'

    def write(self, value):
        with self.lock:
            for part in str(value).splitlines(keepends=True):
                self.pending += part[:MAX_RECORD]
                if part.endswith(('\n', '\r')) or len(self.pending) >= MAX_RECORD:
                    self.logger.log(self.level, self.pending.rstrip())
                    self.pending = ''
        return len(value)

    def flush(self):
        with self.lock:
            if self.pending:
                self.logger.log(self.level, self.pending)
                self.pending = ''

    def isatty(self):
        return False


def log_directory():
    return Path(os.environ.get('DSH_LOG_DIR') or
                Path(os.environ.get('DSH_DATA_DIR') or ROOT / 'apps/server/data') / 'logs')


def configure(phase='runtime', *, capture=True):
    console = sys.__stderr__
    formatter = SafeFormatter('%(asctime)s %(levelname)s %(name)s %(message)s')
    if os.environ.get('DSH_LOG_STDOUT') == '1':
        handler = logging.StreamHandler(console)
    else:
        try:
            handler = file_handler(log_directory() / f'{phase}.log')
        except OSError as error:
            print(f'log_setup_failed class={type(error).__name__} errno={error.errno}; check DSH_LOG_DIR permissions/space', file=console)
            raise SystemExit(73) from None
    handler.setFormatter(formatter)
    logging.basicConfig(level=logging.INFO, handlers=[handler], force=True)
    logging.raiseExceptions = False
    for name in ('uvicorn', 'uvicorn.error', 'uvicorn.access'):
        logger = logging.getLogger(name); logger.handlers.clear(); logger.propagate = True
    if capture:
        sys.stdout = LogStream(logging.getLogger('stdout'), logging.INFO)
        sys.stderr = LogStream(logging.getLogger('stderr'), logging.ERROR)
        atexit.register(sys.stdout.flush); atexit.register(sys.stderr.flush)
    def exception(kind, value, tb):
        logging.getLogger(phase).critical('startup_or_runtime_failed', exc_info=(kind, value, tb))
    sys.excepthook = exception
    threading.excepthook = lambda args: exception(args.exc_type, args.exc_value, args.exc_traceback)
    logging.getLogger(phase).info('stage=%s log_ready', phase)
    return handler


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--phase', choices=('install', 'frontend'), default='install')
    parser.add_argument('command', nargs=argparse.REMAINDER)
    args = parser.parse_args()
    command = args.command[1:] if args.command[:1] == ['--'] else args.command
    if not command: parser.error('provide -- followed by the existing command')
    configure(args.phase, capture=False)
    logger = logging.getLogger(args.phase)
    logger.info('command_start executable=%s', Path(command[0]).name)
    try:
        child = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    except OSError:
        logger.exception('command_start_failed')
        return 127
    def forward(signum, frame):
        if child.poll() is None: child.send_signal(signum)
    for signum in (signal.SIGTERM, signal.SIGINT): signal.signal(signum, forward)
    try:
        for raw in iter(lambda: child.stdout.readline(MAX_RECORD), b''):
            text = redact(raw.decode('utf-8', errors='replace').rstrip())
            logger.info('%s', text)
            if sys.stdout.isatty(): print(text, flush=True)
        code = child.wait()
        logger.log(logging.INFO if code == 0 else logging.ERROR, 'command_exit exit=%s', code)
        return code if code >= 0 else 128 - code
    finally:
        child.stdout.close()
        if child.poll() is None:
            child.terminate()
            try: child.wait(timeout=5)
            except subprocess.TimeoutExpired: child.kill(); child.wait()


if __name__ == '__main__':
    raise SystemExit(main())
