# -*- coding: utf-8 -*-
"""最小正式人工证据通道。

边界：
- 只接受**人工通过网页/HTTP**登记的声明身份与证据引用；不提供 Agent 工具；
- 只登记，不自动把程序标为完成；提交/批准时按登记集合扣减 pending；
- 证据引用只存编号/位置，不存金额、客户名、凭证摘要或影像；
- 注册表是项目状态区的 JSONL 追加文件，损坏行不授予任何完成资格。
"""
from __future__ import annotations

import json
import os
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable

HUMAN_PROGRAMS: frozenset[str] = frozenset({
    "vouching-or-inspection",
    "confirmation-or-alternative",
    "inventory-observation-or-alternative",
})

_REGISTRY_NAME = "human_evidence.jsonl"


class HumanEvidenceError(ValueError):
    """人工证据登记参数非法。"""


class HumanEvidenceStore:
    """项目状态区内的人工证据注册表（append-only JSONL）。"""

    def __init__(self, base_dir: str | Path) -> None:
        self.base_dir = Path(base_dir)
        self.path = self.base_dir / _REGISTRY_NAME

    def _records(self) -> Iterable[dict[str, Any]]:
        if not self.path.is_file():
            return []
        records: list[dict[str, Any]] = []
        try:
            lines = self.path.read_text(encoding="utf-8").splitlines()
        except (OSError, UnicodeError):
            return []
        for line in lines:
            text = line.strip()
            if text == "":
                continue
            try:
                item = json.loads(text)
            except ValueError:
                continue  # 损坏行不授予完成资格；保留原文件供人工核查
            if isinstance(item, dict):
                records.append(item)
        return records

    def register(
        self,
        *,
        workpaper_key: str,
        workpaper_id: int | str | None,
        program: str,
        evidence_reference: str,
        registered_by: str,
        note: str = "",
    ) -> dict[str, Any]:
        key = str(workpaper_key or "").strip()
        if not key:
            raise HumanEvidenceError("workpaper_key 不能为空")
        program_text = str(program or "").strip()
        if program_text not in HUMAN_PROGRAMS:
            raise HumanEvidenceError(f"未知人工程序：{program_text}")
        evidence = str(evidence_reference or "").strip()
        if not evidence:
            raise HumanEvidenceError("证据引用不能为空（函证回函编号/监盘表编号/抽凭记录编号）")
        by = str(registered_by or "").strip()
        if not by:
            raise HumanEvidenceError("登记人不能为空")
        try:
            wid = int(workpaper_id) if workpaper_id is not None and str(workpaper_id).strip() != "" else None
        except (TypeError, ValueError):
            wid = None
        record = {
            "schema": "auditpine.human-evidence@1",
            "id": f"HE-{uuid.uuid4().hex[:12]}",
            "workpaper_key": key,
            "workpaper_id": wid,
            "program": program_text,
            "evidence_reference": evidence[:400],
            "registered_by": by[:120],
            "registered_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "note": str(note or "").strip()[:400],
            "source": "web-human",
        }
        self.base_dir.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8", newline="\n") as handle:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")
            handle.flush()
            os.fsync(handle.fileno())
        return record

    def registered_programs(
        self, *, workpaper_key: str = "", workpaper_id: int | str | None = None,
    ) -> set[str]:
        key = str(workpaper_key or "").strip()
        try:
            wid = int(workpaper_id) if workpaper_id is not None and str(workpaper_id).strip() != "" else None
        except (TypeError, ValueError):
            wid = None
        programs: set[str] = set()
        for record in self._records():
            if str(record.get("program") or "") not in HUMAN_PROGRAMS:
                continue
            if not str(record.get("evidence_reference") or "").strip():
                continue
            if not str(record.get("registered_by") or "").strip():
                continue
            same_key = key != "" and str(record.get("workpaper_key") or "") == key
            same_id = wid is not None and record.get("workpaper_id") == wid
            if same_key or same_id:
                programs.add(str(record.get("program")))
        return programs
