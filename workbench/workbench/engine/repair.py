# -*- coding: utf-8 -*-
"""其他工具：数据修复与检查（复刻 eCPA「工具 → 其他工具」）。

原版子菜单（截图 ``p3-cz-sub-05-tools-other-zoom.png`` 逐字转写）共 7 项：

    1 修复用友NC6x缺失科目名
    2 固定资产可使用月份字段修正
    3 恢复金蝶K3删除项目
    4 替换空白凭证摘要
    5 汇总抽查凭证
    6 清理辅助核算项目
    7 用友U8、T3等的缺失项目信息检查

复刻原则（与全项目一致）：能用**通用账套数据**完成的**真做**；只依赖厂商私有
数据（金蝶 K3 明细、用友 U8/T3 项目档案、固定资产卡片）的**显式降级**——说明缺
什么、为什么不能凭空推算，**绝不臆造**。

所有方法只读，返回 :class:`~workbench.engine.analysis.AnalysisResult`
（``name`` / ``frame`` / ``attrs``），供 GUI「其他工具」对话框与 CLI 统一渲染。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import pandas as pd

from .analysis import AnalysisResult, AuditAnalysis

#: 视为「空」的字面量（与 ``AuditAnalysis._present`` 保持一致）
_BLANK = {"", "nan", "none", "nat", "null"}


def _is_blank(series: pd.Series) -> pd.Series:
    """非空判定：排除 None / NaN / 空串 / 字面量 nan·none·nat·null。"""
    s = series.astype("object")
    return s.isna() | s.astype(str).str.strip().str.lower().isin(_BLANK)


@dataclass
class RepairToolkit:
    """「其他工具」7 项子工具的**只读**实现。

    复用 :class:`AuditAnalysis` 既有口径（叶子科目、凭证主键、空白判定），
    不重复造轮子，保证与审计分析结论同源。
    """

    ledger: Any
    _ana: AuditAnalysis = field(init=False, repr=False)

    def __post_init__(self) -> None:
        self._ana = AuditAnalysis.from_ledger(self.ledger)

    # ------------------------------------------------------------------ 内部 --
    def _table(self, attr: str) -> pd.DataFrame:
        t = getattr(self.ledger, attr, None)
        return t if isinstance(t, pd.DataFrame) and not t.empty else pd.DataFrame()

    # ============================================================== 1 缺失科目名
    def fix_missing_account_names(self) -> AnalysisResult:
        """修复用友NC6x缺失科目名：用**科目表**回填余额/凭证中缺失的科目名称。

        原版针对用友 NC6x 导入后科目名丢失；本复刻通用化为"按科目编码回填名称"，
        对任何来源的缺失都成立。**只读**：输出可修复清单与建议值，供人工确认后落地，
        不直接改写账套（避免不可回溯的静默修改）。
        """
        acc = self._table("accounts")
        name_by_code: dict[str, str] = {}
        if not acc.empty and {"AccountCode", "AccountName"} <= set(acc.columns):
            for c, n in zip(acc["AccountCode"], acc["AccountName"]):
                key, val = str(c).strip(), str(n).strip()
                if key and val.lower() not in _BLANK:
                    name_by_code[key] = val

        rows: list[dict[str, Any]] = []
        missing_rows = fixable_rows = 0
        for label, attr in (("科目余额表", "balances"), ("凭证", "vouchers")):
            t = self._table(attr)
            if t.empty or "AccountCode" not in t:
                continue
            name_col = t["AccountName"] if "AccountName" in t else pd.Series([""] * len(t), index=t.index)
            miss = t[_is_blank(name_col) & ~_is_blank(t["AccountCode"])]
            missing_rows += int(len(miss))
            for code, grp in miss.groupby(miss["AccountCode"].astype(str).str.strip()):
                sug = name_by_code.get(code, "")
                if sug:
                    fixable_rows += int(len(grp))
                rows.append({"来源表": label, "科目编码": code, "缺失行数": int(len(grp)),
                             "建议科目名": sug or "（科目表亦无此编码，无法回填）"})
        if not rows:
            return AnalysisResult(
                "修复缺失科目名",
                pd.DataFrame(columns=["来源表", "科目编码", "缺失行数", "建议科目名"]),
                {"缺失行数": 0, "可修复行数": 0, "涉及科目数": 0,
                 "notes": ["未发现缺失科目名的行（数据完整，无需修复）"]},
            )
        df = pd.DataFrame(rows).sort_values(["来源表", "缺失行数"], ascending=[True, False])
        return AnalysisResult(
            "修复缺失科目名", df,
            {"缺失行数": missing_rows, "可修复行数": fixable_rows, "涉及科目数": int(len(df)),
             "notes": ["修复口径：按科目编码从**科目表**回填名称（原版针对用友 NC6x 导入）",
                       "本工具只读：输出建议值供人工确认，不直接改写账套"]},
        )

    # ========================================================== 2 固定资产月份
    def fix_fa_service_months(self) -> AnalysisResult:
        """固定资产可使用月份字段修正（原版针对固定资产卡片的「可使用月份」）。

        本账套容器（:class:`~workbench.data.models.LedgerData`）仅含科目/余额/凭证/
        试算/调整/底稿，**不含固定资产卡片表**；「可使用月份」是卡片级字段，
        科目余额与凭证层都没有该维度——显式降级，不虚构修正结果。
        """
        b = self._ana._bal()
        has_fa = bool(not b.empty and "AccountCode" in b and
                      b["AccountCode"].astype(str).str.startswith(("1601", "1602")).any())
        notes = ["本账套无固定资产**卡片表**（原版依赖接口导入的固定资产模块数据）",
                 "「可使用月份」为卡片级字段，科目余额/凭证层不含该字段，无法推算"]
        if has_fa:
            notes.append("（账套存在 1601/1602 固定资产与累计折旧科目，但仅有金额、无卡片明细）")
        return AnalysisResult("固定资产可使用月份修正",
                              pd.DataFrame(columns=["卡片编号", "资产名称", "可使用月份", "问题"]),
                              {"降级": True, "notes": notes})

    # ========================================================== 3 金蝶K3删除项目
    def restore_k3_deleted_items(self) -> AnalysisResult:
        """恢复金蝶K3删除项目（原版针对金蝶 K3 导入时被删除的辅助核算项目）。

        该工具需要**金蝶 K3 原始备份/明细账**与项目档案做比对，才能判断"哪些项目
        被删、应恢复"；本账套不含 K3 原始数据，**无法凭空判定**——显式降级。
        """
        return AnalysisResult(
            "恢复金蝶K3删除项目",
            pd.DataFrame(columns=["项目编码", "项目名称", "缺失原因", "恢复来源"]),
            {"降级": True,
             "notes": ["需**金蝶 K3 原始数据**（备份库或明细账）与项目档案比对，本账套无此数据源",
                       "如需恢复：请提供金蝶 K3 导出的项目档案，再运行本工具"]},
        )

    # ========================================================== 4 空白凭证摘要
    def replace_blank_voucher_summary(self, replacement: str = "（无摘要）") -> AnalysisResult:
        """替换空白凭证摘要：定位摘要为空的凭证分录，输出替换预览。

        **只读**：给出"原摘要 → 替换后摘要"的逐行预览与统计，不直接改写账套。
        """
        v = self._ana._v()
        if v.empty:
            return AnalysisResult("替换空白凭证摘要", pd.DataFrame(),
                                  {"替换文本": replacement, "notes": ["账套无凭证数据"]})
        hit = v[_is_blank(v["ZY"])]
        if hit.empty:
            return AnalysisResult(
                "替换空白凭证摘要",
                pd.DataFrame(columns=["凭证", "日期", "科目编码", "科目名称", "借方", "贷方",
                                      "原摘要", "替换后摘要"]),
                {"空白摘要分录行数": 0, "涉及凭证张数": 0, "替换文本": replacement,
                 "notes": ["未发现空白凭证摘要（数据完整，无需替换）"]},
            )
        out = hit.copy()
        out["日期"] = pd.to_datetime(out["Date"], errors="coerce").dt.strftime("%Y-%m-%d")
        tbl = pd.DataFrame({
            "凭证": out["_Vch"], "日期": out["日期"],
            "科目编码": out["AccountCode"].astype(str), "科目名称": out["AccountName"].astype(str),
            "借方": pd.to_numeric(out["JF"], errors="coerce").fillna(0).round(2),
            "贷方": pd.to_numeric(out["DF"], errors="coerce").fillna(0).round(2),
            "原摘要": out["ZY"].astype(str), "替换后摘要": replacement,
        })
        return AnalysisResult(
            "替换空白凭证摘要", tbl,
            {"空白摘要分录行数": int(len(tbl)),
             "涉及凭证张数": int(tbl["凭证"].nunique()),
             "替换文本": replacement,
             "notes": ["替换口径：空白摘要统一替换为指定文本（默认「（无摘要）」）",
                       "本工具只读：输出替换预览，供人工确认后再落地"]},
        )

    # ========================================================== 5 汇总抽查凭证
    def summarize_sampled_vouchers(self) -> AnalysisResult:
        """汇总抽查凭证：把「重点抽查」结果按**抽样方式**汇总（张数/金额/占比）。

        复用 :meth:`AuditAnalysis.voucher_sampling` 的确定性抽样（同参数同结果），
        本工具只做汇总，供底稿记录抽样总体与覆盖情况。
        """
        res = self._ana.voucher_sampling()
        if res.frame.empty:
            return AnalysisResult("汇总抽查凭证", pd.DataFrame(), {"notes": list(res.attrs.get("notes", []))})
        df = res.frame.copy()
        total = int(res.attrs.get("凭证总数", len(df))) or len(df)
        total_amt = float(df["金额"].sum())
        grp = (df.groupby("抽样方式", dropna=False)
                 .agg(凭证张数=("凭证", "size"), 金额合计=("金额", "sum"))
                 .reset_index())
        grp["金额合计"] = grp["金额合计"].round(2)
        grp["占抽样金额比"] = (grp["金额合计"] / total_amt).round(4) if total_amt else None
        grp["占凭证总数比"] = (grp["凭证张数"] / total).round(4) if total else None
        return AnalysisResult(
            "汇总抽查凭证", grp,
            {"凭证总数": total, "抽样张数": int(len(df)), "抽样金额合计": round(total_amt, 2),
             "notes": ["汇总自「重点抽查会计凭证」（大额必查 + 确定性间隔抽样）",
                       "抽样可复现：同账套同参数结果一致，便于底稿留痕"]},
        )

    # ========================================================== 6 清理辅助核算
    def clean_aux_items(self) -> AnalysisResult:
        """清理辅助核算项目：找出**已无金额往来**的辅助核算项目（空挂项目）。

        本账套无独立辅助核算档案表，故以凭证中出现的辅助核算编码
        （往来户 ``WLHCode`` / 项目 ``XMCode``）为准：对每个编码累计其分录金额，
        金额为 0 者通常为可清理的空挂项目。**只读**：仅列候选，不删除。
        """
        v = self._ana._v()
        cols = [("往来户", "WLHCode"), ("项目", "XMCode")]
        present = [c for c in cols if not v.empty and c[1] in v.columns]
        if v.empty or not present:
            return AnalysisResult(
                "清理辅助核算项目", pd.DataFrame(columns=["类型", "项目编码", "分录行数", "金额合计", "判定"]),
                {"可清理项目数": 0,
                 "notes": ["账套未启用辅助核算（往来户/项目编码为空），无项目可清理"]},
            )
        rows: list[dict[str, Any]] = []
        for label, col in present:
            sub = v[~_is_blank(v[col])]
            if sub.empty:
                continue
            amt = pd.to_numeric(sub["JF"], errors="coerce").fillna(0).abs() + \
                  pd.to_numeric(sub["DF"], errors="coerce").fillna(0).abs()
            tmp = sub.assign(_amt=amt)
            for code, grp in tmp.groupby(tmp[col].astype(str).str.strip()):
                s = float(grp["_amt"].sum())
                rows.append({"类型": label, "项目编码": code, "分录行数": int(len(grp)),
                             "金额合计": round(s, 2),
                             "判定": "可清理（无金额往来）" if abs(s) < 0.005 else "保留（有往来金额）"})
        if not rows:
            return AnalysisResult(
                "清理辅助核算项目", pd.DataFrame(columns=["类型", "项目编码", "分录行数", "金额合计", "判定"]),
                {"可清理项目数": 0,
                 "notes": ["账套未启用辅助核算（往来户/项目编码为空），无项目可清理"]},
            )
        df = pd.DataFrame(rows).sort_values(["判定", "金额合计"])
        clean = int((df["判定"].str.startswith("可清理")).sum())
        return AnalysisResult(
            "清理辅助核算项目", df,
            {"项目总数": int(len(df)), "可清理项目数": clean,
             "notes": ["本账套无独立辅助核算档案表，按凭证出现的编码统计（金额为 0 者判为可清理）",
                       "本工具只读：仅列候选清单，不执行删除"]},
        )

    # =================================================== 7 缺失项目信息检查
    def check_missing_item_info(self) -> AnalysisResult:
        """用友U8、T3等的缺失项目信息检查：辅助核算项目**有码无名 / 有名无码**。

        原版针对用友 U8/T3 导入后项目信息缺失；本复刻通用化为对
        往来户（``WLHCode``/``WLHName``）与项目（``XMCode``/``XMName``）
        的完整性检查——任一侧为空即报出，供导入后核对。
        """
        v = self._ana._v()
        pairs = [("往来户", "WLHCode", "WLHName"), ("项目", "XMCode", "XMName")]
        rows: list[dict[str, Any]] = []
        for label, code_c, name_c in pairs:
            if v.empty or code_c not in v.columns or name_c not in v.columns:
                continue
            code_blank, name_blank = _is_blank(v[code_c]), _is_blank(v[name_c])
            cases = {
                "有码无名": v[~code_blank & name_blank],
                "有名无码": v[code_blank & ~name_blank],
            }
            for problem, sub in cases.items():
                if sub.empty:
                    continue
                key = sub[code_c if problem == "有码无名" else name_c].astype(str).str.strip()
                for k, grp in sub.groupby(key):
                    rows.append({"类型": label, "问题": problem, "标识": k, "涉及行数": int(len(grp))})
        if not rows:
            return AnalysisResult(
                "缺失项目信息检查",
                pd.DataFrame(columns=["类型", "问题", "标识", "涉及行数"]),
                {"问题项数": 0,
                 "notes": ["未发现辅助核算项目信息缺失（有码无名 / 有名无码）",
                           "说明：本账套往来户/项目编码为空即视为未启用辅助核算，不算缺失"]},
            )
        df = pd.DataFrame(rows).sort_values(["类型", "问题", "涉及行数"], ascending=[True, True, False])
        return AnalysisResult(
            "缺失项目信息检查", df,
            {"问题项数": int(len(df)), "涉及行数": int(df["涉及行数"].sum()),
             "notes": ["检查范围：往来户(WLHCode/WLHName) 与 项目(XMCode/XMName) 的完整性",
                       "原版针对用友 U8/T3 导入；本复刻对任何来源账套通用"]},
        )

    # ------------------------------------------------------------------ 清单 --
    def tools(self) -> list[tuple[str, str]]:
        """返回 (原版子菜单名, 方法名) 列表——顺序与原版截图一致。"""
        return [
            ("修复用友NC6x缺失科目名", "fix_missing_account_names"),
            ("固定资产可使用月份字段修正", "fix_fa_service_months"),
            ("恢复金蝶K3删除项目", "restore_k3_deleted_items"),
            ("替换空白凭证摘要", "replace_blank_voucher_summary"),
            ("汇总抽查凭证", "summarize_sampled_vouchers"),
            ("清理辅助核算项目", "clean_aux_items"),
            ("用友U8、T3等的缺失项目信息检查", "check_missing_item_info"),
        ]

    def run(self, method: str) -> AnalysisResult:
        """按方法名运行某个子工具（供 GUI 统一调用）。"""
        fn = getattr(self, method, None)
        if not callable(fn):
            raise ValueError(f"未知的其他工具：{method}")
        return fn()
