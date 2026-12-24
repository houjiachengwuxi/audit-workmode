"""eCPA 查证账套库（.ecpa）适配器。

``.ecpa``（eCPA 查证系统账套库）与 ``.eadt``（底稿系统账套库）是**两套完全不同的
schema**：``load_from_eadt`` 硬编码的表名（AccountCode / AuditVoucher / TrialBalance /
Workpaper ...）在 .ecpa 中并不存在，直接调用会报"找不到输入表 AccountCode"。本模块
把 .ecpa 的原生表映射为统一的 :class:`~workbench.data.models.LedgerData`，供
``load_auto()`` 按后缀分派读取。

复用 ``loader`` 中已有的 ps1 调用与解析设施（``_run_ps`` / ``_password_args`` /
``_iter_passwords`` / ``_read_jsonl`` / ``_to_frame`` / ``list_eadt_tables``），
不重复实现"导出到临时目录再解析 JSONL"的链路。

映射方案
--------
===============  ==========================  =========================================
LedgerData 实体   来源表                       说明
===============  ==========================  =========================================
accounts         ``KM``                      科目：KM_CodeID/sName/YEFX
vouchers         ``PZFL`` ⨝ ``PZ``            分录按 PZID 关联凭证头后拍平
balances         ``ZZ``                      总账（本位币口径，按科目聚合各期）
===============  ==========================  =========================================

不可得实体（本库缺少对应表，一律返回"列取自模型字段"的空表，不做伪造）
--------------------------------------------------------------------
- ``trial_balance``            : .ecpa 无 TrialBalance 表（无审定报表口径试算平衡）。
- ``adjustments``              : 虽存在 ``Adjust`` / ``AdjustDetail``，但其语义为查证侧
  简易调整、且缺 ``WorkPaperID`` 底稿联动，无法映射到 ``Adjustment`` 模型；按约定留空。
- ``workpapers``               : 无底稿注册表（.ecpa 不含底稿模块）。
- ``workpaper_data_names``     : 无底稿命名区域表。
- ``workpaper_data``           : 无底稿单元格表（无取数公式 Tag）。

balances 择表理由
-----------------
候选为 ``ZZ``（总账）与 ``Raw_科目余额及发生额``（国标原始层）。选 **ZZ**：其列名
（KJQID/KM_CodeID/BZID/SJBZ/JFFS/DFFS/JFYE/DFYE）具备明确语义；而 ``Raw_*`` 表仅有
无表头的占位列 ``F_1..F_44``，映射需依赖外部字段字典（本项目未随包提供），风险更高。
``ZZ`` 的复合键为 (KJQID 期间, KM_CodeID 科目, BZID 币种, SJBZ 口径标志)，其中
``SJBZ='*'`` 为本位币折算口径（父级科目），``'1'`` 为原币口径（明细科目）；KJQID
``0``=年初、``1..12``=各期发生额、``99``=年度累计/期末。

**本位币代码的形态随版本而变**：新版本（如无锡欧盟 2025）的 ``BZID`` 存**名称** ``'人民币'``，
而 2006–2023 老系列（无锡市宏讯/科讯等）存**币种编号** ``'1'``。权威判据是 ``Currency``
表中 ``BWB=True`` 那行的 ``CodeID``（见 :func:`_local_currency_codes`）——**不得硬编码名称**，
否则老系列 ``ZZ`` 会被整表滤空（实测该系列共 36 个账套）。
"""

from __future__ import annotations

import logging
import re
import tempfile
from pathlib import Path
from typing import Any, Optional

import pandas as pd

from workbench.data.loader import (
    EadtReadError,
    _iter_passwords,
    _password_args,
    _read_jsonl,
    _run_ps,
    _to_frame,
    list_eadt_tables,
)
from workbench.data.models import ENTITY_MODELS, LedgerData

logger = logging.getLogger(__name__)

# .ecpa 导出所需的 ASCII 表名（中文表名 Raw_* 避开命令行编码风险，故不纳入）
_ECPA_TABLES: tuple[str, ...] = ("KM", "PZ", "PZFL", "ZZ")

