# -*- coding: utf-8 -*-
"""GB/T 24589 国标 XML 接口账解析器（B 阶段）。

读取"审计署 2010 版会计软件数据接口标准（SOE，GB/T 24589.1-2010）"的 XML
接口账（典型形态：一个接口账目录含 ``公共档案.xml`` + ``总账.xml``），映射为
:class:`~workbench.data.models.LedgerData`。

数据源形态
----------
* 接口账目录：合并 ``公共档案.xml``（电子账簿元信息 / 会计期间 / 基础档案）与
  ``总账.xml``（会计科目 / 科目余额 / 记账凭证）。
* 单个 ``.xml`` 文件：直接解析该文件所含元素（若文件名含"公共档案"则仅提供
  元信息，实体表为空）。

实测结构（总账.xml，已用 ``iterparse`` 勘查确认，非按标准名猜测）
----------------------------------------------------------------
* ``会计科目``  ← 科目表：``科目编号`` / ``科目名称`` / ``科目级次`` / ``科目类型`` / ``余额方向``
* ``记账凭证``  ← 凭证明细，**每个元素即一条分录行**（凭证头字段与分录字段被
  厂商拍平在同一元素内），字段含：``记账凭证日期`` / ``会计年度`` / ``会计期间号`` /
  ``记账凭证类型编号`` / ``记账凭证编号`` / ``记账凭证行号`` / ``记账凭证摘要`` /
  ``科目编号`` / ``辅助项1..34编号`` / ``借方本币金额`` / ``贷方本币金额`` /
  ``借方原币金额`` / ``贷方原币金额`` / ``借方数量`` / ``贷方数量`` / ``汇率`` /
  ``单价`` / ``制单人`` / ``审核人`` / ``记账人`` / ``记账标志`` / ``作废标志`` 等
* ``科目余额及发生额`` ← 科目余额表：按 科目 × 会计期间 记录 ``期初本币余额`` /
  ``期初余额方向`` / ``借方本币金额`` / ``贷方本币金额`` / ``期末本币余额`` /
  ``期末余额方向``。**启用辅助核算的科目每期存在多行**（每行自带借贷方向）
* ``科目辅助核算`` ← 科目辅助核算配置（``辅助项编号`` → ``对应档案``）
* ``报表项数据`` / ``报表集`` ← 报表行标签与单一数值（详见下方 trial_balance 说明）

映射到 LedgerData（贴合源数据，**不做臆造**）
--------------------------------------------
* ``accounts``       ← ``会计科目``（AccountCode/AccountName/Direction + 级次/类型等附加列）
* ``vouchers``       ← ``记账凭证``（一行一条分录拍平；借贷本币金额 → JF/DF；日期 → Date；
  科目 → AccountCode/AccountName；辅助核算 → WLHCode/WLHName、XMCode/XMName，
  原始 ``辅助项1..34编号`` 及全部字段同时保留为附加列）
* ``balances``       ← ``科目余额及发生额``（按 科目×会计期间 聚合为 AccountBalance 口径：
  QCYE/LJJF/LJDF/QMYE 与 J1..J12/D1..D12 各月借贷发生额）。
  ``QCYE``/``QMYE`` 为**自然方向正值**（详见 :func:`_balance_records`）：
  余额列按**每行自带方向**（``借``=正/``贷``=负/``平``=0）取符号汇总出"借正贷负净额"，
  再按**科目表配置方向**（``会计科目.余额方向``）归一为自然方向正值，与
  ``ecpa_adapter`` 及华泰参照统一。``Direction`` 亦取科目表方向，不取余额行末行方向。
* ``trial_balance``  ← **空表**。源文件 ``报表项数据`` 元素为"报表行标签 + 单一数值"
  （如"流动资产：期末余额"、"费用本年累计合计数"），含"本年累计/本月/限定性"等
  非期初期末语义，无法无歧义映射到 TrialBalance 的**审定口径**（QC/QM/Direction/
  调整列），按"不可得实体一律空表"处理。
* ``adjustments`` / ``workpapers`` / ``workpaper_data_names`` / ``workpaper_data``
  ← **空表**：接口账不含审计调整台账与底稿概念。

实现要点
--------
* 命名空间：统一剥离 ``{ns}`` 前缀取局部名，兼容带/不带前缀两种写法。
* 流式解析：``xml.etree.ElementTree.iterparse`` 逐记录读毕即 ``elem.clear()``，
  避免 11MB 文档整棵驻留内存。
* 依赖：仅标准库 + 复用既有 ``loader._to_frame`` / ``models.ENTITY_MODELS``，
  不新增第三方依赖。
"""

