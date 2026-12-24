"""合成「财务收支专项」账套（SPEC-031 样例，2026-11-19，P2-1 多类型验证）。

数字自洽：收入 1,500,000；成本 900,000；费用 300,000；支出合计 1,200,000；
支出率 80%（R-S31-01 阈值 100%）。ΣJF = ΣDF；期初/期末借贷两侧相等。
"""
from __future__ import annotations

import json
from pathlib import Path

_ACC = [
    ("1002", "银行存款", "借方", 2_000_000.0, 1_200_000.0, 1_500_000.0, 2_300_000.0),
    ("3001", "实收资本", "贷方", 2_000_000.0, 0.0, 0.0, 2_000_000.0),
    ("6001", "营业收入", "贷方", 0.0, 0.0, 1_500_000.0, 1_500_000.0),
    ("6401", "营业成本", "借方", 0.0, 900_000.0, 0.0, 900_000.0),
    ("6601", "管理费用", "借方", 0.0, 300_000.0, 0.0, 300_000.0),
    ("2202", "应付账款", "贷方", 0.0, 0.0, 0.0, 0.0),
]

_VOUCHERS = [
    (1, "记-001", "销售收款", [("1002", 1_500_000.0), ("6001", 0.0)]),
    (2, "记-002", "采购付款", [("6401", 700_000.0), ("1002", 0.0)]),
    (3, "记-003", "采购付款", [("6401", 200_000.0), ("1002", 0.0)]),
    (4, "记-004", "工资支出", [("6601", 180_000.0), ("1002", 0.0)]),
    (5, "记-005", "办公支出", [("6601", 70_000.0), ("1002", 0.0)]),
    (6, "记-006", "差旅支出", [("6601", 50_000.0), ("1002", 0.0)]),
]
_NAMES = {a[0]: a[1] for a in _ACC}


def build_dataset(tmp_path: Path) -> Path:
    dataset = Path(tmp_path) / "finance_ledger"
    dataset.mkdir(parents=True, exist_ok=True)
    balances = []
    for code, name, direction, qc, j, d, qm in _ACC:
        balances.append({
            "AccountCode": code, "AccountName": name, "Direction": direction,
            "QCYE": qc, "LJJF": j, "LJDF": d, "QMYE": qm,
            **{f"J{mm}": (j if mm == 6 else 0.0) for mm in range(1, 13)},
            **{f"D{mm}": (d if mm == 6 else 0.0) for mm in range(1, 13)},
            "TZYE": qm, "TZQCYE": qc,
        })
    rows = []
    for vid, number, zy, entries in _VOUCHERS:
        for order, (code, amount) in enumerate(entries, start=1):
            rows.append({
                "VoucherID": vid, "VoucherType": "记", "VoucherNumber": number,
                "Date": "2025-06-15T00:00:00", "ZY": zy,
                "AccountCode": code, "AccountName": _NAMES.get(code, ""),
                "JF": amount, "DF": 0.0,
                "OrderNumber": order,
            })
        # 借贷配对：每张凭证补一条对方分录（银行/收入/成本/费用）
        first_code, amount = entries[0]
        counter = "1002" if first_code != "1002" else "6001"
        rows.append({
            "VoucherID": vid, "VoucherType": "记", "VoucherNumber": number,
            "Date": "2025-06-15T00:00:00", "ZY": zy,
            "AccountCode": counter, "AccountName": _NAMES.get(counter, ""),
            "JF": 0.0, "DF": amount, "OrderNumber": len(entries) + 1,
        })
    accounts = [{"AccountCode": b["AccountCode"], "AccountName": b["AccountName"],
                 "Direction": b["Direction"]} for b in balances]
    for name, data in (("AccountCode.jsonl", accounts),
                       ("AccountBalance.jsonl", balances),
                       ("AuditVoucher.jsonl", rows)):
        with (dataset / name).open("w", encoding="utf-8") as fh:
            for row in data:
                fh.write(json.dumps(row, ensure_ascii=False) + "\n")
    return dataset
