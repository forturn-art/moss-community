"""Independent, tenant-scoped release notes. No deployment or source writes."""
from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import sqlite3
import uuid

from dsh_plugin_sdk.identity import require_principal


class RecordError(ValueError):
    pass


def _json(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)


def _text(value, limit):
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        raise RecordError('invalid_request')
    return value.strip()


def _integer(value, minimum=0, maximum=2147483647):
    if type(value) is not int or not minimum <= value <= maximum:
        raise RecordError('invalid_request')
    return value


_MESSAGES = {
    'invalid_request': '登记内容无效，请核对对象、版本和更新说明。',
    'revision_conflict': '记录已被更新，请刷新后再保存；填写内容仍保留。',
    'request_conflict': '该次保存请求内容不一致，请刷新后重新登记。',
    'not_found': '没有找到这条记录。',
    'records_unavailable': '版本记录暂不可用，请稍后重试。',
}


class VersionRecords:
    def __init__(self, context):
        self.context = context
        self.db_path = Path(context.data_dir) / 'version-records.sqlite3'
        self.snapshot = None
        self.closed = False

    def start(self):
        source = Path(self.context.plugin_dir) / 'declarations.json'
        value = json.loads(source.read_text(encoding='utf-8'))
        if (value.get('schema_version') != 1 or not isinstance(value.get('captured_at'), str)
                or not isinstance(value.get('components'), list) or len(value['components']) > 1024):
            raise ValueError('invalid_declaration_snapshot')
        date = datetime.fromisoformat(value['captured_at'])
        if date.utcoffset() is None:
            raise ValueError('invalid_declaration_snapshot')
        seen = set()
        for item in value['components']:
            if (not isinstance(item, dict) or not isinstance(item.get('id'), str)
                    or item['id'] in seen or not item['id'] or len(item['id']) > 200
                    or item.get('kind') not in ('application', 'sdk', 'plugin')
                    or not isinstance(item.get('name'), str)
                    or not 1 <= len(item['name']) <= 200
                    or not isinstance(item.get('source_ref'), str)
                    or len(item['source_ref']) > 300
                    or not isinstance(item.get('category', ''), str) or len(item.get('category', '')) > 80
                    or item.get('version') is not None and (not isinstance(item['version'], str) or len(item['version']) > 80)):
                raise ValueError('invalid_declaration_snapshot')
            seen.add(item['id'])
        self.snapshot = deepcopy(value)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as db:
            db.execute('CREATE TABLE IF NOT EXISTS version_record ('
                       'seq INTEGER PRIMARY KEY AUTOINCREMENT, tenant TEXT NOT NULL, '
                       'id TEXT UNIQUE NOT NULL, request_id TEXT NOT NULL, digest TEXT NOT NULL, '
                       'record TEXT NOT NULL, UNIQUE(tenant, request_id))')
        self.closed = False

    def close(self):
        self.closed = True

    def health(self):
        return {'state': 'ready' if self.snapshot is not None and not self.closed else 'stopped'}

    def _connect(self):
        return sqlite3.connect(self.db_path, timeout=2)

    def _components(self, records):
        components = []
        for value in self.snapshot['components']:
            components.append({**deepcopy(value), 'source': 'disk_declaration',
                               'registered_at': None, 'actor': None, 'summary': '',
                               'runtime_status': 'unverified'})
        by_id = {row['id']: row for row in components}
        for record in records:
            target = record['target']
            if target not in by_id:
                # An older registered component remains readable after it leaves
                # a newer declaration snapshot, without inventing a disk version.
                old = next(row for row in record['combination'] if row['id'] == target)
                by_id[target] = deepcopy(old)
                components.append(by_id[target])
            by_id[target].update(version=record['version'], source='manual',
                                 registered_at=record['registered_at'], actor=record['actor'],
                                 summary=record['summary'], runtime_status='unverified')
        return components

    @staticmethod
    def _records(db, tenant):
        return [json.loads(row[0]) for row in db.execute(
            'SELECT record FROM version_record WHERE tenant=? ORDER BY seq', (tenant,))]

    @staticmethod
    def _summary(record):
        return {key: value for key, value in record.items() if key != 'combination'}

    def _status(self, records):
        components = self._components(records)
        return {'revision': len(records), 'captured_at': self.snapshot['captured_at'],
                'collector': self.snapshot.get('collector', '未记录'),
                'components': components[:50], 'components_total': len(components), 'total': len(records),
                'records': [self._summary(row) for row in reversed(records[-20:])]}

    def _register(self, db, payload, principal):
        target = _text(payload['target'], 200)
        version = _text(payload['version'], 80)
        if re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._+\-]{0,79}', version) is None:
            raise RecordError('invalid_request')
        summary = _text(payload['summary'], 1000)
        expected = _integer(payload['expected_revision'])
        request = _text(payload['request_id'], 128)
        digest = hashlib.sha256(_json(payload).encode()).hexdigest()
        db.execute('BEGIN IMMEDIATE')
        prior = db.execute('SELECT digest,id FROM version_record WHERE tenant=? AND request_id=?',
                           (principal.tenant_id, request)).fetchone()
        records = self._records(db, principal.tenant_id)
        if prior:
            if prior[0] != digest:
                raise RecordError('request_conflict')
            return {'revision': len(records), 'record_id': prior[1]}
        if len(records) != expected:
            raise RecordError('revision_conflict')
        combination = self._components(records)
        selected = next((row for row in combination if row['id'] == target), None)
        if selected is None:
            raise RecordError('invalid_request')
        stamp = datetime.now(timezone.utc).isoformat()
        selected.update(version=version, source='manual', summary=summary,
                        registered_at=stamp, actor=principal.account_id, runtime_status='unverified')
        record = {'id': uuid.uuid4().hex, 'target': target, 'name': selected['name'],
                  'kind': selected['kind'], 'version': version, 'summary': summary,
                  'registered_at': stamp, 'actor': principal.account_id,
                  'source': 'manual', 'captured_at': self.snapshot['captured_at'],
                  'combination': combination}
        db.execute('INSERT INTO version_record(tenant,id,request_id,digest,record) VALUES (?,?,?,?,?)',
                   (principal.tenant_id, record['id'], request, digest, _json(record)))
        return {'revision': len(records) + 1, 'record_id': record['id']}

    def call(self, operation, payload, principal, config=None, cancel_event=None):
        require_principal(principal, {'task:manage'})
        fields = {'status': {'action'}, 'list': {'action', 'offset', 'limit'},
                  'history': {'action', 'id'},
                  'components': {'action', 'offset', 'limit'},
                  'combination': {'action', 'id', 'offset', 'limit'},
                  'register': {'action', 'target', 'version', 'summary', 'expected_revision', 'request_id'}}
        try:
            if (self.closed or self.snapshot is None):
                raise RecordError('records_unavailable')
            if (operation != 'invoke' or not isinstance(payload, dict)
                    or not isinstance(payload.get('action'), str)
                    or set(payload) != fields.get(payload['action'])):
                raise RecordError('invalid_request')
            if cancel_event is not None and cancel_event.is_set():
                raise RecordError('records_unavailable')
            db = self._connect()
            try:
                if payload['action'] == 'register':
                    result = self._register(db, payload, principal)
                    if cancel_event is not None and cancel_event.is_set():
                        raise RecordError('records_unavailable')
                    db.commit()
                else:
                    records = self._records(db, principal.tenant_id)
                    if payload['action'] == 'status':
                        result = self._status(records)
                    elif payload['action'] in ('history', 'combination'):
                        rid = _text(payload['id'], 128)
                        record = next((row for row in records if row['id'] == rid), None)
                        if record is None:
                            raise RecordError('not_found')
                        if payload['action'] == 'history':
                            result = {**record, 'combination': record['combination'][:50],
                                      'combination_total': len(record['combination'])}
                        else:
                            offset = _integer(payload['offset'])
                            limit = _integer(payload['limit'], 1, 50)
                            result = {'components': record['combination'][offset:offset+limit],
                                      'total': len(record['combination']), 'offset': offset}
                    elif payload['action'] == 'components':
                        offset = _integer(payload['offset'])
                        limit = _integer(payload['limit'], 1, 50)
                        components = self._components(records)
                        result = {'components': components[offset:offset+limit], 'total': len(components),
                                  'revision': len(records), 'offset': offset}
                    else:
                        offset = _integer(payload['offset'])
                        limit = _integer(payload['limit'], 1, 50)
                        result = {'total': len(records), 'offset': offset, 'limit': limit,
                                  'records': [self._summary(row) for row in list(reversed(records))[offset:offset+limit]]}
            finally:
                db.close()
            return {'ok': True, 'result': result, 'error': None}
        except (RecordError, sqlite3.Error, OSError) as exc:
            code = str(exc) if isinstance(exc, RecordError) else 'records_unavailable'
            return {'ok': False, 'result': None, 'error': {'code': code, 'message': _MESSAGES[code]}}


def create_plugin(context):
    return VersionRecords(context)
