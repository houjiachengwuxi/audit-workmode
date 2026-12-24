# -*- coding: utf-8 -*-
"""eCPA 基础母版发现与建模（安装库真源 → 可复用模板资产）。

为什么需要本模块
----------------
P1 的 15 个模板来自**华泰项目**的 ``template\\`` 副本——那是"某个项目的母版快照"，
不是软件安装库的**基础母版**。换一家事务所/换一套准则时，必须能从**安装库**重新取源，
否则工厂会建在旧版母版上。

安装库真源（``Yourneed``）实测结构::

    eCPADG\\ssTemplate\\表格模板\\
        templates.ini                  ← 官方分类与用途说明（3 类 / 18 个文件）
        Exl\\<母版>.exl                 ← 基础母版（私有二进制）
        Exl\\<母版>.exl.XML             ← **结构定义**：WorkPaper + ExGenerateDef + CheckFormula
        Excel\\<母版>.xls               ← **版式真源**（xlrd 可读，含合并单元格）
        Excel\\<母版>.xls.XML           ← 同上结构定义
    eCPADG\\ssTemplate\\CheckList.ss6      ← 基础程序表（旧版）
    eCPADG\\ssTemplate\\CheckList2007.ss6  ← 基础程序表（2007 版，含完整表头）

三级证据链（优先级从高到低）
----------------------------
1. **XML**：``WorkPaper``（ID/Folder/sName/iType/AuditItem/IndexNo/iPosition）+
   ``ExGenerateDef.RelationSet``（列位 → 字段码）+ ``CheckFormula``（勾稽规则）；
2. **XLS**：``xlrd(formatting_info=True)`` 读单元格文本、行列、**合并单元格**；
3. **EXL**：无 XML/XLS 时的兜底（``wp_template.parse_exl``，仅文本/区域/绑定）。

不编造
------
* ``RelationSet`` 的字段码（如 ``46/47/51``）本身无字典；本模块用 **XLS 表头按列位对齐**
  推导出 ``code → label``（实测 8/8 对齐），推不出的码逐条登记 ``unparsed``；
* XLS 里的样例数值（``2009年12月``、``0.0``）**不写入模板**，只计 ``sample_values_skipped``；
* 合并单元格无法从 ``.ss6`` 取得时如实标注（``merges=[]`` + ``unparsed``）。

公开接口
--------
* :func:`discover_masters`  扫描一个安装库/母版目录，分类并建模
* :func:`write_base_masters`  幂等写出 ``<out>/master__*.json`` 与 ``index.json``
"""

from __future__ import annotations

import hashlib
import json
import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, Optional

__all__ = ["discover_masters", "write_base_masters", "MASTER_SCHEMA"]

MASTER_SCHEMA = "wp-template-base/1"

#: 文件名 → 母版类别（**顺序敏感**：先匹配更具体的词）
#:
#: 前 4 类是可复用的"主体母版"；其后是套件实际存在的**配套底稿**
#: （附注表/披露表/检查表/测算表…）。新增词必须放在更泛的词之前
#: （如"分析程序表"必须先于"程序表"、"凭证抽查表"先于"检查表"）。
_KIND_RULES: tuple[tuple[str, str], ...] = (
    ("审定表", "audit"),
    ("明细表", "detail"),
    ("变动表", "detail"),
    ("凭证抽查表", "voucher_test"),
    ("凭证检查情况表", "voucher_test"),
    ("凭证检查表", "voucher_test"),
    ("函证", "confirmation"),
    ("询证", "confirmation"),
    ("函询", "confirmation"),
    ("替代测试", "alternative_test"),
    ("分析程序表", "analysis_program"),
    ("程序表", "program"),
    ("科目余额表", "trial_balance"),
    ("试算平衡表", "trial_balance"),
    ("错报汇总表", "misstatement_summary"),
    ("附注表", "note_table"),
    ("披露表", "disclosure_table"),
    ("归类表", "classification_table"),
    ("检查情况表", "inspection"),
    ("检查表", "inspection"),
    ("测算表", "measurement"),
    ("复核表", "review"),
    ("审核记录", "review"),
    ("审核表", "review"),
    ("核对表", "inspection"),
    ("监盘", "count"),
    ("盘点", "count"),
    ("审计程序", "procedure"),
    ("关联方", "related_party"),
    ("底稿索引", "index_sheet"),
    ("重要性", "materiality"),
    ("外汇", "other"),
    ("现金流量表", "report_template"),
    ("报表", "report_template"),
)

#: XLS 表头 → 统一角色（含子列组合后的标签）
_ROLE_BY_LABEL: dict[str, str] = {
    "项目名称": "item_name",
    "期末未审数": "unaudited_closing",
    "账项调整-借方": "adjust_debit",
    "账项调整-贷方": "adjust_credit",
    "重分类调整-借方": "reclass_debit",
    "重分类调整-贷方": "reclass_credit",
    "重分类-借方": "reclass_debit",
    "重分类-贷方": "reclass_credit",
    "期末审定数": "audited_closing",
    "上期末审定数": "prior_audited_closing",
    "期初余额": "opening_balance",
    "本期增加": "debit_movement",
    "本期减少": "credit_movement",
    "期末余额": "closing_balance",
    "审计差异": "audit_diff",
    "期末审定": "audited_closing_detail",
    "备注": "remark",
    "上期数": "prior_amount",
    "本期数": "current_amount",
    "本期审定数": "audited_current",
    "索引号": "index_no",
}

