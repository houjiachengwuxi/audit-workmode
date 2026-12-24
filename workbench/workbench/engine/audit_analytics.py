# -*- coding: utf-8 -*-
"""审计分析共享口径：红字净额、反向配对与规则化线索（Plan Task 4 / 8）。

红字分录（负数贷方/借方）不能简单与正常发生额相加后当作"没有发生"：
报表与底稿需要同时看到**发生总额**、**红字冲销额**与**净额**三口径。
反向分录也不允许仅凭"同日同额"直接定性为错误，只做候选提示。

Task 8 把客户集中度、销售费用完整性与现金拆分从"分析表"升级为
**带剔除依据与结论边界的 Finding**；抽样仍为确定性非统计抽样。
"""

from __future__ import annotations

import pandas as pd

#: 反向分录候选的配对键（凭证 + 往来 + 金额绝对值）
REVERSAL_KEYS = ("voucher_uid", "counterparty", "abs_amount")

#: 往来单位候选列（按优先级；不同账套形态命名不一）
COUNTERPARTY_COLUMNS = ("往来单位", "客户", "供应商", "AuxName", "counterparty",
                        "WLHName", "KHName", "GYSName")

#: 摘要候选列
SUMMARY_COLUMNS = ("摘要", "ZY", "Summary", "summary")

#: 非销售客户的摘要关键词（合并/调整分录不得当作销售客户）
EXCLUDED_SUMMARY_KEYWORDS = ("合并科目", "往来调整")


def _pick_column(frame: pd.DataFrame, candidates: tuple[str, ...]) -> str | None:
    """返回候选列中第一个存在的列名；都不存在返回 ``None``。"""
    for name in candidates:
        if name in frame.columns:
            return name
    return None



def net_revenue(frame: pd.DataFrame) -> dict[str, float]:
    """贷方收入三口径：正向发生额、红字冲销额、借贷净额（均保留两位）。"""
    credit = frame["DF"].fillna(0.0).astype(float)
    debit = frame["JF"].fillna(0.0).astype(float)
    return {
        "gross_credit": round(float(credit[credit > 0].sum()), 2),
        "reversal_credit": round(float(credit[credit < 0].sum()), 2),
        "net": round(float((credit - debit).sum()), 2),
    }


def pair_reversals(frame: pd.DataFrame) -> pd.DataFrame:
    """按 ``voucher_uid + counterparty + abs(amount)`` 配对正负分录。

    只有同一凭证、同一往来、同一绝对金额下**正负同存**才形成候选；同日同额
    本身不构成错误结论。缺少必需列时返回带 ``abs_amount`` 的空表，不抛 KeyError。
    """
    work = frame.copy()
    if "DF" not in work.columns:
        work["abs_amount"] = pd.Series(dtype=float)
        return work.iloc[0:0]
    work["abs_amount"] = work["DF"].abs().round(2)
    if any(key not in work.columns for key in REVERSAL_KEYS):
        return work.iloc[0:0]
    keys = list(REVERSAL_KEYS)
    has_both = work.groupby(keys)["DF"].transform(
        lambda values: (values > 0).any() and (values < 0).any()
    )
    return work.loc[has_both].sort_values(keys)


