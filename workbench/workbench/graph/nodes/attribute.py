# -*- coding: utf-8 -*-
"""attribute 节点（规则 + LLM 兜底）：差异归因。

先按 **Task 6 冻结契约** 用规则归因::

    from workbench.engine.recon.attributor import Attributor
    attributor = Attributor.from_ledger(ledger, view=view)
    attribution = attributor.attribute(finding)       # Attribution | None

规则未命中的差异调用 LLM 兜底推理；MOCK 模式返回**保守结论**（``requires_human=True``），
绝不把占位内容冒充真实推理。归因结果写入 ``attributions``（``{finding_id: attribution}``），
并回写 finding 的 ``explained`` / ``attribution`` 标记。

口径约定
--------
- 未执行（``status`` 为 ``skipped`` / ``not_applicable``）的规则**不调用 LLM**，直接给
  确定性文本「未执行，原因：…」并标 ``source="deterministic"``；
- 保守结论的文本不含「MOCK」；仅 ``is_mock=True`` 时加 ``[MOCK MODE]`` 前缀；
- LLM 归因文本中的数字必须能在输入 finding 的 ``actual/expected/diff`` 中溯源（容差
  0.01），否则回退保守结论（防止编造金额流入报告）。
"""

from __future__ import annotations

import re
from typing import Any, Optional

from pydantic import BaseModel, Field

from workbench.graph.nodes import runtime
from workbench.graph.state import AuditState

NODE_NAME = "attribute"

#: 真实的保守结论（**不含** MOCK 字样：真实推理路径不得冒充占位结果）
CONSERVATIVE_CONCLUSION = "规则归因未命中，需人工判断"

#: 未执行（skipped / not_applicable）规则的确定性归因文本模板
NOT_EXECUTED_TEMPLATE = "未执行，原因：{reason}"

#: 从归因文本中提取数值（支持千分位与小数）。
#: 前置断言排除紧跟在字母/数字/小数点后的片段（如调整号 ``A00002`` 不应被当成数值 2）。
_NUMBER_IN_TEXT = re.compile(
    r"(?<![0-9A-Za-z_\.,])(?:-?\d{1,3}(?:,\d{3})+|-?\d+)(?:\.\d+)?"
)

#: 归因文本中可被识别的字段（用于数值后置校验）
_ATTRIBUTION_TEXT_FIELDS = ("conclusion", "reason", "suggested_entry", "evidence")

#: finding 侧的契约数值字段（数值后置校验的对照集合）
_FINDING_NUMBER_FIELDS = ("actual", "expected", "diff")

#: 契约字段全缺失时的兜底字段（上游归整后的同义金额，避免把有金额的 finding 误判为越界）
_FINDING_AMOUNT_FIELDS = ("amount", "difference")

# 置信度阈值（对齐白皮书"必须停场景"#3：置信度 < 0.7 需人工判断）
CONFIDENCE_THRESHOLD = 0.7

#: 单轮工作流允许的 LLM 归因调用上限（防止大量差异时费用/时延失控）；
#: 超出部分一律走保守结论并在 `reason` 说明，不静默跳过。
MAX_LLM_ATTRIBUTIONS = 12


class Attribution(BaseModel):
    """差异归因（LLM 结构化输出契约）。"""

    conclusion: str = ""
    reason: str = ""
    confidence: float = 0.0
    suggested_entry: str = ""
    evidence: str = ""


def _load_attributor(ledger: Any, view: Any) -> Any:
    """惰性导入并按契约构建归因器（仅供 monkeypatch / 集成使用）。"""
    from workbench.engine.recon.attributor import Attributor

    return Attributor.from_ledger(ledger, view=view)


def _conservative(reason: str, *, is_mock: bool) -> dict[str, Any]:
    """保守结论（确定性基线）：规则归因未命中，留待人工判断。

    结论文本**不含**「MOCK」字样；仅当 ``is_mock=True``（确实未调用真实 LLM）时
    加 ``[MOCK MODE]`` 前缀并在 ``is_mock`` 字段显式标注，避免真实推理被误标为占位，
    也避免占位内容冒充真实推理。
    """
    conclusion = CONSERVATIVE_CONCLUSION
    if is_mock:
        conclusion = f"[MOCK MODE] {conclusion}"
    return {
        "method": "llm_mock" if is_mock else "llm_fallback",
        "conclusion": conclusion,
        "reason": reason,
        "confidence": 0.0,
        "requires_human": True,
        "is_mock": bool(is_mock),
    }


