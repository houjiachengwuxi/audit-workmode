#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""抽凭计划（覆盖率法）：从 journal.csv 生成抽样计划。

规则（见 7_草稿\\底稿\\抽凭抽样规则_20261213.md）
------------------------------------------------
1. 大额层：每科目按金额降序累计至该科目本年发生额的 60%，单笔 ≥100,000；
2. 风险层：期末集中（12 月）、异常摘要（空/reconcile/Pass through/Timesheet/Transfer/对冲/结转）；
   关联方层无法在此计算——journal.csv 不含对方单位字段，由底稿侧叠加；
3. 随机层：其余对象 seed=2025 抽 20 条；
4. 总量封顶 400：超则覆盖率目标 60%→50%→40% 逐级降，风险层一条不删。

抽样单元 = 凭证 × 科目。
"""
from __future__ import annotations

import argparse
import json
import random
from pathlib import Path

import pandas as pd

RISK_KW = ("reconcile", "pass through", "timesheet", "transfer", "对冲", "结转")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--journal", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--seed", type=int, default=2025)
    ap.add_argument("--cap", type=int, default=400)
    ap.add_argument("--per-account-cap", type=int, default=10)
    a = ap.parse_args()

    df = pd.read_csv(a.journal, encoding="utf-8-sig", dtype=str)
    for c in ("借方", "贷方"):
        df[c] = pd.to_numeric(df[c], errors="coerce").fillna(0.0)
    df["月"] = pd.to_numeric(df["月"], errors="coerce").fillna(0).astype(int)
    df["金额"] = df["借方"] + df["贷方"]

    # 抽样单元：凭证 × 科目
    g = (df.groupby(["凭证号", "科目代码"], as_index=False)
           .agg(科目名称=("科目名称", "first"), 月=("月", "max"),
                金额=("金额", "sum"), 行数=("金额", "size"),
                摘要=("行摘要", "first")))
    g["摘要"] = g["摘要"].fillna("")
    # 科目本年发生额（借方+贷方合计）
    acct_total = g.groupby("科目代码")["金额"].sum().to_dict()

    risk_month = g["月"] == 12
    risk_text = g["摘要"].str.lower().apply(lambda s: any(k in s for k in RISK_KW)) | (g["摘要"] == "")
    # 抽样范围：排除不需抽凭的科目（银行存款/现金/中转/往来挂账类），其余按科目名关键字纳入四组
    EXCL = ("bank", "cash", "transitional", "suspense")
    INCL = ("receivable", "payable", "prepaid", "advance", "inventory", "fixed asset",
            "right-of-use", "intangible", "deferred", "expense", "cost", "salary", "welfare",
            "tax", "revenue", "sales", "material", "construction", "accrued")
    name = g["科目名称"].fillna("").astype(str).str.lower()
    g["纳入范围"] = name.apply(lambda s: (not any(k in s for k in EXCL)) and any(k in s for k in INCL))
    g = g[g["纳入范围"]].copy()
    acct_total = g.groupby("科目代码")["金额"].sum().to_dict()
    g["风险_期末"] = risk_month
    g["风险_摘要"] = risk_text

    # 分层配额：大额优先，风险按"关键词 > 期末集中 > 空摘要"排序，随机固定 20，总量封顶
    KW_ONLY = g[g["摘要"].astype(str).str.lower().str.contains("|".join(RISK_KW), regex=True, na=False)]
    EMPTY = g[g["摘要"] == ""]
    MONTH = g[g["月"] == 12]

    picked: dict[tuple, dict] = {}
    def take(frame, tag, limit=None):
        n = 0
        for _, row in frame.sort_values("金额", ascending=False).iterrows():
            k = (row["凭证号"], row["科目代码"])
            if k in picked:
                continue
            if limit is not None and n >= limit:
                break
            picked[k] = {**row.to_dict(), "科目代码": row["科目代码"], "层": tag}
            n += 1

    chosen: list[dict] = []
    for target in (0.60, 0.50, 0.40):
        picked.clear()
        for acct, sub in g.groupby("科目代码"):
            total = acct_total.get(acct, 0.0) or 0.0
            cum = 0.0
            for _, row in sub.sort_values("金额", ascending=False).iterrows():
                if total > 0 and cum >= total * target:
                    break
                if row["金额"] >= 100_000 and sum(1 for k2 in picked if k2[1] == acct) < a.per_account_cap:
                    k = (row["凭证号"], acct)
                    if k not in picked:
                        picked[k] = {**row.to_dict(), "科目代码": acct, "层": "大额"}
                        cum += row["金额"]
        take(KW_ONLY, "风险:异常摘要", limit=100)
        take(MONTH, "风险:期末集中", limit=60)
        take(EMPTY, "风险:空摘要", limit=40)
        chosen = list(picked.values())
        if len(chosen) <= a.cap:
            break
    if len(chosen) > a.cap:
        chosen = chosen[: a.cap]
    # 随机层补 20（不在已选中的对象中）
    pool = g[[(r, c) not in {(x["凭证号"], x["科目代码"]) for x in chosen}
             for r, c in zip(g["凭证号"], g["科目代码"])]]
    random.seed(a.seed)
    k = min(20, len(pool))
    for _, row in pool.sample(n=k) .iterrows() if k else []:
        chosen.append({**row.to_dict(), "科目代码": row["科目代码"], "层": "随机"})

    out = pd.DataFrame(chosen)[
        ["凭证号", "科目代码", "科目名称", "月", "金额", "层", "风险_期末", "风险_摘要", "摘要"]
    ].rename(columns={"层": "抽样依据"})
    out["抽样依据"] = out.apply(
        lambda r: "大额" if r["抽样依据"] == "大额"
        else ("随机(seed=2025)" if r["抽样依据"].startswith("随机") else r["抽样依据"]), axis=1)
    out = out.sort_values(["科目代码", "金额"], ascending=[True, False])

    p = Path(a.out)
    p.mkdir(parents=True, exist_ok=True)
    csv_path = p / "抽凭计划_终版.csv"
    out.to_csv(csv_path, index=False, encoding="utf-8-sig")

    # 覆盖度
    cov = []
    for acct, sub in out.groupby("科目代码"):
        total = acct_total.get(acct, 0.0)
        cov.append({
            "科目代码": acct,
            "样本笔数": int(len(sub)),
            "科目总笔数": int((g["科目代码"] == acct).sum()),
            "样本金额": round(float(sub["金额"].sum()), 2),
            "科目本年发生额": round(float(total), 2),
            "覆盖率": round(float(sub["金额"].sum()) / total, 4) if total else None,
        })
    cov_df = pd.DataFrame(cov)
    if len(cov_df):
        cov_df = cov_df.sort_values("科目本年发生额", ascending=False)
    cov_df.to_csv(p / "抽凭覆盖度.csv", index=False, encoding="utf-8-sig")

    summary = {
        "schema": "auditpine.sample-plan/1",
        "unit": "凭证×科目",
        "pool_objects": int(len(g)),
        "sample": int(len(out)),
        "sample_amount": round(float(out["金额"].sum()), 2),
        "by_layer": out["抽样依据"].value_counts().to_dict(),
        "cap": a.cap,
        "cap_triggered": len(out) >= a.cap,
        "seed": a.seed,
        "limitation": "journal.csv 无对方单位字段：关联方层未在此叠加，需由底稿侧按往来单位表补充。",
    }
    (p / "抽凭计划_汇总.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
