# -*- coding: utf-8 -*-
"""项目 ``.exl`` 目录与历史快照（``.exl.version``）索引。

作用
----
递归扫描项目根下的 ``*.exl``，把**命名区域 / 列绑定 / 非零数值单元格**汇总成一个
只读目录，供底稿视图在 ``WorkPaperDataName`` / ``WorkPaperData`` 缺失时补充定义与金额。

* ``regions`` / ``columns`` 复用 :func:`workbench.engine.wp_template.parse_exl_bytes`
  （与 :func:`workbench.engine.wp_template.parse_exl` 同一实现）。
* ``cells`` 复用 :func:`workbench.engine.exl_cells.parse_exl_cells_bytes`：只收非零值，
  不补 0、不伪造。

``.exl.version`` 处理
---------------------
``.exl.version`` 是 ZIP 容器，内部保存若干历史 ``.exl`` 快照，成员名形如::

    蔡家骝-20260303140047-其他应付款审定表.exl

成员名是 **GBK 字节按 CP437 解码**的结果（``flag_bits & 0x800`` 时才是 UTF-8）；
因此先按 ``info.filename.encode('cp437').decode('gb18030')`` 还原，再用
``(\\d{14})`` 取 ``YYYYMMDDHHMMSS`` 快照时间，**取时间最大者**（同一时间按成员名稳定择一）。

缓存与只读
----------
:func:`get_exl_index` 按 ``(root_resolved, max_mtime_ns, file_count)`` 缓存；
``max_mtime_ns`` 同时覆盖 ``*.exl`` 与 ``*.exl.version``，任一文件变动即重建。
:func:`clear_cache` 供测试/调用方主动失效。全过程**只读**，不写任何文件。
"""

from __future__ import annotations

import re
import zipfile
from pathlib import Path
from typing import Any, Optional

from workbench.engine.exl_cells import parse_exl_cells_bytes
from workbench.engine.wp_template import parse_exl_bytes

__all__ = [
    "SCHEMA",
    "build_exl_index",
    "get_exl_index",
    "clear_cache",
]

#: 索引 schema 版本
SCHEMA = "wp-exl-index/1"

#: 快照时间：成员名中的 14 位 ``YYYYMMDDHHMMSS``
_SNAPSHOT_RE = re.compile(r"(\d{14})")

#: ``.exl.version`` 后缀（先于 ``.exl`` 判断，避免把版本容器当普通底稿）
VERSION_SUFFIX = ".exl.version"

#: 按 ``(root, max_mtime_ns, file_count)`` 缓存
_CACHE: dict[tuple[str, int, int], dict[str, Any]] = {}


def _iter_exl(root: Path) -> list[Path]:
    """递归列出 ``.exl``（按路径排序，保证索引顺序稳定）。"""
    return sorted(p for p in root.rglob("*.exl") if p.is_file())


def _iter_version(root: Path) -> list[Path]:
    """递归列出 ``.exl.version``（``rglob('*.exl')`` 不会命中它，此处单列）。"""
    return sorted(p for p in root.rglob("*.exl.version") if p.is_file())


def _base_stem(version_path: Path) -> str:
    """``其他应付款审定表.exl.version`` → ``其他应付款审定表``（与 files 键对齐）。"""
    name = version_path.name
    if name.lower().endswith(VERSION_SUFFIX):
        return name[: -len(VERSION_SUFFIX)]
    return version_path.stem


def _member_name(info: zipfile.ZipInfo) -> str:
    """还原 ZIP 成员名：UTF-8 标志位直接用，否则 CP437 字节按 GB18030 解码。"""
    name = info.filename
    if info.flag_bits & 0x800:
        return name
    try:
        return name.encode("cp437").decode("gb18030")
    except (UnicodeEncodeError, UnicodeDecodeError):
        return name


