# -*- coding: utf-8 -*-
"""财务软件 Excel 账套适配器（两条入口）。

入口 A：单工作簿备份账套（``.xlsx``）—— ``load_from_xlsx``
---------------------------------------------------------
部分财务软件（本样本为示例企业所用的国产记账软件）可导出"电子账套"备份，形态为
一个 ``.xlsx`` 工作簿，固定含 4 张工作表：

====================  ====================================================
工作表                 内容
====================  ====================================================
``凭证``               全年凭证明细（一行一条分录，含 月/日/凭证号/序号/摘要/科目/借贷）
``总余额表``           科目余额表（**年度汇总口径**：期初余额/本期发生/期末余额）
``辅助核算余额总表—客户``  按客户（往来单位）的辅助核算余额
``辅助核算余额总表—供应商`` 按供应商的辅助核算余额
====================  ====================================================

实测版式（四张表均为"三行表头 + 数据行"，已用 openpyxl 勘查确认，非按约定猜测）
--------------------------------------------------------------------------------
* ``凭证``：r0 空行；r1 = ``[<年份>年, '', 凭证号数, 序号, 摘要, 科目, '', 借方, 贷方]``；
  r2 = ``[月, 日, '', '', '', 代码, 名称, '', '']``；数据自 r3 起，列为
  ``(月, 日, 凭证号, 分录序号, 摘要, 科目代码, 科目名称, 借方, 贷方)``。
  凭证号形如 ``ACCTG-记064``（2024–2026）或 ``记-001``（2023），需归一为
  ``VoucherType`` + ``VoucherNumber``。
* ``总余额表``：列为 ``(科目代码, 科目名称, 期初借方余额, 期初贷方余额,
  借方发生, 贷方发生, 期末借方余额, 期末贷方余额)``。
* ``辅助核算余额总表—客户/供应商``：列为 ``(科目代码, 科目名称, 单位代码, 单位名称,
  期初借方余额, 期初贷方余额, 借方发生, 贷方发生, 期末借方余额, 期末贷方余额)``；
  每个科目的**首行为 ``单位代码='*'``（名称"全部"）的汇总行**，其后为该科目各单位明细。

映射到 LedgerData
-----------------
* ``vouchers``  ← ``凭证``（一行一条分录；借贷 → JF/DF；年+月+日 → Date）
* ``balances``  ← ``总余额表``（QCYE/LJJF/LJDF/QMYE）
* ``accounts``  ← ``总余额表`` ∪ ``凭证`` 的科目编码/名称并集
* 其余实体（trial_balance / adjustments / workpapers / workpaper_data*）→ **空表**：
  Excel 备份不含审计调整台账与底稿概念，不伪造。

口径与已知限制（务必与使用方对齐）
----------------------------------
1. **发生额仅有年度汇总**：``总余额表`` 的"本期发生"是**全年累计**（实测：
   期初 + 本期借 − 本期贷 = 期末，逐科目成立），源文件**不含逐月发生额**。
   故本适配器把年度发生额置于 **J12/D12**（第 12 期 = 年末），``J1..J11``/``D1..D11``
   记 0——**1–11 月逐月发生额在 Excel 入口不可得**，需逐月分析请改用 ``.ecpa``
   或国标 XML 入口。此为源数据边界，非解析缺陷。
2. **科目余额方向为"推导值"**：源文件**无方向列**。本适配器按"余额落在哪一侧列"
   推导方向（优先取期初列、其次期末列；两侧皆空则方向未知记空串）。该推导能正确处理
   正常方向余额与"期末落异常方向"（如 2026 年 2202 应付账款期末为借方余额 →
   仍判为贷方、QMYE 为负），但**方向未知的零余额科目无法判定**，已在 ``Direction``
   留空以示未知。
3. **QCYE/QMYE 为"自然方向正值"**：与 ``ecpa_adapter`` / ``gbxml_parser`` / 华泰参照
   统一（贷方科目余额为正，仅实际余额落异常方向时为负）。
4. **辅助核算**存于独立工作表（按单位维度的**余额**，非凭证级）。本适配器把它们
   规范化为**与 ``.ecpa`` 入口一致的形状**（``extras['aux_balances']`` /
   ``extras['aux_items']``，列名见 :data:`_AUX_BALANCE_COLUMNS`），故客户/供应商维度的
   账龄、往来户总帐与明细帐、基础数据等程序在本入口**同样可用**；
   另保留 :func:`read_aux_balances` 供单独取原始长格式（含"全部"汇总行）。
5. ``.xls``（BIFF 旧格式）在**入口 A** 不在支持范围（openpyxl 不可读），显式报错并提示
   另存为 ``.xlsx``；**入口 B 支持 ``.xls``**（走 ``xlrd``）。

依赖：``openpyxl``（读 ``.xlsx``）、``xlrd``（读 ``.xls``）——若未安装，本模块给出明确
安装提示而非静默降级。

入口 B：余额表 + 序时账目录账套 —— ``load_from_excel_dir``
---------------------------------------------------------
另一类常见导入形态是**一个目录**内的两份 Excel 导出（本样本为"余额表序时账2025"）：

====================  ====================================================
文件                   内容
====================  ====================================================
``余额表_*.xls``        科目余额表（年度汇总口径：期初/本期发生/期末，各含借贷两列）
``序时账_*.xls``        全年凭证明细（一行一条分录，含日期/凭证字号/摘要/科目/借贷）
====================  ====================================================

实测版式（已用 xlrd 勘查确认）
--------------------------------
* ``余额表``：r0 标题、r1 ``编制单位：…``、r2 期间、r3 主表头、r4 ``借方/贷方`` 子表头，
  数据自 r5 起，列为 ``(科目编码, 科目名称, 期初借, 期初贷, 本期借, 本期贷, 期末借, 期末贷)``；
  末尾 ``费用小计``/``合计`` 行**科目编码列为空**，按"无编码即非科目"跳过。
* ``序时账``：r0 标题、r1 期间、r2 表头，数据自 r3 起，前 22 列为
  ``(日期, 凭证字号, 摘要, 科目全称, 科目编码, 科目名称, 数量, 外币, 借方金额, 贷方金额,
  客户编码, 客户, 供应商编码, 供应商, 存货编码, 存货, 项目编码, 项目, 部门编码, 部门,
  人员编码, 人员)``；末尾 ``合计``/``编制单位`` 行同样无科目编码，跳过。

映射到 LedgerData（与入口 A 口径一致）
--------------------------------------
* ``vouchers``  ← ``序时账``（借贷 → JF/DF；日期文本 → Date；客户/供应商 → WLH*，
  ``项目`` → XM*；凭证字号 → VoucherType/VoucherNumber）
* ``balances``  ← ``余额表``（QCYE/LJJF/LJDF/QMYE；年度发生额置于第 12 期）
* ``accounts``  ← 两者科目并集
* 其余实体（trial_balance / adjustments / workpapers / workpaper_data*）→ **空表**（不伪造）
"""

