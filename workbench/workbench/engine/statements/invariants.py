# -*- coding: utf-8 -*-
"""报表不变量：模板声明的小计（subtotal）与表间勾稽。

设计原则
--------
* **模板驱动**：只有模板 ``kind="subtotal"`` 且声明了 ``items`` 的行才检查；
  模板未声明的合计行不臆造检查。
* **缺失不填 0**：合计行缺失、子项行缺失或金额为空（``None``/``NaN``）时一律
  ``status="not_applicable"`` + ``skip_reason_code="STATEMENT_ITEM_MISSING"``，
  绝不把缺失子项当 0 参与求和。
* 检查结果均为可 JSON 序列化的 ``dict``，由报表构建函数挂到 ``DataFrame.attrs``。
"""

from __future__ import annotations

import math
from typing import Any, Iterable, Optional, Sequence

__all__ = ["check_subtotal", "build_subtotal_checks", "check_cross_statement"]

_TOLERANCE = 0.01
_ITEM_MISSING = "STATEMENT_ITEM_MISSING"
_ITEMS_UNDECLARED = "STATEMENT_SUBTOTAL_UNDECLARED"
_CROSS_INPUT_MISSING = "CROSS_STATEMENT_INPUT_MISSING"

_CF_ENDING_CASH = "期末现金及现金等价物余额"


def _records(rows: Any) -> list[dict]:
    """把 ``DataFrame`` 或行序列统一成 ``list[dict]``。"""
    if rows is None:
        return []
    if hasattr(rows, "to_dict"):
        return list(rows.to_dict("records"))
    return [row for row in rows if isinstance(row, dict)]


def _amount(row: Optional[dict], column: str) -> Optional[float]:
    """取金额；行缺失、列缺失、``None``/``NaN``/非数值一律返回 ``None``。"""
    if not isinstance(row, dict) or column not in row:
        return None
    value = row[column]
    if value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if math.isnan(number) or math.isinf(number):
        return None
    return number


def _normalize_items(item_names: Iterable[Any]) -> list[tuple[str, float]]:
    """``items`` 支持 ``"名称"`` 或 ``("名称", sign)``；默认符号为 ``1``。"""
    normalized: list[tuple[str, float]] = []
    for item in item_names or []:
        if isinstance(item, (tuple, list)) and len(item) == 2:
            name, sign = item
            normalized.append((str(name), float(sign)))
        else:
            normalized.append((str(item), 1.0))
    return normalized


def _not_applicable(reason: str, **extra: Any) -> dict:
    result = {
        "passed": False,
        "status": "not_applicable",
        "skip_reason_code": reason,
        "diff": None,
    }
    result.update(extra)
    return result


def check_subtotal(rows: Any, total_item: str, item_names: Iterable[Any],
                   amount_column: str, tolerance: float = _TOLERANCE) -> dict:
    """校验「合计行 == Σ(子项 × 符号)」，子项按模板声明，不补 0。

    ``item_names`` 可传 ``["货币资金", ...]`` 或 ``[("减：累计折旧", -1), ...]``。
    """
    by_name: dict[str, dict] = {}
    for row in _records(rows):
        name = row.get("项目")
        if name is not None:
            by_name.setdefault(str(name), row)

    total_row = by_name.get(str(total_item))
    actual = _amount(total_row, amount_column)
    if total_row is None or actual is None:
        return _not_applicable(_ITEM_MISSING)

    items = _normalize_items(item_names)
    if not items:
        return _not_applicable(
            _ITEMS_UNDECLARED,
            note="模板未声明该小计的构成项，无法检查。",
        )

    expected = 0.0
    missing: list[str] = []
    for name, sign in items:
        value = _amount(by_name.get(name), amount_column)
        if value is None:
            missing.append(name)
            continue
        expected += sign * value
    if missing:
        return _not_applicable(
            _ITEM_MISSING,
            missing_items=missing,
            note="子项行缺失或金额为空，未以 0 代替：" + "、".join(missing),
        )

    expected = float(expected)
    diff = round(actual - expected, 2)
    return {
        "passed": abs(diff) <= float(tolerance),
        "status": "executed",
        "expected": expected,
        "actual": actual,
        "diff": diff,
    }


def build_subtotal_checks(rows: Any, sheet: dict, amount_column: str,
                          tolerance: float = _TOLERANCE) -> list[dict]:
    """从模板 sheet 的 ``kind="subtotal"`` 行生成检查项。

    只检查模板实际声明的合计行；``hidden`` 行是输出中刻意省略的占位行，
    既不作为合计行检查，也不计入子项缺失。
    """
    if not isinstance(sheet, dict):
        return []
    template_rows = [row for row in sheet.get("rows", []) or [] if isinstance(row, dict)]
    by_key = {
        str(row.get("key")): row for row in template_rows if row.get("key") is not None
    }
    name_by_key = {
        key: str(row.get("name") or key) for key, row in by_key.items()
    }
    records = _records(rows)
    checks: list[dict] = []
    for row in template_rows:
        if row.get("kind") != "subtotal" or row.get("hidden"):
            continue
        refs = row.get("items") or []
        if not refs:
            # 公式型小计（无 items 声明）：不臆造检查。
            continue
        items: list[tuple[str, float]] = []
        for ref in refs:
            key = str(ref[0])
            sign = ref[1] if len(ref) > 1 else 1
            target = by_key.get(key)
            if target is not None and target.get("hidden"):
                continue
            items.append((name_by_key.get(key, key), sign))
        if not items:
            continue
        total_name = str(row.get("name") or row.get("key"))
        result = check_subtotal(records, total_name, items, amount_column, tolerance)
        checks.append({
            "total_item": total_name,
            "amount_column": amount_column,
            "item_names": [name for name, _sign in items],
            **result,
        })
    return checks


