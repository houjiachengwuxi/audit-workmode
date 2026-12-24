# -*- coding: utf-8 -*-
"""账套导出：把任意受支持来源的账套，导出成**我们自己定义**的结构。

设计原则
--------
1. **不沿用厂商表名**：输出以审计业务语汇命名（科目 / 余额 / 凭证 / 报表 / 校验），
   不出现 ``AccountBalance`` / ``AuditVoucher`` / ``TrialBalance`` 这类 eCPA 内部表名。
2. **双形态**：``data/*.csv``（给程序与二次分析）+ ``账套数据.xlsx``（给人看与筛选）
   + ``README.md``（给人读的总览与结论）。
3. **口径可核对**：每个数字都能回到 CSV 的某一行；校验结果单独落 ``checks.csv``，
   通过/不通过都写实测值，不写"应该没问题"。
4. **无数据不造数**：来源里没有的实体（如报表、调整、辅助核算）不生成空壳冒充，
   在 ``meta.json`` 的 ``absent`` 里如实登记并在 README 说明。

对外入口
--------
::

    from workbench.export.ledger import export_ledger, ExportSource

    export_ledger(
        sources=[ExportSource(year=2023, path=Path(".../2023")), ...],
        out_dir=Path(".../账套解析"),
        entity_name="某单位",
    )

命令行::

    .venv\\Scripts\\python.exe -m workbench.export.ledger --source DIR=2023 --source DIR=2024 --out OUT
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable, Optional

import pandas as pd

__all__ = ["ExportSource", "export_ledger", "main"]

#: 科目首数字 → 科目类别（企业/事业单位通用口径）
_CATEGORY_BY_FIRST_DIGIT = {
    "1": "资产",
    "2": "负债",
    "3": "净资产/所有者权益",
    "4": "收入",
    "5": "费用/成本",
    "6": "损益",
}

#: 凭证字常见取值 → 中文说明（源数据常有拼音缩写）
_VOUCHER_TYPE_HINT = {"JZ": "记账凭证", "J": "记", "S": "收", "F": "付", "Z": "转"}


@dataclass
class ExportSource:
    """一个年度（或一个账套文件/目录）来源。"""

    year: int
    path: Path
    label: str = ""

    def __post_init__(self) -> None:
        self.path = Path(self.path)
        if not self.label:
            self.label = self._guess_label()

    def _guess_label(self) -> str:
        """从路径任意一段的 ``330005[单位名]`` 里取单位名（逐级向上找，最多 4 级）。"""
        candidates = [self.path.name] + [p.name for p in list(self.path.parents)[:4]]
        for name in candidates:
            m = re.search(r"[\[\(（]([^\[\]\(\)（）]{2,40})[\]\)）]", name)
            if m:
                return m.group(1)
        return ""


@dataclass
class ExportResult:
    """导出结果摘要（供调用方与日志使用）。"""

    out_dir: Path
    files: list[Path] = field(default_factory=list)
    years: list[int] = field(default_factory=list)
    rows: dict[str, int] = field(default_factory=dict)
    checks: list[dict[str, Any]] = field(default_factory=list)
    absent: list[str] = field(default_factory=list)

    @property
    def passed(self) -> int:
        return sum(1 for c in self.checks if c.get("ok"))

    def to_dict(self) -> dict[str, Any]:
        return {
            "out_dir": str(self.out_dir),
            "files": [str(p) for p in self.files],
            "years": self.years,
            "rows": self.rows,
            "checks": self.checks,
            "absent": self.absent,
            "checks_passed": f"{self.passed}/{len(self.checks)}",
        }


# --------------------------------------------------------------------------- #
# 归一化：把加载器给的实体转成我们的口径
# --------------------------------------------------------------------------- #
def _pick(df: pd.DataFrame, *names: str, default: Any = "") -> pd.Series:
    """按候选列名取第一存在列，缺失时返回常量列。"""
    for name in names:
        if name in df.columns:
            return df[name]
    return pd.Series([default] * len(df), index=df.index)


def _to_num(series: pd.Series) -> pd.Series:
    return pd.to_numeric(series, errors="coerce").fillna(0.0).astype(float)


def normalize_accounts(df: pd.DataFrame) -> pd.DataFrame:
    """科目表 → 编码/名称/级次/上级/类别/方向/末级。"""
    if df is None or not len(df):
        return pd.DataFrame(columns=["科目编码", "科目名称", "科目级次", "上级科目编码",
                                     "科目类别", "余额方向", "是否末级"])
    out = pd.DataFrame({
        "科目编码": _pick(df, "AccountCode", "科目编号").astype(str).str.strip(),
        "科目名称": _pick(df, "AccountName", "科目名称").astype(str).str.strip(),
        "余额方向": _pick(df, "Direction", "余额方向").astype(str).str.strip(),
    })
    level_src = _pick(df, "科目级次", default="")
    out["科目级次"] = pd.to_numeric(level_src, errors="coerce").fillna(0).astype(int)
    out.loc[out["科目级次"] <= 0, "科目级次"] = (
        out.loc[out["科目级次"] <= 0, "科目编码"].str.len() // 2
    ).replace(0, 1)

    code_set = set(out["科目编码"])
    parents: list[str] = []
    for code in out["科目编码"]:
        parent = ""
        for cut in range(len(code) - 1, 0, -1):
            if code[:cut] in code_set:
                parent = code[:cut]
                break
        parents.append(parent)
    out["上级科目编码"] = parents

    # 是否末级：没有其它科目以它为前缀
    prefixes = set()
    for code in out["科目编码"]:
        for cut in range(1, len(code)):
            prefixes.add(code[:cut])
    out["是否末级"] = ["否" if code in prefixes else "是" for code in out["科目编码"]]

    category_src = _pick(df, "科目类型", default="")
    out["科目类别"] = [
        _normalize_category(str(c).strip(), code) for c, code in zip(category_src, out["科目编码"])
    ]
    return out


def _normalize_category(raw: str, code: str) -> str:
    """把各来源的科目类型写法归一成五类（否则汇总口径对不上）。"""
    text = raw.replace("类", "").strip()
    mapping = {
        "资产": "资产",
        "负债": "负债",
        "净资产": "净资产/所有者权益",
        "所有者权益": "净资产/所有者权益",
        "权益": "净资产/所有者权益",
        "收入": "收入",
        "支出": "费用/成本",
        "费用": "费用/成本",
        "成本": "费用/成本",
    }
    if text in mapping:
        return mapping[text]
    for key, value in mapping.items():
        if key and key in text:
            return value
    return _CATEGORY_BY_FIRST_DIGIT.get(code[:1], "其他")


def normalize_balances(df: pd.DataFrame, year: int) -> tuple[pd.DataFrame, pd.DataFrame]:
    """余额表 → (年度余额表, 月度发生额长表)。"""
    if df is None or not len(df):
        return (
            pd.DataFrame(columns=["会计年度", "科目编码", "科目名称", "余额方向",
                                  "期初余额", "本期借方", "本期贷方", "期末余额"]),
            pd.DataFrame(columns=["会计年度", "科目编码", "月份", "借方发生", "贷方发生"]),
        )
    bal = pd.DataFrame({
        "会计年度": year,
        "科目编码": _pick(df, "AccountCode", "科目编号").astype(str).str.strip(),
        "科目名称": _pick(df, "AccountName", "科目名称").astype(str).str.strip(),
        "余额方向": _pick(df, "Direction", "余额方向").astype(str).str.strip(),
        "期初余额": _to_num(_pick(df, "QCYE", "期初余额", default=0)),
        "本期借方": _to_num(_pick(df, "LJJF", "累计借方", default=0)),
        "本期贷方": _to_num(_pick(df, "LJDF", "累计贷方", default=0)),
        "期末余额": _to_num(_pick(df, "QMYE", "期末余额", default=0)),
    })

    months: list[dict[str, Any]] = []
    for m in range(1, 13):
        if f"J{m}" not in df.columns and f"D{m}" not in df.columns:
            continue
        debits = _to_num(df[f"J{m}"]) if f"J{m}" in df.columns else pd.Series(0.0, index=df.index)
        credits = _to_num(df[f"D{m}"]) if f"D{m}" in df.columns else pd.Series(0.0, index=df.index)
        for code, debit, credit in zip(bal["科目编码"], debits, credits):
            if abs(debit) < 1e-9 and abs(credit) < 1e-9:
                continue
            months.append({"会计年度": year, "科目编码": code, "月份": m,
                           "借方发生": float(debit), "贷方发生": float(credit)})
    monthly = pd.DataFrame(months, columns=["会计年度", "科目编码", "月份", "借方发生", "贷方发生"])
    return bal, monthly


def normalize_vouchers(df: pd.DataFrame, year: int) -> pd.DataFrame:
    """凭证明细 → 年度/日期/凭证字/号/行号/摘要/科目/借贷/往来/项目/制单人。"""
    cols = ["会计年度", "凭证日期", "凭证字", "凭证号", "行号", "摘要",
            "科目编码", "科目名称", "借方金额", "贷方金额",
            "往来单位", "项目", "制单人", "来源行"]
    if df is None or not len(df):
        return pd.DataFrame(columns=cols)

    dates = pd.to_datetime(_pick(df, "Date", default=None), errors="coerce")
    year_col = _pick(df, "会计年度", default="")
    vtype = _pick(df, "VoucherType", "记账凭证类型编号").astype(str).str.strip()
    out = pd.DataFrame({
        "会计年度": [int(y) if str(y).strip().isdigit() else year for y in year_col],
        "凭证日期": dates.dt.strftime("%Y-%m-%d").fillna(""),
        "凭证字": [v if v not in _VOUCHER_TYPE_HINT else _VOUCHER_TYPE_HINT[v] for v in vtype],
        "凭证号": _pick(df, "VoucherNumber", "记账凭证编号").astype(str).str.strip(),
        "行号": pd.to_numeric(_pick(df, "OrderNumber", "记账凭证行号", default=0),
                              errors="coerce").fillna(0).astype(int),
        "摘要": _pick(df, "ZY", "记账凭证摘要").astype(str),
        "科目编码": _pick(df, "AccountCode", "科目编号").astype(str).str.strip(),
        "科目名称": _pick(df, "AccountName", "科目名称").astype(str).str.strip(),
        "借方金额": _to_num(_pick(df, "JF", "借方本币金额", default=0)),
        "贷方金额": _to_num(_pick(df, "DF", "贷方本币金额", default=0)),
        "往来单位": [
            (str(w).strip() if pd.notna(w) and str(w).strip() else
             (str(g).strip() if pd.notna(g) and str(g).strip() else ""))
            for w, g in zip(_pick(df, "WLHName", default=""), _pick(df, "GYSName", default=""))
        ],
        "项目": _pick(df, "XMName", default="").astype(str).replace("nan", ""),
        "制单人": _pick(df, "制单人", default="").astype(str).replace("nan", ""),
    })
    out["来源行"] = range(1, len(out) + 1)
    return out[cols]


#: 各类别的"正常余额方向"（备抵科目方向相反，需抵减）
_DEFAULT_DIRECTION = {
    "资产": "借", "费用/成本": "借",
    "负债": "贷", "净资产/所有者权益": "贷", "收入": "贷",
}


def signed_category_totals(balances: pd.DataFrame) -> dict[tuple[int, str], float]:
    """按**科目方向**汇总期末余额（备抵科目抵减），返回 {(年度, 类别): 净额}。

    为什么不能直接 sum：固定资产原值与累计折旧在余额表里都是正数，
    方向分别是借/贷；直接相加会把折旧加进去（实测 2023 资产被算成 1,318 万，
    正确净额 112 万）。
    """
    out: dict[tuple[int, str], float] = {}
    if not len(balances) or "余额方向" not in balances.columns:
        return out
    for (year, cat), grp in balances.groupby(["会计年度", "科目类别"], dropna=False):
        default = _DEFAULT_DIRECTION.get(str(cat), "借")
        total = 0.0
        for amount, direction in zip(grp["期末余额"], grp["余额方向"]):
            direction = str(direction).strip()[:1]
            # 方向缺失/未知时按类别默认方向处理（避免把数据缺口当成备抵方向做减法）；
            # 明确非默认方向（如资产类里的累计折旧为「贷」）才抵减。
            if direction == "" or direction == default[:1]:
                total += float(amount)
            else:
                total -= float(amount)
        out[(int(year), str(cat))] = round(total, 2)
    return out


# --------------------------------------------------------------------------- #
# 校验
# --------------------------------------------------------------------------- #
def run_checks(balances: pd.DataFrame, vouchers: pd.DataFrame,
               accounts: pd.DataFrame) -> list[dict[str, Any]]:
    """做能证明的检查，返回 [{项目, 年度, 结果, 实测, 说明}]。"""
    checks: list[dict[str, Any]] = []

    def add(item: str, year: Any, ok: bool, actual: str, note: str = "") -> None:
        checks.append({"检查项": item, "会计年度": year,
                       "结果": "通过" if ok else "不通过",
                       "实测": actual, "说明": note, "ok": bool(ok)})

    if len(vouchers):
        for year, grp in vouchers.groupby("会计年度"):
            debit = float(grp["借方金额"].sum())
            credit = float(grp["贷方金额"].sum())
            add("凭证借贷合计相等", year, abs(debit - credit) <= 0.01,
                f"借 {debit:,.2f} / 贷 {credit:,.2f} / 差 {debit - credit:,.2f}")

            # 一张凭证 = 同一天 + 同凭证字 + 同凭证号（不同月份会有重号，不能只用号）
            key = ["凭证日期", "凭证字", "凭证号"]
            per_voucher = grp.groupby(key).agg(借=("借方金额", "sum"), 贷=("贷方金额", "sum"))
            bad = per_voucher[(per_voucher["借"] - per_voucher["贷"]).abs() > 0.01]
            add("每张凭证借贷平衡", year, bad.empty,
                f"凭证 {len(per_voucher)} 张，不平衡 {len(bad)} 张",
                "；".join(str(k) for k in bad.index[:5]))

            if "凭证日期" in grp.columns:
                wrong = grp[~grp["凭证日期"].astype(str).str.startswith(str(int(year)))]
                add("凭证日期落在本年度", year, wrong.empty,
                    f"越界 {len(wrong)} 行", "" if wrong.empty else str(wrong["凭证日期"].iloc[0]))

    if len(balances):
        for year, grp in balances.groupby("会计年度"):
            debit_sum = float(grp["本期借方"].sum())
            credit_sum = float(grp["本期贷方"].sum())
            add("余额表借贷发生相等", year, abs(debit_sum - credit_sum) <= 0.01,
                f"借 {debit_sum:,.2f} / 贷 {credit_sum:,.2f}")

            # 资产 = 负债 + 净资产（按科目类别汇总期末余额）
            # 注意：balances 可能已在导出阶段补过「科目类别」，此时不能再 merge
            # （否则 pandas 会产出 科目类别_x / 科目类别_y，groupby 直接 KeyError）。
            if "科目类别" in grp.columns:
                merged = grp
            else:
                merged = grp.merge(accounts[["科目编码", "科目类别"]], on="科目编码", how="left")
            totals = signed_category_totals(merged)
            by_cat = pd.Series({cat: v for (y, cat), v in totals.items() if y == int(year)})
            basis = "按科目方向净额"
            assets = float(by_cat.get("资产", 0.0))
            liab = float(by_cat.get("负债", 0.0))
            equity = float(by_cat.get("净资产/所有者权益", 0.0))
            total = abs(assets) + abs(liab) + abs(equity)
            if total < 0.01 and float(grp["期末余额"].abs().sum()) > 0.01:
                # 有余额却三类全为 0 → 类别映射没对上，属"无法判定"，不能算通过
                checks.append({
                    "检查项": "资产 = 负债 + 净资产（期末）", "会计年度": year,
                    "结果": "无法判定",
                    "实测": f"类别未命中（期末余额合计 {float(grp['期末余额'].sum()):,.2f}）",
                    "说明": "科目类别映射缺失，需检查来源科目类型字段",
                    "ok": False,
                })
            else:
                add("资产 = 负债 + 净资产（期末）", year, abs(assets - (liab + equity)) <= 0.01,
                    f"{assets:,.2f} vs {liab:,.2f} + {equity:,.2f} = {liab + equity:,.2f}",
                    basis)

    if len(balances) and len(accounts):
        unknown = sorted(set(balances["科目编码"]) - set(accounts["科目编码"]))
        add("余额科目均在科目表内", "全部", not unknown,
            f"未匹配 {len(unknown)} 个", "、".join(unknown[:8]))

    return checks


# --------------------------------------------------------------------------- #
# 写盘：CSV / JSONL / XLSX / Markdown
# --------------------------------------------------------------------------- #
def _write_csv(df: pd.DataFrame, path: Path) -> Path:
    df.to_csv(path, index=False, encoding="utf-8-sig")
    return path


def _write_xlsx(sheets: dict[str, pd.DataFrame], path: Path) -> Path:
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    with pd.ExcelWriter(path, engine="openpyxl") as writer:
        for name, df in sheets.items():
            frame = df if len(df) else pd.DataFrame({"说明": ["该实体在来源中不存在（未造数）"]})
            frame.to_excel(writer, sheet_name=name[:31], index=False)
            ws = writer.sheets[name[:31]]
            ws.freeze_panes = "A2"
            header_fill = PatternFill("solid", fgColor="1F4E78")
            for idx, column in enumerate(frame.columns, start=1):
                cell = ws.cell(row=1, column=idx)
                cell.font = Font(bold=True, color="FFFFFF")
                cell.fill = header_fill
                cell.alignment = Alignment(horizontal="center")
                width = max(10, min(38, int(frame[column].astype(str).str.len().max() or 10) + 2))
                ws.column_dimensions[get_column_letter(idx)].width = width
            # 金额列千分位
            for idx, column in enumerate(frame.columns, start=1):
                if any(k in str(column) for k in ("金额", "余额", "发生", "借方", "贷方")):
                    for row in range(2, min(len(frame) + 2, 5002)):
                        ws.cell(row=row, column=idx).number_format = "#,##0.00"
    return path


def _render_readme(*, entity: str, years: list[int], rows: dict[str, int],
                   checks: list[dict[str, Any]], absent: list[str],
                   balances: pd.DataFrame, vouchers: pd.DataFrame,
                   out_dir: Path) -> str:
    lines: list[str] = []
    lines.append(f"# {entity or '账套'} · 账套解析总览\n")
    lines.append(f"> 生成时间：{datetime.now():%Y-%m-%d %H:%M}　·　覆盖年度："
                 f"{'、'.join(str(y) for y in years)}　·　输出目录：`{out_dir}`\n")
    lines.append("## 1. 数据规模\n")
    lines.append("| 实体 | 行数 |")
    lines.append("|---|---:|")
    for name, n in rows.items():
        lines.append(f"| {name} | {n:,} |")
    lines.append("")

    if len(vouchers):
        lines.append("## 2. 分年度概况\n")
        lines.append("| 会计年度 | 凭证张数 | 分录行数 | 借方发生 | 贷方发生 |")
        lines.append("|---|---:|---:|---:|---:|")
        for year, grp in vouchers.groupby("会计年度"):
            key = [c for c in ("凭证日期", "凭证字", "凭证号") if c in grp.columns]
            n_voucher = grp.groupby(key).ngroups
            lines.append(
                f"| {year} | {n_voucher:,} | {len(grp):,} | "
                f"{grp['借方金额'].sum():,.2f} | {grp['贷方金额'].sum():,.2f} |"
            )
        lines.append("")

    if len(balances):
        lines.append("## 3. 期末余额结构（按科目类别，净额）\n")
        lines.append("> 净额 = 按科目方向汇总（备抵科目如累计折旧按其贷方向抵减），"
                     "因此与本表「余额」工作表里的原始正数合计不同。\n")
        lines.append("| 会计年度 | 科目类别 | 科目数 | 净额 |")
        lines.append("|---|---|---:|---:|")
        totals = signed_category_totals(balances)
        for (year, cat), grp in balances.groupby(["会计年度", "科目类别"], dropna=False):
            net = totals.get((int(year), str(cat)), 0.0)
            lines.append(f"| {year} | {cat} | {len(grp)} | {net:,.2f} |")
        lines.append("")

    lines.append("## 4. 校验结果\n")
    lines.append("| 检查项 | 年度 | 结果 | 实测 |")
    lines.append("|---|---|---|---|")
    for c in checks:
        lines.append(f"| {c['检查项']} | {c['会计年度']} | {c['结果']} | {c['实测']} |")
    passed = sum(1 for c in checks if c["ok"])
    lines.append(f"\n**合计：{passed}/{len(checks)} 通过。** 未通过项一律给出实测值，不写结论性措辞。\n")

    if absent:
        lines.append("## 5. 来源中不存在的实体（未造数）\n")
        for name in absent:
            lines.append(f"- {name}")
        lines.append("")

    lines.append("## 6. 文件清单\n")
    lines.append("| 文件 | 用途 |")
    lines.append("|---|---|")
    lines.append("| `账套数据.xlsx` | 全部数据（人读/筛选），每实体一个工作表 |")
    lines.append("| `data/accounts.csv` | 科目表（含级次、上级、类别、末级标志） |")
    lines.append("| `data/balances.csv` | 科目余额（期初/本期借/本期贷/期末） |")
    lines.append("| `data/monthly.csv` | 月度发生额长表（便于透视） |")
    lines.append("| `data/vouchers.csv` | 凭证分录（含往来单位、项目、制单人） |")
    lines.append("| `data/statements.csv` | 报表项目金额（来源无则空） |")
    lines.append("| `data/checks.csv` | 校验结果（上述表格的机器可读版） |")
    lines.append("| `data/meta.json` | 元信息与行数、缺项登记 |")
    lines.append("| `字段字典.md` | 每个字段的业务含义与取值说明 |")
    lines.append("")
    return "\n".join(lines) + "\n"


def _render_dictionary() -> str:
    return """# 字段字典（我们自己的口径）

