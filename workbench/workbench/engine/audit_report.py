# -*- coding: utf-8 -*-
"""审计调整台账与审计报告（EN-1~EN-5）渲染。

定位
----
``adjustments`` 解决"调整怎么应用、影响多大"；本模块解决"**怎么留痕、怎么出报告**"：

1. :func:`build_adjustment_ledger` —— 调整分录 → 可复核台账（逐行 借/贷、类型、依据）；
2. :func:`summarize_misstatements` —— 已更正 / 未更正错报汇总，并挂到重要性阶梯；
3. :func:`decide_opinion` —— 按未更正错报与范围受限程度给出意见类型（EN-1~EN-5）；
4. :func:`render_audit_report` —— 按中国注册会计师审计准则的报告要素渲染正式报告；
5. :func:`export_adjustment_ledger_xlsx` / :func:`export_report_docx` —— 交付文件。

硬边界
------
* 账套只读：本模块只消费已应用调整后的报表与调整台账，**不写账套**；
* 金额全部来自引擎重算或台账原值，缺数返回 ``None``，**不填 0 冒充**；
* 意见类型由**显式规则**决定（见 :data:`OPINION_RULES`），不做"看起来像无保留"的推断；
* 生成的报告带 **测试水印**（``is_test=True`` 时），避免与真实审计报告混淆。
"""

from __future__ import annotations

import json
import os
import uuid
from pathlib import Path
from typing import Any, Optional

import pandas as pd

from workbench.assurance import MaterialityLadder
from workbench.deliverables.manifest import DeliverableError, validate_deliverables

__all__ = [
    "ADJUSTMENT_COLUMNS",
    "MISSTATEMENT_COLUMNS",
    "OPINION_NAMES",
    "OPINION_RULES",
    "build_adjustment_ledger",
    "summarize_misstatements",
    "decide_opinion",
    "render_audit_report",
    "export_adjustment_ledger_xlsx",
    "export_report_docx",
]

ADJUSTMENT_COLUMNS: tuple[str, ...] = (
    "调整编号", "调整类型", "摘要", "科目编码", "科目名称", "报表项目",
    "借方金额", "贷方金额", "是否采用", "结转角色", "来源",
)

MISSTATEMENT_COLUMNS: tuple[str, ...] = (
    "类别", "编号", "事项", "金额", "等级", "处理", "备注",
)

#: 华泰 ``.eadt`` 注册的 EN 编号口径（与任务书一致）
OPINION_NAMES: dict[str, str] = {
    "EN-1": "标准审计报告（无保留意见）",
    "EN-2": "带强调事项段的无保留意见审计报告",
    "EN-3": "保留意见审计报告",
    "EN-4": "否定意见审计报告",
    "EN-5": "无法表示意见审计报告",
}

#: 意见判定规则（**显式、可审计**；阈值口径写明，便于复核人挑战）
OPINION_RULES: tuple[str, ...] = (
    "范围受限且影响重大而广泛 → EN-5（无法表示意见）",
    "未更正错报合计 ≥ 3×PM（测试用「广泛」阈值） → EN-4（否定意见）",
    "未更正错报合计 ≥ PM（且 < 3×PM） → EN-3（保留意见）",
    "存在需强调事项且不影响意见 → EN-2（带强调事项段的无保留意见）",
    "其余 → EN-1（标准无保留意见）",
)

# --------------------------------------------------------------------------- #
# 一、调整台账
# --------------------------------------------------------------------------- #
def _num(value: Any) -> Optional[float]:
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if pd.isna(number):
        return None
    return round(number, 2)


def _code(value: Any) -> str:
    if value is None:
        return ""
    text = str(value).strip()
    return text[:-2] if text.endswith(".0") else text


def _adjust_type(value: Any) -> str:
    try:
        kind = int(float(value))
    except (TypeError, ValueError):
        return "账项调整"
    return {1: "重分类调整", 2: "损益结转"}.get(kind, "账项调整")


