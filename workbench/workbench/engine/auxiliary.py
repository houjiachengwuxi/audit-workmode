# -*- coding: utf-8 -*-
"""辅助核算只读查询层（往来单位 / 客户 / 供应商 / 个人 / 部门 / 项目）。

复刻依据
--------
原版 eCPA「帐表 → 辅助帐」的交互（操作手册 §5.5）：

1. **辅助核算余额总表**：按「核算类别」下拉切换，列示该类别下
   ``科目 × 辅助项目`` 的期初 / 本期借方 / 本期贷方 / 期末余额；
2. 选中一条记录双击 → **辅助核算明细账**（固定科目 + 辅助项目）；
3. 明细账可查询、抽样、打印、输出，双击分录 → 记账凭证。

数据源优先级
------------
1. ``extras['aux_balances']``（.ecpa 的 ``ZZ_Customer`` / ``ZZ_Supplier`` /
   ``ZZ_Department`` / ``ZZ_Personal`` / ``ZZ_Item_Custom``）；
2. ``extras['wp_aux_balances']``（.eadt 底稿库 ``AccountBalanceItem``，
   维度常为合并的「往来单位」）；
3. 凭证明细的辅助列（``WLHCode`` / ``XMCode`` / ``KHCode`` / ``GYSCODE`` /
   ``BMCode`` / ``YGCode``）——仅作**显式回退**，并在 ``attrs`` 中标注口径。

诚实边界
--------
- 任何维度 / 对象 / 科目没有数据时返回空结果 + ``reason``，不以 0 或示例值填充；
- 余额取科目自然方向正值；对象合计是正负净额，不等同于报表项目；
- 明细账的逐笔余额只在**单一科目**下计算（多科目混合方向没有统一余额含义）；
- 不写账套、不执行 SQL、不修改任何源文件。
"""

from __future__ import annotations

import re
from typing import Any, Optional

import pandas as pd

__all__ = [
    "AuxiliaryError",
    "DIMENSION_ORDER",
    "aux_frame",
    "canonical_dimension",
    "dimensions",
    "objects",
    "object_summary",
    "object_ledger",
]

#: 结果行上限（与 API 层一致）
MAX_ROWS = 5000

#: 维度展示顺序（与原版「客户 / 供应商 / 项目 / 个人 / 部门」习惯一致；
#: 往来单位是 .eadt 底稿库常见的合并维度，放在首位以便优先命中）
DIMENSION_ORDER = ["往来单位", "客户", "供应商", "个人", "部门", "项目", "自定义"]

#: 原始维度名 → 规范维度名
DIMENSION_ALIASES: dict[str, str] = {
    "往来单位": "往来单位",
    "往来户": "往来单位",
    "客户": "客户",
    "客户往来": "客户",
    "customer": "客户",
    "供应商": "供应商",
    "供应商往来": "供应商",
    "supplier": "供应商",
    "个人": "个人",
    "个人往来": "个人",
    "员工": "个人",
    "职员": "个人",
    "employee": "个人",
    "部门": "部门",
    "department": "部门",
    "项目": "项目",
    "project": "项目",
    "自定义": "自定义",
    "自定义项": "自定义",
    "custom": "自定义",
}

#: 辅助余额表列名归一（.ecpa 中文列 / .eadt 英文列）
_COLUMN_CANON: dict[str, tuple[str, ...]] = {
    "维度": ("维度", "ItemTypeName", "ItemType"),
    "科目编码": ("科目编码", "AccountCode", "科目代码"),
    "科目名称": ("科目名称", "AccountName"),
    "项目编码": ("项目编码", "ItemCode", "对象编码"),
    "项目名称": ("项目名称", "ItemName", "对象名称", "往来单位",
                 "客户名称", "供应商名称"),
    "期初余额": ("期初余额", "QCYE", "QC"),
    "本期借方": ("本期借方", "JFFS", "借方发生"),
    "本期贷方": ("本期贷方", "DFFS", "贷方发生"),
    "期末余额": ("期末余额", "QMYE", "QM"),
    "方向": ("方向", "Direction"),
}

#: 凭证里可能承载辅助项目的列对（编码列, 名称列）
_VOUCHER_PAIRS: dict[str, tuple[tuple[str, str], ...]] = {
    "往来单位": (("WLHCode", "WLHName"), ("XMCode", "XMName"),
                 ("KHCode", "KHName"), ("GYSCODE", "GYSName")),
    "客户": (("KHCode", "KHName"), ("CustomerCode", "CustomerName"),
             ("WLHCode", "WLHName")),
    "供应商": (("GYSCODE", "GYSName"), ("SupplierCode", "SupplierName"),
               ("WLHCode", "WLHName")),
    "个人": (("YGCode", "YGName"), ("EmployeeCode", "EmployeeName")),
    "部门": (("BMCode", "BMName"), ("DeptCode", "DeptName")),
    "项目": (("XMCode", "XMName"), ("ProjectCode", "ProjectName")),
    "自定义": (("ItemCode", "ItemName"), ("CustomCode", "CustomName")),
}

_NUMERIC_COLUMNS = ("期初余额", "本期借方", "本期贷方", "期末余额")
_PERIOD_RE = re.compile(r"^(\d{4})-(\d{2})$")


class AuxiliaryError(RuntimeError):
    """辅助核算查询异常（参数非法 / 维度不存在）。"""


# --------------------------------------------------------------------------- #
# 基础工具
# --------------------------------------------------------------------------- #
def _text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, float) and pd.isna(value):
        return ""
    text = str(value).strip()
    return "" if text.lower() in ("nan", "none") else text


def _num(value: Any) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return 0.0
    return 0.0 if pd.isna(number) else number


def _short_code(code: str) -> str:
    """``1002-73021`` → ``73021``；其它编码原样返回。

    底稿库的 ``ItemCode`` 常带科目前缀（``科目-对象``），而凭证辅助列可能只存
    对象短码；查询时两种写法都应命中。
    """
    text = _text(code)
    if "-" in text:
        head, tail = text.split("-", 1)
        if head.isdigit() and tail:
            return tail
    return text


def _code_variants(code: str) -> set[str]:
    text = _text(code)
    if not text:
        return set()
    return {text, _short_code(text)}


def canonical_dimension(name: Any) -> str:
    """返回规范维度名；无法识别时原样返回。"""
    text = _text(name)
    if not text:
        return ""
    return DIMENSION_ALIASES.get(text, text)


def _dimension_rank(name: str) -> int:
    canonical = canonical_dimension(name)
    try:
        return DIMENSION_ORDER.index(canonical)
    except ValueError:
        return len(DIMENSION_ORDER)


def _direction_kind(value: Any) -> str:
    text = _text(value)
    if text in ("贷", "贷方", "C", "credit"):
        return "贷"
    return "借"


def _account_direction(ledger: Any, account_code: str) -> str:
    """从科目表 / 余额表取科目方向（辅助余额表无 Direction 时的兜底）。"""
    code = _text(account_code)
    if not code:
        return "借"
    for attr in ("accounts", "balances"):
        frame = getattr(ledger, attr, None)
        if not isinstance(frame, pd.DataFrame) or frame.empty:
            continue
        if "AccountCode" not in frame.columns:
            continue
        hit = frame[frame["AccountCode"].map(_text) == code]
        if hit.empty:
            continue
        for column in ("Direction", "方向"):
            if column in hit.columns:
                direction = _text(hit.iloc[0].get(column))
                if direction:
                    return _direction_kind(direction)
    return "借"


