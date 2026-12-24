# -*- coding: utf-8 -*-
"""可执行质量门禁（Quality Gates）。

这些门禁不是提示词，也不是 Agent 自检；它们是软件内的硬检查：
任一项失败，CLI 返回非零退出码，可直接用于交付前拦截。

用法：
    python -m workbench.cli gate --source <账套> --workpaper <底稿.xlsx> \
        --ocr-dir <OCR文本目录> --edit-store <底稿编制.json> \
        --require-prefix <测试根目录>
"""

from __future__ import annotations

import json
import math
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Iterable

import openpyxl

from workbench.data.loader import load_auto
from workbench.deliverables.manifest import DeliverableError, validate_deliverables
from workbench.engine.financial_statements import build_financial_statements
from workbench.engine.recon.coverage import result_status, summarize_coverage
from workbench.engine.tb_report import build_trial_balance_check
from workbench.ui_paging import page_bounds


@dataclass
class GateResult:
    gate_id: str
    name: str
    passed: bool
    detail: str
    severity: str = "BLOCKER"
    metrics: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _under(path: Path, prefix: Path | None) -> bool:
    if prefix is None:
        return True
    try:
        path.resolve().relative_to(prefix.resolve())
        return True
    except ValueError:
        return False


#: 「无发生额」类说明关键词：只有表头但正文写明本期无业务的底稿，可放行
SUBSTANCE_KEYWORDS: tuple[str, ...] = (
    "本期无发生额", "无往来余额", "本期无往来",
    # 账龄表：本账套未提供分档数据时的正文说明（同属"已说明为何为空"）
    "未提供该科目的账龄分档数据",
)

#: 公式错误值
_ERROR_TOKENS: tuple[str, ...] = ("#REF!", "#VALUE!", "#DIV/0!", "#NAME?", "#N/A")

#: 导出器对空壳底稿写的首行标记（G15 据此判 FAIL）
EMPTY_SHELL_MARK = "本底稿尚未编制"


def _workbook_substance(path: Path) -> dict[str, Any]:
    """只读统计工作簿的「实质数据」：数值单元格 / 非空单元格 / 关键词 / 错误值。

    返回 ``{numeric_cells, non_empty_cells, keyword_hits, errors, sheets}``；
    ``sheets`` 为逐表统计（``numeric`` / ``non_empty`` / ``errors``），便于目录级门禁
    继续按表判定空白。
    """
    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    sheets: dict[str, dict[str, Any]] = {}
    texts: list[str] = []
    try:
        for name in wb.sheetnames:
            numeric = non_empty = 0
            errors: list[str] = []
            for row in wb[name].iter_rows(values_only=True):
                for value in row:
                    if value is None or value == "":
                        continue
                    non_empty += 1
                    if isinstance(value, bool):
                        continue
                    if isinstance(value, (int, float)):
                        numeric += 1
                        continue
                    text = str(value)
                    texts.append(text)
                    if any(token in text for token in _ERROR_TOKENS):
                        errors.append(f"{name}:{text}")
            sheets[name] = {"numeric": numeric, "non_empty": non_empty, "errors": errors}
    finally:
        wb.close()
    return {
        "numeric_cells": sum(item["numeric"] for item in sheets.values()),
        "non_empty_cells": sum(item["non_empty"] for item in sheets.values()),
        "keyword_hits": [key for key in SUBSTANCE_KEYWORDS
                         if any(key in text for text in texts)],
        # 导出器对「无单元格且无命名区域值」的底稿会在首行声明尚未编制
        "declared_empty": any(EMPTY_SHELL_MARK in text for text in texts),
        "errors": [err for item in sheets.values() for err in item["errors"]],
        "sheets": sheets,
    }


