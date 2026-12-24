# -*- coding: utf-8 -*-
"""知识库检索与审计调整建议。

知识库来源（**全部为项目内既有规则资产 + 可选外部语料，不凭空生成**）
------------------------------------------------------------------
* ``workbench/rules/recon_rules.json``     勾稽规则 136 条（eCPA CheckFormula 114 + 白皮书附录A.3 22）
* ``workbench/rules/attribution_rules.json`` 差异归因规则 12 条
* ``workbench/rules/cashflow_rules.json``    现金流量表模板取数规则 168 条
* ``workbench/rules/dsl_functions.json``     取数 DSL 函数 74 条
* 可选：``add_documents(...)`` 追加外部语料（如审计准则/制度 Markdown、项目底稿说明）

检索
----
纯标准库实现 **BM25**（`k1=1.5, b=0.75`）。中文按**字符二元组 + 单字**切分，英文/数字按
词切分（不引入 jieba 等分词依赖，CI 友好）。返回命中文档的来源、标题、片段与得分。

调整建议
--------
:func:`suggest_adjustments` 以"勾稽差异 / 归因结果"为查询，检索相关规则与准则要点，
交给 LLM 生成**结构化调整建议**（差异、依据、建议分录、金额、把握度）。

**建议只是建议**：
* 生成的调整台账行 ``AdjustOrNot`` **一律为 False**（未采用），必须由审计人员复核后置真；
* MOCK 模式下建议内容带 ``[MOCK MODE]`` 标记且不写入金额，**绝不冒充真实职业判断**。
"""

from __future__ import annotations

import json
import logging
import math
import re
from collections import Counter
from functools import lru_cache
from pathlib import Path
from typing import Any, Iterable, Optional

from pydantic import BaseModel, Field

logger = logging.getLogger(__name__)

__all__ = [
    "KnowledgeBase",
    "AdjustmentEntry",
    "AdjustmentSuggestion",
    "AdjustmentPlan",
    "build_default_knowledge_base",
    "suggest_adjustments",
    "plan_to_adjustments",
    "load_whitepaper_corpus",
    "add_whitepaper_corpus",
    "search_whitepaper",
]

_RULES_DIR = Path(__file__).resolve().parent / "rules"

#: 规则资产的"文档化"配置：(文件名, 标题字段, 正文字段/字段列表, 来源标签)
_RULE_SOURCES = (
    ("recon_rules.json", "name", ("expression", "level", "on_fail", "source"), "勾稽规则"),
    ("attribution_rules.json", "name", ("trigger", "explanation_template", "related_adjust_types"), "差异归因"),
    ("cashflow_rules.json", "ItemName", ("DYKM", "ValueFormula", "QCFormula", "QMFormula"), "现金流模板"),
    ("dsl_functions.json", "function", ("description", "category"), "取数DSL"),
)

_ASCII_TOKEN_RE = re.compile(r"[A-Za-z0-9_.]+")
_CJK_RE = re.compile(r"[\u4e00-\u9fff]")


def tokenize(text: str) -> list[str]:
    """中英混合分词：英文/数字取词；中文取**单字 + 二元组**（无需外部分词器）。"""
    tokens: list[str] = [token.lower() for token in _ASCII_TOKEN_RE.findall(text or "")]
    cjk = _CJK_RE.findall(text or "")
    tokens.extend(cjk)
    tokens.extend(cjk[i] + cjk[i + 1] for i in range(len(cjk) - 1))
    return tokens


