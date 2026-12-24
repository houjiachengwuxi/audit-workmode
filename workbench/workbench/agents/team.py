# -*- coding: utf-8 -*-
"""多 Agent 审计团队（对齐白皮书附录 B《Agent 团队架构与通信协议》）。

角色分工
--------
| 角色 | 职责 | 白皮书锚点 |
|---|---|---|
| 项目经理 | 风险评估、总体策略、重要性与意见类型 | 第 2/5 章、附录 A.14.6 |
| 货币资金·销售循环 | 货币资金、应收、收入、函证 | A.1 / A.6 / A.12 |
| 采购·生产循环 | 应付、存货、固定资产、成本 | A.1 / A.6 / A.12 |
| 质量复核 | 证据充分性、铁律合规、结论一致性 | AI 审计行为铁律、A.14.6 |
| 报告与披露 | 报表列报、附注、意见措辞 | 附录 I、EN-1~EN-5 |

工作方式
--------
1. **共享同一份受控证据**（E1–E8），各角色不得读取未提供的材料；
2. 每个角色独立给出：结论 / 依据（必须带 [E#]）/ 建议动作 / 风险等级；
3. 最后由「项目经理」汇总：共识、分歧、需项目合伙人关注事项；
4. **MOCK 模式全程标注**，内容不可采信；
5. 任何角色不得建议自动过账，调整只能是建议。

该模块是**附加层**：不改变既有 10 节点工作流，可独立调用（CLI / 桌面按钮）。
"""

from __future__ import annotations

import time
from dataclasses import asdict, dataclass, field
from typing import Any, Optional

__all__ = [
    "TeamRole",
    "ROLES",
    "RoleOpinion",
    "TeamReview",
    "run_team_review",
]

#: 角色定义（system prompt 只追加角色视角，共用同一套铁律）
@dataclass(frozen=True)
class TeamRole:
    id: str
    name: str
    focus: str
    anchors: str
    prompt: str
    #: 该角色可用的工具名（取自 ``workbench.tools`` 已注册工具；切换角色时重算）
    tools: tuple[str, ...] = ()


_BASE_RULES = """你是审计项目组成员。严格遵守以下铁律：
1) 只能使用【受控证据】中的事实，不得编造数字/科目/结论；
2) 证据不足必须明说"证据不足，建议补充XX程序/资料"；
3) 金额只引用证据原文，需计算时写出算式；
4) 不得建议直接过账或自动调整入账；
5) 涉及重大错报风险、持续经营、舞弊迹象，必须提示"需项目合伙人关注"。
输出结构：结论 / 依据（带 [E#]）/ 建议动作 / 风险等级（高|中|低|不适用）。
"""

