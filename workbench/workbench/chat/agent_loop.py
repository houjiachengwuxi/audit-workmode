# -*- coding: utf-8 -*-
"""对话工具执行循环：把工具结果自动回填给模型，直到给出最终回答。

协议（文本级，避免依赖具体网关的 function-calling 差异）
--------------------------------------------------------
模型若需要工具，必须**单独输出一行**::

    TOOL_CALL: {"name": "query_account_balance", "arguments": {"account": "1002"}}

- 只允许 ``workbench.tools.TOOL_NAMES`` 白名单内的工具；未知工具抛
  :class:`ChatToolError`（不静默忽略）；
- 该行 JSON 解析失败时**按普通文本处理**，不会误触发工具；
- 工具结果截断到 4000 字后作为 ``role="user"`` 的 ``[工具结果 <name>]`` 观察消息回填
  （文本协议没有原生 ``tool_call_id``，用 ``role="tool"`` 会被部分网关 422），最多 ``max_rounds`` 轮；
- 工具执行异常只记 ``failed`` 事件并把错误摘要回填，继续下一轮，不中断对话；
- 达到轮次上限仍未收敛：返回当前回答并附 ``"工具调用达到上限"`` 警告，不伪造结论。
"""

from __future__ import annotations

import json
import logging
import re
from typing import Any, Callable, Optional

from workbench.tools import TOOL_NAMES

logger = logging.getLogger(__name__)

__all__ = ["ChatToolError", "run_tool_loop", "stream_tool_loop", "MAX_TOOL_RESULT_CHARS"]

#: 回填给模型的单条工具结果上限（字符）
MAX_TOOL_RESULT_CHARS = 4000
#: 事件里的摘要长度（不回填完整敏感内容）
_SUMMARY_CHARS = 200
#: 协议行前缀（用于流式时暂扣可能构成工具调用行的输出）
_TOOL_PREFIX = "TOOL_CALL"

_TOOL_LINE_RE = re.compile(r"^\s*TOOL_CALL\s*:\s*(.*)$", re.IGNORECASE)


class ChatToolError(RuntimeError):
    """工具名不在白名单、工具不可用或调用形态非法。"""


def _as_tool_map(tools: Any) -> dict[str, Any]:
    """把 ``ToolSet`` / ``{name: tool}`` / 工具序列统一成映射。"""
    if tools is None:
        return {}
    by_name = getattr(tools, "by_name", None)
    if isinstance(by_name, dict):
        return dict(by_name)
    if isinstance(tools, dict):
        return dict(tools)
    mapping: dict[str, Any] = {}
    try:
        items = list(tools)
    except TypeError as exc:
        raise ChatToolError(f"tools 类型非法：{type(tools).__name__}") from exc
    for item in items:
        name = str(getattr(item, "name", "") or "").strip()
        if name:
            mapping[name] = item
    return mapping


def _parse_tool_call(text: str) -> Optional[tuple[str, dict[str, Any]]]:
    """解析 ``TOOL_CALL: {...}``；JSON 非法或结构不符时返回 ``None``（按普通文本）。"""
    for line in str(text or "").splitlines():
        match = _TOOL_LINE_RE.match(line)
        if not match:
            continue
        try:
            payload = json.loads(match.group(1).strip())
        except (ValueError, TypeError):
            return None
        if not isinstance(payload, dict):
            return None
        name = str(payload.get("name") or "").strip()
        arguments = payload.get("arguments")
        if arguments is None:
            arguments = {}
        if not name or not isinstance(arguments, dict):
            return None
        return name, arguments
    return None


def _text(value: Any, limit: int) -> str:
    """把任意结果压成单行文本并截断。"""
    if isinstance(value, (dict, list, tuple)):
        raw = json.dumps(value, ensure_ascii=False, default=str)
    else:
        raw = str(value)
    raw = " ".join(raw.split())
    return raw[:limit] + ("…" if len(raw) > limit else "")


def _args_summary(arguments: dict[str, Any]) -> str:
    """参数摘要：只保留键名与截断值，不写入完整入参/敏感内容。"""
    parts = [f"{key}={_text(value, 60)}" for key, value in arguments.items()]
    return "; ".join(parts)[:_SUMMARY_CHARS * 2]


def _invoke(tool: Any, arguments: dict[str, Any]) -> Any:
    """调用工具：优先 ``invoke``，兼容 ``run`` / 可调用对象。"""
    if hasattr(tool, "invoke"):
        return tool.invoke(arguments)
    if hasattr(tool, "run"):
        return tool.run(arguments)
    if callable(tool):
        return tool(**arguments)
    raise ChatToolError(f"工具不可调用：{type(tool).__name__}")


def _protocol_message(tool_names: list[str]) -> dict[str, str]:
    return {
        "role": "system",
        "content": (
            "【工具协议】可用工具：" + "、".join(tool_names) + "。\n"
            "需要取数时，单独输出一行：\n"
            'TOOL_CALL: {"name": "工具名", "arguments": {参数对象}}\n'
            "拿到工具结果后再给最终回答；不需要工具时直接回答，不要输出 TOOL_CALL。"
        ),
    }