def _parse_version_file(
    path: Path,
) -> tuple[Optional[dict[str, Any]], Optional[str]]:
    """读取 ``.exl.version`` 的**最新快照**，返回 ``(entry, reason)``。

    ``entry`` 为 ``None`` 时 ``reason`` 说明原因（坏 ZIP / 无有效成员）。
    """
    try:
        with zipfile.ZipFile(path) as archive:
            candidates: list[tuple[str, str, zipfile.ZipInfo]] = []
            for info in archive.infolist():
                if info.is_dir():
                    continue
                name = _member_name(info)
                matched = _SNAPSHOT_RE.search(name)
                if not matched:
                    continue
                candidates.append((matched.group(1), name, info))
            if not candidates:
                return None, "ZIP 内无有效成员：未找到含 YYYYMMDDHHMMSS 的 .exl 快照"
            snapshot, member, info = max(candidates, key=lambda item: (item[0], item[1]))
            raw = archive.read(info)
    except (zipfile.BadZipFile, OSError, RuntimeError, ValueError) as exc:
        return None, f"无法读取 .exl.version（{exc}）"

    source = f"{path}::{member}"
    scan = parse_exl_bytes(raw, source=source)
    cells, _ = parse_exl_cells_bytes(raw, source=source)
    return {
        "path": str(path),
        "member": member,
        "snapshot_time": snapshot,
        "size": len(raw),
        "regions": scan.regions,
        "cells": cells,
        "columns": scan.columns,
        "header_texts": scan.header_texts,
    }, None


def build_exl_index(project_root: str | Path) -> dict[str, Any]:
    """扫描项目根下的 ``*.exl`` 与 ``*.exl.version``，返回只读目录（不写文件）。

    返回结构::

        {"schema": "wp-exl-index/1", "root": str, "file_count": int,
         "region_count": int,
         "files": {stem: {"path", "size", "sha256", "regions", "cells", "columns"}},
         "version_files": {stem: {"path", "member", "snapshot_time", "size",
                                  "regions", "cells"}}}

    * ``stem`` 为文件名去掉 ``.exl``；``version_files`` 的键去掉 ``.exl.version``，
      与 ``files`` 的键同一口径，便于"当前无值 → 历史快照"回退。
    * 同名 ``.exl`` 跨目录冲突时保留**路径排序第一**的一份，避免静默混用不同文件。
    * ``version_errors`` 仅在存在坏 ZIP/无有效成员时出现，逐文件记录原因。
    """
    root = Path(project_root).resolve()
    files: dict[str, dict[str, Any]] = {}
    region_count = 0

    for path in _iter_exl(root):
        raw = path.read_bytes()
        scan = parse_exl_bytes(raw, source=str(path))
        cells, _ = parse_exl_cells_bytes(raw, source=str(path))
        stem = path.stem
        if stem in files:
            continue
        files[stem] = {
            "path": str(path),
            "size": len(raw),
            "sha256": scan.sha256,
            "regions": scan.regions,
            "cells": cells,
            "columns": scan.columns,
            # 模板抬头文字（如「期末未审计数」「上期期末审定数」）——空态底稿渲染模板骨架用；
            # 只做展示，不参与取数。
            "header_texts": scan.header_texts,
        }
        region_count += len(scan.regions)

    version_files: dict[str, dict[str, Any]] = {}
    version_errors: dict[str, str] = {}
    for path in _iter_version(root):
        stem = _base_stem(path)
        entry, reason = _parse_version_file(path)
        if entry is None:
            version_errors[stem] = reason or "未知原因"
            continue
        version_files[stem] = entry

    index: dict[str, Any] = {
        "schema": SCHEMA,
        "root": str(root),
        "file_count": len(files),
        "region_count": region_count,
        "files": files,
        "version_files": version_files,
    }
    if version_errors:
        index["version_errors"] = version_errors
    return index


def get_exl_index(project_root: str | Path) -> dict[str, Any]:
    """按 ``(root_resolved, max_mtime_ns, file_count)`` 缓存并返回索引。"""
    root = Path(project_root).resolve()
    exl_files = _iter_exl(root)
    version_files = _iter_version(root)
    mtimes = [path.stat().st_mtime_ns for path in (*exl_files, *version_files)]
    key = (str(root), max(mtimes, default=0), len(exl_files))
    cached = _CACHE.get(key)
    if cached is None:
        cached = build_exl_index(root)
        _CACHE[key] = cached
    return cached


def clear_cache() -> None:
    """清空索引缓存（测试或调用方在外部改动文件后主动失效）。"""
    _CACHE.clear()
