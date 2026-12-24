# -*- coding: utf-8 -*-
"""Excel 底稿模板引擎（占位符 + 行循环渲染）。

定位
----
以 ``.xlsx`` / ``.xlsm`` 模板为骨架，把审计数据渲染进单元格并**保留原样式**；
另提供回读与回写能力。只做模板渲染，不改变
:mod:`workbench.engine.workpaper_export` 的既有导出逻辑。

支持的模板语法
--------------
- 标量占位符：``{{ key }}`` / ``{{ order.customer }}``（点号取嵌套 dict 或对象属性）。
- 行循环：某行任意单元格含 ``{% for item in items %}``，向下寻找 ``{% endfor %}``；
  两者之间的行（可多行）为模板行，按 ``items`` 逐项复制。循环内
  ``{{ item.field }}`` 与 ``{{ field }}`` 均解析为当前项字段。
- 控制行（去掉标签后整行为空）渲染后删除；标签行若还有其它内容则保留该行。

取值规则
--------
- 单元格文本**整体**就是一个占位符时按原类型写入：数字仍是数字、``None`` 写空、
  布尔写 ``TRUE``/``FALSE``、日期时间写 ISO 字符串，便于 Excel 公式与数字格式生效；
  混合文本中的占位符按字符串拼接。
- 公式单元格（文本以 ``=`` 开头）不参与占位符渲染，也不重算；但当所在行因循环展开
  或整表下移而改变位置时，按相对引用平移（见下）。
- ``strict=False`` 时缺失变量保留原占位符并记入 ``missing``；``strict=True`` 抛
  :class:`ExcelTemplateError`（消息含变量名与单元格坐标）。

随行移动
--------
- **公式**：用 :class:`openpyxl.formula.translate.Translator` 从原单元格坐标翻译到新
  坐标——相对引用随行平移，绝对引用（``$``）不变；含跨表引用（``Sheet!A1``）的公式
  原样保留不翻译；翻译失败保留原公式并记 ``warnings``，不抛穿整次渲染。
- **条件格式**：``ws.conditional_formatting`` 的区域按行映射重建（模板行循环复制时
  逐份复制规则，下方区域整体平移）。
- **数据验证**：``sqref`` 的多区域逐个平移。
- **图表 / 图片**：``_from`` / ``to``（``_to``）锚点行按行映射平移；无法识别的锚点
  跳过并记 ``warnings``。

列插入
------
:func:`insert_columns` 在指定列左侧插入 N 列：右侧单元格（值 / 样式 / 数字格式 /
批注 / 超链接）整体右移，列宽随列移动、行高不变；合并区域、条件格式 ``sqref``、
数据验证 ``sqref`` 同步右移（跨插入点的区域向右扩展），图表 / 图片锚点列右移且
尺寸（两锚点差值 / ``ext``）不变。公式随单元格右移时用 ``Translator`` 平移相对引用。

公式重算
--------
``render_workbook(..., recalc=True)`` 在保存后调用
:func:`workbench.engine.excel_recalc.recalculate_if_available`，把「有没有真算」
写进返回值 ``recalculated`` / ``recalc_reason``；``strict_recalc=True`` 时不可用即抛
:class:`workbench.engine.excel_recalc.ExcelRecalcError`（fail-closed）。

已知限制
--------
- 默认不计算公式、不重算（需显式 ``recalc=True`` 且本机有 Excel COM）；
  含 ``!`` 的跨表公式不翻译（含其中的本表相对引用）；
- 循环展开采用整表重写（保留字体/填充/边框/对齐/数字格式/行高/列宽/合并区域），
  但批注与超链接不保证保留；
- 图表/图片锚点只平移行，不处理列与极小偏移。
"""

from __future__ import annotations

import logging
import numbers
import re
from collections.abc import Iterable, Mapping
from copy import copy
from datetime import date, datetime, time
from pathlib import Path
from typing import Any

from openpyxl import load_workbook
from openpyxl.formatting.formatting import ConditionalFormattingList
from openpyxl.formula.translate import Translator
from openpyxl.styles import Alignment, Border, Font, PatternFill, Protection
from openpyxl.utils import column_index_from_string, get_column_letter
from openpyxl.worksheet.cell_range import CellRange, MultiCellRange

from workbench.engine.excel_recalc import ExcelRecalcError, recalculate_if_available

logger = logging.getLogger(__name__)

__all__ = [
    "ExcelTemplateError",
    "render_workbook",
    "read_workbook",
    "write_cells",
    "insert_columns",
]


class ExcelTemplateError(ValueError):
    """模板语法错误 / 变量缺失 / 文件不可用。"""


# ---------------------------------------------------------------------------
# 语法与样式常量
# ---------------------------------------------------------------------------
#: 标量占位符：``{{ key }}``（key 内不允许出现大括号与百分号）
_PLACEHOLDER_RE = re.compile(r"\{\{\s*([^{}%]+?)\s*\}\}")
#: 整格仅一个占位符（用于按原类型写入）
_SINGLE_PLACEHOLDER_RE = re.compile(r"^\s*\{\{\s*([^{}%]+?)\s*\}\}\s*$")
#: 循环开始标签：``{% for item in items %}``
_FOR_RE = re.compile(r"\{%\s*for\s+([A-Za-z_]\w*)\s+in\s+([A-Za-z_][\w\.]*)\s*%\}")
#: 循环结束标签
_ENDFOR_RE = re.compile(r"\{%\s*endfor\s*%\}")

