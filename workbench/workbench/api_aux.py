# -*- coding: utf-8 -*-
"""辅助核算 JSON API（往来单位 / 客户 / 供应商 / 个人 / 部门 / 项目）。

把 :mod:`workbench.engine.auxiliary` 的只读查询暴露为：

* ``GET /api/aux/dimensions``  可用辅助核算维度（对象数/科目数/余额合计）；
* ``GET /api/aux/objects``     某维度的对象余额列表（?dim=&q=）；
* ``GET /api/aux/object``      单对象的档案 / 分科目余额 / 月度发生（?dim=&code=）；
* ``GET /api/aux/ledger``      单对象 + 单科目的辅助明细账（?dim=&code=&account=&period=）。

全部 GET、账套只读；不写任何文件。无数据时返回空结果 + ``empty_reason``，
不以 0 或示例值填充。
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from workbench.engine import auxiliary as AUX


def _ledger(source: str):
    from workbench.api import _ledger as loader

    return loader(source)


def _jsonable(value: Any) -> Any:
    from workbench.api import _jsonable as convert

    return convert(value)


def _q(query: dict[str, list[str]], key: str) -> str:
    values = query.get(key) or []
    return values[0].strip() if values and values[0] is not None else ""


def _snapshot(source: str) -> dict[str, Any]:
    return {
        "source": source,
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "cached": False,
    }


def _limit(query: dict[str, list[str]]) -> int:
    raw = _q(query, "limit")
    if not raw:
        return AUX.MAX_ROWS
    try:
        value = int(raw)
    except ValueError:
        raise ValueError(f"limit 参数非法：{raw!r}（须为正整数）") from None
    if value < 1:
        raise ValueError(f"limit 参数非法：{raw!r}（须为正整数）")
    return min(value, AUX.MAX_ROWS)


def ep_aux_dimensions(source: str) -> dict[str, Any]:
    data = AUX.dimensions(_ledger(source))
    data["snapshot"] = _snapshot(source)
    return _jsonable(data)


def ep_aux_objects(source: str, query: dict[str, list[str]]) -> dict[str, Any]:
    dimension = _q(query, "dim")
    if not dimension:
        raise ValueError("缺少辅助核算维度（?dim=）")
    data = AUX.objects(
        _ledger(source), dimension,
        query=_q(query, "q"), limit=_limit(query),
    )
    data["dimension"] = dimension
    data["snapshot"] = _snapshot(source)
    return _jsonable(data)


def ep_aux_object(source: str, query: dict[str, list[str]]) -> dict[str, Any]:
    dimension = _q(query, "dim")
    code = _q(query, "code")
    if not dimension:
        raise ValueError("缺少辅助核算维度（?dim=）")
    if not code:
        raise ValueError("缺少辅助对象编码（?code=）")
    data = AUX.object_summary(_ledger(source), dimension, code)
    data["snapshot"] = _snapshot(source)
    return _jsonable(data)


def ep_aux_ledger(source: str, query: dict[str, list[str]]) -> dict[str, Any]:
    dimension = _q(query, "dim")
    code = _q(query, "code")
    if not dimension:
        raise ValueError("缺少辅助核算维度（?dim=）")
    if not code:
        raise ValueError("缺少辅助对象编码（?code=）")
    data = AUX.object_ledger(
        _ledger(source), dimension, code,
        account=_q(query, "account") or None,
        period=_q(query, "period") or None,
        limit=_limit(query),
    )
    data["dimension"] = dimension
    data["code"] = code
    data["snapshot"] = _snapshot(source)
    return _jsonable(data)
