"""D5 正式输出写授权门禁（2026-12-07 用户裁决）。

裁决内容（记录于 ADR-0008）：
  - 授权正式簿/正式输出目录写入；
  - 调整分录的编制与批准允许同人（``APPROVAL_SEPARATION_REQUIRED = False``）。

仍然保持的硬约束：
  - 写路径默认关闭，必须显式 ``REA_WB_WRITE_TOOLS=1`` 才启用；
  - 同一时刻只允许一个正式写批次（单写锁）；
  - 每个批次必须登记责任人，写入可追溯；
  - 日志只记录条数/哈希/责任人，不记录金额。
"""
from __future__ import annotations

import hashlib
import json
import os
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

from workbench.paths import out_dir

#: 正式写开关；未置 1 时所有正式写被拒（默认关闭）
WRITE_TOOLS_ENV = "REA_WB_WRITE_TOOLS"

#: D5 裁决：不强制编制/批准异人（其余门禁不变）
APPROVAL_SEPARATION_REQUIRED = False

#: 正式写产物与日志子目录（位于 out_dir 下，随 WORKBENCH_OUT_DIR 隔离）
FORMAL_WRITE_SUBDIR = "调整确认"
LOCK_FILE_NAME = "workbench_formal_write.lock"
LOG_FILE_NAME = "formal_write_log.jsonl"


class FormalWriteError(RuntimeError):
    """正式写被拒（HTTP 403/409 语义）。"""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def formal_write_enabled() -> bool:
    """是否显式启用正式写。每次实时读取，便于测试与运维切换。"""
    return os.environ.get(WRITE_TOOLS_ENV, "").strip() == "1"


def default_lock_path() -> Path:
    override = os.environ.get("REA_WB_FORMAL_WRITE_LOCK", "").strip()
    return Path(override) if override else Path(tempfile.gettempdir()) / LOCK_FILE_NAME


def log_path() -> Path:
    return out_dir(FORMAL_WRITE_SUBDIR) / LOG_FILE_NAME


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _append_log(entry: dict[str, Any], *, path: Optional[Path] = None) -> Path:
    target = Path(path) if path is not None else log_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(entry, ensure_ascii=False) + "\n")
    return target


def _require_actor(actor: str, label: str = "actor") -> str:
    value = str(actor or "").strip()
    if value == "":
        raise FormalWriteError("actor-required", f"正式写必须登记{label}（责任人）")
    return value


def begin_formal_write(
    actor: str,
    action: str,
    *,
    detail: Optional[dict[str, Any]] = None,
    lock_path: Optional[str | Path] = None,
) -> dict[str, Any]:
    """启用并获取单写锁；返回 token，调用方结束后必须 ``end_formal_write``。"""
    if not formal_write_enabled():
        raise FormalWriteError(
            "formal-write-disabled",
            f"正式写在未启用状态下被拒绝；需显式设置 {WRITE_TOOLS_ENV}=1",
        )
    who = _require_actor(actor)
    verb = str(action or "").strip()
    if verb == "":
        raise FormalWriteError("action-required", "正式写必须说明 action")

    lock = Path(lock_path) if lock_path is not None else default_lock_path()
    lock.parent.mkdir(parents=True, exist_ok=True)
    try:
        fd = os.open(str(lock), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError:
        raise FormalWriteError(
            "formal-write-busy",
            f"另一个正式写批次正在进行（锁：{lock.name}）；禁止并发写",
        )
    else:
        try:
            os.write(fd, json.dumps({"actor": who, "action": verb, "at": _now()}).encode("utf-8"))
        finally:
            os.close(fd)

    return {
        "lock": str(lock),
        "actor": who,
        "action": verb,
        "started_at": _now(),
        "detail": dict(detail or {}),
    }


def end_formal_write(
    token: dict[str, Any],
    *,
    ok: bool = True,
    error: Optional[str] = None,
    outputs: Optional[list[dict[str, Any]]] = None,
    log_path_override: Optional[str | Path] = None,
) -> None:
    """释放单写锁并追加批次日志。日志不含金额。"""
    try:
        entry = {
            "schema": "auditpine.formal-write@1",
            "kind": "batch",
            "action": token.get("action", ""),
            "actor": token.get("actor", ""),
            "started_at": token.get("started_at", ""),
            "finished_at": _now(),
            "ok": bool(ok),
            "error": error or "",
            "detail": token.get("detail", {}),
            "outputs": outputs or [],
        }
        _append_log(entry, path=Path(log_path_override) if log_path_override else None)
    finally:
        lock = token.get("lock")
        if lock:
            try:
                os.unlink(str(lock))
            except FileNotFoundError:
                pass


def confirm_adjust_or_not(
    *,
    adjust_no: str,
    order: int,
    actor: str,
    approved_by: str,
    evidence_reference: str,
    entries: list[dict[str, Any]],
    log_path_override: Optional[str | Path] = None,
) -> dict[str, Any]:
    """把调整分录标记为“采用”（AdjustOrNot=True）并留痕。

    D5 裁决允许同人批准；但批准人、证据引用、条目指纹必须齐备。
    未启用正式写时一律拒绝，避免绕过门禁把建议调整当成审定数。
    """
    if not formal_write_enabled():
        raise FormalWriteError(
            "formal-write-disabled",
            f"未启用正式写，禁止把调整置为采用；需显式设置 {WRITE_TOOLS_ENV}=1",
        )
    who = _require_actor(actor, "编制人")
    approver = _require_actor(approved_by, "批准人")
    evidence = str(evidence_reference or "").strip()
    if evidence == "":
        raise FormalWriteError("evidence-required", "AdjustOrNot=True 必须登记证据引用")
    if APPROVAL_SEPARATION_REQUIRED and approver == who:
        raise FormalWriteError("same-person-approval", "批准人不得与编制人相同")
    rows = list(entries or [])
    if not rows:
        raise FormalWriteError("entries-required", "至少需要一条调整分录")

    fingerprint = hashlib.sha256(
        json.dumps(
            [{"code": r.get("code", ""), "debit": r.get("debit", 0), "credit": r.get("credit", 0)}
             for r in rows],
            ensure_ascii=False,
            sort_keys=True,
        ).encode("utf-8")
    ).hexdigest()

    entry = {
        "schema": "auditpine.adjust-or-not@1",
        "kind": "adjust-or-not",
        "adjust_no": str(adjust_no or ""),
        "order": int(order or 0),
        "actor": who,
        "approved_by": approver,
        "evidence_reference": evidence,
        "entry_count": len(rows),
        "entries_sha256": fingerprint,
        "recorded_at": _now(),
        "approval_separation_required": APPROVAL_SEPARATION_REQUIRED,
    }
    _append_log(entry, path=Path(log_path_override) if log_path_override else None)
    return entry
