"""Trusted FDE execution adapter. The normal dialogue remains the only agent.

This is a platform service, not a network proxy or an arbitrary script runner.
Only hosted FDE requests can receive this adapter through the service catalog.
"""
from __future__ import annotations
from copy import deepcopy
import threading
import time
import uuid
from dsh_plugin_runtime.host import require_principal


class TestingScope:
    __test__ = False
    ALLOWED = frozenset({'correct_input', 'ask_user', 'update_analysis', 'search_policy',
        'search_rule', 'search_caliber', 'query_data', 'search_three', 'read_document',
        'document_help', 'create_office', 'edit_office', 'read_office', 'review_office', 'analyze_sheet'})

    def __init__(self, session, cancel_event, timeout_s, reauthorize=None):
        if 'source_presentation' in session and session['source_presentation'] != 'literal':raise ValueError('invalid_source_presentation')
        self.source_presentation = session.get('source_presentation')
        self.session = session
        self.cancel_event = cancel_event
        self.timeout_s = max(1, min(180, int(timeout_s)))
        self.reauthorize = reauthorize
        self._artifacts = []
        self._lock = threading.Lock()

    def record_artifacts(self, artifacts):
        with self._lock:
            self._artifacts = deepcopy(artifacts)

    def artifacts(self):
        with self._lock:
            return deepcopy(self._artifacts)

    def tools(self, tools):
        return [t for t in tools if t['function']['name'] in self.ALLOWED]

    def sources(self, entries):
        allowed = set(self.session.get('file_ids', []))
        return [entry for entry in entries if entry.get('file_id') in allowed]

    def guard(self, args, artifacts):
        if self.cancel_event.is_set():
            return {'ok': False, 'error': 'test_cancelled'}
        if self.reauthorize:
            try:
                self.reauthorize()
            except PermissionError:
                self.cancel_event.set()
                return {'ok': False, 'error': 'test_identity_unavailable'}
        allowed = set(self.session.get('file_ids', [])) | {a['id'] for a in artifacts}
        def refs(value):
            if isinstance(value, dict):
                for key, item in value.items():
                    if key in ('file_id', 'parent_file_id', 'source_file_id') and item:
                        yield item
                    else:
                        yield from refs(item)
            elif isinstance(value, list):
                for item in value:
                    yield from refs(item)
        if any(not isinstance(fid, str) or fid not in allowed for fid in refs(args)):
            return {'ok': False, 'error': 'test_file_outside_run',
                    'message': '测试只能访问本次运行生成的文件；未修改正式资料。'}
        return None


