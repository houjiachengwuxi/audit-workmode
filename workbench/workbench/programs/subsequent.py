"""P-10 特殊事项（期后回款 / 持续经营 / 舞弊风险 / 会计估计复核）。

可信链原则
----------
- 持续经营指标、收入舞弊指标全部由账套（余额表 + 凭证明细）真算；
- 期后回款必须有**次年账套**才能算，未提供时该表为空并显式列入
  ``missing_inputs``，绝不用 0 填充；
- 会计估计以分析引擎的测算为准，测算不成立时写明「未取得资料」，
  不给出编造的估计数。
"""

from __future__ import annotations

from typing import Any

import pandas as pd

from workbench.engine.analysis import AnalysisError, AuditAnalysis
from workbench.programs.common import (
    STATUS_COMPUTED,
    STATUS_PARTIAL,
    ProgramResult,
    aux_for_account,
    balances,
    fiscal_year,
    money,
    period_end,
    to_float,
    vouchers,
)

PROGRAM_ID = "P-10"
PROGRAM_NAME = "特殊事项（期后/持续经营/舞弊/会计估计）"

#: 流动资产科目前缀（借方为正）
CURRENT_ASSET_PREFIXES = (
    "1001", "1002", "1012", "1101", "1121", "1122", "1123", "1131", "1132",
    "1133", "1221", "1401", "1402", "1403", "1404", "1405", "1406", "1407",
    "1408", "1411",
)
#: 流动负债科目前缀（贷方为正）
CURRENT_LIABILITY_PREFIXES = (
    "2001", "2176", "2201", "2202", "2203", "2211", "2221", "2231", "2232", "2241",
)
INVENTORY_PREFIXES = ("1401", "1402", "1403", "1404", "1405", "1407", "1408", "1411")
REVENUE_PREFIXES = ("5001", "5051")
COST_PREFIXES = ("5401", "5402")
CASH_INFLOW_PREFIXES = ("1001", "1002")
RECEIVABLE_PREFIX = "1122"

#: 规则阈值
DECEMBER_REVENUE_THRESHOLD = 0.30
QUICK_RATIO_THRESHOLD = 0.5
CURRENT_RATIO_THRESHOLD = 1.0
DEBT_RATIO_THRESHOLD = 0.80
CASH_TO_REVENUE_THRESHOLD = 0.80


def _leaf(frame: pd.DataFrame) -> pd.DataFrame:
    """只保留叶子科目行（父级科目不计，避免父子双计）。"""
    if frame.empty:
        return frame
    codes = sorted({str(c) for c in frame["AccountCode"]})
    parents = {code for code in codes
               if any(other != code and other.startswith(code) for other in codes)}
    return frame.loc[~frame["AccountCode"].isin(parents)].copy()


def _signed(value: Any, direction: Any, *, credit_positive: bool = False) -> float:
    """按科目方向取「自然方向为正」的金额。

    账套 ``Direction`` 实测为「借方/贷方」（两字），不能只匹配单字「借/贷」，
    否则贷方科目会被当成借方取负，负债合计与资产负债率整体符号相反。
    """
    number = to_float(value)
    text = str(direction or "").strip()
    is_credit = ("贷" in text) or text in ("C", "Credit")
    if credit_positive:
        return -number if not is_credit else number
    return -number if is_credit else number


def _sum_prefix(leaf: pd.DataFrame, prefixes: tuple[str, ...], *,
                credit_positive: bool = False) -> float:
    if leaf.empty:
        return 0.0
    sub = leaf.loc[leaf["AccountCode"].astype(str).str.startswith(prefixes)]
    if sub.empty:
        return 0.0
    total = sum(_signed(row.get("QMYE"), row.get("Direction"),
                        credit_positive=credit_positive)
                for _, row in sub.iterrows())
    return round(total, 2)


def _ratio(numerator: float | None, denominator: float | None) -> float | None:
    if numerator is None or denominator in (None, 0):
        return None
    return round(numerator / denominator, 4)


def _ratio_text(value: float) -> str:
    """比率格式化为百分比文本。"""
    return f"{value:.2%}"


