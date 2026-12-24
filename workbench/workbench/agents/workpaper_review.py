# -*- coding: utf-8 -*-
"""底稿复核 Agent（复核型 · 只出意见，不动手）。

设计定位（与用户决策一致：**先做复核型**）
-----------------------------------------
- **只读**：输入一张底稿的 payload（``/api/workpaper/item`` 的返回），输出意见；
- **不写入**：不改底稿、不改账套、不自动建待办（只给 ``todo_suggestions`` 建议）；
- **可回溯**：每条意见都带铁律锚点（``WP-F-xx`` / 白皮书章节）或 SOP 锚点
  （``A.11 §x `A6` · 要素四``）；
- **不伪造通过**：缺证据/缺 SOP/无法判定时给出 ``unknown`` 与原因，不写"已确认无误"。

复核三件事
----------
1. **铁律**（:mod:`workbench.agents.constraints` 22 条）：虚构数据、引用不存在的底稿、
   跳过程序、未解释的重大差异等；
2. **SOP 装载**（:mod:`workbench.sop_index` 169 主表）：本底稿该走哪一卷、
   五要素锚点在哪、质量校验清单原文是什么；
3. **完整性**：五要素表头是否齐、是否只有空壳、审计结论是否留空。

对外接口
--------
:func:`review_workpaper` —— 主入口，返回可 JSON 序列化的复核意见。
"""

from __future__ import annotations

import re
from typing import Any, Iterable, Optional

from workbench import sop_index
from workbench.agents import constraints as C

__all__ = ["review_workpaper", "VERDICT_BLOCK", "VERDICT_WARN", "VERDICT_PASS", "VERDICT_UNKNOWN"]

VERDICT_BLOCK = "block"      # 有 forbidden / must_stop 命中 → 不得放行
VERDICT_WARN = "warn"        # 有提示项或无法完全判定
VERDICT_PASS = "pass"        # 铁律全过且要素齐备
VERDICT_UNKNOWN = "unknown"  # 输入不足（无单元格/无 SOP），不当作通过

#: 表头五要素在底稿文本里的识别词（含同义词：eCPA 模板用“执行人”而非“编制人”）
_HEADER_ALIASES: dict[str, tuple[str, ...]] = {
    "被审计单位名称": ("被审计单位名称", "被审计单位"),
    "审计项目名称": ("审计项目名称", "审计事项"),
    "会计期间": ("会计期间", "会计期间或截止日"),
    "索引号": ("索引号",),
    "编制人": ("编制人", "编制者", "执行人"),
    "复核人": ("复核人", "复核者"),
}

#: 结论关键词（用于判断"审计结论是否留空"）
_CONCLUSION_TOKENS = ("审计结论", "结论：", "结论:")

#: 单元格文本里的底稿引用（如 "[A-02]"、"[ 00-06 ]"）
_REF_RE = re.compile(r"\[\s*([A-Z]{0,2}-?\d{1,4}(?:\.\d{1,2})?[a-z]?)\s*\]")


def _cells_text(item: dict[str, Any]) -> str:
    """把单元格矩阵拼成纯文本（供文本类铁律与关键词判断）。"""
    grid = item.get("cells") or {}
    out: list[str] = []
    for row in grid.get("rows") or []:
        for cell in row.get("cells") or []:
            v = cell.get("value")
            if v is None or v == "":
                continue
            out.append(str(v))
    for block in ("detail", "vouchers", "summary"):
        payload = item.get(block) or {}
        for rec in payload.get("rows") or []:
            if isinstance(rec, dict):
                out.extend(str(v) for v in rec.values() if v not in (None, ""))
            else:
                out.append(str(rec))
    return "\n".join(out)


def _grid_stats(item: dict[str, Any]) -> dict[str, Any]:
    grid = item.get("cells") or {}
    rows = grid.get("rows") or []
    cells = [c for r in rows for c in (r.get("cells") or [])]
    filled = [c for c in cells if c.get("value") not in (None, "")]
    numeric = [c for c in filled if isinstance(c.get("value"), (int, float))]
    return {
        "row_count": grid.get("rowCount") or len(rows),
        "non_empty_rows": len(rows),
        "cells": len(cells),
        "filled_cells": len(filled),
        "numeric_cells": len(numeric),
        "source": grid.get("source") or "",
    }