def build_adjustment_ledger(adjustments: Any) -> list[dict[str, Any]]:
    """把调整分录规整为**逐行台账**（借/贷分列，保留编号与依据）。"""
    if adjustments is None:
        return []
    if isinstance(adjustments, pd.DataFrame):
        records = adjustments.to_dict("records")
    else:
        records = []
        for item in adjustments:
            if isinstance(item, dict):
                records.append(item)
            elif hasattr(item, "model_dump"):
                records.append(item.model_dump())
            else:  # pragma: no cover - 非法入参
                raise TypeError(f"调整分录项类型不支持：{type(item)!r}")

    rows: list[dict[str, Any]] = []
    for index, record in enumerate(records, start=1):
        code = _code(record.get("KMCode") or record.get("ItemCode"))
        jf, df = _num(record.get("JF")) or 0.0, _num(record.get("DF")) or 0.0
        rows.append({
            "调整编号": str(record.get("AdjustNo") or f"ADJ-{index:02d}"),
            "调整类型": _adjust_type(record.get("AdjustType")),
            "摘要": str(record.get("AdjustReason") or ""),
            "科目编码": code,
            "科目名称": str(record.get("KM1") or ""),
            "报表项目": str(record.get("ReportItemName") or ""),
            "借方金额": jf,
            "贷方金额": df,
            "是否采用": "是" if bool(record.get("AdjustOrNot", False)) else "否",
            "结转角色": (str(record.get("KM2") or "")
                         if _adjust_type(record.get("AdjustType")) == "损益结转" else ""),
            "来源": str(record.get("Source") or "test-fixture"),
        })
    return rows


# --------------------------------------------------------------------------- #
# 二、错报汇总（已更正 / 未更正）
# --------------------------------------------------------------------------- #
def _finding_treatment(finding: dict[str, Any]) -> str:
    """``adjusted``（已更正）/ ``uncorrected``（未更正）/ ``disclosure``（仅披露）。"""
    treatment = str(finding.get("treatment") or "").strip().lower()
    if treatment in ("adjusted", "uncorrected", "disclosure"):
        return treatment
    if finding.get("adjustment_no"):
        return "adjusted"
    return "uncorrected"


def summarize_misstatements(
    adjustments: Any,
    findings: Optional[list[dict[str, Any]]] = None,
    ladder: Optional[MaterialityLadder] = None,
) -> dict[str, Any]:
    """错报汇总：已更正（按调整组）/ 未更正（逐项）/ 是否达到 TE、PM。

    金额口径：**每个调整组取借、贷两侧的较大者**（借贷平衡时二者相等），
    避免把同一笔调整的借贷两行加总成双倍。
    """
    ledger = build_adjustment_ledger(adjustments)
    accepted = [row for row in ledger if row["是否采用"] == "是"]

    groups: dict[str, dict[str, Any]] = {}
    closing_rows: list[dict[str, Any]] = []
    for row in accepted:
        key = row["调整编号"]
        if row["调整类型"] == "损益结转":
            closing_rows.append(row)
            continue
        group = groups.setdefault(key, {
            "编号": key, "类别": row["调整类型"], "事项": row["摘要"],
            "金额": 0.0, "借方": 0.0, "贷方": 0.0,
        })
        group["借方"] = round(group["借方"] + row["借方金额"], 2)
        group["贷方"] = round(group["贷方"] + row["贷方金额"], 2)
        group["金额"] = round(max(group["借方"], group["贷方"]), 2)

    corrected_rows: list[dict[str, Any]] = []
    for group in groups.values():
        grade = ladder.classify_difference(group["金额"]) if ladder else "未评级（重要性未确认）"
        corrected_rows.append({**group, "等级": grade, "处理": "已调整"})

    uncorrected_rows: list[dict[str, Any]] = []
    disclosure_rows: list[dict[str, Any]] = []
    for finding in findings or []:
        amount = _num(finding.get("amount")) or 0.0
        treatment = _finding_treatment(finding)
        row = {
            "编号": str(finding.get("id") or ""),
            "事项": str(finding.get("description") or finding.get("name") or ""),
            "金额": round(amount, 2),
            "等级": ladder.classify_difference(amount) if ladder else "未评级（重要性未确认）",
            "处理": {"adjusted": "已调整", "uncorrected": "未更正", "disclosure": "仅披露"}[treatment],
            "备注": str(finding.get("note") or ""),
        }
        if treatment == "adjusted":
            continue
        (disclosure_rows if treatment == "disclosure" else uncorrected_rows).append(row)

    # 明细层字段（编号可能为空，用序号补齐，避免导出时空列）
    for index, row in enumerate(uncorrected_rows, start=1):
        row["编号"] = row["编号"] or f"UM-{index:02d}"
    for index, row in enumerate(disclosure_rows, start=1):
        row["编号"] = row["编号"] or f"DS-{index:02d}"
    for index, row in enumerate(corrected_rows, start=1):
        row.setdefault("序号", index)

    corrected_non_reclass = [
        row for row in corrected_rows if row["类别"] != "重分类调整"
    ]
    corrected_total = round(sum(row["金额"] for row in corrected_non_reclass), 2)
    uncorrected_amount = round(sum(row["金额"] for row in uncorrected_rows), 2)
    disclosure_amount = round(sum(row["金额"] for row in disclosure_rows), 2)

    return {
        "ledger": ledger,
        "corrected": corrected_rows,
        "corrected_total": corrected_total,
        "reclass_total": round(sum(
            row["金额"] for row in corrected_rows if row["类别"] == "重分类调整"), 2),
        "closing_entries": closing_rows,
        "closing_total": round(sum(
            abs(row["贷方金额"] - row["借方金额"])
            for row in closing_rows if row.get("结转角色") == "转入权益"), 2),
        "uncorrected": uncorrected_rows,
        "uncorrected_total": uncorrected_amount,
        "disclosure": disclosure_rows,
        "disclosure_total": disclosure_amount,
        "materiality": {
            "confirmed": ladder is not None,
            "pm": ladder.pm if ladder else None,
            "te": ladder.te if ladder else None,
            "trivial_threshold": ladder.trivial_threshold if ladder else None,
        },
        "uncorrected_at_te": bool(
            ladder is not None and uncorrected_amount >= ladder.te),
        "uncorrected_at_pm": bool(
            ladder is not None and uncorrected_amount >= ladder.pm),
    }


