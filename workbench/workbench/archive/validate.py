# -*- coding: utf-8 -*-
"""零依赖归档校验器。

只做**契约级**检查（字段是否存在、类型是否匹配），不做业务规则校验——
借贷平衡等业务不变量由调用方写入 ``checks`` 并单独断言。
"""

from __future__ import annotations

from typing import Any

from workbench.archive.schema import MANIFEST_FIELDS, SCHEMAS, TYPES

__all__ = ["ArchiveValidationError", "validate_record", "validate_item"]


class ArchiveValidationError(ValueError):
    """归档数据不符合契约（消息含全部错误，便于一次修完）。"""


def _python_type(name: str) -> Any:
    return {
        "str": str,
        "num": (int, float),
        "bool": bool,
        "list": list,
        "dict": dict,
    }[name]


def _get(obj: Any, path: str) -> tuple[Any, bool]:
    """按点号路径取值；返回 ``(值, 是否存在)``。"""
    current = obj
    for part in path.split("."):
        if not isinstance(current, dict) or part not in current:
            return None, False
        current = current[part]
    return current, True


def _check_field(obj: dict[str, Any], name: str, kind: str, required: bool,
                 prefix: str = "") -> list[str]:
    value, exists = _get(obj, name)
    label = f"{prefix}{name}"
    if not exists:
        return [f"缺少必填字段 {label}"] if required else []
    if value is None:
        return [f"字段 {label} 为 null（应为 {kind}）"] if required else []
    if kind == "num":
        # bool 是 int 的子类，必须显式排除，否则 True 会被当成金额。
        ok = isinstance(value, (int, float)) and not isinstance(value, bool)
    else:
        ok = isinstance(value, _python_type(kind))
    return [] if ok else [f"字段 {label} 类型错误：期望 {kind}，实际 {type(value).__name__}"]


def validate_item(kind: str, item: dict[str, Any]) -> list[str]:
    """校验一条明细记录（如 ``rows`` 中一行）。"""
    spec = SCHEMAS.get(kind)
    if spec is None:
        return [f"未知归档类型 {kind!r}"]
    if not isinstance(item, dict):
        return [f"{kind} 明细必须是对象，实际 {type(item).__name__}"]
    errors: list[str] = []
    for name, ftype, required in spec.get("item_fields", ()):
        errors.extend(_check_field(item, name, ftype, required))
    return errors


def validate_record(kind: str, record: dict[str, Any]) -> list[str]:
    """校验一条归档记录；返回错误列表（空列表＝通过）。

    ``kind`` 取 :data:`workbench.archive.schema.SCHEMAS` 的键，
    或 ``"manifest"``（清单文件）。
    """
    if kind == "manifest":
        if not isinstance(record, dict):
            return ["manifest 必须是对象"]
        errors: list[str] = []
        for name, ftype, required in MANIFEST_FIELDS:
            errors.extend(_check_field(record, name, ftype, required))
        return errors

    spec = SCHEMAS.get(kind)
    if spec is None:
        return [f"未知归档类型 {kind!r}（允许：{'、'.join(SCHEMAS)}、manifest）"]
    if not isinstance(record, dict):
        return [f"{kind} 必须是对象，实际 {type(record).__name__}"]

    errors = []
    for name, ftype, required in spec["fields"]:
        errors.extend(_check_field(record, name, ftype, required))

    # 明细：``rows``（科目余额表）或列表本身（序时账/结论），逐条校验。
    rows_key = "rows" if "rows" in record else ("adjustments" if kind == "adjustments" else None)
    if rows_key:
        rows = record.get(rows_key)
        if isinstance(rows, list):
            for position, row in enumerate(rows, start=1):
                errors.extend(f"{rows_key}[{position}]：{msg}"
                              for msg in validate_item(kind, row))
    return errors


def assert_valid(kind: str, record: dict[str, Any]) -> None:
    """校验失败即抛 :class:`ArchiveValidationError`。"""
    errors = validate_record(kind, record)
    if errors:
        raise ArchiveValidationError(
            f"{kind} 不符合归档契约（{len(errors)} 处）：\n- " + "\n- ".join(errors)
        )


#: 供外部确认类型名未被写错。
assert all(item in TYPES for item in ("str", "num", "bool", "list", "dict"))
