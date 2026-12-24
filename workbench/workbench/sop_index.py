# -*- coding: utf-8 -*-
"""A.11 底稿 SOP 索引查询层。

数据来源：``workbench/rules/sop/a11_index.json``（由 0_定稿/附录A.11 抽取，见
``06_test/_build_sop_index.py``）。本模块**只索引位置**，正文按需回读原文件，
不复制、不改写白皮书。

对外能力
--------
- :func:`load`            载入索引（进程内缓存）
- :func:`lookup`          按逻辑索引（``A6``）或标题（``应收账款``）查主表
- :func:`for_account`     按科目编码/名称推 SOP（审计循环归属 + 主表卷）
- :func:`sop_text`        取某主表某个要素的正文（用于 Agent 引用，带锚点）
- :func:`coverage`        一批科目的 SOP 命中率（用于验收/门禁）

设计约束
--------
1. **不猜**：科目映射不上就返回 ``None`` + reason，不硬凑一个主表；
2. **可回溯**：每条返回都带 ``line_start/line_end`` 与 ``source_file``；
3. **只读**：只 open 源文件读片段，不写。
"""

from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path
from typing import Any, Iterable, Optional

__all__ = [
    "INDEX_PATH",
    "load",
    "lookup",
    "for_account",
    "sop_text",
    "coverage",
    "validate_synonyms",
    "ELEMENT_KEYS",
]

INDEX_PATH = Path(__file__).resolve().parent / "rules" / "sop" / "a11_index.json"

#: 五要素键（顺序即白皮书骨架顺序）
ELEMENT_KEYS = ("物理定位", "表头与全区域列名", "锚点与关键公式", "AI填列指令", "附注联动")

#: 科目侧同义词 → A.11 主表**标题**（关键：写标题而非逻辑索引）。
#:
#: 为什么不用逻辑索引：手写 ``("应交税费", "B11")`` 这类映射一旦记错卷号就会
#: **静默指错 SOP**（实测初版把 B10/B11、D2/D4、C2/C3 全写反了）。写标题后由索引
#: 反查卷号，索引调整时自动跟随；:func:`validate_synonyms` 会在启动测试时校验
#: 每一个目标标题都真实存在于索引里（缺失即报，不静默）。
#:
#: 只收**真同义词与备抵账类**；能靠标题包含匹配的不必收（如“营业成本”→“营业成本审定表”）。
_SYNONYM_TITLES: tuple[tuple[str, str], ...] = (
    ("主营业务收入", "营业收入"),
    ("其他业务收入", "营业收入"),
    ("主营业务成本", "营业成本"),
    ("其他业务成本", "营业成本"),
    ("营业税金及附加", "税金及附加"),
    ("预付账款", "预付款项"),
    ("预收账款", "预收款项"),
    ("库存现金", "货币资金"),
    ("银行存款", "货币资金"),
    ("其他货币资金", "货币资金"),
    ("原材料", "存货"),
    ("库存商品", "存货"),
    ("材料采购", "存货"),
    ("在途物资", "存货"),
    ("材料成本差异", "存货"),
    ("发出商品", "存货"),
    ("商品进销差价", "存货"),
    ("委托加工物资", "存货"),
    ("周转材料", "存货"),
    ("生产成本", "存货"),
    ("制造费用", "存货"),
    ("劳务成本", "存货"),
    # 备抵 / 减值类：A.11 不单独立卷，随主科目走
    ("累计折旧", "固定资产"),
    ("固定资产减值准备", "固定资产"),
    ("累计摊销", "无形资产"),
    ("无形资产减值准备", "无形资产"),
    ("坏账准备", "应收账款"),
    ("存货跌价准备", "存货"),
    ("长期股权投资减值准备", "长期股权投资"),
    ("未分配利润", "利润分配"),
    ("本年利润", "利润分配"),
)


def _norm(text: Any) -> str:
    """规范化名称：去括号注释、去空白与连接符（与索引构建口径一致）。"""
    s = re.sub(r"[（(].*?[)）]", "", str(text or ""))
    return re.sub(r"[\s\-—_·、,，。.]", "", s).strip()


