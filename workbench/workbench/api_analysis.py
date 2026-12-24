# -*- coding: utf-8 -*-
"""审计分析聚合 API（eCPA 菜单 → 既有确定性引擎方法的只读映射）。

定位
----
``engine/analysis.py`` 已实现「审计分析」「帐表」等菜单的分析内核，但每个方法各有
入参；界面需要统一的「菜单 → 参数 → 结果表」入口。本模块只做**聚合与参数校验**：

* :data:`ANALYSIS_SPECS` —— 每个菜单一份声明（kind / menu / title / method / params / fixed）；
* :func:`ep_analysis_catalog` —— 菜单目录（含参数定义与「不可用」清单）；
* :func:`ep_analysis` —— 按 kind 调用引擎方法，返回统一结构（columns/rows/attrs/notes）；
* :func:`ep_plugins` —— 插件清单（**静态解析**，不导入、不执行插件代码）。

约束
----
- **不重写引擎**：取数全部落到 ``AuditAnalysis`` / ``LedgerQuery`` / ``tb_report`` /
  ``workpaper_report`` 既有实现；
- **只读**：GET 语义，账套文件不做任何写入；
- **诚实降级**：结果为空时给出 ``empty_reason``（引擎 notes / reasons），不编造数据；
- **参数严格**：只解析声明过的参数；类型/范围/必填任一不符即抛 ``ValueError``（HTTP 400）。
"""

from __future__ import annotations

import math
import re
from datetime import date, datetime
from typing import Any, Optional

import pandas as pd

from workbench.engine.analysis import AnalysisError, AnalysisResult, AuditAnalysis
from workbench.engine.query import LedgerQuery, QueryError

__all__ = [
    "ANALYSIS_SPECS",
    "UNAVAILABLE",
    "MAX_ROWS",
    "ep_analysis_catalog",
    "ep_analysis",
    "ep_plugins",
]

#: 单次返回行数上限（超出截断并在 ``truncated`` 标注）
MAX_ROWS = 5000

#: 整数写法（用于 number 参数保留 int 语义，如 top_n / min_count / level）
_INT_RE = re.compile(r"^[+-]?\d+$")


def _ledger(source: str):
    """惰性取账套加载器（避免与 ``workbench.api`` 循环导入）。"""
    from workbench.api import _ledger as loader

    return loader(source)


def _jsonable(value: Any) -> Any:
    """复用 API 层的严格 JSON 规整（NaN/Inf → None、numpy → 原生标量）。"""
    from workbench.api import _jsonable as convert

    return convert(value)


def _q(query: dict[str, list[str]], key: str) -> str:
    """取查询参数首个非空值（去空白）。"""
    values = query.get(key) or []
    return values[0].strip() if values and values[0] is not None else ""


# --------------------------------------------------------------------------- #
# 菜单与参数声明
# --------------------------------------------------------------------------- #
#: 原版菜单中**依赖外部系统/运行时**、本复刻版不提供的入口（诚实列出，不置灰假装可用）
UNAVAILABLE: list[dict[str, str]] = [
    {"menu": "网络模式切换(W)...", "reason": "依赖 eCPA 网络服务端，本地单机复刻版无对应后端"},
    {"menu": "添加固定资产/存货数据...", "reason": "需固定资产/存货系统接口数据，本账套入口未提供该数据源"},
    {"menu": "宏执行脚本", "reason": "原版 VBA 宏运行时不可移植，且执行任意脚本存在安全风险，故不提供"},
    {"menu": "其他工具(数据修复)", "reason": "原版数据修复工具会回写账套，与「账套只读」硬约束冲突"},
    {"menu": "协同工作(C)", "reason": "依赖局域网协同服务，本地单机版无对应后端"},
]

