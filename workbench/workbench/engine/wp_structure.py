# -*- coding: utf-8 -*-
"""把模板版式（``cells/merges``）解析成**结构化底稿内容**。

为什么需要
----------
直接把 Excel 单元格铺进页面会把「被审计单位 / 编制人 / 日期 / 页次」等页头信息、
空白行、两层合并表头混在一起，既难读也与工作台页头重复。本模块按底稿语义拆块：

* ``meta``       —— 页头字段（被审计单位、索引号、编制/复核、日期…），交给页头或折叠区；
* ``title``      —— 模板标题（与底稿名称相同时不重复显示）；
* ``section``    —— 一、二、三… 或 （一）（二）… 章节标题；
* ``paragraph``  —— 整段说明文字；
* ``table``      —— 带多级表头、分组行、小计/合计行的数据表；
* ``kv``         —— 两列「标签 / 金额」小表；
* ``programs``   —— 审计程序表**占位**（正文由 ``programs`` 块渲染，避免重复）。

只读：不推断金额、不补 0；空数据行只保留少量可填写行，并报告模板预留总行数。
"""

from __future__ import annotations

import re
from typing import Any, Mapping, Optional

__all__ = ["structure_of"]

def _spaced(word: str) -> str:
    """把「被审计单位」变成可容忍字间空格的 ``被\\s*审\\s*计…``。"""
    return r"\s*".join(word)


#: 页头字段（按长度降序，避免「项目名称」被「项目」抢先匹配）
_META_WORDS = sorted({
    "被审计单位名称", "被审计单位全称", "被审计单位", "审计项目名称", "审计项目",
    "项目名称", "报表截止日", "截止日/期间", "截止日期", "截止日",
    "会计期间或截止日", "会计期间", "索引号", "页次", "编制人", "复核人",
    "执行人", "编制", "复核", "日期", "项目",
}, key=len, reverse=True)
_META_LABEL = re.compile("(" + "|".join(_spaced(word) for word in _META_WORDS) + ")")
#: 只有**以**页头字段开头的单元格才算页头，避免正文里出现「被审计单位」被误判
_META_START = re.compile(
    r"^\s*(?:" + "|".join(_spaced(word) for word in _META_WORDS if word != "项目名称")
    + r"|项目(?!\s*名\s*称))\s*[:：]?"
)
_META_ONLY = re.compile(
    r"^(?:" + "|".join(_spaced(word) for word in _META_WORDS) + r")\s*[:：]?\s*$"
)

#: 章节标题：一、 / （一） / (一)
_SECTION = re.compile(r"^\s*(?:[一二三四五六七八九十]+、|（[一二三四五六七八九十]+）|\([一二三四五六七八九十]+\))")
#: 程序表表头
_PROGRAM_WORD = "审计程序"
_PROGRAM_INDEX = "索引号"
_PROGRAM_EXEC = "执行人"
#: 表内小计/合计
_SUBTOTAL = ("小计", "小 计", "合 计", "合计", "总计", "合  计")
#: 叙述结束标志
_NARRATIVE = ("审计说明", "审计结论", "说明及调整分录", "结论：")

#: 表格最多保留的空白填写行
MAX_BLANK_ROWS = 6


def _text(value: Any) -> str:
    return re.sub(r"[\s\u3000]+", " ", str(value or "")).strip()


def _norm(value: Any) -> str:
    return re.sub(r"[\s\u3000:：（）()【】\[\]“”\"'·、,，。.\-—_/\\]+", "", str(value or ""))


def _label(value: Any) -> str:
    """表头/标签去汉字间空格：``项 目`` → ``项目``、``期末 未审数`` → ``期末未审数``。"""
    text = _text(value)
    return re.sub(r"(?<=[\u4e00-\u9fff])\s+(?=[\u4e00-\u9fff])", "", text)