def gate_substance(path: Path, min_numeric: int = 3) -> GateResult:
    """底稿「实质数据」门禁：只读 xlsx，统计数值单元格数量。

    - 数值单元格 ≥ ``min_numeric`` → PASS；
    - 不足但正文含「本期无发生额 / 无往来余额 / 本期无往来」→ PASS（附说明）；
    - 否则 WARN（不阻断交付，但列入结果清单：文件名 / 数值格数 / 原因）。
    """
    if not path.exists():
        return GateResult("G16", "底稿实质数据", False, f"文件不存在：{path}")
    try:
        stats = _workbook_substance(path)
    except Exception as exc:  # noqa: BLE001 - 无法读取按 WARN 报告，不静默
        return GateResult(
            "G16", "底稿实质数据", False,
            f"{path.name}：无法读取（{type(exc).__name__}: {exc}）",
            severity="WARN", metrics={"file": str(path), "reason": "无法读取"},
        )
    numeric = int(stats["numeric_cells"])
    hits = stats["keyword_hits"]
    sheets = stats["sheets"]
    # 程序表天然是**文本清单**（审计程序/适用与否/执行人），按"数值格"判空壳会误伤；
    # 这类底稿改按"非空单元格 ≥ 3"判定实质内容（第三方复核 D-04 的程序表误判）。
    is_program = bool(sheets) and all("审计程序表" in name for name in sheets)
    # 明细/函询/账龄/抽查是"一户一行金额"的行表：只有 2 户时数值格自然也少，
    # 不能据此判空壳；改为"有数据行（非空 ≥10 且至少 1 个数值）"。
    row_table = any(any(k in name for k in ("明细表", "函询", "账龄", "帐龄", "抽查"))
                    for name in sheets)
    has_data_row = int(stats["non_empty_cells"]) >= 10 and int(stats["numeric_cells"]) >= 1
    substance = int(stats["non_empty_cells"]) if is_program else numeric
    threshold = 3 if is_program else max(1, int(min_numeric))
    metrics = {
        "file": str(path),
        "numeric_cells": numeric,
        "non_empty_cells": int(stats["non_empty_cells"]),
        "criterion": ("文本清单（程序表）" if is_program
                      else "行表有数据行" if row_table else "数值单元格"),
        "keyword_hits": hits,
        "sheets": len(sheets),
    }
    if substance >= threshold or (row_table and has_data_row):
        if is_program:
            detail = f"{path.name}：非空单元格 {substance} 个（≥{threshold}，程序表按文本清单判定）"
        elif row_table and substance < threshold:
            detail = (f"{path.name}：有数据行（数值 {numeric} 个、非空 {substance} 个），"
                      "行表按「有数据行」判定，不因户数少判空壳")
        else:
            detail = f"{path.name}：数值单元格 {substance} 个（≥{threshold}）"
        return GateResult("G16", "底稿实质数据", True, detail, metrics=metrics)
    if hits:
        return GateResult(
            "G16", "底稿实质数据", True,
            f"{path.name}：数值单元格 {numeric} 个，但正文注明「{hits[0]}」，"
            "按无发生额底稿放行",
            metrics={**metrics, "reason": f"正文注明「{hits[0]}」"},
        )
    return GateResult(
        "G16", "底稿实质数据", False,
        f"{path.name}：数值单元格 {numeric} 个（<{min_numeric}），"
        "且无「本期无发生额/无往来余额/本期无往来」说明 —— 疑似空壳底稿",
        severity="WARN",
        metrics={**metrics, "reason": "只有表头，缺少实质数据"},
    )


def gate_trial_balance(ledger) -> GateResult:
    tb = build_trial_balance_check(ledger)
    passed = bool(tb.get("balanced"))
    return GateResult(
        "G01", "账套试算平衡", passed,
        f"期初差 {tb.get('期初差')}；本期发生差 {tb.get('本期发生差')}；期末差 {tb.get('期末差')}",
        metrics=tb,
    )


