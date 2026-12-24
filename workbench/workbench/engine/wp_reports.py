# -*- coding: utf-8 -*-
"""无锡东林本地**报告模板库**（docx）。

与 :mod:`wp_corpus`（Excel 版式语料）分工：

* ``wp_corpus`` 管「表格型」底稿的版式/区域/程序；
* 本模块管「文档型」底稿（审计报告正文）的段落结构。

模板以 ``workbench/rules/wp_reports/manifest.json`` 登记，运行期只读；
``document_of`` 把 docx 拆成标题/文号/收件人/章节/段落/签章，供前端按
公文版式渲染。正文中的 ``【】`` 是待填占位，不写入账套。
"""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Any, Mapping, Optional

__all__ = ["REPORT_ROOT", "LIBRARY_LABEL", "load_manifest", "find_report", "document_of"]

#: 报告模板目录（``03_workbench/workbench/rules/wp_reports``）
REPORT_ROOT = Path(__file__).resolve().parent.parent / "rules" / "wp_reports"

#: 清单文件
MANIFEST_PATH = REPORT_ROOT / "manifest.json"

#: 来源显示名
LIBRARY_LABEL = "无锡东林报告模板库"

#: 章节标题：一、二、……（中文数字）
_HEADING_PREFIX = ("一、", "二、", "三、", "四、", "五、", "六、", "七、", "八、")

#: 具体意见优先于通用报告（避免“无法表示意见”被“审计报告”抢先）
_OPINION_ORDER = ("无法表示意见", "否定意见", "保留意见", "强调事项", "标准无保留", "审计报告")


def _text(value: Any) -> str:
    return "" if value is None else str(value).strip()


def _norm(value: Any) -> str:
    text = _text(value)
    for ch in " \u3000（）()【】[]“”\"'·、,，。.-—_/\\":
        text = text.replace(ch, "")
    return text.lower()


@lru_cache(maxsize=1)
def load_manifest() -> dict[str, Any]:
    """读取报告模板清单；缺失/损坏时返回空清单（界面退化为旧行为）。"""
    empty = {"schema": "wp-reports/1", "issuer": "", "templates": []}
    try:
        payload = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return empty
    if not isinstance(payload, dict):
        return empty
    templates = [item for item in payload.get("templates") or [] if isinstance(item, dict)]
    return {
        "schema": _text(payload.get("schema")) or "wp-reports/1",
        "issuer": _text(payload.get("issuer")),
        "issuer_short": _text(payload.get("issuer_short")),
        "source": _text(payload.get("source")),
        "templates": templates,
    }


def find_report(name: str, index_no: str = "") -> Optional[dict[str, Any]]:
    """按索引号 / 别名 / 意见类型找报告模板。

    1. 索引号精确（``EN-1`` 至 ``EN-5``）；
    2. 底稿名与别名归一化后完全相等；
    3. 底稿名含具体意见类型（无法表示 > 否定 > 保留 > 强调）；
    4. 底稿名含“审计报告”时落到标准无保留。
    """
    manifest = load_manifest()
    items = manifest.get("templates") or []
    if not items:
        return None
    idx = _text(index_no)
    if idx:
        for item in items:
            if _text(item.get("index_no")) == idx:
                return {**item, "issuer": manifest.get("issuer", ""), "matched_by": "index"}
    norm_name = _norm(name)
    if not norm_name:
        return None
    for item in items:
        aliases = [_norm(alias) for alias in item.get("aliases") or []]
        if norm_name in aliases:
            return {**item, "issuer": manifest.get("issuer", ""), "matched_by": "alias"}
    if "报告" not in norm_name:
        return None
    # 报告正文之外的同族底稿（审阅记录/自查表/程序表）不套用报告正文模板
    if any(word in norm_name for word in ("审阅", "记录", "自查", "检查表", "程序表", "沟通", "底稿", "说明")):
        return None
    for opinion in _OPINION_ORDER:
        if _norm(opinion) in norm_name:
            for item in items:
                if _norm(item.get("opinion")) == _norm(opinion):
                    return {**item, "issuer": manifest.get("issuer", ""), "matched_by": "opinion"}
    if "审计报告" in norm_name:
        for item in items:
            if _norm(item.get("opinion")) == "标准无保留意见":
                return {**item, "issuer": manifest.get("issuer", ""), "matched_by": "generic"}
    return None


def _block_type(text: str, index: int) -> str:
    if text.replace(" ", "") == "审计报告":
        return "title"
    if "〔" in text and "号" in text:
        return "docno"
    if text.startswith("【公司全称】"):
        return "addressee"
    if text.startswith(_HEADING_PREFIX):
        return "heading"
    return "paragraph"


@lru_cache(maxsize=16)
def _document_cached(file: str) -> dict[str, Any]:
    """把 docx 拆成可渲染的公文块（只读，缓存）。"""
    import docx

    path = REPORT_ROOT / file
    doc = docx.Document(str(path))
    blocks: list[dict[str, str]] = []
    for index, par in enumerate(doc.paragraphs):
        text = _text(par.text)
        if not text:
            continue
        blocks.append({"type": _block_type(text, index), "text": text})

    signature: dict[str, Any] = {}
    if doc.tables:
        table = doc.tables[-1]
        rows = [[_text(cell.text) for cell in row.cells] for row in table.rows]
        if rows:
            signature["firm"] = rows[0][0] if rows[0] else ""
            cpas = [row[1] for row in rows if len(row) > 1 and row[1].startswith("中国注册会计师")]
            places = [row[0] for row in rows if len(row) > 0 and row[0] and "事务所" not in row[0]
                      and row[0] != rows[0][0]]
            dates = [row[1] for row in rows if len(row) > 1 and ("年" in row[1] and "月" in row[1])]
            signature["cpa"] = cpas
            signature["place"] = places[0] if places else ""
            signature["date"] = dates[0] if dates else ""

    return {
        "file": file,
        "issuer": "无锡东林会计师事务所有限公司",
        "blocks": blocks,
        "signature": signature,
        "paragraph_count": len(blocks),
    }


def document_of(entry: Mapping[str, Any]) -> Optional[dict[str, Any]]:
    """读取报告模板的文档结构；文件缺失时返回 ``None``。"""
    file = _text(entry.get("file"))
    if not file:
        return None
    try:
        return _document_cached(file)
    except (OSError, ValueError, KeyError):
        return None
