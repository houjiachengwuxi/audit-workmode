# -*- coding: utf-8 -*-
"""底稿单元格白名单与只读护栏（M2E，**纯判定、无 IO**）。

定位
----
M2E 目标：在系统内直接填写底稿，但**不得覆盖引擎取数/已填数值**。本模块只回答
两个问题，不读写任何文件：

1. 这份底稿里哪些单元格**允许写**（:func:`editable_cells`）；
2. 某个 `(row, col)` **为什么不能写**（:func:`check_editable`）。

判定口径（华泰 ``.eadt`` 实测基线：475 格 / 11 份底稿）
------------------------------------------------------
- **可编辑**：``WorkPaperData`` 中存在、``vData`` 为空，且未命中以下任一锁定；
- **公式锁**：``WorkPaperData.Tag`` 非空；``WorkPaperFormat.FormatType=21``；
  ``FormatType=8`` 的整列锁（``Row=-1`` 的 ``Col``）；
- **表头锁**：``FormatType=9`` / ``20``（``Row>=0`` 的单元格级；``9`` 的 ``Row<0``
  是整表级格式，不按单元格处理）。

为什么护栏要先判公式/表头、再判"已填"
------------------------------------
实测公式格与表头格**本身带着已填数值**（如 WP524 的 24 个 ``Tag`` 格、30 个
``FormatType=21`` 格全部非空）。若先判"非空"就会把它们一律报成「已填数值只读」，
丢失「引擎计算格」的准确原因，也不符合验收口径（写公式格须返回「引擎计算格」）。
故顺序为：**公式 → 表头 → 非空/不存在 → 可写**。
"""

from __future__ import annotations

from typing import Any, Optional

import pandas as pd

__all__ = [
    "NOT_BLANK_REASON",
    "FORMULA_REASON",
    "HEADER_REASON",
    "locked_cells",
    "locked_columns",
    "editable_cells",
    "check_editable",
    "numeric_columns",
]

#: 已填/源数据只读的统一提示（改数须走调整分录或 Excel 回灌）
NOT_BLANK_REASON = "源数据/已填数值为只读；改数请走调整分录或 Excel 回灌"
#: 引擎计算格提示
FORMULA_REASON = "引擎计算格，只读"
#: 表头/静态标签提示
HEADER_REASON = "表头/标签，只读"

#: 公式单元格级格式
_FORMULA_FORMAT_TYPES = frozenset({21})
#: 整列锁格式（``Row=-1``）
_COLUMN_LOCK_FORMAT_TYPE = 8
#: 表头/标签格式（仅 ``Row>=0`` 按单元格计）
_HEADER_FORMAT_TYPES = frozenset({9, 20})
#: 数值列格式（``Row=-1`` 且命中这些类型即为数值列）
_NUMERIC_FORMAT_TYPES = frozenset({11, 12, 13, 15, 16, 17})

#: 取 ``WorkPaperFormat`` 的候选位置（优先属性，其次 extras）
_FORMAT_ATTR_CANDIDATES: tuple[str, ...] = (
    "workpaper_format",
    "edt::WorkPaperFormat",
    "wp_formats",
)
#: 取 ``WorkPaperData`` 的候选 extras 键（正常入口为 ledger.workpaper_data）
_DATA_ATTR_CANDIDATES: tuple[str, ...] = (
    "workpaper_data",
    "edt::WorkPaperData",
)


# --------------------------------------------------------------------------- #
# 取值小工具
# --------------------------------------------------------------------------- #
def _to_int(value: Any) -> Optional[int]:
    """宽松转 int（空/NaN/非数字返回 None），用于 Row/Col/WorkPaperID。"""
    if value is None or isinstance(value, bool):
        return None
    try:
        if isinstance(value, float) and value != value:   # NaN
            return None
    except (TypeError, ValueError):  # pragma: no cover - 防御性
        pass
    try:
        return int(value)
    except (TypeError, ValueError):
        try:
            return int(float(str(value).strip()))
        except (TypeError, ValueError):
            return None