class KnowledgeBase:
    """基于 BM25 的轻量知识库（纯标准库实现）。"""

    def __init__(self) -> None:
        self._docs: list[dict[str, str]] = []
        self._term_freqs: list[Counter] = []
        #: 每篇文档的词数（**建库时缓存**，检索时无需再 `sum` 一遍）
        self._doc_lens: list[int] = []
        self._doc_freq: Counter = Counter()
        self._avg_len: float = 0.0
        #: 词数累计（增量维护，避免每次 add 都 O(n) 重算平均长度）
        self._total_len: int = 0

    # -- 构建 --------------------------------------------------------------
    def add_document(self, *, title: str, text: str, source: str = "", category: str = "") -> None:
        tokens = tokenize(f"{title} {text}")
        frequencies = Counter(tokens)
        length = sum(frequencies.values()) or 1
        self._docs.append({"title": title, "text": text, "source": source, "category": category})
        self._term_freqs.append(frequencies)
        self._doc_lens.append(length)
        self._total_len += length
        for term in frequencies:
            self._doc_freq[term] += 1
        self._avg_len = self._total_len / max(len(self._term_freqs), 1)

    def add_documents(self, documents: Iterable[dict[str, str]]) -> int:
        """批量加入文档（每项含 ``title``/``text``，可含 ``source``/``category``）。"""
        count = 0
        for document in documents:
            self.add_document(
                title=str(document.get("title", "")),
                text=str(document.get("text", "")),
                source=str(document.get("source", "")),
                category=str(document.get("category", "")),
            )
            count += 1
        return count

    def add_text_file(self, path: str | Path, *, category: str = "外部语料") -> int:
        """把一份文本/Markdown 语料作为一个文档加入（来源记原文路径）。"""
        target = Path(path)
        if not target.is_file():
            return 0
        data = target.read_bytes()
        for encoding in ("utf-8-sig", "utf-8", "gbk"):
            try:
                text = data.decode(encoding)
                break
            except UnicodeDecodeError:
                continue
        else:  # pragma: no cover
            text = data.decode("utf-8", errors="replace")
        self.add_document(title=target.stem, text=text, source=str(target), category=category)
        return 1

    # -- 检索 --------------------------------------------------------------
    @property
    def size(self) -> int:
        return len(self._docs)

    def search(self, query: str, top_k: int = 5, *, min_score: float = 0.0) -> list[dict[str, Any]]:
        """BM25 检索，返回 ``[{title, source, category, score, snippet}, ...]``（按分数降序）。

        性能：文档长度**建库时缓存**、查询词频**只算一次**、IDF **预先算好**
        （原实现每文档×每词都重算一次 ``log``）；
        精度：``min_score`` 可设最低分阈值过滤噪声（默认 ``0.0`` ＝不过滤，**保持既有排序**）。
        """
        if not self._docs or not query.strip():
            return []
        tokens = tokenize(query)
        query_terms = Counter(tokens)
        total_docs = len(self._docs)
        avg_len = self._avg_len or 1
        # IDF 与文档无关 → 预先算一次
        idf_cache: dict[str, float] = {}
        scored: list[tuple[float, int]] = []
        for index, frequencies in enumerate(self._term_freqs):
            length = self._doc_lens[index]
            score = 0.0
            for term, query_frequency in query_terms.items():
                frequency = frequencies.get(term, 0)
                if not frequency:
                    continue
                idf = idf_cache.get(term)
                if idf is None:
                    doc_freq = self._doc_freq[term]
                    idf = math.log(1 + (total_docs - doc_freq + 0.5) / (doc_freq + 0.5))
                    idf_cache[term] = idf
                denominator = frequency + 1.5 * (1 - 0.75 + 0.75 * length / avg_len)
                score += idf * (frequency * 2.5 / denominator) * query_frequency
            if score > 0:
                scored.append((score, index))
        scored.sort(reverse=True)
        results: list[dict[str, Any]] = []
        for score, index in scored:
            if len(results) >= top_k:
                break
            if score < min_score:
                break  # 已按分数降序，后续只会更低
            document = self._docs[index]
            results.append({
                "title": document["title"],
                "source": document["source"],
                "category": document["category"],
                "score": round(score, 4),
                "snippet": _snippet(document["text"], query, tokens=tokens),
            })
        return results


