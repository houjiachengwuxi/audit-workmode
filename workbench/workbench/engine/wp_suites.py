# -*- coding: utf-8 -*-
"""套件母版摄取：把 ``02_extracted`` 里的**科目底稿包**扫入统一注册表。

事实更正（先读这段）
--------------------
``02_extracted\\5_update\\app\\eCPADG\\ssTemplate\\<套件>`` 下的 24 个目录里，
**没有**解包好的科目底稿母版：只有报表 ``.xlsx``、EN ``.doc``、帮助文件与 ``.zip`` 包。

真正的套件科目母版在 **``*底稿1.zip``** 里（实测 10 个包、均未加密）：::

    ★2017小企业(VIP)模板★\\企业准则2017底稿1.zip   95 条目 / 56 个 .exl
    ★2017小企业(VIP)模板★\\小企业准则底稿1.zip      50 条目 / 27 个 .exl
    ★2020小企业(VIP)模板★\\…（同 5 套，2020 版）

其余套件（2018/2021 浙注协、2022 民非、政府/行政）的科目母版在 ``.dat`` 包内，
而多数 ``.dat`` 是 **ZipCrypto 加密**（无口令）——本模块只清点、不伪装解包。

本模块做三件事
--------------
1. :func:`find_master_archives`  找出所有 ``*底稿*.zip``（含加密探测）；
2. :func:`ingest_archive`        解包到**指定工作目录**（默认 ``输出/模板解包``，不写源目录）；
3. :func:`build_suite_registry`  对每个包跑 ``wp_base_masters.discover_masters(binary_only=True)``，
   产出 ``rules/wp_library/suites/<套件>__<包名>/``（母版 JSON + index）与总索引
   ``rules/wp_library/suite_registry.json``。

诚实边界
--------
* 套件里的 ``.exl`` 通常**没有**同名 XML → 走二进制兜底：列语义来自命名绑定，
  **没有** RelationSet 字段码与勾稽规则，逐条登记在 ``unparsed``；
* ``.xls`` 母版（若有）走 ``xlrd`` 版式（含合并单元格）；
* 加密包只登记 ``encrypted``，不产生任何母版。
"""

from __future__ import annotations

import json
import re
import zipfile
from pathlib import Path
from typing import Any

from workbench.engine.wp_base_masters import discover_masters
from workbench.engine.wp_library import decode_zip_name, unpack_suite

__all__ = [
    "SUITE_SCHEMA",
    "find_master_archives",
    "ingest_archive",
    "build_suite_registry",
]

SUITE_SCHEMA = "wp-suite/1"

#: 套件科目底稿包的命名特征（实测：``*底稿1.zip``；``*附注1.zip`` 是附注，不取）
_ARCHIVE_PATTERN = re.compile(r"底稿\d*\.zip$", re.IGNORECASE)


def _slug(text: str) -> str:
    return re.sub(r"[^\w\u4e00-\u9fff.-]+", "_", text).strip("_")


def find_master_archives(ss_template_root: str | Path) -> list[dict[str, Any]]:
    """找出所有套件科目底稿包（``*底稿*.zip``），并探测加密。"""
    root = Path(ss_template_root)
    result: list[dict[str, Any]] = []
    for path in sorted(root.rglob("*.zip")):
        if not _ARCHIVE_PATTERN.search(path.name):
            continue
        entry: dict[str, Any] = {
            "suite": path.parent.name,
            "archive": path.name,
            "path": str(path),
            "bytes": path.stat().st_size,
        }
        try:
            with zipfile.ZipFile(path) as archive:
                infos = archive.infolist()
                files = [item for item in infos if not item.is_dir()]
                entry.update({
                    "members": len(files),
                    "encrypted_members": sum(1 for item in files if item.flag_bits & 0x1),
                    "sample_members": [decode_zip_name(item) for item in files[:6]],
                })
        except (zipfile.BadZipFile, OSError) as exc:
            entry.update({"error": f"{type(exc).__name__}: {exc}", "members": 0})
        result.append(entry)
    return result


