# -*- coding: utf-8 -*-
"""往来户余额方向异常识别与重分类建议（只读，不落盘）。

背景
----
科目级红字分析（``analysis.red_balance_analysis``）只能看到"科目合计"，看不到
"往来户反向余额"。实测：应收账款 817 户中 158 户为贷方余额（合计 -7,114,390.40），
应付账款 425 户中 222 户为借方余额（合计 -4,043,867.41）。这类余额按报表列报口径
应重分类（应收贷方 → 预收账款；应付借方 → 预付账款），否则资产与负债会同时被低估。

口径
----
- 数据源：``ledger.extras['aux_balances']``（.ecpa）或 ``wp_aux_balances``（.eadt）；
  两者互为别名，粒度为"往来对象 × 科目"。列名经
  :func:`workbench.engine.analysis._normalize_aux_columns` 归一（惰性导入避免循环）。
- **只取叶子科目行**：辅助核算余额表可能同时含父级与子级（如 1122 与 112203），
  父子相加会双计。"叶子"按"不作为任何其它科目编码前缀"判定。
- 方向：一级科目为 1xxx 且方向为借 → 资产类；2xxx 且方向为贷 → 负债类；其余跳过。
  余额是"自然方向正值"，故负的期末余额即反向余额。
- 目标科目：资产类异常折回 2203 预收账款，负债类异常折回 1123 预付账款；账套无该
  编码时按同名科目查找，仍找不到则跳过该科目并记录 ``skipped_reason``。

硬约束
------
所有建议分录 ``AdjustOrNot=False``、``AdjustOrNotReason="系统建议，未经人工复核"``，
只生成、不自动应用；是否采用由项目组复核决定。
"""

from __future__ import annotations

from typing import Any, Optional

import pandas as pd

__all__ = [
    "RULE_ID",
    "RULE_NAME",
    "NO_AUX_NOTE",
    "aux_balance_frame",
    "account_direction_map",
    "detect_direction_reclass",
    "build_reclass_suggestions",
    "direction_reclass_finding",
]

#: 勾稽原生检查规则号
RULE_ID = "RECLASS-DIRECTION-01"
#: 勾稽原生检查名称
RULE_NAME = "往来户余额方向异常（待复核重分类）"
#: 无辅助核算余额层时的中性说明
NO_AUX_NOTE = "该账套无辅助核算余额层，无法按往来户识别方向异常"

#: 辅助核算余额表归一后的标准列（Direction 为科目方向，非源表必有列）
AUX_COLUMNS = ("AccountCode", "AccountName", "ItemCode", "ItemName", "QCYE", "QMYE", "Direction")

#: 反向余额的异常类型
KIND_CREDIT = "贷方余额异常"
KIND_DEBIT = "借方余额异常"

#: 折回目标科目（按异常类型）：资产类异常 → 预收账款，负债类异常 → 预付账款
_CONTRA_ACCOUNTS: dict[str, dict[str, Any]] = {
    KIND_CREDIT: {
        "code": "2203",
        "name": "预收账款",
        "aliases": ("预收账款", "预收款项", "合同负债"),
    },
    KIND_DEBIT: {
        "code": "1123",
        "name": "预付账款",
        "aliases": ("预付账款", "预付款项"),
    },
}

#: 已定义折回规则的科目名（跨制度通用：企业会计准则 1122、企业会计制度 1131 同名）
_RECLASS_BY_NAME: dict[str, str] = {
    "应收账款": "预收账款",
    "应收款项": "预收账款",
    "应付账款": "预付账款",
    "应付款项": "预付账款",
}
#: 科目名缺失时的编码兜底（仅经典两组）
_RECLASS_BY_CODE: dict[str, str] = {
    "1122": "预收账款",
    "2202": "预付账款",
}


def _pair_target(slot: dict) -> str:
    """返回该异常科目可折回的目标科目名；无映射规则返回空串。"""
    name = str(slot.get("科目名") or "").strip()
    target = _RECLASS_BY_NAME.get(name)
    if target is None:
        target = _RECLASS_BY_CODE.get(_norm_code(slot.get("科目")))
    return target or ""


