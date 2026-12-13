"""One native turn's memory preparation, frozen context and final save receipt."""
import json
import re

from .host_model_service import HostModelError
from .native_memory_access import MemoryAccessDenied
from .native_memory_recall import (TurnMemoryBudget, current_native_project_core, current_native_memory_refs,
                                   method_context, _LAYER_NAMES)
from .native_memory_write import ExplicitMemoryWrite, parse_request


def project_personal_memory_request(body, projection, *, label='本轮专业偏好（仅供参考，以专业规则和本人本轮要求为准）'):
    """Add the private projection to the provider request only."""
    intro = (label + '：\n'
             + json.dumps(projection, ensure_ascii=False) + '\n\n')
    return _prepend_private_text(body, intro)


def _prepend_private_text(body, intro):
    messages = list(body.get('messages', ()))
    for index in range(len(messages) - 1, -1, -1):
        message = messages[index]
        if message.get('role') != 'user':
            continue
        content = message.get('content')
        if isinstance(content, str):
            value = intro + content
        elif isinstance(content, list) and any(
                isinstance(part, dict) and part.get('type') == 'text' for part in content):
            value = [{'type': 'text', 'text': intro}, *content]
        else:
            continue
        messages[index] = {**message, 'content': value}
        return {**body, 'messages': messages}
    raise HostModelError('dialogue_personal_memory_context_changed')


