"""P-09 薪酬与个税三向核对。

三向 = **工资表（应发/代扣）↔ 账面应付职工薪酬（计提/发放）↔ 个税申报（收入/应纳个税）**。

可信链原则
----------
- 账面侧取 ``2211 应付职工薪酬`` 叶子科目的期初/借方/贷方/期末，并按月从凭证
  统计计提（贷方）与发放（借方），逐期累计期末余额，不做估算；
- 工资表、个税申报表须由项目组导入；未取得时状态置 ``partial``，
  在 ``missing_inputs`` 中写清缺哪张表，绝不以 0 冒充已执行。
"""

from __future__ import annotations

import re
from typing import Any

import pandas as pd

from workbench.programs.common import (
    STATUS_COMPUTED,
    STATUS_PARTIAL,
    ProgramResult,
    balances,
    fiscal_year,
    money,
    not_applicable,
    read_input,
    require_columns,
    vouchers,
)

PROGRAM_ID = "P-09"
PROGRAM_NAME = "薪酬与个税三向核对"
PAYROLL_PREFIX = "2211"
TOLERANCE = 1.0

_MISSING_PAYROLL = "工资表（按月：应发工资/社保/公积金/代扣个税）"
_MISSING_IIT = "个税申报表（按月）"


def _leaves(frame: pd.DataFrame) -> pd.DataFrame:
    """只保留叶子科目行（父级科目不计，避免父子双计）。"""
    codes = sorted({str(c) for c in frame["AccountCode"]})
    parents = {code for code in codes
               if any(other != code and other.startswith(code) for other in codes)}
    return frame.loc[~frame["AccountCode"].isin(parents)].copy()


def _month_key(value: Any) -> str:
    """把「2025-01 / 202501 / 2025年1月 / 日期」统一为 ``YYYY-MM``。"""
    text = str(value or "").strip()
    if not text:
        return ""
    stamp = pd.to_datetime(text, errors="coerce")
    if pd.notna(stamp):
        return stamp.strftime("%Y-%m")
    digits = re.sub(r"\D", "", text)
    if len(digits) == 6:
        return f"{digits[:4]}-{digits[4:]}"
    return text


def _read_sheet(source: Any, columns: tuple[str, ...], what: str) -> pd.DataFrame | None:
    if source is None:
        return None
    frame = read_input(source)
    if frame.empty:
        return frame
    require_columns(frame, columns, what=what)
    out = frame.copy()
    out["_月份"] = out["所属月份"].map(_month_key)
    return out