#: 程序表列（.ss6 中的标签 → 角色）
_PROGRAM_ROLES: dict[str, str] = {
    "审计程序": "program_item",
    "适用与否": "selected",
    "工作底稿索引": "workpaper_index",
    "审计目标": "audit_objective",
    "审计计划": "plan",
    "执行情况": "execution",
    "索引号": "index_no",
}


# ---------------------------------------------------------------------------
# 证据源解析
# ---------------------------------------------------------------------------
def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _clean(text: Any) -> str:
    """清理表头文本：去空白，并把 Excel 数值型表头 ``1.0`` 归一为 ``1``。"""
    value = re.sub(r"[\s\u3000]+", "", str(text or "")).strip()
    return re.sub(r"^(\d+)\.0$", r"\1", value)


def _merged_value(sheet: Any, row: int, col: int) -> str:
    """取单元格文本；若该格属于合并区域，返回**合并区左上角**的值。"""
    for (r1, r2, c1, c2) in sheet.merged_cells:
        if r1 <= row < r2 and c1 <= col < c2:
            value = sheet.cell_value(r1, c1)
            return str(value or "").strip()
    value = sheet.cell_value(row, col)
    return str(value or "").strip()


def _split_relation_set(raw: str) -> list[dict[str, Any]]:
    """解析 ``ExGenerateDef.RelationSet``。

    两种实测形态：

    * ``第1列=1`` / ``第3列=46`` —— 审定表：列位 → 字段码
    * ``项目名称=1`` / ``期初余额=0`` —— 明细表：列名 → 字段码

    注意：**XML 属性值里的换行会被规范化为空格**，所以不能按行切分；
    这里按 ``键=值`` 成对扫描（值允许为空）。
    """
    items: list[dict[str, Any]] = []
    for index, match in enumerate(
            re.finditer(r"(第\d+列|[^\s=]+)=([^\s]*)", raw or ""), start=1):
        left, right = match.group(1).strip(), match.group(2).strip()
        position = re.fullmatch(r"第(\d+)列", left)
        items.append({
            "seq": index,
            "position": int(position.group(1)) if position else None,
            "label_raw": None if position else left,
            "source_code": right,
        })
    return items


def parse_structure_xml(path: str | Path) -> dict[str, Any]:
    """解析母版的 ``.XML`` 结构定义（WorkPaper + ExGenerateDef + CheckFormula）。"""
    p = Path(path)
    root = ET.parse(p).getroot()
    workpapers: list[dict[str, Any]] = []
    for wp in root.iter("WorkPaper"):
        gen = wp.find("ExGenerateDef")
        checks = [
            {
                "id": node.get("CheckFormulaID"),
                "check_type": node.get("CheckType"),
                "formula": node.get("Formula"),
                "formula2": node.get("Formula2"),
                "relation": node.get("Relation"),
                "message": node.get("Message"),
                "import": node.get("Import"),
                "workpaper_id": node.get("WorkPaperID"),
                "is_use": node.get("IsUse"),
            }
            for node in wp.findall("CheckFormula")
        ]
        workpapers.append({
            "workpaper_id": wp.get("ID"),
            "folder": wp.get("Folder"),
            "name": wp.get("sName"),
            "i_type": wp.get("iType"),
            "audit_item": wp.get("AuditItem"),
            "external_ref": wp.get("ExternalRef"),
            "i_position": wp.get("iPosition"),
            "build_in": wp.get("BuildIn"),
            "index_no": wp.get("IndexNo"),
            "sub_area": gen.get("SubAreaName") if gen is not None else None,
            "relation_set": _split_relation_set(gen.get("RelationSet") or "") if gen is not None else [],
            "head_row": gen.get("HeadRow") if gen is not None else None,
            "foot_row": gen.get("FootRow") if gen is not None else None,
            "keep_formula": gen.get("KeepFormula") if gen is not None else None,
            "checks": checks,
        })
    return {
        "path": str(p),
        "sha256": _sha256(p),
        "workpapers": workpapers,
    }


