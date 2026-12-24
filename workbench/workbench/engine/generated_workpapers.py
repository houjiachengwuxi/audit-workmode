"""把审计程序层（P-12/P-13）生成的内容接入「工作底稿系统」。

背景
----
底稿库 ``.eadt`` 中 ``2100/2110/2120/2200/2300/2400/2500/2600/2610/2620``
等计划与风险评估底稿在**账套侧没有单元格数据**（``WorkPaperData`` 为空），
界面打开时只能显示空白矩阵。本模块把程序层已算出的表格写为**账套外的生成层**：

    03_workbench/输出/生成底稿/<账套指纹>/<底稿ID>.json

约束：
- 账套全程只读，不写 ``.eadt``；
- 生成层按账套指纹隔离，换账套互不串用；
- 只覆盖「账套无数据」的底稿；账套已有单元格的底稿不介入（避免覆盖源数据）；
- 每个文件记录来源程序（P-12/P-13）与生成时间，界面可标注「程序层生成、只读」。
"""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable, Optional

import pandas as pd

from workbench.engine.workpaper_editor import account_fingerprint
from workbench.paths import out_dir

#: 生成层根目录（与底稿编制覆盖层同属「输出」，绝不写账套）
GENERATED_ROOT = out_dir("生成底稿")

#: 底稿索引 → (程序, [(表名, 行过滤)].)
#: 行过滤为 None 表示整表；否则保留首列命中这些值的行。
DEFAULT_MAP: dict[str, tuple[str, list[tuple[str, Optional[list[str]]]]]] = {
    "1100": ("P-12", [("业务承接与保持评价", None)]),
    "1100-": ("P-12", [("业务承接与保持评价", None)]),
    "1300": ("P-12", [("业务承接与保持评价", None)]),
    "1400": ("P-12", [("时间预算与分工", None)]),
    "2110": ("P-13", [("了解被审计单位", None)]),
    "2100": ("P-13", [("了解被审计单位", None), ("风险识别矩阵", None)]),
    "2120": ("P-13", [("财务趋势分析", None)]),
    "2120-1": ("P-13", [("财务趋势分析",
                         ["资产总额", "负债合计", "所有者权益", "资产负债率", "流动比率"])]),
    "2120-2": ("P-13", [("财务趋势分析",
                         ["营业收入", "营业成本", "毛利率", "利润总额", "所得税费用"])]),
    "2120-3": ("P-13", [("财务趋势分析",
                         ["毛利率", "资产负债率", "流动比率", "应收账款", "存货", "短期借款"])]),
    "2200": ("P-13", [("内部控制了解", None)]),
    "2210": ("P-13", [("内部控制了解", None)]),
    "2211": ("P-13", [("内部控制了解", None)]),
    "2300": ("P-13", [("项目组讨论纪要", None), ("特别风险清单", None)]),
    "2310": ("P-13", [("项目组讨论纪要", None)]),
    "2320": ("P-13", [("项目组讨论纪要", None)]),
    "2330": ("P-13", [("项目组讨论纪要", None)]),
    "2400": ("P-13", [("项目组讨论纪要", None)]),
    "2500": ("P-13", [("风险识别矩阵", None), ("特别风险清单", None)]),
    "2600": ("P-12", [("总体审计策略", None)]),
    "2610": ("P-12", [("重要性基准", None), ("重要性结论", None)]),
    "2620": ("P-12", [("具体审计计划", None)]),
    "2700": ("P-12", [("沟通计划", None), ("计划阶段结论", None)]),
}


# --------------------------------------------------------------------------- #
# 路径与序列化
# --------------------------------------------------------------------------- #
def _fingerprint(ledger: Any) -> str:
    return account_fingerprint(str(getattr(ledger, "source", "") or ""))


def store_dir(ledger: Any, root: str | Path | None = None) -> Path:
    base = Path(root) if root else GENERATED_ROOT
    return base / _fingerprint(ledger)


def _workpaper_ids(ledger: Any, index_no: str) -> list[int]:
    table = getattr(ledger, "workpapers", None)
    if table is None or not len(table):
        return []
    frame = table.copy()
    if "IndexNo" not in frame.columns or "ID" not in frame.columns:
        return []
    hit = frame.loc[frame["IndexNo"].astype(str).str.strip() == str(index_no).strip(), "ID"]
    ids: list[int] = []
    for value in hit.tolist():
        try:
            ids.append(int(value))
        except (TypeError, ValueError):
            continue
    return ids


def _cell(value: Any) -> Any:
    if isinstance(value, (pd.Timestamp, datetime)):
        return value.strftime("%Y-%m-%d")
    if hasattr(value, "item"):
        try:
            return value.item()
        except Exception:  # pragma: no cover - numpy 标量
            return str(value)
    if value is None:
        return ""
    try:
        if pd.isna(value):
            return ""
    except (TypeError, ValueError):
        pass
    return value