# 辅助核算层 + 原版分析结果表（.ecpa 独有；紧凑 JSONL / 国标 XML / .eadt 均无）。
# 这批表解锁了原本"因缺辅助维度而诚实降级"的审计分析：
#   - ZZ_Customer / ZZ_Supplier / ZZ_Department / ZZ_Personal / ZZ_Item_Custom
#     → 各辅助维度的**科目×项目**余额与发生（形状同 ZZ，多一列 ItemID）
#   - Customer / Supplier / Department / Personal / Item → 辅助项目档案（编码↔名称）
#   - ex_AgeSetup / ex_Aging → 原版「账龄分析」的**设置与结果**（原版直接落库）
#   - ProfitData → 原版损益数据（科目 × 12 期 + 合计）
_ECPA_AUX_TABLES: tuple[str, ...] = (
    "ZZ_Customer", "ZZ_Supplier", "ZZ_Department", "ZZ_Personal", "ZZ_Item_Custom",
    "Customer", "Supplier", "Department", "Personal", "Item", "Item_Custom",
    "ex_AgeSetup", "ex_Aging", "ProfitData",
    # 币种表：**本位币判定**用（老版本把本位币代码存成编号 '1'，新版本存成名称 '人民币'，
    # 权威判据是 Currency.BWB=True 那行的 CodeID，见 _local_currency_codes）。
    "Currency",
)

#: 各表的**列投影**（只导出映射真正用到的列；列名均为 ASCII，白名单固定）。
#:
#: 这是本入口最主要的性能手段：``PZFL``（本位币分录）是最大的表，其原始表宽 22 列而
#: 映射只需 7 列（实测示例企业 2025：12,620 行 → 减少约 2/3 的单元格），而导出耗时
#: 几乎全部花在 PowerShell 侧逐单元格拼 JSON 上。列名不在库中时脚本会回退 ``SELECT *``
#: 并在 stderr 报 ``COLPROJ-FALLBACK``（**绝不静默丢列**）。
_ECPA_COLUMNS: dict[str, tuple[str, ...]] = {
    "KM": ("KM_CodeID", "sName", "FullName", "YEFX"),
    "PZ": ("PZID", "KJQID", "PZ_Date", "PZLB", "PZLB1", "PZBH", "PZBH1"),
    "PZFL": ("PZFLID", "PZID", "FLBH", "KM_CodeID", "BBJF", "BBDF", "ZY"),
    "ZZ": ("KJQID", "KM_CodeID", "BZID", "SJBZ", "JFFS", "DFFS", "JFYE", "DFYE"),
}

#: 辅助核算余额表列（形状同 ZZ，多 ``ItemID``；``ZZ_Item_Custom`` 另多 ``ClsID``）
_ZZ_AUX_COLS: tuple[str, ...] = (
    "KJQID", "KM_CodeID", "BZID", "ItemID", "SJBZ", "JFFS", "DFFS", "JFYE", "DFYE",
)
_ECPA_AUX_COLUMNS: dict[str, tuple[str, ...]] = {
    "ZZ_Customer": _ZZ_AUX_COLS,
    "ZZ_Supplier": _ZZ_AUX_COLS,
    "ZZ_Department": _ZZ_AUX_COLS,
    "ZZ_Personal": _ZZ_AUX_COLS,
    "ZZ_Item_Custom": ("KJQID", "KM_CodeID", "ClsID", "BZID", "ItemID", "SJBZ",
                       "JFFS", "DFFS", "JFYE", "DFYE"),
    "Customer": ("CodeID", "sName"),
    "Supplier": ("CodeID", "sName"),
    "Department": ("CodeID", "sName"),
    "Personal": ("CodeID", "sName", "DeptID"),
    "Item": ("CodeID", "sName"),
    # 自定义项目档案：eCPA 把实际使用的项目/往来对象存在这里（``Item`` 常为 0 行），
    # 同一 CodeID 可在多个 ClsID（辅助类别）下复用，故连 ClsID 一起取。
    "Item_Custom": ("ClsID", "CodeID", "sName"),
    "ex_AgeSetup": ("KeyID", "KeyValue"),
    "ex_Aging": ("ID", "KeyID", "Code", "sName", "QC", "QM", "F1", "F2", "F3", "F4",
                 "JFFS", "DFFS", "F5", "F6", "F7", "F8", "F9", "F10"),
    "ProfitData": ("KM_CodeID", "YEFX", "F1", "F2", "F3", "F4", "F5", "F6", "F7",
                   "F8", "F9", "F10", "F11", "F12", "F13", "FSAll"),
    "Currency": ("CodeID", "sName", "BWB"),
}

