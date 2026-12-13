"""Model-free problem feedback flow backed by the plugin's private store."""
from __future__ import annotations

import base64
import binascii
from collections.abc import Mapping
from datetime import datetime, timedelta, timezone
import hashlib
import json
import math
import re
import uuid
from urllib.parse import urlsplit

from .feedback_context import ORIGIN_KINDS, build_ai_context, classify_origin
from .store import FeedbackStore


_FEEDBACK_OPERATIONS = frozenset({
    'feedback.prepare', 'feedback.submit', 'feedback.list',
    'feedback.get', 'feedback.update', 'feedback.assign', 'feedback.progress',
    'feedback.material.read', 'feedback.contract', 'feedback.clients',
})
_CLIENT_OPERATIONS = frozenset({
    'feedback.contract', 'feedback.list', 'feedback.get',
    'feedback.material.read', 'feedback.progress',
})
_SECRET_KEY_RE = re.compile(
    r'(secret|token|password|passwd|credential|authorization|api[_-]?key|private[_-]?key|access[_-]?key|session[_-]?cookie)',
    re.IGNORECASE,
)
_PREPARE_FIELDS = frozenset({'operation', 'source', 'location', 'selection', 'selections', 'capture_mode', 'context_turns', 'material_mode'})
_SOURCE_FIELDS = frozenset({'conversation_id', 'message_id', 'run_id'})
_LOCATION_FIELDS = frozenset({'route', 'title'})
_SELECTION_FIELDS = frozenset({
    'text', 'selector', 'tag_name', 'selection_mode', 'mode', 'label',
    'truncated', 'position_limited', 'start', 'end', 'row', 'column', 'comment', 'expected', 'region',
})
_SUBMIT_FIELDS = frozenset({
    'operation', 'prepared_id', 'digest', 'idempotency_key', 'description', 'expected',
})
_LIST_FIELDS = frozenset({'operation', 'limit', 'cursor', 'origin_kind'})
_GET_FIELDS = frozenset({'operation', 'feedback_id'})
_UPDATE_FIELDS = frozenset({
    'operation', 'feedback_id', 'expected_revision', 'status', 'processing_note',
})
_ASSIGN_FIELDS = frozenset({
    'operation', 'feedback_id', 'expected_revision', 'assignee_account_id', 'assignee_client_id',
})
_PROGRESS_FIELDS = frozenset({
    'operation', 'feedback_id', 'expected_revision', 'idempotency_key', 'note', 'outcome',
    'artifacts', 'tests',
})
_MATERIAL_READ_FIELDS = frozenset({
    'operation', 'feedback_id', 'material_id', 'offset', 'max_bytes', 'expected_sha256',
})
_CONTRACT_FIELDS = frozenset({'operation'})
_CLIENT_LIST_SOURCES = ('fde-task-management', 'diagnostics')
_MAX_DIRECTORY_CLIENTS = 100
_MAX_PREPARED_BYTES = 256 * 1024
_MAX_MATERIALS = 50
_MAX_MATERIAL_BYTES = 8 * 1024 * 1024
_MAX_TOTAL_MATERIAL_BYTES = 16 * 1024 * 1024
_PREPARED_TTL_SECONDS = 15 * 60
_ID_RE = re.compile(r'^[A-Za-z0-9_-]{1,160}$')
_DIGEST_RE = re.compile(r'^[0-9a-f]{64}$')
_IDEMPOTENCY_RE = re.compile(r'^[A-Za-z0-9._:-]{1,128}$')
_SECRET_TEXT_PATTERNS = (
    re.compile(r'(?i)\bBearer\s+[A-Za-z0-9._~+/=-]+'),
    re.compile(r'(?i)\b(?:authorization|api[_-]?key|access[_-]?token|token|password|passwd|secret)\s*([=:])\s*([^\s,;]+)'),
    re.compile(r'\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b'),
)


class FeedbackFailure(Exception):
    def __init__(self, code: str, message: str):
        self.code = code
        self.message = message
        super().__init__(code)


def _canonical_json(value) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'))


def _digest(value) -> str:
    return hashlib.sha256(_canonical_json(value).encode('utf-8')).hexdigest()


def _error(code: str, message: str) -> dict:
    response = {'ok': False, 'result': None, 'error': {'code': code, 'message': message}}
    # Hosted ASGI maps explicit business absence to HTTP 404 using this
    # compatibility field; keep the stable plugin error envelope as well.
    if code == 'not_found':
        response['code'] = code
    return response


def _text(value, field: str, maximum: int, *, required=False, strip=False):
    if value is None and not required:
        return None
    if not isinstance(value, str):
        raise FeedbackFailure('invalid_input', f'{field} 必须是文本')
    result = value.strip() if strip else value
    if required and not result:
        raise FeedbackFailure('invalid_input', f'{field} 不能为空')
    if len(result) > maximum:
        raise FeedbackFailure('size_limit', f'{field} 超出长度限制')
    return result


def _optional_number(value, field: str):
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value < 0 or value > 10_000_000:
        raise FeedbackFailure('invalid_input', f'{field} 无效')
    return value


def _strict_fields(value: Mapping, allowed, name: str):
    extra = set(value) - set(allowed)
    if extra:
        raise FeedbackFailure('invalid_input', f'{name} 含不支持的字段')


def _redact_text(value: str) -> str:
    result = value
    for pattern in _SECRET_TEXT_PATTERNS:
        if pattern.groups == 2:
            result = pattern.sub(lambda match: f'{match.group(0).split(match.group(1), 1)[0]}{match.group(1)}[redacted]', result)
        else:
            result = pattern.sub('[redacted]', result)
    return result


def _redact_strings(value):
    if isinstance(value, str):
        return _redact_text(value)
    if isinstance(value, list):
        return [_redact_strings(item) for item in value]
    if isinstance(value, dict):
        return {key: _redact_strings(item) for key, item in value.items()}
    return value