#: 菜单 → 引擎方法声明。menu 必须与 ``05_web_ui/assets/app.js`` 的 MENUS 文案逐字一致
#: （含后缀字母与省略号）；params 是本端点**唯一**接受的参数白名单。
ANALYSIS_SPECS: list[dict[str, Any]] = [
    {
        "kind": "generate_ledger_check",
        "menu": "生成总帐(凭证记帐)",
        "title": "总帐生成检查",
        "method": "generate_ledger_check",
        "params": [],
        "note": "以凭证重算各科目借贷累计，与余额表 LJJF/LJDF 比对（仅叶子科目）",
    },
    {
        "kind": "voucher_statistics",
        "menu": "凭证指标统计",
        "title": "凭证指标统计",
        "method": "voucher_statistics",
        "params": [],
        "note": "凭证主键 = 日期+凭证字+凭证号（源表 VoucherID 为行级 ID，不可用作凭证数）",
    },
    {
        "kind": "account_occurrence",
        "menu": "科目发生和频率分析(K)",
        "title": "科目发生数分析表",
        "method": "account_occurrence",
        "params": [
            {"name": "min_count", "label": "最少发生笔数", "type": "number",
             "required": False, "default": 1, "min": 1},
        ],
    },
    {
        "kind": "correspondence_analysis",
        "menu": "对应科目发生和频率分析(D)",
        "title": "对应科目发生和频率分析",
        "method": "correspondence_analysis",
        "params": [
            {"name": "account", "label": "科目编码（可前缀）", "type": "text",
             "required": False, "placeholder": "如 1122"},
            {"name": "top_n", "label": "返回前 N 条", "type": "number",
             "required": False, "default": 200, "min": 1, "max": 5000},
        ],
    },
    {
        "kind": "voucher_summary",
        "menu": "凭证汇总分析(U)...",
        "title": "凭证汇总分析",
        "method": "voucher_summary",
        "params": [
            {"name": "top_n", "label": "返回前 N 条", "type": "number",
             "required": False, "default": 200, "min": 1, "max": 5000},
        ],
        # 展示条数受 top_n 限制，但「张数」必须按截断前的凭证总数报告
        "total_key": "凭证数",
    },
    {
        "kind": "voucher_query",
        "menu": "凭证查询方案(P)...",
        "title": "凭证查询方案",
        "method": None,
        "params": [
            {"name": "keyword", "label": "摘要关键字", "type": "text", "required": False},
            {"name": "period", "label": "期间（YYYY-MM）", "type": "text",
             "required": False, "placeholder": "2024-01"},
            {"name": "amount_min", "label": "单笔金额下限", "type": "number", "required": False, "min": 0},
            {"name": "amount_max", "label": "单笔金额上限", "type": "number", "required": False, "min": 0},
        ],
        "note": "金额为单行借方+贷方（源表每行仅单侧有值）",
    },
    {
        "kind": "voucher_sampling",
        "menu": "重点抽查会计凭证...",
        "title": "重点抽查会计凭证",
        "method": "voucher_sampling",
        "params": [
            {"name": "top_amount", "label": "大额必查张数", "type": "number",
             "required": False, "default": 10, "min": 0, "max": 5000},
            {"name": "sample_size", "label": "间隔抽样张数", "type": "number",
             "required": False, "default": 10, "min": 0, "max": 5000},
        ],
        "note": "确定性抽样（固定种子），同参数同结果，便于复核归档",
    },
    {
        "kind": "aging_analysis",
        "menu": "账龄分析(G)",
        "title": "账龄分析",
        "method": "aging_analysis",
        "params": [
            {"name": "as_of", "label": "基准日（YYYY-MM-DD）", "type": "date", "required": False},
        ],
        "note": "无逐笔往来数据时如实降级为空结果，不以余额推算冒充账龄分档",
    },
    {
        "kind": "inventory_valuation",
        "menu": "存货计价分析(I)",
        "title": "存货计价分析",
        "method": "inventory_valuation",
        "params": [
            {"name": "method", "label": "计价方法", "type": "select", "required": False,
             "default": "加权平均", "options": ["加权平均", "先进先出"]},
        ],
    },
    {
        "kind": "impairment_analysis",
        "menu": "资产减值准备分析(D)",
        "title": "资产减值准备分析",
        "method": "impairment_analysis",
        "params": [],
    },
    {
        "kind": "bad_debt_provision",
        "menu": "坏账准备分析(B)",
        "title": "坏账准备分析",
        "method": "bad_debt_provision",
        "params": [],
        "note": "计提比例优先级：参数 → 账套坏账政策 → 审慎默认档",
    },
    {
        "kind": "depreciation_analysis",
        "menu": "固定资产累计折旧分析(P)",
        "title": "固定资产累计折旧分析",
        "method": "depreciation_analysis",
        "params": [],
    },
    {
        "kind": "sales_cost_analysis",
        "menu": "销售收入成本分析(S)",
        "title": "销售收入成本分析",
        "method": "sales_cost_analysis",
        "params": [],
    },
    {
        "kind": "expense_profit_detail",
        "menu": "费用/利润科目发生额明细表(M)",
        "title": "费用/利润科目发生额明细表",
        "method": "expense_profit_detail",
        "params": [],
    },
    {
        "kind": "cash_flow_worksheet",
        "menu": "现金流量(C)",
        "title": "现金流量分析",
        "method": "cash_flow_worksheet",
        "params": [],
        "note": "工作底稿法初步实现：仅算可自动取数部分，手工输入/调整项留空",
    },
    {
        "kind": "red_balance_analysis",
        "menu": "余额红字分析(R)",
        "title": "余额红字分析",
        "method": "red_balance_analysis",
        "params": [],
    },
    {
        "kind": "bank_reconciliation",
        "menu": "银行对账(R)",
        "title": "银行对账",
        "method": "bank_reconciliation",
        "params": [],
        "note": "仅银行日记账侧汇总；未达账项调节需外部银行对账单数据",
    },
    {
        "kind": "special_relation_check",
        "menu": "特殊借贷关系定义(K)",
        "title": "凭证特殊对应关系定义",
        "method": "special_relation_check",
        "params": [
            {"name": "min_amount", "label": "大额门槛（元）", "type": "number",
             "required": False, "default": 100000, "min": 0},
        ],
        "note": "命中项为关注线索，不等同于错报",
    },
    {
        "kind": "general_ledger",
        "menu": "总分类帐(D)",
        "title": "总分类帐",
        "method": "general_ledger",
        "params": [
            {"name": "account", "label": "科目编码（可前缀）", "type": "text",
             "required": True, "placeholder": "如 1001"},
        ],
    },
    {
        "kind": "auxiliary_balance_sheet",
        "menu": "辅助核算余额表",
        "title": "辅助核算余额表",
        "method": "auxiliary_balance_sheet",
        "params": [
            {"name": "dim", "label": "辅助维度", "type": "select", "required": False,
             "default": "客户", "options": ["客户", "供应商", "部门", "个人", "项目"]},
        ],
        # 界面参数名 dim → 引擎参数名 kind
        "argmap": {"dim": "kind"},
    },
    {
        "kind": "auxiliary_ledger",
        "menu": "辅助明细帐",
        "title": "辅助明细帐",
        "method": None,
        "params": [
            {"name": "dim", "label": "辅助维度", "type": "select", "required": True,
             "options": ["客户", "供应商", "员工", "部门", "项目", "自定义"]},
            {"name": "item", "label": "辅助项目（编码或名称）", "type": "text", "required": False},
        ],
        "note": "余额表无该维度列时显式降级（返回空 + 原因），不用 0 编造",
    },
    {
        "kind": "project_cross_stat",
        "menu": "项目交叉统计表",
        "title": "项目交叉统计表",
        "method": "project_cross_stat",
        "params": [],
    },
    {
        "kind": "counterparty_ledger",
        "menu": "往来户总帐",
        "title": "往来户总帐",
        "method": "counterparty_ledger",
        "params": [
            # 注意：HTTP 的 ?kind= 已用于「分析类型」，故往来类型参数名取 party_kind，
            # 由 argmap 改名为引擎参数 kind，避免同一查询串中两个 kind 互相覆盖。
            {"name": "party_kind", "label": "往来类型", "type": "select", "required": False,
             "default": "客户", "options": ["客户", "供应商"]},
            {"name": "counterparty", "label": "往来单位（可包含匹配）", "type": "text", "required": False},
        ],
        "fixed": {"detail": False},
        "argmap": {"party_kind": "kind"},
    },
    {
        "kind": "counterparty_ledger_detail",
        "menu": "往来户明细帐",
        "title": "往来户明细帐",
        "method": "counterparty_ledger",
        "params": [
            {"name": "party_kind", "label": "往来类型", "type": "select", "required": False,
             "default": "客户", "options": ["客户", "供应商"]},
            {"name": "counterparty", "label": "往来单位（可包含匹配）", "type": "text", "required": False},
        ],
        "fixed": {"detail": True},
        "argmap": {"party_kind": "kind"},
        "note": "粒度为辅助核算余额表（对象×科目）；原版可到凭证级",
    },
    {
        "kind": "monthly_movement",
        "menu": "分月科目发生及余额表(M)",
        "title": "分月科目发生及余额表",
        "method": "monthly_movement",
        "params": [
            {"name": "level", "label": "科目级次", "type": "number",
             "required": False, "default": 1, "min": 1, "max": 6},
        ],
    },
    {
        "kind": "inventory_ledger",
        "menu": "存货核算(I)",
        "title": "存货核算",
        "method": "inventory_ledger",
        "params": [],
        "note": "收发存汇总（期初 + 入库 − 出库 = 期末），含勾稽校验",
    },
    {
        "kind": "basic_kemu",
        "menu": "科目一览表(S)",
        "title": "科目设置",
        "method": "basic_data",
        "params": [],
        "fixed": {"kind": "科目"},
    },
    {
        "kind": "basic_currency",
        "menu": "币种名称定义(C)",
        "title": "币种名称定义",
        "method": "basic_data",
        "params": [],
        "fixed": {"kind": "币种"},
    },
    {
        "kind": "basic_customer",
        "menu": "客户信息(U)",
        "title": "客户信息",
        "method": "basic_data",
        "params": [],
        "fixed": {"kind": "客户"},
    },
    {
        "kind": "basic_supplier",
        "menu": "供应商信息(P)",
        "title": "供应商信息",
        "method": "basic_data",
        "params": [],
        "fixed": {"kind": "供应商"},
    },
    {
        "kind": "basic_dept",
        "menu": "部门定义(D)",
        "title": "部门定义",
        "method": "basic_data",
        "params": [],
        "fixed": {"kind": "部门"},
    },
    {
        "kind": "basic_person",
        "menu": "个人往来定义(N)",
        "title": "个人往来定义",
        "method": "basic_data",
        "params": [],
        "fixed": {"kind": "个人"},
    },
    {
        "kind": "basic_item",
        "menu": "辅助项目信息(I)",
        "title": "辅助项目信息",
        "method": "basic_data",
        "params": [],
        "fixed": {"kind": "项目"},
    },
    {
        "kind": "account_info",
        "menu": "帐套基本信息(A)",
        "title": "基本信息",
        "method": None,
        "params": [],
        "note": "原版注册字段（单位名称/会计制度/启用期间）需 BaseInf 表，本入口未包含",
    },
    {
        "kind": "periods",
        "menu": "会计期设置(P)",
        "title": "帐套基础数据",
        "method": None,
        "params": [],
        "note": "会计期由凭证日期派生；凭证笔数按分录行计",
    },
    {
        "kind": "raw_entities",
        "menu": "查看原始接口文件",
        "title": "原始数据查看",
        "method": None,
        "params": [],
        "note": "仅列已载入实体与附加表行数；原版 Raw_* 原始接口表本入口不可得",
    },
    {
        "kind": "years",
        "menu": "多年账设置",
        "title": "多年账年度",
        "method": None,
        "params": [],
        "note": "按凭证日期派生年度分布；不含原版多年库切换配置",
    },
    {
        "kind": "search_account",
        "menu": "账户搜索(S)...",
        "title": "科目搜索",
        "method": None,
        "params": [
            {"name": "q", "label": "搜索关键字（代码或名称）", "type": "text",
             "required": True, "placeholder": "如 1122 或 应收"},
        ],
    },
    {
        "kind": "plugins",
        "menu": "插件管理",
        "title": "插件管理",
        "method": None,
        "params": [],
        "note": "静态解析插件目录元信息；不导入、不执行插件代码",
    },
    {
        "kind": "balance_check",
        "menu": "借贷平衡及辅助帐检查(K)",
        "title": "试算平衡检查",
        "method": None,
        "params": [],
        "note": "末级科目（父子不双计）三段借贷平衡校验；另附一级科目口径对照与『口径差』",
    },
    {
        "kind": "recon_checklist",
        "menu": "勾稽核查清单",
        "title": "勾稽核查清单",
        "method": None,
        "params": [],
        "note": "ReconEngine 全量规则 + generate_tasks，仅列 stop/warn 失败项",
    },
    {
        "kind": "quick_report",
        "menu": "快速报表(E)",
        "title": "快速报表",
        "method": None,
        "params": [
            {"name": "level", "label": "科目级次", "type": "number",
             "required": False, "default": 1, "min": 1, "max": 6},
        ],
        "note": "科目汇总表（按级次）；余额为方向投影净额（借正贷负）",
    },
]

