# -*- coding: utf-8 -*-
"""审计调整分录的应用与影响测算。

链路
----
``调整建议（结构化）`` → ``调整台账（Adjustment）`` → ``应用到账套`` → ``影响测算（试算表 + 三大报表）``。

应用到账套的实现方式（**不修改源文件，全部在内存中派生**）
----------------------------------------------------------
:func:`apply_adjustments` 返回**新的** :class:`LedgerData`（原账套不被改动），其：

1. ``balances``：按调整分录把 ``QMYE``（期末/审定口径）加上该科目的**自然方向**变动额；
   ``AdjustPeriod == 0`` 的调整同时作用于 ``QCYE``（期初调整）；
2. ``vouchers``：账面凭证 **+ 调整分录凭证**（``VoucherType="调整"``、``VoucherNumber=AdjustNo``），
   使"利润表（按发生额口径）"也能反映调整；
3. ``adjustments``：本次采用的调整台账行。

方向与符号
----------
科目余额表为"自然方向正值"：借方科目余额为正、贷方科目余额为正。故调整分录对该科目的
余额变动为

    Δ = (借 − 贷)  借方向科目取正、贷方向科目取反

即：借方科目「借 X」→ +X；贷方科目「贷 X」→ +X。这样 **平衡的调整分录**（Σ借 = Σ贷）
施加后，一级科目口径的试算平衡仍然成立——这本身可作为调整分录是否编平的硬校验。

不得伪造
--------
* 调整分母的方式与来源逐条留痕（``AdjustReason`` / ``KMCode`` / 金额），便于复核；
* 未采用（``AdjustOrNot=False``）的调整**不参与**应用与影响测算；
* 影响测算是"调整前 vs 调整后"的**真实重算**（复用试算表与三大报表引擎），非估算。
"""

from __future__ import annotations

from typing import Any, Optional

import pandas as pd

from workbench.data.models import ENTITY_MODELS, LedgerData
from workbench.engine import financial_statements as FS
from workbench.engine import tb_report

__all__ = [
    "normalize_adjustments",
    "apply_adjustments",
    "build_adjustment_impact",
    "describe_adjustment_impact",
]

_TOLERANCE = 0.01
#: 借贷平衡校验容差（分组口径，单位：元）
_BALANCE_TOLERANCE = 0.005
#: 调整分录中可能承载科目编码的字段，优先级从左到右
_CODE_FIELDS = ("KMCode", "ItemCode", "AccountCode")
#: 外部导入常用的科目编码列名（按优先级取第一个非空值）
_CODE_ALIASES = ("KMCode", "AccountCode", "科目编码", "科目代码", "会计科目编码",
                 "会计科目代码", "科目")
#: 规整后视为"未填"的取值（pandas 空值经 str() 后为 "nan" / "<NA>"）
_EMPTY_CODE_TEXTS = {"", "nan", "<na>"}


def _norm_code(value: Any) -> str:
    if value is None:
        return ""
    text = str(value).strip()
    return text[:-2] if text.endswith(".0") else text


def _record_code(record: dict) -> str:
    """取调账分录行的科目编码（``KMCode`` → ``ItemCode`` → ``AccountCode``）。

    兼容三种历史写法：模型正式字段是 ``AccountCode``，而 .eadt/.ecpa 导出常用
    ``KMCode`` / ``ItemCode``。取第一个非空值（规整后不等于 ``"nan"``）。

    冲突判定只在 ``KMCode`` 与 ``AccountCode`` 之间进行（两者都是科目编码语义）；
    ``ItemCode`` 在真实 .ecpa 账套中常存**辅助核算项目编码**（如
    ``ZZ_Customer|WXKY``），因此仅作历史兜底，不参与冲突判定——否则华泰等真实
    账套会被误判为"字段冲突"而无法应用调整。冲突时抛 :class:`ValueError`，
    宁可报错，也不能悄悄取错字段导致"调整看起来做了但没生效"。
    """
    values = {
        field: _norm_code(record.get(field))
        for field in _CODE_FIELDS
    }
    values = {
        field: code
        for field, code in values.items()
        if code.lower() not in _EMPTY_CODE_TEXTS
    }
    if not values:
        return ""
    account_fields = {values[field] for field in ("KMCode", "AccountCode") if field in values}
    if len(account_fields) > 1:
        detail = "、".join(f"{field}={code}" for field, code in values.items())
        raise ValueError(f"调整分录科目字段冲突：{detail}（同一行只能填一个）")
    return next(values[field] for field in _CODE_FIELDS if field in values)


