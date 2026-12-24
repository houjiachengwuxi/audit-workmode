# -*- coding: utf-8 -*-
"""单张底稿的版式化导出（复刻 eCPA 底稿文件输出）。

定位与边界
----------
- :mod:`workbench.engine.workpaper_report` 负责**数据表级**导出（审定表 / 底稿索引 /
  核查清单 / 明细表多文件），:mod:`workbench.engine.tb_report` 负责试算表；本模块只补
  **单张底稿的版式化文件**：一张底稿 = 一个表格文件，版式复刻 eCPA 底稿的「抬头区 + 数据区」。
- 已存在的能力（勾稽核查清单、试算表等）一律**转调**既有函数，不重复实现
  （见 :meth:`WorkpaperExporter.export_recon_checklist` / :meth:`WorkpaperExporter.export_tb`）。

单张底稿文件版式（``export_one``）
----------------------------------
Sheet「底稿名」：

1. **抬头区**（A 列标签加粗，B 列取值，C 列备注）：被审计单位 / 底稿名称 / 底稿ID /
   审计事项 / 文件夹，其后为命名区域抬头字段——索引号（``SYH``）、编制人（``ZXR``）、
   编制日期（``ZXRQ``/``BBRQ``）、复核人（``FHR``）、复核日期（``FHRQ``）、报表日期
   （``BBRQ``）、审计结论（``SJJL``）、审计说明（``SJSM``）、审计调整（``SJTZ``）。
2. **数据区**：该底稿命名区域值表（``区域名 / 值 / 取值来源 / 备注``），表头加粗、
   金额右对齐（``#,##0.00``）；随后按需追加「单元格数据」（``WorkPaperData``）与
   「外部表 K_*」Sheet。

取值口径（与全项目一致，**不得编造**）
--------------------------------------
- 抬头与数据区的区域取值优先经 :meth:`WorkpaperView.region_text`，**仅当 provenance 的
  ``wpid`` 等于本底稿 ID** 才采用；否则回退直读本底稿自身的命名区域表（权威、只读）。
  （``region_text`` 按科目名定位，可能落到同名科目的另一张底稿——如「货币资金」会落到
  货币资金明细表 1412，而本底稿可能是审定表 1095；必须按 ID 校验，避免张冠李戴。）
- 底稿**缺某命名区域**时：该单元格留空、备注列标 :data:`MISS_LABEL`（``未取到``），
  **不填 0、不伪造**；区域存在但内容为空标注「区域存在但为空」。
- 只读：源数据目录不改，输出只写 ``out_dir``。

降级
----
``openpyxl`` 不可用时自动降级为单个 CSV，并在 :attr:`WorkpaperExporter.last_fallback`
与 :meth:`WorkpaperExporter.export_all` 返回值中标注 ``fallback=True``（不报错）。
"""

from __future__ import annotations

import csv
import json
import logging
import re
from pathlib import Path
from typing import Any, Optional

import pandas as pd

from workbench.deliverables.manifest import (
    DeliverableError,
    build_manifest,
    stage_and_commit,
)
from workbench.engine.workpaper import WorkpaperView
from workbench.utils import safe_filename

logger = logging.getLogger(__name__)

__all__ = [
    "WorkpaperExporter",
    "WorkpaperExportError",
    "HEADER_FIELDS",
    "LIST_COLUMNS",
    "INDEX_COLUMNS",
    "REGION_TABLE_COLUMNS",
    "PROGRAM_SHEET_COLUMNS",
    "NOTE_SHEET_COLUMNS",
    "MISS_LABEL",
]

#: 「未取到」标记——底稿缺命名区域时写入备注列，绝不填 0
MISS_LABEL = "未取到"

#: 空壳底稿首行声明（无单元格、无命名区域值）
EMPTY_SHELL_NOTE = "本底稿尚未编制（空表）：账套无单元格数据/命名区域值，仅导出抬头"

#: 列清单
LIST_COLUMNS: tuple[str, ...] = (
    "底稿ID", "底稿名称", "所属文件夹", "类型", "审计事项", "索引号", "来源",
)
INDEX_COLUMNS: tuple[str, ...] = ("底稿ID", "底稿名称", "所属文件夹", "类型", "导出文件", "状态", "备注")
REGION_TABLE_COLUMNS: tuple[str, ...] = ("区域名", "值", "取值来源", "备注")
CELL_TABLE_COLUMNS: tuple[str, ...] = ("行", "列", "标签", "值")
#: 单张底稿工作簿附带的「审计程序」/「审计说明」Sheet 列（来自 CheckListItem / AuditNote）
PROGRAM_SHEET_COLUMNS: tuple[str, ...] = (
    "清单名称", "序号", "索引号", "审计程序", "认定", "审计目标", "执行标记",
)
NOTE_SHEET_COLUMNS: tuple[str, ...] = ("审计项目", "科目", "说明正文", "提示事项")

#: 抬头区命名区域字段（标签 -> 候选区域名，按序取首个命中）
HEADER_FIELDS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("索引号", ("SYH",)),
    ("编制人", ("ZXR",)),
    ("编制日期", ("ZXRQ", "BBRQ")),
    ("复核人", ("FHR",)),
    ("复核日期", ("FHRQ",)),
    ("报表日期", ("BBRQ",)),
    ("审计结论", ("SJJL",)),
    ("审计说明", ("SJSM",)),
    ("审计调整", ("SJTZ",)),
)