def _empty(columns: list[str], reason: str, **attrs: Any) -> dict[str, Any]:
    return {
        "columns": columns,
        "rows": [],
        "total": 0,
        "returned": 0,
        "truncated": False,
        "attrs": attrs,
        "notes": [reason] if reason else [],
        "empty_reason": reason,
    }


def _frame_payload(frame: pd.DataFrame, reason: str = "", **attrs: Any) -> dict[str, Any]:
    columns = [str(c) for c in frame.columns]
    total = int(len(frame))
    rows = frame.head(MAX_ROWS).to_dict(orient="records") if total else []
    return {
        "columns": columns,
        "rows": rows,
        "total": total,
        "returned": len(rows),
        "truncated": total > len(rows),
        "attrs": attrs,
        "notes": [reason] if reason else [],
        "empty_reason": "" if total else (reason or "引擎未返回数据"),
    }


# --------------------------------------------------------------------------- #
# 数据加载与归一
# --------------------------------------------------------------------------- #
def _normalize(frame: pd.DataFrame) -> pd.DataFrame:
    if not isinstance(frame, pd.DataFrame) or frame.empty:
        return pd.DataFrame()
    rename: dict[str, str] = {}
    for target, aliases in _COLUMN_CANON.items():
        if target in frame.columns:
            continue
        source = next((a for a in aliases if a in frame.columns), None)
        if source is not None:
            rename[source] = target
    out = frame.rename(columns=rename).copy()

    # 维度缺失时按 ItemTypeName / ItemType 补；仍无则标记为往来单位
    if "维度" not in out.columns:
        out["维度"] = "往来单位"
    out["维度"] = out["维度"].map(_text)
    if (out["维度"] == "").any():
        if "ItemTypeName" in frame.columns:
            fallback = frame["ItemTypeName"].map(_text)
        elif "ItemType" in frame.columns:
            fallback = frame["ItemType"].map(
                lambda value: "往来单位" if "Item" in _text(value) else _text(value))
        else:
            fallback = pd.Series(["往来单位"] * len(out), index=out.index)
        out.loc[out["维度"] == "", "维度"] = fallback[out["维度"] == ""]

    # 项目编码/名称
    if "项目编码" not in out.columns:
        out["项目编码"] = ""
    if "项目名称" not in out.columns:
        out["项目名称"] = ""
    out["项目编码"] = out["项目编码"].map(_text)
    out["项目名称"] = out["项目名称"].map(_text)

    # '*' 是原版"全部"汇总哨兵，纳入会与明细双计
    out = out[~out["项目编码"].isin(["", "*"])].copy()
    if out.empty:
        return out

    # 科目编码/名称
    if "科目编码" not in out.columns:
        out["科目编码"] = ""
    if "科目名称" not in out.columns:
        out["科目名称"] = ""
    out["科目编码"] = out["科目编码"].map(_text)
    out["科目名称"] = out["科目名称"].map(_text)

    # 数值列
    for column in _NUMERIC_COLUMNS:
        if column not in out.columns:
            out[column] = 0.0
        out[column] = pd.to_numeric(out[column], errors="coerce").fillna(0.0)

    # 方向
    if "方向" not in out.columns:
        out["方向"] = ""
    out["方向"] = out["方向"].map(_text)

    # 短编码，便于与凭证辅助列匹配
    out["对象短编码"] = out["项目编码"].map(_short_code)
    out["规范维度"] = out["维度"].map(canonical_dimension)

    # 月度发生列（底稿库有 J1..J12 / D1..D12；.ecpa 无）
    for month in range(1, 13):
        for prefix in ("J", "D"):
            column = f"{prefix}{month}"
            if column in out.columns:
                out[column] = pd.to_numeric(out[column], errors="coerce").fillna(0.0)
    return out.reset_index(drop=True)


def aux_frame(ledger: Any) -> tuple[pd.DataFrame, str]:
    """取辅助核算余额表（归一后）及数据源标识。"""
    extras = getattr(ledger, "extras", None)
    if not isinstance(extras, dict):
        return pd.DataFrame(), ""
    for key in ("aux_balances", "wp_aux_balances"):
        frame = extras.get(key)
        if isinstance(frame, pd.DataFrame) and not frame.empty:
            normalized = _normalize(frame)
            if not normalized.empty:
                return normalized, f"账套辅助核算余额表（{key}）"
    return pd.DataFrame(), ""


def _archive_items(ledger: Any) -> pd.DataFrame:
    """辅助对象档案（``extras['aux_items']``），用于补全无余额的档案对象。"""
    extras = getattr(ledger, "extras", None)
    if not isinstance(extras, dict):
        return pd.DataFrame(columns=["维度", "项目编码", "项目名称"])
    frame = extras.get("aux_items")
    if not isinstance(frame, pd.DataFrame) or frame.empty:
        return pd.DataFrame(columns=["维度", "项目编码", "项目名称"])
    rename: dict[str, str] = {}
    for target, aliases in {
        "维度": ("维度", "Dimension"),
        "项目编码": ("项目编码", "ItemCode", "Code"),
        "项目名称": ("项目名称", "ItemName", "Name"),
    }.items():
        if target in frame.columns:
            continue
        source = next((alias for alias in aliases if alias in frame.columns), None)
        if source is not None:
            rename[source] = target
    out = frame.rename(columns=rename).copy()
    if not {"维度", "项目编码"}.issubset(out.columns):
        return pd.DataFrame(columns=["维度", "项目编码", "项目名称"])
    if "项目名称" not in out.columns:
        out["项目名称"] = ""
    out["维度"] = out["维度"].map(_text)
    out["项目编码"] = out["项目编码"].map(_text)
    out["项目名称"] = out["项目名称"].map(_text)
    out = out[(out["维度"] != "") & (out["项目编码"] != "") & (out["项目编码"] != "*")]
    out["规范维度"] = out["维度"].map(canonical_dimension)
    return out[["维度", "规范维度", "项目编码", "项目名称"]].drop_duplicates(
        subset=["维度", "项目编码"]).reset_index(drop=True)


def _archive_names(ledger: Any, dimension: str) -> dict[str, str]:
    frame = _archive_items(ledger)
    if frame.empty:
        return {}
    target = canonical_dimension(dimension)
    sub = frame[frame["规范维度"].map(canonical_dimension) == target]
    return {row["项目编码"]: row["项目名称"] for _, row in sub.iterrows()}


# --------------------------------------------------------------------------- #
# 凭证辅助列匹配
# --------------------------------------------------------------------------- #
def _object_code_set(frame: pd.DataFrame) -> set[str]:
    codes: set[str] = set()
    for value in frame.get("项目编码", []):
        codes |= _code_variants(_text(value))
    return {code for code in codes if code}


def _voucher_pair(ledger: Any, dimension: str,
                  object_codes: set[str]) -> Optional[tuple[str, str]]:
    """在凭证列中选出与该维度辅助对象**交集最大**的编码/名称列对。"""
    vouchers = getattr(ledger, "vouchers", None)
    if not isinstance(vouchers, pd.DataFrame) or vouchers.empty:
        return None
    pairs = _VOUCHER_PAIRS.get(canonical_dimension(dimension), ())
    best: Optional[tuple[str, str]] = None
    best_score = 0
    for code_col, name_col in pairs:
        if code_col not in vouchers.columns:
            continue
        values = {
            _text(value) for value in vouchers[code_col].dropna().tolist()
        }
        values.discard("")
        if not values:
            continue
        score = len(values & object_codes)
        if score > best_score:
            best, best_score = (code_col, name_col), score
    if best is not None:
        return best
    # 无交集时仍选第一个有**非空取值**的列对，用于"凭证有辅助列但对象不在余额表"的如实回退
    for code_col, name_col in pairs:
        if code_col not in vouchers.columns:
            continue
        values = {_text(value) for value in vouchers[code_col].dropna().tolist()}
        values.discard("")
        if values:
            return code_col, name_col
    return None


