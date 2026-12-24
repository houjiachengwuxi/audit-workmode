# -*- coding: utf-8 -*-
"""底稿级结构化 AI 判断（严格 Schema + 证据白名单 + 失败重试一次）。

与 ``api_ai.py`` 的自由问答不同，本模块只服务右栏 AI 页签的**四个结构化动作**：

- ``judge``       生成审计判断
- ``gaps``        查找证据缺口
- ``procedures``  建议审计程序
- ``conclusion``  起草底稿结论

产出必须满足 :class:`AiWorkpaperResult`；校验失败不展示零件，重试一次仍失败即 400。

铁律落点
--------
1. **数字不推算**：``amount`` 必须能在其引用的证据原文中逐字找到，否则剔除并记 warning；
2. **引用白名单**：所有 ``evidence_refs`` 必须是证据包里真实存在的 ref，越界剔除；
   若某张卡片的引用全部无效，则该结果判定失败；
3. **证据不足要说出来**：``conclusion_status`` 允许"证据不足"，不允许把缺失写成充分；
4. **建议调整不是审定数**：结构里只叫 ``suggested_adjustments``，且附
   ``requires_auditor_action``；
5. **MOCK 不可采信**：MOCK 模式直接返回带标记的空结论，不调用模型编造内容。
"""

from __future__ import annotations

import json
import re
import time
from typing import Any, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from workbench.engine.evidence import EvidenceGuard

__all__ = [
    "AiFinding",
    "AiProcedure",
    "AiAdjustment",
    "AiWorkpaperResult",
    "AiSchemaError",
    "ACTIONS",
    "parse_model_output",
    "run_workpaper_ai",
]

ACTIONS = {
    "judge": "生成审计判断：基于证据判断本底稿涉及的重大错报风险、结论状态与需补证据。",
    "gaps": "查找证据缺口：逐条指出证据包中缺什么、影响哪个认定、应向谁索取什么。",
    "procedures": "建议审计程序：给出可执行的进一步审计程序（名称/目标/认定/拟用证据）。",
    "conclusion": "起草底稿结论：用审计底稿口吻写结论，必须区分「已获取充分适当证据」与「证据不足」。",
}

MOCK_DISCLAIMER = "[MOCK MODE] 当前为占位结果，不得作为审计结论采信。"


class AiSchemaError(ValueError):
    """模型输出不符合 Schema 或证据引用全部无效（HTTP 400）。"""


# --------------------------------------------------------------------------- #
# Schema
# --------------------------------------------------------------------------- #
class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class AiFinding(_Strict):
    title: str = Field(..., min_length=1, max_length=160)
    detail: str = Field(..., min_length=1, max_length=1500)
    risk_level: Literal["高", "中", "低", "不适用"] = "不适用"
    evidence_refs: list[str] = Field(default_factory=list, max_length=8)
    amount: Optional[str] = Field(None, max_length=64, description="只能逐字引用证据原文金额")
    impact: str = Field("", max_length=400)


class AiProcedure(_Strict):
    name: str = Field(..., min_length=1, max_length=200)
    objective: str = Field("", max_length=400)
    assertions: str = Field("", max_length=200)
    evidence_refs: list[str] = Field(default_factory=list, max_length=8)


class AiAdjustment(_Strict):
    account: str = Field(..., min_length=1, max_length=120)
    debit: Optional[str] = Field(None, max_length=64)
    credit: Optional[str] = Field(None, max_length=64)
    reason: str = Field(..., min_length=1, max_length=600)
    evidence_refs: list[str] = Field(default_factory=list, max_length=8)


class AiWorkpaperResult(_Strict):
    action: Literal["judge", "gaps", "procedures", "conclusion"]
    risk_level: Literal["高", "中", "低", "不适用"] = "不适用"
    conclusion_status: Literal["充分", "部分充分", "证据不足", "不适用"] = "证据不足"
    conclusion: str = Field(..., min_length=1, max_length=1500)
    findings: list[AiFinding] = Field(default_factory=list, max_length=12)
    missing_evidence: list[str] = Field(default_factory=list, max_length=12)
    suggested_procedures: list[AiProcedure] = Field(default_factory=list, max_length=12)
    suggested_adjustments: list[AiAdjustment] = Field(default_factory=list, max_length=6)
    requires_auditor_action: list[str] = Field(default_factory=list, max_length=10)
    evidence_refs: list[str] = Field(default_factory=list, max_length=12)
    disclaimer: str = Field("", max_length=400)


