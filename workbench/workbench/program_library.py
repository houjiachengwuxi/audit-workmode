# -*- coding: utf-8 -*-
"""标准审计程序库：方法论模板加载、科目匹配与程序表写入。

定位
----
* 本库是**事务所方法论模板**，不是客户证据，也不代表程序已执行；
* 项目组必须按风险评估结果裁剪，执行后填写执行人、日期并形成结论；
* 账套自带 ``CheckListItem`` 时优先使用账套程序，本库只作为无程序库时的
  可追溯起点，来源列会写明库编号与“需项目裁剪”。

文件：``workbench/rules/programs/standard_programs.json``。
"""
from __future__ import annotations

import json
from copy import copy
from pathlib import Path
from typing import Any, Iterable, Mapping

from openpyxl.styles import Alignment, Font, PatternFill

LIBRARY_PATH = Path(__file__).resolve().parent / "rules" / "programs" / "standard_programs.json"
SCHEMA = "auditpine.program_library/1"
YELLOW = "FFFFF2CC"

_PROGRAM_COLUMNS = ("序号", "审计目标", "审计程序", "适用与否",
                   "工作底稿索引", "执行人", "日期", "来源")


class ProgramLibraryError(ValueError):
    """程序库非法或无法匹配科目。"""


def load_library(path: str | Path | None = None) -> dict[str, Any]:
    target = Path(path) if path else LIBRARY_PATH
    if not target.is_file():
        raise ProgramLibraryError(f"程序库文件不存在：{target}")
    data = json.loads(target.read_text(encoding="utf-8"))
    errors = validate_library(data)
    if errors:
        raise ProgramLibraryError("；".join(errors))
    return data


def validate_library(data: Any) -> list[str]:
    errors: list[str] = []
    if not isinstance(data, dict):
        return ["程序库必须是 JSON 对象"]
    if data.get("schema") != SCHEMA:
        errors.append(f"schema 必须是 {SCHEMA}")
    for key in ("library_id", "name", "source", "source_note"):
        if not str(data.get(key) or "").strip():
            errors.append(f"缺少 {key}")
    categories = data.get("categories")
    if not isinstance(categories, dict) or not categories:
        errors.append("categories 不能为空")
        return errors
    seen_codes: set[str] = set()
    for key, category in categories.items():
        if not isinstance(category, dict):
            errors.append(f"category {key} 必须是对象")
            continue
        if not str(category.get("name") or "").strip():
            errors.append(f"category {key} 缺少 name")
        codes = category.get("codes") or []
        if not isinstance(codes, list) or not codes:
            errors.append(f"category {key} 缺少 codes")
        for code in codes:
            text = str(code).strip()
            if text in seen_codes:
                errors.append(f"科目 {text} 重复归入多个类别")
            seen_codes.add(text)
        procedures = category.get("procedures") or []
        if not procedures:
            errors.append(f"category {key} 缺少 procedures")
        for index, item in enumerate(procedures):
            for field in ("objective", "procedure", "applicable"):
                if not str(item.get(field) or "").strip():
                    errors.append(f"{key}.procedures[{index}] 缺少 {field}")
            if not isinstance(item.get("refs") or [], list):
                errors.append(f"{key}.procedures[{index}].refs 必须是数组")
    for code, extras in (data.get("subject_extras") or {}).items():
        if code not in seen_codes:
            errors.append(f"subject_extras 科目 {code} 不在任何类别中")
        if not isinstance(extras, list):
            errors.append(f"subject_extras[{code}] 必须是数组")
    return errors


def _category_of(code: str, library: Mapping[str, Any]) -> tuple[str, dict[str, Any]]:
    text = str(code or "").strip()
    for key, category in (library.get("categories") or {}).items():
        if text in {str(item) for item in category.get("codes") or []}:
            return key, category
    # 未登记科目：按一级科目首位兜底，仍标明“未匹配”，由人工裁剪
    fallback = {"1": "other", "2": "liability", "3": "equity",
                "4": "inventory", "5": "cost"}.get(text[:1], "other")
    return fallback, (library.get("categories") or {}).get(fallback) or {}


