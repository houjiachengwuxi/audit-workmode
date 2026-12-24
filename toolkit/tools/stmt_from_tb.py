#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""用客户级映射从余额表出三表，并与客户报表逐项对照。

为什么不用引擎
--------------
引擎内置制度模板假设 `4xxx=权益`，而本客户 `4xxx=营业收入`，所以
`gates statements` 差 2.83 亿是映射假象。这里改为：余额表 → 客户级映射 → 报表。

口径（来自本项目已验证的结论）
------------------------------
* 资产 = 负债 + 权益 + **本年净利润**（本年未结转，损益单独作为一项参与平衡）；
* 金额一律取 `tb.csv` 的 `closing`（借正贷负）；
* 与客户报表对照取 `财务报表-202512.xlsx` 的 **C 列（2025）**。

用法::

    python stmt_from_tb.py --tb <tb.csv> --mapping <stmt_mapping_v2.json> \
        --chart <科目余额表.xlsx> --customer <财务报表-202512.xlsx> --out <目录>
"""
from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path

BS_ASSETS = [
    "货币资金", "应收账款", "预付款项", "其他应收款", "存货", "固定资产", "使用权资产",
    "无形资产", "长期待摊费用", "递延所得税资产", "其他非流动资产",
]
BS_LIAB = [
    "应付账款", "预收款项", "合同负债", "应付职工薪酬", "应交税费", "其他应付款",
    "一年内到期的非流动负债", "其他流动负债", "租赁负债", "递延所得税负债",
]
BS_EQ = ["实收资本", "盈余公积", "未分配利润"]
IS_ITEMS = [
    "营业收入", "营业成本", "税金及附加", "销售费用", "管理费用", "研发费用", "财务费用",
    "其他收益", "资产处置收益", "营业外收入", "营业外支出", "所得税费用",
]


def norm(name: str) -> str:
    """去掉括号说明与空白，便于与报表项目名对齐。"""
    for ch in "（）()":
        name = name.replace(ch, "")
    return name.replace(" ", "").strip()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--tb", required=True)
    ap.add_argument("--mapping", required=True)
    ap.add_argument("--chart", required=True, help="科目余额表（提供 code4→一级科目名）")
    ap.add_argument("--balance-xlsx", default="", help="366 行余额表：按行归集一级科目（损益一码多行必须用它）")
    ap.add_argument("--customer", required=True, help="客户财务报表 xlsx（C 列=本年）")
    ap.add_argument("--out", required=True)
    a = ap.parse_args()

    import pandas as pd
    from openpyxl import load_workbook

    # 1) code4 → 一级科目名
    kb = pd.read_excel(a.chart)
    kb.columns = [str(c).strip() for c in kb.columns]
    code_col = next(c for c in kb.columns if "科目代码" in c)
    top_col = next(c for c in kb.columns if "一级科目" in c)
    kb["_c4"] = kb[code_col].astype(str).str.strip().str[:4]
    c4top = kb.dropna(subset=[top_col]).groupby("_c4")[top_col].first().to_dict()

    # 2) 一级科目金额
    agg: dict[str, float] = {}
    if a.balance_xlsx:
        # 客户余额表逐行带「一级科目」；一码多行（600101=COST/G&A/R&D/S&M）只有逐行归集才不会串味。
        bal = pd.read_excel(a.balance_xlsx)
        bal.columns = [str(c).strip() for c in bal.columns]
        b_code = next(c for c in bal.columns if "科目代码" in c)
        b_top = next(c for c in bal.columns if "一级科目" in c)
        b_end = next(c for c in bal.columns if "期末余额" in c)
        for _, row in bal.iterrows():
            t = str(row[b_top] or "").strip()
            if not t:
                continue
            agg[t] = agg.get(t, 0.0) + float(row[b_end] or 0)
    else:
        rows = list(csv.DictReader(open(a.tb, encoding="utf-8-sig")))
        for r in rows:
            top = c4top.get(r["code"][:4])
            if not top:
                continue
            agg[top] = agg.get(top, 0.0) + float(r["closing"] or 0)

    # 3) 一级科目 → 报表项目
    mapping = json.load(open(a.mapping, encoding="utf-8"))["mapping"]
    norm_map: dict[str, str] = {}
    for proj, accounts in mapping.items():
        for acc in accounts:
            norm_map[norm(acc)] = proj
    # 映射里有的科目名带限定语（如「租赁负债（明细含 Current）」），归一后仍不等于客户一级科目名；
    # 用「最长前缀」兜底：账户名以某个映射名开头即归该项目。前缀法比模糊匹配可解释。
    prefix_map = sorted({(norm(p), p) for p in mapping}, key=lambda x: -len(x[0]))

    def to_proj(acc_name: str) -> str | None:
        n = norm(acc_name)
        if n in norm_map:
            return norm_map[n]
        for np_, proj in prefix_map:
            if np_ and n.startswith(np_):
                return proj
        return None

    proj_sum: dict[str, float] = {}
    unmatched: list[tuple[str, float]] = []
    for name, amt in agg.items():
        proj = to_proj(name)
        if proj is None:
            if abs(amt) > 0.005:
                unmatched.append((name, round(amt, 2)))
            continue
        proj_sum[proj] = proj_sum.get(proj, 0.0) + amt

    # 4) 客户报表（C 列 = 2025）
    wb = load_workbook(a.customer, read_only=True, data_only=True)
    cust: dict[str, float] = {}
    for sheet in ("资产负债表", "利润表"):
        if sheet not in wb.sheetnames:
            continue
        for r in wb[sheet].iter_rows(values_only=True):
            label, val = r[0], (r[2] if len(r) > 2 else None)
            if isinstance(label, str) and isinstance(val, (int, float)):
                cust[label.strip()] = float(val)
    wb.close()

    # 5) 汇总与平衡
    assets = sum(proj_sum.get(k, 0.0) for k in BS_ASSETS)
    liab = -sum(proj_sum.get(k, 0.0) for k in BS_LIAB)      # 贷方为负，取正列示
    equity = -sum(proj_sum.get(k, 0.0) for k in BS_EQ)
    revenue = -proj_sum.get("营业收入", 0.0)
    cost = proj_sum.get("营业成本", 0.0)
    tax = proj_sum.get("税金及附加", 0.0)
    sell = proj_sum.get("销售费用", 0.0)
    admin = proj_sum.get("管理费用", 0.0)
    rd = proj_sum.get("研发费用", 0.0)
    fin = proj_sum.get("财务费用", 0.0)
    other_inc = -proj_sum.get("其他收益", 0.0)
    dispose = -proj_sum.get("资产处置收益", 0.0)
    non_op_inc = -proj_sum.get("营业外收入", 0.0)
    non_op_exp = proj_sum.get("营业外支出", 0.0)
    income_tax = proj_sum.get("所得税费用", 0.0)
    profit = revenue - cost - tax - sell - admin - rd - fin + other_inc + dispose + non_op_inc - non_op_exp - income_tax

    # 6) 对照
    cmp_rows = []
    for name, val in ([(k, sum(proj_sum.get(k, 0.0) for k in [k])) for k in BS_ASSETS] +
                      [(k, -proj_sum.get(k, 0.0)) for k in BS_LIAB + BS_EQ]):
        cust_v = cust.get(name)
        diff = None if cust_v is None else round(val - cust_v, 2)
        cmp_rows.append({"项目": name, "映射值": round(val, 2), "客户报表": cust_v,
                         "差": diff, "状态": "—" if diff is None else ("✔" if abs(diff) <= 0.05 else "差异")})
    for name, val in [("营业收入", revenue), ("营业成本", cost), ("税金及附加", tax),
                      ("销售费用", sell), ("管理费用", admin), ("研发费用", rd),
                      ("财务费用", fin), ("其他收益", other_inc), ("资产处置收益", dispose),
                      ("营业外收入", non_op_inc), ("营业外支出", non_op_exp),
                      ("所得税费用", income_tax), ("净利润", profit)]:
        cust_v = cust.get(name)
        diff = None if cust_v is None else round(val - cust_v, 2)
        cmp_rows.append({"项目": name, "映射值": round(val, 2), "客户报表": cust_v,
                         "差": diff, "状态": "—" if diff is None else ("✔" if abs(diff) <= 0.05 else "差异")})

    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    csv_path = out / "三表对照_客户报表.csv"
    with csv_path.open("w", newline="", encoding="utf-8-sig") as fh:
        w = csv.DictWriter(fh, fieldnames=["项目", "映射值", "客户报表", "差", "状态"])
        w.writeheader()
        w.writerows(cmp_rows)

    summary = {
        "schema": "auditpine.stmt-from-tb/1",
        "assets": round(assets, 2),
        "liabilities": round(liab, 2),
        "equity": round(equity, 2),
        "profit": round(profit, 2),
        "balance_check": round(assets - liab - equity - profit, 2),
        "differences": [r for r in cmp_rows if r["状态"] == "差异"],
        "unmapped_accounts": unmatched,
        "matched": sum(1 for r in cmp_rows if r["状态"] == "✔"),
        "compared": sum(1 for r in cmp_rows if r["状态"] != "—"),
        "csv": str(csv_path),
    }
    (out / "三表对照_汇总.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0 if not summary["differences"] else 4


if __name__ == "__main__":
    raise SystemExit(main())
