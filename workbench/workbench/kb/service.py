# -*- coding: utf-8 -*-
"""知识库检索服务：把"规则资产 + 用户知识库"合成一个可检索索引。

对上层只暴露三个函数：
- :func:`build_kb`   构建检索库（默认含规则资产 + knowledge/ 下全部来源）
- :func:`search`     检索（可限定只查知识库或只查规则）
- :func:`stats`      规模统计

BM25 实现复用 ``workbench.knowledge.KnowledgeBase``，避免两套索引逻辑。
"""

from __future__ import annotations

from typing import Any, Iterable, Optional

__all__ = ["build_kb", "search", "stats", "list_sources"]

_CACHE: dict[str, Any] = {}


def build_kb(
    *,
    include_rules: bool = True,
    include_store: bool = True,
    extra_files: Optional[Iterable[str]] = None,
):
    """构建知识库检索对象（进程内缓存，语料变更后调用 ``clear_cache()``）。"""
    from workbench.knowledge import KnowledgeBase, build_default_knowledge_base

    key = f"rules={include_rules}|store={include_store}|extra={bool(extra_files)}"
    if key in _CACHE and not extra_files:
        return _CACHE[key]

    # 规则资产由 knowledge 模块负责；此处只负责追加知识库来源
    kb = build_default_knowledge_base(
        extra_files=None,
        include_whitepaper=False,
    ) if include_rules else KnowledgeBase()

    if include_store:
        from workbench.kb.store import default_store

        count = kb.add_documents(default_store().iter_documents())
        if count:
            import logging

            logging.getLogger(__name__).info("知识库来源已加载 %d 块", count)

    if extra_files:
        for f in extra_files:
            kb.add_text_file(f)

    if not extra_files:
        _CACHE[key] = kb
    return kb


def clear_cache() -> None:
    _CACHE.clear()


def search(query: str, top_k: int = 5, *, scope: str = "all") -> list[dict[str, Any]]:
    """检索知识库。

    :param scope: ``all``（规则 + 知识库）/ ``kb``（仅 knowledge/）/ ``rules``（仅规则资产）
    """
    if scope == "kb":
        from workbench.knowledge import KnowledgeBase
        from workbench.kb.store import default_store

        kb = KnowledgeBase()
        kb.add_documents(default_store().iter_documents())
        return kb.search(query, top_k=top_k)
    if scope == "rules":
        return build_kb(include_store=False).search(query, top_k=top_k)
    return build_kb().search(query, top_k=top_k)


def stats() -> dict[str, Any]:
    from workbench.kb.store import default_store

    out = default_store().stats()
    try:
        out["index_size"] = build_kb().size
    except Exception as exc:  # noqa: BLE001
        out["index_error"] = f"{type(exc).__name__}: {exc}"
    return out


def list_sources() -> list[dict[str, Any]]:
    from workbench.kb.store import default_store

    return [s.to_dict() for s in default_store().list_sources()]
