"""Asset support: equivalent handlers with explicit dynamic dependencies."""
from __future__ import annotations
from ..models import CapabilitySpec
from fastapi import HTTPException
from pathlib import Path
import hashlib
import json
import re


def create_handlers(*,
    get_file_store,
    hosting_call,
    hosting_get_host,
    is_retired_plugin,
    principal_from,
    get_resource_store,
    get_runtime,
    get_store,
    get_tool_store,
):
    def _plugin_deps_status(deps: list[str]) -> list[dict]:
        """检测插件声明的 Python 依赖是否已安装（按 pip 包名）。"""
        from importlib.metadata import PackageNotFoundError, distribution

        out: list[dict] = []
        for d in deps:
            try:
                distribution(d)
                out.append({"name": d, "installed": True})
            except PackageNotFoundError:
                out.append({"name": d, "installed": False})
        return out


    def _plugin_kind_of(plugin_id: str) -> str | None:
        if get_store().get(plugin_id) is not None:
            return "capability"
        if get_resource_store().get(plugin_id) is not None:
            return "resource"
        if get_tool_store().get(plugin_id) is not None:
            return "tool"
        return None


    def _apply_capability_patch(spec: CapabilitySpec, patch: dict) -> CapabilitySpec:
        """把 AI 解析的 spec 补丁应用到能力定义（等价前端 applyPatch）。patch 里缺省字段=不改。"""
        data = spec.model_dump()
        if patch.get("goal"):
            data["goal"] = str(patch["goal"])
        if patch.get("inputs"):
            data["inputs"] = [str(x) for x in patch["inputs"]]
        if patch.get("outputs"):
            data["outputs"] = [{"name": str(n), "key": str(n), "type": "text", "desc": "", "optional": False} for n in patch["outputs"]]
        steps: list = list((data.get("ability") or {}).get("steps", []))
        _empty_step = lambda n, d="": {"name": n, "desc": d, "rules": [], "resources": [], "output_format": "", "exception": "", "gate": "", "process_doc": ""}  # noqa: E731
        if patch.get("steps"):
            steps = [{"name": s.get("name", ""), "desc": s.get("desc", ""), "rules": list(s.get("rules") or []), "resources": [], "output_format": "", "exception": "", "gate": "", "process_doc": ""} for s in patch["steps"]]
        else:
            for s in patch.get("steps_add", []):
                steps.append(_empty_step(s.get("name", ""), s.get("desc", "")))
            for r in patch.get("rules_add", []):
                if not steps:
                    steps.append(_empty_step("步骤 1"))
                steps[0].setdefault("rules", []).append(str(r))
            for t in patch.get("refs_add", []):
                if not steps:
                    steps.append(_empty_step("步骤 1"))
                steps[0].setdefault("resources", []).append({"target": str(t), "tag": "know"})
        if steps:
            data.setdefault("ability", {})["steps"] = steps
        return CapabilitySpec(**data)


    def _analyze_feedback(cap_name: str, current_spec: CapabilitySpec, answer: str, description: str) -> dict:
        """AI 分析前台反馈的问题 → 能力修改建议（patch + summary + root_cause）。诊断不了 patch 留空。"""
        prompt = (
            f"你是能力修复助手。用户反馈能力「{cap_name}」有问题：\n"
            f"问题描述：{description}\n"
            f"回答内容（节选）：{answer[:1200]}\n\n"
            f"当前能力定义（目标/输入/步骤/规则）：{json.dumps(current_spec.model_dump(), ensure_ascii=False)[:3000]}\n\n"
            "请诊断问题根因，给出「能力定义」的修改建议（只改导致问题的目标/输入/步骤/规则），输出 JSON：\n"
            '{"patch": {"goal":"", "inputs":[], "outputs":[], "steps":[], "steps_add":[], "rules_add":[], "refs_add":[]}, '
            '"summary": "一句话修改摘要", "root_cause": "一句话根因"}。\n'
            "patch 只填导致问题的字段，其余留空；问题不足以判断根因时 patch 全空、root_cause 说明「信息不足，需人工确认」。\n"
            "只输出 JSON，不要其他文字。"
        )
        try:
            r = get_runtime().run_llm(prompt, timeout=90)
        except Exception:
            return {"patch": {}, "summary": "", "root_cause": "分析失败"}
        if not r.ok or not r.output:
            return {"patch": {}, "summary": "", "root_cause": "分析失败"}
        txt = (r.output or "").strip()
        txt = re.sub(r"```(?:json)?", "", txt).strip("` \n")
        m = re.search(r"\{.*\}", txt, re.DOTALL)
        if m:
            txt = m.group(0)
        try:
            data = json.loads(txt)
        except Exception:
            return {"patch": {}, "summary": "", "root_cause": "解析失败"}
        return data if isinstance(data, dict) else {"patch": {}, "summary": "", "root_cause": "解析失败"}


    def _tool_available(tool: dict) -> bool:
        """工具可用性判定（决定账 #50：统一走 resolve_usage 判定链，不各自判断 mount/status）。

    asset_id 用工具 id（uuid）：resolve_usage 的 _lookup_asset('tool') 按 tool_store.get(id) 查，front_key 查不到会 NOT_FOUND。
    """
        if is_retired_plugin(tool.get("front_key")):
            return False
        from ..asset_usage import resolve_usage
        tid = tool["id"]
        result = resolve_usage(
            principal=None,  # 列表筛选不绑定用户，只检查平台可用性
            asset_type="tool", asset_id=tid, scene="chat",
        )
        return result.available


    return {
        '_plugin_deps_status': _plugin_deps_status,
        '_plugin_kind_of': _plugin_kind_of,
        '_apply_capability_patch': _apply_capability_patch,
        '_analyze_feedback': _analyze_feedback,
        '_tool_available': _tool_available,
    }