def _grid(tables: Iterable[tuple[str, pd.DataFrame]]) -> dict[str, Any]:
    """多表合并为一个网格：表名行 + 表头行 + 数据行（列数取最大值）。"""
    rows: list[list[Any]] = []
    for name, frame in tables:
        rows.append([str(name)])
        if not len(frame.columns):
            continue
        rows.append([str(column) for column in frame.columns])
        for _, record in frame.iterrows():
            rows.append([_cell(record.get(column)) for column in frame.columns])
    width = max((len(row) for row in rows), default=0)
    return {"cols": width, "rows": [row + [""] * (width - len(row)) for row in rows]}


def save_generated(ledger: Any, index_no: str,
                   tables: list[tuple[str, pd.DataFrame]], *,
                   program_id: str = "", title: str = "",
                   root: str | Path | None = None) -> list[Path]:
    """把 ``tables`` 写为该索引号对应底稿的生成层，返回写入文件路径。"""
    index_no = str(index_no).strip()
    if not index_no:
        raise ValueError("索引号不能为空")
    ids = _workpaper_ids(ledger, index_no)
    if not ids:
        return []
    directory = store_dir(ledger, root)
    directory.mkdir(parents=True, exist_ok=True)
    payload = {
        "schema": "generated-workpaper/1",
        "index_no": index_no,
        "title": title or index_no,
        "program_id": program_id,
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "tables": [name for name, _ in tables],
        "grid": _grid(tables),
    }
    paths: list[Path] = []
    for wid in ids:
        path = directory / f"{wid}.json"
        path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        paths.append(path)
    # 索引号别名，便于命令行/排障时按索引号查找
    alias = directory / f"idx_{index_no.replace('/', '_')}.json"
    alias.write_text(json.dumps({**payload, "workpaper_ids": ids},
                                ensure_ascii=False, indent=2), encoding="utf-8")
    return paths


def load_generated(ledger: Any, workpaper_id: int,
                   root: str | Path | None = None) -> Optional[dict[str, Any]]:
    """读取某底稿的生成层；不存在返回 ``None``。"""
    path = store_dir(ledger, root) / f"{int(workpaper_id)}.json"
    if not path.exists():
        return None
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(payload, dict) or "grid" not in payload:
        return None
    payload["path"] = str(path)
    return payload


def generated_stamp(ledger: Any, workpaper_id: int,
                    root: str | Path | None = None) -> float:
    """生成层文件时间戳（用于 API 缓存失效）；无文件返回 0。"""
    path = store_dir(ledger, root) / f"{int(workpaper_id)}.json"
    try:
        return path.stat().st_mtime
    except OSError:
        return 0.0


def to_cell_rows(payload: dict[str, Any]) -> list[dict[str, Any]]:
    grid = payload.get("grid") or {}
    rows: list[dict[str, Any]] = []
    for row_index, values in enumerate(grid.get("rows") or [], start=1):
        cells = [{"col": col, "value": _cell(value)}
                 for col, value in enumerate(values, start=1)
                 if _cell(value) != ""]
        if cells:
            rows.append({"row": row_index, "cells": cells})
    return rows


def to_regions(payload: dict[str, Any]) -> list[dict[str, Any]]:
    program = str(payload.get("program_id") or "")
    grid = payload.get("grid") or {}
    row_count = len(grid.get("rows") or [])
    return [{
        "name": name,
        "value": None,
        "text": f"{row_count} 行（程序层生成）",
        "provenance": {
            "source": f"generated:{program}" if program else "generated",
            "workpaper_id": None,
            "hit": True,
            "miss": False,
            "note": f"由 {program} 生成；账套侧无单元格，内容只读，修改请改程序输入后重跑",
        },
    } for name in (payload.get("tables") or [])]


# --------------------------------------------------------------------------- #
# 批量同步
# --------------------------------------------------------------------------- #
def sync_results(ledger: Any, results: dict[str, Any], *,
                 mapping: dict[str, tuple[str, list[tuple[str, Optional[list[str]]]]]] | None = None,
                 root: str | Path | None = None) -> list[dict[str, Any]]:
    """把 P-12/P-13 的结果按索引号写入生成层，返回同步记录。"""
    mapping = mapping or DEFAULT_MAP
    records: list[dict[str, Any]] = []
    for index_no, (program_id, specs) in mapping.items():
        result = results.get(program_id)
        if result is None:
            continue
        tables: list[tuple[str, pd.DataFrame]] = []
        for table_name, row_filter in specs:
            frame = getattr(result, "tables", {}).get(table_name)
            if frame is None:
                continue
            if row_filter:
                first = frame.columns[0] if len(frame.columns) else None
                if first is not None:
                    frame = frame.loc[frame[first].astype(str).isin(row_filter)]
            tables.append((table_name, frame))
        if not tables:
            continue
        paths = save_generated(
            ledger, index_no, tables, program_id=program_id,
            title=getattr(result, "name", ""), root=root)
        if paths:
            records.append({
                "index_no": index_no, "program_id": program_id,
                "tables": [name for name, _ in tables],
                "workpapers": len(paths),
            })
    return records
