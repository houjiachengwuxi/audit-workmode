# -*- coding: utf-8 -*-
"""LLM 客户端封装（Task 8.1 / spec R5）。

基于 openai SDK 的 OpenAI 兼容接口（默认 Deepseek），端点 / 模型 / 密钥来自
``workbench.config.Settings``，并支持 per-call 覆盖。当离线时自动降级为
``MockLLMClient`` 占位模式——**绝不静默假装真实推理**。

离线降级触发条件（硬要求，CI 必须能跑通）：

1. 配置的 ``LLM_API_KEY`` 为空（或显式传入空串）→ 构造即进入 MOCK 模式；
2. 真实调用时端点不可达（``APIConnectionError`` / ``APITimeoutError``）→
   运行时降级为 MOCK，并在日志中以 ``MOCK MODE`` 明确标注。

被 MOCK 模式产出的内容仅为**结构合法**的占位数据（用于单测与 CI），
数据结构可用但内容不代表真实模型推理，业务上不可采信。

依赖策略：仅在标准库 + openai + pydantic 内实现重试与超时，不引入 tenacity 等新依赖。
"""

from __future__ import annotations

import base64
import hashlib
import json
import logging
import random
import re
import threading
import time
import types
import typing
import urllib.error
import urllib.request
from collections import OrderedDict
from typing import Any, Optional

from pydantic import BaseModel, ValidationError

try:  # openai 为运行时可选项：缺失时仍可退化为 Mock（CI 友好）
    from openai import (
        APIConnectionError,
        APIError,
        APITimeoutError,
        InternalServerError,
        OpenAI,
        RateLimitError,
    )
except Exception:  # pragma: no cover - 极端环境下无 openai
    OpenAI = None  # type: ignore[assignment]
    APIConnectionError = APITimeoutError = APIError = RateLimitError = InternalServerError = Exception  # type: ignore

from workbench.config import Settings, get_settings

logger = logging.getLogger(__name__)

# MOCK 标记：出现在日志与占位输出中，便于一眼区分真实推理
MOCK_TAG = "[MOCK MODE]"

# 默认参数（均可被 config / 构造参数 / per-call 覆盖）
DEFAULT_TEMPERATURE = 0.0
DEFAULT_TIMEOUT = 60.0
DEFAULT_MAX_RETRIES = 2
DEFAULT_RETRY_BACKOFF = 1.0
#: 退避上限（秒）——指数退避 + 抖动，避免限流时同步风暴
DEFAULT_BACKOFF_CAP = 8.0
#: 单条消息的最大字符数（超出即**显式截断并留痕**，不静默丢上下文）
DEFAULT_MAX_PROMPT_CHARS = 12000
#: 单张图片的字节上限（视觉请求；超过即明确报错，不做静默压缩）
DEFAULT_MAX_IMAGE_BYTES = 10 * 1024 * 1024
#: 进程内响应缓存容量（0 = 关闭）。同 prompt 同参数直接复用，省时省钱且可复现。
DEFAULT_CACHE_SIZE = 128
#: schema 修复重试次数（把校验错误回喂给模型，而非仅要求"输出合法 JSON"）
DEFAULT_SCHEMA_REPAIRS = 2

# 代码围栏与裸 JSON 提取
_FENCE_RE = re.compile(r"^\s*```(?:json)?\s*(.*?)\s*```\s*$", re.DOTALL | re.IGNORECASE)


class LLMResponseError(RuntimeError):
    """LLM 返回无法按预期解析（JSON 非法 / 结构与 schema 不符）或调用不可用。"""


