# -*- coding: utf-8 -*-
"""底稿自动生成与输出（补齐 ``workpaper`` 节点的"可交付底稿文件"能力）。

背景
----
既有 ``graph/nodes/workpaper.py`` 只产出"底稿数据集**摘要**"（5 个页签的 JSON），
**不生成可交付的底稿文件**。本模块补齐该能力：从只读账套（``LedgerData``）派生
可直接使用/归档的底稿数据表，并支持落盘导出。

公开契约（不 import ``tb_report``，报表数一律从 ``TrialBalance`` / ``LedgerView`` 自取）
--------------------------------------------------------------------------
- :func:`build_audit_summary_sheet`  审定表（报表项目级）
- :func:`build_detail_sheets`        明细表（按底稿分组，``{底稿名: DataFrame}``）
- :func:`build_workpaper_index`      底稿索引
- :func:`build_recon_checklist`      勾稽异常/核查清单（复用 ``ReconEngine`` + ``generate_tasks``）
- :func:`export_workpapers`          落盘导出（csv / xlsx），返回产物清单

取数与保真原则
--------------
- **明细表取值一律经** :meth:`WorkpaperView.region_value`：命中返回数值并保留 provenance
  （``来源底稿``/``来源底稿ID``/``命中``/``疑似``/``说明``），**未命中给 None，绝不臆造 0**；
  区域值需**确实落在该底稿**（``provenance.wpid == 本底稿ID``）才计入取值。
- 审定表字段**缺失即留空**（如 ``IndexNo`` 缺省为空白；``AuditItemName`` 为空即空），不填充默认值。
- 无 ``TrialBalance`` 的入口（如 ``.ecpa`` 查证账套）：审定表返回**空表**，原因写入
  ``DataFrame.attrs['reason']``；底稿索引/明细表按该入口实际可得性产出，不报错。

空表落盘策略（本模块显式选择）
------------------------------
**空表不写文件**（避免磁盘上出现"看似有效"的空 CSV 误导使用者）；代之以在
:func:`export_workpapers` 返回清单中记录 ``written=False`` + ``reason``。
"""

from __future__ import annotations

import json
import logging
import os
import re
import weakref
from pathlib import Path
from typing import Any, Optional

import pandas as pd

from workbench.engine.exl_index import get_exl_index
from workbench.engine.data_quality import spread_adjustment
from workbench.engine.recon.executor import ReconEngine
from workbench.engine.recon.reporter import generate_tasks
from workbench.engine.workpaper import WorkpaperView
from workbench.engine.workpaper_cells import editable_cells
from workbench.engine.workpaper_definitions import definition_for, load_alias
from workbench.engine.workpaper_editor import (
    CELL_EDIT_ROOT,
    CellEditStore,
    account_fingerprint,
)

logger = logging.getLogger(__name__)

__all__ = [
    "build_audit_summary_sheet",
    "build_detail_sheets",
    "build_workpaper_index",
    "build_workpaper_sheet",
    "build_workpaper_coverage",
    "workpaper_exists",
    "build_recon_checklist",
    "build_profit_monthly_sheet",
    "build_profit_trend_sheet",
    "render_profit_trend_markdown",
    "build_program_sheet",
    "build_audit_note_sheet",
    "build_rule_workpaper_sheet",
    "export_workpapers",
    "AUDIT_SUMMARY_COLUMNS",
    "DETAIL_SHEET_COLUMNS",
    "WORKPAPER_INDEX_COLUMNS",
    "RECON_CHECKLIST_COLUMNS",
]

# 审定表列（报表项目级）
AUDIT_SUMMARY_COLUMNS: tuple[str, ...] = (
    "索引号", "报表项目", "审计事项",
    "期初未审", "期末未审", "调整借方", "调整贷方", "期末审定", "方向",
)

# 明细表列（按底稿；区域级）
DETAIL_SHEET_COLUMNS: tuple[str, ...] = (
    "索引号", "区域", "取值", "来源底稿", "来源底稿ID", "命中", "疑似", "说明",
)

# 底稿索引列（编制人/编制日期列于末尾，既有列顺序不变）
WORKPAPER_INDEX_COLUMNS: tuple[str, ...] = (
    "底稿ID", "底稿名称", "审计事项", "文件夹", "索引号", "复核人", "复核日期", "是否内置",
    "编制人", "编制日期",
    "工作底稿类别", "工作底稿类别序号", "二级分类", "分类依据",
)

# 勾稽核查清单列
RECON_CHECKLIST_COLUMNS: tuple[str, ...] = (
    "rule_id", "名称", "级别", "严重度", "期望", "实际", "差额", "on_fail", "证据", "状态",
    "归属底稿",
)

# 文件名非法字符（Windows）
_ILLEGAL_FILENAME_RE = re.compile(r'[\\/:*?"<>|]')

# 明细表区域名后缀（用于还原科目名以驱动 region_value 的精确匹配）
_DETAIL_SUFFIX = "明细表"


# ---------------------------------------------------------------------------
# 取值/清洗小工具
# ---------------------------------------------------------------------------
def _text(value: Any) -> str:
    """None/NaN 安全取字符串并去空白。"""
    if value is None:
        return ""
    try:
        if pd.isna(value):
            return ""
    except (TypeError, ValueError):  # pragma: no cover - 防御性
        pass
    return str(value).strip()


def _num(value: Any) -> Optional[float]:
    """把单元格值转 float；None / NaN / 非数值一律返回 None（留空，不臆造 0）。"""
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


def _is_numeric_raw(value: Any) -> bool:
    """判断底稿区域原值是否为数值（供明细表筛选"金额类区域"）。"""
    text = _text(value).replace(",", "").replace("，", "")
    if not text or text in {"-", "—"}:
        return False
    try:
        float(text)
        return True
    except ValueError:
        return False


def _detail_item(name: str, audit_item: str) -> str:
    """由底稿名还原科目名，使 ``region_value`` 的精确匹配精确落到该底稿。

    ``<科目>明细表`` -> ``<科目>``；无"明细表"后缀时退回 ``AuditItem``（再不行用底稿名）。
    """
    base = _text(name)
    if _DETAIL_SUFFIX in base:
        derived = base.split(_DETAIL_SUFFIX)[0].strip()
        if derived:
            return derived
    audit = _text(audit_item)
    return audit or base


# ---------------------------------------------------------------------------
# 1. 审定表
# ---------------------------------------------------------------------------
def _eval_ref_delta(expr: Any, values: dict[int, float]) -> float:
    """求值 ``TrialBalance.Formula`` 在**增量**上的结果（只支持 ``#n`` / ``sum(#a:#b)`` 与加减）。

    ``#n`` 指同一 ``TypeID`` 段内的 ``iPosition``（1 基，段标题占 1），与 eCPA 试算表一致。
    """
    text = str(expr or "").strip()
    if not text.startswith("="):
        return 0.0
    total, sign, i = 0.0, 1.0, 1
    while i < len(text):
        ch = text[i]
        if ch in "+-":
            sign = 1.0 if ch == "+" else -1.0
            i += 1
            continue
        if text.startswith("sum(", i):
            end = text.find(")", i)
            if end < 0:
                return total
            parts = text[i + 4:end].split(":")
            if len(parts) != 2:
                return total
            try:
                start = int(parts[0].strip().lstrip("#"))
                stop = int(parts[1].strip().lstrip("#"))
            except ValueError:
                return total
            total += sign * sum(values.get(n, 0.0) for n in range(start, stop + 1))
            i, sign = end + 1, 1.0
            continue
        if ch == "#":
            j = i + 1
            while j < len(text) and text[j].isdigit():
                j += 1
            total += sign * values.get(int(text[i + 1:j] or 0), 0.0)
            i, sign = j, 1.0
            continue
        i += 1
    return total


def _with_edit_deltas(table: pd.DataFrame,
                      deltas: dict[str, dict[str, float]]) -> pd.DataFrame:
    """把人工改单的增量叠加到试算表：明细行按方向取号，小计行按公式重算。"""
    if not deltas or table is None or table.empty or "Item" not in table.columns:
        return table
    out = table.copy()
    for column in ("AdjustJF", "AdjustDF", "QMAdjusted"):
        if column in out.columns:
            out[column] = pd.to_numeric(out[column], errors="coerce")

    has_formula = "Formula" in out.columns
    has_pos = "iPosition" in out.columns
    sections: dict[Any, dict[int, tuple[float, float, float]]] = {}
    computed: list[tuple[Any, tuple[float, float, float]]] = []
    for index, row in out.iterrows():
        item = _text(row.get("Item"))
        delta = deltas.get(item) or deltas.get(item.strip()) or {}
        direction = _text(row.get("Direction"))
        section = row.get("TypeID") if "TypeID" in out.columns else 0
        position = int(_num(row.get("iPosition")) or 0) if has_pos else 0
        formula = _text(row.get("Formula")) if has_formula else ""
        bucket = sections.setdefault(section, {})
        if formula:
            djf = _eval_ref_delta(formula, {p: v[0] for p, v in bucket.items()})
            ddf = _eval_ref_delta(formula, {p: v[1] for p, v in bucket.items()})
            dqm = _eval_ref_delta(formula, {p: v[2] for p, v in bucket.items()})
        else:
            djf = float(delta.get("jf") or 0.0)
            ddf = float(delta.get("df") or 0.0)
            if direction == "贷方":
                dqm = ddf - djf
            elif direction == "借方":
                dqm = djf - ddf
            else:
                dqm = 0.0
        if has_pos:
            bucket[position] = (djf, ddf, dqm)
        computed.append((index, (djf, ddf, dqm)))

    for index, (djf, ddf, dqm) in computed:
        for column, delta in (("AdjustJF", djf), ("AdjustDF", ddf), ("QMAdjusted", dqm)):
            if abs(delta) < 1e-9 or column not in out.columns:
                continue
            base = out.at[index, column]
            if pd.isna(base):
                base = 0.0
            out.at[index, column] = round(float(base) + delta, 2)
    return out


def build_audit_summary_sheet(ledger: Any,
                              deltas: Optional[dict[str, dict[str, float]]] = None,
                              system: Optional[str] = None) -> pd.DataFrame:
    """审定表（报表项目级）：``TrialBalance`` 逐行 -> 期初/期末（未审/审定）+ 调整。

    列：``索引号 / 报表项目 / 审计事项 / 期初未审 / 期末未审 / 调整借方 / 调整贷方 / 期末审定 / 方向``。

    - 数据取自 ``TrialBalance``（``Item``/``QC``/``QM``/``AdjustJF``/``AdjustDF``/
      ``QMAdjusted``/``AuditItemName``/``Direction``/``IndexNo``）。
    - **无 TrialBalance 的入口**（缺失或 0 行）返回空表，原因写入 ``df.attrs['reason']``，
      ``df.attrs['available']=False``。
    - 缺失字段留空（不填默认值、不臆造 0）。
    - ``deltas``：人工修改调整分录后的**报表项目级增量**（见
      :func:`workbench.adjustment_overlay.edit_deltas`）。底稿库只读、不能回写，
      这里把增量叠加上去（含小计行按公式重算），使底稿审定表与「调整与审定」同口径。
    - ``system``：仅在无 ``TrialBalance`` 走报表模板合成时用——透传给
      :func:`synthetic_trial_balance` 的会计制度名或模板文件路径（缺省自动识别）。
    """
    table = getattr(ledger, "trial_balance", None)
    synthetic_note = ""
    if table is None or len(table) == 0:
        # 纯账套入口（.ecpa / 国标文本 / 紧凑 JSONL）无 TrialBalance：改用声明式报表
        # 模板合成报表项目级口径，避免"审定表整条链无数据"。合成口径的边界写进 attrs，
        # 由调用方（底稿生成、重要性、界面）转述，不伪装成账套自带审定口径。
        from workbench.engine.tb_report import synthetic_trial_balance

        table = synthetic_trial_balance(ledger, system=system)
        if table is None or len(table) == 0:
            empty = pd.DataFrame(columns=list(AUDIT_SUMMARY_COLUMNS))
            empty.attrs["available"] = False
            empty.attrs["reason"] = (
                "TrialBalance 数据源缺失或为空，且报表模板合成亦无结果（模板缺失/科目体系不匹配）；"
                "审定表无数据"
            )
            empty.attrs["synthetic"] = False
            return empty
        synthetic_note = str(table.attrs.get("note") or "")
        _ = synthetic_note

    table = _with_edit_deltas(table, deltas or {})

    rows: list[dict] = []
    for _, row in table.iterrows():
        rows.append(
            {
                "索引号": _text(row.get("IndexNo")),
                "报表项目": _text(row.get("Item")),
                "审计事项": _text(row.get("AuditItemName")),
                "期初未审": _num(row.get("QC")),
                "期末未审": _num(row.get("QM")),
                "调整借方": _num(row.get("AdjustJF")),
                "调整贷方": _num(row.get("AdjustDF")),
                "期末审定": _num(row.get("QMAdjusted")),
                "方向": _text(row.get("Direction")),
            }
        )
    frame = pd.DataFrame(rows, columns=list(AUDIT_SUMMARY_COLUMNS))
    frame.attrs["available"] = True
    frame.attrs["synthetic"] = bool(synthetic_note)
    frame.attrs["caliber"] = ("科目净额口径（未做往来重分类）" if synthetic_note
                              else "账套自带 TrialBalance")
    frame.attrs["reason"] = synthetic_note
    return frame


