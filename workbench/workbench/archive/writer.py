# -*- coding: utf-8 -*-
"""L1 项目归档：把一次审计的账套、调整、审定表与结论写成标准化 JSON。

设计约束
--------
* **旁路只读**：不修改账套、不改既有导出，仅新增一个归档目录；
* **可复现**：同一账套重复归档，除时间戳外内容一致；
* **可校验**：每个文件写出前先过 :mod:`workbench.archive.validate`；
* **金额单位统一为元**，日期统一 ``YYYY-MM-DD``。
"""

from __future__ import annotations

import json
import math
import re
from datetime import date, datetime
from pathlib import Path
from typing import Any, Iterable, Optional

from workbench.archive.schema import SCHEMA_VERSION
from workbench.archive.validate import assert_valid
from workbench.engine.workpaper_editor import account_fingerprint

__all__ = ["build_bundle", "write_archive", "archive_dir"]

GENERATOR = f"wq-archive/{SCHEMA_VERSION}"

#: 调整类型编码 → 中文（与 ``workbench.engine.adjustments`` 口径一致）。
_ADJUST_TYPE = {0: "审计调整", 1: "重分类调整", 2: "损益结转"}


# --------------------------------------------------------------------------- #
# 取数小工具
# --------------------------------------------------------------------------- #
def _num(value: Any) -> float:
    """安全转 float：None / NaN / 非数值一律按 0 处理。"""
    if value is None or isinstance(value, bool):
        return 0.0
    try:
        number = float(value)
    except (TypeError, ValueError):
        return 0.0
    return 0.0 if math.isnan(number) or math.isinf(number) else number


def _text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, float) and math.isnan(value):
        return ""
    return str(value).strip()


def _pick(row: dict[str, Any], names: Iterable[str]) -> Any:
    """按候选列名取第一个非空值（兼容 eCPA 不同导出列名）。"""
    for name in names:
        if name in row and _text(row[name]):
            return row[name]
    return None


def _date_text(value: Any) -> str:
    if isinstance(value, (datetime, date)):
        return value.strftime("%Y-%m-%d")
    text = _text(value)
    if not text or text.lower() in ("nat", "nan", "none"):
        return ""
    # /Date(1700000000000)/ 形式（eCPA 原始 JSON）兜底解析
    match = re.fullmatch(r"/Date\((-?\d+)\)/", text)
    if match:
        try:
            stamp = int(match.group(1)) / 1000.0
            return datetime.fromtimestamp(stamp).strftime("%Y-%m-%d")
        except (OSError, ValueError, OverflowError):
            return ""
    return text[:10]


def _split(amount: Any, direction: str) -> tuple[float, float]:
    """按余额方向拆成 (借方, 贷方) 两列，均取绝对值。

    eCPA 的余额按科目方向存正数（贷方余额也是正数），因此方向只能来自
    ``Direction`` 字段（值为「借方」/「贷方」），不能靠金额符号判断。
    """
    value = abs(_num(amount))
    if not value:
        return 0.0, 0.0
    return (0.0, value) if direction == "贷" else (value, 0.0)


def _direction(raw: dict[str, Any]) -> str:
    text = _text(_pick(raw, ("Direction", "方向")))
    return "贷" if "贷" in text else "借"


def _flag(value: Any) -> bool:
    """把 eCPA 常见的 0/1、"0"/"1"、Y/N 归一为布尔。"""
    if isinstance(value, bool):
        return value
    text = _text(value).lower()
    return text in ("1", "true", "y", "yes", "是")


def _safe_name(text: str, limit: int = 40) -> str:
    cleaned = re.sub(r"[\\/:*?\"<>|\s]+", "_", _text(text))
    return (cleaned or "未命名")[:limit]


def _rows(frame: Any) -> list[dict[str, Any]]:
    if frame is None or not hasattr(frame, "to_dict"):
        return []
    try:
        return [dict(row) for row in frame.to_dict(orient="records")]
    except (TypeError, ValueError):
        return []


