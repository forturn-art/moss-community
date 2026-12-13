"""Conversation context: equivalent handlers with explicit dynamic dependencies."""
from __future__ import annotations
from ..hosting import current_resource_rows
from ..models import Capability
from ..models import Resource
import json


def create_handlers(*,
    get_GREETING_WORDS,
    get_INCOMPLETE_HINTS,
    get_MISSING_HINTS,
    get_MOUNT_CHAT,
    get_NEGATIVE_HINTS,
    _resolve_file_ids_raw,
    _system_principal,
    get_conv_store,
    find_capability,
    find_resource,
    parse_command,
    get_resource_store,
    get_runtime,
    get_store,
):
    def _attach_suffix(block: str) -> str:
        """能力/资源调用时把附件正文再带上一次：模型给的 query 是转述，不能保证含原文。"""
        return f"\n\n{block}" if block else ""


    def _formal_caps() -> list[tuple[str, str]]:
        return [(c.id, c.name) for c in get_store().list_all() if c.active_version_no > 0]


    def _formal_res() -> list[tuple[str, str]]:
        return [(r.id, r.name) for r in current_resource_rows(get_resource_store().list_all()) if r.active_version_no > 0]


    def _parse_command(msg: str) -> tuple[str | None, str]:
        return parse_command(msg)


    def _resolve_file_ids(file_ids: list[str], files, tenant: str, force_ocr_pdf: bool = False, on_file=None, lazy_pdf: bool = False, principal=None, max_chars_per_file=None, *, file_access=None, cancel_event=None, deadline=None, lazy_images=False) -> tuple[str, list[dict]]:
        """按稳定 ID 解析本租户文件（复用纯函数，绑定 attachments._extract / MAX_CHARS_PER_FILE）。

    force_ocr_pdf：异地报销关闭「支持 Word 和混排 PDF 直读」时置 True（决定账 #39），
    PDF 一律逐页 OCR，不信第三方文字层。
    on_file：可选逐文件进度回调（决定账 #51 真进度条），透传给 resolve_file_ids。
    """
        from ..attachments import MAX_CHARS_PER_FILE, _extract, OwnedAttachmentReader
        reader=OwnedAttachmentReader(principal,file_access=file_access,cancel_event=cancel_event,deadline=deadline)
        limit = MAX_CHARS_PER_FILE if max_chars_per_file is None else max_chars_per_file
        if type(limit) is not int or not 1 <= limit <= 256000:
            raise ValueError('attachment_read_limit_invalid')
        if principal.tenant_id != tenant:
            raise PermissionError('attachment_principal_mismatch')
        def extract_current(rec):
            return _extract(rec,mode='recognize' if force_ocr_pdf else 'auto',principal=principal,file_access=reader.service,cancel_event=cancel_event,deadline=deadline)
        extract=extract_current
        if (lazy_pdf and not force_ocr_pdf) or lazy_images:
            def extract_reference(rec):
                name=str(rec.get('name') or '').lower()
                if lazy_images and name.endswith(('.png','.jpg','.jpeg','.webp')):
                    reader.verify(rec)
                    return '已选原图将在本轮按模型图片许可读取；此处不重复OCR。',None
                if lazy_pdf and not force_ocr_pdf and name.endswith('.pdf'):
                    reader.verify(rec)
                    return 'PDF正文尚未读取，请使用read_office按页读取或search_file分批检索。',None
                return extract_current(rec)
            extract=extract_reference
        result=_resolve_file_ids_raw(file_ids,reader,tenant,extract,limit,on_file=on_file)
        reader.verify_all()
        block,attached=result
        for fid,metadata in zip([fid for fid in file_ids or [] if fid],attached):
            rec=reader.observed.get(fid)
            if rec is not None:metadata.update(file_id=fid,version=rec['version'],sha256=rec['sha256'])
        return block,attached


    def _collect_image_paths(file_ids,files,tenant,*,principal=None,stack=None,file_access=None,cancel_event=None,deadline=None):
        from ..attachments import OwnedAttachmentReader,IMAGE_FORMATS
        reader=OwnedAttachmentReader(principal,file_access=file_access,cancel_event=cancel_event,deadline=deadline)
        if reader.principal.tenant_id!=tenant:raise PermissionError('attachment_principal_mismatch')
        return reader.collect_paths(file_ids,IMAGE_FORMATS,stack)


    def _find_capability(cap_id: str, account: dict) -> Capability | None:
        return find_capability(cap_id, account, get_store(), get_MOUNT_CHAT())


    def _find_resource(res_id: str, account: dict) -> Resource | None:
        return find_resource(res_id, account, get_resource_store(), get_MOUNT_CHAT())


    def _compact_conversation(cid: str, tenant: str, account: dict | None = None) -> str | None:
        from ..conversation_checkpoint import compact
        if not account or account.get('tenant_id')!=tenant:
            return None
        return compact(get_conv_store(),get_runtime(),cid,account)


    def _is_greeting(msg: str) -> bool:
        return any(w in msg.lower() for w in get_GREETING_WORDS())


    def _clean_conclusion(answer: str) -> str:
        """从 DSH 输出剥离「思考过程」，只留「结论」（§22.3：结论 + 证据链，比原始对话更重要）。"""
        if not answer:
            return ""
        if "## 结论" in answer:
            return answer.split("## 结论", 1)[1].strip()
        return answer.strip()


    def _formal_calibers() -> list[dict]:
        """Compatibility response for the shared collective-memory consumer."""
        from ..hosting import call_interface
        try:
            response = call_interface(
                "caliber-library.invoke.v1", "invoke", {"action": "list", "status": "formal"},
                _system_principal(), resource_store=get_resource_store())
            if not response or not response.get("ok"):
                return []
            return (response.get("result") or {}).get("items") or []
        except Exception:
            return []








    def _is_incomplete(answer: str) -> bool:
        """判断 DSH 返回的是否为「中间状态」而非最终结论（短文本且含过程性叙述）。"""
        return len(answer) < 300 and any(h in answer for h in get_INCOMPLETE_HINTS())


    def _is_missing_query(answer: str) -> bool:
        """能力执行结果是否在「追问缺数据」（如「还缺发票」「无法计算：缺目录定价」）而非最终结论。"""
        return len(answer) < 800 and any(h in answer for h in get_MISSING_HINTS())










    def _is_negative(msg: str) -> bool:
        """对话控制插件「情绪感知」：含负面情绪词 → 判定为负面（回复前安抚）。"""
        return any(h in msg for h in get_NEGATIVE_HINTS())


    def _last_user_question(history: list[dict] | None) -> str | None:
        """上一条用户问句（供「反馈轮按你指的资源重查上一句」用）。

    过去这里还会跳过「反馈轮/元问题轮」（靠短语表判定），短语表已删——判据改由意图识别给出。
    """
        for m in reversed(history or []):
            if m.get("role") != "user":
                continue
            c = (m.get("content") or "").strip()
            if c:
                return c
        return None


    def _ndjson(obj: dict) -> str:
        return json.dumps(obj, ensure_ascii=False) + "\n"


    def _heal_stale_thinking(convs: list[dict], stale_seconds: int = 30) -> None:
        """自愈：会话卡在 thinking（请求中断 / 客户端断开 / 后端重载）超过阈值 → 标记 done。

    决定账 #58：阈值从 180s 降至 30s，减少用户看到「处理中」残留的概率。
    agent 单次超时 90s，流式响应间隔通常 <5s，30s 无更新即为中断残留。
    """
        from datetime import datetime, timezone
        now = datetime.now(timezone.utc)
        for c in convs:
            if c.get("status") != "thinking":
                continue
            try:
                upd = datetime.fromisoformat(c["updated_at"])
                if upd.tzinfo is None:
                    upd = upd.replace(tzinfo=timezone.utc)
            except Exception:
                continue
            if (now - upd).total_seconds() > stale_seconds:
                get_conv_store().touch(c["id"], "done")
                c["status"] = "done"


    def _own_conversation(cid: str, acct: dict) -> dict | None:
        """仅取可信租户及明确本人owner会话；未知归属与越权均返回 None。"""
        conv = get_conv_store().get(cid)
        if conv is None or conv.get("tenant") != acct["tenant_id"] or (not conv.get("owner_account_id") or conv["owner_account_id"] != acct["account_id"]):
            return None
        return conv


    return {
        '_attach_suffix': _attach_suffix,
        '_formal_caps': _formal_caps,
        '_formal_res': _formal_res,
        '_parse_command': _parse_command,
        '_resolve_file_ids': _resolve_file_ids,
        '_collect_image_paths': _collect_image_paths,
        '_find_capability': _find_capability,
        '_find_resource': _find_resource,
        '_compact_conversation': _compact_conversation,
        '_is_greeting': _is_greeting,
        '_clean_conclusion': _clean_conclusion,
        '_formal_calibers': _formal_calibers,
        '_is_incomplete': _is_incomplete,
        '_is_missing_query': _is_missing_query,
        '_is_negative': _is_negative,
        '_last_user_question': _last_user_question,
        '_ndjson': _ndjson,
        '_heal_stale_thinking': _heal_stale_thinking,
        '_own_conversation': _own_conversation,
    }