def _resolve_title(title: str) -> Optional[str]:
    """把「标题片段」解析成真实主表卷号（精确 → 包含，最长优先）。

    A.11 的 D 家族标题带「审定表」后缀（如 ``营业收入审定表``），
    所以 ``营业收入`` 必须靠包含匹配才能命中（否则 D 家族全部落空）。
    """
    idx = load()
    titles = idx.get("title_index", {})
    key = _norm(title)
    if not key:
        return None
    if key in titles:
        return titles[key]
    best: tuple[int, str] | None = None
    for t, logical in titles.items():
        if t and (key in t or t in key):
            if best is None or len(t) > best[0]:
                best = (len(t), logical)
    return best[1] if best else None


def validate_synonyms() -> dict[str, Any]:
    """校验同义词表：每个目标标题必须能解析到真实主表（供测试/CI 调用）。

    返回 ``{ok, bad_targets, resolved}``；``ok=False`` 说明有人改了同义词但写错了标题。
    """
    bad: list[dict[str, str]] = []
    resolved: list[dict[str, str]] = []
    for alias, title in _SYNONYM_TITLES:
        logical = _resolve_title(title)
        if not logical:
            bad.append({"alias": alias, "target_title": title})
        else:
            resolved.append({"alias": alias, "target_title": title, "logical_index": logical})
    return {"ok": not bad, "bad_targets": bad, "resolved": resolved}
@lru_cache(maxsize=1)
def load() -> dict[str, Any]:
    """载入索引（进程内缓存）。文件缺失返回空壳，不抛。"""
    if not INDEX_PATH.is_file():
        return {"entries": [], "title_index": {}, "family_stats": {}, "source": "",
                "missing_reason": f"索引文件不存在：{INDEX_PATH}"}
    payload = json.loads(INDEX_PATH.read_text(encoding="utf-8"))
    payload["_by_index"] = {e["logical_index"]: e for e in payload.get("entries", [])}
    return payload


def lookup(key: str) -> Optional[dict[str, Any]]:
    """按逻辑索引（``A6``）或标题（``应收账款``）查主表；未命中返回 ``None``。"""
    idx = load()
    text = str(key or "").strip()
    if not text:
        return None
    hit = idx["_by_index"].get(text.upper()) or idx["_by_index"].get(text)
    if hit:
        return hit
    mapped = idx.get("title_index", {}).get(_norm(text))
    return idx["_by_index"].get(mapped) if mapped else None


def for_account(code: str = "", name: str = "",
                parent_name: str = "") -> Optional[dict[str, Any]]:
    """按科目编码/名称推该科目的 SOP 主表卷。

    命中顺序：
      ① 名称精确/包含 A.11 标题；
      ② 同义词规则（同义词 → 标题 → 反查卷号，含备抵/减值类）；
      ③ **明细科目回落到母科目**：传入 ``parent_name`` 时递归一次
         （122101 客户往来 → 1221 其他应收款 → A9）；
      ④ 仍无则 ``None``（不猜）。
    """
    idx = load()
    nm = _norm(name)
    # 名称太短或是纯数字（如底稿名拆出来的 "00"/"06"）→ 不作为科目名用，
    # 否则 "00" 会命中标题里的 "S400"（实测 00-06 被误指向 S400 纳税申报表）。
    usable = bool(nm) and len(nm) >= 2 and not nm.isdigit()
    if usable:
        # ① 标题精确
        hit = idx["_by_index"].get(idx.get("title_index", {}).get(nm, ""))
        if hit:
            return hit
        # ① 标题包含（取最长匹配，避免“应收账款”命中“应收款项融资”）
        #    要求待匹配串 ≥ 3 字且非纯数字，短串容易误命中卷号。
        best: tuple[int, str] | None = None
        if len(nm) >= 3 and not nm.isdigit():
            for title, logical in idx.get("title_index", {}).items():
                if title and (title in nm or nm in title):
                    if best is None or len(title) > best[0]:
                        best = (len(title), logical)
        if best:
            return idx["_by_index"].get(best[1])
    # ② 同义词（写标题名 → 解析成卷号）
    if usable:
        for alias, title in _SYNONYM_TITLES:
            if _norm(alias) in nm:
                logical = _resolve_title(title)
                if logical:
                    return idx["_by_index"].get(logical)
    # ③ 明细科目 → 母科目（仅递归一层，避免失控）
    pnm = _norm(parent_name)
    if pnm and pnm != nm:
        return for_account("", parent_name)
    return None


