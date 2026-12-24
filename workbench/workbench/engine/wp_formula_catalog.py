# -*- coding: utf-8 -*-
"""底稿公式目录（参数签名 / 扩展模块 / 行业口径）：本轮逆向新解数据的**只读**入口。

用途
----
把 sys 库三张配置表（``AuditFormulaPara`` / ``ExtModules`` / ``TradeMap``）回灌成
规则 JSON 后，提供一层**纯只读**查询接口：

* :func:`load_parameters` / :func:`parameters_for` —— 取数公式的**参数签名**
  （参数名、字段类型、字典类型、是否可选、说明）。此前工程只知道每个公式
  有几个参数（``MinPara/MaxPara``），不知道参数**是什么**；
* :func:`load_ext_modules` / :func:`ext_module` —— 5 个扩展模块（ProgID → 显示名、
  顺序、启用标记）；
* :func:`load_trade_map` / :func:`trade_names` —— 行业口径科目名对照
  （列名原样作 key，**列语义未取证**，见 ``trade_map.json`` 的 ``meta.column_semantics``）；
* :func:`validate_against` —— 把 ``rules/dsl_functions.json``（82 个函数）与 sys 库
  ``AuditFormula``（74 条）做**双向差集**，并给出参数覆盖率。**只报告差异**，
  不改写 ``dsl_functions.json``。

边界（重要）
------------
1. **未接线**：本模块不被 ``wp_generate`` / ``bridge`` / ``loader`` 引用；它只提供
   查询能力，接线由后续阶段单独决定。运行期行为与接线前完全一致。
2. **列语义不猜**：``TradeMap`` 的 ``QY/SY/GY/WS/JZY/T6/T7/T8/T9`` 等列头在 sys 库里
   没有字典表，程序侧也没有按列名分支的可读依据，故一律用列名原样作 key；
   本模块不把 ``QY`` 翻译成"企业口径"之类的说法。
3. **缺文件不静默**：三份规则 JSON 缺失时抛 ``FileNotFoundError``（带路径与重建提示），
   不返回空字典——静默空数据会让上层把"没数据"误当"没参数"。
4. **只读一次**：三份 JSON 各用 ``@lru_cache(maxsize=1)`` 读一次；需要重读（例如
   生成器刚覆写）时调用对应 ``*.cache_clear()``。

重建规则文件的命令::

    .venv\\Scripts\\python.exe scripts\\build_wp_formula_catalog.py
"""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Any, Iterable, Optional

__all__ = [
    "PARAMETERS_SCHEMA",
    "RULES_DIR",
    "PARAMETERS_PATH",
    "EXT_MODULES_PATH",
    "TRADE_MAP_PATH",
    "DSL_FUNCTIONS_PATH",
    "load_parameters",
    "parameters_for",
    "load_ext_modules",
    "ext_module",
    "load_trade_map",
    "trade_names",
    "trades_using",
    "load_dsl_functions",
    "load_sys_formulas",
    "validate_against",
]

PARAMETERS_SCHEMA = "wp-dsl-parameters/1"

RULES_DIR = Path(__file__).resolve().parent.parent / "rules"
PARAMETERS_PATH = RULES_DIR / "dsl_parameters.json"
EXT_MODULES_PATH = RULES_DIR / "ext_modules.json"
TRADE_MAP_PATH = RULES_DIR / "trade_map.json"
DSL_FUNCTIONS_PATH = RULES_DIR / "dsl_functions.json"

#: ``dsl_functions.json`` 里由二进制描述符**补充**的函数（不属于 AuditFormula.csv 的 74 行）
SUPPLEMENTED_KEY = "supplemented"


def _read_json(path: Path, what: str) -> dict[str, Any]:
    """读一份规则 JSON；缺失或不是对象时给出可执行的报错。"""
    if not path.is_file():
        raise FileNotFoundError(
            f"缺少{what}规则文件：{path}\n"
            "重建：.venv\\Scripts\\python.exe scripts\\build_wp_formula_catalog.py"
        )
    with path.open("r", encoding="utf-8") as fh:
        data = json.load(fh)
    if not isinstance(data, dict):
        raise ValueError(f"{what}规则文件顶层必须是 JSON 对象：{path}")
    return data


# --------------------------------------------------------------------------- 参数签名


@lru_cache(maxsize=1)
def load_parameters() -> dict[str, Any]:
    """读 ``rules/dsl_parameters.json`` 全文（``meta`` + ``params``），进程内只读一次。

    返回::

        {"meta": {...}, "params": {"QCYE": {"formula": "QCYE", "params": [...]}, ...}}
    """
    return _read_json(PARAMETERS_PATH, "取数公式参数签名")


@lru_cache(maxsize=1)
def _parameter_index() -> dict[str, dict[str, Any]]:
    """公式名（**保留原始大小写**）→ 参数条目。"""
    return dict(load_parameters()["params"])