#: 需要随行复制/平移的单元格样式属性
_STYLE_ATTRS = ("font", "fill", "border", "alignment", "number_format", "protection")

#: 默认样式（清空旧行时复用，避免逐格新建对象）
_DEFAULT_STYLE: dict[str, Any] = {
    "font": Font(),
    "fill": PatternFill(),
    "border": Border(),
    "alignment": Alignment(),
    "protection": Protection(),
}
_DEFAULT_NUMBER_FORMAT = "General"

#: 变量缺失哨兵
_MISSING = object()


# ---------------------------------------------------------------------------
# 行快照
# ---------------------------------------------------------------------------
class _Row:
    """一行快照：源行号、``{列号: (值, 样式)}``、行高、作用域。"""

    __slots__ = ("origin", "cells", "height", "scope")

    def __init__(
        self,
        origin: int,
        cells: dict[int, tuple[Any, dict[str, Any]]],
        height: Any,
        scope: dict[str, Any],
    ) -> None:
        self.origin = origin
        self.cells = cells
        self.height = height
        self.scope = scope


def _snapshot_style(cell: Any) -> dict[str, Any]:
    """复制单元格样式（字体/填充/边框/对齐/数字格式/保护）。"""
    return {name: copy(getattr(cell, name)) for name in _STYLE_ATTRS}


def _apply_style(cell: Any, style: dict[str, Any]) -> None:
    """把快照样式写回单元格（openpyxl 内部会做样式去重）。"""
    for name, value in style.items():
        setattr(cell, name, value)


def _reset_style(cell: Any) -> None:
    """把单元格样式重置为默认值（整表重写前清理残留样式）。"""
    for name, value in _DEFAULT_STYLE.items():
        setattr(cell, name, value)
    cell.number_format = _DEFAULT_NUMBER_FORMAT


# ---------------------------------------------------------------------------
# 取值
# ---------------------------------------------------------------------------
def _attr(obj: Any, name: str) -> Any:
    """从 dict / 对象取单个属性，取不到返回 :data:`_MISSING`。"""
    if obj is _MISSING or obj is None:
        return _MISSING
    if isinstance(obj, Mapping):
        return obj.get(name, _MISSING)
    if isinstance(obj, (list, tuple)) and name.isdigit():
        index = int(name)
        return obj[index] if 0 <= index < len(obj) else _MISSING
    return getattr(obj, name, _MISSING)


def _resolve(expr: str, scope: Mapping[str, Any]) -> Any:
    """解析 ``a.b.c`` 路径；循环内首段找不到时回退到当前项（``{{ field }}`` 简写）。"""
    parts = [part for part in str(expr).strip().split(".") if part]
    if not parts:
        return _MISSING
    if parts[0] in scope:
        value: Any = scope[parts[0]]
    else:
        value = _attr(scope.get("__item__", _MISSING), parts[0])
    for part in parts[1:]:
        if value is _MISSING:
            break
        value = _attr(value, part)
    return value


def _child_scope(scope: Mapping[str, Any], var: str, item: Any) -> dict[str, Any]:
    """构造循环内作用域：``item`` 变量 + 当前项字段（支持 ``{{ field }}`` 简写）。"""
    child = dict(scope)
    if isinstance(item, Mapping):
        child.update(item)
    child[var] = item
    # 对象类型无法枚举字段，解析时按 ``__item__`` 回退取属性
    child["__item__"] = item
    return child


def _format_value(value: Any) -> str:
    """把值格式化为单元格文本（混合文本 / 字符串单元格用）。"""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, (datetime, date, time)):
        return value.isoformat()
    return str(value)


def _typed_value(value: Any) -> Any:
    """整格占位符的写入值：尽量保留原类型，便于公式与数字格式生效。"""
    if value is None:
        return None
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, (datetime, date, time)):
        return value.isoformat()
    if isinstance(value, numbers.Number):
        return value
    return str(value)


# ---------------------------------------------------------------------------
# 标签识别与行操作
# ---------------------------------------------------------------------------
def _find_tag(row: _Row, pattern: re.Pattern[str]) -> int | None:
    """返回该行首个命中标签的列号。"""
    for column, (value, _style) in row.cells.items():
        if isinstance(value, str) and pattern.search(value):
            return column
    return None


def _strip_tag(row: _Row, pattern: re.Pattern[str]) -> _Row | None:
    """去掉控制行中的标签；整行变空则返回 ``None``（该行删除）。"""
    cells = dict(row.cells)
    for column, (value, style) in cells.items():
        if isinstance(value, str) and pattern.search(value):
            text = pattern.sub("", value).strip()
            cells[column] = (text or None, style)
    if not any(value is not None and str(value).strip() for value, _style in cells.values()):
        return None
    return _Row(row.origin, cells, row.height, row.scope)


