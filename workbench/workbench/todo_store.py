"""人工答复式待办存储（human-answer-todo，spec AC-1…30 / plan 步骤 1）。

按账套指纹隔离（沿用 ai_tasks 目录模式）；原子写沿用 run_store 样板
（唯一 tmp 名 + os.replace + WinError32 有界重试）；**损坏拒写**（PRD FR-12，
不同于 ai_tasks 的静默空台账）；同项目写入 RLock 串行。

关闭权归人工（D-0006）：执行者恒为人工；会话答复由宿主消费一次性许可直记，
AI 侧无答复/取消能力。状态机：待答复 → 已答复/已取消（终态，不可复活）。
"""
from __future__ import annotations

import json
import logging
import os
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Optional
from uuid import uuid4

from workbench.engine.workpaper_editor import account_fingerprint
from workbench.paths import out_dir

logger = logging.getLogger(__name__)

__all__ = [
    "TODO_ROOT",
    "STATUSES",
    "TYPES",
    "TodoError",
    "TodoNotFoundError",
    "TodoClosedError",
    "TodoCorruptError",
    "TodoGateError",
    "TodoStore",
    "store_for",
]

#: 待办根目录（遵循 ``WORKBENCH_OUT_DIR`` 隔离）
TODO_ROOT: Path = out_dir("待办")

STATUSES: tuple[str, ...] = ("待答复", "已答复", "已取消")
TYPES: tuple[str, ...] = ("选择", "文本", "会话")
ORIGINS: tuple[str, ...] = ("AI", "人工")

#: 文本答复最小长度 / 取消原因最小长度（PRD FR-05 / FR-07）
MIN_ANSWER_CHARS = 8
MIN_CANCEL_REASON_CHARS = 4


class TodoError(ValueError):
    """待办操作错误（参数/状态不合法，HTTP 400）。"""


class TodoNotFoundError(KeyError):
    """编号不存在（HTTP 404）。"""


class TodoClosedError(Exception):
    """已关闭待办再答复/取消（HTTP 409，终态守卫 C7）。"""


class TodoCorruptError(Exception):
    """数据损坏：拒绝覆盖，要求人工检查（HTTP 409，FR-12）。"""


class TodoGateError(Exception):
    """未答复阻断门禁（HTTP 403）；携带未答复编号列表（FR-10）。"""

    def __init__(self, ids: list[str], scope: str) -> None:
        self.ids = list(ids)
        self.scope = scope
        super().__init__(f"还有 {len(self.ids)} 条待办待人工答复（{scope}）：" + "、".join(self.ids))


_LOCKS: dict[str, threading.RLock] = {}
_LOCKS_GUARD = threading.Lock()

#: 一次性答复许可（D-0006）：内存态，按存储目录 → {待办编号: 令牌}。
#: 不落盘——进程重启即失效（安全方向：宁可重新 armed，不可重放关闭）。
_PERMITS: dict[str, dict[str, str]] = {}
_PERMIT_LOCK = threading.Lock()


def _lock_for(key: str) -> threading.RLock:
    with _LOCKS_GUARD:
        lock = _LOCKS.get(key)
        if lock is None:
            lock = threading.RLock()
            _LOCKS[key] = lock
        return lock


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _text(value: Any) -> str:
    return str(value if value is not None else "").strip()