def _post_payments(ledger: Any, next_ledger: Any) -> pd.DataFrame:
    """期后回款：2025 年末应收往来户 ← 次年 1122 贷方收款按往来户汇总。"""
    columns = ["往来户", "2025年末余额", "期后回款金额", "回款比例",
               "最后一笔回款日期", "结论"]
    year_end = aux_for_account(ledger, RECEIVABLE_PREFIX)
    if year_end.empty:
        return pd.DataFrame(columns=columns)
    end = (year_end.groupby("项目名称", as_index=False)["期末余额"].sum()
           .rename(columns={"项目名称": "往来户", "期末余额": "2025年末余额"}))
    end = end.loc[end["2025年末余额"].abs() > 0.005]

    cutoff = period_end(ledger)
    vch = vouchers(next_ledger)
    if len(vch) and "WLHName" in vch.columns:
        received = vch.loc[(vch["_Account"].astype(str).str.startswith(RECEIVABLE_PREFIX))
                           & (vch["DF"].abs() > 0.005) & (vch["Date"] > cutoff)]
    else:
        received = vch.iloc[0:0]
    if len(received):
        grouped = (received.groupby("WLHName")
                   .agg(回款金额=("DF", "sum"), 最后日期=("Date", "max"))
                   .reset_index().rename(columns={"WLHName": "往来户"}))
    else:
        grouped = pd.DataFrame(columns=["往来户", "回款金额", "最后日期"])

    merged = end.merge(grouped, on="往来户", how="left")
    merged["回款金额"] = merged["回款金额"].fillna(0.0)
    rows = []
    for _, row in merged.iterrows():
        balance = round(float(row["2025年末余额"]), 2)
        amount = round(float(row["回款金额"]), 2)
        ratio = _ratio(amount, balance)
        last = row.get("最后日期")
        last_text = pd.Timestamp(last).strftime("%Y-%m-%d") if pd.notna(last) else ""
        if ratio is None:
            conclusion = "未回款"
        elif ratio >= 0.99:
            conclusion = "已回款"
        elif ratio > 0:
            conclusion = "部分回款"
        else:
            conclusion = "未回款"
        rows.append({"往来户": str(row["往来户"]), "2025年末余额": balance,
                     "期后回款金额": amount, "回款比例": ratio,
                     "最后一笔回款日期": last_text, "结论": conclusion})
    return pd.DataFrame(rows, columns=columns)


def _net_profit(ledger: Any) -> dict[str, Any]:
    """本期净利润：优先取「本年利润」余额（4103 / 小企业 3103）。

    年末结转后本年利润通常已结平（余额 0），此时改为按损益类（5/6 开头）发生额
    净额推算，并剔除「结转本年利润」凭证（同一凭证含 3103/3104 的行），避免把
    结转分录也算成发生额。
    """
    leaf = _leaf(balances(ledger))
    profit_account = leaf.loc[leaf["AccountCode"].astype(str).str.startswith(("4103", "3103"))]
    if len(profit_account):
        value = round(sum(_signed(row.get("QMYE"), row.get("Direction"),
                                  credit_positive=True)
                          for _, row in profit_account.iterrows()), 2)
        code = str(profit_account.iloc[0]["AccountCode"])[:4]
        if abs(value) > 0.005:
            return {"数值": value, "说明": f"取 {code} 本年利润期末余额（贷方为正）"}
    vch = vouchers(ledger)
    if not len(vch):
        return {"数值": None, "说明": "账套无本年利润余额且无凭证明细，净利润无法计算"}
    accounts = vch["_Account"].astype(str)
    closing = set(vch.loc[accounts.str.startswith(("3103", "3104")), "_Vch"])
    profits = vch.loc[accounts.str.startswith(("5", "6"))
                      & ~vch["_Vch"].isin(closing)]
    value = round(float((profits["DF"] - profits["JF"]).sum()), 2)
    return {"数值": value,
            "说明": ("本年利润已结平，按损益类（5/6 开头）发生额贷方-借方净额推算，"
                     "已剔除结转本年利润凭证")}