def _voucher_object_codes(ledger: Any, dimension: str,
                          object_codes: set[str]) -> tuple[pd.DataFrame, Optional[tuple[str, str]]]:
    """返回带 ``_对象编码`` 归一列的凭证副本。"""
    vouchers = getattr(ledger, "vouchers", None)
    if not isinstance(vouchers, pd.DataFrame) or vouchers.empty:
        return pd.DataFrame(), None
    pair = _voucher_pair(ledger, dimension, object_codes)
    if pair is None:
        return pd.DataFrame(), None
    code_col, _name_col = pair
    mapping: dict[str, str] = {}
    for code in object_codes:
        mapping.setdefault(code, code)
    # 允许凭证用短码命中余额表全码
    for code in object_codes:
        short = _short_code(code)
        if short and short != code:
            mapping.setdefault(short, code)
    frame = vouchers.copy()
    frame["_对象编码"] = frame[code_col].map(lambda value: mapping.get(_text(value), ""))
    frame = frame[frame["_对象编码"] != ""]
    return frame, pair


def _voucher_stats(ledger: Any, dimension: str,
                   object_codes: set[str]) -> dict[str, dict[str, Any]]:
    """按对象统计凭证张数与日期范围；无辅助列返回空字典。"""
    frame, _pair = _voucher_object_codes(ledger, dimension, object_codes)
    if frame.empty:
        return {}
    frame = frame.copy()
    frame["_日期"] = pd.to_datetime(frame.get("Date"), errors="coerce")
    out: dict[str, dict[str, Any]] = {}
    for code, part in frame.groupby("_对象编码", sort=False):
        dates = part["_日期"].dropna()
        out[str(code)] = {
            "凭证张数": int(part["VoucherID"].nunique()) if "VoucherID" in part.columns else int(len(part)),
            "最早日期": dates.min().strftime("%Y-%m-%d") if not dates.empty else "",
            "最晚日期": dates.max().strftime("%Y-%m-%d") if not dates.empty else "",
        }
    return out


# --------------------------------------------------------------------------- #
# 1. 维度目录
# --------------------------------------------------------------------------- #
def dimensions(ledger: Any) -> dict[str, Any]:
    """可用辅助核算维度（含对象数 / 科目数 / 余额合计 / 数据源）。"""
    frame, source = aux_frame(ledger)
    rows: list[dict[str, Any]] = []
    if not frame.empty:
        for raw_dim, part in frame.groupby("维度", sort=False):
            canonical = canonical_dimension(raw_dim)
            objects_count = int(part["项目编码"].nunique())
            account_count = int(part["科目编码"].nunique())
            rows.append({
                "维度": _text(raw_dim),
                "规范维度": canonical,
                "对象数": objects_count,
                "科目数": account_count,
                "明细行数": int(len(part)),
                "期初余额": round(float(part["期初余额"].sum()), 2),
                "本期借方": round(float(part["本期借方"].sum()), 2),
                "本期贷方": round(float(part["本期贷方"].sum()), 2),
                "期末余额": round(float(part["期末余额"].sum()), 2),
                "数据源": source,
                "可用": True,
            })
        # 补全"只有档案、没有余额行"的维度，并把对象数改为档案∪余额的并集
        archive = _archive_items(ledger)
        if not archive.empty:
            by_dim: dict[str, set[str]] = {}
            for _, item in archive.iterrows():
                by_dim.setdefault(item["规范维度"], set()).add(item["项目编码"])
            existing = {canonical_dimension(row["维度"]): row for row in rows}
            for dim, codes in by_dim.items():
                if dim in existing:
                    row = existing[dim]
                    aux_codes = set(frame[
                        frame["维度"].map(canonical_dimension) == dim
                    ]["项目编码"].map(_text))
                    row["档案对象数"] = len(codes)
                    row["对象数"] = len(aux_codes | codes)
                else:
                    rows.append({
                        "维度": dim,
                        "规范维度": dim,
                        "对象数": len(codes),
                        "档案对象数": len(codes),
                        "科目数": 0,
                        "明细行数": 0,
                        "期初余额": 0.0,
                        "本期借方": 0.0,
                        "本期贷方": 0.0,
                        "期末余额": 0.0,
                        "数据源": source + " + 辅助档案",
                        "可用": True,
                    })
        rows.sort(key=lambda item: (_dimension_rank(item["维度"]), item["维度"]))
        return {
            "total": len(rows),
            "dimensions": rows,
            "source": source,
            "notes": [
                "维度由账套辅助核算余额表实际取值决定；不同财务软件启用的维度不同",
                "往来单位是 .eadt 底稿库常见的合并维度（可能同时包含客户/供应商）",
            ],
            "empty_reason": "",
        }

    # 回退：从凭证辅助列探查
    vouchers = getattr(ledger, "vouchers", None)
    if isinstance(vouchers, pd.DataFrame) and not vouchers.empty:
        for dimension, pairs in _VOUCHER_PAIRS.items():
            for code_col, name_col in pairs:
                if code_col not in vouchers.columns or not bool(vouchers[code_col].notna().any()):
                    continue
                values = {_text(value) for value in vouchers[code_col].dropna().tolist()}
                values.discard("")
                if not values:
                    continue
                rows.append({
                    "维度": dimension,
                    "规范维度": dimension,
                    "对象数": len(values),
                    "科目数": int(vouchers["AccountCode"].nunique())
                    if "AccountCode" in vouchers.columns else 0,
                    "明细行数": int(len(vouchers)),
                    "期初余额": 0.0,
                    "本期借方": 0.0,
                    "本期贷方": 0.0,
                    "期末余额": 0.0,
                    "数据源": f"凭证明细辅助列（{code_col}，回退口径）",
                    "可用": True,
                })
                break
    if rows:
        rows.sort(key=lambda item: (_dimension_rank(item["维度"]), item["维度"]))
        return {
            "total": len(rows),
            "dimensions": rows,
            "source": "凭证明细辅助列（回退口径）",
            "notes": [
                "账套无辅助核算余额表，以下维度由凭证明细辅助列探查得出",
                "回退口径无期初余额，余额列显示 0，不代表真实期初",
            ],
            "empty_reason": "",
        }
    return {
        "total": 0,
        "dimensions": [],
        "source": "",
        "notes": ["账套既无辅助核算余额表，凭证也无辅助列（WLH/XM/KH/GYS/BM/YG）"],
        "empty_reason": "账套无辅助核算数据",
    }


# --------------------------------------------------------------------------- #
# 2. 对象余额列表
# --------------------------------------------------------------------------- #
def _match_dimension(frame: pd.DataFrame, dimension: str) -> pd.DataFrame:
    if frame.empty:
        return frame
    target = canonical_dimension(dimension)
    raw = _text(dimension)
    mask = frame["维度"].map(canonical_dimension).eq(target) | frame["维度"].eq(raw)
    return frame[mask]