def _read_rows(ws: Any, max_row: int, max_col: int, scope: dict[str, Any]) -> list[_Row]:
    """把工作表区域读成行快照（含空单元格样式，保证边框等版式不丢）。"""
    rows: list[_Row] = []
    for row_index in range(1, max_row + 1):
        cells: dict[int, tuple[Any, dict[str, Any]]] = {}
        for column in range(1, max_col + 1):
            cell = ws.cell(row=row_index, column=column)
            cells[column] = (cell.value, _snapshot_style(cell))
        height = ws.row_dimensions[row_index].height if row_index in ws.row_dimensions else None
        rows.append(_Row(row_index, cells, height, scope))
    return rows


def _expand(rows: list[_Row], stats: dict[str, Any]) -> list[_Row]:
    """递归展开 ``{% for %}`` 块，返回展开后的行序列。"""
    out: list[_Row] = []
    index = 0
    while index < len(rows):
        row = rows[index]
        for_column = _find_tag(row, _FOR_RE)
        if for_column is None:
            # 未配对的 endfor：警告并去掉标签，避免残留模板语法
            if _find_tag(row, _ENDFOR_RE) is not None:
                stats["warnings"].append(f"第 {row.origin} 行存在未配对的 endfor，已删除该标签")
                stripped = _strip_tag(row, _ENDFOR_RE)
                if stripped is not None:
                    out.append(stripped)
            else:
                out.append(row)
            index += 1
            continue

        # 向下寻找同层的 endfor（计数支持嵌套）
        depth = 1
        end = index + 1
        while end < len(rows):
            if _find_tag(rows[end], _FOR_RE) is not None:
                depth += 1
            elif _find_tag(rows[end], _ENDFOR_RE) is not None:
                depth -= 1
                if depth == 0:
                    break
            end += 1
        if end >= len(rows):
            stats["warnings"].append(f"第 {row.origin} 行的 for 标签缺少 endfor，未展开")
            stripped = _strip_tag(row, _FOR_RE)
            if stripped is not None:
                out.append(stripped)
            index += 1
            continue

        match = _FOR_RE.search(str(row.cells[for_column][0]))
        assert match is not None  # _find_tag 已保证匹配
        var, expr = match.group(1), match.group(2)
        items = _resolve(expr, row.scope)
        if items is _MISSING or items is None:
            stats["warnings"].append(f"循环变量 {expr!r} 缺失，按空列表处理")
            items = []
        elif isinstance(items, (str, bytes, Mapping)) or not isinstance(items, Iterable):
            stats["warnings"].append(
                f"循环变量 {expr!r} 不是可迭代序列（{type(items).__name__}），按空列表处理")
            items = []
        else:
            items = list(items)

        stats["loops"] += 1
        head = _strip_tag(row, _FOR_RE)
        if head is not None:
            out.append(head)
        template = rows[index + 1:end]
        if template:
            for item in items:
                child = _child_scope(row.scope, var, item)
                block = [_Row(t.origin, dict(t.cells), t.height, child) for t in template]
                out.extend(_expand(block, stats))
        tail = _strip_tag(rows[end], _ENDFOR_RE)
        if tail is not None:
            out.append(tail)
        index = end + 1
    return out


# ---------------------------------------------------------------------------
# 渲染
# ---------------------------------------------------------------------------
def _missing_value(
    original: str,
    key: str,
    stats: dict[str, Any],
    strict: bool,
    sheet_title: str,
    coordinate: str,
) -> str:
    """记录缺失变量；严格模式直接抛错。"""
    stats["missing"].append({"sheet": sheet_title, "cell": coordinate, "key": key})
    if strict:
        raise ExcelTemplateError(
            f"缺少变量 {key!r}（工作表 {sheet_title!r} 单元格 {coordinate}）")
    return original


def _render_value(
    value: Any,
    scope: Mapping[str, Any],
    stats: dict[str, Any],
    strict: bool,
    sheet_title: str,
    coordinate: str,
) -> Any:
    """渲染单个单元格的值；公式与非文本原样返回。"""
    if not isinstance(value, str) or value.startswith("="):
        return value

    single = _SINGLE_PLACEHOLDER_RE.match(value)
    if single is not None:
        key = single.group(1).strip()
        resolved = _resolve(key, scope)
        if resolved is _MISSING:
            return _missing_value(value, key, stats, strict, sheet_title, coordinate)
        stats["replaced"] += 1
        return _typed_value(resolved)

    def replace(match: re.Match[str]) -> str:
        key = match.group(1).strip()
        resolved = _resolve(key, scope)
        if resolved is _MISSING:
            return _missing_value(match.group(0), key, stats, strict, sheet_title, coordinate)
        stats["replaced"] += 1
        return _format_value(resolved)

    return _PLACEHOLDER_RE.sub(replace, value)


def _translate_formula(
    value: Any,
    column: int,
    origin_row: int,
    target_row: int,
    stats: dict[str, Any],
    sheet_title: str,
) -> Any:
    """把公式从原行翻译到目标行；非公式 / 跨表公式 / 翻译失败时原样返回。"""
    if not isinstance(value, str) or not value.startswith("="):
        return value
    if "!" in value:  # 跨表引用原样保留，不翻译
        return value
    origin = f"{get_column_letter(column)}{origin_row}"
    target = f"{get_column_letter(column)}{target_row}"
    try:
        return Translator(value, origin=origin).translate_formula(target)
    except Exception as exc:  # noqa: BLE001 - 单格失败不得中断整次渲染
        stats["warnings"].append(
            f"工作表 {sheet_title!r} 单元格 {target} 公式 {value!r} 平移失败（{exc}），已保留原公式")
        return value