def _header_check(text: str) -> dict[str, Any]:
    """五要素表头齐备性（eCPA 生成底稿 R3-R5 必有）。

    同义词也算命中：模板里写「执行人:」的，等同 A.11 的「编制人」。
    """
    present, missing = [], []
    for key, aliases in _HEADER_ALIASES.items():
        if any(a in text for a in aliases):
            present.append(key)
        else:
            missing.append(key)
    return {"present": present, "missing": missing, "complete": not missing}


def _conclusion_check(text: str) -> dict[str, Any]:
    """审计结论是否留空（"待审计师填写"= 未完成）。"""
    lines = [l.strip() for l in text.splitlines() if l.strip()]
    hits = [l for l in lines if any(t in l for t in _CONCLUSION_TOKENS)]
    pending = [l for l in hits if "待" in l or "填写" in l or "未选择" in l]
    return {"found": bool(hits), "lines": hits[:3], "pending": bool(pending)}


def _wp_account_tokens(item: dict[str, Any]) -> set[str]:
    """从底稿元数据抽出可用于匹配错报的“科目标识”（编码片段与名称）。"""
    meta = item.get("meta") or {}
    text = " ".join(str(meta.get(k) or "") for k in
                    ("底稿名称", "审计项目名称", "科目名称"))
    tokens: set[str] = set()
    for code in re.findall(r"\b(\d{4})\b", text):
        tokens.add(code)
    for word in re.findall(r"[\u4e00-\u9fff]{2,}", text):
        if len(word) >= 3:
            tokens.add(word)
    return tokens


def _scoped_findings(item: dict[str, Any],
                     findings: Optional[Iterable[dict[str, Any]]]) -> tuple[list[dict], int]:
    """把**全局错报**收窄到本底稿：按科目编码/名称匹配，不匹配则不入上下文。

    为什么要过滤：错报台账是账套级的（今天实测 −38,280,515.98 的往来重分类），
    若整包塞给每张底稿，WP-S-05（未解释重大差异）会对**每一张**底稿命中，
    变成无意义的“全部阻断”——复核就失去意义了。

    返回 ``(命中列表, 被排除数)``。
    """
    if not findings:
        return [], 0
    tokens = _wp_account_tokens(item)
    matched, excluded = [], 0
    for f in findings:
        # 扫描**全部字符串值**：错报 dict 的键不固定（候选台账无“证据”列，
        # 勾稽清单才有），只看固定几个键会漏掉科目信息。
        blob = " ".join(str(v) for v in f.values() if isinstance(v, (str, int, float)))
        if not tokens:
            excluded += 1
            continue
        if any(t in blob for t in tokens):
            matched.append(f)
        else:
            excluded += 1
    return matched, excluded


def _is_ledger_paper(item: dict[str, Any]) -> bool:
    """台账/汇总型底稿（错报登记处）——错报只作事实披露，不反向阻断它。"""
    meta = item.get("meta") or {}
    name = str(meta.get("底稿名称") or "") + str(meta.get("审计项目名称") or "")
    return any(t in name for t in _LEDGER_PAPER_TOKENS)


#: 台账/汇总型底稿：它们是错报的“登记处”，不应被错报反向阻断
_LEDGER_PAPER_TOKENS = ("台账", "汇总", "清单", "试算", "建议")


def _materiality_te(materiality: Optional[dict[str, Any]]) -> Optional[float]:
    """从 ``/api/materiality`` 的返回值取出 TE（兼容多层嵌套）。

    ~~~~~~~~~~~~ 实测踩坑：``data`` 里是 ``{confirmed, config:{pm,te,...}, gate}``，
    直接 ``data.get("te")`` 得 None；而铁律��� ``materiality=None`` 是**保守视为重大**，
    于是“每张底稿都被阻断”。
    """
    if not isinstance(materiality, dict):
        return None
    for source in (materiality.get("config"), materiality):
        if not isinstance(source, dict):
            continue
        for key in ("te", "pm", "trivial_threshold"):
            value = source.get(key)
            try:
                if value is not None and float(value) > 0:
                    return float(value)
            except (TypeError, ValueError):
                continue
    return None


#: 错报/差异字典里可表征金额的键（按优先级）
_AMOUNT_KEYS = ("amount", "绝对差额", "差额", "实际", "audited_diff")


