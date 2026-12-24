# -*- coding: utf-8 -*-
"""会计制度注册表：报表模板 + 科目方向表 + **自动识别**。

为什么需要这一层
----------------
不同会计制度的**科目编码含义不同**，同一套报表模板无法通吃：

* 《小企业会计准则》：所有者权益 `3xxx`、成本 `4xxx`、损益 `5xxx`
* 《民间非营利组织会计制度》：净资产 `3xxx`、**收入 `4xxx`**、**费用 `5xxx`**

实测（无锡欧盟项目创新中心，民办非企业）：用《小企业会计准则》模板出表，
资产负债表勾稽差 **1,379,887.81**、净利润为 0（收入在 `4xxx`、费用在 `5xxx`，模板找不到损益科目）。
因此必须**按账套实际科目体系选用对应模板与方向表**。

对外能力
--------
* :data:`SYSTEMS` —— 制度注册表（模板文件 / 方向表文件 / 特征科目前缀 / 报表名称）
* :func:`load_template` / :func:`load_direction_table` —— 按制度名取资产
* :func:`lookup_direction` —— 按制度的科目方向表查方向（① 精确 ② 前缀继承 ③ 类别默认）
* :func:`score_systems` / :func:`detect_system_from_codes` —— **仅凭科目编码**打分识别制度
* :func:`detect_system` —— 结合**报表勾稽是否成立**给出最终判定（更可靠）

识别策略（两级）
----------------
1. **前缀打分**：统计各制度"特征科目前缀"在账套中的命中率（快，无需算报表）；
2. **勾稽裁决**：逐个试算该制度的资产负债表，取"资产总计 == 负债和权益(净资产)总计"成立者。

第 2 级是硬判据——**前缀相似也能被勾稽否掉**，避免"看着像"就选错模板。

两级制度（``tier``）
--------------------
注册表分两档，**用途与可信度不同**，注册表条目与目录清单里都如实标出：

* ``verified`` —— **有真实账套实测**：《小企业会计准则》（示例企业）、
  《企业会计准则》（华泰）与《民间非营利组织会计制度》（无锡欧盟）。只有这一档
  参与**自动识别**（:func:`score_systems` / :func:`detect_system_from_codes` /
  :func:`detect_system` 的勾稽裁决）。
* ``reference`` —— **材料齐备但未实测**：由 eCPA 模板库（``02_extracted`` 的
  ``model-sys.json``：TblTrade / TblPrecode / QuickReport / QuickReportItem）
  转译而来的 32 套制度（方向表 + 可能的报表模板）。它们**可被显式选用**
  （``system="工业企业会计制度"``）——用于已知账套制度时直接出表；
  但**不参与自动识别**，因为"未经真实账套验证就自动判定"等于让使用者在不知情时
  拿到未验证结果。需要提示时可用 :func:`reference_hint`（只作"最可能候选"提示）。

``reference`` 档资产由 ``scripts/import_from_ecpa_model.py`` 幂等生成，
清单位于 ``rules/ecpa_ref/catalog.json``；缺失时本模块自动降级为"仅 verified 档"，
不报错、不静默给出错误制度。
"""

from __future__ import annotations

import copy
import json
import logging
from pathlib import Path
from typing import Any, Iterable, Optional

logger = logging.getLogger(__name__)

__all__ = [
    "SYSTEMS",
    "SYSTEMS_BY_TRADE",
    "DEFAULT_SYSTEM",
    "TemplateUnavailableError",
    "UnknownSystemError",
    "load_template",
    "load_direction_table",
    "lookup_direction",
    "score_systems",
    "detect_system_from_codes",
    "detect_system",
    "reference_hint",
    "list_systems",
    "system_info",
    "resolve_template",
]

_RULES_DIR = Path(__file__).resolve().parent / "rules"

#: 科目名特征词表：科目编码前缀在不同旧制度间高度重叠（老式 5xxx 损益类同时出现在
#: 民非与企业会计制度），只靠前缀打分会把制造企业误判成民非。科目**名称**才是强证据——
#: 「主营业务收入/生产成本/库存商品」不会出现在民非账套里。
NAME_FEATURES: dict[str, list[str]] = {
    "enterprise": [
        "主营业务收入", "主营业务成本", "主营业务税金及附加", "生产成本", "制造费用",
        "库存商品", "原材料", "营业费用", "管理费用", "财务费用", "本年利润", "利润分配",
    ],
    "enterprise_new": [
        "营业收入", "营业成本", "税金及附加", "销售费用", "研发费用", "其他收益",
        "资产处置损益", "信用减值损失", "合同负债", "递延收益",
    ],
    "npo": [
        "捐赠收入", "会费收入", "提供服务收入", "政府补助收入",
        "业务活动成本", "事业支出", "非限定性净资产", "限定性净资产",
    ],
}