from __future__ import annotations

import json
import xml.etree.ElementTree as ET
from collections import Counter
from pathlib import Path
from typing import Any, Optional

import pandas as pd

from workbench.data import loader as _loader
from workbench.data.models import ENTITY_MODELS, LedgerData

# ---------------------------------------------------------------------------
# 元素局部名常量（实测确认）
# ---------------------------------------------------------------------------

_ROOT_PUBLIC = "公共档案"
_E_ACCOUNT = "会计科目"
_E_VOUCHER = "记账凭证"
_E_BALANCE = "科目余额及发生额"
_E_AUX = "科目辅助核算"

#: 总账.xml 中作为"记录"逐条消费的元素（每条处理完即释放其子树）
_LEGER_TARGETS = frozenset({_E_ACCOUNT, _E_VOUCHER, _E_BALANCE, _E_AUX})

#: 公共档案.xml 的目录类元素
_ARCHIVE_ELEMENTS = frozenset(
    {"供应商档案", "客户档案", "项目档案", "员工档案", "部门档案", "存货档案"}
)

#: 辅助核算"对应档案"类型 → 公共档案中的档案元素名
_ARCHIVE_BY_TYPE = {
    "供应商": "供应商档案",
    "客户": "客户档案",
    "项目": "项目档案",
    "员工": "员工档案",
    "部门": "部门档案",
}

#: 凭证辅助核算槽位数（实测 ``辅助项1..34编号``）
_AUX_SLOTS = tuple(range(1, 35))

#: 接口账中无对应概念的实体（保持空表）
_EMPTY_ATTRS = (
    "trial_balance",
    "adjustments",
    "workpapers",
    "workpaper_data_names",
    "workpaper_data",
)


# ---------------------------------------------------------------------------
# 基础工具
# ---------------------------------------------------------------------------

def _local(tag: str) -> str:
    """剥离命名空间前缀，返回元素局部名（兼容 ``{ns}tag`` 与无前缀写法）。"""
    return tag.rsplit("}", 1)[-1]


def _text(elem: ET.Element) -> str:
    return (elem.text or "").strip()


def _num(value: Any) -> float:
    """安全转 float：空串/None/非法值一律为 0.0（接口账金额字段常为空）。"""
    if value is None:
        return 0.0
    text = str(value).strip()
    if not text:
        return 0.0
    try:
        return float(text)
    except ValueError:
        return 0.0


def _int(value: Any) -> int:
    """安全转 int：空串/非法值返回 0。"""
    text = str(value).strip() if value is not None else ""
    if not text:
        return 0
    try:
        return int(text)
    except ValueError:
        try:
            return int(float(text))
        except ValueError:
            return 0


def _row_sign(direction: Any) -> float:
    """余额行的方向 → 符号：``借``=+1.0、``贷``=-1.0、``平``/空/未知=0.0。

    国标 ``科目余额及发生额`` 对**启用辅助核算的科目**每期存在**多行**，每行为**绝对值**
    余额并自带 ``期末余额方向``/``期初余额方向``；聚合时必须按各行方向取符号后再汇总，
    方能得到"借正贷负净额"。本样本实测：``平``/空方向行的余额恒为 0（无非零行），故按
    0 处理不丢数据（另见 ``_tmp`` 勘查结论与 :func:`_balance_records` docstring）。
    """
    text = str(direction or "").strip()
    if "借" in text:
        return 1.0
    if "贷" in text:
        return -1.0
    return 0.0


