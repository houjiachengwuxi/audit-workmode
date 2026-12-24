# -*- coding: utf-8 -*-
"""勾稽工具（Task 8.2 / spec R5）：全量勾稽、finding 明细、差异归因与核查清单。

共用 :class:`~workbench.tools._base.ToolContext` 缓存的勾稽结果（首调用执行一次全量勾稽，
后续复用），因此 LLM 依次调用 run_reconciliation → get_finding → attribute_finding →
generate_checklist 不会重复跑 136 条规则。返回体一律**截断**，避免超出 LLM 上下文。
"""

from __future__ import annotations

import dataclasses
import types
from typing import Any, Optional

from workbench.engine.recon import generate_tasks, grade

from workbench.tools._base import ToolContext, make_tool

__all__ = ["build_recon_tools"]

# 勾稽层级词表（Finding.level）
_LEVELS = ("表内", "表间", "程序")

# 严重度排序权重（摘要优先展示高危项）
_SEVERITY_RANK = {"stop": 0, "warn": 1, "info": 2}

# 证据/文本字段截断长度
_TEXT_LIMIT = 160


def _finding_dict(finding: Any) -> dict[str, Any]:
    """finding（dataclass）转完整 dict。"""
    return dataclasses.asdict(finding)


def _finding_brief(finding: Any) -> dict[str, Any]:
    """finding 摘要（截断文本字段，供批量返回）。"""
    evidence = list(getattr(finding, "expressions", []) or [])
    return {
        "rule_id": finding.rule_id,
        "name": finding.name,
        "level": finding.level,
        "severity": finding.severity,
        "applicable": bool(getattr(finding, "applicable", True)),
        "passed": finding.passed,
        "status": finding.status,
        "expected": finding.expected,
        "actual": finding.actual,
        "diff": finding.diff,
        "on_fail": str(finding.on_fail or "")[:_TEXT_LIMIT],
        "source": str(finding.source or "")[:_TEXT_LIMIT],
        "note": str(finding.note or "")[:_TEXT_LIMIT],
        "evidence": [str(item)[:_TEXT_LIMIT] for item in evidence[:2]],
    }


def _sort_key(finding: Any) -> tuple:
    """摘要排序：不适用项排最后、未通过优先、严重度高优先、差额绝对值大优先。"""
    diff = getattr(finding, "diff", None)
    return (
        not bool(getattr(finding, "applicable", True)),
        bool(finding.passed),
        _SEVERITY_RANK.get(finding.severity, 3),
        -abs(float(diff)) if isinstance(diff, (int, float)) else 0.0,
        str(finding.rule_id),
    )


