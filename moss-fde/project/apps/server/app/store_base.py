"""Store 共享基础设施：锁、连接、事务、审计与通用工具。

从 store.py 拆分（2026-11-11）。store.py 保留为聚合入口，外部引用不变。
"""
from __future__ import annotations

import json
import base64
import binascii
import os
import sqlite3
import secrets
import threading
import uuid
import weakref
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path

# 共享 SQLite 锁：所有 store 用同一把锁串行化 execute，避免多线程并发访问同一连接触发
# sqlite3.InterfaceError / OperationalError: cannot commit（决定账 #22 健壮性）。
_DB_LOCK = threading.RLock()
_CONFIRMATION_LOCKS = weakref.WeakValueDictionary()


def _confirmation_lock(db_path, cid):
    key = (str(Path(db_path).resolve()), cid)
    with _DB_LOCK:
        lock = _CONFIRMATION_LOCKS.get(key)
        if lock is None:
            lock = threading.RLock()
            _CONFIRMATION_LOCKS[key] = lock
        return lock

_DB_LOCAL = threading.local()


@contextmanager
def _authority_read(check):
    """Bound lock waits while a private writer rechecks current authority.

    A legacy shared-connection writer may hold _DB_LOCK waiting for this
    transaction. A bounded read failure lets the private writer roll back,
    releasing SQLite before retry; it never substitutes cached permissions.
    """
    import time
    previous = getattr(_DB_LOCAL, 'authority_read_deadline', None)
    deadline = time.monotonic() + .1
    _DB_LOCAL.authority_read_deadline = min(previous, deadline) if previous else deadline
    try:
        yield check
    finally:
        _DB_LOCAL.authority_read_deadline = previous


@contextmanager
def _store_read_lock(lock):
    import time
    deadline = getattr(_DB_LOCAL, 'authority_read_deadline', None)
    if deadline is None:
        with lock:
            yield
        return
    if not lock.acquire(timeout=max(0, deadline - time.monotonic())):
        from dsh_plugin_runtime.background_tasks import AuthorityReadBusy
        raise AuthorityReadBusy()
    try:
        yield
    finally:
        lock.release()


def _db_exec(conn, sql, params=()):
    """持锁执行并返回原 cursor；共享连接读取须用 _db_fetchone/_db_fetchall。"""
    # A purge owns a private connection for its complete transaction. It does
    # not share cursors or connection state, and must bypass the shared-connection
    # mutex while another writer waits on SQLite's transaction lock.
    if getattr(_DB_LOCAL, "private_transaction_id", None) == id(conn):
        return conn.execute(sql, params)
    with _store_read_lock(_DB_LOCK):
        return conn.execute(sql, params)

def _db_read(conn, sql, params=(), *, many=False):
    """Consume and close a shared-connection query under one bounded lock."""
    def consume():
        cursor = conn.execute(sql, params)
        try:
            return cursor.fetchall() if many else cursor.fetchone()
        finally:
            cursor.close()
    # Preserve the private transaction's lock ordering while a shared writer waits.
    if getattr(_DB_LOCAL, "private_transaction_id", None) == id(conn):
        return consume()
    with _store_read_lock(_DB_LOCK):
        return consume()


def _db_fetchone(conn, sql, params=()):
    return _db_read(conn, sql, params)


def _db_fetchall(conn, sql, params=()):
    return _db_read(conn, sql, params, many=True)



from .models import (
    Capability,
    CapabilityInstance,
    CapabilitySpec,
    CapabilityVersion,
    Resource,
    ResourceQueryRecord,
    ResourceSpec,
    ResourceVersion,
    RunRecord,
    Task,
    TaskRunRecord,
    TaskSpec,
    now_iso,
)

# 数据目录可被 DSH_DATA_DIR 覆盖：生产实例指向独立目录，与开发数据物理隔离（决定账 #33 环境分离）
_DATA_ROOT = Path(os.environ.get("DSH_DATA_DIR") or (Path(__file__).resolve().parent.parent / "data"))
DB_PATH = _DATA_ROOT / "capabilities.db"
DATA_DIR = DB_PATH.parent
FILES_DIR = DATA_DIR / "files"

# —— 资源查询记录容量护栏（2026-09-18）：查询日志只留必要摘要，防 output/input 无限膨胀 ——
_QR_MAX_ITEMS = 50    # 列表最多保留条数（前端只展示前 8 条 + total）
_QR_MAX_STR = 2000    # 单个字符串最大字符数


