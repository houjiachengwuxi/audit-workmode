# -*- coding: utf-8 -*-
"""审计报告生成与导出（E-03）。

门禁（任一不满足即 ``ready=False``，仍返回草稿但明确标注不可出具）：
1. 审计师已确认重要性（PM/TE/明显微小）；
2. 调整事项全部确认，且无驳回；
3. 调整后试算平衡。

报告正文由 :func:`workbench.engine.audit_report.render_audit_report` 渲染；
DOCX 写入 ``输出/审计报告/<账套指纹>/``，不回写账套。
"""

from __future__ import annotations

import re
from datetime import datetime
from pathlib import Path
from typing import Any

import pandas as pd

from workbench.assurance import MaterialityLadder
from workbench.adjustment_overlay import effective_adjustments
from workbench.comm import build_audited_tb, build_confirmation
from workbench.engine.adjustments import apply_adjustments
from workbench.engine.audit_report import (
    decide_opinion,
    export_report_docx,
    render_audit_report,
    summarize_misstatements,
)
from workbench.engine.financial_statements import build_financial_statements
from workbench.engine.workpaper_editor import account_fingerprint
from workbench.materiality import DEFAULT_MATERIALITY_ROOT, MaterialityStore
from workbench.paths import out_dir, resolve_out_path

#: 报告输出根目录（``输出/审计报告``）。
#: 默认 ``None`` 表示按**调用时**的 ``out_dir`` 解析；测试可 monkeypatch 本模块变量。
ROOT: Path | None = None


def _report_root() -> Path:
    """报告输出根目录：调用时解析，避免模块导入时就把 ``WORKBENCH_OUT_DIR`` 固化。"""
    return Path(ROOT) if ROOT is not None else out_dir("审计报告")

#: 试算平衡表来源 → 报告中的中性表述
_TB_SOURCE_TEXT = {
    "ledger": "账套自带的 TrialBalance 原表",
    "derived": "由科目余额表派生",
    "unavailable": "不可用（账套无 TrialBalance 且派生失败）",
    "unknown": "未知（无法判定来源）",
}

#: eCPA/国标接口账的目录名后缀（``<单位>_<年度>_<账簿ID>``）——不得写进对外报告
_ARCHIVE_DIR_SUFFIX = re.compile(r"[_-](?:19|20)\d{2}[_-]\d{6,}$")


def _entity_name(ledger: Any) -> str:
    """被审计单位名称：优先账套元信息，目录名只作兜底且必须去掉账簿目录后缀。

    eCPA/国标接口账目录名形如 ``示例企业_2025_1528355729696990464``，
    直接当主体名会把内部账簿 ID 带进报告（缺陷 U-05）。国标接口账以
    ``公共档案.xml`` 的「会计核算单位」为准；其他入口沿用
    :func:`workbench.engine.wp_generate._unit_name` 的多源回退，再清理目录后缀。
    """
    source = str(getattr(ledger, "source", "") or "")
    if source:
        try:
            from workbench.data.gbxml_parser import read_entity_name

            meta_name = read_entity_name(source)
        except Exception:  # noqa: BLE001 - 元信息不可用则按目录名兜底
            meta_name = ""
        if meta_name:
            return meta_name
    try:
        from workbench.engine.wp_generate import _unit_name

        name = str(_unit_name(ledger) or "").strip()
    except Exception:  # noqa: BLE001 - 取名失败按目录名兜底
        name = ""
    name = _ARCHIVE_DIR_SUFFIX.sub("", name).strip(" _-")
    return name or Path(source).name or "被审计单位"


def _jsonable(value: Any) -> Any:
    from workbench.api import _jsonable as convert

    return convert(value)


def _materiality(ledger: Any) -> tuple[dict[str, Any], MaterialityLadder | None, str]:
    fingerprint = account_fingerprint(getattr(ledger, "source", "") or "")
    store = MaterialityStore(DEFAULT_MATERIALITY_ROOT, fingerprint)
    config = store.load()
    if config is None:
        return {}, None, "重要性未确认（PM/TE/明显微小）"
    ladder = MaterialityLadder(
        pm=config.pm, te=config.te, trivial_threshold=config.trivial_threshold)
    return {
        "pm": config.pm,
        "te": config.te,
        "trivial_threshold": config.trivial_threshold,
        "complexity_tier": config.complexity_tier,
        "confirmed_by": config.confirmed_by,
        "confirmed_at": config.confirmed_at,
    }, ladder, ""


