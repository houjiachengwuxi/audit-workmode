# -*- coding: utf-8 -*-
"""账表与财务报表 API（L-01 / L-08 / E-01）。

把既有引擎能力暴露为只读 JSON：

* ``ep_ledger_accounts`` —— 科目余额表（总余额表），支持科目前缀、级次、零余额过滤；
* ``ep_ledger_gl``       —— 总分类账（按科目 + 月份汇总）；
* ``ep_ledger_detail``   —— 明细账（按科目前缀取凭证，逐笔滚动余额）；
* ``ep_ledger_vouchers`` —— 凭证查询（按科目/期间，返回完整凭证行）；
* ``ep_ledger_quantity`` —— 数量金额表（无数量列时**显式空态**，不以 0 冒充）；
* ``ep_ledger_aux``      —— 辅助户主账（无辅助核算数据时**显式空态**）；
* ``ep_statements``      —— 资产负债表 / 利润表 / 现金流量表 + 勾稽校验。

全部 GET、账套只读；不写任何文件。
"""

from __future__ import annotations

import re
from typing import Any, Optional

import pandas as pd

from workbench.accounting_standard import detect_system
from workbench.engine import financial_statements as FS
from workbench.engine import tb_report

MAX_ROWS = 5000
_CODE_RE = re.compile(r"^\s*(\d+)")


def _ledger(source: str):
    from workbench.api import _ledger as loader

    return loader(source)


def _q(query: dict[str, list[str]], key: str) -> str:
    values = query.get(key) or []
    return values[0].strip() if values and values[0] is not None else ""


def _flag(query: dict[str, list[str]], key: str, default: bool = False) -> bool:
    raw = _q(query, key).lower()
    if not raw:
        return default
    return raw in ("1", "true", "yes", "on")


def _code(value: str) -> str:
    """从「1001 - 现金」这类输入中取前导数字编码。"""
    match = _CODE_RE.match(value or "")
    return match.group(1) if match else ""


def _jsonable(value: Any) -> Any:
    from workbench.api import _jsonable as convert

    return convert(value)


def _rows(frame: pd.DataFrame) -> list[dict[str, Any]]:
    if frame is None or len(frame) == 0:
        return []
    return _jsonable(frame)


def _system(ledger: Any) -> tuple[str, dict[str, Any]]:
    detection = detect_system(ledger)
    return detection["system"], detection


def _limits(ledger: Any, detection: dict[str, Any]) -> list[str]:
    notes: list[str] = []
    candidates = detection.get("candidates") or {}
    chosen = candidates.get(detection["system"]) or {}
    if chosen.get("diff") not in (None, 0.0) and abs(float(chosen.get("diff") or 0.0)) > 0.01:
        notes.append(
            f"所选制度《{detection['system']}》资产负债表勾稽差 {chosen['diff']:,.2f}"
        )
    if detection.get("decided_by") != "勾稽":
        notes.append("制度按科目前缀打分推定（勾稽未成立），报表口径需人工复核")
    return notes


