# -*- coding: utf-8 -*-
"""调整分录的人工修改覆盖层（不改账套，只写本地状态）。

背景
----
「调整与审定」原先只能对整组选"确认/驳回"，审计经理若认为调整建议本身有误
（科目选错、金额录错、说明不对），无法直接改分录，只能改账套——而账套是只读的。

本模块提供**覆盖层（overlay）**：

* 原始调整分录仍来自账套/底稿库（``ledger.adjustments``）；
* 人工修改按 ``(调整组号, 分录行号)`` 记录在 ``输出/调整确认/<指纹>/adjustment_edits.json``；
* 所有下游（确认单、影响测算、审定试算平衡表、审计报告、底稿审定表）都通过
  :func:`effective_adjustments` 取数，因此**改完一处，所有视图同步变化**；
* 账套文件全程只读（硬约束），原始值可随时"恢复"。

一致性
------
* 优化锁：``revision`` 为覆盖层内容的哈希，提交时须带 ``base_revision``；
* 每次保存追加 ``adjustment_edits_log.jsonl``，保留改前/改后，便于复核与追责。
"""

from __future__ import annotations

import hashlib
import json
import os
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

import pandas as pd

from workbench.engine.adjustments import normalize_adjustments
from workbench.engine.workpaper_editor import account_fingerprint
from workbench.paths import out_dir

__all__ = [
    "AdjustmentOverlayError",
    "AdjustmentOverlayConflict",
    "overlay_path",
    "load_overlay",
    "overlay_revision",
    "save_overlay",
    "clear_overlay",
    "apply_overlay",
    "effective_adjustments",
    "edit_deltas",
    "edit_state",
]

ROOT = Path(os.environ.get("QS_ADJUSTMENT_ROOT") or str(out_dir("调整确认")))
FILE_NAME = "adjustment_edits.json"
LOG_NAME = "adjustment_edits_log.jsonl"

#: 允许人工修改的字段（其余字段一律沿用账套原值）
EDITABLE_FIELDS = ("code", "name", "debit", "credit", "reason")


class AdjustmentOverlayError(ValueError):
    """覆盖层参数错误（HTTP 400）。"""


class AdjustmentOverlayConflict(RuntimeError):
    """覆盖层乐观锁冲突（HTTP 409）。"""

    def __init__(self, message: str, current_revision: str, submitted_revision: str) -> None:
        super().__init__(message)
        self.current_revision = current_revision
        self.submitted_revision = submitted_revision


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _key(adjust_no: Any, order: Any) -> str:
    return f"{str(adjust_no).strip()}|{int(float(order or 0))}"


def overlay_path(ledger: Any, root: Optional[str | Path] = None) -> Path:
    base = Path(root) if root is not None else ROOT
    return base / account_fingerprint(getattr(ledger, "source", "") or "") / FILE_NAME


def _empty() -> dict[str, Any]:
    return {"entries": {}, "created": {}, "revision": "", "updated_at": ""}


def load_overlay(ledger: Any, root: Optional[str | Path] = None) -> dict[str, Any]:
    """读取覆盖层；不存在/损坏时返回空覆盖层（不抛错）。"""
    path = overlay_path(ledger, root)
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(payload, dict):
            payload.setdefault("entries", {})
            payload.setdefault("created", {})
            payload.setdefault("revision", "")
            payload.setdefault("updated_at", "")
            return payload
    except (OSError, ValueError):
        pass
    return _empty()


