"""Read models for account governance. Runtime grants continue to come from auth."""
import hashlib
import json
from datetime import datetime, timezone
from fastapi import HTTPException

from .auth import (DATA_PERMISSION_CATALOG, EXPLICIT_DATA_PERMISSIONS, PERMISSION_CATALOG,
                   PRESET_GROUPS, effective_account_permissions, protect_management_target,
                   validate_capability_grants)
from .tenant_authorization import tenant_authorization_live


# Supplement the authoritative keys and labels with the actual consumer and object boundary.
_CONSUMERS = {
    "platform:admin": ("平台管理", "平台治理", "平台管理接口"),
    "tenant:manage": ("平台管理", "客户租户", "租户目录、续期和席位"),
    "account:manage": ("平台管理", "可管理的租户账号", "账号管理"),
    "group:manage": ("平台管理", "可管理的租户组织", "组织管理"),
    "tenant:admin": ("租户管理", "本租户", "本租户管理及控制权限展开"),
    "account:manage_tenant": ("租户管理", "本租户账号", "账号管理"),
    "group:manage_tenant": ("租户管理", "本租户组织", "组织管理"),
    "org:manage": ("租户管理", "本租户组织", "组织管理"),
    "capability:edit": ("资产与任务", "可管理的能力", "能力草稿与提交"),
    "publish": ("资产与任务", "可发布的资产", "正式发布"),
    "resource:query": ("资产与任务", "获授权的资源", "资源查询"),
    "resource:manage": ("资产与任务", "可管理的资源", "资源管理"),
    "task:run": ("资产与任务", "获授权的任务", "创建及运行任务"),
    "task:manage": ("资产与任务", "可管理的任务", "任务管理"),
    "file:share": ("数据与审计", "本人可分享的文件", "资料库分享"),
    "file:manage": ("数据与审计", "本人空间", "个人空间"),
    "data:export": ("数据与审计", "获授权的资料", "办公文件生成、修改与导出"),
    "backup:tenant": ("数据与审计", "获授权的客户业务数据", "客户备份与恢复"),
    "memory:read": ("数据与审计", "获授权的记忆", "记忆查询"),
    "memory:contribute": ("数据与审计", "本租户集体记忆", "集体记忆贡献"),
    "cross_tenant:read": ("数据与审计", "跨租户记忆摘要", "跨租户记忆摘要查询"),
    "audit:read": ("数据与审计", "可读取的审计范围", "审计查询"),
    "audit:export": ("数据与审计", "可读取的审计范围", "审计导出并复核读取范围"),
    "audit:manage": ("数据与审计", "获授权的安全材料", "审计检查与材料管理"),
    "audit:review": ("数据与审计", "可复核的审计范围", "审计复核"),
}
_REVIEWS = {
    "cross_tenant:read": "按已有组织或个人授权核对跨租户记忆摘要访问",
    "group:manage_tenant": "与组织管理的写操作重叠，保留各自历史来源",
    "org:manage": "与本租户权限组管理重叠，尚未合并",
}


