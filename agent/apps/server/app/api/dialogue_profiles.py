"""Generic host routes for manifest-declared professional dialogue profiles."""
from __future__ import annotations

import hashlib
import json

from typing import Any
from uuid import uuid4

from fastapi import Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt, StrictStr

from ..dialogue_profiles import (
    DialogueProfileError,
    ProfessionalWorkInitializationError,
    binding_matches_profile,
    declared_profile,
    professional_provider_readiness,
    make_binding,
    validate_binding,
)


class ProfessionalInvokeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: StrictStr
    payload: dict[str, Any] = Field(default_factory=dict)
    model_request_limit: StrictInt | None = Field(default=None, ge=1, le=3)
    adopt_current_tools: StrictBool = False
    expected_binding_sha256: StrictStr | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")
    expected_profile_sha256: StrictStr | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")


def _profile_digest(value: dict) -> str:
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
                                    separators=(",", ":")).encode()).hexdigest()


class ProfessionalWorkRecoveryRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    work_id: StrictStr = Field(min_length=1, max_length=256)
    expected_revision: StrictInt = Field(ge=1)


_FORBIDDEN_PAYLOAD_KEYS = frozenset({
    "account_id", "tenant_id", "conversation_ref", "conversation_id",
    "provider", "plugin_id", "provider_interface", "interface",
    "confirmed", "published", "user_confirmed", "is_confirmed",
})


def _manifest_profile(host, plugin_id: str, account: dict, profile_access) -> dict:
    manifest = getattr(host, "manifests", {}).get(plugin_id)
    if manifest is None:
        raise HTTPException(404, "专业会话能力不可用")
    metadata = getattr(manifest, "metadata", {}) or {}
    try:
        profile = declared_profile(plugin_id, metadata, getattr(host, "manifests", None))
    except DialogueProfileError:
        raise HTTPException(503, "专业会话声明无效") from None
    if profile is None:
        raise HTTPException(404, "专业会话能力不可用")
    if not callable(profile_access):
        raise HTTPException(503, "专业会话授权校验不可用")
    try:
        profile_access(account, plugin_id, metadata)
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(503, "专业会话授权状态未知") from None
    readiness, _loaded_version = professional_provider_readiness(host, plugin_id, profile['provider_interface'])
    if readiness:
        message = ('专业会话插件尚未就绪' if readiness == 'provider_not_ready'
                   else '专业会话公开接口尚未就绪')
        raise HTTPException(503, message)
    required = set(getattr(manifest, "required_permissions", ()) or ())
    factory = getattr(host, "_factory_manifests", {}).get(plugin_id)
    if factory is not None:
        required.update(getattr(factory, "required_permissions", ()) or ())
    if not required.issubset(set(account.get("permissions") or ())):
        raise HTTPException(403, "当前账号无权使用该专业会话")
    return profile


def _profile_by_id(host, profile_id: str, account: dict, profile_access) -> dict:
    matches = []
    for plugin_id in sorted(getattr(host, "manifests", {})):
        try:
            profile = _manifest_profile(host, plugin_id, account, profile_access)
        except HTTPException as exc:
            if exc.status_code in (403, 404, 503):
                continue
            raise
        if profile["id"] == profile_id:
            matches.append(profile)
    if len(matches) != 1:
        raise HTTPException(404, "专业会话能力不可用或声明不唯一")
    return matches[0]


