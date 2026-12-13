"""Private JSON store under plugin data_dir. Never touches apps/ or business DB."""
from __future__ import annotations

import json
import re
import os
import hashlib
import sqlite3
import threading
import time
import uuid
from pathlib import Path

from .feedback_context import ORIGIN_KINDS, classify_origin


def _now():
    return time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())


class DiagnosticsStore:
    def __init__(self, data_dir: Path):
        if not isinstance(data_dir, Path):
            raise ValueError('invalid_data_dir')
        self.root = data_dir
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        if self.root.is_symlink():
            raise ValueError('invalid_data_dir')
        (self.root / 'evidence').mkdir(exist_ok=True)
        (self.root / 'sessions').mkdir(exist_ok=True)
        (self.root / 'reports').mkdir(exist_ok=True)
        (self.root / 'exports').mkdir(exist_ok=True)
        (self.root / 'tickets').mkdir(exist_ok=True)
        self._lock = threading.RLock()

    def _write_json(self, path: Path, data):
        temporary = path.with_suffix(path.suffix + '.tmp')
        temporary.write_text(json.dumps(data, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
        os.replace(temporary, path)

    def _read_json(self, path: Path):
        return json.loads(path.read_text(encoding='utf-8'))

    _SECRET_KEY_RE = re.compile(
        r'(secret|token|password|passwd|credential|authorization|api[_-]?key|private[_-]?key|access[_-]?key|session[_-]?cookie)',
        re.IGNORECASE,
    )
    _MINIMAL_DROP_KEYS = frozenset({'artifacts', 'diffs', 'decisions', 'raw', 'blob'})

    @classmethod
    def _redact(cls, value, redacted_fields=None):
        """递归脱敏：secret/token/password 等键名值一律置为 [redacted]，不因 verbose 泄露。"""
        if isinstance(value, dict):
            out = {}
            for k, v in value.items():
                if isinstance(k, str) and cls._SECRET_KEY_RE.search(k):
                    if redacted_fields is not None:
                        redacted_fields.append(k)
                    out[k] = '[redacted]'
                else:
                    out[k] = cls._redact(v, redacted_fields)
            return out
        if isinstance(value, list):
            return [cls._redact(v, redacted_fields) for v in value]
        return value

    def import_evidence(self, *, tenant_id, account_id, payload, capture_level='standard'):
        with self._lock:
            body = payload.get('evidence') if isinstance(payload.get('evidence'), dict) else payload
            if not isinstance(body, dict):
                raise ValueError('invalid_evidence')
            eid = body.get('id') or f'ev_{uuid.uuid4().hex[:12]}'
            if not isinstance(eid, str) or not eid:
                raise ValueError('invalid_evidence_id')
            if capture_level not in ('minimal', 'standard', 'verbose'):
                capture_level = 'standard'
            redacted_fields = []
            safe = self._redact(body, redacted_fields)
            if capture_level == 'minimal':
                safe = {k: v for k, v in safe.items() if k not in self._MINIMAL_DROP_KEYS}
            record = {
                'id': eid,
                'tenant_id': tenant_id,
                'imported_by': account_id,
                'imported_at': _now(),
                'capture_level': capture_level,
                'privacy': {'redacted_fields': sorted(set(redacted_fields))},
                'summary': self._summarize(safe),
                'evidence': safe,
            }
            path = self.root / 'evidence' / f'{eid}.json'
            self._write_json(path, record)
            return {'id': eid, 'summary': record['summary'], 'imported_at': record['imported_at']}

    def get_evidence(self, *, tenant_id, evidence_id):
        with self._lock:
            if not isinstance(evidence_id,str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,160}',evidence_id):return None
            path = self.root / 'evidence' / f'{evidence_id}.json'
            if not path.is_file():
                return None
            record = self._read_json(path)
            if record.get('tenant_id') != tenant_id:
                return None
            return record

    def list_evidence(self, *, tenant_id, limit=50, account_id=None):
        with self._lock:
            rows = []
            for path in sorted((self.root / 'evidence').glob('*.json'), reverse=True):
                try:
                    record = self._read_json(path)
                except Exception:
                    continue
                if record.get('tenant_id') != tenant_id or account_id and record.get('account_id',record.get('imported_by'))!=account_id:
                    continue
                rows.append({
                    'id': record['id'],
                    'summary': record.get('summary'),
                    'imported_at': record.get('imported_at'),
                })
                if len(rows) >= limit:
                    break
            return rows

    def create_session(self, *, tenant_id, account_id, evidence_id=None, title=None):
        with self._lock:
            sid = f'ses_{uuid.uuid4().hex[:12]}'
            transcript = [{
                'role': 'system',
                'content': '诊断会话已创建（D1 壳）。尚无 AgentLoop；可导入证据与多轮记录。',
                'at': _now(),
            }]
            record = {
                'id': sid,
                'tenant_id': tenant_id,
                'account_id': account_id,
                'title': title or '诊断会话',
                'evidence_id': evidence_id,
                'created_at': _now(),
                'updated_at': _now(),
                'transcript': transcript,
            }
            self._write_json(self.root / 'sessions' / f'{sid}.json', record)
            return {'id': sid, 'title': record['title'], 'evidence_id': evidence_id,
                    'created_at': record['created_at'], 'message_count': len(transcript)}

    def get_session(self, *, tenant_id, session_id):
        with self._lock:
            if not isinstance(session_id,str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,160}',session_id):return None
            path = self.root / 'sessions' / f'{session_id}.json'
            if not path.is_file():
                return None
            record = self._read_json(path)
            if record.get('tenant_id') != tenant_id:
                return None
            return record

    def list_sessions(self, *, tenant_id, limit=50, account_id=None):
        with self._lock:
            rows = []
            for path in sorted((self.root / 'sessions').glob('*.json'), reverse=True):
                try:
                    record = self._read_json(path)
                except Exception:
                    continue
                if record.get('tenant_id') != tenant_id or account_id and record.get('account_id',record.get('imported_by'))!=account_id:
                    continue
                rows.append({
                    'id': record['id'],
                    'title': record.get('title'),
                    'evidence_id': record.get('evidence_id'),
                    'updated_at': record.get('updated_at'),
                    'message_count': len(record.get('transcript') or []),
                })
                if len(rows) >= limit:
                    break
            return rows

    def append_chat(self, *, tenant_id, session_id, user_text, assistant_text, meta=None, expected_snapshot=None):
        with self._lock:
            if not isinstance(session_id,str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,160}',session_id):return None
            path = self.root / 'sessions' / f'{session_id}.json'
            if not path.is_file():
                return None
            record = self._read_json(path)
            if record.get('tenant_id') != tenant_id:
                return None
            if expected_snapshot is not None and record!=expected_snapshot:return None
            record.setdefault('transcript', [])
            record['transcript'].append({'role': 'user', 'content': user_text, 'at': _now()})
            assistant = {'role': 'assistant', 'content': assistant_text, 'at': _now()}
            if isinstance(meta, dict):
                assistant['meta'] = meta
            record['transcript'].append(assistant)
            if isinstance(meta, dict):
                record['last_tool_trace'] = meta.get('tool_trace')
                record['last_claim'] = meta.get('claim')
                record['last_claim_gate'] = meta.get('claim_gate')
                record['last_mode'] = meta.get('mode')
            record['updated_at'] = _now()
            self._write_json(path, record)
            return record

    def save_report(self, *, tenant_id, account_id, report):
        with self._lock:
            rid = report.get('id') or f'rep_{uuid.uuid4().hex[:12]}'
            record = dict(report)
            record['id'] = rid
            record['tenant_id'] = tenant_id
            record['submitted_by'] = account_id
            record['submitted_at'] = _now()
            self._write_json(self.root / 'reports' / f'{rid}.json', record)
            return record

    @staticmethod
    def _summarize(body: dict):
        capability = body.get('capability_id') or body.get('capability') or body.get('skill') or 'unknown'
        run_id = body.get('run_id') or body.get('id') or ''
        steps = body.get('steps') if isinstance(body.get('steps'), list) else []
        keys = sorted(k for k in body.keys() if k not in ('raw', 'blob'))[:12]
        return {
            'capability_id': str(capability),
            'run_id': str(run_id) if run_id else None,
            'step_count': len(steps),
            'field_keys': keys,
            'has_error': bool(body.get('error') or body.get('failure')),
        }

    def get_report(self, *, tenant_id, report_id):
        with self._lock:
            path = self.root / 'reports' / f'{report_id}.json'
            if not path.is_file():
                return None
            record = self._read_json(path)
            if record.get('tenant_id') != tenant_id:
                return None
            return record

    def export_markdown(self, *, tenant_id, account_id, session=None, report=None):
        """Write private MD under exports/; return id/path/markdown."""
        import json as _json
        with self._lock:
            if session is None and report is None:
                raise ValueError('invalid_input')
            eid = f'exp_{uuid.uuid4().hex[:12]}'
            sid = (session or {}).get('id') or (report or {}).get('session_id')
            rid = (report or {}).get('id')
            evidence_id = (session or {}).get('evidence_id')
            evidence = None
            tool_trace = (session or {}).get('last_tool_trace')
            gate = (session or {}).get('last_claim_gate')
            claim = (session or {}).get('last_claim')
            if report is not None:
                claim = {
                    'verified': report.get('verified'),
                    'status': report.get('status'),
                    'pattern_id': report.get('pattern_id'),
                    'playbook_step_id': report.get('playbook_step_id'),
                    'evidence_refs': report.get('evidence_refs'),
                    'summary': report.get('summary'),
                    'reviewed_anchors': report.get('reviewed_anchors'),
                }
                refs = report.get('evidence_refs') or []
                if refs and not evidence_id:
                    evidence_id = refs[0]
            if evidence_id:
                ep = self.root / 'evidence' / f'{evidence_id}.json'
                if ep.is_file():
                    evidence = self._read_json(ep)

            lines = [
                f'# 诊断导出 {eid}',
                '',
                f'- exported_at: {_now()}',
                f'- exported_by: {account_id}',
                f'- tenant_id: {tenant_id}',
                f'- session_id: {sid or ""}',
                f'- report_id: {rid or ""}',
                '',
                '## 会话摘要',
            ]
            if session:
                lines.append(f'- title: {session.get("title")}')
                lines.append(f'- evidence_id: {session.get("evidence_id")}')
                lines.append(f'- mode: {session.get("last_mode")}')
                lines.append(f'- messages: {len(session.get("transcript") or [])}')
                lines.append('')
                lines.append('### transcript')
                for msg in (session.get('transcript') or [])[-20:]:
                    role = msg.get('role')
                    content = (msg.get('content') or '').replace('\n', ' ')[:500]
                    lines.append(f'- **{role}**: {content}')
            else:
                lines.append('（无会话对象，仅报告）')

            lines += ['', '## 证据摘要']
            if evidence:
                lines.append(f'- evidence_id: {evidence.get("id")}')
                lines.append('```json')
                lines.append(_json.dumps(evidence.get('summary') or {}, ensure_ascii=False, indent=2)[:4000])
                lines.append('```')
            else:
                lines.append('（无证据）')

            lines += ['', '## tool_trace', '```json',
                      _json.dumps(tool_trace or [], ensure_ascii=False, indent=2)[:6000], '```']
            lines += ['', '## claim / gate', '```json',
                      _json.dumps({'claim': claim, 'gate': gate}, ensure_ascii=False, indent=2)[:4000], '```']
            anchors = (claim or {}).get('reviewed_anchors') if isinstance(claim, dict) else None
            lines += [
                '', '## 知识锚',
                f'- pattern_id: {(claim or {}).get("pattern_id") if isinstance(claim, dict) else None}',
                f'- playbook_step_id: {(claim or {}).get("playbook_step_id") if isinstance(claim, dict) else None}',
                f'- reviewed_anchors: {_json.dumps(anchors, ensure_ascii=False)}',
            ]
            markdown = '\n'.join(lines) + '\n'
            path = self.root / 'exports' / f'{eid}.md'
            path.write_text(markdown, encoding='utf-8')
            meta = {
                'id': eid, 'tenant_id': tenant_id, 'session_id': sid, 'report_id': rid,
                'path': str(path), 'relpath': f'exports/{eid}.md',
                'exported_at': _now(), 'exported_by': account_id,
            }
            self._write_json(self.root / 'exports' / f'{eid}.json', meta)
            return {'id': eid, 'path': str(path), 'markdown': markdown, 'meta': meta}


    def list_tickets(self, *, tenant_id, limit=50, account_id=None):
        with self._lock:
            rows = []
            for path in sorted((self.root / 'tickets').glob('*.json'), reverse=True):
                record = self._read_json(path)
                if record.get('tenant_id') != tenant_id or account_id and record.get('created_by')!=account_id:
                    continue
                rows.append({
                    'id': record.get('id'),
                    'title': record.get('title'),
                    'status': record.get('status'),
                    'session_id': record.get('session_id'),
                    'created_at': record.get('created_at'),
                    'export_md_path': record.get('export_md_path'),
                })
                if len(rows) >= limit:
                    break
            return rows

    def latest_report_for_session(self, *, tenant_id, session_id, account_id=None):
        with self._lock:
            best = None
            for path in (self.root / 'reports').glob('*.json'):
                record = self._read_json(path)
                if record.get('tenant_id') != tenant_id or account_id and record.get('submitted_by')!=account_id:
                    continue
                if record.get('session_id') != session_id:
                    continue
                if best is None or (record.get('created_at') or '') > (best.get('created_at') or ''):
                    best = record
            return best

    def create_ticket(self, *, tenant_id, account_id, session, title=None, note=None,
                      report=None, export_md_path=None):
        with self._lock:
            tid = f'tkt_{uuid.uuid4().hex[:12]}'
            if report is not None:
                claim = {
                    'verified': report.get('verified'),
                    'pattern_id': report.get('pattern_id'),
                    'playbook_step_id': report.get('playbook_step_id'),
                    'evidence_refs': report.get('evidence_refs'),
                    'summary': report.get('summary'),
                }
                evidence_refs = list(report.get('evidence_refs') or [])
                report_ref = report.get('id')
            else:
                claim = session.get('last_claim')
                evidence_refs = [session['evidence_id']] if session.get('evidence_id') else []
                report_ref = None
            record = {
                'id': tid,
                'created_at': _now(),
                'created_by': account_id,
                'tenant_id': tenant_id,
                'session_id': session.get('id'),
                'title': title or session.get('title') or f'诊断工单 {tid}',
                'status': 'open',
                'report_ref': report_ref,
                'evidence_refs': evidence_refs,
                'claim_snapshot': claim,
                'tool_trace_ref': session.get('last_tool_trace'),
                'note': note or '',
                'export_md_path': export_md_path,
            }
            self._write_json(self.root / 'tickets' / f'{tid}.json', record)
            return record


class FeedbackStore:
    """Atomic private feedback records and short-lived prepared snapshots."""

    def __init__(self, data_dir: Path):
        if not isinstance(data_dir, Path):
            raise ValueError('invalid_data_dir')
        root = data_dir
        root.mkdir(parents=True, exist_ok=True, mode=0o700)
        if root.is_symlink():
            raise ValueError('invalid_data_dir')
        os.chmod(root, 0o700)
        self.path = root / 'feedback.sqlite3'
        if self.path.is_symlink():
            raise ValueError('invalid_feedback_store')
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(
            str(self.path), timeout=10, check_same_thread=False, isolation_level=None,
        )
        self._conn.row_factory = sqlite3.Row
        self._conn.execute('PRAGMA foreign_keys=ON')
        self._conn.execute('PRAGMA journal_mode=DELETE')
        self._conn.execute('PRAGMA synchronous=FULL')
        self._conn.execute('PRAGMA busy_timeout=10000')
        os.chmod(self.path, 0o600)
        self._conn.executescript('''
            CREATE TABLE IF NOT EXISTS feedback_prepared (
                prepared_id TEXT PRIMARY KEY,
                tenant_id TEXT NOT NULL,
                account_id TEXT NOT NULL,
                digest TEXT NOT NULL,
                snapshot_json TEXT NOT NULL,
                expires_epoch REAL NOT NULL
            );
            CREATE TABLE IF NOT EXISTS feedback_records (
                feedback_id TEXT PRIMARY KEY,
                submitter_tenant_id TEXT NOT NULL,
                submitter_account_id TEXT NOT NULL,
                receiver_tenant_id TEXT NOT NULL,
                idempotency_key TEXT NOT NULL,
                request_digest TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN ('open', 'resolved')),
                description TEXT NOT NULL,
                expected TEXT NOT NULL,
                snapshot_json TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                revision INTEGER NOT NULL,
                processing_note TEXT NOT NULL DEFAULT '',
                assignee_account_id TEXT,
                assignee_client_id TEXT,
                UNIQUE (submitter_tenant_id, submitter_account_id, idempotency_key)
            );
            CREATE INDEX IF NOT EXISTS feedback_by_receiver
                ON feedback_records(receiver_tenant_id, created_at DESC, feedback_id DESC);
            CREATE INDEX IF NOT EXISTS feedback_by_submitter
                ON feedback_records(submitter_tenant_id, submitter_account_id, created_at DESC, feedback_id DESC);
            CREATE TABLE IF NOT EXISTS feedback_materials (
                material_id TEXT PRIMARY KEY,
                prepared_id TEXT REFERENCES feedback_prepared(prepared_id) ON DELETE CASCADE,
                feedback_id TEXT REFERENCES feedback_records(feedback_id) ON DELETE CASCADE,
                tenant_id TEXT NOT NULL,
                account_id TEXT NOT NULL,
                name TEXT NOT NULL,
                version INTEGER NOT NULL,
                version_basis TEXT NOT NULL,
                source_sha256 TEXT NOT NULL,
                size INTEGER NOT NULL
            );
            CREATE INDEX IF NOT EXISTS feedback_materials_prepared
                ON feedback_materials(prepared_id, tenant_id, account_id);
            CREATE INDEX IF NOT EXISTS feedback_materials_feedback
                ON feedback_materials(feedback_id, material_id);
            CREATE TABLE IF NOT EXISTS feedback_material_chunks (
                material_id TEXT NOT NULL REFERENCES feedback_materials(material_id) ON DELETE CASCADE,
                chunk_index INTEGER NOT NULL,
                offset INTEGER NOT NULL,
                source_sha256 TEXT NOT NULL,
                content BLOB NOT NULL,
                PRIMARY KEY(material_id, chunk_index)
            );
            CREATE TABLE IF NOT EXISTS feedback_progress (
                progress_id TEXT PRIMARY KEY,
                feedback_id TEXT NOT NULL REFERENCES feedback_records(feedback_id) ON DELETE CASCADE,
                actor_account_id TEXT NOT NULL,
                actor_client_id TEXT NOT NULL DEFAULT '',
                idempotency_key TEXT NOT NULL,
                request_digest TEXT NOT NULL,
                actor_json TEXT NOT NULL,
                note TEXT NOT NULL,
                outcome TEXT NOT NULL,
                artifacts_json TEXT NOT NULL,
                tests_json TEXT NOT NULL,
                created_at TEXT NOT NULL,
                revision INTEGER NOT NULL,
                UNIQUE (feedback_id, actor_account_id, actor_client_id, idempotency_key)
            );
            CREATE INDEX IF NOT EXISTS feedback_progress_record
                ON feedback_progress(feedback_id, revision);
        ''')
        record_columns = {row['name'] for row in self._conn.execute('PRAGMA table_info(feedback_records)')}
        if 'assignee_account_id' not in record_columns:
            self._conn.execute('ALTER TABLE feedback_records ADD COLUMN assignee_account_id TEXT')
        if 'assignee_client_id' not in record_columns:
            self._conn.execute('ALTER TABLE feedback_records ADD COLUMN assignee_client_id TEXT')
    @staticmethod
    def _json(value):
        return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'))

    @staticmethod
    def _record(row):
        if row is None:
            return None
        record = dict(row)
        record['snapshot'] = json.loads(record.pop('snapshot_json'))
        return record

    @staticmethod
    def _progress_record(row):
        if row is None:
            return None
        return {
            'progress_id': row['progress_id'],
            'actor': json.loads(row['actor_json']),
            'note': row['note'],
            'outcome': row['outcome'] or None,
            'artifacts': json.loads(row['artifacts_json']),
            'tests': json.loads(row['tests_json']),
            'created_at': row['created_at'],
            'revision': row['revision'],
        }

    @staticmethod
    def _expires_at(epoch):
        return time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime(epoch))

    @staticmethod
    def _check_cancel(cancel_event):
        if cancel_event is not None and getattr(cancel_event, 'is_set', lambda: False)():
            raise ValueError('cancelled')

    def save_prepared(self, *, prepared_id, tenant_id, account_id, digest, snapshot, expires_epoch,
                      materials=(), cancel_event=None):
        now = time.time()
        snapshot_json = self._json(snapshot)
        if not isinstance(materials, (list, tuple)) or len(materials) > 50:
            raise ValueError('invalid_prepared_material')
        frozen_materials = [self._validate_prepared_material(item) for item in materials]
        if sum(item['size'] for item in frozen_materials) > 16 * 1024 * 1024:
            raise ValueError('invalid_prepared_material')
        with self._lock:
            self._conn.execute('BEGIN IMMEDIATE')
            try:
                self._check_cancel(cancel_event)
                self._conn.execute('DELETE FROM feedback_prepared WHERE expires_epoch <= ?', (now,))
                self._conn.execute(
                    '''INSERT INTO feedback_prepared
                       (prepared_id, tenant_id, account_id, digest, snapshot_json, expires_epoch)
                       VALUES (?, ?, ?, ?, ?, ?)''',
                    (prepared_id, tenant_id, account_id, digest, snapshot_json, expires_epoch),
                )
                for material in frozen_materials:
                    self._conn.execute(
                        '''INSERT INTO feedback_materials
                           (material_id, prepared_id, feedback_id, tenant_id, account_id,
                            name, version, version_basis, source_sha256, size)
                           VALUES (?, ?, NULL, ?, ?, ?, ?, ?, ?, ?)''',
                        (material['material_id'], prepared_id, tenant_id, account_id,
                         material['name'], material['version'], material['version_basis'],
                         material['source_sha256'], material['size']),
                    )
                    offset = 0
                    for index, chunk in enumerate(material['chunks']):
                        self._conn.execute(
                            '''INSERT INTO feedback_material_chunks
                               (material_id, chunk_index, offset, source_sha256, content)
                               VALUES (?, ?, ?, ?, ?)''',
                            (material['material_id'], index, offset,
                             hashlib.sha256(chunk).hexdigest(), sqlite3.Binary(chunk)),
                        )
                        offset += len(chunk)
                self._check_cancel(cancel_event)
                self._conn.execute('COMMIT')
            except Exception:
                self._conn.execute('ROLLBACK')
                raise
        return {'expires_at': self._expires_at(expires_epoch)}

    @staticmethod
    def _validate_prepared_material(item):
        if not isinstance(item, dict):
            raise ValueError('invalid_prepared_material')
        material_id = item.get('material_id')
        name = item.get('name')
        version = item.get('version')
        version_basis = item.get('version_basis')
        source_sha256 = item.get('source_sha256')
        size = item.get('size')
        chunks = item.get('chunks')
        if (not isinstance(material_id, str) or not re.fullmatch(r'mat_[a-f0-9]{24}', material_id)
                or not isinstance(name, str) or len(name) > 200
                or type(version) is not int or version < 1
                or version_basis not in {'execution', 'capture_time'}
                or not isinstance(source_sha256, str)
                or not re.fullmatch(r'[a-f0-9]{64}', source_sha256)
                or type(size) is not int or not 0 <= size <= 8 * 1024 * 1024
                or not isinstance(chunks, list)):
            raise ValueError('invalid_prepared_material')
        checked = []
        offset = 0
        digest = hashlib.sha256()
        for chunk in chunks:
            if not isinstance(chunk, bytes) or len(chunk) > 1024 * 1024:
                raise ValueError('invalid_prepared_material')
            if not chunk and size != 0:
                raise ValueError('invalid_prepared_material')
            checked.append(chunk)
            offset += len(chunk)
            digest.update(chunk)
        if size == 0:
            if checked not in ([], [b'']):
                raise ValueError('invalid_prepared_material')
            checked = []
        if offset != size or digest.hexdigest() != source_sha256:
            raise ValueError('invalid_prepared_material')
        return {
            'material_id': material_id,
            'name': name,
            'version': version,
            'version_basis': version_basis,
            'source_sha256': source_sha256,
            'size': size,
            'chunks': checked,
        }

    def find_idempotent(self, *, tenant_id, account_id, idempotency_key, request_digest):
        with self._lock:
            row = self._conn.execute(
                '''SELECT * FROM feedback_records
                   WHERE submitter_tenant_id=? AND submitter_account_id=? AND idempotency_key=?''',
                (tenant_id, account_id, idempotency_key),
            ).fetchone()
        record = self._record(row)
        if record is None:
            return None
        if record['request_digest'] != request_digest:
            raise ValueError('idempotency_conflict')
        return record

    def submit(self, *, prepared_id, digest, request_digest, tenant_id, account_id,
               receiver_tenant_id, idempotency_key, description, expected, cancel_event=None):
        now = time.time()
        created_at = _now()
        with self._lock:
            self._conn.execute('BEGIN IMMEDIATE')
            try:
                self._check_cancel(cancel_event)
                row = self._conn.execute(
                    '''SELECT * FROM feedback_records
                       WHERE submitter_tenant_id=? AND submitter_account_id=? AND idempotency_key=?''',
                    (tenant_id, account_id, idempotency_key),
                ).fetchone()
                if row is not None:
                    existing = self._record(row)
                    if existing['request_digest'] != request_digest:
                        raise ValueError('idempotency_conflict')
                    self._conn.execute('COMMIT')
                    return existing, True

                prepared = self._conn.execute(
                    '''SELECT * FROM feedback_prepared
                       WHERE prepared_id=? AND tenant_id=? AND account_id=?''',
                    (prepared_id, tenant_id, account_id),
                ).fetchone()
                if prepared is None:
                    raise ValueError('prepared_not_found')
                if prepared['expires_epoch'] <= now:
                    self._conn.execute('DELETE FROM feedback_prepared WHERE prepared_id=?', (prepared_id,))
                    raise ValueError('prepare_expired')
                snapshot_json = prepared['snapshot_json']
                if prepared['digest'] != digest:
                    raise ValueError('digest_mismatch')
                actual_digest = hashlib.sha256(snapshot_json.encode('utf-8')).hexdigest()
                if actual_digest != digest:
                    raise ValueError('digest_mismatch')

                self._check_cancel(cancel_event)
                feedback_id = f'fb_{uuid.uuid4().hex[:24]}'
                self._conn.execute(
                    '''INSERT INTO feedback_records
                       (feedback_id, submitter_tenant_id, submitter_account_id, receiver_tenant_id,
                        idempotency_key, request_digest, status, description, expected, snapshot_json,
                        created_at, updated_at, revision, processing_note)
                       VALUES (?, ?, ?, ?, ?, ?, 'open', ?, ?, ?, ?, ?, 1, '')''',
                    (feedback_id, tenant_id, account_id, receiver_tenant_id, idempotency_key,
                     request_digest, description, expected, snapshot_json, created_at, created_at),
                )
                self._conn.execute(
                    '''UPDATE feedback_materials SET feedback_id=?, prepared_id=NULL
                       WHERE prepared_id=? AND tenant_id=? AND account_id=?''',
                    (feedback_id, prepared_id, tenant_id, account_id),
                )
                self._conn.execute('DELETE FROM feedback_prepared WHERE prepared_id=?', (prepared_id,))
                self._check_cancel(cancel_event)
                saved = self._conn.execute(
                    'SELECT * FROM feedback_records WHERE feedback_id=?', (feedback_id,),
                ).fetchone()
                self._conn.execute('COMMIT')
                return self._record(saved), False
            except Exception:
                self._conn.execute('ROLLBACK')
                raise

    def list_feedback(self, *, tenant_id, account_id, receiver_scope, limit, cursor=None,
                      origin_kind=None, client_scope=None):
        if origin_kind is not None and origin_kind not in ORIGIN_KINDS:
            raise ValueError('invalid_origin_kind')
        if client_scope:
            client_id = client_scope.get('client_id')
            client_tenant_id = client_scope.get('tenant_id')
            if not isinstance(client_id, str) or not client_id or client_tenant_id != tenant_id:
                raise ValueError('invalid_client_scope')
            scope = '''( (submitter_tenant_id=? AND submitter_account_id=?)
                       OR (receiver_tenant_id=? AND assignee_account_id=? AND assignee_client_id=?)'''
            params = [tenant_id, account_id, tenant_id, account_id, client_id]
            if client_scope.get('platform_admin') is True:
                scope += ' OR receiver_tenant_id=?'
                params.append(tenant_id)
            scope += ')'
        elif receiver_scope:
            # Managers see the receiving tenant's queue plus their own receipts.
            # Keep both scopes in one query so overlap is naturally deduplicated.
            scope = '(receiver_tenant_id=? OR (submitter_tenant_id=? AND submitter_account_id=?))'
            params = [tenant_id, tenant_id, account_id]
        else:
            scope = 'submitter_tenant_id=? AND submitter_account_id=?'
            params = [tenant_id, account_id]
        with self._lock:
            cursor_row = None
            if cursor:
                cursor_row = self._conn.execute(
                    f'SELECT created_at, feedback_id FROM feedback_records WHERE {scope} AND feedback_id=?',
                    (*params, cursor),
                ).fetchone()
                if cursor_row is None:
                    raise ValueError('invalid_cursor')

            scan_after = cursor_row
            matches = []
            batch_size = 128
            while len(matches) <= limit:
                where = scope
                query_params = list(params)
                if scan_after is not None:
                    where += ' AND (created_at < ? OR (created_at = ? AND feedback_id < ?))'
                    query_params.extend((
                        scan_after['created_at'], scan_after['created_at'], scan_after['feedback_id'],
                    ))
                rows = self._conn.execute(
                    f'''SELECT * FROM feedback_records WHERE {where}
                        ORDER BY created_at DESC, feedback_id DESC LIMIT ?''',
                    (*query_params, batch_size),
                ).fetchall()
                if not rows:
                    break
                for row in rows:
                    scan_after = row
                    record = self._record(row)
                    origin = classify_origin(record['snapshot'])
                    if origin_kind is None or origin['category'] == origin_kind:
                        matches.append((row, record, origin))
                        if len(matches) > limit:
                            break
                if len(matches) > limit or len(rows) < batch_size:
                    break

        has_more = len(matches) > limit
        selected = matches[:limit]
        items = []
        for _, record, origin in selected:
            snapshot = record['snapshot']
            items.append({
                'feedback_id': record['feedback_id'],
                'status': record['status'],
                'description_preview': record['description'][:180],
                'submitter': {'tenant_id': record['submitter_tenant_id'],
                              'account_id': record['submitter_account_id'], 'name': None},
                'source': snapshot.get('source'),
                'origin': origin,
                'created_at': record['created_at'],
                'updated_at': record['updated_at'],
                'revision': record['revision'],
                'assignee': self._assignee(record),
            })
        return {
            'items': items,
            'next_cursor': selected[-1][0]['feedback_id'] if has_more and selected else None,
        }

    def get_feedback(self, feedback_id):
        if not isinstance(feedback_id, str) or not re.fullmatch(r'fb_[a-f0-9]{24}', feedback_id):
            return None
        with self._lock:
            row = self._conn.execute(
                'SELECT * FROM feedback_records WHERE feedback_id=?', (feedback_id,),
            ).fetchone()
        record = self._record(row)
        if record is not None:
            with self._lock:
                progress = self._conn.execute(
                    'SELECT * FROM feedback_progress WHERE feedback_id=? ORDER BY revision, progress_id',
                    (feedback_id,),
                ).fetchall()
            record['progress'] = [self._progress_record(item) for item in progress]
            record['assignee'] = self._assignee(record)
        return record

    @staticmethod
    def _assignee(record):
        account_id = record.get('assignee_account_id')
        client_id = record.get('assignee_client_id')
        if not account_id and not client_id:
            return None
        return {'account_id': account_id, 'client_id': client_id}

    def assign_feedback(self, *, feedback_id, receiver_tenant_id, expected_revision,
                        assignee_account_id, assignee_client_id, cancel_event=None):
        now = _now()
        with self._lock:
            self._conn.execute('BEGIN IMMEDIATE')
            try:
                self._check_cancel(cancel_event)
                row = self._conn.execute(
                    'SELECT * FROM feedback_records WHERE feedback_id=? AND receiver_tenant_id=?',
                    (feedback_id, receiver_tenant_id),
                ).fetchone()
                if row is None:
                    raise ValueError('feedback_not_found')
                if row['revision'] != expected_revision:
                    raise ValueError('revision_conflict')
                self._conn.execute(
                    '''UPDATE feedback_records SET assignee_account_id=?, assignee_client_id=?,
                       revision=revision+1, updated_at=? WHERE feedback_id=? AND revision=?''',
                    (assignee_account_id, assignee_client_id, now, feedback_id, expected_revision),
                )
                if self._conn.execute('SELECT changes()').fetchone()[0] != 1:
                    raise ValueError('revision_conflict')
                saved = self._conn.execute(
                    'SELECT * FROM feedback_records WHERE feedback_id=?', (feedback_id,),
                ).fetchone()
                self._check_cancel(cancel_event)
                self._conn.execute('COMMIT')
                return self._record(saved)
            except Exception:
                self._conn.execute('ROLLBACK')
                raise

    def material(self, *, feedback_id, material_id):
        with self._lock:
            row = self._conn.execute(
                '''SELECT * FROM feedback_materials WHERE feedback_id=? AND material_id=?''',
                (feedback_id, material_id),
            ).fetchone()
            if row is None:
                return None
            chunks = self._conn.execute(
                '''SELECT chunk_index, offset, source_sha256, content
                   FROM feedback_material_chunks WHERE material_id=? ORDER BY chunk_index''',
                (material_id,),
            ).fetchall()
        parts = []
        offset = 0
        digest = hashlib.sha256()
        for index, chunk in enumerate(chunks):
            content = bytes(chunk['content'])
            if (chunk['chunk_index'] != index or chunk['offset'] != offset
                    or hashlib.sha256(content).hexdigest() != chunk['source_sha256']):
                raise ValueError('material_integrity_error')
            parts.append(content)
            digest.update(content)
            offset += len(content)
        raw = b''.join(parts)
        if offset != row['size'] or digest.hexdigest() != row['source_sha256']:
            raise ValueError('material_integrity_error')
        metadata = {
            'material_id': row['material_id'], 'name': row['name'],
            'version': row['version'], 'version_basis': row['version_basis'],
            'source_sha256': row['source_sha256'], 'size': row['size'],
        }
        return metadata, raw

    def append_progress(self, *, feedback_id, actor_account_id, actor_client_id,
                        request_digest, idempotency_key, actor, note, outcome,
                        artifacts, tests, expected_revision, cancel_event=None):
        now = _now()
        client = actor_client_id or ''
        with self._lock:
            self._conn.execute('BEGIN IMMEDIATE')
            try:
                self._check_cancel(cancel_event)
                prior = self._conn.execute(
                    '''SELECT * FROM feedback_progress WHERE feedback_id=? AND actor_account_id=?
                       AND actor_client_id=? AND idempotency_key=?''',
                    (feedback_id, actor_account_id, client, idempotency_key),
                ).fetchone()
                if prior is not None:
                    if prior['request_digest'] != request_digest:
                        raise ValueError('idempotency_conflict')
                    self._conn.execute('COMMIT')
                    return self._progress_record(prior), True
                row = self._conn.execute(
                    'SELECT * FROM feedback_records WHERE feedback_id=?', (feedback_id,),
                ).fetchone()
                if row is None:
                    raise ValueError('feedback_not_found')
                if row['revision'] != expected_revision:
                    raise ValueError('revision_conflict')
                revision = expected_revision + 1
                progress_id = f'fp_{uuid.uuid4().hex[:24]}'
                self._conn.execute(
                    '''INSERT INTO feedback_progress
                       (progress_id, feedback_id, actor_account_id, actor_client_id, idempotency_key,
                        request_digest, actor_json, note, outcome, artifacts_json, tests_json,
                        created_at, revision) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)''',
                    (progress_id, feedback_id, actor_account_id, client, idempotency_key,
                     request_digest, self._json(actor), note, outcome, self._json(artifacts),
                     self._json(tests), now, revision),
                )
                self._conn.execute(
                    'UPDATE feedback_records SET revision=?, updated_at=? WHERE feedback_id=? AND revision=?',
                    (revision, now, feedback_id, expected_revision),
                )
                if self._conn.execute('SELECT changes()').fetchone()[0] != 1:
                    raise ValueError('revision_conflict')
                saved = self._conn.execute(
                    'SELECT * FROM feedback_progress WHERE progress_id=?', (progress_id,),
                ).fetchone()
                self._check_cancel(cancel_event)
                self._conn.execute('COMMIT')
                return self._progress_record(saved), False
            except Exception:
                self._conn.execute('ROLLBACK')
                raise

    def update_feedback(self, *, feedback_id, receiver_tenant_id, expected_revision, status, processing_note,
                        cancel_event=None):
        now = _now()
        with self._lock:
            self._conn.execute('BEGIN IMMEDIATE')
            try:
                self._check_cancel(cancel_event)
                row = self._conn.execute(
                    '''SELECT * FROM feedback_records
                       WHERE feedback_id=? AND receiver_tenant_id=?''',
                    (feedback_id, receiver_tenant_id),
                ).fetchone()
                if row is None:
                    raise ValueError('feedback_not_found')
                if row['revision'] != expected_revision:
                    raise ValueError('revision_conflict')
                self._check_cancel(cancel_event)
                new_revision = expected_revision + 1
                self._conn.execute(
                    '''UPDATE feedback_records SET status=?, processing_note=?, revision=?, updated_at=?
                       WHERE feedback_id=? AND receiver_tenant_id=? AND revision=?''',
                    (status, processing_note, new_revision, now,
                     feedback_id, receiver_tenant_id, expected_revision),
                )
                if self._conn.execute('SELECT changes()').fetchone()[0] != 1:
                    raise ValueError('revision_conflict')
                self._check_cancel(cancel_event)
                saved = self._conn.execute(
                    'SELECT * FROM feedback_records WHERE feedback_id=?', (feedback_id,),
                ).fetchone()
                self._conn.execute('COMMIT')
                return self._record(saved)
            except Exception:
                self._conn.execute('ROLLBACK')
                raise

    def close(self):
        with self._lock:
            self._conn.close()
