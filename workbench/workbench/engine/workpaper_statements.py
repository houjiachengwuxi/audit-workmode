# -*- coding: utf-8 -*-
"""三表底稿生成（资产负债表 / 利润表 / 现金流量表）。

定位
----
把 :mod:`workbench.engine.financial_statements` 已算好的三张报表**落成一份 Excel
底稿**：取数逻辑全部转调既有 ``build_balance_sheet`` / ``build_income_statement`` /
``build_cash_flow_statement``，本模块只负责版式与落盘，不重复实现报表计算。

两种模式
--------
* **无模板**：新建工作簿，三个 Sheet「资产负债表 / 利润表 / 现金流量表」；首行标题、
  第二行列名、其后按 DataFrame 列写入数据区；金额列 ``#,##0.00``，表头加粗、
  冻结首两行。
* **有模板**（``template=``）：交给 :func:`workbench.engine.excel_template.render_workbook`
  渲染；context 提供 ``balance_sheet`` / ``income_statement`` / ``cash_flow`` 三个
  **行列表**与 ``entity`` / ``period`` / ``source``。模板缺失变量按 ``strict=False``
  记入 ``missing``，不中断渲染。
* **模板库**（``template_id=``）：经 :mod:`workbench.engine.workpaper_library` 解析
  清单条目；``template_id`` 优先于显式 ``template``，生成型条目（``template=""``）
  回到内建版式。返回值带 ``template_id``。
* **交付门禁**（:func:`export_statements_gated`）：先在 ``<out_dir>/.staging-<uuid>``
  生成底稿与 ``manifest.json``，再用
  :func:`workbench.deliverables.manifest.validate_deliverables` 校验主体与指标
  数值/符号；失败清理 staging、抛 :class:`WorkpaperStatementError`，正式目录不留
  半成品。``recalc=True`` 时保存后由 Excel COM 全量重算（不可用不假成功）。

不得伪造
--------
- 三张表全空、或任一表构建抛异常 -> 抛 :class:`WorkpaperStatementError`，
  **不写出空壳文件**；
- 单张为空（如账套无凭证导致现金流量表不可用）可出表，但在 ``warnings`` 中说明原因。
"""

from __future__ import annotations

import json
import os
import re
import shutil
import uuid
from pathlib import Path
from typing import Any

import pandas as pd
from openpyxl import load_workbook

from workbench.deliverables.manifest import (
    build_manifest,
    file_sha256,
    validate_deliverables,
)
from workbench.engine.excel_recalc import ExcelRecalcError, recalculate_if_available
from workbench.engine.excel_template import render_workbook
from workbench.engine.financial_statements import (
    build_balance_sheet,
    build_cash_flow_statement,
    build_income_statement,
)
from workbench.engine.workpaper_library import WorkpaperTemplateError, resolve_template

__all__ = [
    "WorkpaperStatementError",
    "STATEMENT_SHEETS",
    "build_statements_workbook",
    "build_statements_manifest",
    "export_statements_gated",
]

#: ``(报表键, Sheet 名)``；``报表键`` 同时是 context 中的列表名
STATEMENT_SHEETS: tuple[tuple[str, str], ...] = (
    ("balance_sheet", "资产负债表"),
    ("income_statement", "利润表"),
    ("cash_flow", "现金流量表"),
)

#: 金额列数字格式
MONEY_FORMAT = "#,##0.00"
#: 模板 context 的报表键（与 :data:`STATEMENT_SHEETS` 一致，便于模板书写）
_TEMPLATE_KEYS = {"balance_sheet", "income_statement", "cash_flow"}

_NUMERIC_BLANK = None


class WorkpaperStatementError(ValueError):
    """三表底稿生成失败（全表为空 / 构建异常 / 文件不可用）。"""


# ---------------------------------------------------------------------------
# 小工具
# ---------------------------------------------------------------------------
def _text(value: Any) -> str:
    """None / NaN 安全取字符串；把 pandas 缺失值视为空串。"""
    if value is None:
        return ""
    try:
        if pd.isna(value):
            return ""
    except (TypeError, ValueError):  # pragma: no cover - 防御性
        pass
    return str(value).strip()


