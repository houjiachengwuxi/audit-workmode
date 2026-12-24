# -*- coding: utf-8 -*-
"""跨项目只读聚合（pine-pi 多项目能力 R01/R04，spec AC-1…13/34…38）。

单引擎单项目运行模型不变：本模块只做**只读汇总**——逐项目读自身产物目录
（待办台账/重要性/底稿包/归档登记/gate verdict），**不解析 .eadt**（避 ACE
并发 0xC0000005），单行独立 try/except，坏行不阻塞整屏。

产物根复刻壳 ``validateSwitchTarget`` 规则（单权威口径的只读副本）：

- 项目根 = ``audit_unit_root || project_dir``；
- 落在只读根（corpus 前缀）或目录不存在 → 全局输出区 ``out_root()``；
- 可写项目 → ``<项目根>/<WORKPAPER_SUBDIR>``（默认 ``2_实质性底稿``，
  环境变量 ``WORKBENCH_WORKPAPER_SUBDIR`` 与壳配置同源注入）。

门禁列口径（plan R2）：报告门禁=持久化 ``gate_verdict.json`` report 段
（缺=**未评估**，行内显式 evaluated_at）；归档门禁=活读 json 态
（重要性确认 + 无未答复待办 + 底稿包存在）。总览绿标≠此刻可导出，
导出路径仍活算门禁（既有判定不变）。
"""
from __future__ import annotations

import json
import logging
import json
import os
import threading
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

from workbench import projects
from workbench.engine.workpaper_editor import account_fingerprint
from workbench.paths import out_root

logger = logging.getLogger(__name__)

__all__ = [
    "READONLY_ROOTS",
    "configured_roots",
    "scan_roots_meta",
    "resolve_project_root",
    "project_out_root",
    "project_data_root_override",
    "project_config_path",
    "PROJECT_CONFIG_NAME",
    "record_for",
    "fingerprint_of",
    "out_root_for_source",
    "todo_root_for_source",
    "chat_root_for_source",
    "legacy_chat_root",
    "gate_verdict_path_for_source",
    "read_gate_verdict",
    "write_gate_verdict",
    "overview",
]

#: 只读根前缀（与壳 main.js readOnlyRoots 同口径）；测试可 monkeypatch。
READONLY_ROOTS: tuple[Path, ...] = (projects.REPO / "corpus",)

#: 项目根下的**项目配置文件**（只存“这个项目怎么放”的指针，不存底稿数据）。
#: 为什么放项目根：它本身就是“本项目的设置”，在用户指定数据目录之前就得可读；
#: 底稿/重要性/待办等**项目数据**全部走 :func:`project_out_root` → 用户可配目录。
PROJECT_CONFIG_NAME = "项目基本信息.json"

#: data_root 缓存：``{配置路径: (mtime_ns, raw)}``（project_out_root 调用极频繁）
_PROJECT_DATA_ROOT_CACHE: dict[str, tuple[int, str]] = {}


def project_config_path(project_root: Path) -> Path:
    """项目配置文件路径（项目根下）。"""
    return Path(project_root) / PROJECT_CONFIG_NAME


def project_data_root_override(project_root: Path) -> Optional[Path]:
    """读项目配置里的 ``data_root``（用户自定数据目录）；无/无效 → ``None``。

    只**读**不建目录；指向只读根（corpus）时忽略，避免误写只读区。
    """
    path = project_config_path(project_root)
    key = str(path)
    try:
        stamp = path.stat().st_mtime_ns
    except OSError:
        return None
    cached = _PROJECT_DATA_ROOT_CACHE.get(key)
    if cached and cached[0] == stamp:
        raw = cached[1]
    else:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        raw = str((data or {}).get("data_root") or "").strip()
        _PROJECT_DATA_ROOT_CACHE[key] = (stamp, raw)
    if not raw:
        return None
    candidate = Path(raw)
    if not candidate.is_absolute():
        candidate = Path(project_root) / candidate
    if any(_under(candidate, ro) for ro in READONLY_ROOTS):
        return None
    return candidate


def _subdir() -> str:
    raw = os.getenv("WORKBENCH_WORKPAPER_SUBDIR", "")
    return raw.strip() or "2_实质性底稿"


def _under(path: Path, base: Path) -> bool:
    try:
        path.resolve().relative_to(base.resolve())
        return True
    except (ValueError, OSError):
        return False


def configured_roots() -> list[Path]:
    """扫描根配置（未过滤可用性；直接复用 :func:`projects._roots` 以保持一致）。

    顺序：环境变量 ``WORKBENCH_PROJECT_ROOTS`` → ``03_workbench/project_roots.json``
    → 内置默认根。旧版在此重写了一遍同样逻辑，两边一改一漏就会出现
    「项目列表看得到、项目根却是空」的不一致，故改为单一来源。
    """
    return projects._roots()


