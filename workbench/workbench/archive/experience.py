# -*- coding: utf-8 -*-
"""L2 经验沉淀：把 L1 归档压缩成脱敏的结构化经验。

为什么脱敏
----------
跨项目的经验库要能长期聚合，就不能带客户名称与绝对金额。此层只保留
**结构性事实**：哪类底稿、什么科目、什么调整类型、金额量级、什么结论。

一条记录 = 一个账套年度审计的"骨架"，可直接用于：

* 同类企业的底稿结论分布对比；
* 某科目历史上出现过的调整类型；
* 审计经验沉淀（后续 L3 提炼为规则/模板）。
"""

from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

from workbench.archive.schema import SCHEMA_VERSION

__all__ = ["build_experience", "append_experience", "experience_path"]

_BAND_EDGES = ((0, "0"), (100_000, "<10万"), (1_000_000, "10-100万"),
               (10_000_000, "100-1000万"), (100_000_000, "1000万-1亿"))

_INDEX_RE = re.compile(r"^([A-Za-z]{1,3}\d+)")
_CODE_RE = re.compile(r"^(\d{4})")


def _band(amount: Any) -> str:
    """金额量级（万元/亿元区间），用于脱敏后的可比统计。"""
    try:
        value = abs(float(amount or 0))
    except (TypeError, ValueError):
        return "0"
    for edge, label in _BAND_EDGES:
        if value < edge:
            return label
    return ">1亿"


def _index_prefix(index: Any) -> str:
    match = _INDEX_RE.match(str(index or "").strip())
    return match.group(1) if match else ""


def _code_prefix(code: Any) -> str:
    match = _CODE_RE.match(str(code or "").strip())
    return match.group(1) if match else ""


def _loss_related(code: str) -> bool:
    return bool(code) and code[0] in ("5", "6")


def build_experience(bundle: dict[str, Any], *, fingerprint: str,
                     source_hash: str = "", industry: str = "",
                     complexity: str = "") -> dict[str, Any]:
    """把 :func:`workbench.archive.writer.build_bundle` 的结果压成一条经验。"""
    tb = bundle.get("trial_balance") or {}
    rows = tb.get("rows") or []
    adjustments = (bundle.get("adjustments") or {}).get("adjustments") or []
    conclusions = bundle.get("conclusions") or []
    session = (bundle.get("session_state") or {})
    materiality = session.get("materiality") or {}

    patterns: list[dict[str, Any]] = []
    for item in adjustments:
        code = _code_prefix(item.get("科目编码"))
        patterns.append({
            "科目前缀": code,
            "调整类型": item.get("调整类型") or "",
            "借方区间": _band(item.get("借方调整")),
            "贷方区间": _band(item.get("贷方调整")),
            "涉及损益": _loss_related(code),
        })

    conclusion_rows = [{
        "底稿类": _index_prefix(item.get("索引号")),
        "结论": item.get("conclusionType") or "",
        "状态": item.get("status") or "",
        "说明字数": len(str(item.get("auditOpinion") or "")),
    } for item in conclusions]

    payload = {
        "schemaVersion": SCHEMA_VERSION,
        "recordedAt": datetime.now().isoformat(timespec="seconds"),
        "sourceHash": source_hash or hashlib.sha256(
            str(fingerprint).encode("utf-8")).hexdigest()[:16],
        "auditYear": (session.get("projectInfo") or {}).get("auditYear", ""),
        "industry": industry,
        "complexity": complexity,
        "materiality": {
            "pmBand": _band(materiality.get("PM")),
            "teBand": _band(materiality.get("TE")),
        },
        "stats": {
            "科目数": len(rows),
            "调整条数": len(adjustments),
            "有调整科目数": len({p["科目前缀"] for p in patterns if p["科目前缀"]}),
            "底稿结论数": len(conclusion_rows),
        },
        "conclusions": conclusion_rows,
        "adjustmentPatterns": patterns,
        "checks": (bundle.get("adjustments") or {}).get("checks") or {},
    }
    # 同一账套同一年度重复导出时，用它做幂等键（不含时间戳）。
    digest = hashlib.sha256(
        json.dumps({k: payload[k] for k in ("sourceHash", "auditYear", "stats",
                                            "conclusions", "adjustmentPatterns")},
                   ensure_ascii=False, sort_keys=True).encode("utf-8")
    ).hexdigest()[:16]
    payload["recordId"] = digest
    return payload


def experience_path(out_root: Optional[str | Path] = None) -> Path:
    if out_root is None:
        from workbench.paths import out_dir

        out_root = out_dir("标准归档")
    return Path(out_root) / "experience.jsonl"


def append_experience(record: dict[str, Any],
                      path: Optional[str | Path] = None) -> Path:
    """追加一条经验；``recordId`` 已存在则跳过（返回原路径）。"""
    target = Path(path) if path else experience_path()
    target.parent.mkdir(parents=True, exist_ok=True)

    record_id = record.get("recordId")
    if record_id and target.is_file():
        try:
            for line in target.read_text(encoding="utf-8").splitlines():
                if not line.strip():
                    continue
                if json.loads(line).get("recordId") == record_id:
                    return target
        except (OSError, ValueError):
            # 历史文件损坏不应阻断新经验写入，直接追加。
            pass

    with target.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(record, ensure_ascii=False) + "\n")
    return target
