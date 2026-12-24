"""总账数据访问层（Task 4）：``GetZZData`` 语义视图。

语义母本：反编译 ``clsZWFormula.cs`` 的 ``GetZZData``（约 L944-996）：:

    Seek("=", KJQ, KMID, BZID, DataType)      # 按 ZZ 复合键定位
    if NoMatch and Name2Code(KMID): Seek(...) # 科目号未命中则按科目名兜底转码
    if NoMatch and DataType == "*":           # 未命中则逐币种递归汇总本位币值
        for bz in moBZs: acc += GetZZData(..., bz, "1")
        return acc
    v = rsZZ.Fields[Field].Value
    if "JFYE" in Field: return JFYE - DFYE    # 借方余额 = JFYE − DFYE
    if "DFYE" in Field: return DFYE - JFYE    # 贷方余额 = DFYE − JFYE
    return v

**宽表→长格式重塑**：华泰 ``.eadt`` 账套**没有 ZZ 总账表**，只有 ``AccountBalance``
宽表（``J1..J12``/``D1..D12`` 为逐月借贷发生额，``QCYE/LJJF/LJDF/QMYE`` 为余额列）。
本模块把宽表重塑为长格式三元组 ``(期间, 科目, 币种)`` 并构建 pandas MultiIndex：

- **余额索引** ``balance_index``：``(科目, 期间) -> {QCYE, LJJF, LJDF, QMYE}``（期间 0=期初，1..12=各期；
  ``QCYE/QMYE`` 为**方向投影后**的净余额：借方科目取正、贷方科目取负，见下）
- **发生额索引** ``amount_index``：``(科目, 月份) -> {JF, DF}``，逐月发生额（由 ``Jn/Dn`` 重塑）
- **累计发生额索引** ``cum_amount_index``：``(科目, 期间) -> {LJJF, LJDF}``，截至该期累计

**投影实现（华泰单侧余额 → ZZ 双列 JFYE/DFYE）**：ZZ 表借贷双存（``JFYE``/``DFYE`` 两列），
华泰只有单侧余额 ``QCYE/QMYE``。故按科目 ``Direction`` 投影：
借方科目 ``JFYE=+余额``、贷方科目 ``DFYE=+余额``（另一侧为 0），
使 ``JFYE−DFYE`` 得到"借方为正、贷方为负"的净余额（net），对齐 ``get_field`` 的方向规则。

**期间口径**：本项目 ``period=k`` 表示**截至第 k 期的累计口径**（对齐 spec R2 的
"``JFFS("1122", KJQ=12)`` = 12 月借方累计发生" 与 reconciliation 的全年值）；
``period=0`` 为期初、``period=None``/``99`` 视为年末（12 期）。逐月发生额仍可通过
``amount_index`` / ``get_field("J12", ...)`` 直接取得。
"""

from __future__ import annotations

import re
from typing import Any, Optional

import pandas as pd

from workbench.data.models import LedgerData

# 宽表逐月列名
J_COLS: list[str] = [f"J{i}" for i in range(1, 13)]
D_COLS: list[str] = [f"D{i}" for i in range(1, 13)]
MONTHS: list[int] = list(range(1, 13))

# 单月发生额字段直读：J12 / D3 / (SL)J<n>
_MONTH_FIELD_RE = re.compile(r"^(?:SL)?([JD])(\d{1,2})$")


def _norm_code(value: Any) -> str:
    """科目号归一化：去除小数尾（JSON 数值型如 1001.0）与空白。"""
    if value is None:
        return ""
    text = str(value).strip()
    if text.endswith(".0"):
        text = text[:-2]
    return text


def _is_debit(direction: Any) -> bool:
    """Direction 是否借方（"借方"/"借" 皆视为借方）。"""
    return str(direction).strip().startswith("借")


