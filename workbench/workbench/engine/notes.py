# -*- coding: utf-8 -*-
"""附注自动生成引擎（eCPA 附注体系复刻）。

背景
----
eCPA 的"附注"由报表模板 XML 中的 ``<NotesToReport>`` 节点定义：每个节点带
``KeyID``（层级编码）、``Caption``（标题）、``AuditItem``（挂接的审计事项）、
``HeadNoteDef``（正文模板，可内嵌取数占位符 ``{BBQMA(货币资金)}``）、
``FootNoteDef``（标准披露话术）与 ``OtherSet``（排版）。

本模块把这些节点从逆向资产（``02_extracted/sstemplate/report-notes-all.json``）
导入为规则包 ``workbench/rules/notes_templates.json``，并提供**确定性**渲染：
占位符一律走已实现的取数 DSL 求值，任何无法求值的占位符都**显式记录**，
绝不静默留空或编造数值。

设计约束
--------
- 只读：不修改账套与规则资产以外任何文件。
- 确定性：同一账套 + 同一模板 → 同一输出（无随机、无时间戳参与数值）。
- 可溯源：每个节点记录值来源（DSL 表达式、命中的报表项目、是否含 include）。
"""

from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Optional

from workbench.engine.statements.invariants import check_subtotal

__all__ = [
    "NotesError",
    "NotesTemplateError",
    "NotesNode",
    "NotesTemplate",
    "ResolvedNote",
    "NotesDocument",
    "NotesGenerator",
    "DEFAULT_NOTES_RULES",
    "load_notes_templates",
    "normalize_expr",
    "check_note_subtotal",
    "note_roll_forward",
    "generate_note_checks",
]

# 默认规则包路径（workbench/rules/notes_templates.json）
DEFAULT_NOTES_RULES = Path(__file__).resolve().parent.parent / "rules" / "notes_templates.json"

# 占位符：{函数名(参数...)}，函数名限 eCPA 取数 DSL 命名空间
_PLACEHOLDER_RE = re.compile(r"\{([A-Za-z][A-Za-z0-9_]*\s*\([^{}]*\))\}")
# include 指令：@include "路径"
#: 无参数函数调用（模板缺陷的典型形态：BBQMA()）
_EMPTY_CALL_RE = re.compile(r"^[A-Za-z_]\w*\s*\(\s*\)$")
#: 函数名 + 括号内实参
_FUNC_CALL_RE = re.compile(r"^([A-Za-z_]\w*)\s*\((.*)\)$", re.S)

#: 附注检查默认容差（元）
_NOTE_TOLERANCE = 0.01
#: 附注行标签列（与报表不变量一致的 ``项目``）
_NOTE_LABEL_COLUMN = "项目"
_NOTE_ROLLFORWARD_MISSING = "NOTE_ROLLFORWARD_INPUT_MISSING"
_NOTE_ROLLFORWARD_FIELDS = ("opening", "increase", "decrease", "closing")


def _note_records(rows: Any) -> list[dict]:
    """把 ``DataFrame`` 或行序列统一成 ``list[dict]``。"""
    if rows is None:
        return []
    if hasattr(rows, "to_dict"):
        return [row for row in rows.to_dict("records") if isinstance(row, dict)]
    return [row for row in rows if isinstance(row, dict)]


def _note_amount(value: Any) -> Optional[float]:
    """取金额；``None``/``NaN``/非数值返回 ``None``（不当作 0）。"""
    if value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if math.isnan(number) or math.isinf(number):
        return None
    return number


def check_note_subtotal(rows: Any, total_label: str, item_labels: Iterable[Any],
                        amount_column: str, tolerance: float = _NOTE_TOLERANCE) -> dict:
    """附注小计检查：合计行 == Σ子项，口径直接复用报表不变量 ``check_subtotal``。

    ``rows`` 支持 ``DataFrame`` 或 ``list[dict]``，标签列为 ``项目``；
    ``item_labels`` 可传 ``["货币资金", ...]`` 或 ``[("减：累计折旧", -1), ...]``。
    合计行或子项缺失/金额为空时返回 ``not_applicable`` +
    ``skip_reason_code="STATEMENT_ITEM_MISSING"``，不以 0 补齐。
    """
    labels = [str(item) for item in item_labels or []]
    result = check_subtotal(rows, total_label, item_labels, amount_column, tolerance)
    return {
        "kind": "subtotal",
        "label": str(total_label),
        "total_label": str(total_label),
        "amount_column": str(amount_column),
        "item_labels": labels,
        **result,
    }


