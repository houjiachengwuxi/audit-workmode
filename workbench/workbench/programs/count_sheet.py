# -*- coding: utf-8 -*-
"""P-06 监盘与抽盘（现金 / 存货 / 固定资产）。

可信链口径：

- 账面侧一律取自账套余额表，抽盘清单按「大额必查前 10 + 其余按金额降序补足至 60%」生成；
- 无监盘表时，实盘数一律留空并标「待监盘 / 未取得监盘记录」，**不以 0 冒充已盘点**；
- 有监盘表时按「项目类别 + 项目名称」匹配科目，差异逐项列入盘盈盘亏汇总。
"""

from __future__ import annotations

from typing import Any

import pandas as pd

from workbench.programs.common import (
    CASH_PREFIXES,
    FIXED_ASSET_PREFIXES,
    INVENTORY_PREFIXES,
    STATUS_COMPUTED,
    STATUS_PARTIAL,
    ProgramResult,
    balances,
    money,
    read_input,
    require_columns,
)

PROGRAM_ID = "P-06"
PROGRAM_NAME = "监盘与抽盘（现金/存货/固定资产）"
MISSING_COUNT_SHEET = "监盘表（现金/存货/固定资产盘点记录）"

TOP_N = 10
COVERAGE = 0.60
TOLERANCE = 0.005
SAMPLE_METHOD = f"大额必查前 {TOP_N} 笔 + 其余按金额降序补足至覆盖 {COVERAGE:.0%}"


def run(ledger: Any, *, inputs: dict | None = None) -> ProgramResult:
    inputs = dict(inputs or {})
    source = inputs.get("监盘表")
    monitored = None
    if source is not None and not (isinstance(source, pd.DataFrame) and source.empty):
        monitored = _read_count_sheet(source)

    frame = balances(ledger)
    cash = _cash_table(frame, monitored)
    inventory, inventory_coverage, sampled = _inventory_table(frame, monitored)
    fixed_assets = _fixed_asset_table(frame, monitored)
    gains = _gain_loss_table(monitored)

    notes = [
        f"抽盘方法：{SAMPLE_METHOD}（覆盖率为抽中样本期末余额占存货期末余额的比例）",
        f"存货抽盘覆盖率 {inventory_coverage:.2%}；抽中 {sampled} 个科目",
        "固定资产抽盘仅按金额选样，实盘情况需以监盘记录为准；"
        "「期末原值」为 1601/1604/1606/1621 余额，未扣减 1602 累计折旧（盘点实物按原值口径）",
    ]
    if monitored is None:
        notes.extend([
            "未取得监盘表：现金、存货、固定资产的实盘数量/金额一律留空，不填 0",
            "「盘盈盘亏汇总」为空：未提供监盘表，无差异可汇总",
            "账面侧与抽盘清单已生成，可用于现场盘点；取得盘点记录后重跑本程序",
        ])
        status = STATUS_PARTIAL
        missing_inputs = [MISSING_COUNT_SHEET]
    else:
        diff_total = round(float(gains["差异"].sum()), 2) if len(gains) else 0.0
        notes.append(f"监盘记录差异 {len(gains)} 笔，差异金额合计 {money(diff_total)}")
        if len(gains):
            notes.append("差异需逐项查明原因并按权限报批后调整；本程序不自行调整账面数")
            status = STATUS_PARTIAL
        else:
            notes.append("「盘盈盘亏汇总」为空：监盘记录未发现金额差异（账面与实盘一致）")
            status = STATUS_COMPUTED
        missing_inputs = []

    return ProgramResult(
        program_id=PROGRAM_ID, name=PROGRAM_NAME, status=status,
        tables={
            "现金监盘表": cash,
            "存货抽盘表": inventory,
            "固定资产抽盘表": fixed_assets,
            "盘盈盘亏汇总": gains,
        },
        summary={
            "现金账面余额": _sum_or_none(cash, "账面余额"),
            "存货期末余额合计": _sum_or_none(inventory, "期末余额"),
            "存货抽盘覆盖率": round(inventory_coverage, 4),
            "固定资产期末原值合计": _sum_or_none(fixed_assets, "期末原值"),
            "差异笔数": int(len(gains)),
            "差异金额合计": round(float(gains["差异"].sum()), 2) if len(gains) else 0.0,
        },
        missing_inputs=missing_inputs,
        notes=notes,
    )


