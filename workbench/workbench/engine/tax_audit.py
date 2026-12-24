# -*- coding: utf-8 -*-
"""税务审计板块（第三审计板块）的**只读规则资产加载**。

背景
----
2026-11-20 拍板：在财务报表审计、专项审计之外新增第三板块「税务审计」，
首条能力线为企业所得税汇算清缴（TL-1），规则资产来自东林 OS 主系统
隐藏表"账号管理"AA:AF 的 53 条税务风险规则（含触发条件公式）。

边界
----
* 本模块只做**资产加载与检索**（规则清单 / 按表单分组 / 溯源自校验）；
* **不**对规则求值——触发公式是 Excel 公式，引用 ``S0/S101-S500/Z9`` 等
  工作表，申报表数据域尚未接入（板块路线图 SP3）；不伪造求值结果。
"""

from __future__ import annotations

import hashlib
import json
from functools import lru_cache
from pathlib import Path
from typing import Any

__all__ = [
    "TAX_RULES_DIR",
    "REGISTRY_PATH",
    "RULES_PATH",
    "load_registry",
    "load_rules",
    "rules_by_form",
    "rule_summary",
    "provenance_check",
]

#: 税务审计规则资产目录（``workbench/rules/tax_audit``）
TAX_RULES_DIR = Path(__file__).resolve().parent.parent / "rules" / "tax_audit"

#: 板块注册表
REGISTRY_PATH = TAX_RULES_DIR / "type_registry.json"

#: 风险规则包（53 条）
RULES_PATH = TAX_RULES_DIR / "recon_rules.json"


def _read_json(path: Path) -> dict[str, Any] | None:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return payload if isinstance(payload, dict) else None


@lru_cache(maxsize=1)
def load_registry() -> dict[str, Any]:
    """读取板块注册表；缺失/损坏时返回空注册表（不抛异常）。"""
    payload = _read_json(REGISTRY_PATH)
    if payload is None:
        return {"schema": "tax-audit-registry/1", "capability_lines": []}
    return payload


@lru_cache(maxsize=1)
def load_rules() -> dict[str, Any]:
    """读取 53 条风险规则包；缺失/损坏时返回空包（不抛异常）。"""
    payload = _read_json(RULES_PATH)
    if payload is None or not isinstance(payload.get("items"), list):
        return {"schema": "tax-audit-recon/1", "meta": {}, "items": []}
    return payload


def rules_by_form(form: str) -> list[dict[str, Any]]:
    """按申报表编号取规则（``form`` 精确匹配，如 ``A105080``）。"""
    return [item for item in load_rules().get("items", [])
            if isinstance(item, dict) and item.get("form") == form]


def rule_summary() -> dict[str, Any]:
    """板块概览（供界面/报告引用）：规则数、表单分布、溯源、边界。"""
    payload = load_rules()
    meta = payload.get("meta") or {}
    items = [item for item in payload.get("items", []) if isinstance(item, dict)]
    return {
        "track": load_registry().get("track", "税务审计"),
        "schema": payload.get("schema", ""),
        "rules_total": len(items),
        "forms": meta.get("forms", {}),
        "source_sha256": (meta.get("source") or {}).get("sha256", ""),
        "boundary": meta.get("boundary", []),
        "capability_lines": [line.get("line_id") for line in load_registry().get("capability_lines", [])
                             if isinstance(line, dict)],
    }


def provenance_check() -> dict[str, Any]:
    """溯源自校验：源 xlsm 仍在原位且 sha256 与登记一致时 ``ok=True``。

    源文件不在本机（对外交付/换机）时 ``ok=False`` 并注明原因——
    规则资产本身仍可用，只是无法复核指纹。
    """
    meta = (load_rules().get("meta") or {}).get("source") or {}
    path = Path(str(meta.get("file") or ""))
    recorded = str(meta.get("sha256") or "")
    if not path.is_file():
        return {"ok": False, "reason": "源文件不在本机（规则资产仍可用）", "path": str(path)}
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    actual = digest.hexdigest()
    return {"ok": actual == recorded, "reason": "" if actual == recorded else "sha256 与登记不一致",
            "path": str(path), "recorded": recorded, "actual": actual}
