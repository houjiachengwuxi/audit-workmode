"""账套规范化与完整性校验（Task 3.3）。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Optional, Union

import pandas as pd

from workbench.data.models import LedgerData

# 科目编码位数 -> 层级（中国会计实务：一级 4 位、二级 6 位、三级 8 位）
_LEVEL_BY_LENGTH = {4: 1, 6: 2, 8: 3}


def _load_precode_mapping(precode_path: Path) -> dict[str, str]:
    """读取行业科目预编码映射，兼容两种形态：``{code: name}`` 或 ``[{"code":..,"name":..},...]``。"""
    data = json.loads(precode_path.read_text(encoding="utf-8"))
    if isinstance(data, dict):
        return {str(code): str(name) for code, name in data.items()}
    mapping: dict[str, str] = {}
    for item in data:
        if isinstance(item, dict):
            code = item.get("code") or item.get("ccode") or item.get("Precode")
            name = item.get("name") or item.get("ccode_name") or item.get("Name")
            if code:
                mapping[str(code)] = str(name)
    return mapping


def normalize_account_codes(
    df: pd.DataFrame,
    precode_path: Optional[Union[str, Path]] = None,
) -> pd.DataFrame:
    """科目规范化：返回带 ``level`` / ``parent_code``（及可选 ``std_name``）新列的副本。

    - ``level``：按编码长度标注层级（4/6/8 位 -> 1/2/3 级，其他长度记 0 待人工识别）
    - ``parent_code``：上级科目编码（本账套编码规则为"子科目 = 上级编码 + 2 位明细"）
    - ``std_name``：``precode_path`` 提供且文件存在时，按标准科目预编码匹配名称；
      precode.json 可能尚未由种子导入（Task 2）生成，故为可选，缺失时静默跳过。
    """
    out = df.copy()
    codes = out["AccountCode"].astype(str).str.strip()
    out["AccountCode"] = codes
    out["level"] = codes.map(lambda code: _LEVEL_BY_LENGTH.get(len(code), 0))
    out["parent_code"] = ""
    child_mask = out["level"] >= 2
    out.loc[child_mask, "parent_code"] = codes[child_mask].str[:-2]
    if precode_path is not None:
        path = Path(precode_path)
        if path.exists():
            mapping = _load_precode_mapping(path)
            out["std_name"] = codes.map(mapping).fillna("")
    return out


def validate_ledger(ledger: LedgerData) -> dict:
    """账套完整性校验，返回校验报告 dict。

    核心检查：凭证借贷平衡（|ΣJF − ΣDF| < 0.01）；附加诊断：逐凭证不平衡张数
    （分组键 = 凭证类型 + 凭证号 + 日期；凭证号按月重置，且华泰数据中 VoucherID
    为行级唯一 ID，二者都不能单独作分组键）。
    """
    vouchers = ledger.vouchers
    voucher_rows = int(len(vouchers))
    if voucher_rows:
        sum_jf = round(float(vouchers["JF"].sum()), 2)
        sum_df = round(float(vouchers["DF"].sum()), 2)
        grouped = vouchers.groupby(
            ["VoucherType", "VoucherNumber", "Date"], sort=False, dropna=False
        )[["JF", "DF"]].sum()
        unbalanced = int(((grouped["JF"] - grouped["DF"]).abs() >= 0.01).sum())
        voucher_count = int(len(grouped))
    else:
        sum_jf = sum_df = 0.0
        voucher_count = unbalanced = 0
    diff = round(sum_jf - sum_df, 2)
    balanced = abs(diff) < 0.01
    report = {
        "voucher_rows": voucher_rows,
        "voucher_count": voucher_count,
        "voucher_sum_jf": sum_jf,
        "voucher_sum_df": sum_df,
        "voucher_diff": diff,
        "voucher_balanced": balanced,
        "unbalanced_voucher_count": unbalanced,
        "account_rows": int(len(ledger.accounts)),
        "balance_rows": int(len(ledger.balances)),
        "trial_balance_rows": int(len(ledger.trial_balance)),
        "adjustment_rows": int(len(ledger.adjustments)),
    }
    report["ok"] = (
        balanced
        and voucher_rows > 0
        and report["account_rows"] > 0
        and report["balance_rows"] > 0
        and report["trial_balance_rows"] > 0
    )
    # 失败子项（第三方复核：ok=false 不能只给结论不给原因）
    failed: list[dict] = []
    if not balanced:
        failed.append({"check": "voucher_balanced", "severity": "error",
                       "detail": f"凭证借贷不平，差额 {diff:,.2f}"})
    if voucher_rows <= 0:
        failed.append({"check": "voucher_rows", "severity": "error",
                       "detail": "凭证表为空"})
    if report["account_rows"] <= 0:
        failed.append({"check": "account_rows", "severity": "error",
                       "detail": "科目表为空"})
    if report["balance_rows"] <= 0:
        failed.append({"check": "balance_rows", "severity": "error",
                       "detail": "科目余额表为空"})
    if report["trial_balance_rows"] <= 0:
        failed.append({"check": "trial_balance_present", "severity": "limitation",
                       "detail": "无试算平衡表（TrialBalance）；勾稽将按派生口径计算，"
                                 "无派生数据时标注为不适用"})
    report["failed_checks"] = failed
    report["limitations"] = [item["detail"] for item in failed
                             if item["severity"] == "limitation"]
    return report
