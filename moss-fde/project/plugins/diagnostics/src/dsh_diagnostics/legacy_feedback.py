"""Old ledger operations via the declared public platform provider, never its DB."""
from collections.abc import Mapping

OPERATIONS = frozenset({'feedback.legacy.list', 'feedback.legacy.get', 'feedback.legacy.update'})


def _record(row):
    return {
        'feedback_id': row['id'], 'description': row.get('description', ''),
        'description_preview': row.get('description', '')[:240],
        'status': 'resolved' if row.get('status') == 'done' else 'open',
        'created_at': row.get('created_at', ''), 'updated_at': row.get('processed_at') or row.get('created_at', ''),
        'revision': row['revision'], 'processing_note': row.get('processed_note', ''),
        'origin': {'category': 'legacy', 'verification': 'unrecorded', 'location_kind': 'unknown'},
        'snapshot': {'source': {}, 'messages': [], 'materials': [],
                     'missing': [{'item': 'business_source', 'reason': 'not_provided'}]},
        'legacy': {key: row.get(key) for key in ('tenant', 'submitter', 'context', 'answer', 'file_ids', 'conversation_id', 'capability_id')},
    }


def handle_legacy_feedback(payload, principal, services):
    def failure(code, message):
        return {'ok': False, 'result': None, 'error': {'code': code, 'message': message}}
    if not isinstance(payload, Mapping) or payload.get('operation') not in OPERATIONS:
        return failure('invalid_input', '无效的历史台账操作')
    if 'client' in payload or 'action' in payload:
        return failure('forbidden', '历史台账仅限原有平台管理入口处理')
    operation = payload['operation']
    fields = {'operation', 'limit', 'cursor'} if operation.endswith('.list') else {'operation', 'feedback_id'}
    if operation.endswith('.update'):
        fields |= {'expected_revision', 'status', 'processing_note'}
    if set(payload) - fields:
        return failure('invalid_input', '历史台账请求包含不支持的字段')
    provider = services.get('development_feedback')
    if provider is None:
        return failure('legacy_feedback_unavailable', '历史台账来源尚未接入，不能读取或处理')
    request = {key: value for key, value in payload.items() if key != 'operation'}
    if 'feedback_id' in request:
        request['id'] = request.pop('feedback_id')
    try:
        result = getattr(provider, operation.rsplit('.', 1)[1])(request, principal)
        value = {'items': [_record(row) for row in result['items']], 'next_cursor': result.get('next_cursor')} if operation.endswith('.list') else _record(result)
        return {'ok': True, 'result': value, 'error': None}
    except PermissionError:
        return failure('forbidden', '当前账号没有历史台账管理权限')
    except ValueError as exc:
        code = str(exc)
        messages = {'revision_conflict': '历史问题已被更新，请重新读取后处理',
                    'feedback_not_found': '未找到历史问题', 'invalid_cursor': '历史台账分页位置无效'}
        return failure(code if code in messages else 'invalid_input', messages.get(code, '历史台账请求格式不正确'))
