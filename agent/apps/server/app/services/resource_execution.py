"""Resource execution: equivalent handlers with explicit dynamic dependencies."""
from __future__ import annotations
import re
from dsh_plugin_sdk import normalize_message_metadata, exception_message_metadata
from ..api.request_models import ResourceQueryRequest
from ..models import Resource
from fastapi import Depends, Request
from fastapi import HTTPException
from fastapi.responses import JSONResponse
from ..business_access import require_resource_use
from dsh_plugin_runtime.native_process import NativeSDKError
from dsh_plugin_runtime.host import HostError
from dsh_plugin_runtime.governance_usage import active_usage_kind, caller_origin, http_usage_kind


class _ResourceCallHTTPException(HTTPException):
    """Local handoff to the existing query/invoke response serialization point."""
    def __init__(self,status,detail,presentation):
        super().__init__(status,detail)
        self.presentation=presentation


def create_handlers(*,
    get_RESOURCE_CONSUMERS,
    get_SENSITIVE_CONFIG_KEYS,
    _call__call_resource,
    _is_sensitive_action,
    _call__mask_config,
    _call__resource_spec,
    check_permission,
    get_dialogue_store,
    effective_config,
    get_current_account,
    hosting_call,
    hosting_categories,
    hosting_document,
    hosting_label,
    hosting_method,
    hosting_stats,
    principal_from,
    get_resource_store,
    get_plugin_manifest=None,
    freeze_locale_context=None,
    locale_call_preflight=None,
):
    def _display_metadata(result, plugin_id):
        normalized = normalize_message_metadata(result, plugin_id)
        metadata = {}
        code = normalized.get('code')
        if isinstance(code, str) and re.fullmatch(r'[A-Za-z][A-Za-z0-9_.:-]{0,127}', code):
            metadata['code'] = code
        if 'message_descriptor' in normalized:
            metadata['message_descriptor'] = normalized['message_descriptor']
        return metadata

    def _failed_result(status, detail, result, plugin_id):
        metadata = _display_metadata(result, plugin_id)
        if metadata:
            return JSONResponse({'detail': detail, **metadata}, status_code=status)
        raise HTTPException(status_code=status, detail=detail)

    def _resource_spec(res_id: str):
        """取资源正式版本的 ResourceSpec（无正式版本抛 409）。"""
        active = get_resource_store().active_spec(res_id)
        if active is None:
            raise HTTPException(status_code=409, detail="资源无正式版本，无法使用")
        return active[1]


    def _call_resource(res_id: str, operation: str, payload: dict, principal):
        """资源插件唯一运行入口（决定账 #50）：走 hosting facade，禁止直接 get_plugin。

    返回 (spec, result_dict)；result 由 HostedResourceAdapter 转 dict（ok/items/total/error 或 ok/result/error）。
    """
        spec = _call__resource_spec(res_id)
        bound = _bound_business_context(res_id, principal=principal, operation=operation)
        payload = {**payload, 'resource_id': res_id} if bound is not None else payload
        result = hosting_call(spec.plugin, operation, payload, principal, spec.config)
        if bound is not None and result.get('ok'):
            _validate_bound_result(res_id, result)
        return spec, result


    def _resource_usage_kind(acct, request):
        # Formal configuration, identity and business grants stay authoritative.
        try:
            kind = http_usage_kind(request.headers if request is not None else None,
                                   acct.get("permissions", []))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from None
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from None
        return kind

    def _result_label(spec):
        try:
            return hosting_label(spec.plugin)
        except HostError:
            # A display label never starts a stopped plugin or discards a
            # completed result when the instance stops after execution.
            return spec.name or spec.plugin

    def _classified_resource_call(spec, operation, payload, acct, kind, request):
        origin_token = caller_origin.set('professional_test' if kind == 'test' else 'professional_ui') if request is not None else None
        token = active_usage_kind.set(kind)
        entered=False
        def failure(status,detail,exc,*,display=True):
            metadata=exception_message_metadata(exc,spec.plugin) if entered and display else {}
            return (_ResourceCallHTTPException(status,detail,metadata) if metadata else HTTPException(status,detail))
        try:
            principal=principal_from(acct)
            from ..conversation_locale import freeze_conversation_locale
            from dsh_plugin_runtime.localization_context import _locale_scope
            snapshot=freeze_conversation_locale(freeze_locale_context,acct,
                call_authorized=lambda: callable(locale_call_preflight) and locale_call_preflight(spec.plugin,operation,principal))
            with _locale_scope(snapshot,principal):
                entered=True
                return hosting_call(spec.plugin, operation, payload, principal, spec.config)
        except PermissionError as exc:
            raise failure(403,'当前账号没有使用该插件的权限（plugin_access_denied）',exc) from None
        except ValueError as exc:
            if str(exc) != 'invalid_payload_or_request_identity':
                raise
            raise HTTPException(400, detail='invalid_payload_or_request_identity') from None
        except HostError as exc:
            failures = {
                'plugin_unavailable': (503, '插件已停用或尚未就绪，请在治理中检查后重试'),
                'dependency_unavailable': (503, '插件依赖尚未就绪，请检查接线状态'),
                'plugin_not_ready': (503, '插件尚未就绪，请在治理中检查后重试'),
                'unknown_service': (503, '插件所需接口未接通，请检查接线状态'),
                'service_version_mismatch': (503, '插件所需接口版本不匹配，请检查接线状态'),
                'request_timeout': (504, '插件执行超时，请检查运行记录后重试'),
                'request_cancelled': (409, '本次操作已停止'),
            }
            code = str(exc).split(':', 1)[0]
            if code not in failures:
                code = 'plugin_unavailable'
            status, message = failures[code]
            raise failure(status,f'{message}（{code}）',exc,display=str(exc) not in {'request_cancelled','request_timeout','plugin_retired'}) from None
        except NativeSDKError as exc:
            if entered and exc.code=='native_request_failed' and exception_message_metadata(exc,spec.plugin):
                raise failure(500,'Internal Server Error',exc) from None
            raise
        finally:
            active_usage_kind.reset(token)
            if origin_token is not None:
                caller_origin.reset(origin_token)


    def _system_principal():
        """平台级内部检索的受信 principal（集体记忆/共享资源检索，非用户会话）。"""
        return principal_from({"tenant_id": "platform", "account_id": "system", "permissions": ["platform:admin"]})


    def _mask_config(cfg: dict) -> dict:
        """递归脱敏 config：命中敏感 key 的值替换为 '***'（不返回明文）。"""
        if not isinstance(cfg, dict):
            return cfg
        out = {}
        for k, v in cfg.items():
            if k == '_platform_binding':
                continue
            if isinstance(k, str) and any(s in k.lower() for s in get_SENSITIVE_CONFIG_KEYS()):
                out[k] = "***"
            elif isinstance(v, dict):
                out[k] = _call__mask_config(v)
            elif isinstance(v, list):
                out[k] = [_call__mask_config(x) if isinstance(x, dict) else x for x in v]
            else:
                out[k] = v
        return out


    def _mask_resource(res: Resource) -> Resource:
        """深拷贝资源并脱敏所有 version 的 spec.config 敏感字段。"""
        masked = res.model_copy(deep=True)
        for v in masked.versions:
            if isinstance(v.spec.config, dict):
                v.spec.config = _call__mask_config(v.spec.config)
        return masked


    def resource_consumers():
        """资源插件 → 消费它的能力/工具（调用关系可视化，决定账 #54）。

    返回 {plugin: [{name, front_key, usage}]}；供资源详情页展示「被谁调用」。
    由当前宿主声明投影，与治理图同源；不是实际业务使用次数。
    """
        return {"consumers": get_RESOURCE_CONSUMERS()}


    def _bound_business_context(res_id, acct=None, *, principal=None, operation='query'):
        from ..resource_binding import requires_business_context
        from ..hosting import get_host
        from dsh_plugin_runtime.host import HostError
        resource = get_resource_store().get(res_id)
        if resource is None:
            raise HTTPException(404, detail='资源不存在')
        host = get_host()
        if not requires_business_context(resource, getattr(host, 'manifests', {})):
            return None
        provider = host.services.get('resource_context')
        if provider is None:
            raise HTTPException(503, detail='受控资源授权服务未就绪')
        trusted = principal if principal is not None else principal_from(acct)
        try:
            return provider.resolve(resource.plugin, trusted, resource_id=res_id, operation=operation)
        except PermissionError:
            raise HTTPException(403, detail='没有该资源的业务查询授权') from None
        except HostError as exc:
            if str(exc) == 'unsupported_operation':
                raise HTTPException(409, detail='受控资源本版仅开放查询，其余操作尚未授权') from None
            if str(exc) == 'resource_unavailable':
                raise HTTPException(503, detail='资源尚未就绪或已失效') from None
            raise HTTPException(404, detail='资源不存在或绑定不可用') from None

    def _validate_bound_result(res_id, result):
        meta = result.get('meta') or {}
        if meta.get('resource_id') != res_id or type(meta.get('formal_version_no')) is not int:
            raise HTTPException(409, detail='资源执行上下文不一致，请刷新后重试')
        return meta['formal_version_no']


    def query_resource(res_id: str, req: ResourceQueryRequest, acct: dict = Depends(get_current_account), request: Request = None):
        """运行线：以正式版本调用该资源插件（检索/查询）。"""
        authorized_spec = require_resource_use(acct, res_id, get_resource_store(), manifest_for=get_plugin_manifest)
        active = get_resource_store().active_spec(res_id)
        if active is None:
            raise HTTPException(status_code=409, detail="资源无正式版本，无法查询")
        version_no, spec = active
        if spec.plugin != authorized_spec.plugin:
            raise HTTPException(409, detail='资源插件已变更，请刷新页面后重试')
        if request is not None and request.headers.get("X-DSH-Expected-Plugin") not in (None, spec.plugin):
            raise HTTPException(status_code=409, detail="资源插件已变更，请刷新页面后重试")
        usage_kind = _resource_usage_kind(acct, request)
        bound = _bound_business_context(res_id, acct)
        payload = {**req.input, 'resource_id': res_id} if bound is not None else req.input
        try:
            result = _classified_resource_call(spec, "query", payload, acct, usage_kind, request)
        except _ResourceCallHTTPException as exc:
            return _failed_result(exc.status_code,exc.detail,exc.presentation,spec.plugin)
        if not result.get("ok"):
            if result.get('code') == 'not_found' or result.get('error') == 'not_found':
                raise HTTPException(404, detail='资源不存在')
            error = result.get("error") or "插件查询失败"
            meta = result.get('meta')
            validation = meta.get('validation') if isinstance(meta, dict) else None
            if isinstance(validation, dict):
                return JSONResponse({'detail': error, 'ok': False, 'error': error,
                                     'meta': {'validation': validation},
                                     **_display_metadata(result, spec.plugin)}, status_code=502)
            return _failed_result(502, error, result, spec.plugin)
        if bound is not None:
            version_no = _validate_bound_result(res_id, result)
        output = {
            "plugin": spec.plugin,
            "usage_kind": usage_kind,
            "label": _result_label(spec),
            "items": result.get("items"),
            "total": result.get("total"),
            "meta": result.get("meta"),
            **_display_metadata(result, spec.plugin),
        }
        if "result" in result:
            output["result"] = result["result"]
        return get_resource_store().record_query(res_id, version_no, req.input, output, acct["tenant_id"], account_id=acct["account_id"])


    def invoke_resource(res_id: str, req: ResourceQueryRequest, acct: dict = Depends(get_current_account), request: Request = None):
        """运行线：以正式版本调用动作型资源插件（发送 / 识别 / 转换 / 读写）。

    对话控制插件「安全确认」：敏感动作（发送/写入/支付等）在 enabled 且未 confirm 时，返回 428 需人工确认（§14）。
    """
        authorized_spec = require_resource_use(acct, res_id, get_resource_store(), manifest_for=get_plugin_manifest)
        _bound_business_context(res_id, acct, operation='invoke')
        active = get_resource_store().active_spec(res_id)
        if active is None:
            raise HTTPException(status_code=409, detail="资源无正式版本，无法调用")
        version_no, spec = active
        if spec.plugin != authorized_spec.plugin:
            raise HTTPException(409, detail='资源插件已变更，请刷新页面后重试')
        if request is not None and request.headers.get("X-DSH-Expected-Plugin") not in (None, spec.plugin):
            raise HTTPException(status_code=409, detail="资源插件已变更，请刷新页面后重试")
        usage_kind = _resource_usage_kind(acct, request)
        action = str(req.input.get("action", ""))
        # Tests can produce effects even when action names lack a sensitive keyword.
        # 安全确认：敏感动作或显式动作测试 + 未确认 → 428 需人工确认
        guardrail_cfg = effective_config("guardrail", get_dialogue_store().get_for_tenant("guardrail", acct.get("tenant_id")))
        if guardrail_cfg.get("enabled", True) and (usage_kind == "test" or _is_sensitive_action(action)) and not req.confirm:
            raise HTTPException(status_code=428, detail=f"敏感动作「{action}」需人工确认，确认后重试")
        plugin_label = _result_label(spec)
        try:
            result = _classified_resource_call(spec, "invoke", req.input, acct, usage_kind, request)
        except _ResourceCallHTTPException as exc:
            return _failed_result(exc.status_code,exc.detail,exc.presentation,spec.plugin)
        if not result.get("ok"):
            if result.get("code") == "forbidden":
                raise HTTPException(status_code=403, detail="当前账号没有执行该操作的权限（forbidden）")
            return _failed_result(502, result.get("error") or "插件调用失败", result, spec.plugin)
        output = {
            "plugin": spec.plugin,
            "usage_kind": usage_kind,
            "label": plugin_label,
            "action": action,
            "result": result.get("result"),
            "meta": result.get("meta"),
            **_display_metadata(result, spec.plugin),
        }
        return get_resource_store().record_query(res_id, version_no, req.input, output, acct["tenant_id"], account_id=acct["account_id"])


    def list_resource_queries(res_id: str, acct: dict = Depends(get_current_account)):
        """本人查询事实：同租户的业务授权不等于他人结果读取权。"""
        require_resource_use(acct, res_id, get_resource_store(), manifest_for=get_plugin_manifest)
        _bound_business_context(res_id, acct)
        return get_resource_store().queries(res_id, tenant=acct["tenant_id"], account_id=acct["account_id"])


    def resource_stats(res_id: str, acct: dict = Depends(get_current_account)):
        """资源统计信息（文档数/分类数/字数/分布/时间范围/热度）。"""
        spec = require_resource_use(acct, res_id, get_resource_store(), manifest_for=get_plugin_manifest)
        _bound_business_context(res_id, acct, operation='stats')
        try:
            return hosting_stats(spec.plugin, spec.config, principal=principal_from(acct))
        except PermissionError:
            raise HTTPException(403, detail='当前账号没有查看统计的权限（resource_stats_denied）') from None
        except HostError as exc:
            code = str(exc)
            status = 501 if code == 'resource_stats_unsupported' else 502 if code == 'resource_stats_invalid_result' else 503
            public_code = code if code in {'resource_stats_unsupported', 'resource_stats_invalid_result', 'resource_stats_unavailable', 'plugin_unavailable', 'plugin_not_ready', 'request_timeout', 'request_cancelled'} else 'resource_stats_unavailable'
            raise HTTPException(status, detail=f'资源统计暂不可用（{public_code}）') from None


    def resource_categories(res_id: str, acct: dict = Depends(get_current_account)):
        """资源分类列表（每类数量/分布）。"""
        spec = require_resource_use(acct, res_id, get_resource_store(), manifest_for=get_plugin_manifest)
        _bound_business_context(res_id, acct, operation='categories')
        return hosting_categories(spec.plugin, spec.config)


    def resource_drilldown(res_id: str, req: ResourceQueryRequest, acct: dict = Depends(get_current_account)):
        """逐层拆分浏览：按已选维度返回过滤后的各维度分布（规则库层级筛选用）。"""
        spec = require_resource_use(acct, res_id, get_resource_store(), manifest_for=get_plugin_manifest)
        _bound_business_context(res_id, acct, operation='drilldown')
        try:
            return hosting_method(spec.plugin, "drilldown", spec.config, req.input or {})
        except AttributeError:
            raise HTTPException(status_code=400, detail="该资源不支持逐层拆分")


    def resource_document(res_id: str, doc_id: str, acct: dict = Depends(get_current_account)):
        """资源文档明细（全文 + 元数据 + 相关文档 + 热度）。doc_id 用查询参数传递以支持含斜杠/中文的路径。"""
        spec = require_resource_use(acct, res_id, get_resource_store(), manifest_for=get_plugin_manifest)
        _bound_business_context(res_id, acct, operation='document')
        doc = hosting_document(spec.plugin, doc_id, spec.config)
        if doc is None:
            raise HTTPException(status_code=404, detail="文档不存在")
        return doc


    return {
        '_resource_spec': _resource_spec,
        '_call_resource': _call_resource,
        '_system_principal': _system_principal,
        '_mask_config': _mask_config,
        '_mask_resource': _mask_resource,
        'resource_consumers': resource_consumers,
        'query_resource': query_resource,
        'invoke_resource': invoke_resource,
        'list_resource_queries': list_resource_queries,
        'resource_stats': resource_stats,
        'resource_categories': resource_categories,
        'resource_drilldown': resource_drilldown,
        'resource_document': resource_document,
    }