def procedures_for(code: str, *, library: Mapping[str, Any] | None = None,
                   name: str = "") -> list[dict[str, Any]]:
    """返回某科目的标准程序（类别基线 + 科目补充），按程序文本去重。"""
    lib = library or load_library()
    key, category = _category_of(code, lib)
    items = list(category.get("procedures") or [])
    items.extend((lib.get("subject_extras") or {}).get(str(code)) or [])
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in items:
        text = str(item.get("procedure") or "").strip()
        if not text or text in seen:
            continue
        seen.add(text)
        out.append({**item, "category": key, "category_name": category.get("name") or name})
    return out


def source_label(library: Mapping[str, Any] | None = None) -> str:
    lib = library or load_library()
    return f"{lib.get('library_id')}（方法论模板，需项目裁剪）"


def build_rows(code: str, *, ref_index: Mapping[str, str] | None = None,
               library: Mapping[str, Any] | None = None,
               name: str = "",
               executor: str = "待执行", date_text: str = "待填列") -> list[dict[str, str]]:
    """把标准程序转成程序表行；不填执行结果、不代写结论。"""
    lib = library or load_library()
    refs = dict(ref_index or {})
    rows: list[dict[str, str]] = []
    for seq, item in enumerate(procedures_for(code, library=lib, name=name), start=1):
        index_refs = [refs[key] for key in item.get("refs") or [] if refs.get(key)]
        rows.append({
            "序号": str(seq),
            "审计目标": str(item.get("objective") or ""),
            "审计程序": str(item.get("procedure") or ""),
            "适用与否": str(item.get("applicable") or "适用"),
            "工作底稿索引": "、".join(dict.fromkeys(index_refs)) or "—",
            "执行人": executor,
            "日期": date_text,
            "来源": source_label(lib),
        })
    return rows


def _find_header_row(ws: Any) -> int:
    for row in range(1, min(int(ws.max_row or 0), 12) + 1):
        values = [str(ws.cell(row=row, column=col).value or "").strip()
                  for col in range(1, 9)]
        if values[0] == "序号" and "审计程序" in values[2]:
            return row
    raise ProgramLibraryError("程序表未找到表头行（序号/审计程序）")


def _find_footer_row(ws: Any, data_start: int) -> int | None:
    for row in range(data_start, int(ws.max_row or 0) + 1):
        text = str(ws.cell(row=row, column=1).value or "").strip()
        if text.startswith(("审计结论", "说明：")):
            return row
    return None


def write_program_rows(ws: Any, rows: Iterable[Mapping[str, str]], *,
                       note: str = "") -> int:
    """把程序行写入工作表，保留表头并移动结论/说明段；返回写入行数。"""
    items = list(rows)
    header_row = _find_header_row(ws)
    data_start = header_row + 1
    footer_row = _find_footer_row(ws, data_start)
    data_end = (footer_row - 1) if footer_row else int(ws.max_row or data_start)
    existing = max(0, data_end - data_start + 1)

    # 记录首行样式（占位行通常已带浅黄与边框）
    styles: dict[int, dict[str, Any]] = {}
    for col in range(1, 9):
        cell = ws.cell(row=data_start, column=col)
        styles[col] = {
            "font": copy(cell.font),
            "fill": copy(cell.fill),
            "border": copy(cell.border),
            "alignment": copy(cell.alignment),
            "number_format": cell.number_format,
        }

    if existing:
        ws.delete_rows(data_start, existing)
    ws.insert_rows(data_start, len(items))

    for offset, row in enumerate(items):
        excel_row = data_start + offset
        for col, key in enumerate(_PROGRAM_COLUMNS, start=1):
            cell = ws.cell(row=excel_row, column=col)
            cell.value = row.get(key, "")
            cell.font = styles[col]["font"]
            cell.border = styles[col]["border"]
            cell.alignment = Alignment(wrap_text=True, vertical="center")
            cell.number_format = styles[col]["number_format"]
            cell.fill = PatternFill("solid", fgColor=YELLOW)

    conclusion_row = data_start + len(items)
    note_row = conclusion_row + 1
    conclusion = ws.cell(row=conclusion_row, column=1)
    if "审计结论" not in str(conclusion.value or ""):
        conclusion.value = "审计结论："
    conclusion.font = Font(bold=True)
    note_cell = ws.cell(row=note_row, column=1)
    note_cell.value = note or (
        "来源：标准审计程序库（方法论模板，非客户证据）。请项目组按风险评估裁剪；"
        "执行后填写执行人、日期并形成审计结论。")
    note_cell.font = Font(size=9, color="FF808080")
    ws.print_area = f"A1:H{max(int(ws.max_row or 0), note_row)}"
    return len(items)
