# -*- coding: utf-8 -*-
"""eCPA 取数 DSL 函数库（Task 5.1 / spec R2「Formula Engine」）。

职责边界
--------
把 ``dsl_functions.json`` 注册的 82 个取数函数中可实现的 77 个 + ``clsZWFormula.cs`` 的核心函数族
（合计可执行 104；口径收敛见 ``meta.canonical`` 与 ``tests/contract/dsl_functions_inventory.csv``，
2026-11-19）
实现为可注入 :class:`workbench.engine.dsl.parser.EvalEnv` 的函数注册表
（``dict[str, callable]``）。函数语义母本为反编译 ``clsZWFormula.cs`` / ``clsDGFormula.cs``：
函数名即 ZZ 字段名，全部是 ``GetZZData(Field, KMID, KJQ, BZID, DataType)`` 的薄封装。

函数名→LedgerView 映射规则
--------------------------
- **发生额族** ``JFFS``/``DFFS``：字段名即 ``JFFS``/``DFFS``，调用
  ``LedgerView.get_field(field, 科目, 期间)``；``period``（KJQ）默认 99 → 12 期，
  语义为"截至第 k 期累计"（与 ledger.py 口径一致）。父级科目按前缀汇总**叶子**科目，
  避免父级=子级之和的双计。
- **余额族** ``YE``/``QCYE``/``QMYE`` 等：母本 ``YE`` 先查科目平衡方向 ``YEFX``，
  ``贷`` → ``GetZZData("DFYE", ...)``（= ``DFYE−JFYE``），否则 ``GetZZData("JFYE", ...)``
  （= ``JFYE−DFYE``）；即返回**科目自身方向**的余额（贷方科目为正）。故本实现按科目
  ``Direction`` 选择 ``JFYE``/``DFYE`` 做差（而非直接用已含符号的 ``get_field("QMYE")``）。
- **调整/重分类族** ``TZJ``/``TZD``/``QCTZJ``/``CFLJ``/``QCYEA``/``QMYEA`` 等：直读
  ``AccountBalance`` 宽表的审定列（``TZ*``/``CFL*``/``TZYE``/``TZQCYE``）；``*A`` 出现额
  （``JFFSA``/``DFFSA``）= ``LJJF/LJDF + TZJ/TZD + CFLJ/CFLD``（母本 ``LJJFA``/``LJDFA``）。
- **外币 WB / 数量 SL**：华泰单币种、未启用数量核算，WB 返回本位币同值、SL 返回 0。
- **报表族** ``BBQC``/``BBQM``：按 ``TrialBalance`` 的 ``ReportItemName``（或纯数字 ``RowNum``）
  匹配，取 ``QC``/``QM``（未审，默认）或经 ``use_adjusted`` 开关切换 ``QCAdjusted``/``QMAdjusted``。
- **辅助核算 / 利润表 / 底稿** 等数据源缺失的函数：返回 0 并记录 warning（不抛异常）；
  无法实现的注册表函数注册为**显式未支持**，调用时抛 :class:`NotImplementedFunctionError`。

半成品与显式未支持
------------------
注册表 82 函数中，数据源在本项目模型内不存在的 5 个（底稿取数 ``MXBData``/``MXBDataText``/
``VLOOKUP``、外币名称 ``BWBName``、当前科目 ``DQKM``）注册为显式未支持占位；
``MXBData``/``MXBDataText`` 在 ``register_all(workpaper_view=…)`` 注入后条件可用。
"""

from __future__ import annotations

import calendar
import json
import logging
import re
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Optional

import pandas as pd

from workbench.engine.ledger import LedgerView

logger = logging.getLogger(__name__)

__all__ = [
    "DslFunctionError",
    "NotImplementedFunctionError",
    "ReportUnavailableError",
    "DataSourceUnavailable",
    "FunctionLibrary",
    "load_registry",
    "registry_names",
    "register_all",
    "REGISTRY_PATH",
]

# 注册表默认位置：workbench/rules/dsl_functions.json
REGISTRY_PATH = Path(__file__).resolve().parents[2] / "rules" / "dsl_functions.json"

_LEVEL1_RE = re.compile(r"^\d{4}")
_NUMERIC_RE = re.compile(r"^-?\d+(?:\.0)?$")

#: 报表项目别名（旧准则/eCPA 写法 → 模板写法）；惰性加载，失败时按原样匹配
_ITEM_ALIAS_CACHE: Optional[dict[str, str]] = None

#: 附注模板里的旧科目名 → 报表模板行名（仅用于**无 TrialBalance 时的报表回退**）
_LEGACY_REPORT_ALIAS: dict[str, str] = {
    "产品销售收入": "主营业务收入",
    "产品销售成本": "主营业务成本",
    "产品销售税金及附加": "主营业务税金及附加",
    "商品销售收入": "主营业务收入",
    "商品销售成本": "主营业务成本",
}

#: 报表行名前缀（序号 / 加减项 / "其中"），比对前统一剥离
_LABEL_PREFIX_RE = re.compile(r"^(?:[一二三四五六七八九十]+、|减[:：]|加[:：、]|其中[:：])")


def _normalize_report_label(text: Any) -> str:
    """剥离报表行名的序号/加减前缀，得到可比较的项目名。"""
    value = re.sub(r"[\s\u3000]+", "", str(text or "")).strip()
    previous = None
    while previous != value:
        previous = value
        value = _LABEL_PREFIX_RE.sub("", value)
    return value


def _item_alias() -> dict[str, str]:
    """加载 ``rules/item_alias.json`` 的 ``account_alias``（旧报表项目名 → 模板名）。"""
    global _ITEM_ALIAS_CACHE
    if _ITEM_ALIAS_CACHE is None:
        path = Path(__file__).resolve().parents[2] / "rules" / "item_alias.json"
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
            _ITEM_ALIAS_CACHE = {
                str(key).strip(): str(value).strip()
                for key, value in (payload.get("account_alias") or {}).items()
                if str(key).strip() and str(value).strip()
            }
        except (OSError, ValueError):
            _ITEM_ALIAS_CACHE = {}
    return _ITEM_ALIAS_CACHE


