"""One-turn reads of another memory source, initiated by the current human message."""
import json
import re

from dsh_plugin_runtime.adapters import principal_from_account


_REQUEST = re.compile(
    r'^(?:(?:麻烦|请|能否|能不能|可以|帮我|替我|给我|你|先|主动|现在|重新|再)\s*)*'
    r'(?:查阅|查询|调取|访问|读取|查找|查看|查|看看|看|搜索|搜|翻)'
    r'(?:一下|一查|一看|看)?\s*')
_MAIN = re.compile(
    r'(?:我的?|本人)?\s*(?:在|从)?\s*(?:(?:主对话|主会话|平台对话|主站|(?:个人|全局)记忆)(?:里(?:面)?|中)?|'
    r'(?=(?:[「“《][^」”》\n]{1,80}[」”》]|[\w ·-]{1,60})?项目记忆))')
_BOT = re.compile(
    r'(?:我的?|本人)?\s*(?:在|从)?\s*'
    r'(?P<name>主机器人|主\s*Bot|[「“《][^」”》\n]{1,60}[」”》]|'
    r'(?:机器人|Bot)\s*[「“《][^」”》\n]{1,60}[」”》]|'
    r'[\w .·-]{1,45}?(?:机器人|Bot))\s*'
    r'(?:里(?:面)?|中)?(?:的)?(?:记忆(?:中|里)?|记得|记下的|记的|记录的|记着的)', re.I)
_SEPARATORS = r'，,。！？!?；;\n'
_SPLIT = re.compile('[' + _SEPARATORS + ']')
_CLAUSE = re.compile(r'(?:“[^”]*”?|「[^」]*」?|《[^》]*》?|[^“「《' + _SEPARATORS + '])+')
_EXAMPLE = re.compile(r'(?:^|[，,。！？!?；;\n])\s*(?:例如|比如|举例|示例|例句)\s*[:：]')
_WITHDRAWAL = re.compile(
    r'(?:别|不要|不用|不必|不需(?:要)?|不再|无需|取消|勿)\s*(?:(?:再|去|跨端|继续|重新)\s*)*'
    r'(?:查|读|访问|看|调取|搜索|检索|(?:使用|用|参考|采用)(?:记忆|旧记忆|原记忆))|'
    r'(?:撤回|收回|取消|忽略)(?:我|刚才|刚刚|之前|前面|上面|上述|这个|这次|跨端|的|\s)*(?:查阅|查询|读取|请求|上一条)|'
    r'(?:查阅|查询|读取)(?:请求|要求|指令)?\s*(?:作废|撤回|取消)|'
    r'(?:^|还是|那就)(?:算了|不用了|不必了|取消吧|作废吧)(?:$|吧|谢谢)')
_TOPIC_PREFIX = re.compile(
    r'^(?:(?:里面|里|中|的|(?:个人|全局)?记忆|关于|有关|我|之前|原来|以前|当时|曾经|'
    r'保存|记录|记下|说|规定|约定|要求|设定|定)(?:的)?\s*)+')
_PROJECT_TOPIC = re.compile(
    r'(?:(?:里(?:面)?|中)?(?:之前|以前|当时|曾经)?(?:约定|规定|设定|保存|记录|要求|记下|定|说|写)(?:过)?的|'
    r'记忆|里面的?|里的|中的|的|关于|有关|(?<=项目)(?:里|中))')
_GENERIC_END = re.compile(r'(?:是(?:什么|怎样的|怎么定的)|怎么(?:写|做|定的)|怎样写|的?格式|是啥|是什么内容|吗|呢)$')
_DENIED = {"ok": False, "error": "source_unavailable", "message": "当前无法查阅指定来源。"}


def _body(text):
    if not isinstance(text, str) or len(text) > 4096:
        return None
    text = text.strip()
    command = _REQUEST.match(text)
    if '[用户附带' in text or '`' in text or _EXAMPLE.search(text):
        return None
    clauses = _CLAUSE.findall(text)
    if not clauses: return None
    body = None
    if command:
        first = clauses[0][command.end():]
        if not (_MAIN.match(first) or _BOT.match(first)): return None
        if not _WITHDRAWAL.search(first): body = first
    elif not _WITHDRAWAL.match(clauses[0]):
        return None
    for clause in clauses[1:]:
        clause = re.sub(r'^(?:不过|但是|还是)\s*', '', clause.strip())
        if _WITHDRAWAL.search(clause):
            body = None
            continue
        command = _REQUEST.match(clause)
        if command:
            replacement = clause[command.end():]
            if _MAIN.match(replacement) or _BOT.match(replacement):
                body = replacement
    return body


