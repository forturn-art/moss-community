"""Conversation style: equivalent handlers with explicit dynamic dependencies."""
from __future__ import annotations
import json


def create_handlers(*,
    get_STYLE_HINTS,
    get_STYLE_PROFILE_PATH,
    _call__learn_style,
    _call__style_profile,
    _call__style_profiles,
):
    def _style_profiles() -> dict:
        try:
            return json.loads(get_STYLE_PROFILE_PATH().read_text(encoding="utf-8"))
        except Exception:
            return {}


    def _save_style_profiles(d: dict) -> None:
        try:
            get_STYLE_PROFILE_PATH().parent.mkdir(parents=True, exist_ok=True)
            get_STYLE_PROFILE_PATH().write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
        except Exception:
            pass


    def _style_profile(tenant: str = "default") -> dict:
        p = _call__style_profiles().get(tenant, {})
        return {"concise": p.get("concise", False), "explain": p.get("explain", False),
                "charts": p.get("charts", False), "metaphor": p.get("metaphor", False)}


    def _learn_style(msg: str) -> dict:
        """识别风格反馈 → 画像增量；「干练」与「多解释」互斥，取后出现的。"""
        upd: dict[str, bool] = {}
        for dim, kws in get_STYLE_HINTS().items():
            if any(k in msg for k in kws):
                upd[dim] = True
        if "concise" in upd and "explain" in upd:
            pc = max((msg.find(k) for k in get_STYLE_HINTS()["concise"] if k in msg), default=-1)
            pe = max((msg.find(k) for k in get_STYLE_HINTS()["explain"] if k in msg), default=-1)
            if pe > pc:
                upd.pop("concise")
            else:
                upd.pop("explain")
        return upd


    def _style_instruction(msg: str = "", tenant: str = "default") -> str:
        """风格提示词 = 已沉淀画像 + 即时指令。"""
        profile = _call__style_profile(tenant)
        for k, v in _call__learn_style(msg).items():
            profile[k] = v
        parts = []
        if profile.get("concise"):
            parts.append("回答干练，直接给结论，不铺陈")
        if profile.get("explain"):
            parts.append("对方可能不懂，用通俗语言把步骤和原因讲清楚")
        if profile.get("charts"):
            parts.append("能用表格/列表呈现的，就用表格或列表")
        if profile.get("metaphor"):
            parts.append("适当用比喻帮助理解")
        return "；".join(parts) + ("。" if parts else "")


    def _remember_style(msg: str, tenant: str = "default") -> None:
        """【已停用，决定账 #22.2】旧关键词风格学习（简洁/详细/图表/比喻）被账本记忆替代。

    用户风格/偏好现在由记忆插件的 capture(偏好来源) + recall(按需召回) 承载，
    不再用本地关键词画像写 style-profiles.json。保留函数签名避免调用点改动。
    """
        return


    return {
        '_style_profiles': _style_profiles,
        '_save_style_profiles': _save_style_profiles,
        '_style_profile': _style_profile,
        '_learn_style': _learn_style,
        '_style_instruction': _style_instruction,
        '_remember_style': _remember_style,
    }