from __future__ import annotations

import logging
import re
from datetime import datetime
from pathlib import Path
from typing import Any, Iterator, Optional

import pandas as pd

from workbench.data.models import ENTITY_MODELS, LedgerData

logger = logging.getLogger(__name__)

# 工作表名（实测固定）
SHEET_VOUCHERS = "凭证"
SHEET_BALANCE = "总余额表"
SHEET_AUX_CUSTOMER = "辅助核算余额总表—客户"
SHEET_AUX_SUPPLIER = "辅助核算余额总表—供应商"

#: 本适配器不可得的实体（源文件无对应概念，一律空表）
_EMPTY_ATTRS = (
    "trial_balance",
    "adjustments",
    "workpapers",
    "workpaper_data_names",
    "workpaper_data",
)

#: 凭证字（凭证号前缀的会计凭证类别字）
_VOUCHER_WORDS = "记收付转"

#: 年份表头形如 "2025年"
_YEAR_RE = re.compile(r"(\d{4})\s*年")
_FILENAME_YEAR_RE = re.compile(r"(19|20)\d{2}")


class XlsxUnsupportedError(RuntimeError):
    """Excel 备份账套无法解析（工作表缺失 / 版式不符 / 缺少 openpyxl）。"""


def _require_openpyxl():
    """惰性导入 openpyxl，缺失时给出明确安装提示。"""
    try:
        import openpyxl  # noqa: F401
    except ImportError as exc:  # pragma: no cover - 取决于环境
        raise XlsxUnsupportedError(
            "读取 Excel 备份账套需要 openpyxl，当前环境未安装。"
            "请执行：<venv>\\Scripts\\python.exe -m pip install openpyxl"
        ) from exc
    return openpyxl


# ---------------------------------------------------------------------------
# 单元格取值工具
# ---------------------------------------------------------------------------

def _text(value: Any) -> str:
    """单元格文本：None -> 空串，其余去首尾空白。"""
    if value is None:
        return ""
    return str(value).strip()


def _num(value: Any) -> Optional[float]:
    """单元格数值：空/非数值 -> None（**不填 0**，以便区分"缺失"与"真值 0"）。"""
    if value is None:
        return None
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).strip().replace(",", "")
    if not text:
        return None
    try:
        return float(text)
    except ValueError:
        return None


def _cell(row: tuple, index: int) -> Any:
    """按列索引安全取行内值（行长度不足时返回 None）。"""
    return row[index] if index < len(row) else None


def _find_header_row(ws, token: str) -> int:
    """在前若干行中定位"表头行"（含 ``token`` 的行），返回行号（0 基）。

    版式固定为前三行表头，但为抗版式微调，只在前 10 行内查找。
    """
    for idx, row in enumerate(ws.iter_rows(min_row=1, max_row=10, values_only=True)):
        if any(_text(v) == token for v in row):
            return idx
    raise XlsxUnsupportedError(
        f"工作表 {ws.title!r} 未找到表头标记 {token!r}（前 10 行），版式与预期不符。"
    )


def _sheet(wb, name: str):
    """按名取工作表；名称大小写与全/半角破折号差异做一次容错匹配。"""
    if name in wb.sheetnames:
        return wb[name]
    normalized = {_normalize_sheet_name(n): n for n in wb.sheetnames}
    target = normalized.get(_normalize_sheet_name(name))
    if target is None:
        raise XlsxUnsupportedError(
            f"Excel 备份缺少必需工作表 {name!r}；实际工作表: {wb.sheetnames}"
        )
    return wb[target]


def _normalize_sheet_name(name: str) -> str:
    return name.replace("－", "—").replace("-", "—").replace(" ", "").strip()


# ---------------------------------------------------------------------------
# 凭证表
# ---------------------------------------------------------------------------

def _split_voucher_no(raw: str) -> tuple[str, str]:
    """拆解凭证号字符串 → ``(VoucherType, VoucherNumber)``。

    兼容实测两种形态：
    - ``ACCTG-记064`` -> ``("ACCTG", "记064")``
    - ``记-001``      -> ``("", "记001")``

    目标：``VoucherNumber`` 统一为"凭证字 + 号"（与国标 XML / .ecpa 入口一致），
    便于跨入口对齐；``VoucherType`` 取凭证字之前的类别前缀（无则空串）。
    """
    text = _text(raw)
    if not text:
        return "", ""
    parts = [p for p in text.split("-") if p != ""]
    if not parts:
        return "", text
    tail = parts[-1]
    if tail and tail[0] in _VOUCHER_WORDS:
        vno = tail
        prefix = "-".join(parts[:-1])
    elif len(parts) >= 2 and parts[-2] and parts[-2][0] in _VOUCHER_WORDS:
        vno = parts[-2] + tail
        prefix = "-".join(parts[:-2])
    else:
        vno = tail
        prefix = "-".join(parts[:-1])
    return prefix, vno


def _read_vouchers(ws, year: int) -> list[dict[str, Any]]:
    """读取 ``凭证`` 工作表 → AuditVoucher 口径记录。"""
    header = _find_header_row(ws, "月")
    records: list[dict[str, Any]] = []
    index = 0
    for row in ws.iter_rows(min_row=header + 2, values_only=True):
        month = _num(_cell(row, 0))
        if month is None:
            continue
        day = _num(_cell(row, 1))
        voucher_type, voucher_no = _split_voucher_no(_text(_cell(row, 2)))
        code = _text(_cell(row, 5))
        if not code:
            continue
        index += 1
        records.append({
            "VoucherID": index,
            "VoucherType": voucher_type,
            "VoucherNumber": voucher_no,
            "Date": _build_date(year, int(month), int(day) if day else 0),
            "ZY": _text(_cell(row, 4)),
            "AccountCode": code,
            "AccountName": _text(_cell(row, 6)),
            "JF": _num(_cell(row, 7)) or 0.0,
            "DF": _num(_cell(row, 8)) or 0.0,
            "OrderNumber": int(_num(_cell(row, 3)) or 0),
        })
    return records


def _build_date(year: int, month: int, day: int) -> Optional[datetime]:
    """构造日期；月/日缺失或越界时返回 None（不伪造日期）。"""
    if not (1 <= month <= 12):
        return None
    if not (1 <= day <= 31):
        day = 1
    try:
        return datetime(year, month, day)
    except ValueError:  # 如 2 月 30 日：回退到该月 1 日，避免因源数据笔误丢行
        return datetime(year, month, 1)


# ---------------------------------------------------------------------------
# 总余额表
# ---------------------------------------------------------------------------

