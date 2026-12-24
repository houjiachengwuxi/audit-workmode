# -*- coding: utf-8 -*-
"""行业基准对比（白皮书附录 A.1）。

用途
----
把账套算出的财务比率与行业基准（中位数 / Q1 / Q3）对比，输出"显著高于/低于行业"
的指标，供风险评估与报告引用。数据由 ``scripts/build_industry_benchmarks.py`` 生成。

边界
----
- **只做对比，不产生金额**；比率需由调用方从账套计算后传入。
- 基准为公开样本中位数，**不代表被审计单位应达到的目标**；仅作异常识别线索。
"""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Any, Iterable, Optional

__all__ = [
    "load_benchmarks",
    "list_industries",
    "get_industry",
    "compare",
    "benchmark_text",
]

_RULES = Path(__file__).resolve().parent.parent / "rules" / "industry_benchmarks.json"

_RATIO_ALIASES = {
    "毛利率": ("毛利率", "gross_margin"),
    "净利率": ("净利率", "net_margin"),
    "销售费用率": ("销售费用率",),
    "管理费用率": ("管理费用率",),
    "研发费用率": ("研发费用率",),
    "流动比率": ("流动比率", "current_ratio"),
    "速动比率": ("速动比率", "quick_ratio"),
    "资产负债率": ("资产负债率", "debt_ratio"),
    "存货周转率": ("存货周转率", "inventory_turnover"),
    "应收账款周转率": ("应收账款周转率", "ar_turnover"),
    "净资产收益率(ROE)": ("净资产收益率", "roe"),
    "总资产周转率": ("总资产周转率", "asset_turnover"),
}


@lru_cache(maxsize=1)
def load_benchmarks() -> dict[str, Any]:
    if not _RULES.is_file():
        return {"industries": [], "definitions": [], "profiles": [], "stats": {}}
    try:
        return json.loads(_RULES.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"industries": [], "definitions": [], "profiles": [], "stats": {}}


def list_industries() -> list[dict[str, Any]]:
    return [
        {"code": x.get("code"), "name": x.get("name"), "samples": x.get("samples")}
        for x in load_benchmarks().get("industries", [])
    ]


def get_industry(name_or_code: str) -> Optional[dict[str, Any]]:
    """按行业名或代码查找（名称支持包含匹配）。"""
    key = str(name_or_code or "").strip()
    if not key:
        return None
    for x in load_benchmarks().get("industries", []):
        if key == x.get("code") or key == x.get("name"):
            return x
    for x in load_benchmarks().get("industries", []):
        if key in str(x.get("name") or "") or key in str(x.get("code") or ""):
            return x
    return None


def _canon(name: str) -> str:
    n = str(name or "").replace(" ", "").replace("（", "(").replace("）", ")")
    for std, aliases in _RATIO_ALIASES.items():
        for a in aliases:
            if a in n:
                return std
    return n


def compare(
    metrics: dict[str, float],
    industry: str,
    *,
    tolerance: float = 0.0,
) -> dict[str, Any]:
    """把实际比率与行业基准对比。

    :param metrics: ``{"毛利率": 12.3, ...}``（百分数用 12.3 表示 12.3%）
    :param industry: 行业名或代码
    :param tolerance: 相对容差（0 表示严格按 Q1/Q3 判定）
    :returns: ``{industry, rows:[{ratio, actual, median, q1, q3, position}], summary}``
    """
    ind = get_industry(industry)
    if ind is None:
        return {"industry": None, "rows": [], "summary": f"未找到行业：{industry}"}

    canon_metrics: dict[str, float] = {}
    for k, v in (metrics or {}).items():
        try:
            canon_metrics[_canon(k)] = float(v)
        except (TypeError, ValueError):
            continue

    rows = []
    for ratio, base in (ind.get("ratios") or {}).items():
        std = _canon(ratio)
        if std not in canon_metrics:
            continue
        actual = canon_metrics[std]
        q1, q3, med = base.get("q1"), base.get("q3"), base.get("median")
        position = "正常区间"
        if q1 is not None and actual < float(q1) * (1 - tolerance):
            position = "低于行业 Q1"
        elif q3 is not None and actual > float(q3) * (1 + tolerance):
            position = "高于行业 Q3"
        rows.append({
            "ratio": ratio,
            "actual": actual,
            "median": med,
            "q1": q1,
            "q3": q3,
            "unit": base.get("unit", ""),
            "position": position,
        })

    abnormal = [r for r in rows if r["position"] != "正常区间"]
    summary = (
        f"{ind.get('name')}：可比指标 {len(rows)} 项，异常 {len(abnormal)} 项"
        + ("（" + "、".join(f"{r['ratio']}{r['position']}" for r in abnormal[:5]) + "）"
           if abnormal else "")
    )
    return {"industry": {"code": ind.get("code"), "name": ind.get("name")}, "rows": rows,
            "summary": summary}


def benchmark_text(industry: str, *, limit: int = 8) -> str:
    """把行业基准整理为可直接进 prompt 的文本。"""
    ind = get_industry(industry)
    if ind is None:
        return ""
    lines = [f"【行业基准】{ind.get('name')}（{ind.get('code')}，样本 {ind.get('samples')}）"]
    for i, (ratio, v) in enumerate((ind.get("ratios") or {}).items()):
        if i >= limit:
            break
        unit = v.get("unit", "")
        lines.append(
            f"- {ratio}：中位数 {v.get('median')}{unit}"
            f"（Q1 {v.get('q1')}{unit} / Q3 {v.get('q3')}{unit}）"
        )
    lines.append("以上为公开样本基准，仅作异常识别线索，不作为审计结论。")
    return "\n".join(lines)