# --------------------------------------------------------------------------- #
# 各 Schema 的载荷
# --------------------------------------------------------------------------- #
def _trial_balance(ledger: Any, year: str) -> dict[str, Any]:
    rows: list[dict[str, Any]] = []
    leaf_debit = leaf_credit = 0.0
    inconsistent = 0
    with_balance = 0

    for raw in _rows(getattr(ledger, "balances", None)):
        code = _text(_pick(raw, ("AccountCode", "科目编码", "KMCode")))
        name = _text(_pick(raw, ("AccountName", "科目名称", "KMName")))
        if not code and not name:
            continue
        direction = _direction(raw)

        begin_d, begin_c = _split(raw.get("QCYE"), direction)
        period_d = abs(_num(raw.get("LJJF")))
        period_c = abs(_num(raw.get("LJDF")))
        end_d, end_c = _split(raw.get("QMYE"), direction)
        adj_d = abs(_num(raw.get("TZJ")))
        adj_c = abs(_num(raw.get("TZD")))
        sign = 1.0 if direction == "借" else -1.0
        audited = _num(raw.get("TZYE"))
        if not audited:
            audited = _num(raw.get("QMYE")) + sign * (adj_d - adj_c)
        aud_d, aud_c = _split(audited, direction)

        if any(abs(v) > 0.004 for v in (begin_d, begin_c, period_d, period_c, end_d, end_c)):
            with_balance += 1

        # 行级勾稽：期初 ± 发生额 = 期末（贷方科目借贷方向相反）
        begin = _num(raw.get("QCYE"))
        expected = (begin + period_d - period_c) if direction == "借" else \
                   (begin + period_c - period_d)
        if abs(expected - _num(raw.get("QMYE"))) > 0.01:
            inconsistent += 1

        # 只有末级科目才参与发生额平衡（父子科目并存会重复计数）
        if _text(raw.get("EndFlag")).lower() not in ("false", "0"):
            leaf_debit += period_d
            leaf_credit += period_c

        rows.append({
            "科目编码": code,
            "科目名称": name,
            "方向": direction,
            "年初余额_借方": round(begin_d, 2),
            "年初余额_贷方": round(begin_c, 2),
            "本期借方": round(period_d, 2),
            "本期贷方": round(period_c, 2),
            "期末余额_借方": round(end_d, 2),
            "期末余额_贷方": round(end_c, 2),
            "审计调整借方": round(adj_d, 2),
            "审计调整贷方": round(adj_c, 2),
            "审定余额_借方": round(aud_d, 2),
            "审定余额_贷方": round(aud_c, 2),
        })

    return {
        "metadata": {
            "会计期间": year,
            "科目数": len(rows),
            "有余额科目数": with_balance,
            "借贷平衡": abs(leaf_debit - leaf_credit) < 0.01,
            "发生额借方合计": round(leaf_debit, 2),
            "发生额贷方合计": round(leaf_credit, 2),
            "行级勾稽异常": inconsistent,
            "生成时间": datetime.now().isoformat(timespec="seconds"),
        },
        "rows": rows,
    }


def _journal_entries(ledger: Any) -> list[dict[str, Any]]:
    entries: list[dict[str, Any]] = []
    for raw in _rows(getattr(ledger, "vouchers", None)):
        code = _text(_pick(raw, ("AccountCode", "科目编码", "KMCode")))
        name = _text(_pick(raw, ("AccountName", "科目名称", "KMName")))
        if not code and not name:
            continue
        entries.append({
            "凭证日期": _date_text(raw.get("Date")),
            "凭证类型": _text(raw.get("VoucherType")),
            "凭证号": _text(raw.get("VoucherNumber")),
            "摘要": _text(raw.get("ZY")),
            "科目编码": code,
            "科目名称": name,
            "借方金额": round(abs(_num(raw.get("JF"))), 2),
            "贷方金额": round(abs(_num(raw.get("DF"))), 2),
            "辅助核算_客户": _text(raw.get("KHName")),
            "辅助核算_供应商": _text(raw.get("GYSName")),
            "辅助核算_部门": _text(raw.get("BMName")),
            "辅助核算_项目": _text(raw.get("XMName")),
        })
    return entries


