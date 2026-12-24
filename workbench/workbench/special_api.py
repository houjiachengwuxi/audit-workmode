"""专项审计 API（SRS v2.0 §11/§12 薄层，2026-11-19）。

复用 special/pipeline（引擎零复制）；端点只读，产物生成走既有导出/归档。
"""
from __future__ import annotations

from typing import Any


def _type_def(type_id: str) -> dict[str, Any]:
    """按 type_id 找已落地类型（支持族级与 slot 级）。

    R3：经业务包加载器取数，本模块不再直读注册表文件。
    """
    from workbench.engagement_package import special_type_def

    return special_type_def(type_id)


def ep_special_types() -> dict[str, Any]:
    """类型注册表（群→族→类型三级；landed=false 的族/slot 如实标注未落地）。"""
    from workbench.engagement_package import registry

    families = registry()["families"]
    landed_types: list[str] = []
    for fam in families:
        if fam.get("landed") and fam.get("type_id"):
            landed_types.append(fam["type_id"])
        for slot in fam.get("slot_types") or []:
            if slot.get("landed") and slot.get("type_id"):
                landed_types.append(slot["type_id"])
    return {"kind": "special_types", "families": families,
            "landed": [f["family"] for f in families if f.get("landed")],
            "landed_types": sorted(set(landed_types))}


def ep_special_preview(source: str, type_id: str = "SPEC-033") -> dict[str, Any]:
    """按 type_id 预览：底稿包摘要 + 规则 + 门禁（只读，不落盘）。"""
    from workbench.special import pipeline

    tdef = _type_def(type_id)
    ledger = _ledger(source)
    pack = pipeline.build_pack(ledger, type_id=type_id)
    rules = pipeline.evaluate_rules(pack, ledger)
    reviews = {code: {"reviewer": ""} for code in pack.workpapers if not code.startswith("__")}
    gates = pipeline.eval_gates(pack, rules, issues=[], reviews=reviews)
    measure_code, measure = next(
        ((c, w) for c, w in pack.workpapers.items()
         if not c.startswith("__") and w.get("kind") == "测算表"),
        ("", {}),
    )
    return {
        "kind": "special_preview",
        "type_id": type_id,
        "display_name": tdef.get("display_name") or type_id,
        "workpapers": [{"code": c, "kind": w["kind"]} for c, w in pack.workpapers.items()
                       if not c.startswith("__")],
        "measure_code": measure_code,
        "measure_rows": measure.get("rows") or [],
        "ratio": measure.get("ratio"),
        "threshold": measure.get("threshold"),
        "ratio_label": measure.get("ratio_label") or "占比",
        "rules": [{"rule_id": r["rule_id"], "result": r["result"]} for r in rules],
        "gates": gates,
        "ai_boundary": pipeline.load_json(f"{type_id}_sop.json")["ai_boundary"],
    }


def _ledger(source: str):
    from workbench.api import _ledger as loader

    return loader(source)