class _Grid:
    """版式的 0 基坐标视图（锚点 / 合并跨度 / 覆盖格）。"""

    def __init__(self, layout: Mapping[str, Any]) -> None:
        self.nrows = max(0, int(layout.get("nrows") or 0))
        self.ncols = max(1, int(layout.get("ncols") or 1))
        self.text: dict[tuple[int, int], str] = {}
        self.span: dict[tuple[int, int], tuple[int, int]] = {}
        self.covered: set[tuple[int, int]] = set()
        for cell in layout.get("cells") or []:
            if not isinstance(cell, Mapping):
                continue
            try:
                row, col = int(cell.get("row")), int(cell.get("col"))
            except (TypeError, ValueError):
                continue
            text = _text(cell.get("text"))
            if text:
                self.text[(row, col)] = text
        for merge in layout.get("merges") or []:
            if not isinstance(merge, (list, tuple)) or len(merge) != 4:
                continue
            try:
                r1, r2, c1, c2 = (int(v) for v in merge)
            except (TypeError, ValueError):
                continue
            if r2 <= r1 or c2 <= c1:
                continue
            self.span[(r1, c1)] = (r2 - r1, c2 - c1)
            for row in range(r1, r2):
                for col in range(c1, c2):
                    if (row, col) != (r1, c1):
                        self.covered.add((row, col))

    def anchors(self, row: int, *, include_blank: bool = False) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for col in range(self.ncols):
            if (row, col) in self.covered:
                continue
            text = self.text.get((row, col), "")
            rowspan, colspan = self.span.get((row, col), (1, 1))
            if not text and not include_blank:
                continue
            if not text and rowspan == 1 and colspan == 1:
                continue
            out.append({
                "col": col, "text": text,
                "rowspan": max(1, rowspan), "colspan": max(1, colspan),
            })
        return out

    def row_text(self, row: int) -> str:
        return " ".join(item["text"] for item in self.anchors(row) if item["text"]).strip()

    def is_blank(self, row: int) -> bool:
        return not any(item["text"] for item in self.anchors(row, include_blank=True))

    def width(self, row: int) -> int:
        return max((item["col"] + item["colspan"] for item in self.anchors(row, include_blank=True)),
                   default=0)


# --------------------------------------------------------------------------- #
# 页头字段
# --------------------------------------------------------------------------- #
def _split_meta(text: str) -> list[tuple[str, str]]:
    """把「被审计单位: X 编制: Y 日期: Z」拆成 ``[(标签, 值)]``。"""
    matches = list(_META_LABEL.finditer(text))
    if not matches:
        return []
    out: list[tuple[str, str]] = []
    for index, match in enumerate(matches):
        label = _label(match.group(1))
        end = matches[index + 1].start() if index + 1 < len(matches) else len(text)
        value = _text(text[match.end():end].strip(" :："))
        out.append((label, value))
    return out


def _meta_rows(grid: _Grid) -> tuple[list[dict[str, str]], set[int]]:
    """识别**表头之前**的页头字段，返回 ``(字段, 行号集合)``。

    只认「以页头标签开头」的单元格，且遇到章节标题即停止；
    这样正文里的「被审计单位」、表头里的「项目名称」都不会被误当成页头。
    """
    fields: list[dict[str, str]] = []
    rows: set[int] = set()
    for row in range(min(12, grid.nrows)):
        anchors = grid.anchors(row)
        if not anchors:
            continue
        if _is_section_row(grid.row_text(row)):
            break
        # 表头行（如「项目名称/期末未审数…」）出现即停止扫描页头
        if _looks_like_header(grid, row):
            break
        found_any = False
        pending: Optional[str] = None
        for item in anchors:
            text = item["text"]
            if not _META_START.match(text) and not _META_ONLY.match(text):
                if pending and text and len(text) <= 80:
                    fields.append({"label": pending, "value": text})
                pending = None
                continue
            found_any = True
            pairs = _split_meta(text)
            for index, (label, value) in enumerate(pairs):
                if value and len(value) <= 80:
                    fields.append({"label": label, "value": value})
                    pending = None
                elif index == len(pairs) - 1:
                    pending = label
        if found_any:
            rows.add(row)
    # 去重并补序号（同日期的「编制/复核」各保留一条）
    seen: dict[str, int] = {}
    out: list[dict[str, str]] = []
    for field in fields:
        label = field["label"]
        seen[label] = seen.get(label, 0) + 1
        if seen[label] > 1:
            label = f"{label}{seen[label]}"
        out.append({"label": label, "value": field["value"]})
    return out, rows


