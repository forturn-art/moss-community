"""Source-bound targets for authorized file creation and business writes."""
import copy
import hashlib
import json
import re
from dsh_plugin_sdk.localization import BASE_LOCALE

from .analysis_tools import RequestGate

NAME = 'register_conversation_targets'
GUIDE = ('简单纯文本直接成稿，不强制登记；复杂长稿可按需登记writing目标使用成稿预算；文件创建、修改或真实业务写操作须先将目标绑定本轮用户原话；'
         '普通聊天和只读查询直接使用获权工具结果回答，不登记目标。'
         '登记、计划和准备不代表操作成功，仍须实际授权与成功回执。')
_identity = {'id':{'type':'string','maxLength':60},
             'requirement':{'type':'string','maxLength':4000},
             'focus_quote':{'type':'string','minLength':1,'maxLength':1000},
             'source_refs':{'type':'array','minItems':1,'maxItems':1,
                            'items':{'type':'string','enum':['input:0']}}}
TOOL = {'type':'function','function':{'name':NAME,
    'description':'简单纯文本直接成稿，不强制登记；复杂长稿可按需登记objectives.kind=writing使用成稿预算，此时requests必须为空数组[]；通知、公文、报告等文种不自动授权生成docx，只有用户明确要求文件才登记文件requests；文件创建、修改或真实业务写操作需要绑定本轮用户授权时登记目标；普通聊天与只读查询直接使用获权工具结果回答，无须登记。内置Office创建/修改只填requests，objectives不要重复登记create_office或edit_office为operation；登记成功后才调用文件工具。source_refs固定input:0，focus_quote逐字引用当前用户要求。登记不是权限或业务回执；其他operation须有真实具名工具及用户给出的参数约束，成功登记后仍须取得实际操作回执。',
    'parameters':{'type':'object','additionalProperties':False,'properties':{
        'requests':{'type':'array','maxItems':20,'items':{'type':'object','properties':{
            **_identity,'action':{'type':'string','enum':['read','create','edit']},
            'format':{'type':'string','enum':['docx','xlsx']},'source_file_id':{'type':'string'},
            'required_statistics':{'type':'object','description':'必需的命名统计指标；键为英文字母开头的字母/数字/下划线标识（最多64字符），值写中文指标含义、范围与单位。与create_office.statistics同名绑定，不用中文作键。','additionalProperties':{'type':'string'}}},
            'required':['id','action','requirement','focus_quote','source_refs']}},
        'objectives':{'type':'array','maxItems':20,'items':{'type':'object','properties':{
            **_identity,'kind':{'type':'string','enum':['fact','calculation','writing','operation']},
            'tool_name':{'type':'string'},'arguments':{'type':'object'},
            'calculation_scope':{'type':'string','enum':['scalar','dataset']},
            'scalar_inputs':{'type':'array','maxItems':20,'items':{'type':'object','properties':{
                'label':{'type':'string'},'quote':{'type':'string'},'value_quotes':{
                    'type':'array','maxItems':4,'items':{'type':'string'}}},'required':['label','quote']}}},
            'required':['id','kind','requirement','focus_quote','source_refs']}}},
        'anyOf':[{'required':['requests']},{'required':['objectives']}]}}}


def readonly_query_tools(request, tools, read_only_names):
    """Narrow an explicit read-only request, never infer it from a topic."""
    if (not re.search(r'(?:^|[\s，。；：、,.;:])(?:本轮)?(?:仅|只做|请)?只读(?:查询|检索|读取)(?=$|[\s，。；：、,.;:])', request)
            or re.search(r'导出|生成|创建|修改|编辑|保存|写入|发送|发布|删除|导入|上传|启动|执行|运行|交付', request)):
        return None
    allowed = set(read_only_names) | {'ask_user', 'correct_input', 'read_conversation_history',
                                     'read_memory', 'read_tool_result'}
    return [tool for tool in tools if tool['function']['name'] in allowed]


_REGISTRATION_SHAPE = 'Send a JSON object with both arrays: {"requests":[...],"objectives":[...]}. Put each target inside the appropriate array.'
_OFFICE_REGISTRATION = (
    'Put each Office file in requests and do not use tool_name here. For Office-only work, use objectives=[].'
)
_WORD_CREATE_EXAMPLE = (
    '{"requests":[{"action":"create","format":"docx","requirement":"Create the Word file",'
    '"focus_quote":"<exact words from this user message>"}],"objectives":[]}'
)