def objects(ledger: Any, dimension: str, query: str = "",
            limit: int = MAX_ROWS) -> dict[str, Any]:
    """某维度下的辅助对象余额列表（按期末余额绝对值降序）。"""
    if not _text(dimension):
        raise AuxiliaryError("缺少辅助核算维度（?dim=）")
    limit = max(1, min(int(limit or MAX_ROWS), MAX_ROWS))
    frame, source = aux_frame(ledger)
    if frame.empty:
        return _objects_from_vouchers(ledger, dimension, query, limit)

    part = _match_dimension(frame, dimension)
    if part.empty:
        archive = _archive_names(ledger, dimension)
        if archive:
            columns = ["对象编码", "对象短编码", "对象名称", "科目数", "凭证张数",
                       "期初余额", "本期借方", "本期贷方", "期末余额",
                       "方向", "使用科目", "最早日期", "最晚日期"]
            rows = [
                {
                    "对象编码": code, "对象短编码": _short_code(code),
                    "对象名称": name, "科目数": 0, "凭证张数": 0,
                    "期初余额": 0.0, "本期借方": 0.0, "本期贷方": 0.0,
                    "期末余额": 0.0, "方向": "", "使用科目": "",
                    "最早日期": "", "最晚日期": "",
                }
                for code, name in sorted(archive.items())
            ]
            return {
                "columns": columns, "rows": rows, "total": len(rows),
                "returned": len(rows), "truncated": False,
                "attrs": {"维度": _text(dimension),
                           "规范维度": canonical_dimension(dimension),
                           "对象数": len(rows), "数据源": "辅助对象档案（无余额行）"},
                "notes": ["该维度仅有辅助对象档案，没有余额行；金额 0 不代表无发生",
                          "可在原版或接口数据中确认该维度是否启用余额核算"],
                "empty_reason": "",
            }
        available = sorted(set(frame["维度"].map(_text)), key=_dimension_rank)
        note = f"账套无「{_text(dimension)}」维度的辅助核算余额"
        if _text(dimension) in ("客户", "供应商", "个人") and "往来单位" in available:
            note += ("；本账套仅有合并的「往来单位」维度（不单独区分客户/供应商/个人），"
                     "请切换维度查看")
        return _empty(
            ["对象编码", "对象短编码", "对象名称", "科目数", "凭证张数",
             "期初余额", "本期借方", "本期贷方", "期末余额", "最早日期", "最晚日期"],
            note, dimension=_text(dimension),
            可选维度=available, 数据源=source,
        )

    grouped = (
        part.groupby(["项目编码", "项目名称"], dropna=False)
        .agg(
            科目数=("科目编码", "nunique"),
            期初余额=("期初余额", "sum"),
            本期借方=("本期借方", "sum"),
            本期贷方=("本期贷方", "sum"),
            期末余额=("期末余额", "sum"),
            方向=("方向", lambda values: _direction_label(values)),
            使用科目=("科目名称", lambda values: "、".join(
                [v for v in dict.fromkeys(_text(x) for x in values) if v][:5])),
        )
        .reset_index()
    )
    grouped["对象短编码"] = grouped["项目编码"].map(_short_code)

    stats = _voucher_stats(ledger, dimension, _object_code_set(part))
    grouped["凭证张数"] = grouped["项目编码"].map(
        lambda code: int(stats.get(str(code), {}).get("凭证张数", 0)))
    grouped["最早日期"] = grouped["项目编码"].map(
        lambda code: stats.get(str(code), {}).get("最早日期", ""))
    grouped["最晚日期"] = grouped["项目编码"].map(
        lambda code: stats.get(str(code), {}).get("最晚日期", ""))

    # 补全"只有档案、没有余额行"的对象（金额 0，不做任何推断）
    archive = _archive_names(ledger, dimension)
    if archive:
        existing = set(grouped["项目编码"].map(_text)) | set(
            grouped["项目编码"].map(_short_code))
        missing = [(code, name) for code, name in archive.items()
                   if code not in existing and _short_code(code) not in existing]
        if missing:
            extra = pd.DataFrame([
                {
                    "项目编码": code, "项目名称": name, "科目数": 0,
                    "期初余额": 0.0, "本期借方": 0.0, "本期贷方": 0.0,
                    "期末余额": 0.0, "方向": "", "使用科目": "",
                    "对象短编码": _short_code(code), "凭证张数": 0,
                    "最早日期": "", "最晚日期": "",
                }
                for code, name in missing
            ])
            grouped = pd.concat([grouped, extra], ignore_index=True)

    keyword = _text(query).lower()
    if keyword:
        grouped = grouped[
            grouped["项目编码"].map(_text).str.lower().str.contains(keyword, regex=False)
            | grouped["对象短编码"].map(_text).str.lower().str.contains(keyword, regex=False)
            | grouped["项目名称"].map(_text).str.lower().str.contains(keyword, regex=False)
        ]

    for column in _NUMERIC_COLUMNS:
        grouped[column] = pd.to_numeric(grouped[column], errors="coerce").fillna(0.0).round(2)
    grouped = grouped.sort_values(
        "期末余额", key=lambda series: series.abs(), ascending=False).reset_index(drop=True)

    columns = ["对象编码", "对象短编码", "对象名称", "科目数", "凭证张数",
               "期初余额", "本期借方", "本期贷方", "期末余额",
               "方向", "使用科目", "最早日期", "最晚日期"]
    out = grouped.rename(columns={"项目编码": "对象编码", "项目名称": "对象名称"})
    out = out[[c for c in columns if c in out.columns]]
    total = int(len(out))
    rows = out.head(limit).to_dict(orient="records")
    available = sorted(set(frame["维度"].map(_text)), key=_dimension_rank)
    return {
        "columns": columns,
        "rows": rows,
        "total": total,
        "returned": len(rows),
        "truncated": total > len(rows),
        "attrs": {
            "维度": _text(dimension),
            "规范维度": canonical_dimension(dimension),
            "对象数": total,
            "可选维度": available,
            "期末余额合计": round(float(out["期末余额"].sum()), 2) if total else 0.0,
            "数据源": source,
            "口径": "科目自然方向正值；对象合计为正负净额",
        },
        "notes": [
            "余额来自辅助核算余额表（期初/本期借贷/期末），不是报表项目",
            "凭证张数按凭证ID去重；为 0 表示凭证未携带该辅助维度列，非无发生额",
            "双击对象可查看该对象的分科目余额与辅助明细账",
        ],
        "empty_reason": "" if total else "该维度下没有辅助核算余额行",
    }


def _direction_label(values: Any) -> str:
    kinds = {_direction_kind(value) for value in values if _text(value)}
    if not kinds:
        return ""
    if len(kinds) == 1:
        return "借方" if "借" in kinds else "贷方"
    return "混合"


def _date_text(value: Any) -> str:
    try:
        return value.strftime("%Y-%m-%d") if not pd.isna(value) else ""
    except (AttributeError, ValueError):
        return ""


