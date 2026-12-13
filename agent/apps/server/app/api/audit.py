"""Legacy admin-only audit API with conservative historical metadata projection."""
import json
import re

from datetime import datetime
from ipaddress import ip_address
from uuid import UUID

from fastapi import Depends, Query

# Only recognized machine actions survive the old unstructured boundary.
_ACTIONS = frozenset(('login', 'logout', 'publish', 'rollback', 'file.export',
                      'file.share', 'file.delete', 'sql.query', '分享会话只读副本', '会话分享请求拒绝', '会话分享投递失败'))


def _uuid(value):
    try:
        return str(UUID(str(value)))
    except (ValueError, TypeError, AttributeError):
        return ''


def _safe_object(row):
    # One established structured producer keeps only validated receipt references.
    # Unknown historical text is never interpreted as a successful new event.
    hidden = '历史自由文本已隐藏；结果未核实'
    raw = row.get('object')
    if row.get('action') not in ('分享会话只读副本', '会话分享请求拒绝', '会话分享投递失败') or not isinstance(raw, str) or len(raw) > 16384:
        return hidden
    try:
        value = json.loads(raw)
    except (ValueError, TypeError):
        return hidden
    if not isinstance(value, dict):
        return hidden
    metadata = {}
    for key in ('share_id', 'snapshot_id', 'conversation_id', 'source_conversation_id'):
        identifier = _uuid(value.get(key))
        if identifier:
            metadata[key] = identifier
    request_id = value.get('request_id')
    if isinstance(request_id, str) and re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.:-]{0,79}', request_id):
        metadata['request_id'] = request_id
    for key in ('message_ids', 'delivery_message_ids', 'recipient_ids'):
        identifiers = value.get(key)
        if isinstance(identifiers, list) and len(identifiers) <= 100:
            metadata[key] = [identifier for item in identifiers if (identifier := _uuid(item))]
    for key, expected in (('source_scope', 'same_tenant_owned_conversation'),
                          ('request_source_scope', 'authenticated_api'), ('outcome', 'sent')):
        if value.get(key) == expected:
            metadata[key] = expected
    if value.get('outcome') in ('rejected', 'delivery_failed'):
        metadata['outcome'] = value['outcome']
    return json.dumps(metadata, ensure_ascii=False, sort_keys=True)


def _projection(row):
    try:
        ip = str(ip_address(row.get('ip', '')))
    except ValueError:
        ip = ''
    try:
        created = datetime.fromisoformat(row.get('created_at', '')).isoformat()
    except (ValueError, TypeError):
        created = ''
    return {'id': _uuid(row.get('id')), 'action': row['action'] if row.get('action') in _ACTIONS else 'legacy.unstructured',
            'subject': '历史信息未核验', 'object': _safe_object(row),
            'tenant': _uuid(row.get('tenant')), 'account': _uuid(row.get('account')),
            'ip': ip, 'op_type': row.get('op_type') if row.get('op_type') in ('important', 'daily') else '',
            'created_at': created}


def create_handler(get_audit_store, authorize):
    def list_audit(limit: int = Query(default=200, ge=1, le=5000), op_type: str = '',
                   tenant: str = '', acct: dict = Depends(authorize)):
        """历史审计仅平台管理员可查；不反推可信归属或操作结果。"""
        return [_projection(row) for row in get_audit_store().list_all(limit, op_type=op_type, tenant=tenant)]

    return list_audit
