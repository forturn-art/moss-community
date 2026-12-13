"""`LLMUsageStore`：从 store.py 拆分（2026-11-11），行为未变。"""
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
from ..store_base import *  # noqa: F401,F403
from ..store_base import _DB_LOCK  # noqa: F401
from ..file_lifecycle import FileLifecycle  # noqa: F401 基类

class LLMUsageStore:
    """LLM API 调用计量（决定账 §8/§22.3 运行事实 + 集中 API 注册中心「调用情况」）。

    可信宿主调用事实长期保留，费用投影在同一事务内更新；仅 platform:admin 聚合读取。
    """

    _MAX_ROWS = 5000  # 旧统计页窗口；不裁剪长期事实或破坏 attempt 去重

    def __init__(self, db_path: Path | str = DB_PATH):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False, isolation_level=None)
        self._conn.row_factory = sqlite3.Row
        _db_exec(self._conn, "CREATE TABLE IF NOT EXISTS llm_usage ("
                             "id TEXT PRIMARY KEY, consumer TEXT NOT NULL, model TEXT NOT NULL, "
                             "created_at TEXT NOT NULL, duration_ms INTEGER NOT NULL, ok INTEGER NOT NULL, "
                             "tokens INTEGER NOT NULL DEFAULT 0, tenant TEXT NOT NULL DEFAULT '', "
                             "account TEXT NOT NULL DEFAULT '', receipt_json TEXT NOT NULL DEFAULT '')")
        # 兼容旧库：补齐 token / 租户 / 账号列
        for _ddl in (
            "ALTER TABLE llm_usage ADD COLUMN tokens INTEGER NOT NULL DEFAULT 0",
            "ALTER TABLE llm_usage ADD COLUMN tenant TEXT NOT NULL DEFAULT ''",
            "ALTER TABLE llm_usage ADD COLUMN account TEXT NOT NULL DEFAULT ''",
            "ALTER TABLE llm_usage ADD COLUMN receipt_json TEXT NOT NULL DEFAULT ''",
        ):
            try:
                _db_exec(self._conn, _ddl)
            except Exception:
                pass
        self._conn.commit()
        from ..model_costs import ModelCostStore
        self._costs = ModelCostStore(self.db_path)
        self._costs.backfill()
        _db_exec(self._conn, "CREATE INDEX IF NOT EXISTS llm_usage_time ON llm_usage(created_at)")
        _db_exec(self._conn, "CREATE INDEX IF NOT EXISTS llm_usage_identity_time ON llm_usage(tenant,account,created_at)")
        from ..security_audit import init_outbox
        init_outbox(self._conn)

    @staticmethod
    def _model_audit_event(measurement, tenant, account):
        """Project a new host terminal fact, never a request body or cost receipt."""
        outcomes = {'ok': 'success', 'failed': 'failed', 'cancelled': 'cancelled', 'timeout': 'failed'}
        if (not measurement or measurement.get('status') not in outcomes
                or not tenant or not account):
            return None
        import hashlib

        def reference(value):
            return (value if len(value) <= 160 and value[0].isascii() and value[0].isalnum() and not value.startswith('model-ref:')
                    else 'model-ref:' + hashlib.sha256(value.encode()).hexdigest())

        attempt_id = measurement['attempt_id']
        key = json.dumps([tenant, account, attempt_id], ensure_ascii=True, separators=(',', ':'))
        event = {'event_id': 'model:' + hashlib.sha256(key.encode()).hexdigest(),
                 'category': 'model', 'action': 'model.call_finished',
                 'object_id': reference(attempt_id), 'operation_id': reference(attempt_id),
                 'phase': 'finished', 'outcome': outcomes[measurement['status']]}
        for source, target in (('conversation_id', 'conversation'), ('run_id', 'request_id'),
                               ('parent_span_id', 'parent_id'), ('tool', 'tool')):
            if measurement.get(source):
                event[target] = reference(measurement[source])
        if measurement['status'] == 'timeout':
            event['reason_code'] = 'unavailable'
        return event

    @staticmethod
    def _merge_usage(previous, incoming):
        """Fill missing provider fields; never replace conflicting known facts."""
        result = dict(previous or {})
        conflict = False
        for key, value in (incoming or {}).items():
            if key not in result or result[key] is None:
                result[key] = value
            elif isinstance(result[key], dict) and isinstance(value, dict):
                result[key], nested = LLMUsageStore._merge_usage(result[key], value)
                conflict |= nested
            elif value is not None and result[key] != value:
                conflict = True
        return result or None, conflict

    def record(self, consumer: str, model: str, duration_ms: int, ok: bool,
               tokens: int = 0, tenant: str = "", account: str = "", *, routing=None, usage=None, attempt=None) -> None:
        from ..host_model_service import public_model_receipt, public_model_usage
        from ..model_observation import measured_total, safe_attempt
        measurement = safe_attempt(attempt)
        safe_usage = public_model_usage(usage)
        total = measured_total(safe_usage)
        receipt = public_model_receipt(routing) if ok or measurement is not None else None
        facts = {'model_routing': receipt, 'usage': safe_usage}
        if measurement is not None:
            facts['measurement'] = {**measurement, 'total_tokens': total, 'usage_source': 'provider_reported' if total is not None else 'unknown'}
        count_keys = {'prompt_tokens', 'completion_tokens', 'total_tokens', 'input_tokens', 'output_tokens',
                      'prompt_cache_hit_tokens', 'prompt_cache_miss_tokens', 'cached_tokens', 'reasoning_tokens',
                      'cache_creation_input_tokens'}
        invalid_usage = isinstance(usage, dict) and usage.get('invalid_counts') is True
        if isinstance(usage, dict):
            values = [value for key, value in usage.items() if key in count_keys]
            for key in ('prompt_tokens_details', 'input_tokens_details', 'completion_tokens_details', 'output_tokens_details', 'details'):
                if isinstance(usage.get(key), dict):
                    values.extend(value for name, value in usage[key].items() if name in ('cached_tokens', 'reasoning_tokens', 'cache_write_tokens'))
            invalid_usage |= any(value is not None and (type(value) is not int or not 0 <= value <= 10**12) for value in values)
        if invalid_usage:
            facts.setdefault('measurement', {})['fact_invalid'] = True
        receipt_json = json.dumps(facts, ensure_ascii=False) if receipt is not None or measurement is not None else ''
        record_id = measurement['attempt_id'] if measurement is not None else str(uuid.uuid4())
        with _DB_LOCK:
            self._conn.execute('BEGIN IMMEDIATE')
            try:
                old = self._conn.execute('SELECT * FROM llm_usage WHERE id=?', (record_id,)).fetchone()
                if old is not None:
                    try:
                        previous = json.loads(old['receipt_json']) if old['receipt_json'] else {}
                        if not isinstance(previous, dict) or any(previous.get(k) is not None and not isinstance(previous[k], dict) for k in ('measurement', 'model_routing', 'usage')):
                            raise ValueError('invalid historical receipt')
                    except (ValueError, TypeError):
                        self._conn.rollback()
                        return
                    prior_attempt = previous.get('measurement') or {}
                    incoming_attempt = facts.get('measurement') or {}
                    prior_route = previous.get('model_routing') or {}
                    incoming_route = facts.get('model_routing') or {}
                    identity_conflict = (old['tenant'] != (tenant or '') or old['account'] != (account or '')
                        or old['consumer'] != (consumer or 'llm') or old['model'] != (model or '')
                        or prior_attempt.get('run_id') != incoming_attempt.get('run_id'))
                    for key in ('started_at', 'conversation_id'):
                        identity_conflict |= (prior_attempt.get(key) is not None and incoming_attempt.get(key) is not None
                                              and prior_attempt[key] != incoming_attempt[key])
                    for key in ('connection_id', 'provider', 'resolved_model', 'requested_model', 'connection_source'):
                        identity_conflict |= (prior_route.get(key) is not None and incoming_route.get(key) is not None
                                              and prior_route[key] != incoming_route[key])
                    if identity_conflict:
                        self._conn.rollback()
                        return
                    merged, conflict = self._merge_usage(previous.get('usage'), safe_usage)
                    total = measured_total(merged)
                    merged_route = {**incoming_route, **{k: v for k, v in prior_route.items() if v is not None}}
                    if incoming_route.get('runtime_confirmed') is True:
                        merged_route['runtime_confirmed'] = True
                    facts = {'usage': merged, 'model_routing': merged_route or None,
                             'measurement': {**incoming_attempt, **prior_attempt, 'total_tokens': total,
                                             'usage_source': 'provider_reported' if total is not None else 'unknown'}}
                    if invalid_usage or prior_attempt.get('fact_invalid'):
                        facts['measurement']['fact_invalid'] = True
                    if conflict or prior_attempt.get('fact_conflict'):
                        facts['measurement']['fact_conflict'] = True
                    self._conn.execute('UPDATE llm_usage SET duration_ms=?,ok=?,tokens=?,receipt_json=? WHERE id=?',
                                       (max(old['duration_ms'], int(duration_ms or 0)), int(bool(old['ok']) or ok),
                                        total if total is not None else old['tokens'], json.dumps(facts, ensure_ascii=False), record_id))
                else:
                    self._conn.execute('INSERT INTO llm_usage '
                        '(id,consumer,model,created_at,duration_ms,ok,tokens,tenant,account,receipt_json) VALUES (?,?,?,?,?,?,?,?,?,?)',
                        (record_id, consumer or 'llm', model or '', now_iso(), int(duration_ms or 0), int(ok),
                         total if total is not None else int(tokens or 0), tenant or '', account or '', receipt_json))
                accepted = self._conn.execute('SELECT * FROM llm_usage WHERE id=?', (record_id,)).fetchone()
                self._costs.project(self._conn, accepted)
                if old is None:
                    audit_event = self._model_audit_event(measurement, tenant, account)
                    if audit_event is not None:
                        from ..security_audit import queue_event
                        queue_event(self._conn, audit_event, {'tenant_id': tenant, 'account_id': account})
                self._conn.commit()
            except BaseException:
                self._conn.rollback()
                raise

    def run_usage(self, run_id: str, tenant: str, account: str) -> dict:
        from ..model_observation import read_run_usage
        return read_run_usage(lambda sql, params: _db_exec(self._conn, sql, params), run_id, tenant, account)

    def receipts(self, tenant: str, account: str | None = None) -> list[dict]:
        if not isinstance(tenant, str) or not tenant: return []
        clause = "tenant=? AND receipt_json<>''"
        args = [tenant]
        if account is not None:
            if not account: return []
            clause += " AND account=?"; args.append(account)
        rows = _db_exec(self._conn, "SELECT * FROM llm_usage WHERE "+clause+" ORDER BY created_at DESC, rowid DESC LIMIT 20", args).fetchall()
        result = []
        for row in rows:
            try: receipt = json.loads(row['receipt_json'])
            except (ValueError, TypeError): continue
            from ..host_model_service import public_model_receipt, public_model_usage
            if not isinstance(receipt, dict): continue
            routing = public_model_receipt(receipt.get('model_routing'))
            if routing is None: continue
            measurement = receipt.get('measurement')
            state = measurement.get('status') if isinstance(measurement, dict) else None
            if not isinstance(state, str) or state not in {'ok', 'failed', 'cancelled', 'timeout'}:
                state = 'ok' if row['ok'] else 'failed'
            result.append({'id': row['id'], 'consumer': row['consumer'], 'created_at': row['created_at'],
                           'status': state, 'elapsed_ms': row['duration_ms'],
                           'model_routing': routing, 'usage': public_model_usage(receipt.get('usage'))})
        return result

    def stats(self) -> dict:
        from ..host_model_service import public_model_usage
        from ..model_observation import measured_total
        rows = _db_exec(self._conn, "SELECT * FROM (SELECT rowid AS sequence,* FROM llm_usage ORDER BY created_at DESC,rowid DESC LIMIT ?) ORDER BY created_at,sequence", (self._MAX_ROWS,)).fetchall()
        total = len(rows)
        ok = sum(1 for r in rows if r["ok"])
        durs = [r["duration_ms"] for r in rows]
        toks = [r["tokens"] for r in rows]
        consumers: dict[str, int] = {}
        models: dict[str, dict] = {}
        measured_tokens = input_tokens = output_tokens = usage_reported = 0
        tenants: dict[str, int] = {}
        tenant_tokens: dict[str, int] = {}
        accounts: dict[str, dict] = {}
        for r in rows:
            _t = r["tenant"] or ""
            _a = r["account"] or ""
            consumers[r["consumer"]] = consumers.get(r["consumer"], 0) + 1
            model = models.setdefault(r["model"], {
                "count": 0, "ok": 0, "failed": 0, "input_tokens": 0, "output_tokens": 0,
                "tokens": 0, "usage_reported": 0, "usage_unknown": 0, "duration_ms": 0,
            })
            model["count"] += 1
            model["ok" if r["ok"] else "failed"] += 1
            model["duration_ms"] += r["duration_ms"]
            try:
                receipt = json.loads(r["receipt_json"])
            except (ValueError, TypeError):
                receipt = None
            usage = public_model_usage(receipt.get("usage")) if isinstance(receipt, dict) else None
            measured = measured_total(usage)
            # The provider's aliases describe the same quantity, never two inputs.
            incoming = usage.get("prompt_tokens", usage.get("input_tokens", 0)) if usage else 0
            outgoing = usage.get("completion_tokens", usage.get("output_tokens", 0)) if usage else 0
            input_tokens += incoming
            output_tokens += outgoing
            model["input_tokens"] += incoming
            model["output_tokens"] += outgoing
            if measured is None:
                model["usage_unknown"] += 1
            else:
                usage_reported += 1
                measured_tokens += measured
                model["usage_reported"] += 1
                model["tokens"] += measured
            tenants[_t] = tenants.get(_t, 0) + 1
            tenant_tokens[_t] = tenant_tokens.get(_t, 0) + int(r["tokens"] or 0)
            if _a:
                acc = accounts.setdefault(_a, {"count": 0, "tokens": 0})
                acc["count"] += 1
                acc["tokens"] += int(r["tokens"] or 0)
        return {
            "total": total,
            "ok": ok,
            "failed": total - ok,
            "tokens": sum(toks),  # Historical aggregate retained for existing consumers.
            "measured_tokens": measured_tokens,
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
            "usage_reported": usage_reported,
            "usage_unknown": total - usage_reported,
            "coverage": {"from": rows[0]["created_at"] if rows else "",
                         "to": rows[-1]["created_at"] if rows else "",
                         "retained_limit": self._MAX_ROWS, "retained_count": total, "rolling": True},
            "avg_duration_ms": round(sum(durs) / len(durs)) if durs else 0,
            "last_call_at": rows[-1]["created_at"] if rows else "",
            "last_model": rows[-1]["model"] if rows else "",
            "by_consumer": [{"consumer": k, "count": v} for k, v in sorted(consumers.items(), key=lambda x: -x[1])],
            "by_model": [{"model": k, **{field: value for field, value in v.items() if field != "duration_ms"},
                          "avg_duration_ms": round(v["duration_ms"] / v["count"])}
                         for k, v in sorted(models.items(), key=lambda x: -x[1]["count"])],
            "by_tenant": [{"tenant": k or "default", "count": v, "tokens": tenant_tokens.get(k, 0)} for k, v in sorted(tenants.items(), key=lambda x: -x[1])],
            "by_account": [{"account": k, "count": v["count"], "tokens": v["tokens"]} for k, v in sorted(accounts.items(), key=lambda x: -x[1]["tokens"])],
        }