def _snapshot_value(ledger: Any, key: str) -> str:
    """账套快照字段（``dict`` 或 ``LedgerSnapshot`` 皆可）转字符串。"""
    snapshot = getattr(ledger, "snapshot", None)
    if snapshot is None:
        return ""
    if isinstance(snapshot, dict):
        return _text(snapshot.get(key))
    return _text(getattr(snapshot, key, ""))


def _entity_of(ledger: Any) -> str:
    """被审计单位：账套快照 -> 原版设置 ``AuditUnitName`` -> 源目录名。"""
    name = _snapshot_value(ledger, "entity_name")
    if name:
        return name
    extras = getattr(ledger, "extras", {}) or {}
    settings = extras.get("edt::Settings") if isinstance(extras, dict) else None
    if isinstance(settings, pd.DataFrame) and {"SetID", "SetValue"} <= set(settings.columns):
        hit = settings[settings["SetID"].astype(str) == "AuditUnitName"]
        if len(hit):
            value = _text(hit["SetValue"].iloc[0])
            if value:
                return value
    source = _text(getattr(ledger, "source", ""))
    if source:
        stem = Path(source).stem
        return re.sub(r"(?:[-_ ]?)(19|20)\d{2}$", "", stem).strip() or stem
    return ""


def _period_of(ledger: Any) -> str:
    """报表期间：账套快照起止 -> 凭证最大日期 -> 快照会计年度。"""
    start = _snapshot_value(ledger, "period_from")
    end = _snapshot_value(ledger, "period_to")
    if start and end:
        return f"{start} 至 {end}"
    if end:
        return end
    vouchers = getattr(ledger, "vouchers", None)
    if isinstance(vouchers, pd.DataFrame) and "Date" in vouchers.columns and len(vouchers):
        dates = pd.to_datetime(vouchers["Date"], errors="coerce").dropna()
        if len(dates):
            latest = dates.max()
            return f"{latest.year}年{latest.month}月{latest.day}日"
    return _snapshot_value(ledger, "fiscal_year")


def _records(frame: pd.DataFrame) -> list[dict[str, Any]]:
    """DataFrame -> 行列表（缺失值转 ``None``，避免 ``nan`` 写进单元格）。"""
    records: list[dict[str, Any]] = []
    for record in frame.to_dict("records"):
        row: dict[str, Any] = {}
        for key, value in record.items():
            try:
                row[key] = None if value is None or pd.isna(value) else value
            except (TypeError, ValueError):  # 数组类值按原样保留
                row[key] = value
        records.append(row)
    return records


def _cell_value(value: Any) -> Any:
    """写单元格用的值：缺失值写空，其余原样（保留数值类型）。"""
    try:
        if value is None or pd.isna(value):
            return _NUMERIC_BLANK
    except (TypeError, ValueError):
        return value
    return value


# ---------------------------------------------------------------------------
# 无模板：新建工作簿
# ---------------------------------------------------------------------------
def _write_sheet(ws: Any, title: str, frame: pd.DataFrame) -> None:
    """写单张报表：首行标题、第二行列名、其后数据区（金额列两位小数格式）。"""
    from openpyxl.styles import Font

    ws.cell(row=1, column=1, value=title).font = Font(bold=True, size=12)
    columns = [str(column) for column in frame.columns]
    for index, name in enumerate(columns, start=1):
        cell = ws.cell(row=2, column=index, value=name)
        cell.font = Font(bold=True)
    money_columns = {
        index
        for index, column in enumerate(frame.columns, start=1)
        if pd.api.types.is_numeric_dtype(frame[column])
    }
    for row_index, record in enumerate(_records(frame), start=3):
        for column_index, name in enumerate(columns, start=1):
            cell = ws.cell(row=row_index, column=column_index,
                           value=_cell_value(record.get(name)))
            if column_index in money_columns:
                cell.number_format = MONEY_FORMAT
    ws.freeze_panes = "A3"
    for column_index, name in enumerate(columns, start=1):
        letter = ws.cell(row=2, column=column_index).column_letter
        ws.column_dimensions[letter].width = 40 if column_index == 1 else 18


