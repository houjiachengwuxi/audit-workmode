"""P-08 税金计提与申报三向核对。

可信链原则
----------
- **账面侧全部真算**：期初/计提/实缴/期末一律取自 ``ledger.balances`` 中
  ``2221 应交税费`` 的叶子科目，按科目名称识别税种，不做金额估计。
- **申报侧必须导入**：无纳税申报表时只出账面明细与「未取得申报表税种」清单，
  状态置 ``partial``；账面计提在申报数据缺失时**不得**视为已核对。
- 金额匹配容差 ±1.00 元（四舍五入后的尾差视为一致）。
"""

from __future__ import annotations

from typing import Any

import pandas as pd

from workbench.programs.common import (
    STATUS_COMPUTED,
    STATUS_PARTIAL,
    ProgramResult,
    balances,
    money,
    not_applicable,
    read_input,
    require_columns,
    to_float,
)

PROGRAM_ID = "P-08"
PROGRAM_NAME = "税金计提与申报三向核对"
TAX_PREFIX = "2221"
TOLERANCE = 1.0


def vat_output_reconciliation(*, sales_goods: float, sales_service: float,
                              booked_output: float, goods_rate: float = 0.13,
                              service_rate: float = 0.06) -> dict[str, float]:
    """按税率还原销项税额并与账面销项比对（保留分位尾差）。

    税率只是**参数默认值**（货物 13%、服务 6%），项目适用的税收政策不同时应显式传入，
    不得视为所有制度/所有年度的唯一税率。
    """
    estimated = round(float(sales_goods) * float(goods_rate)
                      + float(sales_service) * float(service_rate), 2)
    booked = round(float(booked_output), 2)
    return {
        "estimated_output": estimated,
        "booked_output": booked,
        "diff": round(booked - estimated, 2),
    }

#: 税种识别顺序（「地方教育附加」必须先于「教育费附加」，否则会被后者抢先命中）
_TAX_RULES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("增值税", ("增值税", "未交增值税", "进项", "销项", "已交税金")),
    ("城市维护建设税", ("城建税", "城市维护建设税")),
    ("地方教育附加", ("地方教育附加", "地方教育费附加")),
    ("教育费附加", ("教育费附加",)),
    ("企业所得税", ("企业所得税",)),
    ("个人所得税", ("个人所得税",)),
    ("印花税", ("印花税",)),
    ("房产税", ("房产税",)),
    ("城镇土地使用税", ("土地使用税",)),
)
_TAX_ORDER = tuple(name for name, _ in _TAX_RULES) + ("其他",)

#: 每个税种需要补充的申报表名称
_DECLARATION_NAMES = {
    "增值税": "增值税及附加税费申报表（一般纳税人/小规模纳税人）",
    "城市维护建设税": "城建税及附加税费申报表",
    "教育费附加": "教育费附加申报表（随增值税申报）",
    "地方教育附加": "地方教育附加申报表（随增值税申报）",
    "企业所得税": "企业所得税年度（季度）纳税申报表",
    "个人所得税": "个人所得税扣缴申报表",
    "印花税": "印花税纳税申报表",
    "房产税": "房产税纳税申报表",
    "城镇土地使用税": "城镇土地使用税纳税申报表",
    "其他": "对应税种纳税申报表",
}


def _tax_nodes(frame: pd.DataFrame) -> pd.DataFrame:
    """取「税种节点」——2221 的直接下一级（实测为 222101…222127 六位科目）。

    为什么不能取叶子：222101「应交增值税」下还有 22210101 进项税额、22210107 销项税额
    等**专栏**科目，它们不是独立税种，逐个相加会把进项/销项/转出重复计入，
    导致增值税期初期末虚增数千万。税种节点的余额已是专栏净额，直接取该层。

    这与通用的叶子判定（:class:`~workbench.engine.semantics.LeafResolver`）**刻意不同**：
    叶子算法会下钻到专栏科目，适用于金额汇总；税种核对需要的是「税种」这一业务层级，
    因此保留「2221 的直接下一级」算法，两者不可互相替换。
    """
    codes = sorted({str(c) for c in frame["AccountCode"]})
    children = [c for c in codes if c != "2221" and c.startswith("2221")]
    if not children:
        return frame.loc[frame["AccountCode"].astype(str) == "2221"].copy()
    depth = min(len(code) for code in children)
    return frame.loc[frame["AccountCode"].astype(str).str.len() == depth].copy()


def tax_of(account_name: Any) -> str:
    """按科目名称识别税种；识别不到归「其他」。"""
    name = str(account_name or "")
    for tax, keywords in _TAX_RULES:
        if any(keyword in name for keyword in keywords):
            return tax
    return "其他"


def _declaration_sum(series: pd.Series) -> float | None:
    """申报表金额列求和；整列为空返回 ``None``（未填报，不按 0 冒充）。"""
    values = pd.to_numeric(series, errors="coerce")
    if not values.notna().any():
        return None
    return round(float(values.fillna(0.0).sum()), 2)


