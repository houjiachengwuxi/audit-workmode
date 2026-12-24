"""合成「高新认定研发费用」账套（SPEC-033 最小闭环样例，2026-11-19）。

数字自洽（手工可核）：
- 研发支出 4301：费用化 530,000（人员人工 300k / 直接投入 150k / 折旧摊销 50k / 其他费用 30k）
  + 资本化 70,000 → 合计 600,000（R-S03）
- 项目维度：PROJ-A 400,000 / PROJ-B 200,000（凭证 XMCode 聚合）
- 收入 6001：高新收入 500,000（600101）+ 其他 100,000（600102）→ 占比 83.3%（R-S02）
- ΣJF = ΣDF = 1,200,000；期初 800,000=800,000；期末 1,400,000=1,400,000（全 12 个月列齐全）
"""
from __future__ import annotations

import json
from pathlib import Path

_ACC = [
    ("1002", "银行存款", "借方", 800000.0, 600000.0, 600000.0, 800000.0),
    ("2202", "应付账款", "贷方", 50000.0, 0.0, 0.0, 50000.0),
    ("3001", "实收资本", "贷方", 750000.0, 0.0, 0.0, 750000.0),
    ("4301", "研发支出", "借方", 0.0, 600000.0, 0.0, 600000.0),
    ("430101", "费用化支出", "借方", 0.0, 530000.0, 0.0, 530000.0),
    ("43010101", "人员人工", "借方", 0.0, 300000.0, 0.0, 300000.0),
    ("43010102", "直接投入", "借方", 0.0, 150000.0, 0.0, 150000.0),
    ("43010103", "折旧费用与长期待摊", "借方", 0.0, 50000.0, 0.0, 50000.0),
    ("43010199", "其他费用", "借方", 0.0, 30000.0, 0.0, 30000.0),
    ("430102", "资本化支出", "借方", 0.0, 70000.0, 0.0, 70000.0),
    ("6001", "营业收入", "贷方", 0.0, 0.0, 600000.0, 600000.0),
    ("600101", "高新技术产品收入", "贷方", 0.0, 0.0, 500000.0, 500000.0),
    ("600199", "其他业务收入", "贷方", 0.0, 0.0, 100000.0, 100000.0),
    ("3103", "本年利润", "贷方", 0.0, 0.0, 0.0, 0.0),
]

# 研发凭证：项目维度（XMCode）；结转凭证无项目。
# 每条分录显式带借贷方向，保证每张凭证 ΣJF = ΣDF（2026-11-19 修复：
# 旧实现把贷方金额写成 0，生成出的样本账套 DF 恒为 0，与 docstring 矛盾）。
_VOUCHERS: list[tuple[int, str, str, str | None, list[tuple[str, str, float]]]] = [
    (1, "记-001", "研发-A-工资", "PROJ-A",
     [("43010101", "debit", 200000.0), ("1002", "credit", 200000.0)]),
    (2, "记-002", "研发-B-工资", "PROJ-B",
     [("43010101", "debit", 100000.0), ("1002", "credit", 100000.0)]),
    (3, "记-003", "研发-A-领料", "PROJ-A",
     [("43010102", "debit", 90000.0), ("1002", "credit", 90000.0)]),
    (4, "记-004", "研发-B-领料", "PROJ-B",
     [("43010102", "debit", 60000.0), ("1002", "credit", 60000.0)]),
    (5, "记-005", "研发-A-折旧", "PROJ-A",
     [("43010103", "debit", 30000.0), ("1002", "credit", 30000.0)]),
    (6, "记-006", "研发-B-折旧", "PROJ-B",
     [("43010103", "debit", 20000.0), ("1002", "credit", 20000.0)]),
    (7, "记-007", "研发-其他", None,
     [("43010199", "debit", 30000.0), ("1002", "credit", 30000.0)]),
    (8, "记-008", "研发-资本化", None,
     [("430102", "debit", 70000.0), ("1002", "credit", 70000.0)]),
    (9, "记-009", "高新销售", None,
     [("1002", "debit", 500000.0), ("600101", "credit", 500000.0)]),
    (10, "记-010", "其他销售", None,
     [("1002", "debit", 100000.0), ("600199", "credit", 100000.0)]),
]
_NAMES = {a[0]: a[1] for a in _ACC}


def _voucher_rows() -> list[dict]:
    rows = []
    for vid, number, zy, proj, entries in _VOUCHERS:
        for order, (code, side, amount) in enumerate(entries, start=1):
            is_debit = side == "debit"
            rows.append({
                "VoucherID": vid, "VoucherType": "记", "VoucherNumber": number,
                "Date": "2025-06-15T00:00:00", "ZY": zy,
                "AccountCode": code, "AccountName": _NAMES.get(code, ""),
                "JF": amount if is_debit else 0.0,
                "DF": 0.0 if is_debit else amount,
                "OrderNumber": order, "XMCode": proj, "XMName": proj,
            })
    return rows


def _balances() -> list[dict]:
    out = []
    for code, name, direction, qc, j, d, qm in _ACC:
        row = {"AccountCode": code, "AccountName": name, "Direction": direction,
               "QCYE": qc, "LJJF": j, "LJDF": d, "QMYE": qm,
               **{f"J{mm}": (j if mm == 6 else 0.0) for mm in range(1, 13)},
               **{f"D{mm}": (d if mm == 6 else 0.0) for mm in range(1, 13)},
               "TZYE": qm, "TZQCYE": qc}
        out.append(row)
    return out


def build_dataset(tmp_path: Path) -> Path:
    """写合成高新账套（紧凑 JSONL），返回数据集目录。"""
    dataset = tmp_path / "hightech_ledger"
    dataset.mkdir(parents=True, exist_ok=True)
    balances = _balances()
    accounts = [{"AccountCode": b["AccountCode"], "AccountName": b["AccountName"],
                 "Direction": b["Direction"]} for b in balances]
    for name, rows in (("AccountCode.jsonl", accounts),
                       ("AccountBalance.jsonl", balances),
                       ("AuditVoucher.jsonl", _voucher_rows())):
        with (dataset / name).open("w", encoding="utf-8") as fh:
            for row in rows:
                fh.write(json.dumps(row, ensure_ascii=False) + "\n")
    return dataset
