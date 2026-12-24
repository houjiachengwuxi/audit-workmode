# -*- coding: utf-8 -*-
"""review 节点（LLM）：质量复核。

LLM 复核底稿产物（MOCK 下返回占位文本），并命中 ``constraints.check_node_output``
做行为铁律后置校验，违规记录合并进 ``violations``；复核结论写入 ``workpapers['review']``。
"""

from __future__ import annotations

from typing import Any

from workbench.agents.constraints import check_node_output
from workbench.graph.nodes import runtime
from workbench.graph.state import AuditState

NODE_NAME = "review"


def review_node(state: AuditState) -> dict:
    """LLM 复核 + 铁律后置校验 -> workpapers['review'] 与 violations。"""
    llm = runtime.get_llm()
    workpapers = dict(state.get("workpapers") or {})
    findings = list(state.get("findings") or [])

    messages = [
        {
            "role": "system",
            "content": (
                "你是审计质量控制复核人。请复核底稿产物，指出证据不足、结论不充分或需补充"
                "程序之处；不得虚构数据。"
            ),
        },
        {
            "role": "user",
            "content": f"底稿摘要：{runtime.to_plain(workpapers)}；差异：{runtime.to_plain(findings)}",
        },
    ]
    review_text = llm.chat(messages)

    context = {
        "node": NODE_NAME,
        "findings": findings,
        "workpapers": workpapers,
    }
    report = check_node_output(NODE_NAME, context, output=review_text)
    new_violations = [v.as_dict() for v in report.violations]
    violations = runtime.merge_unique(
        state.get("violations") or [],
        new_violations,
        lambda v: f"{v.get('rule_id')}:{v.get('detail')}",
    )

    workpapers["review"] = {
        "summary": review_text,
        "is_mock": llm.is_mock,
        "constraint_ok": report.ok,
        "constraint_checked": report.checked,
        "violations": new_violations,
    }
    return {
        "phase": NODE_NAME,
        "workpapers": workpapers,
        "violations": violations,
        "node_history": [NODE_NAME],
    }