#: 名称特征族 → 该族优先选取的制度（按顺序优先；只保留已登记且有模板的）
NAME_FAMILY_SYSTEMS: dict[str, list[str]] = {
    "enterprise": ["工业企业会计制度", "企业会计制度科目", "商品流通会计制度",
                   "施工企业会计制度", "企业会计准则", "小企业会计准则"],
    "enterprise_new": ["企业会计准则", "小企业会计准则"],
    "npo": ["民间非营利组织会计制度"],
}

#: 缺省制度（向后兼容：不指定制度时沿用《小企业会计准则》）
DEFAULT_SYSTEM = "小企业会计准则"

#: 制度注册表。
#:
#: ``markers`` 取各制度的**特征科目前缀**（尽量选只在一种制度下出现的编码），
#: 用于快速打分；``bs_total_labels`` 声明该制度资产负债表两侧合计行的报表项目名，
#: 供勾稽校验使用（小企业为"负债和所有者权益总计"，民非为"负债和净资产总计"）。
SYSTEMS: dict[str, dict[str, Any]] = {
    DEFAULT_SYSTEM: {
        "tier": "verified",
        "verified": True,
        "verified_by": "示例企业账套（.ecpa / Excel 备份）：资产负债表勾稽 0、"
                       "净利润 1,098,346.81 与历史黄金值一致",
        "source": "《小企业会计准则》（财会〔2011〕17号）附录 + 示例企业账套实测",
        "itrade_id": None,
        "template": "statement_template.json",
        "directions": "account_direction.json",
        "income_statement_name": "利润表",
        "equity_label": "所有者权益",
        "markers": [
            "4001", "4101", "5001", "5051", "5111", "5301", "5401", "5403",
            "5601", "5602", "5603", "5711", "5801", "5901", "3001", "3103", "3104",
        ],
        # 损益类前缀（供「销售收入成本分析 / 费用利润发生额明细」按制度取数）
        "profit": {
            "revenue": ("5001", "5051"),
            "cost": ("5401",),
            "expense": ("5601", "5602", "5603", "5711"),
        },
        "bs_total_labels": {"total_assets": "资产总计",
                            "total_liab_equity": "负债和所有者权益总计"},
    },
    "企业会计准则": {
        "tier": "verified",
        "verified": True,
        "verified_by": "华泰紧凑账套（.eadt / JSONL）：资产负债表勾稽 0；"
                       "利润表净利润 -1,083,834.86（调整前）",
        "source": "《企业会计准则》（财会〔2006〕3号）应用指南 + 示例账套实测；"
                  "模板/方向表由 eCPA 模板库 itrade_id=32（新会计准则科目 2006）转译",
        "itrade_id": 32,
        "template": "ecpa_ref/statement_template_itrade32.json",
        "directions": "ecpa_ref/account_direction_itrade32.json",
        "income_statement_name": "利润表",
        "equity_label": "所有者权益",
        "markers": [
            "1012", "1123", "1303", "1304", "1311", "1321",
            "1403", "1404", "1405", "1406", "1407", "1408",
        ],
        # 损益类前缀：企业会计准则「收入 6001 / 成本 6401 / 费用 6601…」
        "profit": {
            "revenue": ("6001", "6011", "6021", "6051", "6061"),
            "cost": ("6401", "6402", "6403"),
            "expense": ("6601", "6602", "6603", "6701", "6711"),
        },
        "bs_total_labels": {"total_assets": "资产总计",
                            "total_liab_equity": "负债和所有者权益总计"},
    },
    "民间非营利组织会计制度": {
        "tier": "verified",
        "verified": True,
        "verified_by": "无锡欧盟项目创新中心账套（.ecpa 与国标 XML 两入口互相印证）："
                       "资产负债表勾稽 0、业务活动表净资产变动交叉勾稽 0",
        "source": "《民间非营利组织会计制度》（财会〔2004〕7号）+ 无锡欧盟账套实测",
        "itrade_id": 27,
        "template": "statement_template_民非.json",
        "directions": "account_direction_民非.json",
        "income_statement_name": "业务活动表",
        "equity_label": "净资产",
        "markers": [
            "3101", "3102", "4101", "4201", "4301", "4401", "4501", "4601", "4901",
            "5101", "5201", "5301", "5401",
        ],
        # 损益类前缀：民非「收入」在 4xxx、「费用」在 5xxx（与小企业/企业准则不同）
        "profit": {
            "revenue": ("41", "42", "43", "44", "45", "46", "49"),
            "cost": ("51",),
            "expense": ("52", "53", "54"),
        },
        "bs_total_labels": {"total_assets": "资产总计",
                            "total_liab_equity": "负债和净资产总计"},
    },
}

