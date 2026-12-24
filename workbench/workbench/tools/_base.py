# -*- coding: utf-8 -*-
"""工具基座（Task 8.2 / spec R5）：数据源上下文、tool 装饰器（含降级）与规格导出。

职责
----
把"账套数据源"抽象为 :class:`ToolContext`：工具实现通过**闭包捕获**该上下文拿到
``LedgerData`` 与 ``LedgerView``，因此 LLM（或工作流节点）调用工具时**不再需要传账套路径**。
惰性缓存 ``ReconEngine`` / ``ReconResult`` / ``Attributor`` / 取数函数库，避免重复跑勾稽，
注入思路对齐 ``workbench.graph.nodes.runtime`` 的模块级引擎缓存模式。

装饰器优先级
------------
1. ``langchain_core.tools.tool``（可被 function-calling 直接消费，含 JSON Schema）；
2. 无 langchain 时退化为内置 :class:`SimpleTool` 轻量壳——仍暴露
   ``name`` / ``description`` / ``args_schema``，且同样支持 ``invoke({...})`` 调用，
   使上层调用代码无需因环境差异而改写。
"""

from __future__ import annotations

import functools
import inspect
import types
import typing
from dataclasses import dataclass
from typing import Any, Callable, Optional

from workbench.engine.dsl.functions import FunctionLibrary
from workbench.engine.ledger import LedgerView
from workbench.engine.recon import Attributor, ReconEngine, ReconResult
from workbench.tools.contracts import ToolContract

__all__ = [
    "ToolNotBoundError",
    "ToolContext",
    "SimpleTool",
    "bind_contract",
    "make_tool",
    "tool_spec",
    "LAZY_CONTEXT",
    "get_default_context",
    "set_default_context",
    "reset_default_context",
]

try:  # langchain_core 随 langgraph 一起安装；缺失时走 SimpleTool 兜底
    from langchain_core.tools import tool as _langchain_tool
except Exception:  # pragma: no cover - 极端环境无 langchain_core
    _langchain_tool = None


class ToolNotBoundError(RuntimeError):
    """工具在**未绑定账套数据**时被调用（缺少 LedgerData/LedgerView）。"""


# ---------------------------------------------------------------------------
# 数据源上下文
# ---------------------------------------------------------------------------
class ToolContext:
    """工具数据源上下文：账套 + 总账视图 + 惰性引擎缓存。

    用 :meth:`from_ledger` 构建；工具实现只依赖本对象的公开方法/属性：

    - :attr:`ledger` / :attr:`view`  原始账套与总账视图（可能为 None）
    - :meth:`ledger_view`            取总账视图（未绑定时抛 :class:`ToolNotBoundError`）
    - :meth:`engine`                 :class:`ReconEngine`（惰性，缓存）
    - :meth:`recon_result`           :meth:`ReconEngine.run_all` 结果（惰性，缓存）
    - :meth:`attributor`             :class:`Attributor`（惰性，缓存）
    - :meth:`functions`              取数 DSL 函数表（按期间缓存，另补 ROUND/ABS）
    - :meth:`function_warnings`      上一次取数函数表构建的降级提示
    """

    def __init__(self, ledger: Any = None, view: Optional[LedgerView] = None, source: str = "") -> None:
        self.ledger = ledger
        self.view = view
        self.source = source
        self._engine: Optional[ReconEngine] = None
        self._result: Optional[ReconResult] = None
        self._attributor: Optional[Attributor] = None
        self._libraries: dict[int, tuple[FunctionLibrary, dict]] = {}

    # -- 构建 ---------------------------------------------------------------
    @classmethod
    def from_ledger(
        cls, ledger: Any, view: Optional[LedgerView] = None, source: str = ""
    ) -> "ToolContext":
        """按账套构建上下文（视图缺省自动建立）。"""
        if view is None and ledger is not None:
            view = LedgerView.from_ledger(ledger)
        resolved = source or getattr(ledger, "source", "") or getattr(view, "source", "")
        return cls(ledger=ledger, view=view, source=resolved)

    # -- 数据访问 -----------------------------------------------------------
    def require_ledger(self) -> Any:
        """返回账套对象；未绑定时抛 :class:`ToolNotBoundError`。"""
        if self.ledger is None:
            raise ToolNotBoundError(
                "工具未绑定账套数据：请先调用 workbench.tools.bind_tools(ledger, view)。"
            )
        return self.ledger

    @property
    def ledger_view(self) -> LedgerView:
        """总账视图（未绑定时抛 :class:`ToolNotBoundError`）。"""
        self.require_ledger()
        if self.view is None:
            self.view = LedgerView.from_ledger(self.ledger)
        return self.view

    def engine(self) -> ReconEngine:
        """勾稽执行器（首次调用构建并缓存）。"""
        if self._engine is None:
            self._engine = ReconEngine.from_ledger(self.require_ledger(), self.ledger_view)
        return self._engine

    def recon_result(self) -> ReconResult:
        """全量勾稽结果（首次调用执行并缓存，后续调用复用）。"""
        if self._result is None:
            self._result = self.engine().run_all()
        return self._result

    def attributor(self) -> Attributor:
        """差异归因器（首次调用构建并缓存）。"""
        if self._attributor is None:
            self._attributor = Attributor.from_ledger(self.require_ledger(), self.ledger_view)
        return self._attributor

    def functions(self, period: int = 12) -> dict[str, Callable[..., Any]]:
        """取数 DSL 函数表（按 ``period`` 缓存，另补通用数学函数 ROUND/ABS）。"""
        library, funcs = self._library_and_functions(period)
        return funcs

    def function_warnings(self, period: int = 12) -> list[str]:
        """取数函数表的降级提示（数据源缺失/未启用辅助核算等）。"""
        library, _ = self._library_and_functions(period)
        return list(library.warnings)

    def _library_and_functions(self, period: int) -> tuple[FunctionLibrary, dict[str, Callable[..., Any]]]:
        """按期间缓存 (:class:`FunctionLibrary`, 函数表) 二元组。"""
        key = int(period)
        cached = self._libraries.get(key)
        if cached is None:
            library = FunctionLibrary(self.ledger_view, self.require_ledger(), current_period=key)
            functions = library.build()
            functions.setdefault("ROUND", lambda x, n=0: round(x, int(n)))
            functions.setdefault("ABS", abs)
            cached = (library, functions)
            self._libraries[key] = cached
        return cached