@lru_cache(maxsize=1)
def _parameter_upper() -> dict[str, str]:
    """大写 → 原始名，仅收录"大写后唯一"的键（有大小写撞名时不参与模糊匹配）。"""
    seen: dict[str, list[str]] = {}
    for name in _parameter_index():
        seen.setdefault(name.upper(), []).append(name)
    return {upper: names[0] for upper, names in seen.items() if len(names) == 1}


def _lookup(mapping: dict[str, Any], upper_map: dict[str, str], key: str) -> Any:
    """先精确匹配，再退化为"大小写不敏感且唯一"的匹配；都没有则 ``None``。"""
    text = str(key).strip()
    if text in mapping:
        return mapping[text]
    exact = upper_map.get(text.upper())
    return mapping[exact] if exact else None


def parameters_for(formula: str) -> list[dict[str, Any]]:
    """取某个取数公式的参数签名列表（按 ``index`` 升序）。

    * 公式不存在、或该公式是**零参数**公式（``MinPara=0``，sys 库无参数行）→ 返回 ``[]``；
    * 公式名精确匹配优先，其次大小写不敏感（``"qcYe"`` 等价 ``"QCYE"``）；
    * 每个元素形如 ``{"index": 1, "name": "科目代码", "field_type": 0,
      "dic_type": 2, "optional": false, "description": "输入客户会计科目"}``。
    """
    entry = _lookup(_parameter_index(), _parameter_upper(), formula)
    if not entry:
        return []
    return [dict(param) for param in entry.get("params", [])]


# --------------------------------------------------------------------------- 扩展模块


@lru_cache(maxsize=1)
def load_ext_modules() -> list[dict[str, Any]]:
    """读 ``rules/ext_modules.json``，返回按 ``order`` 排好的 5 个扩展模块（副本）。"""
    data = _read_json(EXT_MODULES_PATH, "扩展模块注册表")
    return [dict(module) for module in data.get("modules", [])]


@lru_cache(maxsize=1)
def _ext_index() -> dict[str, dict[str, Any]]:
    return {str(module.get("progid", "")).upper(): module for module in load_ext_modules()}


def ext_module(progid: str) -> Optional[dict[str, Any]]:
    """按 ProgID 查扩展模块；未注册返回 ``None``（不编造默认项）。ProgID 大小写不敏感。"""
    module = _ext_index().get(str(progid).strip().upper())
    return dict(module) if module else None


# --------------------------------------------------------------------------- 行业口径


@lru_cache(maxsize=1)
def load_trade_map() -> dict[str, Any]:
    """读 ``rules/trade_map.json`` 全文（``meta`` + ``fields`` + ``by_column``）。

    ``fields``：``科目ID → {列名: 该口径下的科目名}``；
    ``by_column``：``列名 → {科目ID: 该口径下的科目名}``（只含有值的条目）。
    """
    return _read_json(TRADE_MAP_PATH, "行业口径科目名对照")


def trade_names(field_id: str) -> dict[str, str]:
    """给定 ``FieldID``（如 ``"实收资本（或股本）"``），返回 ``{列名: 科目名}``。

    只返回**有值**的口径列（CSV 里的空串表示该口径下没有这个科目，不是缺数据）；
    未知 ``FieldID`` 返回 ``{}``。
    """
    values = load_trade_map().get("fields", {}).get(str(field_id).strip(), {})
    return {column: name for column, name in values.items() if name}


def trades_using(name: str) -> list[str]:
    """反查：某个科目叫法出现在哪些口径列（``trade_map`` 的 ``by_column`` 反查）。"""
    target = str(name).strip()
    if not target:
        return []
    by_column = load_trade_map().get("by_column", {})
    return [column for column, entries in by_column.items() if target in entries.values()]


# --------------------------------------------------------------------------- 差集校验


@lru_cache(maxsize=1)
def load_dsl_functions() -> dict[str, Any]:
    """读既有 ``rules/dsl_functions.json``（**只读**，82 个取数函数注册表）。"""
    return _read_json(DSL_FUNCTIONS_PATH, "取数 DSL 函数注册表")


@lru_cache(maxsize=1)
def _registry_index() -> dict[str, dict[str, Any]]:
    """函数名（**保留原始大小写**）→ 注册表条目。

    注意：注册表里存在**大小写撞名**的一对——``BWBNAME``/``BWBName``、
    ``MXBDATATEXT``/``MXBDataText``（前者来自二进制描述符补充，后者来自 sys 库 CSV）。
    因此差集与查表都按**原始大小写**进行，绝不做大小写无关归并（否则 82 会缩成 80）。
    """
    return {item["function"]: item for item in load_dsl_functions().get("items", [])}