#: 制度可信度档位：``verified`` = 有真实账套实测（参与自动识别）；``reference`` = 材料齐备但未实测
VERIFIED_TIER = "verified"
REFERENCE_TIER = "reference"

#: 参考档制度（材料齐备但未实测）：由 eCPA 模板库转译，**不参与自动识别**
REFERENCE_SYSTEMS: dict[str, dict[str, Any]] = {}


class UnknownSystemError(KeyError):
    """请求了未注册的会计制度。"""


class TemplateUnavailableError(RuntimeError):
    """该制度只登记了科目方向表/项目映射，未提供完整报表模板（不足以出表）。"""


def _tier_of(spec: dict[str, Any]) -> str:
    """缺省按 ``verified`` 处理（向后兼容手工新增的、未标注档位的制度）。"""
    return str(spec.get("tier", VERIFIED_TIER))


def _register_reference_systems() -> list[str]:
    """从 ``rules/ecpa_ref/catalog.json`` 登记参考档制度（缺失时降级为"仅 verified 档"）。

    这些制度的方向表/报表模板由 ``scripts/import_from_ecpa_model.py`` 从 eCPA 模板库
    幂等生成，``verified=false``——**可被显式选用，但不参与自动识别**（见模块文档）。
    """
    path = _RULES_DIR / "ecpa_ref" / "catalog.json"
    if not path.is_file():
        logger.info(
            "[标准] 未找到参考档清单 %s（可运行 scripts/import_from_ecpa_model.py 生成）；"
            "当前仅提供已验证制度 %s。", path, list(SYSTEMS))
        return []
    try:
        catalog = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:  # pragma: no cover - 资产损坏的兜底
        logger.warning("[标准] 参考档清单解析失败（%s），仅使用已验证制度。", exc)
        return []

    added: list[str] = []
    for entry in catalog.get("systems", []):
        name = entry.get("name")
        if not name or name in SYSTEMS:
            continue        # 已验证档（硬编码）优先，不被目录覆盖
        if not entry.get("registrable", True):
            logger.info("[标准] 跳过无可用资产的制度《%s》（%s）",
                        name, entry.get("skipped_reason", "无方向表且无报表模板"))
            continue
        SYSTEMS[name] = {
            "tier": REFERENCE_TIER,
            "verified": bool(entry.get("verified")),
            "source": entry.get("source", ""),
            "verification_note": entry.get("verification_note", ""),
            "itrade_id": entry.get("itrade_id"),
            "template": entry.get("template"),
            "directions": entry.get("directions"),
            "income_statement_name": entry.get("income_statement_name", ""),
            "equity_label": entry.get("equity_label", ""),
            "markers": list(entry.get("markers") or []),
            "bs_total_labels": entry.get("bs_total_labels") or {},
        }
        REFERENCE_SYSTEMS[name] = SYSTEMS[name]
        added.append(name)
    if added:
        logger.info("[标准] 已登记 %d 套参考档制度（材料齐备、未经真实账套实测）：%s",
                    len(added), "、".join(added[:3]) + ("…" if len(added) > 3 else ""))
    return added


_REGISTERED_REFERENCE = _register_reference_systems()

#: ``itrade_id``（eCPA 制度编号）→ 制度名
SYSTEMS_BY_TRADE: dict[int, str] = {
    int(spec["itrade_id"]): name for name, spec in SYSTEMS.items()
    if spec.get("itrade_id") is not None
}

#: 方向表缓存（制度名 -> 表）
_DIRECTION_CACHE: dict[str, dict[str, Any]] = {}
#: 模板缓存（制度名 -> 模板），避免每次出表都读盘
_TEMPLATE_CACHE: dict[str, dict[str, Any]] = {}
_PATCH_CACHE: Optional[dict[str, Any]] = None


def _load_statement_patches() -> dict[str, Any]:
    """加载报表模板补丁（缺失/损坏时返回空补丁，不阻断出表）。"""
    global _PATCH_CACHE
    if _PATCH_CACHE is None:
        path = _RULES_DIR / "statement_patches.json"
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
            _PATCH_CACHE = payload if isinstance(payload, dict) else {}
        except (OSError, ValueError):
            logger.warning("[标准] 报表补丁缺失或非法：%s（按无补丁处理）", path)
            _PATCH_CACHE = {}
    return _PATCH_CACHE


