"""使用配置与挂载治理：统一判定入口（决定账 #22、DSH 实施交接 2026-09-20）。

resolve_usage() 是平台唯一权威的「这个资产能不能用、谁选的、为什么」判定函数。
所有消费方（候选列表、路由、显式调用、任务、后台）必须统一消费此结果，不得各自判断。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any


# ---------- 三态解耦 ----------

class AssetStatus(str, Enum):
    """平台可用性（决定账 #22）：正式发布结果 + 明确暂停/期限约束。"""
    ACTIVE = "active"          # 正式可用
    SUSPENDED = "suspended"    # 人工暂停
    EXPIRED = "expired"        # 有效期已过
    OFFLINE = "offline"        # 未发布 / 归档


class VersionStatus(str, Enum):
    """版本状态（与 asset_status 解耦，不互相赋值）。"""
    DRAFT = "draft"
    PENDING = "pending"
    FORMAL = "formal"
    REJECTED = "rejected"


class Resolution(str, Enum):
    """判定结果码。"""
    OK = "ok"                         # 可用
    OFFLINE = "offline"               # 已归档
    NOT_FOUND = "not_found"           # 资产不存在
    FORBIDDEN = "forbidden"           # 无权限（跨租户/缺权限）
    NO_FORMAL_VERSION = "no_formal"   # 无正式版本
    SUSPENDED = "suspended"           # 人工暂停
    EXPIRED = "expired"               # 有效期已过
    SCENE_UNSUPPORTED = "scene_unsupported"  # 不支持该场景
    DEPENDENCY_FAILED = "dependency_failed"  # 依赖不可用
    UNHEALTHY = "unhealthy"           # 托管健康异常


class SelectionSource(str, Enum):
    """选择来源：谁决定了当前使用。"""
    PLATFORM_DEFAULT = "platform_default"  # 平台默认
    PERSONAL = "personal"                   # 个人默认选用
    SESSION = "session"                     # 会话覆盖
    TASK = "task"                           # 任务绑定
    EXPLICIT = "explicit"                   # 显式调用


# ---------- 结果类型 ----------

@dataclass
class UsageResult:
    """resolve_usage 统一返回。"""
    selected: bool                          # 最终是否可用
    available: bool                         # 平台侧可用（不考虑个人选择）
    effective: bool                         # 当前上下文是否生效
    source: SelectionSource                 # 谁决定的
    reason_code: Resolution                 # 不可用原因码（ok 表示可用）
    reason: str = ""                        # 人类可读原因
    asset_revision: str | None = None       # 当前生效的资产版本标识
    version_id: str | None = None           # 正式版本 ID
    meta: dict[str, Any] = field(default_factory=dict)  # 附加上下文


# ---------- 统一判定 ----------

