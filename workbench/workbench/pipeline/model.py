# -*- coding: utf-8 -*-
"""可配置流水线的数据模型（pydantic v2）。

与 AuditBuddy 的云端流水线对齐：步骤按 ``steps`` 顺序执行，``agent_role`` 指定执行角色，
``prompt`` 是给该角色的指令，``injection`` 声明该步需要从运行期注入表取哪些键，
``score`` 是复核阈值（0–10），``turn_to`` 在复核不通过时回退到指定步骤，
``max_turns`` 限制该步骤最多执行次数（含首次执行，缺省 1 表示不允许重复执行）。
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

#: 流水线整体状态：只有全部步骤完成且无错误才算 ``completed``
RunStatus = Literal["completed", "failed"]


def _require_text(value: str, label: str) -> str:
    """非空校验（去空白后判断，避免 ``"   "`` 混过必填项）。"""
    text = (value or "").strip()
    if not text:
        raise ValueError(f"{label} 不能为空")
    return text


def _clean_list(values: list[str]) -> list[str]:
    """注入键清单：去空白、丢空串、按原顺序保留。"""
    return [str(item).strip() for item in values if str(item or "").strip()]


class StepSpec(BaseModel):
    """流水线步骤定义。"""

    model_config = ConfigDict(extra="forbid")

    id: str
    name: str = ""
    agent_role: str = ""
    prompt: str
    injection: list[str] = Field(default_factory=list)
    #: 复核阈值（0–10）：定义后该步返回值低于阈值即视为复核不通过
    score: float | None = Field(default=None, ge=0, le=10)
    #: 复核不通过时回退到的步骤 id（必须是本流水线内已存在的步骤）
    turn_to: str | None = None
    #: 该步骤最多执行次数（含首次执行）
    max_turns: int = Field(default=1, ge=1)

    @field_validator("id", "prompt")
    @classmethod
    def _not_blank(cls, value: str, info) -> str:
        return _require_text(value, info.field_name)

    @field_validator("name", "agent_role")
    @classmethod
    def _strip_text(cls, value: str) -> str:
        return (value or "").strip()

    @field_validator("injection")
    @classmethod
    def _clean_injection(cls, values: list[str]) -> list[str]:
        return _clean_list(values)

    @field_validator("turn_to")
    @classmethod
    def _clean_turn_to(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return (value or "").strip() or None


class PipelineSpec(BaseModel):
    """流水线定义：全局注入 + 有序步骤，步骤间用 ``turn_to`` 表达复核回退。"""

    model_config = ConfigDict(extra="forbid")

    id: str
    name: str = ""
    description: str = ""
    workspace: str = ""
    global_injection: list[str] = Field(default_factory=list)
    steps: list[StepSpec] = Field(default_factory=list)
    version: int = Field(default=1, ge=1)

    @field_validator("id")
    @classmethod
    def _not_blank_id(cls, value: str) -> str:
        return _require_text(value, "id")

    @field_validator("name", "description", "workspace")
    @classmethod
    def _strip_text(cls, value: str) -> str:
        return (value or "").strip()

    @field_validator("global_injection")
    @classmethod
    def _clean_injection(cls, values: list[str]) -> list[str]:
        return _clean_list(values)

    @model_validator(mode="after")
    def _check_steps(self) -> "PipelineSpec":
        if not self.steps:
            raise ValueError("steps 不能为空")
        ids = [step.id for step in self.steps]
        duplicated = sorted({item for item in ids if ids.count(item) > 1})
        if duplicated:
            raise ValueError(f"step id 重复：{'、'.join(duplicated)}")
        known = set(ids)
        for step in self.steps:
            if step.turn_to is None:
                continue
            if step.turn_to == step.id:
                raise ValueError(f"步骤 {step.id} 的 turn_to 不能指向自身")
            if step.turn_to not in known:
                raise ValueError(
                    f"步骤 {step.id} 的 turn_to 指向不存在的步骤：{step.turn_to}"
                )
        return self


class PipelineRun(BaseModel):
    """一次流水线执行结果（``done_count``/``total`` 供轮询进度使用）。"""

    model_config = ConfigDict(extra="forbid")

    pipeline_id: str
    run_id: str
    status: RunStatus = "failed"
    done_count: int = 0
    total: int = 0
    #: 每步执行记录（含回退产生的重复执行）：status/output/score/artifacts/时间/error
    steps: list[dict[str, Any]] = Field(default_factory=list)
    errors: list[str] = Field(default_factory=list)
    #: 非致命提示（如注入键缺失、复核驳回后回退重试）
    warnings: list[str] = Field(default_factory=list)
    #: 任一步骤由 MOCK 客户端执行即为 True：该结果不得作为正式交付
    is_mock: bool = False
    started_at: str = ""
    finished_at: str | None = None
    #: 每个步骤实际执行次数（回退重试会累加）
    turns: dict[str, int] = Field(default_factory=dict)
    #: 执行附加标记（如重放来源 ``replay_of``；随 ``to_dict`` 一并带出）
    meta: dict[str, Any] = Field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        """转为可 ``json.dumps`` 的普通字典。"""
        return self.model_dump()