def _apply_statement_patches(payload: dict[str, Any]) -> dict[str, Any]:
    """按 ``statement_patches.json`` 对模板做**幂等**结构补丁。

    只做三类操作：``set``（改行类型/scope）、``insert_before``（补标准行）、
    ``subtotal_add``（把新行接入小计）。补丁不覆盖已有映射，并在
    ``meta.applied_statement_patches`` 留痕，便于审计追溯。
    """
    itrade = str((payload.get("meta") or {}).get("itrade_id") or "")
    patch = (_load_statement_patches().get("patches") or {}).get(itrade)
    if not patch:
        return payload
    sheet = payload.get("balance_sheet") or {}
    rows = sheet.get("rows") or []
    scopes = sheet.setdefault("catch_all_scopes", {})
    scopes.update(copy.deepcopy(patch.get("catch_all_scopes") or {}))

    for operation in patch.get("operations") or []:
        op = operation.get("op")
        if op == "set":
            for row in rows:
                if row.get("key") == operation.get("key"):
                    if operation.get("kind"):
                        row["kind"] = operation["kind"]
                    if operation.get("scope"):
                        row["scope"] = operation["scope"]
                    row.setdefault("meta", {})["patched"] = True
                    break
        elif op == "insert_before":
            new_row = copy.deepcopy(operation.get("row") or {})
            key = new_row.get("key")
            if not key or any(row.get("key") == key for row in rows):
                continue
            anchor = operation.get("anchor")
            index = next((i for i, row in enumerate(rows)
                          if row.get("key") == anchor), len(rows))
            rows.insert(index, new_row)
        elif op == "subtotal_add":
            for row in rows:
                if row.get("key") != operation.get("key"):
                    continue
                item = operation.get("item")
                sign = operation.get("sign", 1)
                items = row.setdefault("items", [])
                if item and not any(existing == item for existing, _ in items):
                    items.append([item, sign])
                row.setdefault("meta", {})["patched"] = True
                break

    payload.setdefault("meta", {})["applied_statement_patches"] = {
        "itrade_id": itrade,
        "standard": patch.get("standard", ""),
        "why": patch.get("why", ""),
        "operations": len(patch.get("operations") or []),
    }
    return payload


def _norm_code(value: Any) -> str:
    if value is None:
        return ""
    text = str(value).strip()
    return text[:-2] if text.endswith(".0") else text


# ---------------------------------------------------------------------------
# 资产加载
# ---------------------------------------------------------------------------
def _resolve_system(system: Optional[str]) -> str:
    name = system or DEFAULT_SYSTEM
    if name not in SYSTEMS:
        raise UnknownSystemError(
            f"未注册的会计制度 {name!r}；可用：{list(SYSTEMS)}。"
            f"新增制度请在 workbench/accounting_standard.py 注册并补齐模板/方向表资产。"
        )
    return name


#: 自定义模板文件缓存（键为路径字符串；**不**写进按制度名索引的 ``_TEMPLATE_CACHE``）
_TEMPLATE_PATH_CACHE: dict[str, tuple[int, dict[str, Any]]] = {}


def _template_from_file(system: str) -> Optional[dict]:
    """``system`` 若是一个**存在的** ``.json`` 文件路径，按自定义模板加载它；否则返回 ``None``。

    供 ``--system <模板路径>`` 直接吃自定义模板（如某客户 SAP 式科目码专用模板）。
    只认"存在的文件"：路径不存在 / 后缀不是 ``.json`` 时返回 ``None``，交回原逻辑按制度名
    解析并抛 :class:`UnknownSystemError`——**不静默回退到缺省模板**。
    """
    try:
        path = Path(system)
        if path.suffix.lower() != ".json" or not path.is_file():
            return None
        mtime = path.stat().st_mtime_ns
    except (OSError, ValueError):
        return None
    key = str(path)
    cached = _TEMPLATE_PATH_CACHE.get(key)
    if cached is not None and cached[0] == mtime:  # 文件改过则重读，避免调试期读到旧模板
        return cached[1]
    payload = json.loads(path.read_text(encoding="utf-8"))
    payload = _apply_statement_patches(payload)
    payload["_system"] = key
    _TEMPLATE_PATH_CACHE[key] = (mtime, payload)
    return payload


def load_template(system: Optional[str] = None) -> dict:
    """按制度名加载报表模板（带缓存）。

    模板内容由 ``rules/*.json`` 声明；本函数另注入 ``_system`` 便于下游标注来源。

    参考档制度若**未提供报表模板**（eCPA 模板库中该制度本就无报表定义），
    抛 :class:`TemplateUnavailableError` 并给出补齐指引——**不臆造空模板**。
    """
    # 自定义模板文件入口：system 若是存在的 .json 文件则直接加载该文件（新增分支，
    # 命中后才返回；不命中落回下面的制度名解析，既有语义不变）。
    if system:
        _from_file = _template_from_file(system)
        if _from_file is not None:
            return _from_file
    name = _resolve_system(system)
    if name not in _TEMPLATE_CACHE:
        filename = SYSTEMS[name].get("template")
        if not filename:
            raise TemplateUnavailableError(
                f"《{name}》目前只登记了【科目方向表】，没有完整报表模板"
                f"（该制度源自 eCPA 模板库且无真实账套可验证，eCPA 本身亦未提供其报表定义）。"
                f"如需出表：请先取得该制度的真实账套，再按 statement_template_*.json 格式补齐。"
            )
        path = _RULES_DIR / filename
        if not path.is_file():  # pragma: no cover - 资产缺失的兜底
            raise TemplateUnavailableError(
                f"《{name}》声明的模板资产不存在：{path}。"
                f"请运行 scripts/import_from_ecpa_model.py 重新生成 rules/ecpa_ref/ 资产。"
            )
        payload = json.loads(path.read_text(encoding="utf-8"))
        payload = _apply_statement_patches(payload)
        payload["_system"] = name
        _TEMPLATE_CACHE[name] = payload
    return _TEMPLATE_CACHE[name]