#: 维度名 -> (余额表, 档案表)
_AUX_DIMENSIONS: dict[str, tuple[str, str]] = {
    "客户": ("ZZ_Customer", "Customer"),
    "供应商": ("ZZ_Supplier", "Supplier"),
    "部门": ("ZZ_Department", "Department"),
    "个人": ("ZZ_Personal", "Personal"),
    # 自定义辅助核算：余额表 ZZ_Item_Custom ↔ 档案表 Item_Custom。
    # 不能映射到 ``Item``：实测 124_悠派才选 2026，``Item`` 为 0 行而 ``Item_Custom`` 有 3452 行，
    # 错映射会让全部往来户名称变成空串（底稿「单位名称」全空）。
    "项目": ("ZZ_Item_Custom", "Item_Custom"),
}



#: 合法标识符（表名/列名）：仅 ASCII 字母数字下划线，且不以数字开头。
#: 这是**安全校验**：表名与列名会被拼进 ``SELECT [..] FROM [..]`` 并作为命令行参数传递，
#: 收紧为标识符白名单可彻底消除"标识符注入"（引号/方括号/分号/换行等）风险。
_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def _all_columns() -> dict[str, tuple[str, ...]]:
    """核心表 + 辅助表的列投影合集（**动态合并**，便于测试对源字典做校验注入）。"""
    return {**_ECPA_COLUMNS, **_ECPA_AUX_COLUMNS}


def _all_tables() -> tuple[str, ...]:
    """需要导出的全部表（核心 + 辅助）。"""
    return _ECPA_TABLES + _ECPA_AUX_TABLES


def _columns_arg(tables: Optional[list[str]] = None) -> str:
    """构造 ``-Columns`` 参数（``TABLE:c1,c2;TABLE2:c3``，ASCII-only）。

    表名与列名逐一通过 :data:`_IDENT_RE` 校验；任何非标识符字符（含引号、方括号、
    分号、空白、非 ASCII）都会直接抛 ``ValueError``，**不带病下发到 PowerShell**。

    ``tables`` 给定时只投影这些表（用于按账套实有表裁剪，避免请求不存在的表）。
    """
    all_columns = _all_columns()
    selected = list(tables) if tables is not None else list(all_columns)
    for table in selected:
        if not _IDENT_RE.fullmatch(table):
            raise ValueError(f"表名须为 ASCII 标识符，已拒绝：{table!r}")
        for column in all_columns.get(table, ()):
            if not _IDENT_RE.fullmatch(column):
                raise ValueError(f"列名须为 ASCII 标识符，已拒绝：{column!r}")
    return ";".join(
        f"{table}:{','.join(all_columns[table])}"
        for table in selected if table in all_columns
    )

# 本库已映射的实体（其余实体按空表处理）
_MAPPED_ENTITIES: tuple[str, ...] = ("accounts", "balances", "vouchers")

# 本位币币种代码（BZID 取值）——**仅作缺 ``Currency`` 表时的回退值**。
#
# 为什么不能硬编码：不同版本的 eCPA 把本位币的 `BZID` 存成**不同形态**
# （实测：无锡欧盟 2025 存名称 `'人民币'`；无锡市科讯/宏讯 2006–2023 老系列存**编号** `'1'`，
# 该系列 `Currency` 表为 `CodeID='1'/sName='人民币'/BWB=True`）。
# 若一律按名称过滤，老系列 `ZZ`（实测 2928 行）会被整表滤空 → 余额表 0 行 →
# 报表勾稽退化、还被误标为"缺少试算平衡表"。故本位币代码一律由 `Currency.BWB=True` 解析。
_LOCAL_CURRENCY = "人民币"


