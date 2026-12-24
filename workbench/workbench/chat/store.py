# -*- coding: utf-8 -*-
"""对话会话的本地持久化。

每个会话一个 ``<session_id>.json``，写入走"临时文件 + ``os.replace``"的原子替换，
避免进程中断留下半截 JSON。所有读改写由进程内锁串行化。

存储根目录
----------
1. 构造参数 ``root``（测试用 ``tmp_path`` 隔离）
2. 环境变量 ``WORKBENCH_CHAT_DIR``
3. 默认 ``<当前工作目录>/输出/chat_sessions``
"""

from __future__ import annotations

import json
import os
import re
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional, Union

from workbench.chat.session import ChatMessage, ChatSession

__all__ = ["ChatSessionError", "ChatStore", "DEFAULT_TITLE"]

DEFAULT_TITLE = "新对话"

#: 会话 ID 同时用作文件名：只允许安全字符，杜绝路径穿越
_SESSION_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,79}$")

#: 按会话串行化读改写。
#:
#: 早期用一把**全局锁**，压测显示 32 并发下 p50 从 11ms 升到 179ms、吞吐卡在约 130 req/s；
#: 而每个 SSE 请求都在**自己的会话**里写，跨会话并无共享状态。改为按会话分锁后，
#: 同会话仍严格串行（避免丢消息），跨会话可并行。
_SESSION_LOCKS: dict[str, threading.RLock] = {}
_LOCKS_GUARD = threading.Lock()


def _lock_for(session_id: str) -> threading.RLock:
    """取该会话专属可重入锁（首次使用时创建）。"""
    with _LOCKS_GUARD:
        lock = _SESSION_LOCKS.get(session_id)
        if lock is None:
            lock = threading.RLock()
            _SESSION_LOCKS[session_id] = lock
        return lock

#: 工具事件允许的状态（缺省 ``completed``）
TOOL_EVENT_STATUSES = ("started", "completed", "failed")

#: 会话 meta 中与账套快照相关的键（缺失按空字符串处理）
SNAPSHOT_META_KEYS = ("snapshot_id", "entity", "period")


class ChatSessionError(RuntimeError):
    """会话不存在或会话 ID / 标题非法。"""


def _title_from_text(text: str, limit: int = 30) -> str:
    """把一段文本压成标题：空白折叠 + 截断。"""
    cleaned = " ".join(str(text or "").split())
    return cleaned[:limit] or DEFAULT_TITLE


