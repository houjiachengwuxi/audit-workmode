# -*- coding: utf-8 -*-
"""eCPA 底稿母版（``.exl`` / ``.ss6``）的结构化解析与规范化渲染。

背景与边界（**必须如实理解**）
------------------------------
eCPA 的母版不是 Excel/OLE/ZIP，而是私有二进制格式：

* ``.exl`` 头部形如 ``09 00 06 05 00 06 00 00 00 …``，内部含
  **命名区域表**（``SYH:`` ``DWMC:`` ``FHR:`` …，每条后跟 ``row/col`` 两个 16 位整数）、
  **列绑定表**（``SYH`` ``CombineSTR`` ``DWMC`` ``DQKM`` ``BBRQ`` ``QCYE`` ``JFFS`` …）、
  以及 UTF-16 文本片段（表头/标题/格式串）。
* ``.ss6`` 头部形如 ``01 04 …``，是 **VB 脚本容器**（可见 ``System``/``GrassServer``/``Script``
  等 ASCII 标识符），**不含表格网格**；程序表的内容实际在 ``.eadt`` 的
  ``CheckListItem``(607 条程序) / ``CheckListAudit``(42 个清单) / ``CheckListTagData``(144)。

因此本模块把"解析"分成三级，并在产物里**逐模板声明**（见 ``parse_status``）：

========  ==========================================================  ==========================
级别      可解析内容                                                  不可解析内容（逐条登记）
========  ==========================================================  ==========================
full      命名区域+坐标、列绑定、必填项、签核位、公式族、模板身份       合并单元格、列宽、字体/边框等版式细节
content   程序项内容（来自 `.eadt`，非 `.ss6`）                          `.ss6` 的表格版式（本就不存在）
none      —                                                             —
========  ==========================================================  ==========================

**不静默丢弃**：凡未解码的字节区段都写入 ``unparsed``（含 ``byte_range`` 与 ``reason``）。
**不编造**：解不出的表头文字不猜；能解出的按 UTF-16 扫描结果原样保留并标注
``header_texts_source="utf16-scan(heuristic)"``。

公开接口
--------
* :func:`parse_exl`            解析单个 ``.exl`` 文件 → :class:`ExlScan`
* :func:`parse_exl_bytes`      解析 ``.exl`` 字节流（内存/ZIP 成员）→ :class:`ExlScan`
* :func:`parse_ss6`            解析单个 ``.ss6`` → :class:`Ss6Scan`
* :func:`build_template_model` 合成规范化母版模型（供 ``rules/wp_templates/*.json``）
* :func:`render_template_xlsx` 把模型渲染成结构等价的 ``.xlsx``
* :func:`read_back_xlsx`       从渲染产物回读模型（用于往返一致性校验）
"""

from __future__ import annotations

import hashlib
import json
import re
import struct
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Optional

__all__ = [
    "SCHEMA",
    "ExlScan",
    "Ss6Scan",
    "parse_exl",
    "parse_exl_bytes",
    "parse_ss6",
    "build_template_model",
    "render_template_xlsx",
    "read_back_xlsx",
    "ROUNDTRIP_KEYS",
    "KNOWN_COLUMNS",
    "SIGNATURE_SLOTS",
]

#: 母版模型 schema 版本（结构变更时递增，读取方据此判断兼容性）
SCHEMA = "wp-template/1"

#: ``.exl`` 命名区域记录：``NAME:`` + 0x00 0x00 + row(u16) + col(u16)
_REGION_RE = re.compile(rb"([A-Za-z_][A-Za-z0-9_]{1,24}):\x00\x00")

#: ``.exl`` 列绑定记录：``<ascii name>`` + 0x00 0x00 + 0x23
_BINDING_RE = re.compile(rb"([A-Za-z_][A-Za-z0-9_]{1,24})\x00\x00\x23")

#: ``.exl`` 中可见的 UTF-16 中文片段（用于表头文字，启发式）
_CJK_RUN_RE = re.compile(r"[\u4e00-\u9fff][\u4e00-\u9fff\u3000-\u303f（）()、，。：:；;\-—…0-9A-Za-z_]{1,40}")

#: ``.ss6`` 单元格记录签名；``0x38``=文本标签、``0x60``=下拉/控件（均含 GBK 文本）
_SS6_CELL_SIG = b"\x2a\x00\x1a\x00\x00\x00"
_SS6_TEXT_FLAGS = {0x38: "label", 0x60: "control"}
_SS6_ANCHOR_RE = re.compile(rb"pos_[a-z_]{2,20}")
_SS6_PLACEHOLDER_RE = re.compile(r"\{([A-Za-z_][A-Za-z0-9_.]*)\}")
_SS6_POPUP_RE = re.compile(r"popup_[^\s{}]+")