def _item_candidates(text: str) -> list[str]:
    """报表项目名的候选写法（原样 → 别名目标 → 同一目标的其他来源名）。

    为什么需要"反向候选"：同一行在不同口径下有两个名字，例如
    ``负债和所有者权益总计``（模板）与 ``负债和所有者权益（或股东权益）总计``（eCPA），
    规则里又可能写成 ``负债及股东权益总计``。只做单向别名会在派生表上再次失配；
    反过来，若调用方已经传入了"目标名"，也要能回退到它的来源名。
    """
    alias = _item_alias()
    names = [text]
    target = alias.get(text)
    anchor = target if target else text
    if anchor not in names:
        names.append(anchor)
    for source, value in alias.items():
        if value == anchor and source not in names:
            names.append(source)
    return names


class DslFunctionError(Exception):
    """取数 DSL 函数层异常基类。"""


class NotImplementedFunctionError(DslFunctionError):
    """函数已在注册表中登记但尚未实现（显式未支持），调用时抛出。"""

    def __init__(self, name: str, description: str = "") -> None:
        self.name = name
        self.description = description
        message = f"取数函数 {name} 暂未支持"
        if description:
            message += f"（{description}）"
        super().__init__(message)


class ReportUnavailableError(DslFunctionError):
    """报表族取数（``BBQ*``）的**报表编号**对应的数据源在本项目不存在，调用时抛出。

    与 :class:`NotImplementedFunctionError` 区分：本异常表示报表源（如现金流量表 ``CashTab``）
    缺失，而**非**函数未实现。华泰未编制现金流量表（``CashTab`` 0 行），故报表编号 3 取数不可用。
    """

    def __init__(self, name: str, report: Any, reason: str = "") -> None:
        self.name = name
        self.report = report
        self.reason = reason
        message = f"报表族取数 {name} 的报表 {report} 不可用"
        if reason:
            message += f"（{reason}）"
        super().__init__(message)


class DataSourceUnavailable(DslFunctionError):
    """取数所用**数据源整体缺失**（如 ``TrialBalance`` 表缺失或为空），调用时抛出。

    与"取数未命中返回 0"严格区分：数据源缺失时**不得**返回 0，否则会制造
    "0 = 0 假通过"。执行器捕获本异常后把规则标为不适用（``applicable=False``）。
    """

    def __init__(self, source: str, reason: str = "") -> None:
        self.source = source
        self.reason = reason
        message = f"数据源 {source} 不可用"
        if reason:
            message += f"（{reason}）"
        super().__init__(message)


def _norm_code(value: Any) -> str:
    """科目号归一化：去除数值型小数尾与空白（与 ledger._norm_code 同语义）。"""
    if value is None:
        return ""
    text = str(value).strip()
    if text.endswith(".0"):
        text = text[:-2]
    return text


def _is_credit(direction: Any) -> bool:
    """Direction 是否贷方（"贷方"/"贷" 皆视为贷方）。"""
    return str(direction).strip().startswith("贷")


# ---------------------------------------------------------------------------
# 注册表加载
# ---------------------------------------------------------------------------
def load_registry(path: str | Path | None = None) -> dict[str, dict]:
    """加载取数函数注册表，返回 ``{函数名: 注册项}``。"""
    registry_path = Path(path) if path is not None else REGISTRY_PATH
    payload = json.loads(registry_path.read_text(encoding="utf-8"))
    return {item["function"]: item for item in payload.get("items", [])}


def registry_names(path: str | Path | None = None) -> list[str]:
    """返回注册表中的全部函数名（顺序保持与 JSON 一致）。"""
    return list(load_registry(path))


