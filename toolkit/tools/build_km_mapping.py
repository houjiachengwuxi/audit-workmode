#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""把「客户科目 → 报表项目 → 东林审核表」连成一张可用的映射表。

三个来源
--------
1. 客户一级科目：`tb.csv`（225 行，来自客户全年余额表）；
2. 报表项目：`0_协同工作区\\2_分析结论\\stmt_mapping_v2.json`（36 项，已对平客户报表）；
3. 审核表名：东林主系统 `KM` 工作表（H=审核表名，I=审核表对象，J=标准科目码）。

为什么需要别名表
----------------
KM 用的是会计科目名的另一种叫法（预付账款/主营业务收入/营业税金及附加…），
与报表项目名（预付款项/营业收入/税金及附加）不一致，直接精确匹配会漏 10 项。
别名只做"同一概念的两种写法"，不改语义；无对应表的显式标 `UNRESOLVED`，不猜。

用法::

    python build_km_mapping.py --tb <tb.csv> --mapping <stmt_mapping_v2.json> \
        --workbook <东林主系统.xlsx> --out <输出目录>
"""
from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path

# 报表项目 → KM 审核表对象的别名（只补"叫法不同"，不改含义）
ALIAS = {
    "预付款项": ["预付账款"],
    "存货": ["原材料", "库存商品", "生产成本", "制造费用"],
    "预收款项": ["预收账款"],
    "实收资本": ["股本"],
    "未分配利润": ["利润分配"],
    "营业收入": ["主营业务收入", "其他业务收入"],
    "营业成本": ["主营业务成本", "其他业务成本"],
    "税金及附加": ["营业税金及附加"],
    "资产处置收益": ["资产处置损益"],
    # KM 没有独立"一年内到期的非流动负债"行（只有 A34-2 一年内到期的非流动资产）；
    # 客户实际把租赁负债_流动 3,145,983.32 列在「其他流动负债」，与 KM 的 B14 一致。
    "一年内到期的非流动负债": ["其他流动负债"],
}

# 这些报表项目在 KM 里对应多张表，逐项列出便于核对
MULTI = {"存货", "营业收入", "营业成本"}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--tb", required=True)
    ap.add_argument("--mapping", required=True)
    ap.add_argument("--workbook", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()

    from openpyxl import load_workbook

    tb = list(csv.DictReader(open(a.tb, encoding="utf-8-sig")))
    codes4 = sorted({r["code"][:4] for r in tb})
    mapping = json.load(open(a.mapping, encoding="utf-8"))["mapping"]

    wb = load_workbook(a.workbook, read_only=True, data_only=True)
    ws = wb["KM"]
    obj_to_tbl: dict[str, str] = {}
    for r in ws.iter_rows(min_row=2, values_only=True):
        tbl, obj = r[7], r[8]
        if obj and obj not in obj_to_tbl:
            obj_to_tbl[str(obj).strip()] = str(tbl or "").strip()
    wb.close()

    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    rows, unresolved = [], []

    for proj, accounts in mapping.items():
        targets: list[str] = []
        if proj in obj_to_tbl:
            targets = [proj]
        elif proj in ALIAS:
            targets = [t for t in ALIAS[proj] if t in obj_to_tbl]
        if not targets:
            unresolved.append(proj)
            rows.append({
                "报表项目": proj, "客户一级科目": "；".join(accounts),
                "审核表名": "UNRESOLVED", "审核表对象": "",
                "依据": "KM 无对应对象，需人工指定", "备注": "",
            })
            continue
        for t in targets:
            rows.append({
                "报表项目": proj,
                "客户一级科目": "；".join(accounts),
                "审核表名": obj_to_tbl[t],
                "审核表对象": t,
                "依据": "直接匹配" if proj == t else f"别名：{proj}→{t}",
                "备注": "多表合一，需按明细拆分" if proj in MULTI else "",
            })

    csv_path = out / "科目到审核表_映射.csv"
    with csv_path.open("w", newline="", encoding="utf-8-sig") as fh:
        w = csv.DictWriter(fh, fieldnames=["报表项目", "客户一级科目", "审核表名", "审核表对象", "依据", "备注"])
        w.writeheader()
        w.writerows(rows)

    resolved = [r for r in rows if r["审核表名"] != "UNRESOLVED"]
    report = {
        "schema": "auditpine.km-mapping/1",
        "rows": len(rows),
        "resolved": len(resolved),
        "unresolved": unresolved,
        "multi_table_items": sorted(MULTI),
        "codes4_in_tb": len(codes4),
        "csv": str(csv_path),
    }
    (out / "科目到审核表_映射.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
