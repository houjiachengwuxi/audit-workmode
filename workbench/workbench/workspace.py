# -*- coding: utf-8 -*-
"""单份底稿的右侧工作区聚合（方法 / 证据 / AI 上下文）。

设计目标
--------
前端右栏一次请求即拿到三页签所需的全部**确定性**数据，避免"页签切换时各拉各的、
字段口径不一致"。本模块只做聚合与裁剪，不产生任何模型判断：

- ``method``   底稿元数据、审计目标/认定、程序卡、准则溯源、重要性阈值、诚实空态；
- ``evidence`` 命名区域、审定表行、明细表、报表附注、客户资料挂接、资料缺口；
- ``ai``       受控证据包（``ref`` 编号）+ 上下文 + 四个动作的入口定义。

AI 铁律的落点
-------------
1. 证据包里的数字全部来自确定性引擎（``WorkpaperView`` / ``TrialBalance`` / 文档库），
   模型只能引用，不得改写；
2. 每条证据都有稳定 ``ref``（``WP`` / ``R1`` / ``S1`` / ``D1`` / ``N1`` / ``DOC1`` / ``GAP1``），
   ``POST /api/ai/workpaper`` 会据此做白名单校验；
3. 证据缺失时返回明确空态 + 缺口条目，**不填充示例值**。
"""

from __future__ import annotations

from typing import Any, Optional

import pandas as pd

__all__ = [
    "build_workspace",
    "build_evidence_package",
    "STANDARD_RULES",
]

#: 审计准则关键词映射（仅作"规则溯源"提示；不含模型推断）
STANDARD_RULES: tuple[tuple[tuple[str, ...], tuple[str, str]], ...] = (
    (("审定表", "明细表", "抽查", "检查表", "测试", "函证", "监盘", "分析程序"),
     ("CSA 1301", "审计证据")),
    (("函证", "询证"), ("CSA 1312", "函证")),
    (("监盘", "盘点"), ("CSA 1311", "存货、诉讼和索赔等特定项目的监盘")),
    (("分析程序", "趋势分析", "比率"), ("CSA 1313", "分析程序")),
    (("抽样",), ("CSA 1314", "审计抽样")),
    (("控制测试", "内部控制", "评价业务流程"), (
        ("CSA 1211", "重大错报风险的识别和评估"),
        ("CSA 1231", "针对评估的重大错报风险采取的应对措施"),
    )),
    (("舞弊",), ("CSA 1141", "财务报表审计中与舞弊相关的责任")),
    (("关联方",), ("CSA 1323", "关联方")),
    (("持续经营",), ("CSA 1324", "持续经营")),
    (("会计估计",), ("CSA 1321", "会计估计")),
    (("期后事项",), ("CSA 1332", "期后事项")),
    (("法律法规",), ("CSA 1142", "财务报表审计中对法律法规的考虑")),
    (("管理层声明", "书面声明"), ("CSA 1341", "书面声明")),
    (("审计报告",), (
        ("CSA 1501", "对财务报表形成审计意见和出具审计报告"),
        ("CSA 1502", "在审计报告中发表非无保留意见"),
    )),
    (("重要性", "明显微小"), ("CSA 1221", "计划和执行审计工作时的重要性")),
    (("期初余额",), ("CSA 1331", "首次审计业务涉及的期初余额")),
    (("风险评估", "了解被审计单位"), ("CSA 1211", "重大错报风险的识别和评估")),
)

#: 空态底稿的标志位 → 缺口说明/影响/动作
_FLAG_GAPS: tuple[tuple[str, str, str, str], ...] = (
    ("regions", "无命名区域（WorkPaperDataName 未命中）",
     "无法直接引用底稿汇总数", "从底稿库补数，或按格式表人工填写"),
    ("cells", "无单元格数据（WorkPaperData 未命中）",
     "底稿无明细可复核", "按格式生成空白矩阵后填写，或从底稿库补数"),
    ("detail", "底稿名未命中明细表",
     "明细测试缺少账面明细支撑", "在明细账/凭证屏按科目取数，或补挂客户明细"),
    ("summary", "审计事项未命中审定表",
     "无法核对未审→审定金额", "补充审计事项映射后重试"),
    ("programs", "索引号未命中程序表（CheckListItem）",
     "无标准审计程序可参照", "确认索引号是否正确；或按准则模板人工补充程序"),
    ("note", "未命中报表附注",
     "结论缺少附注口径对照", "在附注页核对披露口径"),
)


def _text(value: Any) -> str:
    if value is None:
        return ""
    try:
        if pd.isna(value):
            return ""
    except (TypeError, ValueError):
        pass
    return str(value).strip()


def _money(value: Any) -> str:
    try:
        return f"{float(value):,.2f}"
    except (TypeError, ValueError):
        return ""