#: kind → 声明（供解析与目录复用）
_SPEC_BY_KIND: dict[str, dict[str, Any]] = {spec["kind"]: spec for spec in ANALYSIS_SPECS}


# --------------------------------------------------------------------------- #
# 参数解析
# --------------------------------------------------------------------------- #
def _parse_params(spec: dict[str, Any], query: dict[str, list[str]]) -> dict[str, Any]:
    """按声明解析参数：白名单之外的查询键直接拒绝，类型/范围/必填严格校验。

    未给出时使用声明的 ``default``；必填项为空抛 ``ValueError``。任何非法取值都抛
    ``ValueError``（HTTP 层映射为 400），不做"猜测式"容错，也不静默忽略拼写错误。
    """
    declared = {param["name"] for param in spec.get("params") or []}
    unknown = sorted(set(query) - declared - {"kind"})
    if unknown:
        raise ValueError(
            f"未声明的分析参数：{'、'.join(unknown)}"
            f"（{spec['kind']} 仅支持：{'、'.join(sorted(declared)) or '无'}）")
    parsed: dict[str, Any] = {}
    for param in spec.get("params") or []:
        name = param["name"]
        label = param.get("label") or name
        raw = _q(query, name)
        ptype = param.get("type", "text")

        if not raw:
            if param.get("required"):
                raise ValueError(f"缺少必填参数：{label}")
            if "default" in param:
                parsed[name] = param["default"]
            continue

        if ptype == "number":
            # 整数写法保留 int 语义（引擎的 top_n / min_count / level 为 int 参数）
            try:
                value: Any = int(raw) if _INT_RE.match(raw) else float(raw)
            except (TypeError, ValueError):
                raise ValueError(f"{label} 参数非法：{raw!r}") from None
            if isinstance(value, float) and not math.isfinite(value):
                raise ValueError(f"{label} 参数非法：{raw!r}")
            if "min" in param and float(value) < float(param["min"]):
                raise ValueError(f"{label} 不得小于 {param['min']}（收到 {value}）")
            if "max" in param and float(value) > float(param["max"]):
                raise ValueError(f"{label} 不得大于 {param['max']}（收到 {value}）")
            parsed[name] = value
        elif ptype == "date":
            try:
                parsed[name] = date.fromisoformat(raw)
            except ValueError:
                raise ValueError(f"{label} 参数非法：{raw!r}（应为 YYYY-MM-DD）") from None
        elif ptype == "select":
            options = [str(opt) for opt in (param.get("options") or [])]
            if raw not in options:
                raise ValueError(
                    f"{label} 取值非法：{raw!r}（可选：{'、'.join(options) or '无'}）")
            parsed[name] = raw
        elif ptype == "checkbox":
            parsed[name] = raw.lower() in ("1", "true", "yes", "on")
        else:  # text
            parsed[name] = raw
    return parsed


