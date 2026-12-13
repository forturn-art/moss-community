"""会话指令与显式选择（CC-01–09）：纯函数，便于 pytest 直接覆盖（不触发 main 的重副作用）。

设计依据：`docs/02-设计/详细设计/会话指令与输入触发设计.md` §12–13；
`docs/04-开发/20260916-会话指令与能力调用-DSH实施交接.md` CC-02/05/06/08/09。
"""
from __future__ import annotations

import re

_COMMAND_TOKENS: list[tuple[str, str]] = [
    ("/关闭计划", "plan-off"),
    ("/计划", "plan-on"),
    ("/压缩", "compact"),
    ("/目标", "goal"),
    ("/改能力", "edit-capability"),
    ("/改规则", "edit-capability"),
]


def parse_command(msg: str) -> tuple[str | None, str]:
    """从消息解析手写会话指令（/计划 /关闭计划 /目标 /压缩）。仅完整 token（结束或后接空白）识别，普通前缀文本不误触发。"""
    m = (msg or "").strip()
    for token, cid in _COMMAND_TOKENS:
        if re.match(re.escape(token) + r"(?:\s|$)", m):
            return cid, m[len(token):].strip()
    return None, m


def should_auto_compact(total_msgs: int, compacted_count: int, history_rounds: int = 10, min_msgs: int = 12) -> bool:
    """自动压缩触发判定（纯函数）：会话消息数超出近期历史窗口(history_rounds×2)，
    且距上次压缩(compacted_count)又新增了至少 min_msgs 条消息，才值得再整理一次。

    不依赖 token 估算（中文 1 字≈1token 的粗算与真实注入上下文差距大，阈值不可靠），
    也避免「越过后每条消息都重复压缩」——压缩后回写 compacted_count=当前消息数，下次需再攒满 min_msgs 条。
    """
    window = max(2, int(history_rounds) * 2)
    return int(total_msgs) > window and (int(total_msgs) - int(compacted_count)) >= max(2, int(min_msgs))


def resolve_file_ids(file_ids: list[str], files, tenant: str, extract, max_chars: int = 20000,
                     on_file=None, can_access=None) -> tuple[str, list[dict]]:
    """按稳定 ID 解析本租户文件 → (附件正文块, 附件清单)。跨租户/不存在如实记 error，不臆测。

    on_file(done: int, total: int, name: str)：可选逐文件进度回调（决定账 #51 真进度条），
    每解析完一个文件调用一次，供流式端点回报真实识别进度。
    """
    blocks: list[str] = []
    attached: list[dict] = []
    total = len([f for f in (file_ids or []) if f])
    done = 0
    for fid in (file_ids or []):
        if not fid:
            continue
        rec = files.get(fid)
        if rec is not None and can_access is not None and not can_access(rec):
            rec = None  # Inaccessible references have the same public shape as missing files.
        name = rec.get("name", fid) if rec is not None else fid
        if rec is None:
            attached.append({"name": "文件", "format": "?", "chars": 0, "truncated": False, "error": "文件不存在"})
            done += 1
            if on_file:
                on_file(done, total, name)
            continue
        if rec.get("tenant") != tenant:
            # 不泄露外租户文件真实名称
            attached.append({"name": "文件", "format": "?", "chars": 0, "truncated": False, "error": "无权访问该文件"})
            done += 1
            if on_file:
                on_file(done, total, "文件")
            continue
        fmt = name.rsplit(".", 1)[-1].lower() if "." in name else (rec.get("type") or "?")
        extraction_result = extract(rec)
        text, err = extraction_result
        metadata = getattr(extraction_result, 'metadata', None)
        extraction = {'extraction':metadata} if isinstance(metadata, dict) else {}
        if err:
            attached.append({"file_id":fid, "name": name, "format": fmt, "chars": 0, "truncated": False, "error": err, **extraction})
            blocks.append(f"【附件：{name}；file_id={fid}】\n（平台未能抽取正文——{err}。请如实告知用户读不到该附件，不要臆测其内容。）")
            done += 1
            if on_file:
                on_file(done, total, name)
            continue
        truncated = len(text) > max_chars
        body = text[:max_chars]
        if truncated:
            body += f"\n……（正文过长，已截断，全文 {len(text)} 字）"
        attached.append({"file_id": fid, "name": name, "format": fmt, "chars": len(text), "truncated": truncated, "error": None, **extraction})
        blocks.append(f"【附件：{name}；file_id={fid}】\n{body}")
        done += 1
        if on_file:
            on_file(done, total, name)
    return ("\n\n".join(blocks), attached)


_PLACEHOLDERS = ("尚未提供", "未提供", "待补充", "待补", "暂无", "没有", "null", "none", "空", "缺少", "缺失", "无")
_FILE_HINTS = ("照片", "文件", "材料", "票据", "附件", "图片", "扫描", "证", "表", "单", "文档", "凭证", "报告",
               "票", "历", "卡", "诊断", "清单", "病历", "出院", "银行", "影像", "复印件")

_ATTACH_HEADER = re.compile(r"【附件：[^】]*】")


def _content_only(block: str) -> str:
    """去掉「【附件：文件名】」头，避免文件名冒充正文证据（R5-01：文件名不能独自证明）。"""
    return _ATTACH_HEADER.sub("", block or "")