def _render_rows(
    rows: list[_Row],
    stats: dict[str, Any],
    strict: bool,
    sheet_title: str,
) -> list[dict[int, Any]]:
    """按输出行号渲染每行单元格（缺失变量的坐标指向最终位置）。

    公式按 ``origin -> 输出行`` 翻译（相对引用随行平移）；跨表公式不翻译。
    """
    rendered: list[dict[int, Any]] = []
    for out_index, row in enumerate(rows, start=1):
        values: dict[int, Any] = {}
        for column in sorted(row.cells):
            value = row.cells[column][0]
            coordinate = f"{get_column_letter(column)}{out_index}"
            value = _render_value(
                value, row.scope, stats, strict, sheet_title, coordinate)
            if row.origin != out_index:
                value = _translate_formula(
                    value, column, row.origin, out_index, stats, sheet_title)
            values[column] = value
        rendered.append(values)
    return rendered


def _rewrite(
    ws: Any,
    rows: list[_Row],
    rendered: list[dict[int, Any]],
    old_max_row: int,
    old_max_col: int,
) -> None:
    """清空旧区域后按快照整体重写（值 + 样式 + 行高）。"""
    for row_index in range(1, old_max_row + 1):
        for column in range(1, old_max_col + 1):
            cell = ws.cell(row=row_index, column=column)
            cell.value = None
            _reset_style(cell)
    for row_index in list(ws.row_dimensions.keys()):
        ws.row_dimensions[row_index].height = None

    for out_index, (row, values) in enumerate(zip(rows, rendered), start=1):
        for column, value in values.items():
            cell = ws.cell(row=out_index, column=column)
            cell.value = value
            _apply_style(cell, row.cells[column][1])
        if row.height is not None:
            ws.row_dimensions[out_index].height = row.height

    extra = old_max_row - len(rows)
    if extra > 0:
        ws.delete_rows(len(rows) + 1, extra)


def _mapped_spans(rows: list[_Row], first_row: int, last_row: int) -> list[tuple[int, int]]:
    """源行区间 ``[first_row, last_row]`` 在展开后对应的输出行区间列表。

    模板区间被循环复制成多份时，每份输出一组连续行；区间外的行按位置整体平移。
    """
    spans: list[tuple[int, int]] = []
    start: int | None = None
    prev_out: int | None = None
    prev_origin: int | None = None
    for out_index, row in enumerate(rows, start=1):
        if first_row <= row.origin <= last_row:
            consecutive = (
                start is not None and prev_out is not None and prev_origin is not None
                and out_index == prev_out + 1 and row.origin == prev_origin + 1
            )
            if start is None:
                start = out_index
            elif not consecutive:
                spans.append((start, prev_out))  # type: ignore[arg-type]
                start = out_index
            prev_out, prev_origin = out_index, row.origin
        else:
            if start is not None:
                spans.append((start, prev_out))  # type: ignore[arg-type]
                start = None
            prev_out = prev_origin = None
    if start is not None:
        spans.append((start, prev_out))  # type: ignore[arg-type]
    return spans


def _map_row(rows: list[_Row], origin_row: int) -> int:
    """源行号 -> 输出行号（取该源行映射出的首行；被删行取其后首个输出行）。"""
    fallback: int | None = None
    for out_index, row in enumerate(rows, start=1):
        if row.origin == origin_row:
            return out_index
        if row.origin > origin_row and fallback is None:
            fallback = out_index
    return fallback if fallback is not None else max(len(rows), 1)


def _rebuild_merges(
    ws: Any,
    rows: list[_Row],
    merged: list[tuple[int, int, int, int]],
) -> None:
    """按源合并区域重建：模板行内合并逐项复制，下方区域整体平移。"""
    for r1, r2, c1, c2 in merged:
        for start, end in _mapped_spans(rows, r1, r2):
            if start == end and c1 == c2:
                continue
            ws.merge_cells(
                start_row=start, start_column=c1, end_row=end, end_column=c2)


def _capture_conditional_formatting(ws: Any) -> list[tuple[str, list[Any]]]:
    """取出并清空条件格式（保留 ``(原区域文本, 规则列表)``，待重写后按行映射重建）。"""
    captured = [(str(cf.sqref), list(cf.rules)) for cf in ws.conditional_formatting]
    ws.conditional_formatting = ConditionalFormattingList()
    return captured