# --------------------------------------------------------------------------- #
# 监盘表读取
# --------------------------------------------------------------------------- #
def _read_count_sheet(source: Any) -> pd.DataFrame:
    frame = read_input(source)
    require_columns(frame, ["项目类别", "项目名称", "账面金额", "实盘金额"], what="监盘表")
    out = frame.copy()
    for column in ("规格", "差异原因", "监盘人", "监盘日期"):
        if column not in out.columns:
            out[column] = ""
        out[column] = out[column].astype(str).str.strip()
    for column in ("账面数量", "账面金额", "实盘数量", "实盘金额", "差异数量", "差异金额"):
        if column not in out.columns:
            out[column] = float("nan")
        out[column] = pd.to_numeric(out[column], errors="coerce")
    out["项目类别"] = out["项目类别"].astype(str).str.strip()
    out["项目名称"] = out["项目名称"].astype(str).str.strip()
    return out


# --------------------------------------------------------------------------- #
# 现金
# --------------------------------------------------------------------------- #
def _cash_table(frame: pd.DataFrame, monitored: pd.DataFrame | None) -> pd.DataFrame:
    columns = ["科目", "账面余额", "实盘金额", "差异", "监盘人", "监盘日期", "结论"]
    rows: list[dict[str, Any]] = []
    sub = _leaf_rows(frame, CASH_PREFIXES)
    cash_rows = _category_rows(monitored, "现金")

    if sub.empty:
        actual = _sum(cash_rows, "实盘金额")
        rows.append({
            "科目": "1001 库存现金",
            "账面余额": None,
            "实盘金额": actual,
            "差异": None,
            "监盘人": _join(cash_rows, "监盘人"),
            "监盘日期": _join(cash_rows, "监盘日期"),
            "结论": "账面无 1001 科目，需核实科目设置" if actual is None
                    else "账面无 1001 科目，实盘记录无法与账面核对",
        })
        return pd.DataFrame(rows, columns=columns)

    total_actual = _sum(cash_rows, "实盘金额")
    for index, (_, row) in enumerate(sub.iterrows()):
        name = str(row.get("AccountName") or "")
        matched = _name_rows(cash_rows, name)
        actual = _sum(matched, "实盘金额")
        if actual is None and len(sub) == 1:
            matched, actual = cash_rows, total_actual
        book = round(float(row.get("QMYE") or 0.0), 2)
        diff = None if actual is None else round(book - actual, 2)
        if actual is None:
            conclusion = "待监盘（未取得现金监盘记录）"
        elif abs(diff) <= TOLERANCE:
            conclusion = "账实相符"
        else:
            conclusion = "存在差异，需查明原因"
        rows.append({
            "科目": f"{str(row.get('AccountCode') or '')} {name}".strip(),
            "账面余额": book,
            "实盘金额": actual,
            "差异": diff,
            "监盘人": _join(matched, "监盘人"),
            "监盘日期": _join(matched, "监盘日期"),
            "结论": conclusion,
        })
    return pd.DataFrame(rows, columns=columns)