def _objects_from_vouchers(ledger: Any, dimension: str, query: str,
                           limit: int) -> dict[str, Any]:
    """凭证回退口径：直接从辅助列汇总对象，无期初余额。"""
    columns = ["对象编码", "对象短编码", "对象名称", "科目数", "凭证张数",
               "期初余额", "本期借方", "本期贷方", "期末余额",
               "方向", "使用科目", "最早日期", "最晚日期"]
    vouchers = getattr(ledger, "vouchers", None)
    if not isinstance(vouchers, pd.DataFrame) or vouchers.empty:
        return _empty(columns, "账套无辅助核算余额表，也无凭证表",
                      dimension=_text(dimension), 数据源="")
    pair = _voucher_pair(ledger, dimension, set())
    if pair is None:
        return _empty(
            columns,
            f"账套无辅助核算余额表，凭证也未携带「{canonical_dimension(dimension)}」辅助列",
            dimension=_text(dimension), 数据源="",
        )
    code_col, name_col = pair
    frame = vouchers.copy()
    frame["_对象编码"] = frame[code_col].map(_text)
    frame = frame[frame["_对象编码"] != ""].copy()
    if frame.empty:
        return _empty(columns, f"凭证辅助列 {code_col} 全为空",
                      dimension=_text(dimension), 数据源="")
    if name_col not in frame.columns:
        frame[name_col] = ""
    frame["_日期"] = pd.to_datetime(frame.get("Date"), errors="coerce")
    agg: dict[str, Any] = {
        "科目数": ("AccountCode", "nunique"),
        "本期借方": ("JF", "sum"),
        "本期贷方": ("DF", "sum"),
        "最早": ("_日期", "min"),
        "最晚": ("_日期", "max"),
    }
    if "VoucherID" in frame.columns:
        agg["凭证张数"] = ("VoucherID", "nunique")
    grouped = (
        frame.groupby(["_对象编码", name_col], dropna=False)
        .agg(**agg)
        .reset_index()
        .rename(columns={"_对象编码": "对象编码", name_col: "对象名称"})
    )
    if "凭证张数" not in grouped.columns:
        grouped["凭证张数"] = 0
    grouped["对象短编码"] = grouped["对象编码"].map(_short_code)
    grouped["期初余额"] = 0.0
    grouped["期末余额"] = (
        pd.to_numeric(grouped["本期借方"], errors="coerce").fillna(0)
        - pd.to_numeric(grouped["本期贷方"], errors="coerce").fillna(0)
    ).round(2)
    grouped["本期借方"] = pd.to_numeric(
        grouped["本期借方"], errors="coerce").fillna(0).round(2)
    grouped["本期贷方"] = pd.to_numeric(
        grouped["本期贷方"], errors="coerce").fillna(0).round(2)
    grouped["方向"] = ""
    grouped["使用科目"] = ""
    grouped["最早日期"] = grouped["最早"].map(_date_text)
    grouped["最晚日期"] = grouped["最晚"].map(_date_text)

    keyword = _text(query).lower()
    if keyword:
        grouped = grouped[
            grouped["对象编码"].map(_text).str.lower().str.contains(keyword, regex=False)
            | grouped["对象短编码"].map(_text).str.lower().str.contains(keyword, regex=False)
            | grouped["对象名称"].map(_text).str.lower().str.contains(keyword, regex=False)
        ]
    grouped = grouped.sort_values(
        "期末余额", key=lambda series: series.abs(), ascending=False).reset_index(drop=True)
    total = int(len(grouped))
    rows = grouped[[c for c in columns if c in grouped.columns]].head(limit).to_dict("records")
    return {
        "columns": columns,
        "rows": rows,
        "total": total,
        "returned": len(rows),
        "truncated": total > len(rows),
        "attrs": {
            "维度": _text(dimension),
            "规范维度": canonical_dimension(dimension),
            "对象数": total,
            "期末余额合计": round(float(grouped["期末余额"].sum()), 2) if total else 0.0,
            "数据源": f"凭证明细辅助列（{code_col}，回退口径）",
            "口径": "无期初余额；期末 = 借方发生 − 贷方发生",
        },
        "notes": [
            "账套无辅助核算余额表，本列表由凭证明细辅助列汇总（回退口径）",
            "回退口径没有期初余额，期初列固定为 0；期末为借贷净发生，不等同于真实期末余额",
        ],
        "empty_reason": "" if total else "凭证辅助列无有效对象",
    }


# --------------------------------------------------------------------------- #
# 3. 单对象汇总（科目余额 + 月度发生）
# --------------------------------------------------------------------------- #
def _object_part(frame: pd.DataFrame, dimension: str, code: str) -> pd.DataFrame:
    part = _match_dimension(frame, dimension)
    if part.empty:
        return part
    variants = _code_variants(code)
    mask = part["项目编码"].map(
        lambda value: _text(value) in variants or _short_code(_text(value)) in variants)
    return part[mask]


def _summary_from_vouchers(ledger: Any, dimension: str, code: str) -> dict[str, Any]:
    """凭证回退口径的单对象汇总（无期初余额）。"""
    account_columns = ["科目编码", "科目名称", "期初余额", "本期借方",
                       "本期贷方", "期末余额", "方向"]
    monthly_columns = ["月份", "借方发生", "贷方发生", "净发生"]
    vouchers = getattr(ledger, "vouchers", None)
    if not isinstance(vouchers, pd.DataFrame) or vouchers.empty:
        return {
            "dimension": _text(dimension), "code": _text(code), "name": "",
            "profile": {},
            "accounts": _empty(account_columns, "账套无凭证表"),
            "monthly": _empty(monthly_columns, "账套无凭证表"),
            "notes": ["账套无辅助核算余额表，也无凭证表"],
            "empty_reason": "账套无辅助核算余额表，也无凭证表",
        }
    pair = _voucher_pair(ledger, dimension, _code_variants(code))
    if pair is None:
        return {
            "dimension": _text(dimension), "code": _text(code), "name": "",
            "profile": {},
            "accounts": _empty(account_columns, "凭证未携带辅助列"),
            "monthly": _empty(monthly_columns, "凭证未携带辅助列"),
            "notes": [f"凭证未携带「{canonical_dimension(dimension)}」辅助列"],
            "empty_reason": "凭证未携带辅助列",
        }
    code_col, name_col = pair
    variants = _code_variants(code)
    frame = vouchers.copy()
    frame["_对象编码"] = frame[code_col].map(_text)
    frame = frame[frame["_对象编码"].map(lambda value: value in variants)].copy()
    if frame.empty:
        return {
            "dimension": _text(dimension), "code": _text(code), "name": "",
            "profile": {},
            "accounts": _empty(account_columns, f"凭证中未找到辅助对象 {code}"),
            "monthly": _empty(monthly_columns, f"凭证中未找到辅助对象 {code}"),
            "notes": [f"凭证辅助列 {code_col} 中未找到 {code}"],
            "empty_reason": f"凭证中未找到辅助对象 {code}",
        }
    frame["_日期"] = pd.to_datetime(frame.get("Date"), errors="coerce")
    name = _text(frame.iloc[0].get(name_col))
    accounts = (
        frame.groupby(["AccountCode", "AccountName"], dropna=False)
        .agg(本期借方=("JF", "sum"), 本期贷方=("DF", "sum"))
        .reset_index()
        .rename(columns={"AccountCode": "科目编码", "AccountName": "科目名称"})
    )
    accounts["期初余额"] = 0.0
    accounts["期末余额"] = (
        pd.to_numeric(accounts["本期借方"], errors="coerce").fillna(0)
        - pd.to_numeric(accounts["本期贷方"], errors="coerce").fillna(0)
    ).round(2)
    for column in ("本期借方", "本期贷方"):
        accounts[column] = pd.to_numeric(
            accounts[column], errors="coerce").fillna(0).round(2)
    accounts["方向"] = ""
    accounts = accounts[account_columns].sort_values(
        "期末余额", key=lambda series: series.abs(), ascending=False).reset_index(drop=True)

    monthly = (
        frame[frame["_日期"].notna()]
        .assign(月份=lambda data: data["_日期"].dt.strftime("%Y-%m"))
        .groupby("月份", sort=True)
        .agg(借方发生=("JF", "sum"), 贷方发生=("DF", "sum"))
        .reset_index()
    )
    if monthly.empty:
        monthly = pd.DataFrame(columns=monthly_columns)
    else:
        monthly["借方发生"] = pd.to_numeric(
            monthly["借方发生"], errors="coerce").fillna(0).round(2)
        monthly["贷方发生"] = pd.to_numeric(
            monthly["贷方发生"], errors="coerce").fillna(0).round(2)
        monthly["净发生"] = (monthly["借方发生"] - monthly["贷方发生"]).round(2)
        monthly = monthly[monthly_columns]

    dates = frame["_日期"].dropna()
    profile = {
        "维度": _text(dimension),
        "规范维度": canonical_dimension(dimension),
        "对象编码": _text(code),
        "对象短编码": _short_code(code),
        "对象名称": name,
        "科目数": int(accounts["科目编码"].nunique()),
        "余额行数": int(len(frame)),
        "期初余额": 0.0,
        "本期借方": round(float(accounts["本期借方"].sum()), 2),
        "本期贷方": round(float(accounts["本期贷方"].sum()), 2),
        "期末余额": round(float(accounts["期末余额"].sum()), 2),
        "凭证张数": int(frame["VoucherID"].nunique())
        if "VoucherID" in frame.columns else int(len(frame)),
        "最早日期": dates.min().strftime("%Y-%m-%d") if not dates.empty else "",
        "最晚日期": dates.max().strftime("%Y-%m-%d") if not dates.empty else "",
        "数据源": f"凭证明细辅助列（{code_col}，回退口径）",
    }
    return {
        "dimension": _text(dimension),
        "code": _text(code),
        "name": name,
        "profile": profile,
        "accounts": _frame_payload(accounts, "该对象无分科目发生",
                                   科目数=int(accounts["科目编码"].nunique()),
                                   期末余额合计=profile["期末余额"]),
        "monthly": _frame_payload(monthly, "无月度发生数据"),
        "notes": [
            "账套无辅助核算余额表，本结果为凭证明细辅助列汇总（回退口径）",
            "无期初余额；期末 = 借方发生 − 贷方发生，仅供逐笔核对",
        ],
        "empty_reason": "",
    }