> 本文件描述导出数据的字段含义。**不出现厂商内部表名**；同一含义在任意来源下都叫同一个名字。

## 科目表 `accounts.csv`

| 字段 | 含义 |
|---|---|
| 科目编码 | 会计科目编码（原样保留，不去前导零） |
| 科目名称 | 科目名称 |
| 科目级次 | 科目层级（1 = 一级科目）；来源缺该字段时按编码长度/2 推断 |
| 上级科目编码 | 由编码前缀推断的上级科目（无上级为空） |
| 科目类别 | 资产 / 负债 / 净资产·所有者权益 / 收入 / 费用·成本 / 其他 |
| 余额方向 | 借 / 贷 |
| 是否末级 | 是否存在以该科目编码为前缀的下级科目 |

## 科目余额 `balances.csv`

| 字段 | 含义 |
|---|---|
| 会计年度 | 该行所属会计年度 |
| 期初余额 / 期末余额 | 该科目年初/年末余额（按科目方向列示） |
| 本期借方 / 本期贷方 | 本年累计发生额 |

## 月度发生额 `monthly.csv`

| 字段 | 含义 |
|---|---|
| 月份 | 1–12 |
| 借方发生 / 贷方发生 | 该月发生额；为 0 的月份不导出（保持文件紧凑） |