def revision(data):
    return hashlib.sha256(json.dumps(data, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def organization_rights_revision(organization):
    fields = ("id", "capabilities", "permissions", "data_permissions")
    return revision({field: organization[field] for field in fields})


def permission_catalog():
    entries = []
    for key, label in PERMISSION_CATALOG:
        group, scope, consumer = _CONSUMERS.get(key, ("其他操作", "待核实", "待核实"))
        explicit = key in EXPLICIT_DATA_PERMISSIONS
        entries.append(dict(key=key, label=label, group=group, scope=scope, consumer=consumer,
                            lifecycle="在用", explicit=explicit, review=_REVIEWS.get(key) or
                            ("须单独授予，新模板默认不授予" if explicit else "")))
    for key, label in DATA_PERMISSION_CATALOG:
        entries.append(dict(key=key, label=label, group="数据范围", scope="仅保存组织配置",
                            consumer="组织数据范围配置", lifecycle="仅记录", explicit=False,
                            review="未作为数据过滤条件执行"))
    entries.append(dict(key="capability:use", label="使用能力", group="历史权限", scope="历史分配",
                        consumer="现行能力按组织业务资产授权", lifecycle="已退役", explicit=False,
                        review="旧值供核对，不能自动映射为全部业务权限"))
    return entries


def account_permission_options(actor):
    admin = "platform:admin" in actor["permissions"]
    available = {k for k, _ in PERMISSION_CATALOG if admin or k in actor["permissions"]}
    rows = [p for p in permission_catalog() if p["lifecycle"] == "在用"]
    return {"catalog": rows, "grantable": sorted(available),
            "templates": {name: list(keys) for name, keys in PRESET_GROUPS.items()
                          if set(keys) <= available}}


def source_org(store, account):
    org = store.get_org(account["org_id"]) if account.get("org_id") else None
    return org if org and org["tenant_id"] == account["tenant_id"] else {}


def validate_catalog_change(proposed, previous, catalog=PERMISSION_CATALOG):
    """Keep historical values in their original field; only registered keys may be added."""
    if set(proposed) - set(previous) - {key for key, _ in catalog}:
        raise HTTPException(422, "不能新增未登记或已退役的权限")


def validate_account_catalog_change(store, proposed, previous):
    for field in ("permission_add", "permission_remove"):
        validate_catalog_change(proposed.get(field) or [], previous.get(field) or [])
    # Changing organization or lifting an exclusion can also introduce a legacy grant.
    validate_catalog_change(effective_account_permissions(store, proposed),
                            effective_account_permissions(store, previous))


def check_member_edit_target(store, actor, target):
    protect_management_target(actor, effective_account_permissions(store, target))
    validate_capability_grants(actor, source_org(store, target).get("capabilities") or [], [])


def account_projection(store, account, tenant, now=None):
    now = now or datetime.now(timezone.utc)
    org = source_org(store, account)
    effective = set(effective_account_permissions(store, account))
    added, removed = account.get("permission_add") or [], account.get("permission_remove") or []
    org_keys = org.get("permissions") or []
    live = tenant_authorization_live(tenant, now)
    active = account["status"] == "active" and live
    rows = []
    for entry in permission_catalog():
        if entry["lifecycle"] != "在用":
            continue
        key = entry["key"]
        sources = []
        if key in org_keys:
            sources.append("组织继承")
        if key in added:
            sources.append("个人附加")
        if key in removed:
            sources.append("个人排除")
        # Platform authorization bypasses ordinary control grants, never explicit-only actions.
        elevated = "platform:admin" in effective and not entry["explicit"]
        if elevated and (not sources or key not in effective):
            sources.append("平台最高管理权限")
        elif key in effective and not sources:
            sources.append("租户管理员默认权限")
        granted = key in effective or elevated
        decision = "允许" if granted else ("已排除" if key in removed else "未获授权")
        reason = (sources[-1] if sources else ("无显式授权" if entry["explicit"] else "没有授权来源"))
        if not active:
            decision = "不可用"
            reason = "租户停用或服务已到期" if not live else "账号已停用"
        rows.append({**entry, "decision": decision, "sources": sources, "reason": reason,
                     "object_decision": "具体对象待判定"})
    snapshot = {"id": account["id"], "tenant": account["tenant_id"], "status": account["status"],
                "org_id": account.get("org_id"), "organization_grants": org_keys,
                "assets": org.get("capabilities") or [], "data": org.get("data_permissions") or [],
                "add": added, "remove": removed, "tenant_live": live,
                "tenant_status": (tenant or {}).get("status"), "expires_at": (tenant or {}).get("expires_at"),
                "policy": [(r["key"], r["decision"], r["explicit"]) for r in rows]}
    return {"subject_id": account["id"], "name": account["name"], "username": account["username"],
            "tenant_id": account["tenant_id"], "tenant_name": (tenant or {}).get("name"),
            "account_status": account["status"], "tenant_live": live, "organization": org.get("name"),
            "org_id": org.get("id"), "permission_add": added, "permission_remove": removed,
            "asset_grants": org.get("capabilities") or [], "data_scope_records": org.get("data_permissions") or [],
            "rows": rows, "as_of": now.isoformat(), "policy_revision": revision(snapshot)}