def _to_natural(net: float, direction: Any) -> float:
    """把"借正贷负净额"按**科目配置方向**归一为"自然方向正值"。

    - 配置方向为 ``借``：净额即取值（借→正）
    - 配置方向为 ``贷``：净额取反（贷→正）
    - 方向缺失/无法识别：退回带符号净额（**不擅自翻转**，避免伪造方向）

    与 ``ecpa_adapter._balance``、华泰参照及 ``LedgerView`` 的投影契约统一：借方科目取
    正、贷方科目取负由 ``LedgerView`` 依 ``Direction`` 投影完成。
    """
    text = str(direction or "").strip()
    if "贷" in text:
        return -net
    return net


def _children_map(elem: ET.Element) -> dict[str, str]:
    """元素直接子节点 → {局部名: 文本}。"""
    return {_local(child.tag): _text(child) for child in elem}


def _resolve_files(source: str | Path) -> tuple[Optional[Path], Optional[Path]]:
    """解析输入路径，返回 ``(公共档案路径, 总账路径)``（缺一为 None）。

    * 目录：取文件名含"公共档案"的 xml 作公共档案，含"总账"的 xml 作数据文件；
      若无可识别的"总账"，退化为目录内其余任一 xml。
    * 单个文件：若文件名含"公共档案"则仅作公共档案，否则作数据文件。
    """
    path = Path(source)
    if path.is_dir():
        xmls = sorted(p for p in path.glob("*.xml") if p.is_file())
        public = next((p for p in xmls if "公共档案" in p.name), None)
        ledger = next((p for p in xmls if "总账" in p.name and p is not public), None)
        if ledger is None and public is not None:
            others = [p for p in xmls if p is not public]
            ledger = others[0] if others else None
        return public, ledger
    if not path.exists():
        raise FileNotFoundError(f"接口账路径不存在: {path}")
    if "公共档案" in path.name:
        return path, None
    return None, path


# ---------------------------------------------------------------------------
# 公共档案.xml：元信息 + 基础档案
# ---------------------------------------------------------------------------

def _read_public_archive(path: Path) -> tuple[dict, list[dict], dict[str, dict[str, str]], list[dict]]:
    """读取公共档案，返回 ``(电子账簿元信息, 会计期间列表, 档案字典, 记账凭证类型列表)``。

    ``档案字典`` 形如 ``{"供应商档案": {编码: 名称}, ...}``。
    """
    meta: dict[str, str] = {}
    periods: list[dict] = []
    archives: dict[str, dict[str, str]] = {}
    voucher_types: list[dict] = []
    for _, elem in ET.iterparse(path, events=("end",)):
        name = _local(elem.tag)
        if name == "电子账簿":
            meta = _children_map(elem)
            elem.clear()
        elif name == "会计期间":
            periods.append(_children_map(elem))
            elem.clear()
        elif name in _ARCHIVE_ELEMENTS:
            record = _children_map(elem)
            code = next((v for k, v in record.items() if k.endswith("编码")), "")
            label = next(
                (v for k, v in record.items() if k.endswith("名称") or k.endswith("姓名")),
                "",
            )
            if code:
                archives.setdefault(name, {})[code] = label
            elem.clear()
        elif name == "记账凭证类型":
            voucher_types.append(_children_map(elem))
            elem.clear()
    return meta, periods, archives, voucher_types


# ---------------------------------------------------------------------------
# 总账.xml：科目 / 凭证 / 余额（流式）
# ---------------------------------------------------------------------------

def _voucher_record(index: int, raw: dict[str, str]) -> dict[str, Any]:
    """一条 ``记账凭证`` 分录行 → AuditVoucher 口径记录（模型字段 + 原始字段附加列）。"""
    record: dict[str, Any] = {
        "VoucherID": index,
        "VoucherType": raw.get("记账凭证类型编号", ""),  # 接口账以"类型编号"作凭证字
        "VoucherNumber": raw.get("记账凭证编号", ""),
        "Date": raw.get("记账凭证日期", ""),  # 交给 loader._to_frame 解析
        "ZY": raw.get("记账凭证摘要", ""),
        "AccountCode": raw.get("科目编号", ""),
        "AccountName": "",  # 后处理按科目表回填
        "JF": _num(raw.get("借方本币金额")),
        "DF": _num(raw.get("贷方本币金额")),
        "OrderNumber": _int(raw.get("记账凭证行号")),
        "WLHCode": None,
        "WLHName": None,
        "XMCode": None,
        "XMName": None,
    }
    for key, value in raw.items():  # 原始字段（含辅助项、原币、汇率、制单/审核人等）作附加列
        record.setdefault(key, value)
    return record


