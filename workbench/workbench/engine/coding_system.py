# -*- coding: utf-8 -*-
"""编码体系检测：判断账套科目编码属于哪套会计制度，并把「报表映射覆盖率 0%」

从一个**终止性告警**变成**可行动的下一步**（改选哪套模板重跑）。

设计原则
--------
* **复用既有判定资产**，不另造一套：打分用 :func:`workbench.accounting_standard.score_systems`
  （只对 ``verified`` 档、即有真实账套实测的制度打分），候选提示用
  :func:`workbench.accounting_standard.reference_hint`（参考档，**不参与判定**）。
* **证据可追溯**：返回``evidence``里写明首位分布、命中的特征科目、科目级次与样本科目数；
  置信度由证据量给出，**没有双重证据时不给 1.0**。
* 判定不出就如实说 ``unknown``；老式 ``0xxx`` 编码说 ``legacy_unknown``——
  绝不硬套一个"最像"的制度。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Iterable

__all__ = ["CodingSystemResult", "detect_coding_system", "LEGACY_SYSTEM_ID", "UNKNOWN_SYSTEM_ID"]

#: 老式编码（首位为 0）体系的标识：能读出数据，但现有模板体系对不上
LEGACY_SYSTEM_ID = "legacy_unknown"
#: 证据不足、无法判定
UNKNOWN_SYSTEM_ID = "unknown"


@dataclass(frozen=True)
class CodingSystemResult:
    """编码体系检测结果。"""

    system_id: str
    confidence: float
    evidence: dict[str, Any] = field(default_factory=dict)
    template_advice: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "system_id": self.system_id,
            "confidence": self.confidence,
            "evidence": self.evidence,
            "template_advice": list(self.template_advice),
        }


def _codes_of(accounts: Any) -> list[str]:
    """从 DataFrame / ``LedgerData`` / 可迭代对象中取出科目编码（去空、去重保序）。"""
    codes: list[str] = []
    if accounts is None:
        return codes
    if hasattr(accounts, "columns"):                      # DataFrame
        column = "AccountCode" if "AccountCode" in accounts.columns else None
        if column is None:
            return codes
        raw = accounts[column].tolist()
    elif hasattr(accounts, "accounts"):                   # LedgerData
        frame = getattr(accounts, "accounts")
        return _codes_of(frame)
    else:
        raw = list(accounts)
    for item in raw:
        text = str(item or "").strip()
        if text:
            codes.append(text)
    return codes


def _leading_distribution(codes: Iterable[str]) -> dict[str, float]:
    """科目编码首位数字分布（占比，按 4 位小数）。"""
    counts: dict[str, int] = {}
    total = 0
    for code in codes:
        head = code[:1]
        if not head.isdigit():
            continue
        counts[head] = counts.get(head, 0) + 1
        total += 1
    if not total:
        return {}
    return {head: round(count / total, 4) for head, count in sorted(counts.items())}


def _template_advice(system_names: Iterable[str]) -> list[str]:
    """把制度名转成"可显式指定的模板建议"（只收**确有报表模板**的制度）。"""
    from workbench.accounting_standard import SYSTEMS

    advice: list[str] = []
    for name in system_names:
        spec = SYSTEMS.get(name) or {}
        if spec.get("template"):
            advice.append(name)
    return advice


def detect_coding_system(accounts: Any) -> CodingSystemResult:
    """检测科目编码体系。

    :param accounts: 含 ``AccountCode`` 列的 DataFrame、``LedgerData``，或科目编码可迭代对象
    :returns: :class:`CodingSystemResult`（判定不出时 ``system_id`` 为 ``unknown``/``legacy_unknown``）
    """
    from workbench.accounting_standard import (
        SYSTEMS,
        score_systems,
        reference_hint,
    )

    codes = _codes_of(accounts)
    distribution = _leading_distribution(codes)
    if not codes:
        return CodingSystemResult(UNKNOWN_SYSTEM_ID, 0.0,
                                  {"reason": "账套没有科目编码，无法判定", "样本科目数": 0},
                                  [])

    scores = score_systems(codes)
    best_name, best = max(
        scores.items(), key=lambda item: (item[1]["score"], item[1]["matched"]))
    hints = reference_hint(codes)
    hits = list(hints)

    evidence: dict[str, Any] = {
        "首位分布": distribution,
        "样本科目数": len(codes),
        "verified打分": {name: value["score"] for name, value in scores.items()},
        "参考档候选": [{k: h[k] for k in ("system", "matched", "score")} for h in hints],
    }
    levels = (SYSTEMS.get(best_name) or {}).get("code_levels")
    if levels:
        evidence["科目级次"] = levels

    if best["matched"] > 0:
        # 有特征科目命中：命中率越高越可信；即使全中也不给 1.0（编码体系存在混用）
        confidence = min(0.95, round(0.5 + 0.5 * float(best["score"]), 2))
        evidence["锚点命中"] = list(best["hit_prefixes"])[:20]
        advice = _template_advice([best_name])
        return CodingSystemResult(best_name, confidence, evidence, advice)

    legacy_ratio = float(distribution.get("0", 0.0))
    if legacy_ratio >= 0.3:
        evidence["reason"] = (
            f"{legacy_ratio:.0%} 的科目编码以 0 开头——属老式（2001 年前后）编码体系，"
            "现有《小企业会计准则》/《民间非营利组织》模板的 1xxx 前缀无法匹配")
        confidence = min(0.9, round(0.4 + legacy_ratio, 2))
        advice = _template_advice([h["system"] for h in hints])
        return CodingSystemResult(LEGACY_SYSTEM_ID, confidence, evidence, advice)

    evidence["reason"] = "未命中任何已实测制度的特征科目，且无老式 0 开头编码特征"
    return CodingSystemResult(UNKNOWN_SYSTEM_ID, 0.0, evidence, [])
