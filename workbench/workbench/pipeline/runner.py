# -*- coding: utf-8 -*-
"""流水线的真实执行适配器：把单个步骤交给 LLM 客户端。

契约与 :class:`workbench.pipeline.engine.PipelineEngine` 一致::

    runner(step, context) -> {"status", "output", "score", "artifacts", "is_mock"}

- system 消息：审计铁律 + 角色说明（``step.agent_role``）+ 输出格式要求；
  ``evidence_provider(step, context)`` 提供证据时作为独立 system 证据块附上；
- user 消息：``args``/``injection``/``steps``/``step``/``turn`` 的 JSON（超长显式截断）；
- 调用异常不抛穿，转为 ``failed``，由引擎 fail-closed 判定整体失败；
- 评分从输出文本解析（0–10），解析不到即 ``score=None``（不猜测、不补零）。
"""

from __future__ import annotations

import json
import re
from typing import Any, Callable

from workbench.pipeline.model import StepSpec

#: 证据提供者：返回一段证据文本（如受控证据块），返回空串表示无证据
EvidenceProvider = Callable[[StepSpec, dict], str]

_AUDIT_RULES = (
    "你在年审智能工作台内执行审计流水线步骤，必须遵守以下审计铁律：\n"
    "1. 只依据提供的资料与证据作答；资料缺失时标注「未执行」，不得编造资料、金额或程序；\n"
    "2. 结论不得越出证据范围，主体或期间不一致必须在结论中写明，不得跨主体合并计算；\n"
    "3. 关键数据须可复算，证据定位到「文件+行号」或「科目+期间」；\n"
    "4. 不得作出法律/税务保证性表述，不得声称已执行实际未执行的程序。"
)

_OUTPUT_RULES = (
    "输出格式：只输出四节——结论 / 依据 / 建议 / 风险等级（高、中、低）。\n"
    "若本次为复核类步骤，须在「结论」中给出 0–10 分的总分（格式：评分：8.5），"
    "8 分及以上为通过；不通过时须写明可执行的返工要求。"
)

#: 评分解析：``评分：8.5`` / ``**评分**：8.5`` / ``score=8.5``
_SCORE_PATTERNS = (
    re.compile(r"\*{0,2}评分\*{0,2}\s*[:：]\s*(\d+(?:\.\d+)?)"),
    re.compile(r"\bscore\s*=\s*(\d+(?:\.\d+)?)", re.IGNORECASE),
)


class PipelineRunnerError(RuntimeError):
    """流水线执行适配器配置错误（如缺少可用客户端）。"""


def parse_score(text: str) -> float | None:
    """从模型输出中解析 0–10 的评分；解析不到或越界返回 ``None``。"""
    for pattern in _SCORE_PATTERNS:
        for match in pattern.finditer(text or ""):
            try:
                value = float(match.group(1))
            except (TypeError, ValueError):  # pragma: no cover - 正则已限定数字
                continue
            if 0 <= value <= 10:
                return value
    return None


class LlmPipelineRunner:
    """把流水线步骤转为一次 LLM 对话的真实 runner（测试可注入假 client）。"""

    def __init__(
        self,
        client: Any = None,
        *,
        evidence_provider: EvidenceProvider | None = None,
        max_output_chars: int = 20000,
    ) -> None:
        if client is None:
            from workbench.agents.llm import build_llm_client

            client = build_llm_client()
        if not callable(getattr(client, "chat", None)):
            raise PipelineRunnerError("client 必须提供 chat(messages, temperature=...) 方法")
        self.client = client
        self.evidence_provider = evidence_provider
        self.max_output_chars = max(0, int(max_output_chars))

    # ------------------------------------------------------------------ 消息
    def _truncate(self, text: str) -> str:
        """超长文本显式截断并留痕（不静默丢上下文）。"""
        limit = self.max_output_chars
        if limit and len(text) > limit:
            return text[:limit] + f"……（上下文已截断，原文 {len(text)} 字）"
        return text

    def _system_messages(self, step: StepSpec, context: dict) -> list[dict[str, str]]:
        role = step.agent_role or "audit"
        messages = [
            {"role": "system", "content": _AUDIT_RULES},
            {
                "role": "system",
                "content": (
                    f"你的角色：{role}（{step.name or step.id}）。"
                    f"按 user 消息中的 step.prompt 执行。\n{_OUTPUT_RULES}"
                ),
            },
        ]
        if self.evidence_provider is not None:
            try:
                evidence = self.evidence_provider(step, context) or ""
            except Exception as exc:  # noqa: BLE001 - 证据不可用不阻断执行，但必须显式告知模型
                evidence = f"（证据块构建失败：{type(exc).__name__}: {exc}；不得据此编造证据）"
            if evidence:
                messages.append(
                    {"role": "system", "content": "【受控证据】\n" + self._truncate(evidence)}
                )
        return messages

    def _user_message(self, step: StepSpec, context: dict) -> dict[str, str]:
        ctx = context if isinstance(context, dict) else {}
        step_info = ctx.get("step") if isinstance(ctx.get("step"), dict) else {}
        payload = {
            "args": ctx.get("args") or {},
            "injection": ctx.get("injection") or {},
            "steps": ctx.get("steps") or {},
            "step": {
                "id": step.id,
                "name": step.name,
                "agent_role": step.agent_role,
                "prompt": step.prompt,
                "score_threshold": step.score,
                **{k: v for k, v in step_info.items() if k not in ("prompt",)},
            },
            "turn": ctx.get("turn", 1),
        }
        text = json.dumps(payload, ensure_ascii=False, default=str)
        return {"role": "user", "content": "本次步骤上下文（JSON）：\n" + self._truncate(text)}

    # ------------------------------------------------------------------ 执行
    def __call__(self, step: StepSpec, context: dict) -> dict:
        ctx = context if isinstance(context, dict) else {}
        messages = self._system_messages(step, ctx)
        messages.append(self._user_message(step, ctx))
        is_mock = bool(getattr(self.client, "is_mock", False))
        try:
            text = self.client.chat(messages, temperature=0.0)
        except Exception as exc:  # noqa: BLE001 - 单步失败交由引擎 fail-closed 处理
            return {
                "status": "failed",
                "output": f"LLM 调用失败（{type(exc).__name__}: {exc}）",
                "score": None,
                "artifacts": [],
                "is_mock": is_mock,
            }
        output = "" if text is None else str(text)
        return {
            "status": "completed",
            "output": output,
            "score": parse_score(output),
            "artifacts": [],
            "is_mock": is_mock,
        }
