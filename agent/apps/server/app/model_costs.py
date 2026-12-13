"""Internal estimates over the existing trusted usage facts, never a billing ledger."""
from __future__ import annotations

from base64 import urlsafe_b64decode, urlsafe_b64encode
from binascii import Error as Base64Error
from datetime import datetime, timezone, timedelta
from decimal import Decimal, localcontext
import json
from pathlib import Path
import re
import sqlite3


COST_COVERAGE_NOTE = '历史只包含启用成本管理时仍保留的记录；未收到的供应商用量不在已知金额中。'


class CostError(ValueError):
    pass


def utc_now():
    return datetime.now(timezone.utc).isoformat(timespec='microseconds')


def utc(value):
    if not isinstance(value, str):
        raise CostError('invalid_time')
    try:
        stamp = datetime.fromisoformat(value.replace('Z', '+00:00'))
        if stamp.tzinfo is None:
            raise ValueError()
        return stamp.astimezone(timezone.utc).isoformat(timespec='microseconds')
    except (ValueError, OverflowError):
        raise CostError('invalid_time') from None


def decimal_text(value):
    text = format(value, 'f')
    return text.rstrip('0').rstrip('.') if '.' in text else text


def _count(*values):
    present = [v for v in values if v is not None]
    if any(type(v) is not int or not 0 <= v <= 10**12 for v in present):
        raise CostError('usage_invalid')
    if len(set(present)) > 1:
        raise CostError('usage_conflict')
    return present[0] if present else None


def calculate_cost(usage, rates, cache_mode):
    """Canonical input includes cache; reasoning is already part of output."""
    try:
        if not isinstance(usage, dict):
            raise CostError('usage_incomplete')
        if usage.get('invalid_counts') is True:
            raise CostError('usage_invalid')
        incoming = _count(usage.get('prompt_tokens'), usage.get('input_tokens'))
        outgoing = _count(usage.get('completion_tokens'), usage.get('output_tokens'))
        total = _count(usage.get('total_tokens'))
        if incoming is None or outgoing is None:
            raise CostError('usage_incomplete')
        if total is not None and incoming + outgoing != total:
            raise CostError('usage_conflict')
        details = [usage.get(k, {}) for k in ('prompt_tokens_details', 'input_tokens_details')]
        if any(not isinstance(v, dict) for v in details):
            raise CostError('usage_invalid')
        read = _count(usage.get('prompt_cache_hit_tokens'), usage.get('cached_tokens'),
                      *(v.get('cached_tokens') for v in details))
        common = usage.get('details', {})
        if not isinstance(common, dict):
            raise CostError('usage_invalid')
        write = _count(usage.get('cache_creation_input_tokens'), common.get('cache_write_tokens'),
                       *(v.get('cache_write_tokens') for v in details))
        miss = _count(usage.get('prompt_cache_miss_tokens'))
        if read is not None and write is not None and read + write > incoming:
            raise CostError('usage_invalid')
        if read is not None and read > incoming or write is not None and write > incoming:
            raise CostError('usage_invalid')
        if miss is not None and read is not None and miss + read != incoming:
            raise CostError('usage_conflict')
        if cache_mode == 'split' and (read is None or write is None):
            raise CostError('cache_breakdown_unknown')
        buckets = {'input': incoming, 'cache_read': 0, 'cache_write': 0, 'output': outgoing}
        if cache_mode == 'split':
            buckets.update(input=incoming-read-write, cache_read=read, cache_write=write)
        with localcontext() as ctx:
            ctx.prec = 60
            amount = sum((Decimal(buckets[k]) * Decimal(rates[k]) for k in buckets), Decimal(0)) / Decimal(1_000_000)
        return {'status': 'known', 'amount': decimal_text(amount), 'buckets': buckets, 'method': 'provider-token-buckets-v1'}
    except CostError as error:
        return {'status': str(error), 'amount': None, 'buckets': None, 'method': 'provider-token-buckets-v1'}


