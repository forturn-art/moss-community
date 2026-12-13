"""Bounded public-call metadata, never a durable audit or internal-call inventory."""
from collections import deque
from contextvars import ContextVar
from datetime import datetime, timedelta, timezone
from copy import deepcopy
import threading
import time
import uuid

active_plugin = ContextVar('dsh_active_plugin', default=None)
active_call_id = ContextVar('dsh_active_call_id', default=None)
active_attempt = ContextVar('dsh_active_attempt', default=1)
caller_origin = ContextVar('dsh_caller_origin', default=None)
active_usage_kind = ContextVar('dsh_active_usage_kind', default='business')



def http_usage_kind(headers, permissions):
    """Resolve explicit public HTTP classification without granting business access.

    Headers implement getlist so duplicate markers cannot silently pick a value.
    Callers restore scoped context themselves; payload fields never classify calls.
    """
    kinds = headers.getlist('x-dsh-usage-kind') if headers is not None else []
    kind = kinds[0] if kinds else 'business'
    if len(kinds) > 1 or kind not in ('business', 'test'):
        raise ValueError('invalid_usage_kind')
    if kind == 'test' and not ({'platform:admin', 'tenant:admin'} & set(permissions or [])):
        raise PermissionError('forbidden')
    return kind


def _date(value):
    if value is None:
        return None
    if not isinstance(value, str) or len(value) > 64:
        raise ValueError('invalid_time_range')
    try:
        parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
    except ValueError:
        raise ValueError('invalid_time_range') from None
    if parsed.tzinfo is None:
        raise ValueError('timezone_required')
    return parsed.astimezone(timezone.utc)


def resolve_usage_range(params):
    if set(params) - {'period', 'since', 'until'}:
        raise ValueError('invalid_time_range')
    period = params.get('period', 'window')
    if period not in {'window', '24h', '7d', '30d'}:
        raise ValueError('invalid_time_range')
    if period != 'window' and ('since' in params or 'until' in params):
        raise ValueError('conflicting_time_range')
    until = datetime.now(timezone.utc)
    if period != 'window':
        hours = {'24h': 24, '7d': 168, '30d': 720}[period]
        return dict(period=period, since=(until-timedelta(hours=hours)).isoformat(), until=until.isoformat())
    since, end = _date(params.get('since')), _date(params.get('until'))
    if since and end and since > end:
        raise ValueError('reversed_time_range')
    return dict(period='custom' if since or end else 'window',
                since=since.isoformat() if since else None, until=end.isoformat() if end else None)


def observation(usage_kind=None, call_id=None, attempt=1):
    kind = active_usage_kind.get() if usage_kind is None else usage_kind
    if kind not in {'business', 'test'} or type(attempt) is not int or attempt < 1 or attempt > 100:
        raise ValueError('invalid_call_observation')
    if call_id is None:
        if attempt != 1:
            raise ValueError('retry_requires_call_id')
        call_id = str(uuid.uuid4())
    else:
        try:
            if not isinstance(call_id, str):
                raise ValueError()
            call_id = str(uuid.UUID(call_id))
        except (ValueError, AttributeError):
            raise ValueError('invalid_call_id') from None
    return kind, call_id, attempt


class UsageWindow:
    def __init__(self, limit=3000):
        self.rows = deque(maxlen=limit)
        self.lock = threading.RLock()
        self.evicted = 0
        self.started_at = datetime.now(timezone.utc).isoformat()

    def record(self, plugin_id, operation, principal, origin, started, result=None, error=None,
               version=None, fingerprint=None, *, execution_instance_id=None, usage_kind=None, call_id=None, attempt=1):
        if not getattr(principal, 'account_id', None) or not getattr(principal, 'tenant_id', None):
            return
        kind, logical_id, attempt = observation(usage_kind, call_id, attempt)
        method = None
        if isinstance(result, dict):
            meta = result.get('meta')
            if isinstance(meta, dict) and isinstance(meta.get('engine'), str):
                method = meta['engine'][:64]
        receipt = result.get('meta', {}).get('configuration_receipt') if isinstance(result, dict) and isinstance(result.get('meta'), dict) else None
        row = dict(id=uuid.uuid4().hex, plugin_id=plugin_id, operation=operation,
                   tenant_id=principal.tenant_id, account_id=principal.account_id,
                   caller=origin or 'unidentified', method=method, loaded_version=version, loaded_sha256=fingerprint,
                   execution_instance_id=execution_instance_id,
                   ok=error is None and isinstance(result, dict) and result.get('ok') is True,
                   elapsed_ms=round((time.monotonic()-started)*1000, 2),
                   time=datetime.now(timezone.utc).isoformat(),
                   category='retry' if attempt > 1 else kind, base_category=kind,
                   call_id=logical_id, attempt=attempt, consumer_verified=False)
        if isinstance(receipt, dict) and receipt.get('service') == 'platform.plugin.settings.v1' and type(receipt.get('revision')) is int and receipt['revision'] >= 0:
            row.update(configuration_revision=receipt['revision'], configuration_source='tenant' if receipt.get('configured') else 'platform_defaults', consumer_verified=row['ok'])
        with self.lock:
            if len(self.rows) == self.rows.maxlen:
                self.evicted += 1
            self.rows.append(row)

    def snapshot(self, principal, plugin_id=None, *, since=None, until=None):
        start, end = _date(since), _date(until)
        if start and end and start > end:
            raise ValueError('reversed_time_range')
        with self.lock:
            truncated = self.evicted > 0
            rows = [deepcopy(r) for r in self.rows if r['tenant_id'] == principal.tenant_id
                    and r['account_id'] == principal.account_id
                    and (not plugin_id or r['plugin_id'] == plugin_id)
                    and (not start or _date(r['time']) >= start)
                    and (not end or _date(r['time']) <= end)]
        attempts = {kind: sum(r['category'] == kind for r in rows) for kind in ('business', 'test', 'retry')}
        groups = {}
        for row in rows:
            if row['base_category'] == 'business':
                groups.setdefault((row['plugin_id'], row['operation'], row['call_id']), []).append(row)
        business = []
        for group in groups.values():
            last = deepcopy(max(group, key=lambda r: (r['attempt'], r['time'])))
            last.update(category='business', retry_count=sum(r['attempt'] > 1 for r in group),
                        elapsed_ms=round(sum(r['elapsed_ms'] for r in group), 2))
            business.append(last)
        business.sort(key=lambda r: r['time'])
        success = sum(r['ok'] for r in business)
        callers, methods = {}, {}
        for row in business:
            callers[row['caller']] = callers.get(row['caller'], 0)+1
            key = row['method'] or 'unidentified'
            methods[key] = methods.get(key, 0)+1
        def distribution(values):
            return [dict(id=k, count=v) for k, v in sorted(values.items(), key=lambda x: (-x[1], x[0]))]
        return dict(schema_version=2, started_at=self.started_at, coverage='public_host_call_only',
                    persistence='bounded_process_window', truncated=truncated, limit=self.rows.maxlen,
                    total=len(business), success=success, failed=len(business)-success, attempts=attempts,
                    average_ms=round(sum(r['elapsed_ms'] for r in business)/len(business), 2) if business else None,
                    last_call_at=business[-1]['time'] if business else None,
                    callers=distribution(callers), methods=distribution(methods),
                    range=dict(since=start.isoformat() if start else None, until=end.isoformat() if end else None),
                    records=rows[-100:][::-1], business_records=business[-100:][::-1],
                    records_limit=100, records_truncated=len(rows) > 100,
                    retry_coverage='explicit_attempt_metadata_only', business_verified=False)