def customer_concentration(frame: pd.DataFrame, counterparty_col: str | None = None,
                           amount_col: str | None = None,
                           top_n: int | None = None) -> pd.DataFrame:
    """客户销售集中度：剔除合并/调整分录后按往来单位汇总销售额。

    剔除规则（逐行）：
    1. 摘要含「合并科目」或「往来调整」——这类分录是账务调整，不是销售客户；
    2. 往来单位为空/空白。

    金额优先取借方 ``JF``（销售发生额），无该列时退贷方 ``DF``；被剔除的原始行
    放在 ``result.attrs["excluded_rows"]`` 供复核。列缺失或空表返回空表，不抛异常。
    """
    columns = ["往来单位", "金额", "占比"]
    if frame is None or frame.empty:
        empty = pd.DataFrame(columns=columns)
        empty.attrs["excluded_rows"] = pd.DataFrame()
        return empty

    if counterparty_col is None or counterparty_col not in frame.columns:
        counterparty_col = _pick_column(frame, COUNTERPARTY_COLUMNS)
    if amount_col is None:
        amount_col = _pick_column(frame, ("JF", "DF"))
    if counterparty_col is None or amount_col is None:
        empty = pd.DataFrame(columns=columns)
        empty.attrs["excluded_rows"] = frame.iloc[0:0]
        return empty

    party = frame[counterparty_col].astype("string").str.strip().fillna("")
    amount = pd.to_numeric(frame[amount_col], errors="coerce").fillna(0.0)
    excluded = party.eq("")
    summary_col = _pick_column(frame, SUMMARY_COLUMNS)
    if summary_col is not None:
        summary = frame[summary_col].astype("string").fillna("")
        excluded = excluded | summary.str.contains(
            "|".join(EXCLUDED_SUMMARY_KEYWORDS), regex=True, na=False
        )

    excluded_rows = frame.loc[excluded]
    kept = pd.DataFrame({"往来单位": party[~excluded], "金额": amount[~excluded]})
    if kept.empty:
        empty = pd.DataFrame(columns=columns)
        empty.attrs["excluded_rows"] = excluded_rows
        return empty

    result = (kept.groupby("往来单位", as_index=False)["金额"].sum()
                  .sort_values("金额", ascending=False))
    result["金额"] = result["金额"].round(2)
    total = float(result["金额"].sum())
    result["占比"] = (result["金额"] / total).round(4) if total else 0.0
    result = result.reset_index(drop=True)
    if top_n is not None:
        result = result.head(int(top_n)).reset_index(drop=True)
    result.attrs["excluded_rows"] = excluded_rows
    return result


def selling_expense_completeness(*, selling_expense, revenue, admin_selling_like) -> dict:
    """销售费用完整性 Finding：收入有规模而销售费用近乎为零时提示归类错误。

    判定为「高」需同时满足：收入 > 0、销售费用/收入 < 0.001、管理费用中存在
    销售性质支出（``admin_selling_like > 0``）。收入 <= 0 或缺失时只列「关注」，
    避免把"无收入"误判成"费用缺失"。
    """
    expense = float(selling_expense) if selling_expense is not None else 0.0
    rev = float(revenue) if revenue is not None else 0.0
    admin_like = float(admin_selling_like) if admin_selling_like is not None else 0.0
    ratio = expense / rev if rev else None
    high = bool(rev > 0 and ratio is not None and ratio < 0.001 and admin_like > 0)
    return {
        "rule_id": "EXP-COMPLETE-01",
        "risk": "高" if high else "关注",
        "selling_expense_ratio": ratio,
        "admin_selling_like": admin_like,
        "next_procedure": "核对销售费用明细、管理费用中的销售性质支出、花名册与销售合同",
        "conclusion_limit": "区分归类错误与费用不存在；账外费用需外部取证",
    }


def cash_split_groups(frame: pd.DataFrame, threshold: int = 5, amount_col: str = "DF",
                      uid_col: str = "voucher_uid") -> pd.DataFrame:
    """同一凭证内多行拆分现金支出的分组提示。

    按 ``uid_col`` 分组，统计 ``split_count``（分录行数）与 ``total``（金额绝对值合计），
    仅保留 ``split_count >= threshold`` 的凭证并按 ``total`` 降序。缺 uid/金额列或空表
    返回空表，不抛异常。
    """
    columns = [uid_col, "split_count", "total"]
    if (frame is None or frame.empty
            or uid_col not in frame.columns or amount_col not in frame.columns):
        return pd.DataFrame(columns=columns)

    work = frame[[uid_col, amount_col]].copy()
    work = work.dropna(subset=[uid_col])
    if work.empty:
        return pd.DataFrame(columns=columns)
    work["_abs"] = pd.to_numeric(work[amount_col], errors="coerce").abs().fillna(0.0)
    grouped = (work.groupby(uid_col)["_abs"].agg(["size", "sum"]).reset_index()
                   .rename(columns={"size": "split_count", "sum": "total"}))
    grouped = grouped.loc[grouped["split_count"] >= int(threshold)].copy()
    grouped["split_count"] = grouped["split_count"].astype(int)
    grouped["total"] = grouped["total"].round(2)
    return (grouped.sort_values("total", ascending=False)
                   .reset_index(drop=True)[columns])


def gross_margin(revenue, cost) -> dict:
    """毛利率共用口径：``ratio`` 在收入 <= 0 或缺失时为 ``None``（不伪造比率）。"""
    rev = float(revenue) if revenue is not None else 0.0
    cst = float(cost) if cost is not None else 0.0
    gross = round(rev - cst, 2)
    return {"gross": gross, "ratio": round(gross / rev, 4) if rev > 0 else None}
