# -*- coding: utf-8 -*-
"""P-05 银行对账单核对与未达账项调节。

可信链口径：

- **账面侧始终计算**：取账套 1002 明细科目（无明细时用 1002 一级科目）的期初/借贷/期末；
- **对账单缺失时不伪造**：状态 ``needs_input``，只出「账面余额表 + 待导入模板 + 勾对说明」；
- **有对账单才逐笔勾对**：金额一致（±0.005）+ 同方向 + 日期 ±3 天（日期缺失时仅按金额+方向）；
- 调节后仍不平只能写「需追查」，不得写「已核对无误」。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pandas as pd

from workbench.programs.common import (
    STATUS_COMPUTED,
    STATUS_NEEDS_INPUT,
    STATUS_PARTIAL,
    ProgramResult,
    balances,
    money,
    read_input,
    require_columns,
    vouchers,
)

PROGRAM_ID = "P-05"
PROGRAM_NAME = "银行对账单核对与未达账项调节"

STATEMENT_COLUMNS = ["银行账户", "日期", "摘要", "收入金额", "支出金额", "银行余额"]
MISSING_STATEMENT = "银行对账单（xlsx/csv：银行账户/日期/摘要/收入金额/支出金额/银行余额）"
TOLERANCE = 0.005
DATE_WINDOW_DAYS = 3


def run(ledger: Any, *, inputs: dict | None = None) -> ProgramResult:
    inputs = dict(inputs or {})
    book = _book_accounts(ledger)
    explanation = _explanation_table()

    source = inputs.get("银行对账单")
    if source is None or (isinstance(source, pd.DataFrame) and source.empty):
        return ProgramResult(
            program_id=PROGRAM_ID, name=PROGRAM_NAME, status=STATUS_NEEDS_INPUT,
            tables={
                "账面余额表": book,
                "对账单待导入": _template_table(),
                "勾对说明": explanation,
            },
            summary={
                "账面银行账户数": int(len(book)),
                "账面期末余额合计": round(float(book["期末余额"].sum()), 2) if len(book) else 0.0,
                "对账单笔数": 0,
            },
            missing_inputs=[MISSING_STATEMENT],
            notes=[
                "未取得银行对账单：仅完成账面侧余额取数，逐笔勾对与未达账项调节未执行",
                "不得以账面余额充当已核对结果；待客户提供对账单后重跑本程序",
                "对账单模板见「对账单待导入」页，日期可留空（留空时按金额+方向勾对）",
            ],
        )

    statement = _read_statement(source)
    bank_entries = _bank_entries(statement)
    accounts = _match_accounts(book, statement)

    if not len(accounts):
        return ProgramResult(
            program_id=PROGRAM_ID, name=PROGRAM_NAME, status=STATUS_PARTIAL,
            tables={
                "账面余额表": book,
                "未匹配账户": _unmatched_table(statement, bank_entries),
                "勾对明细": pd.DataFrame(columns=_detail_columns()),
                "未达账项调节表": pd.DataFrame(columns=_adjust_columns()),
                "勾对说明": explanation,
            },
            summary={"账面银行账户数": int(len(book)), "对账单笔数": len(bank_entries),
                     "已匹配账户数": 0},
            missing_inputs=[],
            notes=[
                "对账单的「银行账户」无法匹配账面 1002 明细科目名称，未做勾对",
                "请在「未匹配账户」页核对账户名称（账面科目名需包含或等于对账单账户名）",
            ],
        )

    book_entries = _book_entries(ledger)
    detail_rows, unmatched_bank, unmatched_book, period_info = _reconcile(
        accounts, book_entries, bank_entries, statement)
    adjust_rows, unmatched_accounts = _adjustment(accounts, statement, bank_entries,
                                                  unmatched_bank, unmatched_book,
                                                  period_info)

    matched_codes = {item["科目编码"] for item in accounts}
    uncovered = [str(row["账户"]) for _, row in book.iterrows()
                 if str(row["科目编码"]) not in matched_codes]

    unreached_count = len(unmatched_bank) + len(unmatched_book)
    unreached_amount = round(
        sum(item["金额"] for item in unmatched_bank + unmatched_book), 2)
    unbalanced = [row for row in adjust_rows if row["是否平衡"] == "否"]
    not_applicable = [row for row in adjust_rows
                      if str(row["是否平衡"]).startswith("不适用")]
    all_balanced = (not unbalanced and not not_applicable and unreached_count == 0
                    and not unmatched_accounts and not uncovered)

    status = STATUS_COMPUTED if all_balanced else STATUS_PARTIAL
    notes = [
        f"对账单 {len(bank_entries)} 笔；账面 1002 凭证分录 {len(book_entries)} 笔",
        f"未达账项 {unreached_count} 笔，金额 {money(unreached_amount)}"
        f"（银行侧 {len(unmatched_bank)} 笔 / 企业侧 {len(unmatched_book)} 笔）",
    ]
    mismatched = [item for item in period_info.values() if not item.get("period_ok")]
    if mismatched:
        notes.append(
            f"对账单期间与账面无法截取（{len(mismatched)} 户无日期或期间缺失）："
            "调节表不适用，不得据此输出未达/差异结论；请补全对账单日期后重跑")
    if unbalanced:
        gaps = "；".join(
            f"{row['账户']} 差异 {money(row['差异'])}" for row in unbalanced)
        notes.append(f"调节后仍不平等：{gaps}——需追查（不得表述为已核对无误）")
    elif not_applicable:
        notes.append("部分账户因期间不一致未出差异结论（见「未达账项调节表」是否平衡列）")
    elif unreached_count:
        notes.append("未达账项调节后各账户均平衡；未达原因仍需取得期后银行流水或凭证核实")
    else:
        notes.append("全部账户金额、方向、日期（±3 天）均勾对一致，未发现未达账项")
    if unmatched_accounts:
        notes.append("存在未匹配账户：" + "、".join(unmatched_accounts)
                     + "——对账单账户与账面科目名不一致，需人工确认")
    if uncovered:
        notes.append("账面账户未取得对账单（未执行勾对）：" + "、".join(uncovered))

    tables = {
        "账面余额表": book,
        "勾对明细": pd.DataFrame(detail_rows, columns=_detail_columns()),
        "未达账项调节表": pd.DataFrame(adjust_rows, columns=_adjust_columns()),
        "勾对说明": explanation,
    }
    if unmatched_accounts:
        tables["未匹配账户"] = _unmatched_table(statement, bank_entries, unmatched_accounts)

    return ProgramResult(
        program_id=PROGRAM_ID, name=PROGRAM_NAME, status=status,
        tables=tables,
        summary={
            "账面银行账户数": int(len(book)),
            "已匹配账户数": int(len(accounts)),
            "对账单笔数": len(bank_entries),
            "已勾对笔数": int(sum(1 for row in detail_rows if row["勾对结果"] == "已勾对")),
            "未达笔数": unreached_count,
            "未达金额": unreached_amount,
            "平衡账户数": int(sum(1 for row in adjust_rows if row["是否平衡"] == "是")),
            "期间不适用账户数": len(not_applicable),
        },
        missing_inputs=[],
        notes=notes,
    )


def write_statement_template(path: str | Path) -> Path:
    """生成银行对账单待导入模板（仅表头，不预填任何示例金额）。"""
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(columns=STATEMENT_COLUMNS).to_excel(out, index=False)
    return out


# --------------------------------------------------------------------------- #
# 账面侧
# --------------------------------------------------------------------------- #
def _book_accounts(ledger: Any) -> pd.DataFrame:
    frame = balances(ledger)
    columns = ["账户", "科目编码", "期末余额", "期初余额", "本期借方", "本期贷方"]
    if frame.empty:
        return pd.DataFrame(columns=columns)
    codes = frame["AccountCode"].astype(str)
    sub = frame[codes.str.startswith("1002") & (codes.str.len() > 4)]
    if sub.empty:
        sub = frame[codes == "1002"]
    rows = [{
        "账户": str(row.get("AccountName") or row.get("AccountCode") or ""),
        "科目编码": str(row.get("AccountCode") or ""),
        "期末余额": round(float(row.get("QMYE") or 0.0), 2),
        "期初余额": round(float(row.get("QCYE") or 0.0), 2),
        "本期借方": round(float(row.get("LJJF") or 0.0), 2),
        "本期贷方": round(float(row.get("LJDF") or 0.0), 2),
    } for _, row in sub.iterrows()]
    return pd.DataFrame(rows, columns=columns)


def _book_entries(ledger: Any) -> list[dict[str, Any]]:
    """账面银行日记账：1002 的凭证分录（借方=收入、贷方=支出）。"""
    frame = vouchers(ledger)
    if frame.empty:
        return []
    codes = frame["AccountCode"].astype(str).str.strip()
    sub = frame[codes.str.startswith("1002")]
    entries: list[dict[str, Any]] = []
    for _, row in sub.iterrows():
        debit = float(row.get("JF") or 0.0)
        credit = float(row.get("DF") or 0.0)
        if abs(debit) <= TOLERANCE and abs(credit) <= TOLERANCE:
            continue
        entries.append({
            "科目编码": str(row.get("AccountCode") or ""),
            "日期": pd.to_datetime(row.get("Date"), errors="coerce"),
            "摘要": str(row.get("ZY") or ""),
            "金额": round(debit if abs(debit) > TOLERANCE else credit, 2),
            "方向": "收入" if abs(debit) > TOLERANCE else "支出",
            "凭证号": str(row.get("_Vch") or ""),
        })
    return entries


# --------------------------------------------------------------------------- #
# 对账单侧
# --------------------------------------------------------------------------- #
def _read_statement(source: Any) -> pd.DataFrame:
    frame = read_input(source)
    require_columns(frame, ["银行账户", "收入金额", "支出金额", "银行余额"], what="银行对账单")
    out = frame.copy()
    for column in ("日期", "摘要"):
        if column not in out.columns:
            out[column] = ""
        out[column] = out[column].astype(str).str.strip()
    out["_Date"] = pd.to_datetime(out["日期"], errors="coerce")
    for column in ("收入金额", "支出金额"):
        out[column] = pd.to_numeric(out[column], errors="coerce").fillna(0.0)
    out["银行余额"] = pd.to_numeric(out["银行余额"], errors="coerce")
    out["银行账户"] = out["银行账户"].astype(str).str.strip()
    return out


def _bank_entries(statement: pd.DataFrame) -> list[dict[str, Any]]:
    entries: list[dict[str, Any]] = []
    for _, row in statement.iterrows():
        income = float(row["收入金额"])
        expense = float(row["支出金额"])
        if abs(income) <= TOLERANCE and abs(expense) <= TOLERANCE:
            continue
        entries.append({
            "银行账户": str(row["银行账户"]),
            "日期": row["_Date"],
            "摘要": str(row.get("摘要") or ""),
            "金额": round(income if abs(income) > TOLERANCE else expense, 2),
            "方向": "收入" if abs(income) > TOLERANCE else "支出",
        })
    return entries


def _statement_balance(statement: pd.DataFrame, account_name: str) -> float | None:
    """该账户对账单余额：按日期排序取最后一行有效余额（无有效值返回 None）。"""
    sub = statement[statement["银行账户"] == account_name].copy()
    sub["_order"] = sub["_Date"].fillna(pd.Timestamp("1900-01-01"))
    sub = sub.sort_values("_order")
    valid = sub["银行余额"].dropna()
    return float(valid.iloc[-1]) if len(valid) else None


# --------------------------------------------------------------------------- #
# 匹配与调节
# --------------------------------------------------------------------------- #
def _match_accounts(book: pd.DataFrame, statement: pd.DataFrame) -> list[dict[str, Any]]:
    """对账单账户名 → 账面明细科目（包含或相等），每个科目只匹配一次。"""
    matched: list[dict[str, Any]] = []
    used: set[str] = set()
    for name in statement["银行账户"].dropna().unique():
        key = str(name).strip()
        if not key:
            continue
        for _, row in book.iterrows():
            account = str(row["账户"]).strip()
            code = str(row["科目编码"])
            if not account or code in used:
                continue
            if key == account or key in account or account in key:
                used.add(code)
                matched.append({"银行账户": key, "科目编码": code, "账户": account,
                                "期末余额": float(row["期末余额"]),
                                "期初余额": float(row["期初余额"])})
                break
    return matched


def _statement_period(bank_rows: list[dict[str, Any]]) -> tuple[Any, Any]:
    """对账单日期区间 ``(start, end)``；无有效日期返回 ``(None, None)``。"""
    dates = [item["日期"] for item in bank_rows if not pd.isna(item["日期"])]
    if not dates:
        return None, None
    return min(dates), max(dates)


def _book_balance_at(account: dict[str, Any], book_entries: list[dict[str, Any]],
                     code: str, end: Any) -> float:
    """账面余额（截至对账单期末）：期初余额 + 该科目截至 ``end`` 的收付净额。"""
    opening = float(account.get("期初余额") or 0.0)
    if end is None or pd.isna(end):
        return round(float(account.get("期末余额") or 0.0), 2)
    delta = 0.0
    for item in book_entries:
        if item["科目编码"] != code:
            continue
        if pd.isna(item["日期"]) or item["日期"] > end:
            continue
        delta += item["金额"] if item["方向"] == "收入" else -item["金额"]
    return round(opening + delta, 2)


def _reconcile(accounts: list[dict[str, Any]], book_entries: list[dict[str, Any]],
               bank_entries: list[dict[str, Any]], statement: pd.DataFrame):
    detail: list[dict[str, Any]] = []
    unmatched_bank: list[dict[str, Any]] = []
    unmatched_book: list[dict[str, Any]] = []
    matched_book_index: set[int] = set()
    period_info: dict[str, dict[str, Any]] = {}

    for account in accounts:
        code = account["科目编码"]
        name = account["银行账户"]
        bank_rows = [item for item in bank_entries if item["银行账户"] == name]
        start, end = _statement_period(bank_rows)
        period_ok = start is not None and end is not None
        all_book_rows = [(idx, item) for idx, item in enumerate(book_entries)
                         if item["科目编码"] == code]
        if period_ok:
            # 只取对账单期间内的账面流水；期间外已清算流水不得计入未达
            book_rows = [(idx, item) for idx, item in all_book_rows
                         if not pd.isna(item["日期"]) and start <= item["日期"] <= end]
        else:
            book_rows = all_book_rows
        period_info[code] = {
            "start": start, "end": end, "period_ok": period_ok,
            "book_balance": _book_balance_at(
                account, [item for _idx, item in all_book_rows], code, end),
        }

        for bank in sorted(bank_rows, key=_sort_date):
            hit = None
            for idx, book in book_rows:
                if idx in matched_book_index:
                    continue
                if bank["方向"] != book["方向"]:
                    continue
                if abs(bank["金额"] - book["金额"]) > TOLERANCE:
                    continue
                if not _within_days(bank["日期"], book["日期"]):
                    continue
                hit = (idx, book)
                break
            if hit is None:
                unmatched_bank.append({**bank, "科目编码": code, "账户": account["账户"]})
                detail.append(_detail_row(name, bank["日期"], bank["摘要"], bank["金额"],
                                          bank["方向"], "对账单", "银行已记企业未记", ""))
            else:
                matched_book_index.add(hit[0])
                detail.append(_detail_row(name, bank["日期"], bank["摘要"], bank["金额"],
                                          bank["方向"], "对账单", "已勾对", hit[1]["凭证号"]))

        for idx, book in book_rows:
            if idx in matched_book_index:
                continue
            unmatched_book.append({**book, "账户": account["账户"]})
            detail.append(_detail_row(name, book["日期"], book["摘要"], book["金额"],
                                      book["方向"], "账面", "企业已记银行未记", book["凭证号"]))
    return detail, unmatched_bank, unmatched_book, period_info


def _adjustment(accounts: list[dict[str, Any]], statement: pd.DataFrame,
                bank_entries: list[dict[str, Any]],
                unmatched_bank: list[dict[str, Any]],
                unmatched_book: list[dict[str, Any]],
                period_info: dict[str, dict[str, Any]]):
    rows: list[dict[str, Any]] = []
    unmatched_accounts: list[str] = []
    matched_names = {item["银行账户"] for item in accounts}
    for name in statement["银行账户"].dropna().unique():
        if str(name).strip() not in matched_names:
            unmatched_accounts.append(str(name).strip())

    for account in accounts:
        name = account["银行账户"]
        code = account["科目编码"]
        bank_income = sum(i["金额"] for i in unmatched_bank
                          if i["银行账户"] == name and i["方向"] == "收入")
        bank_expense = sum(i["金额"] for i in unmatched_bank
                           if i["银行账户"] == name and i["方向"] == "支出")
        book_income = sum(i["金额"] for i in unmatched_book
                          if i["账户"] == account["账户"] and i["方向"] == "收入")
        book_expense = sum(i["金额"] for i in unmatched_book
                           if i["账户"] == account["账户"] and i["方向"] == "支出")

        info = period_info.get(code, {})
        book_balance = round(float(info.get("book_balance",
                                            account["期末余额"])), 2)
        adjusted_book = round(book_balance + bank_income - bank_expense, 2)
        bank_balance = _statement_balance(statement, name)
        if not info.get("period_ok", False):
            # 期间无法截取：不出差异结论，避免把期间外流水当"未达"重复计算
            adjusted_bank = None
            diff = None
            balanced = "不适用（对账单期间无法确定）"
        elif bank_balance is None:
            adjusted_bank = None
            diff = None
            balanced = "待补（对账单无余额）"
        else:
            adjusted_bank = round(bank_balance + book_income - book_expense, 2)
            diff = round(adjusted_book - adjusted_bank, 2)
            balanced = "是" if abs(diff) <= TOLERANCE else "否"

        rows.append({
            "账户": name,
            "账面余额": book_balance,
            "加：银行已收企业未收": round(bank_income, 2),
            "减：银行已付企业未付": round(bank_expense, 2),
            "调整后账面余额": adjusted_book,
            "银行对账单余额": None if bank_balance is None else round(bank_balance, 2),
            "加：企业已收银行未收": round(book_income, 2),
            "减：企业已付银行未付": round(book_expense, 2),
            "调整后银行余额": adjusted_bank,
            "差异": diff,
            "是否平衡": balanced,
        })
    return rows, unmatched_accounts


def _sort_date(item: dict[str, Any]) -> pd.Timestamp:
    value = item["日期"]
    return pd.Timestamp("1900-01-01") if pd.isna(value) else pd.Timestamp(value)


def _within_days(left: Any, right: Any) -> bool:
    if pd.isna(left) or pd.isna(right):
        return True
    return abs((left - right).days) <= DATE_WINDOW_DAYS


# --------------------------------------------------------------------------- #
# 表格骨架
# --------------------------------------------------------------------------- #
def _detail_columns() -> list[str]:
    return ["账户", "日期", "摘要", "金额", "方向", "来源", "勾对结果", "匹配凭证号"]


def _adjust_columns() -> list[str]:
    return ["账户", "账面余额", "加：银行已收企业未收", "减：银行已付企业未付",
            "调整后账面余额", "银行对账单余额", "加：企业已收银行未收",
            "减：企业已付银行未付", "调整后银行余额", "差异", "是否平衡"]


def _detail_row(account: str, date: Any, summary: str, amount: float, direction: str,
                source: str, result: str, voucher: str) -> dict[str, Any]:
    return {
        "账户": account,
        "日期": "" if pd.isna(date) else pd.Timestamp(date).strftime("%Y-%m-%d"),
        "摘要": summary,
        "金额": round(float(amount), 2),
        "方向": direction,
        "来源": source,
        "勾对结果": result,
        "匹配凭证号": voucher,
    }


def _template_table() -> pd.DataFrame:
    rows = [{
        "列名": column,
        "说明": {
            "银行账户": "必填；需与账面 1002 明细科目名称包含或相等",
            "日期": "可留空；留空时按金额+方向勾对",
            "摘要": "对账单摘要（可留空）",
            "收入金额": "银行进账金额（贷方），与支出金额二者填一",
            "支出金额": "银行付出金额（借方），与收入金额二者填一",
            "银行余额": "该行对账单余额；同账户取最后一行有效余额",
        }.get(column, ""),
    } for column in STATEMENT_COLUMNS]
    return pd.DataFrame(rows, columns=["列名", "说明"])


def _unmatched_table(statement: pd.DataFrame, bank_entries: list[dict[str, Any]],
                     only: list[str] | None = None) -> pd.DataFrame:
    names = only if only else [str(n).strip() for n in statement["银行账户"].dropna().unique()]
    rows: list[dict[str, Any]] = []
    for name in names:
        items = [i for i in bank_entries if i["银行账户"] == name]
        rows.append({
            "银行账户": name,
            "对账单笔数": len(items),
            "收入合计": round(sum(i["金额"] for i in items if i["方向"] == "收入"), 2),
            "支出合计": round(sum(i["金额"] for i in items if i["方向"] == "支出"), 2),
            "银行余额": _statement_balance(statement, name),
            "说明": "账面 1002 无对应明细科目名称，未纳入勾对与调节",
        })
    return pd.DataFrame(rows, columns=["银行账户", "对账单笔数", "收入合计", "支出合计",
                                       "银行余额", "说明"])


def _explanation_table() -> pd.DataFrame:
    rows = [
        {"项目": "账面侧", "说明": "取账套 1002 明细科目（无明细用 1002 一级）的期初/借贷/期末余额"},
        {"项目": "对账单侧", "说明": "银行账户/日期/摘要/收入金额/支出金额/银行余额（日期可缺）"},
        {"项目": "账户匹配", "说明": "对账单账户名与账面科目名包含或相等时视为同一账户，每个科目只匹配一次"},
        {"项目": "逐笔勾对", "说明": "同方向 + 金额差 ≤0.005 + 日期 ±3 天；任一方日期缺失时仅按金额+方向"},
        {"项目": "未达账项", "说明": "仅账面有 = 企业已记银行未记；仅对账单有 = 银行已记企业未记"},
        {"项目": "平衡判定", "说明": "调整后账面余额 − 调整后银行余额 ≤0.005 记为平衡"},
        {"项目": "未取得对账单", "说明": "只出账面余额表与待导入模板，逐笔勾对与调节明确标注未执行"},
    ]
    return pd.DataFrame(rows, columns=["项目", "说明"])


__all__ = ["run", "write_statement_template", "STATEMENT_COLUMNS", "MISSING_STATEMENT"]