def scan_roots_meta() -> list[dict[str, Any]]:
    """逐根可用性（AC-36/37）：不存在/无权限 → available=False + 原因。"""
    meta: list[dict[str, Any]] = []
    for root in configured_roots():
        if not root.exists():
            meta.append({"path": str(root), "available": False, "reason": "目录不存在"})
        elif not root.is_dir():
            meta.append({"path": str(root), "available": False, "reason": "不是目录"})
        elif not os.access(root, os.R_OK):
            meta.append({"path": str(root), "available": False, "reason": "无读取权限"})
        else:
            meta.append({"path": str(root), "available": True, "reason": ""})
    return meta


def resolve_project_root(record: dict[str, Any]) -> Optional[Path]:
    """壳规则只读副本：audit_unit_root||project_dir；只读前缀/不存在 → None。"""
    raw = str(record.get("audit_unit_root") or "").strip() or str(record.get("project_dir") or "").strip()
    if not raw:
        return None
    path = Path(raw)
    if any(_under(path, ro) for ro in READONLY_ROOTS):
        return None
    if not path.is_dir():
        return None
    return path


def project_out_root(record: dict[str, Any]) -> Path:
    """项目**数据**根：

    优先级：项目配置 ``data_root``（用户自定，绝对或相对项目根）
           → ``<项目根>/<WORKBENCH_WORKPAPER_SUBDIR 或 2_实质性底稿>``
           → 全局 ``out_root()``（项目不可写时）。

    分层：**程序文件**（模板/母版/规则）永远在插件根 ``03_workbench/workbench`` 只读；
    本函数只能拿到**项目数据**目录（底稿生成/重要性/待办/归档等）。
    """
    root = resolve_project_root(record)
    if root is None:
        return out_root()
    override = project_data_root_override(root)
    return override if override is not None else root / _subdir()


def record_for(source: str) -> Optional[dict[str, Any]]:
    """按账套路径反查项目记录；不在扫描根前缀下 → None（不做全量扫描）。"""
    text = str(source or "").strip()
    if not text:
        return None
    path = Path(text)
    if not any(_under(path, root) for root in configured_roots()):
        return None
    rec = projects.find_project(text)
    if rec is not None:
        return rec
    # 入口C（K3Cloud xlsx）不在 LEDGER_SUFFIXES，discover 不产出；按扫描根合成项目记录
    if path.suffix.lower() in (".xlsx", ".xls"):
        for root in configured_roots():
            if _under(path, root):
                rel = path.resolve().relative_to(root.resolve())
                proj = root / rel.parts[0]
                return {"source": text, "project_dir": str(proj),
                        "audit_unit_root": str(proj), "client": proj.name,
                        "scope": "project"}
    return None


def fingerprint_of(source: str) -> str:
    return account_fingerprint(source)


def out_root_for_source(source: str) -> Path:
    rec = record_for(source)
    return project_out_root(rec) if rec is not None else out_root()


def todo_root_for_source(source: str) -> Optional[Path]:
    """待办根重定向（C2/AC-4）：发现的项目 → 自身产物目录/待办；否则 None（沿用 TODO_ROOT）。"""
    rec = record_for(source)
    if rec is None:
        return None
    return project_out_root(rec) / "待办"


def chat_root_for_source(source: str) -> Optional[Path]:
    """引擎会话区（AC-24）：可写 → 项目产物目录/会话；只读 → 全局/会话/<指纹>。

    非发现项目 → None（沿用 ChatStore 默认：WORKBENCH_CHAT_DIR / cwd 输出，
    保持既有测试与独立部署口径）。
    """
    rec = record_for(source)
    if rec is None:
        return None
    base = project_out_root(rec)
    if base.resolve() == out_root().resolve():
        return base / "会话" / fingerprint_of(source)
    return base / "会话"


def legacy_chat_root() -> Path:
    """遗留全局会话根（AC-31 只读入口；与 ChatStore 默认同口径）。"""
    raw = os.environ.get("WORKBENCH_CHAT_DIR", "")
    return Path(raw) if raw and raw.strip() else Path.cwd() / "输出" / "chat_sessions"


def gate_verdict_path_for_source(source: str) -> Path:
    return out_root_for_source(source) / "gate_verdict.json"