def _check_group_balance(records: list[dict]) -> None:
    """按 ``AdjustNo`` 分组校验借贷平衡（``AdjustType=2`` 的自动结转行不参与）。

    整组都是自动结转行时跳过（这类行由程序成对生成，不应误伤历史数据）。
    不平时抛 :class:`ValueError`，且调用方保证此时**尚未改动任何余额**。
    """
    groups: dict[str, list[dict]] = {}
    for record in records:
        if int(_as_float(record.get("AdjustType") or 0)) == 2:
            continue
        groups.setdefault(str(record.get("AdjustNo") or "").strip(), []).append(record)
    for adjust_no, rows in groups.items():
        debit = sum(_as_float(row.get("JF")) for row in rows)
        credit = sum(_as_float(row.get("DF")) for row in rows)
        if abs(debit - credit) >= _BALANCE_TOLERANCE:
            raise ValueError(
                f"调整分录借贷不平：{adjust_no or '(无组号)'}"
                f"（借 {debit:,.2f} / 贷 {credit:,.2f}，差 {abs(debit - credit):,.2f}）")


def _as_float(value: Any) -> float:
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return 0.0
    try:
        number = float(value)
    except (TypeError, ValueError):
        return 0.0
    return 0.0 if pd.isna(number) else number


def _with_code_alias(records: list[dict]) -> list[dict]:
    """把 ``AccountCode`` / 中文「科目编码」等列归一为模型字段 ``KMCode``。

    模型只有 ``KMCode``，``_to_frame`` 会按模型列裁剪——若外部台账用
    ``AccountCode`` 书写，规整后 ``KMCode`` 全为 NaN，界面与后续汇总都会
    「有金额、无科目」，实质是静默丢弃。此处按优先级取第一个非空值回填。
    """
    out: list[dict] = []
    for record in records:
        row = dict(record)
        code = ""
        for field in _CODE_ALIASES:
            candidate = _norm_code(row.get(field))
            if candidate.lower() not in _EMPTY_CODE_TEXTS:
                code = candidate
                break
        if code:
            row["KMCode"] = code
        out.append(row)
    return out


def normalize_adjustments(adjustments: Any) -> pd.DataFrame:
    """把调整分录规整为 DataFrame（列取自 :class:`Adjustment` 模型）。

    接受 ``DataFrame`` / ``list[dict]`` / ``list[Adjustment]``；缺失列按模型补 NaN 占位。
    ``AccountCode`` / 「科目编码」等列会先归一为 ``KMCode``，避免模型裁剪后丢科目。
    """
    if adjustments is None:
        return pd.DataFrame(columns=list(ENTITY_MODELS["adjustments"].model_fields))
    if isinstance(adjustments, pd.DataFrame):
        records = adjustments.to_dict("records")
    else:
        records = []
        for item in adjustments:
            if isinstance(item, dict):
                records.append(item)
            elif hasattr(item, "model_dump"):
                records.append(item.model_dump())
            else:  # pragma: no cover - 非法入参
                raise TypeError(f"调整分录项类型不支持：{type(item)!r}")
    from workbench.data.loader import _to_frame

    return _to_frame(_with_code_alias(records), ENTITY_MODELS["adjustments"],
                     entity_name="adjustments")


def _direction_map(ledger: Any) -> dict[str, str]:
    return FS._account_direction_map(ledger)