def _write_workbook(
    frames: dict[str, pd.DataFrame],
    output: Path,
    warnings: list[str],
) -> list[str]:
    """新建工作簿写入三张表，返回 Sheet 名列表。"""
    from openpyxl import Workbook

    workbook = Workbook()
    workbook.remove(workbook.active)
    for key, sheet_name in STATEMENT_SHEETS:
        frame = frames[key]
        worksheet = workbook.create_sheet(title=sheet_name)
        if len(frame) == 0:
            warnings.append(f"{sheet_name} 为空表（{frame.attrs.get('reason') or '无数据'}），未写入数据行")
        _write_sheet(worksheet, _text(frame.attrs.get("title")) or sheet_name, frame)
    workbook.save(output)
    workbook.close()
    return [sheet_name for _key, sheet_name in STATEMENT_SHEETS]


# ---------------------------------------------------------------------------
# 公共接口
# ---------------------------------------------------------------------------
def build_statements_workbook(
    ledger: Any,
    output_path: str | Path,
    *,
    template: str | Path | None = None,
    source_name: str = "",
    template_id: str | None = None,
    recalc: bool = False,
    strict_recalc: bool = False,
) -> dict:
    """生成三表底稿并返回统计信息。

    :param ledger: 只读账套（``LedgerData``），仅用于既有报表构建函数取数。
    :param output_path: 输出 ``.xlsx`` 路径（父目录不存在时自动创建）。
    :param template: 可选的 ``.xlsx`` 模板路径；为 ``None`` 时按内建版式新建工作簿。
    :param source_name: 数据来源说明；缺省取账套的 ``source``。
    :param template_id: 模板库 id；**优先于** ``template``（生成型条目回到内建版式）。
    :param recalc: 保存后是否由 Excel COM 全量重算（写入缓存值）。
    :param strict_recalc: Excel 不可用时是否抛
        :class:`workbench.engine.excel_recalc.ExcelRecalcError`。

    返回::

        {
          "output": str, "sheets": [str, ...],
          "rows": {"balance_sheet": n, "income_statement": n, "cash_flow": n},
          "missing": [...], "warnings": [...],
          "source": str, "entity": str, "period": str,
          "template_id": str | None,
          "recalculated": bool, "recalc_reason": str,
        }

    ``entity`` / ``period`` 供 :func:`build_statements_manifest` 组装交付 Manifest。
    """
    resolved_id = _text(template_id) or None
    if resolved_id is not None:
        try:
            entry = resolve_template(resolved_id)
        except WorkpaperTemplateError as exc:
            raise WorkpaperStatementError(str(exc)) from exc
        template = Path(entry["template_path"]) if entry["template_path"] else None

    try:
        frames = {
            "balance_sheet": build_balance_sheet(ledger),
            "income_statement": build_income_statement(ledger),
            "cash_flow": build_cash_flow_statement(ledger),
        }
    except Exception as exc:  # noqa: BLE001 - 统一转为领域异常，不输出半成品
        raise WorkpaperStatementError(f"三表构建失败：{exc}") from exc

    for key, frame in frames.items():
        if not isinstance(frame, pd.DataFrame):
            raise WorkpaperStatementError(
                f"三表构建失败：{key} 返回 {type(frame).__name__}，应为 DataFrame")
    if all(len(frame) == 0 for frame in frames.values()):
        raise WorkpaperStatementError("三张报表均为空表，未输出底稿文件")

    warnings: list[str] = []
    missing: list[dict[str, Any]] = []
    entity = _entity_of(ledger)
    period = _period_of(ledger)
    source = _text(source_name) or _text(getattr(ledger, "source", ""))

    output = Path(output_path)
    output.parent.mkdir(parents=True, exist_ok=True)
    recalculated = False
    recalc_reason = ""

    if template is not None:
        context: dict[str, Any] = {
            key: _records(frames[key]) for key in _TEMPLATE_KEYS
        }
        context.update({"entity": entity, "period": period, "source": source})
        rendered = render_workbook(
            template, context, output, strict=False,
            recalc=recalc, strict_recalc=strict_recalc,
        )
        sheets = list(rendered["sheets"])
        missing = list(rendered["missing"])
        warnings.extend(rendered["warnings"])
        recalculated = bool(rendered.get("recalculated"))
        recalc_reason = _text(rendered.get("recalc_reason"))
        for key, sheet_name in STATEMENT_SHEETS:
            if len(frames[key]) == 0:
                warnings.append(
                    f"{sheet_name} 为空表（{frames[key].attrs.get('reason') or '无数据'}），模板数据区无行")
    else:
        sheets = _write_workbook(frames, output, warnings)
        if recalc:
            decision = recalculate_if_available(output)
            recalculated = bool(decision.get("recalculated"))
            recalc_reason = "" if recalculated else _text(decision.get("reason"))
            if not recalculated:
                message = f"未执行 Excel 公式重算：{recalc_reason}"
                warnings.append(message)
                if strict_recalc:
                    raise ExcelRecalcError(message)

    return {
        "output": str(output),
        "sheets": sheets,
        "rows": {key: int(len(frame)) for key, frame in frames.items()},
        "missing": missing,
        "warnings": warnings,
        "source": source,
        "entity": entity,
        "period": period,
        "template_id": resolved_id,
        "recalculated": recalculated,
        "recalc_reason": recalc_reason,
    }


