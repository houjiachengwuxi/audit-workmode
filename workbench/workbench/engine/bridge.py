# -*- coding: utf-8 -*-
"""查证系统 ↔ 底稿系统 的**只读**打通（复刻「审计处理 → 审计底稿系统 ▶」）。

原版三个子项
------------
``eCPA底稿系统(D)`` / ``底稿数据同步`` / ``底稿选项(O)...``（原版即置灰）。

复刻边界（诚实声明）
--------------------
本项目全程**只读**（硬约束：不得修改目标程序或数据库文件）。原版「底稿数据同步」
是把查证系统的审定数据**写进**底稿库；本复刻**不写库**，改为产出
**跨库对账结果 + 同步方案**：哪些科目/凭证/辅助核算两侧一致、哪些有差异、差多少、
哪些项需要同步。判定与符号规则全部写在方法 docstring 中，可复核。

两个系统的数据分工
------------------
- **查证系统**（``.ecpa`` / 紧凑 JSONL）：科目余额、凭证明细、辅助核算（``extras``）
- **底稿系统**（``.eadt``）：上述 + 底稿注册 / 命名区域 / 单元格 + **审定试算平衡表**
  ``TrialBalance``（未审 ``QC``/``QM``、账项调整 ``AdjustJF/DF``、重分类调整
  ``CFLAdjustJF/DF``、审定 ``QCAdjusted``/``QMAdjusted``）

底稿库**同时含查证数据与底稿数据**——这正是原版"同步"的落点：查证一侧的数据被写入
底稿库，随后在底稿库上做调整与审定。因此本桥接既支持 **跨库**（查证 .ecpa ↔ 底稿 .eadt），
也支持 **同库自校**（底稿库内 AccountBalance ↔ TrialBalance）。
"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, ClassVar, Optional

import pandas as pd

from .analysis import AnalysisResult

__all__ = ["CrossSystemBridge"]

logger = logging.getLogger(__name__)

TOL = 0.01


def _num(frame: pd.DataFrame, column: str) -> pd.Series:
    if column not in frame.columns:
        return pd.Series([0.0] * len(frame), index=frame.index, dtype="float64")
    return pd.to_numeric(frame[column], errors="coerce").fillna(0.0)


def _blank(frame: pd.DataFrame, column: str) -> pd.Series:
    if column not in frame.columns:
        return pd.Series([True] * len(frame), index=frame.index)
    s = frame[column].astype("object")
    return s.isna() | s.astype(str).str.strip().str.lower().isin({"", "nan", "none", "nat", "null"})


def _txt(value: Any) -> str:
    """NaN/None 安全的文本取值（返回去空白字符串）。"""
    if value is None:
        return ""
    try:
        if pd.isna(value):
            return ""
    except (TypeError, ValueError):  # 列表/数组等不可判等类型
        pass
    return str(value).strip()


_DOTNET_DATE_RE = re.compile(r"/Date\((-?\d+)\)/")


def _dotnet_date(value: Any) -> str:
    """把 .NET JSON 日期 ``/Date(毫秒)/`` 解析为本地时间文本；无法解析时原样返回。"""
    text = _txt(value)
    match = _DOTNET_DATE_RE.search(text)
    if not match:
        return text
    try:
        return datetime.fromtimestamp(int(match.group(1)) / 1000).strftime("%Y-%m-%d %H:%M:%S")
    except (ValueError, OSError, OverflowError):
        return text


@dataclass
class CrossSystemBridge:
    """查证账套 ↔ 底稿账套的只读桥接与对账。

    ``check`` = 查证系统账套（.ecpa / 紧凑 JSONL）；``workpaper`` = 底稿系统账套（.eadt）。
    两者可以是**同一业务**的两个库（跨库打通），也可以是同一 .eadt 的自校。
    """

    check: Any
    workpaper: Any

    # ------------------------------------------------------------------ 工具 --
    @staticmethod
    def _extras(ledger: Any, key: str) -> pd.DataFrame:
        ex = getattr(ledger, "extras", None)
        frame = ex.get(key) if isinstance(ex, dict) else None
        return frame if isinstance(frame, pd.DataFrame) else pd.DataFrame()

    @staticmethod
    def _code_series(frame: pd.DataFrame, column: str = "AccountCode") -> pd.Series:
        if column not in frame.columns:
            return pd.Series([""] * len(frame), index=frame.index)
        return frame[column].astype(str).str.strip()

    @staticmethod
    def _rows(ledger: Any, attr: str) -> int:
        """取实体行数（DataFrame 直接用 ``len``，避免把 DataFrame 当真值判断）。"""
        frame = getattr(ledger, attr, None)
        return len(frame) if isinstance(frame, pd.DataFrame) else 0

    # ============================================================ 1 底稿库概览
    def overview(self) -> AnalysisResult:
        """底稿库概览：目录 / 底稿 / 命名区域 / 单元格 / 外部表注册 / 辅助核算 / 勾稽公式。"""
        w = self.workpaper
        rows: list[dict[str, Any]] = []

        def add(名称: str, 值: Any, 说明: str) -> None:
            rows.append({"项目": 名称, "值": 值, "说明": 说明})

        add("底稿目录数", len(self._extras(w, "wp_folders")), "表 Folder")
        add("底稿数", self._rows(w, "workpapers"), "表 Workpaper")
        add("命名区域数", self._rows(w, "workpaper_data_names"),
            "表 WorkPaperDataName（取数值的落点）")
        add("单元格数", self._rows(w, "workpaper_data"), "表 WorkPaperData")
        add("外部表注册数", len(self._extras(w, "wp_external_tables")),
            "表 ExternalTable（WorkpaperID ↔ K_* 明细表）")
        add("底稿库辅助核算行数", len(self._extras(w, "wp_aux_balances")), "表 AccountBalanceItem")
        add("底稿库勾稽公式数", len(self._extras(w, "wp_check_formulas")), "表 CheckFormula")
        add("审计项目数", len(self._extras(w, "wp_audit_items")), "表 AuditItem")
        add("检查清单数", len(self._extras(w, "wp_check_lists")), "表 CheckList")
        add("审定试算表行数", self._rows(w, "trial_balance"), "表 TrialBalance")
        add("调整台账行数", self._rows(w, "adjustments"), "表 Adjustment")
        detail_index = self._extras(w, "wp_detail_index")
        add("K_ 明细表数", len(detail_index), "K_<底稿ID>_<区域>（底稿明细数据主权方）")

        df = pd.DataFrame(rows)
        return AnalysisResult(
            "底稿库概览", df,
            {"数据来源": str(getattr(w, "source", "") or "（未记录）"),
             "notes": ["底稿库（.eadt）同时含查证数据与底稿数据——原版「底稿数据同步」的落点",
                       "K_<底稿ID>_<区域> 明细表（底稿明细数据主权方）已随本轮加载，"
                       "键为 extras['wp_detail::<表名>']"]},
        )

    # ==================================================== 2 科目余额跨库对账
    def compare_account_balance(self) -> AnalysisResult:
        """科目余额对账：**查证系统** vs **底稿系统** 的科目余额逐项比对。

        比对列：期初 ``QCYE`` / 期末 ``QMYE`` / 累计借 ``LJJF`` / 累计贷 ``LJDF``。
        差异 > :data:`TOL` 的行全部列出（含仅单侧存在的科目）——用于判断
        查证数据是否已完整、同版本地同步进底稿库。
        """
        c, w = self.check, self.workpaper
        cb, wb = getattr(c, "balances", None), getattr(w, "balances", None)
        if cb is None or len(cb) == 0:
            return AnalysisResult("科目余额对账", pd.DataFrame(),
                                  {"结论": "不可比（查证账套无余额数据）"})
        if wb is None or len(wb) == 0:
            return AnalysisResult("科目余额对账", pd.DataFrame(),
                                  {"结论": "不可比（底稿账套无余额数据）"})

        left = cb[["AccountCode"] + [x for x in ("AccountName", "QCYE", "QMYE", "LJJF", "LJDF") if x in cb.columns]].copy()
        right = wb[["AccountCode"] + [x for x in ("QCYE", "QMYE", "LJJF", "LJDF") if x in wb.columns]].copy()
        left["_code"] = self._code_series(left)
        right["_code"] = self._code_series(right)
        cols = [x for x in ("QCYE", "QMYE", "LJJF", "LJDF")]
        merged = left.merge(right, on="_code", how="outer", suffixes=("_查证", "_底稿"), indicator=True)

        for col in cols:
            lcol, rcol = f"{col}_查证", f"{col}_底稿"
            merged[f"{col}差额"] = (_num(merged, lcol) - _num(merged, rcol)).round(2)

        diff_cols = [f"{col}差额" for col in cols]
        has_diff = merged[diff_cols].abs().max(axis=1) > TOL
        only_left = merged["_merge"] == "left_only"
        only_right = merged["_merge"] == "right_only"

        out = merged[has_diff | only_left | only_right].copy()
        out["差异类型"] = "一致"
        out.loc[only_left.reindex(out.index, fill_value=False), "差异类型"] = "仅查证侧有"
        out.loc[only_right.reindex(out.index, fill_value=False), "差异类型"] = "仅底稿侧有"
        out.loc[has_diff.reindex(out.index, fill_value=False) & (out["差异类型"] == "一致"), "差异类型"] = "金额不同"
        out = out.rename(columns={"_code": "科目编码"})
        keep = ["科目编码", "AccountName", "差异类型"] + cols + diff_cols
        out = out[[x for x in keep if x in out.columns]].sort_values(
            "科目编码", key=lambda s: s.astype(str)).reset_index(drop=True)

        n_common = int((merged["_merge"] == "both").sum())
        return AnalysisResult(
            "科目余额对账", out,
            {"查证科目数": int(len(cb)), "底稿科目数": int(len(wb)), "共有科目": n_common,
             "仅查证侧": int(only_left.sum()), "仅底稿侧": int(only_right.sum()),
             "金额不同科目": int((has_diff & ~only_left & ~only_right).sum()),
             "结论": "两侧科目余额完全一致" if out.empty else "存在差异，见下表",
             "notes": ["余额取自然方向正值口径；差额 = 查证 − 底稿（容差 0.01）",
                       "「仅单侧有」通常意味着该科目未同步 / 版本不同，需优先核查"]},
        )

    # ==================================================== 3 凭证跨库对账
    def compare_vouchers(self) -> AnalysisResult:
        """凭证层对账：行数 / 借贷合计 / 凭证张数（键 = 日期+凭证字+凭证号）。"""
        c, w = self.check, self.workpaper
        cv, wv = getattr(c, "vouchers", None), getattr(w, "vouchers", None)
        if cv is None or len(cv) == 0 or wv is None or len(wv) == 0:
            return AnalysisResult("凭证对账", pd.DataFrame(),
                                  {"结论": "不可比（两侧均需有凭证明细）"})

        def stat(v: pd.DataFrame, tag: str) -> dict[str, Any]:
            jf = float(_num(v, "JF").sum())
            df_ = float(_num(v, "DF").sum())
            keys = (v["Date"].astype(str).str[:10] + "|" + v.get("VoucherType", pd.Series([""] * len(v))).astype(str)
                    + "|" + v.get("VoucherNumber", pd.Series([""] * len(v))).astype(str))
            return {f"分录行数_{tag}": int(len(v)), f"借方合计_{tag}": round(jf, 2),
                    f"贷方合计_{tag}": round(df_, 2), f"凭证张数_{tag}": int(keys.nunique())}

        rows = [stat(cv, "查证"), stat(wv, "底稿")]
        merged = {**rows[0], **rows[1]}
        df = pd.DataFrame([merged])
        diffs = {
            "行数差": merged["分录行数_查证"] - merged["分录行数_底稿"],
            "借方合计差": round(merged["借方合计_查证"] - merged["借方合计_底稿"], 2),
            "贷方合计差": round(merged["贷方合计_查证"] - merged["贷方合计_底稿"], 2),
            "凭证张数差": merged["凭证张数_查证"] - merged["凭证张数_底稿"],
        }
        consistent = all(abs(v) < TOL if isinstance(v, float) else v == 0 for v in diffs.values())
        return AnalysisResult(
            "凭证对账", df,
            {"差异": diffs, "结论": "两侧凭证完全一致" if consistent else "存在差异",
             "notes": ["凭证主键 = 日期 + 凭证字 + 凭证号（本账套 VoucherID 为行级 ID，不可当主键）"]},
        )

    # ================================================= 4 底稿审定链自校（TrialBalance）
    def verify_audited_chain(self) -> AnalysisResult:
        """底稿库**审定链**校验：``审定数 = 未审数 ± 调整``（方向感知）。

        规则（**实测华泰底稿库 9 个含调整行 100% 可解释**）：

        - 明细报表行按自身方向取号：``借方`` → ``QM + Δ``；``贷方`` → ``QM − Δ``；
        - 合计行（``Direction`` 为空）→ 一律 ``QM + Δ``；
        - 其中 ``Δ = (AdjustJF − AdjustDF) + (CFLAdjustJF − CFLAdjustDF)``
          （账项调整 + 重分类调整，重分类 ``CFL`` 即原版 CFLAdjust 列）。

        不一致行（> :data:`TOL`）逐行列出，便于定位调整落入错误。
        """
        t = getattr(self.workpaper, "trial_balance", None)
        if t is None or len(t) == 0:
            return AnalysisResult("审定链校验", pd.DataFrame(),
                                  {"notes": ["底稿库无 TrialBalance（审定试算平衡表）"]})
        need = {"QM", "QMAdjusted"}
        if not need.issubset(t.columns):
            return AnalysisResult("审定链校验", pd.DataFrame(),
                                  {"notes": [f"TrialBalance 缺列：{sorted(need - set(t.columns))}"]})

        delta = ((_num(t, "AdjustJF") - _num(t, "AdjustDF"))
                 + (_num(t, "CFLAdjustJF") - _num(t, "CFLAdjustDF")))
        direction = t["Direction"].astype(str) if "Direction" in t.columns else pd.Series([""] * len(t))
        is_credit = direction.str.contains("贷")
        expected = _num(t, "QM") + delta.where(~is_credit, -delta)
        diff = (_num(t, "QMAdjusted") - expected).round(2)

        df = pd.DataFrame({
            "项目": (t["Item"] if "Item" in t.columns else pd.Series([""] * len(t))).astype(str),
            "方向": direction.values,
            "期初未审": _num(t, "QC").round(2),
            "期末未审": _num(t, "QM").round(2),
            "账项调整": (_num(t, "AdjustJF") - _num(t, "AdjustDF")).round(2),
            "重分类调整": (_num(t, "CFLAdjustJF") - _num(t, "CFLAdjustDF")).round(2),
            "期末审定": _num(t, "QMAdjusted").round(2),
            "按规则应有审定": expected.round(2),
            "差异": diff,
        })
        nonzero = delta.abs() > 0.005
        bad = df[df["差异"].abs() > TOL]
        return AnalysisResult(
            "审定链校验", df[nonzero | (df["差异"].abs() > TOL)].reset_index(drop=True),
            {"试算表行数": int(len(t)), "含调整行数": int(nonzero.sum()),
             "规则不符行数": int(len(bad)),
             "结论": "审定数 = 未审数 ± 调整（方向感知）全部成立" if bad.empty else "存在不符行，需查明",
             "notes": ["Δ = (账项调整借−贷) + (重分类调整借−贷)；贷方行取 −Δ，合计行与借方行取 +Δ",
                       "该规则经华泰底稿库实测：9 个含调整行 100% 可解释（0 例外）"]},
        )

    # ================================================= 5 辅助核算跨库对账
    def compare_aux(self) -> AnalysisResult:
        """辅助核算余额对账：查证 ``extras['aux_balances']`` vs 底稿 ``extras['wp_aux_balances']``。

        两侧对辅助维度的命名体系不同（查证用「维度」中文名，底稿用 ``ItemTypeName``），
        故**按 (科目编码, 项目编码) 归一**后比对期末余额；维度名仅作展示。
        """
        ca = self._extras(self.check, "aux_balances")
        wa = self._extras(self.workpaper, "wp_aux_balances")
        if ca.empty and wa.empty:
            return AnalysisResult("辅助核算对账", pd.DataFrame(),
                                  {"结论": "不可比（两侧均无辅助核算数据，该账套未启用辅助核算）"})
        if ca.empty:
            return AnalysisResult("辅助核算对账", pd.DataFrame(),
                                  {"结论": "不可比（查证账套无辅助核算数据：extras.aux_balances 缺失）"})
        if wa.empty:
            return AnalysisResult("辅助核算对账", pd.DataFrame(),
                                  {"结论": "不可比（底稿账套无辅助核算数据：AccountBalanceItem 缺失）"})

        left = pd.DataFrame({
            "科目编码": ca["科目编码"].astype(str).str.strip(),
            "项目编码": ca["项目编码"].astype(str).str.strip(),
            "期末_查证": pd.to_numeric(ca["期末余额"], errors="coerce").fillna(0.0),
            "维度_查证": ca["维度"].astype(str),
        }).groupby(["科目编码", "项目编码"], as_index=False).agg(
            {"期末_查证": "sum", "维度_查证": "first"})

        right = pd.DataFrame({
            "科目编码": self._code_series(wa, "AccountCode"),
            "项目编码": wa["ItemCode"].astype(str).str.strip() if "ItemCode" in wa.columns else "",
            "期末_底稿": pd.to_numeric(wa["QMYE"], errors="coerce").fillna(0.0) if "QMYE" in wa.columns else 0.0,
            "维度_底稿": wa["ItemTypeName"].astype(str) if "ItemTypeName" in wa.columns else "",
        }).groupby(["科目编码", "项目编码"], as_index=False).agg(
            {"期末_底稿": "sum", "维度_底稿": "first"})

        merged = left.merge(right, on=["科目编码", "项目编码"], how="outer", indicator=True)
        merged["差额"] = (merged["期末_查证"].fillna(0) - merged["期末_底稿"].fillna(0)).round(2)
        bad = merged[(merged["差额"].abs() > TOL) | (merged["_merge"] != "both")]
        df = bad.drop(columns=["_merge"]).sort_values(["科目编码", "项目编码"]).reset_index(drop=True)
        return AnalysisResult(
            "辅助核算对账", df,
            {"查证组合数": int(len(left)), "底稿组合数": int(len(right)),
             "差异组合数": int(len(df)),
             "结论": "辅助核算余额完全一致" if df.empty else "存在差异",
             "notes": ["按 (科目编码, 项目编码) 归一后比较期末余额（容差 0.01）",
                       "两侧维度命名体系不同，维度列仅作展示、不参与匹配"]},
        )

    # ============================================= 7 底稿命名区域逐张核对
    #: ``K_*_明细表DATA`` 合计行的列约定（实测华泰底稿库；列名即「第N列」）
    #: 必须标注 ``ClassVar``——否则 ``@dataclass`` 会把它当成可变默认值的**字段**而报错。
    _K_COLUMNS: ClassVar[dict[str, str]] = {
        "期初余额": "第4列", "期末未审数": "第11列", "期末审定数": "第20列",
    }

    @staticmethod
    def _k_float(value: Any) -> Optional[float]:
        text = str(value if value is not None else "").replace(",", "").strip()
        if not text:
            return None
        try:
            return float(text)
        except ValueError:
            return None

    @classmethod
    def _k_total_row(cls, frame: pd.DataFrame) -> dict:
        """取 K_ 明细表的**合计行**：优先「合计」，否则取「小计」中期末未审列最大者。

        明细表内有分组小计（如「一、关联方 小计」全为 0）与表级总计，
        按期末未审列取绝对值最大者可稳定命中**表级总计**。
        """
        if frame.empty or "第1列" not in frame.columns:
            return {}
        records = frame.to_dict("records")

        def head(rec: dict) -> str:
            return str(rec.get("第1列", "")).replace(" ", "").replace("\u3000", "").strip()

        total = [r for r in records if head(r).startswith("合计")]
        if total:
            return total[-1]
        subtotal = [r for r in records if head(r).startswith("小计")]
        if not subtotal:
            return {}
        column = cls._K_COLUMNS["期末未审数"]
        return max(subtotal, key=lambda r: abs(cls._k_float(r.get(column)) or 0.0))

    def verify_detail_tables(self) -> AnalysisResult:
        """底稿命名区域**逐张核对**：``K_<底稿ID>_明细表DATA`` 合计行 ↔ 该底稿命名区域值。

        闭合链（实测华泰底稿库，0 例外）：

        - ``K_*_明细表DATA`` 的**合计行**：``第4列``=期初余额、``第11列``=期末未审数、
          ``第20列``=期末审定数（约定见 ``workbench/engine/workpaper.py:_K_TOTAL_COLUMN``）；
        - 同一底稿的 **``WorkPaperDataName`` 命名区域**里有同名项：``期初余额`` /
          ``期末未审数`` / ``期末审定数``；
        - 两者应逐项相等（容差 :data:`TOL`）——不等即说明底稿区域未随明细表刷新。

        命名区域缺失的项不判差异（标「无区域」），**不以缺失冒充一致**。
        """
        w = self.workpaper
        index = self._extras(w, "wp_detail_index")
        regions = getattr(w, "workpaper_data_names", None)
        if index.empty:
            return AnalysisResult("底稿命名区域核对", pd.DataFrame(),
                                  {"结论": "不可比（底稿库无 K_ 明细表）"})
        if regions is None or len(regions) == 0:
            return AnalysisResult("底稿命名区域核对", pd.DataFrame(),
                                  {"结论": "不可比（底稿库无 WorkPaperDataName 命名区域）"})

        # (底稿ID, 区域名) -> 值
        region_map: dict[tuple[int, str], Any] = {}
        for rec in regions.to_dict("records"):
            try:
                wid = int(rec.get("WorkPaperID"))
            except (TypeError, ValueError):
                continue
            region_map[(wid, str(rec.get("RegionName", "")))] = rec.get("vData")

        meta: dict[int, dict] = {}
        wps = getattr(w, "workpapers", None)
        if wps is not None and len(wps) > 0 and {"ID", "sName"} <= set(wps.columns):
            for rec in wps.to_dict("records"):
                meta[rec["ID"]] = rec

        rows: list[dict[str, Any]] = []
        for rec in index.to_dict("records"):
            if str(rec.get("区域")) != "明细表DATA":
                continue
            table = str(rec.get("表名"))
            try:
                wid = int(rec.get("底稿ID"))
            except (TypeError, ValueError):
                continue
            frame = self._extras(w, f"wp_detail::{table}")
            total = self._k_total_row(frame)
            info = meta.get(wid, {})
            row: dict[str, Any] = {
                "底稿ID": wid,
                "底稿": str(info.get("sName", "")),
                "索引号": str(info.get("IndexNo", "") or ""),
                "表名": table,
                "合计行": str(total.get("第1列", "")).strip() if total else "（未找到）",
            }
            bad = 0
            missing = 0
            for label, column in self._K_COLUMNS.items():
                k_value = self._k_float(total.get(column)) if total else None
                region_value = region_map.get((wid, label))
                row[f"K_{label}"] = k_value
                row[label] = self._k_float(region_value)
                if region_value in (None, "") or k_value is None:
                    row[f"{label}差异"] = None
                    missing += 1
                    continue
                diff = round((self._k_float(region_value) or 0.0) - k_value, 2)
                row[f"{label}差异"] = diff
                if abs(diff) > TOL:
                    bad += 1
            if bad:
                row["结论"] = "存在差异"
            elif missing:
                row["结论"] = "部分无区域"
            else:
                row["结论"] = "一致"
            rows.append(row)

        if not rows:
            return AnalysisResult("底稿命名区域核对", pd.DataFrame(),
                                  {"结论": "不可比（无 明细表DATA 类 K_ 表）"})
        df = pd.DataFrame(rows).sort_values("底稿ID").reset_index(drop=True)
        n_bad = int((df["结论"] == "存在差异").sum())
        n_partial = int((df["结论"] == "部分无区域").sum())
        return AnalysisResult(
            "底稿命名区域核对", df,
            {"核对底稿数": int(len(df)), "一致": int((df["结论"] == "一致").sum()),
             "存在差异": n_bad, "部分无区域": n_partial,
             "结论": "明细表合计与命名区域逐张一致" if n_bad == 0 else "存在未同步的底稿区域",
             "notes": ["闭合链：K_*_明细表DATA 合计行 ↔ 同一底稿的 WorkPaperDataName 命名区域",
                       "列约定：第4列=期初余额、第11列=期末未审数、第20列=期末审定数",
                       "命名区域未暴露某项者标「部分无区域」——不判差异、也不冒充一致"
                       "（实测明细表底稿的命名区域通常只暴露 期末未审数/期末审定数）"]},
        )

    # ============================================== 8 勾稽规则对账（CheckFormula）
    #: 我方规则包（模板库口径：eCPA CheckFormula 114 + 白皮书附录 A.3 22）
    _RECON_RULES_PATH: ClassVar[Path] = (
        Path(__file__).resolve().parents[1] / "rules" / "recon_rules.json"
    )

    @staticmethod
    def _norm_expr(expression: Any) -> str:
        """表达式归一：去掉全部空白（``BBQC( "x" ) `` 与 ``BBQC("x")`` 视为同一）。"""
        return "".join(str(expression if expression is not None else "").split())

    def _own_rules(self) -> list[dict]:
        try:
            payload = json.loads(self._RECON_RULES_PATH.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return []
        return [i for i in payload.get("items", []) if i.get("source") == "eCPA CheckFormula"]

    def _workpaper_names(self) -> dict[int, str]:
        """``Workpaper.ID -> sName``（缺表/缺列时返回空字典）。"""
        names: dict[int, str] = {}
        workpapers = getattr(self.workpaper, "workpapers", None)
        if workpapers is not None and len(workpapers) and {"ID", "sName"} <= set(workpapers.columns):
            for rec in workpapers.to_dict("records"):
                try:
                    names[int(rec["ID"])] = _txt(rec.get("sName"))
                except (TypeError, ValueError):
                    continue
        return names

    def _rule_workpapers(self) -> dict[str, list[tuple[int, str]]]:
        """``CheckFormulaID -> [(WorkPaperID, sName), ...]``（底稿库 ``CheckFormulaRelate``）。

        **这是权威归属**：``CheckFormula.WorkPaperID`` 是**模板库编号**，与项目账套
        ``Workpaper.ID`` 不一致（实测华泰 14/14 全不符）；``CheckFormulaRelate`` 才指向
        项目实际底稿（14 条全部命中 ``Workpaper`` 表）。

        本方法**只认权威来源**：``CheckFormulaRelate`` 缺失/为空时返回空字典。
        规则执行口径的兜底见 :meth:`_fallback_owners`（仅在 ``live_rules`` 中启用）。
        """
        relate = self._extras(self.workpaper, "edt::CheckFormulaRelate")
        if relate.empty or not {"CheckFormulaID", "WorkPaperID"} <= set(relate.columns):
            return {}
        names = self._workpaper_names()
        out: dict[str, list[tuple[int, str]]] = {}
        for rec in relate.to_dict("records"):
            rid = _txt(rec.get("CheckFormulaID"))
            try:
                wid = int(rec.get("WorkPaperID"))
            except (TypeError, ValueError):
                continue
            if not rid:
                continue
            pair = (wid, names.get(wid, ""))
            bucket = out.setdefault(rid, [])
            if pair not in bucket:
                bucket.append(pair)
        return out

    def _fallback_owners(self, cf: pd.DataFrame) -> dict[str, list[tuple[int, str]]]:
        """SPEC F-06 兜底：``CheckFormulaRelate`` 为空时用 ``CheckFormula.WorkPaperID``。

        **只用于规则执行口径**（``live_rules``），不进入「规则↔底稿归属」报告——
        后者必须保持"无权威来源即不可比"，避免把模板库编号当项目归属展示。
        """
        from workbench.ecpa_semantics import rules as ecpa_rules

        names = self._workpaper_names()
        mapping = ecpa_rules.resolve_attribution([], cf)
        out = {rid: [(wid, names.get(wid, "")) for wid in wids]
               for rid, wids in mapping.items()}
        if out:
            logger.info("[bridge] CheckFormulaRelate 不可用，live_rules 已回退 "
                        "CheckFormula.WorkPaperID 归属：%d 条", len(out))
        return out

    def live_rules(self) -> list[dict]:
        """把底稿库 ``CheckFormula``（现场项目规则）转为**统一 R3 规则格式**。

        映射（与 :mod:`workbench.engine.recon.executor` 的规则包同构）：

        - ``rule_id`` = ``ECPA-<CheckFormulaID>``；``name`` = ``Message``
        - ``level``：``CheckType`` 0→表内、1→表间；``severity``：``Import`` 0→stop、其余→warn
        - ``expression`` = ``Formula <Relation> Formula2``

        产出可直接交给 ``ReconEngine.from_ledger(ledger, rules_path=...)`` 使用——
        即**用项目自己的规则**跑勾稽，而非模板库口径。
        """
        cf = self._extras(self.workpaper, "wp_check_formulas")
        if cf.empty:
            return []
        owners = self._rule_workpapers() or self._fallback_owners(cf)
        rules: list[dict] = []
        for rec in cf.to_dict("records"):
            rid = str(rec.get("CheckFormulaID", "")).strip()
            if not rid:
                continue
            formula = str(rec.get("Formula", "") or "")
            formula2 = str(rec.get("Formula2", "") or "")
            relation = str(rec.get("Relation", "") or "=").strip() or "="
            ctype = str(rec.get("CheckType", "")).strip()
            raw = {k: (None if pd.isna(v) else v) for k, v in rec.items()}
            linked = owners.get(rid, [])
            rules.append({
                "rule_id": f"ECPA-{rid}",
                "name": str(rec.get("Message", "") or ""),
                "source": "eCPA CheckFormula(现场)",
                "level": "表内" if ctype in ("0", "0.0") else "表间",
                "expression": f"{formula} {relation} {formula2}".strip(),
                "severity": "stop" if str(rec.get("Import", "0")).strip() in ("0", "0.0") else "warn",
                "on_fail": "生成核查任务",
                "attribution_rules": [],
                # 归属底稿来自 CheckFormulaRelate（**不是** CheckFormula.WorkPaperID）
                "workpaper_ids": [wid for wid, _name in linked],
                "workpaper_names": [name for _wid, name in linked],
                "raw": raw,
            })
        return rules

    def write_live_rules(self, out_dir: str | Path) -> Path:
        """把现场规则包写入 ``out_dir/recon_rules_现场.json``（供 ``ReconEngine`` 直接加载）。"""
        target = Path(out_dir)
        target.mkdir(parents=True, exist_ok=True)
        path = target / "recon_rules_现场.json"
        payload = {
            "meta": {
                "description": "勾稽规则包（来源：底稿库 CheckFormula，现场项目规则）",
                "source": str(getattr(self.workpaper, "source", "") or ""),
                "counts": {"ecpa_live": len(self.live_rules())},
            },
            "items": self.live_rules(),
        }
        path.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
        return path

    def compare_check_formulas(self) -> AnalysisResult:
        """勾稽规则**逐条对账**：底稿库现场 ``CheckFormula`` ↔ 我方规则包。

        关键发现（实测华泰底稿库，**必须知道**）：

        - 现场 ``CheckFormula`` **317 条**（内容去重 263），``IsUse`` 全为 True；
        - 我方 ``recon_rules.json`` 的 eCPA 部分为 **114 条**，源自**模板库** CSV；
        - **两套规则不同源**：``CheckFormulaID`` 口径共有仅 **10** 条，
          表达式内容口径共有也只有 **10** 条——因为**区域命名粒度不同**：
          模板库用科目名（``MXBData("应收账款","期初余额-净额")``），
          现场项目用底稿名（``MXBData("其他应付款明细表","期初余额")``）。

        故**不可按 ID 或内容直接套用**；本方法输出逐条对照表，标出「仅现场有」（待覆盖）
        与「仅我方有」（模板库口径残留），并可由 :meth:`live_rules` 生成现场规则包。
        """
        cf = self._extras(self.workpaper, "wp_check_formulas")
        if cf.empty:
            return AnalysisResult("勾稽规则对账", pd.DataFrame(),
                                  {"结论": "不可比（底稿库无 CheckFormula）"})
        own = self._own_rules()
        if not own:
            return AnalysisResult("勾稽规则对账", pd.DataFrame(),
                                  {"结论": "不可比（未找到我方规则包）"})

        own_by_expr = {self._norm_expr(i.get("expression")): i for i in own}
        own_ids = {str(i.get("rule_id", "")).replace("ECPA-", ""): i for i in own}

        rows: list[dict[str, Any]] = []
        live_exprs: set[str] = set()
        for rec in cf.to_dict("records"):
            rid = str(rec.get("CheckFormulaID", "")).strip()
            expr = f"{rec.get('Formula', '')} {rec.get('Relation', '=')} {rec.get('Formula2', '')}"
            key = self._norm_expr(expr)
            live_exprs.add(key)
            matched = own_by_expr.get(key)
            rows.append({
                "来源": "底稿库(现场)", "规则ID": rid,
                "层级": "表内" if str(rec.get("CheckType", "")).strip() in ("0", "0.0") else "表间",
                "表达式": expr, "说明": str(rec.get("Message", "") or ""),
                "覆盖状态": "内容一致" if matched else ("ID 相同" if rid in own_ids else "仅现场有"),
                "我方规则ID": (matched or {}).get("rule_id", ""),
            })
        for item in own:
            key = self._norm_expr(item.get("expression"))
            if key in live_exprs:
                continue
            rows.append({
                "来源": "我方规则包(模板库)", "规则ID": str(item.get("rule_id", "")).replace("ECPA-", ""),
                "层级": item.get("level", ""), "表达式": item.get("expression", ""),
                "说明": item.get("name", ""), "覆盖状态": "仅我方有", "我方规则ID": item.get("rule_id", ""),
            })

        df = pd.DataFrame(rows)
        live_ids = set(df.loc[df["来源"] == "底稿库(现场)", "规则ID"])
        both_ids = live_ids & set(own_ids)
        n_content = int((df["覆盖状态"] == "内容一致").sum())
        n_only_live = int((df["覆盖状态"] == "仅现场有").sum())
        n_only_own = int((df["覆盖状态"] == "仅我方有").sum())
        return AnalysisResult(
            "勾稽规则对账", df,
            {"现场规则数": int(len(cf)), "现场内容去重": int(len(live_exprs)),
             "我方规则数": int(len(own)),
             "ID口径共有": int(len(both_ids)), "内容口径共有": n_content,
             "仅现场有": n_only_live, "仅我方有": n_only_own,
             "结论": "两套规则**不同源**：区域命名粒度不同（模板库=科目名，现场=底稿名），"
                     "不可按 ID/内容直接套用；现场规则可用 live_rules() 生成规则包后直接驱动勾稽",
             "notes": ["现场规则 = 底稿库 CheckFormula（项目实际配置，IsUse 全 True）",
                       "我方规则包 = templates 种子 CSV(114) + 白皮书附录A.3(22)，属**模板库口径**",
                       "行动项：以「仅现场有」清单为待覆盖目标；用现场规则跑勾稽见 live_rules()/write_live_rules()"]},
        )

    # ==================== 8c-1 规则 ↔ 底稿归属（CheckFormulaRelate）—— 存量表接入
    def check_formula_workpapers(self) -> AnalysisResult:
        """**勾稽规则 ↔ 底稿归属**（底稿库 ``CheckFormulaRelate``，14 条）。

        为什么需要它：``CheckFormula.WorkPaperID`` 是**模板库编号**，与项目账套
        ``Workpaper.ID`` 对不上（实测华泰 14/14 全不符）；``CheckFormulaRelate`` 才是
        项目实际归属（14 条全部命中 ``Workpaper`` 表）。一条规则可归属多份底稿
        （如 ``A000000005`` 同时挂"未审利润表"与"试算平衡利润(期初)"）。
        """
        owners = self._rule_workpapers()
        if not owners:
            return AnalysisResult("勾稽规则↔底稿归属", pd.DataFrame(),
                                  {"结论": "不可比（底稿库无 CheckFormulaRelate）"})
        cf = self._extras(self.workpaper, "wp_check_formulas")
        by_id = ({str(rec.get("CheckFormulaID", "")).strip(): rec
                  for rec in cf.to_dict("records")} if not cf.empty else {})
        rows: list[dict[str, Any]] = []
        for rid, pairs in owners.items():
            rec = by_id.get(rid) or {}
            ctype = str(rec.get("CheckType", "")).strip()
            for wid, name in pairs:
                rows.append({
                    "规则ID": rid,
                    "说明": _txt(rec.get("Message"))[:60],
                    "层级": "表内" if ctype in ("0", "0.0") else "表间",
                    "级别": ("stop" if str(rec.get("Import", "0")).strip() in ("0", "0.0")
                             else "warn"),
                    "归属底稿ID": wid, "归属底稿": name,
                })
        df = pd.DataFrame(rows)
        per_rule = df.groupby("规则ID")["归属底稿ID"].nunique()
        return AnalysisResult(
            "勾稽规则↔底稿归属", df,
            {"关联条数": int(len(df)), "有归属的规则数": int(df["规则ID"].nunique()),
             "覆盖底稿数": int(df["归属底稿ID"].nunique()),
             "多底稿规则数": int((per_rule > 1).sum()),
             "结论": (f"{len(df)} 条归属关系，覆盖 {df['规则ID'].nunique()} 条规则 / "
                      f"{df['归属底稿ID'].nunique()} 份底稿；"
                      "归属取自 CheckFormulaRelate（规则表自带的 WorkPaperID 为模板库编号，不可用）")},
        )

    # ============================ 8b 原版勾稽结果对账（CheckErrMsg）—— 存量表接入
    def _live_engine(self):
        """用**现场规则**（``CheckFormula``）构建 :class:`ReconEngine`（惰性导入，避免环）。"""
        from .ledger import LedgerView
        from .recon.executor import ReconEngine

        return ReconEngine(self.workpaper, LedgerView.from_ledger(self.workpaper), self.live_rules())

    def reconcile_check_results(self) -> AnalysisResult:
        """**原版勾稽结果 ↔ 我方引擎** 逐条对账（底稿库 ``CheckErrMsg`` 表）。

        为什么这是"最高价值"的存量表：``CheckFormula`` 只能对**规则文本**（skipped
        309→23 那一轮做的就是文本/求值口径；本轮口径修复后为 12），而 ``CheckErrMsg`` 记的是原版软件**跑出来的
        取值**——``Value1``/``Value2`` 正是该规则左右两侧的原版数字，于是可以直接**验证
        我方取数引擎的正确性**（数字对不对），而不只是"规则认不认得"。

        口径（**实测确定，非约定**）：
        - ``CheckErrMsg`` 只存**未通过项**（``Passed`` 全 False），是"错误清单"而非全量结果；
        - ``Value1`` = ``Formula`` 一侧取值，``Value2`` = ``Formula2`` 一侧取值
          （判据：25 条中 23 条按此序逐值一致，反向口径 0 条命中）；
        - 我方一侧 = :class:`ReconEngine` 跑**同一套现场规则**（:meth:`live_rules`）后
          ``Finding.actual``（左）/ ``Finding.expected``（右）；
        - 判定：``一致`` / ``取值反向``（左右互换后一致，用于兜住口径差异）/ 
          ``不一致``（并列差额）/ ``不可对账``（该规则在我方 skipped 或未产出 finding）。

        实测（华泰 2024 底稿库，25 条）：**23 条逐值一致**；2 条不一致且均为
        「资产总计 = 负债及股东权益总计」（``A000000003`` 期初 / ``A000000004`` 期末）。
        差异**不在我方取数**：我方读到的``负债及股东权益总计``恰等于底稿库
        ``TrialBalance`` 自身的 ``负债合计 + 股东权益合计``（自洽），而原版留痕的差额
        为恒定的 16,609.23（期初期末同额）——属**原版留痕时点**与**底稿库当前审定状态**
        的差异，列为待人工确认，**不擅自"修正"**。
        """
        err = self._extras(self.workpaper, "edt::CheckErrMsg")
        if err.empty or "CheckFormulaID" not in err.columns:
            return AnalysisResult("原版勾稽结果对账", pd.DataFrame(),
                                  {"结论": "不可比（底稿库无 CheckErrMsg）"})
        cf = self._extras(self.workpaper, "wp_check_formulas")
        cf_by_id = {str(r.get("CheckFormulaID", "")).strip(): r for r in cf.to_dict("records")} \
            if not cf.empty else {}
        findings = {f.rule_id: f for f in self._live_engine().run_all().findings}

        def _f(value: Any) -> Optional[float]:
            if value is None or isinstance(value, bool):
                return None
            try:
                return float(value)
            except (TypeError, ValueError):
                return None

        def _same(a: Any, b: Any) -> bool:
            fa, fb = _f(a), _f(b)
            return fa is not None and fb is not None and abs(fa - fb) < TOL

        rows: list[dict[str, Any]] = []
        for rec in err.to_dict("records"):
            rid = str(rec.get("CheckFormulaID") or "").strip()
            rule = cf_by_id.get(rid) or {}
            finding = findings.get(f"ECPA-{rid}")
            v1, v2 = rec.get("Value1"), rec.get("Value2")
            left, right = getattr(finding, "actual", None), getattr(finding, "expected", None)
            status = getattr(finding, "status", "") if finding is not None else ""
            reconcilable = (finding is not None and status in ("executed", "program")
                            and _f(left) is not None and _f(right) is not None)
            if not reconcilable:
                verdict = "不可对账"
            elif _same(v1, left) and _same(v2, right):
                verdict = "一致"
            elif _same(v1, right) and _same(v2, left):
                verdict = "取值反向"
            else:
                verdict = "不一致"
            rows.append({
                "规则ID": rid,
                "说明": str(rule.get("Message", "") or "")[:60],
                "层级": "表内" if str(rule.get("CheckType", "")).strip() in ("0", "0.0") else "表间",
                "原版Value1": v1, "原版Value2": v2, "原版通过": rec.get("Passed"),
                "我方左值": left, "我方右值": right,
                "我方通过": getattr(finding, "passed", None), "我方状态": status,
                "左差额": (None if _f(v1) is None or _f(left) is None else round(_f(v1) - _f(left), 2)),
                "右差额": (None if _f(v2) is None or _f(right) is None else round(_f(v2) - _f(right), 2)),
                "对账结果": verdict,
            })

        df = pd.DataFrame(rows)
        n_ok = int((df["对账结果"] == "一致").sum())
        n_rev = int((df["对账结果"] == "取值反向").sum())
        n_bad = int((df["对账结果"] == "不一致").sum())
        n_skip = int((df["对账结果"] == "不可对账").sum())
        return AnalysisResult(
            "原版勾稽结果对账", df,
            {"原版留痕条数": int(len(df)),
             "逐值一致": n_ok, "取值反向": n_rev, "不一致": n_bad, "不可对账": n_skip,
             "结论": (f"原版 {len(df)} 条未通过项中，{n_ok} 条与我方引擎**逐值一致**"
                      + (f"；{n_bad} 条不一致（见「不一致」行，需人工确认口径/时点）" if n_bad else "")
                      + (f"；{n_skip} 条不可对账（我方该规则被跳过）" if n_skip else "")
                      + ("——我方取数引擎经原版结果验证通过" if not n_bad and not n_skip else "")),
             "notes": [
                 "CheckErrMsg 是原版**运行时留痕**的未通过项清单（Passed 全 False），非全量结果",
                 "Value1=Formula 侧、Value2=Formula2 侧（实测口径；反向口径 0 条命中）",
                 "不一致项应先核对底稿库 TrialBalance 当前值——若我方值与之自洽，则属"
                 "「原版留痕时点 ≠ 底稿库当前状态」，不得据原版留痕改动我方取数",
             ]},
        )

    # ==================== 8c 底稿体系内容（存量表接入：映射 / 程序表 / 说明模板）
    def audit_item_relations(self) -> AnalysisResult:
        """**审计项目 ↔ 科目 映射**（底稿库 ``AuditItemRelation``，存量表接入）。

        价值有两处，都已落地：
        1. **底稿定位的间接路径**：模板库口径规则用**科目名**，而底稿 ``AuditItem`` 是
           **上位审计项目**（``银行存款`` 归入 ``货币资金``）——直接等比必失配。
           该表已接入 :meth:`WorkpaperView.resolve_workpaper` 的 ②b 档
           （实测华泰：51 个映射科目中 **43 个** 原先无任何非模糊候选，接入后命中）。
        2. **审计项目归集**：给出"哪些科目归入哪个审计项目"，供按审计项目汇总科目余额。
        """
        rel = self._extras(self.workpaper, "edt::AuditItemRelation")
        if rel.empty or not {"AuditItemName", "AccountName"} <= set(rel.columns):
            return AnalysisResult("审计项目↔科目映射", pd.DataFrame(),
                                  {"结论": "不可比（底稿库无 AuditItemRelation）"})
        from .workpaper import WorkpaperView

        view = WorkpaperView.from_ledger(self.workpaper)
        rows: list[dict[str, Any]] = []
        for rec in rel.to_dict("records"):
            account, audit_item = _txt(rec.get("AccountName")), _txt(rec.get("AuditItemName"))
            if not account or not audit_item:
                continue
            candidates = [c for c in view.resolve_workpaper(account) if c["tier"] <= 2]
            indirect = [c for c in candidates if c["via"] == "auditrelation"]
            rows.append({
                "审计项目": audit_item, "科目": account,
                "可定位底稿数": len(candidates),
                "底稿（首个）": candidates[0]["name"] if candidates else "",
                "定位方式": ("仅映射" if indirect and len(indirect) == len(candidates)
                             else candidates[0]["via"] if candidates else "未命中"),
            })
        df = pd.DataFrame(rows)
        only_indirect = int((df["定位方式"] == "仅映射").sum()) if not df.empty else 0
        return AnalysisResult(
            "审计项目↔科目映射", df,
            {"映射条数": int(len(df)),
             "审计项目数": int(df["审计项目"].nunique()) if not df.empty else 0,
             "覆盖科目数": int(df["科目"].nunique()) if not df.empty else 0,
             "仅靠映射才能定位的科目数": only_indirect,
             "结论": f"{len(df)} 条映射、涉及 {df['审计项目'].nunique() if not df.empty else 0} 个审计项目；"
                     f"其中 {only_indirect} 个科目**只能**经「科目→审计项目」间接定位（否则必失配）"},
        )

    def check_programs(self) -> AnalysisResult:
        """**审计程序表**（底稿库 ``CheckListItem`` 607 条，存量表接入）。

        关联：``CheckListItem.CheckListCode`` → ``CheckListAudit``（清单↔审计项目）→
        ``CheckList``（清单名/复核人）。逐条给出 程序内容 / 认定 / 审计目标 / 执行状态，
        即原版「程序表」底稿的内容与执行留痕。
        """
        items = self._extras(self.workpaper, "edt::CheckListItem")
        if items.empty:
            return AnalysisResult("审计程序表", pd.DataFrame(),
                                  {"结论": "不可比（底稿库无 CheckListItem）"})
        audit_of = {}
        link = self._extras(self.workpaper, "edt::CheckListAudit")
        if not link.empty and {"CheckListCode", "AuditItemName"} <= set(link.columns):
            for rec in link.to_dict("records"):
                audit_of.setdefault(_txt(rec.get("CheckListCode")), _txt(rec.get("AuditItemName")))
        name_of = {}
        lists = self._extras(self.workpaper, "wp_check_lists")
        if not lists.empty and {"CheckListCode", "CheckListName"} <= set(lists.columns):
            for rec in lists.to_dict("records"):
                name_of[_txt(rec.get("CheckListCode"))] = _txt(rec.get("CheckListName"))

        rows: list[dict[str, Any]] = []
        for rec in items.to_dict("records"):
            code = _txt(rec.get("CheckListCode"))
            rows.append({
                "审计项目": audit_of.get(code, ""), "清单编码": code,
                "清单名称": name_of.get(code, ""),
                "序号": _txt(rec.get("RowNumber")), "索引号": _txt(rec.get("IndexNo")),
                "审计程序": _txt(rec.get("CheckProgram")),
                "已计划": bool(rec.get("Planed")) if rec.get("Planed") is not None else False,
                "执行标记": _txt(rec.get("ExecuteTag")) or "未执行",
                "执行人": _txt(rec.get("ExecuteBy")),
                "认定": _txt(rec.get("Assertions")), "审计目标": _txt(rec.get("Goals")),
            })
        df = pd.DataFrame(rows)
        done = int((df["执行标记"] != "未执行").sum())
        return AnalysisResult(
            "审计程序表", df,
            {"程序条数": int(len(df)), "清单数": int(df["清单编码"].nunique()),
             "涉及审计项目数": int(df.loc[df["审计项目"] != "", "审计项目"].nunique()),
             "已执行条数": done,
             "结论": f"共 {len(df)} 条审计程序（{df['清单编码'].nunique()} 份清单）；"
                     f"其中 {done} 条有执行标记——程序表内容与执行状态均来自底稿库原表"},
        )

    def audit_note_templates(self) -> AnalysisResult:
        """**审计说明模板**（底稿库 ``AuditNote`` 53 条，存量表接入）。

        每条给出「审计项目 / 科目 → 说明正文（``AuditNoteText``）+ 提示事项（``Tip``）」，
        即原版"底稿说明"的填写模板。**只读呈现，不代写结论**：正文含 ``l``、``×户``
        等原版占位符（Tab 与占位数字），原样保留以便人工按项目实际替换。
        """
        note = self._extras(self.workpaper, "edt::AuditNote")
        if note.empty:
            return AnalysisResult("审计说明模板", pd.DataFrame(),
                                  {"结论": "不可比（底稿库无 AuditNote）"})
        rows = [{
            "审计项目": _txt(rec.get("AuditItemName")), "科目": _txt(rec.get("AccountName")),
            "说明正文": _txt(rec.get("AuditNoteText")), "提示事项": _txt(rec.get("Tip")),
        } for rec in note.to_dict("records")]
        df = pd.DataFrame(rows)
        return AnalysisResult(
            "审计说明模板", df,
            {"模板条数": int(len(df)),
             "涉及审计项目数": int(df.loc[df["审计项目"] != "", "审计项目"].nunique()),
             "带科目维度的条数": int((df["科目"] != "").sum()),
             "结论": f"共 {len(df)} 条审计说明模板（原版占位符原样保留，供人工按项目实际替换）"},
        )

    # ==================== 8d 报表缺项 → AI 协助新建底稿（草案）
    def missing_report_item_drafts(self, client: Any = None) -> AnalysisResult:
        """**报表模板缺项**（如「其他应交款」）→ 调用 AI 协助生成**底稿草案**。

        口径（用户确认）：报表模板本身没有该项目时，**不做科目映射**，而是新建底稿；
        草案只给结构与依据，**金额一律留空**（"待填列"），须人工复核后补编。

        LLM 未配置密钥时走**证据驱动的确定性骨架**（``llm_mode="mock-fallback"``），
        不假装推理；配置密钥后同一条路径会真实调用模型。
        """
        from .gap_workpaper import build_draft, find_missing_report_items

        groups = find_missing_report_items(self.workpaper)
        if not groups:
            return AnalysisResult("报表缺项底稿草案", pd.DataFrame(),
                                  {"结论": "无缺项（现场规则的报表侧项目均可在 TrialBalance 取数）"})
        rows: list[dict[str, Any]] = []
        for group in groups:
            draft = build_draft(self.workpaper, group, client=client)
            rows.append({
                "缺项项目": group["item"], "所在报表": group["report_name"],
                "触发规则数": group["count"],
                "规则ID": "、".join(rule["id"] for rule in group["rules"]),
                "建议底稿名": draft.workpaper_name,
                "建议索引号": draft.index_no,
                "区域数": len(draft.regions),
                "建议程序数": len(draft.programs),
                "生成方式": draft.llm_mode,
                "需人工确认（前两项）": "；".join(draft.open_questions[:2]),
            })
        df = pd.DataFrame(rows)
        return AnalysisResult(
            "报表缺项底稿草案", df,
            {"缺项项目数": int(len(df)),
             "触发规则总数": int(df["触发规则数"].sum()),
             "结论": f"发现 {len(df)} 个报表缺项，已生成底稿草案（金额留空，须人工复核后补编）"},
        )

    def export_missing_item_drafts(self, out_dir: str | Path, client: Any = None) -> list[Path]:
        """把缺项底稿草案导出为 Excel（每项一个工作簿）；无 openpyxl 时降级 CSV。"""
        from .gap_workpaper import build_draft, export_drafts, find_missing_report_items

        drafts = [build_draft(self.workpaper, group, client=client)
                  for group in find_missing_report_items(self.workpaper)]
        return export_drafts(drafts, out_dir)

    # ==================== 8e 底稿侧损益月度发生额（ProfitData / ProfitData_Prev）
    def profit_monthly(self) -> AnalysisResult:
        """**底稿侧损益月度发生额**（``ProfitData`` 67×21 + ``ProfitData_Prev`` 67×16）。

        字段口径（实测华泰，两条恒等式均 **0 不符**）：

        - ``F1..F12`` = 各月发生额（按科目方向：贷方科目记贷方发生额，借方科目记借方发生额）；
        - ``ΣF1..F12 == FSAll``（全年）；
        - ``FSAll + TZJ − TZD + CFLJ − CFLD == FSAll_Adj``（账项调整 + 重分类调整 → 审定全年）；
        - ``ProfitData_Prev`` 为**上年同口径**（无调整列），用于同比。

        与 ``.ecpa`` 侧的 ``ProfitData`` **不同源**：本表来自底稿库，含审定调整，
        故可用于底稿侧的损益分析与同比，不可与查证侧数值直接混用。
        """
        cur = self._extras(self.workpaper, "edt::ProfitData")
        if cur.empty:
            return AnalysisResult("底稿侧损益月度发生额", pd.DataFrame(),
                                  {"结论": "不可比（底稿库无 ProfitData）"})
        prev = self._extras(self.workpaper, "edt::ProfitData_Prev")
        prev_map: dict[str, float] = {}
        if not prev.empty and {"KM_CodeID", "FSAll"} <= set(prev.columns):
            for rec in prev.to_dict("records"):
                number = pd.to_numeric(rec.get("FSAll"), errors="coerce")
                if not pd.isna(number):
                    prev_map[_txt(rec.get("KM_CodeID"))] = float(number)

        def _n(value: Any) -> float:
            number = pd.to_numeric(value, errors="coerce")
            return 0.0 if pd.isna(number) else float(number)

        months = [f"F{i}" for i in range(1, 13)]
        rows: list[dict[str, Any]] = []
        for rec in cur.to_dict("records"):
            code = _txt(rec.get("KM_CodeID"))
            row: dict[str, Any] = {"科目编码": code, "方向": _txt(rec.get("YEFX"))}
            for month in months:
                row[month] = _n(rec.get(month))
            row.update({
                "全年": _n(rec.get("FSAll")),
                "调整借": _n(rec.get("TZJ")), "调整贷": _n(rec.get("TZD")),
                "重分类借": _n(rec.get("CFLJ")), "重分类贷": _n(rec.get("CFLD")),
                "审定全年": _n(rec.get("FSAll_Adj")),
                "上年全年": prev_map.get(code),
            })
            last_year = prev_map.get(code)
            row["同比增减"] = None if last_year is None else round(row["全年"] - last_year, 2)
            row["同比%"] = (None if not last_year
                            else round((row["全年"] - last_year) / abs(last_year) * 100, 2))
            rows.append(row)

        df = pd.DataFrame(rows)
        debit = float(df.loc[df["方向"] == "借", "全年"].sum())
        credit = float(df.loc[df["方向"] == "贷", "全年"].sum())
        adjusted = int((df[["调整借", "调整贷", "重分类借", "重分类贷"]]
                        .abs().sum(axis=1) > 0.01).sum())
        month_gap = int(((df[months].sum(axis=1) - df["全年"]).abs() > 0.01).sum())
        adj_gap = int(((df["全年"] + df["调整借"] - df["调整贷"]
                        + df["重分类借"] - df["重分类贷"] - df["审定全年"]).abs() > 0.01).sum())
        last_total = df["上年全年"].sum()
        return AnalysisResult(
            "底稿侧损益月度发生额", df,
            {"科目数": int(len(df)),
             "贷方科目合计": round(credit, 2), "借方科目合计": round(debit, 2),
             "贷−借（损益净额）": round(credit - debit, 2),
             "上年合计": round(float(last_total), 2),
             "有调整/重分类的科目数": adjusted,
             "恒等式不符（Σ月=全年）": month_gap,
             "恒等式不符（全年±调整=审定）": adj_gap,
             "结论": (f"{len(df)} 个损益科目；本年合计 贷方 {credit:,.2f} / 借方 {debit:,.2f}，"
                      f"净额 {credit - debit:,.2f}；两条恒等式不符 {month_gap + adj_gap} 项")},
        )

    # ==================== 8g 底稿区域生成规则（eXLWorkPaperGen）—— 存量表接入
    def workpaper_generation(self) -> AnalysisResult:
        """**底稿区域生成规则**（``eXLWorkPaperGen`` 370×19，覆盖 250 份底稿）。

        逐条给出：子区域（审定表/明细表/凭证抽查表/往来询证函/…）、生成方式 ``iType``、
        表头/表尾行、科目模板（多为 ``{KM}``）、层级、**列映射** ``RelationSet``、
        生成脚本 ``eVBCode``（如 ``GenPZCCB`` / ``GenXZH2012``）、过滤条件、
        关联底稿 ``RelatedWPID``、``SaveExternal`` / ``KeepFormula``、区域名。

        **诚实边界**：``RelationSet`` 形如 ``第3列=46``，右侧是原版**字段 ID**，其字典
        不在底稿库内（需 REA 才能翻译），故**原样保留、不擅自赋义**；``iType`` 同理只给原值。
        """
        gen = self._extras(self.workpaper, "edt::eXLWorkPaperGen")
        if gen.empty:
            return AnalysisResult("底稿区域生成规则", pd.DataFrame(),
                                  {"结论": "不可比（底稿库无 eXLWorkPaperGen）"})
        names: dict[int, str] = {}
        workpapers = getattr(self.workpaper, "workpapers", None)
        if workpapers is not None and len(workpapers) and {"ID", "sName"} <= set(workpapers.columns):
            for rec in workpapers.to_dict("records"):
                try:
                    names[int(rec["ID"])] = _txt(rec.get("sName"))
                except (TypeError, ValueError):
                    continue

        rows: list[dict[str, Any]] = []
        for rec in gen.to_dict("records"):
            try:
                wid = int(rec.get("WorkPaperID"))
            except (TypeError, ValueError):
                continue
            related = rec.get("RelatedWPID")
            rows.append({
                "底稿ID": wid,
                "底稿名": names.get(wid, ""),
                "子区域": _txt(rec.get("SubAreaName")),
                "区域名": _txt(rec.get("AreaName")),
                "生成方式(iType)": _txt(rec.get("iType")),
                "表头行": _txt(rec.get("HeadRow")),
                "表尾行": _txt(rec.get("FootRow")),
                "合并": bool(rec.get("bCombine")) if rec.get("bCombine") is not None else False,
                "科目模板": _txt(rec.get("AccountName")),
                "层级": _txt(rec.get("iLevel")),
                "列映射(字段ID未解码)": _txt(rec.get("RelationSet")),
                "生成脚本": _txt(rec.get("eVBCode")),
                "过滤字段": _txt(rec.get("FilterField")),
                "关联底稿ID": (None if pd.isna(related) else int(related)),
                "另存外部": bool(rec.get("SaveExternal")) if rec.get("SaveExternal") is not None else False,
                "保留公式": bool(rec.get("KeepFormula")) if rec.get("KeepFormula") is not None else False,
            })

        df = pd.DataFrame(rows)
        mapping = int((df["列映射(字段ID未解码)"] != "").sum())
        scripts = int((df["生成脚本"] != "").sum())
        related = int(df["关联底稿ID"].notna().sum())
        areas = df["子区域"].value_counts().head(5).to_dict()
        return AnalysisResult(
            "底稿区域生成规则", df,
            {"规则数": int(len(df)), "覆盖底稿数": int(df["底稿ID"].nunique()),
             "含列映射": mapping, "含生成脚本": scripts, "含关联底稿": related,
             "子区域分布（前5）": areas,
             "结论": (f"{len(df)} 条生成规则，覆盖 {df['底稿ID'].nunique()} 份底稿；"
                      f"其中 {scripts} 条脚本生成、{mapping} 条带列映射（字段ID未解码）、"
                      f"{related} 条关联其他底稿")},
        )

    # ==================== 8h 底稿库字典（Dic*）—— 下拉/标签来源
    #: (标签, extras 键, 代码列, 名称列, 说明列, 分组列)
    _DICTIONARY_SPECS: ClassVar[tuple[tuple[str, str, str, str, str, str], ...]] = (
        ("调整原因", "edt::DicAdjustReason", "SpecialTagID", "TagText", "", ""),
        ("审计结论", "edt::DicAuditConclusion", "SpecialTagID", "TagText", "", ""),
        ("审计标签", "edt::DicAuditTag", "TagCode", "TagName", "TagComment", ""),
        ("检查清单标签", "edt::DicCheckListTag", "TagCode", "TagName", "TagComment", ""),
        ("其他标签", "edt::DicOtherTag", "ID", "TagName", "", "TagType"),
    )

    def dictionaries(self) -> AnalysisResult:
        """**底稿库字典表**（原版下拉/标签来源，``Dic*`` 5 张全量）。

        用途：还原原版录入界面的候选值——调整原因、审计结论、审计标签、清单标签、
        其他标签（是/否/不适用等）。**只呈现原值，不做同义归一**（尤其「审计结论」
        的原版话术与工作台三态闭集不同，映射须人工确认）。
        """
        rows: list[dict[str, Any]] = []
        counts: dict[str, int] = {}
        for label, key, code_col, name_col, note_col, group_col in self._DICTIONARY_SPECS:
            frame = self._extras(self.workpaper, key)
            if frame.empty:
                continue
            counts[label] = int(len(frame))
            for rec in frame.to_dict("records"):
                rows.append({
                    "字典": label,
                    "代码": _txt(rec.get(code_col)),
                    "名称": _txt(rec.get(name_col)),
                    "说明": _txt(rec.get(note_col)) if note_col else "",
                    "分组": _txt(rec.get(group_col)) if group_col else "",
                })
        if not rows:
            return AnalysisResult("底稿库字典", pd.DataFrame(),
                                  {"结论": "不可比（底稿库无 Dic* 字典表）"})
        df = pd.DataFrame(rows)
        return AnalysisResult(
            "底稿库字典", df,
            {"字典数": len(counts), "条目数": int(len(df)), "各字典条数": counts,
             "结论": (f"{len(counts)} 张字典共 {len(df)} 条；"
                      "原值呈现，未做同义归一（审计结论话术与工作台三态闭集不同）")},
        )

    # ==================== 8i 剩余存量表（15 张）：能赋义者赋义，不能赋义者原样呈现
    def _wp_names(self) -> dict[int, str]:
        """底稿 ID → 底稿名（``Workpaper`` 表）。"""
        names: dict[int, str] = {}
        workpapers = getattr(self.workpaper, "workpapers", None)
        if not isinstance(workpapers, pd.DataFrame) or workpapers.empty:
            return names
        if not {"ID", "sName"} <= set(workpapers.columns):
            return names
        for rec in workpapers.to_dict("records"):
            try:
                names[int(rec["ID"])] = _txt(rec.get("sName"))
            except (TypeError, ValueError):
                continue
        return names

    def adjustment_options(self) -> AnalysisResult:
        """**调整选项**（``AdjustmentOption`` 5×16）——调整分录的附带属性与缺陷说明。

        原版在调整分录之外还记录：汇总视图开关、调整性质 / 期间性质 / 必填规则、
        是否控制缺陷 / 是否值得关注、缺陷描述/原因/影响、相关金额、不调整原因、
        所属底稿表与最后修改留痕。

        **诚实边界**：``AdjustNature`` / ``PeriodNature`` / ``RequiredRule`` 是原版
        内部枚举，其取值字典不在底稿库内，故**原值呈现、不翻译**；本账套这三列均为空。
        """
        opt = self._extras(self.workpaper, "edt::AdjustmentOption")
        if opt.empty:
            return AnalysisResult("调整选项", pd.DataFrame(),
                                  {"结论": "不可比（底稿库无 AdjustmentOption）"})
        adjustments = getattr(self.workpaper, "adjustments", None)
        known: set[str] = set()
        if isinstance(adjustments, pd.DataFrame) and "AdjustNo" in adjustments.columns:
            known = {_txt(v) for v in adjustments["AdjustNo"].tolist()}
        rows: list[dict[str, Any]] = []
        for rec in opt.to_dict("records"):
            no = _txt(rec.get("AdjustNo"))
            rows.append({
                "调整编号": no,
                "已在调整台账": "是" if no in known else "否",
                "汇总视图(SumView)": _txt(rec.get("SumView")),
                "附加选项(ExtraOption)": _txt(rec.get("ExtraOption")),
                "调整性质(AdjustNature)": _txt(rec.get("AdjustNature")),
                "期间性质(PeriodNature)": _txt(rec.get("PeriodNature")),
                "必填规则(RequiredRule)": _txt(rec.get("RequiredRule")),
                "控制缺陷": _txt(rec.get("IsControlDefect")),
                "值得关注": _txt(rec.get("IsDeserveAttention")),
                "缺陷描述": _txt(rec.get("DefectDescription")),
                "缺陷原因": _txt(rec.get("DefectReason")),
                "缺陷影响": _txt(rec.get("DefectImpact")),
                "相关金额": _txt(rec.get("RelatedAmount")),
                "不调整原因": _txt(rec.get("NotAdjustReason")),
                "所属底稿表(SheetName)": _txt(rec.get("SheetName")),
                "最后修改人": _txt(rec.get("LastModifyUser")),
                "最后修改时间": _dotnet_date(rec.get("LastModifyDate")),
            })
        df = pd.DataFrame(rows)
        paired = int((df["已在调整台账"] == "是").sum())
        filled = int((df["调整性质(AdjustNature)"] != "").sum())
        return AnalysisResult(
            "调整选项", df,
            {"选项数": int(len(df)), "已在调整台账": paired, "已填调整性质": filled,
             "结论": (f"{len(df)} 条调整选项，{paired} 条能在调整台账中找到对应分录；"
                      f"{filled} 条已填调整性质（枚举原值呈现、未翻译）")},
        )

    def operator_assignments(self) -> AnalysisResult:
        """**审计分工表**（``OperatorAssign`` 84×4）——操作员 ↔ 审计项目。"""
        assign = self._extras(self.workpaper, "edt::OperatorAssign")
        if assign.empty:
            return AnalysisResult("审计分工", pd.DataFrame(),
                                  {"结论": "不可比（底稿库无 OperatorAssign）"})
        rows: list[dict[str, Any]] = []
        for rec in assign.to_dict("records"):
            rows.append({
                "序号(FGID)": _txt(rec.get("FGID")),
                "操作员": _txt(rec.get("UserID")),
                "审计项目": _txt(rec.get("AuditItemName")),
                "底稿标签(原值)": _txt(rec.get("WorkpaperTag")),
            })
        df = pd.DataFrame(rows)
        by_user = df["操作员"].value_counts().to_dict()
        by_item = df["审计项目"].value_counts().to_dict()
        return AnalysisResult(
            "审计分工", df,
            {"分工条数": int(len(df)), "操作员数": int(df["操作员"].nunique()),
             "审计项目数": int(df["审计项目"].nunique()),
             "各操作员条数": by_user,
             "审计项目分布（前5）": dict(list(by_item.items())[:5]),
             "结论": (f"{len(df)} 条分工，涉及 {df['操作员'].nunique()} 名操作员、"
                      f"{df['审计项目'].nunique()} 个审计项目")},
        )

    def operation_log(self) -> AnalysisResult:
        """**操作日志**（``tb_Log`` 168×5 + ``tb_LogType`` 7×2 + ``tb_Log_Detail`` 2×2）。

        价值：还原底稿库的**操作轨迹**（谁在何时做了什么），并把 ``LOG_TYPE`` 经
        ``tb_LogType`` 翻译成中文；``tb_Log_Detail`` 的异常详情按 ``LOG_ID`` 挂到对应日志。
        ``/Date(毫秒)/`` 是 .NET JSON 日期，可确定解析为本地时间。
        """
        log = self._extras(self.workpaper, "edt::tb_Log")
        if log.empty:
            return AnalysisResult("操作日志", pd.DataFrame(),
                                  {"结论": "不可比（底稿库无 tb_Log）"})
        type_map: dict[str, str] = {}
        types = self._extras(self.workpaper, "edt::tb_LogType")
        if not types.empty:
            for rec in types.to_dict("records"):
                type_map[_txt(rec.get("Log_Type"))] = _txt(rec.get("Log_TypeText"))
        detail_map: dict[str, str] = {}
        detail = self._extras(self.workpaper, "edt::tb_Log_Detail")
        if not detail.empty:
            for rec in detail.to_dict("records"):
                detail_map[_txt(rec.get("LOG_ID"))] = _txt(rec.get("LOG_DATA"))

        rows: list[dict[str, Any]] = []
        for rec in log.to_dict("records"):
            lid = _txt(rec.get("LOG_ID"))
            code = _txt(rec.get("LOG_TYPE"))
            rows.append({
                "日志ID": lid,
                "时间": _dotnet_date(rec.get("LOG_Date")),
                "类型码(LOG_TYPE)": code,
                "类型": type_map.get(code, ""),
                "操作员": _txt(rec.get("USER_ID")),
                "内容": _txt(rec.get("TEXT")),
                "详情": detail_map.get(lid, ""),
            })
        df = pd.DataFrame(rows)
        dates = [d for d in df["时间"].tolist() if len(d) == 19]
        by_type = df["类型"].value_counts().to_dict()
        anomalies = int((df["详情"] != "").sum())
        return AnalysisResult(
            "操作日志", df,
            {"日志条数": int(len(df)),
             "时间范围": (f"{min(dates)} ~ {max(dates)}" if dates else "无法解析"),
             "类型分布": by_type,
             "带异常详情的日志": anomalies,
             "结论": (f"{len(df)} 条操作日志"
                      + (f"（{min(dates)} ~ {max(dates)}）" if dates else "")
                      + f"，{anomalies} 条带异常详情；只读呈现，不改写底稿库")},
        )

    def workpaper_format_profile(self) -> AnalysisResult:
        """**底稿格式记录概览**（``WorkPaperFormat`` 1718×8）——按底稿汇总。

        **有意不赋义**：``FormatType`` 是原版内部枚举（线索上 9≈文本、11≈列宽、12≈行高），
        语义需 REA 才能确认，故只做**计数与分布**，并在列名上标注"未赋义"。
        ``FormatData/Col/Row`` 原值保留在底稿库，需要逐格还原时再取。
        """
        raw = self._extras(self.workpaper, "edt::WorkPaperFormat")
        if raw.empty:
            return AnalysisResult("底稿格式记录", pd.DataFrame(),
                                  {"结论": "不可比（底稿库无 WorkPaperFormat）"})
        names = self._wp_names()
        groups: dict[int, dict[str, Any]] = {}
        for rec in raw.to_dict("records"):
            try:
                wid = int(rec.get("WorkPaperID"))
            except (TypeError, ValueError):
                continue
            group = groups.setdefault(wid, {
                "name": _txt(rec.get("WorkPaperName")) or names.get(wid, ""),
                "count": 0, "types": {}, "tags": 0})
            group["count"] += 1
            ft = _txt(rec.get("FormatType"))
            group["types"][ft] = group["types"].get(ft, 0) + 1
            if _txt(rec.get("Tag")):
                group["tags"] += 1
        rows: list[dict[str, Any]] = []
        for wid in sorted(groups):
            group = groups[wid]
            dist = "；".join(f"{k}×{v}" for k, v in sorted(group["types"].items()))
            rows.append({
                "底稿ID": wid,
                "底稿名": group["name"],
                "格式记录数": group["count"],
                "FormatType种类": len(group["types"]),
                "各类型计数(原值)": dist,
                "Tag非空数": group["tags"],
            })
        df = pd.DataFrame(rows)
        overall: dict[str, int] = {}
        for group in groups.values():
            for k, v in group["types"].items():
                overall[k] = overall.get(k, 0) + v
        return AnalysisResult(
            "底稿格式记录", df,
            {"记录数": int(len(raw)), "覆盖底稿数": int(len(df)),
             "FormatType分布": dict(sorted(overall.items(), key=lambda kv: kv[1], reverse=True)),
             "结论": (f"{len(raw)} 条格式记录覆盖 {len(df)} 份底稿；"
                      "FormatType 为原版内部枚举，**未赋义**，仅做计数")},
        )

    def workpaper_generation_registry(self) -> AnalysisResult:
        """**底稿生成注册与原始布局**（``WorkpaperGen`` 1×14 + ``WorkpaperRaw`` 2×4）。

        - ``WorkpaperGen``：底稿级生成参数（``iType`` / 科目模板 / 关联底稿 / 区域名 /
          ``RelationSet`` / ``eVBCode``）。与 ``eXLWorkPaperGen`` 的区别：后者是**子区域**
          级，本表是**底稿**级。
        - ``WorkpaperRaw``：原版布局向量（空格分隔整数串），**语义未解码**，原样保留。
        """
        gen = self._extras(self.workpaper, "edt::WorkpaperGen")
        raw = self._extras(self.workpaper, "edt::WorkpaperRaw")
        if gen.empty and raw.empty:
            return AnalysisResult("底稿生成注册", pd.DataFrame(),
                                  {"结论": "不可比（底稿库无 WorkpaperGen / WorkpaperRaw）"})
        names = self._wp_names()
        rows: list[dict[str, Any]] = []

        def _wid(value: Any) -> Optional[int]:
            try:
                return int(value)
            except (TypeError, ValueError):
                return None

        for rec in gen.to_dict("records"):
            wid = _wid(rec.get("WorkPaperID"))
            code = _txt(rec.get("eVBCode"))
            rows.append({
                "底稿ID": wid, "底稿名": names.get(wid, "") if wid else "",
                "来源": "WorkpaperGen",
                "生成方式(iType)": _txt(rec.get("iType")),
                "科目模板": _txt(rec.get("AccountName")),
                "关联底稿ID": _txt(rec.get("RelatedWPID")),
                "区域名": _txt(rec.get("AreaName")),
                "生成脚本(行数)": len(code.splitlines()) if code else 0,
                "列映射(原值)": _txt(rec.get("RelationSet")).replace("\r\n", "|"),
                "RawData 字段数": "",
                "RawData 原文": "",
            })
        for rec in raw.to_dict("records"):
            wid = _wid(rec.get("WorkPaperID"))
            data = _txt(rec.get("RawData"))
            rows.append({
                "底稿ID": wid, "底稿名": names.get(wid, "") if wid else "",
                "来源": "WorkpaperRaw",
                "生成方式(iType)": "", "科目模板": "", "关联底稿ID": "",
                "区域名": "", "生成脚本(行数)": "", "列映射(原值)": "",
                "RawData 字段数": len(data.split()) if data else 0,
                "RawData 原文": data,
            })
        df = pd.DataFrame(rows)
        return AnalysisResult(
            "底稿生成注册", df,
            {"记录数": int(len(df)),
             "WorkpaperGen": int(len(gen)), "WorkpaperRaw": int(len(raw)),
             "结论": (f"底稿级生成注册 {len(gen)} 条 + 原始布局 {len(raw)} 条；"
                      "RelationSet 字段 ID 与原版布局向量均**原样呈现、未赋义**")},
        )

    def net_table_state(self) -> AnalysisResult:
        """**数据表更新台账**（``NetTableState`` 4×3）——哪张表最后被谁在何时更新。"""
        state = self._extras(self.workpaper, "edt::NetTableState")
        if state.empty:
            return AnalysisResult("数据表更新台账", pd.DataFrame(),
                                  {"结论": "不可比（底稿库无 NetTableState）"})
        rows: list[dict[str, Any]] = []
        for rec in state.to_dict("records"):
            rows.append({
                "数据表": _txt(rec.get("TableName")),
                "最后更新时间": _dotnet_date(rec.get("LastUpdateTime")),
                "最后更新人": _txt(rec.get("LastUpdateUser")),
            })
        df = pd.DataFrame(rows)
        dates = [d for d in df["最后更新时间"].tolist() if len(d) == 19]
        return AnalysisResult(
            "数据表更新台账", df,
            {"表数": int(len(df)),
             "最近更新": max(dates) if dates else "无法解析",
             "结论": (f"{len(df)} 张关键表留有更新留痕"
                      + (f"，最近一次 {max(dates)}" if dates else ""))},
        )

    def library_settings(self) -> AnalysisResult:
        """**底稿库系统设置 / 版本 / 脚本清单**（``Settings`` 44×3 + ``_Version`` 1×1 + ``Scripts`` 2×4）。

        **安全边界**：``Scripts.Code`` 是原版 eVB 脚本源码，**只统计规模、绝不执行**；
        设置项按原值呈现（``SetValue`` 的布尔/枚举不翻译）。
        """
        settings = self._extras(self.workpaper, "edt::Settings")
        version = self._extras(self.workpaper, "edt::_Version")
        scripts = self._extras(self.workpaper, "edt::Scripts")
        if settings.empty and version.empty and scripts.empty:
            return AnalysisResult("底稿库系统设置", pd.DataFrame(),
                                  {"结论": "不可比（底稿库无 Settings / _Version / Scripts）"})
        rows: list[dict[str, Any]] = []
        ver = ""
        for rec in version.to_dict("records"):
            ver = _txt(rec.get("Version"))
            rows.append({"类别": "版本", "键": "Version", "值": ver,
                         "说明": "底稿库格式版本（原值）"})
        for rec in settings.to_dict("records"):
            rows.append({
                "类别": "设置",
                "键": _txt(rec.get("SetID")),
                "值": _txt(rec.get("SetValue")),
                "说明": _txt(rec.get("Description")) or "（原版未填说明）",
            })
        for rec in scripts.to_dict("records"):
            code = _txt(rec.get("Code"))
            rows.append({
                "类别": "脚本",
                "键": _txt(rec.get("Name")),
                "值": f"{len(code)} 字符 / {len(code.splitlines()) if code else 0} 行",
                "说明": (_txt(rec.get("Remark")) or "（无备注）") + "；仅呈现，不执行",
            })
        df = pd.DataFrame(rows)
        return AnalysisResult(
            "底稿库系统设置", df,
            {"设置项数": int(len(settings)), "版本": ver or "未记录",
             "脚本数": int(len(scripts)),
             "脚本执行": "未执行（只读纪律 + 安全边界）",
             "结论": (f"版本 {ver or '未记录'}；设置 {len(settings)} 项、"
                      f"脚本 {len(scripts)} 个（代码未执行）")},
        )

    def legacy_mappings(self) -> AnalysisResult:
        """**历史映射与附注项定义**（``AccountAlternative`` + ``ReportItemHistory`` + ``FZItem``）。

        - ``AccountAlternative``：科目别名（如 ``税金及附加 → 营业税金及附加``），
          是原版**显示/匹配**用的历史口径。
        - ``ReportItemHistory``：报表项目历史映射（``KM → ReportItem``），
          ``iType/iRelation`` 为内部枚举，原值保留。
        - ``FZItem``：附注项定义（``KeyID/Caption/AuditItem/HeadNoteDef``）；本账套记录
          "本模板未内置附注格式，可选择 Excel 版附注或导入其他模板"——说明该底稿库
          **无内置附注版式**，附注须走 Excel/模板导入。
        """
        alt = self._extras(self.workpaper, "edt::AccountAlternative")
        hist = self._extras(self.workpaper, "edt::ReportItemHistory")
        fz = self._extras(self.workpaper, "edt::FZItem")
        if alt.empty and hist.empty and fz.empty:
            return AnalysisResult("历史映射与附注项", pd.DataFrame(),
                                  {"结论": "不可比（底稿库无 AccountAlternative / ReportItemHistory / FZItem）"})
        rows: list[dict[str, Any]] = []
        for rec in alt.to_dict("records"):
            rows.append({"类型": "科目别名", "键": _txt(rec.get("AccountName")),
                         "目标": _txt(rec.get("AlternativeName")),
                         "说明": "原版显示/匹配用的历史别名"})
        for rec in hist.to_dict("records"):
            rows.append({
                "类型": "报表项目历史", "键": _txt(rec.get("KM")),
                "目标": _txt(rec.get("ReportItem")),
                "说明": (f"iType={_txt(rec.get('iType'))}；"
                         f"iRelation={_txt(rec.get('iRelation'))}（枚举未赋义）"),
            })
        for rec in fz.to_dict("records"):
            head = _txt(rec.get("HeadNoteDef"))
            foot = _txt(rec.get("FootNoteDef"))
            rows.append({
                "类型": "附注项定义", "键": _txt(rec.get("KeyID")),
                "目标": _txt(rec.get("Caption")),
                "说明": (head or foot or "（无正文）")
                        + (f"；挂接审计项目：{_txt(rec.get('AuditItem'))}" if _txt(rec.get("AuditItem")) else ""),
            })
        df = pd.DataFrame(rows)
        counts = df["类型"].value_counts().to_dict()
        return AnalysisResult(
            "历史映射与附注项", df,
            {"条目数": int(len(df)), "各类型条数": counts,
             "结论": (f"{len(df)} 条：" + "、".join(f"{k} {v} 条" for k, v in counts.items())
                      + "；枚举字段原值呈现")},
        )

    # ============================================================ 6 同步方案
    def sync_plan(self) -> AnalysisResult:
        """**同步方案**（只读）：汇总各层对账结论，给出"是否需要同步、差异在哪"。

        原版会据此写库；本复刻按只读纪律**只出方案不落库**。
        """
        parts = {
            "科目余额": self.compare_account_balance(),
            "凭证": self.compare_vouchers(),
            "辅助核算": self.compare_aux(),
            "审定链": self.verify_audited_chain(),
            "底稿区域": self.verify_detail_tables(),
        }
        rows: list[dict[str, Any]] = []
        for name, res in parts.items():
            attrs = res.attrs or {}
            stat = str(attrs.get("结论", "") or "")
            if not stat:
                stat = "不可比" if attrs.get("notes") else "—"
            if "不可比" in stat:
                state = "不可比"
            elif "一致" in stat or "全部成立" in stat:
                state = "一致"
            else:
                state = "差异"
            rows.append({"层级": name, "状态": state, "结论": stat, "差异项数": int(len(res.frame))})
        df = pd.DataFrame(rows)
        need = [r["层级"] for r in rows if r["状态"] == "差异"]
        skip = [r["层级"] for r in rows if r["状态"] == "不可比"]
        return AnalysisResult(
            "底稿数据同步方案", df,
            {"需关注层级": need or "无（各可比层级一致）",
             "不可比层级": skip or "无",
             "写库": "未执行（只读纪律：不修改目标数据库）",
             "notes": ["原版「底稿数据同步」会把查证系统的审定数据写入底稿库；"
                       "本复刻只产出对账结果与同步方案，**不写库**",
                       "「不可比」= 该层缺少可比数据（非差异）；逐层明细请分别查看"
                       "科目余额对账 / 凭证对账 / 辅助核算对账 / 审定链校验"]},
        )