#: 已知列名 → 语义角色（来自 344 张 ``.exl`` 的实测列频，见 blueprint §5）
KNOWN_COLUMNS: dict[str, str] = {
    "SYH": "index_no",          # 索引号
    "DWMC": "entity_name",      # 被审计单位名称
    "BBRQ": "report_date",      # 报表截止日
    "BBQJ": "report_period",    # 报表期间（损益类）
    "DQKM": "account_code",     # 当前科目
    "CombineSTR": "combined_label",
    "QCYE": "opening_balance",
    "JFFS": "debit_movement",
    "DFFS": "credit_movement",
    "QMYE": "closing_balance",
    "BBQM": "unaudited_amount",
    "BBQMA": "audited_amount",
    "BBTZJF": "adjust_debit",
    "BBTZDF": "adjust_credit",
    "BBCFLTZJF": "reclass_debit",
    "BBCFLTZDF": "reclass_credit",
    "MXBData": "detail_rows",
    "C": "remark_flag",
    "YE": "balance_flag",
    "LRJZFS": "profit_transfer",
    "SJSM": "audit_note",
    "SJTZ": "audit_adjustment_note",
}

#: 签核位（所有母版共用；各模板实际含哪些见 ``signature_slots``）
SIGNATURE_SLOTS: tuple[str, ...] = (
    "SYH", "ZXR", "ZXRQ", "FHR", "FHRQ", "SJJL", "SJSM", "SJTZ",
)

#: 程序表 ``pos_*`` 锚点 → 统一签核槽位
_ANCHOR_TO_SLOT: dict[str, str] = {
    "pos_indexno": "SYH",
    "pos_zxr": "ZXR",
    "pos_zxrq": "ZXRQ",
    "pos_fhr": "FHR",
    "pos_fhrq": "FHRQ",
    "pos_unitname": "DWMC",
    "pos_kjqj": "BBQJ",
}

#: 必填项（缺一则底稿不可用）
REQUIRED_FIELDS: tuple[str, ...] = ("SYH", "DWMC", "BBRQ")

#: 往返一致性校验的字段（渲染器保证可逆的字段集合）
ROUNDTRIP_KEYS: tuple[str, ...] = (
    "id", "name", "kind", "direction", "pl", "period_field",
    "columns", "regions", "formulas", "required_fields", "signature_slots",
)

#: 表头文字的自然收尾字（用于去除字节错位拼在词尾的残字）
_HEADER_TAIL_CHARS = frozenset(
    "表数名称号期日注录计说明指标额项位率值账证工作间容法章度金额"
    "初末本期上年余额合计备注"
)

#: 表头文字里允许出现的"模板常用词"，用于过滤字节错位产生的伪中文
_HEADER_HINTS = (
    "表", "数", "余额", "审计", "编制", "复核", "日期", "单位", "索引",
    "科目", "合计", "页", "项目", "调整", "重分类", "未审", "审定", "期末",
    "期初", "发生", "说明", "结论", "函证", "替代", "测试", "凭证", "抽查",
    "程序", "执行", "工作", "底稿", "被审计", "报表", "账户", "金额", "备注",
)


# ---------------------------------------------------------------------------
# 扫描结果
# ---------------------------------------------------------------------------
@dataclass
class ExlScan:
    """单个 ``.exl`` 的扫描结果（只做**确定可解析**的部分）。"""

    path: str
    size: int
    sha256: str
    regions: list[dict[str, Any]] = field(default_factory=list)
    columns: list[dict[str, Any]] = field(default_factory=list)
    header_texts: list[str] = field(default_factory=list)
    unparsed: list[dict[str, Any]] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {
            "path": self.path,
            "size": self.size,
            "sha256": self.sha256,
            "regions": self.regions,
            "columns": self.columns,
            "header_texts": self.header_texts,
            "unparsed": self.unparsed,
        }


@dataclass
class Ss6Scan:
    """单个 ``.ss6`` 的扫描结果。

    ``.ss6`` 实测格式（逆向确认）::

        01 04 <file_size:u32>
        …
        2A 00 1A 00 00 00 | row:u32 | col:u32 | width:u16 | height:u16
                          | 3C 00 00 00 | 00 00 | 01 00 | 38 00
                          | (text_len+15):u32 | row:u32 | col:u32
                          | text(GBK) | 00
        …
        04 00 | row:u32 | col:u32 | (name_len+1):u32 | 0A 00 00 00 | pos_xxx | 00

    * ``2A 00 1A 00 00 00`` 是单元格记录签名；``38 00`` 表示"含文本"。
    * 其余（``44/45/46/47/4C/22``）为边框/列宽/行高等格式记录——**未解码**，逐类登记。
    * ``pos_*`` 是命名锚点（被审计单位/索引号/执行人/复核人及其日期等）。
    """

    path: str
    size: int
    sha256: str
    cells: list[dict[str, Any]] = field(default_factory=list)
    anchors: list[dict[str, Any]] = field(default_factory=list)
    placeholders: list[dict[str, Any]] = field(default_factory=list)
    identifiers: list[str] = field(default_factory=list)
    format_records: dict[str, int] = field(default_factory=dict)
    unparsed: list[dict[str, Any]] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {
            "path": self.path,
            "size": self.size,
            "sha256": self.sha256,
            "cells": self.cells,
            "anchors": self.anchors,
            "placeholders": self.placeholders,
            "identifiers": self.identifiers,
            "format_records": self.format_records,
            "unparsed": self.unparsed,
        }