def read_gate_verdict(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        logger.warning("gate verdict 不可读，按未评估处理：%s（%s）", path, exc)
        return {}
    return payload if isinstance(payload, dict) else {}


def write_gate_verdict(source: str, section: str, payload: dict[str, Any]) -> bool:
    """持久化门禁评估（只加落盘不改判定）；写失败仅告警不阻断主流程。"""
    path = gate_verdict_path_for_source(source)
    data = read_gate_verdict(path)
    data[section] = {
        **payload,
        "evaluated_at": datetime.now().isoformat(timespec="seconds"),
    }
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(f".{path.name}.{os.getpid()}.{uuid.uuid4().hex[:8]}.tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        last_error: OSError | None = None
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
        logger.warning("gate verdict 写失败（不阻断主流程）：%s（%s）", path, exc)
        return False
    return True


# --------------------------------------------------------------------------- #
# 总览行
# --------------------------------------------------------------------------- #
def _papers_count(base: Path, fp: str) -> int:
    folder = base / "生成底稿" / fp
    if not folder.is_dir():
        return 0
    return sum(1 for item in folder.glob("*.json") if not item.name.startswith("idx_"))


def _gate_empty() -> dict[str, Any]:
    return {
        "report": {"ready": None, "reasons": [], "evaluated_at": "", "state": "未评估"},
        "archive": {"ready": False, "reasons": [], "evaluated_at": "", "archived": False, "state": "活读"},
    }


def _gate_of_row(source: str, base: Path, fp: str, unanswered: list[str], todo_corrupt: bool) -> dict[str, Any]:
    from workbench.materiality import MaterialityStore
    from workbench.workpaper_pack import archive_status, latest_pack

    verdict = read_gate_verdict(base / "gate_verdict.json")
    rep = verdict.get("report") or {}
    report = {
        "ready": rep.get("ready") if rep else None,
        "reasons": list(rep.get("reasons") or []),
        "evaluated_at": str(rep.get("evaluated_at") or ""),
        "state": "已评估" if rep else "未评估",
    }
    reasons: list[str] = []
    if MaterialityStore(base / "重要性", fp).load() is None:
        reasons.append("重要性尚未由审计师确认")
    if todo_corrupt:
        reasons.append("待办台账不可读，无法确认未答复")
    elif unanswered:
        reasons.append(f"还有 {len(unanswered)} 条待办待人工答复")
    if latest_pack(base / "底稿包", fingerprint=fp) is None:
        reasons.append("尚未生成底稿包")
    archived = bool(archive_status(source, out_root=base / "归档").get("archived"))
    arch = verdict.get("archive") or {}
    archive = {
        "ready": not reasons,
        "reasons": reasons,
        "evaluated_at": str(arch.get("evaluated_at") or ""),
        "archived": archived,
        "state": "活读",
    }
    return {"report": report, "archive": archive}


def _base_row(rec: dict[str, Any], current: Optional[dict[str, Any]]) -> dict[str, Any]:
    return {
        "id": rec.get("id"),
        "label": rec.get("label"),
        "client": rec.get("client"),
        "year": rec.get("year"),
        "source": rec.get("source"),
        "source_name": rec.get("source_name"),
        "project_dir": rec.get("project_dir"),
        "audit_unit_root": rec.get("audit_unit_root"),
        "updated_at": rec.get("updated_at") or "",
        "scope": rec.get("scope"),
        "warnings": list(rec.get("warnings") or []),
        "current": current is not None and rec.get("id") == current.get("id"),
    }


def _row(rec: dict[str, Any], current: Optional[dict[str, Any]]) -> dict[str, Any]:
    from workbench.todo_store import TodoCorruptError, TodoStore

    row = _base_row(rec, current)
    source = str(rec.get("source") or "")
    src_exists = bool(source) and Path(source).is_file()
    base = project_out_root(rec)
    fp = fingerprint_of(source)
    raw_root = str(rec.get("audit_unit_root") or "").strip() or str(rec.get("project_dir") or "").strip()
    readonly = bool(raw_root) and any(_under(Path(raw_root), ro) for ro in READONLY_ROOTS)
    row.update({
        "readonly": readonly,
        "out_dir": str(base),
        "out_scope": "project" if base.resolve() != out_root().resolve() else "global",
        "open_enabled": src_exists,
        "open_disabled_reason": "" if src_exists else f"账套文件不存在：{source or '(无)'}",
        "papers_count": _papers_count(base, fp),
        "pending_preview": [],
        "pending_more": 0,
    })
    if not src_exists:
        row.update({
            "status": "账套缺失", "status_reason": "账套文件缺失，打开禁用",
            "pending_count": None, "pending_display": "—", "gate": _gate_empty(),
        })
        return row

    store = TodoStore(base / "待办", fp)
    global_todo = out_root() / "待办"
    if (not store.path.is_file() and base.resolve() != out_root().resolve()
            and (global_todo / fp / "todos.json").is_file()):
        store = TodoStore(global_todo, fp)  # 独立部署遗留全局台账兜底
    corrupt = False
    unanswered: list[str] = []
    try:
        summ = store.summary()
        if store.path.is_file():
            count = int(summ["counts"]["待答复"])
            row.update({
                "pending_count": count,
                "pending_display": str(count),
                "pending_preview": summ["pending"][:3],
                "pending_more": max(0, count - 3),
            })
        else:
            # 未初始化：定义态不等于有值，"—" 而非 0（硬约束 4）
            row.update({"pending_count": None, "pending_display": "—"})
        unanswered = store.unanswered_ids()
    except TodoCorruptError as exc:
        corrupt = True
        row.update({"pending_count": None, "pending_display": "不可读", "status_reason": str(exc)})
    initialized = (
        store.path.is_file() or row["papers_count"] > 0
        or (base / "gate_verdict.json").is_file()
        or (base / "重要性" / f"{fp}.json").is_file()
    )
    if corrupt:
        status = "不可读"
    elif readonly:
        status = "只读"
    elif not initialized:
        status = "未初始化"
    else:
        status = "就绪"
    row.setdefault("status_reason", "")
    row["status"] = status
    row["gate"] = _gate_of_row(source, base, fp, unanswered, corrupt)
    return row


def _missing_row(child: Path) -> dict[str, Any]:
    """有项目目录但无账套文件（AC-7）：discover 不产出，总览显式登记。"""
    client = projects._company_of_dir(child.name)
    return {
        "id": f"missing::{child}", "label": f"{client} 审计项目", "client": client,
        "year": None, "source": "", "source_name": "", "project_dir": str(child),
        "audit_unit_root": "", "updated_at": "", "scope": "project", "warnings": [],
        "current": False, "readonly": False, "out_dir": "", "out_scope": "global",
        "open_enabled": False, "open_disabled_reason": "项目目录下未发现账套文件",
        "papers_count": 0, "pending_preview": [], "pending_more": 0,
        "pending_count": None, "pending_display": "—",
        "status": "账套缺失", "status_reason": "项目目录下未发现账套文件",
        "gate": _gate_empty(),
    }


def _error_row(rec: dict[str, Any], current: Optional[dict[str, Any]], exc: Exception) -> dict[str, Any]:
    row = _base_row(rec, current)
    row.update({
        "readonly": False, "out_dir": "", "out_scope": "global",
        "open_enabled": bool(rec.get("source")), "open_disabled_reason": "",
        "papers_count": 0, "pending_preview": [], "pending_more": 0,
        "pending_count": None, "pending_display": "不可读",
        "status": "不可读", "status_reason": f"{type(exc).__name__}: {exc}",
        "gate": _gate_empty(),
    })
    return row


def overview(current_source: str = "") -> dict[str, Any]:
    """跨项目只读总览：rows + summary（三数同源）+ roots meta。"""
    records = projects.discover_projects()
    current = projects.project_for_source(records, str(current_source or ""))
    rows: list[dict[str, Any]] = []
    for rec in records:
        try:
            rows.append(_row(rec, current))
        except Exception as exc:  # noqa: BLE001 - 单行失败不阻塞整屏（AC-12）
            logger.warning("总览单行读取失败：%s（%s）", rec.get("client"), exc)
            rows.append(_error_row(rec, current, exc))
    represented = {str(r.get("project_dir") or "") for r in records}
    for root in configured_roots():
        if not root.is_dir():
            continue
        try:
            children = sorted(root.iterdir())
        except OSError:
            continue
        for child in children:
            if not child.is_dir() or not projects._PROJECT_DIR_RE.match(child.name):
                continue
            if str(child) in represented:
                continue
            rows.append(_missing_row(child))
    # 稳定排序：当前置顶 → 待答复降序（None 末位）→ updated_at 降序
    rows.sort(key=lambda r: r["updated_at"], reverse=True)
    rows.sort(key=lambda r: (r["pending_count"] is None, -(r["pending_count"] or 0)))
    rows.sort(key=lambda r: not r["current"])
    summary = {
        "project_count": len(rows),
        "projects_with_pending": sum(1 for r in rows if (r["pending_count"] or 0) > 0),
        "pending_total": sum(r["pending_count"] or 0 for r in rows),
    }
    return {
        "rows": rows,
        "summary": summary,
        "roots": scan_roots_meta(),
        "count": len(rows),
        "current_source": str(current_source or ""),
    }
