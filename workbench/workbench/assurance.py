# -*- coding: utf-8 -*-
"""审计保障基线（归一化硬规则）—— AI 结论与底稿的强制前置基线。

本模块把《AuditPine 白皮书》与审计准则中**强制的归一化要求**转化为可测试的常量与
校验函数，供 AI 节点、勾稽执行器与底稿生成共同引用，**而不是各自解析自然语言**。
设计直接对齐参考实现 ``FinancialAuditAgent`` 的 ``annual_audit/knowledge/normalization.py``
（其承接自白皮书 A.13 / A.14.6 与冲突登记 C01–C17）。

四条硬约束（缺一会使 AI 输出"看起来成功实则无据"的结论）
--------------------------------------------------------
1. **证据等级阶梯 D0–D3**（累加式）：无试算平衡表 ⇒ ``None``，**任何科目程序不可执行**；
2. **重要性阶梯 PM / TE / 明显微小**：``0 < 明显微小 < TE < PM``，且**明显微小阈值必须
   由审计师确认，本模块不提供默认值**（禁止 ``TE >= PM`` 造成的空区间）；
3. **数据限制标注**（五种状态）：证据不足时**必须留痕标注**，禁止输出成功形态结论；
4. **程序状态与结论枚举**：程序成功仅有 ``已完成``（``SUCCESSFUL_PROCEDURE_STATUSES``）；
   结论三态、审计意见四态，均为**闭集**，未知值直接报错。

诚实边界：本模块只做**判定与校验**，不产生任何金额；所有阈值来自白皮书，不臆造。
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Iterable, Optional

__all__ = [
    "EVIDENCE_LEVELS",
    "EVIDENCE_LEVEL_ORDER",
    "EVIDENCE_LEVEL_DEFINITIONS",
    "COMPLEXITY_TIERS",
    "TE_RATIO_BY_COMPLEXITY",
    "PROCEDURE_STATUSES",
    "SUCCESSFUL_PROCEDURE_STATUSES",
    "CONCLUSION_OPTIONS",
    "CONCLUSION_LEGACY_ALIASES",
    "AUDIT_OPINION_TYPES",
    "WORKPAPER_HEADER_FIELDS",
    "AUDIT_NARRATIVE_SECTIONS",
    "DATA_LIMITATION_MARKERS",
    "DATA_LIMITATION_PLACEHOLDER",
    "MaterialityLadder",
    "evidence_level_from_inputs",
    "evidence_level_from_ledger",
    "evidence_inputs_from_ledger",
    "evidence_level_at_least",
    "suggested_te",
    "validate_materiality_ladder",
    "data_limitation_note",
    "normalize_conclusion",
    "normalize_signer_identity",
    "same_signer",
    "required_human_programs",
    "pending_human_programs",
    "HumanEvidencePending",
    "ensure_human_evidence_cleared",
    "ensure_conclusion_supported",
    "grade_finding",
    "assurance_baseline",
]

# --------------------------------------------------------------------------- #
# 一、证据等级阶梯（白皮书 A.14.6；代码内命名 evidence_level，避免与复杂度 L1-L3 冲突）
# --------------------------------------------------------------------------- #
#: 企业复杂度（白皮书原生 L1/L2/L3），与证据等级**不同维度**
COMPLEXITY_TIERS: tuple[str, ...] = ("L1", "L2", "L3")

#: 数据能力等级（D0–D3，累加式）
EVIDENCE_LEVELS: tuple[str, ...] = ("D0", "D1", "D2", "D3")
EVIDENCE_LEVEL_ORDER: dict[str, int] = {
    level: position for position, level in enumerate(EVIDENCE_LEVELS)
}

#: 各等级的数据内容与判定条件（逐字对齐白皮书 A.14.6.1）
EVIDENCE_LEVEL_DEFINITIONS: dict[str, dict[str, str]] = {
    "D0": {
        "数据内容": "总余额表（科目码+名称+期初/本期/期末借贷）",
        "典型来源": "单一 TB 文件",
        "判断条件": "存在试算平衡表",
    },
    "D1": {
        "数据内容": "D0 + 辅助核算余额表（科目×客户/供应商/项目）",
        "典型来源": "辅助核算文件",
        "判断条件": "辅助核算解析结果非空",
    },
    "D2": {
        "数据内容": "D1 + 凭证序时账（逐笔·月日·摘要·借贷）",
        "典型来源": "凭证文件",
        "判断条件": "凭证序时账解析结果非空",
    },
    "D3": {
        "数据内容": "D2 + 行业基准 + 产能/合同 + 人员 + 工商信息",
        "典型来源": "外部获取",
        "判断条件": "行业库、工商信息或合同清单可用",
    },
}

# --------------------------------------------------------------------------- #
# 二、重要性阶梯（白皮书 §2.6；冲突 C01/C02）
# --------------------------------------------------------------------------- #
#: TE = PM × f(复杂度)；审计师可覆盖
TE_RATIO_BY_COMPLEXITY: dict[str, float] = {"L1": 0.75, "L2": 0.60, "L3": 0.50}

#: 差异分级结论（闭集，禁止空区间）
DIFFERENCE_GRADES: tuple[str, ...] = (
    "明显微小",
    "低于实际执行重要性",
    "达到实际执行重要性",
    "达到财务报表整体重要性",
)

# --------------------------------------------------------------------------- #
# 三、程序状态与结论枚举（冲突 C06/C07/C17：证据不足时禁止输出成功形态结论）
# --------------------------------------------------------------------------- #
PROCEDURE_STATUSES: tuple[str, ...] = (
    "可执行",
    "数据限制",
    "不适用",
    "未匹配",
    "待补数据",
    "已完成",
    "执行失败",
)
#: **唯一**的成功形态状态；其余一律不得表述为"已完成/可以确认"
SUCCESSFUL_PROCEDURE_STATUSES: frozenset[str] = frozenset({"已完成"})

CONCLUSION_OPTIONS: tuple[str, ...] = ("可以确认", "须调整", "须进一步获取证据")
#: 历史写法归一（"存疑" → "须进一步获取证据"）
CONCLUSION_LEGACY_ALIASES: dict[str, str] = {"存疑": "须进一步获取证据"}

#: 审计意见四态
AUDIT_OPINION_TYPES: tuple[str, ...] = (
    "无保留意见",
    "保留意见",
    "否定意见",
    "无法表示意见",
)

#: 底稿表头五要素（主白皮书 L978-983）
WORKPAPER_HEADER_FIELDS: tuple[str, ...] = (
    "被审计单位名称",
    "审计项目名称",
    "审计项目时点或期间",
    "编制者及日期／复核者及日期",
    "索引号及编号",
)

#: 三段式审计说明（主白皮书 L989-1005）
AUDIT_NARRATIVE_SECTIONS: tuple[str, ...] = (
    "审计目标与范围",
    "程序执行与主要发现",
    "审计结论",
)

# --------------------------------------------------------------------------- #
# 四、数据限制标注（白皮书 A.14.6.3 / A.14.6.5：**标注而非跳过**）
# --------------------------------------------------------------------------- #
DATA_LIMITATION_MARKERS: dict[str, str] = {
    "数据限制": "⚪ 数据限制：{reason}",
    "不适用": "⚪ 不适用：{reason}",
    "未匹配": "⚪ 未匹配：{reason}",
    "待补数据": "⏳ 待 D3 数据：{reason}",
    "外部数据源不可用": "⚪ 外部数据源不可用：{reason}",
}

#: 资料缺失时的占位写法（供"待补数据"链路直接落底稿）
DATA_LIMITATION_PLACEHOLDER = "【待补充：请提供{item}】"


def data_limitation_note(status: str, reason: str) -> str:
    """生成白皮书**规定格式**的数据限制标注。

    禁止在证据不足时输出成功形态结论；调用方必须使用本函数留痕。
    未登记的状态、或原因留空，一律**报错**（宁可中断，也不静默放行）。
    """
    template = DATA_LIMITATION_MARKERS.get(status)
    if template is None:
        raise ValueError(
            f"未登记的数据限制状态: {status!r}（允许：{'、'.join(DATA_LIMITATION_MARKERS)}）"
        )
    if not str(reason).strip():
        raise ValueError("数据限制标注必须写明原因，不得留空")
    return template.format(reason=str(reason).strip())


# --------------------------------------------------------------------------- #
# 五、证据等级判定
# --------------------------------------------------------------------------- #
def evidence_level_from_inputs(
    *,
    has_trial_balance: bool,
    has_auxiliary: bool = False,
    has_vouchers: bool = False,
    has_external_evidence: bool = False,
) -> Optional[str]:
    """按**累加式**规则判定项目当前证据等级。

    没有试算平衡表时返回 ``None`` —— 此时**任何科目程序都不可执行**（白皮书硬约束）。
    """
    if not has_trial_balance:
        return None
    if has_auxiliary and has_vouchers and has_external_evidence:
        return "D3"
    if has_auxiliary and has_vouchers:
        return "D2"
    if has_auxiliary:
        return "D1"
    return "D0"


def _nonempty(value: Any) -> bool:
    """容器非空 / 标量有值。"""
    if value is None:
        return False
    try:
        if hasattr(value, "empty") and hasattr(value, "__len__"):  # DataFrame
            return (not bool(value.empty)) and len(value) > 0
        return len(value) > 0  # type: ignore[arg-type]
    except TypeError:
        return bool(value)


def evidence_inputs_from_ledger(ledger: Any) -> dict[str, bool]:
    """把**账套对象**拆成四项「实有输入」开关（用于按实判定能力边界）。

    为什么要单独暴露这组开关：证据等级是**严格累加**的（`D0 → +辅助 → D1 → +凭证 → D2 → +外部 → D3`），
    因此"有凭证但无辅助核算"的账套会落到 ``D0``。若下游据此反推"缺什么"，
    就会得出**与实有数据矛盾**的结论（实测：国标 XML 与 Excel 备份入口有 12,593 / 12,620 行凭证，
    却曾被标注为「缺少凭证序时账，凭证测试不可执行」）。
    故能力边界必须按**本函数给出的实有开关**判定，而不是按等级缺口反推。

    - ``has_trial_balance``：``balances``（总余额表）**或** ``trial_balance`` 非空；
    - ``has_auxiliary``：``extras`` 含 ``aux_balances``/``aux_items``/``wp_aux_balances``，
      或余额表本身带辅助维度列（客户/供应商/往来户/辅助）；
    - ``has_vouchers``：``vouchers`` 非空；
    - ``has_external_evidence``：``extras`` 含行业基准 / 工商 / 合同类键。
    """
    if ledger is None:
        return {
            "has_trial_balance": False,
            "has_auxiliary": False,
            "has_vouchers": False,
            "has_external_evidence": False,
        }

    balances = getattr(ledger, "balances", None)
    trial = getattr(ledger, "trial_balance", None)
    has_tb = _nonempty(balances) or _nonempty(trial)

    extras = getattr(ledger, "extras", None) or {}
    extra_keys = set(extras) if isinstance(extras, dict) else set()

    has_aux = bool(
        {"aux_balances", "aux_items", "wp_aux_balances"} & extra_keys
    )
    if not has_aux and balances is not None:
        try:
            columns = set(getattr(balances, "columns", []) or [])
            has_aux = any("Customer" in c or "供应商" in c or "WLH" in c or "Aux" in c for c in columns)
        except Exception:  # noqa: BLE001 - 列探测失败即视为无辅助核算
            has_aux = False

    return {
        "has_trial_balance": has_tb,
        "has_auxiliary": has_aux,
        "has_vouchers": _nonempty(getattr(ledger, "vouchers", None)),
        "has_external_evidence": bool(
            {"industry_benchmark", "company_enrichment", "contracts", "external_evidence"} & extra_keys
        ),
    }


def evidence_level_from_ledger(ledger: Any) -> Optional[str]:
    """由**账套对象**判定证据等级（适配本项目各账套形态）。

    - 试算平衡表：``balances``（总余额表，各形态均有）**或** ``trial_balance``；
    - 辅助核算：``extras`` 的 ``aux_balances`` / ``aux_items``，或余额表含辅助维度列；
    - 凭证序时账：``vouchers`` 非空；
    - 外部证据：``extras`` 含行业基准 / 工商 / 合同类键。

    无 ``balances`` 与 ``trial_balance`` 时返回 ``None``（与白皮书一致，不得执行程序）。
    """
    if ledger is None:
        return None
    return evidence_level_from_inputs(**evidence_inputs_from_ledger(ledger))


def evidence_level_at_least(level: Optional[str], required: str) -> bool:
    """当前证据等级是否**达到或超过** ``required``（``None`` 视为不达标）。"""
    if level is None or required not in EVIDENCE_LEVEL_ORDER:
        return False
    if level not in EVIDENCE_LEVEL_ORDER:
        return False
    return EVIDENCE_LEVEL_ORDER[level] >= EVIDENCE_LEVEL_ORDER[required]


def required_evidence_level(procedure_kind: str) -> Optional[str]:
    """按程序类型给出**最低**证据等级（白皮书 A.14.6 的能力对应）。

    - 科目余额表类（``tb``/``balance``）→ ``D0``；
    - 明细账 / 辅助核算类 → ``D1``；
    - 凭证测试 / 抽样 / 截止测试类 → ``D2``；
    - 行业基准 / 分析程序（外部对标）类 → ``D3``；
    - 未知程序类型 → ``None``（调用方须显式确认，不擅自放行）。
    """
    kind = str(procedure_kind or "").strip().lower()
    if not kind:
        return None
    # 按"更具体 → 更通用"排序，且**取较高要求**（对守卫规则更保守，不会低估所需等级）
    if any(token in kind for token in ("benchmark", "基准", "industry", "行业", "analytic", "分析程序")):
        return "D3"
    if any(token in kind for token in ("voucher", "凭证", "sampling", "抽样", "cutoff", "截止")):
        return "D2"
    if any(token in kind for token in ("aux", "辅助", "subsidiary", "明细")):
        return "D1"
    if any(token in kind for token in ("tb", "balance", "余额表", "试算")):
        return "D0"
    return None


# --------------------------------------------------------------------------- #
# 六、重要性阶梯
# --------------------------------------------------------------------------- #
def validate_materiality_ladder(
    *,
    pm: float,
    te: float,
    trivial_threshold: Optional[float] = None,
) -> None:
    """校验 ``0 < 明显微小 < TE < PM``。

    - 冲突 C01：禁止 ``TE >= PM``（也就消除了"A ≥ PM 且 A < TE"的空区间）；
    - 冲突 C02：明显微小阈值缺失时保持 ``None`` 并要求审计师确认，**不设默认值**。
    """
    if pm <= 0:
        raise ValueError("财务报表整体重要性 PM 必须大于 0")
    if te <= 0:
        raise ValueError("实际执行重要性 TE 必须大于 0")
    if te >= pm:
        raise ValueError(
            f"实际执行重要性 TE({te}) 必须小于财务报表整体重要性 PM({pm})"
        )
    if trivial_threshold is None:
        return
    if trivial_threshold <= 0:
        raise ValueError("明显微小错报阈值必须大于 0")
    if trivial_threshold >= te:
        raise ValueError(
            f"明显微小错报阈值({trivial_threshold}) 必须小于实际执行重要性 TE({te})"
        )


def suggested_te(pm: float, complexity_tier: str) -> float:
    """按企业复杂度给出 TE 建议值；审计师可覆盖（白皮书 §2.6）。"""
    if complexity_tier not in TE_RATIO_BY_COMPLEXITY:
        raise ValueError(f"未知企业复杂度等级: {complexity_tier}")
    return float(pm) * TE_RATIO_BY_COMPLEXITY[complexity_tier]


@dataclass(frozen=True)
class MaterialityLadder:
    """已确认的重要性阶梯。

    ``trivial_threshold`` 必须由审计师确认（冲突 C02），本类**不提供默认值**。
    """

    pm: float
    te: float
    trivial_threshold: Optional[float] = None

    def __post_init__(self) -> None:
        validate_materiality_ladder(
            pm=self.pm, te=self.te, trivial_threshold=self.trivial_threshold
        )

    def classify_difference(self, amount: float) -> str:
        """按 明显微小 < TE < PM 阶梯评价差异，**禁止空区间**。"""
        magnitude = abs(float(amount))
        if self.trivial_threshold is not None and magnitude < self.trivial_threshold:
            return "明显微小"
        if magnitude < self.te:
            return "低于实际执行重要性"
        if magnitude < self.pm:
            return "达到实际执行重要性"
        return "达到财务报表整体重要性"

    def is_material(self, amount: float) -> bool:
        """是否达到**实际执行重要性**（差异需处理的下限）。"""
        return abs(float(amount)) >= self.te

    def as_dict(self) -> dict[str, Any]:
        return {
            "pm": self.pm,
            "te": self.te,
            "trivial_threshold": self.trivial_threshold,
            "ratio_te_over_pm": round(self.te / self.pm, 4) if self.pm else None,
        }

    @classmethod
    def from_mapping(cls, payload: Any, *, complexity_tier: str = "L2") -> "MaterialityLadder":
        """由 dict / float 构造阶梯。

        - ``float``：视为 PM，按 ``complexity_tier`` 推 TE（审计师仍须确认 trivial）；
        - ``dict``：读取 ``pm``/``te``/``trivial`` 或 ``trivial_threshold``；缺 TE 则由 PM 推；
        - 其余：报错（不静默使用默认重要性）。
        """
        if isinstance(payload, MaterialityLadder):
            return payload
        if isinstance(payload, (int, float)):
            pm = float(payload)
            return cls(pm=pm, te=suggested_te(pm, complexity_tier), trivial_threshold=None)
        if isinstance(payload, dict):
            pm = payload.get("pm", payload.get("PM"))
            te = payload.get("te", payload.get("TE"))
            trivial = payload.get("trivial_threshold", payload.get("trivial"))
            if pm is None:
                raise ValueError("重要性配置缺少 PM（财务报表整体重要性）")
            pm = float(pm)
            te = float(te) if te is not None else suggested_te(pm, complexity_tier)
            trivial_v = float(trivial) if trivial is not None else None
            return cls(pm=pm, te=te, trivial_threshold=trivial_v)
        raise ValueError(f"无法解析的重要性配置：{payload!r}")


# --------------------------------------------------------------------------- #
# 七、结论归一与差异分级
# --------------------------------------------------------------------------- #
def normalize_conclusion(value: str) -> str:
    """把结论写法归一为三态闭集；未登记写法**报错**（不擅自映射）。"""
    text = str(value or "").strip()
    if text in CONCLUSION_OPTIONS:
        return text
    if text in CONCLUSION_LEGACY_ALIASES:
        return CONCLUSION_LEGACY_ALIASES[text]
    raise ValueError(
        f"未登记的审计结论写法: {value!r}（允许：{'、'.join(CONCLUSION_OPTIONS)}，"
        f"历史别名：{'、'.join(CONCLUSION_LEGACY_ALIASES)}）"
    )


_SIGNER_ROLE_PREFIX = re.compile(
    r"^(?:编制人|编制者|编制|复核人|复核者|复核|质控人|质控|项目合伙人|合伙人|批准人|批准)"
    r"\s*[:：]\s*"
)


def normalize_signer_identity(value: Any) -> str:
    """仅用于同人比较；保留原始签署文本，不证明真实身份。"""
    text = str(value or "").strip()
    if text.startswith("declared-only:"):
        text = text[len("declared-only:"):].strip()
    text = _SIGNER_ROLE_PREFIX.sub("", text, count=1)
    return re.sub(r"\s+", "", text).casefold()


def canonical_signer_name(value: Any) -> str:
    """去除签署角色前缀与首尾空白，保留姓名内部文本；不做身份认证。"""
    text = str(value or "").strip()
    if text.startswith("declared-only:"):
        text = text[len("declared-only:"):].strip()
    return _SIGNER_ROLE_PREFIX.sub("", text, count=1).strip()


def same_signer(left: Any, right: Any) -> bool:
    left_id = normalize_signer_identity(left)
    return bool(left_id) and left_id == normalize_signer_identity(right)


class HumanEvidencePending(ValueError):
    """必要人工程序尚无正式完成证据；不得提交待复核或复核通过。"""

    code = "human-evidence-pending"

    def __init__(self, pending: list[str], action: str = "复核") -> None:
        self.pending = list(pending)
        super().__init__(f"必要人工审计程序尚未完成，不能{action}：{'、'.join(self.pending)}")


def ensure_human_evidence_cleared(
    idx: str = "", account_codes: Optional[list[str]] = None,
    evidence: Any = None, action: str = "复核",
    registered: Optional[Iterable[str]] = None,
) -> None:
    pending = pending_human_programs(
        idx=idx, account_codes=account_codes, evidence=evidence, registered=registered)
    if pending:
        raise HumanEvidencePending(pending, action=action)


def required_human_programs(
    idx: str = "", account_codes: Optional[list[str]] = None,
    explicit: Optional[list[str]] = None,
) -> list[str]:
    """与插件 shared/conclusions.mjs 对齐的必要人工程序（只增不减）。"""
    codes = [str(code) for code in (account_codes or [])]
    text = str(idx or "")
    required = {"vouching-or-inspection"}
    if explicit is not None:
        required.update(str(key) for key in explicit)
    confirmation_prefixes = (
        "1002", "1012", "1101", "1121", "1122", "1123", "1131", "1132",
        "1133", "1221", "2001", "2202", "2203", "2211", "2241", "2501",
    )
    if (any(code.startswith(confirmation_prefixes) for code in codes)
            or any(word in text for word in ("银行", "往来", "应收", "应付", "借款"))):
        required.add("confirmation-or-alternative")
    if any(code.startswith(tuple(f"14{i:02d}" for i in range(1, 20))) for code in codes) \
            or any(word in text for word in ("存货", "原材料", "库存商品")):
        required.add("inventory-observation-or-alternative")
    return sorted(required)


def pending_human_programs(
    idx: str = "", account_codes: Optional[list[str]] = None,
    evidence: Any = None, explicit: Optional[list[str]] = None,
    registered: Optional[Iterable[str]] = None,
) -> list[str]:
    """返回尚未由正式人工登记证据闭环的必要程序。

    请求体自报的 completed-human/evidence_reference **仍不构成证据**；
    只有人类证据注册表（``workbench.human_evidence``）中登记的程序才从 pending 扣减。
    未提供注册集合时保守返回全部 required。
    """
    del evidence  # 明确：请求自报不构成证据
    required = required_human_programs(
        idx=idx, account_codes=account_codes, explicit=explicit)
    if registered:
        return sorted(set(required) - {str(item) for item in registered})
    return required


def ensure_conclusion_supported(
    conclusion: str, idx: str = "", account_codes: Optional[list[str]] = None,
    evidence: Any = None, explicit: Optional[list[str]] = None,
    registered: Optional[Iterable[str]] = None,
) -> None:
    """pending 时不得作出“可以确认”的充分证据结论。

    空结论、须调整、须进一步获取证据可以保存；后两者在提交/批准时另有拦截。
    历史已复核记录的普通重复保存不调用本函数，避免追溯清洗。
    """
    # 此处只收紧“已确认”的语义；其他未知写法仍由原有结论闭集校验处理，
    # 不在人工程序门禁里把它们自动解释成确认或合法结论。
    text = str(conclusion or "").strip()
    if text not in {"可以确认", *CONCLUSION_LEGACY_ALIASES.keys()}:
        return
    if normalize_conclusion(text) != "可以确认":
        return
    pending = pending_human_programs(
        idx=idx, account_codes=account_codes, evidence=evidence, explicit=explicit,
        registered=registered)
    if pending:
        raise HumanEvidencePending(
            pending, action="标记“可以确认”；请先在正式审计系统登记现场证据")


def grade_finding(amount: float, ladder: Optional[MaterialityLadder] = None) -> str:
    """给一条差异分级；无阶梯时**保守**归入最高档（不擅自降级）。"""
    if ladder is None:
        return "达到财务报表整体重要性"
    return ladder.classify_difference(amount)


def assurance_baseline() -> dict[str, Any]:
    """导出保障基线快照（供验收脚本/文档核对，含来源说明）。"""
    return {
        "证据等级": list(EVIDENCE_LEVELS),
        "证据等级定义": EVIDENCE_LEVEL_DEFINITIONS,
        "TE 比例（按复杂度）": dict(TE_RATIO_BY_COMPLEXITY),
        "程序状态": list(PROCEDURE_STATUSES),
        "成功形态状态": sorted(SUCCESSFUL_PROCEDURE_STATUSES),
        "结论枚举": list(CONCLUSION_OPTIONS),
        "结论历史别名": dict(CONCLUSION_LEGACY_ALIASES),
        "审计意见": list(AUDIT_OPINION_TYPES),
        "底稿表头要素": list(WORKPAPER_HEADER_FIELDS),
        "审计说明三段式": list(AUDIT_NARRATIVE_SECTIONS),
        "数据限制状态": list(DATA_LIMITATION_MARKERS),
        "差异分级": list(DIFFERENCE_GRADES),
        "来源": "AuditPine 白皮书 A.13/A.14.6 与冲突登记 C01–C02/C06–C08/C17",
    }