class TestingService:
    __test__ = False

    def __init__(self, account_resolver=None, app_loader=None, runner=None, target_runner=None, *, execution=None, rules=None):
        self._execution=execution;self.rules=rules;self._closed=False;self._observer=None
        self.account_resolver = account_resolver
        self.app_loader = app_loader
        self.runner = runner
        self._target_runner = target_runner

    def targets(self):
        if self._target_runner is None:
            from .testing_targets import TestingTargetRunner
            from .hosting import get_host
            self._target_runner = TestingTargetRunner(get_host)
            self._target_runner.observe_provider_idle(self._observer)
        return self._target_runner

    def finish_session(self, principal, session):
        if session.get('evaluation_target') not in (None, 'main'):
            return self.targets().finish(principal, session)
        return {'state':'closed'}

    def health(self):
        if self._closed:return {'state':'unavailable','main_execution':False,'evaluation_targets':[]}
        main=self._execution.available() if self._execution is not None else self.app_loader is not None
        try:targets=self.targets().descriptors()
        except (RuntimeError,ValueError):
            return {'state':'unavailable','main_execution':bool(main),'evaluation_targets':[],'target_state':'unavailable'}
        return {'state':'ready' if main or targets else 'unavailable','main_execution':bool(main),
            'evaluation_targets':targets,'target_state':'ready','scenarios':['dialogue','office'] if main else [],
            'ui_automation':False,'identity':'current_authenticated_account',
            'hint':'使用当前账号权限；多轮测试记录独立保存，文件仅限本次运行产物。'}

    def observe_provider_idle(self,callback):
        self._observer=callback
        if self._target_runner is not None:self._target_runner.observe_provider_idle(callback)
    def provider_activity(self):
        return self._target_runner.provider_activity() if self._target_runner is not None else 0
    def close(self):
        self._closed=True
        if self._target_runner is not None:self._target_runner.close()

    def authorize(self, principal):
        require_principal(principal, {'platform:admin'})
        if self.account_resolver:
            account = self.account_resolver(principal.account_id)
        else:
            from .auth import account_context
            account = account_context(principal.account_id)
        if (not account or account.get('account_id') != principal.account_id or
                account.get('tenant_id') != principal.tenant_id or
                'platform:admin' not in account.get('permissions', [])):
            raise PermissionError('test_identity_unavailable')
        return account

    def _app(self):
        if self.app_loader:
            return self.app_loader()
        raise RuntimeError('main_execution_unavailable')

    def run(self, principal, message, history, *, session, cancel_event, timeout_s):
        if self._closed:raise RuntimeError('testing_service_closed')
        if self._execution is not None and session.get('evaluation_target') in (None,'main'):
            return self._execution.testing_run(principal,message,history,session=session,cancel_event=cancel_event,timeout_s=timeout_s)
        account = self.authorize(principal)
        if not isinstance(message, str) or not message.strip() or len(message) > 16000:
            raise ValueError('测试输入须为1至16000字')
        if (not isinstance(history, list) or len(history) > 40 or any(
                not isinstance(h, dict) or h.get('role') not in ('user', 'assistant') or
                not isinstance(h.get('content'), str) or len(h['content']) > 64000 for h in history)):
            raise ValueError('测试历史无效')
        if not isinstance(session, dict):
            raise ValueError('测试上下文无效')
        identity = [principal.tenant_id, principal.account_id]
        if session.get('identity', identity) != identity:
            raise PermissionError('test_session_owner_mismatch')
        session.setdefault('identity', identity)
        session.setdefault('conversation_id', 'fde-test-' + uuid.uuid4().hex)
        if cancel_event.is_set():
            return {'state': 'cancelled', 'answer': '', 'events': [], 'artifacts': [], 'usage': {}}
        if session.get('evaluation_target') not in (None, 'main'):
            out = self.targets().run(principal,message,history,session=session,cancel_event=cancel_event,timeout_s=timeout_s,
                                     reauthorize=lambda: self.authorize(principal))
            try: self.authorize(principal)
            except PermissionError:
                cancel_event.set();self.finish_session(principal,session)
                return {'state':'blocked','answer':'','events':[],'artifacts':[],'usage':out.get('usage'),'error':'test_identity_unavailable'}
            if cancel_event.is_set() and out.get('state') not in ('cancelled','timeout'):
                self.finish_session(principal,session)
                return {'state':'cancelled','answer':'','events':[],'artifacts':[],'usage':out.get('usage')}
            return out
        if self.rules is None:raise RuntimeError('task_rules_unavailable')
        plan=self.rules.decide('testing_run',{'message_length':len(message),'history':[{'role':h['role'],'content_length':len(h['content'])}for h in history],
            'source_presentation':session.get('source_presentation')},principal)
        if (set(plan)!={'testing_allowed_tools','report_fields','max_events','max_answer'}
            or type(plan['testing_allowed_tools'])is not list or not set(plan['testing_allowed_tools']).issubset(TestingScope.ALLOWED)
            or type(plan['report_fields'])is not list or not set(plan['report_fields']).issubset({'key','name','label','state','elapsed','model','usage'})
            or type(plan['max_events'])is not int or not 1<=plan['max_events']<=200
            or type(plan['max_answer'])is not int or not 1<=plan['max_answer']<=64000):raise RuntimeError('invalid_task_rule_result')
        scope = TestingScope(session, cancel_event, timeout_s, lambda: self.authorize(principal))
        scope.ALLOWED=frozenset(plan['testing_allowed_tools'])
        if self.runner:
            runner = self.runner
        else:
            from .conversation_session import run_conversation
            runner = run_conversation
        app = self._app()
        holder, events = {}, []
        started = time.monotonic()
        timed_out = threading.Event()
        def expire():
            timed_out.set()
            cancel_event.set()
        timer = threading.Timer(scope.timeout_s, expire)
        timer.daemon = True
        iterator = runner(app, message, history, principal.tenant_id, '', principal.account_id,
            session['conversation_id'], '', False, events, holder, account, 40,
            execution_scope=scope)
        timer.start()
        answer = ''
        try:
            while True:
                try:
                    next(iterator)
                except StopIteration as final:
                    answer = str(final.value or '')
                    break
                if time.monotonic() - started > scope.timeout_s + 5:
                    timed_out.set()
                    cancel_event.set()
                    break
        finally:
            try:iterator.close()
            finally:
                timer.cancel()
                timer.join()
        output = holder.get('output') or {}
        artifacts = output.get('files') or scope.artifacts()
        session['file_ids'] = list(dict.fromkeys(session.get('file_ids', []) +
            [a['id'] for a in artifacts if isinstance(a, dict) and isinstance(a.get('id'), str)]))
        state = 'timeout' if timed_out.is_set() else 'cancelled' if cancel_event.is_set() else holder.get('status', 'failed')
        # No hidden model reasoning, context previews or raw SQL/credentials in the FDE report.
        public_events = [{k: e[k] for k in plan['report_fields'] if k in e}
                         for e in events[-plan['max_events']:]]
        from .conversation_session import turn_usage
        usage = output.get('usage') or turn_usage(events)
        usage = {**usage, 'settled': bool(output)}
        return {'answer': answer[:plan['max_answer']], 'state': state, 'events': public_events,
                'artifacts': artifacts, 'usage': usage,
                'error': holder.get('error', ''), 'clarification': output.get('clarification'),
                'elapsed': round(time.monotonic() - started, 3),
                **({'source_presentation':scope.source_presentation,'interpretation_verified':False} if scope.source_presentation else {})}

    def complete(self, principal, messages, *, cancel_event, timeout_s):
        """Public, tool-free model call; plugin owns the evaluation policy."""
        if self._closed:raise RuntimeError('testing_service_closed')
        if self._execution is not None:return self._execution.testing_complete(principal,messages,cancel_event=cancel_event,timeout_s=timeout_s)
        self.authorize(principal)
        if not isinstance(messages, list) or not 1 <= len(messages) <= 8 or any(
            not isinstance(m, dict) or set(m) != {'role','content'} or m['role'] not in {'user','system'} or
            not isinstance(m['content'], str) or len(m['content']) > 160000 for m in messages):
            raise ValueError('invalid_test_completion')
        if cancel_event.is_set():
            raise ValueError('test_cancelled')
        events=[]
        result=self._app().runtime.run_tool_loop(messages, [], lambda *_:{'ok':False},
            timeout=max(1,min(90,int(timeout_s))), max_rounds=1, tenant=principal.tenant_id,
            account=principal.account_id, cancel_event=cancel_event, on_event=events.append)
        self.authorize(principal)
        from .conversation_session import turn_usage
        usage=getattr(result,'usage',None) or turn_usage(events)
        complete=bool(result.ok) and getattr(result,'status','ok') in {'ok','completed'} and not cancel_event.is_set()
        if not complete and isinstance(usage,dict):
            usage={**usage,'settled':False}
        return {'output':result.output if complete else '', 'usage':usage,
                'state':'completed' if complete else 'cancelled' if cancel_event.is_set() else 'failed'}

    def draft(self, principal, goal):
        if self._closed:raise RuntimeError('testing_service_closed')
        if self._execution is not None:return self._execution.testing_draft(principal,goal)
        self.authorize(principal)
        if not isinstance(goal, str) or not goal.strip() or len(goal) > 6000:
            raise ValueError('请填写1至6000字的测试目标')
        if self.rules is None:raise RuntimeError('task_rules_unavailable')
        prompt=self.rules.policy(principal)['testing_prompt'].format(goal=goal)
        app = self._app()
        result = app.runtime.run_tool_loop([{'role': 'user', 'content': prompt}], [],
            lambda *_: {'ok': False}, timeout=90, max_rounds=1,
            tenant=principal.tenant_id, account=principal.account_id)
        if not result.ok:
            raise ValueError('AI草拟未完成，请稍后重试或手动填写')
        return self.rules.decide('testing_draft',{'output':result.output},principal)
