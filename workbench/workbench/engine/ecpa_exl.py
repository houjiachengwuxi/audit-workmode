# -*- coding: utf-8 -*-
"""eCPA 底稿版式（``.exl``）**结构解码器**：TLV 记录流。

``.exl`` 不是 OLE/Compound、不是 ZIP、不是 BIFF。实测（8,908 个文件 / 5,908 个唯一内容）
它是**单层 TLV 记录流**::

    record     := tag : u8 , len : u8 , payload[len]
    file       := record* TERMINATOR
    TERMINATOR := 0x0A        （文件最后 1 字节，无 len 字段）

帧覆盖 **99.983%**（59,419,992 / 59,429,941 字节），零重同步 91.55%，
5,908/5,908 个文件末字节为 ``0x0A``。规格与验证矩阵见
``projects/06_test/36_yourneed20261201攻坚_2026-12-02/03_outputs/08_exl/REPORT_exl-format.md``。

与既有解析器的分工
------------------
* :mod:`workbench.engine.wp_template` ``parse_exl_bytes``：**启发式**正则扫描区域名/列绑定/
  表头文字（无坐标）。保留不动（4 处消费方在用）。
* :mod:`workbench.engine.exl_cells`：**签名扫描**取数值单元格（无结构）。
* **本模块**：按 TLV 帧做**结构解码** —— 给出 ``(row, col)`` 显式坐标的文本单元格、合并区、
  sheet 名、区域名表项、行格式/字体/数字格式。坐标不需要推断：``0x04`` 记录里写着。

严格性（与仓库纪律一致）
------------------------
1. **不跳头**：从偏移 0 按 ``tag+len`` 步进（头 8 字节本身就是前两条记录，不是魔数）。
2. **不猜**：语义未定的 tag 只登记字节数与条数（``unresolved``），不推断含义。
3. **不静默**：坏 len / 截断 / 重同步逐条进 ``resync_gaps`` 与 ``truncated``，覆盖字节数逐项可查。
4. **不抛异常**：任何输入都返回 :class:`ExlDocument`，调用方据 ``coverage``/``truncated`` 判断可用性。
5. **确定性**：同一 ``raw`` 两次解析逐项一致（排序固定）。

未解项（如实登记，勿当结论）
----------------------------
* ``0x00``（全语料 14.0% 字节 / 3.07 M 条，平均 2.7 B）：疑为密集单元格槽，语义未定。
* ``0xff`` 长 blob 首块、``0x80`` 页面设置、``0x01`` 的 15 字节变体（行高只解 17.4%）。
* ``0xa0`` 的另一种变体（``(len-10) % 8 != 0``）：拒绝并计入 ``unresolved``。
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Optional

__all__ = [
    "TAG_TERMINATOR",
    "TAG_CELL_TEXT",
    "TAG_SHEET",
    "TAG_NUMBER_FORMAT",
    "TAG_ROW_XF",
    "TAG_FONT",
    "TAG_MERGES",
    "TAG_NAMED_BLOCK",
    "TAG_LABEL_TEXT",
    "TAG_ROW_HEIGHT",
    "MAX_ROW",
    "MAX_COL",
    "Cell",
    "Merge",
    "NamedEntry",
    "Font",
    "RowFormat",
    "HeaderCell",
    "ExlDocument",
    "parse_exl_bytes",
    "parse_exl",
    "header_columns",
    "header_matrix",
    "header_bands",
    "parse_exlx_bytes",
    "parse_exl_any",
    "unescape_tilde",
]

# ---------------------------------------------------------------------------
# 标签
# ---------------------------------------------------------------------------
TAG_TERMINATOR = 0x0A
TAG_CELL_TEXT = 0x04        # 单元格文本（含 row/col/xf）—— 坐标来源
TAG_SHEET = 0x85            # 工作表名
TAG_NUMBER_FORMAT = 0x1E    # 数字格式表
TAG_ROW_XF = 0xBE           # 行格式数组（row, first_col, xf[]）
TAG_FONT = 0x31             # 字体
TAG_MERGES = 0xA0           # 合并区域表
TAG_NAMED_BLOCK = 0x8C      # 区域名表块（内含 0x23 表项）
TAG_NAMED_BLOCK_ALT = 0x42  # 区域名表块（另一种块 tag，内容同构）
TAG_LABEL_TEXT = 0x17       # 纯文本标签（~hex 转义）
TAG_ROW_HEIGHT = 0x01       # 行高（15 字节变体）

#: 坐标上限（与 :mod:`workbench.engine.exl_cells` / ``wp_template`` 保持一致）
MAX_ROW = 4096
MAX_COL = 256

#: ``0x23`` 区域名表项标记
_MARK_NAMED = 0x23

#: 表格 blob 记录：payload 内部可能嵌 ``0x23`` 表项
_NAMED_HOST_TAGS = frozenset({TAG_NAMED_BLOCK, TAG_NAMED_BLOCK_ALT})

#: 已知语义的 tag（其余进 unresolved）
_KNOWN_TAGS = frozenset({
    TAG_CELL_TEXT, TAG_SHEET, TAG_NUMBER_FORMAT, TAG_ROW_XF, TAG_FONT,
    TAG_MERGES, TAG_NAMED_BLOCK, TAG_NAMED_BLOCK_ALT, TAG_LABEL_TEXT, TAG_ROW_HEIGHT,
})

#: 已登记但语义未定的 tag（不进 unresolved 的"未知"桶，单独给原因）
_PARTIAL_REASONS: dict[int, str] = {
    0x00: "密集单元格槽/占位：帧正确但载荷语义未定，只登记字节数与条数（不猜）",
    0xFF: "长 blob 首块：跨记录承载，未重组",
    0x80: "页面设置 blob：未解",
    0x06: "行/单元格容器：row 可取，其余字段未解",
    0x18: "标签对象（含文本）：仅 59.9% 可解",
}

#: 单次解析允许的最大重同步次数（防止病态输入造成长循环）
MAX_RESYNC = 200_000


# ---------------------------------------------------------------------------
# 结果模型
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class Cell:
    """一个文本单元格。``enc`` = 1 表示 UTF-16LE，0 表示单字节（GBK/ASCII）。"""

    row: int
    col: int
    xf: int
    enc: int
    text: str
    offset: int

    def as_dict(self) -> dict[str, Any]:
        return {
            "row": self.row, "col": self.col, "xf": self.xf,
            "enc": self.enc, "text": self.text, "offset": self.offset,
        }


@dataclass(frozen=True)
class Merge:
    """合并区域：``(r1..r2) × (c1..c2)``，闭区间。"""

    r1: int
    r2: int
    c1: int
    c2: int
    offset: int = 0

    @property
    def span(self) -> int:
        return self.c2 - self.c1 + 1

    def covers(self, row: int, col: int) -> bool:
        return self.r1 <= row <= self.r2 and self.c1 <= col <= self.c2

    def as_dict(self) -> dict[str, Any]:
        return {"r1": self.r1, "r2": self.r2, "c1": self.c1, "c2": self.c2,
                "offset": self.offset}


@dataclass(frozen=True)
class NamedEntry:
    """区域名表项（Excel「定义名称」对等物）。``index`` 与名字一对一稳定。"""

    index: int
    name: str
    offset: int = 0

    def as_dict(self) -> dict[str, Any]:
        return {"index": self.index, "name": self.name, "offset": self.offset}


@dataclass(frozen=True)
class Font:
    """字体记录。``weight`` 400=Normal / 700=Bold；``face`` 缺省表示该记录未携带字面名。"""

    height_twips: int
    weight: int
    face: Optional[str]
    offset: int = 0

    def as_dict(self) -> dict[str, Any]:
        return {"height_twips": self.height_twips, "weight": self.weight,
                "face": self.face, "offset": self.offset}


@dataclass(frozen=True)
class RowFormat:
    """行格式数组：``first_col`` 起每列一个 XF 索引。"""

    row: int
    first_col: int
    xfs: tuple[int, ...]
    offset: int = 0

    def as_dict(self) -> dict[str, Any]:
        return {"row": self.row, "first_col": self.first_col,
                "xfs": list(self.xfs), "offset": self.offset}


@dataclass(frozen=True)
class NumberFormat:
    index: int
    code: str
    offset: int = 0

    def as_dict(self) -> dict[str, Any]:
        return {"index": self.index, "code": self.code, "offset": self.offset}


@dataclass(frozen=True)
class HeaderCell:
    """表头候选：一个文本单元格 + 它的横向跨度（``colspan``）。"""

    row: int
    col: int
    text: str
    colspan: int = 1
    offset: int = 0

    def as_dict(self) -> dict[str, Any]:
        return {"row": self.row, "col": self.col, "text": self.text,
                "colspan": self.colspan, "offset": self.offset}


@dataclass
class ExlDocument:
    """一份 ``.exl`` 的结构解码结果。"""

    source: str
    size: int
    sha256: str

    #: 帧统计
    record_count: int = 0
    framed_bytes: int = 0
    term_clean: bool = False
    resync_gaps: list[tuple[int, int]] = field(default_factory=list)
    truncated: bool = False

    #: 结构内容
    sheets: list[str] = field(default_factory=list)
    cells: list[Cell] = field(default_factory=list)
    merges: list[Merge] = field(default_factory=list)
    named: list[NamedEntry] = field(default_factory=list)
    fonts: list[Font] = field(default_factory=list)
    row_formats: list[RowFormat] = field(default_factory=list)
    number_formats: list[NumberFormat] = field(default_factory=list)
    labels: list[str] = field(default_factory=list)

    #: 登记
    empty_cell_records: int = 0
    tag_bytes: dict[int, int] = field(default_factory=dict)
    tag_records: dict[int, int] = field(default_factory=dict)
    unresolved: list[dict[str, Any]] = field(default_factory=list)

    @property
    def coverage(self) -> float:
        """帧覆盖字节占比（含终止符）。"""
        if self.size <= 0:
            return 0.0
        return self.framed_bytes / float(self.size)

    @property
    def max_row(self) -> int:
        return max((c.row for c in self.cells), default=-1)

    @property
    def max_col(self) -> int:
        return max((c.col for c in self.cells), default=-1)

    def cells_at(self, row: int, col: int) -> list[Cell]:
        return [c for c in self.cells if c.row == row and c.col == col]

    def as_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "source": self.source,
            "size": self.size,
            "sha256": self.sha256,
            "record_count": self.record_count,
            "framed_bytes": self.framed_bytes,
            "coverage": round(self.coverage, 6),
            "term_clean": self.term_clean,
            "truncated": self.truncated,
            "resync_gaps": [list(g) for g in self.resync_gaps],
            "sheets": list(self.sheets),
            "cells": [c.as_dict() for c in self.cells],
            "merges": [m.as_dict() for m in self.merges],
            "named": [n.as_dict() for n in self.named],
            "fonts": [f.as_dict() for f in self.fonts],
            "row_formats": [r.as_dict() for r in self.row_formats],
            "number_formats": [n.as_dict() for n in self.number_formats],
            "labels": list(self.labels),
            "empty_cell_records": self.empty_cell_records,
            "tag_bytes": {str(k): v for k, v in sorted(self.tag_bytes.items())},
            "tag_records": {str(k): v for k, v in sorted(self.tag_records.items())},
            "unresolved": [dict(item) for item in self.unresolved],
        }
        return out


# ---------------------------------------------------------------------------
# 小工具
# ---------------------------------------------------------------------------
def _u16(buf: bytes, off: int) -> Optional[int]:
    if off < 0 or off + 2 > len(buf):
        return None
    return int.from_bytes(buf[off:off + 2], "little")


def _u32(buf: bytes, off: int) -> Optional[int]:
    if off < 0 or off + 4 > len(buf):
        return None
    return int.from_bytes(buf[off:off + 4], "little")


def _decode_text(buf: bytes, off: int, charlen: int, enc: int) -> Optional[str]:
    """按 ``charlen`` + ``enc`` 取字符串；长度不足/编码异常返回 ``None``。"""
    if charlen < 0:
        return None
    width = 2 if enc else 1
    end = off + charlen * width
    if end > len(buf):
        return None
    chunk = buf[off:end]
    try:
        if enc:
            return chunk.decode("utf-16-le")
        # 单字节：优先 GBK（eCPA 为简体中文 ANSI），失败退 ASCII
        try:
            return chunk.decode("gbk")
        except UnicodeDecodeError:
            return chunk.decode("latin-1")
    except UnicodeDecodeError:  # pragma: no cover - 防御
        return None


def unescape_tilde(text: str) -> str:
    """解 ``~hhhh`` 转义（eCPA 全局字符串约定，``~cce6~b4fa`` = 「替代」的 GBK 两字节）。

    非转义内容原样保留；``~`` 后不足 4 位十六进制时**原样保留**（不吞字符）。
    """
    if "~" not in text:
        return text
    out: list[str] = []
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if ch == "~" and i + 5 <= n:
            hexpart = text[i + 1:i + 5]
            if all(c in "0123456789abcdefABCDEF" for c in hexpart):
                raw = bytes.fromhex(hexpart)
                try:
                    out.append(raw.decode("gbk"))
                except UnicodeDecodeError:
                    out.append(ch + hexpart)
                i += 5
                continue
        out.append(ch)
        i += 1
    return "".join(out)


# ---------------------------------------------------------------------------
# 主解析
# ---------------------------------------------------------------------------
def parse_exl_bytes(raw: bytes, source: str = "<memory>") -> ExlDocument:
    """解析 ``.exl`` 字节流，返回 :class:`ExlDocument`（结构层，只读、确定性）。

    :param raw: 文件完整字节。
    :param source: 诊断用来源标识（不影响结果）。

    无论输入是否合法都返回文档；损坏部分见 ``resync_gaps`` / ``truncated`` /
    ``unresolved``。**不抛异常**。
    """
    data = raw or b""
    doc = ExlDocument(
        source=source,
        size=len(data),
        sha256=hashlib.sha256(data).hexdigest(),
    )
    if not data:
        doc.unresolved.append({
            "tag": None, "bytes": 0, "records": 0,
            "reason": "空输入：无任何记录",
        })
        return doc

    named_seen: set[tuple[int, str]] = set()
    pos = 0
    size = len(data)
    resync = 0

    while pos < size:
        # 终止符：文件最后 1 字节
        if pos == size - 1:
            if data[pos] == TAG_TERMINATOR:
                doc.framed_bytes += 1
                doc.term_clean = True
                pos += 1
                continue
            # 末字节不是 0x0A：按记录继续尝试（不静默吞掉）
            if pos + 1 >= size:
                break

        if pos + 1 >= size:
            doc.truncated = True
            doc.resync_gaps.append((pos, size))
            break

        tag = data[pos]
        length = data[pos + 1]
        body_start = pos + 2
        body_end = body_start + length

        if body_end > size:
            # len 越界：登记 1 字节重同步，前进 1 字节继续找下一帧
            doc.truncated = True
            doc.resync_gaps.append((pos, pos + 1))
            doc.tag_bytes[tag] = doc.tag_bytes.get(tag, 0) + 1
            doc.tag_records[tag] = doc.tag_records.get(tag, 0) + 1
            pos += 1
            resync += 1
            if resync > MAX_RESYNC:  # pragma: no cover - 病态输入保护
                doc.unresolved.append({
                    "tag": None, "bytes": size - pos, "records": 0,
                    "reason": f"重同步次数超过上限 {MAX_RESYNC}，余下字节未解析",
                })
                break
            continue

        payload = data[body_start:body_end]
        doc.record_count += 1
        doc.framed_bytes += length + 2
        doc.tag_bytes[tag] = doc.tag_bytes.get(tag, 0) + length
        doc.tag_records[tag] = doc.tag_records.get(tag, 0) + 1

        _decode_record(doc, tag, payload, body_start, named_seen)
        pos = body_end

    # ---- 未解登记（按字节降序，原因逐类） ----
    unknown: list[dict[str, Any]] = []
    for tag, nbytes in sorted(doc.tag_bytes.items(), key=lambda kv: -kv[1]):
        if tag in _KNOWN_TAGS:
            continue
        reason = _PARTIAL_REASONS.get(tag, "语义未定：只登记字节数与条数（不猜）")
        unknown.append({
            "tag": tag,
            "tag_hex": f"0x{tag:02x}",
            "bytes": nbytes,
            "records": doc.tag_records.get(tag, 0),
            "reason": reason,
        })
    doc.unresolved.extend(unknown)

    if doc.resync_gaps:
        doc.unresolved.append({
            "tag": None,
            "tag_hex": None,
            "bytes": sum(e - s for s, e in doc.resync_gaps),
            "records": len(doc.resync_gaps),
            "reason": "重同步缺口：这些字节未能按帧解析（len 越界/截断）",
        })

    # ---- 区域名表补齐（跨记录） ----
    # ``0x23`` 表项会被**记录边界切断**（实测：``0x8c`` 记录在 ``BBRQ`` 前 2 字节处结束，
    # 其后续字节落在下一条记录的载荷里）。仅按单记录扫描会漏项，因此补一次全文件强校验扫描。
    _sweep_named_entries(data, doc, named_seen)

    # ---- 稳定排序（确定性） ----
    doc.cells.sort(key=lambda c: (c.row, c.col, c.offset))
    doc.merges.sort(key=lambda m: (m.r1, m.c1, m.r2, m.c2, m.offset))
    doc.named.sort(key=lambda n: (n.index, n.name, n.offset))
    doc.fonts.sort(key=lambda f: f.offset)
    doc.row_formats.sort(key=lambda r: (r.row, r.first_col, r.offset))
    doc.number_formats.sort(key=lambda n: (n.index, n.offset))
    return doc


def _decode_record(
    doc: ExlDocument,
    tag: int,
    payload: bytes,
    offset: int,
    named_seen: set[tuple[int, str]],
) -> None:
    """按 tag 解一条记录；解不出只登记，不影响帧统计。"""
    n = len(payload)

    if tag == TAG_CELL_TEXT:
        if n == 0:
            doc.empty_cell_records += 1
            return
        row, col, xf, charlen = (_u16(payload, 0), _u16(payload, 2),
                                 _u16(payload, 4), _u16(payload, 6))
        if None in (row, col, xf, charlen) or n < 9:
            return
        enc = payload[8]
        expected = 9 + charlen * (2 if enc else 1)
        if expected != n:
            # 变体（多单元格一条记录等）：登记，不硬解读
            doc.unresolved.append({
                "tag": tag, "tag_hex": "0x04", "bytes": n, "records": 1,
                "reason": f"0x04 变体：len={n} 与 9+charlen*{2 if enc else 1}={expected} 不符",
            })
            return
        if charlen == 0:
            doc.empty_cell_records += 1
            return
        if not (0 <= row < MAX_ROW and 0 <= col < MAX_COL):
            doc.unresolved.append({
                "tag": tag, "tag_hex": "0x04", "bytes": n, "records": 1,
                "reason": f"坐标越界：row={row} col={col}",
            })
            return
        text = _decode_text(payload, 9, charlen, enc)
        if text is None:
            doc.unresolved.append({
                "tag": tag, "tag_hex": "0x04", "bytes": n, "records": 1,
                "reason": "文本解码失败（长度/编码不符）",
            })
            return
        doc.cells.append(Cell(row=row, col=col, xf=xf, enc=enc,
                              text=text, offset=offset))
        return

    if tag == TAG_SHEET:
        if n < 4:
            return
        charlen, enc = payload[2], payload[3]
        expected = 4 + charlen * (2 if enc else 1)
        if expected != n:
            doc.unresolved.append({
                "tag": tag, "tag_hex": "0x85", "bytes": n, "records": 1,
                "reason": f"len={n} 与 4+charlen*{2 if enc else 1}={expected} 不符",
            })
            return
        text = _decode_text(payload, 4, charlen, enc)
        if text:
            doc.sheets.append(text)
        return

    if tag == TAG_NUMBER_FORMAT:
        if n < 5:
            return
        index, charlen, enc = _u16(payload, 0), _u16(payload, 2), payload[4]
        expected = 5 + (charlen or 0) * (2 if enc else 1)
        if charlen is None or expected != n:
            return
        code = _decode_text(payload, 5, charlen, enc)
        if code is not None:
            doc.number_formats.append(NumberFormat(index=index or 0, code=code,
                                                   offset=offset))
        return

    if tag == TAG_ROW_XF:
        if n < 4:
            return
        row, first_col = _u16(payload, 0), _u16(payload, 2)
        if row is None or first_col is None or (n - 4) % 2 != 0:
            doc.unresolved.append({
                "tag": tag, "tag_hex": "0xbe", "bytes": n, "records": 1,
                "reason": "行格式数组长度不是 4+2k",
            })
            return
        xfs = tuple(int.from_bytes(payload[i:i + 2], "little")
                    for i in range(4, n, 2))
        doc.row_formats.append(RowFormat(row=row, first_col=first_col,
                                         xfs=xfs, offset=offset))
        return

    if tag == TAG_MERGES:
        # 头 10 字节未解，其后 8 字节一组 (r1,r2,c1,c2)
        if n < 10 or (n - 10) % 8 != 0:
            doc.unresolved.append({
                "tag": tag, "tag_hex": "0xa0", "bytes": n, "records": 1,
                "reason": "0xa0 变体：头部/组长不符（(len-10)%8 != 0）",
            })
            return
        for i in range(10, n, 8):
            r1, r2, c1, c2 = (_u16(payload, i), _u16(payload, i + 2),
                              _u16(payload, i + 4), _u16(payload, i + 6))
            if None in (r1, r2, c1, c2):
                continue
            if not (0 <= r1 <= r2 < MAX_ROW and 0 <= c1 <= c2 < MAX_COL):
                continue
            doc.merges.append(Merge(r1=r1, r2=r2, c1=c1, c2=c2, offset=offset))
        return

    if tag == TAG_FONT:
        if n < 10:
            return
        height = _u32(payload, 0)
        weight = _u32(payload, 6)
        face = None
        if n > 16:
            cand = payload[16:].split(b"\x00", 1)[0]
            if cand and all(32 <= b < 127 for b in cand):
                face = cand.decode("ascii", "ignore")
        doc.fonts.append(Font(height_twips=height or 0, weight=weight or 0,
                              face=face, offset=offset))
        return

    if tag in _NAMED_HOST_TAGS:
        _scan_named_entries(payload, offset, doc, named_seen)
        return

    if tag == TAG_LABEL_TEXT:
        if n < 2:
            return
        raw_text = payload[1:]
        try:
            text = raw_text.decode("gbk")
        except UnicodeDecodeError:
            text = raw_text.decode("latin-1")
        cleaned = unescape_tilde(text).strip()
        if cleaned and cleaned not in doc.labels:
            doc.labels.append(cleaned)
        return

    if tag == TAG_ROW_HEIGHT:
        # 15 字节变体：word@8 = 行高（twips）。其余变体未解，按未解登记。
        if n != 15:
            return
        return

    # 其余 tag：只在 tag_bytes/tag_records 里累计，主循环统一登记


def _scan_named_entries(
    payload: bytes,
    record_offset: int,
    doc: ExlDocument,
    seen: set[tuple[int, str]],
) -> None:
    """在表块 payload 里扫 ``0x23`` 表项：``u8 23 | u32 index | u16 flags | u8 enc | u16 charlen | name``。"""
    i = 0
    n = len(payload)
    while i < n:
        if payload[i] != _MARK_NAMED:
            i += 1
            continue
        if i + 10 > n:
            break
        index = _u32(payload, i + 1)
        enc = payload[i + 7]
        charlen = _u16(payload, i + 8)
        if index is None or charlen is None or charlen == 0:
            i += 1
            continue
        start = i + 10
        name = _decode_text(payload, start, charlen, enc)
        if name is None or not name.isprintable():
            i += 1
            continue
        key = (index, name)
        if key not in seen:
            seen.add(key)
            doc.named.append(NamedEntry(index=index, name=name,
                                        offset=record_offset + start))
        i = start + charlen * (2 if enc else 1)


def parse_exlx_bytes(raw: bytes, source: str = "<memory>") -> ExlDocument:
    """解析 OOXML 工作簿（``.exlx/.xlsx/.xlsm``）为 :class:`ExlDocument`（结构层）。

    实现策略：**复用** :func:`workbench.engine.wp_corpus.read_ooxml_layout`（同一份
    SpreadsheetML 解析，已处理"缺 ``ref`` 的共享公式"这种 eCPA 导出缺陷），只把结果
    适配成本模块的 ``Cell``/``Merge`` 结构，使 :func:`header_bands` / ``attach_exl_layout``
    对 ``.exl`` 与 ``.exlx`` **同一套逻辑**，不写第二套表头启发式。

    差异与边界（如实登记）
    ----------------------
    * ``merges`` 在 OOXML 里是右开区间，本函数转成**闭区间** ``Merge(r1, r2-1, c1, c2-1)``；
    * 只收**文本**单元格（公式与数值不入结构）——表头只需文本，且公式缓存值可能过期；
      被跳过的公式格数与解析出的单元格数登记在 ``unresolved``；
    * ``offset`` 统一为 0（OOXML 无字节偏移语义）；``xf`` 统一为 0。

    :param raw: 工作簿完整字节；:param source: 诊断用来源标识。
    任何损坏输入都返回文档（``unresolved`` 说明原因），**不抛异常**。
    """
    doc = ExlDocument(
        source=source,
        size=len(raw or b""),
        sha256=hashlib.sha256(raw or b"").hexdigest(),
    )
    if not raw:
        doc.unresolved.append({
            "tag": None, "tag_hex": None, "bytes": 0, "records": 0,
            "reason": "空输入：无任何 OOXML 字节",
        })
        return doc
    try:
        from workbench.engine.wp_corpus import read_ooxml_layout  # 惰性：避免模块级环依赖
    except Exception as exc:  # pragma: no cover - 防御：引擎被裁剪时
        doc.unresolved.append({
            "tag": None, "tag_hex": None, "bytes": len(raw), "records": 0,
            "reason": f"OOXML 读取器不可用：{exc}",
        })
        return doc

    layout = read_ooxml_layout(raw, "")
    if not layout:
        doc.unresolved.append({
            "tag": None, "tag_hex": None, "bytes": len(raw), "records": 0,
            "reason": "OOXML 解析失败（非 zip / 缺 workbook / 缺 sheet XML）",
        })
        return doc

    # OOXML 无"帧"概念：容器一旦解析成功即视为**整份已解析**（coverage = 1.0），
    # 与 TLV 的"按帧覆盖"口径区分——数值仍是 `record_count == 0`，调用方可据此判别来源。
    doc.framed_bytes = doc.size
    doc.record_count = 0
    doc.term_clean = True
    doc.sheets = [str(layout.get("sheet") or "")]
    for item in layout.get("cells") or []:
        row = int(item.get("row", -1))
        col = int(item.get("col", -1))
        text = str(item.get("text") or "")
        if not text or not (0 <= row < MAX_ROW and 0 <= col < MAX_COL):
            continue
        doc.cells.append(Cell(row=row, col=col, xf=0, enc=1, text=text, offset=0))
    for r1, r2, c1, c2 in layout.get("merges") or []:
        # 右开 → 闭区间
        if r2 - 1 < r1 or c2 - 1 < c1:
            continue
        doc.merges.append(Merge(r1=int(r1), r2=int(r2) - 1,
                                c1=int(c1), c2=int(c2) - 1, offset=0))
    doc.cells.sort(key=lambda c: (c.row, c.col))
    doc.merges.sort(key=lambda m: (m.r1, m.c1, m.r2, m.c2))
    doc.unresolved.append({
        "tag": None, "tag_hex": None, "bytes": 0,
        "records": len(doc.cells),
        "reason": (
            "OOXML 结构：只收文本单元格（公式=不展示缓存值、数值=不进模板）；"
            f"公式格 {int(layout.get('formula_cells') or 0)} 个已跳过"
        ),
    })
    return doc


def parse_exl_any(path: str | Path) -> ExlDocument:
    """按**文件内容**分派：ZIP 魔数 ``PK\x03\x04`` → OOXML，否则按 ``.exl`` TLV 解析。

    不按扩展名分派（eCPA 会把 OOXML 存成 ``.exlx``，也会把 TLV 存成 ``.exl``，
    且历史样本里出现过扩展名与内容不符的情况）。
    """
    p = Path(path)
    raw = p.read_bytes()
    if raw.startswith(b"PK\x03\x04"):
        return parse_exlx_bytes(raw, source=str(p))
    return parse_exl_bytes(raw, source=str(p))


def parse_exl(path: str | Path) -> ExlDocument:
    """读取 ``.exl`` 文件并返回 :class:`ExlDocument`（只读，不改源文件）。"""
    p = Path(path)
    return parse_exl_bytes(p.read_bytes(), source=str(p))


def header_bands(doc: ExlDocument) -> dict[int, dict[int, "HeaderCell"]]:
    """表头带：``{row: {col: HeaderCell}}``，**保留 colspan**。

    与 :func:`header_matrix` 的差别只有一个但很关键：这里不丢横向合并跨度。
    eCPA 的表头实测是"锚行 + 次级行"两层（36 号批次交叉核对报告 §2）：

    ```
    r7 : 项目名称 | 期末未审数 | 账项调整(E7:F7) | 重分类调整(G7:H7) | 期末审定数
    r8 :            (竖向合并)  | 借方   贷方     | 借方   贷方
    ```

    * 锚行的合并单元（``colspan>1``）与次级行的单列细标签拼成 ``账项调整-借方``；
    * 不标 ``colspan`` 就会把那 2 列当成同一个语义（实测 `.exlx` 侧 1,014/2,733 列头
      来自横向合并区，必须按跨度展开）。
    """
    out: dict[int, dict[int, HeaderCell]] = {}
    for cell in doc.cells:
        text = (cell.text or "").strip()
        if not text:
            continue
        colspan = 1
        for merge in doc.merges:
            if merge.r1 == merge.r2 == cell.row and merge.covers(cell.row, cell.col):
                colspan = merge.span
                break
        bucket = out.setdefault(cell.row, {})
        for col in range(cell.col, min(cell.col + colspan, MAX_COL)):
            if col not in bucket:
                bucket[col] = HeaderCell(row=cell.row, col=cell.col, text=text,
                                         colspan=colspan, offset=cell.offset)
    return dict(sorted((r, dict(sorted(c.items()))) for r, c in out.items()))


def header_matrix(doc: ExlDocument) -> dict[int, dict[int, str]]:
    """表头矩阵：``{row: {col: text}}``（合并区按跨度展开到每一列）。

    与 :func:`header_columns`（每列只留最上方一条）互补：一张底稿常有多段表头
    （如"贷方发生额"块与"借方发生额"块各有一行表头），此函数保留**每个候选行**，
    由调用方按行带选择。
    """
    rows: dict[int, dict[int, str]] = {}
    for cell in doc.cells:
        text = (cell.text or "").strip()
        if not text:
            continue
        cols: Iterable[int] = (cell.col,)
        for merge in doc.merges:
            if merge.r1 == merge.r2 == cell.row and merge.covers(cell.row, cell.col):
                cols = range(merge.c1, merge.c2 + 1)
                break
        bucket = rows.setdefault(cell.row, {})
        for col in cols:
            if col < MAX_COL and col not in bucket:
                bucket[col] = text
    return dict(sorted((r, dict(sorted(c.items()))) for r, c in rows.items()))


def _sweep_named_entries(
    data: bytes,
    doc: ExlDocument,
    seen: set[tuple[int, str]],
) -> None:
    """全文件强校验扫描 ``0x23`` 表项，补齐被记录边界切断的项。

    只在**结构自校验全部通过**时接受（宁可漏、不可错）：

    * ``flags`` 必须为 ``0``；
    * ``enc`` ∈ {0, 1}；
    * ``charlen`` ∈ 1..64；
    * ``name`` 全为可打印 ASCII（``0x20..0x7e``）；
    * 名字后紧跟 ``00 00`` 结束标记。

    接受数/拒绝数记入 ``doc.unresolved``，不静默。
    """
    accepted = 0
    rejected = 0
    start = 0
    n = len(data)
    while True:
        idx = data.find(bytes([_MARK_NAMED]), start)
        if idx < 0 or idx + 10 > n:
            break
        start = idx + 1
        index = _u32(data, idx + 1)
        flags = _u16(data, idx + 5)
        enc = data[idx + 7]
        charlen = _u16(data, idx + 8)
        if index is None or flags != 0 or enc not in (0, 1) or not charlen:
            rejected += 1
            continue
        if not (1 <= charlen <= 64):
            rejected += 1
            continue
        body, tail_at = idx + 10, idx + 10 + charlen * (1 if enc == 0 else 2)
        if tail_at + 2 > n:
            rejected += 1
            continue
        chunk = data[body:tail_at]
        if enc:
            try:
                name = chunk.decode("utf-16-le")
            except UnicodeDecodeError:
                rejected += 1
                continue
        else:
            if not all(0x20 <= b <= 0x7E for b in chunk):
                rejected += 1
                continue
            name = chunk.decode("ascii")
        if data[tail_at:tail_at + 2] != b"\x00\x00":
            rejected += 1
            continue
        key = (index, name)
        if key in seen:
            continue
        seen.add(key)
        doc.named.append(NamedEntry(index=index, name=name, offset=body))
        accepted += 1

    if accepted or rejected:
        doc.unresolved.append({
            "tag": _MARK_NAMED,
            "tag_hex": "0x23",
            "bytes": 0,
            "records": accepted,
            "reason": (
                f"区域名表跨记录扫描：新增 {accepted} 项，拒绝 {rejected} 个候选标记"
                "（拒绝=自校验不通过，不做猜测）"
            ),
        })


# ---------------------------------------------------------------------------
# 结构衍生：表头列映射
# ---------------------------------------------------------------------------
def header_columns(
    doc: ExlDocument,
    *,
    max_row: Optional[int] = None,
) -> dict[int, dict[str, Any]]:
    """取**每列最上方的非空文本**作为表头，返回 ``{col: {"text", "row", "span"}}``。

    合并区处理：若某文本单元格落在**单行合并区** ``(r,r,c1,c2)`` 内，则该文本覆盖
    ``c1..c2`` 全部列（``span`` 记跨度）。这是 eCPA 表头的常见形态
    （如 ``(9,9,0,3)`` + ``(9,9,4,7)`` 把一行拆成两段表头）。

    :param max_row: 只考虑 ``row <= max_row`` 的单元格（**限定表头行带**）。
        缺省 ``None`` 表示全表取最上方；调用方通常传 ``head_row`` 或一个小的行号带。
    """
    if not doc.cells:
        return {}

    best: dict[int, tuple[int, int, str]] = {}
    for cell in doc.cells:
        if max_row is not None and cell.row > max_row:
            continue
        text = (cell.text or "").strip()
        if not text:
            continue
        span_cols: Iterable[int] = (cell.col,)
        for merge in doc.merges:
            if merge.r1 == merge.r2 == cell.row and merge.covers(cell.row, cell.col):
                span_cols = range(merge.c1, merge.c2 + 1)
                break
        for col in span_cols:
            if col >= MAX_COL:
                continue
            prev = best.get(col)
            if prev is None or (cell.row, cell.offset) < (prev[0], prev[1]):
                best[col] = (cell.row, cell.offset, text)

    out: dict[int, dict[str, Any]] = {}
    for col, (row, offset, text) in best.items():
        span = 1
        for merge in doc.merges:
            if merge.r1 == merge.r2 == row and merge.c1 <= col <= merge.c2:
                span = merge.span
                break
        out[col] = {"text": text, "row": row, "offset": offset, "span": span}
    return dict(sorted(out.items()))