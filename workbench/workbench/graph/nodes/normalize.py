# -*- coding: utf-8 -*-
"""normalize 节点（确定性）：科目层级标注 + 账套规范化摘要 + **证据等级判定**。

复用 ``workbench.data.normalize.normalize_account_codes`` 对科目表做层级标注
（4/6/8 位 -> 1/2/3 级，父级编码去末 2 位），产出**层级计数摘要**写入
``ledger_meta['normalization']``；规范化的 DataFrame 本身不入 State。

并按 ``workbench.assurance`` 的归一化保障基线判定**证据等级 D0–D3**（白皮书 A.14.6）
与**数据限制标注**（规定格式），写入 State —— 使下游 AI 节点能据此**诚实标注**
能力边界，而不是在证据不足时输出成功形态结论。
"""

from __future__ import annotations

from workbench.assurance import EVIDENCE_LEVEL_DEFINITIONS, EVIDENCE_LEVELS, evidence_level_from_ledger
from workbench.data.normalize import normalize_account_codes
from workbench.graph.nodes import runtime
from workbench.graph.state import AuditState

NODE_NAME = "normalize"


def normalize_node(state: AuditState) -> dict:
    """科目层级标注 + 证据等级判定 -> 层级别统计摘要 + 证据能力边界。"""
    source_path = state.get("source_path", "")
    ledger = runtime.load_ledger(source_path)

    precode_path = runtime.RULES_DIR / "precode.json"
    normalized = normalize_account_codes(ledger.accounts, precode_path=precode_path)

    levels: dict[str, int] = {}
    if not normalized.empty and "level" in normalized.columns:
        levels = {str(int(k)): int(v) for k, v in normalized["level"].value_counts().items()}

    # ---- 证据等级与数据限制标注（白皮书 A.14.6；失败不影响主流程，但如实记录）----
    from workbench.agents.constraints import evidence_limitation_annotations

    try:
        level = evidence_level_from_ledger(ledger)
    except Exception:  # noqa: BLE001 - 判定失败即视为不可判定，不臆测等级
        level = None
    # 数据限制标注**按实有数据**判定（传 ledger），不按等级缺口反推——
    # 否则"有凭证但无辅助核算"的账套（国标 XML / Excel 备份入口）会被误标为
    # "缺少凭证序时账，凭证测试不可执行"（实测与 12,593 / 12,620 行凭证矛盾）。
    limitations = evidence_limitation_annotations(ledger=ledger, evidence_level=level)

    normalization = {
        "account_rows": int(len(normalized)),
        "levels": levels,
        "level1": levels.get("1", 0),
        "level2": levels.get("2", 0),
        "level3": levels.get("3", 0),
        "unknown_level": levels.get("0", 0),
        "precode_used": bool(precode_path.exists()),
        "evidence_level": level or "",
        "evidence_levels": list(EVIDENCE_LEVELS),
        "evidence_definitions": EVIDENCE_LEVEL_DEFINITIONS,
        "data_limitations": limitations,
    }

    ledger_meta = dict(state.get("ledger_meta") or {})
    ledger_meta["normalization"] = normalization
    return {
        "phase": NODE_NAME,
        "ledger_meta": ledger_meta,
        "evidence_level": level or "",
        "data_limitations": limitations,
        "node_history": [NODE_NAME],
    }