def _resolve_aux(record: dict[str, Any], aux_config: dict[str, dict[int, str]],
                 archives: dict[str, dict[str, str]]) -> None:
    """按科目辅助核算配置回填往来单位（WLH）与项目（XM）编码/名称。

    仅对该科目在 ``科目辅助核算`` 中显式配置的槽位做解析（数据驱动，不臆测槽位语义）；
    未配置或档案缺失时保持空值，原始 ``辅助项N编号`` 已在附加列中保留。
    """
    config = aux_config.get(record.get("AccountCode", ""))
    if not config:
        return
    for slot, archive_type in config.items():
        code = record.get(f"辅助项{slot}编号", "")
        if not code:
            continue
        archive_elem = _ARCHIVE_BY_TYPE.get(archive_type, "")
        name = archives.get(archive_elem, {}).get(code, "")
        if "项目" in archive_type:
            record["XMCode"] = record["XMCode"] or code
            record["XMName"] = record["XMName"] or name
        elif "供应商" in archive_type or "客户" in archive_type:
            record["WLHCode"] = record["WLHCode"] or code
            record["WLHName"] = record["WLHName"] or name


def _parse_ledger(path: Path) -> tuple[dict[str, dict], dict[str, dict[int, str]], dict, list[dict]]:
    """流式解析总账.xml，返回 ``(科目, 辅助核算配置, 余额聚合, 凭证记录)``。"""
    accounts: dict[str, dict] = {}
    aux_config: dict[str, dict[int, str]] = {}
    balance_agg: dict[str, dict[int, dict[str, Any]]] = {}
    vouchers: list[dict] = []
    index = 0
    for _, elem in ET.iterparse(path, events=("end",)):
        name = _local(elem.tag)
        if name not in _LEGER_TARGETS:
            continue
        raw = _children_map(elem)
        if name == _E_ACCOUNT:
            accounts[raw.get("科目编号", "")] = raw
        elif name == _E_AUX:
            account_code = raw.get("科目编号", "")
            slot = _int(raw.get("辅助项编号"))
            if account_code and slot:
                aux_config.setdefault(account_code, {})[slot] = (
                    raw.get("对应档案", "") or raw.get("辅助项名称", "")
                )
        elif name == _E_BALANCE:
            account_code = raw.get("科目编号", "")
            period = _int(raw.get("会计期间号"))
            agg = balance_agg.setdefault(account_code, {}).setdefault(
                period, {"qcye": 0.0, "jf": 0.0, "df": 0.0, "qmye": 0.0}
            )
            # 余额列（期初/期末）：按**该行自带方向**取符号后累加，得"借正贷负净额"。
            # 科目启用辅助核算时同 (科目, 期间) 有多行、每行方向各异，必须逐行取符号，
            # 否则会把贷方行当成借方行直接相加（历史缺陷）。
            # 发生额列（借方/贷方本币金额）：无方向问题，按原义直接累加。
            agg["qcye"] += _row_sign(raw.get("期初余额方向")) * _num(raw.get("期初本币余额"))
            agg["jf"] += _num(raw.get("借方本币金额"))
            agg["df"] += _num(raw.get("贷方本币金额"))
            agg["qmye"] += _row_sign(raw.get("期末余额方向")) * _num(raw.get("期末本币余额"))
        elif name == _E_VOUCHER:
            index += 1
            vouchers.append(_voucher_record(index, raw))
        elem.clear()  # 及时释放已消费元素的子树
    return accounts, aux_config, balance_agg, vouchers