def _index(rows: Any) -> dict[str, dict]:
    index: dict[str, dict] = {}
    for row in _records(rows):
        name = row.get("项目")
        if name is not None:
            index.setdefault(str(name), row)
    return index


def _declared_name(template: Optional[dict], section: str, key: str) -> Optional[str]:
    """模板 ``section.rows`` 中声明了 ``key`` 时返回其报表行名称。"""
    sheet = (template or {}).get(section) or {}
    for row in sheet.get("rows", []) or []:
        if isinstance(row, dict) and str(row.get("key")) == key:
            return str(row.get("name") or key)
    return None


def _cross_not_applicable(check: str, name: str, missing: list[str]) -> dict:
    return {
        "check": check,
        "name": name,
        "passed": False,
        "status": "not_applicable",
        "skip_reason_code": _CROSS_INPUT_MISSING,
        "diff": None,
        "missing_inputs": missing,
    }


def _cross_executed(check: str, name: str, expected: float, actual: float,
                    tolerance: float) -> dict:
    diff = round(actual - expected, 2)
    return {
        "check": check,
        "name": name,
        "passed": abs(diff) <= float(tolerance),
        "status": "executed",
        "expected": expected,
        "actual": actual,
        "diff": diff,
    }


def check_cross_statement(balance_sheet: Any = None, income_statement: Any = None,
                          cash_flow: Any = None, template: Optional[dict] = None,
                          tolerance: float = _TOLERANCE) -> list[dict]:
    """表间不变量：CF 期末现金 vs BS 货币资金；净利润 vs 未分配利润滚动。

    仅在双方报表都提供、且模板声明了相关行时执行；否则返回
    ``status="not_applicable"`` 并给出 ``skip_reason_code``。不臆造权益变动表逻辑。
    """
    bs_rows = _index(balance_sheet)
    is_rows = _index(income_statement)
    cf_rows = _index(cash_flow)
    results: list[dict] = []

    # 现金流量表期末现金 vs 资产负债表货币资金（期末）
    bs_cash_name = _declared_name(template, "balance_sheet", "货币资金")
    cash_missing: list[str] = []
    if not template or not template.get("cash_flow"):
        cash_missing.append("cash_flow_template")
    if bs_cash_name is None:
        cash_missing.append("balance_sheet:货币资金")
    if not bs_rows:
        cash_missing.append("balance_sheet")
    if not cf_rows:
        cash_missing.append("cash_flow_statement")
    if cash_missing:
        results.append(_cross_not_applicable(
            "cash_ending_vs_bs_cash", "现金流量表期末现金与资产负债表货币资金",
            cash_missing))
    else:
        cf_value = _amount(cf_rows.get(_CF_ENDING_CASH), "本期金额")
        bs_value = _amount(bs_rows.get(bs_cash_name), "期末余额")
        missing = []
        if cf_value is None:
            missing.append(f"cash_flow_statement:{_CF_ENDING_CASH}")
        if bs_value is None:
            missing.append(f"balance_sheet:{bs_cash_name}")
        if missing:
            results.append(_cross_not_applicable(
                "cash_ending_vs_bs_cash", "现金流量表期末现金与资产负债表货币资金",
                missing))
        else:
            results.append(_cross_executed(
                "cash_ending_vs_bs_cash", "现金流量表期末现金与资产负债表货币资金",
                expected=float(cf_value), actual=float(bs_value), tolerance=tolerance))

    # 净利润与未分配利润滚动：期末 − 年初 ≈ 本期净利润
    bs_retained_name = _declared_name(template, "balance_sheet", "未分配利润")
    is_profit_name = _declared_name(template, "income_statement", "净利润")
    profit_missing: list[str] = []
    if not template:
        profit_missing.append("template")
    if bs_retained_name is None:
        profit_missing.append("balance_sheet:未分配利润")
    if is_profit_name is None:
        profit_missing.append("income_statement:净利润")
    if not bs_rows:
        profit_missing.append("balance_sheet")
    if not is_rows:
        profit_missing.append("income_statement")
    if profit_missing:
        results.append(_cross_not_applicable(
            "net_profit_vs_retained_earnings", "净利润与未分配利润滚动",
            profit_missing))
    else:
        retained_close = _amount(bs_rows.get(bs_retained_name), "期末余额")
        retained_open = _amount(bs_rows.get(bs_retained_name), "年初余额")
        net_profit = _amount(is_rows.get(is_profit_name), "本期金额")
        missing = []
        if retained_close is None or retained_open is None:
            missing.append(f"balance_sheet:{bs_retained_name}")
        if net_profit is None:
            missing.append(f"income_statement:{is_profit_name}")
        if missing:
            results.append(_cross_not_applicable(
                "net_profit_vs_retained_earnings", "净利润与未分配利润滚动", missing))
        else:
            item = _cross_executed(
                "net_profit_vs_retained_earnings", "净利润与未分配利润滚动",
                expected=float(net_profit),
                actual=float(round(retained_close - retained_open, 2)),
                tolerance=tolerance)
            item["note"] = "差额可能来自利润分配、盈余公积计提等，需结合所有者权益变动判断。"
            results.append(item)
    return results