def _run_method(spec: dict[str, Any], source: str, params: dict[str, Any]) -> AnalysisResult:
    """调用 ``AuditAnalysis`` 方法（固定参数 + 界面参数按 argmap 改名）。"""
    kwargs: dict[str, Any] = dict(spec.get("fixed") or {})
    argmap: dict[str, str] = dict(spec.get("argmap") or {})
    for key, value in params.items():
        kwargs[argmap.get(key, key)] = value
    analysis = AuditAnalysis.from_ledger(_ledger(source))
    return getattr(analysis, spec["method"])(**kwargs)


# --------------------------------------------------------------------------- #
# 特殊类型（不落到 AuditAnalysis 单一方法）
# --------------------------------------------------------------------------- #
def _h_voucher_query(source: str, params: dict[str, Any]) -> AnalysisResult:
    """凭证查询方案：关键字/期间/金额区间 → ``LedgerQuery.voucher_query``。"""
    period_text = str(params.get("period") or "").strip()
    period: Optional[int] = None
    if period_text:
        try:
            period = datetime.strptime(period_text, "%Y-%m").month
        except ValueError:
            raise ValueError(
                f"期间（YYYY-MM）参数非法：{period_text!r}（应为 YYYY-MM）") from None
    query = LedgerQuery.from_ledger(_ledger(source))
    frame = query.voucher_query(
        period=period,
        summary_kw=params.get("keyword") or None,
        amount_min=params.get("amount_min"),
        amount_max=params.get("amount_max"),
        limit=MAX_ROWS,
    )
    return AnalysisResult("凭证查询方案", frame, dict(frame.attrs))