# --------------------------------------------------------------------------- #
# Prompt
# --------------------------------------------------------------------------- #
_SYSTEM_PROMPT = """你是中国注册会计师（CPA）审计底稿复核助手。你只做一件事：
基于给定的【受控证据包】输出**严格 JSON**，不得输出任何 JSON 之外的内容。

【铁律（违反即判定失败）】
1. 只能使用证据包中的事实。证据里没有的科目、金额、日期、合同条款，一律不得编造。
2. amount / debit / credit 必须是对证据原文金额的**逐字复制**（保留千分位与两位小数），
   不得自行加减、折算或推算新金额；证据里没有金额就填 null。
3. evidence_refs 只能填证据包中真实存在的 ref（WP/R1../S1/D1/N1/DOC../GAP..）。
   引用不存在或与本条无关的 ref 视为编造。
4. 文件名/区域名称存在 ≠ 证据充分。缺少外部证据（合同、函证、盘点、对账单）时，
   conclusion_status 必须为"证据不足"或"部分充分"，并在 missing_evidence 中列出。
5. suggested_adjustments 只是**建议**，不是审定数；必须同时写入 requires_auditor_action，
   写明"经被审计单位确认与项目组复核后方可入账"。
6. 涉及舞弊迹象、持续经营重大不确定性、管理层凌驾控制时，risk_level 必须为"高"，
   并在 requires_auditor_action 写明"需项目合伙人关注"。
7. 输出中文；所有字段必须齐全（没有内容用空数组/空字符串，不要省略键）。

【输出 JSON Schema（必须逐键输出）】
{
  "action": "judge|gaps|procedures|conclusion",
  "risk_level": "高|中|低|不适用",
  "conclusion_status": "充分|部分充分|证据不足|不适用",
  "conclusion": "一句话结论",
  "findings": [{"title":"","detail":"","risk_level":"","evidence_refs":[""],"amount":null,"impact":""}],
  "missing_evidence": ["仍需获取的具体证据"],
  "suggested_procedures": [{"name":"","objective":"","assertions":"","evidence_refs":[""]}],
  "suggested_adjustments": [{"account":"","debit":null,"credit":null,"reason":"","evidence_refs":[""]}],
  "requires_auditor_action": ["审计师必须处理的事项"],
  "evidence_refs": [""],
  "disclaimer": ""
}
"""

_ACTION_PROMPT = {
    "judge": (
        "任务是【生成审计判断】：判断本底稿涉及的重大错报风险（高/中/低）、结论状态，"
        "列出关键发现（findings）与仍需补充的证据（missing_evidence）。"
    ),
    "gaps": (
        "任务是【查找证据缺口】：聚焦 missing_evidence 与 findings，逐条说明缺什么证据、"
        "影响哪个认定、应向客户/项目组索取什么；conclusion 写缺口总述。"
    ),
    "procedures": (
        "任务是【建议审计程序】：只产出 suggested_procedures（3-6 条可执行程序），"
        "每条写明目标与认定；若证据已充分也要说明还需执行的程序。"
    ),
    "conclusion": (
        "任务是【起草底稿结论】：conclusion 用底稿口吻写成可归档的结论段；"
        "证据不足时必须写「证据不足，无法形成结论」并列出 missing_evidence。"
    ),
}


def _render_package(package: list[dict[str, Any]]) -> str:
    lines = []
    for item in package:
        lines.append(
            f"[{item.get('ref')}]（{item.get('kind')}）{item.get('title')}\n"
            f"    内容：{item.get('content')}\n"
            f"    出处：{item.get('source')}"
        )
    return "\n".join(lines) if lines else "（证据包为空）"