def load_direction_table(system: Optional[str] = None) -> dict[str, Any]:
    """按制度名加载科目方向表（带缓存）。

    未提供方向表的制度（eCPA 模板库中该制度无预置科目表）返回**空表**并告警，
    不抛异常——此时 :func:`lookup_direction` 会返回空串（方向未知），由调用方按
    "方向未知"处理（如 Excel 备份账套按余额所在列推导），而不是静默给出错误方向。
    """
    name = _resolve_system(system)
    if name not in _DIRECTION_CACHE:
        filename = SYSTEMS[name].get("directions")
        payload: dict[str, Any] = {}
        if filename:
            path = _RULES_DIR / filename
            try:
                payload = json.loads(path.read_text(encoding="utf-8"))
            except OSError:  # pragma: no cover - 资产随包分发
                payload = {}
        else:
            logger.warning(
                "[标准] 《%s》未登记科目方向表（该制度源自 eCPA 模板库且无预置科目表），"
                "方向查询将返回空串。", name)
        for key, default in (("directions", {}), ("class_default", {}),
                             ("sample_extensions", {})):
            payload.setdefault(key, default)
        _DIRECTION_CACHE[name] = payload
    return _DIRECTION_CACHE[name]


def lookup_direction(code: str, system: Optional[str] = None) -> str:
    """按制度方向表查科目方向：① 精确 4 位 ② 前缀继承 ③ 首位类别默认 ④ 空串。

    ``code`` 传 6 位明细编码也可（如前缀继承命中上级）。
    """
    table = load_direction_table(system)
    text = _norm_code(code)
    if not text:
        return ""
    directions: dict = table["directions"]
    extensions: dict = table["sample_extensions"]
    class_default: dict = table["class_default"]

    if text in directions:
        return str(directions[text])
    if text in extensions:
        return str(extensions[text].get("direction", ""))
    for cut in range(len(text) - 1, 0, -1):
        prefix = text[:cut]
        if prefix in directions:
            return str(directions[prefix])
        if prefix in extensions:
            return str(extensions[prefix].get("direction", ""))
    return str(class_default.get(text[:1], ""))


# ---------------------------------------------------------------------------
# 制度识别
# ---------------------------------------------------------------------------
def _tier_systems(tier: Optional[str] = VERIFIED_TIER) -> list[str]:
    """按档位取制度名；``tier=None`` 表示全部。"""
    if tier is None:
        return list(SYSTEMS)
    return [name for name, spec in SYSTEMS.items() if _tier_of(spec) == tier]


#: 未登记 ``profit`` 的制度回落到**企业会计准则通用**损益前缀（收入 6001 / 成本 6401）
_FALLBACK_PROFIT: dict[str, tuple[str, ...]] = {
    "revenue": ("6001",), "cost": ("6401",), "expense": (),
}


def profit_prefixes(system: Optional[str] = None) -> dict[str, tuple[str, ...]]:
    """取某制度的损益类前缀：``{revenue, cost, expense}``（各为科目前缀元组）。

    不同制度的损益编码位置不同——小企业「收入 5001 / 成本 5401 / 费用 5601…」，
    民非「收入 4xxx / 费用 5xxx」；用错前缀会导致收入成本分析直接取空。
    未登记 ``profit`` 的制度回落企业会计准则通用前缀。
    """
    spec = SYSTEMS.get(_resolve_system(system), {})
    profit = spec.get("profit")
    if not profit:
        return dict(_FALLBACK_PROFIT)
    out: dict[str, tuple[str, ...]] = {}
    for key in ("revenue", "cost", "expense"):
        vals = profit.get(key) or ()
        out[key] = tuple(str(v) for v in vals)
    return out


