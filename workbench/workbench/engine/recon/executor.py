# -*- coding: utf-8 -*-
"""勾稽规则执行器（Task 6.1 / spec R3）。

职责
----
以**声明式规则包**（``workbench/rules/recon_rules.json``，136 条：eCPA CheckFormula 114 +
白皮书附录 A.3 22 条）驱动勾稽校验，产出结构化 :class:`Finding`。执行策略分三级，
全部由规则包驱动（**不硬编码 136 条规则**）：

1. **表达式求值级**：把规则 ``expression`` 规范化为可被
   :func:`workbench.engine.dsl.parser.parse_and_eval` 求值的表达式，注入
   ``functions.register_all(view)`` 的函数表（另补 ``ROUND``/``ABS``）。规范化规则：
   单 ``=`` 比较改写为 ``==``；函数实参中**裸中文名**（如 ``BBQCA(货币资金)``）自动加引号。
   求值成功即得 ``expected``/``actual``/``diff``。
2. **程序化检查级**：对无法解析的中文自然语言规则（如 ``ROUND(资产合计-负债合计-权益合计,2)=0``
   含裸标识符、``SUM(借方调整)-SUM(贷方调整)`` 等），以 ``rule_id`` 注册内置 Python 检查
   （本模块 :data:`PROGRAM_HANDLERS`），保留规则包的 ``rule_id``/``severity``/``on_fail``。
3. **不适用级**：数据源在本项目模型内不存在的规则（如 ``MXBData`` 附注取数，注/底稿明细），
   **不删规则**，标记 ``applicable=False`` / ``status="not_applicable"`` 并在报告中列出缺什么数据
   （保真优先）。不适用**既不计通过也不计失败**。

此外，执行器实现 **五层勾稽原生检查**（spec R3 方法论：L1 底稿审定数↔试算表、权益三口径、
审定列平衡、L4 函证链），直接复现 ``reconciliation.json`` 的 12 处显性差异，交由归因器定性。

公开契约（Task 7 LangGraph 节点按此调用）::

    ReconEngine.from_ledger(ledger, view=None)
    engine.run_all(levels=None) -> ReconResult
    engine.run_rule(rule_id) -> Finding
"""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

from workbench.engine.dsl.functions import DataSourceUnavailable, register_all
from workbench.engine.dsl.parser import (
    BinaryOp,
    Comparison,
    EvalEnv,
    FuncCall,
    Identifier,
    Number,
    StringLit,
    UnaryOp,
    evaluate,
    parse,
)
from workbench.engine.ledger import LedgerView
from workbench.engine.recon.coverage import summarize_coverage
from workbench.engine.recon.derived_tb import derive_trial_balance
from workbench.engine.recon.freshness import RULE_ID as FRESHNESS_RULE_ID
from workbench.engine.recon.freshness import check_ledger_freshness
from workbench.engine.recon.reclass import RULE_ID as RECLASS_RULE_ID
from workbench.engine.recon.reclass import direction_reclass_finding
from workbench.engine.workpaper import WorkpaperView

__all__ = [
    "Finding",
    "ReconResult",
    "ReconEngine",
    "load_recon_rules",
    "RULES_PATH",
]

# 规则包默认位置：workbench/rules/recon_rules.json
RULES_PATH = Path(__file__).resolve().parents[2] / "rules" / "recon_rules.json"

# 别名包（规则资产，批次 1 产出）：旧准则科目/报表项目名 -> 项目实际名
ITEM_ALIAS_PATH = Path(__file__).resolve().parents[2] / "rules" / "item_alias.json"

# 报表编号 -> TrialBalance.TypeID（1=资产负债表 / 2=利润表 / 3=现金流量表）
BBQ_REPORT_TYPEID = {1: 1, 2: 2, 3: 3}