# --------------------------------------------------------------------------- #
# 科目余额表
# --------------------------------------------------------------------------- #
def ep_ledger_accounts(source: str, query: dict[str, list[str]]) -> dict[str, Any]:
    ledger = _ledger(source)
    system, detection = _system(ledger)
    sheet = tb_report.build_account_balance_sheet(ledger)

    code = _code(_q(query, "code"))
    level = _q(query, "level") or "all"
    hide_zero = _flag(query, "hide_zero", False)
    only_leaf = level == "leaf"
    only_top = level in ("1", "top")

    view = sheet
    if code:
        view = view[view["科目编码"].astype(str).str.startswith(code)]
    keyword = _q(query, "q").strip()
    if keyword:  # 关键词过滤（编码或名称包含）；此前 q 被静默忽略致全表返回
        haystack = view["科目编码"].astype(str) + " " + view["科目名称"].astype(str)
        view = view[haystack.str.contains(keyword, regex=False, na=False)]
    if only_leaf or only_top:
        codes = [str(value) for value in sheet["科目编码"]]
        top, leaves = tb_report._prefix_relations(codes)
        keep = set(leaves if only_leaf else top)
        view = view[view["科目编码"].astype(str).isin(keep)]
    if hide_zero:
        value_columns = ["期初借方", "期初贷方", "本期借方发生", "本期贷方发生",
                         "期末借方", "期末贷方"]
        nonzero = view[value_columns].fillna(0.0).abs().sum(axis=1) > 0.005
        view = view[nonzero]

    total = int(len(view))
    rows = _rows(view.head(MAX_ROWS))
    check = tb_report.build_trial_balance_check(ledger)

    return {
        "system": system,
        "decided_by": detection.get("decided_by"),
        "rows": rows,
        "total": total,
        "returned": len(rows),
        "truncated": total > len(rows),
        "balance_check": check,
        "limits": _limits(ledger, detection),
        "columns": ["科目编码", "科目名称", "余额方向", "期初借方", "期初贷方",
                    "本期借方发生", "本期贷方发生", "期末借方", "期末贷方"],
    }


# --------------------------------------------------------------------------- #
# 分月科目发生及余额表
# --------------------------------------------------------------------------- #
def ep_ledger_monthly(source: str, query: dict[str, list[str]]) -> dict[str, Any]:
    """分月科目发生及余额表（一级科目 × 12 个月）。

    只取一级科目（无上级），避免父子双计；每月期末余额 = 期初 + 累计（借−贷，按方向）。
    """
    ledger = _ledger(source)
    code = _code(_q(query, "code"))
    balances = getattr(ledger, "balances", None)
    accounts = getattr(ledger, "accounts", None)
    vouchers = getattr(ledger, "vouchers", None)
    if not isinstance(balances, pd.DataFrame) or balances.empty:
        return {"rows": [], "total": 0, "note": "该账套无科目余额表，无法生成分月余额表"}
    if not isinstance(vouchers, pd.DataFrame) or vouchers.empty:
        return {"rows": [], "total": 0, "note": "该账套无凭证表，无法生成分月余额表"}

    all_codes = [str(value) for value in balances["AccountCode"]]
    top, _leaves = tb_report._prefix_relations(all_codes)
    if code:
        top = [item for item in top if item.startswith(code)]

    name_map: dict[str, tuple[str, str]] = {}
    if isinstance(accounts, pd.DataFrame) and len(accounts):
        for item in accounts.to_dict("records"):
            name_map[str(item.get("AccountCode"))] = (
                str(item.get("AccountName") or ""), str(item.get("Direction") or ""))
    opening_map = {
        str(item.get("AccountCode")): float(item.get("QCYE") or 0.0)
        for item in balances.to_dict("records")
    }

    frame = vouchers.copy()
    frame["Date"] = pd.to_datetime(frame["Date"], errors="coerce")
    frame = frame[frame["Date"].notna()]
    if frame.empty:
        return {"rows": [], "total": 0, "note": "凭证日期为空，无法生成分月余额表"}
    years = sorted({int(value.year) for value in frame["Date"]})
    year = _q(query, "year") or str(years[-1])
    try:
        year_int = int(year)
    except ValueError:
        raise ValueError("year 必须是四位年份")
    frame = frame[frame["Date"].dt.year == year_int]
    frame["month"] = frame["Date"].dt.strftime("%Y-%m")

    rows: list[dict[str, Any]] = []
    for account_code in top:
        name, direction = name_map.get(account_code, ("", ""))
        part = frame[frame["AccountCode"].astype(str).str.startswith(account_code)]
        kind = FS._direction_kind(direction)
        running = opening_map.get(account_code, 0.0)
        for month in sorted(part["month"].unique()):
            items = part[part["month"] == month]
            debit = float(items["JF"].apply(lambda value: float(value or 0.0)).sum())
            credit = float(items["DF"].apply(lambda value: float(value or 0.0)).sum())
            delta = (debit - credit) if kind != "贷" else (credit - debit)
            rows.append({
                "科目编码": account_code,
                "科目名称": name,
                "期间": month,
                "期初余额": round(running, 2),
                "本期借方": round(debit, 2),
                "本期贷方": round(credit, 2),
                "期末余额": round(running + delta, 2),
                "方向": direction,
            })
            running += delta

    return {
        "rows": rows[:MAX_ROWS],
        "total": len(rows),
        "returned": min(len(rows), MAX_ROWS),
        "truncated": len(rows) > MAX_ROWS,
        "year": year_int,
        "note": "" if rows else f"{year_int} 年无凭证发生额",
    }


