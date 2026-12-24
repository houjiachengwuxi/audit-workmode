# -*- coding: utf-8 -*-
"""ingest 节点（确定性）：加载账套并写入账套元信息摘要。

统一经 ``runtime.load_ledger``（内部走 ``load_auto``）按**输入形态**分派：
紧凑 JSONL 目录 / 国标 XML 接口账目录 / ``.eadt`` / ``.ecpa`` / ``.xlsx`` 全部支持。
复用 ``normalize.validate_ledger`` 产出借贷平衡等校验摘要；**只把行数 / 来源 / 校验摘要
写入 State**（DataFrame 不入 State）。
"""

from __future__ import annotations

from workbench.data.normalize import validate_ledger
from workbench.graph.nodes import runtime
from workbench.graph.state import AuditState

NODE_NAME = "ingest"


def ingest_node(state: AuditState) -> dict:
    """加载账套 -> 校验摘要 -> 写入 ``ledger_meta``（含识别出的输入形态）。"""
    source_path = state.get("source_path", "")
    ledger = runtime.load_ledger(source_path)
    validation = validate_ledger(ledger)
    ledger_meta = {
        "source": ledger.source or source_path,
        "source_path": source_path,
        "input_kind": runtime.input_kind(source_path),
        "is_dataset_dir": runtime.is_dataset_dir(source_path),
        "rows": ledger.summary(),
        "validation": validation,
        "loaded_at": ledger.loaded_at.isoformat(),
    }
    return {
        "phase": NODE_NAME,
        "ledger_meta": ledger_meta,
        "node_history": [NODE_NAME],
    }
