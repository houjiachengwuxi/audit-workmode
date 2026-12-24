# -*- coding: utf-8 -*-
"""引擎能力的工具化注册（Task 8.2 / spec R5「AI 智能层」）。

把确定性引擎（账套访问 / 取数 DSL / 勾稽与归因）注册为可被 LLM function-calling 调用的工具，
供规划、归因、复核、报告等 LLM 节点使用：

- :data:`ALL_TOOLS` —— 11 个工具的模块级原型（``langchain_core.tools`` 工具，含完整 docstring
  与参数 JSON Schema）；**在本进程调用 :func:`bind_tools` 之后即可直接使用**。
- :data:`TOOL_SPECS` —— 与 ``ALL_TOOLS`` 一一对应的 function-calling 规格
  （名称 / 说明 / 参数 JSON Schema / 分类 ledger|formula|recon）。
- :func:`bind_tools` —— 把账套数据源（``LedgerData`` + ``LedgerView``）注入工具闭包，
  返回 :class:`ToolSet`；**调用方（含 LLM）此后无需再传账套路径**。

工具清单（11 个）：

===============  ==============  ==================================================
工具             分类            说明
===============  ==============  ==================================================
query_account_balance   ledger    单科目余额（完整编码；period=k 为"截至第 k 期累计"）
query_account_amount    ledger    单科目单月借贷发生额（不累计）
sum_by_prefix           ledger    科目前缀汇总（**只汇总叶子科目**，避免父级双计）
search_account          ledger    按编码前缀/名称关键字检索科目
list_accounts           ledger    列出科目表（按级次过滤）
eval_formula            formula   DSL 公式求值（语法错误返回结构化错误，不抛异常）
get_function_catalog    formula   取数函数目录（名称/参数/说明/是否已支持）
run_reconciliation      recon     全量勾稽 → 分级统计 + findings 摘要（截断）
get_finding             recon     单条 finding 完整明细
attribute_finding       recon     差异规则驱动归因（结构化五要素）
generate_checklist      recon     失败项 → 核查任务清单
===============  ==============  ==================================================
"""

from __future__ import annotations

from typing import Any, Callable, Optional

from workbench.engine.ledger import LedgerView
from workbench.tools._base import (
    LAZY_CONTEXT,
    ToolContext,
    ToolNotBoundError,
    get_default_context,
    make_tool,
    reset_default_context,
    set_default_context,
    tool_spec,
)
from workbench.tools.formula_tools import build_formula_tools
from workbench.tools.ledger_tools import build_ledger_tools
from workbench.tools.recon_tools import build_recon_tools

__all__ = [
    "ALL_TOOLS",
    "TOOL_SPECS",
    "TOOL_NAMES",
    "ToolSet",
    "ToolContext",
    "ToolNotBoundError",
    "bind_tools",
    "get_default_context",
    "set_default_context",
    "reset_default_context",
    "tool_spec",
    "make_tool",
]

# 工具分组：(分类, 构建函数)
_TOOL_BUILDERS: tuple[tuple[str, Callable[[ToolContext], list]], ...] = (
    ("ledger", build_ledger_tools),
    ("formula", build_formula_tools),
    ("recon", build_recon_tools),
)


def _assemble(context: ToolContext) -> list:
    """按分组顺序构建全部工具（同一上下文，保证数据源一致）。"""
    tools: list = []
    for _category, builder in _TOOL_BUILDERS:
        tools.extend(builder(context))
    return tools


def _assemble_specs(context: ToolContext) -> list[dict]:
    """按分组顺序构建全部工具的 function-calling 规格。"""
    specs: list[dict] = []
    for category, builder in _TOOL_BUILDERS:
        specs.extend(tool_spec(item, category) for item in builder(context))
    return specs


#: 模块级工具原型：调用 bind_tools 后可直接使用（未绑定时抛 ToolNotBoundError）
ALL_TOOLS: list = _assemble(LAZY_CONTEXT)  # type: ignore[arg-type]

#: 与 ALL_TOOLS 一一对应的 function-calling 规格
TOOL_SPECS: list[dict] = _assemble_specs(LAZY_CONTEXT)  # type: ignore[arg-type]

#: 全部工具名（顺序同 ALL_TOOLS）
TOOL_NAMES: list[str] = [item.name for item in ALL_TOOLS]


class ToolSet:
    """一次数据源绑定产出的工具集合（工具闭包已捕获账套，无需再传路径）。

    可当序列使用（``for tool in bundle`` / ``bundle[0]`` / ``bundle["eval_formula"]``），
    也可直接取 :attr:`tools` 交给 ``llm.bind_tools(bundle.tools)``。
    """

    def __init__(self, context: ToolContext, tools: list) -> None:
        self.context = context
        self.tools = list(tools)
        self.by_name: dict[str, Any] = {item.name: item for item in self.tools}

    @property
    def names(self) -> list[str]:
        """全部工具名（顺序同 :attr:`tools`）。"""
        return [item.name for item in self.tools]

    def specs(self) -> list[dict]:
        """本次绑定的 function-calling 规格（与 :data:`TOOL_SPECS` 同构）。"""
        return _assemble_specs(self.context)

    def __iter__(self):
        return iter(self.tools)

    def __len__(self) -> int:
        return len(self.tools)

    def __contains__(self, name: Any) -> bool:
        return name in self.by_name

    def __getitem__(self, key: Any) -> Any:
        return self.by_name[key] if isinstance(key, str) else self.tools[key]

    def __repr__(self) -> str:  # pragma: no cover - 便于排查
        return f"ToolSet(source={self.context.source!r}, tools={self.names})"


def bind_tools(ledger: Any, view: Optional[LedgerView] = None) -> ToolSet:
    """把账套数据源注入全部工具闭包，返回 :class:`ToolSet`。

    - 绑定后 LLM / 工作流节点直接调用返回的工具即可，**无需再传账套路径**；
    - 同时把该上下文登记为模块默认上下文，使 :data:`ALL_TOOLS` 原型（未携带闭包）
      在当前进程内也可用；多账套并行场景请使用返回的 :class:`ToolSet` 而非全局原型。
    """
    context = ToolContext.from_ledger(ledger, view)
    set_default_context(context)
    return ToolSet(context=context, tools=_assemble(context))