def _load_account_alias() -> dict[str, str]:
    """加载 ``item_alias.json`` 的 ``account_alias``（旧准则科目/报表项目名 → 实际名）。

    文件缺失/损坏时返回空表（按原样匹配），不把别名写死进代码。
    """
    try:
        payload = json.loads(ITEM_ALIAS_PATH.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001 - 缺失/损坏统一降级
        return {}
    alias = payload.get("account_alias") or {}
    return {str(k).strip(): str(v).strip() for k, v in alias.items() if str(k).strip() and str(v).strip()}


_ACCOUNT_ALIAS = _load_account_alias()

# 数值比较容差（半厘），用于浮点勾稽判等
TOL = 0.005

# 「报表↔附注」规则族（批次 3）比较容差（与 WorkpaperView 交叉校验一致）
NOTE_TOL = 0.01

# 报表侧 BBQ* 函数名 → TrialBalance 取数列（审定/未审口径精确对应，不得混用）
BBQ_FUNC_COLUMN = {
    "BBQC": "QC",            # 未审期初
    "BBQM": "QM",            # 未审期末
    "BBQCA": "QCAdjusted",   # 审定（调整后）期初
    "BBQMA": "QMAdjusted",   # 审定（调整后）期末
}

# 底稿命名区域别名（华泰两套命名：资产负债类用"期末/期初"，损益类用"本期/上期"）
CUR_UNAUDITED = ("期末未审数", "本期未审数")
CUR_AUDITED = ("期末审定数", "本期审定数", "期末余额")
PRIOR_AUDITED = ("上期末审定数", "上期审定数")

# 权益类明细报表项目（用于权益三口径重算）
EQUITY_ITEMS = ("实收资本（或股本）", "资本公积", "盈余公积", "未分配利润")

# 五层勾稽原生检查的来源与规则号前缀
NATIVE_SOURCE_L1 = "五层勾稽(L1 底稿↔报表)"
NATIVE_SOURCE_EQ = "五层勾稽(L1 合计口径)"
NATIVE_SOURCE_BAL = "五层勾稽(L3 审定列平衡)"
NATIVE_SOURCE_FZ = "五层勾稽(L4 函证链)"


def _norm_code(value: Any) -> str:
    """科目号/项目名归一化：去空白与数值型小数尾。"""
    if value is None:
        return ""
    text = str(value).strip()
    return text[:-2] if text.endswith(".0") else text


# 规则包 level 词表 -> Finding 统一层级（白皮书"程序校验"归一为"程序"）
LEVEL_ALIASES = {"表内": "表内", "表间": "表间", "程序": "程序", "程序校验": "程序"}


def normalize_level(value: Any) -> str:
    """把规则包 level 归一为 表内/表间/程序。"""
    text = str(value or "").strip()
    return LEVEL_ALIASES.get(text, text)


def _to_float(value: Any) -> Optional[float]:
    """把底稿命名区域里的字符串金额（可能含千分位/空串）解析为 float。"""
    if value is None:
        return None
    text = str(value).strip().replace(",", "")
    if text == "":
        return None
    try:
        return float(text)
    except ValueError:
        return None


# ---------------------------------------------------------------------------
# 规则包加载
# ---------------------------------------------------------------------------
def select_effective_rules(items: list[dict]) -> list[dict]:
    """按 ``enabled/version`` 选出生效规则，保持规则包原始顺序。

    - ``enabled=False`` 的规则不进入执行（规则治理的启停语义）；
    - 同一 ``rule_id`` 只保留版本号最高的一条，避免旧版本重复执行。
    """
    effective: dict[str, dict] = {}
    for item in items:
        if not isinstance(item, dict) or not bool(item.get("enabled", True)):
            continue
        rule_id = str(item.get("rule_id") or "").strip()
        if not rule_id:
            continue
        try:
            version = int(item.get("version", 1) or 1)
        except (TypeError, ValueError):
            version = 1
        current = effective.get(rule_id)
        if current is None or version > int(current.get("version", 1) or 1):
            effective[rule_id] = item
    return [item for item in items if item is effective.get(str(item.get("rule_id") or "").strip())]


def load_recon_rules(path: str | Path | None = None) -> list[dict]:
    """加载勾稽规则包，返回**生效**规则项列表（保持 JSON 顺序）。"""
    rules_path = Path(path) if path is not None else RULES_PATH
    payload = json.loads(rules_path.read_text(encoding="utf-8"))
    return select_effective_rules(list(payload.get("items", [])))


# ---------------------------------------------------------------------------
# 结果模型
# ---------------------------------------------------------------------------
@dataclass
class Finding:
    """单条勾稽规则/原生检查的结论。

    ``status`` / ``note`` / ``context`` 为向后兼容的**可选扩展字段**：契约字段
    （``rule_id``…``expressions``）的语义与类型保持不变；扩展字段用于承载
    "已执行 / 程序化 / 不适用" 状态、原因与归因上下文（供 :class:`Attributor` 使用）。

    ``applicable=False`` 表示**无法求值 / 数据源缺失**（如缺 TrialBalance、缺底稿区域）。
    此类结论 ``passed`` 恒为 False，且**不计入通过、不计入失败**——必须与"真的通过"区分，
    否则未执行规则会被当成通过（第三方复核：136 条规则中 124 条未执行却计入通过）。
    """

    rule_id: str
    name: str
    level: str  # 表内 / 表间 / 程序
    severity: str  # stop / warn / info
    passed: bool
    expected: Any = None
    actual: Any = None
    diff: Optional[float] = None
    on_fail: str = ""
    source: str = ""
    expressions: list[str] = field(default_factory=list)
    status: str = "executed"  # executed / program / native / skipped / not_applicable
    note: str = ""
    context: dict = field(default_factory=dict)
    applicable: bool = True
    # 覆盖统计用扩展字段（追加于既有字段之后，旧位置参数构造不受影响）
    skip_reason_code: str = ""
    missing_inputs: list[str] = field(default_factory=list)
    evidence_refs: list[str] = field(default_factory=list)
    # 审计语义扩展字段（追加于既有字段之后，旧位置参数构造不受影响）
    assertions: list[str] = field(default_factory=list)
    statement: str = ""
    item: str = ""
    accounts: list[str] = field(default_factory=list)
    rule_version: int = 0
    remediation: str = ""
    status_history: list[dict] = field(default_factory=list)


@dataclass
class ReconResult:
    """全量勾稽结果容器（五态计数）。"""

    findings: list[Finding]
    passed: int
    failed: int
    blocked: int  # stop 级失败数（仅 applicable 且未通过）
    run_at: str
    ledger_source: str
    executed: int = 0  # 已执行（status=executed/program/native）的条数
    skipped: int = 0  # status="skipped" 的条数（属不适用的一种）
    not_applicable: int = 0  # applicable=False 的总条数
    suspect_vacuous_pass: int = 0  # 两侧均为 0 的可疑"假通过"条数
    tb_provenance: str = "unavailable"  # ledger / derived / unavailable
    error: int = 0  # status="error" 的条数（规则执行抛异常）
    coverage: dict = field(default_factory=dict)  # summarize_coverage(findings)
    release_allowed: bool = True  # coverage 放行且无 error

    def by_severity(self, sev: str) -> list[Finding]:
        """按严重程度过滤 findings。"""
        return [f for f in self.findings if f.severity == sev]

    def to_dict(self) -> dict:
        """转为可序列化字典。"""
        return {
            "findings": [asdict(f) for f in self.findings],
            "passed": self.passed,
            "failed": self.failed,
            "blocked": self.blocked,
            "executed": self.executed,
            "skipped": self.skipped,
            "not_applicable": self.not_applicable,
            "suspect_vacuous_pass": self.suspect_vacuous_pass,
            "tb_provenance": self.tb_provenance,
            "error": self.error,
            "coverage": self.coverage,
            "release_allowed": self.release_allowed,
            "run_at": self.run_at,
            "ledger_source": self.ledger_source,
        }


# ---------------------------------------------------------------------------
# 表达式规范化
# ---------------------------------------------------------------------------
_QUOTED_RE = re.compile(r'^".*"$')
_NUMBER_RE = re.compile(r"^-?\d+(?:\.\d+)?$")
#: 「名称型」实参：不含空白/引号/比较与算术运算符/半角括号/逗号/分号/``#`` 等。
#: **允许中文与全角括号**——现场规则里 ``BBQM(实收资本（或股本）)`` 这类裸项目名，
#: 旧判据 ``[^\W\d]\w*`` 因全角括号不是 ``\w`` 而**不加引号**，导致 DSL 解析失败。
_NAMELIKE_RE = re.compile(r"^[^\s'\"=<>!+\-*/()%&|,;:#@\[\]{}]+$")


def _is_name_token(token: str) -> bool:
    """判断括号内的实参是否为「待补引号的裸名称」（已带引号/数字 → 否）。"""
    if not token:
        return False
    if _QUOTED_RE.match(token) or _NUMBER_RE.match(token):
        return False
    return bool(_NAMELIKE_RE.match(token))


_INNER_PARENS_RE = re.compile(r"\(([^()]*)\)")


def prepare_expression(expr: str) -> str:
    """把规则表达式规范化为 DSL parser 可解析的形态。

    - 去除前导 ``=``（eCPA 单元格公式习惯）
    - 单 ``=`` 比较（前后非 ``<>=!``）改写为 ``==``
    - 最内层括号内**裸标识符**（``BBQCA(货币资金)`` 这类）自动加引号为字符串实参
      （判据见 :func:`_is_name_token`，**允许全角括号**等非 ``\\w`` 字符）
    - **字符串字面量整段跳过**：底稿名里可能带半角括号（``MXBData("制造费用明细表(格式2)",…)``），
      若当成函数括号处理会破坏字符串 → 解析报「期望 ')'」
    """
    text = str(expr).strip()
    if text.startswith("="):
        text = text[1:]
    # 单等号 -> 双等号（避开 == / != / >= / <=）
    text = re.sub(r"(?<![<>=!])=(?!=)", "==", text)

    def _quote_inner(match: re.Match) -> str:
        inner = match.group(1)
        parts: list[str] = []
        for raw in inner.split(","):
            token = raw.strip()
            if _is_name_token(token):
                parts.append('"' + token + '"')
            else:
                parts.append(raw)
        return "(" + ",".join(parts) + ")"

    out: list[str] = []
    i, n = 0, len(text)
    while i < n:
        ch = text[i]
        if ch == '"':  # 字符串字面量：整段复制，内部括号不做处理
            j = i + 1
            while j < n and text[j] != '"':
                j += 2 if text[j] == "\\" else 1
            out.append(text[i:min(j + 1, n)])
            i = j + 1
            continue
        match = _INNER_PARENS_RE.match(text, i)
        if match:
            out.append(_quote_inner(match))
            i = match.end()
            continue
        out.append(ch)
        i += 1
    return "".join(out)


# ---------------------------------------------------------------------------
# 试算表来源（账套自带 / 派生）
# ---------------------------------------------------------------------------
#: 判定"试算表是否有金额"的列（任一列出现非零即视为账套自带有效数据）
_TB_AMOUNT_COLUMNS = ("QC", "QM", "QCAdjusted", "QMAdjusted")


def _tb_has_amounts(table: Any) -> bool:
    """试算表是否存在**非零金额**（空骨架/全 0 视为不可用）。"""
    if table is None or len(table) == 0:
        return False
    for column in _TB_AMOUNT_COLUMNS:
        if column not in getattr(table, "columns", []):
            continue
        for raw in table[column]:
            value = _to_float(raw)
            if value is not None and abs(value) >= TOL:
                return True
    return False


class _TrialBalanceSource:
    """把派生试算表注入取数函数库的轻量代理（其余属性透传原账套）。

    取数函数库（``register_all``）只从账套读 ``trial_balance``，其余属性（``extras`` 等）
    仍需原账套；故用代理覆盖 ``trial_balance`` 而不改动 ``ledger`` 本身。
    """

    def __init__(self, ledger: Any, trial_balance: Any) -> None:
        self._ledger = ledger
        self.trial_balance = trial_balance

    def __getattr__(self, name: str) -> Any:
        return getattr(self._ledger, name)


# ---------------------------------------------------------------------------
# 执行器
# ---------------------------------------------------------------------------
class ReconEngine:
    """勾稽规则执行器（持有 ledger、LedgerView、函数表与规则包）。"""

    def __init__(
        self,
        ledger: Any,
        view: LedgerView,
        rules: list[dict],
        *,
        ledger_source: str = "",
        registry_path: str | Path | None = None,
    ) -> None:
        self.ledger = ledger
        self.view = view
        self.rules = rules
        self.ledger_source = ledger_source or getattr(ledger, "source", "") or getattr(view, "source", "")
        # 试算表来源：账套自带有效数据 -> ledger；缺失/空骨架 -> 由科目余额派生
        self.trial_balance, self.tb_provenance = self._resolve_trial_balance(ledger)
        # 注入 eCPA 取数函数表（101 个），另补通用数学函数
        functions_ledger = (
            _TrialBalanceSource(ledger, self.trial_balance)
            if self.tb_provenance == "derived"
            else ledger
        )
        self.functions = register_all(view, functions_ledger)
        self.functions.setdefault("ROUND", lambda x, n=0: round(x, int(n)))
        self.functions.setdefault("ABS", abs)
        self._env = EvalEnv(functions=self.functions)
        # 底稿命名区域缓存：wid -> {region: raw_value}
        self._wp_regions = self._build_wp_regions()
        # 底稿取数视图（批次 3，惰性构建）
        self._workpaper: Optional[WorkpaperView] = None

    # ------------------------------------------------------------------
    # 构建
    # ------------------------------------------------------------------
    @classmethod
    def from_ledger(
        cls,
        ledger: Any,
        view: LedgerView | None = None,
        *,
        rules_path: str | Path | None = None,
    ) -> "ReconEngine":
        """从 :class:`LedgerData` 构建执行器（视图缺省自动建立）。"""
        if view is None:
            view = LedgerView.from_ledger(ledger)
        return cls(ledger, view, load_recon_rules(rules_path))

    @staticmethod
    def _resolve_trial_balance(ledger: Any) -> tuple[Any, str]:
        """决定试算表来源，返回 ``(试算表, provenance)``。

        - 账套自带 ``trial_balance`` 存在且**不全为 0** → 用它，``provenance="ledger"``；
        - 缺失或为空骨架（金额全 0）→ 调 :func:`derive_trial_balance` 由科目余额派生，
          成功则 ``provenance="derived"``；
        - 派生也失败 → 保持空表，``provenance="unavailable"``（规则据此走 ``not_applicable``）。
        """
        table = getattr(ledger, "trial_balance", None)
        if _tb_has_amounts(table):
            return table, "ledger"
        derived = derive_trial_balance(ledger)
        if derived is not None and len(derived) > 0:
            return derived, "derived"
        return derived, "unavailable"

    def _build_wp_regions(self) -> dict[int, dict[str, Any]]:
        """底稿命名区域：``{WorkPaperID: {RegionName: vData}}``。"""
        out: dict[int, dict[str, Any]] = {}
        table = getattr(self.ledger, "workpaper_data_names", None)
        if table is None or len(table) == 0:
            return out
        for _, row in table.iterrows():
            try:
                wid = int(row.get("WorkPaperID"))
            except (TypeError, ValueError):
                continue
            out.setdefault(wid, {})[str(row.get("RegionName") or "")] = row.get("vData")
        return out

    @property
    def workpaper_view(self) -> WorkpaperView:
        """底稿取数视图（批次 3 惰性构建，复用批次 2 的 :class:`WorkpaperView`）。

        仅「报表↔附注」通用 handler 需要时按需构建，不改变 :meth:`from_ledger` 既有签名，
        也**不注入** :func:`register_all`（避免表达式求值级被 MXBData 接管而丢失 provenance）。
        """
        if self._workpaper is None:
            self._workpaper = WorkpaperView.from_ledger(self.ledger)
        return self._workpaper

    # ------------------------------------------------------------------
    # 项目 / 报表取数辅助
    # ------------------------------------------------------------------
    def _tb(self, item: str, column: str) -> Optional[float]:
        """按报表项目名读 TrialBalance 指定列（返回首个 RowNum 行）。"""
        table = self.trial_balance
        if table is None or len(table) == 0 or "ReportItemName" not in table.columns:
            return None
        subset = table[table["ReportItemName"].astype(str).str.strip() == str(item).strip()]
        if len(subset) == 0:
            return None
        if "RowNum" in subset.columns:
            subset = subset.sort_values("RowNum")
        if column not in subset.columns:
            return None
        return _to_float(subset.iloc[0][column])

    def _regions(self, wid: int) -> dict[str, Any]:
        return self._wp_regions.get(wid, {})

    def _region_first(self, wid: int, names: tuple[str, ...]) -> Optional[float]:
        regs = self._regions(wid)
        for name in names:
            if name in regs:
                value = _to_float(regs[name])
                if value is not None:
                    return value
        return None

    def _wp_primary_by_item(self) -> dict[str, int]:
        """按审计项目分组去重：优先"审定表"，其次最小 ID（避免明细表口径干扰）。"""
        table = getattr(self.ledger, "workpapers", None)
        if table is None or len(table) == 0 or "AuditItem" not in table.columns:
            return {}
        groups: dict[str, list[tuple[int, str]]] = {}
        for _, row in table.iterrows():
            item = str(row.get("AuditItem") or "").strip()
            if not item:
                continue
            try:
                sid = int(row.get("ID"))
            except (TypeError, ValueError):
                continue
            groups.setdefault(item, []).append((sid, str(row.get("sName") or "")))
        primary: dict[str, int] = {}
        for item, lst in groups.items():
            audited = [x for x in lst if "审定表" in x[1]]
            pool = sorted(audited or lst)
            primary[item] = pool[0][0]
        return primary

    def _wp_name(self, wid: int) -> str:
        """WorkPaperID -> 底稿名 sName。"""
        table = getattr(self.ledger, "workpapers", None)
        if table is None or len(table) == 0:
            return ""
        for _, row in table.iterrows():
            try:
                if int(row.get("ID")) == int(wid):
                    return str(row.get("sName") or "")
            except (TypeError, ValueError):
                continue
        return ""

    def _prior_region_fallback(self, item: Any, region: Any, prov: dict) -> tuple[Optional[float], Optional[dict]]:
        """上年/上期审定数区域回退：覆盖 :class:`WorkpaperView` 只按"明细表"定位的局限。

        ``WorkpaperView.resolve_workpaper`` 仅返回"明细表"（tier 1/2），而上期/上年审定数
        记录于"审定表"（如 WP1409 营业收入审定表 的 ``上期审定数``）。故当区域**归一后**
        属于 :data:`PRIOR_AUDITED` 且底稿侧首次未命中时，回退到项目主审定表
        （``_wp_primary_by_item``）取该区域值。命中返回 ``(值, provenance)``，否则 ``(None, None)``。
        """
        resolved_region = str(prov.get("region_resolved") or region or "").strip()
        if resolved_region not in PRIOR_AUDITED:
            return None, None
        resolved_item = str(prov.get("item_resolved") or self._resolve_report_item(item))
        wid = self._wp_primary_by_item().get(resolved_item)
        if wid is None:
            return None, None
        value = self._region_first(wid, PRIOR_AUDITED)
        if value is None:
            return None, None
        hit_region = next((reg for reg in PRIOR_AUDITED if _to_float(self._regions(wid).get(reg)) is not None), "")
        fb_prov = dict(prov)
        fb_prov.update({
            "wpid": wid, "wpname": self._wp_name(wid), "key": hit_region or resolved_region,
            "via": "audit-table-prior", "found": True, "value": value, "suspect": False,
            "note": f"上年语义回退：取审定表 {self._wp_name(wid)}(ID {wid}) 区域 '{hit_region or resolved_region}'={value}",
        })
        return value, fb_prov

    # ------------------------------------------------------------------
    # 规则执行
    # ------------------------------------------------------------------
    def run_all(self, levels: list[str] | None = None) -> ReconResult:
        """执行全部规则 + 五层勾稽原生检查，返回 :class:`ReconResult`（五态计数）。

        五态：``executed``（已执行）/ ``passed``（适用且通过）/ ``failed``（适用且未通过）/
        ``skipped``（语法无法求值）/ ``not_applicable``（``applicable=False`` 总数）。
        **不适用既不计通过也不计失败**；``blocked`` 只统计适用且失败的 stop 级。
        """
        findings: list[Finding] = [self._safe_execute_rule(rule) for rule in self.rules]
        findings.extend(self._native_findings())
        if levels:
            allowed = set(levels)
            findings = [f for f in findings if f.level in allowed]
        executed = sum(1 for f in findings if f.applicable)
        passed = sum(1 for f in findings if f.applicable and f.passed)
        failed = sum(1 for f in findings if f.applicable and not f.passed)
        skipped = sum(1 for f in findings if f.status == "skipped")
        not_applicable = sum(1 for f in findings if not f.applicable)
        blocked = sum(
            1 for f in findings if f.applicable and (not f.passed) and f.severity == "stop"
        )
        suspect = sum(1 for f in findings if f.context.get("suspect_vacuous_pass"))
        error = sum(1 for f in findings if f.status == "error")
        coverage = summarize_coverage(findings)
        release_allowed = bool(coverage["release_allowed"]) and error == 0
        return ReconResult(
            findings=findings,
            passed=passed,
            failed=failed,
            blocked=blocked,
            run_at=datetime.now().isoformat(timespec="seconds"),
            ledger_source=self.ledger_source,
            executed=executed,
            skipped=skipped,
            not_applicable=not_applicable,
            suspect_vacuous_pass=suspect,
            tb_provenance=self.tb_provenance,
            error=error,
            coverage=coverage,
            release_allowed=release_allowed,
        )

    def run_rule(self, rule_id: str) -> Optional[Finding]:
        """按 rule_id 执行单条规则（规则包内；单条异常不向外抛出）。"""
        for rule in self.rules:
            if rule.get("rule_id") == rule_id:
                return self._safe_execute_rule(rule)
        return None

    def _safe_execute_rule(self, rule: dict) -> Finding:
        """执行单条规则并隔离异常：返回 ``status="error"`` 的 Finding，不中断全量勾稽。"""
        try:
            return self._execute_rule(rule)
        except Exception as exc:  # noqa: BLE001 - 单条规则异常必须隔离
            detail = f"{type(exc).__name__}: {exc}"
            return self._build_finding(
                rule,
                passed=False,
                expected=None,
                actual="error",
                diff=None,
                expressions=[str(rule.get("expression", ""))] if rule.get("expression") else [],
                status="error",
                note=detail,
                context={"error": detail, "reason": "rule-execution-error"},
                applicable=False,
                skip_reason_code="RULE_EXECUTION_ERROR",
            )

    def _execute_rule(self, rule: dict) -> Finding:
        """三级执行：表达式求值 -> 程序化检查 -> 跳过。"""
        # 1) 表达式求值级
        result = self._tier_expression(rule)
        if result is not None:
            return self._build_finding(rule, **result)
        # 2) 程序化检查级（按 rule_id 注册）
        handler = PROGRAM_HANDLERS.get(str(rule.get("rule_id")))
        if handler is not None:
            result = handler(self, rule)
            if result is not None:
                result.setdefault("status", "program")
                return self._build_finding(rule, **result)
        # 2b) 规则族程序化检查级（按公式形态匹配，非 rule_id 硬编码）
        for family in PROGRAM_FAMILIES:
            result = family(self, rule)
            if result is not None:
                return self._build_finding(rule, **result)
        # 3) 不适用级（保真：不删规则，标注缺什么数据；不计入通过/失败）
        error = str(rule.get("_expr_error") or "").strip()
        note = "无法求值且无程序化实现（缺少可求值数据源，或规则为中文自然语言/非算术形态）"
        required_input = "TrialBalance/WorkPaper"
        if error:
            note += f"；求值异常：{error}"
            # DataSourceUnavailable 的消息形如「数据源 <名字> 不可用（…）」→ 精确到缺什么
            match = re.search(r"数据源\s+(.+?)\s+不可用", error)
            if match:
                required_input = match.group(1).strip()
        skip_reason_code = (
            "DATA_SOURCE_UNAVAILABLE"
            if error.startswith("数据源 ") or any(key in note for key in ("数据源", "缺少", "不可用"))
            else "NO_IMPLEMENTATION"
        )
        return self._build_finding(
            rule,
            passed=False,
            applicable=False,
            expected=None,
            actual="not_applicable",
            diff=None,
            expressions=[str(rule.get("expression", ""))],
            status="not_applicable",
            note=note,
            context={"required_input": required_input, "reason": error or "unresolved-rule"},
            skip_reason_code=skip_reason_code,
            missing_inputs=[required_input],
        )

    def _tier_expression(self, rule: dict) -> Optional[dict]:
        """尝试表达式求值；成功返回结果 dict，失败返回 None。

        **假通过自检**：比较两侧均为 0（``abs(left)<=0.005 and abs(right)<=0.005``）
        且表达式含取数函数调用时，在 ``context`` 标记 ``suspect_vacuous_pass=True``——
        这类 "0 = 0" 往往不是真的平衡，而是数据源取不到值。
        """
        expr = str(rule.get("expression", "")).strip()
        if not expr:
            return None
        try:
            prepared = prepare_expression(expr)
            node = parse(prepared)
            if isinstance(node, Comparison) and node.op == "==":
                left = evaluate(node.left, self._env)
                right = evaluate(node.right, self._env)
                diff = None
                context: dict[str, Any] = {}
                if isinstance(left, (int, float)) and isinstance(right, (int, float)) and not isinstance(left, bool):
                    diff = float(left) - float(right)
                    passed = abs(diff) < TOL
                    if (
                        abs(float(left)) <= TOL
                        and abs(float(right)) <= TOL
                        and self._contains_call(node)
                    ):
                        context["suspect_vacuous_pass"] = True
                else:
                    passed = left == right
                return {
                    "passed": passed,
                    "expected": right,
                    "actual": left,
                    "diff": diff,
                    "expressions": [expr, prepared],
                    "status": "executed",
                    "context": context,
                }
            value = evaluate(node, self._env)
            return {
                "passed": bool(value),
                "expected": True,
                "actual": value,
                "diff": None,
                "expressions": [expr, prepared],
                "status": "executed",
            }
        except Exception as exc:  # noqa: BLE001 - 解析/求值失败统一降级
            rule["_expr_error"] = f"{type(exc).__name__}: {exc}"
            return None

    @staticmethod
    def _contains_call(node: Any) -> bool:
        """AST 中是否含函数调用（取数函数），用于"0 = 0"假通过自检。"""
        stack: list[Any] = [node]
        while stack:
            cur = stack.pop()
            if isinstance(cur, FuncCall):
                return True
            if isinstance(cur, (BinaryOp, Comparison)):
                stack.extend([cur.left, cur.right])
            elif isinstance(cur, UnaryOp):
                stack.append(cur.operand)
        return False

    def _build_finding(self, rule: dict, *, passed: bool, expected: Any, actual: Any,
                       diff: Optional[float], expressions: list[str],
                       status: str = "executed", note: str = "",
                       context: Optional[dict] = None,
                       applicable: bool = True,
                       skip_reason_code: str = "",
                       missing_inputs: list[str] | None = None,
                       rule_version: int = 0) -> Finding:
        context_dict = dict(context or {})
        resolved_missing = [
            str(value).strip() for value in (missing_inputs or []) if str(value).strip()
        ]
        if not applicable:
            # 不适用项不得留空原因：优先取 handler 声明的 required_input
            if not resolved_missing:
                required = str(context_dict.get("required_input") or "").strip()
                if required:
                    resolved_missing = [required]
            if not skip_reason_code:
                detail = " ".join(
                    str(part or "")
                    for part in (note, context_dict.get("error"), context_dict.get("reason"))
                )
                skip_reason_code = (
                    "DATA_SOURCE_UNAVAILABLE"
                    if any(key in detail for key in ("数据源", "缺少", "不可用"))
                    else "NO_IMPLEMENTATION"
                )
        resolved_version = int(
            rule_version or rule.get("version", 1) or 1
        )
        return Finding(
            rule_id=str(rule.get("rule_id", "")),
            name=str(rule.get("name", "")),
            level=normalize_level(rule.get("level", "")),
            severity=str(rule.get("severity", "info")),
            passed=passed,
            expected=expected,
            actual=actual,
            diff=diff,
            on_fail=str(rule.get("on_fail", "")),
            source=str(rule.get("source", "")),
            expressions=list(expressions),
            status=status,
            note=note,
            context=context_dict,
            applicable=applicable,
            skip_reason_code=skip_reason_code,
            missing_inputs=resolved_missing,
            rule_version=resolved_version,
        )

    # ------------------------------------------------------------------
    # 程序化检查（rule_id -> 内置检查）
    # ------------------------------------------------------------------
    def _qc01_balance(self, rule: dict) -> dict:
        """WP-A3-QC-01 资产负债表平衡（Z9 审定 TB 口径）。"""
        asset = self._tb("资产总计", "QMAdjusted")
        liab = self._tb("负债合计", "QMAdjusted")
        equity = self._tb("股东权益合计", "QMAdjusted")
        if asset is None or liab is None or equity is None:
            missing = [name for name, value in (("资产总计", asset), ("负债合计", liab),
                                                ("股东权益合计", equity)) if value is None]
            return {
                "passed": False,
                "applicable": False,
                "status": "not_applicable",
                "expected": None,
                "actual": None,
                "diff": None,
                "expressions": ["ROUND(资产合计 - 负债合计 - 权益合计, 2) = 0"],
                "note": f"缺少 TrialBalance 报表项目：{'、'.join(missing)}，无法执行平衡勾稽",
                "context": {"required_input": "TrialBalance:资产总计/负债合计/股东权益合计",
                            "reason": "missing-trial-balance-item"},
            }
        diff = round(asset - liab - equity, 2)
        return {
            "passed": abs(diff) < TOL,
            "expected": 0.0,
            "actual": diff,
            "diff": diff,
            "expressions": [
                "ROUND(资产合计 - 负债合计 - 权益合计, 2) = 0",
                f"{asset:,.2f} - {liab:,.2f} - {equity:,.2f} = {diff:,.2f}",
            ],
            "note": "审定 TB（QMAdjusted）资产 = 负债 + 权益",
        }

    def _qc12_opening(self, rule: dict) -> dict:
        """WP-A3-QC-12 期初数勾稽：底稿上期末审定数 vs 试算表账面期初。"""
        missing = self._missing_recon_source()
        if missing:
            return self._not_applicable_result(
                f"缺少 {missing}，无法执行期初数勾稽",
                "WorkPaper:上期末审定数/TrialBalance:QC",
            )
        diffs = self._prior_differences()
        worst = max((abs(v) for _, _, v in diffs), default=0.0)
        return {
            "passed": worst < TOL,
            "expected": 0.0,
            "actual": round(worst, 2),
            "diff": None,
            "expressions": [f"{item}:{diff:,.2f}" for item, _, diff in diffs],
            "note": f"非零期初承接差异 {len(diffs)} 项",
        }

    def _qc13_wp_vs_tb(self, rule: dict) -> dict:
        """WP-A3-QC-13 期末数与底稿审定数：底稿期末审定数 vs 试算表审定数。"""
        missing = self._missing_recon_source()
        if missing:
            return self._not_applicable_result(
                f"缺少 {missing}，无法执行期末数勾稽",
                "WorkPaper:期末审定数/TrialBalance:QMAdjusted",
            )
        diffs = self._current_differences()
        worst = max((abs(v) for _, _, v in diffs), default=0.0)
        return {
            "passed": worst < TOL,
            "expected": 0.0,
            "actual": round(worst, 2),
            "diff": None,
            "expressions": [f"{item}:{diff:,.2f}" for item, _, diff in diffs],
            "note": f"非零期末差异 {len(diffs)} 项",
        }

    def _missing_recon_source(self) -> str:
        """返回缺失的数据源描述（供 QC-12/13 判定不适用）；齐全返回空串。"""
        if self.trial_balance is None or len(self.trial_balance) == 0:
            return "TrialBalance"
        if not self._wp_primary_by_item():
            return "WorkPaper"
        return ""

    @staticmethod
    def _not_applicable_result(note: str, required_input: str) -> dict:
        """构造"不适用"结论 dict（数据源缺失，既不记通过也不记失败）。"""
        return {
            "passed": False,
            "applicable": False,
            "status": "not_applicable",
            "expected": None,
            "actual": None,
            "diff": None,
            "expressions": [],
            "note": note,
            "context": {"required_input": required_input},
        }

    def _qc17_adjust_balance(self, rule: dict) -> dict:
        """WP-A3-QC-17 调整分录借贷平衡（Z6 调整台账）。"""
        table = getattr(self.ledger, "adjustments", None)
        if table is None:
            return self._not_applicable_result("缺少调整台账（Adjustments）", "Adjustments")
        jf = df = 0.0
        if len(table) > 0:
            jf = float(table.get("JF", []).sum()) if "JF" in table.columns else 0.0
            df = float(table.get("DF", []).sum()) if "DF" in table.columns else 0.0
        diff = round(jf - df, 2)
        return {
            "passed": abs(diff) < TOL,
            "expected": round(df, 2),
            "actual": round(jf, 2),
            "diff": diff,
            "expressions": [f"借合计 {jf:,.2f} - 贷合计 {df:,.2f} = {diff:,.2f}"],
            "note": "调整台账借方合计 = 贷方合计",
        }

    # ------------------------------------------------------------------
    # 报表↔附注 通用 handler（批次 3）
    # ------------------------------------------------------------------
    @staticmethod
    def _parse_call(text: str) -> Optional[Any]:
        """把公式串解析为单一函数调用节点（复用 DSL ``parser``）；非单一调用返回 None。"""
        try:
            node = parse(prepare_expression(text))
        except Exception:  # noqa: BLE001 - 语法错误统一视为非本族
            return None
        return node if isinstance(node, FuncCall) else None

    @staticmethod
    def _arg_text(arg: Any) -> Optional[str]:
        """取函数实参的文本（字面量 / 裸标识符 / 数字）。"""
        if isinstance(arg, StringLit):
            return arg.value
        if isinstance(arg, Identifier):
            return arg.name
        if isinstance(arg, Number):
            return str(arg.value)
        return None

    def _resolve_report_item(self, item: Any) -> str:
        """报表项目名经 ``item_alias.json`` 的 ``account_alias`` 归一（未命中按原样）。"""
        name = str(item).strip()
        return _ACCOUNT_ALIAS.get(name, name)

    @staticmethod
    def _report_number(node: Any) -> Optional[int]:
        """从单一 ``BBQ*`` 调用节点取**报表编号**（第二实参；缺省返回 None）。"""
        if len(node.args) <= 1:
            return None
        raw = node.args[1]
        if isinstance(raw, Number):
            return int(raw.value)
        if isinstance(raw, StringLit) and str(raw.value).strip().isdigit():
            return int(str(raw.value).strip())
        if isinstance(raw, Identifier) and re.fullmatch(r"\d+", raw.name):
            return int(raw.name)
        return None

    @staticmethod
    def _row_arg(node: Any) -> Optional[int]:
        """取 ``MXBData`` 的**第三参（行号）**；缺省/非数字返回 ``None``。

        母本签名 ``MXBData(科目, 区域[, 行号])``：行号为空即取区域合计；非空时用于在
        **只有单元格、没有命名区域**的底稿上按行定位（实测 ``坏账准备明细表`` ID 646）。
        """
        if len(node.args) <= 2:
            return None
        raw = node.args[2]
        if isinstance(raw, Number):
            return int(raw.value)
        if isinstance(raw, StringLit) and str(raw.value).strip().isdigit():
            return int(str(raw.value).strip())
        if isinstance(raw, Identifier) and re.fullmatch(r"\d+", raw.name):
            return int(raw.name)
        return None

    def _tb_row(self, item: str, report: Optional[int] = None) -> Optional[dict]:
        """复刻报表族 ``BBQ*`` 的 TrialBalance 查行（精确匹配，未命中返回 None）。

        与 :meth:`FunctionLibrary._tb_value` 查行口径一致：``ReportItemName`` / ``Item``
        精确匹配，纯数字按 ``RowNum``；命中多行取 ``TypeID`` 最小者。仅用于判定"报表侧
        是否命中"（``_tb_value`` 未命中会返回 0，无法与合法值 0 区分）。

        ``report``（报表编号 1=资产负债表 / 2=利润表）非空时按 ``TypeID == report`` 过滤。
        """
        table = self.trial_balance
        if table is None or len(table) == 0 or not item:
            return None
        text = str(item).strip()
        type_id = BBQ_REPORT_TYPEID.get(report) if report is not None else None

        def _pick(name: str):
            if re.fullmatch(r"-?\d+(?:\.0)?", name):
                if "RowNum" not in table.columns:
                    return None
                row_num = name[:-2] if name.endswith(".0") else name
                subset = table[table["RowNum"].astype(str).str.rstrip(".0") == row_num]
            else:
                subset = table.iloc[0:0]
                if "ReportItemName" in table.columns:
                    subset = table[table["ReportItemName"].astype(str).str.strip() == name]
                if len(subset) == 0 and "Item" in table.columns:
                    subset = table[table["Item"].astype(str).str.strip() == name]
            if type_id is not None and "TypeID" in subset.columns:
                subset = subset[subset["TypeID"] == type_id]
            return subset

        from workbench.engine.dsl.functions import _item_candidates

        for candidate in _item_candidates(text):
            subset = _pick(candidate)
            if subset is not None and len(subset):
                break
        if subset is None or len(subset) == 0:
            return None
        if "TypeID" in subset.columns:
            subset = subset.sort_values("TypeID")
        return subset.iloc[0].to_dict()

    @staticmethod
    def _relation_holds(relation: str, left: float, right: float) -> bool:
        """按 ``raw.Relation`` 判定报表侧(left) 与附注侧(right) 是否勾稽相符（数值容差 NOTE_TOL）。"""
        rel = str(relation or "=").strip()
        if rel in ("=", "=="):
            return abs(left - right) < NOTE_TOL
        if rel == "!=":
            return abs(left - right) >= NOTE_TOL
        if rel == ">":
            return left > right
        if rel == "<":
            return left < right
        if rel == ">=":
            return left >= right
        if rel == "<=":
            return left <= right
        return abs(left - right) < NOTE_TOL

    def _blank_workpaper_basis(self, item: str, account_value: float, prov: dict) -> str:
        """底稿为**未填列模板**时，给出可行动的结论依据（否则返回空串）。

        口径依据（用户确认 + 白皮书 附录I）：
        - 《小企业会计准则》《民间非营利组织会计制度》**不计提坏账准备**，实际发生直接核销
          （原文：「小企业不计提坏账准备，实际发生时直接核销。」）→ 该勾稽**不适用**；
        - 《企业会计准则》《企业会计制度》要求计提坏账准备并填列坏账准备明细表 →
          **需补编底稿**后再勾稽。

        **不臆断本账套适用哪套制度**：底稿库的资产负债表勾稽裁决未通过，仅凭科目前缀打分
        不足以定论（实测华泰被判为"民非"但两侧合计差 3,936 万），故同时给出两支结论，
        由审计师按项目实际适用制度取用。
        """
        note = str(prov.get("note") or "")
        if "无数值单元格" not in note and "无区域" not in note:
            return ""
        if abs(account_value) >= NOTE_TOL:
            return "底稿为未填列模板，但科目余额非 0 → 需查明差异并补编底稿"
        if "坏账准备" not in item:
            return "底稿为未填列模板（仅有行标签、无金额），不能按 0 处理"
        return ("底稿为**未填列模板**（仅有行标签、无金额）。按制度口径：适用《小企业会计准则》/"
                "《民间非营利组织会计制度》时**不计提坏账准备**（白皮书 附录I：「小企业不计提坏账准备，"
                "实际发生时直接核销」）→ 本勾稽**不适用**；适用《企业会计准则》/《企业会计制度》时"
                "应计提并填列本表 → **需补编底稿**后再勾稽。")

    def _h_account_vs_note(self, rule: dict) -> Optional[dict]:
        """通用「**科目余额 ↔ 底稿区域**」handler（现场规则口径）。

        **规则族判据（按公式形态，非 rule_id 硬编码）**：``raw.Formula`` 为**单一函数
        调用**，其函数名已在 DSL 函数表注册、且**不属于**报表族 ``BBQ*``、也不是
        ``MXBData``（即科目层取数：``QCYE``/``QMYE``/``QMYEA``/``QCYEA``/``JFFS``…）；
        ``raw.Formula2`` 为 ``MXBData(<底稿名>,<区域>)``。

        现场 ``CheckFormula`` 大量使用该形态（如
        ``QMYEA(应收账款) = MXBData("应收账款明细表","期末审定数")``）；
        早期只有「报表 ``BBQ*`` ↔ 附注」一族，导致这批规则全部落到 ``not_applicable``。

        - 左侧：直接 DSL 求值（科目方向/调整口径由函数表保证）；
        - 右侧：:meth:`WorkpaperView.region_value`（与报表族同口径，含交叉校验）；
        - 三分支：任一侧缺失 → ``not_applicable``（note 写清缺哪侧，保真）；两侧有值 →
          按 ``raw.Relation`` 比较；底稿侧 ``suspect`` → 强制 ``failed``。
        """
        raw = rule.get("raw") or {}
        formula = str(raw.get("Formula") or "").strip()
        formula2 = str(raw.get("Formula2") or "").strip()
        if not formula or not formula2:
            return None
        node = self._parse_call(formula)
        if node is None or node.name in BBQ_FUNC_COLUMN or node.name == "MXBData":
            return None
        if node.name not in self.functions:  # 非已注册的科目层取数函数 → 不接手
            return None
        note_node = self._parse_call(formula2)
        if note_node is None or note_node.name != "MXBData":
            return None

        note_item = self._arg_text(note_node.args[0]) if note_node.args else None
        note_region = self._arg_text(note_node.args[1]) if len(note_node.args) > 1 else ""
        relation = str(raw.get("Relation") or "=").strip()
        exprs = [formula, formula2]
        account_prov: dict[str, Any] = {
            "function": node.name, "args": [self._arg_text(a) for a in node.args],
            "source": "LedgerView", "found": False, "value": None,
        }
        context: dict[str, Any] = {"kind": "account_vs_note", "relation": relation,
                                   "provenance": {"account": account_prov}}
        try:
            account_value = evaluate(node, self._env)
        except Exception as exc:  # noqa: BLE001 - 求值失败如实降级
            context["required_input"] = f"LedgerView:{node.name}"
            return {"passed": False, "applicable": False, "expected": None,
                    "actual": "not_applicable", "diff": None,
                    "expressions": exprs, "status": "not_applicable",
                    "note": f"科目侧求值失败（缺少数据源）：{node.name}(…) → {type(exc).__name__}: {exc}",
                    "context": context}
        if not isinstance(account_value, (int, float)) or isinstance(account_value, bool):
            return None
        account_prov.update({"found": True, "value": float(account_value)})

        note_value, prov = self._note_value(
            note_item, note_region, row=self._row_arg(note_node)
        )
        wp_prov: dict[str, Any] = {
            "wpid": prov.get("wpid"), "wpname": prov.get("wpname"),
            "region": prov.get("key") or note_region, "via": prov.get("via"),
            "suspect": bool(prov.get("suspect")), "found": note_value is not None,
            "value": note_value,
        }
        context["provenance"]["workpaper"] = wp_prov
        context["note_provenance"] = prov

        if note_value is None:
            note = f"底稿侧未命中：MXBData({note_item!r},{note_region!r}) 未取得数值"
            detail = str(prov.get("note") or "")
            if detail:
                note += f"（{detail}）"
            basis = self._blank_workpaper_basis(note_item, float(account_value), prov)
            if basis:
                note += f"；{basis}"
            context["required_input"] = f"WorkPaper:{note_region}"
            return {"passed": False, "applicable": False, "expected": None,
                    "actual": "not_applicable", "diff": None,
                    "expressions": exprs, "status": "not_applicable", "note": note,
                    "context": context}

        diff = round(float(account_value) - note_value, 2)
        passed = self._relation_holds(relation, float(account_value), note_value)
        suspect = bool(prov.get("suspect"))
        detail = (
            f"科目侧 {formula}={float(account_value):,.2f} "
            f"{'==' if relation in ('=', '==') else relation} 底稿 "
            f"{prov.get('wpname')}(ID {prov.get('wpid')}) 区域 {prov.get('key')!r}={note_value:,.2f}"
            f"，差 {diff:,.2f}（容差 {NOTE_TOL}）"
        )
        if suspect:
            passed = False
            detail += "；底稿侧交叉校验标 suspect，强制判 failed"
        return {"passed": passed, "expected": note_value, "actual": float(account_value),
                "diff": diff, "expressions": exprs + [detail], "status": "program",
                "note": detail, "context": context}

    #: 期间类区域名的关键词（用于决定是否启用三级回退）
    _PERIOD_WORDS = ("期初", "期末", "年初", "年末", "本年", "本期", "上期", "上年")

    def _note_value(self, item: Any, region: Any,
                    row: Optional[int] = None) -> tuple[Optional[float], dict]:
        """底稿侧取数：命名区域优先；期间类区域未命中时回退 ``detail_total``。

        为什么需要回退：``WorkPaperDataName`` 只登记**该底稿实际命名的区域**。实测华泰
        货币资金/工程物资/在建工程等明细表只有「折合本位币 / 账面价值 / 期末审定数」,
        没有通用的「期初余额 / 期末余额」区域，于是大量底稿侧规则被标成 ``not_applicable``。
        :meth:`WorkpaperView.detail_total` 的三级回退（命名区域 → ``K_`` 合计行 →
        ``.exl``）正是为此设计，且每级都带 provenance 与报表侧交叉校验。

        边界：
        * **仅期间类区域**启用（金额/票面金额/账面价值等非期间语义不猜）；
        * 显式给出行号（``MXBData`` 第三参）时**不启用**——那是精确单元格口径；
        * 未命中仍返回 ``None``，不以 0 补齐。
        """
        value, prov = self.workpaper_view.region_value(item, region, row=row)
        if value is not None or row is not None:
            return value, prov
        text = str(region or "")
        if not any(word in text for word in self._PERIOD_WORDS):
            return value, prov
        adjusted = "审定" in text
        fb_value, fb_prov = self.workpaper_view.detail_total(item, text, adjusted)
        if fb_value is None:
            return value, prov
        fb_prov["fallback"] = "detail_total"
        fb_prov["fallback_from"] = str(prov.get("note") or "")
        return float(fb_value), fb_prov

    def _eval_mixed(self, node: Any, prov: list[dict]) -> Optional[float]:
        """「混合算术」表达式**逐叶子求值**；任一叶子缺失返回 ``None``。

        叶子类型：数字 / 一元正负 / 二元 ``+ - * /`` / ``MXBData(...)``（走
        :meth:`WorkpaperView.region_value`）/ 其它已注册取数函数（走 DSL ``env``）。

        **关键安全约定**：缺失一律返回 ``None``（由调用方转为 ``not_applicable``），
        **绝不用 0 补齐**——否则 ``缺失`` 会被 DSL 比较判成 ``未通过``，制造伪差异。
        （这也是**不能**把 ``MXBData`` 直接注入 ``env`` 的原因：``_mxb_data`` 未命中返回
        ``None``，比较即失败。）
        """
        if isinstance(node, Number):
            return float(node.value)
        if isinstance(node, UnaryOp):
            inner = self._eval_mixed(node.operand, prov)
            if inner is None:
                return None
            return -inner if node.op == "-" else inner
        if isinstance(node, BinaryOp):
            left = self._eval_mixed(node.left, prov)
            right = self._eval_mixed(node.right, prov)
            if left is None or right is None:
                return None
            if node.op == "+":
                return left + right
            if node.op == "-":
                return left - right
            if node.op == "*":
                return left * right
            if node.op == "/":
                return None if abs(right) < 1e-12 else left / right
            return None
        if isinstance(node, FuncCall):
            if node.name == "MXBData":
                item = self._arg_text(node.args[0]) if node.args else None
                region = self._arg_text(node.args[1]) if len(node.args) > 1 else ""
                row_index = self._row_arg(node)  # 第三参 = 行号（母本签名已确认）
                value, detail = self._note_value(item, region, row=row_index)
                prov.append({"kind": "mxbdata", "item": item, "region": region,
                             "row": row_index,
                             "wpname": detail.get("wpname"), "wpid": detail.get("wpid"),
                             "via": detail.get("via"), "found": value is not None,
                             "value": value, "note": str(detail.get("note") or "")})
                return None if value is None else float(value)
            if node.name in self.functions:
                try:
                    value = evaluate(node, self._env)
                except Exception as exc:  # noqa: BLE001 - 单叶子失败不抛穿
                    prov.append({"kind": "call", "function": node.name, "found": False,
                                 "note": f"{type(exc).__name__}: {exc}"})
                    return None
                if isinstance(value, (int, float)) and not isinstance(value, bool):
                    prov.append({"kind": "call", "function": node.name, "found": True,
                                 "value": float(value)})
                    return float(value)
                prov.append({"kind": "call", "function": node.name, "found": False,
                             "note": f"非数值返回：{value!r}"})
                return None
            prov.append({"kind": "call", "function": node.name, "found": False,
                         "note": "未注册的取数函数"})
            return None
        return None

    def _h_arith_mixed(self, rule: dict) -> Optional[dict]:
        """通用「**混合算术/常量**」handler：``Formula``/``Formula2`` **至少一侧不是单一调用**。

        现场规则常见形态：

        - ``BBQC(短期借款)+BBQC(长期借款) = MXBData("短期借款/长期借款明细表","期初余额")``
        - ``BBQC(应交税费) = MXBData(…,"应交税金期初")+MXBData(…,"其他应交款期初")``
        - ``0 = MXBData("小企业（适用小企业准则）excel报表附注","期末或本期数检查点")``（检查点）

        早期引擎只有「单一调用」族，这类**复合算术/常量**一律落到 ``not_applicable``。
        本 handler 由 :meth:`_eval_mixed` 逐叶子求值：**任一叶子缺失 → ``not_applicable`` 并写明
        缺哪个叶子**（不用 0 补齐）；两侧齐全 → 按 ``raw.Relation`` 比较。
        """
        raw = rule.get("raw") or {}
        f1 = str(raw.get("Formula") or "").strip()
        f2 = str(raw.get("Formula2") or "").strip()
        if not f1 or not f2:
            return None
        try:
            left_node = parse(prepare_expression(f1))
            right_node = parse(prepare_expression(f2))
        except Exception:  # noqa: BLE001 - 语法异常不属本族
            return None
        if isinstance(left_node, FuncCall) and isinstance(right_node, FuncCall):
            return None  # 两侧都是单一调用 → 交给其它「单调用」族

        leaves: list[dict] = []
        left = self._eval_mixed(left_node, leaves)
        right = self._eval_mixed(right_node, leaves)
        relation = str(raw.get("Relation") or "=").strip()
        exprs = [f1, f2]
        context = {"kind": "arith_mixed", "relation": relation,
                   "provenance": {"leaves": leaves}}

        if left is None or right is None:
            which = [name for name, val in (("左侧", left), ("右侧", right)) if val is None]
            missed = [p for p in leaves if not p.get("found")]
            detail = "；".join(
                f"{p.get('kind')}:{p.get('item') or p.get('function')}"
                f"{'/' + str(p.get('region')) if p.get('region') else ''}"
                f"（{str(p.get('note') or '')[:60]}）"
                for p in missed[:3]
            ) or "叶子未取到数值"
            first = missed[0] if missed else {}
            if first.get("kind") == "mxbdata":
                required = f"WorkPaper:{first.get('region') or ''}"
            else:
                required = f"TrialBalance/LedgerView:{first.get('function') or first.get('item') or ''}"
            context["required_input"] = required
            return {"passed": False, "applicable": False, "expected": None,
                    "actual": "not_applicable", "diff": None,
                    "expressions": exprs, "status": "not_applicable",
                    "note": f"混合算术：{'/'.join(which)}含未命中叶子（缺少数据源）→ {detail}",
                    "context": context}

        diff = round(left - right, 2)
        passed = self._relation_holds(relation, left, right)
        detail = (f"混合算术：左 {f1}={left:,.2f} "
                  f"{'==' if relation in ('=', '==') else relation} 右 {f2}={right:,.2f}"
                  f"，差 {diff:,.2f}（容差 {NOTE_TOL}）")
        return {"passed": passed, "expected": right, "actual": left, "diff": diff,
                "expressions": exprs + [detail], "status": "program",
                "note": detail, "context": context}

    def _h_report_vs_note(self, rule: dict) -> Optional[dict]:
        """通用「报表↔附注」handler：一条覆盖全部该类规则（140 条族，批次 3）。

        **规则族判据（按公式形态，非 rule_id 硬编码）**：``raw.Formula`` 为单一 ``BBQ*``
        取数调用，且 ``raw.Formula2`` 为 ``MXBData(科目, 区域)``。

        - 报表侧：把 ``raw.Formula`` 交给既有 DSL 求值路径（``parse`` + ``register_all``
          函数表），``BBQCA/BBQMA``→审定列（QCAdjusted/QMAdjusted）、``BBQC/BBQM``→未审列
          （QC/QM），**不经** ``MXBData``（避免表达式级丢失 provenance）。
        - 底稿侧：:meth:`WorkpaperView.region_value`（经别名归一 + 报表侧交叉校验）。
        - 三分支：任一侧 None → ``not_applicable``（保真，note 写清缺哪侧）；两侧有值 → 按
          ``raw.Relation`` 比较（容差 :data:`NOTE_TOL`）产出 ``status="program"`` 的
          passed/failed；底稿侧 ``suspect=true`` → 强制 ``failed`` 并在 note 列两侧数值。
        - ``context.provenance`` 恒含报表侧取值来源与底稿侧 ``{wpid, wpname, region, via}``。
        """
        raw = rule.get("raw") or {}
        formula = str(raw.get("Formula") or "").strip()
        formula2 = str(raw.get("Formula2") or "").strip()
        if not formula or not formula2:
            return None
        node = self._parse_call(formula)
        if node is None or node.name not in BBQ_FUNC_COLUMN:
            return None
        note_node = self._parse_call(formula2)
        if note_node is None or note_node.name != "MXBData":
            return None

        func = node.name
        column = BBQ_FUNC_COLUMN[func]
        item = self._arg_text(node.args[0]) if node.args else None
        report = self._report_number(node)
        resolved_item = self._resolve_report_item(item)
        note_item = self._arg_text(note_node.args[0]) if note_node.args else None
        note_region = self._arg_text(note_node.args[1]) if len(note_node.args) > 1 else ""
        relation = str(raw.get("Relation") or "=").strip()
        exprs = [formula, formula2]
        report_prov: dict[str, Any] = {
            "function": func, "item": item, "item_resolved": resolved_item,
            "report": report, "column": column, "source": "TrialBalance",
            "found": False, "value": None,
        }

        # —— 报表侧：报表 3（现金流量表）数据源缺失，不伪造 0 ——
        if report == 3:
            return {
                "passed": False, "applicable": False, "expected": None,
                "actual": "not_applicable", "diff": None,
                "expressions": exprs, "status": "not_applicable",
                "note": f"缺少 TrialBalance 现金流量表（TypeID=3）：{func}({item!r},3) 无法取数",
                "context": {"kind": "report_vs_note", "relation": relation,
                            "report": report_prov, "provenance": {"report": report_prov},
                            "required_input": "TrialBalance:现金流量表(TypeID=3)"},
            }
        # —— 报表侧：报表项目名经别名归一后按（项目名 + 报表编号）查 TrialBalance ——
        row = self._tb_row(resolved_item, report)
        if row is None and resolved_item != (item or ""):
            # 别名目标不存在时回退原名：别名包跨制度复用，不能让"目标制度没有该行"
            # 把本来可用的原名也一起吞掉（如 2006 账套自有『实收资本（或股本）』）。
            original = str(item or "").strip()
            row = self._tb_row(original, report)
            if row is not None:
                resolved_item = original
        if row is None:
            suffix = f"，别名归一为 {resolved_item!r}" if resolved_item != (item or "") else ""
            return {
                "passed": False, "applicable": False, "expected": None,
                "actual": "not_applicable", "diff": None,
                "expressions": exprs, "status": "not_applicable",
                "note": f"缺少 TrialBalance 报表项目：{func}({item!r}) 无对应行{suffix}，无法取数",
                "context": {"kind": "report_vs_note", "relation": relation,
                            "report": report_prov, "provenance": {"report": report_prov},
                            "required_input": f"TrialBalance:{resolved_item}"},
            }
        report_value = _to_float(row.get(column))
        if report_value is None:
            return {
                "passed": False, "applicable": False, "expected": None,
                "actual": "not_applicable", "diff": None,
                "expressions": exprs, "status": "not_applicable",
                "note": f"缺少 TrialBalance 列值：{func}({item!r}) 的列 {column} 无值",
                "context": {"kind": "report_vs_note", "relation": relation,
                            "report": report_prov, "provenance": {"report": report_prov},
                            "required_input": f"TrialBalance:{resolved_item}.{column}"},
            }
        report_prov.update({
            "found": True, "value": report_value,
            "row_num": row.get("RowNum"), "type_id": row.get("TypeID"),
        })

        # —— 底稿侧：批次 2 WorkpaperView.region_value（别名归一 + 交叉校验）——
        note_value, prov = self._note_value(
            note_item, note_region, row=self._row_arg(note_node)
        )
        # 上年语义回退：WorkpaperView 仅按"明细表"定位，上期/上年审定数存于"审定表"，故回退取审定表
        if note_value is None:
            fb_value, fb_prov = self._prior_region_fallback(note_item, note_region, prov)
            if fb_value is not None:
                note_value, prov = fb_value, fb_prov
        wp_prov: dict[str, Any] = {
            "wpid": prov.get("wpid"), "wpname": prov.get("wpname"),
            "region": prov.get("key") or note_region, "via": prov.get("via"),
            "item_resolved": prov.get("item_resolved"), "region_resolved": prov.get("region_resolved"),
            "alias": prov.get("alias"), "suspect": bool(prov.get("suspect")),
            "found": note_value is not None, "value": note_value,
        }
        context: dict[str, Any] = {
            "kind": "report_vs_note", "relation": relation, "report": report_prov,
            "provenance": {"report": report_prov, "workpaper": wp_prov},
            "note_provenance": prov,
        }

        # 分支 1：底稿侧未命中 → 保持不适用，note 写明缺什么（保真，不假装通过）
        if note_value is None:
            note = f"缺少 WorkPaper 区域：MXBData({note_item!r},{note_region!r}) 未取得数值"
            detail = str(prov.get("note") or "")
            if detail:
                note += f"（{detail}）"
            context["required_input"] = f"WorkPaper:{note_region}"
            return {"passed": False, "applicable": False, "expected": None,
                    "actual": "not_applicable", "diff": None,
                    "expressions": exprs, "status": "not_applicable", "note": note,
                    "context": context}

        # 分支 2：两侧有值 → 按 Relation 比较；底稿侧 suspect 强制 failed
        diff = round(report_value - note_value, 2)
        passed = self._relation_holds(relation, report_value, note_value)
        suspect = bool(prov.get("suspect"))
        detail = (
            f"报表侧 {func}({item!r}).{column}={report_value:,.2f} "
            f"{'==' if relation in ('=', '==') else relation} 附注底稿 "
            f"{prov.get('wpname')}(ID {prov.get('wpid')}) 区域 {prov.get('key')!r}={note_value:,.2f}"
            f"，差 {diff:,.2f}（容差 {NOTE_TOL}）"
        )
        if suspect:
            passed = False
            detail += "；底稿侧交叉校验标 suspect（与报表侧不符），强制判 failed"
        return {
            "passed": passed, "expected": note_value, "actual": report_value, "diff": diff,
            "expressions": exprs + [detail], "status": "program", "note": detail, "context": context,
        }

    # ------------------------------------------------------------------
    # 现金流量表「正文 ↔ 补充资料」同项目勾稽（批次 9）
    # ------------------------------------------------------------------
    def _tb_rows_named(self, item: str, report: Optional[int] = None) -> list[dict]:
        """按项目名取**全部**匹配行（按 RowNum 升序）。

        与 :meth:`_tb_row`（只取首行）的区别：现金流量表的**正文与补充资料会出现同名行**，
        必须拿到全部出现处才能按位置区分。
        """
        table = self.trial_balance
        if table is None or len(table) == 0 or not item:
            return []
        text = str(item).strip()
        subset = table.iloc[0:0]
        if "ReportItemName" in table.columns:
            subset = table[table["ReportItemName"].astype(str).str.strip() == text]
        if len(subset) == 0 and "Item" in table.columns:
            subset = table[table["Item"].astype(str).str.strip() == text]
        type_id = BBQ_REPORT_TYPEID.get(report) if report is not None else None
        if type_id is not None and "TypeID" in subset.columns:
            subset = subset[subset["TypeID"] == type_id]
        rows = [row.to_dict() for _, row in subset.iterrows()]
        rows.sort(key=lambda row: float(row.get("RowNum") or 0))
        return rows

    @staticmethod
    def _as_float(value: Any) -> Optional[float]:
        if value is None or isinstance(value, bool):
            return None
        try:
            return float(value)
        except (TypeError, ValueError):
            return None

    #: 现金流量表补充资料的起始行（本模板正文为 0..31，补充资料自 32 起）
    _CF_SUPPLEMENT_FROM = 32

    def _h_cashflow_by_name(self, rule: dict) -> Optional[dict]:
        """现金流量表**按项目名**取数：``BBQ*(num,3) = BBQ*(num,3)`` 的正文 ↔ 补充资料勾稽。

        **为什么不能按 RowNum 取**：RowNum 是**模板版位**，不是项目身份。实测华泰模板中
        ``31``/``57`` 都是「现金及现金等价物净增加额」，而规则 Message 点明要比的是
        「**经营活动产生的现金流量净额**」（本模板位于 ``10``（正文）与 ``49``（补充资料））。
        按行号硬取会取错项目、甚至跨报表串行（TypeID 未过滤时 RowNum 31 会命中资产负债表）。

        故本 handler 以**规则 Message 中引号内的项目名**为准，按出现顺序区分：
        第一处 = 正文；``RowNum >= 32`` 处的最后一处 = 补充资料。

        判据（按公式形态，非 rule_id 硬编码）：两侧均为单一 ``BBQ*`` 调用、报表编号均为 3、
        且 Message 能解析出项目名。
        """
        raw = rule.get("raw") or {}
        left_expr = str(raw.get("Formula") or "").strip()
        right_expr = str(raw.get("Formula2") or "").strip()
        left = self._parse_call(left_expr)
        right = self._parse_call(right_expr)
        if left is None or right is None:
            return None
        if left.name not in BBQ_FUNC_COLUMN or right.name not in BBQ_FUNC_COLUMN:
            return None
        if self._report_number(left) != 3 or self._report_number(right) != 3:
            return None
        quoted = re.findall(r"[“\"]([^”\"]+)[”\"]", str(raw.get("Message") or ""))
        item = quoted[0].strip() if quoted else ""
        if not item:
            return None

        rows = self._tb_rows_named(item, report=3)
        if len(rows) < 2:
            return {
                "passed": False, "applicable": False, "expected": None,
                "actual": "not_applicable", "diff": None,
                "expressions": [left_expr, right_expr], "status": "not_applicable",
                "note": (f"缺少 TrialBalance 现金流量表项目：{item!r} 仅出现 {len(rows)} 处，"
                         "无法区分正文与补充资料"),
                "context": {"kind": "cashflow_by_name", "item": item, "occurrences": len(rows),
                            "required_input": f"TrialBalance:{item}(TypeID=3)"},
            }
        main = rows[0]
        supplements = [row for row in rows[1:]
                       if float(row.get("RowNum") or 0) >= self._CF_SUPPLEMENT_FROM]
        supplement = supplements[-1] if supplements else rows[-1]
        col_left, col_right = BBQ_FUNC_COLUMN[left.name], BBQ_FUNC_COLUMN[right.name]
        value_left = self._as_float(main.get(col_left))
        value_right = self._as_float(supplement.get(col_right))
        if value_left is None or value_right is None:
            return {
                "passed": False, "applicable": False, "expected": None,
                "actual": "not_applicable", "diff": None,
                "expressions": [left_expr, right_expr], "status": "not_applicable",
                "note": (f"缺少 TrialBalance 列值：项目 {item!r}（正文 {col_left}={main.get(col_left)!r} / "
                         f"补充 {col_right}={supplement.get(col_right)!r}），不按 0 处理"),
                "context": {"kind": "cashflow_by_name", "item": item,
                            "required_input": f"TrialBalance:{item}.{col_left}/{col_right}"},
            }
        diff = round(value_left - value_right, 10)
        return {
            "passed": abs(diff) < NOTE_TOL,
            "expected": value_right, "actual": value_left, "diff": diff,
            "expressions": [left_expr, right_expr], "status": "program",
            "note": (f"按项目名取数：正文 RowNum {main.get('RowNum')}({col_left}) "
                     f"vs 补充资料 RowNum {supplement.get('RowNum')}({col_right})"),
            "context": {"kind": "cashflow_by_name", "item": item,
                        "main_row": main.get("RowNum"), "supplement_row": supplement.get("RowNum"),
                        "main_column": col_left, "supplement_column": col_right},
        }

    # ------------------------------------------------------------------
    # 报表编号族 handler（批次 4）：BBQ*(..., 3) 现金流量表数据源缺失 → not_applicable
    # ------------------------------------------------------------------
    def _h_bbq_report(self, rule: dict) -> Optional[dict]:
        """通用「报表编号」handler：``raw.Formula`` 为单一 ``BBQ*`` 调用且报表编号为 3。

        **规则族判据（按公式形态，非 rule_id 硬编码）**：``raw.Formula`` 形如
        ``BBQ*(item, 3)`` 时，报表取自**现金流量表**——华泰未编制（``CashTab`` 0 行），
        数据源缺失，故标为不适用（``applicable=False``）并写明原因（**不伪造 0**，也不因
        "A000000005~008 的报表 1/2 已可执行"而放宽）。报表编号 1/2 的规则由表达式求值级直接执行。
        """
        raw = rule.get("raw") or {}
        formula = str(raw.get("Formula") or "").strip()
        if not formula:
            return None
        node = self._parse_call(formula)
        if node is None or node.name not in BBQ_FUNC_COLUMN:
            return None
        if self._report_number(node) != 3:
            return None
        item = self._arg_text(node.args[0]) if node.args else None
        return {
            "passed": False, "applicable": False, "expected": None,
            "actual": "not_applicable", "diff": None,
            "expressions": [formula, str(raw.get("Formula2") or "")],
            "status": "not_applicable",
            "note": (f"缺少 TrialBalance 现金流量表（CashTab 0 行）：报表 3 取数不可用，"
                     f"{node.name}({item!r},3) 无法比对"),
            "context": {"kind": "bbq_report", "report": 3, "function": node.name, "item": item,
                        "required_input": "TrialBalance:现金流量表(TypeID=3)"},
        }

    # ------------------------------------------------------------------
    # 白皮书「裸标识符」族 handler（批次 5）
    # ------------------------------------------------------------------
    @staticmethod
    def _normalize_bare_expr(expr: str) -> str:
        """裸标识符族表达式规范化：去前导 ``=`` 并把单 ``=`` 比较改写为 ``==``。

        与 :func:`prepare_expression` 的区别：**不做**"括号内裸标识符加引号"——本族要求裸
        标识符保持为 ``Identifier`` 节点（这正是不逐条硬编码的前提）。
        """
        text = str(expr).strip()
        if text.startswith("="):
            text = text[1:]
        return re.sub(r"(?<![<>=!])=(?!=)", "==", text)

    @staticmethod
    def _collect_identifiers(node: Any) -> list[str]:
        """收集 AST 中的**裸标识符**名（``Identifier`` 节点，去重保序）。"""
        names: list[str] = []
        stack = [node]
        while stack:
            cur = stack.pop()
            if isinstance(cur, Identifier):
                if cur.name not in names:
                    names.append(cur.name)
            elif isinstance(cur, (BinaryOp, Comparison)):
                stack.extend([cur.left, cur.right])
            elif isinstance(cur, UnaryOp):
                stack.append(cur.operand)
            elif isinstance(cur, FuncCall):
                stack.extend(cur.args)
                stack.extend(cur.kwargs.values())
        return names

    @staticmethod
    def _substitute_identifiers(node: Any, values: dict[str, float]) -> Any:
        """把 AST 中的裸标识符替换为对应数值（``Number``），返回新 AST（不修改原节点）。"""
        if isinstance(node, Identifier):
            return Number(values[node.name])
        if isinstance(node, Number):
            return Number(node.value)
        if isinstance(node, StringLit):
            return StringLit(node.value)
        if isinstance(node, UnaryOp):
            return UnaryOp(node.op, ReconEngine._substitute_identifiers(node.operand, values))
        if isinstance(node, BinaryOp):
            return BinaryOp(node.op,
                            ReconEngine._substitute_identifiers(node.left, values),
                            ReconEngine._substitute_identifiers(node.right, values))
        if isinstance(node, Comparison):
            return Comparison(node.op,
                              ReconEngine._substitute_identifiers(node.left, values),
                              ReconEngine._substitute_identifiers(node.right, values))
        if isinstance(node, FuncCall):
            return FuncCall(node.name,
                            [ReconEngine._substitute_identifiers(a, values) for a in node.args],
                            {k: ReconEngine._substitute_identifiers(v, values) for k, v in node.kwargs.items()})
        return node

    def _h_whitepaper_bare(self, rule: dict) -> Optional[dict]:
        """通用「裸标识符」handler（批次 5）：把中文裸标识符当报表项目名解析后求值。

        **规则族判据（按公式形态，非 rule_id 硬编码）**：表达式含**中文裸标识符**且不含
        ``BBQ*``/``MXBData`` 调用。裸标识符经 :meth:`_resolve_report_item`（``item_alias.json``
        别名）→ TrialBalance ``ReportItemName``/``Item`` 解析为报表项目值（列取未审期末 ``QM``），
        再交 :func:`evaluate` 求值。

        三分支：
        - 表达式可解析且**全部**裸标识符均在 TrialBalance 命中 → ``status="program"``，
          按比较结果 passed/failed（含每个标识符的取值 provenance）；
        - 有标识符在 TrialBalance **不存在** → ``not_applicable``，note 写明"缺少 TrialBalance 报表项目"；
        - 表达式非算术/比较形态（``IF``/``SUM(...)``/多语句/百分号/自然语言）→ ``skipped``
          （语法无法求值，但仍标 ``applicable=False``）。
        """
        expr = str(rule.get("expression") or "").strip()
        if not expr:
            return None
        raw = rule.get("raw") or {}
        blob = f"{raw.get('Formula') or ''}|{raw.get('Formula2') or ''}"
        if re.search(r"BBQ|MXBData", blob):
            return None  # 报表函数族：非本族
        if not re.search(r"[\u4e00-\u9fff]", expr):
            return None  # 无中文裸标识符：非本族

        try:
            node = parse(self._normalize_bare_expr(expr))
        except Exception:  # noqa: BLE001 - 非算术/比较形态（IF/SUM/多语句/百分号等）
            return {
                "passed": False, "applicable": False, "expected": None,
                "actual": "not_applicable", "diff": None,
                "expressions": [expr], "status": "skipped",
                "note": "表达式非算术/比较形态（含 IF/SUM/自然语言等），规则语法无法求值",
                "context": {"kind": "whitepaper_bare", "reason": "unparsable",
                            "required_input": "规则表达式（非算术/比较形态）"},
            }
        names = self._collect_identifiers(node)
        if not names:
            return None  # 无裸标识符：非本族

        resolved: dict[str, float] = {}
        provenance: list[dict] = []
        for name in names:
            canon = self._resolve_report_item(name)
            row = self._tb_row(canon)
            if row is None:
                return {
                    "passed": False, "applicable": False, "expected": None,
                    "actual": "not_applicable", "diff": None,
                    "expressions": [expr], "status": "not_applicable",
                    "note": f"缺少 TrialBalance 报表项目：{name!r}（别名归一 {canon!r}）",
                    "context": {"kind": "whitepaper_bare", "reason": "item-not-found",
                                "item": name, "required_input": f"TrialBalance:{canon}"},
                }
            value = _to_float(row.get("QM"))
            if value is None:
                return {
                    "passed": False, "applicable": False, "expected": None,
                    "actual": "not_applicable", "diff": None,
                    "expressions": [expr], "status": "not_applicable",
                    "note": f"缺少 TrialBalance 列值：{name!r} 的 QM 无值",
                    "context": {"kind": "whitepaper_bare", "reason": "item-no-value",
                                "item": name, "required_input": f"TrialBalance:{canon}.QM"},
                }
            resolved[name] = value
            provenance.append({
                "item": name, "item_resolved": canon, "column": "QM",
                "source": "TrialBalance", "type_id": row.get("TypeID"), "row_num": row.get("RowNum"),
                "value": value, "found": True,
            })

        evaluated = self._substitute_identifiers(node, resolved)
        try:
            result = evaluate(evaluated, self._env)
        except Exception as exc:  # noqa: BLE001 - 求值失败降级（不适用，保真）
            return {
                "passed": False, "applicable": False, "expected": None,
                "actual": "not_applicable", "diff": None,
                "expressions": [expr], "status": "not_applicable",
                "note": f"裸标识符已解析但表达式求值失败：{type(exc).__name__}: {exc}",
                "context": {"kind": "whitepaper_bare", "reason": "eval-error",
                            "required_input": "TrialBalance"},
            }
        passed = bool(result)
        detail = "；".join(f"{p['item']}={p['value']:,.2f}(TB 行 {p['row_num']})" for p in provenance)
        return {
            "passed": passed, "expected": True, "actual": result, "diff": None,
            "expressions": [expr, detail], "status": "program",
            "note": f"裸标识符经报表项目名解析后求值：{detail} → {'满足' if passed else '不满足'}",
            "context": {"kind": "whitepaper_bare", "result": result, "provenance": provenance},
        }

    # ------------------------------------------------------------------
    # 五层勾稽原生检查（复现 reconciliation.json 12 处差异）
    # ------------------------------------------------------------------
    def _current_differences(self) -> list[tuple[str, int, float]]:
        """底稿期末审定数 vs 试算表：返回 [(项目, wp_id, diff), ...]。"""
        out: list[tuple[str, int, float]] = []
        for item, wid in self._wp_primary_by_item().items():
            cur = self._region_first(wid, CUR_AUDITED)
            if cur is None:
                continue
            tb_adj = self._tb(item, "QMAdjusted")
            if tb_adj is None:
                continue
            diff = round(cur - tb_adj, 2)
            if abs(diff) >= TOL:
                out.append((item, wid, diff))
        return out

    def _prior_differences(self) -> list[tuple[str, int, float]]:
        """底稿上期末审定数 vs 试算表账面期初：返回 [(项目, wp_id, diff), ...]。"""
        out: list[tuple[str, int, float]] = []
        for item, wid in self._wp_primary_by_item().items():
            prior = self._region_first(wid, PRIOR_AUDITED)
            if prior is None:
                continue
            tb_qc = self._tb(item, "QC")
            if tb_qc is None:
                continue
            diff = round(prior - tb_qc, 2)
            if abs(diff) >= TOL:
                out.append((item, wid, diff))
        return out

    def _native_findings(self) -> list[Finding]:
        """五层勾稽 L1/L3/L4 原生检查 -> findings（12 处差异的直接来源）。"""
        findings: list[Finding] = []
        primary = self._wp_primary_by_item()

        for item, wid in primary.items():
            cur_adj = self._region_first(wid, CUR_AUDITED)
            cur_un = self._region_first(wid, CUR_UNAUDITED)
            prior = self._region_first(wid, PRIOR_AUDITED)
            tb_qmadj = self._tb(item, "QMAdjusted")
            tb_qm = self._tb(item, "QM")
            tb_qc = self._tb(item, "QC")
            if tb_qmadj is None and tb_qm is None and tb_qc is None:
                continue

            d_adj = round(cur_adj - tb_qmadj, 2) if (cur_adj is not None and tb_qmadj is not None) else None
            d_un = round(cur_un - tb_qm, 2) if (cur_un is not None and tb_qm is not None) else None
            d_prior = round(prior - tb_qc, 2) if (prior is not None and tb_qc is not None) else None

            if d_adj is not None and abs(d_adj) >= TOL:
                kind, diff = "current", d_adj
                detail = f"底稿期末审定数 {cur_adj:,.2f} ≠ 试算表审定数 {tb_qmadj:,.2f}"
            elif d_un is not None and abs(d_un) >= TOL:
                kind, diff = "current", d_un
                detail = f"底稿期末未审数 {cur_un:,.2f} ≠ 试算表期末数 {tb_qm:,.2f}"
            elif d_prior is not None and abs(d_prior) >= TOL:
                kind, diff = "prior", d_prior
                detail = f"底稿上期末审定数 {prior:,.2f} ≠ 试算表账面期初 {tb_qc:,.2f}"
            else:
                continue

            findings.append(
                Finding(
                    rule_id=f"L1-WP{wid}",
                    name=f"底稿↔报表：{item} 差异 {diff:,.2f}",
                    level="表间",
                    severity="warn",
                    passed=False,
                    expected=round((cur_adj if kind == "current" else prior) - diff, 2),
                    actual=round(cur_adj if kind == "current" else prior, 2),
                    diff=diff,
                    on_fail="生成核查任务，归因至调整/凭证级",
                    source=NATIVE_SOURCE_L1,
                    expressions=[detail, f"对应底稿 WP{wid}", f"kind={kind}"],
                    status="native",
                    context={"kind": kind, "account": item, "wp_id": wid, "diff": diff},
                )
            )

        # 权益三口径：股东权益合计审定数 vs 权益明细重算
        equity_stated = self._tb("股东权益合计", "QMAdjusted")
        equity_recomputed = 0.0
        missing = False
        for name in EQUITY_ITEMS:
            value = self._tb(name, "QMAdjusted")
            if value is None:
                missing = True
            else:
                equity_recomputed += value
        if equity_stated is not None and not missing:
            diff = round(equity_stated - equity_recomputed, 2)
            if abs(diff) >= TOL:
                findings.append(
                    Finding(
                        rule_id="EQ-3CAL",
                        name=f"试算表权益合计审定数与明细重算差 {diff:,.2f}",
                        level="表内",
                        severity="stop",
                        passed=False,
                        expected=round(equity_recomputed, 2),
                        actual=round(equity_stated, 2),
                        diff=diff,
                        on_fail="停止，核对 A/B 型调整在合计行/明细行/底稿的计入口径",
                        source=NATIVE_SOURCE_EQ,
                        expressions=[
                            f"重算 {equity_recomputed:,.2f} vs 表载 {equity_stated:,.2f}",
                            "合计行与明细行对调整计入不一致（合计 2×、明细 0×、底稿 1×）",
                        ],
                        status="native",
                        context={"kind": "equity", "account": "股东权益合计", "diff": diff},
                    )
                )

        # 审定列资产负债表平衡
        asset = self._tb("资产总计", "QMAdjusted")
        liab = self._tb("负债合计", "QMAdjusted")
        if asset is not None and liab is not None and equity_stated is not None:
            diff = round(asset - liab - equity_stated, 2)
            if abs(diff) >= TOL:
                findings.append(
                    Finding(
                        rule_id="BAL-QMADJ",
                        name=f"审定资产负债表不平衡 {diff:,.2f}",
                        level="表内",
                        severity="stop",
                        passed=False,
                        expected=round(liab + equity_stated, 2),
                        actual=round(asset, 2),
                        diff=diff,
                        on_fail="停止，检查审定 TB 各科目分类与调整计入口径",
                        source=NATIVE_SOURCE_BAL,
                        expressions=[
                            f"资产 {asset:,.2f} vs 负债+权益 {liab + equity_stated:,.2f}",
                        ],
                        status="native",
                        context={"kind": "balance", "account": "资产总计", "diff": diff},
                    )
                )

        # L4 函证链：从底稿 SJSM（数据说明）抽取回函差异
        conf = self._confirmation_findings()
        findings.extend(conf)
        # 账套新鲜度：账套凭证 vs 客户最新凭证清单（无清单时标不适用，不删规则）
        findings.append(self._freshness_finding())
        # 往来户余额方向异常（重分类建议）：提示性检查，不自动调整
        findings.append(self._direction_reclass_finding())
        return findings

    def _freshness_finding(self) -> Finding:
        """``LEDGER-FRESHNESS-01``：账套凭证是否落后于客户最新凭证清单。

        无清单 → ``applicable=False`` / ``status="not_applicable"``，写明缺什么输入；
        有清单 → 直接采用 :func:`check_ledger_freshness` 的判定（账套少于清单即 stop 失败）。
        """
        result = check_ledger_freshness(self.ledger)
        if result is None:
            return Finding(
                rule_id=FRESHNESS_RULE_ID,
                name="账套凭证与客户最新凭证清单一致性",
                level="表间",
                severity="stop",
                passed=False,
                applicable=False,
                status="not_applicable",
                note="未提供客户凭证清单，账套新鲜度未评估（无法判断客户是否已补录凭证）。",
                context={"required_input": "客户凭证清单", "kind": "ledger_freshness"},
                on_fail="向客户索取最新凭证清单后重跑",
                source="客户凭证清单",
            )
        return Finding(**result)

    def _direction_reclass_finding(self) -> Finding:
        """``RECLASS-DIRECTION-01``：往来户余额方向异常（只提示，不自动调整）。

        无辅助核算余额层 → ``applicable=False`` / ``status="not_applicable"``，与
        :meth:`_freshness_finding` 同一约定；有异常 → ``passed=False`` / ``severity="warn"``
        （重分类不是错报，但必须提示复核）。
        """
        result = direction_reclass_finding(self.ledger)
        if result is None:
            return Finding(
                rule_id=RECLASS_RULE_ID,
                name="往来户余额方向异常（待复核重分类）",
                level="表内",
                severity="warn",
                passed=False,
                applicable=False,
                status="not_applicable",
                note="该账套无辅助核算余额层，无法按往来户识别方向异常。",
                context={"required_input": "辅助核算余额表", "kind": "direction_reclass"},
                on_fail="补充辅助核算余额表（.ecpa extras / .eadt AccountBalanceItem）后重跑",
                source="往来方向异常(辅助核算余额表)",
            )
        return Finding(**result)

    def _confirmation_findings(self) -> list[Finding]:
        """扫描底稿 SJSM 文本，抽取"回函差异<金额>元"，产出函证差异 finding。"""
        out: list[Finding] = []
        pattern = re.compile(r"回函差异\s*(-?[\d,]+(?:\.\d+)?)\s*元")
        wp_by_id = self._wp_meta()
        for wid, regs in self._wp_regions.items():
            text = str(regs.get("SJSM") or "")
            if "差异" not in text:
                continue
            match = pattern.search(text)
            if not match:
                continue
            amount = _to_float(match.group(1))
            if amount is None:
                continue
            item = wp_by_id.get(wid, "")
            out.append(
                Finding(
                    rule_id=f"FZ-WP{wid}",
                    name=f"函证差异（{item or '往来'}） {amount:,.2f}",
                    level="程序",
                    severity="warn",
                    passed=False,
                    expected=0.0,
                    actual=-round(amount, 2),
                    diff=-round(amount, 2),
                    on_fail="生成核查任务，核对回函差异与账面挂账归属",
                    source=NATIVE_SOURCE_FZ,
                    expressions=[text.strip()[:120], f"底稿 WP{wid} SJSM"],
                    status="native",
                    context={
                        "kind": "confirmation",
                        "account": item or "往来款项",
                        "wp_id": wid,
                        "diff": -round(amount, 2),
                        "reason": text.strip(),
                    },
                )
            )
        return out

    def _wp_meta(self) -> dict[int, str]:
        """WorkPaperID -> AuditItem 映射。"""
        table = getattr(self.ledger, "workpapers", None)
        out: dict[int, str] = {}
        if table is None or len(table) == 0:
            return out
        for _, row in table.iterrows():
            try:
                out[int(row.get("ID"))] = str(row.get("AuditItem") or "")
            except (TypeError, ValueError):
                continue
        return out


# ---------------------------------------------------------------------------
# 程序化检查注册表（rule_id -> 方法名）
# ---------------------------------------------------------------------------
PROGRAM_HANDLERS = {
    "WP-A3-QC-01": ReconEngine._qc01_balance,
    "WP-A3-QC-12": ReconEngine._qc12_opening,
    "WP-A3-QC-13": ReconEngine._qc13_wp_vs_tb,
    "WP-A3-QC-17": ReconEngine._qc17_adjust_balance,
}

# 规则族程序化检查（按公式形态匹配，覆盖全部"报表↔附注"规则；非 rule_id 硬编码）
PROGRAM_FAMILIES = (
    ReconEngine._h_report_vs_note,   # 批次 3：raw.Formula=BBQ* 且 raw.Formula2=MXBData(...)
    ReconEngine._h_account_vs_note,  # 批次 7：科目层取数(非BBQ*) 且 raw.Formula2=MXBData(...)
    ReconEngine._h_cashflow_by_name,  # 批次 9：现金流量表正文↔补充资料（按项目名，非 RowNum）
    ReconEngine._h_bbq_report,       # 批次 4：其余 BBQ*(...,3) 规则数据源缺失 → not_applicable
    ReconEngine._h_whitepaper_bare,  # 批次 5：白皮书裸标识符（无 BBQ*/MXBData）族
    ReconEngine._h_arith_mixed,      # 批次 8：任一侧含顶层算术（BBQ*/科目/MXBData 混合）——兜底
)
