# -*- coding: utf-8 -*-
"""AI 判断确认台账（append-only 留痕 + 乐观锁）。

为什么单独建台账
----------------
AI 输出的只是**建议**：审计师必须逐条确认或驳回，并留下姓名与理由。
台账独立于账套与底稿覆盖层，写入::

    输出/AI台账/<账套指纹>/tasks.json     当前状态（可重建索引）
    输出/AI台账/<账套指纹>/task_log.jsonl 只追加的操作日志

并发控制
--------
``revision`` = ``tasks.json`` 字节的 sha256；提交时必须带 ``base_revision``，
不一致即 :class:`AiTaskConflictError`（HTTP 409），避免两人同时处理同一批任务时互相覆盖。

边界
----
- **不回写账套**、不代审计师下结论；
- 驳回必须写理由；
- MOCK 任务允许创建，但任务上保留 ``is_mock=True``，界面必须显示不可采信。
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

from workbench.engine.workpaper_editor import account_fingerprint
from workbench.paths import out_dir

logger = logging.getLogger(__name__)

__all__ = [
    "AI_TASKS_ROOT",
    "TASK_STATUSES",
    "AiTaskError",
    "AiTaskConflictError",
    "AiTaskStore",
    "store_for",
]

#: 台账根目录（遵循 ``WORKBENCH_OUT_DIR`` 隔离）
AI_TASKS_ROOT: Path = out_dir("AI台账")

TASK_STATUSES: tuple[str, ...] = ("待确认", "已确认", "已驳回")


class AiTaskError(ValueError):
    """台账操作错误（参数/状态不合法，HTTP 400）。"""


class AiTaskConflictError(Exception):
    """revision 不匹配（HTTP 409）。"""

    def __init__(self, current_revision: str, submitted_revision: str) -> None:
        self.current_revision = str(current_revision or "")
        self.submitted_revision = str(submitted_revision or "")
        super().__init__("AI 台账已被其他修改更新（revision 不匹配），请刷新后重试")


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _text(value: Any) -> str:
    return str(value or "").strip()


class AiTaskStore:
    """按账套隔离的 AI 任务台账。"""

    def __init__(self, root: Optional[str | Path] = None, fingerprint: str = "") -> None:
        base = Path(root) if root else AI_TASKS_ROOT
        self.dir = base / (fingerprint or "未命名账套")
        self.path = self.dir / "tasks.json"
        self.log_path = self.dir / "task_log.jsonl"

    # -- 读写 ---------------------------------------------------------------
    @property
    def revision(self) -> str:
        try:
            return hashlib.sha256(self.path.read_bytes()).hexdigest()
        except (OSError, ValueError):
            return ""

    def load(self) -> dict[str, Any]:
        """返回 ``{revision, tasks, counts}``；文件缺失/损坏时返回空台账（不抛）。"""
        tasks: list[dict[str, Any]] = []
        if self.path.is_file():
            try:
                payload = json.loads(self.path.read_text(encoding="utf-8"))
                items = payload.get("tasks") if isinstance(payload, dict) else None
                if isinstance(items, list):
                    tasks = [item for item in items if isinstance(item, dict)]
            except (OSError, ValueError) as exc:
                logger.warning("AI 台账损坏，按空台账处理：%s", exc)
        counts = {status: 0 for status in TASK_STATUSES}
        for task in tasks:
            status = _text(task.get("status"))
            counts[status] = counts.get(status, 0) + 1
        return {
            "kind": "ai_tasks",
            "revision": self.revision,
            "tasks": tasks,
            "counts": counts,
            "total": len(tasks),
        }

    def _save(self, tasks: list[dict[str, Any]], *, base_revision: str) -> str:
        current = self.revision
        submitted = _text(base_revision)
        if submitted != current:
            raise AiTaskConflictError(current, submitted)
        self.dir.mkdir(parents=True, exist_ok=True)
        payload = {"version": 1, "updated_at": _now(), "tasks": tasks}
        tmp = self.path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(tmp, self.path)
        return self.revision

    def _append_log(self, entry: dict[str, Any]) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        with self.log_path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(entry, ensure_ascii=False) + "\n")

    # -- 写操作 -------------------------------------------------------------
    def create_task(
        self,
        *,
        workpaper_id: int,
        result: dict[str, Any],
        index_no: str = "",
        workpaper: str = "",
        evidence: Optional[list[dict[str, Any]]] = None,
        model: str = "",
        is_mock: bool = False,
        user: str = "",
        base_revision: str = "",
    ) -> dict[str, Any]:
        """把一次 AI 结构化结果保存为待确认任务。"""
        conclusion = _text(result.get("conclusion"))
        if not conclusion:
            raise AiTaskError("result.conclusion 为空，无法保存为待办")
        action = _text(result.get("action"))
        if not action:
            raise AiTaskError("result.action 缺失")

        data = self.load()
        tasks = list(data["tasks"])
        task = {
            "id": "T-" + uuid.uuid4().hex[:10],
            "workpaper_id": int(workpaper_id),
            "index_no": _text(index_no),
            "workpaper": _text(workpaper),
            "action": action,
            "title": conclusion[:80],
            "status": "待确认",
            "risk_level": _text(result.get("risk_level")) or "不适用",
            "conclusion_status": _text(result.get("conclusion_status")) or "证据不足",
            "conclusion": conclusion,
            "findings": result.get("findings") or [],
            "missing_evidence": result.get("missing_evidence") or [],
            "suggested_procedures": result.get("suggested_procedures") or [],
            "suggested_adjustments": result.get("suggested_adjustments") or [],
            "requires_auditor_action": result.get("requires_auditor_action") or [],
            "evidence_refs": result.get("evidence_refs") or [],
            "evidence_count": len(evidence or []),
            "model": _text(model),
            "is_mock": bool(is_mock),
            "created_at": _now(),
            "created_by": _text(user),
            "decided_by": "",
            "decided_at": "",
            "reject_reason": "",
        }
        tasks.append(task)
        revision = self._save(tasks, base_revision=base_revision)
        self._append_log({
            "ts": task["created_at"], "task_id": task["id"], "op": "create",
            "user": task["created_by"], "status": task["status"],
            "workpaper_id": task["workpaper_id"], "revision": revision,
        })
        return {"task": task, "revision": revision, "counts": self.load()["counts"]}

    def decide(
        self,
        task_id: str,
        decision: str,
        *,
        user: str,
        reason: str = "",
        base_revision: str = "",
        expected_workpaper_id: int | str | None = None,
        expected_index_no: str = "",
    ) -> dict[str, Any]:
        """确认或驳回任务；驳回必须写理由，确认必须留名。"""
        decision = _text(decision)
        if decision not in ("确认", "驳回"):
            raise AiTaskError("decision 非法（须为 确认/驳回）")
        if not _text(user):
            raise AiTaskError("请签署处理人姓名（审计师留名）")
        if decision == "驳回" and not _text(reason):
            raise AiTaskError("驳回必须填写理由")

        data = self.load()
        tasks = list(data["tasks"])
        target = next((t for t in tasks if _text(t.get("id")) == _text(task_id)), None)
        if target is None:
            raise AiTaskError(f"任务不存在：{task_id}")
        if expected_workpaper_id is not None:
            try:
                expected_id = int(expected_workpaper_id)
                actual_id = int(target.get("workpaper_id") or 0)
            except (TypeError, ValueError):
                raise AiTaskError("expected_workpaper_id 非法") from None
            if expected_id != actual_id:
                raise AiTaskError("任务与当前底稿不匹配，拒绝跨底稿处理")
        if _text(expected_index_no) and _text(expected_index_no) != _text(target.get("index_no")):
            raise AiTaskError("任务索引号与当前底稿不匹配，拒绝跨底稿处理")
        if _text(target.get("status")) != "待确认":
            raise AiTaskError(f"任务已处理（当前状态：{target.get('status')}）")

        target["status"] = "已确认" if decision == "确认" else "已驳回"
        target["decided_by"] = _text(user)
        target["decided_at"] = _now()
        target["reject_reason"] = _text(reason) if decision == "驳回" else ""
        revision = self._save(tasks, base_revision=base_revision)
        self._append_log({
            "ts": target["decided_at"], "task_id": target["id"], "op": decision,
            "user": target["decided_by"], "reason": target["reject_reason"],
            "status": target["status"], "revision": revision,
        })
        return {"task": target, "revision": revision, "counts": self.load()["counts"]}


def store_for(source: str, root: Optional[str | Path] = None) -> AiTaskStore:
    """按账套来源构造台账存储。"""
    return AiTaskStore(root, account_fingerprint(source))