def _title_of(grid: _Grid, meta_rows: set[int]) -> tuple[str, int]:
    """前 4 行里「单块跨多列」的短文本视为模板标题。"""
    for row in range(min(4, grid.nrows)):
        if row in meta_rows:
            continue
        anchors = grid.anchors(row)
        if len(anchors) != 1:
            continue
        item = anchors[0]
        text = item["text"]
        if not text or len(text) > 40 or _SECTION.match(text) or text.endswith(("：", ":")):
            continue
        # 标题行通常只有一块；不强制要求横向合并（不少模板标题只写在 A1）
        return text, row
    return "", -1


# --------------------------------------------------------------------------- #
# 表头 / 表体
# --------------------------------------------------------------------------- #
def _looks_like_header(grid: _Grid, row: int) -> bool:
    anchors = grid.anchors(row)
    if len(anchors) < 2:
        return False
    total = sum(len(item["text"]) for item in anchors)
    if total > 220:
        return False
    texts = [item["text"] for item in anchors]
    if any(_PROGRAM_WORD in text for text in texts) and any(
            _PROGRAM_INDEX in text or _PROGRAM_EXEC in text for text in texts):
        return True
    # 带冒号的页头行（被审计单位 / 索引号 / 编制 …）不是表头
    if any(_META_START.match(text) and re.search(r"[:：]", text) for text in texts):
        return False
    # 下一行（最多 3 行内）必须有 ≥2 个锚点，且不是单段长文
    for nxt in range(row + 1, min(row + 4, grid.nrows)):
        nxt_anchors = grid.anchors(nxt)
        if not nxt_anchors:
            continue
        if len(nxt_anchors) >= 2:
            return True
        if sum(len(item["text"]) for item in nxt_anchors) > 80:
            return False
    # 表头下方直接是空白填写行（凭证抽查/函证等）：短标签行也视为表头
    if all(len(item["text"]) <= 20 for item in anchors) and total <= 120:
        return True
    return False


def _header_end(grid: _Grid, row: int) -> int:
    """表头可能占两行（父表头 + 子表头）。"""
    end = row
    for item in grid.anchors(row):
        end = max(end, row + item["rowspan"] - 1)
    if end == row:
        nxt = row + 1
        if nxt < grid.nrows and len(grid.anchors(nxt)) >= 2:
            # 父表头用 colspan 展开、子表头在下一行
            if any(item["colspan"] > 1 for item in grid.anchors(row)):
                end = nxt
    return min(end, row + 2, grid.nrows - 1)


def _header_matrix(grid: _Grid, start: int, end: int) -> tuple[list[list[dict[str, Any]]], int]:
    ncols = max((item["col"] + item["colspan"]
                 for row in range(start, end + 1)
                 for item in grid.anchors(row)), default=0)
    ncols = max(1, min(ncols, grid.ncols))
    matrix: list[list[dict[str, Any]]] = []
    for row in range(start, end + 1):
        cells: list[dict[str, Any]] = []
        for item in grid.anchors(row):
            col = item["col"]
            if col >= ncols:
                continue
            colspan = min(item["colspan"], ncols - col)
            rowspan = min(item["rowspan"], end - row + 1)
            cells.append({"text": _label(item["text"]), "colspan": colspan, "rowspan": rowspan})
        if cells:  # 被上一行 rowspan 完全覆盖的空行不单独成行
            matrix.append(cells)
    return matrix, ncols


def _body_of(text: str) -> str:
    """去掉章节/序号前缀后的正文，用于识别模板里的重复行。"""
    return re.sub(
        r"^\s*(?:[一二三四五六七八九十]+、|（[一二三四五六七八九十]+）|"
        r"\([一二三四五六七八九十]+\)|\d+[.、．])\s*", "", _text(text))


def _is_section_row(text: str) -> bool:
    if not text:
        return False
    if _SECTION.match(text) and len(text) <= 60:
        return True
    # 「审计说明：」「审计结论：」这类短标题也是章节
    return (len(text) <= 24 and text.endswith(("：", ":"))
            and any(token in text for token in _NARRATIVE))


