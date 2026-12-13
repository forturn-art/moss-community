"""Native tool adapter: live identity, file boundaries and business evidence."""
from .office_session import TOOL_NAMES as OFFICE_TOOLS
from .analysis_tools import NAMES as ANALYSIS_NAMES
from .conversation_input import correct, question
from .answer_calculation import NAME as CALCULATION_NAME, calculate
from .knowledge_context import knowledge_document_for_model
from .native_business_targets import NAME as TARGET_NAME
from .conversation_office_receipts import pending_office_updates, office_updates


def make_tool_executor(app, *, account, principal, conversation_id, msg, office, office_history,
                       analysis, native_targets, web_search, continuation, cancel, allowed,
                       professional_context, execution_scope, trial, state, clarification,
                       answer_quality, quality_source, calculation_receipts, events, business_state_lock, client_action=None):
    prior_updates = office_history.updates
    def dispatch(name, args, evidence_sink=None):
        nonlocal account, principal
        resolver = getattr(app, 'account_context', None)
        if callable(resolver):
            live = resolver(account.get('account_id'))
            if (not live or live.get('tenant_id') != account.get('tenant_id')
                    or live.get('account_id') != account.get('account_id')):
                return {'ok': False, 'error': 'trusted_current_account_required'}
            account = live
            principal = app.principal_from(live)
            office.account, office.principal, office._file_principal = dict(live), principal, principal
            analysis.account = live
            web_search.account, web_search.principal = dict(live), principal
        requested_files = [args.get(key) for key in ('file_id', 'parent_file_id', 'source_file_id')]
        if name == TARGET_NAME:
            requested_files.extend(item.get('source_file_id') for item in (args.get('requests') if isinstance(args.get('requests'), list) else [])
                                   if isinstance(item, dict))
        if trial:
            generated={artifact['id'] for artifact in office.artifacts}
            blocks=args.get('blocks')
            if isinstance(blocks,list):
                requested_files.extend(block.get('file_id') for block in blocks
                    if isinstance(block,dict) and block.get('file_id'))
            if any(fid and (not isinstance(fid,str) or fid not in generated) for fid in requested_files):
                return {'ok':False,'error':'trial_source_not_created_in_this_run'}
        office_history.ensure_files(requested_files, account, office.source_info)
        if name == TARGET_NAME:
            native_targets.gate.refresh_files([fid for fid in requested_files if isinstance(fid, str)])
        if name in {"use_resource", "use_capability"}:
            from .services.professional_context import professional_profile_session_present
            if (professional_context is not None
                    or professional_profile_session_present(app, conversation_id)):
                return {"ok": False, "error": "tool_unavailable_or_forbidden"}
        if execution_scope is not None:
            blocked = execution_scope.guard(args, office.artifacts)
            if blocked:
                return blocked
        if name == TARGET_NAME and name in allowed:
            result = native_targets.register(args)
            return result
        if name == "correct_input":
            result = correct(msg, args)
            if result.get("ok"):
                state["interpretation"] = result
            return result
        if name == "ask_user":
            result = question(args)
            if result.get("ok"):
                clarification.update(result)
            return result
        if name not in allowed and name not in ('correct_input','ask_user'):
            return {"ok":False,"error":"tool_unavailable_or_forbidden"}
        if name == CALCULATION_NAME:
            result=calculate(msg,args,source_reader=quality_source)
            if result.get('ok'):calculation_receipts.append(result)
            return result
        if name in ('search_web','read_web_page'):
            rejected=answer_quality.check_web(args)
            if rejected:return rejected
            args={key:value for key,value in args.items() if key!='weather_location'}
        if name in ANALYSIS_NAMES and name in allowed:
            result = native_targets.update_analysis(args) if name == 'update_analysis' else analysis.execute(name, args)
            if result.get('needs_input'):
                clarification.update(question(result))
            return result
        if name not in allowed or name not in {t["function"]["name"] for t in app._dialogue_tools_for(account, conversation_id)}:
            return {"ok": False, "error": "tool_unavailable_or_forbidden"}
        if name in OFFICE_TOOLS:
            if name in {'create_office','edit_office'} and analysis.intent_gate is None:
                return {'ok':False,'error':'native_target_registration_required'}
            guard = analysis.guard_office(name,args)
            if guard:
                return guard
            current_word = (native_targets.current_word_attachment()
                            if name == "read_office" and analysis.intent_gate is None else None)
            if current_word and args.get("file_id") == current_word:
                result = office.execute(name, args, include_writing_method=False)
            else:
                result = office.execute(name, args)
            if execution_scope is not None:
                execution_scope.record_artifacts(office.artifacts)
            if result.get('ok') and name in ('read_office', 'review_office', 'search_file', 'analyze_sheet'):
                fid = args.get('file_id')
                record = office.store.get(fid) if fid else None
                relevant = [u for u in pending_office_updates(prior_updates + office_updates(events, office.store, office.artifacts, office.account))
                            if u.get('parent_file_id') == fid or (not u.get('parent_file_id') and record and u['name'] == record['name'])]
                if relevant:
                    result = {**result, 'revision_state': {'state': 'pending', 'file_id': fid, 'updates': relevant,
                              'message': '当前读取的是可用旧版，所列用户修改尚未成功产生新版。读取或检查成功、内容相似不能消除实际失败；如需完成修改须真正写入对应新版，否则如实保留缺口。'}}
            return result
        result = app._dialogue_tool_executor(name, args, principal=principal, conversation_id=conversation_id, account=account, web_search=web_search, database_cancel=cancel, evidence_sink=evidence_sink, continuation=continuation,
                                             **({'client_action':client_action} if client_action else {}))
        if name == "read_document":
            result = knowledge_document_for_model(result)
        if name == "query_data" and isinstance(result, dict) and result.get("ok"):
            ref = office.add_data(result, str(args.get("question") or ""), database_request=args)
            return {**result, "items": (result.get("items") or [])[:20], "data_ref": ref,
                    "preview_rows": min(20, len(result.get("items") or [])), "preview_only": len(result.get("items") or []) > 20}
        return result

    def execute_body(name, args):
        if cancel.is_set(): return {'ok':False,'error':'cancelled'}
        if name == TARGET_NAME: return dispatch(name,args)
        if name == "edit_office":
            args = native_targets.bind_office_edit_arguments(name, args)
        operation_tools=app._dialogue_operation_tools_for(account,conversation_id)
        return analysis.execute_bound_tool(name,args,dispatch,operation_tools=operation_tools)

    def execute(name,args):
        # Existing analysis/evidence state is mutable and was a serial contract.
        # Keep its transitions atomic while the official SDK owns scheduling.
        with business_state_lock:
            return execute_body(name,args)

    return execute
