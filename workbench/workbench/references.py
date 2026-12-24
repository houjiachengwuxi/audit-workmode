# -*- coding: utf-8 -*-
"""底稿引用关系（M6）：结构关系 + 显式引用（只做可证实的那部分）。

实测结论（华泰 `.eadt`）
------------------------
- **显式交叉引用为 0**：`WorkPaperData` 单元格中没有任何值等于另一底稿的索引号；
  `WorkPaperDataName` 里 189 条 `SYH` 值全部是**底稿自身索引号**（self-reference），不是引线。
- 因此**不能**声称"原版记录了 6110→6100 的引线"。可证实的只有**结构关系**：
  文件夹名以某底稿索引号开头时，该底稿即该组的"组首"，同组其余底稿归属其下
  （如文件夹 `6100错报累积和评价表` → 组首 6100，成员 6110/6120/6130/6140/6150/6160/6170）。

输出口径
--------
- ``relation``：
  - ``group_parent``：同组子项 → 组首（**结构推断**，evidence = 文件夹前缀匹配）
  - ``explicit``：源数据中真实出现的索引号引用（本账套为 0，保留逻辑供其他账套）
- ``confidence``：``structure`` / ``explicit``
- ``notes``：把"显式引用为 0、以下为结构关系"写清楚，界面必须原样展示。

只读：不写盘、不改账套。
"""

from __future__ import annotations

import collections
import logging
from typing import Any, Optional

logger = logging.getLogger(__name__)

__all__ = ["build_reference_index", "refs_of", "NOTES"]

#: 固定说明（界面必须展示；只保留一句结论 + 一句口径，规则明细放悬停提示）
NOTES: tuple[str, ...] = (
    "未记录显式交叉引用：0 条（SYH 均为自身索引号）；下图为结构关系（同组 / 组首），不臆造原版引线。",
    "组首判定：文件夹名以索引号开头且底稿同在该文件夹，取最长索引号。",
)


def _txt(value: Any) -> str:
    if value is None:
        return ""
    text = str(value).strip()
    return "" if text.lower() in ("nan", "none", "nat", "null") else text


def _rows_of(frame: Any) -> list[dict[str, Any]]:
    if frame is None:
        return []
    try:
        if len(frame) == 0:
            return []
    except TypeError:
        return []
    try:
        return frame.to_dict("records")
    except Exception:  # noqa: BLE001 - 非 DataFrame 时如实降级
        return []


def build_reference_index(ledger: Any) -> dict[str, Any]:
    """构建引用索引（结构关系 + 显式引用）。纯派生，不写盘。"""
    workpapers = getattr(ledger, "workpapers", None)
    records = _rows_of(workpapers)
    if not records:
        return {
            "groups": [],
            "outbound": {},
            "inbound": {},
            "stats": {"底稿数": 0, "文件夹数": 0, "可判定组首的组": 0, "子底稿数": 0, "显式引用数": 0},
            "notes": list(NOTES),
        }

    own: dict[int, dict[str, str]] = {}
    groups: dict[str, list[int]] = collections.defaultdict(list)
    for rec in records:
        try:
            wid = int(rec.get("ID"))
        except (TypeError, ValueError):
            continue
        own[wid] = {
            "name": _txt(rec.get("sName")),
            "index": _txt(rec.get("IndexNo")),
            "folder": _txt(rec.get("Folder")),
            "audit_item": _txt(rec.get("AuditItem")),
        }
        groups[own[wid]["folder"]].append(wid)

    # ---- 结构关系：文件夹名前缀 → 组首 ----
    group_items: list[dict[str, Any]] = []
    outbound: dict[int, list[dict[str, Any]]] = collections.defaultdict(list)
    inbound: dict[int, list[dict[str, Any]]] = collections.defaultdict(list)
    parent_groups = 0
    children = 0

    for folder in sorted(groups, key=lambda f: (f or "~")):
        members = sorted(groups[folder], key=lambda i: (own[i]["index"] or "~", i))
        candidates = [
            wid for wid in members
            if own[wid]["index"] and folder.startswith(own[wid]["index"])
        ]
        parent = max(candidates, key=lambda i: (len(own[i]["index"]), -i)) if candidates else None
        if parent is not None and len(members) > 1:
            parent_groups += 1
        for wid in members:
            if parent is None or wid == parent:
                continue
            children += 1
            outbound[wid].append({
                "to_id": parent,
                "to_index": own[parent]["index"],
                "to_name": own[parent]["name"],
                "relation": "group_parent",
                "confidence": "structure",
                "evidence": f"文件夹「{folder}」以索引号 {own[parent]['index']} 开头",
            })
            inbound[parent].append({
                "to_id": wid,
                "to_index": own[wid]["index"],
                "to_name": own[wid]["name"],
                "relation": "group_parent",
                "confidence": "structure",
                "evidence": f"同属文件夹「{folder}」",
            })
        group_items.append({
            "folder": folder,
            "parent": None if parent is None else {
                "id": parent,
                "index": own[parent]["index"],
                "name": own[parent]["name"],
            },
            "members": [
                {"id": wid, "index": own[wid]["index"], "name": own[wid]["name"]}
                for wid in members
            ],
        })

    # ---- 显式引用：区域/单元格值 == 另一底稿索引号（排除自身）----
    index_to_ids: dict[str, list[int]] = collections.defaultdict(list)
    for wid, info in own.items():
        if info["index"]:
            index_to_ids[info["index"]].append(wid)

    explicit = 0
    for source_name, frame in (
        ("WorkPaperDataName", getattr(ledger, "workpaper_data_names", None)),
        ("WorkPaperData", getattr(ledger, "workpaper_data", None)),
    ):
        for rec in _rows_of(frame):
            value = _txt(rec.get("vData"))
            if value not in index_to_ids:
                continue
            try:
                wid = int(rec.get("WorkPaperID"))
            except (TypeError, ValueError):
                continue
            if value == own.get(wid, {}).get("index"):
                continue  # 自身索引号，不算引用
            for target in index_to_ids[value]:
                if target == wid:
                    continue
                explicit += 1
                outbound[wid].append({
                    "to_id": target,
                    "to_index": value,
                    "to_name": own[target]["name"],
                    "relation": "explicit",
                    "confidence": "explicit",
                    "evidence": f"{source_name} 中出现索引号 {value}",
                })
                inbound[target].append({
                    "to_id": wid,
                    "to_index": own[wid]["index"],
                    "to_name": own[wid]["name"],
                    "relation": "explicit",
                    "confidence": "explicit",
                    "evidence": f"{source_name} 中出现索引号 {value}",
                })

    return {
        "groups": group_items,
        "outbound": {str(k): v for k, v in outbound.items()},
        "inbound": {str(k): v for k, v in inbound.items()},
        "stats": {
            "底稿数": len(own),
            "文件夹数": len(groups),
            "可判定组首的组": parent_groups,
            "子底稿数": children,
            "显式引用数": explicit,
        },
        "notes": list(NOTES),
    }


def refs_of(index: dict[str, Any], workpaper_id: int) -> dict[str, Any]:
    """从索引中取单份底稿的引用视图（组信息 + 出/入引用）。"""
    key = str(int(workpaper_id))
    group = next(
        (g for g in index.get("groups", []) if any(m["id"] == int(workpaper_id) for m in g["members"])),
        None,
    )
    return {
        "group": group,
        "outbound": list(index.get("outbound", {}).get(key, [])),
        "inbound": list(index.get("inbound", {}).get(key, [])),
        "stats": dict(index.get("stats", {})),
        "notes": list(index.get("notes", [])),
    }