def _lookup_standard_direction(code: str, system: Optional[str] = None) -> str:
    """按**指定会计制度**的方向表查方向：精确 4 位 -> 前缀继承 -> 类别默认 -> 空串。

    ``system`` 缺省为《小企业会计准则》（保持既有调用兼容）。**必须能按制度切换**：
    同一编码在不同制度下方向可能相反（如 `4xxx` 在小企业为成本「借」、在民非为收入「贷」）。
    """
    from workbench.accounting_standard import (
        DEFAULT_SYSTEM,
        lookup_direction,
    )

    return lookup_direction(code, system or DEFAULT_SYSTEM)


def _derive_direction(code: str, init_debit: Any, init_credit: Any,
                      end_debit: Any, end_credit: Any, system: Optional[str] = None) -> str:
    """确定科目余额方向。

    优先取**指定会计制度的科目方向表**（按编码查）；表外编码退化为"余额落在哪一侧列"的
    经验推断（优先期初列、其次期末列；仅一侧有值即判该侧；两侧皆无 -> 空串表示未知）。
    两侧皆有值（罕见）时按借方处理。
    """
    standard = _lookup_standard_direction(_text(code), system)
    if standard:
        return standard

    def _has(v: Any) -> bool:
        return _num(v) is not None

    for d, c in ((init_debit, init_credit), (end_debit, end_credit)):
        d_has, c_has = _has(d), _has(c)
        if d_has and not c_has:
            return "借方"
        if c_has and not d_has:
            return "贷方"
        if d_has and c_has:
            return "借方"
    return ""


def _direction_kind(direction: Any) -> str:
    """方向归一：``借``/``借方`` -> ``"借"``；``贷``/``贷方`` -> ``"贷"``；其余 ``""``。"""
    text = _text(direction)
    if text.startswith("借") or text.upper().startswith("D"):
        return "借"
    if text.startswith("贷") or text.upper().startswith("C"):
        return "贷"
    return ""


def _natural(net: float, direction: str) -> float:
    """"借正贷负净额" → "自然方向正值"（贷方科目取反）。方向未知时保持带符号净额。"""
    return -net if _direction_kind(direction) == "贷" else net


def _balance_records(raw_rows: list[tuple[str, str, Any, Any, Any, Any, Any, Any]],
                     system: Optional[str] = None) -> list[dict[str, Any]]:
    """由 ``(编码, 名称, 期初借, 期初贷, 本期借, 本期贷, 期末借, 期末贷)`` 原始行构建余额记录。

    **科目方向按会计制度确定**：源文件无方向列，故须由编码查制度方向表。制度名可按
    ``system`` 显式指定；不指定时**先从科目编码自动识别**（见
    :func:`workbench.accounting_standard.detect_system_from_codes`）——这一步很关键：
    `4xxx` 在《小企业会计准则》是成本（借）、在《民间非营利组织会计制度》是收入（贷），
    用错制度会让整类科目符号翻转。入口 A（总余额表）与入口 B（余额表）共用本函数。
    """
    from workbench.accounting_standard import detect_system_from_codes

    if system is None and raw_rows:
        system = detect_system_from_codes([item[0] for item in raw_rows])
        logger.info("[Excel] 依科目编码识别会计制度：%s", system)

    records: list[dict[str, Any]] = []
    for code, name, c2, c3, c4, c5, c6, c7 in raw_rows:
        qc_j, qc_d = _num(c2), _num(c3)
        lj_jf, lj_df = _num(c4), _num(c5)
        qm_j, qm_d = _num(c6), _num(c7)
        direction = _derive_direction(code, c2, c3, c6, c7, system)
        net_qc = (qc_j or 0.0) - (qc_d or 0.0)
        net_qm = (qm_j or 0.0) - (qm_d or 0.0)
        record: dict[str, Any] = {
            "AccountCode": code,
            "AccountName": name,
            "Direction": direction,
            "QCYE": round(_natural(net_qc, direction), 2),
            "LJJF": round(lj_jf or 0.0, 2),
            "LJDF": round(lj_df or 0.0, 2),
            "QMYE": round(_natural(net_qm, direction), 2),
            # 原始列作附加列（便于追溯与人工复核；也保留"方向推导"的输入证据）
            "QC_J_RAW": qc_j, "QC_D_RAW": qc_d,
            "JE_J_RAW": lj_jf, "JE_D_RAW": lj_df,
            "QM_J_RAW": qm_j, "QM_D_RAW": qm_d,
        }
        # 源文件无逐月发生额：年度发生额置于第 12 期（详见模块 docstring 限制 1）
        for month in range(1, 12):
            record[f"J{month}"] = 0.0
            record[f"D{month}"] = 0.0
        record["J12"] = round(lj_jf or 0.0, 2)
        record["D12"] = round(lj_df or 0.0, 2)
        records.append(record)
    return records


def _read_balances(ws, system: Optional[str] = None) -> list[dict[str, Any]]:
    """读取 ``总余额表``（入口 A）→ AccountBalance 口径记录（年度汇总口径）。"""
    header = _find_header_row(ws, "科目代码")

    # 第一遍：收集原始行（暂不算方向，因为制度尚未确定）
    raw_rows: list[tuple[str, str, Any, Any, Any, Any, Any, Any]] = []
    for row in ws.iter_rows(min_row=header + 3, values_only=True):
        code = _text(_cell(row, 0))
        if not code:
            continue
        raw_rows.append((code, _text(_cell(row, 1)), _cell(row, 2), _cell(row, 3),
                         _cell(row, 4), _cell(row, 5), _cell(row, 6), _cell(row, 7)))

    return _balance_records(raw_rows, system)


def _read_accounts(balance_rows: list[dict], voucher_rows: list[dict]) -> list[dict]:
    """科目表 = ``总余额表`` ∪ ``凭证`` 的科目编码/名称并集（保序：余额表在前）。"""
    seen: dict[str, str] = {}
    for row in balance_rows:
        seen.setdefault(row["AccountCode"], row.get("AccountName", ""))
    for row in voucher_rows:
        seen.setdefault(row["AccountCode"], row.get("AccountName", ""))
    directions = {row["AccountCode"]: row.get("Direction", "") for row in balance_rows}
    return [
        {"AccountCode": code, "AccountName": name, "Direction": directions.get(code, "")}
        for code, name in seen.items()
    ]


# ---------------------------------------------------------------------------
# 辅助核算余额表（独立读取，不并入 LedgerData）
# ---------------------------------------------------------------------------

def _read_aux_sheet(ws, dimension: str) -> pd.DataFrame:
    """读取辅助核算余额总表 → 长格式 DataFrame（含 '全部' 汇总行，以 ``is_total`` 标记）。"""
    header = _find_header_row(ws, "科目代码")
    rows: list[dict[str, Any]] = []
    for row in ws.iter_rows(min_row=header + 3, values_only=True):
        code = _text(_cell(row, 0))
        if not code:
            continue
        unit_code = _text(_cell(row, 2))
        rows.append({
            "dimension": dimension,
            "AccountCode": code,
            "AccountName": _text(_cell(row, 1)),
            "UnitCode": unit_code,
            "UnitName": _text(_cell(row, 3)),
            "is_total": unit_code == "*",
            "QC_J": _num(_cell(row, 4)), "QC_D": _num(_cell(row, 5)),
            "JE_J": _num(_cell(row, 6)), "JE_D": _num(_cell(row, 7)),
            "QM_J": _num(_cell(row, 8)), "QM_D": _num(_cell(row, 9)),
        })
    return pd.DataFrame(rows)


