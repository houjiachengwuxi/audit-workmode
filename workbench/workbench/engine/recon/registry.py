# -*- coding: utf-8 -*-
"""规则注册表（Task 5 / P0-01）。

把规则清单加载为 :class:`~workbench.engine.recon.model.RuleSpec`，并保证：

- **不静默丢规则**：任一规则校验失败即抛异常，消息带 ``rule_id``；
- **版本唯一**：重复 ``(rule_id, version)`` 直接报错，避免同号规则互相覆盖；
- **取启用版本**：每条 ``rule_id`` 只暴露当前启用的最高版本，供执行器消费；
- **启停**：``enable`` / ``disable`` 按 ``(rule_id, version)`` 切换；
- **按会计制度过滤**：``standards`` 为空表示通用，否则须包含所查制度。

兼容既有 :func:`workbench.engine.recon.executor.load_recon_rules` 返回的 dict 列表：
``version`` 缺省为 1、``owner`` 缺省取 ``source``、``level`` 映射为 ``layer``。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Iterable

from pydantic import ValidationError

from workbench.engine.recon.model import RuleSpec

#: 规则包默认位置（与 executor.RULES_PATH 一致，避免循环导入故在此重复）
RULES_PATH = Path(__file__).resolve().parents[2] / "rules" / "recon_rules.json"


def _brief_validation_error(exc: ValidationError) -> str:
    parts = []
    for item in exc.errors()[:3]:
        location = ".".join(str(part) for part in item.get("loc", ())) or "payload"
        parts.append(f"{location}: {item.get('msg', '')}")
    return "；".join(parts)


def _coerce_rule(rule: RuleSpec | dict[str, Any]) -> RuleSpec:
    """dict（既有规则包口径）→ RuleSpec；失败抛 ``ValueError``（带 rule_id）。"""
    if isinstance(rule, RuleSpec):
        return rule
    if not isinstance(rule, dict):
        raise ValueError(f"规则条目类型非法（{type(rule).__name__}），拒绝加载")
    rule_id = str(rule.get("rule_id") or "").strip()
    if not rule_id:
        raise ValueError("规则缺少 rule_id，拒绝加载（不得静默丢弃）")
    payload = {
        "rule_id": rule_id,
        "version": rule.get("version", 1),
        "layer": rule.get("layer", rule.get("level", "")),
        "assertions": rule.get("assertions") or [],
        "data_requirements": rule.get("data_requirements") or [],
        "owner": str(rule.get("owner") or rule.get("source") or "").strip(),
        "name": str(rule.get("name") or ""),
        "severity": str(rule.get("severity") or "info"),
        "expression": str(rule.get("expression") or ""),
        "enabled": bool(rule.get("enabled", True)),
        "standards": rule.get("standards") or [],
        "source": str(rule.get("source") or ""),
        "raw": rule.get("raw") or {},
    }
    try:
        return RuleSpec(**payload)
    except ValidationError as exc:
        raise ValueError(f"规则 {rule_id} 校验失败：{_brief_validation_error(exc)}") from exc


class RuleRegistry:
    """规则清单注册表（按 ``rule_id`` 管理多版本与启停）。"""

    def __init__(self, rules: Iterable[RuleSpec | dict[str, Any]] = ()) -> None:
        self._rules: list[RuleSpec] = []
        self._index: dict[tuple[str, int], RuleSpec] = {}
        for item in rules:
            spec = _coerce_rule(item)
            key = (spec.rule_id, spec.version)
            if key in self._index:
                raise ValueError(
                    f"重复的规则版本：rule_id={spec.rule_id} version={spec.version}"
                )
            self._index[key] = spec
            self._rules.append(spec)

    # ------------------------------------------------------------------
    # 加载
    # ------------------------------------------------------------------
    @classmethod
    def from_rules(cls, rules: Iterable[RuleSpec | dict[str, Any]]) -> "RuleRegistry":
        """由规则列表（RuleSpec 或既有 dict 规则项）构建注册表。"""
        return cls(rules)

    @classmethod
    def load(cls, path: str | Path | None = None) -> "RuleRegistry":
        """从规则 JSON 文件加载（``{"items": [...]}`` 或裸列表）。"""
        rules_path = Path(path) if path is not None else RULES_PATH
        payload = json.loads(rules_path.read_text(encoding="utf-8"))
        items = payload.get("items", []) if isinstance(payload, dict) else payload
        return cls(items)

    # ------------------------------------------------------------------
    # 查询
    # ------------------------------------------------------------------
    @property
    def rules(self) -> list[RuleSpec]:
        """全部规则（含所有版本，含停用项）。"""
        return list(self._rules)

    def _latest(self, rule_id: str) -> RuleSpec | None:
        pool = [rule for rule in self._rules if rule.rule_id == rule_id]
        return max(pool, key=lambda rule: rule.version) if pool else None

    def get(self, rule_id: str, version: int | None = None) -> RuleSpec | None:
        """取规则：显式 ``version`` 时须存在且启用；缺省取启用的最高版本。"""
        if version is not None:
            spec = self._index.get((rule_id, int(version)))
            return spec if spec is not None and spec.enabled else None
        enabled = [rule for rule in self._rules if rule.rule_id == rule_id and rule.enabled]
        return max(enabled, key=lambda rule: rule.version) if enabled else None

    def is_enabled(self, rule_id: str, version: int | None = None) -> bool:
        if version is not None:
            spec = self._index.get((rule_id, int(version)))
            return bool(spec and spec.enabled)
        return self.get(rule_id) is not None

    def filter(
        self,
        *,
        standard: str | None = None,
        layer: str | None = None,
        enabled_only: bool = True,
    ) -> list[RuleSpec]:
        """按会计制度/层级过滤，每条 ``rule_id`` 只返回当前生效版本。"""
        ordered: dict[str, None] = {}
        for rule in self._rules:
            ordered.setdefault(rule.rule_id, None)
        out: list[RuleSpec] = []
        for rule_id in ordered:
            spec = self.get(rule_id) if enabled_only else self._latest(rule_id)
            if spec is None:
                continue
            if layer is not None and spec.layer != layer:
                continue
            if standard is not None and spec.standards and standard not in spec.standards:
                continue
            out.append(spec)
        return out

    # ------------------------------------------------------------------
    # 启停
    # ------------------------------------------------------------------
    def _toggle(self, rule_id: str, version: int | None, enabled: bool) -> RuleSpec:
        spec = self._index.get((rule_id, int(version))) if version is not None else self._latest(rule_id)
        if spec is None:
            target = f"rule_id={rule_id} version={version}" if version is not None else f"rule_id={rule_id}"
            raise KeyError(f"规则不存在：{target}")
        updated = spec.model_copy(update={"enabled": enabled})
        self._index[(spec.rule_id, spec.version)] = updated
        self._rules[self._rules.index(spec)] = updated
        return updated

    def enable(self, rule_id: str, version: int | None = None) -> RuleSpec:
        return self._toggle(rule_id, version, True)

    def disable(self, rule_id: str, version: int | None = None) -> RuleSpec:
        return self._toggle(rule_id, version, False)
