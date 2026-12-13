"""Capability instances: equivalent handlers with explicit dynamic dependencies."""
from __future__ import annotations
from ..store import FORMAL
from ..store import PENDING
from .request_models import DialoguePluginConfigRequest
from .request_models import InstanceCreateRequest
from .request_models import InstanceUpdateRequest
from .request_models import IntentRequest
from ..hosting import current_resource_rows, plugin_ready, principal_from, plugin_readiness_scope, plugin_readiness_observation
from dsh_plugin_runtime.configuration import ConfigValidationError, validate_configuration
from fastapi import Depends
from fastapi import HTTPException
from ..business_access import require_asset_grant


def create_handlers(*,
    get_audit_store,
    compute_conflicts,
    compute_metrics,
    config_only_specs,
    get_dialogue_store,
    effective_config,
    expand_attachments,
    get_file_store,
    get_current_account,
    parse_edit_intent,
    require_permission,
    get_resource_store,
    get_runtime,
    spec_diff,
    get_store,
    freeze_locale_context=None,
):
    def capability_stats(cap_id: str, _acct: dict = Depends(require_permission("platform:admin"))):
        """后台能力治理：使用统计（运行次数/最近运行）+ 修改汇总（审计记录）。仅平台管理员（R1 同类后台读取入口）。"""
        return {**get_store().stats(cap_id), "audit": get_audit_store().by_object(cap_id)}


    def create_capability_instance(cap_id: str, req: InstanceCreateRequest, acct: dict = Depends(get_current_account)):
        """基于当前正式版本建立前台实例（local_spec = 正式 spec 副本）。tenant 由可信账号决定（B03）。"""
        require_asset_grant(acct, cap_id)
        inst = get_store().create_instance(cap_id, acct["tenant_id"])
        if inst is None:
            raise HTTPException(status_code=409, detail="能力无正式版本，无法建立实例")
        return inst


    def list_capability_instances(cap_id: str, acct: dict = Depends(get_current_account)):
        require_asset_grant(acct, cap_id)
        return [i for i in get_store().list_instances(cap_id) if i.tenant_id == acct["tenant_id"]]


    def update_capability_instance(instance_id: str, req: InstanceUpdateRequest, acct: dict = Depends(get_current_account)):
        """前台本地修改：更新实例 local_spec（个人尝试，不影响正式）。跨租户实例 404（B04）。"""
        inst = get_store().get_instance(instance_id)
        if inst is None or inst.tenant_id != acct["tenant_id"]:
            raise HTTPException(status_code=404, detail="实例不存在")
        require_asset_grant(acct, inst.capability_id)
        inst = get_store().update_instance_local_spec(instance_id, req.local_spec)
        if inst is None:
            raise HTTPException(status_code=404, detail="实例不存在")
        return inst


    def deduce_capability(cap_id: str, _acct: dict = Depends(require_permission("platform:admin"))):
        """发布前演算：差异 / 指标 / 冲突 / 历史抽样。受保护后台操作（R1：匿名/无权 401/403，不泄露跨租户运行样本）。"""
        cap = get_store().get(cap_id)
        if cap is None:
            raise HTTPException(status_code=404, detail="能力不存在")
        pending = next((v for v in cap.versions if v.status == PENDING), None)
        if pending is None:
            raise HTTPException(status_code=409, detail="无待发布版本")
        formal = next((v for v in cap.versions if v.status == FORMAL and v.version_no == cap.active_version_no and v.minor_no == cap.active_minor_no), None)
        instances = get_store().list_instances(cap_id)
        runs = get_store().runs_all()  # 演算为平台级历史回放，跨租户抽样（发布前，任务4统一鉴权）
        runs = [r for r in runs if r.capability_id == cap_id]
        conflicts = compute_conflicts(cap_id, pending.version_no, pending.spec, instances)
        return {
            "capability_id": cap_id,
            "version_no": pending.version_no,
            "diff": spec_diff(formal.spec if formal else None, pending.spec),
            "metrics": compute_metrics(formal.spec if formal else None, pending.spec, runs),
            "conflicts": [c.model_dump() for c in conflicts],
            "samples": [{"input": r.input, "output": r.output, "created_at": r.created_at} for r in runs[:5]],
        }


    def capability_edit_intent(cap_id: str, req: IntentRequest, account: dict = Depends(require_permission("platform:admin"))):
        """把能力改动诉求解析成完整 spec 补丁（DSH，非正则），注入资源白名单护栏 + 会话历史（agent 模式）。

    支持 @资料库文件（如岗位说明书 docx）：与主对话同一套附件解析（P-017），
    否则「贴一份文档描述完整能力」只有纯文本能走通。"""
        cap = get_store().get(cap_id)
        if cap is None:
            raise HTTPException(status_code=404, detail="能力不存在")
        resources = [r.name for r in current_resource_rows(get_resource_store().list_all())]
        # 当前定义：待发布优先，否则正式（与前台 specOf 一致），给 LLM 判断「改/加」
        cur = next((v.spec for v in cap.versions if v.status == "pending"), None)
        if cur is None:
            cur = next((v.spec for v in cap.versions if v.status == "formal" and v.version_no == cap.active_version_no and v.minor_no == cap.active_minor_no), None)
        current_spec = cur.model_dump() if cur else None
        # 附件按租户隔离（决定账 #17）：漏传租户会让非默认租户的 @文件 解析不到（P-025 发现的缺口）
        from ..conversation_locale import freeze_conversation_locale
        from dsh_plugin_runtime.localization_context import _locale_scope
        snapshot = freeze_conversation_locale(freeze_locale_context, account)
        with _locale_scope(snapshot, principal_from(account)):
            model_msg, _block, attachments = expand_attachments(
                req.message, get_file_store(), tenant=(account or {}).get("tenant_id") or "default", principal=principal_from(account))
            result = parse_edit_intent(get_runtime(), cap.name, model_msg, resources, current_spec, req.history)
        if attachments:
            result["attachments"] = attachments
        return result


    def list_dialogue_plugins(_acct: dict = Depends(get_current_account)):
        """列出对话控制插件（含 config_schema + 当前生效配置），供后台「插件配置」页渲染。决定账 §9。

    决定账 #50：真源 = plugin.json 的 config_only 插件（hosting registry），不再读 DIALOGUE_PLUGINS。
    """
        out = []
        with plugin_readiness_scope():
            for spec in config_only_specs():
                pt = spec["plugin_type"]
                state = get_dialogue_store().state_for_tenant(pt, _acct.get("tenant_id"))
                receipt = plugin_readiness_observation(pt) if spec.get("state") is not None else None
                if spec.get("state") is None or (receipt is not None and (
                        receipt.get("state") is None
                        or receipt.get("observation", {}).get("status") != "fresh"
                        or type(receipt.get("invocation_ready")) is not bool)):
                    ready = None
                else:
                    ready = plugin_ready(pt) is True
                out.append({
                    "plugin_type": pt,
                    "label": spec["label"],
                    "description": spec["description"],
                    "config_schema": spec["config_schema"],
                    "default_config": spec["default_config"],
                    "config": effective_config(pt, state["config"]),
                    "tenant_id": _acct["tenant_id"],
                    "configuration_source": state["source"] if ready else "inactive_defaults",
                    "configuration_revision": state["revision"] if ready else 0,
                    "saved_config": {**spec["default_config"], **state["config"]},
                    "saved_configuration_source": state["source"],
                    "saved_configuration_revision": state["revision"],
                    "state": spec.get("state"),
                    "configuration_ready": ready,
                })
        from ..hosting import get_host
        from ..presentation_metadata import project_presentation
        try: presentation_host = get_host()
        except RuntimeError: presentation_host = None
        return [project_presentation(row, presentation_host, row["plugin_type"]) for row in out]


    def update_dialogue_plugin_config(plugin_type: str, req: DialoguePluginConfigRequest, _acct: dict = Depends(require_permission("platform:admin"))):
        """保存对话插件配置（后台「插件配置」页）。"""
        spec = next((s for s in config_only_specs() if s["plugin_type"] == plugin_type), None)
        if spec is None:
            raise HTTPException(status_code=404, detail="未知对话插件")
        try:
            checked = validate_configuration(spec["config_schema"], req.config)
        except ConfigValidationError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from None
        store = get_dialogue_store()
        retained = store.state_for_tenant(plugin_type, _acct["tenant_id"])["config"]
        for key in tuple(checked):
            field = spec["config_schema"][key]
            if field.get("readOnly") is True:
                previous = retained.get(key, spec["default_config"].get(key))
                if checked[key] != previous:
                    raise HTTPException(status_code=422, detail="readonly_config_field:" + key)
                # Preserve legacy/tenant ownership; a full editor payload must not
                # turn unchanged compatibility values into new unit overrides.
                checked.pop(key)
        if req.config and not checked:
            return {"plugin_type": plugin_type, "config": retained}
        saved = store.set_for_tenant(plugin_type, _acct["tenant_id"], checked)
        return {"plugin_type": plugin_type, "config": saved}


    return {
        'capability_stats': capability_stats,
        'create_capability_instance': create_capability_instance,
        'list_capability_instances': list_capability_instances,
        'update_capability_instance': update_capability_instance,
        'deduce_capability': deduce_capability,
        'capability_edit_intent': capability_edit_intent,
        'list_dialogue_plugins': list_dialogue_plugins,
        'update_dialogue_plugin_config': update_dialogue_plugin_config,
    }