def _restore_conditional_formatting(
    ws: Any,
    rows: list[_Row],
    captured: list[tuple[str, list[Any]]],
    stats: dict[str, Any],
    sheet_title: str,
) -> None:
    """按行映射重建条件格式区域（多区域逐个平移，模板行按份复制规则）。"""
    for sqref, rules in captured:
        for token in str(sqref).split():
            try:
                old = CellRange(token)
            except (TypeError, ValueError) as exc:
                stats["warnings"].append(
                    f"工作表 {sheet_title!r} 条件格式区域 {token!r} 无法解析（{exc}），已跳过")
                continue
            spans = _mapped_spans(rows, old.min_row, old.max_row)
            if not spans:
                stats["warnings"].append(
                    f"工作表 {sheet_title!r} 条件格式区域 {token!r} 无对应行，已跳过")
                continue
            for start, end in spans:
                new_range = CellRange(
                    min_col=old.min_col, max_col=old.max_col, min_row=start, max_row=end)
                for rule in rules:
                    ws.conditional_formatting.add(str(new_range), rule)


def _capture_data_validations(ws: Any) -> list[Any]:
    """取出并清空数据验证（待重写后按行映射重建 ``sqref``）。"""
    captured = list(ws.data_validations.dataValidation)
    ws.data_validations.dataValidation = []
    return captured


def _restore_data_validations(
    ws: Any,
    rows: list[_Row],
    captured: list[Any],
    stats: dict[str, Any],
    sheet_title: str,
) -> None:
    """按行映射重建数据验证区域（``sqref`` 的多区域逐个平移）。"""
    for validation in captured:
        targets: list[str] = []
        for token in str(validation.sqref or "").split():
            try:
                old = CellRange(token)
            except (TypeError, ValueError) as exc:
                stats["warnings"].append(
                    f"工作表 {sheet_title!r} 数据验证区域 {token!r} 无法解析（{exc}），已跳过")
                continue
            for start, end in _mapped_spans(rows, old.min_row, old.max_row):
                targets.append(str(CellRange(
                    min_col=old.min_col, max_col=old.max_col,
                    min_row=start, max_row=end)))
        if not targets:
            stats["warnings"].append(
                f"工作表 {sheet_title!r} 数据验证区域 {validation.sqref!r} 无对应行，已跳过")
            continue
        validation.sqref = MultiCellRange(" ".join(targets))
        ws.data_validations.dataValidation.append(validation)


def _shift_drawings(
    ws: Any,
    rows: list[_Row],
    stats: dict[str, Any],
    sheet_title: str,
) -> None:
    """图表 / 图片锚点行按行映射平移（best-effort，无法识别的锚点跳过）。"""
    collections = (
        ("图表", list(getattr(ws, "_charts", []) or [])),
        ("图片", list(getattr(ws, "_images", []) or [])),
    )
    for label, drawings in collections:
        for drawing in drawings:
            anchor = getattr(drawing, "anchor", None)
            if anchor is None or isinstance(anchor, str):
                stats["warnings"].append(
                    f"工作表 {sheet_title!r} {label}锚点 {type(anchor).__name__} 不受支持，已跳过平移")
                continue
            markers = [getattr(anchor, name, None) for name in ("_from", "to", "_to")]
            markers = [marker for marker in markers if marker is not None]
            if not markers:
                stats["warnings"].append(
                    f"工作表 {sheet_title!r} {label}锚点 {type(anchor).__name__} 无可识别标记，已跳过平移")
                continue
            for marker in markers:
                try:
                    old_row = int(getattr(marker, "row", 0)) + 1
                except (TypeError, ValueError):
                    stats["warnings"].append(
                        f"工作表 {sheet_title!r} {label}锚点行号无效，已跳过平移")
                    continue
                marker.row = _map_row(rows, old_row) - 1


def _render_sheet(
    ws: Any,
    context: Mapping[str, Any],
    stats: dict[str, Any],
    strict: bool,
) -> None:
    """渲染单个工作表：无循环时就地替换，有循环时整表重写。"""
    max_row, max_col = ws.max_row, ws.max_column
    rows = _read_rows(ws, max_row, max_col, dict(context))
    has_loop = any(
        _find_tag(row, _FOR_RE) is not None or _find_tag(row, _ENDFOR_RE) is not None
        for row in rows
    )

    if not has_loop:
        rendered = _render_rows(rows, stats, strict, ws.title)
        for row, values in zip(rows, rendered):
            for column, value in values.items():
                if value != row.cells[column][0]:
                    ws.cell(row=row.origin, column=column).value = value
        return

    # 循环展开需要移动行/合并区域：先解除合并，重写后再重建
    merged = [
        (rng.min_row, rng.max_row, rng.min_col, rng.max_col)
        for rng in ws.merged_cells.ranges
    ]
    for r1, r2, c1, c2 in merged:
        ws.unmerge_cells(start_row=r1, start_column=c1, end_row=r2, end_column=c2)

    # 条件格式 / 数据验证不随 openpyxl 行操作移动，先取出，重写后按行映射重建
    formatting = _capture_conditional_formatting(ws)
    validations = _capture_data_validations(ws)

    expanded = _expand(rows, stats)
    rendered = _render_rows(expanded, stats, strict, ws.title)
    _rewrite(ws, expanded, rendered, max_row, max_col)
    _rebuild_merges(ws, expanded, merged)
    _restore_conditional_formatting(ws, expanded, formatting, stats, ws.title)
    _restore_data_validations(ws, expanded, validations, stats, ws.title)
    _shift_drawings(ws, expanded, stats, ws.title)