def _is_blank(value: Any) -> bool:
    """单元格是否为空。

    eCPA 把空值序列化为字符串 ``"''"``（两个单引号），故除 ``None``/``NaN``/空白外，
    带引号的空串也按空处理；否则会把全部空白格误判为"已填"。
    """
    if value is None:
        return True
    try:
        if isinstance(value, float) and value != value:
            return True
    except (TypeError, ValueError):  # pragma: no cover - 防御性
        pass
    text = str(value).strip()
    return text in {"", "''", '""'}


def _tag_text(value: Any) -> str:
    """公式 Tag 归一化：去空白与成对引号；空公式（``''``）返回空串。"""
    if _is_blank(value):
        return ""
    text = str(value).strip()
    while len(text) >= 2 and (
        (text[0] == "'" and text[-1] == "'") or (text[0] == '"' and text[-1] == '"')
    ):
        text = text[1:-1].strip()
    return text


def _frame_from(ledger: Any, candidates: tuple[str, ...]) -> pd.DataFrame:
    """按候选名从 ``ledger`` 属性或 ``ledger.extras`` 中取 DataFrame（缺失返回空表）。"""
    for name in candidates:
        frame = getattr(ledger, name, None)
        if isinstance(frame, pd.DataFrame):
            return frame
    extras = getattr(ledger, "extras", None)
    if isinstance(extras, dict):
        for name in candidates:
            frame = extras.get(name)
            if isinstance(frame, pd.DataFrame):
                return frame
    return pd.DataFrame()


def _workpaper_data(ledger: Any) -> pd.DataFrame:
    """``WorkPaperData``（底稿单元格数据）。"""
    return _frame_from(ledger, _DATA_ATTR_CANDIDATES)


def _workpaper_format(ledger: Any) -> pd.DataFrame:
    """``WorkPaperFormat``（单元格格式/公式定义）。"""
    return _frame_from(ledger, _FORMAT_ATTR_CANDIDATES)


def _records(frame: pd.DataFrame, columns: tuple[str, ...]) -> list[dict[str, Any]]:
    """按需列取记录（列缺失时返回空列表，不抛异常）。"""
    if frame is None or len(frame) == 0:
        return []
    if not set(columns) <= set(getattr(frame, "columns", [])):
        return []
    return [{col: rec.get(col) for col in columns} for rec in frame.to_dict("records")]


# --------------------------------------------------------------------------- #
# 1. 锁定集合
# --------------------------------------------------------------------------- #
def locked_cells(ledger: Any, workpaper_id: int) -> set[tuple[int, int]]:
    """该底稿的**单元格级**只读集合 ``{(row, col)}``。

    命中任一即锁定：
    - ``WorkPaperData.Tag`` 非空（引擎取数公式）；
    - ``WorkPaperFormat.FormatType=21``（公式单元格）；
    - ``FormatType=9`` / ``20`` 且 ``Row>=0``（表头/静态标签）。

    整列锁（``FormatType=8``）由 :func:`locked_columns` 单独返回。
    """
    wid = _to_int(workpaper_id)
    if wid is None:
        return set()

    locked: set[tuple[int, int]] = set()
    for rec in _records(_workpaper_data(ledger), ("WorkPaperID", "Row", "Col", "Tag")):
        if _to_int(rec.get("WorkPaperID")) != wid:
            continue
        row, col = _to_int(rec.get("Row")), _to_int(rec.get("Col"))
        if row is None or col is None:
            continue
        if _tag_text(rec.get("Tag")):
            locked.add((row, col))

    for rec in _records(
        _workpaper_format(ledger), ("WorkPaperID", "FormatType", "Row", "Col")
    ):
        if _to_int(rec.get("WorkPaperID")) != wid:
            continue
        fmt, row, col = (
            _to_int(rec.get("FormatType")),
            _to_int(rec.get("Row")),
            _to_int(rec.get("Col")),
        )
        if fmt is None or row is None or col is None:
            continue
        if fmt in _FORMULA_FORMAT_TYPES:
            locked.add((row, col))
        elif fmt in _HEADER_FORMAT_TYPES and row >= 0:
            locked.add((row, col))
    return locked


