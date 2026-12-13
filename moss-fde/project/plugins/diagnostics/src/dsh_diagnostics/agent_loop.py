"""Diagnostics AgentLoop: multi-turn + readonly tools + model bridge.

Claim.verified must pass DEF-D1-01 reviewed-anchor gate before acceptance.
"""
from __future__ import annotations

import json
import time

from .knowledge import load_knowledge_index, resolve_reviewed_anchor
from .tools import ToolExecutor


_MAX_STEPS = 6


SYSTEM = """你是数字员工「运行诊断」Agent（插件内）。只根据工具结果与已审知识锚判断。
输出必须是 JSON 对象，二选一：
1) 调工具：{"action":"tool","tool":"<name>","args":{...}}
2) 终轮：{"action":"final","assistant_markdown":"...","claim":null|object}

assistant_markdown 是用户可见正文：必须短白话，禁止 ## 二级标题墙，禁止大段 JSON/工具流水账。固定三段、按顺序，用中文冒号：
结论：<1～2 句直接回答用户问题；证据不足写「目前不能确定」；没有请求日志不能凭按钮没响应偏向前端或后端>
依据：<最多 3 条短要点，可写锚点/证据 id>
还缺：<已可落地写「无」；否则写要补的 1 个探针>

claim 若给出：{"verified":bool,"evidence_refs":[...],"pattern_id":str?,"playbook_step_id":str?,"summary":str}
规则：
- claim.summary 必须就是「结论」那句话（可无「结论：」前缀）
- verified=true 仅当引用 knowledge 中 reviewed=true 的 pattern_id（推荐）或已审 playbook_step，且证据足够；否则 verified=false
可用工具：evidence.get/list, knowledge.list_patterns/get_pattern/get_playbook/search。
"""


DECISION_SCHEMA = {'oneOf':[
    {'type':'object','required':['action','tool','args'],'properties':{'action':{'const':'tool'},'tool':{'enum':['evidence.get','evidence.list','knowledge.list_patterns','knowledge.get_pattern','knowledge.get_playbook','knowledge.search']},'args':{'type':'object'}},'additionalProperties':False},
    {'type':'object','required':['action','assistant_markdown'],'properties':{'action':{'const':'final'},'assistant_markdown':{'type':'string','minLength':1},'claim':{'type':['object','null'],'properties':{'verified':{'type':'boolean'},'evidence_refs':{'type':'array','items':{'type':'string'}},'summary':{'type':'string'},'pattern_id':{'type':['string','null']},'playbook_step_id':{'type':['string','null']}},'required':['verified','evidence_refs','summary'],'additionalProperties':False}},'additionalProperties':False}
]}