def _going_concern(ledger: Any) -> tuple[pd.DataFrame, dict[str, Any]]:
    """持续经营指标：全部来自余额表期末数，按科目方向取自然方向正值。"""
    leaf = _leaf(balances(ledger))
    current_assets = _sum_prefix(leaf, CURRENT_ASSET_PREFIXES)
    current_liabilities = _sum_prefix(leaf, CURRENT_LIABILITY_PREFIXES,
                                      credit_positive=True)
    inventory = _sum_prefix(leaf, INVENTORY_PREFIXES)
    total_assets = _sum_prefix(leaf, ("1",))
    total_liabilities = _sum_prefix(leaf, ("2",), credit_positive=True)

    current_ratio = _ratio(current_assets, current_liabilities)
    quick_ratio = _ratio(current_assets - inventory, current_liabilities)
    debt_ratio = _ratio(total_liabilities, total_assets)
    net_profit = _net_profit(ledger)

    def flag(triggered: bool | None) -> str:
        return "无法计算" if triggered is None else ("是" if triggered else "否")

    rows = [
        {"指标": "流动资产", "数值": current_assets, "警戒线": "—", "是否预警": "—",
         "说明": "1001/1002/1012/1101/1121/1122/1123/1131/1132/1133/1221/1401-1411 期末合计"},
        {"指标": "流动负债", "数值": current_liabilities, "警戒线": "—", "是否预警": "—",
         "说明": "2001/2176/2201/2202/2203/2211/2221/2231/2232/2241 期末合计"},
        {"指标": "存货", "数值": inventory, "警戒线": "—", "是否预警": "—",
         "说明": "1401-1405/1407/1408/1411 期末合计（含材料成本差异、商品进销差价）"},
        {"指标": "资产总计", "数值": total_assets, "警戒线": "—", "是否预警": "—",
         "说明": "1 开头科目叶子余额合计（借方为正，累计折旧等备抵科目已冲减）"},
        {"指标": "负债合计", "数值": total_liabilities, "警戒线": "—", "是否预警": "—",
         "说明": "2 开头科目叶子余额合计（贷方为正）"},
        {"指标": "流动比率", "数值": current_ratio, "警戒线": "< 1.00",
         "是否预警": flag(None if current_ratio is None
                          else current_ratio < CURRENT_RATIO_THRESHOLD),
         "说明": "流动资产 / 流动负债；低于 1 表明短期偿债压力"},
        {"指标": "速动比率", "数值": quick_ratio, "警戒线": "< 0.50",
         "是否预警": flag(None if quick_ratio is None
                          else quick_ratio < QUICK_RATIO_THRESHOLD),
         "说明": "（流动资产-存货）/ 流动负债"},
        {"指标": "资产负债率", "数值": debt_ratio, "警戒线": "> 80%",
         "是否预警": flag(None if debt_ratio is None
                          else debt_ratio > DEBT_RATIO_THRESHOLD),
         "说明": "负债合计 / 资产总计"},
        {"指标": "本期净利润", "数值": net_profit["数值"], "警戒线": "< 0",
         "是否预警": flag(None if net_profit["数值"] is None
                          else net_profit["数值"] < 0),
         "说明": net_profit["说明"]},
    ]
    metrics = {
        "流动资产": current_assets, "流动负债": current_liabilities,
        "存货": inventory, "资产总计": total_assets, "负债合计": total_liabilities,
        "流动比率": current_ratio, "速动比率": quick_ratio,
        "资产负债率": debt_ratio, "本期净利润": net_profit["数值"],
        "净利润口径": net_profit["说明"],
    }
    return pd.DataFrame(rows), metrics


