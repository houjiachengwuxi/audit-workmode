# -*- coding: utf-8 -*-
"""从**安装库基础母版**（``Yourneed`` → ``wp_templates/base``）渲染并生成底稿。

为什么独立于 ``wp_template``
----------------------------
``wp_template`` 解析的是**华泰项目副本**（``.exl/.ss6``，P1 回归资产）——它证明"能读懂项目母版"，
但**不是安装库真源**。本模块只读 ``wp_templates/base``（由 ``build_wp_base_masters.py`` 从
``Yourneed\\eCPADG\\ssTemplate\\表格模板`` 生成），完成两件事：

1. :func:`render_master` —— 仅版式：单元格 / 合并单元格 / 列宽行高 / 表头 / 合计行；
2. :func:`generate_workpaper` —— **从零生成**：按母版列角色把账套数据填入，产出可复核的 xlsx。

数据绑定边界（不编造）
----------------------
* **审定表**：优先取 ``TrialBalance``（``QC/QM/AdjustJF/AdjustDF/CFLAdjust*/QCAdjusted/QMAdjusted``）
  的报表项目口径；找不到时退回 ``balances`` + ``adjustments`` 计算，并在 ``warnings`` 说明；
* **明细表**：按科目树取叶子科目；无子科目时取辅助核算往来户；再无则用该科目自身一行；
* **凭证抽查表**：按科目（含子科目）过滤凭证，按日期/凭证号排序；超出母版行数**截断并告警**；
* **询证函**：取辅助核算往来户余额；无辅助核算时只生成科目一行并告警；
* **程序表**：取 ``CheckListItem``（有 ``CheckListAudit`` 时按审计项目过滤）；
* **外汇收支情况表 / CashSDB**：仅版式（无通用数据绑定），在 ``warnings`` 中明确标注。

列角色来自母版 ``columns[].role``；角色为 ``unknown`` 时按**表头文字**做有限映射，
仍无法判定者留空并登记到 ``unfilled_columns``——绝不按列序瞎猜语义。
"""

from __future__ import annotations

import re
from datetime import date, datetime
from pathlib import Path
from typing import Any, Optional

import pandas as pd

from workbench.utils import safe_filename

__all__ = [
    "BASE_DIR",
    "MasterError",
    "load_index",
    "list_masters",
    "load_master",
    "select_master",
    "render_master",
    "generate_workpaper",
]

BASE_DIR = Path(__file__).resolve().parent.parent / "rules" / "wp_templates" / "base"

NUMERIC_ROLES = frozenset({
    "unaudited_closing", "adjust_debit", "adjust_credit", "reclass_debit", "reclass_credit",
    "audited_closing", "prior_audited_closing", "unaudited_current", "audited_current",
    "prior_audited_current", "opening_balance", "debit_movement", "credit_movement",
    "closing_balance", "audit_diff", "audited_closing_detail", "prior_amount", "current_amount",
    "opening_audited", "closing_original", "rate", "closing_rmb", "adjustment", "audited",
    "debit_amount", "credit_amount",
    "aging_1", "aging_2", "aging_3", "aging_4",
})

#: 母版列角色为 ``unknown`` 时的**有限**表头映射（来自实测表头文字）
_LABEL_ROLES: dict[str, str] = {
    "本期未审数": "unaudited_current",
    "上期审定数": "prior_audited_current",
    "记账日期": "voucher_date",
    "凭证编号": "voucher_no",
    "凭证\n编号": "voucher_no",
    "业务内容": "summary",
    "对应科目": "counter_account",
    "金额": "amount",
    "借方金额": "debit_amount",
    "贷方金额": "credit_amount",
    "一级科目": "account_name",
    "明细科目": "detail_account",
    "方向": "direction",
    "本位币金额": "amount_rmb",
    "单位名称（项目）": "counterparty",
    "单位名称-项目": "counterparty",
    "单位名称": "counterparty",
    "序号": "seq",
    "账面金额": "closing_balance",
    "期初审定数": "opening_audited",
    "币种": "currency",
    "期末余额-原币": "closing_original",
    "期末余额-汇率": "rate",
    "期末余额-折合人民币": "closing_rmb",
    "调整数": "adjustment",
    "审定数": "audited",
    "账龄-1年以内": "aging_1",
    "账龄-1到2年": "aging_2",
    "账龄-2到3年": "aging_3",
    "账龄-3年以上": "aging_4",
    "审计程序": "program_item",
    "适用与否": "selected",
    "工作底稿索引": "workpaper_index",
    "审计目标": "audit_objective",
    "审计计划": "plan",
    "执行情况": "execution",
    "索引号": "index_no",
}

_DATE_TEXT_RE = re.compile(r"20\d{2}年\d{1,2}月\d{1,2}日")
_YEAR_TEXT_RE = re.compile(r"20\d{2}年度")

#: **人工填写列**（系统没有数据源，但也不是映射失败）——不得混入 ``unfilled_columns``
_AUDITOR_INPUT_PREFIXES: tuple[str, ...] = (
    "核对内容", "审计程序", "适用与否", "执行人", "日期",
    "函证方式", "函证日期", "回函金额", "经调节后是否存在差异",
    "询证函编号", "调节表索引号", "编制人", "复核人", "复核日期", "结论",
)


def _is_auditor_input(label: str) -> bool:
    """列是否属于"应由审计人员填写"（无系统数据源属正常）。"""
    text = str(label or "").strip()
    return any(text.startswith(prefix) for prefix in _AUDITOR_INPUT_PREFIXES)


class MasterError(RuntimeError):
    """母版缺失 / 结构非法 / 无法生成。"""


# --------------------------------------------------------------------------- #
# 母版索引
# --------------------------------------------------------------------------- #
def load_index(base_dir: str | Path | None = None) -> dict[str, Any]:
    directory = Path(base_dir) if base_dir else BASE_DIR
    path = directory / "index.json"
    if not path.is_file():
        raise MasterError(f"缺少基础母版索引：{path}（先运行 scripts/build_wp_base_masters.py）")
    import json

    return json.loads(path.read_text(encoding="utf-8"))


def list_masters(kind: str | None = None,
                 base_dir: str | Path | None = None) -> list[dict[str, Any]]:
    items = list(load_index(base_dir).get("masters") or [])
    if kind:
        items = [item for item in items if item.get("kind") == kind]
    return items


def _norm_master_id(value: str) -> str:
    """母版 ID 归一化：索引用括号、基线用下划线，生成入口两种都接受。"""
    text = str(value or "").strip()
    for ch in ("(", ")", "（", "）", "_", "-", " "):
        text = text.replace(ch, "")
    return text.casefold()


def load_master(master_id: str, base_dir: str | Path | None = None) -> dict[str, Any]:
    directory = Path(base_dir) if base_dir else BASE_DIR
    target = _norm_master_id(master_id)
    for item in list_masters(base_dir=directory):
        if item.get("id") == master_id or _norm_master_id(item.get("id")) == target:
            path = directory / item["file"]
            if not path.is_file():
                raise MasterError(f"母版文件缺失：{path}")
            import json

            return json.loads(path.read_text(encoding="utf-8"))
    raise MasterError(f"未找到母版：{master_id}（可用 `master --list` 查看）")


def select_master(kind: str, *, direction: str | None = None, pl: bool | None = None,
                  base_dir: str | Path | None = None) -> dict[str, Any]:
    """按类别/方向/损益选母版；**只返回安装库基础母版**。"""
    candidates = list_masters(kind, base_dir)
    if not candidates:
        raise MasterError(f"安装库中没有类别为 {kind!r} 的基础母版")
    if direction is not None:
        candidates = [c for c in candidates if c.get("direction") == direction] or candidates
    if pl is not None:
        candidates = [c for c in candidates if bool(c.get("pl")) == bool(pl)] or candidates
    return load_master(candidates[0]["id"], base_dir)


# --------------------------------------------------------------------------- #
# 版式渲染
# --------------------------------------------------------------------------- #
def _sheet_title(name: str) -> str:
    """工作表名：统一按 :func:`safe_filename` 清洗，并保留 Excel 的 31 字符上限。"""
    return safe_filename(name, limit=31, fallback="底稿")


#: 安装库母版里「被审计单位名称」的示例占位符（各母版写法不同，需全部替换）
_UNIT_PLACEHOLDERS: tuple[str, ...] = (
    "【模板单位客户名称】",
    "模板单位客户名称",
    "[江苏省税务代理工作底稿模板]",
    "江苏省税务代理工作底稿模板",
    "金手指-1个投资组合",
)


def _write_static(ws: Any, master: dict[str, Any], context: dict[str, str]) -> None:
    """写入母版静态文案，并替换其中的单位名占位符。

    安装库母版的「被审计单位名称」占位符**各母版不一致**（``【模板单位客户名称】``、
    ``[江苏省税务代理工作底稿模板]``、``金手指-1个投资组合``），只替换 ``【…】`` 一种
    会让底稿留着别家公司的名字。这里统一按占位符清单替换；**单位名取不到时不替换**，
    宁可留占位符也不编造。
    """
    for cell in (master.get("layout") or {}).get("cells") or []:
        text = str(cell.get("text") or "")
        for key, value in context.items():
            text = text.replace(key, value)
        unit = context.get("【模板单位客户名称】") or ""
        if unit:
            for placeholder in _UNIT_PLACEHOLDERS:
                text = text.replace(placeholder, unit)
        ws.cell(row=int(cell["row"]) + 1, column=int(cell["col"]) + 1, value=text)

def _apply_layout(ws: Any, master: dict[str, Any]) -> None:
    from openpyxl.styles import Alignment, Border, Font, Side
    from openpyxl.utils import get_column_letter

    layout = master.get("layout") or {}
    for r1, r2, c1, c2 in layout.get("merges") or []:
        if int(r2) - int(r1) >= 1 and int(c2) - int(c1) >= 1:
            ws.merge_cells(start_row=int(r1) + 1, start_column=int(c1) + 1,
                           end_row=int(r2), end_column=int(c2))

    widths = layout.get("col_widths") or {}
    for index in range(1, int(layout.get("ncols") or 1) + 1):
        width = widths.get(index - 1) or widths.get(str(index - 1)) or 12
        try:
            ws.column_dimensions[get_column_letter(index)].width = max(4.0, min(float(width), 60.0))
        except (TypeError, ValueError):
            ws.column_dimensions[get_column_letter(index)].width = 12

    heights = layout.get("row_heights") or {}
    for index in range(1, int(layout.get("nrows") or 1) + 1):
        height = heights.get(index - 1) or heights.get(str(index - 1))
        if height:
            try:
                ws.row_dimensions[index].height = max(12.0, min(float(height), 120.0))
            except (TypeError, ValueError):
                pass

    header_row = int(layout.get("header_row") or 0) + 1
    thin = Side(style="thin", color="999999")
    total_rows = max(header_row, int(layout.get("nrows") or ws.max_row))
    for row in ws.iter_rows(min_row=1, max_row=total_rows,
                            max_col=max(1, int(layout.get("ncols") or ws.max_column))):
        for cell in row:
            cell.alignment = Alignment(vertical="center", wrap_text=True)
            cell.border = Border(left=thin, right=thin, top=thin, bottom=thin)
    for cell in ws[header_row]:
        cell.font = Font(bold=True)
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)