def gate_statements(ledger) -> GateResult:
    stmts = build_financial_statements(ledger)
    check = stmts.get("check") or {}
    passed = bool(check.get("传递"))
    bs_end = check.get("资产负债表-期末") or {}
    return GateResult(
        "G02", "资产负债表勾稽", passed,
        f"制度={check.get('制度')}；期末差异={bs_end.get('差异')}；传递={check.get('传递')}",
        metrics={"check": check},
    )


def _cell_text(value: Any) -> str:
    return "" if value is None else str(value).strip()


def gate_workbook(path: Path, expected_subjects: int = 27,
                  expected_sheets: int = 59) -> list[GateResult]:
    """底稿工作簿结构、非空、净变动、余额性质、错误值检查。"""
    results: list[GateResult] = []
    if not path.exists():
        return [GateResult("G03", "底稿工作簿存在", False, f"文件不存在：{path}")]
    if path.is_dir():
        return [GateResult(
            "G03", "底稿工作簿存在", False,
            f"传入的是目录：{path}；本检查一次只接受单个 .xlsx（批量请用测试脚本或逐个调用）")]
    if path.suffix.lower() not in (".xlsx", ".xlsm", ".xltx", ".xltm"):
        return [GateResult(
            "G03", "底稿工作簿存在", False,
            f"不支持的文件格式：{path.suffix or '（无扩展名）'}；仅支持 .xlsx/.xlsm")]

    wb = openpyxl.load_workbook(path, data_only=True)
    sheets = wb.sheetnames
    results.append(GateResult(
        "G03", "底稿工作簿结构",
        len(sheets) == expected_sheets and "底稿目录" in sheets,
        f"表数 {len(sheets)}（期望 {expected_sheets}）；含底稿目录={'底稿目录' in sheets}",
        metrics={"sheets": sheets},
    ))

    # 非空与错误值
    empty = []
    errors = []
    for sn in sheets:
        ws = wb[sn]
        values = [c for row in ws.iter_rows(values_only=True) for c in row
                  if c not in (None, "")]
        if len(values) < 5:
            empty.append(sn)
        for v in values:
            text = str(v)
            if any(e in text for e in ("#REF!", "#VALUE!", "#DIV/0!", "#NAME?", "#N/A")):
                errors.append(f"{sn}:{text}")
    results.append(GateResult(
        "G04", "底稿表非空", not empty,
        f"非空 {len(sheets) - len(empty)}/{len(sheets)}；空表={empty}",
    ))
    results.append(GateResult(
        "G05", "底稿无公式错误值", not errors,
        f"错误值 {len(errors)} 个" + (f"：{errors[:5]}" if errors else ""),
    ))

    # 底稿目录与逐科目检查
    if "底稿目录" not in sheets:
        results.append(GateResult("G06", "底稿目录可读", False, "缺少底稿目录"))
        wb.close()
        return results

    ws = wb["底稿目录"]
    rows = list(ws.iter_rows(min_row=2, values_only=True))
    subjects = [r for r in rows if r and r[0]]
    results.append(GateResult(
        "G06", "科目数", len(subjects) == expected_subjects,
        f"科目 {len(subjects)}（期望 {expected_subjects}）",
    ))

    net_bad = []
    nature_bad = []
    section_bad = []
    detail_bad = []
    for r in subjects:
        idx, name, kind = r[0], r[1], r[2]
        opening, closing = r[3], r[4]
        prior = r[5]
        audit_sn = f"{idx}_审定_{name}"[:31]
        detail_sn = f"{idx}_明细_{name}"[:31]
        if audit_sn not in sheets:
            section_bad.append(f"{idx} 缺审定表")
            continue
        if detail_sn not in sheets:
            detail_bad.append(f"{idx} 缺明细表")
        else:
            data_rows = [x for x in wb[detail_sn].iter_rows(min_row=3, values_only=True)
                         if x and x[0] and str(x[0]) != "合计"]
            if len(data_rows) < 1:
                detail_bad.append(f"{idx} 明细无科目行")

        audit = wb[audit_sn]
        row = None
        sections = set()
        for x in audit.iter_rows(values_only=True):
            if x and x[0] in ("一、审定表", "二、科目构成", "三、审计程序与结果", "四、审计结论"):
                sections.add(x[0])
            if x and x[0] == name and isinstance(x[1], (int, float)):
                row = x
        if len(sections) != 4:
            section_bad.append(f"{idx} 缺章节 {sorted(set(('一、审定表','二、科目构成','三、审计程序与结果','四、审计结论')) - sections)}")
        if row is None:
            net_bad.append(f"{idx} 未找到审定行")
            continue
        net = row[4]
        expected = round(float(closing) - float(opening), 2) if kind in ("资产负债表", "balance") else round(float(closing), 2)
        if net is None or abs(float(net) - expected) > 0.01:
            net_bad.append(f"{idx} 净变动 {net} ≠ {expected}")
        nature = _cell_text(row[6]) if len(row) > 6 else ""
        if not nature:
            nature_bad.append(f"{idx} 缺余额性质")
        elif float(closing) < 0 and not any(k in nature for k in ("借", "贷", "亏损")):
            nature_bad.append(f"{idx} 负余额未写方向：{nature}")

    results.append(GateResult("G07", "本期净变动", not net_bad,
                              "全部一致" if not net_bad else "；".join(net_bad[:8])))
    results.append(GateResult("G08", "余额性质", not nature_bad,
                              "全部填写" if not nature_bad else "；".join(nature_bad[:8])))
    results.append(GateResult("G09", "底稿章节完整", not section_bad,
                              "四段完整" if not section_bad else "；".join(section_bad[:8])))
    results.append(GateResult("G10", "明细表科目行", not detail_bad,
                              "全部有科目行" if not detail_bad else "；".join(detail_bad[:8])))
    wb.close()
    return results


