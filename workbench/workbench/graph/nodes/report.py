# -*- coding: utf-8 -*-
"""report 节点：生成审计报告草稿（入口强制过报告闸门）。

**硬性入口闸门**：先经 ``constraints.pre_report_gate`` 校验——未通过时**不得产出报告**，
返回阻断信息（``report_draft=""``、``report_blocked=True``）并交由条件边路由到人工节点。
通过后才渲染 markdown 报告草稿（汇总风险、程序、勾稽、归因与底稿）。
"""

from __future__ import annotations

from typing import Any

from workbench.agents.constraints import pre_report_gate_report
from workbench.graph.nodes import runtime
from workbench.graph.state import AuditState

NODE_NAME = "report"


def _gate_context(state: AuditState) -> dict[str, Any]:
    """构造报告闸门的判定上下文（仅暴露闸门所需字段，避免误触无关铁律）。"""
    findings: list[dict[str, Any]] = []
    for index, raw in enumerate(state.get("findings") or []):
        finding = dict(raw)
        findings.append(
            {
                "finding_id": runtime.finding_id(finding, index),
                "severity": finding.get("severity"),
                "amount": finding.get("amount", 0.0),
                "explained": finding.get("explained"),
                "resolved": finding.get("resolved"),
                "attribution": finding.get("attribution"),
                "name": finding.get("name", ""),
            }
        )
    return {
        "node": NODE_NAME,
        "findings": findings,
        "violations": list(state.get("violations") or []),
    }


def _render_report(state: AuditState) -> str:
    """渲染报告草稿 markdown（确定性模板）。"""
    meta = dict(state.get("ledger_meta") or {})
    risk = dict(state.get("risk_assessment") or {})
    plan = dict(state.get("audit_plan") or {})
    query = dict(state.get("query_results") or {})
    findings = list(state.get("findings") or [])
    attributions = dict(state.get("attributions") or {})
    recon = dict(state.get("recon_summary") or {})

    lines: list[str] = []
    lines.append(f"# 审计报告草稿（项目 {state.get('project_id', '')}）")
    lines.append("")
    lines.append(f"- 账套来源：`{meta.get('source', state.get('source_path', ''))}`")
    validation = dict(meta.get("validation") or {})
    lines.append(
        f"- 借贷平衡：{validation.get('voucher_balanced')}（ΣJF={validation.get('voucher_sum_jf')}，"
        f"ΣDF={validation.get('voucher_sum_df')}）"
    )
    if risk:
        mock_note = "（MOCK 基线）" if risk.get("is_mock") else ""
        lines.append(f"- 风险等级：{risk.get('risk_level', '')}{mock_note}")
    lines.append("")

    lines.append("## 一、风险评估")
    for concern in risk.get("concerns") or []:
        lines.append(f"- {concern}")
    lines.append("")

    lines.append("## 二、审计程序与取数结果")
    lines.append(f"- 程序总数：{query.get('program_count', 0)}，执行 {query.get('executed', 0)}，"
                 f"成功 {query.get('ok', 0)}")
    for item in (query.get("results") or [])[:20]:
        value = item.get("value")
        status = "" if item.get("ok") else f"（失败：{item.get('error', '')}）"
        lines.append(f"- [{item.get('code', '')}] {item.get('name', '')} = {value}{status}")
    plan_stages = [p.get("stage") for p in (plan.get("phases") or []) if isinstance(p, dict)]
    if plan_stages:
        lines.append(f"- 覆盖阶段：{' / '.join(str(s) for s in plan_stages)}")
    lines.append("")

    lines.append("## 三、勾稽结果与差异归因")
    lines.append(
        f"- 勾稽：已执行 {recon.get('executed', 0)} 项 / 不适用 {recon.get('not_applicable', 0)} 项 / "
        f"失败 {recon.get('failed', 0)} 项（通过 {recon.get('passed', 0)} 项，阻断 "
        f"{recon.get('blocked', 0)} 项），差异 {len(findings)} 项"
    )
    for index, finding in enumerate(findings):
        fid = runtime.finding_id(finding, index)
        attribution = attributions.get(fid) or finding.get("attribution") or {}
        conclusion = attribution.get("conclusion") or attribution.get("reason") or "—"
        lines.append(
            f"- [{fid}] {finding.get('name', '')}（severity={finding.get('severity')}，"
            f"金额={finding.get('amount')}）：{conclusion}"
        )
    lines.append("")

    lines.append("## 四、结论")
    blocking_unexplained = [
        f for index, f in enumerate(findings)
        if runtime.is_blocking(f) and not (f.get("explained") or f.get("resolved"))
    ]
    if blocking_unexplained:
        lines.append(f"- 存在 {len(blocking_unexplained)} 项未解释的阻断级差异，待人工处置。")
    else:
        lines.append("- 未发现未解释的阻断级差异；差异均已归因 / 人工放行。")
    lines.append("")

    # 客户资料与资料齐备性（白皮书 A.2；标注而非跳过）
    lines.append("## 五、客户资料与资料齐备性")
    try:
        from workbench.graph.evidence import doc_evidence

        ev = doc_evidence(str(state.get("source_path") or ""))
        docs = ev.get("docs") or []
        if docs:
            lines.append(f"- 已摄取客户资料 {len(docs)} 份：" +
                         "；".join(f"{d['name']}（{d['chars']} 字）" for d in docs[:8]))
        else:
            lines.append("- 已摄取客户资料：**无**（请评估资料范围限制对审计意见的影响）")
        if ev.get("pbc_summary"):
            for row in str(ev["pbc_summary"]).splitlines():
                lines.append(f"- {row}")
    except Exception as exc:  # noqa: BLE001 - 资料库不可用不阻断报告
        lines.append(f"- 资料核查不可用：{type(exc).__name__}: {exc}")
    lines.append("")

    # 数据限制与证据能力边界（白皮书 A.14.6：**标注而非跳过**）
    lines.append("## 六、数据限制与证据能力边界")
    evidence_level = str(state.get("evidence_level") or "").strip()
    limitations = list(state.get("data_limitations") or [])
    if evidence_level:
        lines.append(
            f"- 证据等级：**{evidence_level}**"
            "（D0 仅余额表 / D1 +辅助核算 / D2 +凭证序时账 / D3 +外部证据）"
        )
    else:
        lines.append("- 证据等级：**无法判定**（缺少试算平衡表，科目程序不可执行）")
    if limitations:
        for note in limitations:
            lines.append(f"- {note}")
    else:
        lines.append("- 未发现数据限制（证据等级满足本流程所需能力）。")
    lines.append("")
    lines.append("> 本草稿由自动工作流生成，最终审计意见须经注册会计师复核签认。")
    return "\n".join(lines)