def _is_true(value: Any) -> bool:
    """ACE 布尔列归一：``True`` / ``1`` / ``"1"`` / ``"true"``（不分大小写）均视为真。"""
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value != 0
    return str(value).strip().lower() in ("1", "true", "yes", "y")


def _local_currency_codes(tmp_dir: Path) -> set[str]:
    """从 ``Currency`` 表解析**本位币币种代码集合**（``BWB=True`` 那行的 ``CodeID``）。

    缺失或解析不出时回退 ``{_LOCAL_CURRENCY}``（不改变历史行为）。
    ``BZID`` 与 ``Currency.CodeID`` 同域，故直接比较即可（新版本两侧同为名称、老版本同为编号）。
    """
    codes = {
        _text(row.get("CodeID"))
        for row in _read_optional(tmp_dir, "Currency")
        if _is_true(row.get("BWB"))
    }
    codes.discard("")
    return codes or {_LOCAL_CURRENCY}



def list_ecpa_tables(db_path: str | Path, db_password: Optional[str] = None) -> list[str]:
    """枚举 .ecpa 账套库全部用户表名（只读）。

    与 .eadt 共用同一 Jet4/ACE 目录枚举逻辑，故直接委托 ``loader.list_eadt_tables``。
    """
    return list_eadt_tables(db_path, db_password)


def load_from_ecpa(db_path: str | Path, db_password: Optional[str] = None) -> LedgerData:
    """ACE 直连 .ecpa 查证账套库并加载为 :class:`LedgerData`。

    经随包 ``dump_query.ps1`` 只读导出 KM/PZ/PZFL/ZZ 到临时目录 JSONL，再做 schema
    映射；密码尝试顺序沿用 ``loader._iter_passwords``（显式传入 > 空密码 > 厂商默认）。
    """
    last_error: Optional[EadtReadError] = None
    for password in _iter_passwords(db_password):
        try:
            # 按账套**实有表**裁剪：不同年度/版本启用的分析结果表不同
            # （实测无锡欧盟 2024 无 ex_AgeSetup），请求不存在的表会让整批导出失败。
            try:
                existing = set(list_eadt_tables(db_path, password))
            except EadtReadError:
                existing = set()
            tables = [t for t in _all_tables() if (not existing or t in existing)]
            if not tables:
                tables = list(_ECPA_TABLES)
            with tempfile.TemporaryDirectory(prefix="workbench_ecpa_") as tmp_dir:
                code, out, err = _run_ps([
                    "-DbPath", str(db_path),
                    "-OutDir", tmp_dir,
                    "-Tables", ",".join(tables),
                    "-Columns", _columns_arg(tables),
                    *_password_args(password),
                ])
                if code != 0:
                    detail = (err.strip() or out.strip()).splitlines()
                    raise EadtReadError(
                        f"导出失败(rc={code}): {detail[0] if detail else '无输出'}"
                    )
                if "COLPROJ-FALLBACK" in err:  # 列投影未生效 -> 已回退 SELECT *（变慢，不丢列）
                    logger.warning(
                        "ACE 列投影未生效，已回退 SELECT *（导出耗时将显著增加）：%s",
                        err.strip().splitlines()[0][:200],
                    )
                ledger = _build_ledger(Path(tmp_dir))
            ledger.source = str(db_path)
            return ledger
        except EadtReadError as exc:
            last_error = exc
    raise last_error  # type: ignore[misc]


# ---------------------------------------------------------------------------
# 内部：将 JSONL 记录映射为 LedgerData
# ---------------------------------------------------------------------------


def _num(value: Any) -> float:
    """把 JSONL 中的数值转 float；None/空串/无法解析一律记 0.0。"""
    if value is None or value == "":
        return 0.0
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0


def _text(value: Any) -> str:
    """把 JSONL 中的文本安全转 str；None -> 空串。"""
    return "" if value is None else str(value)


