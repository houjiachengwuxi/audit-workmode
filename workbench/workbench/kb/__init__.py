# -*- coding: utf-8 -*-
"""知识库模块（可独立维护）。

对外入口::

    from workbench.kb import build_kb, search, stats, KnowledgeStore

    store = KnowledgeStore()                 # 默认 03_workbench/knowledge/
    store.add_source("my-contracts", "我的合同模板", "<path>")
    store.rebuild()
    print(search("收入确认 合同条款", top_k=5, scope="kb"))

命令行::

    python -m workbench.cli kb list
    python -m workbench.cli kb add --id my-contracts --name 我的合同模板 --path <path>\\合同模板
    python -m workbench.cli kb search "收入确认" --scope kb
"""

from workbench.kb.store import KB_ROOT, KnowledgeStore, SourceInfo, default_store
from workbench.kb.chunking import chunk_file, chunk_text, iter_source_files
from workbench.kb.service import build_kb, clear_cache, list_sources, search, stats

__all__ = [
    "KB_ROOT",
    "KnowledgeStore",
    "SourceInfo",
    "default_store",
    "chunk_file",
    "chunk_text",
    "iter_source_files",
    "build_kb",
    "clear_cache",
    "list_sources",
    "search",
    "stats",
]