def _is_narrative_break(text: str) -> bool:
    if not text:
        return False
    if any(token in text for token in _NARRATIVE):
        return True
    return len(text) > 80 and not _SECTION.match(text)


def _row_kind(text: str) -> str:
    first = _label(text)
    if any(token in first for token in _SUBTOTAL):
        return "total" if ("合计" in first or "总计" in first) else "subtotal"
    return "data"


def _table_rows(grid: _Grid, start: int, ncols: int) -> tuple[list[dict[str, Any]], int, int]:
    """解析表体，返回 ``(行, 结束行, 预留空白行数)``。

    * 表内空白段按「可填写行」保留少量（每段最多 3 行），并累计模板预留总数；
    * 只有章节/合计、没有数据行的表（如函证汇总空白表）保留最多 6 行填写行；
    * 叙述开始前的尾部空白不展开，但计入 ``blankRowsTotal``。
    """
    rows: list[dict[str, Any]] = []
    cursor = start
    blank_run = 0
    blank_total = 0

    def _emit_blanks(count: int) -> None:
        for _ in range(min(count, 3)):
            rows.append({"kind": "blank", "cells": []})

    while cursor < grid.nrows:
        if grid.is_blank(cursor):
            blank_run += 1
            cursor += 1
            continue
        anchors = grid.anchors(cursor)
        if not anchors:
            cursor += 1
            continue
        text = grid.row_text(cursor)
        # 叙述段 / 审计说明：表格结束
        if _is_narrative_break(text):
            break
        if blank_run:
            _emit_blanks(blank_run)
            blank_total += blank_run
            blank_run = 0
        # 表内分组行：一、关联方
        if _is_section_row(text) and len(anchors) == 1:
            rows.append({
                "kind": "section", "text": _label(text),
                "cells": [{"text": _label(text), "colspan": ncols, "rowspan": 1}],
            })
            cursor += 1
            continue
        # 表内整行说明（核对内容说明、选取测试方法、□ 勾选项…）：按注释行渲染
        first_text = anchors[0]["text"] if anchors else ""
        if ((len(anchors) == 1 and len(text) > 20)
                or first_text.startswith(("□", "■"))
                or "选取测试项目的方法" in text):
            rows.append({
                "kind": "note",
                "cells": [{"text": _label(text), "colspan": ncols, "rowspan": 1}],
            })
            cursor += 1
            continue
        cells: list[dict[str, Any]] = []
        for item in anchors:
            if item["col"] >= ncols:
                continue
            cells.append({
                "text": _label(item["text"]),
                "colspan": min(item["colspan"], ncols - item["col"]),
                "rowspan": 1,
            })
        rows.append({"kind": _row_kind(text), "cells": cells})
        cursor += 1

    # 尾部空白：没有数据行的空白表保留填写行；有数据行的只记数不铺满
    if blank_run:
        blank_total += blank_run
        if not any(row["kind"] in ("data", "subtotal", "total") for row in rows):
            for _ in range(min(blank_run, MAX_BLANK_ROWS)):
                rows.append({"kind": "blank", "cells": []})
    return rows, cursor, blank_total


def _program_table_rows(grid: _Grid, start: int) -> int:
    """跳过程序表表体，返回结束行（不把程序正文塞进模板块）。"""
    cursor = start
    blank_run = 0
    while cursor < grid.nrows:
        if grid.is_blank(cursor):
            blank_run += 1
            if blank_run >= 3:
                return cursor
            cursor += 1
            continue
        text = grid.row_text(cursor)
        # 程序正文本身很长，不能按长度判"叙述段"；只认明确的结束标志/章节标题
        if any(token in text for token in _NARRATIVE) or _is_section_row(text):
            return cursor
        blank_run = 0
        cursor += 1
    return cursor


