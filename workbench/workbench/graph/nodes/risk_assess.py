# -*- coding: utf-8 -*-
"""risk_assess 节点（LLM）：基于账套摘要产出风险评估。

真实模式：调用 LLM（JSON 模式）产出 风险等级 / 关注领域 / 重大错报风险清单。
MOCK 模式（无密钥）：返回**基于账套校验摘要的确定性结构化基线**（带 ``is_mock``
标记），绝不把占位内容冒充真实推理。
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field

from workbench.graph.nodes import runtime
from workbench.graph.state import AuditState

NODE_NAME = "risk_assess"


class MaterialMisstatement(BaseModel):
    """一项重大错报风险。"""

    area: str = ""
    assertion: str = ""
    description: str = ""


class RiskAssessment(BaseModel):
    """风险评估结果（LLM 结构化输出契约）。"""

    risk_level: str = Field(default="中", description="总体风险等级：高/中/低")
    concerns: list[str] = Field(default_factory=list, description="关注领域")
    material_misstatements: list[MaterialMisstatement] = Field(
        default_factory=list, description="重大错报风险清单"
    )
    rationale: str = Field(default="", description="判断依据")


def _default_risk(ledger_meta: dict[str, Any]) -> dict[str, Any]:
    """确定性风险基线：仅依据账套校验摘要，不虚构数据。"""
    validation = dict(ledger_meta.get("validation") or {})
    rows = dict(ledger_meta.get("rows") or {})
    concerns: list[str] = []
    misstatements: list[dict[str, Any]] = []

    if validation.get("voucher_balanced") is False:
        concerns.append("凭证借贷不平衡（ΣJF ≠ ΣDF）")
        misstatements.append(
            {"area": "账套整体", "assertion": "完整性", "description": "凭证借贷不平，存在漏记或多记风险"}
        )
    unbalanced = int(validation.get("unbalanced_voucher_count") or 0)
    if unbalanced:
        concerns.append(f"存在 {unbalanced} 张借贷不平衡的凭证")
    if int(rows.get("adjustments") or 0) > 0:
        concerns.append("存在审计调整分录台账，需关注调整三口径（账面/调整/审定）")
    if int(rows.get("trial_balance") or 0) > 0:
        misstatements.append(
            {"area": "报表列报", "assertion": "分类", "description": "报表项目与账簿科目映射需复核"}
        )
    if not concerns:
        concerns.append("账套数据未见异常信号（校验通过）")

    risk_level = "中" if (validation.get("voucher_balanced") is False or unbalanced) else "低"
    return {
        "risk_level": risk_level,
        "concerns": concerns,
        "material_misstatements": misstatements,
        "rationale": "MOCK 规则基线：基于账套校验摘要的结构化占位（未调用真实 LLM）",
    }


def risk_assess_node(state: AuditState) -> dict:
    """调用 LLM 产出风险评估（mock 下返回确定性结构化基线）。"""
    llm = runtime.get_llm()
    ledger_meta = dict(state.get("ledger_meta") or {})

    # 客户资料（E6/E7/E8）：让风险评估看到合同/对账单与资料齐备性
    from workbench.graph.evidence import doc_evidence_text

    doc_ctx = doc_evidence_text(str(state.get("source_path") or ""))
    user_content = f"账套校验摘要：{runtime.to_plain(ledger_meta)}"
    if doc_ctx:
        user_content += "\n" + doc_ctx

    messages = [
        {
            "role": "system",
            "content": (
                "你是资深审计项目经理。请基于账套摘要做风险评估，输出 JSON，包含字段："
                "risk_level（高/中/低）、concerns（关注领域字符串列表）、"
                "material_misstatements（列表，每项含 area/assertion/description）、rationale。"
                "禁止虚构账套中不存在的数据。"
                "若提供了【客户提供资料】摘要：资料能支持的结论要在 rationale 中引用；"
                "资料缺失（尤其 P0/P1）必须列入 concerns，并说明其限制的认定或程序。"
            ),
        },
        {
            "role": "user",
            "content": user_content,
        },
    ]
    payload = runtime.llm_structured(
        llm,
        messages,
        schema=RiskAssessment,
        default=lambda: _default_risk(ledger_meta),
    )

    def _gate_fallback() -> dict:
        base = _default_risk(ledger_meta)
        base["is_mock"] = True
        base["gate_fallback"] = True
        base["rationale"] = "铁律闸门拦截 LLM 产物，已回退确定性基线（违规见 violations）"
        return base

    payload, gate_violations, _ = runtime.gate_llm_output(
        NODE_NAME,
        payload,
        # 只放显式信号：当前阶段尚无 findings；不放 materiality/证据等级，避免误报
        context={"findings": list(state.get("findings") or [])},
        fallback=_gate_fallback,
    )
    violations = runtime.merge_unique(
        state.get("violations") or [],
        gate_violations,
        lambda item: f"{item.get('rule_id')}:{item.get('detail')}",
    )
    return {
        "phase": NODE_NAME,
        "risk_assessment": payload,
        "violations": violations,
        "node_history": [NODE_NAME],
    }
