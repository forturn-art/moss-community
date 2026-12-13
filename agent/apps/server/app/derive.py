"""能力演算（§25）：发布前对新版本做 差异对比 / 历史回放指标 / 前台实例冲突检测。

派生自架构基线 §25（演算：历史数据回放/新旧差异/指标变化/异常抽样/人工复核/升级证据）。
纯函数，不触 DSH runtime，便于单测。
"""
from __future__ import annotations

from .models import CapabilitySpec, Conflict, RunRecord


def _output_names(spec: CapabilitySpec) -> list[str]:
    # 注意：CapabilitySpec.outputs 是 OutputList（按名迭代兼容旧代码），此处用索引取 OutputField
    outs = spec.outputs or []
    return [outs[i].name for i in range(len(outs))]


def _step_names(spec: CapabilitySpec) -> list[str]:
    return [s.name for s in (spec.ability.steps if spec.ability else [])]


def _step_rules(spec: CapabilitySpec) -> list[str]:
    out: list[str] = []
    for s in (spec.ability.steps if spec.ability else []):
        out.extend(s.rules or [])
    return out


def spec_diff(old: CapabilitySpec | None, new: CapabilitySpec) -> list[dict]:
    """新旧版本逐字段差异（§25 新旧差异）。首次发布（无旧版）记为单条。"""
    if old is None:
        return [{"field": "首次发布", "old": "", "new": new.goal or ""}]
    diffs: list[dict] = []
    if old.goal != new.goal:
        diffs.append({"field": "目标", "old": old.goal or "", "new": new.goal or ""})
    if old.inputs != new.inputs:
        diffs.append({"field": "输入", "old": "、".join(old.inputs or []), "new": "、".join(new.inputs or [])})
    if _output_names(old) != _output_names(new):
        diffs.append({"field": "输出", "old": "、".join(_output_names(old)), "new": "、".join(_output_names(new))})
    if _step_names(old) != _step_names(new):
        diffs.append({"field": "处理步骤", "old": " → ".join(_step_names(old)), "new": " → ".join(_step_names(new))})
    if _step_rules(old) != _step_rules(new):
        diffs.append({"field": "规则", "old": "、".join(_step_rules(old)), "new": "、".join(_step_rules(new))})
    old_refs = [r.target for r in (old.refs or [])]
    new_refs = [r.target for r in (new.refs or [])]
    if old_refs != new_refs:
        diffs.append({"field": "引用资源", "old": "、".join(old_refs), "new": "、".join(new_refs)})
    return diffs


def compute_metrics(old: CapabilitySpec | None, new: CapabilitySpec, runs: list[RunRecord]) -> dict:
    """历史回放指标（§25 指标变化）：run_record 运行事实 + 新旧结构对比。"""
    def counts(spec: CapabilitySpec | None) -> dict:
        if spec is None:
            return {"steps": 0, "rules": 0, "outputs": 0, "inputs": 0}
        steps = spec.ability.steps if spec.ability else []
        return {
            "steps": len(steps),
            "rules": sum(len(s.rules or []) for s in steps),
            "outputs": len(spec.outputs or []),
            "inputs": len(spec.inputs or []),
        }

    before = counts(old)
    after = counts(new)
    return {
        "runs": len(runs),
        "last_run_at": runs[0].created_at if runs else None,
        "steps": {"before": before["steps"], "after": after["steps"]},
        "rules": {"before": before["rules"], "after": after["rules"]},
        "outputs": {"before": before["outputs"], "after": after["outputs"]},
        "inputs": {"before": before["inputs"], "after": after["inputs"]},
    }


def compute_conflicts(capability_id: str, version_no: int, new_spec: CapabilitySpec, instances: list) -> list[Conflict]:
    """冲突检测（§25 冲突列明）：新版本 vs 各前台实例 local_spec。"""
    conflicts: list[Conflict] = []
    for inst in instances:
        diffs = spec_diff(inst.local_spec, new_spec)
        if diffs:
            conflicts.append(
                Conflict(
                    capability_id=capability_id,
                    version_no=version_no,
                    instance_id=inst.id,
                    diffs=diffs,
                )
            )
    return conflicts