def _redact_sensitive_fields(value):
    """Redact secret-bearing fields without loading the retired diagnostics store."""
    if isinstance(value, Mapping):
        return {
            key: '[redacted]' if isinstance(key, str) and _SECRET_KEY_RE.search(key)
            else _redact_sensitive_fields(item)
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [_redact_sensitive_fields(item) for item in value]
    return value


def _normalise_missing(value):
    if not isinstance(value, list):
        return []
    result = []
    for item in value[:64]:
        if isinstance(item, Mapping):
            name = item.get('item')
            reason = item.get('reason')
        else:
            name, reason = item, 'unavailable'
        if not isinstance(name, str) or not name:
            continue
        result.append({
            'item': name[:128],
            'reason': reason[:256] if isinstance(reason, str) and reason else 'unavailable',
        })
    return result


def _safe_id_list(value, field):
    if not isinstance(value, list) or len(value) > 20:
        raise FeedbackFailure('conversation_evidence_unavailable', f'{field}格式无效')
    result = []
    for item in value:
        if not isinstance(item, str) or not item or len(item) > 160:
            raise FeedbackFailure('conversation_evidence_unavailable', f'{field}格式无效')
        result.append(item)
    return result


def _normalise_extraction_results(value):
    if value is None:
        return []
    if not isinstance(value, list) or len(value) > 8:
        raise FeedbackFailure('conversation_evidence_unavailable', '历史提取结果超出限制')
    allowed_extraction = {'schema_version', 'status', 'engine', 'validation', 'warnings', 'omitted', 'coverage'}
    allowed_engine = {'name', 'version'}
    allowed_validation = {'structure', 'human'}
    allowed_position = {
        'page', 'start', 'end', 'offset', 'row', 'column', 'sheet', 'range', 'slide', 'shape',
        'body_index', 'part', 'scope', 'bbox',
    }
    allowed_coverage = {
        'unit', 'total', 'returned', 'start', 'end', 'next', 'truncated', 'page_kinds',
        'pending', 'sheet', 'scope', 'formula_count', 'unresolved_formula_count',
    }
    results = []
    total_bytes = 0
    for item in value:
        if not isinstance(item, Mapping):
            raise FeedbackFailure('conversation_evidence_unavailable', '历史提取结果格式无效')
        extraction = item.get('extraction')
        if not isinstance(extraction, Mapping) or set(extraction) - allowed_extraction:
            raise FeedbackFailure('conversation_evidence_unavailable', '历史提取结果格式无效')
        if extraction.get('schema_version') != 1 or extraction.get('status') not in {
                'complete', 'partial', 'needs_ocr', 'failed'}:
            raise FeedbackFailure('conversation_evidence_unavailable', '历史提取结果格式无效')
        engine = extraction.get('engine')
        validation = extraction.get('validation')
        if (not isinstance(engine, Mapping) or set(engine) - allowed_engine
                or not isinstance(validation, Mapping) or set(validation) - allowed_validation
                or validation.get('structure') not in {'performed', 'not_performed'}
                or validation.get('human') not in {'performed', 'not_performed'}):
            raise FeedbackFailure('conversation_evidence_unavailable', '历史提取结果格式无效')
        clean = {
            'schema_version': 1,
            'status': extraction['status'],
            'engine': {key: engine.get(key) for key in ('name', 'version') if key in engine},
            'validation': {key: validation.get(key) for key in ('structure', 'human')},
        }
        for list_name in ('warnings', 'omitted', 'coverage'):
            entries = extraction.get(list_name, [])
            if not isinstance(entries, list) or len(entries) > 20:
                raise FeedbackFailure('conversation_evidence_unavailable', '历史提取结果格式无效')
            clean_entries = []
            for entry in entries:
                if not isinstance(entry, Mapping):
                    raise FeedbackFailure('conversation_evidence_unavailable', '历史提取结果格式无效')
                allowed = allowed_coverage if list_name == 'coverage' else {'kind', 'code', 'reason', 'next_step', 'position'}
                if set(entry) - allowed:
                    raise FeedbackFailure('conversation_evidence_unavailable', '历史提取结果格式无效')
                clean_entry = {}
                for key, field_value in entry.items():
                    if key == 'page_kinds':
                        if (list_name != 'coverage' or not isinstance(field_value, list)
                                or len(field_value) > 20
                                or any(not isinstance(kind, str) or len(kind) > 64 for kind in field_value)):
                            raise FeedbackFailure('conversation_evidence_unavailable', '历史提取结果格式无效')
                        clean_entry[key] = list(field_value)
                        continue
                    if key == 'position':
                        if not isinstance(field_value, Mapping) or set(field_value) - allowed_position:
                            raise FeedbackFailure('conversation_evidence_unavailable', '历史提取结果格式无效')
                        position = {}
                        for pos_key, pos_value in field_value.items():
                            if pos_key == 'bbox':
                                if (not isinstance(pos_value, list) or len(pos_value) > 8
                                        or any(type(number) not in (int, float) for number in pos_value)):
                                    raise FeedbackFailure('conversation_evidence_unavailable', '历史提取结果格式无效')
                            elif type(pos_value) not in (str, int, float, bool) and pos_value is not None:
                                raise FeedbackFailure('conversation_evidence_unavailable', '历史提取结果格式无效')
                            position[pos_key] = pos_value
                        clean_entry[key] = position
                    elif type(field_value) not in (str, int, float, bool) and field_value is not None:
                        raise FeedbackFailure('conversation_evidence_unavailable', '历史提取结果格式无效')
                    else:
                        clean_entry[key] = field_value
                clean_entries.append(clean_entry)
            clean[list_name] = clean_entries
        encoded = _canonical_json(clean).encode('utf-8')
        if len(encoded) > 16 * 1024:
            raise FeedbackFailure('conversation_evidence_unavailable', '历史提取结果超出限制')
        total_bytes += len(encoded)
        if total_bytes > 64 * 1024:
            raise FeedbackFailure('conversation_evidence_unavailable', '历史提取结果总量超出限制')
        run_id = _text(item.get('run_id'), 'extraction.run_id', 160, required=True, strip=True)
        message_id = _text(item.get('message_id'), 'extraction.message_id', 160, required=True, strip=True)
        source_sha256 = item.get('source_sha256')
        if not isinstance(source_sha256, str) or not _DIGEST_RE.fullmatch(source_sha256):
            raise FeedbackFailure('conversation_evidence_unavailable', '历史提取结果摘要无效')
        scope = item.get('scope')
        results.append({
            'run_id': run_id, 'message_id': message_id, 'source_sha256': source_sha256,
            'scope': scope if isinstance(scope, str) and len(scope) <= 200 else 'not_reported',
            'extraction': clean,
        })
    return results


def _normalise_materials(value, *, host_principal=None, services=None):
    if not isinstance(value, list) or len(value) > _MAX_MATERIALS:
        raise FeedbackFailure('size_limit', '现场材料数量超出限制')
    materials, missing, frozen = [], [], []
    frozen_bytes = 0
    for item in value:
        if not isinstance(item, Mapping):
            raise FeedbackFailure('conversation_evidence_unavailable', '业务现场材料格式无效')
        access = item.get('access')
        if access not in {'readable', 'metadata_only', 'reference', 'source_changed'}:
            raise FeedbackFailure('conversation_evidence_unavailable', '业务现场材料权限格式无效')
        file_id = _text(item.get('file_id'), 'material.file_id', 100, required=True, strip=True)
        name = _text(item.get('name', ''), 'material.name', 200, strip=True) or ''
        material = {'file_id': file_id, 'name': name, 'access': access}
        if access in {'reference', 'source_changed'}:
            material.pop('file_id', None)
        extraction_results = _normalise_extraction_results(item.get('extraction_results'))
        if extraction_results:
            material['extraction_results'] = extraction_results
        for key in ('related_message_ids', 'related_run_ids'):
            if key in item:
                material[key] = _safe_id_list(item[key], f'material.{key}')
        version_basis = item.get('version_basis')
        if version_basis is not None:
            if version_basis not in {'execution', 'capture_time'}:
                raise FeedbackFailure('conversation_evidence_unavailable', '材料版本依据无效')
            material['version_basis'] = version_basis
        size = item.get('size')
        if size is not None:
            if isinstance(size, bool) or not isinstance(size, int) or size < 0 or size > 1_000_000_000:
                raise FeedbackFailure('conversation_evidence_unavailable', '业务现场材料大小无效')
            material['size'] = size
        version = item.get('version')
        if version is not None:
            if isinstance(version, bool) or not isinstance(version, int) or version < 1:
                raise FeedbackFailure('conversation_evidence_unavailable', '业务现场材料版本无效')
            material['version'] = version
        source_sha256 = item.get('source_sha256')
        if source_sha256 is not None:
            if not isinstance(source_sha256, str) or not re.fullmatch(r'[a-fA-F0-9]{64}', source_sha256):
                raise FeedbackFailure('conversation_evidence_unavailable', '业务现场材料摘要无效')
            material['source_sha256'] = source_sha256.lower()

        if access == 'source_changed':
            missing.append({'item': f'material:{file_id}', 'reason': 'source_changed'})
            material['access'] = 'unavailable'
            materials.append(material)
            continue
        if access == 'metadata_only':
            materials.append(material)
            missing.append({'item': f'material:{file_id}', 'reason': 'metadata_only'})
            continue

        if size is None or version is None or source_sha256 is None:
            raise FeedbackFailure('conversation_evidence_unavailable', '业务现场材料正文或版本信息缺失')
        if size > _MAX_MATERIAL_BYTES or frozen_bytes + size > _MAX_TOTAL_MATERIAL_BYTES:
            material['access'] = 'unavailable'
            materials.append(material)
            missing.append({'item': f'material:{file_id}', 'reason': 'feedback_material_budget_exceeded'})
            continue
        raw = None
        if access == 'reference':
            ref = item.get('source_ref')
            if (not isinstance(ref, Mapping) or set(ref) != {'kind', 'fid'}
                    or ref.get('kind') != 'library_file' or ref.get('fid') != file_id):
                raise FeedbackFailure('conversation_evidence_unavailable', '材料引用格式无效')
            source_service = (services or {}).get('file_sources') if isinstance(services, Mapping) else None
            invoke = getattr(source_service, 'invoke', None)
            if not callable(invoke):
                material['access'] = 'unavailable'
                materials.append(material)
                missing.append({'item': f'material:{file_id}', 'reason': 'source_unavailable'})
                continue
            try:
                described = invoke({'action': 'describe', 'source_ref': dict(ref)}, host_principal)
                if (not isinstance(described, Mapping) or described.get('source_ref') != dict(ref)
                        or described.get('version') != version
                        or described.get('source_sha256') != source_sha256.lower()
                        or described.get('size') != size):
                    material['access'] = 'unavailable'
                    materials.append(material)
                    missing.append({'item': f'material:{file_id}', 'reason': 'source_changed'})
                    continue
                parts = []
                offset = 0
                while offset < size or (size == 0 and offset == 0):
                    block = invoke({
                        'action': 'read', 'source_ref': dict(ref), 'offset': offset,
                        'max_bytes': 1024 * 1024,
                        'expected_source_sha256': source_sha256.lower(),
                        'expected_version': version,
                    }, host_principal)
                    if (not isinstance(block, Mapping) or block.get('source_ref') != dict(ref)
                            or block.get('offset') != offset
                            or block.get('source_sha256') != source_sha256.lower()
                            or block.get('version') != version or block.get('size') != size):
                        raise ValueError('source_changed')
                    encoded = block.get('content_base64')
                    if not isinstance(encoded, str):
                        raise ValueError('source_unavailable')
                    chunk = base64.b64decode(encoded, validate=True)
                    next_offset = block.get('next_offset')
                    if (not isinstance(next_offset, int) or next_offset != offset + len(chunk)
                            or next_offset > size or (not chunk and not block.get('eof'))):
                        raise ValueError('source_unavailable')
                    parts.append(chunk)
                    offset = next_offset
                    if block.get('eof') is True:
                        break
                raw = b''.join(parts)
                if len(raw) != size or hashlib.sha256(raw).hexdigest() != source_sha256.lower():
                    raise ValueError('source_changed')
            except Exception as exc:
                reason = str(exc) if str(exc) in {'source_changed', 'source_unavailable'} else 'source_unavailable'
                material['access'] = 'unavailable'
                materials.append(material)
                missing.append({'item': f'material:{file_id}', 'reason': reason})
                continue
        else:
            encoded = item.get('content_base64')
            if not isinstance(encoded, str):
                raise FeedbackFailure('conversation_evidence_unavailable', '业务现场材料正文缺失')
            try:
                raw = base64.b64decode(encoded, validate=True)
            except (binascii.Error, ValueError, TypeError):
                raise FeedbackFailure('conversation_evidence_unavailable', '业务现场材料编码无效') from None
            if len(raw) != size or hashlib.sha256(raw).hexdigest() != source_sha256.lower():
                raise FeedbackFailure('conversation_evidence_unavailable', '业务现场材料摘要校验失败')
        if raw is None or len(raw) != size:
            raise FeedbackFailure('conversation_evidence_unavailable', '业务现场材料大小校验失败')
        material_id = f'mat_{uuid.uuid4().hex[:24]}'
        material.update({
            'access': 'frozen', 'material_id': material_id,
            'source_sha256': source_sha256.lower(), 'version': version,
            'size': size, 'version_basis': version_basis or 'execution',
        })
        material.pop('file_id', None)
        materials.append(material)
        frozen.append({
            'material_id': material_id, 'name': name, 'version': version,
            'version_basis': version_basis or 'execution',
            'source_sha256': source_sha256.lower(), 'size': size,
            'chunks': [raw[offset:offset + 1024 * 1024] for offset in range(0, len(raw), 1024 * 1024)],
        })
        frozen_bytes += size
    return materials, missing, frozen


def _field(value, name, default=None):
    return value.get(name, default) if isinstance(value, Mapping) else getattr(value, name, default)


def _services(context):
    value = _field(context, 'services', {})
    return value if isinstance(value, Mapping) else {}


class FeedbackService:
    """Validate public feedback operations and preserve trusted host identity."""

    def __init__(self, store: FeedbackStore, context):
        self.store = store
        self.context = context
        self.services = _services(context)
        metadata = _field(_field(context, 'manifest'), 'metadata', {})
        access = _field(metadata, 'client_access', {})
        source = _field(access, 'registration_source')
        trusted = _field(access, 'trusted_sources', [])
        self.client_sources = ((source,) if isinstance(source, str) and source
                               and isinstance(trusted, list) and source in trusted
                               else _CLIENT_LIST_SOURCES)

    @staticmethod
    def supports(operation) -> bool:
        return isinstance(operation, str) and operation in _FEEDBACK_OPERATIONS

    def handle(self, payload, host_principal, plugin_principal, config=None, cancel_event=None):
        if not isinstance(payload, Mapping):
            return _error('invalid_input', 'payload 必须是对象')
        operation = payload.get('operation') if 'operation' in payload else payload.get('action')
        if not self.supports(operation):
            return _error('not_implemented', '未实现的问题反馈操作')
        client = payload.get('client')
        if 'action' in payload and client is None:
            return _error('forbidden', 'action请求必须通过已批准的客户端身份')
        if 'action' in payload and payload.get('action') != operation:
            return _error('invalid_input', 'action与operation必须一致')
        if 'payload' in payload:
            return _error('invalid_input', '不接受嵌套payload')
        if client is not None:
            if (not isinstance(client, Mapping)
                    or set(client) - {'name', 'tool', 'conversation', 'grant_id', 'client_id', 'client_name', 'user'}
                    or not isinstance(client.get('client_id'), str) or not client.get('client_id')
                    or not isinstance(client.get('grant_id'), str) or not client.get('grant_id')
                    or not isinstance(host_principal, Mapping)
                    and not all(hasattr(host_principal, field) for field in ('tenant_id', 'account_id'))
                    or _field(host_principal, 'tenant_id') != plugin_principal.tenant_id
                    or _field(host_principal, 'account_id') != plugin_principal.account_id):
                return _error('forbidden', '客户端身份无效')
            if 'diagnostics.process' not in plugin_principal.permissions:
                return _error('forbidden', '客户端调用需要平台授权的处理权限')
            if operation not in _CLIENT_OPERATIONS:
                return _error('forbidden', '客户端未获准调用此操作')
        operation_payload = {key: value for key, value in payload.items() if key not in {'action', 'client'}}
        try:
            if self._cancelled(cancel_event):
                raise FeedbackFailure('cancelled', '请求已取消')
            if operation == 'feedback.prepare':
                result = self._prepare(operation_payload, host_principal, plugin_principal, cancel_event)
            elif operation == 'feedback.submit':
                result = self._submit(operation_payload, host_principal, plugin_principal, config, cancel_event)
            elif operation == 'feedback.list':
                result = self._list(operation_payload, plugin_principal, client, host_principal)
            elif operation == 'feedback.get':
                result = self._get(operation_payload, plugin_principal, client, host_principal)
            elif operation == 'feedback.assign':
                result = self._assign(operation_payload, host_principal, plugin_principal, cancel_event)
            elif operation == 'feedback.clients':
                result = self._clients(operation_payload, host_principal, plugin_principal, config)
            elif operation == 'feedback.progress':
                result = self._progress(operation_payload, plugin_principal, client, cancel_event)
            elif operation == 'feedback.material.read':
                result = self._material_read(operation_payload, plugin_principal, client)
            elif operation == 'feedback.contract':
                result = self._contract(operation_payload, config)
            else:
                result = self._update(operation_payload, plugin_principal, cancel_event)
            return {'ok': True, 'result': result, 'error': None}
        except FeedbackFailure as exc:
            return _error(exc.code, exc.message)
        except ValueError as exc:
            code = str(exc)
            if code in {
                'prepare_expired', 'prepared_not_found', 'digest_mismatch',
                'idempotency_conflict', 'revision_conflict', 'invalid_cursor',
                'feedback_not_found', 'cancelled', 'material_integrity_error',
            }:
                messages = {
                    'prepare_expired': '现场准备已过期，请重新准备',
                    'prepared_not_found': '现场准备不存在或不属于当前账号',
                    'digest_mismatch': '现场摘要不匹配，未保存反馈',
                    'idempotency_conflict': '幂等键已用于另一份反馈内容',
                    'revision_conflict': '反馈已被其他管理员更新，请刷新后重试',
                    'invalid_cursor': '分页游标无效',
                    'feedback_not_found': '反馈不存在',
                    'cancelled': '请求已取消',
                    'material_integrity_error': '冻结材料完整性校验失败',
                }
                return _error(code, messages[code])
            return _error('invalid_input', '请求无效')
        except Exception:
            return _error('feedback_service_unavailable', '问题反馈服务暂不可用')

    def _prepare(self, payload, host_principal, plugin_principal, cancel_event=None):
        _strict_fields(payload, _PREPARE_FIELDS, 'prepare')
        source = self._normalise_source(payload.get('source'))
        location = self._normalise_location(payload.get('location'))
        selection = self._normalise_selection(payload.get('selection'))
        capture_mode = payload.get('capture_mode', 'verified')
        if capture_mode not in {'verified', 'reported_only'}:
            raise FeedbackFailure('invalid_input', 'capture_mode 无效')
        raw_marks = payload.get('selections', [])
        if not isinstance(raw_marks, list) or len(raw_marks) > 20:
            raise FeedbackFailure('invalid_input', '最多记录20处标记')
        marks = []
        for mark in raw_marks:
            if not isinstance(mark, Mapping):
                raise FeedbackFailure('invalid_input', '标记必须是对象')
            _strict_fields(mark, {'selection', 'source', 'location'}, '标记')
            safe_selection = self._normalise_selection(mark.get('selection'))
            if safe_selection is not None:
                marks.append({
                    'selection': safe_selection,
                    'reported_source': self._reported_source(self._normalise_source(mark.get('source'))),
                    'location': self._normalise_location(mark.get('location')),
                })
        if selection is None and marks:
            selection = marks[-1]['selection']
        context_turns = payload.get('context_turns', 3)
        if isinstance(context_turns, bool) or not isinstance(context_turns, int) or not 1 <= context_turns <= 3:
            raise FeedbackFailure('invalid_input', 'context_turns必须在1到3之间')
        material_mode = payload.get('material_mode', 'references')
        if material_mode not in {'inline', 'references'}:
            raise FeedbackFailure('invalid_input', 'material_mode无效')
        reported_source = self._reported_source(source)
        capture = None
        missing = []
        metadata_only = False
        explicit_run = bool(source and source.get('run_id'))
        if capture_mode == 'reported_only':
            missing.append({'item': 'business_source', 'reason': 'user_reported_only'})
        elif source is None:
            missing.append({'item': 'business_source', 'reason': 'not_provided'})
        elif explicit_run and not source.get('conversation_id'):
            raise FeedbackFailure('evidence_not_found', '显式运行缺少会话来源，不能降级为用户报告')
        elif not source.get('conversation_id') or (not explicit_run and not source.get('message_id')):
            missing.append({'item': 'business_source', 'reason': 'source_unverified'})
        else:
            provider = self.services.get('conversation_evidence')
            method = getattr(provider, 'capture', None)
            if not callable(method):
                raise FeedbackFailure('conversation_evidence_unavailable', '业务现场服务暂不可用')
            request = {
                'conversation_id': source['conversation_id'],
                'context_turns': context_turns,
                'material_mode': material_mode,
            }
            if source.get('run_id'):
                request['run_id'] = source['run_id']
            if source.get('message_id'):
                request['message_id'] = source['message_id']
            try:
                capture = method(request, host_principal)
            except ValueError as exc:
                if str(exc) == 'evidence_not_found':
                    if explicit_run:
                        raise FeedbackFailure('evidence_not_found', '业务现场不存在或无权读取') from None
                    metadata_only = True
                    capture = None
                    missing.extend([
                        {'item': 'business_source', 'reason': 'source_unverified'},
                        {'item': 'conversation_context', 'reason': 'source_unverified'},
                        {'item': 'conversation_messages', 'reason': 'source_unverified'},
                    ])
                    reported_source = self._reported_source(source)
                else:
                    raise FeedbackFailure('conversation_evidence_unavailable', '业务现场服务暂不可用') from None
            except PermissionError:
                if explicit_run:
                    raise FeedbackFailure('evidence_not_found', '业务现场不存在或无权读取') from None
                metadata_only = True
                capture = None
                missing.extend([
                    {'item': 'business_source', 'reason': 'source_unverified'},
                    {'item': 'conversation_context', 'reason': 'source_unverified'},
                    {'item': 'conversation_messages', 'reason': 'source_unverified'},
                ])
                reported_source = self._reported_source(source)
            except Exception:
                raise FeedbackFailure('conversation_evidence_unavailable', '业务现场服务暂不可用') from None
            if capture is not None and not isinstance(capture, Mapping):
                raise FeedbackFailure('conversation_evidence_unavailable', '业务现场服务返回格式无效')
            if capture is not None:
                captured_source = capture.get('source')
                if not isinstance(captured_source, Mapping):
                    raise FeedbackFailure('conversation_evidence_unavailable', '业务现场服务未返回可信来源')
                conversation_matches = captured_source.get('conversation_id') == source['conversation_id']
                if explicit_run:
                    run_matches = captured_source.get('run_id') == source['run_id']
                    message_matches = (not source.get('message_id')
                                       or captured_source.get('message_id') == source['message_id'])
                    unverified_run_only = self._is_unverified_run_only(capture)
                    requested_message_is_unverified = (
                        bool(source.get('message_id')) and captured_source.get('message_id') is None
                        and unverified_run_only
                    )
                    is_run_only_without_message = (
                        captured_source.get('relation') == 'run_only'
                        and captured_source.get('message_id') is None
                    )
                    if (not conversation_matches or not run_matches
                            or (is_run_only_without_message and not unverified_run_only)
                            or (not message_matches and not requested_message_is_unverified)):
                        raise FeedbackFailure('conversation_evidence_unavailable', '业务现场服务返回的来源不匹配')
                    reported_source = reported_source if requested_message_is_unverified else None
                else:
                    if (not conversation_matches or captured_source.get('run_id') is not None
                            or captured_source.get('message_id') != source['message_id']
                            or captured_source.get('relation') not in {
                                'assistant_reply', 'assistant_reply_with_adjacent_user'}):
                        raise FeedbackFailure('conversation_evidence_unavailable', '业务现场服务返回的来源不匹配')
                    provider_messages = capture.get('messages')
                    if (not isinstance(provider_messages, list) or not provider_messages
                            or not isinstance(provider_messages[-1], Mapping)
                            or provider_messages[-1].get('role') != 'assistant'
                            or provider_messages[-1].get('message_id') != source['message_id']):
                        raise FeedbackFailure('conversation_evidence_unavailable', '业务现场未包含目标助手回复')
                    reported_source = None
                missing.extend(_normalise_missing(capture.get('missing')))

        captured_source = self._normalise_captured_source(capture.get('source')) if capture else None
        messages = self._normalise_messages(capture.get('messages')) if capture else []
        run_summary = self._normalise_run_summary(capture.get('run_summary')) if capture else None
        materials, material_missing, frozen_materials = _normalise_materials(
            capture.get('materials', []), host_principal=host_principal, services=self.services,
        ) if capture else ([], [], [])
        known_missing = {item['item'] for item in missing}
        missing.extend(item for item in material_missing if item['item'] not in known_missing)
        if capture is not None and not messages:
            missing.append({'item': 'conversation_messages', 'reason': 'not_available'})
        if capture is not None and explicit_run and not run_summary:
            missing.append({'item': 'run_summary', 'reason': 'not_available'})
        snapshot = {
            'capture_mode': 'reported_only' if capture_mode == 'reported_only' else ('metadata_only' if metadata_only else ('run' if explicit_run else 'conversation')),
            'source': captured_source,
            'reported_source': reported_source,
            'location': location,
            'selection': selection,
            **({'selections': marks} if 'selections' in payload else {}),
            'messages': messages,
            'run_summary': run_summary,
            'materials': materials,
            'missing': missing,
        }
        if capture is not None and isinstance(capture.get('context'), Mapping):
            context = self._normalise_context(capture['context'])
            message_ids = [item['message_id'] for item in messages if item.get('message_id')]
            if context['included_message_ids'] != message_ids:
                raise FeedbackFailure('conversation_evidence_unavailable', '对话范围与冻结消息不匹配')
            if (context['start_message_id'] != (message_ids[0] if message_ids else None)
                    or context['end_message_id'] != (message_ids[-1] if message_ids else None)):
                raise FeedbackFailure('conversation_evidence_unavailable', '对话起止范围与冻结消息不匹配')
            if not explicit_run and context['end_message_id'] != source['message_id']:
                raise FeedbackFailure('conversation_evidence_unavailable', '对话范围未结束于目标助手回复')
            snapshot['context'] = context
        elif capture is not None:
            missing.append({'item': 'conversation_context', 'reason': 'not_available'})
            snapshot['missing'] = missing
        if capture is not None and 'captured_at' in capture:
            captured_at = capture.get('captured_at')
            if captured_at is not None and (not isinstance(captured_at, str) or len(captured_at) > 64):
                raise FeedbackFailure('conversation_evidence_unavailable', '业务现场采集时间格式无效')
            snapshot['captured_at'] = captured_at
        safe_snapshot = _redact_sensitive_fields(snapshot)
        safe_snapshot = _redact_strings(safe_snapshot)
        snapshot_size = len(_canonical_json(safe_snapshot).encode('utf-8'))
        if snapshot_size > _MAX_PREPARED_BYTES:
            raise FeedbackFailure('size_limit', '冻结现场超出大小限制')
        coverage_missing = _normalise_missing(safe_snapshot.get('missing'))
        sufficient = bool(captured_source and messages and (run_summary or not explicit_run) and not coverage_missing)
        digest = _digest(safe_snapshot)
        prepared_id = f'prep_{uuid.uuid4().hex[:24]}'
        expires_epoch = datetime.now(timezone.utc).timestamp() + _PREPARED_TTL_SECONDS
        stored = self.store.save_prepared(
            prepared_id=prepared_id,
            tenant_id=plugin_principal.tenant_id,
            account_id=plugin_principal.account_id,
            digest=digest,
            snapshot=safe_snapshot,
            expires_epoch=expires_epoch,
            materials=frozen_materials,
            cancel_event=cancel_event,
        )
        return {
            'prepared_id': prepared_id,
            'digest': digest,
            'expires_at': stored['expires_at'],
            'snapshot': safe_snapshot,
            'coverage': {
                'status': 'sufficient' if sufficient else 'insufficient',
                'missing': coverage_missing,
            },
        }

    def _submit(self, payload, host_principal, plugin_principal, config, cancel_event=None):
        _strict_fields(payload, _SUBMIT_FIELDS, 'submit')
        prepared_id = _text(payload.get('prepared_id'), 'prepared_id', 64, required=True, strip=True)
        digest = _text(payload.get('digest'), 'digest', 64, required=True, strip=True)
        if not _DIGEST_RE.fullmatch(digest):
            raise FeedbackFailure('invalid_input', 'digest 无效')
        idempotency_key = _text(payload.get('idempotency_key'), 'idempotency_key', 128, required=True, strip=True)
        if not _IDEMPOTENCY_RE.fullmatch(idempotency_key):
            raise FeedbackFailure('invalid_input', 'idempotency_key 无效')
        description = _text(payload.get('description'), 'description', 4000, required=True, strip=True)
        expected = _text(payload.get('expected', ''), 'expected', 2000, strip=True) or ''
        description = _redact_text(description)
        expected = _redact_text(expected)
        content = {
            'prepared_id': prepared_id,
            'digest': digest,
            'description': description,
            'expected': expected,
        }
        request_digest = _digest(content)
        existing = self.store.find_idempotent(
            tenant_id=plugin_principal.tenant_id,
            account_id=plugin_principal.account_id,
            idempotency_key=idempotency_key,
            request_digest=request_digest,
        )
        if existing is not None:
            return self._receipt(existing, duplicate=True)

        config = config if isinstance(config, Mapping) else {}
        receiver_tenant_id = config.get('feedback_receiver_tenant_id')
        if not isinstance(receiver_tenant_id, str) or not receiver_tenant_id.strip():
            raise FeedbackFailure('recipient_unavailable', '反馈接收配置未就绪，草稿已保留')
        receiver_tenant_id = receiver_tenant_id.strip()
        if len(receiver_tenant_id) > 200:
            raise FeedbackFailure('recipient_unavailable', '反馈接收配置无效，草稿已保留')
        directory = self.services.get('directory')
        validate = getattr(directory, 'validate_receiver_tenant', None)
        if not callable(validate):
            raise FeedbackFailure('recipient_unavailable', '接收租户校验服务暂不可用，草稿已保留')
        try:
            validated = validate(receiver_tenant_id, host_principal)
        except Exception:
            raise FeedbackFailure('recipient_unavailable', '反馈接收租户无效或不可用，草稿已保留') from None
        if (not isinstance(validated, Mapping)
                or validated.get('tenant_id') != receiver_tenant_id
                or validated.get('active') is not True):
            raise FeedbackFailure('recipient_unavailable', '反馈接收租户无效或不可用，草稿已保留')

        record, duplicate = self.store.submit(
            prepared_id=prepared_id,
            digest=digest,
            request_digest=request_digest,
            tenant_id=plugin_principal.tenant_id,
            account_id=plugin_principal.account_id,
            receiver_tenant_id=receiver_tenant_id,
            idempotency_key=idempotency_key,
            description=description,
            expected=expected,
            cancel_event=cancel_event,
        )
        return self._receipt(record, duplicate=duplicate)

    @staticmethod
    def _receipt(record, *, duplicate):
        return {
            'feedback_id': record['feedback_id'],
            'status': record['status'],
            'created_at': record['created_at'],
            'revision': record['revision'],
            'duplicate': bool(duplicate),
        }

    @staticmethod
    def _cancelled(cancel_event):
        return bool(cancel_event is not None and getattr(cancel_event, 'is_set', lambda: False)())

    def _list(self, payload, plugin_principal, client=None, host_principal=None):
        _strict_fields(payload, _LIST_FIELDS, 'list')
        limit = payload.get('limit', 50)
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 100:
            raise FeedbackFailure('invalid_input', 'limit 必须在1到100之间')
        cursor = payload.get('cursor')
        if cursor is not None:
            cursor = _text(cursor, 'cursor', 64, required=True, strip=True)
        origin_kind = payload.get('origin_kind')
        if origin_kind is not None:
            origin_kind = _text(origin_kind, 'origin_kind', 32, required=True, strip=True)
            if origin_kind not in ORIGIN_KINDS:
                raise FeedbackFailure('invalid_input', 'origin_kind 无效')
        is_manager = 'diagnostics.manage' in plugin_principal.permissions and client is None
        client_scope = None
        if client is not None:
            client_scope = {
                'client_id': client['client_id'],
                'tenant_id': plugin_principal.tenant_id,
                'platform_admin': 'diagnostics.manage' in plugin_principal.permissions,
            }
        page = self.store.list_feedback(
            tenant_id=plugin_principal.tenant_id,
            account_id=plugin_principal.account_id,
            receiver_scope=is_manager,
            limit=limit,
            cursor=cursor,
            origin_kind=origin_kind,
            client_scope=client_scope,
        )
        self._submitter_names(page['items'], plugin_principal, host_principal if client is None else None)
        return page

    def _get(self, payload, plugin_principal, client=None, host_principal=None):
        _strict_fields(payload, _GET_FIELDS, 'get')
        feedback_id = _text(payload.get('feedback_id'), 'feedback_id', 64, required=True, strip=True)
        row = self.store.get_feedback(feedback_id)
        if row is None:
            raise FeedbackFailure('not_found', '反馈不存在')
        owns = (row['submitter_tenant_id'] == plugin_principal.tenant_id
                and row['submitter_account_id'] == plugin_principal.account_id)
        manages = ('diagnostics.manage' in plugin_principal.permissions
                   and row['receiver_tenant_id'] == plugin_principal.tenant_id)
        assigned = (
            row['receiver_tenant_id'] == plugin_principal.tenant_id
            and row.get('assignee_account_id') == plugin_principal.account_id
            and client is not None
            and row.get('assignee_client_id') == client.get('client_id')
        )
        if not (owns or manages or assigned):
            raise FeedbackFailure('not_found', '反馈不存在')
        public = self._public_feedback(row)
        self._submitter_names([public], plugin_principal, host_principal if client is None else None)
        return {'feedback': public}

    def _submitter_names(self, items, principal, host_principal):
        # Optional display enrichment only: one bounded current-tenant public lookup.
        needed = {row['submitter']['account_id'] for row in items
                  if row.get('submitter', {}).get('tenant_id') == principal.tenant_id}
        lookup = getattr(self.services.get('directory'), 'list_users', None)
        if (not needed or not callable(lookup) or host_principal is None
                or _field(host_principal, 'tenant_id') != principal.tenant_id
                or _field(host_principal, 'account_id') != principal.account_id):
            return
        try:
            users = lookup(host_principal, limit=100)
        except Exception:
            return  # Original account ids remain visible if the directory is unavailable.
        if not isinstance(users, list) or len(users) > 100:
            return
        names = {user['id']: user['name'].strip()[:160] for user in users
                 if isinstance(user, Mapping) and isinstance(user.get('id'), str) and user['id'] in needed
                 and isinstance(user.get('name'), str) and user['name'].strip()}
        for row in items:
            submitter = row.get('submitter', {})
            if submitter.get('tenant_id') == principal.tenant_id:
                submitter['name'] = names.get(submitter.get('account_id'))

    def _update(self, payload, plugin_principal, cancel_event=None):
        _strict_fields(payload, _UPDATE_FIELDS, 'update')
        if 'diagnostics.manage' not in plugin_principal.permissions:
            raise FeedbackFailure('not_found', '反馈不存在')
        feedback_id = _text(payload.get('feedback_id'), 'feedback_id', 64, required=True, strip=True)
        revision = payload.get('expected_revision')
        if isinstance(revision, bool) or not isinstance(revision, int) or revision < 1:
            raise FeedbackFailure('invalid_input', 'expected_revision 无效')
        status = payload.get('status')
        if status not in {'open', 'resolved'}:
            raise FeedbackFailure('invalid_input', 'status 只允许 open 或 resolved')
        note = _text(payload.get('processing_note', ''), 'processing_note', 2000, strip=True) or ''
        try:
            row = self.store.update_feedback(
                feedback_id=feedback_id,
                receiver_tenant_id=plugin_principal.tenant_id,
                expected_revision=revision,
                status=status,
                processing_note=_redact_text(note),
                cancel_event=cancel_event,
            )
        except ValueError as exc:
            if str(exc) == 'revision_conflict':
                raise
            if str(exc) == 'feedback_not_found':
                raise FeedbackFailure('not_found', '反馈不存在') from None
            raise
        return {
            'feedback_id': row['feedback_id'],
            'status': row['status'],
            'processing_note': row['processing_note'],
            'revision': row['revision'],
            'updated_at': row['updated_at'],
        }

    def _assign(self, payload, host_principal, plugin_principal, cancel_event=None):
        _strict_fields(payload, _ASSIGN_FIELDS, 'assign')
        if 'diagnostics.manage' not in plugin_principal.permissions:
            raise FeedbackFailure('not_found', '反馈不存在')
        feedback_id = _text(payload.get('feedback_id'), 'feedback_id', 64, required=True, strip=True)
        revision = payload.get('expected_revision')
        if isinstance(revision, bool) or not isinstance(revision, int) or revision < 1:
            raise FeedbackFailure('invalid_input', 'expected_revision无效')
        account_id = _text(payload.get('assignee_account_id'), 'assignee_account_id', 160, strip=True) or ''
        client_id = _text(payload.get('assignee_client_id'), 'assignee_client_id', 160, strip=True) or ''
        if bool(account_id) != bool(client_id):
            raise FeedbackFailure('invalid_input', '分配账号和客户端必须同时提供或同时为空')
        current = self.store.get_feedback(feedback_id)
        if current is None or current['receiver_tenant_id'] != plugin_principal.tenant_id:
            raise FeedbackFailure('not_found', '反馈不存在')
        if account_id:
            directory = self.services.get('directory')
            validate = getattr(directory, 'validate_receiver_assignment', None)
            if not callable(validate):
                raise FeedbackFailure('assignment_unavailable', '接收账号和客户端校验服务暂不可用')
            eligible = False
            source_failed = False
            for source_plugin in self.client_sources:
                try:
                    validation = validate(
                        plugin_principal.tenant_id, account_id, client_id,
                        source_plugin, host_principal,
                    )
                except Exception:
                    source_failed = True
                    continue
                if not isinstance(validation, Mapping) or type(validation.get('eligible')) is not bool:
                    source_failed = True
                    continue
                if validation['eligible']:
                    eligible = True
                    break
            if not eligible and source_failed:
                raise FeedbackFailure('assignment_unavailable', '接收账号和客户端校验来源暂不可用')
            if not eligible:
                raise FeedbackFailure('invalid_assignee', '接收账号或已批准客户端不可分配')
        try:
            row = self.store.assign_feedback(
                feedback_id=feedback_id,
                receiver_tenant_id=plugin_principal.tenant_id,
                expected_revision=revision,
                assignee_account_id=account_id or None,
                assignee_client_id=client_id or None,
                cancel_event=cancel_event,
            )
        except ValueError as exc:
            if str(exc) in {'revision_conflict', 'feedback_not_found', 'cancelled'}:
                raise
            raise
        return {
            'feedback_id': row['feedback_id'], 'assignee': self.store._assignee(row),
            'revision': row['revision'], 'updated_at': row['updated_at'],
        }

    def _clients(self, payload, host_principal, plugin_principal, config=None):
        _strict_fields(payload, _CONTRACT_FIELDS, 'clients')
        if 'diagnostics.manage' not in plugin_principal.permissions:
            raise FeedbackFailure('forbidden', '需要问题反馈管理权限')
        if (_field(host_principal, 'tenant_id') != plugin_principal.tenant_id
                or _field(host_principal, 'account_id') != plugin_principal.account_id):
            raise FeedbackFailure('forbidden', '必须使用当前租户网页登录身份')
        config = config if isinstance(config, Mapping) else {}
        receiver_tenant_id = config.get('feedback_receiver_tenant_id')
        if (not isinstance(receiver_tenant_id, str)
                or receiver_tenant_id.strip() != plugin_principal.tenant_id):
            raise FeedbackFailure('receiver_tenant_mismatch', '反馈接收租户与当前登录租户不一致')

        directory = self.services.get('directory')
        list_clients = getattr(directory, 'list_clients', None)
        if not callable(list_clients):
            raise FeedbackFailure('client_directory_unavailable', '客户端目录服务暂不可用')

        items = []
        seen_ids = set()
        for source_plugin in self.client_sources:
            try:
                clients = list_clients(source_plugin, host_principal, limit=_MAX_DIRECTORY_CLIENTS)
            except Exception:
                raise FeedbackFailure(
                    'client_directory_unavailable',
                    f'客户端目录来源 {source_plugin} 暂不可用',
                ) from None
            if not isinstance(clients, list) or len(clients) > _MAX_DIRECTORY_CLIENTS:
                raise FeedbackFailure(
                    'client_directory_contract_invalid',
                    f'客户端目录来源 {source_plugin} 返回格式无效',
                )
            for client in clients:
                if not isinstance(client, Mapping):
                    raise FeedbackFailure(
                        'client_directory_contract_invalid',
                        f'客户端目录来源 {source_plugin} 返回格式无效',
                    )
                client_id = client.get('id')
                account_id = client.get('account_id')
                user = client.get('user')
                tool = client.get('tool')
                reported_source = client.get('source_plugin')
                if (not isinstance(client_id, str) or not client_id.strip() or len(client_id) > 160
                        or not isinstance(account_id, str) or not account_id.strip() or len(account_id) > 160
                        or not isinstance(user, str) or len(user) > 200
                        or not isinstance(tool, str) or len(tool) > 120
                        or reported_source != source_plugin):
                    raise FeedbackFailure(
                        'client_directory_contract_invalid',
                        f'客户端目录来源 {source_plugin} 返回格式无效',
                    )
                client_id = client_id.strip()
                if client_id in seen_ids:
                    raise FeedbackFailure(
                        'client_directory_collision',
                        '客户端目录存在重复根客户端编号，无法安全列出',
                    )
                seen_ids.add(client_id)
                items.append({
                    'id': client_id,
                    'account_id': account_id.strip(),
                    'user': user,
                    'tool': tool,
                    'source_plugin': source_plugin,
                })
                if len(items) > _MAX_DIRECTORY_CLIENTS:
                    raise FeedbackFailure(
                        'client_directory_limit',
                        '可列客户端超过100条，请缩小管理范围后重试',
                    )
        return {'items': items}

    def _progress(self, payload, plugin_principal, client=None, cancel_event=None):
        _strict_fields(payload, _PROGRESS_FIELDS, 'progress')
        feedback_id = _text(payload.get('feedback_id'), 'feedback_id', 64, required=True, strip=True)
        revision = payload.get('expected_revision')
        if isinstance(revision, bool) or not isinstance(revision, int) or revision < 1:
            raise FeedbackFailure('invalid_input', 'expected_revision无效')
        key = _text(payload.get('idempotency_key'), 'idempotency_key', 128, required=True, strip=True)
        if not _IDEMPOTENCY_RE.fullmatch(key):
            raise FeedbackFailure('invalid_input', 'idempotency_key无效')
        note = _redact_text(_text(payload.get('note'), 'note', 4000, required=True, strip=True))
        outcome = _redact_text(_text(payload.get('outcome', ''), 'outcome', 2000, strip=True) or '')
        artifacts = self._normalise_progress_refs(payload.get('artifacts', []), 'artifacts')
        tests = self._normalise_progress_refs(payload.get('tests', []), 'tests')
        row = self.store.get_feedback(feedback_id)
        if row is None or not self._can_access_feedback(row, plugin_principal, client):
            raise FeedbackFailure('not_found', '反馈不存在')
        client_id = client.get('client_id') if client else ''
        actor = {'account_id': plugin_principal.account_id}
        if client:
            actor.update({
                'client_id': client_id,
                'name': client.get('name'), 'client_name': client.get('client_name'),
                'tool': client.get('tool'), 'conversation': client.get('conversation'),
                'grant_id': client.get('grant_id'),
            })
        request = {'feedback_id': feedback_id, 'note': note, 'outcome': outcome,
                   'artifacts': artifacts, 'tests': tests}
        try:
            event, duplicate = self.store.append_progress(
                feedback_id=feedback_id, actor_account_id=plugin_principal.account_id,
                actor_client_id=client_id, request_digest=_digest(request),
                idempotency_key=key, actor=actor, note=note, outcome=outcome,
                artifacts=artifacts, tests=tests, expected_revision=revision,
                cancel_event=cancel_event,
            )
        except ValueError:
            raise
        return {'feedback_id': feedback_id, 'progress': event, 'duplicate': duplicate,
                'revision': event['revision']}

    @staticmethod
    def _normalise_progress_refs(value, field):
        if not isinstance(value, list) or len(value) > 20:
            raise FeedbackFailure('invalid_input', f'{field}最多包含20项')
        result = []
        for item in value:
            if not isinstance(item, Mapping) or set(item) != {'label', 'reference'}:
                raise FeedbackFailure('invalid_input', f'{field}格式无效')
            label = _redact_text(_text(item.get('label'), f'{field}.label', 160, required=True, strip=True))
            reference = _redact_text(_text(item.get('reference'), f'{field}.reference', 2048,
                                             required=True, strip=True))
            result.append({'label': label, 'reference': reference})
        return result

    def _material_read(self, payload, plugin_principal, client=None):
        _strict_fields(payload, _MATERIAL_READ_FIELDS, 'material.read')
        feedback_id = _text(payload.get('feedback_id'), 'feedback_id', 64, required=True, strip=True)
        material_id = _text(payload.get('material_id'), 'material_id', 64, required=True, strip=True)
        offset = payload.get('offset', 0)
        maximum = payload.get('max_bytes', 1024 * 1024)
        expected = _text(payload.get('expected_sha256'), 'expected_sha256', 64, required=True, strip=True)
        if not _DIGEST_RE.fullmatch(expected):
            raise FeedbackFailure('invalid_input', 'expected_sha256无效')
        if isinstance(offset, bool) or not isinstance(offset, int) or offset < 0:
            raise FeedbackFailure('invalid_input', 'offset无效')
        if isinstance(maximum, bool) or not isinstance(maximum, int) or not 1 <= maximum <= 1024 * 1024:
            raise FeedbackFailure('invalid_input', 'max_bytes必须在1到1048576之间')
        row = self.store.get_feedback(feedback_id)
        if row is None or not self._can_access_feedback(row, plugin_principal, client):
            raise FeedbackFailure('not_found', '反馈不存在')
        stored = self.store.material(feedback_id=feedback_id, material_id=material_id)
        if stored is None or stored[0]['source_sha256'] != expected:
            raise FeedbackFailure('not_found', '冻结材料不存在')
        metadata, raw = stored
        if offset > metadata['size']:
            raise FeedbackFailure('invalid_input', 'offset超过材料大小')
        end = min(metadata['size'], offset + maximum)
        chunk = raw[offset:end]
        return {
            **metadata, 'access': 'frozen', 'offset': offset,
            'next_offset': end, 'eof': end >= metadata['size'],
            'content_base64': base64.b64encode(chunk).decode('ascii'),
        }

    @staticmethod
    def _contract(payload, config=None):
        _strict_fields(payload, _CONTRACT_FIELDS, 'contract')
        config = config if isinstance(config, Mapping) else {}
        origin = config.get('client_service_origin')
        service_origin = 'not_configured'
        if isinstance(origin, str) and origin.strip() and len(origin.strip()) <= 512:
            candidate = origin.strip()
            try:
                parts = urlsplit(candidate)
                loopback = (parts.hostname or '').lower() in {'localhost', '127.0.0.1', '::1'}
                valid_scheme = parts.scheme == 'https' or (parts.scheme == 'http' and loopback)
                if (valid_scheme and parts.netloc and not parts.username and not parts.password
                        and parts.path in {'', '/'} and not parts.query and not parts.fragment):
                    service_origin = f'{parts.scheme}://{parts.netloc}'
            except ValueError:
                pass
        return {
            'schema_version': 1,
            'plugin_id': 'diagnostics',
            'operations': sorted(_CLIENT_OPERATIONS),
            'request': 'flat JSON object; action must equal operation when both are present; nested payload is rejected',
            'identity': 'The platform binds the approved client grant to the authenticated tenant/account.',
            'client_service_origin': service_origin,
            'limits': {
                'page_size': 100, 'material_chunk_bytes': 1024 * 1024,
                'single_material_bytes': 8 * 1024 * 1024, 'total_material_bytes': 16 * 1024 * 1024,
                'conversation_turns': 'up to 3 turns; at most 6 messages; earlier and future context is not complete',
            },
            'material_read': 'Only submitted frozen copies are readable; current source is never fetched by the receiver.',
            'write_scope': 'progress appends processing milestones only; it cannot assign, edit, or close feedback.',
        }

    @staticmethod
    def _can_access_feedback(row, plugin_principal, client=None, require_assignment=False):
        owns = (row['submitter_tenant_id'] == plugin_principal.tenant_id
                and row['submitter_account_id'] == plugin_principal.account_id)
        manages = ('diagnostics.manage' in plugin_principal.permissions
                   and row['receiver_tenant_id'] == plugin_principal.tenant_id)
        assigned = (
            client is not None
            and row['receiver_tenant_id'] == plugin_principal.tenant_id
            and row.get('assignee_account_id') == plugin_principal.account_id
            and row.get('assignee_client_id') == client.get('client_id')
        )
        if require_assignment:
            return assigned if client is not None else manages
        return owns or manages or assigned

    @staticmethod
    def _normalise_context(value):
        allowed = {
            'requested_turns', 'start_message_id', 'end_message_id', 'included_message_ids',
            'earlier_messages_omitted', 'content_truncated', 'truncated_message_ids',
            'included_turn_count', 'fully_included_turn_count', 'partial_turn_user_ids',
            'incomplete_turn_user_ids', 'message_cap_reached', 'omitted_message_count',
        }
        if set(value) - allowed:
            raise FeedbackFailure('conversation_evidence_unavailable', '对话范围metadata含未知字段')
        requested = value.get('requested_turns')
        if isinstance(requested, bool) or not isinstance(requested, int) or not 1 <= requested <= 3:
            raise FeedbackFailure('conversation_evidence_unavailable', '对话范围metadata无效')
        included = _safe_id_list(value.get('included_message_ids', []), 'context.included_message_ids')
        truncated = _safe_id_list(value.get('truncated_message_ids', []), 'context.truncated_message_ids')
        earlier = value.get('earlier_messages_omitted')
        content_truncated = value.get('content_truncated')
        if not isinstance(earlier, bool) or not isinstance(content_truncated, bool) or len(included) > 6:
            raise FeedbackFailure('conversation_evidence_unavailable', '对话范围metadata无效')
        result = {
            'requested_turns': requested,
            'start_message_id': _text(value.get('start_message_id'), 'context.start_message_id', 160, strip=True),
            'end_message_id': _text(value.get('end_message_id'), 'context.end_message_id', 160, strip=True),
            'included_message_ids': included,
            'earlier_messages_omitted': earlier,
            'content_truncated': content_truncated,
            'truncated_message_ids': truncated,
        }
        for key in ('included_turn_count', 'fully_included_turn_count', 'omitted_message_count'):
            count = value.get(key, 0)
            if isinstance(count, bool) or not isinstance(count, int) or count < 0 or count > 10000:
                raise FeedbackFailure('conversation_evidence_unavailable', '对话范围metadata无效')
            result[key] = count
        if (result['included_turn_count'] > requested
                or result['fully_included_turn_count'] > result['included_turn_count']):
            raise FeedbackFailure('conversation_evidence_unavailable', '对话轮次metadata无效')
        for key in ('partial_turn_user_ids', 'incomplete_turn_user_ids'):
            if key in value:
                result[key] = _safe_id_list(value[key], f'context.{key}')
        message_cap = value.get('message_cap_reached', False)
        if not isinstance(message_cap, bool):
            raise FeedbackFailure('conversation_evidence_unavailable', '对话范围metadata无效')
        result['message_cap_reached'] = message_cap
        return result

    @staticmethod
    def _public_feedback(row):
        snapshot = row['snapshot']
        origin = classify_origin(snapshot)
        safe_snapshot = _redact_strings(_redact_sensitive_fields(snapshot))
        ai_context = build_ai_context(
            feedback_id=row['feedback_id'],
            description=_redact_text(row['description']),
            expected=_redact_text(row['expected']),
            created_at=row['created_at'],
            updated_at=row['updated_at'],
            snapshot=safe_snapshot,
            origin=origin,
        )
        return {
            'feedback_id': row['feedback_id'],
            'status': row['status'],
            'description': row['description'],
            'submitter': {'tenant_id': row['submitter_tenant_id'],
                          'account_id': row['submitter_account_id'], 'name': None},
            'expected': row['expected'],
            'snapshot': snapshot,
            'origin': origin,
            'ai_context': ai_context,
            'created_at': row['created_at'],
            'updated_at': row['updated_at'],
            'revision': row['revision'],
            'processing_note': row['processing_note'],
            'assignee': row.get('assignee'),
            'progress': row.get('progress', []),
        }

    @staticmethod
    def _normalise_source(value):
        if value is None:
            return None
        if not isinstance(value, Mapping):
            raise FeedbackFailure('invalid_input', 'source 必须是对象')
        _strict_fields(value, _SOURCE_FIELDS, 'source')
        source = {}
        for key in ('conversation_id', 'message_id', 'run_id'):
            source[key] = _text(value.get(key), f'source.{key}', 160, strip=True)
        return source

    @staticmethod
    def _reported_source(source):
        if source is None:
            return None
        reported = {
            key: source[key]
            for key in ('conversation_id', 'message_id', 'run_id')
            if source.get(key)
        }
        if not reported:
            return None
        return {**reported, 'provenance': 'user_reported'}

    @staticmethod
    def _is_unverified_run_only(capture):
        source = capture.get('source') if isinstance(capture, Mapping) else None
        messages = capture.get('messages') if isinstance(capture, Mapping) else None
        run_summary = capture.get('run_summary') if isinstance(capture, Mapping) else None
        missing = capture.get('missing') if isinstance(capture, Mapping) else None
        if (not isinstance(source, Mapping)
                or source.get('relation') != 'run_only'
                or source.get('message_id') is not None
                or messages != []
                or not isinstance(run_summary, Mapping)
                or not isinstance(run_summary.get('status'), str)
                or not run_summary.get('status')
                or not isinstance(missing, list)):
            return False
        return any(
            isinstance(item, Mapping)
            and ((item.get('item') == 'messages'
                  and item.get('reason') == 'conversation_owner_unverified')
                 or (item.get('item') == 'assistant_reply'
                     and item.get('reason') == 'not_persisted'))
            for item in missing
        )

    @staticmethod
    def _normalise_location(value):
        if value is None:
            return None
        if not isinstance(value, Mapping):
            raise FeedbackFailure('invalid_input', 'location 必须是对象')
        _strict_fields(value, _LOCATION_FIELDS, 'location')
        location = {
            'route': _text(value.get('route'), 'location.route', 2048, strip=True),
            'title': _text(value.get('title'), 'location.title', 256, strip=True),
            'provenance': 'user_reported',
        }
        return location if location['route'] or location['title'] else None

    @staticmethod
    def _normalise_selection(value):
        if value is None:
            return None
        if not isinstance(value, Mapping):
            raise FeedbackFailure('invalid_input', 'selection 必须是对象')
        _strict_fields(value, _SELECTION_FIELDS, 'selection')
        selection = {
            'text': _text(value.get('text'), 'selection.text', 4000),
            'selector': _text(value.get('selector'), 'selection.selector', 1024, strip=True),
            'tag_name': _text(value.get('tag_name'), 'selection.tag_name', 64, strip=True),
            'selection_mode': _text(value.get('selection_mode'), 'selection.selection_mode', 32, strip=True),
            'start': _optional_number(value.get('start'), 'selection.start'),
            'end': _optional_number(value.get('end'), 'selection.end'),
            'row': _optional_number(value.get('row'), 'selection.row'),
            'column': _optional_number(value.get('column'), 'selection.column'),
            'provenance': 'user_reported',
        }
        if 'mode' in value:
            mode = _text(value.get('mode'), 'selection.mode', 32, strip=True)
            selection['mode'] = mode.lower() if mode is not None else None
        if 'label' in value:
            selection['label'] = _text(value.get('label'), 'selection.label', 120, strip=True)
        if 'comment' in value:
            selection['comment'] = _text(value.get('comment'), 'selection.comment', 2000)
        if 'expected' in value:
            selection['expected'] = _text(value.get('expected'), 'selection.expected', 2000)
        if 'region' in value:
            region = value['region']
            keys = {'x', 'y', 'width', 'height', 'viewport_width', 'viewport_height', 'scroll_x', 'scroll_y'}
            if (not isinstance(region, Mapping) or set(region) != keys
                    or any(isinstance(v, bool) or not isinstance(v, (int, float))
                           or not 0 <= v <= 1000000 for v in region.values())):
                raise FeedbackFailure('invalid_input', 'selection.region 位置无效')
            region = {key: round(region[key]) for key in keys}
            if (not 1 <= region['viewport_width'] <= 16384 or not 1 <= region['viewport_height'] <= 16384
                    or region['width'] < 1 or region['height'] < 1
                    or region['x'] + region['width'] > region['viewport_width']
                    or region['y'] + region['height'] > region['viewport_height']):
                raise FeedbackFailure('invalid_input', 'selection.region 超出视口')
            selection['region'] = region
        for flag in ('truncated', 'position_limited'):
            if flag in value:
                if not isinstance(value[flag], bool):
                    raise FeedbackFailure('invalid_input', f'selection.{flag} 必须是布尔值')
                selection[flag] = value[flag]
        mode = selection.get('mode')
        selection_mode = selection.get('selection_mode')
        if (mode and selection_mode
                and mode.strip().lower() != selection_mode.strip().lower()):
            raise FeedbackFailure('invalid_input', 'selection.mode 与 selection.selection_mode 不一致')
        tag = (selection['tag_name'] or '').lower()
        if tag in {'input', 'textarea', 'select', 'password'}:
            return None
        return selection if any(value is not None for key, value in selection.items() if key != 'provenance') else None

    @staticmethod
    def _normalise_captured_source(value):
        if not isinstance(value, Mapping):
            return None
        return {
            'conversation_id': _text(value.get('conversation_id'), 'source.conversation_id', 160, strip=True),
            'run_id': _text(value.get('run_id'), 'source.run_id', 160, strip=True),
            'message_id': _text(value.get('message_id'), 'source.message_id', 160, strip=True),
            'relation': _text(value.get('relation'), 'source.relation', 64, strip=True),
        }

    @staticmethod
    def _normalise_messages(value):
        if not isinstance(value, list) or len(value) > 6:
            raise FeedbackFailure('conversation_evidence_unavailable', '业务现场消息数量无效')
        messages = []
        for item in value:
            if not isinstance(item, Mapping):
                raise FeedbackFailure('conversation_evidence_unavailable', '业务现场消息格式无效')
            role = item.get('role')
            if role not in {'user', 'assistant'}:
                raise FeedbackFailure('conversation_evidence_unavailable', '业务现场消息格式无效')
            content = item.get('content')
            if not isinstance(content, str):
                raise FeedbackFailure('conversation_evidence_unavailable', '业务现场消息格式无效')
            messages.append({
                'message_id': _text(item.get('message_id'), 'message_id', 160, strip=True),
                'role': role,
                'content': _redact_text(content),
                'created_at': _text(item.get('created_at'), 'created_at', 64, strip=True),
            })
        return messages

    @staticmethod
    def _normalise_run_summary(value):
        if value is None:
            return None
        if not isinstance(value, Mapping):
            raise FeedbackFailure('conversation_evidence_unavailable', '运行摘要格式无效')
        elapsed = value.get('elapsed')
        if elapsed is not None and (isinstance(elapsed, bool)
                or not isinstance(elapsed, (int, float))
                or (isinstance(elapsed, float) and not math.isfinite(elapsed))
                or elapsed < 0):
            raise FeedbackFailure('conversation_evidence_unavailable', '运行摘要格式无效')
        return {
            'status': _text(value.get('status'), 'run_summary.status', 64, strip=True),
            'started_at': _text(value.get('started_at'), 'run_summary.started_at', 64, strip=True),
            'finished_at': _text(value.get('finished_at'), 'run_summary.finished_at', 64, strip=True),
            'elapsed': elapsed,
        }
