# -*- coding: utf-8 -*-
"""取数 DSL 工具（Task 8.2 / spec R5）：公式串求值与函数目录。

- :func:`eval_formula` 复用 ``workbench.engine.dsl.parser.parse_and_eval`` 与
  ``functions.register_all`` 的 101 函数表；**语法/求值错误一律返回结构化错误而不抛异常**，
  便于 LLM 自行改写公式后重试。
- :func:`get_function_catalog` 汇总注册表（eCPA 74 函数）与核心函数族，
  标注每个函数的参数与**是否已支持**（无数据源的函数调用会失败，须避免使用）。
"""

from __future__ import annotations

from typing import Any, Optional

from workbench.engine.dsl.functions import (
    NotImplementedFunctionError,
    load_registry,
)
from workbench.engine.dsl.parser import (
    EvalEnv,
    FormulaSyntaxError,
    UnresolvedReferenceError,
    UnknownFunctionError,
    parse_and_eval,
)
from workbench.tools._base import ToolContext, make_tool

__all__ = ["build_formula_tools"]


def _is_supported(func: Any) -> bool:
    """判断一个已注册函数是否已实现：显式未支持者以 ``NotImplementedFunctionError`` 拒绝调用。"""
    if func is None:
        return False
    try:
        func()
    except NotImplementedFunctionError:
        return False
    except Exception:  # 参数缺失/取数为 0 等均说明函数体已实现
        return True
    return True


def build_formula_tools(ctx: ToolContext) -> list:
    """构建绑定到 ``ctx`` 的 DSL 取数工具闭包。"""

    def eval_formula(formula: str, period: int = 12) -> dict[str, Any]:
        """求值 eCPA 取数 DSL 公式串（如 JFFS("1122",12)、BBQM("净利润")/BBQM("股东权益合计")）。

        语义要点：
        - 公式的**语法错误 / 未注册函数 / 未实现函数一律不抛异常**，返回 ok=false 的
          **结构化错误**（type/message/offset/expected/actual），便于据此改写公式重试。
        - ``period`` 是**当前期间**：注入给 QMYE、QMJFYE 等"期末语义"函数（默认 12=年末）；
          JFFS/DFFS 等发生额函数的 KJQ 缺省口径为"截至第 12 期累计"。
        - 结果为 0 且 warnings 非空时，说明相关数据源缺失（如 ProfitData、底稿取数），
          **不要把 0 当作真实结论**（warning 文本会写明原因）。
        - 支持四则运算、括号、比较表达式与命名参数（如 KJQ=12）。

        Args:
            formula: DSL 公式串（函数名 + 参数），如 JFFS("1122",12)。
            period: 当前期间 0..12（0=期初，12=年末；默认 12），供期末语义函数使用。

        Returns:
            dict：ok / formula / period / value / value_type / warnings；失败时含 error。
        """
        try:
            period_number = int(period)
        except (TypeError, ValueError):
            return {
                "ok": False,
                "formula": str(formula),
                "error": {"type": "argument", "message": f"period 非法：{period!r}，应为 0..12 的整数"},
            }
        if not 0 <= period_number <= 12:
            return {
                "ok": False,
                "formula": str(formula),
                "error": {
                    "type": "argument",
                    "message": f"period 越界：{period_number}，应为 0..12（0=期初，12=年末）",
                },
            }
        env = EvalEnv(functions=ctx.functions(period_number))
        try:
            value = parse_and_eval(str(formula), env)
        except FormulaSyntaxError as exc:
            return {
                "ok": False,
                "formula": str(formula),
                "period": period_number,
                "error": {
                    "type": "syntax",
                    "message": str(exc),
                    "offset": exc.offset,
                    "expected": exc.expected,
                    "actual": exc.actual,
                },
            }
        except UnknownFunctionError as exc:
            return {
                "ok": False,
                "formula": str(formula),
                "period": period_number,
                "error": {
                    "type": "unknown_function",
                    "message": str(exc),
                    "name": exc.name,
                    "hint": "可先用 get_function_catalog 查看函数名与是否已支持",
                },
            }
        except NotImplementedFunctionError as exc:
            return {
                "ok": False,
                "formula": str(formula),
                "period": period_number,
                "error": {
                    "type": "not_implemented",
                    "message": str(exc),
                    "name": exc.name,
                    "hint": "该函数在本项目数据模型内无数据源，请改用可支持的等价函数",
                },
            }
        except UnresolvedReferenceError as exc:
            return {
                "ok": False,
                "formula": str(formula),
                "period": period_number,
                "error": {"type": "unresolved_reference", "message": str(exc), "reference": exc.reference},
            }
        except ZeroDivisionError:
            return {
                "ok": False,
                "formula": str(formula),
                "period": period_number,
                "error": {"type": "runtime", "message": "公式求值除零（分母为 0）"},
            }
        except Exception as exc:  # noqa: BLE001 - 求值异常统一结构化返回
            return {
                "ok": False,
                "formula": str(formula),
                "period": period_number,
                "error": {"type": "runtime", "message": f"{type(exc).__name__}: {exc}"},
            }
        return {
            "ok": True,
            "formula": str(formula),
            "period": period_number,
            "value": value,
            "value_type": type(value).__name__,
            "warnings": ctx.function_warnings(period_number),
        }

    def get_function_catalog(category: Optional[str] = None) -> dict[str, Any]:
        """列出取数 DSL 函数目录（函数名 / 参数 / 说明 / 是否已支持）。

        语义要点：
        - 覆盖注册表（``rules/dsl_functions.json``，eCPA 74 取数函数）与核心函数族的并集；
          **supported=false 表示该函数无数据源、调用会失败**（底稿取数、上年利润结转等），
          编写公式时应避开。
        - ``category`` 按注册表的函数分类过滤（如 "财务信息"）；不传则返回全部函数。

        Args:
            category: 函数分类过滤（如 "财务信息"）；缺省 None 表示不过滤、返回全部函数。

        Returns:
            dict：category / total / supported_count / unsupported_count / functions
            （functions 元素为 name/description/params/category/supported）。
        """
        registry = load_registry()
        functions = ctx.functions(12)
        # 注册表函数 + 核心函数族并集；排除通用数学辅助（ROUND/ABS，非 eCPA 取数函数）
        names = [
            name
            for name in dict.fromkeys(list(registry) + sorted(functions))
            if name not in ("ROUND", "ABS")
        ]
        wanted = str(category).strip() if category is not None else ""
        items: list[dict[str, Any]] = []
        supported_count = 0
        for name in names:
            entry = registry.get(name, {})
            item_category = str(entry.get("category") or "")
            if wanted and item_category != wanted:
                continue
            supported = _is_supported(functions.get(name))
            supported_count += int(supported)
            items.append(
                {
                    "name": name,
                    "description": str(entry.get("description") or "") or "核心函数（注册表未收录）",
                    "params": entry.get("params") or {},
                    "category": item_category,
                    "supported": supported,
                }
            )
        return {
            "category": category,
            "total": len(items),
            "supported_count": supported_count,
            "unsupported_count": len(items) - supported_count,
            "functions": items,
        }

    return [make_tool(eval_formula), make_tool(get_function_catalog)]
