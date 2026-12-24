# -*- coding: utf-8 -*-
"""报表模板缺项 → **AI 协助新建底稿草案**（用户口径：不做科目映射）。

背景（为什么需要本模块）
------------------------
底稿库 ``CheckFormula`` 中存在这样的勾稽规则：左侧报表项目（如「其他应交款」）在本账套
``TrialBalance`` 里**没有对应行**。此前两种做法都不合适：

* 映射到「应交税费」的某个子项 → 会重复计算，且掩盖"报表未列示"的事实；
* 直接按 0 处理 → 把"缺项"伪装成"通过"。

用户确认的口径是：**当报表模板本身没有该项目时，调用 AI 协助新建底稿**，由审计师复核后补编。

安全约定（硬约束）
------------------
1. **只产出草案**：不写账套、不改源文件；所有金额列一律留空并标注"待填列"，**绝不编造数字**；
2. **LLM 未配置密钥时**（``LLMClient.is_mock``）不假装推理：改为**按证据生成确定性骨架**
   （结论、依据、待确认问题均来自实测数据与准则条款），并显式标注 ``llm_mode="mock-fallback"``；
3. 每份草案必须携带**证据清单**（规则原文 / 报表侧有无 / 底稿侧现状 / 准则依据），
   便于审计师复核与归档。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Optional

import pandas as pd
from pydantic import BaseModel, Field

__all__ = [
    "DraftRegion",
    "GapWorkpaperDraft",
    "find_missing_report_items",
    "build_draft",
    "export_drafts",
]


class DraftRegion(BaseModel):
    """底稿草案的一个命名区域。"""

    name: str = Field(description="区域名（如 其他应交款期初）")
    source: str = Field(default="", description="取数来源（报表项目 / 科目 / 底稿）")
    period: str = Field(default="", description="期间口径：期初/期末/本期/审定")
    formula: str = Field(default="", description="建议取数式（可为空，金额不得编造）")
    note: str = Field(default="")


class GapWorkpaperDraft(BaseModel):
    """一份"缺项底稿"草案。"""

    workpaper_name: str = Field(description="建议新建的底稿名称")
    audit_item: str = Field(default="", description="归属审计项目")
    index_no: str = Field(default="", description="建议索引号")
    purpose: str = Field(default="", description="该底稿的审计目的")
    regions: list[DraftRegion] = Field(default_factory=list)
    programs: list[str] = Field(default_factory=list, description="建议审计程序")
    audit_notes: list[str] = Field(default_factory=list, description="审计说明要点（占位，不代写结论）")
    basis: list[str] = Field(default_factory=list, description="准则 / 制度依据")
    open_questions: list[str] = Field(default_factory=list, description="需人工确认的问题")
    llm_mode: str = Field(default="", description="real / mock-fallback")


#: 勾稽规则里可能出现的取数函数 → 报表编号（用于判定"哪张报表缺项"）
_REPORT_NAME = {1: "资产负债表", 2: "利润表", 3: "现金流量表"}


def _report_of(engine: Any, node: Any) -> Optional[int]:
    """规则里显式给出的报表编号；未给出返回 ``None``（表示按项目名跨报表匹配）。"""
    number = engine._report_number(node)  # noqa: SLF001 - 复用同一解析口径
    return int(number) if number in _REPORT_NAME else None


def find_missing_report_items(ledger: Any) -> list[dict]:
    """扫描现场规则，找出**报表侧无法取数**的项目，按项目分组返回。

    判定与执行器同口径：``BBQ*(项目[, 报表号])`` 经别名归一后，在 ``TrialBalance``
    精确匹配（``ReportItemName``/``Item``）不到即视为缺项。

    返回每项：``{item, report, report_name, rules:[{id,message,formula,formula2}], count}``。
    """
    from workbench.engine.bridge import CrossSystemBridge
    from workbench.engine.ledger import LedgerView
    from workbench.engine.recon.executor import BBQ_FUNC_COLUMN, ReconEngine

    rules = CrossSystemBridge(check=ledger, workpaper=ledger).live_rules()
    engine = ReconEngine(ledger, LedgerView.from_ledger(ledger), rules)
    groups: dict[tuple[str, int], dict] = {}
    for rule in rules:
        raw = rule.get("raw") or {}
        node = engine._parse_call(str(raw.get("Formula") or ""))  # noqa: SLF001
        if node is None or node.name not in BBQ_FUNC_COLUMN or not node.args:
            continue
        item = engine._arg_text(node.args[0])  # noqa: SLF001
        if not item:
            continue
        report = _report_of(engine, node)
        if engine._tb_row(engine._resolve_report_item(item), report) is not None:  # noqa: SLF001
            continue
        key = (str(item), report)
        entry = groups.setdefault(key, {
            "item": str(item), "report": report,
            "report_name": _REPORT_NAME.get(report, "未指定（按项目名跨报表匹配）"),
            "rules": [], "count": 0,
        })
        entry["rules"].append({
            "id": str(rule.get("rule_id", "")).replace("ECPA-", ""),
            "message": str(rule.get("name", "")),
            "formula": str(raw.get("Formula") or ""),
            "formula2": str(raw.get("Formula2") or ""),
        })
        entry["count"] += 1
    return sorted(groups.values(), key=lambda item: (-item["count"], item["item"]))


def _report_side_evidence(ledger: Any, item: str, report: Optional[int]) -> list[str]:
    """报表侧证据：缺项 + 现有相近项目（供审计师判断是否真的缺行）。"""
    tb = getattr(ledger, "trial_balance", None)
    if tb is None or len(tb) == 0 or "ReportItemName" not in tb.columns:
        return ["无 TrialBalance 数据"]
    subset = tb if report is None else tb[tb["TypeID"] == report]
    names = [str(n) for n in subset["ReportItemName"].dropna().tolist()]
    similar = [n for n in names if item[:2] and item[:2] in n][:8]
    where = _REPORT_NAME.get(report, "全部报表") if report is not None else "全部报表"
    lines = [f"{where}共 {len(names)} 个项目，**确无**「{item}」"]
    if similar:
        lines.append("现有相近项目：" + "、".join(similar))
    return lines


def _workpaper_side_evidence(ledger: Any, item: str) -> list[str]:
    """底稿侧证据：是否已有底稿/区域、以及其中的取值。"""
    from workbench.engine.workpaper import WorkpaperView

    view = WorkpaperView.from_ledger(ledger)
    lines: list[str] = []
    for cand in view.resolve_workpaper(item):
        if cand["tier"] > 2:
            continue
        regions = view._regions.get(cand["id"], {})  # noqa: SLF001
        lines.append(f"已有底稿 {cand['name']}（ID {cand['id']}，定位方式 {cand['via']}），"
                     f"命名区域 {len(regions)} 个")
        for name, value in sorted(regions.items())[:12]:
            lines.append(f"· 区域 {name} = {value}")
    if not lines:
        lines.append(f"未找到与「{item}」对应的底稿（需新建）")
    # 科目层：**按完整项目名**匹配（用前两字会误纳"其他应收款"等无关科目）
    balances = getattr(ledger, "balances", None)
    if balances is not None and "AccountName" in getattr(balances, "columns", []):
        hit = balances[balances["AccountName"].astype(str).str.contains(str(item), na=False)]
        if hit.empty:
            lines.append(f"科目表中亦无名称含「{item}」的科目")
        for rec in hit.head(5).to_dict("records"):
            lines.append(f"科目 {rec.get('AccountCode')} {rec.get('AccountName')}："
                         f"期初 {rec.get('QCYE')} / 期末 {rec.get('QMYE')}")
    return lines


def _standard_basis(item: str) -> list[str]:
    """按会计准则/制度给出依据（只写与该类项目直接相关的条款口径）。"""
    if "其他应交款" in item:
        return [
            "《企业会计制度》（2001）资产负债表列有「其他应交款」项目；"
            "《企业会计准则》（2006 及后续修订）与《小企业会计准则》（财会〔2011〕17号）"
            "资产负债表**不再单列**「其他应交款」，相关余额并入「应交税费」列示。",
            "白皮书 附录I《财务报表附注撰写参考》：附注按报表项目逐项披露，"
            "报表无此行时附注亦不单列。",
        ]
    return []


def _deterministic_draft(ledger: Any, group: dict) -> GapWorkpaperDraft:
    """无 LLM 时的**证据驱动骨架**（不编造金额，金额列留空待填列）。"""
    item = group["item"]
    return GapWorkpaperDraft(
        workpaper_name=f"{item}底稿（新建草案）",
        audit_item=item,
        index_no="待定",
        purpose=f"覆盖「{item}」的确认、计量与列报；本账套报表模板无对应行，需先确认是否应列示。",
        regions=[
            DraftRegion(name=f"{item}期初余额", source="科目余额/报表项目", period="期初",
                        formula="", note="待填列"),
            DraftRegion(name=f"{item}期末余额", source="科目余额/报表项目", period="期末",
                        formula="", note="待填列"),
            DraftRegion(name=f"{item}期初审定数", source="审定数", period="期初审定",
                        formula="", note="待填列"),
            DraftRegion(name=f"{item}期末审定数", source="审定数", period="期末审定",
                        formula="", note="待填列"),
        ],
        programs=[
            "取得该项目的明细构成，核对至总账、明细账与报表列示；",
            "检查该项目所依据的合同、批复或计算表，评价确认与计量是否恰当；",
            "检查报表列报与附注披露是否符合所适用会计准则/会计制度；",
            "如报表模板无此行，评价是否应并入其他报表项目列示并在附注披露。",
        ],
        audit_notes=["（占位）按项目实际情况填写审计说明；本草案不代写结论。"],
        basis=_standard_basis(item),
        open_questions=[
            f"本账套适用《企业会计准则》/《企业会计制度》/《小企业会计准则》中的哪一套？"
            f"决定「{item}」是否需要单列。",
            f"若无需单列，「{item}」应并入哪个报表项目（如「应交税费」）？请指定归属。",
            "该项目是否需要新建底稿，或并入现有底稿的某个区域？",
        ],
        llm_mode="mock-fallback",
    )


def build_draft(ledger: Any, group: dict, client: Any = None) -> GapWorkpaperDraft:
    """为单个缺项生成底稿草案：**优先调用 LLM**；无密钥时退回确定性骨架。"""
    item = group["item"]
    evidence = {
        "缺失项目": item,
        "所在报表": group["report_name"],
        "触发规则": group["rules"],
        "报表侧证据": _report_side_evidence(ledger, item, group["report"]),
        "底稿侧证据": _workpaper_side_evidence(ledger, item),
        "准则依据": _standard_basis(item),
    }
    if client is None:
        from workbench.agents.llm import build_llm_client

        client = build_llm_client()
    if getattr(client, "is_mock", True):
        draft = _deterministic_draft(ledger, group)
        draft.open_questions = [f"[证据] {line}" for line in evidence["报表侧证据"]] + draft.open_questions
        return draft

    messages = [
        {"role": "system",
         "content": ("你是会计师事务所的审计项目经理。请根据给定证据，为「报表模板缺项」设计一份"
                     "**新建底稿草案**。硬性要求：①不得编造任何金额，金额一律留空并写「待填列」；"
                     "②每个区域须给出取数来源；③必须引用证据中的准则/制度依据；"
                     "④把无法确定的事项写入 open_questions，不要替审计师下结论。")},
        {"role": "user", "content": json.dumps(evidence, ensure_ascii=False, indent=1)},
    ]
    draft = client.chat_json(messages, schema=GapWorkpaperDraft)
    draft.llm_mode = "real"
    return draft


def export_drafts(drafts: list[GapWorkpaperDraft], out_dir: str | Path) -> list[Path]:
    """把草案导出为 Excel（每份一个工作簿；无 openpyxl 时降级 CSV）。"""
    target = Path(out_dir)
    target.mkdir(parents=True, exist_ok=True)
    paths: list[Path] = []
    try:
        import openpyxl  # noqa: F401
    except ImportError:  # pragma: no cover - 取决于环境
        for draft in drafts:
            path = target / f"{_safe_name(draft.workpaper_name)}.csv"
            pd.DataFrame([{"项目": "说明", "内容": draft.purpose}]).to_csv(
                path, index=False, encoding="utf-8-sig")
            paths.append(path)
        return paths

    import openpyxl

    for draft in drafts:
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "底稿草案"
        ws.append(["底稿草案（AI 协助生成，须人工复核）"])
        ws.append(["底稿名称", draft.workpaper_name])
        ws.append(["审计项目", draft.audit_item])
        ws.append(["建议索引号", draft.index_no])
        ws.append(["审计目的", draft.purpose])
        ws.append(["生成方式", draft.llm_mode])
        ws.append([])
        ws.append(["区域名", "取数来源", "期间", "建议取数式", "备注"])
        for region in draft.regions:
            ws.append([region.name, region.source, region.period, region.formula, region.note])
        ws.append([])
        ws.append(["建议审计程序"])
        for program in draft.programs:
            ws.append([program])
        ws.append([])
        ws.append(["审计说明要点"])
        for note in draft.audit_notes:
            ws.append([note])
        ws.append([])
        ws.append(["准则 / 制度依据"])
        for line in draft.basis:
            ws.append([line])
        ws.append([])
        ws.append(["需人工确认"])
        for question in draft.open_questions:
            ws.append([question])
        path = target / f"{_safe_name(draft.workpaper_name)}.xlsx"
        wb.save(path)
        paths.append(path)
    return paths


def _safe_name(name: str) -> str:
    text = "".join(ch for ch in str(name) if ch not in '\\/:*?"<>|').strip() or "draft"
    return text[:80]
