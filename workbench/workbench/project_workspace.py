# -*- coding: utf-8 -*-
"""本地项目工作区（AuditPine 项目包）。

一个项目 = 一个本地文件夹：

    项目.json
    session_state.json
    底稿/
      index.json
      events.jsonl
      *.xlsx
      .history/<时间戳>-<actor>/...
    memory/YYYY-MM-DD.json
    chapter_logs/            # 可选，后续章节日志
    账套/                     # 可选
    客户资料/                 # 可选

设计要点：
- 项目文件夹是主数据；工作台只读写这里，不依赖全局 ``输出``。
- 四端（网页/软件/Trae/DSH）都可写；最后写入者胜。
- 每次读/写/确认/复核都追加 ``events.jsonl``；写事件带 before/after/base hash。
- 写前把原文件复制到 ``.history``，误覆盖可恢复。
- 浅黄色单元格只是 Excel 提示，不作为写入权限。
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import threading
import zipfile
from datetime import date, datetime
from pathlib import Path, PurePosixPath
from typing import Any
from uuid import uuid4

from openpyxl import load_workbook
from openpyxl.styles import PatternFill
from openpyxl.utils import column_index_from_string, get_column_letter, range_boundaries

SCHEMA_PROJECT = "auditpine.project/1"
SCHEMA_INDEX = "auditpine.workpaper_index/1"
SCHEMA_STATE = "auditpine.session_state/1"
SCHEMA_MEMORY = "auditpine.memory/1"
SCHEMA_EVENT = "auditpine.event/1"


class StructureError(ValueError):
    """结构操作参数/区域错误（HTTP 400）。"""


class StructureConflictError(RuntimeError):
    """底稿结构已变化，旧结构指纹提交被拒（HTTP 409）。"""

    def __init__(self, message: str, current_structure: str = "",
                 submitted_structure: str = "") -> None:
        super().__init__(message)
        self.current_structure = current_structure
        self.submitted_structure = submitted_structure


def now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _read_json(path: Path, default: Any) -> Any:
    if not path.is_file():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def _write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_symlink() or bool(getattr(path, "is_junction", lambda: False)()):
        raise ValueError(f"拒绝写入链接元数据文件：{path.name}")
    if path.exists() and not path.is_file():
        raise ValueError(f"元数据路径必须为普通文件：{path.name}")
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def normalize_paper_ids(values: Any) -> list[int]:
    """只接受正整数/纯数字字符串；拒绝 bool、浮点截断、科学计数和空串。"""
    if not isinstance(values, (list, tuple, set)) or not values:
        raise ValueError("ids 不能为空，必须为非空底稿整数 ID 数组；全量导出请省略 ids")
    result: list[int] = []
    for value in values:
        if isinstance(value, bool):
            raise ValueError("ids 不接受布尔值")
        if isinstance(value, int):
            number = value
        elif isinstance(value, str) and re.fullmatch(r"[0-9]+", value.strip()):
            number = int(value.strip())
        else:
            raise ValueError("ids 必须为底稿整数 ID，不接受小数、布尔或科学计数")
        if number <= 0:
            raise ValueError(f"ids 中的底稿 ID 必须为正整数，收到 {number!r}")
        result.append(number)
    return result


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return "sha256:" + digest.hexdigest()


def _cell_value(value: Any) -> Any:
    if isinstance(value, (datetime, date)):
        return value.strftime("%Y-%m-%d")
    if value is None:
        return ""
    return value


def _default_state(project: dict[str, Any]) -> dict[str, Any]:
    return {
        "schema": SCHEMA_STATE,
        "project_id": project.get("project_id") or "",
        "current_chapter": 0,
        "current_section": "",
        "completed_sections": [],
        "last_checkpoint": "项目已打开",
        "pending_user_actions": [],
        "pending_confirmations": [],
        "session_history": [],
    }


_PROJECT_METADATA_LOCKS: dict[str, threading.RLock] = {}
_PROJECT_METADATA_LOCKS_GUARD = threading.Lock()


def _project_metadata_lock(root: Path) -> threading.RLock:
    """同一进程内按项目根共享锁，避免切换根后新旧实例各持一把锁。"""
    key = str(root)
    with _PROJECT_METADATA_LOCKS_GUARD:
        lock = _PROJECT_METADATA_LOCKS.get(key)
        if lock is None:
            lock = threading.RLock()
            _PROJECT_METADATA_LOCKS[key] = lock
        return lock


class ProjectWorkspace:
    """一个本地项目文件夹的读写入口。"""

    def __init__(self, root: str | Path):
        self.root = Path(root).expanduser().resolve()
        # 同根的不同实例也共享锁；跨进程仍依赖单引擎约束。
        self._metadata_lock = _project_metadata_lock(self.root)
        self.project_path = self.root / "项目.json"
        self.state_path = self.root / "session_state.json"
        self.workpapers = self.root / "底稿"
        self.index_path = self.workpapers / "index.json"
        self.events_path = self.workpapers / "events.jsonl"
        self.history_dir = self.workpapers / ".history"
        self.memory_dir = self.root / "memory"
        self.session_id = "session-" + datetime.now().strftime("%Y%m%d-%H%M%S") + "-" + uuid4().hex[:6]

    # ---------- 初始化 ----------

    def ensure(self, project: dict[str, Any] | None = None) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        for directory in (self.workpapers, self.memory_dir, self.history_dir):
            if self._is_link(directory) or (directory.exists() and not directory.is_dir()):
                raise ValueError(f"项目目录不允许为链接或非目录对象：{directory.name}")
            directory.mkdir(parents=True, exist_ok=True)
        if not self.project_path.is_file():
            _write_json(self.project_path, project or self._default_project())
        if not self.index_path.is_file():
            _write_json(self.index_path, {
                "schema": SCHEMA_INDEX,
                "revision": 0,
                "updated_at": now_iso(),
                "papers": [],
            })
        if not self.state_path.is_file():
            _write_json(self.state_path, _default_state(self.load_project()))
        if self._is_link(self.events_path):
            raise ValueError("events.jsonl 不允许为符号链接或 junction")
        if not self.events_path.is_file():
            if self.events_path.exists():
                raise ValueError("events.jsonl 必须为普通文件")
            self.events_path.touch()
        memory = self.memory_dir / f"{date.today().isoformat()}.json"
        if not memory.is_file():
            _write_json(memory, {
                "schema": SCHEMA_MEMORY,
                "date": date.today().isoformat(),
                "sessions": [],
            })

    def _default_project(self) -> dict[str, Any]:
        from workbench.engagement_package import DEFAULT_PACKAGE, derive_audit_type

        return {
            "schema": SCHEMA_PROJECT,
            "project_id": self.root.name,
            "client_name": self.root.name,
            "period": {"from": "", "to": ""},
            "engagement_type": DEFAULT_PACKAGE,
            "audit_type": derive_audit_type(DEFAULT_PACKAGE),
            "engine": {"name": "无锡青松审计", "version": ""},
            "paths": {"workpapers": "底稿", "ledger": "账套", "client_docs": "客户资料"},
            "created_at": now_iso(),
            "created_by": "local",
        }

    # ---------- 项目 / 索引 / 状态 ----------

    def load_project(self) -> dict[str, Any]:
        """读项目包。`engagement_type` 为包标识唯一权威；`audit_type` **读时派生**。

        PRD-21：30 号落盘的 `audit_type` 不作为真相（沿用 30 号 profile.period_end
        读时派生手法）；旧包无 `engagement_type` 时按 PRD 默认包 annual 回落。
        """
        project = _read_json(self.project_path, self._default_project())
        return self._with_derived_audit_type(project)

    def _with_derived_audit_type(self, project: Any) -> Any:
        from workbench.engagement_package import DEFAULT_PACKAGE, derive_audit_type

        if not isinstance(project, dict):
            return project
        package_id = str(project.get("engagement_type") or "").strip() or DEFAULT_PACKAGE
        project["engagement_type"] = package_id
        try:
            project["audit_type"] = derive_audit_type(package_id)
        except ValueError:
            # 未登记/未落地的包标识：不猜、不静默改写成 annual，保留原值并标注未解析
            project["audit_type"] = str(project.get("audit_type") or "")
            project["engagement_type_unresolved"] = package_id
        return project

    def save_project(self, project: dict[str, Any]) -> None:
        _write_json(self.project_path, project)

    def save_project_meta(self, *, client_name: str, period_from: str,
                          period_to: str, engagement_type: str,
                          actor: str = "web") -> dict[str, Any]:
        """立项身份写入（PRD-18 + PRD-21）：单位名/期间/**业务包**以 项目.json 为唯一权威。

        校验 fail-closed：不合法即 raise ValueError（HTTP 400），不落盘。
        一个项目仅一个审计期间；多年账套是输入而非多期间（用户裁决 2026-11-24）。
        `audit_type` 由包标识派生写入，**引擎内无第二个独立写点**。
        """
        from workbench.engagement_package import derive_audit_type, get

        name = str(client_name or "").strip()
        if not name:
            raise ValueError("请填写被审计单位名称")
        if len(name) > 200:
            raise ValueError("被审计单位名称不能超过 200 字")
        p_from = self._parse_period_date(period_from, "起始")
        p_to = self._parse_period_date(period_to, "截止")
        if p_from > p_to:
            raise ValueError("审计期间起始不得晚于截止")
        package_id = str(engagement_type or "").strip()
        if not package_id:
            raise ValueError("请选择业务包（审计类型）")
        get(package_id)  # 未登记/未落地 → ValueError（400），不落盘
        project = self.load_project()
        project["client_name"] = name
        project["period"] = {"from": p_from.isoformat(), "to": p_to.isoformat()}
        project["engagement_type"] = package_id
        project["audit_type"] = derive_audit_type(package_id)
        project.pop("engagement_type_unresolved", None)
        self.save_project(project)
        self.append_event("project.save", str(self.root), actor=actor,
                          reason=f"立项身份更新：{name} {p_from}~{p_to} 包={package_id}")
        return self.summary()

    @staticmethod
    def _parse_period_date(value: Any, label: str) -> date:
        text = str(value or "").strip()
        if not text:
            raise ValueError(f"审计期间{label}日必填（YYYY-MM-DD）")
        try:
            return date.fromisoformat(text)
        except ValueError:
            raise ValueError(
                f"审计期间{label}日格式不正确：{text!r}（应为 YYYY-MM-DD）") from None

    def load_index(self) -> dict[str, Any]:
        data = _read_json(self.index_path, {"schema": SCHEMA_INDEX, "revision": 0, "papers": []})
        if not isinstance(data.get("papers"), list):
            data["papers"] = []
        return data

    def save_index(self, data: dict[str, Any]) -> None:
        with self._metadata_lock:
            _write_json(self.index_path, data)

    def load_state(self) -> dict[str, Any]:
        return _read_json(self.state_path, _default_state(self.load_project()))

    def save_state(self, state: dict[str, Any]) -> None:
        with self._metadata_lock:
            _write_json(self.state_path, state)

    def papers(self) -> list[dict[str, Any]]:
        return self.load_index().get("papers") or []

    def find(self, paper_id: int) -> dict[str, Any] | None:
        for rec in self.papers():
            try:
                if int(rec.get("id")) == int(paper_id):
                    return rec
            except (TypeError, ValueError):
                continue
        return None

    def summary(self) -> dict[str, Any]:
        index = self.load_index()
        return {
            "root": str(self.root),
            "project": self.load_project(),
            "state": self.load_state(),
            "revision": index.get("revision", 0),
            "paper_count": len(index.get("papers") or []),
            "session_id": self.session_id,
        }

    # ---------- 事件 / 记忆 ----------

    def append_event(
        self,
        action: str,
        target: str = "",
        *,
        actor: str = "api",
        source: str = "web",
        reason: str = "",
        **extra: Any,
    ) -> dict[str, Any]:
        event = {
            "schema": SCHEMA_EVENT,
            "event_id": "EV-" + datetime.now().strftime("%Y%m%d%H%M%S") + "-" + uuid4().hex[:6],
            "ts": now_iso(),
            "actor": actor,
            "source": source,
            "action": action,
            "target": target,
            "reason": reason,
            "session_id": self.session_id,
        }
        event.update(extra)
        # is_file() 对悬空链接返回 False，因此必须先单独检查 is_symlink/is_junction。
        if self._is_link(self.events_path):
            raise ValueError("events.jsonl 不允许为符号链接或 junction；拒绝跟随到项目外")
        if self.events_path.exists() and not self.events_path.is_file():
            raise ValueError("events.jsonl 必须为普通文件；拒绝写入目录或其他特殊对象")
        self.root.mkdir(parents=True, exist_ok=True)
        with self.events_path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(event, ensure_ascii=False) + "\n")
        return event

    def update_state(self, **fields: Any) -> dict[str, Any]:
        state = self.load_state()
        state.update(fields)
        state.setdefault("session_history", [])
        if self.session_id not in state["session_history"]:
            state["session_history"].append(self.session_id)
        self.save_state(state)
        return state

    def update_memory(
        self,
        summary: str,
        *,
        decisions: list[str] | None = None,
        artifacts: list[str] | None = None,
        open_questions: list[str] | None = None,
    ) -> dict[str, Any]:
        path = self.memory_dir / f"{date.today().isoformat()}.json"
        data = _read_json(path, {"schema": SCHEMA_MEMORY, "date": date.today().isoformat(), "sessions": []})
        sessions = data.setdefault("sessions", [])
        entry = next((s for s in sessions if s.get("session_id") == self.session_id), None)
        if entry is None:
            entry = {"session_id": self.session_id, "ts": now_iso()}
            sessions.append(entry)
        entry.update({
            "summary": summary,
            "decisions": decisions or entry.get("decisions") or [],
            "artifacts": artifacts or entry.get("artifacts") or [],
            "open_questions": open_questions or entry.get("open_questions") or [],
            "updated_at": now_iso(),
        })
        _write_json(path, data)
        return data

    # ---------- 底稿读取 ----------

    def _path(self, rec: dict[str, Any]) -> Path:
        return self.workpapers / str(rec.get("file") or "")

    def cells(
        self,
        rec: dict[str, Any],
        *,
        max_rows: int = 300,
        max_cols: int = 40,
        include_formulas: bool = False,
    ) -> dict[str, Any]:
        """读取底稿网格。

        ``include_formulas=True`` 时额外返回公式文本与 ``cached`` 标记：
        ``data_only=True`` 只能读到 Excel 保存的缓存值；公式若从未被 Excel
        计算过，``cached=False`` 且值为空，调用方不得把它当成 0。
        """
        path = self._path(rec)
        if not path.is_file():
            raise FileNotFoundError(f"底稿文件不存在：{path}")
        formulas: dict[tuple[int, int], str] = {}
        if include_formulas:
            wb_formula = load_workbook(str(path), read_only=True, data_only=False)
            try:
                ws_formula = wb_formula.active
                for r in range(1, min(int(ws_formula.max_row or 0), max_rows) + 1):
                    for c in range(1, min(int(ws_formula.max_column or 0), max_cols) + 1):
                        value = ws_formula.cell(row=r, column=c).value
                        if isinstance(value, str) and value.startswith("="):
                            formulas[(r, c)] = value
            finally:
                wb_formula.close()

        rows: list[dict[str, Any]] = []
        max_row = 0
        wb = load_workbook(str(path), read_only=True, data_only=True)
        try:
            ws = wb.active
            max_row = int(ws.max_row or 0)
            for r in range(1, min(max_row, max_rows) + 1):
                cells: list[dict[str, Any]] = []
                for c in range(1, min(int(ws.max_column or 0), max_cols) + 1):
                    raw = ws.cell(row=r, column=c).value
                    value = _cell_value(raw)
                    formula = formulas.get((r, c))
                    if value == "" and not formula:
                        continue
                    item: dict[str, Any] = {"col": c, "value": value}
                    if formula:
                        item["formula"] = formula
                        item["cached"] = raw is not None
                    cells.append(item)
                if cells:
                    rows.append({"row": r, "cells": cells})
        finally:
            wb.close()
        return {"rowCount": max_row, "source": "generated", "snapshot_time": "", "rows": rows}

    def read_paper(
        self,
        paper_id: int,
        *,
        actor: str = "api",
        source: str = "web",
        reason: str = "",
        include_formulas: bool = False,
    ) -> dict[str, Any] | None:
        rec = self.find(paper_id)
        if rec is None:
            return None
        grid = self.cells(rec, include_formulas=include_formulas)
        self.append_event(
            "workpaper.read",
            f"底稿/{rec.get('file')}",
            actor=actor,
            source=source,
            reason=reason,
            paper_id=int(paper_id),
            index_no=rec.get("index_no"),
        )
        return {
            "meta": {
                "底稿名称": rec.get("name"),
                "索引号": rec.get("index_no"),
                "审计项目名称": rec.get("account") or "",
                "被审计单位名称": self.load_project().get("client_name") or "",
            },
            "cells": grid,
            "note": "本地项目底稿；四端可写，浅黄色仅为提示。",
            "empty_reason": "",
            "paper": rec,
        }

    # ---------- 底稿写入 ----------

    # ---------- 结构指纹 / 数据区 ----------

    @staticmethod
    def _structure_summary(path: Path) -> dict[str, Any]:
        """工作簿结构摘要：sheet、维度、合并区、打印区、公式格、前 10 行文本。"""
        wb = load_workbook(str(path), data_only=False)
        try:
            sheets: list[dict[str, Any]] = []
            for ws in wb.worksheets:
                formulas: list[str] = []
                for row in ws.iter_rows():
                    for cell in row:
                        if isinstance(cell.value, str) and cell.value.startswith("="):
                            formulas.append(cell.coordinate)
                header_rows: list[list[str]] = []
                for r in range(1, min(int(ws.max_row or 0), 10) + 1):
                    header_rows.append([
                        _cell_value(ws.cell(row=r, column=c).value)
                        for c in range(1, min(int(ws.max_column or 0), 20) + 1)
                    ])
                sheets.append({
                    "name": ws.title,
                    "dimensions": ws.dimensions,
                    "max_row": int(ws.max_row or 0),
                    "max_column": int(ws.max_column or 0),
                    "merged": sorted(str(item) for item in ws.merged_cells.ranges),
                    "print_area": str(ws.print_area or ""),
                    "formula_cells": formulas,
                    "header_rows": header_rows,
                })
            return {"sheets": sheets}
        finally:
            wb.close()

    @staticmethod
    def _structure_digest(summary: dict[str, Any]) -> str:
        """结构指纹：只取结构字段，不取业务数值，内容改数不会误判结构变化。"""
        payload = []
        for sheet in summary.get("sheets") or []:
            payload.append({
                "name": sheet.get("name"),
                "max_row": sheet.get("max_row"),
                "max_column": sheet.get("max_column"),
                "merged": sheet.get("merged"),
                "print_area": sheet.get("print_area"),
                "formula_cells": sheet.get("formula_cells"),
            })
        text = json.dumps(payload, ensure_ascii=False, sort_keys=True,
                          separators=(",", ":"))
        return "st:" + hashlib.sha256(text.encode("utf-8")).hexdigest()

    def structure_info(self, paper_id: int) -> dict[str, Any]:
        """当前结构摘要 + 指纹 + 已保存的数据区契约。"""
        rec = self.find(paper_id)
        if rec is None:
            raise KeyError(f"底稿 ID {paper_id} 不存在")
        path = self._path(rec)
        if not path.is_file():
            raise FileNotFoundError(f"底稿文件不存在：{path}")
        summary = self._structure_summary(path)
        return {
            "paper": rec,
            "structure_hash": self._structure_digest(summary),
            "stored_structure_hash": str(rec.get("structure_hash") or ""),
            "data_region": rec.get("data_region") or None,
            "sheets": summary["sheets"],
        }

    @staticmethod
    def _formula_issues(path: Path) -> list[str]:
        """公式错误（``#REF!`` 等）清单；用于结构操作后的 fail-closed 校验。"""
        addresses = ProjectWorkspace._formula_addresses(path)
        if not addresses:
            return []
        wb = load_workbook(str(path), data_only=True)
        try:
            issues: list[str] = []
            for sheet_name, addr in addresses:
                if sheet_name not in wb.sheetnames:
                    continue
                value = wb[sheet_name][addr].value
                if isinstance(value, str) and value.startswith("#"):
                    issues.append(f"{sheet_name}!{addr}={value}")
            return issues
        finally:
            wb.close()

    @staticmethod
    def _region_bounds(region: dict[str, Any]) -> tuple[int, int, int, int]:
        text = str(region.get("range") or "").strip()
        if not text:
            raise StructureError("data_region 缺少 range（如 A9:I25）")
        try:
            return range_boundaries(text)
        except Exception as exc:  # noqa: BLE001 - 非法区域
            raise StructureError(f"data_region.range 非法：{text}") from exc

    @staticmethod
    def _op_bounds(op: dict[str, Any], region_bounds: tuple[int, int, int, int]
                   ) -> tuple[int, int, int, int] | None:
        kind = str(op.get("op") or "")
        min_col, min_row, max_col, max_row = region_bounds
        if kind in ("insert_rows", "delete_rows"):
            if kind == "insert_rows":
                start = int(op.get("before") or 0)
            else:
                start = int(op.get("start") or 0)
            count = int(op.get("count") or 1)
            return (min_col, start, max_col, start + count - 1)
        if kind in ("insert_cols", "delete_cols"):
            start_text = str(op.get("start") or "").strip().upper()
            start_col = (column_index_from_string(start_text)
                         if start_text and not start_text.isdigit() else int(start_text or 0))
            count = int(op.get("count") or 1)
            return (start_col, min_row, start_col + count - 1, max_row)
        if kind == "fill_formula_down":
            try:
                return range_boundaries(str(op.get("range") or ""))
            except Exception as exc:  # noqa: BLE001 - 非法区域
                raise StructureError(f"fill_formula_down.range 非法：{op.get('range')}") from exc
        return None

    @staticmethod
    def _bounds_overlap(left: tuple[int, int, int, int],
                        right: tuple[int, int, int, int]) -> bool:
        return not (left[2] < right[0] or right[2] < left[0]
                    or left[3] < right[1] or right[3] < left[1])

    def _validate_structure_ops(self, ops: list[dict[str, Any]],
                                region: dict[str, Any], *,
                                max_row: int = 0,
                                max_column: int = 0) -> None:
        """所有结构操作必须落在 data_region.range 内，且不得碰 protected_ranges。

        行/列操作的**实际影响范围**是整行/整列（会穿过表头、签字区），
        所以保护区检查用整行/整列足迹，而不是只检查数据区那一截。
        """
        region_bounds = self._region_bounds(region)
        protected: list[tuple[int, int, int, int]] = []
        for text in region.get("protected_ranges") or []:
            try:
                protected.append(range_boundaries(str(text)))
            except Exception as exc:  # noqa: BLE001
                raise StructureError(f"protected_ranges 非法：{text}") from exc
        for op in ops:
            bounds = self._op_bounds(op, region_bounds)
            if bounds is None:
                continue
            if (bounds[0] < region_bounds[0] or bounds[1] < region_bounds[1]
                    or bounds[2] > region_bounds[2] or bounds[3] > region_bounds[3]):
                raise StructureError(
                    f"结构操作越出数据区：{op.get('op')} {bounds} 不在 {region.get('range')} 内")
            kind = str(op.get("op") or "")
            if kind == "insert_rows":
                # 插入点在保护区**上沿**是安全的（保护内容整体下移一行）；
                # 只有插进保护区内部才会把受保护的表头/合计/结论段劈开。
                for item in protected:
                    if item[1] < bounds[1] <= item[3]:
                        raise StructureError(
                            f"结构操作命中保护区域：{op.get('op')} 与 {item} 重叠")
                continue
            if kind == "delete_rows":
                footprint = (1, bounds[1], max_column or bounds[2], bounds[3])
            elif kind in ("insert_cols", "delete_cols"):
                footprint = (bounds[0], 1, bounds[2], max_row or bounds[3])
            else:
                footprint = bounds
            for item in protected:
                if self._bounds_overlap(footprint, item):
                    raise StructureError(
                        f"结构操作命中保护区域：{op.get('op')} 与 {item} 重叠")

    @staticmethod
    def _resolve_anchor(path: Path, op: dict[str, Any]) -> int:
        """按行键定位行号：支持 ``anchor.column`` 或 ``anchor.header`` + ``anchor.value``。"""
        anchor = op.get("anchor")
        if not isinstance(anchor, dict):
            raise StructureError("anchor 必须是对象")
        value_text = str(anchor.get("value") or "").strip()
        if not value_text:
            raise StructureError("anchor.value 不能为空")
        sheet_name = str(op.get("sheet") or "").strip()
        header = str(anchor.get("header") or "").strip()
        wb = load_workbook(str(path), data_only=True)
        try:
            ws = wb[sheet_name] if sheet_name else wb.active
            column: Any = anchor.get("column")
            if header:
                for r in range(1, min(int(ws.max_row or 0), 30) + 1):
                    for c in range(1, min(int(ws.max_column or 0), 20) + 1):
                        text = str(ws.cell(row=r, column=c).value or "").strip()
                        if header in text:
                            column = c
                            break
                    if column:
                        break
            if not column:
                column = 1
            column_index = (column_index_from_string(str(column).strip().upper())
                            if isinstance(column, str) and not str(column).isdigit()
                            else int(column))
            fallback = None
            for r in range(1, int(ws.max_row or 0) + 1):
                text = str(ws.cell(row=r, column=column_index).value or "").strip()
                if text == value_text:
                    return r
                if fallback is None and value_text in text:
                    fallback = r
            if fallback is not None:
                return fallback
            raise StructureError(f"未找到行键：{value_text}（工作表 {sheet_name or '(活动表)'}）")
        finally:
            wb.close()

    def _normalize_structure_ops(self, path: Path, ops: Any,
                                 region: dict[str, Any]) -> list[dict[str, Any]]:
        if not isinstance(ops, list) or not ops:
            raise StructureError("ops 必须是非空数组")
        normalized: list[dict[str, Any]] = []
        for raw in ops:
            if not isinstance(raw, dict):
                raise StructureError("ops 每项必须是对象")
            op = dict(raw)
            kind = str(op.get("op") or "").strip()
            if kind not in ("insert_rows", "delete_rows", "insert_cols",
                            "delete_cols", "fill_formula_down", "set_active_sheet"):
                raise StructureError(f"不支持的结构操作：{kind!r}")
            if isinstance(op.get("anchor"), dict):
                row = self._resolve_anchor(path, op)
                if kind == "insert_rows":
                    offset = int(op.get("offset") or 0)
                    if str(op.get("position") or "").strip().lower() == "after":
                        offset += 1
                    op["before"] = row + offset
                elif kind == "delete_rows":
                    op["start"] = row
            if kind in ("insert_rows", "delete_rows"):
                key = "before" if kind == "insert_rows" else "start"
                if not op.get(key):
                    raise StructureError(f"{kind} 缺少 {key}（或 anchor）")
            if kind in ("insert_cols", "delete_cols"):
                if not op.get("start"):
                    raise StructureError(f"{kind} 缺少 start 列")
                start_text = str(op.get("start")).strip().upper()
                op["start"] = (get_column_letter(int(start_text))
                               if start_text.isdigit() else start_text)
            if kind == "fill_formula_down":
                formula = str(op.get("formula") or "").strip()
                if not formula.startswith("="):
                    raise StructureError("fill_formula_down 的 formula 必须以 = 开头")
                op["range"] = str(op.get("range") or "").strip().upper()
            normalized.append(op)
        return normalized

    def save_region(
        self,
        paper_id: int,
        region: dict[str, Any],
        *,
        apply_mark: bool = True,
        color: str = "FFFFF2CC",
        actor: str = "api",
        source: str = "web",
        reason: str = "",
    ) -> dict[str, Any]:
        """保存数据区契约；可选把 input_ranges 涂浅黄。"""
        rec = self.find(paper_id)
        if rec is None:
            raise KeyError(f"底稿 ID {paper_id} 不存在")
        path = self._path(rec)
        if not path.is_file():
            raise FileNotFoundError(f"底稿文件不存在：{path}")
        if not isinstance(region, dict):
            raise StructureError("region 必须是对象")
        sheet_name = str(region.get("sheet") or "").strip()
        range_text = str(region.get("range") or "").strip()
        if not range_text:
            raise StructureError("region 缺少 range")
        try:
            range_boundaries(range_text)
        except Exception as exc:  # noqa: BLE001 - 非法区域
            raise StructureError(f"region.range 非法：{range_text}") from exc
        for key in ("input_ranges", "protected_ranges"):
            for text in region.get(key) or []:
                try:
                    range_boundaries(str(text))
                except Exception as exc:  # noqa: BLE001
                    raise StructureError(f"{key} 非法：{text}") from exc
        wb = load_workbook(str(path), data_only=False)
        try:
            if not sheet_name:
                sheet_name = wb.active.title
                region["sheet"] = sheet_name
            if sheet_name and sheet_name not in wb.sheetnames:
                raise StructureError(f"工作表不存在：{sheet_name}")
        finally:
            wb.close()

        index = self.load_index()
        structure_hash = self._structure_digest(self._structure_summary(path))
        for item in index.get("papers") or []:
            try:
                if int(item.get("id")) == int(paper_id):
                    item["data_region"] = region
                    item["structure_hash"] = structure_hash
                    item["updated_at"] = now_iso()
                    item["updated_by"] = actor
                    break
            except (TypeError, ValueError):
                continue
        index["revision"] = int(index.get("revision", 0)) + 1
        index["updated_at"] = now_iso()
        self.save_index(index)
        event = self.append_event(
            "workpaper.region", f"底稿/{rec.get('file')}", actor=actor,
            source=source, reason=reason, paper_id=int(paper_id),
            region=region)
        marks = []
        if apply_mark:
            for text in region.get("input_ranges") or []:
                marks.append(self.mark_region(
                    paper_id, str(text), color=color, actor=actor,
                    source=source, reason="数据区输入格"))
        return {
            "paper": rec,
            "data_region": region,
            "event": event,
            "marks": marks,
            "revision": self.load_index().get("revision", 0),
        }

    def apply_structure(
        self,
        paper_id: int,
        ops: Any,
        *,
        dry_run: bool = False,
        base_structure: str = "",
        allow_formula_break: bool = False,
        actor: str = "api",
        source: str = "web",
        reason: str = "",
    ) -> dict[str, Any]:
        """受控结构操作：插行/删列/填充公式；真实执行前快照，失败回滚。"""
        rec = self.find(paper_id)
        if rec is None:
            raise KeyError(f"底稿 ID {paper_id} 不存在")
        path = self._path(rec)
        if not path.is_file():
            raise FileNotFoundError(f"底稿文件不存在：{path}")
        info = self.structure_info(paper_id)
        current_structure = str(info["structure_hash"])
        if base_structure and base_structure != current_structure:
            raise StructureConflictError(
                "底稿结构已变化，请重新读取后再提交",
                current_structure, base_structure)
        region = rec.get("data_region") or {}
        normalized = self._normalize_structure_ops(path, ops, region)
        if region:
            max_row = max((int(s.get("max_row") or 0) for s in info["sheets"]), default=0)
            max_column = max((int(s.get("max_column") or 0) for s in info["sheets"]), default=0)
            self._validate_structure_ops(normalized, region,
                                         max_row=max_row, max_column=max_column)
        elif not dry_run:
            raise StructureError(
                "该底稿尚未设置数据区契约；请先 POST /api/project/paper/region")

        before = info["sheets"]
        snapshot_dir = None
        snapshot_path = None
        if not dry_run:
            stamp = datetime.now().strftime("%Y%m%d-%H%M%S") + "-" + actor
            snapshot_dir = self.history_dir / stamp
            snapshot_dir.mkdir(parents=True, exist_ok=True)
            snapshot_path = snapshot_dir / path.name
            shutil.copy2(path, snapshot_path)

        from workbench.engine.excel_structure import apply_structure as com_apply

        try:
            report = com_apply(path, normalized, dry_run=dry_run)
            if dry_run:
                temp_path = Path(report.get("temp_path") or report["path"])
                try:
                    after = self._structure_summary(temp_path)
                    issues = self._formula_issues(temp_path)
                finally:
                    temp_path.unlink(missing_ok=True)
                return {
                    "dry_run": True,
                    "ops": normalized,
                    "before": before,
                    "after": after["sheets"],
                    "formula_issues": issues,
                    "recalc": report,
                    "warnings": (["未设置数据区契约：dry-run 未做区域限制"]
                                 if not region else []),
                }

            after = self._structure_summary(path)
            issues = self._formula_issues(path)
            if issues and not allow_formula_break:
                raise StructureError(
                    "结构操作产生公式错误：" + "、".join(issues[:5])
                    + (" 等" if len(issues) > 5 else "")
                    + "；如确认保留请传 allow_formula_break=true")
            formula_addresses = self._formula_addresses(path)
            missing = self._missing_cached_values(path, formula_addresses)
            if missing:
                raise StructureError(
                    "结构操作后公式无缓存值：" + "、".join(missing[:5])
                    + (" 等" if len(missing) > 5 else ""))
            digest = self._structure_digest(after)
            after_hash = _sha256(path)
            event = self.append_event(
                "workpaper.structure", f"底稿/{rec.get('file')}",
                actor=actor, source=source, reason=reason,
                paper_id=int(paper_id), ops=normalized,
                before_structure=current_structure, after_structure=digest,
                formula_issues=issues,
                snapshot=(str(snapshot_dir.relative_to(self.root))
                          if snapshot_dir else ""))
            revision = self._bump_index(
                paper_id, after_hash, actor, structure_hash=digest)
            self.update_state(last_checkpoint=f"{actor} 结构操作 {rec.get('name')}")
            self.update_memory(
                f"{actor} 结构操作 {rec.get('name')}（{source}）",
                artifacts=[f"底稿/{rec.get('file')}"])
            return {
                "dry_run": False,
                "ops": normalized,
                "before": before,
                "after": after["sheets"],
                "structure_hash": digest,
                "formula_issues": issues,
                "recalc": report,
                "snapshot": str(snapshot_dir),
                "event": event,
                "revision": revision,
            }
        except Exception:
            if not dry_run and snapshot_path is not None:
                shutil.copy2(snapshot_path, path)
            raise

    def _bump_index(self, paper_id: int, after_hash: str, actor: str,
                    *, structure_hash: str = "") -> int:
        """写入成功后更新索引 hash/时间/修订号。"""
        index = self.load_index()
        for item in index.get("papers") or []:
            try:
                if int(item.get("id")) == int(paper_id):
                    item.update({
                        "hash": after_hash,
                        "updated_at": now_iso(),
                        "updated_by": actor,
                        "status": item.get("status") or "编制中",
                    })
                    if structure_hash:
                        item["structure_hash"] = structure_hash
                    break
            except (TypeError, ValueError):
                continue
        index["revision"] = int(index.get("revision", 0)) + 1
        index["updated_at"] = now_iso()
        self.save_index(index)
        return int(index["revision"])

    @staticmethod
    def _read_formula_results(path: Path, formulas: dict[str, Any]) -> dict[str, Any]:
        """回读公式文本与 Excel 重算后的缓存值（fail-closed 的校验依据）。"""
        results: dict[str, Any] = {}
        if not formulas:
            return results
        wb_values = load_workbook(str(path), data_only=True)
        try:
            ws_values = wb_values.active
            for addr in formulas:
                raw = ws_values[str(addr)].value
                results[addr] = {"value": _cell_value(raw), "cached": raw is not None}
        finally:
            wb_values.close()
        wb_formulas = load_workbook(str(path), data_only=False)
        try:
            ws_formulas = wb_formulas.active
            for addr in formulas:
                actual = ws_formulas[str(addr)].value
                results[addr]["formula"] = actual if isinstance(actual, str) else ""
                results[addr]["formula_persisted"] = (
                    isinstance(actual, str) and actual.startswith("="))
        finally:
            wb_formulas.close()
        return results

    @staticmethod
    def _formula_addresses(path: Path) -> list[tuple[str, str]]:
        """列出工作簿内全部公式单元格（``工作表!地址``）。"""
        found: list[tuple[str, str]] = []
        wb = load_workbook(str(path), read_only=True, data_only=False)
        try:
            for ws in wb.worksheets:
                for row in ws.iter_rows():
                    for cell in row:
                        if isinstance(cell.value, str) and cell.value.startswith("="):
                            found.append((ws.title, cell.coordinate))
        finally:
            wb.close()
        return found

    @staticmethod
    def _missing_cached_values(path: Path, addresses: list[tuple[str, str]]) -> list[str]:
        """重算后仍没有缓存值的公式单元格（``None`` 视为未计算）。"""
        if not addresses:
            return []
        wb = load_workbook(str(path), data_only=True)
        try:
            missing: list[str] = []
            for sheet_name, addr in addresses:
                if sheet_name not in wb.sheetnames:
                    continue
                if wb[sheet_name][addr].value is None:
                    missing.append(f"{sheet_name}!{addr}")
            return missing
        finally:
            wb.close()

    @staticmethod
    def _blank_formula_addresses(path: Path) -> set[str]:
        """公式文本含 ``""`` 的单元格：空结果是设计内结果，不视为未计算。"""
        found: set[str] = set()
        wb = load_workbook(str(path), data_only=False)
        try:
            for sheet in wb.worksheets:
                for row in sheet.iter_rows():
                    for cell in row:
                        value = cell.value
                        if (isinstance(value, str) and value.startswith("=")
                                and '""' in value):
                            found.add(cell.coordinate)
        finally:
            wb.close()
        return found

    def write_paper(
        self,
        paper_id: int,
        cells: dict[str, Any] | None,
        *,
        formulas: dict[str, Any] | None = None,
        recalc: bool = False,
        actor: str = "api",
        source: str = "web",
        reason: str = "",
        base_hash: str = "",
        base_structure: str = "",
        allow_blank_formulas: bool = False,
    ) -> dict[str, Any]:
        """写入底稿：``cells`` 写值，``formulas`` 写公式。

        只要传了公式，默认用 Excel COM 全量重算并回读缓存值；重算失败或公式
        没有产生缓存值时，回滚写前快照并抛错（fail-closed），不留半成品。

        ``allow_blank_formulas=True`` 时，公式文本含 ``""`` 的单元格允许缓存为空
        （例如 ``=IF(G10="","",...)`` 在未填回函金额时的合法空结果）。
        """
        rec = self.find(paper_id)
        if rec is None:
            raise KeyError(f"底稿 ID {paper_id} 不存在")
        path = self._path(rec)
        if not path.is_file():
            raise FileNotFoundError(f"底稿文件不存在：{path}")
        if base_structure:
            current_structure = self._structure_digest(self._structure_summary(path))
            if base_structure != current_structure:
                raise StructureConflictError(
                    "底稿结构已变化，请重新读取后再写入",
                    current_structure, base_structure)
        values_in = dict(cells or {})
        formulas_in = dict(formulas or {})
        if not values_in and not formulas_in:
            raise ValueError("cells 或 formulas 至少提供一个")
        for addr, formula in formulas_in.items():
            if not isinstance(formula, str) or not formula.startswith("="):
                raise ValueError(f"公式必须以 = 开头：{addr}")
        need_recalc = bool(formulas_in) or bool(recalc)

        before_hash = _sha256(path)
        conflict = bool(base_hash) and base_hash != before_hash

        stamp = datetime.now().strftime("%Y%m%d-%H%M%S") + "-" + actor
        snapshot_dir = self.history_dir / stamp
        snapshot_dir.mkdir(parents=True, exist_ok=True)
        snapshot_path = snapshot_dir / path.name
        shutil.copy2(path, snapshot_path)

        recalc_report: dict[str, Any] = {"recalculated": False, "reason": "未请求重算"}
        formula_results: dict[str, Any] = {}
        try:
            wb = load_workbook(str(path))
            try:
                ws = wb.active
                for addr, value in values_in.items():
                    try:
                        ws[str(addr)] = value
                    except AttributeError as exc:
                        raise ValueError(
                            f"单元格 {addr} 属于合并区域，不能直接写入；请写左上角单元格") from exc
                for addr, formula in formulas_in.items():
                    try:
                        ws[str(addr)] = formula
                    except AttributeError as exc:
                        raise ValueError(
                            f"单元格 {addr} 属于合并区域，不能直接写入；请写左上角单元格") from exc
                wb.save(str(path))
            finally:
                wb.close()

            if need_recalc:
                from workbench.engine.excel_recalc import recalculate_workbook

                formula_addresses = self._formula_addresses(path)
                recalc_report = recalculate_workbook(path)
                formula_results = self._read_formula_results(path, formulas_in)
                missing = [
                    addr for addr, item in formula_results.items()
                    if not item.get("cached") or not item.get("formula_persisted")
                ]
                errors = [
                    addr for addr, item in formula_results.items()
                    if isinstance(item.get("value"), str) and item["value"].startswith("#")
                ]
                missing += self._missing_cached_values(path, formula_addresses)
                problems = sorted(set(missing + errors))
                if allow_blank_formulas:
                    blank_ok = self._blank_formula_addresses(path)
                    problems = [item for item in problems
                                if item not in blank_ok
                                and item.split("!")[-1] not in blank_ok]
                if problems:
                    raise ValueError(
                        "公式重算后校验未通过：" + "、".join(problems[:5])
                        + (" 等" if len(problems) > 5 else ""))
            else:
                # openpyxl 保存会丢掉公式缓存；只要工作簿里有公式，就必须重算。
                formula_addresses = self._formula_addresses(path)
                if formula_addresses:
                    from workbench.engine.excel_recalc import recalculate_workbook

                    recalc_report = recalculate_workbook(path)
                    missing = self._missing_cached_values(path, formula_addresses)
                    if allow_blank_formulas:
                        blank_ok = self._blank_formula_addresses(path)
                        missing = [item for item in missing
                                   if item not in blank_ok
                                   and item.split("!")[-1] not in blank_ok]
                    if missing:
                        raise ValueError(
                            "公式重算后校验未通过：" + "、".join(missing[:5])
                            + (" 等" if len(missing) > 5 else ""))
        except Exception:
            shutil.copy2(snapshot_path, path)
            raise

        structure_hash = self._structure_digest(self._structure_summary(path))
        formula_issues = self._formula_issues(path)
        after_hash = _sha256(path)
        event = self.append_event(
            "workpaper.write",
            f"底稿/{rec.get('file')}",
            actor=actor,
            source=source,
            reason=reason,
            paper_id=int(paper_id),
            index_no=rec.get("index_no"),
            before_hash=before_hash,
            after_hash=after_hash,
            base_hash=base_hash,
            conflict=conflict,
            snapshot=str(snapshot_dir.relative_to(self.root)),
            formula_cells=len(formulas_in),
            formulas=sorted(formulas_in),
            formula_issues=formula_issues,
            structure_hash=structure_hash,
            recalc=recalc_report,
        )

        revision = self._bump_index(paper_id, after_hash, actor,
                                    structure_hash=structure_hash)
        self.update_state(last_checkpoint=f"{actor} 写入 {rec.get('name')}")
        self.update_memory(
            f"{actor} 写入 {rec.get('name')}（{source}）",
            artifacts=[f"底稿/{rec.get('file')}"],
        )
        return {
            "paper": rec,
            "before_hash": before_hash,
            "after_hash": after_hash,
            "conflict": conflict,
            "snapshot": str(snapshot_dir),
            "event": event,
            "revision": revision,
            "formula_results": formula_results,
            "formula_issues": formula_issues,
            "structure_hash": structure_hash,
            "recalc": recalc_report,
        }

    def mark_region(
        self,
        paper_id: int,
        cell_range: str,
        *,
        color: str = "FFFFF2CC",
        actor: str = "api",
        source: str = "web",
        reason: str = "",
    ) -> dict[str, Any]:
        """给数据区涂浅黄（只改样式，不改值）；写前快照，可回滚。"""
        rec = self.find(paper_id)
        if rec is None:
            raise KeyError(f"底稿 ID {paper_id} 不存在")
        path = self._path(rec)
        if not path.is_file():
            raise FileNotFoundError(f"底稿文件不存在：{path}")
        text = str(cell_range or "").strip()
        if not text:
            raise ValueError("缺少单元格区域 range（如 B9:H25）")
        fill_color = str(color or "FFFFF2CC")
        before_hash = _sha256(path)
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S") + "-" + actor
        snapshot_dir = self.history_dir / stamp
        snapshot_dir.mkdir(parents=True, exist_ok=True)
        snapshot_path = snapshot_dir / path.name
        shutil.copy2(path, snapshot_path)
        formula_addresses: list[tuple[str, str]] = []
        recalc_report: dict[str, Any] = {"recalculated": False, "reason": "无公式"}
        try:
            wb = load_workbook(str(path))
            try:
                ws = wb.active
                target = ws[text]
                rows = target if isinstance(target, tuple) else ((target,),)
                for row in rows:
                    for cell in row:
                        cell.fill = PatternFill("solid", fgColor=fill_color)
                wb.save(str(path))
            finally:
                wb.close()
            # openpyxl 保存会丢公式缓存；有公式就必须让 Excel 重算补回缓存值。
            formula_addresses = self._formula_addresses(path)
            if formula_addresses:
                from workbench.engine.excel_recalc import recalculate_workbook

                recalc_report = recalculate_workbook(path)
                missing = self._missing_cached_values(path, formula_addresses)
                if missing:
                    raise ValueError(
                        "公式重算后校验未通过：" + "、".join(missing[:5])
                        + (" 等" if len(missing) > 5 else ""))
        except Exception:
            shutil.copy2(snapshot_path, path)
            raise

        after_hash = _sha256(path)
        event = self.append_event(
            "workpaper.mark",
            f"底稿/{rec.get('file')}",
            actor=actor,
            source=source,
            reason=reason,
            paper_id=int(paper_id),
            range=text,
            color=fill_color,
            formula_cells=len(formula_addresses),
            recalc=recalc_report,
            before_hash=before_hash,
            after_hash=after_hash,
            snapshot=str(snapshot_dir.relative_to(self.root)),
        )
        revision = self._bump_index(paper_id, after_hash, actor)
        self.update_state(last_checkpoint=f"{actor} 标记数据区 {rec.get('name')}")
        self.update_memory(
            f"{actor} 标记数据区 {rec.get('name')}（{source}）",
            artifacts=[f"底稿/{rec.get('file')}"],
        )
        return {
            "paper": rec,
            "range": text,
            "color": fill_color,
            "before_hash": before_hash,
            "after_hash": after_hash,
            "snapshot": str(snapshot_dir),
            "event": event,
            "revision": revision,
            "recalc": recalc_report,
        }

    def review_paper(
        self,
        paper_id: int,
        *,
        reviewer: str,
        source: str = "web",
        reason: str = "",
    ) -> dict[str, Any]:
        rec = self.find(paper_id)
        if rec is None:
            raise KeyError(f"底稿 ID {paper_id} 不存在")
        # 待办门禁（human-answer-todo C6）：项目账套目录唯一账套时按指纹查未答复；
        # 下沉到领域层，CLI 直调 review_paper 同样被拦（ep 层另有 ?source= 口径检查）。
        # 多账套/无账套目录无法确定指纹 → 不猜，交由 ep 层请求口径兜底。
        from workbench.todo_store import TodoGateError, store_for
        ledger_dir = self.root / "账套"
        ledgers = sorted(
            p for p in ledger_dir.iterdir()
            if p.is_file() and p.suffix.lower() in {".eadt", ".ecpa", ".mdb", ".exl", ".edat"}
        ) if ledger_dir.is_dir() else []
        if len(ledgers) == 1:
            unanswered = store_for(str(ledgers[0])).unanswered_ids(workpaper_id=paper_id)
            if unanswered:
                raise TodoGateError(unanswered, f"底稿 {paper_id} 复核")
        reviewer_name = str(reviewer or "").strip()
        if not reviewer_name:
            raise ValueError("复核者不能为空")
        index = self.load_index()
        matched = False
        for item in index.get("papers") or []:
            try:
                item_id = int(item.get("id"))
            except (TypeError, ValueError):
                continue
            if item_id != int(paper_id):
                continue
            matched = True
            preparer = str(item.get("preparer") or item.get("prepared_by") or "").strip()
            if not preparer:
                raise ValueError("原编制者缺失，不能复核通过；需人工核对并迁移签署记录")
            from workbench.assurance import ensure_human_evidence_cleared, same_signer
            if same_signer(reviewer_name, preparer):
                raise ValueError("编制者与复核者不得为同一人（职责分离）")
            if str(item.get("status") or "") != "待复核":
                raise ValueError("复核通过前必须处于待复核；禁止从草稿直接批准")
            ensure_human_evidence_cleared(
                idx=str(item.get("index_no") or ""),
                evidence=item.get("human_evidence"), action="复核通过")
            from workbench.assurance import normalize_conclusion
            original_conclusion = str(item.get("conclusion") or item.get("审计结论") or "").strip()
            if not original_conclusion:
                raise ValueError("原审计结论缺失，不能复核通过；需人工核对迁移，不得在批准时补写")
            try:
                approved_conclusion = normalize_conclusion(original_conclusion)
            except ValueError as exc:
                raise ValueError(f"原审计结论无法识别，需人工核对迁移：{exc}") from exc
            if approved_conclusion == "须进一步获取证据":
                raise ValueError("“须进一步获取证据”不能复核通过")
            prepared_at = str(
                item.get("prepare_date") or item.get("prepared_at")
                or item.get("preparedAt") or item.get("编制日期") or ""
            ).strip()
            if not prepared_at:
                raise ValueError("原编制日期缺失，不能复核通过；需人工核对迁移，不得在批准时补写")
            item.update({
                "reviewer": reviewer_name,
                "review_date": date.today().isoformat(),
                "status": "reviewed",
                "updated_at": now_iso(),
                "updated_by": reviewer_name,
            })
            break
        if not matched:
            raise KeyError(f"底稿 ID {paper_id} 的索引记录不可读")
        index["revision"] = int(index.get("revision", 0)) + 1
        index["updated_at"] = now_iso()
        self.save_index(index)
        event = self.append_event(
            "workpaper.review",
            f"底稿/{rec.get('file')}",
            actor=reviewer,
            source=source,
            reason=reason,
            paper_id=int(paper_id),
            index_no=rec.get("index_no"),
        )
        self.update_memory(f"{reviewer} 复核 {rec.get('name')}", artifacts=[f"底稿/{rec.get('file')}"])
        return {"paper": rec, "event": event, "revision": index["revision"]}

    # ---------- 导入 / 迁移 ----------

    def import_source(
        self,
        source_dir: str | Path,
        *,
        project: dict[str, Any] | None = None,
        actor: str = "migration",
        overwrite: bool = True,
    ) -> list[dict[str, Any]]:
        source = Path(source_dir).expanduser().resolve()
        if not source.is_dir():
            raise FileNotFoundError(f"生成底稿目录不存在：{source}")
        self.ensure(project)
        if project:
            current = self.load_project()
            current.update(project)
            self.save_project(current)

        old_index = _read_json(source / "index.json", {})
        old_papers = old_index.get("papers") if isinstance(old_index, dict) else None
        current_index = self.load_index()
        current_papers = current_index.get("papers") or []
        if current_papers:
            signed_existing = [
                str(p.get("id") or p.get("index_no") or p.get("file") or "")
                for p in current_papers
                if str(p.get("reviewer") or "").strip() not in {"", "待复核"}
                or str(p.get("status") or "") in {"已复核", "reviewed"}
            ]
            if signed_existing and overwrite:
                raise ValueError(
                    "项目已有复核签署记录，禁止通过重复导入重建索引并清洗状态；"
                    "须人工迁移或显式授权的独立迁移流程："
                    + "、".join(signed_existing[:5]))
        current_by_file = {
            str(p.get("file") or ""): p for p in current_papers if isinstance(p, dict)
        }
        current_by_id: dict[int, dict[str, Any]] = {}
        for paper in current_papers:
            if not isinstance(paper, dict):
                continue
            try:
                current_by_id[int(paper.get("id"))] = paper
            except (TypeError, ValueError):
                continue
        # 重复导入是索引重建，不是签署迁移。当前记录中的人工结论、编制/复核链、
        # 人工程序证据及稳定 ID 均不得被源 index.json 的旧值覆盖。
        preserved_fields = {
            "status", "conclusion", "审计结论", "preparer", "prepared_by",
            "prepare_date", "prepared_at", "preparedAt", "编制日期",
            "reviewer", "review_date", "reviewed_at", "reviewedAt", "复核日期",
            "reviewed", "human_evidence", "required_human_programs",
        }
        records: list[dict[str, Any]] = []
        files = sorted(p for p in source.glob("*.xlsx") if p.is_file())
        if not files:
            raise FileNotFoundError(f"生成底稿目录没有 xlsx：{source}")
        for i, path in enumerate(files, 1):
            target = self.workpapers / path.name
            if target.exists() and not overwrite:
                pass
            else:
                shutil.copy2(path, target)
            old = None
            if isinstance(old_papers, list):
                old = next((x for x in old_papers if x.get("file") == path.name), None)
            current = current_by_file.get(path.name)
            old_id = int((old or {}).get("id") or (900000 + i))
            if current is None:
                current = current_by_id.get(old_id)
            if current is not None and old is not None:
                try:
                    if int(current.get("id")) != old_id:
                        raise ValueError(
                            f"底稿 {path.name} 的 file/id 对应关系冲突；拒绝猜测合并，需人工核对")
                except (TypeError, ValueError) as exc:
                    if isinstance(exc, ValueError) and "冲突" in str(exc):
                        raise
            record = {
                "id": int(current.get("id") if current is not None else old_id),
                "index_no": (current or old or {}).get("index_no") or "",
                "name": (current or old or {}).get("name") or path.stem,
                "file": path.name,
                "account": (current or old or {}).get("account") or "",
                "category": (current or old or {}).get("category") or "实质性程序",
                "subcategory": (current or old or {}).get("subcategory") or "其他",
                "status": (old or {}).get("status") or "编制中",
                "preparer": (old or {}).get("preparer") or "",
                # 导入只搬运已有签署元数据，不自动补编制者或复核日期。
                "prepare_date": (old or {}).get("prepare_date") or "",
                "reviewer": (old or {}).get("reviewer") or "",
                "review_date": (old or {}).get("review_date") or "",
                "hash": _sha256(target),
                "updated_at": now_iso(),
                "updated_by": actor,
            }
            if current is not None:
                for field in preserved_fields:
                    if field in current:
                        record[field] = current[field]
            records.append(record)
        imported_files = {record["file"] for record in records}
        if not overwrite:
            # 增量导入不能把源目录中不存在的其他项目底稿从索引移除。
            records.extend(
                paper for paper in current_papers
                if isinstance(paper, dict) and str(paper.get("file") or "") not in imported_files
            )
        try:
            current_revision = int(current_index.get("revision", 0) or 0)
        except (TypeError, ValueError):
            current_revision = 0
        index = {
            "schema": SCHEMA_INDEX,
            "revision": max(
                current_revision,
                int(old_index.get("revision", 0) if isinstance(old_index, dict) else 0),
            ) + 1,
            "updated_at": now_iso(),
            "papers": records,
        }
        self.save_index(index)
        self.append_event("project.import", f"底稿/{self.root.name}", actor=actor, source="migration",
                          count=len(records), source_dir=str(source))
        for rec in records:
            self.append_event("workpaper.import", f"底稿/{rec['file']}", actor=actor, source="migration",
                              paper_id=rec["id"], index_no=rec["index_no"])
        self.update_state(last_checkpoint=f"导入 {len(records)} 份底稿")
        self.update_memory(
            f"从 {source} 导入 {len(records)} 份底稿到本地项目包",
            artifacts=["底稿/index.json", "底稿/events.jsonl"],
        )
        return records

    # ---------- 底稿包 ----------

    @staticmethod
    def _is_link(path: Path) -> bool:
        return path.is_symlink() or bool(getattr(path, "is_junction", lambda: False)())

    @staticmethod
    def _archive_key(name: str) -> str:
        """跨平台统一 zip 条目名，并按常见不敏感文件系统识别碰撞。"""
        normalized = str(name).replace("\\", "/")
        return "/".join(part.rstrip(" .").casefold() for part in normalized.split("/"))

    def _paper_source(self, rec: dict[str, Any]) -> Path:
        """索引中的 file 只能是底稿目录内的普通相对路径，禁止链接/穿越。"""
        raw = str(rec.get("file") or "").strip()
        # 同时按 Windows 与 POSIX 语义检查分隔符，防止 Linux 导出时把反斜杠当普通字符
        # 形成含 ".." 的 zip 条目；实际运行平台的 Path 仍负责最终文件定位。
        normalized_raw = raw.replace("\\", "/")
        posix_relative = PurePosixPath(normalized_raw)
        relative = Path(raw)
        if (not raw or "\x00" in raw or posix_relative.is_absolute()
                or relative.is_absolute() or relative.drive
                or ".." in posix_relative.parts or ".." in relative.parts):
            raise ValueError("底稿文件必须位于底稿目录且使用相对路径，禁止 .. 或驱动器路径")
        root = self.workpapers.resolve()
        if self._is_link(self.workpapers):
            raise ValueError("底稿目录本身不允许为符号链接或 junction")
        try:
            root.relative_to(self.root.resolve())
        except ValueError as exc:
            raise ValueError("底稿目录越出项目根，拒绝打包") from exc
        candidate = root
        for part in relative.parts:
            candidate = candidate / part
            if self._is_link(candidate):
                raise ValueError("底稿目录不允许通过符号链接或 junction 导出文件")
        src = candidate.resolve()
        try:
            src.relative_to(root)
        except ValueError as exc:
            raise ValueError("底稿文件越出底稿目录，拒绝打包") from exc
        return src

    def latest_pack(self) -> dict[str, Any] | None:
        path = self.root / "底稿包" / "latest.json"
        if not path.is_file():
            return None
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None

    def pack(
        self,
        *,
        ids: list[int] | None = None,
        actor: str = "api",
        source: str = "web",
        strict_review_state: bool = False,
    ) -> dict[str, Any]:
        """把项目底稿、索引、事件、状态打成 zip + manifest。"""
        with self._metadata_lock:
            return self._pack_locked(
                ids=ids, actor=actor, source=source,
                strict_review_state=strict_review_state,
            )

    def _pack_locked(
        self,
        *,
        ids: list[int] | None,
        actor: str,
        source: str,
        strict_review_state: bool,
    ) -> dict[str, Any]:
        from workbench.workpaper_pack import (
            PackError, parse_strict_json, validate_signature_trace, validate_strict_state_items,
        )

        index_bytes: bytes | None = None
        session_bytes: bytes | None = None
        project_bytes: bytes | None = None
        events_bytes: bytes | None = None
        index_snapshot_present = False
        session_snapshot_present = False
        if strict_review_state:
            # 原始字节、解析、校验、入包使用同一份快照，消除校验后重读的 TOCTOU。
            if self.index_path.is_symlink() or self._is_link(self.index_path):
                raise PackError("严格导出拒绝链接的 index.json")
            if self.index_path.is_file():
                try:
                    index_bytes = self.index_path.read_bytes()
                    index_snapshot_present = True
                    index_payload = parse_strict_json(index_bytes, source="index.json")
                except PackError:
                    raise
                except (OSError, UnicodeError, ValueError) as exc:
                    raise PackError("严格导出要求 project/index.json 完整可读；拒绝按空索引继续") from exc
            else:
                index_payload = {"papers": []}
            validate_strict_state_items(
                {"index": index_payload}, _recursive=True, context="project-index")
            records = index_payload.get("papers", []) if isinstance(index_payload, dict) else index_payload
            if not isinstance(records, list):
                raise PackError("严格导出要求 index.papers 为数组")

            if self.state_path.is_symlink() or self._is_link(self.state_path):
                raise PackError("严格导出拒绝链接的 session_state.json")
            if self.state_path.is_file():
                try:
                    session_bytes = self.state_path.read_bytes()
                    session_snapshot_present = True
                    session_payload = parse_strict_json(session_bytes, source="session_state.json")
                except PackError:
                    raise
                except (OSError, UnicodeError, ValueError) as exc:
                    raise PackError("严格导出要求 session_state.json 完整可读；拒绝按空状态继续") from exc
                validate_strict_state_items(
                    session_payload, _recursive=True, context="session")
            if not self.project_path.is_file() or self._is_link(self.project_path):
                raise PackError("严格导出要求 项目.json 为普通文件；拒绝缺失或链接元数据")
            try:
                project_bytes = self.project_path.read_bytes()
                project_snapshot = parse_strict_json(project_bytes, source="项目.json")
            except PackError:
                raise
            except (OSError, UnicodeError, ValueError) as exc:
                raise PackError("严格导出要求 项目.json 完整可读；拒绝以默认身份替代坏文件") from exc
            if not isinstance(project_snapshot, dict):
                raise PackError("严格导出要求 项目.json 为对象")
            validate_signature_trace(project_snapshot, source="项目.json")
            events_bytes = b""
            if self._is_link(self.events_path) or (self.events_path.exists() and not self.events_path.is_file()):
                raise PackError("严格导出拒绝链接或非普通文件的 events.jsonl")
            if self.events_path.is_file():
                try:
                    events_bytes = self.events_path.read_bytes()
                    event_rows = [
                        parse_strict_json(line.encode("utf-8"), source="events.jsonl")
                        for line in events_bytes.decode("utf-8").splitlines() if line.strip()
                    ]
                except PackError:
                    raise
                except (OSError, UnicodeError, ValueError) as exc:
                    raise PackError("严格导出要求 events.jsonl 每行均为完整 JSON") from exc
                validate_signature_trace(event_rows, source="events.jsonl")
            papers = [rec for rec in records if isinstance(rec, dict)]
        else:
            papers = self.papers()
        # 即使只导出部分 ID，也先约束全量索引中的 file，防止恶意路径随包复制。
        for rec in papers:
            self._paper_source(rec)
        selected_ids = [int(p.get("id") or 0) for p in papers]
        duplicated = sorted({x for x in selected_ids if selected_ids.count(x) > 1})
        if duplicated:
            raise ValueError(f"索引含重复底稿 ID，拒绝打包：{duplicated[:5]}")
        if ids is not None:
            wanted = set(normalize_paper_ids(ids))
            missing_ids = sorted(wanted - set(selected_ids))
            if missing_ids:
                raise ValueError(f"指定底稿 ID 在索引中不存在，拒绝部分打包：{missing_ids[:10]}")
            papers = [p for p in papers if int(p.get("id") or 0) in wanted]
        if not papers:
            raise ValueError("没有可打包的底稿")

        if strict_review_state and project_bytes is not None:
            project = self._with_derived_audit_type(parse_strict_json(project_bytes, source="项目.json"))
        else:
            project = self.load_project()
        if not isinstance(project, dict):
            raise ValueError("项目元数据必须为对象，拒绝生成默认身份包")
        raw_project_id = str(project.get("project_id") or self.root.name).strip()
        if (not raw_project_id or raw_project_id in {".", ".."}
                or Path(raw_project_id).name != raw_project_id
                or any(ch in raw_project_id for ch in '/\\:*?"<>|')
                or raw_project_id.rstrip(" .") != raw_project_id):
            raise ValueError("project_id 必须是安全的单段名称，不能包含路径分隔符、盘符或相对路径")
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        pack_id = f"{raw_project_id}_{stamp}_{uuid4().hex[:8]}"
        out_root_raw = self.root / "底稿包"
        if out_root_raw.exists() and self._is_link(out_root_raw):
            raise ValueError("底稿包输出目录不允许为符号链接或 junction")
        out_root = out_root_raw.resolve()
        try:
            out_root.relative_to(self.root.resolve())
        except ValueError as exc:
            raise ValueError("底稿包输出目录越出项目根，拒绝写入") from exc
        out_root.mkdir(parents=True, exist_ok=True)
        folder = out_root / pack_id
        zip_path = out_root / f"{pack_id}.zip"
        for target in (folder, zip_path):
            if target.resolve().parent != out_root or target.exists():
                raise ValueError("底稿包输出路径无效或已存在；拒绝覆盖")
        # mkdir(exist_ok=False) 是跨进程的独占创建点；同名碰撞直接失败而不是复用旧目录。
        folder.mkdir(parents=False, exist_ok=False)
        created_files: list[Path] = []
        try:
            created_files = self._pack_populate_locked(
                folder=folder, out_root=out_root, pack_id=pack_id, project=project,
                papers=papers, ids=ids, strict_review_state=strict_review_state,
                index_bytes=index_bytes, session_bytes=session_bytes,
                index_snapshot_present=index_snapshot_present,
                session_snapshot_present=session_snapshot_present,
                actor=actor, source=source, project_bytes=project_bytes,
                events_bytes=events_bytes,
            )
            manifest_on_disk = parse_strict_json(
                (folder / "manifest.json").read_bytes(), source="manifest.json")
            expected_hashes = {
                folder / str(item["archive_file"]): item["hash"]
                for item in manifest_on_disk.get("papers", [])
            }
            with zipfile.ZipFile(zip_path, "x", zipfile.ZIP_DEFLATED) as archive:
                for path in created_files:
                    payload = path.read_bytes()
                    if path in expected_hashes and "sha256:" + hashlib.sha256(payload).hexdigest() != expected_hashes[path]:
                        raise OSError(f"压缩前底稿字节与 manifest 哈希不一致：{path.name}")
                    archive.writestr(path.relative_to(folder).as_posix(), payload)
            with zipfile.ZipFile(zip_path) as archive:
                if archive.testzip() is not None:
                    raise OSError("生成的底稿 zip CRC 校验失败")
                if len(archive.namelist()) != len(created_files):
                    raise OSError("zip 条目数与显式归档清单不一致")
        except Exception:
            # 只清理本次独占创建的目录/zip；不触碰任何既有包。
            shutil.rmtree(folder, ignore_errors=True)
            try:
                zip_path.unlink(missing_ok=True)
            except OSError:
                pass
            raise

        manifest_path = folder / "manifest.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        latest = {**manifest, "path": str(zip_path), "folder": str(folder),
                  "bytes": zip_path.stat().st_size}
        latest_path = out_root / "latest.json"
        if latest_path.exists() or latest_path.is_symlink():
            if self._is_link(latest_path) or not latest_path.is_file():
                raise ValueError("latest.json 为链接或非普通文件，拒绝跟随写入")
            try:
                if latest_path.resolve().parent != out_root:
                    raise ValueError("latest.json 解析后越出包输出根")
            except OSError as exc:
                raise ValueError("latest.json 无法核验，拒绝写入") from exc
        latest_tmp = out_root / f".latest-{pack_id}.tmp"
        try:
            latest_tmp.write_text(
                json.dumps(latest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            os.replace(latest_tmp, latest_path)
        finally:
            try:
                latest_tmp.unlink(missing_ok=True)
            except OSError:
                pass
        self.update_memory(f"生成底稿包 {pack_id}", artifacts=[f"底稿包/{zip_path.name}"])
        return latest

    def _pack_populate_locked(
        self, *, folder: Path, out_root: Path, pack_id: str, project: dict[str, Any],
        papers: list[dict[str, Any]], ids: Any, strict_review_state: bool,
        index_bytes: bytes | None, session_bytes: bytes | None,
        index_snapshot_present: bool, session_snapshot_present: bool,
        actor: str, source: str, project_bytes: bytes | None = None,
        events_bytes: bytes | None = None,
    ) -> list[Path]:
        """填充独立包目录并返回显式归档清单；任何缺失/覆盖/哈希变化均失败。"""
        if strict_review_state and project_bytes is not None:
            (folder / "项目.json").write_bytes(project_bytes)
        else:
            src = self.project_path
            if src.is_file():
                shutil.copy2(src, folder / "项目.json")
        if strict_review_state:
            if session_snapshot_present:
                (folder / "session_state.json").write_bytes(session_bytes or b"")
            if index_snapshot_present:
                (folder / "index.json").write_bytes(index_bytes or b"")
        else:
            if (self.root / "session_state.json").is_file():
                shutil.copy2(self.root / "session_state.json", folder / "session_state.json")
            if self.index_path.is_file():
                shutil.copy2(self.index_path, folder / "index.json")

        archived: list[Path] = []
        # Windows/NTFS 与解压软件可能大小写不敏感；保留名必须按 casefold + 去尾点空格比较。
        reserved_archive_names = {
            self._archive_key(name) for name in (
                "项目.json", "session_state.json", "index.json", "events.jsonl", "manifest.json")
        }
        for relative_name in ("项目.json", "session_state.json", "index.json"):
            candidate = folder / relative_name
            if candidate.is_file():
                archived.append(candidate)

        manifest_papers: list[dict[str, Any]] = []
        seen_archive_names: set[str] = set()
        for rec in papers:
            src = self._paper_source(rec)
            if not src.is_file():
                raise FileNotFoundError(
                    f"选中的底稿文件缺失或不是普通文件：id={rec.get('id')}，file={rec.get('file')!r}；拒绝部分打包")
            # 顶层文件沿用 zip 根目录的旧布局；子目录保留相对路径，避免同名覆盖。
            relative_file = Path(str(rec.get("file") or ""))
            target = folder / relative_file
            archive_name = target.relative_to(folder).as_posix()
            archive_key = self._archive_key(archive_name)
            if archive_key in reserved_archive_names:
                raise ValueError(f"底稿文件名与包保留元数据冲突（忽略大小写/尾点空格）：{archive_name}")
            if archive_key in seen_archive_names:
                raise ValueError(f"多个底稿映射到同一包内路径（忽略大小写/尾点空格），拒绝覆盖：{archive_name}")
            seen_archive_names.add(archive_key)
            target.parent.mkdir(parents=True, exist_ok=True)
            if target.exists():
                raise ValueError(f"包内目标已存在，拒绝覆盖：{archive_name}")
            shutil.copy2(src, target)
            if not target.is_file():
                raise OSError(f"底稿复制后不可读：{archive_name}")
            source_hash = _sha256(src)
            copied_hash = _sha256(target)
            if source_hash != copied_hash:
                raise OSError(f"底稿复制前后哈希不一致：{archive_name}")
            archived.append(target)
            manifest_papers.append({
                "id": rec.get("id"),
                "index_no": rec.get("index_no"),
                "name": rec.get("name"),
                "file": rec.get("file"),
                "archive_file": archive_name,
                "hash": copied_hash,
                "status": rec.get("status"),
            })
        # 先落 pack.create 事件，再复制 events.jsonl：包内事件流必须包含本次打包自身，
        # 否则 zip 里的留痕比项目根少一条（审计可追溯性缺口）。
        self.append_event(
            "pack.create", f"底稿包/{pack_id}.zip", actor=actor, source=source,
            pack_id=pack_id, workpaper_count=len(manifest_papers))
        events_count = 0
        if strict_review_state:
            from workbench.workpaper_pack import parse_strict_json, validate_signature_trace
            # 先校验包含本次 pack.create 的最终字节，再原样入包；不做静默过滤。
            final_events_bytes = self.events_path.read_bytes()
            if not final_events_bytes.startswith(events_bytes or b""):
                raise PackError("events.jsonl 在打包期间发生非追加变化；拒绝混用快照")
            final_rows = [
                parse_strict_json(line.encode("utf-8"), source="events.jsonl")
                for line in final_events_bytes.decode("utf-8").splitlines() if line.strip()
            ]
            validate_signature_trace(final_rows, source="events.jsonl")
            events_bytes = final_events_bytes
        elif self.events_path.is_file():
            events_bytes = self.events_path.read_bytes()
        if events_bytes is not None:
            (folder / "events.jsonl").write_bytes(events_bytes)
            archived.append(folder / "events.jsonl")
            events_count = sum(1 for line in events_bytes.decode("utf-8").splitlines() if line.strip())

        manifest = {
            "schema": "auditpine.project_pack/1",
            "pack_id": pack_id,
            "project_id": project.get("project_id"),
            "client_name": project.get("client_name"),
            "period": project.get("period"),
            "generated_at": now_iso(),
            "workpaper_count": len(manifest_papers),
            "papers": manifest_papers,
            "events_count": events_count,
            "source": "project",
            "project_root": str(self.root),
            "selected_ids": [p.get("id") for p in papers],
        }
        manifest_path = folder / "manifest.json"
        manifest_path.write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        archived.append(manifest_path)
        return archived