#: 报表重分类的分录期间（0 表示报表重分类，不区分期间，详见 AdjustReason）
RECLASS_PERIOD = 0
#: 调整类型：1 = 重分类
RECLASS_TYPE = 1
#: 系统建议的固定复核状态
REVIEW_REASON = "系统建议，未经人工复核"

_DIRECTION_ALIASES = {
    "借": "借", "借方": "借", "debit": "借", "dr": "借", "1": "借", "d": "借",
    "贷": "贷", "贷方": "贷", "credit": "贷", "cr": "贷", "2": "贷", "c": "贷",
}


# ---------------------------------------------------------------------------
# 基础工具
# ---------------------------------------------------------------------------
def _norm_code(value: Any) -> str:
    """科目编码归一化：去空白与数值型小数尾（``1122.0`` → ``1122``）。"""
    if value is None:
        return ""
    text = str(value).strip()
    if text.lower() in ("", "nan", "none", "nat", "<na>"):
        return ""
    if text.endswith(".0") and text[:-2].isdigit():
        text = text[:-2]
    return text


def _top_code(code: Any) -> str:
    """一级科目编码：取小数点前的前 4 位（国内科目体系一级科目均为 4 位）。"""
    text = _norm_code(code).split(".", 1)[0]
    return text[:4]


def _norm_direction(value: Any) -> str:
    """余额方向归一为「借 / 贷」；无法识别返回空串。"""
    text = str(value if value is not None else "").strip()
    return _DIRECTION_ALIASES.get(text.lower(), "")


def _column(frame: pd.DataFrame, *names: str) -> Optional[str]:
    """按候选名取第一个存在的列。"""
    for name in names:
        if name in frame.columns:
            return name
    return None


def _clean_text(series: pd.Series) -> pd.Series:
    """文本列清洗：空值 / 字面量 ``nan`` 一律置空串，并去首尾空白。"""
    text = series.fillna("").astype("object").map(
        lambda value: "" if value is None else str(value).strip())
    return text.mask(text.isin(("nan", "None", "NaT", "<NA>")), "")


def _empty_aux_frame() -> pd.DataFrame:
    return pd.DataFrame(columns=list(AUX_COLUMNS))


def _account_table(ledger: Any) -> dict[str, str]:
    """科目编码 → 科目名称（``accounts`` 优先，``balances`` 兜底）。"""
    names: dict[str, str] = {}
    for attr in ("accounts", "balances"):
        frame = getattr(ledger, attr, None)
        if not isinstance(frame, pd.DataFrame) or frame.empty:
            continue
        if "AccountCode" not in frame.columns:
            continue
        if "AccountName" in frame.columns:
            values = frame["AccountName"].tolist()
        else:
            values = [""] * len(frame)
        for code, name in zip(frame["AccountCode"].tolist(), values):
            key = _norm_code(code)
            if key and key not in names:
                names[key] = str(name or "").strip()
    return names


def _resolve_account(ledger: Any, preferred: str, aliases: tuple[str, ...]) -> tuple[str, str]:
    """在账套科目表中定位折回科目：优先编码，其次同名科目；找不到返回 ``("", "")``。"""
    names = _account_table(ledger)
    if preferred in names:
        return preferred, names[preferred] or aliases[0]
    for code, name in names.items():
        if name in aliases:
            return code, name
    return "", ""