# ---------------------------------------------------------------------------
# 2. 明细表
# ---------------------------------------------------------------------------
def build_detail_sheets(ledger: Any) -> dict[str, pd.DataFrame]:
    """明细表：``WorkPaperDataName`` 命名区域值按底稿分组，``{底稿名: DataFrame}``。

    - 仅纳入**金额类区域**（原值可解析为数值者）；区域名如 ``期末余额`` / ``期末未审数`` /
      ``期末审定数`` / ``期初余额`` 等。
    - 取值一律经 :meth:`WorkpaperView.region_value`（含别名归一 + 报表侧交叉校验），
      并保留 provenance 列；**仅当取值确实落在该底稿**（``provenance.wpid == 本底稿ID``）
      才计入 ``取值``，否则留空并说明——**未命中不给 0**。
    - 仅保留"至少有一个金额区域命中本底稿"的底稿，避免产出大量空壳表；无金额区域的入口
      （如 ``.ecpa``）返回空字典 ``{}``。
    - 底稿名重复时追加 `` (ID{n})`` 以消歧。
    """
    table = getattr(ledger, "workpaper_data_names", None)
    if table is None or len(table) == 0:
        return {}

    view = WorkpaperView.from_ledger(ledger)
    meta = _workpaper_meta(ledger)

    # 按底稿分组、保持出现顺序（dict 保序）
    regions_by_wp: dict[int, dict[str, Any]] = {}
    for _, row in table.iterrows():
        try:
            wid = int(row.get("WorkPaperID"))
        except (TypeError, ValueError):
            continue
        region = _text(row.get("RegionName"))
        regions_by_wp.setdefault(wid, {}).setdefault(region, row.get("vData"))

    sheets: dict[str, pd.DataFrame] = {}
    for wid, regions in regions_by_wp.items():
        info = meta.get(wid, {})
        name = info.get("name") or f"WP{wid}"
        item = _detail_item(name, info.get("audit_item", ""))

        rows: list[dict] = []
        for region, raw in regions.items():
            if not _is_numeric_raw(raw):
                continue
            value, prov = view.region_value(item, region)
            wpid = prov.get("wpid")
            on_this = value is not None and wpid == wid
            note = _text(prov.get("note"))
            if value is not None and not on_this:
                note = (
                    f"取值来自底稿 {prov.get('wpname')}(ID {wpid})，非本底稿；"
                    f"本底稿无该区域，留空不臆造"
                )
            elif value is None and not note:
                note = "未命中：区域未取到数值"
            rows.append(
                {
                    "索引号": info.get("index_no", ""),
                    "区域": region,
                    "取值": value if on_this else None,
                    "来源底稿": _text(prov.get("wpname")),
                    "来源底稿ID": wpid,
                    "命中": bool(on_this),
                    "疑似": bool(prov.get("suspect")),
                    "说明": note,
                }
            )

        if not rows:
            continue
        frame = pd.DataFrame(rows, columns=list(DETAIL_SHEET_COLUMNS))
        if not bool(frame["命中"].any()):
            continue  # 无金额区域命中本底稿 → 不产出空壳表
        key = name
        if key in sheets:
            key = f"{name} (ID{wid})"
        sheets[key] = frame
    return sheets


def _workpaper_meta(ledger: Any) -> dict[int, dict[str, str]]:
    """``WorkPaperID -> {name, audit_item, index_no}``。"""
    table = getattr(ledger, "workpapers", None)
    out: dict[int, dict[str, str]] = {}
    if table is None or len(table) == 0:
        return out
    for _, row in table.iterrows():
        try:
            wid = int(row.get("ID"))
        except (TypeError, ValueError):
            continue
        out[wid] = {
            "name": _text(row.get("sName")),
            "audit_item": _text(row.get("AuditItem")),
            "index_no": _text(row.get("IndexNo")),
        }
    return out


# ---------------------------------------------------------------------------
# 3. 底稿索引
# ---------------------------------------------------------------------------
def _no_workpaper_reason(source: Any) -> str:
    """底稿注册表为空时给**可执行**的原因（区分 .ecpa 查证账套与空 .eadt 底稿库）。"""
    default = "Workpaper 底稿注册表缺失或为空（该入口未提供底稿模块），底稿索引无数据"
    text = str(source or "").strip()
    if not text:
        return default
    try:
        from workbench.projects import no_workpaper_reason

        return no_workpaper_reason(text)
    except Exception:  # noqa: BLE001 - 说明文案失败不得影响取数
        return default


def build_workpaper_index(ledger: Any) -> pd.DataFrame:
    """底稿索引：``Workpaper`` 表逐行。

    列：``底稿ID / 底稿名称 / 审计事项 / 文件夹 / 索引号 / 复核人 / 复核日期 / 是否内置 /
    编制人 / 编制日期``。

    口径：**复核人不再回退到编制人**；复核人/复核日期只取 ``ReCheckMan``/``ReCheckDate``，
    未复核时为空字符串；编制人/编制日期取 ``CheckMan``/``CheckDate``，与复核人分别列示。
    无 ``Workpaper`` 表的入口返回空表（原因写入 ``df.attrs['reason']``）。
    """
    table = getattr(ledger, "workpapers", None)
    if table is None or len(table) == 0:
        empty = pd.DataFrame(columns=list(WORKPAPER_INDEX_COLUMNS))
        empty.attrs["available"] = False
        empty.attrs["reason"] = _no_workpaper_reason(getattr(ledger, "source", ""))
        return empty

    rows: list[dict] = []
    from workbench.engine.workpaper_category import classify_workpaper

    for _, row in table.iterrows():
        build_in = row.get("BuildIn")
        folder = _text(row.get("Folder"))
        index_no = _text(row.get("IndexNo"))
        name = _text(row.get("sName"))
        audit_item = _text(row.get("AuditItem"))
        category = classify_workpaper(folder, index_no, name, audit_item)
        rows.append(
            {
                "底稿ID": _num(row.get("ID")),
                "底稿名称": name,
                "审计事项": audit_item,
                "文件夹": folder,
                "索引号": index_no,
                "复核人": _text(row.get("ReCheckMan")),
                "复核日期": _fmt_date(row.get("ReCheckDate")),
                "是否内置": bool(build_in) if not pd.isna(build_in) else False,
                "编制人": _text(row.get("CheckMan")),
                "编制日期": _fmt_date(row.get("CheckDate")),
                "工作底稿类别": category["category_label"],
                "工作底稿类别序号": category["category_order"],
                "二级分类": category["subcategory"],
                "分类依据": category["classification_basis"],
            }
        )
    frame = pd.DataFrame(rows, columns=list(WORKPAPER_INDEX_COLUMNS))
    frame.attrs["available"] = True
    frame.attrs["reason"] = ""
    return frame


def _fmt_date(value: Any) -> str:
    """日期格式化：datetime/Timestamp -> 'YYYY-MM-DD'；空/非日期留空。"""
    if value is None:
        return ""
    try:
        if pd.isna(value):
            return ""
    except (TypeError, ValueError):  # pragma: no cover - 防御性
        pass
    if hasattr(value, "strftime"):
        try:
            return value.strftime("%Y-%m-%d")
        except (ValueError, AttributeError):  # pragma: no cover - 防御性
            return ""
    return _text(value)


# ---------------------------------------------------------------------------
# 3b. 单份底稿详情 + 覆盖统计（M2 只读视图）
# ---------------------------------------------------------------------------
#: 明细表在详情中最多返回的行数（超出即截断，避免单次响应过大）
DETAIL_ROW_LIMIT = 200

#: 明细表构建结果缓存：按 ``id(ledger)`` 弱引用持有，账套对象释放后自动失效。
#: **仅进程内内存，绝不落盘**；用于避免每次打开底稿详情都重建 45 张明细表。
_DETAIL_CACHE: dict[int, dict[str, pd.DataFrame]] = {}
_DETAIL_REFS: dict[int, Any] = {}


def _detail_sheets_cached(ledger: Any) -> dict[str, pd.DataFrame]:
    """按 ledger 对象缓存的 :func:`build_detail_sheets`（弱引用，避免长驻内存）。"""
    key = id(ledger)
    ref = _DETAIL_REFS.get(key)
    if ref is not None and ref() is ledger and key in _DETAIL_CACHE:
        return _DETAIL_CACHE[key]
    sheets = build_detail_sheets(ledger)
    _DETAIL_CACHE[key] = sheets
    try:
        _DETAIL_REFS[key] = weakref.ref(
            ledger,
            lambda _ref, k=key: (_DETAIL_CACHE.pop(k, None), _DETAIL_REFS.pop(k, None)),
        )
    except TypeError:  # pragma: no cover - 对象不支持弱引用时退化为不缓存失效
        _DETAIL_REFS.pop(key, None)
    return sheets


def _json_safe(value: Any) -> Any:
    """把 pandas/numpy 标量规整为 JSON 可序列化值（NaN -> None，不臆造 0）。"""
    if value is None:
        return None
    try:
        if pd.isna(value):
            return None
    except (TypeError, ValueError):  # pragma: no cover - 非标量
        pass
    if hasattr(value, "item"):
        try:
            value = value.item()
        except (ValueError, AttributeError):  # pragma: no cover - 防御性
            pass
    if isinstance(value, (str, bool, int, float)):
        return value
    return str(value)


def _numeric_or_text(raw: Any) -> tuple[Optional[float], Optional[str]]:
    """区域/单元格原值 -> ``(数值, 文本)``：能转数值时文本为 None；否则数值为 None。

    **0 是有效值**（返回 ``0.0``），空值/非数值才返回 ``None``，不以 0 冒充缺失。
    """
    if raw is None:
        return None, None
    try:
        if pd.isna(raw):
            return None, None
    except (TypeError, ValueError):  # pragma: no cover - 非标量
        pass
    text = _text(raw)
    numeric = text.replace(",", "").replace("，", "")
    if numeric and numeric not in {"-", "—"}:
        try:
            return float(numeric), None
        except ValueError:
            pass
    return None, text


def workpaper_exists(ledger: Any, workpaper_id: int) -> bool:
    """判断底稿 ID 是否存在于 ``Workpaper`` 注册表（不抛异常）。"""
    table = getattr(ledger, "workpapers", None)
    if table is None or len(table) == 0 or "ID" not in getattr(table, "columns", []):
        return False
    try:
        target = int(workpaper_id)
    except (TypeError, ValueError):
        return False
    for value in table["ID"]:
        try:
            if int(value) == target:
                return True
        except (TypeError, ValueError):
            continue
    return False


def _workpaper_meta_row(index: pd.DataFrame, workpaper_id: int) -> dict[str, Any]:
    """从底稿索引中取该 ID 的一行（10 个索引列），无则 ``{}``。"""
    if index is None or len(index) == 0 or "底稿ID" not in index.columns:
        return {}
    hit = index[index["底稿ID"].map(lambda v: _json_safe(v) == workpaper_id)]
    if len(hit) == 0:
        return {}
    return {str(k): _json_safe(v) for k, v in hit.iloc[0].to_dict().items()}


def _extras_frame(ledger: Any, key: str) -> pd.DataFrame:
    """取 ``extras`` 中的 DataFrame（缺失返回空表，不报错）。"""
    extras = getattr(ledger, "extras", None)
    frame = extras.get(key) if isinstance(extras, dict) else None
    return frame if isinstance(frame, pd.DataFrame) else pd.DataFrame()


_ACCOUNT_ALIAS_CACHE: Optional[dict[str, str]] = None


def _account_alias() -> dict[str, str]:
    """旧准则科目名 → 现行科目名（``rules/item_alias.json``），惰性加载并缓存。"""
    global _ACCOUNT_ALIAS_CACHE
    if _ACCOUNT_ALIAS_CACHE is None:
        path = Path(__file__).resolve().parents[1] / "rules" / "item_alias.json"
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
            alias = payload.get("account_alias") or {}
            _ACCOUNT_ALIAS_CACHE = {
                str(old).strip(): str(new).strip()
                for old, new in alias.items()
                if str(old).strip() and str(new).strip()
            }
        except (OSError, ValueError):
            _ACCOUNT_ALIAS_CACHE = {}
    return _ACCOUNT_ALIAS_CACHE


def _alias_variants(text: str) -> list[str]:
    """返回项目名的**别名变体**（含自身、正向别名、反向别名），用于跨准则名称匹配。

    例：``应交税费`` → ``["应交税费", "应交税金"]``；
    ``实收资本（或股本）`` → ``["实收资本（或股本）", "实收资本", "股本", "实收资本（股本）"]``。
    """
    value = _text(text).strip()
    if not value:
        return []
    alias = _account_alias()
    variants = [value]
    if value in alias:
        variants.append(alias[value])
    for old, new in alias.items():
        if new == value and old not in variants:
            variants.append(old)
    return variants


def _match_variant(target: str, candidates: set[str]) -> Optional[str]:
    """在候选集合中找 ``target`` 的别名变体；命中返回该候选（无则 ``None``）。"""
    for variant in _alias_variants(target):
        if variant in candidates:
            return variant
    return None


def _programs_of(ledger: Any, index_no: str, *,
                 allow_prefix: bool = True) -> list[dict[str, Any]]:
    """按索引号过滤 ``CheckListItem``，字段映射与 ``CrossSystemBridge.check_programs`` 一致。

    匹配顺序：**精确索引号 → 同科目前缀**（如 ``4206-1`` 取 ``4206-2/3/4`` 的程序）。
    eCPA 的程序条目挂在明细表/程序表索引上，审定表本身通常没有同名条目；
    只按精确号匹配会让绝大多数科目底稿显示"无匹配程序"（实测 101/514）。
    """
    target = _text(index_no)
    if not target:
        return []
    items = _extras_frame(ledger, "edt::CheckListItem")
    if items.empty or "IndexNo" not in items.columns:
        return []

    audit_of: dict[str, str] = {}
    link = _extras_frame(ledger, "edt::CheckListAudit")
    if not link.empty and {"CheckListCode", "AuditItemName"} <= set(link.columns):
        for rec in link.to_dict("records"):
            audit_of.setdefault(_text(rec.get("CheckListCode")), _text(rec.get("AuditItemName")))

    name_of: dict[str, str] = {}
    lists = _extras_frame(ledger, "wp_check_lists")
    if not lists.empty and {"CheckListCode", "CheckListName"} <= set(lists.columns):
        for rec in lists.to_dict("records"):
            name_of[_text(rec.get("CheckListCode"))] = _text(rec.get("CheckListName"))

    records = items.to_dict("records")

    def _rows_for(selector, match: str) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for rec in records:
            if not selector(_text(rec.get("IndexNo"))):
                continue
            code = _text(rec.get("CheckListCode"))
            out.append({
                "审计项目": audit_of.get(code, ""),
                "清单编码": code,
                "清单名称": name_of.get(code, ""),
                "序号": _text(rec.get("RowNumber")),
                "索引号": _text(rec.get("IndexNo")),
                "审计程序": _text(rec.get("CheckProgram")),
                "已计划": bool(rec.get("Planed")) if rec.get("Planed") is not None else False,
                "执行标记": _text(rec.get("ExecuteTag")) or "未执行",
                "执行人": _text(rec.get("ExecuteBy")),
                "认定": _text(rec.get("Assertions")),
                "审计目标": _text(rec.get("Goals")),
                "匹配方式": match,
            })
        return out

    rows = _rows_for(lambda value: value == target, "exact")
    if rows or not allow_prefix or "-" not in target:
        return rows

    prefix = target.rsplit("-", 1)[0] + "-"
    rows = _rows_for(lambda value: value.startswith(prefix), "subject_prefix")
    rows.sort(key=lambda item: (item.get("索引号") or "", item.get("序号") or ""))
    return rows