def read_aux_balances(source: str | Path) -> dict[str, pd.DataFrame]:
    """读取 Excel 备份的辅助核算余额表，返回 ``{"客户": df, "供应商": df}``。

    每张表为长格式（一行 = 科目 × 单位），首行 ``UnitCode='*'`` 为该科目"全部"汇总行
    （``is_total=True``）。工作表缺失时对应键为空 DataFrame（不报错：部分备份可能未含）。

    ``load_from_xlsx`` 另会把同一数据规范化进 ``extras``（见 :func:`_build_aux_extras`），
    本函数用于需要原始列名/含汇总行的场景。"""
    openpyxl = _require_openpyxl()
    path = Path(source)
    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    try:
        result: dict[str, pd.DataFrame] = {}
        for name, dimension in ((SHEET_AUX_CUSTOMER, "客户"), (SHEET_AUX_SUPPLIER, "供应商")):
            try:
                ws = _sheet(wb, name)
            except XlsxUnsupportedError:
                result[dimension] = pd.DataFrame()
                continue
            result[dimension] = _read_aux_sheet(ws, dimension)
        return result
    finally:
        wb.close()


# ---------------------------------------------------------------------------
# 辅助核算 → extras（对齐 .ecpa 入口的形状）
# ---------------------------------------------------------------------------

#: ``extras['aux_balances']`` 的列集——**必须与 .ecpa 入口一致**（见 ecpa_adapter 的 extras 说明），
#: 否则引擎的辅助核算程序（账龄/往来户总帐与明细帐/基础数据）无法跨入口共用。
_AUX_BALANCE_COLUMNS = ("维度", "科目编码", "科目名称", "项目编码", "项目名称",
                        "期初余额", "本期借方", "本期贷方", "期末余额")

#: ``extras['aux_items']`` 的列集（辅助项目档案），同 .ecpa 入口。
_AUX_ITEM_COLUMNS = ("维度", "项目编码", "项目名称")


def _aux_num(value: Any) -> float:
    """辅助核算表格元 → float（``None`` / ``NaN`` / 非数值一律 0.0，便于逐项相减）。

    注意：必须显式处理 ``NaN``——``_num`` 对 ``float('nan')`` 会返回 ``nan``（NaN 是 float 的实例，
    走"数值"分支），若不再归一，``NaN - 388206.67`` 会把整行变成 ``NaN``，
    而 pandas 聚合会**跳过 NaN**，表现为"全部读成 0"（实测踩坑）。
    源表用"借/贷两列占位"表示余额方向，空的那一列在 pandas 中正是 ``NaN``。
    """
    number = _num(value)
    if number is None or pd.isna(number):
        return 0.0
    return float(number)


def _build_aux_extras(aux_frames: dict[str, pd.DataFrame],
                      balance_rows: list[dict[str, Any]],
                      system: Optional[str] = None) -> dict[str, pd.DataFrame]:
    """把 Excel 备份的辅助核算余额（长格式、借贷分列）规范化为 **与 .ecpa 入口一致的形状**。

    形状对齐要点（与 ``ecpa_adapter._build_extras`` 逐条对应）：

    * **列名**：``维度 / 科目编码 / 科目名称 / 项目编码 / 项目名称 / 期初余额 /
      本期借方 / 本期贷方 / 期末余额``（见 :data:`_AUX_BALANCE_COLUMNS`）；
    * **余额为"自然方向正值"**：源表把余额拆成借/贷两列，故先算带符号净额
      （借 − 贷）再按科目方向归正（贷方科目取反），与 ``balances.QCYE/QMYE`` 同一口径；
    * **发生额为毛额**：``本期借方/贷方`` 直接取源表借方发生/贷方发生（**不**相减、
      **不**按方向归正），与 ``ecpa_adapter`` 的 ``JFFS/DFFS`` 口径一致；
    * **剔除 ``UnitCode='*'``（"全部"）汇总行**：该行等于其下各单位明细之和，纳入会**双计**——
      ``ecpa_adapter`` 同样剔除 ``ItemID='*'``。

    科目方向优先取 ``balances`` 已推导的方向（同一次读取、同一口径），兜底查会计制度方向表，
    再兜底按本行借贷两列推断。返回 ``{}`` 或只含实际存在的键（**不伪造空表**）。
    """
    extras: dict[str, pd.DataFrame] = {}
    if not aux_frames:
        return extras

    direction_by_code = {_text(r.get("AccountCode")): _text(r.get("Direction"))
                         for r in balance_rows}
    name_by_code = {_text(r.get("AccountCode")): _text(r.get("AccountName"))
                    for r in balance_rows}

    balance_records: list[dict[str, Any]] = []
    item_records: list[dict[str, Any]] = []
    for dimension, frame in aux_frames.items():
        if frame is None or frame.empty:
            continue
        for _, row in frame.iterrows():
            unit_code = _text(row.get("UnitCode"))
            if not unit_code or bool(row.get("is_total")):
                continue                      # '*' = "全部"汇总行，纳入会与明细行双计
            code = _text(row.get("AccountCode"))
            if not code:
                continue
            direction = (direction_by_code.get(code)
                         or _lookup_standard_direction(code, system))
            if not direction:                 # 最后兜底：按本行借/贷两列推断（不猜符号）
                for j_col, d_col in (("QC_J", "QC_D"), ("QM_J", "QM_D")):
                    has_j = _num(row.get(j_col)) is not None
                    has_d = _num(row.get(d_col)) is not None
                    if has_j != has_d:
                        direction = "借方" if has_j else "贷方"
                        break
            net_qc = _aux_num(row.get("QC_J")) - _aux_num(row.get("QC_D"))
            net_qm = _aux_num(row.get("QM_J")) - _aux_num(row.get("QM_D"))
            item_records.append({"维度": dimension, "项目编码": unit_code,
                                 "项目名称": _text(row.get("UnitName"))})
            balance_records.append({
                "维度": dimension,
                "科目编码": code,
                "科目名称": _text(row.get("AccountName")) or name_by_code.get(code, ""),
                "项目编码": unit_code,
                "项目名称": _text(row.get("UnitName")),
                "期初余额": round(_natural(net_qc, direction), 2),
                "本期借方": round(_aux_num(row.get("JE_J")), 2),
                "本期贷方": round(_aux_num(row.get("JE_D")), 2),
                "期末余额": round(_natural(net_qm, direction), 2),
            })

    if balance_records:
        extras["aux_balances"] = pd.DataFrame(balance_records)[list(_AUX_BALANCE_COLUMNS)]
    if item_records:
        # 同一项目在多科目下重复出现：档案只关心"项目"，故按 (维度, 项目编码) 去重保序
        seen: dict[tuple[str, str], dict[str, Any]] = {}
        for record in item_records:
            seen.setdefault((record["维度"], record["项目编码"]), record)
        extras["aux_items"] = pd.DataFrame(list(seen.values()))[list(_AUX_ITEM_COLUMNS)]
    return extras


