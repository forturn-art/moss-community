"""Single bounded peer reads used by the standalone testing workspace."""
from copy import deepcopy
import time
import uuid

TARGET = 'fde-resource-folder-count'
INTERFACE = 'resource.library.catalog.query.v1'
PROVIDER = 'resource-library'
LABEL = '开发资源：可见目录数'


def available(service, principal):
    if service is None:
        return None
    try:
        facts = service.describe(INTERFACE, 'query', principal)
    except Exception:
        return None
    binding = facts.get('binding', {})
    if (binding.get('status') != 'bound' or binding.get('provider') != PROVIDER
            or facts.get('permission', {}).get('status') != 'allowed'
            or facts.get('runtime', {}).get('status') != 'ACTIVE'):
        return None
    runtime = facts.get('runtime', {})
    return {'id': TARGET, 'label': LABEL, 'provider': PROVIDER, 'interface': INTERFACE,
            **{key: runtime[key] for key in ('version', 'instance_id', 'artifact_digest') if key in runtime}}


def run(plugin, principal, case, key, cancel_event):
    from .main import now
    step = case['steps'][0]
    if (len(case['steps']) != 1 or not step['checks'] or case['materials']
            or case['criteria'] or case['quality_enabled'] or case.get('target_context')
            or case.get('subject') == 'permission'):
        raise ValueError('目录检查仅支持一步文字断言；不使用材料、模型评分或多身份。')
    service = plugin.context.services.get('plugin_calls')
    target = available(service, principal)
    if target is None:
        raise ValueError('开发资源检查目标未装配或当前账号不可用。')
    started_at, started = now(), time.monotonic()
    identifier = uuid.uuid4().hex
    receipt = service.call(INTERFACE, 'query', {'action': 'folder_count'}, principal,
                           cancel_event=cancel_event)
    if cancel_event is not None and cancel_event.is_set():
        raise ValueError('已取消本次检查。')
    result = receipt.get('result', {}) if receipt.get('ok') else {}
    count, version = result.get('count'), result.get('version')
    if type(count) is not int or count < 0 or not isinstance(version,str) or not version:
        raise ValueError('开发资源未返回有效目录计数；本次未产生通过记录。')
    if available(service, principal) != target:
        raise ValueError('受测目标在检查期间发生变化，请重试。')
    target = {**target, 'version': version}
    answer = f'目录数：{count}'
    checks = [{**check, 'passed': (check['text'] in answer) == (check['kind'] == 'contains')}
              for check in step['checks']]
    passed = all(check['passed'] for check in checks)
    reason = '' if passed else '实际目录数未达到已确认断言'
    event = dict(step=1, input=step['message'], answer=answer, checks=checks,
        elapsed=round(time.monotonic() - started, 3), state='completed',
        usage=None, error=reason, target_evidence=target, artifacts=[])
    run_record = dict(id=identifier, run_id=identifier, case_title=case['title'],
        case_snapshot=deepcopy(case), state='completed' if passed else 'failed',
        acceptance='automatic_pass' if passed and not case['human_review'] and case['kind'] not in {'uat','quality'} else 'pending',
        events=[event], started_at=started_at, finished_at=now(), usage=None,
        reason=reason, idempotency_key=key, manual=False, target_snapshot=target,
        evaluation_protocol='local-peer-read-v1')
    return plugin._put('run', principal, run_record)