def _fraud_tests(ledger: Any) -> pd.DataFrame:
    """收入舞弊风险假设的规则化测试。"""
    year = fiscal_year(ledger)
    vch = vouchers(ledger)
    scope = vch.loc[vch["_Year"] == year] if len(vch) else vch
    accounts = scope["_Account"].astype(str) if len(scope) else pd.Series(dtype=str)
    rows: list[dict[str, Any]] = []

    revenue = (round(float(scope.loc[accounts.str.startswith(REVENUE_PREFIXES),
                                     "DF"].sum()), 2) if len(scope) else 0.0)
    december = (round(float(scope.loc[accounts.str.startswith(REVENUE_PREFIXES)
                                    & (scope["_Month"] == 12), "DF"].sum()), 2)
                if len(scope) else 0.0)
    december_ratio = _ratio(december, revenue)
    if december_ratio is None:
        rows.append({"测试项": "12 月收入占全年比例",
                     "计算值": "无法计算（本期无收入发生额）",
                     "阈值": "> 30%", "触发与否": "无法判断",
                     "应对程序": "取得收入明细账后重算 12 月收入占比"})
    else:
        triggered = december_ratio > DECEMBER_REVENUE_THRESHOLD
        rows.append({
            "测试项": "12 月收入占全年比例",
            "计算值": (f"{_ratio_text(december_ratio)}"
                       f"（12 月 {money(december)} / 全年 {money(revenue)}）"),
            "阈值": "> 30%",
            "触发与否": "触发" if triggered else "未触发",
            "应对程序": ("执行收入截止测试（见 P-07）：检查 12 月及次年 1 月销售退回、"
                         "发货单与发票日期" if triggered else "无需追加"),
        })

    leaf = _leaf(balances(ledger))
    receivables = leaf.loc[leaf["AccountCode"].astype(str).str.startswith(RECEIVABLE_PREFIX)]
    ar_end = round(sum(_signed(row.get("QMYE"), row.get("Direction"))
                       for _, row in receivables.iterrows()), 2)
    ar_open = round(sum(_signed(row.get("QCYE"), row.get("Direction"))
                        for _, row in receivables.iterrows()), 2)
    ar_growth = _ratio(ar_end - ar_open, ar_open)
    rows.append({
        "测试项": "应收账款增长率 vs 收入增长率",
        "计算值": ("应收账款增长 " + (f"{ar_growth:.2%}" if ar_growth is not None
                                     else "无法计算（期初余额为 0）")
                   + "（期末/期初近似）；收入增长率不可得（未取得上年账套）"),
        "阈值": "应收账款增速超过收入增速 10 个百分点",
        "触发与否": "无法判断",
        "应对程序": "取得上年账套或同期收入明细，复核应收增长与收入增长的匹配性",
    })

    cost = (round(float(scope.loc[accounts.str.startswith(COST_PREFIXES), "JF"].sum()), 2)
            if len(scope) else 0.0)
    gross_margin = _ratio(revenue - cost, revenue)
    if gross_margin is None:
        rows.append({"测试项": "毛利率", "计算值": "无法计算（本期无收入发生额）",
                     "阈值": "毛利率为负", "触发与否": "无法判断",
                     "应对程序": "取得收入成本明细后重算毛利率"})
    else:
        rows.append({
            "测试项": "毛利率",
            "计算值": f"{gross_margin:.2%}（收入 {money(revenue)} / 成本 {money(cost)}）",
            "阈值": "毛利率为负",
            "触发与否": "触发" if gross_margin < 0 else "未触发",
            "应对程序": ("分析收入成本匹配性，检查成本结转完整性与跨期"
                         if gross_margin < 0 else "无需追加"),
        })

    cash_in = (round(float(scope.loc[accounts.str.startswith(CASH_INFLOW_PREFIXES),
                                      "JF"].sum()), 2) if len(scope) else 0.0)
    cash_ratio = _ratio(cash_in, revenue)
    if cash_ratio is None:
        rows.append({"测试项": "销售收现比", "计算值": "无法计算（本期无收入发生额）",
                     "阈值": "< 0.80", "触发与否": "无法判断",
                     "应对程序": "取得银行流水与收入明细后重算销售收现比"})
    else:
        rows.append({
            "测试项": "销售收现比",
            "计算值": (f"{cash_ratio:.2f}（1001/1002 借方 {money(cash_in)}"
                       f" / 收入 {money(revenue)}）"),
            "阈值": "< 0.80",
            "触发与否": "触发" if cash_ratio < CASH_TO_REVENUE_THRESHOLD else "未触发",
            "应对程序": ("核对银行流水与收入确认，执行收入真实性程序（函证/走访）"
                         if cash_ratio < CASH_TO_REVENUE_THRESHOLD else "无需追加"),
        })
    return pd.DataFrame(rows, columns=["测试项", "计算值", "阈值", "触发与否", "应对程序"])