# --------------------------------------------------------------------------- #
# 总分类账（按月份汇总）
# --------------------------------------------------------------------------- #
def ep_ledger_gl(source: str, query: dict[str, list[str]]) -> dict[str, Any]:
    ledger = _ledger(source)
    code = _code(_q(query, "code"))
    if not code:
        raise ValueError("总分类账需要 ?code= 科目编码")

    accounts = getattr(ledger, "accounts", None)
    balances = getattr(ledger, "balances", None)
    name = ""
    direction = ""
    opening = 0.0
    if isinstance(accounts, pd.DataFrame) and len(accounts):
        hit = accounts[accounts["AccountCode"].astype(str) == code]
        if len(hit):
            name = str(hit.iloc[0].get("AccountName") or "")
            direction = str(hit.iloc[0].get("Direction") or "")
    if isinstance(balances, pd.DataFrame) and len(balances):
        hit = balances[balances["AccountCode"].astype(str) == code]
        if len(hit):
            opening = float(hit.iloc[0].get("QCYE") or 0.0)
            name = name or str(hit.iloc[0].get("AccountName") or "")
            direction = direction or str(hit.iloc[0].get("Direction") or "")

    vouchers = getattr(ledger, "vouchers", None)
    if not isinstance(vouchers, pd.DataFrame) or vouchers.empty:
        return {"account": {"code": code, "name": name, "direction": direction},
                "rows": [], "total": 0, "note": "该账套无凭证表，无法生成总分类账"}

    subset = vouchers[
        vouchers["AccountCode"].astype(str).str.startswith(code)
    ].copy()
    subset["Date"] = pd.to_datetime(subset["Date"], errors="coerce")
    subset = subset[subset["Date"].notna()]
    subset["month"] = subset["Date"].dt.strftime("%Y-%m")

    kind = FS._direction_kind(direction)
    rows: list[dict[str, Any]] = []
    running = opening
    for month in sorted(subset["month"].unique()):
        part = subset[subset["month"] == month]
        debit = float(part["JF"].apply(lambda value: float(value or 0.0)).sum())
        credit = float(part["DF"].apply(lambda value: float(value or 0.0)).sum())
        delta = (debit - credit) if kind != "贷" else (credit - debit)
        running += delta
        rows.append({
            "期间": month,
            "期初余额": round(running - delta, 2),
            "本期借方": round(debit, 2),
            "本期贷方": round(credit, 2),
            "期末余额": round(running, 2),
            "方向": direction,
        })

    return {
        "account": {"code": code, "name": name, "direction": direction},
        "rows": rows,
        "total": len(rows),
        "opening": round(opening, 2),
        "closing": round(running, 2),
        "note": "" if rows else "该科目在本期无凭证发生额",
    }


