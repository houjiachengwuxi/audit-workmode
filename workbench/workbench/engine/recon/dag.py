# -*- coding: utf-8 -*-
"""规则依赖 DAG 与增量执行范围（Task 13 / P1-12、P1-14）。

约定
----
``dependencies`` 是「规则 → 其前置规则」的映射，例如 ``{"XS-03": ("BS-01",)}``
表示 XS-03 依赖 BS-01。对外提供：

- :func:`topo_order`：稳定拓扑序；依赖缺失或成环时抛 :class:`RuleDependencyError`；
- :func:`affected_rules`：变更一条规则时需要重跑的规则集合（含自身及全部下游）；
- :func:`cache_key`：结果缓存的稳定键，格式为 ``{snapshot_id}:{rule_id}:{rule_version}``；
- :func:`group_rule_status`：合并/集团规则在输入不全时一律 ``not_applicable``。
"""

from __future__ import annotations

import heapq
from collections import deque
from typing import Iterable, Mapping

__all__ = [
    "RuleDependencyError",
    "topo_order",
    "affected_rules",
    "cache_key",
    "group_rule_status",
]

#: 合并/集团规则的输入项（顺序即缺失项的列出顺序）
GROUP_INPUTS: tuple[str, ...] = ("consolidation_workpaper", "intercompany", "fx_rates")


class RuleDependencyError(ValueError):
    """规则依赖图非法：依赖不存在或存在环。"""


def _normalize(dependencies: Mapping[str, Iterable[str]]) -> dict[str, list[str]]:
    """校验并把依赖表归一为 ``{规则: 去重后的前置规则列表}``。"""
    graph: dict[str, list[str]] = {}
    for rule_id, deps in dependencies.items():
        if not str(rule_id).strip():
            raise RuleDependencyError("规则 ID 不能为空")
        graph[str(rule_id)] = [str(dep) for dep in (deps or ())]
    for rule_id, deps in graph.items():
        missing = sorted({dep for dep in deps if dep not in graph})
        if missing:
            raise RuleDependencyError(
                f"规则 {rule_id} 依赖的规则不存在：{', '.join(missing)}"
            )
    return graph


def _find_cycle(graph: Mapping[str, list[str]]) -> list[str]:
    """返回一条环路径（首尾为同一规则）；调用方保证图中确有环。"""
    state: dict[str, int] = {}          # 0 未访问 / 1 访问中 / 2 已完成
    stack: list[str] = []

    def dfs(node: str) -> list[str] | None:
        state[node] = 1
        stack.append(node)
        for dep in sorted(set(graph[node])):
            if state.get(dep, 0) == 1:
                return stack[stack.index(dep):] + [dep]
            if state.get(dep, 0) == 0:
                found = dfs(dep)
                if found:
                    return found
        stack.pop()
        state[node] = 2
        return None

    for node in sorted(graph):
        if state.get(node, 0) == 0:
            found = dfs(node)
            if found:
                return found
    return []


def topo_order(dependencies: Mapping[str, Iterable[str]]) -> list[str]:
    """返回稳定拓扑序：同层（可执行）规则按 ``rule_id`` 升序。

    :raises RuleDependencyError: 依赖的规则不在依赖表中，或依赖关系成环。
    """
    graph = _normalize(dependencies)
    indegree = {rule_id: len(set(deps)) for rule_id, deps in graph.items()}
    dependents: dict[str, list[str]] = {rule_id: [] for rule_id in graph}
    for rule_id, deps in graph.items():
        for dep in set(deps):
            dependents[dep].append(rule_id)

    ready = [rule_id for rule_id, count in indegree.items() if count == 0]
    heapq.heapify(ready)
    order: list[str] = []
    while ready:
        rule_id = heapq.heappop(ready)
        order.append(rule_id)
        for nxt in sorted(dependents[rule_id]):
            indegree[nxt] -= 1
            if indegree[nxt] == 0:
                heapq.heappush(ready, nxt)

    if len(order) != len(graph):
        cycle = _find_cycle(graph)
        raise RuleDependencyError("规则依赖存在环：" + " -> ".join(cycle))
    return order


def affected_rules(
    changed_rule: str, dependencies: Mapping[str, Iterable[str]]
) -> set[str]:
    """返回变更规则自身及其全部下游（间接下游也包含），无关分支不受影响。

    未知 ``changed_rule`` 不视为错误：它没有下游，只返回自身。
    """
    graph = _normalize(dependencies)
    dependents: dict[str, set[str]] = {}
    for rule_id, deps in graph.items():
        for dep in set(deps):
            dependents.setdefault(dep, set()).add(rule_id)

    seen = {str(changed_rule)}
    queue = deque([str(changed_rule)])
    while queue:
        current = queue.popleft()
        for nxt in dependents.get(current, ()):
            if nxt not in seen:
                seen.add(nxt)
                queue.append(nxt)
    return seen


def cache_key(snapshot_id: str, rule_id: str, rule_version: int | str) -> str:
    """结果缓存键，格式为 ``{snapshot_id}:{rule_id}:{rule_version}``。

    三个输入任一变化都会产生不同键；相同输入始终得到相同字符串。
    """
    return f"{snapshot_id}:{rule_id}:{rule_version}"


def group_rule_status(
    *,
    has_consolidation_workpaper: bool = False,
    has_intercompany: bool = False,
    has_fx_rates: bool = False,
) -> dict[str, object]:
    """合并/集团规则的适用性判定。

    三项输入（合并底稿、内部往来、币种汇率）齐备才 ``executed``；
    否则 ``not_applicable`` + ``GROUP_INPUT_MISSING``，并逐项列出缺失输入。
    """
    present = {
        "consolidation_workpaper": bool(has_consolidation_workpaper),
        "intercompany": bool(has_intercompany),
        "fx_rates": bool(has_fx_rates),
    }
    missing = [name for name in GROUP_INPUTS if not present[name]]
    if missing:
        return {
            "status": "not_applicable",
            "skip_reason_code": "GROUP_INPUT_MISSING",
            "missing_inputs": missing,
        }
    return {"status": "executed"}