def _note_of(ledger: Any, audit_item: str, name: str) -> Optional[dict[str, Any]]:
    """取首条匹配的 ``AuditNote``：审计项目名相同（含跨准则别名），或科目名等于底稿名。

    实测：``AuditNote`` 用的是旧准则名（应交税金/应付工资/营业费用），
    而底稿用新准则名（应交税费/应付职工薪酬/销售费用）；不建别名映射会漏掉大量说明模板。
    """
    notes = _extras_frame(ledger, "edt::AuditNote")
    if notes.empty:
        return None
    records = notes.to_dict("records")
    item_candidates = {_text(rec.get("AuditItemName")) for rec in records}
    account_candidates = {_text(rec.get("AccountName")) for rec in records}

    targets: list[str] = []
    for candidate in (audit_item, _stem_of(name), name):
        value = _text(candidate)
        if not value:
            continue
        targets.append(value)
        for part in re.split(r"[/／、]|及", value):
            part = part.strip()
            if part and part not in targets:
                targets.append(part)

    item_hit: Optional[str] = None
    account_hit: Optional[str] = None
    for target in targets:
        item_hit = _match_variant(target, item_candidates)
        if item_hit:
            break
    for target in targets:
        account_hit = _match_variant(target, account_candidates)
        if account_hit:
            break
    for rec in records:
        item_name = _text(rec.get("AuditItemName"))
        account_name = _text(rec.get("AccountName"))
        if (item_hit and item_name == item_hit) or (account_hit and account_name == account_hit):
            return {
                "AuditItemName": item_name,
                "AccountName": account_name,
                "AuditNoteText": _text(rec.get("AuditNoteText")),
                "Tip": _text(rec.get("Tip")),
                "匹配方式": "audit_item" if (item_hit and item_name == item_hit) else "account_name",
            }
    return None


def _summary_of(
    ledger: Any, audit_item: str, name: str, frame: Any = None
) -> Optional[dict[str, Any]]:
    """审定表匹配：审计事项 → 别名 → 组合事项拆分 → 底稿名包含报表项目。

    实测：``固定资产及累计折旧``、``短期借款/长期借款`` 这类**组合审计事项**
    不对应单一报表项目，精确匹配必然落空；按 ``/``、``及`` 拆成子项再匹配，
    可覆盖 14 份底稿且不会张冠李戴（只取第一个命中的子项，并在 ``match`` 中标注）。
    """
    frame = frame if frame is not None else build_audit_summary_sheet(ledger)
    if frame is None or len(frame) == 0:
        return None
    records = frame.to_dict("records")

    def _by_item(value: str) -> Optional[dict[str, Any]]:
        for rec in records:
            if _text(rec.get("审计事项")) == value:
                return {"row": {str(k): _json_safe(v) for k, v in rec.items()},
                        "match": "audit_item"}
        return None

    if audit_item:
        hit = _by_item(audit_item)
        if hit:
            return hit
        candidates = {_text(rec.get("审计事项")) for rec in records}
        variant = _match_variant(audit_item, candidates)
        if variant:
            hit = _by_item(variant)
            if hit:
                hit["match"] = "audit_item_alias"
                hit["matched_item"] = variant
                return hit
        parts = [part.strip() for part in re.split(r"[/／]|及", audit_item) if part.strip()]
        for part in parts:
            hit = _by_item(part)
            if hit:
                hit["match"] = "split_item"
                hit["matched_item"] = part
                return hit
            variant = _match_variant(part, candidates)
            if variant:
                hit = _by_item(variant)
                if hit:
                    hit["match"] = "split_item_alias"
                    hit["matched_item"] = variant
                    return hit
    if name:
        for rec in records:
            item = _text(rec.get("报表项目"))
            if item and item in name:
                return {"row": {str(k): _json_safe(v) for k, v in rec.items()},
                        "match": "name"}
    return None


def _detail_of(sheets: dict[str, pd.DataFrame], name: str) -> Optional[dict[str, Any]]:
    """明细表匹配：``sName`` 精确等于工作表名；否则允许**唯一的名称前缀**匹配。

    实测：底稿名「销售费用明细表」而工作表名「销售费用明细表(格式2)」，
    精确匹配会漏；仅在候选唯一时接受前缀，避免把相近科目错配。
    """
    matched = name if (name and name in sheets) else ""
    match = "exact"
    if not matched and name:
        candidates = [key for key in sheets if key.startswith(name) or name.startswith(key)]
        if len(candidates) == 1:
            matched = candidates[0]
            match = "name_prefix"
    frame = sheets.get(matched) if matched else None
    if frame is None:
        return None
    total = int(len(frame))
    return {
        "sheetName": matched,
        "match": match,
        "total": total,
        "truncated": total > DETAIL_ROW_LIMIT,
        "columns": [str(c) for c in frame.columns],
        "rows": [
            {str(k): _json_safe(v) for k, v in rec.items()}
            for rec in frame.head(DETAIL_ROW_LIMIT).to_dict("records")
        ],
    }


_DEFINITION_PROVENANCE = {
    "exl": "exl-definition",
    "exl-version": "exl-version-definition",
    "template-alias": "template-definition",
    "corpus": "corpus-definition",
}

#: 明细表自动展开后的展示列（金额列在 UI 侧按数值渲染）。
_GENERATED_DETAIL_COLUMNS = (
    "科目", "明细科目", "期初余额", "期初审定", "借方发生额", "贷方发生额",
    "期末余额", "调整", "审定数",
)
_GENERATED_VOUCHER_COLUMNS = ("科目", "日期", "凭证号", "摘要", "对方科目", "金额", "备注")
_VOUCHER_ROW_LIMIT = 60

#: 底稿名后缀 → 科目名（用于「××明细表 → ××」找不到精确科目时的剥离）。
_NAME_SUFFIXES = (
    "凭证抽查表", "凭证检查情况表", "检查情况表", "分月明细表", "明细表", "审定表",
    "汇总表", "调节表", "计算表", "测试表", "监盘表", "盘点表", "核对表", "检查表",
    "询证函", "程序表",
)
_REPORT_NAME_PREFIX = re.compile(r"^(?:[一二三四五六七八九十]+、|减：|加：|其中：)")
_REPORT_NAME_TAIL = re.compile(r"（[^）]*）$")

_REPORT_ITEM_CACHE: dict[str, dict[str, list[str]]] = {}


def _stem_of(name: str) -> str:
    """``销售费用明细表(格式2)`` → ``销售费用``。"""
    value = _text(name)
    value = re.sub(r"\(格式\d+\)$", "", value).strip()
    for suffix in _NAME_SUFFIXES:
        if value.endswith(suffix):
            return value[: -len(suffix)].strip()
    return value


def _account_table(ledger: Any) -> dict[str, tuple[str, str]]:
    """``{科目编码: (科目名称, 方向)}``；无科目表时返回空。"""
    frame = getattr(ledger, "accounts", None)
    if not isinstance(frame, pd.DataFrame) or frame.empty:
        return {}
    out: dict[str, tuple[str, str]] = {}
    for rec in frame.to_dict("records"):
        code = _text(rec.get("AccountCode"))
        if code:
            out[code] = (_text(rec.get("AccountName")), _text(rec.get("Direction")))
    return out


def _report_item_accounts(ledger: Any, item: str) -> list[str]:
    """报表项目名 → 一级科目编码列表（按会计制度模板反查，名称去前缀/括号）。"""
    target = _text(item)
    if not target:
        return []
    frame = getattr(ledger, "accounts", None)
    if not isinstance(frame, pd.DataFrame) or frame.empty:
        return []
    try:
        from workbench.accounting_standard import detect_system_from_codes, load_template

        codes = [_text(v) for v in frame["AccountCode"].tolist()]
        standard = detect_system_from_codes(codes) or "企业会计准则"
        inverse = _REPORT_ITEM_CACHE.get(standard)
        if inverse is None:
            inverse = {}
            template = load_template(standard)
            for sheet in ("balance_sheet", "income_statement"):
                for row in (template.get(sheet) or {}).get("rows", []):
                    if row.get("kind") != "item" or not row.get("name"):
                        continue
                    name = _REPORT_NAME_TAIL.sub("", _REPORT_NAME_PREFIX.sub("", row["name"])).strip()
                    for code, _sign in row.get("accounts") or []:
                        inverse.setdefault(name, []).append(str(code)[:4])
            _REPORT_ITEM_CACHE[standard] = inverse
        return list(dict.fromkeys(inverse.get(target, [])))
    except Exception:  # noqa: BLE001 - 映射失败时退回按科目名精确匹配
        return []


def _accounts_for(ledger: Any, name: str, audit_item: str = "") -> list[tuple[str, str, str]]:
    """底稿 → 一组科目 ``[(code, name, direction)]``。

    顺序：底稿名去后缀（如「制造费用明细表」→「制造费用」）→ 审计事项
    （如「应收账款」）→ 审计事项作为报表项目反查（如「货币资金」→ 1001/1002/1012）。
    """
    from workbench.engine.wp_generate import _resolve_account

    table = _account_table(ledger)
    targets: list[str] = []
    for candidate in (_stem_of(name), _text(audit_item)):
        if candidate and candidate not in targets:
            targets.append(candidate)
    originals = list(targets)
    for candidate in list(targets):
        for variant in _alias_variants(candidate):
            if variant and variant not in targets:
                targets.append(variant)

    def _one(target: str) -> list[tuple[str, str, str]]:
        try:
            code, account_name, direction = _resolve_account(ledger, target)
            return [(code, account_name, direction)]
        except Exception:  # noqa: BLE001 - 找不到科目时尝试报表项目反查
            pass
        codes = _report_item_accounts(ledger, target)
        out: list[tuple[str, str, str]] = []
        for code in codes:
            account_name, direction = table.get(code, ("", ""))
            if account_name:
                out.append((code, account_name, direction))
        return out

    # 组合底稿名（如「短期借款/长期借款明细表」）要拆成多个科目，不能只取第一个。
    # 只拆底稿名/审计事项原文，不拆别名变体（否则「固定资产」会因别名
    # 「固定资产及累计折旧」被拆出 1602，明细合计变成原价+折旧）。
    for target in originals:
        parts = [part.strip() for part in re.split(r"[/／、]|及", target) if part.strip()]
        if len(parts) > 1:
            merged: list[tuple[str, str, str]] = []
            for part in parts:
                merged.extend(_one(part))
            if merged:
                unique: list[tuple[str, str, str]] = []
                seen: set[str] = set()
                for item in merged:
                    if item[0] in seen:
                        continue
                    seen.add(item[0])
                    unique.append(item)
                return unique

    for target in targets:
        found = _one(target)
        if found:
            return found
    return []


def _generated_detail(ledger: Any, name: str, audit_item: str) -> Optional[dict[str, Any]]:
    """按科目树/辅助核算**生成**明细表（源底稿未填明细时使用）。

    为什么需要：``build_detail_sheets`` 只把 ``WorkPaperDataName`` 的金额区域转成行，
    对多数实质性底稿只有 1 行「期末余额」；真正的明细（子科目/往来户）在账套里，
    不生成就会让底稿看起来是空的。
    """
    if _DETAIL_SUFFIX not in _text(name):
        return None
    accounts = _accounts_for(ledger, name, audit_item)
    if not accounts:
        return None

    from workbench.engine.wp_generate import _detail_rows

    rows: list[dict[str, Any]] = []
    basis: list[str] = []
    for code, account_name, direction in accounts:
        try:
            part, warnings = _detail_rows(
                ledger, code, account_name, direction, pl=code.startswith("6"))
        except Exception as exc:  # noqa: BLE001 - 生成失败不阻断底稿详情
            basis.append(f"{account_name}：生成失败（{type(exc).__name__}）")
            continue
        for rec in part:
            rows.append({
                "科目": account_name,
                "明细科目": _text(rec.get("item_name")) or account_name,
                "期初余额": rec.get("opening_balance"),
                "期初审定": rec.get("opening_audited"),
                "借方发生额": rec.get("debit_movement"),
                "贷方发生额": rec.get("credit_movement"),
                "期末余额": rec.get("closing_balance"),
                "调整": rec.get("audit_diff"),
                "审定数": rec.get("audited_closing_detail"),
            })
        basis.extend(warnings)

    if not rows:
        return None
    # 专用明细表只保留对应子项：应交增值税 / 坏账准备
    for keyword in ("增值税", "坏账"):
        if keyword in _text(name):
            picked = [row for row in rows if keyword in _text(row.get("明细科目"))]
            if picked:
                rows = picked
                break
    total = len(rows)
    return {
        "sheetName": _text(name),
        "match": "generated",
        "generated": True,
        "basis": "；".join(dict.fromkeys(b for b in basis if b)),
        "total": total,
        "truncated": total > DETAIL_ROW_LIMIT,
        "columns": list(_GENERATED_DETAIL_COLUMNS),
        "rows": rows[:DETAIL_ROW_LIMIT],
    }


