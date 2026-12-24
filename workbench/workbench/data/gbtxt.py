# -*- coding: utf-8 -*-
"""GB/T 19581 国标文本接口读取器（GSSM.txt + KJKM/KMYE/JZPZ）。

逆向依据（``01_ecpa/.../Yourneed/eCPA2003/Sample/国家标准接口`` 实测）
--------------------------------------------------------------------
* ``GSSM.txt`` 声明各表字段顺序（本读取器按声明顺序取值，不猜列名）：
  - ``JZPZ.TXT``：凭证分录，第 15 列 ``辅助核算组`` 是该行的辅助对象；
  - ``KMYE.TXT``：科目余额及发生额，第 3 列 ``辅助核算组`` 非空时表示
    **该科目该辅助对象**的期初/借贷/期末，是原版「辅助核算余额总表」的真实数据源；
  - ``WLDW/PERSON/BMXX/XMXX``：往来单位（含客户/供应商类别）、人员、部门、项目档案。
* 辅助核算组实测两种形态：
  - 单码：``"002"``（往来单位/客户/供应商）、``"105"``（部门）；
  - 组合码：``"035\\105"``（人员 035 + 部门 105，反斜杠分隔）。
  本模块按档案表匹配每个片段；同时命中人员与部门时，第一段优先人员、后续段优先部门。
* 往来单位档案存在**同码不同类别**（如 001 同时是客户和供应商），
  故按科目方向/名称选择类别：应收/预付类 → 客户，应付/预收类 → 供应商。

诚实边界
--------
- 只读，不写任何文件；
- 辅助核算组无法匹配档案时不编造对象，计入 ``gbtxt_notes.unresolved_groups``；
- 组合码同时归属人员与部门时，两个维度各保留一份金额（维度内不重复，
  但跨维度相加会重复，界面按维度分别展示）；
- 不把国标文本接口的 ``JZPZ`` 凭证行拆成多条分录，也不改写原始金额。
"""

from __future__ import annotations

import csv
import io
import re
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

import pandas as pd

from workbench.data import loader as _loader
from workbench.data.models import ENTITY_MODELS, LedgerData

__all__ = ["load_from_gbtxt", "detect_gbtxt"]

_REQUIRED = ("GSSM.txt", "KJKM.TXT", "KMYE.TXT", "JZPZ.TXT")
_GROUP_SPLIT = re.compile(r"[\\/]")
_LOCAL_CURRENCIES = {"", "人民币", "RMB", "本位币", "CNY"}


# --------------------------------------------------------------------------- #
# 基础解析
# --------------------------------------------------------------------------- #
def detect_gbtxt(path: str | Path) -> bool:
    """是否为 GB/T 19581 国标文本接口目录。"""
    root = Path(path)
    if not root.is_dir():
        return False
    return all((root / name).is_file() for name in ("GSSM.txt", "KJKM.TXT"))


def _split_line(line: str) -> list[str]:
    """按制表符切分，容忍引号只在字段起始处生效（部分样本有 ``0.00"`` 脏值）。"""
    fields: list[str] = []
    current: list[str] = []
    quoted = False
    for char in line.rstrip("\r\n"):
        if char == '"' and not quoted and not "".join(current).strip():
            quoted = True
            continue
        if char == '"' and quoted:
            quoted = False
            continue
        if char == "\t" and not quoted:
            fields.append("".join(current).strip().strip('"'))
            current = []
            continue
        current.append(char)
    fields.append("".join(current).strip().strip('"'))
    return fields


