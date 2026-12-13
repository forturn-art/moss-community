"""Existing asset administration handlers; no state initialization at import."""
from fastapi import Depends, HTTPException, Request, Response
from ..auth import get_current_account
from .asset_read_projection import resource_for_reader
from copy import deepcopy
from pydantic import BaseModel
from ..services.audit_support import execute_asset_transition
from ..resource_binding import retain_platform_binding
from ..hosting import catalog_excluded_plugin_ids, current_resource_rows, get_host
from ..configuration_policy import ConfigurationPolicyError, ConfigurationPolicyUnavailable


def _retain_readonly_config(config, plugin, previous=None):
    """Preserve manifest-declared compatibility values at the saving boundary."""
    try:
        schema = get_host().inventory().get(plugin, {}).get('config_schema', {})
    except RuntimeError:
        raise HTTPException(503, detail='plugin_inventory_unavailable') from None
    result = dict(config)
    latest = max(previous.versions, key=lambda v: v.version_no) if previous and previous.versions else None
    retained = latest.spec.config if latest and latest.spec.plugin == plugin else {}
    for key, field in schema.items():
        if not isinstance(field, dict) or field.get('readOnly') is not True:
            continue
        expected = retained.get(key, field.get('default'))
        if key in result and result[key] != expected:
            raise HTTPException(422, detail='readonly_config_field:' + key)
        if key in retained:
            result[key] = retained[key]
        else:
            result.pop(key, None)
    return result


def _retain_masked_config(config, plugin, previous, mask_resource):
    """Reuse the actual response mask; never persist its placeholder as a secret."""
    latest = max(previous.versions, key=lambda v: v.version_no) if previous.versions else None
    if latest is None or latest.spec.plugin != plugin:
        return dict(config)
    masked = mask_resource(previous)
    visible = next(v.spec.config for v in masked.versions if v.version_no == latest.version_no)

    def has_placeholder(value):
        if isinstance(value, dict):
            return any(has_placeholder(v) for v in value.values())
        if isinstance(value, list):
            return any(has_placeholder(v) for v in value)
        return value == '***'

    def restore(posted, old, shown):
        if posted == '***' and shown == '***':
            return deepcopy(old)
        if isinstance(posted, dict) and isinstance(old, dict) and isinstance(shown, dict):
            return {k:restore(v, old[k], shown[k]) if k in old and k in shown else v for k,v in posted.items()}
        if isinstance(posted, list) and isinstance(old, list) and isinstance(shown, list):
            if posted == shown:
                return deepcopy(old)
            # Changed provider arrays cannot safely associate masked secrets by position.
            if shown != old and has_placeholder(posted):
                raise HTTPException(422, detail='调整含密钥的配置列表时，请重新填写密钥，不能沿用脱敏占位符')
        return posted
    return restore(config, latest.spec.config, visible)

class ResourceCategoryRequest(BaseModel):
    category: str


class ResourceTagsRequest(BaseModel):
    tags: list[str]


class ResourceIconRequest(BaseModel):
    icon: str


class ResourceRenameRequest(BaseModel):
    name: str


class ResourceArchiveRequest(BaseModel):
    archived: bool = True


class ResourceMountRequest(BaseModel):
    mount: str = "chat"


class ResourceExpiryRequest(BaseModel):
    expires_at: str | None = None  # YYYY-MM-DD；None/空 = 永久有效


class ResourceStatusRequest(BaseModel):
    status: str = "active"  # active 上架 / offline 下架


class ResourceReorderRequest(BaseModel):
    ids: list[str]