# 文件类字段的同义关键词：真实票据（出院记录/结算表/发票）不一定带精确字段名，
# 按语义放宽（「发票」≈费用/金额/结算，「费用清单」≈清单/明细/药品/诊疗…），避免误判「缺材料」。
_FIELD_KEYWORDS: dict[str, tuple[str, ...]] = {
    "发票": ("发票", "票据", "收费", "结算", "费用", "金额", "总费用", "合计", "总计"),
    "费用清单": ("费用清单", "费用明细", "清单", "明细", "项目", "药品", "诊疗", "检查", "床位", "材料费"),
    "病历": ("病历", "出院记录", "住院记录", "入院记录", "诊断", "出院", "住院", "疾病"),
    "出院诊断": ("出院诊断", "诊断", "出院", "疾病", "入院"),
    "照片": ("照片", "图片", "影像", "扫描", "复印"),
    "身份证": ("身份证", "证件", "身份", "公民身份"),
    "银行卡": ("银行卡", "银行", "卡号", "账号", "开户"),
    "结算表": ("结算表", "结算单", "费用结算", "结算"),
    "费用凭证": ("凭证", "发票", "票据", "费用", "金额"),
}


def _field_in_content(field: str, content: str) -> bool:
    """字段名（按 /／、 拆分的任一部分）或其同义关键词出现在文件正文中即算相关证据。

    真实材料（出院记录/费用结算表）常不写精确字段名，只按精确词匹配会把「已提供」误判成「缺材料」，
    进而反复追问；按语义关键词放宽后，只要正文覆盖了该字段的含义（费用/诊断/结算…）即算已提供。
    """
    if not content:
        return False
    for part in re.split(r"[/／、]", field or ""):
        part = part.strip()
        if not part:
            continue
        if part in content:
            return True
        for kw in _FIELD_KEYWORDS.get(part, ()):
            if kw in content:
                return True
    return False


def _field_from_body(field: str, body: str) -> bool:
    """字段已提供 = 正文含「字段名 + 分隔符 + 非空且非占位值」，值边界停在标点（不吞后续句子）。仅字段名/占位值不算。"""
    if not body:
        return False
    m = re.search(re.escape(field) + r"[：:]\s*([^，。；、,.\s]+)", body)
    if not m:
        return False
    val = m.group(1).strip()
    if not val:
        return False
    if val in _PLACEHOLDERS:  # 精确匹配，不做子串黑名单（「张无忌」含『无』不误判）
        return False
    return True


def gate_inputs(inputs: list[str], body: str, file_evidence_text: str, readable_file_names: list[str], provided: list[str]) -> tuple[list[str], list[str]]:
    """按能力输入定义逐项确认（CC-03 / R5-01）。返回 (已提供字段名列表, 仍缺字段名列表)。

    文本字段：仅「字段:非占位值」算已提供。文件类字段：需实际可读文件（正文含字段名，
    不含文件名头）或「字段:值」且确有可读文件；纯文本文件名、文件名提及、文件数量均不能
    单独证明齐全。无必需输入时直接返回 (provided, [])。
    """
    req = list(inputs or [])
    if not req:
        return list(provided), []
    new_provided = [f for f in req if f in (provided or [])]
    content_only = _content_only(file_evidence_text)
    for f in req:
        if f in new_provided:
            continue
        if any(h in f for h in _FILE_HINTS):
            # 文件类字段：内容证据（不含文件名头）或「字段:值」+ 确有可读文件
            if (readable_file_names and _field_in_content(f, content_only)) or (_field_from_body(f, body) and readable_file_names):
                new_provided.append(f)
        else:
            if _field_from_body(f, body):
                new_provided.append(f)
    missing = [f for f in req if f not in new_provided]
    return new_provided, missing


def find_capability(cap_id: str, account: dict | None, store, mount_chat=("chat", "both")):
    """显式能力校验（CC-02 / R2-07）：存在 + 未归档 + 未到期 + 上架 + 有正式版本 + 挂对话 + 账号权限。不通过返回 None。"""
    cap = store.get(cap_id)
    if cap is None or getattr(cap, "archived", False) or cap.active_version_no <= 0:
        return None
    if getattr(cap, "status", "active") == "offline":  # 到期/归档/未挂载的统一派生状态
        return None
    if cap.mount not in mount_chat:
        return None
    if account is not None:
        perms = set(account.get("permissions") or [])
        # Ben 2026-10-06：租户管理权与业务使用权分开，业务仍需组织授权。
        if "platform:admin" not in perms:
            org_caps = account.get("org_capabilities") or []
            if cap_id not in org_caps:
                return None
    return cap


def find_resource(res_id: str, account: dict | None, resource_store, mount_chat=("chat", "both")):
    """显式资源校验（CC-08 / R2-07）：存在 + 未归档 + 未到期 + 上架 + 有正式版本 + 挂对话 + 账号权限。"""
    from .hosting import catalog_excluded_plugin_ids
    res = resource_store.get(res_id)
    if res is None or getattr(res, "archived", False) or res.active_version_no <= 0:
        return None
    if res.plugin in catalog_excluded_plugin_ids():
        return None
    if getattr(res, "status", "active") == "offline":
        return None
    if res.mount not in mount_chat:
        return None
    if account is not None:
        perms = set(account.get("permissions") or [])
        if "resource:query" not in perms and "platform:admin" not in perms:
            return None
    return res
