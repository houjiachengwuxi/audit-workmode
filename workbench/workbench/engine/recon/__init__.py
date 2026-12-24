"""勾稽引擎：声明式规则执行、差异归因与结果分级（Task 6）。

公开入口：

- :class:`ReconEngine` / :func:`load_recon_rules` —— 规则执行器（R3）
- :class:`Attributor` / :class:`Attribution` —— 差异归因器（12 条归因规则）
- :func:`grade` / :func:`generate_tasks` / :func:`to_dataframe` —— 结果报告器
"""

from workbench.engine.recon.attributor import (
    Attribution,
    Attributor,
    load_attribution_rules,
)
from workbench.engine.recon.executor import (
    Finding,
    ReconEngine,
    ReconResult,
    load_recon_rules,
)
from workbench.engine.recon.reporter import generate_tasks, grade, to_dataframe

__all__ = [
    "Finding",
    "ReconResult",
    "ReconEngine",
    "load_recon_rules",
    "Attribution",
    "Attributor",
    "load_attribution_rules",
    "grade",
    "generate_tasks",
    "to_dataframe",
]