def _topic(value):
    value = _SPLIT.split(value, 1)[0].strip(' ：:，,的「」“”')
    value = _TOPIC_PREFIX.sub('', value)
    value = _GENERIC_END.sub('', value).strip(' 的「」“”？?')
    return value if 1 <= len(value) <= 200 else ''


def bot_lookup_intent(text):
    body = _body(text)
    if body is None:
        return None
    target = _BOT.match(body)
    if not target:
        return None
    name = re.sub(r'^(?:机器人|Bot)\s*(?=[「“《])', '', target['name'], flags=re.I).strip('「」“”《》 ')
    return name, _topic(body[target.end():])


def bot_lookup_followup(text):
    """A distinct instruction after the lookup still belongs to the original chat turn."""
    clauses = [part.strip() for part in _CLAUSE.findall(text.strip())]
    for index in range(len(clauses) - 1, -1, -1):
        if _REQUEST.match(re.sub(r'^(?:不过|但是|还是)\s*', '', clauses[index])):
            return any(clause and clause not in {'谢谢', '谢谢你', '麻烦了'} for clause in clauses[index + 1:])
    return False


class WorkspaceMemoryLookup:
    def __init__(self, app, manifest_for):
        self.app = app
        self.manifest_for = manifest_for

    def declaration(self, plugin):
        manifest = self.manifest_for(plugin)
        rule = manifest.metadata.get('hosting', {}).get('workspace', {}).get('memory_lookup') if manifest else None
        if (isinstance(rule, dict) and isinstance(rule.get('path'), str)
                and re.fullmatch(r'/api/[a-zA-Z0-9_/-]+', rule['path']) and '..' not in rule['path']
                and all(isinstance(rule.get(key), str) and re.fullmatch(r'[a-z][\w-]{0,63}', rule[key])
                        for key in ('lookup', 'private_send'))):
            return rule
        return None

    def private_input(self, plugin, method, path, raw):
        rule = self.declaration(plugin) if method == 'POST' else None
        if not rule or path != rule['path'] or not raw:
            return None
        try:
            body = json.loads(raw)
        except (ValueError, UnicodeError, RecursionError):
            return None
        if not isinstance(body, dict) or body.get('endpoint') != rule['private_send']:
            return None
        payload = body.get('payload')
        if not isinstance(payload, dict) or not isinstance(payload.get('botId'), str) or not payload['botId']:
            return None
        request = payload.get('requestId')
        content = payload.get('content')
        text = None
        if (set(payload) == {'botId', 'requestId', 'content'} and isinstance(request, str) and 0 < len(request) <= 160
                and isinstance(content, list) and len(content) == 1 and isinstance(content[0], dict)
                and set(content[0]) == {'type', 'text'} and content[0]['type'] == 'text'):
            value = content[0]['text']
            intent = _body(value)
            if intent is not None and _MAIN.match(intent):
                text = value.strip()
        return payload['botId'], request, text

    def read(self, account, text, cancel):
        result = read_platform_memory(self.app, account, text, cancel)
        if result.get('ok') and 'entries' in result:
            rows = []
            size = 0
            for item in result['entries']:
                length = len(json.dumps(item, ensure_ascii=False).encode())
                if len(rows) >= 30 or len(item['text']) > 16000 or size + length > 56000:
                    result['complete'] = False
                    break
                rows.append(item)
                size += length
            result['entries'] = rows
        return result

    @staticmethod
    def continues_in_model(text):
        return bot_lookup_followup(text)


def bot_memory_result(result):
    if not isinstance(result, dict) or result.get('ok') is not True:
        error = result.get('error') if isinstance(result, dict) else None
        if isinstance(error, dict) and error.get('code') == 'bot/ambiguous':
            return '请说明要查哪个机器人。'
        return '这次没能读取指定机器人的记忆。'
    value = result.get('value')
    if (not isinstance(value, dict) or not isinstance(value.get('bot_name'), str) or not value['bot_name'].strip()
            or len(value['bot_name']) > 160 or not isinstance(value.get('entries'), list)
            or len(value['entries']) > 8 or type(value.get('complete')) is not bool):
        return '这次没能读取指定机器人的记忆。'
    rows = []
    for row in value['entries']:
        if not isinstance(row, dict) or not isinstance(row.get('text'), str) or not row['text'].strip():
            return '这次没能读取指定机器人的记忆。'
        rows.append('• ' + row['text'])
    return '\n'.join(['来自机器人「' + value['bot_name'] + '」', *(rows or ['没有查到相关条目。']),
                      *([] if value['complete'] else ['仅显示部分匹配条目。'])])


