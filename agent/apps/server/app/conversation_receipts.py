"""Safe failure, usage and delivery projections from actual execution facts."""
import html
import json
import re
from contextlib import closing


def pending_office_updates(updates, *, limit=10):
    pending = {}
    for update in updates:
        name = update['name']
        parent = update.get('parent_file_id')
        key = ('file', parent) if parent else ('name', name)
        if update['state'] == 'done':
            # A same-name success for another identified file is not a repair.
            # Name fallback applies only to failed new-file creation without ID.
            pending.pop(('name', name), None)
            if parent:
                pending.pop(('file', parent), None)
        else:
            pending[key] = update
    return list(pending.values())[-limit:] if limit is not None else list(pending.values())


def failed_facts(result, events, office, previous=None):
    """Finite failure projection: never retry an unavailable receipt dependency."""
    previous = previous or {}
    receipt = previous.get('receipt') or {'deliverables':[a['name'] for a in office.artifacts],
        'evidence':[], 'gaps':[], 'scope':'execution_only', 'recovered_calls':[]}
    return {**previous, 'failure':failure_info(result, events), 'terminal_complete':False,
            'receipt':{**receipt, 'gaps':list(dict.fromkeys([*receipt['gaps'], '本轮结果回执未完成核验']))},
            'usage':previous.get('usage') or {'calls':None, 'reported_calls':None, 'total_tokens':None,
                'known_tokens':None, 'unknown_calls':None, 'completeness':'unknown', 'basis':'unavailable'},
            'model_routing':previous.get('model_routing'), 'native_source':previous.get('native_source')}


def final_facts(result, context, events, office, analysis, updates, *, usage, receipt_builder):
    """Freeze once, before commit; public output reuses these exact facts."""
    status = getattr(result, 'status', 'failed')
    if status != 'ok': result.terminal_complete = False
    receipt = receipt_builder(context, events, office, status, updates)
    receipt['gaps'].extend(analysis.gaps)
    if getattr(result, 'error', '') and status == 'partial':
        receipt['gaps'].append({'model_tool_protocol_invalid':'模型回复格式异常，未执行的更新尚未完成',
                               'office_update_pending':'部分文件尚未完成本次更新'}.get(result.error, '模型输出未完整结束，请继续核对'))
    receipt['gaps'] = list(dict.fromkeys(receipt['gaps']))
    return {'failure':failure_info(result, events), 'usage':usage, 'receipt':receipt,
            'model_routing':session_model_receipt(result),
            'native_source':getattr(result, 'native_source', None),
            'terminal_complete':getattr(result, 'terminal_complete', False) is True}


