"""字段码字典（SPEC F-01）。

数据源：``workbench/rules/ecpa_re/field_codes.json``（由
``scripts/build_ecpa_semantics.py`` 从反编译产物生成）。

字段码来自 eCPA 公式求值器 ``cEvalDG.GetFormulaValByPar`` 的字符串分派分支。
其中 ``source == "eCPA-builtin"`` 的 7 个属**表达式层内建**，只登记语义，
不注册为 DSL 函数（避免与 DSL 语法层冲突）。
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Optional

from . import artifacts

logger = logging.getLogger(__name__)

BUILTIN_SOURCE = "eCPA-builtin"


@dataclass(frozen=True, slots=True)
class FieldCode:
    """一个字段码的语义描述。"""

    code: str
    category: str
    description: str
    params_min: int = 0
    params_max: int = 0
    implemented: bool = False
    source: str = "eCPA"
    decompiled_expr: str = ""
    in_registry: bool = False

    @property
    def builtin(self) -> bool:
        """是否为表达式层内建（不注册为 DSL 函数）。"""
        return self.source == BUILTIN_SOURCE

    def as_dict(self) -> dict:
        return {
            "code": self.code,
            "category": self.category,
            "description": self.description,
            "params_min": self.params_min,
            "params_max": self.params_max,
            "implemented": self.implemented,
            "source": self.source,
            "builtin": self.builtin,
            "in_registry": self.in_registry,
            "decompiled_expr": self.decompiled_expr,
        }


def _build() -> dict[str, FieldCode]:
    payload = artifacts.load_json("field_codes.json", {}) or {}
    out: dict[str, FieldCode] = {}
    for row in payload.get("items", []) or []:
        code = str(row.get("code") or "").strip()
        if not code:
            logger.warning("[ecpa_semantics] field_codes 条目缺 code，已跳过")
            continue
        if code in out:
            logger.warning("[ecpa_semantics] field_codes 重复 code=%s，后者覆盖", code)
        out[code] = FieldCode(
            code=code,
            category=str(row.get("category") or "其他"),
            description=str(row.get("description") or ""),
            params_min=int(row.get("params_min") or 0),
            params_max=int(row.get("params_max") or 0),
            implemented=bool(row.get("implemented")),
            source=str(row.get("source") or "eCPA"),
            decompiled_expr=str(row.get("decompiled_expr") or ""),
            in_registry=bool(row.get("in_registry")),
        )
    return out


class _Lazy:
    """惰性加载：首次访问任一函数时读盘，进程内缓存。"""

    _cache: Optional[dict[str, FieldCode]] = None

    @classmethod
    def get(cls) -> dict[str, FieldCode]:
        if cls._cache is None:
            cls._cache = _build()
            if not cls._cache:
                logger.warning("[ecpa_semantics] 字段码表为空（数据包缺失或损坏）")
        return cls._cache


def all_codes() -> dict[str, FieldCode]:
    """全部字段码（``code -> FieldCode``）。"""
    return _Lazy.get()


def __getattr__(name: str):
    """支持 ``from ... import FIELD_CODES``（PEP 562 惰性模块属性）。"""
    if name == "FIELD_CODES":
        return _Lazy.get()
    raise AttributeError(name)


def get(code: str) -> Optional[FieldCode]:
    """按码查询；不存在返回 ``None``。"""
    return _Lazy.get().get(str(code or "").strip())


def names() -> list[str]:
    """全部字段码名，按码升序。"""
    return sorted(_Lazy.get())


def by_category(category: str) -> list[FieldCode]:
    """按分类筛选（空字符串返回全部）。"""
    key = str(category or "").strip()
    items = [v for v in _Lazy.get().values() if not key or v.category == key]
    return sorted(items, key=lambda x: x.code)


def categories() -> dict[str, int]:
    """分类 → 数量。"""
    out: dict[str, int] = {}
    for item in _Lazy.get().values():
        out[item.category] = out.get(item.category, 0) + 1
    return dict(sorted(out.items(), key=lambda kv: (-kv[1], kv[0])))


def missing_impls() -> list[FieldCode]:
    """尚未实现、且**不属于**表达式层内建的字段码（需要补 DSL 实现）。"""
    return sorted(
        (v for v in _Lazy.get().values() if not v.implemented and not v.builtin),
        key=lambda x: x.code,
    )


def builtins() -> list[FieldCode]:
    """表达式层内建码（只登记语义，不注册为 DSL 函数）。"""
    return sorted((v for v in _Lazy.get().values() if v.builtin), key=lambda x: x.code)


def stats() -> dict:
    codes = _Lazy.get()
    return {
        "total": len(codes),
        "categories": len(categories()),
        "implemented": sum(1 for v in codes.values() if v.implemented),
        "builtin": sum(1 for v in codes.values() if v.builtin),
        "missing_impls": len(missing_impls()),
    }