def _generated_confirmations(ledger: Any, name: str,
                             audit_item: str) -> Optional[dict[str, Any]]:
    """函证/询证函：按辅助核算往来户（或科目树）生成**待函证清单**。"""
    accounts = _accounts_for(ledger, name, audit_item)
    if not accounts:
        return None
    from workbench.engine.wp_generate import _confirmation_rows

    rows: list[dict[str, Any]] = []
    basis: list[str] = []
    for code, account_name, direction in accounts:
        try:
            part, warnings = _confirmation_rows(ledger, code, account_name, direction)
        except Exception as exc:  # noqa: BLE001
            basis.append(f"{account_name}：生成失败（{type(exc).__name__}）")
            continue
        for rec in part:
            rows.append({
                "科目": account_name,
                "序号": rec.get("seq"),
                "往来单位": _text(rec.get("counterparty")) or _text(rec.get("item_name")),
                "期初余额": rec.get("opening_audited"),
                "期末余额": rec.get("closing_original"),
                "调整": rec.get("adjustment"),
                "审定数": rec.get("audited"),
                "函证方式": "积极式",
                "回函情况": "待回函",
                "差异": None,
            })
        basis.extend(warnings)
    if not rows:
        return None
    quality: list[dict[str, str]] = []
    spread = spread_adjustment(rows, key="调整", label="户")
    if spread:
        quality.append(spread)
    payload = {
        "kind": "confirmation",
        "title": "函证汇总",
        "generated": True,
        "basis": "；".join(dict.fromkeys(b for b in basis if b)),
        "total": len(rows),
        "truncated": len(rows) > _VOUCHER_ROW_LIMIT,
        "columns": ["科目", "序号", "往来单位", "期初余额", "期末余额",
                    "调整", "审定数", "函证方式", "回函情况", "差异"],
        "rows": rows[:_VOUCHER_ROW_LIMIT],
    }
    if quality:
        payload["quality"] = quality
    return payload


def _generated_cutoff(ledger: Any, name: str,
                      audit_item: str) -> Optional[dict[str, Any]]:
    """截止测试：取资产负债表日前后各 10 天的凭证，标注截止日前后。"""
    accounts = _accounts_for(ledger, name, audit_item)
    if not accounts:
        return None
    frame = getattr(ledger, "vouchers", None)
    if not isinstance(frame, pd.DataFrame) or frame.empty or "Date" not in frame.columns:
        return None
    dates = pd.to_datetime(frame["Date"], errors="coerce").dropna()
    if dates.empty:
        return None
    end = dates.max()
    start, finish = end - pd.Timedelta(days=10), end + pd.Timedelta(days=10)

    from workbench.engine.wp_generate import _voucher_rows

    rows: list[dict[str, Any]] = []
    basis: list[str] = []
    for code, account_name, direction in accounts:
        try:
            part, warnings = _voucher_rows(ledger, code, account_name, direction, sample=False)
        except Exception as exc:  # noqa: BLE001
            basis.append(f"{account_name}：生成失败（{type(exc).__name__}）")
            continue
        for rec in part:
            stamp = pd.to_datetime(rec.get("voucher_date"), errors="coerce")
            if pd.isna(stamp) or not (start <= stamp <= finish):
                continue
            rows.append({
                "科目": account_name,
                "日期": _text(rec.get("voucher_date")),
                "凭证号": _text(rec.get("voucher_no")),
                "摘要": _text(rec.get("summary")),
                "对方科目": _text(rec.get("counter_account")),
                "金额": rec.get("amount"),
                "截止日前后": "截止日前" if stamp <= end else "截止日后",
            })
        basis.extend(warnings)
    if not rows:
        return {
            "kind": "cutoff",
            "title": "截止测试",
            "generated": True,
            "basis": "已核对账套：资产负债表日前后 10 天该科目无凭证发生额",
            "total": 0,
            "truncated": False,
            "columns": ["科目", "日期", "凭证号", "摘要", "对方科目", "金额", "截止日前后"],
            "rows": [],
            "empty_note": f"已核对账套：{end.date()} 前后 10 天该科目无凭证发生额，无需截止测试调整。",
        }
    rows.sort(key=lambda row: _text(row.get("日期")))
    return {
        "kind": "cutoff",
        "title": "截止测试",
        "generated": True,
        "basis": f"资产负债表日 {end.date()} 前后各 10 天；共 {len(rows)} 行",
        "total": len(rows),
        "truncated": len(rows) > _VOUCHER_ROW_LIMIT,
        "columns": ["科目", "日期", "凭证号", "摘要", "对方科目", "金额", "截止日前后"],
        "rows": rows[:_VOUCHER_ROW_LIMIT],
    }


def _generated_vouchers(ledger: Any, name: str, audit_item: str) -> Optional[dict[str, Any]]:
    """取证表：凭证抽查 / 函证汇总 / 截止测试（按底稿名分派）。

    仅对相应表种生成；其他检查表不硬塞凭证，避免把银行对账单检查表
    也变成无关凭证列表。
    """
    label = _text(name)
    if "格式" in label:
        return None
    if "函证" in label or "询证函" in label:
        return _generated_confirmations(ledger, name, audit_item)
    if "截止" in label:
        return _generated_cutoff(ledger, name, audit_item)
    if "凭证" not in label and "抽查表" not in label:
        return None
    accounts = _accounts_for(ledger, name, audit_item)
    if not accounts:
        return None

    from workbench.engine.wp_generate import _voucher_rows

    rows: list[dict[str, Any]] = []
    basis: list[str] = []
    for code, account_name, direction in accounts:
        try:
            part, warnings = _voucher_rows(ledger, code, account_name, direction)
        except Exception as exc:  # noqa: BLE001
            basis.append(f"{account_name}：生成失败（{type(exc).__name__}）")
            continue
        for rec in part:
            rows.append({
                "科目": account_name,
                "日期": _text(rec.get("voucher_date")),
                "凭证号": _text(rec.get("voucher_no")),
                "摘要": _text(rec.get("summary")),
                "对方科目": _text(rec.get("counter_account")),
                "金额": rec.get("amount"),
                "备注": _text(rec.get("remark")),
            })
        basis.extend(warnings)

    if not rows:
        return {
            "kind": "voucher_sampling",
            "title": "凭证抽查",
            "generated": True,
            "basis": "已核对账套：该科目本期无凭证发生额，无需抽凭",
            "total": 0,
            "truncated": False,
            "columns": list(_GENERATED_VOUCHER_COLUMNS),
            "rows": [],
            "empty_note": "已核对账套：该科目本期无凭证发生额（余额可能为 0 或本期未发生）。",
        }
    rows.sort(key=lambda row: abs(float(row.get("金额") or 0)), reverse=True)
    total = len(rows)
    return {
        "kind": "voucher_sampling",
        "title": "凭证抽查",
        "generated": True,
        "basis": "；".join(dict.fromkeys(b for b in basis if b)) or
                 "大额必查 + 确定性间隔抽样（同参数同结果）",
        "total": total,
        "truncated": total > _VOUCHER_ROW_LIMIT,
        "columns": list(_GENERATED_VOUCHER_COLUMNS),
        "rows": rows[:_VOUCHER_ROW_LIMIT],
    }


def _generated_programs(ledger: Any, audit_item: str,
                        index_no: str = "") -> list[dict[str, Any]]:
    """程序表兜底：按审计项目名取 ``CheckListItem``（索引号未命中时）。"""
    if not _text(audit_item):
        return []
    from workbench.engine.wp_generate import _program_rows

    try:
        rows, _warnings = _program_rows(ledger, audit_item)
    except Exception:  # noqa: BLE001
        return []
    out: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for rec in rows:
        program = _text(rec.get("program_item"))
        program_index = _text(rec.get("index_no")) or _text(index_no)
        key = (program, program_index)
        if not program or key in seen:
            continue
        seen.add(key)
        out.append({
            "审计项目": _text(audit_item),
            "清单编码": "",
            "清单名称": "",
            "序号": "",
            "索引号": program_index,
            "审计程序": program,
            "已计划": _text(rec.get("plan")) == "是",
            "执行标记": _text(rec.get("execution")) or "未执行",
            "执行人": "",
            "认定": "",
            "审计目标": _text(rec.get("audit_objective")),
            "匹配方式": "audit_item",
        })
    return out


def _definition_index(ledger: Any) -> tuple[Any, Any]:
    """定位项目根并返回 ``(.exl 索引, 受控别名)``；不适用时 ``(None, None)``。

    * ``ledger.source`` 以 ``.eadt`` 结尾 → 优先同名目录，否则 ``parent``；
    * ``ledger.source`` 是目录 → 递归存在 ``*.exl`` 才使用；
    * 紧凑 JSONL / ``.ecpa`` 无 ``.exl`` → 读环境变量 ``WORKPAPER_EXL_ROOT``（可选）；
    * 都没有时返回 ``(None, None)``。
    """
    source = _text(getattr(ledger, "source", ""))
    if not source:
        return None, None
    path = Path(source)
    if source.lower().endswith(".eadt"):
        candidate = path.with_suffix("")
        root = candidate if candidate.is_dir() else path.parent
    elif path.is_dir():
        root = path
    else:
        return None, None
    try:
        if not any(item.is_file() for item in root.rglob("*.exl")):
            # 紧凑 JSONL 快照自身没有 .exl：允许用环境变量指向同一项目的完整目录
            # （WORKPAPER_EXL_ROOT），只读借用命名区域/单元格，不混入其他项目数据。
            override = os.environ.get("WORKPAPER_EXL_ROOT", "").strip()
            if not override:
                return None, None
            override_root = Path(override)
            if not override_root.is_dir() or not any(
                    item.is_file() for item in override_root.rglob("*.exl")):
                return None, None
            root = override_root
    except OSError:  # pragma: no cover - 目录不可读时退化为无补充源
        return None, None
    return get_exl_index(root), load_alias()


def _region_reason(sources: dict[str, Any]) -> str:
    """命名区域的逐源说明（WorkPaperDataName / .exl / 模板别名 / 内嵌模板库）。"""
    info = (sources or {}).get("regions") or {}
    corpus_note = ""
    if info.get("layout") or info.get("corpus"):
        name = _text(info.get("corpus_name"))
        library = _text(info.get("corpus_library"))
        corpus_note = (f"；模板库已命中《{name or '同名模板'}》"
                       f"（{library or '原型库'}，原版式可预览）")
    if info.get("definition"):
        if info.get("corpus"):
            prefix = "已从模板库提取"
        elif info.get("template"):
            prefix = "已从模板别名提取"
        else:
            prefix = "已从 .exl 提取"
        return (f"命名区域：WorkPaperDataName 未命中；"
                f"{prefix} {int(info['definition'])} 个定义态区域（无账套值）{corpus_note}")
    if corpus_note:
        return (f"命名区域：WorkPaperDataName 未命中；模板库已命中"
                f"《{_text(info.get('corpus_name')) or '同名模板'}》"
                f"（{_text(info.get('corpus_library')) or '原型库'}，定义态，"
                f"模板无命名区域，原版式可预览）")
    if not info.get("index"):
        return ("命名区域：WorkPaperDataName 未命中；.exl 不存在或不可映射；"
                "模板别名未命中（无可用模板别名）；内嵌模板库未命中")
    return ("命名区域：WorkPaperDataName 未命中；.exl 未解出；"
            "模板别名未命中（无可用模板别名）；内嵌模板库未命中")


def _cell_reason(sources: dict[str, Any]) -> str:
    """单元格的逐源说明（WorkPaperData / .exl 数值单元格）。"""
    info = (sources or {}).get("cells") or {}
    if info.get("definition"):
        origin = "（历史版本）" if info.get("stale") else ""
        return (f"单元格：WorkPaperData 未命中；"
                f"已从 .exl{origin} 提取 {int(info['definition'])} 个数值单元格（只读）")
    if not info.get("index"):
        return "单元格：WorkPaperData 未命中；.exl 不存在或不可映射"
    return "单元格：WorkPaperData 未命中；.exl 数值单元格未解出"


def _empty_reason(flags: dict[str, bool],
                  sources: Optional[dict[str, Any]] = None,
                  applicable: Optional[dict[str, bool]] = None) -> str:
    """按缺失类别生成可读原因；``sources`` 给出时改为逐源说明。

    ``sources`` 结构::

        {"regions": {"index": bool, "definition": int, "template": int},
         "cells":   {"index": bool, "definition": int, "stale": bool}}

    * 定义态命中：写明「已从 .exl 提取 N 个…（无账套值）」而不是笼统的零数据；
    * 三源均无：逐一列出 WorkPaperDataName / .exl / 模板别名；
    * 无 ``.exl`` 时写「.exl 不存在或不可映射」；
    * ``applicable`` 给出时**只统计适用的数据块**：内置报表/计划/风险/报告类底稿
      不适用明细/审定/程序/说明，不应被写成"无明细表；无审定表行…"。
    """
    labels = {
        "regions": "无命名区域",
        "cells": "无单元格",
        "detail": "无明细表",
        "summary": "无审定表行",
        "programs": "无匹配程序",
        "note": "无说明模板",
    }

    def _applies(key: str) -> bool:
        return applicable is None or applicable.get(key, True)

    scope = {key: ok for key, ok in flags.items() if _applies(key)}
    if not scope:
        return ""
    missing = [labels[key] for key, ok in scope.items() if not ok]
    if not missing:
        if sources is None:
            return ""
        notes: list[str] = []
        if _applies("regions") and (sources.get("regions") or {}).get("definition"):
            notes.append(_region_reason(sources))
        if _applies("cells") and (sources.get("cells") or {}).get("definition"):
            notes.append(_cell_reason(sources))
        return "；".join(notes)
    if sources is None:
        if len(missing) == len(scope) and len(scope) > 1:
            return ("该底稿在底稿库中无命名区域、单元格、明细表、审定表行、程序或说明模板"
                    "（源底稿零数据，非读取缺陷）")
        return "；".join(missing)

    parts: list[str] = []
    region_info = sources.get("regions") or {}
    if _applies("regions") and (not flags.get("regions") or region_info.get("definition")):
        parts.append(_region_reason(sources))
    cell_info = sources.get("cells") or {}
    # 没有任何金额区域、且 .exl 无任何数值单元格时，"单元格未解出"是重复噪声：
    # 命名区域块已展示表头/签名，单元格矩阵为空是必然结果。
    redundant_cells = (not cell_info.get("definition")
                       and not int(region_info.get("numeric") or 0))
    if _applies("cells") and not redundant_cells and (
            not flags.get("cells") or cell_info.get("definition")):
        parts.append(_cell_reason(sources))
    for key in ("detail", "summary", "programs", "note"):
        if _applies(key) and not flags.get(key):
            parts.append(labels[key])
    return "；".join(parts)