def failure_info(result, events):
    """Persist safe, actionable categories, never provider bodies or raw exception text."""
    if (result.ok and not (getattr(result,'status','')=='partial' and getattr(result,'error',''))) or getattr(result, "status", "") in ("cancelled", "needs_input"):
        return None
    error = str(result.error or "")
    code, message, action = "execution_error", "执行过程中发生异常。", "可重新发送；若再次失败，请提供本轮记录以便定位。"
    # Model selection / source / catalogue rejections happen before any supplier
    # call. Surface them as explicit model problems instead of the generic
    # "执行受阻·原因尚未确认" fallback, so the user knows where to look.
    _MODEL_CONFIGURATION_ERRORS = frozenset({
        'model_alias_source_conflict', 'model_alias_unconfirmed', 'model_alias_in_use',
        'model_alias_policy_conflict', 'model_binding_unconfirmed', 'model_source_conflict',
        'source_revision_conflict', 'unknown_model', 'model_disabled', 'model_text_unavailable',
        'model_capability_unavailable', 'invalid_model_selection', 'invalid_model_alias',
        'invalid_model_policy', 'invalid_model_defaults', 'invalid_model_capabilities',
        'configuration_unreadable', 'model_configuration_unavailable',
        'connection_unavailable', 'managed_policy_required', 'policy_revision_required',
    })
    _MODEL_UNAVAILABLE_ERRORS = frozenset({
        'model_source_unavailable', 'model_host_unavailable', 'model_host_failed',
        'model_policy_unavailable', 'model_snapshot_changed', 'model_routing_unconfirmed',
        'model_budget_unavailable', 'model_control_unavailable', 'model_timeout',
    })
    if error == 'conversation_receipt_unavailable':
        code, message, action = 'receipt_unavailable', '本轮结果回执暂时无法核验。', '已产生的成果仍保留；请检查运行记录，不要据此重复执行写操作。'
    elif error in _MODEL_CONFIGURATION_ERRORS:
        code, message, action = "model_configuration", "当前默认模型配置不可用，本轮未调用模型。", "请在后台「模型与对话」核对默认模型、别名与来源配置；不要反复发送同一条消息。"
    elif error in _MODEL_UNAVAILABLE_ERRORS:
        code, message, action = "model_unavailable", "主模型暂时无法响应。", "请稍后重试；持续失败时检查后台模型连接状态。"
    elif "API Key" in error or "主模型未配置" in error:
        code, message, action = "model_configuration", "主模型连接配置不可用。", "请在后台检查当前主模型的配置与连接状态。"
    elif "HTTP 401" in error or "HTTP 403" in error:
        code, message, action = "model_authorization", "主模型连接未通过授权。", "请在后台检查主模型授权。"
    elif 'CONVERSATION_QUEUE_FULL' in error:
        code, message, action = 'conversation_capacity', '会话等待已满或超过等待时间。', '可稍后重试；管理员可查看运行容量。'
    elif 'QUEUE_TIMEOUT' in error:
        code, message, action = 'model_queue_timeout', '等待模型名额超时。', '当前请求尚未取得模型名额，请稍后重试。'
    elif 'QUEUE_FULL' in error or 'BUSY' in error:
        code, message, action = 'model_capacity', '模型请求等待队列已满。', '请稍后重试；管理员可查看运行容量。'
    elif 'RATE_LIMIT' in error:
        code, message, action = 'provider_rate_limit', '模型供应商限制了请求速率或额度。', '请管理员检查供应商额度和限流设置。'
    elif "HTTP 429" in error or "繁忙" in error:
        code, message, action = "busy", "当前服务繁忙。", "请稍后重新发送。"
    elif error == 'unsupported_request_limit':
        code, message, action = 'unsupported_request_limit', '当前模型适配器无法保证指定的请求次数上限，本轮未向供应商发送该请求。', '请保留当前模型配置并联系维护人员核对适配器；不会自动切换模型。'
    elif error == 'model_request_limit_exhausted':
        code, message, action = 'model_request_limit_exhausted', '本轮已达到指定的模型请求次数上限，后续请求未发送。', '已完成的步骤和成果保留；请核对未完成项后再决定是否发起新一轮。'
    elif error == 'execution_mode_not_applicable':
        code, message, action = 'execution_mode_not_applicable', '本轮没有完成所选方式的专业处理，未按通用处理冒充成功。', '业务流程支持政策原件连续取证；专家协作需取得材料并完成单助手分析。普通查询或其他任务请选通用处理。'
    elif error == 'native_result_too_large':
        code, message, action = 'native_result_too_large', '工具完整结果超过本轮额度，未截断限制条件。', '请缩小查询范围，按原件分页完成。'
    elif error == 'conversation_preparation_failed':
        code, message, action = 'conversation_preparation_failed', '本轮准备过程异常结束，未启动后续处理。', '请保留本轮记录并核对后重试；系统不会自动重新执行。'
    elif error == 'conversation_worker_failed':
        code, message, action = 'conversation_worker_failed', '本轮执行线程异常结束，未完成的处理已停止。', '已有记录和成果保留；请核对后再决定是否发起新一轮，不会自动重发。'
    elif error == 'native_event_callback_failed':
        code, message, action = 'native_event_callback_failed', '本轮运行事件处理失败，执行已终止。', '已完成的内容可展开查看；请重新发送，持续失败时提供本轮记录。'
    elif error == 'native_workspace_changed':
        code, message, action = 'native_workspace_changed', '旧会话的工作空间与当前授权不一致，本轮未执行。', '请联系负责人明确迁移后再继续；原会话记录仍保留。'
    elif error == 'native_tool_failed':
        # Only recognize exact public rejection contracts from the failed tool.
        # Never expose resource IDs, provider bodies or arbitrary error text.
        for step in reversed(events):
            if step.get('state') != 'failed' or step.get('name') not in {'news_read', 'use_resource'}:
                continue
            full = step.get('full')
            if not isinstance(full, str) or len(full) > 4096:
                continue
            try:
                receipt = json.loads(full)
            except (TypeError, ValueError):
                continue
            if not isinstance(receipt, dict) or receipt.get('ok') is not False:
                continue
            problem = receipt.get('error')
            if (step['name'] == 'news_read' and isinstance(problem, dict)
                    and problem.get('code') == 'validation'
                    and problem.get('message') == '请先选择有效新闻栏目'):
                code, message, action = 'news_scope_required', '当前没有可读取的新闻栏目，本轮新闻查询未完成。', '请在新闻关注页选择栏目并保存，再查询新闻；其他已完成的步骤可展开查看。'
                break
            if step['name'] == 'use_resource' and problem == 'resource_unavailable_or_forbidden':
                code, message, action = 'resource_unavailable', '本轮需要的资料当前不可用或未获授权，已停止核查。', '请在已获权的可用资源中重新选择；其他已完成的步骤可展开查看。'
                break
    elif error == 'final_delivery_invalid':
        code, message, action = 'final_delivery_invalid', '最终答复未完整整理，已保留已核查结论和缺口。', '请核对已保留的正文与未完成项；本轮不能视为完整通过。'
    elif error == 'model_tool_protocol_invalid':
        code, message, action = 'model_protocol', '模型回复格式异常，内部工具指令已拦截。', '本轮未执行完毕；已完成的步骤和实际成果（如有）可展开查看。'
    elif error in {'invalid_model_output', 'LLM 调用失败：invalid_model_output'}:
        code, message, action = 'model_protocol', '模型返回的格式或工具调用不符合本轮约定，本轮已停止。', '本轮未执行完毕；已完成的步骤和实际成果（如有）可展开查看。'
    elif error in {'upstream_failed', 'model_bridge_rejected'}:
        code, message, action = 'model_unavailable', '主模型暂时无法响应。', '请稍后重试；持续失败时检查后台模型连接状态。'
    elif "超时" in error or "timed out" in error or "TIMEOUT" in error or re.search(r"(?<![\w])(?:model_timeout|timeout)(?![\w])", error, re.IGNORECASE):
        code, message, action = "timeout", "本轮等待服务响应超时。", "已完成的步骤可展开查看，请稍后重试。"
    elif "记录保存失败" in error or "事件保存失败" in error:
        code, message, action = "record_storage", "运行记录保存失败，已停止后续执行。", "请检查后台存储状态后重试。"
    elif "LLM 调用失败" in error:
        code, message, action = "model_unavailable", "主模型暂时无法响应。", "请稍后重试；持续失败时检查后台模型连接状态。"
    elif getattr(result, "status", "") == "budget_exhausted":
        code, message, action = "budget_exhausted", "本轮达到执行时间或轮数上限。", "可展开查看已完成步骤，再缩小问题范围。"
    elif getattr(result, "status", "") == "no_result":
        code, message = "no_result", "本轮未形成有效回答。"
    if not any(e.get("name") for e in events):
        message += "本轮尚未执行工具。"
    return {"code": code, "message": message, "action": action}


