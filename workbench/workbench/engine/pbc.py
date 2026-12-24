# -*- coding: utf-8 -*-
"""PBC 资料齐备性核查（对齐白皮书附录 A.2 资料核查指令库）。

用途
----
客户资料摄进 ``DocStore`` 后，按 A.2 的 20 个指令包逐项判断"是否已提供"，
输出可直接写进报告/底稿的齐备性结论与缺失清单。

匹配规则（确定性，可解释）
--------------------------
对每个指令包的 ``keywords``：
- 长度 ≥ 3 的关键词：在**文件名**或（可选）**正文前 2000 字**中命中即算；
- 长度 == 2 的关键词：只在**文件名**中命中才算（避免正文里"收入"造成误判）；
- 一份资料可命中多个指令包（如"应收账款明细表"同时支撑函证与账龄）。

**不猜测**：未命中即 ``missing``，并在 ``hint`` 中给出该指令包的核查步骤首条，
提示审计师应向客户索取什么。
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any, Iterable, Optional

__all__ = [
    "PbcError",
    "PbcMatch",
    "PbcItemResult",
    "PbcReport",
    "load_checklist",
    "evaluate",
    "summarize",
]

_RULES = Path(__file__).resolve().parent.parent / "rules" / "pbc_checklist.json"
_NAME_WEIGHT_LONG = 3      # 长关键词命中文件名
_NAME_WEIGHT_SHORT = 2     # 短关键词命中文件名
_TEXT_WEIGHT = 1           # 长关键词命中正文


class PbcError(RuntimeError):
    """PBC 清单缺失或结构非法。"""


@dataclass
class PbcMatch:
    doc_id: str
    name: str
    keyword: str
    via: str  # 文件名 / 正文


@dataclass
class PbcItemResult:
    id: str
    material: str
    priority: str
    subjects: str
    objective: str
    status: str  # provided / missing
    matches: list[PbcMatch] = field(default_factory=list)
    steps: list[str] = field(default_factory=list)
    abnormal: list[dict[str, str]] = field(default_factory=list)
    conclusion_template: str = ""
    output_workpaper: str = ""
    hint: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "material": self.material,
            "priority": self.priority,
            "subjects": self.subjects,
            "objective": self.objective,
            "status": self.status,
            "matches": [m.__dict__ for m in self.matches],
            "steps": self.steps,
            "abnormal": self.abnormal,
            "conclusion_template": self.conclusion_template,
            "output_workpaper": self.output_workpaper,
            "hint": self.hint,
        }


@dataclass
class PbcReport:
    items: list[PbcItemResult]
    total: int
    provided: int
    missing: int
    coverage: float
    by_priority: dict[str, dict[str, int]]
    warnings: list[str] = field(default_factory=list)
    #: ``evaluated`` = 已按证据库核查；``docs_not_ingested`` = 本次运行未摄取任何文档，
    #: 齐备性**未评估**（不得表述为「缺失」或「覆盖率 0」）。
    status: str = "evaluated"

    @property
    def missing_items(self) -> list[PbcItemResult]:
        return [x for x in self.items if x.status == "missing"]

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "total": self.total,
            "provided": self.provided,
            "missing": self.missing,
            "coverage": round(self.coverage, 4),
            "by_priority": self.by_priority,
            "warnings": self.warnings,
            "items": [x.to_dict() for x in self.items],
        }


@lru_cache(maxsize=1)
def load_checklist(path: str | Path | None = None) -> dict[str, Any]:
    target = Path(path) if path else _RULES
    if not target.is_file():
        raise PbcError(
            f"PBC 清单不存在：{target}。请运行 python scripts/build_pbc_checklist.py"
        )
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise PbcError(f"PBC 清单解析失败：{target}（{exc}）") from exc
    if not isinstance(data.get("items"), list):
        raise PbcError(f"PBC 清单结构非法（缺少 items）：{target}")
    return data


def _doc_has_text(doc: dict[str, Any]) -> bool:
    """文档是否抽取到文本（未提供 ``chars`` 的调用方按"有文本"处理）。"""
    if str(doc.get("quality") or "") == "empty":
        return False
    if "chars" in doc:
        return int(doc.get("chars") or 0) > 0
    return True


def _doc_text(store: Any, doc_id: str, limit: int = 2000) -> str:
    if store is None or not doc_id:
        return ""
    try:
        payload = store.get(doc_id)
    except Exception:  # noqa: BLE001
        return ""
    return str(payload.get("text") or "")[:limit]


def evaluate(
    docs: Iterable[dict[str, Any]],
    *,
    store: Any = None,
    read_text: bool = False,
    priorities: Optional[Iterable[str]] = None,
    checklist: Optional[dict[str, Any]] = None,
) -> PbcReport:
    """按 PBC 清单核查资料齐备性。

    :param docs: ``DocStore.list_docs()`` 的结果（含 ``doc_id`` / ``file_name``）
    :param store: 传入 ``DocStore`` 且 ``read_text=True`` 时，额外用正文匹配
    :param priorities: 只核查指定优先级（如 ``["P0","P1"]``）
    """
    data = checklist or load_checklist()
    wanted = {str(p).upper() for p in priorities} if priorities else None
    all_docs = [d for d in docs if isinstance(d, dict)]
    # 抽取文本为空的文档（quality=empty / chars=0）不计入「已提供」，但仍证明"已摄取"
    doc_list = [d for d in all_docs if _doc_has_text(d)]
    docs_ingested = bool(all_docs)

    results: list[PbcItemResult] = []
    warnings: list[str] = []

    for raw in data["items"]:
        if not isinstance(raw, dict):
            continue
        priority = str(raw.get("priority") or "P3").upper()
        if wanted and priority not in wanted:
            continue
        keywords = [str(k) for k in (raw.get("keywords") or []) if str(k).strip()]
        matches: list[PbcMatch] = []
        for doc in doc_list:
            did = str(doc.get("doc_id") or "")
            name = str(doc.get("file_name") or did)
            text = ""
            best: tuple[int, str, str] | None = None
            for kw in keywords:
                if len(kw) >= 3 and kw in name:
                    cand = (_NAME_WEIGHT_LONG, kw, "文件名")
                elif len(kw) == 2 and kw in name:
                    cand = (_NAME_WEIGHT_SHORT, kw, "文件名")
                else:
                    cand = None
                if cand and (best is None or cand[0] > best[0]):
                    best = cand
            if best is None and read_text and len(keywords):
                text = _doc_text(store, did)
                if text:
                    for kw in keywords:
                        if len(kw) >= 3 and kw in text:
                            best = (_TEXT_WEIGHT, kw, "正文")
                            break
            if best:
                matches.append(PbcMatch(doc_id=did, name=name, keyword=best[1], via=best[2]))

        status = "provided" if matches else "missing"
        steps = [str(s) for s in (raw.get("steps") or [])]
        results.append(
            PbcItemResult(
                id=str(raw.get("id") or ""),
                material=str(raw.get("material") or ""),
                priority=priority,
                subjects=str(raw.get("subjects") or ""),
                objective=str(raw.get("objective") or ""),
                status=status,
                matches=matches,
                steps=steps,
                abnormal=list(raw.get("abnormal") or []),
                conclusion_template=str(raw.get("conclusion_template") or ""),
                output_workpaper=str(raw.get("output_workpaper") or ""),
                hint=("" if matches else (steps[0] if steps else "请向客户索取该资料")),
            )
        )

    total = len(results)
    provided = sum(1 for r in results if r.status == "provided")
    by_priority: dict[str, dict[str, int]] = {}
    for r in results:
        bucket = by_priority.setdefault(r.priority, {"total": 0, "provided": 0})
        bucket["total"] += 1
        if r.status == "provided":
            bucket["provided"] += 1
    if not docs_ingested:
        warnings.append("未执行资料摄取，齐备性未评估（本次运行证据库无任何文档）")
    elif not doc_list:
        warnings.append("已摄取文档均未抽取到文本（quality=empty），不计入「已提供」")
    return PbcReport(
        items=results,
        total=total,
        provided=provided,
        missing=total - provided,
        coverage=(provided / total) if total else 0.0,
        by_priority=dict(sorted(by_priority.items())),
        warnings=warnings,
        status="evaluated" if docs_ingested else "docs_not_ingested",
    )


def summarize(report: PbcReport, *, max_missing: int = 8) -> str:
    """生成一行式摘要 + 缺失清单（供 AI 证据 / 报告使用）。

    未摄取任何文档时只输出「未执行资料摄取，齐备性未评估」，
    **不得**表述为「缺失」或「覆盖率 0/N」。
    """
    if report.status == "docs_not_ingested":
        return "资料齐备性：未执行资料摄取，齐备性未评估"

    parts = [
        f"资料齐备性：{report.provided}/{report.total}（覆盖率 {report.coverage:.0%}）"
    ]
    for p, stat in report.by_priority.items():
        parts.append(f"{p} {stat['provided']}/{stat['total']}")
    head = "；".join(parts)
    missing = [x for x in report.missing_items if x.priority in ("P0", "P1")][:max_missing]
    if missing:
        head += "\n缺失（P0/P1）：" + "；".join(f"[{x.priority}] {x.material}" for x in missing)
    return head