def ingest_archive(archive: str | Path, work_root: str | Path) -> dict[str, Any]:
    """解包一个底稿包到 ``work_root``（幂等；加密成员如实登记）。"""
    return unpack_suite(archive, work_root)


def build_suite_registry(ss_template_root: str | Path,
                         out_dir: str | Path,
                         work_root: str | Path) -> dict[str, Any]:
    """生成套件母版注册表（幂等）。

    * 每个包：解包 → ``discover_masters(binary_only=True)`` → 写
      ``<out>/suites/<套件>__<包名>/master__*.json`` + ``index.json``；
    * 总索引：``<out>/suite_registry.json``（逐包计数、覆盖、pending、解包统计）。
    """
    root = Path(ss_template_root)
    out = Path(out_dir)
    work = Path(work_root)
    archives = find_master_archives(root)

    entries: list[dict[str, Any]] = []
    for archive in archives:
        key = _slug(f"{archive['suite']}__{Path(archive['archive']).stem}")
        entry: dict[str, Any] = {
            "key": key,
            "suite": archive["suite"],
            "archive": archive["archive"],
            "bytes": archive["bytes"],
            "members": archive.get("members", 0),
            "encrypted_members": archive.get("encrypted_members", 0),
        }
        if archive.get("error"):
            entry.update({"status": "error", "error": archive["error"]})
            entries.append(entry)
            continue

        unpack_dir = work / key
        manifest = ingest_archive(archive["path"], unpack_dir)
        entry["unpack"] = {
            "written": manifest["written"],
            "skipped_exists": manifest["skipped_exists"],
            "encrypted": manifest["encrypted"],
        }
        if manifest["written"] == 0 and manifest["encrypted"]:
            entry["status"] = "encrypted"
            entries.append(entry)
            continue

        target = out / "suites" / key
        result = discover_masters(unpack_dir, binary_only=True)
        # 资产必须**可移植/幂等**：把解包目录的绝对路径归一为逻辑根，
        # 否则同一包在不同工作目录下构建会产生不同 JSON（实测踩坑）。
        result["root"] = "<unpacked>"
        for master in result["masters"]:
            source = master.get("source") or {}
            if "root" in source:
                source["root"] = "<unpacked>"
                master["source"] = source
        target.mkdir(parents=True, exist_ok=True)
        (target / "masters.json").write_text(
            json.dumps({
                "schema": SUITE_SCHEMA,
                "suite": archive["suite"],
                "archive": archive["archive"],
                **result,
            }, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        entry.update({
            "status": "ok",
            "master_count": result["master_count"],
            "pending_count": result["pending_count"],
            "coverage": result["coverage"],
            "asset": str((target / "masters.json").relative_to(out)),
        })
        entries.append(entry)

    registry = {
        "schema": SUITE_SCHEMA,
        "source_root": str(root),
        "work_root": str(work),
        "archive_count": len(archives),
        "ingested_count": sum(1 for item in entries if item.get("status") == "ok"),
        "encrypted_count": sum(1 for item in entries if item.get("status") == "encrypted"),
        "error_count": sum(1 for item in entries if item.get("status") == "error"),
        "master_total": sum(item.get("master_count", 0) for item in entries),
        "kind_total": _sum_coverage(entries),
        "entries": entries,
        "honesty_statement": (
            "套件科目母版多数没有 XML 结构定义：列语义由 .exl 命名绑定推断，"
            "RelationSet 字段码与勾稽规则不可得，已逐母版登记在 unparsed。"
            "加密 .dat 包未解包，仅清点。"
        ),
    }

    out.mkdir(parents=True, exist_ok=True)
    (out / "suite_registry.json").write_text(
        json.dumps(registry, ensure_ascii=False, indent=2), encoding="utf-8")
    return registry


def _sum_coverage(entries: list[dict[str, Any]]) -> dict[str, int]:
    total: dict[str, int] = {}
    for entry in entries:
        for kind, count in (entry.get("coverage") or {}).items():
            total[kind] = total.get(kind, 0) + int(count)
    return dict(sorted(total.items(), key=lambda kv: -kv[1]))