_OFFICE_WRITER_DESCRIPTION = (
    'Create the currently authorized Word or Excel file. For ordinary Word, send format="docx", '
    'a title, and the completed document text as content or structured blocks. Use verified facts '
    'and preserve exact identifiers and dates. Omit optional fields you do not use. Do not invent '
    'an issuer, letterhead, or recipient. For Word, consult document_help if the writing '
    'method was not already supplied; review the generated file via review_office. For a full rewrite, '
    'use the verified parent_file_id and expected_hash. Excel uses sheets and its returned workbook_check. '
    'Use typed formula cells for formulas and analyze_sheet for required new counts or totals. '
    'Only use data_ref or statistics with verified references from successful tools, never an empty '
    'statistics object. For explicit named statistics use {{stat:name}} with its binding. Set output_locales '
    'only for explicit artifact language requirements. Save to personal space only when requested.'
)


def _office_registration_description(tool_names):
    lines = [
        _REGISTRATION_SHAPE,
        'Use verbatim focus_quote from the current user message. For file creation or editing the host can bind the current message; for objectives include source_refs=["input:0"].',
        'Answer plain prose and read-only queries directly. Long prose may use a writing objective with requests=[].',
        'Genre names and quoted or negated requests do not authorize files. Schedule only if the user explicitly requests future execution.',
    ]
    if "create_office" in tool_names:
        lines.append('For a downloadable Word file, register this shape, replacing focus_quote with the exact user words: '
                     + _WORD_CREATE_EXAMPLE + ' Then call create_office. Use "xlsx" for Excel. '
                     'If the user leaves the title to you, choose a descriptive title in the requested language.')
    if "edit_office" in tool_names:
        lines.append('For an existing document, register action="edit", format and '
                     'source_file_id equal to the actual file_id in the current file list. This file ID '
                     'is required for an edit. After successful registration, call edit_office.')
    if not {"create_office", "edit_office"}.intersection(tool_names):
        lines.append('No Office writer is available.')
    lines.append('If a writer is missing, say so in the requested reply language. Do not register an unavailable file operation or substitute scheduling.')
    if {"create_office", "edit_office"}.intersection(tool_names):
        lines.append(_OFFICE_REGISTRATION)
    if "create_scheduled_task" in tool_names:
        lines.append('For explicit scheduling only, register an objective with kind="operation", '
                     'tool_name="create_scheduled_task" and the user-authorized arguments.')
    lines.append('Other writes bind the requested tool and arguments. Completion requires a real receipt.')
    return " ".join(lines)