# --------------------------------------------------------------------------- #
# 解析 + 白名单 + 金额逐字校验
# --------------------------------------------------------------------------- #
def _extract_json(text: str) -> dict[str, Any]:
    raw = (text or "").strip()
    if raw.startswith("```"):
        raw = re.sub(r"^```[a-zA-Z]*\s*", "", raw)
        raw = re.sub(r"\s*```$", "", raw)
    start, end = raw.find("{"), raw.rfind("}")
    if start < 0 or end <= start:
        raise AiSchemaError("模型输出不是 JSON 对象（未找到 { }）")
    try:
        payload = json.loads(raw[start:end + 1])
    except json.JSONDecodeError as exc:
        raise AiSchemaError(f"模型输出 JSON 解析失败：{exc}") from exc
    if not isinstance(payload, dict):
        raise AiSchemaError("模型输出 JSON 顶层必须是对象")
    return payload


def parse_model_output(text: str, *, action: str,
                       package: list[dict[str, Any]]) -> tuple[AiWorkpaperResult, list[str]]:
    """解析并校验模型输出；返回 ``(结果, warnings)``。

    校验顺序：JSON → Pydantic Schema → 证据白名单 → 金额逐字校验。
    """
    payload = _extract_json(text)
    if payload.get("action") != action:
        payload["action"] = action  # 动作以服务端请求为准，避免模型自改语义
    try:
        result = AiWorkpaperResult.model_validate(payload)
    except ValidationError as exc:
        raise AiSchemaError(f"模型输出不符合 Schema：{exc.errors()[:3]}") from exc

    guard = EvidenceGuard(package)
    warnings: list[str] = []

    def _clean(refs: list[str], owner: str) -> list[str]:
        kept, dropped = guard.filter_refs(refs)
        if dropped:
            warnings.append(f"{owner}：剔除不存在的证据引用 {dropped}")
        return kept

    original_top_refs = list(result.evidence_refs)
    result.evidence_refs = _clean(result.evidence_refs, "结论")
    for index, finding in enumerate(result.findings, start=1):
        finding.evidence_refs = _clean(finding.evidence_refs, f"发现{index}")
        if finding.amount:
            if not guard.amount_in_evidence(finding.amount, finding.evidence_refs):
                warnings.append(
                    f"发现{index}：金额 {finding.amount} 未在引用证据原文中出现，已剔除")
                finding.amount = None
    for index, procedure in enumerate(result.suggested_procedures, start=1):
        procedure.evidence_refs = _clean(procedure.evidence_refs, f"程序{index}")
    for index, adjustment in enumerate(result.suggested_adjustments, start=1):
        adjustment.evidence_refs = _clean(adjustment.evidence_refs, f"调整{index}")
        for side in ("debit", "credit"):
            value = getattr(adjustment, side)
            if value and not guard.amount_in_evidence(value, adjustment.evidence_refs):
                warnings.append(
                    f"调整{index}：{side} 金额 {value} 未在引用证据原文中出现，已剔除")
                setattr(adjustment, side, None)

    kept_total = (
        len(result.evidence_refs)
        + sum(len(item.evidence_refs) for item in result.findings)
        + sum(len(item.evidence_refs) for item in result.suggested_procedures)
        + sum(len(item.evidence_refs) for item in result.suggested_adjustments)
    )
    if original_top_refs and kept_total == 0:
        raise AiSchemaError("模型给出的证据引用全部无效（均不在证据包白名单内）")

    # 规则一致性闸门：模型自相矛盾时以更保守的口径落地，并留告警
    result.conclusion_status, downgrade_reasons = guard.downgrade_conclusion(
        result.conclusion_status, kept_total > 0, result.missing_evidence)
    warnings.extend(downgrade_reasons)
    if result.suggested_adjustments:
        adjustment_guard = "建议调整须经被审计单位确认与项目组复核后方可入账（不得直接作为审定数）"
        if not any("确认" in item and ("复核" in item or "入账" in item)
                   for item in result.requires_auditor_action):
            result.requires_auditor_action.append(adjustment_guard)
            warnings.append("存在建议调整，已补充「须确认与复核后方可入账」的审计师动作")
    if result.risk_level == "高" and not any(
            "合伙人" in item for item in result.requires_auditor_action):
        result.requires_auditor_action.append("高风险事项需项目合伙人关注")
        warnings.append("风险等级为「高」，已补充「需项目合伙人关注」")
    return result, warnings


