"""能力答案的通用表格解析；不解释专业字段、不生成或发布附件。"""
from __future__ import annotations

import csv
import io
import json
import re



def _parse_markdown_table(text: str) -> list[list] | None:
    """解析 markdown 表格（| a | b |），跳过分隔行（|---|）。

    多个表（抬头表 + 正表）时按连续行分组，取「列数一致且行数最多」的那个表。
    """
    groups: list[list[list]] = []
    cur: list[list] = []
    for ln in text.splitlines():
        s = ln.strip()
        if s.startswith("|") and s.endswith("|"):
            cells = [c.strip() for c in s.strip("|").split("|")]
            if cells and all(set(c) <= set("-: ") for c in cells):
                continue  # 分隔行
            cur.append(cells)
        else:
            if cur:
                groups.append(cur)
                cur = []
    if cur:
        groups.append(cur)
    best: list[list] | None = None
    for g in groups:
        if len(g) >= 2 and len({len(r) for r in g}) == 1:
            if best is None or len(g) > len(best):
                best = g
    return best


def _parse_csv(text: str) -> list[list] | None:
    reader = csv.reader(io.StringIO(text))
    rows = [r for r in reader if r and any((c or "").strip() for c in r)]
    if len(rows) >= 2 and len({len(r) for r in rows}) == 1 and len(rows[0]) >= 2:
        return rows
    return None


def _parse_csv_fence(text: str) -> list[list] | None:
    """解析 ```csv ... ``` 或 ``` ... ```（无标记）代码块里的 CSV。"""
    m = re.search(r"```csv\s*\n(.*?)\n```", text, re.DOTALL)
    if m:
        return _parse_csv(m.group(1))
    # 无 csv 标记的代码块：逐个尝试，取能解析成 CSV 的
    for m2 in re.finditer(r"```\s*\n(.*?)\n```", text, re.DOTALL):
        t = _parse_csv(m2.group(1))
        if t:
            return t
    return None


def _parse_csv_loose(text: str) -> list[list] | None:
    """宽松解析：从混合 CSV 文本（标题行/空行/分段小标题/多个表）里提取列数一致且行数最多的连续段。

    模型常把「抬头 + 分类明细表 + 汇总表 + 说明」塞进一个 ```csv 代码块，严格 CSV 会因列数
    不一致解析失败。这里按「空行或单列行」分段，每段内列数一致，取行数最多的一段（即主表）。
    """
    groups: list[list[list]] = []
    cur: list[list] = []
    for ln in text.splitlines():
        s = ln.strip()
        if not s:
            if cur:
                groups.append(cur)
                cur = []
            continue
        if s.startswith("```"):
            continue
        cells = [c.strip() for c in s.split(",")]
        if len(cells) < 2:
            # 单列行 = 标题/分段小标题（如「手工结算清单」「一、分类明细」）→ 断段
            if cur:
                groups.append(cur)
                cur = []
            continue
        cur.append(cells)
    if cur:
        groups.append(cur)
    best: list[list] | None = None
    for g in groups:
        if len(g) >= 2 and len({len(r) for r in g}) == 1:
            if best is None or len(g) > len(best):
                best = g
    return best


def parse_table(answer: str) -> list[list]:
    """从模型答案解析表格：优先 CSV 代码块（严格）→ 宽松 CSV → markdown 表格 → 整段 CSV。"""
    if not answer:
        return []
    candidate = answer.strip()
    fenced = re.fullmatch(r"```json\s*\n(.*?)\n```", candidate, re.DOTALL | re.IGNORECASE)
    try:
        value = json.loads(fenced.group(1) if fenced else candidate)
    except (ValueError, TypeError):
        pass
    else:
        if isinstance(value, (dict, list)):
            return []  # JSON is not CSV; preserve the original answer instead.
    return _parse_csv_fence(answer) or _parse_csv_loose(answer) or _parse_markdown_table(answer) or _parse_csv(answer) or []