def note_roll_forward(opening: Any, increase: Any, decrease: Any, closing: Any,
                      *, tolerance: float = _NOTE_TOLERANCE) -> dict:
    """附注滚动检查：``期末 == 期初 + 本期增加 − 本期减少``。

    任一金额缺失（``None``/``NaN``/非数值）返回 ``not_applicable`` +
    ``skip_reason_code="NOTE_ROLLFORWARD_INPUT_MISSING"``，绝不把缺失当 0。
    """
    values = {
        "opening": _note_amount(opening),
        "increase": _note_amount(increase),
        "decrease": _note_amount(decrease),
        "closing": _note_amount(closing),
    }
    missing = [field for field, value in values.items() if value is None]
    if missing:
        return {
            "kind": "rollforward",
            "status": "not_applicable",
            "skip_reason_code": _NOTE_ROLLFORWARD_MISSING,
            "missing_inputs": missing,
            "expected": None,
            "actual": None,
            "diff": None,
            "passed": False,
        }
    expected = round(values["opening"] + values["increase"] - values["decrease"], 2)
    actual = round(values["closing"], 2)
    diff = round(actual - expected, 2)
    return {
        "kind": "rollforward",
        "status": "executed",
        "expected": expected,
        "actual": actual,
        "diff": diff,
        "passed": abs(diff) <= float(tolerance),
    }


def generate_note_checks(note_rows: Any, specs: Iterable[dict]) -> list[dict]:
    """按声明式 ``specs`` 逐条生成附注检查，只检查声明项。

    ``specs`` 每条为一个 ``dict``，格式：

    * 小计：``{"kind": "subtotal", "label": ..., "total_label": ...,
      "item_labels": [...], "amount_column": ..., "tolerance": 0.01}``
    * 滚动：``{"kind": "rollforward", "label": ..., "row_label": ...,
      "fields": {"opening": "期初余额", "increase": "本期增加",
      "decrease": "本期减少", "closing": "期末余额"}, "tolerance": 0.01}``；
      ``row_label`` 缺省取 ``label``，在 ``note_rows`` 中按 ``项目`` 定位金额。

    返回可直接 JSON 序列化的 ``list[dict]``；未出现在 ``specs`` 中的附注行不检查。
    """
    records = _note_records(note_rows)
    checks: list[dict] = []
    for spec in specs or []:
        if not isinstance(spec, dict):
            continue
        kind = str(spec.get("kind") or "")
        tolerance = float(spec.get("tolerance", _NOTE_TOLERANCE))
        if kind == "subtotal":
            label = str(spec.get("label") or spec.get("total_label") or "")
            result = check_note_subtotal(
                records,
                str(spec.get("total_label") or label),
                spec.get("item_labels") or [],
                str(spec.get("amount_column") or "期末余额"),
                tolerance,
            )
            result["label"] = label
        elif kind == "rollforward":
            label = str(spec.get("label") or spec.get("row_label") or "")
            row_label = str(spec.get("row_label") or label)
            fields = spec.get("fields") or {}
            row = next(
                (r for r in records if str(r.get(_NOTE_LABEL_COLUMN)) == row_label), None)
            amounts = {
                field: _note_amount((row or {}).get(str(fields.get(field) or "")))
                for field in _NOTE_ROLLFORWARD_FIELDS
            }
            result = note_roll_forward(
                amounts["opening"], amounts["increase"],
                amounts["decrease"], amounts["closing"], tolerance=tolerance)
            result["label"] = label
            result["row_label"] = row_label
        else:
            raise ValueError(f"未知的附注检查类型：{kind!r}")
        checks.append(result)
    return checks


_INCLUDE_RE = re.compile(r'@include\s+"([^"]+)"')
# 数字千分位
_NUM_FMT = "{:,.2f}"


class NotesError(RuntimeError):
    """附注引擎异常基类。"""


class NotesTemplateError(NotesError):
    """模板规则包缺失 / 结构非法。"""