#: 损益前缀**族**（跨制度的候选族）。
#:
#: 用途：仅凭特征前缀打分可能把制度选错（实测华泰紧凑账套收入在 6xxx/成本在 6xxx，
#: 属**企业会计准则**，既非小企业也非民非，marker 打分却误选民非），
#: 一旦制度选错，损益前缀随之取空。故改为**按账套实际科目命中的前缀族**裁决，
#: 数据驱动、确定性强。``企业会计准则`` 另单列（本项目未把它登记为可识别制度）。
PROFIT_FAMILIES: dict[str, dict[str, tuple[str, ...]]] = {
    "企业会计准则": {
        "revenue": ("6001", "6011", "6021", "6051", "6061"),
        "cost": ("6401", "6402", "6403"),
        "expense": ("6601", "6602", "6603", "6701", "6711"),
    },
    "小企业会计准则": {
        "revenue": ("5001", "5051"),
        "cost": ("5401",),
        "expense": ("5601", "5602", "5603", "5711"),
    },
    "民间非营利组织会计制度": {
        # 民非收入在 4xxx，但**必须用 4 位精确编码**——2 位前缀 "41" 会误捕
        # 企业准则的 4101 盈余公积（实测示例账套），导致族选择反转
        "revenue": ("4101", "4201", "4301", "4401", "4501", "4601", "4901"),
        "cost": ("5101",),
        "expense": ("5201", "5301", "5401"),
    },
}


def pick_profit_family(codes: Iterable[Any]) -> tuple[str, dict[str, tuple[str, ...]]]:
    """按账套实际科目**命中数**选损益前缀族，返回 ``(族名, {revenue,cost,expense})``。

    命中数 = 该族各前缀下存在的 4 位科目前缀个数（含收入/成本/费用三类）。
    全部为 0 时回落 ``企业会计准则`` 族（最常见的通用编码）。
    """
    tops = {_norm_code(c)[:4] for c in codes}
    tops.discard("")
    best_name, best_hit = "企业会计准则", -1
    for name, spec in PROFIT_FAMILIES.items():
        prefs = tuple(p for key in ("revenue", "cost", "expense") for p in spec.get(key, ()))
        hit = sum(1 for t in tops if t.startswith(prefs)) if prefs else 0
        if hit > best_hit:
            best_name, best_hit = name, hit
    return best_name, {k: tuple(v) for k, v in PROFIT_FAMILIES[best_name].items()}


def score_systems(codes: Iterable[Any],
                  tier: Optional[str] = VERIFIED_TIER) -> dict[str, dict[str, Any]]:
    """按科目编码给各制度打分：``{制度: {matched, total, score, hit_prefixes}}``。

    ``score = 命中特征前缀数 / 该制度特征前缀总数``；``codes`` 传完整科目编码集合即可
    （多层级编码会自然被其 4 位前缀覆盖）。

    ``tier`` 缺省只对 **``verified`` 档**（有真实账套实测者）打分——参考档制度的
    ``markers`` 只用于 :func:`reference_hint` 的候选提示，**不参与自动化判定**。
    传 ``tier=None`` 可对全部登记制度打分（仅用于排查/对比）。
    """
    tops = {_norm_code(code)[:4] for code in codes}
    tops.discard("")
    result: dict[str, dict[str, Any]] = {}
    for name in _tier_systems(tier):
        markers = [str(m) for m in SYSTEMS[name].get("markers") or []]
        hit = [marker for marker in markers if marker in tops]
        result[name] = {
            "matched": len(hit),
            "total": len(markers),
            "score": round(len(hit) / len(markers), 4) if markers else 0.0,
            "hit_prefixes": hit,
        }
    return result


def detect_system_from_codes(codes: Iterable[Any]) -> str:
    """仅凭科目编码判定制度（打分最高者；并列时取 :data:`DEFAULT_SYSTEM`）。

    适用于**尚无 LedgerData** 的场景（如 Excel 备份解析过程中需要方向表时）。
    只在 ``verified`` 档内判定（见 :func:`score_systems`）。
    """
    scores = score_systems(codes)
    best = max(scores.items(), key=lambda item: (item[1]["score"], item[0] == DEFAULT_SYSTEM))
    if best[1]["matched"] == 0:  # 一个特征科目都没命中：不敢断定，回落默认制度
        logger.warning(
            "[标准] 科目编码未命中任何制度的特征前缀，回落为默认制度 %s；"
            "请核对账套科目体系与 rules/*.json 资产是否匹配。",
            DEFAULT_SYSTEM,
        )
        return DEFAULT_SYSTEM
    return best[0]


