# -*- coding: utf-8 -*-
"""P-04 分析程序归档：把 25 项审计分析逐项导出为可归档 xlsx。

可信链口径：

1. 每项分析直接调用 :mod:`workbench.engine.analysis` 的实现，数据取自账套原始行重算；
2. 0 行结果照实导出（保留口径说明），不以示例数或 0 补足；
3. 单项异常只记录该项，不中断整批；``AnalysisError`` 与其他异常均逐项入账。
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any

import pandas as pd
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from workbench.engine.analysis import (
    AnalysisError,
    AnalysisResult,
    AuditAnalysis,
    list_analyses,
)
from workbench.programs.common import (
    STATUS_COMPUTED,
    STATUS_NEEDS_INPUT,
    STATUS_PARTIAL,
    ProgramResult,
)
from workbench.utils import safe_filename

PROGRAM_ID = "P-04"
PROGRAM_NAME = "分析程序归档（25 项）"
DEFAULT_OUTPUT_DIR = "程序执行/分析程序"

_HEADER_FILL = PatternFill("solid", fgColor="1A5276")
_HEADER_FONT = Font(bold=True, color="FFFFFF")


def run(ledger: Any, *, inputs: dict | None = None) -> ProgramResult:
    """逐项执行 25 项分析并各导出一张 xlsx。"""
    inputs = dict(inputs or {})
    out_dir = Path(inputs.get("输出目录") or DEFAULT_OUTPUT_DIR)
    out_dir.mkdir(parents=True, exist_ok=True)

    try:
        analysis = AuditAnalysis.from_ledger(ledger)
    except Exception as exc:  # 账套结构不完整：如实告知，不编造结果
        return ProgramResult(
            program_id=PROGRAM_ID, name=PROGRAM_NAME, status=STATUS_NEEDS_INPUT,
            notes=[f"分析引擎初始化失败：{type(exc).__name__}: {exc}"],
            missing_inputs=["账套数据（vouchers / balances / accounts）"],
        )

    index_rows: list[dict[str, Any]] = []
    error_rows: list[dict[str, Any]] = []
    empty_count = 0
    exported = 0
    items = list_analyses()

    for seq, (menu, method_name) in enumerate(items, start=1):
        path = out_dir / f"{seq:02d}_{safe_filename(menu)}.xlsx"
        try:
            result = _call(analysis, menu, method_name)
            export_one(result, path, title=menu)
            rows = int(len(result.frame))
            if rows == 0:
                empty_count += 1
            exported += 1
            index_rows.append({
                "序号": seq, "分析程序": menu, "方法": method_name, "行数": rows,
                "状态": "已导出", "文件": path.name,
                "口径摘要": _digest(result.attrs),
            })
        except AnalysisError as exc:
            error_rows.append({"分析程序": menu, "异常类型": "AnalysisError", "说明": str(exc)})
            index_rows.append({
                "序号": seq, "分析程序": menu, "方法": method_name, "行数": 0,
                "状态": "执行失败", "文件": "", "口径摘要": _clip(str(exc), 120),
            })
        except Exception as exc:  # 单项失败不得中断整批；类型与原因如实入账
            error_rows.append({
                "分析程序": menu, "异常类型": type(exc).__name__, "说明": str(exc)})
            index_rows.append({
                "序号": seq, "分析程序": menu, "方法": method_name, "行数": 0,
                "状态": "执行失败", "文件": "", "口径摘要": _clip(str(exc), 120),
            })

    status = STATUS_PARTIAL if error_rows else STATUS_COMPUTED
    notes = [
        f"输出目录：{out_dir}",
        f"导出张数 {exported}/{len(items)}；0 行项数 {empty_count}；异常项数 {len(error_rows)}",
        "0 行项不等于执行失败：账套缺该维度或无发生额，口径见各表第 2–3 行说明",
        "分析结果已可归档，但不替代实质性程序（函证、监盘、检查等仍需单独执行）",
    ]
    if error_rows:
        notes.append(
            "存在异常项：" + "、".join(row["分析程序"] for row in error_rows)
            + "；已导出项不受影响，异常项需排查后重跑")

    return ProgramResult(
        program_id=PROGRAM_ID, name=PROGRAM_NAME, status=status,
        tables={
            "分析程序索引": pd.DataFrame(index_rows, columns=[
                "序号", "分析程序", "方法", "行数", "状态", "文件", "口径摘要"]),
            "执行异常": pd.DataFrame(error_rows, columns=[
                "分析程序", "异常类型", "说明"]),
        },
        summary={
            "输出目录": str(out_dir),
            "分析项数": len(items),
            "导出张数": exported,
            "0 行项数": empty_count,
            "异常项数": len(error_rows),
        },
        missing_inputs=[],
        notes=notes,
    )


def export_one(result: AnalysisResult, path: str | Path, *, title: str = "") -> Path:
    """把单张分析结果导出为 xlsx：第 1 行标题、第 2–3 行口径、第 4 行表头、第 5 行起数据。"""
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)

    frame = result.frame if isinstance(result.frame, pd.DataFrame) else pd.DataFrame()
    columns = list(frame.columns) if len(frame.columns) else ["（无数据）"]
    width = max(1, len(columns))
    last_col = get_column_letter(width)

    wb = Workbook()
    ws = wb.active
    ws.title = "分析结果"
    ws["A1"] = title or result.name
    ws["A1"].font = Font(bold=True, size=14)
    ws.merge_cells(f"A1:{last_col}1")

    for row_index, line in enumerate(_caliber_lines(result.attrs), start=2):
        cell = ws.cell(row=row_index, column=1, value=line)
        cell.alignment = Alignment(vertical="top", wrap_text=True)
        ws.merge_cells(start_row=row_index, start_column=1,
                       end_row=row_index, end_column=width)
        ws.row_dimensions[row_index].height = max(16, 15 * (len(line) // 80 + 1))

    for col_index, column in enumerate(columns, start=1):
        cell = ws.cell(row=4, column=col_index, value=str(column))
        cell.fill = _HEADER_FILL
        cell.font = _HEADER_FONT
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)

    start_row = 5
    if len(frame):
        for row_index, (_, record) in enumerate(frame.iterrows(), start=start_row):
            for col_index, column in enumerate(columns, start=1):
                ws.cell(row=row_index, column=col_index,
                        value=_cell(record.get(column) if column in frame.columns else ""))
    else:
        ws.cell(row=start_row, column=1, value="（本表无数据：原因见第 2–3 行口径说明）")

    for col_index, column in enumerate(columns, start=1):
        sample = [str(column)] + [str(v) for v in frame[column].head(30).tolist()] \
            if column in frame.columns else [str(column)]
        longest = max((len(s.encode("gbk", errors="ignore")) for s in sample), default=8)
        ws.column_dimensions[get_column_letter(col_index)].width = min(42, max(10, longest / 1.6))
    ws.freeze_panes = "A5"

    wb.save(out)
    return out


# --------------------------------------------------------------------------- #
# 内部工具
# --------------------------------------------------------------------------- #
def _call(analysis: AuditAnalysis, menu: str, method_name: str) -> AnalysisResult:
    """按菜单名调用分析方法；「往来户总帐 / 明细帐」共用方法，按菜单名区分口径。"""
    func = getattr(analysis, method_name)
    if method_name == "counterparty_ledger":
        return func(detail=(menu == "往来户明细帐"))
    return func()


def _caliber_lines(attrs: dict[str, Any]) -> list[str]:
    """把 attrs 压成两行口径：第 1 行键值、第 2 行说明（notes）。"""
    items: list[str] = []
    notes: list[str] = []
    for key, value in (attrs or {}).items():
        if key == "notes":
            notes = [str(v) for v in (value or [])]
            continue
        if isinstance(value, dict):
            items.append(f"{key}=字典 {len(value)} 项")
        elif isinstance(value, (list, tuple)):
            items.append(f"{key}={len(value)} 条")
        elif isinstance(value, (pd.Timestamp, datetime)):
            items.append(f"{key}={value.strftime('%Y-%m-%d')}")
        else:
            items.append(f"{key}={value}")
    line1 = "口径：" + ("；".join(items) if items else "（引擎未声明额外口径）")
    line2 = "说明：" + ("；".join(notes) if notes else "（无）")
    return [_clip(line1), _clip(line2)]


def _digest(attrs: dict[str, Any], limit: int = 160) -> str:
    """索引页的口径摘要（优先取「口径 / 数据源 / 制度」等键）。"""
    keys = ("口径", "数据源", "制度", "基准日", "维度")
    parts: list[str] = []
    for key in keys:
        if key in (attrs or {}):
            parts.append(f"{key}={attrs[key]}")
    if not parts:
        parts = [f"{k}={v}" for k, v in (attrs or {}).items()
                 if k != "notes" and not isinstance(v, (dict, list, tuple))][:3]
    return _clip("；".join(parts), limit)


def _clip(text: str, limit: int = 900) -> str:
    text = str(text)
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _cell(value: Any) -> Any:
    if isinstance(value, (pd.Timestamp, datetime)):
        return value.strftime("%Y-%m-%d")
    if hasattr(value, "item"):
        try:
            return value.item()
        except (AttributeError, ValueError):
            return str(value)
    return value
