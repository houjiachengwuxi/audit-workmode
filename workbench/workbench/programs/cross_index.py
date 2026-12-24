"""P-02 底稿交叉索引与存在性校验。

输入是底稿生成器产出的 ``底稿索引.json``（list[dict]，实测字段：
底稿编号/索引号/科目/科目名称/报表项目/底稿类型/母版/文件/行数/状态）。
本程序只做「索引内部一致性」校验与引用串生成，不臆造底稿：

* 引用关系来自索引行内的引用字段（``引用``/``引用底稿``/``引用编号``，若有），
  以及审定表对同科目明细表/函证/程序表/凭证抽查底稿的显式引用；
* 引用的底稿编号在索引中不存在 → 「引用缺失」，程序状态置 ``partial``；
* 未提供索引时置 ``needs_input``，只输出空表头。
"""

from __future__ import annotations

import json
import re
from collections import Counter
from pathlib import Path
from typing import Any

import pandas as pd

from workbench.programs.common import (
    PAYABLE_PREFIXES,
    RECEIVABLE_PREFIXES,
    ProgramInputError,
    ProgramResult,
    STATUS_COMPUTED,
    STATUS_NEEDS_INPUT,
    STATUS_PARTIAL,
    text,
)

#: 底稿类型（英文）→ 中文标签；顺序即引用串顺序
KIND_LABELS = (
    ("detail", "明细表"),
    ("confirmation", "函证"),
    ("program", "程序表"),
    ("voucher_test", "凭证抽查"),
)
KIND_TO_COLUMN = {"audit": "审定表", "detail": "明细表", "confirmation": "函证",
                  "program": "程序表", "voucher_test": "凭证抽查"}
REF_KEYS = ("引用", "引用底稿", "引用编号")
#: 底稿编号形态：字母 + 序号 + "-" + 表种（如 A006-2），避免把日期误判为编号
REF_PATTERN = re.compile(r"[A-Za-z]{1,4}\d{1,6}-\d{1,3}")

MATRIX_COLUMNS = ["科目编码", "科目名称", "报表项目", "审定表", "明细表", "函证",
                  "程序表", "凭证抽查", "被引用次数"]
CHECK_COLUMNS = ["问题类型", "底稿编号", "科目", "说明"]
REF_STAT_COLUMNS = ["被引用底稿编号", "被引用类型", "被引用次数"]


def _empty_tables() -> dict[str, pd.DataFrame]:
    return {
        "交叉索引矩阵": pd.DataFrame(columns=MATRIX_COLUMNS),
        "索引校验": pd.DataFrame(columns=CHECK_COLUMNS),
        "引用统计": pd.DataFrame(columns=REF_STAT_COLUMNS),
    }


def _read_index(source: Any) -> list[dict[str, Any]]:
    """底稿索引行：list[dict] / DataFrame / JSON 文件路径。"""
    if isinstance(source, pd.DataFrame):
        return [dict(row) for row in source.to_dict("records")]
    if isinstance(source, (list, tuple)):
        return [dict(row) for row in source if isinstance(row, dict)]
    path = Path(str(source))
    if not path.exists():
        raise ProgramInputError(f"底稿索引文件不存在：{path}")
    if path.suffix.lower() != ".json":
        raise ProgramInputError(f"底稿索引仅支持 JSON（底稿索引.json）：{path}")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ProgramInputError(f"底稿索引 JSON 无法解析：{path}：{exc}") from exc
    if not isinstance(data, list):
        raise ProgramInputError(f"底稿索引 JSON 应为 list[dict]，实际为 {type(data).__name__}：{path}")
    return [dict(row) for row in data if isinstance(row, dict)]


def _kind(row: dict[str, Any]) -> str:
    return text(row.get("底稿类型")).lower()


def references_for(subject_code: str, index_rows: list[dict]) -> str:
    """该科目应写入审定表「索引号」列的引用串，如 ``明细表 A006-2；函证 A006-3``。"""
    code = text(subject_code)
    if not code:
        return ""
    rows = [row for row in index_rows if text(row.get("科目")) == code]
    if not rows:
        rows = [row for row in index_rows if text(row.get("科目")).startswith(code)]
    parts: list[str] = []
    for kind, label in KIND_LABELS:
        numbers = [text(row.get("底稿编号")) for row in rows if _kind(row) == kind]
        numbers = [number for number in numbers if number]
        if numbers:
            parts.append(f"{label} {'、'.join(numbers)}")
    return "；".join(parts)


