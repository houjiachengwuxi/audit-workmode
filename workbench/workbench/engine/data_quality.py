# -*- coding: utf-8 -*-
"""底稿取数自检：把"曾经出现过的错误"变成统一、可复用的告警。

背景
----
本项目出现过一类高影响 bug：**科目级调整被平铺到每一户明细/函证行**，
导致 51 户全部 +30,261.60。仅修一次取数逻辑不够，还需要一个与业务无关的
**结果自检**：只要多行出现完全相同的非零调整，就高度可疑，必须显式告警。

使用
----
- 明细表：``spread_adjustment(rows, key="调整", label="行")``
- 函证表：``spread_adjustment(rows, key="调整", label="户")``
- 返回 ``None`` 表示通过；否则返回 ``{"code","message"}``，由上层写入
  ``detail["quality"]`` / ``vouchers["quality"]``，界面展示"取数自检"。
"""

from __future__ import annotations

from typing import Any, Optional

__all__ = ["spread_adjustment"]


def _num(value: Any) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0


def spread_adjustment(rows: Optional[list[dict[str, Any]]],
                      *, key: str = "调整", label: str = "行") -> Optional[dict[str, str]]:
    """检测"同一非零调整出现在所有行/户"的平摊错误。

    阈值 0.005 与全项目金额口径一致；少于 3 行不判定（样本太小，可能是正常同额）。
    """
    if not rows or len(rows) < 3:
        return None
    values = [round(_num(row.get(key)), 2) for row in rows]
    nonzero = [value for value in values if abs(value) > 0.005]
    if len(nonzero) != len(rows) or len(set(nonzero)) != 1:
        return None
    return {
        "code": "adjustment_spread",
        "message": (f"检测到 {len(rows)} {label}出现相同的非零调整 "
                    f"{nonzero[0]:,.2f}，疑似科目级调整被平摊到每一户，请核对。"),
    }