def _attach_detail_reconcile(detail: dict[str, Any], summary_row: dict[str, Any],
                             name: str, audit_item: str) -> None:
    """明细合计与审定表不一致时，把差异**显式写出**，不静默摊平。

    只在"明细科目 == 审计事项"时比较；组合底稿（固定资产及累计折旧）、
    收入/成本分项（其他业务收入 vs 营业收入）本身不是同一报表项目，不强行勾稽。
    """
    rows = detail.get("rows") or []
    accounts = {_text(row.get("科目")) for row in rows if _text(row.get("科目"))}
    if len(accounts) != 1 or next(iter(accounts)) != _text(audit_item):
        return
    total = round(sum(_num(row.get("审定数")) for row in rows), 2)
    target = _num(summary_row.get("期末审定"))
    diff = round(total - target, 2)
    if abs(diff) <= 0.01:
        return
    if "增值税" in _text(name):
        note = (f"本表仅列应交增值税明细（合计 {total:,.2f}），不含其他税费；"
                f"审定表「应交税费」为 {target:,.2f}，差额 {diff:,.2f} 属口径差异。")
    else:
        note = (f"明细合计 {total:,.2f} 与审定表期末审定 {target:,.2f} 差 "
                f"{diff:,.2f}，系余额表与试算表口径差异，请核对后再下结论。")
    detail["reconcile"] = {
        "detail_total": total,
        "summary_total": target,
        "diff": diff,
        "note": note,
    }


def _enrich_note(note: Optional[dict[str, Any]], summary_row: Optional[dict[str, Any]],
                 vouchers: Optional[dict[str, Any]], summary_frame: Any,
                 name: str, ledger: Any = None,
                 audit_item: str = "") -> Optional[dict[str, Any]]:
    """把 AuditNote 模板里的 ×× 占位符，替换为**可复算的账套事实**。

    - 余额、期初、变动、占营业收入比例：从审定表/试算表取；
    - 函证户数/金额：从本次生成的待函证清单取（回函情况仍标"待回函"）；
    - 关联方、期后收款：账套未维护/未提供时**明确写"未提供"**，不编造。
    原文仍保留在 ``AuditNoteText``，界面折叠展示为"底稿库原文（模板）"。
    """
    if not note:
        return note
    row = summary_row or {}
    closing = _num(row.get("期末审定"))
    opening = _num(row.get("期初未审"))
    label = _text(name)
    lines: list[str] = []
    if closing is not None and opening is not None:
        lines.append(f"期末余额 {closing:,.2f} 元，期初 {opening:,.2f} 元，"
                     f"本期变动 {round(closing - opening, 2):,.2f} 元。")

    is_receivable = any(key in label for key in
                        ("应收账款", "应收票据", "其他应收款", "预付账款", "预付款项"))
    is_payable = any(key in label for key in
                     ("应付账款", "应付票据", "其他应付款", "预收账款", "预收款项"))

    if is_receivable and summary_frame is not None and len(summary_frame):
        revenue = 0.0
        for rec in summary_frame.to_dict("records"):
            item = re.sub(r"^(?:[一二三四五六七八九十]+、|减：|加：)", "",
                          _text(rec.get("报表项目"))).strip()
            if item.startswith("营业收入") or item in ("营业收入", "主营业务收入"):
                revenue = _num(rec.get("期末审定"))
                break
        if revenue and closing is not None:
            lines.append(f"占营业收入 {revenue:,.2f} 元的 {closing / revenue * 100:.2f}%。")

    conf_rows: list[dict[str, Any]] = []
    if vouchers and vouchers.get("kind") == "confirmation":
        conf_rows = list(vouchers.get("rows") or [])
    elif is_receivable and ledger is not None:
        # 说明模板挂在应收类底稿上；用轻量的辅助核算余额统计待函证户数，
        # 不为此重新生成整张函证表（避免每份底稿都跑一遍调整分摊）。
        accounts = _accounts_for(ledger, name, audit_item)
        if len(accounts) == 1:
            try:
                from workbench.engine.wp_generate import _aux_rows

                aux = _aux_rows(ledger, accounts[0][0])
                conf_rows = [{"期末余额": _num(rec.get("QMYE")) or 0.0}
                             for rec in aux
                             if abs(_num(rec.get("QMYE")) or 0.0) > 0.005]
            except Exception:  # noqa: BLE001 - 说明取数失败不影响底稿
                conf_rows = []
    if conf_rows:
        amount = round(sum(abs(_num(item.get("期末余额"))) for item in conf_rows), 2)
        lines.append(f"待函证 {len(conf_rows)} 户计 {amount:,.2f} 元（未发函）；"
                     f"回函确认 0 户、关联方 0 户（关联方标识未在账套维护，需人工补充）。")
    elif is_receivable or is_payable:
        lines.append("发函询证/替代程序：尚未执行并登记（系统不代填回函与替代程序）。")

    if is_receivable:
        lines.append("期后收款：账套未提供资产负债表日后凭证，暂无法统计；"
                     "取得期后银行流水后补充（索引：期后事项底稿）。")
    elif is_payable:
        lines.append("期后付款：账套未提供资产负债表日后凭证，暂无法统计；"
                     "取得期后银行流水后补充（索引：期后事项底稿）。")

    enriched = dict(note)
    if lines:
        enriched["filled"] = "".join(lines)
    return enriched


def _attach_detail_quality(detail: dict[str, Any]) -> None:
    """明细表**取数自检**：把"同类错误"变成可见的告警，而不是静默错数。

    重点拦一类历史 bug：科目级调整被平摊到每一户（所有行出现相同的非零调整）。
    """
    rows = detail.get("rows") or []
    quality: list[dict[str, str]] = []
    spread = spread_adjustment(rows, key="调整", label="行")
    if spread:
        quality.append(spread)
    if detail.get("reconcile"):
        quality.append({
            "code": "detail_summary_diff",
            "message": _text((detail.get("reconcile") or {}).get("note")),
        })
    if quality:
        detail["quality"] = quality