def _detect_system(ledger: Any) -> Optional[str]:
    """按账套科目编码识别会计制度（供方向表兜底查询用）。

    调整分录可能涉及**余额表中不存在**的科目（如仅凭证中出现的明细），此时无法从
    ``accounts/balances`` 取到方向，必须退回**该账套所属制度**的方向表；用错制度会让
    `4xxx`/`5xxx` 这类"跨制度含义不同"的科目符号翻转。
    """
    accounts = getattr(ledger, "accounts", None)
    codes: list[Any] = []
    if accounts is not None and len(accounts):
        codes = list(accounts["AccountCode"])
    if not codes:
        return None
    from workbench.accounting_standard import detect_system_from_codes

    return detect_system_from_codes(codes)


def _signed_delta(jf: float, df: float, direction: str) -> float:
    """调整分录对某科目的**自然方向**余额变动额（见模块 docstring）。"""
    net = jf - df
    return -net if FS._direction_kind(direction) == "贷" else net


def _income_prefixes(system: Optional[str]) -> set[str]:
    """利润表科目前缀（来自**该制度**的报表模板；取不到时返回空集）。"""
    try:
        template = FS.load_statement_template(system=system)
    except Exception:  # noqa: BLE001 - 无模板时由调用方退回前缀规则
        return set()
    codes: set[str] = set()
    for row in (template.get("income_statement") or {}).get("rows", []):
        for pair in row.get("accounts") or []:
            code = _norm_code(pair[0] if isinstance(pair, (list, tuple)) else pair)
            if code:
                codes.add(code[:4])
    return codes


def _closing_codes(system: Optional[str]) -> tuple[str, ...]:
    """结转科目（模板 ``closing_markers`` 优先；缺省为本年利润/利润分配）。"""
    try:
        template = FS.load_statement_template(system=system)
        markers = (template.get("income_statement") or {}).get("closing_markers") or []
    except Exception:  # noqa: BLE001
        markers = []
    codes = tuple(_norm_code(marker) for marker in markers if _norm_code(marker))
    return codes or ("3131", "3141")


