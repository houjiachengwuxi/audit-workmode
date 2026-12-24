# -*- coding: utf-8 -*-
"""能力报告：DSL 覆盖、插件角色矩阵与 schema 自检（Task 13 / P1-14、P2-01~05）。

原则
----
- 所有统计数字由入参计算，**不得手写**；
- ``core_unlisted``（核心库未列出）与 ``implemented`` 严格分列，
  不得把「未列出」混同为「已实现」；
- 插件元数据只做只读检查，缺失 schema 只告警、不阻断加载。
"""

from __future__ import annotations

from typing import Any, Iterable, Mapping

__all__ = [
    "dsl_capability",
    "plugin_capability_matrix",
    "validate_plugin_schemas",
]

#: 插件工具 schema 可接受的声明键
_SCHEMA_KEYS: tuple[str, ...] = ("schema", "args_schema", "parameters")


def dsl_capability(
    *,
    registered: int,
    implemented: int,
    explicit_unsupported: int,
    core_unlisted: int,
) -> dict[str, Any]:
    """DSL 函数能力报告。

    ``function_ids = implemented + explicit_unsupported + core_unlisted``；
    ``coverage_rate = implemented / function_ids``（分母为 0 时 None）；
    ``gaps`` 为尚未实现的函数数（显式不支持 + 核心库未列出）。
    """
    implemented = int(implemented)
    explicit_unsupported = int(explicit_unsupported)
    core_unlisted = int(core_unlisted)
    function_ids = implemented + explicit_unsupported + core_unlisted
    return {
        "registered": int(registered),
        "implemented": implemented,
        "explicit_unsupported": explicit_unsupported,
        "core_unlisted": core_unlisted,
        "function_ids": function_ids,
        "coverage_rate": (implemented / function_ids) if function_ids else None,
        "gaps": function_ids - implemented,
    }


def _plugin_meta(plugin: Any) -> Mapping[str, Any]:
    """读取插件元数据：优先 ``PluginInfo.meta``，兼容字典与 ``as_dict``。"""
    meta = getattr(plugin, "meta", None)
    if isinstance(meta, Mapping):
        return meta
    if isinstance(plugin, Mapping):
        return plugin
    as_dict = getattr(plugin, "as_dict", None)
    if callable(as_dict):
        data = as_dict()
        if isinstance(data, Mapping):
            nested = data.get("meta")
            return nested if isinstance(nested, Mapping) else data
    as_row = getattr(plugin, "as_row", None)
    if callable(as_row):
        data = as_row()
        if isinstance(data, Mapping):
            return data
    return {}


def _plugin_label(plugin: Any) -> str:
    slug = getattr(plugin, "slug", "")
    if slug:
        return str(slug)
    meta = _plugin_meta(plugin)
    return str(meta.get("name") or getattr(plugin, "name", "") or "plugin")


def _as_names(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        return [value]
    if isinstance(value, Mapping):
        return [str(item) for item in value.values()]
    try:
        return [str(item) for item in value]
    except TypeError:
        return [str(value)]


def _iter_tools(meta: Mapping[str, Any]) -> Iterable[tuple[str, str]]:
    """从元数据中产出 ``(角色, 工具名)``；无角色信息归入 ``unassigned``。"""
    default_role = str(meta.get("role") or "").strip() or "unassigned"
    tools = meta.get("tools")
    if tools is None:
        name = meta.get("tool") or meta.get("name")
        if name:
            yield default_role, str(name)
        return
    if isinstance(tools, Mapping):
        for raw_role, names in tools.items():
            role = str(raw_role or "").strip() or "unassigned"
            for name in _as_names(names):
                yield role, name
        return
    if isinstance(tools, str):
        yield default_role, tools
        return
    if isinstance(tools, (list, tuple, set)):
        for item in tools:
            if isinstance(item, Mapping):
                name = item.get("name") or item.get("tool") or item.get("id")
                role = str(item.get("role") or "").strip() or default_role
                if name:
                    yield role, str(name)
            else:
                yield default_role, str(item)


def plugin_capability_matrix(plugins: Iterable[Any]) -> dict[str, list[str]]:
    """生成角色 → 工具名（去重并排序）的插件能力矩阵。"""
    grouped: dict[str, set[str]] = {}
    for plugin in plugins:
        for role, name in _iter_tools(_plugin_meta(plugin)):
            grouped.setdefault(role, set()).add(name)
    return {role: sorted(grouped[role]) for role in sorted(grouped)}


def _schema_entry(obj: Mapping[str, Any]) -> tuple[bool, Any]:
    for key in _SCHEMA_KEYS:
        if key in obj:
            return True, obj[key]
    return False, None


def _schema_entries(plugin: Any) -> list[tuple[str, bool, Any]]:
    """返回 ``(工具名, 是否声明 schema, schema 值)`` 列表。"""
    meta = _plugin_meta(plugin)
    entries: list[tuple[str, bool, Any]] = []
    tools = meta.get("tools")
    if isinstance(tools, Mapping):
        for names in tools.values():
            for name in _as_names(names):
                entries.append((name, False, None))
    elif isinstance(tools, str):
        present, value = _schema_entry(meta)
        entries.append((tools, present, value))
    elif isinstance(tools, (list, tuple, set)):
        for item in tools:
            if isinstance(item, Mapping):
                name = item.get("name") or item.get("tool") or item.get("id") or "?"
                present, value = _schema_entry(item)
                entries.append((str(name), present, value))
            else:
                entries.append((str(item), False, None))
    if not entries:
        present, value = _schema_entry(meta)
        if present:
            entries.append((str(meta.get("name") or _plugin_label(plugin)), True, value))
    if not entries:
        for key in _SCHEMA_KEYS:
            if hasattr(plugin, key):
                entries.append((_plugin_label(plugin), True, getattr(plugin, key)))
                break
    return entries


def validate_plugin_schemas(plugins: Iterable[Any]) -> dict[str, Any]:
    """校验插件声明的工具 schema。

    存在 ``schema``/``args_schema``/``parameters`` 时必须是 ``dict`` 且
    ``type == "object"``；缺失 schema 不算错误，但会写入 ``warnings``。
    """
    errors: list[dict[str, str]] = []
    warnings: list[str] = []
    for plugin in plugins:
        label = _plugin_label(plugin)
        entries = _schema_entries(plugin)
        if not entries:
            warnings.append(f"{label}: 未声明工具 schema")
            continue
        for tool, present, value in entries:
            if not present:
                warnings.append(f"{label}: 工具 {tool} 未声明 schema")
                continue
            if not isinstance(value, dict):
                errors.append({
                    "plugin": label,
                    "error": (
                        f"工具 {tool} 的 schema 必须是 dict，实际为 "
                        f"{type(value).__name__}"
                    ),
                })
                continue
            if value.get("type") != "object":
                errors.append({
                    "plugin": label,
                    "error": (
                        f"工具 {tool} 的 schema type 必须为 object，实际为 "
                        f"{value.get('type')!r}"
                    ),
                })
    return {"ok": not errors, "errors": errors, "warnings": warnings}
