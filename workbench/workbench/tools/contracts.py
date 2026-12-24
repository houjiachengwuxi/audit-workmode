# -*- coding: utf-8 -*-
"""AI 工具参数契约与结果终态校验（Task 11 / P0-08、P0-09、P0-11、P2-04）。

目的
----
1. **参数契约**：工具在进入业务实现前校验必填 / 未知参数，缺参直接抛
   :class:`ToolContractError`，**不得降级为 warning 继续执行**；
2. **结果终态**：对外发布的正式结果不得是 MOCK 或中间结果，供报告 / 交付链路
   在发布前做失败关闭（fail-closed）校验。
"""

from __future__ import annotations

from typing import Any, Iterable

__all__ = ["ToolContractError", "ToolContract", "assert_final_result"]


class ToolContractError(ValueError):
    """工具入参 / 结果违反契约（缺少必填、未知参数、MOCK 或中间结果）。"""


class ToolContract:
    """单个工具的入参契约（名称、版本、必填 / 可选参数、是否允许未知参数）。"""

    def __init__(
        self,
        *,
        name: str,
        version: str,
        required: Iterable[str] = (),
        optional: Iterable[str] = (),
        allow_unknown: bool = False,
    ) -> None:
        self.name = name
        self.version = version
        self.required = set(required)
        self.optional = set(optional)
        self.allow_unknown = allow_unknown

    def validate_input(self, payload: dict[str, Any]) -> dict[str, Any]:
        """校验入参；通过时原样返回，失败时抛 :class:`ToolContractError`。"""
        data = dict(payload or {})
        missing = self.required - set(data)
        if missing:
            raise ToolContractError(f"缺少必填参数: {sorted(missing)}")
        unknown = set(data) - self.required - self.optional
        if unknown and not self.allow_unknown:
            raise ToolContractError(f"未知参数: {sorted(unknown)}")
        return data

    def to_spec(self) -> dict[str, Any]:
        """导出 function-calling 规格中的契约字段（名称 / 版本 / 必填 / 可选）。"""
        return {
            "name": self.name,
            "version": self.version,
            "required": sorted(self.required),
            "optional": sorted(self.optional),
        }


def assert_final_result(result: dict[str, Any]) -> None:
    """确认结果可作为正式结果发布；MOCK 或中间结果一律抛错。"""
    data = dict(result or {})
    if data.get("is_mock"):
        raise ToolContractError("MOCK 不得作为正式结果")
    if not data.get("final"):
        raise ToolContractError("中间结果不得作为正式结果")