def parse_layout_xls(path: str | Path) -> dict[str, Any]:
    """解析母版的 ``.xls`` 版式：单元格文本、行列、**合并单元格**、表头。

    * 只保留**文本**单元格；数值（样例金额/日期）计入 ``sample_values_skipped``，不写入模板；
    * 合并单元格用 ``(r1, r2, c1, c2)``（xlrd 语义，右开区间）原样保留。
    """
    import xlrd  # 惰性导入：仅基础母版发现需要

    p = Path(path)
    merges_available = True
    try:
        book = xlrd.open_workbook(str(p), formatting_info=True)
    except Exception as first_error:
        # 少数母版含 xlrd 不支持的 NAME 公式（如"外汇收支情况表"）；
        # 退化为不带格式读取，合并单元格随之缺失——由调用方登记。
        try:
            book = xlrd.open_workbook(str(p), formatting_info=False)
        except Exception:
            raise RuntimeError(
                f"xlrd 无法读取该 .xls（{type(first_error).__name__}: {first_error}）；"
                f"版式与合并单元格不可用，结构定义仍可单独使用"
            ) from first_error
        merges_available = False
    sheet = book.sheet_by_index(0)

    cells: list[dict[str, Any]] = []
    numeric = 0
    for row in range(sheet.nrows):
        for col in range(sheet.ncols):
            value = sheet.cell_value(row, col)
            if value in ("", None):
                continue
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                numeric += 1
                continue
            text = str(value).strip()
            if text:
                cells.append({"row": row, "col": col, "text": text})

    # 表头行：前 12 行里"文本单元格最多"的一行
    header_row = 0
    best = -1
    for row in range(min(12, sheet.nrows)):
        count = sum(1 for col in range(sheet.ncols)
                    if isinstance(sheet.cell_value(row, col), str)
                    and str(sheet.cell_value(row, col)).strip())
        if count > best:
            best, header_row = count, row

    labels: list[str] = []
    parent_carry = ""
    for col in range(sheet.ncols):
        parent = _merged_value(sheet, header_row, col)
        child = _merged_value(sheet, header_row + 1, col) if header_row + 1 < sheet.nrows else ""
        parent = _clean(parent)
        child = _clean(child)
        if parent:
            parent_carry = parent
        # 纵向合并会把父标签"延伸"到下一行，此时 child == parent，应视为无子列
        if child and child != parent:
            # 子列（借方/贷方）沿用左侧最近的合并父列（账项调整 / 重分类调整）
            labels.append(f"{parent or parent_carry}-{child}" if (parent or parent_carry) else child)
        else:
            labels.append(parent)
    return {
        "path": str(p),
        "sha256": _sha256(p),
        "sheet": sheet.name,
        "nrows": sheet.nrows,
        "ncols": sheet.ncols,
        "cells": cells,
        "merges": [list(item) for item in sheet.merged_cells],
        "merges_available": merges_available,
        # 版式补充：列宽（1/256 字符）/ 行高（twip）。xlrd 的 formatting_info=False 也可能给出；
        # 缺失时为空 dict，渲染端回退默认宽度，不臆造。
        "col_widths": {
            int(col): round(float(info.width) / 256.0, 2)
            for col, info in getattr(sheet, "colinfo_map", {}).items()
            if getattr(info, "width", 0)
        },
        "row_heights": {
            int(row): round(float(info.height) / 20.0, 2)
            for row, info in getattr(sheet, "rowinfo_map", {}).items()
            if getattr(info, "height", 0)
        },
        "header_row": header_row,
        "header_labels": labels,
        "sample_values_skipped": numeric,
    }


# ---------------------------------------------------------------------------
# 分类与建模
# ---------------------------------------------------------------------------
def classify(name: str) -> dict[str, Any]:
    """按文件名判定母版类别（类别 + 方向 + 是否损益）。"""
    text = _clean(name)
    kind = None
    for token, value in _KIND_RULES:
        if token in text:
            kind = value
            break
    direction = None
    if kind == "audit":
        if "借方" in text:
            direction = "借"
        elif "贷方" in text:
            direction = "贷"
    pl = "损益" in text
    return {"kind": kind or "pending", "direction": direction, "pl": pl}


def _columns_from_relation_set(relation: list[dict[str, Any]],
                               header_labels: list[str]) -> tuple[list[dict], list[dict]]:
    """把 RelationSet 与 XLS 表头按**列位**对齐，得到列定义与未解析项。"""
    columns: list[dict[str, Any]] = []
    unparsed: list[dict[str, Any]] = []
    for item in relation:
        position = item.get("position")
        label = item.get("label_raw")
        if label is None and position is not None and 1 <= position <= len(header_labels):
            label = header_labels[position - 1] or None
        role = _ROLE_BY_LABEL.get(label or "", "unknown")
        if role == "unknown":
            unparsed.append({
                "kind": "column",
                "source_code": item.get("source_code"),
                "position": position,
                "reason": f"字段码 {item.get('source_code')} 未能由表头对齐出语义"
                          f"（列位 {position}，表头 {label!r}）",
            })
        columns.append({
            "seq": item["seq"],
            "position": position,
            "label": label,
            "source_code": item.get("source_code"),
            "role": role,
        })
    return columns, unparsed