def send_confirmation_summary(receipt):
    """Describe trusted confirmation results without treating acceptance as arrival."""
    unknown = '发送结果待核对，请查看回执，避免重复发送。'
    partial = '部分收件人已处理成功，请核对其余回执，避免重复发送。'
    accepted = '发送服务已接受全部收件人，实际收件状态待确认。'
    failed = '发送失败，请查看回执。'
    if not isinstance(receipt, dict):
        return unknown

    if 'receipts' in receipt:
        rows = receipt['receipts']
        if not isinstance(rows, list) or not rows or any(not isinstance(row, dict) for row in rows):
            return unknown
        recipients = [row.get('recipient') for row in rows]
        if any(not isinstance(recipient, str) or not recipient for recipient in recipients) or len(set(recipients)) != len(rows):
            return unknown
        inbox = sum(row.get('state') == 'inbox' and row.get('channel') == 'inapp'
                    and isinstance(row.get('provider_reference'), str) and bool(row['provider_reference']) for row in rows)
        accepted_count = sum(row.get('state') == 'accepted' for row in rows)
        if inbox == len(rows):
            return f'站内消息发送成功，全部 {inbox} 位收件人已入箱。'
        if accepted_count == len(rows):
            return accepted
        if inbox + accepted_count == len(rows):
            return f'全部收件人已处理，{inbox} 位已入箱，{accepted_count} 位由发送服务受理。'
        if inbox or accepted_count:
            return partial
        return failed if all(row.get('state') == 'failed' for row in rows) else unknown

    state = receipt.get('state')
    if state == 'subscription_confirmed' and isinstance(receipt.get('subscription_id'), str) and receipt['subscription_id']:
        return '通知订阅已确认并保存。'
    if state == 'accepted':
        return accepted
    if state in ('partial', 'partially_accepted'):
        return partial
    if state in ('failed', 'rejected', 'not_sent'):
        return failed
    return unknown


