# -*- coding: utf-8 -*-
"""human_review 节点（human-in-the-loop）：用 LangGraph interrupt 等待人工确认。

实测 API（langgraph 1.2.15）：``from langgraph.types import interrupt, Command``；
节点内调用 ``interrupt(payload)`` 会抛 ``GraphInterrupt`` 暂停图（**必须启用
checkpointer**），客户端用 ``Command(resume=feedback)`` 恢复——恢复时该节点从头
重跑，``interrupt`` 返回恢复值。

命中条件（由条件边判定）：存在阻断级（``severity='stop'``）检查项且归因未命中
（``requires_human``）——图暂停等待人工反馈；反馈写入 ``human_feedback``，并对需人工确认的
项目标记放行（``resolved/explained=True``），随后进入底稿环节（对齐 spec：人工放行后进入底稿）。

**为什么"全部通过"也会暂停（闸门策略，Plan A）**
------------------------------------------------
闸门按 ``severity='stop'`` 判定（``runtime.is_blocking``），**与该项是否通过无关**。这是刻意的
保守策略：stop 级都是关键勾稽（资产负债表平衡、未分配利润勾稽、现金流量表勾稽、调整分录借贷
平衡…），要求审计人员**逐一签字确认**，即便结论为"通过"。此时暂停属正常的**签字确认环节**。

**所以措辞必须与实际差异数一致**（历史缺陷：无论有无差异，一律提示"存在需人工确认的重大差异"，
实测出现过 18 项 stop 级**全部通过、0 差异**却报"重大差异"的误导性提示）。本节点据此区分两种
语义并在载荷中给出 `counts`：

- 有未通过项（``stop_failed > 0``）→ ``reason='stop_level_differences'``，措辞提示**存在重大差异**；
- 全部通过（``stop_failed == 0``）→ ``reason='stop_level_signoff'``，措辞为**关键勾稽已执行、结论为通过，请签字确认**；
- 由报告闸门转入（``report_blocked``）→ ``reason='report_gate_blocked'``。

三个 reason 都要求给出 ``approved/decision + note``，签字都会把待确认项标记放行——**语义不同，流程相同**。
"""

from __future__ import annotations

from typing import Any

from langgraph.types import interrupt

from workbench.graph.nodes import runtime
from workbench.graph.state import AuditState

NODE_NAME = "human_review"

_APPROVE_TOKENS = {"approve", "approved", "yes", "y", "true", "放行", "同意", "通过", "是"}


def _is_approved(feedback: dict[str, Any]) -> bool:
    """判断人工反馈是否为"放行"。"""
    if not isinstance(feedback, dict):
        return False
    if feedback.get("approved") is True:
        return True
    decision = str(feedback.get("decision", "")).strip().lower()
    return decision in _APPROVE_TOKENS


def _stop_stats(
    findings: list[Any], attributions: dict[str, Any]
) -> tuple[list[dict[str, Any]], int, int, int, list[str], list[str], list[str]]:
    """统计 stop 级检查项，返回 ``(待人工确认清单, 总数, 未通过数, 不适用数, 通过名单, 失败名单, 未执行名单)``。

    ``pending`` 中的每一项都带 ``passed`` 与 ``diff``，使人工看到的是"**这项到底有没有差异**"，
    而不是一个笼统的"重大差异"标签。不适用项（``applicable=False`` / ``status=skipped``）
    **不计入未通过**，单独计数，避免"未执行 = 通过"的误导。
    """
    pending: list[dict[str, Any]] = []
    total = 0
    failed = 0
    not_applicable = 0
    passed_names: list[str] = []
    failed_names: list[str] = []
    not_executed_names: list[str] = []
    for index, raw in enumerate(findings):
        finding = dict(raw)
        if not runtime.is_blocking(finding):
            continue
        applicable = finding.get("applicable", True) is not False and \
            str(finding.get("status", "")) not in ("skipped", "not_applicable")
        name = str(finding.get("name", "")) or str(finding.get("rule_id", ""))
        if not applicable:
            not_applicable += 1
            not_executed_names.append(name)
        elif finding.get("passed", True):
            passed_names.append(name)
        else:
            failed += 1
            failed_names.append(name)
        total += 1
        fid = runtime.finding_id(finding, index)
        if runtime.needs_human(finding, attributions.get(fid)):
            pending.append({
                "finding_id": fid,
                "name": finding.get("name", ""),
                "severity": finding.get("severity"),
                "amount": finding.get("amount"),
                "applicable": applicable,
                "passed": finding.get("passed", True) if applicable else None,
                "diff": finding.get("diff"),
            })
    return (pending, total, failed, not_applicable,
            passed_names, failed_names, not_executed_names)


def _names(items: list[str], limit: int = 10) -> str:
    """名单文本（超长截断，避免签字页铺满）。"""
    if not items:
        return "无"
    shown = "、".join(items[:limit])
    return shown + (f" 等 {len(items)} 项" if len(items) > limit else "")