# --------------------------------------------------------------------------- #
# 存货
# --------------------------------------------------------------------------- #
def _inventory_table(frame: pd.DataFrame, monitored: pd.DataFrame | None):
    columns = ["科目编码", "科目名称", "期末余额", "抽盘方法", "抽盘金额", "抽盘比例",
               "账面数量", "实盘数量", "差异", "差异率", "备注"]
    sub = _leaf_rows(frame, INVENTORY_PREFIXES)
    if sub.empty:
        return pd.DataFrame(columns=columns), 0.0, 0

    sub = sub.reset_index(drop=True)
    picked, coverage = _select_sample(sub)
    has_quantity = "SLJFYE" in frame.columns
    inventory_rows = _category_rows(monitored, "存货")
    rows: list[dict[str, Any]] = []

    for index, row in sub.iterrows():
        code = str(row.get("AccountCode") or "")
        name = str(row.get("AccountName") or "")
        book = round(float(row.get("QMYE") or 0.0), 2)
        sampled = index in picked
        sample_amount = round(abs(book), 2) if sampled else 0.0
        ratio = round(sample_amount / abs(book), 4) if abs(book) > TOLERANCE else 0.0

        book_qty: Any = "无数量口径"
        if has_quantity:
            raw = row.get("SLJFYE")
            value = pd.to_numeric(raw, errors="coerce")
            book_qty = None if pd.isna(value) else round(float(value), 4)

        matched = _name_rows(inventory_rows, name)
        actual_qty = _sum(matched, "实盘数量")
        diff_qty = None
        diff_rate = None
        if isinstance(book_qty, (int, float)) and actual_qty is not None:
            diff_qty = round(float(book_qty) - actual_qty, 4)
            if abs(float(book_qty)) > TOLERANCE:
                diff_rate = round(diff_qty / float(book_qty), 4)

        remark = "已抽中"
        if not sampled:
            remark = "未抽中（抽盘范围外）"
        elif actual_qty is None:
            remark = "已抽中，未取得实盘记录"

        rows.append({
            "科目编码": code, "科目名称": name, "期末余额": book,
            "抽盘方法": SAMPLE_METHOD, "抽盘金额": sample_amount,
            "抽盘比例": ratio, "账面数量": book_qty, "实盘数量": actual_qty,
            "差异": diff_qty, "差异率": diff_rate, "备注": remark,
        })
    return pd.DataFrame(rows, columns=columns), coverage, len(picked)


# --------------------------------------------------------------------------- #
# 固定资产
# --------------------------------------------------------------------------- #
def _fixed_asset_table(frame: pd.DataFrame,
                       monitored: pd.DataFrame | None) -> pd.DataFrame:
    columns = ["科目编码", "科目名称", "期末原值", "抽盘方法", "抽盘金额", "抽盘比例", "实盘情况"]
    sub = _leaf_rows(frame, FIXED_ASSET_PREFIXES)
    if sub.empty:
        return pd.DataFrame(columns=columns)

    sub = sub.reset_index(drop=True)
    picked, _coverage = _select_sample(sub)
    asset_rows = _category_rows(monitored, "固定资产")
    rows: list[dict[str, Any]] = []
    for index, row in sub.iterrows():
        code = str(row.get("AccountCode") or "")
        name = str(row.get("AccountName") or "")
        book = round(float(row.get("QMYE") or 0.0), 2)
        sampled = index in picked
        sample_amount = round(abs(book), 2) if sampled else 0.0
        ratio = round(sample_amount / abs(book), 4) if abs(book) > TOLERANCE else 0.0

        matched = _name_rows(asset_rows, name)
        actual = _sum(matched, "实盘金额")
        if actual is None:
            situation = "未取得监盘记录"
        else:
            situation = f"已盘点（类别匹配 {len(matched)} 项），实盘金额 {money(actual)}"

        rows.append({
            "科目编码": code, "科目名称": name, "期末原值": book,
            "抽盘方法": SAMPLE_METHOD, "抽盘金额": sample_amount,
            "抽盘比例": ratio, "实盘情况": situation,
        })
    return pd.DataFrame(rows, columns=columns)