def _h_auxiliary_ledger(source: str, params: dict[str, Any]) -> AnalysisResult:
    """辅助明细帐：维度 + 可选辅助项目 → ``LedgerQuery.auxiliary_ledger``。"""
    query = LedgerQuery.from_ledger(_ledger(source))
    frame = query.auxiliary_ledger(
        params["dim"], item=params.get("item") or None, period=12)
    return AnalysisResult("辅助明细帐", frame, dict(frame.attrs))


def _h_quick_report(source: str, params: dict[str, Any]) -> AnalysisResult:
    """快速报表（科目汇总表）：按科目级次汇总。"""
    query = LedgerQuery.from_ledger(_ledger(source))
    frame = query.quick_report(params.get("level", 1), period=12)
    return AnalysisResult("快速报表", frame, dict(frame.attrs))


def _h_account_info(source: str, params: dict[str, Any]) -> AnalysisResult:
    """帐套基本信息：数据来源 + 载入时间 + 各实体行数。

    原版「帐套基本信息」的单位名称/会计制度/启用期间来自 ``BaseInf`` 表，本入口
    （紧凑 JSONL / .ecpa 分析层）不含该表，故如实说明，不臆造。
    """
    ledger = _ledger(source)
    rows: list[dict[str, Any]] = [
        {"项目": "数据来源", "值": str(getattr(ledger, "source", "") or source)},
        {"项目": "载入时间", "值": str(getattr(ledger, "loaded_at", "") or "")},
    ]
    summary = ledger.summary() if hasattr(ledger, "summary") else {}
    for key, value in (summary or {}).items():
        rows.append({"项目": f"{key} 行数", "值": int(value)})
    frame = pd.DataFrame(rows, columns=["项目", "值"])
    return AnalysisResult(
        "基本信息", frame,
        {"notes": ["原版「帐套基本信息」的注册字段（单位名称/会计制度/启用期间等）"
                   "需 BaseInf 表，本入口未包含该表"]},
    )