# --------------------------------------------------------------------------- #
# 执行
# --------------------------------------------------------------------------- #
def _mock_result(action: str) -> AiWorkpaperResult:
    return AiWorkpaperResult(
        action=action,  # type: ignore[arg-type]
        risk_level="不适用",
        conclusion_status="证据不足",
        conclusion="MOCK 模式不生成审计结论。请配置真实 LLM 后重试。",
        findings=[],
        missing_evidence=[],
        suggested_procedures=[],
        suggested_adjustments=[],
        requires_auditor_action=["在「模型设置」配置真实 LLM 密钥后重新执行"],
        evidence_refs=[],
        disclaimer=MOCK_DISCLAIMER,
    )


def run_workpaper_ai(
    ledger: Any,
    workpaper_id: int,
    action: str,
    *,
    question: str = "",
    index: Any = None,
    client: Any = None,
) -> dict[str, Any]:
    """执行结构化 AI 判断；返回 ``{result, evidence, is_mock, model, warnings, elapsed_ms}``。"""
    from workbench.workspace import build_workspace

    if action not in ACTIONS:
        raise ValueError(f"action 非法：{action!r}（须为 {'/'.join(ACTIONS)}）")

    started = time.time()
    workspace = build_workspace(ledger, workpaper_id, index=index)
    package = workspace["ai"]["evidence_package"]
    meta = workspace["meta"]

    if client is None:
        from workbench.agents.llm import build_llm_client

        client = build_llm_client()
    is_mock = bool(getattr(client, "is_mock", False))
    model = str(getattr(client, "model", ""))

    if is_mock:
        return {
            "kind": "ai_workpaper_result",
            "action": action,
            "result": _mock_result(action).model_dump(),
            "evidence": package,
            "is_mock": True,
            "model": model,
            "warnings": [MOCK_DISCLAIMER],
            "elapsed_ms": int((time.time() - started) * 1000),
            "workspace_meta": meta,
        }

    messages = [
        {"role": "system", "content": _SYSTEM_PROMPT},
        {"role": "system", "content": "【受控证据包】\n" + _render_package(package)},
        {
            "role": "user",
            "content": (
                f"底稿：[{meta.get('index_no') or '—'}] {meta.get('name')}"
                f"（类别：{meta.get('category')}；审计事项：{meta.get('audit_item') or '未提供'}）\n"
                f"{_ACTION_PROMPT[action]}\n"
                + (f"审计师追问：{question}\n" if question else "")
                + "请只输出 JSON。"
            ),
        },
    ]

    warnings: list[str] = []
    last_error: Optional[Exception] = None
    for attempt in (1, 2):
        try:
            text = client.chat(messages, temperature=0.0, use_cache=False,
                               response_format={"type": "json_object"})
            result, parse_warnings = parse_model_output(
                text, action=action, package=package)
            warnings.extend(parse_warnings)
            return {
                "kind": "ai_workpaper_result",
                "action": action,
                "result": result.model_dump(),
                "evidence": package,
                "is_mock": False,
                "model": model,
                "warnings": warnings + ([f"第 1 次输出校验失败，已重试：{last_error}"]
                                        if attempt == 2 and last_error else []),
                "elapsed_ms": int((time.time() - started) * 1000),
                "workspace_meta": meta,
            }
        except AiSchemaError as exc:
            last_error = exc
            if attempt == 1:
                messages = messages + [
                    {"role": "assistant", "content": str(exc)},
                    {
                        "role": "user",
                        "content": (
                            "上一次输出未通过校验。请严格按 Schema 重新输出完整 JSON；"
                            "evidence_refs 只能使用证据包里的 ref；金额必须逐字复制。"
                        ),
                    },
                ]
                continue
        except Exception as exc:  # noqa: BLE001 - 模型/网络错误重试一次
            last_error = exc
            if attempt == 1:
                continue

    raise AiSchemaError(f"AI 结构化判断失败：{last_error}")