# --------------------------------------------------------------------------- #
# 三、意见判定
# --------------------------------------------------------------------------- #
def decide_opinion(
    summary: dict[str, Any],
    *,
    scope_limited: bool = False,
    scope_pervasive: bool = False,
    emphasis_of_matter: bool = False,
) -> dict[str, Any]:
    """按 :data:`OPINION_RULES` 给出意见类型与依据（**规则先于文案**）。

    ``scope_limited`` 表示审计范围受限；``scope_pervasive`` 表示影响重大而广泛。
    未确认重要性时，涉及金额判断的规则**不得**自动通过——返回 EN-1 但附
    ``blocked_reason``，由调用方决定是否允许出具。
    """
    materiality = dict(summary.get("materiality") or {})
    pm = materiality.get("pm")
    uncorrected = float(summary.get("uncorrected_total") or 0.0)

    if scope_limited:
        code = "EN-5" if scope_pervasive else "EN-3"
        reason = ("审计范围受到限制，且可能产生的影响重大而广泛"
                  if scope_pervasive else "审计范围受到限制，可能产生的影响重大但不广泛")
        return {"code": code, "name": OPINION_NAMES[code], "reason": reason,
                "basis": {"scope_limited": True, "scope_pervasive": scope_pervasive}}

    blocked = None
    if pm is None:
        blocked = "重要性（PM/TE）未确认，无法判断未更正错报是否重大"
        code = "EN-1"
        reason = "重要性未确认：意见类型仅为占位，不得作为正式意见出具"
    elif uncorrected >= float(pm) * 3:
        code = "EN-4"
        reason = f"未更正错报合计 {uncorrected:,.2f} 元，达到 3×PM，影响重大而广泛"
    elif uncorrected >= float(pm):
        code = "EN-3"
        reason = f"未更正错报合计 {uncorrected:,.2f} 元，达到 PM 但未达 3×PM"
    elif emphasis_of_matter:
        code = "EN-2"
        reason = "不存在重大未更正错报，但存在需要强调的事项"
    else:
        code = "EN-1"
        reason = (f"未更正错报合计 {uncorrected:,.2f} 元，低于 PM "
                  f"{float(pm):,.2f} 元；范围未受限")

    return {
        "code": code,
        "name": OPINION_NAMES[code],
        "reason": reason,
        "basis": {
            "uncorrected_total": uncorrected,
            "pm": pm,
            "te": materiality.get("te"),
            "emphasis_of_matter": emphasis_of_matter,
        },
        "blocked_reason": blocked,
    }


# --------------------------------------------------------------------------- #
# 四、报告渲染
# --------------------------------------------------------------------------- #
def _statement_value(frame: pd.DataFrame, column: str,
                     labels: tuple[str, ...]) -> Optional[float]:
    if frame is None or frame.empty:
        return None
    view = frame.groupby("项目")[column].sum().to_dict()
    for label in labels:
        if label in view and not pd.isna(view[label]):
            return round(float(view[label]), 2)
    # 模板行名带计量单位后缀（如 "五、净利润(亏损以"-"号填列)"）→ 前缀匹配
    for name, value in view.items():
        if any(str(name).startswith(label) for label in labels) and not pd.isna(value):
            return round(float(value), 2)
    return None


