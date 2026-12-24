# -*- coding: utf-8 -*-
"""LangGraph 审计工作流编排（Task 7.3 / spec R4）。

图拓扑::

    START → ingest → normalize → risk_assess → plan → query → reconcile → attribute
      ├─(条件边：有阻断级差异且未归因 / 需人工)→ human_review（interrupt）
      │                                          └→ workpaper
      └─(否则)→ workpaper
    workpaper → review → report
      ├─(条件边：报告闸门阻断)→ human_review
      └─(通过)→ END

实测 langgraph 1.2.15 API 要点：

- ``StateGraph(AuditState).compile(checkpointer=..., interrupt_after=[...], interrupt_before=[...])``
- ``SqliteSaver(conn)`` 需显式 ``saver.setup()`` 建表（``from_conn_string`` 不建表）
- 动态中断：节点内 ``interrupt(payload)``，恢复用 ``Command(resume=value)``
- 静态断点：``interrupt_after`` / ``interrupt_before``，续跑用 ``invoke(None, config)``
- 断点续跑：进程重启后用**同一 sqlite 文件**重建 saver + 编译图，传入相同 thread_id
  即可，已完成节点不会重复执行
"""

from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator, Optional
from uuid import uuid4

from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.graph import END, START, StateGraph

from workbench.config import get_settings
from workbench.graph.nodes import (
    attribute_node,
    human_review_node,
    ingest_node,
    normalize_node,
    plan_node,
    query_node,
    reconcile_node,
    report_node,
    review_node,
    risk_assess_node,
    workpaper_node,
)
from workbench.graph.state import AuditState, new_state

# 条件边目标
HUMAN_REVIEW = "human_review"
WORKPAPER = "workpaper"


# ---------------------------------------------------------------------------
# checkpoint 路径与连接
# ---------------------------------------------------------------------------
def default_checkpoint_db() -> Path:
    """默认 checkpoint 数据库路径（``03_workbench/checkpoints.db``）。

    来自 config（若 ``Settings`` 后续新增 ``CHECKPOINT_DB`` 字段则优先采纳）；
    可由调用方通过 ``db_path`` 覆盖。
    """
    configured = getattr(get_settings(), "CHECKPOINT_DB", None)
    if configured:
        return Path(configured)
    from workbench.paths import checkpoint_path

    return checkpoint_path()


@contextmanager
def open_checkpointer(db_path: Optional[str | Path] = None) -> Iterator[SqliteSaver]:
    """打开 SqliteSaver（建表 + 关闭连接），供 ``compile(checkpointer=...)``。"""
    path = Path(db_path) if db_path else default_checkpoint_db()
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), check_same_thread=False)
    try:
        saver = SqliteSaver(conn)
        saver.setup()
        yield saver
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# 条件边路由
# ---------------------------------------------------------------------------
def route_after_attribute(state: AuditState) -> str:
    """归因后路由：存在"阻断级且未归因/需人工"差异 -> 人工节点；否则 -> 底稿。"""
    attributions = dict(state.get("attributions") or {})
    for index, finding in enumerate(state.get("findings") or []):
        if not isinstance(finding, dict) or not _is_blocking(finding):
            continue
        fid = _finding_id(finding, index)
        attribution = attributions.get(fid) or finding.get("attribution")
        if finding.get("resolved") is True or finding.get("explained") is True:
            continue
        if not attribution or attribution.get("requires_human"):
            return HUMAN_REVIEW
    return WORKPAPER


def route_after_report(state: AuditState) -> str:
    """报告后路由：闸门阻断 -> 人工节点；否则 -> END。"""
    return HUMAN_REVIEW if state.get("report_blocked") else END


def _finding_id(finding: dict[str, Any], index: int) -> str:
    from workbench.graph.nodes.runtime import finding_id

    return finding_id(finding, index)


def _is_blocking(finding: dict[str, Any]) -> bool:
    from workbench.graph.nodes.runtime import is_blocking

    return is_blocking(finding)


# ---------------------------------------------------------------------------
# 构图与编译
# ---------------------------------------------------------------------------
def build_topology() -> StateGraph:
    """构建未编译的图（10 节点 + 人工中断节点 + 条件边）。"""
    builder = StateGraph(AuditState)
    builder.add_node("ingest", ingest_node)
    builder.add_node("normalize", normalize_node)
    builder.add_node("risk_assess", risk_assess_node)
    builder.add_node("plan", plan_node)
    builder.add_node("query", query_node)
    builder.add_node("reconcile", reconcile_node)
    builder.add_node("attribute", attribute_node)
    builder.add_node(HUMAN_REVIEW, human_review_node)
    builder.add_node("workpaper", workpaper_node)
    builder.add_node("review", review_node)
    builder.add_node("report", report_node)

    builder.add_edge(START, "ingest")
    builder.add_edge("ingest", "normalize")
    builder.add_edge("normalize", "risk_assess")
    builder.add_edge("risk_assess", "plan")
    builder.add_edge("plan", "query")
    builder.add_edge("query", "reconcile")
    builder.add_edge("reconcile", "attribute")
    builder.add_conditional_edges("attribute", route_after_attribute, [HUMAN_REVIEW, WORKPAPER])
    builder.add_edge(HUMAN_REVIEW, WORKPAPER)
    builder.add_edge(WORKPAPER, "review")
    builder.add_edge("review", "report")
    builder.add_conditional_edges("report", route_after_report, [HUMAN_REVIEW, END])
    return builder


def build_graph(
    checkpointer: Any = None,
    *,
    interrupt_after: Any = None,
    interrupt_before: Any = None,
) -> Any:
    """编译审计工作流。

    参数
    ----
    checkpointer   : SqliteSaver 等；``None`` 时不持久化（无 checkpoint）。
    interrupt_after / interrupt_before : 可选的静态断点（节点名列表），用于分段执行 / 测试。
    """
    return build_topology().compile(
        checkpointer=checkpointer,
        interrupt_after=interrupt_after,
        interrupt_before=interrupt_before,
    )


def run_audit(
    source_path: str,
    thread_id: Optional[str] = None,
    *,
    db_path: Optional[str | Path] = None,
    project_id: str = "default",
) -> dict[str, Any]:
    """便捷入口：跑端到端审计工作流（含 SQLite checkpoint），返回最终状态。"""
    thread_id = thread_id or uuid4().hex
    config = {"configurable": {"thread_id": thread_id}}
    with open_checkpointer(db_path) as saver:
        graph = build_graph(saver)
        result = graph.invoke(new_state(source_path, project_id, thread_id), config)
    return dict(result)