# ---------------------------------------------------------------------------
# 1. 辅助核算余额表
# ---------------------------------------------------------------------------
def aux_balance_frame(ledger: Any) -> pd.DataFrame:
    """读取并归一辅助核算余额表。

    读取 ``extras['aux_balances']``（.ecpa）或 ``extras['wp_aux_balances']``（.eadt），
    用 :func:`analysis._normalize_aux_columns` 做列名归一，输出标准列
    ``AccountCode / AccountName / ItemCode / ItemName / QCYE / QMYE / Direction``。
    无该层时返回空表（带标准列），**不臆造数据**。

    ``Direction`` 为**科目方向**：源表有该列时采用源值，否则按一级科目从
    :func:`account_direction_map` 补齐；仍无法识别时留空（下游会跳过该行）。
    """
    extras = getattr(ledger, "extras", None)
    if not isinstance(extras, dict) or not extras:
        return _empty_aux_frame()

    source = None
    for key in ("aux_balances", "wp_aux_balances"):
        candidate = extras.get(key)
        if isinstance(candidate, pd.DataFrame) and not candidate.empty:
            source = candidate
            break
    if source is None:
        return _empty_aux_frame()

    from workbench.engine import analysis as analysis_mod  # 惰性导入：避免循环依赖

    frame = analysis_mod._normalize_aux_columns(source)

    code_col = _column(frame, "AccountCode", "科目编码")
    qmye_col = _column(frame, "QMYE", "期末余额")
    if code_col is None or qmye_col is None:
        return _empty_aux_frame()

    name_col = _column(frame, "AccountName", "科目名称")
    item_code_col = _column(frame, "ItemCode", "项目编码", "对象编码")
    item_name_col = _column(frame, "ItemName", "项目名称", "对象名称", "往来单位")
    qcye_col = _column(frame, "QCYE", "期初余额")
    direction_col = _column(frame, "Direction", "方向")

    out = pd.DataFrame({
        "AccountCode": frame[code_col].map(_norm_code),
        "AccountName": _clean_text(frame[name_col]) if name_col else "",
        "ItemCode": frame[item_code_col].map(_norm_code) if item_code_col else "",
        "ItemName": _clean_text(frame[item_name_col]) if item_name_col else "",
        "QCYE": pd.to_numeric(frame[qcye_col], errors="coerce").fillna(0.0) if qcye_col else 0.0,
        "QMYE": pd.to_numeric(frame[qmye_col], errors="coerce").fillna(0.0),
        "Direction": frame[direction_col].map(_norm_direction) if direction_col else "",
    })
    out = out[out["AccountCode"] != ""].copy()
    # 「全部」哨兵行（项目编码为 *）是汇总行，混入会与明细双计
    out = out[out["ItemCode"] != "*"].reset_index(drop=True)
    if out.empty:
        return _empty_aux_frame()

    if (out["Direction"] == "").any():
        direction_map = account_direction_map(ledger)
        missing = out["Direction"] == ""
        out.loc[missing, "Direction"] = out.loc[missing, "AccountCode"].map(
            lambda code: _direction_for(_top_code(code), direction_map))
    return out


# ---------------------------------------------------------------------------
# 2. 科目方向
# ---------------------------------------------------------------------------
def account_direction_map(ledger: Any) -> dict[str, str]:
    """科目编码 → 余额方向（``借`` / ``贷``）。

    优先 ``ledger.accounts`` 的 ``AccountCode → Direction``；缺失的编码用
    :func:`workbench.engine.financial_statements._account_direction_map`
    （``accounts`` 后 ``balances``）补齐。无法识别的方向不进入结果。
    """
    mapping: dict[str, str] = {}
    accounts = getattr(ledger, "accounts", None)
    if (
        isinstance(accounts, pd.DataFrame)
        and not accounts.empty
        and {"AccountCode", "Direction"} <= set(accounts.columns)
    ):
        for code, direction in zip(accounts["AccountCode"].tolist(), accounts["Direction"].tolist()):
            key = _norm_code(code)
            norm = _norm_direction(direction)
            if key and norm and key not in mapping:
                mapping[key] = norm

    from workbench.engine import financial_statements as fs_mod  # 惰性导入：避免循环依赖

    for code, direction in fs_mod._account_direction_map(ledger).items():
        key = _norm_code(code)
        norm = _norm_direction(direction)
        if key and norm and key not in mapping:
            mapping[key] = norm
    return mapping


