# -*- coding: utf-8 -*-
"""M-COMM：调整事项确认 + 审定试算平衡表。

设计约束
--------
* **不改账套**：确认状态与回执只写 ``输出/调整确认/<账套指纹>/``；
* **门禁三道**：制度已识别（勾稽成立）→ 全部调整组已确认 → 调整后 TB 平衡；
* **不代做决定**：系统只列出分组与金额，``confirmed`` 必须由审计师逐组提交；
* **可追溯**：每次确认/驳回都追加 ``confirm_log.jsonl``，并带 ``revision`` 乐观锁。
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

import pandas as pd

from workbench.accounting_standard import detect_system
from workbench.adjustment_overlay import (
    AdjustmentOverlayConflict,
    effective_adjustments,
    edit_state,
    save_overlay,
)
from workbench.engine.adjustments import build_adjustment_impact, normalize_adjustments
from workbench.engine.workpaper_editor import account_fingerprint
from workbench.paths import out_dir

__all__ = [
    "ConfirmationError",
    "ConfirmationConflictError",
    "build_confirmation",
    "save_confirmation",
    "save_adjustment_entries",
    "restore_adjustment_entries",
    "build_audited_tb",
]

ROOT = out_dir("调整确认")

VALID_DECISIONS = ("pending", "confirmed", "rejected")


class ConfirmationError(ValueError):
    """确认单参数/状态错误（HTTP 400）。"""


class ConfirmationConflictError(RuntimeError):
    """乐观锁冲突（HTTP 409）。"""

    def __init__(self, message: str, current_revision: str, submitted_revision: str) -> None:
        super().__init__(message)
        self.current_revision = current_revision
        self.submitted_revision = submitted_revision


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _fingerprint(ledger: Any) -> str:
    return account_fingerprint(getattr(ledger, "source", "") or "")


def _store_dir(ledger: Any, root: Optional[str | Path] = None) -> Path:
    base = Path(root) if root is not None else ROOT
    return base / _fingerprint(ledger)


def _groups(frame: pd.DataFrame, edited_keys: Optional[set[str]] = None) -> list[dict[str, Any]]:
    if frame is None or len(frame) == 0 or "AdjustNo" not in getattr(frame, "columns", []):
        return []
    edited_keys = edited_keys or set()
    out: list[dict[str, Any]] = []
    for adjust_no, part in frame.groupby("AdjustNo", sort=True):
        entries = []
        debit = credit = 0.0
        for row in part.to_dict("records"):
            jf = float(row.get("JF") or 0.0)
            df = float(row.get("DF") or 0.0)
            red_flag = bool(row.get("AdjustOrNot"))
            debit += jf
            credit += df
            key = f"{str(adjust_no).strip()}|{int(float(row.get('OrderNumber') or 0))}"
            entries.append({
                "adjust_no": str(adjust_no),
                "order": int(float(row.get("OrderNumber") or 0)),
                "period": int(float(row.get("AdjustPeriod") or 0)),
                "type": int(float(row.get("AdjustType") or 0)),
                "code": str(row.get("KMCode") or row.get("AccountCode")
                            or row.get("ItemCode") or ""),
                "name": str(row.get("KM1") or ""),
                "debit": round(jf, 2),
                "credit": round(df, 2),
                "reason": str(row.get("AdjustReason") or "").strip(),
                "accepted": red_flag,
                "edited": key in edited_keys,
            })
        entries.sort(key=lambda item: item["order"])
        out.append({
            "adjust_no": str(adjust_no),
            "entries": entries,
            "debit": round(debit, 2),
            "credit": round(credit, 2),
            "balanced": abs(debit - credit) <= 0.01,
            "accepted_rows": sum(1 for item in entries if item["accepted"]),
            "edited_rows": sum(1 for item in entries if item["edited"]),
            "rows": len(entries),
        })
    return out


def _load_state(path: Path) -> dict[str, Any]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(payload, dict):
            payload.setdefault("groups", {})
            payload.setdefault("revision", "")
            return payload
    except (OSError, ValueError):
        pass
    return {"groups": {}, "revision": "", "updated_at": ""}


def _revision(groups: dict[str, Any]) -> str:
    body = json.dumps(groups, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(body.encode("utf-8")).hexdigest()


def build_confirmation(ledger: Any, *, root: Optional[str | Path] = None) -> dict[str, Any]:
    """构建调整事项确认单：分组 + 已确认状态 + 门禁（分录取**人工修改后**的口径）。"""
    from workbench.adjustment_overlay import load_overlay

    frame = effective_adjustments(ledger, root=root)
    overlay = load_overlay(ledger, root)
    edited_keys = set((overlay.get("entries") or {}).keys())
    groups = _groups(frame, edited_keys)
    state = _load_state(_store_dir(ledger, root) / "confirmations.json")
    decisions = state.get("groups") or {}

    total_debit = sum(group["debit"] for group in groups)
    total_credit = sum(group["credit"] for group in groups)
    for group in groups:
        record = decisions.get(group["adjust_no"]) or {}
        group["decision"] = str(record.get("decision") or "pending")
        group["by"] = str(record.get("by") or "")
        group["at"] = str(record.get("at") or "")
        group["note"] = str(record.get("note") or "")
        if group["decision"] not in VALID_DECISIONS:
            group["decision"] = "pending"

    confirmed = sum(1 for group in groups if group["decision"] == "confirmed")
    rejected = sum(1 for group in groups if group["decision"] == "rejected")
    pending = len(groups) - confirmed - rejected
    unbalanced = [group["adjust_no"] for group in groups if not group["balanced"]]

    gate_ready = bool(groups) and pending == 0 and rejected == 0 and not unbalanced
    if not groups:
        gate_reason = "尚无调整分录"
    elif unbalanced:
        gate_reason = f"有 {len(unbalanced)} 组分录不平（{'、'.join(unbalanced[:5])}）"
    elif pending or rejected:
        gate_reason = f"待确认 {pending} 组，驳回 {rejected} 组"
    else:
        gate_reason = ""

    return {
        "kind": "adjustment_confirmation",
        "source": getattr(ledger, "source", "") or "",
        "groups": groups,
        "total_groups": len(groups),
        "total_rows": sum(group["rows"] for group in groups),
        "total_debit": round(total_debit, 2),
        "total_credit": round(total_credit, 2),
        "balanced": abs(total_debit - total_credit) <= 0.01,
        "edited_rows": sum(group["edited_rows"] for group in groups),
        "edits": edit_state(ledger, root=root),
        "unbalanced_groups": unbalanced,
        "confirmed": confirmed,
        "rejected": rejected,
        "pending": pending,
        "revision": str(state.get("revision") or ""),
        "updated_at": str(state.get("updated_at") or ""),
        "gate": {
            "ready": gate_ready,
            "reason": gate_reason,
        },
        "note": "确认与分录修改均只写 输出/调整确认/，不回写账套；"
                "改分录后影响测算、审定试算平衡表、审计报告与底稿审定表同步重算。",
    }


def save_confirmation(
    ledger: Any,
    body: dict[str, Any],
    *,
    root: Optional[str | Path] = None,
) -> dict[str, Any]:
    """保存逐组确认/驳回（乐观锁 + 追加日志）。"""
    if not isinstance(body, dict):
        raise ConfirmationError("请求体必须是 JSON 对象")
    if "base_revision" not in body:
        raise ConfirmationError("缺少 base_revision（首次提交传空串）")
    base_revision = body.get("base_revision")
    if not isinstance(base_revision, str):
        raise ConfirmationError("base_revision 必须是字符串")
    decisions = body.get("decisions")
    if not isinstance(decisions, list) or not decisions:
        raise ConfirmationError("decisions 必须是非空数组")

    frame = effective_adjustments(ledger, root=root)
    known = {group["adjust_no"] for group in _groups(frame)}
    store = _store_dir(ledger, root)
    state = _load_state(store / "confirmations.json")
    current_revision = str(state.get("revision") or "")
    if base_revision != current_revision:
        raise ConfirmationConflictError(
            "确认单已被更新，请刷新后重试", current_revision, base_revision)

    groups = dict(state.get("groups") or {})
    for item in decisions:
        if not isinstance(item, dict):
            raise ConfirmationError("decisions 每项必须是对象")
        adjust_no = str(item.get("adjust_no") or "").strip()
        decision = str(item.get("decision") or "").strip()
        by = str(item.get("by") or "").strip()
        note = str(item.get("note") or "").strip()
        if adjust_no not in known:
            raise ConfirmationError(f"未知调整组：{adjust_no}")
        if decision not in VALID_DECISIONS:
            raise ConfirmationError(f"decision 非法：{decision}")
        if decision != "pending" and not by:
            raise ConfirmationError(f"调整组 {adjust_no} 必须填写确认人")
        groups[adjust_no] = {
            "decision": decision, "by": by, "note": note, "at": _now(),
        }

    revision = _revision(groups)
    payload = {"groups": groups, "revision": revision, "updated_at": _now()}
    store.mkdir(parents=True, exist_ok=True)
    temp = store / "confirmations.json.tmp"
    temp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    temp.replace(store / "confirmations.json")

    with (store / "confirm_log.jsonl").open("a", encoding="utf-8") as handle:
        handle.write(json.dumps({
            "at": payload["updated_at"],
            "revision": revision,
            "decisions": decisions,
        }, ensure_ascii=False) + "\n")

    return build_confirmation(ledger, root=root)


def save_adjustment_entries(
    ledger: Any,
    body: dict[str, Any],
    *,
    root: Optional[str | Path] = None,
) -> dict[str, Any]:
    """保存审计经理对分录的人工修改，并返回**重算后的确认单**。

    修改后所有下游（影响测算 / 审定 TB / 报表 / 报告 / 底稿审定表）
    都会通过 :func:`effective_adjustments` 自动取到新值。
    """
    try:
        save_overlay(ledger, body, root=root)
    except AdjustmentOverlayConflict as exc:
        raise ConfirmationConflictError(
            str(exc), exc.current_revision, exc.submitted_revision) from None
    return build_confirmation(ledger, root=root)


def restore_adjustment_entries(
    ledger: Any,
    *,
    root: Optional[str | Path] = None,
    actor: str = "",
) -> dict[str, Any]:
    """撤销全部人工修改，恢复账套原始分录。"""
    from workbench.adjustment_overlay import clear_overlay

    clear_overlay(ledger, root=root, actor=actor)
    return build_confirmation(ledger, root=root)


def build_audited_tb(ledger: Any, *, root: Optional[str | Path] = None) -> dict[str, Any]:
    """审定试算平衡表（门禁：制度勾稽成立 + 全部确认 + 调整后 TB 平衡）。

    调整分录取**人工修改后**的口径：审计经理改完分录，
    影响测算 / 审定 TB / 报表关键行会一起重算。
    """
    detection = detect_system(ledger)
    confirmation = build_confirmation(ledger, root=root)
    impact = build_adjustment_impact(ledger, effective_adjustments(ledger, root=root))

    after = impact["试算平衡"]["调整后"]
    reasons: list[str] = []
    if detection.get("decided_by") != "勾稽":
        reasons.append(
            f"会计制度《{detection.get('system')}》按打分推定（勾稽未成立），需人工确认制度")
    if confirmation["pending"]:
        reasons.append(f"仍有 {confirmation['pending']} 组调整未确认")
    if confirmation["rejected"]:
        reasons.append(f"有 {confirmation['rejected']} 组调整被驳回")
    if confirmation.get("unbalanced_groups"):
        groups = "、".join(confirmation["unbalanced_groups"][:5])
        reasons.append(f"有 {len(confirmation['unbalanced_groups'])} 组调整分录不平（{groups}）")
    if not after.get("balanced"):
        reasons.append(
            f"调整后试算不平衡：期初差 {after.get('期初差')}、期末差 {after.get('期末差')}")

    return {
        "kind": "audited_trial_balance",
        "system": detection.get("system"),
        "decided_by": detection.get("decided_by"),
        "edited_rows": confirmation.get("edited_rows", 0),
        "edits": confirmation.get("edits") or {},
        "gate": {
            "ready": not reasons,
            "reasons": reasons,
        },
        "confirmation": confirmation,
        "adjustment": {
            "调整行数": impact["调整行数"],
            "已采用行数": impact["已采用行数"],
            "自动结转行数": impact["自动结转行数"],
            "借方合计": impact["借方合计"],
            "贷方合计": impact["贷方合计"],
            "未编平": impact["未编平"],
            "科目影响": impact["科目影响"].to_dict("records"),
            "试算平衡": impact["试算平衡"],
            "报表": impact["报表"],
        },
        "note": "审定表只在门禁通过后可用于出具报告；未通过时如实列出原因，不隐藏差额。",
    }