class TodoStore:
    """按账套隔离的人工答复式待办存储。"""

    def __init__(self, root: Optional[str | Path] = None, fingerprint: str = "") -> None:
        base = Path(root) if root else TODO_ROOT
        self.dir = base / (fingerprint or "未命名账套")
        self.path = self.dir / "todos.json"
        self.log_path = self.dir / "todo_log.jsonl"
        self._lock = _lock_for(str(self.dir.resolve()))

    # -- 读写 --------------------------------------------------------------- #
    def load(self) -> dict[str, Any]:
        """返回 ``{version, seq, todos, counts, total}``；缺失=空台账，损坏=拒写抛错。"""
        if not self.path.is_file():
            return self._empty()
        try:
            payload = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise TodoCorruptError(
                f"待办数据损坏，已拒绝覆盖，请人工检查：{self.path}（{type(exc).__name__}: {exc}）"
            ) from exc
        if (
            not isinstance(payload, dict)
            or payload.get("version") != 1
            or not isinstance(payload.get("todos"), list)
        ):
            raise TodoCorruptError(
                f"待办数据损坏，已拒绝覆盖，请人工检查：{self.path}（version/结构不符）"
            )
        todos = [t for t in payload["todos"] if isinstance(t, dict)]
        counts = {status: 0 for status in STATUSES}
        for todo in todos:
            status = _text(todo.get("status"))
            if status in counts:
                counts[status] += 1
        return {
            "kind": "todos",
            "version": 1,
            "seq": int(payload.get("seq", 0)),
            "todos": todos,
            "counts": counts,
            "total": len(todos),
        }

    @staticmethod
    def _empty() -> dict[str, Any]:
        return {
            "kind": "todos",
            "version": 1,
            "seq": 0,
            "todos": [],
            "counts": {status: 0 for status in STATUSES},
            "total": 0,
        }

    def _save(self, data: dict[str, Any]) -> None:
        """原子写（run_store 样板）：唯一 tmp 名 + replace + 有界重试，绝不吞错。"""
        self.dir.mkdir(parents=True, exist_ok=True)
        payload = {
            "version": 1,
            "updated_at": _now(),
            "seq": int(data.get("seq", 0)),
            "todos": data.get("todos", []),
        }
        text = json.dumps(payload, ensure_ascii=False, indent=1, allow_nan=False) + "\n"
        tmp = self.path.with_name(
            f".{self.path.name}.{os.getpid()}.{threading.get_ident()}.{uuid4().hex[:8]}.tmp"
        )
        try:
            tmp.write_text(text, encoding="utf-8")
            last_error: OSError | None = None
            for attempt in range(3):
                try:
                    os.replace(tmp, self.path)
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
            raise TodoError(f"待办数据写入失败：{self.path}（{type(exc).__name__}: {exc}）") from exc

    def _append_log(self, entry: dict[str, Any]) -> None:
        """流程记录只追加（C8）：不删除、不改写。"""
        self.dir.mkdir(parents=True, exist_ok=True)
        record = {"ts": _now(), **entry}
        with self.log_path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")

    # -- 创建 --------------------------------------------------------------- #
    def create(
        self,
        *,
        title: str,
        question: str,
        type: str,
        options: Optional[list[str]] = None,
        allow_other: bool = True,
        origin: str = "AI",
        creator: str = "",
        workpaper_id: Optional[int] = None,
    ) -> dict[str, Any]:
        title = _text(title)
        question = _text(question)
        if not title:
            raise TodoError("请填写标题")
        if len(title) > 200:
            raise TodoError("标题不能超过 200 字")
        if not question:
            raise TodoError("缺少问题：待办必须写明要向人工确认什么")
        if len(question) > 2000:
            raise TodoError("问题不能超过 2000 字")
        if type not in TYPES:
            raise TodoError("答复类型只能是选择、文本或会话")
        if origin not in ORIGINS:
            raise TodoError("来源只能是 AI 或人工")
        cleaned_options: list[str] = []
        if type == "选择":
            if not isinstance(options, list):
                raise TodoError("选择题至少 2 个、最多 6 个选项")
            cleaned_options = [_text(o) for o in options]
            if len(cleaned_options) < 2:
                raise TodoError("选择题至少 2 个选项")
            if len(cleaned_options) > 6:
                raise TodoError("选择题最多 6 个选项")
            if any(not o for o in cleaned_options):
                raise TodoError("选项不能为空")
            if len(set(cleaned_options)) != len(cleaned_options):
                raise TodoError("选项不能重复")
        paper: Optional[int] = None
        if workpaper_id is not None and _text(workpaper_id) != "":
            try:
                paper = int(workpaper_id)
            except (TypeError, ValueError) as exc:
                raise TodoError("关联底稿编号须为整数") from exc
        with self._lock:
            data = self.load()
            seq = int(data["seq"]) + 1
            todo = {
                "id": f"T-{seq:04d}",
                "title": title,
                "question": question,
                "type": type,
                "options": cleaned_options,
                "allow_other": bool(allow_other),
                "origin": origin,
                "creator": _text(creator) or origin,
                "workpaper_id": paper,
                "status": "待答复",
                "created_at": _now(),
                "closed_at": None,
                "answer": None,
            }
            data["todos"].append(todo)
            data["seq"] = seq
            self._save(data)
            self._append_log({
                "id": todo["id"], "action": "create", "actor": todo["creator"],
                "origin": origin, "title": title, "type": type,
            })
            return todo

    # -- 查询 --------------------------------------------------------------- #
    def get(self, todo_id: str) -> dict[str, Any]:
        for todo in self.load()["todos"]:
            if todo.get("id") == todo_id:
                return todo
        raise TodoNotFoundError(f"找不到该待办：{todo_id}")

    def summary(self) -> dict[str, Any]:
        """汇总实时派生（C10）：计数 + 最多 10 条未答复摘要。"""
        data = self.load()
        pending = [
            {
                "id": t["id"], "title": t.get("title", ""), "type": t.get("type", ""),
                "origin": t.get("origin", ""), "workpaper_id": t.get("workpaper_id"),
            }
            for t in data["todos"] if t.get("status") == "待答复"
        ]
        return {"counts": data["counts"], "total": data["total"], "pending": pending[:10]}

    def unanswered_ids(self, workpaper_id: Optional[int] = None) -> list[str]:
        """门禁取数：项目级或按关联底稿的未答复编号（创建时间序）。"""
        ids: list[str] = []
        for todo in self.load()["todos"]:
            if todo.get("status") != "待答复":
                continue
            if workpaper_id is not None and todo.get("workpaper_id") != workpaper_id:
                continue
            ids.append(str(todo.get("id")))
        return ids

    def unanswered_by_workpaper(self) -> dict[str, list[str]]:
        """回灌批量门禁：底稿 ID → 未答复待办编号；无关联底稿不进入此映射。"""
        result: dict[str, list[str]] = {}
        for todo in self.load()["todos"]:
            if todo.get("status") != "待答复" or todo.get("workpaper_id") is None:
                continue
            key = str(todo.get("workpaper_id"))
            result.setdefault(key, []).append(str(todo.get("id")))
        return result

    # -- 关闭（执行者恒人工，D-0006） --------------------------------------- #
    def _find_open(self, data: dict[str, Any], todo_id: str) -> dict[str, Any]:
        for todo in data["todos"]:
            if todo.get("id") == todo_id:
                if todo.get("status") != "待答复":
                    raise TodoClosedError("该待办已关闭，不能再次答复或取消")
                return todo
        raise TodoNotFoundError(f"找不到该待办：{todo_id}")

    def answer(
        self,
        todo_id: str,
        *,
        option: Optional[str] = None,
        text: Optional[str] = None,
        channel: str = "客户端",
        actor: str = "人工",
        recorder: str = "",
    ) -> dict[str, Any]:
        """人工答复关闭：选择/文本走客户端；会话渠道由宿主消费许可后直记（引文=人工原话）。

        ``recorder`` 缺省 ``AI转录``（宿主 chat 路径）；客户端纯人工直答传 ``人工``。
        """
        text = _text(text)
        with self._lock:
            data = self.load()
            todo = self._find_open(data, todo_id)
            kind = todo.get("type")
            answer: dict[str, Any]
            if channel == "会话":
                if kind != "会话":
                    raise TodoError("该待办不是会话题，不能以会话渠道答复")
                if not text:
                    raise TodoError("会话答复必须附人工原话")
                answer = {
                    "type": "会话", "text": text, "quote": text,
                    "channel": "会话", "recorder": _text(recorder) or "AI转录",
                }
            elif kind == "选择":
                letter = _text(option).upper()
                options = todo.get("options") or []
                if letter == "其他":
                    if not todo.get("allow_other", True):
                        raise TodoError("该待办不允许自定义其他答复")
                    if not text:
                        raise TodoError("请填写其他处理方式")
                    answer = {
                        "type": "其他", "option_letter": "其他",
                        "option_text": text, "text": text, "quote": "",
                        "channel": "客户端", "recorder": "人工",
                    }
                else:
                    if not letter:
                        raise TodoError("请选择一个处理方式")
                    idx = ord(letter) - ord("A") if len(letter) == 1 and "A" <= letter <= "F" else -1
                    if idx < 0 or idx >= len(options):
                        raise TodoError("该选项不属于当前待办")
                    answer = {
                        "type": "选项", "option_letter": letter,
                        "option_text": options[idx], "quote": "",
                        "channel": "客户端", "recorder": "人工",
                    }
            elif kind == "文本":
                if len(text) < MIN_ANSWER_CHARS:
                    raise TodoError(f"答复内容至少 {MIN_ANSWER_CHARS} 个字，请补充结论、依据与存放位置")
                answer = {
                    "type": "文本", "text": text, "quote": text,
                    "channel": "客户端", "recorder": "人工",
                }
            else:
                raise TodoError("不支持的待办类型")
            answer.update({"executor": "人工", "actor": _text(actor) or "人工", "time": _now()})
            todo["status"] = "已答复"
            todo["closed_at"] = answer["time"]
            todo["answer"] = answer
            self._save(data)
            self._append_log({
                "id": todo_id, "action": "answer", "actor": answer["actor"],
                "channel": answer["channel"], "recorder": answer["recorder"],
                "type": answer["type"],
            })
            return {"todo": todo, "counts": self.load()["counts"]}

    def cancel(self, todo_id: str, *, reason: str, actor: str = "人工") -> dict[str, Any]:
        """人工取消（C5）：原因≥4字，终态，不产生答复记录。"""
        reason = _text(reason)
        if len(reason) < MIN_CANCEL_REASON_CHARS:
            raise TodoError(f"取消原因至少 {MIN_CANCEL_REASON_CHARS} 个字")
        with self._lock:
            data = self.load()
            todo = self._find_open(data, todo_id)
            todo["status"] = "已取消"
            todo["closed_at"] = _now()
            todo["cancel_reason"] = reason
            self._save(data)
            self._append_log({
                "id": todo_id, "action": "cancel", "actor": _text(actor) or "人工",
                "channel": "客户端", "reason": reason,
            })
            return {"todo": todo, "counts": self.load()["counts"]}

    # -- 一次性答复许可（D-0006：宿主直记，AI 无答复能力） ------------------- #
    def _permit_key(self) -> str:
        return str(self.dir.resolve())

    def arm(self, todo_id: str) -> dict[str, str]:
        """进入答复态时签发许可：绑定编号、单次消费；已关闭/不存在拒绝。"""
        with self._lock:
            data = self.load()
            self._find_open(data, todo_id)
        token = uuid4().hex
        with _PERMIT_LOCK:
            _PERMITS.setdefault(self._permit_key(), {})[todo_id] = token
        return {"id": todo_id, "permit": token}

    def peek_permit(self, todo_id: str, token: str) -> bool:
        """校验许可（不消费）：chat 路径先校验→存答复→再消费（plan R1）。"""
        with _PERMIT_LOCK:
            return _PERMITS.get(self._permit_key(), {}).get(todo_id) == token and bool(token)

    def consume_permit(self, todo_id: str, token: str) -> bool:
        """单次消费：匹配即删除；重放/跨编号/过期一律 False。"""
        with _PERMIT_LOCK:
            bucket = _PERMITS.get(self._permit_key(), {})
            if token and bucket.get(todo_id) == token:
                del bucket[todo_id]
                return True
            return False

    def disarm(self, todo_id: str) -> None:
        """退出答复态：许可失效，待办不关闭（AC-13）。"""
        with _PERMIT_LOCK:
            _PERMITS.get(self._permit_key(), {}).pop(todo_id, None)


def store_for(source: str, root: Optional[str | Path] = None) -> TodoStore:
    """按账套来源构造待办存储（项目隔离 C11）。

    ``root=None`` 时按源项目重定向到其自身产物目录/待办（pine-pi C2/AC-4：
    当前=A 时为 B 创建待办须落 B 目录）；非发现项目沿用 ``TODO_ROOT``。
    """
    if root is None:
        from workbench import project_overview

        root = project_overview.todo_root_for_source(source)
    return TodoStore(root, account_fingerprint(source))
