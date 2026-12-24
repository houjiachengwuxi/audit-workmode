# -*- coding: utf-8 -*-
"""示例插件：科目发生额 Top N 速览。

用途
----
演示复刻版插件机制的完整契约（``PLUGIN`` 元数据 + ``register`` + ``run``），
同时本身是一个**真实可用**的小工具：列出发生笔数最多的科目。

安装：本文件位于 ``workbench/plugins/``，启动后经「工具 → 插件管理」加载即可。
"""

from __future__ import annotations

from typing import Any

PLUGIN = {
    "name": "科目发生额 TopN 速览",
    "version": "1.0.0",
    "description": "列出发生笔数最多的前 N 个科目（按凭证明细统计）",
    "author": "年审智能工作台示例",
}

TOP_N = 20


def register(app: Any) -> None:
    """加载时调用：仅在消息窗口留一行提示（不改变界面结构）。"""
    try:
        app._log(f"[插件] 已加载「{PLUGIN['name']}」v{PLUGIN['version']}"
                 "（可在「工具 → 插件管理」中运行）")
    except Exception:  # noqa: BLE001 - 插件不应因日志失败而中断加载
        pass


def run(app: Any) -> None:
    """由「插件管理」对话框一键运行。"""
    if getattr(app, "_ledger", None) is None:
        app._log("[插件] 尚未打开账套，无法统计。")
        return
    from workbench.engine.analysis import AuditAnalysis

    res = AuditAnalysis.from_ledger(app._ledger).account_occurrence()
    top = res.frame.head(TOP_N)
    app._show_frame(f"科目发生额 Top{TOP_N}", top.reset_index(drop=True))
    app._log(f"[插件] 科目发生额 Top{TOP_N}：已列出（共 {len(res.frame)} 个科目）")
