# -*- coding: utf-8 -*-
"""账套新鲜度检查 ``LEDGER-FRESHNESS-01``：账套凭证 vs 客户最新凭证清单。

背景
----
客户在审计期间补录凭证（实测：记359–362，合计 283,334.53 元）后，若审计师仍用
旧账套出表，净利润会多计 279,040.81 元，而软件**零提示**。本检查用客户提供的
最新凭证清单（``ledger.extras['customer_voucher_list']``）与账套凭证表比对，
账套凭证少于清单即判定账套过期（``severity="stop"``）。

比对口径（第五轮复测 P0-1/P0-2）
--------------------------------
- 清单含**日期/期间**列时，按「期间 + 凭证字号」建键，并**同时比对凭证金额**：
  账套同号但金额不同（如结转凭证占用 359/360）仍判缺失，避免跨月/同号误判通过；
- 清单无期间列时，退回「凭证号」比对（无法区分跨月重号，note 中明确提示）；
- 客户侧「结转损益 / 结转未分配利润」分录由账套自动生成，不参与补录凭证比对。

生产接线
--------
:func:`attach_customer_vouchers` 在加载账套后自动在同目录/客户资料目录寻找
「*凭证*清单/新增/补录*.xls(x)/csv」，写入 ``extras``；也可显式传路径。

只读约束
--------
本模块**不修改** ``ledger`` 的账务数据，也不落盘；无清单时返回 ``None``，由调用方
转为 ``not_applicable``（``required_input="客户凭证清单"``）。
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Optional

import pandas as pd

__all__ = [
    "RULE_ID",
    "check_ledger_freshness",
    "attach_customer_vouchers",
    "find_customer_voucher_file",
    "read_customer_vouchers",
]

RULE_ID = "LEDGER-FRESHNESS-01"

#: 客户清单在 extras 中的首选键名
PRIMARY_KEY = "customer_voucher_list"

#: note 中最多列出的缺失凭证条数
MAX_LISTED = 20

_DIGITS_RE = re.compile(r"\d+")
#: 「结转损益 / 结转未分配利润」类自动分录，不参与补录凭证比对
_CLOSING_RE = re.compile(r"结转.*(损益|本年利润|未分配利润|利润分配)")

_PERIOD_COLUMNS = ("凭证日期", "日期", "会计期间", "期间", "月份", "年月")
_TYPE_COLUMNS = ("凭证类别", "凭证字", "凭证类型")
_SUMMARY_COLUMNS = ("摘要", "凭证摘要")
_DEBIT_COLUMNS = ("借方金额", "借方发生额", "借方")
_CREDIT_COLUMNS = ("贷方金额", "贷方发生额", "贷方")
_AMOUNT_COLUMNS = ("金额", "发生额")

#: 文件名命中这些词且含「凭证」时，视为客户最新凭证清单
_FILE_HINTS = ("清单", "新增", "补录")


def _norm(value: Any) -> str:
    """凭证号归一化：去空白与数值型小数尾（``359.0`` -> ``359``）。"""
    text = str(value if value is not None else "").strip()
    if text.lower() in ("", "nan", "none", "nat"):
        return ""
    if text.endswith(".0"):
        text = text[:-2]
    return text


def _voucher_key(value: Any) -> str:
    """凭证号的数字部分，去掉前导零（兼容清单「001」与账套「1」）。"""
    digits = "".join(_DIGITS_RE.findall(_norm(value)))
    return digits.lstrip("0") or ("0" if digits else "")


def _period(value: Any) -> str:
    """把日期/期间列归一为 ``YYYY-MM``；无法识别返回空串。"""
    text = _norm(value)
    if not text:
        return ""
    if re.fullmatch(r"\d{6,8}", text):
        month = int(text[4:6])
        if 1 <= month <= 12:
            return f"{text[:4]}-{month:02d}"
    stamp = pd.to_datetime(text, errors="coerce")
    if not pd.isna(stamp):
        return stamp.strftime("%Y-%m")
    matched = re.search(r"(20\d{2})\D{0,2}(\d{1,2})", text)
    if matched:
        month = int(matched.group(2))
        if 1 <= month <= 12:
            return f"{matched.group(1)}-{month:02d}"
    return ""


def _label(type_value: Any, number_value: Any) -> str:
    """凭证标识：账套号常已含字（``记359``），清单则把字与号分列——统一为 ``记359``。"""
    number = _norm(number_value)
    if not number:
        return ""
    digits = _voucher_key(number)
    if not digits:
        return number
    prefix = "".join(char for char in number if not char.isdigit()).strip(" .-_#")
    if not prefix:
        type_text = _norm(type_value)
        if type_text in {"记", "收", "付", "转", "银", "现", "调"}:
            prefix = type_text
    return f"{prefix}{digits}"


def _is_present(value: Any, ledger_keys: set[str]) -> bool:
    key = _norm(value)
    if not key:
        return True  # 空行不算缺失
    return key in ledger_keys or _voucher_key(value) in ledger_keys


def _voucher_keys(values: Any) -> tuple[set[str], list[str]]:
    """由凭证号序列生成匹配键（原文 + 纯数字）与**去重**数字序列。"""
    keys: set[str] = set()
    numbers: list[str] = []
    seen: set[str] = set()
    for value in values:
        text = _norm(value)
        if not text:
            continue
        keys.add(text)
        digits = _voucher_key(value)
        if digits:
            keys.add(digits)
            if digits not in seen:
                seen.add(digits)
                numbers.append(digits)
    return keys, numbers


def _pick_column(columns: list[str], *needles: str) -> Optional[str]:
    for needle in needles:
        for column in columns:
            if needle in column:
                return column
    return None


def _to_amount(value: Any) -> float:
    if value is None:
        return 0.0
    text = str(value).strip().replace(",", "")
    if not text or text.lower() in ("nan", "none", "nat", "inf", "-inf"):
        return 0.0
    try:
        number = float(text)
    except ValueError:
        return 0.0
    return number if pd.notna(number) else 0.0


def _find_customer_list(extras: Any) -> tuple[str, pd.DataFrame] | None:
    """从 ``extras`` 找客户凭证清单：优先固定键名，其次按列名识别。"""
    if not isinstance(extras, dict) or not extras:
        return None
    frame = extras.get(PRIMARY_KEY)
    if isinstance(frame, pd.DataFrame) and len(frame):
        return PRIMARY_KEY, frame
    for key, value in extras.items():
        if not isinstance(value, pd.DataFrame) or not len(value):
            continue
        columns = [str(col) for col in value.columns]
        has_no = any("凭证号" in col for col in columns)
        has_amount = any(("金额" in col) or ("借方" in col) for col in columns)
        if has_no and has_amount:
            return str(key), value
    return None


# --------------------------------------------------------------------------- #
# 生产接线：读取并挂载客户凭证清单
# --------------------------------------------------------------------------- #
def read_customer_vouchers(path: str | Path) -> pd.DataFrame:
    """读取客户凭证清单（xlsx/xls/csv），列名去空白；空表也原样返回。"""
    target = Path(path)
    suffix = target.suffix.lower()
    if suffix in (".xlsx", ".xlsm", ".xls"):
        frame = pd.read_excel(target)
    elif suffix == ".csv":
        frame = None
        for encoding in ("utf-8-sig", "gbk"):
            try:
                frame = pd.read_csv(target, encoding=encoding)
                break
            except UnicodeDecodeError:
                continue
        if frame is None:  # pragma: no cover - 取决于文件编码
            raise ValueError(f"无法识别 CSV 编码：{target}")
    else:
        raise ValueError(f"客户凭证清单只支持 xlsx/xls/csv：{target}")
    frame.columns = [str(column).strip() for column in frame.columns]
    return frame


def find_customer_voucher_file(source: str | Path) -> Optional[Path]:
    """在账套同级目录（含一级子目录）寻找客户最新凭证清单。"""
    origin = Path(source)
    bases = [origin if origin.is_dir() else origin.parent]
    bases.append(bases[0].parent)
    for base in bases:
        if not base.is_dir():
            continue
        candidates: list[Path] = []
        for pattern in ("*.xlsx", "*.xlsm", "*.xls", "*.csv"):
            candidates.extend(sorted(base.glob(pattern)))
        for child in sorted(base.iterdir()):
            if not child.is_dir() or child.name.startswith("."):
                continue
            for pattern in ("*.xlsx", "*.xlsm", "*.xls", "*.csv"):
                candidates.extend(sorted(child.glob(pattern)))
        for path in candidates:
            name = path.name
            if "凭证" in name and any(hint in name for hint in _FILE_HINTS):
                return path
    return None


def attach_customer_vouchers(ledger: Any, path: str | Path | None = None,
                             *, auto: bool = True) -> bool:
    """把客户凭证清单挂到 ``ledger.extras[PRIMARY_KEY]``；返回是否挂载成功。

    未显式给 ``path`` 且 ``auto=True`` 时，在账套目录及一级子目录自动发现。
    失败（找不到/读不了）不抛错，只返回 ``False``，由新鲜度规则如实标「未执行」。
    """
    target = Path(path) if path else (find_customer_voucher_file(
        getattr(ledger, "source", "") or "") if auto else None)
    if target is None or not target.exists():
        return False
    try:
        frame = read_customer_vouchers(target)
    except (OSError, ValueError):
        return False
    if not isinstance(frame, pd.DataFrame) or frame.empty:
        return False
    extras = getattr(ledger, "extras", None)
    if not isinstance(extras, dict):
        extras = {}
        ledger.extras = extras
    extras[PRIMARY_KEY] = frame
    extras.setdefault("customer_voucher_source", str(target))
    return True


# --------------------------------------------------------------------------- #
# 比对
# --------------------------------------------------------------------------- #
def _customer_groups(frame: pd.DataFrame, *, number_col: str,
                     period_col: Optional[str], type_col: Optional[str],
                     summary_col: Optional[str], debit_col: Optional[str],
                     credit_col: Optional[str], amount_col: Optional[str],
                     ) -> dict[tuple[str, str], dict[str, Any]]:
    """按「期间 + 凭证标识」聚合客户清单（同一凭证多行金额相加）。"""
    groups: dict[tuple[str, str], dict[str, Any]] = {}
    for _, row in frame.iterrows():
        number = _norm(row.get(number_col))
        if not number:
            continue
        summary = _norm(row.get(summary_col)) if summary_col else ""
        if summary and _CLOSING_RE.search(summary):
            continue
        label = _label(row.get(type_col) if type_col else "", number)
        digits = _voucher_key(number)
        period = _period(row.get(period_col)) if period_col else ""
        key = (period, label or digits or number)
        group = groups.setdefault(key, {
            "label": label or digits or number, "digits": digits,
            "period": period, "debit": 0.0, "credit": 0.0, "single": 0.0,
            "rows": 0,
        })
        if debit_col or credit_col:
            group["debit"] += abs(_to_amount(row.get(debit_col))) if debit_col else 0.0
            group["credit"] += abs(_to_amount(row.get(credit_col))) if credit_col else 0.0
        else:
            group["single"] += abs(_to_amount(row.get(amount_col)))
        group["rows"] += 1
    for group in groups.values():
        group["amount"] = (max(group["debit"], group["credit"])
                           if (debit_col or credit_col) else group["single"])
    return groups


def _ledger_index(vouchers: Any) -> tuple[dict[str, dict[str, dict]], dict[str, dict], int]:
    """账套凭证索引：``按期间`` 与 ``全期间`` 两套「凭证标识 -> 汇总」。"""
    by_period: dict[str, dict[str, dict]] = {}
    by_label: dict[str, dict] = {}
    if not isinstance(vouchers, pd.DataFrame) or not len(vouchers) \
            or "VoucherNumber" not in vouchers.columns:
        return by_period, by_label, 0
    has_date = "Date" in vouchers.columns
    has_type = "VoucherType" in vouchers.columns
    records: dict[tuple[str, str], dict] = {}
    for _, row in vouchers.iterrows():
        number = _norm(row.get("VoucherNumber"))
        if not number:
            continue
        label = _label(row.get("VoucherType") if has_type else "", number)
        digits = _voucher_key(number)
        period = _period(row.get("Date")) if has_date else ""
        key = (period, label or digits or number)
        record = records.setdefault(key, {
            "label": label or digits or number, "digits": digits,
            "period": period, "debit": 0.0, "credit": 0.0,
        })
        record["debit"] += abs(_to_amount(row.get("JF")))
        record["credit"] += abs(_to_amount(row.get("DF")))
    for record in records.values():
        record["amount"] = max(record["debit"], record["credit"])
    for (period, label), record in records.items():
        bucket = by_period.setdefault(period, {})
        bucket[label] = record
        if record["digits"]:
            bucket.setdefault(record["digits"], record)
        by_label[label] = record
        if record["digits"]:
            by_label.setdefault(record["digits"], record)
    return by_period, by_label, len(records)


def _match(group: dict[str, Any], by_period: dict[str, dict[str, dict]],
           by_label: dict[str, dict], use_period: bool) -> Optional[dict]:
    pools: list[dict[str, dict]] = []
    if use_period:
        if group["period"]:
            pools.append(by_period.get(group["period"], {}))
        else:
            pools.append(by_label)
    else:
        pools.append(by_label)
    for pool in pools:
        for key in (group["label"], group["digits"]):
            if not key or key not in pool:
                continue
            record = pool[key]
            # 有期间时同时校验金额：同号不同额说明该号被结转等凭证占用
            if use_period and group["amount"] > 0 \
                    and abs(float(record.get("amount") or 0.0) - group["amount"]) > 0.01:
                continue
            return record
    return None


def check_ledger_freshness(ledger: Any) -> Optional[dict[str, Any]]:
    """比对账套凭证与客户最新凭证清单。

    返回 ``None`` 表示无可比对清单；否则返回 finding 字典（``passed`` / ``applicable``
    / ``severity`` / ``note`` / ``context`` 等）。只读，不修改 ``ledger``。
    """
    found = _find_customer_list(getattr(ledger, "extras", None))
    if found is None:
        return None
    source_key, frame = found

    columns = [str(col) for col in frame.columns]
    number_col = _pick_column(columns, "凭证号")
    if number_col is None:  # 防御：识别阶段已要求含"凭证号"
        return None

    period_col = _pick_column(columns, *_PERIOD_COLUMNS)
    type_col = _pick_column(columns, *_TYPE_COLUMNS)
    summary_col = _pick_column(columns, *_SUMMARY_COLUMNS)
    debit_col = _pick_column(columns, *_DEBIT_COLUMNS)
    credit_col = _pick_column(columns, *_CREDIT_COLUMNS)
    amount_col = None if (debit_col or credit_col) else _pick_column(
        columns, *_AMOUNT_COLUMNS)

    customer_groups = _customer_groups(
        frame, number_col=number_col, period_col=period_col, type_col=type_col,
        summary_col=summary_col, debit_col=debit_col, credit_col=credit_col,
        amount_col=amount_col)
    use_period = period_col is not None

    vouchers = getattr(ledger, "vouchers", None)
    by_period, by_label, ledger_count = _ledger_index(vouchers)
    ledger_rows = len(vouchers) if isinstance(vouchers, pd.DataFrame) else 0

    missing: list[dict[str, Any]] = []
    if customer_groups:
        for group in customer_groups.values():
            if _match(group, by_period, by_label, use_period) is None:
                missing.append(group)
    else:  # 无有效凭证行：退回原有"清单有号、账套没有"的判定
        list_keys, _ = _voucher_keys(frame[number_col].tolist())
        ledger_keys: set[str] = set()
        if isinstance(vouchers, pd.DataFrame) and len(vouchers) \
                and "VoucherNumber" in vouchers.columns:
            ledger_keys, _ = _voucher_keys(vouchers["VoucherNumber"].tolist())
        if not list_keys:
            return None
        for _, row in frame.iterrows():
            if not _is_present(row.get(number_col), ledger_keys):
                number = _norm(row.get(number_col))
                missing.append({"label": number, "period": "", "amount": 0.0,
                                "digits": _voucher_key(number)})

    missing_numbers = [group["label"] for group in missing]
    missing_amount = sum(float(group.get("amount") or 0.0) for group in missing)

    _, list_numbers = _voucher_keys(frame[number_col].tolist())
    ledger_numbers: list[str] = []
    if isinstance(vouchers, pd.DataFrame) and len(vouchers) \
            and "VoucherNumber" in vouchers.columns:
        _, ledger_numbers = _voucher_keys(vouchers["VoucherNumber"].tolist())

    list_count = len(list_numbers)
    ledger_max = max((int(x) for x in ledger_numbers), default=0)
    list_max = max((int(x) for x in list_numbers), default=0)
    basis = "期间+凭证号+金额" if use_period else "凭证号（清单无期间列）"

    is_missing = bool(missing_numbers)
    if is_missing:
        shown = "、".join(missing_numbers[:MAX_LISTED])
        if len(missing_numbers) > MAX_LISTED:
            shown += f" 等 {len(missing_numbers)} 张"
        note = (
            f"账套凭证少于客户最新凭证清单：账套 {ledger_count} 张/最大号 {ledger_max}，"
            f"清单 {list_count} 张/最大号 {list_max}；比对口径 {basis}；"
            f"缺失凭证 {shown}，金额合计 {missing_amount:,.2f} 元。"
            "请向客户索取更新后的账套后重新取数。"
        )
    else:
        note = (
            f"账套凭证与客户最新凭证清单一致：账套 {ledger_count} 张/最大号 {ledger_max}，"
            f"清单 {list_count} 张/最大号 {list_max}；比对口径 {basis}。"
        )

    return {
        "rule_id": RULE_ID,
        "name": "账套凭证与客户最新凭证清单一致性",
        "level": "表间",
        "severity": "stop",
        "passed": not is_missing,
        "applicable": True,
        "expected": list_count,
        "actual": ledger_count,
        "diff": float(ledger_count - list_count) if is_missing else 0.0,
        "on_fail": "停止，向客户索取更新后的账套（含补录凭证）后重新取数",
        "source": "客户凭证清单",
        "expressions": [
            f"账套凭证 {ledger_count} 张（最大号 {ledger_max}）",
            f"客户清单 {list_count} 张（最大号 {list_max}）",
        ],
        "status": "native",
        "note": note,
        "context": {
            "kind": "ledger_freshness",
            "list_key": source_key,
            "ledger_vouchers": ledger_count,
            "list_vouchers": list_count,
            "ledger_voucher_rows": ledger_rows,
            "ledger_max_no": ledger_max,
            "list_max_no": list_max,
            "period_basis": basis,
            "missing_vouchers": missing_numbers,
            "missing_amount": round(missing_amount, 2),
        },
    }
