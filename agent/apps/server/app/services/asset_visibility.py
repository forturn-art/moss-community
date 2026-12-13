"""Asset visibility: equivalent handlers with explicit dynamic dependencies."""
from __future__ import annotations
from ..hosting import current_resource_rows

def create_handlers(*,
    get_MOUNT_ANY,
    get_MOUNT_CHAT,
    get_resource_store,
    get_store,
):
    def _visible_caps(account: dict | None = None, mounts: tuple[str, ...] = get_MOUNT_ANY()) -> list[tuple[str, str]]:
        """可见能力卡 = 正式能力 → 挂载面过滤 → 组织分配过滤（决定账 #52）。

    account=None（匿名/未登录）时退回「全部可见」，保证原型无鉴权也能跑。
    判定：platform:admin → 本租户全部；tenant:admin / 普通用户 → 本组织分配的能力（org_capabilities）；无组织 → 空。
    mounts 控制挂载面：对话链路用 _MOUNT_CHAT（挂对话的能力才能在对话里办事）。
    """
        rows = [(c.id, c.name, c.mount) for c in get_store().list_all() if c.active_version_no > 0]
        if account is not None:
            perms = set(account.get("permissions") or [])
            if "platform:admin" not in perms:
                org_caps = account.get("org_capabilities") or []
                if org_caps:
                    rows = [r for r in rows if r[0] in org_caps]
                else:
                    rows = []
        return [(cid, nm) for cid, nm, m in rows if m in mounts]


    def _visible_res(account: dict | None = None, mounts: tuple[str, ...] = get_MOUNT_CHAT()) -> list[tuple[str, str]]:
        """可见资源目录 = 正式资源 → 挂载面过滤（挂对话才能进对话问答）→ 权限过滤（resource:query）。匿名退回全部可见。"""
        rows = [(r.id, r.name, r.mount) for r in current_resource_rows(get_resource_store().list_all())
                if r.active_version_no > 0]
        if account is not None:
            perms = set(account.get("permissions") or [])
            if "resource:query" not in perms and "platform:admin" not in perms:
                return []
        return [(rid, nm) for rid, nm, m in rows if m in mounts]


    return {
        '_visible_caps': _visible_caps,
        '_visible_res': _visible_res,
    }