def gate_ocr(ocr_dir: Path | None, min_files: int = 1) -> GateResult:
    if ocr_dir is None:
        return GateResult("G11", "OCR 文本", True, "未提供 --ocr-dir，跳过")
    files = [p for p in ocr_dir.glob("*.txt") if p.stat().st_size > 0] if ocr_dir.exists() else []
    return GateResult(
        "G11", "OCR 文本", len(files) >= min_files,
        f"{len(files)} 份非空文本（最低 {min_files}）",
    )


def gate_edit_store(path: Path | None, min_records: int = 1) -> GateResult:
    if path is None:
        return GateResult("G12", "底稿编制记录", True, "未提供 --edit-store，跳过")
    if not path.exists():
        return GateResult("G12", "底稿编制记录", False, f"文件不存在：{path}")
    data = json.loads(path.read_text(encoding="utf-8"))
    edits = data.get("edits") or {}
    bad = [k for k, v in edits.items() if not (v.get("name") or "").strip()]
    return GateResult(
        "G12", "底稿编制记录", len(edits) >= min_records and not bad,
        f"{len(edits)} 条（最低 {min_records}）；空名称 {len(bad)}",
    )


def gate_paging() -> GateResult:
    cases = [(0, 1), (1, 1), (500, 1), (501, 2), (2065, 5), (2134, 5)]
    bad = []
    for total, expected in cases:
        start, end, pages = page_bounds(total, 0, 500)
        if pages != expected or start != 0 or end != min(total, 500):
            bad.append(f"{total}->{pages}页(期望{expected})")
    # 最后一页必须能取到末行
    start, end, pages = page_bounds(2065, 4, 500)
    if start != 2000 or end != 2065:
        bad.append(f"末页边界 {start}-{end}")
    return GateResult("G13", "分页计算", not bad,
                      "全部正确" if not bad else "；".join(bad))


def gate_prefix(paths: Iterable[Path], prefix: Path | None) -> GateResult:
    if prefix is None:
        return GateResult("G14", "目录隔离", True, "未提供 --require-prefix，跳过")
    bad = [str(p) for p in paths if p and not _under(p, prefix)]
    return GateResult("G14", "目录隔离", not bad,
                      "全部在指定目录下" if not bad else "越界：" + "；".join(bad))