ROLES: tuple[TeamRole, ...] = (
    TeamRole(
        id="pm",
        name="项目经理",
        focus="财务报表层面风险评估、总体审计策略、重要性与意见类型",
        anchors="白皮书第2/5章、附录A.14.6",
        prompt=_BASE_RULES + "\n你的视角：项目经理。重点判断报表整体是否公允、重要性档位是否恰当、"
                             "是否具备出具意见的条件；对跨科目异常要给出总体结论。",
        tools=("list_accounts", "query_account_balance", "run_reconciliation",
               "generate_checklist"),
    ),
    TeamRole(
        id="cash_sales",
        name="货币资金·销售循环",
        focus="货币资金、应收账款、营业收入、函证与截止性",
        anchors="附录A.1/A.6/A.12",
        prompt=_BASE_RULES + "\n你的视角：货币资金与销售收款循环。重点看资金真实性、受限资金、"
                             "应收账款可收回性、收入确认时点与截止性、函证覆盖与回函差异。",
        tools=("query_account_balance", "query_account_amount", "sum_by_prefix",
               "search_account", "get_finding"),
    ),
    TeamRole(
        id="purchase_prod",
        name="采购·生产循环",
        focus="应付账款、存货、固定资产、成本结转",
        anchors="附录A.1/A.6/A.12",
        prompt=_BASE_RULES + "\n你的视角：采购付款与生产仓储循环。重点看应付账款完整性、"
                             "存货计价与跌价、固定资产折旧与在建工程转固、成本结转与截止性。",
        tools=("query_account_balance", "query_account_amount", "sum_by_prefix",
               "get_finding", "attribute_finding"),
    ),
    TeamRole(
        id="qc",
        name="质量复核",
        focus="证据充分性、程序完整性、结论一致性、铁律合规",
        anchors="AI审计行为铁律、附录A.14.6",
        prompt=_BASE_RULES + "\n你的视角：质量复核合伙人。重点挑错：证据是否支撑结论、"
                             "是否遗漏必要程序、前后结论是否矛盾、是否存在被禁止的表述。",
        tools=("run_reconciliation", "get_finding", "attribute_finding",
               "generate_checklist", "eval_formula"),
    ),
    TeamRole(
        id="reporting",
        name="报告与披露",
        focus="报表列报、附注披露、意见类型与措辞",
        anchors="附录I、EN-1~EN-5",
        prompt=_BASE_RULES + "\n你的视角：报告与披露。重点看报表项目列报是否恰当、"
                             "附注是否充分、意见类型（EN-1~EN-5）与未更正错报规模是否匹配。",
        tools=("query_account_balance", "sum_by_prefix", "run_reconciliation",
               "generate_checklist"),
    ),
)


@dataclass
class RoleOpinion:
    role_id: str
    role_name: str
    focus: str
    anchors: str
    content: str
    evidence_refs: list[str] = field(default_factory=list)
    risk_level: Optional[str] = None
    is_mock: bool = False
    error: str = ""
    #: 本次作答实际使用的工具名（按当前角色重算，不沿用上一角色）
    tool_names: list[str] = field(default_factory=list)
    #: 工具选择留痕（role_id / computed_at / source="role"）
    tool_selection_trace: dict[str, Any] = field(default_factory=dict)


@dataclass
class TeamReview:
    question: str
    evidence_count: int
    opinions: list[RoleOpinion]
    synthesis: str = ""
    consensus: list[str] = field(default_factory=list)
    disagreements: list[str] = field(default_factory=list)
    is_mock: bool = False
    model: str = ""
    elapsed_ms: int = 0
    warnings: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "question": self.question,
            "evidence_count": self.evidence_count,
            "is_mock": self.is_mock,
            "model": self.model,
            "elapsed_ms": self.elapsed_ms,
            "warnings": self.warnings,
            "synthesis": self.synthesis,
            "consensus": self.consensus,
            "disagreements": self.disagreements,
            "opinions": [asdict(o) for o in self.opinions],
        }


def _extract_refs(text: str) -> list[str]:
    import re

    return sorted(set(re.findall(r"\[(E\d+)\]", text or "")))


def _risk_of(text: str) -> Optional[str]:
    import re

    m = re.search(r"风险等级\s*[:：]?\s*\**\s*(高|中|低|不适用)", text or "")
    if m:
        return m.group(1)
    m = re.search(r"\*\*风险等级\*\*\s*[:：]?\s*(高|中|低|不适用)", text or "")
    return m.group(1) if m else None


def _select_role_tools(role: TeamRole) -> tuple[list[str], dict[str, Any]]:
    """按当前角色重新计算工具集并生成留痕（每次角色切换都重新调用）。"""
    names = list(dict.fromkeys(role.tools))
    trace = {
        "role_id": role.id,
        "computed_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "source": "role",
    }
    return names, trace