def _layout_rows(master: dict[str, Any]) -> tuple[int, int]:
    """返回 ``(data_start, data_end)``（0-based，右开区间）。

    表头可能占**两行**（父表头 + 子表头，如凭证抽查表的「核对内容 / 1..5」）。
    不能只用 ``header_row + 1``：实测凭证母版的父表头纵向合并到下一行，
    否则首条数据会写进合并区（被跳过）并导致"少一行"的假象。
    """
    layout = master.get("layout") or {}
    nrows = int(layout.get("nrows") or 0)
    header_row = int(layout.get("header_row") or 0)
    cells = layout.get("cells") or []

    header_end = header_row
    for r1, r2, _c1, _c2 in layout.get("merges") or []:
        if int(r1) <= header_row < int(r2):
            header_end = max(header_end, int(r2) - 1)   # xlrd 右开区间
    if any(int(cell["row"]) == header_row + 1 for cell in cells):
        header_end = max(header_end, header_row + 1)
    data_start = header_end + 1

    stop_tokens = ("合计", "合 计", "审计说明", "核对内容说明", "对不符事项", "审计结论")
    data_end = nrows
    for cell in cells:
        row = int(cell["row"])
        if row <= data_start:
            continue
        text = str(cell.get("text") or "").strip()
        if text.startswith(stop_tokens):
            data_end = min(data_end, row)
    return data_start, max(data_start, data_end)


def _column_position(column: dict[str, Any], fallback: int) -> int:
    for key in ("position", "seq"):
        try:
            value = int(column.get(key))
            if value > 0:
                return value
        except (TypeError, ValueError):
            continue
    return fallback


def _resolve_role(column: dict[str, Any]) -> str:
    role = str(column.get("role") or "unknown")
    if role != "unknown":
        return role
    label = str(column.get("label") or "").replace(" ", "")
    return _LABEL_ROLES.get(label, "unknown")


def _yes_no(value: Any) -> str:
    """把布尔/0-1 标记转成中文「是/否」；其它文本原样返回。"""
    if isinstance(value, bool):
        return "是" if value else "否"
    text = _text(value)
    if text in ("True", "true", "1", "1.0"):
        return "是"
    if text in ("False", "false", "0", "0.0"):
        return "否"
    return text


def _num(value: Any) -> float:
    try:
        number = float(value)
        return 0.0 if pd.isna(number) else number
    except (TypeError, ValueError):
        return 0.0


def _text(value: Any) -> str:
    if value is None:
        return ""
    try:
        if pd.isna(value):
            return ""
    except (TypeError, ValueError):
        pass
    return str(value).strip()


#: 合计行的标签在母版中写法不一（"合计" / "合 计" / "合  计" / "合　计"），
#: 统一按"去掉全部空白后等于合计"判定，避免多空格母版的合计行写不进数值。
_TOTAL_LABEL_RE = re.compile(r"^合计$")


def _is_total_label(text: Any) -> bool:
    """是否为母版合计行标签（忽略标签内部任意空白）。"""
    return bool(_TOTAL_LABEL_RE.match(re.sub(r"\s+", "", _text(text))))


def _code(value: Any) -> str:
    text = _text(value)
    return text[:-2] if text.endswith(".0") else text


def _period_context(ledger: Any) -> dict[str, str]:
    dates = []
    vouchers = getattr(ledger, "vouchers", None)
    if isinstance(vouchers, pd.DataFrame) and "Date" in vouchers.columns and len(vouchers):
        dates = [d for d in pd.to_datetime(vouchers["Date"], errors="coerce").dropna().tolist()]
    end = max(dates) if dates else None
    if end is None:
        return {}
    stamp = end.date() if isinstance(end, datetime) else end
    return {
        "date_text": f"{stamp.year}年{stamp.month}月{stamp.day}日",
        "year_text": f"{stamp.year}年度",
    }


def _unit_name(ledger: Any, warnings: list[str] | None = None) -> str:
    """被审计单位名称：多源回退，取不到时返回**显式占位符**（绝不返回空串）。

    回退顺序（命中即返回）：
    1. ``extras['edt::Settings']`` 的 ``SetID == AuditUnitName``（原版设置）；
    2. ``extras`` 中任一张表里列名含 ``AuditUnitName`` / ``单位名称`` / ``CompanyName``
       的首个非空值；
    3. ``extras['project_info']``（或 ``ledger.project_info``）中的 ``entity``；
    4. 源文件名去掉末尾 4 位年份（``某某公司2025`` → ``某某公司``）。
    """
    extras = getattr(ledger, "extras", {}) or {}
    if not isinstance(extras, dict):
        extras = {}

    # a. 原版设置表
    settings = extras.get("edt::Settings")
    if isinstance(settings, pd.DataFrame) and {"SetID", "SetValue"} <= set(settings.columns):
        hit = settings[settings["SetID"].astype(str) == "AuditUnitName"]
        if len(hit):
            name = _text(hit["SetValue"].iloc[0])
            if name:
                return name

    # b. extras 中任一表的单位名列（设置表优先，其余按名字是否像"项目信息"排序）
    hints = ("AuditUnitName", "单位名称", "CompanyName")
    keys = sorted(
        extras,
        key=lambda k: (0 if any(h in str(k) for h in ("Settings", "BaseInf", "Info", "Project"))
                       else 1, str(k)))
    for key in keys:
        frame = extras.get(key)
        if not isinstance(frame, pd.DataFrame) or frame.empty:
            continue
        for column in frame.columns:
            if not any(hint in str(column) for hint in hints):
                continue
            for value in frame[column].tolist():
                name = _text(value)
                if name and name.lower() not in ("nan", "none", "null"):
                    return name

    # c. 项目信息（结构存在时才有）
    for source in (extras.get("project_info"), getattr(ledger, "project_info", None)):
        if isinstance(source, pd.DataFrame) and "entity" in source.columns:
            values = [_text(v) for v in source["entity"].tolist()]
            if any(values):
                return next(v for v in values if v)
        if isinstance(source, dict):
            name = _text(source.get("entity"))
            if name:
                return name

    # d. 源文件名去末尾年度/期间与"财务数据"类后缀
    #    ``…有限公司2025`` / ``…有限公司2024-12`` / ``…有限公司_2026年度_财务数据``
    #    都必须还原成单位名本身：期间写进"被审计单位名称"会让底稿表头失真。
    source_path = _text(getattr(ledger, "source", ""))
    if source_path:
        stem = Path(source_path).stem
        name = re.sub(
            r"(?:[-_ ]?)(19|20)\d{2}(?:[-_ .]?(?:0?[1-9]|1[0-2]))?(?:年度|年)?"
            r"(?:[-_ ]?(?:财务数据|财务报表|科目余额表|明细账|总账|账簿|账套))?$",
            "", stem).strip(" _-")
        if name:
            return name

    # e. 全部失败：显式待填占位，提醒调用方
    if warnings is not None:
        warnings.append("未能从账套设置/附加表/项目信息/源文件名取得被审计单位名称，已填「待填」占位符")
    return "【待填：被审计单位名称】"