def run(ledger: Any, *, inputs: dict | None = None) -> ProgramResult:
    inputs = dict(inputs or {})
    book = balances(ledger)
    rows = (book.loc[book["AccountCode"].astype(str).str.startswith(PAYROLL_PREFIX)]
            if len(book) else book)
    if rows.empty:
        return not_applicable(PROGRAM_ID, PROGRAM_NAME,
                              "账套无 2211 应付职工薪酬科目余额，薪酬核对不适用")

    leaves = _leaves(rows)
    detail = pd.DataFrame({
        "科目编码": leaves["AccountCode"].astype(str),
        "科目名称": leaves["AccountName"].astype(str),
        "期初余额": leaves["QCYE"].round(2),
        "本期借方（发放）": leaves["LJJF"].round(2),
        "本期贷方（计提）": leaves["LJDF"].round(2),
        "期末余额": leaves["QMYE"].round(2),
    }).reset_index(drop=True)

    year = fiscal_year(ledger)
    vch = vouchers(ledger)
    pay_vch = (vch.loc[vch["_Account"].astype(str).str.startswith(PAYROLL_PREFIX)
                       & (vch["_Year"] == year)]
               if len(vch) else vch)

    opening = round(float(leaves["QCYE"].sum()), 2)
    monthly_rows: list[dict[str, Any]] = []
    monthly_accrual: dict[str, float] = {}
    rolling = opening
    if len(pay_vch):
        for month, group in pay_vch.groupby("_Month"):
            accrual = round(float(group["DF"].sum()), 2)
            pay_out = round(float(group["JF"].sum()), 2)
            rolling = round(rolling + accrual - pay_out, 2)
            key = f"{year}-{int(month):02d}"
            monthly_accrual[key] = accrual
            monthly_rows.append({"月份": key, "计提（贷方）": accrual,
                                 "发放（借方）": pay_out, "期末余额（按期累计）": rolling})
    monthly = pd.DataFrame(monthly_rows,
                           columns=["月份", "计提（贷方）", "发放（借方）",
                                    "期末余额（按期累计）"])

    payroll = _read_sheet(inputs.get("工资表"),
                          ("所属月份", "应发工资", "代扣个税"), what="工资表")
    iit = _read_sheet(inputs.get("个税申报表"),
                      ("所属月份", "收入合计", "应纳个税"), what="个税申报表")

    payroll_month: dict[str, dict[str, float]] = {}
    if payroll is not None and len(payroll):
        for month, group in payroll.groupby("_月份"):
            payroll_month[str(month)] = {
                "应发工资": round(float(pd.to_numeric(group["应发工资"],
                                                     errors="coerce").fillna(0).sum()), 2),
                "代扣个税": round(float(pd.to_numeric(group["代扣个税"],
                                                     errors="coerce").fillna(0).sum()), 2),
            }
    iit_month: dict[str, dict[str, float]] = {}
    if iit is not None and len(iit):
        for month, group in iit.groupby("_月份"):
            iit_month[str(month)] = {
                "收入合计": round(float(pd.to_numeric(group["收入合计"],
                                                     errors="coerce").fillna(0).sum()), 2),
                "应纳个税": round(float(pd.to_numeric(group["应纳个税"],
                                                     errors="coerce").fillna(0).sum()), 2),
            }

    months = sorted(set(monthly_accrual) | set(payroll_month) | set(iit_month))
    check_rows: list[dict[str, Any]] = []
    diff_rows: list[dict[str, Any]] = []
    for month in months:
        book_accrual = monthly_accrual.get(month)
        sheet = payroll_month.get(month)
        declared = iit_month.get(month)
        sheet_pay = sheet["应发工资"] if sheet else None
        sheet_tax = sheet["代扣个税"] if sheet else None
        declared_income = declared["收入合计"] if declared else None
        declared_tax = declared["应纳个税"] if declared else None

        diff_book = (round(sheet_pay - book_accrual, 2)
                     if sheet_pay is not None and book_accrual is not None else None)
        diff_income = (round(sheet_pay - declared_income, 2)
                       if sheet_pay is not None and declared_income is not None else None)
        diff_tax = (round(declared_tax - sheet_tax, 2)
                    if declared_tax is not None and sheet_tax is not None else None)

        if payroll is None:
            conclusion = "未取得工资表"
        elif sheet is None:
            conclusion = "未取得工资表"
        elif iit is None or declared is None:
            conclusion = "未取得个税申报"
        elif (abs(diff_book or 0.0) <= TOLERANCE
              and abs(diff_income or 0.0) <= TOLERANCE
              and abs(diff_tax or 0.0) <= TOLERANCE):
            conclusion = "一致"
        else:
            conclusion = "需追查"

        check_rows.append({
            "月份": month,
            "工资表应发合计": sheet_pay,
            "账面计提": book_accrual,
            "差异（工资表-账面）": diff_book,
            "个税申报收入合计": declared_income,
            "工资表应发合计-申报收入": diff_income,
            "个税申报应纳个税": declared_tax,
            "工资表代扣个税": sheet_tax,
            "个税差异": diff_tax,
            "结论": conclusion,
        })

        if conclusion == "需追查":
            if diff_book is not None and abs(diff_book) > TOLERANCE:
                diff_rows.append({
                    "月份": month, "差异项": "工资表应发-账面计提", "金额": diff_book,
                    "可能原因": "工资表未入账、跨月计提/发放，或计提科目未归集到 2211",
                    "需补充资料": "工资表、工资发放银行流水、应付职工薪酬明细账",
                })
            if diff_income is not None and abs(diff_income) > TOLERANCE:
                diff_rows.append({
                    "月份": month, "差异项": "工资表应发-个税申报收入", "金额": diff_income,
                    "可能原因": "申报收入口径（含/不含免税项目）差异，或存在未申报人员",
                    "需补充资料": "个人所得税扣缴申报表、人员花名册",
                })
            if diff_tax is not None and abs(diff_tax) > TOLERANCE:
                diff_rows.append({
                    "月份": month, "差异项": "个税申报应纳-工资表代扣", "金额": diff_tax,
                    "可能原因": "个税计算差异、专项附加扣除未同步，或代扣未入账",
                    "需补充资料": "个税计算底稿、扣缴申报表、工资表",
                })
        elif conclusion == "未取得工资表":
            diff_rows.append({
                "月份": month, "差异项": "工资表未取得", "金额": book_accrual,
                "可能原因": "缺少该月工资表，应发工资与代扣个税无法与账面核对",
                "需补充资料": _MISSING_PAYROLL,
            })
        elif conclusion == "未取得个税申报":
            diff_rows.append({
                "月份": month, "差异项": "个税申报未取得", "金额": sheet_tax,
                "可能原因": "缺少该月个税扣缴申报表，申报收入与应纳个税无法核对",
                "需补充资料": _MISSING_IIT,
            })

    check = pd.DataFrame(check_rows, columns=[
        "月份", "工资表应发合计", "账面计提", "差异（工资表-账面）", "个税申报收入合计",
        "工资表应发合计-申报收入", "个税申报应纳个税", "工资表代扣个税", "个税差异", "结论"])
    differences = pd.DataFrame(diff_rows, columns=[
        "月份", "差异项", "金额", "可能原因", "需补充资料"])

    missing_inputs: list[str] = []
    if payroll is None:
        missing_inputs.append(_MISSING_PAYROLL)
    if iit is None:
        missing_inputs.append(_MISSING_IIT)

    inconsistent = [row["月份"] for row in check_rows if row["结论"] == "需追查"]
    notes = [
        "账面口径：2211 应付职工薪酬叶子科目的期初余额/本期借方（发放）/本期贷方（计提）"
        "/期末余额；月度表按凭证明细逐月归集，期末余额按期初加累计计提减累计发放推算。",
        "「本期借方（发放）」为账套借方发生额，可能包含社保、公积金、个税代缴，"
        "与工资表「实发工资」不是同一口径。",
        "申报与工资表数据未取得时，账面计提不得视为已核对。",
    ]
    if not len(vch):
        notes.append("账套凭证明细为空：月度计提/发放表无数据，账面计提按 0 列示仅供参考。")
    if payroll is None:
        notes.append("未取得工资表：应发工资、代扣个税一侧未核对。")
    if iit is None:
        notes.append("未取得个税申报表：申报收入、应纳个税一侧未核对。")
    if inconsistent:
        notes.append("存在差异的月份：" + "、".join(inconsistent) +
                     "；请调取工资表、个税扣缴申报表与银行发放流水逐月核对。")
    if payroll is not None and iit is not None and not inconsistent:
        notes.append("工资表、账面应付职工薪酬、个税申报三向一致（容差 ±1.00 元）。")

    status = (STATUS_COMPUTED
              if payroll is not None and iit is not None and not inconsistent
              else STATUS_PARTIAL)

    evidence = []
    for label, source in (("工资表", inputs.get("工资表")),
                          ("个税申报表", inputs.get("个税申报表"))):
        if source is not None and not isinstance(source, pd.DataFrame):
            evidence.append({"ref": label, "desc": str(source)})

    return ProgramResult(
        program_id=PROGRAM_ID,
        name=PROGRAM_NAME,
        status=status,
        tables={
            "应付职工薪酬明细": detail,
            "月度计提发放": monthly,
            "三向核对": check,
            "差异说明": differences,
        },
        summary={
            "账面期初余额": money(opening),
            "账面本期计提": money(leaves["LJDF"].sum()),
            "账面本期发放": money(leaves["LJJF"].sum()),
            "账面期末余额": money(leaves["QMYE"].sum()),
            "工资表来源": ("未取得" if payroll is None else
                          ("（内存表）" if isinstance(inputs.get("工资表"), pd.DataFrame)
                           else str(inputs.get("工资表")))),
            "个税申报来源": ("未取得" if iit is None else
                            ("（内存表）" if isinstance(inputs.get("个税申报表"), pd.DataFrame)
                             else str(inputs.get("个税申报表")))),
            "匹配容差": "±1.00 元",
        },
        missing_inputs=missing_inputs,
        notes=notes,
        evidence=evidence,
    )