def resolve_usage(
    *,
    principal: Any,           # Principal（tenant_id + account_id + permissions），来自 get_current_account
    asset_type: str,          # "capability" | "resource" | "tool" | "system_plugin"
    asset_id: str,            # 资产标识（capability_id / resource.plugin / tool.front_key / plugin_id）
    scene: str,               # "chat" | "task" | "workbench" | "admin"
    session_id: str | None = None,
    task_id: str | None = None,
    _stores: dict | None = None,  # 测试注入
) -> UsageResult:
    """统一判定入口：资产是否可用、谁选的、为什么。

    判定链（顺序固定，命中即返回）：
    1. 存在性
    2. 可信身份（租户 + 权限）
    3. 正式版本
    4. asset_status（暂停/有效期）
    5. 场景支持
    6. 选择来源（个人默认 → 会话覆盖 → 任务绑定）
    7. 依赖与健康
    8. 执行快照
    """
    # --- 注入（测试隔离） ---
    from .store import CapabilityStore, ResourceStore, ToolStore
    cap_store = _stores.get("capability") if _stores else None
    res_store = _stores.get("resource") if _stores else None
    tool_store = _stores.get("tool") if _stores else None

    if cap_store is None:
        cap_store = CapabilityStore()
    if res_store is None:
        res_store = ResourceStore()
    if tool_store is None:
        tool_store = ToolStore()

    # --- 1. 存在性 ---
    asset = _lookup_asset(asset_type, asset_id, cap_store, res_store, tool_store,
                          host=_stores.get("_host") if _stores else None)
    if asset is None:
        return UsageResult(False, False, False, SelectionSource.PLATFORM_DEFAULT,
                           Resolution.NOT_FOUND, f"{asset_type} {asset_id} 不存在")

    # --- 2. 可信身份 ---
    tenant_id = getattr(principal, "tenant_id", None) if principal else None
    if tenant_id is None:
        if principal is not None:
            return UsageResult(False, False, False, SelectionSource.PLATFORM_DEFAULT,
                               Resolution.FORBIDDEN, "未认证")
        # principal=None = 平台级筛选查询，跳过身份校验，只做可用性判定

    asset_tenant = asset.get("tenant_id", "platform")
    if asset_tenant != "platform" and asset_tenant != tenant_id:
        return UsageResult(False, False, False, SelectionSource.PLATFORM_DEFAULT,
                           Resolution.FORBIDDEN, "跨租户禁止访问")

    permissions = set(getattr(principal, "permissions", []) or [])
    required = set(asset.get("required_permissions") or [])
    if required and not (required & permissions):
        return UsageResult(False, False, False, SelectionSource.PLATFORM_DEFAULT,
                           Resolution.FORBIDDEN, f"缺少权限: {sorted(required - permissions)}")

    # --- 3. 正式版本 ---
    if asset_type == "capability":
        formal_version = cap_store.get_formal_version(asset_id) if hasattr(cap_store, "get_formal_version") else None
        if formal_version is None:
            return UsageResult(False, False, False, SelectionSource.PLATFORM_DEFAULT,
                               Resolution.NO_FORMAL_VERSION, "无正式版本")
        version_id = formal_version.get("id") if isinstance(formal_version, dict) else str(formal_version)
    else:
        version_id = asset.get("active_version_no") or asset_id

    # --- 4. asset_status ---
    archived = bool(asset.get("archived"))
    expires_at = asset.get("expires_at")
    asset_status = asset.get("asset_status") or asset.get("status", "active")

    if asset_status in ("suspended", "disabled"):
        return UsageResult(False, False, False, SelectionSource.PLATFORM_DEFAULT,
                           Resolution.SUSPENDED, asset.get("suspend_reason", "平台已暂停"))
    if _is_expired(expires_at):
        return UsageResult(False, False, False, SelectionSource.PLATFORM_DEFAULT,
                           Resolution.EXPIRED, f"已于 {expires_at} 到期")
    if archived:
        return UsageResult(False, False, False, SelectionSource.PLATFORM_DEFAULT,
                           Resolution.OFFLINE, "已归档")

    # 平台可用
    available = True

    # --- 5. 场景支持 ---
    if not _supports_scene(asset, scene, asset_type):
        return UsageResult(False, True, False, SelectionSource.PLATFORM_DEFAULT,
                           Resolution.SCENE_UNSUPPORTED, f"不支持场景 {scene}")

    # --- 6. 选择来源 ---
    source, effective = _resolve_selection(asset, asset_type, asset_id, scene,
                                            principal, session_id, task_id)

    # --- 7. 依赖与健康 ---
    if asset_type in ("resource", "system_plugin", "tool"):
        host = None
        try:
            host = _stores.get("_host") if _stores else None
            if host is None:
                from .hosting import get_host as _get_host
                host = _get_host()
            pid = asset.get("plugin_type") or asset.get("plugin") or asset.get("front_key") or asset_id
            if getattr(host, 'native_lifecycle', False) is True:
                if not host.can_invoke(pid):
                    return UsageResult(False, False, False, source, Resolution.UNHEALTHY,
                                       '插件未迁移或原生实例不可调用')
            elif pid in host.manifests:
                state = host.status().get(pid, {}).get("state")
                if state != "ready":
                    return UsageResult(False, False, False, source,
                                       Resolution.UNHEALTHY, f"插件 {pid} 状态: {state}")
        except Exception:
            if getattr(host, 'native_lifecycle', False) is True:
                return UsageResult(False, False, False, source, Resolution.UNHEALTHY,
                                   '原生运行状态无法核验')
            pass  # Preserve the frozen legacy unbound-host behavior.

    # --- 8. 可用 ---
    return UsageResult(True, available, effective, source, Resolution.OK, "",
                       asset_revision=version_id, version_id=version_id,
                       meta={"asset_type": asset_type, "scene": scene})


# ---------- 辅助 ----------