#: 明细表后缀（用于由底稿名还原科目名，驱动 ``region_text`` 的精确匹配）
_DETAIL_SUFFIX = "明细表"

#: 金额文本正则（用于把文本金额转成数值单元格）
_NUM_RE = re.compile(r"^-?\d+(?:\.\d+)?$")


class WorkpaperExportError(RuntimeError):
    """底稿导出失败（底稿不存在 / 格式不支持 / 落盘失败等）。"""


# ---------------------------------------------------------------------------
# 通用小工具
# ---------------------------------------------------------------------------
def _text(value: Any) -> str:
    """None / NaN / ``<NA>`` 安全取字符串并去空白（不得把 nan 写进文件名或抬头）。"""
    if value is None:
        return ""
    try:
        if pd.isna(value):
            return ""
    except (TypeError, ValueError):  # pragma: no cover - 防御性
        pass
    text = str(value).strip()
    return "" if text.lower() in ("nan", "<na>", "none", "nat") else text


def _to_float(value: Any) -> Optional[float]:
    """把值解析为 float；缺失 / 非数值返回 None。"""
    text = _text(value).replace(",", "").replace("，", "")
    if not text or not _NUM_RE.match(text):
        return None
    try:
        return float(text)
    except ValueError:  # pragma: no cover - 防御性
        return None


def _cell_value(value: Any) -> Any:
    """写单元格用的取值：可解析为数值则给 float（两位小数），否则给文本。"""
    number = _to_float(value)
    return round(number, 2) if number is not None else _text(value)


def _safe_float(value: Any) -> Optional[float]:
    """None / NaN 安全转 float（用于 iType 等数值列）。"""
    if value is None:
        return None
    try:
        if pd.isna(value):
            return None
    except (TypeError, ValueError):  # pragma: no cover - 防御性
        pass
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _openpyxl_available() -> bool:
    """探测 ``openpyxl`` 是否可用（决定是否降级 CSV）。"""
    import importlib.util

    return importlib.util.find_spec("openpyxl") is not None


def _item_name(name: str, audit_item: str) -> str:
    """由底稿名还原科目名（``<科目>明细表`` -> ``<科目>``），供 ``region_text`` 定位。"""
    base = _text(name)
    if _DETAIL_SUFFIX in base:
        derived = base.split(_DETAIL_SUFFIX)[0].strip()
        if derived:
            return derived
    return _text(audit_item) or base


