"""待办 API 端点（human-answer-todo，plan 步骤 2）。

存储/校验/状态机/许可全部在 :mod:`workbench.todo_store`；本模块只做 HTTP 语义转接。
关闭权归人工（D-0006）：answer/cancel 执行者恒人工；AI 侧（扩展 ap_todo）仅创建/列出。
"""
from __future__ import annotations

from typing import Any

from workbench.todo_store import TodoError, store_for


def ep_todos(source: str) -> dict[str, Any]:
    store = store_for(source)
    data = store.load()
    summary = store.summary()
    return {
        "kind": "todos",
        "todos": data["todos"],
        "counts": summary["counts"],
        "total": data["total"],
        "pending": summary["pending"],
    }


def ep_post_todos(source: str, body: dict[str, Any]) -> dict[str, Any]:
    store = store_for(source)
    todo = store.create(
        title=body.get("title"),
        question=body.get("question"),
        type=body.get("type"),
        options=body.get("options"),
        allow_other=body.get("allow_other", True),
        origin=str(body.get("origin") or "人工"),
        creator=str(body.get("creator") or ""),
        workpaper_id=body.get("workpaper_id"),
    )
    return {"todo": todo, "counts": store.load()["counts"]}


def ep_post_todo_answer(source: str, body: dict[str, Any]) -> dict[str, Any]:
    store = store_for(source)
    todo_id = str(body.get("id") or "")
    actor = str(body.get("actor") or "人工")
    channel = str(body.get("channel") or "客户端")
    if channel not in ("客户端", "会话"):
        raise TodoError("答复渠道只能是客户端或会话")
    if channel == "会话":
        # 会话题纯人工直答（D-0006）：校验一次性许可 → 存答复 → 消费，全程无 LLM
        permit = str(body.get("permit") or "")
        if not store.peek_permit(todo_id, permit):
            raise TodoError("答复许可无效或已失效，请重新打开答复卡")
        result = store.answer(
            todo_id, text=body.get("text"), channel="会话",
            actor=actor, recorder="人工",
        )
        store.consume_permit(todo_id, permit)
        return result
    return store.answer(
        todo_id,
        option=body.get("option"),
        text=body.get("text"),
        actor=actor,
    )


def ep_post_todo_cancel(source: str, body: dict[str, Any]) -> dict[str, Any]:
    return store_for(source).cancel(
        str(body.get("id") or ""),
        reason=body.get("reason"),
        actor=str(body.get("actor") or "人工"),
    )


def ep_post_todo_arm(source: str, body: dict[str, Any]) -> dict[str, Any]:
    return store_for(source).arm(str(body.get("id") or ""))


def ep_post_todo_disarm(source: str, body: dict[str, Any]) -> dict[str, Any]:
    store_for(source).disarm(str(body.get("id") or ""))
    return {"disarmed": True}
