# -*- coding: utf-8 -*-
"""白皮书结构化规则：结论模板 / 调整场景 / 全科目索引。

数据由 ``scripts/build_whitepaper_rules.py`` 从
附录 A.5、A.6 与《东林操作系统_全科目操作指南》生成，运行期只读。

用途
----
- 底稿编辑：按底稿名称匹配"标准审计结论模板"，一键插入执行说明；
- 调整建议：按差异/科目匹配"常见调整场景"，给出标准分录格式；
- 科目指南：按科目/索引号定位到全科目操作指南章节。
"""

from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path
from typing import Any, Optional

__all__ = [
    "load_conclusions",
    "load_scenarios",
    "load_subject_index",
    "match_conclusion",
    "match_scenarios",
    "find_subject",
]

_RULES = Path(__file__).resolve().parent.parent / "rules"


def _load(name: str) -> dict[str, Any]:
    path = _RULES / name
    if not path.is_file():
        return {"items": []}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"items": []}


@lru_cache(maxsize=1)
def load_conclusions() -> dict[str, Any]:
    return _load("conclusion_templates.json")


@lru_cache(maxsize=1)
def load_scenarios() -> dict[str, Any]:
    return _load("adjustment_scenarios.json")


@lru_cache(maxsize=1)
def load_subject_index() -> dict[str, Any]:
    return _load("subject_guide_index.json")


def _score(text: str, keywords: list[str]) -> int:
    """关键词匹配：双向包含 + 3 字重叠（兼顾"未达账项" vs "未达账项调整"）。"""
    t = str(text or "").strip()
    score = 0
    for kw in keywords:
        core = str(kw).replace("循环", "").strip()
        if not core:
            continue
        if core in t or (len(t) >= 3 and t in core):
            score += 4
            continue
        parts = [p.strip() for p in re.split(r"[、/与和及（）()]", core) if p.strip()]
        for part in parts:
            if len(part) < 2:
                continue
            if part in t or (len(t) >= 3 and t in part):
                score += 3
                break
            hit = False
            for i in range(len(part) - 2):
                if part[i:i + 3] in t:
                    score += 1
                    hit = True
                    break
            if hit:
                break
    return score


def match_conclusion(paper_name: str, kind: str = "", top_k: int = 3) -> list[dict[str, Any]]:
    """按底稿名称匹配结论模板（返回带 ``score`` 的条目）。"""
    text = f"{paper_name} {kind}"
    scored = []
    for item in load_conclusions().get("items", []):
        score = _score(text, list(item.get("keywords") or []))
        if score:
            scored.append({**item, "score": score})
    scored.sort(key=lambda x: (-x["score"], x["id"]))
    return scored[:top_k]


def match_scenarios(query: str, top_k: int = 5) -> list[dict[str, Any]]:
    """按差异描述/科目匹配调整场景。"""
    text = str(query or "")
    scored = []
    for item in load_scenarios().get("items", []):
        score = _score(text, list(item.get("keywords") or []))
        if score:
            scored.append({**item, "score": score})
    scored.sort(key=lambda x: (-x["score"], x["id"]))
    return scored[:top_k]


def find_subject(paper_name: str, code: str = "", top_k: int = 5) -> list[dict[str, Any]]:
    """按底稿名称/索引号定位全科目指南章节。"""
    text = f"{paper_name} {code}"
    out = []
    for item in load_subject_index().get("items", []):
        title = str(item.get("title") or "")
        item_code = str(item.get("code") or "")
        score = 0
        if item_code and item_code and item_code in code:
            score += 5
        if title and title in text:
            score += 4
        else:
            for part in re.split(r"[、/与和及（）()]", title):
                part = part.strip()
                if len(part) >= 2 and part in text:
                    score += 2
        if score:
            out.append({**item, "score": score})
    out.sort(key=lambda x: (-x["score"], x.get("title", "")))
    return out[:top_k]


def format_conclusion(item: dict[str, Any], *, max_chars: int = 1200) -> str:
    """把结论模板整理为可插入文本（含可选追加项）。"""
    body = str(item.get("template") or "").strip()
    if len(body) > max_chars:
        body = body[:max_chars] + "…"
    options = item.get("options") or []
    if options:
        lines = ["", "可选追加项："]
        for row in options[:6]:
            if isinstance(row, list) and len(row) >= 2:
                lines.append(f"· {row[0]}：{row[1]}")
        body += "\n".join(lines)
    return body


def format_scenario(item: dict[str, Any]) -> str:
    """把调整场景整理为可读文本。"""
    parts = [f"场景：{item.get('scenario') or ''}"]
    if item.get("entry"):
        parts.append("标准分录：\n" + str(item["entry"]))
    if item.get("condition"):
        parts.append(f"适用条件：{item['condition']}")
    return "\n".join(parts)
