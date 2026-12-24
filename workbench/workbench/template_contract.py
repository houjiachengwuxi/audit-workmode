# -*- coding: utf-8 -*-
"""底稿模板契约：加载、校验、结构一致性检查与锁定。

契约是真源（JSON sidecar），Excel 只是契约的实例。所有字段都围绕“这个表头
在审计上到底起什么作用”定义，而不是只描述格式。
"""
from __future__ import annotations

import hashlib
import json
import os
import re
from pathlib import Path
from typing import Any, Iterable

from openpyxl import load_workbook
from openpyxl.cell.cell import MergedCell
from openpyxl.styles import PatternFill
from openpyxl.utils import column_index_from_string, get_column_letter, range_boundaries

TEMPLATE_DIR = Path(__file__).resolve().parent / "rules" / "templates"
CONTRACT_SUFFIX = ".contract.json"
SCHEMA = "auditpine.template_contract/1"

FAMILY_PATTERNS = {
    "审定表": "*_通用审定表-*.xlsx",
    "明细表": "*_通用明细表*.xlsx",
    "凭证抽查": "*_模板科目凭证抽查表*.xlsx",
    "函证": "*_函证清单及函证结果汇总表*.xlsx",
    "程序表": "*_审计程序表.xlsx",
}

YELLOW_FILLS = {"FFFFF2CC", "FFFFFF99", "FFFFEB9C", "FFFFFFCC"}


class TemplateContractError(ValueError):
    """契约非法或一致性检查失败。"""


def load_contracts() -> dict[str, dict[str, Any]]:
    contracts: dict[str, dict[str, Any]] = {}
    for path in sorted(TEMPLATE_DIR.glob(f"*{CONTRACT_SUFFIX}")):
        data = json.loads(path.read_text(encoding="utf-8"))
        template_id = str(data.get("template_id") or "").strip()
        if template_id:
            data["_path"] = str(path)
            # 运行时注入元信息（不写回 JSON，仅在内存中）
            data["_meta"] = _inject_template_meta(path)
            contracts[template_id] = data
    return contracts


def _inject_template_meta(path: Path) -> dict[str, Any]:
    """给母版契约注入运行时元信息：schema 版本、母版版本、引擎版本。"""
    # 从 SCHEMA 常量解析版本号（"auditpine.template_contract/1" → "1"）
    schema_version = SCHEMA.split("/", 1)[-1] if "/" in SCHEMA else ""
    # 引擎版本
    try:
        from workbench import __version__ as engine_version
    except Exception:  # noqa: BLE001
        engine_version = "unknown"
    # 母版版本：用目录最新修改时间作为 templates_version（运行时快照）
    templates_mtime = ""
    try:
        all_jsons = sorted(TEMPLATE_DIR.glob(f"*{CONTRACT_SUFFIX}"))
        if all_jsons:
            latest = max(p.stat().st_mtime for p in all_jsons)
            from datetime import datetime
            templates_mtime = datetime.fromtimestamp(latest).strftime("%Y-%m-%d")
    except OSError:
        pass
    return {
        "schema": SCHEMA,
        "schema_version": schema_version,
        "engine_version": engine_version,
        "templates_version": templates_mtime or "unset",
        "loaded_from": str(path),
    }


def load_contract(template_id: str) -> dict[str, Any]:
    contracts = load_contracts()
    contract = contracts.get(str(template_id))
    if contract is None:
        raise TemplateContractError(f"未找到模板契约：{template_id}")
    return contract


def contract_hash(contract: dict[str, Any]) -> str:
    """契约内容哈希：排除 lock 段，锁定/解锁不改变内容指纹。"""
    payload = {k: v for k, v in contract.items()
               if not k.startswith("_") and k != "lock"}
    text = json.dumps(payload, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":"))
    return "tc:" + hashlib.sha256(text.encode("utf-8")).hexdigest()