def _completed_send_preparation(item):
    """Use a host-published confirmation, not a tool's generic success flag."""
    args = item.get('args')
    if not isinstance(args, dict) or not isinstance(args.get('request_id'), str) or not args['request_id']:
        return False
    try:
        result = json.loads(item.get('full') or '{}')
    except (ValueError, TypeError):
        return False
    body = result.get('result') if isinstance(result, dict) and result.get('ok') is True else None
    if not isinstance(body, dict) or body.get('state') != 'prepared':
        return False
    confirmation = body.get('confirmation')
    return (isinstance(body.get('display_text'), str) and bool(body['display_text'])
            and isinstance(confirmation, dict) and confirmation.get('action') == 'confirm_send'
            and confirmation.get('requires_user_confirmation') is True)


def execution_receipt(context, events, office, status, updates=()):
    gaps = [f"{x['label']}仅提供部分预览" for x in context if x.get('truncated')]
    calculations = set()
    # A stopped turn can report observed facts. Its file scopes are already
    # cancelled and must not be reopened to validate artifacts or calculations.
    if status != 'cancelled':
        gaps.extend(office.quality_gaps())
        for ref, source in getattr(office, 'sources', {}).items():
            meta = source.get('meta', {})
            if meta.get('calculation_scope') != 'entire_sheet':
                continue
            try:
                complete = office.source_status(ref).get('complete')
            except TimeoutError:
                raise
            except (ValueError, OSError) as exc:
                if str(exc) in ('request_cancelled', 'request_timeout'):
                    raise
                complete = False
            if complete:
                calculations.add((meta.get('file_id'), meta.get('content_hash')))
    for source in office.reads.values():
        if source['complete']:
            continue
        # A complete computation can qualify its own workbook version without
        # pretending that a short text preview read every cell.
        if (source.get('scope') == 'extractable_text_only'
                and (source.get('file_id'), source.get('content_hash')) in calculations):
            continue
        if source.get('total_pages') is not None:
            gaps.append(f"{source['name']}：已覆盖{source.get('covered_pages', 0)}/{source['total_pages']}页文字")
        else:
            gaps.append(f"{source['name']}：已读取{source.get('covered_characters', 0)}/{source.get('total_characters', 0)}字符")
    # Keep audit failures, but do not present a corrected validation as outstanding.
    failures, recoverable, oversized_reads, office_preflights, audit_failures = [], [], [], [], []
    for item in events:
        if str(item.get('key', '')).startswith('intent:'):
            recoverable = []  # New frozen intent cannot repair an earlier identity.
            oversized_reads = []
            office_preflights = []
        if item.get('name') and item.get('state') in ('failed', 'denied'):
            failures.append(item)
            audit_failures.append(item)
            try:
                result = json.loads(item.get('full') or '{}')
            except (ValueError, TypeError):
                result = {}
            if (item['name'] in ('read_office', 'search_file', 'analyze_sheet')
                    and item['state'] == 'failed' and isinstance(result, dict)
                    and result.get('error') == 'office_task_declaration_required'
                    and (item.get('args') or {}).get('file_id')):
                # This refusal occurs before touching a file. A matching,
                # authorized read can repair it without rewriting its audit.
                office_preflights.append(item)
            if (item['name'] == 'read_tool_result' and item['state'] == 'failed'
                    and isinstance(result, dict) and result.get('error') == 'selected_fields_too_large'
                    and (item.get('args') or {}).get('result_ref')):
                oversized_reads.append(item)
            steps = (item.get('args') or {}).get('steps')
            if (item['name'] == 'update_analysis' and item['state'] == 'failed'
                    and isinstance(result, dict) and result.get('error') in {'completed_step_requires_source_evidence', 'objective_cannot_replace_file_target'}
                    and isinstance(steps, list) and steps
                    and all(isinstance(step, dict) and step.get('id') for step in steps)):
                recoverable.append(item)
        elif item.get('name') in ('read_office', 'search_file', 'analyze_sheet') and item.get('state') == 'done':
            try:
                result = json.loads(item.get('full') or '{}')
            except (ValueError, TypeError):
                result = {}
            if isinstance(result, dict) and result.get('ok') is True and result.get('content_hash'):
                for failure in tuple(office_preflights):
                    if failure['name'] == item['name'] and failure.get('args') == item.get('args'):
                        failures.remove(failure)
                        office_preflights.remove(failure)
        elif item.get('name') == 'read_tool_result' and item.get('state') == 'done':
            malformed = False
            try:
                result = json.loads(item.get('full') or '{}')
            except (ValueError, TypeError):
                result, malformed = {}, True
            # Runtime ok proves its unresolved errors were cleared. Only use
            # that host fact when the successful field body's audit was clipped;
            # never infer success from a malformed provider reply or partial run.
            clipped_success = (malformed and item.get('truncated') is True and status == 'ok'
                and isinstance((item.get('args') or {}).get('paths'), list)
                and bool(item['args']['paths']))
            if clipped_success or (isinstance(result, dict) and result.get('ok') is True
                    and isinstance(result.get('values'), list) and result['values']):
                for failure in tuple(oversized_reads):
                    if failure['args']['result_ref'] == (item.get('args') or {}).get('result_ref'):
                        failures.remove(failure)
                        oversized_reads.remove(failure)
        elif item.get('name') == 'update_analysis' and item.get('state') == 'done':
            try:
                result = json.loads(item.get('full') or '{}')
            except (ValueError, TypeError):
                result = {}
            if not isinstance(result, dict) or result.get('ok') is not True:
                continue
            completed = {step['id']: step for step in result.get('steps', [])
                         if isinstance(step, dict) and step.get('id') and step.get('status') == 'done'}
            for failure in tuple(recoverable):
                steps = failure['args']['steps']
                if all(step['id'] in completed and all(
                        step.get(key) == completed[step['id']].get(key)
                        for key in ('objective_id', 'request_id')) for step in steps):
                    failures.remove(failure)
                    recoverable.remove(failure)
        elif item.get('state') == 'done' and item.get('name') and _completed_send_preparation(item):
            failures = [failure for failure in failures if not (
                failure['state'] == 'failed' and failure['name'] == item['name'] and failure.get('args') == item['args'])]
    gaps += [f"{item.get('label') or item['name']}调用未成功" for item in failures]
    if status == 'partial':
        pending = getattr(office, 'pending_updates', None)
        if pending is None: pending = pending_office_updates(updates)
        gaps.extend(u['name'] + '更新未完成' for u in pending)
    if status != 'ok':
        gaps.append({'needs_input': '等待用户补充', 'cancelled': '用户已停止', 'partial': '本轮部分完成'}.get(status, '本轮未完成'))
    return {'deliverables': [a['name'] for a in office.artifacts],
            'evidence': list(dict.fromkeys(e.get('label') or e['name'] for e in events if e.get('name') and e.get('state') == 'done')),
            'gaps': list(dict.fromkeys(gaps)), 'scope': 'execution_only',
            'recovered_calls': [{'key': item.get('key'), 'name': item['name']} for item in audit_failures if item not in failures]}