def build_workpaper_sheet(
    ledger: Any,
    workpaper_id: int,
    *,
    cell_root: Optional[str | Path] = None,
    index: Any = None,
    summary_frame: Any = None,
    generated_root: Optional[str | Path] = None,
) -> dict[str, Any]:
    """单份底稿详情：索引元数据 + 命名区域 + 单元格 + 派生明细/审定行 + 程序 + 说明模板。

    结构（``snapshot`` 由 API 层补充，本函数不产出）::

        {"kind","id","meta","regions","cells","derived","programs","note",
         "empty_reason","cellEdit"}

    - ``regions``：``vData`` 可转 float 时 ``value`` 有值、``text=None``；否则相反；
      仅返回**实际存在**的区域（``hit=True/miss=False``），未取得不臆造 0。
      **不因单元格编辑而重算区域**（区域是聚合值，本期不联动）。
    - ``cells``：按行、列升序；**真实 0 原样保留**。
    - ``cellEdit``：覆盖层 ``revision`` 与该底稿可编辑格数 ``totalEditable``；
      命中覆盖层的单元格 ``value`` 用覆盖值并标 ``edited=True`` / ``source="overlay"``。
    - ``derived.detail``：仅当 ``sName`` 精确命中明细表键时填充，最多 200 行。
    - ``derived.summary``：先按审计事项匹配，再按底稿名包含报表项目匹配。
    - ``programs``：该底稿索引号在 ``CheckListItem.IndexNo`` 中时列出对应程序。
    - ``note``：``AuditItemName == AuditItem`` 或 ``AccountName == sName`` 的首条。

    ``cell_root`` 缺省为 ``03_workbench/输出/底稿编制``（API/测试可显式覆盖）。
    ``index`` / ``summary_frame`` 可由调用方预构建（批量导出时避免 O(n²)）；
    缺省时按单份调用口径即时构建。
    """
    try:
        wid = int(workpaper_id)
    except (TypeError, ValueError):
        wid = -1

    index = index if index is not None else build_workpaper_index(ledger)
    meta = _workpaper_meta_row(index, wid)
    name = _text(meta.get("底稿名称"))
    audit_item = _text(meta.get("审计事项"))
    index_no = _text(meta.get("索引号"))

    view = WorkpaperView.from_ledger(ledger)
    eadt_regions: list[dict[str, Any]] = []
    for region_name, raw in view.regions_of(wid).items():
        value, text = _numeric_or_text(raw)
        eadt_regions.append({
            "name": _text(region_name),
            "value": value,
            "text": text,
            "provenance": {
                "source": "WorkPaperDataName",
                "workpaper_id": wid,
                "hit": True,
                "miss": False,
                "note": "",
            },
        })
    regions = eadt_regions

    cell_map = view.cells_of(wid)
    cell_rows: list[dict[str, Any]] = []
    for row in sorted(cell_map):
        cells: list[dict[str, Any]] = []
        for col, raw in sorted(cell_map[row], key=lambda pair: pair[0]):
            value, text = _numeric_or_text(raw)
            cells.append({"col": int(col), "value": value if value is not None else text})
        cell_rows.append({"row": int(row), "cells": cells})

    # 定义态补充源（只读）：WorkPaperDataName / WorkPaperData 为空时启用
    definition_index, definition_alias = _definition_index(ledger)
    definition: dict[str, Any] = {
        "source": None, "match": None, "regions": [], "cells": [],
        "snapshot": None, "reason": "", "layout": None,
        "corpus": None, "programs": [],
    }
    # 无 .exl 目录时仍要查内嵌模板库（第四源）：紧凑 JSONL / 纯 EADT 账套也能看到模板原型。
    definition = definition_for(
        {"ID": wid, "sName": name, "IndexNo": index_no},
        definition_index if definition_index is not None else {"files": {}, "version_files": {}},
        definition_alias,
    )
    definition_source = definition.get("source")
    definition_regions = definition.get("regions") or []
    definition_cells = definition.get("cells") or []
    # 定义态的模板信息（列 / 抬头文字 / 命中文件）——只用于空态底稿渲染「空白模板」，
    # 不参与取数与金额计算。
    definition_columns = definition.get("columns") or []
    definition_header_texts = definition.get("header_texts") or []
    # 内嵌模板原型（eCPA / 鼎信诺）：只用于空白底稿的版式预览与程序清单，
    # 不参与取数、不补 0、不覆盖账套值。
    definition_layout = definition.get("layout")
    definition_corpus = definition.get("corpus")
    definition_programs = definition.get("programs") or []
    definition_structure = definition.get("structure")
    # 文档型模板（无锡东林报告正文）：段落块，不参与取数
    definition_document = definition.get("document")

    if not regions and definition_regions:
        provenance_source = _DEFINITION_PROVENANCE.get(
            definition_source or "", "template-definition")
        match = definition.get("match") or {}
        regions = [
            {
                "name": _text(region.get("name")),
                "value": None,
                "text": None,
                "provenance": {
                    "source": provenance_source,
                    "workpaper_id": wid,
                    "hit": False,
                    "miss": False,
                    "row": region.get("row"),
                    "col": region.get("col"),
                    "match_rule": match.get("match_rule"),
                    "note": "模板定义，账套未存值",
                },
            }
            for region in definition_regions
        ]

    cells_source = "WorkPaperData" if cell_rows else ""
    snapshot_time = ""
    if not cell_rows and definition_cells:
        cells_source = "exl-version" if definition_source == "exl-version" else "exl"
        snapshot_time = _text((definition.get("snapshot") or {}).get("snapshot_time"))
        by_row: dict[int, list[dict[str, Any]]] = {}
        for cell in definition_cells:
            by_row.setdefault(int(cell["row"]), []).append(
                {"col": int(cell["col"]), "value": float(cell["value"])})
        cell_rows = [
            {"row": row, "cells": sorted(by_row[row], key=lambda item: item["col"])}
            for row in sorted(by_row)
        ]

    # 空态底稿：若格式表定义了行列，生成**空白矩阵**供人工填写（来源标注 synthetic）
    source_cell_rows = len(cell_rows)
    synthetic = False
    if not cell_rows:
        blank_cells = editable_cells(ledger, wid)
        if blank_cells:
            by_row: dict[int, list[dict[str, Any]]] = {}
            for item in blank_cells:
                by_row.setdefault(int(item["row"]), []).append(
                    {"col": int(item["col"]), "value": ""})
            cell_rows = [{"row": row, "cells": by_row[row]} for row in sorted(by_row)]
            synthetic = True
            cells_source = "synthetic"

    # 程序层生成内容（P-12/P-13）：仅当账套侧无单元格时接管，避免覆盖源数据
    generated_wp: Optional[dict[str, Any]] = None
    if not cell_rows:
        from workbench.engine.generated_workpapers import (
            load_generated,
            to_cell_rows,
            to_regions,
        )

        generated_wp = load_generated(ledger, wid, root=generated_root)
        if generated_wp:
            cell_rows = to_cell_rows(generated_wp)
            if not eadt_regions:
                regions = to_regions(generated_wp)
            cells_source = "generated"
            synthetic = False

    # EADT 的 Row 是数据相对行，.exl 的 row 是工作表绝对行（实测偏移 1204=+7、1320=+6 且逐份不同），
    # 两者不是同一坐标基准：此处不做跨基准坐标比较，.exl 仅用于 sourceSummary 计数与值级交叉校验。
    conflicts = 0

    # 合入单元格覆盖层：只替换命中项并标注来源；**不重算 regions**
    overlay_revision, overlay = _cell_overlay(ledger, wid, cell_root)
    for row_obj in cell_rows:
        for cell in row_obj["cells"]:
            entry = overlay.get(f"{row_obj['row']}:{cell['col']}")
            if entry is None:
                continue
            cell["value"] = str(entry.get("value") or "")
            cell["edited"] = True
            cell["source"] = "overlay"

    detail = _detail_of(_detail_sheets_cached(ledger), name)
    generated = _generated_detail(ledger, name, audit_item)
    # 生成的是"真明细"（子科目/往来户，含期初审定/调整/审定列）；K_* 只是区域透视，
    # 行数多不代表更完整，且没有调整列、无法与审定表勾稽。故生成成功即优先采用。
    if generated:
        detail = generated
    vouchers = _generated_vouchers(ledger, name, audit_item)
    summary_frame = summary_frame if summary_frame is not None else build_audit_summary_sheet(ledger)
    summary = _summary_of(ledger, audit_item, name, summary_frame)
    if detail and detail.get("generated") and summary and summary.get("row"):
        _attach_detail_reconcile(detail, summary["row"], name, audit_item)
    if detail and detail.get("generated"):
        _attach_detail_quality(detail)
    programs = _programs_of(ledger, index_no)
    programs_from_template = False
    if not programs:
        programs = _generated_programs(ledger, audit_item, index_no)
    if not programs and definition_programs:
        # 账套 CheckListItem 未收录该底稿程序时，用模板原件里的「可供选择的审计程序」清单；
        # 文案逐字来自模板，不生成示例程序。
        programs = list(definition_programs)
        programs_from_template = True
    note = _note_of(ledger, audit_item, name)
    note = _enrich_note(note, (summary or {}).get("row"), vouchers, summary_frame,
                        name, ledger, audit_item)

    flags = {
        "regions": bool(regions),
        "cells": source_cell_rows > 0 or bool(generated_wp),
        "detail": detail is not None,
        "summary": summary is not None,
        "programs": bool(programs),
        "note": note is not None,
    }

    eadt_region_count = len(eadt_regions)
    exl_region_count = len(definition_regions) if definition_source in ("exl", "exl-version") else 0
    template_region_count = len(definition_regions) if definition_source == "template-alias" else 0
    corpus_region_count = len(definition_regions) if definition_source == "corpus" else 0
    cell_count_eadt = sum(len(columns) for columns in cell_map.values())
    cell_count_exl = len(definition_cells) if definition_source in ("exl", "exl-version") else 0

    if eadt_region_count:
        regions_adopted = "eadt"
    elif exl_region_count:
        regions_adopted = "exl"
    elif template_region_count:
        regions_adopted = "template"
    elif corpus_region_count:
        regions_adopted = "corpus"
    else:
        regions_adopted = "none"

    if cell_count_eadt:
        cells_adopted = "eadt"
    elif generated_wp:
        cells_adopted = "generated"
    elif cell_count_exl and cells_source in ("exl", "exl-version"):
        cells_adopted = "exl"
    else:
        cells_adopted = "none"

    match = definition.get("match") or {}
    match_summary = {
        "match_rule": match.get("match_rule"),
        "confidence": match.get("confidence"),
        "stem": match.get("stem"),
        "source": definition_source,
    }
    regions_total = (eadt_region_count if regions_adopted == "eadt"
                     else exl_region_count + template_region_count + corpus_region_count)
    cells_total = (cell_count_eadt if cells_adopted == "eadt"
                   else cell_count_exl if cells_adopted == "exl" else 0)
    source_summary = {
        "regions": {
            "eadt": eadt_region_count,
            "exl": exl_region_count,
            "template": template_region_count,
            "corpus": corpus_region_count,
            "total": regions_total,
            "adopted": regions_adopted,
            "numeric": sum(1 for region in regions if region.get("value") is not None),
        },
        "cells": {
            "eadt": cell_count_eadt,
            "exl": cell_count_exl,
            "generated": len(cell_rows) if generated_wp else 0,
            "total": cells_total if not generated_wp else len(cell_rows),
            "adopted": cells_adopted,
            "row_basis": "exl-absolute" if cells_adopted == "exl" else "eadt",
            "snapshot_time": snapshot_time,
            "conflicts": conflicts,
            "stale": definition_source == "exl-version",
        },
        "match": match_summary,
    }
    sources = {
        "regions": {
            "index": definition_index is not None,
            "definition": len(definition_regions) if not eadt_region_count else 0,
            "template": template_region_count,
            "corpus": corpus_region_count,
            "layout": bool(definition_layout),
            "corpus_name": _text((definition_corpus or {}).get("name")),
            "corpus_library": _text((definition_corpus or {}).get("libraryLabel")),
        },
        "cells": {
            "index": definition_index is not None,
            "definition": len(definition_cells) if not cell_count_eadt else 0,
            "generated": bool(generated_wp),
            "stale": definition_source == "exl-version",
        },
    }
    if meta:
        meta = dict(meta)
        meta["definition_match"] = dict(match_summary)

    # 数据块**适用性**：区分"本底稿不需要"与"需要但源数据缺失"。
    # 界面用本字段把"不适用"与"未命中"分开显示，避免把非科目底稿的空态误报成缺陷。
    is_builtin = bool(meta.get("是否内置")) if meta else False
    grid_reason = "内置报表，无模板网格" if is_builtin else "本底稿无名称，无模板网格"
    applicable = {
        "regions": bool(name) and not is_builtin,
        "cells": bool(name) and not is_builtin,
        "detail": bool(name) and _DETAIL_SUFFIX in name,
        "summary": bool(audit_item) or (bool(name) and "审定表" in name),
        "programs": bool(index_no),
        "note": bool(audit_item),
        "vouchers": bool(name) and "格式" not in name and any(
            key in name for key in ("凭证", "抽查表", "函证", "询证函", "截止")),
    }
    not_applicable_reason = {
        "regions": grid_reason,
        "cells": grid_reason,
        "detail": "本底稿不是明细表",
        "summary": "本底稿无审计事项，不适用审定表行",
        "programs": "本底稿无索引号，不适用程序表",
        "note": "本底稿无审计事项，不适用说明模板",
        "vouchers": "本底稿不是凭证抽查/检查表",
    }

    # 现场执行类底稿（监盘/盘点/检查/测试/核对/调节）：账套通常不存这些记录，
    # 明确提示"需导入现场记录"，而不是让用户以为系统漏读。
    execution_hint = ""
    has_numeric_region = any(region.get("value") is not None for region in regions)
    voucher_total = (vouchers or {}).get("total") or 0
    if (not has_numeric_region and not cell_rows and detail is None
            and voucher_total == 0
            and any(key in name for key in ("监盘", "盘点", "抽盘", "检查表", "测试表",
                                            "核对表", "调节表", "询证函"))):
        execution_hint = (
            "本表为现场执行/取数表：账套未保存监盘、盘点、检查或回函记录；"
            "请导入现场记录后自动汇总，或在表内直接填写（系统不臆造证据）。"
        )

    # 明细表块只读底稿库 ``K_*`` 明细表；命中不到时给出可执行的下一跳，
    # 避免把「同名 .exl 已匹配、数值已在单元格矩阵中」误报成"无明细表"。
    detail_hint = ""
    if applicable["detail"] and detail is None:
        if definition_source in ("exl", "exl-version"):
            detail_hint = (
                "底稿库无同名明细表（K_*）；已匹配同名 .exl 模板"
                + ("，其数值见上方「单元格矩阵」"
                   if cell_rows and cells_source in ("exl", "exl-version", "WorkPaperData")
                   else "，但模板内无明细数据，可用「模板生成」补编")
            )
        elif cell_rows:
            detail_hint = "底稿库无同名明细表（K_*）；已从 WorkPaperData 读取单元格，见上方「单元格矩阵」"
        else:
            detail_hint = "底稿库与 .exl 均无同名明细表；需补数或人工编制"

    empty_reason = _empty_reason(flags, sources, applicable if meta else None)
    if generated_wp:
        # 程序层已生成内容：剩余「无程序/无说明」不影响阅读，不再提示为空
        empty_reason = ""

    # 空白底稿的模板骨架：把 .exl 定义态的「模板列 / 抬头文字 / 命名区域定义」交回界面。
    # 目的：未开展/空白的底稿也要能看到本底稿的模板结构，而不是只剩一句「未命中」。
    # 只读展示，不含金额推断；账套无值时不补 0、不造行。
    region_defs = [
        {
            "name": _text(item.get("name")),
            "row": item.get("row"),
            "col": item.get("col"),
        }
        for item in definition_regions
    ]
    if definition_source in ("exl", "exl-version"):
        template_source_label = ".exl 模板"
    elif definition_source == "template-alias":
        template_source_label = "模板别名"
    elif definition_source == "corpus":
        template_source_label = _text((definition_corpus or {}).get("libraryLabel")) or "模板库"
    else:
        template_source_label = ""

    def _template_column_name(column: Any) -> str:
        if isinstance(column, dict):
            return _text(column.get("name"))
        return _text(column)

    template_columns = [
        name for name in (_template_column_name(column) for column in definition_columns) if name
    ]
    template_available = bool(
        definition_source
        and (definition_regions or definition_cells or definition_layout
             or definition_columns or definition_header_texts or definition_document)
    )
    layout_source_label = _text((definition_corpus or {}).get("libraryLabel")) or template_source_label
    if template_available and definition_layout:
        template_hint = (
            f"空白底稿：已命中模板原型（{layout_source_label}），账套未存值；"
            "下方为模板原版式（含合并单元格），可据此补编或导入现场记录"
        )
    elif template_available and definition_document:
        template_hint = (
            f"空白底稿：已取到报告正文模板（{layout_source_label}），账套未存值；"
            "下方为报告格式与占位提示，可据此填写"
        )
    elif template_available:
        template_hint = (
            f"空白底稿：已取到模板定义（{template_source_label}），账套未存值；"
            "下方为模板列、抬头文字与命名区域定义，可据此补编"
        )
    elif is_builtin:
        template_hint = "内置报表类底稿：不适用底稿模板网格"
    else:
        template_hint = (
            "模板未随账套导出（无 .exl / 无模板别名）：本底稿只有注册信息、程序与说明"
        )
    template_grid = None
    if synthetic and cell_rows:
        template_grid = {
            "rows": len(cell_rows),
            "cols": max(
                (int(cell.get("col", 0)) for row_obj in cell_rows
                 for cell in row_obj.get("cells", [])),
                default=0,
            ) + 1,
        }
    template = {
        "available": template_available,
        "source": definition_source,
        "sourceLabel": template_source_label,
        "file": definition.get("file"),
        "stem": (match or {}).get("stem") or definition.get("stem"),
        "matchRule": (match or {}).get("match_rule"),
        "columns": template_columns,
        "headerTexts": [str(text) for text in definition_header_texts],
        "regionDefs": region_defs,
        "layout": definition_layout,
        "structure": definition_structure,
        "document": definition_document,
        "layoutSourceLabel": layout_source_label,
        "corpus": definition_corpus,
        "programsFromTemplate": programs_from_template,
        # “空白”只看**是否有实际取值**：EADT 里只有 FHR/ZXR 等签名区域（无值）时，
        # 仍应展示模板结构；否则模板块与数据块会同时被隐藏，页面只剩一句“无匹配程序”。
        "blank": not bool(
            any((region.get("value") is not None)
                or (region.get("text") not in (None, ""))
                for region in regions)
            or source_cell_rows or generated_wp),
        "grid": template_grid,
        "hint": template_hint,
    }

    return {
        "kind": "workpaper_sheet",
        "id": wid,
        "meta": meta,
        "applicable": applicable,
        "notApplicableReason": {
            key: reason for key, reason in not_applicable_reason.items()
            if not applicable.get(key)
        },
        "regions": regions,
        "template": template,
        "cells": {
            "rowCount": len(cell_rows),
            "rows": cell_rows,
            "source": cells_source,
            "row_basis": "exl-absolute" if cells_source in ("exl", "exl-version") else "eadt",
            "snapshot_time": snapshot_time,
            "stale": cells_source == "exl-version",
        },
        "derived": {"detail": detail, "summary": summary},
        "vouchers": vouchers,
        "programs": programs,
        "note": note,
        "detailHint": detail_hint,
        "executionHint": execution_hint,
        "sourceSummary": source_summary,
        "empty_reason": empty_reason,
        "generated": {
            "program_id": (generated_wp or {}).get("program_id"),
            "tables": (generated_wp or {}).get("tables") or [],
            "generated_at": (generated_wp or {}).get("generated_at"),
            "path": (generated_wp or {}).get("path"),
        } if generated_wp else None,
        "cellEdit": {
            "revision": overlay_revision,
            "totalEditable": len(editable_cells(ledger, wid)),
            "synthetic": synthetic,
            "note": ("内容由审计程序层生成（只读）；修改请改程序输入后重跑"
                     if generated_wp else
                     "空态底稿：已按 WorkPaperFormat 生成空白矩阵，可填写并留痕"
                     if synthetic else ""),
        },
    }