def object_summary(ledger: Any, dimension: str, code: str) -> dict[str, Any]:
    """单个辅助对象的档案、分科目余额、月度发生。"""
    if not _text(dimension):
        raise AuxiliaryError("缺少辅助核算维度（?dim=）")
    if not _text(code):
        raise AuxiliaryError("缺少辅助对象编码（?code=）")
    frame, source = aux_frame(ledger)
    if frame.empty:
        return _summary_from_vouchers(ledger, dimension, code)

    part = _object_part(frame, dimension, code)
    if part.empty:
        archive = _archive_names(ledger, dimension)
        matched = {key: value for key, value in archive.items()
                   if key in _code_variants(code) or _short_code(key) in _code_variants(code)}
        if matched:
            full_code = next(iter(matched))
            name = matched[full_code]
            return {
                "dimension": _text(dimension),
                "code": full_code,
                "name": name,
                "profile": {
                    "维度": _text(dimension),
                    "规范维度": canonical_dimension(dimension),
                    "对象编码": full_code,
                    "对象短编码": _short_code(full_code),
                    "对象名称": name,
                    "科目数": 0, "余额行数": 0,
                    "期初余额": 0.0, "本期借方": 0.0,
                    "本期贷方": 0.0, "期末余额": 0.0,
                    "凭证张数": 0, "最早日期": "", "最晚日期": "",
                    "数据源": "辅助对象档案（无余额行）",
                },
                "accounts": _empty(["科目编码", "科目名称", "期初余额", "本期借方",
                                    "本期贷方", "期末余额", "方向"],
                                   "该对象仅有辅助档案，没有余额行"),
                "monthly": _empty(["月份", "借方发生", "贷方发生", "净发生"],
                                  "该对象仅有辅助档案，没有余额行"),
                "notes": ["该对象仅有辅助对象档案，没有辅助余额行；金额 0 不代表无发生",
                          "可在原版或接口数据中确认该对象是否发生业务"],
                "empty_reason": "",
            }
        available = sorted(set(frame["维度"].map(_text)), key=_dimension_rank)
        return {
            "dimension": _text(dimension),
            "code": _text(code),
            "name": "",
            "profile": {},
            "accounts": _empty(["科目编码", "科目名称", "期初余额", "本期借方",
                                "本期贷方", "期末余额", "方向"],
                               f"未找到辅助对象 {code}"),
            "monthly": _empty(["月份", "借方发生", "贷方发生", "净发生"],
                              f"未找到辅助对象 {code}"),
            "notes": [f"未找到辅助对象 {code}",
                      f"可选维度：{'、'.join(available) or '无'}"],
            "empty_reason": f"未找到辅助对象 {code}",
        }

    full_code = _text(part.iloc[0]["项目编码"])
    name = _text(part.iloc[0]["项目名称"])
    accounts = (
        part.groupby(["科目编码", "科目名称"], dropna=False)
        .agg(
            期初余额=("期初余额", "sum"),
            本期借方=("本期借方", "sum"),
            本期贷方=("本期贷方", "sum"),
            期末余额=("期末余额", "sum"),
            方向=("方向", lambda values: _direction_label(values)),
        )
        .reset_index()
        .rename(columns={"科目编码": "科目编码", "科目名称": "科目名称"})
    )
    for column in _NUMERIC_COLUMNS:
        accounts[column] = pd.to_numeric(
            accounts[column], errors="coerce").fillna(0.0).round(2)
    accounts = accounts.sort_values(
        "期末余额", key=lambda series: series.abs(), ascending=False).reset_index(drop=True)
    # 辅助余额表没有 Direction 时，用科目表兜底（否则界面方向为空）
    if "方向" in accounts.columns:
        accounts["方向"] = [
            _text(value) or ("借方" if _account_direction(ledger, code) == "借" else "贷方")
            for value, code in zip(accounts["方向"], accounts["科目编码"])
        ]
    accounts = accounts[["科目编码", "科目名称", "期初余额", "本期借方",
                         "本期贷方", "期末余额", "方向"]]

    stats = _voucher_stats(ledger, dimension, _object_code_set(part))
    stat = stats.get(full_code, {})
    profile = {
        "维度": _text(part.iloc[0]["维度"]),
        "规范维度": canonical_dimension(part.iloc[0]["维度"]),
        "对象编码": full_code,
        "对象短编码": _short_code(full_code),
        "对象名称": name,
        "科目数": int(accounts["科目编码"].nunique()),
        "余额行数": int(len(part)),
        "期初余额": round(float(part["期初余额"].sum()), 2),
        "本期借方": round(float(part["本期借方"].sum()), 2),
        "本期贷方": round(float(part["本期贷方"].sum()), 2),
        "期末余额": round(float(part["期末余额"].sum()), 2),
        "凭证张数": int(stat.get("凭证张数", 0)),
        "最早日期": stat.get("最早日期", ""),
        "最晚日期": stat.get("最晚日期", ""),
        "期间": _text(part.iloc[0].get("期间")) if "期间" in part.columns else "",
        "数据源": source,
    }

    # 月度发生：优先用余额表的 J1..J12 / D1..D12；缺失则从凭证推导
    monthly = _monthly_from_aux(part)
    monthly_source = "辅助核算余额表月度列"
    if monthly.empty:
        monthly, monthly_source = _monthly_from_vouchers(ledger, dimension, part)

    notes = [
        "余额取科目自然方向正值；同一对象多科目时按科目分别列示",
        "月度发生为对象全部科目的借贷合计，净发生按借方−贷方列示",
    ]
    if monthly_source:
        notes.append(f"月度发生来源：{monthly_source}")
    if not stat:
        notes.append("凭证未携带该辅助维度列，凭证张数为 0；余额仍来自辅助核算余额表")

    return {
        "dimension": profile["维度"],
        "code": full_code,
        "name": name,
        "profile": profile,
        "accounts": _frame_payload(
            accounts, "该对象无分科目余额",
            科目数=int(accounts["科目编码"].nunique()),
            期末余额合计=profile["期末余额"]),
        "monthly": _frame_payload(monthly, "无月度发生数据"),
        "notes": notes,
        "empty_reason": "",
    }