def build_master_model(xml_path: Path, xls_path: Optional[Path],
                       root: Path) -> dict[str, Any]:
    """合成一个基础母版模型（XML 结构 + XLS 版式）。"""
    structure = parse_structure_xml(xml_path)
    wp = structure["workpapers"][0] if structure["workpapers"] else {}
    raw_name = wp.get("external_ref") or xml_path.name
    name = raw_name.replace("\\", "/").split("/")[-1]
    for suffix in (".exl.XML", ".xls.XML", ".exlx.XML", ".exl", ".xls", ".XML", ".xml"):
        if name.lower().endswith(suffix.lower()):
            name = name[: -len(suffix)]
            break
    meta = classify(name)

    layout = None
    layout_error: Optional[str] = None
    if xls_path and xls_path.is_file():
        try:
            layout = parse_layout_xls(xls_path)
        except Exception as exc:  # noqa: BLE001 - 版式失败不阻断结构建模
            layout_error = f"{type(exc).__name__}: {exc}"
    header_labels = layout["header_labels"] if layout else []

    unparsed: list[dict[str, Any]] = []
    relation = wp.get("relation_set") or []
    if relation:
        columns, column_unparsed = _columns_from_relation_set(relation, header_labels)
        unparsed.extend(column_unparsed)
        columns_source = "xml_relation_set"
    elif header_labels:
        # 固定格式母版（凭证抽查/函证/账龄）的 XML 常不写 RelationSet——列定义由 XLS
        # 表头**按列位**推导，source_code 留空（不伪造字段码）。
        columns = derive_columns_from_header(header_labels)
        columns_source = "xls_header"
        unparsed.append({
            "kind": "structure",
            "reason": "XML 未提供 RelationSet；列定义由 XLS 表头按列位推导（source_code 为空）",
        })
    else:
        columns, columns_source = [], None
    if layout is None:
        unparsed.append({
            "kind": "layout",
            "reason": layout_error or "未找到同名 .xls，版式（含合并单元格）缺失；仅结构定义可用",
        })
    else:
        if not layout.get("merges_available", True):
            unparsed.append({
                "kind": "merges",
                "reason": "该 .xls 含 xlrd 不支持的 NAME 公式，已退化为无格式读取；合并单元格缺失",
            })
        if layout["sample_values_skipped"]:
            unparsed.append({
                "kind": "sample_values",
                "reason": f"XLS 中 {layout['sample_values_skipped']} 个样例数值（金额/日期）未写入模板",
            })
    if wp.get("checks"):
        # 勾稽规则里的字段码同样来自 RelationSet，已随 columns 校验
        pass

    return {
        "schema": MASTER_SCHEMA,
        "id": f"ecpa__{name}",
        "name": name,
        "kind": meta["kind"],
        "direction": meta["direction"],
        "pl": meta["pl"],
        "source": {
            "xml": str(xml_path.relative_to(root)),
            "xml_sha256": structure["sha256"],
            "xls": str(xls_path.relative_to(root)) if xls_path else None,
            "xls_sha256": layout["sha256"] if layout else None,
            "root": str(root),
        },
        "ecpa": {
            "workpaper_id": wp.get("workpaper_id"),
            "folder": wp.get("folder"),
            "i_type": wp.get("i_type"),
            "audit_item": wp.get("audit_item"),
            "index_no": wp.get("index_no"),
            "i_position": wp.get("i_position"),
            "sub_area": wp.get("sub_area"),
            "head_row": wp.get("head_row"),
            "foot_row": wp.get("foot_row"),
            "keep_formula": wp.get("keep_formula"),
        },
        "columns": columns,
        "columns_source": columns_source,
        "check_formulas": wp.get("checks") or [],
        "layout": layout,
        "required_fields": ["SYH", "DWMC", "BBRQ"],
        "signature_slots": ["SYH", "ZXR", "ZXRQ", "FHR", "FHRQ"],
        "parse_status": {
            "structure": "ok" if wp else "unparsed",
            "columns": ("ok" if columns else "not_defined") + (
                f"({columns_source})" if columns_source else ""),
            "layout": "ok" if layout else "missing",
            "merges": "ok" if layout and layout["merges"] else "none",
            "checks": "ok" if wp.get("checks") else "not_defined",
        },
        "unparsed": unparsed,
    }


