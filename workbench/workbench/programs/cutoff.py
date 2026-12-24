# -*- coding: utf-8 -*-
"""P-07 截止测试（收入 / 存货双向）。

可信链口径：

- 期前窗口取自本账套凭证（期末前 N 天至期末），可独立执行；
- 期后窗口**必须**有次年账套，缺则明确标注「期后截止测试未执行」，不以 0 代替；
- 收入侧检查同凭证是否同步结转成本（5401 借方 / 1405 贷方），存货侧检查入库与
  应付（2202 贷方）是否同期，跨期风险只标注线索、不代替审计判断。
"""

from __future__ import annotations

import re
from datetime import date
from typing import Any

import pandas as pd

from workbench.programs.common import (
    ProgramInputError,
    ProgramResult,
    STATUS_COMPUTED,
    STATUS_NOT_APPLICABLE,
    STATUS_PARTIAL,
    fiscal_year,
    money,
    period_end,
    vouchers,
)
from workbench.programs.common import REVENUE_PREFIXES

PROGRAM_ID = "P-07"
PROGRAM_NAME = "截止测试（收入/存货双向）"
DEFAULT_DAYS = 10
COST_PREFIXES = ("5401",)
SHIPMENT_PREFIXES = ("1405",)
INVENTORY_SIDE_PREFIXES = ("1403", "1405")
ACCOUNTS_PAYABLE_PREFIXES = ("2202",)
NEAR_END_DAYS = 3
LARGE_AMOUNT = 100_000.0
TOLERANCE = 0.005

#: 业务摘要中的业务日期（「12月4日」），不是记账日期
_BUSINESS_DATE_RE = re.compile(r"([0-9]{1,2})月([0-9]{1,2})日")


def extract_business_date(text: Any, *, year: int | None = None) -> date | str | None:
    """从**业务摘要**中提取业务日期，绝不回退为记账日期（posting date）。

    - ``year`` 给出时返回 :class:`datetime.date`（``str()`` 即 ``YYYY-MM-DD``）；
    - ``year`` 为 ``None`` 时只返回 ``"MM-DD"``；
    - 摘要无日期或月日非法（如 ``13月40日``、``2月30日``）返回 ``None``，不猜。
    """
    if text is None:
        return None
    match = _BUSINESS_DATE_RE.search(str(text))
    if match is None:
        return None
    month, day = int(match.group(1)), int(match.group(2))
    if year is None:
        try:
            date(2000, month, day)  # 闰年校验月日是否真实存在
        except ValueError:
            return None
        return f"{month:02d}-{day:02d}"
    try:
        return date(int(year), month, day)
    except ValueError:
        return None