def reference_hint(codes: Iterable[Any], top: int = 3) -> list[dict[str, Any]]:
    """参考档候选提示：哪些**未实测**制度与本账套科目体系最接近（**仅供参考，不作判定**）。

    实测用途：遇到尚无实测模板的账套（如某客户用《企业会计制度》科目），
    可据此知道"最可能是哪套制度"，然后**显式**指定该制度出表并人工复核。
    """
    tops = {_norm_code(code)[:4] for code in codes}
    tops.discard("")
    hints: list[dict[str, Any]] = []
    for name in _tier_systems(REFERENCE_TIER):
        markers = [str(m) for m in SYSTEMS[name].get("markers") or []]
        if not markers:
            continue
        hit = [marker for marker in markers if marker in tops]
        if not hit:
            continue
        hints.append({
            "system": name,
            "matched": len(hit),
            "total": len(markers),
            "score": round(len(hit) / len(markers), 4),
            "hit_prefixes": hit,
            "verified": False,
        })
    hints.sort(key=lambda item: (-item["matched"], item["system"]))
    return hints[:top]


def list_systems(tier: Optional[str] = None) -> list[dict[str, Any]]:
    """列出登记的会计制度（含档位/可信度/资产可用性），供界面与文档使用。"""
    result = []
    for name in _tier_systems(tier):
        spec = SYSTEMS[name]
        result.append({
            "system": name,
            "tier": _tier_of(spec),
            "verified": bool(spec.get("verified")),
            "itrade_id": spec.get("itrade_id"),
            "has_statement_template": bool(spec.get("template")),
            "has_direction_table": bool(spec.get("directions")),
            "source": spec.get("source", ""),
        })
    return result


def system_info(system: str) -> dict[str, Any]:
    """取某制度的登记信息（含模板/方向表文件名、勾稽标签、来源与验证状态）。"""
    name = _resolve_system(system)
    spec = dict(SYSTEMS[name])
    spec["system"] = name
    spec["tier"] = _tier_of(SYSTEMS[name])
    return spec


def detect_system(ledger: Any) -> dict[str, Any]:
    """综合识别账套所用会计制度（前缀打分 + **报表勾稽裁决**）。

    返回::

        {
          "system": 选定的制度名,
          "decided_by": "勾稽" | "打分",
          "candidates": {制度: {matched, total, score, hit_prefixes, balance_ok, diff}},
          "reference_hint": [未实测候选…],   # 仅提示，不参与判定
        }

    ``balance_ok`` 为用该制度模板试算资产负债表后"资产总计 == 负债和权益(净资产)总计"
    是否成立——这是**硬判据**：仅凭前缀相似可能选错模板，勾稽成立才能确认。

    判定只在 **``verified`` 档**（有真实账套实测的制度）内进行；参考档制度因未经实测，
    只作为 ``reference_hint`` 提示最可能的候选。
    """
    from workbench.engine.financial_statements import (  # 惰性导入：避免模块级循环依赖
        _build_bs_values,
        load_statement_template,
    )

    accounts = getattr(ledger, "accounts", None)
    codes: list[Any] = []
    if accounts is not None and len(accounts):
        codes = list(accounts["AccountCode"])
    if not codes:
        balances = getattr(ledger, "balances", None)
        if balances is not None and len(balances):
            codes = list(balances["AccountCode"])

    scores = score_systems(codes)
    verified_names = _tier_systems(VERIFIED_TIER)

    for name in verified_names:
        spec = SYSTEMS[name]
        template = dict(load_statement_template(system=name))
        template["_ledger"] = ledger
        labels = spec.get("bs_total_labels") or {
            "total_assets": "资产总计", "total_liab_equity": "负债和所有者权益总计"}
        try:
            rows, _catch, _meta = _build_bs_values(template, "QMYE")
            values = {row["key"]: row["value"] for row in rows}
            assets = float(values.get(labels["total_assets"], 0.0))
            other = float(values.get(labels["total_liab_equity"], 0.0))
            diff = round(assets - other, 2) + 0.0
            scores[name]["资产总计"] = round(assets, 2)
            scores[name]["负债和权益总计"] = round(other, 2)
            scores[name]["diff"] = diff
            scores[name]["balance_ok"] = abs(diff) <= 0.01
        except Exception as exc:  # noqa: BLE001 - 单个制度试算失败不影响其他候选
            scores[name]["balance_ok"] = False
            scores[name]["error"] = f"{type(exc).__name__}: {exc}"

    passing = [name for name in verified_names if scores[name].get("balance_ok")]
    name_ev = name_evidence(ledger)
    family = dominant_family(name_ev)
    if passing:
        # 多个制度都成立时取打分高者（正常不会发生，保留以稳妥）
        chosen = max(passing, key=lambda name: scores[name]["score"])
        decided_by = "勾稽"
    elif family:
        # 勾稽全不成立时，用「科目名特征」而不是裸前缀打分裁决：
        # 老式 5xxx 损益类前缀在民非与企业会计制度间重叠，只有名称能区分。
        chosen, note = _choose_by_name_family(ledger, family, scores)
        decided_by = "科目名特征"
        logger.info(
            "[标准] 勾稽均不成立，按科目名特征（%s 族，命中 %d 个特征科目）选定 %s%s",
            family, len(name_ev.get(family, [])), chosen, note,
        )
    else:
        chosen = max(scores.items(), key=lambda item: item[1]["score"])[0]
        decided_by = "打分"
        logger.warning(
            "[标准] 各制度模板的资产负债表勾稽均不成立，且无可用科目名特征，暂按前缀打分选定 %s；"
            "请核查该账套科目体系是否需要新增制度模板。",
            chosen,
        )

    return {
        "system": chosen,
        "decided_by": decided_by,
        "candidates": scores,
        "name_evidence": name_ev,
        "reference_hint": reference_hint(codes),
    }


