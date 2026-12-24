# -*- coding: utf-8 -*-
"""可配置流水线（pipeline）：模型 + 存储 + 执行引擎 + LLM 适配器 + 执行记录。

流水线定义是可读的 JSON（``workbench/rules/pipeline_templates.json`` 为内置模板，
用户流水线落在 ``输出/pipeline/<id>.json``），执行时按顺序把每步交给 ``runner``，
复核不通过可经 ``turn_to`` 回退重跑；每次执行结果落在 ``输出/pipeline/runs/<run_id>.json``。
"""

from workbench.pipeline.engine import PipelineEngine
from workbench.pipeline.model import PipelineRun, PipelineSpec, StepSpec
from workbench.pipeline.run_store import PipelineRunStore
from workbench.pipeline.runner import LlmPipelineRunner, PipelineRunnerError, parse_score
from workbench.pipeline.store import PipelineError, PipelineStore, builtin_templates

__all__ = [
    "LlmPipelineRunner",
    "PipelineEngine",
    "PipelineError",
    "PipelineRun",
    "PipelineRunStore",
    "PipelineRunnerError",
    "PipelineSpec",
    "PipelineStore",
    "StepSpec",
    "builtin_templates",
    "parse_score",
]
