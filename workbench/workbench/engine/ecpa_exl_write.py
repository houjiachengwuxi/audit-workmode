# -*- coding: utf-8 -*-
"""eCPA 底稿 ``.exl``（F1Book）**原位写入器**（PRD-58 / 谊华项目 Path B）。

为什么是"原位"
--------------
实测（2026-12-03，谊华 2025 项目）：
* **空白/未生成**的固定版式审定表里，数据区**已存在完整 s3 数值记录网格**（值全 0.00）。
  例：短期借款审定表 s3 @ row14/row22 × col2..8；预付账款审定表 s3 @ row8/row15。
* s3 记录 = ``06 23 | row(u16) | col(u16) | style(u16) | value(f64)`` 共 **16 字节**，
  覆写其中 8 字节 double **不改变文件大小、不移动任何偏移** → 安全。
* 文本格 = ``0x04 | len | payload(row,col,xf,charlen,enc,text)``，**等长**覆写 UTF-16LE
  同样不改大小（不等长会移位，本模块拒绝）。

因此"把 0.00 改成真实金额""把占位文本改成真实名称（等长）"可完全离线完成，
无需 eCPA GUI 生成器（SPEC 红线 7：GUI 仅供查看）。

不做什么（边界）
----------------
* **不插入/删除记录**（会变大小、移偏移）→ 动态行明细表不在本模块范围（另行处理）。
* **不等长文本**拒绝写入（抛错），避免错位。
* 不伪造数据：值必须由调用方从 eadt/账套给出，本模块只负责落字节。

``.exl.version`` 同步
---------------------
生成/保存时 eCPA 会写 ``<name>.exl.version``（ZIP，内含 ``admin-<ts>-<name>.exl``）。
只改 ``.exl`` 可能被快照盖回，故提供 :func:`update_version_zip` 用改后的 ``.exl``
重建同名 ZIP（保留内部文件名）。
"""

from __future__ import annotations

import re
import shutil
import struct
import zipfile
from pathlib import Path
from typing import Optional

from workbench.engine.ecpa_exl import parse_exl

__all__ = [
    "ExlWriteError",
    "append_numeric_bytes",
    "find_s3_offset",
    "set_numeric_bytes",
    "set_text_same_len_bytes",
    "update_version_zip",
    "write_exl",
]

_SIG3 = b"\x06\x23"
_S3_LEN = 16
_MAX_ROW = 4096
_MAX_COL = 256


class ExlWriteError(RuntimeError):
    """.exl 写入失败（记录缺失 / 长度不符 / 结构非法）。"""


def find_s3_offset(raw: bytes, row: int, col: int) -> Optional[int]:
    """返回 ``(row, col)`` 处 s3 数值记录中 **double 的字节偏移**；不存在返回 None。"""
    for m in re.finditer(_SIG3, raw):
        i = m.start()
        if i + _S3_LEN > len(raw):
            continue
        r, c, _style = struct.unpack_from("<HHH", raw, i + 2)
        if r == row and c == col and r < _MAX_ROW and c < _MAX_COL:
            return i + 8
    return None


def append_numeric_bytes(raw: bytes, row: int, col: int, value: float,
                         style: int = 0) -> bytes:
    """在文件尾（终结符 ``0x0A`` 之前）**追加**一条 s3 数值记录。

    用于空白模板中**不存在**占位记录的数据格（如附注表明细行）。
    前提假设（待渲染验证）：F1Book 渲染器按记录内 (row,col) 建网格、与文件位置无关，
    故尾部追加即可被渲染。解析层已证追加记录可读（前序结论）。
    """
    rec = _SIG3 + struct.pack("<HHH", row, col, style) + struct.pack("<d", float(value))
    if raw.endswith(b"\x0a"):
        return raw[:-1] + rec + b"\x0a"
    return raw + rec


def set_numeric_bytes(raw: bytes, row: int, col: int, value: float) -> bytes:
    """原位覆写 ``(row, col)`` 的 s3 double。返回新字节（大小不变）。

    记录不存在时抛 :class:`ExlWriteError`（**不插入**，避免移位）。
    """
    off = find_s3_offset(raw, row, col)
    if off is None:
        raise ExlWriteError(f".exl 无 s3 记录 @ row={row} col={col}（不插入，避免移位）")
    out = bytearray(raw)
    struct.pack_into("<d", out, off, float(value))
    return bytes(out)


def set_text_same_len_bytes(raw: bytes, row: int, col: int, text: str) -> bytes:
    """等长覆写 ``(row, col)`` 文本格（UTF-16LE）。长度不符抛错。"""
    doc = parse_exl_bytes_safe(raw)
    target = None
    for c in doc.cells:
        if c.row == row and c.col == col and c.text not in (None, ""):
            target = c
            break
    if target is None:
        raise ExlWriteError(f".exl 无文本格 @ row={row} col={col}")
    old_bytes = (target.text or "").encode("utf-16-le")
    new_bytes = text.encode("utf-16-le")
    if len(old_bytes) != len(new_bytes):
        raise ExlWriteError(
            f"文本长度不符（旧 {len(old_bytes)}B vs 新 {len(new_bytes)}B），"
            f"等长覆写拒绝：row={row} col={col}")
    off = target.offset + 9  # payload 起 +9 = 文本起（enc 字节之后）
    out = bytearray(raw)
    out[off:off + len(new_bytes)] = new_bytes
    return bytes(out)


def parse_exl_bytes_safe(raw: bytes):
    from workbench.engine.ecpa_exl import parse_exl_bytes
    return parse_exl_bytes(raw, source="<memory>")


def write_exl(path: str | Path, raw: bytes) -> None:
    Path(path).write_bytes(raw)


def update_version_zip(exl_path: str | Path, version_path: str | Path,
                       internal_name: Optional[str] = None) -> bool:
    """用当前 ``.exl`` 字节重建 ``.exl.version`` ZIP（保留内部文件名）。

    ``.version`` 不存在时返回 False（不新建，保持与 eCPA 行为一致：无快照即无覆盖源）。
    """
    exl = Path(exl_path)
    ver = Path(version_path)
    if not ver.is_file():
        return False
    with zipfile.ZipFile(ver) as z:
        names = z.namelist()
    if not names:
        return False
    name = internal_name or names[0]
    tmp = ver.with_suffix(".version.tmp")
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as z:
        z.write(exl, arcname=name)
    shutil.move(str(tmp), str(ver))
    return True