def run_tool_loop(
    question: str,
    *,
    messages: Any,
    client: Any,
    tools: Any,
    max_rounds: int = 3,
    on_tool_event: Optional[Callable[[dict[str, Any]], None]] = None,
) -> dict[str, Any]:
    """执行"模型 → 工具 → 模型"循环，返回最终回答与完整留痕。

    返回 ``{"answer", "rounds", "tool_events", "warnings", "is_mock"}``。
    """
    tool_map = _as_tool_map(tools)
    allowed = [name for name in tool_map if name in TOOL_NAMES]
    convo: list[dict[str, Any]] = [
        dict(m) if isinstance(m, dict) else {"role": "user", "content": str(m)}
        for m in (messages or [])
    ]
    if tool_map:
        convo.append(_protocol_message(allowed))
    convo.append({"role": "user", "content": str(question or "")})

    rounds = 0
    tool_events: list[dict[str, Any]] = []
    warnings: list[str] = []
    last_answer = ""

    def _emit(event: dict[str, Any]) -> None:
        tool_events.append(event)
        if on_tool_event is not None:
            on_tool_event(dict(event))

    while rounds < max(0, int(max_rounds)):
        rounds += 1
        text = str(client.chat(convo, temperature=0.0) or "")
        call = _parse_tool_call(text)

        if call is None:
            return {
                "answer": text,
                "rounds": rounds,
                "tool_events": tool_events,
                "warnings": warnings,
                "is_mock": bool(getattr(client, "is_mock", False)),
            }

        name, arguments = call
        if name not in TOOL_NAMES:
            raise ChatToolError(f"未知工具：{name}")
        if name not in tool_map:
            raise ChatToolError(f"工具未绑定或不可用：{name}")

        convo.append({"role": "assistant", "content": text})
        last_answer = _strip_tool_call(text)
        event: dict[str, Any] = {
            "tool": name,
            "status": "completed",
            "args_summary": _args_summary(arguments),
            "result_summary": "",
        }
        try:
            result = _invoke(tool_map[name], arguments)
        except Exception as exc:  # noqa: BLE001 - 工具失败必须回填并继续
            error_text = f"{type(exc).__name__}: {exc}"
            event["status"] = "failed"
            event["result_summary"] = _text(error_text, _SUMMARY_CHARS)
            warnings.append(f"工具 {name} 执行失败：{_text(error_text, 160)}")
            _emit(event)
            convo.append(
                {
                    "role": "user",
                    "content": f"[工具结果 {name}]\n执行失败：{error_text[:_SUMMARY_CHARS]}",
                }
            )
            continue

        result_text = _text(result, MAX_TOOL_RESULT_CHARS)
        event["result_summary"] = _text(result, _SUMMARY_CHARS)
        _emit(event)
        # 文本协议没有原生 tool_call_id，不能用 role="tool"：部分 OpenAI 兼容网关
        # （如 DeepSeek）会因缺少 tool_call_id 直接 422。用 user 观察消息回填。
        convo.append({"role": "user", "content": f"[工具结果 {name}]\n{result_text}"})

    if not last_answer:
        last_answer = "（工具调用达到上限，未生成最终回答）"
    warnings.append("工具调用达到上限")
    return {
        "answer": last_answer,
        "rounds": rounds,
        "tool_events": tool_events,
        "warnings": warnings,
        "is_mock": bool(getattr(client, "is_mock", False)),
    }


def _strip_tool_call(text: str) -> str:
    """去掉协议行，避免把 ``TOOL_CALL`` 原样当作回答展示。"""
    kept = [line for line in str(text or "").splitlines() if not _TOOL_LINE_RE.match(line)]
    return "\n".join(kept).strip()


# --------------------------------------------------------------------------- #
# 流式 + 工具回填（SSE 场景）
# --------------------------------------------------------------------------- #
def _might_be_tool_line(text: str) -> bool:
    """该段未完成文本是否仍可能构成 ``TOOL_CALL`` 行（是则暂扣，不发给用户）。"""
    head = str(text or "").lstrip()
    if not head:
        return True
    prefix = _TOOL_PREFIX.lower()
    lowered = head.lower()
    if len(lowered) <= len(prefix):
        return prefix.startswith(lowered)
    return lowered.startswith(prefix)