def _normalize_findings(findings: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    """把错报/勾稽行归一为铁律引擎认得的形状（补 ``amount``，不改原对象）。

    铁律 ``_amount()`` 只读 ``amount``；而候选错报台账用「差额/绝对差额」、
    勾稽清单用「实际」，不归一的话金额恒为 0 —— 有 TE 时永远判不成“重大”。
    """
    out: list[dict[str, Any]] = []
    for f in findings:
        if not isinstance(f, dict):
            continue
        record = dict(f)
        if not record.get("amount"):
            for key in _AMOUNT_KEYS:
                value = record.get(key)
                try:
                    if value is not None and float(value) != 0:
                        record["amount"] = abs(float(value))
                        break
                except (TypeError, ValueError):
                    continue
        # 严重度归一：勾稽清单用「严重度」
        if not record.get("severity") and record.get("严重度"):
            record["severity"] = str(record["严重度"])
        out.append(record)
    return out


def _extract_refs(text: str) -> list[str]:
    """单元格文本里的底稿引用（如 ``[A-02]``），用于“引用不存在的底稿”判定。"""
    return sorted({m.group(1) for m in _REF_RE.finditer(text)})


def _sop_for(item: dict[str, Any], sop_entry: Optional[dict[str, Any]]) -> Optional[dict[str, Any]]:
    if sop_entry:
        return sop_entry
    meta = item.get("meta") or {}
    name = str(meta.get("底稿名称") or "")
    audit_item = str(meta.get("审计项目名称") or "")
    entry = sop_index.for_account("", audit_item) or sop_index.for_account("", name)
    if entry:
        return entry
    # 底稿名形如 "1122_应收账款_通用审定表-借方"：取科目名部分
    parts = re.split(r"[_\-]", name)
    for token in sorted(parts, key=len, reverse=True):
        # 只把「像科目名」的片段当候选：≥ 4 字且非纯数字
        # （否则 "00-06_往来重分类建议" 拆出的 "00" 会误命中标题里的 S400）
        if len(token) < 4 or token.isdigit():
            continue
        entry = sop_index.for_account("", token)
        if entry:
            return entry
    return None


def review_workpaper(
    item: dict[str, Any],
    *,
    sop_entry: Optional[dict[str, Any]] = None,
    materiality: Optional[dict[str, Any]] = None,
    findings: Optional[Iterable[dict[str, Any]]] = None,
    available_workpapers: Optional[Iterable[str]] = None,
    recon_status: Optional[dict[str, Any]] = None,
    sop_max_chars: int = 1200,
) -> dict[str, Any]:
    """复核一张底稿，返回结构化意见（只出意见，不动手）。

    参数
    ----
    item                  ``/api/workpaper/item`` 的返回（必须含 ``meta``/``cells``）
    sop_entry             显式指定 SOP 主表；缺省按底稿名/审计事项自动装载
    materiality           ``/api/materiality`` 的 data（含 pm/te/trivial_threshold/confirmed）
    findings              ``/api/recon/misstatement`` 的 candidates（用于"未解释重大差异"判定）
    available_workpapers  账套现有底稿索引号集合（用于"引用不存在的底稿"判定）
    recon_status          勾稽状态（如 ``{"stop_failures": 1}``）
    """
    meta = item.get("meta") or {}
    text = _cells_text(item)
    stats = _grid_stats(item)
    header = _header_check(text)
    conclusion = _conclusion_check(text)
    refs = _extract_refs(text)

    # ---- 铁律上下文（只塞入有来源的键，缺省按"未触发"处理） ----
    ctx: dict[str, Any] = {
        "node": "workpaper_review",
        "output": text,
        "workpaper": {
            "id": item.get("id") or meta.get("底稿ID"),
            "name": meta.get("底稿名称") or "",
            "index_no": meta.get("索引号") or "",
        },
    }
    if materiality:
        te = _materiality_te(materiality)
        if te is not None:
            ctx["materiality"] = te
    if findings is not None:
        scoped, excluded = _scoped_findings(item, findings)
        # 台账型底稿：不把错报当“本底稿的未解释差异”，避免自己阻断自己
        if _is_ledger_paper(item):
            excluded += len(scoped)
            scoped = []
        ctx["findings"] = _normalize_findings(scoped)
    else:
        scoped, excluded = [], 0
    if available_workpapers is not None:
        ctx["available_workpapers"] = list(available_workpapers)
        ctx["workpaper_references"] = refs
    if recon_status is not None:
        ctx["recon"] = dict(recon_status)
        if recon_status.get("stop_failures"):
            ctx["unresolved_stop"] = True

    report = C.check_node_output("workpaper_review", ctx)
    violations = [v.as_dict() for v in report.violations]

    # ---- SOP 装载 ----
    entry = _sop_for(item, sop_entry)
    sop_payload: dict[str, Any] = {
        "loaded": entry is not None,
        "reason": "" if entry else "A.11 无对应主表（该科目未单独立卷），不猜卷号",
    }
    if entry:
        frag = sop_index.sop_text(entry, "AI填列指令", max_chars=sop_max_chars)
        qc = sop_index.sop_text(entry, "质量校验清单", max_chars=sop_max_chars)
        sop_payload.update({
            "logical_index": entry["logical_index"],
            "title": entry["title"],
            "family": entry["family"],
            "elements": {k: (v.get("line_start"), v.get("line_end"))
                         for k, v in (entry.get("elements") or {}).items()},
            "fill_anchor": frag.get("anchor", ""),
            "fill_instructions": frag.get("text", "") if "error" not in frag else "",
            "quality_checklist": qc.get("text", "") if "error" not in qc else "",
        })

    # ---- 完整性发现（不猜，按事实陈述） ----
    issues: list[dict[str, str]] = []
    if not stats["filled_cells"]:
        issues.append({"level": "warn", "code": "EMPTY",
                       "detail": "底稿无任何单元格值（空壳），不足以支撑复核"})
    if not header["complete"]:
        issues.append({"level": "warn", "code": "HEADER",
                       "detail": f"表头五要素缺失：{'、'.join(header['missing'])}"})
    if conclusion["pending"]:
        issues.append({"level": "warn", "code": "CONCLUSION_PENDING",
                       "detail": "审计结论仍为待填/未选择状态"})
    if stats["source"] == "generated":
        issues.append({"level": "info", "code": "GENERATED",
                       "detail": "模板生成底稿（只读）：结论与签署须回到源模板或底稿库填写"})
    if not entry:
        issues.append({"level": "info", "code": "NO_SOP",
                       "detail": sop_payload["reason"]})

    # ---- 判定 ----
    has_block = any(v["category"] in ("forbidden", "must_stop") for v in violations)
    if has_block:
        verdict = VERDICT_BLOCK
    elif not stats["filled_cells"] or not entry:
        verdict = VERDICT_UNKNOWN if not stats["filled_cells"] else VERDICT_WARN
    elif violations or any(i["level"] == "warn" for i in issues):
        verdict = VERDICT_WARN
    else:
        verdict = VERDICT_PASS

    todo_suggestions = [
        {
            "title": f"[{v['rule_id']}] {v['name']}",
            "question": f"底稿「{meta.get('底稿名称', '')}」命中铁律 {v['rule_id']}：{v['detail']}"
                        f"（锚点：{v['anchor']}）。请确认处理方式：",
            "type": "选择",
        }
        for v in violations
    ]

    return {
        "kind": "workpaper_review",
        "verdict": verdict,
        "verdict_text": {
            VERDICT_BLOCK: "阻断：存在硬违规/必须停事项，不得放行",
            VERDICT_WARN: "提示：可通过但须人工确认下列事项",
            VERDICT_PASS: "通过：铁律全过且要素齐备",
            VERDICT_UNKNOWN: "无法判定：输入不足（不视为通过）",
        }[verdict],
        "workpaper": {
            "id": meta.get("底稿ID"),
            "name": meta.get("底稿名称") or "",
            "index_no": meta.get("索引号") or "",
            "audit_item": meta.get("审计项目名称") or "",
            "unit": meta.get("被审计单位名称") or "",
        },
        "stats": stats,
        "header": header,
        "conclusion": conclusion,
        "references_in_text": refs,
        "findings_scope": {"matched": len(scoped), "excluded": excluded,
                           "rule": "仅本底稿科目/名称命中时才参与 WP-S-* 判定"},
        "constraints": {
            "checked": report.checked,
            "violations": violations,
            "must_stops": report.must_stops,
            "auto_continues": report.auto_continues,
            "summary": report.summary(),
        },
        "sop": sop_payload,
        "issues": issues,
        "todo_suggestions": todo_suggestions,
        "note": "复核型 Agent：只出意见，不修改底稿/账套；判定依据为可执行规则与 SOP 索引，均在返回中给出锚点。",
    }
