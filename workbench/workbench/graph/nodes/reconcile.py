# -*- coding: utf-8 -*-
"""reconcile 节点（确定性）：执行全量勾稽，差异落 State。

按 **Task 6 冻结契约**（惰性导入）调用::

    from workbench.engine.recon.executor import ReconEngine
    engine = ReconEngine.from_ledger(ledger, view=view)
    result = engine.run_all()                       # ReconResult(findings, passed, failed, blocked, ...)
    from workbench.engine.recon import reporter
    reporter.grade(result) / reporter.generate_tasks(result)

Task 6 尚在并行开发（模块缺失）时**优雅降级**：不产出 findings，记录异常并继续
（保证工作流端到端可跑），真实集成由 Task 9 验收。
"""

from __future__ import annotations

from typing import Any, Optional

from workbench.graph.nodes import runtime
from workbench.graph.state import AuditState

NODE_NAME = "reconcile"


def _load_recon_engine(ledger: Any, view: Any) -> Any:
    """惰性导入并按契约构建勾稽引擎（仅供 monkeypatch / 集成使用）。"""
    from workbench.engine.recon.executor import ReconEngine

    return ReconEngine.from_ledger(ledger, view=view)


def _load_reporter() -> Any:
    """惰性导入勾稽结果分级 / 核查任务生成模块。"""
    from workbench.engine.recon import reporter

    return reporter


def _normalize_findings(raw_findings: Any) -> list[dict[str, Any]]:
    """把引擎 findings（dict / pydantic / dataclass）规整为 JSON 可序列化 list。"""
    findings: list[dict[str, Any]] = []
    for index, raw in enumerate(raw_findings or []):
        item = runtime.to_plain(raw)
        if not isinstance(item, dict):
            item = {"value": item}
        item.setdefault("finding_id", runtime.finding_id(item, index))
        item.setdefault("severity", item.get("severity") or ("stop" if item.get("blocked") else "warn"))
        item.setdefault("amount", item.get("amount", item.get("difference", 0.0)))
        findings.append(item)
    return findings


def _fallback_grade(findings: list[dict[str, Any]]) -> dict[str, Any]:
    """reporter 不可用时的分级兜底（按 severity 计数）。"""
    grade: dict[str, int] = {"stop": 0, "warn": 0, "info": 0}
    for finding in findings:
        severity = str(finding.get("severity", "info")).lower()
        grade[severity] = grade.get(severity, 0) + 1
    grade["total"] = len(findings)
    return grade


def reconcile_node(state: AuditState) -> dict:
    """执行勾稽 -> findings + recon_summary（引擎不可用时降级）。"""
    source_path = state.get("source_path", "")
    ledger = runtime.load_ledger(source_path)
    view = runtime.get_view(source_path)

    exceptions = list(state.get("exceptions") or [])
    try:
        engine = _load_recon_engine(ledger, view)
    except Exception as exc:
        detail = {"node": NODE_NAME, "kind": "recon_unavailable",
                  "detail": f"{type(exc).__name__}: {exc}"}
        summary = {
            "available": False,
            "findings": 0, "executed": 0, "passed": 0, "failed": 0,
            "blocked": 0, "skipped": 0, "not_applicable": 0,
            "grade": _fallback_grade([]),
            "tasks": [],
            "error": detail["detail"],
            "error_count": 0,
            "coverage": {},
            "release_allowed": False,
        }
        return {
            "phase": NODE_NAME,
            "findings": [],
            "recon_summary": summary,
            "report_blocked": True,
            "exceptions": runtime.merge_unique(exceptions, [detail], lambda d: f"{d.get('kind')}:{d.get('detail')}"),
            "node_history": [NODE_NAME],
        }

    try:
        result = engine.run_all()
    except Exception as exc:
        detail = {"node": NODE_NAME, "kind": "recon_execution_error",
                  "detail": f"{type(exc).__name__}: {exc}"}
        summary = {
            "available": False,
            "findings": 0, "executed": 0, "passed": 0, "failed": 0,
            "blocked": 0, "skipped": 0, "not_applicable": 0,
            "grade": _fallback_grade([]),
            "tasks": [],
            "error": detail["detail"],
            "error_count": 0,
            "coverage": {},
            "release_allowed": False,
        }
        return {
            "phase": "recon_blocked",
            "findings": [],
            "recon_summary": summary,
            "report_blocked": True,
            "exceptions": runtime.merge_unique(
                exceptions, [detail], lambda d: f"{d.get('kind')}:{d.get('detail')}"
            ),
            "node_history": [NODE_NAME],
        }
    findings = _normalize_findings(getattr(result, "findings", None))

    reporter = None
    try:
        reporter = _load_reporter()
    except Exception:  # pragma: no cover - reporter 缺失时兜底
        reporter = None

    grade: dict[str, Any]
    tasks: list[dict[str, Any]]
    if reporter is not None:
        try:
            grade = runtime.to_plain(reporter.grade(result))
            tasks = runtime.to_plain(reporter.generate_tasks(result))
        except Exception as exc:  # pragma: no cover - 分级失败时兜底
            grade = _fallback_grade(findings)
            tasks = []
            exceptions = runtime.merge_unique(
                exceptions,
                [{"node": NODE_NAME, "kind": "reporter_error", "detail": f"{type(exc).__name__}: {exc}"}],
                lambda d: f"{d.get('kind')}:{d.get('detail')}",
            )
    else:
        grade = _fallback_grade(findings)
        tasks = [
            {"finding_id": f.get("finding_id"), "severity": f.get("severity"),
             "name": f.get("name", ""), "amount": f.get("amount")}
            for f in findings
        ]

    coverage = dict(getattr(result, "coverage", {}) or {})
    error_count = int(getattr(result, "error", 0) or 0)
    release_allowed = bool(getattr(result, "release_allowed", True))
    if error_count or int(coverage.get("not_applicable_without_reason", 0) or 0):
        release_allowed = False

    recon_summary = {
        "available": True,
        "findings": len(findings),
        "executed": int(getattr(result, "executed", 0) or 0),
        "passed": int(getattr(result, "passed", 0) or 0),
        "failed": int(getattr(result, "failed", 0) or 0),
        "blocked": int(getattr(result, "blocked", 0) or 0),
        "skipped": int(getattr(result, "skipped", 0) or 0),
        "not_applicable": int(getattr(result, "not_applicable", 0) or 0),
        "suspect_vacuous_pass": int(getattr(result, "suspect_vacuous_pass", 0) or 0),
        "tb_provenance": str(getattr(result, "tb_provenance", "") or "unavailable"),
        "run_at": str(getattr(result, "run_at", "") or ""),
        "ledger_source": str(getattr(result, "ledger_source", "") or ""),
        "grade": grade,
        "tasks": tasks,
        "error": "",
        "error_count": error_count,
        "coverage": coverage,
        "release_allowed": release_allowed,
    }
    return {
        "phase": NODE_NAME,
        "findings": findings,
        "recon_summary": recon_summary,
        "exceptions": exceptions,
        "node_history": [NODE_NAME],
    }