def _voucher_dates(ledger: Any) -> pd.Series:
    """凭证日期序列（解析失败置 NaT 并剔除）。"""
    vouchers = getattr(ledger, "vouchers", None)
    if not isinstance(vouchers, pd.DataFrame) or vouchers.empty or "Date" not in vouchers.columns:
        return pd.Series(dtype="datetime64[ns]")
    return pd.to_datetime(vouchers["Date"], errors="coerce").dropna()


def _h_periods(source: str, params: dict[str, Any]) -> AnalysisResult:
    """会计期设置：由凭证日期派生「YYYY-MM / 凭证笔数」。"""
    ledger = _ledger(source)
    dates = _voucher_dates(ledger)
    columns = ["会计期间", "凭证笔数"]
    if dates.empty:
        frame = pd.DataFrame(columns=columns)
        return AnalysisResult(
            "帐套基础数据", frame,
            {"notes": ["源表无会计期数据（凭证日期全空或账套无凭证表）"]})
    grouped = (dates.dt.strftime("%Y-%m").value_counts().sort_index()
               .rename_axis("会计期间").reset_index(name="凭证笔数"))
    frame = grouped[columns]
    return AnalysisResult(
        "帐套基础数据", frame,
        {"会计期间数": int(len(frame)),
         "notes": ["会计期由凭证日期派生（非原版会计期配置表）；凭证笔数按分录行计"]},
    )


def _h_years(source: str, params: dict[str, Any]) -> AnalysisResult:
    """多年账设置：按凭证日期派生年度分布（最早/最晚日期）。"""
    ledger = _ledger(source)
    columns = ["年度", "凭证行数", "最早日期", "最晚日期"]
    dates = _voucher_dates(ledger)
    if dates.empty:
        return AnalysisResult(
            "多年账年度", pd.DataFrame(columns=columns),
            {"notes": ["源表无凭证日期，无法派生年度分布"]})
    grouped = dates.groupby(dates.dt.year).agg(["size", "min", "max"]).reset_index()
    grouped.columns = ["年度", "凭证行数", "最早日期", "最晚日期"]
    grouped["年度"] = grouped["年度"].astype(int)
    grouped["最早日期"] = grouped["最早日期"].dt.strftime("%Y-%m-%d")
    grouped["最晚日期"] = grouped["最晚日期"].dt.strftime("%Y-%m-%d")
    return AnalysisResult(
        "多年账年度", grouped[columns],
        {"年度数": int(len(grouped)),
         "notes": ["按本账套凭证日期统计；原版多年库切换配置不在本入口"]},
    )


def _h_raw_entities(source: str, params: dict[str, Any]) -> AnalysisResult:
    """查看原始接口文件：已载入实体与附加表（extras）的行数清单。"""
    ledger = _ledger(source)
    rows: list[dict[str, Any]] = []
    summary = ledger.summary() if hasattr(ledger, "summary") else {}
    for key, value in (summary or {}).items():
        rows.append({"原始实体": str(key), "行数": int(value)})
    extras = getattr(ledger, "extras", None)
    if isinstance(extras, dict):
        for key, value in extras.items():
            try:
                count = int(len(value))
            except Exception:  # noqa: BLE001 - 非表结构按 0 行如实标注
                count = 0
            rows.append({"原始实体": f"extras.{key}", "行数": count})
    frame = pd.DataFrame(rows, columns=["原始实体", "行数"])
    return AnalysisResult(
        "原始数据查看", frame,
        {"实体数": int(len(frame)),
         "notes": ["原版 Raw_* 原始接口表在本入口不可得；此处为已载入实体与附加表行数"]},
    )


def _h_search_account(source: str, params: dict[str, Any]) -> AnalysisResult:
    """账户搜索：按科目代码/名称包含关键字（忽略大小写）过滤。"""
    ledger = _ledger(source)
    columns = ["科目代码", "科目名称", "余额方向", "科目级次", "是否叶子"]
    accounts = getattr(ledger, "accounts", None)
    keyword = str(params.get("q") or "").strip()
    if not isinstance(accounts, pd.DataFrame) or accounts.empty:
        return AnalysisResult(
            "科目搜索", pd.DataFrame(columns=columns), {"notes": ["账套无科目数据"]})

    codes = [str(code) for code in accounts["AccountCode"]]
    leaves = {code for code in codes
              if not any(other != code and other.startswith(code) for other in codes)}
    frame = pd.DataFrame({
        "科目代码": codes,
        "科目名称": accounts.get("AccountName", pd.Series([""] * len(accounts))).astype(str),
        "余额方向": accounts.get("Direction", pd.Series([""] * len(accounts))).astype(str),
    })
    frame["科目级次"] = frame["科目代码"].str.len() // 4
    frame["是否叶子"] = frame["科目代码"].isin(leaves)
    lowered = keyword.lower()
    mask = (frame["科目代码"].str.lower().str.contains(lowered, regex=False)
            | frame["科目名称"].str.lower().str.contains(lowered, regex=False))
    frame = frame[mask].reset_index(drop=True)[columns]
    return AnalysisResult(
        "科目搜索", frame,
        {"关键字": keyword, "命中科目数": int(len(frame)),
         "notes": [] if len(frame) else [f"未匹配到科目：{keyword}"]},
    )