def _estimates(ledger: Any) -> pd.DataFrame:
    """会计估计复核：坏账（分析引擎测算）、折旧（折旧率）、存货跌价（无资料）。"""
    rows: list[dict[str, Any]] = []
    leaf = _leaf(balances(ledger))

    try:
        result = AuditAnalysis.from_ledger(ledger).bad_debt_provision()
        measured = result.attrs.get("测算应计提合计", result.attrs.get("测算应计提"))
        book_amount = result.attrs.get("账面坏账准备(1231期末)",
                                       result.attrs.get("账面已计提"))
        difference = result.attrs.get("差异(应计提−账面)", result.attrs.get("差异"))
        confidence = str(result.attrs.get("测算可信度") or "")
        if measured is None:
            note = ("；".join(str(n) for n in (result.attrs.get("notes") or []))
                    or "测算不成立")
            rows.append({"估计项目": "坏账准备", "账面金额": book_amount,
                         "测算金额": None, "差异": None,
                         "可信度": confidence or "不可用",
                         "结论": f"无法测算：{note}"})
        else:
            hard = result.attrs.get("可用于定案") is True
            rows.append({
                "估计项目": "坏账准备", "账面金额": book_amount,
                "测算金额": measured, "差异": difference, "可信度": confidence,
                "结论": ("测算与账面差异 " + money(difference)
                         + ("，可作定案参考" if hard else "，仅供复核参考，不得直接定案")),
            })
    except AnalysisError as exc:
        rows.append({"估计项目": "坏账准备", "账面金额": None, "测算金额": None,
                     "差异": None, "可信度": "不可用",
                     "结论": f"分析引擎无法测算：{exc}"})

    try:
        depreciation = AuditAnalysis.from_ledger(ledger).depreciation_analysis()
        rate = depreciation.attrs.get("累计折旧率")
        accumulated = None
        if len(depreciation.frame) and "项目" in depreciation.frame.columns:
            hit = depreciation.frame.loc[depreciation.frame["项目"] == "累计折旧"]
            if len(hit):
                accumulated = float(hit.iloc[0].get("期末余额") or 0.0)
        rows.append({
            "估计项目": "固定资产折旧", "账面金额": accumulated, "测算金额": None,
            "差异": None,
            "可信度": ("低（仅累计折旧率"
                       + (f" {rate:.2%}" if rate is not None else "不可得")
                       + "，未复算折旧额）"),
            "结论": "需取得固定资产折旧计提表与折旧政策，复算本期折旧额",
        })
    except AnalysisError as exc:
        rows.append({"估计项目": "固定资产折旧", "账面金额": None, "测算金额": None,
                     "差异": None, "可信度": "不可用",
                     "结论": f"分析引擎无法计算折旧率：{exc}"})

    provision = leaf.loc[leaf["AccountCode"].astype(str).str.startswith("1471")]
    provision_amount = round(sum(_signed(row.get("QMYE"), row.get("Direction"),
                                         credit_positive=True)
                                 for _, row in provision.iterrows()), 2)
    rows.append({
        "估计项目": "存货跌价准备",
        "账面金额": provision_amount if len(provision) else None,
        "测算金额": None, "差异": None, "可信度": "不可用",
        "结论": "未取得可变现净值资料，未执行存货跌价测试",
    })
    return pd.DataFrame(rows, columns=["估计项目", "账面金额", "测算金额", "差异",
                                       "可信度", "结论"])


