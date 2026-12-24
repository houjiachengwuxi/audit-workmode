# -*- coding: utf-8 -*-
"""勾稽执行覆盖统计（Task 5 / P1-11）。

覆盖统计只回答一个问题：**规则到底跑了没有**。因此：

- ``executed = passed + failed``；
- ``not_applicable``（含执行器的 ``skipped``）单列，**不计入 executed**；
- ``error`` 单列，且任一 ``error`` 都使 ``release_allowed=False``——
  "出过错但被当成通过"是本模块要杜绝的复发点。
"""

from __future__ import annotations

from typing import Any, Iterable

_EXECUTED = {"passed", "failed"}


def result_status(result: Any) -> str:
    """把 :class:`~workbench.engine.recon.model.RuleResult` 或执行器 ``Finding``
    归一为四态（passed / failed / not_applicable / error）。

    ``Finding`` 的 ``executed``/``program``/``native`` 属已执行，按 ``passed`` 区分；
    ``skipped``/``not_applicable`` 或 ``applicable=False`` 属不适用。
    """
    status = str(getattr(result, "status", "") or "")
    if status in ("passed", "failed", "error", "not_applicable"):
        return status
    if status == "skipped" or getattr(result, "applicable", True) is False:
        return "not_applicable"
    return "passed" if bool(getattr(result, "passed", False)) else "failed"


def _missing_inputs(item: Any) -> list[str]:
    """归一 ``missing_inputs``（容忍字符串 / 空值）。"""
    values = getattr(item, "missing_inputs", None) or []
    if isinstance(values, str):
        values = [values]
    return [str(value).strip() for value in values if str(value).strip()]


def _na_without_reason(item: Any) -> bool:
    """不适用且**未说明任何原因**：无 skip_reason_code / note / missing_inputs。"""
    if result_status(item) != "not_applicable":
        return False
    if str(getattr(item, "skip_reason_code", "") or "").strip():
        return False
    if str(getattr(item, "note", "") or "").strip():
        return False
    return not _missing_inputs(item)


def _rule_id(item: Any) -> str:
    return str(getattr(item, "rule_id", "") or "").strip()


def _summarize_statuses(items: list[Any]) -> dict[str, Any]:
    statuses = [result_status(item) for item in items]
    errors = [status == "error" for status in statuses]
    error_count = sum(errors)
    na_without_reason_ids = [_rule_id(item) for item in items if _na_without_reason(item)]
    return {
        "total": len(statuses),
        "executed": sum(status in _EXECUTED for status in statuses),
        "passed": sum(status == "passed" for status in statuses),
        "failed": sum(status == "failed" for status in statuses),
        "not_applicable": sum(status == "not_applicable" for status in statuses),
        "not_applicable_without_reason": len(na_without_reason_ids),
        "not_applicable_without_reason_rule_ids": [
            rule_id for rule_id in na_without_reason_ids if rule_id
        ],
        "error": error_count,
        "errors": [
            _rule_id(item)
            for item, is_error in zip(items, errors)
            if is_error and _rule_id(item)
        ],
        "release_allowed": error_count == 0,
    }


def summarize_coverage(results: Iterable[Any]) -> dict[str, Any]:
    """按四态汇总执行覆盖；``release_allowed`` 仅在无 ``error`` 时为 True。

    「不适用但无原因」单列 ``not_applicable_without_reason``，由覆盖门禁阻断发布。
    """
    return _summarize_statuses(list(results))


def coverage_by_layer(results: Iterable[Any]) -> dict[str, dict[str, Any]]:
    """按层级（``RuleResult.layer`` / ``Finding.level``；缺省归「未标注」）分组汇总覆盖。"""
    grouped: dict[str, list[Any]] = {}
    for item in results:
        layer = str(getattr(item, "layer", "") or getattr(item, "level", "") or "").strip()
        grouped.setdefault(layer or "未标注", []).append(item)
    return {layer: _summarize_statuses(items) for layer, items in grouped.items()}