def run(ledger: Any, *, inputs: dict | None = None) -> ProgramResult:
    inputs = dict(inputs or {})
    days = inputs.get("天数", DEFAULT_DAYS)
    days = DEFAULT_DAYS if days in (None, "") else int(days)
    if days < 0:
        raise ProgramInputError("天数 不能为负（截止测试窗口天数）")

    end = period_end(ledger)
    pre_start = end - pd.Timedelta(days=days)
    frame = vouchers(ledger)
    pre = frame[(frame["Date"] >= pre_start) & (frame["Date"] <= end)]

    next_ledger = inputs.get("次年账套")
    next_provided = next_ledger is not None
    post = None
    post_start = post_end = None
    if next_provided:
        next_frame = vouchers(next_ledger)
        post_start = pd.Timestamp(year=int(end.year) + 1, month=1, day=1)
        post_end = post_start + pd.Timedelta(days=max(days - 1, 0))
        candidate = next_frame[(next_frame["Date"] >= post_start)
                               & (next_frame["Date"] <= post_end)]
        post = candidate if len(candidate) else None

    revenue_parts: list[pd.DataFrame] = [_revenue_rows(pre, "pre", end, days)]
    inventory_parts: list[pd.DataFrame] = [_inventory_rows(pre, "pre", end, days)]
    if post is not None:
        revenue_parts.append(_revenue_rows(post, "post", end, days))
        inventory_parts.append(_inventory_rows(post, "post", end, days))

    revenue = pd.concat(revenue_parts, ignore_index=True) if revenue_parts else pd.DataFrame()
    inventory = (pd.concat(inventory_parts, ignore_index=True)
                 if inventory_parts else pd.DataFrame())
    summary = pd.DataFrame([
        _summary_row("收入截止测试", revenue, "收入金额", days),
        _summary_row("存货截止测试", inventory, "入库金额", days),
    ], columns=["测试方向", "样本数", "金额", "同凭证配对数", "未配对笔数",
                "未配对金额", "结论"])

    post_vouchers = _post_voucher_list(post, days) if post is not None else \
        pd.DataFrame(columns=_post_columns())

    if not len(revenue) and not len(inventory):
        status = STATUS_NOT_APPLICABLE
        missing_inputs: list[str] = []
    elif post is None:
        status = STATUS_PARTIAL
        missing_inputs = ["次年账套（用于期后截止测试）"]
    else:
        status = STATUS_COMPUTED
        missing_inputs = []

    notes = [
        f"期末日 {end.date()}；期前窗口 {pre_start.date()}–{end.date()}；"
        f"期后窗口 {post_start.date() if post_start is not None else '未执行'}–"
        f"{post_end.date() if post_end is not None else '未执行'}",
        f"截止测试仅覆盖期末前后 {days} 天，未覆盖全年；结论仅就窗口内样本有效",
        "收入侧：同凭证存在 5401 借方或 1405 贷方视为同步结转；存货侧：同凭证存在 2202 贷方视为同期",
        f"跨期风险口径：期末前 {NEAR_END_DAYS} 天内且单笔金额 ≥ {money(LARGE_AMOUNT)} 标「重点关注」",
    ]
    if not next_provided:
        notes.append("未提供次年账套：期后截止测试未执行（不以 0 代替）")
    elif post is None:
        notes.append("已提供次年账套，但期后窗口内无凭证：期后截止测试无样本")
    if status == STATUS_NOT_APPLICABLE:
        notes.append(f"期末前后 {days} 天无收入（5001/5051）或存货（1403/1405）借方/贷方凭证")
    if next_provided and next_ledger is not None:
        notes.append(f"次年账套年度：{fiscal_year(next_ledger)}")

    return ProgramResult(
        program_id=PROGRAM_ID, name=PROGRAM_NAME, status=status,
        tables={
            "收入截止测试": revenue,
            "存货截止测试": inventory,
            "截止测试汇总": summary,
            "期后凭证清单": post_vouchers,
        },
        summary={
            "期末日": str(end.date()),
            "窗口天数": days,
            "收入样本数": int(len(revenue)),
            "存货样本数": int(len(inventory)),
            "未配对笔数": int(summary["未配对笔数"].sum()),
            "期后凭证数": int(len(post_vouchers)),
        },
        missing_inputs=missing_inputs,
        notes=notes,
    )


# --------------------------------------------------------------------------- #
# 收入侧 / 存货侧
# --------------------------------------------------------------------------- #
def _revenue_rows(frame: pd.DataFrame, phase: str, end: pd.Timestamp,
                  days: int) -> pd.DataFrame:
    columns = ["日期", "凭证号", "摘要", "收入金额", "对应成本金额", "是否同期",
               "截止判断", "跨期风险"]
    if frame is None or not len(frame):
        return pd.DataFrame(columns=columns)
    codes = frame["AccountCode"].astype(str).str.strip()
    sub = frame[codes.str.startswith(REVENUE_PREFIXES) & (frame["DF"] > TOLERANCE)]
    rows: list[dict[str, Any]] = []
    for _, row in sub.iterrows():
        voucher = str(row.get("_Vch") or "")
        group = frame[frame["_Vch"].astype(str) == voucher]
        group_codes = group["AccountCode"].astype(str).str.strip()
        cost = float(group.loc[group_codes.str.startswith(COST_PREFIXES)
                               & (group["JF"] > TOLERANCE), "JF"].sum())
        shipped = float(group.loc[group_codes.str.startswith(SHIPMENT_PREFIXES)
                                  & (group["DF"] > TOLERANCE), "DF"].sum())
        amount = round(float(row.get("DF") or 0.0), 2)
        same_period = "是" if (cost > TOLERANCE or shipped > TOLERANCE) else "否"
        rows.append({
            "日期": _date(row.get("Date")),
            "凭证号": voucher,
            "摘要": str(row.get("ZY") or ""),
            "收入金额": amount,
            "对应成本金额": round(cost, 2),
            "是否同期": same_period,
            "截止判断": _phase_label(phase, days),
            "跨期风险": _risk(row.get("Date"), phase, end, amount, same_period),
        })
    return pd.DataFrame(rows, columns=columns)