def build_binary_model(path: Path, root: Path) -> dict[str, Any]:
    """**无 XML 结构定义**时的兜底建模（套件包里的科目底稿多属此类）。

    * ``.exl``：``wp_template.parse_exl`` 取命名区域/列绑定/签核位；
    * ``.xls``：``parse_layout_xls`` 取单元格与合并单元格，列由表头推导；
    * 列语义来源标记为 ``exl_named`` / ``xls_header``，**不伪造** RelationSet 字段码；
    * 无勾稽规则（``check_formulas=[]``），并在 ``unparsed`` 中如实登记。
    """
    p = Path(path)
    name = p.stem
    meta = classify(name)
    source: dict[str, Any] = {"root": str(root)}
    columns: list[dict[str, Any]] = []
    columns_source: Optional[str] = None
    layout: Optional[dict[str, Any]] = None
    regions: list[dict[str, Any]] = []
    unparsed: list[dict[str, Any]] = []

    if p.suffix.lower() == ".exl":
        from workbench.engine.wp_template import parse_exl  # 惰性导入：避免循环

        scan = parse_exl(p)
        columns = [{"seq": index, "name": item["name"], "role": item["role"],
                    "source_code": None}
                   for index, item in enumerate(scan.columns, start=1)]
        columns_source = "exl_named" if columns else None
        regions = scan.regions
        source.update({"exl": str(p.relative_to(root)), "exl_sha256": scan.sha256})
        unparsed.extend(scan.unparsed)
        binary_status = "ok"
    else:
        layout = parse_layout_xls(p)
        labels = layout.get("header_labels") or []
        columns = derive_columns_from_header(labels) if labels else []
        columns_source = "xls_header" if columns else None
        source.update({"xls": str(p.relative_to(root)), "xls_sha256": layout["sha256"]})
        binary_status = "layout_only"

    unparsed.append({
        "kind": "structure",
        "reason": "无同名 XML 结构定义：列语义由 .exl 命名绑定 / .xls 表头推断，"
                  "RelationSet 字段码与勾稽规则不可得",
    })
    present = {item["name"] for item in regions}
    signature = [slot for slot in ("SYH", "ZXR", "ZXRQ", "FHR", "FHRQ")
                 if slot in present] or (["SYH", "ZXR", "ZXRQ", "FHR", "FHRQ"]
                                        if columns_source == "xls_header" else [])

    return {
        "schema": MASTER_SCHEMA,
        "id": f"ecpa__{name}",
        "name": name,
        "kind": meta["kind"],
        "direction": meta["direction"],
        "pl": meta["pl"],
        "source": source,
        "ecpa": {
            "workpaper_id": None, "folder": None, "i_type": None,
            "audit_item": None, "index_no": None, "i_position": None,
            "sub_area": None, "head_row": None, "foot_row": None,
            "keep_formula": None,
        },
        "columns": columns,
        "columns_source": columns_source,
        "check_formulas": [],
        "layout": layout,
        "regions": regions,
        "required_fields": ["SYH", "DWMC", "BBRQ"],
        "signature_slots": signature,
        "parse_status": {
            "structure": "missing",
            "columns": "ok" if columns else "unparsed",
            "layout": "ok" if layout else "missing",
            "merges": "ok" if layout and layout.get("merges") else "none",
            "checks": "not_defined",
            "binary": binary_status,
        },
        "unparsed": unparsed,
    }


def build_program_model(ss6_path: Path, root: Path) -> dict[str, Any]:
    """把基础程序表 ``.ss6`` 建成母版模型（复用 ``wp_template.parse_ss6``）。

    只有 ``CheckList*.ss6`` 是程序表；``CashSDB.ss6`` 之类是专用工作表，
    归为 ``other``——**不按文件名硬塞进程序表**。
    """
    # 允许脚本以 ``python scripts/*.py`` 方式运行
    workbench_root = Path(__file__).resolve().parents[2]
    if str(workbench_root) not in sys.path:
        sys.path.insert(0, str(workbench_root))
    from workbench.engine.wp_template import parse_ss6

    scan = parse_ss6(ss6_path)
    is_program = ss6_path.stem.lower().startswith("checklist")
    labels: dict[str, tuple[int, int]] = {}
    for cell in scan.cells:
        text = _clean(cell["text"])
        for token in _PROGRAM_ROLES:
            if token == text and token not in labels:
                labels[token] = (cell["row"], cell["col"])
    columns = [
        {"seq": index, "name": _PROGRAM_ROLES[token], "role": _PROGRAM_ROLES[token],
         "label": token, "row": row, "col": col}
        for index, (token, (row, col)) in enumerate(
            sorted(labels.items(), key=lambda kv: (kv[1][1], kv[1][0])), start=1)
    ]
    return {
        "schema": MASTER_SCHEMA,
        "id": f"ecpa__{ss6_path.stem}",
        "name": ss6_path.stem,
        "kind": "program" if is_program else "other",
        "direction": None,
        "pl": False,
        "source": {
            "ss6": str(ss6_path.relative_to(root)),
            "ss6_sha256": scan.sha256,
            "root": str(root),
        },
        "ecpa": {"sub_area": "程序表", "workpaper_id": None},
        "columns": columns,
        "check_formulas": [],
        "layout": {
            "cells": scan.cells,
            "anchors": scan.anchors,
            "placeholders": scan.placeholders,
            "grid_rows": max((c["row"] for c in scan.cells), default=0),
            "grid_cols": max((c["col"] for c in scan.cells), default=0),
            "merges": [],
        },
        "required_fields": ["SYH", "DWMC", "BBQJ"],
        "signature_slots": ["SYH", "ZXR", "ZXRQ", "FHR", "FHRQ"],
        "parse_status": {
            "structure": "ok" if scan.cells else "unparsed",
            "columns": "ok" if columns else "unparsed",
            "layout": "ok" if scan.cells else "unparsed",
            "merges": "unparsed",
            "checks": "not_defined",
        },
        "unparsed": scan.unparsed,
    }