def _monthly_from_aux(part: pd.DataFrame) -> pd.DataFrame:
    rows: list[dict[str, Any]] = []
    for month in range(1, 13):
        debit_col = f"J{month}"
        credit_col = f"D{month}"
        if debit_col not in part.columns and credit_col not in part.columns:
            continue
        debit = float(pd.to_numeric(part.get(debit_col), errors="coerce").fillna(0).sum()) \
            if debit_col in part.columns else 0.0
        credit = float(pd.to_numeric(part.get(credit_col), errors="coerce").fillna(0).sum()) \
            if credit_col in part.columns else 0.0
        rows.append({"月份": f"{month:02d}", "借方发生": round(debit, 2),
                     "贷方发生": round(credit, 2), "净发生": round(debit - credit, 2)})
    return pd.DataFrame(rows, columns=["月份", "借方发生", "贷方发生", "净发生"])


def _monthly_from_vouchers(ledger: Any, dimension: str,
                           part: pd.DataFrame) -> tuple[pd.DataFrame, str]:
    frame, pair = _voucher_object_codes(
        ledger, dimension, _object_code_set(part))
    columns = ["月份", "借方发生", "贷方发生", "净发生"]
    if frame.empty:
        return pd.DataFrame(columns=columns), ""
    frame = frame.copy()
    frame["_日期"] = pd.to_datetime(frame.get("Date"), errors="coerce")
    frame = frame[frame["_日期"].notna()]
    if frame.empty:
        return pd.DataFrame(columns=columns), ""
    frame["_月份"] = frame["_日期"].dt.strftime("%Y-%m")
    grouped = (
        frame.groupby("_月份", sort=True)
        .agg(借方发生=("JF", "sum"), 贷方发生=("DF", "sum"))
        .reset_index()
        .rename(columns={"_月份": "月份"})
    )
    grouped["借方发生"] = pd.to_numeric(grouped["借方发生"], errors="coerce").fillna(0).round(2)
    grouped["贷方发生"] = pd.to_numeric(grouped["贷方发生"], errors="coerce").fillna(0).round(2)
    grouped["净发生"] = (grouped["借方发生"] - grouped["贷方发生"]).round(2)
    source = f"凭证明细（列 {pair[0]}）" if pair else ""
    return grouped[columns], source