# ---------------------------------------------------------------------------
# 列插入
# ---------------------------------------------------------------------------
def _shift_col_span(
    min_col: int, max_col: int, start_col: int, count: int
) -> tuple[int, int]:
    """列区间在插入点右侧整体右移；跨插入点的区间向右扩展（与 Excel 一致）。"""
    if min_col >= start_col:
        return min_col + count, max_col + count
    if max_col >= start_col:
        return min_col, max_col + count
    return min_col, max_col


def _shift_sqref(
    sqref: Any,
    start_col: int,
    count: int,
    stats: dict[str, Any],
    sheet_title: str,
    label: str,
) -> list[str]:
    """把多区域 ``sqref`` 的每个区域按列右移，返回新区域文本列表。"""
    targets: list[str] = []
    for token in str(sqref or "").split():
        try:
            old = CellRange(token)
        except (TypeError, ValueError) as exc:
            stats["warnings"].append(
                f"工作表 {sheet_title!r} {label}区域 {token!r} 无法解析（{exc}），已跳过")
            continue
        min_col, max_col = _shift_col_span(old.min_col, old.max_col, start_col, count)
        targets.append(str(CellRange(
            min_col=min_col, max_col=max_col, min_row=old.min_row, max_row=old.max_row)))
    return targets


def _translate_formula_move(
    value: Any,
    origin: str,
    target: str,
    stats: dict[str, Any],
    sheet_title: str,
) -> Any:
    """把随单元格移动的公式平移到新坐标；跨表 / 失败时原样返回。"""
    if not isinstance(value, str) or not value.startswith("="):
        return value
    if "!" in value:  # 跨表引用不翻译
        return value
    try:
        return Translator(value, origin=origin).translate_formula(target)
    except Exception as exc:  # noqa: BLE001 - 单格失败不得中断整次插入
        stats["warnings"].append(
            f"工作表 {sheet_title!r} 单元格 {target} 公式 {value!r} 平移失败（{exc}），已保留原公式")
        return value


def _shift_drawing_columns(
    ws: Any,
    start_col: int,
    count: int,
    stats: dict[str, Any],
    sheet_title: str,
) -> None:
    """图表 / 图片锚点列右移；两锚点同步平移，尺寸不变。"""
    collections = (
        ("图表", list(getattr(ws, "_charts", []) or [])),
        ("图片", list(getattr(ws, "_images", []) or [])),
    )
    for label, drawings in collections:
        for drawing in drawings:
            anchor = getattr(drawing, "anchor", None)
            if anchor is None or isinstance(anchor, str):
                stats["warnings"].append(
                    f"工作表 {sheet_title!r} {label}锚点 {type(anchor).__name__} 不受支持，已跳过平移")
                continue
            markers = [getattr(anchor, name, None) for name in ("_from", "to", "_to")]
            markers = [marker for marker in markers if marker is not None]
            if not markers:
                stats["warnings"].append(
                    f"工作表 {sheet_title!r} {label}锚点 {type(anchor).__name__} 无可识别标记，已跳过平移")
                continue
            for marker in markers:
                try:
                    column = int(getattr(marker, "col", 0))
                except (TypeError, ValueError):
                    stats["warnings"].append(
                        f"工作表 {sheet_title!r} {label}锚点列号无效，已跳过平移")
                    continue
                if column >= start_col - 1:  # 锚点为 0 基列号
                    marker.col = column + count


