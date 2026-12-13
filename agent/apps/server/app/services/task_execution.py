"""Task execution: equivalent handlers with explicit dynamic dependencies."""
from __future__ import annotations
from ..api.request_models import RefinePromptRequest
from ..api.request_models import TaskToggleRequest
from ..api.request_models import TaskTrialRequest
from ..api.request_models import _TaskCancelled
from ..models import Task
from ..library_datasets import DatasetService
from ..models import TaskRunRecord
from ..models import TaskSpec
from fastapi import Depends
from fastapi import HTTPException
from fastapi import Request
import json
import os
import threading
import time
from ..auth import check_permission, effective_account_permissions
from ..background_task_store import is_background_task


def create_handlers(*,
    original_name,
    get_FILES_DIR,
    get_RUNNING_EVENTS,
    _audit_record,
    _call__execute_run,
    _call__execute_task_run,
    _call__own_task,
    _call__principal_for_task,
    get_file_store,
    get_current_account,
    hosting_call_capability,
    now_iso,
    principal_from,
    get_runtime,
    get_storage_control_store,
    get_store,
    get_task_store,
    get_tenant_store,
    native_memory_tick=None,
    freeze_locale_context=None,
):
    def _ordinary(value):
        if is_background_task(value):
            raise HTTPException(status_code=409,detail='后台绑定须通过公开后台接口操作')

    def _own_task(task_id: str, acct: dict) -> Task | None:
        """取本租户本账号任务（跨租户/跨账号/未归属均返回 None；AT-03 每用户归属）。"""
        task = get_task_store().get(task_id)
        if task is None or task.tenant != acct["tenant_id"]:
            return None
        # 严格按 owner 归属：未归属（空 owner）与同租户他人任务均不可操作
        if task.owner_account_id != acct["account_id"]:
            return None
        return task


    def _principal_for_task(owner: str, tenant: str):
        """任务执行前重新读取可信 owner（决定账 #52 任务5 E03 + R4）：撤权/停用/缺 owner/缺 task:run → 可解释失败，不默认系统身份。"""
        if not owner:
            raise HTTPException(status_code=409, detail="任务缺少所有者，无法执行；请迁移任务所有者后重试")
        owner_acct = get_tenant_store().get_account(owner)
        if owner_acct is None or owner_acct.get("status") != "active":
            raise HTTPException(status_code=409, detail="任务所有者已停用或不存在，已阻止执行")
        if owner_acct.get("tenant_id") != tenant:
            raise HTTPException(status_code=409, detail="任务所有者与任务租户不一致，已阻止执行")
        # R4：撤权（失去 task:run）后不得取得执行身份（platform:admin 视为全通过）
        # 决定账 #59：用有效权限（组织继承 + 账号例外），不用账号表原始 permissions
        perms = set(effective_account_permissions(get_tenant_store(), owner_acct))
        if "platform:admin" not in perms and "task:run" not in perms:
            raise HTTPException(status_code=403, detail="任务所有者已失去运行权限，已阻止执行")
        return principal_from({"account_id": owner_acct["id"], "tenant_id": owner_acct["tenant_id"],
                               "permissions": list(perms)})


    def _execute_run(cap_id: str, payload: dict, key_req: str, task_id: str, tenant: str, owner: str,
                     is_trial: bool, mark_task: Task | None = None, task_spec: TaskSpec | Task | None = None) -> TaskRunRecord:
        """统一执行链路（正式 / 试运行 / 草稿试运行）：原子预留 running 记录 → 执行 → 回写同一条记录。

    - 原子预留 + 配额校验 + 同任务互斥，执行中可见 running 占位。
    - 关键要求经可信执行上下文（compose_task）注入，不伪造能力输入字段。
    - 停止请求（cancel_event）→ 运行底座 kill；结束回写 stopped，不伪造 success。
    - 无异常但必需输出缺失 → incomplete，不伪装完整成功。
    """
        _ordinary(payload)
        if mark_task is not None:_ordinary(mark_task)
        task_name = mark_task.name if mark_task is not None else ""
        cfg = get_storage_control_store().get_config(tenant).get("run_records", {})
        effective_prompt = (task_spec.refined_prompt.strip() or task_spec.prompt.strip()) if task_spec is not None else ""
        snapshot = dict(payload)
        if effective_prompt:
            snapshot["_task_snapshot"] = {k: getattr(task_spec, k) for k in ("prompt", "refined_prompt", "capability_ids", "project_id", "key_requirement")}
            snapshot["_task_snapshot"]["key_requirement"] = key_req
        rec, _refused = get_task_store().reserve_run_with_reason(task_id, cap_id, tenant, owner, snapshot, is_trial,
                                     cfg.get("count_limit"), cfg.get("size_limit_bytes"), task_name=task_name)
        if rec is None:
            # B3：四种拒因分别提示，不再混成一句；⚠️「任务已删除」不得提示成「正在运行」
            _refusal_detail = {
                "task_deleted": "任务已删除，无法新增执行；请刷新任务列表后重试",
                "task_running": "该任务已有一次执行正在进行，请等本次结束（或先停止）再试",
                "count_limit": "运行记录数量已达每用户上限，请到存储配置清理运行记录后再试",
                "size_limit": "运行记录容量已达每用户上限，请到存储配置清理运行记录后再试",
            }.get(_refused, "无法新增执行，请稍后重试")
            raise HTTPException(status_code=429, detail=_refusal_detail)

        cancel_event = threading.Event()
        if task_id:
            get_RUNNING_EVENTS()[task_id] = cancel_event
        if mark_task is not None:
            get_task_store().mark_running(mark_task.id, True)

        try:
            binding = payload.get('_platform_plugin_call') if isinstance(payload, dict) else None
            if binding is not None or (isinstance(payload, dict) and '_platform_plugin_call' in payload):
                if cap_id:
                    raise ValueError('cap_id must be empty when payload contains _platform_plugin_call')
                if not isinstance(payload, dict) or set(payload.keys()) != {'_platform_plugin_call'}:
                    raise ValueError('payload must contain only the _platform_plugin_call key')
                if not isinstance(binding, dict):
                    raise ValueError('_platform_plugin_call binding must be a dict')
                if set(binding.keys()) != {'plugin_id', 'action', 'prompt', 'target_conversation'}:
                    raise ValueError('binding must contain exactly plugin_id/action/prompt/target_conversation')
                if not isinstance(binding.get('plugin_id'), str) or not binding.get('plugin_id'):
                    raise ValueError('binding.plugin_id must be a non-empty str')
                if not isinstance(binding.get('action'), str) or not binding.get('action'):
                    raise ValueError('binding.action must be a non-empty str')
                if not isinstance(binding.get('prompt'), str):
                    raise ValueError('binding.prompt must be a str')
                if binding.get('target_conversation') is not None and not isinstance(binding.get('target_conversation'), str):
                    raise ValueError('binding.target_conversation must be None or str')
                from ..hosting import get_host
                tasks=get_host().services.get('tasks')
                if tasks is None:raise RuntimeError('task_service_unavailable')
                result = tasks.execute(
                    _call__principal_for_task(owner, tenant),
                    binding,
                    cancel_event=cancel_event,
                    delivery_key=rec.id,
                )
                if not isinstance(result, dict) or result.get('ok') is not True:
                    error = result.get('error') if isinstance(result, dict) else None
                    raise RuntimeError(error.get('message') if isinstance(error, dict) else error or '插件任务执行失败')
                delivered = result.get('result') or {}
                if not isinstance(delivered, dict):
                    raise RuntimeError('插件任务结果必须为对象')
                output = {
                    'capability_name': binding['plugin_id'],
                    'version_no': 0,
                    'minor_no': 0,
                    'outputs': [],
                    'values': delivered,
                    'answer': delivered.get('answer', ''),
                }
            elif not cap_id and effective_prompt:
                from dsh_plugin_sdk.identity import require_principal
                from dsh_plugin_sdk import locale_instruction
                from dsh_plugin_runtime.localization_context import _locale_scope
                from ..conversation_locale import freeze_conversation_locale
                actor=require_principal(_call__principal_for_task(owner, tenant))
                if (actor.tenant_id,actor.account_id)!=(tenant,owner):
                    raise PermissionError('task_identity_mismatch')
                locale_snapshot=freeze_conversation_locale(freeze_locale_context,{
                    'tenant_id':actor.tenant_id,'account_id':actor.account_id,
                    'permissions':sorted(actor.permissions)})
                text = "你正在执行已经到期或由本人试运行的任务。直接完成本次要求，不重新安排调度，不声称调用了未提供的工具。\n任务要求：\n" + effective_prompt
                if key_req.strip():
                    text += "\n补充要求：\n" + key_req.strip()
                if payload:
                    text += "\n本次输入：\n" + json.dumps(payload, ensure_ascii=False)
                instruction=locale_instruction(locale_snapshot)
                if instruction:text+='\n'+instruction
                with _locale_scope(locale_snapshot,actor):
                    result = get_runtime().run_llm(text, tenant=tenant, account=owner, cancel_event=cancel_event)
                if cancel_event.is_set():
                    raise _TaskCancelled()
                if not result.ok or not isinstance(result.output, str) or not result.output.strip():
                    raise RuntimeError(result.error or "模型未返回任务成果")
                _call__principal_for_task(owner, tenant)
                output = {"answer": result.output, "values": {}, "outputs": []}
            else:
                if effective_prompt:
                    key_req = effective_prompt + ("\n补充要求：" + key_req if key_req else "")
                run = hosting_call_capability(cap_id, payload, _call__principal_for_task(owner, tenant), tenant, key_req, cancel_event)
                output = run.output
            status = "stopped" if cancel_event.is_set() else "success"
            # 成果完整性：无异常但必需输出缺失（未返回 或 显式 null）→ incomplete；0/false/空串视为已返回
            if status == "success":
                vals = output.get("values") or {}
                required_missing = []
                for o in (output.get("outputs") or []):
                    if o.get("optional"):
                        continue
                    key = o.get("key") or o.get("name")
                    if key not in vals or vals[key] is None:
                        required_missing.append(o)
                if required_missing:
                    status = "incomplete"
        except _TaskCancelled:
            output = {"capability_name": "", "version_no": 0, "minor_no": 0, "outputs": [], "values": {}, "answer": "", "error": "已取消"}
            status = "stopped"
        except HTTPException as e:
            output = {"capability_name": "", "version_no": 0, "minor_no": 0, "outputs": [], "values": {}, "answer": "", "error": str(e.detail)}
            status = "failed"
        except Exception as e:
            output = {"capability_name": "", "version_no": 0, "minor_no": 0, "outputs": [], "values": {}, "answer": "", "error": str(e) or "运行失败"}
            status = "failed"
        finally:
            if task_id:
                get_RUNNING_EVENTS().pop(task_id, None)
            if mark_task is not None:
                get_task_store().mark_running(mark_task.id, False)
                if not is_trial:
                    get_task_store().mark_run(mark_task.id)

        finished = now_iso()
        return get_task_store().finish_run(rec.id, output, status,
                                     output.get("capability_name", ""), task_name,
                                     output.get("version_no", 0), output.get("minor_no", 0), finished)


    def _execute_task_run(task: Task, tenant: str, owner: str, is_trial: bool, draft_input: dict | None = None,
                          draft_capability_id: str | None = None, draft_key_requirement: str | None = None,
                          draft_spec: Task | None = None) -> TaskRunRecord:
        """执行已有任务（正式/试运行）。试运行可用草稿覆盖能力/输入/关键要求。"""
        _ordinary(task)
        _ordinary(draft_input)
        execution_spec = draft_spec or task
        cap_id = draft_capability_id if draft_capability_id is not None else execution_spec.capability_id
        payload = task.input if draft_input is None else draft_input
        # 区分未传（None→回退任务值）与显式空串（清空）
        key_req = draft_key_requirement if draft_key_requirement is not None else (task.key_requirement or "")
        return _call__execute_run(cap_id, payload, key_req, task.id, tenant, owner, is_trial, mark_task=task, task_spec=execution_spec)


    def _validate_task_spec(spec):
        ids = spec.capability_ids or ([spec.capability_id] if spec.capability_id else [])
        if not spec.prompt.strip() and not ids:
            raise HTTPException(status_code=422, detail="请填写任务描述或选择能力")
        # C2：名称兜底——API 直传空名称时按描述前 30 字生成，不产生无名任务。
        # 只生成名称，⛔ 不新增「必须选引用对象」之类拒绝条件，纯描述任务照旧可建。
        if not (getattr(spec, "name", "") or "").strip():
            spec.name = ((spec.prompt or "").strip()[:30] or "定时任务")
        # C3：引用对象不可用——一次列全所有不可用标识、说明可能原因、给可行动提示。
        # ⚠️ 创建期只查存在性、查不出授权，⛔ 文案不得写「没权限」，写了就是假承诺。
        missing = [cap_id for cap_id in ids if get_store().get(cap_id) is None]
        if missing:
            raise HTTPException(status_code=404, detail=(
                "以下引用的用途不可用：" + "、".join(missing) + "。"
                "可能原因：不存在、已删除或从未发布（无正式版本）。"
                "若不需要引用对象，可清空后直接按描述执行。"))


    def define_task(req: TaskSpec, acct: dict = Depends(get_current_account), request: Request = None):
        check_permission(acct, "task:run")
        """MVP #4：能力形成真实任务（能力 + 调度，归属登录账号）。"""
        _ordinary(req.input)
        _validate_task_spec(req)
        task = get_task_store().define(req, acct["tenant_id"], acct["account_id"])
        _audit_record("新建任务", req.name, task.id, acct, request)
        return task


    def list_tasks(acct: dict = Depends(get_current_account)):
        return [task for task in get_task_store().list_all(tenant=acct["tenant_id"], owner_account_id=acct["account_id"])
                if not (is_background_task(task) and task.schedule is None)]


    def list_all_task_runs(acct: dict = Depends(get_current_account)):
        """运行记录清单：全部任务的运行历史（本账号），倒序。"""
        return get_task_store().runs_all(tenant=acct["tenant_id"], owner_account_id=acct["account_id"])


    def get_task(task_id: str, acct: dict = Depends(get_current_account)):
        task = _call__own_task(task_id, acct)
        if task is None:
            raise HTTPException(status_code=404, detail="任务不存在")
        return task


    def update_task(task_id: str, req: TaskSpec, acct: dict = Depends(get_current_account)):
        if _call__own_task(task_id, acct) is None:
            raise HTTPException(status_code=404, detail="任务不存在")
        # C1：删除/修改/开关/停止一律要求 task:manage（⛔ 不改 task:run 语义——插件建任务依赖它）
        check_permission(acct, "task:manage")
        _ordinary(_call__own_task(task_id, acct))
        _ordinary(req.input)
        _validate_task_spec(req)
        task = get_task_store().update(task_id, req)
        if task is None:
            raise HTTPException(status_code=404, detail="任务不存在")
        return task


    def delete_task(task_id: str, acct: dict = Depends(get_current_account), request: Request = None):
        task = _call__own_task(task_id, acct)
        if task is None:
            raise HTTPException(status_code=404, detail="任务不存在")
        # C1：删除/修改/开关/停止一律要求 task:manage（⛔ 不改 task:run 语义——插件建任务依赖它）
        check_permission(acct, "task:manage")
        _ordinary(task)
        if not get_task_store().delete(task_id):
            raise HTTPException(status_code=409, detail="任务正在运行或停止中，无法删除")
        _audit_record("删除任务", task_id, task_id, acct, request)


    def toggle_task(task_id: str, req: TaskToggleRequest, acct: dict = Depends(get_current_account)):
        if _call__own_task(task_id, acct) is None:
            raise HTTPException(status_code=404, detail="任务不存在")
        # C1：删除/修改/开关/停止一律要求 task:manage（⛔ 不改 task:run 语义——插件建任务依赖它）
        check_permission(acct, "task:manage")
        _ordinary(_call__own_task(task_id, acct))
        task = get_task_store().toggle(task_id, req.enabled)
        if task is None:
            raise HTTPException(status_code=404, detail="任务不存在")
        return task


    def stop_task(task_id: str, acct: dict = Depends(get_current_account), request: Request = None):
        """停止任务：暂停后续调度。运行中则请求取消（stopping），确认取消后才落 stopped，不伪造停止成功。"""
        task = _call__own_task(task_id, acct)
        if task is None:
            raise HTTPException(status_code=404, detail="任务不存在")
        # C1：删除/修改/开关/停止一律要求 task:manage（⛔ 不改 task:run 语义——插件建任务依赖它）
        check_permission(acct, "task:manage")
        _ordinary(task)
        ev = get_RUNNING_EVENTS().get(task_id)
        if ev is not None:
            ev.set()  # 请求运行底座取消当前执行
        stopped = get_task_store().stop(task_id)
        _audit_record("停止任务", task_id, task_id, acct, request)
        return stopped


    def force_release_task(task_id: str, acct: dict = Depends(get_current_account), request: Request = None):
        """仅解除已无执行事件及运行记录的停止中任务，并记录审计。

        界面二次确认不代替停止证据；运行中及尚有执行记录的任务仍拒绝解除。
        """
        task = _call__own_task(task_id, acct)
        if task is None:
            raise HTTPException(status_code=404, detail="任务不存在")
        check_permission(acct, "task:manage")
        _ordinary(task)
        if task_id in get_RUNNING_EVENTS():
            raise HTTPException(status_code=409, detail="任务执行尚未结束，请等待停止回执；不能强制解除正在运行的任务")
        released, code = get_task_store().force_release(task_id)
        if code in {"task_running", "execution_active"}:
            raise HTTPException(status_code=409, detail="任务仍有运行记录，尚无停止证据，不能解除或删除")
        if code == "not_stuck":
            raise HTTPException(status_code=409, detail="该任务当前不在停止中，无需解除")
        if code == "not_found" or released is None:
            raise HTTPException(status_code=404, detail="任务不存在")
        _audit_record("解除卡住状态", task_id, task_id, acct, request)
        return released


    def run_task(task_id: str, acct: dict = Depends(get_current_account)):
        """立即运行任务（复用能力运行闭环：解析资源 → 跑 DSH → 落事实）。"""
        task = _call__own_task(task_id, acct)
        if task is None:
            raise HTTPException(status_code=404, detail="任务不存在")
        check_permission(acct, "task:run")
        _ordinary(task)
        return _call__execute_task_run(task, acct["tenant_id"], acct["account_id"], False)


    def trial_task(task_id: str, req: TaskTrialRequest, acct: dict = Depends(get_current_account)):
        """试运行：用当前草稿（能力/输入/关键要求）执行，记录 is_trial，不暗中保存/开启正式计划。"""
        task = _call__own_task(task_id, acct)
        if task is None:
            raise HTTPException(status_code=404, detail="任务不存在")
        check_permission(acct, "task:run")
        _ordinary(task)
        _ordinary(req.input)
        updates = {key: getattr(req, key) for key in ("prompt", "refined_prompt", "project_id", "capability_ids") if getattr(req, key) is not None}
        if req.capability_ids is not None:
            updates["capability_id"] = req.capability_ids[0] if req.capability_ids else ""
        elif req.capability_id:
            updates["capability_id"] = req.capability_id
            updates["capability_ids"] = [req.capability_id]
        draft = task.model_copy(update=updates)
        if updates:
            _validate_task_spec(draft)
        return _call__execute_task_run(task, acct["tenant_id"], acct["account_id"], True,
                                 draft_input=req.input, draft_capability_id=draft.capability_id,
                                 draft_key_requirement=req.key_requirement, draft_spec=draft)


    def trial_draft(req: TaskTrialRequest, acct: dict = Depends(get_current_account)):
        check_permission(acct, "task:run")
        """试运行未保存草稿：执行能力并落 is_trial 历史（进入配额），不保存/开启正式任务。"""
        _ordinary(req.input)
        ids = req.capability_ids if req.capability_ids is not None else ([req.capability_id] if req.capability_id else [])
        spec = TaskSpec(name="草稿试运行", prompt=req.prompt or "", refined_prompt=req.refined_prompt or "",
                        capability_id=ids[0] if ids else "", capability_ids=ids,
                        project_id=req.project_id or "", input=req.input, key_requirement=req.key_requirement or "")
        _validate_task_spec(spec)
        return _call__execute_run(spec.capability_id, req.input, req.key_requirement or "", "",
                            acct["tenant_id"], acct["account_id"], True, task_spec=spec)


    def list_task_runs(task_id: str, acct: dict = Depends(get_current_account)):
        if _call__own_task(task_id, acct) is None:
            raise HTTPException(status_code=404, detail="任务不存在")
        return get_task_store().runs(task_id)


    def refine_task_prompt(req: RefinePromptRequest, acct: dict = Depends(get_current_account)):
        check_permission(acct, "task:run")
        """AI 智能整理：将用户啰嗦的任务描述精炼为结构化结果。"""
        user_prompt = (req.prompt or "").strip()
        if not user_prompt:
            raise HTTPException(status_code=422, detail="描述不能为空")
        system_msg = (
            "你是一个任务配置助手。用户想用自然语言创建一个自动化任务。\n"
            "请将用户的描述整理为以下 JSON 结构（只返回 JSON，不要其他文字）：\n"
            '{"name": "简短任务名称（不超过15字）",\n'
            ' "refined_prompt": "精炼的任务描述（一句话，明确做什么、对什么数据、输出什么）",\n'
            ' "schedule_suggestion": {"type": "daily|weekly|monthly|once", "at": "HH:MM"}}\n'
            "如果用户描述中没有明确的时间频率，默认 daily 09:00。"
        )
        try:
            result = get_runtime().run_llm(
                f"{system_msg}\n\n用户原始描述：{user_prompt}",
                timeout=30,
                tenant=acct.get("tenant_id", ""),
                account=acct.get("account_id", ""),
            )
            text = (getattr(result, "output", getattr(result, "text", "")) or "").strip()
            # 尝试提取 JSON
            if "```" in text:
                text = text.split("```")[1]
                if text.startswith("json"):
                    text = text[4:]
            import re
            try:
                parsed = json.loads(text)
            except json.JSONDecodeError:
                # Retain the existing non-JSON wrapper compatibility fallback.
                json_match = re.search(r'\{[^{}]*\}', text, re.DOTALL)
                parsed = json.loads(json_match.group()) if json_match else json.loads(text)
            return {
                "name": parsed.get("name", user_prompt[:15]),
                "refined_prompt": parsed.get("refined_prompt", user_prompt),
                "schedule_suggestion": parsed.get("schedule_suggestion", {"type": "daily", "at": "09:00"}),
            }
        except Exception as e:
            # AI 失败时返回原始描述作为降级
            return {
                "name": user_prompt[:15],
                "refined_prompt": user_prompt,
                "schedule_suggestion": {"type": "daily", "at": "09:00"},
                "error": str(e),
            }


    def _scheduler_loop() -> None:
        """后台轮询：每 30 秒检查并执行到期的 enabled 任务；每天北京时间 02:00 做一次运行记录定期清理。"""
        # Process launch gate only; do not mutate user task/configuration state.
        if os.environ.get("DSH_PAUSE_BACKGROUND") == "1":
            return
        _last_cleanup_day = ""
        _last_file_cleanup = 0.0
        while True:
            if native_memory_tick is not None:
                try:
                    native_memory_tick()
                except Exception:
                    import logging
                    logging.getLogger(original_name).warning('Native memory tick failed; will retry')
            try:
                _now = now_iso()
                if (os.environ.get("DSH_DISABLE_AUTO_FILE_CLEANUP") != "1"
                        and time.monotonic()-_last_file_cleanup >= 3600):
                    try:
                        file_store=get_file_store()
                        from ..library_migration import library_active
                        if library_active(file_store.db_path):
                            from ..native_library_actions import actions_for
                            from ..hosting import get_host
                            actions_for(get_host()).maintain(limit=100)
                        else:
                            cleanup = file_store.cleanup_files(get_FILES_DIR())
                            from pathlib import Path
                            dataset_cleanup=DatasetService(file_store.db_path,Path(file_store.db_path).parent/'datasets',None).cleanup_expired()
                            if dataset_cleanup['errors']:
                                import logging
                                logging.getLogger(original_name).warning('Resource lifecycle cleanup will retry %s failures',cleanup['errors'])
                        _last_file_cleanup = time.monotonic()
                    except Exception:
                        import logging
                        logging.getLogger(original_name).exception("Temporary file cleanup failed; will retry")
                # Existing scheduler only wakes approvals; due/queue logic is plugin-owned.
                try:
                    from ..hosting import get_host
                    background=get_host().services.get('background_tasks')
                    if background is not None:background.wake_admitted_policies()
                except Exception:
                    import logging
                    logging.getLogger(original_name).exception('Backup policy wake failed; will retry')
                for task in get_task_store().list_all():
                    if not task.owner_account_id:
                        # 缺 owner 的旧任务无法可靠计量，跳过自动执行（可见但需可信迁移，不误归管理员）
                        continue
                    if task.enabled and task.next_run_at and task.next_run_at <= _now:
                        owner = task.owner_account_id
                        try:
                            if is_background_task(task):
                                from ..hosting import get_host
                                provider=get_host().services.get('background_tasks')
                                if provider is None:raise ValueError('background_unavailable')
                                provider.scheduled(task)
                            else:_call__execute_task_run(task, task.tenant, owner, False)
                        except Exception:
                            import logging
                            logging.getLogger(original_name).exception(
                                "Scheduled task execution failed; task=%s tenant=%s",
                                getattr(task, "id", ""), getattr(task, "tenant", ""))
                # 定期删除（开启后北京时间每天 02:00 检查一次）
                # 只使用租户自己的已保存配置，平台默认模板不参与清理。
                _cleanup_cfgs = get_storage_control_store().list_cleanup_configs()
                if _cleanup_cfgs:
                    import datetime as _dt
                    beijing_now = _dt.datetime.now(_dt.timezone(_dt.timedelta(hours=8)))
                    day = beijing_now.strftime("%Y-%m-%d")
                    if beijing_now.hour >= 2 and day != _last_cleanup_day:
                        _last_cleanup_day = day
                        for _c in _cleanup_cfgs:
                            try:
                                get_storage_control_store().cleanup_expired(
                                    _c["cfg"], _now, tenant=_c["tenant"])
                            except Exception:
                                import logging
                                logging.getLogger(original_name).exception(
                                    "Run-record retention cleanup failed; tenant=%s will retry next cycle",
                                    _c["tenant"])
            except Exception:
                import logging
                logging.getLogger(original_name).exception(
                    "Scheduler iteration failed; will retry in 30s")
            time.sleep(30)


    return {
        '_own_task': _own_task,
        '_principal_for_task': _principal_for_task,
        '_execute_run': _execute_run,
        '_execute_task_run': _execute_task_run,
        'define_task': define_task,
        'list_tasks': list_tasks,
        'list_all_task_runs': list_all_task_runs,
        'get_task': get_task,
        'update_task': update_task,
        'delete_task': delete_task,
        'toggle_task': toggle_task,
        'stop_task': stop_task,
        'force_release_task': force_release_task,
        'run_task': run_task,
        'trial_task': trial_task,
        'trial_draft': trial_draft,
        'list_task_runs': list_task_runs,
        'refine_task_prompt': refine_task_prompt,
        '_scheduler_loop': _scheduler_loop,
    }
