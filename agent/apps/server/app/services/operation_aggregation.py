"""Operation aggregation: equivalent handlers with explicit dynamic dependencies."""
from __future__ import annotations



def create_handlers(*,
    _call__agg_daily,
    _call__beijing_day,
    get_operation_projections,
    get_store,
    get_task_store,
    get_tool_store,
):
    def _beijing_day(iso: str) -> str:
        """UTC ISO → 北京时间日期（YYYY-MM-DD）。聚合趋势按业务日，不用 UTC 日（避免 8 小时边界错位）。"""
        if not iso:
            return ""
        try:
            from datetime import datetime, timedelta, timezone
            dt = datetime.fromisoformat(iso.replace("Z", "+00:00"))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt.astimezone(timezone(timedelta(hours=8))).date().isoformat()
        except Exception:
            return (iso or "")[:10]


    def _agg_daily(rows, key: str = "created_at") -> list[dict]:
        """按北京时间日期聚合计数，返回升序 [{"date","count"}]。rows 元素可为 dict 或带属性的对象。"""
        m: dict[str, int] = {}
        for r in rows:
            v = r.get(key) if isinstance(r, dict) else getattr(r, key, "")
            d = _call__beijing_day(v)
            if d:
                m[d] = m.get(d, 0) + 1
        return [{"date": k, "count": v} for k, v in sorted(m.items())]


    def _capability_calls_stats() -> dict:
        """能力调用统计框架（§8/§22.3 运行事实 + 决定账 #28/#29 工具型能力）。

    - overview：通用能力调用（run_record）与工具型能力调用（reimburse_run/task_run_record）总量
    - daily：run_record 全量每日趋势（北京时间）
    - capabilities：run_record 能力调用排行（能力名/次数/租户数/最近调用/每日趋势）
    - tools：工具型能力核心业务指标（异地就医手工报销 / 自动化任务），框架可继续扩展新工具
    仅平台管理员调用（接口层 require_permission("platform:admin")），跨租户聚合不泄露给普通账号。
    """
        from datetime import datetime

        caps = get_store().list_all()
        cap_name = {c.id: c.name for c in caps}
        cap_category = {c.id: c.category for c in caps}
        tools = get_tool_store().list_all()
        tool_by_id = {t["id"]: t for t in tools}
        tool_by_front = {t["front_key"]: t for t in tools}

        # 1) 通用能力调用（run_record）
        runs = get_store().runs_all()
        per_cap: dict[str, dict] = {}
        for r in runs:
            d = per_cap.setdefault(r.capability_id, {"count": 0, "tenants": set(), "last": ""})
            d["count"] += 1
            d["tenants"].add(r.tenant or "default")
            if (r.created_at or "") > d["last"]:
                d["last"] = r.created_at
        # 运行事实输出快照里的 capability_name/goal 是「已删除/已改名能力」的历史名来源（运行事实不随改名/删除丢失）
        snapshot_name: dict[str, str] = {}
        for r in runs:
            if r.capability_id not in snapshot_name:
                try:
                    out = r.output or {}
                    nm = (out.get("capability_name") or "").strip() or (out.get("goal") or "").strip()
                    if nm:
                        snapshot_name[r.capability_id] = nm
                except Exception:
                    pass

        capability_items = []
        for cid, d in per_cap.items():
            t = tool_by_id.get(cid)
            name = cap_name.get(cid) or (t["name"] if t else None) or snapshot_name.get(cid) or "已删除能力"
            capability_items.append(
                {
                    "capability_id": cid,
                    "name": name,
                    "category": cap_category.get(cid) or (t.get("category") if t else "") or "未分类",
                    "kind": "capability" if cid in cap_name else ("tool" if t else "unknown"),
                    "count": d["count"],
                    "tenant_count": len(d["tenants"]),
                    "last_called": d["last"],
                    "daily": _call__agg_daily([r for r in runs if r.capability_id == cid]),
                }
            )
        capability_items.sort(key=lambda x: (-x["count"], x["name"]))

        projection_items = get_operation_projections()
        for item in projection_items:
            tool=tool_by_front.get(item.get('front_key'))
            item['tool_id']=tool['id'] if tool else ''

        # 3) 工具型能力：自动化任务（task_run_record）
        task_runs = get_task_store().runs_all()
        success = sum(1 for r in task_runs if r.status == "success")
        at = tool_by_front.get("auto")
        auto_item = {
            "tool_id": at["id"] if at else "",
            "name": "自动化任务",
            "front_key": "auto",
            "total": len(task_runs),
            "done": success,
            "done_rate": round(success / len(task_runs), 4) if task_runs else 0,
            "failed": len(task_runs) - success,
            "trial": sum(1 for r in task_runs if r.is_trial),
            "tenant_count": len({r.tenant for r in task_runs if r.tenant}),
            "daily": _call__agg_daily([{"created_at": r.created_at} for r in task_runs]),
        }

        overview = {
            "capability_calls": len(runs),
            "tool_calls": sum(item['total'] for item in projection_items) + len(task_runs),
            "capabilities_used": len(capability_items),
            "tenants_used": len({r.tenant or "default" for r in runs}),
            "last_call_at": max([r.created_at for r in runs], default=""),
        }
        return {
            "generated_at": datetime.now().astimezone().isoformat(),
            "overview": overview,
            "daily": _call__agg_daily([{"created_at": r.created_at} for r in runs]),
            "capabilities": capability_items,
            "tools": [*projection_items, auto_item],
        }


    def _user_usage_stats() -> dict:
        """用户使用统计（租户管理员视角）：按「租户 → 用户（账号）」聚合真实运行事实。

    数据源（都带账号/租户归属，不编造）：
    - conversation_run（account_id）：对话运行次数 / 成功 / 会话数 / 最近活跃
    - task_run_record（owner_account_id）：办事次数 / 成功
    - account：用户名 / 姓名 / 角色
    token 为租户级（llm_usage.tenant）；逐账号 token 来自 llm_usage.account（对话工具循环/能力提取已贯通账号）。
    """
        import sqlite3
        from ..store import DB_PATH
        con = sqlite3.connect(DB_PATH)
        con.row_factory = sqlite3.Row
        try:
            users = {r["id"]: dict(r) for r in con.execute(
                "SELECT id, tenant_id, username, name, role_id FROM account").fetchall()}
            conv_rows = con.execute(
                "SELECT tenant, account_id, COUNT(*) n, "
                "SUM(CASE WHEN status='success' THEN 1 ELSE 0 END) ok, "
                "MAX(started) last, MIN(started) first, COUNT(DISTINCT conversation_id) conv "
                "FROM conversation_run WHERE account_id!='' GROUP BY tenant, account_id").fetchall()
            task_rows = con.execute(
                "SELECT tenant, owner_account_id, COUNT(*) n, "
                "SUM(CASE WHEN status='success' THEN 1 ELSE 0 END) ok "
                "FROM task_run_record WHERE owner_account_id!='' GROUP BY tenant, owner_account_id").fetchall()
            token_rows = con.execute(
                "SELECT tenant, account, SUM(tokens) tok, SUM(duration_ms) dur "
                "FROM llm_usage WHERE account!='' GROUP BY tenant, account").fetchall()
        finally:
            con.close()

        def _ts_iso(ts):
            from datetime import datetime
            if not ts:
                return ""
            try:
                return datetime.fromtimestamp(float(ts)).astimezone().isoformat(timespec='seconds')
            except Exception:
                return ""

        def _days(a, b):
            if not a or not b:
                return 0
            try:
                return int((float(b) - float(a)) / 86400) + 1
            except Exception:
                return 0

        agg: dict[str, dict] = {}
        for r in conv_rows:
            u = agg.setdefault(r["tenant"] or "default", {}).setdefault(
                r["account_id"], {"conversations": 0, "conv_ok": 0, "sessions": 0,
                                  "tasks": 0, "task_ok": 0, "tokens": 0, "duration_ms": 0, "first": 0.0, "last": 0.0})
            u["conversations"] += r["n"]
            u["conv_ok"] += r["ok"] or 0
            u["sessions"] += r["conv"] or 0
            if (r["last"] or 0.0) > u["last"]:
                u["last"] = r["last"] or 0.0
            if (r["first"] or 0.0) and (not u["first"] or (r["first"] or 0.0) < u["first"]):
                u["first"] = r["first"] or 0.0
        for r in task_rows:
            u = agg.setdefault(r["tenant"] or "default", {}).setdefault(
                r["owner_account_id"], {"conversations": 0, "conv_ok": 0, "sessions": 0,
                                        "tasks": 0, "task_ok": 0, "tokens": 0, "duration_ms": 0, "first": 0.0, "last": 0.0})
            u["tasks"] += r["n"]
            u["task_ok"] += r["ok"] or 0
        for r in token_rows:
            u = agg.setdefault(r["tenant"] or "default", {}).setdefault(
                r["account"], {"conversations": 0, "conv_ok": 0, "sessions": 0,
                               "tasks": 0, "task_ok": 0, "tokens": 0, "duration_ms": 0, "first": 0.0, "last": 0.0})
            u["tokens"] += r["tok"] or 0
            u["duration_ms"] += r["dur"] or 0

        tenants = []
        for tid, accounts in agg.items():
            rows = []
            for aid, u in accounts.items():
                a = users.get(aid, {})
                rows.append({
                    "account_id": aid,
                    "username": a.get("username", ""),
                    "name": a.get("name", ""),
                    "role_id": a.get("role_id", ""),
                    "conversations": u["conversations"],
                    "conv_ok": u["conv_ok"],
                    "sessions": u["sessions"],
                    "tasks": u["tasks"],
                    "task_ok": u["task_ok"],
                    "tokens": u["tokens"],
                    "duration_ms": u["duration_ms"],
                    "active_days": _days(u["first"], u["last"]),
                    "last_active": _ts_iso(u["last"]),
                })
            rows.sort(key=lambda x: (-(x["conversations"] + x["tasks"]), x["username"]))
            tenants.append({"tenant": tid, "users": rows})
        tenants.sort(key=lambda x: -sum(v["conversations"] + v["tasks"] for v in x["users"]))
        return {"tenants": tenants}


    return {
        '_beijing_day': _beijing_day,
        '_agg_daily': _agg_daily,
        '_capability_calls_stats': _capability_calls_stats,
        '_user_usage_stats': _user_usage_stats,
    }
