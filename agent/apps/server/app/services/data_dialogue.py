"""Data dialogue: equivalent handlers with explicit dynamic dependencies."""
from __future__ import annotations
import json


def create_handlers(*,
    get_DATA_HINTS,
    get_DATA_SQL_RE,
    get_GOAL_RE,
):




    def _is_data_question(msg: str) -> bool:
        return any(h in (msg or "") for h in get_DATA_HINTS())


    def _parse_goal_block(text: str) -> tuple[str, dict | None]:
        """从 agent 回答里抽取 [GOAL]{...}[/GOAL] 目标块，返回 (去掉目标块的正文, goal dict 或 None)。"""
        m = get_GOAL_RE().search(text or "")
        if not m:
            return text, None
        try:
            goal = json.loads(m.group(1))
        except Exception:
            goal = None
        return get_GOAL_RE().sub("", text).strip(), goal


    def _parse_data_sql_block(text: str) -> tuple[str | None, str]:
        """从 agent 回答里抽取 [DATA_SQL]...[/DATA_SQL]，返回 (SQL 或 None, 去掉该块的正文)。"""
        m = get_DATA_SQL_RE().search(text or "")
        if not m:
            return None, text
        return m.group(1).strip(), get_DATA_SQL_RE().sub("", text).strip()


    def _run_data_sql(sql: str) -> dict:
        """Legacy control blocks lack a registered source and trusted caller; fail closed."""
        return {"ok": False, "error": "registered_query_required: use database query_data", "items": [], "total": 0}

    def _data_answer(question: str, sql: str, result: dict, tenant: str = "default", schema_context: str = "", history: list[dict] | None = None) -> str:
        """Legacy controls have no authorized source; preserve their explicit failure."""
        return "查询未成功：请通过数据库访问工具选择获授权连接后查询。"


    return {
        '_is_data_question': _is_data_question,
        '_parse_goal_block': _parse_goal_block,
        '_parse_data_sql_block': _parse_data_sql_block,
        '_run_data_sql': _run_data_sql,
        '_data_answer': _data_answer,
    }