# --------------------------------------------------------------------------- #
# 明细账
# --------------------------------------------------------------------------- #
def ep_ledger_detail(source: str, query: dict[str, list[str]]) -> dict[str, Any]:
    ledger = _ledger(source)
    code = _code(_q(query, "code"))
    if not code:
        raise ValueError("明细账需要 ?code= 科目编码")
    period = _q(query, "period")

    accounts = getattr(ledger, "accounts", None)
    balances = getattr(ledger, "balances", None)
    name = ""
    direction = ""
    opening = 0.0
    if isinstance(accounts, pd.DataFrame) and len(accounts):
        hit = accounts[accounts["AccountCode"].astype(str) == code]
        if len(hit):
            name = str(hit.iloc[0].get("AccountName") or "")
            direction = str(hit.iloc[0].get("Direction") or "")
    if isinstance(balances, pd.DataFrame) and len(balances):
        hit = balances[balances["AccountCode"].astype(str) == code]
        if len(hit):
            opening = float(hit.iloc[0].get("QCYE") or 0.0)
            name = name or str(hit.iloc[0].get("AccountName") or "")
            direction = direction or str(hit.iloc[0].get("Direction") or "")

    vouchers = getattr(ledger, "vouchers", None)
    if not isinstance(vouchers, pd.DataFrame) or vouchers.empty:
        return {"account": {"code": code, "name": name, "direction": direction},
                "rows": [], "total": 0, "opening": opening,
                "note": "该账套无凭证表，无法生成明细账"}

    subset = vouchers[
        vouchers["AccountCode"].astype(str).str.startswith(code)
    ].copy()
    subset["Date"] = pd.to_datetime(subset["Date"], errors="coerce")
    subset = subset[subset["Date"].notna()]
    if period:
        subset = subset[subset["Date"].dt.strftime("%Y-%m") == period]
    subset = subset.sort_values(["Date", "VoucherID", "OrderNumber"], kind="stable")

    kind = FS._direction_kind(direction)
    running = opening
    rows: list[dict[str, Any]] = []
    for item in subset.to_dict("records"):
        debit = float(item.get("JF") or 0.0)
        credit = float(item.get("DF") or 0.0)
        delta = (debit - credit) if kind != "贷" else (credit - debit)
        running += delta
        rows.append({
            "日期": str(item.get("Date"))[:10],
            "凭证号": f"{item.get('VoucherType') or ''}-{item.get('VoucherNumber') or ''}",
            "凭证ID": item.get("VoucherID"),
            "摘要": item.get("ZY") or "",
            "科目编码": str(item.get("AccountCode")),
            "科目名称": item.get("AccountName") or "",
            "借方": round(debit, 2),
            "贷方": round(credit, 2),
            "余额": round(running, 2),
            "方向": direction,
        })

    total = len(rows)
    return {
        "account": {"code": code, "name": name, "direction": direction},
        "rows": rows[:MAX_ROWS],
        "total": total,
        "returned": min(total, MAX_ROWS),
        "truncated": total > MAX_ROWS,
        "opening": round(opening, 2),
        "closing": round(running, 2),
        "period": period,
        "note": "" if rows else "该科目在所选期间无凭证发生额",
    }