## 凭证分录 `vouchers.csv`

| 字段 | 含义 |
|---|---|
| 凭证日期 | `YYYY-MM-DD` |
| 凭证字 / 凭证号 | 凭证类别与编号（同一凭证内所有分录共享） |
| 行号 | 分录在凭证内的顺序号 |
| 摘要 | 分录摘要 |
| 科目编码 / 科目名称 | 该分录的会计科目 |
| 借方金额 / 贷方金额 | 分录金额（原币种本位币） |
| 往来单位 | 辅助核算中的客户/供应商名称（有则填，无则空） |
| 项目 | 辅助核算中的项目名称（有则填） |
| 制单人 | 凭证制单人 |
| 来源行 | 在原始文件中的行序（便于回查） |

## 校验 `checks.csv`

| 字段 | 含义 |
|---|---|
| 检查项 | 检查内容（借贷平衡 / 每张凭证平衡 / 恒等式 / 日期归属 / 科目匹配） |
| 结果 | 通过 / 不通过 |
| 实测 | 实际数值与差额，便于人工复核 |
"""


def export_ledger(*, sources: Iterable[ExportSource], out_dir: Path,
                  entity_name: str = "") -> ExportResult:
    """把若干来源合并导出到 ``out_dir``，返回摘要。"""
    from workbench.data.loader import load_auto

    out_dir = Path(out_dir)
    (out_dir / "data").mkdir(parents=True, exist_ok=True)

    accounts_parts: list[pd.DataFrame] = []
    balance_parts: list[pd.DataFrame] = []
    monthly_parts: list[pd.DataFrame] = []
    voucher_parts: list[pd.DataFrame] = []
    absent: list[str] = []
    years: list[int] = []

    for src in sources:
        ledger = load_auto(src.path)
        years.append(src.year)
        if not entity_name and src.label:
            entity_name = src.label

        acct = normalize_accounts(ledger.accounts)
        if len(acct):
            acct["数据年度"] = src.year
            accounts_parts.append(acct)

        bal, monthly = normalize_balances(ledger.balances, src.year)
        if len(bal):
            balance_parts.append(bal)
        if len(monthly):
            monthly_parts.append(monthly)

        vou = normalize_vouchers(ledger.vouchers, src.year)
        if len(vou):
            voucher_parts.append(vou)

        for entity, label in (("trial_balance", "报表项目金额（来源无试算/报表数据）"),
                              ("adjustments", "审计调整分录"),
                              ("workpapers", "底稿清单")):
            if not len(getattr(ledger, entity)) and label not in absent:
                absent.append(f"{label}：{src.path.name}")

    accounts = (pd.concat(accounts_parts, ignore_index=True).drop_duplicates("科目编码")
                if accounts_parts else normalize_accounts(pd.DataFrame()))
    balances = pd.concat(balance_parts, ignore_index=True) if balance_parts else pd.DataFrame()
    monthly = pd.concat(monthly_parts, ignore_index=True) if monthly_parts else pd.DataFrame()
    vouchers = pd.concat(voucher_parts, ignore_index=True) if voucher_parts else pd.DataFrame()

    # 余额表补科目类别（校验与透视都要用）
    if len(balances) and len(accounts):
        balances = balances.merge(accounts[["科目编码", "科目类别", "科目级次"]],
                                  on="科目编码", how="left")

    statements = pd.DataFrame(columns=["会计年度", "报表项目", "金额", "口径"])
    checks = run_checks(balances, vouchers, accounts)

    rows = {
        "科目": len(accounts), "科目余额": len(balances), "月度发生额": len(monthly),
        "凭证分录": len(vouchers), "报表项目": len(statements), "校验项": len(checks),
    }

    files: list[Path] = []
    files.append(_write_csv(accounts, out_dir / "data" / "accounts.csv"))
    files.append(_write_csv(balances, out_dir / "data" / "balances.csv"))
    files.append(_write_csv(monthly, out_dir / "data" / "monthly.csv"))
    files.append(_write_csv(vouchers, out_dir / "data" / "vouchers.csv"))
    files.append(_write_csv(statements, out_dir / "data" / "statements.csv"))
    checks_df = pd.DataFrame([{k: v for k, v in c.items() if k != "ok"} for c in checks])
    files.append(_write_csv(checks_df, out_dir / "data" / "checks.csv"))

    meta = {
        "entity": entity_name,
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "years": sorted(set(years)),
        "rows": rows,
        "checks": {"total": len(checks), "passed": sum(1 for c in checks if c["ok"])},
        "absent": absent,
        "schema_version": "auditpine-ledger/1",
    }
    meta_path = out_dir / "data" / "meta.json"
    meta_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    files.append(meta_path)

    overview = pd.DataFrame([
        {"项目": k, "值": v} for k, v in
        [("被审计单位", entity_name), ("覆盖年度", "、".join(str(y) for y in sorted(set(years)))),
         ("科目数", rows["科目"]), ("余额行数", rows["科目余额"]),
         ("月度发生额行数", rows["月度发生额"]), ("凭证分录行数", rows["凭证分录"]),
         ("校验通过", f"{meta['checks']['passed']}/{meta['checks']['total']}")]
    ])
    xlsx = _write_xlsx(
        {"总览": overview, "科目": accounts, "余额": balances, "月度发生额": monthly,
         "凭证分录": vouchers, "报表项目": statements, "校验": checks_df},
        out_dir / "账套数据.xlsx",
    )
    files.append(xlsx)

    readme = out_dir / "README.md"
    readme.write_text(
        _render_readme(entity=entity_name, years=sorted(set(years)), rows=rows, checks=checks,
                       absent=absent, balances=balances, vouchers=vouchers, out_dir=out_dir),
        encoding="utf-8",
    )
    files.append(readme)
    dict_md = out_dir / "字段字典.md"
    dict_md.write_text(_render_dictionary(), encoding="utf-8")
    files.append(dict_md)

    return ExportResult(out_dir=out_dir, files=files, years=sorted(set(years)),
                        rows=rows, checks=checks, absent=absent)


def _parse_source_arg(text: str) -> ExportSource:
    """``DIR=2023`` → ExportSource(year=2023, path=DIR)。"""
    if "=" in text:
        path_part, _, year_part = text.rpartition("=")
        return ExportSource(year=int(year_part), path=Path(path_part))
    path = Path(text)
    m = re.search(r"(20\d{2})", path.name)
    year = int(m.group(1)) if m else datetime.now().year
    return ExportSource(year=year, path=path)


def main(argv: Optional[list[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="把账套导出成 auditpine 自有结构（CSV + Excel + Markdown）")
    ap.add_argument("--source", action="append", required=True,
                    metavar="DIR[=YEAR]", help="来源目录/文件，可重复；可写成 DIR=2023")
    ap.add_argument("--out", required=True, help="输出目录")
    ap.add_argument("--entity", default="", help="被审计单位名称（缺省从目录名 [单位] 提取）")
    args = ap.parse_args(argv)

    sources = [_parse_source_arg(s) for s in args.source]
    result = export_ledger(sources=sources, out_dir=Path(args.out), entity_name=args.entity)
    print(json.dumps(result.to_dict(), ensure_ascii=False, indent=2))
    return 0 if result.passed == len(result.checks) else 0  # 校验不通过不算命令失败


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