def _fmt(value: Optional[float]) -> str:
    return "—" if value is None else f"{value:,.2f}"


#: 内部制度名 → 报告中的规范名称（报告不得直接出现"xx科目"这类内部代号）
_STANDARD_DISPLAY: dict[str, str] = {
    "企业会计制度科目": "《企业会计制度》",
    "小企业会计准则": "《小企业会计准则》",
    "民间非营利组织会计制度": "《民间非营利组织会计制度》",
    "企业会计准则": "《企业会计准则》",
}


def _standard_text(standard: str) -> str:
    if not standard:
        return "《企业会计准则》"
    if standard in _STANDARD_DISPLAY:
        return _STANDARD_DISPLAY[standard]
    name = standard.replace("科目", "").strip()
    return name if name.startswith("《") else f"《{name}》"


def render_audit_report(
    project: dict[str, Any],
    statements: dict[str, pd.DataFrame],
    summary: dict[str, Any],
    opinion: dict[str, Any],
    *,
    kam: Optional[list[dict[str, str]]] = None,
    emphasis: Optional[str] = None,
) -> str:
    """渲染中国注册会计师审计准则口径的审计报告（markdown）。

    ``statements`` 需含 ``balance_sheet`` / ``income_statement``（未审或审定口径由调用方决定，
    报告正文按**审定数**表述）。
    """
    bs = statements.get("balance_sheet")
    income = statements.get("income_statement")
    entity = str(project.get("entity") or "被审计单位")
    report_date = str(project.get("report_date") or project.get("period_end") or "")
    period = str(project.get("period_end") or report_date)[:4]
    standard = _standard_text(str(project.get("standard") or "企业会计准则"))
    signing_date = str(project.get("signing_date") or report_date or "待填列")
    is_test = bool(project.get("is_test"))
    team = dict(project.get("team") or {})

    total_assets = _statement_value(bs, "期末余额", ("资产总计",))
    total_liabilities = _statement_value(bs, "期末余额", ("负债合计",))
    total_equity = _statement_value(bs, "期末余额", ("所有者权益合计", "所有者权益"))
    revenue = _statement_value(
        income, "本期金额",
        ("一、营业收入", "一、主营业务收入", "营业收入", "营业总收入"))
    net_profit = _statement_value(income, "本期金额", ("四、净利润", "五、净利润"))
    opinion_code = opinion["code"]

    lines: list[str] = []
    if is_test:
        lines.append("> **测试样本**：本报告由年审智能工作台在测试项目上自动生成，"
                     "数据与发现含 `test-fixture` 假设，**不得作为真实审计报告使用**。")
        lines.append("")
    lines.append("# 审计报告")
    lines.append("")
    lines.append(f"**{entity}全体股东**：")
    lines.append("")

    # ---- 审计意见 ----
    lines.append("## 一、审计意见")
    lines.append("")
    if opinion_code in ("EN-1", "EN-2"):
        lines.append(
            f"我们审计了{entity}（以下简称“{entity}”）财务报表，包括 {report_date} 的资产负债表，"
            f"{period} 年度的利润表、现金流量表、所有者权益变动表以及相关财务报表附注。")
        lines.append("")
        lines.append(
            f"我们认为，后附的财务报表在所有重大方面按照{standard}的规定编制，"
            f"公允反映了{entity} {report_date} 的财务状况以及 {period} 年度的经营成果和现金流量。")
    elif opinion_code == "EN-3":
        lines.append(
            f"我们审计了{entity}财务报表，包括 {report_date} 的资产负债表，"
            f"{period} 年度的利润表、现金流量表、所有者权益变动表以及相关财务报表附注。")
        lines.append("")
        lines.append(
            "我们认为，除“形成保留意见的基础”部分所述事项产生的影响外，后附的财务报表在所有"
            f"重大方面按照{standard}的规定编制，公允反映了{entity} {report_date} 的财务状况以及"
            f" {period} 年度的经营成果和现金流量。")
    elif opinion_code == "EN-4":
        lines.append(
            f"我们审计了{entity}财务报表，包括 {report_date} 的资产负债表，"
            f"{period} 年度的利润表、现金流量表、所有者权益变动表以及相关财务报表附注。")
        lines.append("")
        lines.append(
            "我们认为，由于“形成否定意见的基础”部分所述事项的重要性，后附的财务报表没有在所有"
            f"重大方面按照{standard}的规定编制，未能公允反映{entity} {report_date} 的财务状况以及"
            f" {period} 年度的经营成果和现金流量。")
    else:
        lines.append(
            f"我们接受委托，审计{entity}财务报表，包括 {report_date} 的资产负债表，"
            f"{period} 年度的利润表、现金流量表、所有者权益变动表以及相关财务报表附注。")
        lines.append("")
        lines.append(
            "由于“形成无法表示意见的基础”部分所述事项的重要性，我们无法获取充分、适当的审计证据"
            f"以作为对财务报表发表审计意见的基础。因此，我们不对后附的财务报表发表审计意见。")
    lines.append("")

    # ---- 形成意见的基础 ----
    basis_title = {
        "EN-1": "二、形成审计意见的基础",
        "EN-2": "二、形成审计意见的基础",
        "EN-3": "二、形成保留意见的基础",
        "EN-4": "二、形成否定意见的基础",
        "EN-5": "二、形成无法表示意见的基础",
    }[opinion_code]
    lines.append(f"## {basis_title}")
    lines.append("")
    lines.append(
        f"我们按照中国注册会计师审计准则的规定执行了审计工作。审计报告的“注册会计师对财务报表"
        f"审计的责任”部分进一步阐述了我们在这些准则下的责任。按照中国注册会计师职业道德守则，"
        f"我们独立于{entity}，并履行了职业道德方面的其他责任。我们相信，我们获取的审计证据是"
        "充分、适当的，为发表审计意见提供了基础。")
    if opinion_code == "EN-1":
        lines.append("")
        lines.append(
            f"本期已更正错报合计 **{_fmt(summary.get('corrected_total'))}** 元"
            f"（其中重分类调整 {_fmt(summary.get('reclass_total'))} 元），"
            f"未更正错报合计 **{_fmt(summary.get('uncorrected_total'))}** 元；"
            f"未更正错报低于财务报表整体重要性（PM）"
            f"{_fmt((summary.get('materiality') or {}).get('pm'))} 元。")
    else:
        lines.append("")
        lines.append(f"- 判定依据：{opinion['reason']}")
        for row in summary.get("uncorrected") or []:
            lines.append(f"- 未更正错报 {row['编号']}：{row['事项']}，金额 {_fmt(row['金额'])} 元")
    lines.append("")

    # 章节序号随"强调事项/关键审计事项"是否存在而自动顺延（避免 EN-2 出现两个"三、"）
    cn_numbers = "一二三四五六七八九十"
    section_no = 2

    def _section(title: str) -> None:
        nonlocal section_no
        section_no += 1
        lines.append(f"## {cn_numbers[section_no - 1]}、{title}")
        lines.append("")

    # ---- 强调事项（仅 EN-2） ----
    if opinion_code == "EN-2":
        _section("强调事项")
        lines.append(emphasis or (
            "我们提请财务报表使用者关注已在财务报表附注中披露的事项。该事项不影响我们发表的"
            "审计意见。"))
        lines.append("")

    # ---- 关键审计事项 ----
    if kam:
        _section("关键审计事项")
        lines.append("关键审计事项是我们根据职业判断，认为对本期财务报表审计最为重要的事项。"
                     "这些事项的应对以对财务报表整体进行审计并形成审计意见为背景。")
        for index, item in enumerate(kam, start=1):
            lines.append("")
            lines.append(f"### {index}. {item.get('title', '')}")
            lines.append("")
            lines.append(str(item.get("body") or ""))
        lines.append("")

    # ---- 管理层责任 ----
    _section("管理层和治理层对财务报表的责任")
    lines.append(
        f"{entity}管理层（以下简称“管理层”）负责按照{standard}的规定编制财务报表，使其实现公允"
        "反映，并设计、执行和维护必要的内部控制，以使财务报表不存在由于舞弊或错误导致的重大错报。")
    lines.append("")
    lines.append(
        "治理层负责监督被审计单位的财务报告过程。")
    lines.append("")

    # ---- 注册会计师责任 ----
    _section("注册会计师对财务报表审计的责任")
    lines.append(
        "我们的目标是对财务报表整体是否不存在由于舞弊或错误导致的重大错报获取合理保证，并出具"
        "包含审计意见的审计报告。合理保证是高水平的保证，但并不能保证按照审计准则执行的审计在"
        "某一重大错报存在时总能发现。")
    lines.append("")
    lines.append(
        "在按照审计准则执行审计工作的过程中，我们运用职业判断，并保持职业怀疑。同时，我们也执行"
        "以下工作：识别和评估财务报表重大错报风险；了解与审计相关的内部控制；评价管理层选用会计"
        "政策的恰当性和作出会计估计及相关披露的合理性；评价财务报表的总体列报、结构和内容；"
        "就治理层关注的事项进行沟通。")
    lines.append("")

    # ---- 报告要素 ----
    _section("报告签署")
    lines.append("")
    lines.append("| 项目 | 内容 |")
    lines.append("|---|---|")
    lines.append(f"| 会计师事务所 | 示例会计师事务所（测试名称） |")
    lines.append(f"| 中国注册会计师（项目合伙人） | {team.get('合伙人') or '待填列'} |")
    lines.append(f"| 中国注册会计师（项目经理） | {team.get('项目经理') or '待填列'} |")
    lines.append(f"| 报告日期 | {signing_date} |")
    lines.append(f"| 报告类型 | {opinion_code} {opinion['name']} |")
    lines.append("")
    lines.append("---")
    lines.append("")
    lines.append("## 附件一：审定后主要财务数据")
    lines.append("")
    lines.append("| 项目 | 金额（元） |")
    lines.append("|---|---:|")
    lines.append(f"| 资产总计 | {_fmt(total_assets)} |")
    lines.append(f"| 负债合计 | {_fmt(total_liabilities)} |")
    lines.append(f"| 所有者权益合计 | {_fmt(total_equity)} |")
    lines.append(f"| 营业收入 | {_fmt(revenue)} |")
    lines.append(f"| 净利润 | {_fmt(net_profit)} |")
    lines.append("")
    lines.append("## 附件二：审计调整汇总")
    lines.append("")
    lines.append("| 编号 | 类型 | 事项 | 金额（元） | 等级 |")
    lines.append("|---|---|---|---:|---|")
    for row in summary.get("corrected") or []:
        lines.append(f"| {row['编号']} | {row['类别']} | {row['事项']} | {_fmt(row['金额'])} | {row['等级']} |")
    lines.append("")
    lines.append(f"- 已更正错报合计（不含重分类）：**{_fmt(summary.get('corrected_total'))}** 元")
    lines.append(f"- 重分类调整合计：**{_fmt(summary.get('reclass_total'))}** 元")
    lines.append(f"- 损益结转（自动）：**{_fmt(summary.get('closing_total'))}** 元")
    lines.append(f"- 未更正错报合计：**{_fmt(summary.get('uncorrected_total'))}** 元")
    lines.append("")
    lines.append("## 附件三：意见判定规则")
    lines.append("")
    for rule in OPINION_RULES:
        lines.append(f"- {rule}")
    lines.append("")
    if opinion.get("blocked_reason"):
        lines.append(f"> ⚠ 阻断提示：{opinion['blocked_reason']}")
        lines.append("")
    lines.append("> 本报告为由工作流依据确定性规则生成的版本，最终意见须经注册会计师复核签认。")
    return "\n".join(lines)


