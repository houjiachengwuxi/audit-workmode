# -*- coding: utf-8 -*-
"""标准化归档层（白皮书附录 C 的工程化落地）。

三层结构：

* **L1 项目归档**：一次审计的全部数据按固定 Schema 落盘，可复现、可校验；
* **L2 经验沉淀**：从 L1 抽取结构性经验（脱敏），追加到跨项目 ``experience.jsonl``；
* **L3 知识回流**：由 L2 聚合出规则/模板，回写 ``workbench/rules``（后续迭代）。

L1/L2 为只增不改的旁路输出，不改变既有账套读取与底稿导出行为。
"""

from __future__ import annotations

from workbench.archive.experience import append_experience, build_experience
from workbench.archive.schema import SCHEMA_VERSION, SCHEMAS
from workbench.archive.validate import ArchiveValidationError, validate_record
from workbench.archive.writer import build_bundle, write_archive

__all__ = [
    "SCHEMA_VERSION",
    "SCHEMAS",
    "ArchiveValidationError",
    "validate_record",
    "build_bundle",
    "write_archive",
    "build_experience",
    "append_experience",
]