def validate_contract(contract: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    if not isinstance(contract, dict):
        return ["契约必须是 JSON 对象"]
    if contract.get("schema") != SCHEMA:
        errors.append(f"schema 必须是 {SCHEMA}")
    for key in ("template_id", "version", "family", "name", "sheet"):
        if not str(contract.get(key) or "").strip():
            errors.append(f"缺少 {key}")
    if not re.match(r"^\d+\.\d+\.\d+$", str(contract.get("version") or "")):
        errors.append("version 必须是 x.y.z")
    if contract.get("family") not in FAMILY_PATTERNS:
        errors.append(f"family 非法：{contract.get('family')}")
    layout = contract.get("layout") or {}
    if not layout.get("header_rows"):
        errors.append("layout.header_rows 不能为空")
    for key in ("data_region",):
        if not layout.get(key):
            errors.append(f"layout.{key} 不能为空")
    for key in ("data_region",):
        try:
            range_boundaries(str(layout.get(key) or ""))
        except Exception:
            errors.append(f"layout.{key} 不是合法区域")
    for text in layout.get("protected_ranges") or []:
        try:
            range_boundaries(str(text))
        except Exception:
            errors.append(f"protected_ranges 非法：{text}")
    columns = contract.get("columns") or []
    if not columns:
        errors.append("columns 不能为空")
    for column in columns:
        for key in ("key", "header", "col", "role", "header_row"):
            if column.get(key) in (None, ""):
                errors.append(f"column 缺少 {key}：{column}")
    for section in contract.get("sections") or []:
        for key in ("key", "label", "range", "required"):
            if section.get(key) in (None, ""):
                errors.append(f"section 缺少 {key}：{section}")
        try:
            range_boundaries(str(section.get("range") or ""))
        except Exception:
            errors.append(f"section.range 非法：{section.get('range')}")
    if not isinstance(contract.get("allowed_ops"), list):
        errors.append("allowed_ops 必须是数组")
    return errors


def _cell_text(ws: Any, coord: str) -> str:
    cell = ws[coord]
    if isinstance(cell, MergedCell):
        for merged in ws.merged_cells.ranges:
            if coord in merged:
                cell = ws.cell(row=merged.min_row, column=merged.min_col)
                break
    value = cell.value
    return "" if value is None else str(value).strip()


def _norm_text(value: Any) -> str:
    return re.sub(r"\s+", "", str(value or ""))


def _range_texts(ws: Any, text: str) -> Iterable[str]:
    try:
        min_col, min_row, max_col, max_row = range_boundaries(text)
    except Exception:
        return []
    values: list[str] = []
    for row in ws.iter_rows(min_row=min_row, max_row=min(max_row, ws.max_row),
                            min_col=min_col, max_col=min(max_col, ws.max_column)):
        for cell in row:
            if cell.value is not None and str(cell.value).strip():
                values.append(str(cell.value).strip())
    return values


END_MARKERS = ("审计目标", "审计说明", "审计结论", "核对内容说明",
               "对不符事项的处理", "说明：", "注：", "合 计", "合计", "总计")


def _data_rows(ws: Any, region: str, key_column: str, *,
               end_rule: str = "last_nonempty_row") -> list[int]:
    """从数据区起点向下扫描，遇到结论/合计行即停，返回真实数据行。"""
    _min_col, min_row, _max_col, _max_row = range_boundaries(region)
    key_index = column_index_from_string(key_column)
    rows: list[int] = []
    for row in range(min_row, ws.max_row + 1):
        value = ws.cell(row=row, column=key_index).value
        text = "" if value is None else str(value).strip()
        compact = re.sub(r"\s+", "", text)
        if any(compact.startswith(re.sub(r"\s+", "", marker)) for marker in END_MARKERS):
            break
        if text:
            rows.append(row)
    return rows


def _section_bounds(section: dict[str, Any], ws: Any,
                    data_rows: list[int], data_start_row: int) -> tuple[int, int, int, int] | None:
    """按 placement/offset 计算段落实际区域；支持数据区行数变化。"""
    min_col, hint_min_row, max_col, hint_max_row = range_boundaries(
        str(section.get("range") or ""))
    height = max(1, hint_max_row - hint_min_row + 1)
    placement = str(section.get("placement") or "fixed")
    offset = int(section.get("offset") or 0)
    if placement == "after_data":
        base = max(data_rows) if data_rows else data_start_row - 1
        min_row = base + offset
    elif placement == "after_total":
        base = max(data_rows) if data_rows else data_start_row - 1
        total_row = None
        for row in range(base + 1, ws.max_row + 1):
            # 合计行标签通常在 A 列，不跟随段落的起始列
            text = str(ws.cell(row=row, column=1).value or "").strip()
            if text in ("合 计", "合计", "总计"):
                total_row = row
                break
        if total_row is None:
            return None
        min_row = total_row + offset
    else:
        min_row = hint_min_row
    return (min_col, min_row, max_col, min_row + height - 1)


FAMILY_CONTRACT_IDS = {
    "审定表": "WP-AUDIT",
    "明细表": "WP-DETAIL",
    "凭证抽查": "WP-VOUCHER",
    "函证": "WP-CONFIRMATION",
    "程序表": "WP-PROGRAM",
}

#: 损益类审定表/明细表的版式与资产负债表不同（无重分类列），单独成契约
PL_CONTRACT_IDS = {
    "审定表": "WP-AUDIT-PL",
    "明细表": "WP-DETAIL-PL",
}


def contract_id_for(family: str, path_or_name: str | Path = "") -> str:
    """按家族 + 文件名选择契约：损益类走 PL 变体，其余走基础契约。"""
    text = str(path_or_name or "")
    if family in PL_CONTRACT_IDS and "损益" in text:
        return PL_CONTRACT_IDS[family]
    return FAMILY_CONTRACT_IDS.get(family, "")

#: 派生数据区时用于识别“数据区结束/页脚开始”的标记（按家族）。
#: 契约里的 ``data_region`` 是母版容量，真实底稿是按科目裁过的，
#: 因此必须用实际内容定位末行，再用标记定位合计/结论段。
DERIVE_STOP_MARKERS = {
    "审定表": ("合 计", "合计", "总计", "审计说明", "审计结论", "审计目标",
              "执行情况", "编制/复核"),
    "明细表": ("合 计", "合计", "总计", "审计说明", "调整分录"),
    "凭证抽查": ("核对内容说明", "对不符事项的处理", "审计说明", "审计结论"),
    "函证": ("二、", "审计说明", "函证结果汇总"),
    "程序表": ("审计结论", "说明：", "编制"),
}


def derive_region(contract: dict[str, Any], workbook_path: str | Path,
                  *, sheet_name: str = "") -> dict[str, Any]:
    """从契约 + 实际底稿派生可执行的 ``data_region``。

    与契约的静态 ``data_region`` 不同，这里给出三个行号：

    * ``data_start_row``：数据区起点（契约定义）；
    * ``data_end_row``：实际最后一条数据行（动态扫描）；
    * ``range`` 的末行：合计/结论段之前的可插入容量末行。

    这样结构操作既能插行扩表，又不会穿过合计行和结论段。
    ``input_ranges`` 只覆盖真实数据行，供浅黄标记/输入校验使用。
    """
    errors = validate_contract(contract)
    if errors:
        raise TemplateContractError("；".join(errors))
    path = Path(workbook_path)
    if not path.is_file():
        raise TemplateContractError(f"文件不存在：{path}")
    layout = contract.get("layout") or {}
    min_col, start_row, max_col, _hint_max_row = range_boundaries(
        str(layout.get("data_region") or ""))
    key_col = next((str(c.get("col")) for c in contract.get("columns") or []
                    if c.get("role") in ("subject", "detail_key")), "A")
    key_index = column_index_from_string(key_col)
    family = str(contract.get("family") or "")
    markers = DERIVE_STOP_MARKERS.get(family) or END_MARKERS

    wb = load_workbook(str(path), data_only=True)
    try:
        ws = wb[sheet_name] if sheet_name and sheet_name in wb.sheetnames else wb.active
        real_sheet = ws.title
        last_row = int(ws.max_row or 0)
        last_col = max(int(ws.max_column or 0), max_col)
        data_rows: list[int] = []
        footer_row: int | None = None
        for row in range(start_row, last_row + 1):
            text = str(ws.cell(row=row, column=key_index).value or "").strip()
            if not text:
                continue
            compact = re.sub(r"\s+", "", text)
            if any(compact.startswith(re.sub(r"\s+", "", marker))
                   for marker in markers):
                footer_row = row
                break
            data_rows.append(row)
        data_end = max(data_rows) if data_rows else start_row - 1
        region_end = footer_row if footer_row else last_row
        if region_end < start_row:
            region_end = start_row
    finally:
        wb.close()

    last_col_letter = get_column_letter(last_col)
    header_protected = f"A1:{last_col_letter}{start_row - 1}" if start_row > 1 else ""
    footer_protected = (f"A{footer_row}:{last_col_letter}{max(last_row, footer_row)}"
                        if footer_row else "")
    input_ranges: list[str] = []
    if data_rows:
        for col in contract.get("input_columns") or []:
            letter = str(col).strip().upper()
            if letter:
                input_ranges.append(f"{letter}{start_row}:{letter}{data_end}")
    return {
        "sheet": real_sheet,
        "range": f"{get_column_letter(min_col)}{start_row}:{last_col_letter}{region_end}",
        "data_start_row": start_row,
        "data_end_row": data_end,
        "data_rows": len(data_rows),
        "data_capacity_end_row": region_end,
        "footer_start_row": footer_row,
        "input_ranges": input_ranges,
        "protected_ranges": [text for text in (header_protected, footer_protected) if text],
        "data_end_rule": str(layout.get("data_end_rule") or "last_nonempty_row"),
        "contract_id": contract.get("template_id"),
        "contract_version": contract.get("version"),
        "contract_hash": contract_hash(contract),
        "derived_from": "template_contract",
    }


def apply_contract_for_family(path: str | Path, family: str) -> dict[str, Any]:
    contract_id = contract_id_for(family, path)
    if not contract_id:
        return {"applied": False, "reason": f"未知模板家族：{family}"}
    return apply_contract(load_contract(contract_id), path)


def apply_contract(contract: dict[str, Any], path: str | Path) -> dict[str, Any]:
    """把契约落到一个已生成的 xlsx：补公式、浅黄、结论段、打印区。

    只补“结构”，不编造结论内容；结论段留空，由人或 Agent 后续填写。
    """
    errors = validate_contract(contract)
    if errors:
        raise TemplateContractError("；".join(errors))
    target = Path(path)
    if not target.is_file():
        raise TemplateContractError(f"文件不存在：{target}")
    wb = load_workbook(str(target))
    try:
        ws = wb.active
        layout = contract.get("layout") or {}
        region = str(layout.get("data_region") or "")
        start_col, start_row, _hint_col, _hint_row = range_boundaries(region)
        key_col = next((str(c.get("col")) for c in contract.get("columns") or []
                        if c.get("role") in ("subject", "detail_key")), "A")
        rows = _data_rows(ws, region, key_col,
                          end_rule=str(layout.get("data_end_rule") or "last_nonempty_row"))
        family = str(contract.get("family") or "")
        # 明细表：没有合计行时补一行
        total_row = None
        for row in range((max(rows) if rows else start_row) + 1, ws.max_row + 1):
            text = str(ws.cell(row=row, column=start_col).value or "").strip()
            if text in ("合 计", "合计", "总计"):
                total_row = row
                break
        if family == "明细表" and rows and total_row is None:
            total_row = max(rows) + 1
            ws.cell(row=total_row, column=start_col, value="合 计")
        if total_row:
            has_total_formulas = any(
                key.startswith("total.") for key in (contract.get("formula_templates") or {}))
            if has_total_formulas:
                for column in contract.get("columns") or []:
                    col = str(column.get("col") or "")
                    if col and col != key_col and not isinstance(ws[f"{col}{total_row}"], MergedCell):
                        ws[f"{col}{total_row}"] = (
                            f"=SUM({col}{start_row}:{col}{max(rows)})" if rows else 0)

        # 行公式
        for key, formula in (contract.get("formula_templates") or {}).items():
            if key.startswith("total."):
                continue
            col = key.split(".")[-1]
            if family == "审定表":
                text = (contract.get("formula_templates") or {}).get(
                    "credit.G" if "贷方" in ws.title else "debit.G", formula)
            else:
                text = formula
            for row in rows:
                cell = ws[f"{col}{row}"]
                if isinstance(cell, MergedCell):
                    continue
                cell.value = text.replace("{r}", str(row))

        # 输入区浅黄
        fill = PatternFill("solid", fgColor=str(contract.get("yellow_fill") or "FFFFF2CC"))
        for col in contract.get("input_columns") or []:
            for row in rows:
                cell = ws[f"{col}{row}"]
                if isinstance(cell, MergedCell):
                    continue
                cell.fill = fill

        # 结论段：只补标签，不编内容
        for section in contract.get("sections") or []:
            bounds = _section_bounds(section, ws, rows, start_row)
            if bounds is None:
                continue
            min_col, min_row, _max_col, _max_row = bounds
            coord = f"{get_column_letter(min_col)}{min_row}"
            cell = ws[coord]
            if isinstance(cell, MergedCell):
                continue
            current = cell.value
            if not current or str(section.get("label") or "") not in str(current):
                cell.value = str(section.get("label") or "") + "："

        print_area = str(layout.get("print_area") or "")
        if print_area:
            try:
                ws.print_area = print_area
            except Exception:
                pass
        wb.save(str(target))
    finally:
        wb.close()
    return {"applied": True, "file": str(target),
            "template_id": contract.get("template_id"),
            "data_rows": len(rows), "total_row": total_row}

def check_contract(contract: dict[str, Any], workbook_path: str | Path) -> dict[str, Any]:
    """检查一个 xlsx 是否符合契约；不修改文件。"""
    errors = validate_contract(contract)
    path = Path(workbook_path)
    result: dict[str, Any] = {
        "template_id": contract.get("template_id"),
        "family": contract.get("family"),
        "file": str(path),
        "contract_hash": contract_hash(contract),
        "checks": [],
        "pass": False,
        "gaps": 0,
    }
    if errors:
        result["checks"].append({"key": "contract", "status": "gap",
                                 "detail": "；".join(errors)})
        result["gaps"] = 1
        return result
    if not path.is_file():
        result["checks"].append({"key": "file", "status": "gap", "detail": "文件不存在"})
        result["gaps"] = 1
        return result

    wb = load_workbook(str(path), data_only=False)
    try:
        ws = wb.active
        expected_sheet = str(contract.get("sheet") or "")
        sheet_ok = (ws.title == expected_sheet
                    or (contract.get("family") == "审定表"
                        and ws.title.startswith("通用审定表")))
        result["checks"].append({
            "key": "sheet", "status": "pass" if sheet_ok else "gap",
            "detail": f"实际 {ws.title} / 期望 {expected_sheet}",
        })

        for column in contract.get("columns") or []:
            coord = f"{column.get('col')}{column.get('header_row')}"
            actual = _cell_text(ws, coord)
            expected = str(column.get("header") or "").strip()
            ok = bool(actual) and (_norm_text(expected) in _norm_text(actual)
                                    or _norm_text(actual) in _norm_text(expected))
            result["checks"].append({
                "key": f"header:{column.get('key')}",
                "status": "pass" if ok else "gap",
                "detail": f"{coord} 实际={actual!r} 期望={expected!r}",
            })

        layout = contract.get("layout") or {}
        region = str(layout.get("data_region") or "")
        start_col, start_row, _hint_max_col, _hint_max_row = range_boundaries(region)
        if start_col > ws.max_column or start_row > ws.max_row:
            result["checks"].append({
                "key": "layout:data_start", "status": "gap",
                "detail": f"数据区起点 {region} 超出当前维度 {ws.dimensions}",
            })
        key_col = next((str(c.get("col")) for c in contract.get("columns") or []
                        if c.get("role") in ("subject", "detail_key")), "A")
        rows = _data_rows(ws, region, key_col,
                          end_rule=str(layout.get("data_end_rule") or "last_nonempty_row"))
        min_rows = 3 if contract.get("family") == "程序表" else 1
        family = str(contract.get("family") or "")
        if family == "凭证抽查" and not rows:
            row_status, row_detail = "manual", "0 行：本期无样本，需确认是否确无发生额/是否执行替代程序"
        elif len(rows) >= min_rows:
            row_status, row_detail = "pass", f"{len(rows)} 行（至少 {min_rows} 行，动态末行）"
        elif family == "程序表" and len(rows) < min_rows:
            row_status, row_detail = "content", f"{len(rows)} 行（至少 {min_rows} 行，动态末行）"
        else:
            row_status, row_detail = "gap", f"{len(rows)} 行（至少 {min_rows} 行，动态末行）"
        result["checks"].append({
            "key": "layout:data_rows", "status": row_status, "detail": row_detail,
        })

        if contract.get("family") == "程序表":
            sources = [str(ws[f"H{row}"].value or "") for row in rows]
            if any("pending-import" in text for text in sources):
                result["checks"].append({
                    "key": "program:source", "status": "content",
                    "detail": "存在 pending-import 占位，程序清单未导入",
                })
            if rows:
                exec_pending = sum(
                    1 for row in rows
                    if str(ws[f"F{row}"].value or "").strip() in ("", "待填列", "待执行"))
                date_pending = sum(
                    1 for row in rows
                    if str(ws[f"G{row}"].value or "").strip() in ("", "待填列"))
                tailor = sum(
                    1 for row in rows
                    if "裁剪" in str(ws[f"D{row}"].value or ""))
                if exec_pending or date_pending:
                    result["checks"].append({
                        "key": "program:execution", "status": "content",
                        "detail": (f"执行人待填 {exec_pending}/{len(rows)} 行；"
                                   f"日期待填 {date_pending}/{len(rows)} 行（未执行不得代签）"),
                    })
                if tailor:
                    result["checks"].append({
                        "key": "program:tailoring", "status": "content",
                        "detail": f"{tailor}/{len(rows)} 行标注‘按风险裁剪’，需项目组确认",
                    })

        formula_cols: set[str] = set()
        for key in (contract.get("formula_templates") or {}):
            if key.startswith("total."):
                continue
            formula_cols.add(key.split(".")[-1])
        for col in sorted(formula_cols):
            count = 0
            for row in rows:
                value = ws[f"{col}{row}"].value
                if isinstance(value, str) and value.startswith("="):
                    count += 1
            result["checks"].append({
                "key": f"formula:{col}",
                "status": "pass" if count else "gap",
                "detail": f"{col} 列 {count}/{len(rows)} 行为公式",
            })

        input_cols = [str(c).upper() for c in contract.get("input_columns") or []]
        if input_cols:
            yellow = 0
            for col in input_cols:
                for row in rows:
                    cell = ws[f"{col}{row}"]
                    color = getattr(cell.fill.start_color, "rgb", None)
                    if color and str(color).upper() in YELLOW_FILLS:
                        yellow += 1
            result["checks"].append({
                "key": "input:yellow",
                "status": ("pass" if yellow else ("manual" if not rows else "gap")),
                "detail": f"输入区浅黄 {yellow} 格" + ("（无数据行）" if not rows else ""),
            })

        for section in contract.get("sections") or []:
            bounds = _section_bounds(section, ws, rows, start_row)
            if bounds is None:
                result["checks"].append({
                    "key": f"section:{section.get('key')}", "status": "gap",
                    "detail": "找不到合计行，无法定位段落",
                })
                continue
            min_col, min_row, max_col, max_row = bounds
            text = f"{get_column_letter(min_col)}{min_row}:{get_column_letter(max_col)}{max_row}"
            outside = min_row > ws.max_row or max_col > ws.max_column
            values = _range_texts(ws, text)
            label = str(section.get("label") or "").strip()
            has_label = any(label and label in value for value in values)
            parts: list[str] = []
            for value in values:
                if label and value.startswith(label):
                    tail = value[len(label):].lstrip("：: ")
                    if tail:
                        parts.append(tail)
                else:
                    parts.append(value)
            content = " ".join(parts)
            required = bool(section.get("required"))
            min_chars = int(section.get("min_chars") or 0)
            structure_ok = has_label and not outside
            content_ok = len(content) >= min_chars
            if not structure_ok and required:
                status = "gap"
            elif required and not content_ok:
                status = "content"
            else:
                status = "pass" if structure_ok else "manual"
            result["checks"].append({
                "key": f"section:{section.get('key')}",
                "status": status,
                "detail": (f"标签={'有' if has_label else '无'}；"
                           f"内容={len(content)}字；区域越界={outside}"),
            })

        for item in contract.get("evidence_requirements") or []:
            result["checks"].append({
                "key": f"evidence:{item.get('key')}",
                "status": "manual" if item.get("required") else "optional",
                "detail": f"需人工/外部证据：{item.get('label')}",
            })
    finally:
        wb.close()

    result["gaps"] = sum(1 for item in result["checks"] if item["status"] == "gap")
    result["content_gaps"] = sum(1 for item in result["checks"] if item["status"] == "content")
    result["pass"] = result["gaps"] == 0
    result["content_ready"] = result["content_gaps"] == 0
    return result


def find_sample(project_root: str | Path, family: str,
                template_id: str = "") -> Path | None:
    root = Path(project_root) / "底稿"
    pattern = FAMILY_PATTERNS.get(family)
    if not pattern:
        return None
    files = sorted(
        path for path in root.rglob(pattern)
        if path.is_file() and ".history" not in path.parts and "底稿包" not in path.parts
    )
    if template_id in PL_CONTRACT_IDS.values():
        files = [path for path in files if "损益" in path.name]
    elif template_id in ("WP-AUDIT", "WP-DETAIL"):
        files = [path for path in files if "损益" not in path.name]
    return files[0] if files else None


def conformance_report(project_root: str | Path) -> list[dict[str, Any]]:
    contracts = load_contracts()
    results: list[dict[str, Any]] = []
    for contract in contracts.values():
        template_id = str(contract.get("template_id") or "")
        sample = find_sample(project_root, str(contract.get("family") or ""),
                             template_id)
        if sample is None:
            results.append({
                "template_id": contract.get("template_id"),
                "family": contract.get("family"),
                "file": "",
                "pass": False,
                "gaps": 1,
                "checks": [{"key": "file", "status": "gap",
                            "detail": "项目内未找到该家族样板"}],
            })
            continue
        results.append(check_contract(contract, sample))
    return results


def lock_contract(template_id: str, *, actor: str = "") -> dict[str, Any]:
    """管理员锁定契约：写 version+hash，之后改动需重新解锁。"""
    contract = load_contract(template_id)
    digest = contract_hash(contract)
    contract["lock"] = {
        "locked": True,
        "hash": digest,
        "baseline_id": str(contract.get("lock", {}).get("baseline_id") or "firm-baseline-2026-11"),
        "locked_by": actor or os.environ.get("USERNAME") or "admin",
        "locked_at": __import__("datetime").datetime.now().astimezone().isoformat(timespec="seconds"),
    }
    path = Path(contract.get("_path") or "")
    if not path.is_file():
        raise TemplateContractError(f"契约文件不存在：{path}")
    payload = {k: v for k, v in contract.items() if not k.startswith("_")}
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
                    encoding="utf-8")
    return payload