def _collect_refs(rows: list[dict[str, Any]]) -> tuple[dict[str, set[str]], list[tuple[dict, str]]]:
    """引用关系（引用方底稿编号 → 被引用底稿编号集合）与不存在的引用编号。"""
    existing = {text(row.get("底稿编号")) for row in rows if text(row.get("底稿编号"))}
    refs: dict[str, set[str]] = {}
    missing: list[tuple[dict, str]] = []
    for row in rows:
        number = text(row.get("底稿编号"))
        targets: set[str] = set()
        for key in REF_KEYS:
            for token in REF_PATTERN.findall(text(row.get(key))):
                if token in existing:
                    targets.add(token)
                else:
                    missing.append((row, token))
        if number:
            refs.setdefault(number, set()).update(targets)
    # 审定表对同科目其他底稿的显式引用（索引无引用字段时的确定口径）
    for row in rows:
        if _kind(row) != "audit":
            continue
        code = text(row.get("科目"))
        number = text(row.get("底稿编号"))
        if not number:
            continue
        for other in rows:
            if other is row or text(other.get("科目")) != code:
                continue
            if _kind(other) in KIND_TO_COLUMN and _kind(other) != "audit":
                target = text(other.get("底稿编号"))
                if target:
                    refs.setdefault(number, set()).add(target)
    return refs, missing


def _matrix(rows: list[dict[str, Any]], ref_counts: Counter) -> pd.DataFrame:
    grouped: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        code = text(row.get("科目"))
        if code:
            grouped.setdefault(code, []).append(row)
    records: list[dict[str, Any]] = []
    for code, group in grouped.items():
        audit = next((row for row in group if _kind(row) == "audit"), group[0])
        record: dict[str, Any] = {
            "科目编码": code,
            "科目名称": text(audit.get("科目名称")) or text(group[0].get("科目名称")),
            "报表项目": text(audit.get("报表项目")) or text(group[0].get("报表项目")),
            "被引用次数": sum(ref_counts.get(text(row.get("底稿编号")), 0) for row in group),
        }
        for kind, column in KIND_TO_COLUMN.items():
            numbers = [text(row.get("底稿编号")) for row in group if _kind(row) == kind]
            record[column] = "、".join(number for number in numbers if number)
        records.append(record)
    return pd.DataFrame(records, columns=MATRIX_COLUMNS).sort_values(
        "科目编码").reset_index(drop=True)


def _checks(rows: list[dict[str, Any]], missing_refs: list[tuple[dict, str]]) -> list[dict[str, Any]]:
    issues: list[dict[str, Any]] = []
    grouped: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        code = text(row.get("科目"))
        if code:
            grouped.setdefault(code, []).append(row)

    for row in rows:
        if not text(row.get("底稿编号")):
            issues.append({"问题类型": "编号为空", "底稿编号": "",
                           "科目": text(row.get("科目")),
                           "说明": "底稿编号为空，无法被引用或反查"})
    counter = Counter(text(row.get("底稿编号")) for row in rows if text(row.get("底稿编号")))
    for number, count in counter.items():
        if count > 1:
            subjects = "、".join(sorted({text(row.get("科目")) for row in rows
                                        if text(row.get("底稿编号")) == number}))
            issues.append({"问题类型": "编号重复", "底稿编号": number, "科目": subjects,
                           "说明": f"底稿编号重复 {count} 次，引用会产生歧义"})

    for code, group in grouped.items():
        audit = next((row for row in group if _kind(row) == "audit"), None)
        if audit is None:
            continue
        number = text(audit.get("底稿编号"))
        if not any(_kind(row) == "detail" for row in group):
            issues.append({"问题类型": "审定表缺明细表", "底稿编号": number, "科目": code,
                           "说明": "存在审定表但无明细表，余额缺少明细支撑"})
        if code.startswith(RECEIVABLE_PREFIXES + PAYABLE_PREFIXES) and not any(
                _kind(row) == "confirmation" for row in group):
            issues.append({"问题类型": "往来科目缺函证", "底稿编号": number, "科目": code,
                           "说明": "往来科目未见函证底稿，需执行替代程序并在底稿注明"})

    for row, token in missing_refs:
        issues.append({"问题类型": "引用缺失", "底稿编号": text(row.get("底稿编号")),
                       "科目": text(row.get("科目")),
                       "说明": f"引用的底稿编号在索引中不存在：{token}"})
    return issues


def _ref_statistics(rows: list[dict[str, Any]], refs: dict[str, set[str]]) -> pd.DataFrame:
    counts: Counter = Counter()
    for targets in refs.values():
        for target in targets:
            counts[target] += 1
    records = []
    for row in rows:
        number = text(row.get("底稿编号"))
        if not number:
            continue
        records.append({"被引用底稿编号": number,
                        "被引用类型": KIND_TO_COLUMN.get(_kind(row), _kind(row) or "未知"),
                        "被引用次数": int(counts.get(number, 0))})
    return pd.DataFrame(records, columns=REF_STAT_COLUMNS).sort_values(
        ["被引用次数", "被引用底稿编号"], ascending=[False, True]).reset_index(drop=True)


