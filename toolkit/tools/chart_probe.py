#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""账套科目体系探针：按一级科目聚合，并给出"按代码首位"与"按名称语义"两套分类的对照。

用于回答一个具体问题：客户的科目编码体系是否与标准模板一致（不一致则报表必然算错）。

用法::

    node engine.mjs accounts --limit 999 > accounts.json
    python chart_probe.py accounts.json
"""
from __future__ import annotations

import json
import re
import sys
from collections import defaultdict

# 名称语义 → 报表大类（顺序敏感：先匹配先归）
NAME_RULES = [
    ("损益-收入", re.compile(r"营业收入|主营收入|其他业务收入|利息收入|手续费|佣金|租金收入")),
    ("损益-成本", re.compile(r"营业成本|主营成本|其他业务成本|营业税金|税金及附加")),
    ("损益-费用", re.compile(r"销售费用|管理费用|研发费用|财务费用|制造费用|销售费用|工资|折旧|摊销|差旅|办公|咨询|服务费|手续费")),
    ("损益-其他", re.compile(r"投资收益|公允价值|资产减值|信用减值|营业外|所得税|其他收益|资产处置")),
    ("权益", re.compile(r"实收资本|股本|资本公积|盈余公积|未分配利润|本年利润|所有者权益")),
    ("负债", re.compile(r"应付|预收|应交|其他应付款|短期借款|长期借款|应付职工薪酬|应付账款|合同负债")),
    ("资产", re.compile(r"存款|现金|应收|预付|存货|固定资产|无形资产|长期待摊|在建工程|原材料|库存商品|存款|投资|商誉")),
]

# 标准模板的"代码首位 → 大类"（多数财务软件约定）
CODE_FIRST = {"1": "资产", "2": "负债", "3": "权益", "4": "权益", "5": "成本", "6": "损益"}


def num(x) -> float:
    try:
        return float(x or 0)
    except (TypeError, ValueError):
        return 0.0


def net(row) -> float:
    return num(row.get("期末借方")) - num(row.get("期末贷方"))


def classify_by_name(name: str) -> str:
    for label, rx in NAME_RULES:
        if rx.search(name or ""):
            return label
    return "未分类"


def load_json(path: str):
    raw = open(path, "rb").read()
    for enc in ("utf-8-sig", "utf-16", "gb18030"):
        try:
            return json.loads(raw.decode(enc))
        except (UnicodeDecodeError, json.JSONDecodeError):
            continue
    raise SystemExit(f"无法解析 JSON：{path}（尝试过 utf-8-sig / utf-16 / gb18030）")


def main() -> int:
    if len(sys.argv) < 2:
        print(__doc__)
        return 1
    data = load_json(sys.argv[1])
    rows = data["rows"] if isinstance(data, dict) else data

    top = defaultdict(lambda: {"name": "", "children": 0, "net": 0.0})
    for r in rows:
        code = str(r.get("科目编码", "")).strip()
        if not code:
            continue
        head = code[:4] if len(code) >= 4 else code
        if code == head:
            top[head]["name"] = r.get("科目名称", "")
        top[head]["children"] += 1
        top[head]["net"] += net(r)

    print(f"科目总数 {len(rows)}，一级科目 {len(top)}\n")
    print(f"{'代码':<6}{'一级科目名称':<20}{'子目':>4}{'期末净额(借-贷)':>20}  代码首位含义  名称语义")
    print("-" * 100)

    by_code_first = defaultdict(float)
    by_name = defaultdict(float)
    mismatch = []
    for code in sorted(top):
        v = top[code]
        cf = CODE_FIRST.get(code[0], "?")
        nm = classify_by_name(v["name"])
        by_code_first[cf] += v["net"]
        by_name[nm] += v["net"]
        mark = "" if (cf == nm or cf == "?" or nm == "未分类") else "  <== 不一致"
        if mark:
            mismatch.append((code, v["name"], cf, nm, v["net"]))
        print(f"{code:<6}{v['name'][:18]:<20}{v['children']:>4}{v['net']:>20,.2f}  {cf:<10}  {nm}{mark}")

    print("\n=== 两套分类的小计 ===")
    keys = sorted(set(by_code_first) | set(by_name))
    print(f"{'大类':<12}{'按代码首位':>20}{'按名称语义':>20}{'差':>20}")
    for k in keys:
        a, b = by_code_first.get(k, 0.0), by_name.get(k, 0.0)
        print(f"{k:<12}{a:>20,.2f}{b:>20,.2f}{a-b:>20,.2f}")

    print("\n=== 代码首位与名称语义不一致的一级科目 ===")
    if not mismatch:
        print("（无）")
    else:
        for code, name, cf, nm, v in mismatch:
            print(f"  {code} {name:<20} 模板认为「{cf}」实际「{nm}」{v:>16,.2f}")
        print(f"\n  合计影响：{sum(x[4] for x in mismatch):,.2f}")

    a = by_name.get("资产", 0.0)
    l = by_name.get("负债", 0.0) + by_name.get("权益", 0.0)
    pl = sum(v for k, v in by_name.items() if k.startswith("损益"))
    print("\n=== 按名称语义重算的平衡检验 ===")
    print(f"  资产净额        {a:>20,.2f}")
    print(f"  负债+权益       {l:>20,.2f}")
    print(f"  损益净额        {pl:>20,.2f}")
    print(f"  资产-(负债+权益+损益) = {a - l - pl:>20,.2f}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