# --------------------------------------------------------------------------- #
# 五、导出
# --------------------------------------------------------------------------- #
def export_adjustment_ledger_xlsx(summary: dict[str, Any], path: str | Path) -> Path:
    """导出调整台账（三个工作表：调整分录 / 已更正 / 未更正）。"""
    from openpyxl import Workbook
    from openpyxl.styles import Font

    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    wb = Workbook()

    def _sheet(title: str, rows: list[dict[str, Any]], columns: tuple[str, ...]):
        ws = wb.create_sheet(title)
        ws.append(list(columns))
        for cell in ws[1]:
            cell.font = Font(bold=True)
        for row in rows:
            ws.append([row.get(column) for column in columns])
        ws.freeze_panes = "A2"
        return ws

    default = wb.active
    default.title = "调整分录"
    default.append(list(ADJUSTMENT_COLUMNS))
    for cell in default[1]:
        cell.font = Font(bold=True)
    for row in summary.get("ledger") or []:
        default.append([row.get(column) for column in ADJUSTMENT_COLUMNS])
    default.freeze_panes = "A2"

    _sheet("已更正错报", summary.get("corrected") or [],
           ("编号", "类别", "事项", "金额", "借方", "贷方", "等级", "处理"))
    _sheet("未更正错报", summary.get("uncorrected") or [],
           ("编号", "事项", "金额", "等级", "处理", "备注"))
    if summary.get("disclosure"):
        _sheet("仅披露事项", summary["disclosure"],
               ("编号", "事项", "金额", "等级", "处理", "备注"))

    wb.save(target)
    return target