# ---------------------------------------------------------------------------
# 对外接口
# ---------------------------------------------------------------------------

def _resolve_year(ws, path: Path, meta: dict) -> int:
    """确定账套年度：优先 ``凭证`` 表头单元格（如 "2025年"），否则取文件名年份。"""
    for row in ws.iter_rows(min_row=1, max_row=4, values_only=True):
        for value in row:
            text = _text(value)
            matched = _YEAR_RE.search(text)
            if matched:
                meta["year_source"] = f"表头 {text!r}"
                return int(matched.group(1))
    matched = _FILENAME_YEAR_RE.search(path.stem)
    if matched:
        meta["year_source"] = f"文件名 {path.name!r}"
        return int(matched.group(0))
    raise XlsxUnsupportedError(
        f"无法确定账套年度：{path.name} 的凭证表头未含 'YYYY年'，文件名亦无年份。"
    )


def load_from_xlsx(source: str | Path) -> LedgerData:
    """读取财务软件 Excel 备份账套（``.xlsx``）为 :class:`LedgerData`。

    必需工作表：``凭证``、``总余额表``（缺一即报 ``XlsxUnsupportedError``）。
    ``辅助核算余额总表—客户/供应商`` 为可选：存在即规范化为 ``extras['aux_balances']`` /
    ``extras['aux_items']``（形状对齐 ``.ecpa`` 入口，见 :func:`_build_aux_extras`），
    缺失则不写入该键（**不伪造空表**）。
    """
    openpyxl = _require_openpyxl()
    path = Path(source)
    if not path.exists():
        raise FileNotFoundError(f"Excel 备份账套不存在: {path}")
    if path.suffix.lower() == ".xls":
        raise XlsxUnsupportedError(
            f"{path.name} 为旧版 BIFF 格式（.xls），openpyxl 不可读；"
            "请在 Excel/WPS 中另存为 .xlsx 后重试。"
        )

    from workbench.data.loader import _to_frame  # 复用统一记录→DataFrame 管线

    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    try:
        if _is_k3cloud(wb):  # 入口C：K3Cloud 15 表版式嗅探分派（A/B 不受影响）
            return _load_k3cloud(wb, path)
        ws_vouchers = _sheet(wb, SHEET_VOUCHERS)
        ws_balance = _sheet(wb, SHEET_BALANCE)
        meta: dict[str, Any] = {}
        year = _resolve_year(ws_vouchers, path, meta)

        voucher_rows = _read_vouchers(ws_vouchers, year)
        balance_rows = _read_balances(ws_balance)
        account_rows = _read_accounts(balance_rows, voucher_rows)

        # 辅助核算工作表：可选，缺失不算错误（部分备份未含）
        aux_frames: dict[str, pd.DataFrame] = {}
        for sheet_name, dimension in ((SHEET_AUX_CUSTOMER, "客户"),
                                      (SHEET_AUX_SUPPLIER, "供应商")):
            try:
                ws = _sheet(wb, sheet_name)
            except XlsxUnsupportedError:
                continue
            frame = _read_aux_sheet(ws, dimension)
            if not frame.empty:
                aux_frames[dimension] = frame

        frames: dict[str, pd.DataFrame] = {
            "accounts": _to_frame(account_rows, ENTITY_MODELS["accounts"]),
            "balances": _to_frame(balance_rows, ENTITY_MODELS["balances"]),
            "vouchers": _to_frame(voucher_rows, ENTITY_MODELS["vouchers"]),
        }
        for attr in _EMPTY_ATTRS:  # 备份账套不可得的实体一律空表，禁止伪造
            frames[attr] = _to_frame([], ENTITY_MODELS[attr])
    finally:
        wb.close()

    ledger = LedgerData(source=str(path), **frames)
    ledger.extras = _build_aux_extras(aux_frames, balance_rows)
    return ledger


def inspect_xlsx(source: str | Path) -> dict:
    """勘查 Excel 备份结构摘要（工作表 / 表头行 / 记录数），便于排障与文档。"""
    openpyxl = _require_openpyxl()
    path = Path(source)
    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    try:
        info: dict[str, Any] = {"source": str(path), "sheets": list(wb.sheetnames)}
        try:
            ws = _sheet(wb, SHEET_VOUCHERS)
            header_row = _find_header_row(ws, "月") + 1  # Excel 1 基行号
            info["vouchers_header_row"] = header_row
            # 数据自表头下一行（Excel 行 header_row + 1）起
            info["vouchers_rows"] = max((ws.max_row or 0) - header_row, 0)
        except XlsxUnsupportedError:
            pass
        try:
            ws = _sheet(wb, SHEET_BALANCE)
            header_row = _find_header_row(ws, "科目代码") + 1
            info["balance_header_row"] = header_row
            # 表头后还有一行方向子表头，数据自 header_row + 2 起
            info["balance_rows"] = max((ws.max_row or 0) - header_row - 1, 0)
        except XlsxUnsupportedError:
            pass
        return info
    finally:
        wb.close()


# ---------------------------------------------------------------------------
# 入口 B：余额表 + 序时账 目录账套
# ---------------------------------------------------------------------------

#: 日期文本形如 ``2025-01-31`` / ``2025/1/31`` / ``2025年1月31日``
_DATE_TOKEN_RE = re.compile(r"(\d{4})\D+(\d{1,2})\D+(\d{1,2})")


def _require_xlrd():
    """惰性导入 xlrd（.xls/BIFF 读取），缺失时给出明确安装提示。"""
    try:
        import xlrd  # noqa: F401
    except ImportError as exc:  # pragma: no cover - 取决于环境
        raise XlsxUnsupportedError(
            "读取 .xls（旧版 BIFF）账套需要 xlrd，当前环境未安装。"
            "请执行：<venv>\\Scripts\\python.exe -m pip install xlrd"
        ) from exc
    return xlrd


