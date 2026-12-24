"""PRD-05（2026-11-19）：LedgerSnapshot 强制（审计软件需求文档 §2 第 1 项）。

要求：所有分析/底稿/报告入口必须携带 ``snapshot_id``，缺则 409。
现状缺口：``data/snapshot.py`` 已有 ``LedgerSnapshot``/``snapshot_service.combine()``，
但调用链未强制。本模块提供渐进式强制：

- ``resolve_snapshot_id(source)``：由账套来源确定性算出 snapshot_id
  （同一源同一 ID——幂等；源内容/调整版本变化 → 新 ID，直接可观察）；
- ``enforce_snapshot(source, provided)``：``REA_WB_ENFORCE_SNAPSHOT=1`` 时，
  provided 与解析值不一致（或缺失）→ ``SnapshotRequiredError``（HTTP 409 语义）；
  默认关闭（兼容既有 110 路由契约），开启后逐入口接线。
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
from typing import Any

logger = logging.getLogger(__name__)


class SnapshotRequiredError(RuntimeError):
    """HTTP 409 语义：入口未携带与当前账套一致的 snapshot_id。"""


def resolve_snapshot_id(ledger: Any, source: str = "") -> str:
    """由账套本体确定性生成快照 ID：同一源同一 ID；源变更 → 新 ID。

    参与哈希：source、科目/余额/凭证行数、余额表内容哈希（若可取）。
    调整版本：effective_adjustments 变化会改变凭证/余额取值 → 自然进入哈希。
    """
    from workbench.engine.workpaper_editor import account_fingerprint

    fingerprint = account_fingerprint(str(source or getattr(ledger, "source", "")))
    summary = ledger.summary() if hasattr(ledger, "summary") else {}
    content_parts = [fingerprint, json.dumps(summary, ensure_ascii=False, sort_keys=True)]
    balances = getattr(ledger, "balances", None)
    if balances is not None and len(balances):
        try:
            content_parts.append(
                hashlib.sha256(
                    balances.to_csv(index=False).encode("utf-8")).hexdigest()[:32])
        except Exception as exc:  # noqa: BLE001 - 哈希失败不阻断解析
            logger.warning("余额表内容哈希失败（快照 ID 退化为主题哈希）: %s", exc)
    snapshot_id = "snap-" + hashlib.sha256(
        json.dumps(content_parts, ensure_ascii=False, sort_keys=True).encode("utf-8")
    ).hexdigest()[:24]
    return snapshot_id


def enforce_snapshot(ledger: Any, source: str,
                     provided: str | None) -> str:
    """返回解析出的 snapshot_id；enforce 开启且 provided 不一致 → 抛 409 语义错误。

    默认（env 未开）只返回解析值并附 ``enforced=False`` 语义——调用方可先接线
    观察命中率，再统一开闸（避免一次性破坏 110 路由契约）。
    """
    resolved = resolve_snapshot_id(ledger, source)
    enforced = os.environ.get("REA_WB_ENFORCE_SNAPSHOT", "").strip().lower() in (
        "1", "true", "yes", "on")
    if enforced and str(provided or "").strip() != resolved:
        raise SnapshotRequiredError(
            f"入口缺少与当前账套一致的 snapshot_id（resolved={resolved[:20]}…，"
            f"provided={str(provided or '缺失')[:20]}…）。"
            "请先从 /api/ping 或任一读取入口的 meta.snapshot 取得快照 ID 后重试。")
    return resolved