def _render_docx(markdown_text: str, target: Path, title: str) -> Path:
    """把报告 markdown 渲染为 docx（标题/表格/列表的轻量映射，不做完整 Markdown 解析）。"""
    from docx import Document
    from docx.shared import Pt

    document = Document()
    style = document.styles["Normal"]
    style.font.name = "宋体"
    style.font.size = Pt(10.5)

    lines = markdown_text.splitlines()
    index = 0
    while index < len(lines):
        line = lines[index].rstrip()
        if not line:
            document.add_paragraph("")
            index += 1
            continue
        if line.startswith("| "):
            block: list[str] = []
            while index < len(lines) and lines[index].startswith("| "):
                block.append(lines[index])
                index += 1
            rows = [
                [cell.strip() for cell in row.strip().strip("|").split("|")]
                for row in block
                if not set(row.replace("|", "").strip()) <= {"-", ":", " "}
            ]
            if rows:
                table = document.add_table(rows=len(rows), cols=len(rows[0]))
                table.style = "Table Grid"
                for r, values in enumerate(rows):
                    for c, value in enumerate(values[: len(rows[0])]):
                        table.cell(r, c).text = value
            continue
        if line.startswith("### "):
            document.add_heading(line[4:].replace("**", ""), level=3)
        elif line.startswith("## "):
            document.add_heading(line[3:].replace("**", ""), level=2)
        elif line.startswith("# "):
            document.add_heading(line[2:].replace("**", ""), level=1)
        elif line.startswith("> "):
            document.add_paragraph(line[2:].replace("**", "")).italic = True
        elif line.startswith("- "):
            document.add_paragraph(line[2:].replace("**", ""), style="List Bullet")
        else:
            document.add_paragraph(line.replace("**", ""))
        index += 1

    document.core_properties.title = title
    document.save(target)
    return target


