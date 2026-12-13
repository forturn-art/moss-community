"""Capability execution: equivalent handlers with explicit dynamic dependencies."""
from __future__ import annotations
from ..api.request_models import RunRequest
from ..api.request_models import _TaskCancelled
from ..models import CapabilitySpec
from ..models import RunRecord
from fastapi import Depends
from fastapi import HTTPException
import json
import re
import time


def create_handlers(*,
    _data_answer,
    _call__extract_output_values,
    _is_incomplete,
    _is_missing_query,
    _ndjson,
    _parse_data_sql_block,
    _run_data_sql,
    _call__spec_outputs,
    _style_instruction,
    get_audit_store,
    get_chat_log_store,
    compose_task,
    get_conv_store,
    get_data_catalog,
    get_dialogue_store,
    effective_config,
    get_current_account,
    hosting_call_capability,
    principal_from,
    resolve_resources,
    get_resource_store,
    get_runtime,
    get_store,
):
    def _check_cancel(cancel_event):
        if cancel_event is not None and cancel_event.is_set():
            raise _TaskCancelled()

    def _require_bound_execution(spec):
        # A display format is not an execution binding. Provider eligibility is
        # read only from the host's validated registration, never the resource's
        # name or a request-supplied manifest.
        from collections.abc import Mapping
        from ..runtime import _find_resource
        from ..hosting import get_host
        formats = [step.output_format for step in spec.ability.steps if step.output_format]
        unbound = bool(formats and formats[-1].lower() in ("xlsx", "excel", "xls"))
        if not unbound:
            for ref in spec.refs:
                if ref.kind != "resource":
                    continue
                active, _ = _find_resource(get_resource_store(), ref.target)
                try:
                    manifest = get_host().manifests.get(active[1].plugin) if active is not None else None
                    metadata = manifest.metadata if manifest is not None else None
                    mode = manifest.interface_mode if manifest is not None else None
                    actions = metadata.get("actions") if isinstance(metadata, Mapping) else None
                    executable = (isinstance(metadata, Mapping)
                        and metadata.get("deprecated") is not True
                        and mode in ("query", "invoke")
                        and (actions is None or isinstance(actions, list) and bool(actions)
                             and all(isinstance(action, str) and bool(action.strip()) for action in actions)))
                except Exception:
                    executable = False
                if not executable:
                    unbound = True
                    break
        if unbound:
            raise HTTPException(status_code=409, detail="旧执行方式尚未绑定，请核实执行提供方")

    def _output_attachment(principal, tenant, cancel_event):
        # No file writer remains. Preserve the original successful-output gates.
        _check_cancel(cancel_event)
        owner = getattr(principal, "account_id", "")
        if not owner or getattr(principal, "tenant_id", "") != tenant:
            raise HTTPException(status_code=403, detail="可信附件归属身份缺失")
        _check_cancel(cancel_event)
        return None

    def _spec_outputs(spec: CapabilitySpec) -> list:
        """取能力原始输出字段（OutputField 对象）。OutputList.__iter__ 为兼容旧代码返回 name 字符串，这里用切片绕过。"""
        return spec.outputs[:] if spec.outputs else []


    def _extract_output_values(spec: CapabilitySpec, answer: str, payload: dict, *, principal=None, cancel_event=None) -> dict:
        """从能力输出的原始答案中按输出定义抽取字段值（最小增量：能力侧交付契约）。

    输出定义的顺序/名称/说明/类型决定渲染；这里只做「把答案映射回字段」，
    不生成统一模板、不按能力 ID 硬编码字段名。模型失败或非法结果明确失败，
    不把抽取失败伪装成空字段成功；没有输出定义时不调用抽取模型。
    """
        outputs = _call__spec_outputs(spec)
        if not outputs or not (answer or "").strip():
            return {}
        fields = [{"key": o.key or o.name, "name": o.name, "desc": o.desc or "", "optional": o.optional} for o in outputs]
        prompt = (
            "你是数字员工平台的能力输出结构化抽取器。根据「能力输出定义」和「实际答案」，"
            "把答案中对应每个字段的值抽出来，输出一个 JSON 对象（键=字段的 key，值=该字段的文本内容）。\n\n"
            f"【能力输出定义】{json.dumps(fields, ensure_ascii=False)}\n"
            f"【实际答案】{answer[:4000]}\n\n"
            "规则：只输出 JSON 对象，不要任何解释；答案中没有对应内容的字段就不要出现在 JSON 里；"
            "0/false/空字符串是有效值要照实写；不要把思考过程写进字段值。"
        )
        try:
            r = get_runtime().run_llm(prompt, timeout=60,
                tenant=getattr(principal, "tenant_id", ""), account=getattr(principal, "account_id", ""),
                cancel_event=cancel_event)
        except Exception as exc:
            raise RuntimeError("capability_output_extraction_failed") from exc
        if cancel_event is not None and cancel_event.is_set():
            raise _TaskCancelled()
        if not r.ok or not r.output:
            raise RuntimeError(f"capability_output_extraction_failed: {r.error or 'no_result'}")
        txt = (r.output or "").strip()
        m = re.search(r"\{.*\}", txt, re.DOTALL)
        if m:
            txt = m.group(0)
        try:
            vals = json.loads(txt)
        except Exception as exc:
            raise RuntimeError("capability_output_extraction_invalid") from exc
        if not isinstance(vals, dict):
            raise RuntimeError("capability_output_extraction_invalid")
        return {str(k): v for k, v in vals.items()}












    def _run_capability(cap_id: str, payload: dict, tenant: str = "default", key_requirement: str = "", cancel_event=None, principal=None) -> RunRecord:
        """运行线（§5.1）：以正式版本执行能力。先解析引用资源，再跑 DSH，落运行事实。

    成果 = 能力定义的输出（结构化值 + 定义快照）+ 原始答案 + 资源结果。
    快照记录执行时能力版本，当前能力修改不改写历史。
    key_requirement 通过可信执行上下文注入（compose_task 的「关键要求」段），不伪造能力输入字段。
    """
        # 决定账 #52 任务2：归属以可信 principal 为准，请求/调用方传的 tenant 不能覆盖可信上下文（B03）
        if principal is not None:
            p_tenant = getattr(principal, "tenant_id", None)
            if isinstance(p_tenant, str) and p_tenant:
                tenant = p_tenant
        active = get_store().active_spec(cap_id)
        if active is None:
            raise HTTPException(status_code=409, detail="能力无正式版本，无法运行")
        version_no, spec = active
        _check_cancel(cancel_event)
        _require_bound_execution(spec)
        cap = get_store().get(cap_id)
        minor_no = cap.active_minor_no if cap else 0
        cap_name = cap.name if cap else ""
        resource_results = resolve_resources(spec, get_resource_store(), payload, principal)
        three_results = []
        result = get_runtime().run_capability(
            spec, payload, resource_results,
            style=_style_instruction(payload.get("query", ""), tenant),
            key_requirement=key_requirement,
            cancel_event=cancel_event,
            three_results=three_results,
            tenant=tenant,
            account=getattr(principal, "account_id", ""),
        )
        if cancel_event is not None and cancel_event.is_set():
            raise _TaskCancelled()
        if not result.ok:
            raise HTTPException(status_code=502, detail=f"DSH 运行失败：{result.error or '无输出'}")
        answer = result.output
        # 数据查询：模型输出的 [DATA_SQL] → 执行 → 二次解读（能力引用数据库查询时）
        _sql, _clean = _parse_data_sql_block(answer)
        if _sql:
            _data_res = _run_data_sql(_sql)
            answer = _data_answer(payload.get("query", ""), _sql, _data_res, tenant, schema_context=get_data_catalog()) or _clean
        from ..output_file import parse_table  # noqa: PLC0415

        output = {
            "goal": spec.goal,
            "capability_name": cap_name,
            "version_no": version_no,
            "minor_no": minor_no,
            # 输出定义快照（含稳定 key）：渲染与历史匹配都读它，不读当前能力
            "outputs": [{"key": o.key or o.name, "name": o.name, "type": o.type, "desc": o.desc, "optional": o.optional} for o in _call__spec_outputs(spec)],
            # 结构化字段值（key → value）：来自抽取，失败为空
            "values": _call__extract_output_values(spec, answer, payload, principal=principal, cancel_event=cancel_event),
            "answer": answer,
            # 通用表格；专业业务由声明提供方负责，不根据答案猜业务
            "table": parse_table(answer),
            "attachment": _output_attachment(principal, tenant, cancel_event),
            "resources": resource_results,
            "runtime": "capability-execution",
        }
        owner = principal.account_id
        get_audit_store().record("运行能力", tenant, cap_id, tenant, account=owner)
        return get_store().record_run(cap_id, version_no, payload, output, tenant, owner_account_id=owner)


    def run_capability(cap_id: str, req: RunRequest, acct: dict = Depends(get_current_account)):
        """运行能力（手动）。tenant 由可信账号决定，请求中的 tenant 不决定归属（B03）。"""
        from ..business_access import require_asset_grant
        require_asset_grant(acct, cap_id)
        return hosting_call_capability(cap_id, req.input, principal_from(acct), acct["tenant_id"])


    def list_runs(cap_id: str, acct: dict = Depends(get_current_account)):
        """本租户活动，详情仅对运行人本人开放。"""
        if get_store().get(cap_id) is None:
            raise HTTPException(status_code=404, detail="能力不存在")
        return get_store().run_history_for_viewer(cap_id, tenant=acct["tenant_id"], viewer_account_id=acct["account_id"])


    def _stream_capability(cap_id: str, query: str, tenant: str, conversation_id: str | None = None, intent_kind: str = "task", history: list[dict] | None = None, recalled: str = "", image_paths: list[str] | None = None, principal=None, cancel_event=None):
        """流式执行能力：边跑边产出 NDJSON 事件，结束后落运行事实 + 会话消息 + 对话日志。

    history：对话控制插件「上下文记忆」注入的会话历史（理解指代/追问）。
    """
        active = get_store().active_spec(cap_id)
        if active is None:
            yield _ndjson({"type": "answer", "text": "能力无正式版本，无法运行"})
            if conversation_id:
                get_conv_store().add_message(conversation_id, "assistant", "能力无正式版本，无法运行")
                get_conv_store().touch(conversation_id, "done")
            return
        version_no, spec = active
        _check_cancel(cancel_event)
        _require_bound_execution(spec)
        if principal is not None:
            tenant = getattr(principal, "tenant_id", "") or tenant
        # R2-04：执行开始即冻结能力 ID / major / minor 快照；运行中发布新版不得改动本次记录版本
        cap = get_store().get(cap_id)
        cap_name = cap.name if cap else ""
        minor_no = cap.active_minor_no if cap else 0
        # 执行中进度：把「能力执行」的后端可控阶段逐步发成轨迹步（每步耗时 + 完成打对号），
        # 避免「能力运行是慢路径」时一片空白假死。轨迹步事件由前端 trajectory_step 渲染。
        def _step(key: str, label: str, state: str, elapsed: float = 0) -> str:
            return _ndjson({"type": "trajectory_step", "key": key, "label": label, "state": state, "elapsed": round(elapsed, 2)})

        _total_start = time.monotonic()
        yield _ndjson({"type": "status", "text": "正在检索资源…"})
        _t0 = time.monotonic()
        resource_results = resolve_resources(spec, get_resource_store(), {"query": query}, principal)
        yield _step("resources", "检索资源", "done", time.monotonic() - _t0)
        three_results: list[dict] = []
        # 先发「工具调用」（资源检索在能力执行前已发生，DSH 式顺序：工具调用 → 思考 → 结论）
        yield _ndjson({"type": "resources", "resources": resource_results})
        # 对话控制插件「资源检索」：每条资源注入的最大命中条数
        retrieval_cfg = effective_config("retrieval", get_dialogue_store().get_for_tenant("retrieval", tenant))
        top_k = max(1, int(retrieval_cfg.get("top_k", 5)))
        reasoning = ""
        error_text = ""
        elapsed = 0.0
        task = compose_task(spec, {"query": query}, resource_results, history, top_k, style=_style_instruction(query, tenant), three_results=three_results, recalled=recalled)
        yield _ndjson({"type": "status", "text": "正在执行能力…"})
        yield _step("execute", "执行能力", "running", 0)
        chunks: list[str] = []
        start = time.monotonic()
        for chunk in get_runtime().run_stream(task, tenant=tenant):
            _check_cancel(cancel_event)
            if isinstance(chunk, tuple):
                kind, text = chunk
                if kind == "__reasoning_delta__":
                    reasoning += text
                    yield _ndjson({"type": "reasoning_delta", "text": text})
                elif kind == "__reasoning__":
                    reasoning = text
                    yield _ndjson({"type": "reasoning", "text": text})
                elif kind == "__error__":
                    error_text = text
                    yield _ndjson({"type": "turn_error", "text": text})
                elif kind == "__timeout__":
                    error_text = text
                    yield _ndjson({"type": "turn_error", "text": text})
            else:
                chunks.append(chunk)
                if chunk.strip():
                    yield _ndjson({"type": "chunk", "text": chunk})
        elapsed = round(time.monotonic() - start, 1)
        yield _step("execute", "执行能力", "done", elapsed)
        answer = "".join(chunks).strip()
        if error_text:
            answer = ""
        elif _is_missing_query(answer):
            # 能力自然追问缺数据（如「还缺发票」「无法计算：缺目录定价」）：不是错误，保留自然话术，
            # 并记录待补状态——用户下一句补充时带着已收集输入续接，由 LLM 自然判断，不再机械重复。
            if conversation_id:
                get_conv_store().set_pending(conversation_id, {
                    "capability_id": cap_id, "version_no": version_no, "minor_no": minor_no,
                    "provided": [], "collected_text": query, "file_ids": [],
                })
        elif _is_incomplete(answer):
            answer = "任务处理尚未完成（运行底座返回了中间状态）。请稍后重试，或把问题拆小再问。"
        else:
            # 数据查询：模型输出的 [DATA_SQL] → 执行 → 二次解读（能力引用数据库查询时）
            _sql, _clean = _parse_data_sql_block(answer)
            if _sql:
                _data_res = _run_data_sql(_sql)
                answer = _data_answer(query, _sql, _data_res, tenant, schema_context=get_data_catalog(), history=history) or _clean
        # 结构化成果（与 _run_capability 一致：输出定义快照 + 字段值 + 原始答案 + 版本快照），对话/自动化共用 CapabilityOutput
        from ..output_file import parse_table  # noqa: PLC0415

        _table = parse_table(answer)
        output = {
            "goal": spec.goal,
            "capability_name": cap_name,
            "capability_id": cap_id,
            "version_no": version_no,
            "minor_no": minor_no,
            "outputs": [{"key": o.key or o.name, "name": o.name, "type": o.type, "desc": o.desc, "optional": o.optional} for o in _call__spec_outputs(spec)],
            "values": _call__extract_output_values(spec, answer, {"query": query}, principal=principal, cancel_event=cancel_event),
            "answer": answer,
            # 通用表格；不根据答案猜业务
            "table": _table,
            "attachment": _output_attachment(principal, tenant, cancel_event),
            "resources": resource_results,
            "runtime": "capability-execution",
        }
        if error_text:
            output["error"] = error_text
        # DSH 约定：reasoning（stderr）是推理过程、answer（stdout）是结论；拼成「## 思考过程 + 结论」供前端折叠展示
        if error_text:
            full_answer = f"## 思考过程\n\n{reasoning}\n\n## 结论\n\n[运行失败] {error_text}" if reasoning else f"[运行失败] {error_text}"
        else:
            full_answer = f"## 思考过程\n\n{reasoning}\n\n## 结论\n\n{answer}" if reasoning else answer
        yield _ndjson({"type": "trajectory", "elapsed": round(time.monotonic() - _total_start, 1), "steps": []})
        yield _ndjson({"type": "output", "output": output})
        owner = principal.account_id
        get_audit_store().record("运行能力", tenant, cap_id, tenant, account=owner)
        get_store().record_run(cap_id, version_no, {"query": query}, output, tenant, owner_account_id=owner)
        get_chat_log_store().record(
            conversation_id, query, "task", intent=intent_kind, capability_id=cap_id,
            answer=full_answer, duration_ms=int(elapsed * 1000), tenant=tenant,
        )
        if conversation_id:
            get_conv_store().add_message(conversation_id, "assistant", full_answer, json.dumps(output, ensure_ascii=False))
            get_conv_store().touch(conversation_id, "done")


    return {
        '_spec_outputs': _spec_outputs,
        '_extract_output_values': _extract_output_values,
        '_run_capability': _run_capability,
        'run_capability': run_capability,
        'list_runs': list_runs,
        '_stream_capability': _stream_capability,
    }
