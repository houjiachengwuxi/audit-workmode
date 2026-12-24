# -*- coding: utf-8 -*-
"""缺 TrialBalance 时的**派生试算表**（报表项目口径）。

背景
----
部分账套（或合成账套）只有科目余额表 ``balances``，没有原版软件生成的
``TrialBalance``。此时报表族取数（``BBQ*``）会整体不可用，全部规则落到
"不适用"。本模块用 :func:`workbench.engine.financial_statements.build_balance_sheet`
按会计制度模板把科目余额**派生**为报表项目口径的试算表，供勾稽引擎作为
``TrialBalance`` 使用。

安全约定
--------
- **纯函数**：不修改 ``ledger``（``build_balance_sheet`` 只读科目余额表）。
- **不伪造 0**：无法生成任何行时返回空 DataFrame，由执行器让规则走
  ``not_applicable``，绝不以 0 补齐。
- 派生表带 ``provenance="derived"``，便于报告区分"账套自带"与"派生"口径。
"""

from __future__ import annotations

from typing import Any, Optional

import pandas as pd

from workbench.engine.financial_statements import (
    build_balance_sheet,
    build_income_statement,
)

__all__ = ["derive_trial_balance", "TB_COLUMNS"]

#: 判定"账面是否有金额"的容差（半厘）
_TOL = 0.005

#: 报表项目别名：规则侧常用名称 ↔ 派生表实际名称（同值复制，不改变金额）
_ITEM_ALIASES: dict[str, tuple[str, ...]] = {
    "所有者权益合计": ("股东权益合计", "所有者权益（或股东权益）合计"),
    "负债和所有者权益总计": ("负债及所有者权益总计", "负债和股东权益总计"),
}

#: 余额表中可用于判定"是否有金额"的列
_BALANCE_COLUMNS = ("QCYE", "QMYE", "LJJF", "LJDF", "TZQCYE")

#: 派生试算表的列（对齐 :class:`workbench.data.models.TrialBalance` 的常用字段）
TB_COLUMNS = [
    "Item",
    "ReportItemName",
    "TypeID",
    "QC",
    "QCAdjusted",
    "QM",
    "QMAdjusted",
    "Direction",
    "RowNum",
    "provenance",
]


def _empty() -> pd.DataFrame:
    """空派生表（列齐备，便于消费方直接取列）。"""
    return pd.DataFrame(columns=TB_COLUMNS)


def _number(value: Any) -> Optional[float]:
    """报表金额转 float；缺失/非数值返回 ``None``（不补 0）。"""
    if value is None or isinstance(value, bool):
        return None
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    return None if pd.isna(result) else result


def _has_balances(ledger: Any) -> bool:
    """科目余额表是否存在**非零金额**（空账套/全 0 骨架返回 False）。"""
    balances = getattr(ledger, "balances", None)
    if not isinstance(balances, pd.DataFrame) or balances.empty:
        return False
    for column in _BALANCE_COLUMNS:
        if column not in balances.columns:
            continue
        for raw in balances[column]:
            value = _number(raw)
            if value is not None and abs(value) >= _TOL:
                return True
    return False


def derive_trial_balance(ledger: Any, system: str | None = None) -> pd.DataFrame:
    """把科目余额表派生为报表项目口径的试算表。

    参数
    ----
    ledger:
        账套对象（需含 ``balances``）；``system`` 缺省时由
        :func:`build_balance_sheet` 按科目体系自动识别会计制度。
    system:
        显式指定会计制度（如 ``"小企业会计准则"``）。

    返回
    ----
    DataFrame，列见 :data:`TB_COLUMNS`：

    - ``Item`` / ``ReportItemName``：报表项目名
    - ``QC`` / ``QM``：年初 / 期末余额（``QCAdjusted`` / ``QMAdjusted`` 同值）
    - ``Direction``：留空（报表项目口径不再区分借贷方向）
    - ``RowNum``：1 基行号
    - ``provenance``：固定 ``"derived"``

    无法得到任何行（空表/异常）时返回**空 DataFrame**，不伪造 0。
    """
    # 账面本身没有任何金额（空账套 / 全 0 骨架）→ 派生结果只会是"全 0 报表"，
    # 那等于伪造 0（会制造 "0 = 0" 假通过），故直接返回空表。
    if not _has_balances(ledger):
        return _empty()
    try:
        balance_sheet = build_balance_sheet(ledger, system=system)
    except Exception:  # noqa: BLE001 - 派生失败一律降级为空表（由规则标 not_applicable）
        return _empty()
    if not isinstance(balance_sheet, pd.DataFrame) or balance_sheet.empty:
        return _empty()
    if "项目" not in balance_sheet.columns:
        return _empty()

    rows: list[dict[str, Any]] = []

    def _add(item: str, type_id: int, qc: Optional[float], qm: Optional[float]) -> None:
        if not item or (qc is None and qm is None):
            return
        rows.append({
            "Item": item,
            "ReportItemName": item,
            "TypeID": type_id,
            "QC": qc,
            "QCAdjusted": qc,
            "QM": qm,
            "QMAdjusted": qm,
            "Direction": "",
            "RowNum": len(rows) + 1,
            "provenance": "derived",
        })

    seen: set[tuple[int, str]] = set()

    def _add_once(item: str, type_id: int, qc: Optional[float],
                  qm: Optional[float]) -> None:
        key = (type_id, item)
        if key in seen:
            return
        seen.add(key)
        _add(item, type_id, qc, qm)

    balance_values: dict[str, tuple[Optional[float], Optional[float]]] = {}
    for _, raw in balance_sheet.iterrows():
        item = str(raw.get("项目") or "").strip()
        if not item:
            continue
        qc = _number(raw.get("年初余额"))
        qm = _number(raw.get("期末余额"))
        balance_values[item] = (qc, qm)
        _add_once(item, 1, qc, qm)
        # 规则侧项目名与报表模板不一致时（如「股东权益合计」），同值补别名行，
        # 否则关键勾稽会以「项目不存在」判不适用——执行率长期偏低的主因之一。
        for alias in _ITEM_ALIASES.get(item, ()):
            _add_once(alias, 1, qc, qm)

    try:
        income = build_income_statement(ledger, system=system)
    except Exception:  # noqa: BLE001 - 无利润表模板时只保留资产负债表口径
        income = None
    if isinstance(income, pd.DataFrame) and len(income) and "项目" in income.columns:
        for _, raw in income.iterrows():
            item = str(raw.get("项目") or "").strip()
            amount = _number(raw.get("本期金额"))
            # 利润表项目只有本期金额：期初留空（不虚构上期/期初）
            _add_once(item, 2, None, amount)
    # 未分配利润与利润表衔接类规则按 TypeID=2 取数；金额取资产负债表的年初/期末
    if "未分配利润" in balance_values:
        _add_once("未分配利润", 2, *balance_values["未分配利润"])

    if not rows:
        return _empty()
    return pd.DataFrame(rows, columns=TB_COLUMNS)