def target_key(target):
    keys = ('tenant', 'connection_id', 'provider', 'model')
    if not isinstance(target, dict) or set(target) != set(keys):
        raise CostError('invalid_price_target')
    if any(not isinstance(target[k], str) or not 0 < len(target[k]) <= 160
           or '://' in target[k] or not re.fullmatch(r'[\w.\-:/]+', target[k]) for k in keys):
        raise CostError('invalid_price_target')
    return json.dumps([target[k] for k in keys], ensure_ascii=False, separators=(',', ':'))


def _facts(row):
    try:
        value = json.loads(row['receipt_json'])
        if not isinstance(value, dict):
            return {}
        return {key: item for key, item in value.items() if key in ('usage', 'measurement', 'model_routing') and isinstance(item, dict)}
    except (ValueError, TypeError):
        return {}


def _group_token(key):
    return urlsafe_b64encode(json.dumps(key, ensure_ascii=False, separators=(',', ':')).encode()).decode().rstrip('=')


def _read_group_token(token):
    if not isinstance(token, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,8192}', token):
        raise CostError('invalid_group')
    try:
        values = json.loads(urlsafe_b64decode(token + '=' * (-len(token) % 4)))
        if (not isinstance(values, list) or len(values) != 4
                or any(value is not None and (not isinstance(value, str) or len(value) > 1024) for value in values)
                or _group_token(values) != token):
            raise ValueError()
        return tuple(values)
    except (ValueError, UnicodeError, Base64Error, RecursionError):
        raise CostError('invalid_group') from None


def _group_labels(db, groups):
    """Read only names, and match historical accounts to their recorded tenant."""
    if not groups:
        return
    tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name IN ('tenant','account')")}
    tenants = sorted({group['tenant'] for group in groups if group['tenant']})
    accounts = sorted({group['account'] for group in groups if group['account']})
    names = {}
    account_names = {}
    if tenants and 'tenant' in tables:
        markers = ','.join('?' for _ in tenants)
        names = dict(db.execute(f'SELECT id,name FROM tenant WHERE id IN ({markers})', tenants).fetchall())
    if accounts and 'account' in tables:
        markers = ','.join('?' for _ in accounts)
        account_names = {(row[0], row[1]): row[2] for row in db.execute(
            f'SELECT tenant_id,id,name FROM account WHERE id IN ({markers})', accounts).fetchall()}
    for group in groups:
        group['tenant_name'] = names.get(group['tenant'])
        group['display_name'] = account_names.get((group['tenant'], group['account']))


