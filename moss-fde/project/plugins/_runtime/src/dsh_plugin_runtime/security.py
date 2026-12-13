"""公开安全原语（决定账 #19；TASK150迁至公共SDK，行为保持）。

三件事集中在一处，由主服务与独立数据插件通过公开SDK共同引用：
1. 只读 SQL 白名单（禁止 DDL/DML，只允许 SELECT/WITH + LIMIT）
2. 数据脱敏（姓名/证件/电话/地址/邮箱/账号 按列名打码）
3. 敏感动作检测（发送/写入/删除等需人工确认）
"""
from __future__ import annotations

import re

# ---- 1. 只读 SQL ----
_FORBIDDEN = re.compile(
    r"\b(insert|update|delete|drop|alter|create|load|overwrite|truncate|merge|grant|revoke|set|add|dfs|export|import)\b",
    re.I,
)


def sanitize_sql(sql: str, limit: int = 50) -> tuple[str | None, str | None]:
    """只读校验：非空、非 DDL/DML、SELECT/WITH 开头、补 LIMIT。返回 (sql, 错误) 或 (None, 错误)。"""
    s = (sql or "").strip().rstrip(";").strip()
    if not s:
        return None, "空 SQL"
    if _FORBIDDEN.search(s):
        return None, "仅允许只读 SELECT"
    if not re.match(r"^(select|with)\b", s, re.I):
        return None, "仅允许 SELECT/WITH 开头"
    if "limit" not in s.lower():
        s = f"{s} LIMIT {limit}"
    return s, None


# ---- 2. 数据脱敏 ----
_NAME_COLS = {"PSN_NAME", "EMP_NAME", "HSER_NAME", "DR_NAME", "NURS_NAME", "PHAR_NAME",
              "MAIN_RESPER", "LEGENT_NAME", "LEGREP_NAME", "CONER_NAME", "DIAG_DR_NAME",
              "BILG_DR_NAME", "ACORD_DR_NAME", "INCHG_HOSP_RESPER_NAME", "HI_RESPER_NAME",
              "HI_CONER_NAME", "ACCT_ACCTNAME", "BANK_ACCTNAME", "CO_NAME", "REGER_NAME",
              "PRODENTP_NAME", "AGNT_ENTP", "MANU_ENTP"}
_CERT_COLS = {"CERTNO", "PSN_CERT_NO", "HSER_IDCARD", "CMON_CERTNO", "RETR_CERTNO", "LEGREP_CERTNO"}
_TEL_COLS = {"TEL", "MOB", "PHONE", "TEL_NO", "HI_RESPER_TEL", "HI_CONER_TEL",
             "INCHG_HOSP_RESPER_TEL", "HI_TEL", "RTAL_PHAC_TEL"}
_EMAIL_COLS = {"EMAIL", "RTAL_PHAC_EMAIL", "HI_EMAIL"}
_ADDR_COLS = {"ADDR", "HSREG_ADDR", "LIVE_ADDR", "RESD_ADDR", "FM_ADDR", "PRACINS_ADDR",
              "MAIN_PRACINS_ADDR", "MANU_ADDR", "REGER_ADDR", "ACT_ADDR_INFO"}
_ACCT_COLS = {"BANKACCT", "BANK_ACCT"}


def mask_value(col: str, v) -> str:
    if v is None or v == "":
        return v
    s = str(v)
    c = (col or "").upper()
    if c in _NAME_COLS:
        return (s[:1] + "*" * max(len(s) - 1, 1)) if s else s
    if c in _CERT_COLS:
        return s[:6] + "********" + s[-4:] if len(s) >= 10 else "*" * len(s)
    if c in _TEL_COLS:
        return s[:3] + "****" + s[-4:] if len(s) >= 8 else "*" * len(s)
    if c in _EMAIL_COLS:
        at = s.find("@")
        return (s[:2] + "***" + s[at:]) if at > 0 else "***"
    if c in _ADDR_COLS:
        return (s[:6] + "***") if len(s) >= 6 else "***"
    if c in _ACCT_COLS:
        return "****" + s[-4:] if len(s) >= 5 else "****"
    return s


def mask_items(items: list) -> list:
    return [{k: mask_value(k, v) for k, v in it.items()} for it in (items or [])]


# ---- 3. 敏感动作 ----
SENSITIVE_ACTIONS = ("send", "email", "sms", "mail", "发送", "邮件", "短信", "通知", "支付", "扣款", "写入", "write", "delete", "删除")


def is_sensitive_action(action: str) -> bool:
    """敏感动作（发送/写入/支付等）需人工确认。"""
    a = (action or "").lower()
    return any(h in a for h in SENSITIVE_ACTIONS)