def apply_adjustments(ledger: Any, adjustments: Any, *, only_accepted: bool = True,
                      system: Optional[str] = None,
                      strict_balance: bool = True) -> LedgerData:
    """把调整分录应用到账套，返回**新的** :class:`LedgerData`（原账套不变）。

    ``only_accepted=True``（默认）时只应用 ``AdjustOrNot`` 为真的调整；否则全部应用。

    ``system``：项目所用会计制度。**强烈建议显式传入**——自动识别只对 verified 档制度
    打分，参考档制度（如《企业会计制度》）的账套会被误识别为其他制度，进而用错
    利润表科目集与结转科目（历史缺陷：宏讯被识别为民非，损益结转记入 3101 实收资本）。

    ``strict_balance``：是否校验借贷平衡（默认 ``True``）。关闭后允许应用"未编平"分录，
    用于「调整与审定」页面**展示**未编平状态；此时 ``source`` 会追加
    「（未校验借贷平衡）」。

    科目编码取值
    ------------
    每行科目编码按 ``KMCode`` → ``ItemCode`` → ``AccountCode`` 的顺序取第一个非空值
    （规整后为 ``"nan"`` 也视为空）；``KMCode`` 与 ``AccountCode`` 都有值且互不
    相同时抛 ``ValueError``（消息含各字段取值）。``ItemCode`` 在真实 .ecpa 账套中
    存辅助核算项目编码（如 ``ZZ_Customer|WXKY``），仅作历史兜底、不参与冲突判定。
    三字段全空的行计入 ``unmatched``，以「(空科目)」留痕（不再出现 ``"nan"``）。

    借贷平衡校验
    ------------
    默认按 ``AdjustNo`` 分组校验 ``ΣJF = ΣDF``（容差 0.005 元）。``AdjustType=2``
    的自动结转行由程序生成、不参与校验；整组都是自动结转行时跳过。不平时抛
    ``ValueError``（消息含组号与差额），且校验在 :func:`_ensure_row` / 写入余额
    **之前**完成——失败时不会改动任何余额。

    两处**必须成立**的会计逻辑（历史缺陷，已修复）：

    1. **余额表缺行不得静默丢弃**：调整科目在 ``accounts`` 中存在但 ``balances`` 中无行
       （零余额科目不会出现在余额表）时，补一行零余额再应用；科目表里也没有的编码
       才记为 ``unmatched`` 并写入 ``source`` 说明；
    2. **损益类调整必须结转权益**：否则资产负债表一边增资产、一边不动权益，必然不平。
       本函数按利润表模板识别损益科目，把 ``贷−借`` 的净影响自动结转到
       ``closing_markers``（默认 3131 本年利润 / 3141 利润分配），并以
       ``AdjustType=2``（损益结转）单独留痕——**不改变**原调整分组的借贷平衡。
    """
    from workbench.data.loader import _to_frame

    frame = normalize_adjustments(adjustments)
    if frame.empty:
        return ledger

    if only_accepted and "AdjustOrNot" in frame.columns:
        accepted = frame["AdjustOrNot"].fillna(False).astype(bool)
        frame = frame[accepted]
        if frame.empty:
            return ledger

    # 借贷平衡校验必须在任何余额写入之前完成（失败时账套原样不动）
    if strict_balance:
        _check_group_balance(frame.to_dict("records"))

    # 有金额却整表没有科目编码：拒绝对待，不得"看起来做了但没入账"
    amount_rows = [
        record for record in frame.to_dict("records")
        if abs(_as_float(record.get("JF"))) + abs(_as_float(record.get("DF"))) >= 1e-9
    ]
    if amount_rows and not any(_record_code(record) for record in amount_rows):
        raise ValueError(
            "调整分录缺少科目编码：KMCode / AccountCode / 科目编码 均未提供，"
            "已拒绝应用（科目不得静默丢弃）")

    directions = _direction_map(ledger)
    ledger_system = system or _detect_system(ledger)
    balances = getattr(ledger, "balances", None)
    balances = balances.copy() if isinstance(balances, pd.DataFrame) else pd.DataFrame()
    if balances.empty:
        raise ValueError("账套无科目余额表，无法应用调整分录（调整需以余额表为承载）。")

    index_by_code = {
        _norm_code(code): position
        for position, code in enumerate(balances["AccountCode"])
    }

    accounts = getattr(ledger, "accounts", None)
    account_map: dict[str, tuple[str, str]] = {}
    if isinstance(accounts, pd.DataFrame) and len(accounts):
        for item in accounts.to_dict("records"):
            account_map[_norm_code(item.get("AccountCode"))] = (
                str(item.get("AccountName") or ""), str(item.get("Direction") or ""))

    records = frame.to_dict("records")

    # ---- 损益类调整 → 自动结转权益（否则资产负债表与试算平衡均不可能成立） ----
    closing_markers = _closing_codes(ledger_system)
    touched_closing = any(
        _record_code(record) in closing_markers
        for record in records)
    pl_prefixes = _income_prefixes(ledger_system) or {"5"}
    pl_records: list[dict[str, Any]] = []
    for record in records:
        if int(_as_float(record.get("AdjustType") or 0)) != 0:
            continue
        code = _record_code(record)
        if code[:4] not in pl_prefixes:
            continue
        if (abs(_as_float(record.get("JF"))) < 1e-9
                and abs(_as_float(record.get("DF"))) < 1e-9):
            continue
        pl_records.append(record)

    closing_rows: list[dict[str, Any]] = []
    if pl_records and not touched_closing:
        known = set(index_by_code) | set(account_map)
        target = next((code for code in closing_markers if code in known), closing_markers[0])
        net_jf = net_df = 0.0
        for offset, record in enumerate(pl_records, start=900):
            code = _record_code(record)
            jf, df = _as_float(record.get("JF")), _as_float(record.get("DF"))
            period = int(_as_float(record.get("AdjustPeriod") or 0))
            # ① 冲平该损益科目（原借→贷、原贷→借）
            closing_rows.append({
                "AdjustNo": "CLOSE-PL", "OrderNumber": offset, "AdjustType": 2,
                "AdjustPeriod": period,
                "AdjustReason": f"（自动结转）{code} 结转本年利润",
                "ReportItemName": "本年利润",
                "KMCode": code, "KM1": str(record.get("KM1") or ""),
                "KM2": "转平损益",
                "JF": df, "DF": jf,
                "AdjustOrNot": True,
                "AdjustOrNotReason": "系统自动结转（非人工新增调整）",
            })
            # ② 汇总结转到权益
            net_jf += jf
            net_df += df
        net = net_df - net_jf
        closing_rows.append({
            "AdjustNo": "CLOSE-PL", "OrderNumber": 999, "AdjustType": 2,
            "AdjustPeriod": max(int(_as_float(r.get("AdjustPeriod") or 0))
                                for r in pl_records),
            "AdjustReason": "（自动结转）损益类调整净额转入所有者权益",
            "ReportItemName": "本年利润",
            "KMCode": target, "KM1": account_map.get(target, ("", ""))[0] or "本年利润",
            "KM2": "转入权益",
            "JF": -net if net < 0 else 0.0,
            "DF": net if net > 0 else 0.0,
            "AdjustOrNot": True,
            "AdjustOrNotReason": "系统自动结转（非人工新增调整）",
        })
        frame = pd.concat([frame, _to_frame(closing_rows, ENTITY_MODELS["adjustments"],
                                            entity_name="adjustments")], ignore_index=True)
        records = frame.to_dict("records")

    # 记录无法落座的科目（不静默丢弃）
    unmatched: list[str] = []
    added: list[str] = []

    def _ensure_row(code: str) -> Optional[int]:
        position = index_by_code.get(code)
        if position is not None:
            return position
        name, direction = account_map.get(code, ("", ""))
        if not name and not direction:
            return None
        row = {column: 0.0 for column in balances.columns}
        row.update({"AccountCode": code, "AccountName": name, "Direction": direction})
        balances.loc[len(balances)] = row
        index_by_code[code] = len(balances) - 1
        added.append(code)
        return index_by_code[code]

    def _ancestor_positions(code: str) -> list[int]:
        """返回该科目在余额表中的**所有已存在上级科目**行号。

        为什么要连带更新上级：试算平衡校验取「一级科目（总账口径）」，
        即只汇总无上级的 4 位科目；若只把调整记到明细科目（如 410415 未分配利润），
        其上级 4104 利润分配不会变，一级科目口径就会少计——实测华泰因此出现
        期初差 16,609.23 / 期末差 33,218.46。上级行在源数据中本就等于子树合计，
        同步加上同一 delta 才能保持一致。
        """
        positions: list[int] = []
        for cut in range(len(code) - 1, 0, -1):
            position = index_by_code.get(code[:cut])
            if position is not None:
                positions.append(position)
        return positions

    for record in records:
        code = _record_code(record)
        jf, df = _as_float(record.get("JF")), _as_float(record.get("DF"))
        if abs(jf) < 1e-9 and abs(df) < 1e-9:
            continue
        if not code:
            unmatched.append("(空科目)")
            continue
        position = _ensure_row(code)
        if position is None:
            unmatched.append(code)
            continue
        direction = (directions.get(code) or account_map.get(code, ("", ""))[1]
                     or FS._lookup_standard_direction(code, ledger_system))
        delta = _signed_delta(jf, df, direction)
        is_opening = int(_as_float(record.get("AdjustPeriod") or 0)) == 0
        for target in [position, *_ancestor_positions(code)]:
            balances.at[target, "QMYE"] = _as_float(balances.at[target, "QMYE"]) + delta
            if is_opening:
                balances.at[target, "QCYE"] = _as_float(balances.at[target, "QCYE"]) + delta

    # 调整分录同时以"凭证"形式并入，使利润表（发生额口径）反映调整
    vouchers = getattr(ledger, "vouchers", None)
    vouchers = vouchers.copy() if isinstance(vouchers, pd.DataFrame) else pd.DataFrame(columns=list(
        ENTITY_MODELS["vouchers"].model_fields))
    if not frame.empty and "VoucherID" in vouchers.columns:
        next_id = int(vouchers["VoucherID"].max() or 0) + 1 if len(vouchers) else 1
    else:
        next_id = 1
    extra_vouchers: list[dict[str, Any]] = []
    if len(vouchers) and "Date" in vouchers.columns and vouchers["Date"].notna().any():
        adj_date = pd.to_datetime(vouchers["Date"]).max()
    else:
        adj_date = pd.Timestamp(getattr(ledger, "loaded_at", None) or "2025-12-31")
    for record in records:
        code = _record_code(record)
        jf, df = _as_float(record.get("JF")), _as_float(record.get("DF"))
        if not code or (abs(jf) < 1e-9 and abs(df) < 1e-9):
            continue
        extra_vouchers.append({
            "VoucherID": next_id,
            "VoucherType": "调整",
            "VoucherNumber": str(record.get("AdjustNo") or f"ADJ{next_id:04d}"),
            "Date": adj_date,
            "ZY": str(record.get("AdjustReason") or "")[:200],
            "AccountCode": code,
            "AccountName": str(record.get("KM1") or ""),
            "JF": jf,
            "DF": df,
            "OrderNumber": int(_as_float(record.get("OrderNumber") or 0)),
        })
        next_id += 1

    combined = pd.concat([vouchers, _to_frame(extra_vouchers, ENTITY_MODELS["vouchers"],
                                             entity_name="vouchers")], ignore_index=True) \
        if extra_vouchers else vouchers

    result = ledger.model_copy(deep=True)
    result.balances = balances
    result.vouchers = combined
    result.adjustments = frame
    result.source = f"{getattr(ledger, 'source', '')}#已应用调整{len(frame)}行"
    if not strict_balance:
        result.source += "（未校验借贷平衡）"
    if closing_rows:
        result.source += f"（含自动结转 {len(closing_rows)} 行）"
    if added:
        result.source += f"（余额表补零行科目：{sorted(set(added))}）"
    if unmatched:
        result.source += f"（{len(unmatched)} 行科目未在科目表中命中，未应用：{sorted(set(unmatched))}）"
    return result