def _build_ledger(tmp_dir: Path) -> LedgerData:
    """读取临时目录中导出的 4 张表，映射为 LedgerData（未映射实体用空表占位）。"""
    km = _read_jsonl(tmp_dir / "KM.jsonl")
    pz = _read_jsonl(tmp_dir / "PZ.jsonl")
    pzfl = _read_jsonl(tmp_dir / "PZFL.jsonl")
    zz = _read_jsonl(tmp_dir / "ZZ.jsonl")
    local_currencies = _local_currency_codes(tmp_dir)

    name_by_code = {_text(r.get("KM_CodeID")): _text(r.get("sName")) for r in km}
    direction_by_code = {_text(r.get("KM_CodeID")): _text(r.get("YEFX")) for r in km}
    aux_names = _aux_name_maps(tmp_dir)

    frames: dict[str, pd.DataFrame] = {
        "accounts": _to_frame(_map_accounts(km), ENTITY_MODELS["accounts"]),
        "vouchers": _to_frame(
            _map_vouchers(pz, pzfl, name_by_code, direction_by_code, aux_names),
            ENTITY_MODELS["vouchers"],
        ),
        "balances": _to_frame(
            _map_balances(zz, name_by_code, direction_by_code, local_currencies),
            ENTITY_MODELS["balances"],
        ),
    }
    for attr, model_cls in ENTITY_MODELS.items():
        if attr not in _MAPPED_ENTITIES:
            frames[attr] = _to_frame([], model_cls)
    ledger = LedgerData(**frames)
    ledger.extras = _build_extras(tmp_dir, name_by_code, direction_by_code, local_currencies)
    return ledger


def _cls_of(rows: list[dict]) -> str:
    """取一组余额行的辅助类别 ``ClsID``（自定义项目档案配对用；无则空串）。"""
    for r in rows:
        cls = _text(r.get("ClsID"))
        if cls:
            return cls
    return ""


def _read_optional(tmp_dir: Path, table: str) -> list[dict]:
    """读取可选表（不存在则返回空列表，不报错）。"""
    path = tmp_dir / f"{table}.jsonl"
    return _read_jsonl(path) if path.exists() else []


