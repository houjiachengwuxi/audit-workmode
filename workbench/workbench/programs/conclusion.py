"""P-03 审定表审计说明与审计结论。

文本全部由账套数据与底稿索引**确定性生成（不调用大模型）**，并统一以
「【系统生成】」开头，便于幂等重跑（第二次覆盖自己上一次的文本）。
目标单元格已有人工文本且非系统生成时保留不覆盖，记入「未生成清单」。
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import pandas as pd
from openpyxl import load_workbook
from openpyxl.styles import Alignment

from workbench.engine.analysis import AnalysisError, AuditAnalysis
from workbench.programs.common import (
    PAYABLE_PREFIXES,
    RECEIVABLE_PREFIXES,
    ProgramInputError,
    ProgramResult,
    STATUS_COMPUTED,
    STATUS_NEEDS_INPUT,
    STATUS_PARTIAL,
    account_name,
    aux_for_account,
    balances,
    money,
    text,
)

MARKER = "【系统生成】"
KIND_NAMES = {"audit": "审定表", "detail": "明细表", "confirmation": "函证",
              "program": "程序表", "voucher_test": "凭证抽查"}
SECTION_KEYS = (("审计说明", "notes"), ("审计结论", "conclusion"))

GENERATED_COLUMNS = ["文件", "科目编码", "科目名称", "说明字数", "结论字数", "状态"]
SKIPPED_COLUMNS = ["文件", "原因"]


def _find_section(sheet, keyword: str) -> int:
    """首列以关键字的标题行号（1 起），未找到返回 0。"""
    for row in range(1, sheet.max_row + 1):
        if text(sheet.cell(row=row, column=1).value).startswith(keyword):
            return row
    return 0


def fill_sections(path, notes: str, conclusion: str) -> dict[str, str]:
    """写入「审计说明」「审计结论」两区块，返回每区块的写入结果。

    结果取值：``written`` / ``skipped-human`` / ``missing-section``。
    已有非系统生成的人工文本不覆盖；若下一行恰为另一区块标题则先插行，避免覆盖标题。
    """
    target = Path(path)
    if not target.exists():
        raise ProgramInputError(f"审定表文件不存在：{target}")
    try:
        workbook = load_workbook(target)
    except Exception as exc:
        raise ProgramInputError(f"无法打开审定表（需为 xlsx）：{target}：{exc}") from exc
    sheet = workbook.active
    results: dict[str, str] = {}
    for keyword, value in (("审计说明", notes), ("审计结论", conclusion)):
        title_row = _find_section(sheet, keyword)
        if not title_row:
            results[keyword] = "missing-section"
            continue
        row = title_row + 1
        cell = sheet.cell(row=row, column=1)
        existing = text(cell.value)
        if existing.startswith(("审计说明", "审计结论")):
            sheet.insert_rows(row)
            cell = sheet.cell(row=row, column=1)
            existing = ""
        if existing and not existing.startswith(MARKER):
            results[keyword] = "skipped-human"
            continue
        cell.value = value
        cell.alignment = Alignment(wrap_text=True, vertical="top")
        results[keyword] = "written"
    workbook.save(target)
    return results


def _code_from_name(name: str) -> str:
    match = re.match(r"^(\d{3,6})[_-]", name)
    return match.group(1) if match else ""


def _index_rows(source: Any) -> list[dict[str, Any]]:
    """可选底稿索引（list[dict] / DataFrame / JSON 路径）；未提供返回空列表。"""
    if source is None or (isinstance(source, str) and not source.strip()):
        return []
    if isinstance(source, pd.DataFrame):
        return [dict(row) for row in source.to_dict("records")]
    if isinstance(source, (list, tuple)):
        return [dict(row) for row in source if isinstance(row, dict)]
    path = Path(str(source))
    if not path.exists():
        raise ProgramInputError(f"底稿索引文件不存在：{path}")
    if path.suffix.lower() != ".json":
        raise ProgramInputError(f"底稿索引仅支持 JSON（底稿索引.json）：{path}")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ProgramInputError(f"底稿索引 JSON 无法解析：{path}：{exc}") from exc
    if not isinstance(data, list):
        raise ProgramInputError(f"底稿索引 JSON 应为 list[dict]：{path}")
    return [dict(row) for row in data if isinstance(row, dict)]


def _balance_lines(ledger: Any, code: str) -> tuple[str, str]:
    frame = balances(ledger)
    hit = frame.loc[frame["AccountCode"] == code] if len(frame) else frame
    if len(hit) == 0 and len(frame):
        hit = frame.loc[frame["AccountCode"].str.startswith(code)]
    if len(hit) == 0:
        return ("期末未审余额：本账套余额表无该科目记录（未取得，不得按 0 处理）。",
                "本期发生额：因余额表无该科目记录，未取得（不以 0 代替）。")
    amount = float(hit["QMYE"].sum())
    raw_direction = text(hit["Direction"].iloc[0]) or "方向未标注"
    direction = raw_direction.rstrip("方") or raw_direction
    debit = float(hit["LJJF"].sum())
    credit = float(hit["LJDF"].sum())
    return (f"期末未审余额 {money(amount)} 元（{direction}方）。",
            f"本期发生额：借方累计 {money(debit)} 元，贷方累计 {money(credit)} 元。")


def _composition_line(ledger: Any, code: str) -> str:
    frame = aux_for_account(ledger, code)
    if frame.empty:
        return "余额构成：账套无该科目辅助核算明细，仅科目级余额。"
    dimensions = frame.groupby("维度")["项目名称"].nunique()
    detail = "、".join(f"{name} {int(count)} 户" for name, count in dimensions.items())
    return f"余额构成：{detail}（辅助核算余额表口径，共 {len(frame)} 个对象，已剔除零余额户）。"


def _aging_line(ledger: Any, code: str) -> str:
    if not code.startswith(RECEIVABLE_PREFIXES + PAYABLE_PREFIXES):
        return "账龄：非往来科目，不适用账龄分析。"
    try:
        result = AuditAnalysis.from_ledger(ledger).aging_analysis()
    except AnalysisError as exc:
        return f"账龄不可用：{exc}"
    except Exception as exc:  # 引擎异常必须留下明确原因，不得静默
        return f"账龄不可用：{type(exc).__name__}: {exc}"
    attrs = result.attrs or {}
    if attrs.get("可用") is not True or result.frame is None or result.frame.empty:
        reason = "；".join(str(item) for item in (attrs.get("notes") or [])) or "分档结果不可用"
        return f"账龄不可用：{reason}。"
    buckets = [column for column in ("1年以内", "1-2年", "2-3年", "3年以上")
               if column in result.frame.columns]
    detail = "、".join(
        f"{column} {money(result.frame[column].sum())} 元" for column in buckets)
    return (f"账龄：可用（{attrs.get('口径') or '未标注口径'}），{len(result.frame)} 户"
            + (f"；{detail}。" if detail else "。"))


def _program_lines(index_rows: list[dict[str, Any]], code: str) -> tuple[str, list[str]]:
    """已执行程序与样本（仅引用索引真实字段）+ 未获取证据清单。"""
    evidence_missing: list[str] = []
    if not index_rows:
        return ("已执行程序与样本：未提供底稿索引，无法引用底稿编号与抽样信息（待补）。",
                ["底稿索引（无法核对已执行程序编号与抽样）"])
    rows = [row for row in index_rows if text(row.get("科目")) == code]
    if not rows:
        return ("已执行程序与样本：底稿索引中无该科目底稿（待补）。", evidence_missing)
    parts: list[str] = []
    for row in rows:
        kind = text(row.get("底稿类型")).lower()
        label = KIND_NAMES.get(kind, kind or "底稿")
        number = text(row.get("底稿编号"))
        sample = text(row.get("样本张数"))
        population = text(row.get("总体张数"))
        ratio = text(row.get("金额覆盖率"))
        ratio_text = ""
        if ratio:
            try:
                ratio_text = f"{float(ratio):.2%}"
            except (TypeError, ValueError):
                ratio_text = ratio
        extra = ""
        if sample:
            extra = f"，样本 {sample}/{population or '—'} 张"
            if ratio_text:
                extra += f"，金额覆盖率 {ratio_text}"
        parts.append(f"{label} {number or '（编号待补）'}{extra}")
    return "已执行程序与样本：" + "；".join(parts) + "。", evidence_missing


def _evidence_missing(index_rows: list[dict[str, Any]], code: str,
                      program_missing: list[str]) -> list[str]:
    missing = list(program_missing)
    rows = [row for row in index_rows if text(row.get("科目")) == code]
    if code.startswith(RECEIVABLE_PREFIXES + PAYABLE_PREFIXES):
        if not any(text(row.get("底稿类型")).lower() == "confirmation" for row in rows):
            missing.append("询证函回函（底稿索引无函证底稿或未回函）")
        missing.append("坏账准备计提表（账套不含）")
    if code.startswith(("1403", "1405", "1401", "1402", "1408", "1411")):
        missing.append("存货监盘/抽盘记录（账套不含监盘表）")
    if code.startswith(("1601", "1604", "1606", "1621")):
        missing.append("固定资产监盘记录（账套不含监盘表）")
    if code.startswith("1001"):
        missing.append("现金监盘记录（账套不含监盘表）")
    if code.startswith("1002"):
        missing.append("银行对账单与余额调节表（账套不含）")
    if code.startswith("2221"):
        missing.append("纳税申报表（账套不含）")
    if code.startswith("2211"):
        missing.append("工资表与个税申报表（账套不含）")
    missing.append("次年账套（无法执行期后回款与截止测试）")
    return missing


def _texts(ledger: Any, code: str, name: str,
           index_rows: list[dict[str, Any]]) -> tuple[str, str]:
    balance_line, turnover_line = _balance_lines(ledger, code)
    composition_line = _composition_line(ledger, code)
    aging_line = _aging_line(ledger, code)
    program_line, program_missing = _program_lines(index_rows, code)
    missing = _evidence_missing(index_rows, code, program_missing)
    missing_line = "未获取证据：" + "；".join(
        f"{index}. {item}" for index, item in enumerate(missing, start=1)) + "。"

    notes = "\n".join([
        f"{MARKER}{code} {name}",
        f"一、{balance_line}",
        f"二、{turnover_line}",
        f"三、{composition_line}",
        f"四、{aging_line}",
        f"五、{program_line}",
        "六、审计调整：本账套无调整台账（未取得调整分录，未做调整）。",
        f"七、{missing_line}",
        "八、说明：上述金额取自账套余额表/辅助核算/凭证明细，未引入外部证据；"
        "缺证据事项已在第七项列明，不视为已执行。",
    ])
    sample_ref = ("核对底稿索引所列程序及样本" if index_rows
                  else "未提供底稿索引，未能引用已执行程序编号与抽样")
    conclusion = "\n".join([
        f"{MARKER}已执行程序：核对期末未审余额与本期发生额（{code} {name}）、"
        f"复核余额构成与账龄分档；{sample_ref}。",
        "关键证据缺失：本程序未取得函证回函、监盘记录及次年账套等外部证据，"
        "尚不能形成最终结论。",
        "待项目负责人复核",
    ])
    return notes, conclusion


def run(ledger: Any, *, inputs: dict | None = None) -> ProgramResult:
    inputs = dict(inputs or {})
    root = inputs.get("底稿目录")
    if root is None or (isinstance(root, str) and not root.strip()):
        return ProgramResult(
            program_id="P-03", name="审定表审计说明与审计结论",
            status=STATUS_NEEDS_INPUT,
            tables={"结论生成清单": pd.DataFrame(columns=GENERATED_COLUMNS),
                    "未生成清单": pd.DataFrame(columns=SKIPPED_COLUMNS)},
            missing_inputs=["底稿目录（底稿包根目录，含 底稿/审定表/*.xlsx）"],
            notes=["未提供底稿目录，无法定位审定表，本程序未执行。"],
        )
    base = Path(root)
    folder = base / "底稿" / "审定表"
    if not folder.is_dir() and base.name == "审定表" and base.is_dir():
        folder = base
    if not folder.is_dir():
        return ProgramResult(
            program_id="P-03", name="审定表审计说明与审计结论",
            status=STATUS_NEEDS_INPUT,
            tables={"结论生成清单": pd.DataFrame(columns=GENERATED_COLUMNS),
                    "未生成清单": pd.DataFrame(columns=SKIPPED_COLUMNS)},
            missing_inputs=[f"审定表目录（{folder} 不存在；请先运行底稿生成）"],
            notes=[f"未找到审定表目录：{folder}，本程序未执行。"],
        )
    files = sorted(path for path in folder.glob("*.xlsx") if not path.name.startswith("~$"))
    if not files:
        return ProgramResult(
            program_id="P-03", name="审定表审计说明与审计结论",
            status=STATUS_NEEDS_INPUT,
            tables={"结论生成清单": pd.DataFrame(columns=GENERATED_COLUMNS),
                    "未生成清单": pd.DataFrame(columns=SKIPPED_COLUMNS)},
            missing_inputs=[f"审定表 xlsx（{folder} 下无文件；请先运行底稿生成）"],
            notes=[f"审定表目录为空：{folder}，本程序未执行。"],
        )

    index_rows = _index_rows(inputs.get("底稿索引"))
    generated: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []
    for path in files:
        relative = str(path.relative_to(base)) if path.is_relative_to(base) else str(path)
        code = _code_from_name(path.name)
        if not code:
            skipped.append({"文件": relative,
                            "原因": "文件名不含科目编码（形如 1122_应收账款_…），未生成"})
            continue
        name = account_name(ledger, code)
        if not name:
            parts = path.stem.split("_")
            name = parts[1] if len(parts) > 1 else ""
        notes_text, conclusion_text = _texts(ledger, code, name or code, index_rows)
        try:
            outcome = fill_sections(path, notes_text, conclusion_text)
        except ProgramInputError as exc:
            skipped.append({"文件": relative, "原因": f"写入失败：{exc}"})
            continue
        written = [section for section, state in outcome.items() if state == "written"]
        humans = [section for section, state in outcome.items() if state == "skipped-human"]
        missing_sections = [section for section, state in outcome.items()
                            if state == "missing-section"]
        if humans:
            status_text = "保留人工文本"
        elif missing_sections:
            status_text = "区块缺失"
        else:
            status_text = "已写入"
        generated.append({
            "文件": relative,
            "科目编码": code,
            "科目名称": name or code,
            "说明字数": len(notes_text) if "审计说明" in written else 0,
            "结论字数": len(conclusion_text) if "审计结论" in written else 0,
            "状态": status_text,
        })
        if humans:
            skipped.append({"文件": relative,
                            "原因": "已有人工文本，保留不覆盖（" + "、".join(humans) + "）"})
        if missing_sections:
            skipped.append({"文件": relative,
                            "原因": "未找到区块标题：" + "、".join(missing_sections)})

    ok = [row for row in generated if row["状态"] == "已写入"]
    status = STATUS_COMPUTED if ok and len(ok) == len(generated) and not skipped else STATUS_PARTIAL
    if not generated:
        status = STATUS_PARTIAL
    notes = [
        "审计说明与审计结论按账套余额、发生额、辅助核算构成、账龄及底稿索引确定性生成，"
        "未调用大模型；文本以「【系统生成】」开头，重跑时覆盖上一次系统文本。",
        f"审定表 {len(files)} 张：写入 {len(ok)} 张，保留人工文本/区块缺失 {len(generated) - len(ok)} 张，"
        f"未生成 {len(skipped)} 项。",
        ("已引用底稿索引 " + str(len(index_rows)) + " 行（含抽样字段）。" if index_rows
         else "未提供底稿索引，已执行程序与样本未引用（结论仍待项目负责人复核）。"),
        "关键外部证据（回函、监盘、次年账套等）账套内不存在，已在说明「未获取证据」列明；"
        "结论均以「待项目负责人复核」结尾。",
    ]
    return ProgramResult(
        program_id="P-03", name="审定表审计说明与审计结论", status=status,
        tables={"结论生成清单": pd.DataFrame(generated, columns=GENERATED_COLUMNS),
                "未生成清单": pd.DataFrame(skipped, columns=SKIPPED_COLUMNS)},
        summary={
            "审定表数": len(files),
            "已写入": len(ok),
            "保留人工文本/区块缺失": len(generated) - len(ok),
            "未生成项": len(skipped),
            "引用索引行数": len(index_rows),
        },
        missing_inputs=[],
        notes=notes,
    )