def _inventory_rows(frame: pd.DataFrame, phase: str, end: pd.Timestamp,
                    days: int) -> pd.DataFrame:
    columns = ["日期", "凭证号", "摘要", "入库金额", "对应应付金额", "是否同期",
               "截止判断", "跨期风险"]
    if frame is None or not len(frame):
        return pd.DataFrame(columns=columns)
    codes = frame["AccountCode"].astype(str).str.strip()
    sub = frame[codes.str.startswith(INVENTORY_SIDE_PREFIXES) & (frame["JF"] > TOLERANCE)]
    rows: list[dict[str, Any]] = []
    for _, row in sub.iterrows():
        voucher = str(row.get("_Vch") or "")
        group = frame[frame["_Vch"].astype(str) == voucher]
        group_codes = group["AccountCode"].astype(str).str.strip()
        payable = float(group.loc[group_codes.str.startswith(ACCOUNTS_PAYABLE_PREFIXES)
                                  & (group["DF"] > TOLERANCE), "DF"].sum())
        amount = round(float(row.get("JF") or 0.0), 2)
        same_period = "是" if payable > TOLERANCE else "否"
        rows.append({
            "日期": _date(row.get("Date")),
            "凭证号": voucher,
            "摘要": str(row.get("ZY") or ""),
            "入库金额": amount,
            "对应应付金额": round(payable, 2),
            "是否同期": same_period,
            "截止判断": _phase_label(phase, days),
            "跨期风险": _risk(row.get("Date"), phase, end, amount, same_period),
        })
    return pd.DataFrame(rows, columns=columns)


def _summary_row(label: str, frame: pd.DataFrame, amount_column: str,
                 days: int) -> dict[str, Any]:
    columns = ("测试方向", "样本数", "金额", "同凭证配对数", "未配对笔数",
               "未配对金额", "结论")
    if not len(frame):
        return dict(zip(columns, (label, 0, 0.0, 0, 0, 0.0,
                                 "无样本（窗口内无相关凭证）")))
    paired = frame[frame["是否同期"] == "是"]
    unpaired = frame[frame["是否同期"] == "否"]
    amount = round(float(frame[amount_column].sum()), 2)
    if len(unpaired):
        conclusion = (f"存在 {len(unpaired)} 笔未在同一凭证内配对成本/应付，"
                      f"需追查单据日期（仅就期末前后 {days} 天样本）")
    else:
        conclusion = (f"样本内均已同凭证配对；跨期判定仍需结合次年账套与出入库单据"
                      f"（仅就期末前后 {days} 天样本）")
    return {
        "测试方向": label,
        "样本数": int(len(frame)),
        "金额": amount,
        "同凭证配对数": int(len(paired)),
        "未配对笔数": int(len(unpaired)),
        "未配对金额": round(float(unpaired[amount_column].sum()), 2),
        "结论": conclusion,
    }


def _post_voucher_list(post: pd.DataFrame | None, days: int) -> pd.DataFrame:
    if post is None or not len(post):
        return pd.DataFrame(columns=_post_columns())
    rows = []
    for _, row in post.iterrows():
        rows.append({
            "日期": _date(row.get("Date")),
            "凭证号": str(row.get("_Vch") or ""),
            "摘要": str(row.get("ZY") or ""),
            "科目编码": str(row.get("AccountCode") or ""),
            "科目名称": str(row.get("AccountName") or ""),
            "借方": round(float(row.get("JF") or 0.0), 2),
            "贷方": round(float(row.get("DF") or 0.0), 2),
            "截止判断": _phase_label("post", days),
        })
    return pd.DataFrame(rows, columns=_post_columns())


def _post_columns() -> list[str]:
    return ["日期", "凭证号", "摘要", "科目编码", "科目名称", "借方", "贷方", "截止判断"]


def _phase_label(phase: str, days: int) -> str:
    return f"期末前{days}天" if phase == "pre" else f"期后{days}天"


def _risk(date: Any, phase: str, end: pd.Timestamp, amount: float,
          same_period: str) -> str:
    risk = "正常"
    if same_period == "否":
        risk = "关注"
    if phase == "pre" and not pd.isna(date):
        near_end = (end - pd.Timestamp(date)).days <= NEAR_END_DAYS
        if near_end and amount >= LARGE_AMOUNT:
            risk = "重点关注"
    return risk


def _date(value: Any) -> str:
    stamp = pd.to_datetime(value, errors="coerce")
    return "" if pd.isna(stamp) else stamp.strftime("%Y-%m-%d")
