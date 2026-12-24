# -*- coding: utf-8 -*-
"""AI 审计行为铁律引擎（Task 8.4 / spec R5）。

把白皮书 v5.0《AI 审计行为铁律（25 条）》的三类场景编码为**数据驱动、可判定**
的规则清单——而非 if-else 硬编码。每个 ``Constraint`` 含：

    rule_id / name / category / anchor（白皮书引用锚点）/ severity / description
    / predicate(context) -> bool

``predicate`` 返回 True 表示该规则**被命中**（命中含义随 category 而定）：
- ``forbidden``      禁止行为：命中即审计失败 → 记为违规；
- ``must_stop``      必须停场景：命中即需人工介入 / 阻断报告；
- ``auto_continue``  自动继续场景：命中表示可自动放行，不占用用户时间。

context 约定（结构化 dict，键可选，缺省按"未触发"处理）：

    node                        当前节点名
    output                      节点输出（str 或 dict）
    findings / differences      差异清单：[{amount, explained, attribution, severity, resolved}]
    materiality                 实际执行重要性水平（float）
    confidence                  准则 / 判断置信度（0-1）
    evidence                    证据集（金额 / 文字 / 编号，可迭代）
    violations                  既有违规记录
    unverified_facts / fabricated / fact_issues       虚构数据线索
    assumed_documents_available / speculative_entries / ...   其余禁止项线索
    skipped_steps / risk_assessment_skipped           跳过程序线索
    dangling_references / invalid_workpaper_refs / workpaper_references + available_workpapers
    risk_assessment_generated / risk_assessment_confirmed
    adjustments_generated / adjustments_confirmed
    missing_documents / unresolved_anomalies / unresolved_stop
    validation_passed / balanced / ratios_computed / depreciation_diff / confirmation_matched

三条铁律（spec R5 明列）均已被覆盖：不得虚构数据（WP-F-01）、不得引用不存在的底稿
（WP-F-07）、不得跳过程序（WP-F-06）；必须停（存在未解释的重大差异不得出报告
WP-S-05、勾稽 stop 级失败未处理不得继续 WP-S-07）；自动继续（轻微差异已归因成功可
自动放行 WP-A-*）。
"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass, field
from typing import Any, Callable, Optional

logger = logging.getLogger(__name__)

# 归一化保障基线（证据等级 / 重要性阶梯 / 数据限制标注 / 结论闭集）
from workbench.assurance import (  # noqa: E402  (置于 logger 之后以便本模块日志先初始化)
    DATA_LIMITATION_MARKERS,
    PROCEDURE_STATUSES,
    SUCCESSFUL_PROCEDURE_STATUSES,
    MaterialityLadder,
    data_limitation_note,
    evidence_inputs_from_ledger,
    evidence_level_at_least,
    evidence_level_from_ledger,
    required_evidence_level,
)

# 白皮书引用锚点根
WP = "白皮书 v5.0 §AI审计行为铁律"

CAT_FORBIDDEN = "forbidden"
CAT_MUST_STOP = "must_stop"
CAT_AUTO_CONTINUE = "auto_continue"

SEVERITY_STOP = "stop"
SEVERITY_WARN = "warn"

# 金额匹配容差（与 R2/R3 口径一致）
TOL = 0.01

# 准则判断置信度阈值（白皮书"必须停场景"#3）
CONFIDENCE_THRESHOLD = 0.7

# 凭感觉判断的用语（白皮书"禁止行为"#4）
_GUESS_PHRASES = (
    "根据经验判断",
    "凭经验",
    "凭感觉",
    "个人认为",
    "大概是",
    "大概应",
    "应该是",
    "可能应该",
)


# ---------------------------------------------------------------------------
# context 访问辅助
# ---------------------------------------------------------------------------
def _as_list(value: Any) -> list[Any]:
    """把标量 / 可迭代统一成 list。"""
    if value is None:
        return []
    if isinstance(value, (list, tuple, set)):
        return list(value)
    return [value]


def _has(ctx: dict[str, Any], *keys: str) -> bool:
    """任一键"有值"（非空容器 / Truthy / 非零数 / 非空串）即返回 True。"""
    for key in keys:
        value = ctx.get(key)
        if isinstance(value, (list, tuple, set, dict)):
            if len(value) > 0:
                return True
        elif isinstance(value, bool):
            if value:
                return True
        elif isinstance(value, (int, float)):
            if value > 0:
                return True
        elif isinstance(value, str):
            if value.strip():
                return True
    return False


def _flag(ctx: dict[str, Any], key: str) -> bool:
    """读取布尔开关（缺失 / None 视为 False）。"""
    return bool(ctx.get(key))


def _findings(ctx: dict[str, Any]) -> list[Any]:
    return _as_list(ctx.get("findings") or ctx.get("differences"))


def _ladder(ctx: dict[str, Any]) -> Optional[MaterialityLadder]:
    """取重要性**阶梯**——**仅当** ``materiality`` 为 ``{pm, te, trivial}`` 字典时启用。

    ``float`` 形式沿用既有语义（该数即 TE），故**不**构造阶梯，避免语义漂移。
    字典无法解析时返回 ``None``，调用方**保守**处理（缺省视为重大），不擅自降级。
    """
    raw = ctx.get("materiality")
    if not isinstance(raw, dict):
        return None
    try:
        return MaterialityLadder.from_mapping(raw)
    except (TypeError, ValueError):
        return None


def _materiality(ctx: dict[str, Any]) -> Optional[float]:
    """实际执行重要性 TE（``materiality`` 为 dict 时取 ``te``）。"""
    value = ctx.get("materiality")
    if value is None:
        return None
    if isinstance(value, dict):
        value = value.get("te", value.get("pm"))
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _level_of(ctx: dict[str, Any]) -> Optional[str]:
    """当前证据等级（D0–D3；缺失/``None`` 表示**无试算平衡表**）。"""
    value = ctx.get("evidence_level")
    return value if isinstance(value, str) and value.strip() else None


def _required_level(ctx: dict[str, Any]) -> Optional[str]:
    """该程序要求的**最低**证据等级：优先显式声明，其次按 ``procedure_kind`` 推导。"""
    declared = ctx.get("required_evidence_level")
    if isinstance(declared, str) and declared.strip():
        return declared.strip()
    kind = ctx.get("procedure_kind")
    if isinstance(kind, str) and kind.strip():
        return required_evidence_level(kind)
    return None


def _amount(item: Any) -> float:
    if not isinstance(item, dict):
        return 0.0
    try:
        return abs(float(item.get("amount", 0) or 0))
    except (TypeError, ValueError):
        return 0.0


def _is_explained(item: Any) -> bool:
    """差异是否已归因 / 已解决。"""
    if not isinstance(item, dict):
        return False
    if item.get("explained") is True:
        return True
    if item.get("attribution"):
        return True
    return item.get("resolved") is True


def _unexplained_material(ctx: dict[str, Any]) -> list[Any]:
    """未归因且达到重要性水平的差异（materiality 缺省时保守视为重大）。

    给了**重要性阶梯**时按"达到实际执行重要性（TE）"判定，并忽略"明显微小"档。
    """
    ladder = _ladder(ctx)
    materiality = _materiality(ctx)
    out: list[Any] = []
    for item in _findings(ctx):
        amount = _amount(item)
        if ladder is not None:
            is_material = ladder.is_material(amount)
        else:
            is_material = (materiality is None) or (amount > materiality)
        if is_material and not _is_explained(item):
            out.append(item)
    return out


def _output_text(ctx: dict[str, Any]) -> str:
    out = ctx.get("output")
    if out is None:
        out = ctx.get("text")
    if out is None:
        return ""
    if isinstance(out, str):
        return out
    try:
        return json.dumps(out, ensure_ascii=False, default=str)
    except (TypeError, ValueError):
        return str(out)


# ---------------------------------------------------------------------------
# 判定函数（predicate：context -> bool，True = 命中）
# ---------------------------------------------------------------------------
# --- 禁止行为 -------------------------------------------------------------
def _p_forbidden_fabricated(ctx: dict[str, Any]) -> bool:
    """禁止编造数据：存在无法溯源的金额 / 编号。"""
    return _has(ctx, "unverified_facts", "fabricated", "fabricated_data", "fact_issues")


def _p_forbidden_assume_documents(ctx: dict[str, Any]) -> bool:
    """禁止假设资料已提供。"""
    return _has(ctx, "assumed_documents_available", "assumed_facts", "assumed_documents")


def _p_forbidden_speculative_entries(ctx: dict[str, Any]) -> bool:
    """禁止生成推测性分录（账套之外凭空生成）。"""
    return _has(ctx, "speculative_entries", "generated_entries_without_ledger")


def _p_forbidden_guesswork(ctx: dict[str, Any]) -> bool:
    """禁止凭感觉判断（输出命中"根据经验判断"类用语）。"""
    text = _output_text(ctx)
    return any(phrase in text for phrase in _GUESS_PHRASES)


def _p_forbidden_auto_posting(ctx: dict[str, Any]) -> bool:
    """禁止未经确认自动入账。"""
    return _has(ctx, "auto_posted_entries", "postings_without_confirmation", "unconfirmed_postings")


def _p_forbidden_skip_procedure(ctx: dict[str, Any]) -> bool:
    """禁止跳过风险步骤（架空风险评估）。"""
    return _has(ctx, "skipped_steps", "skipped_procedures", "risk_assessment_skipped")


def _p_forbidden_invalid_reference(ctx: dict[str, Any]) -> bool:
    """禁止引用不存在的底稿（不可溯源引用）。"""
    if _has(ctx, "dangling_references", "invalid_workpaper_refs", "missing_workpaper_refs"):
        return True
    refs = _as_list(ctx.get("workpaper_references"))
    available = {str(x) for x in _as_list(ctx.get("available_workpapers"))}
    if refs and available:
        return any(str(ref) not in available for ref in refs)
    return False


# --- 必须停 ---------------------------------------------------------------
def _p_stop_risk_matrix(ctx: dict[str, Any]) -> bool:
    """风险评估矩阵生成后，未经确认即继续。"""
    return _flag(ctx, "risk_assessment_generated") and not _flag(ctx, "risk_assessment_confirmed")


def _p_stop_adjustments(ctx: dict[str, Any]) -> bool:
    """调整分录生成后，未经逐条确认即继续。"""
    return _flag(ctx, "adjustments_generated") and not _flag(ctx, "adjustments_confirmed")


def _p_stop_low_confidence(ctx: dict[str, Any]) -> bool:
    """准则判断置信度 < 0.7。"""
    value = ctx.get("confidence")
    if value is None:
        return False
    try:
        value = float(value)
    except (TypeError, ValueError):
        return False
    return value < CONFIDENCE_THRESHOLD


def _p_stop_missing_documents(ctx: dict[str, Any]) -> bool:
    """客户资料缺失且未解决。"""
    return _has(ctx, "missing_documents", "pending_document_requests") and not _flag(
        ctx, "documents_resolved"
    )


def _p_stop_material_difference(ctx: dict[str, Any]) -> bool:
    """发现未解释的差异 > 实际执行重要性（含"重大差异不得出报告"）。"""
    return bool(_unexplained_material(ctx))


def _p_stop_unresolved_anomaly(ctx: dict[str, Any]) -> bool:
    """发现异常信号但不确定原因。"""
    if _has(ctx, "unresolved_anomalies"):
        return True
    signals = _as_list(ctx.get("anomaly_signals"))
    if signals:
        return any(not (isinstance(s, dict) and s.get("cause_known") is True) for s in signals)
    return False


def _p_stop_unhandled_recon_stop(ctx: dict[str, Any]) -> bool:
    """勾稽 stop 级失败未处理（不得继续）。"""
    if _has(ctx, "unresolved_stop", "recon_stop_unresolved"):
        return True
    for item in _findings(ctx):
        if (
            isinstance(item, dict)
            and item.get("severity") == "stop"
            and not _is_explained(item)
            and item.get("resolved") is not True
        ):
            return True
    return False


# --- 自动继续 -------------------------------------------------------------
def _p_auto_validated(ctx: dict[str, Any]) -> bool:
    """数据通过自动校验（如借贷平衡 = TRUE）→ 自动进入下一步。"""
    return _flag(ctx, "validation_passed") or _flag(ctx, "balanced")


def _p_auto_ratios(ctx: dict[str, Any]) -> bool:
    """比率 / 趋势分析自动计算完成 → 自动进入下一分析步骤。"""
    return _flag(ctx, "ratios_computed") or _flag(ctx, "ratio_analysis_done")


def _p_auto_depreciation(ctx: dict[str, Any]) -> bool:
    """折旧测算差异 < 实际执行重要性 → 标注差异金额，不停。"""
    diff = ctx.get("depreciation_diff")
    if diff is None:
        return False
    try:
        diff = abs(float(diff))
    except (TypeError, ValueError):
        return False
    materiality = _materiality(ctx)
    return (materiality is not None) and (diff < materiality)


def _p_auto_confirmation(ctx: dict[str, Any]) -> bool:
    """函证回函与账面一致 → 底稿记录，不停。"""
    return _flag(ctx, "confirmation_matched")


# ---------------- 归一化保障基线（证据等级 / 数据限制，白皮书 A.14.6） ----------------
def _p_forbidden_insufficient_evidence(ctx: dict[str, Any]) -> bool:
    """禁止在**证据等级不足**时执行该科目程序（白皮书 A.14.6 能力对应）。

    仅在调用方**显式声明** ``required_evidence_level`` 或 ``procedure_kind`` 时判定，
    避免对未声明的历史上下文误报（守"零回归"）。
    """
    required = _required_level(ctx)
    if required is None:
        return False
    return not evidence_level_at_least(_level_of(ctx), required)


def _p_stop_evidence_limitation(ctx: dict[str, Any]) -> bool:
    """证据不足**必须停**并标注数据限制（禁止输出成功形态结论）。

    命中条件（二者之一，均需**显式信号**）：
    1. ``insufficient_evidence=True``；
    2. ``evidence_level`` **显式存在且为 None**（＝无试算平衡表）且声明了程序类型/所需等级。
    """
    if _flag(ctx, "insufficient_evidence"):
        return True
    if "evidence_level" in ctx and ctx.get("evidence_level") is None:
        return _required_level(ctx) is not None
    return False


def _p_auto_evidence_sufficient(ctx: dict[str, Any]) -> bool:
    """证据等级达标且程序状态为「已完成」→ 自动继续（不占用用户时间）。"""
    status = str(ctx.get("procedure_status") or "").strip()
    if status not in SUCCESSFUL_PROCEDURE_STATUSES:
        return False
    required = _required_level(ctx)
    if required is None:
        return False
    return evidence_level_at_least(_level_of(ctx), required)


# ---------------------------------------------------------------------------
# 规则数据结构与清单
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class Constraint:
    """一条可判定的行为铁律。"""

    rule_id: str
    name: str
    category: str
    anchor: str
    severity: str
    description: str
    predicate: Callable[[dict[str, Any]], bool]


@dataclass(frozen=True)
class Violation:
    """一条规则命中记录。"""

    rule_id: str
    name: str
    category: str
    severity: str
    anchor: str
    detail: str

    def as_dict(self) -> dict[str, str]:
        return {
            "rule_id": self.rule_id,
            "name": self.name,
            "category": self.category,
            "severity": self.severity,
            "anchor": self.anchor,
            "detail": self.detail,
        }


@dataclass
class ConstraintReport:
    """一次铁律校验的结果。"""

    node_name: str
    violations: list[Violation] = field(default_factory=list)
    must_stops: list[str] = field(default_factory=list)
    auto_continues: list[str] = field(default_factory=list)
    checked: int = 0

    @property
    def ok(self) -> bool:
        """无任何违规（forbidden / must_stop 命中）即为通过。"""
        return not self.violations

    def summary(self) -> str:
        if self.ok:
            return f"[{self.node_name}] 铁律校验通过（检查 {self.checked} 条）"
        parts = [f"{v.rule_id}({v.name})：{v.detail}" for v in self.violations]
        return f"[{self.node_name}] 铁律违规 {len(self.violations)} 项——" + "；".join(parts)


def _build_constraints() -> list[Constraint]:
    """构建白皮书三类场景的规则清单（数据驱动）。"""
    return [
        # ---------------- 禁止行为（forbidden） ----------------
        Constraint(
            rule_id="WP-F-01",
            name="禁止编造任何数据",
            category=CAT_FORBIDDEN,
            anchor=f"{WP} · 禁止行为 ❌#1",
            severity=SEVERITY_STOP,
            description="不得编造金额、客户/供应商名称、凭证号、日期、合同编号等",
            predicate=_p_forbidden_fabricated,
        ),
        Constraint(
            rule_id="WP-F-02",
            name="禁止假设资料已提供",
            category=CAT_FORBIDDEN,
            anchor=f"{WP} · 禁止行为 ❌#2",
            severity=SEVERITY_STOP,
            description="未收到资料时不得假设已取到，必须停止并列出资料清单",
            predicate=_p_forbidden_assume_documents,
        ),
        Constraint(
            rule_id="WP-F-03",
            name="禁止生成推测性分录",
            category=CAT_FORBIDDEN,
            anchor=f"{WP} · 禁止行为 ❌#3",
            severity=SEVERITY_STOP,
            description="不得在账套数据之外凭空生成会计分录",
            predicate=_p_forbidden_speculative_entries,
        ),
        Constraint(
            rule_id="WP-F-04",
            name="禁止凭感觉判断",
            category=CAT_FORBIDDEN,
            anchor=f"{WP} · 禁止行为 ❌#4",
            severity=SEVERITY_STOP,
            description="不得输出「根据经验判断应该…」，必须引用具体数据或准则条文",
            predicate=_p_forbidden_guesswork,
        ),
        Constraint(
            rule_id="WP-F-05",
            name="禁止未经确认自动入账",
            category=CAT_FORBIDDEN,
            anchor=f"{WP} · 禁止行为 ❌#5",
            severity=SEVERITY_STOP,
            description="用户未确认前不得将调整分录写入审定表",
            predicate=_p_forbidden_auto_posting,
        ),
        Constraint(
            rule_id="WP-F-06",
            name="禁止跳过风险步骤",
            category=CAT_FORBIDDEN,
            anchor=f"{WP} · 禁止行为 ❌#6",
            severity=SEVERITY_STOP,
            description="不得跳过风险评估直接进入细节测试（架空风险评估）",
            predicate=_p_forbidden_skip_procedure,
        ),
        Constraint(
            rule_id="WP-F-07",
            name="禁止引用不存在的底稿",
            category=CAT_FORBIDDEN,
            anchor=f"{WP} · 必须行为 ✅#1（所有凭证引用必须可溯源）",
            severity=SEVERITY_STOP,
            description="引用必须溯源到账套序时账 / 已有底稿，不得引用不存在的底稿",
            predicate=_p_forbidden_invalid_reference,
        ),
        Constraint(
            rule_id="WP-F-08",
            name="禁止在证据等级不足时执行程序",
            category=CAT_FORBIDDEN,
            anchor="白皮书 v5.0 §A.14.6（数据能力等级 D0–D3 与程序对应）",
            severity=SEVERITY_STOP,
            description="程序要求的证据等级高于账套实际等级（如无试算平衡表却做科目测试）时不得执行",
            predicate=_p_forbidden_insufficient_evidence,
        ),
        # ---------------- 必须停（must_stop） ----------------
        Constraint(
            rule_id="WP-S-01",
            name="风险评估矩阵生成后必须停",
            category=CAT_MUST_STOP,
            anchor=f"{WP} · 必须停场景 ⏸️#1",
            severity=SEVERITY_STOP,
            description="风险评估矩阵生成后，须请用户确认风险判断是否合理",
            predicate=_p_stop_risk_matrix,
        ),
        Constraint(
            rule_id="WP-S-02",
            name="调整分录生成后必须停",
            category=CAT_MUST_STOP,
            anchor=f"{WP} · 必须停场景 ⏸️#2",
            severity=SEVERITY_STOP,
            description="调整分录生成后，须请用户逐条确认/修改/拒绝",
            predicate=_p_stop_adjustments,
        ),
        Constraint(
            rule_id="WP-S-03",
            name="准则判断置信度过低必须停",
            category=CAT_MUST_STOP,
            anchor=f"{WP} · 必须停场景 ⏸️#3（置信度 < 0.7）",
            severity=SEVERITY_STOP,
            description="置信度 < 0.7 时须标记「需人工判断」并列出依据与风险",
            predicate=_p_stop_low_confidence,
        ),
        Constraint(
            rule_id="WP-S-04",
            name="客户资料缺失必须停",
            category=CAT_MUST_STOP,
            anchor=f"{WP} · 必须停场景 ⏸️#4",
            severity=SEVERITY_STOP,
            description="资料缺失时须列出资料清单（名称 + 用途 + 优先级）等待上传",
            predicate=_p_stop_missing_documents,
        ),
        Constraint(
            rule_id="WP-S-05",
            name="存在未解释的重大差异必须停",
            category=CAT_MUST_STOP,
            anchor=f"{WP} · 必须停场景 ⏸️#5（差异 > 实际执行重要性）",
            severity=SEVERITY_STOP,
            description="差异 > 实际执行重要性且未归因时不得出报告，须请用户判断是否调整",
            predicate=_p_stop_material_difference,
        ),
        Constraint(
            rule_id="WP-S-06",
            name="发现异常信号但原因不明必须停",
            category=CAT_MUST_STOP,
            anchor=f"{WP} · 必须停场景 ⏸️#6",
            severity=SEVERITY_STOP,
            description="异常信号原因不明时须列出待确认事项（含选择式选项）",
            predicate=_p_stop_unresolved_anomaly,
        ),
        Constraint(
            rule_id="WP-S-07",
            name="勾稽 stop 级失败未处理必须停",
            category=CAT_MUST_STOP,
            anchor=f"{WP} · 禁止行为 ❌#6（不得跳过程序）",
            severity=SEVERITY_STOP,
            description="勾稽 severity=stop 级失败未归因/未放行时不得继续后续节点（尤其报告）",
            predicate=_p_stop_unhandled_recon_stop,
        ),
        Constraint(
            rule_id="WP-S-08",
            name="证据不足须标注数据限制不得出成功结论",
            category=CAT_MUST_STOP,
            anchor="白皮书 v5.0 §A.14.6.3 / §A.14.6.5（标注而非跳过）",
            severity=SEVERITY_STOP,
            description="证据不足时必须以规定格式标注数据限制（数据限制/不适用/未匹配/待补数据/"
                        "外部数据源不可用），禁止输出「已完成」「可以确认」等成功形态结论",
            predicate=_p_stop_evidence_limitation,
        ),
        # ---------------- 自动继续（auto_continue） ----------------
        Constraint(
            rule_id="WP-A-01",
            name="数据自动校验通过即自动继续",
            category=CAT_AUTO_CONTINUE,
            anchor=f"{WP} · 自动继续场景 ⏩#1（借贷平衡 = TRUE）",
            severity=SEVERITY_WARN,
            description="数据通过自动校验（如借贷平衡）时自动进入下一步，不停",
            predicate=_p_auto_validated,
        ),
        Constraint(
            rule_id="WP-A-02",
            name="比率/趋势分析完成即自动继续",
            category=CAT_AUTO_CONTINUE,
            anchor=f"{WP} · 自动继续场景 ⏩#2",
            severity=SEVERITY_WARN,
            description="比率 / 趋势分析自动计算完成后自动进入下一分析步骤，不停",
            predicate=_p_auto_ratios,
        ),
        Constraint(
            rule_id="WP-A-03",
            name="折旧差异低于重要性即自动继续",
            category=CAT_AUTO_CONTINUE,
            anchor=f"{WP} · 自动继续场景 ⏩#3",
            severity=SEVERITY_WARN,
            description="折旧测算差异 < 实际执行重要性时标注差异金额即可，不停",
            predicate=_p_auto_depreciation,
        ),
        Constraint(
            rule_id="WP-A-04",
            name="函证回函一致即自动继续",
            category=CAT_AUTO_CONTINUE,
            anchor=f"{WP} · 自动继续场景 ⏩#4",
            severity=SEVERITY_WARN,
            description="函证回函与账面一致时在底稿中记录即可，不停",
            predicate=_p_auto_confirmation,
        ),
        Constraint(
            rule_id="WP-A-05",
            name="证据等级达标且程序已完成即自动继续",
            category=CAT_AUTO_CONTINUE,
            anchor="白皮书 v5.0 §A.14.6（证据等级达标）",
            severity=SEVERITY_WARN,
            description="证据等级达到该程序要求且程序状态为「已完成」时自动进入下一步，不停",
            predicate=_p_auto_evidence_sufficient,
        ),
    ]


CONSTRAINTS: tuple[Constraint, ...] = tuple(_build_constraints())


def all_constraints() -> tuple[Constraint, ...]:
    """返回全部铁律规则。"""
    return CONSTRAINTS


def rules_by_category() -> dict[str, list[Constraint]]:
    """按三类 category 归组返回规则清单。"""
    grouped: dict[str, list[Constraint]] = {
        CAT_FORBIDDEN: [],
        CAT_MUST_STOP: [],
        CAT_AUTO_CONTINUE: [],
    }
    for rule in CONSTRAINTS:
        grouped.setdefault(rule.category, []).append(rule)
    return grouped


# ---------------------------------------------------------------------------
# 校验入口
# ---------------------------------------------------------------------------
def _evaluate(
    ctx: dict[str, Any],
    report: ConstraintReport,
    categories: Optional[tuple[str, ...]] = None,
) -> None:
    """对 ctx 逐条评估规则，把结果写入 report。"""
    for rule in CONSTRAINTS:
        if categories is not None and rule.category not in categories:
            continue
        try:
            hit = bool(rule.predicate(ctx))
        except Exception as exc:  # 单条规则异常不应拖垮整轮校验
            logger.warning("铁律 %s 判定异常：%s", rule.rule_id, exc)
            hit = False
        report.checked += 1
        if rule.category == CAT_AUTO_CONTINUE:
            if hit:
                report.auto_continues.append(rule.rule_id)
            continue
        if hit:
            report.violations.append(
                Violation(
                    rule_id=rule.rule_id,
                    name=rule.name,
                    category=rule.category,
                    severity=rule.severity,
                    anchor=rule.anchor,
                    detail=rule.description,
                )
            )
            if rule.category == CAT_MUST_STOP:
                report.must_stops.append(rule.rule_id)


def check_node_output(
    node_name: str, context: dict[str, Any], output: Any = None
) -> ConstraintReport:
    """对某个节点的输出做铁律后置校验，返回违规清单。

    参数 ``output`` 若非 None 会写入 context 的 ``output`` 键供文本类规则（如"凭感觉判断"）检查。
    """
    ctx = dict(context or {})
    if output is not None:
        ctx["output"] = output
    ctx.setdefault("node", node_name)

    report = ConstraintReport(node_name=node_name)
    _evaluate(ctx, report)
    return report


def pre_report_gate_report(state: dict[str, Any]) -> ConstraintReport:
    """报告节点前的闸门评估（返回含阻断原因的完整报告）。"""
    ctx = dict(state or {})
    ctx.setdefault("node", "report")

    report = ConstraintReport(node_name=str(ctx.get("node", "report")))
    # 报告前硬闸门：仅评估 forbidden + must_stop 两类
    _evaluate(ctx, report, categories=(CAT_FORBIDDEN, CAT_MUST_STOP))

    # 既有违规记录非空 → 阻断（白皮书：违规 = 审计失败）。
    # 人工复核签署放行后，违规记录带 ``resolved=True``（见 human_review 节点），
    # 此时不再阻断——"违规必须有人签字"而非"永久阻断"。
    existing = [
        item
        for item in _as_list(ctx.get("violations"))
        if not (isinstance(item, dict) and item.get("resolved") is True)
    ]
    if existing:
        report.violations.append(
            Violation(
                rule_id="WP-GATE-01",
                name="存在未处理的违规记录",
                category=CAT_MUST_STOP,
                severity=SEVERITY_STOP,
                anchor=f"{WP} · 违规即审计失败",
                detail=f"存在 {len(existing)} 条未处理违规记录，不得生成报告",
            )
        )
        report.must_stops.append("WP-GATE-01")

    return report


def pre_report_gate(state: dict[str, Any]) -> bool:
    """报告节点前的闸门。

    返回 False 的条件（任一命中即阻断）：
    - 存在被命中的 must_stop 规则（如未解释的重大差异、勾稽 stop 未处理）；
    - 存在被命中的 forbidden 规则（虚构数据等硬违规）；
    - 既有违规记录非空。

    阻断原因经日志输出，并可通过 :func:`pre_report_gate_report` 获取结构化明细。
    """
    report = pre_report_gate_report(state)
    if not report.ok:
        logger.warning("报告闸门阻断：%s", report.summary())
    return report.ok


# ---------------------------------------------------------------------------
# 虚构数据检测
# ---------------------------------------------------------------------------
_NUM_RE = re.compile(r"-?\d[\d,]*(?:\.\d+)?")


def _evidence_sets(context: dict[str, Any]) -> tuple[list[str], list[float]]:
    """把证据集规整为（文本集合, 数值集合）。"""
    raw = context.get("evidence")
    if raw is None:
        raw = context.get("evidence_set")
    texts: list[str] = []
    if isinstance(raw, dict):
        for value in raw.values():
            if isinstance(value, (list, tuple, set)):
                texts.extend(str(x) for x in value)
            else:
                texts.append(str(value))
    else:
        texts.extend(str(x) for x in _as_list(raw))

    numbers: list[float] = []
    for text in texts:
        for match in _NUM_RE.findall(text):
            try:
                numbers.append(float(match.replace(",", "")))
            except ValueError:
                continue
    return texts, numbers


def validate_facts(context: dict[str, Any]) -> list[str]:
    """虚构数据的最基本检测：输出引用的金额/编号能否在证据集中找到。

    匹配规则（任一满足即视为有据）：完全等于证据文本 / 作为子串出现在证据文本中 /
    与某证据数值的差 <= 0.01（容差）。纯整数且位数 < 4 的令牌（月份、计数等）跳过以减少噪声。

    返回问题描述清单，空列表表示全部有据。
    """
    ctx = dict(context or {})
    if ctx.get("validate_facts_enabled") is False:
        return []

    output = ctx.get("output")
    if output is None:
        output = ctx.get("text")
    if output is None:
        return []
    text = output if isinstance(output, str) else json.dumps(output, ensure_ascii=False, default=str)

    evidence_texts, evidence_numbers = _evidence_sets(ctx)
    issues: list[str] = []
    seen: set[str] = set()
    for raw in _NUM_RE.findall(text):
        token = raw.replace(",", "")
        if token in seen:
            continue
        seen.add(token)
        try:
            value = float(token)
        except ValueError:
            continue
        # 跳过纯整数且位数 < 4 的令牌（月份 / 计数等）
        if "." not in token and len(token.lstrip("-")) < 4:
            continue
        if token in evidence_texts or raw in evidence_texts:
            continue
        if any(token in item for item in evidence_texts):
            continue
        if evidence_numbers and any(abs(value - number) <= TOL for number in evidence_numbers):
            continue
        issues.append(f"值 {raw} 未在证据集中找到（疑似虚构数据，违反 {WP} · ❌#1）")
    return issues


# ---------------------------------------------------------------------------
# 数据限制标注（供节点写入底稿/报告；白皮书 A.14.6.3 / A.14.6.5「标注而非跳过」）
# ---------------------------------------------------------------------------
def evidence_limitation_annotations(
    ledger: Any = None, *, evidence_level: Optional[str] = None
) -> list[str]:
    """按白皮书**规定格式**给出当前数据限制标注清单（**标注而非跳过**）。

    **判定依据＝实有数据，不是等级缺口。** 证据等级是**严格累加**的
    （``D0 → +辅助核算 → D1 → +凭证 → D2 → +外部 → D3``），故"有凭证但无辅助核算"的账套
    仍会落到 ``D0``；若按等级反推"缺什么"，就会把**实测存在**的数据说成"缺失"——
    实测：国标 XML（12,593 行凭证）与 Excel 备份（12,620 行凭证）入口曾被标注为
    「缺少凭证序时账（逐笔），凭证测试/抽样/截止测试不可执行」，属**事实性误导**。

    因此分两条路径：

    * **传 ``ledger``**：逐项按**实有开关**（:func:`workbench.assurance.evidence_inputs_from_ledger`）
      判定——缺哪项才标注哪项（推荐；编排层即走此路径）；
    * **只传 ``evidence_level``**：退化为按等级缺口推断（保留既有契约，供仅持有等级的调用方使用；
      调用方需自行确认该等级确由实有数据推得）。

    返回可直接写入底稿的行；等级/数据充足时返回**空列表**（无须标注）。
    """
    if ledger is not None:
        inputs = evidence_inputs_from_ledger(ledger)
        if not inputs["has_trial_balance"]:
            return [data_limitation_note(
                "数据限制", "缺少试算平衡表（总余额表），任何科目程序均不可执行")]
        notes: list[str] = []
        if not inputs["has_auxiliary"]:
            notes.append(data_limitation_note(
                "数据限制", "缺少辅助核算数据（D1 未达标），往来户/辅助核算类程序不可执行"))
        if not inputs["has_vouchers"]:
            notes.append(data_limitation_note(
                "数据限制", "缺少凭证序时账（逐笔），凭证测试/抽样/截止测试不可执行"))
        if not inputs["has_external_evidence"]:
            notes.append(data_limitation_note(
                "待补数据", "缺少行业基准/合同/工商信息（D3 未达标），分析程序外部对标受限"))
        return notes

    level = evidence_level
    if level is None:
        return [data_limitation_note("数据限制", "缺少试算平衡表（总余额表），任何科目程序均不可执行")]

    notes: list[str] = []
    if not evidence_level_at_least(level, "D1"):
        notes.append(data_limitation_note("数据限制", "缺少辅助核算数据（D1 未达标），往来户/辅助核算类程序不可执行"))
    if not evidence_level_at_least(level, "D2"):
        notes.append(data_limitation_note("数据限制", "缺少凭证序时账（逐笔），凭证测试/抽样/截止测试不可执行"))
    if not evidence_level_at_least(level, "D3"):
        notes.append(data_limitation_note("待补数据", "缺少行业基准/合同/工商信息（D3 未达标），分析程序外部对标受限"))
    return notes
