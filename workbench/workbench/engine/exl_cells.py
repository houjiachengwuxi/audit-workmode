# -*- coding: utf-8 -*-
"""eCPA 底稿（``.exl``）**数值单元格**解码器。

``.exl`` 是私有二进制格式（不是 Excel/OLE/ZIP）。本模块只做一件确定的事：
从字节流中按已知记录签名取出**数值单元格**，供底稿视图在不伪造数据的前提下补充
``WorkPaperData`` 缺失时的金额。

已实测并支持的数值记录签名
--------------------------
========  ===================================================  ========  ==========================
签名      字节布局                                              长度      字段顺序
========  ===================================================  ========  ==========================
``s1``    ``07 00 | col(u16 LE) | row(u16 LE) | value(f64 LE)``  14        **列在前、行在后**
``s2``    ``03 07 00 | col(u16 LE) | row(u16 LE) | value(f64)``  15        同上（``03`` 为前缀）
``s3``    ``06 23 | row(u16 LE) | col(u16 LE) | style(u16) | value(f64)``  16  **行在前、列在后**
========  ===================================================  ========  ==========================

``04 09 07 00`` 等零值/整型记录**只登记到 ``unparsed``，不进入 cells**：零值由
``WorkPaperData`` 负责，不能用 0 充数（否则会把"无数据"伪装成"余额为零"）。

解码边界
--------
* 顺序扫描：命中已知签名即前进**整条记录**，避免记录内部字节被再次命中造成重叠误报。
* 坐标校验：``row < 4096``、``col < 256``、``style < 4096``（仅 s3）。
* 数值校验：``math.isfinite(value)`` 且 ``0.005 <= abs(value) < 1e12``——半厘门槛用于
  过滤样式字节被误读成 ``1e-300`` 之类的伪值；上限用于过滤明显越界的伪金额。
* 只收**非零**值（绝对值 ≥ 0.005）；不补 0、不猜缺失、不做文本单元格解码。
* 重复 ``(row, col)`` 保留**首次**出现的值，并在 ``unparsed`` 中登记重复数。
* 结果按 ``(row, col)`` 升序排序，保证同一文件重复解码逐项一致。
"""

from __future__ import annotations

import math
import re
import struct
from pathlib import Path
from typing import Optional

__all__ = [
    "MIN_VALUE",
    "MAX_VALUE",
    "MAX_ROW",
    "MAX_COL",
    "MAX_STYLE",
    "parse_exl_cells",
    "parse_exl_cells_bytes",
]

#: 非零门槛（半厘）：过滤伪值，同时不把真实的分位金额丢掉
MIN_VALUE = 0.005

#: 数值上限（一万亿）：超过即视为样式/字节错位产生的伪值
MAX_VALUE = 1e12

#: 坐标上限（与 ``wp_template.parse_exl`` 的区域坐标校验保持一致）
MAX_ROW = 4096
MAX_COL = 256

#: 样式编号上限（仅 ``06 23`` 签名含 style 字段）
MAX_STYLE = 4096

_SIG1 = b"\x07\x00"
_SIG2 = b"\x03\x07\x00"
_SIG3 = b"\x06\x23"
#: 零值/整型记录：只登记，不解码（避免以 0 充数）
_ZERO_SIG = b"\x04\x09\x07\x00"

#: 候选记录起点（一次扫描定位，避免逐字节循环）
_SIGNATURE_RE = re.compile(
    b"\x03\x07\x00"     # s2
    b"|\x07\x00"        # s1
    b"|\x06\x23"        # s3
    b"|\x04\x09\x07\x00"  # 零值/整型（仅登记）
)

_UNPARSED_REASON_ZERO = (
    "零值/整型记录：已登记但未解码；零值由 WorkPaperData 负责，解码器不以 0 充数"
)
_UNPARSED_REASON_DUP = "同一 (row, col) 出现多条数值记录，保留首次值并登记重复数"


def _u16(raw: bytes, offset: int) -> Optional[int]:
    if offset + 2 > len(raw):
        return None
    return int.from_bytes(raw[offset:offset + 2], "little")


def _f64(raw: bytes, offset: int) -> Optional[float]:
    if offset + 8 > len(raw):
        return None
    try:
        return struct.unpack("<d", raw[offset:offset + 8])[0]
    except struct.error:  # pragma: no cover - 长度已前置校验
        return None


def _accepted(row: int, col: int, value: float, style: Optional[int] = None) -> bool:
    """坐标/样式/数值三重校验；不满足即视为伪命中，不进入结果。"""
    if not (0 <= row < MAX_ROW and 0 <= col < MAX_COL):
        return False
    if style is not None and not (0 <= style < MAX_STYLE):
        return False
    if not math.isfinite(value):
        return False
    return MIN_VALUE <= abs(value) < MAX_VALUE