# --------------------------------------------------------------------------- #
# 凭证查询
# --------------------------------------------------------------------------- #
def ep_ledger_vouchers(source: str, query: dict[str, list[str]]) -> dict[str, Any]:
    ledger = _ledger(source)
    code = _code(_q(query, "code"))
    period = _q(query, "period")
    voucher_id = _q(query, "voucher_id")

    vouchers = getattr(ledger, "vouchers", None)
    if not isinstance(vouchers, pd.DataFrame) or vouchers.empty:
        return {"rows": [], "total": 0, "note": "该账套无凭证表"}

    frame = vouchers.copy()
    frame["Date"] = pd.to_datetime(frame["Date"], errors="coerce")
    frame = frame[frame["Date"].notna()]
    if period:
        frame = frame[frame["Date"].dt.strftime("%Y-%m") == period]

    # 凭证主键 = （日期, 凭证类型, 凭证号）。本账套 VoucherID 是行级 ID（806 行=806 个值），
    # 不能用于分组；凭证号每月重编，必须带日期。该口径与 normalize.validate_ledger、
    # analysis._Vch、api_report._voucher_counts 保持一致。
    frame["_vdate"] = frame["Date"].dt.strftime("%Y%m%d")
    frame["_vtype"] = frame["VoucherType"].fillna("").astype(str).str.strip()
    frame["_vnum"] = frame["VoucherNumber"].fillna("").astype(str).str.strip()
    keys = ["_vdate", "_vtype", "_vnum"]

    if voucher_id:
        # voucher_id 仍是行级 ID：定位该行所属凭证，再返回整张凭证。
        hit = frame[frame["VoucherID"].astype(str) == voucher_id]
        frame = frame.merge(hit[keys].drop_duplicates(), on=keys, how="inner")
    elif code:
        hit = frame[frame["AccountCode"].astype(str).str.startswith(code)]
        frame = frame.merge(hit[keys].drop_duplicates(), on=keys, how="inner")

    frame = frame.sort_values(keys + ["OrderNumber"], kind="stable")
    grouped: list[dict[str, Any]] = []
    for key, part in frame.groupby(keys, sort=False):
        lines = _jsonable(part[[
            "AccountCode", "AccountName", "ZY", "JF", "DF", "OrderNumber"
        ]].rename(columns={"AccountCode": "科目编码", "AccountName": "科目名称",
                           "ZY": "摘要", "JF": "借方", "DF": "贷方",
                           "OrderNumber": "行号"}))
        first = part.iloc[0]
        debit = round(float(part["JF"].apply(lambda v: float(v or 0.0)).sum()), 2)
        credit = round(float(part["DF"].apply(lambda v: float(v or 0.0)).sum()), 2)
        grouped.append({
            "凭证键": "|".join(str(x) for x in key),
            "凭证ID": _jsonable(first.get("VoucherID")),
            "日期": str(first.get("Date"))[:10],
            "凭证类型": _jsonable(first.get("VoucherType")) or "",
            "凭证号": _jsonable(first.get("VoucherNumber")) or "",
            "摘要": _jsonable(first.get("ZY")) or "",
            "行数": len(lines),
            "借方合计": debit,
            "贷方合计": credit,
            "借贷平衡": abs(debit - credit) < 0.01,
            "行": lines,
        })

    return {
        "rows": grouped[:MAX_ROWS],
        "total": len(grouped),
        "returned": min(len(grouped), MAX_ROWS),
        "truncated": len(grouped) > MAX_ROWS,
        "note": "" if grouped else "所选条件无凭证",
    }


# --------------------------------------------------------------------------- #
# 数量金额表 / 辅助户主账（无数据时显式空态）
# --------------------------------------------------------------------------- #
def ep_ledger_quantity(source: str, query: dict[str, list[str]]) -> dict[str, Any]:
    ledger = _ledger(source)
    balances = getattr(ledger, "balances", None)
    if not isinstance(balances, pd.DataFrame) or balances.empty:
        return {"rows": [], "total": 0, "note": "该账套无科目余额表，无法生成数量金额表"}

    quantity_columns = [c for c in balances.columns
                        if any(token in str(c).upper() for token in ("SL", "QTY", "QUANTITY"))]
    if not quantity_columns:
        return {
            "rows": [], "total": 0,
            "note": "该账套科目余额表不含数量列（SL/Qty），数量金额表不可用；不以 0 冒充",
        }

    code = _code(_q(query, "code"))
    view = balances
    if code:
        view = view[view["AccountCode"].astype(str).str.startswith(code)]
    return {
        "rows": _rows(view.head(MAX_ROWS)),
        "total": int(len(view)),
        "quantity_columns": quantity_columns,
        "note": "",
    }