def bound_json(obj, depth: int = 0):
    """递归裁剪 JSON 体积：长列表截前 N 条、长字符串截前 M 字，保持合法 JSON。

    前端查询记录只读 total + items[0:8]，裁剪后仍可正常展示，且把 894KB 级 output 压到 ~几 KB。
    """
    if depth > 10 or obj is None:
        return obj
    if isinstance(obj, dict):
        return {k: bound_json(v, depth + 1) for k, v in obj.items()}
    if isinstance(obj, list):
        return [bound_json(x, depth + 1) for x in obj[:_QR_MAX_ITEMS]]
    if isinstance(obj, str) and len(obj) > _QR_MAX_STR:
        return obj[:_QR_MAX_STR] + "…[截断]"
    return obj


def file_disk_path(fid: str, name: str) -> Path:
    """上传文件磁盘路径：{fid}_{原名}（避免重名覆盖）。上传 / 下载 / 附件解析共用此约定。"""
    return FILES_DIR / f"{fid}_{name}"

FORMAL = "formal"      # 正式（运行线执行它）
PENDING = "pending"    # 待发布（演化线改动待人工确认）
PERSONAL = "personal"  # 个人尝试（§29，不进正式线）


def _today_bj() -> str:
    """北京时间今天（YYYY-MM-DD）。到期判定用业务本地日，不用 UTC（避免 8 小时边界误判）。

    到期卸载在 list_all 的 SQL 里用 substr(expires_at,1,10) < today 判定（当天仍有效）。
    """
    from datetime import datetime, timedelta, timezone

    return (datetime.now(timezone.utc) + timedelta(hours=8)).date().isoformat()


def _is_expired(expires_at: str | None) -> bool:
    """是否已过期：expires_at 为「最后有效日」，过期 = 截止日 < 今天（当天仍有效）。空 = 永久有效。"""
    if not expires_at:
        return False
    return str(expires_at).strip()[:10] < _today_bj()


def _derive_status(archived: bool, mount: str, expires_at: str | None) -> tuple[str, str | None]:
    """平台可用性（决定账 #58 拆耦）：只判定到期/归档，mount 是个人选择不属于平台状态。

    优先级：到期 > 手动归档。返回 (status, offline_reason)。
    mount 不参与——mount=none 表示个人不选，不等于平台下架。
    """
    if _is_expired(expires_at):
        return "offline", "expired"
    if archived:
        return "offline", "manual"
    return "active", None


@contextmanager
def _audit_transaction(db_path):
    """One short private connection; no original Store lock is inherited."""
    connection = sqlite3.connect(db_path, timeout=0.25)
    try:
        with connection:
            yield connection
    finally:
        connection.close()


def _asset_version_reference(connection, kind, identifier):
    # Public response models omit the row primary key. Read it from this same
    # private snapshot, rather than confusing a display number with identity.
    table, foreign_key, order = {
        'capability': ('capability_version', 'capability_id', 'version_no DESC,minor_no DESC'),
        'resource': ('resource_version', 'resource_id', 'version_no DESC'),
    }[kind]
    row = connection.execute(f'SELECT id FROM {table} WHERE {foreign_key}=? AND status=? ORDER BY {order} LIMIT 1',
                             (identifier, FORMAL)).fetchone()
    return 'version:' + row['id'] if row else 'none'


def _asset_transition_audited(store, identifier, operation, *, actor, resolve_account, expected, kind, major=False):
    """Trusted platform version transition and its fact share the original DB transaction."""
    from copy import copy
    from .security_audit import init_outbox, queue_event
    from dsh_plugin_runtime.background_tasks import AuthorityReadBusy
    if not callable(resolve_account) or operation not in ('publish', 'rollback') or kind not in ('capability', 'resource'):
        raise ValueError('audit_identity_resolver_required')

    def current_actor():
        try:
            with _authority_read(resolve_account):
                fresh = resolve_account(actor.get('account_id', ''))
        except AuthorityReadBusy:
            raise sqlite3.OperationalError('audit_authority_busy') from None
        if (not fresh or fresh.get('disabled') or fresh.get('status') == 'disabled' or
                (fresh.get('account_id'), fresh.get('tenant_id')) !=
                (actor.get('account_id'), actor.get('tenant_id')) or
                'platform:admin' not in fresh.get('permissions', [])):
            raise PermissionError('asset_management_permission_changed')
        return fresh

    with _audit_transaction(store.db_path) as connection:
        init_outbox(connection)
        connection.row_factory = sqlite3.Row
        connection.execute('BEGIN IMMEDIATE')
        previous = getattr(_DB_LOCAL, 'private_transaction_id', None)
        _DB_LOCAL.private_transaction_id = id(connection)
        try:
            view = copy(store)
            view._conn = connection
            view._lock = threading.RLock()
            current_actor()
            current = view.get(identifier)
            if current is None:
                return {'asset': None, 'changed': False, 'event_id': None, 'operation_id': None}
            if expected is None or current.model_dump() != expected.model_dump():
                raise ValueError('security_change_conflict')
            before = _asset_version_reference(connection, kind, identifier)
            result = (view._publish_transition(identifier, major=major) if kind == 'capability' and operation == 'publish'
                      else getattr(view, '_' + operation + '_transition')(identifier))
            after = _asset_version_reference(connection, kind, identifier)
            fresh = current_actor()
            if before == after:
                return {'asset': result, 'changed': False, 'event_id': None, 'operation_id': None}
            operation_id = secrets.token_hex(16)
            event = {'category': 'asset', 'action': 'asset.' + kind + ('_published' if operation == 'publish' else '_rolled_back'),
                     'object_id': identifier, 'operation_id': operation_id,
                     'before_version': before, 'after_version': after,
                     'phase': 'finished', 'outcome': 'success'}
            if kind == 'resource':
                event['plugin'] = current.plugin
            event_id = queue_event(connection, event, fresh)
            return {'asset': result, 'changed': True, 'event_id': event_id, 'operation_id': operation_id}
        finally:
            _DB_LOCAL.private_transaction_id = previous