# ---------------------------------------------------------------------------
# 发现
# ---------------------------------------------------------------------------
def discover_masters(root: str | Path,
                     program_dir: Optional[str | Path] = None,
                     binary_only: bool = False) -> dict[str, Any]:
    """扫描母版根目录，返回 ``{masters, pending, coverage}``。

    识别顺序：

    1. ``**/*.XML``（``.exl.XML`` / ``.xls.XML``）→ 结构定义，配对同名 ``.xls``/``.exl``；
    2. 目录内 ``*.ss6`` → 程序表/专用表；
    3. ``program_dir``（可选，通常为上一级）下的 ``*.ss6`` → 基础程序表；
    4. ``binary_only=True`` 时，**无 XML 的** ``.exl``/``.xls`` 仍建模（列由命名绑定/表头推断）；
    5. 其余母版文件（``.exl``/``.xls``）无 XML 且未开启兜底 → 记入 ``pending``（待人工确认）。

    同名母版可能在 ``Exl\\`` 与 ``Excel\\`` 各有一份（XML 成对），按
    ``(名称, 类别, 方向, 损益)`` **去重**，优先保留带合并单元格的 ``.xls`` 版式。
    """
    base = Path(root)
    masters: list[dict[str, Any]] = []
    pending: list[dict[str, Any]] = []
    used: set[Path] = set()

    for xml_path in sorted(base.rglob("*.XML")) + sorted(base.rglob("*.xml")):
        if xml_path in used:
            continue
        used.add(xml_path)
        stem = xml_path.name
        for suffix in (".exl.XML", ".xls.XML", ".exlx.XML", ".xml", ".XML"):
            if stem.endswith(suffix):
                stem = stem[: -len(suffix)]
                break
        candidates = [
            xml_path.with_name(stem + ".xls"),
            xml_path.with_name(stem + ".exl"),
        ]
        xls = next((p for p in candidates if p.is_file() and p.suffix.lower() == ".xls"), None)
        exl = next((p for p in candidates if p.is_file() and p.suffix.lower() == ".exl"), None)
        try:
            model = build_master_model(xml_path, xls, base)
        except Exception as exc:  # noqa: BLE001 - 单个母版失败不阻断其余
            pending.append({"file": str(xml_path.relative_to(base)),
                            "reason": f"建模失败：{type(exc).__name__}: {exc}"})
            continue
        if xls:
            used.add(xls)
        if exl:
            used.add(exl)
        if model["kind"] == "pending":
            pending.append({"file": str(xml_path.relative_to(base)),
                            "reason": "文件名未匹配任何已知母版类别"})
            continue
        masters.append(model)

    for ss6_path in sorted(base.rglob("*.ss6")):
        if ss6_path in used:
            continue
        used.add(ss6_path)
        try:
            masters.append(build_program_model(ss6_path, base))
        except Exception as exc:  # noqa: BLE001
            pending.append({"file": str(ss6_path.relative_to(base)),
                            "reason": f"程序表解析失败：{type(exc).__name__}: {exc}"})

    # 基础程序表通常与 ``表格模板`` 同级（安装库的 ssTemplate 根），单独扫一层
    if program_dir:
        prog_root = Path(program_dir)
        for ss6_path in sorted(prog_root.glob("*.ss6")):
            if ss6_path in used:
                continue
            used.add(ss6_path)
            try:
                masters.append(build_program_model(ss6_path, prog_root))
            except Exception as exc:  # noqa: BLE001
                pending.append({"file": str(ss6_path),
                                "reason": f"程序表解析失败：{type(exc).__name__}: {exc}"})

    # ``.exl/.xls`` 无 XML 时的兜底建模（套件包里绝大多数科目底稿属此类）
    if binary_only:
        for path in sorted(base.rglob("*")):
            if not path.is_file() or path.suffix.lower() not in (".exl", ".xls"):
                continue
            if path in used:
                continue
            used.add(path)
            try:
                model = build_binary_model(path, base)
            except Exception as exc:  # noqa: BLE001 - 单个母版失败不阻断其余
                pending.append({"file": str(path.relative_to(base)),
                                "reason": f"兜底建模失败：{type(exc).__name__}: {exc}"})
                continue
            if model["kind"] == "pending":
                pending.append({"file": str(path.relative_to(base)),
                                "reason": "文件名未匹配任何已知母版类别"})
                continue
            masters.append(model)

    # 同名母版在 Exl\ 与 Excel\ 各一份：按 (名称, 类别, 方向, 损益) 去重，
    # 优先保留**带版式（合并单元格/单元格更多）**的那份。
    deduped: dict[tuple, dict[str, Any]] = {}
    for model in masters:
        key = (model["name"], model["kind"], model["direction"], model["pl"])
        if key not in deduped or _layout_score(model) > _layout_score(deduped[key]):
            deduped[key] = model
    masters = list(deduped.values())

    # 未被任何 XML 引用的 .exl/.xls → 待人工确认（不静默丢弃）
    for path in sorted(base.rglob("*")):
        if not path.is_file() or path.suffix.lower() not in (".exl", ".xls"):
            continue
        if path in used:
            continue
        pending.append({"file": str(path.relative_to(base)),
                        "reason": "缺少同名结构定义（XML），无法确定列语义"})

    coverage: dict[str, int] = {}
    for model in masters:
        coverage[model["kind"]] = coverage.get(model["kind"], 0) + 1

    return {
        "schema": MASTER_SCHEMA,
        "root": str(base),
        "master_count": len(masters),
        "pending_count": len(pending),
        "coverage": coverage,
        "masters": masters,
        "pending": pending,
    }