class ModelCostStore:
    def __init__(self, db_path, *, clock=utc_now):
        self.db_path = Path(db_path)
        self.clock = clock
        with sqlite3.connect(self.db_path) as db:
            self.ensure_schema(db)

    @staticmethod
    def ensure_schema(db):
        db.execute('CREATE TABLE IF NOT EXISTS model_cost_prices ('
                   'id INTEGER PRIMARY KEY AUTOINCREMENT, target_key TEXT NOT NULL, '
                   'tenant TEXT NOT NULL, connection_id TEXT NOT NULL, provider TEXT NOT NULL, model TEXT NOT NULL,'
                   'currency TEXT NOT NULL, rates TEXT NOT NULL, cache_mode TEXT NOT NULL, '
                   'effective_at TEXT NOT NULL, author TEXT NOT NULL)')
        db.execute('CREATE INDEX IF NOT EXISTS model_price_target_time ON model_cost_prices(target_key,effective_at)')
        db.execute('CREATE TABLE IF NOT EXISTS model_costs ('
                   'attempt_id TEXT PRIMARY KEY, price_id INTEGER, status TEXT NOT NULL, '
                   'amount TEXT, currency TEXT, detail_json TEXT NOT NULL)')

    @staticmethod
    def _price(row):
        return {'id': row['id'], 'target': {k: row[k] for k in ('tenant', 'connection_id', 'provider', 'model')},
                'currency': row['currency'], 'rates': json.loads(row['rates']), 'cache_mode': row['cache_mode'],
                'effective_at': row['effective_at']}

    def prices(self):
        with sqlite3.connect(self.db_path) as db:
            db.row_factory = sqlite3.Row
            rows = db.execute('SELECT * FROM model_cost_prices ORDER BY id DESC').fetchall()
        return {'revision': rows[0]['id'] if rows else 0, 'items': [self._price(row) for row in rows]}

    def save_price(self, target, rates, currency, cache_mode, expected_revision, actor):
        key = target_key(target)
        if not isinstance(rates, dict) or set(rates) != {'input', 'output', 'cache_read', 'cache_write'}:
            raise CostError('invalid_rates')
        if any(not isinstance(v, str) or not re.fullmatch(r'(0|[1-9]\d{0,8})(\.\d{1,8})?', v) for v in rates.values()):
            raise CostError('invalid_rates')
        if currency not in ('CNY', 'USD') or cache_mode not in ('flat', 'split'):
            raise CostError('invalid_price')
        if type(expected_revision) is not int or expected_revision < 0:
            raise CostError('invalid_revision')
        if not isinstance(actor, str) or not actor or len(actor) > 160:
            raise CostError('invalid_actor')
        with sqlite3.connect(self.db_path, timeout=5) as db:
            db.execute('BEGIN IMMEDIATE')
            revision = db.execute('SELECT COALESCE(MAX(id),0) FROM model_cost_prices').fetchone()[0]
            if revision != expected_revision:
                raise CostError('revision_conflict')
            stamp = utc(self.clock())
            previous = db.execute('SELECT MAX(effective_at) FROM model_cost_prices').fetchone()[0]
            if previous and stamp <= previous:
                stamp = (datetime.fromisoformat(previous) + timedelta(microseconds=1)).isoformat(timespec='microseconds')
            cursor = db.execute('INSERT INTO model_cost_prices '
                                '(target_key,tenant,connection_id,provider,model,currency,rates,cache_mode,effective_at,author) '
                                'VALUES (?,?,?,?,?,?,?,?,?,?)',
                                (key, *(target[k] for k in ('tenant', 'connection_id', 'provider', 'model')),
                                 currency, json.dumps(rates), cache_mode, stamp, actor))
            result = {'revision': cursor.lastrowid, 'effective_at': stamp}
        return result

    def project(self, db, row):
        """Caller owns the SAME transaction as the accepted usage fact write."""
        if not db.in_transaction:
            raise CostError('cost_transaction_required')
        facts = _facts(row)
        measurement = facts.get('measurement') or {}
        route = facts.get('model_routing') or {}
        price = None
        status = 'price_unavailable'
        try:
            started = utc(measurement.get('started_at'))
        except CostError:
            status = 'started_at_unknown'
        else:
            try:
                key = target_key({'tenant': row['tenant'], 'connection_id': route.get('connection_id'),
                                  'provider': route.get('provider'), 'model': route.get('resolved_model')})
            except CostError:
                status = 'connection_unknown'
            else:
                old = db.execute('SELECT price_id FROM model_costs WHERE attempt_id=?', (row['id'],)).fetchone()
                query = 'SELECT * FROM model_cost_prices WHERE id=?' if old and old[0] is not None else \
                    'SELECT * FROM model_cost_prices WHERE target_key=? AND effective_at<? ORDER BY id DESC LIMIT 1'
                cursor = db.execute(query, (old[0],) if old and old[0] is not None else (key, started))
                record = cursor.fetchone()
                if record:
                    price = dict(zip((col[0] for col in cursor.description), record))
        result = calculate_cost(facts.get('usage'), json.loads(price['rates']), price['cache_mode']) if price else \
            {'status': status, 'amount': None, 'buckets': None, 'method': 'provider-token-buckets-v1'}
        if measurement.get('fact_invalid') is True:
            result.update(status='usage_invalid', amount=None)
        if measurement.get('fact_conflict') is True:
            result.update(status='usage_conflict', amount=None)
        db.execute('INSERT INTO model_costs(attempt_id,price_id,status,amount,currency,detail_json) VALUES (?,?,?,?,?,?) '
                   'ON CONFLICT(attempt_id) DO UPDATE SET price_id=excluded.price_id,status=excluded.status,'
                   'amount=excluded.amount,currency=excluded.currency,detail_json=excluded.detail_json',
                   (row['id'], price['id'] if price else None, result['status'], result['amount'],
                    price['currency'] if price else None, json.dumps(result, ensure_ascii=False)))

    def backfill(self):
        """Project only retained historical facts; never infer old prices or keys."""
        with sqlite3.connect(self.db_path, timeout=5) as db:
            db.row_factory = sqlite3.Row
            if not db.execute("SELECT 1 FROM sqlite_master WHERE name='llm_usage'").fetchone():
                return
            db.execute('BEGIN IMMEDIATE')
            for row in db.execute('SELECT u.* FROM llm_usage u LEFT JOIN model_costs c ON c.attempt_id=u.id WHERE c.attempt_id IS NULL').fetchall():
                self.project(db, row)

    def observed_targets(self, tenant):
        """Only safe identities already accepted by the single usage recorder."""
        result = []
        with sqlite3.connect(self.db_path) as db:
            if not db.execute("SELECT 1 FROM sqlite_master WHERE name='llm_usage'").fetchone():
                return result
            rows = db.execute("SELECT DISTINCT json_extract(receipt_json,'$.model_routing.connection_id'), "
                              "json_extract(receipt_json,'$.model_routing.provider'), "
                              "json_extract(receipt_json,'$.model_routing.resolved_model') FROM llm_usage "
                              "WHERE tenant=? AND json_valid(receipt_json)", (tenant,)).fetchall()
            for connection, provider, model in rows:
                target = dict(tenant=tenant, connection_id=connection, provider=provider, model=model)
                try:
                    target_key(target)
                except CostError:
                    continue
                result.append({'target': target, 'label': model, 'source': 'observed'})
        return result

    def summary(self, *, tenant=None, account=None, model=None, provider=None, connection_id=None,
                source=None, execution_status=None, date_from=None, date_to=None, page=1, page_size=25,
                view=None, group_key=None):
        if type(page) is not int or page < 1 or type(page_size) is not int or not 1 <= page_size <= 100:
            raise CostError('invalid_page')
        if source not in (None, 'chat', 'plugin', 'ocr', 'asr', 'other') or execution_status not in (None, 'ok', 'failed', 'cancelled', 'timeout'):
            raise CostError('invalid_filter')
        if view not in (None, 'account_model', 'account_model_attempts'):
            raise CostError('invalid_view')
        grouped = view == 'account_model'
        group_filter = None
        if view == 'account_model_attempts':
            group_filter = _read_group_token(group_key)
        elif group_key is not None:
            raise CostError('invalid_group')
        conditions, params = [], []
        if group_filter is not None:
            conditions.extend(('u.tenant IS ?', 'u.account IS ?', 'u.model IS ?'))
            params.extend(group_filter[:3])
        for key, value in (('tenant', tenant), ('account', account), ('model', model), ('provider', provider), ('connection_id', connection_id)):
            if value is not None:
                if not isinstance(value, str) or not 1 <= len(value) <= 160:
                    raise CostError('invalid_filter')
                if key in ('provider', 'connection_id'):
                    conditions.append("CASE WHEN json_valid(u.receipt_json) THEN json_extract(u.receipt_json,'$.model_routing." + key + "') END=?")
                else:
                    conditions.append('u.' + key + '=?')
                params.append(value)
        start, end = utc(date_from) if date_from else None, utc(date_to) if date_to else None
        if start and end and start >= end:
            raise CostError('invalid_period')
        for op, value in (('>=', start), ('<', end)):
            if value:
                conditions.append('u.created_at' + op + '?'); params.append(value)
        where = ' WHERE ' + ' AND '.join(conditions) if conditions else ''
        result = {'total': 0, 'known': 0, 'unknown': 0, 'page': page, 'page_size': page_size,
                  'by_currency': [], 'by_model': [], 'items': [], 'totals': _new_totals(),
                  'coverage': {'from': None, 'to': None, 'basis': 'retained_and_new_usage',
                  'note': COST_COVERAGE_NOTE}}
        if grouped:
            result['groups'] = {'items': [], 'total': 0, 'page': page, 'page_size': page_size}
        sums, aggregates = {}, {}
        page_start = (page - 1) * page_size
        page_end = page * page_size
        from .host_model_service import public_model_receipt, public_model_usage
        with sqlite3.connect(self.db_path) as db:
            db.row_factory = sqlite3.Row
            if not db.execute("SELECT 1 FROM sqlite_master WHERE name='llm_usage'").fetchone():
                result['totals'] = _finish_totals(result['totals'])
                return result
            cursor = db.execute('SELECT u.*,c.price_id,c.status,c.amount,c.currency,c.detail_json FROM llm_usage u '
                                'LEFT JOIN model_costs c ON c.attempt_id=u.id' + where + ' ORDER BY u.created_at DESC,u.id DESC', params)
            with localcontext() as ctx:
                ctx.prec = 60
                for row in cursor:
                    facts = _facts(row)
                    routing = public_model_receipt(facts.get('model_routing')) or {}
                    row_provider = routing.get('provider')
                    if group_filter is not None and row_provider != group_filter[3]:
                        continue
                    actual_source = _usage_source(row['consumer'])
                    state = (facts.get('measurement') or {}).get('status')
                    if state not in ('ok','failed','cancelled','timeout'):
                        state = 'ok' if row['ok'] else 'failed'
                    if source is not None and not (actual_source == source or source == 'plugin' and actual_source in ('ocr','asr','plugin')):
                        continue
                    if execution_status is not None and execution_status != state:
                        continue
                    index = result['total']
                    result['total'] += 1
                    status = row['status'] or 'historical_unpriced'
                    confirmed = (routing.get('runtime_confirmed') is True and bool(row['model'])
                                 and routing.get('resolved_model') == row['model'])
                    if grouped:
                        key = (row['tenant'], row['account'], row['model'], row_provider)
                    else:
                        key = (row['model'], row_provider, routing.get('connection_id'))
                    group = aggregates.get(key)
                    if group is None:
                        group = {**_new_totals(), 'known': 0, 'unknown': 0, '_currency': {}}
                        aggregates[key] = group
                    _add_amount(result, sums, row, status)
                    _add_amount(group, group['_currency'], row, status)
                    _add_usage(result['totals'], facts, state, row['duration_ms'])
                    _add_usage(group, facts, state, row['duration_ms'])
                    if grouped and confirmed:
                        group['runtime_confirmed_count'] = group.get('runtime_confirmed_count', 0) + 1
                    result['coverage']['to'] = result['coverage']['to'] or row['created_at']
                    result['coverage']['from'] = row['created_at']
                    if not grouped and page_start <= index < page_end:
                        try: detail = json.loads(row['detail_json']) if row['detail_json'] else {}
                        except (TypeError,ValueError): detail = {}
                        if not isinstance(detail,dict): detail = {}
                        item = {k: row[k] for k in ('id','consumer','model','created_at','tenant','account','ok','price_id','amount','currency')} | {
                            'status': status, 'execution_status':state, 'source':actual_source, 'duration_ms':row['duration_ms'],
                            'connection_id': routing.get('connection_id'), 'provider': row_provider,
                            'usage': public_model_usage(facts.get('usage')), 'buckets': detail.get('buckets')}
                        if group_filter is not None:
                            item['runtime_confirmed'] = confirmed
                        result['items'].append(item)
            if grouped:
                result['groups']['total'] = len(aggregates)
                ordered = sorted(aggregates.items(), key=lambda item: (-item[1]['count'], _group_token(item[0])))
                groups = []
                for key, group in ordered[page_start:page_end]:
                    group.update(zip(('tenant', 'account', 'model', 'provider'), key))
                    group['group_key'] = _group_token(key)
                    group.setdefault('runtime_confirmed_count', 0)
                    group['runtime_unconfirmed_count'] = group['count'] - group['runtime_confirmed_count']
                    group['by_currency'] = _currencies(group.pop('_currency'))
                    groups.append(_finish_totals(group))
                _group_labels(db, groups)
                result['groups']['items'] = groups
        result['by_currency'] = _currencies(sums)
        result['totals'] = _finish_totals(result['totals'])
        if not grouped:
            for key, group in aggregates.items():
                group.update(zip(('model', 'provider', 'connection_id'), key))
                group['by_currency'] = _currencies(group.pop('_currency'))
                result['by_model'].append(_finish_totals(group))
        return result