def locked_columns(ledger: Any, workpaper_id: int) -> set[int]:
    """该底稿的**整列锁**列号集合（``FormatType=8`` 且 ``Row=-1``）。"""
    wid = _to_int(workpaper_id)
    if wid is None:
        return set()
    cols: set[int] = set()
    for rec in _records(
        _workpaper_format(ledger), ("WorkPaperID", "FormatType", "Row", "Col")
    ):
        if _to_int(rec.get("WorkPaperID")) != wid:
            continue
        fmt, row, col = (
            _to_int(rec.get("FormatType")),
            _to_int(rec.get("Row")),
            _to_int(rec.get("Col")),
        )
        if fmt == _COLUMN_LOCK_FORMAT_TYPE and row == -1 and col is not None:
            cols.add(col)
    return cols


# --------------------------------------------------------------------------- #
# 2. 白名单
# --------------------------------------------------------------------------- #
def editable_cells(ledger: Any, workpaper_id: int) -> list[dict[str, Any]]:
    """该底稿的可编辑单元格（**按 ``(row, col)`` 升序**，坐标去重）。

    返回 ``[{"row": int, "col": int, "value": ""}]``。``value`` 统一为空串
    （eCPA 源串 ``"''"`` 已归一，避免把编码细节泄漏给界面）。
    区域（``WorkPaperDataName``）不参与白名单：区域是聚合值，本期不开放改写。
    """
    wid = _to_int(workpaper_id)
    if wid is None:
        return []
    locked = locked_cells(ledger, wid)
    locked_cols = locked_columns(ledger, wid)

    out: list[dict[str, Any]] = []
    seen: set[tuple[int, int]] = set()
    source_rows = 0
    for rec in _records(_workpaper_data(ledger), ("WorkPaperID", "Row", "Col", "vData")):
        if _to_int(rec.get("WorkPaperID")) != wid:
            continue
        source_rows += 1
        if not _is_blank(rec.get("vData")):
            continue
        row, col = _to_int(rec.get("Row")), _to_int(rec.get("Col"))
        if row is None or col is None:
            continue
        if (row, col) in locked or col in locked_cols or (row, col) in seen:
            continue
        seen.add((row, col))
        out.append({"row": row, "col": col, "value": ""})

    # 无 WorkPaperData 行（空态底稿）：按 WorkPaperFormat 生成**空白矩阵**。
    # 只开放格式定义覆盖到的行列，并排除表头/公式/整列锁；不臆造业务内容。
    if source_rows == 0:
        max_row = max_col = -1
        for rec in _records(
            _workpaper_format(ledger), ("WorkPaperID", "Row", "Col")
        ):
            if _to_int(rec.get("WorkPaperID")) != wid:
                continue
            row, col = _to_int(rec.get("Row")), _to_int(rec.get("Col"))
            if row is not None and row >= 0:
                max_row = max(max_row, row)
            if col is not None and col >= 0:
                max_col = max(max_col, col)
        if max_row >= 0 and max_col >= 0:
            for row in range(max_row + 1):
                for col in range(max_col + 1):
                    if (row, col) in locked or col in locked_cols:
                        continue
                    types = _format_types_at(ledger, wid, row, col)
                    if types & (_HEADER_FORMAT_TYPES | _FORMULA_FORMAT_TYPES):
                        continue
                    out.append({"row": row, "col": col, "value": ""})

    out.sort(key=lambda item: (item["row"], item["col"]))
    return out


# --------------------------------------------------------------------------- #
# 3. 单格判定
# --------------------------------------------------------------------------- #
def _format_types_at(ledger: Any, wid: int, row: int, col: int) -> set[int]:
    """该坐标命中的 ``FormatType`` 集合（只取精确坐标；``9`` 的负行整表格式不计）。"""
    types: set[int] = set()
    for rec in _records(
        _workpaper_format(ledger), ("WorkPaperID", "FormatType", "Row", "Col")
    ):
        if _to_int(rec.get("WorkPaperID")) != wid:
            continue
        if _to_int(rec.get("Row")) != row or _to_int(rec.get("Col")) != col:
            continue
        fmt = _to_int(rec.get("FormatType"))
        if fmt is None:
            continue
        if fmt in _HEADER_FORMAT_TYPES and row < 0:
            continue
        types.add(fmt)
    return types


