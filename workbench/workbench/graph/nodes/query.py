# -*- coding: utf-8 -*-
"""query 节点（确定性）：按程序清单批量执行 DSL 取数。

复用 ``workbench.engine.dsl.functions.register_all`` 绑定 ``LedgerView``，用
``parser.EvalEnv`` + ``parse_and_eval`` 对每条程序的 ``expression`` 求值，产出
**取数结果摘要**（每条：code/name/expression/value/ok/error）。单条表达式失败
（未实现函数 / 语法错误）不中断流程，只记录 error。
"""

from __future__ import annotations

from typing import Any

from workbench.engine.dsl.functions import register_all
from workbench.engine.dsl.parser import EvalEnv, parse_and_eval
from workbench.graph.nodes import runtime
from workbench.graph.nodes.plan import flatten_programs
from workbench.graph.state import AuditState

NODE_NAME = "query"


def _scalar(value: Any) -> Any:
    """把取数结果规整为 JSON 标量（数值 -> float，其余 -> str）。"""
    if isinstance(value, bool) or value is None:
        return value
    if isinstance(value, (int, float)):
        return float(value)
    try:
        return float(value)
    except (TypeError, ValueError):
        return str(value)


def query_node(state: AuditState) -> dict:
    """批量执行程序清单中的 DSL 表达式 -> 取数结果摘要。"""
    source_path = state.get("source_path", "")
    ledger = runtime.load_ledger(source_path)
    view = runtime.get_view(source_path)
    programs = flatten_programs(dict(state.get("audit_plan") or {}))

    functions = register_all(view, ledger)
    env = EvalEnv(functions=functions)

    results: list[dict[str, Any]] = []
    for program in programs:
        expression = str(program.get("expression") or "").strip()
        if not expression:
            continue
        record: dict[str, Any] = {
            "code": program.get("code", ""),
            "name": program.get("name", ""),
            "stage": program.get("stage", ""),
            "expression": expression,
        }
        try:
            record["value"] = _scalar(parse_and_eval(expression, env))
            record["ok"] = True
            record["error"] = ""
        except Exception as exc:  # 单条失败不拖垮整体取数
            record["value"] = None
            record["ok"] = False
            record["error"] = f"{type(exc).__name__}: {exc}"
        results.append(record)

    ok_count = sum(1 for item in results if item["ok"])
    query_results = {
        "program_count": len(programs),
        "executed": len(results),
        "ok": ok_count,
        "failed": len(results) - ok_count,
        "results": results,
    }
    return {
        "phase": NODE_NAME,
        "query_results": query_results,
        "node_history": [NODE_NAME],
    }