def _consume_stream_round(client: Any, convo: list[dict], state: dict) -> Any:
    """流式消费一轮：逐段 yield 可见文本，结束时把结果写入 ``state``。

    协议行按**整行**判定：行内出现 ``TOOL_CALL:`` 时不发送给用户，改为工具调用；
    未完成的行只有在“不可能变成协议行”时才立即发送，兼顾真实流式与不泄漏协议。
    """
    pending = ""
    full = ""
    tool_call: Optional[tuple[str, dict[str, Any]]] = None
    stream = client.chat_stream(convo, temperature=0.0)
    try:
        for chunk in stream:
            if not chunk:
                continue
            text = str(chunk)
            full += text
            pending += text
            while "\n" in pending:
                line, pending = pending.split("\n", 1)
                call = _parse_tool_call(line)
                if call is not None:
                    tool_call = call
                    pending = ""
                    break
                yield line + "\n"
            if tool_call is not None:
                return
            if pending and not _might_be_tool_line(pending):
                yield pending
                pending = ""
        if pending:
            call = _parse_tool_call(pending)
            if call is not None:
                tool_call = call
            else:
                yield pending
    finally:
        state["text"] = full
        state["tool_call"] = tool_call
        close = getattr(stream, "close", None)
        if callable(close):
            try:
                close()
            except Exception:  # noqa: BLE001 - 关闭阶段容错
                pass


def stream_tool_loop(
    question: str,
    *,
    messages: Any,
    client: Any,
    tools: Any,
    max_rounds: int = 3,
    on_tool_event: Optional[Callable[[dict[str, Any]], None]] = None,
) -> Any:
    """流式版工具循环：yield ``delta`` / ``tool`` 事件，最后 yield ``final``。

    事件结构：

    - ``{"type": "delta", "text": str}`` —— 可直接推给前端的增量文本（**不含**协议行）；
    - ``{"type": "tool", "event": dict}`` —— 一次工具调用留痕（与 :func:`run_tool_loop` 同构）；
    - ``{"type": "final", "answer", "rounds", "tool_events", "warnings", "is_mock"}``。

    与 :func:`run_tool_loop` 的差异只有“边收边发”：协议行按整行暂扣，工具结果仍以
    ``role="user"`` 的 ``[工具结果 <name>]`` 观察消息回填；未知工具抛
    :class:`ChatToolError`，工具异常记录 ``failed`` 后继续。
    """
    tool_map = _as_tool_map(tools)
    allowed = [name for name in tool_map if name in TOOL_NAMES]
    convo: list[dict[str, Any]] = [
        dict(m) if isinstance(m, dict) else {"role": "user", "content": str(m)}
        for m in (messages or [])
    ]
    if tool_map:
        convo.append(_protocol_message(allowed))
    convo.append({"role": "user", "content": str(question or "")})

    rounds = 0
    tool_events: list[dict[str, Any]] = []
    warnings: list[str] = []
    visible: list[str] = []

    def _emit(event: dict[str, Any]) -> None:
        tool_events.append(event)
        if on_tool_event is not None:
            on_tool_event(dict(event))

    while rounds < max(0, int(max_rounds)):
        rounds += 1
        state: dict[str, Any] = {}
        for piece in _consume_stream_round(client, convo, state):
            visible.append(piece)
            yield {"type": "delta", "text": piece}

        text = str(state.get("text") or "")
        call = state.get("tool_call")
        if call is None:
            yield {
                "type": "final",
                "answer": "".join(visible),
                "rounds": rounds,
                "tool_events": list(tool_events),
                "warnings": list(warnings),
                "is_mock": bool(getattr(client, "is_mock", False)),
            }
            return

        name, arguments = call
        if name not in TOOL_NAMES:
            raise ChatToolError(f"未知工具：{name}")
        if name not in tool_map:
            raise ChatToolError(f"工具未绑定或不可用：{name}")

        convo.append({"role": "assistant", "content": text})
        event: dict[str, Any] = {
            "tool": name,
            "status": "completed",
            "args_summary": _args_summary(arguments),
            "result_summary": "",
        }
        try:
            result = _invoke(tool_map[name], arguments)
        except Exception as exc:  # noqa: BLE001 - 工具失败必须回填并继续
            error_text = f"{type(exc).__name__}: {exc}"
            event["status"] = "failed"
            event["result_summary"] = _text(error_text, _SUMMARY_CHARS)
            warnings.append(f"工具 {name} 执行失败：{_text(error_text, 160)}")
            _emit(event)
            yield {"type": "tool", "event": dict(event)}
            convo.append(
                {
                    "role": "user",
                    "content": f"[工具结果 {name}]\n执行失败：{error_text[:_SUMMARY_CHARS]}",
                }
            )
            continue

        event["result_summary"] = _text(result, _SUMMARY_CHARS)
        _emit(event)
        yield {"type": "tool", "event": dict(event)}
        convo.append(
            {
                "role": "user",
                "content": f"[工具结果 {name}]\n{_text(result, MAX_TOOL_RESULT_CHARS)}",
            }
        )

    warnings.append("工具调用达到上限")
    yield {
        "type": "final",
        "answer": "".join(visible) or "（工具调用达到上限，未生成最终回答）",
        "rounds": rounds,
        "tool_events": list(tool_events),
        "warnings": warnings,
        "is_mock": bool(getattr(client, "is_mock", False)),
    }