def _direction_for(code: str, direction_map: dict[str, str]) -> str:
    """按一级科目 / 前缀继承取方向；识别不到返回空串。"""
    text = _norm_code(code)
    if not text:
        return ""
    if text in direction_map:
        return direction_map[text]
    for cut in range(len(text) - 1, 0, -1):
        prefix = text[:cut]
        if prefix in direction_map:
            return direction_map[prefix]
    return ""


def _leaf_codes(codes: set[str]) -> set[str]:
    """叶子科目编码集合（不作为任何其它编码的前缀）。

    辅助核算余额表可能同时含父级与子级行（父级值 = 子级之和）；按叶子取数可避免
    父子双计（实测无锡欧盟 1122 与 112203 同对象同金额）。
    """
    ordered = sorted(codes)
    parents: set[str] = set()
    for index, code in enumerate(ordered[:-1]):
        if ordered[index + 1].startswith(code):
            parents.add(code)
    return codes - parents


# ---------------------------------------------------------------------------
# 3. 方向异常识别
# ---------------------------------------------------------------------------
def detect_direction_reclass(
    ledger: Any,
    *,
    single_threshold: float = 0.0,
    total_threshold: float = 0.0,
) -> dict:
    """识别往来户余额方向异常（只读）。

    判定：一级科目为资产类（1xxx 且方向为借）时，期末余额为负 → 贷方余额异常；
    负债类（2xxx 且方向为贷）时，期末余额为负 → 借方余额异常；其余方向跳过。

    ``single_threshold`` 过滤单户金额（``abs(QMYE) > single_threshold`` 才计入），
    ``total_threshold`` 过滤科目（``abs(科目合计) > total_threshold`` 才进入结果）。
    默认均为 0，即"除零余额外全部纳入"。

    返回::

        {
          "rows": [{"科目","科目名","方向","往来单位","期末余额","异常类型"}, ...],
          "summary": [{"科目","科目名","方向","异常类型","户数","合计余额"}, ...],
          "total_rows": int, "total_amount": float,
          "thresholds": {"single": ..., "total": ...},
          "target_accounts": {"预收账款": {"科目","科目名"}, "预付账款": {...}},
        }

    无辅助核算层时额外带 ``note``，且 rows/summary 为空。
    """
    single = max(float(single_threshold or 0.0), 0.0)
    total = max(float(total_threshold or 0.0), 0.0)
    thresholds = {"single": single, "total": total}

    aux = aux_balance_frame(ledger)
    if aux.empty:
        return {
            "rows": [],
            "summary": [],
            "total_rows": 0,
            "total_amount": 0.0,
            "thresholds": thresholds,
            "target_accounts": _target_accounts(ledger),
            "note": NO_AUX_NOTE,
        }

    direction_map = account_direction_map(ledger)
    # 科目名以科目表为准：辅助核算行的 AccountName 可能是辅助对象名（实测 2203 为"美元"）
    account_names = _account_table(ledger)
    leaves = _leaf_codes(set(aux["AccountCode"].tolist()))
    rows: list[dict] = []
    aggregate: dict[str, dict] = {}

    for record in aux.to_dict("records"):
        code = _norm_code(record.get("AccountCode"))
        if code not in leaves:
            continue
        top = _top_code(code)
        if not top:
            continue
        direction = _direction_for(top, direction_map)
        # 资产类 = 1xxx 且方向为借；负债类 = 2xxx 且方向为贷；其余（权益/成本/损益）跳过
        if top.startswith("1") and direction == "借":
            kind = KIND_CREDIT
        elif top.startswith("2") and direction == "贷":
            kind = KIND_DEBIT
        else:
            continue
        amount = round(float(record.get("QMYE") or 0.0), 2)
        if amount >= 0 or abs(amount) <= single:
            continue

        name = account_names.get(top) or str(record.get("AccountName") or "").strip()
        counterparty = str(record.get("ItemName") or "").strip()
        if not counterparty:
            counterparty = str(record.get("ItemCode") or "").strip()
        rows.append({
            "科目": top,
            "科目名": name,
            "方向": direction,
            "往来单位": counterparty,
            "期末余额": amount,
            "异常类型": kind,
        })
        slot = aggregate.setdefault(top, {
            "科目": top, "科目名": name, "方向": direction,
            "异常类型": kind, "户数": 0, "合计余额": 0.0,
        })
        slot["户数"] += 1
        slot["合计余额"] = round(slot["合计余额"] + amount, 2)
        if not slot["科目名"] and name:
            slot["科目名"] = name

    summary = [
        slot for slot in aggregate.values()
        if abs(float(slot["合计余额"])) > total
    ]
    summary.sort(key=lambda slot: slot["科目"])
    included = {slot["科目"] for slot in summary}
    rows = [row for row in rows if row["科目"] in included]
    rows.sort(key=lambda row: (row["期末余额"], row["科目"], row["往来单位"]))

    return {
        "rows": rows,
        "summary": summary,
        "total_rows": len(rows),
        "total_amount": round(sum(float(row["期末余额"]) for row in rows), 2),
        "thresholds": thresholds,
        "target_accounts": _target_accounts(ledger),
    }


