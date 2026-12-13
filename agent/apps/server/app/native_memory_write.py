"""Save only literal, explicit current-user commands before native prompt assembly."""
import copy
import re
import uuid

from .native_memory_access import (
    MemoryAccessDenied as _ReadDenied, guard_memory_access as _guard,
    query_memory as _query, validate_write_snapshot,
)

TARGETS = {'对话风格': 'writing_style', '全局指令': 'custom_instructions',
           '当前项目约定': 'project_context', '项目约定': 'project_context', '项目记忆': 'project_context',
           '我的记忆': 'auto', '补充背景': 'auto'}
LABELS = {'writing_style': '对话风格', 'custom_instructions': '全局指令',
          'project_context': '当前项目约定', 'auto': '我的记忆'}


def _withdrawn(content):
    # Inspect every clause, not only the last line. A concrete object such as
    # "不要保存敏感信息" is a rule to retain, not a bare cancellation of this save.
    for clause in re.split(r'[，,。；;！!\n]', content):
        clause = clause.strip()
        if re.fullmatch(r'(?:但(?:是)?|不过|另外)?\s*(?:请|先|暂时|暂|现在|这次)*\s*'
                r'(?:不要|别|不用|不必|暂不|不)(?:真的|实际)?(?:保存|记住|记录|写入)'
                r'(?:(?:这(?:条|些|个)?|以上)(?:内容|信息)?|到(?:我的)?记忆(?:里|中)?)?(?:了|吧)?', clause):
            return True
        if re.search(r'(?:等|如果|待).{0,40}(?:确认|同意|批准|通过).{0,15}(?:保存|写入|记住|记录)', clause):
            return True
    return bool(re.search(r'只是(?:示例|例子)', content))


def parse_request(message):
    if not isinstance(message, str):
        return None
    targets = '|'.join(TARGETS)
    match = re.fullmatch(r'\s*(?:请)?记住\s*(?:[：:,，]\s*|(?='+targets+r'\s*[：:]))([\s\S]*)', message)
    if not match:
        return None
    content, label = match[1].strip(), None
    named = re.match(r'('+targets+r')\s*[：:]\s*([\s\S]*)', content)
    if named:
        label, content = named[1], named[2].strip()
    elif re.match(r'[^：:\n]{1,12}(?:记忆|指令|风格|约定|背景)\s*[：:]', content):
        return None  # An unknown named scope must not silently become global auto memory.
    if (not content or len(content) > 12000
            or _withdrawn(content)
            or re.fullmatch(r'(?:刚才那个|上述内容|见附件|你说的这些|这些|这个|刚才说的)[。！!？?]*', content)):
        return None
    return {'target': TARGETS.get(label, 'auto'), 'content': content}


class ExplicitMemoryWrite:
    def __init__(self, app, account, conversation_id, cancel_event, command):
        self.app, self.account, self.cid, self.cancel = app, account, conversation_id, cancel_event
        self.command, self.receipt, self.anchor = command, None, None
        self.binding, self.config = None, None

    def _environment(self):
        _guard(self.app, self.account, self.cid, self.cancel, observe=True, learning=False)
        conv = self.app.conv_store.get(self.cid)
        config = self.app.context_config_store.get_config(self.account['tenant_id'])
        return conv.get('project'), {k: v for k, v in config.items() if k.startswith('memory_')}

    def _snapshot(self):
        project, config = self._environment()
        if project != self.binding or config != self.config:
            raise _ReadDenied('personal_memory_context_changed')
        value = _query(self.app, self.account, self.cid, self.cancel,
            'get_memory_write_snapshot', {'project_id': project} if project else {}, learning=False)
        return validate_write_snapshot(value, self.account, project)

    def run(self):
        target = self.command['target']
        self.receipt = {'saved': False, 'target': target, 'request_id': uuid.uuid4().hex}
        invoked = False
        try:
            self.binding, self.config = self._environment()
            if target == 'project_context' and not self.binding:
                raise _ReadDenied('current_project_required')
            before = self._snapshot()
            principal = _guard(self.app, self.account, self.cid, self.cancel, observe=True, learning=False)
            params = {**self.command, 'expected': before, 'request_id': self.receipt['request_id']}
            if self.binding:
                params['project_id'] = self.binding
            invoked = True
            result = self.app.hosting_call('memory', 'invoke',
                {'operation': 'documents', 'action': 'append_explicit_memory', 'params': params},
                principal, cancel_event=self.cancel)
            if not isinstance(result, dict) or result.get('ok') is not True:
                rejection = (result.get('error') or {}).get('code') if isinstance(result, dict) and isinstance(result.get('error'), dict) else None
                invoked = not (isinstance(result, dict) and result.get('ok') is False and rejection in {
                    'invalid_input', 'forbidden', 'unauthenticated', 'not_found', 'conflict'})
                raise _ReadDenied((result.get('error') or {}).get('code', 'memory_write_failed') if isinstance(result, dict) else 'memory_write_unknown')
            value = result.get('result')
            if not isinstance(value, dict) or value.get('saved') is not True:
                raise _ReadDenied('memory_write_unknown')
            after = validate_write_snapshot(value.get('after'), self.account, self.binding)
            if value.get('before') != before or value.get('target') != target or value.get('request_id') != params['request_id']:
                raise _ReadDenied('memory_write_receipt_invalid')
            expected = copy.deepcopy(before)
            if target == 'project_context':
                expected['project'] = after.get('project') if isinstance(after, dict) else None
            else:
                expected['documents'][target] = (after.get('documents') or {}).get(target) if isinstance(after, dict) else None
            if expected != after:
                raise _ReadDenied('memory_write_receipt_invalid')
            descriptor = after['project'] if target == 'project_context' else after['documents'][target]
            if not isinstance(descriptor, dict) or not descriptor.get('version') or not descriptor.get('digest'):
                raise _ReadDenied('memory_write_receipt_invalid')
            self.receipt['saved'] = True  # A verified committed fact survives subsequent rejection.
            self.receipt.update(version=descriptor['version'], added_characters=value.get('added_characters'))
            self.anchor = after
            self.check()
        except Exception as exc:
            self.receipt['error'] = str(exc) if isinstance(exc, _ReadDenied) else 'memory_write_unavailable'
            if invoked and not self.receipt['saved']:
                self.receipt['unknown'] = True
        return self.receipt

    def check(self):
        if self.anchor is not None and self._snapshot() != self.anchor:
            raise _ReadDenied('personal_memory_context_changed')

    def failed_reply(self):
        if self.receipt.get('saved'):
            return '已保存到' + LABELS[self.command['target']] + '，但本轮后续回复未完成；无需重复保存。'
        if self.receipt.get('unknown'):
            return '保存结果尚未确认，请先到“我的记忆”核对，避免重复追加。'
        if self.receipt.get('error') == 'current_project_required':
            return '尚未保存：请先为当前对话选择项目，再保存项目约定。'
        return '本次未保存，请检查记忆权限或当前版本后再试。'