# --------------------------------------------------------------------------- #
# 盘盈盘亏
# --------------------------------------------------------------------------- #
def _gain_loss_table(monitored: pd.DataFrame | None) -> pd.DataFrame:
    columns = ["类别", "项目", "账面金额", "实盘金额", "差异", "差异原因", "处理建议"]
    if monitored is None or not len(monitored):
        return pd.DataFrame(columns=columns)

    rows: list[dict[str, Any]] = []
    for _, row in monitored.iterrows():
        diff = row.get("差异金额")
        if pd.isna(diff):
            book = row.get("账面金额")
            actual = row.get("实盘金额")
            diff = None if pd.isna(book) or pd.isna(actual) else float(book) - float(actual)
        if diff is None or pd.isna(diff) or abs(float(diff)) <= TOLERANCE:
            continue
        diff = round(float(diff), 2)
        suggestion = ("盘亏（账面大于实盘）：查明短缺原因，按权限报批后调整账面"
                      if diff > 0 else
                      "盘盈（实盘大于账面）：核实权属与入账依据，按权限报批后入账")
        rows.append({
            "类别": str(row.get("项目类别") or ""),
            "项目": str(row.get("项目名称") or ""),
            "账面金额": None if pd.isna(row.get("账面金额")) else round(float(row["账面金额"]), 2),
            "实盘金额": None if pd.isna(row.get("实盘金额")) else round(float(row["实盘金额"]), 2),
            "差异": diff,
            "差异原因": str(row.get("差异原因") or ""),
            "处理建议": suggestion,
        })
    return pd.DataFrame(rows, columns=columns)


# --------------------------------------------------------------------------- #
# 选样与匹配
# --------------------------------------------------------------------------- #
def _select_sample(sub: pd.DataFrame) -> tuple[set[int], float]:
    """按「大额必查前 10 + 其余降序补足至 60%」选样，返回 (抽中行号, 覆盖率)。"""
    amounts = pd.to_numeric(sub["QMYE"], errors="coerce").fillna(0.0).abs()
    total = float(amounts.sum())
    order = list(amounts.sort_values(ascending=False).index)
    picked = set(order[:TOP_N])
    if total <= TOLERANCE:
        return picked, 0.0
    cumulative = float(amounts.loc[order[:TOP_N]].sum())
    for index in order[TOP_N:]:
        if cumulative / total >= COVERAGE:
            break
        picked.add(index)
        cumulative += float(amounts.loc[index])
    return picked, round(cumulative / total, 4)


def _leaf_rows(frame: pd.DataFrame, prefixes: tuple[str, ...]) -> pd.DataFrame:
    """按前缀取叶子科目（父级 = 子级之和，取父级会双计）。"""
    if frame.empty:
        return frame
    codes = frame["AccountCode"].astype(str)
    all_codes = set(codes)
    leaves = {c for c in all_codes
              if not any(other != c and other.startswith(c) for other in all_codes)}
    return frame[codes.isin(leaves) & codes.str.startswith(prefixes)]


def _category_rows(monitored: pd.DataFrame | None, category: str) -> pd.DataFrame:
    if monitored is None or not len(monitored):
        return pd.DataFrame()
    mask = monitored["项目类别"].str.contains(category, na=False)
    return monitored[mask]


def _name_rows(rows: pd.DataFrame, name: str) -> pd.DataFrame:
    if rows is None or not len(rows) or not name:
        return pd.DataFrame()
    mask = rows["项目名称"].str.contains(name, regex=False, na=False)
    return rows[mask]


def _sum(rows: pd.DataFrame, column: str) -> float | None:
    if rows is None or not len(rows) or column not in rows.columns:
        return None
    values = pd.to_numeric(rows[column], errors="coerce").dropna()
    return round(float(values.sum()), 2) if len(values) else None


def _join(rows: pd.DataFrame, column: str) -> str:
    if rows is None or not len(rows) or column not in rows.columns:
        return ""
    values = [str(v).strip() for v in rows[column].tolist() if str(v).strip()]
    return "、".join(dict.fromkeys(values))


def _sum_or_none(frame: pd.DataFrame, column: str) -> float | None:
    if frame is None or not len(frame) or column not in frame.columns:
        return None
    values = pd.to_numeric(frame[column], errors="coerce").dropna()
    return round(float(values.sum()), 2) if len(values) else None