def _target_accounts(ledger: Any) -> dict[str, dict[str, str]]:
    """折回目标科目在本账套的落地情况（编码/名称；缺失时均为空串）。"""
    out: dict[str, dict[str, str]] = {}
    for kind, spec in _CONTRA_ACCOUNTS.items():
        code, name = _resolve_account(ledger, str(spec["code"]), tuple(spec["aliases"]))
        out[str(spec["name"])] = {"科目": code, "科目名": name}
    return out


# ---------------------------------------------------------------------------
# 4. 重分类建议（成对分录）
# ---------------------------------------------------------------------------
def build_reclass_suggestions(result: dict) -> list[dict]:
    """按异常科目生成成对重分类分录（字段与 :class:`Adjustment` 对齐）。

    每组两行：一行借记、一行贷记，``ΣJF == ΣDF``。资产类异常（应收贷方余额）→
    借 预收账款 / 贷 该科目；负债类异常（应付借方余额）→ 借 该科目 / 贷 预付账款。
    金额取该科目异常户合计的绝对值（保留 2 位）。

    所有行 ``AdjustOrNot=False``，**不得自动应用**。目标科目在账套中不存在（且无同名
    科目）时跳过该科目，并把原因写入 ``result["skipped"]``（不进入分录列表）。
    """
    skipped: list[dict] = []
    rows: list[dict] = []
    targets = result.get("target_accounts") or {}

    for slot in result.get("summary") or []:
        code = _norm_code(slot.get("科目"))
        kind = str(slot.get("异常类型") or "")
        amount = round(abs(float(slot.get("合计余额") or 0.0)), 2)
        pair = _pair_target(slot)
        if not pair:
            skipped.append({
                "科目": code,
                "科目名": str(slot.get("科目名") or ""),
                "异常类型": kind,
                "skipped_reason": "该科目暂无折回科目映射规则：本版仅覆盖应收账款 / 应付账款",
            })
            continue
        if amount <= 0:
            continue

        target_name = pair
        target = targets.get(target_name) or {}
        target_code = _norm_code(target.get("科目"))
        if not target_code:
            skipped.append({
                "科目": code,
                "科目名": str(slot.get("科目名") or ""),
                "异常类型": kind,
                "skipped_reason": f"目标科目「{target_name}」在本账套科目表中不存在",
            })
            continue

        subject_name = str(slot.get("科目名") or "") or code
        target_label = str(target.get("科目名") or target_name)
        reason = (
            f"报表重分类：将{subject_name}中反向余额的{int(slot.get('户数') or 0)}户"
            f"（合计 {amount:,.2f} 元）重分类至{target_label}；"
            f"AdjustPeriod=0 表示报表重分类（不区分期间），采用前须核对期初比较数。"
            f"{REVIEW_REASON}"
        )
        common = {
            "AdjustNo": f"RECLASS-{code}",
            "AdjustPeriod": RECLASS_PERIOD,
            "AdjustType": RECLASS_TYPE,
            "AdjustReason": reason,
            "AdjustOrNot": False,
            "AdjustOrNotReason": REVIEW_REASON,
            "KM2": "",
            "ItemCode": "",
            "ReportItemName": "",
        }
        is_asset = kind == KIND_CREDIT
        # 资产类：借目标（预收）、贷本科目；负债类：借本科目、贷目标（预付）
        debit_code, debit_name = (target_code, target_label) if is_asset else (code, subject_name)
        credit_code, credit_name = (code, subject_name) if is_asset else (target_code, target_label)
        rows.append({
            **common,
            "OrderNumber": 1,
            "KMCode": debit_code,
            "KM1": debit_name,
            "JF": amount,
            "DF": 0.0,
        })
        rows.append({
            **common,
            "OrderNumber": 2,
            "KMCode": credit_code,
            "KM1": credit_name,
            "JF": 0.0,
            "DF": amount,
        })

    result["skipped"] = skipped
    return rows


