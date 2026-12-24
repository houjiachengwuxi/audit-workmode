# -*- coding: utf-8 -*-
"""业务包（engagement type）加载器 —— 子系统 4 / PRD-21。

一个**业务包**声明该审计类型用哪些程序库 / 底稿模板套件 / 证据类型 / 门禁集。
**年审 = 第一个包 `annual`**；专项 = 加包不改架构（只加注册表条目）。

单一真相源纪律：
- 包标识：`项目.json.engagement_type`（`audit_type` 降为读时派生显示值）。
- 年审包定义：`rules/engagement_packages.json`（**只内联 annual**）。
- 专项包定义：`rules/special/type_registry.json`（本模块是它的**唯一读取入口**，
  R3；`special_api` / `special.pipeline` / `special.agreement` 一律经此取数）。
- 门禁最小集：本模块 `MINIMUM_GATES`（全仓唯一出处）。

fail-closed（AGENTS 硬约束 3/16）：未知包 / 未 landed / gates 缺失或为空 /
缺 D-0006 最小集 / 未注册门 id —— 一律 raise，**不得静默回落为「无门禁」或「默认年审」**。
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

RULES_ROOT = Path(__file__).resolve().parent / "rules"
PACKAGES_PATH = RULES_ROOT / "engagement_packages.json"
SPECIAL_REGISTRY = "type_registry.json"

#: D-0006 三门禁＝所有业务包的公共最小集（包可加不可减）。
#: 对应实现：底稿复核 `api.ep_post_state` / 报告 `api_report.build_report` /
#: 归档 `api.ep_post_workpaper_archive`。
MINIMUM_GATES: tuple[str, ...] = ("WP-REVIEW", "REPORT", "ARCHIVE")

DEFAULT_PACKAGE = "annual"

_cache: dict[str, Any] = {}


def clear_cache() -> None:
    """清缓存（测试改声明后须调用；生产改注册表后重启服务生效）。"""
    _cache.clear()


def _special_registry() -> dict[str, Any]:
    """读专项类型注册表 —— 引擎内**唯一**读取点（R3）。"""
    from workbench.special.pipeline import load_json

    key = "special_registry"
    if key not in _cache:
        _cache[key] = load_json(SPECIAL_REGISTRY)
    return _cache[key]


def registry() -> dict[str, Any]:
    """专项类型注册表原文（族/slot 树）。

    供 `special_api.ep_special_types` 等只读呈现使用；调用方**不得**再自行读文件。
    """
    return _special_registry()


def special_type_def(type_id: str) -> dict[str, Any]:
    """按 type_id 找**已落地**专项类型（族级或 slot 级）。未落地/未登记 → raise。

    语义与原 `special_api._type_def` 一致（支持 slot 级 type_id 回落到其族）。
    """
    for fam in _special_registry()["families"]:
        if fam.get("type_id") == type_id and fam.get("landed"):
            return fam
        for slot in fam.get("slot_types") or []:
            if slot.get("type_id") == type_id and slot.get("landed"):
                return fam
    raise ValueError(f"专项类型未落地或未登记：{type_id}")


def _annual_packages() -> dict[str, dict[str, Any]]:
    key = "annual_packages"
    if key not in _cache:
        data = json.loads(PACKAGES_PATH.read_text(encoding="utf-8"))
        _cache[key] = data["packages"]
    return _cache[key]


def _special_packages() -> dict[str, dict[str, Any]]:
    """从专项注册表**派生** landed 包（不复制定义；聚合层无 SPEC- 字面量）。"""
    out: dict[str, dict[str, Any]] = {}
    for fam in _special_registry()["families"]:
        tid = fam.get("type_id")
        if not (fam.get("landed") and tid):
            continue
        out[tid] = {
            "package_id": tid,
            "display_name": fam.get("display_name") or tid,
            "category": "special",
            "family": fam.get("family"),
            "gates": list(fam.get("gates") or []),
            "workpaper_pack": fam.get("workpaper_pack"),
            "report_skeleton": fam.get("report_skeleton"),
            "conclusion_forms": fam.get("conclusion_forms"),
            "workpaper_code_prefix": fam.get("workpaper_code_prefix"),
        }
    return out


def packages() -> list[dict[str, Any]]:
    """包清单（单一来源导出，供立项弹窗与引擎消费）。

    annual + 全部 landed 专项包；`landed:false` 的族**不进清单**。
    """
    out: list[dict[str, Any]] = []
    for pid, decl in _annual_packages().items():
        out.append({"package_id": pid, **decl})
    out.extend(_special_packages().values())
    return out


def get(package_id: str) -> dict[str, Any]:
    """取单包声明。未知 / 未 landed → ValueError（HTTP 400），不回落。"""
    pid = str(package_id or "").strip()
    if not pid:
        raise ValueError("请选择业务包（审计类型）")
    for pkg in packages():
        if pkg["package_id"] == pid:
            return pkg
    raise ValueError(f"业务包未登记或未落地：{pid}")


def gates_for(package_id: str) -> list[str]:
    """取包的**有效门禁集** = D-0006 最小集 ∪ 包声明的追加门禁。

    AC-4「包可加不可减」以**结构**保证：最小集由本模块无条件并入，包声明只能追加，
    无法表达"删掉某一最小门"。故最小集不依赖各包自觉声明（专项注册表只声明自己的
    G-* 五门，见 test_special_spec033.py 的 5 门闭集断言，不得改动）。

    fail-closed：包未声明任何门禁（gates 缺失/空）→ ValueError，
    **不得**当作「无门禁」放行（Pre-mortem 1 / 硬约束 16）。
    """
    pkg = get(package_id)
    declared = list(pkg.get("gates") or [])
    if not declared:
        raise ValueError(f"业务包 {pkg['package_id']} 未声明门禁集（gates），拒绝放行")
    out = list(MINIMUM_GATES)
    for gate_id in declared:
        if gate_id not in out:
            out.append(gate_id)
    return out


def derive_audit_type(package_id: str) -> str:
    """由包标识派生审计类型显示值（`audit_type` 非真相源，只读回显）。"""
    pkg = get(package_id)
    return "年报审计" if pkg.get("category") == "annual" else "专项审计"