class AgentLoop:
    def __init__(self, *, store, knowledge_dir, services, completer=None):
        self.store = store
        self.knowledge_dir = knowledge_dir
        self.services = services or {}
        self.completer = completer

    def run(self, *, tenant_id, account_id, session, user_text, max_steps=_MAX_STEPS, deadline=None, cancel_event=None):
        deadline = deadline or time.monotonic()+120
        tools = ToolExecutor(store=self.store, knowledge_dir=self.knowledge_dir, tenant_id=tenant_id, account_id=account_id)
        self._evidence_scope = (tenant_id,account_id)
        self._observed_refs = set()
        index = load_knowledge_index(self.knowledge_dir)
        reviewed = [p for p in index['patterns'].values() if p['reviewed']]
        evidence_id = session.get('evidence_id')
        transcript = list(session.get('transcript') or [])
        history = []
        for msg in transcript[-12:]:
            role = 'assistant' if msg.get('role') == 'assistant' else 'user'
            if msg.get('role') == 'system':
                continue
            history.append({'role': role, 'content': msg.get('content') or ''})
        history.append({'role': 'user', 'content': user_text})

        preamble = (
            f"session={session.get('id')} evidence_id={evidence_id}\n"
            f"reviewed_patterns={json.dumps([p['id'] for p in reviewed], ensure_ascii=False)}\n"
            f"tools={json.dumps(tools.catalog(), ensure_ascii=False)}\n"
        )
        messages = [
            {'role': 'system', 'content': SYSTEM},
            {'role': 'system', 'content': preamble},
            *history,
        ]
        tool_trace = []
        if evidence_id and self.completer is not None and time.monotonic()<deadline and not (cancel_event is not None and cancel_event.is_set()):
            evidence = tools.run('evidence.get',{'id':evidence_id})
            tool_trace.append({'tool':'evidence.get','args':{'id':evidence_id},'result':evidence})
            if evidence.get('ok'):self._observed_refs.add(evidence['result']['id'])
            messages.append({'role':'user','content':'本回合已按会话归属实际读取证据；如下结果可直接使用，不要重复读取同一证据：'+json.dumps(evidence,ensure_ascii=False)[:8000]})
        if self.completer is None:
            return {
                'assistant': (
                    '结论：无法开始真讨论——未提供公开 AI 助手 task-dialogue。\n'
                    '依据：已拒绝离线假答复，避免冒充诊断。\n'
                    '还缺：核对 task-dialogue 启用状态和公开接口接线后重试。'
                ),
                'blocks': ['结论', '依据', '还缺'],
                'tool_trace': [],
                'claim': None,
                'claim_gate': {'ok': False, 'code': 'assistant_service_missing'},
                'mode': 'model_error',
                'error': 'assistant_service_missing',
            }

        last_error = None
        seen_actions = set()
        for _ in range(max_steps):
            if time.monotonic()>=deadline or cancel_event is not None and cancel_event.is_set():
                last_error = 'cancelled' if cancel_event is not None and cancel_event.is_set() else 'timeout'
                break
            try:
                decision = self.completer(messages)
                # 提供方迟到返回也必须服从整轮截止，不能接受迟到 final/报告。
                if time.monotonic() >= deadline:
                    raise TimeoutError('timeout')
                if cancel_event is not None and cancel_event.is_set():
                    raise ValueError('cancelled')
            except Exception as exc:
                last_error = str(exc) or exc.__class__.__name__
                break
            if not isinstance(decision, dict):
                last_error = 'invalid_decision'
                break
            action = decision.get('action')
            if action == 'tool':
                if not isinstance(decision.get('tool'),str) or not isinstance(decision.get('args'),dict):
                    last_error='invalid_decision'
                    break
                name = decision.get('tool')
                args = decision.get('args') if isinstance(decision.get('args'), dict) else {}
                signature = json.dumps([name,args],sort_keys=True,ensure_ascii=False)
                if signature in seen_actions:
                    last_error = 'repeated_tool'
                    break
                if time.monotonic()>=deadline or cancel_event is not None and cancel_event.is_set():
                    last_error = 'cancelled' if cancel_event is not None and cancel_event.is_set() else 'timeout'
                    break
                seen_actions.add(signature)
                cached = next((t for t in tool_trace if t['tool']=='evidence.get' and t['result'].get('ok') and t['result']['result']['id']==(args.get('id') or args.get('evidence_id'))),None) if name=='evidence.get' else None
                result = cached['result'] if cached else tools.run(name,args)
                if name=='evidence.get' and result.get('ok'):
                    self._observed_refs.add(result['result']['id'])
                if cached is None:tool_trace.append({'tool': name, 'args': args, 'result': result})
                messages.append({'role': 'assistant', 'content': json.dumps(decision, ensure_ascii=False)})
                messages.append({'role': 'user', 'content': 'TOOL_RESULT ' + json.dumps(result, ensure_ascii=False)[:8000]})
                continue
            if action == 'final':
                if not isinstance(decision.get('assistant_markdown'),str):
                    last_error='invalid_decision'
                    break
                assistant = decision.get('assistant_markdown') or ''
                claim = decision.get('claim')
                claim, gate = self._gate_claim(claim, index, evidence_id)
                assistant = self._ensure_blocks(assistant, user_text, tool_trace, claim, gate)
                return {
                    'assistant': assistant,
                    'blocks': ['结论', '依据', '还缺'],
                    'tool_trace': tool_trace,
                    'claim': claim,
                    'claim_gate': gate,
                    'mode': 'model',
                }
            last_error = 'unknown_action'
            break

        # 工具开了但没 final：再逼一刀终轮，避免无谓 model_error
        if last_error is None and tool_trace and time.monotonic()<deadline and not (cancel_event is not None and cancel_event.is_set()):
            try:
                messages.append({
                    'role': 'user',
                    'content': (
                        '停止调工具。立刻输出终轮 JSON：'
                        '{"action":"final","assistant_markdown":"结论：...\n依据：...\n还缺：...","claim":null}'
                    ),
                })
                decision = self.completer(messages)
                # 提供方迟到返回也必须服从整轮截止，不能接受迟到 final/报告。
                if time.monotonic() >= deadline:
                    raise TimeoutError('timeout')
                if cancel_event is not None and cancel_event.is_set():
                    raise ValueError('cancelled')
                if isinstance(decision, dict) and decision.get('action') == 'final':
                    assistant = decision.get('assistant_markdown') or ''
                    claim = decision.get('claim')
                    claim, gate = self._gate_claim(claim, index, evidence_id)
                    assistant = self._ensure_blocks(assistant, user_text, tool_trace, claim, gate)
                    return {
                        'assistant': assistant,
                        'blocks': ['结论', '依据', '还缺'],
                        'tool_trace': tool_trace,
                        'claim': claim,
                        'claim_gate': gate,
                        'mode': 'model',
                    }
            except Exception as exc:
                last_error = str(exc) or exc.__class__.__name__

        # degrade
        # 真讨论失败时不装成正常诊断答复；禁止回显锚点/用户原文
        if last_error is None:
            last_error = 'model_no_final' if tool_trace else 'model_empty_loop'
        err = str(last_error)
        protocol_error = err in {'unknown_action','invalid_decision','invalid_output','model_no_final','model_empty_loop','repeated_tool'}
        _human = {
            'bridge_http_502': '模型桥暂时不可用（502），已自动重试仍失败，请再发一次',
            'bridge_http_503': '模型桥暂时不可用（503），请稍后再试',
            'bridge_http_504': '模型桥超时（504），请再发一次',
            'model_bridge_timeout': '模型桥等待超时，请再发一次',
            'timed out': '模型桥等待超时，请再发一次',

            'rate_limited_429': '上游模型限流（请求太密），请稍等几秒再发',
            'HTTP Error 429: Too Many Requests': '上游模型限流（请求太密），请稍等几秒再发',
            'model_no_final': '模型连着调工具，没有给出终局结论',
            'model_empty_loop': '模型未返回有效终局',
            'unknown_action': '模型返回了无法识别的动作',
            'invalid_decision': '模型返回格式无效',
            'model_bridge_unavailable': '模型桥不可用（HTTP 非200）',
            'invalid_bridge_base_url': '模型桥地址无效',
        }
        err = _human.get(err, err)
        if len(err) > 160:
            err = err[:157] + '…'
        return {
            'assistant': (
                ('结论：模型操作格式不合法，本轮未形成诊断结论。\n' if protocol_error else '结论：本轮模型服务未完成，本轮没有诊断结论。\n') +
                f'依据：{err}；已完成的 {len(tool_trace)} 项只读检查可展开查看。\n' +
                ('还缺：需要修复助手输出格式；已有证据保留，未修改业务数据。' if protocol_error else '还缺：模型服务恢复后可继续，已有证据保留。')
            ),
            'blocks': ['结论', '依据', '还缺'],
            'tool_trace': tool_trace,
            'claim': None,
            'claim_gate': {'ok': False, 'code': 'model_failed', 'message': str(last_error)},
            'mode': 'model_error',
            'error': last_error,
        }

    def _gate_claim(self, claim, index, evidence_id):
        if claim is None:
            return None, {'ok': True, 'skipped': True}
        if not isinstance(claim, dict):
            return None, {'ok': False, 'code': 'invalid_claim'}
        if type(claim.get('verified')) is not bool or not isinstance(claim.get('summary'),str) or not isinstance(claim.get('evidence_refs'),list) or any(not isinstance(r,str) for r in claim['evidence_refs']):
            return None, {'ok':False,'code':'invalid_claim'}
        verified = claim['verified']
        refs = claim.get('evidence_refs')
        if not verified:
            return claim, {'ok': True, 'verified': False}
        ok, code, message, detail = resolve_reviewed_anchor(
            index,
            playbook_step_id=claim.get('playbook_step_id'),
            pattern_id=claim.get('pattern_id'),
        )
        if not ok:
            claim = dict(claim)
            claim['verified'] = False
            claim['status'] = 'needs_reviewed_anchor'
            return claim, {'ok': False, 'code': code, 'message': message}
        scope = getattr(self,'_evidence_scope',None)
        valid = isinstance(refs,list) and bool(refs) and all(isinstance(ref,str) for ref in refs)
        if valid and scope:
            for ref in refs:
                evidence = self.store.get_evidence(tenant_id=scope[0],evidence_id=ref)
                if not evidence or evidence.get('imported_by')!=scope[1] or ref not in self._observed_refs:
                    valid=False
                    break
        if not valid:
            claim={**claim,'verified':False,'status':'needs_evidence'}
            return claim,{'ok':False,'code':'claim_gate_rejected','message':'需要实际读取且属于本人的证据引用'}
        claim = dict(claim)
        claim['reviewed_anchors'] = detail
        claim['status'] = 'verified'
        return claim, {'ok': True, 'verified': True, 'reviewed_anchors': detail}

    def _offline(self, tools, index, user_text, evidence_id, tool_trace, error=None):
        # Deterministic assist: search patterns + optional playbook tip
        search = tools.run('knowledge.search', {'q': user_text})
        tool_trace.append({'tool': 'knowledge.search', 'args': {'q': user_text}, 'result': search})
        hits = [h for h in (search.get('result') or []) if h.get('reviewed')]
        top = hits[0]['id'] if hits else None
        claim = None
        gate = {'ok': True, 'skipped': True, 'mode': 'offline'}
        if top and evidence_id:
            claim = {
                'verified': True,
                'evidence_refs': [evidence_id],
                'pattern_id': top,
                'summary': f'离线匹配已审 pattern {top}',
            }
            claim, gate = self._gate_claim(claim, index, evidence_id)
        # 离线路径不得冒充已证实；仅显示有依据的结果
        if claim and isinstance(claim, dict):
            claim = {**claim, 'verified': False}
            if not (claim.get('summary') or '').strip():
                claim['summary'] = f'离线命中候选锚 {top}，尚未证实'
        basis_bits = [f'evidence={evidence_id or "无"}']
        if top:
            basis_bits.append(f'候选已审 pattern={top}')

        assistant = (
            f'结论：倾向与「{(user_text or "")[:60]}」相关，但本轮仅离线检索、未形成已证实结论。\n'
            f'依据：{"；".join(basis_bits)}。\n'
            '还缺：接入真模型讨论，或补充可核对证据后再下结论。'
        )
        return {
            'assistant': assistant,
            'blocks': ['结论', '依据', '还缺'],
            'tool_trace': tool_trace,
            'claim': claim,
            'claim_gate': {**gate, 'verified': False, 'mode': 'offline'},
            'mode': 'offline',
            'error': error,
        }

    @staticmethod
    def _ensure_blocks(assistant, user_text, tool_trace, claim, gate):
        text = (assistant or '').strip()
        has_conclusion = ('结论：' in text) or ('结论:' in text)
        if not has_conclusion:
            tools = ', '.join(
                str((t.get('tool') or t.get('name') or ''))
                for t in (tool_trace or [])
                if isinstance(t, dict)
            ) or '无'
            summary = ''
            if isinstance(claim, dict):
                summary = (claim.get('summary') or '').strip()
            if not summary:
                summary = f'已记录你的问题「{(user_text or "")[:80]}」，但本轮未形成可直接落地的结论。'
            text = (
                f'结论：{summary}\n'
                f'依据：本轮工具 {tools}；claim={"有" if claim else "无"}。\n'
                f'还缺：请补充 Network/Console 现象或继续追问，以便收束到已审锚。'
            )
        for h in ('## 已理解', '## 本轮动作', '## 当前判断', '## 下一步'):
            text = text.replace(h + '\n', '').replace(h, '')
        if claim and gate and not gate.get('ok') and gate.get('code'):
            text = "结论：现有证据不足，本轮判断尚未证实。\n依据：" + str(gate.get("message") or "证据未通过校验") + "。\n还缺：读取有效证据后再核对原判断。"
        # sync claim.summary from 结论 line when missing
        if isinstance(claim, dict) and not (claim.get('summary') or '').strip():
            for line in text.splitlines():
                s = line.strip()
                if s.startswith('结论：') or s.startswith('结论:'):
                    claim['summary'] = s.split('：', 1)[-1].split(':', 1)[-1].strip()
                    break
        return text.strip()