@lru_cache(maxsize=64)
def _source_lines(path: str) -> tuple[str, ...]:
    p = Path(path)
    if not p.is_file():
        return ()
    return tuple(io_readlines(p))


def io_readlines(p: Path) -> list[str]:
    return p.read_text(encoding="utf-8", errors="replace").splitlines()


def sop_text(entry: dict[str, Any], element: str = "AI填列指令",
             max_chars: int = 4000) -> dict[str, Any]:
    """取某主表某个要素的正文片段（带锚点，供 Agent 引用）。

    返回 ``{"anchor": "A.11 §6 §A6 · AI填列指令", "line_start", "line_end", "text"}``；
    索引缺失或要素不存在时返回 ``{"error": ...}``，不返回空字符串冒充。
    """
    if not entry:
        return {"error": "未提供主表条目"}
    blk = (entry.get("elements") or {}).get(element) or \
          (entry.get("extras") or {}).get(element)
    if not blk:
        return {"error": f"{entry.get('logical_index')} 无「{element}」要素"}
    src = load().get("source", "")
    lines = _source_lines(src)
    if not lines:
        return {"error": f"源文件不可读：{src}"}
    seg = lines[blk["line_start"] - 1: blk["line_end"]]
    text = "\n".join(seg)
    truncated = len(text) > max_chars
    return {
        "anchor": f"A.11 §{entry.get('section', '')} `{entry.get('logical_index')}` · {element}",
        "logical_index": entry.get("logical_index"),
        "element": element,
        "line_start": blk["line_start"],
        "line_end": blk["line_end"],
        "truncated": truncated,
        "text": text[:max_chars],
    }


def coverage(accounts: Iterable[dict[str, Any]]) -> dict[str, Any]:
    """一批科目的 SOP 命中率（验收门禁用）。

    ``accounts``：``[{code, name}]``。明细科目未直接命中时，**按编码前 4 位回落到
    母科目**再试一次（标记 ``inherited=True``，与直接命中分开统计）。
    仍无则计入未命中，**不补猜**。
    """
    rows = list(accounts)
    name_by_code = {str(a.get("code") or a.get("科目编码") or ""):
                    str(a.get("name") or a.get("科目名称") or "") for a in rows}
    hit: list[dict[str, Any]] = []
    inherited: list[dict[str, Any]] = []
    miss: list[dict[str, Any]] = []
    for acc in rows:
        code = str(acc.get("code") or acc.get("科目编码") or "")
        name = str(acc.get("name") or acc.get("科目名称") or "")
        entry = for_account(code, name)
        row = {"code": code, "name": name,
               "logical_index": entry["logical_index"] if entry else "",
               "title": entry["title"] if entry else ""}
        if entry:
            hit.append(row)
            continue
        parent_code = code[:4] if len(code) > 4 else ""
        parent_name = name_by_code.get(parent_code, "")
        if parent_name:
            entry = for_account(parent_code, parent_name)
            if entry:
                row.update({"inherited": True, "parent_code": parent_code,
                            "parent_name": parent_name,
                            "logical_index": entry["logical_index"],
                            "title": entry["title"]})
                inherited.append(row)
                continue
        miss.append(row)
    total = len(hit) + len(inherited) + len(miss)
    return {
        "total": total,
        "hit": len(hit),
        "inherited": len(inherited),
        "miss": len(miss),
        "covered": len(hit) + len(inherited),
        "rate": round((len(hit) + len(inherited)) / total, 4) if total else 0.0,
        "hit_rows": hit,
        "inherited_rows": inherited,
        "miss_rows": miss,
    }
