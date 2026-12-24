# -*- coding: utf-8 -*-
"""帐表查询引擎（复刻 eCPA 查证系统「帐表查询」）。

母本：eCPA 查证系统账套查询模块——以 **科目 / 期间 / 凭证号 / 辅助维度** 为轴的只读账表
检索，包含「科目余额表」「明细账」「辅助账」「凭证查询」「快速报表（科目汇总表）」等入口。
本模块在既有确定性引擎之上只读封装：

- 复用 :func:`workbench.engine.tb_report.build_account_balance_sheet`（科目余额表母版）
- 复用 :class:`workbench.engine.ledger.LedgerView`（ZZ 取数与余额方向口径的权威实现）
- **不修改**账套与规则资产，全部查询只读

数值口径
--------
"余额"一律采用 ``LedgerView`` 的**方向投影净额**（借方科目取正、贷方科目取负），即
``JFYE − DFYE``，与母本 ``GetZZData`` 一致；比较容差 ``TOLERANCE = 0.01``。

不得编造
--------
任何取不到的字段 / 辅助核算维度，一律**显式降级**：抛出 :class:`QueryError`，或返回
**空结果 + 说明**（``DataFrame.attrs["reasons"]``），绝不以 0 或示例值冒充真实数据。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Iterable, Optional, Sequence

import pandas as pd

from workbench.data.models import LedgerData
from workbench.engine import tb_report
from workbench.engine.ledger import LedgerView

__all__ = ["QueryError", "LedgerQuery", "AUXILIARY_KINDS", "TOLERANCE"]

#: 金额比较容差（元）
TOLERANCE = 0.01

#: 合法期间范围（1..12；0 表示期初，仅内部使用）
PERIOD_MIN, PERIOD_MAX = 1, 12

#: 科目级次上限（一级 ~ 六级）
MAX_ACCOUNT_LEVEL = 6

#: 辅助核算维度 -> 该维度在**余额表**中的候选 ``(编码列, 名称列)``。
#: 采用"探查式"映射：只有候选列真实出现在 ``balances`` 中且取值有效时才可用，
#: 未出现的维度一律显式降级，绝不臆造维度数据。
AUXILIARY_KINDS: dict[str, tuple[tuple[str, str], ...]] = {
    "customer": (("KHCode", "KHName"), ("CustomerCode", "CustomerName"), ("WLHCode", "WLHName")),
    "supplier": (("GYSCODE", "GYSName"), ("SupplierCode", "SupplierName"), ("WLHCode", "WLHName")),
    "employee": (("YGCode", "YGName"), ("EmployeeCode", "EmployeeName")),
    "department": (("BMCode", "BMName"), ("DeptCode", "DeptName")),
    "project": (("XMCode", "XMName"), ("ProjectCode", "ProjectName")),
    "custom": (("ItemCode", "ItemName"), ("CustomCode", "CustomName")),
}

#: 中文维度别名 -> 规范 key
_AUX_KIND_ALIASES: dict[str, str] = {
    "客户": "customer",
    "供应商": "supplier",
    "员工": "employee",
    "职员": "employee",
    "部门": "department",
    "项目": "project",
    "自定义": "custom",
    "自定义项": "custom",
}

#: 一次性字典（科目汇总表 / 明细账输出列）
_AUX_COLUMNS = [
    "辅助维度",
    "辅助项目编码",
    "辅助项目名称",
    "科目编码",
    "科目名称",
    "期初余额",
    "本期借方",
    "本期贷方",
    "期末余额",
]

#: 明细账输出列
_SUBSIDIARY_COLUMNS = [
    "期间",
    "凭证字",
    "凭证号",
    "日期",
    "摘要",
    "科目编码",
    "科目名称",
    "借方",
    "贷方",
    "方向",
    "余额",
]

#: 凭证查询输出列（按存在性裁剪）
_VOUCHER_COLUMNS = [
    "VoucherType",
    "VoucherNumber",
    "Date",
    "ZY",
    "AccountCode",
    "AccountName",
    "JF",
    "DF",
    "OrderNumber",
    "WLHCode",
    "WLHName",
    "XMCode",
    "XMName",
]

_CN_NUM: dict[str, int] = {"一": 1, "二": 2, "三": 3, "四": 4, "五": 5, "六": 6}


class QueryError(RuntimeError):
    """帐表查询非法入参（期间 / 级次 / 维度 / 导出格式等）或不可满足的查询。"""


# ---------------------------------------------------------------------------
# 模块级工具
# ---------------------------------------------------------------------------
def _norm_code(value: Any) -> str:
    """科目号归一化：去除数值尾（JSON 数值型如 1001.0）与空白。"""
    if value is None:
        return ""
    text = str(value).strip()
    if text.endswith(".0"):
        text = text[:-2]
    return text


def _xlsx_available() -> bool:
    """探测 ``openpyxl`` 是否可用（决定 xlsx 是否可落盘）。"""
    try:
        import openpyxl  # noqa: F401

        return True
    except Exception:  # pragma: no cover - 取决于环境
        return False


def _as_frame(result: Any) -> Optional[pd.DataFrame]:
    """把导出结果规整为 DataFrame；无法识别为表格时返回 None（由调用方显式说明）。"""
    if isinstance(result, pd.DataFrame):
        return result
    if isinstance(result, dict):
        for key in ("rows", "data", "frame", "表格", "result"):
            value = result.get(key)
            if isinstance(value, pd.DataFrame):
                return value
    return None


def _serializable_attrs(attrs: dict) -> dict:
    """把 ``DataFrame.attrs`` 浅层转为 JSON 友好结构（非标量转 str）。"""
    out: dict[str, Any] = {}
    for key, value in (attrs or {}).items():
        if isinstance(value, (str, int, float, bool)) or value is None:
            out[key] = value
        elif isinstance(value, (list, tuple)):
            out[key] = [v if isinstance(v, (str, int, float, bool)) or v is None else str(v) for v in value]
        else:
            out[key] = str(value)
    return out


def _empty(columns: Sequence[str], reasons: Sequence[str], **attrs: Any) -> pd.DataFrame:
    """构造带说明的**空结果**（显式降级载体）。"""
    frame = pd.DataFrame(columns=list(columns))
    frame.attrs["reasons"] = list(reasons)
    for key, value in attrs.items():
        frame.attrs[key] = value
    return frame


def _levels_from_codes(codes: Iterable[str]) -> dict[str, int]:
    """按"前缀树深度"计算科目级次：一级科目 = 无上级（1），每多一层上级 +1。"""
    code_set = set(codes)
    return {
        code: len({o for o in code_set if o != code and code.startswith(o)}) + 1
        for code in code_set
    }


class LedgerQuery:
    """帐表查询宿主（复刻 eCPA 查证系统「帐表查询」），只读。

    用 :meth:`from_ledger` 构建；公开查询全部返回 ``pandas.DataFrame``（或带说明的结构化
    结果），并在 ``DataFrame.attrs`` 中携带口径 / 合计 / 说明等元信息。非法入参抛
    :class:`QueryError`。
    """

    _CN_NUM = _CN_NUM

    def __init__(self, ledger: LedgerData) -> None:
        self.ledger = ledger
        self.view = LedgerView.from_ledger(ledger)
        self.balances = ledger.balances if isinstance(ledger.balances, pd.DataFrame) else pd.DataFrame()
        self.vouchers = ledger.vouchers if isinstance(ledger.vouchers, pd.DataFrame) else pd.DataFrame()
        self.accounts = ledger.accounts if isinstance(ledger.accounts, pd.DataFrame) else pd.DataFrame()

    @classmethod
    def from_ledger(cls, ledger: LedgerData) -> "LedgerQuery":
        """从 :class:`LedgerData` 构建查询视图。"""
        return cls(ledger)

    # ------------------------------------------------------------------
    # 参数校验
    # ------------------------------------------------------------------
    @staticmethod
    def _require_period(period: Any, name: str = "period") -> int:
        """校验期间为 1..12 的整数。"""
        if isinstance(period, bool) or not isinstance(period, int):
            raise QueryError(f"{name} 必须为 1..12 的整数，收到 {period!r}")
        if not (PERIOD_MIN <= period <= PERIOD_MAX):
            raise QueryError(f"{name} 超出合法范围 1..12，收到 {period}")
        return period

    @staticmethod
    def _require_level(level: Any) -> int:
        """校验科目级次为 1..``MAX_ACCOUNT_LEVEL`` 的整数。"""
        if isinstance(level, bool) or not isinstance(level, int):
            raise QueryError(f"level 必须为 1..{MAX_ACCOUNT_LEVEL} 的整数，收到 {level!r}")
        if not (1 <= level <= MAX_ACCOUNT_LEVEL):
            raise QueryError(f"level 超出合法范围 1..{MAX_ACCOUNT_LEVEL}，收到 {level}")
        return level

    @staticmethod
    def _aux_kind(kind: Any) -> str:
        """辅助维度归一（支持英文 key 与中文别名）。"""
        text = str(kind).strip()
        if text in AUXILIARY_KINDS:
            return text
        if text in _AUX_KIND_ALIASES:
            return _AUX_KIND_ALIASES[text]
        raise QueryError(
            f"未知辅助核算维度 {kind!r}；支持 {sorted(AUXILIARY_KINDS)} "
            f"或中文别名 {sorted(_AUX_KIND_ALIASES)}"
        )

    @classmethod
    def _parse_level(cls, kind: Any) -> int:
        """解析"快速报表"级次入参：1..6 或 一..六（可带"级/级科目/level"后缀）。"""
        if isinstance(kind, bool):
            raise QueryError(f"未知科目级次 {kind!r}；支持 1..6 或 一..六")
        if isinstance(kind, int):
            level = kind
        else:
            text = str(kind).strip().lower()
            text = text.replace("级科目", "").replace("级", "").replace("level", "").strip()
            if text in cls._CN_NUM:
                level = cls._CN_NUM[text]
            elif text.isdigit():
                level = int(text)
            else:
                raise QueryError(f"未知科目级次 {kind!r}；支持 1..6 或 一..六")
        if not (1 <= level <= MAX_ACCOUNT_LEVEL):
            raise QueryError(f"科目级次超出合法范围 1..{MAX_ACCOUNT_LEVEL}，收到 {kind!r}")
        return level

    # ------------------------------------------------------------------
    # 1. 科目余额表
    # ------------------------------------------------------------------
    def account_balance_sheet(self, period: int = 12, level: Optional[int] = None) -> pd.DataFrame:
        """科目余额表（复刻 eCPA「帐表查询-科目余额表」）。

        复用 :func:`tb_report.build_account_balance_sheet`；``period < 12`` 时把"本期发生 /
        期末余额"改按 ``1..period`` 累计口径重算（数据源同为 ``AccountBalance`` 逐月 J/D 列，
        经复用同一拆分逻辑，口径与年末一致）。``level`` 按科目级次（前缀树深度，1=一级科目）
        过滤；``level=None`` 不过滤。

        返回列：``科目编码 / 科目名称 / 余额方向 / 期初借方 / 期初贷方 / 本期借方发生 /
        本期贷方发生 / 期末借方 / 期末贷方``。
        """
        self._require_period(period)
        if period == PERIOD_MAX:
            frame = tb_report.build_account_balance_sheet(self.ledger)
        else:
            frame = self._recast_period(period)
        if level is not None:
            level = self._require_level(level)
            levels = _levels_from_codes([str(c) for c in frame["科目编码"]])
            mask = frame["科目编码"].astype(str).map(levels).eq(level)
            frame = frame[mask]
        frame = frame.reset_index(drop=True)
        frame.attrs["period"] = period
        frame.attrs["level"] = level
        frame.attrs["口径"] = "AccountBalance（方向投影拆借贷两列）"
        return frame

    def _recast_period(self, period: int) -> pd.DataFrame:
        """把科目余额表重算为"截至 period 期"的累计口径（复用 tb_report 拆分逻辑）。

        以报告期 ``J1..J<period>`` / ``D1..D<period>`` 累计替代 ``LJJF`` / ``LJDF``，并按
        科目 ``Direction`` 推出期末自然方向余额 ``QMYE``，再交回
        :func:`tb_report.build_account_balance_sheet` 统一拆借贷，口径与年末一致。
        """
        month_cols = [f"J{m}" for m in range(1, 13)] + [f"D{m}" for m in range(1, 13)]
        if self.balances.empty or "AccountCode" not in self.balances.columns or not set(month_cols).issubset(
            self.balances.columns
        ):
            frame = tb_report.build_account_balance_sheet(self.ledger)
            frame.attrs["note"] = f"余额表缺少逐月 J/D 列，无法按 period={period} 重算，返回年累计口径"
            return frame

        work = self.balances.copy()
        for month in range(period + 1, 13):
            work[f"J{month}"] = 0.0
            work[f"D{month}"] = 0.0
        keep_j = [f"J{m}" for m in range(1, period + 1)]
        keep_d = [f"D{m}" for m in range(1, period + 1)]
        work["LJJF"] = work[keep_j].apply(pd.to_numeric, errors="coerce").sum(axis=1)
        work["LJDF"] = work[keep_d].apply(pd.to_numeric, errors="coerce").sum(axis=1)
        debit = work["Direction"].astype(str).str.startswith("借")
        delta = (work["LJJF"] - work["LJDF"]).where(debit, work["LJDF"] - work["LJJF"])
        work["QMYE"] = pd.to_numeric(work["QCYE"], errors="coerce") + delta

        ledger = self.ledger.model_copy(update={"balances": work})
        frame = tb_report.build_account_balance_sheet(ledger)
        frame.attrs["recast_period"] = period
        return frame

    # ------------------------------------------------------------------
    # 2. 明细账
    # ------------------------------------------------------------------
    def subsidiary_ledger(self, account: str, period_from: int = 1, period_to: int = 12) -> pd.DataFrame:
        """明细账（复刻 eCPA「帐表查询-明细账」）。

        按科目（**支持前缀**，如 ``"1002"`` 含全部下级明细）从 ``vouchers`` 逐笔列出，列：
        ``期间 / 凭证字 / 凭证号 / 日期 / 摘要 / 科目编码 / 科目名称 / 借方 / 贷方 / 方向 / 余额``。
        ``余额`` 为 ``LedgerView`` 口径的方向投影净额（借正贷负），逐笔滚动。

        期初 / 本期借贷合计 / 期末余额挂在 ``DataFrame.attrs``：``期初余额``、``本期借方合计``、
        ``本期贷方合计``、``期末余额``（明细推算）、``视图期末余额``（LedgerView 口径）与
        ``勾稽通过``（两者差额 ≤ 容差）。
        """
        self._require_period(period_from, name="period_from")
        self._require_period(period_to, name="period_to")
        if period_from > period_to:
            raise QueryError(f"period_from({period_from}) 不能大于 period_to({period_to})")
        prefix = _norm_code(account)
        if not prefix:
            raise QueryError("account 不能为空")

        if self.vouchers.empty or "AccountCode" not in self.vouchers.columns:
            return _empty(
                _SUBSIDIARY_COLUMNS,
                ["账套无凭证明细（vouchers 为空或无 AccountCode 列），无法生成明细账"],
                科目=prefix,
            )

        detail = self.vouchers.copy()
        month = pd.to_datetime(detail["Date"], errors="coerce").dt.month
        mask = detail["AccountCode"].astype(str).str.startswith(prefix) & month.between(period_from, period_to)
        detail = detail[mask].copy()
        detail["_month"] = month[mask].astype("Int64")

        if not detail.empty:
            detail = detail.sort_values(
                ["Date", "VoucherType", "VoucherNumber", "OrderNumber"], na_position="last", kind="stable"
            )
        jf = pd.to_numeric(detail.get("JF"), errors="coerce").fillna(0.0).astype(float)
        df = pd.to_numeric(detail.get("DF"), errors="coerce").fillna(0.0).astype(float)

        opening = self._net(prefix, 0)
        running = opening + (jf - df).cumsum()

        out = pd.DataFrame(
            {
                "期间": detail["_month"].to_numpy(),
                "凭证字": detail.get("VoucherType", pd.Series(dtype=object)).to_numpy(),
                "凭证号": detail.get("VoucherNumber", pd.Series(dtype=object)).to_numpy(),
                "日期": detail.get("Date", pd.Series(dtype=object)).to_numpy(),
                "摘要": detail.get("ZY", pd.Series(dtype=object)).to_numpy(),
                "科目编码": detail["AccountCode"].astype(str).to_numpy(),
                "科目名称": detail.get("AccountName", pd.Series(dtype=object)).to_numpy(),
                "借方": jf.to_numpy(),
                "贷方": df.to_numpy(),
                "方向": ["借" if v > 0 else "贷" if v < 0 else "平" for v in running],
                "余额": running.to_numpy(),
            },
            columns=_SUBSIDIARY_COLUMNS,
        )

        total_jf = float(jf.sum())
        total_df = float(df.sum())
        closing = opening + total_jf - total_df
        view_closing = self._net(prefix, period_to)
        out.attrs.update(
            {
                "科目": prefix,
                "期间范围": (period_from, period_to),
                "期初余额": round(opening, 2),
                "本期借方合计": round(total_jf, 2),
                "本期贷方合计": round(total_df, 2),
                "期末余额": round(closing, 2),
                "视图期末余额": round(view_closing, 2),
                "勾稽差额": round(closing - view_closing, 2),
                "勾稽通过": abs(closing - view_closing) <= TOLERANCE,
                "容差": TOLERANCE,
                "明细行数": int(len(out)),
                "口径": "LedgerView 方向投影净额（借正贷负）",
            }
        )
        return out

    def _net(self, account: str, period: int) -> float:
        """科目 / 前缀在 ``period`` 的方向投影净余额（与 LedgerView 一致）。

        - 科目（或可精确命中的前缀）存在时直读 ``get_field("QMYE", ...)``；
        - 否则按前缀对**叶子科目**汇总（:meth:`LedgerView.sum_by_prefix`），避免父级双计。
        """
        if self.view.seek(period, account) is not None:
            return float(self.view.get_field("QMYE", account, period))
        return float(self.view.sum_by_prefix(account, period, "JFYE"))

    # ------------------------------------------------------------------
    # 3. 辅助账
    # ------------------------------------------------------------------
    def auxiliary_ledger(self, kind: str, item: Optional[str] = None, period: int = 12) -> pd.DataFrame:
        """辅助账（复刻 eCPA「帐表查询-辅助账」）。

        按辅助核算维度（客户 / 供应商 / 员工 / 部门 / 项目 / 自定义）汇总。数据源为
        ``balances`` 中携带该维度 ``(编码列, 名称列)`` 的行——**先探查**余额表实际列，
        候选列不存在即**显式降级**：返回空结果并在 ``attrs["reasons"]`` 说明原因，
        绝不用 0 或示例值编造（见模块文档"不得编造"）。

        ``item`` 可选，按辅助项目编码精确匹配或名称包含过滤；``period`` 仅做合法性校验
        （余额表为年累计口径，未启用逐期辅助余额）。
        """
        self._require_period(period)
        key = self._aux_kind(kind)
        candidates = AUXILIARY_KINDS[key]
        columns = set(self.balances.columns)
        source = next(((c, n) for c, n in candidates if c in columns), None)

        if source is None:
            reasons = [
                f"余额表（balances）中不存在 {key} 维度的候选列 "
                f"{[c for c, _ in candidates]}，无数据源",
                f"余额表实际列：{sorted(columns)}",
            ]
            return _empty(
                _AUX_COLUMNS,
                reasons,
                kind=key,
                item=item,
                available_dimensions=self.available_auxiliary_dimensions(),
                voucher_aux_columns=[
                    c for c in ("WLHCode", "WLHName", "XMCode", "XMName") if c in self.vouchers.columns
                ],
            )

        code_col, name_col = source
        bal = self.balances[self.balances[code_col].notna()].copy()
        bal["_dim_code"] = bal[code_col].astype(str).str.strip()
        bal = bal[bal["_dim_code"].ne("") & bal["_dim_code"].str.lower().ne("nan")]
        bal["_dim_name"] = bal[name_col].astype(str) if name_col in bal.columns else ""

        if item is not None:
            text = str(item)
            bal = bal[bal["_dim_code"].eq(text) | bal["_dim_name"].str.contains(text, regex=False)]

        if bal.empty:
            return _empty(
                _AUX_COLUMNS,
                [f"{key} 维度（列 {code_col}）无有效取值或未匹配 item={item!r}"],
                kind=key,
                item=item,
            )

        grouped = (
            bal.groupby(["_dim_code", "_dim_name", "AccountCode"], dropna=False)
            .agg(
                AccountName=("AccountName", "first"),
                QCYE=("QCYE", "sum"),
                LJJF=("LJJF", "sum"),
                LJDF=("LJDF", "sum"),
                QMYE=("QMYE", "sum"),
            )
            .reset_index()
        )
        out = pd.DataFrame(
            {
                "辅助维度": key,
                "辅助项目编码": grouped["_dim_code"],
                "辅助项目名称": grouped["_dim_name"],
                "科目编码": grouped["AccountCode"].astype(str),
                "科目名称": grouped["AccountName"].astype(str),
                "期初余额": grouped["QCYE"],
                "本期借方": grouped["LJJF"],
                "本期贷方": grouped["LJDF"],
                "期末余额": grouped["QMYE"],
            },
            columns=_AUX_COLUMNS,
        )
        out.attrs.update({"kind": key, "item": item, "source_columns": [code_col, name_col], "行数": int(len(out))})
        return out

    def available_auxiliary_dimensions(self) -> list[str]:
        """探查余额表中**实际可用**的辅助核算维度（候选编码列存在即为可用）。"""
        columns = set(self.balances.columns)
        return [key for key, pairs in AUXILIARY_KINDS.items() if any(c in columns for c, _ in pairs)]

    # ------------------------------------------------------------------
    # 4. 凭证查询
    # ------------------------------------------------------------------
    def voucher_query(
        self,
        period: Optional[int] = None,
        account: Optional[str] = None,
        voucher_no: Optional[str] = None,
        summary_kw: Optional[str] = None,
        amount_min: Optional[float] = None,
        amount_max: Optional[float] = None,
        limit: int = 2000,
    ) -> pd.DataFrame:
        """凭证查询（复刻 eCPA「帐表查询-凭证查询」）。

        多条件过滤 ``vouchers`` 明细：``period``（期间=月份）、``account``（科目前缀）、
        ``voucher_no``（凭证号包含）、``summary_kw``（摘要包含）、``amount_min`` /
        ``amount_max``（单笔金额 = ``JF + DF``，因每行仅单侧有值）、``limit``（返回上限）。

        返回明细行；命中总数 / 返回行数 / 是否截断 / limit 挂在 ``DataFrame.attrs``。
        """
        if period is not None:
            self._require_period(period)
        if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1:
            raise QueryError(f"limit 必须为正整数，收到 {limit!r}")
        if amount_min is not None and amount_max is not None and float(amount_min) > float(amount_max):
            raise QueryError(f"amount_min({amount_min}) 不能大于 amount_max({amount_max})")
        for tag, value in (("account", account), ("voucher_no", voucher_no), ("summary_kw", summary_kw)):
            if value is not None and str(value).strip() == "":
                raise QueryError(f"{tag} 不能为空字符串")

        if self.vouchers.empty:
            return _empty(list(_VOUCHER_COLUMNS), ["账套无凭证明细（vouchers 为空）"], 命中条数=0, 返回行数=0, 截断=False)

        frame = self.vouchers.copy()
        if period is not None:
            month = pd.to_datetime(frame["Date"], errors="coerce").dt.month
            frame = frame[month == period]
        if account is not None:
            prefix = _norm_code(account)
            frame = frame[frame["AccountCode"].astype(str).str.startswith(prefix)]
        if voucher_no is not None:
            frame = frame[frame["VoucherNumber"].astype(str).str.contains(str(voucher_no), regex=False)]
        if summary_kw is not None:
            frame = frame[frame["ZY"].astype(str).str.contains(str(summary_kw), regex=False)]
        if amount_min is not None or amount_max is not None:
            amount = pd.to_numeric(frame["JF"], errors="coerce").fillna(0.0) + pd.to_numeric(
                frame["DF"], errors="coerce"
            ).fillna(0.0)
            mask = pd.Series(True, index=frame.index)
            if amount_min is not None:
                mask &= amount >= float(amount_min)
            if amount_max is not None:
                mask &= amount <= float(amount_max)
            frame = frame[mask]

        total = int(len(frame))
        columns = [c for c in _VOUCHER_COLUMNS if c in frame.columns]
        out = frame[columns].head(limit).reset_index(drop=True)
        out.attrs.update(
            {"命中条数": total, "返回行数": int(len(out)), "截断": total > limit, "limit": limit}
        )
        return out

    # ------------------------------------------------------------------
    # 5. 快速报表（科目汇总表）
    # ------------------------------------------------------------------
    def quick_report(self, kind: Any, period: int = 12) -> pd.DataFrame:
        """快速报表 / 科目汇总表（复刻 eCPA「帐表查询-快速报表」）。

        按科目级次汇总：``kind`` 为级次（1..6 或 一..六），返回该级次科目的
        ``科目编码 / 科目名称 / 余额方向 / 期初余额 / 本期借方发生 / 本期贷方发生 / 期末余额``。
        余额为 ``LedgerView`` 口径方向投影净额（借正贷负），数据源与科目余额表一致。
        """
        self._require_period(period)
        level = self._parse_level(kind)
        sheet = self.account_balance_sheet(period=period)
        levels = _levels_from_codes([str(c) for c in sheet["科目编码"]])
        mask = sheet["科目编码"].astype(str).map(levels).eq(level)
        rows = sheet[mask]

        out = pd.DataFrame(
            {
                "科目编码": rows["科目编码"].to_numpy(),
                "科目名称": rows["科目名称"].to_numpy(),
                "余额方向": rows["余额方向"].to_numpy(),
                "期初余额": (rows["期初借方"] - rows["期初贷方"]).to_numpy(),
                "本期借方发生": rows["本期借方发生"].to_numpy(),
                "本期贷方发生": rows["本期贷方发生"].to_numpy(),
                "期末余额": (rows["期末借方"] - rows["期末贷方"]).to_numpy(),
            }
        )
        out.attrs.update(
            {"kind": kind, "level": level, "period": period, "科目数": int(len(out)), "口径": "科目汇总表（按级次）"}
        )
        return out

    # ------------------------------------------------------------------
    # 6. 导出
    # ------------------------------------------------------------------
    @staticmethod
    def export(
        result: Any,
        out_dir: str | Path,
        name: str,
        formats: Sequence[str] = ("csv", "xlsx"),
    ) -> dict:
        """导出查询结果（复刻 eCPA「帐表查询-导出」）。

        - ``result`` 为 DataFrame（或含 ``rows`` / ``data`` / ``frame`` 的 dict）。
        - ``formats`` 含 ``"xlsx"`` 且 ``openpyxl`` 可用时写 ``.xlsx``；否则**显式降级为 csv**
          并在 ``notes`` 说明（不静默失败）。不支持的格式 / 非法文件名抛 :class:`QueryError`。
        - 落盘 IO 失败抛 :class:`QueryError`（含原因）。

        返回 ``{out_dir, name, written, path, rows, xlsx_available, formats, notes, attrs}``。
        """
        requested = tuple(str(f).strip().lower() for f in formats)
        invalid = [f for f in requested if f not in ("csv", "xlsx")]
        if not requested:
            raise QueryError("formats 不能为空")
        if invalid:
            raise QueryError(f"不支持的导出格式 {invalid}；仅支持 csv / xlsx")
        if not isinstance(name, str) or not name.strip():
            raise QueryError("name 不能为空")
        if any(ch in name for ch in '\\/:*?"<>|'):
            raise QueryError(f"name 含非法路径字符：{name!r}")

        out = Path(out_dir)
        out.mkdir(parents=True, exist_ok=True)
        available = _xlsx_available()
        use_xlsx = "xlsx" in requested and available
        ext = "xlsx" if use_xlsx else "csv"

        notes: list[str] = []
        if "xlsx" in requested:
            notes.append("已按 xlsx（openpyxl）落盘" if available else "openpyxl 不可用，xlsx 已降级为 csv")
        else:
            notes.append("按 csv 落盘")

        frame = _as_frame(result)
        if frame is None:
            return {
                "out_dir": str(out),
                "name": name,
                "written": False,
                "path": None,
                "rows": 0,
                "xlsx_available": available,
                "formats": [ext],
                "notes": notes + ["结果不含可导出的表格数据"],
                "attrs": {},
            }

        path = out / f"{name}.{ext}"
        try:
            if use_xlsx:
                frame.to_excel(path, index=False)
            else:
                frame.to_csv(path, index=False, encoding="utf-8-sig")
        except Exception as exc:  # pragma: no cover - IO/依赖异常
            raise QueryError(f"导出失败（{ext}）：{type(exc).__name__}: {exc}") from exc

        return {
            "out_dir": str(out),
            "name": name,
            "written": True,
            "path": str(path),
            "rows": int(len(frame)),
            "xlsx_available": available,
            "formats": [ext],
            "notes": notes,
            "attrs": _serializable_attrs(dict(frame.attrs)),
        }