def _period_end(ledger: Any) -> str:
    vouchers = getattr(ledger, "vouchers", None)
    if isinstance(vouchers, pd.DataFrame) and len(vouchers) and "Date" in vouchers.columns:
        dates = pd.to_datetime(vouchers["Date"], errors="coerce").dropna()
        if len(dates):
            return dates.max().strftime("%Y-%m-%d")
    return ""


def _voucher_counts(ledger: Any) -> tuple[int, int]:
    """返回 ``(凭证张数, 凭证行数)``。

    张数按「年月 + 凭证类型 + 凭证号」去重：凭证号在每月重新编号（记001…），
    只按号码去重会把 12 个月的凭证误算成几十张。
    """
    frame = getattr(ledger, "vouchers", None)
    if not isinstance(frame, pd.DataFrame) or frame.empty:
        return 0, 0
    if "VoucherNumber" not in frame.columns:
        return len(frame), len(frame)
    keys = frame["VoucherNumber"].astype(str).str.strip()
    if "VoucherType" in frame.columns:
        keys = frame["VoucherType"].astype(str).str.strip() + keys
    if "Date" in frame.columns:
        period = pd.to_datetime(frame["Date"], errors="coerce").dt.strftime("%Y-%m")
        keys = keys + period.fillna("")
    return int(keys.nunique()), int(len(frame))


def _tb_provenance(ledger: Any) -> str:
    """试算平衡表来源：复用勾稽引擎的同一判定（ledger / derived / unavailable）。"""
    try:
        from workbench.engine.recon.executor import ReconEngine

        _table, provenance = ReconEngine._resolve_trial_balance(ledger)
        return str(provenance or "unknown")
    except Exception:  # noqa: BLE001 - 无法判定时如实标注
        return "unknown"


def _docs_stats(source: str) -> tuple[int, int]:
    """证据库文档数：``(已摄取文档数, 有文本文档数)``；不可用时返回 ``(0, 0)``。"""
    if not source:
        return 0, 0
    try:
        from workbench.doc_evidence import DocStore

        root = None
        try:  # API 层可能把证据根重定向到测试目录
            from workbench import api as api_module

            root = getattr(api_module, "DOC_ROOT", None)
        except Exception:  # noqa: BLE001 - 无 API 时按默认根
            root = None
        docs = DocStore(source, root=root).list_docs()
        with_text = sum(
            1 for d in docs
            if str(d.get("quality") or "") != "empty" and int(d.get("chars") or 0) > 0
        )
        return len(docs), with_text
    except Exception:  # noqa: BLE001 - 证据库不可用不阻断报告
        return 0, 0


def _run_snapshot(ledger: Any) -> dict[str, Any]:
    """本次运行配置与账套快照（中性措辞，不暗示审计结论）。"""
    source = str(getattr(ledger, "source", "") or "")
    loaded_at = getattr(ledger, "loaded_at", None)
    if loaded_at:
        loaded_text = (
            loaded_at.strftime("%Y-%m-%d %H:%M:%S")
            if isinstance(loaded_at, datetime)
            else str(loaded_at)
        )
        loaded_from = "ledger"
    else:
        loaded_text = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        loaded_from = "current"

    voucher_count, voucher_rows = _voucher_counts(ledger)
    accounts = getattr(ledger, "accounts", None)
    balances = getattr(ledger, "balances", None)
    account_count = int(len(accounts)) if isinstance(accounts, pd.DataFrame) else 0
    balance_rows = int(len(balances)) if isinstance(balances, pd.DataFrame) else 0
    docs_count, docs_with_text = _docs_stats(source)
    provenance = _tb_provenance(ledger)

    return {
        "ledger_source": source,
        "loaded_at": loaded_text,
        "loaded_at_from": loaded_from,
        "voucher_count": voucher_count,
        "voucher_rows": voucher_rows,
        "account_count": account_count,
        "balance_rows": balance_rows,
        "docs_ingested": docs_count,
        "docs_with_text": docs_with_text,
        "docs_status": "未摄取" if docs_count == 0 else "已摄取",
        "tb_provenance": provenance,
        "tb_source_text": _TB_SOURCE_TEXT.get(provenance, _TB_SOURCE_TEXT["unknown"]),
    }