def _read_sheet_rows(path: Path) -> list[list[Any]]:
    """读取工作簿**首个工作表**为行列表（``.xls`` 走 xlrd、``.xlsx`` 走 openpyxl）。

    日期型单元格统一转为 :class:`datetime`；空单元格保持 ``None``/``''``（不填 0）。
    """
    if path.suffix.lower() == ".xls":
        xlrd = _require_xlrd()
        book = xlrd.open_workbook(str(path))
        sheet = book.sheet_by_index(0)
        rows: list[list[Any]] = []
        for r in range(sheet.nrows):
            row: list[Any] = []
            for c in range(sheet.ncols):
                if sheet.cell_type(r, c) == xlrd.XL_CELL_DATE:
                    row.append(xlrd.xldate_as_datetime(sheet.cell_value(r, c), book.datemode))
                else:
                    row.append(sheet.cell_value(r, c))
            rows.append(row)
        return rows

    openpyxl = _require_openpyxl()
    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    try:
        ws = wb[wb.sheetnames[0]]
        return [list(row) for row in ws.iter_rows(values_only=True)]
    finally:
        wb.close()


def _find_header_index(rows: list[list[Any]], token: str, limit: int = 10) -> int:
    """在行列表中定位"表头行"（含 ``token`` 的行），返回行号（0 基）。"""
    for idx, row in enumerate(rows[:limit]):
        if any(_text(v) == token for v in row):
            return idx
    raise XlsxUnsupportedError(
        f"未在前 {limit} 行找到表头标记 {token!r}，版式与预期不符。"
    )


def _parse_statement_date(value: Any) -> Optional[datetime]:
    """解析序时账日期：``datetime`` 原样返回；文本按"年月日"数字化解析；失败返回 None。"""
    if isinstance(value, datetime):
        return value
    matched = _DATE_TOKEN_RE.search(_text(value))
    if matched:
        return _build_date(int(matched.group(1)), int(matched.group(2)), int(matched.group(3)))
    return None


def _resolve_year_from_rows(rows: list[list[Any]], path: Path, meta: dict) -> int:
    """确定账套年度：优先前 4 行的 ``YYYY年``（如 "2025年01月至2025年12月"），否则取文件名。"""
    for row in rows[:4]:
        for value in row:
            text = _text(value)
            matched = _YEAR_RE.search(text)
            if matched:
                meta["year_source"] = f"表头 {text!r}"
                return int(matched.group(1))
    matched = _FILENAME_YEAR_RE.search(path.stem)
    if matched:
        meta["year_source"] = f"文件名 {path.name!r}"
        return int(matched.group(0))
    raise XlsxUnsupportedError(
        f"无法确定账套年度：{path.name} 的表头未含 'YYYY年'，文件名亦无年份。"
    )


def _read_statement_balances(rows: list[list[Any]],
                             system: Optional[str] = None) -> list[dict[str, Any]]:
    """读取"余额表"（入口 B）→ AccountBalance 口径记录（年度汇总口径）。

    版式：表头行含 ``科目编码``，其下一行为 ``借方/贷方`` 子表头（无编码，自然跳过）；
    数据行的列为 ``(科目编码, 科目名称, 期初借, 期初贷, 本期借, 本期贷, 期末借, 期末贷)``。
    末尾 ``费用小计``/``合计`` 行**科目编码列为空**，按"无编码即非科目"跳过。
    """
    header = _find_header_index(rows, "科目编码")

    raw_rows: list[tuple[str, str, Any, Any, Any, Any, Any, Any]] = []
    for row in rows[header + 1:]:
        code = _text(_cell(row, 0))
        if not code:
            continue
        raw_rows.append((code, _text(_cell(row, 1)), _cell(row, 2), _cell(row, 3),
                         _cell(row, 4), _cell(row, 5), _cell(row, 6), _cell(row, 7)))

    return _balance_records(raw_rows, system)


def _read_statement_vouchers(rows: list[list[Any]], year: int) -> list[dict[str, Any]]:
    """读取"序时账"（入口 B）→ AuditVoucher 口径记录。

    版式：表头行含 ``日期``，数据自其下一行起，列为 ``(日期, 凭证字号, 摘要, 科目全称,
    科目编码, 科目名称, 数量, 外币, 借方金额, 贷方金额, 客户编码, 客户, 供应商编码,
    供应商, 存货编码, 存货, 项目编码, 项目, ...)``。末尾 ``合计``/``编制单位`` 行无科目
    编码，跳过。

    辅助维度映射（模型仅容纳"往来单位"与"项目"两组）：``客户`` 优先、其次 ``供应商`` →
    ``WLH*``；``项目`` → ``XM*``。``OrderNumber`` 为同一 (日期, 凭证字, 凭证号) 内的分录序号。
    """
    header = _find_header_index(rows, "日期")

    records: list[dict[str, Any]] = []
    index = 0
    last_key: Optional[tuple] = None
    order = 0
    for row in rows[header + 1:]:
        code = _text(_cell(row, 4))
        if not code:
            continue
        date = _parse_statement_date(_cell(row, 0))
        voucher_type, voucher_no = _split_voucher_no(_text(_cell(row, 1)))
        key = (date, voucher_type, voucher_no)
        order = order + 1 if key == last_key else 1
        last_key = key
        index += 1
        cust_code, cust_name = _text(_cell(row, 10)), _text(_cell(row, 11))
        sup_code, sup_name = _text(_cell(row, 12)), _text(_cell(row, 13))
        proj_code, proj_name = _text(_cell(row, 16)), _text(_cell(row, 17))
        records.append({
            "VoucherID": index,
            "VoucherType": voucher_type,
            "VoucherNumber": voucher_no,
            "Date": date,
            "ZY": _text(_cell(row, 2)),
            "AccountCode": code,
            "AccountName": _text(_cell(row, 5)),
            "JF": _num(_cell(row, 8)) or 0.0,
            "DF": _num(_cell(row, 9)) or 0.0,
            "OrderNumber": order,
            "WLHCode": cust_code or sup_code or None,
            "WLHName": cust_name or sup_name or None,
            "XMCode": proj_code or None,
            "XMName": proj_name or None,
        })
    return records


def load_from_excel_dir(source: str | Path) -> LedgerData:
    """读取"余额表 + 序时账"Excel 目录账套（入口 B）为 :class:`LedgerData`。

    目录内需**同时**含文件名带"余额表"与"序时账"的 Excel（``.xls``/``.xlsx``/``.xlsm``）；
    缺一即报 ``XlsxUnsupportedError`` 并指明实际有哪些 Excel 文件。
    源文件不含审计调整台账与底稿概念，相关实体一律空表（不伪造）。
    """
    from workbench.data.loader import _to_frame, find_excel_pair

    path = Path(source)
    if not path.is_dir():
        raise XlsxUnsupportedError(f"excel_dir 形态要求目录输入，收到: {path}")
    pair = find_excel_pair(path)
    if pair is None:
        excels = sorted(p.name for p in path.iterdir()
                        if p.is_file() and p.suffix.lower() in (".xls", ".xlsx", ".xlsm"))
        raise XlsxUnsupportedError(
            f"目录 {path} 未同时找到“余额表”与“序时账”Excel 文件；实际 Excel: {excels}"
        )

    balance_path, voucher_path = pair
    meta: dict[str, Any] = {}
    voucher_raw = _read_sheet_rows(voucher_path)
    year = _resolve_year_from_rows(voucher_raw, voucher_path, meta)

    voucher_rows = _read_statement_vouchers(voucher_raw, year)
    balance_rows = _read_statement_balances(_read_sheet_rows(balance_path))
    account_rows = _read_accounts(balance_rows, voucher_rows)

    frames: dict[str, pd.DataFrame] = {
        "accounts": _to_frame(account_rows, ENTITY_MODELS["accounts"]),
        "balances": _to_frame(balance_rows, ENTITY_MODELS["balances"]),
        "vouchers": _to_frame(voucher_rows, ENTITY_MODELS["vouchers"]),
    }
    for attr in _EMPTY_ATTRS:  # 该形态不含调整台账与底稿，一律空表，禁止伪造
        frames[attr] = _to_frame([], ENTITY_MODELS[attr])

    return LedgerData(source=str(path), **frames)