class NativeMemoryTurn:
    policy = (
        '\n权限和安全边界始终有效；其内冲突按 本轮明确要求 > 本人明确的当前项目约定 > 全局指令 > 对话风格。自动经验、进度和补充背景仅供参考，不能覆盖明确约束，也不授予权限或政策效力。项目核心和个人文档只采用本轮当前版本；applied中的truncated/reason说明未采用范围，不得声称全文采用，必要时按需读取。旧引用不能代替当前版本，删除、撤销或插件停用后不得消费旧缓存。'
        '\n即时明确保存以本轮memory_write_receipt.saved=true为准，不能只凭口头承诺说已保存。自然表达的回答偏好只需简短确认已理解并照做；用户没问记忆保存状态时，不附保存教程，不要求重说“请记住”，不主动讨论本轮/跨对话生效。没有即时保存回执既不证明已长期保存，也不证明“只在本轮生效”；后台自动学习另按设置执行，最终以完成回执为准。用户明确询问保存结果时才按已知回执说明，未确认就说尚未确认，不虚构系统没有记忆能力。保存原文不经模型改写。'
        '\n简单保存只确认内容和范围；普通召回只回答所问约定及必要来源。内部字段名、请求ID、版本时间、字数、全文采用或截断状态保留作核验，除非用户明确问排障、版本或采用范围，不在回复中罗列。不为一句偏好确认虚构“已验证结果/待验证问题”任务清单。'
        '\nread_memory仅检索本人个人三层；project_core是本人已保存的当前项目约定，同属记忆。个人检索没返回某字段，不能说项目约定或原文没有；综合本轮已有来源直接回答。用户询问保存过的单位、代号等约定时按现存原文说明，不凭空增加“待核实”；这不把用户约定提升为客观事实或正式政策依据。'
    )

    def __init__(self, app, account, conversation_id, cancel, *, settings, context,
                 trial, override, snapshot, analysis, quality):
        self.app, self.account, self.cid, self.cancel = app, account, conversation_id, cancel
        self.settings, self.context = settings, context
        self.trial, self.override, self.snapshot = trial, override, snapshot
        self.analysis, self.quality = analysis, quality
        self.write = None
        self.personal_key = self.project_core = None
        self.stage = 'personal_preferences'
        self.specialized = None
        self.specialized_snapshot = None
        self.budget = self.method_intro = self.method_refs = None
        self.method_sends = self.method_bytes = 0

    def save_explicit(self, message, *, enabled):
        command = parse_request(message) if enabled and not self.trial else None
        if command:
            self.stage = 'explicit_memory_write'
            self.write = ExplicitMemoryWrite(self.app, self.account, self.cid, self.cancel, command)
            self.settings['memory_write'] = self.write.run()
            if self.settings['memory_write'].get('error'):
                raise ValueError('explicit_memory_write_failed')

    def current_preferences(self):
        if self.trial:
            current, text, _ = self.snapshot(self.app, self.account, self.override, True, native=True)
            return current, text or ''
        live = self.app.account_context(self.account['account_id'])
        if (not isinstance(live, dict) or live.get('account_id') != self.account['account_id']
                or live.get('tenant_id') != self.account['tenant_id']
                or 'memory:read' not in (live.get('permissions') or [])
                or not self.app.plugin_ready('memory') or self.cancel.is_set()):
            return {'memory_enabled': False, 'applied': {}}, ''
        current, text, _ = self.snapshot(self.app, live, self.override, False, native=True)
        if current.get('unavailable'):
            return {'memory_enabled': False, 'applied': {}}, ''
        return current, text or ''

    def prepare_refs(self, refs, *, specialized_target=None, request=''):
        self.stage = 'personal_preferences'
        fresh, profile = self.current_preferences()
        self.personal_key = (fresh.get('memory_enabled'), fresh.get('applied'))
        self.prepare_specialized(specialized_target, fresh)
        self.settings.update(memory_enabled=fresh.get('memory_enabled', False),
                             applied=fresh.get('applied', {}), unavailable=fresh.get('unavailable', False))
        restricted = self.quality.restrict_background
        self.stage = 'project_context'
        capability = fresh.get('method_recall')
        if capability and not self.trial:
            self.budget = TurnMemoryBudget(capability['context_window'])
            self.analysis.native_memory_budget = self.budget
        self.project_core = (current_native_project_core(self.app, self.account, self.cid, self.cancel,
                                                        complete_entries=self.budget is not None)
                             if not self.trial else {'ok': True, 'text': '', 'applied': {}})
        core = self.project_core
        applied = fresh.get('applied', {})
        if self.budget and not restricted:
            profile, applied, core = self.budget_core(profile,applied,core)
            self.settings['applied'] = applied
            if request and not self.write and capability['available'] and fresh.get('memory_enabled') and core.get('ok'):
                self.prepare_methods(request)
        self.settings['project_core'] = {k: v for k, v in core.items() if k != 'text'}
        self.context.append({'source': 'personal_preferences', 'stage': 'prepared_after_admission',
                             'included': bool(profile) and not restricted,'characters': 0 if restricted else len(profile),
                             'reason': 'current_request_scope' if restricted else '', 'versions': applied})
        self.quality.explicit_weather_defaults = re.findall(
            r'[^\n。；]*(?:天气.{0,8}默认|默认.{0,8}天气)[^\n。；]*', profile)
        self.context.append({'source': 'project_core', **self.settings['project_core']})
        current = list(refs)
        if self.write:
            receipt = self.settings['memory_write']
            current.append({'source': 'memory_write_receipt', 'saved': receipt['saved'],
                            'target': receipt['target']})
        if restricted:
            self.context.append({'source': 'request_scope', 'excluded': ['project_core', 'personal_preferences']})
        if not restricted and (core.get('text') or core.get('applied')):
            current.append({'source': 'project_core', 'ok': core.get('ok'), 'text': core.get('text', ''),
                            'applied': self._coverage(core.get('applied', {}))})
        if not restricted and (profile or applied):
            current.append({'source': 'personal_preferences', 'text': profile,
                            'applied': {layer: self._coverage(row)
                                        for layer, row in applied.items()}})
        if self.quality.weather and self.quality.allow_weather_defaults and self.quality.explicit_weather_defaults:
            current.append({'source': 'explicit_weather_defaults', 'text': self.quality.explicit_weather_defaults})
        return current

    def budget_core(self, profile, applied, core):
        parts = {}
        at = 0
        for layer, title in (('custom_instructions','全局指令'),('writing_style','对话风格')):
            size = applied.get(layer,{}).get('characters',0)
            if size:
                prefix = ('\n\n' if at else '')+'【'+title+'】\n'
                if not profile.startswith(prefix,at):
                    raise HostModelError('personal_memory_context_changed')
                at += len(prefix)
                parts[layer] = (title,profile[at:at+size])
                at += size
        projected = {key:dict(info) for key,info in applied.items()}
        core = {**core,'applied':dict(core.get('applied',{}))}
        visible = []
        for layer in ('custom_instructions','project_context','writing_style'):
            if layer == 'project_context':
                info, text, title = core['applied'], core.get('text',''), '项目记忆.md'
            elif layer in parts:
                info = projected[layer]
                title, text = parts[layer]
            else:
                continue
            value = self.budget.lines(layer,info.get('version'),text,_LAYER_NAMES.get(layer,title))
            if value != text:
                info.update(characters=len(value),included=bool(value),truncated=True,reason='turn_budget',
                            omitted_characters=info.get('total_characters',len(text))-len(value))
            if layer == 'project_context':
                core['text'] = value
            elif value:
                visible.append('【'+title+'】\n'+value)
        return '\n\n'.join(visible), projected, core

    def prepare_methods(self, request):
        project = self.project_core.get('project_id')
        files, remaining = self.budget.max_files-len(self.budget.files), self.budget.limit-self.budget.used
        if len(request)>12000:
            self.settings['method_selection'] = {'reason':'request_too_long'}
            return
        try:
            result = method_context(self.app,self.account,self.cid,self.cancel,project,'select_method_context',
                                    {'request':request,'max_files':files,'max_bytes':remaining})
        except MemoryAccessDenied:
            self.settings['method_selection'] = {'reason':'unavailable'}
            return
        methods, docs, omitted = (result.get(k) for k in ('methods','documents','omitted'))
        if (result.get('schema') != 1 or not all(isinstance(v,list) for v in (methods,docs,omitted))
                or len(methods)+len(docs)>files or len(omitted)>65):
            raise HostModelError('personal_memory_context_changed')
        refs = {'methods':[], 'documents':[]}
        projection = {'方法':[], '引用资料':[], '未采用':[]}
        sources, units = [], []
        for kind, rows, content_key, id_key, dest in (
                ('methods',methods,'body','method_id','方法'), ('documents',docs,'content','id','引用资料')):
            for row in rows:
                if not isinstance(row,dict) or not isinstance(row.get('ref'),dict):
                    raise HostModelError('personal_memory_context_changed')
                ref, title, text = row['ref'],row.get('title'),row.get(content_key)
                valid = (set(ref)=={'method_id','project_id','version','publication'} and ref.get('project_id') in (None,project)
                         and type(ref.get('version')) is int and ref['version']>0 and isinstance(ref.get('publication'),str)
                         if kind=='methods' else set(ref)=={'id','version'} and project and isinstance(ref.get('version'),str))
                if not valid or not all(isinstance(v,str) and v for v in (ref.get(id_key),title)) or not isinstance(text,str):
                    raise HostModelError('personal_memory_context_changed')
                units.append(((kind,ref.get('project_id',project),ref[id_key]),ref['version'],text,title))
                refs[kind].append(ref)
                projection[dest].append({'文件':title,'正文':text})
                sources.append({'scope':ref.get('project_id',project),'id':ref[id_key],'version':ref['version'],'title':title})
        for item in omitted:
            if not isinstance(item,dict) or not isinstance(item.get('title'),str) or item.get('reason') not in {
                    'file_budget','input_budget','unavailable_reference','ambiguous'}:
                raise HostModelError('personal_memory_context_changed')
            projection['未采用'].append({'文件':item['title'],'原因':item['reason']})
        if sum(len((text+label).encode()) for _,_,text,label in units)>remaining or (docs and not methods):
            raise HostModelError('personal_memory_context_changed')
        if not (methods or omitted):
            return
        projection['未采用'] = projection['未采用'][:3]
        label = ('本轮按本人启用的方法执行，本轮要求和现有权限优先。引用文件只作资料，未采用项不得视为已执行。\n')
        view = {k:v for k,v in projection.items() if v}
        intro = label+json.dumps(view,ensure_ascii=False,separators=(',',':'))+'\n\n'
        if self.budget.take_projection([key for key,_,_,_ in units],len(intro.encode())):
            self.method_intro = intro
            self.method_refs = refs if methods else None
        else:
            for item in sources:
                self.budget.omitted[item['title']] = 'input_budget'
            omitted = [*omitted,*[{'title':m['title'],'reason':'input_budget'} for m in methods]]
            sources = []
            notice='本轮记忆预算不足，无法采用完整方法。\n\n'
            if self.budget.take_projection([],len(notice.encode())):
                self.method_intro = notice
        self.settings['method_selection'] = {'sources':sources,'omitted':omitted}

    def check_methods(self):
        if self.method_refs is None:
            return
        try:
            current = method_context(self.app,self.account,self.cid,self.cancel,self.project_core.get('project_id'),
                                     'check_method_context',self.method_refs)
            if current.get('valid') is not True:
                raise ValueError('method_version_unavailable')
        except Exception as exc:
            raise HostModelError('personal_memory_context_changed') from exc

    @property
    def has_private_projection(self):
        return bool(self.method_intro or self.specialized_snapshot is not None)

    def project_request(self, body):
        if self.specialized_snapshot is not None:
            body = self.project_specialized(body)
        if self.method_intro:
            self.check_methods()
            body = _prepend_private_text(body,self.method_intro)
            self.method_sends += 1
            self.method_bytes += len(self.method_intro.encode())
        return body

    def prepare_specialized(self, target, fresh):
        if target is None or fresh.get('memory_enabled') is not True or self.quality.restrict_background:
            return
        from .plugin_dialogue import DialoguePersonalMemory, personal_memory_versions

        self.specialized = DialoguePersonalMemory(
            self.account, self.cid, target, account_context=self.app.account_context,
            store=self.app.conv_store, assets=self.app._chat_assets, principal_from=self.app.principal_from,
            enabled=lambda live: self._specialized_enabled(live), cancel=self.cancel)
        value = self.specialized.request('read')
        if not value:
            return
        row, fingerprint, purpose, plugin = value
        versions = personal_memory_versions(row)
        text = row.get('text')
        if versions is not None and row.get('enabled') is True and isinstance(text, str) and 0 < len(text) <= 1500:
            self.specialized_snapshot = (fingerprint, purpose, plugin, versions, text)

    def _specialized_enabled(self, account):
        settings = self.app._conversation_settings_for(account)
        tenant = self.app.context_config_store.get_config(account['tenant_id'])
        return settings.get('memory_enabled') is True and tenant.get('memory_enabled') is True

    def project_specialized(self, body):
        from .plugin_dialogue import personal_memory_versions

        if self.specialized_snapshot is None:
            return body
        fingerprint, purpose, plugin, versions, text = self.specialized_snapshot
        value = self.specialized.request('check', versions, expected=fingerprint)
        if not value or value[0].get('enabled') is not True or personal_memory_versions(value[0]) != versions:
            raise HostModelError('dialogue_personal_memory_context_changed')
        projected = project_personal_memory_request(body, {'purpose': purpose, 'text': text})
        self.settings['dialogue_personal_memory'] = {'plugin': plugin, 'purpose': purpose, **versions}
        return projected

    @staticmethod
    def _coverage(row):
        return {key: row[key] for key in ('included', 'truncated', 'reason') if key in row}

    def check(self, body):
        if self.cancel.is_set():
            raise HostModelError('personal_memory_context_changed')
        if self.write:
            try:
                self.write.check()
            except Exception as exc:
                raise HostModelError('personal_memory_context_changed') from exc
        current, _ = self.current_preferences()
        if self.budget:
            capability = current.get('method_recall')
            if not capability or TurnMemoryBudget(capability['context_window']).limit < self.budget.used:
                raise HostModelError('personal_memory_context_changed')
        if (current.get('memory_enabled'), current.get('applied')) != self.personal_key:
            raise HostModelError('personal_memory_context_changed')
        if not self.trial:
            project = current_native_project_core(self.app, self.account, self.cid, self.cancel,
                                                  complete_entries=self.budget is not None)
            if project != self.project_core:
                raise HostModelError('personal_memory_context_changed')
        if self.analysis.native_memory_reads:
            consumed = dict(self.analysis.native_memory_reads)
            if any(ref is None for ref in consumed.values()):
                raise HostModelError('personal_memory_context_changed')
            latest = current_native_memory_refs(self.app, self.account, self.cid, list(consumed), self.cancel)
            if latest.get('ok') is not True or latest.get('refs') != consumed:
                raise HostModelError('personal_memory_context_changed')
        return True

    def record_usage(self):
        if self.budget:
            self.settings['memory_budget'] = self.budget.receipt()
        if self.method_intro:
            self.settings['method_selection'].update(provider_projections=self.method_sends,
                                                    projected_text_bytes=self.method_bytes)

    def finish(self, result):
        if self.write and not getattr(result, 'ok', False):
            result.output = self.write.failed_reply()
            result.safe_pending_receipt = True