def _build_extras(
    tmp_dir: Path,
    name_by_code: dict[str, str],
    direction_by_code: dict[str, str],
    local_currencies: Optional[set[str]] = None,
) -> dict[str, pd.DataFrame]:
    """构建辅助核算层与原版分析结果的 ``extras``。

    键与语义：
    - ``aux_items``     辅助项目档案：维度/项目编码/项目名称
    - ``aux_balances``  辅助核算余额：维度/科目编码/科目名称/项目编码/项目名称/
                        期初余额/本期借方/本期贷方/期末余额（单位：本位币）
    - ``aging_setup``   原版账龄设置：KeyID/KeyValue（如 科目=2202、基准=2）
    - ``aging_result``  原版账龄结果（ex_Aging 原样，列名保真，不作语义编造）
    - ``profit_data``   原版损益数据：科目编码/方向/F1..F13/合计

    任一表缺失即跳过（不同账套启用的辅助维度不同）。
    """
    extras: dict[str, pd.DataFrame] = {}

    # ---- 辅助项目档案 ----
    item_rows: list[dict] = []
    #: (维度, 类别, 编码) -> 名称。自定义辅助核算同一编码可在多个类别下复用，
    #: 必须连 ``ClsID`` 配对，否则会串名（实测：0020 → “某软件厂商”
    #: 与 “车辆使用费-过路过桥费” 同码不同义）。
    pair_name: dict[tuple[str, str, str], str] = {}
    seen_item: set[tuple[str, str]] = set()
    for dim, (_zz, archive) in _AUX_DIMENSIONS.items():
        for r in _read_optional(tmp_dir, archive):
            code, nm = _text(r.get("CodeID")), _text(r.get("sName"))
            if not code or code == "*":  # '*' 是"全部"哨兵，不是真实项目
                continue
            cls = _text(r.get("ClsID"))
            if cls:
                pair_name[(dim, cls, code)] = nm
            if (dim, code) not in seen_item:
                seen_item.add((dim, code))
                item_rows.append({"维度": dim, "项目编码": code, "项目名称": nm})
    if item_rows:
        extras["aux_items"] = pd.DataFrame(item_rows)

    # ---- 辅助核算余额 ----
    item_name = {(r["维度"], r["项目编码"]): r["项目名称"] for r in item_rows}
    bal_rows: list[dict] = []
    for dim, (zz_table, _archive) in _AUX_DIMENSIONS.items():
        rows = _read_optional(tmp_dir, zz_table)
        if not rows:
            continue
        rmb = [r for r in rows
               if _text(r.get("BZID")) in (local_currencies or {_LOCAL_CURRENCY})]
        by_key: dict[tuple[str, str], list[dict]] = {}
        for r in rmb:
            item = _text(r.get("ItemID"))
            if item == "*":  # '*' 是"全部"合计行，非真实项目；纳入会与各项目行**双计**
                continue
            by_key.setdefault((_text(r.get("KM_CodeID")), item), []).append(r)
        for (code, item), grp in by_key.items():
            star = [r for r in grp if _text(r.get("SJBZ")) == "*"]
            chosen = star or [r for r in grp if _text(r.get("SJBZ")) == "1"] or grp
            by_period = {int(r.get("KJQID") or 0): r for r in chosen}

            def get(period: int, field: str) -> float:
                row = by_period.get(period)
                return _num(row.get(field)) if row else 0.0

            has_end = 99 in by_period
            periods = [k for k in by_period if 1 <= k <= 12]
            last = max(periods) if periods else 0
            direction = direction_by_code.get(code, "")
            qc = _balance(get(0, "JFYE"), get(0, "DFYE"), direction)
            if has_end:
                qm = _balance(get(99, "JFYE"), get(99, "DFYE"), direction)
                jf = get(99, "JFFS")
                df = get(99, "DFFS")
            else:
                qm = _balance(get(last, "JFYE"), get(last, "DFYE"), direction)
                jf = sum(get(m, "JFFS") for m in range(1, 13))
                df = sum(get(m, "DFFS") for m in range(1, 13))
            bal_rows.append({
                "维度": dim, "科目编码": code,
                "科目名称": name_by_code.get(code, ""),
                "项目编码": item,
                "项目名称": (pair_name.get((dim, _cls_of(grp), item))
                          or item_name.get((dim, item), "")),
                "期初余额": qc, "本期借方": jf, "本期贷方": df, "期末余额": qm,
            })
    if bal_rows:
        extras["aux_balances"] = pd.DataFrame(bal_rows)

    # ---- 原版账龄分析（设置 + 结果，原样保留列名，不编造分档语义）----
    setup = _read_optional(tmp_dir, "ex_AgeSetup")
    if setup:
        extras["aging_setup"] = pd.DataFrame(
            [{"KeyID": _text(r.get("KeyID")), "KeyValue": _text(r.get("KeyValue"))} for r in setup]
        )
    aging = _read_optional(tmp_dir, "ex_Aging")
    if aging:
        extras["aging_result"] = pd.DataFrame(aging)

    # ---- 原版损益数据 ----
    profit = _read_optional(tmp_dir, "ProfitData")
    if profit:
        out: list[dict] = []
        for r in profit:
            code = _text(r.get("KM_CodeID"))
            rec: dict = {"科目编码": code, "科目名称": name_by_code.get(code, ""),
                         "方向": _text(r.get("YEFX"))}
            for m in range(1, 14):
                rec[f"F{m}"] = _num(r.get(f"F{m}"))
            rec["合计"] = _num(r.get("FSAll"))
            out.append(rec)
        extras["profit_data"] = pd.DataFrame(out)

    return extras


def _map_accounts(km: list[dict]) -> list[dict]:
    """``KM`` -> accounts：AccountCode/AccountName/Direction。"""
    return [
        {
            "AccountCode": _text(r.get("KM_CodeID")),
            "AccountName": _text(r.get("sName")) or _text(r.get("FullName")),
            "Direction": _text(r.get("YEFX")),
        }
        for r in km
    ]