# --------------------------------------------------------------------------- #
# 数据模型
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class NotesNode:
    """一个附注节点（对应 eCPA ``<Notes .../>``）。"""

    key_id: str
    caption: str
    audit_item: str = ""
    make: bool = False
    generate: bool = False
    head: str = ""
    foot: str = ""
    other_set: str = ""
    children: tuple["NotesNode", ...] = ()

    @property
    def depth(self) -> int:
        """层级深度（由 KeyID 长度推断：000=1 层、500001=2 层…）。"""
        return max(1, len(self.key_id) // 3)

    @property
    def is_group(self) -> bool:
        """是否是仅作分组的标题节点（无正文、无脚注、不生成）。"""
        return not self.head and not self.foot


@dataclass(frozen=True)
class NotesTemplate:
    """一套报表模板的附注定义。"""

    template_id: str
    source: str = ""
    from_template: str = ""
    nodes: tuple[NotesNode, ...] = ()

    def flatten(self) -> list[NotesNode]:
        """按 KeyID 顺序展平（含子节点）。"""

        def _walk(items: Iterable[NotesNode]) -> list[NotesNode]:
            out: list[NotesNode] = []
            for n in items:
                out.append(n)
                out.extend(_walk(n.children))
            return out

        return _walk(self.nodes)


@dataclass
class ResolvedNote:
    """渲染结果中的单个节点。"""

    key_id: str
    caption: str
    audit_item: str
    depth: int
    head: str
    foot: str
    unresolved: list[str] = field(default_factory=list)
    #: 与 ``unresolved`` 一一对应的原因分类：
    #: ``template_defect``（模板本身缺陷，如 BBQMA() 无参数）/
    #: ``not_separately_reported``（该制度报表未单列，已并入其它行）/
    #: ``data_unavailable``（缺数据源/项目名不匹配）
    unresolved_reasons: list[str] = field(default_factory=list)
    includes: list[str] = field(default_factory=list)
    value_count: int = 0

    @property
    def ok(self) -> bool:
        return not self.unresolved


@dataclass
class NotesDocument:
    """附注渲染文档。"""

    template_id: str
    ledger_summary: dict[str, Any]
    notes: list[ResolvedNote]
    warnings: list[str] = field(default_factory=list)

    @property
    def resolved_count(self) -> int:
        return sum(1 for n in self.notes if n.ok)

    @property
    def unresolved_count(self) -> int:
        return sum(1 for n in self.notes if not n.ok)

    @property
    def total_placeholders(self) -> int:
        return sum(n.value_count for n in self.notes)

    @property
    def unresolved_by_reason(self) -> dict[str, int]:
        """未解析按原因计数：只有 ``template_defect`` 才是需要改模板的真缺陷。"""
        out: dict[str, int] = {}
        for note in self.notes:
            for reason in note.unresolved_reasons:
                out[reason] = out.get(reason, 0) + 1
        return out

    def to_markdown(self, *, title: Optional[str] = None) -> str:
        """渲染为 Markdown（可直接转 docx / 供人工复核）。"""
        lines: list[str] = []
        heading = title or f"财务报表附注（{self.template_id}）"
        lines.append(f"# {heading}")
        lines.append("")
        stats = self.unresolved_by_reason
        lines.append(
            f"> 模板来源：{self.template_id}　·　附注节点 {len(self.notes)} 个　·　"
            f"取数占位符 {self.total_placeholders} 处　·　"
            f"未解析 {self.unresolved_count}"
            f"（模板缺陷 {stats.get('template_defect', 0)}"
            f" / 未单列 {stats.get('not_separately_reported', 0)}"
            f" / 不可用 {stats.get('data_unavailable', 0)}）"
        )
        lines.append("")
        for note in self.notes:
            if note.caption:
                level = min(6, max(2, note.depth + 1))
                lines.append(f"{'#' * level} {note.caption}")
                lines.append("")
            if note.head:
                lines.append(note.head.strip())
                lines.append("")
            if note.foot:
                lines.append(note.foot.strip())
                lines.append("")
            if note.unresolved:
                # 按原因分类措辞：模板缺陷需改模板、未单列无需处理、取数不可用需补数据
                if note.unresolved_reasons and len(note.unresolved_reasons) == len(note.unresolved):
                    pairs = zip(note.unresolved, note.unresolved_reasons)
                else:  # 兜底：原因缺失时退回通栏措辞，绝不隐藏未解析
                    pairs = ((expr, "") for expr in note.unresolved)
                for expr, reason in pairs:
                    lines.append(f"> {_REASON_TEXT.get(reason, '⚠️ 未解析取数占位符')}：`{expr}`")
                lines.append("")
            if note.includes:
                for inc in note.includes:
                    lines.append(f"> 📎 引用文件：`{inc}`")
                lines.append("")
        if self.warnings:
            lines.append("---")
            lines.append("")
            lines.append("## 渲染告警")
            lines.append("")
            for w in self.warnings:
                lines.append(f"- {w}")
            lines.append("")
        return "\n".join(lines).rstrip() + "\n"

    def to_dict(self) -> dict[str, Any]:
        return {
            "template_id": self.template_id,
            "ledger_summary": self.ledger_summary,
            "stats": {
                "notes": len(self.notes),
                "resolved": self.resolved_count,
                "unresolved": self.unresolved_count,
                # 按原因分项：只有 template_defect 才是需要改模板的真缺陷
                "unresolved_by_reason": dict(self.unresolved_by_reason),
                "placeholders": self.total_placeholders,
            },
            "warnings": list(self.warnings),
            "notes": [
                {
                    "key_id": n.key_id,
                    "caption": n.caption,
                    "audit_item": n.audit_item,
                    "depth": n.depth,
                    "head": n.head,
                    "foot": n.foot,
                    "unresolved": list(n.unresolved),
                    "unresolved_reasons": list(n.unresolved_reasons),
                    "includes": list(n.includes),
                    "value_count": n.value_count,
                }
                for n in self.notes
            ],
        }


# --------------------------------------------------------------------------- #
# 规则包加载与树构建
# --------------------------------------------------------------------------- #
def _build_tree(flat: list[dict[str, Any]]) -> tuple[NotesNode, ...]:
    """把扁平节点按 KeyID 前缀关系搭成树（父 = 最长的严格前缀）。"""
    items = sorted(flat, key=lambda n: str(n.get("keyID") or n.get("key_id") or ""))
    by_id: dict[str, dict[str, Any]] = {}
    for n in items:
        kid = str(n.get("keyID") or n.get("key_id") or "").strip()
        if kid:
            by_id[kid] = n

    children: dict[str, list[str]] = {k: [] for k in by_id}
    roots: list[str] = []
    for kid in by_id:
        parent = ""
        for candidate in by_id:
            if candidate != kid and kid.startswith(candidate) and len(candidate) > len(parent):
                parent = candidate
        if parent:
            children[parent].append(kid)
        else:
            roots.append(kid)

    def _make(kid: str) -> NotesNode:
        raw = by_id[kid]
        raw_head = raw.get("HeadNoteDef", raw.get("head", "")) or ""
        raw_foot = raw.get("FootNoteDef", raw.get("foot", "")) or ""
        # 资产里 XML 属性转义（&quot;）需还原
        raw_head = raw_head.replace("&quot;", '"').replace("&amp;", "&")
        raw_foot = raw_foot.replace("&quot;", '"').replace("&amp;", "&")
        return NotesNode(
            key_id=kid,
            caption=(raw.get("Caption", raw.get("caption", "")) or "").strip(),
            audit_item=(raw.get("AuditItem", raw.get("audit_item", "")) or "").strip(),
            make=bool(raw.get("make", raw.get("MakeFlag", False))),
            generate=bool(raw.get("generate", raw.get("Generate", False))),
            head=raw_head,
            foot=raw_foot,
            other_set=(raw.get("OtherSet", raw.get("other_set", "")) or "").strip(),
            children=tuple(_make(c) for c in sorted(children[kid])),
        )

    return tuple(_make(r) for r in sorted(roots))


def load_notes_templates(path: str | Path | None = None) -> list[NotesTemplate]:
    """加载附注模板规则包。

    :raises NotesTemplateError: 文件不存在或结构非法。
    """
    p = Path(path) if path else DEFAULT_NOTES_RULES
    if not p.exists():
        raise NotesTemplateError(
            f"附注模板规则包不存在：{p}。"
            "请先运行 `python scripts/import_notes_templates.py` 生成。"
        )
    try:
        raw = json.loads(p.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:  # pragma: no cover - 损坏文件
        raise NotesTemplateError(f"附注模板规则包 JSON 解析失败：{p}（{exc}）") from exc

    items = raw.get("templates") if isinstance(raw, dict) else raw
    if not isinstance(items, list):
        raise NotesTemplateError(f"附注模板规则包结构非法（缺少 templates 数组）：{p}")

    out: list[NotesTemplate] = []
    for t in items:
        if not isinstance(t, dict):
            continue
        notes = t.get("notes") or []
        out.append(
            NotesTemplate(
                template_id=str(t.get("id") or t.get("template") or "").strip(),
                source=str(t.get("source") or t.get("file") or ""),
                from_template=str(t.get("from_template") or t.get("fromReportTemplate") or ""),
                nodes=_build_tree([n for n in notes if isinstance(n, dict)]),
            )
        )
    if not out:
        raise NotesTemplateError(f"附注模板规则包中没有可用模板：{p}")
    return out


#: 会计制度 → 附注模板 id（规则包内实际存在的两套：企业会计制度 / 2006 企业会计准则）
_NOTES_TEMPLATE_BY_SYSTEM: dict[str, str] = {
    "企业会计制度科目": "企业会计制度报表",
    "工业企业会计制度": "企业会计制度报表",
    "商品流通会计制度": "企业会计制度报表",
    "施工企业会计制度": "企业会计制度报表",
    "农业企业会计制度": "企业会计制度报表",
    "企业会计准则": "2006企业会计准则报表",
    "小企业会计准则": "2006企业会计准则报表",
}

#: 未解析原因 → 面向审计人员的措辞（决定"要不要改模板"）
_REASON_TEXT: dict[str, str] = {
    "template_defect": "⚠️ 模板缺陷（eCPA 原版模板问题，需补模板）",
    "not_separately_reported": "ℹ️ 该制度报表未单列（已并入相关行，按净额列示）",
    "data_unavailable": "⚠️ 取数不可用（缺数据源或项目名不匹配）",
}

# --------------------------------------------------------------------------- #
# 生成器
# --------------------------------------------------------------------------- #
class NotesGenerator:
    """把账套数据渲染为附注文档。"""

    def __init__(
        self,
        *,
        ledger: Any,
        templates: list[NotesTemplate],
        functions: dict[str, Any],
        env: Any,
        ledger_summary: Optional[dict[str, Any]] = None,
        warnings: Optional[list[str]] = None,
        system: Optional[str] = None,
    ) -> None:
        self._ledger = ledger
        self._templates = templates
        self._functions = functions
        self._env = env
        self._summary = ledger_summary or {}
        self._warnings = list(warnings or [])
        self._system = system or ""

    # -- 构造 -------------------------------------------------------------- #
    @classmethod
    def from_ledger(
        cls,
        ledger: Any,
        *,
        rules_path: str | Path | None = None,
        use_adjusted: bool = False,
        current_period: int = 12,
        workpaper_view: Any = None,
        system: str | None = None,
    ) -> "NotesGenerator":
        """从 :class:`~workbench.data.models.LedgerData` 构造生成器。

        占位符求值复用既有的取数 DSL 引擎（``register_all``），因此附注数值与
        试算表 / 底稿 / 勾稽使用**同一套取值语义**，不会出现口径分叉。

        ``system``：会计制度名。无 ``TrialBalance`` 的账套（如 ``.ecpa``）必须传入，
        否则报表族取数会按自动识别制度回退，项目名对不上会导致大面积未解析。
        """
        from workbench.engine.dsl.functions import register_all
        from workbench.engine.dsl.parser import EvalEnv
        from workbench.engine.ledger import LedgerView

        view = LedgerView.from_ledger(ledger)
        functions = register_all(
            view,
            ledger,
            use_adjusted=use_adjusted,
            current_period=current_period,
            workpaper_view=workpaper_view,
            system=system,
        )
        env = EvalEnv(functions=functions)

        summary: dict[str, Any] = {}
        try:
            summary = dict(ledger.summary())
        except Exception:  # pragma: no cover - 非标准 ledger 对象
            summary = {}

        resolved_system = system
        resolve_note = ""
        if resolved_system is None:
            try:
                from workbench.accounting_standard import detect_system

                decision = detect_system(ledger)
                resolved_system = decision.get("system")
                resolve_note = f"（制度自动裁决：{resolved_system}／依据 {decision.get('decided_by')}）"
            except Exception as exc:  # noqa: BLE001 - 裁决失败不阻断附注生成
                resolve_note = f"（制度自动裁决失败：{type(exc).__name__}）"

        # 制度一致性护栏：显式指定的附注制度若与报表裁决制度不同，报表项目名会对不上，
        # 附注将出现大面积未解析。此处**只告警不换模板**——静默改成别的制度会掩盖用户
        # 的显式意图，反而更难排查。
        conflict_note = ""
        if system is not None:
            try:
                from workbench.engine.financial_statements import resolve_template

                report_system = resolve_template(ledger).get("_system")
                if report_system and report_system != system:
                    conflict_note = (
                        f"附注制度 {system} 与报表裁决制度 {report_system} 不一致："
                        "报表项目名可能对不上，附注将出现未解析，请核对后统一制度"
                    )
            except Exception as exc:  # noqa: BLE001 - 一致性检查失败不阻断附注
                conflict_note = f"制度一致性检查失败：{type(exc).__name__}: {exc}"

        # 合并而不是覆盖：自动裁决告警与一致性告警都要留下
        initial_warnings: list[str] = []
        if resolve_note:
            initial_warnings.append(resolve_note)
        if conflict_note:
            initial_warnings.append(conflict_note)

        return cls(
            ledger=ledger,
            templates=load_notes_templates(rules_path),
            functions=functions,
            env=env,
            ledger_summary=summary,
            warnings=initial_warnings or None,
            system=resolved_system,
        )

    # -- 元信息 ------------------------------------------------------------ #
    def template_ids(self) -> list[str]:
        return [t.template_id for t in self._templates]

    def _pick(self, template_id: str | None) -> NotesTemplate:
        if not self._templates:
            raise NotesTemplateError("没有可用附注模板")
        if template_id is None:
            preferred = _NOTES_TEMPLATE_BY_SYSTEM.get(self._system or "")
            if preferred:
                for t in self._templates:
                    if t.template_id == preferred:
                        return t
            # 制度没有对应附注模板时退回「节点最多」，并留下告警（不静默）
            self._warnings.append(
                f"制度 {self._system or '未知'} 无对应附注模板，已退回节点最多的模板；"
                "报表项目名可能与附注项目名不一致"
            )
            return max(self._templates, key=lambda t: len(t.flatten()))
        for t in self._templates:
            if t.template_id == template_id:
                return t
        available = "、".join(self.template_ids()[:12])
        raise NotesTemplateError(f"未找到附注模板 {template_id!r}；可用：{available} …")

    # -- 渲染 -------------------------------------------------------------- #
    def render(self, template_id: str | None = None) -> NotesDocument:
        """渲染指定模板（缺省用节点最多的模板）。"""
        template = self._pick(template_id)
        notes: list[ResolvedNote] = []

        for node in template.flatten():
            head, head_unresolved, head_reasons, head_includes, head_count = self._render_text(node.head)
            foot, foot_unresolved, foot_reasons, foot_includes, foot_count = self._render_text(node.foot)
            notes.append(
                ResolvedNote(
                    key_id=node.key_id,
                    caption=node.caption,
                    audit_item=node.audit_item,
                    depth=node.depth,
                    head=head,
                    foot=foot,
                    unresolved=head_unresolved + foot_unresolved,
                    unresolved_reasons=head_reasons + foot_reasons,
                    includes=head_includes + foot_includes,
                    value_count=head_count + foot_count,
                )
            )

        warnings = list(self._warnings)
        unresolved_total = sum(len(n.unresolved) for n in notes)
        if unresolved_total:
            # 汇总行按原因分项，并与「制度不一致」告警语义区分（避免两句话重复说同一件事）：
            # - 有制度冲突时，明确提示"不一致可能是主因"，让读者知道先修制度而不是逐条补数据；
            # - 无冲突时，只说分项与处置口径。
            by_reason: dict[str, int] = {}
            for note in notes:
                for reason in note.unresolved_reasons:
                    by_reason[reason] = by_reason.get(reason, 0) + 1
            parts = (f"模板缺陷 {by_reason.get('template_defect', 0)}"
                     f" / 未单列 {by_reason.get('not_separately_reported', 0)}"
                     f" / 不可用 {by_reason.get('data_unavailable', 0)}")
            has_conflict = any("不一致" in w for w in warnings)
            tail = ("其中制度不一致可能是主因，请先统一制度后重算；" if has_conflict
                    else "仅「模板缺陷」需要改模板，其余可补映射或接受净额列示；")
            warnings.append(
                f"共 {unresolved_total} 处取数占位符未能解析（{parts}）。{tail}"
                "正文已按原因分别标注（⚠️/ℹ️），需人工复核。"
            )

        return NotesDocument(
            template_id=template.template_id,
            ledger_summary=self._summary,
            notes=notes,
            warnings=warnings,
        )

    # -- 内部：占位符求值 -------------------------------------------------- #
    def _render_text(self, text: str) -> tuple[str, list[str], list[str], list[str], int]:
        """渲染一段附注文本，返回 (结果, 未解析表达式, 未解析原因, include 列表, 求值处数)。"""
        if not text:
            return "", [], [], [], 0

        from workbench.engine.dsl.parser import parse_and_eval

        unresolved: list[str] = []
        reasons: list[str] = []
        includes: list[str] = []
        count = 0

        for inc in _INCLUDE_RE.findall(text):
            includes.append(inc)

        def _sub(match: re.Match[str]) -> str:
            nonlocal count
            expr = match.group(1).strip()
            value, ok, err = self._eval_placeholder(expr)
            if not ok:
                unresolved.append(expr)
                reasons.append(self._classify_unresolved(expr, err))
                return f"{{!{expr}!}}"
            count += 1
            return _fmt_value(value)

        rendered = _PLACEHOLDER_RE.sub(_sub, text)
        return rendered, unresolved, reasons, includes, count

    # -- 内部：单个占位符求值（含分号别名回退） ---------------------------- #
    def _eval_placeholder(self, expr: str) -> tuple[Any, bool]:
        """求值单个占位符。

        支持 eCPA 的**别名分隔符** ``;``：``BBQMA(股本;实收资本)`` 表示
        "先按「股本」取，取不到再按「实收资本」取"（模板为兼容不同准则科目名
        而写的候选列表）。按顺序尝试，全部失败才判定未解析。
        """
        from workbench.engine.dsl.parser import parse_and_eval

        last_err = ""
        try:
            return parse_and_eval(normalize_expr(expr), self._env), True, ""
        except Exception as exc:  # noqa: BLE001 - 需要把原因带给分类器
            last_err = f"{type(exc).__name__}: {exc}"

        m = _FUNC_CALL_RE.match(expr)
        if m and ";" in m.group(2):
            name, inner = m.group(1), m.group(2)
            for alt in inner.split(";"):
                cand = f"{name}({alt.strip()})"
                try:
                    return parse_and_eval(normalize_expr(cand), self._env), True, ""
                except Exception as exc:  # noqa: BLE001
                    last_err = f"{type(exc).__name__}: {exc}"
                    continue
        return None, False, last_err

    # -- 内部：未解析原因分类 ---------------------------------------------- #
    def _classify_unresolved(self, expr: str, err: str) -> str:
        """把未解析分成三类（决定「要不要改模板」，而不是笼统报错）。"""
        compact = (expr or "").strip()
        # ① 模板缺陷：函数调用没有参数（eCPA 原版模板就有这种条目）
        if _EMPTY_CALL_RE.match(compact):
            return "template_defect"
        # ② 该制度报表未单列：项目名被报表里某个更宽的行吸收（如 短期投资跌价准备 ⊂ 短期投资）
        token = _FUNC_CALL_RE.match(compact)
        if token:
            name = token.group(2).strip().strip('"\'')
            for alt in name.split(";"):
                alt = alt.strip().strip('"\'')
                if not alt:
                    continue
                hit = self._absorbed_by(alt)
                if hit:
                    return "not_separately_reported"
        # ③ 其余：缺数据源 / 项目名不匹配
        return "data_unavailable"

    def _absorbed_by(self, item: str) -> str:
        """若 item 是某个**更宽行名**的子概念（净额合并），返回该行名；否则空串。

        安全约定（本轮实测修正）：
        - 行名与 item **完全相同** 不算吸收——模板里有该行却取不到数，是取数问题
          （``data_unavailable``），不是「未单列」；早期版本把同名也算吸收，导致华泰
          账套 7 条里 6 条误判成 not_separately_reported；
        - 较短一方至少 3 个字符，且必须互为前缀关系（``startswith``/``endswith``），
          避免「利润」「投资」这类泛词做任意子串匹配。
        """
        rows = self._statement_row_names()
        text = (item or "").strip()
        if len(text) < 3:
            return ""
        for cand in rows:
            row = (cand or "").strip()
            if not row or row == text:
                continue  # 同名不是吸收
            short, long_ = (row, text) if len(row) <= len(text) else (text, row)
            if len(short) < 3:
                continue
            if long_.startswith(short) or long_.endswith(short):
                return row
        return ""

    def _statement_row_names(self) -> list[str]:
        """当前制度报表模板里的行名（用于判断「是否被并入其它行」）。"""
        try:
            from workbench.engine.financial_statements import load_statement_template

            template = load_statement_template(system=self._system or None)
        except Exception:  # noqa: BLE001 - 取不到模板就不做并入判断
            return []
        names: list[str] = []
        for section in ("balance_sheet", "income_statement", "cash_flow"):
            block = template.get(section) or {}
            for row in block.get("rows") or []:
                name = row.get("name") or row.get("label") or ""
                if name:
                    names.append(str(name).strip())
        return names


def _fmt_value(value: Any) -> str:
    """数值格式化：金额千分位两位小数；非数值原样转字符串。"""
    if isinstance(value, bool):
        return "是" if value else "否"
    if isinstance(value, (int, float)):
        try:
            f = float(value)
        except (TypeError, ValueError):  # pragma: no cover
            return str(value)
        if f == int(f) and abs(f) >= 1:  # 整数金额去掉 .00 更贴近人工阅读习惯
            return f"{int(f):,}"
        return _NUM_FMT.format(f)
    return str(value)


# --------------------------------------------------------------------------- #
# 表达式规范化：eCPA 附注模板里的项目名**不带引号**
# --------------------------------------------------------------------------- #
_NAME_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_FUNC_CALL_RE = re.compile(r"^\s*([A-Za-z][A-Za-z0-9_]*)\s*\((.*)\)\s*$", re.S)
_QUOTED_RE = re.compile(r'^\s*"(?:[^"\\]|\\.)*"\s*$', re.S)
_NUMBER_RE = re.compile(r"^\s*-?\d+(?:\.\d+)?\s*$")
_BARE_WORD_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$|^[\u4e00-\u9fff][\u4e00-\u9fff\w]*$")


def _split_args(src: str) -> list[str]:
    """按顶层逗号切分函数实参（尊重引号与括号嵌套）。"""
    args: list[str] = []
    depth = 0
    in_str = False
    cur: list[str] = []
    for ch in src:
        if in_str:
            cur.append(ch)
            if ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
            cur.append(ch)
            continue
        if ch in "([":
            depth += 1
        elif ch in ")]":
            depth -= 1
        if ch == "," and depth == 0:
            args.append("".join(cur))
            cur = []
            continue
        cur.append(ch)
    args.append("".join(cur))
    return args


def _normalize_arg(arg: str) -> str:
    """规范化单个实参：裸项目名补引号；嵌套调用递归；引号/数字原样。"""
    s = arg.strip()
    if not s:
        return arg
    if _QUOTED_RE.match(s) or _NUMBER_RE.match(s):
        return s
    if "(" in s:
        return normalize_expr(s)
    if _BARE_WORD_RE.match(s):
        return f'"{s}"'
    return s


def normalize_expr(expr: str) -> str:
    """把附注模板中的裸项目名参数规范化为字符串字面量（扫描式，支持多处调用）。

    eCPA 附注正文写作 ``BBQMA(货币资金)``（**无引号**），而取数 DSL 词法要求
    字符串需引号包裹。本函数只做**实参层**的引号补全，不改运算符与嵌套结构：

    - ``BBQMA(货币资金)``                    → ``BBQMA("货币资金")``
    - ``BBQMA("货币资金")``                  → 原样
    - ``BBQMA(资产总计)/BBQMA(股东权益合计)``  → 两侧各自补引号
    - ``QMYEA(货币资金, 1)``                  → 仅裸词补引号，数字保留

    仅作用于附注渲染链路，不影响 DSL 解析器的全局语义。
    """
    if "(" not in expr:
        return expr
    out: list[str] = []
    i, n = 0, len(expr)
    while i < n:
        ch = expr[i]
        if ch == '"':  # 跳过字符串字面量
            j = i + 1
            while j < n and expr[j] != '"':
                if expr[j] == "\\":
                    j += 1
                j += 1
            out.append(expr[i : j + 1])
            i = j + 1
            continue
        m = _NAME_RE.match(expr, i)
        if m:
            name = m.group(0)
            k = m.end()
            while k < n and expr[k] == " ":
                k += 1
            if k < n and expr[k] == "(":
                depth, j = 0, k
                while j < n:
                    if expr[j] == "(":
                        depth += 1
                    elif expr[j] == ")":
                        depth -= 1
                        if depth == 0:
                            break
                    j += 1
                if j < n:
                    inner = expr[k + 1 : j]
                    fixed = ", ".join(_normalize_arg(a) for a in _split_args(inner))
                    out.append(f"{name}({fixed})")
                    i = j + 1
                    continue
            out.append(name)
            i = m.end()
            continue
        out.append(ch)
        i += 1
    return "".join(out)
