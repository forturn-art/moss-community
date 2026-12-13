"""Existing asset administration handlers; no state initialization at import."""
from fastapi import Depends, HTTPException
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field

class CategoryCreateRequest(BaseModel):
    name: str


class CategoryRenameRequest(BaseModel):
    name: str


class PluginCategoryCreateRequest(CategoryCreateRequest):
    model_config = ConfigDict(extra='forbid')
    governance_scope: Literal['business', 'infrastructure', 'unclassified'] = 'unclassified'
    color: str | None = Field(default=None, pattern=r'^#[0-9a-fA-F]{6}$')


class PluginCategoryRenameRequest(PluginCategoryCreateRequest):
    """Omitted scope preserves the stored value; explicit null is not an enum."""


class CategoryReorderRequest(BaseModel):
    names: list[str]


def create_handlers(*, get_store, get_resource_store, get_plugin_store, require_permission):
    def list_categories():
        return get_store().list_categories()


    def create_category(req: CategoryCreateRequest, _acct: dict = Depends(require_permission("platform:admin"))):
        c = get_store().create_category(req.name)
        if c is None:
            raise HTTPException(status_code=400, detail="分类名不能为空或已存在")
        return c


    def rename_category(name: str, req: CategoryRenameRequest, _acct: dict = Depends(require_permission("platform:admin"))):
        c = get_store().rename_category(name, req.name)
        if c is None:
            raise HTTPException(status_code=404, detail="分类不存在")
        return c


    def delete_category(name: str, _acct: dict = Depends(require_permission("platform:admin"))):
        if not get_store().delete_category(name):
            raise HTTPException(status_code=404, detail="分类不存在")
        return {"ok": True}


    def reorder_categories(req: CategoryReorderRequest, _acct: dict = Depends(require_permission("platform:admin"))):
        return get_store().reorder_categories(req.names)


    def list_resource_categories():
        return get_resource_store().list_resource_categories()


    def create_resource_category(req: CategoryCreateRequest, _acct: dict = Depends(require_permission("platform:admin"))):
        c = get_resource_store().create_resource_category(req.name)
        if c is None:
            raise HTTPException(status_code=400, detail="分类名不能为空或已存在")
        return c


    def rename_resource_category(name: str, req: CategoryRenameRequest, _acct: dict = Depends(require_permission("platform:admin"))):
        c = get_resource_store().rename_resource_category(name, req.name)
        if c is None:
            raise HTTPException(status_code=404, detail="分类不存在")
        return c


    def delete_resource_category(name: str, _acct: dict = Depends(require_permission("platform:admin"))):
        if not get_resource_store().delete_resource_category(name):
            raise HTTPException(status_code=404, detail="分类不存在")
        return {"ok": True}


    def reorder_resource_categories(req: CategoryReorderRequest, _acct: dict = Depends(require_permission("platform:admin"))):
        return get_resource_store().reorder_resource_categories(req.names)


    def list_plugin_categories():
        return get_plugin_store().list_categories()


    def create_plugin_category(req: PluginCategoryCreateRequest, acct: dict = Depends(require_permission("platform:admin"))):
        c = get_plugin_store().create_category(req.name, governance_scope=req.governance_scope, color=req.color)
        if c is None:
            raise HTTPException(status_code=400, detail="分类名不能为空或已存在")
        return c


    def rename_plugin_category(name: str, req: PluginCategoryRenameRequest, acct: dict = Depends(require_permission("platform:admin"))):
        new = req.name.strip()
        scope = req.governance_scope if 'governance_scope' in req.model_fields_set else None
        if name in get_plugin_store().BUILTIN_CATEGORIES and (new != name or scope is None and 'color' not in req.model_fields_set):
            raise HTTPException(status_code=409, detail="内置分类不能改名")
        if not new:
            raise HTTPException(status_code=400, detail="分类名不能为空")
        categories = {c["name"] for c in get_plugin_store().list_categories()}
        if name not in categories:
            raise HTTPException(status_code=404, detail="分类不存在")
        if new != name and new in categories:
            raise HTTPException(status_code=409, detail="分类名已存在")
        c = get_plugin_store().rename_category(name, new, governance_scope=scope, **({'color': req.color} if 'color' in req.model_fields_set else {}))
        if c is None:
            raise HTTPException(status_code=404, detail="分类不存在")
        return c


    def delete_plugin_category(name: str, acct: dict = Depends(require_permission("platform:admin"))):
        if name in get_plugin_store().BUILTIN_CATEGORIES:
            raise HTTPException(status_code=409, detail="内置分类不能删除")
        if get_plugin_store().category_has_plugins(name):
            raise HTTPException(status_code=409, detail="分类中还有插件，请先调整插件分类")
        if not get_plugin_store().delete_category(name):
            raise HTTPException(status_code=404, detail="分类不存在")
        return {"ok": True}


    def reorder_plugin_categories(req: CategoryReorderRequest, acct: dict = Depends(require_permission("platform:admin"))):
        return get_plugin_store().reorder_categories(req.names)


    return {
        "list_categories": list_categories,
        "create_category": create_category,
        "rename_category": rename_category,
        "delete_category": delete_category,
        "reorder_categories": reorder_categories,
        "list_resource_categories": list_resource_categories,
        "create_resource_category": create_resource_category,
        "rename_resource_category": rename_resource_category,
        "delete_resource_category": delete_resource_category,
        "reorder_resource_categories": reorder_resource_categories,
        "list_plugin_categories": list_plugin_categories,
        "create_plugin_category": create_plugin_category,
        "rename_plugin_category": rename_plugin_category,
        "delete_plugin_category": delete_plugin_category,
        "reorder_plugin_categories": reorder_plugin_categories,
    }