def run_team_review(
    source: str,
    *,
    question: str = "请从你的专业视角，指出本期最需要关注的重大错报风险与应对程序。",
    roles: Optional[tuple[TeamRole, ...]] = None,
    workpaper_id: Optional[int] = None,
    synthesize: bool = True,
    client: Any = None,
) -> TeamReview:
    """运行团队会诊（共享受控证据，逐角色作答，项目经理汇总）。"""
    from workbench.agents.llm import build_llm_client
    from workbench.api_ai import _build_evidence, _render_evidence

    started = time.perf_counter()
    active = client if client is not None else build_llm_client()
    warnings: list[str] = []

    try:
        evidence = _build_evidence(source, workpaper_id=workpaper_id, account=None)
        evidence_block = _render_evidence(evidence)
    except Exception as exc:  # noqa: BLE001
        evidence = []
        evidence_block = "（无可用证据）"
        warnings.append(f"证据构建失败：{type(exc).__name__}: {exc}")

    opinions: list[RoleOpinion] = []
    for role in (roles or ROLES):
        tool_names, tool_trace = _select_role_tools(role)
        messages = [
            {"role": "system", "content": role.prompt},
            {"role": "system", "content": "【受控证据】\n" + evidence_block},
            {"role": "user", "content": f"（你的角色：{role.name}；关注：{role.focus}）\n{question}"},
        ]
        try:
            text = active.chat(messages, temperature=0.0)
        except Exception as exc:  # noqa: BLE001
            text = ""
            warnings.append(f"{role.name} 调用失败：{type(exc).__name__}: {exc}")
        opinions.append(RoleOpinion(
            role_id=role.id,
            role_name=role.name,
            focus=role.focus,
            anchors=role.anchors,
            content=text or "（无回答）",
            evidence_refs=_extract_refs(text),
            risk_level=_risk_of(text),
            is_mock=bool(getattr(active, "is_mock", False)),
            error="" if text else "empty",
            tool_names=tool_names,
            tool_selection_trace=tool_trace,
        ))

    synthesis = ""
    if synthesize and opinions:
        joined = "\n\n".join(
            f"### {o.role_name}\n{o.content[:1800]}" for o in opinions
        )
        try:
            synthesis = active.chat(
                [
                    {"role": "system", "content": _BASE_RULES + "\n你的视角：项目经理，负责汇总团队意见。"},
                    {"role": "system", "content": "【受控证据】\n" + evidence_block},
                    {"role": "user", "content":
                        "以下是团队各角色意见。请输出：\n"
                        "## 共识\n- …\n## 分歧\n- …\n## 需项目合伙人关注\n- …\n"
                        "只依据证据与各角色意见，不得新增事实。\n\n" + joined},
                ],
                temperature=0.0,
            )
        except Exception as exc:  # noqa: BLE001
            warnings.append(f"汇总失败：{type(exc).__name__}: {exc}")

    consensus, disagreements = _parse_synthesis(synthesis)
    risks = {o.risk_level for o in opinions if o.risk_level}
    if len(risks) > 1 and not disagreements:
        disagreements.append("角色间风险等级不一致：" + "、".join(sorted(risks)))
    if len(risks) == 1 and not consensus:
        consensus.append(f"团队对风险等级一致判定为：{next(iter(risks))}")

    return TeamReview(
        question=question,
        evidence_count=len(evidence),
        opinions=opinions,
        synthesis=synthesis,
        consensus=consensus,
        disagreements=disagreements,
        is_mock=bool(getattr(active, "is_mock", False)),
        model=str(getattr(active, "model", "")),
        elapsed_ms=int((time.perf_counter() - started) * 1000),
        warnings=warnings,
    )


def _parse_synthesis(text: str) -> tuple[list[str], list[str]]:
    """从汇总文本中提取「共识 / 分歧」条目。"""
    import re

    if not text:
        return [], []
    sections = {"consensus": [], "disagreements": []}
    current = ""
    for line in text.splitlines():
        s = line.strip()
        if re.match(r"^#{1,4}\s*共识", s):
            current = "consensus"
            continue
        if re.match(r"^#{1,4}\s*分歧", s):
            current = "disagreements"
            continue
        if re.match(r"^#{1,4}\s*", s):
            current = ""
            continue
        if current and re.match(r"^[-*•]\s+", s):
            sections[current].append(re.sub(r"^[-*•]\s+", "", s))
    return sections["consensus"], sections["disagreements"]