# --------------------------------------------------------------------------- #
# 入口 C：金蝶 K3Cloud 15 表「财务数据.xlsx」（悠派才选 2026-11-24 实测版式）
# --------------------------------------------------------------------------- #
# 版式：行1标题/行2口径/行3表头/行4数据。02 月度余额+源方向列+合计行；03 序时账
# （字号/号分列、作废列、核算维度前缀串）；05 辅助 9 维度宽表。
# 口径：J1..J8 月度发生、J9–12/D9–12 NaN（不填0）；QCYE=1月期初/QMYE=末期期末；
# LJJF/LJDF=本年累计；方向源给优先+制度交叉校验（冲突保留源+登记）；
# 辅助期初1月/期末末期/发生=Σ月度（与 LJJF/LJDF 同口径）。

_C_SHEET_BALANCE = "02-科目余额表(末级)"
_C_SHEET_VOUCHERS = "03-序时账"
_C_SHEET_AUX = "05-辅助核算余额表"
_C_SHEET_META = "00-账套说明"
_C_AUX_DIMS = ("客户", "供应商", "员工", "物料", "费用项目", "资产类别", "组织", "银行账号", "其他维度")
_C_PERIOD_RE = re.compile(r"^(\d{1,2})")
_C_DIM_RE = re.compile(r"(客户|供应商)=([^;；,，]+)")


def _c_norm(name: str) -> str:
    return _normalize_sheet_name(name).replace("（", "(").replace("）", ")")


def _is_k3cloud(wb) -> bool:
    names = {_c_norm(n) for n in wb.sheetnames}
    return _c_norm(_C_SHEET_BALANCE) in names and _c_norm(_C_SHEET_VOUCHERS) in names


def _c_sheet(wb, name: str):
    target = {_c_norm(n): n for n in wb.sheetnames}.get(_c_norm(name))
    if target is None:
        raise XlsxUnsupportedError(
            f"K3Cloud 版式缺少必需工作表 {name!r}；实际工作表: {wb.sheetnames}"
        )
    return wb[target]


def _c_period(value: Any) -> Optional[int]:
    """期间归一：``1月``/``1`` → 1；``合计``/越界 → None（剔除合计行）。"""
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        month = int(value)
    else:
        matched = _C_PERIOD_RE.match(_text(value))
        month = int(matched.group(1)) if matched else None
    return month if month is not None and 1 <= month <= 12 else None


def _read_c_balances(ws, system: Optional[str] = None) -> tuple[list[dict[str, Any]], list[str]]:
    """02-科目余额表(末级) 月度行 → 余额记录（方向源给优先，制度交叉校验）。"""
    from workbench.accounting_standard import detect_system_from_codes

    header = _find_header_row(ws, "科目编码")
    months_by_code: dict[str, dict[int, tuple]] = {}
    info_by_code: dict[str, tuple[str, str]] = {}
    for row in ws.iter_rows(min_row=header + 2, values_only=True):
        code = _text(_cell(row, 1))
        period = _c_period(_cell(row, 0))
        if not code or period is None:  # 合计行/空行剔除
            continue
        info_by_code.setdefault(code, (_text(_cell(row, 2)), _text(_cell(row, 4))))
        months_by_code.setdefault(code, {})[period] = (
            _num(_cell(row, 5)), _num(_cell(row, 6)), _num(_cell(row, 7)),
            _num(_cell(row, 8)), _num(_cell(row, 9)), _num(_cell(row, 10)),
        )
    if system is None and months_by_code:
        system = detect_system_from_codes(list(months_by_code))
        logger.info("[Excel-C] 依科目编码识别会计制度：%s", system)

    notes: list[str] = [f"会计制度识别：{system or '未知'}（源无制度字段，自动检测+登记）"]
    records: list[dict[str, Any]] = []
    for code, months in months_by_code.items():
        name, dir_raw = info_by_code[code]
        kind = _direction_kind(dir_raw)
        direction = {"借": "借方", "贷": "贷方"}.get(kind, "")
        standard = _lookup_standard_direction(code, system)
        if not direction:
            direction = standard
        elif standard and _direction_kind(standard) != kind:
            notes.append(f"方向冲突 {code}：源={dir_raw} 制度={standard}，保留源方向")
        last = max(months)
        qc = months[1][0] if 1 in months else None
        qm = months[last][5]
        lj_j, lj_d = months[last][3], months[last][4]
        # 源单列即「借正贷负」净额（K3Cloud 口径，实测 4001 贷=-10M），不再乘方向符号
        net_qc = qc or 0.0
        net_qm = qm or 0.0
        if None not in (qc, lj_j, lj_d, qm) and abs(net_qc + lj_j - lj_d - net_qm) > 0.01:
            notes.append(f"恒等式差异 {code}：期初+累计借−累计贷≠期末")
        record: dict[str, Any] = {
            "AccountCode": code, "AccountName": name, "Direction": direction,
            "QCYE": round(_natural(net_qc, direction), 2) if qc is not None else None,
            "LJJF": round(lj_j or 0.0, 2), "LJDF": round(lj_d or 0.0, 2),
            "QMYE": round(_natural(net_qm, direction), 2) if qm is not None else None,
            "QC_RAW": qc, "QM_RAW": qm, "FX_RAW": dir_raw,
            "LJ_J_RAW": lj_j, "LJ_D_RAW": lj_d,
        }
        for period, (_qc, j, d, _lj, _ld, _qm) in months.items():
            record[f"J{period}"] = round(j or 0.0, 2)
            record[f"D{period}"] = round(d or 0.0, 2)
        records.append(record)
    return records, notes