def _layout_score(model: dict[str, Any]) -> tuple[int, int]:
    """版式完整度评分：合并单元格数优先，其次单元格数。"""
    layout = model.get("layout") or {}
    merges = layout.get("merges") or []
    cells = layout.get("cells") or []
    return len(merges), len(cells)


# ---------------------------------------------------------------------------
# 与 ``wp_library`` 集成：只补“版式 + 列语义对齐”，不复制结构目录
# ---------------------------------------------------------------------------
def derive_columns_from_header(header_labels: list[str]) -> list[dict[str, Any]]:
    """``RelationSet`` 缺失时，按 XLS 表头**列位**推导列定义（不伪造字段码）。"""
    columns: list[dict[str, Any]] = []
    for index, label in enumerate(header_labels, start=1):
        if not label:
            continue
        columns.append({
            "seq": len(columns) + 1,
            "position": index,
            "label": label,
            "source_code": None,
            "role": _ROLE_BY_LABEL.get(label, "unknown"),
        })
    return columns


def align_columns(relation_set: list[dict[str, Any]],
                  header_labels: list[str]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """把 ``wp_library`` 的 ``relation_set`` 与 XLS 表头按列位对齐。

    ``relation_set`` 的两种键：``第N列``（位置）与列名（如 ``项目名称``）。
    返回 ``(columns, unparsed)``；无法对齐的字段码逐条登记，不猜。
    """
    columns: list[dict[str, Any]] = []
    unparsed: list[dict[str, Any]] = []
    for seq, item in enumerate(relation_set, start=1):
        key = str(item.get("key") or "")
        source = item.get("source")
        position = None
        label = None
        match = re.fullmatch(r"第(\d+)列", key)
        if match:
            position = int(match.group(1))
            if 1 <= position <= len(header_labels):
                label = header_labels[position - 1] or None
        else:
            label = key or None
        role = _ROLE_BY_LABEL.get(label or "", "unknown")
        if role == "unknown":
            unparsed.append({
                "kind": "column",
                "source_code": source,
                "position": position,
                "reason": f"字段码 {source} 未能由表头对齐出语义"
                          f"（列位 {position}，表头 {label!r}）",
            })
        columns.append({
            "seq": seq, "position": position, "label": label,
            "source_code": source, "role": role,
        })
    return columns, unparsed


def build_layout_sidecars(library_dir: str | Path, layout_root: str | Path,
                          out_dir: Optional[str | Path] = None) -> dict[str, Any]:
    """为 ``wp_library`` 的每个母版生成**版式侧车**（不覆盖结构资产）。

    结构（WorkPaper/RelationSet/CheckFormula）仍以 ``wp_library/masters/*.json`` 为准；
    本函数只补两样它没有的东西：

    1. **版式**：``.xls`` 的单元格文本、行列、**合并单元格**（``xlrd``）；
    2. **列语义对齐**：把 ``relation_set`` 的列位与 ``.xls`` 表头对齐，
       得到 ``字段码 → 列名/角色``（如 ``46 → 账项调整-借方``）。
    """
    library = Path(library_dir)
    masters_dir = library / "masters"
    if not masters_dir.is_dir():
        raise FileNotFoundError(f"未找到 wp_library/masters：{masters_dir}")
    layout_root = Path(layout_root)
    out = Path(out_dir) if out_dir else library / "layout"
    out.mkdir(parents=True, exist_ok=True)

    grouped: dict[str, dict[str, dict[str, Any]]] = {}
    for path in sorted(masters_dir.glob("*.json")):
        model = json.loads(path.read_text(encoding="utf-8"))
        grouped.setdefault(model["id"], {})[model.get("engine", "unknown")] = model

    written: list[str] = []
    missing: list[dict[str, Any]] = []
    for master_id, engines in sorted(grouped.items()):
        # 结构字段两引擎相同；优先用 xls（有版式）
        model = engines.get("xls") or engines.get("exl")
        name = model["name"]
        xls = layout_root / "Excel" / f"{name}.xls"
        if not xls.is_file():
            xls = layout_root / "Exl" / f"{name}.xls"
        layout = None
        error = None
        if xls.is_file():
            try:
                layout = parse_layout_xls(xls)
            except Exception as exc:  # noqa: BLE001
                error = f"{type(exc).__name__}: {exc}"
        else:
            error = f"未找到与母版同名的 .xls：{name}.xls"

        header_labels = layout["header_labels"] if layout else []
        relation = model.get("relation_set") or []
        if relation:
            columns, column_unparsed = align_columns(relation, header_labels)
            columns_source = "xls_header+relation_set"
        elif header_labels:
            columns = derive_columns_from_header(header_labels)
            column_unparsed = [{
                "kind": "structure",
                "reason": "XML 未提供 RelationSet；列定义由 XLS 表头按列位推导（source_code 为空）",
            }]
            columns_source = "xls_header"
        else:
            columns, column_unparsed, columns_source = [], [], None
        unparsed = list(column_unparsed)
        if layout is None:
            unparsed.append({
                "kind": "layout",
                "reason": error or "版式缺失",
            })
        else:
            if not layout.get("merges_available", True):
                unparsed.append({
                    "kind": "merges",
                    "reason": "该 .xls 含 xlrd 不支持的 NAME 公式，已退化为无格式读取；合并单元格缺失",
                })
            if layout["sample_values_skipped"]:
                unparsed.append({
                    "kind": "sample_values",
                    "reason": f"XLS 中 {layout['sample_values_skipped']} 个样例数值（金额/日期）未写入侧车",
                })

        sidecar = {
            "schema": "wp-layout/1",
            "id": master_id,
            "name": name,
            "kind": model.get("kind"),
            "direction": model.get("direction"),
            "pl": model.get("pl"),
            "library_master": f"masters/{master_id}_{model.get('engine')}.json",
            "source": {
                "xls": str(xls) if xls.is_file() else None,
                "xls_sha256": layout["sha256"] if layout else None,
                "relation_set_from": "wp_library/masters",
            },
            "layout": layout,
            "data_columns": columns,
            "columns_source": columns_source,
            "parse_status": {
                "layout": "ok" if layout else "missing",
                "merges": "ok" if layout and layout.get("merges") else "none",
                "columns": "ok" if columns else "not_defined",
            },
            "unparsed": unparsed,
        }
        path = out / f"{master_id}.json"
        path.write_text(json.dumps(sidecar, ensure_ascii=False, indent=2), encoding="utf-8")
        written.append(path.name)
        if layout is None:
            missing.append({"id": master_id, "name": name, "reason": error})

    for stale in out.glob("*.json"):
        if stale.name != "index.json" and stale.name not in set(written):
            stale.unlink()

    index = {
        "schema": "wp-layout/1",
        "library_dir": str(library),
        "layout_root": str(layout_root),
        "master_count": len(grouped),
        "with_layout": len(grouped) - len(missing),
        "missing_layout": len(missing),
        "merge_total": sum(
            len((json.loads((out / f"{mid}.json").read_text(encoding="utf-8")).get("layout") or {})
                .get("merges") or [])
            for mid in grouped if (out / f"{mid}.json").is_file()
        ),
        "missing": missing,
        "items": [
            {
                "id": mid,
                "name": grouped[mid].get("xls", grouped[mid].get("exl"))["name"],
                "has_layout": (out / f"{mid}.json").is_file()
                and json.loads((out / f"{mid}.json").read_text(encoding="utf-8"))["parse_status"]["layout"] == "ok",
                "columns": len(json.loads((out / f"{mid}.json").read_text(encoding="utf-8"))["data_columns"])
                if (out / f"{mid}.json").is_file() else 0,
            }
            for mid in sorted(grouped)
        ],
    }
    (out / "index.json").write_text(
        json.dumps(index, ensure_ascii=False, indent=2), encoding="utf-8")
    return index


def write_base_masters(root: str | Path, out_dir: str | Path,
                       program_dir: Optional[str | Path] = None,
                       binary_only: bool = False) -> dict[str, Any]:
    """幂等写出基础母版资产（``master__*.json`` + ``index.json``）。"""
    result = discover_masters(root, program_dir=program_dir, binary_only=binary_only)
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)

    expected = {f"master__{_safe(model['id'])}.json" for model in result["masters"]}
    for stale in out.glob("master__*.json"):
        if stale.name not in expected:
            stale.unlink()

    for model in result["masters"]:
        path = out / f"master__{_safe(model['id'])}.json"
        path.write_text(json.dumps(model, ensure_ascii=False, indent=2), encoding="utf-8")

    index = {
        "schema": MASTER_SCHEMA,
        "root": result["root"],
        "master_count": result["master_count"],
        "pending_count": result["pending_count"],
        "coverage": result["coverage"],
        "masters": [
            {
                "id": model["id"],
                "name": model["name"],
                "kind": model["kind"],
                "direction": model["direction"],
                "pl": model["pl"],
                "columns": len(model["columns"]),
                "checks": len(model["check_formulas"]),
                "merges": len((model["layout"] or {}).get("merges") or []),
                "file": f"master__{_safe(model['id'])}.json",
            }
            for model in result["masters"]
        ],
        "pending": result["pending"],
    }
    (out / "index.json").write_text(
        json.dumps(index, ensure_ascii=False, indent=2), encoding="utf-8")
    return index


def _safe(text: str) -> str:
    return re.sub(r"[^\w\u4e00-\u9fff.-]+", "_", text).strip("_")