def build_adjustment_impact(ledger: Any, adjustments: Any, *,
                            system: Optional[str] = None) -> dict:
    """调整影响测算：调整前 vs 调整后的试算平衡与三大报表关键行。

    ``system`` 必须与项目所用会计制度一致；不传时各报表会**自动识别制度**——
    调整后余额会改变"报表勾稽裁决"，可能识别成另一套制度，导致影响测算失真
    （历史缺陷：宏讯项目因此被识别为民非，资产/负债/净利润全错）。

    借贷不平的分录**不抛错**（内部以 ``strict_balance=False`` 调用
    :func:`apply_adjustments`），而是以 ``未编平=True`` 如实呈现，供「调整与审定」
    页面展示未编平状态；门禁由 ``workbench.comm.build_audited_tb`` 判定。

    返回::

        {
          "调整行数": int, "已采用行数": int,
          "未编平": bool, "借方合计": float, "贷方合计": float,
          "科目影响": DataFrame(科目/调整前/调整额/调整后),
          "试算平衡": {"调整前": {...}, "调整后": {...}},
          "报表": {"调整前": {关键行}, "调整后": {关键行}},
        }
    """
    frame = normalize_adjustments(adjustments)
    accepted = frame
    if "AdjustOrNot" in frame.columns and not frame.empty:
        accepted = frame[frame["AdjustOrNot"].fillna(False).astype(bool)]

    # 自动结转行（AdjustType=2）是"损益→权益"的对方分录，不参与原调整的借贷平衡校验
    balance_rows = accepted
    if "AdjustType" in accepted.columns and len(accepted):
        balance_rows = accepted[accepted["AdjustType"].apply(
            lambda value: int(_as_float(value)) != 2)]

    debit = float(balance_rows["JF"].apply(_as_float).sum()) if len(balance_rows) else 0.0
    credit = float(balance_rows["DF"].apply(_as_float).sum()) if len(balance_rows) else 0.0
    unbalanced = abs(debit - credit) > _TOLERANCE

    # 展示场景允许"未编平"：不走严格平衡校验，否则「调整与审定」页面会因 500 无法
    # 显示未编平状态；门禁由 build_audited_tb 依据「未编平」与调整后试算平衡另行判定。
    adjusted = apply_adjustments(ledger, adjustments, system=system, strict_balance=False)
    applied = getattr(adjusted, "adjustments", None)
    closing_count = int(
        (applied["AdjustType"].apply(_as_float) == 2).sum()
    ) if isinstance(applied, pd.DataFrame) and "AdjustType" in applied.columns else 0

    before = getattr(ledger, "balances", pd.DataFrame())
    after = getattr(adjusted, "balances", pd.DataFrame())

    def _by_code(target: pd.DataFrame) -> dict[str, float]:
        return {
            _norm_code(code): _as_float(value)
            for code, value in zip(target.get("AccountCode", []), target.get("QMYE", []))
        }

    before_by_code, after_by_code = _by_code(before), _by_code(after)
    rows = []
    for code in sorted(set(before_by_code) | set(after_by_code)):
        qm_before = before_by_code.get(code, 0.0)
        qm_after = after_by_code.get(code, 0.0)
        if abs(qm_before - qm_after) > 1e-9:
            rows.append({"科目": code, "调整前期末": qm_before,
                         "调整额": round(qm_after - qm_before, 2),
                         "调整后期末": qm_after})
    impact_rows = pd.DataFrame(rows, columns=["科目", "调整前期末", "调整额", "调整后期末"])

    keys = ["资产总计", "负债合计", "所有者权益合计", "四、净利润"]

    def _pick(target: pd.DataFrame, column: str, *labels: str) -> float:
        if target is None or target.empty:
            return 0.0
        view = target.groupby("项目")[column].sum().to_dict()
        for label in labels:
            if label in view and not pd.isna(view[label]):
                return float(view[label])
        for name, value in view.items():
            if any(str(name).startswith(label) for label in labels) and not pd.isna(value):
                return float(value)
        return 0.0

    def _key_rows(target: Any) -> dict[str, float]:
        bs = FS.build_balance_sheet(target, system=system)
        inc = FS.build_income_statement(target, system=system)
        return {
            "资产总计": _pick(bs, "期末余额", "资产总计"),
            "负债合计": _pick(bs, "期末余额", "负债合计"),
            "所有者权益合计": _pick(bs, "期末余额", "所有者权益合计", "所有者权益"),
            "四、净利润": _pick(inc, "本期金额", "四、净利润", "五、净利润", "净利润"),
        }

    return {
        "调整行数": int(len(frame)),
        "已采用行数": int(len(accepted)),
        "自动结转行数": closing_count,
        "借方合计": round(debit, 2),
        "贷方合计": round(credit, 2),
        "未编平": bool(unbalanced),
        "科目影响": impact_rows,
        "试算平衡": {
            "调整前": tb_report.build_trial_balance_check(ledger),
            "调整后": tb_report.build_trial_balance_check(adjusted),
        },
        "报表": {"调整前": _key_rows(ledger), "调整后": _key_rows(adjusted)},
        "_adjusted_ledger": adjusted,
        "报表关键行": keys,
    }


def describe_adjustment_impact(impact: dict) -> str:
    """把影响测算渲染为可读文本（供报告/CLI 使用）。"""
    lines: list[str] = []
    lines.append(f"调整行数：{impact['调整行数']}（已采用 {impact['已采用行数']}）")
    closing = int(impact.get("自动结转行数") or 0)
    if closing:
        lines.append(f"其中自动结转（损益→权益）：{closing} 行（不计入借方/贷方合计）")
    lines.append(f"借方合计：{impact['借方合计']:,.2f}  贷方合计：{impact['贷方合计']:,.2f}"
                 f"  {'**未编平**' if impact['未编平'] else '已编平'}")
    before, after = impact["报表"]["调整前"], impact["报表"]["调整后"]
    lines.append("报表影响：")
    for key in impact["报表关键行"]:
        delta = after[key] - before[key]
        lines.append(f"  {key}: {before[key]:,.2f} → {after[key]:,.2f}（{delta:+,.2f}）")
    lines.append(f"试算平衡（调整后）：{'通过' if impact['试算平衡']['调整后']['balanced'] else '未通过'}")
    return "\n".join(lines)