def gate_export_dir(path: Path, min_files: int = 1) -> GateResult:
    """底稿导出目录门禁：至少 N 个 xlsx，逐文件非空、无公式错误值。

    同时统计「实质数据不足」（数值单元格 <3 且无无发生额说明）的文件，作为
    **WARN 提示**写入 metrics——目录级门禁不因个别零发生额底稿直接拦截。
    """
    if not path.exists():
        return GateResult("G15", "导出目录", False, f"目录不存在：{path}")
    files = sorted(path.glob("*.xlsx"))
    empty: list[str] = []
    errors: list[str] = []
    thin: list[str] = []
    for f in files:
        try:
            stats = _workbook_substance(f)
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{f.name}:无法读取 {type(exc).__name__}: {exc}")
            continue
        empty.extend(f"{f.name}:{sn}" for sn, item in stats["sheets"].items()
                     if item["non_empty"] < 3)
        errors.extend(f"{f.name}:{err}" for err in stats["errors"])
        if stats["declared_empty"]:
            # 导出件首行已声明「尚未编制」：空壳，门禁必须失败（不再仅 WARN）
            empty.append(f"{f.name}:尚未编制（空表）")
            continue
        if stats["numeric_cells"] < 3 and not stats["keyword_hits"]:
            thin.append(f"{f.name}（数值格 {stats['numeric_cells']} 个）")
    passed = len(files) >= min_files and not empty and not errors
    return GateResult(
        "G15", "导出目录", passed,
        f"xlsx {len(files)} 个（最低 {min_files}）；空表 {len(empty)}；错误值 {len(errors)}"
        + (f"；实质数据不足 {len(thin)} 个（WARN）" if thin else ""),
        metrics={"files": len(files), "empty": empty, "errors": errors, "thin": thin},
    )


def gate_recon_coverage(results: Iterable[Any], gate_id: str = "recon_coverage") -> GateResult:
    """勾稽执行覆盖门禁（P1-11）：未执行/出错都不得计为通过。

    - 任一 ``error`` → FAILED，并列出出错 ``rule_id``；
    - 任一「不适用但无原因」（无 skip_reason_code / note / missing_inputs）→ FAILED；
    - 结果集为空（规则存在但全都没跑）→ FAILED；
    - 全部 ``not_applicable`` 且无 error → PASSED，note 列明跳过原因统计；
    - 有执行且无 error → PASSED（逐条通过/失败由勾稽结果本身承载）。
    """
    items = list(results)
    summary = summarize_coverage(items)
    error_rule_ids = [
        str(getattr(item, "rule_id", "")) for item in items if result_status(item) == "error"
    ]
    skip_reason_codes: dict[str, int] = {}
    for item in items:
        if result_status(item) != "not_applicable":
            continue
        code = str(getattr(item, "skip_reason_code", "") or "UNSPECIFIED")
        skip_reason_codes[code] = skip_reason_codes.get(code, 0) + 1
    metrics = {
        **summary,
        "error_rule_ids": error_rule_ids,
        "skip_reason_codes": skip_reason_codes,
    }
    if error_rule_ids:
        return GateResult(
            gate_id, "勾稽执行覆盖", False,
            f"规则执行出错 {len(error_rule_ids)} 条：{'、'.join(error_rule_ids)}；"
            f"已执行 {summary['executed']}/{summary['total']}",
            metrics=metrics,
        )
    if summary["not_applicable_without_reason"]:
        rule_ids = summary.get("not_applicable_without_reason_rule_ids") or []
        listed = f"：{'、'.join(rule_ids)}" if rule_ids else ""
        return GateResult(
            gate_id, "勾稽执行覆盖", False,
            f"不适用但未说明原因 {summary['not_applicable_without_reason']} 条{listed}；"
            "不得以「不适用」代替执行结论",
            metrics=metrics,
        )
    if summary["total"] == 0:
        return GateResult(
            gate_id, "勾稽执行覆盖", False,
            "未收到任何规则执行结果：规则存在但全部未执行，不得计为通过",
            metrics=metrics,
        )
    if summary["executed"] == 0:
        detail = "；".join(f"{code}={count}" for code, count in sorted(skip_reason_codes.items()))
        return GateResult(
            gate_id, "勾稽执行覆盖", True,
            f"全部 {summary['not_applicable']} 条规则不适用（executed=0，无 error）；"
            f"跳过原因：{detail or 'UNSPECIFIED'}",
            metrics=metrics,
        )
    return GateResult(
        gate_id, "勾稽执行覆盖", True,
        f"已执行 {summary['executed']}/{summary['total']}（通过 {summary['passed']}、"
        f"失败 {summary['failed']}），不适用 {summary['not_applicable']}，出错 0",
        metrics=metrics,
    )