def _conservative_attribution(
    finding: dict[str, Any],
    *,
    is_mock: bool,
    reason: str = "",
    method: Optional[str] = None,
) -> dict[str, Any]:
    """保守结论 + finding 金额（保持既有返回结构与字段名）。"""
    default_reason = (
        "规则归因器未命中该差异；MOCK 模式不做推理"
        if is_mock
        else "规则归因器未命中该差异，且未获得可采信的 LLM 推理"
    )
    payload = _conservative(reason or default_reason, is_mock=is_mock)
    if method:
        payload["method"] = method
    payload["amount"] = finding.get("amount")
    return payload


def _extract_numbers(text: str) -> list[float]:
    """从归因文本中提取数值（支持千分位/小数/负号）。"""
    numbers: list[float] = []
    for match in _NUMBER_IN_TEXT.finditer(text or ""):
        try:
            numbers.append(float(match.group(0).replace(",", "")))
        except ValueError:  # pragma: no cover - 正则已保证可转
            continue
    return numbers


def _finding_numbers(finding: dict[str, Any]) -> list[float]:
    """输入 finding 的数值集合（actual/expected/diff；三者全缺时才用 amount/difference）。"""
    def _collect(fields: tuple[str, ...]) -> list[float]:
        values: list[float] = []
        for key in fields:
            value = finding.get(key)
            if value is None or isinstance(value, bool):
                continue
            try:
                values.append(float(value))
            except (TypeError, ValueError):
                continue
        return values

    return _collect(_FINDING_NUMBER_FIELDS) or _collect(_FINDING_AMOUNT_FIELDS)


def _attribution_text(payload: dict[str, Any]) -> str:
    """归因文本（结论/原因/建议分录/依据）。"""
    parts: list[str] = []
    for key in _ATTRIBUTION_TEXT_FIELDS:
        value = payload.get(key)
        if isinstance(value, (list, tuple)):
            parts.extend(str(item) for item in value)
        elif value not in (None, ""):
            parts.append(str(value))
    return " ".join(parts)


def _numbers_grounded(
    payload: dict[str, Any], finding: dict[str, Any], *, tol: float = 0.01
) -> tuple[bool, Optional[float]]:
    """数值后置校验：归因文本中的数字必须能在输入 finding 中找到（容差 0.01）。

    返回 ``(是否全部可溯源, 首个越界数值)``。LLM 常会把"相近但不存在"的金额写进
    结论——这类内容一旦流入报告就是编造证据，必须回退保守结论。
    """
    allowed = _finding_numbers(finding)
    for number in _extract_numbers(_attribution_text(payload)):
        if not any(abs(number - base) <= tol for base in allowed):
            return False, number
    return True, None


def _skipped_attribution(finding: dict[str, Any]) -> dict[str, Any]:
    """未执行（skipped / not_applicable）规则的确定性归因（不调用 LLM）。"""
    context = finding.get("context")
    required = ""
    if isinstance(context, dict):
        required = str(context.get("required_input") or "").strip()
    note = str(finding.get("note") or "").strip()
    reason = note or required or "规则未执行（数据源缺失或规则形态无法求值）"
    return {
        "method": "deterministic",
        "source": "deterministic",
        "conclusion": NOT_EXECUTED_TEMPLATE.format(reason=reason),
        "reason": reason,
        "confidence": 0.0,
        "requires_human": False,
        "amount": finding.get("amount"),
    }


def _llm_attribution(llm: Any, finding: dict[str, Any], ledger_meta: dict[str, Any]) -> dict[str, Any]:
    """规则未命中时的 LLM 兜底推理（mock 下返回保守结论）。"""
    is_mock = bool(getattr(llm, "is_mock", True))
    if is_mock:
        return _conservative_attribution(finding, is_mock=True)
    messages = [
        {
            "role": "system",
            "content": (
                "你是资深审计师。请对下列勾稽差异做归因，输出 JSON，包含字段："
                "conclusion（结论）、reason（原因）、confidence（0-1 置信度）、"
                "suggested_entry（建议调整分录，可空）、evidence（依据）。"
                "禁止虚构数据；信息不足时须降低置信度并说明需人工判断。"
            ),
        },
        {
            "role": "user",
            "content": f"差异：{runtime.to_plain(finding)}；账套摘要：{runtime.to_plain(ledger_meta)}",
        },
    ]
    try:
        parsed = llm.chat_json(messages, schema=Attribution)
    except Exception as exc:
        return _conservative_attribution(
            finding, is_mock=False, reason=f"LLM 归因失败回退保守结论：{exc}"
        )
    payload = runtime.to_plain(parsed)
    if not isinstance(payload, dict):
        return _conservative_attribution(finding, is_mock=False)
    payload.setdefault("method", "llm")
    try:
        confidence = float(payload.get("confidence", 0.0) or 0.0)
    except (TypeError, ValueError):
        confidence = 0.0
    payload["confidence"] = confidence
    # 数值后置校验：文本中出现输入之外的数字 → 回退保守结论（不得放行编造金额）
    grounded, offending = _numbers_grounded(payload, finding)
    if not grounded:
        return _conservative_attribution(
            finding,
            is_mock=False,
            reason=f"LLM 归因文本含输入中不存在的数值 {offending}（数值不在输入范围内，已回退）",
            method="llm_numeric_fallback",
        )
    payload.setdefault("requires_human", confidence < CONFIDENCE_THRESHOLD)
    return payload