def _fail_closed_reason(state: AuditState) -> str:
    """失败关闭检查（先于报告闸门）：勾稽未放行 / 要求终态但仅有 MOCK 时阻断。"""
    recon = dict(state.get("recon_summary") or {})
    if recon.get("available") is False or str(recon.get("error") or "").strip():
        return "recon_not_released"
    if recon.get("release_allowed") is False:
        return "recon_not_released"
    if state.get("require_final"):
        review = dict((state.get("workpapers") or {}).get("review") or {})
        if review.get("is_mock") or recon.get("is_mock"):
            return "mock_not_final"
    return ""


def report_node(state: AuditState) -> dict:
    """失败关闭 -> 报告闸门 -> 通过则渲染草稿；不通过则阻断并路由人工。"""
    fail_closed = _fail_closed_reason(state)
    if fail_closed:
        return {
            "phase": "report_blocked",
            "report_draft": "",
            "report_blocked": True,
            "exceptions": runtime.merge_unique(
                state.get("exceptions") or [],
                [{
                    "node": NODE_NAME,
                    "kind": "report_fail_closed",
                    "detail": fail_closed,
                }],
                lambda d: f"{d.get('kind')}:{d.get('detail')}",
            ),
            "human_review_reason": fail_closed,
            "node_history": [NODE_NAME],
        }

    gate = pre_report_gate_report(_gate_context(state))
    if not gate.ok:
        blocked_exceptions = runtime.merge_unique(
            state.get("exceptions") or [],
            [
                {
                    "node": NODE_NAME,
                    "kind": "report_gate_blocked",
                    "detail": violation.detail,
                    "rule_id": violation.rule_id,
                }
                for violation in gate.violations
            ],
            lambda d: f"{d.get('kind')}:{d.get('rule_id')}:{d.get('detail')}",
        )
        return {
            "phase": "report_blocked",
            "report_draft": "",
            "report_blocked": True,
            "exceptions": blocked_exceptions,
            "human_review_reason": "report_gate_blocked",
            "node_history": [NODE_NAME],
        }

    draft = _render_report(state)
    # 复核节点的 LLM 结论是本流程唯一的"模型写入报告"入口：
    # 仅在真实模式且铁律闸门通过时并入；MOCK / 违规一律不进入报告正文。
    review = dict((state.get("workpapers") or {}).get("review") or {})
    review_text = str(review.get("summary") or "").strip()
    narrative = {
        "text": "",
        "is_mock": bool(review.get("is_mock", True)),
        "constraint_ok": bool(review.get("constraint_ok", False)),
        "violations": list(review.get("violations") or []),
    }
    restricted = False
    if review_text and not narrative["is_mock"] and narrative["constraint_ok"]:
        narrative["text"] = review_text
        draft += "\n\n## 六、复核要点（LLM 复核草稿，需人工复核）\n\n" + review_text
    # 复核否决/范围受限：必须进报告首页，不能只躺在 report_narrative 里
    veto_markers = ("暂不能支持", "不能支持复核", "不支持复核通过", "范围受限")
    if review_text and any(marker in review_text for marker in veto_markers):
        restricted = True
        header, _, rest = draft.partition("\n\n")
        draft = (
            header
            + "\n\n## 〇、复核意见（重大不确定性 / 范围受限）\n\n"
            + review_text
            + "\n\n> 本报告在复核意见消除前不得作为正式交付文件。\n\n"
            + rest
        )

    return {
        "phase": NODE_NAME,
        "report_draft": draft,
        "report_narrative": narrative,
        "report_restricted": restricted,
        "report_blocked": False,
        "node_history": [NODE_NAME],
    }