def _map_vouchers(
    pz: list[dict],
    pzfl: list[dict],
    name_by_code: dict[str, str],
    direction_by_code: dict[str, str],
    aux_names: Optional[dict[str, dict[str, str]]] = None,
) -> list[dict]:
    """``PZFL`` ⨝ ``PZ``（连接键 ``PZID``）-> vouchers（每行一条分录）。

    借方/贷方取本位币发生额（``BBJF`` / ``BBDF``）；``VoucherID`` 用行级唯一的
    ``PZFLID``；分组用的凭证号取带凭证字的 ``PZBH1``（如"记001"）。

    辅助核算：``PZFL`` 自带 ``FZHSWLH_CodeID`` / ``FZHSSupplier_CodeID`` /
    ``FZHSDepartment_CodeID`` / ``FZHSPersonal_CodeID`` / ``FZHSXM_CodeID``，
    本函数把它们映射为 ``WLHCode`` / ``KHCode`` / ``GYSCODE`` / ``BMCode`` /
    ``YGCode`` / ``XMCode`` 及对应名称列——这是原版「辅助明细账」能按对象
    取到逐笔凭证的关键。名称来自 ``Customer`` / ``Supplier`` / ``Department`` /
    ``Personal`` / ``Item`` 档案表；缺失时留空，不臆造。
    """
    names = aux_names or {}
    customer = names.get("customer") or {}
    supplier = names.get("supplier") or {}
    department = names.get("department") or {}
    personal = names.get("personal") or {}
    items = names.get("item") or {}

    head_by_id = {r.get("PZID"): r for r in pz}
    records: list[dict] = []
    for detail in pzfl:
        head = head_by_id.get(detail.get("PZID"))
        if head is None:
            continue
        code = _text(detail.get("KM_CodeID"))
        wlh = _text(detail.get("FZHSWLH_CodeID"))
        gys = _text(detail.get("FZHSSupplier_CodeID")) or wlh
        bm = _text(detail.get("FZHSDepartment_CodeID"))
        yg = _text(detail.get("FZHSPersonal_CodeID"))
        xm = _text(detail.get("FZHSXM_CodeID"))
        wlh_name = customer.get(wlh) or supplier.get(wlh) or ""
        records.append({
            "VoucherID": detail.get("PZFLID"),
            "VoucherType": _text(head.get("PZLB1")) or _text(head.get("PZLB")),
            "VoucherNumber": _text(head.get("PZBH1")) or _text(head.get("PZBH")),
            "Date": head.get("PZ_Date"),
            "ZY": _text(detail.get("ZY")),
            "AccountCode": code,
            "AccountName": name_by_code.get(code, ""),
            "JF": _num(detail.get("BBJF")),
            "DF": _num(detail.get("BBDF")),
            "OrderNumber": detail.get("FLBH") or 0,
            "WLHCode": wlh or None,
            "WLHName": wlh_name or None,
            "KHCode": wlh or "",
            "KHName": customer.get(wlh, "") if wlh else "",
            "GYSCODE": gys,
            "GYSName": supplier.get(gys, "") if gys else "",
            "BMCode": bm,
            "BMName": department.get(bm, "") if bm else "",
            "YGCode": yg,
            "YGName": personal.get(yg, "") if yg else "",
            "XMCode": xm or None,
            "XMName": items.get(xm, "") if xm else "",
        })
    return records


def _aux_name_maps(tmp_dir: Path) -> dict[str, dict[str, str]]:
    """读取辅助档案表（客户/供应商/部门/个人/项目）的编码→名称映射。"""
    def load(table: str) -> dict[str, str]:
        return {
            _text(row.get("CodeID")): _text(row.get("sName"))
            for row in _read_optional(tmp_dir, table)
            if _text(row.get("CodeID")) and _text(row.get("CodeID")) != "*"
        }

    return {
        "customer": load("Customer"),
        "supplier": load("Supplier"),
        "department": load("Department"),
        "personal": load("Personal"),
        "item": load("Item"),
    }