def build_statements_manifest(report: dict) -> dict:
    """由三表底稿结果组装交付 Manifest 摘要（文件 sha256 / 主体 / 期间 / 行数）。

    不写文件、不做一致性校验；供交付门禁在
    :func:`workbench.deliverables.manifest.build_manifest` 之前取摘要。
    文件不存在时抛 :class:`WorkpaperStatementError`（不得凭空给出哈希）。
    """
    output = Path(_text(report.get("output")))
    if not output.is_file():
        raise WorkpaperStatementError(f"三表底稿文件不存在：{output}")

    return {
        "output": str(output),
        "sha256": file_sha256(output),
        "bytes": output.stat().st_size,
        "entity": _text(report.get("entity")),
        "period": _text(report.get("period")),
        "source": _text(report.get("source")),
        "sheets": list(report.get("sheets") or []),
        "rows": dict(report.get("rows") or {}),
    }


# ---------------------------------------------------------------------------
# 交付门禁联动
# ---------------------------------------------------------------------------
#: staging 内的底稿文件名
EXPORT_FILENAME = "三表底稿.xlsx"
#: staging 内的 Manifest 文件名
MANIFEST_FILENAME = "manifest.json"


def _period_bounds(period: str) -> tuple[str, str]:
    """``"2024-01-01 至 2024-12-31"`` -> ``("2024-01-01", "2024-12-31")``。"""
    text = _text(period)
    if " 至 " in text:
        start, end = text.split(" 至 ", 1)
        return start.strip(), end.strip()
    return text, ""


#: 三表金额列的优先顺序（资产负债表用「期末余额」，利润表/现金流量表用「本期金额」）
_AMOUNT_COLUMN_PRIORITY = ("期末余额", "本期金额", "期末数", "本期数")


def _workbook_metrics(path: str | Path) -> tuple[dict[str, float], list[str]]:
    """从**已落盘**的底稿回读「行标签 -> 金额」，作为金额指纹。

    只读取（``data_only=True``），不修改文件。金额列按
    :data:`_AMOUNT_COLUMN_PRIORITY` 选择，避免误取「期初余额/上期金额」；
    同一标签在多个报表中取值不同时，不再“保留首次出现”，而是返回
    ``({sheet::label: value}, [ambiguous_labels])``，由调用方决定是否阻断。
    """
    workbook = load_workbook(path, data_only=True)
    candidates: dict[str, list[tuple[str, float]]] = {}
    try:
        for name in workbook.sheetnames:
            sheet = workbook[name]
            rows = list(sheet.iter_rows(values_only=True))
            if not rows:
                continue
            header = [str(v).strip() if v is not None else "" for v in rows[0]]
            amount_col: int | None = None
            for column in _AMOUNT_COLUMN_PRIORITY:
                if column in header:
                    amount_col = header.index(column)
                    break
            if amount_col is None:
                # 没有标准表头时退化为“该行最后一个数值列”，但保持确定性
                amount_col = -1
            for row in rows[1:]:
                if not row:
                    continue
                label = next(
                    (str(v).strip() for v in row if isinstance(v, str) and str(v).strip()),
                    "",
                )
                value = row[amount_col] if -len(row) <= amount_col < len(row) else None
                if not label or isinstance(value, bool) or not isinstance(value, (int, float)):
                    continue
                candidates.setdefault(label, []).append((name, float(value)))
    finally:
        workbook.close()

    metrics: dict[str, float] = {}
    ambiguous: list[str] = []
    for label, items in candidates.items():
        values = {round(value, 2) for _sheet, value in items}
        if len(values) == 1:
            metrics[label] = round(items[0][1], 2)
            continue
        ambiguous.append(label)
        for sheet, value in items:
            metrics[f"{sheet}::{label}"] = round(value, 2)
    return metrics, ambiguous