def create_handlers(*, get_store, get_formal, get_resource_store, get_system_plugins, require_permission, _audit_record, ResourceDefineRequest, is_retired_plugin, _mask_resource, require_plugin_test_gate, resolve_account_context):
    if not callable(resolve_account_context):
        raise ValueError('audit_identity_resolver_required')

    def require_current_plugin(plugin):
        if plugin in catalog_excluded_plugin_ids():
            raise HTTPException(404, detail='资源不存在')

    def require_current_resource(res_id, *, excluded=None):
        resource = get_resource_store().get(res_id)
        if resource is None or resource.plugin in (catalog_excluded_plugin_ids() if excluded is None else excluded):
            raise HTTPException(404, detail='资源不存在')
        return resource

    def define_resource(req: ResourceDefineRequest, _acct: dict = Depends(require_permission("platform:admin")), request: Request = None):
        """新增资源（插件独立存放），默认落「待发布」。通用入口只能进草稿态（D03）。"""
        if req.status == get_formal():
            raise HTTPException(status_code=400, detail="通用新增入口不能直接落正式版本")
        spec = req.spec.model_copy(deep=True)
        require_current_plugin(spec.plugin)
        spec.config = _retain_readonly_config(spec.config, spec.plugin)
        try:
            spec.config = retain_platform_binding(spec.config)
        except ValueError:
            raise HTTPException(422, detail='invalid_platform_binding') from None
        try:
            res = get_resource_store().define(spec, status=req.status)
        except ConfigurationPolicyError:
            raise HTTPException(422, detail='configuration_policy_invalid') from None
        except ConfigurationPolicyUnavailable:
            raise HTTPException(503, detail='configuration_policy_unavailable') from None
        _audit_record("接入资源", req.spec.name, res.id, _acct, request)
        return _mask_resource(res)


    def list_resources(scope: str = "all", include_archived: bool = False, acct: dict = Depends(get_current_account)):
        '资源列表。scope=public 只返回业务资源（隐藏系统级插件如「文件读写」）；默认 all 含系统级（后台系统管理用）。\n\n    决定账 #55 复验阻断1：spec.config 敏感字段（secret/key/token/password/appkey）脱敏，不向接口泄漏 AK/SK。\n    '
        rs = [r for r in current_resource_rows(get_resource_store().list_all(include_archived=include_archived))
              if not is_retired_plugin(r.plugin)]
        if scope == "public":
            rs = [r for r in rs if r.plugin not in get_system_plugins()]
        return [_mask_resource(visible) for r in rs
                if (visible := resource_for_reader(r, acct, get_resource_store())) is not None]


    def get_resource(res_id: str, acct: dict = Depends(get_current_account)):
        res = resource_for_reader(require_current_resource(res_id), acct, get_resource_store())
        if res is None:
            raise HTTPException(status_code=404, detail="资源不存在")
        return _mask_resource(res)


    def update_resource(res_id: str, req: ResourceDefineRequest, _acct: dict = Depends(require_permission("platform:admin"))):
        """改动 → 待发布版本（不污染正式版本）。通用编辑入口不能直接落正式版本（D03）。"""
        if req.status == get_formal():
            raise HTTPException(status_code=400, detail="通用编辑入口不能直接落正式版本")
        previous = require_current_resource(res_id)
        spec = req.spec.model_copy(deep=True)
        if spec.plugin != previous.plugin:
            require_current_plugin(spec.plugin)
        spec.config = _retain_masked_config(spec.config, spec.plugin, previous, _mask_resource)
        spec.config = _retain_readonly_config(spec.config, spec.plugin, previous)
        try:
            spec.config = retain_platform_binding(spec.config, previous)
        except ValueError:
            raise HTTPException(422, detail='invalid_platform_binding') from None
        try:
            res = get_resource_store().update(res_id, spec, status=req.status)
        except ConfigurationPolicyError:
            raise HTTPException(422, detail='configuration_policy_invalid') from None
        except ConfigurationPolicyUnavailable:
            raise HTTPException(503, detail='configuration_policy_unavailable') from None
        if res is None:
            raise HTTPException(status_code=404, detail="资源不存在")
        return _mask_resource(res)


    def publish_resource(res_id: str, _acct: dict = Depends(require_permission("platform:admin")), request: Request = None, response: Response = None):
        candidate = require_current_resource(res_id)
        require_plugin_test_gate(candidate.plugin, _acct)
        result = execute_asset_transition(get_resource_store(), res_id, 'publish', kind='resource',
            actor=_acct, resolve_account=resolve_account_context, expected=candidate,
            response=response)
        return _mask_resource(result)


    def set_resource_category(res_id: str, req: ResourceCategoryRequest, _acct: dict = Depends(require_permission("platform:admin"))):
        """资源分类（专业资源 / 通用资源）。"""
        require_current_resource(res_id)
        res = get_resource_store().set_category(res_id, req.category)
        if res is None:
            raise HTTPException(status_code=404, detail="资源不存在")
        return _mask_resource(res)


    def set_resource_tags(res_id: str, req: ResourceTagsRequest, _acct: dict = Depends(require_permission("platform:admin"))):
        """资源标签（≤3，决定账 #41）。"""
        require_current_resource(res_id)
        res = get_resource_store().set_tags(res_id, req.tags)
        if res is None:
            raise HTTPException(status_code=404, detail="资源不存在")
        return _mask_resource(res)


    def set_resource_icon(res_id: str, req: ResourceIconRequest, _acct: dict = Depends(require_permission("platform:admin"))):
        """资源图标（换图标，决定账 #41）。"""
        require_current_resource(res_id)
        res = get_resource_store().set_icon(res_id, req.icon)
        if res is None:
            raise HTTPException(status_code=404, detail="资源不存在")
        return _mask_resource(res)


    def rename_resource(res_id: str, req: ResourceRenameRequest, _acct: dict = Depends(require_permission("platform:admin"))):
        """资源改名（⋯ 菜单）。改名后同步更新所有能力里引用旧名的 ref（决定账 #26），避免「名称不匹配」。"""
        old = require_current_resource(res_id)
        res = get_resource_store().rename_resource(res_id, req.name)
        if res is None:
            raise HTTPException(status_code=404, detail="资源不存在或名称为空")
        if (old.name or "") != req.name:
            get_store().rename_resource_refs(old.name, req.name)
        return _mask_resource(res)


    def archive_resource(res_id: str, req: ResourceArchiveRequest, _acct: dict = Depends(require_permission("platform:admin"))):
        """归档 / 恢复资源（⋯ 菜单）。"""
        require_current_resource(res_id)
        res = get_resource_store().archive_resource(res_id, req.archived)
        if res is None:
            raise HTTPException(status_code=404, detail="资源不存在")
        return _mask_resource(res)


    def set_resource_mount(res_id: str, req: ResourceMountRequest, _acct: dict = Depends(require_permission("platform:admin"))):
        """资源挂载方式（none 不挂 / task 挂任务 / chat 挂对话 / both 都挂）。"""
        require_current_resource(res_id)
        res = get_resource_store().set_mount(res_id, req.mount)
        if res is None:
            raise HTTPException(status_code=404, detail="资源不存在")
        return _mask_resource(res)


    def set_resource_expiry(res_id: str, req: ResourceExpiryRequest, _acct: dict = Depends(require_permission("platform:admin"))):
        """设置/清除资源有效期（到期自动从对话/任务面卸载；数据保留，可续期恢复）。"""
        require_current_resource(res_id)
        res = get_resource_store().set_expiry(res_id, req.expires_at)
        if res is None:
            raise HTTPException(status_code=404, detail="资源不存在")
        return _mask_resource(res)


    def set_resource_status(res_id: str, req: ResourceStatusRequest, _acct: dict = Depends(require_permission("platform:admin"))):
        """上架/下架单一开关（决定账 #22：合并归档/挂载/有效期为一个状态）。"""
        require_current_resource(res_id)
        res = get_resource_store().set_status(res_id, req.status)
        if res is None:
            raise HTTPException(status_code=404, detail="资源不存在")
        return _mask_resource(res)


    def reorder_resources(req: ResourceReorderRequest, _acct: dict = Depends(require_permission("platform:admin"))):
        excluded = catalog_excluded_plugin_ids()
        for res_id in req.ids:
            require_current_resource(res_id, excluded=excluded)
        return [_mask_resource(res) for res in current_resource_rows(get_resource_store().reorder_resources(req.ids))]


    def rollback_resource(res_id: str, _acct: dict = Depends(require_permission("platform:admin")), response: Response = None):
        candidate = require_current_resource(res_id)
        try:
            result = execute_asset_transition(get_resource_store(), res_id, 'rollback', kind='resource',
                actor=_acct, resolve_account=resolve_account_context, expected=candidate,
                response=response)
        except ValueError as error:
            if str(error) == 'resource_binding_history_protected':
                raise HTTPException(409, '已有查询记录，不能回退到丢失所属单位绑定的版本') from None
            raise
        return _mask_resource(result)


    def reject_resource(res_id: str, _acct: dict = Depends(require_permission("platform:admin"))):
        """驳回待发布版本（§14 人工确认）。"""
        require_current_resource(res_id)
        res = get_resource_store().reject(res_id)
        if res is None:
            raise HTTPException(status_code=404, detail="资源不存在")
        return _mask_resource(res)


    return {
        "define_resource": define_resource,
        "list_resources": list_resources,
        "get_resource": get_resource,
        "update_resource": update_resource,
        "publish_resource": publish_resource,
        "rollback_resource": rollback_resource,
        "reject_resource": reject_resource,
        "set_resource_category": set_resource_category,
        "set_resource_tags": set_resource_tags,
        "set_resource_icon": set_resource_icon,
        "rename_resource": rename_resource,
        "archive_resource": archive_resource,
        "set_resource_mount": set_resource_mount,
        "set_resource_expiry": set_resource_expiry,
        "set_resource_status": set_resource_status,
        "reorder_resources": reorder_resources,
    }