def _snapshot_markdown(snapshot: dict[str, Any]) -> str:
    """把快照渲染成报告开头的固定声明段（只陈述配置与来源）。"""
    loaded = snapshot["loaded_at"]
    if snapshot["loaded_at_from"] != "ledger":
        loaded += "（账套未记录加载时点，取当前时间）"
    docs = "未摄取" if snapshot["docs_ingested"] == 0 else (
        f"已摄取 {snapshot['docs_ingested']} 份（有文本 {snapshot['docs_with_text']} 份）"
    )
    lines = [
        "## 本次运行配置与账套快照",
        "",
        "> 以下为本次运行的数据来源与取数口径记录，供复核追溯；不构成审计结论。",
        "",
        "| 项目 | 内容 |",
        "| --- | --- |",
        f"| 账套来源 | `{snapshot['ledger_source'] or '未提供'}` |",
        f"| 读取时点 | {loaded} |",
        f"| 凭证张数 / 行数 | {snapshot['voucher_count']} / {snapshot['voucher_rows']} |",
        f"| 科目数 | {snapshot['account_count']} |",
        f"| 余额表行数 | {snapshot['balance_rows']} |",
        f"| 客户资料摄取 | {docs} |",
        f"| 试算平衡表来源 | {snapshot['tb_source_text']} |",
        "",
    ]
    return "\n".join(lines)


def _reclass_payload(ledger: Any) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """往来方向异常识别 + 重分类建议（只生成，不应用）。"""
    from workbench.engine.recon.reclass import (
        build_reclass_suggestions,
        detect_direction_reclass,
    )

    result = detect_direction_reclass(ledger)
    suggestions = build_reclass_suggestions(result)
    return result, suggestions


def _reclass_markdown(result: dict[str, Any], suggestions: list[dict[str, Any]]) -> str:
    """把方向异常汇总渲染为「待复核重分类」一节；无异常时返回空串（不输出该节）。"""
    summary = result.get("summary") or []
    if not summary:
        return ""

    by_subject: dict[str, list[dict[str, Any]]] = {}
    for row in suggestions or []:
        by_subject.setdefault(str(row.get("AdjustNo") or ""), []).append(row)
    skipped = {
        str(item.get("科目") or ""): str(item.get("skipped_reason") or "")
        for item in (result.get("skipped") or [])
    }

    lines = [
        "## 往来方向异常（待复核重分类）",
        "",
        "> 系统建议，`AdjustOrNot=False`，须经项目组复核后方可采用。",
        "",
        "| 科目 | 科目名 | 户数 | 合计余额（元） | 建议分录摘要 |",
        "|---|---|---:|---:|---|",
    ]
    for slot in summary:
        code = str(slot.get("科目") or "")
        entries = by_subject.get(f"RECLASS-{code}") or []
        if entries:
            debit = next((r for r in entries if float(r.get("JF") or 0) > 0), None)
            credit = next((r for r in entries if float(r.get("DF") or 0) > 0), None)
            parts = []
            if debit is not None:
                parts.append(f"借 {debit.get('KM1')}（{debit.get('KMCode')}）{float(debit.get('JF') or 0):,.2f}")
            if credit is not None:
                parts.append(f"贷 {credit.get('KM1')}（{credit.get('KMCode')}）{float(credit.get('DF') or 0):,.2f}")
            action = "；".join(parts)
        else:
            action = "未生成（" + (skipped.get(code) or "无可用的折回科目") + "）"
        lines.append(
            f"| {code} | {slot.get('科目名') or ''} | {int(slot.get('户数') or 0)} | "
            f"{float(slot.get('合计余额') or 0.0):,.2f} | {action} |"
        )
    lines.append("")
    lines.append(
        f"- 合计：{len(summary)} 个科目 / {int(result.get('total_rows') or 0)} 户 / "
        f"{float(result.get('total_amount') or 0.0):,.2f} 元（负数表示与科目自然方向相反）。"
    )
    lines.append("")
    return "\n".join(lines)


