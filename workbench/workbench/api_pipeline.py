# -*- coding: utf-8 -*-
"""可配置流水线 API：定义增删查、校验、Mock/真实执行与执行记录重放。

端点函数统一为 ``ep_*(config, query, body)``（与 ``workbench.api`` 的路由风格一致），
本模块**不依赖** ``workbench.api``，由 ``api.py`` 惰性转发注册。

约定：

* ``query`` 为 ``parse_qs`` 结果（``dict[str, list[str]]``）；
* 所有失败统一转 ``ValueError``（HTTP 层按 400 返回错误文本）；
* 真实模式未配置模型时返回 ``{ok: false, error}``，**绝不伪造** completed 结果；
* Mock 模式输出固定文本且 ``is_mock=True``，结果不得作为正式交付。
"""

from __future__ import annotations

from typing import Any

from pydantic import ValidationError

from workbench.pipeline import (
    PipelineEngine,
    PipelineError,
    PipelineRunStore,
    PipelineSpec,
    PipelineStore,
)

__all__ = [
    "MOCK_NOTICE",
    "ep_pipeline_delete",
    "ep_pipeline_get",
    "ep_pipeline_list",
    "ep_pipeline_replay",
    "ep_pipeline_run",
    "ep_pipeline_run_status",
    "ep_pipeline_runs",
    "ep_pipeline_save",
    "ep_pipeline_validate",
]

#: Mock 结果提示语（界面/CLI 共用同一措辞）
MOCK_NOTICE = "MOCK 结果，不得作为正式交付"


# --------------------------------------------------------------------------- #
# 工具
# --------------------------------------------------------------------------- #
def _q(query: dict[str, list[str]] | None, key: str) -> str:
    values = (query or {}).get(key) or []
    if not values or values[0] is None:
        return ""
    return str(values[0]).strip()


def _pipeline_store() -> PipelineStore:
    return PipelineStore()


def _run_store() -> PipelineRunStore:
    return PipelineRunStore()


def _as_dict(value: Any, label: str) -> dict:
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise ValueError(f"{label} 必须是 JSON 对象，收到 {type(value).__name__}")
    return value


def _as_bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() in ("1", "true", "yes", "on")
    return bool(value)


def _mock_runner(step: Any, context: dict) -> dict:
    """固定占位输出（不触网、不调用模型），供离线演示与界面自检。"""
    return {
        "status": "completed",
        "output": f"[MOCK] 步骤 {step.id} 占位输出：未调用模型，不得作为正式交付。",
        "score": None,
        "artifacts": [],
        "is_mock": True,
    }


def _real_runner() -> tuple[Any, str]:
    """构造真实 LLM runner；无可用配置时返回 ``(None, 错误说明)``。"""
    from workbench.agents.llm import build_llm_client
    from workbench.pipeline.runner import LlmPipelineRunner

    try:
        client = build_llm_client()
    except Exception as exc:  # noqa: BLE001 - 配置缺失按不可用处理，不伪造成功
        return None, f"LLM 客户端不可用：{type(exc).__name__}: {exc}"
    if bool(getattr(client, "is_mock", False)):
        return None, (
            "未配置可用的 LLM（LLM_API_KEY）——拒绝执行，不会伪造 completed 结果；"
            "请先配置模型，或使用 mock=true 做离线演示（MOCK 结果不得作为正式交付）"
        )
    return LlmPipelineRunner(client), ""


def _record_path(run_store: PipelineRunStore, run_id: str) -> str:
    try:
        return str(run_store.path_for(run_id))
    except PipelineError:  # pragma: no cover - run_id 由引擎生成，正常不会非法
        return ""


# --------------------------------------------------------------------------- #
# 定义
# --------------------------------------------------------------------------- #
def ep_pipeline_list(config: Any, query: dict[str, list[str]]) -> dict[str, Any]:
    """列出内置 + 用户流水线摘要。"""
    try:
        rows = _pipeline_store().list()
    except PipelineError as exc:
        raise ValueError(str(exc)) from exc
    return {"pipelines": rows, "total": len(rows)}


def ep_pipeline_get(config: Any, query: dict[str, list[str]]) -> dict[str, Any]:
    """输出流水线定义（``?id=``）。"""
    pipeline_id = _q(query, "id")
    if not pipeline_id:
        raise ValueError("缺少 id")
    try:
        return _pipeline_store().get(pipeline_id).model_dump()
    except PipelineError as exc:
        raise ValueError(str(exc)) from exc


def ep_pipeline_save(
    config: Any, query: dict[str, list[str]], body: dict[str, Any]
) -> dict[str, Any]:
    """校验并保存用户流水线（内置同 id 拒绝覆盖）。

    请求体既可以是流水线定义本身，也可以包一层 ``{"spec": {...}}``。
    """
    payload_body = body if isinstance(body, dict) else {}
    payload = (
        payload_body.get("spec")
        if isinstance(payload_body.get("spec"), dict)
        else payload_body
    )
    if not isinstance(payload, dict) or not payload:
        raise ValueError("请求体必须是流水线定义对象")
    try:
        spec = PipelineSpec.model_validate(payload)
    except ValidationError as exc:
        raise ValueError(f"流水线定义校验失败：{exc}") from exc
    try:
        path = _pipeline_store().save(spec)
    except PipelineError as exc:
        raise ValueError(str(exc)) from exc
    return {
        "id": spec.id,
        "name": spec.name,
        "step_count": len(spec.steps),
        "source": "user",
        "saved": True,
        "path": str(path),
    }


