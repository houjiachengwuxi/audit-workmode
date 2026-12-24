# -*- coding: utf-8 -*-
"""勾稽结果报告器（Task 6.3 / spec R3）。

职责
----
把 :class:`~workbench.engine.recon.executor.ReconResult` 汇总为可交付产物：

- :func:`grade`          —— 按 severity / level / source / status 分级统计（stop/warn/info）
- :func:`generate_tasks` —— 按规则的 ``on_fail`` 动作，为失败项生成结构化核查任务清单
- :func:`to_dataframe`   —— findings 转 pandas DataFrame（可导出 CSV）

不依赖勾稽执行的内部实现，纯消费 :class:`Finding` 字段。

语义约定
--------
``applicable=False``（或 ``status`` 为 ``skipped`` / ``not_applicable``）表示**数据源缺失 /
规则语法无法求值**：这类结论**不计入通过，也不计入失败**，单独计入 ``not_applicable``。
旧消费方按 ``status == "skipped"`` 判断的，请改用 :func:`is_not_applicable`（同时接受两种状态）。
"""

from __future__ import annotations

from typing import Any

__all__ = [
    "grade",
    "generate_tasks",
    "to_dataframe",
    "is_applicable",
    "is_not_applicable",
    "group_by_assertion",
    "group_by_statement_item",
]

# 失败时视为需生成核查任务的严重程度
TASK_SEVERITIES = ("stop", "warn")

#: 勾稽层级 → 报告显示名（「程序」是规则层级，不是审计程序执行记录）
LEVEL_DISPLAY = {"表内": "表内勾稽", "表间": "表间勾稽", "程序": "程序性勾稽规则"}

#: 语义上表示"未执行/不适用"的状态值（兼容旧 ``skipped``）
NOT_APPLICABLE_STATUSES = ("skipped", "not_applicable")


def is_not_applicable(finding: Any) -> bool:
    """结论是否"不适用"（``applicable=False`` 或旧 ``status="skipped"``）。"""
    if not bool(getattr(finding, "applicable", True)):
        return True
    return str(getattr(finding, "status", "")) in NOT_APPLICABLE_STATUSES


def is_applicable(finding: Any) -> bool:
    """结论是否**适用/已执行**（不适用项既不算通过也不算失败）。"""
    return not is_not_applicable(finding)


def grade(result: Any) -> dict:
    """对勾稽结果分级统计。

    返回结构::

        {
          "total": int,
          "executed": int,             # 已执行（适用）条数
          "passed": int, "failed": int,
          "blocked": int,              # 适用且失败的 stop 级
          "skipped": int,              # status="skipped"（属不适用的一种）
          "not_applicable": int,       # applicable=False 总数
          "suspect_vacuous_pass": int,  # 两侧均为 0 的可疑"假通过"
          "differences": int,          # 适用且未通过、差额非空
          "tb_provenance": str,        # ledger / derived / unavailable
          "by_severity": {...}, "by_level": {...}, "by_source": {...},
        }

    ``passed + failed == executed``；``not_applicable`` 单独统计，绝不并入 ``passed``。
    """
    findings = list(getattr(result, "findings", []))
    summary: dict[str, Any] = {
        "total": len(findings),
        "executed": 0,
        "passed": 0,
        "failed": 0,
        "blocked": 0,
        "skipped": 0,
        "not_applicable": 0,
        "not_applicable_without_reason": 0,
        "error": 0,
        "suspect_vacuous_pass": 0,
        "differences": 0,
        "tb_provenance": str(getattr(result, "tb_provenance", "") or "unavailable"),
        "by_severity": {},
        "by_level": {},
        "by_source": {},
    }
    for finding in findings:
        applicable = is_applicable(finding)
        passed = bool(finding.passed) and applicable
        if applicable:
            summary["executed"] += 1
            summary["passed" if passed else "failed"] += 1
        else:
            summary["not_applicable"] += 1
        if str(finding.status) == "skipped":
            summary["skipped"] += 1
        if str(finding.status) == "error":
            summary["error"] += 1
        if (
            not applicable
            and str(finding.status) == "not_applicable"
            and not str(getattr(finding, "skip_reason_code", "") or "").strip()
            and not str(getattr(finding, "note", "") or "").strip()
            and not list(getattr(finding, "missing_inputs", None) or [])
        ):
            summary["not_applicable_without_reason"] += 1
        if applicable and (not passed) and finding.severity == "stop":
            summary["blocked"] += 1
        if applicable and (not passed) and finding.diff is not None:
            summary["differences"] += 1
        if (finding.context or {}).get("suspect_vacuous_pass"):
            summary["suspect_vacuous_pass"] += 1

        sev = summary["by_severity"].setdefault(
            finding.severity,
            {"total": 0, "passed": 0, "failed": 0, "not_applicable": 0},
        )
        sev["total"] += 1
        sev["not_applicable" if not applicable else ("passed" if passed else "failed")] += 1

        level = summary["by_level"].setdefault(
            finding.level,
            {"total": 0, "passed": 0, "failed": 0, "not_applicable": 0},
        )
        level["total"] += 1
        level["not_applicable" if not applicable else ("passed" if passed else "failed")] += 1

        source = summary["by_source"].setdefault(
            finding.source,
            {"total": 0, "passed": 0, "failed": 0, "not_applicable": 0},
        )
        source["total"] += 1
        source["not_applicable" if not applicable else ("passed" if passed else "failed")] += 1
    # 层级的中文显示名：这里的「程序」是**勾稽规则层级**，不是审计程序执行记录，
    # 避免报告出现「程序层通过 N 项」与「审计程序执行 0 项」并存的歧义。
    summary["by_level_labeled"] = {
        LEVEL_DISPLAY.get(key, key): value for key, value in summary["by_level"].items()
    }
    return summary