def gate_rule_metadata(
    rule_pack: str | Path | None = None,
    gate_id: str = "rule_metadata",
) -> GateResult:
    """规则元数据门禁：每条启用规则都必须带版本、责任人、认定与数据需求。

    - 规则包加载失败（缺文件/非法 JSON/校验不通过）→ FAILED，detail 含原因；
    - 任一启用规则缺 ``version/owner/assertions/data_requirements`` → FAILED，
      detail 列出缺失字段与前 10 个 ``rule_id``；
    - 全部满足 → PASSED，detail 含规则数与版本分布。
    """
    from workbench.engine.recon.registry import RuleRegistry

    try:
        registry = RuleRegistry.load(rule_pack)
    except Exception as exc:  # noqa: BLE001 - 加载失败必须拦截，不静默放行
        return GateResult(
            gate_id, "规则元数据", False,
            f"规则包加载失败：{type(exc).__name__}: {exc}",
        )
    rules = [rule for rule in registry.rules if rule.enabled]
    if not rules:
        return GateResult(
            gate_id, "规则元数据", False,
            "规则包无启用规则，无法校验元数据（不得视为通过）",
        )
    versions: dict[str, int] = {}
    missing: dict[str, int] = {}
    missing_rule_ids: list[str] = []
    for rule in rules:
        versions[str(rule.version)] = versions.get(str(rule.version), 0) + 1
        absent = [
            field for field in ("owner", "assertions", "data_requirements")
            if not getattr(rule, field)
        ]
        if rule.version < 1:
            absent.append("version")
        if not absent:
            continue
        for field in absent:
            missing[field] = missing.get(field, 0) + 1
        if rule.rule_id not in missing_rule_ids:
            missing_rule_ids.append(rule.rule_id)
    version_text = "、".join(
        f"v{version}×{count}" for version, count in sorted(versions.items())
    )
    metrics = {
        "rule_pack": str(rule_pack) if rule_pack is not None else "（内置规则包）",
        "total": len(rules),
        "versions": versions,
        "missing": missing,
        "missing_rule_ids": missing_rule_ids[:10],
    }
    if missing:
        fields_text = "、".join(f"{field} 缺 {count} 条" for field, count in missing.items())
        return GateResult(
            gate_id, "规则元数据", False,
            f"启用规则 {len(rules)} 条元数据不完整：{fields_text}；"
            f"样例 rule_id：{'、'.join(missing_rule_ids[:10])}",
            metrics=metrics,
        )
    return GateResult(
        gate_id, "规则元数据", True,
        f"启用规则 {len(rules)} 条；版本分布 {version_text}；"
        "owner/assertions/data_requirements 均非空",
        metrics=metrics,
    )


def gate_deliverables(
    documents: list[dict],
    expected_entity: str,
    gate_id: str = "deliverables",
) -> GateResult:
    """交付物一致性门禁（P0-12）：主体 / 文件存在 / 指标数值与符号。

    校验失败 → FAILED（detail 含具体原因）；通过 → PASSED。
    """
    try:
        result = validate_deliverables(
            expected_entity=expected_entity, documents=documents)
    except DeliverableError as exc:
        return GateResult(gate_id, "交付物一致性", False, str(exc))
    return GateResult(
        gate_id, "交付物一致性", True,
        f"主体「{expected_entity}」；文件 {result['files']} 个；"
        f"指标 {len(result['metrics'])} 项一致",
        metrics=result,
    )


