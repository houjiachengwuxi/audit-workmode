#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""两跳桥：ERP 凭证号(JSCT_FAAD…) ↔ 中文凭证号(记_…)。

为什么需要两跳
--------------
* `journal.csv` 的凭证号取自 ERP GL 的 **`Voucher number`** 列（`JSCT_FAAD000001935`）；
* 影像文件名用的是 **中文凭证号**（`记_000120651`）；
* 两套号没有直接对照。但中间的“短号”两边都有：

    GL `Voucher number` ⇄ GL `Journal Number`（`JSCT-227316`）
    客户序时账 `编号`（`JSCT-202131`）⇄ `凭证编号（对应凭证）`（`记_…`）

所以：JSCT_FAAD → 短号 → 记_号。

用法::

    python build_voucher_bridge.py --gl "<GL 2025.xlsx>" --journal "<示例企业乙序时账2025.xlsx>" --out <目录>
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--gl", required=True, help="ERP GL（含 Voucher number 与 Journal Number）")
    ap.add_argument("--journal", required=True, help="客户序时账（含 编号 与 记_号）")
    ap.add_argument("--out", required=True)
    a = ap.parse_args()

    import pandas as pd

    # 1) GL：Voucher number ↔ Journal Number
    gl = pd.read_excel(a.gl, sheet_name=0, usecols=["Journal Number", "Voucher number"])
    gl.columns = ["short_no", "erp_no"]
    gl = gl.astype(str).dropna()
    gl = gl[(gl["short_no"].str.contains("JSCT-", na=False)) &
            (gl["erp_no"].str.contains("JSCT", na=False))]
    hop1 = gl.drop_duplicates()
    short_to_erp = hop1.groupby("short_no")["erp_no"].apply(lambda s: sorted(set(s))).to_dict()

    # 2) 客户序时账：短号 ↔ 记_号
    jn = pd.read_excel(a.journal, sheet_name=0)
    jn.columns = [str(c).strip() for c in jn.columns]
    short_col = next((c for c in jn.columns
                      if jn[c].astype(str).str.contains("^JSCT-", regex=True, na=False).any()), None)
    cn_col = next((c for c in jn.columns
                   if jn[c].astype(str).str.contains("记_", na=False).any()), None)
    if not short_col or not cn_col:
        print(f"序时账未识别到列：short={short_col} cn={cn_col}\n列名：{list(jn.columns)}")
        return 2
    hop2 = jn[[short_col, cn_col]].astype(str).drop_duplicates()
    short_to_cn = hop2.groupby(short_col)[cn_col].apply(lambda s: sorted(set(s))).to_dict()

    # 3) 合成
    rows = []
    for short, erps in short_to_erp.items():
        for cn in short_to_cn.get(short, []):
            for erp in erps:
                rows.append({"erp_voucher": erp, "cn_voucher": cn, "short_no": short})
    out_pairs = pd.DataFrame(rows, columns=["erp_voucher", "cn_voucher", "short_no"])

    matched_short = sum(1 for s in short_to_erp if s in short_to_cn)
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    csv_path = out / "凭证号对照_ERP到记号.csv"
    out_pairs.to_csv(csv_path, index=False, encoding="utf-8-sig")

    report = {
        "schema": "auditpine.voucher-bridge/2",
        "hops": "GL: Voucher number <- Journal Number; 序时账: 编号 <- 记_号",
        "gl_rows": int(len(gl)),
        "journal_rows": int(len(jn)),
        "short_in_gl": len(short_to_erp),
        "short_in_journal": len(short_to_cn),
        "short_matched": matched_short,
        "short_unmatched": len(short_to_erp) - matched_short,
        "pairs": int(len(out_pairs)),
        "erp_unique": int(out_pairs["erp_voucher"].nunique()),
        "cn_unique": int(out_pairs["cn_voucher"].nunique()),
        "csv": str(csv_path),
        "note": "同一记_号可对应多个 ERP 号（一个中文凭证跨多张 ERP 凭证），回填须取全部。",
    }
    (out / "凭证号对照_报告.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