# ---------------------------------------------------------------------------
# Mock 占位输出生成：按 pydantic schema 的字段注解逐字段构造结构合法值
# ---------------------------------------------------------------------------
def _mock_value(annotation: Any) -> Any:
    """按类型注解生成结构合法的占位值（Mock 专用）。"""
    if annotation is None or annotation is type(None):
        return None
    origin = typing.get_origin(annotation)
    args = typing.get_args(annotation)
    if origin is typing.Literal:
        return args[0] if args else None
    if origin in (typing.Union, types.UnionType):
        non_none = [a for a in args if a is not type(None)]
        return _mock_value(non_none[0]) if non_none else None
    if origin in (list, set, tuple, frozenset):
        return []
    if origin is dict:
        return {}
    if annotation is bool:
        return False
    if annotation is int:
        return 0
    if annotation is float:
        return 0.0
    if annotation is str:
        return MOCK_TAG
    if isinstance(annotation, type) and issubclass(annotation, BaseModel):
        return _mock_payload(annotation)
    return None


def _mock_payload(model: type[BaseModel]) -> dict[str, Any]:
    """为一个 pydantic 模型生成全部字段的占位字典。"""
    return {name: _mock_value(field.annotation) for name, field in model.model_fields.items()}


def _mock_json_payload(schema: Optional[type[BaseModel]]) -> Any:
    """构造 chat_json 的 Mock 返回：有 schema 则返回其实例，否则返回占位 dict。"""
    if schema is None:
        return {"_mock": True, "note": f"{MOCK_TAG} 离线占位输出（未调用真实 LLM）"}
    payload = _mock_payload(schema)
    try:
        return schema.model_validate(payload)
    except ValidationError:  # 占位值不满足校验约束时退化为"结构存在但未校验"的实例
        return schema.model_construct(**payload)


# ---------------------------------------------------------------------------
# JSON 提取
# ---------------------------------------------------------------------------
def _extract_json(text: Optional[str]) -> Optional[dict[str, Any]]:
    """从模型输出中提取 JSON 对象：先去代码围栏，再直解析，最后截取首对花括号。"""
    if not text:
        return None
    stripped = text.strip()
    fence = _FENCE_RE.match(stripped)
    if fence:
        stripped = fence.group(1).strip()
    for candidate in (stripped,):
        try:
            parsed = json.loads(candidate)
        except (ValueError, TypeError):
            continue
        if isinstance(parsed, dict):
            return parsed
        if parsed is not None:
            return {"items": parsed}
    start, end = stripped.find("{"), stripped.rfind("}")
    if start != -1 and end > start:
        try:
            parsed = json.loads(stripped[start : end + 1])
        except (ValueError, TypeError):
            return None
        if isinstance(parsed, dict):
            return parsed
        if parsed is not None:
            return {"items": parsed}
    return None


def _backoff_seconds(attempt: int, base: float = DEFAULT_RETRY_BACKOFF, cap: float = DEFAULT_BACKOFF_CAP) -> float:
    """指数退避 + 抖动，并设上限（限流/网络抖动时不产生同步风暴）。"""
    raw = min(cap, base * (2 ** max(0, attempt)))
    return raw * (0.5 + random.random() * 0.5)  # 抖动到 [0.5x, 1x]


