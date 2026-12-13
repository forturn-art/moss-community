"""Conversation history: equivalent handlers with explicit dynamic dependencies."""
from __future__ import annotations
from .request_models import ConversationArchiveRequest
from .request_models import ConversationCreateRequest
from .request_models import ConversationFeedbackRequest
from .request_models import ConversationModelRequest
from .request_models import ConversationPinRequest
from .request_models import ConversationProjectRequest
from .request_models import ConversationRenameRequest
from .request_models import ConversationRunControl
from .request_models import ConversationInteractionAnswer
from .request_models import ConversationInteractionAnswerResume, ConversationClientActionClaim
from .request_models import MoveToProjectRequest
from .request_models import ProjectCreateRequest
from .request_models import ProjectFolderRepairRequest
from .request_models import ProjectRenameRequest
from fastapi import Depends
from fastapi import HTTPException
import json
import uuid
from contextlib import contextmanager


def create_handlers(*,
    _heal_stale_thinking,
    _own_conversation,
    get_context_config_store,
    get_conv_store,
    get_file_store,
    get_current_account,
    get_memory_store,
    require_permission,
    get_audit_store=None,
    resolve_dialogue_profile=None,
):
    from ..conversation_runs import ConversationBusy, RunJournal

    def _folder_action(action, acct, **values):
        from ..library_migration import library_active
        if library_active(get_file_store().db_path):
            from ._library_file_bridge import catalog
            from ..hosting import principal_from
            return catalog(action, principal_from(acct), **values)
        store=get_file_store()
        if action=='create_folder':return store.create_folder(values['name'],acct['tenant_id'],acct['account_id'])
        if action=='delete_folder':return store.delete_folder(values['folder_id'],acct['tenant_id'],acct['account_id'])
        raise ValueError('invalid_folder_action')

    def _journal():
        return RunJournal(get_conv_store().db_path)

    @contextmanager
    def _idle_mutation(cid):
        try:
            with _journal().mutation_guard(cid):
                yield
        except ConversationBusy as exc:
            raise HTTPException(status_code=409, detail="另外一个终端正在操作，此对话无法使用") from exc

    def create_conversation(req: ConversationCreateRequest, acct: dict = Depends(get_current_account)):
        tenant = acct["tenant_id"]
        project_id = req.project if req.project and req.project.strip() else None
        # Ordinary drafts require an owned project; professional profiles resolve their owned default.
        if req.dialogue_profile_id is None and project_id is None:
            raise HTTPException(status_code=400, detail="请先创建或选择项目，再新建会话")
        if project_id is not None:
            _proj = get_conv_store().get_project(project_id, tenant=tenant, owner_account_id=acct["account_id"])
            if _proj is None or _proj.get("tenant") != tenant:
                raise HTTPException(status_code=404, detail="项目不存在")
        profile = None
        name = req.name
        if req.dialogue_profile_id is not None:
            if not callable(resolve_dialogue_profile):
                raise HTTPException(status_code=503, detail="专业会话创建暂不可用")
            def create_default_project(project_name):
                return create_project(ProjectCreateRequest(name=project_name), acct)

            def cleanup_default_project(project):
                get_conv_store().delete_project(project["id"], tenant, owner_account_id=acct["account_id"])
                if project.get("folder_id"):
                    _folder_action("delete_folder",acct,folder_id=project["folder_id"])

            profile = resolve_dialogue_profile(
                req.dialogue_profile_id, acct, project_id,
                create_project=create_default_project, cleanup_project=cleanup_default_project)
            prefix = profile.get("title_prefix", "").strip()
            # Keep the ordinary draft sentinel so the first-message title
            # logic can name this conversation, independent of its profile.
            if name != ConversationCreateRequest.model_fields["name"].default and prefix and not name.startswith(prefix):
                name = f"{prefix} {name}"
        # Empty drafts may already carry attachment-only state in the client,
        # which the server cannot infer from message_count. Never delete them
        # implicitly; only an explicit user deletion is safe.
        try:
            return get_conv_store().create(
                name, tenant, project=profile["platform_project_id"] if profile is not None else project_id,
                owner_account_id=acct["account_id"],
                professional_profile=profile, require_project_owner=True,
            )
        except ValueError as exc:
            if str(exc) == 'personal_project_not_found':
                raise HTTPException(status_code=404, detail='项目不存在') from exc
            raise


    def delete_conversation(cid: str, acct: dict = Depends(get_current_account), permanent: bool = False):
        """用户明确删除会话时级联删除消息、运行记录与目标；限本租户。"""
        if _own_conversation(cid, acct) is None:
            raise HTTPException(status_code=404, detail="会话不存在")
        with _idle_mutation(cid):
            if permanent:
                from ..conversation_management import purge_owned_conversation
                try:
                    return purge_owned_conversation(get_conv_store(), acct, cid)
                except ValueError as exc:
                    if str(exc) == 'conversation_not_found':
                        raise HTTPException(status_code=404, detail="会话不存在") from None
                    if str(exc) == 'conversation_share_pending':
                        raise HTTPException(status_code=409, detail="此会话正在分享，请等待分享结束后再删除") from None
                    raise
            get_conv_store().delete(cid)
        return {"ok": True}


    def mark_conversation_read(cid: str, acct: dict = Depends(get_current_account)):
        """标记会话已读（用户查看后清除未读红点）。限本租户。"""
        if _own_conversation(cid, acct) is None:
            raise HTTPException(status_code=404, detail="会话不存在")
        get_conv_store().set_read(cid)
        return {"ok": True}


    def get_conversation_run(rid: str, after: int = 0, acct: dict = Depends(get_current_account)):
        from ..conversation_runs import RunJournal
        value = RunJournal(get_conv_store().db_path).get(rid, acct, after)
        if value is None:
            raise HTTPException(status_code=404, detail="运行记录不存在")
        return value


    def control_conversation_run(rid: str, req: ConversationRunControl, acct: dict = Depends(get_current_account)):
        result = _journal().control(rid, acct, req.action, req.text, req.terminal_id, req.control_token)
        if result == "not_found":
            raise HTTPException(status_code=404, detail="运行记录不存在")
        if result == "not_owner":
            raise HTTPException(status_code=409, detail="另外一个终端正在操作，此对话无法使用")
        if result != "accepted":
            raise HTTPException(status_code=409, detail="本轮已结束或暂不能接收补充，请保留为下一条消息")
        return {"ok": True, "state": result, "run_id": rid}


    def _client_dispatch(rid, request_id, req, acct, *, preview=False):
        try:
            return _journal().claim_client_action(rid,acct,request_id,**req.model_dump(),preview=preview)
        except (ValueError, PermissionError) as exc:
            error = str(exc)
            raise HTTPException(status_code=404 if error in {'not_found','interaction_not_found'} else 409,
                                detail={'code':error}) from None

    def preview_conversation_client_action(rid: str, request_id: str, req: ConversationClientActionClaim,
                                           acct: dict = Depends(get_current_account)):
        return _client_dispatch(rid,request_id,req,acct,preview=True)

    def claim_conversation_client_action(rid: str, request_id: str, req: ConversationClientActionClaim,
                                         acct: dict = Depends(get_current_account)):
        return _client_dispatch(rid,request_id,req,acct)

    def answer_conversation_interaction(rid: str, request_id: str, req: ConversationInteractionAnswer,
                                        acct: dict = Depends(get_current_account)):
        result = _journal().answer_interaction(rid, acct, request_id,
            version=req.version, idempotency_key=req.idempotency_key, answer=req.answer,
            terminal_id=req.terminal_id, control_token=req.control_token)
        if not result['ok']:
            error = result['error']
            code = (404 if error in {'not_found', 'interaction_not_found'} else
                    422 if error in {'invalid_idempotency_key', 'invalid_interaction_answer'} else
                    410 if error == 'interaction_expired' else 409)
            raise HTTPException(status_code=code, detail={'code': error,
                'message': '本次答复未受理，请读回当前运行状态；不要自动重新发起执行。'})
        return result

    def resume_conversation_interaction_answer(
            rid: str, request_id: str, req: ConversationInteractionAnswerResume,
            acct: dict = Depends(get_current_account)):
        result = _journal().resume_interaction_answer(rid, acct, request_id, **req.model_dump())
        if not result['ok']:
            error = result['error']
            code = 404 if error in {'not_found', 'interaction_not_found'} else 409
            raise HTTPException(status_code=code, detail={'code': error,
                'message': '当前无法接着答，请刷新交互状态。'})
        return result


    def _project_turn_status(convs, acct):
        if not convs:
            return convs
        journal = _journal()
        from ..background_task_store import BackgroundTaskStore
        ids = [conv["id"] for conv in convs]
        latest = journal.latest_statuses(ids, acct)
        background = BackgroundTaskStore(get_conv_store().db_path).conversation_activities(
            ids, acct["tenant_id"], acct["account_id"])
        busy = journal.busy_conversation_ids(ids)
        for conv in convs:
            conv["background_activity"] = background.get(conv["id"])
            conv["turn_busy"] = conv["id"] in busy
            conv["latest_run_status"] = latest.get(conv["id"])
        _heal_stale_thinking([conv for conv in convs if not conv["turn_busy"]])
        return convs


    def list_conversations(acct: dict = Depends(get_current_account)):
        """会话列表（按登录账号租户隔离；含累计运行时长 total_duration_ms）。"""
        convs = get_conv_store().list_all(tenant=acct["tenant_id"], owner_account_id=acct["account_id"])
        return _project_turn_status(convs, acct)


    def list_conversations_page(category: str = "recent", q: str = "", cursor: str = "",
                                limit: int = 50, acct: dict = Depends(get_current_account), management: bool = False):
        if len(q) > 200 or len(cursor) > 4096:
            raise HTTPException(status_code=422, detail="搜索词或分页游标无效")
        try:
            if management:
                from ..conversation_management import management_page
                page = management_page(get_conv_store(), acct, category=category, query=q, cursor=cursor, limit=limit)
                page["items"] = _project_turn_status(page["items"], acct)
                return page
            page = get_conv_store().list_page(
                tenant=acct["tenant_id"], owner_account_id=acct["account_id"],
                category=category, query=q, cursor=cursor, limit=limit)
            page["items"] = _project_turn_status(page["items"], acct)
            return page
        except ValueError as exc:
            if str(exc) in {"invalid_category", "invalid_limit", "invalid_cursor", "invalid_query", "invalid_account"}:
                raise HTTPException(status_code=422, detail="会话分类、分页参数或游标无效") from None
            raise


    def pin_conversation(cid: str, req: ConversationPinRequest, acct: dict = Depends(get_current_account)):
        if _own_conversation(cid, acct) is None:
            raise HTTPException(status_code=404, detail="会话不存在")
        with _idle_mutation(cid):
            conv = get_conv_store().set_pinned(cid, req.pinned)
        if conv is None:
            raise HTTPException(status_code=404, detail="会话不存在")
        return conv


    def mark_conversation_unread(cid: str, acct: dict = Depends(get_current_account)):
        if _own_conversation(cid, acct) is None:
            raise HTTPException(status_code=404, detail="会话不存在")
        with _idle_mutation(cid):
            conv = get_conv_store().set_unread(cid)
        if conv is None:
            raise HTTPException(status_code=404, detail="会话不存在")
        return {"ok": True, "id": cid, "unread": bool(conv.get("unread"))}


    def get_conversation(cid: str, acct: dict = Depends(get_current_account), status_only: bool = False):
        conv = _own_conversation(cid, acct)
        if conv is None:
            raise HTTPException(status_code=404, detail="会话不存在")
        journal = _journal()
        turn_lock = journal.turn_status(cid)
        if status_only:
            response = {"conversation": conv, "turn_lock": turn_lock}
            if conv.get("completion_notice_enabled"):
                notice = get_conv_store().completion_notice_cursor(cid, acct)
                response.update(completion_message_id=notice["message_id"], completion_cursor=notice["cursor"])
            return response
        messages = get_conv_store().messages(cid)
        # Restore actual excerpts only from an account-private run, never from the
        # legacy tenant-scoped message/trace tables.
        for message in messages:
            try:
                meta = json.loads(message.get('meta') or '{}')
                if message.get('role') == 'assistant' and any(
                    message['id'].startswith(prefix) and isinstance(meta.get(marker), dict)
                    for prefix, marker in (('plugin-completion-', 'plugin_completion'),
                                           ('plugin-progress-blocked-', 'plugin_progress_blocked'))
                ):
                    # Structured chat clients render the answer field. The stored body is
                    # authoritative, including for notices written by an older host.
                    meta['answer'] = message['content']
                    display_runtime = {'steps': []}
                    terminal = meta.get('plugin_completion')
                    if isinstance(terminal, dict):
                        state = {'success': 'ok', 'failure': 'failed', 'stopped': 'cancelled'}.get(terminal.get('outcome'))
                        if state:
                            display_runtime['status'] = state
                    meta['runtime'] = display_runtime
                    message['meta'] = json.dumps(meta, ensure_ascii=False)
                    continue
                if meta.get('_conversation_office') and meta.get('run_id'):
                    run = journal.get(meta['run_id'], acct)
                    if run and run.get('conversation_id') == cid:
                        if run.get('interactions', {}).get('plan') or run.get('interactions', {}).get('requests'):
                            meta['interactions'] = run['interactions']
                        meta['runtime'] = {'status': run['status'], 'elapsed': run['elapsed'],
                                           'steps': [event for event in run['events'] if event.get('type') == 'trajectory_step']}
                        if run.get('output', {}).get('context'):
                            meta['context'] = run['output']['context']
                        if meta.get('_stream_interrupted'):
                            meta['files'] = run['output'].get('files', [])
                            meta['usage'] = run['output'].get('usage')
                        message['meta'] = json.dumps(meta, ensure_ascii=False)
            except (ValueError, TypeError, AttributeError):
                continue
        from .. import runtime
        native_state = None
        if runtime._native_sdk_sessions is not None:
            try:
                native_state = runtime._native_sdk_sessions.state(
                    tenant=acct['tenant_id'], account=acct['account_id'], conversation_id=cid)
            except PermissionError:
                raise HTTPException(status_code=404, detail='会话不存在') from None
            except (ValueError, RuntimeError, OSError):
                native_state = {'available': False, 'error': 'native_state_unavailable'}
        return {"conversation": conv, "messages": messages, "active_run": journal.active_for(cid, acct), "turn_lock": turn_lock,
                **({'native_state':native_state} if native_state is not None else {})}


    def rename_conversation(cid: str, req: ConversationRenameRequest, acct: dict = Depends(get_current_account)):
        if _own_conversation(cid, acct) is None:
            raise HTTPException(status_code=404, detail="会话不存在")
        with _idle_mutation(cid):
            conv = get_conv_store().rename(cid, req.name)
        if conv is None:
            raise HTTPException(status_code=404, detail="会话不存在")
        return conv


    def fork_conversation(cid: str, acct: dict = Depends(get_current_account)):
        return _fork_conversation(cid, None, acct)

    def _fork_conversation(cid, mid, acct):
        from .. import runtime
        from ..native_sdk_process import NativeSDKError
        if _own_conversation(cid, acct) is None:
            raise HTTPException(status_code=404, detail="会话或消息不存在")
        with _idle_mutation(cid):
            store = get_conv_store()
            messages = store.messages(cid)
            selected = (next((m for m in messages if m['id'] == mid), None)
                        if mid is not None else messages[-1] if messages else None)
            if selected is None:
                if mid is not None:
                    raise HTTPException(status_code=404, detail="会话或消息不存在")
                return store.fork(cid)
            try:
                meta = json.loads(selected.get('meta') or '{}')
            except (TypeError, ValueError):
                meta = {}
            source = (meta.get('native_source') or meta.get('branch_source')) if isinstance(meta, dict) else None
            if selected['role'] != 'assistant' or not isinstance(source, dict):
                raise HTTPException(status_code=409, detail="这条消息缺少可核验的历史边界，暂不能创建分支；原对话仍保留")
            service = runtime._native_sdk_sessions
            if service is None:
                raise HTTPException(status_code=503, detail="原生会话服务暂不可用，分支未创建")
            child_id = str(uuid.uuid4())
            try:
                receipt = service.fork(tenant=acct['tenant_id'], account=acct['account_id'],
                    conversation_id=cid, child_id=child_id, source=source)
            except PermissionError as exc:
                raise HTTPException(status_code=404, detail="会话或消息不存在") from exc
            except (ValueError, NativeSDKError) as exc:
                raise HTTPException(status_code=409, detail="未能确认分支历史已保存，分支未创建；原对话仍保留") from exc
            if _own_conversation(cid, acct) is None:
                raise HTTPException(status_code=404, detail="会话或消息不存在")
            conv = store.fork_at(cid, selected['id'], branch_id=child_id,
                native_branch=receipt, identity=(acct['tenant_id'], acct['account_id']))
            if conv is None:
                raise HTTPException(status_code=409, detail="原对话已变化，分支未创建")
            return conv


    def archive_conversation(cid: str, req: ConversationArchiveRequest, acct: dict = Depends(get_current_account)):
        """归档 / 取消归档会话（原型左侧导航 ⋯ 菜单，限本租户）。"""
        if _own_conversation(cid, acct) is None:
            raise HTTPException(status_code=404, detail="会话不存在")
        with _idle_mutation(cid):
            conv = get_conv_store().archive(cid, req.archived)
        if conv is None:
            raise HTTPException(status_code=404, detail="会话不存在")
        return conv


    def set_conversation_project(cid: str, req: ConversationProjectRequest, acct: dict = Depends(get_current_account)):
        """Move only to another validated personal project; legacy ungrouped remains readable."""
        if _own_conversation(cid, acct) is None:
            raise HTTPException(status_code=404, detail="会话不存在")
        with _idle_mutation(cid):
            if not isinstance(req.project, str) or not req.project.strip():
                if (_own_conversation(cid, acct) or {}).get('professional_profile'):
                    raise HTTPException(status_code=409, detail="专业会话绑定的项目不能更改")
                raise HTTPException(status_code=400, detail="请选择目标项目，会话不能移出为未分组")
            if req.project and get_conv_store().get_project(req.project, tenant=acct["tenant_id"], owner_account_id=acct["account_id"]) is None:
                raise HTTPException(status_code=404, detail="项目不存在")
            conv = get_conv_store().set_project(cid, req.project, tenant=acct["tenant_id"], owner_account_id=acct["account_id"])
        if conv is None:
            raise HTTPException(status_code=404, detail="会话不存在")
        return conv


    def move_conversation_to_project(cid: str, req: MoveToProjectRequest, acct: dict = Depends(get_current_account)):
        """Phase 5：将对话移入项目（验证双方归属当前租户）。"""
        conv = _own_conversation(cid, acct)
        if conv is None:
            raise HTTPException(status_code=404, detail="会话不存在")
        project_id = req.project_id
        with _idle_mutation(cid):
            if not isinstance(project_id, str) or not project_id.strip():
                if conv.get('professional_profile'):
                    raise HTTPException(status_code=409, detail="专业会话绑定的项目不能更改")
                raise HTTPException(status_code=400, detail="请选择目标项目，会话不能移出为未分组")
            if project_id:
                proj = get_conv_store().get_project(project_id, tenant=acct["tenant_id"], owner_account_id=acct["account_id"])
                if not proj or proj.get("tenant") != acct["tenant_id"]:
                    raise HTTPException(status_code=404, detail="项目不存在")
            changed = get_conv_store().set_project(cid, project_id, tenant=acct["tenant_id"], owner_account_id=acct["account_id"])
        if changed is None:
            raise HTTPException(status_code=409, detail="专业会话绑定的项目不能更改")
        return {"ok": True}


    def list_projects(acct: dict = Depends(get_current_account)):
        """项目（工作区文件夹）列表（按登录账号租户隔离，Phase 5：过滤已软删除）。"""
        store = get_conv_store()
        if 'memory:read' in (acct.get('permissions') or []):
            try:
                store.personal_projects.import_memory(acct['tenant_id'], acct['account_id'], get_memory_store())
            except HTTPException as exc:
                if exc.status_code not in (403, 503):
                    raise
                # A disabled provider cannot make ordinary personal projects
                # unavailable; legacy memory-only ownership is retried later.
                import logging
                logging.getLogger(__name__).warning('legacy_project_memory_scan_unavailable status=%s', exc.status_code)
        markers = store.professional_project_markers(acct["tenant_id"], acct.get("account_id", ""))
        available = set()
        if callable(resolve_dialogue_profile):
            # Navigation is filtered with fresh profile authorization, without
            # resolving defaults or creating anything during a list request.
            profiles = getattr(resolve_dialogue_profile, "available_profiles", None)
            if callable(profiles):
                available = {(item["provider"], item["id"]) for item in profiles(acct)["profiles"]}
        return [{**project, "professional_profiles": [
            item for item in markers.get(project["id"], [])
            if (item["provider"], item["profile_id"]) in available
        ]} for project in store.list_projects(acct["tenant_id"], owner_account_id=acct["account_id"])]


    def create_project(req: ProjectCreateRequest, acct: dict = Depends(get_current_account)):
        """新建项目（原型左侧导航工作区 + 按钮，归属登录账号租户）。Phase 5：自动建资源库目录。"""
        tenant = acct["tenant_id"]
        # Phase 5：项目创建时自动在资料库建对应目录
        folder = _folder_action("create_folder",acct,name=f"project_{req.name}")
        folder_id = folder["id"]
        try:
            return get_conv_store().create_project(req.name, req.description, tenant, folder_id=folder_id, owner_account_id=acct["account_id"])
        except Exception:
            _folder_action("delete_folder",acct,folder_id=folder_id)
            raise


    def conversation_insight(cid: str, acct: dict = Depends(get_current_account)):
        """会话上下文洞察：消息统计 + token 窗口占用 + 估算成本（限本租户）。"""
        if _own_conversation(cid, acct) is None:
            raise HTTPException(status_code=404, detail="会话不存在")
        data = get_conv_store().insight(cid)
        if data is None:
            raise HTTPException(status_code=404, detail="会话不存在")
        _cc = get_context_config_store().get_config(acct["tenant_id"])
        data["context_window"] = _cc["context_window"]
        data["usage_pct"] = round(data["est_tokens"] / data["context_window"] * 100, 2)
        return data


    def set_conversation_model(cid: str, req: ConversationModelRequest, acct: dict = Depends(get_current_account)):
        """会话级模型切换（DSH 式 model selection，限本租户）。"""
        if _own_conversation(cid, acct) is None:
            raise HTTPException(status_code=404, detail="会话不存在")
        conv = get_conv_store().set_model(cid, req.model)
        if conv is None:
            raise HTTPException(status_code=404, detail="会话不存在")
        return conv


    def add_conversation_feedback(cid: str, req: ConversationFeedbackRequest, acct: dict = Depends(get_current_account)):
        """会话级点赞/点踩落库（决定账 #42：Q2=B 会话级；message_id 预留消息级）。"""
        if _own_conversation(cid, acct) is None:
            raise HTTPException(status_code=404, detail="会话不存在")
        if req.vote not in ("up", "down"):
            raise HTTPException(status_code=400, detail="vote 必须是 up 或 down")
        rec = get_conv_store().add_feedback(cid, req.vote, tenant=acct["tenant_id"], comment=req.comment.strip(), message_id=req.message_id)
        if rec is None:
            raise HTTPException(status_code=404, detail="会话不存在")
        return rec


    def list_conversation_feedback(cid: str, acct: dict = Depends(get_current_account)):
        """读某会话的反馈列表（限本租户）。"""
        if _own_conversation(cid, acct) is None:
            raise HTTPException(status_code=404, detail="会话不存在")
        return get_conv_store().feedbacks(cid)


    def fork_conversation_at(cid: str, mid: str, acct: dict = Depends(get_current_account)):
        """从指定消息分叉新会话（DSH 式 branch-from-message，限本租户）。"""
        return _fork_conversation(cid, mid, acct)


    def repair_project_folder(pid: str, req: ProjectFolderRepairRequest, acct: dict = Depends(get_current_account)):
        """Repair only a dangling own-project mount; no rename/name guessing."""
        from ..library_migration import library_active
        if library_active(get_file_store().db_path):
            from ._library_file_bridge import catalog
            from ..hosting import principal_from
            identity=principal_from(acct)
            def folder_validator(fid):
                try:
                    row=catalog('get_folder',identity,folder_id=fid)
                    return row.get('owner_account_id')==acct['account_id'] and row.get('tenant')==acct['tenant_id']
                except HTTPException as exc:
                    if exc.status_code==404:return False
                    raise
        else:
            folder_validator = None
        result=get_conv_store().personal_projects.repair_folder(pid,acct['tenant_id'],acct['account_id'],
            req.expected_folder_id,req.folder_id,folder_exists=folder_validator)
        if result['status']=='not_found':raise HTTPException(404,detail='项目或本人目录不存在')
        if result['status'] not in ('repaired','unchanged'):
            raise HTTPException(409,detail='项目目录已变化或原关联仍有效，请重新读取')
        return result['project']


    def rename_project(pid: str, req: ProjectRenameRequest, acct: dict = Depends(get_current_account)):
        """项目（工作区文件夹）改名（限本租户）。"""
        p = get_conv_store().rename_project(pid, req.name, acct["tenant_id"], owner_account_id=acct["account_id"])
        if p is None:
            raise HTTPException(status_code=404, detail="项目不存在")
        return p


    def _remove_project(pid, acct, *, permanent):
        store = get_conv_store()
        journal = _journal()
        # Refresh stale turns under the shared admission guard. The store also
        # rechecks ownership and durable run/turn rows in its writer transaction.
        with journal.admission_guard():
            journal.refresh_project_turns(pid, acct)
            remove = store.purge_project if permanent else store.delete_project_checked
            result = remove(pid, acct["tenant_id"], acct["account_id"])
        if result.get("status") == "not_found":
            raise HTTPException(status_code=404, detail="项目不存在")
        if result.get("status") == "forbidden_conversation":
            action = "彻底删除" if permanent else "删除"
            raise HTTPException(status_code=409, detail=f"项目还有其他账号的会话，无法{action}，请先由相应账号移出")
        if result.get("status") == "in_flight":
            raise HTTPException(status_code=409, detail="项目内有正在运行的会话，请结束后重试")
        if result.get("status") != ("purged" if permanent else "deleted"):
            raise HTTPException(status_code=503, detail="项目删除未完成")
        return result


    def delete_project(pid: str, acct: dict = Depends(get_current_account)):
        """Soft-delete only after atomic ownership and in-flight checks."""
        _remove_project(pid, acct, permanent=False)
        return {"ok": True}


    def purge_project(pid: str, acct: dict = Depends(get_current_account)):
        result = _remove_project(pid, acct, permanent=True)
        audit = get_audit_store() if callable(get_audit_store) else None
        if audit is None or not callable(getattr(audit, "record_once", None)):
            raise HTTPException(status_code=503, detail="项目删除审计暂不可用")
        audit_object = json.dumps({"project_id": pid,
                                   "moved_conversations": result["moved_conversations"],
                                   "outcome": "purged"}, ensure_ascii=False, sort_keys=True)
        if not audit.record_once(f"project-purge:{acct['tenant_id']}:{acct['account_id']}:{pid}",
                                 "项目彻底删除", "项目", audit_object,
                                 tenant=acct["tenant_id"], account=acct["account_id"]):
            raise HTTPException(status_code=503, detail="项目删除审计暂不可用")
        return {"ok": True, "project_id": pid,
                "moved_conversations": int(result["moved_conversations"] or 0)}


    def list_deleted_projects(acct: dict = Depends(get_current_account)):
        """Phase 5：列出已删除但未过期的项目（限本租户）。"""
        return get_conv_store().list_projects(acct["tenant_id"], include_deleted=True, owner_account_id=acct["account_id"])


    def cleanup_projects(acct: dict = Depends(require_permission("platform:admin"))):
        """Phase 5：手动触发清理超过30天的已删除项目及其记忆数据（platform:admin）。"""
        count = get_conv_store().cleanup_expired_projects_full(get_memory_store(), days=30)
        return {"ok": True, "cleaned": count}


    return {
        'create_conversation': create_conversation,
        'delete_conversation': delete_conversation,
        'mark_conversation_read': mark_conversation_read,
        'get_conversation_run': get_conversation_run,
        'control_conversation_run': control_conversation_run,
        'answer_conversation_interaction': answer_conversation_interaction,
        'preview_conversation_client_action': preview_conversation_client_action,
        'claim_conversation_client_action': claim_conversation_client_action,
        'resume_conversation_interaction_answer': resume_conversation_interaction_answer,
        'list_conversations': list_conversations,
        'list_conversations_page': list_conversations_page,
        'get_conversation': get_conversation,
        'rename_conversation': rename_conversation,
        'fork_conversation': fork_conversation,
        'archive_conversation': archive_conversation,
        'set_conversation_project': set_conversation_project,
        'move_conversation_to_project': move_conversation_to_project,
        'list_projects': list_projects,
        'create_project': create_project,
        'conversation_insight': conversation_insight,
        'set_conversation_model': set_conversation_model,
        'add_conversation_feedback': add_conversation_feedback,
        'list_conversation_feedback': list_conversation_feedback,
        'fork_conversation_at': fork_conversation_at,
        'rename_project': rename_project,
        'repair_project_folder': repair_project_folder,
        'delete_project': delete_project,
        'pin_conversation': pin_conversation,
        'mark_conversation_unread': mark_conversation_unread,
        'purge_project': purge_project,
        'list_deleted_projects': list_deleted_projects,
        'cleanup_projects': cleanup_projects,
    }
