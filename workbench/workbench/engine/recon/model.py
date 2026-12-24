# -*- coding: utf-8 -*-
"""勾稽规则与结果的严格数据模型（Task 5 / P0-01）。

- :class:`RuleSpec`：规则清单的版本化元数据（层级、认定、数据需求、责任人）；
- :class:`RuleResult`：单条规则的执行结果（四态），字段严格（``extra="forbid"``），
  防止执行器把计划外状态塞进结果而绕过覆盖统计。
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

#: 与既有执行器/报告器一致的层级词表（``executor.normalize_level``）
Layer = Literal["表内", "表间", "程序"]

#: 规则包历史写法「程序校验」归一为「程序」（不另造新层级）
LAYER_ALIASES = {"表内": "表内", "表间": "表间", "程序": "程序", "程序校验": "程序"}

#: 规则执行结果四态
ResultStatus = Literal["passed", "failed", "not_applicable", "error"]

STATUSES: tuple[str, ...] = ("passed", "failed", "not_applicable", "error")


class RuleResult(BaseModel):
    """单条规则执行结果（四态：通过 / 失败 / 不适用 / 出错）。"""

    model_config = ConfigDict(extra="forbid")

    rule_id: str
    version: int
    status: ResultStatus
    expected: Any = None
    actual: Any = None
    diff: float | None = None
    skip_reason_code: str = ""
    missing_inputs: list[str] = Field(default_factory=list)
    evidence_refs: list[str] = Field(default_factory=list)
    # 审计语义（可选）：报表项目归属，供报告按项目汇总
    statement: str = ""
    item: str = ""


class RuleSpec(BaseModel):
    """规则清单条目：版本 + 层级 + 认定 + 数据需求 + 责任人。

    既有规则包（``workbench/rules/recon_rules.json``）只含 ``rule_id/name/level/severity/
    expression/source``，故 ``version``（缺省 1）、``assertions``/``data_requirements``
    （缺省空表）与 ``owner``（缺省取 ``source``）由 :mod:`workbench.engine.recon.registry`
    在加载时补齐；直接构造本模型时 ``version`` 与 ``owner`` 必填。
    """

    model_config = ConfigDict(extra="forbid")

    rule_id: str = Field(min_length=1)
    version: int = Field(gt=0)
    layer: Layer
    assertions: list[str] = Field(default_factory=list)
    data_requirements: list[str] = Field(default_factory=list)
    owner: str = Field(min_length=1)
    name: str = ""
    severity: str = "info"
    expression: str = ""
    enabled: bool = True
    #: 适用会计制度（空表 = 通用）
    standards: list[str] = Field(default_factory=list)
    source: str = ""
    raw: dict[str, Any] = Field(default_factory=dict)

    @field_validator("layer", mode="before")
    @classmethod
    def _normalize_layer(cls, value: Any) -> Any:
        text = str(value or "").strip()
        return LAYER_ALIASES.get(text, text)

    @field_validator("rule_id", "owner", mode="before")
    @classmethod
    def _strip_text(cls, value: Any) -> Any:
        return value.strip() if isinstance(value, str) else value

    @field_validator("assertions", "data_requirements", "standards")
    @classmethod
    def _clean_list(cls, value: Any) -> list[str]:
        if value is None:
            return []
        if isinstance(value, str):
            value = [value]
        return [str(item).strip() for item in value if str(item).strip()]