def _sha256(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def _u16(raw: bytes, offset: int) -> Optional[int]:
    if offset + 2 > len(raw):
        return None
    return int.from_bytes(raw[offset:offset + 2], "little")


def _clean_region_name(name: str) -> str:
    return name.strip().rstrip(":")


def _clean_header_text(text: str) -> Optional[str]:
    """清理 UTF-16 扫描出的表头文字（去掉字节错位造成的尾部残字）。

    例：``页次:唆`` → ``页次:``、``日期:嬆`` → ``日期:``；
    ``审定表嚌嘀`` → ``审定表``（尾部 1~2 个不在自然收尾字表里的残字剥掉）。
    只做**去残字**，不补词、不改写——解不出的内容宁可丢弃也不猜。
    """
    value = (text or "").strip()
    if len(value) < 2:
        return None
    for sep in (":", "："):
        if sep in value:
            head, _, tail = value.partition(sep)
            if len(tail.strip()) <= 1:
                value = head + sep
            break
    # 表头标签的自然收尾字（数字/名称/期间/说明/结论等）；不在表里就当字节错位残字剥掉，
    # 最多剥 2 个字，避免把正常长标签削短。
    for _ in range(2):
        if len(value) <= 2:
            break
        if value[-1] in _HEADER_TAIL_CHARS or value[-1] in "：:":
            break
        value = value[:-1]
    if len(value) < 2:
        return None
    return value


def parse_exl_bytes(raw: bytes, source: str = "<memory>") -> ExlScan:
    """解析 ``.exl`` 字节流：命名区域（含 row/col）、列绑定、可读表头文字。

    ``ExlScan.path`` 记录 ``source``（文件路径或调用方给定的内存来源标识）。
    **不解析**：单元格数值网格（见 :mod:`workbench.engine.exl_cells`）、合并单元格、
    列宽、字体/边框——这些在私有格式中需要专用解码器；本次逐段登记到 ``unparsed``，
    不静默丢弃。
    """
    scan = ExlScan(path=source, size=len(raw), sha256=_sha256(raw))

    # ---- 命名区域（NAME: + row + col）----
    seen_regions: set[str] = set()
    for match in _REGION_RE.finditer(raw):
        name = _clean_region_name(match.group(1).decode("ascii", "ignore"))
        if not name or name in seen_regions:
            continue
        row = _u16(raw, match.end())
        col = _u16(raw, match.end() + 2)
        if row is None or col is None or row > 4096 or col > 256:
            continue
        seen_regions.add(name)
        scan.regions.append({
            "name": name,
            "row": row,
            "col": col,
            "byte_offset": match.start(),
        })

    # ---- 列绑定（ASCII 名 + 0x23）----
    # ``SYH`` 既是被绑定的列、又是命名的签核区域——两者都成立，不能因为同名就丢掉列。
    # 仅剔除"不是已知列"的区域名（例如误命中的 ``SJSM``）。
    region_names = {item["name"] for item in scan.regions}
    seen_cols: set[str] = set()
    for match in _BINDING_RE.finditer(raw):
        name = match.group(1).decode("ascii", "ignore").strip()
        if not name or name in seen_cols:
            continue
        if name in region_names and name not in KNOWN_COLUMNS:
            continue
        seen_cols.add(name)
        scan.columns.append({
            "seq": len(scan.columns) + 1,
            "name": name,
            "role": KNOWN_COLUMNS.get(name, "unknown"),
            "byte_offset": match.start(),
        })

    # ---- 表头文字（UTF-16 扫描，启发式）----
    text = raw.decode("utf-16-le", errors="ignore")
    for candidate in _CJK_RUN_RE.findall(text):
        cleaned = _clean_header_text(candidate)
        if not cleaned or cleaned in scan.header_texts:
            continue
        if any(hint in cleaned for hint in _HEADER_HINTS):
            scan.header_texts.append(cleaned)
        if len(scan.header_texts) >= 40:
            break

    # ---- 未解析登记：没有命名区域/列绑定的字节段视为样式/格式区 ----
    known_spans: list[tuple[int, int]] = [
        (item["byte_offset"], item["byte_offset"] + 64) for item in scan.regions
    ] + [
        (item["byte_offset"], item["byte_offset"] + 32) for item in scan.columns
    ]
    if not known_spans:
        scan.unparsed.append({
            "byte_range": [0, len(raw)],
            "reason": "未识别到命名区域/列绑定记录（可能为非模板类 .exl）",
        })
    else:
        first = min(start for start, _ in known_spans)
        last = max(end for _, end in known_spans)
        if first > 0:
            scan.unparsed.append({
                "byte_range": [0, first],
                "reason": "样式/字体/数字格式串区（非结构信息，不影响列与区域）",
            })
        if last < len(raw):
            scan.unparsed.append({
                "byte_range": [last, len(raw)],
                "reason": "单元格网格/列宽/打印设置等私有记录（P1 未解码）",
            })
    scan.unparsed.append({
        "byte_range": None,
        "scope": "whole_file",
        "reason": "合并单元格（merge）记录未定位——私有格式，P1 未解码；不影响列/区域/公式",
    })
    return scan


def parse_exl(path: str | Path) -> ExlScan:
    """解析 ``.exl`` 文件（只读）；实现主体见 :func:`parse_exl_bytes`。"""
    p = Path(path)
    return parse_exl_bytes(p.read_bytes(), source=str(p))


def parse_ss6(path: str | Path) -> Ss6Scan:
    """解析 ``.ss6``：**单元格网格 + 命名锚点 + 取数占位符**（格式已逆向）。

    可解析：单元格文本（GBK）、row/col/宽/高、``pos_*`` 锚点、``{b.*}`` 占位符。
    **未解析**：边框/列宽/行高等格式记录（0x44/45/46/47/4C/22）、合并单元格——
    逐类登记到 ``unparsed``，不静默丢弃。
    """
    p = Path(path)
    raw = p.read_bytes()
    scan = Ss6Scan(path=str(p), size=len(raw), sha256=_sha256(raw))

    # ---- 单元格（签名 + 0x38 文本标志）----
    pos = 0
    while True:
        idx = raw.find(_SS6_CELL_SIG, pos)
        if idx < 0 or idx + 41 > len(raw):
            break
        flag = struct.unpack("<H", raw[idx + 26:idx + 28])[0]
        if flag not in _SS6_TEXT_FLAGS:
            key = "empty_cell" if flag == 0x2A else f"0x{flag:02X}"
            scan.format_records[key] = scan.format_records.get(key, 0) + 1
            pos = idx + 2
            continue
        try:
            row = struct.unpack("<I", raw[idx + 6:idx + 10])[0]
            col = struct.unpack("<I", raw[idx + 10:idx + 14])[0]
            width = struct.unpack("<H", raw[idx + 14:idx + 16])[0]
            height = struct.unpack("<H", raw[idx + 16:idx + 18])[0]
            length_field = struct.unpack("<I", raw[idx + 28:idx + 32])[0]
            row2 = struct.unpack("<I", raw[idx + 32:idx + 36])[0]
            col2 = struct.unpack("<I", raw[idx + 36:idx + 40])[0]
        except struct.error:  # pragma: no cover - 截断文件兜底
            break
        text_len = length_field - 15
        if not (0 <= text_len <= 4096) or row2 != row or col2 != col:
            pos = idx + 2
            continue
        blob = raw[idx + 40:idx + 40 + text_len]
        if text_len <= 0 or raw[idx + 40 + text_len:idx + 41 + text_len] != b"\x00":
            pos = idx + 2
            continue
        try:
            text = blob.decode("gb18030")
        except UnicodeDecodeError:
            pos = idx + 2
            continue
        if "\x00" in text:
            pos = idx + 2
            continue
        scan.cells.append({
            "row": row, "col": col, "width": width, "height": height,
            "text": text, "control": _SS6_TEXT_FLAGS[flag], "byte_offset": idx,
        })
        pos = idx + 40 + text_len

    # ---- 命名锚点（pos_*）----
    for match in _SS6_ANCHOR_RE.finditer(raw):
        start = match.start()
        name = match.group().decode("ascii", "ignore")
        row: Optional[int] = None
        col: Optional[int] = None
        # 主形态：04 00 | row | col | (name_len+1) | 0A 00 00 00 | name
        rec = start - 18
        if (rec >= 0 and raw[rec:rec + 2] == b"\x04\x00"
                and struct.unpack("<I", raw[rec + 10:rec + 14])[0] == len(name) + 1
                and raw[rec + 14:rec + 18] == b"\x0a\x00\x00\x00"):
            row = struct.unpack("<I", raw[rec + 2:rec + 6])[0]
            col = struct.unpack("<I", raw[rec + 6:rec + 10])[0]
        else:
            # 变体：01 00 | row | (name_len+1) | 0A 00 00 00 | name（无 col）
            rec2 = start - 14
            if (rec2 >= 0 and raw[rec2:rec2 + 2] == b"\x01\x00"
                    and struct.unpack("<I", raw[rec2 + 6:rec2 + 10])[0] == len(name) + 1
                    and raw[rec2 + 10:rec2 + 14] == b"\x0a\x00\x00\x00"):
                row = struct.unpack("<I", raw[rec2 + 2:rec2 + 6])[0]
        scan.anchors.append({"name": name, "row": row, "col": col, "byte_offset": start})

    # ---- 取数占位符（{b.*} / {Name} / popup_*）----
    for cell in scan.cells:
        for token in _SS6_PLACEHOLDER_RE.findall(cell["text"]):
            scan.placeholders.append({"token": token, "row": cell["row"], "col": cell["col"]})
        for token in _SS6_POPUP_RE.findall(cell["text"]):
            scan.placeholders.append({"token": token, "row": cell["row"], "col": cell["col"]})

    # ---- 可见 ASCII 标识符（脚本内建名）----
    for match in re.finditer(rb"[A-Za-z_][A-Za-z0-9_]{4,40}", raw):
        token = match.group().decode("ascii", "ignore")
        if token not in scan.identifiers:
            scan.identifiers.append(token)
        if len(scan.identifiers) >= 80:
            break

    # ---- 未解析登记 ----
    if scan.format_records:
        detail = "、".join(f"{flag}×{count}" for flag, count in sorted(scan.format_records.items()))
        scan.unparsed.append({
            "byte_range": None,
            "scope": "whole_file",
            "reason": f"格式记录/空单元格未解码（边框、列宽、行高）：{detail}",
        })
    unresolved = [a["name"] for a in scan.anchors if a["row"] is None or a["col"] is None]
    if unresolved:
        scan.unparsed.append({
            "byte_range": None,
            "scope": "anchor_table",
            "reason": f"以下锚点未能确定 row/col：{'、'.join(unresolved)}",
        })
    scan.unparsed.append({
        "byte_range": None,
        "scope": "whole_file",
        "reason": "合并单元格（merge）记录未定位——P1 未解码；不影响单元格文本/锚点/占位符",
    })
    return scan


# ---------------------------------------------------------------------------
# 规范化母版模型
# ---------------------------------------------------------------------------
#: 母版规格：id → (中文名, kind, 方向, 是否损益, .exl 文件名, eCPA 模板 WPID)
MASTER_SPECS: dict[str, dict[str, Any]] = {
    "audit_debit": {
        "formula_name": "audited_balance",
        "name": "通用审定表-借方", "kind": "audit", "direction": "借", "pl": False,
        "file": "通用审定表-借方.exl", "wp_id": 500, "period_field": "BBRQ",
        "formula": "D#+F#-G#+H#-I#",
        "formula_evidence": "FormatType=8 / WPID=527 货币资金审定表",
        "selection_rule": "科目方向=借 且 非损益",
    },
    "audit_credit": {
        "formula_name": "audited_balance",
        "name": "通用审定表-贷方", "kind": "audit", "direction": "贷", "pl": False,
        "file": "通用审定表-贷方.exl", "wp_id": 501, "period_field": "BBRQ",
        "formula": "D#-F#+G#-H#+I#",
        "formula_evidence": "FormatType=8 / WPID=528 坏账准备审定表",
        "selection_rule": "科目方向=贷 且 非损益",
    },
    "audit_pl_debit": {
        "formula_name": "audited_balance",
        "name": "通用审定表-损益借方", "kind": "audit", "direction": "借", "pl": True,
        "file": "通用审定表-损益借方.exl", "wp_id": 502, "period_field": "BBQJ",
        "formula": "D#+F#-G#+H#-I#",
        "formula_evidence": "FormatType=8 / WPID=529 主营业务成本审定表",
        "selection_rule": "科目方向=借 且 损益",
    },
    "audit_pl_credit": {
        "formula_name": "audited_balance",
        "name": "通用审定表-损益贷方", "kind": "audit", "direction": "贷", "pl": True,
        "file": "通用审定表-损益贷方.exl", "wp_id": 503, "period_field": "BBQJ",
        "formula": "D#-F#+G#-H#+I#",
        "formula_evidence": "FormatType=8 / WPID=530 主营业务收入审定表",
        "selection_rule": "科目方向=贷 且 损益",
    },
    "detail_debit": {
        "formula_name": "closing_balance",
        "name": "通用明细表", "kind": "detail", "direction": "借", "pl": False,
        "file": "通用明细表.exl", "wp_id": 506, "period_field": "BBRQ",
        "formula": "C#+E#-F#+G#-H#",
        "formula_evidence": "FormatType=8 / WPID=514 调整与重分类(借方)",
        "selection_rule": "科目方向=借 且 非损益",
    },
    "detail_credit": {
        "formula_name": "closing_balance",
        "name": "通用明细表-损益", "kind": "detail", "direction": "贷", "pl": True,
        "file": "通用明细表-损益.exl", "wp_id": 507, "period_field": "BBQJ",
        "formula": "C#-E#+F#-G#+H#",
        "formula_evidence": "FormatType=8 / WPID=519 损益类明细表模版（贷方）",
        "selection_rule": "科目方向=贷 且 损益",
    },
    # 以下为往来/凭证类母版（P2 生成时按科目性质追加）
    "confirmation_summary": {
        "name": "往来函证及结果汇总表", "kind": "confirmation_summary",
        "direction": "借", "pl": False, "file": "往来函证及结果汇总表.exl",
        "wp_id": 537, "period_field": "BBRQ", "formula": None,
        "formula_evidence": None, "selection_rule": "往来类科目（应收/应付/预付/预收）",
    },
    "confirmation_reconcile": {
        "name": "函证结果调节表", "kind": "confirmation_reconcile",
        "direction": "借", "pl": False, "file": "函证结果调节表.exl",
        "wp_id": 545, "period_field": "BBRQ", "formula": None,
        "formula_evidence": None, "selection_rule": "往来类科目（有回函差异时）",
    },
    "alternative_receivable": {
        "name": "应收款替代测试表", "kind": "alternative_test",
        "direction": "借", "pl": False, "file": "应收款替代测试表.exl",
        "wp_id": 649, "period_field": "BBRQ", "formula": None,
        "formula_evidence": None, "selection_rule": "应收类科目（未回函/回函不符）",
    },
    "alternative_payable": {
        "name": "应付款替代测试表", "kind": "alternative_test",
        "direction": "贷", "pl": False, "file": "应付款替代测试表.exl",
        "wp_id": 650, "period_field": "BBRQ", "formula": None,
        "formula_evidence": None, "selection_rule": "应付类科目（未回函/回函不符）",
    },
    "voucher_single": {
        "name": "通用凭证检查情况表(单列金额)", "kind": "voucher_test",
        "direction": "借", "pl": False, "file": "通用凭证检查情况表(单列金额).exl",
        "wp_id": 504, "period_field": "BBRQ", "formula": None,
        "formula_evidence": None, "selection_rule": "所有科目（单列金额版）",
    },
    "voucher_split": {
        "name": "通用凭证检查情况表(分借贷方)", "kind": "voucher_test",
        "direction": "贷", "pl": False, "file": "通用凭证检查情况表(分借贷方).exl",
        "wp_id": 505, "period_field": "BBRQ", "formula": None,
        "formula_evidence": None, "selection_rule": "所有科目（分借贷方版）",
    },
    "voucher_counterparty": {
        "name": "带往来户或项目的凭证抽查表", "kind": "voucher_test",
        "direction": "借", "pl": False, "file": "带往来户或项目的凭证抽查表.exl",
        "wp_id": 1286, "period_field": "BBRQ", "formula": None,
        "formula_evidence": None, "selection_rule": "往来/项目类科目",
    },
    "program_general": {
        "name": "程序表", "kind": "program", "direction": None, "pl": False,
        "file": "程序表.ss6", "wp_id": None, "period_field": "BBRQ", "formula": None,
        "formula_evidence": None, "selection_rule": "非损益科目",
    },
    "program_pl": {
        "name": "程序表-损益", "kind": "program", "direction": None, "pl": True,
        "file": "程序表-损益.ss6", "wp_id": None, "period_field": "BBQJ", "formula": None,
        "formula_evidence": None, "selection_rule": "损益科目",
    },
}


def build_template_model(template_id: str, template_dir: str | Path) -> dict[str, Any]:
    """合成一个规范化母版模型（``.exl``/``.ss6`` 扫描 + 规格 + 证据）。"""
    if template_id not in MASTER_SPECS:
        raise KeyError(f"未登记的母版：{template_id}")
    spec = MASTER_SPECS[template_id]
    path = Path(template_dir) / spec["file"]
    if not path.is_file():
        raise FileNotFoundError(f"母版文件不存在：{path}")

    if path.suffix.lower() == ".ss6":
        scan = parse_ss6(path)
        scan_kind = "ss6"
        # 程序表的列由单元格文本确定（不是猜）：审计目标 / 可供选择的审计程序 /
        # 是否选择 / 索引号 / 风险水平。取其**最右**出现位置，避免与表头字段同名冲突。
        column_specs = [
            ("审计目标", "audit_objective"),
            ("可供选择的审计程序", "program_item"),
            ("是否选择", "selected"),
            ("索引号", "index_no"),
            ("popup_风险水平", "risk_level"),
        ]
        # 程序表有两块：左侧"认定/风险评估"与右侧"审计程序清单"。同名标签（审计目标/索引号）
        # 在两块都出现，故取**最右**位置 = 程序块表头；row/col 是标签位，值在 value_col。
        found: list[dict[str, Any]] = []
        for keyword, role in column_specs:
            candidates = [c for c in scan.cells if keyword in c["text"]]
            if not candidates:
                continue
            best = max(candidates, key=lambda c: (c["col"], c["row"]))
            found.append({"role": role, "label": keyword,
                          "row": best["row"], "col": best["col"]})
        found.sort(key=lambda item: (item["row"], item["col"]))
        value_col = max((p["col"] for p in scan.placeholders), default=0)
        columns = [
            {"seq": index, "name": item["role"], "role": item["role"],
             "label": item["label"], "row": item["row"], "col": item["col"],
             "value_col": value_col}
            for index, item in enumerate(found, start=1)
        ]
        regions = [
            {"name": a["name"], "row": a["row"], "col": a["col"],
             "byte_offset": a["byte_offset"]}
            for a in scan.anchors if a.get("row") is not None and a.get("col") is not None
        ]
        header_texts = [cell["text"] for cell in scan.cells if cell["text"]]
        unparsed = scan.unparsed
        parse_status = {
            "columns": "ok" if columns else "unparsed",
            "regions": "ok" if regions else "unparsed",
            "header_texts": "ok" if header_texts else "unparsed",
            "formulas": "not_applicable",
            "merges": "unparsed",
            "content": "ok",   # 程序项内容来自 .eadt，见 content_model
        }
        identifiers = scan.identifiers
        layout = {
            "cells": scan.cells,
            "placeholders": scan.placeholders,
            "anchors": scan.anchors,
            "grid_rows": max((c["row"] for c in scan.cells), default=0),
            "grid_cols": max((c["col"] for c in scan.cells), default=0),
            "format_records": scan.format_records,
        }
    else:
        scan = parse_exl(path)
        scan_kind = "exl"
        columns = scan.columns
        regions = scan.regions
        header_texts = scan.header_texts
        unparsed = scan.unparsed
        parse_status = {
            "columns": "ok" if columns else "unparsed",
            "regions": "ok" if regions else "unparsed",
            "header_texts": "heuristic" if header_texts else "unparsed",
            "formulas": "ok" if spec.get("formula") else "not_applicable",
            "merges": "unparsed",
        }
        identifiers = []
        layout = None

    present_regions = {item["name"] for item in regions}
    present_columns = {item["name"] for item in columns}
    # 程序表用 ``pos_*`` 锚点表示签核位，映射到统一槽位名后再判定。
    canonical_regions = present_regions | {
        _ANCHOR_TO_SLOT[name] for name in present_regions if name in _ANCHOR_TO_SLOT
    }
    signature_slots = [slot for slot in SIGNATURE_SLOTS if slot in canonical_regions]
    # 必填项：始终列出全部 3 项（下游据此强制填列）；模板里确实没有的单独登记。
    required_fields = list(REQUIRED_FIELDS)
    missing_required = [f for f in REQUIRED_FIELDS
                        if f not in canonical_regions and f not in present_columns]

    model: dict[str, Any] = {
        "schema": SCHEMA,
        "id": template_id,
        "name": spec["name"],
        "kind": spec["kind"],
        "direction": spec["direction"],
        "pl": spec["pl"],
        "period_field": spec["period_field"],
        "selection_rule": spec["selection_rule"],
        "source": {
            "file": spec["file"],
            "kind": scan_kind,
            "bytes": scan.size,
            "sha256": scan.sha256,
            "ecpa_wp_id": spec.get("wp_id"),
        },
        "columns": columns,
        "regions": regions,
        "layout": layout,
        "coordinate_note": "row/col 为 .exl 原样存储值（以 0 基为主，个别区域可能 1 基）；"
                           "P2 渲染时统一按 +1 偏移落格，不做语义归一（避免掩盖源差异）",
        "header_texts": header_texts,
        "header_texts_source": "utf16-scan(heuristic)" if header_texts else None,
        "formulas": (
            {spec.get("formula_name", "audited_balance"): spec["formula"],
             "evidence": spec["formula_evidence"]}
            if spec.get("formula") else {}
        ),
        "required_fields": required_fields,
        "missing_required_in_template": missing_required,
        "signature_slots": signature_slots,
        "merges": [],           # P1 未解码；登记于 unparsed
        "parse_status": parse_status,
        "unparsed": unparsed,
        "program_identifiers": identifiers,
        # 程序表的"内容模型"指向 .eadt 数据结构（不依赖 .ss6 版式）
        "content_model": (
            {"table": "edt::CheckListItem", "list_table": "edt::CheckListAudit",
             "tag_table": "edt::CheckListTagData"}
            if spec["kind"] == "program" else None
        ),
    }
    return model


# ---------------------------------------------------------------------------
# 渲染（模型 → xlsx）与回读
# ---------------------------------------------------------------------------
def render_template_xlsx(model: dict[str, Any], out_path: str | Path) -> Path:
    """把母版模型渲染成**结构等价**的 ``.xlsx``。

    "结构等价"的明确定义（即 :data:`ROUNDTRIP_KEYS`）：
    模板身份、列（名称/顺序/角色）、命名区域（名称/行/列）、公式、必填项、签核位、期间字段。
    **版式（字体/边框/列宽/合并）不在等价范围内**——模型本身也未解码这些。
    """
    from openpyxl import Workbook
    from openpyxl.workbook.defined_name import DefinedName
    from openpyxl.styles import Font

    path = Path(out_path)
    wb = Workbook()
    ws = wb.active
    ws.title = model["name"][:31] or "template"

    bold = Font(bold=True)
    ws["A1"] = model["name"]
    ws["A1"].font = Font(bold=True, size=14)
    ws["A2"] = f"schema={model['schema']}  id={model['id']}  kind={model['kind']}"
    ws["A3"] = f"方向={model['direction']}  损益={model['pl']}  期间字段={model['period_field']}"
    if model.get("formulas", {}).get("audited_balance"):
        ws["A4"] = f"审计数公式={model['formulas']['audited_balance']}"
    ws["A5"] = f"选型规则={model['selection_rule']}"

    # 程序表：把已解析的单元格按原坐标落格（真正重建版式骨架，而非只写列名）
    layout = model.get("layout") or {}
    for cell in layout.get("cells") or []:
        ws.cell(row=max(1, int(cell["row"]) + 1),
                column=max(1, int(cell["col"]) + 1),
                value=str(cell.get("text") or ""))

    # 命名区域：按模型坐标写入占位值（便于回读）
    for item in model.get("regions", []):
        row = max(1, int(item["row"]) + 1)      # 模型为 0/1 基混用，渲染时统一 +1 偏移
        col = max(1, int(item["col"]) + 1)
        cell = ws.cell(row=row, column=col)
        if not cell.value:
            cell.value = f"{{{item['name']}}}"
        try:
            ref = f"'{ws.title}'!${cell.column_letter}${cell.row}"
            wb.defined_names.add(DefinedName(item["name"], attr_text=ref))
        except (ValueError, TypeError):
            pass

    # 列头行（放在第 8 行，避开命名区域）
    header_row = 8
    for index, column in enumerate(model.get("columns", []), start=1):
        cell = ws.cell(row=header_row, column=index, value=column["name"])
        cell.font = bold
    # 角色行，保证往返时可还原 role
    for index, column in enumerate(model.get("columns", []), start=1):
        ws.cell(row=header_row + 1, column=index, value=column["role"])

    # 元数据 sheet（回读时优先用它，避免依赖版式）
    meta = wb.create_sheet("_meta")
    meta["A1"] = "key"
    meta["B1"] = "value"
    for key in ("schema", "id", "name", "kind", "direction", "pl", "period_field",
                "selection_rule"):
        meta.append([key, model.get(key)])
    meta.append(["formulas", json.dumps(model.get("formulas") or {}, ensure_ascii=False)])
    meta.append(["required_fields", json.dumps(model.get("required_fields") or [], ensure_ascii=False)])
    meta.append(["signature_slots", json.dumps(model.get("signature_slots") or [], ensure_ascii=False)])
    meta.append(["columns", json.dumps(model.get("columns") or [], ensure_ascii=False)])
    meta.append(["regions", json.dumps(model.get("regions") or [], ensure_ascii=False)])

    path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(path)
    return path


def read_back_xlsx(path: str | Path) -> dict[str, Any]:
    """从 :func:`render_template_xlsx` 的产物回读模型（只回读 :data:`ROUNDTRIP_KEYS`）。"""
    from openpyxl import load_workbook

    wb = load_workbook(Path(path), data_only=False)
    if "_meta" not in wb.sheetnames:
        raise ValueError("不是本模块渲染的模板文件：缺少 _meta 工作表")
    meta = wb["_meta"]
    raw: dict[str, Any] = {}
    for row in meta.iter_rows(min_row=2, values_only=True):
        if not row or row[0] is None:
            continue
        raw[str(row[0])] = row[1]

    def _json(key: str, default: Any) -> Any:
        value = raw.get(key)
        if value in (None, ""):
            return default
        try:
            return json.loads(value)
        except (TypeError, ValueError):
            return default

    model = {
        "schema": raw.get("schema"),
        "id": raw.get("id"),
        "name": raw.get("name"),
        "kind": raw.get("kind"),
        "direction": raw.get("direction"),
        "pl": raw.get("pl"),
        "period_field": raw.get("period_field"),
        "selection_rule": raw.get("selection_rule"),
        "formulas": _json("formulas", {}),
        "required_fields": _json("required_fields", []),
        "signature_slots": _json("signature_slots", []),
        "columns": _json("columns", []),
        "regions": _json("regions", []),
    }
    return model


def roundtrip_equal(left: dict[str, Any], right: dict[str, Any]) -> tuple[bool, list[str]]:
    """比较两个模型的 :data:`ROUNDTRIP_KEYS`，返回 ``(是否一致, 差异说明)``。"""
    diffs: list[str] = []
    for key in ROUNDTRIP_KEYS:
        if left.get(key) != right.get(key):
            diffs.append(f"{key}: {left.get(key)!r} != {right.get(key)!r}")
    return not diffs, diffs