def _cell_overlay(
    ledger: Any, workpaper_id: int, cell_root: Optional[str | Path] = None
) -> tuple[str, dict[str, dict[str, str]]]:
    """读取该底稿的覆盖层，返回 ``(revision, {(row:col): {value,user,updated_at}})``。

    覆盖层只落在 ``03_workbench/输出/底稿编制/<账套指纹>/cells.json``，
    **账套文件全程只读**；文件缺失/损坏时返回 ``("", {})``。
    """
    root = Path(cell_root) if cell_root else CELL_EDIT_ROOT
    store = CellEditStore(root, account_fingerprint(getattr(ledger, "source", "")))
    payload = store.load()
    prefix = f"{int(workpaper_id)}:"
    picked: dict[str, dict[str, str]] = {}
    for key, entry in (payload.get("cells") or {}).items():
        if not key.startswith(prefix):
            continue
        picked[key[len(prefix):]] = entry
    return str(payload.get("revision") or ""), picked


def _coverage_flags(ledger: Any) -> tuple[list[int], dict[int, str], dict[int, str],
                                          dict[int, str], dict[int, dict[str, bool]]]:
    """计算每份底稿的六类内容命中标志（覆盖统计与空态清单共用）。"""
    table = getattr(ledger, "workpapers", None)
    ids: list[int] = []
    names: dict[int, str] = {}
    audit_items: dict[int, str] = {}
    index_nos: dict[int, str] = {}
    if table is not None and len(table) > 0:
        for _, row in table.iterrows():
            try:
                wid = int(row.get("ID"))
            except (TypeError, ValueError):
                continue
            ids.append(wid)
            names[wid] = _text(row.get("sName"))
            audit_items[wid] = _text(row.get("AuditItem"))
            index_nos[wid] = _text(row.get("IndexNo"))

    def _ids_of(frame: Any, column: str) -> set[int]:
        out: set[int] = set()
        if frame is None or len(frame) == 0 or column not in getattr(frame, "columns", []):
            return out
        for value in frame[column]:
            try:
                out.add(int(value))
            except (TypeError, ValueError):
                continue
        return out

    region_ids = _ids_of(getattr(ledger, "workpaper_data_names", None), "WorkPaperID")
    cell_ids = _ids_of(getattr(ledger, "workpaper_data", None), "WorkPaperID")
    detail_keys = set(_detail_sheets_cached(ledger).keys())
    definition_index, definition_alias = _definition_index(ledger)

    summary = build_audit_summary_sheet(ledger)

    items = _extras_frame(ledger, "edt::CheckListItem")
    program_index_nos: set[str] = set()
    if not items.empty and "IndexNo" in items.columns:
        program_index_nos = {_text(v) for v in items["IndexNo"]} - {""}
    program_prefixes = {value.rsplit("-", 1)[0] + "-"
                        for value in program_index_nos if "-" in value}

    notes = _extras_frame(ledger, "edt::AuditNote")
    note_items: set[str] = set()
    note_accounts: set[str] = set()
    if not notes.empty:
        for rec in notes.to_dict("records"):
            item_name = _text(rec.get("AuditItemName"))
            account_name = _text(rec.get("AccountName"))
            if item_name:
                note_items.add(item_name)
            if account_name:
                note_accounts.add(account_name)

    def _detail_hit(name: str) -> bool:
        if not name:
            return False
        if name in detail_keys:
            return True
        candidates = [key for key in detail_keys
                      if key.startswith(name) or name.startswith(key)]
        return len(candidates) == 1

    def _program_hit(index_no: str) -> bool:
        if not index_no:
            return False
        if index_no in program_index_nos:
            return True
        return "-" in index_no and (index_no.rsplit("-", 1)[0] + "-") in program_prefixes

    def _note_hit(audit_item: str, name: str) -> bool:
        if audit_item and any(v in note_items for v in _alias_variants(audit_item)):
            return True
        return bool(name) and any(v in note_accounts for v in _alias_variants(name))

    flags: dict[int, dict[str, bool]] = {}
    for wid in ids:
        name = names.get(wid, "")
        audit_item = audit_items.get(wid, "")
        index_no = index_nos.get(wid, "")
        definition: dict[str, Any] = {"source": None, "regions": [], "cells": []}
        # 无 .exl 根时 definition_index 为 None——也要走语料第四源（与 build_workpaper_sheet
        # 1619 行同口径：传空索引兜底），否则紧凑 JSONL / 纯 EADT 账套的统计永远漏语料命中。
        definition = definition_for(
            {"ID": wid, "sName": name, "IndexNo": index_no},
            definition_index if definition_index is not None else {"files": {}, "version_files": {}},
            definition_alias,
        )
        source = definition.get("source")
        regions_eadt = wid in region_ids
        regions_exl = source in ("exl", "exl-version") and bool(definition.get("regions"))
        regions_template = source == "template-alias" and bool(definition.get("regions"))
        # 模板骨架可渲染（2026-11-19 契约回归修正）：以下任一成立即页面能渲染
        # 「模板版式/空白模板骨架」，统计不得再记为空——
        # 1. source="corpus"：`_corpus_hit` 契约保证 layout 或 regions 至少其一存在；
        # 2. definition 带 layout：.exl 命中后 `_attach_corpus` 挂上的语料版式（含
        #    ".exl 定义态模板，账套未存值"路径，页面以 layout 渲染原型）；
        # 3. definition 带列/抬头文字：`.exl` 定义态的「空白模板骨架」渲染输入。
        # `.exl` 基线（regions_exl/cells_exl）不受影响；语料只在计入本旗标。
        regions_corpus = (
            source == "corpus"
            or bool(definition.get("layout"))
            or bool(definition.get("columns"))
            or bool(definition.get("header_texts"))
        )
        cells_eadt = wid in cell_ids
        cells_exl = source in ("exl", "exl-version") and bool(definition.get("cells"))
        flags[wid] = {
            # 兼容旧消费方：regions/cells 保持 EADT 口径
            "regions": regions_eadt,
            "cells": cells_eadt,
            "regions_eadt": regions_eadt,
            "regions_exl": regions_exl,
            "regions_template": regions_template,
            "regions_corpus": regions_corpus,
            "regions_total": (regions_eadt or regions_exl or regions_template
                              or regions_corpus),
            "cells_eadt": cells_eadt,
            "cells_exl": cells_exl,
            "cells_total": cells_eadt or cells_exl,
            "detail": _detail_hit(name),
            "summary": _summary_of(ledger, audit_item, name, summary) is not None,
            "programs": _program_hit(index_no),
            "note": _note_hit(audit_item, name),
        }
    return ids, names, audit_items, index_nos, flags


def build_workpaper_coverage(ledger: Any) -> dict[str, Any]:
    """底稿**内容覆盖**统计（计数口径 = 覆盖到的底稿份数，不是源表行数）。

    既有字段 ``with_regions`` / ``with_cells`` 保持 **EADT 口径**（兼容旧消费方）；
    新增分源字段：``with_regions_eadt/exl/template/total``、``with_cells_eadt/exl/total``。

    - ``with_regions_eadt`` / ``with_regions``：``WorkPaperDataName`` 有命名区域的底稿数；
    - ``with_regions_exl``：``.exl`` 定义态有命名区域的底稿数；
    - ``with_regions_template``：模板别名定义态有命名区域的底稿数；
    - ``with_regions_corpus``：内嵌模板库（eCPA/鼎信诺）定义态有版式/区域的底稿数；
    - ``with_regions_total``：以上四者的并集（并集口径）；
    - ``with_cells_eadt`` / ``with_cells``：``WorkPaperData`` 有单元格的底稿数；
    - ``with_cells_exl``：``.exl`` 有数值单元格的底稿数；
    - ``with_cells_total``：两者的并集；
    - ``with_detail`` / ``with_summary`` / ``with_programs`` / ``with_note`` 口径不变；
    - ``covered`` = 并集口径下任一命中的底稿数；``empty`` = 全部未命中的底稿数。
    """
    ids, _names, _audit_items, _index_nos, flags = _coverage_flags(ledger)

    total = len(ids)
    keys = (
        "regions", "regions_eadt", "regions_exl", "regions_template", "regions_corpus",
        "regions_total",
        "cells", "cells_eadt", "cells_exl", "cells_total",
        "detail", "summary", "programs", "note",
    )
    counts = {key: sum(1 for f in flags.values() if f[key]) for key in keys}
    union_keys = ("regions_total", "cells_total", "detail", "summary", "programs", "note")
    covered = sum(1 for f in flags.values() if any(f[key] for key in union_keys))
    return {
        "kind": "workpaper_coverage",
        "total": total,
        "with_regions": counts["regions"],          # EADT 口径
        "with_regions_eadt": counts["regions_eadt"],
        "with_regions_exl": counts["regions_exl"],
        "with_regions_template": counts["regions_template"],
        "with_regions_corpus": counts["regions_corpus"],
        "with_regions_total": counts["regions_total"],
        "with_cells": counts["cells"],              # EADT 口径
        "with_cells_eadt": counts["cells_eadt"],
        "with_cells_exl": counts["cells_exl"],
        "with_cells_total": counts["cells_total"],
        "with_detail": counts["detail"],
        "with_summary": counts["summary"],
        "with_programs": counts["programs"],
        "with_note": counts["note"],
        "covered": covered,
        "empty": total - covered,
        "invariant": "covered+empty==total",
    }


# ---------------------------------------------------------------------------
# 3b. 空态底稿清单（可执行的补数路径）
# ---------------------------------------------------------------------------
def build_workpaper_gaps(ledger: Any) -> dict[str, Any]:
    """列出**六类内容全无**的底稿，并给出原因与下一步动作。

    目的：把「267 份空态」从一句统计数字变成可逐份处理的清单——
    有格式定义的底稿可直接生成空白矩阵填写；无格式的必须补数或人工编制。
    """
    ids, names, audit_items, index_nos, flags = _coverage_flags(ledger)

    formats = _extras_frame(ledger, "edt::WorkPaperFormat")
    format_ids: set[int] = set()
    if not formats.empty and "WorkPaperID" in formats.columns:
        for value in formats["WorkPaperID"]:
            try:
                format_ids.add(int(value))
            except (TypeError, ValueError):
                continue

    index = build_workpaper_index(ledger)
    builtin_ids: set[int] = set()
    if index is not None and len(index) and {"底稿ID", "是否内置"} <= set(index.columns):
        for rec in index.to_dict("records"):
            if not rec.get("是否内置"):
                continue
            try:
                builtin_ids.add(int(rec["底稿ID"]))
            except (TypeError, ValueError):
                continue

    rows: list[dict[str, Any]] = []
    for wid in ids:
        hit = flags.get(wid) or {}
        # 并集口径：EADT / .exl / 模板别名任一有区域或单元格即不算空态
        if any(hit.get(key) for key in ("regions_total", "cells_total", "detail",
                                       "summary", "programs", "note")):
            continue
        name = names.get(wid, "")
        audit_item = audit_items.get(wid, "")
        index_no = index_nos.get(wid, "")
        # 只对本底稿**适用**的数据块报缺失；内置报表等非数据类底稿不报"无明细表…"
        applicable = {
            "regions": bool(name) and wid not in builtin_ids,
            "cells": bool(name) and wid not in builtin_ids,
            "detail": bool(name) and _DETAIL_SUFFIX in name,
            "summary": bool(audit_item) or (bool(name) and "审定表" in name),
            "programs": bool(index_no),
            "note": bool(audit_item),
        }
        reasons: list[str] = []
        if applicable["cells"]:
            if not hit.get("cells_total"):
                reasons.append("WorkPaperData 与 .exl 均无该底稿单元格")
            elif not hit.get("cells_eadt"):
                reasons.append("定义态已提取但无账套值")
        if applicable["regions"]:
            if not hit.get("regions_total"):
                reasons.append("无命名区域")
            elif not hit.get("regions_eadt"):
                reasons.append("定义态已提取但无账套值")
        if applicable["summary"] and not hit.get("summary"):
            reasons.append("审计事项未命中审定表")
        if applicable["programs"] and not hit.get("programs"):
            reasons.append("索引号未命中程序表")
        if applicable["detail"] and not hit.get("detail"):
            reasons.append("底稿名未命中明细表")
        if applicable["note"] and not hit.get("note"):
            reasons.append("未命中报表附注")

        has_applicable = any(applicable.values())
        has_format = wid in format_ids and has_applicable
        if not has_applicable:
            reason = "六类数据块均不适用（内置报表等非数据类底稿）"
            action = "无需补数：本底稿不承载六类数据"
        else:
            reason = "；".join(reasons)
            if has_format:
                action = "按格式生成空白矩阵（可填写，覆盖层留痕）"
            elif not index_no:
                action = "补索引号以关联审计程序；无格式定义时人工编制"
            else:
                action = "从底稿库补数或人工编制"

        rows.append({
            "id": wid,
            "name": name,
            "index_no": index_no,
            "audit_item": audit_item,
            "applicable": applicable,
            "flags": {key: bool(hit.get(key)) for key in
                      ("regions", "cells", "regions_total", "cells_total",
                       "detail", "summary", "programs", "note")},
            "reason": reason,
            "has_format": has_format,
            "action": action,
        })

    with_format = sum(1 for row in rows if row["has_format"])
    without_format = len(rows) - with_format
    return {
        "kind": "workpaper_gaps",
        "total": len(ids),
        "empty": len(rows),
        "with_format": with_format,
        "without_format": without_format,
        "rows": rows,
        "note": (
            f"{len(rows)} 份空态底稿：{with_format} 份有格式定义，可生成空白矩阵直接填写；"
            f"{without_format} 份无格式定义，需补数或人工编制。"
        ),
    }


