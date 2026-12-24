# -*- coding: utf-8 -*-
"""共享证据闸门（Task 7 / P0-07、P1-13）。

同一个证据白名单语义被两类调用方复用：

- 勾稽/报告等**严格**场景：引用不在白名单即 :class:`EvidenceError`；
- AI 底稿等**非抛错**场景：剔除无效引用并返回给调用方拼 warning，
  金额逐字校验与结论降级保持原有保守口径。
"""

from __future__ import annotations

import re
from typing import Any

__all__ = ["EvidenceError", "EvidenceGuard"]


class EvidenceError(ValueError):
    """证据引用不合法（未知引用或充分结论缺少有效证据）。"""


def _normalize_number(text: Any) -> str:
    return re.sub(r"[,\s¥￥]", "", str(text or ""))


class EvidenceGuard:
    """证据包白名单校验器。

    ``by_ref`` 只收录带非空 ``ref`` 的证据项；无 ``ref`` 的项不参与引用校验。
    """

    def __init__(self, package: list[dict[str, Any]] | None = None):
        self.package = list(package or [])
        self.by_ref = {
            str(item["ref"]).strip(): item
            for item in self.package
            if str(item.get("ref") or "").strip()
        }

    # ------------------------------------------------------------------ #
    # 严格模式：勾稽 / 报告
    # ------------------------------------------------------------------ #
    def require_refs(self, refs: list[str] | None) -> list[str]:
        """返回引用列表；任一引用不在白名单时抛 :class:`EvidenceError`。"""
        cleaned = [str(ref or "").strip() for ref in (refs or [])]
        missing = [ref for ref in cleaned if ref not in self.by_ref]
        if missing:
            raise EvidenceError(f"证据引用不在证据白名单: {missing}")
        return cleaned

    def assert_conclusion(self, status: str, refs: list[str] | None) -> None:
        """「充分」结论必须至少引用一条有效证据，否则抛 :class:`EvidenceError`。"""
        if status == "充分" and not self.require_refs(refs):
            raise EvidenceError("充分结论需要有效证据")

    # ------------------------------------------------------------------ #
    # 非抛错模式：AI 底稿（保留原 warning 行为）
    # ------------------------------------------------------------------ #
    def filter_refs(self, refs: list[str] | None) -> tuple[list[str], list[str]]:
        """去空白、去重、保序地保留白名单引用，返回 ``(kept, dropped)``。"""
        kept: list[str] = []
        dropped: list[str] = []
        for ref in refs or []:
            ref = str(ref or "").strip()
            if not ref:
                continue
            if ref in self.by_ref:
                if ref not in kept:
                    kept.append(ref)
            else:
                dropped.append(ref)
        return kept, dropped

    def amount_in_evidence(self, amount: str, refs: list[str] | None) -> bool:
        """金额必须能在其引用的证据原文中逐字（去千分位/货币符号后）找到。"""
        target = _normalize_number(amount)
        if not target:
            return False
        pool = [
            _normalize_number(self.by_ref[ref].get("content"))
            for ref in (refs or []) if ref in self.by_ref
        ]
        return any(target in content for content in pool)

    def downgrade_conclusion(
        self,
        status: str,
        has_refs: bool,
        missing_evidence: list[str] | None,
    ) -> tuple[str, list[str]]:
        """按证据充分性把「充分」结论降级，返回 ``(状态, 中文原因列表)``。"""
        reasons: list[str] = []
        if status == "充分" and missing_evidence:
            status = "部分充分"
            reasons.append("结论标记「充分」但同时列出仍需获取的证据，已降级为「部分充分」")
        if status == "充分" and not has_refs:
            status = "证据不足"
            reasons.append("结论标记「充分」但未引用任何有效证据，已降级为「证据不足」")
        return status, reasons