def _plugin_rows() -> list[dict[str, Any]]:
    """插件目录的静态清单行（不导入、不执行插件代码）。"""
    from workbench import plugin_mgr

    rows: list[dict[str, Any]] = []
    for info in plugin_mgr.discover():
        rows.append({
            "名称": info.name or info.slug,
            "版本": info.version or "-",
            "说明": info.description or "-",
            "作者": info.author or "-",
            "注册入口": "有" if info.has_register else "无",
            "运行入口": "有" if info.has_run else "无",
            "文件": info.path.name,
            "状态": f"解析失败：{info.error}" if info.error else "可用",
        })
    return rows


#: 插件清单列（目录端点与分析端点共用）
_PLUGIN_COLUMNS = ["名称", "版本", "说明", "作者", "注册入口", "运行入口", "文件", "状态"]


def _plugin_payload() -> tuple[list[dict[str, Any]], list[str]]:
    """静态插件清单 ``(rows, notes)``——一次扫描，两处端点共用。"""
    from workbench import plugin_mgr

    rows = _plugin_rows()
    notes = ["插件清单为静态解析（ast），不导入、不执行插件代码"]
    failed = [row["名称"] for row in rows if row["状态"] != "可用"]
    if failed:
        notes.append(f"解析失败插件：{'、'.join(failed)}")
    if not rows:
        notes.append(f"插件目录不存在或为空：{plugin_mgr.PLUGIN_DIR}")
    return rows, notes


def _h_plugins(source: str, params: dict[str, Any]) -> AnalysisResult:
    """插件管理：静态解析插件目录（不执行插件）。"""
    rows, notes = _plugin_payload()
    frame = pd.DataFrame(rows, columns=_PLUGIN_COLUMNS)
    return AnalysisResult("插件管理", frame, {"插件数": len(rows), "notes": notes})


def _h_balance_check(source: str, params: dict[str, Any]) -> AnalysisResult:
    """借贷平衡及辅助帐检查：试算平衡三段校验结果。"""
    from workbench.engine import tb_report

    ledger = _ledger(source)
    check = tb_report.build_trial_balance_check(ledger)
    frame = pd.DataFrame([{"项目": str(k), "值": v} for k, v in check.items()],
                         columns=["项目", "值"])
    balanced = bool(check.get("balanced"))
    caliber_hint = str(check.get("口径提示") or "")
    notes = [f"结论：{'期初/本期发生/期末三段借贷平衡' if balanced else '存在借贷不平，需查明'}",
             "口径：末级科目（父子不双计，仅统计有余额行的科目）"]
    if caliber_hint:
        notes.append(caliber_hint)
    return AnalysisResult(
        "试算平衡检查", frame,
        {"check": check, "balanced": balanced, "notes": notes},
    )


def _h_recon_checklist(source: str, params: dict[str, Any]) -> AnalysisResult:
    """勾稽核查清单：ReconEngine 全量规则 → 待核查任务。"""
    from workbench.engine.workpaper_report import build_recon_checklist

    ledger = _ledger(source)
    frame = build_recon_checklist(ledger)
    notes = [str(item) for item in (frame.attrs.get("notes") or [])]
    coverage = dict(frame.attrs.get("coverage") or {})
    if frame.empty and not notes:
        if coverage:
            notes = ["空清单仅表示无 stop/warn 跟进任务；通过/失败/跳过/错误以 coverage 为准，不能表述为全部规则通过"]
        else:
            notes = ["未发现需跟进的勾稽异常（或账套未含勾稽规则资产）"]
    attrs: dict[str, Any] = {"notes": notes}
    if coverage:
        attrs["coverage"] = coverage
        attrs["空清单含义"] = "仅表示无 stop/warn 跟进任务；不代表全部规则通过"
        attrs["规则总数"] = coverage.get("total", 0)
        attrs["已执行"] = coverage.get("executed", 0)
        attrs["通过"] = coverage.get("passed", 0)
        attrs["失败"] = coverage.get("failed", 0)
        attrs["跳过"] = coverage.get("skipped", 0)
        attrs["不适用"] = coverage.get("not_applicable", 0)
        attrs["错误"] = coverage.get("error", 0)
    return AnalysisResult("勾稽核查清单", frame, attrs)