@lru_cache(maxsize=1)
def load_sys_formulas() -> dict[str, dict[str, Any]]:
    """sys 库 ``AuditFormula`` 的 74 条公式（**推导**自注册表的 ``raw`` 段快照）。

    ``dsl_functions.json`` 的每条 ``items[*].raw`` 就是 ``AuditFormula.csv`` 的一行；
    其中 ``meta.supplemented`` 列出的 8 个函数来自二进制描述符
    （``cEvalDG.GetFormulaValByPar``），**不属于**这 74 行，故按**原始名**精确剔除。

    这样本模块在打包环境中无需依赖 ``_re`` 目录即可完成差集。
    """
    supplemented = {str(name) for name in load_dsl_functions().get("meta", {}).get(SUPPLEMENTED_KEY, [])}
    rows: dict[str, dict[str, Any]] = {}
    for name, item in _registry_index().items():
        if name in supplemented:
            continue
        raw = item.get("raw") or {}
        rows[name] = {
            "formula": item["function"],
            "category": item.get("category", ""),
            "description": item.get("description", ""),
            "min_para": int((item.get("params") or {}).get("min", 0) or 0),
            "max_para": int((item.get("params") or {}).get("max", 0) or 0),
            "raw": raw,
        }
    return rows


@lru_cache(maxsize=1)
def _registry_upper() -> dict[str, str]:
    """大写 → 原始名（仅"大写后唯一"的键），供大小写不敏感查询兜底。"""
    seen: dict[str, list[str]] = {}
    for name in _registry_index():
        seen.setdefault(name.upper(), []).append(name)
    return {upper: names[0] for upper, names in seen.items() if len(names) == 1}


def validate_against(formulas: Optional[Iterable[str]] = None) -> dict[str, Any]:
    """把既有 82 个 DSL 函数与 sys 库 74 条 ``AuditFormula`` 做**双向差集**并算参数覆盖。

    参数 ``formulas`` 是要核算参数覆盖率的公式集合（如模板里实际用到的公式）；
    传 ``None`` 表示用 sys 库的全部 74 条。返回::

        {
          "only_in_registry": ["BWBNAME", ...],   # 注册表有、sys 库 CSV 没有（二进制补充）
          "only_in_sys_db": [],                   # sys 库有、注册表没有
          "param_coverage": {
              "requested": 74,
              "with_signature": 65,               # dsl_parameters.json 里有参数签名
              "without_signature": [...],
              "unknown": [...],                   # 两边都不认识的公式名
              "gaps": ["QCTZJ"],                  # MinPara>=1 却无签名（真实缺口）
              "zero_arg_confirmed": [...],        # MinPara=0 且无签名（一致）
              "ratio": 0.878,
          },
          "registry_count": 82,
          "sys_db_count": 74,
          "signature_count": 65,
          "param_row_count": 97,
          "sources": {...},
        }

    **只读**：不修改 ``dsl_functions.json``。差集按**原始大小写**精确比较
    （``BWBNAME`` 与 ``BWBName`` 是两个不同的函数）。
    """
    registry = _registry_index()
    sys_db = load_sys_formulas()
    only_in_registry = sorted(registry.keys() - sys_db.keys())
    only_in_sys_db = sorted(sys_db.keys() - registry.keys())

    if formulas is None:
        requested = [entry["formula"] for entry in sys_db.values()]
    else:
        seen: set[str] = set()
        requested = []
        for name in formulas:
            text = str(name).strip()
            if text and text not in seen:
                seen.add(text)
                requested.append(text)

    with_signature: list[str] = []
    without_signature: list[str] = []
    unknown: list[str] = []
    gaps: list[str] = []
    zero_arg: list[str] = []
    for name in requested:
        if parameters_for(name):
            with_signature.append(name)
            continue
        without_signature.append(name)
        entry = _lookup(registry, _registry_upper(), name)
        if entry is None:
            unknown.append(name)
            continue
        min_para = int((entry.get("params") or {}).get("min", 0) or 0)
        if min_para >= 1:
            gaps.append(name)
        else:
            zero_arg.append(name)

    total = len(requested)
    meta = load_parameters().get("meta", {})
    return {
        "only_in_registry": only_in_registry,
        "only_in_sys_db": only_in_sys_db,
        "param_coverage": {
            "requested": total,
            "with_signature": len(with_signature),
            "without_signature": without_signature,
            "unknown": unknown,
            "gaps": gaps,
            "zero_arg_confirmed": zero_arg,
            "ratio": round(len(with_signature) / total, 3) if total else 0.0,
        },
        "registry_count": len(registry),
        "sys_db_count": len(sys_db),
        "signature_count": len(load_parameters().get("params", {})),
        "param_row_count": int(meta.get("param_count", 0) or 0),
        "sources": {
            "registry": DSL_FUNCTIONS_PATH.name,
            "parameters": PARAMETERS_PATH.name,
            "ext_modules": EXT_MODULES_PATH.name,
            "trade_map": TRADE_MAP_PATH.name,
        },
    }