def _lookup_asset(asset_type: str, asset_id: str, cap_store, res_store, tool_store, *, host=None) -> dict | None:
    if asset_type == "capability":
        cap = cap_store.get(asset_id)
        return {"id": cap.id, "name": cap.name, "archived": cap.archived,
                "expires_at": getattr(cap, "expires_at", None),
                "mount": getattr(cap, "mount", "chat"),
                "status": getattr(cap, "status", "active")} if cap else None
    if asset_type == "resource":
        from .hosting import current_resource_rows
        for r in current_resource_rows(res_store.list_all()):
            if r.plugin == asset_id:
                return {"id": r.id, "name": r.name, "plugin": r.plugin,
                        "archived": r.archived, "mount": getattr(r, "mount", "chat"),
                        "status": r.status, "active_version_no": r.active_version_no}
        return None
    if asset_type in ("tool", "system_plugin"):
        t = tool_store.get(asset_id)
        if t:
            return t  # Keep persisted suspension/archive/permission constraints.
        if asset_type == "system_plugin":
            if host is None:
                from .hosting import get_host
                try:
                    host = get_host()
                except RuntimeError:
                    return None  # No trusted registry is bound.
            manifest = host.manifests.get(asset_id)
            if manifest is not None:
                return {"id": asset_id, "name": manifest.metadata.get("name", asset_id),
                        "plugin": asset_id, "active_version_no": manifest.version,
                        "required_permissions": manifest.required_permissions}
        return None
    return None


def _is_expired(expires_at: str | None) -> bool:
    if not expires_at:
        return False
    try:
        return datetime.fromisoformat(expires_at) < datetime.now(timezone.utc)
    except Exception:
        return False


def _supports_scene(asset: dict, scene: str, asset_type: str) -> bool:
    """判定资产是否支持指定场景。mount=none 只表示个人没选，不影响平台场景支持。"""
    if asset_type == "system_plugin":
        return True
    if asset_type == "tool":
        return scene in ("chat", "task", "workbench", "admin")
    if scene == "admin":
        return True
    mount = asset.get("mount", "both")
    if mount == "both":
        return True
    return mount == scene or mount == "none"  # none = 个人不选，但平台仍支持


def _resolve_selection(asset: dict, asset_type: str, asset_id: str, scene: str,
                        principal, session_id: str | None, task_id: str | None
                        ) -> tuple[SelectionSource, bool]:
    """解析选择来源：任务 → 会话 → 个人默认 → 平台默认。"""
    # 系统插件 / admin 场景：平台默认
    if asset_type == "system_plugin" or scene == "admin":
        return SelectionSource.PLATFORM_DEFAULT, True

    # 任务绑定（最高优先级）
    if task_id and (scene == "task"):
        return SelectionSource.TASK, True

    # 会话覆盖
    if session_id and (scene == "chat"):
        return SelectionSource.SESSION, True

    # 个人默认——暂用 mount 字段（后续迁移到独立 user_preferences 表）
    mount = asset.get("mount", "both")
    if mount not in ("none", "both") and mount == scene:
        return SelectionSource.PERSONAL, True
    if mount == "both":
        return SelectionSource.PERSONAL, True

    # 平台默认：admin 场景永远可用
    if scene == "admin":
        return SelectionSource.PLATFORM_DEFAULT, True

    return SelectionSource.PLATFORM_DEFAULT, False


# ---------- 写入口边界 ----------

def guard_publish(asset_type: str, asset_id: str) -> None:
    """发布不得写个人选择、会话覆盖、任务输入、有效期、运行快照。"""
    # 发布只产生正式版本指针 + 发布记录 + 审计，不跨域写
    pass  # 当前由 store.publish() 实现，不另加锁；保留为文档锚点


def guard_suspend(asset_type: str, asset_id: str, reason: str) -> None:
    """暂停/恢复不得改版本、个人选择、会话覆盖、有效期。"""
    if not reason:
        raise ValueError("暂停必须提供原因")
    # 只写 asset_status + suspend_reason，不跨域


def guard_personal_default(account_id: str, asset_type: str, asset_id: str, scene: str) -> None:
    """个人默认不得改全局资产状态、他人数据。"""
    # 写入 asset_mount_store（按 account_id 隔离），不碰 asset 主表
    pass


def guard_session_override(session_id: str, asset_type: str, asset_id: str, scene: str) -> None:
    """会话覆盖不得改个人默认、全局资产、其他会话。"""
    # 写入 session_asset_overrides（按 session_id 隔离）
    pass


def guard_task_save(task_id: str, capability_id: str, inputs: dict) -> None:
    """任务保存不得改能力定义、资源授权、统一输出模板。"""
    # 只写稳定能力 ID + 输入 + 运行要求，不跨域
    pass
