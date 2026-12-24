# -*- coding: utf-8 -*-
"""工作流节点：导入→规范化→风险评估→程序规划→取数→勾稽→归因→底稿→复核→报告（Task 7 实现）。

各节点统一签名为 ``def xxx_node(state: AuditState) -> dict``（返回部分状态更新）。
"""

from workbench.graph.nodes import runtime  # noqa: F401  （先加载运行时支撑件，避免导入环）
from workbench.graph.nodes.attribute import attribute_node
from workbench.graph.nodes.human_review import human_review_node
from workbench.graph.nodes.ingest import ingest_node
from workbench.graph.nodes.normalize import normalize_node
from workbench.graph.nodes.plan import plan_node
from workbench.graph.nodes.query import query_node
from workbench.graph.nodes.reconcile import reconcile_node
from workbench.graph.nodes.report import report_node
from workbench.graph.nodes.review import review_node
from workbench.graph.nodes.risk_assess import risk_assess_node
from workbench.graph.nodes.workpaper import workpaper_node

__all__ = [
    "runtime",
    "ingest_node",
    "normalize_node",
    "risk_assess_node",
    "plan_node",
    "query_node",
    "reconcile_node",
    "attribute_node",
    "human_review_node",
    "workpaper_node",
    "review_node",
    "report_node",
]