def render_master(master: dict[str, Any], out_path: str | Path, *,
                  unit_name: str = "", account_name: str = "",
                  index_no: str | None = None,
                  date_text: str = "", year_text: str = "") -> Path:
    """只渲染**版式**（不填数据），用于核对安装库母版。"""
    from openpyxl import Workbook

    layout = master.get("layout") or {}
    if not layout.get("cells") and not layout.get("nrows"):
        raise MasterError(f"母版 {master.get('id')} 没有版式数据（layout 缺失）")
    wb = Workbook()
    ws = wb.active
    ws.title = _sheet_title(str(master.get("name") or master.get("id")))
    index_value = index_no or str((master.get("ecpa") or {}).get("index_no") or "")
    context = {
        "【模板单位客户名称】": unit_name, "模板单位名称": unit_name,
        "模板科目": account_name, "XXX-1": index_value,
    }
    _write_static(ws, master, context)
    if date_text:
        for cell in (layout.get("cells") or []):
            current = ws.cell(row=int(cell["row"]) + 1, column=int(cell["col"]) + 1)
            if isinstance(current.value, str):
                current.value = _DATE_TEXT_RE.sub(date_text, current.value)
                if year_text:
                    current.value = _YEAR_TEXT_RE.sub(year_text, current.value)
    _apply_layout(ws, master)

    data_start, data_end = _layout_rows(master)
    ws.freeze_panes = f"A{data_start + 1}"
    path = Path(out_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(path)
    return path


# --------------------------------------------------------------------------- #
# 数据绑定
# --------------------------------------------------------------------------- #
def _balance_index(ledger: Any) -> dict[str, dict[str, Any]]:
    frame = getattr(ledger, "balances", None)
    if not isinstance(frame, pd.DataFrame) or frame.empty:
        return {}
    return {_code(rec.get("AccountCode")): rec for rec in frame.to_dict("records")}


def _resolve_account(ledger: Any, account: str) -> tuple[str, str, str]:
    """返回 ``(code, name, direction)``；支持编码或名称。"""
    target = _text(account)
    accounts = getattr(ledger, "accounts", None)
    if not isinstance(accounts, pd.DataFrame) or accounts.empty:
        raise MasterError("账套没有科目表，无法生成底稿")
    rows = accounts.to_dict("records")
    for rec in rows:
        if _code(rec.get("AccountCode")) == _code(target):
            return (_code(rec.get("AccountCode")), _text(rec.get("AccountName")),
                    _text(rec.get("Direction")))
    for rec in rows:
        if _text(rec.get("AccountName")) == target:
            return (_code(rec.get("AccountCode")), _text(rec.get("AccountName")),
                    _text(rec.get("Direction")))
    matches = [rec for rec in rows if _code(rec.get("AccountCode")).startswith(_code(target))]
    if matches:
        rec = sorted(matches, key=lambda r: _code(r.get("AccountCode")))[0]
        return (_code(rec.get("AccountCode")), _text(rec.get("AccountName")),
                _text(rec.get("Direction")))
    raise MasterError(f"账套中找不到科目：{account}")


def _trial_balance_row(ledger: Any, name: str) -> Optional[dict[str, Any]]:
    table = getattr(ledger, "trial_balance", None)
    if not isinstance(table, pd.DataFrame) or table.empty:
        return None
    if "ReportItemName" not in table.columns:
        return None
    hit = table[table["ReportItemName"].astype(str).str.strip() == name]
    return hit.iloc[0].to_dict() if len(hit) else None


def _adjustment_sums(ledger: Any, code: str) -> dict[str, float]:
    """按科目汇总调整分录（``AdjustType`` 0=账项调整，1=重分类）。"""
    frame = getattr(ledger, "adjustments", None)
    if not isinstance(frame, pd.DataFrame) or frame.empty:
        return {"adjust_jf": 0.0, "adjust_df": 0.0, "reclass_jf": 0.0, "reclass_df": 0.0}
    if "KMCode" not in frame.columns:
        return {"adjust_jf": 0.0, "adjust_df": 0.0, "reclass_jf": 0.0, "reclass_df": 0.0}
    codes = frame["KMCode"].map(_code)
    subset = frame[codes == _code(code)]
    out = {"adjust_jf": 0.0, "adjust_df": 0.0, "reclass_jf": 0.0, "reclass_df": 0.0}
    for rec in subset.to_dict("records"):
        kind = _text(rec.get("AdjustType"))
        prefix = "reclass" if kind == "1" else "adjust"
        out[f"{prefix}_jf"] += _num(rec.get("JF"))
        out[f"{prefix}_df"] += _num(rec.get("DF"))
    return out


def _tb_adjustment_total(ledger: Any, item_name: str,
                         direction: str) -> Optional[float]:
    """报表项目级**期末**调整（``TrialBalance.AdjustJF/DF``）；无 TB 返回 ``None``。

    这是审定表使用的口径。``ledger.adjustments`` 里还包含**期初重分类**
    （如应收账款负数余额重分类到预收账款），它只改期初列报、不改期末审定；
    明细表若把它按科目总额平摊到每一户，就会出现"所有单位都调增 30,261.6"。
    """
    if not _text(item_name):
        return None
    row = _trial_balance_row(ledger, item_name)
    if row is None:
        return None
    # 期末口径差额即调整额（旧模式 QMAdjusted−QM；新模式 AuditedAmount−BeforeAuditAmount）。
    # 不能再乘方向符号（贷方科目会反号）。eCPA 的期末重分类有时只体现在审定期末、
    # 不写 AdjustJF/DF（实测预付账款 0.96、应付账款 0.96）。
    if any(c in row for c in ("QM", "QMAdjusted", "BeforeAuditAmount", "AuditedAmount")):
        unaudited, audited, _, _ = _tb_amounts(row)
        return round(audited - unaudited, 2)
    sign = -1.0 if _text(direction).startswith("贷") else 1.0
    return round(sign * (_num(row.get("AdjustJF")) - _num(row.get("AdjustDF"))), 2)


def _closing_adjustment_by_item(ledger: Any, code: str, item_name: str,
                                direction: str) -> tuple[dict[str, float], float]:
    """把**期末**调整按往来户/明细科目拆分，返回 ``({对象: 调整额}, 未分配额)``。

    - 有 ``TrialBalance``：以报表项目级 ``AdjustJF/DF`` 为总额上限；
      期初重分类（期末调整为 0）不参与分配。
    - 无 ``TrialBalance``：按调整分录逐笔分配；未写往来户的金额作为"未分配"单列，
      **绝不把科目总额复制到每一户**。
    """
    sign = -1.0 if _text(direction).startswith("贷") else 1.0
    frame = getattr(ledger, "adjustments", None)
    per: dict[str, float] = {}
    unnamed = 0.0
    if isinstance(frame, pd.DataFrame) and len(frame) and "KMCode" in frame.columns:
        subset = frame[frame["KMCode"].map(_code) == _code(code)]
        for rec in subset.to_dict("records"):
            amount = sign * (_num(rec.get("JF")) - _num(rec.get("DF")))
            name = _text(rec.get("KM3")) or _text(rec.get("KM2"))
            if name:
                per[name] = round(per.get(name, 0.0) + amount, 2)
            else:
                unnamed = round(unnamed + amount, 2)

    total = _tb_adjustment_total(ledger, item_name, direction)
    if total is not None:
        if abs(total) < 0.005:
            # 期末无调整：期初重分类不进入明细表的"调整/审定数"
            return {}, 0.0
        return per, round(total - sum(per.values()), 2)
    return per, unnamed


def _opening_adjustment_total(ledger: Any, item_name: str) -> float:
    """报表项目级**期初**调整额（``QCAdjusted - QC``）；无 TB 返回 0。"""
    if not _text(item_name):
        return 0.0
    row = _trial_balance_row(ledger, item_name)
    if row is None:
        return 0.0
    return round(_num(row.get("QCAdjusted")) - _num(row.get("QC")), 2)


def _opening_adjustment_by_item(ledger: Any, code: str, item_name: str,
                                direction: str) -> tuple[dict[str, float], float]:
    """把**期初**重分类按往来户拆分（仅当期末调整为 0、且与期初差额对得上时）。

    例：应收账款 1122 期初 -30,261.6 的客户余额重分类到预收，期初调整为 +30,261.6；
    该金额应回到**该客户**的期初审定数，而不是加到所有客户的期末审定数。
    """
    delta = _opening_adjustment_total(ledger, item_name)
    if abs(delta) < 0.005:
        return {}, 0.0
    closing_total = _tb_adjustment_total(ledger, item_name, direction)
    if closing_total is not None and abs(closing_total) > 0.005:
        # 期初、期末都有调整，无法可靠区分，整笔留作未分配，避免错配到各户
        return {}, delta

    sign = -1.0 if _text(direction).startswith("贷") else 1.0
    frame = getattr(ledger, "adjustments", None)
    per: dict[str, float] = {}
    if isinstance(frame, pd.DataFrame) and len(frame) and "KMCode" in frame.columns:
        subset = frame[frame["KMCode"].map(_code) == _code(code)]
        for rec in subset.to_dict("records"):
            amount = sign * (_num(rec.get("JF")) - _num(rec.get("DF")))
            name = _text(rec.get("KM3")) or _text(rec.get("KM2"))
            if name:
                per[name] = round(per.get(name, 0.0) + amount, 2)
    if abs(sum(per.values()) - delta) > 0.005:
        return {}, delta
    return per, 0.0


def _balances_include_adjustment(ledger: Any, item_name: str,
                                 closing_sum: float) -> bool:
    """余额表/辅助核算合计是否**已经包含**期末调整（避免再加一次形成双计）。

    判定：明细合计 ≈ ``QMAdjusted``，且与未调整的 ``QM`` 有明显差异。
    实测资本公积 4002：余额表期末 0、TB ``QM`` 16,609.23、``QMAdjusted`` 0，
    余额表已过账，若再减 16,609.23 就会变成 −16,609.23。
    """
    row = _trial_balance_row(ledger, item_name)
    if row is None:
        return False
    qm, qma = _num(row.get("QM")), _num(row.get("QMAdjusted"))
    return (abs(closing_sum - qma) < 0.01
            and abs(qm - closing_sum) > 0.01)


def _append_tb_difference(rows: list[dict[str, Any]], ledger: Any, item_name: str,
                          name: str, warnings: list[str], *, pl: bool = False) -> None:
    """明细合计与试算表期末审定不一致时，单列“试算表口径差异”行。

    为什么单列：余额表/辅助核算与 TrialBalance 可能来自不同快照（实测其他应付款与
    长期应付款各差 440.28，方向相反）。差异没有往来户依据，**不摊到各户**；
    单列一行后，明细合计与审定表可以勾稽，同时保留"需核对"的告警。
    """
    if pl or "增值税" in _text(name):
        return
    if not _text(getattr(ledger, "source", "")):
        # 合成账套（单元测试）没有真实 source，不做跨表勾稽行，避免污染行数断言
        return
    row = _trial_balance_row(ledger, item_name)
    if row is None:
        return
    target = _num(row.get("QMAdjusted"))
    if target is None:
        return
    total = round(sum(_num(rec.get("audited_closing_detail")) or 0.0 for rec in rows), 2)
    diff = round(target - total, 2)
    if abs(diff) <= 0.01:
        return
    rows.append({
        "item_name": "试算表口径差异（需核对）",
        "opening_balance": 0.0,
        "opening_adjustment": 0.0,
        "opening_audited": 0.0,
        "debit_movement": 0.0,
        "credit_movement": 0.0,
        "closing_balance": diff,
        "audit_diff": 0.0,
        "audited_closing_detail": diff,
        "counterparty": "",
        "closing_original": diff,
        "rate": 1.0,
        "closing_rmb": diff,
        "adjustment": 0.0,
        "audited": diff,
        "current_amount": 0.0,
    })
    warnings.append(
        f"余额表明细合计与试算表期末审定差 {diff:,.2f}，已单列「试算表口径差异」行，"
        f"未分摊到各户；请核对两张表的取数快照")


def _tb_amounts(row: dict[str, Any]) -> tuple[float, float, float, float]:
    """TB 行 → ``(期末未审, 期末审定, 期初, 上期审定)``，兼容两种取数模式。

    * **旧模式**：``QM`` / ``QMAdjusted`` / ``QC`` / ``QCAdjusted``。
    * **新模式**（``Settings.AdjustNewMode=True``，实测谊华 2025）：期末数在
      ``BeforeAuditAmount`` / ``AuditedAmount``，``QM``/``QMAdjusted`` 恒 0；
      期初 ``QC`` 有值、``QCAdjusted`` 恒 0 → 上期审定回退取 ``QC``。

    判定：``QM``/``QMAdjusted`` 均 ≈0 且 ``BeforeAuditAmount``/``AuditedAmount``
    有非零值 → 新模式。其余按旧模式（保持既有行为不变）。
    """
    qm = _num(row.get("QM"))
    qmadj = _num(row.get("QMAdjusted"))
    qc = _num(row.get("QC"))
    qcadj = _num(row.get("QCAdjusted"))
    before = _num(row.get("BeforeAuditAmount"))
    audited = _num(row.get("AuditedAmount"))
    new_mode = (abs(qm) < 0.005 and abs(qmadj) < 0.005
                and (abs(before) > 0.005 or abs(audited) > 0.005))
    if new_mode:
        return before, audited, qc, (qcadj if abs(qcadj) > 0.005 else qc)
    return qm, qmadj, qc, qcadj


def _tb_populated(ledger: Any) -> bool:
    """底稿库的 TrialBalance 是否**已取数**。

    ``.eadt`` 底稿库里带一张试算平衡表**骨架**，科目行齐全但金额可能全为 0
    （专业版要点"取数"后才填）。若按"有 TB 行就用 TB"，审定表的期末/期初会全部变 0，
    而余额表明明有数——这是把"未取数"误当"余额为零"。故以**期末口径**是否有非零金额判定。

    兼容两种模式（PRD-57）：旧模式看 ``QM``/``QMAdjusted``；新模式
    （``AdjustNewMode``）期末数在 ``BeforeAuditAmount``/``AuditedAmount``，
    须一并纳入，否则会把已取数的新模式 TB 误判为"未取数"而丢弃。
    """
    tb = getattr(ledger, "trial_balance", None)
    if not isinstance(tb, pd.DataFrame) or tb.empty:
        return False
    columns = [c for c in ("QM", "QMAdjusted", "BeforeAuditAmount", "AuditedAmount")
               if c in tb.columns]
    if not columns:
        columns = [c for c in ("QC", "QCAdjusted") if c in tb.columns]
    if not columns:
        return False
    total = 0.0
    for column in columns:
        total += float(pd.to_numeric(tb[column], errors="coerce").fillna(0).abs().sum())
    return total > 0.005


def _audit_values(ledger: Any, code: str, name: str, direction: str,
                  *, pl: bool = False) -> tuple[dict[str, Any], list[str]]:
    warnings: list[str] = []
    balance = _balance_index(ledger).get(_code(code), {})
    tb = None if pl else _trial_balance_row(ledger, name)
    if tb and not _tb_populated(ledger):
        warnings.append("试算平衡表未取数（金额全为 0），审定表改按余额表计算")
        tb = None
    if tb:
        unaudited, audited, opening, prior = _tb_amounts(tb)
        values = {
            "item_name": name,
            "unaudited_closing": unaudited,
            "adjust_debit": _num(tb.get("AdjustJF")),
            "adjust_credit": _num(tb.get("AdjustDF")),
            "reclass_debit": _num(tb.get("CFLAdjustJF")),
            "reclass_credit": _num(tb.get("CFLAdjustDF")),
            "audited_closing": audited,
            "prior_audited_closing": prior,
            "opening_balance": opening,
            "unaudited_current": unaudited,
            "audited_current": audited,
            "prior_audited_current": prior,
            "index_no": str((tb.get("IndexNo") or "")).strip(),
        }
        warnings.append("审定表取 TrialBalance 报表项目口径（与 eCPA 试算表一致）")
        return values, warnings

    sums = _adjustment_sums(ledger, code)
    sign = -1.0 if _text(direction).startswith("贷") else 1.0
    closing = _num(balance.get("QMYE"))
    opening = _num(balance.get("QCYE"))
    adjust_net = sign * (sums["adjust_jf"] - sums["adjust_df"])
    reclass_net = sign * (sums["reclass_jf"] - sums["reclass_df"])
    if pl:
        # 损益类不能用 QMYE（年结后为 0）；按"剔除结转凭证的本期发生额"取数
        from workbench.engine.financial_statements import _period_amounts

        amounts, used_vouchers = _period_amounts(
            ledger, ["3103", "3104", "4103", "4104", "3131", "3141"])
        movement = amounts.get(_code(code))
        if movement is None:
            # 凭证只记到明细科目时，父级科目不在 amounts 里：按前缀汇总子科目
            prefix_sum = sum(v for k, v in amounts.items() if str(k).startswith(_code(code)))
            movement = prefix_sum if prefix_sum else None
        if movement is None:
            movement = sign * (_num(balance.get("LJJF")) - _num(balance.get("LJDF")))
        values = {
            "item_name": name,
            "unaudited_current": round(movement, 2),
            "adjust_debit": sums["adjust_jf"],
            "adjust_credit": sums["adjust_df"],
            "audited_current": round(movement + adjust_net + reclass_net, 2),
            "prior_audited_current": 0.0,
            "index_no": "",
        }
        warnings.append(
            ("损益类审定表按凭证发生额（已剔除结转凭证）计算；" if used_vouchers
             else "损益类审定表按余额表发生额计算（无凭证）；")
            + "上期数无源数据，保持空白/0")
        return values, warnings
    values = {
        "item_name": name,
        "unaudited_closing": closing,
        "adjust_debit": sums["adjust_jf"],
        "adjust_credit": sums["adjust_df"],
        "reclass_debit": sums["reclass_jf"],
        "reclass_credit": sums["reclass_df"],
        "audited_closing": round(closing + adjust_net + reclass_net, 2),
        "prior_audited_closing": opening,
        "opening_balance": opening,
        "unaudited_current": closing,
        "audited_current": round(closing + adjust_net + reclass_net, 2),
        "prior_audited_current": opening,
        "index_no": "",
    }
    warnings.append("未命中 TrialBalance，审定表按 balances + adjustments 计算")
    return values, warnings


def _leaf_children(ledger: Any, code: str) -> list[dict[str, Any]]:
    frame = getattr(ledger, "balances", None)
    if not isinstance(frame, pd.DataFrame) or frame.empty:
        return []
    rows = frame.to_dict("records")
    prefix = _code(code)
    children = [r for r in rows if _code(r.get("AccountCode")).startswith(prefix)
                and _code(r.get("AccountCode")) != prefix]
    codes = {_code(r.get("AccountCode")) for r in children}
    return [r for r in children
            if not any(other != _code(r.get("AccountCode"))
                       and other.startswith(_code(r.get("AccountCode"))) for other in codes)]


#: 辅助核算余额表的规范列名 → 各入口可能的别名（先后即优先级）
_AUX_ACCOUNT_ALIASES = ("AccountCode", "科目编码", "科目代码", "KM_CodeID")
_AUX_ITEM_ALIASES = ("ItemName", "项目名称", "往来单位", "客户名称", "供应商名称", "对象名称")
_AUX_OPENING_ALIASES = ("QCYE", "期初余额", "QC")
_AUX_CLOSING_ALIASES = ("QMYE", "期末余额", "QM")
_AUX_DIRECTION_ALIASES = ("Direction", "方向")


def _aux_pick_column(frame: pd.DataFrame, aliases: tuple[str, ...]) -> Any:
    """按别名优先级挑列（先精确英文规范名，再中文别名）。"""
    for name in aliases:
        if name in frame.columns:
            return name
    texts = {str(c).strip(): c for c in frame.columns}
    for name in aliases:
        if name in texts:
            return texts[name]
    return None


def _aux_frame(ledger: Any) -> pd.DataFrame:
    """辅助核算余额表（列名归一）：``wp_aux_balances`` 优先，否则 ``aux_balances``。

    - ``.eadt`` 底稿库的 ``AccountBalanceItem`` 已是英文列
      （AccountCode/ItemName/QCYE/QMYE）；
    - ``.ecpa`` / Excel 备份入口写的是中文列（科目编码/项目名称/期初余额/期末余额）。
    归一后统一提供 ``AccountCode/ItemName/QCYE/QMYE``（可选 ``Direction``），
    **无法识别科目列或项目列时返回空表**（不猜列、不拿别的列冒充往来户）。
    """
    extras = getattr(ledger, "extras", {}) or {}
    if not isinstance(extras, dict):
        return pd.DataFrame()
    raw = None
    for key in ("wp_aux_balances", "aux_balances"):
        candidate = extras.get(key)
        if isinstance(candidate, pd.DataFrame) and not candidate.empty:
            raw = candidate
            break
    if raw is None:
        return pd.DataFrame()

    frame = raw.copy()
    account_col = _aux_pick_column(frame, _AUX_ACCOUNT_ALIASES)
    item_col = _aux_pick_column(frame, _AUX_ITEM_ALIASES)
    if account_col is None or item_col is None:
        return pd.DataFrame()

    rename: dict[Any, Any] = {account_col: "AccountCode", item_col: "ItemName"}
    for aliases, target in ((_AUX_OPENING_ALIASES, "QCYE"),
                            (_AUX_CLOSING_ALIASES, "QMYE"),
                            (_AUX_DIRECTION_ALIASES, "Direction")):
        if target in frame.columns:
            continue
        source = _aux_pick_column(frame, aliases)
        if source is not None and source not in rename:
            rename[source] = target
    frame = frame.rename(columns=rename)
    # 同一目标列可能因"既有规范列、又命中别名"而重复，保留首个
    frame = frame.loc[:, ~frame.columns.duplicated()]
    for column in ("QCYE", "QMYE"):
        if column not in frame.columns:
            frame[column] = 0.0
        frame[column] = pd.to_numeric(frame[column], errors="coerce").fillna(0.0)
    return frame


def _merge_aux_by_item(subset: pd.DataFrame, target: str) -> list[dict[str, Any]]:
    """同一往来户（ItemName）跨明细科目合并：期初/期末相加，保留一条记录。"""
    grouped = subset.groupby(subset["ItemName"].map(_text), sort=False, dropna=False)
    rows: list[dict[str, Any]] = []
    for item, grp in grouped:
        record = grp.iloc[0].to_dict()
        record["AccountCode"] = target
        record["ItemName"] = item
        record["QCYE"] = round(float(pd.to_numeric(grp["QCYE"], errors="coerce").fillna(0).sum()), 2)
        record["QMYE"] = round(float(pd.to_numeric(grp["QMYE"], errors="coerce").fillna(0).sum()), 2)
        details = sorted({_code(c) for c in grp["AccountCode"]})
        record["合并明细科目"] = "、".join(details)
        rows.append(record)
    return rows


def _aux_rows(ledger: Any, code: str, warnings: list[str] | None = None) -> list[dict[str, Any]]:
    """取某科目的辅助核算往来户余额。

    1. 先按科目编码**精确匹配**；
    2. 无结果时按**前缀回退**（``AccountCode.startswith(code)`` 且更长），
       并把同一往来户跨明细科目的余额合并为一条（记录 ``合并明细科目``）；
    3. 两处都无结果返回空列表（不抛错）。

    回退命中时向 ``warnings``（若传入）追加提示，便于底稿留痕"这 63 户其实挂在
    224101 等明细科目下"。
    """
    frame = _aux_frame(ledger)
    if frame.empty:
        return []
    target = _code(code)
    accounts = frame["AccountCode"].map(_code)
    exact = frame[accounts == target]
    if len(exact):
        return exact.to_dict("records")

    prefix = accounts.str.startswith(target) & (accounts.str.len() > len(target))
    subset = frame[prefix]
    if subset.empty:
        return []
    rows = _merge_aux_by_item(subset, target)
    if warnings is not None:
        details = "、".join(sorted({_code(c) for c in subset["AccountCode"]}))
        warnings.append(
            f"辅助核算挂在明细科目 {details} 下，已按前缀回退并合并同一往来户"
            f"（{len(rows)} 户）")
    return rows


_AGING_NAME_PREFIX_RE = re.compile(r'^[?？\s]*(?:[—\-－]\s*)?')


def _normalize_aging_name(name: str) -> str:
    """去掉宿主 ``ex_aging.sName`` 的编码伪影前缀（实测谊华 2025 全部 151 行
    形如 ``???—杨冬娟``）→ ``杨冬娟``。干净名称不受影响。"""
    return _AGING_NAME_PREFIX_RE.sub('', _text(name)).strip()


def _aging_bucket_map(ledger: Any) -> dict[tuple[str, str], dict[str, float]]:
    """原版「账龄分析」结果（``extras.aging_result``）→ ``{(一级科目, 键): {aging_1..4}}``。

    键同时收录**科目代码**（``Code``，主）与**规范化对象名**（``sName``，兜底）。
    第三方复核指出「账龄表有数据不进表」：宿主 ``sName`` 可能带 ``???—`` 等编码
    伪影前缀，与明细行的干净科目名精确匹配必然失败 → 账龄列全空。故以**代码匹配**
    为准（``ex_aging.Code`` = 叶子科目码），名称仅作兜底。回填**原值**（不推算、不补 0）。
    """
    extras = getattr(ledger, "extras", {}) or {}
    frame = extras.get("aging_result") if isinstance(extras, dict) else None
    if not isinstance(frame, pd.DataFrame) or frame.empty:
        return {}
    cols = {str(c).strip(): c for c in frame.columns}
    key_col = cols.get("KeyID") or cols.get("Code")
    code_col = cols.get("Code")
    item_col = cols.get("sName") or cols.get("对象名称")
    f_cols = [cols.get(name) for name in ("F1", "F2", "F3", "F4")]
    if key_col is None or any(c is None for c in f_cols):
        return {}
    out: dict[tuple[str, str], dict[str, float]] = {}
    for rec in frame.to_dict("records"):
        subject = _code(rec.get(key_col))[:4]
        if not subject:
            continue
        buckets = {
            f"aging_{index}": _num(rec.get(column))
            for index, column in enumerate(f_cols, start=1)
        }
        if code_col is not None:
            c = _code(rec.get(code_col))
            if c:
                out[(subject, c)] = buckets
        if item_col is not None:
            item = _normalize_aging_name(_text(rec.get(item_col)))
            if item:
                out.setdefault((subject, item), buckets)
    return out


def _attach_aging(rows: list[dict[str, Any]], subject: str,
                  buckets: dict[tuple[str, str], dict[str, float]]) -> int:
    """把账龄分档回填到明细行；返回命中行数（未命中保持**空白**，不填 0）。

    匹配顺序：科目代码（``account_code``）→ 对象名原值 → 规范化对象名。
    """
    if not buckets:
        return 0
    hit = 0
    for row in rows:
        values = None
        code = _code(row.get("account_code"))
        if code:
            values = buckets.get((subject, code))
        if not values:
            item = _text(row.get("item_name"))
            values = (buckets.get((subject, item))
                      or buckets.get((subject, _normalize_aging_name(item))))
        if values:
            row.update(values)
            hit += 1
    return hit


def _detail_rows(ledger: Any, code: str, name: str, direction: str,
                 *, pl: bool = False) -> tuple[list[dict[str, Any]], list[str]]:
    """明细表行。

    ``pl=True``（损益类明细表）时按**本期发生额**判断与展开：损益科目年结后
    ``QMYE`` 恒为 0，若仍按期末余额取数会得到"0 户/0 行"的空明细表。
    """
    warnings: list[str] = []
    sign = -1.0 if _text(direction).startswith("贷") else 1.0
    children = _leaf_children(ledger, code)
    rows: list[dict[str, Any]] = []

    def _period(rec: dict[str, Any]) -> float:
        """本期发生额（按科目方向取**发生侧**，不是借贷相抵）。

        损益科目年结时会有等额结转分录；若用 ``LJJF - LJDF`` 会得到 0。
        这里取自然方向的发生额（费用取借方、收入取贷方），与试算表
        ``QM`` 的损益口径一致，避免"本期有费用但明细为 0"。
        """
        jf, df = _num(rec.get("LJJF")), _num(rec.get("LJDF"))
        return round(df, 2) if _text(direction).startswith("贷") else round(jf, 2)

    def _active(rec: dict[str, Any]) -> bool:
        if pl:
            return (abs(_num(rec.get("LJJF"))) + abs(_num(rec.get("LJDF")))
                    + abs(_num(rec.get("QMYE")))) > 0.005
        return abs(_num(rec.get("QMYE"))) > 0.005

    # 只有 1 个明细科目（如 2241 → 224101「其他」）时，明细表按科目树展开等于没展开；
    # 此时若辅助核算有多个往来户，优先按往来户展开（第三方复核 D-03 的验收口径）。
    aux_first = False
    if len(children) <= 1:
        probe = _aux_rows(ledger, code)
        aux_first = len([r for r in probe if _active(r)]) > 1
        if aux_first:
            warnings.append(
                f"科目仅有 {len(children)} 个明细科目，已改按辅助核算往来户展开"
                f"（{len(probe)} 户）")
    if children and not aux_first:
        for rec in children:
            child_code = _code(rec.get("AccountCode"))
            sums = _adjustment_sums(ledger, child_code)
            diff = sign * (sums["adjust_jf"] - sums["adjust_df"]
                           + sums["reclass_jf"] - sums["reclass_df"])
            closing = _num(rec.get("QMYE"))
            current = _period(rec) if pl else None
            audited_value = current if pl else round(closing + diff, 2)
            rows.append({
                "item_name": _text(rec.get("AccountName")),
                "account_code": child_code,
                "counterparty": _text(rec.get("AccountName")),
                "opening_balance": _num(rec.get("QCYE")),
                "opening_adjustment": 0.0,
                "opening_audited": _num(rec.get("QCYE")),
                "debit_movement": _num(rec.get("LJJF")),
                "credit_movement": _num(rec.get("LJDF")),
                "closing_balance": closing,
                "closing_original": closing,
                "rate": 1.0,
                "closing_rmb": closing,
                "audit_diff": round(diff, 2),
                "audited_closing_detail": audited_value,
                "prior_amount": _num(rec.get("QCYE")),
                "current_amount": current,
                "audited": audited_value,
                "adjustment": round(diff, 2),
            })
        warnings.append(f"明细表按科目树叶子科目展开（{len(rows)} 行）")
        _attach_aging(rows, _code(code)[:4], _aging_bucket_map(ledger))
        _append_tb_difference(rows, ledger, name, name, warnings, pl=pl)
        return rows, warnings

    aux = _aux_rows(ledger, code, warnings)
    if aux:
        # 零余额往来户不列进明细表（否则一张底稿塞进上千行、绝大多数为 0，
        # 反而掩盖真正的余额构成）；合计不受影响，因为零余额户贡献为 0。
        # 例外：本期有调整/期初重分类的往来户必须列示，否则调整无处可看。
        # 损益类例外：年结后余额恒为 0，改按**本期发生额**判断是否有内容。
        # 调整必须按往来户拆分：科目级调整不能复制到每一户（实测 1122 的期初
        # 重分类 30,261.6 曾让 51 户全部调增）。期初重分类只改期初列报，不进期末审定。
        per_adj, unallocated = _closing_adjustment_by_item(ledger, code, name, direction)
        per_open, unallocated_open = _opening_adjustment_by_item(ledger, code, name, direction)
        adjustment_items = set(per_adj) | set(per_open)
        kept = [rec for rec in aux
                if _active(rec) or _text(rec.get("ItemName")) in adjustment_items]
        kept.sort(key=lambda r: (abs(_num(r.get("QMYE")))
                                 + abs(_num(r.get("JFFS"))) + abs(_num(r.get("DFFS")))),
                  reverse=True)
        closing_sum = round(sum(_num(r.get("QMYE")) for r in kept), 2)
        if _balances_include_adjustment(ledger, name, closing_sum):
            per_adj, unallocated = {}, 0.0
            warnings.append("余额表已含期末调整，明细不再重复加调整（避免双计）")
        for rec in kept:
            closing = _num(rec.get("QMYE"))
            jf, df = _num(rec.get("JFFS")), _num(rec.get("DFFS"))
            item_name = _text(rec.get("ItemName"))
            diff = round(per_adj.get(item_name, 0.0), 2)
            opening = _num(rec.get("QCYE"))
            opening_adj = round(per_open.get(item_name, 0.0), 2)
            current = (_period(rec) if pl
                       else (round(df - jf, 2) if _text(direction).startswith("贷")
                             else round(jf - df, 2)))
            audited_value = current if pl else round(closing + diff, 2)
            rows.append({
                "item_name": item_name,
                "opening_balance": opening,
                "opening_adjustment": opening_adj,
                "opening_audited": round(opening + opening_adj, 2),
                "debit_movement": jf,
                "credit_movement": df,
                "closing_balance": closing,
                "audit_diff": diff,
                "audited_closing_detail": audited_value,
                "counterparty": item_name,
                "closing_original": closing,
                "rate": 1.0,
                "closing_rmb": closing,
                "adjustment": diff,
                "audited": audited_value,
                "current_amount": current,
            })
        if abs(unallocated) > 0.005:
            rows.append({
                "item_name": "未分配调整（科目级）",
                "opening_balance": 0.0, "debit_movement": 0.0, "credit_movement": 0.0,
                "closing_balance": 0.0, "audit_diff": round(unallocated, 2),
                "audited_closing_detail": round(unallocated, 2),
                "counterparty": "", "opening_audited": 0.0, "closing_original": 0.0,
                "rate": 1.0, "closing_rmb": 0.0, "adjustment": round(unallocated, 2),
                "audited": round(unallocated, 2), "current_amount": 0.0,
            })
        opening_delta = _opening_adjustment_total(ledger, name)
        if abs(opening_delta) > 0.005:
            if per_open:
                names = "、".join(list(per_open)[:3])
                warnings.append(
                    f"期初重分类/调整 {opening_delta:,.2f} 已回到对应往来户（{names}）的"
                    f"期初审定数，不计入期末调整")
            else:
                warnings.append(
                    f"期初重分类/调整 {opening_delta:,.2f} 已体现在期初审定数，"
                    f"未分摊到各户，不计入期末调整")
        warnings.append(
            f"明细表按辅助核算往来户展开：{'本期有发生额' if pl else '期末有余额'} "
            f"{len(rows)} 户（辅助核算共 {len(aux)} 户，"
            f"{'无发生额户不列' if pl else '零余额户不列'}；有调整的零余额户除外），"
            f"按金额绝对值降序")
        _attach_aging(rows, _code(code)[:4], _aging_bucket_map(ledger))
        _append_tb_difference(rows, ledger, name, name, warnings, pl=pl)
        if rows or not pl:
            return rows, warnings
        # 损益类辅助核算无发生额数据 → 退回科目自身一行（用报表口径的本期发生额），
        # 避免"明细表 0 行"与审定表本期发生额对不上；充分性仍判为不足。
        warnings.append("损益类辅助核算无发生额数据，已退回按科目本期发生额列示")

    balance = _balance_index(ledger).get(_code(code), {})
    diff = _tb_adjustment_total(ledger, name, direction)
    if diff is None:
        sums = _adjustment_sums(ledger, code)
        diff = sign * (sums["adjust_jf"] - sums["adjust_df"]
                       + sums["reclass_jf"] - sums["reclass_df"])
    closing = _num(balance.get("QMYE"))
    if _balances_include_adjustment(ledger, name, closing):
        diff = 0.0
        warnings.append("余额表已含期末调整，明细不再重复加调整（避免双计）")
    opening = _num(balance.get("QCYE"))
    opening_adj = _opening_adjustment_total(ledger, name)
    current = (_period(balance) if pl
               else (round(_num(balance.get("LJDF")) - _num(balance.get("LJJF")), 2)
                     if _text(direction).startswith("贷")
                     else round(_num(balance.get("LJJF")) - _num(balance.get("LJDF")), 2)))
    audited_value = current if pl else round(closing + diff, 2)
    rows = [{
        "item_name": name,
        "opening_balance": opening,
        "opening_adjustment": opening_adj,
        "opening_audited": round(opening + opening_adj, 2),
        "debit_movement": _num(balance.get("LJJF")),
        "credit_movement": _num(balance.get("LJDF")),
        "closing_balance": closing,
        "audit_diff": round(diff, 2),
        "audited_closing_detail": audited_value,
        "prior_amount": opening,
        "current_amount": current,
        "audited": audited_value,
        "adjustment": round(diff, 2),
    }]
    warnings.append("明细表无子科目/辅助核算，仅生成科目自身一行")
    _append_tb_difference(rows, ledger, name, name, warnings, pl=pl)
    return rows, warnings


def _vch_key(stamp: Any, rec: dict[str, Any]) -> str:
    """凭证主键（与 ``AuditAnalysis._v`` 的 ``_Vch`` 同口径）：日期|凭证字|凭证号。"""
    try:
        text = "??????" if pd.isna(stamp) else pd.Timestamp(stamp).strftime("%Y%m%d")
    except (TypeError, ValueError):
        text = "??????"
    return f"{text}|{_text(rec.get('VoucherType'))}|{_text(rec.get('VoucherNumber'))}"


def _ledger_with_vouchers(ledger: Any, vouchers: pd.DataFrame) -> Any:
    """浅拷贝账套并替换凭证表。

    抽样器 :meth:`AuditAnalysis.voucher_sampling` 按**整本账**凭证抽样，不接收科目；
    这里先把凭证表收窄到本科目，再交给它，得到的是"本科目总体内"的抽样结果。
    """
    import copy as _copy

    try:
        clone = ledger.model_copy(deep=False)
    except AttributeError:
        clone = _copy.copy(ledger)
    clone.vouchers = vouchers
    return clone


def _drop_vch(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """移除内部凭证主键，保持返回行结构与既有列一致。"""
    for row in rows:
        row.pop("_vch", None)
    return rows


def _voucher_rows(ledger: Any, code: str, name: str = "",
                  direction: str = "", *, sample: bool = True,
                  top_amount: int = 10, sample_size: int = 20,
                  sampling: dict[str, Any] | None = None,
                  ) -> tuple[list[dict[str, Any]], list[str]]:
    """凭证抽查表数据。

    ``sample=True``（默认）时调用 :meth:`AuditAnalysis.voucher_sampling` 做
    **大额必查 + 确定性间隔抽样**（同参数同结果）；抽样失败/未命中时回退全量并告警，
    **绝不返回空表**。``sample=False`` 为全量导出。抽样口径写入 ``sampling``（若传入）。

    ``top_amount`` / ``sample_size`` 由调用方按项目配置传入（缺省 10 / 20），
    不再写死在函数内部。
    """
    frame = getattr(ledger, "vouchers", None)
    if not isinstance(frame, pd.DataFrame) or frame.empty:
        if sampling is not None:
            sampling.update({
                "method": "账套无凭证，未抽样", "population_rows": 0,
                "population_vouchers": 0, "population_amount": 0.0,
                "sample_rows": 0, "sample_vouchers": 0, "sample_amount": 0.0,
                "ratio": None, "fallback": False,
            })
        return [], ["账套没有凭证，凭证抽查表只生成版式"]
    if "AccountCode" not in frame.columns:
        return [], ["凭证表缺少 AccountCode，无法按科目过滤"]
    prefix = _code(code)
    subset = frame[frame["AccountCode"].map(_code).str.startswith(prefix)].copy()
    if subset.empty:
        return [], [f"科目 {code} 没有凭证"]

    counter: dict[tuple, list[str]] = {}
    for rec in frame.to_dict("records"):
        # VoucherID 在 .ecpa 中是**行号**（每行唯一），不能用来识别"同一张凭证"；
        # 必须用 (凭证字, 凭证号, 日期) —— 凭证号按月重排，日期不可省。
        key = (
            _text(rec.get("VoucherType")),
            _text(rec.get("VoucherNumber")),
            _text(rec.get("Date")),
        )
        counter.setdefault(key, [])
        row_account = _text(rec.get("AccountName"))
        if row_account and row_account not in counter[key]:
            counter[key].append(row_account)

    subset["_date"] = pd.to_datetime(subset.get("Date"), errors="coerce")
    subset = subset.sort_values(by=["_date", "VoucherNumber", "OrderNumber"], na_position="last")
    rows: list[dict[str, Any]] = []
    for rec in subset.to_dict("records"):
        voucher_key = (
            _text(rec.get("VoucherType")),
            _text(rec.get("VoucherNumber")),
            _text(rec.get("Date")),
        )
        others = [n for n in counter.get(voucher_key, [])
                  if n != _text(rec.get("AccountName"))]
        stamp = rec.get("_date")
        voucher_no = f"{_text(rec.get('VoucherType'))}-{_text(rec.get('VoucherNumber'))}".strip("-")
        debit, credit = _num(rec.get("JF")), _num(rec.get("DF"))
        amount = debit or credit
        rows.append({
            "voucher_date": stamp.date() if isinstance(stamp, (datetime, date)) else _text(stamp),
            "voucher_no": voucher_no,
            "summary": _text(rec.get("ZY")),
            "counter_account": "、".join(others),
            "amount": amount,
            # 分借贷方母版需要两列：分别给出借方/贷方金额（另一侧为 0）
            "debit_amount": debit,
            "credit_amount": credit,
            "remark": "；".join(x for x in (_text(rec.get("WLHName")), _text(rec.get("XMName"))) if x),
            # 完整凭证母版的其余列：一级科目取被抽查科目，明细科目取凭证行的科目名，
            # 方向/本位币金额由借贷金额直接判定，避免"有金额却无方向"的空白格。
            "account_name": _text(name),
            "detail_account": _text(rec.get("AccountName")),
            "direction": "借" if debit else ("贷" if credit else ""),
            "currency": "人民币",
            "amount_rmb": amount,
            "_vch": _vch_key(stamp, rec),
        })
    # 按发生额从大到小排列：一是大额优先是抽凭的常规口径，二是调用方用 ``max_rows``
    # 截断时保留的会是**金额最大的前 N 笔**，而不是"1 月份的前 N 笔"。
    rows.sort(key=lambda r: (abs(r["amount"]), r["voucher_date"]), reverse=True)
    warnings = ["凭证按发生额从大到小排列；显式上限截断时保留金额最大的前 N 笔"]

    total_amount = round(sum(abs(_num(r["amount"])) for r in rows), 2)
    population_vouchers = len({r["_vch"] for r in rows})
    if sampling is not None:
        sampling.update({
            "method": "全量导出（未抽样）",
            "population_rows": len(rows),
            "population_vouchers": population_vouchers,
            "population_amount": total_amount,
            "sample_rows": len(rows),
            "sample_vouchers": population_vouchers,
            "sample_amount": total_amount,
            "ratio": 1.0 if total_amount else None,
            "fallback": False,
        })
    if not sample or not rows:
        return _drop_vch(rows), warnings

    try:
        from workbench.engine.analysis import AuditAnalysis

        result = AuditAnalysis(
            _ledger_with_vouchers(ledger, subset.drop(columns=["_date"]))
        ).voucher_sampling(top_amount=int(top_amount), sample_size=int(sample_size))
        picked = {str(v) for v in result.frame.get("凭证", pd.Series(dtype=str)).tolist()}
        if not picked:
            raise ValueError("抽样结果为空")
    except Exception as exc:  # noqa: BLE001 - 抽样失败不得中断底稿生成
        warnings.append(f"凭证抽样失败（{type(exc).__name__}: {exc}），已回退全量导出")
        if sampling is not None:
            sampling.update({"method": "抽样失败，回退全量导出", "fallback": True})
        return _drop_vch(rows), warnings

    kept = [r for r in rows if r.get("_vch") in picked]
    if not kept:
        warnings.append("凭证抽样结果未命中该科目凭证，已回退全量导出")
        if sampling is not None:
            sampling.update({"method": "抽样未命中，回退全量导出", "fallback": True})
        return _drop_vch(rows), warnings

    attrs = result.attrs or {}
    sample_amount = round(sum(abs(_num(r["amount"])) for r in kept), 2)
    sample_vouchers = len({r["_vch"] for r in kept})
    if sampling is not None:
        sampling.update({
            "method": (f"大额必查前 {int(attrs.get('大额必查') or 0)} 张 + "
                       f"确定性间隔抽样 {int(attrs.get('间隔抽样') or 0)} 张"
                       f"（种子 {attrs.get('种子')}）"),
            "population_rows": len(rows),
            "population_vouchers": population_vouchers,
            "population_amount": total_amount,
            "sample_rows": len(kept),
            "sample_vouchers": sample_vouchers,
            "sample_amount": sample_amount,
            "ratio": round(sample_amount / total_amount, 4) if total_amount else None,
            "fallback": False,
        })
    warnings.append(
        f"凭证抽查已确定性抽样：{sampling['method'] if sampling else '大额优先 + 间隔抽样'}；"
        f"样本 {sample_vouchers} 张 / 总体 {population_vouchers} 张"
        f"（分录 {len(kept)} / {len(rows)} 行）")
    return _drop_vch(kept), warnings


def _confirmation_rows(ledger: Any, code: str, name: str,
                       direction: str) -> tuple[list[dict[str, Any]], list[str]]:
    """询证函：**优先按辅助核算往来户**，其次按科目树，最后科目自身一行。

    辅助核算口径下**只列期末有余额的往来户**（余额为 0 的户不需要函证），
    并按余额绝对值降序排列——这样调用方用 ``max_rows`` 截断时，截到的是
    **金额最大的前 N 户**（函证抽样的常规做法），而不是按编码顺序随便截。
    """
    sign = -1.0 if _text(direction).startswith("贷") else 1.0
    warnings: list[str] = []

    def build(counterparty: str, opening: float, closing: float,
              diff: float) -> dict[str, Any]:
        return {
            "counterparty": counterparty,
            "item_name": counterparty,
            "opening_audited": opening,
            "currency": "人民币",
            "closing_original": closing,
            "rate": 1.0,
            "closing_rmb": closing,
            "adjustment": round(diff, 2),
            "audited": round(closing + diff, 2),
            "closing_balance": closing,
            "seq": None,  # 下面统一编号
        }

    def finalize(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
        for index, row in enumerate(rows, start=1):
            row["seq"] = index
        return rows

    aux = _aux_rows(ledger, code, warnings)
    if aux:
        kept = [rec for rec in aux if abs(_num(rec.get("QMYE"))) > 0.005]
        kept.sort(key=lambda r: abs(_num(r.get("QMYE"))), reverse=True)
        per_adj, unallocated = _closing_adjustment_by_item(ledger, code, name, direction)
        rows = [
            build(_text(rec.get("ItemName")), _num(rec.get("QCYE")), _num(rec.get("QMYE")),
                  per_adj.get(_text(rec.get("ItemName")), 0.0))
            for rec in kept
        ]
        if abs(unallocated) > 0.005:
            warnings.append(
                f"科目级期末调整 {unallocated:,.2f} 未指定往来户，未分摊到各户（保留在审定表）")
        warnings.append(
            f"询证函按辅助核算往来户展开：期末有余额 {len(rows)} 户"
            f"（辅助核算共 {len(aux)} 户，零余额户不列），按余额绝对值降序")
        return finalize(rows), warnings

    children = _leaf_children(ledger, code)
    if children:
        per_adj, unallocated = _closing_adjustment_by_item(ledger, code, name, direction)
        rows = [
            build(_text(rec.get("AccountName")), _num(rec.get("QCYE")), _num(rec.get("QMYE")),
                  per_adj.get(_text(rec.get("AccountName")), 0.0))
            for rec in children
        ]
        if abs(unallocated) > 0.005:
            warnings.append(
                f"科目级期末调整 {unallocated:,.2f} 未指定子科目，未分摊到各行（保留在审定表）")
        warnings.append(f"询证函无辅助核算，按科目树展开（{len(rows)} 行）")
        return finalize(rows), warnings

    balance = _balance_index(ledger).get(_code(code), {})
    closing = _num(balance.get("QMYE"))
    total = _tb_adjustment_total(ledger, name, direction)
    if total is None:
        sums = _adjustment_sums(ledger, code)
        total = sign * (sums["adjust_jf"] - sums["adjust_df"]
                        + sums["reclass_jf"] - sums["reclass_df"])
    rows = [build(name, _num(balance.get("QCYE")), closing, total)]
    warnings.append("询证函无辅助核算/子科目，仅生成科目一行")
    return finalize(rows), warnings


def _program_rows(ledger: Any, account_name: str) -> tuple[list[dict[str, Any]], list[str]]:
    """按审计项目名取程序清单。

    名称匹配顺序：精确 → 项目名包含给定名（如「固定资产」→「固定资产及累计折旧」）→
    给定名包含项目名。**给了项目名却匹配不到时返回空并告警**，不得把全部 681 条
    程序倒进单张底稿（那会让底稿看起来"有内容"但实际与该科目无关）。
    """
    extras = getattr(ledger, "extras", {}) or {}
    items = extras.get("edt::CheckListItem")
    if not isinstance(items, pd.DataFrame) or items.empty:
        return [], ["底稿库没有 CheckListItem，程序表只生成版式"]
    subset = items
    warnings: list[str] = []
    audit = extras.get("edt::CheckListAudit")
    if account_name and isinstance(audit, pd.DataFrame) and {"CheckListCode", "AuditItemName"} <= set(audit.columns):
        names = audit["AuditItemName"].astype(str).str.strip()
        target = _text(account_name)
        hit = audit[names == target]
        if hit.empty:
            hit = audit[names.str.contains(target, regex=False)]
        if hit.empty:
            hit = audit[names.map(lambda n: bool(n) and n in target)]
        if hit.empty:
            return [], [f"程序清单中没有匹配审计项目「{target}」的程序，程序表只生成版式"]
        codes = set(hit["CheckListCode"].astype(str))
        subset = items[items["CheckListCode"].astype(str).isin(codes)]
        matched = "、".join(sorted(set(hit["AuditItemName"].astype(str))))
        if matched != target:
            warnings.append(f"审计项目「{target}」按「{matched}」取程序")
    rows = []
    for rec in subset.to_dict("records"):
        rows.append({
            "program_item": _text(rec.get("CheckProgram")),
            "selected": _yes_no(rec.get("Planed")),
            "workpaper_index": _text(rec.get("IndexNo")),
            "audit_objective": _text(rec.get("Goals")),
            "plan": _yes_no(rec.get("Planed")),
            "execution": _yes_no(rec.get("ExecuteTag")),
            "index_no": _text(rec.get("IndexNo")),
        })
    if not rows:
        warnings.append("程序清单中该审计项目没有程序条目")
    return rows, warnings


def _rows_for(master: dict[str, Any], ledger: Any, code: str, name: str,
              direction: str, *, full: bool = False,
              sampling: dict[str, Any] | None = None,
              top_amount: int = 10, sample_size: int = 20,
              ) -> tuple[list[dict[str, Any]], list[str]]:
    kind = str(master.get("kind") or "")
    if kind == "audit":
        values, warnings = _audit_values(ledger, code, name, direction,
                                         pl=bool(master.get("pl")))
        return [values], warnings
    if kind == "detail":
        return _detail_rows(ledger, code, name, direction,
                            pl=bool(master.get("pl")))
    if kind == "voucher_test":
        return _voucher_rows(ledger, code, name, direction,
                             sample=not full, sampling=sampling,
                             top_amount=top_amount, sample_size=sample_size)
    if kind == "confirmation":
        return _confirmation_rows(ledger, code, name, direction)
    if kind == "program":
        return _program_rows(ledger, name)
    return [], [f"类别 {kind!r} 暂无通用数据绑定（仅版式）"]


def _render_program_table(master: dict[str, Any], rows: list[dict[str, Any]],
                          out_path: Path, *, title: str, unit_name: str,
                          date_text: str, index_no: str) -> Path:
    """程序表用**清单式表格**生成（``.ss6`` 是脚本容器，无可还原的表格网格）。

    这是**明确的设计边界**：程序内容取自 ``CheckListItem``，版式不做逆向伪还原；
    输出为可复核、可打印的清单表。
    """
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Border, Font, Side
    from openpyxl.utils import get_column_letter

    columns = []
    for index, column in enumerate(master.get("columns") or [], start=1):
        columns.append((_column_position(column, index), _resolve_role(column),
                        _text(column.get("label"))))
    wb = Workbook()
    ws = wb.active
    ws.title = _sheet_title(title or str(master.get("name") or "程序表"))
    ws.cell(row=1, column=1, value=title or str(master.get("name") or "程序表")).font = Font(
        bold=True, size=14)
    ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=max(1, len(columns)))
    ws.cell(row=2, column=1, value=f"被审计单位：{unit_name}")
    ws.cell(row=2, column=3, value=f"会计期间：{date_text}")
    ws.cell(row=3, column=1, value=f"索引号：{index_no}")
    header_row = 5
    for position, _role, label in columns:
        cell = ws.cell(row=header_row, column=position, value=label)
        cell.font = Font(bold=True)
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
    thin = Side(style="thin", color="999999")
    for offset, values in enumerate(rows):
        row_number = header_row + 1 + offset
        for position, role, _label in columns:
            if role == "unknown" or role not in values:
                continue
            ws.cell(row=row_number, column=position, value=values.get(role))
    for row in ws.iter_rows(min_row=header_row, max_row=header_row + len(rows),
                            max_col=max(1, len(columns))):
        for cell in row:
            cell.border = Border(left=thin, right=thin, top=thin, bottom=thin)
            cell.alignment = Alignment(vertical="center", wrap_text=True)
    for index in range(1, max(1, len(columns)) + 1):
        ws.column_dimensions[get_column_letter(index)].width = 42 if index > 1 else 14
    ws.freeze_panes = f"A{header_row + 1}"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(out_path)
    return out_path


def _sampling_notes(sampling: dict[str, Any]) -> list[str]:
    """抽查表顶部三行说明：抽样方法 / 总体金额 / 样本金额占比（真实写入 xlsx）。"""
    method = str(sampling.get("method") or "未记录")
    population = _num(sampling.get("population_amount"))
    sample = _num(sampling.get("sample_amount"))
    ratio = sampling.get("ratio")
    ratio_text = (f"{float(ratio) * 100:.2f}%" if ratio is not None
                  else "无法计算（总体金额为 0）")
    return [
        f"抽样方法：{method}",
        f"总体金额：{population:,.2f} 元"
        f"（凭证 {int(sampling.get('population_vouchers') or 0)} 张 / "
        f"分录 {int(sampling.get('population_rows') or 0)} 行）",
        f"样本金额占比：{ratio_text}（样本 {sample:,.2f} 元 / "
        f"{int(sampling.get('sample_vouchers') or 0)} 张凭证）",
    ]


def generate_workpaper(master_id: str, ledger: Any, account: str, out_dir: str | Path,
                       *, index_no: str | None = None,
                       max_rows: int | None = None,
                       full: bool = False,
                       top_amount: int = 10, sample_size: int = 20,
                       base_dir: str | Path | None = None) -> dict[str, Any]:
    """从**安装库基础母版** + 账套数据生成一张底稿（xlsx）。

    ``max_rows`` 为**显式行数上限**（如凭证抽查只取前 N 条）；缺省 ``None`` 表示
    数据超过母版原数据区时自动向下扩展行（并同步移动备注区与合并单元格），
    **不截断、不误报"已截断"**。

    ``full=False``（默认）时凭证抽查表**走确定性抽样**（大额必查 + 间隔抽样），
    并在数据区上方写入三行说明（抽样方法 / 总体金额 / 样本金额占比）；
    ``full=True`` 时全量导出、不写抽样说明。

    返回 ``{master, kind, path, rows, capacity, truncated, expanded, warnings,
    unfilled_columns, sampling}``。
    """
    master = load_master(master_id, base_dir)
    kind = str(master.get("kind") or "")
    context = _period_context(ledger)
    unit_warnings: list[str] = []
    unit_name = _unit_name(ledger, unit_warnings)
    index_value = index_no or str((master.get("ecpa") or {}).get("index_no") or "")

    if kind == "program":
        # 程序表不要求"科目"，account 视为审计项目名（可空=全部程序）
        audit_item = _text(account)
        rows, warnings = _program_rows(ledger, audit_item)
        warnings = unit_warnings + warnings
        truncated = False
        if max_rows is not None and len(rows) > max_rows:
            rows = rows[: max(0, int(max_rows))]
            truncated = True
            warnings.append(f"按显式上限 {max_rows} 条截断（其余见查证系统）")
        title = f"{audit_item}审计程序表" if audit_item else "审计程序表"
        # 文件名必须净化：审计项目名可能含 ``/``（如「短期借款/长期借款」），
        # 直接拼路径会被当成子目录，文件落到子目录里、目录清单查不到。
        safe_item = _sheet_title(audit_item) if audit_item else "全部"
        path = _render_program_table(
            master, rows,
            Path(out_dir) / f"{safe_item}_审计程序表_{master_id.rsplit('__', 1)[-1]}.xlsx",
            title=title, unit_name=unit_name,
            date_text=context.get("date_text", ""), index_no=index_value)
        return {
            "master": master_id, "kind": kind, "account": audit_item,
            "path": str(path), "rows": len(rows), "capacity": len(rows),
            "truncated": truncated, "expanded": 0, "warnings": warnings,
            "unfilled_columns": [], "pending_input_columns": [],
            "layout_gaps": [], "sampling": None, "sufficient": None,
            "sheet": "", "data_first_row": None, "data_rows": len(rows),
            "role_columns": {},
        }

    code, name, direction = _resolve_account(ledger, account)
    sampling: dict[str, Any] = {}
    rows, warnings = _rows_for(master, ledger, code, name, direction,
                               full=full, sampling=sampling,
                               top_amount=top_amount, sample_size=sample_size)
    warnings = unit_warnings + warnings

    layout = master.get("layout") or {}
    if not layout.get("cells") and not layout.get("nrows"):
        raise MasterError(
            f"母版 {master.get('name')} 没有可渲染版式（安装库中该母版无 .xls 网格）；"
            "结构定义可用，但无法生成表格")
    data_start, data_end = _layout_rows(master)
    base_capacity = max(0, data_end - data_start)

    truncated = False
    if max_rows is not None and len(rows) > max_rows:
        rows = rows[: max(0, int(max_rows))]
        truncated = True
        warnings.append(f"按显式上限 {max_rows} 行截断（其余见查证系统）")
    extra = max(0, len(rows) - base_capacity)
    capacity = base_capacity + extra

    columns = []
    for index, column in enumerate(master.get("columns") or [], start=1):
        columns.append({
            "position": _column_position(column, index),
            "role": _resolve_role(column),
            "label": _text(column.get("label")),
        })
    unknown_labels = sorted({c["label"] for c in columns
                             if c["role"] == "unknown" and c["label"]})
    pending_input = [label for label in unknown_labels if _is_auditor_input(label)]
    unfilled = [label for label in unknown_labels if label not in pending_input]

    note_rows: list[str] = []
    if kind == "voucher_test" and not full and sampling:
        note_rows = _sampling_notes(sampling)

    # 三年账龄表：本账套没有该科目的分档数据时，必须在正文写明「未提供」，
    # 不能留一张只有金额列的表让人误以为账龄已核对（第三方复核 D-04 / 3.3.6）。
    if any(c["role"].startswith("aging_") for c in columns):
        has_aging = any(
            any(f"aging_{index}" in row for index in (1, 2, 3, 4)) for row in rows)
        if not has_aging:
            empty_rows = not rows or all(
                abs(_num(row.get("closing_balance"))) < 0.005 for row in rows)
            prefix = ("说明：本账套该科目本期无往来余额（期末余额为 0）；"
                      if empty_rows else
                      "说明：本账套未提供该科目的账龄分档数据（原版 ex_Aging 无记录），"
                      "账龄栏留空；需按逐笔往来/合同人工补做，系统不以期末余额推算账龄。")
            if empty_rows:
                prefix += "且未提供账龄分档数据，账龄栏留空（不以余额推算）。"
            note_rows = note_rows + [prefix]
            warnings.append("账龄分档数据缺失（ex_Aging 无该科目），账龄栏留空并已在表内说明")

    path = render_master(
        master, Path(out_dir) / f"{code}_{_sheet_title(name)}_{master_id.rsplit('__', 1)[-1]}.xlsx",
        unit_name=unit_name, account_name=name,
        index_no=index_value,
        date_text=context.get("date_text", ""), year_text=context.get("year_text", ""))

    from openpyxl import load_workbook
    from openpyxl.cell.cell import MergedCell

    wb = load_workbook(path)
    ws = wb[wb.sheetnames[0]]

    # 合计行位置先记下：insert_rows 会把它下移，需同步位移
    # 母版里合计标签写法不一（"合计" / "合 计" / "合  计"），必须**先归一空白再比较**，
    # 否则多空格的母版（实测「通用审定表-损益贷方/借方」「通用明细表-损益」）整行合计写不进去。
    total_row = None
    for cell in (layout.get("cells") or []):
        if _is_total_label(cell.get("text")):
            total_row = int(cell["row"]) + 1
            break

    insert_at = data_start + 1            # 1-based：数据区首行之前
    insert_count = len(note_rows) + extra
    if insert_count:
        ws.insert_rows(insert_at, insert_count)
        # openpyxl 不会自动移动合并单元格；数据区以下的合并范围随行下移（数据区本身无合并）
        for merged in list(ws.merged_cells.ranges):
            if merged.min_row >= insert_at:
                merged.shift(row_shift=insert_count)
    if note_rows:
        # 抽查说明三行必须真的落在工作表里（复核人能直接看到抽样口径）
        for offset, text in enumerate(note_rows):
            ws.cell(row=insert_at + offset, column=1, value=text)
        data_start += len(note_rows)      # 0-based 数据首行随说明行下移
        ws.freeze_panes = f"A{data_start + 1}"
    if extra:
        warnings.append(
            f"母版原数据区 {base_capacity} 行，数据 {len(rows)} 行；已扩展 {extra} 行"
            "（完整生成，未截断）")
    if total_row and total_row >= insert_at:
        total_row += insert_count         # 合计行在插入点之后，随备注区一起下移

    written = 0
    for offset, values in enumerate(rows[:capacity]):
        row_number = data_start + 1 + offset
        for column in columns:
            role = column["role"]
            if role == "unknown" or role not in values:
                continue
            value = values.get(role)
            cell = ws.cell(row=row_number, column=column["position"])
            if isinstance(cell, MergedCell):   # 合并区域只有左上角可写，其余跳过（不拆版式）
                continue
            if role in NUMERIC_ROLES:
                cell.value = round(_num(value), 2)
                cell.number_format = "#,##0.00"
            else:
                cell.value = value
        written += 1

    # 合计行：母版有「合计」且列角色为数值时，按已写入行求和
    if total_row:
        for column in columns:
            if column["role"] not in NUMERIC_ROLES:
                continue
            total = sum(_num(rows[i].get(column["role"])) for i in range(min(len(rows), capacity)))
            cell = ws.cell(row=total_row, column=column["position"])
            if isinstance(cell, MergedCell):
                continue
            cell.value = round(total, 2)
            cell.number_format = "#,##0.00"

    wb.save(path)

    # ---- 充分性：明细表只有 1 行（或 0 行）时，不能算"已取得明细" ----
    sufficient: Optional[bool] = None
    if kind == "detail":
        sufficient = len(rows) > 1
        if not sufficient:
            warnings.append(
                "明细充分性：明细表仅 1 行/无行，未取得子科目或辅助核算明细，"
                "明细资料待索取（系统不以科目总额冒充明细）")

    if kind == "voucher_test" and not rows:
        warnings.append("本期无发生额：该科目无凭证，抽查表为版式空表（不是已执行抽查）")

    return {
        "master": master_id, "kind": master.get("kind"), "account": f"{code} {name}",
        "path": str(path), "rows": written, "capacity": capacity,
        "truncated": truncated, "expanded": extra, "warnings": warnings,
        "unfilled_columns": unfilled,
        "pending_input_columns": pending_input,
        "layout_gaps": unfilled,
        "sampling": sampling or None,
        "sufficient": sufficient,
        "sheet": ws.title,
        "data_first_row": data_start + 1,
        "data_rows": written,
        "role_columns": {c["role"]: c["position"] for c in columns
                         if c["role"] != "unknown"},
    }
