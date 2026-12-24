# -*- coding: utf-8 -*-
"""对话会话领域模型。

消息与会话均为纯数据对象，可无损 ``to_dict()`` / ``from_dict()``，
便于落盘为 ``<session_id>.json`` 并在重启后恢复。
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

__all__ = ["ChatMessage", "ChatSession", "new_session_id"]


def _now() -> str:
    """带微秒的本地时间戳（字符串可直接按时间倒序排序）。"""
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S.%f")


def _new_message_id() -> str:
    return "msg_" + uuid.uuid4().hex[:12]


def new_session_id() -> str:
    """生成会话 ID：``chat_`` + 12 位十六进制。"""
    return "chat_" + uuid.uuid4().hex[:12]


@dataclass
class ChatMessage:
    """一条对话消息。"""

    id: str = field(default_factory=_new_message_id)
    role: str = "user"
    content: str = ""
    created_at: str = field(default_factory=_now)
    evidence_refs: list[str] = field(default_factory=list)
    is_mock: bool = False
    warnings: list[str] = field(default_factory=list)
    meta: dict = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "role": self.role,
            "content": self.content,
            "created_at": self.created_at,
            "evidence_refs": list(self.evidence_refs),
            "is_mock": bool(self.is_mock),
            "warnings": list(self.warnings),
            "meta": dict(self.meta),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "ChatMessage":
        payload = data if isinstance(data, dict) else {}
        return cls(
            id=str(payload.get("id") or _new_message_id()),
            role=str(payload.get("role") or "user"),
            content=str(payload.get("content") or ""),
            created_at=str(payload.get("created_at") or _now()),
            evidence_refs=[str(x) for x in (payload.get("evidence_refs") or [])],
            is_mock=bool(payload.get("is_mock", False)),
            warnings=[str(x) for x in (payload.get("warnings") or [])],
            meta=dict(payload.get("meta") or {}),
        )


@dataclass
class ChatSession:
    """一个多轮对话会话。"""

    id: str = field(default_factory=new_session_id)
    title: str = "新对话"
    created_at: str = field(default_factory=_now)
    updated_at: str = field(default_factory=_now)
    messages: list[ChatMessage] = field(default_factory=list)
    tool_events: list[dict] = field(default_factory=list)
    meta: dict = field(default_factory=dict)

    def touch(self) -> None:
        """刷新 ``updated_at``（会话内容变化时调用）。"""
        self.updated_at = _now()

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "title": self.title,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "messages": [m.to_dict() for m in self.messages],
            "tool_events": [dict(e) for e in self.tool_events],
            "meta": dict(self.meta),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "ChatSession":
        payload = data if isinstance(data, dict) else {}
        raw_messages = payload.get("messages") or []
        return cls(
            id=str(payload.get("id") or new_session_id()),
            title=str(payload.get("title") or "新对话"),
            created_at=str(payload.get("created_at") or _now()),
            updated_at=str(payload.get("updated_at") or _now()),
            messages=[
                ChatMessage.from_dict(m) for m in raw_messages if isinstance(m, dict)
            ],
            tool_events=[
                dict(e) for e in (payload.get("tool_events") or []) if isinstance(e, dict)
            ],
            meta=dict(payload.get("meta") or {}),
        )