def _new_bucket() -> dict[str, int]:
    return {"total": 0, "passed": 0, "failed": 0, "not_applicable": 0, "error": 0}


def _count(bucket: dict[str, int], finding: Any) -> None:
    """把一个 finding 计入分组桶；不适用项只计 ``not_applicable``。"""
    bucket["total"] += 1
    if is_not_applicable(finding):
        bucket["not_applicable"] += 1
    elif str(getattr(finding, "status", "")) == "error":
        bucket["error"] += 1
    elif bool(getattr(finding, "passed", False)):
        bucket["passed"] += 1
    else:
        bucket["failed"] += 1


def group_by_assertion(findings: Any) -> dict[str, dict]:
    """按审计认定（``Finding.assertions``）汇总。

    一条 finding 可归属多个认定，故各组 ``total`` 之和可能大于 finding 总数；
    未标注认定的 finding 不进入分组。空输入返回 ``{}``。
    """
    groups: dict[str, dict] = {}
    for finding in findings or []:
        assertions = getattr(finding, "assertions", None) or []
        if isinstance(assertions, str):
            assertions = [assertions]
        for assertion in assertions:
            key = str(assertion or "").strip()
            if not key:
                continue
            _count(groups.setdefault(key, _new_bucket()), finding)
    return groups


def group_by_statement_item(findings: Any) -> dict[str, dict]:
    """按报表项目（``Finding.statement`` + ``Finding.item``）汇总。

    分组键形如 ``资产负债表｜货币资金``；两项均缺失的 finding 不进入分组。
    空输入返回 ``{}``。
    """
    groups: dict[str, dict] = {}
    for finding in findings or []:
        statement = str(getattr(finding, "statement", "") or "").strip()
        item = str(getattr(finding, "item", "") or "").strip()
        if not statement and not item:
            continue
        key = f"{statement}｜{item}" if statement and item else (statement or item)
        _count(groups.setdefault(key, _new_bucket()), finding)
    return groups


def generate_tasks(result: Any) -> list[dict]:
    """按 ``on_fail`` 动作为失败项生成核查任务清单。

    仅 stop / warn 级**适用且失败**且 ``on_fail`` 非空者生成任务（info 级差异只作标注；
    不适用项没有真实差异，**不生成**核查任务）。
    """
    tasks: list[dict] = []
    for finding in getattr(result, "findings", []):
        if not is_applicable(finding):
            continue
        if finding.passed:
            continue
        if finding.severity not in TASK_SEVERITIES:
            continue
        if not str(finding.on_fail or "").strip():
            continue
        tasks.append(
            {
                "rule_id": finding.rule_id,
                "name": finding.name,
                "level": finding.level,
                "severity": finding.severity,
                "on_fail": finding.on_fail,
                "expected": finding.expected,
                "actual": finding.actual,
                "diff": finding.diff,
                "source": finding.source,
                "note": finding.note,
                "evidence": list(finding.expressions),
                "status": "pending",
            }
        )
    return tasks


def to_dataframe(result: Any):
    """findings 转 pandas DataFrame（可选；pandas 缺失时抛出 ImportError）。"""
    import pandas as pd  # 延迟导入，保持模块轻量

    rows: list[dict] = []
    for finding in getattr(result, "findings", []):
        rows.append(
            {
                "rule_id": finding.rule_id,
                "name": finding.name,
                "level": finding.level,
                "severity": finding.severity,
                "applicable": bool(getattr(finding, "applicable", True)),
                "passed": finding.passed,
                "status": finding.status,
                "expected": finding.expected,
                "actual": finding.actual,
                "diff": finding.diff,
                "on_fail": finding.on_fail,
                "source": finding.source,
                "expressions": " | ".join(finding.expressions),
                "note": finding.note,
            }
        )
    return pd.DataFrame.from_records(rows)