def ep_ledger_aux(source: str, query: dict[str, list[str]]) -> dict[str, Any]:
    ledger = _ledger(source)
    extras = getattr(ledger, "extras", None) or {}
    # 归一后的辅助核算层键名（.ecpa 入口统一写 extras['aux_balances']，
    # .eadt 底稿库写 extras['wp_aux_balances']）。旧版只认 AccountAlternative 系列，
    # 而两个真入口都不使用那些键名，导致 1431 行辅助余额被误报为“无辅助核算”。
    preferred = (
        "aux_balances", "wp_aux_balances",
        "AccountAlternative", "AccountAlternativeBalance", "AuxBalance",
    )
    for key in preferred:
        frame = extras.get(key) if isinstance(extras, dict) else None
        if isinstance(frame, pd.DataFrame) and len(frame):
            return {"rows": _rows(frame.head(MAX_ROWS)), "total": int(len(frame)),
                    "source_table": key, "note": ""}
    return {
        "rows": [], "total": 0,
        "note": "该账套无辅助核算余额表（extras.aux_balances / wp_aux_balances 均无数据），辅助户主账不可用；不以 0 冒充",
    }


# --------------------------------------------------------------------------- #
# 财务报表
# --------------------------------------------------------------------------- #
def ep_statements(source: str, query: dict[str, list[str]]) -> dict[str, Any]:
    ledger = _ledger(source)
    system_query = _q(query, "system")
    system, detection = _system(ledger)
    if system_query:
        system = system_query

    adjustments = getattr(ledger, "adjustments", None)
    has_adjustments = isinstance(adjustments, pd.DataFrame) and len(adjustments) > 0
    basis_query = _q(query, "basis").lower()
    if basis_query in ("audited", "unaudited"):
        basis = basis_query
    elif basis_query:
        # B2 收紧（2026-11-19 契约回归）：报表口径直接影响数字展示，
        # 未知 basis 不再静默回落，改为 400 + 允许值文案（显式契约变更，快照已更新）。
        raise ValueError(
            f"basis 参数非法：{basis_query!r}（允许 audited/unaudited；缺省=按调整分录自动）")
    else:
        # 报告阶段默认看审定口径（含调整分录）；无调整时就是未审数，两者等价
        basis = "audited" if has_adjustments else "unaudited"
    view = ledger
    if basis == "audited":
        from workbench.adjustment_overlay import effective_adjustments
        from workbench.engine.adjustments import apply_adjustments

        view = apply_adjustments(ledger, effective_adjustments(ledger), system=system)

    statements = FS.build_financial_statements(view, system=system)
    balance_sheet = statements["balance_sheet"]
    income_statement = statements["income_statement"]
    cash_flow = statements["cash_flow_statement"]
    cash_detail = statements["cash_flow_detail"]
    check = statements["check"]

    def _payload(frame: pd.DataFrame) -> dict[str, Any]:
        return {
            "rows": _rows(frame),
            "total": int(len(frame)),
            "system": frame.attrs.get("system", system),
            "note": frame.attrs.get("note") or frame.attrs.get("reason") or "",
            "catch_all": frame.attrs.get("catch_all_accounts") or {},
        }

    return {
        "system": system,
        "detected_by": detection.get("decided_by"),
        "basis": basis,
        "basis_note": ("已应用调整分录（审定口径）" if basis == "audited"
                       else "未应用调整分录（未审口径）"),
        "balance_sheet": _payload(balance_sheet),
        "income_statement": _payload(income_statement),
        "cash_flow_statement": _payload(cash_flow),
        "cash_flow_detail": _payload(cash_detail),
        "check": _jsonable(check),
        "limits": _limits(ledger, detection),
    }


def ep_ledger_periods(source: str) -> dict[str, Any]:
    """可用会计期间（来自凭证日期），供界面期间筛选。"""
    ledger = _ledger(source)
    vouchers = getattr(ledger, "vouchers", None)
    if not isinstance(vouchers, pd.DataFrame) or vouchers.empty:
        return {"periods": [], "note": "该账套无凭证表，期间不可用"}
    dates = pd.to_datetime(vouchers.get("Date"), errors="coerce").dropna()
    if dates.empty:
        return {"periods": [], "note": "凭证日期为空，期间不可用"}
    months = sorted({value.strftime("%Y-%m") for value in dates})
    return {
        "periods": months,
        "min": months[0],
        "max": months[-1],
        "note": "",
    }