def _adjustments(ledger: Any) -> dict[str, Any]:
    items: list[dict[str, Any]] = []
    debit_total = credit_total = 0.0

    for position, raw in enumerate(_rows(getattr(ledger, "adjustments", None)), start=1):
        code = _text(_pick(raw, ("KMCode", "AccountCode", "科目编码", "ItemCode")))
        name = _text(_pick(raw, ("KMName", "AccountName", "科目名称")))
        debit = abs(_num(_pick(raw, ("JF", "借方调整", "Debit", "AdjustJF"))))
        credit = abs(_num(_pick(raw, ("DF", "贷方调整", "Credit", "AdjustDF"))))
        if not code and not name and not debit and not credit:
            continue
        type_code = int(_num(_pick(raw, ("AdjustType", "调整类型"))) or 0)
        debit_total += debit
        credit_total += credit
        items.append({
            "序号": position,
            "调整编号": _text(_pick(raw, ("AdjustNo", "调整编号", "VoucherNumber"))),
            "调整科目": name,
            "科目编码": code,
            "索引号": _text(_pick(raw, ("IndexNo", "索引号"))),
            "借方调整": round(debit, 2),
            "贷方调整": round(credit, 2),
            "调整类型": _ADJUST_TYPE.get(type_code, "审计调整"),
            "来源循环": _text(_pick(raw, ("Loop", "来源循环"))),
            "用户确认": _flag(_pick(raw, ("AdjustOrNot", "用户确认"))),
            "备注": _text(raw.get("Remark")),
        })

    return {
        "adjustments": items,
        "checks": {
            "借方合计": round(debit_total, 2),
            "贷方合计": round(credit_total, 2),
            "借贷平衡": abs(debit_total - credit_total) < 0.01,
        },
        "metadata": {"总调整条数": len(items)},
    }


def _audited_schedules(ledger: Any, audit_date: str) -> list[dict[str, Any]]:
    """只为"发生过调整或审定数与账面不同"的科目出审定表，避免几百张空表。"""
    schedules: list[dict[str, Any]] = []
    for raw in _rows(getattr(ledger, "balances", None)):
        code = _text(_pick(raw, ("AccountCode", "科目编码")))
        name = _text(_pick(raw, ("AccountName", "科目名称")))
        if not code and not name:
            continue
        direction = _direction(raw)
        unaudited = _num(raw.get("QMYE"))
        adj_d = abs(_num(raw.get("TZJ")))
        adj_c = abs(_num(raw.get("TZD")))
        sign = 1.0 if direction == "借" else -1.0
        audited = _num(raw.get("TZYE")) or (unaudited + sign * (adj_d - adj_c))
        if abs(adj_d) < 0.005 and abs(adj_c) < 0.005 and abs(audited - unaudited) < 0.005:
            continue
        schedules.append({
            "header": {
                "科目编码": code,
                "科目名称": name,
                "索引号": code,
                "所属循环": "",
                "审计截止日": audit_date,
            },
            "balances": {
                "期初余额": round(_num(raw.get("QCYE")), 2),
                "本期借方": round(abs(_num(raw.get("LJJF"))), 2),
                "本期贷方": round(abs(_num(raw.get("LJDF"))), 2),
                "期末未审余额": round(unaudited, 2),
                "审计调整借方": round(adj_d, 2),
                "审计调整贷方": round(adj_c, 2),
                "审定数": round(audited, 2),
            },
            "details": [],
        })
    return schedules