def _clip(value: Any, limit: int) -> str:
    text = " ".join(str(value or "").split())
    return text if len(text) <= limit else text[:limit] + "……（已截断）"


def _standards_of(*texts: str) -> list[dict[str, str]]:
    haystack = " ".join(_text(t) for t in texts)
    found: list[dict[str, str]] = []
    seen: set[str] = set()
    for keywords, standard in STANDARD_RULES:
        if not any(keyword in haystack for keyword in keywords):
            continue
        entries = standard if isinstance(standard[0], tuple) else (standard,)
        for code, title in entries:  # type: ignore[misc]
            if code in seen:
                continue
            seen.add(code)
            found.append({
                "code": code,
                "title": title,
                "basis": "关键词命中：" + "、".join(
                    k for k in keywords if k in haystack)[:60],
            })
    return found


def _program_cards(programs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """把 ``CheckListItem`` 行整理成程序卡（原样保留执行状态，不推断完成度）。"""
    cards: list[dict[str, Any]] = []
    for index, row in enumerate(programs, start=1):
        name = _text(row.get("审计程序")) or _text(row.get("清单名称"))
        if not name:
            continue
        cards.append({
            "seq": index,
            "id": _text(row.get("清单编码")) or f"P{index}",
            "name": name,
            "objective": _text(row.get("审计目标")),
            "assertions": _text(row.get("认定")),
            "status": _text(row.get("执行标记")) or "未执行",
            "executed_by": _text(row.get("执行人")),
            "planned": bool(row.get("已计划")),
            "audit_item": _text(row.get("审计项目")),
            "index_no": _text(row.get("索引号")),
            "result": "",
            "difference": "",
            "standards": [s["code"] for s in _standards_of(
                name, _text(row.get("审计目标")), _text(row.get("认定")))],
            "evidence_refs": [],
        })
    return cards


def _attachment_rows(attachments: Optional[list[dict[str, Any]]]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for item in attachments or []:
        doc_id = _text(item.get("doc_id"))
        if not doc_id:
            continue
        rows.append({
            "ref": f"DOC{len(rows) + 1}",
            "doc_id": doc_id,
            "file_name": _text(item.get("file_name")) or doc_id,
            "chars": int(item.get("chars") or 0),
            "needs_ocr": bool(item.get("needs_ocr")),
            "attached_at": _text(item.get("attached_at")),
        })
    return rows


def _gap_rows(sheet: dict[str, Any], meta: dict[str, Any],
              attachments: list[dict[str, Any]]) -> list[dict[str, Any]]:
    gaps: list[dict[str, Any]] = []
    flags = {
        "regions": bool(sheet.get("regions")),
        "cells": bool((sheet.get("cells") or {}).get("rowCount")),
        "detail": bool((sheet.get("derived") or {}).get("detail")),
        "summary": bool((sheet.get("derived") or {}).get("summary")),
        "programs": bool(sheet.get("programs")),
        "note": bool(sheet.get("note")),
    }
    for key, item, impact, action in _FLAG_GAPS:
        if flags.get(key):
            continue
        gaps.append({
            "ref": f"GAP{len(gaps) + 1}",
            "kind": "数据缺口",
            "item": item,
            "impact": impact,
            "action": action,
        })
    if not _text(meta.get("索引号")):
        gaps.append({
            "ref": f"GAP{len(gaps) + 1}",
            "kind": "数据缺口",
            "item": "底稿缺少索引号",
            "impact": "无法与程序表/勾稽规则建立关联",
            "action": "在底稿库补齐索引号；补前仅能人工编制",
        })
    if not attachments:
        gaps.append({
            "ref": f"GAP{len(gaps) + 1}",
            "kind": "资料缺口",
            "item": "未挂接客户资料（合同/发票/对账单等）",
            "impact": "审计证据仅来自账套派生，缺少外部书面证据",
            "action": "在「证据文档」上传并挂接到本底稿",
        })
    return gaps


def build_evidence_package(
    meta: dict[str, Any],
    sheet: dict[str, Any],
    attachments: list[dict[str, Any]],
    gaps: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """构造受控证据包：编号、类型、摘要、出处、可引用字段。"""
    items: list[dict[str, Any]] = [{
        "ref": "WP",
        "kind": "底稿元数据",
        "title": f"[{_text(meta.get('索引号')) or '—'}] {_text(meta.get('底稿名称'))}",
        "content": (
            f"类别：{_text(meta.get('工作底稿类别'))} / 二级：{_text(meta.get('二级分类'))}；"
            f"审计事项：{_text(meta.get('审计事项')) or '未提供'}；"
            f"文件夹：{_text(meta.get('文件夹')) or '未提供'}；"
            f"分类依据：{_text(meta.get('分类依据')) or '未提供'}"
        ),
        "source": "Workpaper 注册表 + 7 类分类器",
    }]

    for index, region in enumerate(sheet.get("regions") or [], start=1):
        value = region.get("value")
        text = _text(region.get("text"))
        body = (
            f"数值 {_money(value)}" if value is not None
            else (f"文本 {text}" if text else "空值")
        )
        items.append({
            "ref": f"R{index}",
            "kind": "命名区域",
            "title": _text(region.get("name")),
            "content": body,
            "source": "WorkPaperDataName（区域聚合，未因单元格编辑重算）",
        })

    summary = (sheet.get("derived") or {}).get("summary")
    if isinstance(summary, dict) and summary.get("row"):
        row = summary["row"]
        head = {
            key: row.get(key) for key in
            ("索引号", "报表项目", "审计事项", "期初未审", "期末未审",
             "调整借方", "调整贷方", "期末审定")
            if key in row
        }
        content = "；".join(
            f"{k} {_money(v) if isinstance(v, (int, float)) else _text(v)}"
            for k, v in head.items() if _text(v) or isinstance(v, (int, float))
        )
        items.append({
            "ref": "S1",
            "kind": "审定表",
            "title": _text(row.get("报表项目")) or _text(row.get("审计事项")) or "审定表行",
            "content": content or "审定表命中但无金额字段",
            "source": "build_audit_summary_sheet（未审→调整→审定）",
        })

    detail = (sheet.get("derived") or {}).get("detail")
    if isinstance(detail, dict) and detail.get("rows"):
        rows = detail["rows"][:5]
        lines = []
        for row in rows:
            lines.append("；".join(f"{k}={_text(v)}" for k, v in row.items() if _text(v)))
        items.append({
            "ref": "D1",
            "kind": "明细表",
            "title": f"{_text(detail.get('name') or detail.get('key')) or '明细表'}（前 {len(rows)} 行）",
            "content": " | ".join(lines) or "明细表命中但无可用行",
            "source": "build_detail_sheets（按底稿名精确命中）",
        })

    note = sheet.get("note")
    if isinstance(note, dict) and (_text(note.get("AuditNoteText")) or _text(note.get("Tip"))):
        items.append({
            "ref": "N1",
            "kind": "报表附注",
            "title": _text(note.get("AuditItemName")) or _text(note.get("AccountName")) or "附注",
            "content": _clip(note.get("AuditNoteText") or note.get("Tip"), 800),
            "source": "AuditNote（口径对照，仅供引用）",
        })

    for row in attachments:
        items.append({
            "ref": row["ref"],
            "kind": "客户资料",
            "title": row["file_name"],
            "content": (
                f"{row['chars']} 字"
                + ("，需 OCR（当前无可用文本）" if row["needs_ocr"] else "")
            ),
            "source": f"DocStore 附件 doc_id={row['doc_id']}（正文需经 /api/docs/item 获取）",
        })

    for row in gaps:
        items.append({
            "ref": row["ref"],
            "kind": "资料缺口",
            "title": row["item"],
            "content": f"影响：{row['impact']}；建议：{row['action']}",
            "source": "确定性缺口扫描（缺什么就写什么，不补示例）",
        })
    return items


def build_workspace(
    ledger: Any,
    workpaper_id: int,
    *,
    index: Any = None,
    cell_root: Optional[str] = None,
    attachments: Optional[list[dict[str, Any]]] = None,
    materiality: Optional[dict[str, Any]] = None,
    model: str = "",
    is_mock: bool = False,
) -> dict[str, Any]:
    """聚合单份底稿的方法/证据/AI 上下文。"""
    from workbench.engine.workpaper_report import (
        build_workpaper_index,
        build_workpaper_sheet,
    )

    frame = index if index is not None else build_workpaper_index(ledger)
    sheet = build_workpaper_sheet(ledger, workpaper_id, cell_root=cell_root, index=frame)
    meta = dict(sheet.get("meta") or {})
    if not meta:
        raise ValueError(f"底稿 ID {workpaper_id} 不在底稿注册表中")

    attachment_rows = _attachment_rows(attachments)
    gaps = _gap_rows(sheet, meta, attachment_rows)
    programs = _program_cards(sheet.get("programs") or [])

    objectives = sorted({_text(p.get("objective")) for p in programs if _text(p.get("objective"))})
    assertions = sorted({_text(p.get("assertions")) for p in programs if _text(p.get("assertions"))})

    standards = _standards_of(
        meta.get("底稿名称"), meta.get("审计事项"), meta.get("文件夹"),
        " ".join(p["name"] for p in programs),
        " ".join(objectives),
    )

    materiality_summary: dict[str, Any] = {}
    if materiality:
        config = materiality.get("config") or {}
        materiality_summary = {
            "confirmed": bool(materiality.get("confirmed")),
            "pm": config.get("pm"),
            "te": config.get("te"),
            "trivial": config.get("trivial"),
            "confirmed_by": _text(config.get("confirmed_by")),
            "confirmed_at": _text(config.get("confirmed_at")),
            "gate": materiality.get("gate") or {},
        }

    empty_reason = _text(sheet.get("empty_reason"))
    method_empty = []
    if not programs:
        method_empty.append(
            "该账套未提供本底稿的程序表（CheckListItem 无该索引号）；"
            "可按准则模板人工补充程序，系统不生成示例程序。"
        )
    if not objectives:
        method_empty.append("审计目标未提供（程序表无 Goals 字段）")
    if not assertions:
        method_empty.append("认定未提供（程序表无 Assertions 字段）")

    evidence_package = build_evidence_package(meta, sheet, attachment_rows, gaps)

    # 数据能力等级（D0–D3）与数据限制标注：沿用既有口径，只按实有数据判定
    from workbench.agents.constraints import evidence_limitation_annotations
    from workbench.assurance import EVIDENCE_LEVEL_DEFINITIONS, evidence_level_from_ledger

    try:
        evidence_level = evidence_level_from_ledger(ledger)
        data_limitations = evidence_limitation_annotations(
            ledger, evidence_level=evidence_level)
    except Exception:  # noqa: BLE001 - 等级判定失败不阻断工作区
        evidence_level, data_limitations = "", []
    level_definition = EVIDENCE_LEVEL_DEFINITIONS.get(evidence_level, {})

    return {
        "kind": "workpaper_workspace",
        "id": int(workpaper_id),
        "meta": {
            "id": meta.get("底稿ID"),
            "name": _text(meta.get("底稿名称")),
            "index_no": _text(meta.get("索引号")),
            "folder": _text(meta.get("文件夹")),
            "category": _text(meta.get("工作底稿类别")),
            "category_order": meta.get("工作底稿类别序号"),
            "subcategory": _text(meta.get("二级分类")),
            "classification_basis": _text(meta.get("分类依据")),
            "audit_item": _text(meta.get("审计事项")),
            "built_in": bool(meta.get("是否内置")),
            "preparer": _text(meta.get("编制人")),
            "prepare_date": _text(meta.get("编制日期")),
            "reviewer": _text(meta.get("复核人")),
            "review_date": _text(meta.get("复核日期")),
        },
        # 空白底稿的模板骨架（.exl 定义态的模板列/抬头/命名区域定义）。
        # 由 build_workpaper_sheet 一并算出，原样透传给右栏；只读展示、不含金额推断。
        "template": sheet.get("template"),
        "method": {
            "objectives": objectives,
            "assertions": assertions,
            "programs": programs,
            "standards": standards,
            "materiality": materiality_summary,
            "empty_reason": empty_reason,
            "empty_notes": method_empty,
        },
        "evidence": {
            "regions": [
                {
                    "name": _text(region.get("name")),
                    "value": region.get("value"),
                    "text": _text(region.get("text")),
                }
                for region in (sheet.get("regions") or [])
            ],
            "summary": (sheet.get("derived") or {}).get("summary"),
            "detail": (sheet.get("derived") or {}).get("detail"),
            "note": sheet.get("note"),
            "documents": attachment_rows,
            "gaps": gaps,
            "empty_reason": empty_reason,
            "level": evidence_level,
            "level_definition": level_definition,
            "data_limitations": data_limitations,
        },
        "ai": {
            "context": {
                "workpaper_id": int(workpaper_id),
                "workpaper": _text(meta.get("底稿名称")),
                "index_no": _text(meta.get("索引号")),
                "audit_item": _text(meta.get("审计事项")),
                "evidence_level": evidence_level,
                "evidence_count": len(evidence_package),
                "attachments": len(attachment_rows),
                "model": model,
                "is_mock": is_mock,
            },
            "actions": [
                {"key": "judge", "label": "生成审计判断"},
                {"key": "gaps", "label": "查找证据缺口"},
                {"key": "procedures", "label": "建议审计程序"},
                {"key": "conclusion", "label": "起草结论"},
            ],
            "evidence_package": evidence_package,
            "rules": [
                "数字只以确定性引擎结果为准，不得由模型推算金额",
                "只能引用证据包中真实存在的 ref",
                "文件名存在不等于证据充分；证据不足必须标记",
                "建议调整不得自动作为审定数，须经审计师确认",
                "MOCK 模式不得给出可采信结论",
            ],
            "empty_notes": method_empty,
        },
    }