def parse_exl_cells_bytes(
    raw: bytes, source: str = "<memory>"
) -> tuple[list[dict], list[dict]]:
    """从 ``.exl`` 字节流解出数值单元格，返回 ``(cells, unparsed)``。

    参数
    ----
    raw
        ``.exl`` 文件的完整字节内容（调用方负责只读读取）。
    source
        来源标识，仅用于诊断/日志语义（本函数不写文件、不依赖路径）。

    返回
    ----
    cells
        ``[{"row": int, "col": int, "value": float, "signature": "s1"|"s2"|"s3"}]``，
        仅含**非零**值，按 ``(row, col)`` 升序；同一坐标只保留首次出现的值。
    unparsed
        ``[{"signature": str, "count": int, "byte_range": [start, end], "reason": str}]``，
        对零值/整型记录（如 ``04 09 07 00``）与重复坐标逐类登记，不静默丢弃。

    说明
    ----
    ``source`` 不影响解码结果；同一 ``raw`` 两次调用必须得到逐项相同的结果。
    """
    cells: list[dict] = []
    seen: dict[tuple[int, int], float] = {}
    duplicates = 0
    duplicate_span: list[int] = []
    unparsed_stats: dict[str, dict] = {}

    def register(signature: str, start: int, end: int, reason: str) -> None:
        entry = unparsed_stats.get(signature)
        if entry is None:
            unparsed_stats[signature] = {
                "signature": signature,
                "count": 1,
                "byte_range": [start, end],
                "reason": reason,
            }
            return
        entry["count"] += 1
        entry["byte_range"][0] = min(entry["byte_range"][0], start)
        entry["byte_range"][1] = max(entry["byte_range"][1], end)

    cursor = 0
    size = len(raw)
    while cursor < size:
        match = _SIGNATURE_RE.search(raw, cursor)
        if match is None:
            break
        start = match.start()

        if raw.startswith(_SIG2, start):
            # s2 = s1 的 03 前缀；有效记录从 start+1 开始（列在前、行在后）
            end = start + 15
            col = _u16(raw, start + 3)
            row = _u16(raw, start + 5)
            value = _f64(raw, start + 7)
            if None in (row, col, value) or not _accepted(row, col, value):
                cursor = start + 1
                continue
            signature = "s2"
        elif raw.startswith(_SIG1, start):
            end = start + 14
            col = _u16(raw, start + 2)
            row = _u16(raw, start + 4)
            value = _f64(raw, start + 6)
            if None in (row, col, value) or not _accepted(row, col, value):
                cursor = start + 1
                continue
            signature = "s1"
        elif raw.startswith(_SIG3, start):
            end = start + 16
            row = _u16(raw, start + 2)
            col = _u16(raw, start + 4)
            style = _u16(raw, start + 6)
            value = _f64(raw, start + 8)
            if None in (row, col, style, value) or not _accepted(
                row, col, value, style
            ):
                cursor = start + 1
                continue
            signature = "s3"
        else:
            # 零值/整型记录：只登记，不进入 cells
            end = start + len(_ZERO_SIG)
            register("04 09 07 00", start, end, _UNPARSED_REASON_ZERO)
            cursor = min(end, size)
            continue

        key = (row, col)
        if key in seen:
            duplicates += 1
            duplicate_span.extend([start, end])
        else:
            seen[key] = float(value)
            cells.append({
                "row": int(row),
                "col": int(col),
                "value": float(value),
                "signature": signature,
            })
        cursor = min(end, size)

    unparsed = [
        {
            "signature": entry["signature"],
            "count": entry["count"],
            "byte_range": entry["byte_range"],
            "reason": entry["reason"],
        }
        for entry in unparsed_stats.values()
    ]
    if duplicates:
        unparsed.append({
            "signature": "duplicate",
            "count": duplicates,
            "byte_range": [min(duplicate_span), max(duplicate_span)],
            "reason": _UNPARSED_REASON_DUP,
        })

    unparsed.sort(key=lambda item: item["byte_range"][0])
    cells.sort(key=lambda item: (item["row"], item["col"]))
    return cells, unparsed


def parse_exl_cells(path: str | Path) -> tuple[list[dict], list[dict]]:
    """读取 ``.exl`` 文件并解出数值单元格（只读，不修改源文件）。

    行为与 :func:`parse_exl_cells_bytes` 完全一致；只是多了文件读取。
    """
    p = Path(path)
    return parse_exl_cells_bytes(p.read_bytes(), source=str(p))