def _clean_action_payload(payload: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(payload, dict) or _FORBIDDEN_PAYLOAD_KEYS.intersection(payload):
        raise HTTPException(400, "请求包含不允许的身份或确认字段")
    # Identity fields are never accepted recursively either; nested business data
    # remains valid but cannot smuggle a second host scope.
    def scan(value):
        if isinstance(value, dict):
            if _FORBIDDEN_PAYLOAD_KEYS.intersection(value):
                return False
            return all(scan(item) for item in value.values())
        if isinstance(value, list):
            return all(scan(item) for item in value)
        return True
    if not scan(payload):
        raise HTTPException(400, "请求包含不允许的身份或确认字段")
    return dict(payload)


def _successful_result(response: Any) -> dict | None:
    if not isinstance(response, dict) or response.get("ok") is not True:
        return None
    result = response.get("result")
    return result if isinstance(result, dict) else None


def create_handlers(*, get_host, get_current_account, get_conv_store, own_conversation,
                    hosting_call, principal_from, profile_access, professional_tools=None, freeze_locale_context=None):
    from ..conversation_locale import freeze_conversation_locale, locale_call_authorized
    from dsh_plugin_runtime.localization_context import _locale_scope
    def resolve_for_create(profile_id: str, account: dict, platform_project_id: str | None,
                           *, create_project=None, cleanup_project=None) -> dict:
        if not isinstance(profile_id, str) or not profile_id.strip():
            raise HTTPException(400, "缺少专业会话类型")
        # Revalidate permissions/readiness before any default-project side effect.
        profile = _profile_by_id(get_host(), profile_id, account, profile_access)
        try:
            project = get_conv_store().ensure_professional_project(
                account.get("tenant_id"), account.get("account_id"), profile["provider"], profile["id"],
                project_id=platform_project_id,
                create_project=(lambda: create_project(profile["default_project_name"])) if callable(create_project) else None,
                cleanup_project=cleanup_project, label=profile["label"], marker=profile["project_marker"],
            )
            return make_binding(profile, project["id"])
        except ValueError as exc:
            if str(exc) == "professional_project_not_found":
                raise HTTPException(404, "项目不存在") from None
            raise HTTPException(400, str(exc)) from None

    def recover_work(profile_id: str, req: ProfessionalWorkRecoveryRequest,
                     account: dict = Depends(get_current_account)):
        """Only native user recovery can migrate a missing conversation link."""
        host = get_host()
        profile = _profile_by_id(host, profile_id, account, profile_access)
        principal = principal_from(account)
        store = get_conv_store()
        config_provider = getattr(host, 'services', {}).get('plugin_config')
        config = config_provider(profile['provider'], principal) if callable(config_provider) else None
        from dsh_plugin_runtime.call_source import _user_conversation_source_scope
        from dsh_plugin_runtime.governance_usage import caller_origin
        locale_snapshot=freeze_conversation_locale(freeze_locale_context,account,
            call_authorized=lambda: locale_call_authorized(host,profile['provider'],'invoke',principal))
        token = caller_origin.set('professional_ui')
        try:
            with _locale_scope(locale_snapshot,principal):
                response = hosting_call(profile['provider'], 'invoke',
                    {'action': profile['context_action'], 'op': 'recovery_info', 'work_id': req.work_id}, principal, config)
        except Exception:
            raise HTTPException(503, '无法核实原工作，未创建会话') from None
        finally:
            caller_origin.reset(token)
        info = _successful_result(response)
        if not info or info.get('work_id') != req.work_id:
            raise HTTPException(404, '原工作不可用或不属于当前账号')
        old_ref, project_id = info.get('conversation_ref'), info.get('platform_project_id')
        if (not isinstance(old_ref, str) or not old_ref or len(old_ref) > 256
                or not isinstance(project_id, str) or not project_id):
            raise HTTPException(409, '原工作关联信息不完整，未迁移')
        if info.get('revision') != req.expected_revision:
            raise HTTPException(409, '工作状态已变化，请刷新后重试')
        binding = resolve_for_create(profile_id, account, project_id)
        existing = store.get(old_ref)
        if existing is not None:
            owned = own_conversation(old_ref, account)
            try:
                previous = validate_binding(owned.get('professional_profile')) if owned else None
            except DialogueProfileError:
                previous = None
            if (not previous or not binding_matches_profile(previous, profile)
                    or previous.get('platform_project_id') != project_id
                    or previous.get('work_id') not in (None, req.work_id)):
                raise HTTPException(409, '原关联仍存在但绑定不匹配，未创建替代会话')
            if previous.get('work_id') is None:
                if store.set_professional_profile_context(old_ref, previous, work_id=req.work_id) is None:
                    raise HTTPException(409, '工作关联已变化，请刷新重试')
            if owned.get('archived'):
                store.archive(old_ref, False)
            return {'conversation_id': old_ref, 'work_id': req.work_id, 'recovered': False}
        binding = validate_binding({**binding, 'work_id': req.work_id})
        created = store.create((profile['title_prefix'] or profile['label']) + '（恢复）', account['tenant_id'],
            project=project_id, owner_account_id=account['account_id'], professional_profile=binding)
        cid = created['id']
        token = caller_origin.set('professional_ui')
        try:
            with _locale_scope(locale_snapshot,principal), _user_conversation_source_scope(principal, cid, label='professional_work_recovery'):
                response = hosting_call(profile['provider'], 'invoke', {
                    'action': profile['context_action'], 'op': 'recover', 'work_id': req.work_id,
                    'platform_project_id': project_id, 'previous_ref': old_ref,
                    'expected_revision': req.expected_revision}, principal, config)
        except Exception:
            # The provider may already have committed. Keep the new draft so a
            # retry can repair its binding through the trusted recovery_info.
            raise HTTPException(503, '恢复回执未确认，已保留新会话；请刷新后重试，勿重新导入') from None
        finally:
            caller_origin.reset(token)
        result = _successful_result(response)
        if result is None:
            if isinstance(response, dict) and response.get('ok') is False:
                # Do not delete a draft another terminal has already used.
                from contextlib import nullcontext
                from ..conversation_runs import ConversationBusy, RunJournal
                guard = RunJournal(store.db_path).mutation_guard(cid) if hasattr(store, 'db_path') else nullcontext()
                try:
                    with guard:
                        current = store.get(cid)
                        count = getattr(store, 'message_count', None)
                        if (current and callable(count) and count(cid) == 0
                                and current.get('status') != 'thinking'):
                            store.delete(cid)
                except ConversationBusy:
                    pass
            raise HTTPException(409, '原工作尚不能恢复；未重新导入或计算')
        if result.get('work_id') != req.work_id or result.get('conversation_ref') != cid:
            raise HTTPException(503, '恢复回执与原工作不一致，已保留会话待核验')
        updated = store.set_professional_profile_context(cid, binding, work_id=req.work_id)
        if updated is None:
            raise HTTPException(409, '恢复关联待确认，已保留新会话；请刷新后重试')
        return {'conversation_id': cid, 'work_id': req.work_id, 'recovered': True}

    def list_profiles(account: dict = Depends(get_current_account)):
        host = get_host()
        profiles = []
        # 性能（Ben 2026-11-09）：全量插件里只有极少数声明 hosting.dialogue_profile
        # （本仓实测 51 个中仅 2 个）。原先对每个 manifest 都做声明解析、鉴权与
        # provider 探活，一次请求 0.7s 上下，并连带拖慢 /projects。
        # 先用 manifest 元数据做零成本预筛，只对声明者走完整校验，语义不变。
        for plugin_id in sorted(getattr(host, "manifests", {})):
            manifest = getattr(host, "manifests", {}).get(plugin_id)
            metadata = getattr(manifest, "metadata", None)
            if not isinstance(metadata, dict):
                continue
            hosting = metadata.get("hosting")
            if not isinstance(hosting, dict) or not isinstance(hosting.get("dialogue_profile"), dict):
                continue
            try:
                profile = _manifest_profile(host, plugin_id, account, profile_access)
            except HTTPException:
                continue
            profiles.append({key: profile[key] for key in (
                "id", "label", "title_prefix", "provider", "provider_interface",
                "default_project_name", "project_marker",
            )})
        return {"profiles": profiles}

    resolve_for_create.available_profiles = list_profiles

    def professional_invoke(cid: str, req: ProfessionalInvokeRequest,
                            account: dict = Depends(get_current_account), request: Request = None):
        conversation = own_conversation(cid, account)
        if conversation is None:
            raise HTTPException(404, "会话不存在")
        try:
            binding = validate_binding(conversation.get("professional_profile"))
        except DialogueProfileError:
            raise HTTPException(404, "专业会话绑定不存在或已失效") from None
        profile = _manifest_profile(get_host(), binding["provider"], account, profile_access)
        if not binding_matches_profile(binding, profile):
            raise HTTPException(409, "专业会话声明已变化，请重新进入")
        conversation_project = conversation.get("project")
        if binding.get("platform_project_id") != conversation_project:
            # Sidebar grouping is cleared by a trusted permanent project purge.
            # Only that server-written per-conversation marker authorizes the
            # immutable professional binding to outlive the grouping column.
            store = get_conv_store()
            was_purged = getattr(store, "is_unfiled_due_to_project_purge", None)
            account_id, tenant_id = account.get("account_id"), account.get("tenant_id")
            if (conversation_project is not None or not callable(was_purged)
                    or not isinstance(account_id, str) or not account_id
                    or not isinstance(tenant_id, str) or not tenant_id
                    or not was_purged(cid, project_id=binding["platform_project_id"],
                                      tenant=tenant_id, owner_account_id=account_id)):
                raise HTTPException(409, "专业会话项目绑定不一致")
        manifest = get_host().manifests[binding["provider"]]
        actions = getattr(manifest, "metadata", {}).get("actions", [])
        if (not isinstance(req.action, str) or not req.action
                or req.action not in actions):
            raise HTTPException(404, "专业操作未公开")
        payload = _clean_action_payload(req.payload)
        if "action" in payload:
            raise HTTPException(400, "操作名只能出现在请求外层")

        trusted_project = binding["platform_project_id"]
        if req.action == binding["context_action"]:
            op = payload.get("op")
            if op in {"ensure", "list"}:
                requested_project = payload.get("platform_project_id")
                if requested_project not in (None, trusted_project):
                    raise HTTPException(403, "不能切换专业会话项目")
                payload.pop("project_id", None)
                payload["platform_project_id"] = trusted_project
                if op == "ensure":
                    requested_work = payload.get("work_id")
                    if requested_work not in (None, binding.get("work_id")):
                        raise HTTPException(403, "不能切换专业会话工作")
                    if binding.get("work_id") is not None:
                        payload["work_id"] = binding["work_id"]
            if op in {"update", "get"}:
                requested_work = payload.get("work_id")
                if not isinstance(requested_work, str) or not requested_work:
                    raise HTTPException(400, "工作标识无效")
                if binding.get("work_id") is None:
                    raise HTTPException(403, "请先通过工作列表建立工作绑定")
                if binding.get("work_id") != requested_work:
                    raise HTTPException(403, "不能切换专业会话工作")
        work_id = payload.get("work_id")
        if work_id is not None and req.action != binding["context_action"]:
            if binding.get("work_id") is None or work_id != binding["work_id"]:
                raise HTTPException(403, "工作上下文未绑定或已变化")

        def validate_tool_adoption(current_profile):
            # The payload never selects grants; only the current server profile
            # and the explicit user's two unchanged readback hashes can do so.
            if req.action != binding["context_action"] or payload.get("op") != "get":
                raise HTTPException(400, "请从当前工作的读取操作更新对话能力")
            if (req.expected_binding_sha256 != _profile_digest(binding)
                    or req.expected_profile_sha256 != _profile_digest(current_profile)):
                raise HTTPException(409, "对话或能力清单已变化，请重新读取后确认")
            if binding.get("allowed_tool_sources", []) != current_profile.get("allowed_tool_sources", []):
                raise HTTPException(409, "外部能力授权已变化，不能随本次更新采用")
            try:
                available = professional_tools(account, None) if professional_tools is not None else None
                if (not isinstance(available, (list, tuple)) or len(available) > 512
                        or any(not isinstance(name, str) or not name or len(name) > 128 for name in available)
                        or not set(current_profile["allowed_tools"]).issubset(available)):
                    raise ValueError("professional_tool_inventory_unavailable")
            except Exception:
                raise HTTPException(503, "当前专业能力尚不可用，未更新对话权限") from None

        if req.adopt_current_tools:
            validate_tool_adoption(profile)

        principal = principal_from(account)
        host = get_host()
        provider = getattr(host, "services", {}).get("plugin_config")
        config = provider(binding["provider"], principal) if callable(provider) else None
        from dsh_plugin_runtime.call_source import _user_conversation_source_scope
        from dsh_plugin_runtime.governance_usage import caller_origin
        from ..model_request_control import ModelRequestLimit, model_request_scope
        limit = (ModelRequestLimit(req.model_request_limit, account["tenant_id"],
                                   account["account_id"], str(uuid4()))
                 if req.model_request_limit is not None else None)
        locale_snapshot=freeze_conversation_locale(freeze_locale_context,account,
            call_authorized=lambda: locale_call_authorized(host,profile['provider'],'invoke',principal))
        def invoke_operation(*, cancel_event=None):
            nonlocal binding
            token = caller_origin.set("professional_ui")
            try:
                with _locale_scope(locale_snapshot,principal), model_request_scope(limit), _user_conversation_source_scope(principal, cid):
                    response = hosting_call(binding["provider"], "invoke",
                                            {"action": req.action, **payload}, principal, config, **({"cancel_event": cancel_event} if cancel_event is not None else {}))
            except PermissionError:
                raise HTTPException(403, "当前账号无权执行该专业操作") from None
            except Exception as exc:
                if limit is not None:
                    receipt = limit.snapshot()
                    code = ("model_request_limit_exhausted" if receipt["denied"]
                            else "professional_operation_unavailable")
                    raise HTTPException(503, {"code": code, "model_request_limit": receipt}) from None
                code = str(exc).split(":", 1)[0]
                raise HTTPException(503, code or "专业操作暂不可用") from None
            finally:
                caller_origin.reset(token)
    
            if limit is not None:
                receipt = limit.snapshot()
                response = {**response, "model_request_limit": receipt}
                if receipt["denied"]:
                    response.update(ok=False, error="model_request_limit_exhausted")
            result = _successful_result(response)
            if result is not None and req.action == binding["context_action"]:
                op = payload.get("op")
                selected_work = None
                if (op == "ensure" and result.get("platform_project_id") == trusted_project
                        and isinstance(result.get("work_id"), str)):
                    requested_work = payload.get("work_id")
                    if requested_work is not None and result.get("work_id") != requested_work:
                        raise HTTPException(409, "工作绑定回执与所选工作不一致")
                    selected_work = result.get("work_id")
                elif op == "get":
                    # Providers may return WorkMetadata as the result itself or as
                    # a nested `work` value. Both shapes still require the same
                    # trusted platform-project match before the host binds a work.
                    work = result.get("work") if isinstance(result.get("work"), dict) else result
                    if (isinstance(work, dict) and work.get("platform_project_id") == trusted_project
                            and isinstance(work.get("work_id"), str)):
                        if work.get("work_id") != payload.get("work_id"):
                            raise HTTPException(409, "工作详情回执与当前绑定不一致")
                        selected_work = work.get("work_id")
                    elif isinstance(work, dict):
                        raise HTTPException(404, "该工作不属于当前项目")
                if isinstance(selected_work, str) and selected_work and not req.adopt_current_tools:
                    next_binding = get_conv_store().set_professional_profile_context(
                        cid, binding, work_id=selected_work)
                    if next_binding is None:
                        raise HTTPException(409, "专业工作上下文已变化，请刷新后重试")
                    binding = next_binding["professional_profile"]
                configuration = result.get("configuration")
                if (not req.adopt_current_tools and req.action == binding["context_action"]
                        and isinstance(configuration, dict)):
                    try:
                        validate_binding({**binding, "config_revision": configuration})
                    except DialogueProfileError:
                        raise HTTPException(503, "专业配置版本回执无效") from None
                    next_binding = get_conv_store().set_professional_profile_context(
                        cid, binding, config_revision=configuration)
                    if next_binding is None:
                        raise HTTPException(409, "专业配置版本绑定已变化，请刷新后重试")
                    binding = next_binding["professional_profile"]
            if req.adopt_current_tools and result is not None:
                # The provider call can outlive a catalog/permission change. Recheck
                # immediately before the single binding CAS, without context writes.
                current_profile = _manifest_profile(get_host(), binding["provider"], account, profile_access)
                validate_tool_adoption(current_profile)
                next_conversation = get_conv_store().set_professional_profile_context(
                    cid, binding, allowed_tools=list(profile["allowed_tools"]),
                    tenant=account["tenant_id"], owner_account_id=account["account_id"])
                if next_conversation is None:
                    raise HTTPException(409, "对话绑定已变化，未更新能力，请重新读取")
                binding = next_conversation["professional_profile"]
            if (result is not None and professional_tools is not None
                    and req.action == binding["context_action"]
                    and payload.get("op") in {"get", "list", "ensure"}):
                try:
                    names = professional_tools(account, cid)
                    if (not isinstance(names, (list, tuple)) or len(names) > 512
                            or any(not isinstance(name, str) or not name or len(name) > 128 for name in names)):
                        raise ValueError("invalid_tool_inventory")
                    names = sorted(set(names))
                    missing = sorted(set(profile["allowed_tools"]) - set(names))
                    receipt = {"scope": "current_native_tool_catalog", "ready": not missing,
                               "code": "professional_tool_missing" if missing else None,
                               "tool_names": names, "missing_tools": missing}
                except Exception:
                    receipt = {"ready": False, "code": "professional_tool_inventory_unavailable"}
                if "scope" in receipt:
                    receipt.update(binding_sha256=_profile_digest(binding), profile_sha256=_profile_digest(profile),
                                   tools_adopted=bool(req.adopt_current_tools))
                response = {**response, "professional_readiness": receipt}
            return response
        if request is not None and 'application/x-ndjson' in request.headers.get('accept','').split(','):
            from dsh_plugin_runtime.call_stream import call_event_stream
            from dsh_plugin_runtime.host import bind_call_observation
            from starlette.concurrency import run_in_threadpool
            import inspect
            if 'authorization' not in inspect.signature(get_current_account).parameters:
                raise HTTPException(409,'stream_authorization_unavailable')
            check_observation=bind_call_observation(host,binding['provider'],principal)
            def invoke_stream(*,cancel_event):
                try:return invoke_operation(cancel_event=cancel_event)
                except HTTPException:
                    receipt=limit.snapshot() if limit is not None else None
                    return {'ok':False,'error':'model_request_limit_exhausted' if receipt and receipt['denied'] else 'professional_operation_unavailable',**({'model_request_limit':receipt} if receipt is not None else {})}
            stream=call_event_stream(invoke_stream,principal,version=3)
            async def events():
                try:
                    async for event in stream:
                        # Recheck this exact conversation/profile before each delivery.
                        try:
                            if inspect.iscoroutinefunction(get_current_account):fresh_account=await get_current_account(authorization=request.headers.get('authorization'))
                            else:fresh_account=await run_in_threadpool(get_current_account,authorization=request.headers.get('authorization'))
                            await run_in_threadpool(check_observation,principal_from(fresh_account))
                            current=await run_in_threadpool(own_conversation,cid,fresh_account)
                            current_profile=await run_in_threadpool(_manifest_profile,get_host(),binding['provider'],fresh_account,profile_access)
                            fresh_config=await run_in_threadpool(provider,binding['provider'],principal) if callable(provider) else None
                            if (fresh_config!=config or current is None or current.get('professional_profile')!=binding
                                    or not binding_matches_profile(binding,current_profile)):
                                raise PermissionError('professional_binding_changed')
                        except Exception:
                            yield json.dumps({'type':'error','detail':'professional_binding_changed'})+'\n'
                            return
                        if event['type']=='error':event={'type':'error','detail':'professional_operation_unavailable'}
                        yield json.dumps(event,ensure_ascii=False,separators=(',',':'))+'\n'
                finally:await stream.aclose()
            return StreamingResponse(events(),media_type='application/x-ndjson',headers={'Cache-Control':'no-store','X-Accel-Buffering':'no'})
        return invoke_operation()

    def initialize_work(cid: str, account: dict, cancel_event=None):
        """Only an explicitly opted-in provider may initialize its work for a real chat turn."""
        conversation = own_conversation(cid, account)
        if conversation is None:
            raise HTTPException(404, "会话不存在")
        raw = conversation.get("professional_profile")
        if raw is None:
            return None
        try:
            binding = validate_binding(raw)
        except DialogueProfileError:
            raise HTTPException(409, "专业会话绑定无效，请重新进入原会话") from None
        if binding.get("work_id"):
            return binding
        host = get_host()
        manifest = getattr(host, "manifests", {}).get(binding["provider"])
        metadata = getattr(manifest, "metadata", {}) or {}
        hosting = metadata.get("hosting") if isinstance(metadata, dict) else None
        declaration = hosting.get("dialogue_profile") if isinstance(hosting, dict) else None
        if not isinstance(declaration, dict) or declaration.get("work_initialization") != {"op": "ensure"}:
            return binding
        profile = _manifest_profile(host, binding["provider"], account, profile_access)
        if not binding_matches_profile(binding, profile):
            raise HTTPException(409, "专业会话声明已变化，请重新进入")
        if profile.get("work_initialization") != {"op": "ensure"}:
            return binding
        if cancel_event is not None and cancel_event.is_set():
            raise RuntimeError("专业工作初始化已取消；原会话保留，可重新发送。")
        try:
            try:
                response = professional_invoke(cid, ProfessionalInvokeRequest(
                    action=profile["context_action"], payload={"op": "ensure"}), account)
            except HTTPException as error:
                # A concurrent original ensure may have committed the same trusted binding.
                # Authorization or provider failures are never converted into success.
                if error.status_code != 409:
                    raise
                response = None
            current = own_conversation(cid, account)
            try:
                observed = validate_binding((current or {}).get("professional_profile"))
            except DialogueProfileError:
                raise HTTPException(503, "专业工作初始化尚未读回，请在原会话重试") from None
            if (not observed.get("work_id") or not binding_matches_profile(observed, profile)
                    or observed["platform_project_id"] != binding["platform_project_id"]):
                raise HTTPException(503, "专业工作初始化尚未读回，请在原会话重试")
            if response is not None:
                result = _successful_result(response)
                if not result or result.get("work_id") != observed["work_id"]:
                    raise HTTPException(503, "专业工作初始化未取得有效回执，请在原会话重试")
            return observed
        except Exception as error:
            # This setup error travels through the ordinary visible chat turn_error path.
            # Do not include provider payloads, credentials or opaque internal identifiers.
            raise ProfessionalWorkInitializationError() from error

    return {
        "resolve_for_create": resolve_for_create,
        "list_profiles": list_profiles,
        "professional_invoke": professional_invoke,
        "initialize_work": initialize_work,
        "recover_work": recover_work,
    }