def build_report(source_ledger: Any, *, is_test: bool = False) -> dict[str, Any]:
    """生成审计报告 markdown + 意见 + 门禁（不落盘）。"""
    detection = build_audited_tb(source_ledger)
    system = detection.get("system") or "企业会计准则"
    adjusted = apply_adjustments(
        source_ledger, effective_adjustments(source_ledger), system=system)

    statements = build_financial_statements(adjusted, system=system)
    materiality, ladder, materiality_reason = _materiality(source_ledger)
    summary = summarize_misstatements(
        getattr(adjusted, "adjustments", None), findings=[], ladder=ladder)
    summary["materiality"] = materiality
    opinion = decide_opinion(summary)

    confirmation = build_confirmation(source_ledger)
    check = detection.get("adjustment", {}).get("试算平衡", {}).get("调整后", {})
    fs_check = statements.get("check") or {}
    bs_meta = (statements.get("balance_sheet").attrs.get("meta") or {})
    coverage = float(bs_meta.get("mapping_coverage") or 0.0)
    reclass_result, reclass_suggestions = _reclass_payload(source_ledger)
    reclass_summary = reclass_result.get("summary") or []
    reasons: list[str] = []
    # 业务包门禁（PRD-21 / AC-4/AC-6）：包声明须含 D-0006 最小集，缺即 fail-closed。
    # 判定逻辑本身不改（reasons 列表原样保留），只增包标识与门禁集的可观测性。
    from workbench.engagement_package import DEFAULT_PACKAGE, gates_for
    from workbench.api import _open_project_dict
    _pkg_id = str((_open_project_dict() or {}).get("engagement_type") or "").strip() \
        or DEFAULT_PACKAGE
    _pkg_gates = gates_for(_pkg_id)
    if "REPORT" not in _pkg_gates:
        raise ValueError(f"业务包 {_pkg_id} 未声明报告门禁 REPORT，拒绝出报告")
    # 待办门禁（human-answer-todo C6）：项目有未答复 → 报告门禁不 ready（导出随之拒绝）
    from workbench.todo_store import store_for
    _todo_ids = store_for(str(getattr(source_ledger, "source", "") or "")).unanswered_ids()
    if _todo_ids:
        reasons.append(f"还有 {len(_todo_ids)} 条待办待人工答复：{'、'.join(_todo_ids)}")
    if materiality_reason:
        reasons.append(materiality_reason)
    if confirmation.get("pending"):
        reasons.append(f"仍有 {confirmation['pending']} 组调整未确认")
    if confirmation.get("rejected"):
        reasons.append(f"有 {confirmation['rejected']} 组调整被驳回")
    if not check.get("balanced"):
        reasons.append(
            f"调整后试算不平衡：期初差 {check.get('期初差')}、期末差 {check.get('期末差')}")
    bs_start = fs_check.get("资产负债表-年初") or {}
    if bs_start and not bs_start.get("通过", True):
        reasons.append(f"资产负债表年初不平衡：差异 {bs_start.get('差异')}")
    bs_end = fs_check.get("资产负债表-期末") or {}
    if bs_end and not bs_end.get("通过", True):
        reasons.append(f"资产负债表期末不平衡：差异 {bs_end.get('差异')}")
    cash_flow = fs_check.get("现金流量表") or {}
    if cash_flow.get("可用") and not cash_flow.get("通过", True):
        reasons.append(f"现金流量表不平衡：差异 {cash_flow.get('差异')}")
    if coverage < 0.8:
        reasons.append(f"报表映射覆盖率不足：{coverage:.1%}（低于 80%）")
    if reclass_summary:
        reasons.append(
            f"往来方向异常未完成重分类复核：{len(reclass_summary)} 个科目 / "
            f"{int(reclass_result.get('total_rows') or 0)} 户")
    if opinion.get("blocked_reason"):
        reasons.append(str(opinion["blocked_reason"]))

    source = str(getattr(source_ledger, "source", "") or "")
    project = {
        "entity": _entity_name(source_ledger),
        "period_end": _period_end(source_ledger),
        "standard": system,
        "is_test": bool(is_test),
        "team": {},
    }
    markdown = render_audit_report(project, statements, summary, opinion)
    snapshot = _run_snapshot(source_ledger)
    block = _snapshot_markdown(snapshot)
    # 固定位置：报告标题之后、「一、审计意见」之前
    anchor = "# 审计报告\n"
    if anchor in markdown:
        markdown = markdown.replace(anchor, anchor + "\n" + block + "\n", 1)
    else:  # pragma: no cover - 渲染模板变更时的兜底
        markdown = block + "\n" + markdown

    # 往来方向异常（待复核重分类）：无异常/无辅助层时不输出该节
    reclass_section = _reclass_markdown(reclass_result, reclass_suggestions)
    if reclass_section:
        target = "## 附件三：意见判定规则"
        if target in markdown:  # 放在「附件二：审计调整汇总」之后
            markdown = markdown.replace(target, reclass_section + "\n" + target, 1)
        elif block in markdown:  # 无调整汇总章节 → 放在账套快照之后
            markdown = markdown.replace(block, block + "\n" + reclass_section, 1)
        else:  # pragma: no cover - 渲染模板变更时的兜底
            markdown = markdown + "\n" + reclass_section

    return {
        "kind": "audit_report",
        "system": system,
        "entity": project["entity"],
        "period_end": project["period_end"],
        "run_snapshot": _jsonable(snapshot),
        "reclass": {
            **_jsonable(reclass_result),
            "suggestions": _jsonable(reclass_suggestions),
        },
        "gate": {
            "ready": not reasons,
            "reasons": reasons,
            "unanswered": _todo_ids,
            "package_id": _pkg_id,
            "gates": _pkg_gates,
            "details": {
                "balance_start": _jsonable(fs_check.get("资产负债表-年初") or {}),
                "balance_end": _jsonable(fs_check.get("资产负债表-期末") or {}),
                "cash_flow": _jsonable(fs_check.get("现金流量表") or {}),
                "mapping_coverage": coverage,
                "reclass_subjects": len(reclass_summary),
                "reclass_rows": int(reclass_result.get("total_rows") or 0),
            },
        },
        "opinion": opinion,
        "materiality": materiality,
        "misstatement": {
            "corrected_total": summary.get("corrected_total"),
            "uncorrected_total": summary.get("uncorrected_total"),
            "corrected": _jsonable(summary.get("corrected") or []),
            "uncorrected": _jsonable(summary.get("uncorrected") or []),
            "disclosure": _jsonable(summary.get("disclosure") or []),
        },
        "markdown": markdown,
        "note": "未通过门禁时报告仅为草稿；正文已按审定数口径渲染，缺失值不填 0。",
    }