class WorkpaperExporter:
    """单张底稿版式化导出器（只读账套，输出仅写 ``out_dir``）。

    用 :meth:`from_ledger` 构建；数据源全部来自只读账套（``LedgerData``）。
    """

    def __init__(self, ledger: Any, *, alias_path: Optional[str | Path] = None) -> None:
        self.ledger = ledger
        self.source = str(getattr(ledger, "source", "") or "")
        self.view = WorkpaperView.from_ledger(ledger, alias_path=alias_path)
        self._rows = self._build_registry()
        self._by_id = {row["id"]: row for row in self._rows}
        self._regions = self._build_regions()
        self._cells = self._build_cells()
        self._externals = self._build_external_map()
        self._settings = self._load_settings()
        self._view_cache: dict[tuple[str, str], tuple[Optional[str], dict]] = {}
        self._used_stems: set[str] = set()
        #: 审计程序 / 审计说明的**惰性缓存**（单张导出 514 次时不重复构建）
        self._programs_cache: Optional[pd.DataFrame] = None
        self._notes_cache: Optional[pd.DataFrame] = None
        #: 最近一次导出是否因 ``openpyxl`` 缺失而降级 CSV（供 ``export_all`` 汇总）
        self.last_fallback: bool = False
        #: 最近一次导出是否为「空壳」（无单元格且无命名区域值），供索引与门禁标注
        self.last_empty: bool = False

    @classmethod
    def from_ledger(cls, ledger: Any, *, alias_path: Optional[str | Path] = None) -> "WorkpaperExporter":
        """从 :class:`~workbench.data.models.LedgerData` 构建导出器。"""
        return cls(ledger, alias_path=alias_path)

    # ------------------------------------------------------------------
    # 构建
    # ------------------------------------------------------------------
    def _build_registry(self) -> list[dict]:
        """底稿注册表 -> ``[{id,name,folder,type,audit_item,index_no}]``（保持账套顺序）。"""
        table = getattr(self.ledger, "workpapers", None)
        rows: list[dict] = []
        if table is None or len(table) == 0:
            return rows
        for _, row in table.iterrows():
            wid = _safe_float(row.get("ID"))
            if wid is None:
                continue
            itype = _safe_float(row.get("iType"))
            rows.append(
                {
                    "id": int(wid),
                    "name": _text(row.get("sName")),
                    "folder": _text(row.get("Folder")),
                    "type": None if itype is None else int(itype),
                    "audit_item": _text(row.get("AuditItem")),
                    "index_no": _text(row.get("IndexNo")),
                }
            )
        return rows

    def _build_regions(self) -> dict[int, dict[str, Any]]:
        """``WorkPaperID -> {区域名: vData}``（保持文件出现顺序）。"""
        table = getattr(self.ledger, "workpaper_data_names", None)
        out: dict[int, dict[str, Any]] = {}
        if table is None or len(table) == 0:
            return out
        for _, row in table.iterrows():
            wid = _safe_float(row.get("WorkPaperID"))
            if wid is None:
                continue
            out.setdefault(int(wid), {})[_text(row.get("RegionName"))] = row.get("vData")
        return out

    def _build_cells(self) -> dict[int, list[dict]]:
        """``WorkPaperID -> [{row,col,tag,value}]``（按行列排序）。"""
        table = getattr(self.ledger, "workpaper_data", None)
        out: dict[int, list[dict]] = {}
        if table is None or len(table) == 0:
            return out
        for _, row in table.iterrows():
            wid = _safe_float(row.get("WorkPaperID"))
            if wid is None:
                continue
            out.setdefault(int(wid), []).append(
                {
                    "row": _safe_float(row.get("Row")),
                    "col": _safe_float(row.get("Col")),
                    "tag": _text(row.get("Tag")),
                    "value": _text(row.get("vData")),
                }
            )
        for rows in out.values():
            rows.sort(key=lambda c: (c["row"] if c["row"] is not None else 0.0,
                                     c["col"] if c["col"] is not None else 0.0))
        return out

    def _build_external_map(self) -> dict[int, list[str]]:
        """读取 ``ExternalTable.jsonl``：``WorkPaperID -> [TableName, ...]``（只读）。"""
        mapping: dict[int, list[str]] = {}
        if not self.source:
            return mapping
        path = Path(self.source) / "ExternalTable.jsonl"
        try:
            if path.is_file():
                with path.open("r", encoding="utf-8") as handle:
                    for line in handle:
                        line = line.strip()
                        if not line:
                            continue
                        rec = json.loads(line)
                        wid, tname = _safe_float(rec.get("WorkpaperID")), _text(rec.get("TableName"))
                        if wid is None or not tname:
                            continue
                        mapping.setdefault(int(wid), []).append(tname)
        except Exception as exc:  # pragma: no cover - 防御性
            logger.warning("[WorkpaperExporter] ExternalTable 读取失败：%s", exc)
        return mapping

    def _load_settings(self) -> dict[str, str]:
        """读取 ``Settings.jsonl``：``SetID -> SetValue``（只读，取被审计单位名等）。"""
        out: dict[str, str] = {}
        if not self.source:
            return out
        path = Path(self.source) / "Settings.jsonl"
        try:
            if path.is_file():
                with path.open("r", encoding="utf-8") as handle:
                    for line in handle:
                        line = line.strip()
                        if not line:
                            continue
                        rec = json.loads(line)
                        key = _text(rec.get("SetID"))
                        if key:
                            out[key] = _text(rec.get("SetValue"))
        except Exception as exc:  # pragma: no cover - 防御性
            logger.warning("[WorkpaperExporter] Settings 读取失败：%s", exc)
        return out

    # ------------------------------------------------------------------
    # 公共：清单
    # ------------------------------------------------------------------
    def list_workpapers(self) -> pd.DataFrame:
        """列出全部底稿（``底稿ID / 底稿名称 / 所属文件夹 / 类型 / 审计事项 / 索引号 / 来源``）。

        注册表（账套 ``Workpaper`` 表）为空时，回落到本地「底稿编制」状态库
        （GUI 同源的 ``WorkpaperEditStore``），``来源`` 列标注 ``注册表``/``本地状态库``；
        两者都为空时返回空表，并在 ``DataFrame.attrs["reason"]`` 写明原因。
        """
        rows = [
            {
                "底稿ID": row["id"],
                "底稿名称": row["name"],
                "所属文件夹": row["folder"],
                "类型": row["type"],
                "审计事项": row["audit_item"],
                "索引号": row["index_no"],
                "来源": "注册表",
            }
            for row in self._rows
        ]
        if rows:
            return pd.DataFrame(rows, columns=list(LIST_COLUMNS))
        local = self._local_state_rows()
        if local:
            return pd.DataFrame(local, columns=list(LIST_COLUMNS))
        frame = pd.DataFrame(columns=list(LIST_COLUMNS))
        frame.attrs["reason"] = "该入口无底稿注册表，且本地状态库为空"
        return frame

    def _local_state_rows(self) -> list[dict]:
        """本地「底稿编制」状态库 → 清单行（与 GUI 使用同一存储与账套指纹）。"""
        try:
            from workbench.engine.workpaper_editor import CELL_EDIT_ROOT, WorkpaperEditStore

            store = WorkpaperEditStore(CELL_EDIT_ROOT, self.source).load()
        except Exception as exc:  # noqa: BLE001 - 状态库不可用时按空处理，不阻断清单
            logger.warning("[WorkpaperExporter] 本地底稿状态库不可用：%s", exc)
            return []
        rows: list[dict] = []
        for idx, edit in sorted(store.edits.items()):
            rows.append({
                "底稿ID": edit.idx,
                "底稿名称": edit.name,
                "所属文件夹": edit.folder,
                "类型": edit.kind,
                "审计事项": "",
                "索引号": edit.idx,
                "来源": "本地状态库",
            })
        return rows

    # ------------------------------------------------------------------
    # 内部：定位与取值
    # ------------------------------------------------------------------
    def _resolve(self, workpaper_id_or_name: Any) -> dict:
        """按 ID / 索引号 / 名称定位底稿；未找到抛 :class:`WorkpaperExportError`。"""
        ref = workpaper_id_or_name
        wid = _safe_float(ref)
        if wid is not None:
            row = self._by_id.get(int(wid))
            if row is not None:
                return row
        name = _text(ref)
        for row in self._rows:
            if row["name"] == name:
                return row
        # 现场常用索引号定位（如 4206-2）：与名称同优先级，避免只能翻 ID
        if name:
            for row in self._rows:
                if _text(row.get("index_no")) == name:
                    return row
        raise WorkpaperExportError(f"未找到底稿：{ref!r}（既非有效 ID / 索引号，也无同名底稿）")

    def _view_text(self, item: str, region: str) -> tuple[Optional[str], dict]:
        """带缓存的 :meth:`WorkpaperView.region_text` 调用。"""
        key = (item, region)
        if key not in self._view_cache:
            self._view_cache[key] = self.view.region_text(item, region)
        return self._view_cache[key]

    def _prov_note(self, prov: dict) -> str:
        """由 provenance 生成简短备注（疑似不一致时提示人工确认）。"""
        note = _text(prov.get("note"))
        return note

    def _read_region(self, wp: dict, region: str) -> tuple[str, str, str]:
        """取本底稿某命名区域的值，返回 ``(值文本, 取值来源, 备注)``。

        优先 :meth:`WorkpaperView.region_text` 且要求 provenance 的 ``wpid`` 等于本底稿 ID；
        否则回退直读本底稿自身命名区域表（权威）。区域不存在 -> ``("", "", MISS_LABEL)``。
        """
        item = _item_name(wp["name"], wp["audit_item"])
        if item:
            text, prov = self._view_text(item, region)
            if text is not None and prov.get("wpid") == wp["id"]:
                return text, f"WorkpaperView.region_text('{item}','{region}')", self._prov_note(prov)
        own = self._regions.get(wp["id"], {})
        if region in own:
            raw = own[region]
            text = _text(raw)
            source = f"本底稿命名区域 {region}"
            return (text, source, "") if text else (text, source, "区域存在但为空")
        return "", "", MISS_LABEL

    def _header_rows(self, wp: dict) -> list[tuple[str, str, str]]:
        """构建抬头区行 ``[(标签, 值, 备注)]``（缺区域留空 + 备注「未取到」）。"""
        unit = self._settings.get("AuditUnitName", "")
        rows: list[tuple[str, str, str]] = [
            ("被审计单位", unit, "" if unit else MISS_LABEL),
            ("底稿名称", wp["name"], "" if wp["name"] else MISS_LABEL),
            ("底稿ID", str(wp["id"]), ""),
            ("审计事项", wp["audit_item"], ""),
            ("文件夹", wp["folder"], ""),
        ]
        for label, regions in HEADER_FIELDS:
            value, _source, note = ("", "", MISS_LABEL)
            for region in regions:
                value, _source, note = self._read_region(wp, region)
                if value:
                    break
            # W-2：命名区域缺失时回退注册表，避免「有 IndexNo 却显示未取到」
            if not value and label == "索引号" and wp.get("index_no"):
                value, note = str(wp["index_no"]), "取注册表 IndexNo（底稿无 SYH 区域）"
            rows.append((label, value, note))
        return rows

    def _program_rows(self, wp: dict) -> list[list[Any]]:
        """该底稿所属**审计项目**下的全部审计程序（``CheckListAudit`` → ``CheckListItem``）。

        底稿自身常无 ``IndexNo``，故按**审计项目**匹配（与 ``check_programs`` 同口径）；
        源数据无 ``CheckListItem`` 时返回空（不伪造）。
        """
        audit_item = _text(wp.get("audit_item"))
        if not audit_item:
            return []
        if self._programs_cache is None:
            from workbench.engine import workpaper_report as wr

            self._programs_cache = wr.build_program_sheet(self.ledger)
        frame = self._programs_cache
        if frame is None or len(frame) == 0 or "审计项目" not in frame.columns:
            return []
        subset = frame[frame["审计项目"].astype(str) == audit_item]
        if len(subset) == 0:
            return []
        columns = [c for c in PROGRAM_SHEET_COLUMNS if c in subset.columns]
        return subset[columns].values.tolist()

    def _note_rows(self, wp: dict) -> list[list[Any]]:
        """该底稿对应的**审计说明模板**（``AuditNote``：审计项目或科目名匹配）。"""
        audit_item = _text(wp.get("audit_item"))
        name = _text(wp.get("name"))
        if self._notes_cache is None:
            from workbench.engine import workpaper_report as wr

            self._notes_cache = wr.build_audit_note_sheet(self.ledger)
        frame = self._notes_cache
        if frame is None or len(frame) == 0 or "审计项目" not in frame.columns:
            return []
        mask = pd.Series(False, index=frame.index)
        if audit_item:
            mask = mask | (frame["审计项目"].astype(str) == audit_item)
        if "科目" in frame.columns and name:
            mask = mask | (frame["科目"].astype(str) == name)
        subset = frame[mask]
        if len(subset) == 0:
            return []
        columns = [c for c in NOTE_SHEET_COLUMNS if c in subset.columns]
        return subset[columns].values.tolist()

    def _region_rows(self, wp: dict) -> list[tuple[str, str, str, str]]:
        """构建数据区的命名区域值表 ``[(区域名, 值, 取值来源, 备注)]``。"""
        own = self._regions.get(wp["id"], {})
        rows: list[tuple[str, str, str, str]] = []
        for region, raw in own.items():
            value = _text(raw)
            note = "" if value else "区域存在但为空"
            rows.append((region, value, "本底稿命名区域", note))
        if not rows:
            rows.append(("(无命名区域)", "", "", f"{MISS_LABEL}：该底稿无命名区域数据"))
        return rows

    def _cell_rows(self, wp: dict) -> list[tuple[Any, Any, str, str]]:
        """该底稿的单元格数据行（``WorkPaperData``）。"""
        out: list[tuple[Any, Any, str, str]] = []
        for cell in self._cells.get(wp["id"], []):
            out.append(
                (
                    None if cell["row"] is None else int(cell["row"]),
                    None if cell["col"] is None else int(cell["col"]),
                    cell["tag"],
                    cell["value"],
                )
            )
        return out

    def _external_tables(self, wp: dict) -> list[tuple[str, list[str], list[list[Any]]]]:
        """该底稿的 K_ 外部表：``[(表名, 列名, 数据行)]``（源文件缺失则记状态行）。"""
        out: list[tuple[str, list[str], list[list[Any]]]] = []
        for tname in self._externals.get(wp["id"], []):
            filename = f"K_{wp['id']}_{tname}.jsonl"
            records = self._read_k_file(filename)
            if not records:
                out.append((tname, ["状态"], [[f"外部表文件缺失或为空：{filename}"]]))
                continue
            columns: list[str] = []
            for rec in records:
                for key in rec:
                    if key not in columns:
                        columns.append(key)
            rows = [[_text(rec.get(col)) for col in columns] for rec in records]
            out.append((tname, columns, rows))
        return out

    def _read_k_file(self, filename: str) -> list[dict]:
        """只读读取账套目录下的 ``K_*`` 外部表 JSONL。"""
        if not self.source:
            return []
        path = Path(self.source) / filename
        rows: list[dict] = []
        try:
            if path.is_file():
                with path.open("r", encoding="utf-8") as handle:
                    for line in handle:
                        line = line.strip()
                        if line:
                            rows.append(json.loads(line))
        except Exception as exc:  # pragma: no cover - 防御性
            logger.warning("[WorkpaperExporter] 读取 %s 失败：%s", filename, exc)
        return rows

    # ------------------------------------------------------------------
    # 公共：导出单张
    # ------------------------------------------------------------------
    def _unique_stem(self, wp: dict) -> str:
        """生成本次导出内唯一的文件名 stem（复刻 eCPA「索引号 + 底稿名」风格）。"""
        prefix = wp["index_no"] or f"WP{wp['id']}"
        base = safe_filename(f"{prefix} {wp['name']}".strip(), fallback=f"WP{wp['id']}")
        stem = base
        if stem in self._used_stems:
            stem = f"{base} (ID{wp['id']})"
        counter = 2
        while stem in self._used_stems:
            stem = f"{base} (ID{wp['id']}-{counter})"
            counter += 1
        self._used_stems.add(stem)
        return stem

    def export_one(self, workpaper_id_or_name: Any, out_dir: str | Path, *, fmt: str = "xlsx") -> Path:
        """导出**单张**底稿为一个表格文件，返回文件路径。

        - ``workpaper_id_or_name``：底稿 ID（int/数字串）或底稿名称。
        - ``fmt``：``"xlsx"``（默认，需 openpyxl）或 ``"csv"``；``openpyxl`` 缺失时
          ``"xlsx"`` 自动降级为 ``csv`` 并置 :attr:`last_fallback` = ``True``。
        - 输出目录不存在时自动创建；只写 ``out_dir``，源数据只读。
        """
        if fmt not in ("xlsx", "csv"):
            raise WorkpaperExportError(f"不支持的导出格式：{fmt!r}（仅支持 'xlsx' / 'csv'）")
        wp = self._resolve(workpaper_id_or_name)
        out = Path(out_dir)
        out.mkdir(parents=True, exist_ok=True)

        use_xlsx = fmt == "xlsx" and _openpyxl_available()
        self.last_fallback = fmt == "xlsx" and not use_xlsx
        if self.last_fallback:
            logger.warning("[WorkpaperExporter] openpyxl 不可用，底稿导出降级为 CSV")

        stem = self._unique_stem(wp)
        path = out / f"{stem}{'.xlsx' if use_xlsx else '.csv'}"
        header_rows = self._header_rows(wp)
        region_rows = self._region_rows(wp)
        cell_rows = self._cell_rows(wp)
        externals = self._external_tables(wp)
        programs = self._program_rows(wp)
        notes = self._note_rows(wp)
        # W-3：无单元格、且命名区域全空 = 空壳（尚未编制），导出件首行显式标注
        self.last_empty = not cell_rows and not any(
            value for _region, value, _source, _note in region_rows)

        try:
            if use_xlsx:
                self._write_xlsx(path, wp, header_rows, region_rows, cell_rows, externals,
                                 programs, notes, empty=self.last_empty)
            else:
                self._write_csv(path, wp, header_rows, region_rows, cell_rows, externals,
                                programs, notes, empty=self.last_empty)
        except Exception as exc:
            raise WorkpaperExportError(f"底稿 {wp['id']} {wp['name']} 导出失败：{exc}") from exc
        return path

    # ------------------------------------------------------------------
    # 落盘实现
    # ------------------------------------------------------------------
    def _write_xlsx(
        self,
        path: Path,
        wp: dict,
        header_rows: list[tuple[str, str, str]],
        region_rows: list[tuple[str, str, str, str]],
        cell_rows: list[tuple[Any, Any, str, str]],
        externals: list[tuple[str, list[str], list[list[Any]]]],
        programs: Optional[list[list[Any]]] = None,
        notes: Optional[list[list[Any]]] = None,
        *,
        empty: bool = False,
    ) -> None:
        """用 openpyxl 写单张底稿（抬头区 + 命名区域表 + 附加 Sheet），带加粗/右对齐/冻结。"""
        from openpyxl import Workbook
        from openpyxl.styles import Alignment, Font

        bold = Font(bold=True)
        right = Alignment(horizontal="right")

        wb = Workbook()
        ws = wb.active
        ws.title = _sheet_title(wp["name"] or f"WP{wp['id']}")

        row_idx = 1
        if empty:
            ws.cell(row=1, column=1,
                    value=EMPTY_SHELL_NOTE).font = bold
            row_idx = 2
        for label, value, note in header_rows:
            ws.cell(row=row_idx, column=1, value=label).font = bold
            ws.cell(row=row_idx, column=2, value=_cell_value(value))
            ws.cell(row=row_idx, column=3, value=note)
            row_idx += 1

        row_idx += 1  # 空行分隔抬头区与数据区
        data_header_row = row_idx
        for col, name in enumerate(REGION_TABLE_COLUMNS, start=1):
            ws.cell(row=data_header_row, column=col, value=name).font = bold
        row_idx += 1
        for region, value, source, note in region_rows:
            ws.cell(row=row_idx, column=1, value=region)
            cell = ws.cell(row=row_idx, column=2, value=_cell_value(value))
            if isinstance(cell.value, (int, float)):
                cell.alignment = right
                cell.number_format = "#,##0.00"
            ws.cell(row=row_idx, column=3, value=source)
            ws.cell(row=row_idx, column=4, value=note)
            row_idx += 1
        ws.freeze_panes = f"A{data_header_row + 1}"
        ws.column_dimensions["A"].width = 18
        ws.column_dimensions["B"].width = 20
        ws.column_dimensions["C"].width = 34
        ws.column_dimensions["D"].width = 40

        if cell_rows:
            self._append_grid_sheet(wb, "单元格数据", list(CELL_TABLE_COLUMNS), [list(r) for r in cell_rows])
        for tname, columns, rows in externals:
            self._append_grid_sheet(wb, f"外部表_{tname}", columns, rows)
        if programs:
            self._append_grid_sheet(wb, "审计程序", list(PROGRAM_SHEET_COLUMNS), programs)
        if notes:
            self._append_grid_sheet(wb, "审计说明", list(NOTE_SHEET_COLUMNS), notes)

        wb.save(path)

    @staticmethod
    def _append_grid_sheet(wb: Any, title: str, columns: list[str], rows: list[list[Any]]) -> None:
        """追加一个表格式 Sheet（首行加粗、冻结首行）。"""
        from openpyxl.styles import Alignment, Font

        ws = wb.create_sheet(title=_sheet_title(title, used=wb.sheetnames))
        ws.append(list(columns))
        for cell in ws[1]:
            cell.font = Font(bold=True)
        for row in rows:
            ws.append(row)
        ws.freeze_panes = "A2"
        # 金额右对齐（数值单元格）
        for row in ws.iter_rows(min_row=2):
            for cell in row:
                if isinstance(cell.value, (int, float)):
                    cell.alignment = Alignment(horizontal="right")
                    cell.number_format = "#,##0.00"

    def _write_csv(
        self,
        path: Path,
        wp: dict,
        header_rows: list[tuple[str, str, str]],
        region_rows: list[tuple[str, str, str, str]],
        cell_rows: list[tuple[Any, Any, str, str]],
        externals: list[tuple[str, list[str], list[list[Any]]]],
        programs: Optional[list[list[Any]]] = None,
        notes: Optional[list[list[Any]]] = None,
        *,
        empty: bool = False,
    ) -> None:
        """openpyxl 不可用时的降级落盘：单 CSV（抬头区 + 数据区 + 附加段）。"""
        with path.open("w", encoding="utf-8-sig", newline="") as handle:
            writer = csv.writer(handle)
            writer.writerow([f"# 底稿 {wp['id']} {wp['name']}"])
            if empty:
                writer.writerow([EMPTY_SHELL_NOTE])
            for label, value, note in header_rows:
                writer.writerow([label, value, note])
            writer.writerow([])
            writer.writerow(list(REGION_TABLE_COLUMNS))
            for region, value, source, note in region_rows:
                writer.writerow([region, value, source, note])
            if cell_rows:
                writer.writerow([])
                writer.writerow(["# 单元格数据", *CELL_TABLE_COLUMNS])
                for cell in cell_rows:
                    writer.writerow([""] + list(cell))
            for tname, columns, rows in externals:
                writer.writerow([])
                writer.writerow([f"# 外部表 {tname}", *columns])
                for row in rows:
                    writer.writerow([""] + list(row))
            if programs:
                writer.writerow([])
                writer.writerow(["# 审计程序", *PROGRAM_SHEET_COLUMNS])
                for row in programs:
                    writer.writerow([""] + list(row))
            if notes:
                writer.writerow([])
                writer.writerow(["# 审计说明", *NOTE_SHEET_COLUMNS])
                for row in notes:
                    writer.writerow([""] + list(row))

    # ------------------------------------------------------------------
    # 公共：批量导出
    # ------------------------------------------------------------------
    def _export_all_with_manifest(
        self,
        out: Path,
        *,
        fmt: str,
        limit: Optional[int],
        index: bool,
        manifest: dict,
    ) -> dict:
        """先导出到 ``out/.staging-<uuid>``，一致性校验通过后再原子移入 ``out``。

        校验（主体 / 文件存在 / 指标数值与符号）失败时清理 staging 并抛
        :class:`WorkpaperExportError`，``out`` 中不留下任何导出文件。
        """
        entity = manifest.get("entity")
        if not entity:
            raise WorkpaperExportError("交付物一致性校验失败：主体名称不一致（manifest 缺少 entity）")
        metrics = dict(manifest.get("metrics") or {})
        produced: dict[str, Any] = {}

        def producer(staging: Path) -> dict:
            produced["result"] = self.export_all(
                staging, fmt=fmt, limit=limit, index=index)
            produced["staging"] = staging
            relatives = sorted(
                path.relative_to(staging).as_posix()
                for path in staging.rglob("*") if path.is_file()
            )
            produced["relatives"] = relatives
            documents = [
                {"path": str(staging / relative), "entity": entity, "metrics": metrics}
                for relative in relatives
            ]
            documents.extend(manifest.get("documents") or [])
            return {"documents": documents, "expected_entity": entity}

        try:
            stage_and_commit(out, producer, expected_entity=entity)
        except DeliverableError as exc:
            raise WorkpaperExportError(f"交付物一致性校验失败：{exc}") from exc

        result = produced["result"]

        def rebase(path_text: str) -> str:
            path = Path(path_text)
            try:
                return str(out / path.relative_to(produced["staging"]))
            except ValueError:
                return path_text

        return {
            **result,
            "out_dir": str(out),
            "index_file": (None if result["index_file"] is None
                           else rebase(result["index_file"])),
            "analytics": [rebase(path) for path in result["analytics"]],
            "manifest": build_manifest(
                snapshot_id=str(manifest.get("snapshot_id") or ""),
                rule_pack_version=str(manifest.get("rule_pack_version") or ""),
                entity=entity,
                period_from=str(manifest.get("period_from") or ""),
                period_to=str(manifest.get("period_to") or ""),
                documents=[
                    {"path": str(out / relative), "entity": entity, "metrics": metrics}
                    for relative in produced["relatives"]
                ],
                metrics=metrics,
            ),
        }

    def export_all(
        self,
        out_dir: str | Path,
        *,
        fmt: str = "xlsx",
        limit: Optional[int] = None,
        index: bool = True,
        manifest: dict | None = None,
    ) -> dict:
        """批量导出全部（或前 ``limit`` 张）底稿，可选生成总索引表。

        返回::

            {
              "exported": int,          # 成功导出张数
              "skipped": int,           # 未导出张数（失败/无法导出）
              "errors": [str, ...],     # 失败原因
              "index_file": str | None, # 总索引表路径
              "out_dir": str, "fmt": str, "fallback": bool,
            }

        ``index=True`` 时额外写「底稿索引」表：底稿清单 + 导出文件相对路径。
        **全量导出**（``limit is None``）另写汇总分析表（损益月度 / 审计程序 / 审计说明 /
        规则↔底稿归属），路径见返回值的 ``analytics``；抽样导出不写，避免全局表误导。

        ``manifest`` 提供时（含 ``entity`` 与 ``metrics``）：先导出到
        ``out_dir/.staging-<uuid>``，用 :func:`validate_deliverables` 校验全部导出文件，
        通过后再原子移入 ``out_dir``，返回值追加 ``"manifest"``（含 ``hash``）；
        校验失败抛 :class:`WorkpaperExportError` 且不在 ``out_dir`` 留下导出文件。
        """
        if fmt not in ("xlsx", "csv"):
            raise WorkpaperExportError(f"不支持的导出格式：{fmt!r}（仅支持 'xlsx' / 'csv'）")
        out = Path(out_dir)
        if manifest is not None:
            return self._export_all_with_manifest(
                out, fmt=fmt, limit=limit, index=index, manifest=manifest)
        out.mkdir(parents=True, exist_ok=True)
        self._used_stems = set()

        rows = self._rows
        if limit is not None:
            rows = rows[: max(0, int(limit))]

        exported = 0
        skipped = 0
        empty_count = 0
        errors: list[str] = []
        index_rows: list[dict] = []
        fallback = False

        for wp in rows:
            try:
                path = self.export_one(wp["id"], out, fmt=fmt)
                fallback = fallback or self.last_fallback
                exported += 1
                if self.last_empty:
                    empty_count += 1
                index_rows.append(
                    {
                        "底稿ID": wp["id"],
                        "底稿名称": wp["name"],
                        "所属文件夹": wp["folder"],
                        "类型": wp["type"],
                        "导出文件": path.relative_to(out).as_posix(),
                        "状态": "空表" if self.last_empty else "已导出",
                        "备注": EMPTY_SHELL_NOTE if self.last_empty else "",
                    }
                )
            except Exception as exc:  # noqa: BLE001 - 逐张容错，不让单张失败中断批量
                skipped += 1
                message = f"{wp['id']} {wp['name']}: {exc}"
                errors.append(message)
                index_rows.append(
                    {
                        "底稿ID": wp["id"],
                        "底稿名称": wp["name"],
                        "所属文件夹": wp["folder"],
                        "类型": wp["type"],
                        "导出文件": "",
                        "状态": "失败",
                        "备注": str(exc),
                    }
                )

        index_file: Optional[Path] = None
        if index:
            frame = pd.DataFrame(index_rows, columns=list(INDEX_COLUMNS))
            ext = "xlsx" if (fmt == "xlsx" and _openpyxl_available()) else "csv"
            index_file = out / f"底稿索引.{ext}"
            if ext == "xlsx":
                frame.to_excel(index_file, index=False)
            else:
                frame.to_csv(index_file, index=False, encoding="utf-8-sig")

        # 全量导出才写全局汇总表（抽样导出写全局表会误导）
        analytics: list[str] = []
        if limit is None:
            analytics = self.export_analytics(out, fmt=fmt)

        return {
            "exported": exported,
            "skipped": skipped,
            "empty": empty_count,
            "errors": errors,
            "index_file": None if index_file is None else str(index_file),
            "analytics": analytics,
            "out_dir": str(out),
            "fmt": fmt,
            "fallback": fallback,
        }

    # ------------------------------------------------------------------
    # 公共：转调既有能力（不重复实现）
    # ------------------------------------------------------------------
    #: 全量导出时附带的汇总分析表：文件名 → ``workpaper_report`` 构建函数名
    ANALYTIC_SHEETS: tuple[tuple[str, str], ...] = (
        ("损益月度发生额", "build_profit_monthly_sheet"),
        ("损益月度趋势", "build_profit_trend_sheet"),
        ("审计程序表", "build_program_sheet"),
        ("审计说明模板", "build_audit_note_sheet"),
        ("规则底稿归属", "build_rule_workpaper_sheet"),
    )

    def export_analytics(self, out_dir: str | Path, *, fmt: str = "xlsx") -> list[str]:
        """落盘**汇总分析表**（损益月度 / 损益趋势 / 审计程序 / 审计说明 / 规则↔底稿归属）。

        转调 ``workpaper_report`` 的同名构建函数（单一实现）；**空表不落盘**。
        另写附注风格 ``损益月度趋势.md``（与矩阵同源）。返回已写入文件路径列表。
        """
        from workbench.engine import workpaper_report

        out = Path(out_dir)
        out.mkdir(parents=True, exist_ok=True)
        use_xlsx = fmt == "xlsx" and _openpyxl_available()
        paths: list[str] = []
        for name, builder in self.ANALYTIC_SHEETS:
            frame = getattr(workpaper_report, builder)(self.ledger)
            if frame is None or len(frame) == 0:
                continue
            path = out / f"{name}.{'xlsx' if use_xlsx else 'csv'}"
            if use_xlsx:
                frame.to_excel(path, index=False)
            else:
                frame.to_csv(path, index=False, encoding="utf-8-sig")
            paths.append(str(path))

        # 附注风格 Markdown（损益月度趋势）：与矩阵同源，空数据不落盘
        markdown = workpaper_report.render_profit_trend_markdown(self.ledger)
        if markdown:
            md_path = out / "损益月度趋势.md"
            md_path.write_text(markdown, encoding="utf-8")
            paths.append(str(md_path))
        return paths

    def export_recon_checklist(self, out_dir: str | Path, *, fmt: str = "xlsx") -> Optional[Path]:
        """勾稽核查清单落盘——**转调** ``workpaper_report.build_recon_checklist``。

        清单为空（无任务）时不落盘并返回 ``None``（与既有模块"空表不写文件"策略一致）。
        """
        from workbench.engine import workpaper_report

        out = Path(out_dir)
        out.mkdir(parents=True, exist_ok=True)
        frame = workpaper_report.build_recon_checklist(self.ledger)
        if frame is None or len(frame) == 0:
            return None
        use_xlsx = fmt == "xlsx" and _openpyxl_available()
        path = out / f"核查清单.{'xlsx' if use_xlsx else 'csv'}"
        if use_xlsx:
            frame.to_excel(path, index=False)
        else:
            frame.to_csv(path, index=False, encoding="utf-8-sig")
        return path

    def export_tb(self, out_dir: str | Path, *, fmt: str = "xlsx") -> dict:
        """试算表落盘——**转调** ``tb_report.export_tb``（不重复实现）。"""
        from workbench.engine import tb_report

        return tb_report.export_tb(self.ledger, out_dir, formats=(fmt,))


def _sheet_title(name: str, used: Optional[list[str]] = None) -> str:
    """生成合法的 Excel Sheet 名（<=31 字符、去非法字符、唯一）。"""
    base = safe_filename(name, limit=31, fallback="Sheet")
    if not used or base not in used:
        return base
    counter = 2
    while True:
        suffix = f"_{counter}"
        candidate = f"{base[: 31 - len(suffix)]}{suffix}"
        if candidate not in used:
            return candidate
        counter += 1