def _snippet(text: str, query: str, width: int = 160, tokens: Optional[list[str]] = None) -> str:
    """截取包含查询词的片段（便于人工核对命中位置）。

    ``tokens`` 可传入**已算好的查询词**，避免对每个命中文档重复分词。
    """
    flat = " ".join(str(text or "").split())
    if not flat:
        return ""
    for token in (tokens if tokens is not None else tokenize(query)):
        position = flat.lower().find(token.lower())
        if position >= 0:
            start = max(position - width // 2, 0)
            return ("…" if start else "") + flat[start:start + width] + (
                "…" if start + width < len(flat) else ""
            )
    return flat[:width] + ("…" if len(flat) > width else "")


def build_default_knowledge_base(
    extra_files: Optional[Iterable[str | Path]] = None,
    *,
    include_whitepaper: bool = True,
) -> KnowledgeBase:
    """由项目内规则资产构建知识库；``extra_files`` 可追加外部语料文件。

    ``include_whitepaper=True``（默认）时额外加载白皮书语料
    （``rules/whitepaper_corpus.jsonl``，约 4,000 块 / 130 万字），
    使 AI 问答与调整建议能检索到白皮书条款原文。
    """
    knowledge = KnowledgeBase()
    for filename, title_field, text_fields, category in _RULE_SOURCES:
        path = _RULES_DIR / filename
        if not path.is_file():
            logger.warning("知识库规则资产缺失：%s", path)
            continue
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            logger.warning("知识库规则资产读取失败 %s：%s", path, exc)
            continue
        items = payload.get("items", payload if isinstance(payload, list) else [])
        for item in items:
            if not isinstance(item, dict):
                continue
            parts = [str(item.get(field, "")) for field in text_fields]
            parts.extend(f"{key}={value}" for key, value in item.items()
                         if isinstance(value, (str, int, float)))
            knowledge.add_document(
                title=str(item.get(title_field, "")) or filename,
                text="；".join(part for part in parts if part),
                source=filename,
                category=category,
            )
    if include_whitepaper:
        count = add_whitepaper_corpus(knowledge)
        if count:
            logger.info("已加载白皮书语料 %d 块", count)
    for extra in extra_files or ():
        knowledge.add_text_file(extra)
    return knowledge


#: 白皮书语料（由 ``scripts/build_whitepaper_corpus.py`` 生成）
_WHITEPAPER_CORPUS = _RULES_DIR / "whitepaper_corpus.jsonl"
_WHITEPAPER_CATEGORY = "白皮书"


@lru_cache(maxsize=1)
def load_whitepaper_corpus() -> tuple[dict[str, str], ...]:
    """读取知识库语料（优先 ``knowledge/`` 模块，回退旧的 rules 文件）。

    知识库目录由 ``workbench.kb.KnowledgeStore`` 维护（可增删来源、重建）；
    旧路径 ``rules/whitepaper_corpus.jsonl`` 仅作向后兼容回退。
    """
    # 1) 新：独立知识库模块
    try:
        from workbench.kb.store import default_store

        store = default_store()
        if store.list_sources():
            rows = tuple(store.iter_documents())
            if rows:
                return rows
    except Exception as exc:  # noqa: BLE001 - 知识库不可用不阻断检索
        logger.debug("知识库读取失败，回退旧语料：%s", exc)

    # 2) 旧：rules 下的预构建语料
    if not _WHITEPAPER_CORPUS.is_file():
        logger.warning(
            "白皮书语料缺失：%s。请运行 python scripts/build_whitepaper_corpus.py",
            _WHITEPAPER_CORPUS,
        )
        return ()
    rows: list[dict[str, str]] = []
    try:
        for line in _WHITEPAPER_CORPUS.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                item = json.loads(line)
            except ValueError:
                continue
            rows.append({
                "title": str(item.get("title", "")),
                "text": str(item.get("text", "")),
                "source": f"{item.get('version', '')}/{item.get('source_file', '')}",
                "category": f"{_WHITEPAPER_CATEGORY}·{item.get('appendix', '')}",
            })
    except OSError as exc:  # pragma: no cover
        logger.warning("白皮书语料读取失败：%s", exc)
        return ()
    return tuple(rows)


def add_whitepaper_corpus(knowledge: KnowledgeBase, *, limit: Optional[int] = None) -> int:
    """把白皮书语料加入知识库，返回加入条数。"""
    rows = load_whitepaper_corpus()
    if not rows:
        return 0
    if limit is not None:
        rows = rows[: int(limit)]
    return knowledge.add_documents(rows)


def search_whitepaper(query: str, top_k: int = 5) -> list[dict[str, Any]]:
    """只在白皮书语料中检索（供 AI 问答/自检使用）。"""
    knowledge = KnowledgeBase()
    if not add_whitepaper_corpus(knowledge):
        return []
    return knowledge.search(query, top_k=top_k)


# ---------------------------------------------------------------------------
# 调整建议
# ---------------------------------------------------------------------------

class AdjustmentEntry(BaseModel):
    """调整分录的一条借贷行。"""

    KMCode: str = Field(description="调整科目编码（须为账套科目表中已有科目）")
    KMName: str = Field(default="", description="科目名称")
    JF: float = Field(default=0.0, description="借方金额")
    DF: float = Field(default=0.0, description="贷方金额")


class AdjustmentSuggestion(BaseModel):
    """一条审计调整建议。"""

    AdjustNo: str = Field(description="调整分录号，如 C00001/A00001")
    AdjustType: str = Field(default="审计调整", description="调整类型：审计调整/重分类/期初结转")
    AdjustPeriod: int = Field(default=12, description="调整期间（0=期初调整，1-12=期末）")
    ReportItemName: str = Field(default="", description="涉及报表项目")
    AdjustReason: str = Field(default="", description="差异与调整理由")
    basis: str = Field(default="", description="依据（引用的勾稽规则/准则要点/知识库来源）")
    entries: list[AdjustmentEntry] = Field(default_factory=list, description="调整分录行")
    impact: str = Field(default="", description="对报表的影响说明")
    confidence: float = Field(default=0.0, description="把握度 0-1")


class AdjustmentPlan(BaseModel):
    """一次调整建议的结构化结果。"""

    summary: str = Field(default="", description="总体说明")
    suggestions: list[AdjustmentSuggestion] = Field(default_factory=list)
    unreviewed_notes: list[str] = Field(default_factory=list, description="需人工复核/存疑点")


_SUGGEST_PROMPT = (
    "你是资深审计师。下面给出①账套勾稽差异与归因信息、②从知识库检索到的相关规则与准则要点、"
    "③账套的**证据等级与数据限制**。"
    "请据此提出**审计调整建议**：说明差异性质与理由、引用依据、给出借贷平衡的调整分录"
    "（科目编码必须取自给出的账套科目清单）、并说明对报表的影响。"
    "若证据不足以提出调整，请在 unreviewed_notes 中说明，不要编造分录。"
    "**特别注意**：若「证据等级」不足以支撑该调整（或存在数据限制标注），"
    "必须据此降低 confidence 并在 unreviewed_notes 中写明限制，不得给出确定结论。"
    "严格输出 JSON：summary / suggestions（每项含 AdjustNo/AdjustType/AdjustPeriod/"
    "ReportItemName/AdjustReason/basis/entries[{KMCode,KMName,JF,DF}]/impact/confidence）/ unreviewed_notes。"
)


def _build_query(findings: Any, attribution: Any) -> str:
    """由勾稽差异与归因结果构造检索查询文本。"""
    parts: list[str] = []
    for item in (findings or [])[:20]:
        if isinstance(item, dict):
            parts.append(" ".join(
                str(item.get(key, "")) for key in
                ("rule_id", "name", "expression", "level", "severity", "reason")
            ))
        else:
            parts.append(str(item))
    for item in (attribution or [])[:20]:
        if isinstance(item, dict):
            parts.append(" ".join(str(item.get(key, "")) for key in ("rule_id", "name", "explanation")))
        else:
            parts.append(str(item))
    return " ".join(part for part in parts if part.strip())


def _account_catalog(ledger: Any, limit: int = 80) -> str:
    """账套科目清单（编码：名称），供 LLM 选科目时使用（避免编造科目号）。"""
    accounts = getattr(ledger, "accounts", None)
    if accounts is None or len(accounts) == 0:
        return ""
    pairs = []
    for code, name in zip(accounts["AccountCode"], accounts.get("AccountName", [])):
        pairs.append(f"{code}:{name}")
        if len(pairs) >= limit:
            break
    return "；".join(pairs)


def suggest_adjustments(
    ledger: Any,
    *,
    findings: Any = None,
    attribution: Any = None,
    knowledge: Optional[KnowledgeBase] = None,
    client: Any = None,
    top_k: int = 6,
    evidence_level: str = "",
    data_limitations: Optional[Iterable[str]] = None,
) -> AdjustmentPlan:
    """结合知识库提出审计调整建议（结构化）。

    新增（对齐白皮书 A.14.6）：把账套的**证据等级 D0–D3** 与**数据限制标注**一并交给
    模型，使其在证据不足时**主动降低把握度并写明限制**，而不是给出确定结论。
    ``evidence_level`` 未传时由账套自动判定。

    返回 :class:`AdjustmentPlan`；MOCK 模式下 ``summary``/``AdjustReason`` 等带
    ``[MOCK MODE]`` 标记，且建议**不含金额分录**（不冒充真实职业判断）。
    """
    from workbench.agents.llm import build_llm_client

    knowledge = knowledge if knowledge is not None else build_default_knowledge_base()
    client = client if client is not None else build_llm_client()

    level = str(evidence_level or "").strip()
    limitations = [str(x) for x in (data_limitations or []) if str(x).strip()]
    if not level and not limitations:
        try:  # 未显式传入时由账套自动判定（失败即视为不可判定，不臆测）
            from workbench.assurance import evidence_level_from_ledger

            level = evidence_level_from_ledger(ledger) or ""
        except Exception:  # noqa: BLE001
            level = ""

    query = _build_query(findings, attribution)
    hits = knowledge.search(query, top_k=top_k)
    evidence_lines = [
        f"[{hit['category']}] {hit['title']}（来源 {hit['source']}，得分 {hit['score']}）：{hit['snippet']}"
        for hit in hits
    ]

    level_text = level or "无法判定（缺少试算平衡表）"
    limitation_text = "；".join(limitations) if limitations else "（无）"
    payload = {
        "勾稽差异与归因": json.dumps(findings, ensure_ascii=False, default=str)[:4000]
                        + "\n" + json.dumps(attribution, ensure_ascii=False, default=str)[:2000],
        "知识库证据": "\n".join(evidence_lines) or "（未检索到相关条目）",
        "账套科目清单": _account_catalog(ledger),
        "证据等级与数据限制": f"证据等级：{level_text}；数据限制：{limitation_text}",
    }
    result = client.chat_json(
        [
            {"role": "system", "content": _SUGGEST_PROMPT},
            {"role": "user", "content": json.dumps(payload, ensure_ascii=False)},
        ],
        schema=AdjustmentPlan,
    )
    plan = result if isinstance(result, AdjustmentPlan) else AdjustmentPlan(
        summary=f"{plan_note_mock()}（未返回结构化建议）"
    )
    plan.unreviewed_notes = list(plan.unreviewed_notes) + [
        f"检索到 {len(hits)} 条知识库证据；建议均需审计人员复核后采用（AdjustOrNot 默认 False）。",
        f"证据等级：{level_text}。",
    ]
    if limitations:
        plan.unreviewed_notes.append(
            "存在数据限制，据此提出的调整把握度须下调：" + "；".join(limitations)
        )
    if getattr(client, "is_mock", False):
        # MOCK/无密钥：显式标注，避免占位内容被误当作真实职业判断
        plan.unreviewed_notes.append(plan_note_mock())
    return plan


def plan_note_mock() -> str:
    from workbench.agents.llm import MOCK_TAG

    return f"{MOCK_TAG} 未配置真实 LLM，本条建议为占位内容，不得作为审计结论采信。"


def plan_to_adjustments(plan: AdjustmentPlan, *, source: str = "AI建议") -> list[dict[str, Any]]:
    """把调整建议转换为**调整台账行**（``Adjustment`` 口径）。

    **``AdjustOrNot`` 一律为 False**：建议只是建议，须审计人员复核后置真方可应用。
    分录号缺失时按序自动编号；金额为 0 的行被丢弃（不产生空分录）。
    """
    rows: list[dict[str, Any]] = []
    counter = 0
    for suggestion in plan.suggestions:
        counter += 1
        adjust_no = suggestion.AdjustNo or f"AI{counter:05d}"
        order = 0
        for entry in suggestion.entries:
            if abs(entry.JF) < 1e-9 and abs(entry.DF) < 1e-9:
                continue
            order += 1
            rows.append({
                "AdjustID": 0,
                "WorkPaperID": 0,
                "AdjustNo": adjust_no,
                "OrderNumber": order,
                "AdjustPeriod": int(suggestion.AdjustPeriod or 12),
                "AdjustType": 1,
                "AdjustReason": f"[{source}/{suggestion.AdjustType}] {suggestion.AdjustReason}"
                                f"｜依据：{suggestion.basis}｜影响：{suggestion.impact}",
                "ReportItemName": suggestion.ReportItemName,
                "KMCode": entry.KMCode,
                "KM1": entry.KMName,
                "KM2": "",
                "JF": float(entry.JF),
                "DF": float(entry.DF),
                "JF2": 0.0,
                "DF2": 0.0,
                "AdjustOrNot": False,  # 未采用：必须人工复核
                "AdjustOrNotReason": "AI 建议待复核",
                "CheckMan": "",
                "ReCheckMan": "",
                "ItemCode": "",
            })
    return rows
