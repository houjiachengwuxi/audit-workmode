# -*- coding: utf-8 -*-
"""LangGraph 审计工作流状态定义（Task 7.1 / spec R4）。

``AuditState`` 是贯穿全部节点的类型化 state。**硬约束：所有写入 State 的值必须
JSON 可序列化**（SqliteSaver checkpoint 的持久化要求）——因此这里只放行数 / 摘要 /
结构化 dict 与 list，**绝不放入 DataFrame、pandas 对象或引擎实例**
（``LedgerView``/``ReconEngine`` 等由 ``workbench.graph.nodes.runtime`` 的模块级
缓存持有，按需重建，不入 State）。

字段约定（Task 7 明列 + 少量补充）：

- ``ledger_meta``     账套元信息摘要：来源、各实体行数、借贷平衡校验摘要（非 DataFrame）
- ``risk_assessment`` 风险评估（LLM 节点产出：风险等级 / 关注领域 / 重大错报风险清单）
- ``audit_plan``      审计程序清单（LLM 节点产出，对齐白皮书三阶段）
- ``query_results``   DSL 取数结果摘要（query 节点确定性产出）
- ``findings``        勾稽差异清单（reconcile 节点产出）
- ``attributions``    差异归因 ``{finding_id: attribution}``（attribute 节点产出）
- ``recon_summary``   勾稽结果分级与核查任务摘要
- ``exceptions``      异常 / 降级记录（累积）
- ``workpapers``      底稿数据集摘要（确定性与复核结果）
- ``report_draft``    报告草稿 markdown（report 节点产出，未过闸门时为空串）
- ``report_blocked``  报告闸门是否阻断
- ``human_feedback``  人工反馈（human_review interrupt 回填）
- ``violations``      铁律违规记录
- ``iterations``      人工介入轮次
- ``node_history``    已执行节点序列（append-only，``operator.add`` reducer）
"""

from __future__ import annotations

import operator
from typing import Annotated, Any, TypedDict


class AuditState(TypedDict, total=False):
    """年审工作流状态（TypedDict，全部字段 JSON 可序列化）。"""

    # ---- 标识 ----
    project_id: str
    thread_id: str
    phase: str
    source_path: str

    # ---- 账套摘要（不含 DataFrame）----
    ledger_meta: dict[str, Any]

    # ---- 归一化保障基线（JSON 可序列化；白皮书 A.14.6）----
    #: 证据等级 D0–D3；空串表示**无法判定**（如无试算平衡表时不执行程序）
    evidence_level: str
    #: 数据限制标注（白皮书规定格式，供底稿/报告留痕）
    data_limitations: list[str]

    # ---- LLM 节点产物 ----
    risk_assessment: dict[str, Any]
    audit_plan: dict[str, Any]

    # ---- 确定性引擎产物 ----
    query_results: dict[str, Any]
    findings: list[dict[str, Any]]
    attributions: dict[str, dict[str, Any]]
    recon_summary: dict[str, Any]

    # ---- 汇总与产出 ----
    exceptions: list[dict[str, Any]]
    workpapers: dict[str, Any]
    report_draft: str
    report_blocked: bool
    #: LLM 复核要点草稿（真实模式才产出；``is_mock``/``constraint_ok``/``violations`` 留痕）
    report_narrative: dict[str, Any]

    # ---- 人工 ----
    human_feedback: dict[str, Any]
    human_review_reason: str
    iterations: int

    # ---- 铁律 ----
    violations: list[dict[str, Any]]

    # ---- 执行轨迹（append-only）----
    node_history: Annotated[list[str], operator.add]


# 工作流节点执行顺序（供测试与 CLI 断言覆盖度）
NODE_SEQUENCE: tuple[str, ...] = (
    "ingest",
    "normalize",
    "risk_assess",
    "plan",
    "query",
    "reconcile",
    "attribute",
    "human_review",
    "workpaper",
    "review",
    "report",
)

# 十个必执行节点（human_review 仅在条件边命中时执行）
TEN_NODES: tuple[str, ...] = (
    "ingest",
    "normalize",
    "risk_assess",
    "plan",
    "query",
    "reconcile",
    "attribute",
    "workpaper",
    "review",
    "report",
)


def new_state(source_path: str, project_id: str = "default", thread_id: str = "") -> AuditState:
    """构造工作流初始状态（``node_history`` 必须显式给空列表以适配 append reducer）。"""
    return AuditState(
        project_id=project_id,
        thread_id=thread_id,
        phase="start",
        source_path=source_path,
        ledger_meta={},
        evidence_level="",
        data_limitations=[],
        risk_assessment={},
        audit_plan={},
        query_results={},
        findings=[],
        attributions={},
        recon_summary={},
        exceptions=[],
        workpapers={},
        report_draft="",
        report_blocked=False,
        report_narrative={},
        human_feedback={},
        human_review_reason="",
        iterations=0,
        violations=[],
        node_history=[],
    )