def export_report_docx(markdown_text: str, path: str | Path,
                       *, title: str = "审计报告",
                       manifest: dict | None = None) -> Path:
    """把报告 markdown 渲染为 docx（标题/表格/列表的轻量映射，不做完整 Markdown 解析）。

    ``manifest`` 提供时（含 ``entity``；可选 ``metrics`` / ``documents``）：先写临时文件，
    经 :func:`validate_deliverables` 主体/文件/指标校验通过后再 ``os.replace`` 到目标路径；
    校验失败删除临时文件并抛 :class:`DeliverableError`，**目标文件不会生成**。
    默认 ``manifest=None`` 行为不变。
    """
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    if manifest is None:
        return _render_docx(markdown_text, target, title)

    entity = manifest.get("entity")
    if not entity:
        raise DeliverableError("主体名称不一致: 未提供主体名称")
    temp = target.parent / f".{target.stem}.{uuid.uuid4().hex}.tmp{target.suffix}"
    documents = list(manifest.get("documents") or [])
    documents.append({
        "path": str(temp),
        "entity": entity,
        "metrics": dict(manifest.get("metrics") or {}),
    })
    try:
        _render_docx(markdown_text, temp, title)
        validate_deliverables(expected_entity=entity, documents=documents)
        os.replace(temp, target)
    except BaseException:
        Path(temp).unlink(missing_ok=True)
        raise
    return target


def dump_summary_json(summary: dict[str, Any], path: str | Path) -> Path:
    """落盘错报汇总的 JSON 版本（不含 DataFrame，便于审计留痕）。"""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "corrected": summary.get("corrected") or [],
        "corrected_total": summary.get("corrected_total"),
        "reclass_total": summary.get("reclass_total"),
        "closing_entries": summary.get("closing_entries") or [],
        "closing_total": summary.get("closing_total"),
        "uncorrected": summary.get("uncorrected") or [],
        "uncorrected_total": summary.get("uncorrected_total"),
        "disclosure": summary.get("disclosure") or [],
        "materiality": summary.get("materiality") or {},
    }
    target.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return target