# ---------------------------------------------------------------------------
# 4. 勾稽核查清单
# ---------------------------------------------------------------------------
def _rule_workpaper_names(ledger: Any) -> dict[str, str]:
    """``CheckFormulaID`` → 归属底稿名（``CheckFormulaRelate`` 联 ``Workpaper``）。

    **规则表自带的 ``CheckFormula.WorkPaperID`` 是模板库编号，与项目底稿不一致**
    （实测华泰 14/14 全不符），故归属必须走 ``CheckFormulaRelate``。
    """
    relate = _extras_frame(ledger, "edt::CheckFormulaRelate")
    if relate.empty or not {"CheckFormulaID", "WorkPaperID"} <= set(relate.columns):
        return {}
    names: dict[int, str] = {}
    workpapers = getattr(ledger, "workpapers", None)
    if workpapers is not None and len(workpapers) and {"ID", "sName"} <= set(workpapers.columns):
        for rec in workpapers.to_dict("records"):
            try:
                names[int(rec["ID"])] = _text(rec.get("sName"))
            except (TypeError, ValueError):
                continue
    grouped: dict[str, list[str]] = {}
    for rec in relate.to_dict("records"):
        rid = _text(rec.get("CheckFormulaID"))
        try:
            wid = int(rec.get("WorkPaperID"))
        except (TypeError, ValueError):
            continue
        label = names.get(wid, "")
        if rid and label and label not in grouped.setdefault(rid, []):
            grouped[rid].append(label)
    return {rid: "、".join(labels) for rid, labels in grouped.items()}


def build_recon_checklist(ledger: Any) -> pd.DataFrame:
    """勾稽异常/核查清单：``ReconEngine.run_all`` -> ``generate_tasks`` 逐条。

    列：``rule_id / 名称 / 级别 / 严重度 / 期望 / 实际 / 差额 / on_fail / 证据 / 状态 / 归属底稿``。
    仅 stop/warn 级失败且 ``on_fail`` 非空者入单（由 ``generate_tasks`` 决定）。

    ``归属底稿`` 来自 ``CheckFormulaRelate``，使每条异常可以直接落到负责的底稿。
    """
    engine = ReconEngine.from_ledger(ledger)
    recon_result = engine.run_all()
    tasks = generate_tasks(recon_result)
    owners = _rule_workpaper_names(ledger)
    rows: list[dict] = []
    for task in tasks:
        evidence = task.get("evidence") or []
        rule_id = _text(task.get("rule_id"))
        rows.append(
            {
                "rule_id": rule_id,
                "名称": _text(task.get("name")),
                "级别": _text(task.get("level")),
                "严重度": _text(task.get("severity")),
                "期望": task.get("expected"),
                "实际": task.get("actual"),
                "差额": task.get("diff"),
                "on_fail": _text(task.get("on_fail")),
                "证据": " | ".join(_text(e) for e in evidence),
                "状态": _text(task.get("status")),
                "归属底稿": owners.get(rule_id.replace("ECPA-", ""), ""),
            }
        )
    frame = pd.DataFrame(rows, columns=list(RECON_CHECKLIST_COLUMNS))
    # 空清单只表示“没有需跟进任务”，绝不能解释为全部规则通过。覆盖分母
    # 必须以 coverage.summarize_coverage 的四态为准：passed/failed 属于
    # executed；status=skipped 是 not_applicable 的兼容子集，不能再次相加。
    coverage_detail = dict(getattr(recon_result, "coverage", {}) or {})
    if not coverage_detail:
        from workbench.engine.recon.coverage import summarize_coverage

        coverage_detail = summarize_coverage(getattr(recon_result, "findings", []) or [])
    executed = int(coverage_detail.get("executed", 0) or 0)
    not_applicable = int(coverage_detail.get("not_applicable", 0) or 0)
    error = int(coverage_detail.get("error", 0) or 0)
    total = int(coverage_detail.get("total", executed + not_applicable + error) or 0)
    frame.attrs["coverage"] = {
        # ReconResult 无 total 字段；blocked 是 failed 中的 stop 级数量，
        # skipped 是 not_applicable 的子集，二者均不重复计入分母。
        "total": total,
        "executed": executed,
        "passed": int(coverage_detail.get("passed", 0) or 0),
        "failed": int(coverage_detail.get("failed", 0) or 0),
        "blocked": int(getattr(recon_result, "blocked", 0) or 0),
        "skipped": int(getattr(recon_result, "skipped", 0) or 0),
        "not_applicable": not_applicable,
        "error": error,
        "coverage": coverage_detail,
    }
    return frame


# ---------------------------------------------------------------------------
# 4b. 汇总分析表（报告/导出链路）—— 转调桥接视图，单一实现
# ---------------------------------------------------------------------------
def _bridge(ledger: Any):
    """构造单库桥接（``check`` 与 ``workpaper`` 为同一账套），供汇总表转调。"""
    from workbench.engine.bridge import CrossSystemBridge

    return CrossSystemBridge(check=ledger, workpaper=ledger)


def build_profit_monthly_sheet(ledger: Any) -> pd.DataFrame:
    """底稿侧**损益月度发生额**（`F1..F12` / 全年 / 调整 / 审定全年 / 上年同比）。"""
    return _bridge(ledger).profit_monthly().frame


def _account_name_map(ledger: Any) -> dict[str, str]:
    """科目编码 → 科目名称（``accounts`` ∪ ``balances``；后到不覆盖先到）。"""
    names: dict[str, str] = {}
    for attr in ("accounts", "balances"):
        frame = getattr(ledger, attr, None)
        if frame is None or len(frame) == 0:
            continue
        if not {"AccountCode", "AccountName"} <= set(getattr(frame, "columns", [])):
            continue
        for rec in frame.to_dict("records"):
            code = _text(rec.get("AccountCode"))
            if code:
                names.setdefault(code, _text(rec.get("AccountName")))
    return names


def build_profit_trend_sheet(ledger: Any) -> pd.DataFrame:
    """损益类科目**月度发生额矩阵**（附注口径：行=科目，列=1..12 月 + 全年/审定/上年）。

    与 :func:`build_profit_monthly_sheet` 同源（``ProfitData`` + ``ProfitData_Prev``），
    只是把 ``F1..F12`` 重排为「1月..12月」并补科目名称与调整列，便于直接进附注/报表。
    """
    base = build_profit_monthly_sheet(ledger)
    if base is None or len(base) == 0:
        return pd.DataFrame()
    names = _account_name_map(ledger)
    rows: list[dict[str, Any]] = []
    for rec in base.to_dict("records"):
        code = _text(rec.get("科目编码"))
        row: dict[str, Any] = {
            "科目编码": code,
            "科目名称": names.get(code, ""),
            "方向": _text(rec.get("方向")),
        }
        for month in range(1, 13):
            row[f"{month}月"] = _num(rec.get(f"F{month}")) or 0.0
        row.update({
            "全年": _num(rec.get("全年")) or 0.0,
            "调整借": _num(rec.get("调整借")) or 0.0,
            "调整贷": _num(rec.get("调整贷")) or 0.0,
            "重分类借": _num(rec.get("重分类借")) or 0.0,
            "重分类贷": _num(rec.get("重分类贷")) or 0.0,
            "审定全年": _num(rec.get("审定全年")) or 0.0,
            "上年全年": rec.get("上年全年"),
            "同比%": rec.get("同比%"),
        })
        rows.append(row)
    return pd.DataFrame(rows)


def render_profit_trend_markdown(ledger: Any, *, top: int = 10) -> str:
    """把损益月度矩阵渲染为**附注风格 Markdown**（含口径来源与自检结论）。

    空数据返回空串（不产出空章节）；所有金额来自 :func:`build_profit_trend_sheet`，
    不做任何补零或估算。
    """
    frame = build_profit_trend_sheet(ledger)
    if frame is None or len(frame) == 0:
        return ""
    months = [f"{month}月" for month in range(1, 13)]
    lines: list[str] = [
        "## 损益类科目月度发生额（底稿侧）",
        "",
        "> 数据来源：底稿库 `ProfitData` / `ProfitData_Prev`（含账项调整与重分类）。",
        "> 与查证侧 `.ecpa` 的 `ProfitData` **不同源**，不可直接混用。",
        "",
    ]
    for label, subset in (("收入类（贷方科目）", frame[frame["方向"] == "贷"]),
                          ("成本费用类（借方科目）", frame[frame["方向"] == "借"])):
        if subset.empty:
            continue
        lines += [f"### {label}", "", "| 月份 | 发生额 |", "| --- | ---: |"]
        for month in months:
            lines.append(f"| {month} | {float(subset[month].sum()):,.2f} |")
        lines.append(f"| **全年** | **{float(subset['全年'].sum()):,.2f}** |")
        lines.append("")

    if top > 0 and len(frame):
        order = frame["全年"].abs().sort_values(ascending=False).index
        biggest = frame.loc[order].head(top)
        lines += [f"### 全年发生额前 {len(biggest)} 个科目", "",
                  "| 科目 | 名称 | 方向 | 全年 | 上年 | 同比% |",
                  "| --- | --- | --- | ---: | ---: | ---: |"]
        for rec in biggest.to_dict("records"):
            last_year = _num(rec.get("上年全年"))
            year_on_year = _num(rec.get("同比%"))
            lines.append(
                f"| {rec['科目编码']} | {rec['科目名称']} | {rec['方向']} | "
                f"{float(rec['全年']):,.2f} | "
                f"{'—' if last_year is None else f'{last_year:,.2f}'} | "
                f"{'—' if year_on_year is None else f'{year_on_year:.2f}%'} |"
            )
        lines.append("")

    month_gap = int(((frame[months].sum(axis=1) - frame["全年"]).abs() > 0.01).sum())
    adjust_gap = int(((frame["全年"] + frame["调整借"] - frame["调整贷"]
                       + frame["重分类借"] - frame["重分类贷"]
                       - frame["审定全年"]).abs() > 0.01).sum())
    lines += [
        "### 口径自检", "",
        f"- 科目数：{len(frame)}",
        f"- Σ月度 ≠ 全年 的科目数：{month_gap}",
        f"- 全年±调整 ≠ 审定全年 的科目数：{adjust_gap}",
    ]
    return "\n".join(lines)


def build_program_sheet(ledger: Any) -> pd.DataFrame:
    """**审计程序表**（``CheckListItem`` 全量，含认定/审计目标/执行状态）。"""
    return _bridge(ledger).check_programs().frame


def build_audit_note_sheet(ledger: Any) -> pd.DataFrame:
    """**审计说明模板**（``AuditNote`` 全量；占位符原样保留）。"""
    return _bridge(ledger).audit_note_templates().frame


def build_rule_workpaper_sheet(ledger: Any) -> pd.DataFrame:
    """**规则 ↔ 底稿归属**（``CheckFormulaRelate`` 全量）。"""
    return _bridge(ledger).check_formula_workpapers().frame



# ---------------------------------------------------------------------------
# 5. 导出
# ---------------------------------------------------------------------------
def xlsx_available() -> bool:
    """探测 ``openpyxl`` 是否可用（决定 xlsx 是否可落盘）。"""
    import importlib.util

    return importlib.util.find_spec("openpyxl") is not None


def export_workpapers(ledger: Any, out_dir: str | Path, formats: tuple[str, ...] = ("csv",)) -> dict:
    """把底稿数据表落盘，返回产物清单。

    产物：``审定表`` / ``底稿索引`` / ``核查清单`` / ``明细表_<底稿名>``（多文件）
    + **汇总分析表**：``损益月度发生额`` / ``审计程序表`` / ``审计说明模板`` / ``规则底稿归属``。

    - ``formats`` 含 ``"xlsx"`` 且 ``openpyxl`` 可用时写 ``.xlsx``；否则**降级为 csv**
      并在 ``notes`` 注明。
    - **空表不写文件**（避免误导性空文件），改在产物项里记 ``written=False`` + ``reason``。

    返回::

        {
          "out_dir": str, "xlsx_available": bool, "formats": [...], "notes": [...],
          "artifacts": [
             {"name","kind","path"(str|None),"rows"(int),"written"(bool),"reason"(str)}, ...
          ],
        }
    """
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)

    available = xlsx_available()
    want_xlsx = "xlsx" in tuple(formats)
    use_xlsx = want_xlsx and available
    ext = "xlsx" if use_xlsx else "csv"

    notes: list[str] = []
    if want_xlsx and not available:
        notes.append("openpyxl 不可用，xlsx 已降级为 csv")
    elif want_xlsx and available:
        notes.append("已按 xlsx（openpyxl）落盘")
    else:
        notes.append("按 csv 落盘")

    artifacts: list[dict] = []

    def _record(name: str, kind: str, frame: Optional[pd.DataFrame], stem: str) -> None:
        if frame is None or len(frame) == 0:
            reason = ""
            if frame is not None:
                reason = str(frame.attrs.get("reason") or "") or "空表"
            artifacts.append(
                {"name": name, "kind": kind, "path": None, "rows": 0,
                 "written": False, "reason": reason or "空表"}
            )
            return
        path = out / f"{stem}.{ext}"
        if use_xlsx:
            frame.to_excel(path, index=False)
        else:
            frame.to_csv(path, index=False, encoding="utf-8-sig")
        artifacts.append(
            {"name": name, "kind": kind, "path": str(path), "rows": int(len(frame)),
             "written": True, "reason": ""}
        )

    _record("审定表", "audit_summary", build_audit_summary_sheet(ledger), "审定表")
    _record("底稿索引", "workpaper_index", build_workpaper_index(ledger), "底稿索引")
    _record("核查清单", "recon_checklist", build_recon_checklist(ledger), "核查清单")
    # 汇总分析表（存量表接入报告链路）：空表不落盘
    _record("损益月度发生额", "profit_monthly",
            build_profit_monthly_sheet(ledger), "损益月度发生额")
    _record("损益月度趋势", "profit_trend",
            build_profit_trend_sheet(ledger), "损益月度趋势")
    _record("审计程序表", "program_sheet", build_program_sheet(ledger), "审计程序表")
    _record("审计说明模板", "audit_note_sheet", build_audit_note_sheet(ledger), "审计说明模板")
    _record("规则底稿归属", "rule_workpaper",
            build_rule_workpaper_sheet(ledger), "规则底稿归属")
    for sheet_name, frame in build_detail_sheets(ledger).items():
        stem = "明细表_" + _ILLEGAL_FILENAME_RE.sub("_", sheet_name)
        _record(f"明细表_{sheet_name}", "detail_sheet", frame, stem)

    return {
        "out_dir": str(out),
        "xlsx_available": available,
        "formats": [ext],
        "notes": notes,
        "artifacts": artifacts,
    }
