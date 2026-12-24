# -*- coding: utf-8 -*-
"""审计分析引擎（复刻 eCPA 查证系统「审计分析」与「帐表」菜单的分析类功能）。

对应原版菜单
------------
「审计分析(A)」：凭证指标统计 / 科目发生和频率分析 / 对应科目发生和频率分析 /
凭证汇总分析 / 账龄分析 / 存货计价分析 / 资产减值准备分析 / 坏账准备分析 /
固定资产累计折旧分析 / 销售收入成本分析 / 费用利润科目发生额明细表 /
现金流量 / 余额红字分析 / 银行对账。

「帐表(D)」中的分析类：总分类帐 / 辅助核算余额表 / 往来户总帐 / 往来户明细帐 /
分月科目发生及余额表 / 借贷平衡及辅助帐检查。

设计原则
--------
- **只读 + 确定性**：全部结论可由账套原始行重算，不含随机与时间因素。
- **口径一致**：余额一律走 :class:`~workbench.engine.ledger.LedgerView` 的自然方向
  约定（借方科目 JFYE−DFYE、贷方科目 DFYE−JFYE），与试算表/底稿/勾稽同源。
- **诚实降级**：账套缺某维度（如无往来单位）时，产出**空结果 + 明确原因**，
  不编造、不以全表充当明细。每个返回对象的 ``attrs`` 里都有 ``notes`` 字段说明。
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any, Iterable, Optional

import pandas as pd

from workbench.engine.counterparty import bad_debt_policy
from workbench.engine.semantics import LeafResolver

__all__ = [
    "AnalysisError",
    "AnalysisResult",
    "AuditAnalysis",
    "AGING_BUCKETS",
    "DEFAULT_BAD_DEBT_RATES",
]

#: 账龄区间（天数上界，末档为 None 表示"以上"）
AGING_BUCKETS: tuple[tuple[str, Optional[int]], ...] = (
    ("1年以内", 365),
    ("1-2年", 730),
    ("2-3年", 1095),
    ("3年以上", None),
)

#: 坏账准备计提比例（可按账龄配置；默认取审慎档，实务中需按被审计单位政策调整）
DEFAULT_BAD_DEBT_RATES: dict[str, float] = {
    "1年以内": 0.05,
    "1-2年": 0.10,
    "2-3年": 0.30,
    "3年以上": 0.50,
}

#: 应收类科目前缀（坏账准备分析对象）
RECEIVABLE_PREFIXES = ("1122", "1221", "1121", "1123", "1405", "1403")
#: 银行科目前缀
BANK_PREFIXES = ("1002",)
#: 固定资产 / 累计折旧
FA_PREFIX, FA_DEP_PREFIX = "1601", "1602"
#: 收入 / 成本的科目前缀**随会计制度变化**，故不再写死——
#: 改由 ``AuditAnalysis._profit_prefixes()`` 经 ``accounting_standard.profit_prefixes`` 取得。

#: 存货类科目前缀（存货核算与计价分析对象）
INVENTORY_PREFIXES: tuple[str, ...] = (
    "1401",  # 材料采购
    "1402",  # 在途物资
    "1403",  # 原材料
    "1404",  # 材料成本差异
    "1405",  # 库存商品
    "1406",  # 发出商品
    "1407",  # 商品进销差价
    "1408",  # 委托加工物资
    "1411",  # 周转材料
    "1421",  # 消耗性生物资产
    "1461",  # 融资租赁资产
    "1471",  # 存货跌价准备
    "5001",  # 生产成本
    "5101",  # 制造费用
    "5201",  # 劳务成本
    "5301",  # 研发支出
    "5401",  # 工程施工
)
#: 存货数量类列（来自 ZZ 总账：数量借方发生/贷方发生/期末数量）
QTY_COLS = ("SLJFFS", "SLDFFS", "SLJFYE", "SLDFYE")


class AnalysisError(RuntimeError):
    """分析引擎异常（入参非法、账龄分档不闭合等）。"""


#: 账龄档位的标准名 → 原版存储列名（``ex_Aging`` 用 F1..F4）
_BUCKET_CODE_MAP: dict[str, str] = {
    "F1": "1年以内",
    "F2": "1-2年",
    "F3": "2-3年",
    "F4": "3年以上",
}

#: 辅助核算余额表的规范列名 → 各入口可能的别名（先后即优先级）
_AUX_COLUMN_CANON: dict[str, tuple[str, ...]] = {
    "维度": ("维度", "ItemTypeName", "ItemType"),
    "科目编码": ("科目编码", "AccountCode", "科目代码"),
    "科目名称": ("科目名称", "AccountName"),
    "项目编码": ("项目编码", "ItemCode", "对象编码"),
    "项目名称": ("项目名称", "ItemName", "对象名称", "往来单位", "客户名称", "供应商名称"),
    "期初余额": ("期初余额", "QCYE", "QC"),
    "本期借方": ("本期借方", "JFFS", "借方发生"),
    "本期贷方": ("本期贷方", "DFFS", "贷方发生"),
    "期末余额": ("期末余额", "QMYE", "QM"),
}


def _normalize_aux_columns(frame: pd.DataFrame) -> pd.DataFrame:
    """把不同入口的辅助核算余额表列名归一为 ``.ecpa`` 口径。

    ``.ecpa`` 写入中文列（维度/科目编码/…），``.eadt`` 的 ``AccountBalanceItem``
    写入英文列（AccountCode/ItemName/QCYE/…）。分析引擎内部一律按中文规范列取数，
    故在取 ``extras`` 时做一次只增不改的别名归一；无法识别的列原样保留。
    """
    if not isinstance(frame, pd.DataFrame) or frame.empty:
        return frame
    rename: dict[str, str] = {}
    for target, aliases in _AUX_COLUMN_CANON.items():
        if target in frame.columns:
            continue
        source = next((a for a in aliases if a in frame.columns), None)
        if source is not None:
            rename[source] = target
    return frame.rename(columns=rename) if rename else frame


def _bucket_columns(df: pd.DataFrame) -> dict[str, str]:
    """返回「档位标准名 → 实际列名」。

    标准名取 :data:`AGING_BUCKETS` 的中文标签；同时兼容原版 ``ex_Aging`` 的
    ``F1``–``F4``（按原版语义依次对应四个档位）。一个档位都识别不到时抛
    :class:`AnalysisError`——宁可显式失败，也不静默按 0 计提。
    """
    if not isinstance(df, pd.DataFrame) or len(df.columns) == 0:
        raise AnalysisError("账龄结果不是有效表，无法定位档位列")
    columns = {str(c): c for c in df.columns}
    out: dict[str, str] = {}
    for label, _ in AGING_BUCKETS:
        if label in columns:
            out[label] = columns[label]
    if out:
        return out
    for code, label in _BUCKET_CODE_MAP.items():
        if code in columns:
            out[label] = columns[code]
    if out:
        return out
    raise AnalysisError(
        "无法识别账龄档位列（既无「1年以内/1-2年/2-3年/3年以上」，也无 F1–F4）："
        + "、".join(map(str, df.columns)))


def _aging_evidence(caliber: str, source: str) -> tuple[str, bool]:
    """账龄口径 → (证据强度, 是否允许定案)。

    原版存储 > 多年递推 > 单年 FIFO 推定；单年推定一律不得定案。
    口径无法识别时按「不可用」处理，不臆断强度。
    """
    if source == "stored" or "原版存储" in caliber:
        return "高（原版存储）", True
    if "单年" in caliber:
        return "低（单年推定）", False
    if "多年" in caliber or "递推" in caliber:
        return "中（多年递推）", True
    return "不可用（口径未识别）", False


@dataclass
class AnalysisResult:
    """分析结果容器。

    ``frame`` 为主结果表；``attrs`` 携带口径说明、降级原因与关键合计，
    供 GUI/CLI 直接展示，避免"只给一张表、不知道口径"。
    """

    name: str
    frame: pd.DataFrame
    attrs: dict[str, Any] = field(default_factory=dict)

    def __len__(self) -> int:  # pragma: no cover - 便于断言
        return len(self.frame)


class AuditAnalysis:
    """审计分析器：``AuditAnalysis.from_ledger(ledger)`` 构造，全部方法只读。"""

    def __init__(self, ledger: Any) -> None:
        self._ledger = ledger
        self._vouchers: pd.DataFrame = ledger.vouchers
        self._balances: pd.DataFrame = ledger.balances
        self._accounts: pd.DataFrame = ledger.accounts
        self._dir_map: dict[str, str] = self._build_direction_map()
        self._name_map: dict[str, str] = self._build_name_map()

    # ------------------------------------------------------------------ 构造 --
    @classmethod
    def from_ledger(cls, ledger: Any) -> "AuditAnalysis":
        return cls(ledger)

    def _build_direction_map(self) -> dict[str, str]:
        out: dict[str, str] = {}
        if self._accounts is None or self._accounts.empty:
            return out
        for _, r in self._accounts.iterrows():
            out[str(r.get("AccountCode", ""))] = str(r.get("Direction", "") or "")
        return out

    def _build_name_map(self) -> dict[str, str]:
        out: dict[str, str] = {}
        if self._accounts is None or self._accounts.empty:
            return out
        for _, r in self._accounts.iterrows():
            out[str(r.get("AccountCode", ""))] = str(r.get("AccountName", "") or "")
        return out

    # ------------------------------------------------------------------ 工具 --
    def _v(self) -> pd.DataFrame:
        """凭证明细（补齐缺失列，并派生**凭证主键**与期间列）。

        重要口径：本账套的 ``VoucherID`` 是**行级 ID**（每行唯一，2033 行即 2033 个值），
        不是凭证主键。真正的凭证标识是 ``(日期, 凭证字, 凭证号)`` —— 实测 475 张。
        所有"按凭证"的统计一律用派生列 ``_Vch``，不得再用 ``VoucherID``。
        """
        v = self._vouchers
        if v is None or v.empty:
            return pd.DataFrame(columns=["VoucherID", "VoucherType", "VoucherNumber", "Date",
                                         "ZY", "AccountCode", "AccountName", "JF", "DF",
                                         "OrderNumber", "WLHCode", "WLHName", "XMCode", "XMName",
                                         "_Vch", "_Period"])
        v = v.copy()
        for c in ("JF", "DF"):
            if c in v:
                v[c] = pd.to_numeric(v[c], errors="coerce").fillna(0.0)
        for c in ("VoucherType", "VoucherNumber", "AccountCode", "AccountName", "ZY",
                  "WLHCode", "WLHName", "XMCode", "XMName"):
            if c not in v:
                v[c] = ""
        if "Date" in v:
            v["Date"] = pd.to_datetime(v["Date"], errors="coerce")
        else:
            v["Date"] = pd.NaT
        v["_Period"] = v["Date"].dt.month.fillna(0).astype(int)
        v["_Vch"] = (
            v["Date"].dt.strftime("%Y%m%d").fillna("??????")
            + "|" + v["VoucherType"].astype(str) + "|" + v["VoucherNumber"].astype(str)
        )
        return v

    @staticmethod
    def _present(series: pd.Series) -> pd.Series:
        """非空判定（同时排除 None / NaN / 空串 / 字面量 'nan' / 'None'）。"""
        s = series.astype("object")
        return s.notna() & ~s.astype(str).str.strip().isin({"", "nan", "None", "NaT", "null"})

    def _leaf_codes(self) -> set[str]:
        """叶子科目编码集合。

        本账套 ``AccountBalance`` **同时包含父级与子级行**（父级值 = 子级之和），
        朴素前缀求和会**双计**（实测 1002 系求和 248,942.36 = 2 × 124,471.18）。
        所有金额汇总必须只取叶子科目。判定规则统一委托
        :meth:`~workbench.engine.semantics.LeafResolver.leaf_codes`，
        不在本模块重复实现。
        """
        b = self._bal()
        if b.empty or "AccountCode" not in b:
            return set()
        return LeafResolver.leaf_codes(b["AccountCode"])

    def _leaf_sub(self, prefix: str | tuple[str, ...] | None = None) -> pd.DataFrame:
        """取叶子科目子表（可选按前缀过滤）。"""
        b = self._bal()
        if b.empty:
            return b
        leaves = self._leaf_codes()
        sub = b[b["AccountCode"].astype(str).isin(leaves)]
        if prefix:
            prefixes = (prefix,) if isinstance(prefix, str) else prefix
            sub = sub[sub["AccountCode"].astype(str).str.startswith(prefixes)]
        return sub

    def _inventory_prefixes(self) -> tuple[str, ...]:
        """返回本账套适用的存货/生产成本前缀。

        旧制度的 5001/5301/5401 可表示生产成本、研发支出、工程施工；但在
        小企业会计准则下它们分别是主营业务收入/营业外收入/主营业务成本。
        因此不能按固定编码把损益科目纳入存货（2026-12 谊华实测缺陷）。
        优先按真实科目名称区分；无名称但已识别为小企业制度时，旧成本码
        也不纳入存货。无法判断的非资产段前缀保留并由后续勾稽显式暴露。
        """
        profit = self._profit_prefixes()
        family = (profit.get("_system") or ("",))[0]
        pl_prefixes = tuple(dict.fromkeys(profit.get("revenue", ()) + profit.get("expense", ())))
        production_names = re.compile(r"生产成本|制造费用|劳务成本|研发支出|工程施工|机械作业")
        pl_names = re.compile(r"收入|主营业务成本|其他业务成本|营业成本|税金及附加|营业外支出|所得税|费用")
        b = self._bal()
        out: list[str] = []
        for prefix in INVENTORY_PREFIXES:
            is_legacy_cost = prefix in {"5001", "5101", "5201", "5301", "5401"}
            if not is_legacy_cost:
                out.append(prefix)
                continue
            names: list[str] = []
            if not b.empty and "AccountCode" in b.columns:
                matched = b[b["AccountCode"].astype(str).str.startswith(prefix)]
                if "AccountName" in matched.columns:
                    names = [str(value) for value in matched["AccountName"].dropna().tolist() if str(value).strip()]
            # 真实名称优先于跨制度编码推断：5001 可能是主营业务收入或生产成本。
            if any(production_names.search(name) for name in names):
                out.append(prefix)
            elif any(pl_names.search(name) for name in names):
                continue
            elif any(prefix.startswith(other) or other.startswith(prefix) for other in pl_prefixes):
                continue
            elif family == "小企业会计准则":
                continue
            else:
                out.append(prefix)
        return tuple(out)

    def _sum_leaf(self, prefix: str | tuple[str, ...] | None, col: str) -> float:
        """对**叶子科目**求和指定列（避免父级+子级双计）。"""
        sub = self._leaf_sub(prefix)
        if sub.empty or col not in sub:
            return 0.0
        return float(pd.to_numeric(sub[col], errors="coerce").fillna(0).sum())

    def _extras(self, name: str) -> pd.DataFrame:
        """取附加实体（.ecpa 辅助核算层/原版分析结果）；不含则返回空表。

        其他入口（紧凑 JSONL / 国标 XML / .eadt）无此数据，调用方据此诚实降级。

        ``aux_balances``（.ecpa）与 ``wp_aux_balances``（.eadt 底稿库
        ``AccountBalanceItem``）**互为别名**：先取本名，空则取别名；取到后把
        列名归一为中文规范列，保证下游取数口径一致。
        """
        ex = getattr(self._ledger, "extras", None)
        if not isinstance(ex, dict):
            return pd.DataFrame()
        names = (name,)
        if name == "aux_balances":
            names = ("aux_balances", "wp_aux_balances")
        elif name == "wp_aux_balances":
            names = ("wp_aux_balances", "aux_balances")
        for key in names:
            frame = ex.get(key)
            if isinstance(frame, pd.DataFrame) and not frame.empty:
                return _normalize_aux_columns(frame) if key.startswith(("aux_", "wp_aux_")) else frame
        return pd.DataFrame()

    def _bal(self) -> pd.DataFrame:
        """科目余额表（浅拷贝）。"""
        b = self._balances
        if b is None or b.empty:
            return pd.DataFrame(columns=["AccountCode", "AccountName", "Direction"])
        return b.copy()

    def _code_prefix(self, code: Any) -> str:
        return str(code or "")

    # ================================================================== 1 凭证指标统计
    def voucher_statistics(self) -> AnalysisResult:
        """凭证指标统计：张数 / 分录行数 / 借贷合计 / 月度与凭证字分布 / 极值凭证。"""
        v = self._v()
        if v.empty:
            return AnalysisResult("凭证指标统计", pd.DataFrame(),
                                  {"notes": ["账套无凭证数据"]})

        grouped = v.groupby("_Vch", sort=False)
        sizes = grouped.size()
        jf_sum = grouped["JF"].sum()
        df_sum = grouped["DF"].sum()
        vch = pd.DataFrame({"分录数": sizes, "借方合计": jf_sum.round(2), "贷方合计": df_sum.round(2)})
        vch["金额"] = vch["借方合计"].round(2)
        vch = vch.reset_index().rename(columns={"_Vch": "凭证"})

        by_month = (v.groupby("_Period")
                     .agg(分录行数=("JF", "size"), 借方合计=("JF", "sum"), 贷方合计=("DF", "sum"))
                     .reset_index().rename(columns={"_Period": "月份"}))
        by_type = (v.groupby("VoucherType")
                    .agg(凭证数=("_Vch", "nunique"), 分录行数=("JF", "size"),
                         借方合计=("JF", "sum"), 贷方合计=("DF", "sum"))
                    .reset_index().rename(columns={"VoucherType": "凭证字"}))

        top = vch.sort_values("金额", ascending=False).head(5)[["凭证", "分录数", "金额"]]
        total_jf = float(v["JF"].sum())
        total_df = float(v["DF"].sum())

        frame = by_month
        attrs = {
            "凭证张数": int(v["_Vch"].nunique()),
            "分录行数": int(len(v)),
            "借方合计": round(total_jf, 2),
            "贷方合计": round(total_df, 2),
            "借贷平衡": abs(total_jf - total_df) < 0.005,
            "按凭证字": by_type.to_dict("records"),
            "金额最大凭证Top5": top.to_dict("records"),
            "notes": ["凭证主键 = 日期+凭证字+凭证号（源表 VoucherID 为行级 ID，不可用作凭证数）"],
        }
        if not attrs["借贷平衡"]:
            attrs["notes"].append(f"借贷不平：差额 {round(total_jf-total_df, 2)}")
        return AnalysisResult("凭证指标统计", frame, attrs)

    # ================================================================== 2 科目发生和频率分析
    def account_occurrence(self, min_count: int = 1) -> AnalysisResult:
        """科目发生和频率分析：各科目发生笔数、借贷发生额、净额与"每凭证出现率"。"""
        v = self._v()
        if v.empty:
            return AnalysisResult("科目发生和频率分析", pd.DataFrame(), {"notes": ["账套无凭证数据"]})
        if min_count < 1:
            raise AnalysisError("min_count 必须 >= 1")

        g = (v.groupby(["AccountCode", "AccountName"], dropna=False)
               .agg(发生笔数=("JF", "size"), 借方发生=("JF", "sum"), 贷方发生=("DF", "sum"))
               .reset_index())
        g["净发生额"] = (g["借方发生"] - g["贷方发生"]).round(2)
        g["借方发生"] = g["借方发生"].round(2)
        g["贷方发生"] = g["贷方发生"].round(2)
        n_vch = int(v["_Vch"].nunique()) or 1
        g["出现凭证数"] = (
            v.groupby(["AccountCode", "AccountName"])["_Vch"].nunique().values
        )
        g["频率(笔/凭证)"] = (g["发生笔数"] / g["出现凭证数"].replace(0, 1)).round(3)
        g = g.sort_values("发生笔数", ascending=False)
        g = g[g["发生笔数"] >= min_count]
        return AnalysisResult(
            "科目发生和频率分析", g,
            {"科目数": int(len(g)), "凭证总数": n_vch,
             "notes": ["净发生额 = 借方发生 − 贷方发生（正数表示借方净发生）"]},
        )

    # ================================================================== 3 对应科目发生和频率分析
    def correspondence_analysis(self, account: Optional[str] = None, top_n: int = 200) -> AnalysisResult:
        """对应科目发生和频率分析（借贷方科目配对矩阵）——审计查异常分录的核心工具。

        做法：同一 ``VoucherID`` 内，借方科目 × 贷方科目两两配对，
        统计配对数与配对金额（金额取两侧较小值，避免一借多贷时金额重复放大）。
        ``account`` 给定时只看该科目参与的配对（含其作为借方或贷方）。
        """
        v = self._v()
        if v.empty:
            return AnalysisResult("对应科目发生和频率分析", pd.DataFrame(), {"notes": ["账套无凭证数据"]})

        rows: list[dict[str, Any]] = []
        for _vid, grp in v.groupby("_Vch", sort=False):
            debits = grp[grp["JF"].abs() > 1e-9][["AccountCode", "AccountName", "JF"]]
            credits = grp[grp["DF"].abs() > 1e-9][["AccountCode", "AccountName", "DF"]]
            if debits.empty or credits.empty:
                continue
            for _, d in debits.iterrows():
                for _, c in credits.iterrows():
                    rows.append({
                        "借方科目": d["AccountCode"], "借方科目名": d["AccountName"],
                        "贷方科目": c["AccountCode"], "贷方科目名": c["AccountName"],
                        "配对金额": float(min(abs(d["JF"]), abs(c["DF"]))),
                    })
        if not rows:
            return AnalysisResult("对应科目发生和频率分析", pd.DataFrame(),
                                  {"notes": ["未发现借贷双向配对（可能凭证为单边或已过滤）"]})

        df = pd.DataFrame(rows)
        if account:
            acc = str(account)
            df = df[(df["借方科目"].astype(str).str.startswith(acc))
                    | (df["贷方科目"].astype(str).str.startswith(acc))]
            if df.empty:
                return AnalysisResult("对应科目发生和频率分析", pd.DataFrame(),
                                      {"notes": [f"科目 {acc} 未出现在任何配对中"]})

        agg = (df.groupby(["借方科目", "借方科目名", "贷方科目", "贷方科目名"], dropna=False)
                 .agg(配对次数=("配对金额", "size"), 配对金额=("配对金额", "sum"))
                 .reset_index())
        agg["配对金额"] = agg["配对金额"].round(2)
        agg = agg.sort_values(["配对次数", "配对金额"], ascending=False).head(top_n)
        return AnalysisResult(
            "对应科目发生和频率分析", agg,
            {"配对数": int(len(agg)), "过滤科目": account or "（全部）",
             "notes": ["配对金额取借/贷两侧较小值；一借多贷时用于识别主要对应关系"]},
        )

    # ================================================================== 4 凭证汇总分析
    def voucher_summary(self, top_n: int = 200) -> AnalysisResult:
        """凭证汇总分析：按凭证号汇总金额与分录数（定位大额/异常凭证）。"""
        v = self._v()
        if v.empty:
            return AnalysisResult("凭证汇总分析", pd.DataFrame(), {"notes": ["账套无凭证数据"]})
        g = (v.groupby(["_Vch", "VoucherType", "VoucherNumber"], dropna=False)
               .agg(日期=("Date", "min"), 摘要=("ZY", "first"), 分录数=("JF", "size"),
                    借方合计=("JF", "sum"), 贷方合计=("DF", "sum"))
               .reset_index().rename(columns={"_Vch": "凭证"}))
        g["日期"] = pd.to_datetime(g["日期"], errors="coerce").dt.strftime("%Y-%m-%d")
        g["借方合计"] = g["借方合计"].round(2)
        g["贷方合计"] = g["贷方合计"].round(2)
        total = int(len(g))
        g = g.sort_values("借方合计", ascending=False).head(top_n)
        return AnalysisResult("凭证汇总分析", g,
                              {"凭证数": total, "返回": int(len(g)),
                               "notes": ["按借方合计降序，用于定位大额凭证"]})

    # ================================================================== 5 账龄分析
    #
    #: 账龄档位（由新到旧），跨年递推时整体向后推一档
    _AGING_ORDER: tuple[str, ...] = tuple(b[0] for b in AGING_BUCKETS)

    def _aging_from_vouchers(self, v: pd.DataFrame, ref: pd.Timestamp) -> pd.DataFrame:
        """本条账龄（FIFO 冲销推定）：以借方为占用、贷方为清偿，按时间顺序冲销。

        返回列为 ``往来单位/科目/余额/分类/<各档位>``；无未清项时返回空表。

        口径约束：
        - 期末净余额为负的往来户不进正常分档，各档位置 0 并标记 ``负余额（不参与分档）``；
        - 正常户必须满足 ``Σ档位 == 余额``，否则抛 :class:`AnalysisError`
          （宁可显式失败，也不把差额藏进某个档位）。
        """
        sub = v[v["AccountCode"].astype(str).str.startswith(RECEIVABLE_PREFIXES)
                & self._present(v["WLHName"])].copy()
        if sub.empty:
            return pd.DataFrame()
        out: list[dict[str, Any]] = []
        for (wlh, acct), grp in sub.groupby([sub["WLHName"], sub["AccountCode"].astype(str).str[:4]]):
            bal = round(float((grp["JF"] - grp["DF"]).sum()), 2)
            if abs(bal) < 0.005:
                continue
            buckets = {b[0]: 0.0 for b in AGING_BUCKETS}
            row = {"往来单位": wlh, "科目": acct, "余额": bal, "分类": ""}
            if bal < -0.005:
                # 负余额（如预收/多付）不参与账龄分档，单列供人工复核
                row["分类"] = "负余额（不参与分档）"
                row.update({k: 0.0 for k in buckets})
                out.append(row)
                continue
            g = grp.sort_values("Date")
            open_items: list[list[Any]] = []  # [date, remaining]
            pending_credit = 0.0              # 先收款后开票：未匹配的贷方，冲减后续借方
            for _, r in g.iterrows():
                d = r["Date"]
                amt = float(r["JF"] - r["DF"])
                if amt > 0:
                    need = amt
                    if pending_credit > 1e-9:
                        use = min(pending_credit, need)
                        pending_credit = round(pending_credit - use, 2)
                        need = round(need - use, 2)
                    if need > 1e-9:
                        open_items.append([d, need])
                elif amt < 0:
                    need = -amt
                    while need > 1e-9 and open_items:
                        head = open_items[0]
                        use = min(head[1], need)
                        head[1] -= use
                        need -= use
                        if head[1] <= 1e-9:
                            open_items.pop(0)
                    if need > 1e-9:
                        # 无对应未清项（预收/多付）：留待后续借方冲减，不能丢弃
                        pending_credit = round(pending_credit + need, 2)
            for d, amt in open_items:
                if pd.isna(d):
                    buckets["1年以内"] += amt
                    continue
                days = (ref - pd.Timestamp(d)).days
                for label, upper in AGING_BUCKETS:
                    if upper is None or days <= upper:
                        buckets[label] += amt
                        break
            buckets = {k: round(val, 2) for k, val in buckets.items()}
            total = round(sum(buckets.values()), 2)
            if abs(total - bal) > 0.005:
                raise AnalysisError(
                    f"往来户「{wlh}」科目 {acct} 的账龄分档合计 {total:.2f} "
                    f"与期末余额 {bal:.2f} 不闭合（差 {round(total - bal, 2):.2f}）")
            row.update(buckets)
            out.append(row)
        return pd.DataFrame(out)

    def _roll_forward(self, prior: Any, current: pd.DataFrame) -> pd.DataFrame:
        """**跨年递推**（原版"基于上年的分析结果进行进一步递推"）。

        规则（可解释、确定性）：
        1. 上年各档位**整体后推一档**：1年以内→1-2年、1-2年→2-3年、2-3年→3年以上、3年以上保持；
        2. 与本年该往来户/科目的**余额**比较：
           - 余额**增加** → 增加额计入「1年以内」（本年新增未清）；
           - 余额**减少** → 从**最老**档位起依次冲减（先冲 3年以上，再 2-3 年…），
             符合"先清旧账"的常规结算习惯；
        3. 仅在上年、本年都出现过的往来户上递推；**本年新出现的往来户**按单年口径处理。

        分档完整性约束（防"负数档位"）：
        - 本年余额 ``<= 0.005`` 的往来户不参与冲减，各档位置 0 并单列（``负余额（不参与分档）``）；
        - 冲减不足（上年账龄合计 > 上年余额）时**不写负档位**，该户整体单列并标记
          ``递推异常（上年账龄大于上年余额）``，不计入档位合计；
        - 上年账龄本身含负档位属数据错误，直接抛 :class:`AnalysisError`。
        """
        prior_frame = self._normalize_prior(prior)
        if prior_frame is None or prior_frame.empty:
            return current

        shift = {self._AGING_ORDER[i]: self._AGING_ORDER[min(i + 1, len(self._AGING_ORDER) - 1)]
                 for i in range(len(self._AGING_ORDER))}
        prior_map: dict[tuple[str, str], dict[str, float]] = {}
        for _, r in prior_frame.iterrows():
            key = (str(r.get("往来单位", "")), str(r.get("科目", "")))
            buckets = {b: float(r.get(b, 0) or 0) for b in self._AGING_ORDER}
            for bucket, amount in buckets.items():
                if amount < -0.005:
                    raise AnalysisError(
                        f"上年账龄中往来户「{key[0]}」科目 {key[1]} 的档位「{bucket}」"
                        f"为负数 {amount:.2f}，数据不可用于递推")
            prior_map[key] = buckets

        cur_map: dict[tuple[str, str], float] = {}
        if current is not None and not current.empty:
            for _, r in current.iterrows():
                cur_map[(str(r["往来单位"]), str(r["科目"]))] = float(r.get("余额", 0) or 0)

        rows: list[dict[str, Any]] = []
        for key in set(prior_map) | set(cur_map):
            wlh, acct = key
            rolled = {b: 0.0 for b in self._AGING_ORDER}
            for b, amt in (prior_map.get(key) or {}).items():
                rolled[shift.get(b, b)] += amt
            rolled_total = sum(rolled.values())
            balance = cur_map.get(key, rolled_total if key in prior_map else 0.0)
            balance = round(balance, 2)
            row = {"往来单位": wlh, "科目": acct, "余额": balance, "分类": ""}
            if balance <= 0.005:
                # 负余额户（或已结平户）不参与冲减，档位一律为 0，避免"负数档位"
                row["分类"] = ("负余额（不参与分档）" if balance < -0.005
                              else "零余额（不参与分档）")
                row.update({b: 0.0 for b in self._AGING_ORDER})
                rows.append(row)
                continue
            delta = round(balance - rolled_total, 2)
            if delta > 0.005:
                rolled["1年以内"] = round(rolled["1年以内"] + delta, 2)
            elif delta < -0.005:
                need = -delta
                for b in reversed(self._AGING_ORDER):  # 从最老档开始冲减
                    if need <= 0.005:
                        break
                    use = min(rolled[b], need)
                    rolled[b] = round(rolled[b] - use, 2)
                    need = round(need - use, 2)
                if need > 0.005:
                    # 冲减不足：宁可整户单列，也不把缺口写成负的「1 年以内」
                    row["分类"] = "递推异常（上年账龄大于上年余额）"
                    row.update({b: 0.0 for b in self._AGING_ORDER})
                    rows.append(row)
                    continue
            row.update({b: round(v, 2) for b, v in rolled.items()})
            rows.append(row)
        return pd.DataFrame(rows)

    @staticmethod
    def _normalize_prior(prior: Any) -> Optional[pd.DataFrame]:
        """把上年账龄结果规整成 DataFrame（支持 DataFrame / 记录列表 / JSON 文件路径）。"""
        if prior is None:
            return None
        if isinstance(prior, pd.DataFrame):
            return prior
        if isinstance(prior, (str, Path)):
            p = Path(prior)
            if not p.exists():
                return None
            try:
                raw = json.loads(p.read_text(encoding="utf-8"))
            except json.JSONDecodeError:
                return None
            rows = raw.get("notes") if isinstance(raw, dict) else raw
            if isinstance(raw, dict) and "frame" in raw:
                rows = raw["frame"]
            return pd.DataFrame(rows) if rows else None
        if isinstance(prior, list):
            return pd.DataFrame(prior) if prior else None
        return None

    def _aging_current_from_aux(self) -> pd.DataFrame:
        """本年往来余额（**辅助核算余额表**口径）：往来对象 × 科目 → 期末余额。

        用于多年递推的"本年余额"输入——凭证无往来列时（.ecpa 常态）这是正解。
        仅取 客户 / 供应商 维度、叶子科目；返回列为 ``往来单位/科目/余额``。
        列名已由 :meth:`_extras` 归一；无「维度」列（如 .eadt 底稿库未给维度名）时
        不做维度筛选，直接按叶子科目取数。
        """
        aux = self._extras("aux_balances")
        if aux.empty or not {"项目名称", "科目编码", "期末余额"} <= set(aux.columns):
            return pd.DataFrame()
        sub = aux
        if "维度" in aux.columns:
            # 维度名随入口不同：.ecpa 为「客户/供应商」，.eadt 底稿库为
            # 「客户辅助帐/供应商辅助帐/往来单位」。按包含关系识别，避免漏取。
            dim = aux["维度"].astype(str)
            sub = aux[dim.str.contains("客户|供应商|往来", regex=True)].copy()
            if sub.empty:
                return pd.DataFrame()
        else:
            sub = aux.copy()
        leaves = self._leaf_codes()
        if leaves:
            sub = sub[sub["科目编码"].astype(str).isin(leaves)]
        if sub.empty:
            return pd.DataFrame()
        sub["余额"] = pd.to_numeric(sub["期末余额"], errors="coerce").fillna(0)
        g = (sub.groupby(["项目名称", "科目编码"], dropna=False)["余额"].sum()
                .reset_index().rename(columns={"项目名称": "往来单位", "科目编码": "科目"}))
        g["余额"] = g["余额"].round(2)
        return g[g["余额"].abs() >= 0.005].reset_index(drop=True)

    def _finalize_aging(self, df: pd.DataFrame, attrs: dict[str, Any], *,
                        balance_col: str = "余额",
                        source: str = "computed") -> AnalysisResult:
        """账龄三种口径的**统一收尾**：档位非负、闭合校验、负余额单列统计。

        闭合校验：按科目比较 ``Σ档位`` 与 ``Σ正余额（余额>0）``，全部差值 ≤0.005
        记「通过」；否则记「失败（科目：差 X）」并把 ``可用`` 置 False。
        ``可用=False`` 时明确写出「不得用于坏账计提/底稿」，避免下游误采信。

        ``source="stored"``（原版 ex_Aging）：负档位属**源数据缺陷**，保留原值供核对并标
        ``可用=False``；``source="computed"``（本引擎 FIFO / 递推）：负档位说明算法有缺陷，
        直接抛 :class:`AnalysisError`。
        """
        frame = df.copy() if isinstance(df, pd.DataFrame) else pd.DataFrame()
        attrs = dict(attrs or {})
        notes = list(attrs.get("notes") or [])
        attrs["notes"] = notes
        attrs.setdefault("负余额户数", 0)
        attrs.setdefault("负余额合计", 0.0)
        attrs.setdefault("负余额户", [])
        evidence_strength, finalizable = _aging_evidence(
            str(attrs.get("口径") or ""), source)
        attrs["evidence_strength"] = evidence_strength
        # 默认不可定案：只有数据可用且口径允许时，才在收尾处置 True
        attrs["can_finalize"] = False

        if frame.empty:
            attrs["平衡校验"] = "不可校验（无数据）"
            attrs["可用"] = False
            return AnalysisResult("账龄分析", frame, attrs)

        if balance_col not in frame.columns:
            attrs["平衡校验"] = "不可校验（无余额列）"
            attrs["可用"] = False
            notes.append("账龄结果缺余额列，无法做闭合校验，不得用于坏账计提/底稿")
            return AnalysisResult("账龄分析", frame, attrs)

        try:
            mapping = _bucket_columns(frame)
        except AnalysisError:
            attrs["平衡校验"] = "不可校验（未知档位结构）"
            attrs["可用"] = False
            notes.append("账龄档位列无法识别，无法做闭合校验，不得用于坏账计提/底稿")
            return AnalysisResult("账龄分析", frame, attrs)

        bucket_cols = list(mapping.values())
        values = frame[bucket_cols].apply(pd.to_numeric, errors="coerce").fillna(0.0)
        balance = pd.to_numeric(frame[balance_col], errors="coerce").fillna(0.0)
        frame[balance_col] = balance.round(2)
        neg_mask = balance < -0.005
        # 负余额户不参与账龄分档，其档位（原版 ex_Aging 可能为负）不参与「负档位」判定
        normal = ~neg_mask
        negative = values.loc[normal] < -0.005
        negative_found = bool(negative.to_numpy().any())
        if negative_found:
            row_index, col_index = negative.to_numpy().nonzero()
            first_row = int(row_index[0])
            first_col = bucket_cols[int(col_index[0])]
            who = ""
            for key in ("往来单位", "对象名称", "科目"):
                if key in frame.columns:
                    who = str(frame.loc[normal].iloc[first_row].get(key) or "")
                    break
            detail = (f"{who} 的「{first_col}」= "
                      f"{float(values.loc[normal].iloc[first_row][first_col]):.2f}")
            if source != "stored":
                raise AnalysisError(f"账龄档位出现负值：{detail}，分档结果不可用")
            attrs["平衡校验"] = f"失败（源数据档位为负：{int(negative.to_numpy().sum())} 处）"
            attrs["可用"] = False
            notes.append(f"原版账龄结果自身含负档位（{detail}），属源数据缺陷；"
                         "已保留原值供核对，不得直接用于坏账计提/底稿")
        frame[bucket_cols] = values

        neg_rows: list[dict[str, Any]] = []
        for _, r in frame[neg_mask].iterrows():
            neg_rows.append({
                "往来单位": str(r.get("往来单位") or r.get("对象名称") or ""),
                "科目": str(r.get("科目") or r.get("科目键") or r.get("科目编码") or ""),
                "余额": round(float(r[balance_col]), 2),
            })
        attrs["负余额户数"] = int(len(neg_rows))
        attrs["负余额合计"] = round(float(balance[neg_mask].sum()), 2)
        attrs["负余额户"] = neg_rows[:500]

        normal_frame = frame.loc[normal]
        bucket_sum = normal_frame[bucket_cols].sum(axis=1)
        positive = balance.loc[normal].clip(lower=0)
        group_col = next((c for c in ("科目", "科目键", "科目编码") if c in normal_frame.columns), None)
        if group_col:
            compare = (pd.DataFrame({"k": normal_frame[group_col].astype(str),
                                     "档位合计": bucket_sum, "正余额": positive})
                       .groupby("k", sort=False)[["档位合计", "正余额"]].sum())
        else:
            compare = pd.DataFrame({"档位合计": [float(bucket_sum.sum())],
                                    "正余额": [float(positive.sum())]},
                                   index=["（全部）"])
        diff = compare["档位合计"] - compare["正余额"]
        failed = diff[diff.abs() > 0.005]
        if len(failed):
            detail = "；".join(f"{k} 差 {round(float(v), 2):.2f}"
                              for k, v in list(failed.items())[:5])
            attrs["平衡校验"] = f"失败（科目：{detail}）"
            attrs["可用"] = False
            notes.append("账龄分档合计与正余额不闭合，不得用于坏账计提/底稿")
        else:
            if not negative_found:
                attrs["平衡校验"] = "通过"
            attrs["可用"] = not negative_found
            attrs["can_finalize"] = bool(finalizable and not negative_found)
        return AnalysisResult("账龄分析", frame, attrs)

    def _aging_from_stored(self, stored: pd.DataFrame) -> AnalysisResult:
        """把原版 ``ex_Aging`` 结果整表呈现（列名保真 + 设置说明，不臆测分档语义）。"""
        keep = [c for c in ("KeyID", "Code", "sName", "QC", "QM", "F1", "F2", "F3", "F4",
                            "JFFS", "DFFS", "F5", "F6", "F7", "F8", "F9", "F10")
                if c in stored.columns]
        df = stored[keep].rename(columns={
            "KeyID": "科目键", "Code": "对象编码", "sName": "对象名称",
            "QC": "期初余额", "QM": "期末余额", "JFFS": "借方发生", "DFFS": "贷方发生",
        }).reset_index(drop=True)
        setup = self._extras("aging_setup")
        setup_txt = "；".join(f"{r['KeyID']}={r['KeyValue']}" for _, r in setup.iterrows()) \
            if not setup.empty else "（无）"
        notes = ["数据源：账套存储的**原版「账龄分析」结果表** ex_Aging（原版运行后落库）",
                 "F1–F4 按原版列序映射为「1年以内 / 1-2年 / 2-3年 / 3年以上」，"
                 "用于闭合校验与坏账测算；F5–F10 原样保留、不参与",
                 "库中未声明各档边界，故该映射为**按原版列序推定**，须与上年度底稿口径核对"]
        fcols = [c for c in ("F1", "F2", "F3", "F4") if c in df.columns]
        if fcols and "期末余额" in df.columns:
            s = df[fcols].apply(pd.to_numeric, errors="coerce").fillna(0).sum(axis=1)
            diff = (s - pd.to_numeric(df["期末余额"], errors="coerce").fillna(0)).abs()
            notes.append(f"观测：F1–F4 合计与期末余额不一致的行数 {int((diff > 0.01).sum())}/{len(df)}")
        return self._finalize_aging(
            df, {"口径": "原版存储结果（ex_Aging）", "对象数": int(len(df)),
                 "原版设置": setup_txt, "notes": notes},
            balance_col="期末余额", source="stored")

    def aging_analysis(self, as_of: Optional[date] = None,
                       prior_aging: Any = None, use_stored: bool = True) -> AnalysisResult:
        """账龄分析：按**往来对象**对应收/应付科目余额分账龄区间。

        三种口径（优先级自上而下）：
        1. **多年递推**（``prior_aging`` 给定且有效）：以上年账龄为基础整体推档，再按本年
           余额增减调整（官方手册：多年数据库时"系统的算法会基于上年的分析结果进行进一步递推"）。
           本年余额优先取**辅助核算余额表**（客户/供应商），无则回退凭证 FIFO。
        2. **原版存储结果**（账套含 ``ex_Aging``，``use_stored=True``）：直接呈现原版
           「账龄分析」已存库的结果及其设置（``ex_AgeSetup``）——最忠实的口径。
        3. **单年 FIFO 推定**：仅凭本账套凭证，按时间顺序 FIFO 冲销推定。

        缺该维度时**显式降级**（返回空 + 原因），不以科目汇总冒充往来账龄。
        """
        # ---- 口径 1：多年递推 ----
        if prior_aging is not None:
            prior_frame = self._normalize_prior(prior_aging)
            if prior_frame is None or prior_frame.empty:
                return self._finalize_aging(
                    pd.DataFrame(),
                    {"口径": "多年递推", "notes": ["上年度账龄为空或无法读取，无法递推"]})
            current = self._aging_current_from_aux()
            src = "辅助核算余额表"
            if current.empty:
                v = self._v()
                if not v.empty and bool(self._present(v["WLHName"]).any()):
                    ref = pd.Timestamp(as_of) if as_of else (
                        v["Date"].max() if v["Date"].notna().any() else pd.Timestamp.today())
                    current = self._aging_from_vouchers(v, ref)
                    src = "凭证 FIFO"
            if current.empty:
                return self._finalize_aging(
                    pd.DataFrame(),
                    {"口径": "多年递推",
                     "notes": ["本年度无可用于递推的往来余额（账套无辅助核算往来层，凭证亦无往来列）"]})
            df = self._roll_forward(prior_frame, current)
            if df is None or df.empty:
                return self._finalize_aging(
                    pd.DataFrame(),
                    {"口径": "多年递推", "notes": ["递推结果为空（往来户余额均已冲平）"]})
            df = df.sort_values("余额", ascending=False).reset_index(drop=True)
            return self._finalize_aging(
                df,
                {"往来户数": int(len(df)),
                 "口径": "多年递推（以上年账龄为基础整体推档，按本年余额增减调整）",
                 "本年余额来源": src, "上年往来户数": int(len(prior_frame)),
                 "计提比例": DEFAULT_BAD_DEBT_RATES,
                 "notes": ["递推规则：上年档位整体后推一档；余额增加额计入 1 年以内，减少额自最老档位起冲减"]},
            )

        # ---- 口径 2：原版存储结果 ----
        # 存储结果没有随请求变化的基准日参数。显式 as_of 时必须进入可生效的
        # FIFO 分支；不能把同一 ex_Aging 旧结果换个日期返回（静默忽略参数）。
        stored = self._extras("aging_result")
        if use_stored and as_of is None and not stored.empty:
            return self._aging_from_stored(stored)

        # ---- 口径 3：单年 FIFO 推定 ----
        v = self._v()
        if v.empty:
            return self._finalize_aging(
                pd.DataFrame(), {"口径": "单年 FIFO 推定", "notes": ["账套无凭证数据"]})
        if not bool(self._present(v["WLHName"]).any()):
            # 降级原因必须与**实有数据**一致：本账套可能**有**辅助核算层，只是它只到"对象×科目余额"，
            # 没有逐笔发生日期，故无法做 FIFO 分档。若笼统说"账套无辅助核算往来层"，
            # 与 extras.aux_balances 实有数据矛盾（实测：Excel 备份入口/无锡欧盟 .ecpa 均已有该层）。
            aux = self._extras("aux_balances")
            if not aux.empty:
                notes = [
                    "本账套辅助核算（extras.aux_balances）只含「对象 × 科目的期初 / 借贷发生 / 期末余额」，"
                    "无逐笔发生日期，无法按 FIFO 推定账龄分档",
                    "原版「账龄分析」来自接口导入的逐笔往来余额或已落库的 ex_Aging 结果表；"
                    "本账套两者均未包含，故如实降级（不以余额推算冒充账龄分档）",
                    "如需按对象的往来余额，请用「往来户总帐 / 往来户明细帐」——该口径本账套已有数据",
                ]
            else:
                notes = [
                    "账套既无辅助核算往来层（extras.aux_balances 缺失），"
                    "凭证明细亦无往来单位（WLHName 全空），无法按往来户分账龄",
                    "原版依赖接口导入的往来辅助核算数据；本项目该账套未包含该维度",
                ]
            if as_of is not None:
                notes.insert(0, f"请求基准日 {as_of.isoformat()} 未用于存储账龄结果；该日期的 FIFO 重算缺少往来维度")
            return self._finalize_aging(
                pd.DataFrame(), {"口径": "单年 FIFO 推定", "基准日": as_of.isoformat() if as_of else None,
                                  "notes": notes})
        ref = pd.Timestamp(as_of) if as_of else (
            v["Date"].max() if v["Date"].notna().any() else pd.Timestamp.today())
        df = self._aging_from_vouchers(v, ref)
        if df is None or df.empty:
            return self._finalize_aging(
                pd.DataFrame(),
                {"口径": "单年 FIFO 推定", "notes": ["往来户余额均已冲平，无未清项"]})
        df = df.sort_values("余额", ascending=False).reset_index(drop=True)
        return self._finalize_aging(
            df,
            {"往来户数": int(len(df)), "基准日": str(ref.date()), "口径": "单年 FIFO 推定",
             "计提比例": DEFAULT_BAD_DEBT_RATES,
             "notes": ["账龄按 FIFO 冲销推定；原版以接口的逐笔往来余额为准，二者在无逐笔余额时可能存在差异"]},
        )

    # ================================================================== 6 坏账准备分析
    @staticmethod
    def _policy_rates(raw: Any) -> dict[str, float]:
        """把账套坏账政策（DataFrame / list[dict]）解析为「档位 → 比例」。

        兼容列名：档位/账龄/区间 + 比例/计提比例/rate；比例 >1 视为百分数
        （如 ``5`` → ``5%``）。无法识别的行直接忽略，宁缺勿错配。
        """
        if raw is None:
            return {}
        try:
            frame = raw if isinstance(raw, pd.DataFrame) else pd.DataFrame(raw)
        except (ValueError, TypeError):
            return {}
        if frame.empty:
            return {}
        label_col = next((c for c in ("档位", "账龄", "区间", "名称") if c in frame.columns), None)
        rate_col = next((c for c in ("比例", "计提比例", "rate", "Rate") if c in frame.columns), None)
        if label_col is None or rate_col is None:
            return {}
        out: dict[str, float] = {}
        for _, r in frame.iterrows():
            label = str(r.get(label_col) or "").strip()
            label = _BUCKET_CODE_MAP.get(label.upper(), label)
            if label not in {b[0] for b in AGING_BUCKETS}:
                continue
            value = pd.to_numeric(r.get(rate_col), errors="coerce")
            if pd.isna(value):
                continue
            rate = float(value)
            if rate > 1:          # 百分数写法：5 → 0.05
                rate = rate / 100.0
            out[label] = rate
        return out

    def _bad_debt_rates(self, rates: Optional[dict[str, float]]) -> tuple[dict[str, float], str]:
        """计提比例的来源优先级：入参 → 账套坏账政策 → 审慎默认档。"""
        if rates:
            return {str(k): float(v) for k, v in rates.items()}, "参数"
        extras = getattr(self._ledger, "extras", {}) or {}
        policy = self._policy_rates(extras.get("bad_debt_policy") if isinstance(extras, dict) else None)
        if policy:
            return policy, "账套坏账政策（bad_debt_policy）"
        return dict(DEFAULT_BAD_DEBT_RATES), "默认档（审慎）"

    def _ledger_accounting_standard(self) -> str:
        """从账套快照取项目适用会计制度；无则返回空串（交由 policy 取保守值）。"""
        snapshot = getattr(self._ledger, "snapshot", None)
        if isinstance(snapshot, dict):
            return str(snapshot.get("accounting_standard") or "")
        return str(getattr(snapshot, "accounting_standard", "") or "")

    def bad_debt_provision(self, rates: Optional[dict[str, float]] = None,
                           *, prior_aging: Any = None,
                           accounting_standard: Optional[str] = None) -> AnalysisResult:
        """坏账准备分析：按账龄计提比例测算应计提坏账准备，并与账面坏账准备比较。

        - 计提比例：入参 → ``extras['bad_debt_policy']`` → :data:`DEFAULT_BAD_DEBT_RATES`；
        - 档位列通过 :func:`_bucket_columns` 映射（中文档位或原版 ``F1``–``F4``），
          无法识别时抛 :class:`AnalysisError`，不静默按 0 计提；
        - 金额 ``clip(lower=0)``，只对**正余额**户计提；
        - 单年推定口径（``"单年" in 口径``）不可用于定案，``可用于定案`` 明确为 False；
        - ``制度适用`` 说明该会计制度下坏账准备的计提义务，以及「测算数是否等于审计
          调整」；《小企业会计准则》不计提坏账准备，未计提不构成错报。
        """
        if accounting_standard is None:
            accounting_standard = self._ledger_accounting_standard()
        policy = bad_debt_policy(accounting_standard)
        policy_attr = {
            "标准": policy.standard or "未识别",
            "requires_provision_account": policy.requires_provision_account,
            "estimate_is_adjustment": policy.estimate_is_adjustment,
            "basis": policy.basis,
            "note": policy.note,
        }
        policy_notes: list[str] = []
        if policy.standard == "小企业会计准则":
            policy_notes.append(
                "适用《小企业会计准则》：不计提坏账准备，未计提不构成错报，"
                "本测算仅供分析，不得列为审计调整")
        rate_map, rate_source = self._bad_debt_rates(rates)
        aging = self.aging_analysis(prior_aging=prior_aging)
        book = self._sum_leaf("1231", "QMYE")
        caliber = str(aging.attrs.get("口径") or "")
        low_confidence = "单年" in caliber
        confidence = "低（单年推定）" if low_confidence else "较高（多年递推/原版存储）"
        base_attrs: dict[str, Any] = {
            "口径": caliber or "（未知）",
            "测算可信度": confidence,
            "可用于定案": not low_confidence,
            "比例来源": rate_source,
            "计提比例": rate_map,
            "账面坏账准备(1231期末)": round(book, 2),
            "制度适用": policy_attr,
        }
        if aging.frame.empty:
            notes = ["账龄分析不可用（缺往来单位维度），无法按账龄测算应计提数"]
            notes.extend(policy_notes)
            notes.extend(aging.attrs.get("notes", []))
            if low_confidence:
                notes.append("单年推定口径不得作为定案计提数，需上年度账龄递推或人工复核")
            return AnalysisResult(
                "坏账准备分析", pd.DataFrame(),
                {**base_attrs, "档位映射": {}, "notes": notes},
            )

        if aging.attrs.get("可用") is False:
            # 账龄未通过闭合校验（含原版源数据负档位）：拒绝给出计提结论，不输出合计值
            notes = [f"账龄结果不可用（{aging.attrs.get('平衡校验') or '未通过校验'}），"
                     "本测算不出具应计提数；请先核对账龄再重跑"]
            notes.extend(policy_notes)
            notes.extend(aging.attrs.get("notes", []))
            return AnalysisResult(
                "坏账准备分析", pd.DataFrame(),
                {**base_attrs, "档位映射": {}, "可用于定案": False,
                 "测算可信度": "不可用（账龄未通过校验）", "notes": notes},
            )

        df = aging.frame.copy()
        mapping = _bucket_columns(df)   # 无法识别档位 → AnalysisError
        balance_col = "余额" if "余额" in df.columns else (
            "期末余额" if "期末余额" in df.columns else None)
        if balance_col is None:
            raise AnalysisError("账龄结果缺余额列，无法确定哪些往来户应计提坏账准备")
        balance = pd.to_numeric(df[balance_col], errors="coerce").fillna(0.0)
        positive = balance > 0.005

        provision = pd.Series(0.0, index=df.index)
        for label, column in mapping.items():
            rate = float(rate_map.get(label, 0.0) or 0.0)
            base = pd.to_numeric(df[column], errors="coerce").fillna(0.0).clip(lower=0)
            provision = provision + base * rate
        provision = provision.where(positive, 0.0).round(2)
        df["测算坏账准备"] = provision
        total = float(provision.sum())

        notes = []
        notes.extend(policy_notes)
        if rate_source.startswith("默认档"):
            notes.append("计提比例取自审慎默认档，**须按被审计单位会计政策替换后重新运行**")
        if low_confidence:
            notes.append("账龄为单年推定口径：不得作为定案计提数，需上年度账龄递推或人工复核")
            notes.append("若确需在底稿列示，只能作为参考值并注明口径，不得写入正式「应计提」栏")
        if aging.attrs.get("平衡校验") not in (None, "通过"):
            notes.append(f"账龄闭合校验未通过（{aging.attrs.get('平衡校验')}），测算结果仅供参考")
        return AnalysisResult(
            "坏账准备分析", df,
            {**base_attrs, "档位映射": mapping,
             "测算应计提合计": round(total, 2),
             "差异(应计提−账面)": round(total - book, 2),
             "notes": notes},
        )

    # ================================================================== 7 余额红字分析
    def red_balance_analysis(self) -> AnalysisResult:
        """余额红字分析：找出余额落在**异常方向**的科目（如资产出现贷方余额）。"""
        b = self._bal()
        if b.empty:
            return AnalysisResult("余额红字分析", pd.DataFrame(), {"notes": ["账套无余额数据"]})
        rows: list[dict[str, Any]] = []
        for _, r in b.iterrows():
            code = str(r.get("AccountCode", ""))
            direction = str(r.get("Direction", "") or self._dir_map.get(code, ""))
            qm = pd.to_numeric(r.get("QMYE", 0), errors="coerce")
            qm = 0.0 if pd.isna(qm) else float(qm)
            if abs(qm) < 0.005:
                continue
            is_debit_acct = "借" in direction
            abnormal = (qm < 0) if is_debit_acct else (qm < 0)
            # 自然方向正值口径下：任何负余额都是"落异常方向"
            if abnormal:
                rows.append({
                    "科目": code, "科目名": r.get("AccountName", ""), "配置方向": direction,
                    "期末余额": round(qm, 2), "期初余额": round(float(pd.to_numeric(r.get("QCYE", 0), errors="coerce") or 0), 2),
                    "异常类型": "借方科目呈贷方余额" if is_debit_acct else "贷方科目呈借方余额",
                })
        df = pd.DataFrame(rows)
        if df.empty:
            return AnalysisResult("余额红字分析", df,
                                  {"异常科目数": 0, "notes": ["未发现余额落异常方向的科目"]})
        df = df.sort_values("期末余额")
        return AnalysisResult("余额红字分析", df,
                              {"异常科目数": int(len(df)),
                               "notes": ["余额口径为自然方向正值；负数即表示落异常方向"]})

    # ================================================================== 8 固定资产累计折旧分析
    def depreciation_analysis(self) -> AnalysisResult:
        """固定资产累计折旧分析：原值/累计折旧的期初期末与本年计提，及新旧率。"""
        b = self._bal()
        if b.empty:
            return AnalysisResult("固定资产累计折旧分析", pd.DataFrame(), {"notes": ["账套无余额数据"]})
        out: list[dict[str, Any]] = []
        for prefix, label in ((FA_PREFIX, "固定资产原值"), (FA_DEP_PREFIX, "累计折旧")):
            sub = self._leaf_sub(prefix)  # 仅叶子科目，避免父级+子级双计
            if sub.empty:
                continue
            qc = float(pd.to_numeric(sub.get("QCYE"), errors="coerce").fillna(0).sum())
            qm = float(pd.to_numeric(sub.get("QMYE"), errors="coerce").fillna(0).sum())
            jf = float(pd.to_numeric(sub.get("LJJF"), errors="coerce").fillna(0).sum())
            df_ = float(pd.to_numeric(sub.get("LJDF"), errors="coerce").fillna(0).sum())
            out.append({"项目": label, "期初余额": round(qc, 2), "期末余额": round(qm, 2),
                        "本年借方": round(jf, 2), "本年贷方": round(df_, 2),
                        "本年净变动": round(qm - qc, 2)})
        if not out:
            return AnalysisResult("固定资产累计折旧分析", pd.DataFrame(),
                                  {"notes": ["账套无 1601/1602 科目数据"]})
        df = pd.DataFrame(out)
        orig = next((r for r in out if r["项目"] == "固定资产原值"), None)
        dep = next((r for r in out if r["项目"] == "累计折旧"), None)
        attrs: dict[str, Any] = {"notes": []}
        if orig and dep and orig["期末余额"]:
            attrs["期末账面净值"] = round(orig["期末余额"] - dep["期末余额"], 2)
            attrs["累计折旧率"] = round(dep["期末余额"] / orig["期末余额"], 4)
        else:
            attrs["notes"].append("缺原值或累计折旧数据，无法计算折旧率")
        return AnalysisResult("固定资产累计折旧分析", df, attrs)

    # ================================================================== 9 销售收入成本分析
    def _profit_prefixes(self) -> dict[str, tuple[str, ...]]:
        """按账套**实际科目命名**选损益前缀族 ``{revenue, cost, expense}``。

        不用"制度 marker 打分"——它会误判（实测华泰紧凑账套收入 6001/成本 6401
        属企业会计准则，marker 打分却误选民非），一旦制度错则损益前缀随之取空。
        改用 :func:`accounting_standard.pick_profit_family`：按各候选族的前缀命中数
        裁决，数据驱动、确定性强。返回值附带 ``_family``（族名）供结果标注。
        """
        from workbench.accounting_standard import pick_profit_family

        a = self._accounts
        codes = list(a["AccountCode"]) if (a is not None and not a.empty) else list(self._bal().get("AccountCode", []))
        family, prefixes = pick_profit_family(codes)
        out: dict[str, tuple[str, ...]] = dict(prefixes)
        out["_system"] = (str(family),)  # type: ignore[assignment]
        return out

    def sales_cost_analysis(self) -> AnalysisResult:
        """销售收入成本分析：分月收入/成本与毛利率（按**账套所属制度**的损益科目前缀）。"""
        b = self._bal()
        if b.empty:
            return AnalysisResult("销售收入成本分析", pd.DataFrame(), {"notes": ["账套无余额数据"]})
        pref = self._profit_prefixes()
        rev_pref, cost_pref = pref["revenue"], pref["cost"]
        system = (pref.get("_system") or ("",))[0]

        def _monthly(prefixes: tuple[str, ...]) -> list[float]:
            sub = self._leaf_sub(prefixes) if prefixes else pd.DataFrame()  # 仅叶子，避免双计
            vals: list[float] = []
            for m in range(1, 13):
                col = f"J{m}"
                v = float(pd.to_numeric(sub.get(col), errors="coerce").fillna(0).sum()) if (col in sub and not sub.empty) else 0.0
                vals.append(round(v, 2))
            return vals

        rev = _monthly(rev_pref)
        cost = _monthly(cost_pref)
        if not any(rev) and not any(cost):
            return AnalysisResult(
                "销售收入成本分析", pd.DataFrame(),
                {"制度": system, "收入前缀": "/".join(rev_pref), "成本前缀": "/".join(cost_pref),
                 "notes": ["按当前制度的前缀未取到收入/成本发生额（可能科目编码非标准或本年为 0）"]},
            )
        df = pd.DataFrame({"月份": list(range(1, 13)), "营业收入": rev, "营业成本": cost})
        df["毛利"] = (df["营业收入"] - df["营业成本"]).round(2)
        df["毛利率"] = (df["毛利"] / df["营业收入"].replace(0, float("nan"))).round(4)
        tr, tc = sum(rev), sum(cost)
        return AnalysisResult(
            "销售收入成本分析", df,
            {"制度": system, "收入前缀": "/".join(rev_pref), "成本前缀": "/".join(cost_pref),
             "营业收入合计": round(tr, 2), "营业成本合计": round(tc, 2),
             "毛利合计": round(tr - tc, 2),
             "毛利率": round((tr - tc) / tr, 4) if tr else None,
             "notes": ["收入/成本按**当前制度**的损益科目前缀取借方发生额（收入为贷方科目的，以借方负数体现）",
                       "取数仅限叶子科目，避免父级+子级双计"]},
        )

    # ================================================================== 10 费用/利润科目发生额明细表
    def expense_profit_detail(self) -> AnalysisResult:
        """费用/利润科目发生额明细表：损益类科目**逐月发生额**明细（按制度取前缀）。

        每行一个科目，列为 1–12 月借方发生、本年累计借方/贷方、净发生（借−贷），
        并标注「类别」（收入/成本/费用）——类别由**账套所属会计制度**的损益前缀判定
        （民非收入在 4xxx、费用在 5xxx；小企业收入 5001、成本 5401、费用 5601…）。

        月发生额取自余额表 ``J1..J12`` / ``D1..D12``（发生额口径）。**注意**：损益类科目
        年末结转到本年利润/净资产，会使借贷累计相等、净发生趋零——这是账面口径，
        不等于经营口径的发生额。
        """
        b = self._bal()
        if b.empty:
            return AnalysisResult("费用/利润科目发生额明细表", pd.DataFrame(), {"notes": ["账套无余额数据"]})
        pref = self._profit_prefixes()
        system = (pref.get("_system") or ("",))[0]
        groups = [("收入", pref["revenue"]), ("成本", pref["cost"]), ("费用", pref["expense"])]
        all_prefixes = tuple(p for _k, ps in groups for p in (ps or ()))

        def _category(code: str) -> str:
            c = str(code)
            for label, ps in groups:
                if ps and c.startswith(tuple(ps)):
                    return label
            return "其他损益"

        sub = self._leaf_sub(all_prefixes) if all_prefixes else pd.DataFrame()
        if sub.empty:
            return AnalysisResult("费用/利润科目发生额明细表", pd.DataFrame(),
                                  {"制度": system, "notes": ["按当前制度的损益前缀未取到科目（或均为零发生）"]})
        rows: list[dict[str, Any]] = []
        for _, r in sub.iterrows():
            jf = float(pd.to_numeric(r.get("LJJF", 0), errors="coerce") or 0)
            df_ = float(pd.to_numeric(r.get("LJDF", 0), errors="coerce") or 0)
            if abs(jf) < 0.005 and abs(df_) < 0.005:
                continue
            code = str(r.get("AccountCode", ""))
            rec: dict[str, Any] = {"科目": code, "科目名": r.get("AccountName", ""),
                                   "类别": _category(code)}
            for m in range(1, 13):
                rec[f"{m}月借"] = round(float(pd.to_numeric(r.get(f"J{m}"), errors="coerce") or 0), 2)
                rec[f"{m}月贷"] = round(float(pd.to_numeric(r.get(f"D{m}"), errors="coerce") or 0), 2)
            rec["本年借方"] = round(jf, 2)
            rec["本年贷方"] = round(df_, 2)
            rec["净发生"] = round(jf - df_, 2)
            rows.append(rec)
        if not rows:
            return AnalysisResult("费用/利润科目发生额明细表", pd.DataFrame(),
                                  {"制度": system, "notes": ["损益类科目均为零发生"]})
        df = pd.DataFrame(rows)
        df["_abs"] = df["净发生"].abs()
        df = df.sort_values(["类别", "_abs"], ascending=[True, False]).drop(columns="_abs").reset_index(drop=True)
        return AnalysisResult("费用/利润科目发生额明细表", df,
                              {"制度": system, "科目数": int(len(df)),
                               "类别分布": {k: int((df["类别"] == k).sum()) for k in df["类别"].unique()},
                               "notes": ["类别由账套所属会计制度的损益前缀判定",
                                         "净发生 = 本年借方 − 本年贷方；损益结转会使借贷相等、净发生趋零（账面口径）"]})

    # ================================================================== 11 分月科目发生及余额表
    def monthly_movement(self, level: int = 1) -> AnalysisResult:
        """分月科目发生及余额表：按科目级次汇总各月借贷发生与期末余额。

        数据源选择（实测教训）
        ----------------------
        优先用**凭证日期**归集各月发生额：国标文本接口（``KMYE``）常把全年发生额
        放在唯一期间 ``01``（年度汇总），此时余额表的 ``J1/D1`` 是**全年数**而非
        1 月数。原实现直接读 ``J{m}/D{m}``，会把全年金额整体渲染成"1 月发生"，
        2–12 月为 0，误导性极强（实测某客户账套 1 月"发生"1,985 万＝全年收入）。

        仅当账套无凭证（或凭证日期全不可解析）时，才回退到余额表 ``J/D`` 列，
        并在 ``notes`` 中显式标明"月度口径不可用，金额可能落在 1 月"。
        """
        b = self._bal()
        if b.empty:
            return AnalysisResult("分月科目发生及余额表", pd.DataFrame(), {"notes": ["账套无余额数据"]})
        if level < 1:
            raise AnalysisError("level 必须 >= 1")
        width = 4 * level
        src = self._leaf_sub(None)  # 仅叶子科目，避免父级与子级在同一组内双计
        sub = src[src["AccountCode"].astype(str).str.len() >= width].copy()
        if sub.empty:
            return AnalysisResult("分月科目发生及余额表", pd.DataFrame(),
                                  {"notes": [f"无长度 >= {width} 位的叶子科目"]})
        sub["_g"] = sub["AccountCode"].astype(str).str[:width]
        # 期末余额始终取余额表（末级科目），与月度来源无关
        closing = {
            str(g): round(float(pd.to_numeric(grp.get("QMYE"), errors="coerce").fillna(0).sum()), 2)
            for g, grp in sub.groupby("_g")
        }

        v = self._v()
        has_dates = (not v.empty) and bool(v["Date"].notna().any())
        if has_dates:
            vv = v.copy()
            vv["_g"] = vv["AccountCode"].astype(str).str[:width]
            vv = vv[(vv["_g"].str.len() >= width) & (vv["_Period"] >= 1) & (vv["_Period"] <= 12)]
            debit = vv.pivot_table(index="_g", columns="_Period", values="JF", aggfunc="sum", fill_value=0.0)
            credit = vv.pivot_table(index="_g", columns="_Period", values="DF", aggfunc="sum", fill_value=0.0)
            rows: list[dict[str, Any]] = []
            for g in sorted(closing):
                row: dict[str, Any] = {"科目": g, "科目名": (self._name_map.get(g, "") or "")[:20]}
                for m in range(1, 13):
                    row[f"{m}月借"] = round(float(debit.at[g, m]) if (g in debit.index and m in debit.columns) else 0.0, 2)
                    row[f"{m}月贷"] = round(float(credit.at[g, m]) if (g in credit.index and m in credit.columns) else 0.0, 2)
                row["期末余额"] = closing[g]
                rows.append(row)
            for g in sorted(set(debit.index) | set(credit.index)):
                if g in closing:
                    continue
                row = {"科目": g, "科目名": (self._name_map.get(g, "") or "")[:20], "期末余额": 0.0}
                for m in range(1, 13):
                    row[f"{m}月借"] = round(float(debit.at[g, m]) if m in debit.columns else 0.0, 2)
                    row[f"{m}月贷"] = round(float(credit.at[g, m]) if m in credit.columns else 0.0, 2)
                rows.append(row)
            df = pd.DataFrame(rows)
            return AnalysisResult("分月科目发生及余额表", df,
                                  {"科目数": int(len(df)), "级次": level, "月度来源": "凭证明细日期",
                                   "notes": [f"按 {level} 级（{width} 位）汇总",
                                             "各月发生额由凭证日期归集；期末余额取余额表末级科目"]})

        # 回退：余额表 J/D 列（可能只有年度汇总，金额集中落在 1 月）
        rows = []
        for g, grp in sub.groupby("_g"):
            row = {"科目": str(g), "科目名": (self._name_map.get(str(g), "") or "")[:20]}
            for m in range(1, 13):
                row[f"{m}月借"] = round(float(pd.to_numeric(grp.get(f"J{m}"), errors="coerce").fillna(0).sum()), 2)
                row[f"{m}月贷"] = round(float(pd.to_numeric(grp.get(f"D{m}"), errors="coerce").fillna(0).sum()), 2)
            row["期末余额"] = closing[str(g)]
            rows.append(row)
        df = pd.DataFrame(rows)
        return AnalysisResult("分月科目发生及余额表", df,
                              {"科目数": int(len(df)), "级次": level, "月度来源": "余额表 J/D 列",
                               "notes": [f"按 {level} 级（{width} 位）汇总",
                                         "该账套无可用凭证日期，退回余额表 J/D 列；若账套仅有年度汇总期间，"
                                         "金额会集中在 1 月，月度分布不可用于截止性判断"]})

    # ================================================================== 12 总分类帐
    def general_ledger(self, account: Optional[str] = None) -> AnalysisResult:
        """总分类帐：按科目汇总期初、各月发生、累计与期末（来源 balances）。"""
        b = self._bal()
        if b.empty:
            return AnalysisResult("总分类帐", pd.DataFrame(), {"notes": ["账套无余额数据"]})
        sub = b if not account else b[b["AccountCode"].astype(str).str.startswith(str(account))]
        if sub.empty:
            return AnalysisResult("总分类帐", pd.DataFrame(), {"notes": [f"科目 {account} 无数据"]})
        df = pd.DataFrame({
            "科目": sub["AccountCode"].astype(str),
            "科目名": sub.get("AccountName", pd.Series([""] * len(sub))).astype(str),
            "方向": sub.get("Direction", pd.Series([""] * len(sub))).astype(str),
            "期初余额": pd.to_numeric(sub.get("QCYE"), errors="coerce").fillna(0).round(2),
            "本年借方累计": pd.to_numeric(sub.get("LJJF"), errors="coerce").fillna(0).round(2),
            "本年贷方累计": pd.to_numeric(sub.get("LJDF"), errors="coerce").fillna(0).round(2),
            "期末余额": pd.to_numeric(sub.get("QMYE"), errors="coerce").fillna(0).round(2),
        }).reset_index(drop=True)
        return AnalysisResult("总分类帐", df,
                              {"科目数": int(len(df)), "过滤": account or "（全部）",
                               "notes": ["余额为自然方向正值（方向见『方向』列）"]})

    # ================================================================== 13 往来户总帐/明细帐
    def counterparty_ledger(self, counterparty: Optional[str] = None, detail: bool = False,
                            kind: str = "客户") -> AnalysisResult:
        """往来户总帐 / 明细帐：按往来对象（客户/供应商）汇总或逐科目列示。

        **优先数据源**：.ecpa 辅助核算余额表（``extras['aux_balances']``）的
        客户 / 供应商 维度——含期初、借贷发生、期末，是原版真正的往来口径。

        - 总帐（``detail=False``）：按**往来对象**合计期初 / 借发 / 贷发 / 期末；
        - 明细帐（``detail=True``）：按**对象 × 科目**逐行列示（辅助核算余额表粒度）。

        **回退**：无辅助余额层时退到凭证明细的 ``WLHName``；皆无则显式降级。
        """
        title = "往来户明细帐" if detail else "往来户总帐"
        want = [kind] if kind in ("客户", "供应商") else ["客户", "供应商"]
        aux = self._extras("aux_balances")
        if not aux.empty:
            sub = aux[aux["维度"].astype(str).isin(want)].copy()
            leaves = self._leaf_codes()
            if leaves and not sub.empty:
                sub = sub[sub["科目编码"].astype(str).isin(leaves)]
            if counterparty:
                pat = str(counterparty)
                sub = sub[sub["项目名称"].astype(str).str.contains(pat, na=False)
                          | sub["项目编码"].astype(str).str.contains(pat, na=False)]
            if sub.empty:
                return AnalysisResult(
                    title, pd.DataFrame(),
                    {"notes": [f"辅助核算中无匹配的「{kind}」往来数据"
                               + (f"（筛选：{counterparty}）" if counterparty else "")]},
                )
            num = lambda c: pd.to_numeric(sub[c], errors="coerce").fillna(0).round(2)  # noqa: E731
            sub["期初余额"], sub["借方发生"] = num("期初余额"), num("本期借方")
            sub["贷方发生"], sub["期末余额"] = num("本期贷方"), num("期末余额")
            # 剔除期初/借贷/期末全零的空挂对象（与「辅助核算余额表」同口径，宁缺勿滥）
            sub = sub[sub[["期初余额", "借方发生", "贷方发生", "期末余额"]].abs().sum(axis=1) > 0.004]
            if sub.empty:
                return AnalysisResult(title, pd.DataFrame(),
                                      {"notes": [f"「{kind}」往来对象均已结清（期初/发生/期末全为零）"]})
            if detail:
                g = (sub[["维度", "项目编码", "项目名称", "科目编码", "科目名称",
                          "期初余额", "借方发生", "贷方发生", "期末余额"]]
                       .sort_values(["项目名称", "科目编码"]).reset_index(drop=True))
                caliber = "辅助核算余额表粒度（对象×科目）"
            else:
                g = (sub.groupby(["维度", "项目编码", "项目名称"], dropna=False)
                       .agg(期初余额=("期初余额", "sum"), 借方发生=("借方发生", "sum"),
                            贷方发生=("贷方发生", "sum"), 期末余额=("期末余额", "sum"),
                            科目数=("科目编码", "nunique"))
                       .reset_index())
                for c in ("期初余额", "借方发生", "贷方发生", "期末余额"):
                    g[c] = g[c].round(2)
                g = g.sort_values("期末余额", key=lambda s: s.abs(), ascending=False).reset_index(drop=True)
                caliber = "按往来对象合计"
            return AnalysisResult(
                title, g,
                {"往来对象数": int(g["项目编码"].nunique()), "口径": caliber,
                 "数据源": "账套辅助核算余额表（ZZ_Customer/ZZ_Supplier）",
                 "notes": ["余额取科目自然方向正值；仅叶子科目",
                           "原版「明细帐」可到凭证级，需接口的逐笔往来辅助数据；此处为余额表粒度"]},
            )

        v = self._v()
        if v.empty:
            return AnalysisResult(title, pd.DataFrame(), {"notes": ["账套无凭证数据"]})
        sub = v[self._present(v["WLHName"])]
        if counterparty:
            sub = sub[sub["WLHName"].astype(str).str.contains(str(counterparty), na=False)]
        if sub.empty:
            return AnalysisResult(
                title, pd.DataFrame(),
                {"notes": ["账套无辅助核算往来层，凭证 WLHName 亦全空或未匹配",
                           "原版往来户帐来自接口导入的辅助核算；本账套未含该维度。"]},
            )
        if detail:
            df = pd.DataFrame({
                "日期": pd.to_datetime(sub["Date"], errors="coerce").dt.strftime("%Y-%m-%d"),
                "凭证号": sub["VoucherNumber"].astype(str), "往来单位": sub["WLHName"].astype(str),
                "科目": sub["AccountCode"].astype(str), "科目名": sub["AccountName"].astype(str),
                "摘要": sub["ZY"].astype(str),
                "借方": pd.to_numeric(sub["JF"], errors="coerce").fillna(0).round(2),
                "贷方": pd.to_numeric(sub["DF"], errors="coerce").fillna(0).round(2),
            }).sort_values(["往来单位", "日期"]).reset_index(drop=True)
        else:
            g = (sub.groupby("WLHName")
                   .agg(笔数=("JF", "size"), 借方合计=("JF", "sum"), 贷方合计=("DF", "sum"))
                   .reset_index().rename(columns={"WLHName": "往来单位"}))
            g["余额"] = (g["借方合计"] - g["贷方合计"]).round(2)
            g["借方合计"] = g["借方合计"].round(2)
            g["贷方合计"] = g["贷方合计"].round(2)
            df = g.sort_values("余额", key=lambda s: s.abs(), ascending=False)
        return AnalysisResult(title, df,
                              {"往来户数": int(df["往来单位"].nunique()) if len(df) else 0,
                               "数据源": "凭证明细辅助列（回退口径）",
                               "notes": ["余额 = 借方 − 贷方（正数表示净借方）"]})

    # ================================================================== 14 银行对账
    def bank_reconciliation(self) -> AnalysisResult:
        """银行对账：以银行科目凭证作"银行日记账"，给出分月收付与期末应有余额。"""
        v = self._v()
        b = self._bal()
        if v.empty:
            return AnalysisResult("银行对账", pd.DataFrame(), {"notes": ["账套无凭证数据"]})
        sub = v[v["AccountCode"].astype(str).str.startswith(BANK_PREFIXES)]
        if sub.empty:
            return AnalysisResult("银行对账", pd.DataFrame(), {"notes": ["账套无银行存款（1002）凭证"]})
        by_acct: list[dict[str, Any]] = []
        for code, grp in sub.groupby(sub["AccountCode"].astype(str).str[:4]):
            by_acct.append({
                "科目": code,
                "科目名": str(grp.iloc[0].get("AccountName", "")),
                "笔数": int(len(grp)),
                "借方(收)": round(float(pd.to_numeric(grp["JF"], errors="coerce").fillna(0).sum()), 2),
                "贷方(付)": round(float(pd.to_numeric(grp["DF"], errors="coerce").fillna(0).sum()), 2),
            })
        df = pd.DataFrame(by_acct)
        book_close = self._sum_leaf(BANK_PREFIXES, "QMYE")  # 仅叶子科目，避免父级+子级双计
        return AnalysisResult(
            "银行对账", df,
            {"账面银行期末余额": round(book_close, 2),
             "notes": ["本表为**银行日记账侧**汇总；原版另需银行对账单导入方可做未达账项调节",
                       "未达账项调节表需外部对账单数据，本复刻版不含该数据源。"]},
        )


    # ============================================== 15 生成总帐(凭证记帐)重算校验
    def generate_ledger_check(self) -> AnalysisResult:
        """生成总帐（凭证记帐）：从**凭证**重算各科目借贷累计发生，与余额表比对。

        这是原版「帐表 → 生成总帐(凭证记帐)」的校验内核：若重算值与余额表不一致，
        说明凭证与余额脱节（漏记/重复记帐），审计上必须查明。
        """
        v = self._v()
        b = self._bal()
        if v.empty:
            return AnalysisResult("生成总帐(凭证记帐)", pd.DataFrame(), {"notes": ["账套无凭证数据"]})
        recalc = (v.groupby(v["AccountCode"].astype(str))
                    .agg(重算借方=("JF", "sum"), 重算贷方=("DF", "sum"))
                    .reset_index().rename(columns={"AccountCode": "科目"}))
        rows: list[dict[str, Any]] = []
        if not b.empty:
            book = self._leaf_sub(None)[["AccountCode", "AccountName", "LJJF", "LJDF"]].copy()
            book["科目"] = book["AccountCode"].astype(str)
            book = book.rename(columns={"LJJF": "账面借方", "LJDF": "账面贷方"})
            merged = pd.merge(book[["科目", "AccountName", "账面借方", "账面贷方"]],
                              recalc, on="科目", how="outer")
        else:
            merged = recalc.rename(columns={"科目": "科目"})
            merged["AccountName"] = ""
            merged["账面借方"] = None
            merged["账面贷方"] = None
        for _, r in merged.iterrows():
            bj = r.get("账面借方")
            bd = r.get("账面贷方")
            rj = r.get("重算借方")
            rd = r.get("重算贷方")
            bjf = 0.0 if bj is None or pd.isna(bj) else float(bj)
            bdf = 0.0 if bd is None or pd.isna(bd) else float(bd)
            rjf = 0.0 if rj is None or pd.isna(rj) else float(rj)
            rdf = 0.0 if rd is None or pd.isna(rd) else float(rd)
            dj = round(rjf - bjf, 2)
            dd = round(rdf - bdf, 2)
            # 两侧均无差额即视为一致（含"两边都无发生额"的空科目）——
            # 只在**确有差额**时列示，避免把空科目当差异报出来（宁缺勿滥）
            if abs(dj) < 0.005 and abs(dd) < 0.005:
                continue
            rows.append({
                "科目": str(r.get("科目", "")), "科目名": str(r.get("AccountName", "") or ""),
                "账面借方": round(bjf, 2), "重算借方": round(rjf, 2), "借方差": dj,
                "账面贷方": round(bdf, 2), "重算贷方": round(rdf, 2), "贷方差": dd,
            })
        df = pd.DataFrame(rows)
        return AnalysisResult(
            "生成总帐(凭证记帐)", df,
            {"核对科目数": int(len(merged)), "不一致科目数": int(len(df)),
             "结论": "凭证与余额表一致" if df.empty else "存在凭证/余额脱节的科目，需查明",
             "notes": ["重算口径：按凭证明细逐科目累加借/贷方发生，与余额表 LJJF/LJDF 比对（仅叶子科目）"]},
        )

    # ============================================== 16 辅助核算余额表
    def auxiliary_balance_sheet(self, kind: str = "客户") -> AnalysisResult:
        """辅助核算余额表：按辅助维度（客户/供应商/部门/个人/项目）列示科目×项目的余额。

        **优先数据源**：.ecpa 的 ``ZZ_Customer`` / ``ZZ_Supplier`` / ``ZZ_Department`` /
        ``ZZ_Personal`` / ``ZZ_Item_Custom`` 辅助核算余额表（``extras['aux_balances']``）——
        这是原版真正的辅助核算余额口径（含期初/借贷发生/期末）。

        **回退**：无该层时退到凭证明细的辅助列（WLHName/XMName）汇总；
        两者皆无则显式降级，不以科目汇总冒充辅助核算。
        """
        aux = self._extras("aux_balances")
        if not aux.empty:
            sub = aux[aux["维度"].astype(str) == str(kind)].copy()
            if sub.empty:
                return AnalysisResult(
                    "辅助核算余额表", pd.DataFrame(),
                    {"维度": kind,
                     "notes": [f"账套辅助核算中无「{kind}」维度数据",
                               f"可选维度：{'、'.join(sorted(aux['维度'].unique()))}"]},
                )
            leaves = self._leaf_codes()
            if leaves:
                # 只保留叶子科目，避免父级 + 子级双计（与全项目口径一致）
                sub = sub[sub["科目编码"].astype(str).isin(leaves)]
            if sub.empty:
                return AnalysisResult("辅助核算余额表", pd.DataFrame(),
                                      {"维度": kind, "notes": ["该维度余额仅存在于父级科目，无叶子明细"]})
            g = sub.rename(columns={"科目编码": "科目代码", "项目编码": "对象编码",
                                    "项目名称": "对象名称",
                                    "本期借方": "借方发生", "本期贷方": "贷方发生"}).copy()
            g["期末余额"] = pd.to_numeric(g["期末余额"], errors="coerce").fillna(0).round(2)
            g["期初余额"] = pd.to_numeric(g["期初余额"], errors="coerce").fillna(0).round(2)
            g["借方发生"] = pd.to_numeric(g["借方发生"], errors="coerce").fillna(0).round(2)
            g["贷方发生"] = pd.to_numeric(g["贷方发生"], errors="coerce").fillna(0).round(2)
            g = g[["科目代码", "科目名称", "对象编码", "对象名称",
                   "期初余额", "借方发生", "贷方发生", "期末余额"]]
            g = g[g[["期初余额", "借方发生", "贷方发生", "期末余额"]].abs().sum(axis=1) > 0.004]
            g = g.sort_values("期末余额", key=lambda s: s.abs(), ascending=False).reset_index(drop=True)
            return AnalysisResult(
                "辅助核算余额表", g,
                {"维度": kind, "明细行数": int(len(g)),
                 "辅助对象数": int(g["对象编码"].nunique()),
                 "期末余额合计": round(float(g["期末余额"].sum()), 2),
                 "数据源": "账套辅助核算余额表（ZZ_*）",
                 "notes": ["余额取科目自然方向正值；仅列叶子科目，避免父级+子级双计",
                           "正负号含义与科目方向一致（借方科目正=净借方余额）"]},
            )

        v = self._v()
        if v.empty:
            return AnalysisResult("辅助核算余额表", pd.DataFrame(), {"notes": ["账套无凭证数据"]})
        col = {"往来单位": "WLHName", "客户": "WLHName", "供应商": "WLHName",
               "项目": "XMName", "个人": "WLHName", "部门": "WLHName"}.get(str(kind), "WLHName")
        col_name = "项目对象" if col == "XMName" else "往来对象"
        mask = self._present(v[col])
        if not mask.any():
            return AnalysisResult(
                "辅助核算余额表", pd.DataFrame(),
                {"维度": kind,
                 "notes": [f"账套无辅助核算余额层，凭证辅助列「{col_name}」亦全空",
                           "原版辅助核算余额来自接口导入的 ZZ_* 表；本账套未含该维度。"]},
            )
        sub = v[mask]
        g = (sub.assign(**{col_name: sub[col].astype(str)})
                .groupby([col_name, "AccountCode", "AccountName"], dropna=False)
                .agg(笔数=("JF", "size"), 借方发生=("JF", "sum"), 贷方发生=("DF", "sum"))
                .reset_index())
        g["余额"] = (g["借方发生"] - g["贷方发生"]).round(2)
        g["借方发生"] = g["借方发生"].round(2)
        g["贷方发生"] = g["贷方发生"].round(2)
        g = g.sort_values("余额", key=lambda s: s.abs(), ascending=False)
        return AnalysisResult("辅助核算余额表", g,
                              {"维度": col_name, "明细行数": int(len(g)),
                               "辅助对象数": int(g[col_name].nunique()),
                               "数据源": "凭证明细辅助列（回退口径）",
                               "notes": ["余额 = 借方发生 − 贷方发生（凭证明细口径）"]})

    # ============================================== 17 项目交叉统计表
    def project_cross_stat(self) -> AnalysisResult:
        """项目交叉统计表：科目 × 项目 交叉汇总（原版为「本位币交叉统计表」）。

        优先用 .ecpa 辅助核算余额表的「项目」维度（真实口径）；无则由凭证明细回退。
        """
        aux = self._extras("aux_balances")
        if not aux.empty:
            sub = aux[aux["维度"].astype(str) == "项目"].copy()
            leaves = self._leaf_codes()
            if leaves and not sub.empty:
                sub = sub[sub["科目编码"].astype(str).isin(leaves)]
            sub = sub[sub[["期初余额", "本期借方", "本期贷方", "期末余额"]].abs().sum(axis=1) > 0.004] \
                if not sub.empty else sub
            if sub.empty:
                return AnalysisResult(
                    "项目交叉统计表", pd.DataFrame(),
                    {"notes": ["账套辅助核算无「项目」维度数据（ZZ_Item_Custom 为空）"]},
                )
            g = sub.rename(columns={"科目编码": "科目代码"}).copy()
            g["净发生"] = (pd.to_numeric(g["本期借方"], errors="coerce").fillna(0)
                          - pd.to_numeric(g["本期贷方"], errors="coerce").fillna(0)).round(2)
            g["本期借方"] = pd.to_numeric(g["本期借方"], errors="coerce").fillna(0).round(2)
            g["本期贷方"] = pd.to_numeric(g["本期贷方"], errors="coerce").fillna(0).round(2)
            g["期末余额"] = pd.to_numeric(g["期末余额"], errors="coerce").fillna(0).round(2)
            g = g[["科目代码", "科目名称", "项目编码", "项目名称",
                   "本期借方", "本期贷方", "净发生", "期末余额"]]
            g = g.sort_values("净发生", key=lambda s: s.abs(), ascending=False).reset_index(drop=True)
            return AnalysisResult(
                "项目交叉统计表", g,
                {"交叉行数": int(len(g)), "项目数": int(g["项目编码"].nunique()),
                 "科目数": int(g["科目代码"].nunique()),
                 "数据源": "账套辅助核算余额表（ZZ_Item_Custom）",
                 "notes": ["科目 × 项目 交叉；仅叶子科目", "原版另有「外币交叉统计表」页签，需外币辅助数据"]},
            )

        v = self._v()
        if v.empty:
            return AnalysisResult("项目交叉统计表", pd.DataFrame(), {"notes": ["账套无凭证数据"]})
        mask = self._present(v["XMName"])
        if not mask.any():
            return AnalysisResult(
                "项目交叉统计表", pd.DataFrame(),
                {"notes": ["账套无辅助核算项目层，凭证 XMName 亦全空",
                           "原版依赖接口导入的项目辅助核算；本账套未含该维度。"]},
            )
        sub = v[mask]
        g = (sub.assign(项目=sub["XMName"].astype(str))
                .groupby(["AccountCode", "AccountName", "项目"], dropna=False)
                .agg(笔数=("JF", "size"), 借方发生=("JF", "sum"), 贷方发生=("DF", "sum"))
                .reset_index()
                .rename(columns={"AccountCode": "科目代码", "AccountName": "科目名称"}))
        g["净发生"] = (g["借方发生"] - g["贷方发生"]).round(2)
        g["借方发生"] = g["借方发生"].round(2)
        g["贷方发生"] = g["贷方发生"].round(2)
        g = g.sort_values("净发生", key=lambda s: s.abs(), ascending=False)
        return AnalysisResult("项目交叉统计表", g,
                              {"交叉行数": int(len(g)),
                               "项目数": int(g["项目"].nunique()),
                               "科目数": int(g["科目代码"].nunique()),
                               "数据源": "凭证明细辅助列（回退口径）",
                               "notes": ["原版另有「外币交叉统计表」页签，需外币辅助数据"]})

    # ============================================== 18 资产减值准备分析
    def impairment_analysis(self) -> AnalysisResult:
        """资产减值准备分析：各项减值准备/坏账准备的期初期末与本期变动。"""
        b = self._bal()
        if b.empty:
            return AnalysisResult("资产减值准备分析", pd.DataFrame(), {"notes": ["账套无余额数据"]})
        # 减值准备类科目（含各准则常见编码）
        targets = {
            "1231": "坏账准备", "1502": "持有至到期投资减值准备", "1503": "可供出售金融资产减值准备",
            "1512": "长期股权投资减值准备", "1522": "投资性房地产减值准备",
            "1603": "固定资产减值准备", "1632": "累计折耗", "1703": "无形资产减值准备",
            "1711": "商誉", "1411": "周转材料", "1471": "存货跌价准备",
        }
        rows: list[dict[str, Any]] = []
        for code, label in targets.items():
            sub = self._leaf_sub(code)
            if sub.empty:
                continue
            qc = float(pd.to_numeric(sub.get("QCYE"), errors="coerce").fillna(0).sum())
            qm = float(pd.to_numeric(sub.get("QMYE"), errors="coerce").fillna(0).sum())
            jf = float(pd.to_numeric(sub.get("LJJF"), errors="coerce").fillna(0).sum())
            df_ = float(pd.to_numeric(sub.get("LJDF"), errors="coerce").fillna(0).sum())
            if abs(qc) < 0.005 and abs(qm) < 0.005 and abs(jf) < 0.005 and abs(df_) < 0.005:
                continue
            rows.append({"科目": code, "项目": label, "期初余额": round(qc, 2), "期末余额": round(qm, 2),
                         "本期计提(贷方)": round(df_, 2), "本期转回/核销(借方)": round(jf, 2),
                         "本期净变动": round(qm - qc, 2)})
        df = pd.DataFrame(rows)
        if df.empty:
            return AnalysisResult("资产减值准备分析", df,
                                  {"notes": ["该账套无减值准备类科目余额或发生额"]})
        return AnalysisResult("资产减值准备分析", df,
                              {"科目数": int(len(df)),
                               "期末减值准备合计": round(float(df["期末余额"].sum()), 2),
                               "notes": ["覆盖常见减值准备科目编码；未列示的编码可按需扩展"]})

    # ============================================== 19 现金流量（工作底稿法）
    def cash_flow_worksheet(self, rules_path: Optional[str | Path] = None) -> AnalysisResult:
        """现金流量（工作底稿法）：按 ``cashflow_rules.json`` 的 168 条规则逐项取数。

        规则结构（源自 eCPA TblCashItemFormula）：
        ``ItemName`` 现金流项目名 / ``DYKM`` 对应科目名 / ``QCFormula``(QC|JF) /
        ``QMFormula``(QM|DF)。本实现按名取对应科目，算出四个分量与项目金额：

        - 口径 ``QC/QM`` → 金额 = 期末 − 期初（余额变动法）
        - 口径 ``JF/DF`` → 金额 = 借方发生 − 贷方发生（发生额法）

        **诚实声明**：原版含手工输入项与调整项；本表仅算**可自动取数**的部分，
        手工输入项（``DYKM`` 为空的规则）留空并在 ``notes`` 中标注数量。
        """
        import json as _json

        p = Path(rules_path) if rules_path else (Path(__file__).resolve().parent.parent / "rules" / "cashflow_rules.json")
        if not p.exists():
            return AnalysisResult("现金流量", pd.DataFrame(), {"notes": [f"规则包不存在：{p}"]})
        rules = _json.loads(p.read_text(encoding="utf-8")).get("items", [])
        b = self._bal()
        if b.empty:
            return AnalysisResult("现金流量", pd.DataFrame(), {"notes": ["账套无余额数据"]})
        name2code = {v: k for k, v in self._name_map.items()}
        leaves = self._leaf_codes()
        bset = b[b["AccountCode"].astype(str).isin(leaves)].copy()
        bset["_code"] = bset["AccountCode"].astype(str)
        bset["_name"] = bset.get("AccountName", pd.Series([""] * len(bset))).astype(str)

        def _val(code: Optional[str], field: str) -> float:
            if not code:
                return 0.0
            row = bset[bset["_code"] == code]
            if row.empty:
                return 0.0
            return float(pd.to_numeric(row.iloc[0].get(field), errors="coerce") or 0.0)

        def _resolve(dykm: str) -> Optional[str]:
            nm = (dykm or "").strip()
            if not nm:
                return None
            if nm in name2code:
                return name2code[nm]
            # 名称含"—"/"-"时按前缀名匹配
            head = nm.replace("—", "-").split("-")[0].strip()
            return name2code.get(head)

        rows: list[dict[str, Any]] = []
        manual = 0
        for r in rules:
            dykm = (r.get("DYKM") or "").strip()
            item = (r.get("ItemName") or "").strip()
            if not dykm:
                manual += 1
                rows.append({"现金流项目": item, "对应科目": "（手工输入）",
                             "期初": None, "期末": None, "借方发生": None, "贷方发生": None,
                             "金额": None, "口径": "手工"})
                continue
            code = _resolve(dykm)
            if not code:
                rows.append({"现金流项目": item, "对应科目": dykm, "期初": None, "期末": None,
                             "借方发生": None, "贷方发生": None, "金额": None, "口径": "科目未匹配"})
                continue
            qc, qm = _val(code, "QCYE"), _val(code, "QMYE")
            jf, df_ = _val(code, "LJJF"), _val(code, "LJDF")
            qcf, qmf = (r.get("QCFormula") or "").strip(), (r.get("QMFormula") or "").strip()
            if qcf == "QC" and qmf == "QM":
                amount, caliber = round(qm - qc, 2), "期末-期初"
            elif qcf == "JF" and qmf == "DF":
                amount, caliber = round(jf - df_, 2), "借发-贷发"
            elif qcf == "QC":
                amount, caliber = round(qc, 2), "期初"
            elif qmf == "QM":
                amount, caliber = round(qm, 2), "期末"
            elif qcf == "JF":
                amount, caliber = round(jf, 2), "借方发生"
            elif qmf == "DF":
                amount, caliber = round(df_, 2), "贷方发生"
            else:
                amount, caliber = None, "（无取数口径）"
            rows.append({"现金流项目": item, "对应科目": f"{code} {name2code.get(code, dykm)}",
                         "期初": round(qc, 2), "期末": round(qm, 2),
                         "借方发生": round(jf, 2), "贷方发生": round(df_, 2),
                         "金额": amount, "口径": caliber})
        df = pd.DataFrame(rows)
        auto = int(df["金额"].notna().sum()) if not df.empty else 0
        return AnalysisResult(
            "现金流量", df,
            {"规则条数": len(rules), "自动取数条数": auto,
             "手工输入/未匹配条数": len(rules) - auto,
             "notes": ["工作底稿法初步实现：按对应科目名取余额/发生额",
                       "手工输入项与调整项未含，需人工补齐后方可作为正式现金流量表",
                       "未做正表/附表勾稽校验"]},
        )

    # ============================================== 20 重点抽查会计凭证（抽样）
    def voucher_sampling(self, top_amount: int = 10, seed: int = 20260101,
                         sample_size: int = 10) -> AnalysisResult:
        """重点抽查会计凭证：**大额优先 + 确定性间隔抽样**（可复现，不用随机数）。

        抽样逻辑（审计惯例）：
        1) 金额最大的前 ``top_amount`` 张——必查（异常可能性最高）；
        2) 其余凭证按 ``seed`` 派生的确定性间隔抽取 ``sample_size`` 张。

        边界：本抽样是**确定性（大额优先 + 固定间隔）非统计抽样、非 MUS**，
        不能据以推断总体或计算抽样风险；同一账套同一参数**必然得到同一结果**，
        仅表示可复核、可归档。
        """
        v = self._v()
        if v.empty:
            return AnalysisResult("重点抽查会计凭证", pd.DataFrame(), {"notes": ["账套无凭证数据"]})
        vch = (v.groupby(["_Vch", "VoucherType", "VoucherNumber"], dropna=False)
                 .agg(日期=("Date", "min"), 摘要=("ZY", "first"), 分录数=("JF", "size"),
                      金额=("JF", "sum"))
                 .reset_index().rename(columns={"_Vch": "凭证"}))
        vch = vch.sort_values("金额", ascending=False).reset_index(drop=True)
        top = vch.head(max(0, top_amount)).copy()
        top["抽样方式"] = "大额必查"
        rest = vch.iloc[max(0, top_amount):].reset_index(drop=True)
        picked = pd.DataFrame()
        if len(rest) and sample_size > 0:
            n = min(sample_size, len(rest))
            step = max(1, len(rest) // n)
            idx = [(seed + i * step) % len(rest) for i in range(n)]
            idx = sorted(set(idx))
            picked = rest.iloc[idx].copy()
            picked["抽样方式"] = "间隔抽样"
        out = pd.concat([top, picked], ignore_index=True)
        out["日期"] = pd.to_datetime(out["日期"], errors="coerce").dt.strftime("%Y-%m-%d")
        out["金额"] = out["金额"].round(2)
        return AnalysisResult(
            "重点抽查会计凭证", out,
            {"凭证总数": int(len(vch)), "大额必查": int(len(top)), "间隔抽样": int(len(picked)),
             "抽样合计": int(len(out)),
             "抽样金额占比": round(float(out["金额"].sum()) / float(vch["金额"].sum()), 4) if float(vch["金额"].sum()) else None,
             "种子": seed,
             "notes": ["本抽样为确定性（大额优先 + 固定间隔）非统计抽样、非 MUS；"
                       "不能据以推断总体或计算抽样风险，同参数同结果仅为可复核"]},
        )

    # ============================================== 21 特殊借贷关系（异常对应识别）
    def special_relation_check(self, min_amount: float = 100000.0) -> AnalysisResult:
        """特殊借贷关系识别：找出审计上**需重点关注**的科目对应组合。

        判定规则（可按需扩展，全部为可解释的确定性规则）：
        - 货币资金 ↔ 货币资金（同凭证内现金/银行互转，须有合理事由）
        - 损益类 ↔ 损益类（损益科目直接对冲，可能为结转外的人为调整）
        - 实收资本/资本公积 与 非货币资金 对应（出资是否真实到账）
        - 大额往来（≥ ``min_amount``）与损益类直接对应
        """
        v = self._v()
        if v.empty:
            return AnalysisResult("特殊借贷关系定义", pd.DataFrame(), {"notes": ["账套无凭证数据"]})
        if min_amount < 0:
            raise AnalysisError("min_amount 不可为负")

        def kind(code: str) -> str:
            c = str(code)[:2]
            if c in ("10",):
                return "货币资金"
            if c in ("11", "12", "13", "14"):
                return "资产"
            if c in ("40", "41"):
                return "权益"
            if c in ("60", "61", "63", "64", "66", "67", "68", "69"):
                return "损益"
            if c in ("2",):
                return "负债"
            return "其他"

        rows: list[dict[str, Any]] = []
        for vch_key, grp in v.groupby("_Vch", sort=False):
            debits = grp[grp["JF"].abs() > 1e-9]
            credits = grp[grp["DF"].abs() > 1e-9]
            if debits.empty or credits.empty:
                continue
            for _, d in debits.iterrows():
                for _, c in credits.iterrows():
                    amt = float(min(abs(d["JF"]), abs(c["DF"])))
                    kd, kc = kind(d["AccountCode"]), kind(c["AccountCode"])
                    reason = None
                    if kd == "货币资金" and kc == "货币资金":
                        reason = "货币资金内部划转"
                    elif kd == "损益" and kc == "损益":
                        reason = "损益科目直接对冲"
                    elif {kd, kc} == {"权益", "损益"}:
                        reason = "权益与损益直接对应（关注出资/分配真实性）"
                    elif kd == "损益" and amt >= min_amount:
                        reason = "大额损益直接对应"
                    elif kc == "损益" and amt >= min_amount:
                        reason = "大额损益直接对应"
                    if reason:
                        rows.append({
                            "凭证": vch_key,
                            "借方科目": f"{d['AccountCode']} {d['AccountName']}",
                            "贷方科目": f"{c['AccountCode']} {c['AccountName']}",
                            "金额": round(amt, 2), "异常类型": reason,
                            "摘要": str(d.get("ZY", ""))[:28],
                        })
        df = pd.DataFrame(rows)
        if df.empty:
            return AnalysisResult("特殊借贷关系定义", df,
                                  {"命中条数": 0, "大额门槛": min_amount,
                                   "notes": ["未发现命中规则的特殊借贷组合"]})
        df = df.sort_values("金额", ascending=False)
        return AnalysisResult("特殊借贷关系定义", df,
                              {"命中条数": int(len(df)), "大额门槛": min_amount,
                               "notes": ["识别为**关注线索**，不等同于错报；需结合业务实质判断",
                                         f"大额门槛: {min_amount:,.2f}"]})

    # ============================================== 22 基础数据浏览
    def basic_data(self, kind: str = "科目") -> AnalysisResult:
        """基础数据浏览（对应「基本信息」菜单）：科目 / 客户 / 供应商 / 部门 / 个人 / 币种。

        数据源：科目取自账套科目表；客户/供应商/部门/个人/币种取自账套的对应实体表
        （不同账套形态可能不含，缺失时显式说明）。
        """
        k = str(kind or "科目")
        if k in ("科目", "科目信息", "科目一览"):
            a = self._accounts
            if a is None or a.empty:
                return AnalysisResult("基础数据-" + k, pd.DataFrame(), {"notes": ["账套无科目数据"]})
            df = pd.DataFrame({
                "科目代码": a["AccountCode"].astype(str),
                "科目名称": a.get("AccountName", pd.Series([""] * len(a))).astype(str),
                "余额方向": a.get("Direction", pd.Series([""] * len(a))).astype(str),
            })
            df["科目级次"] = (df["科目代码"].str.len() // 4)
            df["是否叶子"] = df["科目代码"].isin(self._leaf_codes())
            return AnalysisResult("基础数据-科目", df,
                                  {"科目数": int(len(df)),
                                   "一级科目数": int((df["科目级次"] == 1).sum()),
                                   "notes": ["科目方向取账套科目配置"]})
        # 其它实体：优先取 .ecpa 辅助项目档案（extras['aux_items']），再退到账套同名实体表
        aux = self._extras("aux_items")
        if k in ("客户", "供应商", "部门", "个人", "项目") and not aux.empty:
            sub = aux[aux["维度"].astype(str) == k]
            if not sub.empty:
                df = sub[["项目编码", "项目名称"]].rename(
                    columns={"项目编码": "编码", "项目名称": "名称"}).reset_index(drop=True)
                return AnalysisResult("基础数据-" + k, df,
                                      {"行数": int(len(df)), "数据源": "账套辅助项目档案",
                                       "notes": ["来自 .ecpa 的 Customer/Supplier/Department/Personal/Item 档案表"]})
        mapping = {"客户": "customers", "供应商": "suppliers", "部门": "departments",
                   "个人": "personals", "币种": "currencies"}
        attr = mapping.get(k)
        frame = getattr(self._ledger, attr, None) if attr else None
        if frame is None or len(frame) == 0:
            return AnalysisResult(
                "基础数据-" + k, pd.DataFrame(),
                {"notes": [f"账套未包含「{k}」实体表（{attr or '无对应属性'}）",
                           "该账套形态未导出该实体；.ecpa 原始账套含此表。"]},
            )
        return AnalysisResult("基础数据-" + k, frame.head(2000),
                              {"行数": int(len(frame)), "notes": []})


    # ============================================== 23 存货核算（收发存汇总）
    def inventory_ledger(self) -> AnalysisResult:
        """存货核算：存货类科目的**收发存汇总表**（期初 + 入库 − 出库 = 期末）。

        入库取借方累计发生（LJJF）、出库取贷方累计发生（LJDF），并对每行做
        ``期初 + 入库 − 出库 = 期末`` 的勾稽校验（容差 0.01）——不平即说明数据异常。

        数据要求：账套存在存货类科目（见 :data:`INVENTORY_PREFIXES`）。
        无存货科目或余额全为 0 时**显式降级**并说明。
        """
        b = self._bal()
        if b.empty:
            return AnalysisResult("存货核算", pd.DataFrame(), {"notes": ["账套无余额数据"]})
        sub = self._leaf_sub(self._inventory_prefixes())
        if sub.empty:
            return AnalysisResult(
                "存货核算", pd.DataFrame(),
                {"notes": ["按本账套科目名称/损益族排除收入、费用后的存货及生产成本前缀无余额行",
                           "原版存货核算依赖接口导入的存货系统数据（存货档案/收发存明细）。"]},
            )
        rows: list[dict[str, Any]] = []
        for _, r in sub.iterrows():
            qc = float(pd.to_numeric(r.get("QCYE"), errors="coerce") or 0)
            jf = float(pd.to_numeric(r.get("LJJF"), errors="coerce") or 0)
            df_ = float(pd.to_numeric(r.get("LJDF"), errors="coerce") or 0)
            qm = float(pd.to_numeric(r.get("QMYE"), errors="coerce") or 0)
            if abs(qc) < 0.005 and abs(jf) < 0.005 and abs(df_) < 0.005 and abs(qm) < 0.005:
                continue  # 空科目不列示（宁缺勿滥）
            rows.append({
                "科目": str(r.get("AccountCode", "")),
                "科目名称": str(r.get("AccountName", "") or ""),
                "期初余额": round(qc, 2),
                "本期入库(借)": round(jf, 2),
                "本期出库(贷)": round(df_, 2),
                "期末余额": round(qm, 2),
                "勾稽差额": round(qc + jf - df_ - qm, 2),
            })
        if not rows:
            return AnalysisResult(
                "存货核算", pd.DataFrame(columns=["科目", "科目名称", "期初余额", "本期入库(借)",
                                                  "本期出库(贷)", "期末余额", "勾稽差额"]),
                {"notes": ["本账套存货类科目余额与发生额全为 0（无存货业务）"]},
            )
        df = pd.DataFrame(rows).sort_values("期末余额", key=lambda s: s.abs(), ascending=False)
        bad = int((df["勾稽差额"].abs() > 0.01).sum())
        return AnalysisResult(
            "存货核算", df,
            {"存货科目数": int(len(df)),
             "期末存货合计": round(float(df["期末余额"].sum()), 2),
             "本期入库合计": round(float(df["本期入库(借)"].sum()), 2),
             "本期出库合计": round(float(df["本期出库(贷)"].sum()), 2),
             "勾稽不平科目数": bad,
             "notes": ["入库=借方累计发生、出库=贷方累计发生（仅叶子科目）",
                       "口径为**金额**；原版另有数量/单价维度的收发存明细"]},
        )

    # ============================================== 24 存货计价分析
    def inventory_valuation(self, method: str = "加权平均") -> AnalysisResult:
        """存货计价分析：按计价方法分析存货单位成本与计价影响。

        - **数量口径**（账套余额表含 :data:`QTY_COLS` 时）：算出期初/入库/出库/期末的
          数量与金额，按所选方法给出单位成本：

          * ``加权平均``：单位成本 = (期初金额 + 入库金额) / (期初数量 + 入库数量)；
          * ``先进先出``：需**逐笔收发明细**，仅有期间合计时**明确告知不可算**。

        - **金额口径**（无数量数据时，**诚实降级**）：改为存货周转与计价影响指标——
          存货周转次数 = 出库金额 / 平均存货余额，周转天数 = 365 / 次数，
          并明确说明"按合计数据无法推算单位成本，需数量或逐笔明细"。
        """
        led = self.inventory_ledger()
        if led.frame.empty:
            return AnalysisResult("存货计价分析", pd.DataFrame(),
                                  {"计价方法": method, "notes": list(led.attrs.get("notes", []))})
        b = self._bal()
        has_qty = any(c in b.columns for c in QTY_COLS)

        if method == "先进先出":
            base = led.frame.copy()
            return AnalysisResult(
                "存货计价分析", base,
                {"计价方法": method,
                 "notes": ["先进先出法需**逐笔收发明细**（数量+单价+日期）；本模块仅有期间合计，"
                           "**不推算** FIFO 结果，以免编造",
                           "如需 FIFO：请提供存货收发存明细（原版依赖接口导入的存货系统数据）"]},
            )

        if not has_qty:
            df = led.frame[["科目", "科目名称", "期初余额", "本期入库(借)", "本期出库(贷)", "期末余额"]].copy()
            avg_inv = ((df["期初余额"] + df["期末余额"]) / 2).replace(0, float("nan"))
            df["存货周转次数"] = (df["本期出库(贷)"] / avg_inv).round(4)
            df["存货周转天数"] = (365 / df["存货周转次数"].replace(0, float("nan"))).round(1)
            total_avg = (float(df["期初余额"].sum()) + float(df["期末余额"].sum())) / 2
            total_out = float(df["本期出库(贷)"].sum())
            turns = round(total_out / total_avg, 4) if total_avg else None
            return AnalysisResult(
                "存货计价分析", df,
                {"计价方法": method,
                 "口径": "金额口径（降级）",
                 "存货周转次数": turns,
                 "存货周转天数": round(365 / turns, 1) if turns else None,
                 "notes": ["账套余额表无数量列（SLJFFS/SLDFFS/SLJFYE/SLDFYE），"
                           "**无法推算单位成本**，已降级为金额口径周转指标",
                           "如需真实计价：请提供含数量的存货余额/收发数据"]},
            )

        # 数量口径：按科目汇总数量与金额，算加权平均单位成本
        sub = self._leaf_sub(self._inventory_prefixes())
        rows: list[dict[str, Any]] = []
        for _, r in sub.iterrows():
            q0 = float(pd.to_numeric(r.get("SLJFYE"), errors="coerce") or 0)
            qi = float(pd.to_numeric(r.get("SLJFFS"), errors="coerce") or 0)
            qo = float(pd.to_numeric(r.get("SLDFFS"), errors="coerce") or 0)
            q1 = float(pd.to_numeric(r.get("SLDFYE"), errors="coerce") or 0)
            v0 = float(pd.to_numeric(r.get("QCYE"), errors="coerce") or 0)
            vi = float(pd.to_numeric(r.get("LJJF"), errors="coerce") or 0)
            v1 = float(pd.to_numeric(r.get("QMYE"), errors="coerce") or 0)
            if all(abs(x) < 1e-9 for x in (q0, qi, qo, q1, v0, vi, v1)):
                continue
            denom = q0 + qi
            unit = round((v0 + vi) / denom, 6) if abs(denom) > 1e-9 else None
            rows.append({
                "科目": str(r.get("AccountCode", "")), "科目名称": str(r.get("AccountName", "") or ""),
                "期初数量": round(q0, 4), "入库数量": round(qi, 4),
                "出库数量": round(qo, 4), "期末数量": round(q1, 4),
                "期初金额": round(v0, 2), "入库金额": round(vi, 2), "期末金额": round(v1, 2),
                "加权平均单位成本": unit,
                "期末应结存(单价×期末数量)": round(unit * q1, 2) if unit is not None else None,
            })
        df = pd.DataFrame(rows)
        if df.empty:
            return AnalysisResult("存货计价分析", pd.DataFrame(),
                                  {"计价方法": method, "notes": ["存货科目无数量与金额数据"]})
        return AnalysisResult(
            "存货计价分析", df,
            {"计价方法": method, "口径": "数量+金额（加权平均）",
             "期末存货金额合计": round(float(df["期末金额"].sum()), 2),
             "notes": ["加权平均单位成本 = (期初金额 + 入库金额) ÷ (期初数量 + 入库数量)",
                       "期末应结存=单价×期末数量；与期末金额的差额即为**计价差异**，需关注"]},
        )


# --------------------------------------------------------------------------- #
# 辅助：按名字查表（供 GUI 便捷调用）
# --------------------------------------------------------------------------- #
def list_analyses() -> list[tuple[str, str]]:
    """返回 (原版菜单名, 已实现方法名) 列表——**只列真正实现的映射**。

    仍未实现的原版项（其他工具、连接昂卓OA 等依赖外部系统/未抓取到内容的项）
    应继续在界面置灰，不假装可用。
    """
    return [
        ("生成总帐(凭证记帐)", "generate_ledger_check"),
        ("凭证指标统计", "voucher_statistics"),
        ("科目发生和频率分析", "account_occurrence"),
        ("对应科目发生和频率分析", "correspondence_analysis"),
        ("凭证汇总分析", "voucher_summary"),
        ("账龄分析", "aging_analysis"),
        ("存货核算", "inventory_ledger"),
        ("存货计价分析", "inventory_valuation"),
        ("坏账准备分析", "bad_debt_provision"),
        ("资产减值准备分析", "impairment_analysis"),
        ("固定资产累计折旧分析", "depreciation_analysis"),
        ("销售收入成本分析", "sales_cost_analysis"),
        ("费用/利润科目发生额明细表", "expense_profit_detail"),
        ("现金流量", "cash_flow_worksheet"),
        ("余额红字分析", "red_balance_analysis"),
        ("银行对账", "bank_reconciliation"),
        ("特殊借贷关系定义", "special_relation_check"),
        ("重点抽查会计凭证", "voucher_sampling"),
        ("总分类帐", "general_ledger"),
        ("辅助核算余额表", "auxiliary_balance_sheet"),
        ("项目交叉统计表", "project_cross_stat"),
        ("往来户总帐", "counterparty_ledger"),
        ("往来户明细帐", "counterparty_ledger"),
        ("分月科目发生及余额表", "monthly_movement"),
        ("基础数据-科目", "basic_data"),
    ]