def _deliverables_from_json(path: str | Path) -> GateResult:
    """读取交付物 JSON 并校验；文件缺失/JSON 非法时返回 failed 门禁，不抛穿。"""
    try:
        payload = json.loads(Path(path).read_text(encoding="utf-8"))
    except Exception as exc:  # noqa: BLE001 - 输入文件问题必须变成门禁结论
        return GateResult(
            "deliverables", "交付物一致性", False,
            f"无法读取交付物 JSON：{path}（{type(exc).__name__}: {exc}）",
            metrics={"file": str(path)},
        )
    if not isinstance(payload, dict):
        return GateResult(
            "deliverables", "交付物一致性", False,
            f"交付物 JSON 顶层必须是对象：{path}",
            metrics={"file": str(path)},
        )
    documents = payload.get("documents") or []
    if not isinstance(documents, list):
        return GateResult(
            "deliverables", "交付物一致性", False,
            f"交付物 JSON 的 documents 必须是数组：{path}",
            metrics={"file": str(path)},
        )
    expected_entity = payload.get("expected_entity") or payload.get("entity")
    return gate_deliverables(documents, expected_entity)


def run_gates(
    source: str,
    workpaper: str | Path | None = None,
    ocr_dir: str | Path | None = None,
    edit_store: str | Path | None = None,
    expected_subjects: int = 27,
    expected_sheets: int = 59,
    min_ocr: int = 1,
    min_edits: int = 1,
    require_prefix: str | Path | None = None,
    recon_results: Iterable[Any] | None = None,
    deliverables: dict[str, Any] | None = None,
    rule_pack: str | Path | None = None,
    recon: bool = False,
    deliverables_json: str | Path | None = None,
) -> list[GateResult]:
    """运行全部门禁；返回结果列表，调用方据 ``all(passed)`` 决定退出码。

    ``recon=True`` 时用同一账套执行全量勾稽，并把覆盖门禁追加到结果；
    ``deliverables_json`` 指向交付物清单 JSON（主体 + documents），读取失败按
    failed 门禁返回、不抛穿。默认参数下行为与既有实现一致。
    """
    ledger = load_auto(str(source))
    results = [gate_trial_balance(ledger), gate_statements(ledger)]
    if workpaper:
        results.extend(gate_workbook(Path(workpaper), expected_subjects, expected_sheets))
        results.append(gate_substance(Path(workpaper)))
    results.append(gate_ocr(Path(ocr_dir) if ocr_dir else None, min_ocr))
    results.append(gate_edit_store(Path(edit_store) if edit_store else None, min_edits))
    results.append(gate_paging())
    paths = [Path(p) for p in (workpaper, ocr_dir, edit_store) if p]
    results.append(gate_prefix(paths, Path(require_prefix) if require_prefix else None))
    if rule_pack is not None:
        results.append(gate_rule_metadata(rule_pack))
    if recon:
        from workbench.engine.recon.executor import ReconEngine

        recon_result = ReconEngine.from_ledger(ledger).run_all()
        gate = gate_recon_coverage(recon_result.findings)
        gate.detail = (
            f"{gate.detail}；执行器 error={recon_result.error}，"
            f"release_allowed={recon_result.release_allowed}"
        )
        results.append(gate)
    if recon_results is not None:
        results.append(gate_recon_coverage(recon_results))
    if deliverables is not None:
        results.append(gate_deliverables(
            deliverables.get("documents") or [],
            deliverables.get("expected_entity"),
        ))
    if deliverables_json is not None:
        results.append(_deliverables_from_json(deliverables_json))
    return results