# ---------------------------------------------------------------------------
# 函数库
# ---------------------------------------------------------------------------
class FunctionLibrary:
    """把 :class:`LedgerView`（及可选的 :class:`LedgerData`）绑定进函数闭包。

    用 :func:`register_all` 构建；:attr:`warnings` 收集降级提示。
    """

    def __init__(
        self,
        view: LedgerView,
        ledger: Any = None,
        *,
        use_adjusted: bool = False,
        current_period: int = 12,
        registry_path: str | Path | None = None,
        workpaper_view: Any = None,
        system: Optional[str] = None,
    ) -> None:
        self.view = view
        self.ledger = ledger
        self.use_adjusted = use_adjusted
        self.current_period = int(current_period)
        # 底稿取数视图（批次 2）：仅当显式注入时才支持 MXBData/MXBDataText，否则保持"显式未支持"
        self.workpaper_view = workpaper_view
        #: 会计制度（报表族无 TrialBalance 时按该制度出表回退；None=自动识别）
        self.system = system
        self.warnings: list[str] = []
        self._registry = load_registry(registry_path)
        self._direction = self._build_direction(view)
        self._raw = self._build_raw(view)
        self._trial_balance = getattr(ledger, "trial_balance", None) if ledger is not None else None
        self._statement_cache: Optional[dict[str, Any]] = None

    # ------------------------------------------------------------------
    # 初始化辅助
    # ------------------------------------------------------------------
    @staticmethod
    def _build_direction(view: LedgerView) -> dict[str, str]:
        """科目号 -> 平衡方向（"借"/"贷"），供母本 ``YE`` 的方向选择。"""
        mapping: dict[str, str] = {}
        accounts = getattr(view, "accounts", None)
        if accounts is None or len(accounts) == 0 or "AccountCode" not in accounts.columns:
            return mapping
        directions = accounts.get("Direction", ["" for _ in range(len(accounts))])
        for code, direction in zip(accounts["AccountCode"], directions):
            mapping[_norm_code(code)] = "贷" if _is_credit(direction) else "借"
        return mapping

    @staticmethod
    def _build_raw(view: LedgerView) -> dict[str, dict[str, Any]]:
        """AccountBalance 宽表 ``科目号 -> 原始行 dict``（供审定/调整列直读）。"""
        rows: dict[str, dict[str, Any]] = {}
        balances = getattr(view, "balances", None)
        if balances is None or len(balances) == 0 or "AccountCode" not in balances.columns:
            return rows
        for _, row in balances.iterrows():
            rows[_norm_code(row.get("AccountCode"))] = row.to_dict()
        return rows

    # ------------------------------------------------------------------
    # 科目定位与取值
    # ------------------------------------------------------------------
    def _codes(self, account: Any) -> list[str]:
        """科目号前缀下的叶子科目清单；无法前缀匹配时按科目名兜底为单科目。"""
        leaves = self.view.leaf_accounts(account)
        if leaves:
            return leaves
        code = self.view._resolve_account(account)
        return [code] if code else []

    def _direction_of(self, code: str) -> str:
        return self._direction.get(code, "借")

    def _level1(self, account: Any) -> Any:
        """1 级科目（J1 族）：取归一化科目号前 4 位；非数字则原样。"""
        code = self.view._resolve_account(account)
        text = code if code else str(account)
        matched = _LEVEL1_RE.match(str(text))
        return matched.group(0) if matched else str(account)

    @staticmethod
    def _period(kjq: Any) -> int:
        """期间归一化：None/-1/99 -> 年末(12)，其余转 int。"""
        if kjq is None or kjq == -1 or kjq == 99:
            return 12
        return int(kjq)

    def _occurrence(self, side: str, account: Any, kjq: Any = 99) -> float:
        """发生额族：``JFFS``/``DFFS`` 字段在累计口径下的前缀合计。"""
        period = self._period(kjq)
        field = "JFFS" if side.upper() == "JF" else "DFFS"
        return float(sum(self.view.get_field(field, code, period) for code in self._codes(account)))

    def _side_balance(self, account: Any, period: int, side: str) -> float:
        """指定方向的余额：``借`` -> ``JFYE−DFYE``；``贷`` -> ``DFYE−JFYE``。"""
        field = "DFYE" if side == "贷" else "JFYE"
        return float(sum(self.view.get_field(field, code, period) for code in self._codes(account)))

    def _balance(self, account: Any, period: int) -> float:
        """自然方向余额（母本 ``YE``）：按各科目自身方向取 ``JFYE``/``DFYE`` 做差。"""
        total = 0.0
        for code in self._codes(account):
            field = "DFYE" if self._direction_of(code) == "贷" else "JFYE"
            total += float(self.view.get_field(field, code, period))
        return total

    def _raw_value(self, code: str, column: str) -> float:
        row = self._raw.get(code)
        if not row:
            return 0.0
        return float(row.get(column, 0.0) or 0.0)

    def _raw_sum(self, account: Any, column: str) -> float:
        return float(sum(self._raw_value(code, column) for code in self._codes(account)))

    def _raw_side_balance(self, account: Any, column: str, side: str) -> float:
        """原始列（``QCYE``/``QMYE``/``TZQCYE``/``TZYE``，均为自然正值）按指定方向取值。"""
        total = 0.0
        for code in self._codes(account):
            value = self._raw_value(code, column)
            total += value if self._direction_of(code) == side else -value
        return total

    def _adj_balance(self, account: Any, column: str) -> float:
        """审定后余额直读（``TZQCYE`` 期初 / ``TZYE`` 期末，自然正值）。"""
        return self._raw_sum(account, column)

    def _adj_occurrence(self, side: str, account: Any) -> float:
        """审定后发生额（母本 ``LJJFA``/``LJDFA``）= 累计 + 调整 + 重分类。"""
        base = "LJJF" if side == "JF" else "LJDF"
        adjust = "TZJ" if side == "JF" else "TZD"
        reclass = "CFLJ" if side == "JF" else "CFLD"
        total = 0.0
        for code in self._codes(account):
            total += self._raw_value(code, base) + self._raw_value(code, adjust) + self._raw_value(code, reclass)
        return float(total)

    # ------------------------------------------------------------------
    # 底层通用（母本 GetZZData / GetFZZZData / GetProfitFS）
    # ------------------------------------------------------------------
    def get_zz_data(self, field: str, kmid: Any, KJQ: Any = -1, BZID: str = "", DataType: str = "") -> float:
        """母本 ``GetZZData(Field, KMID, KJQ, BZID, DataType)``（转发 LedgerView）。

        余额字段（``QMYE``/``QCYE``/``YE``）按科目方向投影；其余字段转发
        ``LedgerView.get_field``（已实现 ``JFYE``/``DFYE`` 做差与 ``JFFS``/``DFFS`` 累计）。
        """
        upper = str(field).upper()
        period = 0 if upper.startswith("QC") else self._period(KJQ)
        if upper in {"QMYE", "QCYE", "YE"}:
            return self._balance(kmid, period)
        return float(self.view.get_field(field, kmid, period))

    def get_fzzz_data(
        self,
        FZZZType: Any,
        ItemID: Any,
        Field: str,
        KMID: Any,
        KJQ: Any = -1,
        BZID: str = "",
        DataType: str = "",
    ) -> float:
        """辅助核算取数（华泰未启用辅助核算）→ 0 并记录 warning。"""
        self._warn(f"辅助核算未启用（{FZZZType}/{ItemID}），GetFZZZData 返回 0")
        return 0.0

    def get_profit_fs(self, KMID: Any, KJQID: Any = -1, KJQID2: Any = -1) -> float:
        """利润表发生额（依赖 ProfitData 表，本项目模型未加载）→ 0 并记录 warning。"""
        self._warn("ProfitData 表不可用，GetProfitFS 返回 0")
        return 0.0

    def get_profit_fs_sq(self, KMID: Any, KJQID: Any = -1, KJQID2: Any = -1) -> float:
        """上年审定利润表发生额（依赖上年数据库）→ 0 并记录 warning。"""
        self._warn("上年 ProfitData 不可用，GetProfitFS_SQ 返回 0")
        return 0.0

    # ------------------------------------------------------------------
    # 报表族（TrialBalance）
    # ------------------------------------------------------------------
    def _tb_value(self, item: Any, column: str, type_id: Any = -1) -> float:
        """按报表项目名 / 行次读取 TrialBalance 指定列（母本 ``TBEval``）。

        安全约定（第三方复核 P0）：
        - ``TrialBalance`` 缺失/为空 → **先按报表引擎回退**（同一制度的资产负债表/利润表），
          回退也取不到才抛 :class:`DataSourceUnavailable`，**不返回 0**；
        - 报表项目**未命中**（含指定报表编号下无该行）→ 同样抛错，避免 "0 = 0" 假通过；
        - 项目名先按 ``item_alias.json`` 归一（如「负债及股东权益总计」→「负债和所有者权益总计」）。
        """
        table = self._trial_balance
        if table is None or len(table) == 0:
            fallback = self._statement_value(item, column, type_id)
            if fallback is not None:
                return fallback
            raise DataSourceUnavailable("TrialBalance", "报表族取数无试算表")
        text = str(item).strip()
        if _NUMERIC_RE.match(text):
            row_num = text[:-2] if text.endswith(".0") else text
            subset = table[table["RowNum"].astype(str).str.rstrip(".0") == row_num]
        else:
            subset = self._match_item(table, text)
            if len(subset) == 0:
                for candidate in _item_candidates(text):
                    if candidate == text:
                        continue
                    subset = self._match_item(table, candidate)
                    if len(subset):
                        text = candidate
                        break
        if len(subset) == 0:
            raise DataSourceUnavailable(
                f"TrialBalance:{text}", f"报表项目「{text}」不在试算表口径内")
        if type_id not in (None, -1, 0) and "TypeID" in subset.columns:
            subset = subset[subset["TypeID"] == int(type_id)]
            if len(subset) == 0:
                raise DataSourceUnavailable(
                    f"TrialBalance:{text}(TypeID={type_id})",
                    f"报表项目「{text}」在报表编号 {type_id} 下无数据")
        if "TypeID" in subset.columns:
            subset = subset.sort_values("TypeID")
        if column not in subset.columns:
            raise DataSourceUnavailable(
                f"TrialBalance.{column}", f"试算表缺列「{column}」")
        return float(subset.iloc[0][column] or 0.0)

    # -- 报表引擎回退（无 TrialBalance 的账套，如 .ecpa） ------------------ #
    def _statements(self) -> dict[str, pd.DataFrame]:
        """按当前制度生成资产负债表 / 利润表（惰性、只读、进程内缓存）。"""
        if self._statement_cache is None:
            from workbench.engine import financial_statements as FS

            self._statement_cache = {
                "bs": FS.build_balance_sheet(self.ledger, system=self.system),
                "is": FS.build_income_statement(self.ledger, system=self.system),
            }
        return self._statement_cache

    def _statement_value(self, item: Any, column: str,
                         type_id: Any = -1) -> Optional[float]:
        """从报表引擎取项目值（仅在无 ``TrialBalance`` 时作为回退）。

        ``column`` 语义映射：``QC*`` → 年初余额，``QM*`` → 期末余额，
        其余（利润表列）→ 本期金额。取不到返回 ``None``（由调用方抛"数据源缺失"）。
        """
        if self.ledger is None:
            return None
        try:
            frames = self._statements()
        except Exception:  # noqa: BLE001 - 回退失败保持原"数据源缺失"语义
            return None

        try:
            report = None if type_id in (None, -1, 0) else int(type_id)
        except (TypeError, ValueError):
            report = None

        text = str(item).strip()
        candidates = [text]
        legacy = _LEGACY_REPORT_ALIAS.get(text)
        if legacy:
            candidates.append(legacy)
        candidates += [c for c in _item_candidates(text) if c not in candidates]
        column_text = str(column or "")

        def _lookup(frame: pd.DataFrame, value_column: str) -> Optional[float]:
            if frame is None or frame.empty or "项目" not in frame.columns:
                return None
            if value_column not in frame.columns:
                if len(frame.columns) < 2:
                    return None
                value_column = str(frame.columns[1])
            view = frame.groupby("项目")[value_column].sum().to_dict()
            # ① 原样精确匹配
            for candidate in candidates:
                if candidate in view and not pd.isna(view[candidate]):
                    return float(view[candidate])
            # ② 归一化后精确匹配（剥离「一、」「减：」「加：」「其中：」前缀）
            normalized_view: dict[str, float] = {}
            for name, value in view.items():
                if pd.isna(value):
                    continue
                normalized_view.setdefault(_normalize_report_label(name), float(value))
            for candidate in candidates:
                key = _normalize_report_label(candidate)
                if key in normalized_view:
                    return normalized_view[key]
            # ③ 模板行名带计量单位后缀（如「其他业务利润(亏损以"-"号填列)」）→ 前缀匹配
            for name, value in view.items():
                if pd.isna(value):
                    continue
                normalized = _normalize_report_label(name)
                if any(normalized.startswith(_normalize_report_label(c)) for c in candidates):
                    return float(value)
            # ④ 行名包含项目名（如「固定资产减值准备」出现在更长的行名中）
            for name, value in view.items():
                if pd.isna(value):
                    continue
                normalized = _normalize_report_label(name)
                if any(_normalize_report_label(c) in normalized for c in candidates):
                    return float(value)
            return None

        order: list[tuple[str, str]] = []
        if report == 1:
            order = [("bs", "年初余额" if column_text.upper().startswith("QC") else "期末余额")]
        elif report == 2:
            order = [("is", "本期金额")]
        else:
            prior = column_text.upper().startswith("QC")
            order = [("bs", "年初余额" if prior else "期末余额"), ("is", "本期金额")]

        for key, value_column in order:
            value = _lookup(frames.get(key), value_column)
            if value is not None:
                return value
        return None

    @staticmethod
    def _match_item(table: pd.DataFrame, text: str) -> pd.DataFrame:
        """按 ``ReportItemName``（优先）或 ``Item`` 精确匹配报表项目。"""
        subset = pd.DataFrame()
        if "ReportItemName" in table.columns:
            subset = table[table["ReportItemName"].astype(str).str.strip() == text]
        if len(subset) == 0 and "Item" in table.columns:
            subset = table[table["Item"].astype(str).str.strip() == text]
        return subset

    def _bbq(self, name: str, item: Any, column: str, report: Any = -1) -> float:
        """报表族取数：``BBQ*(item[, 报表编号])``。

        - 报表编号省略（``-1``/``None``/``0``）→ **自动**（不按 ``TypeID`` 过滤，向后兼容，
          与既有单参数调用行为完全一致）。
        - 报表编号 ``1`` → 资产负债表、``2`` → 利润表：与 ``TrialBalance.TypeID`` 一致，
          按 ``TypeID == 报表编号`` 过滤取值。
        - 报表编号 ``3`` → 现金流量表：华泰**未编制**（``CashTab`` 0 行），数据源缺失，
          抛 :class:`ReportUnavailableError`（不伪造 0，由执行器标注为 skipped）。
        """
        if report not in (None, "", -1, 0):
            try:
                num = int(report)
            except (TypeError, ValueError):
                num = -1
            if num == 3:
                raise ReportUnavailableError(name, 3, "华泰未编制现金流量表（CashTab 0 行），报表 3 取数不可用")
            if num in (1, 2):
                return self._tb_value(item, column, num)
        return self._tb_value(item, column, -1)

    # ------------------------------------------------------------------
    # 底稿取数族（MXBData / MXBDataText，批次 2）
    # ------------------------------------------------------------------
    @staticmethod
    def _row_index(row: Any) -> Optional[int]:
        """``MXBData`` 第三参 → 行号（空/非数字 → None）。"""
        if row is None or (isinstance(row, str) and not row.strip()):
            return None
        try:
            return int(float(row))
        except (TypeError, ValueError):
            return None

    def _mxb_data(self, item: Any, region: Any = "", row: Any = "") -> Any:
        """母本 ``MXBData(科目, 区域 [, 行号])``：底稿命名区域取数。

        行号为空即取该区域合计（注册表 ``sNote``）；非空时，命名区域未命中后由
        :meth:`WorkpaperView.region_value` **按行号**读单元格数值（该行须恰有一个数值单元格）。
        **未命中返回 None**（不返回 0、不抛异常——0 是合法数据值）。未注入
        ``workpaper_view`` 时抛 :class:`NotImplementedFunctionError`（与既有行为一致）。
        """
        if self.workpaper_view is None:
            raise NotImplementedFunctionError(
                "MXBData", "底稿取数需注入 WorkpaperView（register_all(..., workpaper_view=...)）"
            )
        value, prov = self.workpaper_view.region_value(item, region, row=self._row_index(row))
        if value is None:
            self._warn(f"MXBData({item!r},{region!r}) 未命中底稿区域，返回 None：{prov.get('note', '')}")
        elif prov.get("suspect"):
            self._warn(f"MXBData({item!r},{region!r})={value} 与报表侧不一致（suspect）：{prov.get('note', '')}")
        return value

    def _mxb_data_text(self, item: Any, region: Any = "", row: Any = "") -> Any:
        """母本 ``MXBDataText(科目, 区域 [, 行号])``：底稿命名区域取文字。"""
        if self.workpaper_view is None:
            raise NotImplementedFunctionError(
                "MXBDataText", "底稿取数需注入 WorkpaperView（register_all(..., workpaper_view=...)）"
            )
        text, prov = self.workpaper_view.region_text(item, region, row=self._row_index(row))
        if text is None:
            self._warn(f"MXBDataText({item!r},{region!r}) 未命中底稿区域，返回 None：{prov.get('note', '')}")
        return text

    # ------------------------------------------------------------------
    # 注册
    # ------------------------------------------------------------------
    def _warn(self, message: str) -> None:
        if message in self.warnings:
            return  # 已记录过：不再重复刷日志（去重后仅保留首次告警，避免大批量调用刷屏）
        self.warnings.append(message)
        logger.warning("[DSL] %s", message)

    def _unsupported(self, name: str, description: str = "") -> Callable[..., float]:
        def _fn(*args: Any, **kwargs: Any) -> float:
            raise NotImplementedFunctionError(name, description)

        return _fn

    # ------------------------------------------------------------------
    # 基本信息 / 系统字段族（SPEC F-03；语义来源 cEvalDG.GetFormulaValByPar）
    # ------------------------------------------------------------------
    def _extras_frame(self, key: str) -> Any:
        """从 ``ledger.extras`` 取一张非空表；任一环节缺失返回 ``None``。"""
        ledger = self.ledger
        extras = getattr(ledger, "extras", None) if ledger is not None else None
        if not isinstance(extras, dict):
            return None
        frame = extras.get(key)
        if frame is None or getattr(frame, "empty", True):
            return None
        return frame

    def _unit_name(self) -> str:
        """``DWMC``：被审计单位全称。缺失返回空串（不抛）。"""
        frame = self._extras_frame("unit_info")
        if frame is not None:
            for col in ("UnitName", "UNITNAME", "unitname", "DWMC"):
                if col in frame.columns:
                    vals = frame[col].dropna()
                    if len(vals):
                        return str(vals.iloc[0]).strip()
        self._warn("DWMC 缺少 unit_info.UnitName，返回空串")
        return ""

    def _currency_name(self) -> str:
        """``BWBNAME``：本位币名称；无名称表时回退币种代码。"""
        code = ""
        try:
            if self.view is not None:
                code = str(self.view.base_currency or "")
        except Exception:  # noqa: BLE001 - 视图异常不应中断公式求值
            code = ""
        if not code:
            return ""
        path = Path(__file__).resolve().parents[2] / "rules" / "currency_names.json"
        try:
            if path.exists():
                mapping = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(mapping, dict) and mapping.get(code):
                    return str(mapping[code])
        except Exception:  # noqa: BLE001 - 可选文件，损坏即回退
            pass
        return code

    def _period_bounds(self) -> tuple[int, int]:
        """(会计年度, 期间号)。年度优先取 ``extras['period_info']``，否则系统年。"""
        month = int(self.current_period or 12)
        month = max(1, min(12, month))
        year: Optional[int] = None
        frame = self._extras_frame("period_info")
        if frame is not None:
            for col in ("Year", "YEAR", "year", "KJND"):
                if col in frame.columns:
                    vals = frame[col].dropna()
                    if len(vals):
                        try:
                            year = int(vals.iloc[0])
                            break
                        except (TypeError, ValueError):
                            pass
        if year is None:
            year = datetime.now().year
        return year, month

    def _current_period_text(self) -> str:
        y, m = self._period_bounds()
        return f"{y}-{m:02d}"

    def _current_year(self) -> int:
        return self._period_bounds()[0]

    def _report_period_text(self) -> str:
        y, _ = self._period_bounds()
        return f"{y}年度"

    def _report_date_text(self) -> str:
        y, m = self._period_bounds()
        return f"{y}-{m:02d}-{calendar.monthrange(y, m)[1]:02d}"

    def _registered_user(self) -> str:
        """``ZCYHM``：eCPA 注册用户名；本工作台无对应概念，显式返回空串。"""
        self._warn("ZCYHM（注册用户名）在本工作台无对应概念，返回空串")
        return ""

    def _basic_info(self, item: Any = "") -> Any:
        """``JBXX``：项目基本信息集合 / 单项。"""
        key = str(item or "").strip()
        table: dict[str, Callable[[], Any]] = {
            "单位名称": self._unit_name,
            "单位简称": lambda: (self._unit_name() or "")[:8],
            "本位币": lambda: (str(self.view.base_currency or "") if self.view is not None else ""),
            "本位币名称": self._currency_name,
            "期间": self._current_period_text,
            "报表期间": self._report_period_text,
            "报表日期": self._report_date_text,
            "会计年度": self._current_year,
        }
        if not key:
            return {k: fn() for k, fn in table.items()}
        fn = table.get(key)
        if fn is None:
            self._warn(f"JBXX 未知项：{key!r}")
            return None
        return fn()

    def _balance_columns(self) -> set[str]:
        """余额表列名集合（对 pandas Index 安全：不做真值判断）。"""
        balances = getattr(self.view, "balances", None)
        columns = getattr(balances, "columns", None)
        if columns is None:
            return set()
        try:
            return {str(c) for c in columns}
        except TypeError:
            return set()

    def _occurrence_sq(self, side: str, account: Any, kjq: Any = 99) -> float:
        """``JFFSJ1_SQ`` / ``DFFSJ1_SQ``：优先 SQ 列，缺失回退普通口径。"""
        base = self._occurrence(side, self._level1(account), kjq)
        if abs(base) > 1e-9:
            return base
        col = "JFJ1_SQ" if side == "JF" else "DFJ1_SQ"
        if col in self._balance_columns():
            return self._raw_sum(self._level1(account), col)
        self._warn(f"{side}FSJ1_SQ 缺少 {col} 列，回退普通口径")
        return base

    def _profit_carry_occurrence(self, name: str) -> Callable[..., float]:
        """利润结转发生额族（``LRJZFS*``）。

        口径尚未在真实样本上验证：若余额表存在同名列则直读，否则返回 0.0 并告警。
        这样既让公式可求值，又不虚构未经验证的口径。
        """

        def _fn(KMID: Any = "", KJQ: Any = -1) -> float:
            if name in self._balance_columns():
                return self._raw_sum(self._level1(KMID), name)
            self._warn(f"{name} 口径未在样本中验证，返回 0")
            return 0.0

        return _fn

    def _core_functions(self) -> dict[str, Callable[..., Any]]:
        """核心函数族 + 注册表内可实现的函数（其余由 :meth:`build` 补为显式未支持）。"""
        f: dict[str, Callable[..., Any]] = {}

        # —— 底层通用 ——
        f["GetZZData"] = self.get_zz_data
        f["GetFZZZData"] = self.get_fzzz_data
        f["GetProfitFS"] = self.get_profit_fs
        f["GetProfitFS_SQ"] = self.get_profit_fs_sq

        # —— 发生额族 ——
        f["JFFS"] = lambda KMID, KJQ=99: self._occurrence("JF", KMID, KJQ)
        f["DFFS"] = lambda KMID, KJQ=99: self._occurrence("DF", KMID, KJQ)
        f["JFFSJ1"] = lambda KMID, KJQ=99: self._occurrence("JF", self._level1(KMID), KJQ)
        f["DFFSJ1"] = lambda KMID, KJQ=99: self._occurrence("DF", self._level1(KMID), KJQ)
        f["JFFSA"] = lambda KMID: self._adj_occurrence("JF", KMID)
        f["DFFSA"] = lambda KMID: self._adj_occurrence("DF", KMID)
        f["JFFSJ1A"] = lambda KMID: self._adj_occurrence("JF", self._level1(KMID))
        f["DFFSJ1A"] = lambda KMID: self._adj_occurrence("DF", self._level1(KMID))
        f["WBJFFS"] = lambda KMID, BZID="", KJQ=99: self._occurrence("JF", KMID, KJQ)
        f["WBDFFS"] = lambda KMID, BZID="", KJQ=99: self._occurrence("DF", KMID, KJQ)
        f["SLJFFS"] = lambda KMID, KJQ=99: 0.0
        f["SLDFFS"] = lambda KMID, KJQ=99: 0.0

        # —— 余额族 ——
        f["YE"] = lambda KMID, KJQ=-1: self._balance(KMID, self._period(KJQ))
        f["QCYE"] = lambda KMID: self._balance(KMID, 0)
        f["QMYE"] = lambda KMID: self._balance(KMID, self.current_period)
        f["YEJ1"] = lambda KMID, KJQ=-1: self._balance(self._level1(KMID), self._period(KJQ))
        f["QCYEJ1"] = lambda KMID: self._balance(self._level1(KMID), 0)
        f["QMYEJ1"] = lambda KMID: self._balance(self._level1(KMID), self.current_period)
        f["JFYE"] = lambda KMID, KJQ=-1: self._side_balance(KMID, self._period(KJQ), "借")
        f["DFYE"] = lambda KMID, KJQ=-1: self._side_balance(KMID, self._period(KJQ), "贷")
        f["QCJFYE"] = lambda KMID: self._side_balance(KMID, 0, "借")
        f["QCDFYE"] = lambda KMID: self._side_balance(KMID, 0, "贷")
        f["QMJFYE"] = lambda KMID: self._side_balance(KMID, self.current_period, "借")
        f["QMDFYE"] = lambda KMID: self._side_balance(KMID, self.current_period, "贷")
        f["WBYE"] = lambda KMID, BZID="", KJQ=-1: self._balance(KMID, self._period(KJQ))
        f["QCWBYE"] = lambda KMID, BZID="": self._balance(KMID, 0)
        f["QMWBYE"] = lambda KMID, BZID="": self._balance(KMID, self.current_period)
        f["WBJFYE"] = lambda KMID, BZID="", KJQ=-1: self._side_balance(KMID, self._period(KJQ), "借")
        f["WBDFYE"] = lambda KMID, BZID="", KJQ=-1: self._side_balance(KMID, self._period(KJQ), "贷")
        f["QCWBJFYE"] = lambda KMID, BZID="": self._side_balance(KMID, 0, "借")
        f["QCWBDFYE"] = lambda KMID, BZID="": self._side_balance(KMID, 0, "贷")
        f["SLYE"] = lambda KMID, KJQ=-1: 0.0
        f["SLJFYE"] = lambda KMID, KJQ=-1: 0.0
        f["SLDFYE"] = lambda KMID, KJQ=-1: 0.0
        f["QCSLYE"] = lambda KMID: 0.0
        f["QCSLJFYE"] = lambda KMID: 0.0
        f["QCSLDFYE"] = lambda KMID: 0.0

        # —— 调整后余额族 ——
        f["YEA"] = lambda KMID, KJQ=-1: self._adj_balance(KMID, "TZYE")
        f["QCYEA"] = lambda KMID: self._adj_balance(KMID, "TZQCYE")
        f["QMYEA"] = lambda KMID: self._adj_balance(KMID, "TZYE")
        f["QCYEJ1A"] = lambda KMID: self._adj_balance(self._level1(KMID), "TZQCYE")
        f["QMYEJ1A"] = lambda KMID: self._adj_balance(self._level1(KMID), "TZYE")
        f["JFQCYEJ1"] = lambda KMID: self._raw_side_balance(self._level1(KMID), "QCYE", "借")
        f["DFQCYEJ1"] = lambda KMID: self._raw_side_balance(self._level1(KMID), "QCYE", "贷")
        f["JFQMYEJ1"] = lambda KMID: self._raw_side_balance(self._level1(KMID), "QMYE", "借")
        f["DFQMYEJ1"] = lambda KMID: self._raw_side_balance(self._level1(KMID), "QMYE", "贷")
        f["JFQCYEJ1A"] = lambda KMID: self._raw_side_balance(self._level1(KMID), "TZQCYE", "借")
        f["DFQCYEJ1A"] = lambda KMID: self._raw_side_balance(self._level1(KMID), "TZQCYE", "贷")
        f["JFQMYEJ1A"] = lambda KMID: self._raw_side_balance(self._level1(KMID), "TZYE", "借")
        f["DFQMYEJ1A"] = lambda KMID: self._raw_side_balance(self._level1(KMID), "TZYE", "贷")

        # —— 调整 / 重分类数直读 ——
        f["TZJ"] = lambda KMID: self._raw_sum(KMID, "TZJ")
        f["TZD"] = lambda KMID: self._raw_sum(KMID, "TZD")
        f["TZJJ1"] = lambda KMID: self._raw_sum(self._level1(KMID), "TZJ")
        f["TZDJ1"] = lambda KMID: self._raw_sum(self._level1(KMID), "TZD")
        f["QCTZJ"] = lambda KMID, KJQ=-1: self._raw_sum(KMID, "QCTZJ")
        f["QCTZD"] = lambda KMID, KJQ=-1: self._raw_sum(KMID, "QCTZD")
        f["QCTZJJ1"] = lambda KMID: self._raw_sum(self._level1(KMID), "QCTZJ")
        f["QCTZDJ1"] = lambda KMID: self._raw_sum(self._level1(KMID), "QCTZD")
        f["CFLJ"] = lambda KMID: self._raw_sum(KMID, "CFLJ")
        f["CFLD"] = lambda KMID: self._raw_sum(KMID, "CFLD")
        f["CFLJJ1"] = lambda KMID: self._raw_sum(self._level1(KMID), "CFLJ")
        f["CFLDJ1"] = lambda KMID: self._raw_sum(self._level1(KMID), "CFLD")
        f["QCCFLJ"] = lambda KMID: self._raw_sum(KMID, "QCCFLJ")
        f["QCCFLD"] = lambda KMID: self._raw_sum(KMID, "QCCFLD")
        f["QCCFLJJ1"] = lambda KMID: self._raw_sum(self._level1(KMID), "QCCFLJ")
        f["QCCFLDJ1"] = lambda KMID: self._raw_sum(self._level1(KMID), "QCCFLD")

        # —— 报表族（不审 QC/QM；*A 审定列；调整/重分类列）——
        # 第二参数为**报表编号**（1=资产负债表 / 2=利润表 / 3=现金流量表），省略则自动
        f["BBQC"] = lambda item, report=-1: self._bbq(
            "BBQC", item, "QCAdjusted" if self.use_adjusted else "QC", report
        )
        f["BBQM"] = lambda item, report=-1: self._bbq(
            "BBQM", item, "QMAdjusted" if self.use_adjusted else "QM", report
        )
        f["BBQCA"] = lambda item, report=-1: self._bbq("BBQCA", item, "QCAdjusted", report)
        f["BBQMA"] = lambda item, report=-1: self._bbq("BBQMA", item, "QMAdjusted", report)
        f["BBTZJF"] = lambda item, iType=-1: self._tb_value(item, "AdjustJF", iType)
        f["BBTZDF"] = lambda item, iType=-1: self._tb_value(item, "AdjustDF", iType)
        f["BBTZQCJF"] = lambda item, iType=-1: self._tb_value(item, "AdjustQCJF", iType)
        f["BBTZQCDF"] = lambda item, iType=-1: self._tb_value(item, "AdjustQCDF", iType)
        f["BBCFLTZJF"] = lambda item, iType=-1: self._tb_value(item, "CFLAdjustJF", iType)
        f["BBCFLTZDF"] = lambda item, iType=-1: self._tb_value(item, "CFLAdjustDF", iType)
        f["BBCFLTZQCJF"] = lambda item, iType=-1: self._tb_value(item, "CFLAdjustQCJF", iType)
        f["BBCFLTZQCDF"] = lambda item, iType=-1: self._tb_value(item, "CFLAdjustQCDF", iType)

        # —— 基本信息 ——
        f["BWBID"] = lambda: self.view.base_currency

        # —— 底稿取数族（仅在注入 workpaper_view 时实现；否则由 build() 补为显式未支持）——
        if self.workpaper_view is not None:
            f["MXBData"] = lambda item, region="", row="": self._mxb_data(item, region, row)
            f["MXBDataText"] = lambda item, region="", row="": self._mxb_data_text(item, region, row)

        # —— 基本信息 / 系统字段族（F-03；来自 cEvalDG.GetFormulaValByPar）——
        # 注：MXBDATATEXT 是 eCPA 内部判别用的大写形式，语义等同 MXBDataText，
        # 但注册不受 workpaper_view 影响：未注入时由 _mxb_data_text 抛显式未支持。
        f["DWMC"] = self._unit_name
        f["DWJC"] = lambda: (self._unit_name() or "")[:8]
        f["BWBNAME"] = self._currency_name
        f["DQKJQ"] = self._current_period_text
        f["DQKJND"] = self._current_year
        f["BBQJ"] = self._report_period_text
        f["BBRQ"] = self._report_date_text
        f["DATE"] = lambda: datetime.now().date().isoformat()
        f["ZCYHM"] = self._registered_user
        f["JBXX"] = self._basic_info
        f["MXBDATATEXT"] = lambda item, region="", row="": self._mxb_data_text(item, region, row)
        f["JFFSJ1_SQ"] = lambda KMID, KJQ=99: self._occurrence_sq("JF", KMID, KJQ)
        f["DFFSJ1_SQ"] = lambda KMID, KJQ=99: self._occurrence_sq("DF", KMID, KJQ)

        # 利润结转发生额族（口径待样本验证，见 _profit_carry_occurrence）
        for _name in ("LRJZFS", "LRJZFSJ1", "LRJZFS_SQ", "LRJZFSJ1_SQ",
                      "LRJZFS_SQ_UNADJ", "LRJZFSJ1_SQ_UNADJ",
                      "LRJZFSA", "LRJZFSJ1A"):
            f[_name] = self._profit_carry_occurrence(_name)

        return f

    def build(self) -> dict[str, Callable[..., Any]]:
        """返回可注入 :class:`EvalEnv` 的函数注册表；注册表内未实现者补为显式未支持。"""
        funcs = self._core_functions()
        for name, item in self._registry.items():
            funcs.setdefault(name, self._unsupported(name, item.get("description", "")))
        return funcs