# ---------------------------------------------------------------------------
# 工具装饰器（langchain 优先，SimpleTool 兜底）
# ---------------------------------------------------------------------------
_JSON_TYPES = {str: "string", int: "integer", float: "number", bool: "boolean"}


def _json_type(annotation: Any) -> str:
    """把 Python 类型注解映射为 JSON Schema 类型（兜底壳用，不追求完备）。"""
    if annotation is inspect.Parameter.empty or annotation is Any:
        return "string"
    origin = typing.get_origin(annotation)
    if origin in (list, set, tuple, frozenset):
        return "array"
    if origin is dict:
        return "object"
    if origin in (typing.Union, types.UnionType):
        inner = [arg for arg in typing.get_args(annotation) if arg is not type(None)]
        return _json_type(inner[0]) if inner else "string"
    return _JSON_TYPES.get(annotation, "string")


@dataclass
class SimpleTool:
    """无 langchain 时的轻量工具壳：暴露 name/description/args_schema，支持 invoke。"""

    name: str
    description: str
    func: Callable[..., Any]
    args_schema: dict

    @classmethod
    def from_function(cls, func: Callable[..., Any]) -> "SimpleTool":
        """按函数签名与类型注解构造参数 JSON Schema。"""
        try:  # 模块开启 ``from __future__ import annotations``，需解析字符串注解
            hints = typing.get_type_hints(func)
        except Exception:  # noqa: BLE001 - 解析失败时退回原始注解（类型退化为 string）
            hints = {}
        properties: dict[str, dict] = {}
        required: list[str] = []
        for name, param in inspect.signature(func).parameters.items():
            if name in ("self", "cls") or param.kind in (
                inspect.Parameter.VAR_POSITIONAL,
                inspect.Parameter.VAR_KEYWORD,
            ):
                continue
            properties[name] = {"type": _json_type(hints.get(name, param.annotation))}
            if param.default is inspect.Parameter.empty:
                required.append(name)
            else:
                properties[name]["default"] = param.default
        schema = {"type": "object", "properties": properties, "required": required}
        return cls(
            name=func.__name__,
            description=(func.__doc__ or "").strip(),
            func=func,
            args_schema=schema,
        )

    def __call__(self, **kwargs: Any) -> Any:
        return self.func(**kwargs)

    def invoke(self, args: Any = None, **kwargs: Any) -> Any:
        """按 ``{"参数名": 值}`` 调用（与 langchain BaseTool.invoke 同形）。"""
        payload = dict(args or {})
        payload.update(kwargs)
        return self.func(**payload)