class NativeBusinessTargets:
    def __init__(self, analysis, request, files, tools, *, operation_tools, response_locale=BASE_LOCALE,
                 current_attachments=(), confirmation_quote=None, confirmation_preparers=()):
        self.analysis = analysis
        self.request = request
        self._confirmation_quote = confirmation_quote
        self._confirmation_preparers = frozenset(confirmation_preparers).intersection(operation_tools)
        self._accepted = None
        self._receipt = None
        self._current_attachment = (
            (current_attachments[0].get('file_id'), current_attachments[0].get('sha256'))
            if len(current_attachments) == 1 else None
        )
        self.gate = RequestGate(request,files,bind_user_scope=True,require_sources=True,
            available_tools={tool['function']['name'] for tool in tools},
            tool_parameters={tool['function']['name']:tool['function'].get('parameters',{})
                             for tool in tools if tool['function']['name'] in operation_tools})
        self.gate.writing_method_resolver = getattr(analysis.office, 'writing_context', None)
        self._edit_example = ''
        if 'edit_office' in self.gate.available_tools and len(self.gate.files) == 1:
            file_id, original = next(iter(self.gate.files.items()))
            if original.get('format') in ('docx', 'xlsx'):
                params = {'action': 'edit', 'format': original['format'], 'source_file_id': file_id}
                self._edit_example = ' If this is the requested original, include ' + json.dumps(
                    params, ensure_ascii=False, separators=(',', ':')) + ' in the edit request.'
        self._registration_description = (
            _office_registration_description(self.gate.available_tools)
            if response_locale != BASE_LOCALE else None
        )

    def current_word_attachment(self):
        if (not self._registration_description or 'edit_office' not in self.gate.available_tools
                or self._current_attachment is None or len(self.gate.files) != 1
                or (self.analysis.cancel is not None and self.analysis.cancel.is_set())):
            return None
        file_id, digest = self._current_attachment
        source = self.gate.files.get(file_id)
        if (source is not None and source.get('format') == 'docx'
                and source.get('version_catalog_complete') is True
                and source.get('latest_file_id') == file_id
                and source.get('artifact_id') in (None, file_id)
                and not (source.get('parent_id') or source.get('conversation_id'))
                and isinstance(digest, str) and re.fullmatch(r'[0-9a-f]{64}', digest)):
            return file_id
        return None

    def _read_word_attachment(self):
        file_id = self.current_word_attachment()
        if file_id and self._word_read_hash(file_id, allow_text=True) == self._current_attachment[1]:
            return file_id
        return None

    def register(self, proposal):
        if isinstance(proposal,dict) and 'required_statistics' in proposal:
            return {'ok':False,'error':'native_target_proposal_invalid',
                'reason':'required_statistics_wrong_level',
                'hint':'顶层仅requests/objectives。required_statistics须放在对应requests[i]目标内，保留全部指标、范围和单位；不得删掉指标绕过检查，本次没有登记任何目标。'}
        if (not isinstance(proposal,dict) or not proposal or set(proposal) - {'requests','objectives'}
                or not all(isinstance(value,list) for value in proposal.values())):
            result = {'ok': False, 'error': 'native_target_proposal_invalid'}
            if self._registration_description:
                result['hint'] = _REGISTRATION_SHAPE
                if {"create_office", "edit_office"}.intersection(self.gate.available_tools):
                    result['hint'] += ' ' + _OFFICE_REGISTRATION
            return result
        proposal = {'requests': [], 'objectives': [], **proposal}
        target_count = len(proposal['requests']) + len(proposal['objectives'])
        if not target_count or target_count > 20:
            return {'ok':False,'error':'native_target_proposal_invalid'}
        bound = copy.deepcopy(proposal)
        requests = bound['requests']
        invalid_source = {'ok': False, 'error': 'native_target_source_invalid'}
        if self._confirmation_quote:
            invalid_source['hint'] = ('续办登记的 source_refs 固定为 ["input:0"]。'
                                      'focus_quote 从 confirmation_followup.original_request 逐字引用原要求。')
        for index, target in enumerate(requests + bound['objectives']):
            if (self._confirmation_quote and isinstance(target, dict) and target.get('kind') == 'operation'
                    and index >= len(requests) and isinstance(target.get('tool_name'), str)
                    and target['tool_name'] in self._confirmation_preparers
                    and target.get('source_refs') == ['input:0'] and target.get('focus_quote') == self._confirmation_quote):
                # The host verified the exact confirmation; scope still binds to the actual prior user message.
                target['focus_quote'] = self.request[:1000].strip()
            if (not isinstance(target,dict) or not isinstance(target.get('focus_quote'),str)
                    or not target['focus_quote'] or target['focus_quote'] not in self.request):
                result = dict(invalid_source)
                if (index < len(requests) and isinstance(target, dict) and target.get('action') == 'edit'
                        and (file_id := self._read_word_attachment()) and target.get('source_file_id') == file_id):
                    result['hint'] = ('For focus_quote, copy a continuous passage from the latest user message '
                                      'that explicitly requests the edit. Preserve spelling, punctuation and '
                                      'quotation marks. Keep the full requested change in requirement.')
                return result
            if (self._registration_description and index < len(requests)
                    and target.get('action') in ('create', 'edit')):
                target.setdefault('source_refs', ['input:0'])
            if target.get('source_refs') != ['input:0']:
                return invalid_source
        if self._registration_description and self._accepted is None and any(
                request.get('action') == 'edit' and not request.get('source_file_id')
                for request in requests):
            return {
                'ok': False,
                'error': 'native_target_contract_invalid',
                'reason': 'edit_source_file_required',
                'hint': 'Submit the same target with the authorized original file_id as source_file_id.' + self._edit_example,
            }
        try:
            digest = hashlib.sha256(json.dumps(proposal,sort_keys=True,
                ensure_ascii=False,allow_nan=False).encode()).hexdigest()
        except (TypeError,ValueError):
            return {'ok':False,'error':'native_target_proposal_invalid'}
        if self._accepted is not None:
            return copy.deepcopy(self._receipt) if digest == self._accepted else {
                'ok':False,'error':'native_targets_already_registered'}
        if self._registration_description:
            # The gate still checks the action, format, exact quote and source identity.
            for index, request in enumerate(bound['requests'], start=1):
                request.setdefault('id', f'office-{digest[:12]}-{index}')
        result = self.gate.accept({'mode':'execute',**bound})
        if result.get('state') != 'execute':
            if self.gate.last_error=='writing_method_unavailable':
                return {'ok':False,'error':'native_target_service_unavailable',
                    'reason':'writing_method_unavailable','retryable':True,
                    'hint':'写作规范服务暂时不可用，本次目标未登记、文件未生成。保留原提案，服务恢复后可原样重试；不修改用户要求，不因服务故障向用户补问参数。'}
            if self.gate.last_error=='invalid_required_statistics':
                return {'ok':False,'error':'native_target_contract_invalid','reason':self.gate.last_error,
                    'hint':'required_statistics的键须为英文标识：英文字母开头，只含字母、数字、下划线，最多64字符；中文指标含义、筛选范围和单位写在值里。保留全部用户必需指标，不要删除要求来绕过校验。'}
            if self.gate.last_error in {'operation_contract_unavailable',
                    'operation_arguments_invalid_shape'} and any(
                    target.get('tool_name') in {'create_office','edit_office'}
                    for target in proposal['objectives']) and any(
                    target.get('action') in {'create','edit'}
                    for target in proposal['requests']):
                return {'ok':False,'error':'native_target_contract_invalid',
                    'reason':self.gate.last_error,
                    'hint':'内置Office文件创建/修改只在requests登记，objectives不要再为create_office或edit_office重复建operation；登记成功后再直接调用文件工具并核对回执。'}
            if self.gate.last_error == 'objective_user_focus_required':
                return {'ok':False,'error':'native_target_contract_invalid',
                    'reason':'objective_user_focus_required',
                    'hint':'同一消息的多个fact目标须各用不同focus_quote，分别逐字引用对应用户原文；source_refs继续保留完整用户要求。'}
            return {'ok':False,'error':'native_target_contract_invalid'}
        self.analysis.intent_gate = self.gate
        self._accepted = digest
        self._receipt = {'ok':True,**result}
        return copy.deepcopy(self._receipt)

    def frozen_budget_target(self):
        if self._accepted is None:return None
        return {'snapshot':copy.deepcopy(self._receipt), 'target_digest':self._accepted,
                'target_version':self._receipt['version']}

    def operation_receipts(self):
        """Host-only complete sequence, authorized once after assistant commit."""
        analysis, rows, seen = self.analysis, [], set()
        if analysis.cancel is not None and analysis.cancel.is_set():return rows
        try:
            for evidence in analysis.evidence.values():
                if '_operation_receipt' not in evidence:continue
                proof = evidence['_operation_receipt']
                receipt = proof.get('_operation_receipt')
                binding = evidence.get('operation_binding') or {}
                if (not isinstance(receipt,dict) or self.gate.pending
                        or not analysis._operation_evidence(evidence,binding.get('objective_id'))
                        or proof.get('account_id') != analysis.account.get('account_id')
                        or proof.get('tenant_id') != analysis.account.get('tenant_id')
                        or proof.get('arguments_digest') != analysis._arguments_digest(evidence['arguments'])
                        or not analysis._source_authority_current({**evidence,'qualification':proof})):
                    return []  # Never learn an incomplete sequence after one step is withdrawn.
                key = tuple(receipt.get(k) for k in ('provider_id','tool_name','receipt_sha256'))
                if key not in seen:
                    rows.append(copy.deepcopy(receipt)); seen.add(key)
                if len(rows)>8:return []  # The first eight are not the whole workflow.
        except Exception:
            # Optional learning must not suppress the ordinary capture or saved answer.
            return []
        return rows

    def _sync_operation_receipts(self):
        """Project trusted current-call receipts without another model bookkeeping call."""
        self.analysis.sync_requests()
        waiting = set()
        if self.analysis.cancel is not None and self.analysis.cancel.is_set():
            return waiting
        for target in self.gate.objectives.values():
            if target['kind'] != 'operation' or target['status'] != 'active':
                continue
            refs = list(reversed(self.analysis.evidence))
            ref = next((ref for ref in refs if self.analysis._operation_evidence(
                self.analysis.evidence[ref], target['id'])), None)
            status, finding = 'done', '已取得本次操作的真实成功回执。'
            if ref is None:
                ref = next((ref for ref in refs
                    if self.analysis.evidence[ref].get('staged_progress', {}).get('requires_confirmation') is True
                    and self.analysis._reported_operation_progress({'kind':'operation','status':'pending',
                        'objective_id':target['id'],'finding':'等待用户确认','evidence_refs':[ref]})), None)
                status, finding = 'pending', '等待用户确认，尚未执行最终操作。'
            if ref is None:
                continue
            steps = [{'id':step['id'],'objective_id':target['id'],'question':target['requirement'],
                      'kind':'operation','status':status,'finding':finding,'evidence_refs':[ref]}
                     for step in self.analysis.steps.values()
                     if step.get('objective_id') == target['id']
                     and step.get('_intent_revision') == target['revision']]
            if steps and self.analysis.execute('update_analysis', {'steps':steps}).get('ok') and status == 'pending':
                waiting.add(target['id'])
        return waiting

    def _terminal_delivery_gaps(self, waiting=()):
        """Check artifact/operation receipts independently of plain-text rendering."""
        self.analysis.sync_requests()
        gaps = []
        targets = [('request_id', target) for target in self.gate.requests.values()
                   if target['action'] in ('create', 'edit')]
        targets += [('objective_id', target) for target in self.gate.objectives.values()
                    if target['kind'] == 'operation']
        for key, target in targets:
            if target['status'] == 'cancelled':
                continue
            if key == 'objective_id' and target['id'] in waiting:
                continue
            completed = [step for step in self.analysis.steps.values()
                         if step.get(key) == target['id'] and step.get('status') == 'done'
                         and step.get('_intent_revision') == target['revision']
                         and (step.get('action') == target['action'] if key == 'request_id'
                              else step.get('kind') == 'operation')]
            if not completed:
                gaps.append(target['requirement'] + '：对应用户目标尚未完成')
            for step in completed:
                if key == 'request_id':
                    gaps.extend(step['question'] + '：' + gap
                                for gap in self.analysis._delivery_gaps(step))
                elif not any(self.analysis._operation_evidence(
                        self.analysis.evidence.get(ref, {}), target['id'])
                        for ref in step.get('evidence_refs', [])):
                    gaps.append(target['requirement'] + '：缺少匹配的实际操作回执')
        return gaps

    def finish_response(self, result):
        """Render registered host delivery once, without another model or status upgrade."""
        if self._accepted is None or not result.ok or result.status not in ('ok', 'partial'):
            return result
        waiting = self._sync_operation_receipts()
        gaps = self._terminal_delivery_gaps(waiting)
        if gaps:
            self.analysis.gaps = list(dict.fromkeys([*self.analysis.gaps, *gaps]))
            result.status = 'partial'
            result.terminal_complete = False
        elif waiting and result.status == 'ok':
            # Existing staged-progress validation excludes only evidenced pending
            # progress; unrelated missing sources/files/operations remain gaps.
            self.analysis.gaps = self.analysis.validate(result.output, repairable_only=True)
            result.status = 'partial' if self.analysis.gaps else 'needs_input'
            result.terminal_complete = False
        if not result.output or not self.analysis.delivery_contract():
            return result
        try:
            body = json.loads(result.output)
        except (ValueError, TypeError):
            return result
        if not isinstance(body, dict) or 'sections' not in body:
            return result
        checked = self.analysis.finish_response(result.output)
        result.output = checked['output']
        if checked['gaps']:
            result.status = 'partial'
            result.terminal_complete = False
        return result

    def _single_word_edit(self):
        if self._accepted is None or self.gate.pending or not self._registration_description:
            return None
        edits = [request for request in self.gate.requests.values()
                 if request['status'] == 'active' and request['action'] == 'edit']
        if len(edits) == 1 and edits[0].get('format') == 'docx' and edits[0].get('source_file_id'):
            return edits[0]
        return None

    def _word_read_hash(self, file_id, *, allow_text=False):
        for read in reversed(self.analysis.evidence.values()):
            if read.get('tool') != 'read_office' or read.get('file_id') != file_id:
                continue
            view = read.get('arguments', {}).get('view')
            digest = read.get('content_hash')
            if ((view == 'structure' or (allow_text and view == 'text'))
                    and isinstance(digest, str) and re.fullmatch(r'[0-9a-f]{64}', digest)):
                return digest
            break
        return None

    def bind_office_edit_arguments(self, name, args):
        if (name != 'edit_office' or not isinstance(args, dict) or 'expected_hash' in args
                or (self.analysis.cancel is not None and self.analysis.cancel.is_set())):
            return args
        edit = self._single_word_edit()
        if (edit is None or args.get('file_id') != edit['source_file_id']
                or args.get('request_id') not in (None, '', edit['id'])):
            return args
        changes = args.get('edits')
        append_only = isinstance(changes, list) and bool(changes) and all(
            isinstance(change, dict) and change.get('op') == 'append' for change in changes)
        digest = self._word_read_hash(edit['source_file_id'], allow_text=append_only)
        return {**args, 'expected_hash': digest} if digest else args

    def execution_tools(self, tools):
        selected = self.analysis.execution_tools(tools)
        if self.analysis.intent_gate is None:
            if not self._registration_description:
                deferred = []
                for tool in selected:
                    function = tool['function']
                    if function['name'] not in {'create_office', 'edit_office'}:
                        continue
                    formats = function.get('parameters', {}).get('properties', {}).get('format', {}).get('enum', [])
                    formats = [value for value in formats if value in {'docx', 'xlsx'}]
                    deferred.append(function['name'] + ('（' + '/'.join(formats) + '）' if formats else ''))
                selected = [tool for tool in selected if tool['function']['name'] not in
                        {'update_analysis', 'create_office', 'edit_office'}]
                if deferred:
                    for index, tool in enumerate(selected):
                        if tool['function']['name'] == NAME:
                            tool = copy.deepcopy(tool)
                            tool['function']['description'] = tool['function'].get('description', '') + (
                                '\n本轮登记后可用：' + '、'.join(deferred) +
                                '。这些文件写接口已在本轮获权目录中，须先按用户原话登记对应requests，成功后才装载完整接口；尚未装载不等于未接入，不要让用户另行加载。登记不代替实际执行、权限或成功回执。成果交付用真实file_id对应的界面文件卡片，不把工作区磁盘路径当下载地址，也不编造链接。')
                            selected[index] = tool
                return selected
            pending = {'update_analysis'}
            if self._registration_description:
                # These methods cannot execute until a current user target is bound.
                pending.update({'create_office', 'edit_office', 'create_scheduled_task'})
            selected = [tool for tool in selected if tool['function']['name'] not in pending]
            if self._registration_description:
                for index, tool in enumerate(selected):
                    if tool['function']['name'] != NAME:
                        continue
                    registration = copy.deepcopy(tool)
                    function = registration['function']
                    function['description'] = self._registration_description + self._edit_example
                    request_schema = function['parameters']['properties']['requests']['items']
                    request_schema['required'].remove('id')
                    request_schema['required'].remove('source_refs')
                    if file_id := self._read_word_attachment():
                        example = json.dumps({'requests': [{'action': 'edit', 'format': 'docx',
                            'source_file_id': file_id, 'requirement': '<full requested change>',
                            'focus_quote': '<verbatim current user words>'}],
                            'objectives': []}, ensure_ascii=False, separators=(',', ':'))
                        function['description'] = (
                            'This Word attachment was already read. If the user explicitly asks to change it, '
                            'register now: ' + example + ' Then call the unlocked writer. For other file work '
                            'put each target in requests. Use objectives for long prose, facts or explicit named '
                            'business actions as needed. Copy focus_quote exactly, including punctuation; '
                            'do not use a restatement. Preserve every requirement; never register quoted or '
                            'negated requests as writes. Read-only answers do not need registration.')
                    file_fields = request_schema['properties']
                    file_fields['source_refs'] = {
                        **file_fields['source_refs'],
                        'description': 'Optional for creation and editing. Read targets still use ["input:0"].',
                    }
                    request_schema['properties']['source_file_id']['description'] = (
                        'For a full edit registration, use the actual file_id of the authorized document.')
                    selected[index] = registration
                    break
            return selected
        if self._accepted is None:
            return selected
        selected = [tool for tool in selected if tool['function']['name'] != NAME]
        if self._registration_description:
            office = self.analysis.office
            page_quotes = office.page_requirement_quotes
            edit = self._single_word_edit()
            if edit and not self._word_read_hash(edit['source_file_id'], allow_text=True):
                selected = [tool for tool in selected if tool['function']['name'] != 'edit_office']
            for index, tool in enumerate(selected):
                name = tool['function']['name']
                if edit and name in {'read_office', 'edit_office'}:
                    projected = copy.deepcopy(tool)
                    function = projected['function']
                    if name == 'read_office':
                        function['description'] = (
                            'Read the bound Word file with view=structure for zero-based positions. '
                            'For a paragraph appended at the end, view=text also works. '
                            'Then call edit_office to make the requested change. ' + function['description'])
                    else:
                        function['description'] = (
                            'Apply the requested changes to the bound Word file and return a separate downloadable '
                            'revision. To add a paragraph at the end, use edits=[{"op":"append","text":"<requested text>"}]. '
                            'Use view=structure before editing at a zero-based paragraph or table position. If supplied, '
                            'output_name must end in .docx and contain no path. Then call review_office on the new file.'
                        )
                        parameters = function['parameters']
                        item = parameters['properties']['edits']['items']
                        edit_fields = item['properties']
                        item['properties'] = {
                            'op': {'type': 'string', 'enum': ['replace', 'insert_before', 'insert_after', 'append']},
                            'target': {'type': 'string', 'enum': ['paragraph', 'cell']},
                            **{key: edit_fields[key] for key in ('index', 'table', 'row', 'column', 'text')},
                            'paragraph': {'type': 'integer', 'minimum': 0,
                                          'description': 'Paragraph index within a table cell.'},
                            'expected_text': {'type': 'string', 'description': 'Optional original text at the edit position.'},
                        }
                        item['required'] = ['text']
                        item['additionalProperties'] = False
                        parameters['required'].remove('expected_hash')
                        parameters['properties'].pop('expected_hash')
                        function['description'] += (' The host supplies the version from the latest approved read. '
                                                    'A text read only covers append-only changes.')
                    selected[index] = projected
                    continue
                if name not in {'create_office', 'review_office'}:
                    continue
                projected = copy.deepcopy(tool)
                function = projected['function']
                parameters = function['parameters']
                parameters['additionalProperties'] = False
                fields = parameters['properties']
                if name == 'create_office':
                    function['description'] = _OFFICE_WRITER_DESCRIPTION
                    if office.sources:
                        fields['statistics']['minProperties'] = 1
                    else:
                        fields.pop('statistics')
                        fields.pop('data_ref')
                    fields['letterhead']['description'] = (
                        'Use an organization name only if the user or source supplies it. '
                        'Use a placeholder only when the user requests a template.')
                else:
                    function['description'] = (
                        'Inspect the authorized Word file and its rendered pages. '
                        'Follow next_page until complete. This checks structure and page text.')
                if page_quotes:
                    fields['page_requirement_quote'] = {'type': 'string', 'enum': list(page_quotes)}
                    function['description'] += ' For an exact page count, choose a supplied user quote.'
                else:
                    fields.pop('expected_pages')
                    fields.pop('page_requirement_quote')
                selected[index] = projected
        selected=list(selected)
        for index,tool in enumerate(selected):
            if tool['function']['name']!='update_analysis':continue
            tool=copy.deepcopy(tool)
            tool['function']['parameters']['properties'].pop('intent_conflict',None)
            tool['function']['description']=tool['function']['description'].replace(
                '若冻结目标遗漏用户最终交付，可用intent_conflict报告一次理解冲突，宿主重新解释前不得自行改变授权。',
                '原生目标已冻结；遗漏或歧义用ask_user如实说明，继续独立可执行的既有目标，不自行扩大授权。')
            selected[index]=tool
        return selected

    def update_analysis(self, args):
        if self.analysis.intent_gate is None:
            return {'ok':False,'error':'native_target_registration_required','hint':GUIDE}
        if 'native_targets' in args:
            return {'ok':False,'error':'native_targets_already_registered'}
        return self.analysis.execute('update_analysis',args)