def register_all(
    view: LedgerView,
    ledger: Any = None,
    *,
    use_adjusted: bool = False,
    current_period: int = 12,
    registry_path: str | Path | None = None,
    workpaper_view: Any = None,
    system: Optional[str] = None,
) -> dict[str, Callable[..., Any]]:
    """把 :class:`LedgerView` 绑定进函数闭包，返回 ``{函数名: callable}`` 注册表。

    - ``ledger``：可选 :class:`LedgerData`，供报表族（``BBQC``/``BBQM``）读取
      ``trial_balance``；省略或该表为空时，按 ``system`` 用报表引擎回退。
    - ``use_adjusted``：``BBQC``/``BBQM`` 是否改用审定期初/期末列（QCAdjusted/QMAdjusted）。
    - ``current_period``：``QMYE``/``QMJFYE`` 等"期末"函数的当前期间（默认 12）。
    - ``workpaper_view``：可选 :class:`~workbench.engine.workpaper.WorkpaperView`；传入后
      ``MXBData``/``MXBDataText`` 可用（底稿区域取数），省略时二者保持"显式未支持"。
    - ``system``：会计制度名；无 TrialBalance 时报表族按该制度出表取值（None=自动识别）。
    """
    library = FunctionLibrary(
        view,
        ledger,
        use_adjusted=use_adjusted,
        current_period=current_period,
        registry_path=registry_path,
        workpaper_view=workpaper_view,
        system=system,
    )
    return library.build()