def name_evidence(ledger: Any) -> dict[str, list[str]]:
    """按科目**名称**收集各制度族的特征命中（无命中不返回该族）。"""
    accounts = getattr(ledger, "accounts", None)
    names: set[str] = set()
    if accounts is not None and hasattr(accounts, "columns") and "AccountName" in accounts.columns:
        names = {str(x).strip() for x in accounts["AccountName"].tolist()}
    out: dict[str, list[str]] = {}
    for family, features in NAME_FEATURES.items():
        hit = [f for f in features if f in names]
        if hit:
            out[family] = hit
    return out


def dominant_family(evidence: dict[str, list[str]]) -> Optional[str]:
    """返回命中最多的族；若并列或命中 <3 个则返回 ``None``（证据不足，不做裁决）。"""
    if not evidence:
        return None
    ranked = sorted(evidence.items(), key=lambda kv: -len(kv[1]))
    best, best_hits = ranked[0]
    if len(best_hits) < 3:
        return None
    if len(ranked) > 1 and len(ranked[1][1]) == len(best_hits):
        return None  # 并列 → 证据不足
    return best


def _bs_balance_ok(ledger: Any, system: str) -> tuple[bool, float, str]:
    """用指定制度模板试算资产负债表，判断两侧合计是否相等。"""
    from workbench.engine.financial_statements import (  # 惰性导入：避免循环依赖
        _build_bs_values,
        load_statement_template,
    )

    try:
        template = dict(load_statement_template(system=system))
        template["_ledger"] = ledger
        labels = SYSTEMS.get(system, {}).get("bs_total_labels") or {
            "total_assets": "资产总计", "total_liab_equity": "负债和所有者权益总计"}
        rows, _catch, _meta = _build_bs_values(template, "QMYE")
        values = {row["key"]: row["value"] for row in rows}
        assets = float(values.get(labels["total_assets"], 0.0))
        other = float(values.get(labels["total_liab_equity"], 0.0))
        diff = round(assets - other, 2) + 0.0
        return abs(diff) <= 0.01, diff, ""
    except Exception as exc:  # noqa: BLE001
        return False, float("nan"), f"{type(exc).__name__}: {exc}"


def _choose_by_name_family(ledger: Any, family: str,
                           scores: dict[str, dict[str, Any]]) -> tuple[str, str]:
    """在名称特征族内选制度：先看该族候选模板的勾稽，再看前缀分，最后取首个可用。"""
    cands = [name for name in NAME_FAMILY_SYSTEMS.get(family, [])
             if name in SYSTEMS and SYSTEMS[name].get("template")]
    if not cands:
        return max(scores.items(), key=lambda item: item[1]["score"])[0], "（族内无可用模板，回落前缀打分）"

    checked: list[tuple[str, bool, float]] = []
    for name in cands:
        ok, diff, _err = _bs_balance_ok(ledger, name)
        checked.append((name, ok, diff))
    passing = [name for name, ok, _ in checked if ok]
    if passing:
        return passing[0], "（该族模板勾稽成立）"
    # 勾稽都不成立：取前缀分最高的族内候选；族内无分数则取首个
    ranked = sorted(cands, key=lambda n: -(scores.get(n, {}).get("score", 0) or 0))
    return ranked[0], "（族内勾稽均未成立，按前缀分取最高；参考档需人工复核）"



def resolve_template(ledger: Any, template: Optional[dict] = None,
                     system: Optional[str] = None) -> dict:
    """解析最终使用的模板：显式 ``template`` > 显式 ``system`` > **自动识别**。

    自动识别结果会写入模板的 ``_detected`` 字段，便于下游如实标注来源。
    """
    if template is not None:
        resolved = dict(template)
        resolved.setdefault("_system", system or DEFAULT_SYSTEM)
        return resolved
    if system is not None:
        return dict(load_template(system))
    detection = detect_system(ledger)
    resolved = dict(load_template(detection["system"]))
    resolved["_detected"] = detection
    return resolved