def _read_declaration(source: Any) -> tuple[pd.DataFrame | None, dict[str, dict[str, float | None]]]:
    """读取并汇总纳税申报表：返回（原始表, {税种: 金额}）。"""
    if source is None:
        return None, {}
    frame = read_input(source)
    if frame.empty:
        return frame, {}
    require_columns(frame, ("税种", "应纳税额"), what="纳税申报表")
    frame = frame.copy()
    frame["税种"] = frame["税种"].astype(str).str.strip()
    out: dict[str, dict[str, float | None]] = {}
    for tax, group in frame.groupby("税种"):
        out[str(tax).strip()] = {
            "应纳税额": _declaration_sum(group["应纳税额"]),
            "已缴税额": (_declaration_sum(group["已缴税额"])
                        if "已缴税额" in group.columns else None),
        }
    return frame, out


def _ordered(taxes: list[str]) -> list[str]:
    known = [t for t in _TAX_ORDER if t in taxes]
    extra = [t for t in taxes if t not in _TAX_ORDER]
    return known + sorted(extra)


def run(ledger: Any, *, inputs: dict | None = None) -> ProgramResult:
    inputs = dict(inputs or {})
    book = balances(ledger)
    tax_rows = (book.loc[book["AccountCode"].astype(str).str.startswith(TAX_PREFIX)]
                if len(book) else book)
    if tax_rows.empty:
        return not_applicable(PROGRAM_ID, PROGRAM_NAME,
                              "账套无 2221 应交税费科目余额，税金三向核对不适用")

    leaves = _tax_nodes(tax_rows)
    detail = pd.DataFrame({
        "科目编码": leaves["AccountCode"].astype(str),
        "科目名称": leaves["AccountName"].astype(str),
        "税种": [tax_of(name) for name in leaves["AccountName"]],
        "期初余额": leaves["QCYE"].round(2),
        "本期借方（实缴/抵扣）": leaves["LJJF"].round(2),
        "本期贷方（计提）": leaves["LJDF"].round(2),
        "期末余额": leaves["QMYE"].round(2),
    }).reset_index(drop=True)

    tax_summary = (detail.groupby("税种", as_index=False)[
        ["期初余额", "本期借方（实缴/抵扣）", "本期贷方（计提）", "期末余额"]].sum())
    tax_summary = tax_summary.rename(columns={
        "本期贷方（计提）": "本期计提（贷方）",
        "本期借方（实缴/抵扣）": "本期缴纳（借方）",
    })
    tax_summary["账面应纳税额（=计提）"] = tax_summary["本期计提（贷方）"]
    tax_summary = tax_summary[["税种", "期初余额", "本期计提（贷方）", "本期缴纳（借方）",
                               "期末余额", "账面应纳税额（=计提）"]]
    tax_summary["_序"] = tax_summary["税种"].map({t: i for i, t in enumerate(_TAX_ORDER)})
    tax_summary = (tax_summary.sort_values("_序").drop(columns="_序")
                   .reset_index(drop=True))

    declaration_source = inputs.get("纳税申报表")
    declaration_frame, declaration = _read_declaration(declaration_source)
    declaration_given = declaration_frame is not None

    book_types = [str(t) for t in tax_summary["税种"]]
    declared_types = [t for t in declaration if declaration[t]["应纳税额"] is not None]
    all_types = _ordered(book_types + [t for t in declared_types if t not in book_types])
    book_index = tax_summary.set_index("税种")

    check_rows: list[dict[str, Any]] = []
    diff_rows: list[dict[str, Any]] = []
    missing_rows: list[dict[str, Any]] = []
    diff_taxes: list[str] = []

    for tax in all_types:
        in_book = tax in book_index.index
        accrual = round(to_float(book_index.at[tax, "本期计提（贷方）"]), 2) if in_book else 0.0
        paid = round(to_float(book_index.at[tax, "本期缴纳（借方）"]), 2) if in_book else 0.0
        declared = declaration.get(tax) if tax in declared_types else None
        declared_amount = declared["应纳税额"] if declared else None
        declared_paid = declared["已缴税额"] if declared else None

        diff_accrual = (round(accrual - declared_amount, 2)
                        if declared_amount is not None else None)
        diff_paid = (round(paid - declared_paid, 2) if declared_paid is not None else None)
        rate = (round(diff_accrual / declared_amount, 4)
                if diff_accrual is not None and declared_amount else None)

        if declared_amount is None:
            conclusion = "未取得申报表"
        elif (abs(diff_accrual or 0.0) <= TOLERANCE
              and (diff_paid is None or abs(diff_paid) <= TOLERANCE)):
            conclusion = "一致"
        else:
            conclusion = "需追查"

        check_rows.append({
            "税种": tax,
            "账面计提": accrual,
            "申报应纳税额": declared_amount,
            "账面实缴": paid,
            "申报已缴": declared_paid,
            "计提-申报差异": diff_accrual,
            "实缴-申报差异": diff_paid,
            "差异率": rate,
            "结论": conclusion,
        })

        if conclusion == "未取得申报表":
            diff_taxes.append(tax)
            diff_rows.append({
                "税种": tax,
                "差异项": "申报表未取得",
                "金额": accrual,
                "可能原因": "未取得该税种申报表，账面计提无法与申报数核对",
                "需补充资料": _DECLARATION_NAMES.get(tax, "对应税种纳税申报表"),
            })
            missing_rows.append({
                "税种": tax,
                "账面计提": accrual,
                "需要补充的申报表": _DECLARATION_NAMES.get(tax, "对应税种纳税申报表"),
            })
        elif conclusion == "需追查":
            diff_taxes.append(tax)
            diff_rows.append({
                "税种": tax,
                "差异项": "计提-申报差异",
                "金额": diff_accrual,
                "可能原因": ("账面计提与申报应纳税额不一致：可能跨期申报、"
                            "计提口径（含税/不含税）差异，或存在多提/少提"),
                "需补充资料": "该税种申报表、完税凭证、计提明细账",
            })
            if diff_paid is not None and abs(diff_paid) > TOLERANCE:
                diff_rows.append({
                    "税种": tax,
                    "差异项": "实缴-申报差异",
                    "金额": diff_paid,
                    "可能原因": ("账面实缴与申报已缴不一致：可能账面借方含进项抵扣"
                                "或尚未缴纳"),
                    "需补充资料": "完税凭证、银行付款回单、申报表已缴税额栏",
                })

    check = pd.DataFrame(check_rows, columns=[
        "税种", "账面计提", "申报应纳税额", "账面实缴", "申报已缴",
        "计提-申报差异", "实缴-申报差异", "差异率", "结论"])
    differences = pd.DataFrame(diff_rows, columns=[
        "税种", "差异项", "金额", "可能原因", "需补充资料"])
    missing = pd.DataFrame(missing_rows, columns=["税种", "账面计提", "需要补充的申报表"])

    notes = [
        "账面口径：2221 应交税费叶子科目的期初余额/本期借方/本期贷方/期末余额，"
        "余额列按账套方向原值列示（贷方科目为正）。",
        "「本期借方」对增值税明细同时包含进项税额（抵扣），不等于实际缴纳；"
        "实缴数应以申报表「已缴税额」与完税凭证为准。",
        "申报数据未取得时，账面计提不得视为已核对。",
    ]
    if not declaration_given:
        notes.append("未取得纳税申报表：本程序仅完成账面侧计提/缴纳整理，"
                     "申报与实缴两向未核对，状态为「部分执行」。")
    elif diff_taxes:
        detail_text = "；".join(
            f"{row['税种']} 账面 {money(row['账面计提'])} / 申报 "
            f"{money(row['申报应纳税额'])}（差异 {money(row['计提-申报差异'])}）"
            for row in check_rows if row["结论"] == "需追查")
        missing_text = "、".join(t for t in diff_taxes
                                 if any(r["税种"] == t and r["结论"] == "未取得申报表"
                                        for r in check_rows))
        if detail_text:
            notes.append(f"存在差异的税种：{detail_text}。请调取申报表与完税凭证逐项核对。")
        if missing_text:
            notes.append(f"未取得申报表的税种：{missing_text}，其账面计提不计入已核对。")
    else:
        notes.append("账面计提、申报应纳税额、实缴税额三向一致（容差 ±1.00 元）。")

    status = STATUS_COMPUTED if declaration_given and not diff_taxes else STATUS_PARTIAL
    missing_inputs: list[str] = []
    if not declaration_given:
        missing_inputs.append("纳税申报表（增值税/附加税费/企业所得税等）")
    else:
        missing_inputs.extend(
            f"{row['税种']}：{row['需要补充的申报表']}" for _, row in missing.iterrows())

    evidence = []
    if declaration_given and not isinstance(declaration_source, pd.DataFrame):
        evidence.append({"ref": "纳税申报表", "desc": str(declaration_source)})

    return ProgramResult(
        program_id=PROGRAM_ID,
        name=PROGRAM_NAME,
        status=status,
        tables={
            "账面计提明细": detail,
            "税种汇总": tax_summary,
            "三向核对": check,
            "差异说明": differences,
            "未取得申报表税种": missing,
        },
        summary={
            "账面税种": "、".join(book_types),
            "申报表来源": ("未取得" if not declaration_given else
                          ("（内存表）" if isinstance(declaration_source, pd.DataFrame)
                           else str(declaration_source))),
            "已核对一致税种": "、".join(r["税种"] for r in check_rows
                                       if r["结论"] == "一致") or "—",
            "存在差异/未取得税种": "、".join(diff_taxes) or "—",
            "匹配容差": "±1.00 元",
        },
        missing_inputs=missing_inputs,
        notes=notes,
        evidence=evidence,
    )