def insert_columns(ws: Any, start_col: int, count: int) -> dict:
    """在 ``start_col`` 左侧插入 ``count`` 列，右侧内容整体右移。

    - 单元格：值 / 样式 / 数字格式 / 批注 / 超链接右移，公式平移相对引用；
    - 行高不变，列宽随列移动；
    - 合并区域、条件格式与数据验证的 ``sqref`` 同步右移（跨插入点则扩展）；
    - 图表 / 图片锚点 ``_from`` / ``to`` / ``_to`` 列右移，尺寸保持不变。

    返回 ``{"inserted": count, "shifted_cells": n, "warnings": [...]}``。
    """
    if not isinstance(start_col, int) or not isinstance(count, int):
        raise ExcelTemplateError(
            f"列插入参数必须是整数：start_col={start_col!r}, count={count!r}")
    if start_col < 1 or count < 1:
        raise ExcelTemplateError(
            f"列插入参数非法：start_col={start_col}, count={count}（均需 ≥ 1）")

    stats: dict[str, Any] = {"warnings": []}
    title = ws.title
    max_row, max_col = ws.max_row, ws.max_column

    # 合并区域先解除：MergedCell 只读，无法直接搬移
    merged = [
        (rng.min_row, rng.max_row, rng.min_col, rng.max_col)
        for rng in ws.merged_cells.ranges
    ]
    for r1, r2, c1, c2 in merged:
        ws.unmerge_cells(start_row=r1, start_column=c1, end_row=r2, end_column=c2)

    # 条件格式 / 数据验证：只平移 sqref，规则对象复用
    formatting = [(str(cf.sqref), list(cf.rules)) for cf in ws.conditional_formatting]
    ws.conditional_formatting = ConditionalFormattingList()
    validations = list(ws.data_validations.dataValidation)
    ws.data_validations.dataValidation = []

    # 快照右侧区域（值 + 样式 + 批注 + 超链接）
    snapshot: list[tuple[int, int, Any, Any, Any, Any]] = []
    for row_index in range(1, max_row + 1):
        for column in range(start_col, max_col + 1):
            cell = ws.cell(row=row_index, column=column)
            if (cell.value is None and not cell.has_style
                    and cell.comment is None and cell.hyperlink is None):
                continue
            try:
                comment = copy(cell.comment) if cell.comment is not None else None
            except Exception as exc:  # noqa: BLE001 - 批注不可复制时降级
                comment = None
                stats["warnings"].append(
                    f"工作表 {title!r} 单元格 {cell.coordinate} 批注复制失败（{exc}），已丢弃")
            try:
                hyperlink = copy(cell.hyperlink) if cell.hyperlink is not None else None
            except Exception:  # noqa: BLE001
                hyperlink = None
            snapshot.append((row_index, column, cell.value, copy(cell._style), comment, hyperlink))

    # 清空插入区（含被搬走的原位置），样式复位避免边框重复
    for row_index in range(1, max_row + 1):
        for column in range(start_col, max_col + count + 1):
            cell = ws.cell(row=row_index, column=column)
            cell.value = None
            _reset_style(cell)

    for row_index, column, value, style, comment, hyperlink in snapshot:
        target_col = column + count
        cell = ws.cell(row=row_index, column=target_col)
        value = _translate_formula_move(
            value,
            f"{get_column_letter(column)}{row_index}",
            f"{get_column_letter(target_col)}{row_index}",
            stats,
            title,
        )
        cell.value = value
        cell._style = style
        if comment is not None:
            cell.comment = comment
        if hyperlink is not None:
            cell.hyperlink = hyperlink

    # 列宽随列移动（只搬插入点右侧的列，行高不动）
    holder = ws.column_dimensions
    shifted_dims: dict[int, Any] = {}
    for key, dimension in list(holder.items()):
        if not isinstance(key, str) or not key.isalpha():
            continue
        try:
            index = column_index_from_string(key)
        except ValueError:
            continue
        if index < start_col:
            continue
        shifted_dims[index] = copy(dimension)
        del holder[key]
    for index, dimension in sorted(shifted_dims.items(), reverse=True):
        new_index = index + count
        dimension.index = get_column_letter(new_index)
        if getattr(dimension, "min", None) is not None:
            dimension.min = new_index
            dimension.max = new_index
        holder[get_column_letter(new_index)] = dimension

    # 合并区域按列映射重建
    for r1, r2, c1, c2 in merged:
        new_min, new_max = _shift_col_span(c1, c2, start_col, count)
        if new_min == new_max and r1 == r2:
            continue
        ws.merge_cells(start_row=r1, start_column=new_min, end_row=r2, end_column=new_max)

    # 条件格式 / 数据验证 sqref 右移
    for sqref, rules in formatting:
        targets = _shift_sqref(sqref, start_col, count, stats, title, "条件格式")
        if not targets:
            stats["warnings"].append(
                f"工作表 {title!r} 条件格式区域 {sqref!r} 无对应列，已跳过")
            continue
        for token in targets:
            for rule in rules:
                ws.conditional_formatting.add(token, rule)

    for validation in validations:
        targets = _shift_sqref(validation.sqref, start_col, count, stats, title, "数据验证")
        if not targets:
            stats["warnings"].append(
                f"工作表 {title!r} 数据验证区域 {validation.sqref!r} 无对应列，已跳过")
            continue
        validation.sqref = MultiCellRange(" ".join(targets))
        ws.data_validations.dataValidation.append(validation)

    _shift_drawing_columns(ws, start_col, count, stats, title)

    return {
        "inserted": count,
        "shifted_cells": len(snapshot),
        "warnings": stats["warnings"],
    }


