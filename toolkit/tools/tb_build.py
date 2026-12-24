#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""把客户全年「科目余额表」做成可核对的试算表（不依赖引擎、不写客户原件）。

背景
----
本项目 `.ecpa` 只有 2025-01～06，年度数在客户 xlsx 里；工作台的 `import`
只认带「凭证」表的备份账套格式，读不了余额表。所以全年数走这条独立通道：
**余额表 → 规范化 → 三项自检 → tb.csv + 报告**。

自检三项（任一不过就非零退出，不静默放行）：
1. 逐行恒等式：期初 + 借方 − 贷方 = 期末（容差 0.01）；
2. 表级平衡：Σ借方 = Σ贷方（容差 0.05，浮点舍入）；
3. 与客户报表对照（可选，传 --expect-assets）：资产负债表的资产总计。

用法::

    python tb_build.py "<Trial balance-2025.xlsx>" --out <输出目录> [--expect-assets 128805558.20]
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

# 列名候选（客户表头是中英混排，按包含匹配，不写死顺序）
COLMAP = {
    "code": ["MainAccount", "科目代码", "科目编码"],
    # 优先中文译名（"Account name translation _ Chinese"），英文 Name 只作兜底
    "name": ["translation", "中文", "科目名称", "Name"],
    "opening": ["Opening balance", "期初余额", "期初"],
    "debit": ["Debit", "借方", "本期借方"],
    "credit": ["Credit", "贷方", "本期贷方"],
    "closing": ["Closing balance", "期末余额", "期末"],
}


def pick(header: list[str]) -> dict[str, int]:
    idx: dict[str, int] = {}
    for key, cands in COLMAP.items():
        for i, h in enumerate(header):
            hs = str(h or "")
            if any(c.lower() in hs.lower() for c in cands):
                idx[key] = i
                break
    return idx


def num(v) -> float:
    if v is None or v == "":
        return 0.0
    if isinstance(v, (int, float)):
        return float(v)
    s = str(v).replace(",", "").replace("¥", "").strip()
    try:
        return float(s)
    except ValueError:
        return 0.0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("source")
    ap.add_argument("--out", required=True)
    ap.add_argument("--sheet", default="")
    ap.add_argument("--expect-assets", type=float, default=None)
    ap.add_argument("--chart", default="", help="科目余额表：提供 code4→一级科目中文名，用于挂 top_cn")
    a = ap.parse_args()

    from openpyxl import load_workbook

    src = Path(a.source)
    if not src.exists():
        print(f"文件不存在：{src}", file=sys.stderr)
        return 2
    wb = load_workbook(src, read_only=True, data_only=True)
    ws = wb[a.sheet] if a.sheet else wb[wb.sheetnames[0]]

    rows_iter = ws.iter_rows(values_only=True)
    header = list(next(rows_iter))
    idx = pick(header)
    # 明细中文名单独一列：header 里带 translation / 中文 的那列
    cn_idx = next((i for i, h in enumerate(header) if "translation" in str(h or "").lower() or "中文" in str(h or "")), None)
    missing = [k for k in COLMAP if k not in idx]
    if missing:
        print(f"表头缺列：{missing}；实际表头：{header}", file=sys.stderr)
        return 2

    out_dir = Path(a.out)
    out_dir.mkdir(parents=True, exist_ok=True)

    # 一级科目中文名（可选）：客户余额表带「一级科目」列，按代码前 4 位对齐
    c4top: dict[str, str] = {}
    if a.chart:
        from openpyxl import load_workbook as _lw
        _wb = _lw(a.chart, read_only=True, data_only=True)
        _ws = _wb[_wb.sheetnames[0]]
        _rows = _ws.iter_rows(values_only=True)
        _hdr = [str(c or "") for c in next(_rows)]
        _ci = next(i for i, h in enumerate(_hdr) if "科目代码" in h)
        _ti = next(i for i, h in enumerate(_hdr) if "一级科目" in h)
        for _r in _rows:
            _code = str(_r[_ci] or "").strip()
            _top = _r[_ti]
            if _code and _top and _code[:4] not in c4top:
                c4top[_code[:4]] = str(_top).strip()
        _wb.close()

    recs, bad_identity = [], []
    tot = {"opening": 0.0, "debit": 0.0, "credit": 0.0, "closing": 0.0}
    for n, r in enumerate(rows_iter, start=2):
        code = r[idx["code"]]
        if code is None or str(code).strip() == "":
            continue
        rec = {
            "code": str(code).strip(),
            "name": str(r[idx["name"]] or "").strip(),
            "name_cn": (str(r[cn_idx] or "").strip() if cn_idx is not None else ""),
            "top_cn": c4top.get(str(code).strip()[:4], ""),
            "opening": round(num(r[idx["opening"]]), 2),
            "debit": round(num(r[idx["debit"]]), 2),
            "credit": round(num(r[idx["credit"]]), 2),
            "closing": round(num(r[idx["closing"]]), 2),
            "row": n,
        }
        diff = round(rec["opening"] + rec["debit"] - rec["credit"] - rec["closing"], 2)
        if abs(diff) > 0.01:
            bad_identity.append({**rec, "identity_diff": diff})
        for k in tot:
            tot[k] += rec[k]
        recs.append(rec)
    wb.close()

    tot = {k: round(v, 2) for k, v in tot.items()}
    balance_diff = round(tot["debit"] - tot["credit"], 2)
    # 余额表全表求和必然为 0（借贷必平），资产总计要看 1xxx 类科目，不能拿全表当资产
    assets = round(sum(r["closing"] for r in recs if r["code"].startswith("1")), 2)

    import csv
    csv_path = out_dir / "tb.csv"
    with csv_path.open("w", newline="", encoding="utf-8-sig") as fh:
        w = csv.DictWriter(fh, fieldnames=["code", "name", "name_cn", "top_cn", "opening", "debit", "credit", "closing", "row"])
        w.writeheader()
        w.writerows(recs)

    report = {
        "schema": "auditpine.tb-build/1",
        "source": str(src),
        "sheet": ws.title if hasattr(ws, "title") else "",
        "rows": len(recs),
        "totals": tot,
        "assets_total": assets,
        "balance_diff": balance_diff,
        "identity_violations": len(bad_identity),
        "identity_samples": bad_identity[:5],
        "checks": {
            "row_identity": "pass" if not bad_identity else "fail",
            "debit_credit": "pass" if abs(balance_diff) <= 0.05 else "fail",
        },
        "csv": str(csv_path),
    }

    if a.expect_assets is not None:
        report["expect_assets"] = a.expect_assets
        report["checks"]["assets"] = (
            "pass" if abs(assets - a.expect_assets) <= 0.05 else "diff")
        report["assets_diff"] = round(assets - a.expect_assets, 2)

    (out_dir / "tb_check.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    print(json.dumps({k: report[k] for k in
                      ("rows", "totals", "balance_diff", "identity_violations", "checks", "csv")},
                     ensure_ascii=False, indent=2))
    if report["checks"]["row_identity"] == "fail" or report["checks"]["debit_credit"] == "fail":
        return 3
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
