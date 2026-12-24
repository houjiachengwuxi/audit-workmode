# -*- coding: utf-8 -*-
"""试算表（科目余额表）生成与输出。

补齐"生成并输出试算表"的能力：华泰 ``.eadt``/``compact`` 入口可读账套自带的
``TrialBalance``，而 ``.ecpa``／国标 XML 入口无该表——故本模块从 ``AccountBalance``
（科目余额表）**生成**可交付的科目余额表（试算平衡表）与试算平衡校验，并统一落盘为
CSV/JSON（可选 xlsx）。

口径约定（与全项目一致）
------------------------
- ``QCYE``/``QMYE`` 为**自然方向正值**（借方科目取正、贷方科目取正，异常方向才为负）。
  按科目 ``Direction`` 拆成借贷两列：借方科目余额入「借方」列、贷方科目余额入「贷方」
  列；余额为负（异常方向）则**如实落入相反列**（不取绝对值掩盖）。发生额直接取
  ``LJJF``/``LJDF``（发生额无方向问题）。
- **科目层级**：科目余额表保留全部科目行（父级 + 叶子），不做前缀聚合以免双计。

试算平衡校验为何取「一级科目」而非「叶子科目」
------------------------------------------------
华泰 185 科目／174 叶子，一级科目值恰为其子树合计，故叶子口径与一级口径下合计一致
（本期借贷发生合计均 61,875,944.17）。但 ``.ecpa`` 的 ZZ 表不含 4 个外币/零余额明细
科目（其值折叠进父级），叶子口径会少计而无法平衡；**一级科目（总账）口径**对两入口均
成立（``.ecpa`` 本期借贷发生合计恰等于凭证侧 26,594,246.80）。故校验统一取一级科目口径。

不得伪造
--------
缺失余额的科目（如 ``.ecpa`` 缺 ZZ 行的明细）数值列留空（``NaN``），不用 0 冒充；
无 ``TrialBalance`` 的入口返回空表并在说明（``DataFrame.attrs``）中写清原因，不臆造。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Optional

import pandas as pd

__all__ = [
    "build_account_balance_sheet",
    "build_trial_balance_check",
    "build_report_trial_balance",
    "export_tb",
]

#: 借贷差值容差（元）
TOLERANCE = 0.01

#: 科目余额表列（固定顺序）
ACCOUNT_BALANCE_COLUMNS = [
    "科目编码",
    "科目名称",
    "余额方向",
    "期初借方",
    "期初贷方",
    "本期借方发生",
    "本期贷方发生",
    "期末借方",
    "期末贷方",
]

#: 报表项目级试算表列（取自 ``TrialBalance`` 模型）
REPORT_TB_COLUMNS = [
    "Item",
    "QC",
    "QM",
    "QMAdjusted",
    "AdjustJF",
    "AdjustDF",
    "AuditItemName",
    "Direction",
]

_NAN = float("nan")


# ---------------------------------------------------------------------------
# 内部工具
# ---------------------------------------------------------------------------
def _norm_code(value: Any) -> str:
    """科目号归一化：去除数值尾（JSON 数值型如 1001.0）与空白。"""
    if value is None:
        return ""
    text = str(value).strip()
    if text.endswith(".0"):
        text = text[:-2]
    return text


def _text(value: Any) -> str:
    """安全转文本；None -> 空串。"""
    return "" if value is None else str(value)


def _num_or_nan(value: Any) -> float:
    """数值转 float；缺失/空串/无法解析一律记 ``NaN``（不伪造 0）。"""
    if value is None:
        return _NAN
    if isinstance(value, str):
        text = value.strip()
        if text == "":
            return _NAN
        try:
            value = float(text)
        except ValueError:
            return _NAN
    try:
        number = float(value)
    except (TypeError, ValueError):
        return _NAN
    return _NAN if pd.isna(number) else number


def _direction_kind(direction: Any) -> str:
    """余额方向归一：``"借"`` / ``"贷"`` / 空（无法识别）。"""
    text = str(direction or "").strip()
    if text.startswith("借") or text.upper().startswith("D"):
        return "借"
    if text.startswith("贷") or text.upper().startswith("C"):
        return "贷"
    return ""


def _split_balance(value: float, direction: Any) -> tuple[float, float]:
    """把「自然方向正值」余额按科目方向拆成 ``(借方, 贷方)``。

    借方科目正余额入借方列；贷方科目正余额入贷方列；余额为负（异常方向）时取相反数
    **如实落入相反列**（不取绝对值掩盖异常）。方向无法识别时按"借正贷负"净额约定处理。
    ``value`` 为 ``NaN``（缺失）时两侧均留空。
    """
    if value is None or pd.isna(value):
        return (_NAN, _NAN)
    kind = _direction_kind(direction)
    if kind == "借":
        return (value, 0.0) if value >= 0 else (0.0, -value)
    if kind == "贷":
        return (0.0, value) if value >= 0 else (-value, 0.0)
    # 方向缺失：按净额约定（正值归借方、负值归贷方），不翻转既有符号
    return (value, 0.0) if value >= 0 else (0.0, -value)


def _prepare(ledger: Any) -> tuple[dict, dict, list[str]]:
    """整理账户全集。

    - **骨架取 ``accounts``**（决定科目行数与名称/方向），``balances`` 提供数值并兜底
      名称/方向；两侧科目录并集（仅 ``balances`` 才有的科目也纳入）。
    - 返回 ``(acc_info, bal_info, codes)``：``acc_info`` 为 ``{科目: (名称, 方向)}``，
      ``bal_info`` 为 ``{科目: 余额行 dict}``，``codes`` 为排序后的科目列表。
    """
    balances = getattr(ledger, "balances", None)
    accounts = getattr(ledger, "accounts", None)
    balances = balances if isinstance(balances, pd.DataFrame) else pd.DataFrame()
    accounts = accounts if isinstance(accounts, pd.DataFrame) else pd.DataFrame()

    acc_info: dict[str, tuple[str, str]] = {}
    if not accounts.empty and "AccountCode" in accounts.columns:
        for _, row in accounts.iterrows():
            code = _norm_code(row.get("AccountCode"))
            if code and code not in acc_info:
                acc_info[code] = (_text(row.get("AccountName")), _text(row.get("Direction")))

    bal_info: dict[str, dict] = {}
    if not balances.empty and "AccountCode" in balances.columns:
        for _, row in balances.iterrows():
            code = _norm_code(row.get("AccountCode"))
            if code and code not in bal_info:
                bal_info[code] = row.to_dict()

    codes = sorted(set(acc_info) | set(bal_info))
    return acc_info, bal_info, codes


def _prefix_relations(codes: list[str]) -> tuple[list[str], list[str]]:
    """按"谁是谁的前缀"关系分出 (一级科目, 叶子科目)。

    - **一级科目（总账口径）**：不作为任何其它科目的前缀（即无上级科目）。
    - **叶子科目**：不存在以其为前缀的其它科目（即无下级科目）。
    """
    code_set = set(codes)
    top: list[str] = []
    leaves: list[str] = []
    for code in codes:
        # 无上级：不存在更短、且是本科目前缀的其它科目
        has_parent = any(
            other != code and other and len(other) < len(code) and code.startswith(other)
            for other in code_set
        )
        # 无下级：不存在以本科目为前缀的其它科目
        has_child = any(other != code and other.startswith(code) for other in code_set)
        if not has_parent:
            top.append(code)
        if not has_child:
            leaves.append(code)
    return top, leaves


# ---------------------------------------------------------------------------
# 1. 科目余额表（核心产物）
# ---------------------------------------------------------------------------
def build_account_balance_sheet(ledger: Any) -> pd.DataFrame:
    """由账套 ``AccountBalance`` 生成科目余额表（试算平衡表）。

    列：``科目编码 / 科目名称 / 余额方向 / 期初借方 / 期初贷方 / 本期借方发生 /
    本期贷方发生 / 期末借方 / 期末贷方``。

    - 期初/期末余额由 ``QCYE``/``QMYE``（自然方向正值）按科目 ``Direction`` 拆成借贷两列，
      异常方向（负值）如实落入相反列。
    - 发生额取 ``LJJF``/``LJDF``。
    - 保留全部科目行（父级 + 叶子），**不做前缀聚合**以免双计。
    - 缺失余额的科目（有科目无余额行）数值列留空（``NaN``），不用 0 冒充。
    """
    acc_info, bal_info, codes = _prepare(ledger)
    rows: list[dict] = []
    for code in codes:
        name, direction = acc_info.get(code, ("", ""))
        balance = bal_info.get(code)
        if balance is None:
            rows.append(
                {
                    "科目编码": code,
                    "科目名称": name,
                    "余额方向": direction,
                    "期初借方": _NAN,
                    "期初贷方": _NAN,
                    "本期借方发生": _NAN,
                    "本期贷方发生": _NAN,
                    "期末借方": _NAN,
                    "期末贷方": _NAN,
                }
            )
            continue
        if not name:
            name = _text(balance.get("AccountName"))
        if not direction:
            direction = _text(balance.get("Direction"))
        qc_debit, qc_credit = _split_balance(_num_or_nan(balance.get("QCYE")), direction)
        qm_debit, qm_credit = _split_balance(_num_or_nan(balance.get("QMYE")), direction)
        rows.append(
            {
                "科目编码": code,
                "科目名称": name,
                "余额方向": direction,
                "期初借方": qc_debit,
                "期初贷方": qc_credit,
                "本期借方发生": _num_or_nan(balance.get("LJJF")),
                "本期贷方发生": _num_or_nan(balance.get("LJDF")),
                "期末借方": qm_debit,
                "期末贷方": qm_credit,
            }
        )
    return pd.DataFrame(rows, columns=ACCOUNT_BALANCE_COLUMNS)


# ---------------------------------------------------------------------------
# 2. 试算平衡校验
# ---------------------------------------------------------------------------
def _balance_leaf_codes(balance_codes: list[str]) -> list[str]:
    """在**有余额行的科目**里取末级（没有其它余额科目以它为前缀）。

    与 :func:`_prefix_relations` 的区别：后者基于**科目表全集**判断叶子。国标文本
    接口（``KMYE``）只导出"有余额/发生额"的科目；若某父级有金额而其子级未出现，
    按科目表判定的叶子会漏掉这笔金额。以"余额科目"为域判断，两种形态都成立：

    * 明细齐全的账套：父级余额行被剔除 → 只汇总末级，不重复计；
    * 明细折叠进父级的账套：父级本身即该域内末级 → 照常汇总，不丢金额。
    """
    code_set = {str(code) for code in balance_codes if str(code)}
    return [code for code in code_set
            if not any(other != code and other.startswith(code) for other in code_set)]


def build_trial_balance_check(ledger: Any) -> dict:
    """试算平衡校验：主口径为**有余额行的末级科目**，另附一级科目口径作对照。

    为什么改口径（实测教训）
    ------------------------
    原实现只汇总 ``_prefix_relations()`` 判定的"一级科目"行，前提是**一级科目行
    等于其子科目汇总**。国标文本接口（``KMYE``）不保证该前提：实测某客户账套
    一级口径期初 34,914,369.29、末级口径 46,794,696.76，**差 11,880,327.47**，
    而末级口径与原始账套逐笔重算完全一致。原实现因此会给出"平衡但金额偏小"的
    结论，容易被误读为"账套已与报表勾稽"。

    现行口径：
    * ``期初/本期发生/期末`` 合计与 ``balanced`` —— 取**末级科目**（父子不双计）；
    * ``一级科目口径`` —— 保留原口径合计，供对照；
    * ``口径差`` —— 两者差额；非零时 ``口径提示`` 明写"一级科目行不是汇总值"。

    返回::

        {
          "科目数","叶子科目数","一级科目数","容差","口径",
          "期初借方合计","期初贷方合计","期初差","期初balanced",
          "本期借方发生合计","本期贷方发生合计","本期发生差","本期发生balanced",
          "期末借方合计","期末贷方合计","期末差","期末balanced",
          "balanced": bool,          # 三段均平衡（末级口径）
          "一级科目口径": {...},      # 原口径合计（对照用）
          "口径差": {...},            # 一级口径 − 末级口径
          "口径提示": str,            # 口径不一致时的显式提示，一致时为空
        }
    """
    sheet = build_account_balance_sheet(ledger)
    codes = [str(c) for c in sheet["科目编码"]]
    top, _leaves = _prefix_relations(codes)

    value_cols = ["期初借方", "期初贷方", "本期借方发生", "本期贷方发生", "期末借方", "期末贷方"]
    has_balance = sheet[value_cols].notna().any(axis=1)
    balance_codes = [str(code) for code, flag in zip(sheet["科目编码"], has_balance) if flag]
    leaf_balances = _balance_leaf_codes(balance_codes)

    leaf_rows = sheet[sheet["科目编码"].astype(str).isin(leaf_balances)]
    top_rows = sheet[sheet["科目编码"].astype(str).isin(top)] if top else sheet.iloc[0:0]

    def _totals(rows: Any) -> dict:
        qc_debit = float(rows["期初借方"].sum())
        qc_credit = float(rows["期初贷方"].sum())
        jf = float(rows["本期借方发生"].sum())
        df = float(rows["本期贷方发生"].sum())
        qm_debit = float(rows["期末借方"].sum())
        qm_credit = float(rows["期末贷方"].sum())
        qc_diff = round(qc_debit - qc_credit, 2) + 0.0  # +0.0 归一 -0.0
        amount_diff = round(jf - df, 2) + 0.0
        qm_diff = round(qm_debit - qm_credit, 2) + 0.0
        return {
            "期初借方合计": round(qc_debit, 2),
            "期初贷方合计": round(qc_credit, 2),
            "期初差": qc_diff,
            "期初balanced": abs(qc_diff) <= TOLERANCE,
            "本期借方发生合计": round(jf, 2),
            "本期贷方发生合计": round(df, 2),
            "本期发生差": amount_diff,
            "本期发生balanced": abs(amount_diff) <= TOLERANCE,
            "期末借方合计": round(qm_debit, 2),
            "期末贷方合计": round(qm_credit, 2),
            "期末差": qm_diff,
            "期末balanced": abs(qm_diff) <= TOLERANCE,
        }

    leaf_totals = _totals(leaf_rows)
    top_totals = _totals(top_rows)

    caliber_diff = {
        "期初差": round(top_totals["期初借方合计"] - leaf_totals["期初借方合计"], 2),
        "本期发生差": round(top_totals["本期借方发生合计"] - leaf_totals["本期借方发生合计"], 2),
        "期末差": round(top_totals["期末借方合计"] - leaf_totals["期末借方合计"], 2),
    }
    inconsistent = any(abs(value) > TOLERANCE for value in caliber_diff.values())

    def _balanced_of(totals: dict) -> bool:
        return bool(totals["期初balanced"] and totals["本期发生balanced"] and totals["期末balanced"])

    # 口径选择：默认末级科目（父子不双计）。若末级三段不全平（典型原因：明细缺失、
    # 值折叠进父级，如 .ecpa 的 ZZ 表缺外币/零余额明细），**回退一级科目口径**并显式说明；
    # 只有回退后仍不平衡，才如实返回 balanced=False。
    caliber_name = "末级科目（父子不双计，仅统计有余额行的科目）"
    chosen = leaf_totals
    fallback_note = ""
    if not _balanced_of(leaf_totals) and _balanced_of(top_totals):
        caliber_name = "一级科目（总账口径；末级明细不全，已回退）"
        chosen = top_totals
        fallback_note = (
            "末级科目口径三段不全部平衡（多为明细缺失或金额折叠进父级），已回退一级科目口径；"
            "请先核对明细完整性，再据此与报表勾稽。"
        )

    hint = ""
    if inconsistent:
        hint = (
            "一级科目口径与末级科目口径合计不一致（差额见『口径差』）：本账套的一级科目行"
            "不是其子科目的汇总值。请以末级科目口径为准，不得用一级口径直接与报表勾稽。"
        )
    caliber_note = "；".join(part for part in (fallback_note, hint) if part)

    return {
        "科目数": int(len(sheet)),
        "叶子科目数": int(len(_leaves)),
        "末级余额科目数": int(len(leaf_balances)),
        "一级科目数": int(len(top)),
        "口径": caliber_name,
        "容差": TOLERANCE,
        **chosen,
        "balanced": _balanced_of(chosen),
        "一级科目口径": {
            "科目数": int(len(top)),
            "口径": "一级科目（原口径，仅作对照）",
            **top_totals,
            "balanced": _balanced_of(top_totals),
        },
        "口径差": caliber_diff,
        "口径提示": caliber_note,
    }


# ---------------------------------------------------------------------------
# 3. 报表项目级试算表
# ---------------------------------------------------------------------------
def synthetic_trial_balance(ledger: Any,
                            system: Optional[str] = None) -> pd.DataFrame:
    """无 ``TrialBalance`` 时，用**声明式报表模板**从余额/凭证合成报表项目级试算平衡表。

    ``system``：可选会计制度名或声明式报表模板文件路径，透传给
    ``financial_statements.build_balance_sheet/build_income_statement``；缺省
    ``None`` = 按账套科目体系自动识别（自定义科目码账套须显式传，见 TD-0093）。

    为什么需要
    ----------
    ``.ecpa`` / 国标文本 / 紧凑 JSONL 等纯账套入口不携带报表项目级试算平衡表，导致
    "报表口径"的一整条下游（审定表、重要性基准、勾稽核查清单）全部取不到数据、被门禁
    挡在"正式执行"之外。而引擎内已有声明式报表映射（``financial_statements``），能
    直接从科目余额 + 凭证按模板算出资产负债表 / 利润表——本函数把这两张表折成
    ``TrialBalance`` 的口径，使下游无需改动即可工作。

    诚实边界（写进 ``attrs``，调用方必须转述）
    ------------------------------------------
    * 口径为**科目净额**（应收账款贷方不拆到预收），**不含往来单位净额重分类**；
      若已签发报告按重分类列报，两者在往来项目与资产/负债总计上会有差异；
    * 映射覆盖度取自模板 ``meta``（``mapped_account_count/account_count``），未映射的
      科目金额不臆造、不外推；
    * 合成为**未审数**，``AdjustJF``/``AdjustDF`` 为 0，``QMAdjusted`` 等于 ``QM``。

    :returns: ``REPORT_TB_COLUMNS`` 结构的 DataFrame；``attrs`` 含
              ``synthetic=True`` / ``caliber`` / ``note`` / ``meta`` / ``available``。
    """
    from workbench.engine import financial_statements as FS

    # 空账套（无科目、无余额）不合成：否则模板会渲染出一整张 0/空行，被误当成"有报表口径"。
    balances = getattr(ledger, "balances", None)
    accounts = getattr(ledger, "accounts", None)
    no_balances = not isinstance(balances, pd.DataFrame) or balances.empty
    no_accounts = not isinstance(accounts, pd.DataFrame) or accounts.empty
    if no_balances and no_accounts:
        empty = pd.DataFrame(columns=REPORT_TB_COLUMNS)
        empty.attrs.update({
            "synthetic": True,
            "available": False,
            "caliber": "",
            "note": "账套无科目/余额数据，未合成报表口径",
            "reason": "账套无科目/余额数据，无法合成报表项目级试算平衡表",
        })
        return empty

    try:
        bs = FS.build_balance_sheet(ledger, system=system)
    except Exception:  # noqa: BLE001 - 模板缺失时按空表处理，由调用方看 attrs
        bs = pd.DataFrame()
    try:
        inc = FS.build_income_statement(ledger, system=system)
    except Exception:  # noqa: BLE001
        inc = pd.DataFrame()

    rows: list[dict[str, Any]] = []
    for _, row in bs.iterrows():
        item = _text(row.get("项目"))
        if not item:
            continue
        qc = _num_or_nan(row.get("年初余额"))
        qm = _num_or_nan(row.get("期末余额"))
        rows.append({
            "Item": item, "QC": qc, "QM": qm, "QMAdjusted": qm,
            "AdjustJF": 0.0, "AdjustDF": 0.0,
            "AuditItemName": item, "Direction": "",
        })
    for _, row in inc.iterrows():
        item = _text(row.get("项目"))
        if not item:
            continue
        qm = _num_or_nan(row.get("本期金额"))
        rows.append({
            "Item": item, "QC": _NAN, "QM": qm, "QMAdjusted": qm,
            "AdjustJF": 0.0, "AdjustDF": 0.0,
            "AuditItemName": item, "Direction": "",
        })

    frame = pd.DataFrame(rows, columns=REPORT_TB_COLUMNS)
    meta = dict(getattr(bs, "attrs", {}).get("meta") or {})
    coverage = meta.get("mapping_coverage")
    frame.attrs["synthetic"] = True
    frame.attrs["available"] = not frame.empty
    frame.attrs["caliber"] = "科目净额口径（未做往来单位净额重分类）"
    frame.attrs["meta"] = meta
    frame.attrs["note"] = (
        "该账套无 TrialBalance，本表由声明式报表模板（资产负债表/利润表）合成；"
        "口径为科目净额、不含往来重分类，AdjustJF/AdjustDF=0（未审数）。"
        + (f"模板映射覆盖度 {coverage:.1%}。" if isinstance(coverage, (int, float)) else "")
    )
    if frame.empty:
        frame.attrs["reason"] = "报表模板未能产出任何报表项目（模板缺失或科目体系不匹配）"
    return frame


def build_report_trial_balance(ledger: Any) -> pd.DataFrame:
    """报表项目级试算表（优先账套自带 ``TrialBalance``，缺失时用报表模板合成）。

    有 ``TrialBalance`` 时输出其报表项目口径（``Item / QC / QM / QMAdjusted / AdjustJF /
    AdjustDF / AuditItemName / Direction``）；无该表（``.ecpa``／国标文本／紧凑 JSONL 入口）
    时改用 :func:`synthetic_trial_balance` 合成，并在 ``attrs`` 标明 ``synthetic=True``
    与口径限制（科目净额、未做往来重分类），**不伪装成账套自带的审定口径**。
    """
    trial = getattr(ledger, "trial_balance", None)
    if not isinstance(trial, pd.DataFrame) or trial.empty:
        frame = synthetic_trial_balance(ledger)
        if not frame.empty:
            frame.attrs["source"] = "报表模板合成"
            return frame
        frame = pd.DataFrame(columns=REPORT_TB_COLUMNS)
        frame.attrs["note"] = (
            frame.attrs.get("reason")
            or "该入口无 TrialBalance 表，且报表模板合成失败，返回空表；"
               "如需报表项目口径请使用含 TrialBalance 的账套（如华泰 .eadt/compact）。"
        )
        frame.attrs["reason"] = "无 TrialBalance 表且合成失败"
        return frame
    frame = trial.reindex(columns=REPORT_TB_COLUMNS).copy()
    frame.attrs["note"] = f"报表项目级试算平衡（{len(frame)} 行，取自账套 TrialBalance）"
    frame.attrs["synthetic"] = False
    frame.attrs["source"] = "账套 TrialBalance"
    return frame


# ---------------------------------------------------------------------------
# 4. 导出
# ---------------------------------------------------------------------------
def _xlsx_available() -> bool:
    """探测 ``openpyxl`` 是否可用（决定 xlsx 是否可落盘）。"""
    try:
        import openpyxl  # noqa: F401

        return True
    except Exception:  # pragma: no cover - 取决于环境
        return False


def export_tb(ledger: Any, out_dir: str | Path, formats: tuple[str, ...] = ("csv",)) -> dict:
    """把试算表产物落盘，返回产物清单。

    产物：``account_balance_sheet``（科目余额表）、``trial_balance_check``（JSON 校验）、
    ``report_trial_balance``（报表项目级试算表）。

    - ``formats`` 含 ``"xlsx"`` 且 ``openpyxl`` 可用时写 ``.xlsx``；否则**降级为 csv**
      并在 ``notes`` 注明（不报错）。
    - **空表不写文件**（避免误导性空文件），在产物项里记 ``written=False`` + ``reason``。
    - JSON 校验单文件恒写；其 ``rows`` 记顶层字段数。

    返回::

        {
          "out_dir": str, "xlsx_available": bool, "formats": [ext], "notes": [...],
          "artifacts": [
             {"name","kind","path"(str|None),"rows"(int),"written"(bool),"reason"(str)}, ...
          ],
        }
    """
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)

    available = _xlsx_available()
    want_xlsx = "xlsx" in tuple(formats)
    use_xlsx = want_xlsx and available
    ext = "xlsx" if use_xlsx else "csv"

    notes: list[str] = []
    if want_xlsx and not available:
        notes.append("openpyxl 不可用，xlsx 已降级为 csv")
    elif want_xlsx and available:
        notes.append("已按 xlsx（openpyxl）落盘")
    else:
        notes.append("按 csv 落盘")

    artifacts: list[dict] = []

    def _write_frame(name: str, kind: str, frame: Optional[pd.DataFrame], stem: str) -> None:
        if frame is None or len(frame) == 0:
            reason = "空表"
            if frame is not None:
                reason = _text(frame.attrs.get("reason")) or "空表"
            artifacts.append(
                {"name": name, "kind": kind, "path": None, "rows": 0,
                 "written": False, "reason": reason}
            )
            return
        path = out / f"{stem}.{ext}"
        if use_xlsx:
            frame.to_excel(path, index=False)
        else:
            frame.to_csv(path, index=False, encoding="utf-8-sig")
        artifacts.append(
            {"name": name, "kind": kind, "path": str(path), "rows": int(len(frame)),
             "written": True, "reason": ""}
        )

    _write_frame(
        "account_balance_sheet", "account_balance_sheet",
        build_account_balance_sheet(ledger), "account_balance_sheet",
    )

    check = build_trial_balance_check(ledger)
    json_path = out / "trial_balance_check.json"
    json_path.write_text(json.dumps(check, ensure_ascii=False, indent=2), encoding="utf-8")
    artifacts.append(
        {"name": "trial_balance_check", "kind": "json", "path": str(json_path),
         "rows": len(check), "written": True, "reason": ""}
    )

    report = build_report_trial_balance(ledger)
    _write_frame("report_trial_balance", "report_trial_balance", report, "report_trial_balance")
    if len(report) == 0 and _text(report.attrs.get("note")):
        notes.append(f"report_trial_balance 未落盘：{report.attrs['note']}")

    return {
        "out_dir": str(out),
        "xlsx_available": available,
        "formats": [ext],
        "notes": notes,
        "artifacts": artifacts,
    }