def run(ledger: Any, *, inputs: dict | None = None) -> ProgramResult:
    inputs = dict(inputs or {})
    next_ledger = inputs.get("次年账套")
    period_text = period_end(ledger).strftime("%Y-%m-%d")

    if next_ledger is not None:
        post = _post_payments(ledger, next_ledger)
        post_executed = not aux_for_account(ledger, RECEIVABLE_PREFIX).empty
    else:
        post = pd.DataFrame(columns=["往来户", "2025年末余额", "期后回款金额",
                                     "回款比例", "最后一笔回款日期", "结论"])
        post_executed = False

    metrics, values = _going_concern(ledger)
    warnings = metrics.loc[metrics["是否预警"] == "是", "指标"].tolist()
    conclusion = ("存在持续经营疑虑，需管理层评估" if warnings
                  else "未发现重大持续经营疑虑")
    basis = ("、".join(f"{row['指标']}={row['数值']}" for _, row in metrics.iterrows()
                       if row["是否预警"] == "是") or "四项警戒指标均未触发")
    assessment = pd.DataFrame([{
        "评估结论": conclusion,
        "依据指标": basis,
        "需补充证据": ("管理层持续经营评估、未来 12 个月现金流预测、借款合同与授信额度、"
                       "股东支持函（如适用）" if warnings else "无需追加；保留本期财务指标底稿"),
    }], columns=["评估结论", "依据指标", "需补充证据"])

    fraud = _fraud_tests(ledger)
    triggered = fraud.loc[fraud["触发与否"] == "触发", "测试项"].tolist()
    estimates = _estimates(ledger)

    checklist = pd.DataFrame([
        {"事项": "期后回款", "是否执行": "已执行" if post_executed else "未执行",
         "结论": (f"已核对 {len(post)} 户" if post_executed
                  else "缺少次年账套或无往来辅助核算，未执行"),
         "待补证据": "次年账套（次年 1-3 月 1122 收款凭证及银行流水）"},
        {"事项": "持续经营评估", "是否执行": "已执行", "结论": conclusion,
         "待补证据": "管理层持续经营评估与现金流预测"},
        {"事项": "收入舞弊风险", "是否执行": "已执行",
         "结论": ("触发：" + "、".join(triggered)) if triggered else "规则测试未触发",
         "待补证据": "收入明细账、截止测试底稿（P-07）"},
        {"事项": "坏账准备估计", "是否执行": "部分执行",
         "结论": "按分析引擎测算，可信度见「会计估计复核」",
         "待补证据": "账龄分析底稿、坏账计提政策"},
        {"事项": "固定资产折旧", "是否执行": "部分执行",
         "结论": "仅测算累计折旧率，未复算折旧额",
         "待补证据": "折旧计提表、固定资产卡片"},
        {"事项": "存货跌价", "是否执行": "未执行",
         "结论": "未取得可变现净值资料", "待补证据": "存货跌价测试表、期后售价"},
    ], columns=["事项", "是否执行", "结论", "待补证据"])

    missing_inputs: list[str] = []
    if not post_executed:
        missing_inputs.append("次年账套（用于期后回款检查）")
    missing_inputs.append("存货可变现净值资料（用于存货跌价估计复核）")

    notes = [
        f"资产负债表日：{period_text}；持续经营指标取账套期末余额，按科目方向取自然方向正值。",
        "期后回款需次年账套的 1122 贷方收款凭证并按往来户（WLHName）匹配；"
        "未取得次年账套时该表为空，未执行不得视为已执行。",
        "舞弊风险测试为规则化筛查，触发仅代表需追加程序，不构成舞弊结论。",
        "净利润口径：" + str(values.get("净利润口径") or "见指标说明") + "。",
    ]
    if not post_executed:
        notes.append("期后回款检查未执行：缺次年账套或无往来辅助核算，无法按往来户匹配回款。")
    if warnings:
        notes.append("持续经营警戒指标：" + "、".join(warnings) + "；需提请管理层评估。")

    status = STATUS_COMPUTED if post_executed and len(post) else STATUS_PARTIAL

    evidence = []
    if next_ledger is not None:
        evidence.append({"ref": "次年账套",
                         "desc": str(getattr(next_ledger, "path", "（内存对象）"))})

    return ProgramResult(
        program_id=PROGRAM_ID,
        name=PROGRAM_NAME,
        status=status,
        tables={
            "期后回款检查": post,
            "持续经营指标": metrics,
            "持续经营评估": assessment,
            "舞弊风险测试": fraud,
            "会计估计复核": estimates,
            "特殊事项清单": checklist,
        },
        summary={
            "资产负债表日": period_text,
            "次年账套": "已提供" if next_ledger is not None else "未提供",
            "持续经营结论": conclusion,
            "舞弊规则触发项": "、".join(triggered) or "无",
            "期后回款户数": int(len(post)),
        },
        missing_inputs=missing_inputs,
        notes=notes,
        evidence=evidence,
    )