def build_recon_tools(ctx: ToolContext) -> list:
    """构建绑定到 ``ctx`` 的勾稽工具闭包。"""

    def _result():
        """取缓存的勾稽结果（首调用执行全量勾稽）。"""
        return ctx.recon_result()

    def _find(rule_id: str) -> Optional[Any]:
        """按 rule_id 取 finding（不存在返回 None）。"""
        wanted = str(rule_id).strip()
        return next((f for f in _result().findings if f.rule_id == wanted), None)

    def run_reconciliation(levels: Optional[list[str]] = None, max_findings: int = 20) -> dict[str, Any]:
        """执行全量勾稽（136 条规则包 + 五层勾稽原生检查），返回分级统计与差异摘要。

        语义要点：
        - 首次调用执行全量勾稽并**缓存结果**，同一账套后续调用直接复用（不重复跑）。
        - ``summary`` 为分级统计（total/passed/failed/blocked/skipped/by_severity/by_level/
          by_source/differences）；`findings` 摘要默认**截断**为 20 条，并优先返回
          未通过、高严重度、差额大的项；truncated=true 表示还有更多（可用 get_finding 逐个取详情）。
        - ``levels`` 过滤勾稽层级：可选 "表内"/"表间"/"程序"（如 ["表内","表间"]）；缺省 None 表示全部。
        - 严重度语义：stop=阻断（未放行不得出报告），warn=需核查，info=仅备注。

        Args:
            levels: 勾稽层级过滤，取值 ["表内","表间","程序"] 的子集；缺省 None 表示全部层级。
            max_findings: 返回的 findings 摘要条数上限（默认 20，避免返回体超长）。

        Returns:
            dict：ok / summary / findings / total_findings / truncated / run_at / ledger_source / note。
        """
        result = _result()
        findings = list(result.findings)
        if levels:
            allowed = {str(item).strip() for item in levels}
            invalid = sorted(allowed - set(_LEVELS))
            if invalid:
                return {"ok": False, "error": f"levels 非法：{invalid}，应为 {list(_LEVELS)} 的子集"}
            findings = [f for f in findings if f.level in allowed]
        summary = grade(types.SimpleNamespace(findings=findings))
        ordered = sorted(findings, key=_sort_key)
        capped = max(1, int(max_findings))
        return {
            "ok": True,
            "levels": list(levels) if levels else None,
            "summary": summary,
            "findings": [_finding_brief(f) for f in ordered[:capped]],
            "total_findings": len(findings),
            "truncated": len(ordered) > capped,
            "run_at": result.run_at,
            "ledger_source": result.ledger_source,
            "note": "findings 已按'未通过/高严重度/大差额'优先截断；详情用 get_finding(rule_id)",
        }

    def get_finding(rule_id: str) -> dict[str, Any]:
        """按 rule_id 查看单条勾稽结论的**完整明细**（含证据与 on_fail 动作）。

        语义要点：
        - 未执行过勾稽时**自动触发一次**全量勾稽并缓存（幂等，重复调用不重复跑）。
        - rule_id 可取自 run_reconciliation 返回的 findings；不存在的 rule_id 返回 ok=false 并给出提示。
        - 返回完整字段：expected/actual/diff/severity/passed/status/expressions/context/source 等。

        Args:
            rule_id: 勾稽规则号（如 "L1-WP1108"、"EQ-3CAL"、"WP-A3-QC-01"）。

        Returns:
            dict：ok / finding（完整字段）；未命中时含 error 与 hint。
        """
        finding = _find(rule_id)
        if finding is None:
            return {
                "ok": False,
                "error": f"未找到 rule_id={rule_id!r} 的勾稽结论",
                "hint": "rule_id 请取自 run_reconciliation 的 findings；也可先跑一次全量勾稽",
            }
        return {"ok": True, "finding": _finding_dict(finding)}

    def attribute_finding(rule_id: str) -> dict[str, Any]:
        """对一条勾稽差异做**规则包驱动**归因，输出结构化五要素（原因/证据/关联调整/建议/置信度）。

        语义要点：
        - 归因来自 12 条归因规则的确定性判定，证据锚点全部取自账套数据
          （调整号 / 凭证号 / 底稿 ID），**不编造**；未命中的 finding 返回 ok=false 而**不虚构原因**。
        - 需有勾稽结果：未执行过则自动触发一次全量勾稽并缓存。
        - confidence 为归因置信度（high/medium/low）；related_adjustments 为关联调整号。

        Args:
            rule_id: 勾稽规则号（如 "L1-WP1234"、"FZ-WP1188"）。

        Returns:
            dict：ok / rule_id / attribution（rule_id/explanation/evidence/related_adjustments/
            suggested_action/confidence）；未命中时含 error/note。
        """
        finding = _find(rule_id)
        if finding is None:
            return {
                "ok": False,
                "error": f"未找到 rule_id={rule_id!r} 的勾稽结论",
                "hint": "rule_id 请取自 run_reconciliation 的 findings",
            }
        attribution = ctx.attributor().attribute(finding)
        if attribution is None:
            return {
                "ok": False,
                "rule_id": finding.rule_id,
                "error": "该 finding 无归因规则命中",
                "note": "可能为已通过的规则项或非差异类 finding；请勿据此虚构差异原因",
            }
        return {
            "ok": True,
            "rule_id": finding.rule_id,
            "attribution": {
                "rule_id": attribution.rule_id,
                "explanation": attribution.explanation,
                "evidence": list(attribution.evidence),
                "related_adjustments": list(attribution.related_adjustments),
                "suggested_action": attribution.suggested_action,
                "confidence": attribution.confidence,
            },
            "note": "归因为规则包驱动的确定性结论，证据取自账套数据（调整号/凭证号/底稿 ID）",
        }

    def generate_checklist() -> dict[str, Any]:
        """把勾稽失败项汇总为**核查任务清单**（按规则 on_fail 动作生成）。

        语义要点：
        - 任务来自规则的 ``on_fail`` 动作，仅覆盖 **stop（阻断）/ warn（需核查）级失败项**；
          info 级差异只作标注、不生成任务。
        - 与 run_reconciliation 共用缓存的勾稽结果（未执行过则自动触发一次）。
        - 任务按严重度分组返回；超过 50 条时截断（truncated=true）。

        Args:
            （无参数）

        Returns:
            dict：ok / total / stop / warn / tasks（rule_id/name/severity/on_fail/evidence/diff）/
            truncated / note。
        """
        tasks = generate_tasks(_result())
        by_severity = {
            "stop": sum(1 for task in tasks if task.get("severity") == "stop"),
            "warn": sum(1 for task in tasks if task.get("severity") == "warn"),
        }
        ordered = sorted(tasks, key=lambda task: _SEVERITY_RANK.get(str(task.get("severity")), 3))
        limit = 50
        return {
            "ok": True,
            "total": len(tasks),
            "stop": by_severity["stop"],
            "warn": by_severity["warn"],
            "tasks": [
                {
                    "rule_id": task.get("rule_id"),
                    "name": task.get("name"),
                    "level": task.get("level"),
                    "severity": task.get("severity"),
                    "on_fail": str(task.get("on_fail") or "")[:_TEXT_LIMIT],
                    "expected": task.get("expected"),
                    "actual": task.get("actual"),
                    "diff": task.get("diff"),
                    "evidence": [str(item)[:_TEXT_LIMIT] for item in list(task.get("evidence") or [])[:2]],
                    "status": task.get("status"),
                }
                for task in ordered[:limit]
            ],
            "truncated": len(ordered) > limit,
            "note": "核查任务仅覆盖 stop/warn 级失败项（info 级差异只作标注）",
        }

    return [
        make_tool(run_reconciliation),
        make_tool(get_finding),
        make_tool(attribute_finding),
        make_tool(generate_checklist),
    ]