class LedgerView:
    """ZZ 语义的总账访问视图（``GetZZData`` 的宿主）。

    用 ``LedgerView.from_ledger(ledger_data)`` 构建；公开方法：

    - :meth:`seek`           复合键 ``(期间, 科目, 币种, 数据类型)`` 定位，返回记录 dict 或 None
    - :meth:`get_field`      取字段值，实现母本 ``GetZZData`` 的余额方向规则
    - :meth:`sum_by_prefix`  前缀汇总（叶子科目合计，供 DSL 取父级发生额）
    - :meth:`monthly_amount` 读取单月发生额（绕过累计口径）
    """

    def __init__(
        self,
        balances: pd.DataFrame,
        accounts: pd.DataFrame,
        source: str = "",
    ) -> None:
        self.source = source
        self.balances = balances
        self.accounts = accounts
        # 科目号 -> 行（余额宽表）；科目名 -> 科目号（Name2Code 兜底）
        self._rows: dict[str, dict[str, Any]] = {}
        self._name_to_code: dict[str, str] = {}
        self.balance_index = pd.DataFrame()
        self.amount_index = pd.DataFrame()
        self.cum_amount_index = pd.DataFrame()
        self._build(balances, accounts)

    # ------------------------------------------------------------------
    # 构建
    # ------------------------------------------------------------------
    @classmethod
    def from_ledger(cls, ledger_data: LedgerData) -> "LedgerView":
        """从 :class:`LedgerData` 构建视图（余额索引 + 发生额索引）。"""
        return cls(
            balances=getattr(ledger_data, "balances", pd.DataFrame()),
            accounts=getattr(ledger_data, "accounts", pd.DataFrame()),
            source=getattr(ledger_data, "source", ""),
        )

    def _build(self, balances: pd.DataFrame, accounts: pd.DataFrame) -> None:
        if balances is None or balances.empty:
            return

        # 科目名 -> 科目号（Name2Code 兜底表）
        if accounts is not None and not accounts.empty and "AccountCode" in accounts.columns:
            for code, name in zip(accounts["AccountCode"], accounts.get("AccountName", [])):
                key = str(name).strip()
                if key and key not in self._name_to_code:
                    self._name_to_code[key] = _norm_code(code)

        has_valid_cols = set(J_COLS + D_COLS).issubset(balances.columns)
        if not has_valid_cols:
            # 无逐月发生额列（异常/降级）：仅保留科目定位，索引为空
            for _, row in balances.iterrows():
                self._rows[_norm_code(row.get("AccountCode"))] = row.to_dict()
            return

        bal_rows: list[dict[str, Any]] = []
        amount_rows: list[dict[str, Any]] = []
        cum_rows: list[dict[str, Any]] = []

        for _, row in balances.iterrows():
            rec = row.to_dict()
            code = _norm_code(row.get("AccountCode"))
            if not code:
                continue
            self._rows.setdefault(code, {})
            debit = _is_debit(row.get("Direction"))
            sign = 1.0 if debit else -1.0

            qcye = float(row.get("QCYE", 0.0) or 0.0)
            qmye = float(row.get("QMYE", 0.0) or 0.0)
            net0 = sign * qcye  # 期初净余额（借正贷负）

            # 期初（期间 0）
            self._rows[code][0] = {
                "QCYE": net0,
                "LJJF": 0.0,
                "LJDF": 0.0,
                "QMYE": net0,
                "JFFS": 0.0,
                "DFFS": 0.0,
                "SLJFFS": 0.0,
                "SLDFFS": 0.0,
            }
            bal_rows.append(
                {"account": code, "period": 0, "QCYE": net0, "LJJF": 0.0,
                 "LJDF": 0.0, "QMYE": net0}
            )

            cum_jf = 0.0
            cum_df = 0.0
            stated = sign * qmye  # 余额列的期末净额（借正贷负）
            for month in MONTHS:
                jf = float(row.get(f"J{month}", 0.0) or 0.0)
                df = float(row.get(f"D{month}", 0.0) or 0.0)
                cum_jf += jf
                cum_df += df
                net = net0 + cum_jf - cum_df  # 期末净余额（借正贷负）
                # 校验：投影推算的期末净余额应与余额列一致；不一致时以余额列为准
                if month == 12 and abs(net - stated) > 0.01:
                    net = stated
                self._rows[code][month] = {
                    "QCYE": net0,
                    "LJJF": cum_jf,
                    "LJDF": cum_df,
                    "QMYE": net,
                    "JFFS": cum_jf,
                    "DFFS": cum_df,
                    "SLJFFS": 0.0,
                    "SLDFFS": 0.0,
                }
                amount_rows.append(
                    {"account": code, "month": month, "JF": jf, "DF": df}
                )
                cum_rows.append(
                    {"account": code, "period": month, "LJJF": cum_jf, "LJDF": cum_df}
                )
                bal_rows.append(
                    {"account": code, "period": month, "QCYE": net0,
                     "LJJF": cum_jf, "LJDF": cum_df, "QMYE": net}
                )

        self.balance_index = pd.DataFrame(bal_rows).set_index(["account", "period"]).sort_index()
        self.amount_index = pd.DataFrame(amount_rows).set_index(["account", "month"]).sort_index()
        self.cum_amount_index = pd.DataFrame(cum_rows).set_index(["account", "period"]).sort_index()

    # ------------------------------------------------------------------
    # 定位与字段取值
    # ------------------------------------------------------------------
    @property
    def base_currency(self) -> str:
        """本位币标识（华泰 compact 数据集未携带币种列，以空串表示本位币）。"""
        return ""

    def currencies(self, code: str) -> list[str]:
        """某科目的全部币种列表。

        华泰未启用外币（``WBFlag`` 恒为 False 且无外币发生额列），故仅返回本位币；
        保留列表结构以便后续接入外币账套时扩展 ``DataType="*"`` 的递归汇总。
        """
        return [self.base_currency]

    def _foreign_currencies(self, code: str) -> list[str]:
        """除本位币外的外币列表（华泰为空）。"""
        return [bz for bz in self.currencies(code) if bz != self.base_currency]

    def _resolve_account(self, account: str) -> Optional[str]:
        """科目号解析：直接命中 -> 返回；否则按科目名匹配一次（Name2Code 语义）。"""
        code = _norm_code(account)
        if code in self._rows:
            return code
        name = str(account).strip()
        mapped = self._name_to_code.get(name)
        if mapped and mapped in self._rows:
            return mapped
        return None

    def _record(self, period: int, code: str, currency: str) -> Optional[dict[str, Any]]:
        """构造单条 ZZ 风格记录（单币种、含母本差值所需的 JFYE/DFYE 底层值）。"""
        period = self._norm_period(period)
        fields = self._rows.get(code, {}).get(period)
        if fields is None:
            return None
        net = fields["QMYE"]
        return {
            "KJQ": period,
            "KMID": code,
            "BZID": currency,
            "DataType": "1",
            "JFFS": fields["JFFS"],
            "DFFS": fields["DFFS"],
            "LJJF": fields["LJJF"],
            "LJDF": fields["LJDF"],
            # 双列制投影：净余额落在方向侧（借→JFYE，贷→DFYE）
            "JFYE": net if net >= 0 else 0.0,
            "DFYE": -net if net < 0 else 0.0,
            "QCYE": fields["QCYE"],
            "QMYE": net,
            "SLJFFS": fields["SLJFFS"],
            "SLDFFS": fields["SLDFFS"],
            "SLJFYE": 0.0,
            "SLDFYE": 0.0,
        }

    def seek(
        self,
        period: int,
        account: str,
        currency: str = "",
        data_type: str = "*",
    ) -> Optional[dict[str, Any]]:
        """按复合键 ``(期间, 科目, 币种, 数据类型)`` 定位（模拟 ZZ 的复合 Seek）。

        - ``account`` 未命中时按科目名兜底一次（Name2Code）
        - ``currency=""`` 且 ``data_type="*"`` 时递归汇总全部币种的本位币值
          （华泰仅本位币，结果即本位币记录）
        - 命中返回记录 dict（含 ``KMID``/``BZID``/``DataType`` 与实际字段），否则 None
        """
        code = self._resolve_account(account)
        if code is None:
            return None
        want_aggregate = data_type == "*" and currency == ""
        if want_aggregate:
            return self._aggregate_currencies(period, code)
        rec = self._record(self._norm_period(period), code, currency or self.base_currency)
        if rec is not None:
            rec["DataType"] = "1" if data_type in ("", "1") else data_type
        return rec

    def _aggregate_currencies(self, period: int, code: str) -> Optional[dict[str, Any]]:
        """``DataType="*"`` 分支：逐币种递归汇总（母本 NoMatch 分支的等价实现）。"""
        total = self._record(self._norm_period(period), code, self.base_currency)
        if total is None:
            return None
        total["DataType"] = "*"
        for bz in self._foreign_currencies(code):  # 华泰为空，保留递归结构
            part = self._record(self._norm_period(period), code, bz)
            if part is None:
                continue
            for key in ("JFFS", "DFFS", "JFYE", "DFYE", "QCYE", "QMYE"):
                total[key] = total.get(key, 0.0) + part.get(key, 0.0)
        return total

    def get_field(self, field: str, account: str, period: int) -> float:
        """取字段值，严格实现母本 ``GetZZData`` 的余额方向规则。

        - 字段名含 ``JFYE`` -> ``JFYE − DFYE``（借方余额）
        - 字段名含 ``DFYE`` -> ``DFYE − JFYE``（贷方余额）
        - ``JFFS``/``LJJF``  -> 截至该期的借方累计发生额；``DFFS``/``LJDF`` 为贷方
        - ``QMYE``/``QCYE``/``YE`` -> **方向投影**净余额（借方科目取正、贷方科目取负）

        前缀 ``QC`` 的字段（如 ``QCJFYE``）按**期初**（period=0）解释，与母本
        ``QCJFYE(KMID)=JFYE(KMID, 0)`` 一致；未命中时返回 0.0（母本 default(decimal)）。
        """
        upper = field.upper()
        query_period = 0 if upper.startswith("QC") else self._norm_period(period)

        # 单月发生额直读（绕过累计口径）：J12 / D3 / SLJ12
        month_match = _MONTH_FIELD_RE.match(upper)
        if month_match and "YE" not in upper:
            side, month = month_match.group(1), int(month_match.group(2))
            return self.monthly_amount(account, month, "JF" if side == "J" else "DF")

        # 数量字段（华泰未启用数量核算）
        if "SL" in upper:
            return 0.0

        rec = self.seek(query_period, account)
        if rec is None:
            return 0.0

        if "JFYE" in upper:
            return rec["JFYE"] - rec["DFYE"]
        if "DFYE" in upper:
            return rec["DFYE"] - rec["JFYE"]
        if "JFFS" in upper or "LJJF" in upper or upper == "JF":
            return rec["JFFS"]
        if "DFFS" in upper or "LJDF" in upper or upper == "DF":
            return rec["DFFS"]
        if upper in {"QMYE", "QCYE", "YE"}:
            return rec["QMYE"]
        # 其余未知字段按其原值返回（母本 Fields[Field].Value）
        return float(rec.get(upper, rec.get(field, 0.0)) or 0.0)

    def monthly_amount(self, account: str, month: int, side: str = "JF") -> float:
        """读取单月（1..12）发生额（不做累计）。``side`` 取 ``"JF"`` 或 ``"DF"``。"""
        code = self._resolve_account(account)
        if code is None:
            return 0.0
        fields = self._rows.get(code, {}).get(self._norm_period(month))
        if fields is None:
            return 0.0
        # 单月值 = 累计(month) − 累计(month-1)
        key = "JFFS" if side.upper() == "JF" else "DFFS"
        prev = self._rows.get(code, {}).get(month - 1)
        return float(fields[key]) - float(prev[key]) if prev else float(fields[key])

    # ------------------------------------------------------------------
    # 前缀汇总
    # ------------------------------------------------------------------
    def leaf_accounts(self, prefix: str) -> list[str]:
        """前缀下**叶子**科目（排除作为其它科目前缀的中间父级，避免重复计算）。"""
        prefix = _norm_code(prefix)
        codes = [c for c in self._rows if c.startswith(prefix)]
        return [
            code
            for code in codes
            if not any(other != code and other.startswith(code) for other in codes)
        ]

    def sum_by_prefix(self, prefix: str, period: int, field: str = "JF") -> float:
        """前缀汇总：``prefix`` 下所有叶子科目在 ``period`` 的 ``field`` 合计。

        eCPA 把损益记账在叶子级（``640101``/``640105``…），父级 ``6401`` 自身无发生额，
        故 DSL 取"营业成本 6401 系合计"必须前缀汇总叶子科目。排除了中间父级，避免
        父级=子级之和造成的双计（如华泰 ``AccountBalance`` 中 ``6401`` 行 = 其子级之和）。
        """
        return float(
            sum(self.get_field(field, code, period) for code in self.leaf_accounts(prefix))
        )

    # ------------------------------------------------------------------
    # 内部工具
    # ------------------------------------------------------------------
    @staticmethod
    def _norm_period(period: Any) -> int:
        """期间归一化：None/99 -> 年末(12)，其余转 int。"""
        if period is None or period == 99:
            return 12
        return int(period)