def receipt_text(value):
    """Show dynamic receipt values as one safe line; keep stored values intact."""
    text = html.escape(' '.join(str(value).split()), quote=False)
    return re.sub(r'([\\`*_{}\[\]()#+!|~])', r'\\\1', text)


def public_context(context):
    # Legacy conversation history is tenant-scoped. Actual personal-memory/file
    # excerpts belong only in the account-private run journal and live response.
    # The professional-context preview is separately reduced to identity,
    # provenance, status, and version metadata before it reaches this boundary.
    return [{k: v for k, v in item.items()
             if item.get('source') == 'professional_context' or k not in ('preview', 'preview_truncated')}
            for item in context]


def turn_usage(events):
    """Sum provider counts once per conversation model call; missing is not zero.

    Cache/reasoning details are subsets, and plugin-internal calls are outside
    this ledger unless the platform exposes them as distinct model calls.
    """
    calls = {}
    for event in events:
        key = event.get('key', '')
        if key.startswith('model:'):
            previous = calls.get(key) or {}
            calls[key] = event.get('usage') or previous
    counts = []
    def valid(value):
        return type(value) is int and value >= 0
    for usage in calls.values():
        total = usage.get('total_tokens')
        if not valid(total):
            incoming = usage.get('prompt_tokens', usage.get('input_tokens'))
            outgoing = usage.get('completion_tokens', usage.get('output_tokens'))
            total = incoming + outgoing if valid(incoming) and valid(outgoing) else None
        if valid(total):
            counts.append(total)
    return {'total_tokens': sum(counts) if counts else None,
            'calls': len(calls), 'reported_calls': len(counts)}


def session_model_receipt(result):
    from .host_model_service import public_model_receipt
    return public_model_receipt(getattr(result, 'model_routing', None))


def execution_usage(events, mode_id, db_path=None, run_id=None, account=None):
    if mode_id not in {'dsh_native','expert'} or not db_path or not run_id:
        return turn_usage(events)
    import sqlite3
    from .model_observation import read_run_usage
    with closing(sqlite3.connect(db_path)) as conn:
        measured=read_run_usage(conn.execute,run_id,(account or {}).get('tenant_id'),(account or {}).get('account_id'))
    return {'calls':measured['attempts'],'reported_calls':measured['reported_attempts'],
            'total_tokens':measured['total_tokens'],'known_tokens':measured['known_tokens'],
            'unknown_calls':measured['unknown_attempts'],'completeness':measured['completeness'],
            'basis':'platform_attempt_ledger','includes_plugin_models':True}
