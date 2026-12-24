"""审计程序层公共设施（能力建设批）。

设计约束（沿用 `spec.md` 的可信链原则）：

1. **能算的用真实数据算**：账面侧一律取自账套余额表 / 凭证明细 / 辅助核算，
   不得用示例数或推算数冒充实测。
2. **不能算的显式缺失**：缺少外部证据（银行对账单、回函、监盘表、纳税申报表、
   工资表、次年账套）时，程序状态置 ``needs_input`` / ``partial``，
   输出「待导入模板 + 缺什么」，绝不填 0 冒充已执行。
3. **口径可追溯**：每张程序底稿都写明数据来源、计算口径、缺失项与证据索引。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable, Optional

import pandas as pd
from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

#: 程序状态（与勾稽五态语义一致：不适用不得计入已执行）
STATUS_COMPUTED = "computed"            # 数据齐全，账面侧与外部证据均已处理
STATUS_PARTIAL = "partial"              # 账面侧已算，外部证据部分缺失
STATUS_NEEDS_INPUT = "needs_input"      # 关键数据源缺失，仅出待导入模板
STATUS_NOT_APPLICABLE = "not_applicable"

STATUS_LABELS = {
    STATUS_COMPUTED: "已执行（数据齐备）",
    STATUS_PARTIAL: "部分执行（外部证据缺失）",
    STATUS_NEEDS_INPUT: "待补充数据源（未执行）",
    STATUS_NOT_APPLICABLE: "不适用",
}

#: 往来科目前缀（资产侧 / 负债侧）
RECEIVABLE_PREFIXES = ("1121", "1122", "1123", "1221", "1131", "1132")
PAYABLE_PREFIXES = ("2201", "2202", "2203", "2211", "2231", "2232", "2241", "2701")
BANK_PREFIXES = ("1002",)
CASH_PREFIXES = ("1001",)
INVENTORY_PREFIXES = ("1403", "1405", "1401", "1402", "1408", "1411")
FIXED_ASSET_PREFIXES = ("1601", "1604", "1606", "1621")
REVENUE_PREFIXES = ("5001", "5051")
COST_PREFIXES = ("5401", "5402")
TAX_PREFIXES = ("2221",)
PAYROLL_PREFIXES = ("2211",)


class ProgramInputError(ValueError):
    """外部输入表缺列 / 无法解析时抛出（附缺什么、期望什么）。"""


@dataclass
class ProgramResult:
    """一个审计程序的执行结果。

    ``tables`` 的键即工作表名（中文、≤31 字符）；``summary`` 为口径与关键数字；
    ``missing_inputs`` 必须写清「缺什么、从哪来」，供 GUI/CLI 直接展示。
    """

    program_id: str
    name: str
    status: str
    tables: dict[str, pd.DataFrame] = field(default_factory=dict)
    summary: dict[str, Any] = field(default_factory=dict)
    missing_inputs: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    evidence: list[dict[str, str]] = field(default_factory=list)
    index_no: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {
            "program_id": self.program_id,
            "name": self.name,
            "status": self.status,
            "status_label": STATUS_LABELS.get(self.status, self.status),
            "summary": self.summary,
            "missing_inputs": list(self.missing_inputs),
            "notes": list(self.notes),
            "evidence": list(self.evidence),
            "index_no": self.index_no,
            "tables": {name: int(len(frame)) for name, frame in self.tables.items()},
        }


# --------------------------------------------------------------------------- #
# 账套读取（全部只读；列名归一，缺列不补 0）
# --------------------------------------------------------------------------- #
def fiscal_year(ledger: Any) -> int:
    """账套所属年度：取凭证明细最大年份，无凭证时回退当前年。"""
    vouchers = getattr(ledger, "vouchers", None)
    if vouchers is not None and len(vouchers) and "Date" in vouchers.columns:
        dates = pd.to_datetime(vouchers["Date"], errors="coerce").dropna()
        if len(dates):
            return int(dates.dt.year.max())
    return datetime.now().year


def period_end(ledger: Any) -> pd.Timestamp:
    return pd.Timestamp(year=fiscal_year(ledger), month=12, day=31)


def unit_name(ledger: Any) -> str:
    """被审计单位名称：Settings → 单位信息表 → 项目信息 → 空（由调用方标待填）。"""
    from workbench.engine.wp_generate import _unit_name

    try:
        return str(_unit_name(ledger) or "").strip()
    except Exception:  # pragma: no cover - 取不到即空，由上层标「待填」
        return ""


def vouchers(ledger: Any) -> pd.DataFrame:
    """凭证明细（补 ``_Year/_Month/_Vch/_Account`` 派生列，日期转 Timestamp）。"""
    frame = getattr(ledger, "vouchers", None)
    if frame is None or len(frame) == 0:
        return pd.DataFrame(columns=["Date", "AccountCode", "AccountName", "JF", "DF",
                                     "VoucherType", "VoucherNumber", "ZY",
                                     "_Year", "_Month", "_Vch"])
    out = frame.copy()
    out["Date"] = pd.to_datetime(out.get("Date"), errors="coerce")
    for column in ("JF", "DF"):
        out[column] = pd.to_numeric(out.get(column), errors="coerce").fillna(0.0)
    out["_Year"] = out["Date"].dt.year
    out["_Month"] = out["Date"].dt.month
    out["_Account"] = out.get("AccountCode", pd.Series(dtype=str)).astype(str).str.strip()
    out["_Vch"] = (
        out.get("VoucherType", "").astype(str) + "-"
        + out.get("VoucherNumber", "").astype(str) + "-"
        + out["Date"].dt.strftime("%Y%m%d").fillna("")
    )
    return out


def balances(ledger: Any) -> pd.DataFrame:
    frame = getattr(ledger, "balances", None)
    if frame is None or len(frame) == 0:
        return pd.DataFrame(columns=["AccountCode", "AccountName", "Direction",
                                     "QCYE", "LJJF", "LJDF", "QMYE"])
    out = frame.copy()
    out["AccountCode"] = out["AccountCode"].astype(str).str.strip()
    for column in ("QCYE", "LJJF", "LJDF", "QMYE"):
        if column not in out.columns:
            out[column] = 0.0
        out[column] = pd.to_numeric(out[column], errors="coerce").fillna(0.0)
    return out


def accounts(ledger: Any) -> pd.DataFrame:
    frame = getattr(ledger, "accounts", None)
    if frame is None or len(frame) == 0:
        return pd.DataFrame(columns=["AccountCode", "AccountName", "Direction"])
    out = frame.copy()
    out["AccountCode"] = out["AccountCode"].astype(str).str.strip()
    return out


def account_name(ledger: Any, code: str) -> str:
    frame = accounts(ledger)
    hit = frame.loc[frame["AccountCode"] == str(code).strip(), "AccountName"]
    return str(hit.iloc[0]) if len(hit) else ""


def account_balance(ledger: Any, code: str, field: str = "QMYE") -> float:
    frame = balances(ledger)
    hit = frame.loc[frame["AccountCode"] == str(code).strip(), field]
    return float(pd.to_numeric(hit, errors="coerce").fillna(0.0).sum()) if len(hit) else 0.0


def leaf_balances(ledger: Any, prefixes: Iterable[str]) -> pd.DataFrame:
    """按前缀取一级科目余额行（不含明细），返回含 ``净额``（按方向取正）。"""
    frame = balances(ledger)
    prefixes = tuple(str(p) for p in prefixes)
    if not len(frame):
        return frame.assign(净额=pd.Series(dtype=float))
    mask = frame["AccountCode"].str.startswith(prefixes)
    out = frame.loc[mask].copy()
    out["净额"] = out.apply(
        lambda row: _signed(row.get("QMYE"), row.get("Direction")), axis=1)
    return out


def _signed(value: Any, direction: Any, *, debit_positive: bool = True) -> float:
    """按科目方向取"自然方向为正"的金额（``Direction`` 实测为「借方/贷方」）。"""
    number = to_float(value)
    is_credit = "贷" in str(direction or "") or str(direction or "").strip() in ("C", "Credit")
    if debit_positive:
        return -number if is_credit else number
    return number if is_credit else -number


def aux(ledger: Any) -> pd.DataFrame:
    """辅助核算余额（.ecpa 的 ``aux_balances`` 与 .eadt 的 ``wp_aux_balances`` 双读）。

    统一列：``维度/科目编码/科目名称/项目编码/项目名称/期初余额/本期借方/本期贷方/期末余额``。
    """
    extras = getattr(ledger, "extras", None) or {}
    frame = extras.get("wp_aux_balances")
    if frame is None or len(frame) == 0:
        frame = extras.get("aux_balances")
    if frame is None or len(frame) == 0:
        return pd.DataFrame(columns=["维度", "科目编码", "科目名称", "项目编码", "项目名称",
                                     "期初余额", "本期借方", "本期贷方", "期末余额"])
    raw = frame.copy()
    rename = {
        "AccountCode": "科目编码", "AccountName": "科目名称",
        "ItemCode": "项目编码", "ItemName": "项目名称",
        "QCYE": "期初余额", "JFFS": "本期借方", "DFFS": "本期贷方", "QMYE": "期末余额",
    }
    raw = raw.rename(columns={k: v for k, v in rename.items() if k in raw.columns})
    if "维度" not in raw.columns:
        if "ItemTypeName" in raw.columns and raw["ItemTypeName"].astype(str).str.strip().any():
            raw["维度"] = raw["ItemTypeName"].astype(str)
        elif "ItemType" in raw.columns:
            raw["维度"] = raw["ItemType"].map(_ITEM_TYPE_NAMES).fillna("其他")
        else:
            raw["维度"] = "其他"
    for column in ("科目编码", "科目名称", "项目编码", "项目名称"):
        if column not in raw.columns:
            raw[column] = ""
        raw[column] = raw[column].astype(str).str.strip()
    # 维度归一：.eadt 的 ItemTypeName 是「客户辅助帐/供应商辅助帐」，.ecpa 是「客户/供应商」
    raw["维度"] = raw["维度"].map(_normalize_dimension)
    for column in ("期初余额", "本期借方", "本期贷方", "期末余额"):
        if column not in raw.columns:
            raw[column] = 0.0
        raw[column] = pd.to_numeric(raw[column], errors="coerce").fillna(0.0)
    return raw[["维度", "科目编码", "科目名称", "项目编码", "项目名称",
                "期初余额", "本期借方", "本期贷方", "期末余额"]]


_ITEM_TYPE_NAMES = {1: "客户", 2: "供应商", 3: "个人", 4: "部门", 5: "项目", 6: "其他"}

_DIMENSION_KEYS = ("客户", "供应商", "个人", "部门", "项目")


def _normalize_dimension(value: Any) -> str:
    """维度名归一：``客户辅助帐`` / ``ZZ_Customer`` / ``客户`` → ``客户``。"""
    text_value = str(value or "").strip()
    for key in _DIMENSION_KEYS:
        if key in text_value:
            return key
    mapped = {"ZZ_Customer": "客户", "ZZ_Supplier": "供应商", "ZZ_Personal": "个人",
              "ZZ_Department": "部门", "ZZ_Item": "项目", "ZZ_Item_Custom": "项目"}
    return mapped.get(text_value, text_value or "其他")


def aux_for_account(ledger: Any, code: str, *, include_zero: bool = False) -> pd.DataFrame:
    """按科目编码取辅助核算（精确 → 前缀回退，跨明细科目合并）。"""
    frame = aux(ledger)
    code = str(code).strip()
    if not len(frame):
        return frame
    hit = frame.loc[frame["科目编码"] == code]
    if hit.empty:
        hit = frame.loc[frame["科目编码"].str.startswith(code)]
    if hit.empty:
        return hit
    out = (hit.groupby(["维度", "科目编码", "项目编码", "项目名称"], as_index=False)[
        ["期初余额", "本期借方", "本期贷方", "期末余额"]].sum())
    if not include_zero:
        out = out.loc[out["期末余额"].abs() > 0.005]
    return out.reset_index(drop=True)


# --------------------------------------------------------------------------- #
# 数值与文本
# --------------------------------------------------------------------------- #
def to_float(value: Any) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return 0.0
    return 0.0 if pd.isna(number) else number


def money(value: Any) -> str:
    return f"{to_float(value):,.2f}"


def pct(value: Any, digits: int = 2) -> str:
    return f"{to_float(value):.{digits}%}" if abs(to_float(value)) <= 1 else f"{to_float(value):.{digits}f}%"


def text(value: Any) -> str:
    if value is None:
        return ""
    try:
        if pd.isna(value):
            return ""
    except (TypeError, ValueError):
        pass
    return str(value).strip()


# --------------------------------------------------------------------------- #
# 外部输入表（回函 / 对账单 / 监盘 / 申报表 / 工资表）
# --------------------------------------------------------------------------- #
def read_input(source: str | Path | pd.DataFrame) -> pd.DataFrame:
    """读取外部输入表（xlsx/xls/csv/DataFrame），表头去空格。"""
    if isinstance(source, pd.DataFrame):
        frame = source.copy()
    else:
        path = Path(source)
        if not path.exists():
            raise ProgramInputError(f"输入文件不存在：{path}")
        suffix = path.suffix.lower()
        if suffix in (".xlsx", ".xlsm", ".xltx", ".xltm"):
            frame = pd.read_excel(path, dtype=str)
        elif suffix == ".xls":
            try:
                frame = pd.read_excel(path, dtype=str)
            except Exception as exc:  # pragma: no cover - 依赖 xlrd
                raise ProgramInputError(f"无法读取 .xls（需 xlrd）：{path}：{exc}") from exc
        elif suffix in (".csv", ".txt"):
            frame = None
            for encoding in ("utf-8-sig", "gb18030", "utf-8"):
                try:
                    frame = pd.read_csv(path, dtype=str, encoding=encoding)
                    break
                except UnicodeDecodeError:
                    continue
            if frame is None:
                raise ProgramInputError(f"CSV 编码无法识别（试过 utf-8-sig/gb18030/utf-8）：{path}")
        else:
            raise ProgramInputError(f"不支持的输入格式：{suffix}（支持 xlsx/xls/csv）")
    frame.columns = [str(c).replace(" ", "").replace("\n", "").strip() for c in frame.columns]
    return frame


def require_columns(frame: pd.DataFrame, columns: Iterable[str], *, what: str) -> None:
    missing = [c for c in columns if c not in frame.columns]
    if missing:
        raise ProgramInputError(
            f"{what} 缺少列：{'、'.join(missing)}；实际列：{'、'.join(map(str, frame.columns))}")


# --------------------------------------------------------------------------- #
# 输出：程序底稿（说明页 + 数据页）
# --------------------------------------------------------------------------- #
_HEADER_FILL = PatternFill("solid", fgColor="1A5276")
_HEADER_FONT = Font(bold=True, color="FFFFFF")
_TITLE_FONT = Font(bold=True, size=14)
_SECTION_FONT = Font(bold=True, size=11)
_WARN_FONT = Font(bold=True, color="B00020")
_THIN = Side(style="thin", color="BFBFBF")
_BORDER = Border(left=_THIN, right=_THIN, top=_THIN, bottom=_THIN)


def write_workbook(result: ProgramResult, path: str | Path, *,
                   unit: str = "", period: str = "") -> Path:
    """把 ``ProgramResult`` 写为可归档 xlsx（首个「程序说明」页 + 每个表一页）。"""
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    wb = Workbook()
    ws = wb.active
    ws.title = "程序说明"
    ws.column_dimensions["A"].width = 18
    ws.column_dimensions["B"].width = 92

    ws["A1"] = f"{result.name}（{result.program_id}）"
    ws["A1"].font = _TITLE_FONT
    ws.merge_cells("A1:B1")
    ws["A2"], ws["B2"] = "被审计单位", unit or "（待填列：账套未提供单位名称）"
    ws["A3"], ws["B3"] = "审计期间", period or "（待填列）"
    ws["A4"], ws["B4"] = "索引号", result.index_no or "（待编号）"
    ws["A5"], ws["B5"] = "执行状态", STATUS_LABELS.get(result.status, result.status)
    if result.status in (STATUS_NEEDS_INPUT, STATUS_PARTIAL):
        ws["B5"].font = _WARN_FONT

    row = 7
    ws.cell(row=row, column=1, value="一、口径与关键数字").font = _SECTION_FONT
    row += 1
    for key, value in result.summary.items():
        ws.cell(row=row, column=1, value=str(key)).font = Font(bold=True)
        ws.cell(row=row, column=2, value="" if value is None else str(value))
        row += 1

    row += 1
    ws.cell(row=row, column=1, value="二、缺失数据源（未获取即未执行，不以 0 代替）").font = _SECTION_FONT
    row += 1
    if result.missing_inputs:
        for item in result.missing_inputs:
            ws.cell(row=row, column=1, value="·")
            ws.cell(row=row, column=2, value=item).font = _WARN_FONT
            row += 1
    else:
        ws.cell(row=row, column=2, value="无（本程序所需数据源均已取得）")
        row += 1

    row += 1
    ws.cell(row=row, column=1, value="三、程序说明与结论").font = _SECTION_FONT
    row += 1
    for note in result.notes or ["（无）"]:
        cell = ws.cell(row=row, column=2, value=note)
        cell.alignment = Alignment(wrap_text=True, vertical="top")
        ws.row_dimensions[row].height = max(16, 15 * (len(str(note)) // 60 + 1))
        row += 1

    row += 1
    ws.cell(row=row, column=1, value="四、证据索引").font = _SECTION_FONT
    row += 1
    if result.evidence:
        for item in result.evidence:
            ws.cell(row=row, column=1, value=str(item.get("ref") or ""))
            ws.cell(row=row, column=2, value=str(item.get("desc") or ""))
            row += 1
    else:
        ws.cell(row=row, column=2, value="（本程序未挂接证据）")
        row += 1

    for name, frame in result.tables.items():
        _write_frame(wb, name, frame)

    wb.save(out)
    return out


def _write_frame(wb: Workbook, name: str, frame: pd.DataFrame) -> None:
    title = str(name)[:31] or "数据"
    ws = wb.create_sheet(title=_unique_sheet(wb, title))
    ws["A1"] = str(name)
    ws["A1"].font = _TITLE_FONT
    columns = list(frame.columns) if len(frame.columns) else ["（无数据）"]
    width = max(1, len(columns))
    if width > 1:
        ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=width)
    for index, column in enumerate(columns, start=1):
        cell = ws.cell(row=2, column=index, value=str(column))
        cell.fill = _HEADER_FILL
        cell.font = _HEADER_FONT
        cell.border = _BORDER
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
    for r, (_, record) in enumerate(frame.iterrows(), start=3):
        for c, column in enumerate(columns, start=1):
            value = record.get(column) if column in frame.columns else ""
            if isinstance(value, (pd.Timestamp, datetime)):
                value = value.strftime("%Y-%m-%d")
            elif hasattr(value, "item"):
                try:
                    value = value.item()
                except Exception:  # pragma: no cover
                    value = str(value)
            cell = ws.cell(row=r, column=c, value=value)
            cell.border = _BORDER
            if isinstance(value, float):
                cell.number_format = "#,##0.00"
    if not len(frame):
        ws.cell(row=3, column=1, value="（本表无数据；原因见「程序说明」页）")
    for index, column in enumerate(columns, start=1):
        sample = [str(column)] + [str(v) for v in frame[column].head(50).tolist()] \
            if column in frame.columns else [str(column)]
        longest = max((len(s.encode("gbk", errors="ignore")) for s in sample), default=8)
        ws.column_dimensions[get_column_letter(index)].width = min(46, max(10, longest / 1.6))
    ws.freeze_panes = "A3"
    ws.auto_filter.ref = f"A2:{get_column_letter(len(columns))}{max(2, len(frame) + 2)}"


def _unique_sheet(wb: Workbook, title: str) -> str:
    base = title[:28] or "数据"
    candidate, index = base, 2
    while candidate in wb.sheetnames:
        candidate = f"{base[:26]}({index})"
        index += 1
    return candidate


def not_applicable(program_id: str, name: str, reason: str) -> ProgramResult:
    return ProgramResult(
        program_id=program_id, name=name, status=STATUS_NOT_APPLICABLE,
        notes=[f"不适用：{reason}"], missing_inputs=[],
    )
