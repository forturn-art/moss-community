"""Memory endpoints: equivalent handlers with explicit dynamic dependencies."""
from __future__ import annotations
from .request_models import MemoryCompressRequest
from .request_models import MemoryRestoreRequest
from .request_models import MemorySaveRequest
from .request_models import PersonalMemoryConfigRequest
from .request_models import ProjectContextSaveRequest
from .request_models import ProjectDocumentCreateRequest
from .request_models import ProjectDocumentUpdateRequest
from fastapi import Depends
from fastapi import HTTPException
from fastapi import Request


def create_handlers(*,
    _formal_calibers,
    _personal_memory_config,
    _require_owned_memory,
    get_context_config_store,
    get_conv_store,
    get_current_account,
    _call_get_memory_proposal,
    get_memory_store,
    memory_summary,
    require_permission,
    get_runtime,
    get_store,
):
    def get_memory_summary(acct: dict = Depends(require_permission("memory:read")), tenant: str = "", request: Request = None):
        """记忆运行摘要（运行记录 + 账本 + 正式口径，R13 与用户记忆文档路由分离）。

    - 短期 = 近期运行（当前/近期任务上下文）；
    - 长期 = 账本记忆摘要（决定账 #22.2，替代「能力最近一次回答当长期记忆」）；
    - 集体 = 已发布正式口径（跨租户共享的规则 / 共识）。
    获准跨租户读取者可查看目标租户活动。提问原文及长期记忆只归登录本人。"""
        perms = set(acct.get("permissions") or [])
        _tenant = tenant or acct['tenant_id']
        if _tenant != acct['tenant_id']:
            if "cross_tenant:read" not in perms and "platform:admin" not in perms:
                raise HTTPException(status_code=403, detail="无跨租户查看权限")
        viewer = acct["account_id"] if _tenant == acct["tenant_id"] else None
        total, short = get_store().recent_run_summary(_tenant, viewer)

        # 长期：账本记忆摘要（不再把能力最近一次回答当长期记忆）
        _mem = memory_summary(request.app, acct, scope="personal") if request else None
        long = []
        if _mem and _mem.get("ok") and _mem.get("items"):
            it = _mem["items"][0] or {}
            long.append({
                "scope": it.get("scope", "personal"),
                "version": it.get("version", 0),
                "summary": it.get("summary", ""),
                "categories": it.get("categories", []),
                "updated_at": it.get("updated_at"),
                "engine": "ledger",
            })

        # 集体：共享正式口径
        collective = [
            {"indicator": c.get("indicator", ""), "definition": c.get("definition", ""), "category": c.get("category", "")}
            for c in _formal_calibers()
        ]

        return {"tenant": _tenant, "short": short, "long": long, "collective": collective, "total_runs": total}


    def get_user_memory(layer: str = "auto", acct: dict = Depends(get_current_account)):
        """获取当前用户的记忆文档（layer 参数可选：auto / custom_instructions / writing_style）。"""
        mem = get_memory_store().get_user_memory(acct["account_id"], acct["tenant_id"], layer)
        if mem is None:
            return {"id": None, "content": "", "layer": layer, "updated_at": None, "version": ""}
        return mem


    def get_personal_context_config(acct: dict = Depends(get_current_account)):
        """前台「我的记忆」个人设置读取（前后台隔离：只含个人开关与生效限额，不含后台运行配置）。"""
        return _personal_memory_config(acct)


    def set_personal_context_config(req: PersonalMemoryConfigRequest, acct: dict = Depends(get_current_account)):
        """前台「我的记忆」个人开关写入（只允许三开关；保存后返回完整生效配置）。"""
        for key in ("memory_enabled", "memory_auto_capture", "memory_tool_capture"):
            value = getattr(req, key)
            if value is not None:
                get_memory_store().set_user_preference(acct["account_id"], acct["tenant_id"], key, value)
        return _personal_memory_config(acct)


    def save_user_memory(req: MemorySaveRequest, acct: dict = Depends(get_current_account)):
        """保存当前用户的记忆文档。"""
        kwargs = {"expected_version": req.expected_version} if req.expected_version is not None else {}
        return get_memory_store().set_user_memory(acct["account_id"], acct["tenant_id"], req.content, req.layer, **kwargs)


    def get_memory_versions(memory_type: str, memory_id: str, limit: int = 10,
                            acct: dict = Depends(get_current_account)):
        """获取版本历史。memory_type: user_memory / project_context / project_document。"""
        _require_owned_memory(memory_type, memory_id, acct)
        return get_memory_store().get_versions(memory_type, memory_id, limit, acct["account_id"], acct["tenant_id"])


    def restore_memory_version(req: MemoryRestoreRequest, acct: dict = Depends(get_current_account)):
        """恢复版本到指定快照。"""
        kwargs = {"expected_version": req.expected_version} if req.expected_version is not None else {}
        result = get_memory_store().restore_version(req.version_id, acct["account_id"], acct["tenant_id"], **kwargs)
        if result is None:
            raise HTTPException(status_code=404, detail="版本不存在或对应记录已删除")
        return result


    def export_memory(acct: dict = Depends(get_current_account)):
        """导出当前用户全部记忆为 markdown。"""
        content = get_memory_store().export_memory(acct["account_id"], acct["tenant_id"])
        return {"content": content, "account_id": acct["account_id"], "tenant_id": acct["tenant_id"]}


    def compress_memory(req: MemoryCompressRequest, acct: dict = Depends(get_current_account)):
        """压缩自动记忆：超过阈值时调用 LLM 合并重复、精炼表达，保存压缩版本（含版本历史）。

    Phase 4：阈值从后台配置读取（memory_compress_threshold），默认 2000 字。
    返回压缩前后字数；未超阈值时不压缩、直接返回当前字数。
    """
        mem = get_memory_store()
        current = mem.get_user_memory(acct["account_id"], acct["tenant_id"], req.layer)
        if current is None or not (current.get("content") or "").strip():
            return {"before_chars": 0, "after_chars": 0, "compressed": False, "reason": "empty"}

        content = current["content"]
        before_chars = len(content)

        # 阈值：从上下文配置读取（memory_compress_threshold），默认 2000
        try:
            _cfg = get_context_config_store().get_config(acct["tenant_id"])
            threshold = int(_cfg.get("memory_compress_threshold", 2000))
        except Exception:
            _cfg = {}
            threshold = 2000

        if before_chars <= threshold:
            return {"before_chars": before_chars, "after_chars": before_chars,
                    "compressed": False, "reason": "below_threshold"}

        from ..memory_learning import compress_memory as compress_document
        return compress_document(store=mem, runtime=get_runtime(), account_id=acct["account_id"],
                                 tenant=acct["tenant_id"], config=_cfg, layer=req.layer,
                                 config_provider=lambda: get_context_config_store().get_config(acct["tenant_id"]))


    def get_project_context(pid: str, acct: dict = Depends(get_current_account)):
        """获取项目核心文档。"""
        project = get_conv_store().get_project(pid, tenant=acct["tenant_id"], owner_account_id=acct["account_id"])
        if project is None or project.get("tenant") != acct["tenant_id"]:
            raise HTTPException(status_code=404, detail="项目不存在")
        ctx = get_memory_store().get_project_context(pid, acct["account_id"], acct["tenant_id"])
        if ctx is None:
            return {"id": None, "project_id": pid, "content": "", "updated_at": None}
        return ctx


    def save_project_context(pid: str, req: ProjectContextSaveRequest, acct: dict = Depends(get_current_account)):
        """保存项目核心文档。"""
        project = get_conv_store().get_project(pid, tenant=acct["tenant_id"], owner_account_id=acct["account_id"])
        if project is None or project.get("tenant") != acct["tenant_id"]:
            raise HTTPException(status_code=404, detail="项目不存在")
        return get_memory_store().set_project_context(pid, acct["account_id"], acct["tenant_id"], req.content)


    def list_project_documents(pid: str, acct: dict = Depends(get_current_account)):
        """列出项目业务文档（不含 content 全文）。"""
        project = get_conv_store().get_project(pid, tenant=acct["tenant_id"], owner_account_id=acct["account_id"])
        if project is None or project.get("tenant") != acct["tenant_id"]:
            raise HTTPException(status_code=404, detail="项目不存在")
        return get_memory_store().list_project_documents(pid, acct["account_id"], acct["tenant_id"])


    def get_project_document(did: str, acct: dict = Depends(get_current_account)):
        """获取单个项目业务文档（含 content，R13 补：前端编辑/展开按需读取，避免列表无 content 时丢内容）。"""
        doc = get_memory_store().get_project_document(did, acct["account_id"], acct["tenant_id"])
        if doc is None:
            raise HTTPException(status_code=404, detail="文档不存在或无权访问")
        return doc


    def create_project_document(pid: str, req: ProjectDocumentCreateRequest, acct: dict = Depends(get_current_account)):
        """新建项目业务文档。"""
        project = get_conv_store().get_project(pid, tenant=acct["tenant_id"], owner_account_id=acct["account_id"])
        if project is None or project.get("tenant") != acct["tenant_id"]:
            raise HTTPException(status_code=404, detail="项目不存在")
        return get_memory_store().create_project_document(pid, acct["account_id"], acct["tenant_id"], req.title, req.content)


    def update_project_document(did: str, req: ProjectDocumentUpdateRequest, acct: dict = Depends(get_current_account)):
        """更新项目业务文档。"""
        result = get_memory_store().update_project_document(did, req.content, req.title, acct["account_id"], acct["tenant_id"])
        if result is None:
            raise HTTPException(status_code=404, detail="文档不存在或无权访问")
        return result


    def delete_project_document(did: str, acct: dict = Depends(get_current_account)):
        """删除项目业务文档。"""
        ok = get_memory_store().delete_project_document(did, acct["account_id"], acct["tenant_id"])
        if not ok:
            raise HTTPException(status_code=404, detail="文档不存在或无权访问")
        return {"ok": True}


    def clear_personal_memory(acct: dict = Depends(get_current_account)):
        get_memory_store().clear_user_memory(acct["account_id"], acct["tenant_id"])
        return {"ok": True}


    def get_memory_proposal(acct: dict = Depends(get_current_account)):
        prefs = get_memory_store().get_user_preferences(acct["account_id"], acct["tenant_id"])
        return {"content": prefs["custom_instruction_proposal"]}


    def accept_memory_proposal(req: ProjectContextSaveRequest, acct: dict = Depends(get_current_account)):
        if not req.content or req.content != _call_get_memory_proposal(acct)["content"]:
            raise HTTPException(status_code=409, detail="建议已变化，请重新读取后确认")
        return get_memory_store().accept_proposal(acct["account_id"], acct["tenant_id"], req.content)


    def dismiss_memory_proposal(acct: dict = Depends(get_current_account)):
        get_memory_store().set_user_preference(acct["account_id"], acct["tenant_id"], "custom_instruction_proposal", "")
        return {"ok": True}


    return {
        'get_memory_summary': get_memory_summary,
        'get_user_memory': get_user_memory,
        'get_personal_context_config': get_personal_context_config,
        'set_personal_context_config': set_personal_context_config,
        'save_user_memory': save_user_memory,
        'get_memory_versions': get_memory_versions,
        'restore_memory_version': restore_memory_version,
        'export_memory': export_memory,
        'compress_memory': compress_memory,
        'get_project_context': get_project_context,
        'save_project_context': save_project_context,
        'list_project_documents': list_project_documents,
        'get_project_document': get_project_document,
        'create_project_document': create_project_document,
        'update_project_document': update_project_document,
        'delete_project_document': delete_project_document,
        'clear_personal_memory': clear_personal_memory,
        'get_memory_proposal': get_memory_proposal,
        'accept_memory_proposal': accept_memory_proposal,
        'dismiss_memory_proposal': dismiss_memory_proposal,
    }