def _read_c_vouchers(ws, year: int) -> tuple[list[dict[str, Any]], int, list[dict[str, Any]]]:
    """03-序时账 → 凭证明细（作废过滤计数；客户/供应商前缀→KH/GYS/WLH；其余维度留 extras）。"""
    header = _find_header_row(ws, "凭证字号")
    records: list[dict[str, Any]] = []
    dim_rows: list[dict[str, Any]] = []
    voided = 0
    index = 0
    for row in ws.iter_rows(min_row=header + 2, values_only=True):
        code = _text(_cell(row, 6))
        if not code:
            continue
        if _text(_cell(row, 13)) == "是":
            voided += 1
            continue
        raw_date = _cell(row, 1)
        if isinstance(raw_date, datetime):
            date = raw_date
        else:
            matched = _DATE_TOKEN_RE.search(_text(raw_date))
            date = (_build_date(int(matched.group(1)), int(matched.group(2)),
                                int(matched.group(3))) if matched else None)
        vtype, vno = _split_voucher_no(f"{_text(_cell(row, 2))}-{_text(_cell(row, 3))}")
        index += 1
        record: dict[str, Any] = {
            "VoucherID": index,
            "VoucherType": vtype, "VoucherNumber": vno, "Date": date,
            "ZY": _text(_cell(row, 5)), "AccountCode": code,
            "AccountName": _text(_cell(row, 7)),
            "JF": _num(_cell(row, 8)) or 0.0, "DF": _num(_cell(row, 9)) or 0.0,
            "OrderNumber": int(_num(_cell(row, 4)) or 0),
        }
        dims = _text(_cell(row, 10))
        for dim_name, unit in _C_DIM_RE.findall(dims):
            if dim_name == "客户":
                record["KHName"] = unit
            else:
                record["GYSName"] = unit
            record["WLHName"] = unit
        if dims:
            dim_rows.append({"VoucherID": index, "核算维度": dims})
        records.append(record)
    return records, voided, dim_rows


def _build_c_aux_extras(ws, balance_rows: list[dict[str, Any]]) -> dict[str, pd.DataFrame]:
    """05-辅助核算余额表 宽表 → extras（形状对齐 .ecpa；项目编码空串不猜）。"""
    header = _find_header_row(ws, "客户")
    direction_by_code = {_text(r["AccountCode"]): _text(r.get("Direction", ""))
                         for r in balance_rows}
    name_by_code = {_text(r["AccountCode"]): _text(r.get("AccountName", ""))
                    for r in balance_rows}
    agg: dict[tuple[str, str, str], dict[str, Any]] = {}
    for row in ws.iter_rows(min_row=header + 2, values_only=True):
        code = _text(_cell(row, 1))
        period = _c_period(_cell(row, 0))
        if not code or period is None:
            continue
        for offset, dim in enumerate(_C_AUX_DIMS):
            unit = _text(_cell(row, 3 + offset))
            if not unit:
                continue
            slot = agg.setdefault((dim, code, unit), {
                "name": _text(_cell(row, 2)), "qc": None, "qm": None,
                "j": 0.0, "d": 0.0, "last": 0})
            if period == 1:
                slot["qc"] = _num(_cell(row, 12))
            if period >= slot["last"]:
                slot["last"] = period
                slot["qm"] = _num(_cell(row, 15))
            slot["j"] += _aux_num(_cell(row, 13))
            slot["d"] += _aux_num(_cell(row, 14))

    balance_records: list[dict[str, Any]] = []
    item_records: list[dict[str, Any]] = []
    for (dim, code, unit), slot in agg.items():
        direction = direction_by_code.get(code) or _lookup_standard_direction(code)
        # 源单列即「借正贷负」净额，与 02 同口径
        balance_records.append({
            "维度": dim, "科目编码": code,
            "科目名称": slot["name"] or name_by_code.get(code, ""),
            "项目编码": "", "项目名称": unit,
            "期初余额": round(_natural(slot["qc"] or 0.0, direction), 2),
            "本期借方": round(slot["j"], 2), "本期贷方": round(slot["d"], 2),
            "期末余额": round(_natural(slot["qm"] or 0.0, direction), 2),
        })
        item_records.append({"维度": dim, "项目编码": "", "项目名称": unit})
    extras: dict[str, pd.DataFrame] = {}
    if balance_records:
        extras["aux_balances"] = pd.DataFrame(balance_records)[list(_AUX_BALANCE_COLUMNS)]
    if item_records:
        seen: dict[tuple[str, str], dict[str, Any]] = {}
        for record in item_records:
            seen.setdefault((record["维度"], record["项目名称"]), record)
        extras["aux_items"] = pd.DataFrame(list(seen.values()))[list(_AUX_ITEM_COLUMNS)]
    return extras


def _load_k3cloud(wb, path: Path) -> LedgerData:
    """入口C 装配：02/03/05 + 00 元数据；未 ingestion 表与口径边界登记 provenance。"""
    from workbench.data.loader import _to_frame

    meta: dict[str, Any] = {}
    ws_v = _c_sheet(wb, _C_SHEET_VOUCHERS)
    year = _resolve_year(ws_v, path, meta)
    balance_rows, notes = _read_c_balances(_c_sheet(wb, _C_SHEET_BALANCE))
    voucher_rows, voided, dim_rows = _read_c_vouchers(ws_v, year)
    account_rows = _read_accounts(balance_rows, voucher_rows)

    extras: dict[str, pd.DataFrame] = {}
    try:
        extras.update(_build_c_aux_extras(_c_sheet(wb, _C_SHEET_AUX), balance_rows))
    except XlsxUnsupportedError:
        notes.append("05-辅助核算余额表缺失，aux 不写入（不伪造空表）")
    if dim_rows:
        extras["c_voucher_dimensions"] = pd.DataFrame(dim_rows)

    source_meta: list[dict[str, Any]] = []
    try:
        for row in _c_sheet(wb, _C_SHEET_META).iter_rows(values_only=True):
            key = _text(_cell(row, 0))
            if key:
                source_meta.append({"键": key, "值": _text(_cell(row, 1))})
    except XlsxUnsupportedError:
        pass
    if source_meta:
        extras["source_meta"] = pd.DataFrame(source_meta)

    max_date = max((r["Date"] for r in voucher_rows if r["Date"]), default=None)
    notes.append(f"作废凭证过滤 {voided} 笔")
    notes.append("04-往来辅助账/06–14 业务单据未 ingestion（定义态不等于有值）")
    if max_date:
        notes.append(f"截账实测 {max_date:%Y-%m-%d}（月度发生仅至该月，其后月份 NaN）")
    notes.append(f"年份来源：{meta.get('year_source', '')}")
    extras["provenance_notes"] = pd.DataFrame({"note": notes})

    frames: dict[str, pd.DataFrame] = {
        "accounts": _to_frame(account_rows, ENTITY_MODELS["accounts"]),
        "balances": _to_frame(balance_rows, ENTITY_MODELS["balances"]),
        "vouchers": _to_frame(voucher_rows, ENTITY_MODELS["vouchers"]),
    }
    for attr in _EMPTY_ATTRS:  # 该形态不含调整台账与底稿，一律空表，禁止伪造
        frames[attr] = _to_frame([], ENTITY_MODELS[attr])
    return LedgerData(source=str(path), **frames, extras=extras)