# --------------------------------------------------------------------------- #
# 主入口
# --------------------------------------------------------------------------- #
def structure_of(layout: Optional[Mapping[str, Any]], workpaper_name: str = "",
                 program_count: int = 0) -> Optional[dict[str, Any]]:
    """把版式解析成可渲染的结构块；无版式时返回 ``None``。"""
    if not isinstance(layout, Mapping) or not layout.get("cells"):
        return None
    grid = _Grid(layout)
    meta, meta_rows = _meta_rows(grid)
    title, title_row = _title_of(grid, meta_rows)

    cursor = max(title_row + 1, (max(meta_rows) + 1) if meta_rows else 0)
    blocks: list[dict[str, Any]] = []
    tables = data_rows = blank_total = program_rows = 0

    while cursor < grid.nrows:
        if grid.is_blank(cursor):
            cursor += 1
            continue
        anchors = grid.anchors(cursor)
        if not anchors:
            cursor += 1
            continue
        text = grid.row_text(cursor)

        # 页头残留（编制/复核/日期）直接跳过
        if _META_ONLY.match(text) or (
                len(anchors) == 1 and _META_ONLY.match(anchors[0]["text"])):
            cursor += 1
            continue

        # 表头
        if _looks_like_header(grid, cursor):
            header_end = _header_end(grid, cursor)
            header, ncols = _header_matrix(grid, cursor, header_end)
            header_texts = " ".join(
                cell["text"] for row in header for cell in row)
            is_program = (_PROGRAM_WORD in header_texts
                          and (_PROGRAM_INDEX in header_texts or _PROGRAM_EXEC in header_texts))
            if is_program:
                end = _program_table_rows(grid, header_end + 1)
                blocks.append({
                    "type": "programs",
                    "count": int(program_count),
                    "note": "审计程序正文见下方「程序表」",
                })
                program_rows += max(0, end - header_end - 1)
                cursor = end
                continue
            rows, end, blank = _table_rows(grid, header_end + 1, ncols)
            widths = layout.get("col_widths") or {}
            table = {
                "type": "table",
                "columns": ncols,
                "widths": [widths.get(i, widths.get(str(i))) for i in range(ncols)],
                "header": header,
                "rows": rows,
                "blankRows": min(blank, MAX_BLANK_ROWS),
                "blankRowsTotal": blank,
                "stats": {
                    "data": sum(1 for row in rows if row["kind"] == "data"),
                    "section": sum(1 for row in rows if row["kind"] == "section"),
                    "subtotal": sum(1 for row in rows if row["kind"] == "subtotal"),
                    "total": sum(1 for row in rows if row["kind"] == "total"),
                },
            }
            blocks.append(table)
            tables += 1
            data_rows += table["stats"]["data"]
            blank_total += blank
            cursor = end
            continue

        # 章节 / 段落 / 两列 KV
        if len(anchors) == 1:
            body = _body_of(text)
            if body and any(body == _body_of(item.get("text", ""))
                            for item in blocks[-2:] if item.get("text")):
                cursor += 1
                continue  # 模板里的重复行（如同一句同时写在两行）
            if _is_section_row(text):
                blocks.append({"type": "section", "text": _label(text)})
            else:
                blocks.append({"type": "paragraph", "text": text})
            cursor += 1
            continue

        # 连续两列行 → 合成一个 kv 小表
        kv_rows: list[dict[str, str]] = []
        start = cursor
        while cursor < grid.nrows:
            row_anchors = grid.anchors(cursor)
            if not row_anchors or len(row_anchors) > 2:
                break
            row_text = grid.row_text(cursor)
            if _is_narrative_break(row_text) and len(kv_rows) > 0:
                break
            label = row_anchors[0]["text"]
            value = row_anchors[1]["text"] if len(row_anchors) > 1 else ""
            if not label:
                break
            kv_rows.append({"label": label, "value": value})
            cursor += 1
        if kv_rows:
            blocks.append({"type": "kv", "rows": kv_rows})
        elif cursor == start:
            blocks.append({"type": "paragraph", "text": text})
            cursor += 1

    if not blocks:
        return None
    return {
        "title": title,
        # 模板标题已包含在底稿名称里时不再重复显示
        "showTitle": bool(title and _norm(title) not in _norm(workpaper_name)),
        "meta": meta,
        "blocks": blocks,
        "stats": {
            "blocks": len(blocks),
            "tables": tables,
            "dataRows": data_rows,
            "blankRows": blank_total,
            "programRows": program_rows,
        },
    }