def build_interrupt_payload(state: dict[str, Any]) -> dict[str, Any]:
    """构造 human_review 的中断载荷（**措辞与实际差异数严格一致**，见模块 docstring）。

    返回 ``{reason, question, pending_findings, counts}``；``counts`` 便于调用方/日志程序化判读，
    不必去解析自然语言。
    """
    attributions = dict(state.get("attributions") or {})
    findings = list(state.get("findings") or [])
    (pending, stop_total, stop_failed, stop_not_applicable,
     passed_names, failed_names, not_executed_names) = _stop_stats(findings, attributions)
    stop_executed = stop_total - stop_not_applicable

    reason = str(state.get("human_review_reason") or "").strip()
    if not reason:
        if state.get("report_blocked"):
            reason = "report_gate_blocked"
        elif stop_failed:
            reason = "stop_level_differences"
        else:
            reason = "stop_level_signoff"

    tail = "请给出处置意见（approved/decision + note）"
    if reason == "report_gate_blocked":
        question = f"报告闸门拦截：存在未归因/未解释的重大差异，{tail}"
    elif stop_failed:
        question = (
            f"存在需人工确认的重大差异：stop 级检查共 {stop_total} 项，其中 {stop_failed} 项未通过，"
            f"另有 {stop_not_applicable} 项未执行/不适用，{tail}"
        )
    elif stop_executed == 0 and stop_total > 0:
        # 全部未执行：**禁止**出现"全部通过"
        question = (
            f"stop 级检查共 {stop_total} 项：已执行 0 项 / 不适用 {stop_not_applicable} 项 / 失败 0 项；"
            f"未执行不得视为通过，请确认数据缺口后决定是否继续（approved/decision + note）"
        )
    elif stop_not_applicable:
        # 三段式强制披露：未执行项必须单列，且不得用"已执行部分通过"代替整体结论
        question = (
            f"关键勾稽检查（stop 级 {stop_total} 项）：已执行 {stop_executed} 项"
            f"（通过 {len(passed_names)} / 失败 {len(failed_names)}），"
            f"未执行/不适用 {stop_not_applicable} 项——**结论为「部分执行」，不得表述为“通过”**。\n"
            f"① 已执行且通过：{_names(passed_names)}\n"
            f"② 已执行但失败：{_names(failed_names)}\n"
            f"③ 未执行（不适用）：{_names(not_executed_names)}；"
            f"影响：上述认定未取得系统检查证据，须在底稿中记录替代程序与结论。\n"
            f"请签字确认后继续（approved/decision + note）"
        )
    else:
        question = (
            f"关键勾稽检查（stop 级 {stop_total} 项）均已执行且结论为通过"
            f"（已执行 {stop_executed} 项 / 不适用 0 项 / 失败 0 项）；"
            f"请签字确认后继续（approved/decision + note）"
        )

    open_violations = [
        item
        for item in (state.get("violations") or [])
        if isinstance(item, dict) and item.get("resolved") is not True
    ]
    return {
        "reason": reason,
        "question": question,
        "pending_findings": pending,
        "violations": [
            {
                "rule_id": item.get("rule_id", ""),
                "name": item.get("name", ""),
                "detail": item.get("detail", ""),
            }
            for item in open_violations
        ],
        # counts 的四项是既有契约（测试逐项断言），新增统计放在顶层
        "counts": {
            "stop_total": stop_total,
            "stop_failed": stop_failed,
            "stop_passed": stop_total - stop_failed - stop_not_applicable,
            "pending": len(pending),
        },
        "violation_count": len(open_violations),
        # 新增统计放在顶层（counts 四项为既有契约）
        "stop_not_applicable": stop_not_applicable,
        # 签字页三段式披露：已执行通过 / 已执行失败 / 未执行（不得合并成"部分通过"）
        "disclosure": {
            "executed_passed": passed_names,
            "executed_failed": failed_names,
            "not_executed": not_executed_names,
        },
    }


def human_review_node(state: AuditState) -> dict:
    """interrupt 等待人工反馈 -> 回填 human_feedback 并放行需人工确认的项目。"""
    attributions = dict(state.get("attributions") or {})
    findings = list(state.get("findings") or [])
    payload = build_interrupt_payload(dict(state))

    feedback = runtime.to_plain(interrupt(payload))
    if not isinstance(feedback, dict):
        feedback = {"value": feedback}
    approved = _is_approved(feedback)

    updated_findings: list[dict[str, Any]] = []
    for index, raw in enumerate(findings):
        finding = dict(raw)
        fid = runtime.finding_id(finding, index)
        if runtime.is_blocking(finding) and runtime.needs_human(finding, attributions.get(fid)):
            if approved:
                finding["resolved"] = True
                finding["explained"] = True
                finding["human_note"] = feedback.get("note") or feedback.get("comment") or "人工放行"
        updated_findings.append(finding)

    # 违规记录：人工签署放行后标记 resolved（报告闸门据此放行），否则继续阻断
    human_note = str(feedback.get("note") or feedback.get("comment") or "人工放行")
    violations = [
        ({**item, "resolved": True, "human_note": human_note}
         if approved and isinstance(item, dict) else item)
        for item in (state.get("violations") or [])
    ]

    iterations = int(state.get("iterations") or 0) + 1
    return {
        "phase": NODE_NAME,
        "human_feedback": feedback,
        "human_review_reason": payload["reason"],  # 保留中断语义，便于 status 追溯
        "findings": updated_findings,
        "violations": violations,
        "iterations": iterations,
        "node_history": [NODE_NAME],
    }