def _account_records(accounts: dict[str, dict]) -> list[dict]:
    """科目表 → AccountCode 口径记录（原始字段作附加列）。"""
    records: list[dict] = []
    for raw in accounts.values():
        record: dict[str, Any] = {
            "AccountCode": raw.get("科目编号", ""),
            "AccountName": raw.get("科目名称", ""),
            "Direction": raw.get("余额方向", ""),
        }
        for key, value in raw.items():
            record.setdefault(key, value)
        records.append(record)
    return records


def _balance_records(balance_agg: dict, account_names: dict[str, str],
                     account_dirs: dict[str, str]) -> list[dict]:
    """余额聚合 → AccountBalance 口径记录（期初/期末/累计借贷 + J1..J12/D1..D12）。

    聚合口径
    --------
    * ``QCYE``/``QMYE``：聚合值已是"借正贷负净额"（见 :func:`_parse_ledger` 的逐行
      取符号），再按**科目表配置方向**（``account_dirs``，即 ``会计科目.余额方向``）
      经 :func:`_to_natural` 归一为**自然方向正值**——与 ``ecpa_adapter._balance``、
      华泰参照统一，满足 ``LedgerView`` 的投影契约（借→``JFYE``、贷→``DFYE``）。
    * ``Direction``：取自**科目表配置方向**，**不取**余额行的末行方向（历史缺陷：
      末行方向被辅助核算明细行的方向污染，如 ``平``/``贷``）。
    * ``LJJF``/``LJDF`` 与 ``J1..J12``/``D1..D12``：发生额**原义累加**（发生额无方向问题；
      实测 XML 与 .ecpa 两入口逐科目一致，故无需按行取符号）。

    期初方向字段
    ------------
    源表同时提供 ``期初余额方向``（实测存在），故期初与期末同样逐行取符号，
    无需退化为"末行方向"或"绝对值相加"。
    """
    records: list[dict] = []
    for account_code, periods in balance_agg.items():
        if not periods:
            continue
        ordered = sorted(periods)
        last = periods[ordered[-1]]
        direction = account_dirs.get(account_code, "")
        record: dict[str, Any] = {
            "AccountCode": account_code,
            "AccountName": account_names.get(account_code, ""),
            "Direction": direction,
            "QCYE": round(_to_natural(periods[ordered[0]]["qcye"], direction), 2),
            "QMYE": round(_to_natural(last["qmye"], direction), 2),
            "LJJF": round(sum(periods[p]["jf"] for p in ordered), 2),
            "LJDF": round(sum(periods[p]["df"] for p in ordered), 2),
        }
        for month in range(1, 13):
            bucket = periods.get(month)
            record[f"J{month}"] = round(bucket["jf"], 2) if bucket else 0.0
            record[f"D{month}"] = round(bucket["df"], 2) if bucket else 0.0
        records.append(record)
    return records


# ---------------------------------------------------------------------------
# 对外接口
# ---------------------------------------------------------------------------

def load_from_gbxml(source: str | Path) -> LedgerData:
    """加载 GB/T 24589 国标 XML 接口账为 :class:`LedgerData`。

    ``source`` 可为接口账目录或单个 ``.xml`` 文件。映射与空表约定见模块 docstring。
    ``LedgerData.source`` 记录输入路径原值。
    """
    public_path, ledger_path = _resolve_files(source)

    meta: dict[str, str] = {}
    archives: dict[str, dict[str, str]] = {}
    if public_path is not None:
        meta, _periods, archives, _vtypes = _read_public_archive(public_path)

    accounts: dict[str, dict] = {}
    aux_config: dict[str, dict[int, str]] = {}
    balance_agg: dict = {}
    vouchers: list[dict] = []
    if ledger_path is not None:
        accounts, aux_config, balance_agg, vouchers = _parse_ledger(ledger_path)

    account_names = {code: raw.get("科目名称", "") for code, raw in accounts.items()}
    account_dirs = {code: raw.get("余额方向", "") for code, raw in accounts.items()}
    for record in vouchers:
        record["AccountName"] = account_names.get(record.get("AccountCode", ""), "")
        _resolve_aux(record, aux_config, archives)

    frames: dict[str, pd.DataFrame] = {
        "accounts": _loader._to_frame(_account_records(accounts), ENTITY_MODELS["accounts"]),
        "balances": _loader._to_frame(
            _balance_records(balance_agg, account_names, account_dirs), ENTITY_MODELS["balances"]
        ),
        "vouchers": _loader._to_frame(vouchers, ENTITY_MODELS["vouchers"]),
    }
    for attr in _EMPTY_ATTRS:  # 接口账不可得的实体一律空表，禁止伪造
        frames[attr] = _loader._to_frame([], ENTITY_MODELS[attr])

    return LedgerData(source=str(Path(source)), **frames)