class ChatStore:
    """会话文件库（每个会话一个 JSON）。"""

    def __init__(self, root: Optional[Union[str, Path]] = None) -> None:
        if root is not None:
            self.root = Path(root)
        else:
            raw = os.environ.get("WORKBENCH_CHAT_DIR")
            self.root = (
                Path(raw) if raw and raw.strip()
                else Path.cwd() / "输出" / "chat_sessions"
            )
        self.root = self.root.expanduser()

    # -- 基础 -------------------------------------------------------------
    def _ensure(self) -> None:
        self.root.mkdir(parents=True, exist_ok=True)

    @staticmethod
    def _validate_id(session_id: str) -> str:
        text = str(session_id or "").strip()
        if not _SESSION_ID_RE.match(text):
            raise ChatSessionError(f"session_id 非法：{session_id!r}")
        return text

    def _path(self, session_id: str) -> Path:
        return self.root / f"{self._validate_id(session_id)}.json"

    def _load(self, session_id: str) -> ChatSession:
        path = self._path(session_id)
        if not path.is_file():
            raise ChatSessionError(f"会话不存在：{session_id}")
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise ChatSessionError(f"会话文件损坏：{session_id}（{exc}）") from exc
        session = ChatSession.from_dict(payload)
        session.id = self._validate_id(session_id)
        return session

    def _save(self, session: ChatSession) -> None:
        try:
            self._ensure()
        except OSError as exc:
            # 目录不可写（含被文件占位）→ 显式会话错误，调用方不得静默回落
            raise ChatSessionError(
                f"会话写入失败：{session.id}（{type(exc).__name__}: {exc}）"
            ) from exc
        path = self._path(session.id)
        # 临时文件名带进程/线程/随机串：避免并发写同一会话时争用同一个 .tmp。
        tmp = path.with_name(
            f".{path.name}.{os.getpid()}.{threading.get_ident()}.{uuid.uuid4().hex[:8]}.tmp"
        )
        try:
            tmp.write_text(
                json.dumps(session.to_dict(), ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            last_error: OSError | None = None
            # 读侧不再持锁（原子替换保证读到完整文件），Windows 上短时占用需退避重试
            for attempt in range(3):
                try:
                    os.replace(tmp, path)
                    last_error = None
                    break
                except OSError as exc:
                    last_error = exc
                    time.sleep(0.02 * (2 ** attempt))
            if last_error is not None:
                raise last_error
        except OSError as exc:
            try:
                tmp.unlink()
            except OSError:
                pass
            raise ChatSessionError(
                f"会话写入失败：{session.id}（{type(exc).__name__}: {exc}）"
            ) from exc

    # -- 会话生命周期 -----------------------------------------------------
    def create(
        self, title: str = DEFAULT_TITLE, meta: Optional[dict[str, Any]] = None
    ) -> ChatSession:
        """新建并落盘一个会话（``meta`` 用于携带账套快照绑定）。

        会话 ID 随机生成、文件互不相同，故无需加锁。
        """
        session = ChatSession(title=_title_from_text(title))
        normalized = {str(k): v for k, v in dict(meta or {}).items()}
        for key in SNAPSHOT_META_KEYS:
            normalized[key] = str(normalized.get(key) or "").strip()
        # 会话归属（pine-pi 多项目隔离）：source 规范化，缺省空串=遗留会话
        normalized["source"] = str(normalized.get("source") or "").strip()
        session.meta = normalized
        self._save(session)
        return session

    def bind_snapshot(
        self,
        session_id: str,
        snapshot_id: str,
        entity: str = "",
        period: str = "",
    ) -> ChatSession:
        """把会话绑定到某个账套快照（防止跨主体/跨期间串话）。

        - 会话未绑定且 ``snapshot_id`` 非空 → 写入绑定；
        - 已绑定同一 ``snapshot_id`` → 幂等返回，不覆盖既有 entity/period；
        - 已绑定不同 ``snapshot_id`` → 抛 :class:`ChatSessionError`，绝不覆盖。
        """
        target = str(snapshot_id or "").strip()
        with _lock_for(session_id):
            session = self._load(session_id)
            current = str(session.meta.get("snapshot_id") or "").strip()
            if current and target and current != target:
                raise ChatSessionError(
                    f"会话已绑定其他账套快照：{current}（请求 {target}）；"
                    "如需切换账套请新建会话，避免跨主体/跨期间串话"
                )
            if not target:
                return session
            if current:
                return session
            session.meta["snapshot_id"] = target
            session.meta["entity"] = str(entity or "").strip()
            session.meta["period"] = str(period or "").strip()
            session.touch()
            self._save(session)
            return session

    def get(self, session_id: str) -> ChatSession:
        """读取会话全文；不存在抛 :class:`ChatSessionError`。"""
        with _lock_for(session_id):
            return self._load(session_id)

    def list(self, limit: int = 50) -> list[dict[str, Any]]:
        """按 ``updated_at`` 倒序返回会话摘要（``limit<=0`` 表示全部）。

        读侧不加锁：写入走 ``os.replace`` 原子替换，读到的要么是旧版本、要么是新版本，
        不会出现半截 JSON；加锁反而会把并发的“写各会话”串行化。
        """
        items: list[dict[str, Any]] = []
        if not self.root.is_dir():
            return items
        for path in self.root.glob("*.json"):
            if not _SESSION_ID_RE.match(path.stem):
                continue
            try:
                session = self._load(path.stem)
            except ChatSessionError:
                continue  # 单份损坏不影响列表
            last = session.messages[-1].content if session.messages else ""
            items.append(
                {
                    "id": session.id,
                    "title": session.title,
                    "created_at": session.created_at,
                    "updated_at": session.updated_at,
                    "message_count": len(session.messages),
                    "last_message": " ".join(last.split())[:80],
                }
            )
        items.sort(
            key=lambda d: (d.get("updated_at", ""), d.get("created_at", ""), d.get("id", "")),
            reverse=True,
        )
        return items[:limit] if limit and limit > 0 else items

    def rename(self, session_id: str, title: str) -> ChatSession:
        """重命名会话。"""
        new_title = " ".join(str(title or "").split())
        if not new_title:
            raise ChatSessionError("标题不能为空")
        with _lock_for(session_id):
            session = self._load(session_id)
            session.title = new_title
            session.touch()
            self._save(session)
            return session

    def delete(self, session_id: str) -> None:
        """删除会话文件；不存在抛 :class:`ChatSessionError`。"""
        with _lock_for(session_id):
            path = self._path(session_id)
            if not path.is_file():
                raise ChatSessionError(f"会话不存在：{session_id}")
            path.unlink()

    # -- 追加 -------------------------------------------------------------
    def append_message(
        self, session_id: str, message: Union[ChatMessage, dict[str, Any]]
    ) -> ChatMessage:
        """追加一条消息并刷新 ``updated_at``；首条用户消息决定默认标题。"""
        msg = message if isinstance(message, ChatMessage) else ChatMessage.from_dict(message)
        with _lock_for(session_id):
            session = self._load(session_id)
            session.messages.append(msg)
            if (
                msg.role == "user"
                and msg.content.strip()
                and session.title.strip() in ("", DEFAULT_TITLE)
            ):
                session.title = _title_from_text(msg.content)
            session.touch()
            self._save(session)
            return msg

    def append_tool_event(self, session_id: str, event: dict[str, Any]) -> dict[str, Any]:
        """追加一条工具调用事件（工具名/入参摘要/结果摘要由调用方决定）。

        事件必须含非空 ``tool``，``status`` 只能是 ``started/completed/failed``
        （缺省 ``completed``）；``id`` 与 ``created_at``（UTC ISO）由本方法补齐。
        """
        payload = dict(event or {})
        tool = str(payload.get("tool") or "").strip()
        if not tool:
            raise ChatSessionError("工具事件缺少 tool")
        status = str(payload.get("status") or "completed").strip().lower()
        if status not in TOOL_EVENT_STATUSES:
            raise ChatSessionError(
                f"工具事件 status 非法：{status!r}（须为 started/completed/failed）"
            )
        refs = payload.get("evidence_refs")
        payload.update(
            {
                "id": str(payload.get("id") or ("evt_" + uuid.uuid4().hex[:12])),
                "tool": tool,
                "status": status,
                "args_summary": str(payload.get("args_summary") or ""),
                "result_summary": str(payload.get("result_summary") or ""),
                "evidence_refs": [str(r) for r in refs] if isinstance(refs, (list, tuple)) else [],
                "created_at": str(
                    payload.get("created_at")
                    or datetime.now(timezone.utc).isoformat(timespec="seconds")
                ),
            }
        )
        with _lock_for(session_id):
            session = self._load(session_id)
            session.tool_events.append(payload)
            session.touch()
            self._save(session)
            return dict(payload)