def _conclusion_record(edit: Any) -> dict[str, Any]:
    """把 ``WorkpaperEdit`` 或界面侧状态字典归一为归档结论记录。"""
    if isinstance(edit, dict):
        conclusion = _text(edit.get("conclusion") or edit.get("conclusionType"))
        return {
            "索引号": _text(edit.get("idx") or edit.get("索引号")),
            "底稿名称": _text(edit.get("name") or edit.get("底稿名称")),
            "conclusionType": conclusion,
            "auditOpinion": _text(edit.get("auditOpinion")) or conclusion,
            "status": _text(edit.get("status")),
            "preparer": _text(edit.get("preparer")),
            "preparedAt": _text(edit.get("preparedAt") or edit.get("prepared_at")),
            "reviewer": _text(edit.get("reviewer")),
            "reviewedAt": _text(edit.get("reviewedAt") or edit.get("reviewed_at")),
            "limitations": [str(x) for x in (edit.get("limitations") or [])],
        }
    return {
        "索引号": _text(getattr(edit, "idx", "")),
        "底稿名称": _text(getattr(edit, "name", "")),
        "conclusionType": _text(getattr(edit, "conclusion", "")),
        "auditOpinion": getattr(edit, "narrative", "") or _text(getattr(edit, "conclusion", "")),
        "status": _text(getattr(edit, "status", "")),
        "preparer": _text(getattr(edit, "preparer", "")),
        "preparedAt": _text(getattr(edit, "prepared_at", "")),
        "reviewer": _text(getattr(edit, "reviewer", "")),
        "reviewedAt": _text(getattr(edit, "reviewed_at", "")),
        "limitations": [str(x) for x in (getattr(edit, "limitations", []) or [])],
    }


def _conclusions(edits: Any) -> list[dict[str, Any]]:
    if not edits:
        return []
    source = edits.values() if isinstance(edits, dict) else edits
    items: list[dict[str, Any]] = []
    for edit in source:
        record = _conclusion_record(edit)
        if not record["索引号"] or not record["conclusionType"]:
            continue
        items.append(record)
    return items


def _session_state(ledger: Any, source: str, year: str,
                   materiality: Optional[dict[str, Any]]) -> dict[str, Any]:
    entity = _entity_name(source)
    material = materiality or {}
    return {
        "schemaVersion": SCHEMA_VERSION,
        "projectInfo": {
            "entityName": entity,
            "auditYear": year,
            "entityInfoLoaded": bool(entity),
            "tbStandardized": len(_rows(getattr(ledger, "balances", None))) > 0,
        },
        "materiality": {
            "PM": _num(material.get("pm") or material.get("PM")),
            "TE": _num(material.get("te") or material.get("TE")),
        },
        "chapterStatus": {},
        "lastUpdated": datetime.now().isoformat(timespec="seconds"),
    }


def _entity_name(source: str) -> str:
    """优先读 ``Settings.jsonl`` 的 ``AuditUnitName``；缺失时回退到账套目录名。"""
    path = Path(source or "")
    settings = path / "Settings.jsonl" if path.is_dir() else path.parent / "Settings.jsonl"
    if settings.is_file():
        try:
            for line in settings.read_text(encoding="utf-8", errors="ignore").splitlines():
                if not line.strip():
                    continue
                item = json.loads(line)
                key = _text(item.get("SetID") or item.get("Key"))
                value = _text(item.get("SetValue") or item.get("Value"))
                if value and ("UnitName" in key or "单位" in key
                              or "Company" in key or "Entity" in key):
                    return value
        except (OSError, ValueError):
            pass
    return path.stem or "未命名账套"


def _guess_year(source: str) -> str:
    match = re.search(r"(20\d{2})", str(source or ""))
    return match.group(1) if match else ""


# --------------------------------------------------------------------------- #
# 组装与落盘
# --------------------------------------------------------------------------- #
def build_bundle(ledger: Any, source: str, *, edits: Any = None,
                 materiality: Optional[dict[str, Any]] = None,
                 year: str = "", audit_date: str = "") -> dict[str, Any]:
    """把账套与编制记录组装成归档载荷（不写盘，便于测试与预览）。"""
    period = year or _guess_year(source)
    cutoff = audit_date or (f"{period}-12-31" if period else "")
    return {
        "trial_balance": _trial_balance(ledger, period),
        "journal_entries": _journal_entries(ledger),
        "adjustments": _adjustments(ledger),
        "audited_schedules": _audited_schedules(ledger, cutoff),
        "conclusions": _conclusions(edits),
        "session_state": _session_state(ledger, source, period, materiality),
    }