def ep_pipeline_delete(
    config: Any, query: dict[str, list[str]], body: dict[str, Any]
) -> dict[str, Any]:
    """删除用户流水线（内置拒绝删除）。``id`` 取自请求体或 ``?id=``。"""
    payload = body if isinstance(body, dict) else {}
    pipeline_id = str(payload.get("id") or _q(query, "id")).strip()
    if not pipeline_id:
        raise ValueError("缺少 id")
    try:
        path = _pipeline_store().delete(pipeline_id)
    except PipelineError as exc:
        raise ValueError(str(exc)) from exc
    return {"id": pipeline_id, "deleted": True, "path": str(path)}


def ep_pipeline_validate(
    config: Any, query: dict[str, list[str]]
) -> dict[str, Any]:
    """只校验定义（不执行）：返回 ``{valid, errors}``。"""
    pipeline_id = _q(query, "id")
    if not pipeline_id:
        raise ValueError("缺少 id")
    try:
        _pipeline_store().get(pipeline_id)
    except PipelineError as exc:
        return {"valid": False, "errors": [str(exc)]}
    return {"valid": True, "errors": []}


# --------------------------------------------------------------------------- #
# 执行与记录
# --------------------------------------------------------------------------- #
def ep_pipeline_run(
    config: Any, query: dict[str, list[str]], body: dict[str, Any]
) -> dict[str, Any]:
    """执行流水线（``body={id,args,injection,mock}``），返回 run 摘要。

    ``mock=true`` 使用固定占位 runner；真实模式无可用配置时返回 ``{ok:false,error}``。
    """
    payload = body if isinstance(body, dict) else {}
    pipeline_id = str(payload.get("id") or _q(query, "id")).strip()
    if not pipeline_id:
        raise ValueError("缺少 id")
    run_args = _as_dict(payload.get("args"), "args")
    run_injection = _as_dict(payload.get("injection"), "injection")
    mock = _as_bool(payload.get("mock", False))

    if mock:
        runner, kind = _mock_runner, "mock"
    else:
        runner, error = _real_runner()
        if runner is None:
            return {"ok": False, "error": error, "is_mock": False}
        kind = "llm"

    store = _pipeline_store()
    run_store = _run_store()
    try:
        engine = PipelineEngine(store, runner, run_store=run_store)
        run = engine.run(
            pipeline_id, args=run_args, injection=run_injection, runner_kind=kind
        )
    except PipelineError as exc:
        raise ValueError(str(exc)) from exc

    result = run.to_dict()
    result["record_path"] = _record_path(run_store, run.run_id)
    result["replayable"] = True
    if run.is_mock:
        result["mock_notice"] = MOCK_NOTICE
    return result


def ep_pipeline_runs(
    config: Any, query: dict[str, list[str]]
) -> dict[str, Any]:
    """列出执行记录摘要（``?limit=``，按开始时间倒序）。"""
    raw_limit = _q(query, "limit")
    limit = 50
    if raw_limit:
        try:
            limit = max(1, min(int(raw_limit), 500))
        except ValueError as exc:
            raise ValueError(f"limit 非法：{raw_limit}") from exc
    try:
        rows = _run_store().list(limit=limit)
    except PipelineError as exc:
        raise ValueError(str(exc)) from exc
    return {"runs": rows}


def ep_pipeline_run_status(
    config: Any, query: dict[str, list[str]]
) -> dict[str, Any]:
    """读取单次执行记录全文（``?run_id=``）。"""
    run_id = _q(query, "run_id") or _q(query, "id")
    if not run_id:
        raise ValueError("缺少 run_id")
    try:
        return _run_store().get(run_id)
    except PipelineError as exc:
        raise ValueError(str(exc)) from exc


def ep_pipeline_replay(
    config: Any, query: dict[str, list[str]], body: dict[str, Any]
) -> dict[str, Any]:
    """按历史快照与参数重放（``body={run_id}``），返回新 run。

    沿用记录中的 ``runner_kind``：Mock 记录用占位 runner 重放；真实记录需可用模型配置。
    """
    payload = body if isinstance(body, dict) else {}
    run_id = str(payload.get("run_id") or _q(query, "run_id")).strip()
    if not run_id:
        raise ValueError("缺少 run_id")
    run_store = _run_store()
    try:
        context = run_store.replay_context(run_id)
    except PipelineError as exc:
        raise ValueError(str(exc)) from exc

    if str(context.get("runner_kind") or "custom").lower() == "mock":
        runner = _mock_runner
    else:
        runner, error = _real_runner()
        if runner is None:
            return {"ok": False, "error": error, "replay_of": run_id, "is_mock": False}

    try:
        engine = PipelineEngine(_pipeline_store(), runner, run_store=run_store)
        run = engine.replay(run_id)
    except PipelineError as exc:
        raise ValueError(str(exc)) from exc

    result = run.to_dict()
    result["record_path"] = _record_path(run_store, run.run_id)
    result["replay_of"] = run_id
    if run.is_mock:
        result["mock_notice"] = MOCK_NOTICE
    return result