def _prompt_digest(
    base_url: str,
    model: str,
    temperature: float,
    messages: Any,
    response_format: Optional[dict[str, Any]],
) -> str:
    """按 端点+模型+温度+消息+响应格式 生成稳定缓存键。"""
    payload = json.dumps(
        {
            "base_url": base_url,
            "model": model,
            "temperature": temperature,
            "messages": messages,
            "response_format": response_format,
        },
        ensure_ascii=False,
        sort_keys=True,
        default=str,
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


#: 视觉内容块类型（不同 SDK/网关的命名）
_IMAGE_PART_TYPES = frozenset({"image_url", "input_image"})


def _is_image_part(part: Any) -> bool:
    """是否为图片内容块（``{"type": "image_url", ...}``）。"""
    return isinstance(part, dict) and str(part.get("type", "")) in _IMAGE_PART_TYPES


def _part_image_bytes(part: dict[str, Any]) -> int:
    """估算图片内容块的**解码后字节数**（data URL 的 base64 长度 × 3/4）。"""
    payload = part.get("image_url") or part.get("image") or {}
    url = payload.get("url") if isinstance(payload, dict) else payload
    if not isinstance(url, str) or not url.startswith("data:"):
        return 0
    b64 = url.split(",", 1)[1] if "," in url else ""
    return len(b64) * 3 // 4


def _content_text_len(content: Any) -> int:
    """只统计**文本**长度；图片等非文本块不计入字符预算（关键修复）。"""
    if isinstance(content, str):
        return len(content)
    if isinstance(content, (list, tuple)):
        total = 0
        for part in content:
            if isinstance(part, str):
                total += len(part)
            elif isinstance(part, dict) and not _is_image_part(part):
                total += len(str(part.get("text", "")))
        return total
    return len(str(content or ""))


def _truncate_content(content: Any, limit: int) -> tuple[Any, int]:
    """按文本预算截断内容，**图片块原样保留**；返回 ``(content, 已用字符数)``。"""
    if limit <= 0:
        # 预算耗尽：文本一律丢弃，图片保留（否则会突破预算）
        if isinstance(content, (list, tuple)):
            return [p for p in content if isinstance(p, dict) and _is_image_part(p)], 0
        return "", 0
    if isinstance(content, str):
        if len(content) <= limit:
            return content, len(content)
        return content[:limit] + "……（已按上下文预算截断）", limit
    if not isinstance(content, (list, tuple)):
        text = str(content or "")
        return (text[:limit] + "……（已按上下文预算截断）" if len(text) > limit else text,
                min(len(text), limit))

    out: list[Any] = []
    used = 0
    for part in content:
        if not isinstance(part, dict) or _is_image_part(part):
            out.append(part)  # 图片/未知块不截断
            continue
        text = str(part.get("text", ""))
        remaining = max(0, limit - used)
        if len(text) > remaining:
            part = {**part, "text": text[:remaining] + "……（已按上下文预算截断）"}
            text = part["text"]
        out.append(part)
        used += len(text)
    return out, used


def _validate_images(messages: list[dict[str, Any]], max_bytes: int) -> None:
    """校验图片大小：超过上限即**明确报错**（不做静默压缩/截断）。"""
    for message in messages:
        content = message.get("content")
        if not isinstance(content, (list, tuple)):
            continue
        for part in content:
            if not _is_image_part(part):
                continue
            size = _part_image_bytes(part)
            if size > max_bytes:
                raise LLMResponseError(
                    f"图片过大：约 {size / 1024 / 1024:.1f} MB，超过上限 "
                    f"{max_bytes / 1024 / 1024:.1f} MB；请先压缩或降低扫描分辨率"
                )


def _budget_messages(messages: Any, max_chars: int) -> tuple[list[dict[str, Any]], bool]:
    """对超长消息做**显式截断**（保留 system 完整，其余按预算裁剪）。

    **图片内容块不参与字符预算**：base64 图片动辄数十万字符，若按文本截断会破坏
    图片数据（实测：默认 12,000 字符预算下，同一张图只返回「摘要」这类垃圾）。
    图片大小由 :func:`_validate_images` 单独按字节校验。

    返回 ``(messages, truncated)``；``truncated=True`` 时由调用方在日志中留痕。
    """
    items = [dict(m) if isinstance(m, dict) else {"role": "user", "content": str(m)}
             for m in (messages or [])]
    if max_chars <= 0 or not items:
        return items, False
    total = sum(_content_text_len(m.get("content")) for m in items)
    if total <= max_chars:
        return items, False

    # system 消息优先保留；其余从**最早**开始裁剪，最近的用户消息保留最多
    keep_head = [m for m in items if m.get("role") == "system"]
    others = [m for m in items if m.get("role") != "system"]
    head_budget = sum(_content_text_len(m.get("content")) for m in keep_head)
    remain = max(0, max_chars - head_budget)

    kept: list[dict[str, Any]] = []
    for message in reversed(others):
        content = message.get("content")
        # 纯图片消息不占字符预算：始终保留（其大小由字节上限单独校验）
        text_len = _content_text_len(content)
        if text_len > 0 and remain <= 0 and not isinstance(content, (list, tuple)):
            break
        new_content, used = _truncate_content(content, remain)
        kept.append({**message, "content": new_content})
        remain = max(0, remain - used)
    return keep_head + list(reversed(kept)), True


# --------------------------------------------------------------------------- #
# LLM 客户端
# --------------------------------------------------------------------------- #
class LLMClient:
    """OpenAI 兼容 LLM 客户端；离线自动降级 Mock。

    参数
    ----
    settings      : 配置对象（默认 ``get_settings()``）
    base_url/model/api_key : 端点 / 模型 / 密钥覆盖（``None`` 表示沿用 config）
    temperature   : 默认温度
    timeout       : 单次请求超时（秒）
    max_retries   : 网络/限流类错误的最大重试次数（不含首次）
    mock          : ``True`` 强制 Mock、``False`` 强制真实、``None`` 自动（默认）
    """

    def __init__(
        self,
        settings: Optional[Settings] = None,
        *,
        base_url: Optional[str] = None,
        model: Optional[str] = None,
        api_key: Optional[str] = None,
        temperature: float = DEFAULT_TEMPERATURE,
        timeout: float = DEFAULT_TIMEOUT,
        max_retries: int = DEFAULT_MAX_RETRIES,
        max_prompt_chars: int = DEFAULT_MAX_PROMPT_CHARS,
        max_image_bytes: int = DEFAULT_MAX_IMAGE_BYTES,
        cache_size: int = DEFAULT_CACHE_SIZE,
        schema_repairs: int = DEFAULT_SCHEMA_REPAIRS,
        mock: Optional[bool] = None,
    ) -> None:
        self._settings = settings if settings is not None else get_settings()
        self.base_url = base_url or self._settings.LLM_BASE_URL
        self.model = model or self._settings.LLM_MODEL
        # api_key 显式传 None 才读配置；显式空串表示"确实无密钥"
        self.api_key = self._settings.LLM_API_KEY if api_key is None else api_key
        self.temperature = temperature
        self.timeout = timeout
        self.max_retries = max_retries
        self.max_prompt_chars = max_prompt_chars
        self.max_image_bytes = max(0, int(max_image_bytes))
        self.schema_repairs = schema_repairs

        self._mock_forced = mock
        self._degraded = False
        self._mock_logged = False
        self._client: Any = None

        # 进程内响应缓存（LRU）：同 prompt+同参数直接复用，省时省钱且结果可复现
        self._cache_size = max(0, int(cache_size))
        self._cache: "OrderedDict[str, str]" = OrderedDict()
        self._cache_lock = threading.Lock()
        #: 运行统计（供验收/性能报告核对；不含任何密钥）
        self.stats: dict[str, int] = {
            "calls": 0,
            "cache_hits": 0,
            "retries": 0,
            "degraded_to_mock": 0,
            "parse_retries": 0,
            "schema_repairs": 0,
            "prompts_truncated": 0,
            # 流式请求在**尚未产出任何 chunk** 时失败并回退非流式的次数
            "stream_fallback": 0,
        }

        self.mock_notice = (
            "MOCK MODE：未配置 LLM_API_KEY 或端点不可达，返回结构合法的占位输出，"
            "不代表真实模型推理结果。"
        )

    # -- 状态 ----------------------------------------------------------------
    @property
    def is_mock(self) -> bool:
        """是否处于 MOCK 模式（强制、无密钥或已降级）。"""
        if self._mock_forced is True:
            return True
        if self._mock_forced is False:
            return self._degraded
        return (not self.api_key) or self._degraded

    def _ensure_mock_logged(self) -> None:
        if not self._mock_logged:
            logger.warning("%s %s", MOCK_TAG, self.mock_notice)
            self._mock_logged = True

    # -- Mock 输出 -----------------------------------------------------------
    def _mock_chat(self, messages: Any, response_format: Optional[dict[str, Any]] = None) -> str:
        """Mock 的 chat 输出：JSON 请求返回 JSON 串，否则返回带 MOCK 标记的回显。"""
        if response_format and response_format.get("type") == "json_object":
            return json.dumps({"_mock": True, "note": self.mock_notice}, ensure_ascii=False)
        last_user = ""
        for msg in reversed(list(messages or [])):
            if isinstance(msg, dict) and msg.get("role") == "user":
                last_user = str(msg.get("content", ""))
                break
        return f"{MOCK_TAG} 占位回复（未调用真实 LLM）。输入摘要：{last_user[:80]}"

    # -- 响应缓存（LRU，进程内） ---------------------------------------------
    def _cache_get(self, key: str) -> Optional[str]:
        if self._cache_size <= 0:
            return None
        with self._cache_lock:
            value = self._cache.get(key)
            if value is not None:
                self._cache.move_to_end(key)
                self.stats["cache_hits"] += 1
            return value

    def _cache_put(self, key: str, value: str) -> None:
        if self._cache_size <= 0 or not value:
            return
        with self._cache_lock:
            self._cache[key] = value
            self._cache.move_to_end(key)
            while len(self._cache) > self._cache_size:
                self._cache.popitem(last=False)

    # -- 真实调用 ------------------------------------------------------------
    def _ensure_client(self) -> Any:
        if self._client is None:
            if OpenAI is None:
                raise LLMResponseError("openai SDK 不可用，无法发起真实 LLM 调用")
            if not self.api_key:
                raise LLMResponseError("缺少 LLM_API_KEY，无法发起真实 LLM 调用")
            self._client = OpenAI(base_url=self.base_url, api_key=self.api_key, timeout=self.timeout)
        return self._client

    def _raw_chat(
        self,
        messages: Any,
        *,
        temperature: Optional[float],
        response_format: Optional[dict[str, Any]],
        **kwargs: Any,
    ) -> str:
        temp = self.temperature if temperature is None else temperature
        client = self._ensure_client()
        call_kwargs: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "temperature": temp,
            "timeout": self.timeout,
        }
        if response_format is not None:
            call_kwargs["response_format"] = response_format
        call_kwargs.update(kwargs)

        last_exc: Optional[BaseException] = None
        for attempt in range(self.max_retries + 1):
            try:
                resp = client.chat.completions.create(**call_kwargs)
                content = resp.choices[0].message.content
                return content if content is not None else ""
            except (APIConnectionError, APITimeoutError) as exc:
                last_exc = exc
                # 端点不可达：自动模式下运行时降级 Mock
                if self._mock_forced is None:
                    self._degraded = True
                    self.stats["degraded_to_mock"] += 1
                    logger.warning(
                        "%s 端点不可达（%s），运行时降级为 Mock。",
                        MOCK_TAG,
                        exc.__class__.__name__,
                    )
                    self._ensure_mock_logged()
                    return self._mock_chat(messages, response_format)
                if attempt < self.max_retries:
                    self.stats["retries"] += 1
                    time.sleep(_backoff_seconds(attempt))
                    continue
                raise
            except (RateLimitError, InternalServerError) as exc:
                last_exc = exc
                if attempt < self.max_retries:
                    self.stats["retries"] += 1
                    time.sleep(_backoff_seconds(attempt))
                    continue
                raise
        if last_exc is not None:
            raise last_exc
        raise LLMResponseError("LLM 调用未返回结果")

    # -- 流式调用 ------------------------------------------------------------
    def _stream_endpoint(self) -> str:
        """OpenAI 兼容的 ``/chat/completions`` 地址（拼接 ``base_url``）。"""
        base = str(self.base_url or "").rstrip("/")
        if base.endswith("/chat/completions"):
            return base
        return base + "/chat/completions"

    def _stream_headers(self) -> dict[str, str]:
        """流式请求头；**鉴权头只用于请求，绝不写入日志**。"""
        return {
            "Content-Type": "application/json",
            "Accept": "text/event-stream",
            "Authorization": f"Bearer {self.api_key}",
        }

    def chat_stream(
        self,
        messages: Any,
        *,
        temperature: Optional[float] = None,
        **kwargs: Any,
    ) -> typing.Iterator[str]:
        """流式对话：逐段 yield 文本。

        - MOCK 模式：把 :meth:`_mock_chat` 的完整文本**一次性** yield（不伪装真实流，
          调用方据 ``is_mock`` 标注）；
        - 真实模式：向 OpenAI 兼容端点 POST ``stream=true``，逐行解析 ``data: {...}``，
          取 ``choices[0].delta.content``；``[DONE]`` 结束，空 delta / keep-alive 忽略；
        - **尚未产出任何 chunk** 时发生网络/协议异常：回退 :meth:`chat` 并 yield 全文一次，
          同时 ``stats["stream_fallback"] += 1``；
        - **已产出部分 chunk** 后异常：抛 :class:`LLMResponseError`，绝不拼接重复内容。
        """
        if self.is_mock:
            self._ensure_mock_logged()
            yield self._mock_chat(messages)
            return

        temp = self.temperature if temperature is None else temperature
        budgeted, truncated = _budget_messages(messages, self.max_prompt_chars)
        if truncated:
            self.stats["prompts_truncated"] += 1
            logger.warning(
                "提示词超出上下文预算（%d 字符）已显式截断：保留 system 与最近消息。",
                self.max_prompt_chars,
            )
        _validate_images(budgeted, self.max_image_bytes)

        payload: dict[str, Any] = {
            "model": self.model,
            "messages": budgeted,
            "temperature": temp,
            "stream": True,
        }
        payload.update(kwargs)
        request = urllib.request.Request(
            self._stream_endpoint(),
            data=json.dumps(payload, ensure_ascii=False, default=str).encode("utf-8"),
            headers=self._stream_headers(),
            method="POST",
        )

        self.stats["calls"] += 1
        produced = False
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                for raw in response:
                    line = (
                        raw.decode("utf-8", errors="replace")
                        if isinstance(raw, (bytes, bytearray))
                        else str(raw)
                    ).strip()
                    if not line or line.startswith(":"):
                        continue  # 空行 / SSE keep-alive 注释
                    if not line.startswith("data:"):
                        continue
                    body = line[len("data:"):].strip()
                    if body == "[DONE]":
                        break
                    try:
                        chunk = json.loads(body)
                    except (ValueError, TypeError) as exc:
                        raise LLMResponseError(
                            f"流式响应不是合法 JSON：{body[:120]!r}"
                        ) from exc
                    choices = chunk.get("choices") if isinstance(chunk, dict) else None
                    if not isinstance(choices, list) or not choices:
                        continue
                    delta = choices[0].get("delta") if isinstance(choices[0], dict) else None
                    text = delta.get("content") if isinstance(delta, dict) else None
                    if not text:
                        continue
                    produced = True
                    yield str(text)
            return
        except Exception as exc:  # noqa: BLE001 - 统一判定"是否已产出内容"
            if produced:
                raise LLMResponseError(
                    f"流式输出中断（已接收部分内容，拒绝拼接重试）："
                    f"{type(exc).__name__}: {exc}"
                ) from exc
            # 一个 chunk 都没有：回退非流式，并留痕
            self.stats["stream_fallback"] += 1
            logger.warning(
                "流式调用失败（%s: %s），回退非流式。",
                type(exc).__name__,
                exc,
            )
            yield self.chat(messages, temperature=temperature, **kwargs)

    # -- 公共 API ------------------------------------------------------------
    def chat(
        self,
        messages: Any,
        *,
        temperature: Optional[float] = None,
        response_format: Optional[dict[str, Any]] = None,
        use_cache: bool = True,
        **kwargs: Any,
    ) -> str:
        """文本对话；MOCK 模式下返回带标记的占位文本。

        增强点（相对朴素实现）：
        1. **上下文预算**：超长提示按预算**显式截断**并记入 ``stats["prompts_truncated"]``；
        2. **响应缓存**：同 端点+模型+温度+消息+响应格式 直接复用（LRU，可 ``use_cache=False`` 关闭）；
        3. **指数退避 + 抖动**：限流/网络抖动时不再同步重试。
        """
        if self.is_mock:
            self._ensure_mock_logged()
            return self._mock_chat(messages, response_format)

        temp = self.temperature if temperature is None else temperature
        budgeted, truncated = _budget_messages(messages, self.max_prompt_chars)
        if truncated:
            self.stats["prompts_truncated"] += 1
            logger.warning(
                "提示词超出上下文预算（%d 字符）已显式截断：保留 system 与最近消息。",
                self.max_prompt_chars,
            )
        _validate_images(budgeted, self.max_image_bytes)

        key = _prompt_digest(self.base_url, self.model, temp, budgeted, response_format)
        if use_cache:
            cached = self._cache_get(key)
            if cached is not None:
                return cached

        self.stats["calls"] += 1
        out = self._raw_chat(
            budgeted, temperature=temperature, response_format=response_format, **kwargs
        )
        if use_cache:
            self._cache_put(key, out)
        return out

    def chat_vision(
        self,
        images: Any,
        prompt: str,
        *,
        media_types: Optional[list[str]] = None,
        temperature: Optional[float] = None,
        use_cache: bool = True,
    ) -> str:
        """视觉识别：把图片与提示词一起发给多模态模型，返回文本。

        ``images``：``bytes`` 列表，或 ``(bytes, media_type)`` 元组列表。
        图片大小由 :attr:`max_image_bytes` 单独校验；**不参与字符预算截断**。

        MOCK 模式下直接抛 :class:`LLMResponseError`——审计场景绝不返回占位 OCR 文本。
        """
        if self.is_mock:
            self._ensure_mock_logged()
            raise LLMResponseError(
                "视觉识别需要真实多模态模型（LLM_API_KEY）；当前为 MOCK/未配置状态"
            )
        items = list(images or [])
        if not items:
            raise LLMResponseError("未提供图片")

        parts: list[dict[str, Any]] = [{"type": "text", "text": str(prompt)}]
        for index, item in enumerate(items):
            if isinstance(item, (bytes, bytearray)):
                data = bytes(item)
                media = (media_types or [])[index] if media_types and index < len(media_types) else "image/png"
            elif isinstance(item, tuple) and len(item) == 2:
                data, media = bytes(item[0]), str(item[1])
            else:
                raise LLMResponseError(
                    f"images[{index}] 类型非法：需 bytes 或 (bytes, media_type)"
                )
            encoded = base64.b64encode(data).decode("ascii")
            parts.append(
                {"type": "image_url", "image_url": {"url": f"data:{media};base64,{encoded}"}}
            )
        return self.chat(
            [{"role": "user", "content": parts}],
            temperature=temperature,
            use_cache=use_cache,
        )

    def chat_json(
        self,
        messages: Any,
        *,
        schema: Optional[type[BaseModel]] = None,
        temperature: Optional[float] = None,
        max_parse_retries: int = 1,
    ) -> Any:
        """JSON 模式对话；两阶段修复后仍失败则抛清晰异常。

        阶段 1 —— **解析修复**：非合法 JSON 时最多重试 ``max_parse_retries`` 次；
        阶段 2 —— **schema 定向修复**：JSON 合法但**结构与 schema 不符**时，把 pydantic
        的**具体校验错误**回喂给模型做定向修正（最多 ``schema_repairs`` 次）。
        这比"只要求输出合法 JSON"更能收敛，且每次修复都记入 ``stats``。

        返回：``schema`` 为 None 时返回 dict；否则返回 ``schema`` 实例。
        """
        if self.is_mock:
            self._ensure_mock_logged()
            return _mock_json_payload(schema)

        base_messages = list(messages)
        raw = ""
        parsed: Optional[dict[str, Any]] = None

        # ---------------- 阶段 1：拿到合法 JSON ----------------
        for attempt in range(max_parse_retries + 1):
            if attempt:
                self.stats["parse_retries"] += 1
            raw = self.chat(
                base_messages, temperature=temperature, response_format={"type": "json_object"}
            )
            if self.is_mock:  # 本次调用中发生网络降级
                return _mock_json_payload(schema)
            parsed = _extract_json(raw)
            if parsed is not None:
                break
            base_messages = base_messages + [
                {
                    "role": "user",
                    "content": (
                        "你上一次的回复不是合法 JSON。请只输出一个合法 JSON 对象，"
                        "不要包含任何解释、Markdown 代码围栏或额外文字。"
                    ),
                }
            ]

        if parsed is None:
            raise LLMResponseError(
                f"LLM 返回非合法 JSON（已重试 {max_parse_retries} 次）：{raw[:200]!r}"
            )
        if schema is None:
            return parsed

        # ---------------- 阶段 2：schema 定向修复（回喂校验错误） ----------------
        repairs = int(getattr(self, "schema_repairs", DEFAULT_SCHEMA_REPAIRS) or 0)
        repair_messages = list(base_messages)
        last_error = ""
        for repair in range(repairs + 1):
            try:
                return schema.model_validate(parsed)
            except ValidationError as exc:
                last_error = str(exc)
                if repair >= repairs:
                    break
                self.stats["schema_repairs"] += 1
                repair_messages = repair_messages + [
                    {
                        "role": "user",
                        "content": (
                            f"上一次输出的 JSON 不满足 schema {schema.__name__} 的约束，"
                            f"校验错误如下：\n{last_error[:800]}\n"
                            "请只输出**修正后**的完整合法 JSON 对象（不要解释、不要代码围栏）。"
                        ),
                    }
                ]
                raw = self.chat(
                    repair_messages,
                    temperature=temperature,
                    response_format={"type": "json_object"},
                    use_cache=False,
                )
                if self.is_mock:
                    return _mock_json_payload(schema)
                reparsed = _extract_json(raw)
                if reparsed is None:
                    break
                parsed = reparsed

        raise LLMResponseError(
            f"LLM 返回 JSON 与 schema {schema.__name__} 不符"
            f"（已做 {repairs} 次定向修复）：{last_error}"
        )


