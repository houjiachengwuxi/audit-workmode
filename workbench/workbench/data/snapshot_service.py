# -*- coding: utf-8 -*-
"""账套快照组合规则：只允许已声明的跨账套关系（Plan Task 2）。"""

from __future__ import annotations

from workbench.data.snapshot import SnapshotIsolationError


def combine_snapshots(snapshots, *, relation="same_ledger"):
    snapshots = list(snapshots)
    if not snapshots:
        raise SnapshotIsolationError("没有可组合的账套快照")
    entities = {s.entity_id for s in snapshots}
    if len(entities) != 1:
        raise SnapshotIsolationError("主体不一致，禁止按同一账套组合")
    if relation == "same_ledger":
        periods = {(s.fiscal_year, s.period_from, s.period_to) for s in snapshots}
        if len(periods) != 1:
            raise SnapshotIsolationError("期间不一致，禁止按同一账套组合")
    elif relation not in {"current_next", "prior_current"}:
        raise SnapshotIsolationError(f"未声明的跨账套关系: {relation}")
    return snapshots