def _balance(jfye: float, dfye: float, direction: str) -> float:
    """按科目方向取**自然方向正值**余额（对齐 eCPA 母本 ``YEFX`` 语义）。

    - 贷方科目：``DFYE - JFYE``（正常为贷记余额，故取正）
    - 借方科目：``JFYE - DFYE``
    - 方向缺失/无法识别：退回带符号净额 ``JFYE - DFYE``（**不擅自翻转**，避免伪造方向）

    参照基准：华泰紧凑数据集与国标 XML 入口均采用"自然方向正值"——贷方科目余额为正，
    只有实际余额落在异常方向时才为负（如 2202 应付账款 QMYE=-0.96 的真实借方余额）。
    """
    text = _text(direction)
    if "贷" in text or text.upper().startswith("C"):
        return dfye - jfye
    if "借" in text or text.upper().startswith("D"):
        return jfye - dfye
    return jfye - dfye


def _map_balances(
    zz: list[dict],
    name_by_code: dict[str, str],
    direction_by_code: dict[str, str],
    local_currencies: Optional[set[str]] = None,
) -> list[dict]:
    """``ZZ`` -> balances：本位币口径、按科目聚合各期。

    - 仅取**本位币**（``BZID`` ∈ ``local_currencies``，由 ``Currency.BWB=True`` 解析而来；
      缺该表时回退 ``{'人民币'}``）行；同一科目优先用 ``SJBZ='*'``（本位币折算），
      否则用 ``'1'``（原币，明细科目）。
    - 期间口径：KJQID ``0``=年初，``1..12``=各期，``99``=年度累计/期末。
    - **QCYE/QMYE 取"自然方向正值"**（见 :func:`_balance`，与华泰/国标 XML 入口统一）；
      同时保留原始 ``JFYE``/``DFYE`` 列以便追溯与排障。
    - LJJF/LJDF 取累计发生；J1..J12/D1..D12 取各期发生额（发生额无方向问题，保持原义）。
    """
    rmb_rows = [r for r in zz
                if _text(r.get("BZID")) in (local_currencies or {_LOCAL_CURRENCY})]
    by_code: dict[str, list[dict]] = {}
    for row in rmb_rows:
        by_code.setdefault(_text(row.get("KM_CodeID")), []).append(row)

    records: list[dict] = []
    for code, rows in by_code.items():
        star = [r for r in rows if _text(r.get("SJBZ")) == "*"]
        chosen = star or [r for r in rows if _text(r.get("SJBZ")) == "1"] or rows
        # 同一 (科目) 下每个 KJQID 取一条；重复时以最后一条为准
        by_period = {int(row.get("KJQID") or 0): row for row in chosen}

        def get(period: int, field: str) -> float:
            row = by_period.get(period)
            return _num(row.get(field)) if row else 0.0

        has_end = 99 in by_period
        periods = [k for k in by_period if 1 <= k <= 12]
        last_period = max(periods) if periods else 0
        direction = direction_by_code.get(code, "")
        qc_jfye, qc_dfye = get(0, "JFYE"), get(0, "DFYE")
        if has_end:
            qm_jfye, qm_dfye = get(99, "JFYE"), get(99, "DFYE")
        else:
            qm_jfye, qm_dfye = get(last_period, "JFYE"), get(last_period, "DFYE")
        record: dict = {
            "AccountCode": code,
            "AccountName": name_by_code.get(code, ""),
            "Direction": direction,
            "QCYE": _balance(qc_jfye, qc_dfye, direction),
            "LJJF": get(99, "JFFS") if has_end else sum(get(m, "JFFS") for m in range(1, 13)),
            "LJDF": get(99, "DFFS") if has_end else sum(get(m, "DFFS") for m in range(1, 13)),
            "QMYE": _balance(qm_jfye, qm_dfye, direction),
            # 原始借贷余额（附加列，便于追溯）。刻意用 _RAW 后缀：
            # LedgerView 会用 Direction 把单侧余额投影成 JFYE/DFYE 两列，
            # 不得与它的投影产物同名，否则会干扰其语义。
            "JFYE_QC_RAW": qc_jfye,
            "DFYE_QC_RAW": qc_dfye,
            "JFYE_RAW": qm_jfye,
            "DFYE_RAW": qm_dfye,
        }
        for month in range(1, 13):
            record[f"J{month}"] = get(month, "JFFS")
            record[f"D{month}"] = get(month, "DFFS")
        records.append(record)
    return records