# ---------------------------------------------------------------------------
# 公共接口
# ---------------------------------------------------------------------------
def render_workbook(
    template_path: str | Path,
    context: Mapping[str, Any],
    output_path: str | Path,
    *,
    strict: bool = False,
    sheet: str | None = None,
    recalc: bool = False,
    strict_recalc: bool = False,
) -> dict:
    """用 ``context`` 渲染模板，写出到 ``output_path`` 并返回统计信息。

    :param template_path: ``.xlsx`` / ``.xlsm`` 模板路径。
    :param context: 占位符取值（dict；支持嵌套 dict / 对象属性）。
    :param output_path: 输出文件路径（父目录不存在时自动创建）。
    :param strict: 缺失变量时是否抛 :class:`ExcelTemplateError`。
    :param sheet: 只渲染指定工作表；``None`` 渲染全部。
    :param recalc: 保存后是否调用 Excel COM 全量重算（写入缓存值）。
    :param strict_recalc: Excel 不可用时是否抛
        :class:`workbench.engine.excel_recalc.ExcelRecalcError`（fail-closed）。

    返回结构含 ``recalculated``（是否真的重算）与 ``recalc_reason``（未重算原因）；
    未重算且非严格模式时同时记入 ``warnings``。
    """
    template = Path(template_path)
    if not template.is_file():
        raise ExcelTemplateError(f"模板文件不存在：{template}")
    if not isinstance(context, Mapping):
        raise ExcelTemplateError(f"context 必须是映射类型，实际为 {type(context).__name__}")

    output = Path(output_path)
    output.parent.mkdir(parents=True, exist_ok=True)

    workbook = load_workbook(template, keep_vba=template.suffix.lower() == ".xlsm")
    try:
        if sheet is not None:
            if sheet not in workbook.sheetnames:
                raise ExcelTemplateError(f"模板中不存在工作表：{sheet!r}")
            targets = [workbook[sheet]]
        else:
            targets = [workbook[name] for name in workbook.sheetnames]

        stats: dict[str, Any] = {
            "replaced": 0,
            "loops": 0,
            "missing": [],
            "warnings": [],
        }
        for worksheet in targets:
            _render_sheet(worksheet, context, stats, strict)
        workbook.save(output)
    finally:
        workbook.close()

    recalculated = False
    recalc_reason = ""
    if recalc:
        decision = recalculate_if_available(output)
        recalculated = bool(decision.get("recalculated"))
        recalc_reason = "" if recalculated else str(decision.get("reason") or "未知原因")
        if not recalculated:
            message = f"未执行 Excel 公式重算：{recalc_reason}"
            stats["warnings"].append(message)
            if strict_recalc:
                raise ExcelRecalcError(message)

    return {
        "output": str(output),
        "sheets": [worksheet.title for worksheet in targets],
        "replaced": stats["replaced"],
        "loops": stats["loops"],
        "missing": stats["missing"],
        "warnings": stats["warnings"],
        "recalculated": recalculated,
        "recalc_reason": recalc_reason,
    }


def read_workbook(
    path: str | Path,
    *,
    sheet: str | None = None,
    data_only: bool = False,
) -> dict:
    """回读工作簿：单元格值矩阵 + 最大行列 + 合并区域（不修改文件）。

    ``data_only=False``（默认）时公式返回公式字符串；``True`` 时返回 Excel
    缓存的运算结果（未在 Excel 中打开过的文件可能为 ``None``）。
    """
    source = Path(path)
    if not source.is_file():
        raise ExcelTemplateError(f"工作簿不存在：{source}")

    workbook = load_workbook(
        source, data_only=data_only, keep_vba=source.suffix.lower() == ".xlsm")
    try:
        if sheet is not None and sheet not in workbook.sheetnames:
            raise ExcelTemplateError(f"工作簿中不存在工作表：{sheet!r}")
        names = [sheet] if sheet is not None else list(workbook.sheetnames)
        sheets: dict[str, dict[str, Any]] = {}
        for name in names:
            worksheet = workbook[name]
            max_row, max_col = worksheet.max_row, worksheet.max_column
            rows = [
                [worksheet.cell(row=r, column=c).value for c in range(1, max_col + 1)]
                for r in range(1, max_row + 1)
            ]
            sheets[name] = {
                "rows": rows,
                "max_row": max_row,
                "max_col": max_col,
                "merged": [str(rng) for rng in worksheet.merged_cells.ranges],
            }
    finally:
        workbook.close()
    return {"sheets": sheets}


def _normalize_updates(
    updates: Any,
    default_sheet: str | None,
) -> list[tuple[str, str, Any]]:
    """把两种 ``updates`` 形式统一成 ``[(sheet, cell, value)]``。"""
    normalized: list[tuple[str, str, Any]] = []
    if isinstance(updates, Mapping):
        for key, value in updates.items():
            if not isinstance(key, (tuple, list)) or len(key) != 2:
                raise ExcelTemplateError(
                    f"updates 的键必须是 (sheet, cell) 二元组，实际为 {key!r}")
            normalized.append((str(key[0]), str(key[1]), value))
        return normalized
    for item in updates:
        if not isinstance(item, Mapping) or "cell" not in item:
            raise ExcelTemplateError(f"更新项格式不正确：{item!r}（需要 sheet/cell/value）")
        name = item.get("sheet") or default_sheet
        if not name:
            raise ExcelTemplateError(f"更新项缺少 sheet：{item!r}")
        normalized.append((str(name), str(item["cell"]), item.get("value")))
    return normalized


def write_cells(
    path: str | Path,
    updates: Any,
    *,
    sheet: str | None = None,
) -> dict:
    """把值回写到工作簿（只改值，保留样式与其它单元格公式）。

    ``updates`` 支持 ``[{"sheet","cell","value"}]`` 或 ``{(sheet, cell): value}``；
    更新项缺 ``sheet`` 时使用 ``sheet`` 参数。不存在的工作表记入
    ``missing_sheets`` 并跳过，不抛异常（文件不存在除外）。
    """
    target = Path(path)
    if not target.is_file():
        raise FileNotFoundError(f"工作簿不存在：{target}")

    normalized = _normalize_updates(updates, sheet)
    workbook = load_workbook(target, keep_vba=target.suffix.lower() == ".xlsm")
    written = 0
    missing_sheets: list[str] = []
    try:
        for name, coordinate, value in normalized:
            if name not in workbook.sheetnames:
                if name not in missing_sheets:
                    missing_sheets.append(name)
                continue
            workbook[name][coordinate].value = value
            written += 1
        workbook.save(target)
    finally:
        workbook.close()
    return {"written": written, "missing_sheets": missing_sheets}