def _revision(entries: dict[str, Any]) -> str:
    body = json.dumps(entries, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(body.encode("utf-8")).hexdigest()


def overlay_revision(ledger: Any, root: Optional[str | Path] = None) -> str:
    return str(load_overlay(ledger, root).get("revision") or "")


def _account_names(ledger: Any) -> dict[str, str]:
    accounts = getattr(ledger, "accounts", None)
    if not isinstance(accounts, pd.DataFrame) or accounts.empty:
        return {}
    out: dict[str, str] = {}
    for rec in accounts.to_dict("records"):
        code = str(rec.get("AccountCode") or "").strip()
        if code:
            out[code] = str(rec.get("AccountName") or "").strip()
    return out


_REPORT_ITEM_CACHE: dict[str, dict[str, str]] = {}


def _ledger_system(ledger: Any) -> str:
    """账套所属会计制度（仅用于取报表模板；识别失败返回空串）。"""
    accounts = getattr(ledger, "accounts", None)
    if not isinstance(accounts, pd.DataFrame) or accounts.empty or "AccountCode" not in accounts:
        return ""
    try:
        from workbench.accounting_standard import detect_system_from_codes

        return detect_system_from_codes(accounts["AccountCode"].tolist())
    except Exception:  # noqa: BLE001 - 制度识别失败不阻塞保存/展示
        return ""


def _report_item_map(system: str) -> dict[str, str]:
    """「科目前缀 → 报表项目名」映射（按制度模板，进程内缓存）。"""
    if not system:
        return {}
    if system in _REPORT_ITEM_CACHE:
        return _REPORT_ITEM_CACHE[system]
    mapping: dict[str, str] = {}
    try:
        from workbench.engine.financial_statements import load_statement_template

        template = load_statement_template(system=system)
        for sheet_key in ("balance_sheet", "income_statement"):
            rows = (template.get(sheet_key) or {}).get("rows") or []
            for row in rows:
                if not isinstance(row, dict) or row.get("kind") != "item":
                    continue
                name = str(row.get("name") or row.get("key") or "").strip()
                if not name:
                    continue
                for pair in row.get("accounts") or []:
                    code = str(pair[0] if isinstance(pair, (list, tuple)) else pair).strip()
                    if code:
                        mapping.setdefault(code, name)
    except Exception:  # noqa: BLE001 - 模板不可用时不阻塞（由调用方决定是否报错）
        mapping = {}
    _REPORT_ITEM_CACHE[system] = mapping
    return mapping


def _derive_report_item(code: Any, mapping: dict[str, str]) -> str:
    """按最长科目前缀匹配报表项目名；匹配不到返回空串。"""
    text = str(code or "").strip()
    if not text or not mapping:
        return ""
    for cut in range(len(text), 0, -1):
        name = mapping.get(text[:cut])
        if name:
            return name
    return ""


def _validate_entry(entry: dict[str, Any], names: dict[str, str]) -> dict[str, Any]:
    code = str(entry.get("code") or "").strip()
    if not code:
        raise AdjustmentOverlayError("科目代码不能为空")
    if names and code not in names:
        raise AdjustmentOverlayError(f"科目代码不存在：{code}")
    try:
        debit = round(float(entry.get("debit") or 0), 2)
        credit = round(float(entry.get("credit") or 0), 2)
    except (TypeError, ValueError):
        raise AdjustmentOverlayError("借方/贷方必须是数字") from None
    if debit < 0 or credit < 0:
        raise AdjustmentOverlayError("借方/贷方不能为负数（红字请反向做分录）")
    if debit > 0 and credit > 0:
        raise AdjustmentOverlayError("同一分录行不能同时有借方和贷方金额")
    name = str(entry.get("name") or "").strip() or names.get(code, "")
    return {
        "code": code,
        "name": name,
        "debit": debit,
        "credit": credit,
        "reason": str(entry.get("reason") or "").strip(),
    }


def _check_created_balance(created: dict[str, Any]) -> None:
    """新增调整按 AdjustNo 分组校验借贷平衡。"""
    groups: dict[str, list[float]] = {}
    for rec in created.values():
        bucket = groups.setdefault(str(rec.get("adjust_no") or ""), [0.0, 0.0])
        bucket[0] += float(rec.get("debit") or 0.0)
        bucket[1] += float(rec.get("credit") or 0.0)
    for adjust_no, (debit, credit) in groups.items():
        if abs(debit - credit) > 0.005:
            raise AdjustmentOverlayError(
                f"新增调整借贷不平：{adjust_no}（借 {debit:,.2f} / 贷 {credit:,.2f}）")


def _created_frame(ledger: Any, root: Optional[str | Path] = None) -> Optional[pd.DataFrame]:
    """把覆盖层中的新增调整转成与账套调整同列的 DataFrame。

    ``report_item`` 缺省时按账套所属制度的报表模板从科目编码推导——否则新增行
    在 ``edit_deltas`` 里会因缺报表项目被静默跳过，造成确认单/审定 TB 与底稿
    科目审定表口径不一致。
    """
    created = load_overlay(ledger, root).get("created") or {}
    if not created:
        return None
    mapping = _report_item_map(_ledger_system(ledger))
    records: list[dict[str, Any]] = []
    for rec in sorted(created.values(), key=lambda item: (
            str(item.get("adjust_no") or ""), int(item.get("order") or 0))):
        records.append({
            "AdjustNo": str(rec.get("adjust_no") or ""),
            "OrderNumber": int(rec.get("order") or 0),
            "AdjustType": 0,
            "AdjustPeriod": int(rec.get("period") or 12),
            "AdjustReason": str(rec.get("reason") or "人工新增调整"),
            "ReportItemName": (str(rec.get("report_item") or "").strip()
                               or _derive_report_item(rec.get("code"), mapping)),
            "KMCode": str(rec.get("code") or ""),
            "KM1": str(rec.get("name") or ""),
            "KM2": "",
            "JF": float(rec.get("debit") or 0.0),
            "DF": float(rec.get("credit") or 0.0),
            "AdjustOrNot": True,
            "AdjustOrNotReason": "人工新增（覆盖层）",
        })
    return normalize_adjustments(records)


def save_overlay(
    ledger: Any,
    body: dict[str, Any],
    *,
    root: Optional[str | Path] = None,
) -> dict[str, Any]:
    """保存人工修改的分录（乐观锁 + 追加日志）。

    ``body``::

        {"base_revision": "", "actor": "张三",
         "entries": [{"adjust_no": "AJE-01", "order": 1,
                      "code": "1123", "name": "预付账款",
                      "debit": 4000, "credit": 0, "reason": "重分类"}]}
    """
    if not isinstance(body, dict):
        raise AdjustmentOverlayError("请求体必须是 JSON 对象")
    if "base_revision" not in body:
        raise AdjustmentOverlayError("缺少 base_revision（首次提交传空串）")
    base_revision = body.get("base_revision")
    if not isinstance(base_revision, str):
        raise AdjustmentOverlayError("base_revision 必须是字符串")
    entries_in = body.get("entries")
    if not isinstance(entries_in, list) or not entries_in:
        raise AdjustmentOverlayError("entries 必须是非空数组")

    frame = normalize_adjustments(getattr(ledger, "adjustments", None))
    valid: set[str] = set()
    if frame is not None and len(frame):
        for rec in frame.to_dict("records"):
            valid.add(_key(rec.get("AdjustNo"), rec.get("OrderNumber")))
    create = bool(body.get("create"))
    if not valid and not create:
        raise AdjustmentOverlayError("该账套没有调整分录；新增请传 create=true")

    names = _account_names(ledger)
    state = load_overlay(ledger, root)
    current_revision = str(state.get("revision") or "")
    if base_revision != current_revision:
        raise AdjustmentOverlayConflict("调整分录已被他人修改，请刷新后重试",
                                        current_revision, base_revision)

    entries = dict(state.get("entries") or {})
    created = dict(state.get("created") or {})
    mapping: dict[str, str] = {}
    if create and any(isinstance(raw, dict) and not str(raw.get("report_item") or "").strip()
                      for raw in entries_in):
        # 只有新增行缺报表项目时才加载模板；显式传值时零开销。
        mapping = _report_item_map(_ledger_system(ledger))
    log_rows: list[dict[str, Any]] = []
    for raw in entries_in:
        if not isinstance(raw, dict):
            raise AdjustmentOverlayError("entries 每项必须是对象")
        key = _key(raw.get("adjust_no"), raw.get("order"))
        cleaned = _validate_entry(raw, names)
        if key in valid:
            log_rows.append({"key": key, "before": entries.get(key), "after": cleaned})
            entries[key] = cleaned
        elif create:
            adjust_no = str(raw.get("adjust_no") or "").strip()
            order = int(float(raw.get("order") or 0))
            if not adjust_no or order <= 0:
                raise AdjustmentOverlayError("新增调整必须提供 adjust_no 和正整数 order")
            report_item = str(raw.get("report_item") or "").strip()
            if not report_item:
                report_item = _derive_report_item(raw.get("code"), mapping)
                if not report_item:
                    raise AdjustmentOverlayError(
                        f"新增调整 {adjust_no} 缺少报表项目，且科目 {raw.get('code')} "
                        "无法按制度模板映射；请显式传 report_item")
            record = {
                **cleaned,
                "adjust_no": adjust_no,
                "order": order,
                "period": int(float(raw.get("period") or 12)),
                "report_item": report_item,
            }
            log_rows.append({"key": key, "before": created.get(key), "after": record})
            created[key] = record
        else:
            raise AdjustmentOverlayError(f"未知调整分录：{key}")

    if created:
        _check_created_balance(created)

    revision = _revision({"entries": entries, "created": created} if created else entries)
    payload = {"entries": entries, "created": created, "revision": revision, "updated_at": _now()}
    path = overlay_path(ledger, root)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(".json.tmp")
    temp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    temp.replace(path)

    with (path.parent / LOG_NAME).open("a", encoding="utf-8") as handle:
        handle.write(json.dumps({
            "at": payload["updated_at"],
            "revision": revision,
            "actor": str(body.get("actor") or "").strip(),
            "changes": log_rows,
        }, ensure_ascii=False) + "\n")

    return payload


def clear_overlay(ledger: Any, *, root: Optional[str | Path] = None,
                  actor: str = "") -> dict[str, Any]:
    """清空覆盖层：所有分录恢复为账套原值。"""
    state = load_overlay(ledger, root)
    if not state.get("entries") and not state.get("created"):
        return state
    payload = {"entries": {}, "created": {}, "revision": _revision({}), "updated_at": _now()}
    path = overlay_path(ledger, root)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    with (path.parent / LOG_NAME).open("a", encoding="utf-8") as handle:
        handle.write(json.dumps({
            "at": payload["updated_at"], "revision": payload["revision"],
            "actor": actor, "cleared": True,
        }, ensure_ascii=False) + "\n")
    return payload


def apply_overlay(frame: pd.DataFrame, overlay: dict[str, Any]) -> pd.DataFrame:
    """把覆盖层套到调整分录 DataFrame 上，返回**新表**（不改入参）。"""
    entries = (overlay or {}).get("entries") or {}
    if frame is None or not isinstance(frame, pd.DataFrame) or frame.empty or not entries:
        return frame
    out = frame.copy()
    for index, rec in out.iterrows():
        key = _key(rec.get("AdjustNo"), rec.get("OrderNumber"))
        edit = entries.get(key)
        if not edit:
            continue
        if "KMCode" in out.columns:
            out.at[index, "KMCode"] = edit.get("code", rec.get("KMCode"))
        if "KM1" in out.columns:
            out.at[index, "KM1"] = edit.get("name", rec.get("KM1"))
        if "JF" in out.columns:
            out.at[index, "JF"] = float(edit.get("debit") or 0.0)
        if "DF" in out.columns:
            out.at[index, "DF"] = float(edit.get("credit") or 0.0)
        if "AdjustReason" in out.columns:
            out.at[index, "AdjustReason"] = edit.get("reason", rec.get("AdjustReason"))
    return out


def effective_adjustments(ledger: Any, *, root: Optional[str | Path] = None) -> pd.DataFrame:
    """下游统一切入口：账套原值 + 人工修改 + 人工新增覆盖层。"""
    frame = normalize_adjustments(getattr(ledger, "adjustments", None))
    created = _created_frame(ledger, root)
    if created is not None and len(created):
        frame = pd.concat([frame, created], ignore_index=True)
    return apply_overlay(frame, load_overlay(ledger, root))


def _as_float(value: Any) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return 0.0
    return number if number == number else 0.0  # 过滤 NaN


def edit_deltas(ledger: Any, *, root: Optional[str | Path] = None) -> dict[str, dict[str, float]]:
    """人工修改造成的**报表项目级**增量：``{报表项目: {"jf": Δ借, "df": Δ贷}}``。

    用途：底稿「科目审定表」取自底稿库 ``TrialBalance``（账套只读，不能回写），
    需要把人工改单的增量叠加到对应报表项目及其小计行上，否则底稿页与
    「调整与审定」口径脱节。仅统计被人工改过的分录，未改动时返回空字典。
    """
    state = load_overlay(ledger, root)
    if not state.get("entries") and not state.get("created"):
        return {}
    out: dict[str, dict[str, float]] = {}
    original = normalize_adjustments(getattr(ledger, "adjustments", None))
    if original is not None and isinstance(original, pd.DataFrame) and not original.empty:
        effective = apply_overlay(original, state)
        for position in range(len(original)):
            before = original.iloc[position]
            after = effective.iloc[position]
            key = _key(before.get("AdjustNo"), before.get("OrderNumber"))
            if key not in (state.get("entries") or {}):
                continue
            jf = round(_as_float(after.get("JF")) - _as_float(before.get("JF")), 2)
            df = round(_as_float(after.get("DF")) - _as_float(before.get("DF")), 2)
            if abs(jf) < 1e-9 and abs(df) < 1e-9:
                continue
            item = str(after.get("ReportItemName") or before.get("ReportItemName") or "").strip()
            if not item:
                continue
            bucket = out.setdefault(item, {"jf": 0.0, "df": 0.0})
            bucket["jf"] = round(bucket["jf"] + jf, 2)
            bucket["df"] = round(bucket["df"] + df, 2)

    created = _created_frame(ledger, root)
    if created is not None and len(created):
        for rec in created.to_dict("records"):
            item = str(rec.get("ReportItemName") or "").strip()
            if not item:
                continue
            jf = _as_float(rec.get("JF"))
            df = _as_float(rec.get("DF"))
            if abs(jf) < 1e-9 and abs(df) < 1e-9:
                continue
            bucket = out.setdefault(item, {"jf": 0.0, "df": 0.0})
            bucket["jf"] = round(bucket["jf"] + jf, 2)
            bucket["df"] = round(bucket["df"] + df, 2)
    return out


def edit_state(ledger: Any, *, root: Optional[str | Path] = None) -> dict[str, Any]:
    """覆盖层摘要（供界面显示"已改 N 行"与 revisions）。"""
    state = load_overlay(ledger, root)
    entries = state.get("entries") or {}
    created = state.get("created") or {}
    return {
        "edited_rows": len(entries) + len(created),
        "created_rows": len(created),
        "revision": str(state.get("revision") or ""),
        "updated_at": str(state.get("updated_at") or ""),
    }