def export_docx(source_ledger: Any, *, is_test: bool = False) -> dict[str, Any]:
    """生成并落盘 DOCX，返回文件路径（不回写账套）。

    报告门禁未通过时**拒绝导出**：不得让带未处置差异/未编平调整的报告流出。
    """
    report = build_report(source_ledger, is_test=is_test)
    gate = report.get("gate") or {}
    if not gate.get("ready", True):
        return {
            "path": "",
            "bytes": 0,
            "gate": gate,
            "opinion": report.get("opinion"),
            "blocked": True,
            "note": "报告门禁未通过，已拒绝导出 DOCX；请先处置差异/调整并重新签证。",
        }
    fingerprint = account_fingerprint(getattr(source_ledger, "source", "") or "")
    target_dir = resolve_out_path(fingerprint, base=_report_root())
    target_dir.mkdir(parents=True, exist_ok=True)
    path = export_report_docx(report["markdown"], target_dir / "审计报告.docx")
    return {
        "path": str(path),
        "bytes": path.stat().st_size,
        "gate": gate,
        "opinion": report["opinion"],
        "blocked": False,
        "note": "DOCX 已写入输出目录；账套与底稿未被修改。",
    }


def build_notes(source_ledger: Any) -> dict[str, Any]:
    """生成财务报表附注（E-02）：审定口径，占位符逐处求值。"""
    from workbench.accounting_standard import detect_system
    from workbench.engine.notes import NotesGenerator, NotesTemplateError

    detection = detect_system(source_ledger)
    system = detection.get("system") or "企业会计准则"
    adjusted = apply_adjustments(
        source_ledger, effective_adjustments(source_ledger), system=system)
    try:
        generator = NotesGenerator.from_ledger(adjusted, use_adjusted=True)
        document = generator.render()
    except NotesTemplateError as exc:
        raise ValueError(f"附注模板不可用：{exc}") from exc

    return {
        "kind": "financial_notes",
        "system": system,
        "template_id": document.template_id,
        "notes": len(document.notes),
        "resolved": document.resolved_count,
        "unresolved": document.unresolved_count,
        "placeholders": document.total_placeholders,
        "warnings": list(document.warnings),
        "markdown": document.to_markdown(title="财务报表附注（审定口径）"),
        "note": "附注数值与试算表/底稿使用同一套取数语义；未解析占位符以 ⚠️ 标注。",
    }
