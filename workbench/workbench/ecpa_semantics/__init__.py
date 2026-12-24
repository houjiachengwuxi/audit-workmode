"""eCPA 逆向解析成果的运行时适配层（L2）。

设计铁律（`docs/spec-ecpa-re-landing.md` §4.3）：
- 只依赖 L1 数据包（``workbench/rules/ecpa_re``）与 Python 标准库；
- **不** import ``workbench.api`` / ``workbench.cli`` / ``workbench.engine.*``；
- 全程只读：不写盘、不写库、不发网络请求；
- 任一数据文件缺失时降级为空结果，不阻断主流程。

公开入口::

    from workbench.ecpa_semantics import (
        verify, artifacts,          # F-12 自检
        formula_codes,              # F-01 字段码
        formula_text,               # F-04 / F-05 公式处理
        rules,                      # F-06 / F-07 / F-08 规则
        procgraph,                  # F-09 过程图谱
        controls,                   # F-10 控件映射
    )
"""

from __future__ import annotations

from . import artifacts, controls, formula_codes, formula_text, procgraph, rules

__all__ = [
    "artifacts",
    "controls",
    "formula_codes",
    "formula_text",
    "procgraph",
    "rules",
    "verify",
]

verify = artifacts.verify