def _project_and_topic(store, account, body):
    scope = {"tenant": account["tenant_id"], "owner_account_id": account["account_id"]}
    subject = body.strip().removeprefix('的').lstrip()
    qualifier = re.match(r'^(?:给|为|在|从)\s*', subject)
    if qualifier:
        subject = subject[qualifier.end():]
    # An explicit project name must have its own boundary in the request.
    # In particular an unknown longer name cannot select a shorter owned one.
    quoted = re.match(r'^[「“《]([^」”》]+)[」”》]\s*(项目)?\s*(.*)$', subject)
    if quoted:
        requested, marker, tail = quoted.groups()
        if not qualifier and not marker and '项目' not in requested:
            return None, _topic(body)
        if re.match(r'^(?:与|和|或|及|、)', tail):
            raise LookupError
    else:
        boundary = _PROJECT_TOPIC.search(subject)
        requested = subject[:boundary.start()] if boundary else subject
        if not qualifier and '项目' not in requested:
            return None, _topic(body)
        tail = subject[boundary.start():] if boundary else ''
    key = re.sub(r'\s+', '', requested).casefold()
    projects = []
    for row in store.list_projects(**scope):
        name = re.sub(r'\s+', '', row.get('name', '')).casefold()
        if name and (key == name or (not quoted and key in {name + '项目', '项目' + name})):
            projects.append(row)
    if len(projects) != 1:
        raise LookupError
    return projects[0], _topic(tail)


def _principal(app, account, cancel):
    live = app.account_context(account['account_id'])
    if (cancel.is_set() or not isinstance(live, dict)
            or any(not account.get(k) or account[k] != live.get(k) for k in ('account_id', 'tenant_id'))
            or 'memory:read' not in (live.get('permissions') or ())
            or not app.context_config_store.get_config(live['tenant_id']).get('memory_enabled', True)):
        raise PermissionError
    principal = principal_from_account(live)
    facts = app.hosting_get_host().describe_call('memory', 'query', principal)
    if facts.get('permission', {}).get('status') != 'allowed' or facts.get('runtime', {}).get('status') != 'ACTIVE':
        raise PermissionError
    return principal


def read_platform_memory(app, account, text, cancel):
    """The signed private Bot entry supplies the actual human text and live actor."""
    body = _body(text)
    source = _MAIN.match(body) if body is not None else None
    if source is None:
        return {"ok": False, "error": "explicit_lookup_required", "message": "请在本轮说明要查的来源和事项。"}
    try:
        principal = _principal(app, account, cancel)
        project, topic = _project_and_topic(app.conv_store, account, body[source.end():])
        if not topic:
            return {"ok": False, "error": "topic_required", "message": "要从这个来源查哪件事？"}
        if project is None:
            action, params = 'select_personal_memory', {'query': topic, 'include_content': False}
        else:
            action, params = 'get_project_context', {'project_id': project['id']}
        reply = app.hosting_call('memory', 'query', {'operation': 'documents', 'action': action, 'params': params},
                                 principal, cancel_event=cancel)
        _principal(app, account, cancel)
        if not isinstance(reply, dict) or reply.get('ok') is not True or len(reply.get('items', [])) != 1:
            return dict(_DENIED)
        row = reply['items'][0]
        if project is None:
            if not isinstance(row, dict) or row.get('enabled') is not True:
                return dict(_DENIED)
            selected = row['selection']
            matched = selected.get('mode') == 'keywords' and selected.get('matched') is True
            lines = selected['text'].splitlines() if matched else []
            complete = not matched or len(selected['text']) >= selected.get('total_chars', len(selected['text']))
            entries = [{'text': line} for line in lines if line.strip() and not re.match(r'^\[\w+\]（版本：', line)]
            return {'ok': True, 'source': '个人记忆', 'entries': entries, 'complete': complete}
        live_project = app.conv_store.get_project(project['id'], tenant=account['tenant_id'],
                                                  owner_account_id=account['account_id'])
        if not live_project or live_project.get('name') != project.get('name'):
            return dict(_DENIED)
        if row is not None and (not isinstance(row, dict) or row.get('project_id') != project['id']):
            return dict(_DENIED)
        lines = (row or {}).get('content', '').splitlines()
        matches = [line for line in lines if topic.casefold() in line.casefold()]
        return {'ok': True, 'source': '项目记忆·' + project['name'],
                'entries': [{'text': line} for line in matches[:32]], 'complete': len(matches) <= 32}
    except LookupError:
        return {"ok": False, "error": "ambiguous_source", "message": "请说明当前账号可访问的项目名称。"}
    except (PermissionError, RuntimeError, ValueError, TypeError):
        return dict(_DENIED)