def _usage_source(consumer):
    if consumer == 'main-conversation': return 'chat'
    if consumer in ('ocr','plugin:ocr'): return 'ocr'
    if consumer in ('asr','plugin:asr'): return 'asr'
    return 'plugin' if isinstance(consumer,str) and consumer.startswith('plugin:') else 'other'


def _currencies(groups):
    return [{'currency':currency,'amount':decimal_text(v['amount']),'calls':v['calls']} for currency,v in sorted(groups.items())]


def _add_amount(target, currencies, row, status):
    if status != 'known':
        target['unknown'] += 1
        return
    target['known'] += 1
    bucket = currencies.setdefault(row['currency'], {'amount': Decimal(0), 'calls': 0})
    bucket['amount'] += Decimal(row['amount'])
    bucket['calls'] += 1


def _new_totals():
    return dict(count=0,ok=0,failed=0,cancelled=0,timeout=0,input_tokens=None,output_tokens=None,
                total_tokens=None,cache_read_tokens=None,cache_write_tokens=None,usage_unknown=0,
                cache_unknown=0,_duration=0,_duration_count=0)


def _add_usage(target, facts, state, duration):
    target['count'] += 1
    # Timeouts are failed calls and retain their own diagnostic subcount.
    target['failed' if state=='timeout' else state] += 1
    if state=='timeout': target['timeout'] += 1
    if type(duration) is int and duration>=0:
        target['_duration'] += duration; target['_duration_count'] += 1
    usage = facts.get('usage')
    try:
        if not isinstance(usage,dict) or usage.get('invalid_counts') is True or any((facts.get('measurement') or {}).get(k) is True for k in ('fact_invalid','fact_conflict')):
            raise CostError('usage_invalid')
        incoming = _count(usage.get('input_tokens'),usage.get('prompt_tokens'))
        outgoing = _count(usage.get('output_tokens'),usage.get('completion_tokens'))
        total = _count(usage.get('total_tokens'))
        if incoming is None or outgoing is None or total is not None and total!=incoming+outgoing:
            raise CostError('usage_incomplete')
    except CostError:
        target['usage_unknown'] += 1; target['cache_unknown'] += 1
        return
    for key,value in [('input_tokens',incoming),('output_tokens',outgoing),('total_tokens',incoming+outgoing)]:
        target[key]=(target[key] or 0)+value
    try:
        details=[usage.get(k,{}) for k in ('input_tokens_details','prompt_tokens_details','details')]
        if any(not isinstance(v,dict) for v in details): raise CostError('usage_invalid')
        read = _count(usage.get('cached_tokens'),usage.get('prompt_cache_hit_tokens'),*(v.get('cached_tokens') for v in details))
        write = _count(usage.get('cache_creation_input_tokens'),*(v.get('cache_write_tokens') for v in details))
        if read is not None and read>incoming or write is not None and write>incoming or read is not None and write is not None and read+write>incoming:
            raise CostError('usage_invalid')
        if read is None or write is None: target['cache_unknown'] += 1
        for key,value in [('cache_read_tokens',read),('cache_write_tokens',write)]:
            if value is not None: target[key]=(target[key] or 0)+value
    except CostError:
        target['cache_unknown'] += 1


def _finish_totals(target):
    duration,count=target.pop('_duration'),target.pop('_duration_count')
    target['avg_duration_ms']=duration/count if count else None
    return target