def _decode_text(raw: bytes) -> str:
    """按 BOM 与解码成功率依次尝试编码，返回整份文本。

    实测样本为 UTF-16LE（BOM ``FF FE``）；部分厂商导出为 UTF-8 / GB18030 / GBK。
    GB18030 是 GBK 的超集，故排在 gbk 之前，避免生僻字解码失败后静默替换成 ``?``。
    """
    if raw.startswith(b"\xff\xfe") or raw.startswith(b"\xfe\xff"):
        return raw.decode("utf-16")
    if raw.startswith(b"\xef\xbb\xbf"):
        return raw.decode("utf-8-sig")
    for encoding in ("utf-8", "gb18030", "gbk"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    return raw.decode("gbk", "replace")


def _read_rows(path: Path) -> list[list[str]]:
    """按 **CSV 记录语义**读取国标文本接口（TAB 分隔、双引号包裹）。

    为什么不能按物理行 ``splitlines()``：`JZPZ.TXT` 的摘要字段允许**内嵌换行**
    （实测某客户账套 16 条），按行切分会把一条分录拆成两行——真实分录行丢失、
    续行错位成 ``Date=NaT / 科目='0.00' / 摘要='CNY'`` 的幽灵行，进而导致
    凭证借贷合计各少几千元、凭证级"不平"。CSV 解析按引号配平还原记录边界，
    与「一条分录一行」的原始语义一致。
    """
    if not path.is_file():
        return []
    text = _decode_text(path.read_bytes())
    reader = csv.reader(io.StringIO(text, newline=""), delimiter="\t", quotechar='"')
    rows: list[list[str]] = []
    for record in reader:
        # 与既有口径一致：字段两端空白与残留引号去掉；整行空白则跳过。
        cleaned = [field.strip().strip('"') for field in record]
        if any(cell for cell in cleaned):
            rows.append(cleaned)
    return rows


def _field(row: list[str], index: int) -> str:
    return row[index].strip() if 0 <= index < len(row) else ""


def _num(value: Any) -> float:
    text = str(value or "").strip().replace(",", "").strip('"')
    if not text:
        return 0.0
    try:
        number = float(text)
    except ValueError:
        return 0.0
    return 0.0 if pd.isna(number) else number


def _direction(value: Any) -> str:
    text = str(value or "").strip()
    if text in ("借", "借方", "D", "d"):
        return "借方"
    if text in ("贷", "贷方", "C", "c"):
        return "贷方"
    return ""


def _date(value: Any) -> Optional[datetime]:
    text = str(value or "").strip()
    if len(text) == 8 and text.isdigit():
        try:
            return datetime.strptime(text, "%Y%m%d")
        except ValueError:
            return None
    return None


def _month(value: Any) -> int:
    text = str(value or "").strip()
    return int(text) if text.isdigit() and 1 <= int(text) <= 12 else 0


def _account_side(code: str, name: str) -> str:
    """按科目方向/名称判断往来单位类别。"""
    if "应收" in name or "预付" in name or code.startswith("1"):
        return "客户"
    if "应付" in name or "预收" in name or code.startswith("2"):
        return "供应商"
    return ""


# --------------------------------------------------------------------------- #
# 档案
# --------------------------------------------------------------------------- #
def _load_archives(root: Path) -> dict[str, Any]:
    customers: dict[str, str] = {}
    suppliers: dict[str, str] = {}
    persons: dict[str, tuple[str, str]] = {}
    departments: dict[str, str] = {}
    projects: dict[str, str] = {}
    units: dict[str, list[tuple[str, str]]] = {}

    for row in _read_rows(root / "WLDW.TXT"):
        code, name, category = _field(row, 0), _field(row, 1), _field(row, 2)
        if not code:
            continue
        units.setdefault(code, []).append((category, name))
        if "客户" in category:
            customers[code] = name
        elif "供应商" in category:
            suppliers[code] = name

    for row in _read_rows(root / "PERSON.TXT"):
        code, name, dept = _field(row, 0), _field(row, 1), _field(row, 2)
        if code:
            persons[code] = (name, dept)

    for row in _read_rows(root / "BMXX.TXT"):
        code, name = _field(row, 0), _field(row, 1)
        if code:
            departments[code] = name

    for row in _read_rows(root / "XMXX.TXT"):
        code, name = _field(row, 0), _field(row, 1)
        if code:
            projects[code] = name

    return {
        "customers": customers,
        "suppliers": suppliers,
        "persons": persons,
        "departments": departments,
        "projects": projects,
        "units": units,
    }


def _resolve_unit(code: str, account_code: str, account_name: str,
                  archives: dict[str, Any]) -> tuple[str, str]:
    side = _account_side(account_code, account_name)
    customers = archives["customers"]
    suppliers = archives["suppliers"]
    if side == "客户" and code in customers:
        return "客户", customers[code]
    if side == "供应商" and code in suppliers:
        return "供应商", suppliers[code]
    if code in customers:
        return "客户", customers[code]
    if code in suppliers:
        return "供应商", suppliers[code]
    entries = archives["units"].get(code) or []
    if entries:
        category, name = entries[0]
        if "客户" in category:
            return "客户", name
        if "供应商" in category:
            return "供应商", name
    return "", ""


def _preferred_dimension(account_code: str, account_name: str) -> str:
    """按科目名称/方向推断辅助核算组优先匹配的维度。

    同一编码可能同时存在于人员与往来单位档案（如 002 既是客户也是员工），
    必须用科目语义消歧：应收个人款 → 个人；应收账款 → 客户；应付账款 → 供应商。
    """
    name = str(account_name or "")
    if "个人" in name:
        return "个人"
    if "部门" in name:
        return "部门"
    if "项目" in name:
        return "项目"
    return _account_side(account_code, name)


def _resolve_group(group: str, account_code: str, account_name: str,
                   archives: dict[str, Any]) -> list[tuple[str, str, str]]:
    """把辅助核算组解析为 ``[(维度, 编码, 名称)]``，只返回档案能证实的项。"""
    text = str(group or "").strip()
    if not text:
        return []
    output: list[tuple[str, str, str]] = []
    seen: set[tuple[str, str]] = set()

    def add(dimension: str, code: str, name: str) -> None:
        key = (dimension, code)
        if dimension and code and key not in seen:
            seen.add(key)
            output.append((dimension, code, name))

    preferred = _preferred_dimension(account_code, account_name)
    segments = [part.strip() for part in _GROUP_SPLIT.split(text) if part.strip()]

    if len(segments) == 1:
        segment = segments[0]
        if preferred == "个人" and segment in archives["persons"]:
            name, dept = archives["persons"][segment]
            add("个人", segment, name)
            if dept:
                add("部门", dept, archives["departments"].get(dept, ""))
            return output
        if preferred == "部门" and segment in archives["departments"]:
            add("部门", segment, archives["departments"].get(segment, ""))
            return output
        if preferred == "项目" and segment in archives["projects"]:
            add("项目", segment, archives["projects"].get(segment, ""))
            return output
        if preferred in ("客户", "供应商"):
            dimension, name = _resolve_unit(segment, account_code, account_name, archives)
            if dimension:
                add(dimension, segment, name)
                return output
        # 未命中优先维度时按"往来单位 → 项目 → 个人 → 部门"兜底
        dimension, name = _resolve_unit(segment, account_code, account_name, archives)
        if dimension:
            add(dimension, segment, name)
        elif segment in archives["projects"]:
            add("项目", segment, archives["projects"].get(segment, ""))
        elif segment in archives["persons"]:
            name, dept = archives["persons"][segment]
            add("个人", segment, name)
            if dept:
                add("部门", dept, archives["departments"].get(dept, ""))
        elif segment in archives["departments"]:
            add("部门", segment, archives["departments"].get(segment, ""))
        return output

    for index, segment in enumerate(segments):
        if index == 0 and preferred in ("客户", "供应商"):
            dimension, name = _resolve_unit(segment, account_code, account_name, archives)
            if dimension:
                add(dimension, segment, name)
                continue
        if segment in archives["persons"]:
            name, dept = archives["persons"][segment]
            add("个人", segment, name)
            if dept:
                add("部门", dept, archives["departments"].get(dept, ""))
            continue
        if segment in archives["departments"]:
            add("部门", segment, archives["departments"].get(segment, ""))
            continue
        if segment in archives["projects"]:
            add("项目", segment, archives["projects"].get(segment, ""))
            continue
        dimension, name = _resolve_unit(segment, account_code, account_name, archives)
        if dimension:
            add(dimension, segment, name)
    return output


# --------------------------------------------------------------------------- #
# 科目 / 凭证 / 余额
# --------------------------------------------------------------------------- #
def _load_accounts(root: Path) -> tuple[list[dict[str, Any]], dict[str, dict[str, str]]]:
    accounts: list[dict[str, Any]] = []
    by_code: dict[str, dict[str, str]] = {}
    for row in _read_rows(root / "KJKM.TXT"):
        code, name = _field(row, 0), _field(row, 1)
        if not code:
            continue
        record = {
            "AccountCode": code,
            "AccountName": name,
            "Direction": _direction(_field(row, 7)),
        }
        accounts.append(record)
        by_code[code] = record
    return accounts, by_code


def _load_vouchers(root: Path, accounts: dict[str, dict[str, str]],
                   archives: dict[str, Any]) -> tuple[list[dict[str, Any]], int]:
    vouchers: list[dict[str, Any]] = []
    unresolved = 0
    voucher_ids: dict[tuple[str, str, str], int] = {}
    next_id = 1
    for row in _read_rows(root / "JZPZ.TXT"):
        account_code = _field(row, 5)
        if not account_code:
            continue
        account_name = accounts.get(account_code, {}).get("AccountName", "")
        date = _date(_field(row, 0))
        voucher_type = _field(row, 1)
        voucher_number = _field(row, 2)
        key = (date.strftime("%Y%m%d") if date else "", voucher_type, voucher_number)
        if key not in voucher_ids:
            voucher_ids[key] = next_id
            next_id += 1
        group = _field(row, 14)
        resolved = _resolve_group(group, account_code, account_name, archives)
        if group and not resolved:
            unresolved += 1
        dims = {dimension: (code, name) for dimension, code, name in resolved}
        unit = dims.get("客户") or dims.get("供应商") or ("", "")
        person = dims.get("个人") or ("", "")
        dept = dims.get("部门") or ("", "")
        project = dims.get("项目") or ("", "")
        vouchers.append({
            "VoucherID": voucher_ids[key],
            "VoucherType": voucher_type,
            "VoucherNumber": voucher_number,
            "Date": date,
            "ZY": _field(row, 4),
            "AccountCode": account_code,
            "AccountName": account_name,
            "JF": _num(_field(row, 6)),
            "DF": _num(_field(row, 7)),
            "OrderNumber": int(_field(row, 3)) if _field(row, 3).isdigit() else 0,
            "WLHCode": unit[0] or None,
            "WLHName": unit[1] or None,
            "KHCode": unit[0] if "客户" in dims else "",
            "KHName": unit[1] if "客户" in dims else "",
            "GYSCODE": unit[0] if "供应商" in dims else "",
            "GYSName": unit[1] if "供应商" in dims else "",
            "BMCode": dept[0],
            "BMName": dept[1],
            "YGCode": person[0],
            "YGName": person[1],
            "XMCode": project[0] or None,
            "XMName": project[1] or None,
        })
    return vouchers, unresolved


def _aggregate_rows(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """把一个科目（或科目×辅助对象）的月度行汇总为年口径。"""
    if not rows:
        return {}
    ordered = sorted(rows, key=lambda item: item["month"] or 99)
    opening = 0.0
    seen_first: set[str] = set()
    for item in ordered:
        if item["group"] not in seen_first:
            opening += item["opening"]
            seen_first.add(item["group"])
    debit = sum(item["debit"] for item in rows)
    credit = sum(item["credit"] for item in rows)
    closing = 0.0
    seen_last: set[str] = set()
    for item in reversed(ordered):
        if item["group"] not in seen_last:
            closing += item["closing"]
            seen_last.add(item["group"])
    monthly_debit = [0.0] * 12
    monthly_credit = [0.0] * 12
    months: set[int] = set()
    for item in rows:
        if 1 <= item["month"] <= 12:
            monthly_debit[item["month"] - 1] += item["debit"]
            monthly_credit[item["month"] - 1] += item["credit"]
            months.add(item["month"])
    return {
        "opening": opening, "debit": debit, "credit": credit, "closing": closing,
        "monthly_debit": monthly_debit, "monthly_credit": monthly_credit,
        "months": sorted(months),
    }


def _load_balances(root: Path, accounts: dict[str, dict[str, str]],
                   archives: dict[str, Any]) -> tuple[list[dict[str, Any]], list[dict[str, Any]], int]:
    rows: list[dict[str, Any]] = []
    unresolved = 0
    for row in _read_rows(root / "KMYE.TXT"):
        code = _field(row, 0)
        if not code:
            continue
        currency = _field(row, 1)
        if currency and currency not in _LOCAL_CURRENCIES:
            continue
        rows.append({
            "account": code,
            "group": _field(row, 2),
            "opening": _num(_field(row, 3)),
            "debit": _num(_field(row, 6)),
            "credit": _num(_field(row, 9)),
            "closing": _num(_field(row, 12)),
            "month": _month(_field(row, 15)),
        })

    by_account: dict[str, list[dict[str, Any]]] = {}
    for item in rows:
        by_account.setdefault(item["account"], []).append(item)

    balances: list[dict[str, Any]] = []
    for code, account_rows in by_account.items():
        base = [item for item in account_rows if not item["group"]]
        selected = base or account_rows
        agg = _aggregate_rows(selected)
        if not agg:
            continue
        record: dict[str, Any] = {
            "AccountCode": code,
            "AccountName": accounts.get(code, {}).get("AccountName", ""),
            "Direction": accounts.get(code, {}).get("Direction", ""),
            "QCYE": round(agg["opening"], 2),
            "LJJF": round(agg["debit"], 2),
            "LJDF": round(agg["credit"], 2),
            "QMYE": round(agg["closing"], 2),
        }
        for month in range(1, 13):
            record[f"J{month}"] = round(agg["monthly_debit"][month - 1], 2)
            record[f"D{month}"] = round(agg["monthly_credit"][month - 1], 2)
        balances.append(record)

    # 辅助核算余额：按 (维度, 科目, 对象) 聚合；组合码的多维度各保留一份
    aux_groups: dict[tuple[str, str, str], list[dict[str, Any]]] = {}
    for item in rows:
        if not item["group"]:
            continue
        resolved = _resolve_group(
            item["group"], item["account"],
            accounts.get(item["account"], {}).get("AccountName", ""), archives)
        if not resolved:
            unresolved += 1
            continue
        for dimension, obj, _name in resolved:
            aux_groups.setdefault((dimension, item["account"], obj), []).append(item)

    aux_balances: list[dict[str, Any]] = []
    for (dimension, code, obj), group_rows in aux_groups.items():
        agg = _aggregate_rows(group_rows)
        if not agg:
            continue
        direction = accounts.get(code, {}).get("Direction", "")
        aux_balances.append({
            "维度": dimension,
            "科目编码": code,
            "科目名称": accounts.get(code, {}).get("AccountName", ""),
            "项目编码": obj,
            "项目名称": _object_name(dimension, obj, archives),
            "期初余额": round(agg["opening"], 2),
            "本期借方": round(agg["debit"], 2),
            "本期贷方": round(agg["credit"], 2),
            "期末余额": round(agg["closing"], 2),
            "方向": direction,
            "期间": ",".join(f"{month:02d}" for month in agg["months"]),
        })
    return balances, aux_balances, unresolved


def _object_name(dimension: str, code: str, archives: dict[str, Any]) -> str:
    if dimension == "客户":
        return archives["customers"].get(code, "")
    if dimension == "供应商":
        return archives["suppliers"].get(code, "")
    if dimension == "个人":
        return archives["persons"].get(code, ("", ""))[0]
    if dimension == "部门":
        return archives["departments"].get(code, "")
    if dimension == "项目":
        return archives["projects"].get(code, "")
    return ""


# --------------------------------------------------------------------------- #
# 主入口
# --------------------------------------------------------------------------- #
def load_from_gbtxt(path: str | Path) -> LedgerData:
    """读取 GB/T 19581 国标文本接口目录（只读）。"""
    root = Path(path)
    missing = [name for name in _REQUIRED if not (root / name).is_file()]
    if missing:
        raise FileNotFoundError(
            f"国标文本接口缺文件：{'、'.join(missing)}（目录 {root}）")

    archives = _load_archives(root)
    account_rows, accounts = _load_accounts(root)
    vouchers, voucher_unresolved = _load_vouchers(root, accounts, archives)
    balances, aux_balances, balance_unresolved = _load_balances(root, accounts, archives)

    aux_items: list[dict[str, Any]] = []
    for dimension, values in (
        ("客户", archives["customers"]),
        ("供应商", archives["suppliers"]),
        ("部门", archives["departments"]),
        ("项目", archives["projects"]),
    ):
        for code, name in values.items():
            aux_items.append({"维度": dimension, "项目编码": code, "项目名称": name})
    for code, (name, _dept) in archives["persons"].items():
        aux_items.append({"维度": "个人", "项目编码": code, "项目名称": name})

    frames = {attr: _loader._to_frame([], ENTITY_MODELS[attr]) for attr in ENTITY_MODELS}
    frames["accounts"] = _loader._to_frame(account_rows, ENTITY_MODELS["accounts"])
    frames["vouchers"] = _loader._to_frame(vouchers, ENTITY_MODELS["vouchers"])
    frames["balances"] = _loader._to_frame(balances, ENTITY_MODELS["balances"])

    # 元信息（DZZB.TXT）
    meta: dict[str, str] = {}
    for row in _read_rows(root / "DZZB.TXT")[:1]:
        keys = ("电子账簿编号", "电子账簿名称", "会计核算单位", "组织机构代码",
                "单位性质", "行业", "开发单位", "版本号", "年度", "本位币", "科目结构")
        meta = {key: _field(row, index) for index, key in enumerate(keys)}

    notes = {
        "format": "GB/T 19581 国标文本接口",
        **meta,
        "counts": {
            "accounts": len(account_rows),
            "vouchers": len(vouchers),
            "balances": len(balances),
            "aux_balances": len(aux_balances),
        },
        "aux_dimensions": sorted({row["维度"] for row in aux_balances}),
        "unresolved_groups": voucher_unresolved + balance_unresolved,
        "group_rule": (
            "辅助核算组按档案表匹配：单码可为往来单位/人员/部门/项目；"
            "组合码以反斜杠分隔（如 035\\105 = 人员 035 + 部门 105）。"
            "往来单位同码多类别时按科目方向/名称选择客户或供应商。"
        ),
        "honesty": (
            "无法匹配档案的辅助核算组不生成对象，计入 unresolved_groups；"
            "组合码同时归属人员与部门时两个维度各保留一份金额，跨维度不可相加。"
        ),
    }

    ledger = LedgerData(source=str(root), **frames)
    extras: dict[str, pd.DataFrame] = {}
    if aux_items:
        extras["aux_items"] = pd.DataFrame(aux_items)
    if aux_balances:
        extras["aux_balances"] = pd.DataFrame(aux_balances)
    extras["gbtxt_notes"] = pd.DataFrame([notes])
    ledger.extras = extras
    return ledger