def run(ledger: Any, *, inputs: dict | None = None) -> ProgramResult:
    inputs = dict(inputs or {})
    source = inputs.get("底稿索引")
    provided = not (
        source is None
        or (isinstance(source, str) and not source.strip())
        or (isinstance(source, (list, tuple)) and not source)
        or (isinstance(source, pd.DataFrame) and source.empty)
    )
    if not provided:
        return ProgramResult(
            program_id="P-02", name="底稿交叉索引与存在性校验",
            status=STATUS_NEEDS_INPUT, tables=_empty_tables(),
            missing_inputs=["底稿索引（请先运行底稿生成）"],
            notes=["未提供底稿索引：无法校验引用是否存在、审定表是否缺明细表/函证，"
                   "本程序未执行。"],
        )

    rows = _read_index(source)
    if not rows:
        return ProgramResult(
            program_id="P-02", name="底稿交叉索引与存在性校验",
            status=STATUS_NEEDS_INPUT, tables=_empty_tables(),
            missing_inputs=["底稿索引（请先运行底稿生成）"],
            notes=["底稿索引为空（0 行），无底稿可校验，本程序未执行。"],
        )

    refs, missing_refs = _collect_refs(rows)
    ref_counts: Counter = Counter()
    for targets in refs.values():
        for target in targets:
            ref_counts[target] += 1
    matrix = _matrix(rows, ref_counts)
    issues = _checks(rows, missing_refs)
    statistics = _ref_statistics(rows, refs)

    type_counts = Counter(issue["问题类型"] for issue in issues)
    missing_count = type_counts.get("引用缺失", 0)
    status = STATUS_PARTIAL if missing_count else STATUS_COMPUTED
    notes = [
        f"索引共 {len(rows)} 行、{len(matrix)} 个科目；"
        f"引用关系 {sum(len(v) for v in refs.values())} 条（审定表对同科目其他底稿的引用按索引关系展开）。",
        f"校验问题 {len(issues)} 项："
        + ("、".join(f"{name} {count}" for name, count in type_counts.items()) if type_counts else "无"),
        ("存在引用缺失，引用串尚不完整，不得据此签署复核。" if missing_count
         else "未发现引用缺失（其余问题类型见「索引校验」表）。"),
    ]
    if missing_count:
        notes.insert(2, f"引用缺失 {missing_count} 处：索引中的引用编号在底稿索引内不存在。")

    return ProgramResult(
        program_id="P-02", name="底稿交叉索引与存在性校验", status=status,
        tables={"交叉索引矩阵": matrix, "索引校验": pd.DataFrame(issues, columns=CHECK_COLUMNS),
                "引用统计": statistics},
        summary={
            "索引行数": len(rows),
            "科目数": int(len(matrix)),
            "引用关系数": sum(len(v) for v in refs.values()),
            "引用缺失": missing_count,
            "校验问题合计": len(issues),
        },
        missing_inputs=[f"引用缺失 {missing_count} 处：需补齐引用底稿或修正引用编号"] if missing_count else [],
        notes=notes,
    )


def _locate_index_column(sheet) -> tuple[int, int]:
    """定位「索引号」数据列：优先前 5 行的精确表头，其次全表精确表头，最后前 5 行含关键字。

    实测母版页眉 F3 有「索引号: A006」标签（属页眉信息，不是数据列），
    真正的数据列是明细表表头第 7 行的「索引号」；故不能简单取首个含「索引号」的单元格。
    """
    for row in range(1, 6):
        for cell in sheet[row]:
            if text(cell.value) == "索引号":
                return row, cell.column
    for row in range(1, sheet.max_row + 1):
        for cell in sheet[row]:
            if text(cell.value) == "索引号":
                return row, cell.column
    for row in range(1, 6):
        for cell in sheet[row]:
            value = text(cell.value)
            if "索引号" in value and not value.endswith((":", "：")):
                return row, cell.column
    return 0, 0


def fill_workbook_index(path, refs: str) -> int:
    """把引用串写入底稿「索引号」列的数据行，返回写入行数。

    数据行从表头下一行开始；表头纵向合并的续行（MergedCell）跳过不写；
    首列以「合计」「审计说明」「审计结论」开头即停止（不写合计/结论行）。
    """
    from openpyxl import load_workbook
    from openpyxl.cell.cell import MergedCell

    target = Path(path)
    if not target.exists():
        raise ProgramInputError(f"底稿文件不存在：{target}")
    try:
        workbook = load_workbook(target)
    except Exception as exc:
        raise ProgramInputError(f"无法打开底稿（需为 xlsx）：{target}：{exc}") from exc

    written = 0
    located = False
    for sheet in workbook.worksheets:
        header_row, column = _locate_index_column(sheet)
        if not header_row or not column:
            continue
        located = True
        for row in range(header_row + 1, sheet.max_row + 1):
            first = text(sheet.cell(row=row, column=1).value)
            if first.startswith(("合计", "审计说明", "审计结论")):
                break
            target_cell = sheet.cell(row=row, column=column)
            if isinstance(target_cell, MergedCell):
                continue
            if not any(text(sheet.cell(row=row, column=c).value)
                       for c in range(1, sheet.max_column + 1)):
                continue
            target_cell.value = refs
            written += 1
        break
    if not located:
        raise ProgramInputError(f"底稿中未见「索引号」数据列表头：{target}")
    workbook.save(target)
    return written