def _declared_metrics(metrics: dict | None) -> dict[str, Any]:
    """调用方声明的指标：键转字符串、值原样（用于与底稿指纹比对符号/数值）。"""
    if not metrics:
        return {}
    return {str(key): value for key, value in dict(metrics).items()}


def export_statements_gated(
    ledger: Any,
    out_dir: str | Path,
    *,
    template_id: str | None = None,
    expected_entity: str | None = None,
    metrics: dict | None = None,
    recalc: bool = False,
) -> dict:
    """生成三表底稿并经交付一致性门禁后原子落入 ``out_dir``。

    流程：``<out_dir>/.staging-<uuid>`` 内生成底稿与 ``manifest.json`` →
    :func:`workbench.deliverables.manifest.validate_deliverables` 校验主体与指标
    数值/符号（底稿回读指纹 vs 调用方 ``metrics``）→ 逐个 ``os.replace`` 到正式目录。

    失败（主体不一致 / 指标符号不一致 / 生成或重算失败）一律清理 staging 并抛
    :class:`WorkpaperStatementError`，**正式目录不会留下半成品**。

    返回 ``{"output": str, "manifest": dict, "files": list, "sha256": str}``。
    """
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    staging = out / f".staging-{uuid.uuid4().hex}"
    staging.mkdir(parents=True, exist_ok=False)

    try:
        output = staging / EXPORT_FILENAME
        report = build_statements_workbook(
            ledger, output, template_id=template_id, recalc=recalc)
        entity = _text(expected_entity) or _text(report.get("entity"))
        if not entity:
            raise WorkpaperStatementError("无法确定被审计单位，交付门禁拒绝出件")

        fingerprint, ambiguous = _workbook_metrics(output)
        declared = _declared_metrics(metrics)
        conflicts = sorted(label for label in declared if label in ambiguous)
        if conflicts:
            raise WorkpaperStatementError(
                "指标在多个报表中取值不一致，无法确定唯一金额指纹："
                + "、".join(conflicts)
            )
        documents: list[dict[str, Any]] = [{
            "path": str(output),
            "entity": _text(report.get("entity")),
            "metrics": fingerprint,
        }]
        if declared:
            documents.append({
                "path": str(output),
                "entity": _text(report.get("entity")),
                "metrics": declared,
            })
        validated = validate_deliverables(
            expected_entity=entity, documents=documents)

        period_from, period_to = _period_bounds(_text(report.get("period")))
        manifest = build_manifest(
            entity=entity,
            period_from=period_from,
            period_to=period_to,
            documents=[documents[0]],
            metrics=validated["metrics"],
        )
        digest = file_sha256(output)
        (staging / MANIFEST_FILENAME).write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")

        for item in sorted(staging.iterdir(), key=lambda path: path.name):
            os.replace(item, out / item.name)
        staging.rmdir()
    except WorkpaperStatementError:
        shutil.rmtree(staging, ignore_errors=True)
        raise
    except BaseException as exc:  # noqa: BLE001 - 统一转为领域异常，删除半成品
        shutil.rmtree(staging, ignore_errors=True)
        raise WorkpaperStatementError(f"三表底稿交付门禁未通过：{exc}") from exc

    return {
        "output": str(out / output.name),
        "manifest": manifest,
        "files": list(manifest["files"]),
        "sha256": digest,
    }
