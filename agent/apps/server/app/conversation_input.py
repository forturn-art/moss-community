"""Visible typo correction and focused clarification for conversation turns."""
import re

TOOLS = [
    {"type": "function", "function": {"name": "correct_input", "description": "仅记录以下安全短词纠正：参包→参保、报消→报销、正策→政策、规责→规则、口经→口径、数剧→数据、政侧→政策、保消→报销。每项before/after只填唯一出现的短词，最多12字，不提交整句。其他错字不调用；只有影响结论且不能从上下文确定时用ask_user。保留原话，不改金额、日期、编号、人名、机构或政策范围。",
     "parameters": {"type": "object", "properties": {"corrections": {"type": "array", "items": {"type": "object", "properties": {"before": {"type": "string"}, "after": {"type": "string"}}, "required": ["before", "after"]}}, "reason": {"type": "string"}}, "required": ["corrections", "reason"]}}},
    {"type": "function", "function": {"name": "ask_user", "description": "需求模糊或存在会改变结论的关键条件时暂停询问。在一张询问卡中集中问1–3个影响方向的关键缺口，复用已有答案，不逐个反复追问。开放写作优先确认用途/受众；已清楚直接做，低影响细节自主决定。仅单个决策可提供2–3个互斥选项，多项缺口用简短编号并允许自由回答，不替用户选择；停止依赖答案的执行，收到回复后继续。",
     "parameters": {"type": "object", "properties": {"question": {"type": "string"}, "options": {"type": "array", "items": {"type": "string"}, "minItems": 2, "maxItems": 3}, "reason": {"type": "string"}}, "required": ["question", "reason"]}}},
]


def correct(text, arguments):
    edits = arguments.get("corrections")
    if not isinstance(edits, list) or not 1 <= len(edits) <= 5:
        return {"ok": False, "error": "provide_1_to_5_typo_corrections"}
    # Conservative initial vocabulary. Ambiguous/new corrections are questions, not silent edits.
    safe_pairs = {("参包", "参保"), ("报消", "报销"), ("正策", "政策"), ("规责", "规则"),
                  ("口经", "口径"), ("数剧", "数据"), ("政侧", "政策"), ("保消", "报销")}
    revised = text
    for edit in edits:
        if not isinstance(edit, dict):
            return {"ok": False, "error": "invalid_correction"}
        before, after = edit.get("before"), edit.get("after")
        if not isinstance(before, str) or not isinstance(after, str) or not before or not after or len(before) > 12 or len(after) > 12 or revised.count(before) != 1:
            return {"ok": False, "error": "correction_must_identify_one_short_span"}
        # Numbers, identifiers, dates, polarity and extent are never silently rewritten.
        sensitive = r"[0-9０-９A-Za-z一二三四五六七八九十百千万亿年月日%％]|不|无|未|仅|只|全部|部分|以上|以下|之前|之后"
        if re.search(sensitive, before + after):
            return {"ok": False, "error": "material_change_requires_ask_user"}
        if (before, after) not in safe_pairs:
            return {"ok": False, "error": "uncertain_correction_requires_ask_user"}
        revised = revised.replace(before, after, 1)
    return {"ok": True, "original": text, "interpreted": revised, "reason": str(arguments.get("reason") or "明显错字纠正")[:300]}


def question(arguments):
    text = arguments.get("question")
    options = arguments.get("options") or []
    if not isinstance(text, str) or not text.strip() or len(text) > 500:
        return {"ok": False, "error": "one_short_question_required"}
    if not isinstance(options, list) or (options and not 2 <= len(options) <= 3) or any(not isinstance(v, str) or not v.strip() or len(v) > 150 for v in options) or len(set(options)) != len(options):
        return {"ok": False, "error": "provide_2_or_3_distinct_options_or_none"}
    return {"ok": True, "needs_input": True, "question": text.strip(), "options": options,
            "reason": str(arguments.get("reason") or "需要确认关键条件")[:300]}