def attribute_node(state: AuditState) -> dict:
    """规则归因 -> LLM 兜底 -> 归因结果 + finding 标记。"""
    source_path = state.get("source_path", "")
    ledger = runtime.load_ledger(source_path)
    view = runtime.get_view(source_path)
    ledger_meta = dict(state.get("ledger_meta") or {})
    llm = runtime.get_llm()
    # 是否 MOCK 由 LLM 客户端决定（无密钥/端点不可达时 is_mock=True）
    llm_is_mock = bool(getattr(llm, "is_mock", True))

    attributor: Optional[Any]
    try:
        attributor = _load_attributor(ledger, view)
    except Exception:
        attributor = None

    attributions = dict(state.get("attributions") or {})
    updated_findings: list[dict[str, Any]] = []
    gate_violations: list[dict[str, Any]] = []
    llm_calls = 0

    for index, raw in enumerate(state.get("findings") or []):
        finding = dict(raw)
        fid = runtime.finding_id(finding, index)

        if finding.get("explained") and finding.get("attribution"):
            attributions[fid] = runtime.to_plain(finding["attribution"])
            updated_findings.append(finding)
            continue

        attribution: Optional[dict[str, Any]] = None
        status = str(finding.get("status") or "")
        if status in {"skipped", "not_applicable"}:
            # 未执行的规则没有真实差异可归因：直接给确定性文本，不消耗 LLM
            attribution = _skipped_attribution(finding)
        elif attributor is not None:
            try:
                rule_result = attributor.attribute(finding)
            except Exception:
                rule_result = None
            if rule_result is not None:
                attribution = runtime.to_plain(rule_result)
                if isinstance(attribution, dict):
                    attribution.setdefault("method", "rule")
                    attribution.setdefault("requires_human", False)

        if attribution is None:
            if llm_calls >= MAX_LLM_ATTRIBUTIONS:
                attribution = _conservative_attribution(
                    finding,
                    is_mock=llm_is_mock,
                    reason=(
                        f"本轮 LLM 归因已达上限 {MAX_LLM_ATTRIBUTIONS} 条，"
                        "为避免费用/时延失控，该差异留待人工判断"
                    ),
                    method="llm_capped",
                )
            else:
                llm_calls += 1
                attribution = _llm_attribution(llm, finding, ledger_meta)

        # 铁律闸门：LLM 归因必须通过后置校验，否则回退保守结论
        if attribution.get("method") == "llm":
            def _gate_fallback() -> dict[str, Any]:
                base = _conservative_attribution(
                    finding,
                    is_mock=llm_is_mock,
                    reason=(
                        "铁律闸门拦截 LLM 归因（置信度低于 0.7 或命中禁止行为），"
                        "按保守结论留待人工判断"
                    ),
                    method="llm_gate_fallback",
                )
                return base

            attribution, new_violations, _ = runtime.gate_llm_output(
                NODE_NAME,
                attribution,
                # 只放置信度：不放 findings/materiality，避免在归因节点重复触发
                # 报告阶段的 WP-S-05（差异是否重大应由报告闸门按重要性判定）
                context={"confidence": attribution.get("confidence")},
                fallback=_gate_fallback,
            )
            gate_violations.extend(new_violations)

        attributions[fid] = attribution
        finding["attribution"] = attribution
        finding["explained"] = not bool(attribution.get("requires_human", True))
        updated_findings.append(finding)

    violations = runtime.merge_unique(
        state.get("violations") or [],
        gate_violations,
        lambda item: f"{item.get('rule_id')}:{item.get('detail')}",
    )
    return {
        "phase": NODE_NAME,
        "findings": updated_findings,
        "attributions": attributions,
        "violations": violations,
        "node_history": [NODE_NAME],
    }