def read_entity_name(source: str | Path) -> str:
    """读取国标接口账「电子账簿」元信息中的被审计单位名称。

    取 ``会计核算单位``，缺失时退到 ``电子账簿名称``；非国标接口账（无
    ``公共档案.xml``）或解析失败返回空串，不抛异常、不臆造。
    """
    try:
        public_path, _ledger_path = _resolve_files(source)
    except (FileNotFoundError, OSError):
        return ""
    if public_path is None:
        return ""
    try:
        for _, elem in ET.iterparse(public_path, events=("end",)):
            if _local(elem.tag) == "电子账簿":
                meta = _children_map(elem)
                return str(
                    meta.get("会计核算单位") or meta.get("电子账簿名称") or ""
                ).strip()
    except (OSError, ET.ParseError):
        return ""
    return ""


def inspect_gbxml(source: str | Path) -> dict:
    """勘查接口账结构：返回元素计数等结构摘要，便于排障与文档。

    返回 dict 键：``source`` / ``files``（各文件大小与元素计数）/
    ``element_counts``（合并去命名空间后的元素名计数）/
    ``meta``（电子账簿元信息）/ ``periods`` / ``archive_counts`` / ``record_counts``。
    """
    public_path, ledger_path = _resolve_files(source)

    result: dict[str, Any] = {
        "source": str(Path(source)),
        "files": [],
        "element_counts": {},
        "meta": {},
        "periods": [],
        "archive_counts": {},
        "record_counts": {},
    }
    merged: Counter = Counter()
    for path in (public_path, ledger_path):
        if path is None:
            continue
        counts: Counter = Counter()
        for _, elem in ET.iterparse(path, events=("end",)):
            counts[_local(elem.tag)] += 1
            elem.clear()
        result["files"].append(
            {"name": path.name, "size": path.stat().st_size, "element_counts": dict(counts)}
        )
        merged.update(counts)
    result["element_counts"] = dict(merged)

    if public_path is not None:
        meta, periods, archives, _vtypes = _read_public_archive(public_path)
        result["meta"] = meta
        result["periods"] = periods
        result["archive_counts"] = {name: len(mapping) for name, mapping in archives.items()}

    result["record_counts"] = {
        name: merged.get(name, 0)
        for name in (_E_ACCOUNT, _E_VOUCHER, _E_BALANCE, _E_AUX, "报表项数据", "报表集")
    }
    result["account_count"] = merged.get(_E_ACCOUNT, 0)
    result["voucher_line_count"] = merged.get(_E_VOUCHER, 0)
    return result


def export_gbxml_to_jsonl(source: str | Path, out_dir: str | Path) -> dict:
    """将接口账导出为紧凑 JSONL 数据集，复用既有 ``load_from_jsonl`` 路径（可选）。

    按 ``loader.ENTITY_FILES`` 命名逐实体写文件，日期以 ISO 文本序列化
    （``loader.parse_ecpa_date`` 可回读）。返回 ``{"out_dir":..., "files": {文件名: 行数}}``。
    """
    ledger = load_from_gbxml(source)
    out_path = Path(out_dir)
    out_path.mkdir(parents=True, exist_ok=True)
    written: dict[str, int] = {}
    for attr, filename in _loader.ENTITY_FILES.items():
        frame = getattr(ledger, attr)
        target = out_path / filename
        with target.open("w", encoding="utf-8") as handle:
            for record in frame.to_dict(orient="records"):
                handle.write(json.dumps(record, ensure_ascii=False, default=str) + "\n")
        written[filename] = int(len(frame))
    return {"out_dir": str(out_path), "files": written}
