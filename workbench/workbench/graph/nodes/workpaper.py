# -*- coding: utf-8 -*-
"""workpaper 节点（确定性）：汇总产出底稿数据集摘要。

把账套校验、程序取数、勾稽结果、差异归因汇总为分页签的底稿数据集摘要
（``workpapers``），全部为 JSON 可序列化结构（不入 DataFrame）。
"""

from __future__ import annotations

from collections import Counter
from datetime import datetime
from typing import Any

from workbench.graph.nodes import runtime
from workbench.graph.state import AuditState

NODE_NAME = "workpaper"


def _run_ledger_programs(state: AuditState) -> list[dict[str, Any]]:
    """在 workpaper 节点执行**纯账内**程序（P-04/P-08/P-09）。

    历史缺陷：工作流只汇总勾稽结果，``programs_executed`` 恒为 0，复核据此判
    "程序未执行"。这里先跑不依赖外部证据的三项；缺外部证据的结论由程序层自行标
    ``partial/needs_input``（该机制已实现），不整体跳过、也不伪造通过。
    """
    source = str(state.get("source_path") or "")
    if not source:
        return []
    from workbench.paths import out_dir
    from workbench.programs import run_program

    ledger = runtime.load_ledger(source)
    output_dir = out_dir("程序执行", "工作流")
    runs: list[dict[str, Any]] = []
    for program_id, extra in (
        ("P-04", {"输出目录": str(output_dir / "分析程序")}),
        ("P-08", {}),
        ("P-09", {}),
    ):
        try:
            result = run_program(ledger, program_id, inputs=dict(extra))
            runs.append({
                "program_id": program_id,
                "name": result.name,
                "status": result.status,
                "summary": runtime.to_plain(result.summary),
                "missing_inputs": list(result.missing_inputs),
            })
        except Exception as exc:  # noqa: BLE001 - 单程序失败不阻断底稿汇总，如实入账
            runs.append({
                "program_id": program_id, "name": program_id,
                "status": "needs_input",
                "summary": {},
                "missing_inputs": [f"程序执行异常：{type(exc).__name__}: {exc}"],
            })
    return runs


def _reclass_suggestions(state: AuditState) -> dict[str, Any]:
    """生成往来方向异常的**重分类建议分录**（``AdjustOrNot=False``，不自动入账）。"""
    source = str(state.get("source_path") or "")
    if not source:
        return {"available": False, "reason": "无账套来源", "suggestions": [], "skipped": []}
    from workbench.engine.recon.reclass import (
        build_reclass_suggestions,
        detect_direction_reclass,
    )

    ledger = runtime.load_ledger(source)
    result = detect_direction_reclass(ledger)
    if result.get("note"):
        return {"available": False, "reason": str(result.get("note")),
                "suggestions": [], "skipped": []}
    rows = build_reclass_suggestions(result)
    return {
        "available": True,
        "suggestions": runtime.to_plain(rows),
        "skipped": runtime.to_plain(result.get("skipped") or []),
        "summary": runtime.to_plain(result.get("summary") or []),
    }


def workpaper_node(state: AuditState) -> dict:
    """汇总底层产物 -> 底稿数据集摘要。"""
    findings = list(state.get("findings") or [])
    attributions = dict(state.get("attributions") or {})
    query_results = dict(state.get("query_results") or {})
    recon_summary = dict(state.get("recon_summary") or {})
    ledger_meta = dict(state.get("ledger_meta") or {})

    severity_counter: Counter = Counter(str(f.get("severity", "info")).lower() for f in findings)
    attributed = sum(1 for f in findings if f.get("explained"))
    program_runs = _run_ledger_programs(state)
    reclass = _reclass_suggestions(state)
    program_executed = sum(1 for item in program_runs
                           if item["status"] in ("computed", "partial"))
    program_ok = sum(1 for item in program_runs if item["status"] == "computed")

    workpapers: dict[str, Any] = {
        "generated_at": datetime.now().isoformat(),
        "finding_count": len(findings),
        "attributed_count": attributed,
        "by_severity": dict(severity_counter),
        "recon": {
            "available": recon_summary.get("available", False),
            "passed": recon_summary.get("passed", 0),
            "failed": recon_summary.get("failed", 0),
            "blocked": recon_summary.get("blocked", 0),
            "grade": recon_summary.get("grade", {}),
        },
        "programs_executed": max(int(query_results.get("executed", 0)), program_executed),
        "programs_ok": max(int(query_results.get("ok", 0)), program_ok),
        "program_layer": program_runs,
        "reclass": {
            "available": reclass.get("available", False),
            "suggested_entries": len(reclass.get("suggestions") or []),
            "reason": reclass.get("reason", ""),
        },
        "sheets": [
            {"index": "WP-01", "name": "账套校验", "content": ledger_meta.get("validation", {})},
            {"index": "WP-02", "name": "规范性标注", "content": ledger_meta.get("normalization", {})},
            {"index": "WP-03", "name": "程序取数",
             "content": {"查询取数": query_results.get("results", []), "程序层": program_runs}},
            {"index": "WP-04", "name": "勾稽结果", "content": findings},
            {"index": "WP-05", "name": "差异归因", "content": runtime.to_plain(attributions)},
            {"index": "WP-06", "name": "重分类建议", "content": reclass},
        ],
    }
    return {
        "phase": NODE_NAME,
        "workpapers": workpapers,
        "node_history": [NODE_NAME],
    }
