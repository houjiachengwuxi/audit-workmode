# -*- coding: utf-8 -*-
"""对话功能会话层：会话模型与本地持久化。

只负责"对话历史"的领域对象与落盘，不涉及证据构建与模型调用。
"""

from __future__ import annotations

from workbench.chat.session import ChatMessage, ChatSession, new_session_id
from workbench.chat.store import ChatSessionError, ChatStore

__all__ = [
    "ChatMessage",
    "ChatSession",
    "ChatSessionError",
    "ChatStore",
    "new_session_id",
]