#: 特殊类型 → 处理函数
_SPECIAL = {
    "voucher_query": _h_voucher_query,
    "auxiliary_ledger": _h_auxiliary_ledger,
    "quick_report": _h_quick_report,
    "account_info": _h_account_info,
    "periods": _h_periods,
    "raw_entities": _h_raw_entities,
    "years": _h_years,
    "search_account": _h_search_account,
    "plugins": _h_plugins,
    "balance_check": _h_balance_check,
    "recon_checklist": _h_recon_checklist,
}


# --------------------------------------------------------------------------- #
# 结果规整
# --------------------------------------------------------------------------- #
def _notes_of(attrs: dict[str, Any]) -> list[str]:
    """把 ``notes``（或查询引擎的 ``reasons``）规整为字符串列表。"""
    raw = attrs.get("notes")
    if raw is None:
        raw = attrs.get("reasons")
    if raw is None:
        return []
    if isinstance(raw, (list, tuple, set)):
        return [str(item) for item in raw]
    return [str(raw)]


# --------------------------------------------------------------------------- #
# 端点
# --------------------------------------------------------------------------- #
def ep_analysis_catalog() -> dict[str, Any]:
    """分析菜单目录：可用的 kind/菜单/参数声明 + 诚实的「不可用」清单。"""
    items = [
        {
            "kind": spec["kind"],
            "menu": spec["menu"],
            "title": spec["title"],
            "params": [dict(param) for param in (spec.get("params") or [])],
            "note": spec.get("note", ""),
        }
        for spec in ANALYSIS_SPECS
    ]
    return {
        "total": len(items),
        "items": items,
        "unavailable": [dict(item) for item in UNAVAILABLE],
    }


def ep_analysis(source: str, query: dict[str, list[str]]) -> dict[str, Any]:
    """按 ``kind`` 调用既有引擎能力，返回统一的只读结果结构。

    - 未知/缺失 kind → ``ValueError("未知的分析类型：...")``；
    - 只解析声明过的参数，类型/范围/必填严格校验；
    - 引擎的 ``AnalysisError`` / ``QueryError`` 统一转 ``ValueError``（HTTP 400）；
    - 空结果必须带 ``empty_reason``，绝不编造数据。
    """
    kind = _q(query, "kind")
    spec = _SPEC_BY_KIND.get(kind)
    if spec is None:
        raise ValueError(f"未知的分析类型：{kind or '（空）'}")

    params = _parse_params(spec, query)
    try:
        if spec.get("method"):
            result = _run_method(spec, source, params)
        else:
            handler = _SPECIAL.get(kind)
            if handler is None:  # pragma: no cover - 声明与处理表不一致时显式失败
                raise ValueError(f"分析类型未实现处理函数：{kind}")
            result = handler(source, params)
    except (AnalysisError, QueryError) as exc:
        raise ValueError(str(exc)) from exc

    frame = result.frame if isinstance(result.frame, pd.DataFrame) else pd.DataFrame()
    # 分析引擎把口径说明放在 AnalysisResult.attrs，查询引擎放在 DataFrame.attrs；
    # 两者合并，DataFrame.attrs 优先（更贴近具体表的取数口径）。
    merged: dict[str, Any] = dict(result.attrs or {})
    merged.update(dict(frame.attrs or {}))

    # 缺省 total 取实际行数；声明了 total_key 的分析（如凭证汇总的「凭证数」）
    # 以截断前的真实计数为准，避免把 top_n 展示上限误报成总数。
    total = int(len(frame))
    total_key = spec.get("total_key")
    if total_key and merged.get(total_key) is not None:
        try:
            total = int(merged[total_key])
        except (TypeError, ValueError):
            total = int(len(frame))
    # 注意：api._jsonable 对 DataFrame 自带 2000 行截断，故先按本模块上限取记录再规整
    rows = _jsonable(frame.head(MAX_ROWS).to_dict(orient="records")) if len(frame) else []

    notes = _notes_of(merged)
    attrs = _jsonable({key: value for key, value in merged.items() if key != "notes"})

    returned = len(rows)
    return {
        "kind": kind,
        "menu": spec["menu"],
        "title": spec["title"],
        "name": result.name,
        "method": spec.get("method"),
        "columns": [str(column) for column in frame.columns],
        "rows": rows,
        "total": total,
        "returned": returned,
        "truncated": total > returned,
        "attrs": attrs,
        "notes": notes,
        "empty_reason": "" if rows else ("；".join(notes) or "引擎未返回数据（源账套无该维度）"),
        "snapshot": {
            "source": source,
            "generated_at": datetime.now().isoformat(timespec="seconds"),
            "cached": False,
        },
    }


def ep_plugins() -> dict[str, Any]:
    """插件清单（只读）：静态解析插件目录，不导入、不执行插件代码。"""
    rows, notes = _plugin_payload()
    return {
        "total": len(rows),
        "rows": rows,
        "columns": list(_PLUGIN_COLUMNS),
        "notes": notes,
    }