class MockLLMClient(LLMClient):
    """显式 Mock 客户端：始终离线占位，绝不发起网络请求。"""

    def __init__(self, **kwargs: Any) -> None:
        kwargs["mock"] = True
        kwargs.setdefault("api_key", "")
        super().__init__(**kwargs)


def build_llm_client(settings: Optional[Settings] = None, **kwargs: Any) -> LLMClient:
    """工厂：按 config 构造客户端；无密钥时自动得到 Mock 行为（``LLMClient`` 内建降级）。

    ``LLM_MOCK=true`` 时强制 Mock（测试隔离 / 离线演示），即使已配置密钥也不触网。

    ``LLM_LOCAL_ONLY=true``（客户资料保密模式）时：**远程端点一律禁用**——
    若不是本机/内网地址，强制进入 MOCK 并告警，确保数据不出本机。
    """
    active = settings if settings is not None else get_settings()
    if getattr(active, "LLM_MOCK", False) and "mock" not in kwargs:
        kwargs["mock"] = True
    if getattr(active, "LLM_LOCAL_ONLY", False):
        endpoint = str(kwargs.get("base_url") or active.LLM_BASE_URL or "")
        if not _is_local_endpoint(endpoint):
            kwargs["mock"] = True
            logger.warning(
                "LLM_LOCAL_ONLY=true：远程端点 %s 已禁用（数据不出本机），进入 MOCK 模式；"
                "如需真实推理请配置本地 Ollama 等本机端点。",
                endpoint or "(未配置)",
            )
    return LLMClient(settings=active, **kwargs)


def _is_local_endpoint(url: str) -> bool:
    """是否为"不离开本机/内网"的端点（localhost、127/8、::1、10/8、192.168/16、172.16/12）。"""
    import ipaddress
    import urllib.parse

    try:
        parsed = urllib.parse.urlparse(url if "://" in url else f"http://{url}")
        host = (parsed.hostname or "").strip().lower()
    except Exception:  # noqa: BLE001
        return False
    if not host:
        return False
    if host in ("localhost", "::1", "0.0.0.0"):
        return True
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return False
    return bool(ip.is_loopback or ip.is_private)