# ---------------------------------------------------------------------------
# 5. 勾稽原生检查
# ---------------------------------------------------------------------------
def direction_reclass_finding(ledger: Any) -> dict | None:
    """为勾稽引擎提供原生检查结果（与 :class:`executor.Finding` 字段一致）。

    无辅助核算余额层时返回 ``None``——与 ``check_ledger_freshness`` 同一约定，由调用方
    转为 ``applicable=False`` / ``status="not_applicable"`` 并写明 ``required_input``。
    有反向余额 → ``passed=False`` / ``severity="warn"``（重分类不是错报，但必须提示）；
    无异常 → ``passed=True``。
    """
    result = detect_direction_reclass(ledger)
    if result.get("note"):
        return None

    summary = result.get("summary") or []
    thresholds = result.get("thresholds") or {}
    if not summary:
        return {
            "rule_id": RULE_ID,
            "name": RULE_NAME,
            "level": "表内",
            "severity": "warn",
            "passed": True,
            "applicable": True,
            "expected": 0.0,
            "actual": 0.0,
            "diff": 0.0,
            "on_fail": "",
            "source": "往来方向异常(辅助核算余额表)",
            "expressions": ["辅助核算余额表逐户检查期末余额方向"],
            "status": "native",
            "note": "未发现往来户余额方向异常。",
            "context": {
                "kind": "direction_reclass",
                "total_rows": 0,
                "total_amount": 0.0,
                "thresholds": thresholds,
                "subjects": [],
            },
        }

    parts: list[str] = []
    expressions: list[str] = []
    for slot in summary:
        kind = str(slot.get("异常类型") or "")
        side = "贷方" if kind == KIND_CREDIT else "借方"
        name = str(slot.get("科目名") or slot.get("科目") or "")
        part = (
            f"{name} {int(slot.get('户数') or 0)} 户{side}余额，"
            f"合计 {float(slot.get('合计余额') or 0.0):,.2f}"
        )
        pair = _pair_target(slot)
        if pair:
            target = (result.get("target_accounts") or {}).get(pair) or {}
            part += f"；建议重分类至{target.get('科目名') or pair}"
        parts.append(part)
        expressions.append(
            f"{slot.get('科目')}({name}) 反向余额 {int(slot.get('户数') or 0)} 户，"
            f"合计 {float(slot.get('合计余额') or 0.0):,.2f}"
        )

    total_amount = float(result.get("total_amount") or 0.0)
    return {
        "rule_id": RULE_ID,
        "name": RULE_NAME,
        "level": "表内",
        "severity": "warn",
        "passed": False,
        "applicable": True,
        "expected": 0.0,
        "actual": total_amount,
        "diff": total_amount,
        "on_fail": "在调整台账中复核并确认重分类（AdjustOrNot=False，须人工确认后方可采用）",
        "source": "往来方向异常(辅助核算余额表)",
        "expressions": expressions,
        "status": "native",
        "note": "；".join(parts) + "。",
        "context": {
            "kind": "direction_reclass",
            "total_rows": int(result.get("total_rows") or 0),
            "total_amount": total_amount,
            "thresholds": thresholds,
            "subjects": summary,
        },
    }