def bind_contract(func: Callable[..., Any], contract: ToolContract) -> Callable[..., Any]:
    """把契约挂到函数属性上（供 :func:`make_tool` 调用前校验与 :func:`tool_spec` 导出）。"""
    func.__tool_contract__ = contract  # type: ignore[attr-defined]
    return func


def _validating(func: Callable[..., Any], contract: ToolContract) -> Callable[..., Any]:
    """用契约包住调用：先校验入参，失败抛 ``ToolContractError``（不吞错、不降级）。"""
    signature = inspect.signature(func)

    @functools.wraps(func)
    def wrapper(*args: Any, **kwargs: Any) -> Any:
        payload = dict(signature.bind(*args, **kwargs).arguments)
        payload.pop("self", None)
        payload.pop("cls", None)
        contract.validate_input(payload)
        return func(*args, **kwargs)

    return wrapper


def _guard_tool_run(tool: Any, contract: ToolContract) -> None:
    """在 langchain 工具入口校验**原始**入参（早于 pydantic 默认值填充）。"""
    original_run = tool.run

    def guarded_run(tool_input: Any, *args: Any, **kwargs: Any) -> Any:
        if isinstance(tool_input, dict):
            contract.validate_input(tool_input)
        return original_run(tool_input, *args, **kwargs)

    object.__setattr__(tool, "run", guarded_run)


def make_tool(func: Callable[..., Any]) -> Any:
    """把函数包装为工具：优先 ``langchain_core.tools.tool``，缺失时退化为 :class:`SimpleTool`。

    函数若已通过 :func:`bind_contract` 绑定契约，调用时**先校验入参**；校验失败直接抛
    ``ToolContractError``，不会被包装层吞掉或降级为 warning。
    """
    contract = getattr(func, "__tool_contract__", None)
    target = _validating(func, contract) if contract is not None else func
    if _langchain_tool is not None:
        tool = _langchain_tool(target)
        if contract is not None:
            _guard_tool_run(tool, contract)
        return tool
    return SimpleTool.from_function(target)


def _tool_contract(item: Any) -> Optional[ToolContract]:
    """取工具对象（或其所包装函数）上的契约。"""
    for candidate in (item, getattr(item, "func", None), getattr(item, "coroutine", None)):
        contract = getattr(candidate, "__tool_contract__", None)
        if contract is not None:
            return contract
    return None


def tool_spec(item: Any, category: str = "") -> dict:
    """导出工具的 function-calling 规格：名称 / 说明 / 参数 JSON Schema / 分类。

    工具绑定契约时额外输出 ``contract``（name/version/required/optional）；
    未绑定契约时输出与既有行为完全一致。
    """
    schema = getattr(item, "args_schema", None)
    if hasattr(schema, "model_json_schema"):
        parameters = schema.model_json_schema()
    elif isinstance(schema, dict):
        parameters = schema
    else:
        parameters = {}
    spec = {
        "name": getattr(item, "name", ""),
        "description": getattr(item, "description", ""),
        "parameters": parameters,
        "category": category,
    }
    contract = _tool_contract(item)
    if contract is not None:
        spec["contract"] = contract.to_spec()
    return spec


# ---------------------------------------------------------------------------
# 默认上下文（供 ALL_TOOLS 原型与工作流节点复用）
# ---------------------------------------------------------------------------
_default_context: Optional[ToolContext] = None


def get_default_context() -> Optional[ToolContext]:
    """返回当前进程的默认工具上下文（未绑定时为 None）。"""
    return _default_context


def set_default_context(context: Optional[ToolContext]) -> None:
    """登记默认工具上下文（令 :data:`ALL_TOOLS` 原型在本进程内可用）。"""
    global _default_context
    _default_context = context


def reset_default_context() -> None:
    """清除默认工具上下文（测试隔离用）。"""
    set_default_context(None)


class _LazyContext:
    """延迟上下文：调用时解析到已绑定的默认上下文（供模块级 :data:`ALL_TOOLS` 使用）。"""

    def __getattr__(self, name: str) -> Any:
        context = get_default_context()
        if context is None:
            raise ToolNotBoundError(
                "工具未绑定账套数据：请先调用 workbench.tools.bind_tools(ledger, view)。"
            )
        return getattr(context, name)


#: 模块级工具原型使用（未绑定时抛 :class:`ToolNotBoundError`）
LAZY_CONTEXT = _LazyContext()