def archive_dir(source: str, out_root: Optional[str | Path] = None) -> Path:
    """归档根目录：``<out_root>/标准归档/<账套指纹>``。

    刻意与 ``workpaper_pack.ARCHIVE_ROOT``（``输出/归档``，底稿包 zip 归档）
    分开，避免两套产物混在同级目录里难以辨认。
    """
    if out_root is None:
        from workbench.paths import out_dir

        out_root = out_dir("标准归档")
    from workbench.paths import resolve_out_path

    return resolve_out_path(account_fingerprint(source), base=out_root)


def _write_json(path: Path, payload: Any) -> int:
    """原子写入（先写临时文件再替换，避免中断留下半截 JSON）。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(payload, ensure_ascii=False, indent=1)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(path)
    return path.stat().st_size


def _write_jsonl(path: Path, items: Iterable[dict[str, Any]]) -> int:
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = [json.dumps(item, ensure_ascii=False) for item in items]
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")
    tmp.replace(path)
    return path.stat().st_size


def write_archive(ledger: Any, source: str, *, edits: Any = None,
                  materiality: Optional[dict[str, Any]] = None,
                  out_root: Optional[str | Path] = None,
                  year: str = "", audit_date: str = "",
                  bundle: Optional[dict[str, Any]] = None) -> dict[str, Any]:
    """写出 L1 归档目录并返回 ``manifest``。

    传入 ``bundle`` 时复用已组装好的载荷（供 L2 经验层共享同一次计算）。

    所有文件先过契约校验；任一文件不合格则抛
    :class:`workbench.archive.validate.ArchiveValidationError`，不产生半套归档。
    """
    if bundle is None:
        bundle = build_bundle(ledger, source, edits=edits, materiality=materiality,
                              year=year, audit_date=audit_date)

    for kind in ("trial_balance", "adjustments", "session_state"):
        assert_valid(kind, bundle[kind])
    for item in bundle["journal_entries"]:
        assert_valid("journal_entries", item)
    for item in bundle["audited_schedules"]:
        assert_valid("audited_schedule", item)
    for item in bundle["conclusions"]:
        assert_valid("audit_conclusion", item)

    root = archive_dir(source, out_root)
    files: list[dict[str, Any]] = []

    def record(relative: str, schema: str, size: int) -> None:
        files.append({"path": relative, "schema": schema, "bytes": size})

    record("data/trial_balance.json", "trial_balance",
           _write_json(root / "data/trial_balance.json", bundle["trial_balance"]))
    record("data/journal_entries.jsonl", "journal_entries",
           _write_jsonl(root / "data/journal_entries.jsonl", bundle["journal_entries"]))
    record("data/Z6_adjustments.json", "adjustments",
           _write_json(root / "data/Z6_adjustments.json", bundle["adjustments"]))

    for schedule in bundle["audited_schedules"]:
        header = schedule["header"]
        name = f"{_safe_name(header['索引号'])}_{_safe_name(header['科目名称'])}审定表.json"
        record(f"working_papers/{name}", "audited_schedule",
               _write_json(root / "working_papers" / name, schedule))

    record("conclusions.jsonl", "audit_conclusion",
           _write_jsonl(root / "conclusions.jsonl", bundle["conclusions"]))
    record("session_state.json", "session_state",
           _write_json(root / "session_state.json", bundle["session_state"]))

    tb = bundle["trial_balance"]
    adj = bundle["adjustments"]
    manifest = {
        "schemaVersion": SCHEMA_VERSION,
        "generator": GENERATOR,
        "source": str(source),
        "fingerprint": root.name,
        "generatedAt": datetime.now().isoformat(timespec="seconds"),
        "files": files,
        "counts": {
            "trialBalanceRows": len(tb["rows"]),
            "journalEntries": len(bundle["journal_entries"]),
            "adjustments": len(adj["adjustments"]),
            "auditedSchedules": len(bundle["audited_schedules"]),
            "conclusions": len(bundle["conclusions"]),
        },
        "checks": {
            "trialBalanceDebitCreditBalanced": bool(tb["metadata"]["借贷平衡"]),
            "adjustmentDebitCreditBalanced": bool(adj["checks"]["借贷平衡"]),
        },
    }
    assert_valid("manifest", manifest)
    _write_json(root / "manifest.json", manifest)
    return manifest