# —— 原文件中散落在类之间的模块级定义 ——
from .library_sizes import parse_size_bytes as _parse_size_bytes


def compute_next_run(schedule: dict) -> str | None:
    """调度下一次运行时间（§13）：按「北京时间 UTC+8」解释 at/day/weekday，存储为 UTC ISO。

    - daily/weekly/monthly：计算下一到期时间（周一=0..周日=6；月末日 clamp 到当月最后一天，不静默改 28）。
    - once：按 date + at 返回具体一次性触发时间（非 null）；date 缺省用今天。
    - event：无固定时间，返回 None。
    """
    import calendar
    from datetime import datetime, timedelta, timezone

    BJ = timezone(timedelta(hours=8))
    UTC = timezone.utc
    t = schedule.get("type", "once")
    at = str(schedule.get("at", "09:00") or "09:00")
    try:
        parts = at.split(":")
        hh = int(parts[0])
        mm = int(parts[1]) if len(parts) > 1 else 0
    except Exception:
        hh, mm = 9, 0
    now = datetime.now(BJ)

    def iso_utc(dt):
        return dt.astimezone(UTC).isoformat()

    if t == "weekdays":
        candidate = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
        if candidate <= now:
            candidate += timedelta(days=1)
        while candidate.weekday() >= 5:
            candidate += timedelta(days=1)
        return iso_utc(candidate)

    if t == "event":
        return None

    if t == "once":
        date = schedule.get("date")
        if not date:
            return None  # 一次性计划必须有具体日期，无日期则无法计算（交由前端必填）
        try:
            d = datetime.fromisoformat(str(date))
            if d.tzinfo is None:
                d = d.replace(tzinfo=BJ)
            else:
                d = d.astimezone(BJ)
        except Exception:
            return None
        return iso_utc(d.replace(hour=hh, minute=mm, second=0, microsecond=0))

    today = now.replace(hour=0, minute=0, second=0, microsecond=0)
    if t == "daily":
        todays = today + timedelta(hours=hh, minutes=mm)
        cand = todays if todays > now else todays + timedelta(days=1)
        return iso_utc(cand)

    if t == "weekly":
        wd = schedule.get("weekday")
        if wd is None or wd == "" or int(wd) < 0:
            # 未指定星期：按「下次 at」（近似）——下一天同 at
            todays = today + timedelta(hours=hh, minutes=mm)
            cand = todays if todays > now else today + timedelta(days=1, hours=hh, minutes=mm)
            return iso_utc(cand)
        wd = int(wd) % 7  # 0=周一 .. 6=周日
        delta = (wd - now.weekday()) % 7
        cand = today + timedelta(days=delta, hours=hh, minutes=mm)
        if cand <= now:
            cand += timedelta(days=7)
        return iso_utc(cand)

    if t == "monthly":
        day = int(schedule.get("day", 1) or 1)
        y, m = now.year, now.month
        last = calendar.monthrange(y, m)[1]
        d = min(max(day, 1), last)
        cand = datetime(y, m, d, hh, mm, 0, tzinfo=BJ)
        if cand <= now:
            m += 1
            if m > 12:
                y += 1
                m = 1
            last = calendar.monthrange(y, m)[1]
            d = min(max(day, 1), last)
            cand = datetime(y, m, d, hh, mm, 0, tzinfo=BJ)
        return iso_utc(cand)

    return None


from .file_lifecycle import FileLifecycle


_PROFILE_UNSET = object()




# 导出本模块定义的全部符号（含下划线开头的共享工具），
# 使 `from ..store_base import *` 与 `from .store_base import *` 都能取到。
def _exported_names():
    import sys as _sys
    mod = _sys.modules[__name__]
    stdlib = {'json','base64','binascii','os','sqlite3','secrets','threading','uuid','weakref',
              'contextmanager','datetime','timedelta','timezone','Path'}
    return sorted(n for n in vars(mod)
                  if not n.startswith('__') and n not in stdlib)

__all__ = _exported_names()