def _has_data_rows(ledger: Any, wid: int) -> bool:
    """该底稿在 ``WorkPaperData`` 中是否存在任何单元格行（含空白）。"""
    for rec in _records(_workpaper_data(ledger), ("WorkPaperID",)):
        if _to_int(rec.get("WorkPaperID")) == wid:
            return True
    return False


def _format_grid(ledger: Any, wid: int) -> tuple[int, int]:
    """按 ``WorkPaperFormat`` 推断空白矩阵的最大 ``(row, col)``；无定义返回 ``(-1, -1)``。"""
    max_row = max_col = -1
    for rec in _records(_workpaper_format(ledger), ("WorkPaperID", "Row", "Col")):
        if _to_int(rec.get("WorkPaperID")) != wid:
            continue
        row, col = _to_int(rec.get("Row")), _to_int(rec.get("Col"))
        if row is not None and row >= 0:
            max_row = max(max_row, row)
        if col is not None and col >= 0:
            max_col = max(max_col, col)
    return max_row, max_col


def check_editable(
    ledger: Any, workpaper_id: int, row: int, col: int
) -> tuple[bool, str, str]:
    """判断单个单元格能否写入。

    返回 ``(ok, reason, code)``，``code ∈ {"ok", "not_blank", "formula", "header"}``。
    判定顺序为 **公式 → 表头 → 非空/不存在 → 可写**（原因见模块 docstring）。
    """
    wid, r, c = _to_int(workpaper_id), _to_int(row), _to_int(col)
    if wid is None or r is None or c is None:
        return False, NOT_BLANK_REASON, "not_blank"

    # 公式锁：整列锁 / Tag / FormatType=21
    if c in locked_columns(ledger, wid):
        return False, FORMULA_REASON, "formula"
    raw: Any = None
    present = False
    tag = ""
    for rec in _records(_workpaper_data(ledger), ("WorkPaperID", "Row", "Col", "Tag", "vData")):
        if _to_int(rec.get("WorkPaperID")) != wid:
            continue
        if _to_int(rec.get("Row")) != r or _to_int(rec.get("Col")) != c:
            continue
        present = True
        raw = rec.get("vData")
        tag = _tag_text(rec.get("Tag"))
        break
    types = _format_types_at(ledger, wid, r, c)
    if tag or types & _FORMULA_FORMAT_TYPES:
        return False, FORMULA_REASON, "formula"

    # 表头锁：FormatType=9/20（单元格级）
    if types & _HEADER_FORMAT_TYPES:
        return False, HEADER_REASON, "header"

    # 非空白 / 源表中不存在
    if not present:
        # 空态底稿：格式定义覆盖范围内允许填写（空白矩阵）
        if not _has_data_rows(ledger, wid):
            max_row, max_col = _format_grid(ledger, wid)
            if 0 <= r <= max_row and 0 <= c <= max_col:
                return True, "", "ok"
        return False, NOT_BLANK_REASON, "not_blank"
    if not _is_blank(raw):
        return False, NOT_BLANK_REASON, "not_blank"
    return True, "", "ok"


# --------------------------------------------------------------------------- #
# 4. 数值列
# --------------------------------------------------------------------------- #
def numeric_columns(ledger: Any, workpaper_id: int) -> set[int]:
    """该底稿的**数值列**列号集合。

    口径：``WorkPaperFormat`` 中 ``Row=-1`` 且 ``FormatType ∈ {11,12,13,15,16,17}``
    的 ``Col``（金额/数量列；写入时须可解析为数字）。
    """
    wid = _to_int(workpaper_id)
    if wid is None:
        return set()
    cols: set[int] = set()
    for rec in _records(
        _workpaper_format(ledger), ("WorkPaperID", "FormatType", "Row", "Col")
    ):
        if _to_int(rec.get("WorkPaperID")) != wid:
            continue
        fmt, row, col = (
            _to_int(rec.get("FormatType")),
            _to_int(rec.get("Row")),
            _to_int(rec.get("Col")),
        )
        if row == -1 and fmt in _NUMERIC_FORMAT_TYPES and col is not None:
            cols.add(col)
    return cols