# --------------------------------------------------------------------------- #
# 4. 辅助明细账（单对象 + 单科目）
# --------------------------------------------------------------------------- #
def object_ledger(ledger: Any, dimension: str, code: str,
                  account: Optional[str] = None, period: Optional[str] = None,
                  limit: int = MAX_ROWS) -> dict[str, Any]:
    """辅助核算明细账：固定辅助对象 + 单科目，逐笔滚动余额。"""
    if not _text(dimension):
        raise AuxiliaryError("缺少辅助核算维度（?dim=）")
    if not _text(code):
        raise AuxiliaryError("缺少辅助对象编码（?code=）")
    limit = max(1, min(int(limit or MAX_ROWS), MAX_ROWS))
    columns = ["日期", "凭证号", "摘要", "科目编码", "科目名称",
               "借方", "贷方", "余额", "方向", "凭证ID", "行号"]

    frame, source = aux_frame(ledger)
    part = _object_part(frame, dimension, code) if not frame.empty else pd.DataFrame()
    if not frame.empty and part.empty:
        available = sorted(set(frame["维度"].map(_text)), key=_dimension_rank)
        return _empty(columns, f"未找到辅助对象 {code}",
                      dimension=_text(dimension), 可选维度=available, 数据源=source)

    # 科目：未指定时选期末余额绝对值最大的科目
    account_code = _text(account)
    aux_row: Optional[pd.Series] = None
    hit = pd.DataFrame()
    if not part.empty:
        if not account_code:
            grouped = part.groupby("科目编码", dropna=False)["期末余额"].sum()
            if not grouped.empty:
                account_code = _text(grouped.abs().idxmax())
        if account_code:
            hit = part[part["科目编码"].map(_text) == account_code]
            if not hit.empty:
                aux_row = hit.iloc[0]

    vouchers, pair = _voucher_object_codes(
        ledger, dimension, _object_code_set(part) if not part.empty else _code_variants(code))

    # 无辅助余额行时，从凭证里选发生额最大的科目，保证明细账仍可查看
    if not account_code and not vouchers.empty and "AccountCode" in vouchers.columns:
        net = (
            pd.to_numeric(vouchers.get("JF"), errors="coerce").fillna(0)
            - pd.to_numeric(vouchers.get("DF"), errors="coerce").fillna(0)
        )
        grouped = net.groupby(vouchers["AccountCode"].map(_text)).sum()
        if not grouped.empty:
            account_code = _text(grouped.abs().idxmax())
    if not account_code:
        return _empty(columns, "该对象没有可列示的辅助科目",
                      dimension=_text(dimension))

    if aux_row is not None:
        # 逐笔余额需要"借/贷"二值；同一科目多行时取首行方向（原版一个科目只有一个方向）
        raw_direction = _text(hit.iloc[0]["方向"])
        direction = _direction_kind(raw_direction) if raw_direction else _account_direction(
            ledger, account_code)
        opening = float(pd.to_numeric(hit["期初余额"], errors="coerce").fillna(0).sum())
        period_debit = float(pd.to_numeric(hit["本期借方"], errors="coerce").fillna(0).sum())
        period_credit = float(pd.to_numeric(hit["本期贷方"], errors="coerce").fillna(0).sum())
        closing = float(pd.to_numeric(hit["期末余额"], errors="coerce").fillna(0).sum())
    else:
        direction = _account_direction(ledger, account_code)
        opening = period_debit = period_credit = closing = 0.0

    if vouchers.empty:
        reason = ("账套无凭证表" if not isinstance(getattr(ledger, "vouchers", None), pd.DataFrame)
                  else f"凭证未携带「{canonical_dimension(dimension)}」辅助列，无法列出逐笔明细")
        return _empty(columns, reason, dimension=_text(dimension), code=_text(code),
                      account=account_code, 期初余额=round(opening, 2),
                      期末余额=round(closing, 2), 数据源=source)

    frame_v = vouchers.copy()
    if "AccountCode" in frame_v.columns:
        frame_v = frame_v[frame_v["AccountCode"].map(_text) == account_code]
    frame_v["_日期"] = pd.to_datetime(frame_v.get("Date"), errors="coerce")
    frame_v = frame_v[frame_v["_日期"].notna()].copy()
    frame_v = frame_v.sort_values(["_日期", "VoucherID", "OrderNumber"], kind="stable")

    # 期间筛选：期初需加上筛选期之前的全部发生额，否则逐笔余额会从年初起跳
    display = frame_v
    period_text = _text(period)
    if period_text:
        match = _PERIOD_RE.match(period_text)
        if match:
            mask = frame_v["_日期"].dt.strftime("%Y-%m") == period_text
            before = frame_v["_日期"].dt.strftime("%Y-%m") < period_text
        elif period_text.isdigit() and 1 <= int(period_text) <= 12:
            month = int(period_text)
            mask = frame_v["_日期"].dt.month == month
            before = frame_v["_日期"].dt.month < month
        else:
            raise AuxiliaryError(f"period 参数非法：{period_text!r}（应为 YYYY-MM 或 1-12）")
        pre = frame_v[before]
        if not pre.empty:
            pre_debit = float(pd.to_numeric(pre.get("JF"), errors="coerce").fillna(0).sum())
            pre_credit = float(pd.to_numeric(pre.get("DF"), errors="coerce").fillna(0).sum())
            opening += (pre_credit - pre_debit) if direction == "贷" else (pre_debit - pre_credit)
        display = frame_v[mask]

    frame_v = display

    frame_v = frame_v.sort_values(
        ["_日期", "VoucherID", "OrderNumber"], kind="stable")
    running = opening
    rows: list[dict[str, Any]] = []
    opening_entries = 0
    opening_consumed = False
    for item in frame_v.to_dict("records"):
        debit = _num(item.get("JF"))
        credit = _num(item.get("DF"))
        # 期初结转凭证：不发生额、金额恰等于余额表期初，且余额表本期发生为 0。
        # 这类凭证只用于把期初带入明细账，不能再次加计，否则余额翻倍。
        is_opening_entry = False
        if (aux_row is not None and not opening_consumed and opening > 0.004):
            if (direction == "借" and abs(debit - opening) <= 0.01
                    and abs(credit) <= 0.01 and abs(period_debit) <= 0.01):
                is_opening_entry = True
            elif (direction == "贷" and abs(credit - opening) <= 0.01
                  and abs(debit) <= 0.01 and abs(period_credit) <= 0.01):
                is_opening_entry = True
        if is_opening_entry:
            opening_entries += 1
            opening_consumed = True
        else:
            delta = (credit - debit) if direction == "贷" else (debit - credit)
            running += delta
        voucher_type = _text(item.get("VoucherType"))
        voucher_no = _text(item.get("VoucherNumber"))
        summary = _text(item.get("ZY"))
        rows.append({
            "日期": item["_日期"].strftime("%Y-%m-%d"),
            "凭证号": f"{voucher_type}-{voucher_no}" if voucher_type or voucher_no else "",
            "摘要": ("【期初】" if is_opening_entry else "") + summary,
            "科目编码": _text(item.get("AccountCode")),
            "科目名称": _text(item.get("AccountName")),
            "借方": round(debit, 2),
            "贷方": round(credit, 2),
            "余额": round(running, 2),
            "方向": "借方" if direction == "借" else "贷方",
            "凭证ID": item.get("VoucherID"),
            "行号": item.get("OrderNumber"),
        })

    # 无辅助余额行（仅凭证回退）时，期末取逐笔末行余额，避免 attrs 与明细行互相矛盾
    if aux_row is None:
        closing = running

    total = len(rows)
    shown = rows[:limit]
    if period_text:
        # 期间口径：期初已滚到筛选期初，期末取筛选期最后一行余额
        period_debit = float(pd.to_numeric(frame_v.get("JF"), errors="coerce").fillna(0).sum()) \
            if not frame_v.empty else 0.0
        period_credit = float(pd.to_numeric(frame_v.get("DF"), errors="coerce").fillna(0).sum()) \
            if not frame_v.empty else 0.0
        closing = running
    notes = [
        "逐笔余额 = 期初余额 +（借−贷，借方科目）/（贷−借，贷方科目）",
        "仅列示该辅助对象 + 该科目的凭证行；多科目混合没有统一余额含义",
    ]
    if aux_row is None:
        notes.append("辅助核算余额表无该对象+科目行，期初按 0 处理，余额仅供逐笔参考")
    if period_text:
        notes.append(f"期间筛选：{period_text}；期初为筛选期初（已滚入前期发生），余额为筛选期末口径")
    if pair:
        notes.append(f"凭证辅助列：{pair[0]} / {pair[1]}")
    balance_period = _text(aux_row.get("期间")) if aux_row is not None else ""
    if balance_period and not period_text:
        notes.append(
            f"辅助余额表期间：{balance_period}；明细账未限定期间（含全部凭证），"
            "两者覆盖期间可能不同，不能直接以逐笔末行余额勾稽余额表期末")
    if opening_entries:
        notes.append(
            f"已识别 {opening_entries} 张期初结转凭证（摘要前缀【期初】）："
            "仅把期初余额带入逐笔余额，不重复计入本期发生")
    if aux_row is not None:
        sum_jf = float(pd.to_numeric(frame_v.get("JF"), errors="coerce").fillna(0).sum()) \
            if not frame_v.empty else 0.0
        sum_df = float(pd.to_numeric(frame_v.get("DF"), errors="coerce").fillna(0).sum()) \
            if not frame_v.empty else 0.0
        # 期初结转凭证不是本期发生，勾稽时剔除，避免把"期初带入"误报为发生额差异
        if opening_entries:
            if direction == "借":
                sum_jf -= opening
            else:
                sum_df -= opening
        diff_jf = round(sum_jf - period_debit, 2)
        diff_df = round(sum_df - period_credit, 2)
        if abs(diff_jf) > 0.01 or abs(diff_df) > 0.01:
            notes.append(
                f"勾稽提示：凭证明细合计与辅助余额表存在差异（借方 {diff_jf:,.2f} / "
                f"贷方 {diff_df:,.2f}）；可能是凭证未携带完整辅助列或余额表为接口汇总口径，"
                "以辅助余额表余额为准并进一步核查")

    return {
        "columns": columns,
        "rows": shown,
        "total": total,
        "returned": len(shown),
        "truncated": total > len(shown),
        "attrs": {
            "维度": _text(dimension),
            "规范维度": canonical_dimension(dimension),
            "对象编码": _text(code),
            "对象名称": _text(part.iloc[0]["项目名称"]) if not part.empty else "",
            "科目编码": account_code,
            "科目名称": _text(aux_row.get("科目名称")) if aux_row is not None else "",
            "方向": "借方" if direction == "借" else "贷方",
            "期初余额": round(opening, 2),
            "本期借方": round(period_debit, 2),
            "本期贷方": round(period_credit, 2),
            "期末余额": round(closing, 2),
            "凭证张数": int(frame_v["VoucherID"].nunique())
            if "VoucherID" in frame_v.columns else total,
            "数据源": source,
            "期间": _text(period),
            "余额表期间": _text(aux_row.get("期间")) if aux_row is not None else "",
        },
        "notes": notes,
        "empty_reason": "" if total else "该对象+科目在所选期间无凭证行",
    }
